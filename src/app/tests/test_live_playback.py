"""Tests for cache-backed live playback state and request-path purity."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse, set_script_prefix
from django.utils import timezone

from app import live_playback
from app.models import Item, ItemProviderLink, MediaTypes, PlaybackProgress, Sources


class ScrobbleProgressFloorTests(TestCase):
    """A scrobbled title is treated as being near its end."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="scrobblefloor",
            password="pw",
        )

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    @patch("app.live_playback._attach_resolved_image")
    def _scrobble(self, _mock_image, *, offset, duration=5340):
        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type="media.scrobble",
            playback_media_type=MediaTypes.MOVIE.value,
            media_id="701",
            source=Sources.TMDB.value,
            rating_key="rk-1",
            title="A Movie",
            view_offset_seconds=offset,
            duration_seconds=duration,
        )
        return live_playback.get_user_playback_state(self.user.id)

    @patch("app.live_playback._attach_resolved_image")
    def test_offsetless_scrobble_falls_back_to_the_threshold(self, _mock_image):
        """Plex sends the scrobble without one; the cached one can be stale."""
        self._scrobble(offset=1871)  # last position before a seek to the end
        state = self._scrobble(offset=None)

        self.assertEqual(state["view_offset_seconds"], 4806)

    def test_reported_offset_is_always_kept(self):
        """A server scrobbling below the threshold still knows best."""
        state = self._scrobble(offset=1871)

        self.assertEqual(state["view_offset_seconds"], 1871)

    @patch("app.live_playback._attach_resolved_image")
    def test_card_expires_shortly_after_an_offsetless_scrobble(self, _mock_image):
        """The card must not linger for the rest of the runtime."""
        self._scrobble(offset=1871)
        state = self._scrobble(offset=None)

        remaining = state["scrobble_expires_at_ts"] - state["updated_at_ts"]
        self.assertLessEqual(remaining, 5340 * 0.1 + 30)

    def test_missing_duration_keeps_the_fallback_expiry(self):
        """Without a duration there is nothing to take a share of."""
        state = self._scrobble(offset=1871, duration=None)

        remaining = state["scrobble_expires_at_ts"] - state["updated_at_ts"]
        self.assertEqual(remaining, live_playback.PLAYBACK_SCROBBLE_FALLBACK_SECONDS)

    @patch("app.live_playback._attach_resolved_image")
    def test_seeking_back_after_a_scrobble_is_not_floored(self, _mock_image):
        """Skipping back into the credits must not jump the card forward."""
        self._scrobble(offset=5300)

        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type="media.resume",
            playback_media_type=MediaTypes.MOVIE.value,
            media_id="701",
            source=Sources.TMDB.value,
            rating_key="rk-1",
            title="A Movie",
            view_offset_seconds=600,
            duration_seconds=5340,
        )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["view_offset_seconds"], 600)


class OffsetlessPauseTests(TestCase):
    """A pause must keep the position playing had already established."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="offsetlesspause",
            password="pw",
        )

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    @patch("app.live_playback._attach_resolved_image")
    def _event(self, _mock_image, *, event_type, offset):
        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type=event_type,
            playback_media_type=MediaTypes.MOVIE.value,
            media_id="701",
            source=Sources.TMDB.value,
            rating_key="rk-1",
            title="A Movie",
            view_offset_seconds=offset,
            duration_seconds=5340,
        )

    def test_offsetless_pause_keeps_the_extrapolated_position(self):
        """Not every client reports a view offset, and a pause writes state.

        Storing the raw offset there discarded what playing had established: a
        session that began at zero and ran two minutes was stored as zero the
        moment it was paused, and every reader showed 0:00 for something two
        minutes in.
        """
        self._event(event_type="media.play", offset=0)

        # Two minutes of playback, then a pause the client reports no offset for.
        state = live_playback.get_user_playback_state(self.user.id)
        state["updated_at_ts"] = state["updated_at_ts"] - 120
        live_playback.set_user_playback_state(self.user.id, state)

        self._event(event_type="media.pause", offset=None)
        paused = live_playback.get_user_playback_state(self.user.id)

        self.assertEqual(paused["status"], live_playback.PLAYBACK_STATUS_PAUSED)
        self.assertGreaterEqual(paused["view_offset_seconds"], 118)

    def test_a_reported_offset_still_wins(self):
        """The estimate only stands in when the event says nothing."""
        self._event(event_type="media.play", offset=0)
        self._event(event_type="media.pause", offset=42)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["view_offset_seconds"], 42)


class CardEventOrderTests(TestCase):
    """The card orders queued events by fractional receipt time."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="cardorder",
            password="pw",
        )
        self.base = float(live_playback._now_ts())

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    @patch("app.live_playback._attach_resolved_image")
    def _event(self, _mock_image, *, event_type, offset, event_ts):
        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type=event_type,
            playback_media_type=MediaTypes.MOVIE.value,
            media_id="701",
            source=Sources.TMDB.value,
            rating_key="rk-1",
            title="A Movie",
            view_offset_seconds=offset,
            duration_seconds=5340,
            event_ts=event_ts,
        )

    def _state(self):
        return live_playback.get_user_playback_state(self.user.id)

    def test_older_event_in_the_same_second_is_ignored(self):
        self._event(event_type="media.pause", offset=900, event_ts=self.base + 0.9)
        self._event(event_type="media.play", offset=0, event_ts=self.base + 0.1)

        state = self._state()
        self.assertEqual(state["status"], live_playback.PLAYBACK_STATUS_PAUSED)
        self.assertEqual(state["view_offset_seconds"], 900)
        self.assertEqual(state["event_ts"], self.base + 0.9)
        # The card's display timestamps stay whole seconds.
        self.assertEqual(state["updated_at_ts"], int(self.base))

    def test_card_from_before_fractional_times_orders_by_whole_seconds(self):
        """A cached card with only ``updated_at_ts`` still drops older events."""
        self._event(event_type="media.pause", offset=900, event_ts=self.base)
        state = self._state()
        state.pop("event_ts", None)
        live_playback.set_user_playback_state(self.user.id, state)

        self._event(event_type="media.play", offset=0, event_ts=self.base - 1)
        self.assertEqual(self._state()["view_offset_seconds"], 900)

        self._event(event_type="media.play", offset=950, event_ts=self.base + 0.5)
        self.assertEqual(self._state()["view_offset_seconds"], 950)


class CardTitleTests(TestCase):
    """The card names the show even before its episode is saved."""

    def test_unsaved_episode_uses_the_title_the_client_sent(self):
        state = {"media_type": MediaTypes.EPISODE.value, "title": "Ranma 1/2"}

        self.assertEqual(live_playback._resolve_card_title(state, None), "Ranma 1/2")

    def test_no_title_at_all_says_now_playing(self):
        state = {"media_type": MediaTypes.EPISODE.value}

        self.assertEqual(
            live_playback._resolve_card_title(state, None),
            "Now Playing",
        )


