"""Browser behavior of the shared sidebar's account links."""

import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from app.tests.live_server import SerialStaticLiveServerTestCase
from users.models import SavedView


@tag("slow", "playwright")
class SidebarLinksBrowserTests(SerialStaticLiveServerTestCase):
    def test_links_and_logout(self):
        user = get_user_model().objects.create_user(username="sidebar-links")
        self.client.force_login(user)
        with (
            patch.dict("os.environ", {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"}),
            sync_playwright() as playwright,
            playwright.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")) as browser,
        ):
            context = browser.new_context(service_workers="block")
            context.add_cookies([{
                "name": "sessionid", "value": self.client.cookies["sessionid"].value,
                "url": self.live_server_url,
            }])
            page = context.new_page()
            page.goto(self.live_server_url + reverse("lists"))
            sidebar = page.locator("[data-sidebar-root]")
            expect(sidebar).to_have_attribute("data-react-mounted", "true", timeout=15000)
            settings = sidebar.get_by_role("link", name="Settings", exact=True)
            logout = sidebar.get_by_role("link", name="Logout", exact=True)
            expect(settings).to_have_attribute("href", reverse("account"))
            expect(logout).to_have_attribute("href", reverse("account_logout"))
            # A modifier-click must stay a plain link click so the browser can open
            # it in a new tab. Opening a real tab is not asserted: CI Chromium
            # sometimes never opens or loads it. Instead dispatch the click
            # synchronously and watch whether the sidebar cancels it (a promise
            # waiting on a window listener would hang if the sidebar stops
            # propagation). The link is pointed at a new tab first so an uncancelled
            # synthetic click cannot navigate this page.
            posts = []
            page.on("request", lambda request: posts.append(request.url) if request.method == "POST" else None)
            cancelled = page.evaluate(
                """() => {
                    const link = document.querySelector('[data-sidebar-root] a[href$="/accounts/logout/"]');
                    link.target = '_blank';
                    const event = new MouseEvent('click', {bubbles: true, cancelable: true, ctrlKey: true, metaKey: true});
                    let cancelled = false;
                    const preventDefault = event.preventDefault.bind(event);
                    event.preventDefault = () => { cancelled = true; preventDefault(); };
                    link.dispatchEvent(event);
                    link.removeAttribute('target');
                    return cancelled || event.defaultPrevented;
                }"""
            )
            self.assertFalse(cancelled, "the sidebar cancelled a modifier-click on Logout")
            page.wait_for_timeout(500)
            self.assertEqual(posts, [])
            self.assertEqual(context.request.get(self.live_server_url + reverse("account")).status, 200)
            page.bring_to_front()
            with page.expect_request(lambda request: request.method == "POST" and
                                     request.url.endswith(reverse("account_logout")), timeout=5000):
                logout.press("Enter")
            page.wait_for_url(lambda url: reverse("account_logout") not in str(url))
            self.assertNotEqual(context.request.get(self.live_server_url + reverse("account"), max_redirects=0).status, 200)
            self.client.force_login(user)
            context.add_cookies([{
                "name": "sessionid", "value": self.client.cookies["sessionid"].value,
                "url": self.live_server_url,
            }])
            page.goto(self.live_server_url + reverse("lists"))
            expect(sidebar).to_have_attribute("data-react-mounted", "true", timeout=15000)
            with page.expect_request(lambda request: request.method == "POST" and
                                     request.url.endswith(reverse("account_logout")), timeout=5000):
                sidebar.get_by_role("link", name="Logout", exact=True).click()
            context.close()

    def test_delete_saved_view(self):
        """Cancel returns to the menu trigger. One failed confirmation can be retried."""
        pins = {"nav": ["lists", "history"], "lists": []}
        user = get_user_model().objects.create_user(username="sidebar-views", sidebar_pins=pins)
        SavedView.objects.create(user=user, name="Earlier", media_type="movie", position=1)
        SavedView.objects.create(user=user, name="Later", media_type="movie", position=3)
        self.client.force_login(user)
        with (
            patch.dict("os.environ", {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"}),
            sync_playwright() as playwright,
            playwright.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")) as browser,
        ):
            for width in (390, 1440):
                saved = SavedView.objects.create(user=user, name="Weekend", media_type="movie", position=2, query="status=Planning")
                context = browser.new_context(service_workers="block", viewport={"width": width, "height": 850})
                context.add_cookies([{
                    "name": "sessionid", "value": self.client.cookies["sessionid"].value,
                    "url": self.live_server_url,
                }])
                page = context.new_page()
                writes = []
                page.on("request", lambda request, writes=writes: writes.append(request.url)
                        if request.method == "DELETE" else None)
                page.goto(self.live_server_url + reverse("lists"))
                sidebar = page.locator("[data-sidebar-root]")
                expect(sidebar).to_have_attribute("data-react-mounted", "true", timeout=15000)
                toggle = page.get_by_role("button", name="Toggle navigation menu")
                if width == 390:
                    toggle.press("Enter")
                sidebar.get_by_role("button", name="Saved Movies views").press("Enter")
                expect(sidebar.get_by_role("link", name="Weekend")).to_have_attribute("href", saved.get_absolute_url())
                options = sidebar.get_by_role("button", name="Options for Weekend")
                delete = page.get_by_role("button", name="Delete", exact=True)
                backdrop = page.get_by_role("button", name="Close menu", exact=True)
                cancel = page.get_by_role("button", name="Cancel", exact=True)
                options.press("Enter")
                expect(backdrop).to_be_focused()
                page.keyboard.press("Escape")
                expect(options).to_be_focused()
                for key in ("Escape", "Enter"):
                    options.press("Enter")
                    expect(backdrop).to_be_focused()
                    delete.press("Enter")
                    expect(cancel).to_be_focused()
                    page.keyboard.press(key)
                    expect(cancel).not_to_be_visible()
                    expect(options).to_be_focused()
                if width == 390:
                    page.keyboard.press("Escape")
                    expect(toggle).to_be_focused()
                    toggle.press("Enter")
                    expect(options).to_be_visible()
                self.assertEqual(writes, [])
                endpoint = f"{self.live_server_url}/api/v1/library/saved-views/{saved.pk}/"
                page.route(endpoint, lambda route: route.fulfill(status=500, body="{}"), times=1)
                options.press("Enter")
                expect(backdrop).to_be_focused()
                delete.press("Enter")
                expect(page.get_by_text("Your library and history will stay unchanged.")).to_be_visible()
                delete.evaluate("button => { button.click(); button.click(); }")
                expect(page.get_by_text("Could not delete this view. Try again.")).to_be_visible()
                self.assertEqual(writes, [endpoint])
                self.assertTrue(SavedView.objects.filter(pk=saved.pk).exists())
                with page.expect_navigation():
                    delete.click()
                self.assertEqual(writes, [endpoint, endpoint])
                self.assertEqual(
                    list(SavedView.objects.filter(user=user).order_by("position").values_list("name", flat=True)),
                    ["Earlier", "Later"],
                )
                user.refresh_from_db()
                self.assertEqual(user.sidebar_pins, pins)
                context.close()
