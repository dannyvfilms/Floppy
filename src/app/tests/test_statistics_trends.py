import json
import tempfile
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import SimpleTestCase

from app.statistics_trends import (
    TREND_CONFIG,
    TrendCollector,
    _base_score_terms,
    build_media_story,
    build_periods,
    export_media_story_snapshot,
    format_observation_text,
    playback_confirmed_share,
    refresh_media_story,
    replay_media_story_snapshot,
)

GENRES = {
    1: ["Crime", "Drama"],
    2: ["Crime", "Drama"],
    3: ["Crime", "Drama"],
    9: ["Drama"],
}


def _day_stats(entries, units=None):
    """A minimal day payload in the shape build_stats_for_day returns."""
    top_played = {}
    minutes_by_type = {}
    plays_by_type = {}
    for entry in entries:
        kind = entry["kind"]
        item_id = entry["item_id"]
        minutes = entry.get("minutes", 0)
        if kind in {"book", "comic", "manga"} or kind == "boardgame":
            timed = entry.get("duration_minutes", 0)
        else:
            timed = minutes
        minutes_by_type[kind] = minutes_by_type.get(kind, 0) + timed
        plays_by_type[kind] = plays_by_type.get(kind, 0) + entry.get("plays", 0)
        top_played.setdefault(kind, {})[str(item_id)] = {
            "item_id": item_id,
            "media_id": entry.get("media_id", item_id),
            "minutes": minutes,
            "plays": entry.get("plays", 1),
            "episode_count": entry.get("episode_count", 0),
            "duration_minutes": entry.get("duration_minutes", 0),
            "channel": entry.get("channel", ""),
        }
    payload = {
        "totals": {
            "minutes_by_type": minutes_by_type,
            "plays_by_type": plays_by_type,
        },
        "top_played": top_played,
        "daily_reading_units": units or {},
        "music": {"tracks": {}},
        "podcast": {"shows": {}},
    }
    return payload


def _music_day_stats(
    track_id, minutes, plays=20, title="Jazz Song", artist="Jazz Cats"
):
    payload = _day_stats([])
    payload["totals"]["minutes_by_type"] = {"music": minutes}
    payload["totals"]["plays_by_type"] = {"music": plays}
    payload["music"] = {
        "tracks": {
            str(track_id): {
                "id": track_id,
                "title": title,
                "minutes": minutes,
                "plays": plays,
                "artist": artist,
                "album": "Blue Notes",
                "album_image": "https://example.com/jazz.jpg",
                "album_id": 5,
                "album_artist_id": 6,
                "genres": ["Jazz"],
            }
        }
    }
    return payload


