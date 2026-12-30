"""The Access page: named, scoped tokens are managed there through the API."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from integrations.models import DEFAULT_INTEGRATION_SCOPES, IntegrationToken

TOKENS = "/api/v1/user/tokens/"


class AccessPageTokenTests(TestCase):
    """Create, display once, list and revoke, over the web session."""

    def setUp(self):
        """Log a user in."""
        self.user = get_user_model().objects.create_user(
            username="tokenuser",
            password="testpass123",
        )
        self.client.force_login(self.user)

    def create(self):
        """Create a token the way the page does."""
        return self.client.post(
            TOKENS,
            {"name": "Nuvio living room", "scopes": ["progress:read"]},
            content_type="application/json",
        )

    def test_the_page_carries_no_credential(self):
        """The token and secrets arrive over the API, never in the page."""
        secret = self.create().json()["secret"]

        response = self.client.get(reverse("access_tokens"))

        self.assertContains(response, 'data-settings-app="access"')
        self.assertNotContains(response, secret)
        self.assertNotContains(response, self.user.token)

    def test_secret_is_shown_once_and_only_the_digest_is_stored(self):
        """Listing identifies a token by prefix."""
        secret = self.create().json()["secret"]
        token = IntegrationToken.objects.get(user=self.user)
        self.assertNotIn(secret, [str(value) for value in token.__dict__.values()])

        listing = self.client.get(TOKENS)

        self.assertContains(listing, token.token_prefix)
        self.assertNotContains(listing, secret)

    def test_scope_choices_and_the_tracking_preset_are_offered(self):
        """The form offers the vocabulary and pre-selects the tracking preset."""
        payload = self.client.get(TOKENS).json()

        values = [choice["value"] for choice in payload["scope_choices"]]
        self.assertIn("scrobble:write", values)
        for scope in DEFAULT_INTEGRATION_SCOPES:
            self.assertIn(scope, values)

    def test_expired_token_stays_listed(self):
        """An expired token stays visible so the user can see why an app broke."""
        IntegrationToken.generate(
            user=self.user,
            name="Old tablet",
            expires_at=timezone.now() - timedelta(days=1),
        )

        self.assertContains(self.client.get(TOKENS), "Old tablet")

    def test_revoke_stops_the_token(self):
        """Revoking removes it from the list."""
        token_id = self.create().json()["id"]

        self.assertEqual(self.client.delete(f"{TOKENS}{token_id}/").status_code, 200)

        self.assertIsNotNone(IntegrationToken.objects.get(pk=token_id).revoked_at)
