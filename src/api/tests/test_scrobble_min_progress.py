"""Client-defined completion thresholds on the generic scrobble endpoint."""

from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from api.fork_views_playback import EpisodeAddress
from app.models import (
    Anime,
    Episode,
    Item,
    MediaTypes,
    Movie,
    PlaybackProgress,
    Sources,
    Status,
)
from integrations.models import IntegrationToken
from integrations.webhooks.generic_scrobble import GenericScrobbleProcessor

from .base import FloppyApiTestCase

SCROBBLE = "/api/v1/scrobble/"
MATRIX = {
    "title": "The Matrix",
    "image": "https://example.com/matrix.jpg",
    "max_progress": 1,
    "provider_external_ids": {},
}
FRIENDS = {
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
            {
                "episode_number": 2,
                "runtime": 22,
                "air_date": None,
                "still_path": None,
                "name": "The One with the Sonogram",
                "overview": "",
            },
        ],
    },
}
MOVIE = {
    "action": "stop",
    "media_type": "movie",
    "ids": {"imdb": "tt0133093", "tmdb": "603"},
    "title": "The Matrix",
}
EPISODE = {
    "action": "stop",
    "media_type": "episode",
    "ids": {"tmdb": "1668"},
    "series_title": "Friends",
    "title": "The Pilot",
    "season_number": 1,
    "episode_number": 1,
}


