import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import requests
from django.core.cache import cache
from django.test import TestCase

from app.models import TV, BasicMedia, Item, MediaTypes, Season, Sources, Status
from app.templatetags.app_tags import user_event_time
from events.calendar.helpers import date_parser
from events.calendar.tv import (
    get_episode_datetime,
    get_seasons_to_process,
    get_tvmaze_episode_map,
    get_tvmaze_response,
    process_season_episodes,
    process_tv,
    process_tv_seasons,
)
from events.models import Event
from events.tests.calendar.utils import CalendarFixturesMixin


class CalendarTVTests(CalendarFixturesMixin, TestCase):
    """Test TV calendar processing."""

    @patch("events.calendar.tv.tmdb.tv")
    @patch("events.calendar.tv.tmdb.tv_with_seasons")
    @patch("events.calendar.tv.get_tvmaze_episode_map")
    def test_process_tv_season(
        self,
        mock_get_tvmaze_episode_map,
        mock_tv_with_seasons,
        mock_tv,
    ):
        """Test processing for a TV season."""
        mock_tv.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episodes": [1, 2, 3]},
                    {"season_number": 2, "episodes": [1, 2]},
                    {"season_number": 3, "episodes": [1]},
                ],
            },
            "next_episode_season": 2,
        }

        mock_tv_with_seasons.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episode_count": 3},
                    {"season_number": 2, "episode_count": 2},
                    {"season_number": 3, "episode_count": 1},
                ],
            },
            "season/1": {
                "image": "http://example.com/season1.jpg",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "air_date": "2008-01-20"},
                    {"episode_number": 2, "air_date": "2008-01-27"},
                    {"episode_number": 3, "air_date": "2008-02-03"},
                ],
                "tvdb_id": "81189",
            },
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2009-01-20"},
                    {"episode_number": 2, "air_date": "2009-01-27"},
                ],
                "tvdb_id": "81189",
            },
            "season/3": {
                "image": "http://example.com/season3.jpg",
                "season_number": 3,
                "episodes": [
                    {"episode_number": 1, "air_date": "2010-01-20"},
                ],
                "tvdb_id": "81189",
            },
        }

        mock_get_tvmaze_episode_map.return_value = {
            "1_1": "2008-01-20T22:00:00+00:00",
            "1_2": "2008-01-27T22:00:00+00:00",
            "1_3": "2008-02-03T22:00:00+00:00",
        }

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        self.assertEqual(len(events_bulk), 6)
        self.assertEqual(events_bulk[0].item, self.season_item)
        self.assertEqual(events_bulk[0].content_number, 1)

        expected_date = datetime.datetime.fromisoformat("2008-01-20T22:00:00+00:00")
        self.assertEqual(events_bulk[0].datetime, expected_date)

    @patch("events.calendar.tv.get_tvmaze_episode_map")
    @patch("events.calendar.tv.tmdb.tv_with_seasons")
    def test_process_tv_seasons_reuses_season_item_from_shows_bucket(
        self,
        mock_tv_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """A season item already tracked in the show's grouped-anime bucket is reused."""
        Item.objects.filter(pk=self.tv_item.pk).update(
            library_media_type=MediaTypes.ANIME.value,
        )
        self.tv_item.refresh_from_db()
        mock_get_tvmaze_episode_map.return_value = {}

        tracked_season = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.ANIME.value,
            season_number=2,
            title="Breaking Bad Season 2",
            image="http://example.com/season2.jpg",
        )

        mock_tv_with_seasons.return_value = {
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2009-01-20"},
                ],
                "tvdb_id": "81189",
            },
        }

        events_bulk = []
        processed_season_items = process_tv_seasons(self.tv_item, [2], events_bulk)

        self.assertEqual(len(processed_season_items), 1)
        self.assertEqual(processed_season_items[0].pk, tracked_season.pk)
        self.assertEqual(
            Item.objects.filter(
                media_id="1396",
                media_type=MediaTypes.SEASON.value,
                season_number=2,
            ).count(),
            1,
        )

    @patch("events.calendar.tv.get_tvmaze_episode_map")
    @patch("events.calendar.tv.tmdb.tv_with_seasons")
    @patch("events.calendar.tv.tmdb.tv")
    def test_process_tv_reopens_completed_show_with_new_season_as_planning(
        self,
        mock_tv,
        mock_tv_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """Completed TV should reopen and create the discovered season as planning."""
        TV.objects.filter(item=self.tv_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Season.objects.filter(item=self.season_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=date_parser("2008-01-20"),
        )

        mock_tv.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episodes": [1]},
                    {"season_number": 2, "episodes": [1]},
                ],
            },
            "next_episode_season": 2,
        }
        mock_tv_with_seasons.return_value = {
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2030-01-20"},
                ],
                "tvdb_id": "81189",
            },
        }
        mock_get_tvmaze_episode_map.return_value = {}

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        season_two_item = Item.objects.get(
            media_id=self.tv_item.media_id,
            source=self.tv_item.source,
            media_type=self.season_item.media_type,
            season_number=2,
        )
        season_two = Season.objects.get(item=season_two_item, user=self.user)
        tv = TV.objects.get(item=self.tv_item, user=self.user)

        self.assertEqual(tv.status, Status.IN_PROGRESS.value)
        self.assertEqual(season_two.status, Status.PLANNING.value)
        self.assertEqual(len(events_bulk), 1)

    @patch("events.calendar.tv.get_tvmaze_episode_map")
    @patch("events.calendar.tv.tmdb.tv_with_seasons")
    @patch("events.calendar.tv.tmdb.tv")
    def test_process_tv_does_not_reopen_completed_show_with_only_past_seasons(
        self,
        mock_tv,
        mock_tv_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """Completed TV should NOT reopen when discovered seasons have only past events."""
        TV.objects.filter(item=self.tv_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )
        Season.objects.filter(item=self.season_item, user=self.user).update(
            status=Status.COMPLETED.value,
        )

        mock_tv.return_value = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episodes": [1]},
                    {"season_number": 2, "episodes": [1]},
                ],
            },
            "next_episode_season": 2,
        }
        mock_tv_with_seasons.return_value = {
            "season/2": {
                "image": "http://example.com/season2.jpg",
                "season_number": 2,
                "episodes": [
                    {"episode_number": 1, "air_date": "2020-01-20"},
                ],
                "tvdb_id": "81189",
            },
        }
        mock_get_tvmaze_episode_map.return_value = {}

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        tv = TV.objects.get(item=self.tv_item, user=self.user)
        self.assertEqual(tv.status, Status.COMPLETED.value)
        self.assertFalse(
            Season.objects.filter(
                item__season_number=2,
                user=self.user,
            ).exists(),
        )

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_episode_map(self, mock_api_request):
        """Test get_tvmaze_episode_map function."""
        cache.clear()

        mock_api_request.side_effect = [
            {"id": 12345},
            {
                "_embedded": {
                    "episodes": [
                        {
                            "season": 1,
                            "number": 1,
                            "airstamp": "2008-01-20T22:00:00+00:00",
                            "airtime": "22:00",
                        },
                        {
                            "season": 1,
                            "number": 2,
                            "airdate": "2008-01-27",
                            "airstamp": "2008-01-27T12:00:00+00:00",
                            "airtime": "",
                        },
                        {
                            "season": 1,
                            "number": 3,
                            "airstamp": "2008-02-03T00:00:00+00:00",
                            "airtime": "00:00",
                        },
                        {
                            "season": 2,
                            "number": 1,
                        },
                    ],
                },
            },
        ]

        result = get_tvmaze_episode_map("81189")

        self.assertEqual(len(result), 4)
        self.assertIn("1_1", result)
        self.assertIn("1_2", result)
        self.assertIn("1_3", result)
        self.assertIn("2_1", result)
        self.assertEqual(
            result["1_1"],
            {
                "airdate": "2008-01-20",
                "airstamp": "2008-01-20T22:00:00+00:00",
            },
        )
        self.assertEqual(result["1_2"], {"airdate": "2008-01-27"})
        self.assertEqual(
            result["1_3"],
            {
                "airdate": "2008-02-03",
                "airstamp": "2008-02-03T00:00:00+00:00",
            },
        )
        self.assertEqual(result["2_1"], {})

        cached_result = cache.get("tvmaze_map_v4_81189")
        self.assertEqual(cached_result, result)

        date_only_datetime = get_episode_datetime(
            {"air_date": "2008-01-27"},
            season_number=1,
            episode_number=2,
            tvmaze_map=result,
        )
        self.assertEqual(date_only_datetime, date_parser("2008-01-27"))
        self.assertEqual(
            user_event_time(
                Event(item=self.season_item, datetime=date_only_datetime),
                self.user,
            ),
            "",
        )

        self.assertEqual(
            get_episode_datetime(
                {"air_date": "2008-02-03"},
                season_number=1,
                episode_number=3,
                tvmaze_map=result,
            ),
            datetime.datetime.fromisoformat("2008-02-03T00:00:00+00:00"),
        )

        mock_api_request.reset_mock()
        get_tvmaze_episode_map("81189")
        mock_api_request.assert_not_called()

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_episode_map_lookup_failure(self, mock_api_request):
        """Test get_tvmaze_episode_map when lookup fails."""
        cache.clear()
        mock_api_request.return_value = None

        result = get_tvmaze_episode_map("invalid_id")

        self.assertEqual(result, {})
        mock_api_request.assert_called_once()

    def test_get_episode_datetime_falls_back_to_tmdb_air_date(self):
        """TMDB dates should be used when TVMaze has no timestamp."""
        result = get_episode_datetime(
            {"air_date": "2025-01-31"},
            season_number=1,
            episode_number=2,
            tvmaze_map={},
        )

        self.assertEqual(result, date_parser("2025-01-31"))

    def test_get_episode_datetime_prefers_tvmaze_air_date_without_time(self):
        """TVMaze's date should win when it has no precise time."""
        result = get_episode_datetime(
            {"air_date": "2026-07-23"},
            season_number=3,
            episode_number=4,
            tvmaze_map={"3_4": {"airdate": "2026-07-24"}},
        )

        self.assertEqual(result, date_parser("2026-07-24"))

    def test_get_episode_datetime_falls_back_for_mismatched_tvmaze_air_date(self):
        """A mismatched date-only TVMaze entry should not overwrite TMDB."""
        result = get_episode_datetime(
            {"air_date": "2026-07-23"},
            season_number=3,
            episode_number=4,
            tvmaze_map={"3_4": {"airdate": "2026-08-23"}},
        )

        self.assertEqual(result, date_parser("2026-07-23"))

    @patch("events.calendar.tv.get_tvmaze_episode_map")
    def test_process_season_episodes_translates_lupin_style_season_position(
        self,
        mock_get_tvmaze_episode_map,
    ):
        """TMDB split seasons should resolve the matching ordered TVMaze episode."""
        season_item = Item.objects.create(
            media_id=self.tv_item.media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title=self.tv_item.title,
            image=self.tv_item.image,
            season_number=3,
        )
        mock_get_tvmaze_episode_map.return_value = {
            **{
                f"{season_number}_{episode_number}": {}
                for season_number, episode_count in ((1, 5), (2, 5))
                for episode_number in range(1, episode_count + 1)
            },
            **{
                f"3_{episode_number}": (
                    {"airdate": "2026-10-22"} if episode_number == 1 else {}
                )
                for episode_number in range(1, 8)
            },
            "4_1": {"airdate": "2026-10-23"},
        }
        tv_metadata = {
            "related": {
                "seasons": [
                    {"season_number": 1, "episode_count": 10},
                    {"season_number": 2, "episode_count": 7},
                    {"season_number": 3, "episode_count": 8},
                ],
            },
        }
        events_bulk = []

        process_season_episodes(
            season_item,
            {
                "season_number": 3,
                "tvdb_id": "81189",
                "episodes": [
                    {"episode_number": 1, "air_date": "2026-10-23"},
                ],
            },
            events_bulk,
            tv_metadata=tv_metadata,
        )

        self.assertEqual(len(events_bulk), 1)
        self.assertEqual(events_bulk[0].datetime, date_parser("2026-10-23"))
        mock_get_tvmaze_episode_map.assert_called_once_with("81189")

    def test_get_episode_datetime_returns_placeholder_for_invalid_date(self):
        """Invalid or missing episode dates should produce a placeholder datetime."""
        result = get_episode_datetime(
            {"air_date": "not-a-date"},
            season_number=1,
            episode_number=2,
            tvmaze_map={},
        )

        self.assertEqual(result, datetime.datetime.min.replace(tzinfo=ZoneInfo("UTC")))

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_response_returns_empty_on_not_found(self, mock_api_request):
        """A 404 from the TVMaze lookup should be tolerated."""
        response = MagicMock()
        response.status_code = requests.codes.not_found
        response.text = "missing"
        mock_api_request.side_effect = requests.exceptions.HTTPError(response=response)

        self.assertEqual(get_tvmaze_response("999"), {})

    @patch("events.calendar.tv.tmdb.tv")
    def test_get_seasons_to_process_returns_empty_when_no_seasons(self, mock_tv):
        """TV metadata without seasons should short-circuit processing."""
        mock_tv.return_value = {"related": {"seasons": []}}

        self.assertEqual(get_seasons_to_process(self.tv_item), [])

    def test_get_seasons_to_process_skips_specials_from_prefetched_metadata(self):
        """Season 0 should never be scheduled for calendar release processing."""
        tv_metadata = {
            "related": {
                "seasons": [
                    {"season_number": 0},
                    {"season_number": 1},
                    {"season_number": 2},
                ],
            },
            "next_episode_season": None,
        }

        self.assertEqual(
            get_seasons_to_process(self.tv_item, tv_metadata=tv_metadata),
            [1, 2],
        )

    @patch("events.calendar.tv.get_seasons_to_process")
    def test_process_tv_returns_when_no_seasons_need_processing(
        self,
        mock_get_seasons_to_process,
    ):
        """process_tv should stop cleanly when there is nothing new to fetch."""
        mock_get_seasons_to_process.return_value = []

        events_bulk = []
        process_tv(self.tv_item, events_bulk)

        self.assertEqual(events_bulk, [])

    @patch("events.calendar.tv.process_tv_seasons")
    @patch("events.calendar.tv.get_seasons_to_process", return_value=[1])
    def test_process_tv_reads_current_provider_data(self, _seasons, _process):
        """A check drops the cached payloads so it cannot miss a new or dated season."""
        from app.providers import tmdb

        show_key = tmdb._tv_cache_key(self.tv_item.media_id)
        season_key = tmdb._season_cache_key(self.tv_item.media_id, 1)
        other_key = tmdb._tv_cache_key("not-this-show")
        for key in (show_key, season_key, other_key):
            cache.set(key, {"cached": True})

        self.assertTrue(process_tv(self.tv_item, []))

        self.assertIsNone(cache.get(show_key))
        self.assertIsNone(cache.get(season_key))
        self.assertIsNotNone(cache.get(other_key))

    @patch("events.calendar.tv.process_tv_seasons")
    @patch("events.calendar.tv.get_seasons_to_process", return_value=[1])
    def test_process_tv_keeps_cache_when_given_fresh_metadata(self, _seasons, _process):
        """The metadata backfill hands in a payload it just fetched; leave the cache."""
        from app.providers import tmdb

        show_key = tmdb._tv_cache_key(self.tv_item.media_id)
        cache.set(show_key, {"cached": True})

        process_tv(self.tv_item, [], tv_metadata={"related": {"seasons": []}})

        self.assertIsNotNone(cache.get(show_key))

    def test_season_eviction_keeps_the_show_payload_just_fetched(self):
        """TVDB's season keys include the series payload; a season-only eviction spares it."""
        from types import SimpleNamespace

        from app.metadata_utils import provider_metadata_cache_keys
        from events.calendar.tv import _evict_cached_metadata

        tvdb_item = SimpleNamespace(source=Sources.TVDB.value, media_id="81189")
        show_keys = provider_metadata_cache_keys(
            tvdb_item.source,
            MediaTypes.TV.value,
            tvdb_item.media_id,
        )
        season_keys = [
            key
            for key in provider_metadata_cache_keys(
                tvdb_item.source,
                MediaTypes.SEASON.value,
                tvdb_item.media_id,
                season_number=1,
            )
            if key not in show_keys
        ]
        self.assertTrue(season_keys)
        for key in show_keys + season_keys:
            cache.set(key, {"cached": True})

        _evict_cached_metadata(tvdb_item, [1], show=False)

        for key in show_keys:
            self.assertIsNotNone(cache.get(key))
        for key in season_keys:
            self.assertIsNone(cache.get(key))

    def test_process_season_episodes_logs_how_many_episodes_have_no_date(self):
        """The log shows whether the provider dated the season, for bug reports."""
        events_bulk = []
        with (
            patch("events.calendar.tv.get_tvmaze_episode_map", return_value={}),
            self.assertLogs("events.calendar.tv", level="INFO") as logs,
        ):
            process_season_episodes(
                self.season_item,
                {
                    "season_number": 1,
                    "episodes": [
                        {"episode_number": 1, "air_date": "2026-10-16"},
                        {"episode_number": 2, "air_date": None},
                    ],
                },
                events_bulk,
            )

        self.assertTrue(
            any("2 episodes from the provider, 1 without an air date" in line for line in logs.output),
            logs.output,
        )

    def _refresh_three_episode_season_with_two_listed(self, declared_count):
        """Store episodes 1-3, then refresh with a provider listing only 1-2.

        Returns whether the refresh reported a change, and episode 3's item.
        """
        from events.calendar.main import cleanup_invalid_events, save_events

        aired = datetime.datetime(2026, 1, 1, 21, tzinfo=datetime.UTC)
        for number in (1, 2, 3):
            Item.objects.create(
                media_id=self.season_item.media_id,
                source=self.season_item.source,
                media_type=MediaTypes.EPISODE.value,
                title=self.season_item.title,
                image="http://example.com/image.jpg",
                season_number=1,
                episode_number=number,
                release_datetime=aired,
            )
            Event.objects.create(
                item=self.season_item,
                content_number=number,
                datetime=aired,
            )

        events_bulk = []
        with patch("events.calendar.tv.get_tvmaze_episode_map", return_value={}):
            changed = process_season_episodes(
                self.season_item,
                {
                    "season_number": 1,
                    "episodes": [
                        {"episode_number": 1, "air_date": "2026-01-01"},
                        {"episode_number": 2, "air_date": "2026-01-01"},
                    ],
                },
                events_bulk,
                tv_metadata={
                    "related": {
                        "seasons": [
                            {"season_number": 1, "episode_count": declared_count},
                        ],
                    },
                },
            )
        save_events(events_bulk)
        cleanup_invalid_events(events_bulk)

        third = Item.objects.get(
            media_id=self.season_item.media_id,
            source=self.season_item.source,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=3,
        )
        return changed, third

    def test_episode_the_provider_removed_no_longer_counts_as_released(self):
        """A renumbered season must not keep counting the episode it lost.

        TMDB listed three episodes for a season, then dropped one and
        renumbered the rest. The calendar refresh deletes the event for the
        last number; the episode item must stop counting as released too,
        or the show reads 2/3 played when there are only two episodes.
        """
        changed, removed = self._refresh_three_episode_season_with_two_listed(
            declared_count=2,
        )

        self.assertTrue(changed)
        key = (self.season_item.media_id, self.season_item.source)
        breakdown = BasicMedia.objects.released_episode_breakdowns({key})
        self.assertEqual(breakdown[key], {1: 2})
        self.assertIsNone(removed.release_datetime)

    def test_truncated_episode_list_keeps_unlisted_air_dates(self):
        """A list shorter than the show's own season count is not a removal.

        The show still declares three episodes, so the missing one is a
        truncated or partial response; its air date must survive.
        """
        _changed, kept = self._refresh_three_episode_season_with_two_listed(
            declared_count=3,
        )

        self.assertIsNotNone(kept.release_datetime)

    def test_process_season_episodes_handles_missing_tvdb_and_episodes(self):
        """A season without TVDB data or episodes should not add events."""
        events_bulk = []
        process_season_episodes(
            self.season_item,
            {
                "season_number": 1,
                "episodes": [],
            },
            events_bulk,
        )

        self.assertEqual(events_bulk, [])

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_response_returns_empty_when_lookup_has_no_id(
        self,
        mock_api_request,
    ):
        """Lookup responses without a TVMaze id should return an empty mapping."""
        mock_api_request.return_value = {"name": "Breaking Bad"}

        self.assertEqual(get_tvmaze_response("81189"), {})

    @patch("events.calendar.tv.services.api_request")
    def test_get_tvmaze_response_returns_empty_when_episode_fetch_fails(
        self,
        mock_api_request,
    ):
        """Episode fetch errors after a successful lookup should be tolerated."""
        response = MagicMock()
        response.status_code = 500
        response.text = "boom"
        mock_api_request.side_effect = [
            {"id": 12345},
            requests.exceptions.HTTPError(response=response),
        ]

        self.assertEqual(get_tvmaze_response("81189"), {})

    def test_get_seasons_to_process_refreshes_seasons_with_future_events(self):
        """Seasons with future or unknown-date events should be reprocessed.

        Sources without TMDB's next_episode_season field (TVDB) rely on this
        to keep air dates current while a season is ongoing.
        """
        future_date = datetime.datetime.now(tz=ZoneInfo("UTC")) + datetime.timedelta(
            days=7,
        )
        Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=future_date,
        )
        tv_metadata = {
            "related": {
                "seasons": [{"season_number": 1}],
            },
        }

        self.assertEqual(
            get_seasons_to_process(self.tv_item, tv_metadata=tv_metadata),
            [1],
        )

    def test_get_seasons_to_process_skips_seasons_with_only_past_events(self):
        """Fully aired seasons without next_episode_season should stay untouched."""
        Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=date_parser("2008-01-20"),
        )
        tv_metadata = {
            "related": {
                "seasons": [{"season_number": 1}],
            },
        }

        self.assertEqual(
            get_seasons_to_process(self.tv_item, tv_metadata=tv_metadata),
            [],
        )

    def test_get_seasons_to_process_can_force_past_seasons(self):
        """Repair callers can explicitly refresh a season with past events."""
        Event.objects.create(
            item=self.season_item,
            content_number=1,
            datetime=date_parser("2008-01-20"),
        )
        tv_metadata = {
            "related": {
                "seasons": [
                    {"season_number": 1},
                    {"season_number": 2},
                ],
            },
            "next_episode_season": 2,
        }

        self.assertEqual(
            get_seasons_to_process(
                self.tv_item,
                tv_metadata=tv_metadata,
                force_seasons=[1],
            ),
            [1],
        )

    @patch("events.calendar.tv.get_tvmaze_episode_map")
    @patch("events.calendar.tv.tvdb.tv_with_seasons")
    @patch("events.calendar.tv.tvdb.tv")
    @patch("events.calendar.tv.tmdb.tv")
    def test_process_tv_tvdb_source_uses_tvdb_provider(
        self,
        mock_tmdb_tv,
        mock_tvdb_tv,
        mock_tvdb_tv_with_seasons,
        mock_get_tvmaze_episode_map,
    ):
        """TVDB-sourced shows should fetch metadata from the TVDB provider."""
        tvdb_tv_item = Item.objects.create(
            media_id="418666",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Witch Hat Atelier",
            image="http://example.com/witchhat.jpg",
        )
        TV.objects.create(
            item=tvdb_tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        mock_tvdb_tv.return_value = {
            "related": {
                "seasons": [{"season_number": 1, "episodes": [1, 2]}],
            },
        }
        mock_tvdb_tv_with_seasons.return_value = {
            "season/1": {
                "image": "http://example.com/witchhat-s1.jpg",
                "season_number": 1,
                "episodes": [
                    {"episode_number": 1, "air_date": "2026-04-06"},
                    {"episode_number": 2, "air_date": "2026-04-13"},
                ],
                "tvdb_id": "418666",
            },
        }
        mock_get_tvmaze_episode_map.return_value = {
            "1_1": "2026-04-06T14:00:00+00:00",
        }

        events_bulk = []
        process_tv(tvdb_tv_item, events_bulk)

        mock_tmdb_tv.assert_not_called()
        mock_tvdb_tv.assert_called_once_with("418666")
        mock_tvdb_tv_with_seasons.assert_called_once_with("418666", [1])
        mock_get_tvmaze_episode_map.assert_called_once_with("418666")

        self.assertEqual(len(events_bulk), 2)
        season_item = Item.objects.get(
            media_id="418666",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
        )
        self.assertEqual(events_bulk[0].item, season_item)
        self.assertEqual(
            events_bulk[0].datetime,
            datetime.datetime.fromisoformat("2026-04-06T14:00:00+00:00"),
        )
        self.assertEqual(
            events_bulk[1].datetime,
            date_parser("2026-04-13"),
        )
