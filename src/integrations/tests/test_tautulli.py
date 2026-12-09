"""Tautulli connection, history import and webhook, against fake API responses.

The fake follows Tautulli's documented ``/api/v2`` envelopes; no live server.
"""

import json
import time
from datetime import UTC, datetime
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django_celery_beat.models import PeriodicTask

from app import log_safety
from app.models import (
    TV,
    DeletedMedia,
    Episode,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    PlaybackProgress,
    Season,
    Sources,
    Status,
)
from integrations import tasks
from integrations.imports import helpers, tautulli
from integrations.models import TautulliAccount, TautulliImportedPlay

API_KEY = "tautulli-secret-key"  # pragma: allowlist secret
SERVER_ID = "plex-server-1"
BASE = datetime(2021, 3, 4, 20, 0, tzinfo=UTC)
MOVIE_ID = "550"
SHOW_ID = "1396"


def stamp(minutes=0, days=0):
    """Return a Unix time offset from the base moment."""
    return int(BASE.timestamp()) + minutes * 60 + days * 86400


def recent(days):
    """Return a Unix time that many days before now."""
    return int(time.time()) - days * 86400


def row(row_id, *, stopped=None, **overrides):
    """Build one ``get_history`` row for the movie."""
    stopped = stopped if stopped is not None else stamp(139)
    data = {
        "row_id": row_id,
        "reference_id": row_id,
        "user_id": 12345,
        "media_type": "movie",
        "rating_key": 100,
        "parent_rating_key": "",
        "grandparent_rating_key": "",
        "guid": "plex://movie/abc",
        "title": "Fight Club",
        "full_title": "Fight Club",
        "grandparent_title": "",
        "year": 1999,
        "media_index": "",
        "parent_media_index": "",
        "date": stopped - 8340,
        "started": stopped - 8340,
        "stopped": stopped,
        "play_duration": 8340,
        "percent_complete": 99,
        "watched_status": 1,
        "live": 0,
    }
    data.update(overrides)
    return data


def episode_row(row_id, number, *, stopped=None, **overrides):
    """Build one ``get_history`` row for an episode."""
    fields = {
        "media_type": "episode",
        "rating_key": 200 + number,
        "grandparent_rating_key": 300,
        "guid": f"plex://episode/{number}",
        "title": f"Episode {number}",
        "full_title": f"Breaking Bad - Episode {number}",
        "grandparent_title": "Breaking Bad",
        "year": 2008,
        "media_index": number,
        "parent_media_index": 1,
    }
    fields.update(overrides)
    return row(row_id, stopped=stopped or stamp(47 * number), **fields)


class Response:
    """The part of ``requests.Response`` the client reads."""

    def __init__(self, data=None, *, result="success", message=None, status=200):
        """Wrap data in Tautulli's envelope."""
        self.status_code = status
        self._body = {
            "response": {"result": result, "message": message, "data": data},
        }

    def json(self):
        """Return the envelope."""
        return self._body


