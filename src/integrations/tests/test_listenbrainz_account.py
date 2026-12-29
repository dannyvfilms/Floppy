"""Hosted ListenBrainz account: polling, history export and controls."""

import io
import json
import zipfile
from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django_celery_beat.models import PeriodicTask

from app.models import Music
from app.services import music_scrobble
from integrations import listenbrainz_api
from integrations.imports import helpers
from integrations.imports.listenbrainz import STOP_CHECK_EVERY
from integrations.models import ImportRun, ListenBrainzAccount
from integrations.tasks import _listenbrainz as tasks

# 2024-01-01 12:00 UTC
START = 1704110400


def listen(offset=0, track="Song", artist="Band", album="Record"):
    return {
        "listened_at": START + offset,
        "track_metadata": {
            "track_name": track,
            "artist_name": artist,
            "release_name": album,
        },
    }


def export_zip(listens):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "listens/2024/1.jsonl", "".join(json.dumps(row) + "\n" for row in listens)
        )
    return buffer.getvalue()


def plays(user):
    """Every recorded play time, across history rows."""
    return sorted(
        {
            int(row.end_date.timestamp())
            for row in Music.history.filter(
                id__in=Music.objects.filter(user=user).values("id")
            )
            if row.end_date
        }
    )


class FakeListenBrainz:
    """Answers `get_listens` as the real server does: oldest after `min_ts`."""

    def __init__(self, listens, page_size):
        """Hold the server-side listens."""
        self.listens = sorted(listens, key=lambda row: row["listened_at"])
        self.page_size = page_size
        self.calls = []

    def __call__(self, username, *, token="", min_ts=None, count=1000):
        self.calls.append(min_ts)
        newer = [row for row in self.listens if row["listened_at"] > (min_ts or 0)]
        return list(reversed(newer[: self.page_size]))


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="listener", password="pw"
        )
        self.user.music_enabled = True
        self.user.save()
        for target in (
            "app.tasks.enrich_albums_task.delay",
            "app.tasks.enrich_music_library_task.delay",
        ):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def account(self, **fields):
        return ListenBrainzAccount.objects.create(
            user=self.user,
            username="someone",
            **{"last_fetch_timestamp_uts": START - 1, **fields},
        )


class PollTests(Base):
    def poll(self, server):
        with (
            patch.object(listenbrainz_api, "get_listens", server),
            patch.object(listenbrainz_api, "MAX_LISTENS_PER_REQUEST", server.page_size),
        ):
            return tasks.poll_listenbrainz_for_user(self.user.id)

    def test_backlog_larger_than_a_page_is_read_completely(self):
        account = self.account()
        server = FakeListenBrainz(
            [listen(i * 300, track=f"Song {i}") for i in range(7)], page_size=3
        )

        result = self.poll(server)

        self.assertEqual(result["processed"], 7)
        self.assertEqual(plays(self.user), [START + i * 300 for i in range(7)])
        account.refresh_from_db()
        self.assertEqual(account.last_fetch_timestamp_uts, START + 1800)

    def test_listens_sharing_the_boundary_second_are_all_kept(self):
        self.account()
        server = FakeListenBrainz(
            [listen(0, "A"), listen(300, "B"), listen(300, "C"), listen(600, "D")],
            page_size=2,
        )

        self.poll(server)

        self.assertEqual(Music.objects.filter(user=self.user).count(), 4)

    def test_overlapping_polls_record_each_play_once_and_keep_repeats(self):
        self.account()
        server = FakeListenBrainz([listen(0), listen(600)], page_size=100)

        self.poll(server)
        second = self.poll(server)

        self.assertEqual(second["processed"], 0)
        self.assertEqual(plays(self.user), [START, START + 600])
        self.assertEqual(Music.objects.get(user=self.user).progress, 2)

    def test_failure_part_way_keeps_what_was_read(self):
        account = self.account()
        server = FakeListenBrainz(
            [listen(i * 300, track=f"Song {i}") for i in range(4)], page_size=2
        )

        def flaky(*args, **kwargs):
            if server.calls:
                raise listenbrainz_api.ListenBrainzAPIError("HTTP 503")
            return server(*args, **kwargs)

        with (
            patch.object(listenbrainz_api, "get_listens", flaky),
            patch.object(listenbrainz_api, "MAX_LISTENS_PER_REQUEST", 2),
        ):
            result = tasks.poll_listenbrainz_for_user(self.user.id)

        self.assertEqual(result["errors"], 1)
        account.refresh_from_db()
        self.assertEqual(account.last_fetch_timestamp_uts, START + 300)
        self.assertFalse(account.connection_broken)
        self.assertEqual(self.poll(server)["processed"], 2)

    def test_rejected_token_marks_the_account_broken(self):
        account = self.account(token=helpers.encrypt("secret-token"))

        with patch.object(
            listenbrainz_api,
            "get_listens",
            side_effect=listenbrainz_api.ListenBrainzAuthError("rejected"),
        ):
            tasks.poll_listenbrainz_for_user(self.user.id)

        account.refresh_from_db()
        self.assertTrue(account.connection_broken)

    def test_schedule_respects_the_switch_but_sync_now_does_not(self):
        self.account(auto_sync=False)
        server = FakeListenBrainz([listen(0)], page_size=100)

        self.assertEqual(self.poll(server)["processed"], 0)
        self.assertEqual(server.calls, [])
        with patch.object(listenbrainz_api, "get_listens", server):
            manual = tasks.poll_listenbrainz_for_user(self.user.id, manual=True)
        self.assertEqual(manual["processed"], 1)

    def test_lastfm_copy_with_other_casing_is_not_a_second_play(self):
        from app.services import music_scrobble

        self.account()
        self.poll(FakeListenBrainz([listen(0)], page_size=100))

        self.assertTrue(
            music_scrobble.is_duplicate_scrobble(
                self.user, START, "BAND", "song", None
            )
        )
        self.assertFalse(
            music_scrobble.is_duplicate_scrobble(
                self.user, START + 600, "Band", "Song", "Record"
            )
        )


