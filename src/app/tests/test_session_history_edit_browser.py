"""Editing a play from a title's Activity History, in a real browser."""

import os
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import tag
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from app.models import Item, MediaTypes, Movie, Sources, Status, Video, VideoPlay
from app.tests.live_server import SerialStaticLiveServerTestCase


@tag("slow", "playwright")
class SessionHistoryEditBrowserTests(SerialStaticLiveServerTestCase):
    """Only a click on the backdrop may dismiss the play editor (#2277)."""

    @classmethod
    def setUpClass(cls):
        """Start the browser."""
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()
        expect.set_options(timeout=15000)

    @classmethod
    def tearDownClass(cls):
        """Stop the browser."""
        expect.set_options(timeout=5000)
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def setUp(self):
        """Create a watched movie and sign in."""
        self.user = get_user_model().objects.create_user("viewer", password="12345")
        item = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Browser Movie",
            image=settings.IMG_NONE,
        )
        watched = timezone.now() - timedelta(days=5)
        self.movie = Movie.objects.create(
            user=self.user,
            item=item,
            status=Status.COMPLETED.value,
            start_date=watched,
            end_date=watched,
        )
        # No service worker, so a test can block a script before it is cached.
        self.context = self.browser.new_context(
            service_workers="block",
            viewport={"width": 1440, "height": 900},
        )
        self.page = self.context.new_page()
        self.page.goto(f"{self.live_server_url}/")
        self.page.get_by_placeholder("Enter your username").fill("viewer")
        self.page.get_by_placeholder("Enter your password").fill("12345")
        self.page.get_by_role("button", name="Sign in").click()
        expect(self.page.locator("#global-search")).to_be_visible()

    def tearDown(self):
        """Close the browser context before Django flushes the database."""
        self.context.close()
        super().tearDown()

    def open_editor(self):
        """Open the logged play from the title page's Activity History."""
        self.page.goto(
            f"{self.live_server_url}/details/manual/movie/1/browser-movie",
        )
        self.page.wait_for_function("() => window.htmx && window.Alpine")
        self.page.get_by_role("button", name="View play history").locator(
            "visible=true",
        ).first.click()
        self.history = self.page.get_by_role("dialog", name="Activity history")
        self.page.get_by_role("button", name="View activity for Browser Movie").click()
        self.wrapper = self.page.locator("[data-session-history-track-modal]")

    def react_notes(self):
        """Wait for the React editor to take over, then return its notes field."""
        expect(self.wrapper.locator("[data-track-fallback]")).to_be_hidden()
        notes = self.page.locator(
            "[role=dialog]:not([aria-label='Activity history']) textarea",
        )
        expect(notes).to_be_visible()
        # Escape from a text field is only heard once the fade-in has finished.
        expect(
            self.page.locator("[role=dialog][aria-modal=true]:not([aria-label])"),
        ).to_be_visible()
        return notes

    def test_history_video_menu_edits_and_removes_only_one_play(self):
        """The list opens a single editor and refreshes after confirmed deletion."""
        video = Video.objects.create(
            user=self.user, status=Status.COMPLETED.value, length_seconds=300,
            item=Item.objects.create(
                media_id="M7lc1UVf-VE", source=Sources.YOUTUBE.value,
                media_type=MediaTypes.VIDEO.value, title="History video", image=settings.IMG_NONE,
            ),
        )
        play = VideoPlay.objects.create(
            video=video, pk=video.pk + 100, end_date=timezone.now(),
            external_id="youtube:M7lc1UVf-VE:2027-01-01", observed_seconds=80,
        )
        page = self.page
        page.goto(f"{self.live_server_url}/history?layout=list")
        trigger = page.get_by_role("button", name="History video · Actions")
        trigger.focus()
        page.keyboard.press("Enter")
        edit = page.get_by_text("Edit tracking", exact=True).filter(visible=True)
        expect(edit).to_be_visible()
        page.keyboard.press("Escape")
        expect(edit).to_have_count(0)
        expect(trigger).to_be_focused()
        trigger.click()
        expect(edit).to_be_visible()
        page.set_viewport_size({"width": 1280, "height": 800})
        expect(edit).to_have_count(0)
        trigger.click()
        expect(edit).to_be_visible()
        self.assertLess(abs(trigger.bounding_box()["x"] - edit.bounding_box()["x"]), 250)
        edit.click()
        delete = page.get_by_text("Delete play", exact=True).filter(visible=True)
        expect(delete).to_be_visible()
        expect(page.locator("[data-track-fallback]")).to_be_hidden()
        delete.click()
        page.get_by_role("button", name="Cancel", exact=True).click()
        page.keyboard.press("Escape")
        trigger.click()
        delete.click()
        page.get_by_role("button", name="Delete play", exact=True).click()
        expect(trigger).to_have_count(0)
        self.assertFalse(VideoPlay.objects.filter(pk=play.pk).exists())
        self.assertTrue(Video.objects.filter(pk=video.pk).exists())

    def test_clicks_inside_the_editor_keep_it_open(self):
        """Labels, blank space and fields are not outside the editor."""
        self.open_editor()
        notes = self.react_notes()

        box = notes.bounding_box()
        self.page.mouse.click(box["x"] + 2, box["y"] - 12)  # the field's label
        self.page.mouse.click(box["x"] + 2, box["y"] + box["height"] + 4)
        self.page.mouse.click(box["x"] + 2, box["y"] - 12, button="right")
        notes.click()
        notes.press_sequentially("Still open")

        expect(self.wrapper).to_be_visible()
        expect(notes).to_have_value("Still open")

    def test_backdrop_and_escape_return_to_history(self):
        """Dismissing the editor leaves Activity History open."""
        self.open_editor()
        notes = self.react_notes()
        self.page.mouse.click(5, 5)
        expect(self.wrapper).to_be_hidden()
        expect(notes).to_have_count(0)
        expect(self.history).to_be_visible()

        self.page.get_by_role("button", name="View activity for Browser Movie").click()
        notes = self.react_notes()
        notes.click()
        self.page.keyboard.press("Escape")
        expect(self.wrapper).to_be_hidden()
        expect(self.history).to_be_visible()

    def test_saving_updates_the_play_and_the_history_list(self):
        """The refreshed list shows the note saved on that play."""
        self.open_editor()
        self.react_notes().fill("Saved from history")
        self.page.get_by_role("button", name="Update").click()
        expect(self.wrapper).to_be_hidden()
        expect(
            self.history.get_by_text("Saved from history").first,
        ).to_be_visible()
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.notes, "Saved from history")

    def test_fallback_form_closes_only_from_the_backdrop(self):
        """The server form keeps the same rule when the React adapter fails."""
        self.page.route("**/static/ui/mountTrackForm-*.js", lambda route: route.abort())
        self.open_editor()
        notes = self.wrapper.get_by_placeholder(
            "Add any notes or comments...",
        ).locator("visible=true")
        expect(notes).to_be_visible()
        notes.click()
        expect(self.wrapper).to_be_visible()
        self.page.mouse.click(5, 5)
        expect(self.wrapper).to_be_hidden()
        expect(self.history).to_be_visible()