class ApplyPlaybackEventImageTests(TestCase):
    """Image resolution happens when webhook events are applied."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="playbackimg",
            password="pw",
        )

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    def _apply_play(self, **overrides):
        kwargs = {
            "user_id": self.user.id,
            "event_type": "media.play",
            "playback_media_type": MediaTypes.EPISODE.value,
            "media_id": "1396",
            "source": Sources.TMDB.value,
            "rating_key": "rk-1",
            "title": "Pilot",
            "series_title": "Breaking Bad",
            "episode_title": "Pilot",
            "season_number": 1,
            "episode_number": 1,
            "view_offset_seconds": 60,
            "duration_seconds": 3000,
        }
        kwargs.update(overrides)
        live_playback.apply_playback_event(**kwargs)

    @patch("app.live_playback._resolve_landscape_image")
    def test_play_event_stores_resolved_image_in_state(self, mock_resolve):
        mock_resolve.return_value = ("http://img.example/still.jpg", "primary")

        self._apply_play()

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], "http://img.example/still.jpg")
        self.assertEqual(state["image_source"], "primary")
        self.assertIn("image_resolved_at_ts", state)
        mock_resolve.assert_called_once()

    @patch("app.live_playback._resolve_landscape_image")
    def test_matching_state_carries_image_without_reresolving(self, mock_resolve):
        mock_resolve.return_value = ("http://img.example/still.jpg", "primary")

        self._apply_play()
        self._apply_play(event_type="media.pause", view_offset_seconds=120)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], "http://img.example/still.jpg")
        self.assertEqual(state["status"], live_playback.PLAYBACK_STATUS_PAUSED)
        self.assertEqual(
            state["image_resolver_version"],
            live_playback.PLAYBACK_IMAGE_RESOLVER_VERSION,
        )
        mock_resolve.assert_called_once()

    @patch("app.live_playback._resolve_landscape_image")
    def test_legacy_cached_image_is_resolved_again(self, mock_resolve):
        mock_resolve.return_value = (
            "http://img.example/season-backdrop.jpg",
            "fallback",
        )
        self._apply_play()
        state = live_playback.get_user_playback_state(self.user.id)
        state["image"] = "http://img.example/old-episode-still.jpg"
        state.pop("image_resolver_version", None)
        live_playback.set_user_playback_state(self.user.id, state)
        mock_resolve.reset_mock()

        self._apply_play(event_type="media.pause", view_offset_seconds=120)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], "http://img.example/season-backdrop.jpg")
        self.assertEqual(state["image_source"], "fallback")
        self.assertEqual(
            state["image_resolver_version"],
            live_playback.PLAYBACK_IMAGE_RESOLVER_VERSION,
        )
        mock_resolve.assert_called_once()

    def test_episode_change_does_not_carry_previous_image(self):
        first_image = "https://images.example.com/ranma-s02e01.jpg"
        second_image = "https://images.example.com/ranma-s02e02.jpg"
        for episode_number, image in ((1, first_image), (2, second_image)):
            Item.objects.create(
                media_id="451479",
                source=Sources.TVDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Ranma episode {episode_number}",
                image=image,
                season_number=2,
                episode_number=episode_number,
            )

        self._apply_play(
            source=Sources.TVDB.value,
            media_id="451479",
            rating_key=None,
            title="Ranma episode 1",
            episode_title="Ranma episode 1",
            season_number=2,
            episode_number=1,
        )
        self._apply_play(
            source=Sources.TVDB.value,
            media_id="451479",
            rating_key=None,
            title="Ranma episode 2",
            episode_title="Ranma episode 2",
            season_number=2,
            episode_number=2,
            view_offset_seconds=0,
        )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["episode_number"], 2)
        self.assertEqual(state["image"], second_image)
        self.assertEqual(state["image_source"], "primary")

    @patch("app.live_playback._resolve_landscape_image")
    def test_resolution_failure_leaves_state_usable(self, mock_resolve):
        mock_resolve.side_effect = RuntimeError("provider down")

        self._apply_play()

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        self.assertNotIn("image", state)

    @patch("app.live_playback._resolve_landscape_image")
    def test_caller_supplied_image_skips_resolution(self, mock_resolve):
        """A MAL cour card carries artwork the episode resolver cannot look up."""
        self._apply_play(
            source=Sources.MAL.value,
            media_id="849",
            image="https://example.com/haruhi.jpg",
        )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], "https://example.com/haruhi.jpg")
        self.assertEqual(state["image_source"], "primary")
        mock_resolve.assert_not_called()

    def test_tvdb_episode_uses_show_artwork_when_episode_image_is_placeholder(self):
        show_image = "https://images.example.com/tvdb-show.jpg"
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Ranma ½ (2024)",
            image=show_image,
        )
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Ranmas Schwäche",
            image=settings.IMG_NONE,
            season_number=2,
            episode_number=1,
        )

        self._apply_play(
            source=Sources.TVDB.value,
            media_id="451479",
            title="Ranmas Schwäche",
            series_title="Ranma ½ (2024)",
            episode_title="Ranmas Schwäche",
            season_number=2,
            episode_number=1,
        )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], show_image)
        self.assertEqual(state["image_source"], "fallback")

    @patch(
        "app.live_playback._fetch_tmdb_season_backdrop",
        return_value=(None, "none"),
    )
    @patch("app.live_playback._fetch_episode_still")
    @patch("app.helpers.get_tmdb_backdrop_image")
    def test_tvdb_episode_uses_tmdb_cross_reference_for_artwork(
        self,
        mock_backdrop,
        mock_fetch,
        _mock_season_backdrop,
    ):
        mock_backdrop.return_value = "https://images.example.com/tvdb-backdrop.jpg"
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Ranma ½ (2024)",
            image=settings.IMG_NONE,
            provider_external_ids={"tmdb_id": "259140"},
        )
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Ranmas Schwäche",
            image=settings.IMG_NONE,
            season_number=2,
            episode_number=1,
        )

        self._apply_play(
            source=Sources.TVDB.value,
            media_id="451479",
            title="Ranmas Schwäche",
            series_title="Ranma ½ (2024)",
            episode_title="Ranmas Schwäche",
            season_number=2,
            episode_number=1,
        )

        mock_fetch.assert_not_called()
        mock_backdrop.assert_called_once_with(MediaTypes.TV.value, "259140")
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], "https://images.example.com/tvdb-backdrop.jpg")

    @patch(
        "app.live_playback._fetch_tmdb_season_backdrop",
        return_value=(None, "none"),
    )
    @patch("app.live_playback._fetch_episode_still")
    @patch("app.helpers.get_tmdb_backdrop_image", return_value=None)
    def test_tvdb_series_uses_stored_tmdb_external_id_for_poster(
        self,
        mock_backdrop,
        mock_fetch,
        _mock_season_backdrop,
    ):
        poster = "https://image.tmdb.org/t/p/w500/the-100-poster.jpg"
        Item.objects.create(
            media_id="48866",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="The 100",
            image=poster,
            provider_external_ids={"tvdb_id": "268592"},
        )
        Item.objects.create(
            media_id="268592",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Lügen und Geflüster",
            image=settings.IMG_NONE,
            season_number=4,
            episode_number=4,
        )

        self._apply_play(
            source=Sources.TVDB.value,
            media_id="268592",
            title="Lügen und Geflüster",
            series_title="The 100",
            season_number=4,
            episode_number=4,
        )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], poster)
        self.assertEqual(state["image_source"], "fallback")
        mock_backdrop.assert_called_once_with(MediaTypes.TV.value, "48866")
        mock_fetch.assert_not_called()

    @patch(
        "app.live_playback._fetch_tmdb_season_backdrop",
        return_value=(None, "none"),
    )
    @patch("app.providers.tmdb.tv")
    @patch("app.live_playback._fetch_episode_still")
    @patch("app.helpers.get_tmdb_backdrop_image", return_value=None)
    def test_tvdb_series_uses_provider_link_for_poster(
        self,
        mock_backdrop,
        mock_fetch,
        mock_tv,
        _mock_season_backdrop,
    ):
        poster = "https://image.tmdb.org/t/p/w500/the-100-poster.jpg"
        tmdb_show = Item.objects.create(
            media_id="48866",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="The 100",
            image=settings.IMG_NONE,
        )
        ItemProviderLink.objects.create(
            item=tmdb_show,
            provider=Sources.TVDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="268592",
        )
        Item.objects.create(
            media_id="268592",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Lügen und Geflüster",
            image=settings.IMG_NONE,
            season_number=4,
            episode_number=4,
        )
        mock_tv.return_value = {"image": poster}

        self._apply_play(
            source=Sources.TVDB.value,
            media_id="268592",
            title="Lügen und Geflüster",
            series_title="The 100",
            season_number=4,
            episode_number=4,
        )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], poster)
        self.assertEqual(state["image_source"], "fallback")
        mock_tv.assert_called_once_with("48866")
        mock_fetch.assert_not_called()

    @patch("app.live_playback._fetch_tmdb_season_backdrop")
    @patch("app.providers.tmdb.tv")
    @patch("app.helpers.get_tmdb_backdrop_image", return_value=None)
    def test_tvdb_series_with_multiple_tmdb_matches_does_not_guess(
        self,
        mock_backdrop,
        mock_tv,
        mock_season_backdrop,
    ):
        for media_id in ("48866", "99999"):
            Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                title="Conflicting show",
                image=f"https://image.tmdb.org/t/p/w500/{media_id}.jpg",
                provider_external_ids={"tvdb_id": "268592"},
            )
        Item.objects.create(
            media_id="268592",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Lügen und Geflüster",
            image=settings.IMG_NONE,
            season_number=4,
            episode_number=4,
        )

        self._apply_play(
            source=Sources.TVDB.value,
            media_id="268592",
            title="Lügen und Geflüster",
            series_title="The 100",
            season_number=4,
            episode_number=4,
        )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNone(state.get("image"))
        mock_backdrop.assert_not_called()
        mock_tv.assert_not_called()
        mock_season_backdrop.assert_not_called()

    def test_mapped_tmdb_show_uses_poster_during_plex_playback(self):
        poster = "https://image.tmdb.org/t/p/w500/the-100-poster.jpg"
        item = Item.objects.create(
            media_id="48866",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="The 100",
            image=settings.IMG_NONE,
        )
        payload = {
            "event": "media.play",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "The 100",
                "title": "The 100 S04E04",
                "parentIndex": 4,
                "index": 4,
                "ratingKey": "rk-the-100-s04e04",
                "duration": 2600000,
            },
        }

        def fake_tv(_media_id):
            from app.providers import services

            services.require_live_provider(Sources.TMDB.value)
            return {"image": poster}

        with (
            patch(
                "app.live_playback._fetch_episode_still", return_value=(None, "none")
            ),
            patch("app.helpers.get_tmdb_backdrop_image", return_value=None),
            patch("app.providers.tmdb.tv", side_effect=fake_tv),
        ):
            live_playback.apply_plex_event(
                user_id=self.user.id,
                payload=payload,
                playback_media_type=MediaTypes.EPISODE.value,
                media_id="48866",
                source=Sources.TMDB.value,
                mapped_item=item,
                season_number=4,
                episode_number=4,
                store_progress=False,
            )

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], poster)
        self.assertEqual(state["image_source"], "fallback")


class LandscapeImageFallbackTests(TestCase):
    """Now-playing artwork falls back when TMDB has no episode still."""

    def test_tmdb_episode_uses_show_poster_when_still_and_backdrop_are_missing(self):
        poster = "https://image.tmdb.org/t/p/w500/show-poster.jpg"
        state = {
            "media_type": MediaTypes.EPISODE.value,
            "media_id": "259140",
            "source": Sources.TMDB.value,
            "series_title": "Ranma ½ (2024)",
            "season_number": 2,
            "episode_number": 1,
        }

        with (
            patch(
                "app.providers.tmdb.tv",
                return_value={"image": poster},
            ) as mock_tv,
            patch("app.helpers.get_tmdb_backdrop_image", return_value=None),
            patch(
                "app.live_playback._fetch_episode_still",
                return_value=(None, "none"),
            ),
            patch(
                "app.live_playback._fetch_tmdb_season_backdrop",
                return_value=(None, "none"),
            ),
        ):
            image, image_source = live_playback._resolve_landscape_image(state, None)

        self.assertEqual(image, poster)
        self.assertEqual(image_source, "fallback")
        mock_tv.assert_called_once_with("259140")


class TmdbSeasonBackdropTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_tmdb_episode_keeps_its_still_over_a_season_backdrop(self):
        episode_still = "https://image.tmdb.org/t/p/w500/episode-still.jpg"
        season_backdrop = "https://image.tmdb.org/t/p/w1280/season-backdrop.jpg"
        state_item = Item.objects.create(
            media_id="259140",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Ranmas Schwäche",
            image=episode_still,
            season_number=2,
            episode_number=1,
        )
        state = {
            "media_type": MediaTypes.EPISODE.value,
            "media_id": "259140",
            "source": Sources.TMDB.value,
            "season_number": 2,
            "episode_number": 1,
        }

        with (
            patch(
                "app.live_playback._fetch_tmdb_season_backdrop",
                return_value=(season_backdrop, "primary"),
            ) as mock_season,
            patch("app.live_playback._fetch_episode_still") as mock_still,
            patch("app.helpers.get_tmdb_backdrop_image") as mock_backdrop,
        ):
            image, image_source = live_playback._resolve_landscape_image(
                state, state_item
            )

        self.assertEqual(image, episode_still)
        self.assertEqual(image_source, "primary")
        mock_season.assert_not_called()
        mock_still.assert_not_called()
        mock_backdrop.assert_not_called()

    @patch("app.providers.tmdb.carousel_media")
    def test_season_backdrop_is_fetched_once_and_cached(self, mock_carousel):
        mock_carousel.return_value = {
            "backdrop_path": None,
            "photos": [{"file_path": "/season-2-backdrop.jpg"}],
        }
        expected = (
            "https://image.tmdb.org/t/p/w1280/season-2-backdrop.jpg",
            "primary",
        )

        results = [
            live_playback._fetch_tmdb_season_backdrop("259140", 2) for _ in range(2)
        ]

        self.assertEqual(results, [expected, expected])
        mock_carousel.assert_called_once_with(
            MediaTypes.SEASON.value,
            "259140",
            season_number=2,
        )

    @patch("app.providers.tmdb.carousel_media")
    def test_missing_season_backdrop_is_negative_cached(self, mock_carousel):
        mock_carousel.return_value = {"backdrop_path": None, "photos": []}

        first = live_playback._fetch_tmdb_season_backdrop("259140", 2)
        second = live_playback._fetch_tmdb_season_backdrop("259140", 2)

        self.assertEqual(first, (None, "none"))
        self.assertEqual(second, first)
        mock_carousel.assert_called_once()

    def test_tvdb_episode_prefers_tmdb_season_backdrop_over_stored_still(self):
        episode_still = "https://images.example.com/tvdb-episode-still.jpg"
        season_backdrop = "https://image.tmdb.org/t/p/w1280/tvdb-season-backdrop.jpg"
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Ranma ½ (2024)",
            image=settings.IMG_NONE,
            provider_external_ids={"tmdb_id": "259140"},
        )
        state_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Ranmas Schwäche",
            image=episode_still,
            season_number=2,
            episode_number=1,
        )
        state = {
            "media_type": MediaTypes.EPISODE.value,
            "media_id": "451479",
            "source": Sources.TVDB.value,
            "season_number": 2,
            "episode_number": 1,
        }

        with (
            patch(
                "app.live_playback._fetch_tmdb_season_backdrop",
                return_value=(season_backdrop, "primary"),
            ) as mock_season,
            patch("app.live_playback._fetch_episode_still") as mock_still,
            patch("app.helpers.get_tmdb_backdrop_image") as mock_backdrop,
        ):
            image, image_source = live_playback._resolve_landscape_image(
                state, state_item
            )

        self.assertEqual(image, season_backdrop)
        self.assertEqual(image_source, "primary")
        mock_season.assert_called_once_with("259140", 2)
        mock_still.assert_not_called()
        mock_backdrop.assert_not_called()

    @patch("app.providers.tmdb.carousel_media")
    def test_tvdb_season_backdrop_is_shared_and_cached_across_episodes(
        self, mock_carousel
    ):
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Ranma ½ (2024)",
            image=settings.IMG_NONE,
            provider_external_ids={"tmdb_id": "259140"},
        )
        mock_carousel.return_value = {
            "backdrop_path": None,
            "photos": [{"file_path": "/tvdb-season-2-backdrop.jpg"}],
        }
        states = [
            {
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "451479",
                "source": Sources.TVDB.value,
                "season_number": 2,
                "episode_number": episode_number,
            }
            for episode_number in (1, 2)
        ]
        expected = (
            "https://image.tmdb.org/t/p/w1280/tvdb-season-2-backdrop.jpg",
            "primary",
        )

        results = [
            live_playback._resolve_landscape_image(state, None) for state in states
        ]

        self.assertEqual(results, [expected, expected])
        mock_carousel.assert_called_once_with(
            MediaTypes.SEASON.value,
            "259140",
            season_number=2,
        )

    def test_tvdb_missing_season_backdrop_uses_show_backdrop_before_episode_still(
        self,
    ):
        episode_still = "https://images.example.com/tvdb-episode-still.jpg"
        show_backdrop = "https://image.tmdb.org/t/p/w1280/tvdb-show-backdrop.jpg"
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Ranma ½ (2024)",
            image=settings.IMG_NONE,
            provider_external_ids={"tmdb_id": "259140"},
        )
        state_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Ranmas Schwäche",
            image=episode_still,
            season_number=2,
            episode_number=2,
        )
        state = {
            "media_type": MediaTypes.EPISODE.value,
            "media_id": "451479",
            "source": Sources.TVDB.value,
            "season_number": 2,
            "episode_number": 2,
        }

        with (
            patch(
                "app.live_playback._fetch_tmdb_season_backdrop",
                return_value=(None, "none"),
            ),
            patch(
                "app.helpers.get_tmdb_backdrop_image",
                return_value=show_backdrop,
            ) as mock_backdrop,
        ):
            image, image_source = live_playback._resolve_landscape_image(
                state, state_item
            )

        self.assertEqual(image, show_backdrop)
        self.assertEqual(image_source, "fallback")
        mock_backdrop.assert_called_once_with(MediaTypes.TV.value, "259140")


class FetchEpisodeStillCacheTests(TestCase):
    """Episode still lookups are cached, including failures."""

    def tearDown(self):
        cache.clear()
        super().tearDown()

    @patch("app.providers.tmdb.episode")
    def test_failure_is_negative_cached(self, mock_episode):
        mock_episode.side_effect = RuntimeError("tmdb 404")

        first = live_playback._fetch_episode_still("1", 2, 3)
        second = live_playback._fetch_episode_still("1", 2, 3)

        self.assertEqual(first, (None, "none"))
        self.assertEqual(second, (None, "none"))
        mock_episode.assert_called_once()

    @patch("app.providers.tmdb.episode")
    def test_success_is_cached(self, mock_episode):
        mock_episode.return_value = {
            "image": "http://img.example/ep.jpg",
            "image_source": "primary",
        }

        first = live_playback._fetch_episode_still("1", 2, 3)
        second = live_playback._fetch_episode_still("1", 2, 3)

        self.assertEqual(first, ("http://img.example/ep.jpg", "primary"))
        self.assertEqual(second, first)
        mock_episode.assert_called_once()


class PlaybackExpiryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="playbackexpiry")
        self.client.force_login(self.user)
        self.started_at = timezone.now().replace(microsecond=0)
        self.addCleanup(live_playback.clear_user_playback_state, self.user.id)

    def _event(self, event_type="media.play", *, duration=3480, offset=0, **kwargs):
        with patch("app.live_playback.timezone.now", return_value=self.started_at):
            live_playback.apply_playback_event(
                user_id=self.user.id,
                event_type=event_type,
                playback_media_type=MediaTypes.EPISODE.value,
                media_id="87012",
                rating_key="bread-week",
                series_title="The Great British Baking Show",
                episode_title="Bread Week",
                season_number=9,
                episode_number=3,
                view_offset_seconds=offset,
                duration_seconds=duration,
                image="https://example.test/bread-week.jpg",
                **kwargs,
            )

    def test_play_without_a_follow_up_expires_on_web_and_native_home(self):
        # Seed the last event and clock from the shape of an existing Plex card.
        self._event()
        for elapsed, expected in ((3509, True), (3510, False)):
            with (
                self.subTest(elapsed=elapsed),
                patch(
                    "app.live_playback.timezone.now",
                    return_value=self.started_at + timedelta(seconds=elapsed),
                ),
            ):
                web = self.client.get(reverse("active_playback_fragment"))
                native = self.client.get("/api/v1/playback/home-cards/")
                self.assertEqual(web.status_code, 200)
                self.assertEqual(native.status_code, 200)
                self.assertEqual(
                    (b"Bread Week" in web.content, bool(native.json()["cards"])),
                    (expected, expected),
                    "Bread Week visible on Web and included in native Home cards",
                )

    def test_play_uses_the_remaining_runtime_after_a_seek(self):
        self._event(offset=3000)
        self.assertIsNotNone(self._state_at(509))
        self.assertIsNone(self._state_at(510))

    def test_play_without_runtime_keeps_the_hard_expiry(self):
        self._event(duration=0)
        self.assertIsNotNone(self._state_at(14399))
        self.assertIsNone(self._state_at(14400))

    def test_paused_card_uses_pause_expiry_even_at_the_end(self):
        self._event("media.pause", offset=3470)
        self.assertIsNotNone(self._state_at(40))
        self.assertIsNone(self._state_at(2700))

    def test_checkin_keeps_its_explicit_end(self):
        self._event(
            duration=60,
            checkin_token="manual",
            ends_at_ts=int(self.started_at.timestamp()) + 120,
        )
        self.assertIsNotNone(self._state_at(119))
        self.assertIsNone(self._state_at(120))

    def _state_at(self, elapsed):
        return live_playback.get_user_playback_state(
            self.user.id,
            now=self.started_at + timedelta(seconds=elapsed),
        )


class RequestPathPurityTests(TestCase):
    """The playback card endpoints never call metadata providers."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="purity",
            password="pw",
        )
        self.client.force_login(self.user)

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    def _seed_episode_state_without_image(self):
        now_ts = live_playback._now_ts()
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "event_type": "media.play",
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1396",
                "source": Sources.TMDB.value,
                "rating_key": "rk-1",
                "title": "Pilot",
                "series_title": "Breaking Bad",
                "episode_title": "Pilot",
                "season_number": 1,
                "episode_number": 1,
                "view_offset_seconds": 60,
                "duration_seconds": 3000,
                "started_at_ts": now_ts,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 3600,
                "pause_expires_at_ts": None,
                "scrobble_expires_at_ts": None,
            },
        )

    @patch("app.tasks.resolve_playback_image.delay")
    @patch(
        "app.providers.services.api_request",
        side_effect=AssertionError("provider called from request path"),
    )
    def test_active_playback_fragment_never_calls_providers(
        self,
        _mock_api,
        mock_fill,
    ):
        self._seed_episode_state_without_image()

        response = self.client.get(reverse("active_playback_fragment"))

        self.assertEqual(response.status_code, 200)
        mock_fill.assert_called_once_with(self.user.id, None)

    @patch("app.tasks.resolve_playback_image.delay")
    @patch(
        "app.providers.services.api_request",
        side_effect=AssertionError("provider called from request path"),
    )
    def test_card_uses_stored_image_without_enqueueing(self, _mock_api, mock_fill):
        self._seed_episode_state_without_image()
        state = cache.get(live_playback._cache_key(self.user.id))
        state["image"] = "http://img.example/still.jpg"
        state["image_source"] = "primary"
        live_playback.set_user_playback_state(self.user.id, state)

        card = live_playback.build_home_playback_card(self.user)

        self.assertEqual(card["image"], "http://img.example/still.jpg")
        mock_fill.assert_not_called()

    @patch("app.tasks_interactive.resolve_playback_image.delay")
    @patch(
        "app.providers.services.api_request",
        side_effect=AssertionError("provider called from request path"),
    )
    def test_cached_tvdb_placeholder_uses_show_artwork(self, _mock_api, mock_fill):
        show_image = "https://images.example.com/tvdb-show.jpg"
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            title="Ranma ½ (2024)",
            image=show_image,
        )
        Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Ranmas Schwäche",
            image=settings.IMG_NONE,
            season_number=2,
            episode_number=1,
        )
        self._seed_episode_state_without_image()
        state = cache.get(live_playback._cache_key(self.user.id))
        state.update(
            media_id="451479",
            source=Sources.TVDB.value,
            season_number=2,
            episode_number=1,
            image=settings.IMG_NONE,
        )
        live_playback.set_user_playback_state(self.user.id, state)

        card = live_playback.build_home_playback_card(self.user)

        self.assertEqual(card["image"], show_image)
        self.assertEqual(card["image_source"], "fallback")
        mock_fill.assert_called_once_with(self.user.id, None)

    @patch("app.tasks.resolve_playback_image.delay")
    @patch(
        "app.providers.services.api_request",
        side_effect=AssertionError("provider called from request path"),
    )
    def test_fill_task_enqueue_is_guarded(self, _mock_api, mock_fill):
        self._seed_episode_state_without_image()

        live_playback.build_home_playback_card(self.user)
        live_playback.build_home_playback_card(self.user)

        mock_fill.assert_called_once_with(self.user.id, None)


