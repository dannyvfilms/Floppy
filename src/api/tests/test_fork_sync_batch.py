from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from app.models import (
    CollectionEntry,
    DeletedEntry,
    Episode,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    Season,
    Sources,
    Status,
)
from app.providers import services
from lists.models import CustomList, CustomListItem

from .base import FloppyApiTestCase

TMDB = Sources.TMDB.value
WHEN = "2015-04-02T20:15:00Z"


def _metadata(media_type, media_id, source, season_numbers=None, *args, **kwargs):
    if media_id == "missing":
        raise services.ProviderAPIError(source, _Error(404))
    if media_id == "down":
        raise services.ProviderAPIError(source, _Error(503))
    episodes = [
        {"episode_number": number, "air_date": None, "still_path": None, "runtime": 20}
        for number in (1, 2, 3)
    ]
    season = {
        "title": "Show",
        "image": "https://example.com/s.jpg",
        "season_number": 1,
        "episodes": episodes,
        "max_progress": 3,
        "details": {"episodes": 3},
    }
    data = {
        "media_id": media_id,
        "source": source,
        "media_type": media_type,
        "title": f"Title {media_id}",
        "image": "https://example.com/p.jpg",
        "max_progress": 1,
        "details": {},
        "related": {"seasons": [{"season_number": 1}], "recommendations": []},
        "season/1": season,
    }
    if media_type == MediaTypes.SEASON.value:
        data.update(season)
    return data


class _Error(Exception):
    """A requests error carrying the status the provider answered."""

    def __init__(self, status_code):
        super().__init__(status_code)
        self.response = SimpleNamespace(status_code=status_code, headers={}, text="")


