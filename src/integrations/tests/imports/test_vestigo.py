"""Tests for the Vestigo sync."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from app.models import Game, Item, MediaTypes, Sources, Status
from app.providers import services
from integrations.imports import helpers, vestigo
from integrations.models import VestigoAccount, VestigoGameLink

NOW_MS = 1797600000000  # 2026-12-18
DAY_MS = 86_400_000


# Shapes follow GET /api/v1/games and GET /api/v1/games/{id} of Vestigo 1.0 and 1.1.
def _game(game_id, status, *, minutes=600, recent=0, **overrides):
    game = {
        "id": game_id,
        "title": f"Game {game_id}",
        "cover_url": f"https://cdn.example/{game_id}.jpg",
        "status": status,
        "rating": None,
        "notes": None,
        "played": bool(minutes),
        "minutes": minutes,
        "recent_minutes": recent,
        "platforms": ["steam"],
        "last_played_at": NOW_MS - 30 * DAY_MS if minutes else None,
        "created_at": NOW_MS - 400 * DAY_MS,
        "updated_at": NOW_MS - 30 * DAY_MS,
    }
    game.update(overrides)
    return game


def _detail(game, *, igdb_id=None, entries=None, dates=None):
    return {
        **game,
        "meta": {"igdb_id": igdb_id, "matched_by": "title"} if igdb_id else None,
        "entries": entries
        if entries is not None
        else [
            {
                "id": game["id"] * 10,
                "platform": "steam",
                "kind": "synced",
                "playtime_min": game["minutes"],
                "excluded": False,
            },
        ],
        "dates": dates
        or {
            "started": {"on": None, "clue": {"on": "2026-01-05", "from": "first_play"}},
            "beaten": {"on": None, "clue": {"on": "2026-11-18", "from": "last_play"}},
            "completed": {"on": None, "clue": None},
            "dropped": {"on": None, "clue": {"on": "2026-11-18", "from": "last_play"}},
        },
    }


def _response(payload, status_code=200):
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    return response


class VestigoImporterTests(TestCase):
    """Cover what the sync writes and what it leaves alone."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="vestigo-user")
        self.account = VestigoAccount.objects.create(
            user=self.user,
            base_url="http://vestigo.local:7720/",
            api_key=helpers.encrypt("vg_token"),
        )
        self.games = []
        self.details = {}
        self.requests = []

    def _get(self, url, **kwargs):
        self.requests.append((url, kwargs))
        path = url.split("/api/v1", 1)[1]
        if path == "/health":
            return _response({"ok": True, "app": "vestigo"})
        if path == "/games":
            params = kwargs.get("params") or {}
            offset = params.get("offset", 0)
            page = self.games[offset : offset + params.get("limit", 100)]
            return _response({"total": len(self.games), "items": page})
        game_id = int(path.rsplit("/", 1)[1])
        if game_id not in self.details:
            return _response({"error": "Game not found"}, status_code=404)
        return _response(self.details[game_id])

    def _add(self, game, **detail):
        self.games.append(game)
        self.details[game["id"]] = _detail(game, **detail)
        return game

    def _change(self, game, *, igdb_id, **changes):
        """Change a listed game the way more play or an edit in Vestigo does."""
        game.update(updated_at=game["updated_at"] + 1, **changes)
        self.details[game["id"]] = _detail(game, igdb_id=igdb_id)

    def _sync(self):
        self.requests = []
        with patch(
            "integrations.imports.reading_server.requests.get",
            side_effect=self._get,
        ):
            return vestigo.importer(None, self.user, "new")

    def _detail_requests(self):
        return [url for url, _ in self.requests if "/games/" in url]

    def _entry(self, igdb_id):
        return Game.objects.get(user=self.user, item__media_id=str(igdb_id))

    def test_lists_games_with_the_bearer_token_and_a_stable_order(self):
        self._add(_game(1, "playing"), igdb_id=1001)

        self._sync()

        url, kwargs = self.requests[0]
        self.assertEqual(url, "http://vestigo.local:7720/api/v1/games")
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer vg_token"})
        self.assertEqual(kwargs["params"]["sort"], "added")

    def test_statuses_map_to_floppy_statuses(self):
        expected = {
            "playing": Status.IN_PROGRESS.value,
            "paused": Status.PAUSED.value,
            "beaten": Status.COMPLETED.value,
            "completed": Status.COMPLETED.value,
            "dropped": Status.DROPPED.value,
            "backlog": Status.PLANNING.value,
            "wishlist": Status.PLANNING.value,
        }
        for index, status in enumerate(expected, 1):
            self._add(_game(index, status), igdb_id=1000 + index)

        self._sync()

        for index, (status, floppy_status) in enumerate(expected.items(), 1):
            with self.subTest(status=status):
                self.assertEqual(self._entry(1000 + index).status, floppy_status)

    def test_a_game_without_a_status_follows_recent_play(self):
        self._add(_game(1, "unset", recent=90), igdb_id=1001)
        self._add(_game(2, "unset"), igdb_id=1002)
        self._add(_game(3, "unset", minutes=0), igdb_id=1003)

        self._sync()

        self.assertEqual(self._entry(1001).status, Status.IN_PROGRESS.value)
        self.assertEqual(self._entry(1002).status, Status.PAUSED.value)
        self.assertFalse(Game.objects.filter(item__media_id="1003").exists())
        # A never-played game costs no request beyond the list.
        self.assertEqual(len(self._detail_requests()), 2)

    def test_a_game_played_with_no_time_on_record_is_brought_in_without_time(self):
        # An older console reports achievements and no time. Vestigo calls the
        # game played either way; with its estimated hours on, its guess is in
        # the list's minutes and in an "assumed" copy of its own.
        self._add(_game(1, "unset", minutes=0, played=True), igdb_id=1001)
        self._add(
            _game(2, "unset", minutes=645),
            igdb_id=1002,
            entries=[
                {"kind": "assumed", "playtime_min": 645, "excluded": False},
                {"kind": "synced", "playtime_min": 0, "excluded": False},
            ],
        )

        self._sync()

        for igdb_id in (1001, 1002):
            with self.subTest(igdb_id=igdb_id):
                entry = self._entry(igdb_id)
                self.assertEqual(entry.status, Status.PAUSED.value)
                self.assertEqual(entry.progress, 0)

    def test_a_game_that_went_quiet_moves_to_paused(self):
        game = self._add(_game(1, "unset", recent=90), igdb_id=1001)
        self._sync()

        game["recent_minutes"] = 0
        self._sync()

        self.assertEqual(self._entry(1001).status, Status.PAUSED.value)

    def test_time_dates_rating_and_notes(self):
        game = _game(1, "completed", minutes=700, rating=9, notes="Platinum")
        self._add(
            game,
            igdb_id=1001,
            entries=[
                {"kind": "synced", "playtime_min": 500, "excluded": False},
                {"kind": "playthrough", "playtime_min": 120, "excluded": False},
                # A copy the user stopped counting, and Vestigo's own guess.
                {"kind": "synced", "playtime_min": 50, "excluded": True},
                {"kind": "assumed", "playtime_min": 30, "excluded": False},
            ],
            dates={
                "started": {"on": "2026-02-01", "clue": None},
                "beaten": {"on": None, "clue": None},
                "completed": {"on": "2026-03-04", "clue": None},
                "dropped": {"on": None, "clue": None},
            },
        )

        self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.progress, 620)
        self.assertEqual(entry.score, 9)
        self.assertEqual(entry.notes, "Platinum")
        self.assertEqual(entry.entry_source, "vestigo")
        self.assertEqual(timezone.localdate(entry.start_date).isoformat(), "2026-02-01")
        self.assertEqual(timezone.localdate(entry.end_date).isoformat(), "2026-03-04")
        self.assertEqual(entry.item.title, "Game 1")
        self.assertEqual(entry.item.image, "https://cdn.example/1.jpg")

    def test_a_date_known_only_to_its_year_is_not_guessed_into_a_day(self):
        self._add(
            _game(1, "beaten"),
            igdb_id=1001,
            dates={
                "started": {"on": "2004", "clue": None},
                "beaten": {"on": "2004-06", "clue": None},
                "completed": {"on": None, "clue": None},
                "dropped": {"on": None, "clue": None},
            },
        )

        self._sync()

        entry = self._entry(1001)
        self.assertIsNone(entry.start_date)
        self.assertIsNone(entry.end_date)

    def test_a_date_vestigo_only_guesses_is_not_taken_for_a_real_one(self):
        # No date set. Vestigo offers the first day it tracked play (the game
        # may be older than the tracking) or one estimated from older play,
        # and the last day played in place of the day it was beaten.
        last_play = {"on": None, "clue": {"on": "2026-11-18", "from": "last_play"}}
        for game_id, first in ((1, "first_play"), (2, "first_play_estimated")):
            self._add(
                _game(game_id, "beaten"),
                igdb_id=1000 + game_id,
                dates={
                    "started": {
                        "on": None,
                        "clue": {"on": "2019-03-02", "from": first},
                    },
                    "beaten": last_play,
                    "completed": last_play,
                    "dropped": last_play,
                },
            )

        self._sync()

        for igdb_id in (1001, 1002):
            with self.subTest(igdb_id=igdb_id):
                entry = self._entry(igdb_id)
                self.assertEqual(entry.status, Status.COMPLETED.value)
                self.assertIsNone(entry.start_date)
                self.assertIsNone(entry.end_date)

    def test_a_date_set_later_in_vestigo_fills_the_gap(self):
        game = self._add(
            _game(1, "beaten"),
            igdb_id=1001,
            dates={
                "started": {"on": None, "clue": None},
                "beaten": {
                    "on": None,
                    "clue": {"on": "2026-11-18", "from": "last_play"},
                },
                "completed": {"on": None, "clue": None},
                "dropped": {"on": None, "clue": None},
            },
        )
        self._sync()
        self.assertIsNone(self._entry(1001).end_date)

        # Setting a date moves the game's updated_at in Vestigo's list.
        game.update(updated_at=NOW_MS)
        self.details[1] = _detail(
            game,
            igdb_id=1001,
            dates={
                "started": {"on": "2020-05-01", "clue": None},
                "beaten": {"on": "2020-06-12", "clue": None},
                "completed": {"on": None, "clue": None},
                "dropped": {"on": None, "clue": None},
            },
        )
        self._sync()

        entry = self._entry(1001)
        self.assertEqual(timezone.localdate(entry.start_date).isoformat(), "2020-05-01")
        self.assertEqual(timezone.localdate(entry.end_date).isoformat(), "2020-06-12")

    def test_the_last_achievement_dates_a_completed_game(self):
        # The one date Vestigo counts without being told: a game marked
        # Completed, finished the day its last achievement was unlocked.
        dates = {
            "started": {"on": None, "clue": {"on": "2026-01-05", "from": "first_play"}},
            "beaten": {"on": None, "clue": {"on": "2026-11-18", "from": "last_play"}},
            "completed": {
                "on": None,
                "clue": {"on": "2026-03-09", "from": "achievements"},
                "counted": True,
            },
            "dropped": {"on": None, "clue": {"on": "2026-11-18", "from": "last_play"}},
        }
        self._add(_game(1, "completed"), igdb_id=1001, dates=dates)
        # Beaten is not 100%: its finish is the beaten date, which is not set.
        self._add(_game(2, "beaten"), igdb_id=1002, dates=dates)

        self._sync()

        entry = self._entry(1001)
        self.assertIsNone(entry.start_date)
        self.assertEqual(timezone.localdate(entry.end_date).isoformat(), "2026-03-09")
        self.assertIsNone(self._entry(1002).end_date)

    def test_planning_games_have_no_dates(self):
        # Back on the backlog to play again: the old start date is not a plan.
        self._add(
            _game(1, "backlog"),
            igdb_id=1001,
            dates={
                "started": {"on": "2021-04-02", "clue": None},
                "beaten": {"on": None, "clue": None},
                "completed": {"on": None, "clue": None},
                "dropped": {"on": None, "clue": None},
            },
        )

        self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.status, Status.PLANNING.value)
        self.assertIsNone(entry.start_date)
        self.assertIsNone(entry.end_date)

    def test_unchanged_games_are_not_read_or_written_again(self):
        self._add(_game(1, "playing"), igdb_id=1001)
        self._sync()
        updated_at = self._entry(1001).updated_at

        counts, _ = self._sync()

        self.assertEqual(self._detail_requests(), [])
        self.assertEqual(counts.get("skipped"), 1)
        self.assertEqual(self._entry(1001).updated_at, updated_at)

    def test_more_play_updates_the_time_and_keeps_floppy_edits(self):
        game = self._add(
            _game(1, "playing", rating=6, notes="From Vestigo"), igdb_id=1001
        )
        self._sync()
        Game.objects.filter(user=self.user).update(score=8, notes="Mine")

        game.update(minutes=900, last_played_at=NOW_MS, updated_at=NOW_MS)
        self.details[1] = _detail(game, igdb_id=1001)
        self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.progress, 900)
        self.assertEqual(entry.score, 8)
        self.assertEqual(entry.notes, "Mine")

    def test_a_rating_and_notes_changed_in_vestigo_replace_the_ones_it_sent(self):
        game = self._add(
            _game(1, "playing", rating=6.5, notes="First go"),
            igdb_id=1001,
        )
        self._sync()

        game.update(rating=9, notes="Second go", updated_at=NOW_MS)
        self.details[1] = _detail(game, igdb_id=1001)
        self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.score, 9)
        self.assertEqual(entry.notes, "Second go")

    def test_a_game_deleted_in_floppy_stays_deleted_until_vestigo_changes(self):
        game = self._add(_game(1, "playing"), igdb_id=1001)
        self._sync()
        Game.objects.filter(user=self.user).delete()

        self._sync()
        self.assertFalse(Game.objects.filter(user=self.user).exists())

        game.update(minutes=700, last_played_at=NOW_MS)
        self.details[1] = _detail(game, igdb_id=1001)
        self._sync()
        self.assertEqual(self._entry(1001).progress, 700)

    def test_connecting_again_reads_every_game_and_keeps_floppy_edits(self):
        self._add(_game(1, "playing", rating=6, notes="From Vestigo"), igdb_id=1001)
        self._add(_game(2, "playing"), igdb_id=1002)
        self._add(_game(3, "playing"), igdb_id=1003)
        self._sync()
        Game.objects.filter(user=self.user, item__media_id="1001").update(
            score=8, notes="Mine", status=Status.DROPPED.value
        )
        self._entry(1002).delete()
        updated_at = self._entry(1003).updated_at

        # Disconnecting removes the account and keeps the links.
        self.account.delete()
        self.account = VestigoAccount.objects.create(
            user=self.user,
            base_url="http://vestigo.local:7720/",
            api_key=helpers.encrypt("vg_token"),
        )
        counts, _ = self._sync()

        self.assertEqual(len(self._detail_requests()), 3)
        self.assertEqual(counts.get("created"), 1)
        self.assertEqual(self._entry(1002).progress, 600)
        entry = self._entry(1001)
        self.assertEqual((entry.score, entry.notes), (8, "Mine"))
        self.assertEqual(entry.status, Status.DROPPED.value)
        self.assertEqual(self._entry(1003).updated_at, updated_at)
        self.assertEqual(Game.objects.filter(user=self.user).count(), 3)

        # From then on only changes are read again.
        self._sync()
        self.assertEqual(self._detail_requests(), [])

    def test_play_without_a_vestigo_status_does_not_reopen_a_finished_game(self):
        game = self._add(_game(1, "unset"), igdb_id=1001)
        self._sync()
        Game.objects.filter(user=self.user).update(status=Status.COMPLETED.value)

        game.update(minutes=900, recent_minutes=60, last_played_at=NOW_MS)
        self.details[1] = _detail(game, igdb_id=1001)
        self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.status, Status.COMPLETED.value)
        self.assertEqual(entry.progress, 900)

    def test_a_status_chosen_in_vestigo_after_floppy_still_applies(self):
        game = self._add(_game(1, "paused"), igdb_id=1001)
        self._sync()

        game.update(
            status="playing",
            last_played_at=int(
                (datetime.now(tz=UTC) + timedelta(minutes=1)).timestamp() * 1000,
            ),
        )
        self.details[1] = _detail(game, igdb_id=1001)
        self._sync()

        self.assertEqual(self._entry(1001).status, Status.IN_PROGRESS.value)

    def test_a_status_set_in_vestigo_applies_without_new_play(self):
        game = self._add(_game(1, "unset", recent=0), igdb_id=1001)
        self._sync()
        self.assertEqual(self._entry(1001).status, Status.PAUSED.value)

        game.update(status="dropped", rating=4, updated_at=NOW_MS)
        self.details[1] = _detail(game, igdb_id=1001)
        self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.status, Status.DROPPED.value)
        self.assertEqual(entry.score, 4)

    def test_a_status_set_in_floppy_stands_while_vestigo_keeps_its_own(self):
        game = self._add(_game(1, "playing"), igdb_id=1001)
        self._sync()
        entry = self._entry(1001)
        entry.status = Status.PAUSED.value
        entry.save()

        game.update(rating=7, updated_at=NOW_MS)
        self.details[1] = _detail(game, igdb_id=1001)
        self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.status, Status.PAUSED.value)
        self.assertEqual(entry.score, 7)

    def test_a_tracked_game_is_updated_not_duplicated(self):
        item = Item.objects.create(
            media_id="1001",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Game 1",
        )
        Game.objects.create(
            user=self.user,
            item=item,
            status=Status.IN_PROGRESS.value,
            progress=100,
        )
        self._add(_game(1, "playing", minutes=640), igdb_id=1001)

        self._sync()

        self.assertEqual(Game.objects.filter(user=self.user).count(), 1)
        self.assertEqual(self._entry(1001).progress, 640)

    def test_two_vestigo_games_that_are_one_game_here_keep_the_most_played(self):
        # Two editions Vestigo keeps apart, matched to the same IGDB game.
        small = self._add(_game(2, "unset", minutes=300, recent=30), igdb_id=1001)
        self._add(_game(1, "completed", minutes=3000, rating=10), igdb_id=1001)

        _, warnings = self._sync()

        entry = self._entry(1001)
        self.assertEqual(entry.progress, 3000)
        self.assertEqual(entry.status, Status.COMPLETED.value)
        self.assertEqual(entry.score, 10)
        self.assertIn("Game 2 was not synced", warnings)
        self.assertIn("Game 1", warnings)

        # More play of the smaller one still leaves the entry alone ...
        self._change(small, igdb_id=1001, minutes=400)
        self._sync()
        self.assertEqual(self._entry(1001).progress, 3000)

        # ... and a run with nothing new reads no details and warns of nothing.
        counts, warnings = self._sync()
        self.assertEqual(self._detail_requests(), [])
        self.assertEqual(counts.get("skipped"), 2)
        self.assertEqual(warnings, "")

    def test_the_other_game_takes_over_once_it_has_more_play(self):
        self._add(_game(1, "playing", minutes=3000), igdb_id=1001)
        small = self._add(_game(2, "playing", minutes=300), igdb_id=1001)
        self._sync()

        self._change(small, igdb_id=1001, minutes=3100)
        _, warnings = self._sync()

        self.assertEqual(self._entry(1001).progress, 3100)
        self.assertEqual(warnings, "")
        self.assertEqual(Game.objects.filter(user=self.user).count(), 1)

    def test_equal_play_keeps_the_game_vestigo_has_had_longer(self):
        self._add(_game(2, "paused", minutes=600), igdb_id=1001)
        self._add(_game(1, "playing", minutes=600), igdb_id=1001)

        self._sync()

        self.assertEqual(self._entry(1001).status, Status.IN_PROGRESS.value)

    def test_a_game_vestigo_no_longer_lists_does_not_hold_the_other_back(self):
        big = self._add(_game(1, "playing", minutes=3000), igdb_id=1001)
        small = self._add(_game(2, "playing", minutes=300), igdb_id=1001)
        self._sync()

        # Deleted or hidden in Vestigo: it is gone from the list.
        self.games.remove(big)
        self._change(small, igdb_id=1001, minutes=350)
        _, warnings = self._sync()

        self.assertEqual(self._entry(1001).progress, 350)
        self.assertEqual(warnings, "")

    def test_a_game_without_an_igdb_id_is_found_by_title(self):
        self._add(_game(1, "playing"))
        found = {"media_id": 4242, "title": "Game One", "image": "https://igdb/1.jpg"}
        importer_init = vestigo.VestigoImporter.__init__

        def init(importer, user):
            importer_init(importer, user)
            importer.enable_provider_enrichment = True

        with (
            patch.object(vestigo.VestigoImporter, "__init__", init),
            patch(
                "app.providers.services.search",
                return_value={"results": [found]},
            ) as search,
        ):
            self._sync()

        self.assertEqual(search.call_args.args[1], "Game 1")
        self.assertEqual(search.call_args.kwargs["source"], Sources.IGDB.value)
        entry = self._entry(4242)
        self.assertEqual(entry.item.title, "Game One")

    def test_a_search_outage_skips_the_game_until_the_next_run(self):
        self._add(_game(1, "playing"))
        importer_init = vestigo.VestigoImporter.__init__

        def init(importer, user):
            importer_init(importer, user)
            importer.enable_provider_enrichment = True

        with (
            patch.object(vestigo.VestigoImporter, "__init__", init),
            patch(
                "app.providers.services.search",
                side_effect=services.ProviderAPIError(Sources.IGDB.value, None),
            ),
        ):
            counts, warnings = self._sync()

        self.assertEqual(counts.get("skipped"), 1)
        self.assertIn("Could not match Vestigo item Game 1", warnings)
        self.assertFalse(Game.objects.filter(user=self.user).exists())
        self.assertFalse(VestigoGameLink.objects.exists())

    def test_without_igdb_keys_matched_games_sync_and_the_rest_wait(self):
        self._add(_game(1, "playing"), igdb_id=1001)
        self._add(_game(2, "playing"))
        self._add(_game(3, "playing"))
        importer_init = vestigo.VestigoImporter.__init__

        def init(importer, user):
            importer_init(importer, user)
            importer.enable_provider_enrichment = True

        with (
            patch.object(vestigo.VestigoImporter, "__init__", init),
            patch(
                "app.providers.services.search",
                side_effect=services.ProviderNotConfiguredError(
                    Sources.IGDB.value,
                    "IGDB is not configured.",
                ),
            ),
        ):
            counts, warnings = self._sync()

        self.assertEqual(counts.get("created"), 1)
        self.assertEqual(self._entry(1001).progress, 600)
        # Said once, not once per game, and no manual copies are made.
        self.assertEqual(warnings.count("IGDB is not set up in Floppy"), 1)
        self.assertEqual(Game.objects.filter(user=self.user).count(), 1)

    def test_an_unknown_game_becomes_a_manual_entry(self):
        self._add(_game(1, "playing", title="Homebrew Thing"))
        self._add(_game(2, "playing", title="No Cover", cover_url=None))

        self._sync()

        entry = Game.objects.get(user=self.user, item__title="Homebrew Thing")
        self.assertEqual(entry.item.source, Sources.MANUAL.value)
        self.assertEqual(entry.item.image, "https://cdn.example/1.jpg")
        # Without a cover it gets the placeholder, as one added by hand does.
        entry = Game.objects.get(user=self.user, item__title="No Cover")
        self.assertEqual(entry.item.source, Sources.MANUAL.value)
        self.assertEqual(entry.item.image, settings.IMG_NONE)

    def test_pages_through_a_large_library(self):
        for game_id in range(1, 4):
            self._add(_game(game_id, "playing"), igdb_id=1000 + game_id)

        with patch.object(vestigo, "PAGE_SIZE", 2):
            self._sync()

        self.assertEqual(Game.objects.filter(user=self.user).count(), 3)

    def test_a_cover_only_vestigo_can_serve_is_left_for_floppy_to_find(self):
        # Vestigo serves some covers itself, at a path that needs its token.
        self._add(_game(1, "playing", cover_url="/api/v1/covers/1"), igdb_id=1001)
        self._add(_game(2, "playing", cover_url=None), igdb_id=1002)
        # Nor is an address only the home network can open.
        local = "http://192.168.1.20:7720/covers/3.jpg"
        self._add(_game(3, "playing", cover_url=local), igdb_id=1003)
        self._add(_game(4, "playing"), igdb_id=1004)

        self._sync()

        self.assertEqual(self._entry(1001).item.image, settings.IMG_NONE)
        self.assertEqual(self._entry(1002).item.image, settings.IMG_NONE)
        self.assertEqual(self._entry(1003).item.image, settings.IMG_NONE)
        self.assertEqual(self._entry(1004).item.image, "https://cdn.example/4.jpg")

    def test_one_game_vestigo_cannot_answer_for_does_not_stop_the_others(self):
        self._add(_game(1, "playing", minutes=900), igdb_id=1001)
        self._add(_game(2, "playing", minutes=600), igdb_id=1002)
        self._add(_game(3, "playing", minutes=300), igdb_id=1003)
        # Deleted in Vestigo after the list was read: its detail answers 404.
        gone = self.details.pop(1)

        counts, warnings = self._sync()

        self.assertEqual(counts.get("created"), 2)
        self.assertEqual(warnings, "Could not read Game 1 from Vestigo")
        self.assertFalse(Game.objects.filter(item__media_id="1001").exists())

        # Nothing was remembered for it, so the next run reads it again.
        self.details[1] = gone
        counts, warnings = self._sync()

        self.assertEqual(self._entry(1001).progress, 900)
        self.assertEqual(warnings, "")
        self.assertEqual(len(self._detail_requests()), 1)

    def test_a_server_that_stops_answering_fails_the_run(self):
        for game_id in range(1, 6):
            self._add(_game(game_id, "playing"), igdb_id=1000 + game_id)
        self.details.clear()

        with self.assertRaises(helpers.MediaImportError):
            self._sync()

        # It gave up after three in a row rather than ask for all five.
        self.assertEqual(len(self._detail_requests()), 3)
        self.assertFalse(Game.objects.filter(user=self.user).exists())

    def test_a_token_rejected_part_way_fails_the_run_at_once(self):
        self._add(_game(1, "playing"), igdb_id=1001)
        self._add(_game(2, "playing"), igdb_id=1002)

        def answer(url, **kwargs):
            if "/games/" in url:
                self.requests.append((url, kwargs))
                return _response({"error": "Unauthorized"}, status_code=401)
            return self._get(url, **kwargs)

        with (
            patch(
                "integrations.imports.reading_server.requests.get",
                side_effect=answer,
            ),
            self.assertRaises(helpers.ConnectionAuthError),
        ):
            vestigo.importer(None, self.user, "new")

        self.assertEqual(len(self._detail_requests()), 1)
        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)

    def test_an_answer_that_is_not_vestigos_fails_the_run_plainly(self):
        with (
            patch(
                "integrations.imports.reading_server.requests.get",
                return_value=_response(["not", "a", "library"]),
            ),
            self.assertRaisesMessage(helpers.MediaImportError, "unreadable response"),
        ):
            vestigo.importer(None, self.user, "new")

    def test_rejected_token_marks_the_connection_broken(self):
        with (
            patch(
                "integrations.imports.reading_server.requests.get",
                return_value=_response({"error": "Unauthorized"}, status_code=401),
            ),
            self.assertRaises(helpers.ConnectionAuthError),
        ):
            vestigo.importer(None, self.user, "new")

        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)

    def test_links_are_kept_apart_per_server(self):
        self._add(_game(1, "playing"), igdb_id=1001)

        self._sync()

        link = VestigoGameLink.objects.get(user=self.user)
        self.assertEqual(link.vestigo_game_id, "http://vestigo.local:7720::1")


