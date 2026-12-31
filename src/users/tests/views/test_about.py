from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse

from users.settings_nav import settings_view_model


class AboutViewTests(TestCase):
    """The About page is a mount host; the shared app reads the About API."""

    def setUp(self):
        user = get_user_model().objects.create_user(username="test", password="12345")
        self.client.force_login(user)

    def test_about_page_mounts_the_shared_app(self):
        response = self.client.get(reverse("about"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-settings-app="about"')

    def test_about_is_second_in_the_settings_menu(self):
        request = RequestFactory().get(reverse("about"))
        request.user = get_user_model().objects.get(username="test")
        request.resolver_match = resolve(reverse("about"))

        general = settings_view_model(request)["navigation"][0]

        self.assertEqual(
            [item["id"] for item in general["items"]][:2],
            ["account", "about"],
        )

    def test_about_api_serves_every_group(self):
        data = self.client.get("/api/v1/user/about/").json()

        downloads = [spec.get("downloadName") for spec in data["specs"]]
        self.assertEqual(
            downloads,
            [
                None,
                "openapi.yaml",
                "context.jsonld",
                "openapi-live.yaml",
                "asyncapi.json",
            ],
        )
        self.assertIn("metadata_source=app-about-description", data["sponsorUrl"])
        self.assertTrue(data["guideUrl"])
        self.assertEqual(len(data["licenses"]), 2)
        for name in ("overview", "install", "version", "cache"):
            with self.subTest(group=name):
                self.assertTrue(data["presentation"][name]["labels"])
        icons = data["presentation"]["resources"]["icons"]
        self.assertTrue(all(item["icon"] in icons for item in data["resources"]))
