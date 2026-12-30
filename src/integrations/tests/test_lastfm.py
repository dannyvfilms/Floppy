from contextlib import suppress
from datetime import UTC, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule, PeriodicTask

from app.models import Music
from app.services.watch_state import is_importing_watch_state
from integrations import lastfm_sync, tasks
from integrations.lastfm_api import LastFMRecentTracksResult
from integrations.models import ImportRun, LastFMAccount, LastFMHistoryImportStatus


class LastFMViewTests(TestCase):
    """Cover Last.fm connect and manual import views."""

    def setUp(self):
        """Create an authenticated user for Last.fm view requests."""
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="lastfm-user",
        )
        self.client.force_login(self.user)

    def test_lastfm_disconnect_flags_running_import_run_for_cancellation(self):
        """Disconnecting must flag any in-flight backfill so it stops requeuing."""
        LastFMAccount.objects.create(user=self.user, lastfm_username="listener")
        run = ImportRun.objects.create(
            user=self.user, source="lastfm", status=ImportRun.Status.RUNNING
        )

        response = self.client.post(reverse("lastfm_disconnect"))

        self.assertEqual(response.status_code, 302)
        run.refresh_from_db()
        self.assertTrue(run.cancel_requested)

    @patch("integrations.views.tasks.import_lastfm_history.delay")
    @patch("integrations.views.tasks.poll_lastfm_for_user.delay")
    @patch("integrations.views.lastfm_api.get_recent_tracks")
    def test_lastfm_connect_creates_schedule_and_queues_tasks(
        self,
        mock_get_recent_tracks,
        mock_poll_delay,
        mock_history_delay,
    ):
        """Connecting Last.fm should create the poll and backfill jobs."""
        mock_get_recent_tracks.return_value = {
            "recenttracks": {"track": [], "@attr": {"totalPages": "1"}},
        }

        response = self.client.post(
            reverse("lastfm_connect"),
            {"lastfm_username": "listener"},
        )

        self.assertEqual(response.status_code, 302)
        account = LastFMAccount.objects.get(user=self.user)
        self.assertEqual(account.lastfm_username, "listener")
        self.assertEqual(
            account.history_import_status,
            LastFMHistoryImportStatus.QUEUED,
        )
        self.assertEqual(account.history_import_next_page, 1)
        self.assertIsNone(account.history_import_total_pages)
        self.assertTrue(
            PeriodicTask.objects.filter(
                task="Poll Last.fm for all users",
                enabled=True,
            ).exists(),
        )
        mock_poll_delay.assert_called_once_with(user_id=self.user.id)
        mock_history_delay.assert_called_once_with(user_id=self.user.id, reset=False)

    @patch("integrations.views.tasks.import_lastfm_history.delay")
    @patch("integrations.views.tasks.poll_lastfm_for_user.delay")
    @patch("integrations.views.lastfm_api.get_recent_tracks")
    def test_lastfm_connect_reuses_existing_schedule(
        self,
        mock_get_recent_tracks,
        mock_poll_delay,
        mock_history_delay,
    ):
        """Connecting again should reuse the existing recurring poll."""
        mock_get_recent_tracks.return_value = {
            "recenttracks": {"track": [], "@attr": {"totalPages": "1"}},
        }
        interval = IntervalSchedule.objects.create(
            every=15,
            period=IntervalSchedule.MINUTES,
        )
        PeriodicTask.objects.create(
            name="Poll Last.fm for all users (every 15 minutes)",
            task="Poll Last.fm for all users",
            interval=interval,
            enabled=True,
        )

        self.client.post(reverse("lastfm_connect"), {"lastfm_username": "listener"})

        self.assertEqual(
            PeriodicTask.objects.filter(task="Poll Last.fm for all users").count(),
            1,
        )
        mock_poll_delay.assert_called_once_with(user_id=self.user.id)
        mock_history_delay.assert_called_once_with(user_id=self.user.id, reset=False)

    @patch("integrations.views.tasks.poll_lastfm_for_user.delay")
    def test_poll_lastfm_manual_queues_per_user_task(self, mock_poll_delay):
        """Manual sync should enqueue only the current user's poll task."""
        LastFMAccount.objects.create(
            user=self.user,
            lastfm_username="listener",
            last_fetch_timestamp_uts=1700000000,
        )

        response = self.client.post(reverse("poll_lastfm_manual"))

        self.assertEqual(response.status_code, 302)
        mock_poll_delay.assert_called_once_with(user_id=self.user.id)

    @patch("integrations.views.tasks.import_lastfm_history.delay")
    def test_import_lastfm_history_manual_rejects_active_import(
        self,
        mock_history_delay,
    ):
        """Manual reruns should be blocked while a backfill is active."""
        LastFMAccount.objects.create(
            user=self.user,
            lastfm_username="listener",
            last_fetch_timestamp_uts=1700000000,
            history_import_status=LastFMHistoryImportStatus.QUEUED,
        )

        response = self.client.post(reverse("import_lastfm_history"), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Full Last.fm history import already running.")
        mock_history_delay.assert_not_called()

    @patch("integrations.views.tasks.import_lastfm_history.delay")
    def test_import_lastfm_history_manual_resets_failed_state_and_queues_task(
        self,
        mock_history_delay,
    ):
        """Manual reruns should reset failed history state before queueing."""
        account = LastFMAccount.objects.create(
            user=self.user,
            lastfm_username="listener",
            last_fetch_timestamp_uts=1700000000,
            history_import_status=LastFMHistoryImportStatus.FAILED,
            history_import_next_page=4,
            history_import_total_pages=12,
            history_import_last_error_message="Boom",
        )

        response = self.client.post(reverse("import_lastfm_history"))

        self.assertEqual(response.status_code, 302)
        account.refresh_from_db()
        self.assertEqual(
            account.history_import_status,
            LastFMHistoryImportStatus.QUEUED,
        )
        self.assertEqual(account.history_import_cutoff_uts, 1699999999)
        self.assertEqual(account.history_import_next_page, 1)
        self.assertIsNone(account.history_import_total_pages)
        self.assertEqual(account.history_import_last_error_message, "")
        mock_history_delay.assert_called_once_with(user_id=self.user.id, reset=False)


class LastFMTaskTests(TestCase):
    """Cover Last.fm incremental and history task behavior."""

    def setUp(self):
        """Create a connected Last.fm account for task tests."""
        self.user = get_user_model().objects.create_user(
            username="task-user",
        )
        self.account = LastFMAccount.objects.create(
            user=self.user,
            lastfm_username="listener",
            last_fetch_timestamp_uts=1700000000,
        )
        cache.clear()

    def tearDown(self):
        """Reset cache state between task tests."""
        cache.clear()

    @patch("integrations.lastfm_sync.sync_lastfm_account")
    def test_poll_lastfm_for_user_keeps_cursor_on_interrupted_fetch(self, mock_sync):
        """Interrupted pagination must not advance the incremental cursor."""
        mock_sync.return_value = {
            "tracks": [],
            "pages_fetched": 2,
            "total_pages": 4,
            "complete": False,
            "interrupted": True,
            "max_seen_uts": 1700000500,
            "processed": 2,
            "skipped": 0,
            "errors": 0,
            "affected_day_keys": set(),
        }

        result = tasks.poll_lastfm_for_user(self.user.id)

        self.account.refresh_from_db()
        self.assertEqual(self.account.last_fetch_timestamp_uts, 1700000000)
        self.assertEqual(self.account.last_error_code, "partial")
        self.assertEqual(result["errors"], 1)

    @patch("integrations.tasks.import_lastfm_history.delay")
    @patch("integrations.lastfm_sync.sync_lastfm_account")
    def test_import_lastfm_history_marks_its_listens_as_imported(
        self,
        mock_sync,
        mock_delay,
    ):
        """A history backfill is history, not something just listened to."""
        seen = []

        def spy(*args, **kwargs):
            seen.append(is_importing_watch_state())
            return {
                "tracks": [],
                "pages_fetched": 1,
                "total_pages": 1,
                "complete": True,
                "interrupted": False,
                "max_seen_uts": 1699999999,
                "processed": 0,
                "skipped": 0,
                "errors": 0,
                "affected_day_keys": set(),
            }

        mock_sync.side_effect = spy
        self.account.reset_history_import(1699999999)
        self.account.save()

        tasks.import_lastfm_history(self.user.id)

        self.assertEqual(seen, [True])

    @patch("integrations.tasks.import_lastfm_history.delay")
    @patch("integrations.lastfm_sync.sync_lastfm_account")
    def test_import_lastfm_history_advances_page_and_requeues(
        self,
        mock_sync,
        mock_delay,
    ):
        """Partial history chunks should advance progress and requeue."""
        self.account.reset_history_import(1699999999)
        self.account.save(
            update_fields=[
                "history_import_status",
                "history_import_cutoff_uts",
                "history_import_next_page",
                "history_import_total_pages",
                "history_import_started_at",
                "history_import_completed_at",
                "history_import_last_error_message",
            ],
        )
        mock_sync.return_value = {
            "tracks": [],
            "pages_fetched": 5,
            "total_pages": 12,
            "complete": False,
            "interrupted": False,
            "max_seen_uts": 1699999999,
            "processed": 100,
            "skipped": 0,
            "errors": 0,
            "affected_day_keys": set(),
        }

        result = tasks.import_lastfm_history(self.user.id)

        self.account.refresh_from_db()
        self.assertEqual(
            self.account.history_import_status,
            LastFMHistoryImportStatus.QUEUED,
        )
        self.assertEqual(self.account.history_import_total_pages, 12)
        self.assertEqual(self.account.history_import_next_page, 6)
        self.assertEqual(self.account.last_fetch_timestamp_uts, 1700000000)
        self.assertIn("Continuing with page 6 of 12", result["message"])
        run = ImportRun.objects.get(user=self.user, source="lastfm")
        mock_delay.assert_called_once_with(
            user_id=self.user.id, reset=False, import_run_id=run.id
        )

    @patch("integrations.tasks.import_lastfm_history.delay")
    @patch("integrations.lastfm_sync.sync_lastfm_account")
    def test_import_lastfm_history_skips_requeue_when_cancelled_mid_chunk(
        self,
        mock_sync,
        mock_delay,
    ):
        """A cancel requested while a chunk runs stops the next requeue."""
        self.account.reset_history_import(1699999999)
        self.account.save(
            update_fields=[
                "history_import_status",
                "history_import_cutoff_uts",
                "history_import_next_page",
                "history_import_total_pages",
                "history_import_started_at",
                "history_import_completed_at",
                "history_import_last_error_message",
            ],
        )
        mock_sync.return_value = {
            "tracks": [],
            "pages_fetched": 5,
            "total_pages": 12,
            "complete": False,
            "interrupted": False,
            "max_seen_uts": 1699999999,
            "processed": 30,
            "skipped": 0,
            "errors": 0,
            "affected_day_keys": set(),
        }

        run = ImportRun.objects.create(user=self.user, source="lastfm")

        def _cancel_mid_run(*args, **kwargs):
            ImportRun.objects.filter(id=run.id).update(cancel_requested=True)
            return mock_sync.return_value

        mock_sync.side_effect = _cancel_mid_run

        result = tasks.import_lastfm_history(self.user.id, import_run_id=run.id)

        mock_delay.assert_not_called()
        self.assertEqual(result["message"], "Last.fm history import cancelled.")
        self.account.refresh_from_db()
        self.assertEqual(
            self.account.history_import_status, LastFMHistoryImportStatus.FAILED
        )

    @patch("integrations.tasks.import_lastfm_history.delay")
    def test_import_lastfm_history_skips_entirely_when_already_cancelled(
        self,
        mock_delay,
    ):
        """A run already marked cancelled before this chunk starts is a no-op."""
        run = ImportRun.objects.create(
            user=self.user, source="lastfm", cancel_requested=True
        )

        result = tasks.import_lastfm_history(self.user.id, import_run_id=run.id)

        mock_delay.assert_not_called()
        self.assertEqual(result["message"], "Last.fm history import cancelled.")

    @patch("integrations.tasks._lastfm._enqueue_lastfm_music_enrichment")
    @patch("integrations.lastfm_sync.sync_lastfm_account")
    def test_import_lastfm_history_completes_without_mutating_incremental_cursor(
        self,
        mock_sync,
        mock_enqueue_enrichment,
    ):
        """Finished history imports must leave the incremental cursor unchanged."""
        self.account.reset_history_import(1699999999)
        self.account.save(
            update_fields=[
                "history_import_status",
                "history_import_cutoff_uts",
                "history_import_next_page",
                "history_import_total_pages",
                "history_import_started_at",
                "history_import_completed_at",
                "history_import_last_error_message",
            ],
        )
        mock_sync.return_value = {
            "tracks": [],
            "pages_fetched": 1,
            "total_pages": 1,
            "complete": True,
            "interrupted": False,
            "max_seen_uts": 1699999999,
            "processed": 42,
            "skipped": 0,
            "errors": 0,
            "affected_day_keys": set(),
        }

        result = tasks.import_lastfm_history(self.user.id)

        self.account.refresh_from_db()
        self.assertEqual(
            self.account.history_import_status,
            LastFMHistoryImportStatus.COMPLETED,
        )
        self.assertIsNotNone(self.account.history_import_completed_at)
        self.assertEqual(self.account.last_fetch_timestamp_uts, 1700000000)
        self.assertEqual(self.account.history_import_next_page, 2)
        self.assertEqual(
            result["message"],
            "Completed Last.fm history import. Music enrichment queued.",
        )
        mock_enqueue_enrichment.assert_called_once_with(self.user.id)

        run = ImportRun.objects.get(user=self.user, source="lastfm")
        self.assertEqual(run.status, ImportRun.Status.COMPLETED)
        self.assertEqual(run.created_count, 42)
        self.assertEqual(run.remaining_estimate, 0)
        self.assertIsNotNone(run.finished_at)

    @patch("integrations.tasks.import_lastfm_history.delay")
    @patch("integrations.lastfm_sync.sync_lastfm_account")
    def test_import_lastfm_history_reuses_run_across_requeued_chunks(
        self,
        mock_sync,
        mock_delay,
    ):
        """Counts from a later chunk accumulate onto the same ImportRun."""
        self.account.reset_history_import(1699999999)
        self.account.save(
            update_fields=[
                "history_import_status",
                "history_import_cutoff_uts",
                "history_import_next_page",
                "history_import_total_pages",
                "history_import_started_at",
                "history_import_completed_at",
                "history_import_last_error_message",
            ],
        )
        mock_sync.return_value = {
            "tracks": [],
            "pages_fetched": 5,
            "total_pages": 12,
            "complete": False,
            "interrupted": False,
            "max_seen_uts": 1699999999,
            "processed": 30,
            "skipped": 2,
            "errors": 1,
            "affected_day_keys": set(),
        }

        first_run = ImportRun.objects.create(user=self.user, source="lastfm")
        tasks.import_lastfm_history(self.user.id, import_run_id=first_run.id)

        first_run.refresh_from_db()
        self.assertEqual(first_run.status, ImportRun.Status.RUNNING)
        self.assertEqual(first_run.created_count, 30)
        self.assertEqual(first_run.skipped_count, 2)
        self.assertEqual(first_run.failed_count, 1)
        self.assertEqual(ImportRun.objects.filter(user=self.user).count(), 1)


class LastFMSyncHelperTests(TestCase):
    """Cover shared Last.fm sync helper behavior."""

    def setUp(self):
        """Create a Last.fm account for sync helper tests."""
        self.user = get_user_model().objects.create_user(
            username="sync-user",
        )
        self.account = LastFMAccount.objects.create(
            user=self.user,
            lastfm_username="listener",
        )

    @patch("integrations.lastfm_api.get_recent_tracks_window")
    def test_sync_lastfm_account_processes_tracks_oldest_first(
        self,
        mock_get_recent_tracks_window,
    ):
        """The sync helper should process scrobbles in chronological order."""
        older_uts = 1700000000
        newer_uts = 1700000600
        track_template = {
            "name": "Song",
            "artist": {"#text": "Artist"},
            "album": {"#text": "Album"},
        }
        mock_get_recent_tracks_window.return_value = LastFMRecentTracksResult(
            tracks=[
                {**track_template, "date": {"uts": str(newer_uts)}},
                {**track_template, "date": {"uts": str(older_uts)}},
            ],
            pages_fetched=1,
            total_pages=1,
            complete=True,
            interrupted=False,
            max_seen_uts=newer_uts,
        )

        lastfm_sync.sync_lastfm_account(
            self.account,
            to_timestamp_uts=newer_uts,
            fast_mode=True,
        )

        music = Music.objects.get(user=self.user)
        self.assertEqual(music.progress, 2)
        self.assertEqual(
            int(music.end_date.astimezone(UTC).timestamp()),
            newer_uts,
        )


class LastFMFanOutTests(TestCase):
    """The global poll queues one task per account instead of looping."""

    def setUp(self):
        cache.clear()
        self.accounts = []
        for index in range(3):
            user = get_user_model().objects.create_user(username=f"fan{index}")
            self.accounts.append(
                LastFMAccount.objects.create(user=user, lastfm_username=f"fan{index}")
            )

    @patch("integrations.tasks._lastfm.poll_lastfm_account.apply_async")
    def test_queues_one_task_per_account_with_jitter(self, mock_apply):
        result = tasks.poll_all_lastfm_scrobbles()

        self.assertEqual(result["queued"], 3)
        queued_ids = {call.kwargs["args"][0] for call in mock_apply.call_args_list}
        self.assertEqual(queued_ids, {a.pk for a in self.accounts})
        for call in mock_apply.call_args_list:
            self.assertTrue(0 <= call.kwargs["countdown"] <= 3)

    @patch("integrations.tasks._lastfm.poll_lastfm_account.apply_async")
    def test_repeat_run_skips_accounts_already_queued(self, mock_apply):
        tasks.poll_all_lastfm_scrobbles()
        result = tasks.poll_all_lastfm_scrobbles()

        self.assertEqual(result["queued"], 0)
        self.assertEqual(mock_apply.call_count, 3)

    @patch("integrations.tasks._lastfm._run_incremental_lastfm_sync")
    def test_one_failing_account_does_not_block_the_others(self, mock_run):
        def run(account):
            if account.pk == self.accounts[0].pk:
                raise RuntimeError("provider down")
            return {"status": "success"}

        mock_run.side_effect = run

        # Eager mode surfaces the first account's failure when it runs inline.
        with patch("integrations.tasks._lastfm.poll_lastfm_account.apply_async") as mock_apply:
            tasks.poll_all_lastfm_scrobbles()
        for call in mock_apply.call_args_list:
            with suppress(RuntimeError):
                tasks.poll_lastfm_account(*call.kwargs["args"])

        self.assertEqual(mock_run.call_count, 3)

    @patch("integrations.tasks._lastfm._run_incremental_lastfm_sync")
    def test_account_task_skips_broken_account_not_yet_due(self, mock_run):
        account = self.accounts[0]
        account.connection_broken = True
        account.last_failed_at = timezone.now()
        account.save(update_fields=["connection_broken", "last_failed_at"])

        result = tasks.poll_lastfm_account(account.pk)

        self.assertEqual(result["status"], "skipped")
        mock_run.assert_not_called()


class LastFMFanOutProbeTests(TestCase):
    """The scheduled poll re-probes a broken account instead of skipping it forever."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="lastfm-probe")
        self.account = LastFMAccount.objects.create(
            user=self.user,
            lastfm_username="listener",
            connection_broken=True,
        )

    def _failed_ago(self, delta):
        self.account.last_failed_at = timezone.now() - delta
        self.account.save(update_fields=["last_failed_at"])

    @patch("integrations.tasks._lastfm._run_incremental_lastfm_sync")
    def test_broken_account_is_reprobed_once_due(self, mock_run):
        mock_run.return_value = {"status": "success"}
        self._failed_ago(timedelta(hours=2))

        tasks.poll_all_lastfm_scrobbles()

        mock_run.assert_called_once()

    @patch("integrations.tasks._lastfm._run_incremental_lastfm_sync")
    def test_recently_rejected_account_waits_for_next_probe(self, mock_run):
        self._failed_ago(timedelta(minutes=5))

        tasks.poll_all_lastfm_scrobbles()

        mock_run.assert_not_called()


class LastFMRefusedKeyTests(TestCase):
    """A key Last.fm refuses, or no key, must not be retried as a passing error."""

    def setUp(self):
        cache.clear()
        user = get_user_model().objects.create_user(
            username="refused-key-user",
            music_enabled=True,
        )
        self.account = LastFMAccount.objects.create(
            user=user,
            lastfm_username="listener",
        )

    @override_settings(LASTFM_API_KEY="")
    @patch("integrations.lastfm_api.requests.get")
    def test_without_a_key_the_poll_makes_no_request(self, mock_get):
        tasks.poll_lastfm_for_user(self.account.user_id)

        mock_get.assert_not_called()
        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)
        self.assertIn("Last.fm Pro", self.account.last_error_message)

    @override_settings(LASTFM_API_KEY="refused")
    @patch("integrations.lastfm_api.requests.get")
    def test_refused_key_is_asked_once_and_marks_the_account(self, mock_get):
        mock_get.return_value.status_code = 403
        mock_get.return_value.json.return_value = {"error": 10}

        tasks.poll_lastfm_for_user(self.account.user_id)

        mock_get.assert_called_once()
        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)
        self.assertIn("Last.fm Pro", self.account.last_error_message)
