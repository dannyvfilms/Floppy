# FORK: tests for the receive-only Koito listening-history integration.
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.utils import OperationalError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import CrontabSchedule, PeriodicTask

from app.models import Music
from app.services import music_scrobble
from app.services.watch_state import is_importing_watch_state
from integrations import koito_api, koito_sync, tasks
from integrations.imports import helpers
from integrations.models import ImportRun, KoitoAccount, LastFMHistoryImportStatus
from integrations.webhooks.koito import KoitoScrobbleProcessor

API_KEY = "koito-secret-key"
BASE_URL = "https://koito.example.com"


def _listen(
    time="2026-07-01T12:00:00Z",
    track_id=1,
    title="Roygbiv",
    artist="Boards of Canada",
):
    """Build a Koito /listens item."""
    return {
        "time": time,
        "track": {
            "id": track_id,
            "title": title,
            "artists": [{"id": 9, "name": artist}],
        },
    }


def _page(items, *, has_next=False, page=1, total=None):
    """Build a Koito paginated response."""
    return {
        "items": items,
        "total_record_count": len(items) if total is None else total,
        "items_per_page": 500,
        "has_next_page": has_next,
        "current_page": page,
    }


class KoitoTestCase(TestCase):
    """Shared setup: a connected account and no MusicBrainz network calls."""

    def setUp(self):
        """Create a music-enabled user with a connected Koito account."""
        cache.clear()
        self.user = get_user_model().objects.create_user(username="koito-user")
        self.user.music_enabled = True
        self.user.save()
        self.account = KoitoAccount.objects.create(
            user=self.user,
            base_url=BASE_URL,
            api_key=helpers.encrypt(API_KEY),
        )

        for name in ("search", "search_artists"):
            patcher = patch(
                f"app.services.music_scrobble.musicbrainz.{name}",
                return_value={"results": [], "total_results": 0},
            )
            patcher.start()
            self.addCleanup(patcher.stop)

        # Fixtures carry MusicBrainz ids, which would otherwise send the
        # enrichment path out to the real MusicBrainz API during tests.
        for name in ("recording", "get_release", "get_release_for_group", "get_artist"):
            patcher = patch(
                f"app.services.music_scrobble.musicbrainz.{name}",
                return_value={},
            )
            patcher.start()
            self.addCleanup(patcher.stop)

        for name in (
            "sync_artist_discography",
            "prefetch_album_covers",
            "refresh_album_cover_art",
            "get_artist_hero_image",
        ):
            patcher = patch(
                f"app.services.music_scrobble.{name}",
                return_value=None,
            )
            patcher.start()
            self.addCleanup(patcher.stop)

        # Celery runs eagerly under test settings, so the post-import
        # enrichment tasks would otherwise call MusicBrainz for real.
        for name in ("enrich_music_library_task", "enrich_albums_task"):
            patcher = patch(f"app.tasks.{name}.delay", return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)


