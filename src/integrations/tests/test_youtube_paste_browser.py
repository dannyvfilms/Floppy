"""Exercise the YouTube connection form with synthetic pasted commands only."""

import gzip
import os
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from app.tests.live_server import SerialStaticLiveServerTestCase
from integrations import youtube_views
from integrations.imports.helpers import MediaImportError
from integrations.tests.test_youtube_paste import webkit_quoted


@tag("slow", "playwright")
class YouTubePasteBrowserTests(SerialStaticLiveServerTestCase):
    """Run the real page and view, stopping before any provider request."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.allow_async = patch.dict(os.environ, {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"})
        cls.allow_async.start()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.allow_async.stop()
        super().tearDownClass()

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username="paste-proof"))
        self.context = self.browser.new_context(service_workers="block")
        self.addCleanup(self.context.close)
        self.context.set_default_timeout(8000)
        self.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=self.live_server_url)
        self.context.add_cookies([{
            "name": settings.SESSION_COOKIE_NAME,
            "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
            "url": self.live_server_url,
        }])
        origin = urlsplit(self.live_server_url).netloc
        self.context.route("**/*", lambda route: (
            route.continue_() if urlsplit(route.request.url).netloc == origin else route.abort()
        ))

    def test_multiline_and_flattened_commands(self):
        parsed = []

        def stop_at_provider(cookies):
            parsed.append(cookies)
            raise MediaImportError("Synthetic paste parsed.")

        body = gzip.compress(bytes(range(256)), mtime=0).decode("latin-1")
        page = self.context.new_page()
        page.goto(self.live_server_url + reverse("provider_detail", args=["youtube"]) + "?tab=connection")
        connect = reverse("api_provider_connect", args=["youtube"])
        with patch.object(youtube_views.youtube_history, "client_for", side_effect=stop_at_provider), \
             patch.object(youtube_views.logger, "warning"):
            for flag in (
                "-b 'SAPISID=synthetic; LOGIN_INFO=synthetic'",
                "-H 'Cookie: SAPISID=synthetic; LOGIN_INFO=synthetic'",
            ):
                for separator in (" \\\n", " \\\n  ", " \\\r\n", " \\ ", " "):
                    with self.subTest(flag=flag, separator=repr(separator)):
                        parsed.clear()
                        command = separator.join([
                            "curl 'https://www.youtube.com/youtubei/v1/guide'",
                            "-X 'POST'",
                            flag,
                            "-H 'Authorization: synthetic'",
                            "--data-raw " + webkit_quoted(body),
                        ])
                        field = page.get_by_label("cURL")
                        field.fill("")
                        # Playwright 1.62 isolates the headless clipboard from the OS.
                        page.evaluate("(text) => navigator.clipboard.writeText(text)", command)
                        page.keyboard.press("Meta+V" if sys.platform == "darwin" else "Control+V")
                        with page.expect_response(lambda response: connect in response.url) as reply:
                            page.get_by_role("button", name="Connect YouTube").click()
                        flattened = command.replace("\r\n", " ").replace("\n", " ")
                        self.assertIn(flattened, reply.value.request.post_data_json.values())
                        expect(page.get_by_text("Synthetic paste parsed.")).to_be_visible()
                        self.assertEqual(parsed, [{"SAPISID": "synthetic", "LOGIN_INFO": "synthetic"}])
