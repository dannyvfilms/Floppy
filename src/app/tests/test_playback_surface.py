"""Now Playing selection, delivery, registration and action authorization."""

import io
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from app import backdrops, checkin, checkin_session, live_playback
from app.models import (
    FloppyIdentity,
    Game,
    GameArtwork,
    Item,
    MetadataFieldOverride,
    Movie,
    PlaybackSurfaceDevice,
    Status,
)
from app.services import playback_push, playback_surface
from app.tests.test_checkin import no_provider_calls

LOCAL_CACHE = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
BASE = "/api/v1/playback/surfaces/devices/"


def sample_state(session="a" * 64, **overrides):
    return {
        "sessionId": session, "title": "A movie", "episode": "",
        "offsetSeconds": 30, "durationSeconds": 600, "updatedAt": 100,
        "staleAt": 1000, "actions": ["pause", "finish"], "actionRef": "b" * 64,
        "actionTarget": {"source": "tmdb", "media_type": "movie", "media_id": "42"},
        "source": "tmdb", "mediaType": "movie", "mediaId": "42", "href": "/details/movie/42/",
        **overrides,
    }


@override_settings(CACHES=LOCAL_CACHE)
class PlaybackSurfaceTests(TestCase):
    """Exercise the same device and action boundaries used by native clients."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="surface", password="pw")
        self.other = get_user_model().objects.create_user(username="other", password="pw")
        self.device = PlaybackSurfaceDevice.objects.create(
            user=self.user, platform="android", os_major=35,
            credential_hash=playback_surface.digest("credential"),
            expires_at=timezone.now() + timedelta(days=1),
        )
        playback_surface.set_push_token(self.device, "fcm_token", "secret-token")
        self.device.save()

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_selects_newest_playing_and_skips_paused(self):
        states = {
            None: {"status": "playing", "started_at_ts": 10, "media_id": "1"},
            "movie": {"status": "paused", "started_at_ts": 50, "media_id": "2"},
            "tv": {"status": "playing", "started_at_ts": 30, "media_id": "3"},
        }
        card = {"title": "Show", "episode_title": "Episode", "episode_code": "S01E01",
                "duration_seconds": 600, "offset_seconds": 30, "details_url": "/details/",
                "checkin_control": {"action": "stop", "source": "tmdb", "media_type": "tv", "media_id": "3"}}
        states["tv"].update(source="tmdb", media_type="tv", updated_at_ts=35, checkin_token="token")
        with (
            patch("app.services.playback_surface.live_playback.active_slots", return_value=list(states)),
            patch("app.services.playback_surface.live_playback.get_user_playback_state",
                  side_effect=lambda _user, slot: states[slot]),
            patch("app.services.playback_surface.live_playback.build_home_playback_card", return_value=card) as build,
        ):
            surface = playback_surface.selected_surface(self.user)
            self.assertEqual(surface["mediaId"], "3")
            self.assertTrue(surface["isManualCheckIn"])
            self.assertNotIn("checkin_token", surface)
            self.assertEqual(surface["actions"], ["cancel", "stop"])
            build.assert_called_once_with(self.user, slot="tv")
            states["tv"]["status"] = "paused"
            next_surface = playback_surface.selected_surface(self.user)
            self.assertEqual(next_surface["mediaId"], "1")
            self.assertFalse(next_surface["isManualCheckIn"])
            states[None]["status"] = "stopped"
            self.assertIsNone(playback_surface.selected_surface(self.user))

    def seed_playback(self, item, **extra):
        now = int(timezone.now().timestamp())
        state = {
            "status": "playing", "started_at_ts": now, "updated_at_ts": now,
            "media_id": item.media_id, "source": item.source, "media_type": item.media_type,
            "title": item.title, **extra,
        }
        cache.set(live_playback._cache_key(self.user.pk), state, 3600)
        return state

    def assert_shared_backdrop(self, expected):
        card = live_playback.build_home_playback_card(self.user)
        surface = playback_surface.selected_surface(self.user, with_artwork_source=True)
        self.assertEqual(playback_surface._surface_image_source(card["backdrop"] or ""), expected)
        self.assertEqual(surface["_artworkSource"], expected)
        self.assertEqual(surface["artworkKey"], playback_surface._reference("artwork", expected) if expected else "")
        return card, surface

    @patch("app.tasks_interactive.resolve_playback_image.delay")
    @patch("app.providers.services.api_request", side_effect=AssertionError("provider on snapshot path"))
    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_cold_gallery_uses_cached_movie_and_tv_backdrops(self, gallery, provider, task):
        for kind in ("movie", "tv"):
            with self.subTest(kind=kind):
                item = Item.objects.create(media_id="42", source="tmdb", media_type=kind,
                                           title=kind, image="https://image.tmdb.org/poster.jpg")
                self.seed_playback(item)
                backdrops.remember_tmdb_backdrop(kind, "42", f"/{kind}.jpg")
                expected = f"{backdrops.TMDB_BACKDROP_BASE_URL}/{kind}.jpg"
                card, _ = self.assert_shared_backdrop(expected)
                self.assertEqual(playback_surface._surface_image_source(card["image"]), expected)
        provider.assert_not_called()
        task.assert_not_called()
        self.assertTrue(all(call.kwargs["cached_only"] for call in gallery.call_args_list))

    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_personal_backdrop_and_explicit_artwork(self, _gallery):
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie",
                                   image="https://image.tmdb.org/poster.jpg")
        identity, _ = FloppyIdentity.objects.get_or_create(item=item, defaults={
            "kind": "movie", "original_item_id": item.pk, "original_title": item.title,
            "source": "tmdb", "media_id": "42", "media_type": "movie", "library_media_type": "movie",
        })
        personal = "https://image.tmdb.org/personal-backdrop.jpg"
        explicit = "https://image.tmdb.org/explicit.jpg"
        MetadataFieldOverride.objects.create(user=self.user, identity=identity, field="backdrop", value=personal)
        backdrops.remember_tmdb_backdrop("movie", "42", "/cached.jpg")
        self.seed_playback(item, image=explicit, image_explicit=True)
        self.assert_shared_backdrop(personal)
        MetadataFieldOverride.objects.filter(user=self.user, identity=identity).delete()
        self.assert_shared_backdrop(explicit)

    @patch("app.tasks_interactive.resolve_playback_image.delay")
    def test_hidden_backdrop_uses_home_poster_without_warming(self, task):
        poster = "https://image.tmdb.org/poster.jpg"
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie", image=poster)
        identity, _ = FloppyIdentity.objects.get_or_create(item=item, defaults={
            "kind": "movie", "original_item_id": item.pk, "original_title": item.title,
            "source": "tmdb", "media_id": "42", "media_type": "movie", "library_media_type": "movie",
        })
        MetadataFieldOverride.objects.create(user=self.user, identity=identity, field="backdrop", value="")
        self.seed_playback(item, image="https://image.tmdb.org/old.jpg", image_explicit=True)
        card, _ = self.assert_shared_backdrop("")
        self.assertEqual(card["image"], poster)
        task.assert_not_called()

    @patch("app.tasks_interactive.resolve_playback_image.delay")
    @patch("app.providers.services.api_request", side_effect=AssertionError("provider on snapshot path"))
    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_no_backdrop_keeps_system_placeholder_and_home_poster(self, _gallery, provider, task):
        poster = "https://image.tmdb.org/poster.jpg"
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie", image=poster)
        self.seed_playback(item, image=poster, image_explicit=True)
        card, _ = self.assert_shared_backdrop("")
        self.assertEqual(card["image"], poster)
        task.assert_called_once_with(self.user.pk, None)
        provider.assert_not_called()

    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_game_uses_resolved_backdrop_when_gallery_is_cold(self, _gallery):
        backdrop = "https://cdn2.steamgriddb.com/hero.jpg"
        item = Item.objects.create(media_id="123", source="igdb", media_type="game", title="Game")
        GameArtwork.objects.create(source="igdb", media_id="123", backdrop_url=backdrop,
                                   backdrop_provider="steamgriddb")
        self.seed_playback(item)
        self.assert_shared_backdrop(backdrop)

    def test_episode_still_precedes_show_backdrop(self):
        still = "https://image.tmdb.org/still.jpg"
        item = Item.objects.create(media_id="42", source="tmdb", media_type="episode", title="Episode",
                                   season_number=1, episode_number=2, image=still)
        backdrops.remember_tmdb_backdrop("tv", "42", "/show.jpg")
        self.seed_playback(item, season_number=1, episode_number=2)
        self.assert_shared_backdrop(still)

    def test_inherited_episode_poster_uses_show_backdrop(self):
        poster = "https://image.tmdb.org/show-poster.jpg"
        Item.objects.create(media_id="42", source="tmdb", media_type="tv", title="Show", image=poster)
        episode = Item.objects.create(media_id="42", source="tmdb", media_type="episode", title="Episode",
                                      season_number=1, episode_number=2, image=poster)
        self.seed_playback(episode, season_number=1, episode_number=2, image=poster)
        backdrops.remember_tmdb_backdrop("tv", "42", "/show.jpg")
        self.assert_shared_backdrop(f"{backdrops.TMDB_BACKDROP_BASE_URL}/show.jpg")

    def test_cached_gallery_precedes_backdrop_and_ignores_logo(self):
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie")
        self.seed_playback(item)
        backdrops.remember_tmdb_backdrop("movie", "42", "/cached.jpg")
        hero = "https://image.tmdb.org/hero.jpg"
        with patch("app.carousel.resolve_carousel_media", return_value={
            "hero": {"url": hero, "logo_url": "https://image.tmdb.org/logo.png"},
        }):
            self.assert_shared_backdrop(hero)

    @patch("app.carousel.resolve_carousel_media", return_value=None)
    @patch("app.local_archive.archived_backdrop_for", return_value="/covers/" + "a" * 64 + ".jpg")
    def test_cold_gallery_uses_archived_backdrop(self, archive, _gallery):
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie")
        self.seed_playback(item)
        self.assert_shared_backdrop("/covers/" + "a" * 64 + ".jpg")
        archive.assert_called_with("tmdb", "movie", "42")

    @patch("app.tasks_interactive.resolve_playback_image.delay")
    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_poster_fallback_stays_on_home(self, _gallery, _task):
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie")
        poster = "https://image.tmdb.org/season-poster.jpg"
        self.seed_playback(item, image=poster, image_poster_url=poster, image_source="fallback")
        card, _ = self.assert_shared_backdrop("")
        self.assertEqual((card["image"], card["image_source"]), (poster, "fallback"))

    @patch("app.tasks_interactive.resolve_playback_image.delay")
    def test_scrobbled_anime_poster_stays_on_home(self, _task):
        poster = "https://image.tmdb.org/anime-poster.jpg"
        with patch("app.live_playback._queue_system_surfaces"):
            live_playback.apply_playback_event(
                user_id=self.user.pk, event_type="media.play", playback_media_type="episode",
                media_id="52991", source="mal", episode_number=3,
                image=poster, image_is_poster=True,
            )
        card, _ = self.assert_shared_backdrop("")
        self.assertEqual(card["image"], poster)

    @patch("app.carousel.resolve_carousel_media", return_value=None)
    @patch("app.tasks_interactive.resolve_playback_image.delay")
    def test_cached_show_backdrop_does_not_replace_the_episode_still(self, _task, _gallery):
        Item.objects.create(media_id="7", source="tmdb", media_type="tv", title="Show")
        backdrops.remember_tmdb_backdrop("tv", "7", "/show.jpg")
        still = "https://image.tmdb.org/still.jpg"
        with (
            patch("app.live_playback._queue_system_surfaces"),
            patch("app.live_playback._fetch_episode_still", return_value=(still, "primary")),
        ):
            live_playback.apply_playback_event(
                user_id=self.user.pk, event_type="media.play", playback_media_type="episode",
                media_id="7", source="tmdb", season_number=1, episode_number=2,
            )
        self.assert_shared_backdrop(still)

    def test_other_media_keeps_explicit_artwork(self):
        item = Item.objects.create(media_id="99", source="manual", media_type="book", title="Book")
        artwork = "https://image.tmdb.org/explicit.jpg"
        self.seed_playback(item, image=artwork, image_explicit=True)
        self.assert_shared_backdrop(artwork)

    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_background_warm_refreshes_the_active_surface(self, _gallery):
        self.assertEqual(settings.CELERY_TASK_ROUTES["Resolve live playback image"]["queue"], "celery")
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie",
                                   image="https://image.tmdb.org/poster.jpg")
        self.seed_playback(item, image=item.image)
        backdrop = "https://image.tmdb.org/warmed.jpg"
        with (
            patch("app.live_playback._attach_resolved_image"),
            patch("app.backdrops.resolve_backdrop", return_value=backdrop) as warm,
            patch("app.live_playback._queue_system_surfaces") as refresh,
        ):
            live_playback.resolve_state_image(self.user.pk)
        warm.assert_called_once()
        refresh.assert_called_once_with(self.user.pk)
        self.assert_shared_backdrop(backdrop)

    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_background_warm_does_not_replace_a_new_session(self, _gallery):
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie")
        state = self.seed_playback(item)
        newer = {**state, "media_id": "43"}

        def warm(_item):
            cache.set(live_playback._cache_key(self.user.pk), newer, 3600)
            return "https://image.tmdb.org/warmed.jpg"

        with (
            patch("app.live_playback._attach_resolved_image"),
            patch("app.backdrops.resolve_backdrop", side_effect=warm),
            patch("app.live_playback._queue_system_surfaces") as refresh,
        ):
            live_playback.resolve_state_image(self.user.pk)
        self.assertEqual(cache.get(live_playback._cache_key(self.user.pk)), newer)
        refresh.assert_not_called()

    @patch("app.carousel.resolve_carousel_media", return_value=None)
    def test_cached_artwork_is_delivered_to_both_platforms_and_local_ios(self, _gallery):
        item = Item.objects.create(media_id="42", source="tmdb", media_type="movie", title="Movie")
        self.seed_playback(item)
        backdrops.remember_tmdb_backdrop("movie", "42", "/movie.jpg")
        ios = PlaybackSurfaceDevice.objects.create(
            user=self.user, platform="ios", os_major=18, credential_hash=playback_surface.digest("ios-credential"),
            expires_at=timezone.now() + timedelta(days=1),
        )
        playback_surface.set_push_token(ios, "start_token", "ios-token")
        ios.save()
        image = io.BytesIO()
        Image.new("RGB", (800, 450), "navy").save(image, format="JPEG")
        with (
            patch("app.services.playback_surface.push_configured", return_value=True),
            patch("app.services.playback_push.send_surface") as send,
            patch("app.image_cache.cover_bytes", return_value=image.getvalue()),
        ):
            for device in (self.device, ios):
                playback_surface.deliver_device(device.pk)
            self.assertEqual(send.call_count, 2)
            for call in send.call_args_list:
                state = call.args[3]
                self.assertTrue(state["artworkKey"])
                self.assertTrue(state["artwork"])
            surface = playback_surface.selected_surface(self.user)
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION="PlaybackSurface ios-credential")
            response = client.get(f"{BASE}{ios.pk}/artwork/", {
                "session": surface["sessionId"], "key": surface["artworkKey"], "variant": "display",
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "image/jpeg")
            self.assertEqual(Image.open(io.BytesIO(response.content)).size, (800, 450))

    def test_device_registration_rotation_and_revocation(self):
        client = APIClient()
        client.force_login(self.user)
        response = client.post(BASE, {"deviceId": str(self.device.pk), "platform": "android",
                                      "osMajor": 35, "fcmToken": "rotated"}, format="json")
        self.assertEqual(response.status_code, 200)
        credential = response.data["credential"]
        self.device.refresh_from_db()
        self.assertNotEqual(self.device.fcm_token, "rotated")
        self.assertEqual(playback_surface.get_push_token(self.device, "fcm_token"), "rotated")
        url = f"{BASE}{self.device.pk}/"
        device_client = APIClient()
        device_client.credentials(HTTP_AUTHORIZATION="PlaybackSurface credential")
        self.assertIn(device_client.get(url).status_code, (401, 403))
        device_client.credentials(HTTP_AUTHORIZATION=f"PlaybackSurface {credential}")
        self.assertEqual(device_client.post(url, {"fcmToken": "again"}, format="json").status_code, 200)
        self.assertEqual(device_client.delete(url).status_code, 204)
        self.assertIn(device_client.get(url).status_code, (401, 403))

    def test_account_cannot_claim_another_device(self):
        client = APIClient()
        client.force_login(self.other)
        response = client.post(BASE, {"deviceId": str(self.device.pk), "platform": "android", "osMajor": 35},
                               format="json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.device.user_id, self.user.pk)

    def test_action_requires_current_reference_and_allowed_action(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="PlaybackSurface credential")
        url = f"{BASE}{self.device.pk}/actions/"
        with (
            patch("app.services.playback_surface.selected_surface", return_value=sample_state()) as selected,
            patch("app.services.playback_surface.checkin.pause") as pause,
        ):
            for action, ref in (("stop", "b" * 64), ("pause", "c" * 64)):
                response = client.post(url, {"action": action, "actionRef": ref}, format="json")
                self.assertEqual(response.status_code, 409)
            pause.assert_not_called()
            response = client.post(url, {"action": "pause", "actionRef": "b" * 64}, format="json")
            self.assertEqual(response.status_code, 200)
            pause.assert_called_once_with(self.user, "movie", "42", source="tmdb")
            selected.return_value = None
            response = client.post(url, {"action": "pause", "actionRef": "b" * 64}, format="json")
            self.assertEqual(response.status_code, 409)
            self.assertEqual(pause.call_count, 1)
        client.credentials(HTTP_AUTHORIZATION="PlaybackSurface invalid")
        self.assertIn(client.post(url, {"action": "pause", "actionRef": "b" * 64},
                                  format="json").status_code, (401, 403))

    def test_real_checkin_action_is_applied_once(self):
        Item.objects.create(media_id="603", source="tmdb", media_type="movie",
                            title="Heat", image="https://example.com/heat.jpg", runtime_minutes=100)
        with (
            no_provider_calls(),
            patch("app.tasks.settle_checkin.apply_async"),
            patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={}),
        ):
            checkin.start(self.user, "movie", "603")
        state = playback_surface.selected_surface(self.user)
        self.assertEqual(state["actions"], ["cancel", "pause", "finish"])
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="PlaybackSurface credential")
        url = f"{BASE}{self.device.pk}/actions/"
        payload = {"action": "pause", "actionRef": state["actionRef"]}
        self.assertEqual(client.post(url, payload, format="json").status_code, 200)
        self.assertEqual(client.post(url, payload, format="json").status_code, 409)
        self.assertIsNone(playback_surface.selected_surface(self.user))

    def test_game_session_actions_from_surface(self):
        item = Item.objects.create(media_id="1942", source="igdb", media_type="game", title="A game")
        with (
            patch("app.providers.services.get_media_metadata", return_value={"max_progress": None}),
            patch("app.tasks.settle_checkin_session.apply_async"),
        ):
            Game.objects.create(item=item, user=self.user, status=Status.PLANNING.value)
            checkin_session.start(self.user, "igdb", "game", "1942")
            state = playback_surface.selected_surface(self.user)
            self.assertEqual(state["actions"], ["cancel", "pause", "stop"])
            self.assertEqual(state["mediaId"], "1942")
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION="PlaybackSurface credential")
            url = f"{BASE}{self.device.pk}/actions/"
            payload = {"action": "pause", "actionRef": state["actionRef"]}
            self.assertEqual(client.post(url, payload, format="json").status_code, 200)
            self.assertEqual(client.post(url, payload, format="json").status_code, 409)
            self.assertIsNone(playback_surface.selected_surface(self.user))
            checkin_session.resume(self.user, "igdb", "game", "1942")
            resumed = playback_surface.selected_surface(self.user)
            self.assertNotEqual(resumed["actionRef"], state["actionRef"])
            self.assertEqual(client.post(url, payload, format="json").status_code, 409)
            payload = {"action": "stop", "actionRef": resumed["actionRef"]}
            self.assertEqual(client.post(url, payload, format="json").status_code, 200)
            self.assertIsNone(playback_surface.selected_surface(self.user))

            checkin_session.start(self.user, "igdb", "game", "1942")
            state = playback_surface.selected_surface(self.user)
            payload = {"action": "cancel", "actionRef": state["actionRef"]}
            self.assertEqual(client.post(url, payload, format="json").status_code, 200)
            self.assertEqual(client.post(url, payload, format="json").status_code, 409)
            self.assertIsNone(playback_surface.selected_surface(self.user))

    def test_movie_finish_and_cancel_update_the_tracker(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="PlaybackSurface credential")
        url = f"{BASE}{self.device.pk}/actions/"
        with (
            no_provider_calls(),
            patch("app.tasks.settle_checkin.apply_async"),
            patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={}),
        ):
            for media_id, action, expected in (
                ("603", "finish", Status.COMPLETED.value),
                ("604", "cancel", Status.PLANNING.value),
            ):
                with self.subTest(action=action):
                    item = Item.objects.create(media_id=media_id, source="tmdb", media_type="movie",
                                               title=f"Movie {media_id}", runtime_minutes=100)
                    movie = Movie.objects.create(item=item, user=self.user, status=Status.PLANNING.value)
                    checkin.start(self.user, "movie", media_id)
                    surface = playback_surface.selected_surface(self.user)
                    payload = {"action": action, "actionRef": surface["actionRef"]}
                    self.assertEqual(client.post(url, payload, format="json").status_code, 200)
                    self.assertEqual(client.post(url, payload, format="json").status_code, 409)
                    movie.refresh_from_db()
                    self.assertEqual(movie.status, expected)
                    self.assertIsNone(playback_surface.selected_surface(self.user))

    def test_cancel_undoes_only_the_current_manual_checkin(self):
        state = sample_state()
        state["actions"] = ["cancel", "pause", "finish"]
        with (
            patch("app.services.playback_surface.selected_surface", return_value=state),
            patch("app.services.playback_surface.checkin.cancel") as cancel,
        ):
            self.assertFalse(playback_surface.perform_action(self.device, "stale", "cancel"))
            self.assertTrue(playback_surface.perform_action(self.device, state["actionRef"], "cancel"))
            cancel.assert_called_once_with(self.user, "movie", "42", source="tmdb")

    def test_delivery_deduplicates_retries_and_sends_end(self):
        with (
            patch("app.services.playback_surface.push_configured", return_value=True),
            patch("app.services.playback_surface.selected_surface", return_value=sample_state()) as selected,
            patch("app.services.playback_push.send_surface") as send,
        ):
            playback_surface.deliver_device(self.device.pk)
            playback_surface.deliver_device(self.device.pk)
            self.assertEqual(send.call_count, 1)
            self.device.refresh_from_db()
            self.assertEqual(self.device.revision, 1)
            # A seek is meaningful even within the routine progress interval.
            selected.return_value = sample_state(offsetSeconds=300)
            send.side_effect = OSError("offline")
            playback_surface.deliver_device(self.device.pk)
            self.device.refresh_from_db()
            self.assertEqual(self.device.revision, 1)
            send.side_effect = None
            playback_surface.deliver_device(self.device.pk)
            self.assertTrue(send.call_args.kwargs["urgent"])
            selected.return_value = None
            playback_surface.deliver_device(self.device.pk)
            self.assertEqual(send.call_args.args[2:4], ("end", None))
            self.device.refresh_from_db()
            self.assertEqual(self.device.revision, 3)

    def test_dismissal_and_expiration_prevent_delivery(self):
        self.device.dismissed_session = "a" * 64
        self.device.save()
        with (
            patch("app.services.playback_surface.push_configured", return_value=True),
            patch("app.services.playback_surface.selected_surface", return_value=sample_state()),
            patch("app.services.playback_push.send_surface") as send,
        ):
            playback_surface.deliver_device(self.device.pk)
            send.assert_not_called()
            self.device.dismissed_session = ""
            self.device.expires_at = timezone.now() - timedelta(seconds=1)
            self.device.save()
            playback_surface.deliver_device(self.device.pk)
            send.assert_not_called()

    def test_activitykit_payload_and_token_rejection(self):
        payload = playback_push.activity_payload(self.device.pk, "start", sample_state(), 1, now=123)
        self.assertEqual(payload["aps"]["attributes-type"], "PlaybackSurfaceAttributes")
        self.assertEqual(payload["aps"]["stale-date"], 1000)
        self.assertNotIn("credential", str(payload))
        self.assertEqual(playback_push.activity_payload(self.device.pk, "end", None, 2, now=124)
                         ["aps"]["dismissal-date"], 124)
        with (
            patch("app.services.playback_surface.push_configured", return_value=True),
            patch("app.services.playback_surface.selected_surface", return_value=sample_state()),
            patch("app.services.playback_push.send_surface",
                  side_effect=playback_push.PushRejectedError(404, invalid_token=True)),
        ):
            playback_surface.deliver_device(self.device.pk)
        self.device.refresh_from_db()
        self.assertEqual(self.device.fcm_token, "")
        self.assertEqual(self.device.revision, 0)

    def test_artwork_is_bounded_and_cached(self):
        image = Image.new("RGB", (1200, 800), "#7154a3")
        output = io.BytesIO()
        image.save(output, format="PNG")
        with patch("app.services.playback_surface.image_cache.cover_bytes", return_value=output.getvalue()) as fetch:
            thumbnail = playback_surface.artwork_thumbnail("https://image.tmdb.org/example.jpg", "key")
            self.assertLessEqual(len(thumbnail), playback_surface.ARTWORK_BYTES)
            self.assertTrue(thumbnail.startswith(b"\xff\xd8"))
            self.assertEqual(playback_surface.artwork_thumbnail("https://image.tmdb.org/example.jpg", "key"), thumbnail)
            fetch.assert_called_once()

    def test_display_artwork_preserves_detail_without_upscaling(self):
        for dimensions, expected in (((1600, 900), (800, 450)), ((320, 180), (320, 180))):
            with self.subTest(dimensions=dimensions):
                output = io.BytesIO()
                Image.new("RGB", dimensions, "#7154a3").save(output, format="PNG")
                key = str(dimensions)
                with patch("app.services.playback_surface.image_cache.cover_bytes", return_value=output.getvalue()) as fetch:
                    display = playback_surface.artwork_thumbnail("https://image.tmdb.org/example.jpg", key, display=True)
                    push = playback_surface.artwork_thumbnail("https://image.tmdb.org/example.jpg", key)
                    self.assertEqual(Image.open(io.BytesIO(display)).size, expected)
                    self.assertLessEqual(len(display), playback_surface.DISPLAY_ARTWORK_BYTES)
                    self.assertLessEqual(len(push), playback_surface.ARTWORK_BYTES)
                    self.assertNotEqual(display, push)
                    self.assertEqual(
                        playback_surface.artwork_thumbnail("https://image.tmdb.org/example.jpg", key, display=True), display,
                    )
                    self.assertEqual(fetch.call_count, 2)

    def test_artwork_requires_current_device_session_and_key(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="PlaybackSurface credential")
        url = f"{BASE}{self.device.pk}/artwork/"
        surface = {"sessionId": "a" * 64, "artworkKey": "b" * 64, "_artworkSource": "local"}
        with (
            patch("app.services.playback_surface.selected_surface", return_value=surface),
            patch("app.services.playback_surface.artwork_thumbnail", return_value=b"jpeg") as render,
        ):
            self.assertEqual(client.get(url, {"session": "c" * 64, "key": "b" * 64}).status_code, 404)
            self.assertEqual(client.get(url, {"session": "a" * 64, "key": "é"}).status_code, 404)
            render.assert_not_called()
            response = client.get(url, {"session": "a" * 64, "key": "b" * 64})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "image/jpeg")
            self.assertEqual(response.content, b"jpeg")
            client.get(url, {"session": "a" * 64, "key": "b" * 64, "variant": "display"})
            render.assert_called_with("local", "b" * 64, display=True)
        client.credentials(HTTP_AUTHORIZATION="PlaybackSurface invalid")
        self.assertIn(client.get(url).status_code, (401, 403))

    def test_push_drops_artwork_when_payload_is_too_large(self):
        state = sample_state(artwork="x" * 4000)
        with patch("app.services.playback_push._send_fcm") as send:
            playback_push.send_surface(self.device, "token", "update", state, 1, urgent=True)
        sent = send.call_args.args[3]
        self.assertNotIn("artwork", sent)
        self.assertNotIn("actionTarget", sent)
