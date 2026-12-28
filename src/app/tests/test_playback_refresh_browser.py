"""Home's Now Playing card keeps its place when the page checks for changes."""

import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from app import live_playback
from app.models import MediaTypes, Sources
from app.tests.live_server import SerialStaticLiveServerTestCase

WATCH = """() => {
  const row = document.getElementById('active-playback-container');
  window.artwork = row.querySelector('img');
  window.removed = 0;
  new MutationObserver(records => records.forEach(record => {
    window.removed += record.removedNodes.length;
  })).observe(row, { childList: true });
}"""
COUNT_PAGE_FADES = """() => {
  window.fades = 0;
  document.addEventListener('animationstart', event => {
    window.fades += event.target.matches('main > .container');
  });
}"""
SAME_ARTWORK = """() => window.artwork.isConnected
  && window.artwork === document.querySelector('#active-playback-container img')"""


@tag("slow", "playwright")
class PlaybackRefreshBrowserTests(SerialStaticLiveServerTestCase):
    def play(self, **changes):
        now = int(timezone.now().timestamp())
        live_playback.set_user_playback_state(self.user.id, {
            "event_type": "media.play", "media_type": MediaTypes.EPISODE.value,
            "media_id": "1668", "source": Sources.TMDB.value, "rating_key": "rk",
            "title": "Third", "series_title": "First Show", "episode_title": "Third",
            "season_number": 1, "episode_number": 3, "view_offset_seconds": 600,
            "duration_seconds": 2666, "status": live_playback.PLAYBACK_STATUS_PLAYING,
            "updated_at_ts": now, "expires_at_ts": now + 600,
            "pause_expires_at_ts": None, "scrobble_expires_at_ts": None, **changes,
        })

    def check(self, page):
        with page.expect_response(lambda reply: "active-playback" in reply.url):
            page.evaluate("htmx.trigger('#active-playback-container', 'live-poll')")

    def test_a_check_updates_the_card_without_rebuilding_it(self):
        self.user = get_user_model().objects.create_user(username="now-playing")
        self.client.force_login(self.user)
        self.play()
        with (
            patch.dict("os.environ", {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"}),
            sync_playwright() as playwright,
            playwright.chromium.launch(
                executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            ) as browser,
        ):
            context = browser.new_context(service_workers="block")
            context.add_cookies([{
                "name": "sessionid", "value": self.client.cookies["sessionid"].value,
                "url": self.live_server_url,
            }])
            page = context.new_page()
            page.goto(self.live_server_url + reverse("home"))
            row = page.locator("#active-playback-container")
            card = row.locator("[data-playback-card-root]")
            expect(card).to_have_attribute("data-react-mounted", "true", timeout=15000)
            page.evaluate(WATCH)

            self.check(page)
            expect(card).to_contain_text("First Show")
            self.assertTrue(page.evaluate(SAME_ARTWORK))

            # New state reaches the same card.
            now = int(timezone.now().timestamp())
            self.play(
                status=live_playback.PLAYBACK_STATUS_PAUSED, view_offset_seconds=1447,
                pause_expires_at_ts=now + 600,
            )
            self.check(page)
            expect(card).to_have_attribute("data-playback-status", "paused")
            expect(card).to_contain_text("24:07 / 44:26")
            self.assertTrue(page.evaluate(SAME_ARTWORK))

            self.play(series_title="Second Show", media_id="1669", rating_key="rk2")
            self.check(page)
            expect(card).to_contain_text("Second Show")
            expect(card).not_to_contain_text("First Show")
            self.assertEqual(page.evaluate("window.removed"), 0)

            live_playback.clear_user_playback_state(self.user.id)
            self.check(page)
            expect(card).to_have_count(0)
            expect(row).to_be_hidden()

            # A card that starts is swapped in with artwork the browser already has.
            # React then replaces that markup, which must not replay the page's fade.
            page.evaluate(COUNT_PAGE_FADES)
            self.play()
            self.check(page)
            expect(card).to_have_attribute("data-react-mounted", "true")
            page.wait_for_timeout(300)
            self.assertEqual(page.evaluate("window.fades"), 0)
