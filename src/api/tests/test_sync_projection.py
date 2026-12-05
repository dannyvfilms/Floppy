"""Check that the compact response preserves synchronisation semantics."""

from http import HTTPStatus as HTTP  # noqa: N814
from unittest import mock

from app.models import CollectionEntry, Item, MediaTypes

from .base import FloppyApiTestCase


class SyncProjectionTests(FloppyApiTestCase):
    """Keep full responses compatible and compact responses equivalent."""

    def get_page(self, path, **params):
        response = self.client.get(path, {"limit": 200, **params}, **self.auth_headers)
        self.assertEqual(response.status_code, HTTP.OK)
        return response.json()

    def assert_projection(self, full, compact):
        self.assertEqual(full["pagination"]["total"], compact["pagination"]["total"])
        self.assertEqual(len(full["results"]), len(compact["results"]))
        self.assertTrue(compact["results"])
        for expected, actual in zip(full["results"], compact["results"], strict=True):
            self.assertNotIn("watch_providers", actual["item"])
            self.assertIn("watch_providers", expected["item"])
            for key, value in actual.items():
                if key == "item":
                    self.assertEqual(
                        value, {field: expected[key][field] for field in value}
                    )
                elif key == "next_episode" and value is not None:
                    self.assertEqual(
                        set(value),
                        {"season_number", "episode_number", "air_date", "is_rewatch"},
                    )
                    self.assertEqual(
                        value, {field: expected[key][field] for field in value}
                    )
                else:
                    self.assertEqual(value, expected[key], key)

    def test_movie_projection(self):
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        Item.objects.filter(pk=item.pk).update(watch_providers={"test": "x" * 4096})
        path = "/api/v1/media/movie/"
        full = self.get_page(path)
        with (
            mock.patch("api.views.build_lists_by_item_id") as lists,
            mock.patch(
                "api.views.build_tags_by_item_id",
            ) as tags,
        ):
            compact = self.get_page(path, representation="sync")
        lists.assert_not_called()
        tags.assert_not_called()
        self.assert_projection(full, compact)

    def test_tv_projection(self):
        path = "/api/v1/media/tv/"
        self.assert_projection(
            self.get_page(path), self.get_page(path, representation="sync")
        )

    def test_collection_projection(self):
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        CollectionEntry.objects.create(user=self.user1, item=item)
        path = "/api/v1/collection/"
        full = self.get_page(path)
        with (
            mock.patch("api.fork_views._decorate_collection_entries") as decorate,
            mock.patch(
                "api.fork_views._collection_browser_item",
            ) as card,
        ):
            compact = self.get_page(path, representation="sync")
        decorate.assert_not_called()
        card.assert_not_called()
        self.assert_projection(full, compact)
