"""Connecting a third-party sign-in to an existing account (issue #2242)."""

from unittest.mock import patch

from allauth.core import context
from allauth.socialaccount.internal import flows
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.contrib.messages.storage.cookie import CookieStorage
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase


class SocialConnectTests(TestCase):
    def setUp(self):
        # No provider app is configured under test; connect only needs its name.
        patcher = patch.object(SocialAccount, "get_provider")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.local = get_user_model().objects.create_user(
            username="local",
            password="12345",  # pragma: allowlist secret
        )

    def connect(self, user, uid="subject-1"):
        """Run allauth's connect step as it runs after the provider callback."""
        request = RequestFactory().get("/")
        request.user = user
        request.session = SessionStore()
        request._messages = CookieStorage(request)
        login = SocialLogin(account=SocialAccount(provider="oidc", uid=uid))
        with context.request_context(request):
            login.lookup()
            flows.connect.connect(request, login)
        return " ".join(str(message) for message in get_messages(request))

    def test_connects_an_unused_sign_in_once(self):
        self.connect(self.local)
        self.connect(self.local)

        self.assertEqual(SocialAccount.objects.get().user, self.local)

    def test_sign_in_owned_by_another_account_stays_there_and_says_how_to_move_it(
        self,
    ):
        other = get_user_model().objects.create_user(username="created-by-oidc")
        SocialAccount.objects.create(user=other, provider="oidc", uid="subject-1")

        message = self.connect(self.local)

        self.assertEqual(SocialAccount.objects.get().user, other)
        self.assertIn("delete that account under Settings > Account", message)
        self.assertNotIn(other.username, message)

    def test_moves_after_the_other_account_is_deleted(self):
        other = get_user_model().objects.create_user(username="created-by-oidc")
        other.set_unusable_password()
        other.save()
        SocialAccount.objects.create(user=other, provider="oidc", uid="subject-1")
        self.client.force_login(other)

        self.client.post(
            "/settings/account",
            {
                "action": "delete_account",
                "confirm_delete": "on",
                "confirm_username": other.username,
            },
        )
        self.connect(self.local)

        self.assertEqual(SocialAccount.objects.get().user, self.local)

    def test_only_sign_in_method_cannot_be_removed(self):
        other = get_user_model().objects.create_user(username="created-by-oidc")
        other.set_unusable_password()
        other.save()
        account = SocialAccount.objects.create(
            user=other, provider="oidc", uid="subject-1"
        )

        with self.assertRaises(ValidationError):
            flows.connect.validate_disconnect(RequestFactory().get("/"), account)