class MalCourCardTests(TestCase):
    """A MAL-sourced episode card renders as a flat anime cour."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="malcard")
        self.user.anime_enabled = True
        self.user.save()

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    def _seed(self):
        now_ts = live_playback._now_ts()
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "event_type": "media.play",
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "849",
                "source": Sources.MAL.value,
                "series_title": "Suzumiya Haruhi no Yuutsu",
                "season_number": None,
                "episode_number": 3,
                "image": "https://example.com/haruhi.jpg",
                "image_source": "primary",
                "view_offset_seconds": 60,
                "duration_seconds": 1400,
                "started_at_ts": now_ts,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 3600,
                "pause_expires_at_ts": None,
                "scrobble_expires_at_ts": None,
            },
        )

    def test_card_links_to_the_anime_details_page(self):
        self._seed()
        card = live_playback.build_home_playback_card(self.user)
        self.assertIn(f"/{Sources.MAL.value}/{MediaTypes.ANIME.value}/849/", card["details_url"])
        self.assertEqual(card["image"], "https://example.com/haruhi.jpg")
        self.assertEqual(card["episode_code"], "E03")


class LiveDetailsUrlTests(TestCase):
    """The card's hand-built links are exactly what ``reverse()`` produces.

    They are built without ``reverse()`` so a Celery worker can render the
    card; this holds each branch to the real route in ``app/urls.py``.
    """

    CASES = (
        ({"media_id": None}, None, "home", {}),
        (
            {
                "media_id": "603",
                "media_type": MediaTypes.MOVIE.value,
                "title": "The Matrix",
            },
            None,
            "media_details",
            {
                "media_type": MediaTypes.MOVIE.value,
                "media_id": "603",
                "title": "the-matrix",
            },
        ),
        (
            {"media_id": "603", "media_type": None, "title": "The Matrix"},
            None,
            "media_details",
            {
                "media_type": MediaTypes.MOVIE.value,
                "media_id": "603",
                "title": "the-matrix",
            },
        ),
        (
            {
                "media_id": "849",
                "media_type": MediaTypes.EPISODE.value,
                "series_title": "Haruhi",
            },
            MediaTypes.ANIME.value,
            "media_details",
            {
                "media_type": MediaTypes.ANIME.value,
                "media_id": "849",
                "title": "haruhi",
            },
        ),
        (
            {
                "media_id": "1668",
                "media_type": MediaTypes.EPISODE.value,
                "series_title": "Friends",
                "season_number": 3,
            },
            None,
            "season_details",
            {"media_id": "1668", "title": "friends", "season_number": 3},
        ),
        (
            {
                "media_id": "1668",
                "media_type": MediaTypes.EPISODE.value,
                "series_title": "Friends",
            },
            None,
            "media_details",
            {"media_type": MediaTypes.TV.value, "media_id": "1668", "title": "friends"},
        ),
        # `<path:media_id>` keeps slashes and quotes the rest; so must we.
        (
            {
                "media_id": "a b/ç",
                "media_type": MediaTypes.MOVIE.value,
                "title": "Odd Id",
            },
            None,
            "media_details",
            {
                "media_type": MediaTypes.MOVIE.value,
                "media_id": "a b/ç",
                "title": "odd-id",
            },
        ),
    )

    def _assert_matches_reverse(self):
        for overrides, library_media_type, name, route_kwargs in self.CASES:
            state = {"source": Sources.TMDB.value, **overrides}
            kwargs = (
                {"source": Sources.TMDB.value, **route_kwargs} if route_kwargs else None
            )
            with self.subTest(name=name, state=state):
                self.assertEqual(
                    live_playback._build_details_url(state, library_media_type),
                    reverse(name, kwargs=kwargs),
                )

    def test_links_match_reverse(self):
        self._assert_matches_reverse()

    @override_settings(FORCE_SCRIPT_NAME="/floppy")
    def test_request_script_prefix_is_not_applied_twice(self):
        """In a request under BASE_URL the prefix is already set; keep it once."""
        set_script_prefix("/floppy/")
        self.addCleanup(set_script_prefix, "/")
        self._assert_matches_reverse()
        self.assertTrue(
            live_playback._build_details_url({"media_id": None}).startswith("/floppy/"),
        )


class ResolveStateImageTaskTests(TestCase):
    """The background fill-in task resolves and persists the image."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="filltask",
            password="pw",
        )

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    @patch("app.live_playback._resolve_landscape_image")
    def test_resolve_state_image_fills_missing_image(self, mock_resolve):
        mock_resolve.return_value = ("http://img.example/still.jpg", "primary")
        now_ts = live_playback._now_ts()
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1396",
                "source": Sources.TMDB.value,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 3600,
            },
        )

        live_playback.resolve_state_image(self.user.id)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], "http://img.example/still.jpg")

    def test_resolve_state_image_with_mapped_item_can_fetch_poster(self):
        poster = "https://image.tmdb.org/t/p/w500/the-100-poster.jpg"
        item = Item.objects.create(
            media_id="48866",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="The 100",
            image=settings.IMG_NONE,
        )
        now_ts = live_playback._now_ts()
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "48866",
                "source": Sources.TMDB.value,
                "season_number": 4,
                "episode_number": 4,
                "mapped_item_id": item.pk,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 3600,
            },
        )

        def fake_tv(_media_id):
            from app.providers import services

            services.require_live_provider(Sources.TMDB.value)
            return {"image": poster}

        with (
            patch(
                "app.live_playback._fetch_episode_still", return_value=(None, "none")
            ),
            patch("app.helpers.get_tmdb_backdrop_image", return_value=None),
            patch("app.providers.tmdb.tv", side_effect=fake_tv),
        ):
            live_playback.resolve_state_image(self.user.id)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], poster)
        self.assertEqual(state["image_source"], "fallback")

    @patch("app.live_playback._resolve_landscape_image")
    def test_resolve_state_image_noops_when_image_present(self, mock_resolve):
        now_ts = live_playback._now_ts()
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1396",
                "source": Sources.TMDB.value,
                "image": "http://img.example/still.jpg",
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 3600,
            },
        )

        live_playback.resolve_state_image(self.user.id)

        mock_resolve.assert_not_called()

    @patch("app.live_playback._resolve_landscape_image")
    def test_resolve_state_image_retries_placeholder(self, mock_resolve):
        mock_resolve.return_value = ("http://img.example/still.jpg", "fallback")
        now_ts = live_playback._now_ts()
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1396",
                "source": Sources.TMDB.value,
                "image": settings.IMG_NONE,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 3600,
            },
        )

        live_playback.resolve_state_image(self.user.id)

        mock_resolve.assert_called_once()
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertEqual(state["image"], "http://img.example/still.jpg")


