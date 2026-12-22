# FORK: tests for the user-settings API endpoints.
from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from app.models import MediaTypes

from .base import FloppyApiTestCase


class PreferencesTests(FloppyApiTestCase):
    """GET/PATCH user/preferences."""

    def test_default_edit_entry_date_is_readable_and_writable(self):
        """The preference round-trips through the shared settings API."""
        response = self.call_api(
            "get",
            "api_user_preferences",
            headers=self.auth_headers,
        )
        self.assertEqual(
            response.json()["preferences"].get("default_edit_entry_date"),
            "current_date",
        )
        self.assertEqual(
            response.json()["choices"].get("default_edit_entry_date"),
            ["current_date", "no_date"],
        )

        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"default_edit_entry_date": "no_date"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.default_edit_entry_date, "no_date")
        self.assertEqual(
            response.json()["preferences"]["default_edit_entry_date"],
            "no_date",
        )

    def test_default_edit_entry_date_rejects_unknown_choice(self):
        """The settings API rejects values outside the model choice contract."""
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"default_edit_entry_date": "not-a-choice"},
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.default_edit_entry_date, "current_date")

    def test_playback_webhook_fields_are_writable(self):
        """A client configures its own delivery instead of the reader copying it."""
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={
                "playback_webhook_url": "https://relay.example.com/playback/abc123",
                "playback_webhook_secret": "s3cret",
            },
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        self.assertEqual(
            self.user1.playback_webhook_url,
            "https://relay.example.com/playback/abc123",
        )
        # Stored encrypted, so the column is not the plaintext.
        self.assertNotEqual(self.user1.playback_webhook_secret, "s3cret")
        self.assertEqual(self.user1.get_playback_webhook_secret(), "s3cret")
        self.assertNotIn("playback_webhook_url", response.json()["preferences"])
        self.assertNotIn("abc123", response.content.decode())
        self.assertTrue(response.json()["preferences"]["playback_webhook_configured"])

    def test_playback_webhook_secret_is_never_read_back(self):
        """Writable, never returned — GET must not hand it to any token holder.

        The web form renders it with `render_value=False` precisely so the page
        never shows it; echoing it here would be a wider exposure than the one
        it was kept off.
        """
        self.user1.set_playback_webhook_secret("s3cret")
        self.user1.playback_webhook_url = "https://relay.example.com/playback/abc"
        self.user1.save(
            update_fields=["playback_webhook_secret", "playback_webhook_url"],
        )
        response = self.call_api(
            "get",
            "api_user_preferences",
            headers=self.auth_headers,
        )
        preferences = response.json()["preferences"]
        self.assertNotIn("playback_webhook_secret", preferences)
        self.assertNotIn("s3cret", response.content.decode())
        self.assertNotIn("playback_webhook_url", preferences)
        self.assertTrue(preferences["playback_webhook_configured"])

    def test_playback_webhook_url_credentials_are_hidden_from_read_scope(self):
        """Basic-auth, path and query credentials must not leak to read clients."""
        from integrations.models import IntegrationToken

        _token, raw = IntegrationToken.generate(
            user=self.user1,
            name="settings reader",
            scopes=["user:read"],
        )
        webhook_url = (
            "https://user:url-password@relay.example.com/path-secret?key=query-secret"
        )
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"playback_webhook_url": webhook_url},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.playback_webhook_url, webhook_url)
        for method, headers, payload in (
            ("get", {"HTTP_X_API_KEY": raw}, None),
            ("patch", self.auth_headers, {"hide_completed_recommendations": True}),
        ):
            response = self.call_api(
                method,
                "api_user_preferences",
                headers=headers,
                payload=payload,
            )
            self.assertEqual(response.status_code, HTTP.OK)
            self.assertTrue(
                response.json()["preferences"]["playback_webhook_configured"]
            )
            self.assertNotIn("playback_webhook_url", response.json()["preferences"])
            for secret in ("url-password", "path-secret", "query-secret"):
                self.assertNotIn(secret, response.content.decode())

    def test_playback_webhook_can_be_cleared_with_null(self):
        """Null clears it, which is how a client turns delivery off."""
        self.user1.playback_webhook_url = "https://relay.example.com/playback/abc"
        self.user1.save(update_fields=["playback_webhook_url"])
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"playback_webhook_url": None},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.playback_webhook_url, "")
        self.assertFalse(response.json()["preferences"]["playback_webhook_configured"])

    def test_playback_webhook_url_rejects_a_non_url(self):
        """The API must reject what the settings form rejects.

        Otherwise a client stores "garbage" and every playback event from then
        on queues a task that fails in the worker, where nobody sees it.
        """
        for candidate in ("garbage", "ftp://example.com/playback"):
            with self.subTest(candidate=candidate):
                response = self.call_api(
                    "patch",
                    "api_user_preferences",
                    payload={"playback_webhook_url": candidate},
                    headers=self.auth_headers,
                )
                self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.playback_webhook_url, "")

    def test_playback_webhook_secret_rejects_an_overlong_value(self):
        """The column is unbounded because it holds ciphertext; input is not."""
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"playback_webhook_secret": "x" * 500},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    def test_playback_webhook_url_rejects_a_non_string(self):
        """A wrong type is a 400, not a stringified surprise in the database."""
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"playback_webhook_url": 42},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    def test_get_preferences_with_choices(self):
        """Current values and valid choices are returned."""
        response = self.call_api(
            "get",
            "api_user_preferences",
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        payload = response.json()
        self.assertIn("rating_scale", payload["preferences"])
        self.assertIn("rating_scale", payload["choices"])

    def test_patch_choice_field(self):
        """A valid choice value is persisted."""
        choices = self.call_api(
            "get",
            "api_user_preferences",
            headers=self.auth_headers,
        ).json()["choices"]["rating_scale"]
        target = next(value for value in choices if value != self.user1.rating_scale)
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"rating_scale": target},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.rating_scale, target)
        self.assertIn("rating_scale", response.json()["updated_fields"])

    def test_patch_invalid_choice_rejected(self):
        """Values outside the model choices return 400."""
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"rating_scale": "0-1000"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    def test_patch_boolean_field(self):
        """Boolean preferences are persisted with type checking."""
        response = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"hide_zero_rating": True},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        from users.card_metadata import hides_zero_rating

        self.assertTrue(hides_zero_rating(self.user1, MediaTypes.MOVIE.value))
        self.assertTrue(hides_zero_rating(self.user1, MediaTypes.TV.value))

        rejected = self.call_api(
            "patch",
            "api_user_preferences",
            payload={"hide_zero_rating": "yes"},
            headers=self.auth_headers,
        )
        self.assertEqual(rejected.status_code, HTTP.BAD_REQUEST)


