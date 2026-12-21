from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from app import favorites
from app.models import MediaTypes, Tag

from .base import FloppyApiTestCase


class ItemFavoriteApiTests(FloppyApiTestCase):
    """The app writes the same reserved tag the web heart writes."""

    def setUp(self):
        super().setUp()
        self.item = self.items_by_type[MediaTypes.MOVIE.value][0]

    def test_read_and_write_favorite_state(self):
        """GET reports the state; POST sets it idempotently."""
        read = self.call_api(
            "get", "api_item_favorite", args=(self.item.pk,), headers=self.auth_headers,
        )
        self.assertEqual(read.status_code, HTTP.OK)
        self.assertEqual(read.json(), {"favorited": False})

        added = self.call_api(
            "post", "api_item_favorite", args=(self.item.pk,),
            payload={"favorited": True}, headers=self.auth_headers,
        )
        self.assertEqual(added.status_code, HTTP.OK)
        self.assertEqual(added.json(), {"favorited": True})
        self.assertTrue(favorites.is_favorite(self.user1, self.item))
        self.assertEqual(favorites.favorite_tag(self.user1).kind, Tag.Kind.FAVORITES)

        again = self.call_api(
            "post", "api_item_favorite", args=(self.item.pk,),
            payload={"favorited": True}, headers=self.auth_headers,
        )
        self.assertEqual(again.json(), {"favorited": True})
        self.assertEqual(
            Tag.objects.filter(user=self.user1, kind=Tag.Kind.FAVORITES).count(),
            1,
        )

        removed = self.call_api(
            "post", "api_item_favorite", args=(self.item.pk,),
            payload={"favorited": False}, headers=self.auth_headers,
        )
        self.assertEqual(removed.json(), {"favorited": False})
        self.assertFalse(favorites.is_favorite(self.user1, self.item))

    def test_body_must_be_a_boolean(self):
        """A non-boolean value is rejected rather than guessed."""
        response = self.call_api(
            "post", "api_item_favorite", args=(self.item.pk,),
            payload={"favorited": "yes"}, headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.assertEqual(Tag.objects.filter(user=self.user1).count(), 0)

    def test_unknown_item_is_not_found(self):
        """Only stored items can carry the tag."""
        response = self.call_api(
            "post", "api_item_favorite", args=(999999,),
            payload={"favorited": True}, headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)

    def test_users_are_isolated(self):
        """Another user's favorite never leaks into this user's state."""
        favorites.set_favorite(self.user2, self.item, True)

        read = self.call_api(
            "get", "api_item_favorite", args=(self.item.pk,), headers=self.auth_headers,
        )
        self.assertEqual(read.json(), {"favorited": False})

    @patch(
        "api.fork_views_detail.services.get_media_metadata",
        return_value={"title": "Movie One", "details": {}, "related": {}},
    )
    def test_detail_payload_carries_the_heart_state(self, _metadata):
        """The detail payload gives the app the item id and current heart state."""
        path = f"/api/v1/media/movie/{self.item.source}/{self.item.media_id}/detail/"
        body = self.client.get(path, **self.auth_headers).json()
        self.assertTrue(body["favorite"]["enabled"])
        self.assertEqual(body["favorite"]["item_id"], self.item.pk)
        self.assertFalse(body["favorite"]["value"])

        favorites.set_favorite(self.user1, self.item, True)
        body = self.client.get(path, **self.auth_headers).json()
        self.assertTrue(body["favorite"]["value"])

        public = self.client.get(path, {"public_view": "1"}, **self.auth_headers).json()
        self.assertFalse(public["favorite"]["enabled"])
        self.assertFalse(public["favorite"]["value"])
