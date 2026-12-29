"""Pulling a connected ListenBrainz account's listens."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from app.models import Music
from app.services import music_scrobble
from integrations import listenbrainz_api, tasks
from integrations.models import (
    ImportRun,
    LastFMHistoryImportStatus,
    ListenBrainzAccount,
)

SYNC = "integrations.listenbrainz_api.get_listens"


def listen(listened_at, track="Schism", artist="Tool", album="Lateralus"):
    """Build one listen as the public API returns it."""
    metadata = {"track_name": track, "artist_name": artist}
    if album:
        metadata["release_name"] = album
    return {"listened_at": listened_at, "track_metadata": metadata}


def pages(*listens):
    """Serve listens the way the API does: the oldest `count` after min_ts."""

    def get_listens(username, *, min_ts=None, count=1000, **kwargs):
        newer = sorted(
            (row for row in listens if row["listened_at"] > (min_ts or 0)),
            key=lambda row: row["listened_at"],
        )[:count]
        return newer[::-1]

    return get_listens


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class ListenBrainzAccountTests(TestCase):
    """Connect, poll and backfill, with ListenBrainz replies simulated."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="lb-user", music_enabled=True
        )
        self.client.force_login(self.user)
        patcher = patch(
            "app.services.music_scrobble._resolve_metadata",
            side_effect=self._offline_metadata,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _offline_metadata(self, event):
        return music_scrobble.ResolvedMusicMetadata(
            track_title=event.track_title,
            artist_name=event.artist_name,
            album_title=event.album_title or "Unknown Album",
            duration_ms=None,
            source="manual",
            media_id=music_scrobble._select_media_id(
                None, None, event.artist_name, event.track_title
            ),
        )

    def _account(self, **fields):
        return ListenBrainzAccount.objects.create(
            user=self.user, username="rob", **fields
        )

    def _plays(self):
        return {
            record.end_date
            for music in Music.objects.filter(user=self.user)
            for record in music.history.all()
        }

    def test_connect_imports_history_and_schedules_polling(self):
        with (
            patch(SYNC, side_effect=pages(listen(1000), listen(5000))),
            patch("app.tasks.enrich_music_library_task.delay"),
            patch("app.tasks.enrich_albums_task.delay"),
        ):
            self.client.post(
                reverse("listenbrainz_connect"), {"listenbrainz_username": "rob"}
            )

        account = ListenBrainzAccount.objects.get(user=self.user)
        self.assertEqual(
            account.history_import_status, LastFMHistoryImportStatus.COMPLETED
        )
        self.assertEqual(len(self._plays()), 2)
        run = ImportRun.objects.get(source=tasks.LISTENBRAINZ_SYNC_SOURCE)
        self.assertEqual((run.status, run.created_count), ("completed", 2))
        self.assertTrue(
            PeriodicTask.objects.filter(
                task=tasks.LISTENBRAINZ_POLL_TASK_NAME
            ).exists()
        )

    def test_unknown_username_is_not_connected(self):
        with patch(
            SYNC,
            side_effect=listenbrainz_api.ListenBrainzUserNotFoundError("no user"),
        ):
            self.client.post(
                reverse("listenbrainz_connect"), {"listenbrainz_username": "nobody"}
            )

        self.assertFalse(ListenBrainzAccount.objects.exists())

    def test_history_spans_pages_and_keeps_the_latest_play_showing(self):
        self._account(history_import_status=LastFMHistoryImportStatus.QUEUED)
        rows = [listen(1000 * n) for n in range(1, 8)]
        fake = pages(*rows)
        with (
            patch.object(listenbrainz_api, "PAGE_SIZE", 3),
            patch(SYNC, side_effect=lambda name, **kw: fake(name, count=3, **kw)),
            patch("integrations.tasks._listenbrainz.HISTORY_PAGES_PER_TASK", 1),
            patch("integrations.tasks._listenbrainz._enqueue_enrichment"),
        ):
            tasks.import_listenbrainz_history(self.user.id)

        self.assertEqual(len(self._plays()), 7)
        music = Music.objects.get(user=self.user)
        self.assertEqual(int(music.end_date.timestamp()), 7000)

    def test_cancel_stops_before_the_next_chunk(self):
        self._account()
        run = ImportRun.objects.create(
            user=self.user,
            source=tasks.LISTENBRAINZ_SYNC_SOURCE,
            status=ImportRun.Status.RUNNING,
            cancel_requested=True,
        )
        with patch(SYNC) as mock_get:
            tasks.import_listenbrainz_history(self.user.id, import_run_id=run.id)

        mock_get.assert_not_called()
        self.assertEqual(
            ListenBrainzAccount.objects.get().history_import_status,
            LastFMHistoryImportStatus.FAILED,
        )

    def test_poll_skips_a_play_another_service_already_recorded(self):
        """Same second, same song, different capitals and no album."""
        now = int(timezone.now().timestamp())
        self._account(last_fetch_timestamp_uts=now - 100)
        with patch(SYNC, side_effect=pages(listen(now - 60))):
            tasks.poll_listenbrainz_for_user(self.user.id)
        with patch(
            SYNC,
            side_effect=pages(listen(now - 60, "SCHISM", "tool", album=None)),
        ):
            tasks.poll_listenbrainz_for_user(self.user.id)

        self.assertEqual(len(self._plays()), 1)

    def test_poll_picks_up_a_late_submission(self):
        now = int(timezone.now().timestamp())
        self._account(last_fetch_timestamp_uts=now)
        with patch(SYNC, side_effect=pages(listen(now - 3600))):
            tasks.poll_listenbrainz_for_user(self.user.id)

        self.assertEqual(len(self._plays()), 1)

    def test_outage_keeps_the_account_connected(self):
        self._account()
        with patch(SYNC, side_effect=listenbrainz_api.ListenBrainzAPIError("down")):
            tasks.poll_listenbrainz_for_user(self.user.id)

        account = ListenBrainzAccount.objects.get()
        self.assertFalse(account.connection_broken)
        self.assertEqual(account.last_error_message, "down")

    def test_disconnect_keeps_plays(self):
        now = int(timezone.now().timestamp())
        self._account(last_fetch_timestamp_uts=now)
        with patch(SYNC, side_effect=pages(listen(now - 60))):
            tasks.poll_listenbrainz_for_user(self.user.id)
        self.client.post(reverse("listenbrainz_disconnect"))

        self.assertFalse(ListenBrainzAccount.objects.exists())
        self.assertEqual(len(self._plays()), 1)