class MediaStoryCase(SimpleTestCase):
    def setUp(self):
        self.user = Mock()
        self.user.duration_format = "hours_minutes"
        self.keywords = {}
        self.studios = {}
        items = {}

        def item(
            item_id,
            title,
            kind="tv",
            genres=None,
            *,
            keywords=None,
            themes=None,
            platforms=None,
            release_year=2024,
            country="United States",
            languages=None,
        ):
            items[item_id] = {
                "id": item_id,
                "title": title,
                "source": "tmdb",
                "media_id": str(item_id),
                "image": f"https://example.com/{item_id}.jpg",
                "genres": genres if genres is not None else GENRES.get(item_id, []),
                "release_datetime": datetime(release_year, 1, 1, tzinfo=UTC),
                "country": country,
                "languages": languages or ["English"],
                "provider_keywords": list(keywords or []),
                "themes": list(themes or []),
                "platforms": list(platforms or []),
            }
            return item_id

        self.make_item = item
        patchers = [
            patch(
                "app.statistics_trends._read_metadata",
                side_effect=lambda user, ids: (
                    {
                        i: {
                            **items[i],
                            "provider_keywords": self.keywords.get(
                                i, items[i]["provider_keywords"]
                            ),
                        }
                        for i in ids
                        if i in items
                    },
                    {i: [] for i in ids},
                ),
            ),
            patch(
                "app.statistics_trends._read_studios",
                side_effect=lambda ids: {
                    item_id: list(self.studios.get(item_id, []))
                    for item_id in ids
                    if self.studios.get(item_id)
                },
            ),
            patch("app.statistics_trends._read_authors", return_value=({}, {})),
            patch(
                "app.statistics_trends.youtube_game_inference.associated_game_franchises",
                return_value={},
            ),
            patch("app.statistics_trends._read_video_playback", return_value={}),
            patch("app.statistics_trends._read_video_topics", return_value={}),
            patch("app.statistics_trends._read_podcast_shows", return_value={}),
            patch("app.statistics_trends._read_album_soundtracks", return_value=set()),
            patch("app.statistics_trends._read_album_years", return_value={}),
            patch("app.statistics_trends._read_artist_countries", return_value={}),
            patch("app.statistics_trends.attach_list_art", lambda days: None),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.items = items

    def _talking_animal_setup(self):
        for item_id in (1, 2, 3, 6, 7, 8, 9, 10):
            self.make_item(item_id, f"Family Film {item_id}", "movie", ["Family"])
        for item_id in (4, 5):
            self.make_item(item_id, f"Drama Film {item_id}", "movie", ["Drama"])
        for item_id in (6, 7, 8, 9, 10):
            self.keywords[item_id] = ["Talking Animals"]

    def collector(self, start, end, activity_by_month):
        periods = []
        cursor = date(start.year, start.month, 1)
        while cursor <= end:
            month_end = date(
                cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1
            ) - timedelta(days=1)
            clipped_start = max(cursor, start)
            clipped_end = min(month_end, end)
            periods.append(
                {
                    "id": f"{cursor.year:04d}-{cursor.month:02d}",
                    "granularity": "month",
                    "start": clipped_start,
                    "end": clipped_end,
                    "elapsed_days": (clipped_end - clipped_start).days + 1,
                    "index": len(periods),
                }
            )
            cursor = month_end + timedelta(days=1)
        collector = TrendCollector(periods)
        for month_start, entries in activity_by_month.items():
            if isinstance(entries, dict):
                collector.add_day(month_start, entries)
            else:
                units = {}
                for entry in entries:
                    if entry["kind"] in {"book", "comic", "manga"}:
                        units[entry["kind"]] = units.get(entry["kind"], 0) + entry.get(
                            "minutes", 0
                        )
                collector.add_day(month_start, _day_stats(entries, units))
        return collector

    def story(self, start, end, activity_by_month, diagnostics=False):
        """activity_by_month: {month_start_date: [entries] or payload}.

        Periods are built as calendar months directly: the chart only picks
        monthly bars on spans over about 36 weeks (covered by the bucket
        tests), and these scenarios are about discovery within months.
        """
        collector = self.collector(start, end, activity_by_month)
        return build_media_story(self.user, collector, diagnostics=diagnostics)

    def obs(self, story, period_id, scope="all"):
        return story["byScope"][scope][
            next(i for i, p in enumerate(story["periods"]) if p["id"] == period_id)
        ]


class PeriodBucketTests(SimpleTestCase):
    def test_short_range_uses_days(self):
        start, end = date(2026, 1, 1), date(2026, 1, 10)
        days = [start + timedelta(days=i) for i in range(10)]
        periods = build_periods(days, start, end)
        self.assertEqual(periods[0]["granularity"], "day")
        self.assertEqual(len(periods), 10)

    def test_ninety_days_uses_weeks_and_long_range_months(self):
        start, end = date(2026, 1, 1), date(2026, 3, 31)
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        self.assertEqual(build_periods(days, start, end)[0]["granularity"], "week")

        start, end = date(2025, 1, 1), date(2026, 2, 28)
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        periods = build_periods(days, start, end)
        self.assertEqual(periods[0]["granularity"], "month")
        self.assertEqual(len(periods), 14)
        self.assertEqual(len({p["id"] for p in periods}), 14)

    def test_partial_last_month_keeps_elapsed_days(self):
        start, end = date(2026, 1, 1), date(2026, 12, 8)
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        periods = build_periods(days, start, end)
        december = periods[-1]
        self.assertEqual(december["id"], "2026-12")
        self.assertEqual(december["elapsed_days"], 8)


class MediaStoryDiscoveryTests(MediaStoryCase):
    def test_dominant_channel_loses_to_new_game_then_wins_on_surge(self):
        for item_id, title in ((100, "Channel Video A"), (101, "Channel Video B")):
            self.make_item(item_id, title, "video", [])
        self.make_item(200, "New Game", "game", ["Action"])
        months = [date(2026, m, 1) for m in range(1, 6)]
        activity = {}
        for month in months:
            activity[month] = [
                {
                    "kind": "video",
                    "item_id": 100,
                    "minutes": 600,
                    "channel": "BigChannel",
                },
                {
                    "kind": "video",
                    "item_id": 101,
                    "minutes": 600,
                    "channel": "BigChannel",
                },
            ]
        activity[date(2026, 5, 1)] = [
            *activity[date(2026, 5, 1)],
            {"kind": "game", "item_id": 200, "minutes": 600},
        ]
        story = self.story(date(2026, 1, 1), date(2026, 5, 31), activity)
        may = self.obs(story, "2026-05")
        self.assertFalse(may["empty"])
        self.assertEqual(may["representative"]["title"], "New Game")

        # The same channel, surging, is eligible to win its own period.
        activity[date(2026, 5, 1)] = [
            {"kind": "video", "item_id": 100, "minutes": 2400, "channel": "BigChannel"},
            {"kind": "video", "item_id": 101, "minutes": 600, "channel": "BigChannel"},
        ]
        story = self.story(date(2026, 1, 1), date(2026, 5, 31), activity)
        may = self.obs(story, "2026-05")
        self.assertIn(may["subjectLabel"].casefold(), {"bigchannel", "channel video a"})
        self.assertEqual(may["representative"]["title"], "Channel Video A")

    def test_multi_title_genre_surge_wins(self):
        self.make_item(1, "Daredevil")
        self.make_item(2, "Reacher")
        self.make_item(3, "Breaking Bad")
        self.make_item(9, "Other Drama")
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 1, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 2, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 3, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 9, "minutes": 900, "episode_count": 15},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 1, "minutes": 360, "episode_count": 6},
            {"kind": "tv", "item_id": 2, "minutes": 360, "episode_count": 6},
            {"kind": "tv", "item_id": 3, "minutes": 360, "episode_count": 6},
            {"kind": "tv", "item_id": 9, "minutes": 300, "episode_count": 5},
        ]
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "genre")
        self.assertEqual(april["subjectLabel"].casefold(), "crime")
        self.assertGreaterEqual(len(april["contributors"]), 3)
        self.assertIn("led by", april["subtitle"].casefold())

    def test_cross_media_keyword_spans_movie_and_game(self):
        self.make_item(1, "Now You See It", "movie", ["Thriller"])
        self.make_item(5, "Heist Game", "game", ["Action"])
        self.keywords = {1: ["Heist"], 5: ["Heist"]}
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "movie", "item_id": 1, "minutes": 120},
                {"kind": "game", "item_id": 5, "minutes": 120},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "movie", "item_id": 1, "minutes": 480},
            {"kind": "game", "item_id": 5, "minutes": 480},
        ]
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)
        april = self.obs(story, "2026-04")
        self.assertEqual(set(april["mediaTypes"]), {"movie", "game"})
        self.assertEqual(april["dimension"], "provider_keyword")
        self.assertEqual(april["subjectLabel"].casefold(), "heist")

    def test_single_title_genre_gets_no_breadth_bonus(self):
        self.make_item(7, "Solo Stealth", "game", ["Stealth"])
        self.make_item(8, "Side Stealth", "game", ["Stealth"])
        activity = {
            date(2026, 1, 1): [{"kind": "game", "item_id": 7, "minutes": 100}],
            date(2026, 2, 1): [{"kind": "game", "item_id": 7, "minutes": 100}],
            date(2026, 3, 1): [{"kind": "game", "item_id": 7, "minutes": 100}],
            date(2026, 4, 1): [
                {"kind": "game", "item_id": 7, "minutes": 1000},
                {"kind": "game", "item_id": 8, "minutes": 20},
            ],
        }
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        april_candidates = story["diagnostics"]["periods"][3]["candidates"]
        stealth = next(
            c
            for c in april_candidates
            if c["dimension"] == "genre" and c["subject"].casefold() == "stealth"
        )
        self.assertLess(stealth["modifiers"]["breadth"], 0.15)

    def test_alternative_contributor_artwork_preserves_genre_observation(self):
        self.make_item(1, "Daredevil")
        self.make_item(2, "Reacher")
        self.make_item(3, "Breaking Bad")
        self.make_item(9, "Other Drama")
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 1, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 2, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 3, "minutes": 300, "episode_count": 5},
                {"kind": "tv", "item_id": 9, "minutes": 900, "episode_count": 15},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 1, "minutes": 600, "episode_count": 10},
            {"kind": "tv", "item_id": 2, "minutes": 600, "episode_count": 10},
            {"kind": "tv", "item_id": 3, "minutes": 600, "episode_count": 10},
        ]
        activity[date(2026, 5, 1)] = [
            {"kind": "tv", "item_id": 3, "minutes": 1800, "episode_count": 30},
        ]
        story = self.story(date(2026, 1, 1), date(2026, 5, 31), activity)
        april = self.obs(story, "2026-04")
        may = self.obs(story, "2026-05")
        self.assertEqual(april["subjectLabel"].casefold(), "crime")
        self.assertIn(april["representative"]["title"], {"Daredevil", "Reacher"})
        self.assertEqual(may["representative"]["title"], "Breaking Bad")

    def test_consecutive_repeat_yields_to_alternative(self):
        self.make_item(50, "GTA VI", "game", ["Action"])

        def month_payload(game_minutes, music_minutes):
            payload = _day_stats(
                [
                    {
                        "kind": "game",
                        "item_id": 50,
                        "minutes": game_minutes,
                        "plays": 40 if game_minutes > 1000 else 5,
                    }
                ]
            )
            payload["music"] = _music_day_stats(900, music_minutes)["music"]
            payload["totals"] = {
                "minutes_by_type": {"game": game_minutes, "music": music_minutes},
                "plays_by_type": {
                    "game": 40 if game_minutes > 1000 else 5,
                    "music": 20,
                },
            }
            return payload

        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = month_payload(300, 30)
        activity[date(2026, 4, 1)] = month_payload(3000, 30)
        activity[date(2026, 5, 1)] = month_payload(3000, 600)
        story = self.story(date(2026, 1, 1), date(2026, 5, 31), activity)
        april = self.obs(story, "2026-04")
        may = self.obs(story, "2026-05")
        self.assertEqual(april["representative"]["title"], "GTA VI")
        self.assertNotEqual(may["representative"]["title"], "GTA VI")
        self.assertIn("music", may["mediaTypes"])

    def test_share_shift_wins_despite_lower_absolute_amount(self):
        self.make_item(1, "Crime Show")
        self.make_item(9, "Drama Show")
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5},
                {"kind": "tv", "item_id": 9, "minutes": 900, "episode_count": 15},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 1, "minutes": 240, "episode_count": 4},
            {"kind": "tv", "item_id": 9, "minutes": 120, "episode_count": 2},
        ]
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)
        april = self.obs(story, "2026-04")
        self.assertFalse(april["empty"])
        self.assertLess(april["amount"]["minutes"], 300)
        self.assertGreater(april["baseline"]["share"], 0.6)
        self.assertGreater(april["baseline"]["baselineShare"], 0)

    def test_partial_period_baseline_uses_elapsed_days(self):
        self.make_item(1, "Steady Show", genres=["Drama"])
        activity = {}
        cursor = date(2026, 1, 1)
        for month in range(1, 12):
            minutes = 2400 if month == 11 else 300
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 1, "minutes": minutes, "episode_count": 5}
            ]
        activity[date(2026, 12, 1)] = [
            {"kind": "tv", "item_id": 1, "minutes": 800, "episode_count": 14}
        ]
        story = self.story(date(2026, 1, 1), date(2026, 12, 8), activity)
        december = self.obs(story, "2026-12")
        self.assertEqual(december["elapsedDays"], 8)
        self.assertIn(december["subjectLabel"], {"Steady Show", "Drama"})
        # Median other-month rate is about 300 min/month, scaled to 8 days.
        self.assertLess(december["baseline"]["medianAmount"], 150)

    def test_empty_period_and_near_zero_activity(self):
        self.make_item(1, "One Film", "movie", ["Drama"])
        activity = {
            date(2026, 1, 1): [{"kind": "movie", "item_id": 1, "minutes": 600}],
            date(2026, 3, 1): [{"kind": "movie", "item_id": 1, "minutes": 20}],
            date(2026, 4, 1): [{"kind": "movie", "item_id": 1, "minutes": 720}],
        }
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)
        february = self.obs(story, "2026-02")
        march = self.obs(story, "2026-03")
        self.assertTrue(february["empty"])
        self.assertIn("Nothing tracked", february["headline"])
        self.assertTrue(march["empty"])

    def test_multi_year_periods_have_distinct_labels(self):
        self.make_item(1, "Film", "movie", ["Drama"])
        activity = {
            date(2025, 1, 1): [{"kind": "movie", "item_id": 1, "minutes": 600}],
            date(2026, 1, 1): [{"kind": "movie", "item_id": 1, "minutes": 900}],
            date(2026, 2, 1): [{"kind": "movie", "item_id": 1, "minutes": 700}],
        }
        story = self.story(date(2025, 1, 1), date(2026, 2, 28), activity)
        labels = [p["label"] for p in story["periods"]]
        self.assertEqual(len(story["periods"]), 14)
        self.assertIn("2025", labels[0])
        self.assertIn("2026", labels[12])

    def test_missing_metadata_still_finds_title(self):
        self.make_item(4, "Mystery Film", "movie", [])
        activity = {
            date(2026, 1, 1): [{"kind": "movie", "item_id": 4, "minutes": 120}],
            date(2026, 2, 1): [{"kind": "movie", "item_id": 4, "minutes": 120}],
            date(2026, 3, 1): [{"kind": "movie", "item_id": 4, "minutes": 900}],
        }
        story = self.story(date(2026, 1, 1), date(2026, 3, 31), activity)
        march = self.obs(story, "2026-03")
        self.assertEqual(march["dimension"], "title")

    def test_media_scope_stays_within_its_medium(self):
        self.make_item(1, "Show A")
        self.make_item(5, "Big Game", "game", ["Action"])
        activity = {
            date(2026, 1, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5},
                {"kind": "game", "item_id": 5, "minutes": 300},
            ],
            date(2026, 2, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5},
                {"kind": "game", "item_id": 5, "minutes": 300},
            ],
            date(2026, 3, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5},
                {"kind": "game", "item_id": 5, "minutes": 1500},
            ],
        }
        story = self.story(date(2026, 1, 1), date(2026, 3, 31), activity)
        self.assertIn("game", story["byScope"])
        march_game = self.obs(story, "2026-03", scope="game")
        self.assertEqual(march_game["mediaTypes"], ["game"])
        march_tv = self.obs(story, "2026-03", scope="tv")
        self.assertTrue(march_tv["empty"] or march_tv["mediaTypes"] == ["tv"])

    def test_deterministic_selection_and_text(self):
        self.make_item(1, "Show", "tv", ["Crime"])
        activity = {
            date(2026, 1, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}
            ],
            date(2026, 2, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}
            ],
            date(2026, 3, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 1200, "episode_count": 20}
            ],
        }
        first = self.story(date(2026, 1, 1), date(2026, 3, 31), activity)
        second = self.story(date(2026, 1, 1), date(2026, 3, 31), activity)

        def summary(s):
            return [
                (
                    o["periodId"],
                    o["family"],
                    o["subjectLabel"],
                    o["score"],
                    o["headline"],
                    o["subtitle"],
                )
                for o in s["byScope"]["all"]
            ]

        self.assertEqual(summary(first), summary(second))

    def test_reading_pages_use_count_units_not_minutes(self):
        self.make_item(20, "Big Book", "book", ["Fantasy"])
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {
                    "kind": "book",
                    "item_id": 20,
                    "minutes": 100,
                    "duration_minutes": 60,
                    "plays": 1,
                }
            ]
        activity[date(2026, 4, 1)] = [
            {
                "kind": "book",
                "item_id": 20,
                "minutes": 800,
                "duration_minutes": 120,
                "plays": 1,
            }
        ]
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)
        april = self.obs(story, "2026-04")
        self.assertFalse(april["empty"])
        self.assertEqual(april["amount"]["unit"], "pages")
        self.assertEqual(april["amount"]["amount"], 800)

    def test_youtube_fractional_minutes_are_collected(self):
        periods = build_periods([date(2026, 1, 1)], date(2026, 1, 1), date(2026, 1, 1))
        collector = TrendCollector(periods)
        collector.add_day(
            date(2026, 1, 1),
            _day_stats(
                [{"kind": "video", "item_id": 77, "minutes": 12.75, "channel": "Chan"}]
            ),
        )
        activity = collector.buckets[0]["titles"]["video:77"]
        self.assertEqual(activity["minutes"], 12.75)
        self.assertEqual(activity["channel"], "Chan")

    def test_representative_backdrop_comes_from_landscape(self):
        self.make_item(1, "Show", "tv", ["Crime"])
        activity = {
            date(2026, 1, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}
            ],
            date(2026, 2, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}
            ],
            date(2026, 3, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 1200, "episode_count": 20}
            ],
        }

        def attach(days):
            for day in days:
                for entry in day["entries"]:
                    entry["landscape"] = "https://example.com/wide.jpg"

        with patch("app.statistics_trends.attach_list_art", side_effect=attach):
            story = self.story(date(2026, 1, 1), date(2026, 3, 31), activity)
        march = self.obs(story, "2026-03")
        self.assertTrue(march["representative"]["landscape"].endswith("wide.jpg"))
        self.assertTrue(march["contributors"][0]["landscape"].endswith("wide.jpg"))
        self.assertTrue(march["artworkCandidates"][0]["landscape"].endswith("wide.jpg"))

    def test_snapshot_payload_is_dehydratable(self):
        from app.statistics_sync import dehydrate_payload

        self.make_item(1, "Show", "tv", ["Crime"])
        activity = {
            date(2026, 1, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}
            ],
            date(2026, 2, 1): [
                {"kind": "tv", "item_id": 1, "minutes": 900, "episode_count": 15}
            ],
        }
        story = self.story(date(2026, 1, 1), date(2026, 2, 28), activity)
        dehydrate_payload({"media_story": story})


