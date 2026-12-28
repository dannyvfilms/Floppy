"""The signed-in sidebar is mounted as the shared React component."""

import json
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import get_script_prefix, reverse, set_script_prefix

from app.sidebar_model import ICON_DIR, file_icon


class SidebarModelTest(TestCase):
    """The page carries the sidebar's props, and every icon it uses parses."""

    def setUp(self):
        """Sign in a user."""
        self.user = get_user_model().objects.create_user("sidebar-user", password="x")
        self.client.force_login(self.user)

    def props(self, path, **request_options):
        """Return the sidebar props embedded in the page at ``path``."""
        html = self.client.get(path, **request_options).content.decode()
        self.assertIn("data-sidebar-root", html)
        match = re.search(
            r'<script id="(sidebar-[0-9a-f]+)" type="application/json">(.*?)</script>',
            html,
            re.DOTALL,
        )
        return json.loads(match.group(2))

    def test_settings_destination_and_nested_pages(self):
        """Settings always opens Account and stays selected on its child pages."""
        for name in ("account", "appearance", "data_management", "rss_settings", "oauth_applications"):
            with self.subTest(name=name):
                bottom = self.props(reverse(name))["bottom"]
                self.assertEqual(bottom["settings"]["href"], reverse("account"))
                self.assertTrue(bottom["settings"]["active"])
                self.assertEqual(bottom["appearance"]["active"], name == "appearance")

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

    def test_every_icon_parses(self):
        """Each shipped SVG file reduces to shapes the React icon can draw."""
        for path in ICON_DIR.glob("*.svg"):
            with self.subTest(icon=path.name):
                spec = file_icon(path.stem)
                self.assertTrue(spec["children"])

    def test_home_is_active_when_deployed_under_a_prefix(self):
        self.addCleanup(set_script_prefix, get_script_prefix())
        for prefix in ("", "/floppy"):
            with self.subTest(prefix=prefix):
                set_script_prefix(f"{prefix}/")
                props = self.props("/", SCRIPT_NAME=prefix)
                home = props["primary"][0]
                self.assertEqual(home["href"], f"{prefix}/")
                self.assertTrue(home["active"])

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
        self.assertIn(f'href="{reverse("account_logout")}"', html)

    def test_logout_get_requires_confirmation(self):
        response = self.client.get(reverse("account_logout"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.get(reverse("account")).wsgi_request.user.is_authenticated)
