"""Video plays written in bulk announce History/Statistics once per batch (#2327).

Production backfills created thousands of plays inside one sync; each play
used to retire the History eras, try to schedule a refresh and mark its
Statistics day before its transaction committed. These tests pin the batched
announcement: unique days only, old and new day when a play moves, the day of
a deleted play, nothing on rollback, and an unchanged single-play path.
"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TestCase, tag
from django.utils import timezone

from app import history_cache
from app.models import Item, MediaTypes, Sources, Status, Video, VideoPlay
from app.signals import batch_video_play_changes, suppress_media_change_side_effects


class VideoPlayBatchingTests(TestCase):
    """One announcement per batch, scoped to the days the batch touched."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="watcher", password="pass"
        )
        item = Item.objects.create(
            media_id="dQw4w9WgXcQ",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title="Video",
            image="https://example.com/v.jpg",
        )
        self.video = Video.objects.create(
            user=self.user,
            item=item,
            status=Status.COMPLETED.value,
            end_date=timezone.now(),
        )
        self.days = [timezone.now() - timedelta(days=offset) for offset in (30, 20, 10)]

    def _play(self, index, when=None):
        return VideoPlay.objects.create(
            video=self.video,
            external_id=f"youtube:dQw4w9WgXcQ:play{index}",
            end_date=when or self.days[index % len(self.days)],
        )

    def _announced_days(self, mock_handle):
        days = set()
        for call in mock_handle.call_args_list:
            for day_keys, _styles in call.kwargs.get("history_specs") or []:
                days.update(day_keys)
        return days

    @patch("app.signals._handle_media_cache_change")
    def test_batch_announces_once_with_unique_days(self, mock_handle):
        with self.captureOnCommitCallbacks(execute=True):
            with batch_video_play_changes():
                for index in range(60):
                    self._play(index)
                mock_handle.assert_not_called()
            # Inside a transaction the flush waits for the commit callback.
            mock_handle.assert_not_called()
        self.assertEqual(mock_handle.call_count, 1)
        call = mock_handle.call_args
        self.assertEqual(call.args[0], self.user.id)
        self.assertEqual(call.kwargs["reason"], "video_play_change")
        expected = {history_cache.history_day_key(day) for day in self.days}
        self.assertEqual(self._announced_days(mock_handle), expected)
        self.assertEqual(set(call.kwargs["statistics_day_values"]), expected)

    @patch("app.signals._handle_media_cache_change")
    def test_batch_flushes_at_the_bound(self, mock_handle):
        from app import signals

        with patch.object(signals, "_VIDEO_PLAY_BATCH_LIMIT", 5), self.captureOnCommitCallbacks(
            execute=True
        ):
            with batch_video_play_changes():
                for index in range(12):
                    self._play(index)
                # Two full bounds flushed inline; the rest waits for the exit.
                self.assertEqual(mock_handle.call_count, 2)
        self.assertEqual(mock_handle.call_count, 3)

    @patch("app.signals._handle_media_cache_change")
    def test_single_play_announces_after_commit(self, mock_handle):
        with self.captureOnCommitCallbacks(execute=True):
            self._play(0)
            mock_handle.assert_not_called()
        mock_handle.assert_called_once()
        self.assertEqual(
            self._announced_days(mock_handle),
            {history_cache.history_day_key(self.days[0])},
        )

    @patch("app.signals._handle_media_cache_change")
    def test_moved_play_announces_old_and_new_day(self, mock_handle):
        play = self._play(0)
        mock_handle.reset_mock()
        new_day = timezone.now() - timedelta(days=3)
        with self.captureOnCommitCallbacks(execute=True):
            play.end_date = new_day
            play.save(update_fields=["end_date"])
        self.assertEqual(
            self._announced_days(mock_handle),
            {
                history_cache.history_day_key(self.days[0]),
                history_cache.history_day_key(new_day),
            },
        )

    @patch("app.signals._handle_media_cache_change")
    def test_deleted_play_announces_its_day(self, mock_handle):
        play = self._play(1)
        mock_handle.reset_mock()
        with self.captureOnCommitCallbacks(execute=True):
            play.delete()
        self.assertEqual(
            self._announced_days(mock_handle),
            {history_cache.history_day_key(self.days[1])},
        )

    @patch("app.signals._handle_media_cache_change")
    def test_rollback_discards_the_batched_announcement(self, mock_handle):
        def rollback():
            msg = "rollback"
            raise RuntimeError(msg)

        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic(), batch_video_play_changes():
                    self._play(0)
                    rollback()
            except RuntimeError:
                pass
            mock_handle.assert_not_called()
        mock_handle.assert_not_called()
        self.assertFalse(VideoPlay.objects.exists())

    @patch("app.signals._handle_media_cache_change")
    def test_batch_flushes_committed_plays_when_the_block_fails(self, mock_handle):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError):
                with batch_video_play_changes():
                    self._play(0)
                    self._play(1)
                    raise RuntimeError("boom")
        mock_handle.assert_called_once()

    @patch("app.signals._handle_media_cache_change")
    def test_suppressed_plays_announce_nothing(self, mock_handle):
        with suppress_media_change_side_effects():
            self._play(0)
        mock_handle.assert_not_called()

    @tag("slow", "benchmark")
    def test_thousands_of_plays_scale_with_unique_days_not_plays(self):
        """3000 plays over 30 days: batched work tracks days/pages, not plays.

        The unbatched arm is the pre-#2327 behaviour (one announcement per
        play); the batched arm writes a page per day, as a sync does.
        """
        import time

        plays_per_day = 100
        days = [timezone.now() - timedelta(days=offset) for offset in range(30)]
        total = plays_per_day * len(days)

        def run(batched, offset):
            index = offset
            invalidations = []
            real_invalidate = history_cache.invalidate_history_days

            def counting_invalidate(user_id, day_keys=None, **kwargs):
                invalidations.append(
                    (user_id, tuple(sorted(day_keys or ())), kwargs.get("reason"))
                )
                return real_invalidate(user_id, day_keys=day_keys, **kwargs)

            schedule_attempts = []
            statements = []

            def counting_execute(execute, sql, _params, _many, _context):
                statements.append(sql)
                return execute(sql, _params, _many, _context)

            started = time.perf_counter()
            with (
                patch.object(
                    history_cache, "invalidate_history_days", counting_invalidate
                ),
                patch(
                    "app.history_cache_lifecycle.schedule_history_refresh",
                    side_effect=lambda *a, **k: schedule_attempts.append((a, k)) or True,
                ),
                connection.execute_wrapper(counting_execute),
                self.captureOnCommitCallbacks(execute=True),
            ):
                for day in days:
                    if batched:
                        page = batch_video_play_changes()
                        page.__enter__()
                    for _ in range(plays_per_day):
                        self._play(index, when=day)
                        index += 1
                    if batched:
                        page.__exit__(None, None, None)
            elapsed = time.perf_counter() - started
            return elapsed, len(statements), invalidations, schedule_attempts

        unbatched_time, unbatched_queries, unbatched_inv, unbatched_sched = run(
            False, 0
        )
        batched_time, batched_queries, batched_inv, batched_sched = run(True, total)
        print(
            f"video_play_batching plays={total} days={len(days)} "
            f"unbatched: time={unbatched_time:.2f}s queries={unbatched_queries} "
            f"invalidations={len(unbatched_inv)} schedules={len(unbatched_sched)} | "
            f"batched: time={batched_time:.2f}s queries={batched_queries} "
            f"invalidations={len(batched_inv)} schedules={len(batched_sched)}"
        )

        self.assertEqual(len(unbatched_inv), total)
        self.assertEqual(len(batched_inv), len(days))
        self.assertEqual(len(batched_sched), len(days))
        self.assertLess(batched_queries, unbatched_queries)
        announced_days = {key for _u, keys, _r in batched_inv for key in keys}
        self.assertEqual(
            announced_days, {history_cache.history_day_key(day) for day in days}
        )

    @patch("app.signals.youtube_game_watch.invalidate_watch_summaries")
    def test_watch_summaries_invalidate_once_per_batch(self, mock_summaries):
        with self.captureOnCommitCallbacks(execute=True):
            with batch_video_play_changes():
                self._play(0)
                self._play(1)
        self.assertEqual(mock_summaries.call_count, 1)
        self.assertEqual(mock_summaries.call_args.args[0], self.user.id)