class FakeTautulli:
    """Answer ``send_to_self_hosted_pinned`` like a Tautulli server."""

    def __init__(self):
        """Start with one movie, one show and two household users."""
        self.history = []
        self.api_key = API_KEY
        self.server_id = SERVER_ID
        self.header_auth = True
        self.page_limit = None
        self.plex_up = True
        self.calls = []
        self.metadata = {
            "100": {
                "guid": "plex://movie/abc",
                "guids": [f"tmdb://{MOVIE_ID}", "imdb://tt0137523"],
                "duration": "8340000",
            },
            "300": {"guid": "plex://show/xyz", "guids": [f"tmdb://{SHOW_ID}"]},
        }

    def __call__(self, method, url, *, params, headers, **kwargs):
        """Serve one command."""
        self.calls.append((method, url, dict(params), dict(headers)))
        sent = headers.get("X-Api-Key") if self.header_auth else None
        if (sent or params.get("apikey")) != self.api_key:
            return Response(result="error", message="Invalid apikey", status=401)
        command = params["cmd"]
        if command == "get_server_info":
            return Response({"pms_identifier": self.server_id, "pms_name": "Den"})
        if command == "get_tautulli_info":
            return Response({"tautulli_version": "v2.15.0"})
        if command == "get_user_names":
            return Response(
                [
                    {"user_id": 0, "friendly_name": "Local"},
                    {"user_id": 12345, "friendly_name": "Sam"},
                    {"user_id": 999, "friendly_name": "Housemate"},
                ],
            )
        if command == "server_status":
            return Response({"connected": self.plex_up})
        if command == "get_metadata":
            key = str(params["rating_key"])
            if self.plex_up and key in self.metadata:
                return Response(self.metadata[key])
            # Tautulli's answer for a deleted item, and for any item while it
            # cannot reach Plex.
            return Response(
                {},
                result="error",
                message=f"Unable to retrieve metadata for rating_key '{key}'",
                status=400,
            )
        rows = [
            entry
            for entry in self.history
            if str(entry["user_id"]) == str(params["user_id"])
            and (
                "after" not in params
                or datetime.fromtimestamp(entry["date"], tz=UTC).date().isoformat()
                >= params["after"]
            )
        ]
        start = params["start"]
        length = self.page_limit or params["length"]
        return Response(
            {"recordsFiltered": len(rows), "data": rows[start : start + length]},
        )

    def commands(self, name):
        """Return the parameters of every call to one command."""
        return [params for _m, _u, params, _h in self.calls if params["cmd"] == name]


def season_payload(numbers=(1, 2, 3)):
    """Return TMDB-shaped metadata for season one."""
    return {
        "title": "Breaking Bad",
        "image": "show.jpg",
        "season/1": {
            "title": "Breaking Bad",
            "image": "season.jpg",
            "season_number": 1,
            "episodes": [
                {"episode_number": number, "runtime": 47, "still_path": None}
                for number in numbers
            ],
        },
    }


def fake_metadata(media_type, media_id, source, *args, **kwargs):
    """Stand in for the metadata provider."""
    if media_type == MediaTypes.MOVIE.value:
        return {"title": "Fight Club", "image": "movie.jpg", "max_progress": 1}
    if media_type == "tv_with_seasons":
        return season_payload()
    if media_type == MediaTypes.SEASON.value:
        return season_payload()["season/1"]
    return {
        "title": "Breaking Bad",
        "image": "show.jpg",
        "max_progress": 3,
        "related": {"seasons": []},
        "details": {"seasons": 1},
    }


