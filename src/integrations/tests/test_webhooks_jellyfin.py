import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings, tag
from django.urls import reverse
from django.utils import timezone

from app import live_playback
from app.models import (
    TV,
    Anime,
    CollectionEntry,
    Episode,
    Item,
    ItemProviderLink,
    MediaTypes,
    Movie,
    MoviePlay,
    PlaybackProgress,
    ProgressChange,
    Season,
    Sources,
    Status,
    WatchStateChange,
    WatchStateSequence,
)
from app.models.episode_evidence import EpisodeEvidenceManifest
from app.services.episode_evidence import record_detail, record_listing
from app.services.grouped_anime import GroupedAnimeMatch
from integrations import tasks
from integrations.jellyfin_client import JellyfinClientError
from integrations.models import CollectionSourceState, JellyfinAccount, SourcePage
from integrations.source_sync import upsert_collection_source_state
from integrations.webhooks.jellyfin import (
    JELLYFIN_EPISODE_END_MISSING_KEY,
    JELLYFIN_SERIES_ID_MISSING_KEY,
    JellyfinWebhookProcessor,
    jellyfin_template_outdated,
)


def _episode_catalogue(series_id, episodes, *, provider="tmdb"):
    started = timezone.now()
    record_listing(
        provider,
        series_id,
        1,
        "9500",
        {},
        [(native, number, True) for number, native, _ in episodes],
        valid=True,
        started_at=started,
    )
    for number, native, aliases in episodes:
        record_detail(
            provider,
            series_id,
            1,
            number,
            native,
            [aliases],
            valid=True,
            started_at=started,
        )


