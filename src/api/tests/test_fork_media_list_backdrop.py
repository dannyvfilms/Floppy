"""Opt-in 16:9 backdrop on list responses (#1902).

The default list payload stays identical; `?include=backdrop` adds
`item.backdrop` read from the shared backdrop cache, warming misses in the
background instead of calling a provider on the request path.
"""

from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from django.core.cache import cache

from app import backdrops
from app.models import Item, MediaTypes, Sources
from lists.models import CustomListItem

from .base import FloppyApiTestCase

BACKDROP_URL = "https://image.tmdb.org/t/p/w1280/backdrop.jpg"
OTHER_BACKDROP_URL = "https://image.tmdb.org/t/p/w1280/other.jpg"


class MediaListBackdropTests(FloppyApiTestCase):
    """All three list routes expose the same opt-in item field."""

    def setUp(self):
        """Start every test from an empty backdrop cache."""
        super().setUp()
        cache.clear()

    def tearDown(self):
        """Do not leak warmed or negative entries into other tests."""
        cache.clear()

    def _rows_by_media_id(self, response):
        return {row["item"]["media_id"]: row["item"] for row in response.json()["results"]}

    def test_default_list_omits_backdrop_and_touches_no_artwork_cache(self):
        with patch.object(backdrops, "schedule_backdrop_warm") as warm:
            response = self.client.get(
                "/api/v1/media/movie/",
                **self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK)
        self.assertTrue(
            all("backdrop" not in row["item"] for row in response.json()["results"])
        )
        warm.assert_not_called()

    def test_media_type_list_opts_into_cached_backdrop_and_warms_the_rest(self):
        cache.set("tmdb_backdrop_movie_701", BACKDROP_URL, 60)

        with patch.object(backdrops, "schedule_backdrop_warm") as warm:
            response = self.client.get(
                "/api/v1/media/movie/",
                {"include": "backdrop"},
                **self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK)
        rows = self._rows_by_media_id(response)
        self.assertEqual(rows["701"]["backdrop"], BACKDROP_URL)
        self.assertIsNone(rows["702"]["backdrop"])
        self.assertIsNone(rows["703"]["backdrop"])
        warm.assert_called_once()
        self.assertEqual(len(warm.call_args[0][0]), 2)

    def test_root_list_opts_into_backdrop(self):
        cache.set("tmdb_backdrop_movie_701", BACKDROP_URL, 60)

        with patch.object(backdrops, "schedule_backdrop_warm"):
            response = self.client.get(
                "/api/v1/media/",
                {"media_type": "movie", "include": "foo,backdrop"},
                **self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK)
        self.assertEqual(
            self._rows_by_media_id(response)["701"]["backdrop"], BACKDROP_URL
        )

    def test_unsupported_media_is_null_without_warming(self):
        with patch.object(backdrops, "schedule_backdrop_warm") as warm:
            response = self.client.get(
                "/api/v1/media/book/",
                {"include": "backdrop"},
                **self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK)
        self.assertTrue(
            all("backdrop" in row["item"] for row in response.json()["results"])
        )
        self.assertTrue(
            all(row["item"]["backdrop"] is None for row in response.json()["results"])
        )
        warm.assert_not_called()

    def test_list_items_cover_tracked_and_untracked_rows(self):
        favorites = self.lists_by_name["favorites"]
        untracked = Item.objects.create(
            media_id="9001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Untracked",
            image="https://example.com/untracked.jpg",
        )
        CustomListItem.objects.create(custom_list=favorites, item=untracked)
        cache.set("tmdb_backdrop_movie_701", BACKDROP_URL, 60)
        cache.set("tmdb_backdrop_movie_9001", OTHER_BACKDROP_URL, 60)

        with patch.object(backdrops, "schedule_backdrop_warm") as warm:
            response = self.client.get(
                f"/api/v1/lists/{favorites.id}/items/",
                {"include": "backdrop"},
                **self.auth_headers,
            )

        self.assertEqual(response.status_code, HTTP.OK)
        rows = self._rows_by_media_id(response)
        self.assertEqual(rows["701"]["backdrop"], BACKDROP_URL)
        self.assertEqual(rows["9001"]["backdrop"], OTHER_BACKDROP_URL)
        self.assertIsNone(rows["1001"]["backdrop"])
        # Only the TV row is eligible for a warm; the anime source has none.
        warm.assert_called_once()
        self.assertEqual(len(warm.call_args[0][0]), 1)