class TautulliTestCase(TestCase):
    """Connected account, fake server and fake metadata provider."""

    def setUp(self):
        """Create a user mapped to Plex user 12345."""
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="viewer",
            password="pass12345",  # pragma: allowlist secret
        )
        self.server = FakeTautulli()
        patches = [
            patch(
                "integrations.tautulli_api.send_to_self_hosted_pinned",
                self.server,
            ),
            patch(
                "app.providers.services.get_media_metadata",
                side_effect=fake_metadata,
            ),
            patch(
                "app.providers.tmdb.tv_with_seasons",
                return_value=season_payload(),
            ),
            patch("app.providers.tmdb.find", return_value={}),
            patch("app.providers.tmdb.search", return_value={"results": []}),
            patch("integrations.tautulli_api.time.sleep"),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_account(self, **overrides):
        """Save a connected, mapped account."""
        fields = {
            "user": self.user,
            "base_url": "http://tautulli.local:8181/tautulli",
            "api_key": helpers.encrypt(API_KEY),
            "server_id": SERVER_ID,
            "tautulli_user_id": "12345",
            "tautulli_username": "Sam",
            "webhook_token": "hook-token",
        }
        fields.update(overrides)
        return TautulliAccount.objects.create(**fields)

    def run_import(self, identifier=None):
        """Run the importer once."""
        return tautulli.importer(identifier, self.user, "new")


class TautulliImportTests(TautulliTestCase):
    """History rows become plays exactly once."""

    def test_imports_years_of_movie_and_episode_plays_across_pages(self):
        account = self.make_account()
        self.server.page_limit = 2
        self.server.history = [
            row(1),
            episode_row(2, 1),
            episode_row(3, 2),
            row(4, stopped=stamp(days=700)),
        ]

        counts, warnings = self.run_import()

        self.assertEqual(counts, {"movie": 2, "episode": 2})
        self.assertEqual(warnings, "")
        self.assertEqual(
            sorted(MoviePlay.objects.values_list("end_date", flat=True)),
            [
                datetime.fromtimestamp(stamp(139), tz=UTC),
                datetime.fromtimestamp(stamp(days=700), tz=UTC),
            ],
        )
        self.assertEqual(Episode.objects.count(), 2)
        self.assertEqual(
            set(Episode.objects.values_list("entry_source", flat=True)),
            {"tautulli"},
        )
        history = self.server.commands("get_history")
        self.assertEqual([call["start"] for call in history], [0, 2])
        self.assertEqual(history[0]["grouping"], 0)
        self.assertEqual(history[0]["user_id"], "12345")
        # One metadata lookup per title, not per play.
        self.assertEqual(
            sorted(c["rating_key"] for c in self.server.commands("get_metadata")),
            ["100", "300"],
        )
        account.refresh_from_db()
        self.assertIsNotNone(account.history_synced_at)
        self.assertEqual(account.last_error_message, "")

    def test_rerun_adds_nothing_and_does_not_restore_a_deleted_play(self):
        self.make_account()
        self.server.history = [row(1), episode_row(2, 1)]
        self.run_import()

        self.assertEqual(self.run_import("full")[0], {"movie": 0, "episode": 0})
        MoviePlay.objects.all().delete()
        Movie.objects.all().delete()
        counts, _warnings = self.run_import("full")

        self.assertEqual(counts, {"movie": 0, "episode": 0})
        self.assertFalse(MoviePlay.objects.exists())
        self.assertEqual(Episode.objects.count(), 1)

    def test_catch_up_rereads_a_week_and_full_import_reads_everything(self):
        account = self.make_account(history_synced_at=datetime(2024, 5, 10, tzinfo=UTC))
        self.run_import()
        self.assertEqual(self.server.commands("get_history")[-1]["after"], "2024-05-03")

        self.run_import("full")
        self.assertNotIn("after", self.server.commands("get_history")[-1])
        account.refresh_from_db()
        self.assertGreater(account.history_synced_at.year, 2024)

    def test_resumed_session_counts_once_and_rewatch_counts_again(self):
        self.make_account()
        self.server.history = [
            row(1, stopped=stamp(50), watched_status=0.25, percent_complete=30),
            row(2, reference_id=1, stopped=stamp(140)),
            row(3, reference_id=1, stopped=stamp(142)),
            # A back-to-back rewatch: its own reference id.
            row(4, stopped=stamp(270)),
        ]

        counts, _warnings = self.run_import()

        self.assertEqual(counts["movie"], 2)
        self.assertEqual(MoviePlay.objects.count(), 2)

    def test_skims_live_music_and_other_users_are_left_out(self):
        self.make_account()
        self.server.history = [
            # One percent of a film is under the media-server stop minimum.
            row(1, watched_status=0, percent_complete=1),
            row(2, watched_status=0, percent_complete=0),
            row(3, live=1),
            row(4, media_type="track"),
            row(5, user_id=999),
        ]

        counts, _warnings = self.run_import()

        self.assertEqual(counts, {"movie": 0, "episode": 0})
        self.assertFalse(Movie.objects.exists())
        self.assertFalse(TautulliImportedPlay.objects.exists())

    def test_recent_unfinished_sessions_are_in_progress_with_a_resume_point(self):
        self.make_account()
        self.server.history = [
            row(1, stopped=recent(2), watched_status=0.25, percent_complete=25),
            episode_row(
                2,
                1,
                stopped=recent(3),
                watched_status=0.5,
                percent_complete=50,
            ),
        ]

        counts, _warnings = self.run_import()

        self.assertEqual(counts, {"movie": 1, "episode": 1})
        movie = Movie.objects.get()
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertIsNone(movie.end_date)
        self.assertFalse(MoviePlay.objects.exists())
        self.assertFalse(Episode.objects.exists())
        self.assertEqual(Season.objects.get().status, Status.IN_PROGRESS.value)
        self.assertEqual(
            sorted(
                PlaybackProgress.objects.values_list("position_seconds", "completed"),
            ),
            [(1410, False), (2085, False)],
        )
        self.assertEqual(self.run_import("full")[0], {"movie": 0, "episode": 0})

    def test_titles_untouched_for_30_days_are_paused(self):
        self.make_account()
        self.server.history = [
            row(1, watched_status=0.25, percent_complete=25),
            episode_row(2, 1),
        ]

        self.run_import()

        self.assertEqual(Movie.objects.get().status, Status.PAUSED.value)
        self.assertEqual(TV.objects.get().status, Status.PAUSED.value)
        self.assertEqual(Season.objects.get().status, Status.PAUSED.value)
        self.assertEqual(Episode.objects.count(), 1)
        self.assertEqual(PlaybackProgress.objects.count(), 1)

    def test_a_recent_session_picks_a_paused_title_back_up(self):
        self.make_account()
        self.server.history = [
            row(1, watched_status=0.25, percent_complete=25),
            episode_row(2, 1),
        ]
        self.run_import()
        self.server.history += [
            row(3, stopped=recent(1), watched_status=0.5, percent_complete=50),
            episode_row(4, 2, stopped=recent(1)),
        ]

        self.run_import("full")

        self.assertEqual(Movie.objects.get().status, Status.IN_PROGRESS.value)
        self.assertEqual(TV.objects.get().status, Status.IN_PROGRESS.value)
        self.assertEqual(Season.objects.get().status, Status.IN_PROGRESS.value)
        self.assertEqual(PlaybackProgress.objects.get().position_seconds, 4170)

    def test_finishing_later_completes_the_in_progress_title(self):
        self.make_account()
        self.server.history = [row(1, watched_status=0.25, percent_complete=25)]
        self.run_import()
        self.server.history.append(row(2, reference_id=1, stopped=stamp(days=1)))

        counts, _warnings = self.run_import("full")

        self.assertEqual(counts["movie"], 1)
        movie = Movie.objects.get()
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.plays.count(), 1)
        self.assertTrue(PlaybackProgress.objects.get().completed)

    def test_a_film_abandoned_then_watched_is_counted_once(self):
        self.make_account()
        self.server.history = [
            row(1, stopped=stamp(), watched_status=0.25, percent_complete=25),
            row(2, stopped=stamp(days=200)),
        ]

        self.assertEqual(self.run_import()[0]["movie"], 1)

    def test_dropped_stays_dropped_but_keeps_the_position(self):
        self.make_account()
        item = Item.objects.create(
            media_id=MOVIE_ID,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Fight Club",
            image="",
        )
        Movie.objects.create(item=item, user=self.user, status=Status.DROPPED.value)
        self.server.history = [
            row(1, stopped=recent(1), watched_status=0.5, percent_complete=50),
        ]

        self.run_import()

        self.assertEqual(Movie.objects.get().status, Status.DROPPED.value)
        self.assertEqual(PlaybackProgress.objects.get().position_seconds, 4170)

    def test_an_old_partial_session_before_a_finish_offers_no_resume(self):
        self.make_account()
        self.server.history = [row(1, stopped=stamp(days=30))]
        self.run_import()
        self.server.history.insert(
            0,
            row(2, watched_status=0.5, percent_complete=50),
        )

        self.run_import("full")

        self.assertEqual(Movie.objects.get().status, Status.COMPLETED.value)
        self.assertTrue(PlaybackProgress.objects.get().completed)

    def test_ignores_rows_of_another_user_even_if_the_server_returns_them(self):
        account = self.make_account()
        run = tautulli.TautulliImporter(self.user, account, None)

        run._row(row(1, user_id=999), set())

        self.assertFalse(Movie.objects.exists())

    def test_old_duration_field_dates_a_row_without_a_stop_time(self):
        self.assertEqual(
            tautulli.finished_at({"started": stamp(), "duration": 600}),
            datetime.fromtimestamp(stamp(10), tz=UTC),
        )
        self.assertEqual(
            tautulli.finished_at(
                {"started": stamp(), "play_duration": 60, "paused_counter": 900},
            ),
            datetime.fromtimestamp(stamp(1), tz=UTC),
        )

    def test_play_already_recorded_by_plex_is_not_doubled(self):
        self.make_account()
        item = Item.objects.create(
            media_id=MOVIE_ID,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Fight Club",
            image="",
        )
        # The Plex webhook scrobbled at 90%, before playback stopped.
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=datetime.fromtimestamp(stamp(125), tz=UTC),
            score=7,
            notes="mine",
        )
        self.server.history = [row(1), row(2, stopped=stamp(days=30))]

        counts, _warnings = self.run_import()

        self.assertEqual(counts["movie"], 1)
        movie.refresh_from_db()
        self.assertEqual((movie.score, movie.notes), (7, "mine"))
        self.assertEqual(movie.plays.count(), 2)
        self.assertEqual(movie.plays.filter(entry_source="tautulli").count(), 1)

    def test_deleted_media_is_not_recreated(self):
        self.make_account()
        for media_type, media_id in (("movie", MOVIE_ID), ("tv", SHOW_ID)):
            DeletedMedia.objects.create(
                user=self.user,
                media_type=media_type,
                source=Sources.TMDB.value,
                media_id=media_id,
            )
        self.server.history = [row(1), episode_row(2, 1)]

        _counts, warnings = self.run_import()

        self.assertFalse(Movie.objects.exists())
        self.assertFalse(Season.objects.exists())
        self.assertIn("deleted in Floppy", warnings)

    def test_legacy_guid_resolves_an_item_deleted_from_plex(self):
        self.make_account()
        self.server.metadata = {}
        self.server.history = [
            row(1, guid=f"com.plexapp.agents.themoviedb://{MOVIE_ID}?lang=en"),
        ]

        self.assertEqual(self.run_import()[0]["movie"], 1)

    def test_deleted_items_do_not_stop_the_rest_of_the_import(self):
        account = self.make_account()
        del self.server.metadata["300"]
        self.server.history = [
            episode_row(1, 1),
            row(2, rating_key=8122, title="Gone", full_title="Gone"),
            row(3),
        ]

        counts, warnings = self.run_import()

        self.assertEqual(counts, {"movie": 1, "episode": 0})
        self.assertIn("Breaking Bad - Episode 1: no matching show.", warnings)
        self.assertIn("Gone: no matching movie.", warnings)
        account.refresh_from_db()
        self.assertIsNotNone(account.history_synced_at)

    def test_plex_being_down_fails_the_run_instead_of_skipping_history(self):
        account = self.make_account()
        self.server.plex_up = False
        self.server.history = [row(1)]

        with self.assertRaises(helpers.MediaImportError):
            self.run_import()

        account.refresh_from_db()
        self.assertEqual(account.last_error_message, "Tautulli cannot reach Plex.")
        self.assertIsNone(account.history_synced_at)
        self.assertFalse(account.connection_broken)
        self.assertFalse(TautulliImportedPlay.objects.exists())

    def test_unmatched_titles_are_reported_and_retried_later(self):
        self.make_account()
        self.server.metadata = {}
        self.server.history = [
            row(1, rating_key=555, title="Home Video", full_title="Home Video"),
            # No such episode on the metadata provider.
            episode_row(2, 9),
        ]

        counts, warnings = self.run_import()

        self.assertEqual(counts, {"movie": 0, "episode": 0})
        self.assertIn("Home Video: no matching movie.", warnings)
        self.assertIn("no matching show", warnings)
        self.assertFalse(Item.objects.exists())
        self.assertFalse(TautulliImportedPlay.objects.exists())

    def test_empty_history_succeeds(self):
        self.make_account()

        self.assertEqual(self.run_import(), ({"movie": 0, "episode": 0}, ""))

    def test_rejected_key_marks_the_connection_broken(self):
        account = self.make_account()
        self.server.api_key = "rotated"  # pragma: allowlist secret

        with self.assertRaises(helpers.ConnectionAuthError) as caught:
            self.run_import()

        account.refresh_from_db()
        self.assertTrue(account.connection_broken)
        self.assertNotIn(API_KEY, str(caught.exception))
        self.assertIsNone(account.history_synced_at)

    def test_unreachable_server_keeps_the_cursor_and_hides_the_key(self):
        account = self.make_account()
        error = requests.ConnectionError(f"url?apikey={API_KEY}")
        with (
            patch(
                "integrations.tautulli_api.send_to_self_hosted_pinned",
                side_effect=error,
            ),
            self.assertRaises(helpers.MediaImportError),
        ):
            self.run_import()

        account.refresh_from_db()
        self.assertFalse(account.connection_broken)
        self.assertIn("Could not reach Tautulli", account.last_error_message)
        self.assertNotIn(API_KEY, account.last_error_message)

    def test_another_plex_server_behind_the_same_address_stops_the_run(self):
        self.make_account()
        self.server.server_id = "other"
        self.server.history = [row(1)]

        with self.assertRaises(helpers.MediaImportError):
            self.run_import()

        self.assertFalse(Movie.objects.exists())

    def test_old_tautulli_takes_the_key_from_the_query_string(self):
        self.make_account()
        self.server.header_auth = False

        self.run_import()

        self.assertEqual(self.server.calls[-1][2]["apikey"], API_KEY)

    def test_concurrent_run_is_queued_again_instead_of_overlapping(self):
        self.make_account()
        cache.add(f"tautulli-import:{self.user.id}", 1, 60)

        self.assertIn("already running", tasks.import_tautulli(user_id=self.user.id))
        self.assertEqual(self.server.calls, [])