def _talking_animals_months():
    """Baseline Family share 65%, April Family share 80% + five animal movies."""
    return {
        date(2026, 1, 1): [
            {"kind": "movie", "item_id": 1, "minutes": 325},
            {"kind": "movie", "item_id": 2, "minutes": 325},
            {"kind": "movie", "item_id": 3, "minutes": 325},
            {"kind": "movie", "item_id": 4, "minutes": 262},
            {"kind": "movie", "item_id": 5, "minutes": 263},
        ],
        date(2026, 2, 1): [
            {"kind": "movie", "item_id": 1, "minutes": 325},
            {"kind": "movie", "item_id": 2, "minutes": 325},
            {"kind": "movie", "item_id": 3, "minutes": 325},
            {"kind": "movie", "item_id": 4, "minutes": 262},
            {"kind": "movie", "item_id": 5, "minutes": 263},
        ],
        date(2026, 3, 1): [
            {"kind": "movie", "item_id": 1, "minutes": 325},
            {"kind": "movie", "item_id": 2, "minutes": 325},
            {"kind": "movie", "item_id": 3, "minutes": 325},
            {"kind": "movie", "item_id": 4, "minutes": 262},
            {"kind": "movie", "item_id": 5, "minutes": 263},
        ],
        date(2026, 4, 1): [
            {"kind": "movie", "item_id": 1, "minutes": 378},
            {"kind": "movie", "item_id": 2, "minutes": 378},
            {"kind": "movie", "item_id": 3, "minutes": 378},
            {"kind": "movie", "item_id": 4, "minutes": 204},
            {"kind": "movie", "item_id": 5, "minutes": 204},
            {"kind": "movie", "item_id": 6, "minutes": 102},
            {"kind": "movie", "item_id": 7, "minutes": 102},
            {"kind": "movie", "item_id": 8, "minutes": 102},
            {"kind": "movie", "item_id": 9, "minutes": 102},
            {"kind": "movie", "item_id": 10, "minutes": 102},
        ],
    }


