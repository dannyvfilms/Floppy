"""Check that the compact response preserves synchronisation semantics."""

from copy import deepcopy
from datetime import UTC, datetime
from http import HTTPStatus as HTTP  # noqa: N814
from statistics import median
from time import perf_counter
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext

from app.models import (
    CollectionEntry,
    Episode,
    FloppyIdentity,
    Item,
    MediaTypes,
    Season,
    Status,
)
from app.signals import suppress_media_change_side_effects

from .base import FloppyApiTestCase


class SyncProjectionTests(FloppyApiTestCase):
    """Keep full responses compatible and compact responses equivalent."""

    def get_page(self, path, **params):
        response = self.client.get(path, {"limit": 200, **params}, **self.auth_headers)
        self.assertEqual(response.status_code, HTTP.OK)
        return response.json()

    def create_floppy_identity(self, item, kind):
        """Create a published address for an existing catalogue item."""
        identity, _ = FloppyIdentity.objects.get_or_create(
            item=item,
            defaults={
                "kind": kind,
                "original_item_id": item.pk,
                "original_title": item.title or "",
                "source": item.source,
                "media_id": item.media_id,
                "media_type": item.media_type,
                "library_media_type": item.library_media_type or item.media_type,
                "season_number": item.season_number,
                "episode_number": item.episode_number,
            },
        )
        return identity

    def assert_projection(self, full, compact):
        self.assertEqual(full["pagination"]["total"], compact["pagination"]["total"])
        self.assertEqual(len(full["results"]), len(compact["results"]))
        self.assertTrue(compact["results"])
        for expected, actual in zip(full["results"], compact["results"], strict=True):
            self.assertNotIn("watch_providers", actual["item"])
            self.assertIn("watch_providers", expected["item"])
            for key, value in actual.items():
                if key == "item":
                    for field, item_value in value.items():
                        # Season/episode compact projections may add a
                        # preloaded permanent address absent from the full row.
                        if field in {"floppy_id", "floppy_kind"} and field not in expected[key]:
                            continue
                        self.assertEqual(item_value, expected[key][field], field)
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
        identity = self.create_floppy_identity(item, "movie")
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
        compact_item = next(
            row["item"] for row in compact["results"] if row["id"] == item.pk
        )
        self.assertEqual(compact_item["floppy_id"], str(identity.pk))
        self.assertEqual(compact_item["floppy_kind"], "movie")

    def test_tv_projection(self):
        path = "/api/v1/media/tv/"
        self.assert_projection(
            self.get_page(path), self.get_page(path, representation="sync")
        )

    def test_collection_projection(self):
        item = self.items_by_type[MediaTypes.MOVIE.value][0]
        identity = self.create_floppy_identity(item, "movie")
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
        compact_item = compact["results"][0]["item"]
        self.assertEqual(compact_item["floppy_id"], str(identity.pk))
        self.assertEqual(compact_item["floppy_kind"], "movie")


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
        tracked_identity = self.create_floppy_identity(item, "episode")
        untracked_item, _ = Item.objects.get_or_create(
            media_id=item.media_id,
            source=item.source,
            media_type=MediaTypes.EPISODE.value,
            library_media_type=item.library_media_type or MediaTypes.EPISODE.value,
            season_number=item.season_number,
            episode_number=1001,
            defaults={"title": "Released episode"},
        )
        untracked_identity = self.create_floppy_identity(untracked_item, "episode")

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

                    for index, row in enumerate(rows):
                        row_fields = expected_fields
                        if index in (0, 1):
                            row_fields = expected_fields | {"floppy_id", "floppy_kind"}
                        self.assertEqual(set(row["item"]), row_fields)
                        self.assertNotIn("lists", row)
                        self.assertNotIn("can_rate", row)
                        self.assertNotIn("collected", row)

                    tracked = rows[0]["item"]
                    self.assertEqual(
                        tracked["title"], "Provider title override",
                    )
                    self.assertEqual(tracked["floppy_id"], str(tracked_identity.pk))
                    self.assertEqual(tracked["floppy_kind"], "episode")
                    self.assertEqual(
                        rows[1]["item"]["floppy_id"], str(untracked_identity.pk),
                    )
                    self.assertEqual(rows[1]["item"]["floppy_kind"], "episode")
                    self.assertNotIn("floppy_id", rows[2]["item"])
                    self.assertNotIn("floppy_kind", rows[2]["item"])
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

    def test_episode_projection_publishes_the_requested_library(self):
        """An anime copy keeps its own identity and is used only when asked for."""
        item, path, metadata = self.get_episode_projection_fixture()
        identities = {}

        for bucket in (MediaTypes.EPISODE.value, MediaTypes.ANIME.value):
            stored_item = Item.objects.create(
                media_id=item.media_id,
                source=item.source,
                media_type=MediaTypes.EPISODE.value,
                library_media_type=bucket,
                season_number=item.season_number,
                episode_number=1001,
                title="Released episode",
            )
            identities[bucket] = self.create_floppy_identity(
                stored_item, "episode",
            )

        self.assertNotEqual(
            identities[MediaTypes.EPISODE.value].pk,
            identities[MediaTypes.ANIME.value].pk,
        )

        with mock.patch(
            "api.views.services.get_media_metadata",
            return_value=metadata,
        ):
            for representation in ("full", "sync"):
                with self.subTest(representation=representation):
                    page = self.get_page(path, representation=representation)
                    episode = next(
                        row["item"] for row in page["results"]
                        if row["item"]["episode_number"] == 1001
                    )
                    self.assertEqual(
                        episode["floppy_id"],
                        str(identities[MediaTypes.EPISODE.value].pk),
                    )

                    for bucket, identity in identities.items():
                        page = self.get_page(
                            path,
                            representation=representation,
                            library_media_type=bucket,
                        )
                        episode = next(
                            row["item"] for row in page["results"]
                            if row["item"]["episode_number"] == 1001
                        )
                        self.assertEqual(
                            episode["floppy_id"], str(identity.pk),
                        )
                        self.assertEqual(episode["floppy_kind"], "episode")

    def test_season_and_episode_query_scaling(self):
        """Keep compact identity queries bounded as page size grows."""
        parent = self.season_medias[0].item
        base_path = f"/api/v1/media/tv/{parent.source}/{parent.media_id}/"

        for kind in (MediaTypes.SEASON.value, MediaTypes.EPISODE.value):
            with self.subTest(kind=kind):
                provider_rows = []
                identities = {}

                with suppress_media_change_side_effects():
                    for number in range(1001, 1041):
                        is_season = kind == MediaTypes.SEASON.value
                        stored_item = Item.objects.create(
                            media_id=parent.media_id,
                            source=parent.source,
                            media_type=kind,
                            library_media_type=kind,
                            title=f"Benchmark {kind} {number}",
                            season_number=number if is_season else parent.season_number,
                            episode_number=None if is_season else number,
                        )
                        identity = self.create_floppy_identity(stored_item, kind)
                        identities[number] = str(identity.pk)

                        if is_season:
                            provider_rows.append({
                                "season_number": number,
                                "season_title": stored_item.title,
                            })
                            if number % 2 == 0:
                                Season.objects.create(
                                    item=stored_item,
                                    user=self.user1,
                                    related_tv=self.tv_medias[0],
                                    status=Status.IN_PROGRESS.value,
                                )
                        else:
                            provider_rows.append({
                                "show_id": parent.media_id,
                                "season_number": parent.season_number,
                                "episode_number": number,
                                "name": stored_item.title,
                                "air_date": "2020-01-01",
                                "runtime": 45,
                            })
                            if number % 2 == 0:
                                Episode.objects.bulk_create([
                                    Episode(
                                        item=stored_item,
                                        related_season=self.season_medias[0],
                                    ),
                                ])

                if kind == MediaTypes.SEASON.value:
                    path = base_path + "seasons/"
                    metadata = {"related": {"seasons": provider_rows}}
                    coordinate = "season_number"
                else:
                    path = base_path + f"{parent.season_number}/episodes/"
                    metadata = {"episodes": provider_rows}
                    coordinate = "episode_number"

                def request(mode, limit, *, path=path):
                    response = self.client.get(
                        path,
                        {"representation": mode, "limit": limit},
                        **self.auth_headers,
                    )
                    self.assertEqual(response.status_code, HTTP.OK)
                    self.assertEqual(len(response.json()["results"]), limit)
                    return response

                with mock.patch(
                    "api.views.services.get_media_metadata",
                    side_effect=lambda *args, metadata=metadata, **kwargs: deepcopy(metadata),
                ):
                    counts = {}
                    for limit in (2, 40):
                        request("sync", limit)
                        with CaptureQueriesContext(connection) as captured:
                            response = request("sync", limit)
                        counts[limit] = len(captured)

                        rows = response.json()["results"]
                        self.assertEqual(
                            sum(row["tracked"] for row in rows), limit // 2,
                        )
                        for row in rows:
                            projected = row["item"]
                            self.assertEqual(
                                projected["floppy_id"],
                                identities[projected[coordinate]],
                            )
                            self.assertEqual(projected["floppy_kind"], kind)

                    samples = {"full": [], "sync": []}
                    sizes = {}
                    queries = {}

                    for mode in samples:
                        request(mode, 40)

                    for index in range(6):
                        order = ("full", "sync") if index % 2 == 0 else ("sync", "full")
                        for mode in order:
                            started = perf_counter()
                            response = request(mode, 40)
                            samples[mode].append((perf_counter() - started) * 1000)
                            sizes[mode] = len(response.content)

                    for mode in samples:
                        with CaptureQueriesContext(connection) as captured:
                            request(mode, 40)
                        queries[mode] = len(captured)

                    print(f"\n=== {kind} page benchmark (40 rows) ===")
                    print(f"Compact query scaling: {counts}")
                    for mode, timings in samples.items():
                        print(
                            f"{mode}: median={median(timings):.1f} ms, "
                            f"JSON={sizes[mode] / 1024:.1f} KiB, "
                            f"queries={queries[mode]}"
                        )

                    self.assertEqual(
                        counts[2], counts[40],
                        f"Compact {kind} query count increased with page size",
                    )
                    self.assertLess(queries["sync"], queries["full"])
                    self.assertLess(sizes["sync"], sizes["full"])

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


    def test_season_projection(self):
        """Preserve season identity and status without unnecessary queries."""
        season = self.season_medias[0]
        item = season.item
        tracked_identity = self.create_floppy_identity(item, "season")
        untracked_item, _ = Item.objects.get_or_create(
            media_id=item.media_id,
            source=item.source,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=1001,
            defaults={"title": "Untracked season"},
        )
        untracked_identity = self.create_floppy_identity(untracked_item, "season")

        path = (
            f"/api/v1/media/tv/{item.source}/{item.media_id}/seasons/"
        )

        metadata = {
            "related": {
                "seasons": [
                    {
                        "season_number": item.season_number,
                        "season_title": "Tracked season",
                    },
                    {
                        "season_number": 1001,
                        "season_title": "Untracked season",
                    },
                ],
            },
        }

        with mock.patch(
            "api.views.services.get_media_metadata",
            return_value=metadata,
        ):
            self.get_page(path)
            self.get_page(path, representation="sync")

            with CaptureQueriesContext(connection) as full_queries:
                full = self.client.get(
                    path, {"limit": 200}, **self.auth_headers,
                )

            with (
                mock.patch("api.views.get_item_lists") as lists,
                mock.patch(
                    "api.views.BasicMedia.objects.annotate_episode_progress",
                ) as annotate,
                CaptureQueriesContext(connection) as compact_queries,
            ):
                compact = self.client.get(
                    path,
                    {"limit": 200, "representation": "sync"},
                    **self.auth_headers,
                )

            lists.assert_not_called()
            annotate.assert_not_called()

            self.assertEqual(full.status_code, HTTP.OK)
            self.assertEqual(compact.status_code, HTTP.OK)

            self.assert_projection(full.json(), compact.json())

            rows = compact.json()["results"]

            self.assertEqual(
                [row["tracked"] for row in rows],
                [True, False],
            )
            self.assertEqual(
                [row["item"]["season_number"] for row in rows],
                [item.season_number, 1001],
            )

            self.assertIsNone(rows[1]["status"])
            self.assertEqual(
                rows[0]["item"]["floppy_id"], str(tracked_identity.pk),
            )
            self.assertEqual(rows[0]["item"]["floppy_kind"], "season")
            self.assertEqual(
                rows[1]["item"]["floppy_id"], str(untracked_identity.pk),
            )
            self.assertEqual(rows[1]["item"]["floppy_kind"], "season")

            self.assertEqual(
                full.json()["media_type_status"],
                compact.json()["media_type_status"],
            )

            self.assertLess(len(compact_queries), len(full_queries))
            self.assertLess(len(compact.content), len(full.content))

            for offset in (0, 1):
                with self.subTest(offset=offset):
                    self.assert_projection(
                        self.get_page(path, limit=1, offset=offset),
                        self.get_page(
                            path, limit=1, offset=offset,
                            representation="sync",
                        ),
                    )


    def test_season_detail_projection(self):
        """Use the provider count, preserving zero and the absent-value default."""
        item, episodes_path, fixture = self.get_episode_projection_fixture()
        path = episodes_path.removesuffix("episodes/")
        metadata = {
            **fixture,
            "media_id": item.media_id,
            "source": item.source,
            "media_type": MediaTypes.SEASON.value,
            "season_number": item.season_number,
            "title": "Season",
            "details": {},
        }
        for value in (4, 0, "12", None):
            with self.subTest(value=value):
                data = dict(metadata, max_progress=value)
                with (
                    mock.patch(
                        "api.views.services.get_media_metadata",
                        side_effect=lambda *args, data=data, **kwargs: deepcopy(data),
                    ),
                    mock.patch("api.serializers.cached_backdrop_or_warm", return_value=None),
                ):
                    full = self.get_page(path)
                    with (
                        mock.patch("api.views.BasicMedia.objects.filter_media_prefetch") as tracked,
                        mock.patch("api.views.get_item_lists") as lists,
                        mock.patch("api.views._season_watches") as watches,
                    ):
                        compact = self.get_page(path, representation="sync")
                    tracked.assert_not_called()
                    lists.assert_not_called()
                    watches.assert_not_called()
                expected = int(value) if value is not None else 1
                self.assertEqual(full["max_progress"], expected)
                self.assertEqual(compact, {"max_progress": expected})

    def test_season_detail_projection_missing(self):
        """Compact mode preserves the existing missing-season response."""
        _, episodes_path, _ = self.get_episode_projection_fixture()
        path = episodes_path.removesuffix("episodes/")
        with mock.patch("api.views.services.get_media_metadata", return_value=None):
            full = self.client.get(path, **self.auth_headers)
            compact = self.client.get(
                path, {"representation": "sync"}, **self.auth_headers,
            )
        self.assertEqual(full.status_code, HTTP.NOT_FOUND)
        self.assertEqual(compact.status_code, full.status_code)
        self.assertEqual(compact.json(), full.json())


    def test_sync_representation_schema(self):
        """Document both valid shapes, including overlapping empty envelopes."""
        from drf_spectacular.generators import SchemaGenerator

        schema = SchemaGenerator().get_schema(request=None, public=True)
        components = schema["components"]["schemas"]
        expected = {
            "MediaListRepresentations": 2,
            "SeasonListRepresentations": 1,
            "EpisodeListRepresentations": 1,
            "SeasonDetailRepresentations": 1,
            "CollectionRepresentations": 1,
        }
        counts = dict.fromkeys(expected, 0)
        sync_item_properties = components["SyncItemResponse"]["properties"]
        self.assertIn("floppy_id", sync_item_properties)
        self.assertIn("floppy_kind", sync_item_properties)
        for name in expected:
            component = components[name]
            self.assertEqual(len(component["anyOf"]), 2)
            self.assertNotIn("oneOf", component)
            for alternative in component["anyOf"]:
                self.assertIn(alternative["$ref"].rsplit("/", 1)[-1], components)

        for path in schema["paths"].values():
            operation = path.get("get", {})
            response = operation.get("responses", {}).get("200", {})
            body = response.get("content", {}).get("application/json", {}).get("schema", {})
            name = body.get("$ref", "").rsplit("/", 1)[-1]
            if name not in expected:
                continue
            counts[name] += 1
            self.assertTrue(any(
                parameter.get("name") == "representation" and parameter.get("in") == "query"
                for parameter in operation.get("parameters", [])
            ), name)
        self.assertEqual(counts, expected)
