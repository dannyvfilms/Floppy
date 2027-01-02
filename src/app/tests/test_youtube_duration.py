import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from importlib import import_module
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.history_cache import history_day_key
from app.history_processor import attach_video_evidence, video_watches
from app.models import (
    BackfillReconcileState,
    Item,
    MediaTypes,
    Movie,
    Sources,
    Video,
    VideoGameTag,
    VideoPlay,
    YouTubePositionObservation,
)
from app.play_duration import tracked_video_play_seconds
from app.services import youtube_game
from app.services.youtube_duration import (
    _day,
    _progress_estimate,
    _share_budget,
    build_profile,
    reconcile_days,
)
from app.tasks_youtube_game import reconcile_youtube_watch_durations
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

    def test_position_changes_are_bounded_and_live_edges_are_not_playback(self):
        samples = [
            SimpleNamespace(percent=p, runtime_seconds=3600, video_format="regular",
                            observed_at=self.start + timedelta(minutes=15 * i))
            for i, p in enumerate((10, 35, 60, 100))
        ]
        self.assertEqual(_progress_estimate(samples, 3600), 3240)
        for sample in samples:
            sample.video_format = "live"
        self.assertIsNone(_progress_estimate(samples, 3600))

    def test_activity_history_sums_up_a_synced_video(self):
        """One line per play. The records each sync wrote are not repeated beside it."""
        play = self.play("history-samples", 300, kind="regular", from_history_sync=True,
                         estimated_seconds=195, duration_evidence=["position_change"])
        for minutes, percent in ((0, 15), (15, 40), (30, 65)):
            YouTubePositionObservation.objects.create(
                play=play, observed_at=self.start + timedelta(minutes=minutes),
                percent=percent, runtime_seconds=300, video_format="regular",
            )
        for progress in (45, 120, 195):
            play.video.progress = progress
            play.video.save()
        rated = play.video
        rated.score = 8
        rated.save()
        self.client.force_login(self.user)
        days = self.client.get("/api/v1/media/video/youtube/history-samples/activity-timeline/").json()["days"]
        watches = [watch for day in days for watch in day["watches"]]
        self.assertEqual([(w["seconds"], w["estimate"], w["reason"]) for w in watches],
                         [(195, True, "From progress between syncs")])
        self.assertEqual([p["value"] for p in watches[0]["positions"]], ["0:45 (15%)", "2:00 (40%)", "3:15 (65%)"])
        changes = [change for day in days for entry in day["entries"] for change in entry["changes"]]
        self.assertEqual(len(changes), 1)
        self.assertIn("8", changes[0])

    def test_watch_reason_fits_one_line(self):
        """The reason is a row's subtitle, so it says only what settled the time (C-ROW)."""
        from app.history_processor import _video_evidence_label

        for reason in (
            "position_change", "resume_position", "position_bound", "lowest_bar", "profile_duration",
            "profile_gap", "profile_completion", "nearby_shorts", "playback_interval", "takeout_interval",
            "history_order_window", "sync_window", "daily_profile", "other_video", "runtime", "short_cap",
        ):
            label = _video_evidence_label([reason])
            self.assertTrue(label, reason)
            self.assertLessEqual(len(label), 27, label)
        self.assertEqual(_video_evidence_label(["runtime", "sync_window"]), "Fits the time between syncs")
        self.assertEqual(_video_evidence_label(["unknown"]), "")

    def test_detail_sheet_gives_the_reason_for_each_watch_time(self):
        """The web detail page opens this sheet, not the older dialog."""
        play = self.play("sheet", 3600, progress=1800, history_day=self.start.date(), **self.sync_window())
        self.observe(play, (0, 20), (15, 50))
        self.reconcile(play)
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("activity_sessions_modal"),
            {"media_type": "video", "media_id": "sheet", "source": "youtube"},
        )
        self.assertContains(response, "From progress between syncs")
        self.assertContains(response, "12:00 (20%)")
        self.assertContains(response, "~30m")
        # It has no rating, so it shows no star either.
        self.assertNotContains(response, "text-yellow-400")

    def test_detail_sheet_keeps_another_viewers_plays_out(self):
        play = self.play("private", 60, kind="short", **self.sync_window())
        days = [{"entries": [{"media_type": "video", "instance_id": play.pk}]}]
        other = get_user_model().objects.create_user(username="someone-else")
        attach_video_evidence(days, other)
        self.assertNotIn("watch_evidence", days[0]["entries"][0])

    def test_unused_sync_window_does_not_become_watch_time(self):
        results = {1: (360, ["runtime"]), 2: (None, ["unknown"])}
        _share_budget(results, [1, 2], {2}, 900, "sync_window")
        self.assertEqual(results[2], (None, ["unknown"]))

    def test_live_visit_cannot_become_full_archive_from_metadata_alone(self):
        play = self.play("live-visit", 60000, kind="archive", from_history_sync=True, progress=60000)
        play._position_samples = [SimpleNamespace(video_format="live", percent=100, runtime_seconds=60000, observed_at=self.start)]
        from app.services.youtube_duration import estimate_day
        seconds, evidence = estimate_day([play], [play], [], {})[play.pk]
        self.assertIsNone(seconds)
        self.assertEqual(evidence, ["unknown"])

    def sync_window(self, minutes=0, width=15):
        end = self.start + timedelta(minutes=minutes)
        return {"window_start": end - timedelta(minutes=width), "window_end": end, "from_history_sync": True}

    def observe(self, play, *samples, kind="unknown", runtime=None):
        """Record ``(minutes after start, percent)`` positions."""
        for minutes, percent in samples:
            YouTubePositionObservation.objects.create(
                play=play, observed_at=self.start + timedelta(minutes=minutes), percent=percent,
                runtime_seconds=runtime or play.video.length_seconds, video_format=kind,
            )

    def shorts_run(self, runtime, gap, count=12):
        """Takeout Shorts started every ``gap`` seconds, two days earlier."""
        for i in range(count):
            self.play(f"run-{runtime}-{gap}-{i}", runtime, i * gap - 2 * 86400, kind="short", takeout=True)

    def test_short_nothing_timed_uses_its_length_up_to_a_cap(self):
        """YouTube never says how far a Short got, and long ones are often left early."""
        short = self.play("short", 58, kind="short", from_history_sync=True)
        long = self.play("long", 170, 60, kind="short", from_history_sync=True)
        self.reconcile(short, long)
        self.assertEqual([self.duration(short), self.duration(long)], [58, 90])
        self.assertEqual([short.duration_evidence, long.duration_evidence], [["runtime"], ["short_cap"]])

    def test_takeout_does_not_change_what_a_sync_counts(self):
        """Few viewers import Takeout, so an estimate may not lean on it."""
        before = self.play("before", 60, kind="short", from_history_sync=True)
        self.reconcile(before)
        without = self.duration(before)
        self.shorts_run(runtime=60, gap=15)
        cache.clear()
        self.reconcile(before)
        self.assertEqual(self.duration(before), without)

    def test_lowest_bar_is_a_glance_not_a_tenth_of_the_video(self):
        """YouTube shows no bar below 10%, however long the video is."""
        opened = self.play("opened", 4541, progress=454, from_history_sync=True)
        started = self.play("started", 4541, 7200, progress=1000, from_history_sync=True)
        replay = self.play("replay", 9000, 14400, kind="archive", progress=900, from_history_sync=True)
        self.reconcile(opened, started, replay)
        self.assertEqual([self.duration(p) for p in (opened, started, replay)], [45, 1000, 45])
        self.assertEqual(opened.duration_evidence, ["lowest_bar"])

    def test_short_waits_for_its_length_instead_of_guessing(self):
        self.shorts_run(runtime=30, gap=32)
        play = self.play("no-length", 0, from_history_sync=True)
        Item.objects.filter(pk=play.video.item_id).update(video_format="short")
        self.reconcile(play)
        self.assertIsNone(self.duration(play))

    def test_live_visit_synced_with_shorts_counts_as_a_swipe(self):
        """Order cannot place it: YouTube lists all of a day's Shorts first."""
        window = self.sync_window()
        observed = {"history_day": self.start.date(), "history_observed_at": self.start}
        for i in range(9):
            self.play(f"short-{i}", 30 + i, kind="short", history_order=i + 1, **window, **observed)
        live = self.play("live", 0, kind="live", history_order=24, **window, **observed)
        self.reconcile(live)
        self.assertEqual(self.duration(live), 34)
        self.assertEqual(live.duration_evidence, ["nearby_shorts"])

    def test_live_visit_among_long_videos_is_not_a_swipe(self):
        window = self.sync_window()
        self.play("long", 400, kind="regular", **window)
        live = self.play("live", 0, kind="live", **window)
        self.reconcile(live)
        self.assertIsNone(self.duration(live))

    def test_long_watch_does_not_take_the_shorts_time_from_its_first_window(self):
        window = self.sync_window()
        film = self.play("film", 4200, progress=4200, history_day=self.start.date(), **window)
        self.observe(film, (0, 10), (15, 32), (30, 53), (45, 75), (60, 96))
        short = self.play("short", 60, kind="short", **window)
        self.reconcile(film, short)
        self.assertEqual(self.duration(film), 4032)
        self.assertEqual(self.duration(short), 60)

    def test_long_watch_first_seen_before_samples_keeps_its_position(self):
        """A play synced before positions were kept must not shrink as it goes on."""
        play = self.play("upgrade-day", 3600, progress=3240, from_history_sync=True,
                         history_day=self.start.date())
        self.observe(play, (0, 83))
        self.reconcile(play)
        before = self.duration(play)
        self.observe(play, (15, 90))
        self.reconcile(play)
        self.assertGreaterEqual(self.duration(play), 3240)
        self.assertLessEqual(before, self.duration(play))

    def test_skipping_ahead_counts_no_more_than_the_time_that_passed(self):
        play = self.play("skipped", 3600, progress=3420, history_day=self.start.date(), **self.sync_window())
        self.observe(play, (0, 5), (15, 95))
        self.reconcile(play)
        self.assertEqual(self.duration(play), 180 + 900)

    def test_unexplained_first_position_in_short_sync_window_is_unknown(self):
        play = self.play("wan-show", 12098, progress=3750, history_day=self.start.date(),
                         **self.sync_window(width=15))
        play.window_start = self.start - timedelta(seconds=909)
        play.save(update_fields=["window_start"])
        self.observe(play, (0, 31))
        for _ in range(2):
            self.reconcile(play)
            self.assertIsNone(self.duration(play))
            self.assertIsNone(play.observed_seconds)
            self.assertEqual(play.progress, 3750)
            self.assertEqual(play.duration_evidence, ["unknown"])
        self.observe(play, (1, 32), (2, 32))
        self.reconcile(play)
        self.assertEqual(self.duration(play), 120)
        self.assertEqual(play.duration_evidence, ["position_change"])
        self.observe(play, (17, 40))
        self.reconcile(play)
        self.assertEqual(self.duration(play), 1088)

    def test_prior_day_position_is_subtracted_before_checking_the_window(self):
        self.assertEqual(self.two_days((25, 50), (85,), runtime=3600), 1260)

    def test_later_arriving_timed_neighbor_bounds_an_unknown_position(self):
        play = self.play("wan-show", 12098, progress=3750, history_day=self.start.date(),
                         **self.sync_window())
        self.observe(play, (0, 31))
        self.reconcile(play)
        self.assertIsNone(self.duration(play))
        play.observed_started_at = self.start
        play.save(update_fields=["observed_started_at"])
        following = self.play("following", 60, 120, takeout=True)
        self.reconcile(play, following)
        self.assertEqual(self.duration(play), 120)
        self.assertEqual(play.duration_evidence, ["playback_interval"])

    def test_duration_diagnostic_uses_the_same_position_evidence_as_reconciliation(self):
        play = self.play("wan-diagnostic", 12098, progress=3750, history_day=self.start.date(),
                         estimated_seconds=3750, duration_evidence=["resume_position"], **self.sync_window())
        other = self.play("measured", 600, observed_seconds=600)
        self.observe(play, (0, 31))
        output = StringIO()
        call_command("diagnose_youtube_durations", user_id=self.user.pk, play_id=[play.pk], stdout=output)
        report = json.loads(output.getvalue())["plays"][0]
        self.assertEqual(report["effective"], 3750)
        self.assertEqual(report["proposed"], [None, ["unknown"]])
        self.assertEqual(self.duration(play), 3750)  # Preview has no writes.
        self.assertEqual(sum(self.duration(p) for p in (play, other)), 4350)
        self.reconcile(play)
        self.assertIsNone(self.duration(play))
        watch = video_watches(VideoPlay.objects.filter(pk=play.pk), self.user)[0]
        self.assertIsNone(watch["seconds"])
        self.assertFalse(watch["estimate"])
        self.assertEqual(sum(self.duration(p) or 0 for p in (play, other)), 600)

    def test_replay_that_jumps_to_the_live_edge_earns_nothing_for_the_jump(self):
        play = self.play("edge", 59566, kind="archive", progress=59566,
                         history_day=self.start.date(), **self.sync_window())
        self.observe(play, (0, 1), (15, 100), kind="archive")
        self.reconcile(play)
        self.assertIsNone(self.duration(play))

    def test_replay_watched_after_a_live_visit_counts(self):
        play = self.play("replay", 4000, kind="archive", progress=3000,
                         history_day=self.start.date(), **self.sync_window())
        self.observe(play, (0, 100), kind="live")
        self.observe(play, (60, 10), (75, 30), (90, 50), (105, 75), kind="archive")
        self.reconcile(play)
        self.assertEqual(self.duration(play), 2600)

    def two_days(self, earlier, later, runtime=3600):
        first = self.play("two-days", runtime, -86400, progress=runtime * earlier[-1] // 100, from_history_sync=True,
                          history_day=self.start.date() - timedelta(days=1))
        self.observe(first, *[(i * 15 - 1440, p) for i, p in enumerate(earlier)])
        second = VideoPlay.objects.create(
            video=first.video, external_id="youtube:two-days:later", end_date=self.start,
            progress=runtime * later[-1] // 100, history_day=self.start.date(), **self.sync_window(),
        )
        self.observe(second, *[(i * 15, p) for i, p in enumerate(later)])
        self.reconcile(first, second)
        return self.duration(second)

    def test_continuing_on_a_later_day_counts_only_the_new_part(self):
        self.assertEqual(self.two_days((25, 50), (75,)), 900)
        self.assertEqual(VideoPlay.objects.count(), 2)

    def test_preview_the_day_before_does_not_reduce_a_full_watch(self):
        self.assertEqual(self.two_days((10,), (10, 59, 100), runtime=1531), 1531)

    def test_same_evidence_gives_the_same_estimate(self):
        play = self.play("stable", 3600, progress=1800, history_day=self.start.date(), **self.sync_window())
        self.observe(play, (0, 20), (15, 50))
        self.assertEqual(self.reconcile(play), 1)
        self.assertEqual(self.reconcile(play), 0)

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

    def test_recorded_positions_replace_profile_estimates_after_sync(self):
        completed = self.play(
            "completed", 1928, from_history_sync=True, progress=1928,
            estimated_seconds=460, duration_evidence=["profile_gap"],
            window_start=self.start, window_end=self.start + timedelta(minutes=15),
        )
        partial = self.play(
            "partial", 1801, from_history_sync=True, progress=612,
            estimated_seconds=482, duration_evidence=["profile_gap"],
        )
        self.assertEqual(self.reconcile(completed, partial), 2)
        self.assertEqual([self.duration(p) for p in (completed, partial)], [1928, 612])
        self.assertEqual(completed.duration_evidence, ["resume_position"])
        self.assertEqual(partial.duration_evidence, ["resume_position"])
        self.assertEqual(self.reconcile(completed, partial), 0)

    def test_reconciled_position_ignores_sync_window(self):
        play = self.play(
            "long", 1928, from_history_sync=True, progress=1928,
            window_start=self.start, window_end=self.start + timedelta(minutes=15),
        )
        self.reconcile(play)
        self.assertEqual(self.duration(play), 1928)
        self.assertEqual(play.duration_evidence, ["resume_position"])

    def test_short_livestream_replay_uses_its_position_but_a_long_one_does_not(self):
        partial = self.play("replay-partial", 1531, kind="archive", progress=153,
                            from_history_sync=True)
        full = self.play("replay-full", 1531, 3600, kind="archive", progress=1531,
                         from_history_sync=True)
        marathon = self.play("replay-marathon", 59566, 7200, kind="archive",
                             progress=59566, from_history_sync=True)
        self.reconcile(partial, full, marathon)
        self.assertEqual([self.duration(p) for p in (partial, full)], [45, 1531])
        self.assertEqual(full.duration_evidence, ["resume_position"])
        # Never credited as watched; with no viewing profile it is unknown.
        self.assertLess(self.duration(marathon) or 0, 600)
        self.assertNotIn("resume_position", marathon.duration_evidence)

    def test_short_replay_position_stops_at_a_later_media_server_play(self):
        replay = self.play("replay-bounded", 900, kind="archive", progress=900,
                           from_history_sync=True, observed_started_at=self.start)
        Movie.objects.create(
            item=Item.objects.create(media_id="m1", title="Movie", source=Sources.TMDB,
                                     media_type=MediaTypes.MOVIE),
            user=self.user, status="Completed", entry_source="jellyfin",
            start_date=self.start + timedelta(seconds=60),
            end_date=self.start + timedelta(seconds=3600),
        )
        self.reconcile(replay)
        self.assertEqual(self.duration(replay), 60)
        self.assertEqual(replay.duration_evidence, ["resume_position", "other_video"])

    def test_recorded_position_respects_anchored_history_order(self):
        observation = {
            "history_observed_at": self.start + timedelta(hours=2),
            "history_day": timezone.localtime(self.start).date(),
            "from_history_sync": True,
        }
        first = self.play("first", 60, history_order=3, observed_started_at=self.start,
                          observed_seconds=10, **observation)
        middle = self.play("middle", 1800, 60, progress=1000, history_order=2, **observation)
        last = self.play("last", 60, 120, history_order=1, observed_seconds=1,
                         observed_started_at=self.start + timedelta(seconds=120), **observation)
        self.reconcile(first, middle, last)
        self.assertEqual(self.duration(middle), 110)
        self.assertEqual(middle.duration_evidence, ["resume_position", "history_order_window"])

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
        self.assertEqual([self.duration(p) for p in (regular, stream)], [600, None])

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


    @patch("app.signals._handle_media_cache_change")
    def test_provenance_only_update_does_not_dirty_statistics(self, invalidate):
        play = self.play("known-runtime", 900)
        invalidate.reset_mock()
        metrics = Counter()
        self.assertEqual(reconcile_days(self.user.pk, {_day(play)}, metrics=metrics), 1)
        self.assertEqual(metrics["evidence_only"], 1)
        self.assertEqual(metrics["effective_changed"], 0)
        invalidate.assert_not_called()
        self.assertEqual(self.duration(play), 900)

    @patch("app.statistics_cache.invalidate_statistics_days")
    def test_position_provenance_does_not_change_totals_when_seconds_match(self, invalidate):
        play = self.play("reported-position", 900, progress=500, estimated_seconds=500,
                         duration_evidence=["profile_gap"])
        self.reconcile(play)
        invalidate.assert_not_called()

    def test_reopening_an_estimate_refreshes_the_totals_built_from_it(self):
        """A first lookup finds an archive: its old hour must leave every total."""
        play = self.play("late-archive", 3600, progress=3600, from_history_sync=True,
                         estimated_seconds=3600, duration_evidence=["resume_position"])
        other = self.play("untouched", 600, estimated_seconds=600, duration_evidence=["profile_gap"])
        day = history_day_key(play.end_date)
        with (
            patch.object(youtube_game, "fetch_watch_page", return_value=({}, 3600, "archive")),
            patch("app.statistics_cache.invalidate_statistics_days") as statistics,
            patch("app.services.youtube_game_watch.invalidate_watch_summaries") as summaries,
        ):
            youtube_game.refresh_game_tag(play.video.item_id)
        self.assertIsNone(self.duration(play))
        self.assertEqual(self.duration(other), 600)
        self.assertIn(day, [d for call in statistics.call_args_list for d in call.kwargs["day_values"]])
        summaries.assert_any_call(self.user.pk)

    def sessions(self):
        """Nine earlier sessions of 20 minutes each, with 10 minute gaps."""
        for day in range(1, 10):
            for step in range(3):
                self.play(f"past-{day}-{step}", 600, step * 600 - 86400 * day, takeout=True)

    def test_long_video_cut_off_by_the_next_one_counts_only_the_interval(self):
        cut_off = self.play("long", 7200, takeout=True)
        finished = self.play("film", 7200, 3000, takeout=True)
        self.play("next", 60, 3000 + 7300, takeout=True)
        self.reconcile(cut_off, finished)
        self.assertEqual([self.duration(p) for p in (cut_off, finished)], [3000, 7200])
        self.assertEqual(cut_off.duration_evidence, ["takeout_interval"])

    def test_short_video_left_early_counts_only_the_interval(self):
        left = self.play("left", 600, takeout=True)
        watched = self.play("watched", 600, 20, takeout=True)
        last = self.play("last", 600, 20 + 900, takeout=True)
        self.reconcile(left, watched, last)
        self.assertEqual([self.duration(p) for p in (left, watched, last)], [20, 600, 600])

    def test_a_later_quick_restart_does_not_erase_an_earlier_full_watch(self):
        replayed = self.play(
            "replayed", 600, takeout=True,
            takeout_times=[
                self.start.isoformat(), (self.start + timedelta(seconds=3000)).isoformat(),
            ],
        )
        self.play("between", 60, 900, takeout=True)
        self.play("after", 60, 3010, takeout=True)
        self.reconcile(replayed)
        self.assertEqual(self.duration(replayed), 600)

    def test_cut_off_plays_are_not_scaled_by_the_daily_budget(self):
        for number in range(8):
            self.play(f"past-{number}", 600, offset=-86400 * (number + 1), observed_seconds=60)
        finished = self.play("finished", 600, takeout=True)
        left = self.play("left", 600, 700, takeout=True)
        self.play("next", 60, 1000, takeout=True)
        self.reconcile(finished, left)
        self.assertEqual(self.duration(left), 300)

    def test_day_long_video_takes_an_interval_within_a_longer_sitting(self):
        for day in range(1, 10):
            for step in range(7):
                self.play(f"past-{day}-{step}", 600, step * 600 - 86400 * day, takeout=True)
        stream = self.play("stream", 48 * 3600, takeout=True)
        self.play("next", 60, 2700, takeout=True)
        self.reconcile(stream)
        self.assertEqual(self.duration(stream), 2700)

    def test_own_interval_beats_the_typical_interval(self):
        self.sessions()
        stream = self.play("stream", 48 * 3600, takeout=True, kind="live")
        self.play("next", 60, 1500, takeout=True)
        self.reconcile(stream)
        self.assertEqual(self.duration(stream), 1500)

    def test_migration_restores_only_takeout_times(self):
        takeout = self.play("takeout", 600)
        noon = self.play("api", 600)
        VideoPlay.objects.filter(pk=noon.pk).update(end_date=datetime(2026, 9, 10, 12, tzinfo=UTC))
        synced = self.play("synced", 600, from_history_sync=True)
        reported = self.play("reported", 600, progress=30)
        other_key = self.play("keyed", 600)
        VideoPlay.objects.filter(pk=other_key.pk).update(external_id="client-1")
        migration = import_module("app.migrations.0241_restore_youtube_takeout_times")
        migration.restore_takeout_source(apps, SimpleNamespace(connection=connection))
        self.assertEqual(
            list(VideoPlay.objects.filter(from_takeout=True).values_list("pk", flat=True)),
            [takeout.pk],
        )
        self.assertEqual(
            {p.pk for p in (noon, synced, reported, other_key)} & {takeout.pk}, set(),
        )

    def test_sweep_runs_newest_date_first_and_takes_late_arrivals(self):
        old = self.play("old", 90, -86400 * 30, takeout=True)
        recent = self.play("recent", 90, takeout=True)
        reconcile_youtube_watch_durations.run()
        state = BackfillReconcileState.objects.get(key="youtube-watch-duration")
        self.assertEqual(state.last_cursor_item_id, _day(old).toordinal())
        self.assertEqual(self.duration(recent), 90)
        late = self.play("late", 90, 60, takeout=True)
        reconcile_youtube_watch_durations.run()
        late.refresh_from_db()
        self.assertEqual(late.duration_evidence, ["runtime"])
        state.refresh_from_db()
        self.assertEqual(state.last_cursor_item_id, 0)
        self.assertIsNotNone(state.next_run_after)

    def test_live_edge_position_is_not_elapsed_playback(self):
        stream = self.play("live-edge", 59566, kind="live", progress=59566,
                           from_history_sync=True, history_order=75)
        self.assertIsNone(self.duration(stream))
        self.reconcile(stream)
        self.assertIsNone(self.duration(stream))
        self.assertEqual(stream.progress, 59566)
        self.assertEqual(stream.duration_evidence, ["unknown"])

    def test_reconciliation_reports_effective_and_evidence_only_changes(self):
        stream = self.play("legacy-live", 59566, kind="live", progress=59566,
                           estimated_seconds=59566, duration_evidence=["position"])
        self.play("measured", 600, observed_seconds=720)
        self.play("zero", 600, observed_seconds=0)
        self.play("regular", 600, window_start=self.start,
                  window_end=self.start + timedelta(seconds=100))
        metrics = Counter()
        reconcile_days(self.user.pk, {_day(stream)}, metrics=metrics)
        self.assertEqual(metrics["plays_examined"], 4)
        self.assertEqual(metrics["effective_changed"], 1)
        self.assertEqual(metrics["to_unknown"], 0)
        self.assertEqual(metrics["seconds_added"], 500)
        self.assertEqual(metrics["evidence_only"], 3)
        self.assertEqual(metrics["dates_invalidated"], 1)

    def test_live_edge_respects_sync_window_and_measured_playback(self):
        window = {"window_start": self.start, "window_end": self.start + timedelta(minutes=15)}
        stream = self.play("live-edge", 59566, kind="live", progress=59566,
                           from_history_sync=True, **window)
        measured = self.play("measured", 600, observed_seconds=1800, **window)
        self.reconcile(stream, measured)
        self.assertLessEqual(self.duration(stream) or 0, 900)
        self.assertEqual(self.duration(measured), 1800)

    def test_sparse_channel_estimates_can_change_with_new_measurements(self):
        for number, seconds in enumerate((2, 5)):
            play = self.play(f"prior-{number}", 59566, -86400 * (number + 1),
                             kind="live", observed_seconds=seconds)
            Video.objects.filter(pk=play.video_id).update(channel="Example")
        stream = self.play("new", 59566, kind="live", progress=59566)
        Video.objects.filter(pk=stream.video_id).update(channel="Example")
        self.reconcile(stream)
        self.assertIsNotNone(self.duration(stream))
        self.assertLess(self.duration(stream), 10)
        self.assertIn("profile_duration", stream.duration_evidence)

    def test_sparse_channel_is_weighted_with_a_broader_profile(self):
        for number, seconds in enumerate((2, 5, *([1000] * 8))):
            play = self.play(f"sample-{number}", 59566, -86400 * (number + 1),
                             kind="live", observed_seconds=seconds)
            if number < 2:
                Video.objects.filter(pk=play.video_id).update(channel="Example")
        stream = self.play("weighted", 59566, kind="live", progress=59566)
        Video.objects.filter(pk=stream.video_id).update(channel="Example")
        self.reconcile(stream)
        self.assertEqual(self.duration(stream), 889)
        self.assertEqual(stream.duration_evidence, ["profile_duration"])

    def test_ordered_history_uses_real_anchors_without_using_sync_timestamps(self):
        observation = {
            "history_observed_at": self.start + timedelta(hours=2),
            "history_day": timezone.localtime(self.start).date(),
            "from_history_sync": True,
        }
        first = self.play("first", 59566, kind="live", history_order=3,
                          observed_started_at=self.start, observed_seconds=10, **observation)
        middle = self.play("middle", 59566, 3600, kind="live", history_order=2,
                           progress=59566, **observation)
        last = self.play("last", 59566, 7200, kind="live", history_order=1,
                         observed_started_at=self.start + timedelta(seconds=100),
                         observed_seconds=1, **observation)
        for number in range(8):
            self.play(f"profile-{number}", 59566, -86400 * (number + 1),
                      kind="live", observed_seconds=420)
        self.reconcile(first, middle, last)
        self.assertEqual(self.duration(middle), 90)
        self.assertIn("history_order_window", middle.duration_evidence)

    def test_delayed_sync_does_not_cap_measured_or_long_form_playback(self):
        window = {"window_start": self.start, "window_end": self.start + timedelta(hours=4)}
        documentary = self.play("documentary", 3 * 3600, from_history_sync=True, **window)
        measured = self.play("measured", 600, observed_seconds=1200, **window)
        self.reconcile(documentary, measured)
        self.assertEqual(self.duration(documentary), 3 * 3600)
        self.assertEqual(self.duration(measured), 1200)

    def test_video_history_payload_separates_runtime_watch_and_position(self):
        from app.history_entry_builders import _build_video_play_entry

        play = self.play("overrun", 600, progress=200, observed_seconds=720)
        payload = _build_video_play_entry(play)["video_history"]
        self.assertEqual(payload["published_runtime_seconds"], 600)
        self.assertEqual(payload["watch_seconds"], 720)
        self.assertEqual(payload["resume_seconds"], 200)
        self.assertFalse(payload["is_estimate"])
        live = self.play("live", 59566, kind="live", observed_seconds=0)
        payload = _build_video_play_entry(live)["video_history"]
        self.assertIsNone(payload["published_runtime_seconds"])
        self.assertEqual(payload["watch_seconds"], 0)
