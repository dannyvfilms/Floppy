"""Exercise the YouTube connection form with synthetic pasted commands only."""

import gzip
import os
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.decorators import login_not_required
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.test import override_settings, tag
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from playwright.sync_api import expect, sync_playwright

from app.tests.live_server import SerialStaticLiveServerTestCase
from integrations import youtube_views
from integrations.imports.helpers import MediaImportError
from integrations.tests.test_youtube_paste import webkit_quoted


@login_not_required
@csrf_exempt
def synthetic_connect(request):
    """Run the real view, stopping before any provider request or database write."""
    messages = []
    parsed = []

    def stop_at_provider(cookies):
        parsed.append(cookies)
        raise MediaImportError("Synthetic paste parsed.")

    def result(_request):
        return JsonResponse({
            "submitted": request.POST.get("cookie"),
            "message": messages[0],
            "parsed": parsed,
        })

    with (
        patch.object(youtube_views.youtube_history, "client_for", side_effect=stop_at_provider),
        patch.object(youtube_views.messages, "error", side_effect=lambda _request, msg: messages.append(msg)),
        patch.object(youtube_views.logger, "warning"),
        patch.object(youtube_views, "_redirect", side_effect=result),
    ):
        return youtube_views.youtube_connect(request)


urlpatterns = [path("test/youtube/connect", synthetic_connect)]


@tag("slow", "playwright")
@override_settings(ROOT_URLCONF=__name__)
class YouTubePasteBrowserTests(SerialStaticLiveServerTestCase):
    databases = set()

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

    def form_page(self, mounted):
        """Render the production connection template and optionally mount React."""
        model = {
            "title": "YouTube",
            "connectUrl": "/test/youtube/connect",
            "submitLabel": "Connect YouTube",
            "csrf": "synthetic",
            "fields": [{"name": "cookie", "label": "cURL", "type": "password", "required": True}],
        }
        fragment = render_to_string("users/components/account_connection.html", {
            "account_connection": model,
            "csrf_token": "synthetic",
        })
        context = self.browser.new_context(service_workers="block")
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=self.live_server_url)
        self.addCleanup(context.close)
        origin = urlsplit(self.live_server_url).netloc
        context.route("**/*", lambda route: (
            route.continue_() if urlsplit(route.request.url).netloc == origin else route.abort()
        ))
        page = context.new_page()
        page.goto(self.live_server_url + "/static/css/main.css")
        script = '<script type="module" src="/static/ui/settings-islands.js"></script>' if mounted else ""
        page.set_content(f"<!doctype html><html><body>{fragment}{script}</body></html>")
        if mounted:
            expect(page.locator("[data-account-connection-root]")).to_have_attribute(
                "data-react-mounted", "true"
            )
        return page

    def submit(self, page, text):
        field = page.locator('input[type="password"]')
        field.focus()
        # Playwright 1.62 isolates the headless clipboard from the OS.
        page.evaluate("(text) => navigator.clipboard.writeText(text)", text)
        page.keyboard.press("Meta+V" if sys.platform == "darwin" else "Control+V")
        with page.expect_navigation() as navigation:
            page.get_by_role("button", name="Connect YouTube").click()
        return navigation.value.json()

    def test_multiline_and_flattened_commands(self):
        body = gzip.compress(bytes(range(256)), mtime=0).decode("latin-1")
        for mounted in (False, True):
            for flag in (
                "-b 'SAPISID=synthetic; LOGIN_INFO=synthetic'",
                "-H 'Cookie: SAPISID=synthetic; LOGIN_INFO=synthetic'",
            ):
                for separator in (" \\\n", " \\\n  ", " \\\r\n", " \\ ", " "):
                    with self.subTest(mounted=mounted, flag=flag, separator=repr(separator)):
                        page = self.form_page(mounted)
                        command = separator.join([
                            "curl 'https://www.youtube.com/youtubei/v1/guide'",
                            "-X 'POST'",
                            flag,
                            "-H 'Authorization: synthetic'",
                            "--data-raw " + webkit_quoted(body),
                        ])
                        result = self.submit(page, command)
                        flattened = command.replace("\r\n", " ").replace("\n", " ")
                        self.assertEqual(result["submitted"], flattened)
                        self.assertEqual(result["message"], "Synthetic paste parsed.")
                        self.assertEqual(result["parsed"], [
                            {"SAPISID": "synthetic", "LOGIN_INFO": "synthetic"},
                        ])
