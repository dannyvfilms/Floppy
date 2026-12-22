from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    Item,
    MediaTypes,
    Podcast,
    PodcastEpisode,
    PodcastPlay,
    PodcastShow,
    PodcastShowTracker,
    Sources,
    Status,
)
from integrations import gpodder_api
from integrations.imports import gpodder as gpodder_import
from integrations.imports.helpers import MediaImportError, encrypt
from integrations.models import GPodderAccount


class GPodderImporterTests(TestCase):
    """Tests for the GPodder importer."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="listener", password="pass"
        )
        self.account = GPodderAccount.objects.create(
            user=self.user,
            server_url=encrypt("https://gpodder.net"),
            username=encrypt("listener"),
            password=encrypt("secret"),
            device_id=f"yamtrack-{self.user.id}",
        )

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_initial_sync_creates_show_episode_and_progress(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {
            "title": "Example Show",
            "description": "Desc",
            "author": "Host",
        }
        rss_episodes = [
            {
                "title": "Episode 1",
                "published": timezone.now(),
                "duration": 300,
                "audio_url": "https://cdn.example.com/ep1.mp3",
                "guid": "ep-1",
            },
        ]
        mock_fetch_actions.return_value = (
            [
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-01-01T12:00:00Z",
                    "position": 120,
                    "total": 300,
                },
            ],
            77,
        )

        counts, warnings = gpodder_import.importer(None, self.user, "new")

        self.assertEqual(warnings, [])
        self.assertEqual(counts[MediaTypes.PODCAST.value], 1)
        show = PodcastShow.objects.get()
        self.assertEqual(show.source, Sources.GPODDER.value)
        item = Item.objects.get(
            source=Sources.GPODDER.value, media_type=MediaTypes.PODCAST.value
        )
        podcast = Podcast.objects.get(item=item, user=self.user)
        self.assertEqual(podcast.status, Status.IN_PROGRESS.value)
        self.assertEqual(podcast.played_up_to_seconds, 120)
        self.assertEqual(podcast.entry_source, "gpodder")
        self.account.refresh_from_db()
        self.assertEqual(self.account.episode_actions_since, 77)

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_incremental_sync_updates_to_completion_and_stays_idempotent(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        now = timezone.now()
        show = PodcastShow.objects.create(
            podcast_uuid="gp_existing",
            source=Sources.GPODDER.value,
            title="Example Show",
            rss_feed_url="https://example.com/feed.xml",
        )
        episode = PodcastEpisode.objects.create(
            show=show,
            episode_uuid="ep-1",
            title="Episode 1",
            audio_url="https://cdn.example.com/ep1.mp3",
            duration=300,
            published=now,
        )
        item = Item.objects.create(
            media_id="ep-1",
            source=Sources.GPODDER.value,
            media_type=MediaTypes.PODCAST.value,
            title="Episode 1",
            image="https://example.com/image.jpg",
            runtime_minutes=5,
            release_datetime=now,
        )
        Podcast.objects.create(
            user=self.user,
            item=item,
            show=show,
            episode=episode,
            status=Status.IN_PROGRESS.value,
            progress=2,
            played_up_to_seconds=120,
            last_seen_status=2,
        )

        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {"title": "Example Show"}
        rss_episodes = [
            {
                "title": "Episode 1",
                "published": now,
                "duration": 300,
                "audio_url": "https://cdn.example.com/ep1.mp3",
                "guid": "ep-1",
            },
        ]
        mock_fetch_actions.return_value = (
            [
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-01-01T12:05:00Z",
                    "position": 300,
                    "total": 300,
                },
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-01-01T12:05:00Z",
                    "position": 300,
                    "total": 300,
                },
            ],
            88,
        )

        counts, _ = gpodder_import.importer(None, self.user, "new")

        podcast = Podcast.objects.get(user=self.user, item=item)
        self.assertEqual(counts[MediaTypes.PODCAST.value], 1)
        self.assertEqual(podcast.status, Status.COMPLETED.value)
        self.assertEqual(
            podcast.end_date.isoformat().replace("+00:00", "Z"), "2026-01-01T12:05:00Z"
        )
        self.assertEqual(Podcast.objects.filter(user=self.user, item=item).count(), 1)

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_initial_sync_populates_show_and_item_artwork_from_rss(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {
            "title": "Example Show",
            "image": "https://example.com/art.jpg",
        }
        rss_episodes = [
            {
                "title": "Episode 1",
                "published": timezone.now(),
                "duration": 300,
                "audio_url": "https://cdn.example.com/ep1.mp3",
                "guid": "ep-1",
            },
        ]
        mock_fetch_actions.return_value = (
            [
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-01-01T12:00:00Z",
                    "position": 120,
                    "total": 300,
                },
            ],
            77,
        )

        gpodder_import.importer(None, self.user, "new")

        show = PodcastShow.objects.get()
        self.assertEqual(show.image, "https://example.com/art.jpg")
        item = Item.objects.get(
            source=Sources.GPODDER.value, media_type=MediaTypes.PODCAST.value
        )
        self.assertEqual(item.image, "https://example.com/art.jpg")

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_resync_backfills_item_image_once_show_gains_artwork(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        now = timezone.now()
        show = PodcastShow.objects.create(
            podcast_uuid="gp_existing",
            source=Sources.GPODDER.value,
            title="Example Show",
            rss_feed_url="https://example.com/feed.xml",
        )
        episode = PodcastEpisode.objects.create(
            show=show,
            episode_uuid="ep-1",
            title="Episode 1",
            audio_url="https://cdn.example.com/ep1.mp3",
            duration=300,
            published=now,
        )
        item = Item.objects.create(
            media_id="ep-1",
            source=Sources.GPODDER.value,
            media_type=MediaTypes.PODCAST.value,
            title="Episode 1",
            image="",
            runtime_minutes=5,
            release_datetime=now,
        )
        Podcast.objects.create(
            user=self.user,
            item=item,
            show=show,
            episode=episode,
            status=Status.IN_PROGRESS.value,
            progress=2,
            played_up_to_seconds=120,
            last_seen_status=2,
        )

        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {
            "title": "Example Show",
            "image": "https://example.com/new-art.jpg",
        }
        rss_episodes = [
            {
                "title": "Episode 1",
                "published": now,
                "duration": 300,
                "audio_url": "https://cdn.example.com/ep1.mp3",
                "guid": "ep-1",
            },
        ]
        mock_fetch_actions.return_value = (
            [
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-01-01T12:05:00Z",
                    "position": 150,
                    "total": 300,
                },
            ],
            88,
        )

        gpodder_import.importer(None, self.user, "new")

        show.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(show.image, "https://example.com/new-art.jpg")
        self.assertEqual(item.image, "https://example.com/new-art.jpg")

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_resync_backfills_website_url_on_an_existing_show_and_episode(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        """Rows imported before podcast website links existed repair on re-sync.

        gPodder is the reporter's provider in issue #1014, and this importer
        never wrote website_url at all -- not on create and not on update -- so
        their links stayed blank however many times they synced.
        """
        now = timezone.now()
        show = PodcastShow.objects.create(
            podcast_uuid="gp_no_website",
            source=Sources.GPODDER.value,
            title="Example Show",
            rss_feed_url="https://example.com/feed.xml",
        )
        episode = PodcastEpisode.objects.create(
            show=show,
            episode_uuid="ep-1",
            title="Episode 1",
            audio_url="https://cdn.example.com/ep1.mp3",
            duration=300,
            published=now,
        )

        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {
            "title": "Example Show",
            "website_url": "https://www.spreaker.com/show/example",
        }
        rss_episodes = [
            {
                "title": "Episode 1",
                "published": now,
                "duration": 300,
                "audio_url": "https://cdn.example.com/ep1.mp3",
                "guid": "ep-1",
                "website_url": "https://www.spreaker.com/episode/one",
            },
        ]
        mock_fetch_actions.return_value = ([], 99)

        gpodder_import.importer(None, self.user, "new")

        show.refresh_from_db()
        episode.refresh_from_db()
        self.assertEqual(show.website_url, "https://www.spreaker.com/show/example")
        self.assertEqual(
            episode.website_url,
            "https://www.spreaker.com/episode/one",
        )

    @patch(
        "integrations.imports.gpodder.GPodderImporter._process_action",
        side_effect=RuntimeError("boom"),
    )
    @patch(
        "integrations.imports.gpodder.gpodder_api.fetch_episode_actions",
        return_value=(
            [
                {
                    "action": "play",
                    "timestamp": "2026-01-01T12:00:00Z",
                    "position": 120,
                    "total": 300,
                },
            ],
            91,
        ),
    )
    @patch(
        "integrations.imports.gpodder.gpodder_api.fetch_subscriptions", return_value=[]
    )
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    def test_failed_processing_does_not_advance_cursor(
        self,
        _mock_register_device,
        _mock_verify_login,
        _mock_fetch_subscriptions,
        _mock_fetch_episode_actions,
        _mock_process_action,
    ):
        with self.assertRaises(RuntimeError):
            gpodder_import.importer(None, self.user, "new")

        self.account.refresh_from_db()
        self.assertIsNone(self.account.episode_actions_since)

    @patch(
        "integrations.imports.gpodder.gpodder_api.verify_login",
        side_effect=gpodder_import.gpodder_api.GPodderAuthError("nope"),
    )
    def test_invalid_credentials_raise_media_import_error(self, _mock_verify_login):
        with self.assertRaises(MediaImportError):
            gpodder_import.importer(None, self.user, "new")

    def test_naive_timestamp_is_parsed_as_utc_not_local_time(self):
        importer = gpodder_import.GPodderImporter(self.user, "new")

        with timezone.override("America/New_York"):
            parsed = importer._parse_action_timestamp(
                {"timestamp": "2026-01-01T12:00:00"}
            )

        self.assertEqual(parsed, datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_recently_full_resynced_account_stays_incremental(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        self.account.episode_actions_since = 55
        self.account.last_full_resync_at = timezone.now()
        self.account.save(update_fields=["episode_actions_since", "last_full_resync_at"])

        mock_fetch_subscriptions.return_value = []
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {}
        rss_episodes = []
        mock_fetch_actions.return_value = ([], 55)

        gpodder_import.importer(None, self.user, "new")

        _, kwargs = mock_fetch_actions.call_args
        self.assertEqual(kwargs["since"], 55)

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_stale_cursor_triggers_full_resync_and_recovers_missed_completion(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        now = timezone.now()
        show = PodcastShow.objects.create(
            podcast_uuid="gp_existing",
            source=Sources.GPODDER.value,
            title="Voicemail Dump Truck",
            rss_feed_url="https://example.com/feed.xml",
        )
        episode = PodcastEpisode.objects.create(
            show=show,
            episode_uuid="ep-1",
            title="Daymare.mp3 | Voicemail Dump Truck 221",
            audio_url="https://cdn.example.com/ep1.mp3",
            duration=4054,
            published=now,
        )
        item = Item.objects.create(
            media_id="ep-1",
            source=Sources.GPODDER.value,
            media_type=MediaTypes.PODCAST.value,
            title="Daymare.mp3 | Voicemail Dump Truck 221",
            image="https://example.com/image.jpg",
            runtime_minutes=67,
            release_datetime=now,
        )
        Podcast.objects.create(
            user=self.user,
            item=item,
            show=show,
            episode=episode,
            status=Status.IN_PROGRESS.value,
            progress=43,
            played_up_to_seconds=2639,
            last_seen_status=2,
        )

        self.account.episode_actions_since = 99
        self.account.last_full_resync_at = timezone.now() - timedelta(hours=25)
        self.account.save(update_fields=["episode_actions_since", "last_full_resync_at"])

        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {"title": "Voicemail Dump Truck"}
        rss_episodes = [
            {
                "title": "Daymare.mp3 | Voicemail Dump Truck 221",
                "published": now,
                "duration": 4054,
                "audio_url": "https://cdn.example.com/ep1.mp3",
                "guid": "ep-1",
            },
        ]
        # The completing action shares its timestamp with an unrelated
        # "delete" action, mirroring the GPodder server payload from the
        # bug report where a boundary action like this was silently
        # excluded from incremental (since=<cursor>) fetches.
        mock_fetch_actions.return_value = (
            [
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-09-06T18:36:28Z",
                    "position": 926,
                    "total": 4054,
                },
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-09-06T18:55:56Z",
                    "position": 2639,
                    "total": 4054,
                },
                {
                    "action": "delete",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-09-06T19:11:52Z",
                },
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-09-06T19:11:52Z",
                    "position": 4054,
                    "total": 4054,
                },
            ],
            123,
        )

        gpodder_import.importer(None, self.user, "new")

        _, kwargs = mock_fetch_actions.call_args
        self.assertIsNone(kwargs["since"])

        self.assertEqual(Podcast.objects.filter(user=self.user, item=item).count(), 1)
        podcast = Podcast.objects.get(user=self.user, item=item)
        self.assertEqual(podcast.status, Status.COMPLETED.value)
        self.assertEqual(podcast.played_up_to_seconds, 4054)
        self.assertIsNotNone(podcast.end_date)

        self.account.refresh_from_db()
        self.assertEqual(self.account.episode_actions_since, 123)
        self.assertGreater(self.account.last_full_resync_at, now)

    @patch("integrations.imports.gpodder.gpodder_api.register_device")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
    @patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
    @patch("integrations.imports.gpodder.gpodder_api.verify_login")
    @patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
    def test_full_resync_replay_does_not_duplicate_repeated_listens(
        self,
        mock_fetch_feed,
        _mock_verify_login,
        mock_fetch_subscriptions,
        mock_fetch_actions,
        _mock_register_device,
    ):
        """A daily full resync must not recreate rows for older completions.

        Regression test for a full-history replay that only checked the
        single most-recently-created completed row: an older completion
        (from an earlier repeat listen) fell outside that row's dedup
        window and was recreated as a duplicate on every replay.
        """
        now = timezone.now()
        show = PodcastShow.objects.create(
            podcast_uuid="gp_existing",
            source=Sources.GPODDER.value,
            title="Example Show",
            rss_feed_url="https://example.com/feed.xml",
        )
        episode = PodcastEpisode.objects.create(
            show=show,
            episode_uuid="ep-1",
            title="Episode 1",
            audio_url="https://cdn.example.com/ep1.mp3",
            duration=300,
            published=now,
        )
        item = Item.objects.create(
            media_id="ep-1",
            source=Sources.GPODDER.value,
            media_type=MediaTypes.PODCAST.value,
            title="Episode 1",
            image="https://example.com/image.jpg",
            runtime_minutes=5,
            release_datetime=now,
        )
        # Two earlier, separate completed listens of the same episode.
        first_completion = Podcast.objects.create(
            user=self.user,
            item=item,
            show=show,
            episode=episode,
            status=Status.COMPLETED.value,
            progress=5,
            played_up_to_seconds=300,
            last_seen_status=3,
            end_date=datetime(2026, 1, 1, 12, 5, 0, tzinfo=UTC),
        )
        second_completion = Podcast.objects.create(
            user=self.user,
            item=item,
            show=show,
            episode=episode,
            status=Status.COMPLETED.value,
            progress=5,
            played_up_to_seconds=300,
            last_seen_status=3,
            end_date=datetime(2026, 2, 1, 12, 5, 0, tzinfo=UTC),
        )

        self.account.episode_actions_since = 200
        self.account.last_full_resync_at = timezone.now() - timedelta(hours=25)
        self.account.save(update_fields=["episode_actions_since", "last_full_resync_at"])

        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.side_effect = lambda _url: (show_metadata, rss_episodes)
        show_metadata = {"title": "Example Show"}
        rss_episodes = [
            {
                "title": "Episode 1",
                "published": now,
                "duration": 300,
                "audio_url": "https://cdn.example.com/ep1.mp3",
                "guid": "ep-1",
            },
        ]
        mock_fetch_actions.return_value = (
            [
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-01-01T12:05:00Z",
                    "position": 300,
                    "total": 300,
                },
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-02-01T12:05:00Z",
                    "position": 300,
                    "total": 300,
                },
            ],
            250,
        )

        gpodder_import.importer(None, self.user, "new")

        self.assertEqual(Podcast.objects.filter(user=self.user, item=item).count(), 2)
        first_completion.refresh_from_db()
        second_completion.refresh_from_db()
        self.assertEqual(first_completion.status, Status.COMPLETED.value)
        self.assertEqual(second_completion.status, Status.COMPLETED.value)


@patch("integrations.imports.gpodder.gpodder_api.register_device")
@patch("integrations.imports.gpodder.gpodder_api.verify_login")
@patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
@patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
@patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
@patch("app.statistics_cache.invalidate_all_statistics_days")
@patch("app.history_cache.invalidate_history_cache")
class GPodderRecurringPollCostTests(TestCase):
    """An empty 15-minute poll must not wipe caches or download feeds (#1158)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="poller", password="pass"
        )
        GPodderAccount.objects.create(
            user=self.user,
            server_url=encrypt("https://gpodder.net"),
            username=encrypt("poller"),
            password=encrypt("secret"),
            device_id=f"yamtrack-{self.user.id}",
            episode_actions_since=10,
            last_full_resync_at=timezone.now(),
        )

    def _run_recurring(self):
        from integrations import tasks

        with patch("events.tasks.reload_calendar.delay"):
            tasks.import_gpodder_recurring(self.user.id)

    def test_empty_incremental_poll_skips_feeds_and_invalidation(
        self,
        mock_invalidate,
        mock_stats_refresh,
        mock_fetch_feed,
        mock_fetch_actions,
        mock_fetch_subscriptions,
        *_mocks,
    ):
        mock_fetch_actions.return_value = ([], 10)

        self._run_recurring()

        mock_fetch_subscriptions.assert_not_called()
        mock_fetch_feed.assert_not_called()
        mock_invalidate.assert_not_called()
        mock_stats_refresh.assert_not_called()

    @patch("app.statistics_cache.invalidate_statistics_days")
    def test_poll_with_a_play_reads_each_feed_once_and_marks_only_its_day(
        self,
        mock_mark_days,
        mock_invalidate,
        mock_stats_refresh,
        mock_fetch_feed,
        mock_fetch_actions,
        mock_fetch_subscriptions,
        *_mocks,
    ):
        mock_fetch_subscriptions.return_value = ["https://example.com/feed.xml"]
        mock_fetch_feed.return_value = (
            {"title": "Example Show"},
            [
                {
                    "title": "Episode 1",
                    "published": timezone.now(),
                    "duration": 300,
                    "audio_url": "https://cdn.example.com/ep1.mp3",
                    "guid": "ep-1",
                },
            ],
        )
        mock_fetch_actions.return_value = (
            [
                {
                    "action": "play",
                    "podcast": "https://example.com/feed.xml",
                    "episode": "https://cdn.example.com/ep1.mp3",
                    "timestamp": "2026-01-01T12:00:00Z",
                    "position": 300,
                    "total": 300,
                },
            ],
            11,
        )

        with (
            patch("events.tasks.reload_calendar.delay") as mock_calendar,
            patch("events.tasks.reload_calendar.apply_async") as mock_scoped,
        ):
            from integrations import tasks

            result = tasks.import_gpodder_recurring(self.user.id)

        self.assertIn("Imported 1", result)
        mock_fetch_feed.assert_called_once_with("https://example.com/feed.xml")
        # The play's own post_save marks its day; the library-wide catch-up
        # that bulk importers need is skipped.
        marked_days = [
            day
            for call in mock_mark_days.call_args_list
            for day in call.kwargs["day_values"]
        ]
        self.assertIn("20260101", [str(day) for day in marked_days])
        mock_calendar.assert_not_called()
        # The new episode still gets its calendar event, scoped to that item.
        new_item = Item.objects.get(source=Sources.GPODDER.value)
        mock_scoped.assert_called_once_with(
            kwargs={"item_ids": [new_item.id]}, countdown=3
        )
        self.assertNotIn(
            ((self.user.id,), {"force": True}),
            [(c.args, c.kwargs) for c in mock_invalidate.call_args_list],
        )
        mock_stats_refresh.assert_not_called()


