"""The web detail sidebar's projection matches what the shared React cards read."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext

from app.detail_secondary_props import (
    compute_genre_library_counts,
    genre_library_counts,
    platform_collection_counts,
    refresh_genre_counts,
    web_sidebar_payload,
)
from app.models import CollectionEntry, Game, Item, MediaTypes, Movie, Sources, Status


class WebSidebarPayloadTests(SimpleTestCase):
    """Cover the pieces the Details, Genres, Studios and Collection cards need."""

    def context(self, **extra):
        """Return a minimal media-details template context."""
        return {
            "media": {
                "details": {"runtime": "1h 58min", "status": "Released"},
                "genres": ["Drama", "Sci-Fi"],
            },
            "media_type": "movie",
            "user": None,
            **extra,
        }

    def test_details_are_projected_with_labels(self):
        """Facts arrive display-formatted with the translated labels."""
        data = web_sidebar_payload(self.context(), "details")
        secondary = data["payload"]["secondary"]
        self.assertEqual(data["kind"], "details")
        self.assertEqual(secondary["display_details"]["runtime"], "1h 58min")
        self.assertEqual(secondary["labels"]["details"], "Details")
        self.assertEqual(secondary["watch_provider_region"], "UNSET")

    def test_genres_link_to_the_filtered_list(self):
        """Each genre links to the media list filtered by it."""
        entries = web_sidebar_payload(self.context(), "genres")["payload"]["tag_sections"][0]["entries"]
        self.assertEqual([entry["label"] for entry in entries], ["Drama", "Sci-Fi"])
        self.assertTrue(entries[1]["url"].endswith("?genre=Sci-Fi"))
        # No viewer, no tallies: the count is unknown (None), not a false zero.
        self.assertEqual([entry["count"] for entry in entries], [None, None])

    def test_collection_rows_skip_seasons_for_a_season(self):
        """A season only reports episodes; a show reports both."""
        stats = {"collected_seasons": 1, "total_seasons": 2, "collected_episodes": 3, "total_episodes": 4}
        show = web_sidebar_payload(self.context(media_type="tv", collection_stats=stats), "collection")
        season = web_sidebar_payload(self.context(media_type="season", collection_stats=stats), "collection")
        self.assertEqual([row["key"] for row in show["payload"]["collection_rows"]], ["seasons", "episodes"])
        self.assertEqual(show["payload"]["collection_rows"][0]["value"], "1/2 • 50%")
        self.assertEqual([row["key"] for row in season["payload"]["collection_rows"]], ["episodes"])

    def test_heading_needs_no_data(self):
        """A heading carries only its title."""
        self.assertEqual(
            web_sidebar_payload({}, "heading", "Collection"),
            {"kind": "heading", "title": "Collection", "payload": {}},
        )


class PlatformCountsTests(TestCase):
    """Platform rows report how many other games are collected on each platform."""

    def test_counts_games_per_listed_platform(self):
        """Each listed platform counts the viewer's collected games, this one included."""
        user = get_user_model().objects.create_user(username="counts", password="x")
        games = [
            Item.objects.create(
                media_id=str(number), source=Sources.MANUAL.value,
                media_type=MediaTypes.GAME.value, title=f"Game {number}",
            )
            for number in range(3)
        ]
        for game, platform in zip(games, ["PC (Windows)", "PC (Windows)", "Mac"], strict=True):
            CollectionEntry.objects.create(item=game, user=user, resolution=platform)
        counts = platform_collection_counts(user, games[0], {"platforms": ["PC (Windows)", "Mac", "Linux"]})
        self.assertEqual(counts, {"PC (Windows)": 2, "Mac": 1, "Linux": 0})
        self.assertEqual(platform_collection_counts(None, games[0], {"platforms": ["Mac"]}), {})

    def _genre_games(self, username="genres"):
        """Three tracked games: Racing x2 (one stored mixed-case), Action, Puzzle."""
        user = get_user_model().objects.create_user(username=username, password="x")
        items = [
            Item.objects.create(
                media_id=f"g{number}", source=Sources.MANUAL.value,
                media_type=MediaTypes.GAME.value, title=f"Game {number}", genres=genres,
            )
            for number, genres in enumerate([["Racing", "Action"], ["RaCiNg"], ["Puzzle"]])
        ]
        for item in items:
            Game.objects.create(item=item, user=user, status=Status.COMPLETED.value)
        return user, items

    def test_compute_counts_tracked_items_per_genre_in_one_query(self):
        """The tally counts this viewer's tracked items per genre in a single query."""
        user, items = self._genre_games()
        with CaptureQueriesContext(connection) as queries:
            counts = compute_genre_library_counts(user.id, "game")
        self.assertEqual(counts, {"racing": 2, "action": 1, "puzzle": 1})
        self.assertEqual(len(queries), 1)
        # Another viewer tracking one of the same items tallies only their own.
        other = get_user_model().objects.create_user(username="genres2", password="x")
        Game.objects.create(item=items[1], user=other, status=Status.COMPLETED.value)
        self.assertEqual(compute_genre_library_counts(other.id, "game"), {"racing": 1})

    def test_request_path_reads_only_the_cache_and_queues_once_on_a_miss(self):
        """A miss reports unknown counts and queues one rebuild; a hit never queries."""
        cache.clear()
        user, items = self._genre_games()
        with patch("app.tasks_genre.refresh_genre_counts_task.delay") as delay:
            with CaptureQueriesContext(connection) as queries:
                missed = genre_library_counts(user, items[0], "game", ["Racing"])
                again = genre_library_counts(user, items[0], "game", ["Racing"])
        self.assertEqual((missed, again), ({}, {}))
        self.assertEqual(len(queries), 0)
        delay.assert_called_once_with(user.id, "game")

        refresh_genre_counts(user.id, "game")
        with CaptureQueriesContext(connection) as queries:
            counts = genre_library_counts(
                user, items[0], "game", ["RACING", "Puzzle", "Missing"],
            )
        self.assertEqual(counts, {"RACING": 2, "Puzzle": 1, "Missing": 0})
        self.assertEqual(len(queries), 0)

    def test_large_library_stays_at_one_query_and_zero_on_the_request_path(self):
        """1,000 tracked movies: the tally is one query; the page path is none."""
        cache.clear()
        user = get_user_model().objects.create_user(username="biggenres", password="x")
        items = Item.objects.bulk_create(
            [
                Item(
                    media_id=f"b{number}", source=Sources.MANUAL.value,
                    media_type=MediaTypes.MOVIE.value, title=f"Big {number}",
                    genres=["Drama"] if number % 2 else ["Comedy", "Drama"],
                )
                for number in range(1000)
            ],
            batch_size=500,
        )
        Movie.objects.bulk_create(
            [Movie(item_id=item.id, user=user, status=Status.COMPLETED.value) for item in items],
            batch_size=500,
        )
        with CaptureQueriesContext(connection) as queries:
            counts = compute_genre_library_counts(user.id, "movie")
        self.assertEqual(len(queries), 1)
        self.assertEqual(counts, {"drama": 1000, "comedy": 500})

        refresh_genre_counts(user.id, "movie")
        with CaptureQueriesContext(connection) as queries:
            served = genre_library_counts(user, items[0], "movie", ["Drama", "Comedy"])
        self.assertEqual(len(queries), 0)
        self.assertEqual(served, {"Drama": 1000, "Comedy": 500})

    def test_unknown_count_renders_without_a_number(self):
        """While tallies are uncached the sidebar entry carries no count."""
        cache.clear()
        user, items = self._genre_games()
        with patch("app.tasks_genre.refresh_genre_counts_task.delay"):
            entries = web_sidebar_payload(
                {
                    "media": {"details": {}, "genres": ["Racing"]},
                    "media_type": "game",
                    "user": user,
                    "match_item": items[0],
                },
                "genres",
            )["payload"]["tag_sections"][0]["entries"]
        self.assertIsNone(entries[0]["count"])
