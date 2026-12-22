# FORK: statistics comparison, preferences, talent and featured-person
# endpoints the native Statistics screen uses.
from datetime import UTC, date, datetime
from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from django.utils import timezone

from app.models import (
    BoardGame,
    Game,
    Item,
    MediaTypes,
    Movie,
    Podcast,
    PodcastShow,
    Sources,
)

from .base import FloppyApiTestCase


class StatisticsComparisonTests(FloppyApiTestCase):
    """The overview carries the Compare-to section and the media-type gate."""

    def _overview(self, **params):
        params.setdefault("start_date", "2024-01-01")
        params.setdefault("end_date", "2024-12-31")
        return self.call_api(
            "get",
            "api_statistics_overview",
            params=params,
            headers=self.auth_headers,
        )

    @patch("app.statistics_sync.background_refreshing", return_value=True)
    def test_overview_reports_background_refresh(self, _refreshing):
        payload = self._overview(range_name="This Year", start_date="", end_date="").json()
        self.assertTrue(payload["refreshing"])
        self.assertIsInstance(payload["range_stale"], bool)

    def test_previous_period_comparison_has_options_and_rows(self):
        """Compare=previous_period selects it and returns the three options."""
        payload = self._overview(compare="previous_period").json()
        comparison = payload["comparison"]
        self.assertEqual(comparison["selected"], "previous_period")
        self.assertEqual(
            {option["value"] for option in comparison["options"]},
            {"previous_period", "last_year", "none"},
        )
        self.assertTrue(comparison["rangeLabel"])
        self.assertIsInstance(comparison["rows"], list)

    def test_last_year_and_none(self):
        """Other modes are honoured; none carries no comparison label."""
        self.assertEqual(self._overview(compare="last_year").json()["comparison"]["selected"], "last_year")
        none = self._overview(compare="none").json()["comparison"]
        self.assertEqual(none["selected"], "none")
        for row in none["rows"]:
            self.assertEqual(row["comparisonLabel"], "")

    def test_all_time_has_no_comparison(self):
        """An unbounded range cannot be compared."""
        payload = self._overview(start_date="all", end_date="all").json()
        self.assertEqual(payload["comparison"]["selected"], "none")

    def test_named_range_resolves_on_the_server(self):
        """range_name picks the dates and the response names the range."""
        payload = self._overview(range_name="Last 30 Days", start_date="", end_date="").json()
        self.assertEqual(payload["range"]["range_name"], "Last 30 Days")
        self.assertTrue(payload["range"]["start_date"])
        all_time = self._overview(range_name="All Time", start_date="", end_date="").json()
        self.assertEqual(all_time["range"]["range_name"], "All Time")
        self.assertIsNone(all_time["range"]["start_date"])

    def _fixed_today(self):
        """Pin the server's "today" to the 30th, where two ranges collide."""
        real_localdate = timezone.localdate

        def fake_localdate(value=None):
            return date(2024, 12, 30) if value is None else real_localdate(value)

        return patch(
            "api.fork_views_statistics.timezone.localdate",
            side_effect=fake_localdate,
        )

    def test_named_range_keeps_its_name_on_a_colliding_day(self):
        """On the 30th Last 30 Days and This Month share dates; the request wins."""
        with self._fixed_today():
            last_30 = self._overview(
                range_name="Last 30 Days", start_date="", end_date=""
            ).json()
            this_month = self._overview(
                range_name="This Month", start_date="", end_date=""
            ).json()
        self.assertEqual(last_30["range"]["range_name"], "Last 30 Days")
        self.assertEqual(this_month["range"]["range_name"], "This Month")

    def test_saved_default_keeps_its_name_on_a_colliding_day(self):
        """With nothing sent, the saved range is named as saved."""
        self.user1.statistics_default_range = "Last 30 Days"
        self.user1.save(update_fields=["statistics_default_range"])
        with self._fixed_today():
            payload = self._overview(start_date="", end_date="").json()
        self.assertEqual(payload["range"]["range_name"], "Last 30 Days")

    def test_explicit_dates_still_get_an_identified_name(self):
        """Dates without range_name keep the server-side identification."""
        with self._fixed_today():
            payload = self._overview(
                start_date="2024-12-01", end_date="2024-12-30"
            ).json()
        self.assertEqual(payload["range"]["range_name"], "This Month")

    def test_total_activity_comparison_names_the_period(self):
        """The summary card's delta carries a period label."""
        payload = self._overview(range_name="This Month", start_date="", end_date="").json()
        total = payload["comparison"]["total"]
        self.assertEqual(total["periodLabel"], "last month")

    def test_rolling_range_names_the_actual_comparison(self):
        for mode, label in (("previous_period", "previous 30 days"), ("last_year", "last year")):
            with self.subTest(mode=mode):
                payload = self._overview(range_name="Last 30 Days", compare=mode).json()
                self.assertEqual(payload["comparison"]["total"]["periodLabel"], label)

    def test_overview_range_counts_inactive_days_and_both_endpoints(self):
        payload = self._overview(start_date="2024-03-01", end_date="2024-03-31").json()
        self.assertEqual(payload["range"]["days"], 31)

    def test_highest_rated_uses_when_the_score_was_given(self):
        watched_at = datetime(2024, 6, 10, 13, tzinfo=UTC)
        for title, score, scored_at in (
            ("Scored outside the range", 10, datetime(2025, 1, 1, tzinfo=UTC)),
            ("Scored in the range", 8, watched_at),
        ):
            item = Item.objects.create(
                media_id=title.replace(" ", "-"), title=title, source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value, runtime_minutes=90,
            )
            Movie.objects.create(user=self.user1, item=item, start_date=watched_at, end_date=watched_at,
                score=score, scored_at=scored_at)
        goals = self._overview().json()["highlightGoals"]["candidatesByType"]["movie"]
        rated = next(card for card in goals if card["key"] == "rated")
        self.assertEqual(rated["title"], "Scored in the range")

    def test_history_moments_are_ordered_separately_from_the_ranked_goals(self):
        played_at = datetime(2024, 6, 10, 13, tzinfo=UTC)
        highlights = {
            "first_play": {"title": "First title", "played_at": played_at},
            "last_play": {"title": "Last title", "played_at": played_at},
            "today_month": 6,
            "today_day": 10,
            "today_release": {"entry": {"title": "Release anniversary"}, "year": 2004},
            "today_personal": {"entry": {"title": "Play anniversary"}, "year": 2019},
        }
        with patch("api.fork_views_statistics.statistics_cache.get_statistics_data", return_value={
            "history_highlights": highlights,
            "movie_consumption": {"top_genres": [{"name": "Mystery", "minutes": 90}]},
        }):
            highlights = self._overview(compare="none").json()["highlightGoals"]
        self.assertEqual([card["key"] for card in highlights["all"]], ["genre"])
        cards = highlights["memories"]["all"]
        self.assertEqual([card["key"] for card in cards], [
            "first_play", "last_play", "today_release", "today_personal",
        ])
        self.assertIn("history_mode=release", cards[-2]["href"])
        self.assertNotIn("history_mode=release", cards[-1]["href"])
        self.assertTrue(all("month=6&day=10" in card["href"] for card in cards[-2:]))

    def test_board_game_highlight_ranks_by_time_with_plays_as_support(self):
        played_at = datetime(2024, 6, 10, 13, tzinfo=UTC)
        for title, runtime, plays in (("Quick Game", 10, 5), ("Long Game", 120, 1)):
            item = Item.objects.create(
                media_id=title.replace(" ", "-"), title=title, source=Sources.MANUAL.value,
                media_type=MediaTypes.BOARDGAME.value, runtime_minutes=runtime,
            )
            BoardGame.objects.create(
                user=self.user1, item=item, start_date=played_at, end_date=played_at,
                progress=plays,
            )
        payload = self._overview(compare="none").json()
        card = payload["highlightGoals"]["byType"]["boardgame"][0]
        self.assertEqual(card["title"], "Long Game")
        self.assertEqual(card["subtitle"], "1 play")
        self.assertEqual(payload["statistics"]["top_played"]["boardgame"][0]["play_count"], 5)

    def test_platform_cover_comes_from_a_played_game_on_the_winning_platform(self):
        played_at = datetime(2024, 6, 10, 13, tzinfo=UTC)
        for media_id, platform, minutes, image in (
            ("switch-winner", "Switch", 400, "https://example.com/switch.jpg"),
            ("pc-most-played", "PC", 270, ""),
            ("pc-with-artwork", "PC", 200, "https://example.com/pc.jpg"),
            ("switch-alternate", "Switch", 40, "https://example.com/switch-alternate.jpg"),
        ):
            item = Item.objects.create(
                media_id=media_id, title=media_id, source=Sources.MANUAL.value,
                media_type=MediaTypes.GAME.value, platforms=[platform], image=image,
            )
            Game.objects.create(
                user=self.user1, item=item, progress=minutes, start_date=played_at, end_date=played_at,
            )
        goals = self._overview(compare="none").json()["highlightGoals"]
        platform = next(card for card in goals["byType"]["game"] if card["key"] == "platform")
        self.assertEqual(platform["title"], "PC")
        self.assertEqual(platform["image"], "https://example.com/pc.jpg")
        self.assertIn("/game/pc-with-artwork/", platform["href"])
        medium = next(card for card in goals["all"] if card["key"] == "medium")
        self.assertEqual(medium["image"], "https://example.com/switch-alternate.jpg")

    def test_podcast_medium_uses_a_listened_show_with_a_cover(self):
        played_at = datetime(2024, 6, 10, 13, tzinfo=UTC)
        for show_id, minutes, image in (
            ("show-without-art", 90, ""),
            ("covered-show", 45, "https://example.com/podcast.jpg"),
        ):
            show = PodcastShow.objects.create(podcast_uuid=show_id, title=show_id, image=image)
            item = Item.objects.create(
                media_id=show_id, title=show_id, source=Sources.POCKETCASTS.value,
                media_type=MediaTypes.PODCAST.value, runtime_minutes=minutes,
            )
            Podcast.objects.create(
                user=self.user1, item=item, show=show, progress=minutes,
                start_date=played_at, end_date=played_at,
            )
        goals = self._overview(compare="none").json()["highlightGoals"]
        medium = goals["mediumByType"]["podcast"]
        self.assertEqual(medium["image"], "https://example.com/podcast.jpg")
        self.assertIn("/podcast/covered-show/", medium["href"])

    def test_media_type_gate_is_server_owned(self):
        """Available types are the enabled ones; selected is a subset."""
        gate = self._overview().json()["media_types"]
        self.assertTrue(gate["available"])
        self.assertTrue(set(gate["selected"]).issubset(set(gate["available"])))
        self.assertIn("range", self._overview().json())


