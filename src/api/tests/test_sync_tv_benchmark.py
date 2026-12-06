"""Development benchmark for the compact TV next-episode response."""

import re
from collections import Counter
from datetime import timedelta
from statistics import median
from time import perf_counter

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from app.models import TV, Episode, Item, MediaTypes, Season, Sources, Status
from events.models import Event

from .base import FloppyApiTestCase


def _sql_shape(sql):
    """Group repeated SQL statements without retaining fixture literals."""
    sql = re.sub(r"'(?:''|[^'])*'", "?", sql)
    sql = re.sub(r"\b\d+\b", "?", sql)
    return " ".join(sql.split())


class SyncTVBenchmark(FloppyApiTestCase):
    def test_tv_page_benchmark(self):
        # Mix tracked seasons, untracked seasons with released events, and
        # shows with no released events to exercise both selection paths.
        shows = Item.objects.bulk_create(
            [
                Item(
                    media_id=str(8100000 + index),
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.TV.value,
                    title=f"Sync Benchmark TV {index:04d}",
                    image="https://example.com/show.jpg",
                    watch_providers={"test": "x" * 39000},
                    provider_episode_count=2,
                )
                for index in range(200)
            ],
        )
        trackers = TV.objects.bulk_create(
            [
                TV(item=item, user=self.user1, status=Status.IN_PROGRESS.value)
                for item in shows
            ],
        )
        season_items = Item.objects.bulk_create(
            [
                Item(
                    media_id=show.media_id,
                    source=show.source,
                    media_type=MediaTypes.SEASON.value,
                    title=show.title,
                    season_number=1,
                    provider_episode_count=2,
                )
                for show in shows[:150]
            ],
        )
        seasons = Season.objects.bulk_create(
            [
                Season(
                    item=item,
                    user=self.user1,
                    related_tv=tracker,
                    status=Status.IN_PROGRESS.value,
                )
                for item, tracker in zip(
                    season_items[:100], trackers[:100], strict=True
                )
            ],
        )
        aired = timezone.now() - timedelta(days=7)
        Event.objects.bulk_create(
            [
                Event(item=item, content_number=number, datetime=aired)
                for item in season_items
                for number in (1, 2)
            ],
        )
        episode_items = Item.objects.bulk_create(
            [
                Item(
                    media_id=show.media_id,
                    source=show.source,
                    media_type=MediaTypes.EPISODE.value,
                    title="First episode",
                    season_number=1,
                    episode_number=1,
                    release_datetime=aired,
                )
                for show in shows[:100]
            ],
        )
        Episode.objects.bulk_create(
            [
                Episode(
                    item=item,
                    related_season=season,
                    status=Status.COMPLETED.value,
                    end_date=aired,
                )
                for item, season in zip(episode_items, seasons, strict=True)
            ],
        )
        samples = {"full": [], "sync": []}
        pages = {}
        sizes = {}
        queries = {}
        shapes = {}

        def request(mode):
            response = self.client.get(
                "/api/v1/media/tv/",
                {
                    "limit": 200,
                    "status": 1,
                    "title": "Sync Benchmark TV",
                    "sort": "title",
                    "representation": mode,
                },
                **self.auth_headers,
            )
            self.assertEqual(response.status_code, 200)
            return response

        for mode in samples:
            request(mode)
        for index in range(4):
            order = ("full", "sync") if index % 2 == 0 else ("sync", "full")
            for mode in order:
                started = perf_counter()
                response = request(mode)
                samples[mode].append((perf_counter() - started) * 1000)
                sizes[mode] = len(response.content)
                pages[mode] = response.json()
        for mode in samples:
            with CaptureQueriesContext(connection) as captured:
                request(mode)
            queries[mode] = len(captured.captured_queries)
            shapes[mode] = Counter(
                _sql_shape(query["sql"]) for query in captured.captured_queries
            )

        full = pages["full"]["results"]
        compact = pages["sync"]["results"]
        self.assertEqual(len(full), 200)
        self.assertEqual(len(compact), 200)
        self.assertEqual(pages["full"]["pagination"]["total"], 200)
        self.assertEqual(pages["sync"]["pagination"]["total"], 200)
        for expected, actual in zip(full, compact, strict=True):
            for key, value in actual.items():
                if key == "item" or (key == "next_episode" and value is not None):
                    self.assertEqual(
                        value, {field: expected[key][field] for field in value}
                    )
                else:
                    self.assertEqual(value, expected[key], key)
        next_count = sum(row["next_episode"] is not None for row in compact)
        self.assertEqual(next_count, 150)
        self.assertLessEqual(
            queries["sync"], 30, "Compact TV queries must remain bounded"
        )
        print("\n=== Synthetic 200-show TV page benchmark ===")
        print(f"Next episodes: {next_count}/200")
        for mode, timings in samples.items():
            print(
                f"{mode}: median={median(timings):.1f} ms, "
                f"JSON={sizes[mode] / 1024:.1f} KiB, queries={queries[mode]}"
            )
        print(f"Payload reduction: {100 * (1 - sizes['sync'] / sizes['full']):.2f}%")
        print(f"Speed ratio: {median(samples['full']) / median(samples['sync']):.2f}x")
        print("\nRepeated compact-mode SQL (normalised):")
        for sql, count in shapes["sync"].most_common(8):
            if count > 1:
                print(f"{count:4d}x {sql[:800]}")