class SidebarTests(FloppyApiTestCase):
    """GET/PUT user/sidebar."""

    def test_navigation_model_matches_the_web_sidebar(self):
        """The native shell reads the same links, order and labels as web."""
        self.client.force_login(self.user1)
        response = self.client.get("/api/v1/user/navigation/")
        self.assertEqual(response.status_code, HTTP.OK)
        body = response.json()
        self.assertNotIn("csrfToken", body)
        self.assertEqual(body["primary"][0]["label"], "Home")
        self.assertEqual(body["primary"][0]["href"], "/")
        self.assertEqual(
            [item["label"] for item in body["secondary"]],
            [
                "Calendar",
                "Collection",
                "Custom",
                "History",
                "Lists",
                "Progress",
                "Statistics",
                "Tags",
            ],
        )
        self.assertTrue(body["logo"]["src"].endswith("floppy-logo.png"))
        self.assertIn("icon", body["primary"][0])
        self.assertIn("lastSearchType", body)

    def test_signed_in_browser_session_can_read_the_api(self):
        """The native client signs in through allauth and then calls the API."""
        self.client.force_login(self.user1)
        response = self.client.get("/api/v1/user/sidebar/")
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertIn(MediaTypes.MOVIE.value, response.json()["media_types"])

    def test_toggle_media_type(self):
        """A media type can be disabled and re-enabled."""
        response = self.call_api(
            "put",
            "api_user_sidebar",
            payload={"media_types": {MediaTypes.MOVIE.value: False}},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        self.assertFalse(self.user1.movie_enabled)

        listed = self.call_api("get", "api_user_sidebar", headers=self.auth_headers)
        self.assertFalse(listed.json()["media_types"][MediaTypes.MOVIE.value])

    def test_order_and_discover_round_trip(self):
        """The sidebar order and the Discover switch are read and saved."""
        listed = self.call_api("get", "api_user_sidebar", headers=self.auth_headers).json()
        self.assertEqual(set(listed["order"]), set(listed["media_types"]))
        self.assertEqual(listed["labels"][MediaTypes.MOVIE.value], "Movies")
        reordered = [MediaTypes.MOVIE.value] + [
            m for m in listed["order"] if m != MediaTypes.MOVIE.value
        ]
        response = self.call_api(
            "put",
            "api_user_sidebar",
            payload={"media_types": {}, "order": reordered, "show_discover": False},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        saved = self.call_api("get", "api_user_sidebar", headers=self.auth_headers).json()
        self.assertEqual(saved["order"], reordered)
        self.assertFalse(saved["show_discover"])
        bad = self.call_api(
            "put",
            "api_user_sidebar",
            payload={"media_types": {}, "order": ["vinyl"]},
            headers=self.auth_headers,
        )
        self.assertEqual(bad.status_code, HTTP.BAD_REQUEST)

    def test_unknown_media_type_rejected(self):
        """Unknown media types return 400."""
        response = self.call_api(
            "put",
            "api_user_sidebar",
            payload={"media_types": {"vinyl": True}},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)


class NotificationsTests(FloppyApiTestCase):
    """Notification settings, exclusions, and test send."""

    def test_notification_urls_are_write_only_on_get_and_patch(self):
        """Reading or changing a setting must not disclose Apprise credentials."""
        from integrations.models import IntegrationToken

        self.user1.notification_urls = (
            "json://user:notification-secret@example.com/webhook"
        )
        self.user1.save(update_fields=["notification_urls"])
        _token, raw = IntegrationToken.generate(
            user=self.user1,
            name="settings reader",
            scopes=["user:read"],
        )
        response = self.call_api(
            "get",
            "api_user_notifications",
            headers={"HTTP_X_API_KEY": raw},
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertTrue(response.json()["notification_urls_configured"])
        self.assertNotIn("notification_urls", response.json())
        self.assertNotIn("notification-secret", response.content.decode())

        response = self.call_api(
            "patch",
            "api_user_notifications",
            payload={"daily_digest_enabled": True},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertNotIn("notification_urls", response.json())
        self.assertNotIn("notification-secret", response.content.decode())
        self.user1.refresh_from_db()
        self.assertIn("notification-secret", self.user1.notification_urls)

        # A legacy invalid URL must not be quoted by form validation errors
        # when a client changes an unrelated setting.
        self.user1.notification_urls = self.user1.notification_urls.replace(
            "json:", "unsupported:"
        )
        self.user1.save(update_fields=["notification_urls"])
        response = self.call_api(
            "patch",
            "api_user_notifications",
            payload={"daily_digest_enabled": False},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.assertNotIn("notification-secret", response.content.decode())
        self.assertEqual(
            response.json()["errors"]["notification_urls"],
            ["Invalid notification URL."],
        )

    def test_patch_notification_settings(self):
        """Settings persist through the web form's validation."""
        response = self.call_api(
            "patch",
            "api_user_notifications",
            payload={"daily_digest_enabled": True},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.user1.refresh_from_db()
        self.assertTrue(self.user1.daily_digest_enabled)

    def test_exclusions_lifecycle(self):
        """Items can be excluded and re-included."""
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        excluded = self.call_api(
            "post",
            "api_user_notification_exclusions",
            payload={"item_id": item.id},
            headers=self.auth_headers,
        )
        self.assertEqual(excluded.status_code, HTTP.OK)

        listed = self.call_api(
            "get",
            "api_user_notification_exclusions",
            headers=self.auth_headers,
        )
        self.assertEqual(len(listed.json()["results"]), 1)
        self.assertEqual(listed.json()["results"][0]["media_type_label"], "Movie")
        self.assertIn("image", listed.json()["results"][0])

        removed = self.call_api(
            "delete",
            "api_user_notification_exclusions",
            payload={"item_id": item.id},
            headers=self.auth_headers,
        )
        self.assertEqual(removed.status_code, HTTP.OK)
        self.assertEqual(
            self.user1.notification_excluded_items.count(),
            0,
        )

    def test_notification_test_requires_urls(self):
        """Without configured URLs the test endpoint returns 400."""
        response = self.call_api(
            "post",
            "api_user_notification_test",
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    @patch("apprise.Apprise")
    def test_notification_test_sends(self, mock_apprise):
        """With URLs configured the apprise notify path runs."""
        self.user1.notification_urls = "json://localhost/webhook"
        self.user1.save(update_fields=["notification_urls"])
        mock_apprise.return_value.notify.return_value = True
        response = self.call_api(
            "post",
            "api_user_notification_test",
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertTrue(response.json()["sent"])


class NotificationTestFailureTests(FloppyApiTestCase):
    """A failing notification URL never reaches the response or the log."""

    URL = "https://hooks.example.com/services/T000/B000/tokenSECRET123"

    @patch("apprise.Apprise")
    def test_test_notification_failure_hides_apprise_text(self, mock_apprise):
        self.user1.notification_urls = self.URL
        self.user1.save(update_fields=["notification_urls"])
        mock_apprise.return_value.notify.side_effect = RuntimeError(
            f"Could not reach {self.URL}",
        )
        with self.assertLogs("api.errors", level="WARNING") as logs:
            response = self.call_api(
                "post",
                "api_user_notification_test",
                payload={},
                headers=self.auth_headers,
            )
        self.assertEqual(response.status_code, HTTP.BAD_GATEWAY)
        self.assertEqual(
            response.json(), {"detail": "Failed to send test notification."}
        )
        for text in (response.content.decode(), *logs.output):
            self.assertNotIn("tokenSECRET123", text)
            self.assertNotIn("hooks.example.com", text)
        self.assertFalse(logs.records[0].exc_text)


class TokenRegenerateTests(FloppyApiTestCase):
    """POST user/token/regenerate."""

    def test_regenerate_rotates_token(self):
        """The new token is returned and the old credential stops working."""
        old_token = self.user1.token
        self.client.force_login(self.user1)
        response = self.call_api(
            "post",
            "api_user_token_regenerate",
            payload={},
            headers={},
        )
        self.assertEqual(response.status_code, HTTP.OK)
        new_token = response.json()["token"]
        self.assertNotEqual(new_token, old_token)

        stale = self.call_api(
            "get",
            "api_user_preferences",
            headers={"HTTP_X_API_KEY": old_token},
        )
        self.assertEqual(stale.status_code, HTTP.FORBIDDEN)

        fresh = self.call_api(
            "get",
            "api_user_preferences",
            headers={"HTTP_X_API_KEY": new_token},
        )
        self.assertEqual(fresh.status_code, HTTP.OK)
