"""Regression checks for provider navigation and preserved access credentials."""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from integrations.models import CatalogGrant


class ProviderNavigationTests(TestCase):
    """Relocation must preserve working destinations and scoped setup state."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="member")
        self.other_user = get_user_model().objects.create_user(username="other")
        self.client.force_login(self.user)

    def test_invalid_capability_does_not_poison_directory_links(self):
        response = self.client.get(reverse("providers"), {"capability": "invalid"})

        self.assertContains(response, reverse("provider_detail", args=["steam"]))
        self.assertNotContains(response, "?tab=invalid")

    def test_legacy_provider_link_never_selects_an_unsupported_tab(self):
        response = self.client.get(
            reverse("integrations"),
            {"open": "steam"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["provider_slug"], "steam")
        self.assertIn(
            response.context["provider_tab"],
            response.context["provider"]["tabs"],
        )

    def test_stremio_keeps_own_install_grants(self):
        _own_grant, own_token = CatalogGrant.generate(self.user, "Living room")
        other_grant, other_token = CatalogGrant.generate(
            self.other_user, "Other install"
        )
        response = self.client.get(
            reverse("provider_detail", args=["stremio"]),
            {"tab": "connection"},
        )

        # The add-on URL carries the newest install's own token; the installs themselves load from the API.
        self.assertContains(response, own_token)
        self.assertNotIn(own_token, json.dumps(response.context["provider_detail"]))
        self.assertNotContains(response, other_grant.name)
        self.assertNotContains(response, other_token)

    def test_creating_stremio_install_returns_to_its_management_controls(self):
        response = self.client.post(
            reverse("create_catalog_grant"),
            {"name": "Living room"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["provider_slug"], "stremio")
        self.assertEqual(response.context["provider_tab"], "connection")
        grant = CatalogGrant.objects.get(user=self.user)
        installs = self.client.get("/api/v1/user/catalog-grants/").json()["results"]
        self.assertEqual([row["id"] for row in installs], [grant.pk])