@patch("integrations.imports.gpodder.gpodder_api.register_device")
@patch("integrations.imports.gpodder.gpodder_api.fetch_episode_actions")
@patch("integrations.imports.gpodder.gpodder_api.fetch_subscriptions")
@patch("integrations.imports.gpodder.gpodder_api.verify_login")
@patch("integrations.imports.gpodder.podcast_rss.fetch_feed_from_rss")
class GPodderPrivateFeedTitleTests(TestCase):
    """A feed with no readable title never names its show after its URL."""

    FEED = "https://feeds.example.com/private/path-secret-abc123/feed.xml?token=query-secret-xyz789"
    SECRETS = ("path-secret-abc123", "path secret abc123", "query-secret-xyz789", "query secret xyz789")

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="owner")
        self.other = get_user_model().objects.create_user(username="other")
        GPodderAccount.objects.create(
            user=self.user,
            server_url=encrypt("https://gpodder.net"),
            username=encrypt("owner"),
            password=encrypt("secret"),
            device_id=f"yamtrack-{self.user.id}",
        )

    def _import(self, mock_fetch_feed, mock_subscriptions, mock_actions, *, actions=()):
        mock_fetch_feed.side_effect = RuntimeError("feed unavailable")
        mock_subscriptions.return_value = [self.FEED] if not actions else []
        mock_actions.return_value = (list(actions), 1)
        gpodder_import.importer(None, self.user, "new")

    def _assert_no_secret(self, text):
        for secret in self.SECRETS:
            self.assertNotIn(secret, text.lower())

    def test_failed_feed_hides_url_from_another_users_api(
        self, mock_fetch_feed, _login, mock_subscriptions, mock_actions, _register
    ):
        self._import(mock_fetch_feed, mock_subscriptions, mock_actions)

        show = PodcastShow.objects.get()
        self.assertEqual(show.title, gpodder_import.UNKNOWN_SHOW_TITLE)
        self._assert_no_secret(f"{show.title} {show.slug}")
        response = self.client.get(
            reverse("api_podcast_show_detail", args=(show.id,)),
            HTTP_X_API_KEY=self.other.token,
        )
        self.assertEqual(response.status_code, 200)
        self._assert_no_secret(response.content.decode())

    def test_play_for_an_unsubscribed_feed_hides_url(
        self, mock_fetch_feed, _login, mock_subscriptions, mock_actions, _register
    ):
        action = {
            "action": "play",
            "podcast": self.FEED,
            "episode": "https://cdn.example.com/ep1.mp3",
            "timestamp": "2026-01-01T12:00:00Z",
            "position": 10,
            "total": 300,
        }
        self._import(mock_fetch_feed, mock_subscriptions, mock_actions, actions=[action])

        show = PodcastShow.objects.get()
        self._assert_no_secret(f"{show.title} {show.slug}")

    def test_failed_feed_keeps_a_genuine_title(
        self, mock_fetch_feed, _login, mock_subscriptions, mock_actions, _register
    ):
        PodcastShow.objects.create(
            podcast_uuid="pc-1",
            title="Real Show",
            slug="real-show",
            rss_feed_url=self.FEED,
        )

        self._import(mock_fetch_feed, mock_subscriptions, mock_actions)

        show = PodcastShow.objects.get()
        self.assertEqual((show.title, show.slug), ("Real Show", "real-show"))

    def test_failed_feed_repairs_a_title_older_imports_derived_from_the_url(
        self, mock_fetch_feed, _login, mock_subscriptions, mock_actions, _register
    ):
        normalized = gpodder_api.normalize_external_url(self.FEED)
        PodcastShow.objects.create(
            podcast_uuid=gpodder_import.show_key_for_feed(normalized),
            title=gpodder_import.legacy_url_title(normalized),
            slug=gpodder_import.legacy_url_slug(normalized),
            rss_feed_url=self.FEED,
        )

        self._import(mock_fetch_feed, mock_subscriptions, mock_actions)

        show = PodcastShow.objects.get()
        self.assertEqual(show.title, gpodder_import.UNKNOWN_SHOW_TITLE)
        self.assertEqual(show.slug, "unknown-podcast")


