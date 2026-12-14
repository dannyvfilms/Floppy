from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app import favorites
from app.models import Item, MediaTypes, Sources, Tag


class FavoriteToggleViewTest(TestCase):
    """The rating heart writes the reserved tag through one endpoint."""

    def setUp(self):
        self.credentials = {"username": "favorite", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )
        self.url = reverse("favorite_toggle")

    def test_requires_login(self):
        """Anonymous hearts do not write anything."""
        response = self.client.post(self.url, {"item_id": self.item.pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Tag.objects.count(), 0)

    def test_toggle_adds_then_removes(self):
        """The endpoint flips tag membership and reports the new state."""
        self.client.login(**self.credentials)

        response = self.client.post(self.url, {"item_id": self.item.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"favorited": True})
        self.assertTrue(favorites.is_favorite(self.user, self.item))

        response = self.client.post(self.url, {"item_id": self.item.pk})
        self.assertEqual(response.json(), {"favorited": False})
        self.assertFalse(favorites.is_favorite(self.user, self.item))
        self.assertIsNotNone(favorites.favorite_tag(self.user))

    def test_unknown_item_is_404(self):
        """Only real items can be favorited."""
        self.client.login(**self.credentials)
        response = self.client.post(self.url, {"item_id": 999999})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Tag.objects.count(), 0)

    def test_get_is_not_allowed(self):
        """The heart writes; it is not a read endpoint."""
        self.client.login(**self.credentials)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    def test_favorites_are_visible_and_editable_as_a_normal_tag(self):
        """After first use the tag is listed and can be removed by name elsewhere."""
        self.client.login(**self.credentials)
        self.client.post(self.url, {"item_id": self.item.pk})

        tags_page = self.client.get(reverse("tag_index"))
        self.assertContains(tags_page, "Favorites")

        response = self.client.post(
            reverse("tag_bulk_toggle"),
            {"tag_name": "Favorites", "action": "remove", "item_ids": str(self.item.pk)},
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(favorites.is_favorite(self.user, self.item))

    def test_tag_modal_toggle_updates_the_heart(self):
        """Removing the tag through the ordinary tag editor clears the favorite."""
        self.client.login(**self.credentials)
        self.client.post(self.url, {"item_id": self.item.pk})
        tag = favorites.favorite_tag(self.user)

        response = self.client.post(
            reverse("tag_item_toggle"),
            {"item_id": self.item.pk, "tag_id": tag.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(favorites.is_favorite(self.user, self.item))
