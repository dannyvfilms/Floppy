"""Development benchmark: full versus compact movie pages (synthetic data)."""

from statistics import median
from time import perf_counter

from django.db import connection
from django.test.utils import CaptureQueriesContext

from app.models import Item, MediaTypes, Movie, Sources, Status

from .base import FloppyApiTestCase


class SyncProjectionBenchmark(FloppyApiTestCase):
    def test_movie_page_benchmark(self):
        # Match the observed approximate metadata size, not its real structure.
        items = Item.objects.bulk_create(
            [
                Item(
                    media_id=str(8000000 + index),
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.MOVIE.value,
                    title=f"Benchmark Movie {index:04d}",
                    image="https://example.com/movie.jpg",
                    watch_providers={"test": "x" * 39000},
                )
                for index in range(200)
            ],
        )
        Movie.objects.bulk_create(
            [
                Movie(item=item, user=self.user1, status=Status.COMPLETED.value)
                for item in items
            ],
        )
        path = "/api/v1/media/movie/"
        samples = {"full": [], "sync": []}
        sizes = {}
        queries = {}
        provider_queries = {}
        pages = {}

        def request(mode):
            response = self.client.get(
                path,
                {"limit": 200, "status": 3, "representation": mode},
                **self.auth_headers,
            )
            self.assertEqual(response.status_code, 200)
            return response

        # Warm shared application caches, then alternate modes to reduce bias.
        for mode in samples:
            request(mode)
        for index in range(6):
            order = ("full", "sync") if index % 2 == 0 else ("sync", "full")
            for mode in order:
                started = perf_counter()
                response = request(mode)
                samples[mode].append((perf_counter() - started) * 1000)
                sizes[mode] = len(response.content)
                pages[mode] = response.json()
        # Query instrumentation is separate from timing samples.
        for mode in samples:
            with CaptureQueriesContext(connection) as captured:
                request(mode)
            queries[mode] = len(captured.captured_queries)
            provider_queries[mode] = sum(
                '"watch_providers"' in query["sql"]
                for query in captured.captured_queries
            )

        full = pages["full"]["results"]
        compact = pages["sync"]["results"]
        self.assertEqual(len(full), 200)
        self.assertEqual(len(compact), 200)
        self.assertEqual(
            pages["full"]["pagination"]["total"],
            pages["sync"]["pagination"]["total"],
        )
        for expected, actual in zip(full, compact, strict=True):
            self.assertNotIn("watch_providers", actual["item"])
            for key, value in actual.items():
                if key == "item":
                    self.assertEqual(
                        value, {field: expected[key][field] for field in value}
                    )
                else:
                    self.assertEqual(value, expected[key], key)

        print("\n=== Synthetic 200-movie page benchmark ===")
        for mode, timings in samples.items():
            print(
                f"{mode:4s}: median={median(timings):.1f} ms, "
                f"JSON={sizes[mode] / 1024:.1f} KiB, "
                f"queries={queries[mode]}, "
                f"SQL mentioning watch_providers={provider_queries[mode]}"
            )
        print(f"Payload reduction: {100 * (1 - sizes['sync'] / sizes['full']):.2f}%")
        print(f"Speed ratio: {median(samples['full']) / median(samples['sync']):.2f}x")
        self.assertLess(sizes["sync"], sizes["full"] / 10)
        self.assertEqual(provider_queries["sync"], 0, "Compact movie page still references streaming metadata")