class MediaStoryQualityTests(MediaStoryCase):
    def test_preference_shift_beats_simple_consumption_growth(self):
        self._talking_animal_setup()
        activity = _talking_animals_months()
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "provider_keyword")
        self.assertEqual(april["subjectLabel"].casefold(), "talking animals")
        candidates = story["diagnostics"]["periods"][3]["candidates"]
        family = next(
            candidate
            for candidate in candidates
            if candidate["dimension"] == "genre"
            and candidate["subject"].casefold() == "family"
        )
        animals = next(
            candidate
            for candidate in candidates
            if candidate["dimension"] == "provider_keyword"
            and candidate["subject"].casefold() == "talking animals"
        )
        self.assertGreater(animals["preferenceScore"], family["preferenceScore"])
        self.assertGreater(animals["score"], family["score"])
        # The preference-adjusted baseline uses April's movie consumption.
        self.assertGreater(animals["baseline"]["preference"]["expectedAmount"], -1)
        self.assertEqual(animals["baseline"]["preference"]["available"], True)
        self.assertIn("8h 30min", april["subtitle"])
        self.assertIn("5 movies", april["cardSubtitle"])

    def test_incidental_studio_loses_to_consumed_show(self):
        self.make_item(50, "Long Show", "tv", ["Drama"])
        self.make_item(51, "Tiny Show", "tv", ["Drama"])
        self.studios = {50: ["Obscure Studios"], 51: ["Obscure Studios"]}
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 50, "minutes": 300, "episode_count": 5},
                {"kind": "tv", "item_id": 51, "minutes": 20, "episode_count": 1},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 50, "minutes": 1800, "episode_count": 30},
            {"kind": "tv", "item_id": 51, "minutes": 20, "episode_count": 1},
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "title")
        self.assertEqual(april["subjectLabel"], "Long Show")
        studio = next(
            candidate
            for candidate in story["diagnostics"]["periods"][3]["candidates"]
            if candidate["dimension"] == "studio"
        )
        self.assertIsNotNone(studio["rejection"])
        self.assertIn(
            studio["rejection"],
            {"insufficient_independent_contributors", "insufficient_studio_evidence"},
        )

    def test_shared_stealth_theme_survives_preceding_title_and_reuses_artwork(self):
        self.make_item(60, "Agent Game", "game", [], themes=["Stealth"])
        self.make_item(61, "Hidden Blade Game", "game", [], themes=["Stealth"])
        self.make_item(62, "Racing Game", "game", [], themes=["Racing"])
        activity = {}
        for month in (1, 2, 3, 4, 5):
            activity[date(2026, month, 1)] = [
                {"kind": "game", "item_id": 60, "minutes": 80},
                {"kind": "game", "item_id": 62, "minutes": 220},
            ]
        activity[date(2026, 6, 1)] = [
            {"kind": "game", "item_id": 60, "minutes": 1200},
            {"kind": "game", "item_id": 62, "minutes": 100},
        ]
        activity[date(2026, 7, 1)] = [
            {"kind": "game", "item_id": 60, "minutes": 600},
            {"kind": "game", "item_id": 61, "minutes": 300},
            {"kind": "game", "item_id": 62, "minutes": 30},
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 7, 31), activity, diagnostics=True
        )
        june = self.obs(story, "2026-06")
        july = self.obs(story, "2026-07")
        self.assertEqual(june["representative"]["title"], "Agent Game")
        self.assertEqual(july["dimension"], "game_theme")
        self.assertEqual(july["subjectLabel"].casefold(), "stealth")
        self.assertEqual(set(july["mediaTypes"]), {"game"})
        self.assertIn("Accounted", july["subtitle"].title())
        self.assertIn("97%", july["subtitle"])
        self.assertIn("Agent Game", july["subtitle"])
        self.assertIn("Hidden Blade Game", july["subtitle"])
        self.assertEqual(july["representative"]["title"], "Hidden Blade Game")
        self.assertNotEqual(
            july["representative"]["key"], june["representative"]["key"]
        )

    def test_disguised_repetition_is_not_reintroduced_as_broad_themes(self):
        self.make_item(70, "Open World Game", "game", [], themes=["Sandbox", "Racing"])
        self.make_item(71, "Quiet Drama", "tv", ["Drama"])
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "game", "item_id": 70, "minutes": 120},
                {"kind": "tv", "item_id": 71, "minutes": 300, "episode_count": 5},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "game", "item_id": 70, "minutes": 3000},
            {"kind": "tv", "item_id": 71, "minutes": 120, "episode_count": 2},
        ]
        activity[date(2026, 5, 1)] = [
            {"kind": "game", "item_id": 70, "minutes": 3000},
            {"kind": "tv", "item_id": 71, "minutes": 1200, "episode_count": 20},
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 5, 31), activity, diagnostics=True
        )
        april = self.obs(story, "2026-04")
        may = self.obs(story, "2026-05")
        self.assertEqual(april["subjectLabel"], "Open World Game")
        self.assertNotEqual(may["dimension"], "game_theme")
        may_themes = [
            candidate
            for candidate in story["diagnostics"]["periods"][4]["candidates"]
            if candidate["dimension"] == "game_theme"
        ]
        self.assertTrue(may_themes)
        self.assertTrue(all(candidate["rejection"] for candidate in may_themes))

    def test_dimension_diversity_avoids_repeated_decades(self):
        for _month in (1, 2, 3):
            for offset in range(8):
                self.make_item(
                    100 + offset,
                    f"Older Film {offset}",
                    "movie",
                    ["Drama"],
                    release_year=1995,
                )
            for offset in range(2):
                self.make_item(
                    200 + offset,
                    f"Recent Film {offset}",
                    "movie",
                    ["Drama"],
                    release_year=2024,
                )
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                *[
                    {"kind": "movie", "item_id": 100 + offset, "minutes": 75}
                    for offset in range(8)
                ],
                *[
                    {"kind": "movie", "item_id": 200 + offset, "minutes": 300}
                    for offset in range(2)
                ],
            ]
        for month in (4, 5, 6, 7):
            for offset in range(3):
                item_id = 300 + month * 10 + offset
                self.make_item(
                    item_id,
                    f"Month {month} Theme {offset}",
                    "movie",
                    ["Drama"],
                    keywords=[f"Month {month} Theme"],
                    release_year=2024,
                )
            activity[date(2026, month, 1)] = [
                *[
                    {
                        "kind": "movie",
                        "item_id": 300 + month * 10 + offset,
                        "minutes": 600,
                    }
                    for offset in range(3)
                ],
                {"kind": "movie", "item_id": 200, "minutes": 600},
                {"kind": "movie", "item_id": 201, "minutes": 600},
            ]
        story = self.story(
            date(2026, 1, 1), date(2026, 7, 31), activity, diagnostics=True
        )
        selected = [self.obs(story, f"2026-{month:02d}") for month in (4, 5, 6, 7)]
        decades = [obs for obs in selected if obs["dimension"] == "decade"]
        self.assertLessEqual(len(decades), 1)
        self.assertEqual(
            len({(obs["dimension"], obs["subjectKey"]) for obs in selected}), 4
        )

    def test_record_copy_is_numerical_and_broad_dimensions_use_safe_wording(self):
        for offset in range(8):
            self.make_item(
                400 + offset,
                f"Old Film {offset}",
                "movie",
                ["Drama"],
                release_year=1995,
            )
        for offset in range(8):
            self.make_item(
                500 + offset,
                f"New Film {offset}",
                "movie",
                ["Drama"],
                release_year=2024,
            )
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "movie", "item_id": 400 + offset, "minutes": 225}
                for offset in range(8)
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "movie", "item_id": 500 + offset, "minutes": 225}
            for offset in range(8)
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "decade")
        self.assertNotIn("More time with", april["subtitle"])
        self.assertNotIn("Back to", april["headline"])
        self.assertNotIn("Takes Over", april["headline"])
        self.assertIn(
            "from the 2020s", (april["headline"] + " " + april["subtitle"]).casefold()
        )
        self.assertIn("2020s", april["cardTitle"])
        import re

        for observation in story["byScope"]["all"]:
            if observation["empty"]:
                continue
            self.assertRegex(observation["subtitle"], r"\d")
            self.assertTrue(observation["cardTitle"])
            self.assertTrue(observation["cardSubtitle"])
            self.assertRegex(observation["cardSubtitle"], r"\d")

    def test_diversity_copy_counts_distinct_titles_once(self):
        observation = {
            "empty": False,
            "periodId": "2026-04",
            "periodLabel": "April",
            "headlineTemplate": "diversity",
            "subtitleTemplate": "diversity",
            "cardTitleTemplate": "diversity_title",
            "cardSubtitleTemplate": "titles_only",
            "variables": {
                "periodLabel": "April",
                "periodUnit": "month",
                "periodUnitTitle": "Month",
                "subject": "",
                "dimension": "diversity",
                "scopeKind": None,
                "primaryKind": "movie",
                "mediaTypes": ["movie"],
                "mode": "count",
                "subjectSafe": False,
                "durationMinutes": 600,
                "count": 5,
                "unit": "titles",
                "sharePct": None,
                "baselineSharePct": None,
                "share": None,
                "baselineShare": None,
                "multiple": None,
                "titleCount": 5,
                "meaningfulTitleCount": 5,
                "mediaTypeCount": 1,
                "mediaTypeLabel": "Movie",
                "contributors": [],
                "inactiveDays": 0,
            },
        }
        format_observation_text(observation)
        self.assertEqual(observation["subtitle"], "5 distinct titles this month.")
        self.assertEqual(observation["cardSubtitle"], "5 movies")

    def test_same_title_remake_and_original_keep_separate_identities(self):
        self.make_item(600, "How to Train Your Dragon", "movie", ["Family"])
        self.make_item(700, "How to Train Your Dragon", "movie", ["Family"])
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "movie", "item_id": 600, "minutes": 300},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "movie", "item_id": 600, "minutes": 300},
            {"kind": "movie", "item_id": 700, "minutes": 600},
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        title_candidates = [
            candidate
            for candidate in story["diagnostics"]["periods"][3]["candidates"]
            if candidate["dimension"] == "title"
            and candidate["subject"] == "How to Train Your Dragon"
        ]
        self.assertEqual(
            {candidate["subjectKey"] for candidate in title_candidates},
            {"movie:600", "movie:700"},
        )
        amounts = {
            candidate["subjectKey"]: candidate["amount"]["amount"]
            for candidate in title_candidates
        }
        self.assertEqual(amounts, {"movie:600": 300.0, "movie:700": 600.0})
        april = self.obs(story, "2026-04")
        self.assertEqual(april["subjectKey"], "movie:700")
        self.assertEqual(
            [contributor["key"] for contributor in april["contributors"]],
            ["movie:700"],
        )

    def test_snapshot_export_replay_reproduces_outputs_and_accepts_overrides(self):
        self._talking_animal_setup()
        activity = _talking_animals_months()
        collector = self.collector(date(2026, 1, 1), date(2026, 4, 30), activity)
        snapshot = export_media_story_snapshot(self.user, collector)
        snapshot = json.loads(json.dumps(snapshot))
        direct = build_media_story(
            self.user,
            self.collector(date(2026, 1, 1), date(2026, 4, 30), activity),
            diagnostics=False,
            resolve_artwork=False,
        )
        replayed = replay_media_story_snapshot(snapshot, diagnostics=False)

        def comparable(story):
            return json.dumps(story["byScope"], sort_keys=True, default=str)

        self.assertEqual(comparable(direct), comparable(replayed))
        original_weight = TREND_CONFIG["dimension_weights"]["provider_keyword"]
        override = replay_media_story_snapshot(
            snapshot,
            diagnostics=True,
            config_overrides={"dimension_weights": {"provider_keyword": 0.1}},
        )
        changed_april = self.obs(override, "2026-04")
        self.assertLess(changed_april["score"], self.obs(replayed, "2026-04")["score"])
        self.assertEqual(
            TREND_CONFIG["dimension_weights"]["provider_keyword"], original_weight
        )
        candidates = override["diagnostics"]["periods"][3]["candidates"]
        self.assertGreaterEqual(len(candidates), 10)
        selected_obs = self.obs(override, "2026-04")
        selected_row = next(
            candidate
            for candidate in candidates
            if candidate["dimension"] == selected_obs["dimension"]
            and candidate["subjectKey"] == selected_obs["subjectKey"]
        )
        self.assertIn("selectionByScope", selected_row)
        self.assertTrue(selected_row["selectionByScope"]["all"]["selected"])
        self.assertTrue(
            any(
                candidate["baseline"]["preference"]["available"]
                for candidate in candidates
            )
        )

    def test_untimed_reading_music_podcast_and_youtube_inputs_remain_supported(self):
        self.make_item(800, "Page Turner", "book", ["Fantasy"])
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {
                    "kind": "book",
                    "item_id": 800,
                    "minutes": 100,
                    "duration_minutes": 0,
                    "plays": 1,
                }
            ]
        activity[date(2026, 4, 1)] = [
            {
                "kind": "book",
                "item_id": 800,
                "minutes": 800,
                "duration_minutes": 0,
                "plays": 1,
            }
        ]
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)
        april = self.obs(story, "2026-04")
        self.assertFalse(april["empty"])
        self.assertEqual(april["amount"]["unit"], "pages")
        self.assertIn("pages", april["subtitle"])
        self.assertIn("pages", april["cardSubtitle"])

        self.make_item(801, "Podcast Show", "podcast", [])
        podcast_activity = {}
        for month in (1, 2, 3):
            podcast_activity[date(2026, month, 1)] = {
                **_day_stats([]),
                "totals": {
                    "minutes_by_type": {"podcast": 60},
                    "plays_by_type": {"podcast": 2},
                },
                "podcast": {
                    "shows": {
                        "1": {
                            "show_id": 1,
                            "show": "Podcast Show",
                            "title": "Podcast Show",
                            "minutes": 60,
                            "plays": 2,
                            "image": "https://example.com/pod.jpg",
                        }
                    }
                },
            }
        podcast_activity[date(2026, 4, 1)] = {
            **_day_stats([]),
            "totals": {
                "minutes_by_type": {"podcast": 600},
                "plays_by_type": {"podcast": 12},
            },
            "podcast": {
                "shows": {
                    "1": {
                        "show_id": 1,
                        "show": "Podcast Show",
                        "title": "Podcast Show",
                        "minutes": 600,
                        "plays": 12,
                        "image": "https://example.com/pod.jpg",
                    }
                }
            },
        }
        podcast_story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), podcast_activity
        )
        podcast_april = self.obs(podcast_story, "2026-04")
        self.assertFalse(podcast_april["empty"])
        self.assertIn("podcast", podcast_april["mediaTypes"])
        self.assertEqual(podcast_april["subjectLabel"], "Podcast Show")

        self.make_item(77, "Clip", "video", [])
        video_activity = {}
        for month in (1, 2, 3):
            video_activity[date(2026, month, 1)] = [
                {"kind": "video", "item_id": 77, "minutes": 60.5, "channel": "Chan"}
            ]
        video_activity[date(2026, 4, 1)] = [
            {"kind": "video", "item_id": 77, "minutes": 480.75, "channel": "Chan"}
        ]
        video_story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), video_activity, diagnostics=True
        )
        video_obs = self.obs(video_story, "2026-04")
        self.assertFalse(video_obs["empty"])
        self.assertIn("video", video_obs["mediaTypes"])
        self.assertAlmostEqual(video_obs["amount"]["minutes"], 480.75)

    def test_refresh_relocalizes_card_fields_and_strips_diagnostics(self):
        self._talking_animal_setup()
        activity = _talking_animals_months()
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        self.assertIn("diagnostics", story)
        data = {"media_story": story}
        user = Mock()
        user.duration_format = "long_units"
        refresh_media_story(data, user)
        self.assertNotIn("diagnostics", story)
        april = data["media_story"]["byScope"]["all"][3]
        self.assertTrue(april["cardTitle"])
        self.assertTrue(april["cardSubtitle"])
        self.assertIn("min", april["subtitle"])
        # A cached observation re-formats from the stored template variables.
        april["headline"] = ""
        april["subtitle"] = ""
        format_observation_text(april, "hours_minutes")
        self.assertTrue(april["headline"])
        self.assertTrue(april["subtitle"])