class KoitoCredentialTests(TestCase):
    """Credentials are entered in the UI and stored encrypted."""

    def setUp(self):
        """Create an authenticated user for Koito view requests."""
        cache.clear()
        self.user = get_user_model().objects.create_user(username="koito-connect")
        self.user.music_enabled = True
        self.user.save()
        self.client.force_login(self.user)

    @patch("integrations.views.tasks.import_koito_history.delay")
    @patch("integrations.views.tasks.poll_koito_for_user.delay")
    @patch("integrations.views.koito_api.validate_connection", return_value=True)
    def test_connect_stores_encrypted_key_and_schedules_poll(
        self,
        mock_validate,
        mock_poll,
        mock_history,
    ):
        """Connecting encrypts the key and creates a per-user poll schedule."""
        response = self.client.post(
            reverse("koito_connect"),
            {"base_url": BASE_URL, "api_key": API_KEY},
        )

        self.assertEqual(response.status_code, 302)
        account = KoitoAccount.objects.get(user=self.user)

        # The plaintext key must never hit the database.
        self.assertNotEqual(account.api_key, API_KEY)
        self.assertNotIn(API_KEY, account.api_key)
        self.assertEqual(helpers.decrypt(account.api_key), API_KEY)

        self.assertEqual(account.base_url, BASE_URL)
        self.assertIsNotNone(account.last_fetch_timestamp_uts)
        mock_poll.assert_called_once()
        mock_history.assert_called_once()
        self.assertTrue(
            PeriodicTask.objects.filter(
                task=tasks.KOITO_POLL_TASK_NAME,
                kwargs__contains=f'"user_id": {self.user.id}',
                enabled=True,
            ).exists(),
        )

    @patch("integrations.views.koito_api.validate_connection", return_value=True)
    def test_connect_requires_both_fields(self, mock_validate):
        """A missing URL or key is rejected before any account is created."""
        response = self.client.post(reverse("koito_connect"), {"base_url": BASE_URL})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(KoitoAccount.objects.filter(user=self.user).exists())
        mock_validate.assert_not_called()

    @patch(
        "integrations.views.koito_api.validate_connection",
        side_effect=koito_api.KoitoAuthError("Koito rejected the API key."),
    )
    def test_connect_rejects_bad_credentials(self, mock_validate):
        """An invalid key does not create an account."""
        response = self.client.post(
            reverse("koito_connect"),
            {"base_url": BASE_URL, "api_key": "wrong"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(KoitoAccount.objects.filter(user=self.user).exists())

    @patch("integrations.views.koito_api.validate_connection", return_value=True)
    def test_api_key_is_never_rendered_to_the_page(self, mock_validate):
        """The stored key must not appear in the Import Data page."""
        KoitoAccount.objects.create(
            user=self.user,
            base_url=BASE_URL,
            api_key=helpers.encrypt(API_KEY),
        )
        for tab in ("import", "connection"):
            response = self.client.get(reverse("provider_detail", args=["koito"]), {"tab": tab})
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(API_KEY, response.content.decode())

    def test_connect_form_renders_when_disconnected(self):
        """The Connection tab offers URL and API key inputs before connecting."""
        response = self.client.get(reverse("provider_detail", args=["koito"]) + "?tab=connection")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(reverse("koito_connect"), body)
        fields = response.context["provider_detail"]["connection"]["account"]["fields"]
        self.assertEqual([field["name"] for field in fields], ["base_url", "api_key"])

    def test_disconnect_removes_account_and_schedule(self):
        """Disconnecting deletes both the account and its periodic task."""
        KoitoAccount.objects.create(
            user=self.user,
            base_url=BASE_URL,
            api_key=helpers.encrypt(API_KEY),
        )
        crontab, _ = CrontabSchedule.objects.get_or_create(
            minute="*/15",
            hour="*",
            day_of_week="*",
            day_of_month="*",
            month_of_year="*",
        )
        PeriodicTask.objects.create(
            name=f"Poll Koito for {self.user.username} (every 15 minutes)",
            task=tasks.KOITO_POLL_TASK_NAME,
            kwargs=f'{{"user_id": {self.user.id}}}',
            crontab=crontab,
        )

        self.client.post(reverse("koito_disconnect"))

        self.assertFalse(KoitoAccount.objects.filter(user=self.user).exists())
        self.assertFalse(
            PeriodicTask.objects.filter(
                task=tasks.KOITO_POLL_TASK_NAME,
                kwargs__contains=f'"user_id": {self.user.id}',
            ).exists(),
        )

    @patch("app.db_retry.time.sleep", return_value=None)
    @patch("integrations.views.tasks.import_koito_history.delay")
    @patch("integrations.views.tasks.poll_koito_for_user.delay")
    @patch("integrations.views.koito_api.validate_connection", return_value=True)
    def test_connect_retries_after_transient_lock(
        self,
        mock_validate,
        mock_poll,
        mock_history,
        mock_sleep,
    ):
        """A transient 'database is locked' error is retried, not a 503 (#1112)."""
        real_update_or_create = KoitoAccount.objects.update_or_create
        calls = {"count": 0}

        def flaky_update_or_create(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise OperationalError("database is locked")
            return real_update_or_create(*args, **kwargs)

        with patch(
            "integrations.views.KoitoAccount.objects.update_or_create",
            side_effect=flaky_update_or_create,
        ):
            response = self.client.post(
                reverse("koito_connect"),
                {"base_url": BASE_URL, "api_key": API_KEY},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls["count"], 2)
        self.assertTrue(KoitoAccount.objects.filter(user=self.user).exists())

    @patch("app.db_retry.time.sleep", return_value=None)
    def test_disconnect_retries_after_transient_lock(self, mock_sleep):
        """A transient 'database is locked' error is retried on disconnect (#1112)."""
        KoitoAccount.objects.create(
            user=self.user,
            base_url=BASE_URL,
            api_key=helpers.encrypt(API_KEY),
        )
        crontab, _ = CrontabSchedule.objects.get_or_create(
            minute="*/15",
            hour="*",
            day_of_week="*",
            day_of_month="*",
            month_of_year="*",
        )
        PeriodicTask.objects.create(
            name=f"Poll Koito for {self.user.username} (every 15 minutes)",
            task=tasks.KOITO_POLL_TASK_NAME,
            kwargs=f'{{"user_id": {self.user.id}}}',
            crontab=crontab,
        )

        real_filter = KoitoAccount.objects.filter
        calls = {"count": 0}

        def flaky_filter(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise OperationalError("database is locked")
            return real_filter(*args, **kwargs)

        with patch(
            "integrations.views.KoitoAccount.objects.filter",
            side_effect=flaky_filter,
        ):
            response = self.client.post(reverse("koito_disconnect"))

        self.assertEqual(response.status_code, 302)
        self.assertGreaterEqual(calls["count"], 2)
        self.assertFalse(KoitoAccount.objects.filter(user=self.user).exists())
        self.assertFalse(
            PeriodicTask.objects.filter(
                task=tasks.KOITO_POLL_TASK_NAME,
                kwargs__contains=f'"user_id": {self.user.id}',
            ).exists(),
        )

    @patch("app.db_retry.time.sleep", return_value=None)
    def test_disconnect_gives_up_after_persistent_lock(self, mock_sleep):
        """Exhausting retries surfaces the existing 503 page, not a silent partial delete."""
        KoitoAccount.objects.create(
            user=self.user,
            base_url=BASE_URL,
            api_key=helpers.encrypt(API_KEY),
        )

        with patch(
            "integrations.views.KoitoAccount.objects.filter",
            side_effect=OperationalError("database is locked"),
        ):
            response = self.client.post(reverse("koito_disconnect"))

        self.assertEqual(response.status_code, 503)
        self.assertTrue(KoitoAccount.objects.filter(user=self.user).exists())


class KoitoSyncTests(KoitoTestCase):
    """Incremental polling and cursor semantics."""

    @patch("integrations.koito_api.get_track", return_value={})
    @patch("integrations.koito_api.get_listens")
    def test_poll_records_listens_and_advances_cursor(self, mock_listens, mock_track):
        """A complete window records listens and moves the cursor forward."""
        mock_listens.return_value = _page([_listen()])

        result = tasks._run_incremental_koito_sync(self.account)

        self.assertEqual(result["status"], "success")
        self.assertEqual(Music.objects.filter(user=self.user).count(), 1)

        self.account.refresh_from_db()
        expected = koito_api.listen_timestamp_uts(_listen())
        self.assertEqual(self.account.last_fetch_timestamp_uts, expected)
        self.assertEqual(self.account.failure_count, 0)

    @patch("integrations.koito_api.get_track", return_value={})
    @patch("integrations.koito_api.get_listens")
    def test_partial_window_does_not_advance_cursor(self, mock_listens, mock_track):
        """An interrupted window keeps the cursor so it is retried."""
        self.account.last_fetch_timestamp_uts = 1000
        self.account.save()

        mock_listens.side_effect = [
            _page([_listen()], has_next=True, total=2),
            koito_api.KoitoAPIError("boom"),
        ]

        result = tasks._run_incremental_koito_sync(self.account)

        self.assertEqual(result["status"], "partial")
        self.account.refresh_from_db()
        self.assertEqual(self.account.last_fetch_timestamp_uts, 1000)
        self.assertEqual(self.account.failure_count, 1)

    @patch("integrations.koito_api.get_listens")
    def test_undecryptable_key_reports_friendly_error(self, mock_listens):
        """A key encrypted under an old SECRET_KEY asks the user to reconnect."""
        self.account.api_key = "not-a-valid-fernet-token"
        self.account.save()

        result = tasks._run_incremental_koito_sync(self.account)

        self.assertEqual(result["status"], "error")
        mock_listens.assert_not_called()
        self.account.refresh_from_db()
        self.assertIn("reconnect", self.account.last_error_message.lower())

    @patch("integrations.koito_api.get_listens")
    def test_auth_error_marks_connection_broken(self, mock_listens):
        """A rejected key marks the account broken so polling backs off."""
        mock_listens.side_effect = koito_api.KoitoAuthError("bad key")

        result = tasks._run_incremental_koito_sync(self.account)

        self.assertEqual(result["status"], "error")
        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)

    @patch("integrations.koito_api.get_track", return_value={})
    @patch("integrations.koito_api.get_listens")
    def test_music_disabled_skips_sync(self, mock_listens, mock_track):
        """Users with music tracking off are skipped without any API call."""
        self.user.music_enabled = False
        self.user.save()
        self.account.refresh_from_db()

        result = tasks._run_incremental_koito_sync(self.account)

        self.assertEqual(result["status"], "skipped")
        mock_listens.assert_not_called()

    @patch("integrations.koito_api.get_track", return_value={})
    @patch("integrations.koito_api.get_listens")
    def test_repeated_poll_does_not_duplicate_listens(self, mock_listens, mock_track):
        """Overlapping windows do not double-count the same listen."""
        mock_listens.return_value = _page([_listen()])

        tasks._run_incremental_koito_sync(self.account)
        tasks._run_incremental_koito_sync(self.account)

        self.assertEqual(Music.objects.filter(user=self.user).count(), 1)
        entry = Music.objects.get(user=self.user)
        self.assertEqual(entry.progress, 1)


class KoitoHydrationTests(KoitoTestCase):
    """Track metadata is hydrated once per distinct track id."""

    @patch("integrations.koito_api.get_album")
    @patch("integrations.koito_api.get_track")
    def test_track_hydration_is_cached_across_listens(self, mock_track, mock_album):
        """Repeated track ids trigger a single /track/{id} lookup."""
        mock_track.return_value = {
            "musicbrainz_id": "rec-1",
            "duration": 210,
            "album_id": 5,
        }
        mock_album.return_value = {
            "title": "Music Has the Right to Children",
            "musicbrainz_id": "rel-1",
        }

        processor = KoitoScrobbleProcessor(
            BASE_URL,
            API_KEY,
            account_id=self.account.id,
        )
        listens = [
            _listen(time="2026-07-01T12:00:00Z", track_id=1),
            _listen(time="2026-07-01T12:05:00Z", track_id=1),
            _listen(time="2026-07-01T12:10:00Z", track_id=1),
        ]
        processor.process_listens(listens, self.user)

        self.assertEqual(mock_track.call_count, 1)
        self.assertEqual(Music.objects.filter(user=self.user).count(), 1)

    @patch("integrations.koito_api.get_album")
    @patch("integrations.koito_api.get_track")
    def test_hydrated_metadata_reaches_the_playback_event(self, mock_track, mock_album):
        """MBIDs, duration and album title from hydration are applied."""
        mock_track.return_value = {
            "musicbrainz_id": "rec-1",
            "duration": 210,
            "album_id": 5,
        }
        mock_album.return_value = {"title": "Geogaddi", "musicbrainz_id": "rel-1"}

        processor = KoitoScrobbleProcessor(
            BASE_URL,
            API_KEY,
            account_id=self.account.id,
        )
        with patch(
            "integrations.webhooks.koito.music_scrobble.record_music_playback",
        ) as mock_record:
            mock_record.return_value = None
            processor.process_listen(_listen(), self.user)

        event = mock_record.call_args.args[0]
        self.assertEqual(event.album_title, "Geogaddi")
        self.assertEqual(event.duration_ms, 210000)
        self.assertEqual(event.external_ids["musicbrainz_recording"], "rec-1")
        self.assertEqual(event.external_ids["musicbrainz_release"], "rel-1")

    @patch(
        "integrations.koito_api.get_track",
        side_effect=koito_api.KoitoAPIError("track lookup failed"),
    )
    def test_listen_still_records_when_hydration_fails(self, mock_track):
        """A failed track lookup degrades matching but does not drop the listen."""
        processor = KoitoScrobbleProcessor(
            BASE_URL,
            API_KEY,
            account_id=self.account.id,
        )
        processor.process_listen(_listen(), self.user)

        self.assertEqual(Music.objects.filter(user=self.user).count(), 1)

    @patch("integrations.koito_api.get_album")
    @patch("integrations.koito_api.get_track")
    def test_listen_recording_retries_on_database_lock(self, mock_track, mock_album):
        """A transient 'database is locked' error should be retried, not dropped."""
        mock_track.return_value = {
            "musicbrainz_id": "rec-1",
            "duration": 210,
            "album_id": 5,
        }
        mock_album.return_value = {"title": "Geogaddi", "musicbrainz_id": "rel-1"}

        processor = KoitoScrobbleProcessor(
            BASE_URL,
            API_KEY,
            account_id=self.account.id,
        )
        real_record = music_scrobble.record_music_playback
        call_count = {"n": 0}

        def flaky_record(event):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise OperationalError("database is locked")
            return real_record(event)

        with patch(
            "integrations.webhooks.koito.music_scrobble.record_music_playback",
            side_effect=flaky_record,
        ):
            processor.process_listen(_listen(), self.user)

        self.assertEqual(call_count["n"], 2)
        self.assertEqual(Music.objects.filter(user=self.user).count(), 1)


class KoitoExportTests(KoitoTestCase):
    """The export endpoint drives the full-history backfill."""

    EXPORT = {
        "version": "1",
        "user": "koito-user",
        "listens": [
            {
                "listened_at": "2026-06-01T08:00:00Z",
                "client": "multi-scrobbler",
                "track": {
                    "mbid": "rec-1",
                    "duration": 195,
                    "aliases": [
                        {"alias": "Roygbiv", "is_primary": True},
                        {"alias": "ROYGBIV", "is_primary": False},
                    ],
                },
                "album": {
                    "mbid": "rel-1",
                    "aliases": [
                        {
                            "alias": "Music Has the Right to Children",
                            "is_primary": True,
                        },
                    ],
                },
                "artists": [
                    {
                        "mbid": "art-1",
                        "is_primary": True,
                        "aliases": [{"alias": "Boards of Canada", "is_primary": True}],
                    },
                ],
            },
        ],
    }

    def test_export_maps_aliases_and_mbids(self):
        """Export entries are normalised via their primary aliases."""
        listens = koito_sync.export_to_listens(self.EXPORT)

        self.assertEqual(len(listens), 1)
        listen = listens[0]
        self.assertEqual(listen["track"]["title"], "Roygbiv")
        self.assertEqual(listen["track"]["artists"][0]["name"], "Boards of Canada")
        details = listen["_details"]
        self.assertEqual(details["album_title"], "Music Has the Right to Children")
        self.assertEqual(details["musicbrainz_recording"], "rec-1")
        self.assertEqual(details["musicbrainz_release"], "rel-1")
        self.assertEqual(details["musicbrainz_artist"], "art-1")
        self.assertEqual(details["duration_ms"], 195000)

    @patch("integrations.koito_api.iter_export")
    def test_history_import_marks_its_listens_as_imported(self, mock_export):
        """A history backfill is history, not something just listened to."""
        mock_export.return_value = self.EXPORT["listens"]
        seen = []
        original = KoitoScrobbleProcessor.process_listens

        def spy(processor, listens, user):
            seen.append(is_importing_watch_state())
            return original(processor, listens, user)

        with patch.object(KoitoScrobbleProcessor, "process_listens", spy):
            tasks.import_koito_history(user_id=self.user.id)

        self.assertEqual(seen, [True])

    @patch("integrations.koito_api.get_track")
    @patch("integrations.koito_api.iter_export")
    def test_history_import_records_listens_without_hydration(
        self,
        mock_export,
        mock_track,
    ):
        """The export is pre-hydrated, so no per-track lookups are made."""
        mock_export.return_value = self.EXPORT["listens"]

        tasks.import_koito_history(user_id=self.user.id)

        self.assertEqual(Music.objects.filter(user=self.user).count(), 1)
        mock_track.assert_not_called()

        self.account.refresh_from_db()
        self.assertEqual(
            self.account.history_import_status,
            LastFMHistoryImportStatus.COMPLETED,
        )
        self.assertIsNotNone(self.account.history_import_completed_at)

        run = ImportRun.objects.get(user=self.user, source="koito")
        self.assertEqual(run.status, ImportRun.Status.COMPLETED)
        self.assertEqual(run.created_count, 1)
        self.assertIsNotNone(run.finished_at)
        music = Music.objects.get(user=self.user)
        self.assertEqual(music.import_run_id, run.id)

    @patch(
        "integrations.koito_api.iter_export",
        side_effect=koito_api.KoitoAuthError("bad key"),
    )
    def test_history_import_failure_marks_status_and_releases_lock(self, mock_export):
        """A failed export marks the import failed and frees the lock."""
        with self.assertRaises(koito_api.KoitoAuthError):
            tasks.import_koito_history(user_id=self.user.id)

        self.account.refresh_from_db()
        self.assertEqual(
            self.account.history_import_status,
            LastFMHistoryImportStatus.FAILED,
        )
        self.assertTrue(self.account.connection_broken)
        # Lock released, so a retry is possible.
        lock_key = koito_sync.get_koito_history_import_lock_key(self.user.id)
        self.assertIsNone(cache.get(lock_key))

        run = ImportRun.objects.get(user=self.user, source="koito")
        self.assertEqual(run.status, ImportRun.Status.FAILED)
        self.assertIsNotNone(run.finished_at)

    @patch("integrations.koito_api.get_album")
    @patch("integrations.koito_api.get_track")
    @patch("integrations.koito_api.get_listens")
    @patch("integrations.koito_api.iter_export")
    def test_stale_history_import_lock_is_reclaimed_and_import_retries(
        self,
        mock_export,
        mock_listens,
        mock_track,
        mock_album,
    ):
        """A lock left by a worker that died mid-import is reclaimed and retried."""
        mock_export.return_value = self.EXPORT["listens"]
        mock_listens.return_value = _page(
            [_listen(time="2026-06-01T08:00:00Z", track_id=1)],
        )
        mock_track.return_value = {
            "musicbrainz_id": "rec-1",
            "duration": 195,
            "album_id": 5,
        }
        mock_album.return_value = {
            "title": "Music Has the Right to Children",
            "musicbrainz_id": "rel-1",
        }

        self.account.history_import_status = LastFMHistoryImportStatus.RUNNING
        self.account.history_import_started_at = timezone.now() - timedelta(
            minutes=30
        )
        self.account.history_import_last_error_message = ""
        self.account.save()

        cache.set(
            koito_sync.get_koito_history_import_lock_key(self.user.id),
            {"started_at": (timezone.now() - timedelta(minutes=30)).isoformat()},
        )

        tasks.import_koito_history(user_id=self.user.id)

        self.account.refresh_from_db()
        self.assertEqual(
            self.account.history_import_status,
            LastFMHistoryImportStatus.COMPLETED,
        )
        self.assertTrue(self.account.history_import_completed_at)
        self.assertIsNone(cache.get(koito_sync.get_koito_history_import_lock_key(self.user.id)))

    @patch("integrations.koito_api.get_album")
    @patch("integrations.koito_api.get_track")
    @patch("integrations.koito_api.get_listens")
    @patch("integrations.koito_api.iter_export")
    def test_export_and_poll_do_not_duplicate_the_same_listen(
        self,
        mock_export,
        mock_listens,
        mock_track,
        mock_album,
    ):
        """A listen present in both the export and a poll is recorded once."""
        mock_export.return_value = self.EXPORT["listens"]
        mock_listens.return_value = _page(
            [_listen(time="2026-06-01T08:00:00Z", track_id=1)],
        )
        # Hydration resolves the same album the export carries, which is what
        # lets the duplicate check match across the two ingest paths.
        mock_track.return_value = {
            "musicbrainz_id": "rec-1",
            "duration": 195,
            "album_id": 5,
        }
        mock_album.return_value = {
            "title": "Music Has the Right to Children",
            "musicbrainz_id": "rel-1",
        }

        tasks.import_koito_history(user_id=self.user.id)
        tasks._run_incremental_koito_sync(self.account)

        self.assertEqual(Music.objects.filter(user=self.user).count(), 1)


class KoitoReceiveOnlyTests(KoitoTestCase):
    """Floppy must never write to Koito."""

    @patch("integrations.koito_api.get_album", return_value={})
    @patch("integrations.koito_api.get_track", return_value={})
    @patch("integrations.koito_api.iter_export")
    @patch("integrations.koito_api.get_listens")
    @patch("integrations.koito_api.send_to_self_hosted_pinned")
    def test_no_write_verbs_are_available_or_used(
        self,
        mock_get,
        mock_listens,
        mock_export,
        mock_track,
        mock_album,
    ):
        """The client module exposes no POST/PUT/PATCH/DELETE calls."""
        import inspect

        source = inspect.getsource(koito_api)
        write_verbs = (
            "requests.post",
            "requests.put",
            "requests.patch",
            "requests.delete",
        )
        for verb in write_verbs:
            self.assertNotIn(verb, source)

        # And a full poll cycle only ever issues GETs.
        mock_listens.return_value = _page([_listen()])
        tasks._run_incremental_koito_sync(self.account)
        # The API adapter itself must always issue GET through the
        # pinned boundary, even if the task-level methods are mocked above.
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {}
        koito_api._make_api_request("http://koito.local", "secret", "listens")
        mock_get.assert_called_once()
        self.assertEqual(
            mock_get.call_args.args,
            ("GET", "http://koito.local/apis/web/v1/listens"),
        )
        self.assertEqual(
            mock_get.call_args.kwargs["headers"]["Authorization"],
            "Token secret",
        )


class KoitoFanOutProbeTests(KoitoTestCase):
    """The scheduled poll re-probes a broken account instead of skipping it forever."""

    def _break(self, failed_ago):
        self.account.connection_broken = True
        self.account.last_failed_at = timezone.now() - failed_ago
        self.account.save(update_fields=["connection_broken", "last_failed_at"])

    @patch("integrations.tasks._koito._run_incremental_koito_sync")
    def test_broken_account_is_reprobed_once_due(self, mock_run):
        mock_run.return_value = {"status": "success"}
        self._break(timedelta(hours=2))

        tasks.poll_all_koito_accounts()

        mock_run.assert_called_once()
        self.assertEqual(mock_run.call_args.args[0].pk, self.account.pk)

    @patch("integrations.tasks._koito._run_incremental_koito_sync")
    def test_recently_rejected_account_waits_for_next_probe(self, mock_run):
        self._break(timedelta(minutes=5))

        tasks.poll_all_koito_accounts()

        mock_run.assert_not_called()


class KoitoExportStreamTests(TestCase):
    """The full export is read one listen at a time, whatever its size."""

    @staticmethod
    def _export_text(count):
        listens = ",\n".join(
            f'    {{"listened_at": "2026-07-01T12:{i % 60:02d}:00Z", '
            '"track": {"duration": 1}, "artists": [], "album": {}, '
            '"note": "a ] , } tricky"}'
            for i in range(count)
        )
        return (
            '{\n  "version": "1",\n  "user": "me",\n  "listens": [\n'
            f"{listens}\n  ]\n}}\n"
        )

    def test_parser_handles_listens_split_across_read_chunks(self):
        """A tiny read size cuts listens mid-object without losing any."""
        import io

        text = self._export_text(25)
        with patch.object(koito_api, "EXPORT_READ_CHUNK", 37):
            items = list(koito_api._iter_export_items(io.StringIO(text)))

        self.assertEqual(len(items), 25)
        self.assertEqual(items[0]["note"], "a ] , } tricky")

    def test_parser_accepts_empty_and_bare_list_exports(self):
        """No listens yields nothing; a bare list is read like an object export."""
        import io

        empty = '{"version": "1", "listens": []}'
        self.assertEqual(list(koito_api._iter_export_items(io.StringIO(empty))), [])
        self.assertEqual(
            list(koito_api._iter_export_items(io.StringIO('[{"a": 1}, {"a": 2}]'))),
            [{"a": 1}, {"a": 2}],
        )

    def test_parser_rejects_truncated_or_unrecognised_exports(self):
        """A cut-off download fails loudly instead of importing a partial set."""
        import io

        truncated = self._export_text(3)[:-30]
        with self.assertRaises(koito_api.KoitoAPIError):
            list(koito_api._iter_export_items(io.StringIO(truncated)))
        with self.assertRaises(koito_api.KoitoAPIError):
            list(koito_api._iter_export_items(io.StringIO('{"version": "1"}')))

    @patch("integrations.koito_api._make_api_request")
    def test_iter_export_streams_a_body_past_the_normal_response_cap(self, mock_request):
        """The download asks for the larger export limits and reads in pieces."""
        body = self._export_text(40).encode()
        response = type(
            "Resp",
            (),
            {
                "iter_content": lambda self, size: iter(
                    [body[i : i + 100] for i in range(0, len(body), 100)]
                ),
                "close": lambda self: None,
            },
        )()
        mock_request.return_value = response

        items = list(koito_api.iter_export(BASE_URL, API_KEY))

        self.assertEqual(len(items), 40)
        limits = mock_request.call_args.kwargs["fetch_limits"]
        self.assertEqual(limits["max_bytes"], koito_api.EXPORT_MAX_BYTES)
        self.assertGreater(limits["total_timeout"], 60)

    @patch("integrations.koito_api._make_api_request")
    def test_iter_export_turns_a_broken_download_into_koito_error(self, mock_request):
        """A size or time limit hit mid-download surfaces as KoitoAPIError."""
        from integrations.safe_fetch import SelfHostedUrlError

        def boom(size):
            raise SelfHostedUrlError("response_too_large", "This server response is too large.")
            yield  # pragma: no cover

        mock_request.return_value = type(
            "Resp", (), {"iter_content": lambda self, size: boom(size), "close": lambda self: None}
        )()

        with self.assertRaises(koito_api.KoitoAPIError):
            list(koito_api.iter_export(BASE_URL, API_KEY))
