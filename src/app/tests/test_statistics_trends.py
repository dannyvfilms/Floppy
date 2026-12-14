from datetime import UTC, date, datetime, timedelta
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from app.statistics_trends import (
    TrendCollector,
    build_media_story,
    build_periods,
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


def _music_day_stats(track_id, minutes, plays=20, title="Jazz Song", artist="Jazz Cats"):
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
        items = {}

        def item(item_id, title, kind="tv", genres=None):
            items[item_id] = {
                "id": item_id,
                "title": title,
                "source": "tmdb",
                "media_id": str(item_id),
                "image": f"https://example.com/{item_id}.jpg",
                "genres": genres if genres is not None else GENRES.get(item_id, []),
                "release_datetime": datetime(2024, 1, 1, tzinfo=UTC),
                "country": "United States",
                "languages": ["English"],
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
                            "provider_keywords": self.keywords.get(i, []),
                            "themes": [],
                            "platforms": [],
                        }
                        for i in ids
                        if i in items
                    },
                    {i: [] for i in ids},
                ),
            ),
            patch("app.statistics_trends._read_studios", return_value={}),
            patch("app.statistics_trends._read_authors", return_value=({}, {})),
            patch("app.statistics_trends._read_album_years", return_value={}),
            patch("app.statistics_trends._read_artist_countries", return_value={}),
            patch("app.statistics_trends.attach_list_art", lambda days: None),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.items = items

    def story(self, start, end, activity_by_month, diagnostics=False):
        """activity_by_month: {month_start_date: [entries] or payload}.

        Periods are built as calendar months directly: the chart only picks
        monthly bars on spans over about 36 weeks (covered by the bucket
        tests), and these scenarios are about discovery within months.
        """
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
                        units[entry["kind"]] = units.get(entry["kind"], 0) + entry.get("minutes", 0)
                collector.add_day(month_start, _day_stats(entries, units))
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
                {"kind": "video", "item_id": 100, "minutes": 600, "channel": "BigChannel"},
                {"kind": "video", "item_id": 101, "minutes": 600, "channel": "BigChannel"},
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
        self.assertIn(
            may["subjectLabel"].casefold(), {"bigchannel", "channel video a"}
        )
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
        story = self.story(date(2026, 1, 1), date(2026, 4, 30), activity, diagnostics=True)
        april_candidates = story["diagnostics"]["periods"][3]["candidates"]
        stealth = next(
            c for c in april_candidates
            if c["dimension"] == "genre" and c["subject"].casefold() == "stealth"
        )
        self.assertLess(stealth["modifiers"]["breadth"], 0.15)

    def test_alternative_contributor_artwork_preserves_genre_observation(self):
        self.make_item(1, "Daredevil")
        self.make_item(2, "Reacher")
        self.make_item(3, "Breaking Bad")
        activity = {}
        for month in (1, 2, 3):
            activity[date(2026, month, 1)] = [
                {"kind": "tv", "item_id": 1, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 2, "minutes": 60, "episode_count": 1},
                {"kind": "tv", "item_id": 3, "minutes": 300, "episode_count": 5},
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
            date(2026, 1, 1): [{"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}],
            date(2026, 2, 1): [{"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}],
            date(2026, 3, 1): [{"kind": "tv", "item_id": 1, "minutes": 1200, "episode_count": 20}],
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
            date(2026, 1, 1): [{"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}],
            date(2026, 2, 1): [{"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}],
            date(2026, 3, 1): [{"kind": "tv", "item_id": 1, "minutes": 1200, "episode_count": 20}],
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
            date(2026, 1, 1): [{"kind": "tv", "item_id": 1, "minutes": 300, "episode_count": 5}],
            date(2026, 2, 1): [{"kind": "tv", "item_id": 1, "minutes": 900, "episode_count": 15}],
        }
        story = self.story(date(2026, 1, 1), date(2026, 2, 28), activity)
        dehydrate_payload({"media_story": story})