class PlaybackProgressAtomicTests(TestCase):
    """Webhook progress writes preserve fields that an event omits."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="progress-atomic")
        self.item = Item.objects.create(
            media_id="701",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="https://example.com/matrix.jpg",
        )

    def test_completion_only_preserves_position_and_known_duration(self):
        PlaybackProgress.objects.create(
            user=self.user,
            item=self.item,
            position_seconds=1200,
            duration_seconds=3600,
        )

        live_playback.store_playback_progress(
            self.user.id,
            item=self.item,
            event_type="media.scrobble",
            playback_media_type=MediaTypes.MOVIE.value,
            view_offset_seconds=None,
            duration_seconds=8160,
        )

        progress = PlaybackProgress.objects.get(user=self.user, item=self.item)
        self.assertEqual(progress.position_seconds, 1200)
        self.assertEqual(progress.duration_seconds, 3600)
        self.assertTrue(progress.completed)

    def test_completion_only_fills_missing_duration(self):
        PlaybackProgress.objects.create(
            user=self.user,
            item=self.item,
            position_seconds=1200,
        )

        live_playback.store_playback_progress(
            self.user.id,
            item=self.item,
            event_type="media.scrobble",
            playback_media_type=MediaTypes.MOVIE.value,
            view_offset_seconds=None,
            duration_seconds=8160,
        )

        progress = PlaybackProgress.objects.get(user=self.user, item=self.item)
        self.assertEqual(progress.position_seconds, 1200)
        self.assertEqual(progress.duration_seconds, 8160)
        self.assertTrue(progress.completed)

    def test_provider_incomplete_stop_overrides_completion_tail(self):
        PlaybackProgress.objects.create(
            user=self.user,
            item=self.item,
            position_seconds=8000,
            duration_seconds=8160,
            completed=True,
        )

        live_playback.store_playback_progress(
            self.user.id,
            item=self.item,
            event_type="media.stop",
            playback_media_type=MediaTypes.MOVIE.value,
            view_offset_seconds=8160,
            duration_seconds=8160,
            provider_completed=False,
        )

        self.assertFalse(
            PlaybackProgress.objects.get(user=self.user, item=self.item).completed,
        )


@skipUnless(connection.vendor == "postgresql", "requires PostgreSQL row-lock semantics")
class PlaybackProgressConcurrencyTests(TransactionTestCase):
    """Concurrent webhook writes resolve to a serialized final state."""

    reset_sequences = True

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="progress-race")
        self.item = Item.objects.create(
            media_id="701",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="https://example.com/matrix.jpg",
        )

    def _run_concurrently(self, *events):
        barrier = Barrier(len(events))

        def run(event):
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                live_playback.store_playback_progress(
                    self.user.id,
                    item=self.item,
                    event_type=event[0],
                    playback_media_type=MediaTypes.MOVIE.value,
                    view_offset_seconds=event[1],
                    duration_seconds=8160,
                    provider_completed=event[2],
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(events)) as executor:
            return list(executor.map(run, events))

    def test_scrobble_and_pause_do_not_restore_a_stale_position(self):
        PlaybackProgress.objects.create(
            user=self.user,
            item=self.item,
            position_seconds=6000,
            duration_seconds=8160,
        )

        self._run_concurrently(
            ("media.scrobble", None, None),
            ("media.pause", 120, None),
        )

        progress = PlaybackProgress.objects.get(user=self.user, item=self.item)
        self.assertEqual(progress.position_seconds, 120)

    def test_scrobble_and_trailing_stop_keep_completion(self):
        PlaybackProgress.objects.create(
            user=self.user,
            item=self.item,
            position_seconds=6000,
            duration_seconds=8160,
        )

        self._run_concurrently(
            ("media.scrobble", None, None),
            ("media.stop", 8160, None),
        )

        progress = PlaybackProgress.objects.get(user=self.user, item=self.item)
        self.assertEqual(progress.position_seconds, 8160)
        self.assertTrue(progress.completed)


class SessionCardTests(TestCase):
    """A manual Check-in of a game, book or video shows an elapsed-time card."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="sessioncard")

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    def _start(self, media_type):
        item = Item.objects.create(
            media_id="9",
            source=Sources.MANUAL.value,
            media_type=media_type,
            title="Checked In",
            image="https://example.com/cover.jpg",
            runtime_minutes=120,
        )
        with patch("app.live_playback._attach_resolved_image"):
            live_playback.apply_playback_event(
                user_id=self.user.id,
                event_type="media.play",
                playback_media_type=media_type,
                media_id="9",
                source=Sources.MANUAL.value,
                title=item.title,
                image=item.image,
                view_offset_seconds=0,
                checkin_token="token",
                ends_at_ts=live_playback._now_ts() + 4 * 3600,
            )

    def test_every_session_type_gets_a_card_without_a_made_up_duration(self):
        for media_type in live_playback.SESSION_MEDIA_TYPES:
            with self.subTest(media_type=media_type):
                self._start(media_type)

                card = live_playback.build_home_playback_card(self.user)

                self.assertEqual(card["title"], "Checked In")
                self.assertIn(f"/{media_type}/9/", card["details_url"])
                # A runtime on the item must not turn a read into a 2-hour film.
                self.assertEqual(card["duration_seconds"], 0)
                self.assertEqual(card["progress_percent"], 0)
                live_playback.clear_user_playback_state(self.user.id)

    def test_the_now_playing_api_reports_the_type(self):
        from api.fork_views_playback import build_now_playing_payload

        self._start(MediaTypes.BOOK.value)

        payload = build_now_playing_payload(self.user)

        self.assertEqual(payload["media_type"], MediaTypes.BOOK.value)
        self.assertEqual(payload["title"], "Checked In")