class MediaStorySimulationToolingTests(MediaStoryCase):
    def _snapshot_file(self, directory, snapshot):
        path = Path(directory) / "media-story-snapshot.json"
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        return path

    def test_export_snapshot_contains_scoring_inputs_and_replay_command_works_offline(self):
        self._talking_animal_setup()
        activity = _talking_animals_months()
        collector = self.collector(date(2026, 1, 1), date(2026, 4, 30), activity)
        snapshot = export_media_story_snapshot(self.user, collector)
        self.assertEqual(snapshot["schema"], "floppy.media-story.snapshot")
        self.assertEqual(len(snapshot["periods"]), 4)
        self.assertIn("elapsedDays", snapshot["periods"][-1])
        self.assertIn("minutes_by_type", snapshot["periodBuckets"][3])
        self.assertTrue(snapshot["enriched"])
        first_row = next(iter(snapshot["enriched"].values()))
        self.assertIn("canonicalKey", first_row)
        self.assertTrue(snapshot["coverage"])
        self.assertIn("dimension_weights", snapshot["scoring"])
        self.assertEqual(snapshot["preferences"]["durationFormat"], "hours_minutes")
        with tempfile.TemporaryDirectory() as directory:
            path = self._snapshot_file(directory, snapshot)
            out = StringIO()
            err = StringIO()
            with patch(
                "app.management.commands.simulate_media_story.get_user_model",
                side_effect=AssertionError("replay must not read users"),
            ):
                call_command(
                    "simulate_media_story",
                    replay=str(path),
                    scope="all",
                    candidates=50,
                    format="json",
                    stdout=out,
                    stderr=err,
                )
            report = json.loads(out.getvalue())
            self.assertEqual(report["scope"], "all")
            self.assertEqual(len(report["periods"]), 4)
            april = next(
                row for row in report["selected"] if row["periodId"] == "2026-04"
            )
            self.assertEqual(april["cardTitle"], "Talking Animals")
            self.assertIn("8h 30min", april["cardSubtitle"])
            self.assertIn("8h 30min", april["subtitle"])
            self.assertTrue(april["headline"])
            self.assertTrue(april["representative"]["title"])
            candidates = report["diagnostics"]["periods"][3]["candidates"]
            self.assertGreaterEqual(len(candidates), 8)
            self.assertTrue(
                any(candidate["rejection"] for candidate in candidates)
            )
            self.assertTrue(
                any(
                    candidate["selectionByScope"].get("all", {}).get("selected")
                    for candidate in candidates
                )
            )
            second_out = StringIO()
            call_command(
                "simulate_media_story",
                replay=str(path),
                scope="all",
                candidates=50,
                format="json",
                stdout=second_out,
                stderr=StringIO(),
            )
            self.assertEqual(out.getvalue(), second_out.getvalue())

    def test_replay_command_accepts_scoring_overrides(self):
        self._talking_animal_setup()
        activity = _talking_animals_months()
        snapshot = export_media_story_snapshot(
            self.user,
            self.collector(date(2026, 1, 1), date(2026, 4, 30), activity),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = self._snapshot_file(directory, snapshot)
            out = StringIO()
            call_command(
                "simulate_media_story",
                replay=str(path),
                scope="all",
                config=json.dumps(
                    {"dimension_weights": {"provider_keyword": 0.1}}
                ),
                format="json",
                stdout=out,
                stderr=StringIO(),
            )
            report = json.loads(out.getvalue())
            animals = next(
                candidate
                for candidate in report["diagnostics"]["periods"][3]["candidates"]
                if candidate["dimension"] == "provider_keyword"
            )
            self.assertLess(animals["score"], self.obs(
                replay_media_story_snapshot(
                    snapshot,
                    diagnostics=False,
                    config_overrides={},
                ),
                "2026-04",
            )["score"])


def _music_tracks_payload(tracks):
    """Day payload with several music tracks: (id, title, minutes, plays, artist, album, genres)."""
    payload = _day_stats([])
    payload["totals"]["minutes_by_type"] = {
        "music": sum(track[2] for track in tracks)
    }
    payload["totals"]["plays_by_type"] = {"music": sum(track[3] for track in tracks)}
    payload["music"] = {
        "tracks": {
            str(track[0]): {
                "id": track[0],
                "title": track[1],
                "minutes": track[2],
                "plays": track[3],
                "artist": track[4],
                "album": track[5],
                "album_image": "https://example.com/album.jpg",
                # Optional trailing tuple items: explicit (album_id, artist_id).
                "album_id": track[7] if len(track) > 7 else 5,
                "album_artist_id": track[8] if len(track) > 8 else 6,
                "genres": list(track[6]),
            }
            for track in tracks
        }
    }
    return payload


class MediaStoryDiscoveryQualityTests(MediaStoryCase):
    def _period_index(self, story, period_id):
        return next(
            i for i, period in enumerate(story["periods"]) if period["id"] == period_id
        )

    def _find_candidate(
        self, story, period_id, dimension, subject=None, scope_kind="__any__"
    ):
        index = self._period_index(story, period_id)
        for candidate in story["diagnostics"]["periods"][index]["candidates"]:
            if candidate["dimension"] != dimension:
                continue
            if subject is not None and candidate["subject"].casefold() != subject.casefold():
                continue
            if scope_kind != "__any__" and candidate.get("scopeKind") != scope_kind:
                continue
            return candidate
        return None

    def test_broad_animation_qualifies_under_adaptive_share(self):
        self.make_item(900, "Baseline Drama", "tv", ["Drama"])
        for offset in range(25):
            self.make_item(
                1000 + offset, f"Animated Show {offset}", "tv", ["Animation"]
            )
        activity = {}
        for month in (1, 2, 3, 4):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 900, "minutes": 600, "episode_count": 10}
            ]
        activity[date(2026, 5, 1)] = [
            {
                "kind": "tv",
                "item_id": 1000 + offset,
                "minutes": 110 + (offset * 7) % 50,
                "episode_count": 2,
            }
            for offset in range(25)
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 5, 31), activity, diagnostics=True
        )
        animation = self._find_candidate(story, "2026-05", "genre", "Animation")
        self.assertIsNotNone(animation)
        self.assertIsNone(animation["rejection"])
        self.assertEqual(animation["contributorStats"]["count"], 25)
        self.assertEqual(animation["contributorStats"]["distinctContributorCount"], 25)
        self.assertAlmostEqual(
            animation["contributorStats"]["minimumShare"], 0.04, places=6
        )
        self.assertGreaterEqual(animation["contributorStats"]["meaningfulCount"], 8)
        self.assertLess(animation["contributorStats"]["topShare"], 0.4)
        may = self.obs(story, "2026-05")
        self.assertEqual(may["dimension"], "genre")
        self.assertEqual(may["subjectLabel"].casefold(), "animation")

    def test_soundtrack_short_tracks_qualify_as_album(self):
        surge_tracks = [
            (
                2000 + offset,
                f"Quest Track {offset}",
                (2, 3, 4, 5)[offset % 4],
                2,
                "Quest Composer",
                "Star Quest OST",
                ["Soundtrack"],
                5001,
                6001,
            )
            for offset in range(40)
        ]
        other_tracks = [
            (
                3000 + offset,
                f"Other Track {offset}",
                3,
                1,
                "Other Artist",
                "Other Record",
                ["Rock"],
                5002,
                6002,
            )
            for offset in range(20)
        ]
        activity = {
            date(2026, 1, 1): _music_tracks_payload(surge_tracks),
            date(2026, 2, 1): _music_tracks_payload(other_tracks),
            date(2026, 3, 1): _music_tracks_payload(other_tracks),
            date(2026, 4, 1): _music_tracks_payload(other_tracks),
        }
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        album = self._find_candidate(
            story, "2026-01", "album", "Star Quest OST", scope_kind="music"
        )
        self.assertIsNotNone(album)
        self.assertIsNone(album["rejection"])
        self.assertGreaterEqual(album["contributorStats"]["meaningfulCount"], 10)
        self.assertGreater(album["modifiers"]["independent_contribution"], 0.9)
        self.assertGreater(album["scoringFactors"]["independenceMultiplier"], 1.5)
        self.assertGreater(album["scoringFactors"]["mediaRelativeMultiplier"], 1.0)
        self.assertGreaterEqual(album["confidence"], 0.9)
        january = self.obs(story, "2026-01", scope="music")
        self.assertIn(january["dimension"], {"album", "artist", "genre"})
        self.assertIn("100%", january["subtitle"])
        self.assertIn("music", january["cardSubtitle"])

    def test_short_form_channel_count_surge_but_not_consistent_channel(self):
        for item_id in (1001, 1002):
            self.make_item(item_id, f"Steady Video {item_id}", "video", [])
        for item_id in (9001, 9002):
            self.make_item(item_id, f"Filler Video {item_id}", "video", [])
        for offset in range(60):
            self.make_item(2000 + offset, f"Surge Video {offset}", "video", [])
        filler_baseline = [
            {
                "kind": "video",
                "item_id": item_id,
                "minutes": 970,
                "plays": 1,
                "channel": "Filler Channel",
            }
            for item_id in (9001, 9002)
        ]
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                *[
                    {
                        "kind": "video",
                        "item_id": item_id,
                        "minutes": 30,
                        "plays": 1,
                        "channel": "Surge Channel",
                    }
                    for item_id in (1001, 1002)
                ],
                *filler_baseline,
            ]
        activity[date(2026, 4, 1)] = [
            {
                "kind": "video",
                "item_id": 2000 + offset,
                "minutes": (15, 25)[offset % 2],
                "plays": 1,
                "channel": "Surge Channel",
            }
            for offset in range(60)
        ] + [
            {
                "kind": "video",
                "item_id": item_id,
                "minutes": 450,
                "plays": 1,
                "channel": "Filler Channel",
            }
            for item_id in (9001, 9002)
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        april = self.obs(story, "2026-04", scope="video")
        self.assertEqual(april["dimension"], "channel")
        self.assertEqual(april["subjectLabel"], "Surge Channel")
        self.assertIn("57% of video", april["cardSubtitle"])
        channel = self._find_candidate(
            story, "2026-04", "channel", "Surge Channel", scope_kind="video"
        )
        self.assertIsNotNone(channel)
        self.assertGreaterEqual(channel["contributorStats"]["meaningfulCount"], 20)
        self.assertGreaterEqual(channel["activityCountSurprise"], 2.0)
        self.assertAlmostEqual(channel["activityCountMultiplier"], 1.25, places=4)

        # A channel consumed at the same rate every month earns no bonus.
        for month in (1, 2, 3, 4):
            for offset in range(30):
                self.make_item(
                    3000 + month * 100 + offset,
                    f"Steady Episode {month}-{offset}",
                    "video",
                    [],
                )
        steady_activity = {}
        for month in (1, 2, 3, 4):
            steady_activity[date(2026, month, 1)] = [
                {
                    "kind": "video",
                    "item_id": 3000 + month * 100 + offset,
                    "minutes": 2,
                    "plays": 1,
                    "channel": "Steady Channel",
                }
                for offset in range(30)
            ]
        steady = self.story(
            date(2026, 1, 1), date(2026, 4, 30), steady_activity, diagnostics=True
        )
        steady_channel = self._find_candidate(
            steady, "2026-04", "channel", "Steady Channel", scope_kind="video"
        )
        self.assertIsNotNone(steady_channel)
        self.assertLess(steady_channel["activityCountSurprise"], 0.5)
        self.assertLess(steady_channel["activityCountMultiplier"], 1.01)

    def test_shared_keyword_beats_media_type_surge(self):
        self._talking_animal_setup()
        story = self.story(
            date(2026, 1, 1),
            date(2026, 4, 30),
            _talking_animals_months(),
            diagnostics=True,
        )
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "provider_keyword")
        media_type = self._find_candidate(
            story, "2026-04", "media_type", scope_kind="movie"
        )
        self.assertIsNotNone(media_type)
        # A media type compared with itself has no concentration evidence.
        self.assertEqual(media_type["modifiers"]["concentration"], 0.0)
        self.assertAlmostEqual(
            media_type["scoringFactors"]["dimensionWeight"], 0.80, places=4
        )
        keyword = self._find_candidate(
            story, "2026-04", "provider_keyword", "Talking Animals"
        )
        self.assertGreater(keyword["score"], media_type["score"])

    def test_genre_spanning_three_series_beats_largest_title(self):
        self.make_item(1, "Crime Show A")
        self.make_item(2, "Crime Show B")
        self.make_item(3, "Crime Show C")
        self.make_item(9, "Other Drama")
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 1, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 2, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 3, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 9, "minutes": 900, "episode_count": 15},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 1, "minutes": 400, "episode_count": 7},
            {"kind": "tv", "item_id": 2, "minutes": 400, "episode_count": 7},
            {"kind": "tv", "item_id": 3, "minutes": 400, "episode_count": 7},
            {"kind": "tv", "item_id": 9, "minutes": 300, "episode_count": 5},
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "genre")
        self.assertEqual(april["subjectLabel"].casefold(), "crime")
        genre = self._find_candidate(story, "2026-04", "genre", "Crime")
        self.assertIsNone(genre["rejection"])
        self.assertAlmostEqual(
            genre["modifiers"]["independent_contribution"], 2 / 3, places=3
        )
        self.assertAlmostEqual(
            genre["scoringFactors"]["independenceMultiplier"],
            1 + 0.65 * (2 / 3),
            places=3,
        )
        title = self._find_candidate(story, "2026-04", "title", "Crime Show A")
        self.assertGreater(genre["score"], title["score"])
        self.assertAlmostEqual(
            title["scoringFactors"]["dimensionWeight"], 0.88, places=4
        )

    # The headline names the year once 2026 is over.
    @patch(
        "django.utils.timezone.now",
        new=lambda: datetime(2026, 5, 15, 12, 0, tzinfo=UTC),
    )
    def test_legitimate_title_binge_retains_significance(self):
        self.make_item(1, "The Last of Us")
        self.make_item(9, "Other Drama")
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 1, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 9, "minutes": 900, "episode_count": 15},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 1, "minutes": 1500, "episode_count": 25},
            {"kind": "tv", "item_id": 9, "minutes": 1600, "episode_count": 27},
        ]
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "title")
        self.assertEqual(april["subjectLabel"], "The Last of Us")
        self.assertEqual(april["headline"], "April: The Last of Us Binge")
        self.assertIn("25h", april["subtitle"])
        self.assertIn("48% of your television viewing", april["subtitle"])
        self.assertEqual(april["cardSubtitle"], "48% of TV viewing")

    def test_multiple_unrelated_genres_across_retrospective(self):
        activity = {}
        for month in range(1, 7):
            entries = []
            for offset in range(2):
                item_id = 5000 + month * 10 + offset
                self.make_item(
                    item_id,
                    f"Show {month}-{offset}",
                    "tv",
                    [f"Genre{month}"],
                )
                entries.append(
                    {
                        "kind": "tv",
                        "item_id": item_id,
                        "minutes": 400,
                        "episode_count": 7,
                    }
                )
            activity[date(2026, month, 1)] = entries
        story = self.story(
            date(2026, 1, 1), date(2026, 6, 30), activity, diagnostics=True
        )
        selected = [self.obs(story, f"2026-{month:02d}") for month in range(1, 7)]
        self.assertTrue(all(obs["dimension"] == "genre" for obs in selected))
        self.assertGreaterEqual(
            len({obs["subjectLabel"] for obs in selected}), 5
        )
        # The third genre month repeats the dimension with only the mild
        # informative penalty, unlike a repeated catalog classification.
        march = story["diagnostics"]["selectedByScope"]["all"][2]
        self.assertGreaterEqual(
            march["selectionFactors"]["dimensionRepeatPenalty"], 0.9
        )

    def test_negligible_contributors_do_not_bypass_dominance(self):
        self.make_item(6001, "Big Crime Show", "tv", ["Crime"])
        self.make_item(6002, "Other Drama", "tv", ["Drama"])
        for offset in range(50):
            self.make_item(
                6100 + offset, f"Tiny Crime {offset}", "tv", ["Crime"]
            )
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 6002, "minutes": 900, "episode_count": 15}
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 6001, "minutes": 2000, "episode_count": 35},
            *[
                {"kind": "tv", "item_id": 6100 + offset, "minutes": 5, "episode_count": 1}
                for offset in range(50)
            ],
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        genre = self._find_candidate(story, "2026-04", "genre", "Crime")
        self.assertIsNotNone(genre)
        self.assertIsNotNone(genre["rejection"])
        self.assertEqual(genre["contributorStats"]["meaningfulCount"], 1)
        self.assertNotEqual(self.obs(story, "2026-04")["dimension"], "genre")

    def test_mixed_media_genre_qualifies_each_contributor_by_its_kind(self):
        self.make_item(7001, "Crossover Show", "tv", ["Crossover"])
        self.make_item(7002, "Crossover Film", "movie", ["Crossover"])
        self.make_item(7003, "Crossover Game", "game", ["Crossover"])
        self.make_item(7004, "Filler Drama", "tv", ["Drama"])
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 7001, "minutes": 100, "episode_count": 2},
                {"kind": "movie", "item_id": 7002, "minutes": 100},
                {"kind": "game", "item_id": 7003, "minutes": 100},
                {"kind": "tv", "item_id": 7004, "minutes": 2000, "episode_count": 35},
            ]
        activity[date(2026, 4, 1)] = [
            {"kind": "tv", "item_id": 7001, "minutes": 600, "episode_count": 10},
            {"kind": "movie", "item_id": 7002, "minutes": 600},
            {"kind": "game", "item_id": 7003, "minutes": 600},
        ]
        story = self.story(
            date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True
        )
        genre = self._find_candidate(story, "2026-04", "genre", "Crossover")
        self.assertIsNotNone(genre)
        self.assertIsNone(genre["rejection"])
        self.assertEqual(genre["contributorStats"]["meaningfulCount"], 3)
        april = self.obs(story, "2026-04")
        self.assertEqual(april["dimension"], "genre")
        self.assertEqual(set(april["mediaTypes"]), {"tv", "movie", "game"})

    def test_sparse_history_zero_baseline_earns_no_relative_bonus(self):
        activity = {
            date(2026, 2, 1): _music_day_stats(
                900, 600, plays=100, title="Sparse Song", artist="Sparse Artist"
            )
        }
        story = self.story(
            date(2026, 1, 1), date(2026, 2, 28), activity, diagnostics=True
        )
        january = self.obs(story, "2026-01", scope="music")
        self.assertTrue(january["empty"])
        february = self.obs(story, "2026-02", scope="music")
        self.assertFalse(february["empty"])
        self.assertEqual(february["dimension"], "title")
        title = self._find_candidate(story, "2026-02", "title", "Sparse Song")
        self.assertIsNotNone(title)
        self.assertEqual(title["mediaTypicalHours"], 0.0)
        self.assertEqual(title["scoringFactors"]["mediaRelativeMultiplier"], 1.0)

    def test_focus_subject_matches_its_own_period(self):
        self.make_item(8001, "January Top", "tv", ["Drama"])
        self.make_item(8002, "April Top", "tv", ["Drama"])
        self.make_item(8003, "Filler Drama", "tv", ["Drama"])
        activity = {
            date(2026, 1, 1): [
                {"kind": "tv", "item_id": 8001, "minutes": 1000, "episode_count": 20},
                {"kind": "tv", "item_id": 8003, "minutes": 100, "episode_count": 2},
            ],
            date(2026, 2, 1): [
                {"kind": "tv", "item_id": 8003, "minutes": 600, "episode_count": 10}
            ],
            date(2026, 3, 1): [
                {"kind": "tv", "item_id": 8003, "minutes": 600, "episode_count": 10}
            ],
            date(2026, 4, 1): [
                {"kind": "tv", "item_id": 8002, "minutes": 1200, "episode_count": 20},
                {"kind": "tv", "item_id": 8003, "minutes": 100, "episode_count": 2},
            ],
        }
        collector = self.collector(date(2026, 1, 1), date(2026, 4, 30), activity)
        story = build_media_story(
            self.user,
            collector,
            diagnostics=True,
            resolve_artwork=False,
            config={"dimension_weights": {"focus": 50.0, "title": 0.01}},
        )
        january_focus = self._find_candidate(story, "2026-01", "focus")
        april_focus = self._find_candidate(story, "2026-04", "focus")
        self.assertIsNotNone(january_focus)
        self.assertIsNotNone(april_focus)
        self.assertEqual(january_focus["subject"], "January Top")
        self.assertEqual(april_focus["subject"], "April Top")

    def test_headline_grammar_and_media_specific_denominator(self):
        observation = {
            "empty": False,
            "periodId": "2026-03",
            "periodLabel": "March",
            "headlineTemplate": "title_binge",
            "subtitleTemplate": "title_episodes_share",
            "cardTitleTemplate": "subject",
            "cardSubtitleTemplate": "share_scope",
            "variables": {
                "periodLabel": "March",
                "periodUnit": "month",
                "periodUnitTitle": "Month",
                "subject": "The Gilded Age",
                "dimension": "title",
                "scopeKind": "tv",
                "primaryKind": "tv",
                "mediaTypes": ["tv"],
                "mode": "timed",
                "subjectSafe": True,
                "durationMinutes": 1420,
                "count": 25,
                "unit": "episodes",
                "sharePct": 38,
                "baselineSharePct": 10,
                "share": 0.38,
                "baselineShare": 0.10,
                "multiple": None,
                "titleCount": 1,
                "meaningfulTitleCount": 0,
                "mediaTypeCount": 1,
                "mediaTypeLabel": "TV",
                "contributors": [],
                "inactiveDays": 0,
            },
        }
        format_observation_text(observation)
        self.assertEqual(observation["headline"], "March: The Gilded Age Binge")
        self.assertEqual(observation["cardSubtitle"], "38% of TV viewing")
        self.assertIn("television viewing", observation["subtitle"])

        # Creator surges lead with the distinct-content count evidence.
        creator = {
            "empty": False,
            "periodId": "2026-06",
            "periodLabel": "June",
            "headlineTemplate": "neutral_subject",
            "subtitleTemplate": "creator_count_led",
            "cardTitleTemplate": "subject",
            "cardSubtitleTemplate": "titles_duration",
            "variables": {
                "periodLabel": "June",
                "periodUnit": "month",
                "periodUnitTitle": "Month",
                "subject": "Surge Channel",
                "dimension": "channel",
                "scopeKind": "video",
                "primaryKind": "video",
                "mediaTypes": ["video"],
                "mode": "timed",
                "subjectSafe": True,
                "durationMinutes": 150,
                "count": 128,
                "unit": "plays",
                "sharePct": None,
                "baselineSharePct": None,
                "share": None,
                "baselineShare": None,
                "multiple": None,
                "titleCount": 127,
                "meaningfulTitleCount": 52,
                "mediaTypeCount": 1,
                "mediaTypeLabel": "Video",
                "contributors": [],
                "inactiveDays": 0,
            },
        }
        format_observation_text(creator)
        self.assertEqual(
            creator["subtitle"],
            "You spent 2h 30min on 127 videos from Surge Channel.",
        )
        self.assertEqual(creator["cardSubtitle"], "127 videos · 2h 30min")

