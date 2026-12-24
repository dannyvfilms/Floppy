"""The shared layout switch beside the filter bar."""

import json
import re

from django.contrib.auth import get_user_model
from django.test import TestCase, tag
from django.urls import reverse
from playwright.sync_api import sync_playwright

from app.tests.live_server import SerialStaticLiveServerTestCase
from lists.models import CustomList


class ViewToggleTests(TestCase):
    """Every page with a layout switch renders the one shared component."""

    def setUp(self):
        """Sign in the owner of one list."""
        self.user = get_user_model().objects.create_user(username="viewer", password="x")
        self.client.force_login(self.user)

    def _props(self, url):
        """Return the switch's props, failing unless the page has exactly one."""
        html = self.client.get(url).content.decode()
        roots = re.findall(r'data-view-toggle data-props-id="([^"]+)"', html)
        self.assertEqual(len(roots), 1)
        payload = re.search(rf'<script id="{roots[0]}"[^>]*>(.*?)</script>', html, re.DOTALL)
        return json.loads(payload[1])

    def test_list_offers_tiers_and_smart_list_does_not(self):
        """Tiers need a hand-made order, which a smart list has no place for."""
        for smart, views in ((False, ["grid", "table", "tiers"]), (True, ["grid", "table"])):
            custom_list = CustomList.objects.create(name="Films", owner=self.user, is_smart=smart)
            props = self._props(reverse("list_detail", args=[custom_list.public_reference]))
            self.assertEqual([view["value"] for view in props["views"]], views)
            self.assertEqual(props["formId"], "smart-filter-form" if smart else "filter-form")

    def test_collection_uses_the_same_switch(self):
        """Collection refreshes its own results through the same component."""
        props = self._props(reverse("collection_list"))
        self.assertEqual([view["value"] for view in props["views"]], ["grid", "table"])
        self.assertEqual(props["target"], "#collection-view")


@tag("slow", "playwright")
class ViewToggleBrowserTests(SerialStaticLiveServerTestCase):
    """The filters and the layout switch share one line on every phone width."""

    def test_filters_and_switch_stay_on_one_line(self):
        """The narrowest phone shortens labels and never wraps, in either layout."""
        user = get_user_model().objects.create_user(username="narrow", password="12345")
        custom_list = CustomList.objects.create(name="Films", owner=user)
        list_path = reverse("list_detail", args=[custom_list.public_reference])
        with sync_playwright() as playwright, playwright.chromium.launch() as browser:
            page = browser.new_page(viewport={"width": 390, "height": 800})
            page.goto(self.live_server_url)
            page.get_by_placeholder("Enter your username").fill("narrow")
            page.get_by_placeholder("Enter your password").fill("12345")
            page.get_by_role("button", name="Sign in").click()
            for path in (list_path, reverse("collection_list")):
                page.goto(f"{self.live_server_url}{path}")
                trigger = page.get_by_role("button", name="View: Grid View")
                trigger.click()
                page.get_by_role("radio", name="Table View").click()
                page.get_by_role("button", name="View: Table View").wait_for()
                for width in (390, 320):
                    page.set_viewport_size({"width": width, "height": 800})
                    page.wait_for_timeout(200)
                    spread = page.locator(".filter-toolbar").evaluate("""bar => {
                      const middles = [...bar.querySelectorAll('button,[role=button]')]
                        .map(e => e.getBoundingClientRect())
                        .filter(r => r.width && r.height)
                        .map(r => (r.top + r.bottom) / 2);
                      return Math.max(...middles) - Math.min(...middles);
                    }""")
                    self.assertLess(spread, 12, (path, width))
                page.set_viewport_size({"width": 390, "height": 800})
            # Wide screens show one icon per layout, each named when the mouse rests on it.
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto(f"{self.live_server_url}{list_path}")
            switch = page.locator("[data-view-toggle]")
            switch.get_by_role("button", name="Table View").wait_for()
            self.assertEqual(
                switch.locator("button svg > title").all_text_contents(),
                ["Grid View", "Table View", "Tier View"],
            )
