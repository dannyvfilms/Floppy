import json
from datetime import UTC, date, datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase

from app.models import Item, MediaTypes, Movie, MoviePlay, Sources, Status
from app.statistics_day_builder import build_stats_for_day
from app.statistics_day_cache import _day_cache_key


def _day_payload(title_id, minutes, plays):
    return {
        "totals": {
            "minutes_by_type": {"movie": minutes},
            "plays_by_type": {"movie": plays},
        },
        "top_played": {
            "movie": {
                str(title_id): {
                    "item_id": title_id,
                    "media_id": title_id,
                    "minutes": minutes,
                    "plays": plays,
                    "episode_count": 0,
                    "duration_minutes": 0,
                    "channel": "",
                }
            }
        },
        "daily_reading_units": {},
        "music": {"tracks": {}},
        "podcast": {"shows": {}},
    }


class MediaStorySimulationCommandTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user(
            username="story-sim-user",
            password="secret123",
        )
        self.item = Item.objects.create(
            media_id="10191",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Story Film",
            image="https://example.com/story-film.jpg",
            release_datetime=datetime(2010, 1, 1, tzinfo=UTC),
        )
        for month, minutes in ((1, 300), (2, 300), (3, 300), (4, 900)):
            day = date(2026, month, 15)
            cache.set(
                _day_cache_key(self.user.id, day),
                _day_payload(self.item.id, minutes, 3 if minutes == 300 else 9),
            )

    def test_live_export_reads_cached_days_and_replays_without_a_user(self):
        with TemporaryDirectory() as directory:
            export_path = Path(directory) / "story.json"
            out = StringIO()
            err = StringIO()
            call_command(
                "simulate_media_story",
                user_id=self.user.id,
                start_date="2026-01-01",
                end_date="2026-04-30",
                scope="all",
                candidates=50,
                format="json",
                export=str(export_path),
                stdout=out,
                stderr=err,
            )
            report = json.loads(out.getvalue())
            self.assertEqual(report["scope"], "all")
            self.assertEqual(len(report["periods"]), 18)
            self.assertTrue(export_path.is_file())
            snapshot = json.loads(export_path.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["schema"], "floppy.media-story.snapshot")
            self.assertTrue(any(bucket["titles"] for bucket in snapshot["periodBuckets"]))
            replay_out = StringIO()
            call_command(
                "simulate_media_story",
                replay=str(export_path),
                scope="all",
                candidates=50,
                format="json",
                stdout=replay_out,
                stderr=StringIO(),
            )
            replay_report = json.loads(replay_out.getvalue())
            self.assertEqual(
                [row["headline"] for row in report["selected"]],
                [row["headline"] for row in replay_report["selected"]],
            )
            self.assertEqual(
                [row["cardSubtitle"] for row in report["selected"]],
                [row["cardSubtitle"] for row in replay_report["selected"]],
            )


class StatisticsIdentityAttributionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user(
            username="story-identity-user",
            password="secret123",
        )

    def test_same_title_original_and_remake_keep_distinct_day_and_trend_identities(self):
        played_at = datetime(2026, 8, 22, 20, 0, tzinfo=UTC)
        rows = []
        for media_id, runtime in (("10191", 98), ("1087192", 125)):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title="How to Train Your Dragon",
                image=f"https://example.com/{media_id}.jpg",
                runtime_minutes=runtime,
                genres=["Family"],
                release_datetime=datetime(
                    2010 if media_id == "10191" else 2025, 1, 1, tzinfo=UTC
                ),
            )
            movie = Movie.objects.create(
                user=self.user,
                item=item,
                status=Status.COMPLETED.value,
                end_date=played_at,
                progress=1,
            )
            MoviePlay.objects.create(movie=movie, end_date=played_at)
            rows.append((item, runtime))
        day = played_at.date()
        day_stats = build_stats_for_day(self.user.id, day)
        played = {
            entry["minutes"]: key
            for key, entry in day_stats["top_played"]["movie"].items()
        }
        self.assertEqual(set(day_stats["top_played"]["movie"]), {
            str(rows[0][0].id), str(rows[1][0].id),
        })
        self.assertEqual(
            {int(key): entry["minutes"] for key, entry in day_stats["top_played"]["movie"].items()},
            {rows[0][0].id: 98.0, rows[1][0].id: 125.0},
        )
        self.assertIn(98.0, played)
        self.assertIn(125.0, played)