class JellyfinWebhookTests(TestCase):
    """Tests for Jellyfin webhook."""

    def setUp(self):
        """Set up test data."""
        self.client = Client()
        self.credentials = {"username": "testuser", "token": "test-token"}
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.url = reverse("jellyfin_webhook", kwargs={"token": "test-token"})

    def tearDown(self):
        """Clear cached playback state created by webhook tests."""
        live_playback.clear_user_playback_state(self.user.id)
        cache.delete(JELLYFIN_SERIES_ID_MISSING_KEY.format(user_id=self.user.id))
        cache.delete(JELLYFIN_EPISODE_END_MISSING_KEY.format(user_id=self.user.id))

    def test_invalid_token(self):
        """Test webhook with invalid token returns 401."""
        url = reverse("jellyfin_webhook", kwargs={"token": "invalid-token"})
        response = self.client.post(url, data={}, content_type="application/json")
        self.assertEqual(response.status_code, 401)

    @tag("network")
    def test_tv_episode_mark_played(self):
        """Test webhook handles TV episode mark played event."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify objects were created
        tv_item = Item.objects.get(media_type=MediaTypes.TV.value, media_id="1668")
        self.assertEqual(tv_item.title, "Friends")

        tv = TV.objects.get(item=tv_item, user=self.user)
        self.assertEqual(tv.status, Status.IN_PROGRESS.value)

        season = Season.objects.get(
            item__media_id="1668",
            item__season_number=1,
        )
        self.assertEqual(season.status, Status.IN_PROGRESS.value)

        episode = Episode.objects.get(
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode.end_date)

    @tag("network")
    def test_movie_mark_played(self):
        """Test webhook handles movie mark played event."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify movie was created and marked as completed
        movie = Movie.objects.get(
            item__media_id="603",
            user=self.user,
        )
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    def test_user_data_saved_rating_creates_statusless_movie(self):
        """A Jellyfin rating creates no watch state for an untracked movie."""
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )

        JellyfinWebhookProcessor().process_payload(
            {
                "Event": "UserDataSaved",
                "Item": {
                    "Type": "Movie",
                    "Name": "The Matrix",
                    "ProviderIds": {"Tmdb": "603"},
                    "UserData": {"Rating": 0},
                },
            },
            self.user,
        )

        movie = Movie.objects.get(item=item, user=self.user)
        self.assertEqual(movie.score, 0)
        self.assertIsNone(movie.status)
        self.assertEqual(movie.progress, 0)
        self.assertFalse(movie.plays.exists())
        self.assertFalse(
            PlaybackProgress.objects.filter(user=self.user, item=item).exists()
        )

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    def test_user_data_saved_rating_creates_statusless_tv(
        self, mock_get_media_metadata
    ):
        """A series rating creates a statusless TV row without watch state."""
        mock_get_media_metadata.return_value = {
            "media_id": "1668",
            "title": "Friends",
            "image": "",
            "provider_external_ids": {},
        }

        JellyfinWebhookProcessor().process_payload(
            {
                "Event": "UserDataSaved",
                "Item": {
                    "Type": "Series",
                    "Name": "Friends",
                    "ProviderIds": {"Tmdb": "1668"},
                    "UserData": {"Rating": 7.5},
                },
            },
            self.user,
        )

        tv = TV.objects.get(item__media_id="1668", user=self.user)
        self.assertEqual(tv.score, 7.5)
        self.assertIsNone(tv.status)
        self.assertEqual(tv.progress, 0)
        self.assertFalse(Episode.objects.exists())
        mock_get_media_metadata.assert_called_once_with(
            MediaTypes.TV.value,
            "1668",
            Sources.TMDB.value,
        )

    def test_user_data_saved_rating_updates_movie_without_changing_watch_state(self):
        """A rating update does not alter an existing movie's watch state."""
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )
        movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=1,
            score=4,
        )

        JellyfinWebhookProcessor().process_payload(
            {
                "Event": "UserDataSaved",
                "Rating": 2.5,
                "Item": {
                    "Type": "Movie",
                    "Name": "The Matrix",
                    "ProviderIds": {"Tmdb": "603"},
                },
            },
            self.user,
        )

        movie.refresh_from_db()
        self.assertEqual(movie.score, 2.5)
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertEqual(movie.progress, 1)

    def _create_rated_show(self, *, with_episode_play):
        """Track Friends S1 (optionally with a play of E1) and rate the show 6."""
        _episode_catalogue("1668", [(1, "85902", {"tvdb": "303821"})])
        item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Friends",
        )
        ItemProviderLink.objects.create(
            item=item,
            provider=Sources.TVDB.value,
            provider_media_id="76669",
            provider_media_type=MediaTypes.TV.value,
        )
        tv = TV.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
        )
        if not with_episode_play:
            return tv, None
        season = Season.objects.create(
            item=Item.objects.create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title="Friends",
                season_number=1,
            ),
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        with patch(
            "app.providers.services.get_media_metadata",
            return_value={"season/1": {"episodes": [{}, {}]}},
        ):
            episode = Episode.objects.create(
                item=Item.objects.create(
                    media_id="1668",
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.EPISODE.value,
                    title="The One Where Monica Gets a Roommate",
                    provider_episode_id="85902",
                    season_number=1,
                    episode_number=1,
                ),
                related_season=season,
                end_date=datetime(2026, 9, 1, 20, 0, tzinfo=UTC),
            )
        return tv, episode

    def _episode_rating_payload(self, rating):
        return {
            "Event": "UserDataSaved",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "SeriesName": "Friends",
                "ProviderIds": {"Tvdb": "303821"},
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "UserData": {"Rating": rating},
            },
        }

    @patch(
        "integrations.webhooks.jellyfin.services.get_media_metadata",
        return_value={"episode_ids": {"tmdb": "85902", "tvdb": "303821"}},
    )
    @patch(
        "app.providers.tmdb.find",
        return_value={
            "tv_episode_results": [
                {"show_id": 1668, "season_number": 1, "episode_number": 1}
            ]
        },
    )
    @patch("app.models.tv.TV._start_next_available_season")
    def test_user_data_saved_episode_rating_rates_the_episode(
        self,
        _mock_start_next_available_season,
        _find,
        _metadata,
    ):
        """An episode rating lands on the episode and leaves the show's score."""
        tv, episode = self._create_rated_show(with_episode_play=True)

        JellyfinWebhookProcessor().process_payload(
            self._episode_rating_payload(8.0),
            self.user,
        )

        episode.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual(episode.score, 8)
        self.assertEqual(tv.score, 6)
        self.assertEqual(tv.status, Status.IN_PROGRESS.value)

        # A second episode rating replaces the first instead of the show's.
        JellyfinWebhookProcessor().process_payload(
            self._episode_rating_payload(7.5),
            self.user,
        )
        episode.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual(episode.score, 7.5)
        self.assertEqual(tv.score, 6)

    @patch(
        "integrations.webhooks.jellyfin.services.get_media_metadata",
        return_value={"episode_ids": {"tmdb": "85902", "tvdb": "303821"}},
    )
    @patch(
        "app.providers.tmdb.find",
        return_value={
            "tv_episode_results": [
                {"show_id": 1668, "season_number": 1, "episode_number": 1}
            ]
        },
    )
    @patch("app.models.tv.TV._start_next_available_season")
    def test_user_data_saved_rating_for_unwatched_episode_is_ignored(
        self,
        _mock_start_next_available_season,
        _find,
        _metadata,
    ):
        """Rating an episode with no play neither creates one nor rates the show."""
        tv, _ = self._create_rated_show(with_episode_play=False)

        JellyfinWebhookProcessor().process_payload(
            self._episode_rating_payload(8.0),
            self.user,
        )

        tv.refresh_from_db()
        self.assertEqual(tv.score, 6)
        self.assertFalse(Episode.objects.exists())

    @patch("app.models.tv.TV._start_next_available_season")
    def test_user_data_saved_series_rating_rates_the_show(
        self,
        _mock_start_next_available_season,
    ):
        """A series rating is still stored on the TV tracker."""
        tv, _ = self._create_rated_show(with_episode_play=False)

        JellyfinWebhookProcessor().process_payload(
            {
                "Event": "UserDataSaved",
                "Item": {
                    "Type": "Series",
                    "Name": "Friends",
                    "ProviderIds": {"Tvdb": "76669"},
                    "UserData": {"Rating": 9.0},
                },
            },
            self.user,
        )

        tv.refresh_from_db()
        self.assertEqual(tv.score, 9.0)
        self.assertEqual(tv.status, Status.IN_PROGRESS.value)
        self.assertFalse(Episode.objects.exists())

    def test_user_data_saved_rating_ignores_invalid_values(self):
        """Missing and out-of-range ratings do not create tracker rows."""
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )
        processor = JellyfinWebhookProcessor()

        for rating in (None, True, "not-a-rating", -0.1, 10.1):
            with self.subTest(rating=rating):
                processor.process_payload(
                    {
                        "Event": "UserDataSaved",
                        "Item": {
                            "Type": "Movie",
                            "ProviderIds": {"Tmdb": "603"},
                            "UserData": {"Rating": rating},
                        },
                    },
                    self.user,
                )

        self.assertFalse(Movie.objects.filter(item=item, user=self.user).exists())

    @patch("app.providers.tmdb.movie")
    @patch("app.models.Movie.process_status")
    def test_movie_mark_played_uses_jellyfin_last_played_date(
        self,
        _mock_process_status,
        mock_movie,
    ):
        """Completed Jellyfin plays retain Jellyfin's actual completion time."""
        mock_movie.return_value = {
            "title": "The Matrix",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {
                    "Played": True,
                    "LastPlayedDate": "2026-08-06T15:30:00.0000000Z",
                },
            },
        }

        JellyfinWebhookProcessor().process_payload(payload, self.user)

        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(
            movie.end_date,
            datetime(2026, 8, 6, 15, 30, tzinfo=UTC),
        )

    def _play_then_backdate(self, movie_payload, minutes_ago):
        """Send Play, then move the Now Playing session start back in time."""
        processor = JellyfinWebhookProcessor()
        processor.process_payload({**movie_payload, "Event": "Play"}, self.user)
        state = cache.get(live_playback._cache_key(self.user.id))
        started = timezone.now().replace(second=0, microsecond=0) - timedelta(
            minutes=minutes_ago,
        )
        state["started_at_ts"] = int(started.timestamp())
        live_playback.set_user_playback_state(self.user.id, state)
        return processor, started

    @patch("app.providers.tmdb.movie")
    def test_movie_stop_uses_play_time_as_start_date(self, mock_movie):
        """A skim-then-stop row starts when Play arrived, not when Stop did (#1482)."""
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        payload = {
            "PlaybackPositionTicks": "2382910000",
            "Item": {
                "Id": "jf-1",
                "Name": "Zombie",
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "7219"},
                "UserData": {"Played": False},
            },
        }
        processor, started = self._play_then_backdate(payload, 21)

        processor.process_payload({**payload, "Event": "Stop"}, self.user)

        movie = Movie.objects.get(item__media_id="7219", user=self.user)
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertEqual(movie.start_date, started)

    @patch("app.providers.tmdb.movie")
    def test_movie_watched_in_one_sitting_has_start_and_end_date(self, mock_movie):
        """A completed one-sitting watch keeps the Play time as its start (#1482)."""
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        payload = {
            "PlaybackPositionTicks": "54000000000",
            "Item": {
                "Id": "jf-1",
                "Name": "Zombie",
                "Type": "Movie",
                "RunTimeTicks": "54000000000",
                "ProviderIds": {"Tmdb": "7219"},
                "UserData": {"Played": True},
            },
        }
        processor, started = self._play_then_backdate(payload, 90)

        processor.process_payload({**payload, "Event": "Stop"}, self.user)

        movie = Movie.objects.get(item__media_id="7219", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.start_date, started)
        self.assertGreater(movie.end_date, movie.start_date)

    @patch("app.providers.tmdb.movie")
    def test_late_pause_from_the_same_second_does_not_undo_a_completed_stop(
        self,
        mock_movie,
    ):
        """A Stop's receipt time reaches the durable row, not just the card.

        Pause writes durable progress; Play does not, so Pause is the late
        event that can reset a completion.
        """
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        item = {
            "Id": "jf-order",
            "Name": "Zombie",
            "Type": "Movie",
            "RunTimeTicks": "54000000000",
            "ProviderIds": {"Tmdb": "7219"},
        }
        second = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
        stop_received = second + timedelta(milliseconds=900)

        def send(event, ticks, played, received, event_id):
            tasks.process_webhook(
                "jellyfin",
                {
                    "Event": event,
                    "PlaybackPositionTicks": ticks,
                    "Item": {**item, "UserData": {"Played": played}},
                },
                self.user.id,
                received_at=received.isoformat(),
                event_id=event_id,
            )

        send("Play", "0", False, second - timedelta(seconds=60), "jf-play")
        send("Stop", "53000000000", True, stop_received, "jf-stop")
        movie = Movie.objects.get(item__media_id="7219", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)

        # Received before the Stop, processed after it.
        send(
            "Pause",
            "16200000000",
            False,
            second + timedelta(milliseconds=100),
            "jf-pause-late",
        )

        progress = PlaybackProgress.objects.get(user=self.user, item=movie.item)
        self.assertTrue(progress.completed)
        self.assertEqual(progress.position_seconds, 5300)
        self.assertEqual(progress.last_event_at, stop_received)
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["status"], live_playback.PLAYBACK_STATUS_STOPPED)
        self.assertEqual(state["event_ts"], stop_received.timestamp())

    def _send_ordered_movie_event(self, event, received, *, ticks=None, played=False):
        """Run one queued Jellyfin movie event through the webhook worker."""
        payload = {
            "Event": event,
            "Item": {
                "Id": "jf-order",
                "Name": "Zombie",
                "Type": "Movie",
                "RunTimeTicks": "54000000000",
                "ProviderIds": {"Tmdb": "7219"},
                "UserData": {"Played": played},
            },
        }
        if ticks is not None:
            payload["PlaybackPositionTicks"] = ticks
        tasks.process_webhook(
            "jellyfin",
            payload,
            self.user.id,
            received_at=received.isoformat(),
            event_id=f"jf-{event.lower()}-{received.timestamp()}",
        )

    def _paused_movie_progress(self, second):
        """Play, then pause at 1620s received at ``second``; return the row.

        A pause only stores progress against an Item that already exists.
        """
        item = Item.objects.create(
            media_id="7219",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Zombie",
            image="",
        )
        self._send_ordered_movie_event(
            "Play", second - timedelta(seconds=60), ticks="0"
        )
        self._send_ordered_movie_event("Pause", second, ticks="16200000000")
        return PlaybackProgress.objects.get(user=self.user, item=item)

    @patch("app.providers.tmdb.movie")
    def test_older_completed_stop_does_not_close_newer_progress(self, mock_movie):
        """Watching closes the resume point only in receipt order.

        The Stop marks the movie watched before its own progress write is
        checked, so the closure must check the receipt time itself.
        """
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        WatchStateSequence.objects.update_or_create(
            user=self.user,
            defaults={"emit_changes": True},
        )
        second = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
        pause_received = second + timedelta(milliseconds=900)
        before = self._paused_movie_progress(pause_received)
        changes = ProgressChange.objects.filter(user=self.user, item=before.item)
        change_count = changes.count()

        # Received before the Pause, processed after it.
        self._send_ordered_movie_event(
            "Stop",
            second + timedelta(milliseconds=100),
            ticks="53000000000",
            played=True,
        )

        after = PlaybackProgress.objects.get(pk=before.pk)
        self.assertFalse(after.completed)
        self.assertEqual(after.position_seconds, 1620)
        self.assertEqual(after.duration_seconds, before.duration_seconds)
        self.assertEqual(after.last_event_at, pause_received)
        self.assertEqual(after.updated_at, before.updated_at)
        self.assertEqual(changes.count(), change_count)

    @patch("app.providers.tmdb.movie")
    def test_mark_played_keeps_its_receipt_time_against_a_late_pause(
        self,
        mock_movie,
    ):
        """MarkPlayed has no playback context; its closure still carries the clock."""
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        self.user.jellyfin_mark_played_enabled = True
        self.user.save(update_fields=["jellyfin_mark_played_enabled"])
        second = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
        progress = self._paused_movie_progress(second)
        marked_received = second + timedelta(milliseconds=900)

        self._send_ordered_movie_event("MarkPlayed", marked_received, played=True)
        self._send_ordered_movie_event(
            "Pause",
            second + timedelta(milliseconds=500),
            ticks="17000000000",
        )

        progress.refresh_from_db()
        self.assertTrue(progress.completed)
        self.assertEqual(progress.position_seconds, 1620)
        self.assertEqual(progress.last_event_at, marked_received)

    @patch("app.providers.tmdb.movie")
    def test_completed_stop_without_position_keeps_its_receipt_time(
        self,
        mock_movie,
    ):
        """A Stop with no position writes no progress, only the closure."""
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        second = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
        progress = self._paused_movie_progress(second)
        stop_received = second + timedelta(milliseconds=900)

        self._send_ordered_movie_event("Stop", stop_received, played=True)
        self._send_ordered_movie_event(
            "Pause",
            second + timedelta(milliseconds=500),
            ticks="17000000000",
        )

        progress.refresh_from_db()
        self.assertEqual(
            Movie.objects.get(item=progress.item, user=self.user).status,
            Status.COMPLETED.value,
        )
        self.assertTrue(progress.completed)
        self.assertEqual(progress.position_seconds, 1620)
        self.assertEqual(progress.last_event_at, stop_received)

    def _watched_movie_history(self, item):
        """Count the play, history and feed rows a repeated completion must not add."""
        return (
            Movie.objects.filter(user=self.user, item=item).count(),
            Movie.history.count(),
            MoviePlay.objects.filter(movie__user=self.user).count(),
            ProgressChange.objects.filter(user=self.user, item=item).count(),
            WatchStateChange.objects.filter(user=self.user).count(),
        )

    def _assert_repeated_completion_keeps_its_receipt_time(self, event, **kwargs):
        """A completion deduplicated against the watched movie still moves the clock.

        Nothing is saved for the repeat, so no signal closes the resume point;
        without its receipt time a pause received in between reopens the title.
        """
        WatchStateSequence.objects.update_or_create(
            user=self.user,
            defaults={"emit_changes": True},
        )
        second = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
        item = Item.objects.create(
            media_id="7219",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Zombie",
            image="",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=timezone.now(),
        )
        before = PlaybackProgress.objects.create(
            user=self.user,
            item=item,
            position_seconds=5300,
            duration_seconds=5400,
            completed=True,
            last_event_at=second,
        )
        history = self._watched_movie_history(item)
        repeated_received = second + timedelta(milliseconds=900)

        self._send_ordered_movie_event(event, repeated_received, played=True, **kwargs)

        progress = PlaybackProgress.objects.get(pk=before.pk)
        self.assertTrue(progress.completed)
        self.assertEqual(progress.position_seconds, 5300)
        self.assertEqual(progress.duration_seconds, 5400)
        self.assertEqual(progress.last_event_at, repeated_received)
        self.assertEqual(progress.updated_at, before.updated_at)
        self.assertEqual(self._watched_movie_history(item), history)

        # Received between the two completions, processed after both.
        self._send_ordered_movie_event(
            "Pause",
            second + timedelta(milliseconds=500),
            ticks="17000000000",
        )

        progress.refresh_from_db()
        self.assertTrue(progress.completed)
        self.assertEqual(progress.position_seconds, 5300)
        self.assertEqual(progress.last_event_at, repeated_received)
        self.assertEqual(progress.updated_at, before.updated_at)
        self.assertEqual(self._watched_movie_history(item), history)

    @patch("app.providers.tmdb.movie")
    def test_repeated_mark_played_keeps_its_receipt_time(self, mock_movie):
        """MarkPlayed on a watched movie adds no play but still dates the closure."""
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        self.user.jellyfin_mark_played_enabled = True
        self.user.save(update_fields=["jellyfin_mark_played_enabled"])

        self._assert_repeated_completion_keeps_its_receipt_time("MarkPlayed")

    @patch("app.providers.tmdb.movie")
    def test_repeated_completed_stop_without_position_keeps_its_receipt_time(
        self,
        mock_movie,
    ):
        """A duplicate played Stop with no position writes only the clock."""
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }

        self._assert_repeated_completion_keeps_its_receipt_time("Stop")

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_repeated_episode_mark_played_keeps_its_receipt_time(
        self,
        mock_find,
        mock_tv_with_seasons,
    ):
        """The episode path deduplicates its own plays and must date the closure too."""
        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": 1416, "season_number": 4, "episode_number": 4},
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "1416",
            "title": "Grey's Anatomy",
            "image": "",
            "season/4": {
                "image": "",
                "episodes": [{"episode_number": 4, "runtime": 45}],
            },
            "related": {"seasons": [{"season_number": 4}]},
        }
        self.user.jellyfin_mark_played_enabled = True
        self.user.save(update_fields=["jellyfin_mark_played_enabled"])
        WatchStateSequence.objects.update_or_create(
            user=self.user,
            defaults={"emit_changes": True},
        )

        def send(event, received, *, ticks=None, played=False):
            payload = {
                "Event": event,
                "Item": {
                    "Id": "jf-episode",
                    "Name": "Episode Four",
                    "Type": "Episode",
                    "SeriesName": "Grey's Anatomy",
                    "ParentIndexNumber": 4,
                    "IndexNumber": 4,
                    "RunTimeTicks": "27000000000",
                    "ProviderIds": {"Tvdb": "301234"},
                    "UserData": {"Played": played},
                },
            }
            if ticks is not None:
                payload["PlaybackPositionTicks"] = ticks
            tasks.process_webhook(
                "jellyfin",
                payload,
                self.user.id,
                received_at=received.isoformat(),
                event_id=f"jf-episode-{event.lower()}-{received.timestamp()}",
            )

        second = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
        send("Stop", second - timedelta(seconds=60), played=True)
        episode = Episode.objects.get(related_season__user=self.user)
        before = PlaybackProgress.objects.create(
            user=self.user,
            item=episode.item,
            position_seconds=2600,
            duration_seconds=2700,
            completed=True,
            last_event_at=second,
        )

        def history():
            return (
                Episode.objects.filter(related_season__user=self.user).count(),
                ProgressChange.objects.filter(user=self.user).count(),
                WatchStateChange.objects.filter(user=self.user).count(),
            )

        counts = history()
        marked_received = second + timedelta(milliseconds=900)

        send("MarkPlayed", marked_received, played=True)

        progress = PlaybackProgress.objects.get(pk=before.pk)
        self.assertTrue(progress.completed)
        self.assertEqual(progress.last_event_at, marked_received)
        self.assertEqual(progress.updated_at, before.updated_at)
        self.assertEqual(history(), counts)

        send("Pause", second + timedelta(milliseconds=500), ticks="17000000000")

        progress.refresh_from_db()
        self.assertTrue(progress.completed)
        self.assertEqual(progress.position_seconds, 2600)
        self.assertEqual(progress.last_event_at, marked_received)
        self.assertEqual(history(), counts)

    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.movie")
    def test_imdb_only_movie_stop_still_finds_the_play_session(
        self,
        mock_movie,
        mock_find,
    ):
        """The Play state has no TMDB id; the Jellyfin item id still matches it."""
        mock_find.return_value = {"movie_results": [{"id": 7219}]}
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        payload = {
            "PlaybackPositionTicks": "2382910000",
            "Item": {
                "Id": "jf-1",
                "Name": "Zombie",
                "Type": "Movie",
                "ProviderIds": {"Imdb": "tt0080057"},
                "UserData": {"Played": False},
            },
        }
        processor, started = self._play_then_backdate(payload, 21)

        processor.process_payload({**payload, "Event": "Stop"}, self.user)

        movie = Movie.objects.get(item__media_id="7219", user=self.user)
        self.assertEqual(movie.start_date, started)

    @patch("app.providers.tmdb.movie")
    def test_movie_stop_without_play_falls_back_to_stop_time(self, mock_movie):
        """With no Now Playing session (e.g. a restart), behaviour is unchanged."""
        mock_movie.return_value = {
            "title": "Zombie",
            "image": "",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        payload = {
            "Event": "Stop",
            "PlaybackPositionTicks": "2382910000",
            "Item": {
                "Id": "jf-1",
                "Name": "Zombie",
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "7219"},
                "UserData": {"Played": False},
            },
        }

        JellyfinWebhookProcessor().process_payload(payload, self.user)

        movie = Movie.objects.get(item__media_id="7219", user=self.user)
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertIsNotNone(movie.start_date)

    @tag("network")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.find")
    def test_anime_movie_mark_played(self, mock_tmdb_find, mock_mal_anime):
        """Test webhook handles movie mark played event."""
        mock_tmdb_find.return_value = {
            "movie_results": [{"id": 10494}],
        }
        mock_mal_anime.return_value = {
            "media_id": "437",
            "title": "Perfect Blue",
            "image": "https://example.com/perfect-blue.jpg",
            "max_progress": 1,
        }
        payload = {
            "Event": "Stop",
            "Item": {
                "Name": "Perfect Blue",
                "ProductionYear": 1997,
                "Type": "Movie",
                "ProviderIds": {"Imdb": "tt0156887"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify movie was created and marked as completed
        movie = Anime.objects.get(
            item__media_id="437",
            user=self.user,
        )
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_anime_episode_mark_played(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_fetch_mapping_data,
    ):
        """Test webhook handles anime episode mark played event."""
        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": 209867, "season_number": 1, "episode_number": 1},
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "209867",
            "title": "Frieren: Beyond Journey's End",
            "tvdb_id": 424536,
            "season/1": {"episodes": [{"episode_number": 1}]},
        }
        mock_fetch_mapping_data.return_value = {
            "tvdb_show:424536:s1": {"mal:52991": {"1-28": "1-28"}},
        }
        mock_mal_anime.return_value = {
            "media_id": "52991",
            "title": "Sousou no Frieren",
            "image": "https://example.com/frieren.jpg",
            "max_progress": 28,
        }
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The Journey's End",
                "ProviderIds": {
                    "Tvdb": "9350138",
                    "Imdb": "tt23861604",
                },
                "UserData": {"Played": True},
                "SeriesName": "Frieren: Beyond Journey's End",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify anime was created and marked as in progress
        anime = Anime.objects.get(
            item__media_id="52991",
            user=self.user,
        )
        self.assertEqual(anime.status, Status.IN_PROGRESS.value)
        self.assertEqual(anime.progress, 1)

    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_anime_episode_prefers_tmdb_mapping_for_later_season(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
    ):
        """TMDB grouped-anime mappings should win when TVDB mapping disagrees."""
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 12345,
                    "season_number": 2,
                    "episode_number": 11,
                },
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Hell's Paradise",
            "tvdb_id": "402474",
            "season/2": {"episodes": [{"episode_number": 11}]},
        }
        # AniBridge v3 only carries the (wrong for this grouped show) TVDB
        # season mapping; the correct TMDB-season mapping is a stored
        # provider link, which the webhook must prefer.
        mock_load_mapping_data.return_value = {
            "tvdb_show:402474:s2": {"mal:46569": {"1-12": "1-12"}},
        }
        grouped_item = Item.objects.create(
            media_id="60067",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Hell's Paradise 2nd Season",
            image="https://example.com/hells-paradise-s2.jpg",
        )
        ItemProviderLink.objects.create(
            item=grouped_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="12345",
            season_number=2,
            episode_offset=0,
        )

        def mal_side_effect(media_id):
            if str(media_id) == "60067":
                return {
                    "media_id": "60067",
                    "title": "Hell's Paradise 2nd Season",
                    "image": "https://example.com/hells-paradise-s2.jpg",
                    "max_progress": 12,
                }
            if str(media_id) == "46569":
                return {
                    "media_id": "46569",
                    "title": "Hell's Paradise",
                    "image": "https://example.com/hells-paradise-s1.jpg",
                    "max_progress": 13,
                }
            msg = f"Unexpected MAL ID requested: {media_id}"
            raise AssertionError(msg)

        mock_mal_anime.side_effect = mal_side_effect

        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode 11",
                "ProviderIds": {
                    "Tmdb": "12345",
                    "Tvdb": "402474",
                },
                "UserData": {"Played": True},
                "SeriesName": "Hell's Paradise",
                "ParentIndexNumber": 2,
                "IndexNumber": 11,
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        anime = Anime.objects.get(item__media_id="60067", user=self.user)
        self.assertEqual(anime.status, Status.IN_PROGRESS.value)
        self.assertEqual(anime.progress, 11)
        self.assertFalse(
            Anime.objects.filter(item__media_id="46569", user=self.user).exists(),
        )

    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_tv_episode")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_anime_episode_falls_back_to_tv_when_mapping_progress_is_impossible(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
        mock_handle_tv_episode,
    ):
        """Impossible anime progress should not create a bogus flat anime entry."""
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 12345,
                    "season_number": 2,
                    "episode_number": 11,
                },
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Hell's Paradise",
            "tvdb_id": "402474",
            "season/2": {"episodes": [{"episode_number": 11}]},
        }
        # Season 2 mapping only covers episodes 14+, so episode 11 cannot be
        # mapped to a valid MAL episode.
        mock_load_mapping_data.return_value = {
            "tvdb_show:402474:s2": {"mal:46569": {"14-25": "1-12"}},
        }
        mock_mal_anime.return_value = {
            "media_id": "46569",
            "title": "Hell's Paradise",
            "image": "https://example.com/hells-paradise-s1.jpg",
            "max_progress": 13,
        }

        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode 11",
                "ProviderIds": {
                    "Tvdb": "402474",
                },
                "UserData": {"Played": True},
                "SeriesName": "Hell's Paradise",
                "ParentIndexNumber": 2,
                "IndexNumber": 11,
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Anime.objects.count(), 0)
        mock_handle_tv_episode.assert_called_once()
        self.assertEqual(
            mock_handle_tv_episode.call_args.args[:3],
            (12345, 2, 11),
        )

    @override_settings(TVDB_API_KEY="")
    @patch("app.services.grouped_anime.classify_tv_metadata")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_later_play_stays_in_moved_tv_library(
        self, mock_find, mock_seasons, _mock_mappings, mock_classify,
    ):
        mock_find.return_value = {"tv_episode_results": [], "tv_results": [{"id": 12345}]}
        mock_seasons.return_value = {
            "media_id": "12345", "title": "Moved Show", "tvdb_id": "402474",
            "image": "https://example.com/show.jpg",
            "season/1": {"image": "https://example.com/season.jpg", "episodes": [
                {"episode_number": 1}, {"episode_number": 2}, {"episode_number": 3},
                {"episode_number": 4},
            ]},
        }
        mock_classify.return_value = GroupedAnimeMatch(
            decision="move", reason="test", tmdb_id="12345", tvdb_id="402474",
        )
        item = Item.objects.create(
            media_id="12345", source=Sources.TMDB.value, media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value, title="Moved Show",
        )
        tv = TV(item=item, user=self.user, status=Status.IN_PROGRESS.value)
        tv.save_base()
        season_item = Item.objects.create(
            media_id="12345", source=Sources.TMDB.value, media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.TV.value, season_number=1, title="Season",
        )
        season = Season(item=season_item, user=self.user, related_tv=tv)
        season.save_base()
        episode_item, _ = Item.objects.get_or_create(
            media_id="12345", source=Sources.TMDB.value, media_type=MediaTypes.EPISODE.value,
            library_media_type=MediaTypes.TV.value, season_number=1, episode_number=1,
            defaults={"title": "Episode 1"},
        )
        Episode(item=episode_item, related_season=season).save_base()
        payload = {"Event": "Stop", "Item": {
            "Type": "Episode", "Name": "Episode 2",
            "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
            "UserData": {"Played": True}, "SeriesName": "Moved Show",
            "ParentIndexNumber": 1, "IndexNumber": 2,
        }}
        for episode_number, enabled in enumerate((True, False), start=2):
            with self.subTest(anime_enabled=enabled):
                payload["Item"]["IndexNumber"] = episode_number
                self.user.anime_enabled = enabled
                self.user.anime_metadata_source_default = Sources.TMDB.value
                self.user.save(update_fields=["anime_enabled", "anime_metadata_source_default"])
                before = Episode.objects.filter(related_season__related_tv=tv).count()
                response = self.client.post(self.url, data=json.dumps(payload), content_type="application/json")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
                self.assertEqual(TV.objects.get(user=self.user).item_id, item.pk)
                self.assertTrue(Episode.objects.filter(related_season__related_tv=tv, item__episode_number=episode_number).exists())
                self.assertGreater(Episode.objects.filter(related_season__related_tv=tv).count(), before)

    @override_settings(TVDB_API_KEY="")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_anime_episode_beyond_mal_cour_does_not_create_tv_row(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
    ):
        """Episodes past the MAL cour must not spawn a second TV-library row.

        Regression for discussion #967: an open-ended AniBridge range maps every
        episode through, so episode 13 of a 12-episode MAL entry reaches
        ``_handle_anime``, which refuses it. The refusal must not fall through
        to a plain TV row, or the show accrues progress in both libraries.
        """
        # Jellyfin sends the episode's TVDB id, which TMDB resolves to its show.
        mock_find.return_value = {
            "tv_episode_results": [{"show_id": 12345}],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Absolute Numbering Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/1": {
                "episodes": [
                    {"episode_number": 5},
                    {"episode_number": 13},
                ],
            },
        }
        # Open-ended range: every episode maps straight through to MAL.
        mock_load_mapping_data.return_value = {
            "tvdb_show:402474:s1": {"mal:46569": {"1-": "1-"}},
        }
        mock_mal_anime.return_value = {
            "media_id": "46569",
            "title": "Absolute Numbering Show",
            "image": "https://example.com/anime.jpg",
            "max_progress": 12,
        }

        def _payload(episode_number):
            return {
                "Event": "Stop",
                "Item": {
                    "Type": "Episode",
                    "Name": f"Episode {episode_number}",
                    "ProviderIds": {"Tvdb": "402474"},
                    "UserData": {"Played": True},
                    "SeriesName": "Absolute Numbering Show",
                    "ParentIndexNumber": 1,
                    "IndexNumber": episode_number,
                },
            }

        # Inside the cour: lands in the Anime library.
        response = self.client.post(
            self.url,
            data=json.dumps(_payload(5)),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Anime.objects.filter(user=self.user).count(), 1)

        # Past the cour: must stay in the Anime library, not open a TV row.
        response = self.client.post(
            self.url,
            data=json.dumps(_payload(13)),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)

        self.assertEqual(Anime.objects.filter(user=self.user).count(), 1)
        self.assertEqual(
            TV.objects.filter(user=self.user).count(),
            0,
            "episode past the MAL cour opened a duplicate TV-library row",
        )
        self.assertEqual(
            Item.objects.filter(
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                media_id="12345",
            ).count(),
            0,
        )

    @override_settings(TVDB_API_KEY="")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_anime_episode_sticks_to_flat_mal_home_when_mapping_misses_season(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
    ):
        """A season the mapping does not cover must not leak into TV Shows.

        Regression for discussion #967: the user already tracks this show in
        the Anime library as a flat MAL entry. A later season with no mapping
        previously fell through and opened a second, TV-library row.
        """
        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Multi Cour Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/2": {"episodes": [{"episode_number": 3}]},
        }
        # Only season 1 is mapped; season 2 has no MAL entry available.
        mock_load_mapping_data.return_value = {
            "tvdb_show:402474:s1": {"mal:46569": {"1-12": "1-12"}},
        }
        mock_mal_anime.return_value = {
            "media_id": "46569",
            "title": "Multi Cour Show",
            "image": "https://example.com/anime.jpg",
            "max_progress": 12,
        }

        # The user's existing Anime-library home for this show.
        anime_item = Item.objects.create(
            media_id="46569",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Multi Cour Show",
            image="https://example.com/anime.jpg",
        )
        ItemProviderLink.objects.create(
            item=anime_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="12345",
            season_number=1,
            episode_offset=0,
        )
        Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=12,
        )

        response = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "Event": "Stop",
                    "Item": {
                        "Type": "Episode",
                        "Name": "Episode 3",
                        "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                        "UserData": {"Played": True},
                        "SeriesName": "Multi Cour Show",
                        "ParentIndexNumber": 2,
                        "IndexNumber": 3,
                    },
                },
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            TV.objects.filter(user=self.user).count(),
            0,
            "unmapped season leaked into the TV library",
        )

    @override_settings(TVDB_API_KEY="")
    @patch("app.services.grouped_anime.classify_tv_metadata")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_provider_switch_keeps_new_season_on_flat_mal_home(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
        mock_classify,
    ):
        """Changing the Anime Provider must not open a second home for a show.

        The grouped fast path used to run before the existing-home lookup, so
        a user who switched from MAL to TVDB saw the next season appear as a
        new show with only that season's progress (#1698).
        """
        self.user.anime_enabled = True
        self.user.anime_metadata_source_default = Sources.TVDB.value
        self.user.save()

        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Split Cour Show",
            "image": "https://example.com/show.jpg",
            "genres": ["Animation"],
            "tvdb_id": "402474",
            "season/2": {"episodes": [{"episode_number": 1}]},
        }
        mock_load_mapping_data.return_value = {
            "tvdb_show:402474:s1": {"mal:46569": {"1-12": "1-12"}},
            "tvdb_show:402474:s2": {"mal:46569": {"1-12": "13-24"}},
        }
        mock_mal_anime.return_value = {
            "media_id": "46569",
            "title": "Split Cour Show",
            "image": "https://example.com/anime.jpg",
            "max_progress": 24,
        }
        mock_classify.return_value = GroupedAnimeMatch(
            decision="move",
            reason="exact_external_id_and_animation_genre",
            tmdb_id="12345",
            tvdb_id="402474",
            mal_ids=("46569",),
        )

        anime_item = Item.objects.create(
            media_id="46569",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Split Cour Show",
            image="https://example.com/anime.jpg",
        )
        ItemProviderLink.objects.create(
            item=anime_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="12345",
            season_number=1,
            episode_offset=0,
        )
        anime = Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=12,
        )

        response = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "Event": "Stop",
                    "Item": {
                        "Type": "Episode",
                        "Name": "Episode 1",
                        "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                        "UserData": {"Played": True},
                        "SeriesName": "Split Cour Show",
                        "ParentIndexNumber": 2,
                        "IndexNumber": 1,
                    },
                },
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            TV.objects.filter(user=self.user).count(),
            0,
            "switching provider opened a second home for the same show",
        )
        anime.refresh_from_db()
        self.assertEqual(anime.progress, 13)
        self.assertEqual(
            Anime.objects.filter(user=self.user).count(),
            1,
        )

    @override_settings(TVDB_API_KEY="")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_tv_bucket_row_does_not_take_episodes_from_flat_mal_home(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
    ):
        """A stray TV-library row must not capture a flat MAL anime's episodes.

        A Plex show rating creates a TV row for a show the user tracks as flat
        MAL anime; later watches went to that row, invisible to the anime
        details page and to MAL sync.
        """
        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Flat Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/1": {"episodes": [{"episode_number": 9}]},
        }
        mock_load_mapping_data.return_value = {}
        mock_mal_anime.return_value = {
            "media_id": "35078",
            "title": "Flat Show",
            "image": "https://example.com/anime.jpg",
            "max_progress": 12,
        }

        tv_item = Item.objects.create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Flat Show",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        anime_item = Item.objects.create(
            media_id="35078",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Flat Show",
            image="https://example.com/anime.jpg",
        )
        ItemProviderLink.objects.create(
            item=anime_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="12345",
        )
        anime = Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=8,
        )

        response = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "Event": "Stop",
                    "Item": {
                        "Type": "Episode",
                        "Name": "Episode 9",
                        "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                        "UserData": {"Played": True},
                        "SeriesName": "Flat Show",
                        "ParentIndexNumber": 1,
                        "IndexNumber": 9,
                    },
                },
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        anime.refresh_from_db()
        self.assertEqual(anime.progress, 9)
        self.assertFalse(Season.objects.filter(related_tv=tv).exists())

    @override_settings(TVDB_API_KEY="")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_tv_row_with_history_keeps_episodes_beside_a_flat_mal_entry(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
    ):
        """A show really tracked in the TV library keeps its episodes.

        Regression: a flat MAL entry linked to the same show (an OVA, one cour)
        took every later scrobble away from the user's TV row.
        """
        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Flat Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/1": {"episodes": [{"episode_number": 9}]},
        }
        mock_load_mapping_data.return_value = {}
        mock_mal_anime.return_value = {
            "media_id": "35078",
            "title": "Flat Show",
            "image": "https://example.com/anime.jpg",
            "max_progress": 12,
        }

        tv_item = Item.objects.create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Flat Show",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season = Season.objects.create(
            item=Item.objects.create(
                media_id="12345",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                season_number=1,
                library_media_type=MediaTypes.TV.value,
                title="Flat Show",
            ),
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        Episode.objects.create(
            item=Item.objects.create(
                media_id="12345",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=8,
                library_media_type=MediaTypes.TV.value,
                title="Episode 8",
            ),
            related_season=season,
        )
        anime_item = Item.objects.create(
            media_id="35078",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Flat Show",
            image="https://example.com/anime.jpg",
        )
        ItemProviderLink.objects.create(
            item=anime_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="12345",
        )
        anime = Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=8,
        )

        response = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "Event": "Stop",
                    "Item": {
                        "Type": "Episode",
                        "Name": "Episode 9",
                        "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                        "UserData": {"Played": True},
                        "SeriesName": "Flat Show",
                        "ParentIndexNumber": 1,
                        "IndexNumber": 9,
                    },
                },
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        anime.refresh_from_db()
        self.assertEqual(anime.progress, 8)
        self.assertTrue(
            Episode.objects.filter(
                related_season=season, item__episode_number=9
            ).exists(),
        )

    @override_settings(TVDB_API_KEY="")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_tv_bucket_row_keeps_episodes_when_the_anime_home_is_grouped(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
    ):
        """Only a flat MAL home takes the episode from a TV-bucket row.

        Regression: any anime home dropped the TV row, so with a grouped home
        the episode fell through to flat MAL mapping and started a flat entry.
        """
        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Flat Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/1": {"episodes": [{"episode_number": 9}]},
        }
        mock_load_mapping_data.return_value = {
            "tvdb_show:402474:s1": {"mal:35078": {}},
            "tmdb_show:12345:s1": {"mal:35078": {}},
        }
        mock_mal_anime.return_value = {
            "media_id": "35078",
            "title": "Flat Show",
            "image": "https://example.com/anime.jpg",
            "max_progress": 12,
        }

        tv_item = Item.objects.create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Flat Show",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        grouped_home = patch(
            "integrations.webhooks.base.BaseWebhookProcessor._find_existing_anime_home",
            return_value=("grouped", MagicMock()),
        )
        with grouped_home:
            response = self.client.post(
                self.url,
                data=json.dumps(
                    {
                        "Event": "Stop",
                        "Item": {
                            "Type": "Episode",
                            "Name": "Episode 9",
                            "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                            "UserData": {"Played": True},
                            "SeriesName": "Flat Show",
                            "ParentIndexNumber": 1,
                            "IndexNumber": 9,
                        },
                    },
                ),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Anime.objects.filter(user=self.user).exists())
        self.assertTrue(Season.objects.filter(related_tv=tv).exists())

    @override_settings(TVDB_API_KEY="")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_anime_episode_sticks_to_grouped_anime_bucket_without_mapping(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_load_mapping_data,
    ):
        """Grouped anime keeps its bucket when no mapping or snapshot applies."""
        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Grouped Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/1": {"episodes": [{"episode_number": 2}]},
        }
        mock_load_mapping_data.return_value = {}

        grouped_item = Item.objects.create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Grouped Show",
            image="https://example.com/show.jpg",
        )
        TV.objects.create(
            item=grouped_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        # A competing default-bucket row for the same show: the scrobble must
        # keep using the anime-bucket one the user actually tracks.
        Item.objects.create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type="",
            title="Grouped Show",
            image="https://example.com/show.jpg",
        )

        response = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "Event": "Stop",
                    "Item": {
                        "Type": "Episode",
                        "Name": "Episode 2",
                        "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                        "UserData": {"Played": True},
                        "SeriesName": "Grouped Show",
                        "ParentIndexNumber": 1,
                        "IndexNumber": 2,
                    },
                },
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)
        self.assertEqual(
            TV.objects.get(user=self.user).item.library_media_type,
            MediaTypes.ANIME.value,
            "scrobble dropped the grouped-anime bucket",
        )
        self.assertEqual(
            Item.objects.filter(
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                media_id="12345",
            ).count(),
            2,
            "the scrobble created a third Item bucket for this show",
        )

    @override_settings(TVDB_API_KEY="")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_tv_episode_survives_anime_bucket_item_owned_by_another_user(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_load_mapping_data,
    ):
        """Another user's anime-bucket row must not break this user's scrobble.

        Item uniqueness includes ``library_media_type``, so two buckets for one
        show made the old ``get_or_create`` raise ``MultipleObjectsReturned``.
        """
        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Shared Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/1": {"episodes": [{"episode_number": 1}]},
        }
        mock_load_mapping_data.return_value = {}

        other_user = get_user_model().objects.create_user(
            username="otheruser",
            password="other-password",
        )
        other_item = Item.objects.create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Shared Show",
            image="https://example.com/show.jpg",
        )
        TV.objects.create(
            item=other_item,
            user=other_user,
            status=Status.IN_PROGRESS.value,
        )
        # Second bucket for the same show. Item uniqueness includes
        # `library_media_type`, so a lookup keyed only on
        # (media_id, source, media_type) matches both rows and raises.
        Item.objects.create(
            media_id="12345",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Shared Show",
            image="https://example.com/show.jpg",
        )

        response = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "Event": "Stop",
                    "Item": {
                        "Type": "Episode",
                        "Name": "Episode 1",
                        "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                        "UserData": {"Played": True},
                        "SeriesName": "Shared Show",
                        "ParentIndexNumber": 1,
                        "IndexNumber": 1,
                    },
                },
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(TV.objects.filter(user=self.user).count(), 1)

    @patch("app.services.grouped_anime.classify_tv_metadata")
    @patch("integrations.webhooks.anime_mappings.fetch_mapping_data")
    @patch("app.providers.mal.anime")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_new_anime_genesis_shape_follows_anime_provider_preference(
        self,
        mock_find,
        mock_tv_with_seasons,
        mock_mal_anime,
        mock_load_mapping_data,
        mock_classify,
    ):
        """A brand-new anime is stored in the shape the user's provider implies.

        Both routes are available here: a MAL mapping and a positive
        grouped-anime verdict. Which one wins must be the user's Anime Provider,
        not the order the branches happen to be written in.
        """
        mock_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [{"id": 12345}],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": "12345",
            "title": "Genesis Show",
            "image": "https://example.com/show.jpg",
            "tvdb_id": "402474",
            "season/1": {"episodes": [{"episode_number": 1}]},
        }
        mock_load_mapping_data.return_value = {
            "tvdb_show:402474:s1": {"mal:46569": {"1-12": "1-12"}},
        }
        mock_mal_anime.return_value = {
            "media_id": "46569",
            "title": "Genesis Show",
            "image": "https://example.com/anime.jpg",
            "max_progress": 12,
        }
        mock_classify.return_value = GroupedAnimeMatch(
            decision="move",
            reason="exact_external_id_match",
            tmdb_id="12345",
            tvdb_id="402474",
            mal_ids=("46569",),
        )

        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode 1",
                "ProviderIds": {"Tmdb": "12345", "Tvdb": "402474"},
                "UserData": {"Played": True},
                "SeriesName": "Genesis Show",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
            },
        }

        # TVDB has no API key here, so it resolves back to TMDB - which is
        # still a grouped provider, not a fallback to flat MAL.
        cases = [
            (Sources.MAL.value, "flat"),
            (Sources.TMDB.value, "grouped"),
            (Sources.TVDB.value, "grouped"),
        ]
        for provider, expected_shape in cases:
            with self.subTest(provider=provider):
                Episode.objects.all().delete()
                Season.objects.all().delete()
                TV.objects.all().delete()
                Anime.objects.all().delete()
                Item.objects.all().delete()

                self.user.anime_metadata_source_default = provider
                self.user.save(update_fields=["anime_metadata_source_default"])

                with patch("app.providers.tvdb.enabled", return_value=False):
                    response = self.client.post(
                        self.url,
                        data=json.dumps(payload),
                        content_type="application/json",
                    )

                self.assertEqual(response.status_code, 200)

                if expected_shape == "flat":
                    self.assertEqual(Anime.objects.filter(user=self.user).count(), 1)
                    self.assertEqual(TV.objects.filter(user=self.user).count(), 0)
                else:
                    self.assertEqual(Anime.objects.filter(user=self.user).count(), 0)
                    tv = TV.objects.get(user=self.user)
                    self.assertEqual(
                        tv.item.library_media_type,
                        MediaTypes.ANIME.value,
                    )

    @patch("app.services.grouped_anime.classify_tv_metadata")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    @patch.object(JellyfinWebhookProcessor, "_find_tv_media_id")
    def test_stale_grouped_anime_match_does_not_corrupt_recovered_show(
        self,
        mock_find_tv_media_id,
        mock_find,
        mock_tv_with_seasons,
        mock_classify,
    ):
        """A grouped-anime match computed pre-recovery must not survive it.

        Regression for issue #1246: Jellyfin sent a TVDB episode ID that
        `_find_tv_media_id` first resolved to an unrelated (but genuinely
        animated) TMDB show. That wrong show's metadata falsely matched the
        Anime-IDs mapping, but season recovery then correctly re-resolved the
        real, already-tracked show. The stale match must not be applied to
        that real item - doing so previously flipped it into the anime
        bucket and stamped it with the wrong show's TMDB id.
        """
        wrong_show_metadata = {
            "media_id": "42917",
            "title": "Wrong Anime Show",
            "image": "https://example.com/wrong.jpg",
            "tvdb_id": "83315",
            "genres": ["Animation"],
        }
        real_show_metadata = {
            "media_id": "3968",
            "title": "NewsRadio",
            "image": "https://example.com/newsradio.jpg",
            "tvdb_id": "75978",
            "genres": ["Comedy"],
            "season/2": {
                "image": "https://example.com/season2.jpg",
                # A second, unwatched episode keeps the season from being
                # marked completed by this webhook, which would otherwise
                # trigger an unrelated "next season" TMDB lookup.
                "episodes": [{"episode_number": 2}, {"episode_number": 3}],
            },
        }

        def tv_with_seasons_side_effect(media_id, _season_numbers, language=None):
            if str(media_id) == "42917":
                return wrong_show_metadata
            if str(media_id) == "3968":
                return real_show_metadata
            raise AssertionError(f"unexpected tv_with_seasons media_id={media_id}")

        mock_tv_with_seasons.side_effect = tv_with_seasons_side_effect
        mock_find.return_value = {"tv_episode_results": [], "tv_results": []}

        # Jellyfin's live-playback card resolution runs first and resolves
        # cleanly; the second call (from `_process_tv`) resolves the incoming
        # TVDB episode id to the wrong show; the third is
        # `_recover_tv_metadata_for_missing_season`'s independent
        # re-resolution, which finds the real show.
        def find_tv_media_id_side_effect(_ids, *args, **kwargs):
            # The live-playback fallback and `_process_tv`'s initial lookup
            # both call this with identical args (series_title kwarg
            # present) and both resolve to the wrong show here, exactly as
            # the real bug did. Only the missing-season recovery's
            # alt-ids-only call (no kwargs) resolves to the real show.
            if kwargs.get("series_title"):
                return ("42917", None, None)
            return ("3968", None, None)

        mock_find_tv_media_id.side_effect = find_tv_media_id_side_effect

        def classify_side_effect(metadata, snapshot=None):
            if metadata.get("media_id") == "42917":
                return GroupedAnimeMatch(
                    decision="move",
                    reason="exact_external_id_and_animation_genre",
                    tmdb_id="42917",
                    tvdb_id="83315",
                    mal_ids=("99999",),
                )
            return GroupedAnimeMatch(
                decision="leave",
                reason="no_exact_anime_ids_external_id_match",
            )

        mock_classify.side_effect = classify_side_effect

        real_item = Item.objects.create(
            media_id="3968",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type="",
            title="NewsRadio",
            image="https://example.com/newsradio.jpg",
        )
        TV.objects.create(
            item=real_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Rat Funeral",
                "ProviderIds": {"Tmdb": "", "Imdb": "tt0660219", "Tvdb": "83315"},
                "UserData": {"Played": True},
                "SeriesName": "NewsRadio",
                "ParentIndexNumber": 2,
                "IndexNumber": 2,
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        real_item.refresh_from_db()
        self.assertNotEqual(
            real_item.library_media_type,
            MediaTypes.ANIME.value,
            "the stale match promoted the real, already-tracked item into "
            "the anime bucket",
        )
        self.assertNotEqual(
            real_item.provider_external_ids.get("tmdb_id"),
            "42917",
            "the wrong show's TMDB id leaked onto the real item",
        )
        self.assertFalse(
            ItemProviderLink.objects.filter(
                provider=Sources.TMDB.value,
                provider_media_id="42917",
            ).exists(),
            "a provider link for the wrong show was created",
        )
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="3968",
                item__season_number=2,
                item__episode_number=2,
            ).exists(),
        )

    def test_ignored_event_types(self):
        """Test webhook ignores irrelevant event types."""
        payload = {
            "Event": "SomeOtherEvent",
            "Item": {
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "12345"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_missing_tmdb_id(self):
        """Test webhook handles missing TMDB ID gracefully."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "ProviderIds": {},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    def test_item_added_and_deleted_movie_syncs_jellyfin_collection(
        self,
        mock_get_media_metadata,
    ):
        """Movie library events should create and remove source-scoped ownership."""
        mock_get_media_metadata.return_value = {
            "media_id": "603",
            "title": "The Matrix",
            "image": "https://example.com/matrix.jpg",
            "provider_external_ids": {"imdb_id": "tt0133093"},
        }
        payload = {
            "Event": "ItemAdded",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "Id": "abc123",
                "ProviderIds": {"Tmdb": "603", "Imdb": "tt0133093"},
            },
        }
        processor = JellyfinWebhookProcessor()

        processor.process_payload(payload, self.user)
        self.assertEqual(
            SourcePage.objects.get(user=self.user, source="jellyfin").path,
            "web/#/details?id=abc123",
        )

        item = Item.objects.get(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
        )
        self.assertTrue(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=item,
                source="jellyfin",
            ).exists(),
        )
        self.assertTrue(
            CollectionEntry.objects.filter(user=self.user, item=item).exists()
        )
        self.assertEqual(Movie.objects.filter(user=self.user, item=item).count(), 0)

        processor.process_payload(
            {**payload, "Event": "ItemDeleted"},
            self.user,
        )
        self.assertFalse(SourcePage.objects.filter(user=self.user).exists())

        self.assertFalse(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=item,
                source="jellyfin",
            ).exists(),
        )
        self.assertFalse(
            CollectionEntry.objects.filter(user=self.user, item=item).exists()
        )

    def _episode_added_payload(self, **item_extra):
        return {
            "Event": "ItemAdded",
            "Item": {
                "Type": "Episode",
                "Id": "ep-1",
                "Name": "The Target",
                "SeriesName": "The Wire",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {"Tvdb": "1", "Imdb": "tt0749451"},
                **item_extra,
            },
        }

    def _add_episode(self, payload):
        _episode_catalogue("1438", [(1, "12345", {"tvdb": "1", "imdb": "tt0749451"})])

        def metadata(media_type, media_id, source, *_args, **_kwargs):
            if media_type == MediaTypes.TV.value:
                return {"media_id": media_id, "title": "The Wire", "image": "x"}
            return {
                "episode_title": "The Target",
                "image": "x",
                "episode_ids": {"tmdb": "12345", "tvdb": "1", "imdb": "tt0749451"},
            }

        with (
            patch(
                "integrations.webhooks.jellyfin.services.get_media_metadata",
                side_effect=metadata,
            ),
            patch.object(
                JellyfinWebhookProcessor,
                "_find_tv_media_id",
                return_value=("1438", None, None),
            ),
        ):
            JellyfinWebhookProcessor().process_payload(payload, self.user)

    def test_episode_added_saves_series_page_from_payload(self):
        """An episode event with SeriesId links the series page (#2108)."""
        self._add_episode(self._episode_added_payload(SeriesId="series-9"))

        page = SourcePage.objects.get(user=self.user, source="jellyfin")
        self.assertEqual(page.path, "web/#/details?id=series-9")
        self.assertEqual(page.media_type, MediaTypes.TV.value)
        self.assertFalse(jellyfin_template_outdated(self.user.id))

    @patch("integrations.webhooks.jellyfin.JellyfinClient")
    @patch("integrations.webhooks.jellyfin.decrypt_or_raise", return_value="key")
    def test_episode_added_without_series_id_asks_jellyfin(
        self,
        _mock_decrypt,
        mock_client_class,
    ):
        """An old template falls back to the Jellyfin API for the series."""
        JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.local",
            api_key="enc",
        )
        mock_client_class.return_value.get_series_id.return_value = "series-api"

        self._add_episode(self._episode_added_payload())

        mock_client_class.return_value.get_series_id.assert_called_once_with("ep-1")
        self.assertEqual(
            SourcePage.objects.get(user=self.user, source="jellyfin").path,
            "web/#/details?id=series-api",
        )
        self.assertTrue(jellyfin_template_outdated(self.user.id))

    def test_episode_added_without_series_id_keeps_saved_page(self):
        """No series ID and no way to look it up must not delete a link."""
        self._add_episode(self._episode_added_payload(SeriesId="series-9"))

        self._add_episode(self._episode_added_payload())

        self.assertEqual(
            SourcePage.objects.get(user=self.user, source="jellyfin").path,
            "web/#/details?id=series-9",
        )
        self.assertTrue(jellyfin_template_outdated(self.user.id))

    @patch("integrations.webhooks.jellyfin.JellyfinClient")
    @patch("integrations.webhooks.jellyfin.decrypt_or_raise", return_value="key")
    def test_episode_added_survives_jellyfin_lookup_error(
        self,
        _mock_decrypt,
        mock_client_class,
    ):
        """A failing Jellyfin server must not break the webhook."""
        JellyfinAccount.objects.create(
            user=self.user,
            base_url="https://jellyfin.local",
            api_key="enc",
        )
        mock_client_class.return_value.get_series_id.side_effect = JellyfinClientError(
            "down",
        )

        self._add_episode(self._episode_added_payload())

        self.assertFalse(SourcePage.objects.filter(user=self.user).exists())
        self.assertTrue(
            CollectionSourceState.objects.filter(
                user=self.user,
                source="jellyfin",
            ).exists(),
        )

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    def test_unofficial_plugin_item_removed_removes_jellyfin_collection(
        self,
        mock_get_media_metadata,
    ):
        """The unofficial Webhooks plugin sends ItemRemoved instead of ItemDeleted."""
        mock_get_media_metadata.return_value = {
            "media_id": "603",
            "title": "The Matrix",
            "image": "https://example.com/matrix.jpg",
        }
        payload = {
            "Event": "ItemAdded",
            "Item": {"Type": "Movie", "ProviderIds": {"Tmdb": "603"}},
        }
        processor = JellyfinWebhookProcessor()
        processor.process_payload(payload, self.user)
        item = Item.objects.get(media_id="603", media_type=MediaTypes.MOVIE.value)

        processor.process_payload({**payload, "Event": "ItemRemoved"}, self.user)

        self.assertFalse(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=item,
                source="jellyfin",
            ).exists(),
        )
        self.assertFalse(
            CollectionEntry.objects.filter(user=self.user, item=item).exists()
        )

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    @patch.object(
        JellyfinWebhookProcessor, "_find_tv_media_id", return_value=(None, None, None)
    )
    def test_item_added_episode_tmdb_id_is_not_used_as_show_id(
        self,
        mock_find_tv_media_id,
        mock_get_media_metadata,
    ):
        """An episode's TMDB id must not reach TMDB as a show id (#2168)."""
        payload = {
            "Event": "ItemAdded",
            "Item": {
                "Type": "Episode",
                "Name": "Pilot",
                "SeriesName": "Some Show",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {"Tmdb": "987654"},
            },
        }

        JellyfinWebhookProcessor().process_payload(payload, self.user)

        self.assertIsNone(mock_find_tv_media_id.call_args.args[0]["tmdb_id"])
        mock_get_media_metadata.assert_not_called()

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    @patch.object(
        JellyfinWebhookProcessor, "_find_tv_media_id", return_value=("1668", None, None)
    )
    def test_item_added_and_deleted_episode_syncs_collection_without_tracking(
        self,
        _mock_find_tv_media_id,
        mock_get_media_metadata,
    ):
        """Episode library events should preserve season/episode identity."""
        _episode_catalogue(
            "1668", [(1, "85902", {"tvdb": "303821", "imdb": "tt0583459"})]
        )

        def metadata(
            media_type, media_id, source, season_numbers=None, episode_number=None
        ):
            if media_type == MediaTypes.TV.value:
                return {
                    "media_id": media_id,
                    "title": "Friends",
                    "image": "https://example.com/friends.jpg",
                    "provider_external_ids": {"tvdb_id": "79175"},
                }
            return {
                "episode_title": "The One Where It All Began",
                "image": "https://example.com/episode.jpg",
                "episode_ids": {"tmdb": "85902", "tvdb": "303821", "imdb": "tt0583459"},
            }

        mock_get_media_metadata.side_effect = metadata
        payload = {
            "Event": "ItemAdded",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where It All Began",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {"Tvdb": "303821", "Imdb": "tt0583459"},
            },
        }
        processor = JellyfinWebhookProcessor()

        processor.process_payload(payload, self.user)

        episode_item = Item.objects.get(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
        )
        self.assertTrue(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=episode_item,
                source="jellyfin",
            ).exists(),
        )
        self.assertFalse(TV.objects.filter(user=self.user).exists())
        self.assertFalse(Season.objects.filter(user=self.user).exists())
        self.assertFalse(
            Episode.objects.filter(related_season__user=self.user).exists()
        )

        processor.process_payload(
            {**payload, "Event": "ItemDeleted"},
            self.user,
        )

        self.assertFalse(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=episode_item,
                source="jellyfin",
            ).exists(),
        )
        self.assertFalse(
            CollectionEntry.objects.filter(user=self.user, item=episode_item).exists()
        )

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    @patch("app.providers.tmdb.find")
    def test_shared_series_id_in_episode_reports_is_scoped(self, find, metadata):
        _episode_catalogue(
            "1438", [(1, "201", {"tvdb": "301"}), (2, "202", {"tvdb": "302"})]
        )
        other = get_user_model().objects.create_user(username="jellyfin-other-viewer")
        for viewer, server in ((self.user, "one"), (self.user, "two"), (other, "one")):
            JellyfinAccount.objects.create(
                user=viewer, server_id=server, base_url=f"https://{server}.invalid"
            )
        processor = JellyfinWebhookProcessor()

        def official_metadata(media_type, _media_id, _source, *_, episode_number=None):
            if media_type == "tv":
                return {"media_id": "1438", "title": "The Wire", "image": "x"}
            return {
                "episode_title": f"Episode {episode_number}",
                "episode_ids": {
                    "tmdb": f"20{episode_number}",
                    "tvdb": f"30{episode_number}",
                },
            }

        metadata.side_effect = official_metadata
        find.side_effect = lambda external_id, _: {
            "tv_episode_results": [
                {
                    "show_id": 1438,
                    "season_number": 1,
                    "episode_number": int(external_id[-1]),
                },
            ]
        }

        def report(viewer, server, number, event="ItemAdded"):
            payload = self._episode_added_payload(
                SeriesId="server-series",
                IndexNumber=number,
                ProviderIds={"Tmdb": "1438", "Tvdb": f"30{number}"},
            )
            processor.process_payload(
                {**payload, "Event": event, "ServerId": server}, viewer
            )

        report(self.user, "one", 1)
        report(self.user, "one", 2)
        report(self.user, "two", 1)
        report(other, "one", 1)
        report(self.user, "one", 1)
        reports = EpisodeEvidenceManifest.objects.filter(
            kind="server", issuer="jellyfin"
        )
        self.assertEqual(reports.count(), 4)
        self.assertFalse(reports.filter(valid=True).exists())
        self.assertEqual(
            reports.filter(owner=self.user).values("server_key").distinct().count(), 2
        )
        self.assertEqual(
            reports.filter(owner=self.user).values("account_key").distinct().count(), 2
        )
        self.assertEqual(reports.filter(owner=other).count(), 1)
        self.assertCountEqual(
            [
                (row.episode_number, row.native_id, row.cross_ids)
                for report_row in reports
                for row in report_row.observations.all()
            ],
            [(1, "", {"tmdb": "1438", "tvdb": "301"})] * 3
            + [(2, "", {"tmdb": "1438", "tvdb": "302"})],
        )
        self.assertFalse(
            ItemProviderLink.objects.filter(provider_media_type="episode").exists()
        )
        self.assertFalse(
            Item.objects.filter(media_type="episode")
            .exclude(provider_external_ids={})
            .exists()
        )
        self.assertEqual(
            CollectionSourceState.objects.filter(source="jellyfin").count(), 4
        )
        report(self.user, "one", 2, event="ItemDeleted")
        self.assertEqual(
            CollectionSourceState.objects.filter(source="jellyfin").count(), 3
        )
        self.assertFalse(
            CollectionEntry.objects.filter(
                user=self.user, item__episode_number=2
            ).exists()
        )
        self.assertTrue(
            CollectionEntry.objects.filter(user=other, item__episode_number=1).exists()
        )

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    @patch("app.providers.tmdb.find")
    def test_ambiguous_episode_claims_leave_collection_untouched(self, find, metadata):
        _episode_catalogue(
            "1438", [(1, "201", {"tvdb": "301"}), (2, "202", {"tvdb": "302"})]
        )
        item = Item.objects.create(
            source="tmdb",
            media_type="episode",
            media_id="1438",
            season_number=1,
            episode_number=1,
            provider_episode_id="201",
            title="Episode one",
        )
        account = JellyfinAccount.objects.create(
            user=self.user, server_id="one", jellyfin_user_id="profile"
        )
        metadata.return_value = {
            "episode_title": "Episode one",
            "episode_ids": {"tmdb": "201", "tvdb": "301"},
        }
        processor = JellyfinWebhookProcessor()
        for coordinates, provider_ids, profile in (
            ([(1, 1)], {"Tmdb": "1438", "Tvdb": "302"}, "profile"),
            ([(1, 2)], {"Tmdb": "1438", "Tvdb": "301"}, "profile"),
            ([(1, 1), (1, 2)], {"Tmdb": "1438", "Tvdb": "301"}, "profile"),
            ([(1, 1)], {"Tmdb": "1438", "Tvdb": "301"}, "other-profile"),
        ):
            with self.subTest(
                coordinates=coordinates, provider_ids=provider_ids, profile=profile
            ):
                find.return_value = {
                    "tv_episode_results": [
                        {
                            "show_id": 1438,
                            "season_number": season,
                            "episode_number": episode,
                        }
                        for season, episode in coordinates
                    ]
                }
                payload = self._episode_added_payload(
                    SeriesId="series", ProviderIds=provider_ids
                )
                processor.process_payload(
                    {**payload, "ServerId": account.server_id, "UserId": profile},
                    self.user,
                )
                self.assertFalse(
                    CollectionEntry.objects.filter(user=self.user, item=item).exists()
                )
                self.assertFalse(
                    EpisodeEvidenceManifest.objects.filter(kind="server").exists()
                )

    @patch("app.models.tv.TV._start_next_available_season")
    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    @patch("app.providers.tmdb.find")
    def test_catalogue_reorder_cannot_retarget_collection_or_scores(
        self, find, metadata, _start
    ):
        _tv, episode = self._create_rated_show(with_episode_play=True)
        JellyfinAccount.objects.create(user=self.user, server_id="one")
        metadata.return_value = {"episode_ids": {"tmdb": "85902", "tvdb": "303821"}}
        find.return_value = {
            "tv_episode_results": [
                {"show_id": 1668, "season_number": 1, "episode_number": 1}
            ]
        }
        processor = JellyfinWebhookProcessor()
        rating = self._episode_rating_payload(8)
        rating.update(ServerId="one", SaveReason="UpdateUserRating")
        processor.process_payload({**rating, "Event": "ItemAdded"}, self.user)
        state = CollectionSourceState.objects.get(user=self.user, item=episode.item)
        _episode_catalogue(
            "1668", [(1, "85903", {"tvdb": "303822"}), (2, "85902", {"tvdb": "303821"})]
        )

        for tvdb_id in ("303821", "303822"):
            with self.subTest(tvdb_id=tvdb_id):
                rating["Item"]["ProviderIds"] = {"Tvdb": tvdb_id}
                processor.process_payload(rating, self.user)
                processor.process_payload({**rating, "Event": "ItemDeleted"}, self.user)
                episode.refresh_from_db()
                self.assertIsNone(episode.score)
                self.assertEqual(episode.item.provider_episode_id, "85902")
                self.assertTrue(
                    CollectionSourceState.objects.filter(pk=state.pk).exists()
                )
                self.assertEqual(
                    EpisodeEvidenceManifest.objects.filter(kind="server").count(), 1
                )

    def test_confirmed_tvdb_collection_keeps_its_source(self):
        _episode_catalogue("900", [(1, "301", {"tmdb": "201"})], provider="tvdb")
        item = Item.objects.create(
            source="tvdb",
            media_type="episode",
            media_id="900",
            provider_episode_id="301",
            season_number=1,
            episode_number=1,
            title="Episode one",
        )
        JellyfinAccount.objects.create(user=self.user, server_id="one")
        upsert_collection_source_state(user=self.user, item=item, source="jellyfin")
        payload = self._episode_added_payload(
            SeriesId="series", ProviderIds={"Tvdb": "301", "Tmdb": "201"}
        )
        with patch("app.providers.tmdb.find") as find:
            JellyfinWebhookProcessor().process_payload(
                {**payload, "ServerId": "one", "Event": "ItemDeleted"},
                self.user,
            )
        find.assert_not_called()
        self.assertFalse(
            CollectionEntry.objects.filter(user=self.user, item=item).exists()
        )
        manifest = EpisodeEvidenceManifest.objects.get(kind="server", owner=self.user)
        self.assertEqual((manifest.provider, manifest.series_id), ("tvdb", "900"))
        self.assertEqual(
            manifest.observations.get().cross_ids, {"tvdb": "301", "tmdb": "201"}
        )
        self.assertFalse(
            Item.objects.filter(source="tmdb", media_type="episode").exists()
        )

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    @patch("app.providers.tmdb.find")
    def test_unbound_episode_reports_do_not_create_evidence(self, find, metadata):
        _episode_catalogue("1438", [(1, "201", {"tvdb": "301"})])
        find.return_value = {
            "tv_episode_results": [
                {"show_id": 1438, "season_number": 1, "episode_number": 1}
            ]
        }
        metadata.return_value = {
            "title": "The Wire",
            "episode_ids": {"tmdb": "201", "tvdb": "301"},
        }
        payload = self._episode_added_payload(
            SeriesId="series", ProviderIds={"Tvdb": "301"}
        )
        processor = JellyfinWebhookProcessor()
        processor.process_payload(payload, self.user)
        JellyfinAccount.objects.create(user=self.user, server_id="one")
        processor.process_payload(payload, self.user)
        self.assertTrue(
            CollectionEntry.objects.filter(
                user=self.user, item__episode_number=1
            ).exists()
        )
        self.assertFalse(EpisodeEvidenceManifest.objects.filter(kind="server").exists())

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    def test_duplicate_item_added_is_idempotent_and_preserves_other_source_state(
        self,
        mock_get_media_metadata,
    ):
        """Repeated adds are safe and deleting Jellyfin leaves other ownership intact."""
        mock_get_media_metadata.return_value = {
            "media_id": "603",
            "title": "The Matrix",
            "image": "https://example.com/matrix.jpg",
        }
        payload = {
            "Event": "ItemAdded",
            "Item": {"Type": "Movie", "ProviderIds": {"Tmdb": "603"}},
        }
        processor = JellyfinWebhookProcessor()

        processor.process_payload(payload, self.user)
        processor.process_payload(payload, self.user)

        item = Item.objects.get(media_id="603", media_type=MediaTypes.MOVIE.value)
        CollectionSourceState.objects.create(
            user=self.user,
            item=item,
            source="sonarr",
        )
        self.assertEqual(
            CollectionEntry.objects.filter(user=self.user, item=item).count(),
            1,
        )
        self.assertEqual(mock_get_media_metadata.call_count, 1)

        processor.process_payload(
            {**payload, "Event": "ItemDeleted"},
            self.user,
        )

        self.assertFalse(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=item,
                source="jellyfin",
            ).exists(),
        )
        self.assertTrue(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=item,
                source="sonarr",
            ).exists(),
        )
        self.assertTrue(
            CollectionEntry.objects.filter(user=self.user, item=item).exists()
        )

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    def test_item_deleted_does_not_remove_manual_placeholder_without_jellyfin_state(
        self,
        mock_get_media_metadata,
    ):
        """An unrelated Jellyfin deletion must not remove manual ownership."""
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )
        CollectionEntry.objects.create(user=self.user, item=item)

        JellyfinWebhookProcessor().process_payload(
            {
                "Event": "ItemDeleted",
                "Item": {"Type": "Movie", "ProviderIds": {"Tmdb": "603"}},
            },
            self.user,
        )

        self.assertTrue(
            CollectionEntry.objects.filter(user=self.user, item=item).exists()
        )
        mock_get_media_metadata.assert_not_called()

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    def test_item_added_keeps_the_resolution_of_a_collected_title(
        self,
        mock_get_media_metadata,
    ):
        """Jellyfin sends no quality, so its ItemAdded must not blank one."""
        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )
        entry = CollectionEntry.objects.create(
            user=self.user,
            item=item,
            media_type="digital",
            resolution="4K",
        )

        JellyfinWebhookProcessor().process_payload(
            {
                "Event": "ItemAdded",
                "Item": {"Type": "Movie", "ProviderIds": {"Tmdb": "603"}},
            },
            self.user,
        )

        entry.refresh_from_db()
        self.assertEqual(entry.resolution, "4K")
        self.assertTrue(
            CollectionSourceState.objects.filter(
                user=self.user,
                item=item,
                source="jellyfin",
            ).exists(),
        )
        mock_get_media_metadata.assert_not_called()

    @patch("integrations.webhooks.jellyfin.services.get_media_metadata")
    def test_collection_events_ignore_invalid_or_unsupported_payloads(
        self,
        mock_get_media_metadata,
    ):
        """Invalid collection notifications should not create items or call providers."""
        processor = JellyfinWebhookProcessor()

        for item in (
            {"Type": "Series", "ProviderIds": {"Tmdb": "1668"}},
            {"Type": "Movie", "ProviderIds": {}},
            {
                "Type": "Episode",
                "ParentIndexNumber": "not-a-number",
                "IndexNumber": 1,
                "ProviderIds": {"Tvdb": "303821"},
            },
            {
                "Type": "Episode",
                "ParentIndexNumber": -1,
                "IndexNumber": 1,
                "ProviderIds": {"Tvdb": "303821"},
            },
        ):
            processor.process_payload(
                {"Event": "ItemAdded", "Item": item},
                self.user,
            )

        processor.process_payload(
            {
                "Event": "ItemDeleted",
                "Item": {"Type": "Movie", "ProviderIds": {"Tmdb": "999999"}},
            },
            self.user,
        )

        self.assertEqual(Item.objects.count(), 0)
        self.assertEqual(CollectionEntry.objects.count(), 0)
        mock_get_media_metadata.assert_not_called()

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tvdb.series_tmdb_id")
    @patch("app.providers.tvdb.episode_by_id")
    @patch("integrations.webhooks.base.BaseWebhookProcessor._handle_tv_episode")
    def test_tvdb_episode_id_resolves_to_series_tmdb_id(
        self,
        mock_handle_tv_episode,
        mock_episode_by_id,
        mock_series_tmdb_id,
        mock_tmdb_find,
        mock_tv_with_seasons,
    ):
        """Jellyfin episode TVDB IDs should resolve through their series."""
        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])
        mock_tmdb_find.return_value = {
            "tv_episode_results": [],
            "tv_results": [],
        }
        mock_episode_by_id.return_value = {
            "episode_id": "11821802",
            "series_id": "407407",
            "season_number": 1,
            "episode_number": 3,
        }
        mock_series_tmdb_id.return_value = "124428"
        mock_tv_with_seasons.return_value = {
            "tvdb_id": "407407",
            "title": "B&B Vol Liefde",
            "season/1": {"episodes": []},
        }
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Episode 3",
                "SeriesName": "B&B Vol Liefde",
                "ParentIndexNumber": 1,
                "IndexNumber": 3,
                "ProviderIds": {"Tvdb": "11821802"},
                "UserData": {"Played": True},
            },
        }

        processor = JellyfinWebhookProcessor()
        ids = processor._extract_external_ids(payload)
        processor._process_media(payload, self.user, ids)

        mock_handle_tv_episode.assert_called_once_with(
            "124428",
            1,
            3,
            payload,
            self.user,
            # No Anime-IDs verdict was available, so the bucket stays undecided
            # and remains eligible for later reclassification.
            library_media_type=None,
        )
        mock_series_tmdb_id.assert_called_once_with("407407")

    @tag("network")
    def test_mark_unplayed(self):
        """Test webhook handles not finished events."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": False},
            },
        }
        self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="603")
        self.assertEqual(movie.progress, 0)
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)

    def test_mark_played_event_ignored_when_disabled(self):
        """Test MarkPlayed events are ignored unless opted in by the user."""
        self.assertFalse(self.user.jellyfin_mark_played_enabled)
        payload = {
            "Event": "MarkPlayed",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    @tag("network")
    def test_mark_played_event_marks_movie_completed_when_enabled(self):
        """Test MarkPlayed events mark a movie as completed once opted in."""
        self.user.jellyfin_mark_played_enabled = True
        self.user.save(update_fields=["jellyfin_mark_played_enabled"])

        payload = {
            "Event": "MarkPlayed",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": False},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    @tag("network")
    def test_mark_unplayed_event_ignored_when_disabled(self):
        """Test MarkUnplayed events are ignored unless opted in by the user."""
        self.assertFalse(self.user.jellyfin_mark_unplayed_enabled)

        stop_payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }
        self.client.post(
            self.url,
            data=json.dumps(stop_payload),
            content_type="application/json",
        )
        self.assertEqual(Movie.objects.count(), 1)

        mark_unplayed_payload = dict(stop_payload, Event="MarkUnplayed")
        response = self.client.post(
            self.url,
            data=json.dumps(mark_unplayed_payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 1)

    @tag("network")
    def test_mark_unplayed_event_reverts_movie_when_enabled(self):
        """MarkUnplayed reverts the movie's state and keeps its history.

        This used to delete the tracking row outright, which took every
        rewatch with it. Marking unwatched and deleting history are separate
        operations, and only the first is what a media server is asking for.
        """
        self.user.jellyfin_mark_unplayed_enabled = True
        self.user.save(update_fields=["jellyfin_mark_unplayed_enabled"])

        stop_payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "Type": "Movie",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }
        self.client.post(
            self.url,
            data=json.dumps(stop_payload),
            content_type="application/json",
        )
        self.assertEqual(Movie.objects.count(), 1)

        mark_unplayed_payload = dict(stop_payload, Event="MarkUnplayed")
        response = self.client.post(
            self.url,
            data=json.dumps(mark_unplayed_payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 1, "the row must survive")
        movie = Movie.objects.get()
        self.assertNotEqual(movie.status, Status.COMPLETED.value)
        self.assertIsNone(movie.end_date)

    @tag("network")
    def test_mark_unplayed_event_retracts_episode_when_enabled(self):
        """MarkUnplayed retracts the latest episode play, not every play."""
        self.user.jellyfin_mark_unplayed_enabled = True
        self.user.save(update_fields=["jellyfin_mark_unplayed_enabled"])

        stop_payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "UserData": {"Played": True},
            },
        }
        self.client.post(
            self.url,
            data=json.dumps(stop_payload),
            content_type="application/json",
        )
        episode = Episode.objects.get(
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode)

        mark_unplayed_payload = dict(stop_payload, Event="MarkUnplayed")
        response = self.client.post(
            self.url,
            data=json.dumps(mark_unplayed_payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        # One play existed, so retracting it leaves none -- but the retraction
        # removed that single play rather than every row matching the title.
        self.assertFalse(
            Episode.objects.filter(
                item__media_id="1668",
                item__season_number=1,
                item__episode_number=1,
            ).exists(),
        )

    @tag("network")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_tv_episode_uses_existing_tvdb_tracked_item(
        self,
        mock_find,
        mock_tv_with_seasons,
    ):
        """Webhook scrobble lands on an existing TVDB-tracked show rather than
        creating a duplicate TMDB-sourced item.
        """
        tvdb_show_id = "76669"
        tmdb_show_id = "1668"

        # Simulate a user who already tracks Friends via TVDB
        tvdb_item = Item.objects.create(
            media_id=tvdb_show_id,
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Friends",
            image="https://example.com/friends.jpg",
        )
        TV.objects.create(
            item=tvdb_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        ItemProviderLink.objects.create(
            item=tvdb_item,
            provider=Sources.TVDB.value,
            provider_media_id=tvdb_show_id,
            provider_media_type=MediaTypes.TV.value,
        )

        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": int(tmdb_show_id), "season_number": 1, "episode_number": 1},
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": tmdb_show_id,
            "title": "Friends",
            "image": "https://example.com/friends.jpg",
            "tvdb_id": tvdb_show_id,
            "provider_external_ids": {"tmdb_id": tmdb_show_id, "tvdb_id": tvdb_show_id},
            "season/1": {
                "season_number": 1,
                "season_title": "Season 1",
                "synopsis": "",
                "image": "https://example.com/friends-s1.jpg",
                "max_progress": 24,
                "episodes": [
                    {
                        "episode_number": 1,
                        "runtime": 22,
                        "air_date": None,
                        "still_path": None,
                        "name": "The Pilot",
                        "overview": "",
                    }
                ],
                "details": {"episodes": 24},
                "providers": {},
            },
        }

        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The Pilot",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {"Tvdb": tvdb_show_id},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # No new TMDB-sourced TV item should have been created
        self.assertFalse(
            Item.objects.filter(
                source=Sources.TMDB.value, media_type=MediaTypes.TV.value
            ).exists(),
        )

        # Season and episode items should be under the existing TVDB item
        season_item = Item.objects.get(
            source=Sources.TVDB.value,
            media_id=tvdb_show_id,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
        )
        episode = Episode.objects.get(
            related_season__item=season_item,
        )
        self.assertIsNotNone(episode.end_date)

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_tv_and_season_provider_links_ignore_episode_level_ids(
        self,
        mock_find,
        mock_tv_with_seasons,
    ):
        """TV/Season provider links must use the validated show-level tvdb_id.

        Never the per-episode tvdb/imdb ids from the webhook payload
        (issue #326).
        """
        tmdb_show_id = "1668"
        show_level_tvdb_id = "76669"
        episode_tvdb_id = "303821"
        episode_imdb_id = "tt0583459"

        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": int(tmdb_show_id), "season_number": 1, "episode_number": 1},
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": tmdb_show_id,
            "title": "Friends",
            "image": "https://example.com/friends.jpg",
            "tvdb_id": show_level_tvdb_id,
            "season/1": {
                "season_number": 1,
                "season_title": "Season 1",
                "synopsis": "",
                "image": "https://example.com/friends-s1.jpg",
                "max_progress": 24,
                "episodes": [
                    {
                        "episode_number": 1,
                        "runtime": 22,
                        "air_date": None,
                        "still_path": None,
                        "name": "The Pilot",
                        "overview": "",
                    },
                ],
                "details": {"episodes": 24},
                "providers": {},
            },
        }

        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The Pilot",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {"Tvdb": episode_tvdb_id, "Imdb": episode_imdb_id},
                "UserData": {"Played": True},
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)

        tv_item = Item.objects.get(
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            media_id=tmdb_show_id,
        )
        tv_tvdb_link = ItemProviderLink.objects.get(
            item=tv_item,
            provider=Sources.TVDB.value,
            provider_media_type=MediaTypes.TV.value,
        )
        self.assertEqual(tv_tvdb_link.provider_media_id, show_level_tvdb_id)
        self.assertNotEqual(tv_tvdb_link.provider_media_id, episode_tvdb_id)
        self.assertNotEqual(
            tv_item.provider_external_ids.get("imdb_id"),
            episode_imdb_id,
        )

        season_item = Item.objects.get(
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            media_id=tmdb_show_id,
            season_number=1,
        )
        self.assertFalse(
            ItemProviderLink.objects.filter(
                item=season_item,
                provider=Sources.TVDB.value,
                provider_media_type=MediaTypes.SEASON.value,
            ).exists(),
        )
        self.assertNotEqual(
            season_item.provider_external_ids.get("imdb_id"),
            episode_imdb_id,
        )

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_second_episode_of_tracked_season_does_not_duplicate_season_item(
        self,
        mock_find,
        mock_tv_with_seasons,
    ):
        """A second played episode of a tracked season must reuse that season.

        Even with a different per-episode TVDB/IMDB id (as Jellyfin reports),
        it must not corrupt or duplicate the Season item (issue #326).
        """
        tmdb_show_id = "1668"
        show_level_tvdb_id = "76669"

        def find_side_effect(ext_id, ext_type):
            episode_number = 1 if ext_id == "303821" else 2
            return {
                "tv_episode_results": [
                    {
                        "show_id": int(tmdb_show_id),
                        "season_number": 1,
                        "episode_number": episode_number,
                    },
                ],
                "tv_results": [],
            }

        mock_find.side_effect = find_side_effect
        mock_tv_with_seasons.return_value = {
            "media_id": tmdb_show_id,
            "title": "Friends",
            "image": "https://example.com/friends.jpg",
            "tvdb_id": show_level_tvdb_id,
            "season/1": {
                "season_number": 1,
                "season_title": "Season 1",
                "synopsis": "",
                "image": "https://example.com/friends-s1.jpg",
                "max_progress": 24,
                "episodes": [
                    {
                        "episode_number": 1,
                        "runtime": 22,
                        "air_date": None,
                        "still_path": None,
                        "name": "The Pilot",
                        "overview": "",
                    },
                    {
                        "episode_number": 2,
                        "runtime": 22,
                        "air_date": None,
                        "still_path": None,
                        "name": "The One with the Sonogram at the End",
                        "overview": "",
                    },
                ],
                "details": {"episodes": 24},
                "providers": {},
            },
        }

        def make_payload(episode_number, name, tvdb_id, imdb_id):
            return {
                "Event": "Stop",
                "Item": {
                    "Type": "Episode",
                    "Name": name,
                    "SeriesName": "Friends",
                    "ParentIndexNumber": 1,
                    "IndexNumber": episode_number,
                    "ProviderIds": {"Tvdb": tvdb_id, "Imdb": imdb_id},
                    "UserData": {"Played": True},
                },
            }

        with self.assertNoLogs("app.db_retry", level="WARNING"):
            response_1 = self.client.post(
                self.url,
                data=json.dumps(
                    make_payload(1, "The Pilot", "303821", "tt0583459"),
                ),
                content_type="application/json",
            )
            response_2 = self.client.post(
                self.url,
                data=json.dumps(
                    make_payload(
                        2,
                        "The One with the Sonogram at the End",
                        "303822",
                        "tt0583460",
                    ),
                ),
                content_type="application/json",
            )

        self.assertEqual(response_1.status_code, 200)
        self.assertEqual(response_2.status_code, 200)

        self.assertEqual(
            Item.objects.filter(
                media_type=MediaTypes.SEASON.value,
                media_id=tmdb_show_id,
                season_number=1,
            ).count(),
            1,
        )
        season_item = Item.objects.get(
            media_type=MediaTypes.SEASON.value,
            media_id=tmdb_show_id,
            season_number=1,
        )
        self.assertEqual(
            Episode.objects.filter(related_season__item=season_item).count(),
            2,
        )

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.find")
    def test_webhook_heals_preexisting_stray_season_item_and_avoids_conflict(
        self,
        mock_find,
        mock_tv_with_seasons,
    ):
        """Reproduces the GitHub issue #326 follow-up report exactly.

        A pre-existing orphaned stray Season Item (different
        library_media_type bucket, no tracking data of its own) already sits
        in the DB for the same show/season as the real, tracked one. A
        webhook call must land on the real item, self-heal the stray away,
        and must NOT log a "Persistent IntegrityError" warning for the
        primary TMDB provider link — the exact symptom from the follow-up
        comment on issue #326.
        """
        tmdb_show_id = "1405"

        tv_item = Item.objects.create(
            media_id=tmdb_show_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Dexter",
            image="https://example.com/dexter.jpg",
        )
        TV.objects.create(item=tv_item, user=self.user, status=Status.IN_PROGRESS.value)

        canonical_season_item = Item.objects.create(
            media_id=tmdb_show_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=3,
            library_media_type=MediaTypes.SEASON.value,
            title="Dexter",
            image="",
        )
        ItemProviderLink.objects.create(
            item=canonical_season_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.SEASON.value,
            provider_media_id=tmdb_show_id,
            season_number=3,
        )
        # Orphaned stray from the earlier corruption — no Season/Episode data.
        Item.objects.create(
            media_id=tmdb_show_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=3,
            library_media_type=MediaTypes.ANIME.value,
            title="Dexter",
            image="",
        )

        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": int(tmdb_show_id), "season_number": 3, "episode_number": 8},
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "media_id": tmdb_show_id,
            "title": "Dexter",
            "image": "https://example.com/dexter.jpg",
            "tvdb_id": "385787",
            "season/3": {
                "season_number": 3,
                "season_title": "Season 3",
                "synopsis": "",
                "image": "https://example.com/dexter-s3.jpg",
                "max_progress": 12,
                "episodes": [
                    {
                        "episode_number": 8,
                        "runtime": 51,
                        "air_date": None,
                        "still_path": None,
                        "name": "Go Your Own Way",
                        "overview": "",
                    },
                ],
                "details": {"episodes": 12},
                "providers": {},
            },
        }

        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "Go Your Own Way",
                "SeriesName": "Dexter",
                "ParentIndexNumber": 3,
                "IndexNumber": 8,
                "ProviderIds": {"Tvdb": "385783", "Imdb": "tt1242117"},
                "UserData": {"Played": True},
            },
        }

        with self.assertNoLogs("app.db_retry", level="WARNING"):
            response = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Item.objects.filter(
                media_id=tmdb_show_id,
                media_type=MediaTypes.SEASON.value,
                season_number=3,
            ).count(),
            1,
        )
        self.assertTrue(
            Item.objects.filter(pk=canonical_season_item.pk).exists(),
        )
        episode = Episode.objects.get(
            item__media_id=tmdb_show_id,
            item__season_number=3,
            item__episode_number=8,
        )
        self.assertIsNotNone(episode.end_date)

    @tag("network")
    def test_repeated_watch(self):
        """Test webhook handles repeated watches."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "ProductionYear": 1999,
                "Name": "The Matrix",
                "ProviderIds": {"Tmdb": "603"},
                "UserData": {"Played": True},
            },
        }

        # First watch
        self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        # Second watch
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.filter(item__media_id="603")
        self.assertEqual(movie.count(), 2)
        self.assertEqual(movie[0].status, Status.COMPLETED.value)
        self.assertEqual(movie[1].status, Status.COMPLETED.value)

    def test_extract_external_ids(self):
        """Test extracting external IDs from provider payload."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "ProviderIds": {
                    "Tmdb": "603",
                    "Tvdb": "169",
                },
            },
        }

        expected = {
            "tmdb_id": "603",
            "imdb_id": None,
            "tvdb_id": "169",
        }

        result = JellyfinWebhookProcessor()._extract_external_ids(payload)
        if result != expected:
            msg = f"Expected {expected}, got {result}"
            raise AssertionError(msg)

    def test_extract_external_ids_empty(self):
        """Test handling empty provider payload."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProductionYear": 1999,
                "ProviderIds": {},
            },
        }

        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
        }

        result = JellyfinWebhookProcessor()._extract_external_ids(payload)
        if result != expected:
            msg = f"Expected {expected}, got {result}"
            raise AssertionError(msg)

    def test_extract_external_ids_missing(self):
        """Test handling missing ProviderIds."""
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Movie",
                "Name": "The Matrix",
                "ProductionYear": 1999,
            },
        }
        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
        }

        result = JellyfinWebhookProcessor()._extract_external_ids(payload)
        if result != expected:
            msg = f"Expected {expected}, got {result}"
            raise AssertionError(msg)

    @patch("app.providers.tmdb.movie")
    def test_play_stop_play_with_stale_played_flag_stays_in_progress(
        self,
        mock_movie,
    ):
        """Playback events must not turn low-progress stale flags into watches."""
        mock_movie.return_value = {
            "title": "The Matrix",
            "image": "https://example.com/matrix.jpg",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        processor = JellyfinWebhookProcessor()

        def payload(event, position):
            return {
                "Event": event,
                "Item": {
                    "Name": "The Matrix",
                    "Type": "Movie",
                    "Id": "jellyfin-movie-1",
                    "ProviderIds": {"Tmdb": "603"},
                    "RunTimeTicks": 1000 * 10_000_000,
                    "UserData": {"Played": True},
                },
                "PlaybackPositionTicks": position * 10_000_000,
            }

        with patch("app.live_playback._attach_resolved_image"):
            processor.process_payload(payload("Play", 100), self.user)
            processor.process_payload(payload("Stop", 200), self.user)
            processor.process_payload(payload("Play", 250), self.user)

        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertIsNone(movie.end_date)
        progress = PlaybackProgress.objects.get(user=self.user, item=movie.item)
        self.assertEqual(progress.position_seconds, 200)
        self.assertFalse(progress.completed)

    @patch("app.providers.tmdb.movie")
    def test_completed_jellyfin_stops_are_deduplicated_and_rewatches_survive(
        self,
        mock_movie,
    ):
        """The shared timestamp window suppresses repeats but permits rewatches."""
        mock_movie.return_value = {
            "title": "The Matrix",
            "image": "https://example.com/matrix.jpg",
            "max_progress": 1,
            "provider_external_ids": {},
        }
        processor = JellyfinWebhookProcessor()

        def payload(last_played_date):
            return {
                "Event": "Stop",
                "Item": {
                    "Name": "The Matrix",
                    "Type": "Movie",
                    "Id": "jellyfin-movie-2",
                    "ProviderIds": {"Tmdb": "603"},
                    "RunTimeTicks": 100 * 10_000_000,
                    "UserData": {
                        "Played": True,
                        "LastPlayedDate": last_played_date,
                    },
                },
                "PlaybackPositionTicks": 80 * 10_000_000,
            }

        processor.process_payload(payload("2026-08-06T15:30:00Z"), self.user)
        processor.process_payload(payload("2026-08-06T15:30:00Z"), self.user)
        processor.process_payload(payload("2026-08-06T20:30:00Z"), self.user)

        self.assertEqual(Movie.objects.filter(item__media_id="603").count(), 2)
        self.assertEqual(
            PlaybackProgress.objects.get(
                user=self.user,
                item__media_id="603",
            ).completed,
            True,
        )

    def test_progress_qualified_false_stop_tracks_movie_and_ignores_old_timestamp(self):
        """A completed stop from progress gets a fresh timestamp, not old history."""
        processor = JellyfinWebhookProcessor()
        payload = {
            "Event": "Stop",
            "Item": {
                "Name": "The Matrix",
                "Type": "Movie",
                "Id": "jellyfin-movie-3",
                "ProviderIds": {"Tmdb": "603"},
                "RunTimeTicks": 100 * 10_000_000,
                "UserData": {
                    "Played": False,
                    "LastPlayedDate": "2020-01-01T00:00:00Z",
                },
            },
            "PlaybackPositionTicks": 80 * 10_000_000,
        }

        with (
            patch("app.live_playback._attach_resolved_image"),
            patch(
                "app.providers.tmdb.movie",
                return_value={
                    "title": "The Matrix",
                    "image": "https://example.com/matrix.jpg",
                    "max_progress": 1,
                    "provider_external_ids": {},
                },
            ),
        ):
            processor.process_payload(payload, self.user)

        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertGreater(movie.end_date, datetime(2020, 1, 1, tzinfo=UTC))
        progress = PlaybackProgress.objects.get(user=self.user, item=movie.item)
        self.assertTrue(progress.completed)

    @patch.object(
        JellyfinWebhookProcessor,
        "_find_tv_media_id",
        return_value=("1668", None, None),
    )
    @patch("app.providers.tmdb.get_tvdb_episode_image_map", return_value={})
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_progress_qualified_false_stop_tracks_episode_and_progress(
        self,
        mock_tv_with_seasons,
        _mock_episode_images,
        _mock_find_tv_media_id,
    ):
        """Episode history and durable progress use the same completion result."""
        self.user.anime_enabled = False
        mock_tv_with_seasons.return_value = {
            "media_id": "1668",
            "title": "Friends",
            "image": "https://example.com/friends.jpg",
            "tvdb_id": "79175",
            "provider_external_ids": {"tmdb_id": "1668", "tvdb_id": "79175"},
            "season/1": {
                "season_number": 1,
                "image": "https://example.com/friends-s1.jpg",
                "episodes": [
                    {
                        "episode_number": 1,
                        "runtime": 22,
                        "air_date": None,
                        "still_path": None,
                        "name": "The Pilot",
                        "overview": "",
                    },
                    {"episode_number": 2},
                ],
            },
        }
        payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The Pilot",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {"Tmdb": "1668"},
                "RunTimeTicks": 100 * 10_000_000,
                "UserData": {
                    "Played": False,
                    "LastPlayedDate": "2020-01-01T00:00:00Z",
                },
            },
            "PlaybackPositionTicks": 80 * 10_000_000,
        }

        with patch("app.live_playback._attach_resolved_image"):
            JellyfinWebhookProcessor().process_payload(payload, self.user)

        episode = Episode.objects.get(
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=1,
            related_season__user=self.user,
        )
        self.assertGreater(episode.end_date, datetime(2020, 1, 1, tzinfo=UTC))
        progress = PlaybackProgress.objects.get(user=self.user, item=episode.item)
        self.assertEqual(progress.position_seconds, 80)
        self.assertEqual(progress.duration_seconds, 100)
        self.assertTrue(progress.completed)

    @patch("app.providers.tmdb.find")
    def test_play_event_stores_live_playback_state(self, mock_find):
        """Play events should create live playback state for the home card."""
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 1668,
                    "season_number": 1,
                    "episode_number": 1,
                },
            ],
            "tv_results": [],
        }

        payload = {
            "Event": "Play",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "Id": "jf-episode-1",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "RunTimeTicks": 26660000000,
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "UserData": {"Played": False},
            },
            "PlaybackPositionTicks": 14470000000,
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        self.assertEqual(state["media_type"], MediaTypes.EPISODE.value)
        self.assertEqual(state["media_id"], "1668")
        self.assertEqual(state["status"], live_playback.PLAYBACK_STATUS_PLAYING)
        self.assertEqual(state["season_number"], 1)
        self.assertEqual(state["episode_number"], 1)
        self.assertEqual(state["duration_seconds"], 2666)
        self.assertEqual(state["view_offset_seconds"], 1447)

    @patch("app.providers.tmdb.find")
    def test_play_event_decodes_html_entities_in_titles(self, mock_find):
        """The template HTML-escapes titles (#1387); live playback shows them decoded."""
        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": 1668, "season_number": 1, "episode_number": 1},
            ],
            "tv_results": [],
        }
        payload = {
            "Event": "Play",
            "Item": {
                "Type": "Episode",
                "Name": "Caf&#233; de Paris &amp; &quot;Co&quot;",
                "Id": "jf-episode-1",
                "SeriesName": "Caf&#233; Society",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "RunTimeTicks": 26660000000,
                "ProviderIds": {"Tvdb": "303821", "Imdb": "tt0583459"},
                "UserData": {"Played": False},
            },
            "PlaybackPositionTicks": 14470000000,
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["episode_title"], 'Café de Paris & "Co"')
        self.assertEqual(state["series_title"], "Café Society")

    @patch("app.live_playback._attach_resolved_image")
    @patch.object(JellyfinWebhookProcessor, "_process_media", return_value=None)
    @patch("app.providers.tmdb.find")
    def test_pause_and_stop_events_update_live_playback_state(
        self, mock_find, mock_process_media, mock_resolve_image
    ):
        """Pause should keep card state; stop should transition to stopped."""
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 1668,
                    "season_number": 1,
                    "episode_number": 1,
                },
            ],
            "tv_results": [],
        }

        play_payload = {
            "Event": "Play",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "Id": "jf-episode-2",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "RunTimeTicks": 26660000000,
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "UserData": {"Played": False},
            },
            "PlaybackPositionTicks": 6000000000,
        }
        pause_payload = {
            "Event": "Pause",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "Id": "jf-episode-2",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "RunTimeTicks": 26660000000,
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "UserData": {"Played": False},
            },
            "PlaybackPositionTicks": 7210000000,
        }
        stop_payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "Id": "jf-episode-2",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "UserData": {"Played": True},
            },
        }

        # Play
        play_response = self.client.post(
            self.url,
            data=json.dumps(play_payload),
            content_type="application/json",
        )
        self.assertEqual(play_response.status_code, 200)

        # Pause
        pause_response = self.client.post(
            self.url,
            data=json.dumps(pause_payload),
            content_type="application/json",
        )
        self.assertEqual(pause_response.status_code, 200)

        paused_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(paused_state)
        self.assertEqual(
            paused_state["status"],
            live_playback.PLAYBACK_STATUS_PAUSED,
        )
        self.assertEqual(paused_state["view_offset_seconds"], 721)

        # Stop
        stop_response = self.client.post(
            self.url,
            data=json.dumps(stop_payload),
            content_type="application/json",
        )
        self.assertEqual(stop_response.status_code, 200)

        stopped_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(stopped_state)
        self.assertEqual(
            stopped_state["status"],
            live_playback.PLAYBACK_STATUS_STOPPED,
        )
        mock_process_media.assert_called()
        mock_resolve_image.assert_called()

    @patch("app.live_playback._attach_resolved_image")
    @patch.object(JellyfinWebhookProcessor, "_process_media", return_value=None)
    @patch("app.providers.tmdb.find")
    def test_incomplete_stop_keeps_live_playback_grace_state(
        self, mock_find, mock_process_media, mock_resolve_image
    ):
        """An ordinary incomplete stop remains briefly as stopped."""
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 1668,
                    "season_number": 1,
                    "episode_number": 1,
                },
            ],
            "tv_results": [],
        }

        play_payload = {
            "Event": "Play",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "Id": "jf-episode-incomplete",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "RunTimeTicks": 26660000000,
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "UserData": {"Played": False},
            },
            "PlaybackPositionTicks": 6000000000,
        }
        stop_payload = {
            "Event": "Stop",
            "Item": {
                "Type": "Episode",
                "Name": "The One Where Monica Gets a Roommate",
                "Id": "jf-episode-incomplete",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "RunTimeTicks": 26660000000,
                "ProviderIds": {
                    "Tvdb": "303821",
                    "Imdb": "tt0583459",
                },
                "UserData": {"Played": False},
            },
            "PlaybackPositionTicks": 7000000000,
        }

        play_response = self.client.post(
            self.url,
            data=json.dumps(play_payload),
            content_type="application/json",
        )
        self.assertEqual(play_response.status_code, 200)

        stop_response = self.client.post(
            self.url,
            data=json.dumps(stop_payload),
            content_type="application/json",
        )
        self.assertEqual(stop_response.status_code, 200)

        stopped_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(stopped_state)
        self.assertEqual(
            stopped_state["status"],
            live_playback.PLAYBACK_STATUS_STOPPED,
        )
        self.assertEqual(stopped_state["view_offset_seconds"], 700)
        mock_process_media.assert_called()
        mock_resolve_image.assert_called()


