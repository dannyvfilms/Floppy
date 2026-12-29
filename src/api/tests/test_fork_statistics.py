# FORK: tests for the full statistics API endpoints.
from datetime import UTC, datetime
from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from django.core.cache import cache

from app.models import (
    TV,
    Anime,
    Episode,
    Game,
    Item,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.signals import suppress_media_change_side_effects
from app.stats_utils import MEDIA_TYPE_HOURS_ORDER

from .base import FloppyApiTestCase


class StatisticsOverviewTests(FloppyApiTestCase):
    """GET /statistics/overview."""

    def test_default_range_returns_statistics(self):
        """Without params, the user's preferred range is used."""
        response = self.call_api(
            "get",
            "api_statistics_overview",
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        payload = response.json()
        self.assertIn("range", payload)
        self.assertIn("statistics", payload)
        self.assertIn("media_count", payload["statistics"])

    def test_all_time_range(self):
        """start_date=end_date=all selects All Time (no date bounds)."""
        response = self.call_api(
            "get",
            "api_statistics_overview",
            params={"start_date": "all", "end_date": "all"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertIsNone(response.json()["range"]["start_date"])

    def test_explicit_date_range(self):
        """Explicit YYYY-MM-DD bounds are honored."""
        response = self.call_api(
            "get",
            "api_statistics_overview",
            params={"start_date": "2024-01-01", "end_date": "2024-12-31"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertIsNotNone(response.json()["range"]["start_date"])

    def test_invalid_date_rejected(self):
        """Malformed dates return 400."""
        response = self.call_api(
            "get",
            "api_statistics_overview",
            params={"start_date": "not-a-date", "end_date": "2024-12-31"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)


class StatisticsRefreshTests(FloppyApiTestCase):
    """POST /statistics/refresh."""

    @patch("app.statistics_sync.background_refreshing", return_value=True)
    def test_refresh_status_is_available_to_statistics_readers(self, _refreshing):
        response = self.call_api(
            "get", "api_statistics_refresh", params={"range_name": "This Year"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertTrue(response.json()["refreshing"])
        self.assertIsInstance(response.json()["range_stale"], bool)

    def test_refresh_status_rejects_unknown_range(self):
        response = self.call_api(
            "get", "api_statistics_refresh", params={"range_name": "invalid"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    @patch("app.statistics_sync.request_manual_refresh")
    def test_refresh_valid_range(self, mock_schedule):
        """A valid predefined range schedules a refresh."""
        response = self.call_api(
            "post",
            "api_statistics_refresh",
            payload={"range_name": "Last 12 Months"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.ACCEPTED)
        mock_schedule.assert_called_once()

    def test_refresh_missing_range_rejected(self):
        """Missing range_name returns 400 with valid choices."""
        response = self.call_api(
            "post",
            "api_statistics_refresh",
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.assertIn("choices", response.json())

    def test_refresh_invalid_range_rejected(self):
        """Unknown range names return 400."""
        response = self.call_api(
            "post",
            "api_statistics_refresh",
            payload={"range_name": "Not A Real Range"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)


class StatisticsMediaTypeScopeTests(FloppyApiTestCase):
    """`media_type` scopes the full overview payload to one bucket."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self._build_scoped_library()

    @staticmethod
    def _dt(day):
        return datetime(2024, 6, day, 12, 0, tzinfo=UTC)

    def _build_scoped_library(self):
        with suppress_media_change_side_effects():
            movie_item = Item.objects.create(
                media_id="scope-movie",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title="Scoped Movie",
                runtime_minutes=120,
            )
            Movie.objects.create(
                item=movie_item,
                user=self.user2,
                status=Status.COMPLETED.value,
                score=8,
                start_date=self._dt(10),
                end_date=self._dt(10),
            )
            game_item = Item.objects.create(
                media_id="scope-game",
                source=Sources.IGDB.value,
                media_type=MediaTypes.GAME.value,
                title="Scoped Game",
            )
            Game.objects.create(
                item=game_item,
                user=self.user2,
                status=Status.COMPLETED.value,
                score=7,
                progress=90,
                start_date=self._dt(11),
                end_date=self._dt(11),
            )
            self._build_show(
                "scope-tv", MediaTypes.TV.value, day=12, runtime=30, score=9
            )
            Anime.objects.create(
                item=Item.objects.create(
                    media_id="scope-anime",
                    source=Sources.MAL.value,
                    media_type=MediaTypes.ANIME.value,
                    title="Scoped Anime",
                    runtime_minutes=24,
                ),
                user=self.user2,
                status=Status.COMPLETED.value,
                score=9,
                start_date=self._dt(13),
                end_date=self._dt(13),
            )
            # A TV-table show in the anime library, with one watched episode.
            self._build_show(
                "scope-grouped",
                MediaTypes.ANIME.value,
                day=14,
                runtime=24,
                score=6,
            )

    def _build_show(self, media_id, library_media_type, *, day, runtime, score):
        tv = TV.objects.create(
            item=Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                library_media_type=library_media_type,
                title=media_id,
            ),
            user=self.user2,
            status=Status.COMPLETED.value,
            score=score,
        )
        season = Season.objects.create(
            item=Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                library_media_type=library_media_type,
                title=media_id,
                season_number=1,
            ),
            user=self.user2,
            related_tv=tv,
            status=Status.COMPLETED.value,
        )
        Episode.objects.create(
            item=Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                library_media_type=library_media_type,
                title=f"{media_id} episode",
                season_number=1,
                episode_number=1,
                runtime_minutes=runtime,
            ),
            related_season=season,
            status=Status.COMPLETED.value,
            end_date=self._dt(day),
        )
        return tv

    def _overview(self, **params):
        params.setdefault("start_date", "2024-06-01")
        params.setdefault("end_date", "2024-06-30")
        return self.call_api(
            "get",
            "api_statistics_overview",
            params=params,
            headers=self.auth_headers2,
        )

    @staticmethod
    def _day_count(statistics):
        return sum(
            day.get("count") or 0
            for week in statistics["activity_data"]["calendar_weeks"]
            for day in week
        )

    def test_filter_reduces_every_section_to_one_type(self):
        """Counts, charts, rankings, goals and insights all follow the filter."""
        payload = self._overview(media_type="movie").json()
        statistics = payload["statistics"]
        self.assertEqual(statistics["media_count"], {"total": 1, "movie": 1})
        self.assertEqual(statistics["status_distribution"]["labels"], ["Movie"])
        self.assertEqual(statistics["status_distribution"]["total_completed"], 1)
        self.assertEqual(
            statistics["status_pie_chart_data"]["labels"], ["Completed"]
        )
        self.assertEqual(
            statistics["status_pie_chart_data"]["datasets"][0]["data"], [1]
        )
        self.assertEqual(
            [row["label"] for row in statistics["score_distribution"]["datasets"]],
            ["Movie"],
        )
        self.assertEqual(statistics["score_distribution"]["average_score"], 8.0)
        self.assertEqual(statistics["score_distribution"]["total_scored"], 1)
        self.assertEqual(statistics["media_type_distribution"]["labels"], ["Movie"])
        self.assertEqual(set(statistics["minutes_per_media_type"]), {"movie"})
        self.assertEqual(set(statistics["hours_per_media_type"]), {"movie"})

        summary = statistics["summary_stats_by_type"]
        self.assertEqual(set(summary), {"all", "movie"})
        self.assertEqual(summary["all"]["total_minutes"], 120.0)
        self.assertEqual(summary["all"]["total"], 1)
        self.assertEqual(summary["all"], summary["movie"])

        self.assertEqual(
            [dataset["media_type"] for dataset in statistics["daily_hours_by_media_type"]["datasets"]],
            ["movie"],
        )
        self.assertEqual(set(statistics["weekday_hour_chart_data"]), {"all", "movie"})
        for chart in statistics["combined_plays_charts"].values():
            self.assertEqual(set(chart), {"all", "movie"})
        self.assertEqual(self._day_count(statistics), 1)
        self.assertEqual(
            {
                key
                for week in statistics["activity_data"]["calendar_weeks"]
                for day in week
                for key in (day.get("by_type") or {})
            },
            {"movie"},
        )

        self.assertEqual(len(statistics["top_played"]["movie"]), 1)
        self.assertEqual(
            [key for key, rows in statistics["top_played"].items() if rows and key != "movie"],
            [],
        )
        self.assertEqual(set(statistics["top_rated_by_type"]), {"movie"})
        self.assertEqual(
            {(row.get("item") or {}).get("media_type") for row in statistics["top_rated"]},
            {"movie"},
        )
        self.assertEqual(set(statistics["rankings"]["rated"]), {"movie"})
        self.assertEqual(set(statistics["rankings"]["totals"]), {"movie"})
        self.assertEqual(statistics["tv_consumption"], {})
        self.assertTrue(statistics["movie_consumption"]["has_data"])

        self.assertEqual(set(payload["insights"]["types"]), {"movie"})
        self.assertEqual(set(payload["highlightGoals"]["byType"]), {"movie"})
        self.assertEqual(set(payload["highlightGoals"]["candidatesByType"]), {"movie"})
        for row in payload["comparison"]["rows"]:
            self.assertEqual(row["type"], "movie")

    def test_grouped_anime_stays_in_the_anime_bucket(self):
        """A TV-table anime show is scoped to anime, never to TV."""
        anime = self._overview(media_type="anime").json()["statistics"]
        tv = self._overview(media_type="tv").json()["statistics"]
        self.assertEqual(anime["media_count"], {"total": 2, "anime": 2})
        self.assertEqual(set(anime["top_rated_by_type"]), {"anime"})
        self.assertEqual(anime["status_distribution"]["labels"], ["Anime"])
        self.assertEqual(
            [dataset["media_type"] for dataset in anime["daily_hours_by_media_type"]["datasets"]],
            ["anime"],
        )

        self.assertEqual(tv["media_count"], {"total": 1, "tv": 1})
        self.assertEqual(set(tv["top_rated_by_type"]), {"tv"})
        self.assertEqual(tv["status_distribution"]["labels"], ["TV Show"])
        self.assertEqual(
            [dataset["media_type"] for dataset in tv["daily_hours_by_media_type"]["datasets"]],
            ["tv"],
        )

    def test_empty_type_keeps_the_empty_shape(self):
        """A valid type with no activity never falls back to all media."""
        payload = self._overview(media_type="book").json()
        statistics = payload["statistics"]
        self.assertEqual(statistics["media_count"], {"total": 0})
        self.assertEqual(statistics["minutes_per_media_type"], {})
        self.assertEqual(statistics["status_distribution"]["labels"], [])
        self.assertEqual(statistics["score_distribution"]["datasets"], [])
        self.assertEqual(statistics["daily_hours_by_media_type"]["datasets"], [])
        self.assertEqual(self._day_count(statistics), 0)
        self.assertEqual(
            {
                key
                for week in statistics["activity_data"]["calendar_weeks"]
                for day in week
                for key in (day.get("by_type") or {})
            },
            set(),
        )
        self.assertEqual(statistics["summary_stats_by_type"]["all"]["total_minutes"], 0)
        self.assertEqual(statistics["summary_stats_by_type"]["all"]["total"], 0)
        self.assertFalse(statistics["top_rated"])
        self.assertEqual([rows for rows in statistics["top_played"].values() if rows], [])
        self.assertEqual(statistics["rankings"]["totals"], {})
        self.assertEqual(payload["comparison"]["rows"], [])

    def test_invalid_and_empty_media_types_rejected(self):
        """Overview rejects empty, repeated and unknown values with the list."""
        for value in ("", "tv,movie", "season", "nope"):
            with self.subTest(value=value):
                response = self._overview(media_type=value)
                self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
                payload = response.json()
                self.assertEqual(payload["detail"], "Invalid media_type")
                self.assertEqual(payload["valid_values"], list(MEDIA_TYPE_HOURS_ORDER))

    def test_all_time_and_named_ranges_accept_the_filter(self):
        all_time = self.call_api(
            "get",
            "api_statistics_overview",
            params={
                "start_date": "all",
                "end_date": "all",
                "media_type": "game",
            },
            headers=self.auth_headers2,
        ).json()
        self.assertEqual(
            all_time["statistics"]["media_count"], {"total": 1, "game": 1}
        )
        named = self.call_api(
            "get",
            "api_statistics_overview",
            params={"range_name": "This Year", "media_type": "game"},
            headers=self.auth_headers2,
        ).json()
        self.assertEqual(set(named["statistics"]["summary_stats_by_type"]), {"all", "game"})

    def test_comparison_is_scoped_on_both_sides(self):
        """A comparison row from an unselected type cannot appear."""
        with suppress_media_change_side_effects():
            Movie.objects.create(
                item=Item.objects.create(
                    media_id="scope-may-movie",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.MOVIE.value,
                    title="May Movie",
                    runtime_minutes=60,
                ),
                user=self.user2,
                status=Status.COMPLETED.value,
                score=6,
                start_date=datetime(2024, 5, 10, 12, 0, tzinfo=UTC),
                end_date=datetime(2024, 5, 10, 12, 0, tzinfo=UTC),
            )
        payload = self._overview(
            media_type="movie", compare="previous_period"
        ).json()
        comparison = payload["comparison"]
        self.assertEqual(comparison["selected"], "previous_period")
        self.assertEqual({row["type"] for row in comparison["rows"]}, {"movie"})
        self.assertNotEqual(comparison["total"]["state"], "none")

    def test_saved_filter_is_reported_but_not_applied_or_written(self):
        self.user2.statistics_default_media_types = "tv"
        self.user2.save(update_fields=["statistics_default_media_types"])
        payload = self._overview(media_type="movie").json()
        self.assertEqual(payload["media_types"]["selected"], ["tv"])
        self.assertEqual(
            payload["statistics"]["media_count"], {"total": 1, "movie": 1}
        )
        self.user2.refresh_from_db()
        self.assertEqual(self.user2.statistics_default_media_types, "tv")

    def test_filtered_request_does_not_mutate_the_cached_payload(self):
        """A filtered read leaves the next unfiltered read complete."""
        filtered = self._overview(media_type="movie").json()["statistics"]
        self.assertEqual(set(filtered["minutes_per_media_type"]), {"movie"})
        unfiltered = self._overview().json()["statistics"]
        self.assertEqual(set(unfiltered["minutes_per_media_type"]), {
            "movie", "game", "tv", "anime",
        })
        self.assertEqual(unfiltered["media_count"]["total"], 6)
        self.assertIn("tv", unfiltered["summary_stats_by_type"])

    def test_another_users_library_is_not_in_scope(self):
        """The same filter on user1 reports only user1's movies."""
        payload = self.call_api(
            "get",
            "api_statistics_overview",
            params={
                "start_date": "all",
                "end_date": "all",
                "media_type": "movie",
            },
            headers=self.auth_headers,
        ).json()
        self.assertEqual(
            payload["statistics"]["media_count"], {"total": 3, "movie": 3}
        )


class StatisticsExportApiTests(FloppyApiTestCase):
    """GET /statistics/export for the native apps (#2316)."""

    def test_returns_a_named_text_document(self):
        """The default is Markdown text for the range, ready to share."""
        response = self.call_api(
            "get",
            "api_statistics_export",
            params={"start_date": "2025-01-01", "end_date": "2025-12-31"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        body = response.json()
        self.assertEqual(body["filename"], "floppy-statistics_2025-01-01_2025-12-31_all-media.md")
        self.assertEqual(body["content_type"], "text/markdown")
        self.assertIn("# Floppy Statistics export", body["content"])

    def test_csv_and_validation(self):
        """CSV carries its header row; an unknown format is refused."""
        csv_body = self.call_api(
            "get", "api_statistics_export",
            params={"format": "csv", "start_date": "2025-01-01", "end_date": "2025-12-31"},
            headers=self.auth_headers,
        ).json()
        self.assertTrue(csv_body["content"].startswith("scope,start_date,end_date"))
        self.assertEqual(csv_body["content_type"], "text/csv")
        bad = self.call_api(
            "get", "api_statistics_export", params={"format": "pdf"}, headers=self.auth_headers,
        )
        self.assertEqual(bad.status_code, HTTP.BAD_REQUEST)


class StatisticsStreakRankingsTests(FloppyApiTestCase):
    """The ranked streak rows are left out of a lean overview and read apart."""

    rows = {"title": [{"key": "a", "longest_streak": 4}]}

    def _with_streaks(self):
        from app import statistics_cache

        real = statistics_cache.get_statistics_data

        def wrapped(*args, **kwargs):
            data = dict(real(*args, **kwargs))
            data["streaks"] = {"by_type": {"video": {
                "kind": "video", "label": "Videos", "grouping": "title",
                "rankings": self.rows, "content_count": 1,
            }}}
            return data

        return patch("app.statistics_cache.get_statistics_data", side_effect=wrapped)

    def _overview(self, **params):
        return self.call_api(
            "get", "api_statistics_overview",
            params={"start_date": "all", "end_date": "all", **params},
            headers=self.auth_headers,
        ).json()

    def test_default_overview_keeps_the_rows_for_existing_clients(self):
        with self._with_streaks():
            body = self._overview()
        video = body["insights"]["streaks"]["by_type"]["video"]
        self.assertEqual(video["rankings"], self.rows)
        self.assertNotIn("rankings_deferred", video)

    def test_lean_overview_leaves_the_rows_out_of_both_places_they_appear(self):
        with self._with_streaks():
            body = self._overview(lean="1")
        for streaks in (body["insights"]["streaks"], body["statistics"]["streaks"]):
            video = streaks["by_type"]["video"]
            self.assertNotIn("rankings", video)
            self.assertTrue(video["rankings_deferred"])
            self.assertEqual(video["content_count"], 1)

    def test_streak_rankings_endpoint_returns_the_complete_rows(self):
        with self._with_streaks():
            response = self.call_api(
                "get", "api_statistics_streak_rankings",
                params={"start_date": "all", "end_date": "all", "kind": "video"},
                headers=self.auth_headers,
            )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertEqual(response.json(), {"kind": "video", "rankings": self.rows})

    def test_streak_rankings_requires_a_kind(self):
        response = self.call_api(
            "get", "api_statistics_streak_rankings", headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