class StatisticsPreferencesTests(FloppyApiTestCase):
    """GET/PATCH /statistics/preferences/."""

    def test_round_trip(self):
        """Saved choices read back."""
        response = self.call_api(
            "patch",
            "api_statistics_preferences",
            payload={
                "compare_mode": "last_year",
                "default_range": "Last 30 Days",
                "top_talent_sort_by": "time",
                "media_types": ["movie", "tv"],
            },
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        read = self.call_api("get", "api_statistics_preferences", headers=self.auth_headers).json()
        self.assertEqual(read["compare_mode"], "last_year")
        self.assertEqual(read["default_range"], "Last 30 Days")
        self.assertEqual(read["top_talent_sort_by"], "time")
        self.assertEqual(set(read["media_types"]["selected"]), {"movie", "tv"})
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.statistics_compare_mode, "last_year")

    def test_display_preferences_round_trip(self):
        """The statistics modal's choices save through the same endpoint."""
        response = self.call_api(
            "patch",
            "api_statistics_preferences",
            payload={
                "statistics_activity_view": "media_types",
                "statistics_activity_trend": "weekday",
                "duration_format": "long_units",
                "week_start_day": "sunday",
                "rating_scale": "5",
                "stats_split_tv_anime": True,
            },
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        read = response.json()
        self.assertEqual(read["statistics_activity_view"], "media_types")
        self.assertEqual(read["statistics_activity_trend"], "weekday")
        # Older app builds still read the retired name.
        self.assertEqual(read["activity_history_view"], "stacked")
        self.assertEqual(read["week_start_day"], "sunday")
        self.assertTrue(read["stats_split_tv_anime"])
        self.assertIn("rating_scale", read["display_choices"])
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.rating_scale, "5")
        bad = self.call_api(
            "patch",
            "api_statistics_preferences",
            payload={"week_start_day": "friday"},
            headers=self.auth_headers,
        )
        self.assertEqual(bad.status_code, HTTP.BAD_REQUEST)

    def test_non_string_choice_is_rejected(self):
        """A list or object value is a 400, not a server error."""
        for value in (["last_year"], {"a": 1}):
            response = self.call_api(
                "patch",
                "api_statistics_preferences",
                payload={"compare_mode": value},
                headers=self.auth_headers,
            )
            self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    def test_invalid_values_are_rejected(self):
        """Unknown choices return 400 and change nothing."""
        for payload in (
            {"compare_mode": "bogus"},
            {"default_range": "Next Week"},
            {"genre_sort_by": "titles"},
            {"media_types": ["movie", "bogus"]},
        ):
            response = self.call_api(
                "patch",
                "api_statistics_preferences",
                payload=payload,
                headers=self.auth_headers,
            )
            self.assertEqual(response.status_code, HTTP.BAD_REQUEST, payload)

    def test_preferences_are_per_user(self):
        """One account's change does not touch another's."""
        self.call_api(
            "patch",
            "api_statistics_preferences",
            payload={"compare_mode": "none"},
            headers=self.auth_headers,
        )
        other = self.call_api("get", "api_statistics_preferences", headers=self.auth_headers2).json()
        self.assertNotEqual(other["compare_mode"], "none")


class StatisticsTalentTests(FloppyApiTestCase):
    """GET /statistics/talent/ and POST /statistics/featured-person/."""

    def test_talent_returns_json_sections(self):
        """The fragment's JSON keys are present."""
        response = self.call_api(
            "get",
            "api_statistics_talent",
            params={"start_date": "2024-01-01", "end_date": "2024-12-31"},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        payload = response.json()
        self.assertIn("talent", payload)
        self.assertIn("featuredPerson", payload)

    def test_featured_person_requires_identity(self):
        """Missing person fields return 400."""
        response = self.call_api(
            "post",
            "api_statistics_featured_person",
            payload={},
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    def test_unknown_person_is_404(self):
        """A person with no plays in range returns 404."""
        response = self.call_api(
            "post",
            "api_statistics_featured_person",
            payload={
                "person_source": "tmdb",
                "person_id": "999999",
                "start_date": "2024-01-01",
                "end_date": "2024-12-31",
            },
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, HTTP.NOT_FOUND)