class VestigoClientTests(TestCase):
    """Cover the address forms and the connection check."""

    def test_api_path_and_sub_path_are_accepted(self):
        client = vestigo.VestigoClient("https://home.example/vestigo/api/v1/", "t")
        self.assertEqual(client.base_url, "https://home.example/vestigo")

    def test_healthcheck_refuses_a_server_that_is_not_vestigo(self):
        with (
            patch(
                "integrations.imports.reading_server.requests.get",
                return_value=_response({"status": "ok"}),
            ),
            self.assertRaisesMessage(
                helpers.MediaImportError, "not answer as a Vestigo"
            ),
        ):
            vestigo.VestigoClient("http://other.local", "t").healthcheck()


class VestigoViewTests(TestCase):
    """Cover connecting, the provider tabs and disconnecting."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="vestigo-view",
            password="test-password",
        )
        self.client.force_login(self.user)

    def test_connect_saves_encrypted_token_and_schedules_then_disconnects(self):
        def answer(url, **_kwargs):
            if url.endswith("/health"):
                return _response({"ok": True, "app": "vestigo"})
            return _response({"total": 0, "items": []})

        with (
            patch(
                "integrations.imports.reading_server.requests.get",
                side_effect=answer,
            ) as get,
            patch("integrations.tasks.import_vestigo.delay"),
        ):
            self.client.post(
                reverse("vestigo_connect"),
                {"base_url": "http://vestigo.local:7720/", "api_key": "vg_token"},
            )

        self.assertEqual(
            [call.args[0] for call in get.call_args_list],
            [
                "http://vestigo.local:7720/api/v1/health",
                "http://vestigo.local:7720/api/v1/games",
            ],
        )
        account = VestigoAccount.objects.get(user=self.user)
        self.assertNotEqual(account.api_key, "vg_token")
        self.assertEqual(helpers.decrypt(account.api_key), "vg_token")
        self.assertTrue(
            PeriodicTask.objects.filter(task="Import from Vestigo (Recurring)"),
        )

        self.client.post(reverse("vestigo_disconnect"))

        self.assertFalse(VestigoAccount.objects.exists())
        self.assertFalse(
            PeriodicTask.objects.filter(task="Import from Vestigo (Recurring)"),
        )

    def test_provider_tabs_show_setup_and_sync(self):
        url = reverse("provider_detail", args=["vestigo"])

        connection = self.client.get(f"{url}?tab=connection")
        self.assertContains(
            connection, "open Settings, API tokens, and choose New token"
        )

        VestigoAccount.objects.create(
            user=self.user,
            base_url="http://vestigo.local:7720",
            api_key=helpers.encrypt("vg_token"),
        )
        imports = self.client.get(f"{url}?tab=import")
        model = imports.context["provider_detail"]
        self.assertTrue(model["connection"]["canSync"])
        self.assertEqual(model["accountImport"]["syncLabel"], "Sync now")
        self.assertContains(imports, "Every 15 minutes")
        self.assertContains(imports, "A game updates only when it changes in Vestigo")
