"""Sending TubeHaus viewing to YouTube: what goes, once, and how it is confirmed."""

import datetime
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models.video import DeletedYouTubePlay
from integrations import youtube_history_export as export
from integrations.imports import youtube_history
from integrations.models import YouTubeAccount, YouTubeHistoryExport
from integrations.tests.test_youtube_history import FakeResponse, page, video
from integrations.tests.test_youtube_history_probe import COOKIES, watch_page
from users.provider_ui import import_activity

VIDEO_ID = "abcdefghijk"
Status = YouTubeHistoryExport.Status


class ExportTests(TestCase):
    """Against a YouTube and a clock that never leave the test."""

    def setUp(self):
        """Connect one account with sending on."""
        self.user = get_user_model().objects.create_user(username="send", password="x")
        self.account = YouTubeAccount.objects.create(
            user=self.user,
            cookies=youtube_history.encrypt_cookies(COOKIES),
        )
        export.set_enabled(self.account, True)
        self.listed = []
        self.reports = []
        self.status = 204
        from requests import Session as RealSession

        from integrations import youtube_history_api as api
        from integrations.tests.test_youtube_history import CONFIG_HTML

        test = self

        class Session(RealSession):
            def request(self, method, url, **kwargs):
                if url.startswith(api.WATCH_URL):
                    return FakeResponse(text=watch_page())
                if "/api/stats/" in url:
                    test.reports.append(url)
                    return FakeResponse(status=test.status)
                if method == "GET":
                    return FakeResponse(text=CONFIG_HTML % "account-1")
                return FakeResponse(payload=page(
                    ("Today", [video(i) for i in [*test.listed, "zzzzzzzzzzz"]]),
                ))

        for target, value in (
            ("integrations.youtube_history_api.requests.Session", Session),
            ("integrations.youtube_history_export.time.sleep", lambda _: None),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def watch(self, seconds=60, *, position=60, started=None, seen_before=None, live=False):
        """Feed one measured TubeHaus poll into the queue."""
        key = f"youtube:{VIDEO_ID}:{timezone.localdate()}"
        export.queue(
            self.user,
            [{"id": VIDEO_ID, "key": key, "position": position, "length": 600, "live": live}],
            {key: (seconds, started or timezone.now())},
            seen_before,
        )

    def run_due(self):
        """Make everything due now and send it."""
        YouTubeHistoryExport.objects.exclude(next_attempt_at=None).update(
            next_attempt_at=timezone.now(),
        )
        return export.send(self.user.pk)

    def row(self):
        """Return the only delivery."""
        return YouTubeHistoryExport.objects.get()

    def test_a_watch_is_sent_once_and_confirmed_from_the_history(self):
        """Accepted is not recorded until the history lists it."""
        self.watch(60, position=300)
        self.run_due()

        self.assertEqual(self.row().status, Status.SENT)
        self.assertIn("st=240.000", self.reports[1])
        self.assertIn("et=300.000", self.reports[1])
        self.listed = [VIDEO_ID]
        self.run_due()
        self.assertEqual(self.row().status, Status.RECORDED)
        self.watch(60)
        self.run_due()
        self.assertEqual(len(self.reports), 2)

    def test_a_send_does_not_wait_behind_backfills(self):
        routes = settings.CELERY_TASK_ROUTES
        self.assertEqual(
            routes["Send YouTube watch history"],
            routes["Import from TubeHaus (Recurring)"],
        )

    def test_the_activity_history_has_one_row_for_what_was_sent(self):
        def send_rows():
            results = import_activity(self.user, sources={"youtube"})["results"]
            return [row for row in results if row["id"] == "youtube-send"]

        [row] = send_rows()
        self.assertEqual((row["summary"], row["items"]), ("Nothing sent yet", []))

        self.watch()

        [row] = send_rows()
        self.assertEqual(row["summary"], "1 waiting")
        self.assertEqual([item["value"] for item in row["items"]], ["Waiting"])
        # The tab polls until the send settles.
        self.assertTrue(import_activity(self.user, sources={"youtube"})["active"])
        YouTubeHistoryExport.objects.update(status=Status.RECORDED)
        self.assertFalse(import_activity(self.user, sources={"youtube"})["active"])

    def test_the_platform_picker_turns_sending_on_and_off(self):
        self.client.force_login(self.user)
        url = reverse("youtube_send_history")

        def options():
            response = self.client.get(
                reverse("provider_detail", args=["youtube"]) + "?tab=sync",
            )
            [field] = response.context["provider_detail"]["forms"]["youtube_send"]["fields"]
            return {option["value"]: option["disabled"] for option in field["options"]}

        self.assertEqual(options(), {"tubehaus": True})
        # Nothing checked posts no value at all, and turns sending off.
        self.client.post(url, {})
        self.account.refresh_from_db()
        self.assertFalse(self.account.send_history)
        self.client.post(url, {"platforms": ["tubehaus"]})
        self.account.refresh_from_db()
        self.assertTrue(self.account.send_history)

    def test_never_listed_ends_unconfirmed_without_resending(self):
        """An accepted request is not repeated."""
        self.watch()
        for _ in range(6):
            self.run_due()

        self.assertEqual(self.row().status, Status.UNCONFIRMED)
        self.assertEqual(len(self.reports), 2)

    def test_what_youtube_already_has_is_not_sent(self):
        """A watch on another device is enough."""
        self.watch()
        self.listed = [VIDEO_ID]
        self.run_due()

        self.assertEqual(self.row().status, Status.ALREADY_THERE)
        self.assertEqual(self.reports, [])

    def test_short_views_add_up_before_anything_is_queued(self):
        """A glance is not a watch."""
        self.watch(10)
        self.assertEqual(self.row().status, Status.WAITING)
        self.run_due()
        self.assertEqual(self.reports, [])
        self.watch(25)
        self.assertEqual(self.row().status, Status.PENDING)

    def test_insufficient_evidence_is_skipped(self):
        """Old, live and single-reading viewing never queue."""
        self.watch(started=timezone.now() - datetime.timedelta(days=1))
        self.watch(live=True)
        self.watch(seen_before=set())

        self.assertEqual(YouTubeHistoryExport.objects.count(), 0)

    def test_a_play_deleted_while_waiting_is_not_sent(self):
        """The delete wins over the queue."""
        self.watch()
        DeletedYouTubePlay.objects.create(
            user=self.user,
            external_id=f"youtube:{VIDEO_ID}:{timezone.localdate()}",
        )
        self.run_due()

        self.assertEqual(self.reports, [])
        self.assertEqual(YouTubeHistoryExport.objects.count(), 0)

    def test_a_report_that_times_out_is_checked_and_never_repeated(self):
        """It may have arrived."""
        self.watch()
        self.status = 500
        for _ in range(6):
            self.run_due()

        self.assertEqual(len(self.reports), 1)
        self.assertEqual(self.row().status, Status.UNCONFIRMED)

    def test_a_new_account_forgets_what_the_old_one_was_sent(self):
        """The same video can then go to the new account."""
        self.watch()
        self.run_due()
        export.stop(self.account, "a different account connected", new_account=True)

        self.assertEqual(YouTubeHistoryExport.objects.count(), 0)

    def test_turning_it_off_drops_what_was_waiting(self):
        """Nothing goes out afterwards."""
        self.watch()
        export.set_enabled(self.account, False)
        self.run_due()
        self.watch()

        self.assertEqual(YouTubeHistoryExport.objects.count(), 0)
        self.assertEqual(self.reports, [])

    def test_a_challenge_pauses_the_account(self):
        """Floppy backs off instead of trying again each minute."""
        self.watch()
        self.status = 429
        self.run_due()

        self.account.refresh_from_db()
        self.assertGreater(self.account.retry_after, timezone.now())
        self.run_due()
        self.assertEqual(len(self.reports), 1)

    def test_an_echo_after_midnight_is_recognised(self):
        """YouTube dates the write by when it arrived."""
        self.watch()
        self.run_due()
        today = timezone.localdate()
        YouTubeHistoryExport.objects.update(day=today - datetime.timedelta(days=1))

        self.assertTrue(export.is_echo(self.user, VIDEO_ID, today))
        self.assertFalse(export.is_echo(self.user, "zzzzzzzzzzz", today))

    def test_the_report_names_no_secrets(self):
        """It is meant to be pasted into a chat."""
        from io import StringIO

        self.watch()
        self.run_due()
        out = StringIO()
        call_command("youtube_history_report", "--username=send", stdout=out)

        self.assertIn(f"{VIDEO_ID} day=", out.getvalue())
        self.assertNotIn("secret", out.getvalue())

    def test_the_sync_tab_shows_the_switch(self):
        """Web and app read the same model."""
        self.client.force_login(self.user)
        url = reverse("provider_detail", args=["youtube"]) + "?tab=sync"

        self.assertContains(self.client.get(url), "youtube/send-history")
        self.client.post(reverse("youtube_send_history"), {})
        self.account.refresh_from_db()
        self.assertFalse(self.account.send_history)
