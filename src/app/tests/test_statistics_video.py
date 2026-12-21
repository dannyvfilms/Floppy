import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from app.models import Item, MediaTypes, Sources, Status, Video, VideoGameTag, VideoPlay
from app.statistics_cache import get_statistics_data


class VideoStatisticsTests(TestCase):
    """Watched videos count toward Statistics, one play per watched day."""

    def setUp(self):
        # Day and range statistics live in the shared cache, keyed by user id;
        # SQLite reuses ids after rollback, so start every test empty.
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="viewer", password="password123"
        )

    def _video(self, media_id, length_seconds):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title=f"Video {media_id}",
        )
        return Video.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            length_seconds=length_seconds,
        )

    def test_plays_and_hours_are_counted(self):
        tz = timezone.get_current_timezone()
        day = datetime.datetime(2026, 9, 1, 12, 0, tzinfo=tz)
        short = self._video("short", 30 * 60)
        long = self._video("long", 90 * 60)
        short.upsert_play("youtube:short:2026-09-01", 30 * 60, end_date=day)
        long.upsert_play(
            "youtube:long:2026-09-02",
            90 * 60,
            end_date=day + datetime.timedelta(days=1),
        )

        data = get_statistics_data(self.user, start_date=None, end_date=None)

        video = data["video_consumption"]
        self.assertTrue(video["has_data"])
        self.assertEqual(
            data["hours_per_media_type"][MediaTypes.VIDEO.value], "2h 0min"
        )
        self.assertEqual(data["minutes_per_media_type"][MediaTypes.VIDEO.value], 120)

    def test_resume_position_bounds_a_finite_runtime_estimate(self):
        video = self._video("partial", 4 * 60 * 60)
        video.upsert_play("youtube:partial:2026-09-01", 45 * 60, end_date=timezone.now())

        data = get_statistics_data(self.user, start_date=None, end_date=None)

        self.assertEqual(data["minutes_per_media_type"][MediaTypes.VIDEO.value], 45)

    def test_reconciled_positions_refresh_history_and_statistics(self):
        from app.history_entry_builders import _build_video_play_entry
        from app.services.youtube_duration import reconcile_days
        from app.statistics_trends import _read_video_playback

        when = timezone.now()
        plays = []
        for name, runtime, position, old_seconds in (
            ("corridor", 1928, 1928, 460),
            ("element", 280, 280, 53),
            ("legal", 1801, 612, 482),
        ):
            video = self._video(name, runtime)
            plays.append(VideoPlay.objects.create(
                video=video, external_id=f"youtube:{name}:{timezone.localdate(when)}",
                end_date=when, progress=position, from_history_sync=True,
                estimated_seconds=old_seconds, duration_evidence=["profile_gap"],
            ))

        get_statistics_data(self.user, start_date=None, end_date=None)
        with self.captureOnCommitCallbacks(execute=True):
            reconcile_days(self.user.pk, {timezone.localdate(when)})
        for play, expected in zip(plays, (1928, 280, 612), strict=True):
            play.refresh_from_db()
            history = _build_video_play_entry(play)["video_history"]
            self.assertEqual(history["watch_seconds"], expected)
            self.assertEqual(history["resume_seconds"], expected)
            self.assertEqual(history["duration_evidence"], ["resume_position"])
            self.assertFalse(history["is_estimate"])
        playback = _read_video_playback(self.user.pk, [play.video.item_id for play in plays])
        for play in plays:
            self.assertEqual(playback[play.video.item_id], {"observed": 0, "reported": 1, "estimated": 0})
        data = get_statistics_data(self.user, start_date=None, end_date=None)
        self.assertEqual(data["minutes_per_media_type"][MediaTypes.VIDEO.value], 47)

    def test_capped_positions_remain_estimates(self):
        from app.history_entry_builders import _build_video_play_entry
        from app.statistics_trends import _read_video_playback

        video = self._video("capped", 600)
        play = VideoPlay.objects.create(
            video=video, external_id="youtube:capped", end_date=timezone.now(),
            progress=500, estimated_seconds=300,
            duration_evidence=["resume_position", "history_order_window"],
        )
        self.assertTrue(_build_video_play_entry(play)["video_history"]["is_estimate"])
        self.assertEqual(
            _read_video_playback(self.user.pk, [video.item_id])[video.item_id],
            {"observed": 0, "reported": 0, "estimated": 1},
        )

    def test_measured_zero_is_not_a_missing_duration(self):
        from app.statistics_day_builder import build_stats_for_day

        when = timezone.now()
        measured = self._video("zero", 600)
        measured.upsert_play("zero", 0, end_date=when, observed_seconds=0)
        unknown = self._video("unknown", 0)
        unknown.upsert_play("unknown", 0, end_date=when)
        with self.assertLogs("app.statistics_day_builder", level="INFO") as logs:
            build_stats_for_day(self.user.pk, timezone.localdate(when), user=self.user)
        self.assertTrue(any("plays=2 missing_runtime=1" in line for line in logs.output))

    def test_no_videos_means_no_video_section(self):
        data = get_statistics_data(self.user, start_date=None, end_date=None)

        self.assertFalse(data["video_consumption"].get("has_data"))

    def test_rankings_combine_videos_by_channel_and_keep_time_and_plays(self):
        day = datetime.datetime(
            2026, 9, 1, 12, 0, tzinfo=timezone.get_current_timezone()
        )
        for name, duration in (("short", 1800), ("long", 5400)):
            video = self._video(name, duration)
            video.channel = "Example Channel"
            video.save(update_fields=["channel"])
            video.upsert_play(f"youtube:{name}:2026-09-01", duration, end_date=day)

        rankings = get_statistics_data(self.user, start_date=None, end_date=None)[
            "rankings"
        ]
        channel = rankings["content"]["video"][0]
        self.assertEqual(channel["title"], "Example Channel")
        self.assertEqual(channel["minutes"], 120)
        self.assertEqual(channel["count"], 2)
        self.assertEqual(rankings["totals"]["video"], 120)

    def test_rankings_use_fetched_runtimes_and_sort_channels_by_time(self):
        day = datetime.datetime(2026, 9, 1, 12, tzinfo=timezone.get_current_timezone())
        for name, channel, length, plays in (
            ("short", "Frequent", 60, 3),
            ("long", "Longer", 3600, 1),
        ):
            video = self._video(name, 0)
            video.channel = channel
            video.save(update_fields=["channel"])
            VideoGameTag.objects.create(
                item=video.item, status=VideoGameTag.Status.NOT_FOUND,
                runtime_seconds=length, checked_at=timezone.now(),
            )
            for index in range(plays):
                video.upsert_play(
                    f"youtube:{name}:{index}", 0,
                    end_date=day + datetime.timedelta(days=index),
                )
        rankings = get_statistics_data(self.user, start_date=None, end_date=None)["rankings"]
        rows = rankings["content"]["video"]
        self.assertEqual([(r["title"], r["minutes"], r["count"]) for r in rows],
                         [("Longer", 60, 1), ("Frequent", 3, 3)])
        self.assertEqual(rankings["totals"]["video"], 63)

    def test_new_runtime_marks_existing_play_days_dirty(self):
        from app.services import youtube_game

        day = datetime.datetime(2026, 9, 1, 12, tzinfo=timezone.get_current_timezone())
        video = self._video("HQp_b8VHtgI", 0)
        video.upsert_play("youtube:runtime:2026-09-01", 0, end_date=day)
        with patch("app.services.youtube_game.fetch_watch_page", return_value=({}, 600)), \
             patch("app.statistics_sync.mark_days") as mark_days:
            youtube_game.refresh_game_tag(video.item_id)
        mark_days.assert_called_once_with(
            self.user.pk, {day.strftime("%Y%m%d")}, reason="youtube_runtime"
        )

    def test_top_content_omits_unattributed_videos(self):
        day = datetime.datetime(
            2026, 9, 1, 12, 0, tzinfo=timezone.get_current_timezone()
        )
        ad = self._video("ad", 7200)
        ad.upsert_play("youtube:ad:2026-09-01", 7200, end_date=day)
        channel_video = self._video("channel", 1800)
        channel_video.channel = "Example Channel"
        channel_video.save(update_fields=["channel"])
        channel_video.upsert_play("youtube:channel:2026-09-01", 1800, end_date=day)

        rankings = get_statistics_data(self.user, start_date=None, end_date=None)[
            "rankings"
        ]
        self.assertEqual(
            [row["title"] for row in rankings["content"]["video"]], ["Example Channel"]
        )
        self.assertEqual(rankings["totals"]["video"], 150)

    def test_a_sub_minute_video_still_counts_as_a_play(self):
        tz = timezone.get_current_timezone()
        day = datetime.datetime(2026, 9, 1, 12, 0, tzinfo=tz)
        clip = self._video("clip", 45)
        clip.upsert_play("youtube:clip:2026-09-01", 45, end_date=day)

        data = get_statistics_data(self.user, start_date=None, end_date=None)

        self.assertTrue(data["video_consumption"]["has_data"])
        self.assertEqual(data["minutes_per_media_type"][MediaTypes.VIDEO.value], 0.75)
