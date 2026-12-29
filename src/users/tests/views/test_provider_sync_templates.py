"""Provider tabs keep account setup, outgoing writes and results separate."""

from datetime import timedelta
from html.parser import HTMLParser
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from integrations.models import MALAccount
from users import provider_forms


class FormParser(HTMLParser):
    """Collect actual form targets, ignoring URLs in Alpine expressions."""

    def __init__(self, html):
        """Parse the supplied fragment."""
        super().__init__()
        self.actions = []
        self.div_depth = 0
        self.minimum_div_depth = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            self.actions.append(dict(attrs).get("action"))
        if tag == "div":
            self.div_depth += 1

    def handle_endtag(self, tag):
        if tag == "div":
            self.div_depth -= 1
            self.minimum_div_depth = min(self.minimum_div_depth, self.div_depth)


class ProviderSyncTemplateTests(SimpleTestCase):
    """Rendering a tab must expose only its provider's deliberate actions."""

    def setUp(self):
        self.request = RequestFactory().get("/settings/providers/mal?tab=sync")
        self.user = get_user_model()(username="member")
        self.request.user = self.user

    def test_tmdb_tabs_separate_authorization_from_rating_writes(self):
        account = SimpleNamespace(username="member")
        context = {"tmdb_rating_sync": {"account": account, "enabled": True}}
        for tab in ("connection", "activity"):
            with self.subTest(tab=tab):
                html = render_to_string(
                    "users/components/tmdb_rating_sync.html",
                    {**context, "provider_tab": tab},
                    request=self.request,
                )
                actions = FormParser(html).actions
                self.assertEqual(reverse("tmdb_connect") in actions, tab == "connection")
                self.assertNotIn(reverse("tmdb_settings"), actions)
        # The only Connection form is the score display switch, not a rating write.
        context["rating_sync"] = {"connected": True, "enabled": True}
        connection = provider_forms.rating_forms(self.request, "tmdb", "connection", context)
        self.assertEqual(
            [form["action"] for form in connection.values()],
            [reverse("tmdb_display_ratings")],
        )
        forms = provider_forms.rating_forms(self.request, "tmdb", "sync", context)
        self.assertEqual(
            [form["action"] for form in forms.values()],
            [
                reverse("tmdb_settings"),
                reverse("tmdb_sync_ratings"),
                reverse("tmdb_export_ratings"),
            ],
        )

    def test_wetrakr_tabs_separate_delivery_settings_from_authorization(self):
        context = {"wetrakr_sync": {
            "account": SimpleNamespace(is_connected=True, last_error_message=""),
            "enabled": {"plays": True}, "any_enabled": True, "label": "WeTrakr",
            "binding": SimpleNamespace(delivery_schedule="immediate"),
            "schedules": [("immediate", "Right away")],
            "preview": {"plays": 3, "statuses": 2, "undated": 1},
        }}
        self.assertEqual(provider_forms.destination_forms(self.request, "wetrakr", "connection", context), {})
        forms = provider_forms.destination_forms(self.request, "wetrakr", "sync", context)
        self.assertEqual(forms["wetrakr_sync"]["action"], reverse("wetrakr_settings"))
        self.assertIn("3 dated plays", forms["wetrakr_export"]["confirm"])
        # Linking and unlinking live on the shared Connection card.
        self.assertNotIn(reverse("wetrakr_connect"), [form["action"] for form in forms.values()])


@override_settings(MAL_API="instance-id", MAL_API_SECRET="instance-secret")
class MALAccountConnectionViewTests(TestCase):
    """The provider page separates private-read access from outgoing sync."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="mal-connection")
        self.client.force_login(self.user)
        self.url = reverse("provider_detail", args=["mal"])

    def test_new_account_authorization_is_described_as_private_import_access(self):
        response = self.client.get(self.url, {"tab": "connection"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "to import private lists.")
        self.assertContains(response, "Outgoing sync stays off until you enable it")
        self.assertContains(response, "Connect MyAnimeList account")

    def test_connected_read_only_account_is_shown_with_sync_off(self):
        MALAccount.objects.create(
            user=self.user,
            access_token="access-token",
            refresh_token="refresh-token",
            token_expires_at=timezone.now() + timedelta(hours=1),
            sync_enabled=False,
        )

        response = self.client.get(self.url, {"tab": "connection"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Private list imports are available.")
        self.assertContains(response, "Outgoing sync is off.")

    def test_sync_tab_lists_its_settings_as_forms(self):
        account = MALAccount.objects.create(
            user=self.user, access_token="access-token", refresh_token="refresh-token",
            token_expires_at=timezone.now() + timedelta(hours=1), sync_enabled=False,
        )

        page = self.client.get(self.url, {"tab": "sync"})
        tracker = page.context["tracker_sync"]
        self.assertTrue(tracker["connected"])
        self.assertFalse(tracker["canSync"])
        self.assertEqual(list(tracker["forms"]), ["mal_settings", "mal_filters", "mal_schedule", "mal_ratings"])
        self.assertNotContains(page, reverse("mal_disconnect"))
        self.assertNotContains(page, reverse("tmdb_connect"))
        self.assertNotContains(page, account.access_token)

        activity = self.client.get(self.url, {"tab": "activity"}).context["tracker_sync"]
        self.assertTrue(activity["reportOnly"])
        self.assertEqual(activity["forms"], {})

    def test_one_save_sets_both_sync_switches_and_returns_to_the_tab(self):
        account = MALAccount.objects.create(
            user=self.user, access_token="access-token", refresh_token="refresh-token",
            token_expires_at=timezone.now() + timedelta(hours=1), sync_enabled=False,
        )

        back = self.url + "?tab=sync"
        response = self.client.post(reverse("mal_toggle"), {"enabled": "true", "with_per_item": "1", "next": back})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        account.refresh_from_db()
        self.assertTrue(account.sync_enabled)
        self.assertFalse(account.per_item_sync_enabled)
        # Without the marker (older pages, scripts) the other switch is left alone.
        self.client.post(reverse("mal_toggle"), {"enabled": "true"})
        account.refresh_from_db()
        self.assertFalse(account.per_item_sync_enabled)
