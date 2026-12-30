"""Tests for the RomM sync."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from app.models import Game, Item, MediaTypes, Sources, Status
from integrations.imports import helpers, romm
from integrations.models import RommAccount, RommPlaySession

REQUEST = "integrations.imports.reading_server.requests.get"


def _response(payload, status_code=200):
    from integrations.tests.recurring_sync_scenarios import _response as respond

    return respond(payload, status_code)


def _rom(rom_id, *, igdb_id=None, played_at=None, **extra):
    return {
        "id": rom_id,
        "name": f"Game {rom_id}",
        "igdb_id": igdb_id,
        "url_cover": f"https://cdn.example/{rom_id}.jpg",
        "rom_user": {"last_played": played_at.isoformat() if played_at else None},
        **extra,
    }


def _session(rom_id, started, minutes):
    return {
        "rom_id": rom_id,
        "start_time": started.isoformat(),
        "end_time": (started + timedelta(minutes=minutes)).isoformat(),
        "duration_ms": minutes * 60000,
    }


class FakeRomm:
    """Answers the RomM endpoints the sync reads."""

    def __init__(self, roms=(), sessions=()):
        """Hold the library and session history."""
        self.roms = {rom["id"]: rom for rom in roms}
        self.sessions = list(sessions)
        self.paths = []

    def __call__(self, url, **kwargs):
        """Answer one GET request."""
        path = url.split("/api", 1)[1]
        params = kwargs.get("params") or {}
        self.paths.append(path)
        offset, limit = params.get("offset", 0), params.get("limit", 1000)
        if path == "/heartbeat":
            return _response({"SYSTEM": {"VERSION": "5.4.0"}})
        if path == "/play-sessions":
            return _response(self.sessions[offset : offset + limit])
        if path == "/roms":
            roms = [r for r in self.roms.values() if r["rom_user"]["last_played"]]
            return _response({"items": roms[offset : offset + limit]})
        rom = self.roms.get(int(path.rsplit("/", 1)[1]))
        return _response(rom) if rom else _response({}, 404)


class RommImportTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="romm", password="x")
        RommAccount.objects.create(
            user=self.user,
            base_url="http://romm.local:8080/",
            api_key=helpers.encrypt("rmm_token"),
        )
        self.long_ago = timezone.now() - timedelta(days=90)

    def sync(self, server):
        with patch(REQUEST, side_effect=server):
            return romm.importer(None, self.user, "new")

    def games(self):
        return list(Game.objects.filter(user=self.user).order_by("start_date"))

    def test_each_session_becomes_a_dated_entry_once(self):
        server = FakeRomm(
            [_rom(1, igdb_id=1001, played_at=self.long_ago)],
            [
                _session(1, self.long_ago, 45),
                _session(1, self.long_ago + timedelta(days=1), 30),
            ],
        )
        counts, _ = self.sync(server)
        self.assertEqual(counts["created"], 2)
        first, second = self.games()
        self.assertEqual((first.progress, second.progress), (45, 30))
        self.assertEqual(first.start_date, self.long_ago)
        self.assertEqual(first.status, Status.PAUSED.value)
        self.assertEqual(first.item.media_id, "1001")
        self.assertEqual(first.entry_source, "romm")

        counts, _ = self.sync(server)
        self.assertEqual(counts["created"], 0)
        self.assertEqual(len(self.games()), 2)

        # A later upload of an older session is still picked up.
        server.sessions.append(_session(1, self.long_ago - timedelta(days=5), 10))
        counts, _ = self.sync(server)
        self.assertEqual(counts["created"], 1)

    def test_a_deleted_play_stays_deleted(self):
        server = FakeRomm(
            [_rom(1, igdb_id=1001)],
            [_session(1, self.long_ago, 45)],
        )
        self.sync(server)
        Game.objects.filter(user=self.user).delete()
        self.sync(server)
        self.assertEqual(self.games(), [])

    def test_a_session_rom_outside_the_played_list_is_looked_up(self):
        server = FakeRomm(
            [_rom(1, igdb_id=1001)],
            [_session(1, self.long_ago, 45), _session(2, self.long_ago, 20)],
        )
        _, warnings = self.sync(server)
        self.assertIn("/roms/1", server.paths)
        self.assertEqual(len(self.games()), 1)
        # A ROM RomM no longer has is reported and left for a later run.
        self.assertIn("Could not read game 2", warnings)
        self.assertEqual(RommPlaySession.objects.count(), 1)

    def test_played_without_sessions_is_tracked_once_with_no_time(self):
        server = FakeRomm([_rom(1, igdb_id=1001, played_at=self.long_ago)])
        self.sync(server)
        self.sync(server)
        (game,) = self.games()
        self.assertEqual(game.progress, 0)
        self.assertEqual(game.end_date, self.long_ago)

    def test_tracked_game_gets_no_untimed_entry_and_keeps_its_status(self):
        item = Item.objects.create(
            media_id="1001",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Game 1",
            image="",
        )
        Game.objects.create(item=item, user=self.user, status=Status.COMPLETED.value)
        self.sync(FakeRomm([_rom(1, igdb_id=1001, played_at=self.long_ago)]))
        self.assertEqual(Game.objects.filter(user=self.user).count(), 1)

        self.sync(
            FakeRomm([_rom(1, igdb_id=1001)], [_session(1, self.long_ago, 45)]),
        )
        added = Game.objects.get(user=self.user, progress=45)
        self.assertEqual(added.status, Status.COMPLETED.value)

    def test_recent_play_is_in_progress_and_short_launches_are_ignored(self):
        recent = timezone.now() - timedelta(days=1)
        self.sync(
            FakeRomm(
                [_rom(1, igdb_id=1001)],
                [_session(1, recent, 45), _session(1, recent - timedelta(hours=1), 0)],
            ),
        )
        (game,) = self.games()
        self.assertEqual(game.status, Status.IN_PROGRESS.value)

    def test_unmatched_rom_becomes_a_manual_entry(self):
        server = FakeRomm([_rom(1)], [_session(1, self.long_ago, 45)])
        self.sync(server)
        server.sessions.append(_session(1, self.long_ago + timedelta(days=1), 5))
        self.sync(server)
        self.assertEqual(
            Item.objects.filter(source=Sources.MANUAL.value).count(),
            1,
        )
        self.assertEqual(len(self.games()), 2)

    def test_two_games_started_at_the_same_moment_are_both_logged(self):
        server = FakeRomm(
            [_rom(1, igdb_id=1001), _rom(2, igdb_id=1002)],
            [_session(1, self.long_ago, 45)],
        )
        self.sync(server)
        server.sessions.append(_session(2, self.long_ago, 20))

        self.sync(server)

        self.assertEqual(
            sorted(game.progress for game in self.games()),
            [20, 45],
        )

    def test_a_failed_save_does_not_hide_a_game_with_no_sessions(self):
        server = FakeRomm([_rom(1, igdb_id=1001, played_at=self.long_ago)])
        with (
            patch.object(romm, "bulk_create_media", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            self.sync(server)

        self.sync(server)

        self.assertEqual(len(self.games()), 1)

    def test_rejected_token_marks_the_account_broken(self):
        with self.assertRaises(helpers.ConnectionAuthError):
            self.sync(lambda *_args, **_kwargs: _response({}, 401))
        self.user.romm_account.refresh_from_db()
        self.assertTrue(self.user.romm_account.connection_broken)

    def test_connect_schedules_and_disconnect_removes(self):
        RommAccount.objects.all().delete()
        self.client.login(username="romm", password="x")
        with (
            patch(REQUEST, side_effect=FakeRomm()),
            patch("integrations.tasks.import_romm.delay"),
        ):
            self.client.post(
                reverse("romm_connect"),
                {"base_url": "http://romm.local:8080/api", "api_key": "rmm_token"},
            )
        self.assertTrue(RommAccount.objects.filter(user=self.user).exists())
        task = "Import from RomM (Recurring)"
        self.assertTrue(PeriodicTask.objects.filter(task=task).exists())
        self.client.post(reverse("romm_disconnect"))
        self.assertFalse(RommAccount.objects.exists())
        self.assertFalse(PeriodicTask.objects.filter(task=task).exists())
