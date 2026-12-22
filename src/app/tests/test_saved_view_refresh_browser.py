"""Browser regression for #2294: refresh keeps a saved view, parent click clears it."""

import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from app.models import Item, Movie, Sources, Status
from app.tests.live_server import SerialStaticLiveServerTestCase
from users.models import SavedView


@tag("slow", "playwright")
class SavedViewRefreshBrowserTests(SerialStaticLiveServerTestCase):
    def test_refresh_preserves_saved_view_and_parent_click_clears_it(self):
        user = get_user_model().objects.create_user(username="saved-view-refresh")
        for title, status in (("Finished Film", Status.COMPLETED.value), ("Planning Film", Status.PLANNING.value)):
            item = Item.objects.create(
                media_id=title,
                title=title,
                source=Sources.MANUAL.value,
                media_type="movie",
                image="/static/img/placeholder.svg",
            )
            Movie.objects.create(item=item, user=user, status=status)
        SavedView.objects.create(
            user=user,
            media_type="movie",
            name="Finished",
            query="status=Completed&sort=title&direction=asc",
        )
        library = reverse("medialist", args=["movie"])
        self.client.force_login(user)
        with (
            patch.dict("os.environ", {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"}),
            sync_playwright() as playwright,
            playwright.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")) as browser,
        ):
            context = browser.new_context(service_workers="block", viewport={"width": 1440, "height": 1000})
            context.add_cookies([{
                "name": "sessionid", "value": self.client.cookies["sessionid"].value,
                "url": self.live_server_url,
            }])
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(self.live_server_url + library)
            sidebar = page.locator("[data-sidebar-root]")
            expect(sidebar).to_have_attribute("data-react-mounted", "true", timeout=15000)
            count = page.locator("[data-result-count]").first
            expect(count).to_have_text("2", timeout=15000)

            sidebar.get_by_role("button", name="Saved Movies views").click()
            finished = sidebar.get_by_role("link", name="Finished", exact=True).first
            finished.click()
            page.wait_for_url(lambda url: "status=Completed" in str(url), timeout=15000)
            expect(count).to_have_text("1", timeout=15000)
            expect(finished).to_have_attribute("aria-current", "page", timeout=15000)
            shots_dir = os.environ.get("FLOPPY_SAVED_VIEW_SCREENSHOTS")
            if shots_dir:
                page.screenshot(path=f"{shots_dir}/saved-view-applied.png")

            page.reload()
            page.wait_for_load_state("networkidle")
            self.assertIn("status=Completed", page.url)
            expect(count).to_have_text("1", timeout=15000)
            finished = page.locator("[data-sidebar-root]").get_by_role("link", name="Finished", exact=True).first
            expect(finished).to_have_attribute("aria-current", "page", timeout=15000)
            if shots_dir:
                page.screenshot(path=f"{shots_dir}/saved-view-after-reload.png")

            parent = page.locator(f'[data-sidebar-root] a[href^="{library}"]').first
            parent.click()
            page.wait_for_load_state("networkidle")
            expect(count).to_have_text("2", timeout=15000)
            finished = page.locator("[data-sidebar-root]").get_by_role("link", name="Finished", exact=True).first
            expect(finished).not_to_have_attribute("aria-current", "page", timeout=15000)
            if shots_dir:
                page.screenshot(path=f"{shots_dir}/parent-clears-view.png")

            page.reload()
            page.wait_for_load_state("networkidle")
            expect(count).to_have_text("2", timeout=15000)
            self.assertEqual(errors, [])
            context.close()