class UnknownRuntimeCardTests(TestCase):
    """The unknown-runtime marker on an item must never become a duration."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="unknownruntime")

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        cache.clear()
        super().tearDown()

    def test_mapped_item_supplies_the_card_and_api_without_a_provider_id(self):
        from api.fork_views_playback import build_now_playing_payload

        item = Item.objects.create(
            media_id="5",
            source="tmdb",
            media_type="movie",
            title="Mapped film",
            image="https://example.com/cover.jpg",
            runtime_minutes=45,
        )
        live_playback.set_user_playback_state(self.user.pk, {
            "mapped_item_id": item.pk,
            "media_type": "movie",
            "image": item.image,
        })

        card = live_playback.build_home_playback_card(self.user)
        payload = build_now_playing_payload(self.user)

        self.assertEqual(card["details_url"], f"/floppy/movie/{item.floppy_identity.pk}/")
        self.assertEqual(card["duration_seconds"], 2700)
        self.assertEqual(payload["floppy_id"], str(item.floppy_identity.pk))
        self.assertEqual(payload["url"], card["details_url"])

    def _play(self, *, runtime_minutes, duration_seconds=None, offset=479):
        Item.objects.create(
            media_id="5",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Episode",
            image="https://example.com/still.jpg",
            season_number=1,
            episode_number=5,
            runtime_minutes=runtime_minutes,
        )
        with patch("app.live_playback._attach_resolved_image"):
            live_playback.apply_playback_event(
                user_id=self.user.id,
                event_type="media.play",
                playback_media_type=MediaTypes.EPISODE.value,
                media_id="5",
                source=Sources.TMDB.value,
                season_number=1,
                episode_number=5,
                title="Show",
                view_offset_seconds=offset,
                duration_seconds=duration_seconds,
            )
        return live_playback.build_home_playback_card(self.user)

    def test_aired_but_unknown_runtime_hides_the_total(self):
        card = self._play(runtime_minutes=999998)

        self.assertEqual(card["duration_seconds"], 0)
        self.assertEqual(card["progress_percent"], 0)
        self.assertNotIn("16666", card["progress_display"])
        self.assertNotIn("/", card["progress_display"])

    def test_failed_lookup_runtime_hides_the_total(self):
        card = self._play(runtime_minutes=999999)

        self.assertEqual(card["duration_seconds"], 0)
        self.assertNotIn("/", card["progress_display"])

    def test_a_real_runtime_still_gives_the_total(self):
        card = self._play(runtime_minutes=45)

        self.assertEqual(card["duration_seconds"], 45 * 60)
        self.assertIn("/ 45:00", card["progress_display"])

    def test_the_server_reported_duration_wins_over_the_marker(self):
        card = self._play(runtime_minutes=999998, duration_seconds=2400)

        self.assertEqual(card["duration_seconds"], 2400)
        self.assertIn("/ 40:00", card["progress_display"])

    def test_a_card_cached_with_the_marker_is_repaired_on_read(self):
        """Cards written before the fix still hold 999998 minutes in seconds."""
        card = self._play(runtime_minutes=45, duration_seconds=999998 * 60)

        self.assertEqual(card["duration_seconds"], 45 * 60)
        self.assertNotIn("16666", card["progress_display"])

    def test_the_now_playing_api_reports_no_duration_for_the_marker(self):
        from api.fork_views_playback import build_now_playing_payload

        self._play(runtime_minutes=999998)

        payload = build_now_playing_payload(self.user)

        self.assertFalse(payload["duration_seconds"])

    def _runtime(self):
        return Item.objects.get(media_id="5").runtime_minutes

    def test_the_server_reported_duration_fills_an_unknown_runtime(self):
        for marker in (999998, 999999):
            with self.subTest(marker=marker):
                Item.objects.all().delete()
                self._play(runtime_minutes=marker, duration_seconds=2700)

                self.assertEqual(self._runtime(), 45)

    def test_a_known_runtime_is_not_overwritten_by_the_server(self):
        self._play(runtime_minutes=42, duration_seconds=2700)

        self.assertEqual(self._runtime(), 42)

    def test_no_server_duration_leaves_the_marker_for_a_later_try(self):
        self._play(runtime_minutes=999998)

        self.assertEqual(self._runtime(), 999998)

    def test_a_sub_minute_server_duration_is_not_a_runtime(self):
        self._play(runtime_minutes=999998, duration_seconds=30)

        self.assertEqual(self._runtime(), 999998)

    def test_a_later_play_fills_the_runtime_once_the_server_reports_it(self):
        self._play(runtime_minutes=999998)
        with patch("app.live_playback._attach_resolved_image"):
            live_playback.apply_playback_event(
                user_id=self.user.id,
                event_type="media.pause",
                playback_media_type=MediaTypes.EPISODE.value,
                media_id="5",
                source=Sources.TMDB.value,
                season_number=1,
                episode_number=5,
                title="Show",
                view_offset_seconds=500,
                duration_seconds=3000,
            )

        self.assertEqual(self._runtime(), 50)

    def test_a_movie_runtime_is_filled_the_same_way(self):
        Item.objects.create(
            media_id="88",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Movie",
            image="https://example.com/m.jpg",
            runtime_minutes=999999,
        )
        with patch("app.live_playback._attach_resolved_image"):
            live_playback.apply_playback_event(
                user_id=self.user.id,
                event_type="media.play",
                playback_media_type=MediaTypes.MOVIE.value,
                media_id="88",
                source=Sources.TMDB.value,
                title="Movie",
                view_offset_seconds=0,
                duration_seconds=6000,
            )

        self.assertEqual(Item.objects.get(media_id="88").runtime_minutes, 100)


class WebhookEventTimeScopeTests(TestCase):
    """The receipt-time scope nests and is restored when processing fails."""

    def test_nested_scopes_restore_the_outer_time(self):
        self.assertIsNone(live_playback.current_webhook_event_at())
        with live_playback.webhook_event_time(100.5):
            with live_playback.webhook_event_time(200.25):
                self.assertEqual(live_playback.current_webhook_event_at(), 200.25)
            self.assertEqual(live_playback.current_webhook_event_at(), 100.5)
        self.assertIsNone(live_playback.current_webhook_event_at())

    def test_failure_inside_the_scope_restores_it(self):
        with (
            self.assertRaises(RuntimeError),
            live_playback.webhook_event_time(100.5),
        ):
            raise RuntimeError
        self.assertIsNone(live_playback.current_webhook_event_at())


class ResumePointClosedOnWatchedTests(TestCase):
    """Marking a title watched closes its open resume point (#1809)."""

    def test_completed_movie_closes_open_resume_point(self):
        from app.models import Movie, Status

        user = get_user_model().objects.create_user(username="resume", password="pw")
        item = Item.objects.create(
            media_id="1809",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Resume",
            image="none",
        )
        PlaybackProgress.objects.create(
            user=user,
            item=item,
            position_seconds=1200,
            duration_seconds=1320,
        )

        Movie.objects.create(user=user, item=item, status=Status.COMPLETED.value)

        self.assertTrue(PlaybackProgress.objects.get(user=user, item=item).completed)

    def test_deduplicated_episode_order_play_still_dates_the_closure(self):
        """A repeat play mapped through an episode order saves nothing either."""
        from datetime import UTC, datetime, timedelta

        from api.fork_views_playback import upsert_playback_progress
        from app.models import TV, Episode, Season, Status
        from integrations.episode_orders import apply_targets

        user = get_user_model().objects.create_user(username="order", password="pw")
        show = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Show",
        )
        season_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Show",
        )
        episode_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            title="Pilot",
        )
        tv = TV.objects.create(item=show, user=user, status=Status.IN_PROGRESS.value)
        season = Season.objects.create(
            item=season_item,
            related_tv=tv,
            user=user,
            status=Status.IN_PROGRESS.value,
        )
        watched_at = datetime(2026, 1, 1, 20, tzinfo=UTC)
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=watched_at,
        )
        first = datetime(2026, 1, 2, tzinfo=UTC)
        progress = PlaybackProgress.objects.create(
            user=user,
            item=episode_item,
            position_seconds=1300,
            duration_seconds=1320,
            completed=True,
            last_event_at=first,
        )
        updated_at = progress.updated_at
        repeated = first + timedelta(seconds=2)

        # Outside a webhook there is no receipt time to record.
        apply_targets(user, [episode_item], watched_at=watched_at)
        progress.refresh_from_db()
        self.assertEqual(progress.last_event_at, first)

        with live_playback.webhook_event_time(repeated.timestamp()):
            apply_targets(user, [episode_item], watched_at=watched_at)
        upsert_playback_progress(
            user,
            episode_item,
            600,
            1320,
            event_at=(first + timedelta(seconds=1)).timestamp(),
        )

        progress.refresh_from_db()
        self.assertEqual(Episode.objects.filter(item=episode_item).count(), 1)
        self.assertTrue(progress.completed)
        self.assertEqual(progress.position_seconds, 1300)
        self.assertEqual(progress.last_event_at, repeated)
        self.assertEqual(progress.updated_at, updated_at)