class AnnualScoreTermsTests(SimpleTestCase):
    def test_year_uses_compressed_terms_and_other_buckets_do_not(self):
        config = TREND_CONFIG
        self.assertEqual(
            _base_score_terms({"granularity": "year"}, config),
            (0.5, 5.0, 3.0),
        )
        self.assertEqual(
            _base_score_terms({"granularity": "month"}, config),
            (1.0, config["smoothing_hours"], config["surprise_cap"]),
        )


class ReconciliationDiagnosticsTests(SimpleTestCase):
    def test_subset_larger_than_its_total_is_reported(self):
        from app.statistics_trends import _reconciliation_failures

        ok = {"amount": 5, "_relevant_amounts": [10], "key": "a"}
        bad = {"amount": 12, "_relevant_amounts": [10], "key": "b"}
        found = _reconciliation_failures([ok, bad], 0)
        self.assertEqual([row["key"] for row in found], ["b"])


class MediaStoryYearDevelopmentTests(MediaStoryCase):
    """A year's interest is named by how it built up, not only its total."""

    def _years(self, first, last):
        return [
            {
                "id": str(year),
                "granularity": "year",
                "start": date(year, 1, 1),
                "end": date(year, 12, 31),
                "elapsed_days": 365,
                "index": year - first,
            }
            for year in range(first, last + 1)
        ]

    def _story(self, activity):
        collector = TrendCollector(self._years(2021, 2024))
        for day, entries in sorted(activity.items()):
            collector.add_day(day, _day_stats(entries))
        return build_media_story(self.user, collector, diagnostics=True)

    def test_growing_genre_is_labelled_emerging_with_month_evidence(self):
        for item_id in range(1, 3):
            self.make_item(item_id, f"Drama {item_id}", "movie", ["Drama"])
        heists = range(10, 12)
        for item_id in heists:
            self.make_item(item_id, f"Heist {item_id}", "movie", ["Heist"])
        activity = {}
        for year in (2021, 2022, 2023, 2024):
            for month in range(1, 13):
                activity[date(year, month, 1)] = [
                    {"kind": "movie", "item_id": 1, "minutes": 1200},
                    {"kind": "movie", "item_id": 2, "minutes": 1200},
                ]
        for number, month in enumerate(range(3, 13)):
            day = date(2024, month, 5)
            activity[day] = activity[date(2024, month, 1)] + [
                {"kind": "movie", "item_id": item, "minutes": 30 + 10 * number}
                for item in heists
            ]

        story = self._story(activity)

        found = [
            row
            for row in story["diagnostics"]["periods"][3]["candidates"]
            if row["dimension"] == "genre" and row["subject"] == "Heist"
        ]
        self.assertTrue(found)
        self.assertEqual(found[0]["temporal"]["pattern"], "emerging")
        self.assertGreaterEqual(found[0]["temporal"]["activeMonths"], 6)


