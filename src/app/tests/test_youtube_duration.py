from datetime import datetime, timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from app.models import Item, MediaTypes, Movie, Sources, Video, VideoGameTag, VideoPlay
from app.play_duration import tracked_video_play_seconds
from app.services.youtube_duration import build_profile, reconcile_days
from integrations.imports.youtube_takeout import YouTubeTakeoutImporter


class YouTubeDurationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="youtube-viewer")
        self.start = timezone.make_aware(datetime(2026, 9, 10, 10))

    def play(self, name, runtime, offset=0, *, kind="", takeout=False, **fields):
        item = Item.objects.create(media_id=name, title=name, source=Sources.YOUTUBE,
                                  media_type=MediaTypes.VIDEO)
        video = Video.objects.create(user=self.user, item=item, length_seconds=runtime)
        if kind:
            VideoGameTag.objects.create(item=item, status="not_found", content_format=kind,
                                        checked_at=self.start)
        when = self.start + timedelta(seconds=offset)
        return VideoPlay.objects.create(
            video=video, external_id=f"youtube:{name}:{timezone.localtime(when).date()}",
            end_date=when, from_takeout=takeout, **fields,
        )

    def reconcile(self, *plays):
        return reconcile_days(self.user.pk, {timezone.localtime(p.end_date).date() for p in plays})

    def duration(self, play):
        play.refresh_from_db()
        return tracked_video_play_seconds(play)

    def test_precise_events_bound_livestream_and_keep_extended_documentary(self):
        first = self.play("short", 30, takeout=True, kind="short")
        stream = self.play("stream", 800 * 3600, 35, takeout=True, kind="live")
        regular = self.play("documentary", 6 * 3600, 125, takeout=True)
        last = self.play("next", 45, 125 + 6 * 3600 + 900, takeout=True)
        self.assertEqual(self.reconcile(first, stream, regular, last), 4)
        self.assertEqual([self.duration(p) for p in (first, stream, regular, last)],
                         [30, 90, 21600, 45])
        self.assertEqual(stream.duration_evidence, ["takeout_interval"])
        self.assertEqual(self.reconcile(first, stream, regular, last), 0)

    def test_reported_playback_start_bounds_an_earlier_uncertain_play(self):
        stream = self.play("live", 48 * 3600, takeout=True, kind="live")
        next_play = self.play(
            "next", 60, 3600, observed_started_at=self.start + timedelta(seconds=90),
        )
        self.reconcile(stream, next_play)
        self.assertEqual(self.duration(stream), 90)
        self.assertEqual(stream.duration_evidence, ["playback_interval"])

    def test_conflicting_sync_resume_position_is_preserved_but_does_not_define_watch_time(self):
        video = self.play("resume", 900, takeout=True, from_history_sync=True, progress=750)
        following = self.play("next", 120, 120, takeout=True)
        self.reconcile(video, following)
        self.assertEqual(self.duration(video), 120)
        self.assertEqual(video.progress, 750)
        self.assertEqual(video.duration_evidence, ["takeout_interval"])

    def test_observed_zero_and_overlap_have_priority_over_runtime(self):
        first = self.play("overlap", 1800, observed_seconds=3100, progress=99, takeout=True)
        zero = self.play("zero", 60, 30, observed_seconds=0, takeout=True)
        unknown = self.play("unknown", 0, 70)
        self.reconcile(first, zero, unknown)
        self.assertEqual([self.duration(p) for p in (first, zero, unknown)], [3100, 0, None])

    def test_date_only_can_learn_from_measured_durations_without_self_training(self):
        for number in range(8):
            self.play(f"measured-{number}", 24 * 3600, offset=-86400 * (number + 1),
                      observed_seconds=420, kind="live")
        stream = self.play("live", 48 * 3600, kind="live", from_history_sync=True)
        next_play = self.play("fake-timestamp", 0, offset=5, from_history_sync=True)
        original = build_profile(self.user.pk)
        self.reconcile(stream, next_play)
        self.assertEqual(self.duration(stream), 420)
        self.assertEqual(stream.duration_evidence, ["profile_duration"])
        self.assertEqual(build_profile(self.user.pk), original)

    def test_narrow_window_reserves_ordinary_plays(self):
        window = {"window_start": self.start, "window_end": self.start + timedelta(minutes=15)}
        regular = self.play("ordinary", 600, from_history_sync=True, **window)
        stream = self.play("stream", 24 * 3600, kind="live", from_history_sync=True, **window)
        self.reconcile(regular, stream)
        self.assertEqual([self.duration(p) for p in (regular, stream)], [600, 300])

    def test_large_gap_is_not_elapsed_time(self):
        stream = self.play("stream", 24 * 3600, takeout=True, kind="live")
        next_play = self.play("next", 30, 12 * 3600, takeout=True)
        self.reconcile(stream, next_play)
        self.assertIsNone(self.duration(stream))

    def test_takeout_preserves_repeated_source_events_without_restoring_deleted_plays(self):
        importer = YouTubeTakeoutImporter(BytesIO(), self.user)
        entry = {"id": "Zx32aBcDe11", "title": "Example", "channel": "Example"}
        times = [self.start, self.start + timedelta(minutes=5)]
        importer._import_video(entry, times)
        importer._import_video(entry, times)
        play = VideoPlay.objects.get()
        self.assertEqual(len(play.takeout_times), 2)
        play.delete()
        self.assertEqual(importer._import_video(entry, times), (0, 0))
        self.assertFalse(VideoPlay.objects.exists())

    def test_dated_tv_or_movie_start_can_reduce_an_uncertain_duration(self):
        stream = self.play("live", 48 * 3600, takeout=True, kind="live")
        next_video = self.play("next", 60, 4 * 3600, takeout=True)
        self.reconcile(stream, next_video)
        self.assertIsNone(self.duration(stream))
        item = Item.objects.create(source="tmdb", media_type="movie", media_id="5", title="Film")
        Movie.objects.bulk_create([Movie(
            user=self.user, item=item, start_date=self.start + timedelta(minutes=45),
            end_date=self.start + timedelta(hours=2), entry_source="jellyfin",
        )])
        self.reconcile(stream, next_video)
        self.assertEqual(self.duration(stream), 2700)
        self.assertEqual(stream.duration_evidence, ["other_video"])

    def test_outliers_share_daily_capacity_and_observed_plays_are_reserved(self):
        for number in range(8):
            self.play(f"past-{number}", 24 * 3600, offset=-86400 * (number + 1),
                      observed_seconds=1200, kind="live")
        known = self.play("confirmed", 600, observed_seconds=600)
        first = self.play("first", 48 * 3600, offset=10, kind="live")
        second = self.play("second", 24 * 3600, offset=20, kind="live")
        self.reconcile(known, first, second)
        self.assertEqual([self.duration(p) for p in (known, first, second)], [600, 300, 300])
        self.assertEqual(first.duration_evidence, ["profile_duration", "daily_profile"])