FEED = "https://example.com/feed.xml"
FEED_ALIAS = "https://example.com/other/feed.xml"
GUID = "e68499bd-e160-486b-a2b4-9f041a25579a"
OLD_URL = "https://audio.example.com/file/CwypghQEGk/episode.mp3"
OLDER_URL = "https://audio.example.com/file/XJUWfCCGzG/episode.mp3"
NEW_URL = "https://audio.example.com/file/UeRZBHmQFv/episode.mp3"
PUBLISHED = datetime(2026, 1, 1, tzinfo=UTC)


def _play(url=OLD_URL, *, feed=FEED, guid=GUID, at="2026-02-01T12:00:00Z"):
    return {
        "action": "play",
        "podcast": feed,
        "episode": url,
        "guid": guid,
        "timestamp": at,
        "position": 300,
        "total": 300,
    }


class GPodderEpisodeIdentityTests(TestCase):
    """Listens attach to the feed's episode by guid, not by exact URL (#2311)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="listener", password="pass"
        )
        GPodderAccount.objects.create(
            user=self.user,
            server_url=encrypt("https://gpodder.net"),
            username=encrypt("listener"),
            password=encrypt("secret"),
            device_id=f"yamtrack-{self.user.id}",
        )

    def _sync(self, actions, *, guid=GUID):
        feed = (
            {"title": "Cybernation"},
            [
                {
                    "title": "Real Episode",
                    "published": PUBLISHED,
                    "duration": 300,
                    "audio_url": NEW_URL,
                    "guid": guid,
                }
            ],
        )
        base = "integrations.imports.gpodder"
        GPodderAccount.objects.update(last_full_resync_at=None)
        with (
            patch(f"{base}.gpodder_api.verify_login"),
            patch(f"{base}.gpodder_api.register_device"),
            patch(
                f"{base}.gpodder_api.fetch_subscriptions", return_value=[FEED]
            ),
            patch(
                f"{base}.gpodder_api.fetch_episode_actions",
                return_value=(actions, 1),
            ),
            patch(f"{base}.podcast_rss.fetch_feed_from_rss", return_value=feed),
            patch(f"{base}.events.tasks.reload_calendar.apply_async"),
        ):
            gpodder_import.importer(None, self.user, "new")

    def _copy(self, url, *, show=None, at="2026-02-01T12:00:00+00:00"):
        """Store what the importer used to create for an unmatched listen."""
        show = show or PodcastShow.objects.get_or_create(
            podcast_uuid=gpodder_import.show_key_for_feed(FEED),
            defaults={"source": Sources.GPODDER.value, "title": "Cybernation"},
        )[0]
        episode = PodcastEpisode.objects.create(
            show=show, episode_uuid=url, audio_url=url, title="Unknown Episode"
        )
        item = Item.objects.create(
            media_id=url,
            source=Sources.GPODDER.value,
            media_type=MediaTypes.PODCAST.value,
            title="Unknown Episode",
        )
        PodcastShowTracker.objects.get_or_create(user=self.user, show=show)
        return Podcast.objects.create(
            user=self.user,
            item=item,
            show=show,
            episode=episode,
            status=Status.COMPLETED.value,
            progress=5,
            played_up_to_seconds=300,
            end_date=datetime.fromisoformat(at),
        )

    def assert_one_listen_on_the_real_episode(self):
        self.assertEqual(
            list(PodcastEpisode.objects.values_list("title", flat=True)),
            ["Real Episode"],
        )
        self.assertEqual(
            list(PodcastShow.objects.values_list("title", flat=True)),
            ["Cybernation"],
        )
        self.assertEqual(Item.objects.get().media_id, GUID)
        self.assertEqual(Podcast.objects.get().episode.episode_uuid, GUID)
        self.assertEqual(PodcastPlay.objects.count(), 1)

    def test_rotated_enclosure_url_matches_by_guid(self):
        self._sync([_play()])

        self.assert_one_listen_on_the_real_episode()

    def test_two_apps_reporting_one_listen_count_it_once(self):
        later = _play(OLDER_URL, at="2026-02-01T12:02:00Z")
        later["position"] = 298

        self._sync([_play(), later])
        self._sync([_play(), later])

        self.assert_one_listen_on_the_real_episode()

    def test_another_url_of_a_subscribed_feed_uses_the_subscription(self):
        gone = _play(
            "https://audio.example.com/gone.mp3",
            feed=FEED_ALIAS,
            guid="11111111-2222-3333-4444-555555555555",
            at="2026-01-15T12:00:00Z",
        )

        self._sync([gone, _play(feed=FEED_ALIAS)])

        self.assertEqual(PodcastShow.objects.get().title, "Cybernation")
        self.assertEqual(Podcast.objects.filter(user=self.user).count(), 2)

    def test_short_guid_alone_does_not_join_another_feed(self):
        self._sync(
            [_play(feed="https://elsewhere.example/rss", guid="1")], guid="1"
        )

        self.assertEqual(PodcastShow.objects.count(), 2)

    def test_resync_folds_existing_copies_without_double_counting(self):
        self._copy(OLD_URL)
        self._copy(OLDER_URL, at="2026-02-01T12:02:00+00:00")
        actions = [_play(), _play(OLDER_URL, at="2026-02-01T12:02:00Z")]

        self._sync(actions)
        self._sync(actions)

        self.assert_one_listen_on_the_real_episode()
        self.assertEqual(
            Podcast.objects.get().end_date, datetime(2026, 2, 1, 12, tzinfo=UTC)
        )

    def test_resync_keeps_separate_listens_and_notes_from_a_copy(self):
        copy = self._copy(OLD_URL)
        Podcast.objects.filter(pk=copy.pk).update(notes="Great one")
        self._copy(OLDER_URL, at="2026-03-01T12:00:00+00:00")

        self._sync([_play(), _play(OLDER_URL, at="2026-03-01T12:00:00Z")])

        self.assertEqual(PodcastPlay.objects.count(), 2)
        self.assertEqual(PodcastEpisode.objects.get().title, "Real Episode")
        self.assertTrue(Podcast.objects.filter(notes="Great one").exists())

    def test_resync_removes_the_placeholder_show(self):
        placeholder = PodcastShow.objects.create(
            podcast_uuid=gpodder_import.show_key_for_feed(FEED_ALIAS),
            source=Sources.GPODDER.value,
            title="Unknown Podcast",
        )
        self._copy(OLD_URL, show=placeholder)

        self._sync([_play(feed=FEED_ALIAS)])

        self.assert_one_listen_on_the_real_episode()
        self.assertEqual(
            PodcastShowTracker.objects.get().show.title, "Cybernation"
        )

    def test_later_action_keeps_a_stored_title_and_date(self):
        url = "https://audio.example.com/gone.mp3"
        self._sync([_play(url, guid="")])
        PodcastEpisode.objects.filter(episode_uuid=url).update(title="My Title")

        self._sync([_play(url, guid="", at="2026-03-01T12:00:00Z")])

        episode = PodcastEpisode.objects.get(episode_uuid=url)
        self.assertEqual(episode.title, "My Title")
        self.assertEqual(episode.published, datetime(2026, 2, 1, 12, tzinfo=UTC))