class MediaStoryRecurrenceTests(MediaStoryCase):
    """Seasonal and returning interests, from several years of months."""

    _years = MediaStoryYearDevelopmentTests._years
    _story = MediaStoryYearDevelopmentTests._story

    def _candidate(self, story, period, subject):
        found = [
            row
            for row in story["diagnostics"]["periods"][period]["candidates"]
            if row["dimension"] == "genre" and row["subject"] == subject
        ]
        self.assertTrue(found)
        return found[0]

    def test_a_genre_that_returns_each_winter_is_seasonal(self):
        self.make_item(1, "Drama", "movie", ["Drama"])
        self.make_item(10, "Holiday", "movie", ["Holiday"])
        activity = {}
        for year in (2021, 2022, 2023, 2024):
            for month in range(1, 13):
                activity[date(year, month, 1)] = [
                    {"kind": "movie", "item_id": 1, "minutes": 1200}
                ]
            for month in (12, 1, 2):
                activity[date(year, month, 10)] = [
                    {"kind": "movie", "item_id": 10, "minutes": 500}
                ]

        story = self._story(activity)

        self.assertEqual(
            self._candidate(story, 3, "Holiday")["temporal"]["pattern"], "seasonal"
        )

    def test_a_genre_back_after_unrecorded_years_is_not_returning(self):
        from app.statistics_trends import _classify_family

        candidate = {
            "period_index": 3,
            "dimension": "genre",
            "subject_key": "drama",
            "media_types": ["movie"],
            "_relevant_series": [100.0, 0.0, 0.0, 100.0],
        }
        periods = [{"elapsed_days": 365}] * 4

        _classify_family(candidate, periods, [50.0, 0.0, 0.0, 60.0])

        self.assertFalse(candidate["_returning"])

    def test_a_genre_back_after_recorded_quiet_years_is_returning(self):
        from app.statistics_trends import _classify_family

        candidate = {
            "period_index": 3,
            "dimension": "genre",
            "subject_key": "drama",
            "media_types": ["movie"],
            "_relevant_series": [100.0, 100.0, 100.0, 100.0],
        }
        periods = [{"elapsed_days": 365}] * 4

        _classify_family(candidate, periods, [50.0, 0.0, 0.0, 60.0])

        self.assertTrue(candidate["_returning"])

    def test_a_tiny_earlier_blip_is_not_a_meaningful_return(self):
        from app.statistics_trends import _classify_family

        candidate = {
            "period_index": 3,
            "dimension": "genre",
            "subject_key": "drama",
            "media_types": ["movie"],
            "_relevant_series": [100.0, 100.0, 100.0, 100.0],
        }
        periods = [{"elapsed_days": 365}] * 4

        _classify_family(candidate, periods, [1.0, 0.0, 0.0, 600.0])

        self.assertFalse(candidate["_returning"])


