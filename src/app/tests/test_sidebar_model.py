"""The signed-in sidebar is mounted as the shared React component."""

import json
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.sidebar_model import ICON_DIR, file_icon


class SidebarModelTest(TestCase):
    """The page carries the sidebar's props, and every icon it uses parses."""

    def setUp(self):
        """Sign in a user."""
        self.user = get_user_model().objects.create_user("sidebar-user", password="x")
        self.client.force_login(self.user)

    def props(self, path):
        """Return the sidebar props embedded in the page at ``path``."""
        html = self.client.get(path).content.decode()
        self.assertIn("data-sidebar-root", html)
        match = re.search(
            r'<script id="(sidebar-[0-9a-f]+)" type="application/json">(.*?)</script>',
            html,
            re.DOTALL,
        )
        return json.loads(match.group(2))

    def test_links_and_active_page(self):
        """The movie list is active on its own page, and settings stays inactive."""
        props = self.props(reverse("medialist", kwargs={"media_type": "movie"}))
        movie_href = reverse("medialist", kwargs={"media_type": "movie"})
        movie = next(item for item in props["primary"] if item["href"].startswith(movie_href))
        # The parent links to the explicit unfiltered view (#2294).
        self.assertEqual(movie["href"], f"{movie_href}?status=All")
        self.assertTrue(movie["active"])
        self.assertFalse(props["bottom"]["settings"]["active"])
        self.assertEqual(props["userId"], str(self.user.pk))
        self.assertIn("calendar", props["pinKeys"])

    def test_people_discovery_entry_is_active_and_available_in_sidebar(self):
        """Discover people has a sidebar entry that activates on its page."""
        props = self.props(reverse("discover_people"))
        people = next(item for item in props["secondary"] if item["label"] == "Discover people")
        self.assertEqual(people["href"], reverse("discover_people"))
        self.assertEqual(people["pinKey"], "people")
        self.assertIn("people", props["pinKeys"])
        self.assertTrue(people["active"])

    def test_every_icon_parses(self):
        """Each shipped SVG file reduces to shapes the React icon can draw."""
        for path in ICON_DIR.glob("*.svg"):
            with self.subTest(icon=path.name):
                spec = file_icon(path.stem)
                self.assertTrue(spec["children"])

    def test_lists_link_and_secondary_destinations(self):
        """The Lists entry points at the hub, is active there, and every peer resolves."""
        props = self.props(reverse("lists"))
        lists_item = next(item for item in props["secondary"] if item["type"] == "lists")
        self.assertEqual(lists_item["href"], reverse("lists"))
        self.assertTrue(lists_item["active"])

        for item in props["secondary"]:
            with self.subTest(label=item["label"]):
                self.assertEqual(self.client.get(item["href"]).status_code, 200)

    def test_sidebar_fallback_keeps_alpine_state(self):
        """A failed React mount still leaves an expandable server sidebar."""
        response = self.client.get(reverse("lists"))
        html = response.content.decode()
        self.assertIn("sidebarNavigation(", html)
        self.assertNotRegex(html, r"data-sidebar-root[^>]*x-ignore")
        self.assertIn(f'href="{reverse("lists")}"', html)
        self.assertIn(f'href="{reverse("discover_people")}"', html)
        self.assertIn(f'href="{reverse("account_logout")}"', html)

    def test_logout_get_requires_confirmation(self):
        response = self.client.get(reverse("account_logout"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.get(reverse("account")).wsgi_request.user.is_authenticated)
