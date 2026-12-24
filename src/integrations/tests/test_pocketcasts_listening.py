"""Frequent Pocket Casts checks: real listening times, kept as sittings (#2519)."""

from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from app import (
    history_cache,
    history_cache_serialization,
    history_views,
    media_card_model,
    statistics_day_builder,
)
from app.models import (
    Podcast,
    PodcastEpisode,
    PodcastListenSession,
    PodcastShow,
    Status,
)
from app.services import podcast_listening
from integrations.imports import pocketcasts
from integrations.imports.helpers import encrypt
from integrations.models import PocketCastsAccount
from integrations.tasks import _media_imports as media_imports

SHOW = "11111111-1111-1111-1111-111111111111"
EPISODE = "22222222-2222-2222-2222-222222222222"
HISTORY = "integrations.pocketcasts_api.get_listening_history"
MINUTE = 60
DURATION = 60 * MINUTE


class PocketCastsListeningTests(TestCase):
    """One episode heard in the morning and finished in the afternoon."""

    def setUp(self):
        """Connect an account that knows the show and the episode."""
        self.user = get_user_model().objects.create_user(
            username="listener", password="pw"
        )
        PocketCastsAccount.objects.create(
            user=self.user, access_token=encrypt("token")
        )
        show = PodcastShow.objects.create(podcast_uuid=SHOW, title="Morning Show")
        PodcastEpisode.objects.create(
            show=show,
            episode_uuid=EPISODE,
            title="Episode one",
            duration=DURATION,
            published=timezone.now() - timedelta(days=3),
        )
        # A fixed hour on a past day: "six hours ago" is yesterday when the suite
        # runs before 06:00, which splits the sittings over two History days.
        yesterday = timezone.localtime() - timedelta(days=1)
        self.morning = yesterday.replace(hour=9, minute=0, second=0, microsecond=0)

    def check(self, listened_at, position, status=2, marker=1):
        """Run one check with Pocket Casts reporting this position and time."""
        reply = (
            [{"episode": EPISODE, "podcast": SHOW, "listened_at": listened_at}],
            marker,
        )
        state = {
            EPISODE: {
                "uuid": EPISODE,
                "playingStatus": status,
                "playedUpTo": position,
                "duration": DURATION,
            }
        }
        importer = pocketcasts.PocketCastsImporter(self.user, "new", preload=False)
        with (
            patch(HISTORY, return_value=reply),
            patch.object(importer, "_ensure_valid_token"),
            patch.object(importer, "_fetch_show_play_states", return_value=state),
        ):
            return importer.check_listening()

    def day(self):
        """Return the morning's History entries, oldest first."""
        entries = history_cache.build_history_day(
            self.user,
            history_cache.history_day_key(self.morning),
        )["entries"]
        return sorted(entries, key=lambda entry: entry["played_at_local"])

    def test_listening_through_the_day_builds_up_sittings(self):
        """Back-to-back checks extend a sitting; a break starts another."""
        shower = self.morning
        drive = shower + timedelta(minutes=15)
        afternoon = shower + timedelta(hours=5)
        self.check(shower, 12 * MINUTE, marker=1)
        self.check(drive, 25 * MINUTE, marker=2)

        sitting = PodcastListenSession.objects.get()
        self.assertEqual(sitting.seconds, 25 * MINUTE)
        self.assertEqual(sitting.ended_at, drive)
        podcast = Podcast.objects.get()
        self.assertEqual(podcast.status, Status.IN_PROGRESS.value)
        # The position, not position plus what was just heard.
        self.assertEqual(podcast.progress, 25)
        self.assertEqual([e["progress_display"] for e in self.day()], ["25m"])

        self.check(afternoon, DURATION, status=3, marker=3)

        self.assertEqual(
            [e["progress_display"] for e in self.day()], ["25m", "35m"]
        )
        podcast.refresh_from_db()
        self.assertEqual(podcast.status, Status.COMPLETED.value)
        self.assertEqual(podcast.end_date, afternoon)
        self.assertFalse(podcast.is_end_date_inferred)
        rows = podcast_listening.listen_rows(self.user)
        self.assertEqual([row.counts_as_play for row in rows], [False, True])
        self.assertEqual(
            PocketCastsAccount.objects.get().history_server_modified, 3
        )

    def test_history_shows_each_sitting_at_its_own_length(self):
        """Heard to 15, then 23, then 34 later: 23 minutes and 11 minutes."""
        first = self.morning
        second = first + timedelta(minutes=8)
        later = first + timedelta(hours=5)
        self.check(first, 15 * MINUTE, marker=1)
        self.check(second, 23 * MINUTE, marker=2)
        self.check(later, 34 * MINUTE, marker=3)

        entries = self.day()
        self.assertEqual([e["runtime_minutes"] for e in entries], [23, 11])
        self.assertEqual(
            [
                (row.start_date, row.end_date)
                for row in sorted(
                    podcast_listening.listen_rows(self.user),
                    key=lambda row: row.end_date,
                )
            ],
            [
                (first - timedelta(minutes=15), second),
                (later - timedelta(minutes=11), later),
            ],
        )
        self.assertEqual(Podcast.objects.get().progress, 34)
        day = history_cache.build_history_day(
            self.user, history_cache.history_day_key(self.morning)
        )
        self.assertEqual(day["total_minutes"], 34)

        cached = history_cache_serialization._serialize_history_day(day)
        grid = history_cache_serialization._deserialize_history_day(
            cached, group_music=True
        )["entries"]
        self.assertEqual([e["runtime_minutes"] for e in grid], [34])
        self.assertEqual([e["session_count"] for e in grid], [2])
        parts = media_card_model._history_info_parts(
            grid[0], "podcast", "activity", self.user
        )
        self.assertEqual(parts[0]["text"], "2 sessions")
        sittings = history_cache_serialization._deserialize_history_day(cached)
        request = RequestFactory().get("/history", {"layout": "list"})
        request.user = self.user
        lines = [
            history_views._history_feed_entry(entry, "activity", self.user, request)[
                "dateLine"
            ]
            for entry in sittings["entries"]
        ]
        self.assertEqual(
            sorted(line.rsplit(" · ", 1)[1] for line in lines),
            ["11min", "23min"],
        )

    def test_statistics_count_time_heard_at_the_hour_it_was_heard(self):
        """Two sittings are one play, at two hours, for the minutes heard."""
        self.check(self.morning, 12 * MINUTE)
        self.check(self.morning + timedelta(hours=5), DURATION, status=3, marker=2)

        stats = statistics_day_builder.build_stats_for_day(
            self.user.id, self.morning.date()
        )

        self.assertEqual(
            sum(stats["hour_counts"]["podcast"].values()),
            2,
        )
        self.assertEqual(stats["totals"]["plays_by_type"]["podcast"], 1)
        self.assertEqual(stats["totals"]["minutes_by_type"]["podcast"], 60)

    def test_scheduled_task_refreshes_pages_for_a_new_episode(self):
        """An episode first seen by the check is not left behind a cached page."""
        reply = (
            [{"episode": EPISODE, "podcast": SHOW, "listened_at": self.morning}],
            1,
        )
        state = {
            EPISODE: {
                "uuid": EPISODE,
                "playingStatus": 2,
                "playedUpTo": 10 * MINUTE,
                "duration": DURATION,
            }
        }
        importer = pocketcasts.PocketCastsImporter
        with (
            patch(HISTORY, return_value=reply),
            patch.object(importer, "_ensure_valid_token"),
            patch.object(importer, "_fetch_show_play_states", return_value=state),
            patch(
                "integrations.imports.helpers.publish_bulk_rows"
            ) as publish,
        ):
            media_imports.check_pocketcasts_listening(self.user.id)

        publish.assert_called_once()
        self.assertEqual(PodcastListenSession.objects.get().seconds, 10 * MINUTE)

    def test_nothing_new_asks_for_nothing_else(self):
        """An unchanged history is one request and no writes."""
        importer = pocketcasts.PocketCastsImporter(self.user, "new", preload=False)
        with (
            patch(HISTORY, return_value=None),
            patch.object(importer, "_ensure_valid_token"),
            patch.object(importer, "_fetch_show_play_states") as states,
        ):
            self.assertEqual(importer.check_listening(), 0)
        states.assert_not_called()

    def test_unreadable_show_is_asked_about_again(self):
        """The marker only advances once every changed show was read."""
        importer = pocketcasts.PocketCastsImporter(self.user, "new", preload=False)
        reply = (
            [{"episode": EPISODE, "podcast": SHOW, "listened_at": self.morning}],
            9,
        )
        with (
            patch(HISTORY, return_value=reply),
            patch.object(importer, "_ensure_valid_token"),
            patch.object(importer, "_fetch_show_play_states", return_value=None),
        ):
            importer.check_listening()
        self.assertEqual(
            PocketCastsAccount.objects.get().history_server_modified, 0
        )

    def test_guessed_time_is_replaced_and_left_out_of_hour_charts(self):
        """An estimated finish is no time of day until the real one arrives."""
        guessed = self.morning.replace(hour=5, minute=30) - timedelta(days=0)
        podcast = Podcast.objects.create(
            user=self.user,
            item=self._item(),
            episode=PodcastEpisode.objects.get(),
            show=PodcastShow.objects.get(),
            status=Status.COMPLETED.value,
            progress=60,
            end_date=guessed,
            is_end_date_inferred=True,
        )
        stats = statistics_day_builder.build_stats_for_day(
            self.user.id, guessed.date()
        )
        self.assertEqual(stats["hour_counts"].get("podcast", {}), {})
        self.assertEqual(stats["totals"]["plays_by_type"]["podcast"], 1)

        real = datetime.combine(
            guessed.date(), guessed.time(), guessed.tzinfo
        ) + timedelta(hours=3)
        self.check(real, DURATION, status=3)

        podcast.refresh_from_db()
        self.assertEqual(podcast.end_date, real)
        self.assertFalse(podcast.is_end_date_inferred)
        self.assertEqual(podcast.plays.get().end_date, real)

    def _item(self):
        from app.services import podcast_plays

        return podcast_plays.ensure_episode_item(
            PodcastShow.objects.get(), PodcastEpisode.objects.get()
        )[0]
