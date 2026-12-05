"""Check that the compact response preserves synchronisation semantics."""

from datetime import UTC, datetime
from http import HTTPStatus as HTTP  # noqa: N814
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext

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


    def get_episode_projection_fixture(self):
        """Combine a tracked episode with untracked provider episodes."""
        item = self.episode_medias[2].item
        base = {
            "show_id": item.media_id,
            "season_number": item.season_number,
        }
        episodes = [
            {
                **base,
                "episode_number": item.episode_number,
                "name": "Provider title override",
                "air_date": "2020-01-02",
                "runtime": 42,
            },
            {
                **base,
                "episode_number": 1001,
                "name": "Released episode",
                "air_date": "2021-02-03",
                "runtime": 45,
            },
            {
                **base,
                "episode_number": 1002,
                "name": "Future episode",
                "air_date": "2099-01-01",
            },
            {
                **base,
                "episode_number": 1003,
                "name": "Unknown release date",
                "air_date": None,
            },
        ]
        path = (
            f"/api/v1/media/tv/{item.source}/{item.media_id}/"
            f"{item.season_number}/episodes/"
        )
        return item, path, {"episodes": episodes}

    def test_episode_projection(self):
        """Preserve tracked metadata, release dates and pagination."""
        item, path, metadata = self.get_episode_projection_fixture()

        expected_fields = {
            "media_id",
            "source",
            "media_type",
            "ids",
            "season_number",
            "episode_number",
            "title",
            "release_datetime",
            "runtime_minutes",
        }

        with mock.patch(
            "api.views.services.get_media_metadata",
            return_value=metadata,
        ):
            for stored_date in (
                None,
                datetime(2019, 4, 5, tzinfo=UTC),
            ):
                with self.subTest(stored_date=stored_date):
                    Item.objects.filter(pk=item.pk).update(
                        release_datetime=stored_date,
                    )

                    full = self.get_page(path)
                    compact = self.get_page(
                        path, representation="sync",
                    )
                    self.assert_projection(full, compact)

                    rows = compact["results"]
                    self.assertEqual(len(rows), 4)
                    self.assertEqual(
                        [row["tracked"] for row in rows],
                        [True, False, False, False],
                    )

                    for row in rows:
                        self.assertEqual(
                            set(row["item"]), expected_fields,
                        )
                        self.assertNotIn("lists", row)
                        self.assertNotIn("can_rate", row)
                        self.assertNotIn("collected", row)

                    tracked = rows[0]["item"]
                    self.assertEqual(
                        tracked["title"], "Provider title override",
                    )
                    self.assertTrue(
                        tracked["release_datetime"].startswith(
                            "2019-04-05" if stored_date else "2020-01-02",
                        ),
                    )
                    self.assertTrue(
                        rows[1]["item"]["release_datetime"].startswith(
                            "2021-02-03",
                        ),
                    )
                    self.assertTrue(
                        rows[2]["item"]["release_datetime"].startswith(
                            "2099-01-01",
                        ),
                    )
                    self.assertIsNone(
                        rows[3]["item"]["release_datetime"],
                    )
                    self.assertEqual(
                        full["media_type_status"],
                        compact["media_type_status"],
                    )

            for offset in (0, 2):
                with self.subTest(offset=offset):
                    full_page = self.get_page(
                        path, limit=2, offset=offset,
                    )
                    compact_page = self.get_page(
                        path, limit=2, offset=offset,
                        representation="sync",
                    )
                    self.assert_projection(full_page, compact_page)
                    self.assertEqual(
                        compact_page["results"],
                        compact["results"][offset:offset + 2],
                    )

    def test_episode_projection_reduces_work(self):
        """Compact requests should execute fewer queries and return less data."""
        _, path, metadata = self.get_episode_projection_fixture()

        with mock.patch(
            "api.views.services.get_media_metadata",
            return_value=metadata,
        ):
            # Warm both paths before comparing query counts.
            self.get_page(path)
            self.get_page(path, representation="sync")

            with CaptureQueriesContext(connection) as full_queries:
                full = self.client.get(
                    path, {"limit": 200}, **self.auth_headers,
                )

            with CaptureQueriesContext(connection) as compact_queries:
                compact = self.client.get(
                    path,
                    {"limit": 200, "representation": "sync"},
                    **self.auth_headers,
                )

        self.assertEqual(full.status_code, HTTP.OK)
        self.assertEqual(compact.status_code, HTTP.OK)
        self.assert_projection(full.json(), compact.json())

        self.assertLess(
            len(compact_queries),
            len(full_queries),
            "Compact episode requests must execute fewer SQL queries",
        )
        self.assertLess(
            len(compact.content),
            len(full.content),
            "Compact episode responses must contain fewer bytes",
        )