class TautulliViewTests(TautulliTestCase):
    """Connect, choose a user, receive webhooks and disconnect."""

    def setUp(self):
        """Sign in."""
        super().setUp()
        self.client.login(username="viewer", password="pass12345")  # pragma: allowlist secret

    def test_connect_imports_nothing_until_a_user_is_chosen(self):
        with patch("integrations.tasks.import_tautulli.delay") as delay:
            self.client.post(
                reverse("tautulli_connect"),
                {"base_url": "http://tautulli.local:8181/", "api_key": API_KEY},
            )
            account = TautulliAccount.objects.get(user=self.user)
            self.assertEqual(account.tautulli_user_id, "")
            self.assertEqual([u["name"] for u in account.users], ["Sam", "Housemate"])
            self.assertNotEqual(account.api_key, API_KEY)
            self.assertFalse(PeriodicTask.objects.filter(name__contains="Tautulli"))
            delay.assert_not_called()

            self.client.post(reverse("tautulli_user"), {"tautulli_user_id": "nobody"})
            delay.assert_not_called()
            self.client.post(reverse("tautulli_user"), {"tautulli_user_id": "12345"})

        delay.assert_called_once_with(user_id=self.user.id)
        account.refresh_from_db()
        self.assertEqual(account.tautulli_username, "Sam")
        self.assertEqual(
            PeriodicTask.objects.filter(task=tasks.TAUTULLI_RECURRING_TASK_NAME).count(),
            1,
        )

    def test_bad_key_is_not_saved(self):
        self.client.post(
            reverse("tautulli_connect"),
            {"base_url": "http://tautulli.local:8181", "api_key": "wrong"},  # pragma: allowlist secret
        )

        self.assertFalse(TautulliAccount.objects.exists())

    def test_provider_page_offers_the_user_picker_import_and_webhook(self):
        self.make_account(users=[{"id": "12345", "name": "Sam"}])
        page = reverse("provider_detail", args=["tautulli"])

        connection = self.client.get(f"{page}?tab=connection")
        self.assertContains(connection, "tautulli_user_id")
        self.assertNotContains(connection, API_KEY)
        tracking = self.client.get(f"{page}?tab=tracking")
        self.assertContains(tracking, "/webhook/tautulli/hook-token")
        self.assertContains(self.client.get(f"{page}?tab=import"), "Import all history")
        self.assertEqual(self.client.get(f"{page}?tab=overview").status_code, 200)
        self.assertEqual(self.client.get(f"{page}?tab=activity").status_code, 200)

    def test_disconnect_keeps_history(self):
        self.make_account()
        self.server.history = [row(1)]
        self.run_import()
        tasks.ensure_tautulli_schedule(self.user)

        self.client.post(reverse("tautulli_disconnect"))

        self.assertFalse(TautulliAccount.objects.exists())
        self.assertFalse(TautulliImportedPlay.objects.exists())
        self.assertFalse(PeriodicTask.objects.filter(name__contains="Tautulli"))
        self.assertEqual(MoviePlay.objects.count(), 1)

    def _hook(self, body, token="hook-token"):  # noqa: S107
        return self.client.post(
            reverse("tautulli_webhook", args=[token]),
            body if isinstance(body, str) else json.dumps(body),
            content_type="application/json",
        )

    def test_webhook_queues_one_delayed_sync_for_a_burst_of_events(self):
        self.client.logout()
        account = self.make_account()
        event = {"event": "watched", "server_id": SERVER_ID, "user_id": "12345"}
        with patch(
            "integrations.tasks.import_tautulli_recurring.apply_async",
        ) as queued:
            self.assertEqual(self._hook(event).status_code, 200)
            self.assertEqual(self._hook({**event, "event": "stop"}).status_code, 200)

        queued.assert_called_once_with(
            kwargs={"user_id": self.user.id},
            countdown=60,
        )
        account.refresh_from_db()
        self.assertIsNotNone(account.webhook_received_at)
        self.assertFalse(Movie.objects.exists())

    def test_webhook_ignores_other_users_and_rejects_bad_requests(self):
        self.make_account()
        with patch(
            "integrations.tasks.import_tautulli_recurring.apply_async",
        ) as queued:
            self.assertEqual(self._hook({"user_id": "999"}).status_code, 200)
            self.assertEqual(self._hook({"server_id": "other"}).status_code, 200)
            self.assertEqual(self._hook("not json{").status_code, 400)
            self.assertEqual(self._hook("[1]").status_code, 400)
            self.assertEqual(self._hook({}, token="wrong").status_code, 401)
            queued.assert_not_called()
            # A test notification leaves placeholders unfilled.
            self.assertEqual(self._hook({"user_id": "{user_id}"}).status_code, 200)
            queued.assert_called_once()

    def test_new_webhook_url_revokes_the_old_one(self):
        account = self.make_account()

        self.client.post(reverse("tautulli_webhook_reset"))

        account.refresh_from_db()
        self.assertNotEqual(account.webhook_token, "hook-token")
        self.assertEqual(self._hook({}).status_code, 401)

    def test_webhook_secret_is_redacted_from_logs(self):
        self.assertNotIn(
            "hook-token",
            log_safety.redact_secrets("POST /webhook/tautulli/hook-token 200"),
        )
