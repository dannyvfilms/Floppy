from html.parser import HTMLParser
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import Resolver404, resolve, reverse

from app.public_surface import PUBLIC_LIST_PATHS, public_list_prefixes
from lists.models import CustomList


class _AssetCollector(HTMLParser):
    """Collect same-origin asset paths a page asks the browser to load."""

    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "img", "source"} and attrs.get("src"):
            self.paths.add(attrs["src"])
        if tag == "link" and attrs.get("href"):
            self.paths.add(attrs["href"])


class PublicSurfaceTests(TestCase):
    """Keep the gateway allow-list in step with what a shared list loads."""

    def setUp(self):
        user = get_user_model().objects.create_user(username="owner", password="x")
        self.custom_list = CustomList.objects.create(
            name="Shared",
            owner=user,
            visibility="public",
        )

    def test_shared_list_assets_are_all_listed(self):
        """An anonymous list page loads nothing outside the documented paths."""
        response = self.client.get(
            reverse("list_detail", args=[self.custom_list.id]),
        )
        self.assertEqual(response.status_code, 200)

        collector = _AssetCollector()
        collector.feed(response.content.decode())
        local = {
            path.split("?", 1)[0]
            for path in collector.paths
            if path.startswith("/") and not path.startswith("//")
        }
        self.assertTrue(local, "expected the page to load local assets")

        prefixes = public_list_prefixes()
        missing = sorted(path for path in local if not path.startswith(prefixes))
        self.assertEqual(
            missing,
            [],
            "A shared list page now loads paths missing from "
            "app.public_surface.PUBLIC_LIST_PATHS; gateways would block them.",
        )

    def test_listed_paths_exist(self):
        """Every listed prefix is a real route, so the list cannot go stale."""
        for path, _purpose in PUBLIC_LIST_PATHS:
            if path == "/static/":
                # Served by nginx, or by the staticfiles view only in DEBUG.
                continue
            with self.subTest(path=path):
                for probe in (path, f"{path}x"):
                    try:
                        resolve(probe)
                    except Resolver404:
                        continue
                    break
                else:
                    self.fail(f"{path} does not resolve to a route")

    def test_command_prints_every_path(self):
        """The command lists each path for operators."""
        out = StringIO()
        call_command("floppy_public_paths", stdout=out)
        for path, _purpose in PUBLIC_LIST_PATHS:
            self.assertIn(path, out.getvalue())
