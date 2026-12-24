"""Browser coverage for acting on a tracking control before the page settles.

Each test holds the response, script or animation it is about, so the order of
events is fixed instead of depending on how busy the machine is.
"""

import os
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from app.models import TV, Item, MediaTypes, Movie, Sources, Status
from app.tests.live_server import SerialStaticLiveServerTestCase

WAIT = 15000


@tag("slow", "playwright")
class TrackFormTimingBrowserTests(SerialStaticLiveServerTestCase):
    """What someone does early must survive the rest of the page arriving."""

    def setUp(self):
        """Sign in and open a page on a detail page with several actions."""
        self.user = get_user_model().objects.create_user(username="track-timing")
        self.client.force_login(self.user)
        item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="http://example.com/image.jpg",
            runtime_minutes=95,
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )
        self.detail_url = self.live_server_url + reverse(
            "media_details",
            kwargs={
                "source": item.source,
                "media_type": item.media_type,
                "media_id": item.media_id,
                "title": "test-movie",
            },
        )
        metadata = {
            "media_id": "238",
            "title": item.title,
            "media_type": item.media_type,
            "source": item.source,
            "image": item.image,
            "max_progress": 1,
            "details": {"release_date": "2019-11-08"},
            "related": {},
        }
        for change in (
            patch.dict(os.environ, {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"}),
            patch(
                "app.providers.services.get_media_metadata",
                side_effect=lambda *_args, **_kwargs: dict(metadata),
            ),
        ):
            change.start()
            self.addCleanup(change.stop)
        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"),
        )
        self.addCleanup(browser.close)
        context = browser.new_context(service_workers="block")
        context.add_cookies(
            [
                {
                    "name": "sessionid",
                    "value": self.client.cookies["sessionid"].value,
                    "url": self.live_server_url,
                },
            ],
        )
        self.page = context.new_page()

    def hold(self, pattern):
        """Hold matching requests; the returned function lets them all go."""
        held = []

        def keep(route):
            held.append(route)

        self.page.route(pattern, keep)

        def release():
            for route in held:
                route.continue_()
            self.page.unroute(pattern)

        return held, release

    def wait_until_held(self, held):
        """Wait for the browser to have asked for what is being held."""
        for _attempt in range(WAIT // 50):
            if held:
                return
            self.page.wait_for_timeout(50)
        self.fail("The browser never made the request this test holds.")

    def test_reopened_form_waits_for_its_own_copy(self):
        """The previous copy must not be offered and then replaced mid-edit."""
        self.page.goto(self.detail_url)
        split = self.page.locator("[data-track-split-root]")
        more = split.get_by_role("button", name="More tracking actions")
        dialog = self.page.get_by_role("dialog", name="Test Movie")
        more.click(timeout=WAIT)
        split.get_by_role("button", name="Add new entry").click()
        expect(dialog).to_be_visible(timeout=WAIT)
        dialog.get_by_role("button", name="Close", exact=True).click()
        expect(dialog).to_have_count(0)

        held, release = self.hold("**/track_modal/**")
        more.click()
        split.get_by_role("button", name="Add new entry").click()
        self.wait_until_held(held)
        expect(dialog).to_have_count(0)

        release()
        expect(dialog).to_be_visible(timeout=WAIT)
        dialog.get_by_role("button", name=re.compile(r"^When:")).click()
        self.page.get_by_role("radio", name="Starting now", exact=True).click()
        expect(
            dialog.get_by_role("button", name=re.compile(r"^(Start|End) date:")),
        ).to_have_count(2)

    def test_actions_menu_opened_early_stays_open(self):
        """A menu opened on the server's button survives the shared button."""
        held, release = self.hold("**/static/ui/mountDetailTrackSplit-*.js")
        self.page.goto(self.detail_url, wait_until="commit")
        early = self.page.locator("[data-track-split-fallback]")
        early.get_by_role("button", name="More tracking actions").click(timeout=WAIT)
        expect(early.get_by_role("button", name="Add new entry")).to_be_visible()
        self.wait_until_held(held)

        release()
        split = self.page.locator("[data-track-split-root]")
        more = split.get_by_role("button", name="More tracking actions")
        expect(more).to_be_visible(timeout=WAIT)
        expect(split.get_by_role("button", name="Add new entry")).to_be_visible()
        more.click()
        expect(split.get_by_role("button", name="Add new entry")).to_have_count(0)

    def test_closing_menu_leaves_the_next_field_focused(self):
        """Typing started while a menu fades out must all reach the field."""
        show = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Friends",
        )
        TV.objects.create(item=show, user=self.user, status=Status.PLANNING.value)
        self.page.goto(self.live_server_url + reverse("create_entry"))
        media_type = self.page.get_by_role("button", name=re.compile(r"^Media Type:"))
        media_type.click(timeout=WAIT)
        option = self.page.get_by_role("radio", name="TV Season", exact=True)
        expect(option).to_be_visible()
        # Make the 0.25 second fade last long enough to act during it.
        devtools = self.page.context.new_cdp_session(self.page)
        devtools.send("Animation.enable")
        devtools.send("Animation.setPlaybackRate", {"playbackRate": 0.1})
        option.click(force=True)
        search = self.page.get_by_placeholder("Search for a TV show...")
        search.click()
        expect(option).to_have_count(1)
        self.page.keyboard.type("f")
        expect(option).to_have_count(0, timeout=WAIT)
        self.page.keyboard.type("ri")
        expect(search).to_have_value("fri")
        self.page.get_by_role("button", name="Friends").click()

        # With nothing else chosen, focus still goes back to the menu's button.
        devtools.send("Animation.setPlaybackRate", {"playbackRate": 1})
        media_type.click()
        self.page.keyboard.press("Escape")
        expect(option).to_have_count(0)
        expect(media_type).to_be_focused()
