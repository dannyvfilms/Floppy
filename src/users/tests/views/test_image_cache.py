from unittest.mock import patch

from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from app import image_cache
from app.models import ApplicationSettings


class ImageCacheSettingsTests(TestCase):
    """Verify the Advanced page ownership and persistence rules."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="image-cache-user",
            password="test-pass-123",
        )
        self.admin = get_user_model().objects.create_superuser(
            username="image-cache-admin",
            password="test-pass-123",
            email="admin@example.com",
        )
        image_cache.set_enabled(False)

    def tearDown(self):
        cache.delete(image_cache.SETTING_CACHE_KEY)

    def test_normal_user_can_view_but_cannot_mutate_or_clear(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("advanced"))
        self.assertFalse(response.context["image_caching_enabled"])
        self.assertContains(response, "Only a superuser can change")

        self.assertEqual(
            self.client.post(
                reverse("update_image_cache"),
                {"image_caching_enabled": "1"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.post(reverse("clear_image_cache")).status_code, 403)
        self.assertFalse(ApplicationSettings.objects.get(pk=1).image_caching_enabled)

    def test_superuser_toggle_persists_and_clear_is_superuser_only(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("update_image_cache"),
            {"image_caching_enabled": "1"},
        )
        self.assertRedirects(response, reverse("advanced"))
        self.assertTrue(ApplicationSettings.objects.get(pk=1).image_caching_enabled)
        response = self.client.get(reverse("advanced"))
        self.assertContains(response, "Clear Image Cache")
        soup = BeautifulSoup(response.content, "html.parser")
        clear_form = soup.find("form", action=reverse("clear_image_cache"))
        self.assertIsNotNone(clear_form)
        self.assertEqual(clear_form["method"], "post")
        self.assertEqual(
            clear_form["onsubmit"],
            "return window.confirm(gettext('Clear all cached external images? "
            "They will be downloaded again if caching remains enabled.'));",
        )

    @override_settings(LOCAL_ARCHIVE=True)
    def test_archive_override_is_explained_and_reconcile_is_superuser_only(self):
        cache.delete(image_cache.SETTING_CACHE_KEY)
        self.client.force_login(self.admin)

        response = self.client.get(reverse("advanced"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["image_caching_enabled"])
        self.assertFalse(response.context["image_caching_configured"])
        self.assertContains(response, "Local library archive")
        self.assertContains(response, "LOCAL_ARCHIVE is on")
        self.assertContains(response, reverse("reconcile_local_archive"))
        props = response.context["advanced_props"]
        self.assertTrue(props["archiveEnabled"])
        self.assertTrue(props["imageEnabled"])
        self.assertFalse(props["imageConfigured"])

        self.client.force_login(self.user)
        self.assertEqual(
            self.client.post(reverse("reconcile_local_archive")).status_code,
            403,
        )

    @override_settings(LOCAL_ARCHIVE=True)
    def test_superuser_queues_archive_reconcile_with_json(self):
        self.client.force_login(self.admin)
        with patch("app.local_archive.request_reconcile", return_value=True) as queue:
            response = self.client.post(
                reverse("reconcile_local_archive"),
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(response.status_code, 200)
        queue.assert_called_once_with(retry=True)
        self.assertTrue(response.json()["archive"]["enabled"])

    def test_reconcile_rejects_when_archive_is_disabled(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("reconcile_local_archive"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("LOCAL_ARCHIVE", response.json()["message"])

    def test_superuser_json_write_returns_the_new_state(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("update_image_cache"),
            {"image_caching_enabled": "1"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["imageEnabled"])
        self.assertIn("enabled", response.json()["message"])
        self.assertTrue(ApplicationSettings.objects.get(pk=1).image_caching_enabled)