class HistoryTests(Base):
    """Celery runs eagerly, so queueing walks the whole task chain."""

    def setUp(self):
        super().setUp()
        self.token_account = self.account(
            token=helpers.encrypt("secret-token"),
            last_fetch_timestamp_uts=START + 10_000,
        )

    def fake_download(self, listens):
        def download(token, export_id, target):
            target.write(export_zip(listens))
            target.flush()
            target.seek(0)

        return download

    def test_export_is_created_waited_for_and_imported(self):
        pending = {"export_id": 7, "status": "waiting"}
        done = {
            "export_id": 7,
            "status": "completed",
            "created": "2024-01-01T13:00:00+00:00",
        }
        with (
            patch.object(listenbrainz_api, "list_exports", return_value=[]),
            patch.object(listenbrainz_api, "create_export", return_value=pending) as new,
            patch.object(listenbrainz_api, "get_export", return_value=done),
            patch.object(
                listenbrainz_api,
                "download_export",
                self.fake_download([listen(0), listen(600)]),
            ),
        ):
            tasks.queue_history_import(self.token_account)

        new.assert_called_once_with("secret-token")
        self.token_account.refresh_from_db()
        self.assertEqual(self.token_account.history_import_status, "completed")
        self.assertIsNone(self.token_account.history_export_id)
        # Polling resumes from the moment the export was taken.
        self.assertEqual(
            self.token_account.last_fetch_timestamp_uts,
            int(datetime(2024, 1, 1, 13, tzinfo=UTC).timestamp()),
        )
        self.assertEqual(plays(self.user), [START, START + 600])
        run = ImportRun.objects.get(user=self.user)
        self.assertEqual((run.source, run.status), ("listenbrainz", "completed"))

    def test_pending_export_is_reused_instead_of_requested_again(self):
        pending = {"export_id": 3, "status": "in_progress"}
        with (
            patch.object(listenbrainz_api, "list_exports", return_value=[pending]),
            patch.object(listenbrainz_api, "create_export") as new,
            patch.object(tasks.prepare_listenbrainz_history, "apply_async") as later,
        ):
            tasks.prepare_listenbrainz_history(self.user.id, self.claim())

        new.assert_not_called()
        later.assert_called_once()
        self.token_account.refresh_from_db()
        self.assertEqual(self.token_account.history_export_id, 3)

    def claim(self):
        ListenBrainzAccount.objects.filter(pk=self.token_account.pk).update(
            history_import_status="queued", history_import_token="run-1"
        )
        return "run-1"

    def test_cancel_stops_the_waiting_chain(self):
        run_token = self.claim()
        self.token_account.refresh_from_db()
        tasks.cancel_history_import(self.token_account)

        with patch.object(listenbrainz_api, "list_exports") as listed:
            tasks.prepare_listenbrainz_history(self.user.id, run_token)

        listed.assert_not_called()
        self.token_account.refresh_from_db()
        self.assertEqual(self.token_account.history_import_status, "failed")

    def test_cancel_during_the_import_stops_recording(self):
        done = {"export_id": 7, "status": "completed"}
        listens = [listen(n * 600) for n in range(60)]
        record = music_scrobble.record_music_playback

        def cancel_on_first_play(event):
            self.token_account.refresh_from_db()
            if self.token_account.history_import_token:
                tasks.cancel_history_import(self.token_account)
            return record(event)

        with (
            patch.object(listenbrainz_api, "list_exports", return_value=[]),
            patch.object(listenbrainz_api, "create_export", return_value=done),
            patch.object(listenbrainz_api, "get_export", return_value=done),
            patch.object(
                listenbrainz_api, "download_export", self.fake_download(listens)
            ),
            patch.object(
                music_scrobble, "record_music_playback", cancel_on_first_play
            ),
        ):
            tasks.queue_history_import(self.token_account)

        # Stops at the next check, keeping what was already recorded.
        self.assertEqual(len(plays(self.user)), STOP_CHECK_EVERY)
        self.token_account.refresh_from_db()
        self.assertEqual(
            self.token_account.history_import_last_error_message, "Cancelled by user."
        )

    def test_damaged_download_fails_without_recording_anything(self):
        done = {"export_id": 7, "status": "completed"}

        def truncated(token, export_id, target):
            target.write(export_zip([listen(0)])[:40])
            target.seek(0)

        with (
            patch.object(listenbrainz_api, "list_exports", return_value=[]),
            patch.object(listenbrainz_api, "create_export", return_value=done),
            patch.object(listenbrainz_api, "get_export", return_value=done),
            patch.object(listenbrainz_api, "download_export", truncated),
        ):
            tasks.queue_history_import(self.token_account)

        self.token_account.refresh_from_db()
        self.assertEqual(self.token_account.history_import_status, "failed")
        self.assertTrue(self.token_account.history_import_last_error_message)
        self.assertEqual(plays(self.user), [])


class ViewTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def connect(self, **data):
        with patch.object(tasks.poll_listenbrainz_for_user, "delay"):
            return self.client.post(reverse("listenbrainz_connect"), data)

    def test_username_only_connects_and_schedules_without_history(self):
        with (
            patch.object(listenbrainz_api, "get_listens", return_value=[]),
            patch.object(tasks.prepare_listenbrainz_history, "delay") as history,
        ):
            self.connect(username="someone")

        account = ListenBrainzAccount.objects.get(user=self.user)
        self.assertEqual((account.username, account.token), ("someone", ""))
        history.assert_not_called()
        self.assertTrue(
            PeriodicTask.objects.filter(task="Poll ListenBrainz for user").exists()
        )

    def test_token_connects_as_its_owner_encrypted_and_queues_history(self):
        with (
            patch.object(listenbrainz_api, "validate_token", return_value="someone"),
            patch.object(tasks.prepare_listenbrainz_history, "delay") as history,
        ):
            self.connect(token="secret-token")

        account = ListenBrainzAccount.objects.get(user=self.user)
        self.assertEqual(account.username, "someone")
        self.assertNotIn("secret-token", account.token)
        history.assert_called_once()

    def test_adding_a_token_later_queues_the_history_import(self):
        self.account()
        with (
            patch.object(listenbrainz_api, "validate_token", return_value="someone"),
            patch.object(tasks.prepare_listenbrainz_history, "delay") as history,
        ):
            self.connect(token="secret-token")

        history.assert_called_once()

    def test_reconnecting_with_other_casing_keeps_the_checkpoint(self):
        self.account()
        with patch.object(listenbrainz_api, "get_listens", return_value=[]):
            self.connect(username="SomeOne")

        account = ListenBrainzAccount.objects.get(user=self.user)
        self.assertEqual(account.last_fetch_timestamp_uts, START - 1)

    def test_token_of_another_user_is_refused(self):
        with patch.object(listenbrainz_api, "validate_token", return_value="other"):
            self.connect(username="someone", token="secret-token")

        self.assertFalse(ListenBrainzAccount.objects.exists())

    def test_provider_pages_render_without_the_token(self):
        self.account(token=helpers.encrypt("secret-token"))

        for tab in ("connection", "import", "activity"):
            url = reverse("provider_detail", args=["listenbrainz"]) + f"?tab={tab}"
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, tab)
            self.assertNotContains(response, "secret-token")

    def test_native_app_payload_has_the_same_controls(self):
        self.account(token=helpers.encrypt("secret-token"))

        url = reverse("api_provider_detail", args=["listenbrainz"])
        response = self.client.get(url, {"tab": "import"})

        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for route in (
            "listenbrainz_auto_sync",
            "import_listenbrainz_history",
        ):
            self.assertIn(reverse(route), body, route)
        self.assertNotIn("secret-token", body)

    def test_disconnect_removes_account_and_schedule_but_keeps_listens(self):
        self.account()
        with patch.object(
            listenbrainz_api, "get_listens", FakeListenBrainz([listen(0)], 100)
        ):
            tasks.poll_listenbrainz_for_user(self.user.id)

        self.client.post(reverse("listenbrainz_disconnect"))

        self.assertFalse(ListenBrainzAccount.objects.exists())
        self.assertEqual(plays(self.user), [START])


class ClientTests(TestCase):
    def test_invalid_token_answer_is_an_auth_failure(self):
        with patch("integrations.listenbrainz_api.requests.request") as request:
            request.return_value.status_code = 200
            request.return_value.json.return_value = {"valid": False}
            with self.assertRaises(listenbrainz_api.ListenBrainzAuthError):
                listenbrainz_api.validate_token("nope")

    def test_rate_limit_waits_as_told_then_retries(self):
        class Response:
            def __init__(self, status):
                self.status_code = status
                self.headers = {"X-RateLimit-Reset-In": "7"}

            def json(self):
                return {"payload": {"listens": []}}

        with (
            patch(
                "integrations.listenbrainz_api.requests.request",
                side_effect=[Response(429), Response(200)],
            ),
            patch("integrations.listenbrainz_api.time.sleep") as sleep,
        ):
            self.assertEqual(listenbrainz_api.get_listens("someone", min_ts=1), [])

        sleep.assert_called_once_with(7.0)