MATRIX_METADATA = {
    "title": "The Matrix",
    "image": "https://example.com/matrix.jpg",
    "max_progress": 1,
    "provider_external_ids": {},
}

FRIENDS_METADATA = {
    "media_id": "1668",
    "title": "Friends",
    "image": "https://example.com/friends.jpg",
    "tvdb_id": "79175",
    "provider_external_ids": {"tmdb_id": "1668", "tvdb_id": "79175"},
    "season/1": {
        "season_number": 1,
        "image": "https://example.com/friends-s1.jpg",
        "episodes": [
            {
                "episode_number": 1,
                "runtime": 22,
                "air_date": None,
                "still_path": None,
                "name": "The Pilot",
                "overview": "",
            },
            {"episode_number": 2},
        ],
    },
}


@patch("app.live_playback._attach_resolved_image")
@patch("app.providers.tmdb.movie", return_value=MATRIX_METADATA)
@patch.object(
    JellyfinWebhookProcessor,
    "_find_tv_media_id",
    return_value=("1668", None, None),
)
@patch("app.providers.tmdb.get_tvdb_episode_image_map", return_value={})
@patch("app.providers.tmdb.tv_with_seasons", return_value=FRIENDS_METADATA)
class JellyfinWriteRulesTests(TestCase):
    """Only Stop and the user's own watched toggle write tracking rows (#1250).

    The Play/Stop gate is the shared rule in integrations/webhooks/
    write_policy.py (contract tests in test_webhook_write_policy.py); these
    check the real rows it leads to. UserDataSaved changes watch state only
    when Jellyfin says the user toggled the checkmark, never for progress
    saves, playback end, or our own watched-state push echoing back.
    """

    def setUp(self):
        """Create a user without anime routing so episodes stay TV."""
        self.user = get_user_model().objects.create_superuser(
            username="rules-user",
            token="rules-token",
        )
        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])
        self.processor = JellyfinWebhookProcessor()

    def tearDown(self):
        """Clear cached playback state created by webhook tests."""
        live_playback.clear_user_playback_state(self.user.id)

    def _enable(self, *, played=False, unplayed=False):
        self.user.jellyfin_mark_played_enabled = played
        self.user.jellyfin_mark_unplayed_enabled = unplayed
        self.user.save(
            update_fields=[
                "jellyfin_mark_played_enabled",
                "jellyfin_mark_unplayed_enabled",
            ],
        )

    def _movie(self, event, *, position=None, played=False, **extra):
        payload = {
            "Event": event,
            "Item": {
                "Name": "The Matrix",
                "Type": "Movie",
                "Id": "jellyfin-movie-1",
                "ProviderIds": {"Tmdb": "603"},
                "RunTimeTicks": 1000 * 10_000_000,
                "UserData": {
                    "Played": played,
                    "LastPlayedDate": "2026-09-20T20:00:00Z",
                },
            },
            **extra,
        }
        if position is not None:
            payload["PlaybackPositionTicks"] = position * 10_000_000
        return payload

    def _episode(self, event, *, played=False, **extra):
        return {
            "Event": event,
            "Item": {
                "Type": "Episode",
                "Name": "The Pilot",
                "SeriesName": "Friends",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProviderIds": {"Tmdb": "1668"},
                "RunTimeTicks": 1000 * 10_000_000,
                "UserData": {
                    "Played": played,
                    "LastPlayedDate": "2026-09-20T20:00:00Z",
                },
            },
            **extra,
        }

    def _episode_plays(self):
        return Episode.objects.filter(
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=1,
            related_season__user=self.user,
        )

    # -- Play / Stop ------------------------------------------------------

    def test_play_and_progress_events_never_write_rows(self, *_mocks):
        """A Play-only client updates Now Playing and nothing else."""
        for position in (0, 300, 900):
            self.processor.process_payload(
                self._movie("Play", position=position),
                self.user,
            )

        self.assertFalse(Movie.objects.filter(user=self.user).exists())
        self.assertFalse(PlaybackProgress.objects.filter(user=self.user).exists())
        self.assertIsNotNone(live_playback.get_user_playback_state(self.user.id))

    def test_unfinished_stop_after_a_minute_is_in_progress(self, *_mocks):
        """Past a minute, an unfinished Stop records In Progress."""
        self.processor.process_payload(
            self._movie("Stop", position=60),
            self.user,
        )
        movie = Movie.objects.get(user=self.user, item__media_id="603")
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)

    def test_finished_stop_completes(self, *_mocks):
        """80% or more on Stop still completes the movie."""
        self.processor.process_payload(
            self._movie("Stop", position=800),
            self.user,
        )
        movie = Movie.objects.get(user=self.user, item__media_id="603")
        self.assertEqual(movie.status, Status.COMPLETED.value)

    # -- UserDataSaved watched toggle ------------------------------------

    def test_toggle_played_marks_movie_watched_when_enabled(self, *_mocks):
        """Clicking watched in Jellyfin completes the movie at LastPlayedDate."""
        self._enable(played=True)
        self.processor.process_payload(
            self._movie("UserDataSaved", played=True, SaveReason="TogglePlayed"),
            self.user,
        )
        movie = Movie.objects.get(user=self.user, item__media_id="603")
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.end_date, datetime(2026, 9, 20, 20, 0, tzinfo=UTC))

    def test_toggle_played_marks_episode_watched_when_enabled(self, *_mocks):
        """Clicking watched on an episode records one play."""
        self._enable(played=True)
        self.processor.process_payload(
            self._episode("UserDataSaved", played=True, SaveReason="TogglePlayed"),
            self.user,
        )
        self.assertEqual(self._episode_plays().count(), 1)

    def test_toggle_played_ignored_when_disabled(self, *_mocks):
        """The checkmark only syncs once the user opts in."""
        self.processor.process_payload(
            self._movie("UserDataSaved", played=True, SaveReason="TogglePlayed"),
            self.user,
        )
        self.processor.process_payload(
            self._episode("UserDataSaved", played=True, SaveReason="TogglePlayed"),
            self.user,
        )
        self.assertFalse(Movie.objects.filter(user=self.user).exists())
        self.assertFalse(self._episode_plays().exists())

    def test_other_save_reasons_never_change_watch_state(self, *_mocks):
        """Progress saves, playback end and old templates are not a toggle."""
        self._enable(played=True, unplayed=True)
        for reason in ("PlaybackProgress", "PlaybackFinished", "UpdateUserRating"):
            with self.subTest(reason=reason):
                self.processor.process_payload(
                    self._movie("UserDataSaved", played=True, SaveReason=reason),
                    self.user,
                )
        # A template from before SaveReason existed.
        self.processor.process_payload(
            self._movie("UserDataSaved", played=True),
            self.user,
        )
        self.assertFalse(Movie.objects.filter(user=self.user).exists())

    def test_toggle_unplayed_retracts_only_when_enabled(self, *_mocks):
        """Unchecking watched reverts state only with the unplayed opt-in."""
        self._enable(played=True)
        self.processor.process_payload(
            self._episode("UserDataSaved", played=True, SaveReason="TogglePlayed"),
            self.user,
        )
        unmark = self._episode(
            "UserDataSaved",
            played=False,
            SaveReason="TogglePlayed",
        )

        self.processor.process_payload(unmark, self.user)
        self.assertEqual(self._episode_plays().count(), 1)

        self._enable(played=True, unplayed=True)
        self.processor.process_payload(unmark, self.user)
        self.assertEqual(self._episode_plays().count(), 0)

    def test_rating_and_toggle_in_one_save_both_apply(self, *_mocks):
        """A save carrying a rating and a toggle applies both."""
        self._enable(played=True)
        payload = self._movie(
            "UserDataSaved",
            played=True,
            SaveReason="TogglePlayed",
        )
        payload["Item"]["UserData"]["Rating"] = 8
        self.processor.process_payload(payload, self.user)

        movie = Movie.objects.get(user=self.user, item__media_id="603")
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.score, 8)

    # -- Echo guard -----------------------------------------------------

    def test_toggle_on_watched_movie_adds_no_play(self, *_mocks):
        """Our push echoing back as a toggle is agreement, not a rewatch."""
        self._enable(played=True)
        self.processor.process_payload(
            self._movie("Stop", position=900),
            self.user,
        )
        echo = self._movie("UserDataSaved", played=True, SaveReason="TogglePlayed")
        echo["Item"]["UserData"]["LastPlayedDate"] = "2026-09-25T09:00:00Z"
        self.processor.process_payload(echo, self.user)

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    def test_toggle_on_watched_episode_adds_no_play(self, *_mocks):
        """An echo days later, outside the dedupe window, adds no play."""
        self._enable(played=True)
        self.processor.process_payload(
            self._episode("UserDataSaved", played=True, SaveReason="TogglePlayed"),
            self.user,
        )
        echo = self._episode("UserDataSaved", played=True, SaveReason="TogglePlayed")
        echo["Item"]["UserData"]["LastPlayedDate"] = "2026-09-25T09:00:00Z"
        self.processor.process_payload(echo, self.user)

        self.assertEqual(self._episode_plays().count(), 1)

    def test_unofficial_mark_played_on_watched_movie_adds_no_play(self, *_mocks):
        """The same guard covers the unofficial plugin's MarkPlayed."""
        self._enable(played=True)
        self.processor.process_payload(
            self._movie("Stop", position=900),
            self.user,
        )
        mark = self._movie("MarkPlayed", played=True)
        mark["Item"]["UserData"]["LastPlayedDate"] = "2026-09-25T09:00:00Z"
        self.processor.process_payload(mark, self.user)

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 1)

    def test_finished_stop_rewatch_still_counts(self, *_mocks):
        """The guard is for manual marks only; a real second play still logs."""
        first = self._movie("Stop", position=900)
        self.processor.process_payload(first, self.user)
        second = self._movie("Stop", position=900, played=True)
        second["Item"]["UserData"]["LastPlayedDate"] = "2026-09-25T09:00:00Z"
        self.processor.process_payload(second, self.user)

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 2)