class ScrobbleMinProgressTests(FloppyApiTestCase):
    """A stop can choose its completion threshold without changing its progress."""

    RUNTIME_MINUTES = 120

    def setUp(self):
        """Mint a token and track a two-hour film Floppy already knows the length of."""
        super().setUp()
        self.user1.anime_enabled = False
        self.user1.save(update_fields=["anime_enabled"])
        _token, secret = IntegrationToken.generate(user=self.user1, name="NuvioTV")
        self.headers = {"HTTP_AUTHORIZATION": f"Bearer {secret}"}
        self.item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="https://example.com/matrix.jpg",
            runtime_minutes=self.RUNTIME_MINUTES,
        )
        tmdb_movie = patch("app.providers.tmdb.movie", return_value=MATRIX)
        tmdb_movie.start()
        self.addCleanup(tmdb_movie.stop)
        image = patch("app.live_playback._attach_resolved_image")
        image.start()
        self.addCleanup(image.stop)
        cache.clear()
        self.addCleanup(cache.clear)

    def _post(self, payload, *, params=None, headers=None):
        return self.call_api(
            "post",
            "api_scrobble",
            payload=payload,
            params=params,
            headers=self.headers if headers is None else headers,
        )

    def _stop(self, percent=None, *, params=None, headers=None, **extra):
        payload = {**MOVIE, **extra}
        if percent is not None:
            payload["progress_percent"] = percent
        return self._post(payload, params=params, headers=headers)

    def _movies(self):
        return Movie.objects.filter(user=self.user1, item=self.item)

    def _progress(self):
        return PlaybackProgress.objects.get(user=self.user1, item=self.item)

    def test_stop_at_85_with_80_threshold_completes_once(self):
        response = self._stop(85, params={"min_progress": 80})

        self.assertEqual(response.status_code, HTTP.OK)
        movie = self._movies().get()
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertTrue(self._progress().completed)

    def test_stop_at_92_with_95_threshold_stays_in_progress(self):
        response = self._stop(92, params={"min_progress": 95})

        self.assertEqual(response.status_code, HTTP.OK)
        movie = self._movies().get()
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        progress = self._progress()
        self.assertFalse(progress.completed)
        self.assertEqual(progress.position_seconds, round(7200 * 0.92))

    def test_stop_exactly_at_the_threshold_completes(self):
        response = self._stop(95, params={"min_progress": 95})

        self.assertEqual(response.status_code, HTTP.OK)
        self.assertEqual(self._movies().get().status, Status.COMPLETED.value)
        self.assertTrue(self._progress().completed)

    def test_omitted_threshold_keeps_the_90_percent_default(self):
        self._stop(89.9)
        self.assertEqual(self._movies().get().status, Status.IN_PROGRESS.value)

        self._stop(90)
        self.assertEqual(self._movies().last().status, Status.COMPLETED.value)

    def test_explicit_completed_still_overrides_the_threshold(self):
        self._stop(85, params={"min_progress": 80}, completed=False)
        self.assertEqual(self._movies().get().status, Status.IN_PROGRESS.value)

        self._stop(92, params={"min_progress": 95}, completed=True)
        self.assertEqual(self._movies().last().status, Status.COMPLETED.value)

    def test_position_and_duration_use_the_supplied_threshold(self):
        payload = {**MOVIE, "position_seconds": 920, "duration_seconds": 1000}
        self._post(payload, params={"min_progress": 95})
        self.assertEqual(self._movies().get().status, Status.IN_PROGRESS.value)

        payload = {**MOVIE, "position_seconds": 950, "duration_seconds": 1000}
        self._post(payload, params={"min_progress": 95})
        self.assertEqual(self._movies().last().status, Status.COMPLETED.value)

    def test_explicit_threshold_does_not_fall_back_to_elapsed_seconds(self):
        self._post(
            {**MOVIE, "position_seconds": 3600},
            params={"min_progress": 95},
        )
        movie = self._movies().get()
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertEqual(self._progress().position_seconds, 3600)

    def test_omitted_threshold_keeps_the_duration_less_fallback(self):
        self._post({**MOVIE, "position_seconds": 3600})

        self.assertEqual(self._movies().get().status, Status.COMPLETED.value)

    def test_absolute_position_wins_over_conflicting_percent(self):
        self._post(
            {
                **MOVIE,
                "position_seconds": 500,
                "duration_seconds": 1000,
                "progress_percent": 99,
            },
            params={"min_progress": 95},
        )
        self.assertEqual(self._movies().get().status, Status.IN_PROGRESS.value)

        self._post(
            {
                **MOVIE,
                "position_seconds": 960,
                "duration_seconds": 1000,
                "progress_percent": 10,
            },
            params={"min_progress": 95},
        )
        self.assertEqual(self._movies().last().status, Status.COMPLETED.value)

    def test_threshold_100_requires_the_very_end(self):
        self._stop(99.9, params={"min_progress": 100})
        self.assertEqual(self._movies().get().status, Status.IN_PROGRESS.value)

        self._stop(100, params={"min_progress": 100})
        self.assertEqual(self._movies().last().status, Status.COMPLETED.value)

    def test_threshold_without_any_progress_is_not_completed(self):
        response = self._stop(params={"min_progress": 95})

        self.assertEqual(response.status_code, HTTP.OK)
        self.assertFalse(
            self._movies().filter(status=Status.COMPLETED.value).exists(),
        )

    def test_boundary_thresholds_are_accepted(self):
        for value in (50, 50.0, 100, 100.0):
            with self.subTest(min_progress=value):
                response = self._stop(100, params={"min_progress": value})
                self.assertEqual(response.status_code, HTTP.OK)

    def test_malformed_thresholds_are_refused(self):
        for bad in ("49.9", "100.1", "abc", "95%", "", "nan", "inf", "-1", "true"):
            with self.subTest(min_progress=bad):
                response = self._stop(95, params={"min_progress": bad})
                self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.assertFalse(self._movies().exists())

    def test_pause_above_threshold_is_not_history_then_resume_finishes_once(self):
        self._stop(95, params={"min_progress": 95}, action="pause")
        movie = self._movies().get()
        self.assertEqual(movie.status, Status.IN_PROGRESS.value)
        self.assertFalse(self._progress().completed)

        self._stop(95, params={"min_progress": 95})
        self.assertEqual(self._movies().filter(status=Status.COMPLETED.value).count(), 1)

    def test_genuine_rewatch_adds_a_second_play_and_retry_does_not(self):
        headers = {**self.headers, "HTTP_IDEMPOTENCY_KEY": "stop-rewatch-1"}
        self._stop(
            96,
            params={"min_progress": 95},
            headers=headers,
            played_at="2026-01-01T12:00:00Z",
        )
        self._stop(
            96,
            params={"min_progress": 95},
            headers=headers,
            played_at="2026-01-01T12:00:00Z",
        )
        self.assertEqual(self._movies().count(), 1)

        self._stop(
            96,
            params={"min_progress": 95},
            played_at="2026-03-01T12:00:00Z",
        )
        self.assertEqual(self._movies().count(), 2)

    def test_threshold_participates_in_the_idempotency_fingerprint(self):
        headers = {**self.headers, "HTTP_IDEMPOTENCY_KEY": "threshold-conflict-1"}
        first = self._stop(92, params={"min_progress": 95}, headers=headers)
        self.assertEqual(first.status_code, HTTP.OK)
        self.assertEqual(self._movies().get().status, Status.IN_PROGRESS.value)

        replay = self._stop(92, params={"min_progress": 95}, headers=headers)
        self.assertEqual(replay.status_code, HTTP.OK)

        changed = self._stop(92, params={"min_progress": 80}, headers=headers)
        self.assertEqual(changed.status_code, HTTP.CONFLICT)
        self.assertEqual(changed.data["error"]["code"], "idempotency_conflict")

        omitted = self._stop(92, headers=headers)
        self.assertEqual(omitted.status_code, HTTP.CONFLICT)
        self.assertEqual(self._movies().count(), 1)
        self.assertEqual(self._movies().get().status, Status.IN_PROGRESS.value)

    def test_manual_mark_and_unwatch_ignore_the_threshold(self):
        mark = self._post(
            {**MOVIE, "completed": True, "manual": True},
            params={"min_progress": 100},
        )
        self.assertEqual(mark.status_code, HTTP.OK)
        self.assertEqual(self._movies().get().status, Status.COMPLETED.value)

        unwatch = self._post(
            {**MOVIE, "action": "unwatch"},
            params={"min_progress": 100},
        )
        self.assertEqual(unwatch.status_code, HTTP.OK)
        self.assertFalse(
            self._movies().filter(status=Status.COMPLETED.value).exists(),
        )


