from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from app.metadata_utils import ANIME_SUPPLEMENT_GENRE, genre_list_has_name
from app.models import (
    TV,
    Anime,
    Episode,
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
from .helpers import check_statistics_structure


class StatisticsTests(FloppyApiTestCase):
    """Validate statistics endpoint contracts."""

    def test_statistics_unauthenticated_returns_forbidden(self):
        """Statistics endpoint should require authentication."""
        response = self.call_api(
            "get",
            "api_statistics",
        )

        self.assertEqual(response.status_code, 403)

    def test_statistics_invalid_dates_return_bad_request(self):
        """Statistics endpoint should reject invalid date formats."""
        invalid_queries = [
            {
                "start_date": "not-a-date",
                "end_date": "2026-01-01",
            },
            {
                "start_date": "2026-01-01",
                "end_date": "still-not-a-date",
            },
            {
                "start_date": "2026-99-99",
                "end_date": "2026-01-01",
            },
        ]

        for params in invalid_queries:
            with self.subTest(params=params):
                response = self.call_api(
                    "get",
                    "api_statistics",
                    headers=self.auth_headers,
                    params=params,
                )

                self.assertEqual(response.status_code, 400)
                payload = response.json()
                self.assertIn("detail", payload)

    def test_statistics_default_range_returns_payload(self):
        """Statistics endpoint should return aggregated payload with defaults."""
        response = self.call_api(
            "get",
            "api_statistics",
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        check_statistics_structure(self, payload)

    def test_statistics_all_time_range_returns_payload(self):
        """Statistics endpoint should support all-time range with null dates."""
        response = self.call_api(
            "get",
            "api_statistics",
            headers=self.auth_headers,
            params={"start_date": "all", "end_date": "all"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        check_statistics_structure(self, payload)
        self.assertIsNone(payload.get("start_date"))
        self.assertIsNone(payload.get("end_date"))

    def test_statistics_valid_custom_range_returns_payload(self):
        """Statistics endpoint should accept explicit valid date range."""
        response = self.call_api(
            "get",
            "api_statistics",
            headers=self.auth_headers,
            params={"start_date": "2025-01-01", "end_date": "2026-12-31"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        check_statistics_structure(self, payload)


class StatisticsQueryScalingTests(FloppyApiTestCase):
    """The legacy statistics endpoint must not query once per show or episode."""

    def _add_watched_shows(self, count, offset):
        now = timezone.now()
        with suppress_media_change_side_effects():
            for index in range(offset, offset + count):
                media_id = f"stats-scale-{index}"
                tv = TV.objects.create(
                    item=Item.objects.create(
                        media_id=media_id,
                        source=Sources.TMDB.value,
                        media_type=MediaTypes.TV.value,
                        title=f"Scale show {index}",
                    ),
                    user=self.user1,
                    status=Status.COMPLETED.value,
                    score=7,
                )
                season = Season.objects.create(
                    item=Item.objects.create(
                        media_id=media_id,
                        source=Sources.TMDB.value,
                        media_type=MediaTypes.SEASON.value,
                        title=f"Scale show {index}",
                        season_number=1,
                    ),
                    user=self.user1,
                    related_tv=tv,
                    status=Status.COMPLETED.value,
                    score=8,
                )
                Episode.objects.bulk_create(
                    [
                        Episode(
                            item=Item.objects.create(
                                media_id=media_id,
                                source=Sources.TMDB.value,
                                media_type=MediaTypes.EPISODE.value,
                                title=f"Scale episode {number}",
                                season_number=1,
                                episode_number=number,
                            ),
                            related_season=season,
                            status=Status.COMPLETED.value,
                            end_date=now - timedelta(days=number),
                        )
                        for number in range(1, 4)
                    ],
                )

    def _query_count(self, params):
        with CaptureQueriesContext(connection) as queries:
            response = self.call_api(
                "get",
                "api_statistics",
                headers=self.auth_headers,
                params=params,
            )
        self.assertEqual(response.status_code, 200)
        return len(queries)

    # Top rated is capped (50 in production) and each entry it serializes
    # looks up its next episode, so hold it at 2 entries to see only the cost
    # that used to grow with the library: season progress and activity dates.
    @patch("app.stats_score.STATISTICS_TOP_RATED_OVERALL", 2)
    def test_query_count_does_not_grow_with_shows(self):
        """More watched, scored shows and episodes cost no extra queries."""
        for index, params in enumerate(
            (
                {},
                {"start_date": "all", "end_date": "all"},
                {"media_type": "movie"},
            )
        ):
            with self.subTest(params=params):
                offset = index * 1000
                self._add_watched_shows(2, offset=offset)
                self._query_count(params)  # warm per-process lookups
                baseline = self._query_count(params)
                self._add_watched_shows(5, offset=offset + 10)
                self.assertEqual(self._query_count(params), baseline)


class StatisticsMediaTypeFilterTests(FloppyApiTestCase):
    """`media_type` scopes the legacy statistics payload to one bucket."""

    def _statistics(self, **params):
        return self.call_api(
            "get",
            "api_statistics",
            headers=self.auth_headers,
            params=params,
        )

    def _add_grouped_anime(self, media_id):
        """A show stored in the TV table but routed to the anime bucket."""
        with suppress_media_change_side_effects():
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                library_media_type=MediaTypes.ANIME.value,
                title=f"Grouped {media_id}",
            )
            tv = TV.objects.create(
                item=item,
                user=self.user1,
                status=Status.COMPLETED.value,
            )
            tv._history_user = self.user1
            tv.save()
        return tv

    def _add_split_tv(self, media_id):
        """A regular TV show TVDB tagged with the anime genre."""
        with suppress_media_change_side_effects():
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                title=f"Split {media_id}",
                genres=[ANIME_SUPPLEMENT_GENRE],
            )
            tv = TV.objects.create(
                item=item,
                user=self.user1,
                status=Status.COMPLETED.value,
            )
            tv._history_user = self.user1
            tv.save()
        return tv

    def test_omitted_media_type_is_all_media(self):
        """No filter keeps every bucket and ignores the saved UI selection."""
        self.user1.statistics_default_media_types = "tv"
        self.user1.save(update_fields=["statistics_default_media_types"])
        payload = self._statistics(
            start_date="all", end_date="all"
        ).json()
        self.assertIn("movie", payload["media_count"])
        self.assertIn("tv", payload["media_count"])
        self.assertGreater(len(payload["media_type_distribution"]["labels"]), 1)
        # The request never writes the saved Statistics filter.
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.statistics_default_media_types, "tv")

    def test_filter_scopes_every_bucket(self):
        """Only the selected type's counts, charts, ratings and titles remain."""
        response = self._statistics(
            start_date="all", end_date="all", media_type="movie"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        check_statistics_structure(self, payload)
        self.assertEqual(payload["media_count"], {"total": 3, "movie": 3})
        self.assertEqual(payload["media_type_distribution"]["labels"], ["Movie"])
        self.assertEqual(
            [dataset["label"] for dataset in payload["score_distribution"]["datasets"]],
            ["Movie"],
        )
        self.assertEqual(payload["score_distribution"]["total_scored"], 1)
        self.assertEqual(payload["status_distribution"]["labels"], ["Movie"])
        self.assertEqual(
            payload["status_pie_chart_data"]["labels"], ["Completed"]
        )
        self.assertEqual(
            payload["status_pie_chart_data"]["datasets"][0]["data"], [3]
        )
        self.assertTrue(payload["top_rated"])
        self.assertEqual(
            {row["item"]["media_type"] for row in payload["top_rated"]}, {"movie"}
        )
        self.assertEqual(payload["timeline"], {})
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.statistics_default_media_types, "")

    def test_filter_scopes_activity_to_its_history_rows(self):
        """Activity counts only the selected bucket's historical rows."""
        unfiltered = self._statistics(
            start_date="all", end_date="all"
        ).json()
        filtered = self._statistics(
            start_date="all", end_date="all", media_type="movie"
        ).json()

        def total_activity(payload):
            return sum(
                day["count"]
                for week in payload["activity_data"]["calendar_weeks"]
                for day in week
            )

        expected = Movie.history.filter(history_user=self.user1).count()
        self.assertEqual(total_activity(filtered), expected)
        self.assertGreater(total_activity(unfiltered), total_activity(filtered))

    def test_dates_still_bound_media_counts(self):
        """A finite range keeps date semantics after filtering."""
        with suppress_media_change_side_effects():
            dated = Movie.objects.create(
                item=Item.objects.create(
                    media_id="dated-movie",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.MOVIE.value,
                    title="Dated movie",
                ),
                user=self.user1,
                status=Status.COMPLETED.value,
                score=9,
                start_date=timezone.now(),
                end_date=timezone.now(),
            )
        self.assertIsNotNone(dated)
        all_time = self._statistics(
            start_date="all", end_date="all", media_type="movie"
        ).json()
        today = timezone.localdate().strftime("%Y-%m-%d")
        finite = self._statistics(
            start_date=today, end_date=today, media_type="movie"
        ).json()
        self.assertEqual(all_time["media_count"], {"total": 4, "movie": 4})
        self.assertEqual(finite["media_count"], {"total": 1, "movie": 1})

    def test_empty_and_invalid_media_types_rejected(self):
        """Empty, repeated, unknown and non-bucket values return 400."""
        for value in ("", "movie,tv", "season", "MOVIE", "not-a-type"):
            with self.subTest(value=value):
                response = self._statistics(
                    start_date="all", end_date="all", media_type=value
                )
                self.assertEqual(response.status_code, 400)
                payload = response.json()
                self.assertEqual(payload["detail"], "Invalid media_type")
                self.assertEqual(
                    payload["valid_values"], list(MEDIA_TYPE_HOURS_ORDER)
                )

    def test_grouped_anime_counts_in_anime_not_tv(self):
        """A TV-backed anime show stays in the anime bucket on both sides."""
        self._add_grouped_anime("grouped-filter")
        anime = self._statistics(
            start_date="all", end_date="all", media_type="anime"
        ).json()
        tv = self._statistics(
            start_date="all", end_date="all", media_type="tv"
        ).json()
        self.assertEqual(anime["media_count"], {"total": 4, "anime": 4})
        self.assertEqual(tv["media_count"], {"total": 3, "tv": 3})
        self.assertEqual(tv["media_type_distribution"]["labels"], ["TV Show"])

        def total_activity(payload):
            return sum(
                day["count"]
                for week in payload["activity_data"]["calendar_weeks"]
                for day in week
            )

        tv_history = TV.history.filter(history_user=self.user1)
        anime_pks = set(
            TV.objects.filter(
                user=self.user1,
                item__library_media_type=MediaTypes.ANIME.value,
            ).values_list("pk", flat=True)
        )
        expected_anime = (
            Anime.history.filter(history_user=self.user1).count()
            + tv_history.filter(id__in=anime_pks).count()
        )
        expected_tv = tv_history.exclude(id__in=anime_pks).count()
        self.assertEqual(total_activity(anime), expected_anime)
        self.assertEqual(total_activity(tv), expected_tv)

    def test_split_tv_anime_follows_the_configured_rule(self):
        """With the TVDB split on, genre-tagged TV shows count as anime."""
        self.user1.anime_enabled = False
        self.user1.stats_split_tv_anime = True
        self.user1.save(
            update_fields=["anime_enabled", "stats_split_tv_anime"]
        )
        self._add_split_tv("split-filter")
        anime = self._statistics(
            start_date="all", end_date="all", media_type="anime"
        ).json()
        tv = self._statistics(
            start_date="all", end_date="all", media_type="tv"
        ).json()
        self.assertEqual(anime["media_count"], {"total": 1, "anime": 1})
        self.assertEqual(tv["media_count"], {"total": 3, "tv": 3})

        def total_activity(payload):
            return sum(
                day["count"]
                for week in payload["activity_data"]["calendar_weeks"]
                for day in week
            )

        tv_history = TV.history.filter(history_user=self.user1)
        anime_pks = {
            tv.pk
            for tv in TV.objects.filter(user=self.user1).select_related("item")
            if genre_list_has_name(tv.item.genres, ANIME_SUPPLEMENT_GENRE)
        }
        expected_anime = tv_history.filter(id__in=anime_pks).count()
        expected_tv = tv_history.exclude(id__in=anime_pks).count()
        self.assertEqual(total_activity(anime), expected_anime)
        self.assertEqual(total_activity(tv), expected_tv)

    def test_another_users_movies_are_not_counted(self):
        """The scope filters within the authenticated user's library."""
        with suppress_media_change_side_effects():
            Movie.objects.create(
                item=Item.objects.create(
                    media_id="other-user-movie",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.MOVIE.value,
                    title="Other user movie",
                ),
                user=self.user2,
                status=Status.COMPLETED.value,
            )
        payload = self._statistics(
            start_date="all", end_date="all", media_type="movie"
        ).json()
        self.assertEqual(payload["media_count"], {"total": 3, "movie": 3})
