"""The watch-history write probe, against a YouTube that never leaves."""

import json
from io import StringIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase
from requests import Session as RealSession

from integrations import youtube_history_api as api
from integrations.imports import youtube_history
from integrations.models import YouTubeAccount
from integrations.tests.test_youtube_history import (
    CONFIG_HTML,
    FakeResponse,
    page,
    video,
)

VIDEO_ID = "abcdefghijk"
COOKIES = {"SAPISID": "secret-sapisid", "LOGIN_INFO": "secret-login"}


def watch_page(host="s.youtube.com"):
    """Build a watch page carrying the player response."""
    player = {
        "videoDetails": {"videoId": VIDEO_ID, "lengthSeconds": "600"},
        "playbackTracking": {
            key: {"baseUrl": f"https://{host}/api/stats/{name}?docid={VIDEO_ID}&len=600"}
            for key, name in (
                ("videostatsPlaybackUrl", "playback"),
                ("videostatsWatchtimeUrl", "watchtime"),
            )
        },
    }
    return f"<script>var ytInitialPlayerResponse = {json.dumps(player)};var a;</script>"


class ProbeTests(TestCase):
    """Nothing is written unasked, and only real viewing is claimed."""

    def setUp(self):
        """Connect one account and serve it a fake YouTube."""
        user = get_user_model().objects.create_user(username="probe", password="x")
        YouTubeAccount.objects.create(
            user=user,
            cookies=youtube_history.encrypt_cookies(COOKIES),
        )
        self.reports = []
        self.records = True
        self.watch_html = watch_page()
        test = self

        class Session(RealSession):
            def request(self, method, url, **kwargs):
                if url.startswith(api.WATCH_URL):
                    return FakeResponse(text=test.watch_html)
                if "/api/stats/" in url:
                    test.reports.append(url)
                    return FakeResponse(status=204)
                if method == "GET":
                    return FakeResponse(text=CONFIG_HTML % "account-1")
                rows = [video(VIDEO_ID, percent=10)] if test.reports and test.records else []
                return FakeResponse(
                    payload=page(("Today", [*rows, video("zzzzzzzzzzz")])),
                )

        for target, value in (
            ("integrations.youtube_history_api.requests.Session", Session),
            ("integrations.management.commands.youtube_history_probe.time.sleep", lambda _: None),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_probe(self, *args):
        """Run the command and return what it printed."""
        out = StringIO()
        call_command(
            "youtube_history_probe",
            "--username=probe",
            f"--video=https://www.youtube.com/shorts/{VIDEO_ID}",
            *args,
            stdout=out,
        )
        return out.getvalue()

    def test_without_send_nothing_is_reported(self):
        """A dry run only reads."""
        self.assertIn("Nothing sent", self.run_probe("--watched-seconds=60"))
        self.assertEqual(self.reports, [])

    def test_a_partial_watch_reports_only_what_was_watched(self):
        """No report claims the rest of the video."""
        out = self.run_probe("--watched-seconds=60", "--send")

        self.assertEqual(len(self.reports), 2)
        for url in self.reports:
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(query["cmt"], ["60.000"])
            self.assertEqual(query.get("et", ["60.000"]), ["60.000"])
        self.assertIn("RECORDED: listed under 'Today'", out)
        self.assertIn("progress bar 10%", out)
        self.assertNotIn("secret", out)

    def test_without_watched_seconds_no_watch_time_is_reported(self):
        """Only the history entry is asked for."""
        self.run_probe("--send")

        self.assertEqual(len(self.reports), 1)
        self.assertIn("/api/stats/playback", self.reports[0])

    def test_an_accepted_report_is_not_called_recorded(self):
        """HTTP 204 with no history entry is a failure."""
        self.records = False

        self.assertIn("NOT RECORDED", self.run_probe("--send"))

    def test_cookies_are_not_sent_to_another_host(self):
        """A tracking link off YouTube is refused before anything is sent."""
        self.watch_html = watch_page("s.youtube.com.example.org")

        with self.assertRaises(CommandError):
            self.run_probe("--send")
        self.assertEqual(self.reports, [])

    def test_more_than_the_length_is_refused(self):
        """A 10 minute video cannot have been watched for longer."""
        with self.assertRaises(CommandError):
            self.run_probe("--watched-seconds=601", "--send")
        self.assertEqual(self.reports, [])