class MediaStoryRecordedHistoryTests(MediaStoryCase):
    """A thinly recorded period is a plain highlight, never a dominance claim."""

    def test_sparse_kinds_compares_titles_with_the_fullest_period(self):
        from app.statistics_trends import _sparse_kinds

        def bucket(count):
            return {
                "titles": {
                    f"game:{i}": {"kind": "game"} for i in range(count)
                }
            }

        sparse = _sparse_kinds([bucket(1), bucket(9), bucket(3), bucket(5)], TREND_CONFIG)

        self.assertEqual([bool(kinds) for kinds in sparse], [True, False, True, False])

    def test_single_game_in_a_thin_period_does_not_claim_all_gaming_time(self):
        self.make_item(1, "Super Mario 64", "game", ["Platform"])
        for item_id in range(2, 12):
            self.make_item(item_id, f"Game {item_id}", "game", ["Platform"])
        activity = {
            date(2026, 1, 1): [{"kind": "game", "item_id": 1, "minutes": 720}],
        }
        for month in (2, 3, 4):
            activity[date(2026, month, 1)] = [
                {"kind": "game", "item_id": item_id, "minutes": 300}
                for item_id in range(2, 12)
            ]

        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity)

        first = self.obs(story, "2026-01")
        self.assertNotIn("%", first["subtitle"])
        self.assertNotIn("Takes Over", first["headline"])
        self.assertIn("recorded", first["subtitle"])


class MediaStoryConceptTests(MediaStoryCase):
    """Differently worded provider labels of one concept count once and together."""

    def test_creators_with_different_wordings_form_one_subject_counted_once(self):
        wordings = {
            1: ["crypto", "Cryptocurrency"],
            2: ["Cryptocurrencies"],
            3: ["Digital currency", "crypto"],
        }
        for item_id, words in wordings.items():
            self.make_item(item_id, f"Crypto video {item_id}", "video", [], keywords=words)
        for item_id in range(10, 14):
            self.make_item(item_id, f"Other video {item_id}", "video", [], keywords=["cats"])
        activity = {}
        for month in range(1, 5):
            activity[date(2026, month, 1)] = [
                {"kind": "video", "item_id": item_id, "minutes": 300}
                for item_id in range(10, 14)
            ]
        activity[date(2026, 3, 1)] += [
            {"kind": "video", "item_id": item_id, "minutes": 600} for item_id in (1, 2, 3)
        ]

        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True)

        rows = [
            row
            for row in story["diagnostics"]["periods"][2]["candidates"]
            if row["dimension"] == "provider_keyword"
            and row["subject"] == "Cryptocurrency"
        ]
        self.assertTrue(rows)
        cross = max(rows, key=lambda row: row["amount"]["amount"])
        self.assertEqual(cross["amount"]["amount"], 1800)
        self.assertEqual(len(cross["contributors"]), 3)
        self.assertEqual(
            cross["concept"]["aliases"],
            ["Cryptocurrencies", "Cryptocurrency", "Digital currency", "crypto"],
        )
        # No unmerged spelling survives as a subject of its own.
        subjects = {
            row["subject"]
            for row in story["diagnostics"]["periods"][2]["candidates"]
            if row["dimension"] == "provider_keyword"
        }
        self.assertFalse(subjects & {"crypto", "cryptocurrencies", "digital currency"})


class MediaStoryFranchiseTests(MediaStoryCase):
    """Titles of one franchise or series form a shared interest across titles."""

    def test_franchise_titles_group_and_a_name_in_both_lists_counts_once(self):
        for item_id in (1, 2, 3):
            self.make_item(item_id, f"Zelda {item_id}", "game", ["Adventure"])
            self.items[item_id]["provider_franchise_ids"] = [{"id": "1", "name": "Zelda"}]
            self.items[item_id]["provider_collection_name"] = "zelda"
        for item_id in range(10, 15):
            self.make_item(item_id, f"Other {item_id}", "game", ["Adventure"])
        activity = {
            date(2026, month, 1): [
                {"kind": "game", "item_id": item_id, "minutes": 300}
                for item_id in range(10, 15)
            ]
            for month in range(1, 5)
        }
        activity[date(2026, 3, 1)] += [
            {"kind": "game", "item_id": item_id, "minutes": 600} for item_id in (1, 2, 3)
        ]

        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True)

        rows = [
            row
            for row in story["diagnostics"]["periods"][2]["candidates"]
            if row["dimension"] == "franchise" and row["subject"] == "Zelda"
        ]
        self.assertTrue(rows)
        self.assertEqual(max(r["amount"]["amount"] for r in rows), 1800)
        self.assertEqual(len(rows[0]["contributors"]), 3)


class PlaybackConfirmedShareTests(SimpleTestCase):
    def test_share_weights_each_video_by_its_minutes_and_how_it_was_timed(self):
        enriched = {
            "a": {"playback": {"observed": 1, "reported": 1, "estimated": 0}},
            "b": {"playback": {"observed": 0, "reported": 0, "estimated": 2}},
            "c": {},
        }

        share = playback_confirmed_share(
            [("a", 60.0), ("b", 60.0), ("c", 600.0)], enriched
        )

        self.assertEqual(share, 0.5)

    def test_no_video_plays_means_no_claim(self):
        self.assertIsNone(playback_confirmed_share([("c", 30.0)], {"c": {}}))