class ScrobbleMinProgressEpisodeTests(FloppyApiTestCase):
    """The threshold reaches both the episode history and progress decisions."""

    def setUp(self):
        """Use a token and provider fixtures for a tracked show."""
        super().setUp()
        self.user1.anime_enabled = False
        self.user1.save(update_fields=["anime_enabled"])
        _token, secret = IntegrationToken.generate(user=self.user1, name="NuvioTV")
        self.headers = {"HTTP_AUTHORIZATION": f"Bearer {secret}"}
        self.patches = [
            patch("app.providers.tvdb.enabled", return_value=False),
            patch(
                "app.providers.tmdb.find",
                return_value={"tv_results": [{"id": 1668}], "tv_episode_results": []},
            ),
            patch("app.providers.tmdb.tv_with_seasons", return_value=FRIENDS),
            patch("app.providers.tmdb.get_tvdb_episode_image_map", return_value={}),
            patch("app.live_playback._attach_resolved_image"),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        cache.clear()
        self.addCleanup(cache.clear)

    def _stop(self, episode_number, percent, *, params=None):
        return self.call_api(
            "post",
            "api_scrobble",
            payload={
                **EPISODE,
                "episode_number": episode_number,
                "progress_percent": percent,
            },
            params=params,
            headers=self.headers,
        )

    def _episodes(self, number):
        return Episode.objects.filter(
            related_season__user=self.user1,
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=number,
        )

    def test_episode_below_threshold_stays_in_progress(self):
        response = self._stop(1, 92, params={"min_progress": 95})

        self.assertEqual(response.status_code, HTTP.OK, response.data)
        self.assertFalse(self._episodes(1).exists())
        progress = PlaybackProgress.objects.get(
            user=self.user1,
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=1,
        )
        self.assertFalse(progress.completed)

    def test_episode_at_threshold_completes(self):
        response = self._stop(2, 85, params={"min_progress": 80})

        self.assertEqual(response.status_code, HTTP.OK, response.data)
        self.assertEqual(self._episodes(2).count(), 1)
        progress = PlaybackProgress.objects.get(
            user=self.user1,
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=2,
        )
        self.assertTrue(progress.completed)

    def test_verified_episode_route_uses_the_same_threshold(self):
        item = self.items_by_type[MediaTypes.EPISODE.value][0]
        item.provider_episode_id = "verified-ep-1"
        item.save(update_fields=["provider_episode_id"])
        Episode.objects.filter(related_season__user=self.user1, item=item).delete()
        address = patch(
            "api.fork_views_scrobble._scrobble_episode_address",
            return_value=EpisodeAddress(
                series="1001",
                season=1,
                episode=1,
                native_id="verified-ep-1",
            ),
        )
        address.start()
        self.addCleanup(address.stop)
        payload = {
            "action": "stop",
            "media_type": "episode",
            "ids": {"tmdb": "1001"},
            "series_title": "TV Show 1",
            "season_number": 1,
            "episode_number": 1,
            "progress_percent": 92,
            "duration_seconds": 1320,
        }

        response = self.call_api(
            "post",
            "api_scrobble",
            payload=payload,
            params={"min_progress": 95},
            headers=self.headers,
        )

        self.assertEqual(response.status_code, HTTP.OK, response.data)
        self.assertFalse(
            Episode.objects.filter(
                related_season__user=self.user1,
                item=item,
            ).exists(),
        )
        progress = PlaybackProgress.objects.get(user=self.user1, item=item)
        self.assertFalse(progress.completed)

    def test_verified_episode_route_completes_at_the_threshold(self):
        item = self.items_by_type[MediaTypes.EPISODE.value][0]
        item.provider_episode_id = "verified-ep-2"
        item.save(update_fields=["provider_episode_id"])
        Episode.objects.filter(related_season__user=self.user1, item=item).delete()
        address = patch(
            "api.fork_views_scrobble._scrobble_episode_address",
            return_value=EpisodeAddress(
                series="1001",
                season=1,
                episode=1,
                native_id="verified-ep-2",
            ),
        )
        address.start()
        self.addCleanup(address.stop)
        payload = {
            "action": "stop",
            "media_type": "episode",
            "ids": {"tmdb": "1001"},
            "series_title": "TV Show 1",
            "season_number": 1,
            "episode_number": 1,
            "progress_percent": 95,
            "duration_seconds": 1320,
        }

        response = self.call_api(
            "post",
            "api_scrobble",
            payload=payload,
            params={"min_progress": 95},
            headers=self.headers,
        )

        self.assertEqual(response.status_code, HTTP.OK, response.data)
        self.assertTrue(
            Episode.objects.filter(
                related_season__user=self.user1,
                item=item,
            ).exists(),
        )
        progress = PlaybackProgress.objects.get(user=self.user1, item=item)
        self.assertTrue(progress.completed)


@patch("app.services.metadata_resolution.upsert_provider_links")
@patch("integrations.webhooks.anime_mappings.find_entries_for_mal_id", return_value=[])
@patch("integrations.webhooks.anime_mappings.fetch_mapping_data", return_value={})
@patch(
    "app.providers.mal.anime",
    return_value={"title": "Cour Two", "image": "", "max_progress": 12},
)
class ScrobbleMinProgressAnimeTests(TestCase):
    """The flat-MAL anime route judges completion by the same threshold."""

    def setUp(self):
        """Create a user tracking a flat MAL anime entry at episode 3."""
        self.user = get_user_model().objects.create_user(username="threshold-anime")
        self.item = Item.objects.create(
            media_id="999",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Cour Two",
        )
        self.anime = Anime.objects.create(
            item=self.item,
            user=self.user,
            progress=3,
            status=Status.IN_PROGRESS.value,
        )
        self.processor = GenericScrobbleProcessor()

    def _finished(self, percent, threshold):
        return self.processor._handle_anime(
            "999",
            4,
            {
                "media_type": "episode",
                "progress_percent": percent,
                "min_progress": threshold,
            },
            self.user,
        )

    def test_below_threshold_does_not_advance_the_episode(self, *_mocks):
        self._finished(92, 95)

        self.anime.refresh_from_db()
        self.assertEqual(self.anime.progress, 3)
        self.assertEqual(self.anime.status, Status.IN_PROGRESS.value)

    def test_at_threshold_advances_the_episode(self, *_mocks):
        self._finished(85, 80)

        self.anime.refresh_from_db()
        self.assertEqual(self.anime.progress, 4)