class SyncBatchTestCase(FloppyApiTestCase):
    """Run the queued task inline and read its results (#2785)."""

    def setUp(self):
        super().setUp()
        for target in (
            "app.providers.services.get_media_metadata",
            "api.views.services.get_media_metadata",
        ):
            patcher = patch(target, side_effect=_metadata)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.operation = 0

    def _submit(self, route, items, operation_id=None, **url):
        self.operation += 1
        operation_id = operation_id or f"op-{self.operation}"
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse(route, kwargs=url or None),
                {"operation_id": operation_id, "items": items},
                format="json",
                **self.auth_headers,
            )
        self.assertIn(response.status_code, (200, 202), response.data)
        result = self.client.get(
            reverse(f"{route}_result", kwargs={**url, "operation_id": operation_id}),
            **self.auth_headers,
        )
        self.assertEqual(result.status_code, 200, result.data)
        return [
            {key: value for key, value in row.items() if key != "client_ref"}
            for row in result.data["results"]
        ]

    def _results(self, *args, **kwargs):
        return [row["result"] for row in self._submit(*args, **kwargs)]

    def _plays(self, **query):
        response = self.client.get(
            reverse("api_plays"), query, **self.auth_headers
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data


def _movie(ref, media_id, **extra):
    return {
        "client_ref": ref,
        "media_type": "movie",
        "source": TMDB,
        "media_id": media_id,
        "end_date": WHEN,
        **extra,
    }


def _episode(ref, media_id, number, **extra):
    return {
        "client_ref": ref,
        "media_type": "episode",
        "source": TMDB,
        "media_id": media_id,
        "season_number": 1,
        "episode_number": number,
        "end_date": WHEN,
        **extra,
    }


class PlayBatchTests(SyncBatchTestCase):
    def test_add_replay_and_one_bad_item(self):
        items = [
            _movie("m", "900", external_id="cw-1"),
            _episode("e", "901", 1, external_id="cw-2"),
            _movie("bad", "missing"),
            _movie("down", "down"),
        ]
        rows = self._submit("api_plays_batch", items, operation_id="first")
        self.assertEqual(
            [row["result"] for row in rows],
            ["created", "created", "not_found", "failed"],
            rows,
        )
        self.assertFalse(rows[2]["retryable"])
        self.assertTrue(rows[3]["retryable"])
        play = MoviePlay.objects.get(pk=rows[0]["consumption_id"])
        self.assertEqual(play.end_date, datetime(2015, 4, 2, 20, 15, tzinfo=UTC))
        self.assertEqual(
            Episode.objects.get(pk=rows[1]["consumption_id"]).external_id, "cw-2"
        )

        # The same external ids in a new operation add nothing.
        self.assertEqual(
            self._results("api_plays_batch", items[:2]),
            ["already_exists", "already_exists"],
        )
        self.assertEqual(MoviePlay.objects.filter(movie__item__media_id="900").count(), 1)

    def test_skip_if_watched_counts_a_completed_movie_without_a_play(self):
        item = Item.objects.create(
            media_id="902", source=TMDB, media_type="movie", title="Seen", image="x"
        )
        Movie.objects.create(
            user=self.user1, item=item, status=Status.COMPLETED.value
        )

        rows = self._submit(
            "api_plays_batch",
            [
                _movie("m", "902", skip_if_watched=True),
                _episode("e", "903", 1, skip_if_watched=True),
            ],
        )
        self.assertEqual([row["result"] for row in rows], ["skipped", "created"])
        self.assertEqual(
            self._results(
                "api_plays_batch", [_episode("e", "903", 1, skip_if_watched=True)]
            ),
            ["skipped"],
        )

    def test_list_filter_and_remove(self):
        self._submit(
            "api_plays_batch",
            [
                _movie("a", "910", external_id="old", end_date="2010-01-01T00:00:00Z"),
                _movie("b", "910", external_id="new"),
                _episode("c", "911", 1),
                _episode("d", "911", 2, external_id="two"),
            ],
        )
        rows = [
            row
            for row in self._plays(limit=1000)["results"]
            if row["media_id"] in ("910", "911")
        ]
        self.assertEqual(len(rows), 4, rows)
        self.assertEqual(
            {(r["media_type"], r["episode_number"], r["external_id"]) for r in rows},
            {
                ("movie", None, "old"),
                ("movie", None, "new"),
                ("episode", 1, None),
                ("episode", 2, "two"),
            },
        )

        since = timezone.now().isoformat()
        self.assertEqual(self._plays(updated_since=since)["titles"], [])

        movie_play = next(r for r in rows if r["external_id"] == "old")
        first = next(r for r in rows if r["episode_number"] == 1)
        removed = self._submit(
            "api_plays_batch_remove",
            [
                _movie(
                    "m",
                    "910",
                    consumption_id=movie_play["consumption_id"],
                    record_type="movie_play",
                ),
                _episode("e", "911", 1),
                _episode("f", "911", 2, external_id="nope"),
            ],
        )
        self.assertEqual(
            [row["result"] for row in removed],
            ["removed", "removed", "not_found"],
            removed,
        )
        self.assertEqual(removed[0]["remaining_plays"], 1)
        self.assertEqual(removed[1]["remaining_plays"], 0)
        self.assertFalse(Episode.objects.filter(pk=first["consumption_id"]).exists())

        changed = self._plays(updated_since=since)
        self.assertEqual(
            [(t["media_type"], t["media_id"]) for t in changed["titles"]],
            [("movie", "910"), ("tv", "911")],
        )
        self.assertEqual(
            sorted((r["media_id"], r["external_id"]) for r in changed["results"]),
            [("910", "new"), ("911", "two")],
        )
        # The show is still tracked, so it is not reported as deleted.
        self.assertTrue(DeletedEntry.objects.filter(media_id="911").exists())
        deleted = self.client.get(
            reverse("api_library_deleted"), **self.auth_headers
        )
        self.assertNotIn("911", [r["media_id"] for r in deleted.data["results"]])

    def test_removing_the_last_movie_play_leaves_it_completed(self):
        """Floppy keeps the movie marked Completed, so the list says so."""
        self._submit("api_plays_batch", [_movie("a", "915", external_id="only")])
        removed = self._submit(
            "api_plays_batch_remove", [_movie("m", "915", external_id="only")]
        )
        self.assertEqual(removed[0]["remaining_plays"], 1, removed)
        left = [
            row
            for row in self._plays(limit=1000)["results"]
            if row["media_id"] == "915"
        ]
        self.assertEqual(
            [(row["record_type"], row["end_date"]) for row in left], [("movie", None)]
        )
        self.assertEqual(
            self._results(
                "api_plays_batch_remove",
                [
                    _movie(
                        "t",
                        "915",
                        consumption_id=left[0]["consumption_id"],
                        record_type="movie",
                    )
                ],
            ),
            ["removed"],
        )
        self.assertFalse(Movie.objects.filter(item__media_id="915").exists())

    def test_remove_in_a_named_library(self):
        self._submit("api_plays_batch", [_episode("a", "916", 1)])
        rows = self._submit(
            "api_plays_batch_remove",
            [
                _episode("x", "916", 1, library_media_type="anime"),
                _episode("y", "916", 1, library_media_type="tv"),
            ],
        )
        self.assertEqual([r["result"] for r in rows], ["not_found", "removed"], rows)

    def test_paging_crosses_the_kinds_of_play(self):
        self._submit(
            "api_plays_batch", [_movie("a", "920"), _episode("b", "921", 1)]
        )
        total = self._plays(limit=1000)["results"]
        paged = [
            self._plays(limit=1, offset=offset)["results"][0]
            for offset in range(len(total))
        ]
        self.assertEqual(paged, total)

    def test_resubmit_and_changed_payload(self):
        items = [_movie("m", "930")]
        self._submit("api_plays_batch", items, operation_id="same")
        self._submit("api_plays_batch", items, operation_id="same")
        self.assertEqual(MoviePlay.objects.filter(movie__item__media_id="930").count(), 1)
        response = self.client.post(
            reverse("api_plays_batch"),
            {"operation_id": "same", "items": [_movie("m", "931")]},
            format="json",
            **self.auth_headers,
        )
        self.assertEqual(response.status_code, 409)

    def test_operation_is_private_to_its_user(self):
        self._submit("api_plays_batch", [_movie("m", "940")], operation_id="mine")
        response = self.client.get(
            reverse("api_plays_batch_result", kwargs={"operation_id": "mine"}),
            **self.auth_headers2,
        )
        self.assertEqual(response.status_code, 404)


class OtherBatchTests(SyncBatchTestCase):
    def test_collection_set_update_remove(self):
        copy = {
            "client_ref": "c",
            "media_type": "movie",
            "source": TMDB,
            "media_id": "950",
            "format": "bluray",
            "resolution": "1080p",
            "collected_at": "2012-05-05T00:00:00Z",
        }
        self.assertEqual(self._results("api_collection_batch", [copy]), ["created"])
        entry = CollectionEntry.objects.get(user=self.user1, item__media_id="950")
        self.assertEqual(entry.media_type, "bluray")
        self.assertEqual(entry.collected_at.year, 2012)
        self.assertEqual(
            self._results("api_collection_batch", [{**copy, "resolution": "2160p"}]),
            ["updated"],
        )
        entry.refresh_from_db()
        self.assertEqual(entry.resolution, "2160p")
        self.assertEqual(
            self._results("api_collection_batch", [{**copy, "action": "remove"}]),
            ["removed"],
        )
        self.assertFalse(CollectionEntry.objects.filter(pk=entry.pk).exists())

    def test_ratings_set_clear_and_keep_their_date(self):
        old = "2011-02-03T04:05:06Z"
        base = {"source": TMDB, "score": 8, "scored_at": old}
        items = [
            {**base, "client_ref": "m", "media_type": "movie", "media_id": "960"},
            {**base, "client_ref": "t", "media_type": "tv", "media_id": "961"},
            {
                **base,
                "client_ref": "s",
                "media_type": "season",
                "media_id": "961",
                "season_number": 1,
            },
            {
                **base,
                "client_ref": "e",
                "media_type": "episode",
                "media_id": "961",
                "season_number": 1,
                "episode_number": 2,
            },
        ]
        rows = self._submit("api_ratings_batch", items)
        self.assertNotIn("failed", [row["result"] for row in rows], rows)
        movie = Movie.objects.get(user=self.user1, item__media_id="960")
        season = Season.objects.get(user=self.user1, item__media_id="961")
        rating = Episode.ratings.get(
            related_season=season, item__episode_number=2
        )
        for row in (movie, season.related_tv, season, rating):
            self.assertEqual((float(row.score), row.scored_at.year), (8.0, 2011))
        self.assertEqual(movie.status, Status.PLANNING.value)

        cleared = self._results(
            "api_ratings_batch",
            [
                {
                    "client_ref": "m",
                    "media_type": "movie",
                    "source": TMDB,
                    "media_id": "960",
                    "score": None,
                },
                {
                    "client_ref": "x",
                    "media_type": "movie",
                    "source": TMDB,
                    "media_id": "962",
                    "score": None,
                },
                {
                    "client_ref": "bad",
                    "media_type": "movie",
                    "source": TMDB,
                    "media_id": "960",
                    "score": 99,
                },
            ],
        )
        self.assertEqual(cleared, ["updated", "not_found", "failed"])
        movie.refresh_from_db()
        self.assertIsNone(movie.score)

    def test_list_items_add_and_remove_by_provider_id(self):
        custom_list = CustomList.objects.create(name="Sync", owner=self.user1)
        item = _movie("m", "970")
        url = {"list_id": custom_list.id}
        self.assertEqual(
            self._results("api_list_items_batch", [item], **url), ["created"]
        )
        self.assertEqual(
            self._results("api_list_items_batch", [item], **url), ["already_exists"]
        )
        self.assertEqual(
            self._results(
                "api_list_items_batch", [{**item, "action": "remove"}], **url
            ),
            ["removed"],
        )
        self.assertFalse(CustomListItem.objects.filter(custom_list=custom_list).exists())

    def test_someone_elses_list_is_refused(self):
        custom_list = CustomList.objects.create(name="Theirs", owner=self.user2)
        response = self.client.post(
            reverse("api_list_items_batch", kwargs={"list_id": custom_list.id}),
            {"operation_id": "x", "items": [_movie("m", "980")]},
            format="json",
            **self.auth_headers,
        )
        self.assertIn(response.status_code, (403, 404))

    def test_capabilities_list_the_routes(self):
        response = self.client.get(
            reverse("api_capabilities"), **self.auth_headers
        )
        self.assertEqual(response.data["batch"]["max_items"], 500)
        self.assertIn("add_plays", response.data["batch"]["routes"])
