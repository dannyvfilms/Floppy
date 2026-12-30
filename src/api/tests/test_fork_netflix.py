"""The API behind the apps' Netflix review."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from integrations.models import NetflixPendingRow


class NetflixReviewApiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="test", password="12345",
        )
        self.row = NetflixPendingRow.objects.create(
            user=self.user,
            title="The Office: Season 3: The Convict",
            watched_at=date(2023, 4, 11),
            media_type="tv",
            series_key="The Office",
            reason="ambiguous",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_groups_and_rows(self):
        overview = self.client.get(reverse("api_netflix_pending")).json()
        detail = self.client.get(
            reverse("api_netflix_pending"), {"group": overview["groups"][0]["id"]},
        ).json()

        self.assertEqual(overview["total"], 1)
        self.assertEqual(detail["rows"][0]["id"], self.row.id)

    def test_dismiss(self):
        response = self.client.post(
            reverse("api_netflix_dismiss"), {"row_ids": [self.row.id]}, format="json",
        )

        self.assertEqual(response.json(), {"dismissed": [self.row.id]})

        undone = self.client.post(
            reverse("api_netflix_restore"), {"row_ids": [self.row.id]}, format="json",
        )

        self.assertEqual(undone.json(), {"restored": [self.row.id]})

    def test_preview_rejects_unknown_group_and_apply_ignores_junk(self):
        preview = self.client.post(
            reverse("api_netflix_preview"), {"group": "x"}, format="json",
        )
        apply = self.client.post(
            reverse("api_netflix_apply"), {"items": "nope"}, format="json",
        )

        self.assertEqual(preview.status_code, 400)
        self.assertEqual(apply.json(), {"recorded": [], "errors": []})

    def test_signed_out_callers_are_refused(self):
        response = APIClient().get(reverse("api_netflix_pending"))

        self.assertIn(response.status_code, (401, 403))
