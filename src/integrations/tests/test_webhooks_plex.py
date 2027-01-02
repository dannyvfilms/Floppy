import json
from datetime import timedelta
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app import live_playback
from app.models import (
    TV,
    Anime,
    Episode,
    EpisodeEvidenceManifest,
    Item,
    ItemProviderLink,
    MediaTypes,
    Movie,
    PlaybackProgress,
    ProviderMetadataStatus,
    Season,
    Sources,
    Status,
)
from app.providers import tmdb
from app.providers.services import ProviderAPIError
from integrations import tasks
from integrations.models import (
    ExternalReference,
    ExternalReferenceReviewStatus,
    PlexAccount,
    PlexWebhookShare,
)
from integrations.webhooks.plex import PlexWebhookProcessor


class PlexWebhookTests(TestCase):
    """Tests for Plex webhook."""

    def setUp(self):
        """Set up test data."""
        self.client = Client()
        self.credentials = {
            "username": "testuser",
            "token": "test-token",
            "plex_usernames": "testuser",
        }
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.user.anime_enabled = True
        self.user.music_enabled = True
        self.user.save()
        self.url = reverse("plex_webhook", kwargs={"token": "test-token"})
        self.fetch_mapping_patcher = patch(
            "integrations.webhooks.anime_mappings.fetch_mapping_data",
            return_value={
                "anidb:3651:R": {
                    "mal:849": {"1-": "1-"},
                },
                "tvdb_show:9350138:s1": {
                    "mal:52991": {"1-": "1-"},
                },
                "tmdb_movie:10494": {
                    "mal:437": {},
                },
            },
        )
        self.fetch_mapping_patcher.start()

        def fake_tv_with_seasons(media_id, season_numbers):
            media_id = str(media_id)
            seasons = {}
            for season_number in season_numbers:
                seasons[f"season/{season_number}"] = {
                    "image": "",
                    "episodes": [
                        {"episode_number": 1, "runtime": 30},
                        {"episode_number": 2, "runtime": 30},
                    ],
                }

            title = "Dummy"
            tvdb_id = 1
            if media_id in ("1668", "85987"):
                title = "Friends"
                tvdb_id = 303821
            elif media_id == "3946240":
                title = "Frieren: Beyond Journey's End"
                tvdb_id = 9350138
            elif media_id == "18664":
                title = "Cake Boss"
                tvdb_id = 107671

            related_seasons = [{"season_number": sn} for sn in season_numbers]
            return {
                "tvdb_id": tvdb_id,
                "title": title,
                "image": "",
                "related": {"seasons": related_seasons},
                **seasons,
            }

        self.tv_with_seasons_patcher = patch(
            "app.providers.tmdb.tv_with_seasons",
            side_effect=fake_tv_with_seasons,
        )
        self.tv_with_seasons_patcher.start()

        def fake_tmdb_find(external_id, external_source):
            key = (str(external_id), external_source)
            if key in {
                ("303821", "tvdb_id"),
                ("tt0583459", "imdb_id"),
            }:
                return {
                    "tv_episode_results": [
                        {
                            "show_id": 1668,
                            "season_number": 1,
                            "episode_number": 1,
                        },
                    ],
                    "tv_results": [],
                }
            return {"tv_episode_results": [], "tv_results": [], "movie_results": []}

        self.tmdb_find_patcher = patch(
            "app.providers.tmdb.find",
            side_effect=fake_tmdb_find,
        )
        self.tmdb_find_patcher.start()
        self.movie_patcher = patch(
            "app.providers.tmdb.movie",
            return_value={
                "title": "Dummy Movie",
                "image": "",
                "max_progress": 1,
            },
        )
        self.movie_patcher.start()

        def fake_tmdb_search(media_type, query, page, language=None):
            if (
                media_type == MediaTypes.MOVIE.value
                and str(query).casefold() == "the matrix"
                and page == 1
            ):
                return {
                    "results": [
                        {
                            "media_id": "603",
                            "title": "The Matrix",
                        },
                    ],
                }
            return {"results": []}

        self.tmdb_search_patcher = patch(
            "app.providers.tmdb.search",
            side_effect=fake_tmdb_search,
        )
        self.tmdb_search_patcher.start()

        def fake_get_media_metadata(
            media_type,
            media_id,
            source,
            season_numbers=None,
            episode_number=None,
        ):
            if media_type == "tv_with_seasons":
                return fake_tv_with_seasons(media_id, season_numbers or [])
            if media_type == MediaTypes.SEASON.value:
                return fake_tv_with_seasons(media_id, season_numbers or [])
            if media_type == MediaTypes.ANIME.value:
                max_progress = 1 if str(media_id) == "437" else 12
                return {
                    "max_progress": max_progress,
                    "title": "Dummy Anime",
                    "image": "",
                }
            return {
                "max_progress": 1,
                "title": "Metadata Title",
                "image": "",
                "details": {"status": "Ended"},
                "related": {
                    "seasons": [
                        {"season_number": 1, "image": ""},
                        {"season_number": 15, "image": ""},
                    ],
                },
                "season/1": {"episodes": [{"episode_number": 1, "runtime": 30}]},
            }

        self.metadata_patcher = patch(
            "app.providers.services.get_media_metadata",
            side_effect=fake_get_media_metadata,
        )
        self.metadata_patcher.start()

        # Avoid external MAL requests during anime handling
        self.mal_anime_patcher = patch(
            "app.providers.mal.anime",
            return_value={
                "title": "Dummy Anime",
                "image": "",
                "max_progress": 12,
            },
        )
        self.mal_anime_patcher.start()

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        self.fetch_mapping_patcher.stop()
        self.tv_with_seasons_patcher.stop()
        self.tmdb_find_patcher.stop()
        self.tmdb_search_patcher.stop()
        self.movie_patcher.stop()
        self.metadata_patcher.stop()
        self.mal_anime_patcher.stop()

    def _post_payload(self, payload):
        return self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

    def test_invalid_token(self):
        """Test webhook with invalid token returns 401."""
        url = reverse("plex_webhook", kwargs={"token": "invalid-token"})
        response = self.client.post(url, data={}, content_type="application/json")
        self.assertEqual(response.status_code, 401)

    def test_direct_and_shared_episode_reports_keep_the_playing_profile(self):
        PlexAccount.objects.create(
            user=self.user,
            plex_username="testuser",
            plex_account_id="101",
            machine_identifier="plex-a",
            plex_token="test-only",
        )
        recipient = get_user_model().objects.create_user(username="other")
        PlexAccount.objects.create(
            user=recipient,
            plex_username="other",
            plex_account_id="202",
            machine_identifier="plex-b",
            plex_token="test-only",
        )
        share = PlexWebhookShare.objects.create(
            owner=self.user,
            recipient=recipient,
            plex_username="other",
            recipient_enabled=True,
        )
        metadata = {
            "type": "episode",
            "grandparentTitle": "Friends",
            "index": 1,
            "parentIndex": 1,
            "Guid": [{"id": "tvdb://303821"}, {"id": "imdb://tt0583459"}],
        }
        payload = {
            "event": "media.scrobble",
            "Account": {"id": 101, "title": "testuser"},
            "Server": {"uuid": "plex-a"},
            "Metadata": metadata,
        }
        reports = EpisodeEvidenceManifest.objects.filter(issuer="plex")
        for change in (
            {"Server": {"uuid": "elsewhere"}},
            {"Account": {"id": 202, "title": "testuser"}},
            {"Account": {"title": "testuser"}},
            {
                "Metadata": dict(
                    metadata, Guid=[{"id": "com.plexapp.agents.thetvdb://303821/1/1"}]
                )
            },
            {"Metadata": dict(metadata, Guid=[*metadata["Guid"], {"id": "tvdb://99"}])},
        ):
            with self.subTest(change=change):
                tasks.process_webhook("plex", {**payload, **change}, self.user.pk)
                self.assertFalse(reports.exists())
        tasks.process_webhook("plex", payload, self.user.pk)
        shared = dict(payload, Account={"id": 101, "title": "other"})
        tasks.process_webhook("plex", shared, recipient.pk, share_id=share.pk)
        self.assertFalse(reports.filter(owner=recipient).exists())
        shared["Account"]["id"] = 202
        tasks.process_webhook("plex", shared, recipient.pk, share_id=share.pk)
        source_report, recipient_report = (
            reports.get(owner=u) for u in (self.user, recipient)
        )
        self.assertEqual(source_report.server_key, recipient_report.server_key)
        self.assertNotEqual(source_report.account_key, recipient_report.account_key)
        for owner, report in (
            (self.user, source_report),
            (recipient, recipient_report),
        ):
            self.assertTrue(
                Episode.ratings.filter(
                    related_season__user=owner, item__media_id="1668"
                ).exists()
            )
            self.assertEqual((report.kind, report.valid), ("server", False))
            self.assertEqual(
                report.observations.get().cross_ids,
                {"tvdb": "303821", "imdb": "tt0583459"},
            )

    def test_local_provider_link_resolves_show_when_tmdb_find_misses(self):
        """A tracked show resolves by TVDB link without a fresh TMDB lookup.

        Regression for #1703: Plex supplies TVDB/IMDb but no TMDB id, and a
        TMDB find miss used to drop the scrobble even though the show was
        already in the user's library.
        """
        tv_item = Item.objects.create(
            media_id="81924",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Schooled",
        )
        TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        ItemProviderLink.objects.create(
            item=tv_item,
            provider=Sources.TVDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="360289",
        )

        response = self._post_payload(
            {
                "event": "media.scrobble",
                "Account": {"title": "testuser"},
                "Metadata": {
                    "type": "episode",
                    "grandparentTitle": "Schooled",
                    "title": "The Goldbergs",
                    "parentIndex": 1,
                    "index": 1,
                    # The legacy TheTVDB agent names the series; a modern
                    # tvdb:// episode id must not match a show link.
                    "guid": "com.plexapp.agents.thetvdb://360289/1/1?lang=en",
                },
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="81924",
                item__season_number=1,
                item__episode_number=1,
            ).exists(),
        )

    def test_tv_episode_mark_played(self):
        """Test webhook handles TV episode mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {
                        "id": "imdb://tt0583459",
                    },
                    {
                        "id": "tmdb://85987",
                    },
                    {
                        "id": "tvdb://303821",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify objects were created
        # TVDB-first resolution maps tvdb://303821 → show TMDB ID 1668 (Friends).
        # The episode-level tmdb://85987 from Plex GUIDs is bypassed correctly.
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

    def test_play_event_stores_live_playback_state(self):
        """Play events should create live playback state for the home card."""
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "title": "The One with the Sonogram at the End",
                "index": 1,
                "parentIndex": 1,
                "ratingKey": "rk-episode-1",
                "duration": 2666000,
                "viewOffset": 1447000,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        self.assertEqual(state["media_type"], MediaTypes.EPISODE.value)
        # media_id should be the TV *show* TMDB ID (resolved via TVDB/IMDB
        # find API), not the episode-level tmdb_id from the Plex GUIDs.
        self.assertEqual(state["media_id"], "1668")
        self.assertEqual(state["status"], live_playback.PLAYBACK_STATUS_PLAYING)
        self.assertEqual(state["season_number"], 1)
        self.assertEqual(state["episode_number"], 1)
        self.assertEqual(state["duration_seconds"], 2666)
        self.assertEqual(state["view_offset_seconds"], 1447)

    @patch("app.providers.tmdb.search")
    def test_play_event_episode_level_tmdb_id_resolves_via_title_search(
        self,
        mock_tmdb_search,
    ):
        """An episode-only TMDB GUID (no TVDB/IMDB) should resolve to the
        show-level ID via title search rather than linking to the raw
        episode-level ID (issue #547).
        """
        mock_tmdb_search.return_value = {
            "results": [{"media_id": "60715", "title": "Bref"}],
        }
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Bref",
                "title": "Episode 82",
                "index": 82,
                "parentIndex": 1,
                "ratingKey": "rk-episode-bref",
                "duration": 300000,
                "viewOffset": 10000,
                "Guid": [
                    {"id": "tmdb://1017335"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        self.assertEqual(state["media_id"], "60715")
        self.assertEqual(state["season_number"], 1)
        self.assertEqual(state["episode_number"], 82)

    @patch("app.providers.tmdb.search", return_value={"results": []})
    def test_play_event_episode_level_tmdb_id_unresolved_does_not_500_link(
        self,
        _mock_tmdb_search,
    ):
        """When an episode-only TMDB GUID can't be resolved via title search
        either, the raw episode-level ID must not be stored as media_id —
        that would build a details URL that 404s/500s (issue #547).
        """
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Some Unknown Show",
                "title": "Episode 1",
                "index": 1,
                "parentIndex": 1,
                "ratingKey": "rk-episode-unknown",
                "duration": 300000,
                "viewOffset": 10000,
                "Guid": [
                    {"id": "tmdb://1017335"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        self.assertFalse(state.get("media_id"))

    def test_movie_short_stop_clears_in_progress_row_and_playback_state(self):
        """Play events don't create rows; stop with viewOffset < 60s also creates nothing."""
        play_payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "ratingKey": "rk-movie-1",
                "duration": 8100000,
                "viewOffset": 30000,
                "Guid": [
                    {"id": "tmdb://603"},
                ],
            },
        }
        stop_payload = {
            "event": "media.stop",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "ratingKey": "rk-movie-1",
                "duration": 8100000,
                "viewOffset": 30000,
                "Guid": [
                    {"id": "tmdb://603"},
                ],
            },
        }

        play_response = self._post_payload(play_payload)
        self.assertEqual(play_response.status_code, 200)
        self.assertFalse(
            Movie.objects.filter(
                item__media_id="603",
                user=self.user,
                status=Status.IN_PROGRESS.value,
            ).exists(),
        )

        stop_response = self._post_payload(stop_payload)
        self.assertEqual(stop_response.status_code, 200)

        self.assertFalse(
            Movie.objects.filter(
                item__media_id="603",
                user=self.user,
                status=Status.IN_PROGRESS.value,
            ).exists(),
        )
        stopped_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(stopped_state)
        self.assertEqual(stopped_state["status"], live_playback.PLAYBACK_STATUS_STOPPED)

    def test_movie_scrobble_uses_play_time_as_start_date(self):
        """A one-sitting watch records when Play arrived as its start (#1482)."""
        metadata = {
            "type": "movie",
            "title": "The Matrix",
            "ratingKey": "rk-movie-1",
            "duration": 8100000,
            "viewOffset": 30000,
            "Guid": [{"id": "tmdb://603"}],
        }
        base = {"Account": {"title": "testuser"}, "Metadata": metadata}

        self._post_payload({**base, "event": "media.play"})
        state = cache.get(live_playback._cache_key(self.user.id))
        started = timezone.now().replace(second=0, microsecond=0) - timedelta(
            minutes=135,
        )
        state["started_at_ts"] = int(started.timestamp())
        live_playback.set_user_playback_state(self.user.id, state)

        response = self._post_payload({**base, "event": "media.scrobble"})

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.start_date, started)
        self.assertGreater(movie.end_date, movie.start_date)

    def test_late_queued_play_does_not_clear_a_scrobble(self):
        """A play received before the scrobble but processed after it loses (#1708)."""
        metadata = {
            "type": "movie",
            "title": "The Matrix",
            "ratingKey": "rk-movie-order",
            "duration": 8100000,
            "Guid": [{"id": "tmdb://603"}],
        }
        base = {"Account": {"title": "testuser"}, "Metadata": metadata}
        now = timezone.now()

        tasks.process_webhook(
            "plex",
            {**base, "event": "media.scrobble", "Metadata": {**metadata, "viewOffset": 8000000}},
            self.user.id,
            received_at=(now - timedelta(seconds=2)).isoformat(),
            event_id="scrobble-1",
        )
        tasks.process_webhook(
            "plex",
            {**base, "event": "media.play", "Metadata": {**metadata, "viewOffset": 0}},
            self.user.id,
            received_at=(now - timedelta(seconds=3)).isoformat(),
            event_id="play-1",
        )

        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        progress = PlaybackProgress.objects.get(
            user=self.user,
            item__media_id="603",
        )
        self.assertTrue(progress.completed)
        self.assertGreater(progress.position_seconds, 0)
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        self.assertEqual(state["event_type"], "media.scrobble")

    def test_late_play_from_the_same_second_does_not_clear_a_scrobble(self):
        """Receipt order inside one second survives a reversed backlog."""
        metadata = {
            "type": "movie",
            "title": "The Matrix",
            "ratingKey": "rk-movie-order",
            "duration": 8100000,
            "Guid": [{"id": "tmdb://603"}],
        }
        base = {"Account": {"title": "testuser"}, "Metadata": metadata}
        second = timezone.now().replace(microsecond=0) - timedelta(seconds=5)

        tasks.process_webhook(
            "plex",
            {**base, "event": "media.scrobble", "Metadata": {**metadata, "viewOffset": 8000000}},
            self.user.id,
            received_at=(second + timedelta(milliseconds=900)).isoformat(),
            event_id="scrobble-same-second",
        )
        tasks.process_webhook(
            "plex",
            {**base, "event": "media.play", "Metadata": {**metadata, "viewOffset": 0}},
            self.user.id,
            received_at=(second + timedelta(milliseconds=100)).isoformat(),
            event_id="play-same-second",
        )

        progress = PlaybackProgress.objects.get(
            user=self.user,
            item__media_id="603",
        )
        self.assertTrue(progress.completed)
        self.assertGreater(progress.position_seconds, 0)
        self.assertEqual(
            progress.last_event_at,
            second + timedelta(milliseconds=900),
        )
        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        self.assertEqual(state["event_type"], "media.scrobble")

    def test_movie_scrobble_with_cold_cache_does_not_invent_a_start_date(self):
        """No earlier Play (e.g. after a restart) leaves the start date unset."""
        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "ratingKey": "rk-movie-1",
                "duration": 8100000,
                "Guid": [{"id": "tmdb://603"}],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertIsNone(movie.start_date)

    def test_short_stop_only_applies_during_the_first_minute_of_playback(self):
        """A stop with viewOffset < 60s never creates an in-progress row."""
        play_payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "ratingKey": "rk-movie-aged-start",
                "duration": 8100000,
                "viewOffset": 30000,
                "Guid": [
                    {"id": "tmdb://603"},
                ],
            },
        }
        stop_payload = {
            "event": "media.stop",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "ratingKey": "rk-movie-aged-start",
                "duration": 8100000,
                "viewOffset": 30000,
                "Guid": [
                    {"id": "tmdb://603"},
                ],
            },
        }

        play_response = self._post_payload(play_payload)
        self.assertEqual(play_response.status_code, 200)

        state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(state)
        state["started_at_ts"] = int(timezone.now().timestamp()) - 61
        live_playback.set_user_playback_state(self.user.id, state)

        stop_response = self._post_payload(stop_payload)
        self.assertEqual(stop_response.status_code, 200)

        self.assertFalse(
            Movie.objects.filter(
                item__media_id="603",
                user=self.user,
                status=Status.IN_PROGRESS.value,
            ).exists(),
        )
        stopped_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(stopped_state)
        self.assertEqual(stopped_state["status"], live_playback.PLAYBACK_STATUS_STOPPED)

    def test_episode_short_stop_clears_tv_and_season_rows(self):
        """Play events don't create rows; stop with viewOffset < 60s creates nothing."""
        play_payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "title": "The One with the Sonogram at the End",
                "index": 1,
                "parentIndex": 1,
                "ratingKey": "rk-episode-short",
                "duration": 2666000,
                "viewOffset": 30000,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }
        stop_payload = {
            "event": "media.stop",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "title": "The One with the Sonogram at the End",
                "index": 1,
                "parentIndex": 1,
                "ratingKey": "rk-episode-short",
                "duration": 2666000,
                "viewOffset": 30000,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }

        play_response = self._post_payload(play_payload)
        self.assertEqual(play_response.status_code, 200)
        self.assertFalse(
            TV.objects.filter(item__media_id="85987", user=self.user).exists(),
        )
        self.assertFalse(
            Season.objects.filter(
                item__media_id="85987",
                item__season_number=1,
                user=self.user,
            ).exists(),
        )

        stop_response = self._post_payload(stop_payload)
        self.assertEqual(stop_response.status_code, 200)

        self.assertFalse(
            TV.objects.filter(item__media_id="85987", user=self.user).exists(),
        )
        self.assertFalse(
            Season.objects.filter(
                item__media_id="85987",
                item__season_number=1,
                user=self.user,
            ).exists(),
        )
        stopped_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(stopped_state)
        self.assertEqual(stopped_state["status"], live_playback.PLAYBACK_STATUS_STOPPED)

    def test_pause_and_stop_events_update_live_playback_state(self):
        """Pause keeps card state; stop with sufficient viewOffset creates DB rows and transitions to stopped."""
        play_payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "title": "The One with the Sonogram at the End",
                "index": 1,
                "parentIndex": 1,
                "ratingKey": "rk-episode-2",
                "duration": 2666000,
                "viewOffset": 600000,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }
        pause_payload = {
            "event": "media.pause",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "title": "The One with the Sonogram at the End",
                "index": 1,
                "parentIndex": 1,
                "ratingKey": "rk-episode-2",
                "duration": 2666000,
                "viewOffset": 721000,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }
        stop_payload = {
            "event": "media.stop",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "title": "The One with the Sonogram at the End",
                "index": 1,
                "parentIndex": 1,
                "ratingKey": "rk-episode-2",
                "viewOffset": 721000,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }

        play_response = self.client.post(
            self.url,
            data={"payload": json.dumps(play_payload)},
            format="multipart",
        )
        self.assertEqual(play_response.status_code, 200)

        pause_response = self.client.post(
            self.url,
            data={"payload": json.dumps(pause_payload)},
            format="multipart",
        )
        self.assertEqual(pause_response.status_code, 200)

        paused_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(paused_state)
        self.assertEqual(paused_state["status"], live_playback.PLAYBACK_STATUS_PAUSED)
        self.assertEqual(paused_state["view_offset_seconds"], 721)

        stop_response = self.client.post(
            self.url,
            data={"payload": json.dumps(stop_payload)},
            format="multipart",
        )
        self.assertEqual(stop_response.status_code, 200)
        # Stop now uses a grace period instead of immediate deletion,
        # so the state should still exist with "stopped" status.
        stopped_state = live_playback.get_user_playback_state(self.user.id)
        self.assertIsNotNone(stopped_state)
        self.assertEqual(
            stopped_state["status"],
            live_playback.PLAYBACK_STATUS_STOPPED,
        )
        # TVDB-first resolution → show tracked under correct show TMDB ID 1668.
        self.assertTrue(
            TV.objects.filter(item__media_id="1668", user=self.user).exists(),
        )
        self.assertTrue(
            Season.objects.filter(
                item__media_id="1668",
                item__season_number=1,
                user=self.user,
            ).exists(),
        )

    @patch(
        "integrations.webhooks.base.BaseWebhookProcessor._queue_collection_metadata_update_for_tv",
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_special_payload_fallback_is_cached_for_season_page(
        self,
        mock_tv_with_seasons,
        mock_queue_update,
    ):
        """Season 0 fallback from Plex should be cached as TMDB-shaped metadata."""
        cache.clear()
        mock_queue_update.return_value = None
        mock_tv_with_seasons.return_value = {
            "media_id": "114410",
            "title": "Chainsaw Man",
            "image": "https://example.com/show.jpg",
            "synopsis": "A test show",
            "genres": ["Animation"],
            "tvdb_id": "10196540",
            "external_links": {
                "TVDB": "https://www.thetvdb.com/dereferrer/series/10196540",
            },
            "related": {"seasons": [{"season_number": 1}]},
        }

        payload = {
            "event": "media.resume",
            "Metadata": {
                "title": "A Special Episode",
                "summary": "Webhook fallback episode metadata.",
                "duration": 720000,
                "originallyAvailableAt": "2024-05-01",
            },
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "114410",
            0,
            1,
            payload,
            self.user,
        )

        cached_season = cache.get(tmdb._season_cache_key("114410", 0))
        cached_tv = cache.get("tmdb_tv_114410")

        self.assertIsNotNone(cached_season)
        self.assertEqual(cached_season["season_title"], "Specials")
        self.assertEqual(cached_season["episodes"][0]["name"], "A Special Episode")
        self.assertEqual(
            cached_season["source_url"],
            "https://www.thetvdb.com/dereferrer/series/10196540",
        )
        self.assertTrue(
            any(
                season.get("season_number") == 0
                for season in cached_tv["related"]["seasons"]
            ),
        )

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_missing_season_recovery_reattaches_history_to_resolved_show(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
    ):
        """Missing seasons should recover before creating TV/season rows."""

        def fake_tv_with_seasons(media_id, season_numbers):
            if str(media_id) == "203934":
                return {
                    "title": "MasterChef USA",
                    "image": "",
                    "tvdb_id": "wrong-tvdb",
                    "synopsis": "Wrong show metadata.",
                    "external_links": {},
                    "related": {"seasons": [{"season_number": 15}]},
                }
            if str(media_id) == "302124":
                return {
                    "title": "MasterChef",
                    "image": "",
                    "tvdb_id": "397849",
                    "synopsis": "Recovered show metadata.",
                    "external_links": {},
                    "related": {"seasons": [{"season_number": 16}]},
                    "season/16": {
                        "image": "",
                        "episodes": [{"episode_number": 1, "runtime": 42}],
                    },
                }
            raise AssertionError(f"Unexpected TMDB ID requested: {media_id}")

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 302124,
                    "season_number": 16,
                    "episode_number": 1,
                },
            ],
            "tv_results": [],
        }

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "MasterChef",
                "parentTitle": "Season 16",
                "title": "Auditions: Europe (1)",
                "summary": "Recovered episode metadata.",
                "duration": 2520000,
                "originallyAvailableAt": "2026-04-15",
                "index": 1,
                "parentIndex": 16,
                "Guid": [
                    {"id": "imdb://tt1234567"},
                    {"id": "tmdb://203934"},
                    {"id": "tvdb://397849"},
                ],
            },
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "203934",
            16,
            1,
            payload,
            self.user,
        )

        self.assertTrue(
            TV.objects.filter(item__media_id="302124", user=self.user).exists(),
        )
        self.assertFalse(
            TV.objects.filter(item__media_id="203934", user=self.user).exists(),
        )
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="302124",
                item__season_number=16,
                item__episode_number=1,
            ).exists(),
        )
        self.assertFalse(
            Episode.objects.filter(
                item__media_id="203934",
                item__season_number=16,
                item__episode_number=1,
            ).exists(),
        )
        mock_tmdb_search.assert_not_called()

    def _rag_payload(self, season_number, episode_number):
        """Return a Plex episode payload for a show with divergent numbering."""
        return {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Rent-a-Girlfriend",
                "parentTitle": f"Season {season_number}",
                "parentRatingKey": "55501",
                "title": f"Episode {episode_number}",
                "summary": "Fallback episode metadata.",
                "duration": 1440000,
                "originallyAvailableAt": "2026-07-26",
                "index": episode_number,
                "parentIndex": season_number,
                "Guid": [{"id": f"tvdb://90{episode_number:02d}"}],
            },
        }

    @staticmethod
    def _season_payload(episode_count):
        """Return TMDB season metadata containing the given number of episodes."""
        return {
            "image": "",
            "episodes": [
                {"episode_number": number, "runtime": 24}
                for number in range(1, episode_count + 1)
            ],
        }

    @patch(
        "integrations.webhooks.anime_mappings.fetch_mapping_data",
        return_value={
            "tvdb_show:76906:s2": {"anilist:1138": {"1-26": "27-52"}},
            "tvdb_show:76906:s3": {"tmdb_show:11235:s2": {"1-39": "1-39"}},
            "tmdb_show:11235:s1": {"anilist:1138": {"1-52": "1-52"}},
        },
    )
    @patch.object(PlexWebhookProcessor, "_handle_tv_episode")
    @patch.object(
        PlexWebhookProcessor, "_find_tv_media_id", return_value=("11235", None, None),
    )
    @patch(
        "app.providers.tmdb.tv_with_seasons",
        side_effect=lambda _media_id, seasons: {
            "title": "Medabots",
            "tvdb_id": "76906",
            **{
                f"season/{number}": PlexWebhookTests._season_payload(count)
                for number, count in ((1, 52), (2, 39))
                if number in seasons
            },
        },
    )
    def test_tvdb_numbered_episode_is_filed_under_tmdb_numbering(
        self, _tv_with_seasons, _find_tv_media_id, handle_tv_episode, _mapping_data,
    ):
        """Plex's Medabots S2 and S3 exist on TMDB but hold other episodes.

        Regression: Plex S3E11 (Medabots Spirits) was filed as a local-only
        TMDB S3E11, so it never reached the sequel's MAL entry.
        """
        self.user.anime_enabled = False
        ids = {"tmdb_id": None, "tvdb_id": None, "imdb_id": None}
        processor = PlexWebhookProcessor()

        for plex_coordinates, tmdb_coordinates in (((2, 1), (1, 27)), ((3, 11), (2, 11))):
            processor._process_tv(
                self._rag_payload(*plex_coordinates), self.user, ids, *plex_coordinates,
            )
            self.assertEqual(handle_tv_episode.call_args.args[1:3], tmdb_coordinates)

        processor._active_match_reference = ExternalReference(
            review_status=ExternalReferenceReviewStatus.CORRECTED,
            media_type="tv",
            corrected_item=Item(source="tmdb", media_type="tv", media_id="11235"),
        )
        processor._process_tv(self._rag_payload(2, 1), self.user, ids, 2, 1)
        self.assertEqual(handle_tv_episode.call_args.args[1:3], (2, 1))

    @patch(
        "integrations.webhooks.anime_mappings.fetch_mapping_data",
        return_value={
            "tvdb_show:76906:s2": {"tmdb_show:11235:s3": {"8-12": "1-5"}},
        },
    )
    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_episode_missing_from_existing_season_remaps_via_anibridge(
        self,
        mock_tv_with_seasons,
        mock_tmdb_tv,
        _mock_tmdb_search,
        _mock_mapping_data,
    ):
        """TVDB S2E10 lands on TMDB S3E3 when TMDB's S2 only has seven episodes."""
        show_metadata = {
            "title": "Demon Slayer",
            "image": "",
            "tvdb_id": "76906",
            "synopsis": "",
            "external_links": {},
            "related": {
                "seasons": [
                    {"season_number": 2, "episode_count": 7},
                    {"season_number": 3, "episode_count": 12},
                ],
            },
        }

        def fake_tv_with_seasons(_media_id, season_numbers):
            metadata = dict(show_metadata)
            for number, count in ((2, 7), (3, 12)):
                if number in season_numbers:
                    metadata[f"season/{number}"] = self._season_payload(count)
            return metadata

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons
        mock_tmdb_tv.return_value = dict(show_metadata)
        self.user.anime_enabled = True
        self.user.save(update_fields=["anime_enabled"])

        PlexWebhookProcessor()._handle_tv_episode(
            "11235",
            2,
            10,
            self._rag_payload(2, 10),
            self.user,
        )

        self.assertTrue(
            Episode.objects.filter(
                item__media_id="11235",
                item__season_number=3,
                item__episode_number=3,
            ).exists(),
        )
        self.assertFalse(
            Episode.objects.filter(
                item__media_id="11235",
                item__season_number=2,
            ).exists(),
        )

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_divergent_season_numbering_remaps_via_tmdb_find(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
    ):
        """A Plex season the provider lacks should remap onto TMDB's numbering."""

        def fake_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "title": "Rent-a-Girlfriend",
                "image": "",
                "tvdb_id": "371233",
                "synopsis": "",
                "external_links": {},
                "related": {
                    "seasons": [{"season_number": 4, "episode_count": 12}],
                },
            }
            if 4 in season_numbers:
                metadata["season/4"] = self._season_payload(12)
            return metadata

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons
        mock_find.return_value = {
            "tv_episode_results": [
                {"show_id": 96316, "season_number": 4, "episode_number": 12},
            ],
            "tv_results": [],
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "96316",
            5,
            12,
            self._rag_payload(5, 12),
            self.user,
        )

        self.assertTrue(
            Episode.objects.filter(
                item__media_id="96316",
                item__season_number=4,
                item__episode_number=12,
            ).exists(),
        )
        self.assertFalse(
            Episode.objects.filter(
                item__media_id="96316",
                item__season_number=5,
            ).exists(),
        )
        season_item = Item.objects.get(
            media_id="96316",
            media_type=MediaTypes.SEASON.value,
            season_number=4,
        )
        self.assertEqual(season_item.provider_metadata_status, "")
        mock_tmdb_search.assert_not_called()

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_remapped_finale_completes_season_and_show(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_tv,
        _mock_tmdb_search,
    ):
        """Completion promotion should run once the watch lands on a real season."""
        show_metadata = {
            "title": "Rent-a-Girlfriend",
            "image": "",
            "tvdb_id": "371233",
            "synopsis": "",
            "external_links": {},
            "related": {
                "seasons": [{"season_number": 4, "episode_count": 3}],
            },
        }

        def fake_tv_with_seasons(_media_id, season_numbers):
            metadata = dict(show_metadata)
            if 4 in season_numbers:
                metadata["season/4"] = self._season_payload(3)
            return metadata

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons
        mock_tmdb_tv.return_value = dict(show_metadata)

        def fake_find(external_id, _external_source):
            episode_number = int(str(external_id)[-2:])
            return {
                "tv_episode_results": [
                    {
                        "show_id": 96316,
                        "season_number": 4,
                        "episode_number": episode_number,
                    },
                ],
                "tv_results": [],
            }

        mock_find.side_effect = fake_find

        processor = PlexWebhookProcessor()
        # The show has no season after the remapped one, so completing it must
        # complete the show rather than starting a follow-up season.
        with patch(
            "app.models.TV._start_next_available_season",
            return_value=False,
        ):
            for episode_number in (1, 2, 3):
                processor._handle_tv_episode(
                    "96316",
                    5,
                    episode_number,
                    self._rag_payload(5, episode_number),
                    self.user,
                )

        season = Season.objects.get(
            item__media_id="96316",
            item__season_number=4,
            user=self.user,
        )
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(season.related_tv.status, Status.COMPLETED.value)

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_ten_plays_complete_a_season_of_a_returning_show(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_tv,
        _mock_tmdb_search,
    ):
        """A fully watched season is Completed while the returning show stays open (#1618).

        Ten webhook plays finish a ten-episode season. The next season is
        announced and unaired, so it neither reopens the finished season nor
        finishes the show, whose provider says it is still running.
        """
        show_metadata = {
            "title": "Rent-a-Girlfriend",
            "image": "",
            "tvdb_id": "371233",
            "synopsis": "",
            "external_links": {},
            "details": {"status": "Returning Series"},
            "related": {
                "seasons": [
                    {"season_number": 4, "episode_count": 10},
                    {"season_number": 5, "first_air_date": "2099-01-01"},
                ],
            },
        }

        def fake_tv_with_seasons(_media_id, season_numbers):
            metadata = dict(show_metadata)
            if 4 in season_numbers:
                metadata["season/4"] = self._season_payload(10)
            return metadata

        def fake_get_media_metadata(media_type, media_id, source, season_numbers=None, **_):
            if media_type == "tv_with_seasons":
                return fake_tv_with_seasons(media_id, season_numbers or [])
            return dict(show_metadata)

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons
        mock_tmdb_tv.return_value = dict(show_metadata)
        mock_find.side_effect = lambda external_id, _source: {
            "tv_episode_results": [
                {
                    "show_id": 96316,
                    "season_number": 4,
                    "episode_number": int(str(external_id)[-2:]),
                },
            ],
            "tv_results": [],
        }

        processor = PlexWebhookProcessor()
        with patch(
            "app.providers.services.get_media_metadata",
            side_effect=fake_get_media_metadata,
        ):
            for episode_number in range(1, 11):
                processor._handle_tv_episode(
                    "96316",
                    5,
                    episode_number,
                    self._rag_payload(5, episode_number),
                    self.user,
                )

        season = Season.objects.get(
            item__media_id="96316",
            item__season_number=4,
            user=self.user,
        )
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(season.related_tv.status, Status.IN_PROGRESS.value)
        self.assertFalse(
            Season.objects.filter(
                related_tv=season.related_tv,
                item__season_number=5,
            ).exists(),
        )

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_cumulative_numbering_remap_spills_into_split_season(
        self,
        mock_tv_with_seasons,
        _mock_find,
        _mock_tmdb_search,
    ):
        """A TVDB-numbered episode should spill into TMDB's later split season."""

        def fake_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "title": "Demon Slayer",
                "image": "",
                "tvdb_id": "348545",
                "synopsis": "",
                "external_links": {},
                "related": {
                    "seasons": [
                        {"season_number": 2, "episode_count": 7},
                        {"season_number": 3, "episode_count": 11},
                    ],
                },
            }
            if 3 in season_numbers:
                metadata["season/3"] = self._season_payload(11)
            return metadata

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons

        payload = self._rag_payload(2, 10)
        payload["Metadata"]["grandparentTitle"] = "Demon Slayer"

        PlexWebhookProcessor()._handle_tv_episode(
            "85937",
            2,
            10,
            payload,
            self.user,
        )

        # TVDB S2E10 = TMDB S2 (7 episodes) + 3 → S3E3
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="85937",
                item__season_number=3,
                item__episode_number=3,
            ).exists(),
        )

    @patch(
        "integrations.webhooks.anime_mappings.fetch_mapping_data",
        return_value={
            "tvdb_show:305089:s4": {
                "tmdb_show:65942:s1": {"1-19": "67-85"},
            },
        },
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_anibridge_remaps_anime_webhook_before_fallback(
        self,
        mock_tv_with_seasons,
        _mock_mapping,
    ):
        """Shared webhook remapping files Re:Zero under TMDB S1E78."""

        def fake_tv_with_seasons(media_id, season_numbers):
            if list(season_numbers) == [4]:
                return {
                    "title": "Re:ZERO -Starting Life in Another World-",
                    "image": "",
                    "tvdb_id": "305089",
                    "related": {"seasons": [{"season_number": 1}]},
                }
            if list(season_numbers) == [1]:
                return {
                    "title": "Re:ZERO -Starting Life in Another World-",
                    "image": "",
                    "tvdb_id": "305089",
                    "season/1": {
                        "image": "",
                        "episodes": [
                            {"episode_number": 78, "runtime": 30},
                        ],
                    },
                }
            raise AssertionError(f"Unexpected seasons: {season_numbers}")

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons
        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Re:ZERO -Starting Life in Another World-",
                "index": 12,
                "parentIndex": 4,
                "Guid": [
                    {"id": "tvdb://305089"},
                    {"id": "imdb://tt5607616"},
                ],
            },
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "65942",
            4,
            12,
            payload,
            self.user,
        )

        self.assertTrue(
            Episode.objects.filter(
                item__media_id="65942",
                item__season_number=1,
                item__episode_number=78,
                related_season__user=self.user,
            ).exists(),
        )
        self.assertFalse(
            Episode.objects.filter(
                item__media_id="65942",
                item__season_number=4,
                item__episode_number=12,
                related_season__user=self.user,
            ).exists(),
        )

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_local_only_season_completes_using_plex_episode_count(
        self,
        mock_tv_with_seasons,
        _mock_find,
        _mock_tmdb_search,
    ):
        """A Plex-reported episode count should let a local-only season complete."""
        mock_tv_with_seasons.return_value = {
            "title": "Rent-a-Girlfriend",
            "image": "",
            "tvdb_id": "371233",
            "synopsis": "",
            "external_links": {},
            "related": {"seasons": [{"season_number": 4, "episode_count": 12}]},
        }

        with patch(
            "integrations.webhooks.plex.PlexWebhookProcessor"
            "._fetch_local_season_episode_count",
            return_value=2,
        ):
            processor = PlexWebhookProcessor()
            processor._handle_tv_episode(
                "96316",
                5,
                1,
                self._rag_payload(5, 1),
                self.user,
            )

            season = Season.objects.get(
                item__media_id="96316",
                item__season_number=5,
                user=self.user,
            )
            season_item = season.item
            self.assertEqual(season_item.local_season_episode_count, 2)
            self.assertEqual(
                season_item.provider_metadata_status,
                ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value,
            )
            # Only one of two episodes watched — must not complete yet.
            self.assertEqual(season.status, Status.IN_PROGRESS.value)

            processor._handle_tv_episode(
                "96316",
                5,
                2,
                self._rag_payload(5, 2),
                self.user,
            )

        season.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_local_only_season_without_episode_count_stays_in_progress(
        self,
        mock_tv_with_seasons,
        _mock_find,
        _mock_tmdb_search,
    ):
        """Without an authoritative count, history is kept but nothing completes."""
        mock_tv_with_seasons.return_value = {
            "title": "Rent-a-Girlfriend",
            "image": "",
            "tvdb_id": "371233",
            "synopsis": "",
            "external_links": {},
            "related": {"seasons": [{"season_number": 4, "episode_count": 12}]},
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "96316",
            5,
            12,
            self._rag_payload(5, 12),
            self.user,
        )

        season = Season.objects.get(
            item__media_id="96316",
            item__season_number=5,
            user=self.user,
        )
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="96316",
                item__season_number=5,
                item__episode_number=12,
            ).exists(),
        )
        self.assertIsNone(season.item.local_season_episode_count)
        self.assertEqual(
            season.item.provider_metadata_status,
            ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value,
        )
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        self.assertEqual(season.related_tv.status, Status.IN_PROGRESS.value)

    def test_duplicate_scrobble_does_not_reopen_completed_season(self):
        """A re-delivered final scrobble must not undo season/show completion."""
        self.user.anime_enabled = False
        processor = PlexWebhookProcessor()

        def payload(episode_number):
            return {
                "event": "media.scrobble",
                "Metadata": {
                    "type": "episode",
                    "grandparentTitle": "Friends",
                    "parentTitle": "Season 1",
                    "index": episode_number,
                    "parentIndex": 1,
                    "duration": 1440000,
                },
            }

        for episode_number in (1, 2):
            processor._handle_tv_episode(
                "1668",
                1,
                episode_number,
                payload(episode_number),
                self.user,
            )

        season = Season.objects.get(
            item__media_id="1668",
            item__season_number=1,
            user=self.user,
        )
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(season.related_tv.status, Status.COMPLETED.value)

        processor._handle_tv_episode(
            "1668",
            1,
            2,
            payload(2),
            self.user,
        )

        season.refresh_from_db()
        self.assertEqual(season.status, Status.COMPLETED.value)
        self.assertEqual(season.related_tv.status, Status.COMPLETED.value)
        self.assertEqual(
            Episode.objects.filter(
                related_season=season,
                item__episode_number=2,
            ).count(),
            1,
        )

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_missing_non_special_season_persists_local_only_flag(
        self,
        mock_tv_with_seasons,
        _mock_find,
        _mock_tmdb_search,
    ):
        """Unresolved missing seasons should stay visible but flagged as local-only."""
        mock_tv_with_seasons.return_value = {
            "title": "MasterChef USA",
            "image": "",
            "tvdb_id": "wrong-tvdb",
            "synopsis": "Wrong show metadata.",
            "external_links": {},
            "related": {"seasons": [{"season_number": 15}]},
        }

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "MasterChef",
                "parentTitle": "Season 16",
                "title": "Auditions: Europe (1)",
                "summary": "Fallback episode metadata.",
                "duration": 2520000,
                "originallyAvailableAt": "2026-04-15",
                "index": 1,
                "parentIndex": 16,
                "Guid": [
                    {"id": "imdb://tt1234567"},
                    {"id": "tmdb://203934"},
                    {"id": "tvdb://397849"},
                ],
            },
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "203934",
            16,
            1,
            payload,
            self.user,
        )

        season_item = Item.objects.get(
            media_id="203934",
            media_type=MediaTypes.SEASON.value,
            season_number=16,
        )
        self.assertEqual(
            season_item.provider_metadata_status,
            ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value,
        )

    @patch("app.providers.tmdb.tv_with_seasons")
    def test_provider_backed_season_webhook_clears_local_only_flag(
        self,
        mock_tv_with_seasons,
    ):
        """A later provider-backed season fetch should clear the local-only flag."""
        tv_item = Item.objects.create(
            media_id="203934",
            source="tmdb",
            media_type=MediaTypes.TV.value,
            title="MasterChef USA",
            image="",
        )
        related_tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="203934",
            source="tmdb",
            media_type=MediaTypes.SEASON.value,
            season_number=16,
            title="MasterChef USA",
            image="",
            provider_metadata_status=(
                ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value
            ),
        )
        Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=related_tv,
            status=Status.IN_PROGRESS.value,
        )
        mock_tv_with_seasons.return_value = {
            "title": "MasterChef USA",
            "image": "",
            "tvdb_id": "397849",
            "synopsis": "Recovered show metadata.",
            "external_links": {},
            "related": {"seasons": [{"season_number": 16}]},
            "season/16": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 42}],
            },
        }
        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "MasterChef USA",
                "parentTitle": "Season 16",
                "title": "Auditions: Europe (1)",
                "duration": 2520000,
                "originallyAvailableAt": "2026-04-15",
                "index": 1,
                "parentIndex": 16,
                "Guid": [
                    {"id": "imdb://tt1234567"},
                    {"id": "tmdb://203934"},
                    {"id": "tvdb://397849"},
                ],
            },
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "203934",
            16,
            1,
            payload,
            self.user,
        )

        season_item.refresh_from_db()
        self.assertEqual(season_item.provider_metadata_status, "")

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_genesis_uses_tvdb_when_preferred(
        self,
        mock_tmdb_tv_with_seasons,
        mock_tvdb_tv_with_seasons,
    ):
        """A never-before-tracked show is genesis'd via TVDB when preferred (#387)."""
        self.user.tv_metadata_source_default = Sources.TVDB.value
        self.user.save()

        mock_tmdb_tv_with_seasons.return_value = {
            "media_id": "555001",
            "title": "Genesis Test Show",
            "image": "",
            "tvdb_id": "555002",
            "season/1": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 45}],
            },
        }
        mock_tvdb_tv_with_seasons.return_value = {
            "media_id": "555002",
            "title": "Genesis Test Show",
            "image": "",
            "season/1": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 45}],
            },
        }

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Genesis Test Show",
                "title": "Pilot",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {"id": "tmdb://555001"},
                    {"id": "tvdb://555002"},
                ],
            },
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "555001",
            1,
            1,
            payload,
            self.user,
        )

        item = Item.objects.get(
            media_type=MediaTypes.TV.value,
            title="Genesis Test Show",
        )
        self.assertEqual(item.source, Sources.TVDB.value)
        self.assertEqual(item.media_id, "555002")

        season_item = Item.objects.get(
            media_type=MediaTypes.SEASON.value,
            media_id="555002",
        )
        self.assertEqual(season_item.source, Sources.TVDB.value)
        mock_tvdb_tv_with_seasons.assert_called_with("555002", [1])

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_on_tvdb_tracked_show_uses_tvdb_season_metadata(
        self,
        mock_tmdb_tv_with_seasons,
        mock_tvdb_tv_with_seasons,
    ):
        """A play on a TVDB-tracked show is matched with TVDB episode ids (#2522).

        The TVDB episode item already carries its TVDB episode id. TMDB names
        the same episode with a different id, so matching it with TMDB season
        metadata raised InvalidEpisodeCoordinateError and dropped the play.
        """
        tvdb_item = Item.objects.create(
            media_id="449390",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Adults",
            image="",
        )
        tv = TV.objects.create(
            item=tvdb_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        # TVDB genesis links the show's TMDB id, which this event resolves to.
        ItemProviderLink.objects.create(
            item=tvdb_item,
            provider=Sources.TMDB.value,
            provider_media_id="260458",
            provider_media_type=MediaTypes.TV.value,
        )
        season_item = Item.objects.create(
            media_id="449390",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Adults",
            image="",
        )
        Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="449390",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            library_media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=2,
            provider_episode_id="11073832",
            title="Adults",
            image="",
        )

        mock_tmdb_tv_with_seasons.return_value = {
            "media_id": "260458",
            "title": "Adults",
            "image": "",
            "tvdb_id": "449390",
            "season/1": {
                "image": "",
                "episodes": [
                    {"episode_number": 2, "id": 6114552, "name": "Spitroast"},
                ],
            },
        }
        mock_tvdb_tv_with_seasons.return_value = {
            "media_id": "449390",
            "title": "Adults",
            "image": "",
            "season/1": {
                "image": "",
                "episodes": [
                    {
                        "episode_number": 2,
                        "provider_episode_id": "11073832",
                        "name": "Spit Roast",
                    },
                ],
            },
        }

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Adults",
                "title": "Spit Roast",
                "index": 2,
                "parentIndex": 1,
                "Guid": [{"id": "tmdb://6114552"}, {"id": "tvdb://11073832"}],
            },
        }

        PlexWebhookProcessor()._handle_tv_episode(
            "260458",
            1,
            2,
            payload,
            self.user,
        )

        mock_tvdb_tv_with_seasons.assert_called_with("449390", [1])
        self.assertTrue(
            Episode.objects.filter(item=episode_item, related_season__user=self.user)
            .exists(),
        )
        self.assertFalse(
            Item.objects.filter(
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
            ).exists(),
        )

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_on_tvdb_tracked_show_keeps_tvdb_coordinates_after_tmdb_remap(
        self,
        mock_tmdb_tv_with_seasons,
        mock_tvdb_tv_with_seasons,
        mock_tmdb_find,
        _mock_tmdb_search,
    ):
        """A TVDB-tracked show keeps TVDB S2E9 even when TMDB remaps it to S1E21 (#2791)."""
        tvdb_item = Item.objects.create(
            media_id="453694",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="A Wild Last Boss Appeared!",
            image="",
        )
        TV.objects.create(
            item=tvdb_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        ItemProviderLink.objects.create(
            item=tvdb_item,
            provider=Sources.TMDB.value,
            provider_media_id="280042",
            provider_media_type=MediaTypes.TV.value,
        )

        def fake_tmdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "280042",
                "title": "A Wild Last Boss Appeared!",
                "image": "",
                "tvdb_id": "453694",
                "related": {
                    "seasons": [{"season_number": 1, "episode_count": 24}],
                },
            }
            if 1 in season_numbers:
                metadata["season/1"] = self._season_payload(24)
            return metadata

        def fake_tvdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "453694",
                "title": "A Wild Last Boss Appeared!",
                "image": "",
            }
            for num in season_numbers:
                if num in (1, 2):
                    metadata[f"season/{num}"] = {
                        "image": "",
                        "episodes": [
                            {
                                "episode_number": ep,
                                "provider_episode_id": f"453694-{num}-{ep}",
                                "name": f"S{num}E{ep}",
                            }
                            for ep in range(1, 13)
                        ],
                    }
            return metadata

        mock_tmdb_tv_with_seasons.side_effect = fake_tmdb_tv_with_seasons
        mock_tvdb_tv_with_seasons.side_effect = fake_tvdb_tv_with_seasons
        mock_tmdb_find.return_value = {
            "tv_episode_results": [
                {"show_id": 280042, "season_number": 1, "episode_number": 21},
            ],
            "tv_results": [],
        }

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "A Wild Last Boss Appeared!",
                "title": "The Vampire Princess, Benetnasch Appeared!",
                "index": 9,
                "parentIndex": 2,
                "Guid": [
                    {"id": "tmdb://9990021"},
                    {"id": "tvdb://4536940209"},
                ],
            },
        }

        episode_item = PlexWebhookProcessor()._handle_tv_episode(
            "280042",
            2,
            9,
            payload,
            self.user,
            library_media_type=MediaTypes.ANIME.value,
        )

        self.assertIsNotNone(episode_item)
        self.assertEqual(episode_item.source, Sources.TVDB.value)
        self.assertEqual(episode_item.media_id, "453694")
        self.assertEqual(episode_item.season_number, 2)
        self.assertEqual(episode_item.episode_number, 9)
        mock_tvdb_tv_with_seasons.assert_called_once_with("453694", [2])
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="453694",
                item__source=Sources.TVDB.value,
                item__season_number=2,
                item__episode_number=9,
                related_season__user=self.user,
            ).exists(),
        )
        self.assertFalse(
            Episode.objects.filter(
                item__season_number=1,
                item__episode_number=21,
                related_season__user=self.user,
            ).exists(),
        )

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch(
        "integrations.webhooks.anime_mappings.fetch_mapping_data",
        return_value={
            "tvdb_show:453694:s2": {"tmdb_show:280042:s1": {"1-12": "13-24"}},
        },
    )
    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tmdb.tv_with_seasons")
    @patch.object(
        PlexWebhookProcessor,
        "_find_tv_media_id",
        return_value=("280042", None, None),
    )
    def test_tv_episode_on_tvdb_tracked_show_keeps_tvdb_coordinates_after_anibridge_translation(
        self,
        _mock_find_tv_media_id,
        mock_tmdb_tv_with_seasons,
        mock_tvdb_tv_with_seasons,
        _mock_mapping_data,
    ):
        """AniBridge TVDB->TMDB translation in _process_tv must not break TVDB-tracked shows."""
        self.user.anime_enabled = True
        self.user.save(update_fields=["anime_enabled"])

        tvdb_item = Item.objects.create(
            media_id="453694",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="A Wild Last Boss Appeared!",
            image="",
        )
        TV.objects.create(
            item=tvdb_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        ItemProviderLink.objects.create(
            item=tvdb_item,
            provider=Sources.TMDB.value,
            provider_media_id="280042",
            provider_media_type=MediaTypes.TV.value,
        )

        def fake_tmdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "280042",
                "title": "A Wild Last Boss Appeared!",
                "image": "",
                "tvdb_id": "453694",
                "related": {
                    "seasons": [{"season_number": 1, "episode_count": 24}],
                },
            }
            if 1 in season_numbers:
                metadata["season/1"] = self._season_payload(24)
            return metadata

        def fake_tvdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "453694",
                "title": "A Wild Last Boss Appeared!",
                "image": "",
            }
            for num in season_numbers:
                if num in (1, 2):
                    metadata[f"season/{num}"] = {
                        "image": "",
                        "episodes": [
                            {
                                "episode_number": ep,
                                "provider_episode_id": f"453694-{num}-{ep}",
                                "name": f"S{num}E{ep}",
                            }
                            for ep in range(1, 13)
                        ],
                    }
            return metadata

        mock_tmdb_tv_with_seasons.side_effect = fake_tmdb_tv_with_seasons
        mock_tvdb_tv_with_seasons.side_effect = fake_tvdb_tv_with_seasons

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "A Wild Last Boss Appeared!",
                "title": "The Goddess' Pawn Appeared!",
                "index": 10,
                "parentIndex": 2,
                "Guid": [
                    {"id": "tmdb://9990022"},
                    {"id": "tvdb://4536940210"},
                ],
            },
        }

        ids = {"tmdb_id": "9990022", "tvdb_id": "4536940210", "imdb_id": None}
        episode_item = PlexWebhookProcessor()._process_tv(
            payload,
            self.user,
            ids,
            2,
            10,
        )

        self.assertIsNotNone(episode_item)
        self.assertEqual(episode_item.source, Sources.TVDB.value)
        self.assertEqual(episode_item.media_id, "453694")
        self.assertEqual(episode_item.season_number, 2)
        self.assertEqual(episode_item.episode_number, 10)
        mock_tvdb_tv_with_seasons.assert_called_once_with("453694", [2])
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="453694",
                item__source=Sources.TVDB.value,
                item__season_number=2,
                item__episode_number=10,
                related_season__user=self.user,
            ).exists(),
        )

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_genesis_on_tvdb_keeps_tvdb_coordinates_after_tmdb_remap(
        self,
        mock_tmdb_tv_with_seasons,
        mock_tvdb_tv_with_seasons,
        mock_tmdb_find,
        _mock_tmdb_search,
    ):
        """TVDB genesis keeps pre-remap TVDB coordinates when TMDB merges seasons."""
        self.user.tv_metadata_source_default = Sources.TVDB.value
        self.user.save(update_fields=["tv_metadata_source_default"])

        def fake_tmdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "280042",
                "title": "A Wild Last Boss Appeared!",
                "image": "",
                "tvdb_id": "453694",
                "related": {
                    "seasons": [{"season_number": 1, "episode_count": 24}],
                },
            }
            if 1 in season_numbers:
                metadata["season/1"] = self._season_payload(24)
            return metadata

        def fake_tvdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "453694",
                "title": "A Wild Last Boss Appeared!",
                "image": "",
            }
            for num in season_numbers:
                if num in (1, 2):
                    metadata[f"season/{num}"] = {
                        "image": "",
                        "episodes": [
                            {
                                "episode_number": ep,
                                "provider_episode_id": f"453694-{num}-{ep}",
                                "name": f"S{num}E{ep}",
                            }
                            for ep in range(1, 13)
                        ],
                    }
            return metadata

        mock_tmdb_tv_with_seasons.side_effect = fake_tmdb_tv_with_seasons
        mock_tvdb_tv_with_seasons.side_effect = fake_tvdb_tv_with_seasons
        mock_tmdb_find.return_value = {
            "tv_episode_results": [
                {"show_id": 280042, "season_number": 1, "episode_number": 21},
            ],
            "tv_results": [],
        }

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "A Wild Last Boss Appeared!",
                "title": "The Vampire Princess, Benetnasch Appeared!",
                "index": 9,
                "parentIndex": 2,
                "Guid": [{"id": "tvdb://4536940209"}],
            },
        }

        episode_item = PlexWebhookProcessor()._handle_tv_episode(
            "280042",
            2,
            9,
            payload,
            self.user,
        )

        self.assertIsNotNone(episode_item)
        self.assertEqual(episode_item.source, Sources.TVDB.value)
        self.assertEqual(episode_item.media_id, "453694")
        self.assertEqual(episode_item.season_number, 2)
        self.assertEqual(episode_item.episode_number, 9)
        mock_tvdb_tv_with_seasons.assert_called_once_with("453694", [2])

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch(
        "integrations.webhooks.anime_mappings.fetch_mapping_data",
        return_value={
            "tvdb_show:453695:s1": {"tmdb_show:280043:s2": {"13-24": "1-12"}},
        },
    )
    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_on_tvdb_tracked_show_uses_remapped_coordinates_when_tvdb_matches_remap(
        self,
        mock_tmdb_tv_with_seasons,
        mock_tvdb_tv_with_seasons,
        _mock_tmdb_search,
        _mock_mapping_data,
    ):
        """When TVDB lacks the pre-remap episode but carries the remapped one, use the remap."""
        self.user.anime_enabled = True
        self.user.save(update_fields=["anime_enabled"])
        tvdb_item = Item.objects.create(
            media_id="453695",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Split Match Show",
            image="",
        )
        TV.objects.create(
            item=tvdb_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        ItemProviderLink.objects.create(
            item=tvdb_item,
            provider=Sources.TMDB.value,
            provider_media_id="280043",
            provider_media_type=MediaTypes.TV.value,
        )

        def fake_tmdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "280043",
                "title": "Split Match Show",
                "image": "",
                "tvdb_id": "453695",
                "related": {
                    "seasons": [
                        {"season_number": 1, "episode_count": 12},
                        {"season_number": 2, "episode_count": 12},
                    ],
                },
            }
            for num in season_numbers:
                if num in (1, 2):
                    metadata[f"season/{num}"] = self._season_payload(12)
            return metadata

        def fake_tvdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "453695",
                "title": "Split Match Show",
                "image": "",
            }
            for num in season_numbers:
                if num in (1, 2):
                    metadata[f"season/{num}"] = {
                        "image": "",
                        "episodes": [
                            {
                                "episode_number": ep,
                                "provider_episode_id": f"453695-{num}-{ep}",
                                "name": f"S{num}E{ep}",
                            }
                            for ep in range(1, 13)
                        ],
                    }
            return metadata

        mock_tmdb_tv_with_seasons.side_effect = fake_tmdb_tv_with_seasons
        mock_tvdb_tv_with_seasons.side_effect = fake_tvdb_tv_with_seasons

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Split Match Show",
                "title": "Episode 21",
                "index": 21,
                "parentIndex": 1,
                "Guid": [{"id": "tvdb://4536950209"}],
            },
        }

        episode_item = PlexWebhookProcessor()._handle_tv_episode(
            "280043",
            1,
            21,
            payload,
            self.user,
        )

        self.assertIsNotNone(episode_item)
        self.assertEqual(episode_item.source, Sources.TVDB.value)
        self.assertEqual(episode_item.media_id, "453695")
        self.assertEqual(episode_item.season_number, 2)
        self.assertEqual(episode_item.episode_number, 9)

    @override_settings(TVDB_API_KEY="")
    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_on_tvdb_tracked_show_keeps_tmdb_remap_when_tvdb_disabled(
        self,
        mock_tmdb_tv_with_seasons,
        mock_tmdb_find,
        _mock_tmdb_search,
    ):
        """Without TVDB configured, an existing TVDB item still falls back to TMDB's remapped episode."""
        tvdb_item = Item.objects.create(
            media_id="453694",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="A Wild Last Boss Appeared!",
            image="",
        )
        TV.objects.create(
            item=tvdb_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        ItemProviderLink.objects.create(
            item=tvdb_item,
            provider=Sources.TMDB.value,
            provider_media_id="280042",
            provider_media_type=MediaTypes.TV.value,
        )

        def fake_tmdb_tv_with_seasons(_media_id, season_numbers):
            metadata = {
                "media_id": "280042",
                "title": "A Wild Last Boss Appeared!",
                "image": "",
                "tvdb_id": "453694",
                "related": {
                    "seasons": [{"season_number": 1, "episode_count": 24}],
                },
            }
            if 1 in season_numbers:
                metadata["season/1"] = self._season_payload(24)
            return metadata

        mock_tmdb_tv_with_seasons.side_effect = fake_tmdb_tv_with_seasons
        mock_tmdb_find.return_value = {
            "tv_episode_results": [
                {"show_id": 280042, "season_number": 1, "episode_number": 21},
            ],
            "tv_results": [],
        }

        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "A Wild Last Boss Appeared!",
                "title": "The Vampire Princess, Benetnasch Appeared!",
                "index": 9,
                "parentIndex": 2,
                "Guid": [{"id": "tvdb://4536940209"}],
            },
        }

        episode_item = PlexWebhookProcessor()._handle_tv_episode(
            "280042",
            2,
            9,
            payload,
            self.user,
            library_media_type=MediaTypes.ANIME.value,
        )

        self.assertIsNotNone(episode_item)
        self.assertEqual(episode_item.season_number, 1)
        self.assertEqual(episode_item.episode_number, 21)

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_tmdb_episode_id_falls_back_to_find_lookup(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
    ):
        """Episode-level TMDB IDs should recover via TVDB/IMDB find lookup."""

        def fake_tv_with_seasons(media_id, season_numbers):
            if str(media_id) == "1515183":
                raise Exception("TMDB 404")
            if str(media_id) == "73586":
                return {
                    "tvdb_id": "361315",
                    "title": "Yellowstone",
                    "image": "",
                    "season/1": {
                        "image": "",
                        "episodes": [{"episode_number": 4, "runtime": 42}],
                    },
                    "related": {"seasons": [{"season_number": 1}]},
                }
            raise AssertionError(f"Unexpected TMDB ID requested: {media_id}")

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons

        def fake_find(external_id, external_source):
            if external_source in {"tvdb_id", "imdb_id"}:
                return {
                    "tv_episode_results": [
                        {
                            "show_id": 73586,
                            "season_number": 1,
                            "episode_number": 4,
                        },
                    ],
                    "tv_results": [],
                }
            raise AssertionError(
                f"Unexpected find lookup: {external_source}={external_id}",
            )

        mock_find.side_effect = fake_find

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Yellowstone (2018)",
                "title": "The Long Black Train",
                "index": 4,
                "parentIndex": 1,
                "Guid": [
                    {"id": "imdb://tt8075162"},
                    {"id": "tmdb://1515183"},
                    {"id": "tvdb://6725919"},
                ],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        episode = Episode.objects.get(
            item__media_id="73586",
            item__season_number=1,
            item__episode_number=4,
        )
        self.assertIsNotNone(episode.end_date)

        # TVDB-first resolution skips the episode-level tmdb://1515183 and resolves
        # the show ID directly via TVDB: fake_find returns show_id=73586 for tvdb_id.
        self.assertEqual(str(mock_tv_with_seasons.call_args_list[0].args[0]), "73586")
        mock_find.assert_called()
        mock_tmdb_search.assert_not_called()

    @patch("app.providers.tmdb.search")
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_falls_back_to_title_search_when_find_returns_empty(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
    ):
        """A scrobble should still create history when TVDB/IMDB find lookups return
        no results but title search resolves the show.

        Regression test for issue #301: the show correctly appeared in "Now
        Playing" (which already used title-search fallback for the live
        playback card) but never landed in History because
        `BaseWebhookProcessor._process_tv` looked up the TMDB ID without
        enabling title-search fallback, and bailed out before ever reaching
        `tv_with_seasons`.
        """
        mock_tmdb_search.return_value = {
            "results": [{"media_id": 88396, "title": "The Way Home"}],
        }
        mock_tv_with_seasons.return_value = {
            "tvdb_id": "10965383",
            "title": "The Way Home",
            "image": "",
            "season/3": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 42}],
            },
            "related": {"seasons": [{"season_number": 3}]},
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "The Way Home",
                "title": "New Beginnings",
                "index": 1,
                "parentIndex": 3,
                "Guid": [
                    {"id": "imdb://tt42819447"},
                    {"id": "tvdb://10965383"},
                ],
            },
        }

        with patch("app.providers.tvdb.enabled", return_value=False):
            response = self.client.post(
                self.url,
                data={"payload": json.dumps(payload)},
                format="multipart",
            )

        self.assertEqual(response.status_code, 200)

        episode = Episode.objects.get(
            item__media_id="88396",
            item__season_number=3,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode.end_date)
        mock_tmdb_search.assert_called()
        self.assertEqual(str(mock_tv_with_seasons.call_args_list[0].args[0]), "88396")

    @patch("app.providers.tmdb.search")
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_title_search_ignores_episode_year(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
    ):
        """The title-search fallback must not be constrained by the
        episode's own air year: a recently-aired episode of a multi-season
        show would never match the show's (earlier) first-air year.

        Regression test for issue #1239: Plex episode payloads never carry a
        grandparent year, so the fallback fell through to the episode's own
        `originallyAvailableAt`/`year` and searched for a show whose
        first-air year equalled the episode's air year, which never matches
        a show past its first season.
        """
        mock_tmdb_search.return_value = {
            "results": [
                {
                    "media_id": 108255,
                    "title": "All Creatures Great & Small",
                    "year": "2020",
                },
            ],
        }
        mock_tv_with_seasons.return_value = {
            "tvdb_id": "11969114",
            "title": "All Creatures Great & Small",
            "image": "",
            "season/7": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 46}],
            },
            "related": {"seasons": [{"season_number": 7}]},
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "All Creatures Great & Small",
                "title": "Back to School",
                "index": 1,
                "parentIndex": 7,
                "year": 2026,
                "originallyAvailableAt": "2026-09-17",
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        episode = Episode.objects.get(
            item__media_id="108255",
            item__season_number=7,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode.end_date)
        self.assertEqual(
            str(mock_tv_with_seasons.call_args_list[0].args[0]),
            "108255",
        )

    GAME_CHANGER_RESULTS = {
        "results": [
            {"media_id": 129412, "title": "Game Changer", "year": "2019"},
            {"media_id": 116823, "title": "Game Changer", "year": "2021"},
            {"media_id": 322147, "title": "Game Changer", "year": "2026"},
        ],
    }
    GAME_CHANGER_PAYLOAD = {
        "event": "media.scrobble",
        "Account": {"title": "testuser"},
        "Metadata": {
            "librarySectionType": "show",
            "type": "episode",
            "ratingKey": "5010",
            "grandparentRatingKey": "5000",
            "grandparentTitle": "Game Changer",
            "parentIndex": 8,
            "index": 10,
            "year": 2026,
            "originallyAvailableAt": "2026-09-21",
            "Guid": [{"id": "tmdb://7171350"}, {"id": "tvdb://11850032"}],
        },
    }

    @staticmethod
    def _game_changer_metadata(_media_id, _season_numbers):
        return {
            "title": "Game Changer",
            "image": "",
            "season/8": {
                "image": "",
                "episodes": [{"episode_number": 10, "runtime": 30}],
            },
            "related": {"seasons": [{"season_number": 8}]},
        }

    @staticmethod
    def _shows_with_seasons(season_counts):
        def fake_tv(media_id, language=None):
            count = season_counts[str(media_id)]
            return {
                "title": "Game Changer",
                "related": {
                    "seasons": [{"season_number": n} for n in range(1, count + 1)],
                },
            }

        return fake_tv

    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tvdb.series_tmdb_id", return_value="129412")
    @patch(
        "app.providers.tvdb.episode_by_id",
        return_value={"series_id": 1, "season_number": 8, "episode_number": 10},
    )
    @patch("app.providers.tvdb.enabled", return_value=True)
    @patch("app.providers.tmdb.search")
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_title_search_never_picks_show_by_episode_year(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
        _mock_tvdb_enabled,
        _mock_episode_by_id,
        _mock_series_tmdb_id,
        mock_tv,
    ):
        """A tie the title cannot break goes to review, never to the show
        that premiered the year the episode aired (issue #1279).
        """
        mock_tmdb_search.return_value = self.GAME_CHANGER_RESULTS
        # Two candidates have a season 8, so the season cannot break the tie.
        mock_tv.side_effect = self._shows_with_seasons(
            {"129412": 8, "116823": 8, "322147": 1},
        )

        def fake_tv_with_seasons(media_id, season_numbers):
            if str(media_id) == "129412":
                # A definitive failure for the TVDB-resolved show sends the
                # webhook to its title fallback.
                msg = "unusable show metadata"
                raise ValueError(msg)
            return self._game_changer_metadata(media_id, season_numbers)

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons

        response = self._post_payload(self.GAME_CHANGER_PAYLOAD)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Episode.objects.exists())
        self.assertFalse(Item.objects.filter(media_id="322147").exists())
        show_reference = ExternalReference.objects.get(
            external_identity="5000",
            media_type=MediaTypes.TV.value,
        )
        self.assertIsNone(show_reference.matched_item)
        self.assertEqual(
            show_reference.review_status,
            ExternalReferenceReviewStatus.NEEDS_REVIEW.value,
        )

    @patch("app.providers.tmdb.search")
    @patch("app.providers.tvdb.series_tmdb_id", return_value="129412")
    @patch(
        "app.providers.tvdb.episode_by_id",
        return_value={"series_id": 1, "season_number": 8, "episode_number": 10},
    )
    @patch("app.providers.tvdb.enabled", return_value=True)
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_transient_tmdb_error_retries_instead_of_guessing(
        self,
        mock_tv_with_seasons,
        _mock_find,
        _mock_tvdb_enabled,
        _mock_episode_by_id,
        _mock_series_tmdb_id,
        _mock_tmdb_search,
    ):
        """A TMDB blip on the ID-resolved show must surface to the task's
        retry, not fall through to a title guess (issue #1279).
        """
        response = requests.Response()
        response.status_code = 503
        blip = ProviderAPIError(
            Sources.TMDB.value,
            requests.exceptions.HTTPError(response=response),
        )
        mock_tv_with_seasons.side_effect = blip

        with self.assertRaises(ProviderAPIError):
            PlexWebhookProcessor().process_payload(
                self.GAME_CHANGER_PAYLOAD,
                self.user,
            )
        self.assertFalse(Episode.objects.exists())
        self.assertEqual(
            {str(call.args[0]) for call in mock_tv_with_seasons.call_args_list},
            {"129412"},
        )

        mock_tv_with_seasons.side_effect = self._game_changer_metadata
        PlexWebhookProcessor().process_payload(self.GAME_CHANGER_PAYLOAD, self.user)

        self.assertTrue(
            Episode.objects.filter(
                item__media_id="129412",
                item__season_number=8,
                item__episode_number=10,
            ).exists(),
        )

    @patch("app.providers.tvdb.tv", return_value={})
    @patch("app.providers.tmdb.search")
    @patch("app.providers.tmdb.set_tvdb_id_override")
    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tvdb.series_tmdb_id", return_value="11235")
    @patch(
        "app.providers.tvdb.episode_by_id",
        return_value={"series_id": 76906, "season_number": 2, "episode_number": 25},
    )
    @patch("app.providers.tvdb.enabled", return_value=True)
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": [{"id": 37119}]},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_tvdb_id_never_resolves_as_a_series_id(
        self,
        mock_tv_with_seasons,
        _mock_find,
        _mock_tvdb_enabled,
        _mock_episode_by_id,
        _mock_series_tmdb_id,
        mock_tv,
        mock_set_tvdb_override,
        mock_tmdb_search,
        _mock_tvdb_tv,
    ):
        """A modern-agent episode tvdb:// id is an episode, even when TMDB's
        find returns the series that shares the number. TVDB episode 220181 is
        Medabots S3E25 in TVDB order and also the series id of Norwegian Cozy;
        the fixture keeps TMDB's S2E25 so the TVDB-order remap stays out of it.
        """
        mock_tv_with_seasons.return_value = {
            "title": "Medabots",
            "image": "",
            "tvdb_id": "76906",
            "season/2": {
                "image": "",
                "episodes": [{"episode_number": 25, "runtime": 24}],
            },
            "related": {"seasons": [{"season_number": 1}, {"season_number": 2}]},
        }
        mock_tv.return_value = mock_tv_with_seasons.return_value
        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "librarySectionType": "show",
                "type": "episode",
                "ratingKey": "159953",
                "grandparentRatingKey": "159900",
                "grandparentTitle": "Medabots",
                "title": "I, Kilobot",
                "parentIndex": 2,
                "index": 25,
                "Guid": [{"id": "tvdb://220181"}],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Item.objects.filter(media_id="37119").exists())
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="11235",
                item__season_number=2,
                item__episode_number=25,
            ).exists(),
        )
        mock_set_tvdb_override.assert_not_called()
        mock_tmdb_search.assert_not_called()

        # Ratings, live playback and the importer resolve through the same
        # extracted ids, so the shared lookup must refuse the series hit too.
        ids = PlexWebhookProcessor()._extract_external_ids(payload)
        self.assertTrue(ids["tvdb_is_episode"])
        self.assertEqual(
            PlexWebhookProcessor()._find_tv_media_id(ids)[0],
            "11235",
        )

    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tmdb.search")
    def test_episode_only_tmdb_guid_resolves_same_title_show_by_season(
        self,
        mock_tmdb_search,
        mock_tv,
    ):
        """A new episode carries only an episode-level tmdb:// GUID (#1602).

        The id is discarded as non-show, so resolution falls to the title
        search, which must pass the played season (parentIndex, not the
        episode index) to break a tie between same-title shows.
        """
        mock_tmdb_search.return_value = {
            "results": [
                {"media_id": 34634, "title": "Gold Rush", "year": "2010"},
                {"media_id": 10220, "title": "Gold Rush", "year": ""},
            ],
        }
        mock_tv.side_effect = self._shows_with_seasons({"34634": 17, "10220": 1})
        payload = {
            "event": "media.scrobble",
            "Metadata": {
                "librarySectionType": "show",
                "type": "episode",
                "grandparentTitle": "Gold Rush",
                "parentIndex": 17,
                "index": 1,
                "title": "The Most Gold Wins",
                "year": 2026,
                "originallyAvailableAt": "2026-10-02",
                "Guid": [{"id": "tmdb://7772514"}],
            },
        }

        ids = PlexWebhookProcessor().resolve_external_ids(payload)

        self.assertEqual(ids.get("tmdb_id"), "34634")

    TRAITORS_RESULTS = {
        "results": [
            {"media_id": 215943, "title": "The Traitors", "origin_country": ["US"]},
            {"media_id": 155474, "title": "The Traitors", "origin_country": ["BE"]},
            {"media_id": 215307, "title": "The Traitors", "origin_country": ["GB"]},
            {"media_id": 212457, "title": "The Traitors", "origin_country": ["AU"]},
            {"media_id": 233197, "title": "The Traitors", "origin_country": ["DE"]},
            {"media_id": 271489, "title": "The Traitors", "origin_country": []},
        ],
    }

    @staticmethod
    def _traitors_payload(series_title):
        return {
            "event": "media.scrobble",
            "Metadata": {
                "librarySectionType": "show",
                "type": "episode",
                "grandparentTitle": series_title,
                "parentIndex": 5,
                "index": 9,
                "title": "Playing Chess",
                "year": 2026,
                "Guid": [{"id": "tmdb://7841793"}],
            },
        }

    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tmdb.search")
    def test_country_qualifier_in_series_title_selects_origin_country(
        self,
        mock_tmdb_search,
        mock_tv,
    ):
        """"The Traitors (US)" is searched bare and kept to US shows (#2131)."""
        mock_tmdb_search.return_value = self.TRAITORS_RESULTS
        mock_tv.side_effect = self._shows_with_seasons(
            {"215943": 6, "155474": 5, "271489": 2},
        )

        ids = PlexWebhookProcessor().resolve_external_ids(
            self._traitors_payload("The Traitors (US)"),
        )

        self.assertEqual(ids.get("tmdb_id"), "215943")
        self.assertEqual(mock_tmdb_search.call_args.args[1], "The Traitors")

    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tmdb.search")
    def test_uk_qualifier_maps_to_gb_origin_country(
        self,
        mock_tmdb_search,
        mock_tv,
    ):
        """Plex writes "UK"; TMDB lists the show's origin country as "GB"."""
        mock_tmdb_search.return_value = self.TRAITORS_RESULTS
        mock_tv.side_effect = self._shows_with_seasons(
            {"215307": 5, "271489": 2},
        )

        ids = PlexWebhookProcessor().resolve_external_ids(
            self._traitors_payload("The Traitors (UK)"),
        )

        self.assertEqual(ids.get("tmdb_id"), "215307")

    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tmdb.search")
    def test_country_qualifier_with_no_matching_show_is_not_guessed(
        self,
        mock_tmdb_search,
        mock_tv,
    ):
        """A qualifier no candidate carries must not fall back to another show."""
        mock_tmdb_search.return_value = {
            "results": [
                {"media_id": 1, "title": "The Traitors", "origin_country": ["US"]},
                {"media_id": 2, "title": "The Traitors", "origin_country": ["GB"]},
            ],
        }
        mock_tv.side_effect = self._shows_with_seasons({"1": 6, "2": 6})

        ids = PlexWebhookProcessor().resolve_external_ids(
            self._traitors_payload("The Traitors (NZ)"),
        )

        self.assertIsNone(ids.get("tmdb_id"))

    @patch("app.providers.tmdb.tv")
    @patch("app.providers.tvdb.enabled", return_value=False)
    @patch("app.providers.tmdb.search")
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_title_tie_broken_by_played_season(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
        _mock_tvdb_enabled,
        mock_tv,
    ):
        """Without TVDB, only one same-title show has the played season."""
        mock_tmdb_search.return_value = self.GAME_CHANGER_RESULTS
        mock_tv.side_effect = self._shows_with_seasons(
            {"129412": 8, "116823": 2, "322147": 1},
        )
        mock_tv_with_seasons.side_effect = self._game_changer_metadata

        response = self._post_payload(self.GAME_CHANGER_PAYLOAD)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="129412",
                item__season_number=8,
                item__episode_number=10,
            ).exists(),
        )
        self.assertFalse(Item.objects.filter(media_id="322147").exists())

    @patch("app.providers.tmdb.search")
    @patch(
        "app.providers.tmdb.find",
        return_value={"tv_episode_results": [], "tv_results": []},
    )
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_title_search_uses_year_suffix_in_series_title(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_tmdb_search,
    ):
        """Plex disambiguates remakes as "Title (YYYY)"; that year is the
        show's first-air year and picks the right same-title result.
        """
        mock_tmdb_search.return_value = {
            "results": [
                {
                    "media_id": 108255,
                    "title": "All Creatures Great & Small",
                    "year": "2020",
                },
                {
                    "media_id": 7406,
                    "title": "All Creatures Great and Small",
                    "year": "1978",
                },
            ],
        }
        mock_tv_with_seasons.return_value = {
            "title": "All Creatures Great & Small",
            "image": "",
            "season/7": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 46}],
            },
            "related": {"seasons": [{"season_number": 7}]},
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "All Creatures Great & Small (2020)",
                "title": "Back to School",
                "index": 1,
                "parentIndex": 7,
                "year": 2026,
                "originallyAvailableAt": "2026-09-17",
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Episode.objects.filter(
                item__media_id="108255",
                item__season_number=7,
                item__episode_number=1,
            ).exists(),
        )
        mock_tmdb_search.assert_called_with(
            MediaTypes.TV.value,
            "All Creatures Great & Small",
            page=1,
        )

    def test_series_year_ignores_episode_and_season_air_years(self):
        """Only show-level fields may constrain a title search (#1279)."""
        processor = PlexWebhookProcessor()

        def year_for(metadata):
            return processor._extract_series_year({"Metadata": metadata})

        self.assertIsNone(
            year_for({"type": "episode", "year": 2026, "originallyAvailableAt": "2026-09-21"}),
        )
        self.assertEqual(
            year_for(
                {
                    "type": "episode",
                    "year": 2026,
                    "grandparentOriginallyAvailableAt": "2019-05-17",
                },
            ),
            "2019",
        )
        self.assertIsNone(year_for({"type": "season", "year": 2026}))
        self.assertEqual(
            year_for({"type": "season", "year": 2026, "parentYear": 2019}),
            "2019",
        )
        self.assertEqual(year_for({"type": "show", "year": 2019}), "2019")

    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_tv_episode_tmdb_episode_id_collision_prefers_find_resolved_show(
        self,
        mock_tv_with_seasons,
        mock_find,
    ):
        """Episode-level TMDB IDs should not attach history to an unrelated valid show."""

        def fake_tv_with_seasons(media_id, season_numbers):
            if str(media_id) == "62085":
                return {
                    "tvdb_id": "999999",
                    "title": "Shades of Guilt",
                    "image": "",
                    "season/1": {
                        "image": "",
                        "episodes": [{"episode_number": 1, "runtime": 42}],
                    },
                    "related": {"seasons": [{"season_number": 1}]},
                }
            if str(media_id) == "1396":
                return {
                    "tvdb_id": "81189",
                    "title": "Breaking Bad",
                    "image": "",
                    "season/1": {
                        "image": "",
                        "episodes": [{"episode_number": 1, "runtime": 42}],
                    },
                    "related": {"seasons": [{"season_number": 1}]},
                }
            raise AssertionError(f"Unexpected TMDB ID requested: {media_id}")

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons

        def fake_find(external_id, external_source):
            if external_source in {"tvdb_id", "imdb_id"}:
                return {
                    "tv_episode_results": [
                        {
                            "show_id": 1396,
                            "season_number": 1,
                            "episode_number": 1,
                        },
                    ],
                    "tv_results": [],
                }
            raise AssertionError(
                f"Unexpected find lookup: {external_source}={external_id}",
            )

        mock_find.side_effect = fake_find

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Breaking Bad",
                "title": "Pilot",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {"id": "imdb://tt0959621"},
                    {"id": "tmdb://62085"},
                    {"id": "tvdb://349232"},
                ],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        episode = Episode.objects.get(
            item__media_id="1396",
            item__season_number=1,
            item__episode_number=1,
        )
        self.assertIsNotNone(episode.end_date)
        self.assertFalse(
            Episode.objects.filter(
                item__media_id="62085",
                item__season_number=1,
                item__episode_number=1,
            ).exists(),
        )
        # TVDB-first resolution: fake_find maps tvdb://349232 → show_id=1396 directly.
        # The collision TMDB ID 62085 is never attempted as a show lookup.
        self.assertEqual(str(mock_tv_with_seasons.call_args_list[0].args[0]), "1396")

    def test_movie_mark_played(self):
        """Test webhook handles movie mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "Guid": [
                    {
                        "id": "imdb://tt0133093",
                    },
                    {
                        "id": "tmdb://603",
                    },
                    {
                        "id": "tvdb://169",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify movie was created and marked as completed
        movie = Movie.objects.get(
            item__media_id="603",
            user=self.user,
        )
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)
        self.assertEqual(movie.entry_source, "plex")

    @patch("app.providers.tmdb.search")
    def test_movie_plex_guid_does_not_match_unrelated_title(self, mock_tmdb_search):
        """A plex:// movie GUID with no usable year filter must not blindly
        link to the top search result if its title doesn't match Plex's
        title — it should keep scanning for the actual title match instead
        (issue #510, e.g. Home Alone -> Home Sweet Home Alone).
        """
        mock_tmdb_search.return_value = {
            "results": [
                {"media_id": "654974", "title": "Home Sweet Home Alone"},
                {"media_id": "771", "title": "Home Alone"},
            ],
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "Home Alone",
                "guid": "plex://movie/66abff6b88824f5224a8b6db",
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="771", user=self.user)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertFalse(Item.objects.filter(media_id="654974").exists())

    def test_movie_rating_webhook_uses_plex_user_rating_scale(self):
        """Ratings from Plex userRating should stay on a 0-10 scale."""
        payload = {
            "event": "media.rate",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "userRating": 5,
                "Guid": [
                    {
                        "id": "tmdb://603",
                    },
                ],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.score, 5)

    def _post_movie_rating(self, rating, tmdb_id="603"):
        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "userRating": rating,
                "Guid": [{"id": f"tmdb://{tmdb_id}"}],
            },
        }
        return self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

    def _movie_item(self, tmdb_id="603"):
        return Item.objects.create(
            media_id=tmdb_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
            image="",
        )

    def _movie_play(self, item, status=Status.COMPLETED.value, **extra):
        return Movie.objects.create(
            item=item,
            user=self.user,
            status=status,
            progress=1 if status == Status.COMPLETED.value else 0,
            **extra,
        )

    def _scores(self, item):
        return {
            movie.pk: movie.score
            for movie in Movie.objects.filter(item=item, user=self.user)
        }

    def test_movie_rating_webhook_does_not_fail_on_a_rewatched_movie(self):
        """A movie with several plays keeps one Movie row per watch (#2464)."""
        item = self._movie_item()
        older = self._movie_play(item)
        newer = self._movie_play(item)

        response = self._post_movie_rating(8)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.filter(item=item, user=self.user).count(), 2)
        # Like the web UI and Jellyfin, rate the one preferred play: the newest
        # when all are completed.
        self.assertEqual(self._scores(item), {older.pk: None, newer.pk: 8})

    def test_movie_rating_webhook_prefers_an_unfinished_play(self):
        """An unfinished older play is rated before a newer completed one."""
        item = self._movie_item()
        unfinished = self._movie_play(item, status=Status.IN_PROGRESS.value)
        completed = self._movie_play(item)

        response = self._post_movie_rating(6)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._scores(item), {unfinished.pk: 6, completed.pk: None})

    def test_movie_rating_webhook_redelivery_adds_no_history_for_many_plays(self):
        """A redelivered rating must not add a history row to any play."""
        item = self._movie_item()
        plays = [self._movie_play(item) for _ in range(2)]

        self.assertEqual(self._post_movie_rating(8).status_code, 200)
        history_counts = [play.history.count() for play in plays]
        self.assertEqual(self._post_movie_rating(8).status_code, 200)

        self.assertEqual([play.history.count() for play in plays], history_counts)

    def test_movie_rating_removal_clears_the_rated_play(self):
        """Removing a rating leaves no score on any play of a rewatched movie."""
        item = self._movie_item()
        self._movie_play(item, status=Status.IN_PROGRESS.value)
        self._movie_play(item)

        self.assertEqual(self._post_movie_rating(8).status_code, 200)
        self.assertIn(8, self._scores(item).values())
        self.assertEqual(self._post_movie_rating(-1).status_code, 200)

        self.assertEqual(set(self._scores(item).values()), {None})

    def test_movie_rating_webhook_updates_a_single_play(self):
        """A movie with one play is still rated in place."""
        item = self._movie_item()
        play = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
            score=3,
        )

        response = self._post_movie_rating(9)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.filter(item=item, user=self.user).count(), 1)
        play.refresh_from_db()
        self.assertEqual(play.score, 9)

    def test_movie_rating_webhook_creates_one_play_when_none_exists(self):
        """A rating for an untracked movie creates a single completed play."""
        response = self._post_movie_rating(7)

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.get(item__media_id="603", user=self.user)
        self.assertEqual(movie.score, 7)
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    @patch("app.services.grouped_anime.classify_tv_metadata", return_value=None)
    def test_existing_tv_tracking_wins_over_flat_anime_mapping(
        self,
        _mock_classify,
    ):
        """A tracked TV row is canonical when a flat MAL mapping also exists."""
        tv_item = Item.objects.create(
            media_id="3946240",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Frieren: Beyond Journey's End",
            image="",
        )
        TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        flat_item = Item.objects.create(
            media_id="52991",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Frieren: Beyond Journey's End",
            image="",
        )
        flat_anime = Anime.objects.create(
            item=flat_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=3,
        )

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Frieren: Beyond Journey's End",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {"id": "imdb://tt23861604"},
                    {"id": "tmdb://3946240"},
                    {"id": "tvdb://9350138"},
                ],
            },
        }

        with patch("app.providers.tvdb.enabled", return_value=False):
            response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        flat_anime.refresh_from_db()
        self.assertEqual(flat_anime.progress, 3)
        episode = Episode.objects.get(
            item__media_id="3946240",
            item__season_number=1,
            item__episode_number=1,
        )
        self.assertEqual(episode.related_season.related_tv.item, tv_item)

    def _track_episode_play(self, tv_instance, *, score=None):
        """Give a tracked show a play of S1E1 in the show's library bucket."""
        show = tv_instance.item
        season = Season.objects.create(
            item=Item.objects.create(
                media_id=show.media_id,
                source=show.source,
                media_type=MediaTypes.SEASON.value,
                library_media_type=show.library_media_type,
                title=show.title,
                image="",
                season_number=1,
            ),
            user=self.user,
            related_tv=tv_instance,
            status=Status.IN_PROGRESS.value,
        )
        with patch(
            "app.providers.services.get_media_metadata",
            return_value={"season/1": {"episodes": [{}, {}]}},
        ):
            return Episode.objects.create(
                item=Item.objects.create(
                    media_id=show.media_id,
                    source=show.source,
                    media_type=MediaTypes.EPISODE.value,
                    library_media_type=show.library_media_type,
                    title=f"{show.title} S1E1",
                    image="",
                    season_number=1,
                    episode_number=1,
                ),
                related_season=season,
                end_date=timezone.now(),
                score=score,
            )

    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv")
    def test_tv_rating_resolves_episode_ids_and_reuses_tracked_item(
        self,
        mock_tv,
        mock_find,
    ):
        """An episode rating resolves the show, then rates only the episode."""
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 3946240,
                    "season_number": 1,
                    "episode_number": 1,
                },
            ],
            "tv_results": [],
        }
        mock_tv.return_value = {
            "title": "Frieren: Beyond Journey's End",
            "image": "",
        }
        tv_item = Item.objects.create(
            media_id="3946240",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Frieren: Beyond Journey's End",
            image="",
        )
        tv_instance = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=2,
        )
        episode = self._track_episode_play(tv_instance)

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Frieren: Beyond Journey's End",
                "parentIndex": 1,
                "index": 1,
                "userRating": 8,
                "Guid": [
                    {"id": "imdb://tt23861604"},
                    {"id": "tmdb://1515183"},
                    {"id": "tvdb://6725919"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        tv_instance.refresh_from_db()
        episode.refresh_from_db()
        self.assertEqual(episode.score, 8)
        self.assertEqual(tv_instance.score, 2)
        self.assertEqual(
            Item.objects.filter(
                media_id="3946240",
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
            ).count(),
            1,
        )
        mock_find.assert_called_once_with("6725919", "tvdb_id")

    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv")
    def test_tv_rating_removal_resolves_episode_ids(
        self,
        mock_tv,
        mock_find,
    ):
        """An episode rating removal clears the episode, not the show."""
        mock_find.return_value = {
            "tv_episode_results": [
                {
                    "show_id": 3946240,
                    "season_number": 1,
                    "episode_number": 1,
                },
            ],
            "tv_results": [],
        }
        mock_tv.return_value = {
            "title": "Frieren: Beyond Journey's End",
            "image": "",
        }
        tv_item = Item.objects.create(
            media_id="3946240",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Frieren: Beyond Journey's End",
            image="",
        )
        tv_instance = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=8,
        )
        episode = self._track_episode_play(tv_instance, score=7)

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Frieren: Beyond Journey's End",
                "parentIndex": 1,
                "index": 1,
                "userRating": -1.0,
                "Guid": [
                    {"id": "imdb://tt23861604"},
                    {"id": "tmdb://1515183"},
                    {"id": "tvdb://6725919"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        tv_instance.refresh_from_db()
        episode.refresh_from_db()
        self.assertIsNone(episode.score)
        self.assertEqual(tv_instance.score, 8)
        mock_find.assert_called_once_with("6725919", "tvdb_id")

    @patch("app.providers.tmdb.tv")
    def test_tv_rating_accepts_show_level_tmdb_id(self, mock_tv):
        """A valid show-level TMDB rating ID remains supported."""
        mock_tv.return_value = {
            "title": "Breaking Bad",
            "image": "",
        }
        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
            image="",
        )
        tv_instance = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        episode = self._track_episode_play(tv_instance)

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Breaking Bad",
                "parentIndex": 1,
                "index": 1,
                "userRating": 9,
                "Guid": [{"id": "tmdb://1396"}],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        episode.refresh_from_db()
        self.assertEqual(episode.score, 9)
        mock_tv.assert_called_with("1396")

    @patch("app.providers.tmdb.tv")
    def test_rating_for_unwatched_episode_is_ignored(self, mock_tv):
        """Rating an episode with no play neither creates one nor rates the show."""
        mock_tv.return_value = {"title": "Breaking Bad", "image": ""}
        tv_instance = TV.objects.create(
            item=Item.objects.create(
                media_id="1396",
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                title="Breaking Bad",
                image="",
            ),
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=6,
        )

        response = self._post_payload(
            {
                "event": "media.rate",
                "Account": {"title": "testuser"},
                "Metadata": {
                    "type": "episode",
                    "grandparentTitle": "Breaking Bad",
                    "parentIndex": 1,
                    "index": 1,
                    "userRating": 9,
                    "Guid": [{"id": "tmdb://1396"}],
                },
            },
        )

        self.assertEqual(response.status_code, 200)
        tv_instance.refresh_from_db()
        self.assertEqual(tv_instance.score, 6)
        self.assertFalse(Episode.objects.exists())

    @patch("app.providers.tmdb.search")
    @patch("app.providers.tmdb.tv")
    def test_tv_rating_episode_tmdb_id_falls_back_to_title(
        self,
        mock_tv,
        mock_search,
    ):
        """An episode-only TMDB rating ID can resolve through the series title."""
        def fake_tv(media_id):
            if str(media_id) == "1515183":
                raise Exception("TMDB episode 404")
            return {
                "title": "Frieren: Beyond Journey's End",
                "image": "",
            }

        mock_tv.side_effect = fake_tv
        mock_search.return_value = {
            "results": [
                {
                    "media_id": "3946240",
                    "title": "Frieren: Beyond Journey's End",
                },
            ],
        }
        tv_item = Item.objects.create(
            media_id="3946240",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Frieren: Beyond Journey's End",
            image="",
        )
        tv_instance = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        episode = self._track_episode_play(tv_instance)

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Frieren: Beyond Journey's End",
                "parentIndex": 1,
                "index": 1,
                "userRating": 7,
                "Guid": [{"id": "tmdb://1515183"}],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        episode.refresh_from_db()
        self.assertEqual(episode.score, 7)
        mock_search.assert_called_once_with(
            MediaTypes.TV.value,
            "Frieren: Beyond Journey's End",
            page=1,
        )

    @patch("app.providers.tmdb.tv")
    def test_show_rating_updates_tracked_tv(self, mock_tv):
        """A show-level media.rate updates the tracked TV show rating."""
        mock_tv.return_value = {
            "title": "Breaking Bad",
            "image": "",
        }
        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
            image="",
        )
        tv_instance = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "show",
                "title": "Breaking Bad",
                "userRating": 7,
                "Guid": [
                    {"id": "imdb://tt0903747"},
                    {"id": "tmdb://1396"},
                    {"id": "tvdb://81189"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        tv_instance.refresh_from_db()
        self.assertEqual(tv_instance.score, 7)

    @patch("app.providers.tmdb.tv")
    def test_show_rating_goes_to_flat_mal_anime(self, _mock_tv):
        """A show tracked as flat MAL anime takes the rating on its Anime row.

        A TV-library row is invisible to the anime details page and MAL sync,
        so the rating must not create one.
        """
        anime_item = Item.objects.create(
            media_id="35078",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Mitsuboshi Colors",
            image="",
        )
        ItemProviderLink.objects.create(
            item=anime_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="76134",
            season_number=1,
        )
        anime = Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=8,
        )

        def rate(user_rating):
            return self._post_payload(
                {
                    "event": "media.rate",
                    "Account": {"title": "testuser"},
                    "Metadata": {
                        "type": "show",
                        "title": "Mitsuboshi Colors",
                        "userRating": user_rating,
                        "Guid": [{"id": "tmdb://76134"}],
                    },
                },
            )

        self.assertEqual(rate(8).status_code, 200)
        anime.refresh_from_db()
        self.assertEqual(anime.score, 8)
        self.assertFalse(TV.objects.filter(user=self.user).exists())

        self.assertEqual(rate(-1).status_code, 200)
        anime.refresh_from_db()
        self.assertIsNone(anime.score)

    @patch("app.providers.tmdb.tv")
    def test_show_rating_stays_on_a_tracked_tv_row_beside_a_flat_mal_entry(self, _mock_tv):
        """Regression: a flat MAL entry linked to the show (an OVA, one cour)
        took the Plex rating away from the user's real TV-library row.
        """
        tv_item = Item.objects.create(
            media_id="76134", source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value, title="Mitsuboshi Colors",
        )
        tv = TV.objects.create(item=tv_item, user=self.user, status=Status.IN_PROGRESS.value)
        season = Season.objects.create(
            item=Item.objects.create(
                media_id="76134", source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value, season_number=1,
                title="Mitsuboshi Colors",
            ),
            user=self.user, related_tv=tv, status=Status.IN_PROGRESS.value,
        )
        Episode.objects.create(
            item=Item.objects.create(
                media_id="76134", source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value, season_number=1, episode_number=1,
                title="Episode 1",
            ),
            related_season=season,
        )
        anime_item = Item.objects.create(
            media_id="35078", source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value, title="Mitsuboshi Colors OVA", image="",
        )
        ItemProviderLink.objects.create(
            item=anime_item, provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value, provider_media_id="76134",
            season_number=0,
        )
        anime = Anime.objects.create(
            item=anime_item, user=self.user, status=Status.COMPLETED.value, progress=1,
        )

        self._post_payload(
            {
                "event": "media.rate",
                "Account": {"title": "testuser"},
                "Metadata": {
                    "type": "show",
                    "title": "Mitsuboshi Colors",
                    "userRating": 8,
                    "Guid": [{"id": "tmdb://76134"}],
                },
            },
        )

        tv.refresh_from_db()
        anime.refresh_from_db()
        self.assertEqual(tv.score, 8)
        self.assertIsNone(anime.score)

    def test_season_rating_no_flat_entry_covers_takes_the_tv_path(self):
        """Regression: a season-2 rating beside a flat season-1 MAL entry
        matched no title and was dropped instead of rating the season.
        """
        from integrations.webhooks.plex import PlexWebhookProcessor

        anime_item = Item.objects.create(
            media_id="35078", source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value, title="Mitsuboshi Colors", image="",
        )
        ItemProviderLink.objects.create(
            item=anime_item, provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value, provider_media_id="76134",
            season_number=1,
        )
        Anime.objects.create(
            item=anime_item, user=self.user, status=Status.IN_PROGRESS.value, progress=8,
        )

        handled = PlexWebhookProcessor()._apply_flat_anime_rating(
            self.user, "76134", 8, season_number=2,
        )

        self.assertFalse(handled)

    @patch("app.providers.tmdb.tv")
    def test_show_rating_reaches_a_rewatched_flat_mal_anime(self, _mock_tv):
        """A rewatch row doesn't make the title ambiguous.

        Regression: two Anime rows for one title were treated as two matches,
        so the rating was skipped for every rewatched show.
        """
        anime_item = Item.objects.create(
            media_id="35078",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Mitsuboshi Colors",
            image="",
        )
        ItemProviderLink.objects.create(
            item=anime_item,
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id="76134",
            season_number=1,
        )
        for status, progress in ((Status.COMPLETED.value, 12), (Status.IN_PROGRESS.value, 3)):
            Anime.objects.create(
                item=anime_item, user=self.user, status=status, progress=progress,
            )

        response = self._post_payload(
            {
                "event": "media.rate",
                "Account": {"title": "testuser"},
                "Metadata": {
                    "type": "show",
                    "title": "Mitsuboshi Colors",
                    "userRating": 9,
                    "Guid": [{"id": "tmdb://76134"}],
                },
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            sorted(
                Anime.all_objects.filter(user=self.user, item=anime_item)
                .values_list("score", flat=True)
            ),
            [9, 9],
        )

    @patch("app.providers.tmdb.search")
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_season_rating_creates_and_updates_season(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_search,
    ):
        """A season-level media.rate updates the matching Season rating."""
        mock_find.return_value = {
            "tv_season_results": [
                {"show_id": 1396, "season_number": 4},
            ],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "title": "Breaking Bad",
            "image": "",
            "season/4": {"image": "http://example.com/s4.jpg"},
        }

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "season",
                "title": "Season 4",
                "parentTitle": "Breaking Bad",
                "userRating": 7,
                "Guid": [
                    {"id": "tmdb://525713"},
                    {"id": "tvdb://2191495"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        season = Season.objects.get(
            item__media_id="1396",
            item__season_number=4,
            user=self.user,
        )
        self.assertEqual(season.score, 7)
        mock_find.assert_called_once_with("2191495", "tvdb_id")
        mock_search.assert_not_called()

    @patch("app.providers.tmdb.search")
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_season_rating_keeps_a_dropped_or_paused_show_off_the_shelf(
        self,
        mock_tv_with_seasons,
        mock_find,
        _mock_search,
    ):
        """Rating a season the user hasn't tracked must not start it (#1133)."""
        mock_find.return_value = {
            "tv_season_results": [{"show_id": 1396, "season_number": 4}],
            "tv_results": [],
        }
        mock_tv_with_seasons.return_value = {
            "title": "Breaking Bad",
            "image": "",
            "season/4": {"image": "http://example.com/s4.jpg"},
        }
        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "season",
                "title": "Season 4",
                "parentTitle": "Breaking Bad",
                "userRating": 7,
                "Guid": [{"id": "tmdb://525713"}, {"id": "tvdb://2191495"}],
            },
        }
        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
            image="",
        )
        for status in (Status.DROPPED.value, Status.PAUSED.value):
            with self.subTest(status=status):
                TV.objects.filter(user=self.user).delete()
                tv_instance = TV.objects.create(
                    item=tv_item,
                    user=self.user,
                    status=status,
                )

                response = self._post_payload(payload)

                self.assertEqual(response.status_code, 200)
                tv_instance.refresh_from_db()
                self.assertEqual(tv_instance.status, status)
                season = Season.objects.get(
                    item__media_id="1396",
                    item__season_number=4,
                    user=self.user,
                )
                self.assertEqual(season.status, status)
                self.assertEqual(season.score, 7)

    @patch("app.providers.tmdb.search")
    @patch("app.providers.tmdb.find")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_season_rating_falls_back_to_parent_title(
        self,
        mock_tv_with_seasons,
        mock_find,
        mock_search,
    ):
        """A season rating without a season GUID resolves via parentTitle."""
        mock_find.return_value = {"tv_season_results": [], "tv_results": []}
        mock_search.return_value = {
            "results": [{"media_id": "1396", "title": "Breaking Bad"}],
        }
        mock_tv_with_seasons.return_value = {
            "title": "Breaking Bad",
            "image": "",
        }

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "season",
                "title": "Season 4",
                "parentTitle": "Breaking Bad",
                "index": 4,
                "userRating": 6,
                "Guid": [{"id": "plex://season/abc"}],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        season = Season.objects.get(
            item__media_id="1396",
            item__season_number=4,
            user=self.user,
        )
        self.assertEqual(season.score, 6)
        mock_search.assert_called_once_with(
            MediaTypes.TV.value,
            "Breaking Bad",
            page=1,
        )

    @patch("app.providers.tmdb.search")
    @patch("app.providers.tmdb.find")
    def test_season_rating_removal_clears_existing_score(
        self,
        mock_find,
        mock_search,
    ):
        """A -1.0 season rating clears the tracked Season score."""
        mock_find.return_value = {
            "tv_season_results": [
                {"show_id": 1396, "season_number": 4},
            ],
            "tv_results": [],
        }
        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Breaking Bad",
            image="",
        )
        tv_instance = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=4,
            title="Breaking Bad",
            image="",
        )
        season_instance = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv_instance,
            score=7,
        )

        payload = {
            "event": "media.rate",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "season",
                "title": "Season 4",
                "parentTitle": "Breaking Bad",
                "index": 4,
                "userRating": -1.0,
                "Guid": [
                    {"id": "tmdb://525713"},
                    {"id": "tvdb://2191495"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        season_instance.refresh_from_db()
        self.assertIsNone(season_instance.score)
        self.assertEqual(
            Season.objects.filter(
                item__media_id="1396",
                item__season_number=4,
                user=self.user,
            ).count(),
            1,
        )

    @patch("app.providers.tmdb.tv")
    def test_remove_rating_reuses_tv_item_from_existing_bucket(self, mock_tv):
        """Rating removal should find a TV item already tracked in another bucket.

        Regression test for #544: a show already tracked in the 'anime' bucket
        (grouped anime lives on TV rows) must not be treated as untracked just
        because the identity fields alone don't match a bare get_or_create.
        """
        mock_tv.return_value = {
            "title": "Breaking Bad",
            "image": "http://example.com/bb.jpg",
        }

        tv_item = Item.objects.create(
            media_id="1396",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Breaking Bad",
            image="http://example.com/bb.jpg",
        )
        tv_instance = TV.objects.create(item=tv_item, user=self.user, score=8)

        processor = PlexWebhookProcessor()
        processor._remove_rating({}, self.user, {"tmdb_id": "1396"}, MediaTypes.TV.value)

        tv_instance.refresh_from_db()
        self.assertIsNone(tv_instance.score)
        self.assertEqual(
            Item.objects.filter(
                media_id="1396",
                media_type=MediaTypes.TV.value,
            ).count(),
            1,
        )

    def test_anime_movie_mark_played(self):
        """Test webhook handles movie mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "Perfect Blue",
                "Guid": [
                    {
                        "id": "imdb://tt0156887",
                    },
                    {
                        "id": "tmdb://10494",
                    },
                    {
                        "id": "tvdb://3807",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify movie was created and marked as completed
        movie = Anime.objects.get(
            item__media_id="437",
            user=self.user,
        )
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.progress, 1)

    def test_anime_episode_mark_played(self):
        """Test webhook handles anime episode mark played event."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Frieren: Beyond Journey's End",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {
                        "id": "imdb://tt23861604",
                    },
                    {
                        "id": "tmdb://3946240",
                    },
                    {
                        "id": "tvdb://9350138",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        with patch("app.providers.tvdb.enabled", return_value=False):
            response = self.client.post(
                self.url,
                data=data,
                format="multipart",
            )

        self.assertEqual(response.status_code, 200)

        # Verify anime was created
        anime = Anime.objects.get(
            item__media_id="52991",
            user=self.user,
        )
        self.assertEqual(anime.progress, 1)

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tvdb.tv")
    @patch("app.providers.tmdb.resolve_tvdb_id_for_tmdb_show", return_value="900001")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_new_tv_episode_routes_to_anime_when_tvdb_confirms_anime(
        self,
        mock_tv_with_seasons,
        mock_resolve_tvdb_id,
        mock_tvdb_tv,
    ):
        """Brand-new TV shows should route to Anime when TVDB classifies them as Anime."""
        mock_tv_with_seasons.return_value = {
            "title": "Anime Candidate",
            "image": "",
            "tvdb_id": None,
            "related": {"seasons": [{"season_number": 1}]},
            "season/1": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 24}],
            },
        }
        mock_tvdb_tv.return_value = {
            "title": "Anime Candidate",
            "image": "",
            "provider_external_ids": {"mal_id": "52991"},
            "genres": ["Action", "Anime"],
            "external_links": {
                "TVDB": "https://www.thetvdb.com/dereferrer/series/900001",
            },
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Anime Candidate",
                "index": 1,
                "parentIndex": 1,
                "Guid": [{"id": "tmdb://777777"}],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Anime.objects.filter(item__media_id="52991", user=self.user).exists(),
        )
        self.assertFalse(
            TV.objects.filter(item__media_id="777777", user=self.user).exists(),
        )
        mock_resolve_tvdb_id.assert_called_once_with(
            "777777", mock_tv_with_seasons.return_value
        )
        mock_tvdb_tv.assert_called_once_with("900001")

    @patch("app.providers.tmdb.resolve_tvdb_id_for_tmdb_show")
    @patch("app.providers.tvdb.tv")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_new_tv_episode_stays_tv_when_anime_is_disabled(
        self,
        mock_tv_with_seasons,
        mock_tvdb_tv,
        mock_resolve_tvdb_id,
    ):
        """Anime routing should not run when the user has Anime disabled."""
        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])
        mock_tv_with_seasons.return_value = {
            "title": "Anime Candidate",
            "image": "",
            "tvdb_id": None,
            "related": {"seasons": [{"season_number": 1}]},
            "season/1": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 24}],
            },
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Anime Candidate",
                "index": 1,
                "parentIndex": 1,
                "Guid": [{"id": "tmdb://777778"}],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            TV.objects.filter(item__media_id="777778", user=self.user).exists(),
        )
        self.assertFalse(
            Anime.objects.filter(item__media_id="52991", user=self.user).exists(),
        )
        mock_resolve_tvdb_id.assert_not_called()
        mock_tvdb_tv.assert_not_called()

    @override_settings(TVDB_API_KEY="")
    @patch("app.providers.tmdb.resolve_tvdb_id_for_tmdb_show")
    @patch("app.providers.tvdb.tv")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_new_tv_episode_stays_tv_when_tvdb_is_disabled(
        self,
        mock_tv_with_seasons,
        mock_tvdb_tv,
        mock_resolve_tvdb_id,
    ):
        """Anime routing should not run when TVDB is not configured."""
        mock_tv_with_seasons.return_value = {
            "title": "Anime Candidate",
            "image": "",
            "tvdb_id": None,
            "related": {"seasons": [{"season_number": 1}]},
            "season/1": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 24}],
            },
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Anime Candidate",
                "index": 1,
                "parentIndex": 1,
                "Guid": [{"id": "tmdb://777779"}],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            TV.objects.filter(item__media_id="777779", user=self.user).exists(),
        )
        self.assertFalse(
            Anime.objects.filter(item__media_id="52991", user=self.user).exists(),
        )
        mock_resolve_tvdb_id.assert_not_called()
        mock_tvdb_tv.assert_not_called()

    @override_settings(TVDB_API_KEY="test-tvdb-key")
    @patch("app.providers.tvdb.tv")
    @patch("app.providers.tmdb.resolve_tvdb_id_for_tmdb_show", return_value="900002")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_new_tv_episode_stays_tv_when_tvdb_genre_is_not_anime(
        self,
        mock_tv_with_seasons,
        mock_resolve_tvdb_id,
        mock_tvdb_tv,
    ):
        """Anime routing should fall back to TV when TVDB does not confirm Anime."""
        mock_tv_with_seasons.return_value = {
            "title": "Drama Candidate",
            "image": "",
            "tvdb_id": None,
            "related": {"seasons": [{"season_number": 1}]},
            "season/1": {
                "image": "",
                "episodes": [{"episode_number": 1, "runtime": 24}],
            },
        }
        mock_tvdb_tv.return_value = {
            "title": "Drama Candidate",
            "image": "",
            "provider_external_ids": {"mal_id": "52992"},
            "genres": ["Drama"],
            "external_links": {
                "TVDB": "https://www.thetvdb.com/dereferrer/series/900002",
            },
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Drama Candidate",
                "index": 1,
                "parentIndex": 1,
                "Guid": [{"id": "tmdb://777780"}],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            TV.objects.filter(item__media_id="777780", user=self.user).exists(),
        )
        self.assertFalse(
            Anime.objects.filter(item__media_id="52992", user=self.user).exists(),
        )
        mock_resolve_tvdb_id.assert_called_once_with(
            "777780", mock_tv_with_seasons.return_value
        )
        mock_tvdb_tv.assert_called_once_with("900002")

    def test_ignored_event_types(self):
        """Test webhook ignores irrelevant event types."""
        payload = {
            "event": "media.something_else",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "Movie",
                "Guid": [
                    {
                        "id": "imdb://tt12345",
                    },
                    {
                        "id": "tmdb://12345",
                    },
                    {
                        "id": "tvdb://12345",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 0)

    def test_missing_tmdb_id(self):
        """Test webhook handles missing TMDB ID gracefully."""
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "Guid": [],
            },
        }
        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        # We now match via title fallback if IDs are missing
        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(Movie.objects.first().item.title, "Dummy Movie")

    def test_repeated_scrobble_is_one_play(self):
        """Two identical scrobbles are one play, not a rewatch.

        Neither payload carries a viewedAt, so both land on the same minute.
        The episode path has skipped repeated webhook fires since #689; the
        movie path used to create a second row unconditionally (#642).
        """
        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "movie",
                "title": "The Matrix",
                "Guid": [
                    {
                        "id": "imdb://tt0133093",
                    },
                    {
                        "id": "tmdb://603",
                    },
                    {
                        "id": "tvdb://169",
                    },
                ],
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        # First watch
        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        # Second watch
        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        movie = Movie.objects.filter(item__media_id="603")
        self.assertEqual(movie.count(), 1)
        self.assertEqual(movie[0].status, Status.COMPLETED.value)

    @patch("app.providers.tmdb.search")
    @patch("app.providers.tmdb.tv_with_seasons")
    def test_repeated_scrobble_via_title_search_is_one_play(
        self,
        mock_tv_with_seasons,
        mock_tmdb_search,
    ):
        """Two scrobbles of one episode stay one play even when each has to
        resolve its show ID through title search rather than a stable Plex
        identity.

        Regression test for #1181: a payload with no `ratingKey` and no
        `plex://` Guid (common — see the many fixtures elsewhere in this
        file that only carry imdb/tvdb Guids) never populates the
        ExternalReference match cache, so every scrobble re-runs title
        search independently. If that search is not perfectly deterministic
        between calls (a real possibility against the live TMDB API), the
        two scrobbles can resolve to two different show ids and the
        runtime-window dedup — keyed on that id — never gets a chance to
        recognize them as the same play.
        """
        # A dict (not a fixed side_effect list) because a single webhook call
        # can run the title search more than once internally (e.g. season
        # recovery); every search during one POST must resolve to the same
        # show, only the id shifts between the two separate POSTs below.
        resolved_show = {"media_id": 111}

        def fake_tmdb_search(*_args, **_kwargs):
            return {
                "results": [
                    {"media_id": resolved_show["media_id"], "title": "Secret Team"},
                ],
            }

        mock_tmdb_search.side_effect = fake_tmdb_search

        def fake_tv_with_seasons(media_id, _seasons):
            return {
                "title": "Secret Team",
                "image": "",
                "season/2": {
                    "image": "",
                    "episodes": [{"episode_number": 8, "runtime": 23}],
                },
                "related": {"seasons": [{"season_number": 2}]},
            }

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Secret Team",
                "title": "Secret Team",
                "index": 8,
                "parentIndex": 2,
                "Guid": [{"id": "imdb://tt99887766"}],
            },
        }
        data = {"payload": json.dumps(payload)}

        response = self.client.post(self.url, data=data, format="multipart")
        self.assertEqual(response.status_code, 200)

        resolved_show["media_id"] = 222
        response = self.client.post(self.url, data=data, format="multipart")
        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            Episode.objects.filter(
                item__season_number=2,
                item__episode_number=8,
            ).count(),
            1,
        )

    @patch("integrations.webhooks.plex.music_scrobble.record_music_playback")
    def test_music_play_event(self, mock_scrobble):
        """Test Plex music play delegates to the scrobble service."""
        mock_scrobble.return_value = None
        payload = {
            "event": "media.play",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "track",
                "title": "Test Song",
                "parentTitle": "Test Album",
                "grandparentTitle": "Test Artist",
                "duration": 200000,
                "ratingKey": "987",
                "Guid": [
                    {
                        "id": "musicbrainz://recording/00000000-1111-2222-3333-444444444444"
                    },
                ],
            },
        }
        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        mock_scrobble.assert_called_once()
        event = mock_scrobble.call_args[0][0]
        self.assertEqual(event.track_title, "Test Song")
        self.assertEqual(event.artist_name, "Test Artist")
        self.assertFalse(event.completed)
        self.assertEqual(
            event.external_ids.get("musicbrainz_recording"),
            "00000000-1111-2222-3333-444444444444",
        )

    @patch("integrations.webhooks.plex.music_scrobble.record_music_playback")
    def test_music_event_respects_user_setting(self, mock_scrobble):
        """Music webhooks are ignored when music is disabled for the user."""
        self.user.music_enabled = False
        self.user.save()
        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "track",
                "title": "Test Song",
                "parentTitle": "Test Album",
                "grandparentTitle": "Test Artist",
                "duration": 200000,
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        mock_scrobble.assert_not_called()

    def test_username_matching(self):
        """Test Plex username matching functionality."""
        test_cases = [
            # stored, incoming, should_match
            ("testuser", "testuser", True),  # Exact match
            ("testuser", "TestUser", True),  # Case insensitive
            ("testuser", " testuser ", True),  # Whitespace handling
            ("testuser", "testuser2", False),  # Different username
            ("testuser1,testuser2", "testuser1", True),  # First in list
            ("testuser1, testuser2", "testuser1", True),  # comma and space
            ("testuser1,testuser2", "testuser3", False),  # Not in list
        ]

        base_payload = {
            "event": "media.scrobble",
            "Metadata": {
                "type": "movie",
                "title": "Test Movie",
                "Guid": [{"id": "tmdb://123"}],
            },
        }

        for i, (stored_usernames, incoming_username, should_match) in enumerate(
            test_cases,
        ):
            with self.subTest(
                f"Case {i + 1}: {stored_usernames} vs {incoming_username}",
            ):
                self.user.plex_usernames = stored_usernames
                self.user.save()
                payload = base_payload.copy()
                payload["Account"] = {"title": incoming_username}

                response = self.client.post(
                    self.url,
                    data={"payload": json.dumps(payload)},
                    format="multipart",
                )

                if should_match:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(Movie.objects.count(), 1)
                    Movie.objects.all().delete()  # Clean up for next test
                else:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(Movie.objects.count(), 0)

    @patch.object(PlexWebhookProcessor, "_process_media", return_value=None)
    @patch.object(
        PlexWebhookProcessor,
        "resolve_external_ids",
        return_value={"tmdb_id": "123"},
    )
    def test_shared_username_list_matches_any_identity(
        self,
        mock_resolve_external_ids,
        mock_process_media,
    ):
        """Shared webhook usernames accept any comma-separated identity."""
        payload = {
            "event": "media.scrobble",
            "Account": {"title": "Second Friend"},
            "Metadata": {
                "type": "movie",
                "title": "Test Movie",
                "Guid": [{"id": "tmdb://123"}],
            },
        }

        PlexWebhookProcessor().process_payload(
            payload,
            self.user,
            source_username="First Friend, Second Friend",
        )

        mock_resolve_external_ids.assert_called_once()
        mock_process_media.assert_called_once()

        mock_resolve_external_ids.reset_mock()
        mock_process_media.reset_mock()
        payload["Account"] = {"title": "Unshared Friend"}

        PlexWebhookProcessor().process_payload(
            payload,
            self.user,
            source_username="First Friend, Second Friend",
        )

        mock_resolve_external_ids.assert_not_called()
        mock_process_media.assert_not_called()

    def test_account_id_matching_accepts_connected_plex_owner(self):
        """Webhook user matching should accept the connected Plex account ID."""
        PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="DannyVFilms",
            plex_account_id="4441952",
        )
        self.user.plex_usernames = ""
        self.user.save(update_fields=["plex_usernames"])

        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "managed-user",
                "id": "4441952",
            },
            "Metadata": {
                "type": "movie",
                "title": "Test Movie",
                "Guid": [{"id": "tmdb://123"}],
            },
        }

        response = self.client.post(
            self.url,
            data={"payload": json.dumps(payload)},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Movie.objects.count(), 1)

    def test_anime_episode_anidb_guid_mark_played(self):
        """Test webhook handles anime episode with anidb guid."""
        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "index": 1,
                "parentIndex": 1,
                "guid": "com.plexapp.agents.hama://anidb-3651/1/1?lang=en",
            },
        }

        data = {"payload": json.dumps(payload)}

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        # Verify anime was created and marked as in progress
        anime = Anime.objects.get(
            item__media_id="849",
            user=self.user,
        )
        self.assertEqual(anime.status, Status.IN_PROGRESS.value)
        self.assertEqual(anime.progress, 1)

    def test_extract_external_ids(self):
        """Test extraction of external IDs from Plex webhook payload."""
        # Setup test payload
        payload = {
            "Metadata": {
                "Guid": [
                    {"id": "tmdb://12345"},
                    {"id": "imdb://tt67890"},
                    {"id": "tvdb://98765"},
                ],
            },
        }

        # Execute
        result = PlexWebhookProcessor()._extract_external_ids(payload)

        # Assert
        expected = {
            "tmdb_id": "12345",
            "imdb_id": "tt67890",
            "tvdb_id": "98765",
            "plex_guid": None,
            "anidb_id": None,
            "tvdb_is_episode": False,
        }

        self.assertEqual(result, expected)

    def test_extract_external_ids_discards_large_tmdb_style_guid(self):
        """A TMDB GUID above the IMDB-numeric threshold must be discarded, not
        coined into a fabricated IMDB ID (issue #1239).

        Modern TMDB episode IDs are 7 digits, so this GUID is too ambiguous
        to trust as either a show-level TMDB ID or an IMDB ID.
        """
        payload = {
            "Metadata": {
                "Guid": [{"id": "tmdb://7762130"}, {"id": "tvdb://11969114"}],
            },
        }

        result = PlexWebhookProcessor()._extract_external_ids(payload)

        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": "11969114",
            "plex_guid": None,
            "anidb_id": None,
            "tvdb_is_episode": False,
        }
        self.assertEqual(result, expected)

    def test_extract_external_ids_from_guid_string(self):
        """Test extraction of external IDs from Plex webhook payload."""
        # Setup test payload
        payload = {
            "Metadata": {
                "guid": "com.plexapp.agents.hama://anidb-12345/1/1?lang=en",
            },
        }

        # Execute
        result = PlexWebhookProcessor()._extract_external_ids(payload)

        # Assert
        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
            "plex_guid": None,
            "anidb_id": "12345",
            "tvdb_is_episode": False,
        }

        self.assertEqual(result, expected)

    def test_extract_external_ids_missing_data(self):
        """Test handling of missing or empty data."""
        payload = {"Metadata": {"Guid": []}}

        result = PlexWebhookProcessor()._extract_external_ids(payload)

        expected = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
            "plex_guid": None,
            "anidb_id": None,
            "tvdb_is_episode": False,
        }
        self.assertEqual(result, expected)

    def test_extract_external_ids_agent_formats(self):
        """Test extraction from Plex agent GUID formats."""
        payload = {
            "Metadata": {
                "Guid": [
                    {"id": "com.plexapp.agents.themoviedb://12345?lang=en"},
                    {"id": "com.plexapp.agents.imdb://tt67890?lang=en"},
                    {"id": "com.plexapp.agents.thetvdb://98765/1/1?lang=en"},
                ],
            },
        }

        result = PlexWebhookProcessor()._extract_external_ids(payload)

        expected = {
            "tmdb_id": "12345",
            "imdb_id": "tt67890",
            "tvdb_id": "98765",
            "plex_guid": None,
            "anidb_id": None,
            "tvdb_is_episode": False,
        }
        self.assertEqual(result, expected)

    @patch("app.providers.tmdb.search", return_value={"results": []})
    @patch("app.providers.tmdb.find")
    def test_resolve_external_ids_prefers_find_for_tvdb_guid(
        self,
        mock_find,
        mock_tmdb_search,
    ):
        """TVDB GUID resolution should use TMDB find results before title search."""

        def fake_find(external_id, external_source):
            self.assertEqual(str(external_id), "349232")
            self.assertEqual(external_source, "tvdb_id")
            return {
                "tv_episode_results": [
                    {
                        "show_id": 1396,
                        "season_number": 1,
                        "episode_number": 1,
                    },
                ],
                "tv_results": [],
                "movie_results": [],
            }

        mock_find.side_effect = fake_find

        payload = {
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Breaking Bad",
                "Guid": [
                    {"id": "tvdb://349232"},
                ],
            },
        }

        ids = PlexWebhookProcessor().resolve_external_ids(payload)

        self.assertEqual(ids["tmdb_id"], "1396")
        mock_tmdb_search.assert_not_called()

    def test_recover_tv_show_check_ignores_non_payload_tmdb_ids(self):
        """Resolved TMDB IDs should not be treated like raw Plex TMDB GUIDs."""
        payload = {
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Chainsaw Man",
                "guid": "plex://episode/66abff6b88824f5224a8b6db",
            },
        }
        ids = {
            "tmdb_id": "114410",
            "imdb_id": None,
            "tvdb_id": "10196540",
            "plex_guid": "episode/66abff6b88824f5224a8b6db",
            "anidb_id": None,
        }
        tv_metadata = {
            "tvdb_id": "397934",
            "title": "Chainsaw Man",
        }

        processor = PlexWebhookProcessor()
        should_recover = processor._should_recover_tv_show_from_external_ids(
            payload,
            ids,
            "114410",
            tv_metadata,
        )

        self.assertFalse(should_recover)

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.search")
    def test_tv_episode_tmdb_only_guid_recovers_from_wrong_show_by_title(
        self,
        mock_tmdb_search,
        mock_tv_with_seasons,
    ):
        """A TMDB-only Plex GUID (no TVDB/IMDB) whose raw episode-level TMDB ID
        happens to collide with an unrelated show's TMDB ID must be caught by
        the title-mismatch safety net and re-resolved via title search, even
        without a TVDB/IMDB ID to cross-check against (issue #510).
        """

        def fake_tv_with_seasons(media_id, season_numbers):
            seasons = {
                f"season/{sn}": {
                    "image": "",
                    "episodes": [{"episode_number": 1, "runtime": 30}],
                }
                for sn in season_numbers
            }
            title = "The Jetsons" if str(media_id) == "85987" else "Friends"
            return {
                "tvdb_id": None,
                "title": title,
                "image": "",
                "related": {"seasons": [{"season_number": sn} for sn in season_numbers]},
                **seasons,
            }

        mock_tv_with_seasons.side_effect = fake_tv_with_seasons
        mock_tmdb_search.return_value = {
            "results": [{"media_id": "1668", "title": "Friends"}],
        }

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {"id": "tmdb://85987"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)
        tv_item = Item.objects.get(media_type=MediaTypes.TV.value, media_id="1668")
        self.assertEqual(tv_item.title, "Friends")
        self.assertFalse(Item.objects.filter(media_id="85987").exists())

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.search")
    def test_tv_episode_with_plex_guid_fallback(
        self,
        mock_tmdb_search,
        mock_tv_with_seasons,
    ):
        """Test webhook resolves plex:// GUID via TMDB search."""
        mock_tmdb_search.return_value = {
            "results": [
                {
                    "media_id": "18664",
                    "title": "Cake Boss",
                },
            ],
        }
        mock_tv_with_seasons.return_value = {
            "tvdb_id": "107671",
            "title": "Cake Boss",
            "image": "",
            "season/15": {
                "image": "",
                "episodes": [
                    {"episode_number": 2, "runtime": 30},
                ],
            },
            "related": {"seasons": [{"season_number": 15}]},
        }

        payload = {
            "event": "media.scrobble",
            "Account": {
                "title": "testuser",
            },
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Cake Boss",
                "index": 2,
                "parentIndex": 15,
                "guid": "plex://episode/66abff6b88824f5224a8b6db",
            },
        }

        data = {
            "payload": json.dumps(payload),
        }

        response = self.client.post(
            self.url,
            data=data,
            format="multipart",
        )

        self.assertEqual(response.status_code, 200)

        episode = Episode.objects.get(
            item__media_id="18664",
            item__season_number=15,
            item__episode_number=2,
        )
        self.assertIsNotNone(episode.end_date)
        # Call might happen via title search if GUID resolution falls back
        mock_tmdb_search.assert_called()

    def test_scrobble_uses_anime_library_media_type_when_show_already_tracked_as_anime(
        self,
    ):
        """Plex scrobble should land in the anime bucket when the show is already tracked
        as anime (TMDB-based, library_media_type='anime').  The Season Item created by
        the scrobble must carry library_media_type='anime' so it appears on the anime
        season page rather than the TV season page.
        """
        # Pre-create a TV Item with library_media_type='anime' to simulate the user
        # having previously tracked this show via the grouped-anime pathway (the bucket
        # signal lives on the TV item, matching item_uses_grouped_anime elsewhere in
        # the codebase — a Season-level anime Item alone is not a reliable signal,
        # see issue #326).
        # TVDB-first resolution maps tvdb://303821 → show TMDB ID 1668 (Friends),
        # so pre-created items must use 1668 to be found by the scrobble handler.
        show_item, _ = Item.objects.get_or_create(
            media_id="1668",
            source="tmdb",
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            defaults={"title": "Friends", "image": ""},
        )
        Item.objects.get_or_create(
            media_id="1668",
            source="tmdb",
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            library_media_type=MediaTypes.ANIME.value,
            defaults={"title": "Friends", "image": ""},
        )

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "index": 1,
                "parentIndex": 1,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }

        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)

        # Season Item should reuse the existing anime-typed item, not create a new
        # TV-typed one.
        self.assertEqual(
            Item.objects.filter(
                media_id="1668",
                source="tmdb",
                media_type=MediaTypes.SEASON.value,
                season_number=1,
                library_media_type=MediaTypes.ANIME.value,
            ).count(),
            1,
        )
        self.assertEqual(
            Item.objects.filter(
                media_id="1668",
                source="tmdb",
                media_type=MediaTypes.SEASON.value,
                season_number=1,
                library_media_type=MediaTypes.SEASON.value,
            ).count(),
            0,
        )

        # Episode should be recorded under the anime-typed season.
        episode = Episode.objects.get(
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=1,
        )
        self.assertEqual(episode.item.library_media_type, MediaTypes.ANIME.value)

    def test_scrobble_does_not_crash_when_both_anime_and_tv_season_items_exist(
        self,
    ):
        """A scrobble must not raise MultipleObjectsReturned when a stray
        anime-typed Season Item already exists alongside the real season-typed
        one for a show that isn't actually anime-tracked (TV item has no
        anime flag) — this is the exact corrupted-duplicate shape from issue
        #326. The scrobble must land in the bucket that matches the show's
        real TV-level tracking (season), and self-healing should clean up the
        orphaned stray anime-typed Item rather than leave two Season Items
        around.
        """
        # TVDB-first resolution → show tracked under correct show TMDB ID 1668.
        # No library_media_type='anime' on the TV item — this show is NOT
        # actually anime-tracked.
        Item.objects.get_or_create(
            media_id="1668",
            source="tmdb",
            media_type=MediaTypes.TV.value,
            defaults={"title": "Friends", "image": ""},
        )
        Item.objects.get_or_create(
            media_id="1668",
            source="tmdb",
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            library_media_type=MediaTypes.SEASON.value,
            defaults={"title": "Friends", "image": ""},
        )
        # Orphaned stray — no Season/Episode tracking data attached.
        Item.objects.get_or_create(
            media_id="1668",
            source="tmdb",
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            library_media_type=MediaTypes.ANIME.value,
            defaults={"title": "Friends", "image": ""},
        )

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Metadata": {
                "type": "episode",
                "grandparentTitle": "Friends",
                "index": 2,
                "parentIndex": 1,
                "Guid": [
                    {"id": "imdb://tt0583459"},
                    {"id": "tmdb://85987"},
                    {"id": "tvdb://303821"},
                ],
            },
        }

        # Should not raise MultipleObjectsReturned.
        response = self._post_payload(payload)

        self.assertEqual(response.status_code, 200)

        # The scrobble lands under the season-bucket Season Item, matching the
        # show's real (non-anime) TV-level tracking. Episode Items normally
        # get library_media_type='episode' (not 'season') — see get_episode_item.
        episode = Episode.objects.get(
            item__media_id="1668",
            item__season_number=1,
            item__episode_number=2,
        )
        self.assertEqual(episode.item.library_media_type, MediaTypes.EPISODE.value)
        self.assertEqual(
            episode.related_season.item.library_media_type,
            MediaTypes.SEASON.value,
        )

        # The orphaned stray anime-typed Season Item was self-healed away.
        self.assertFalse(
            Item.objects.filter(
                media_id="1668",
                source="tmdb",
                media_type=MediaTypes.SEASON.value,
                season_number=1,
                library_media_type=MediaTypes.ANIME.value,
            ).exists(),
        )


class LivePlaybackScrobbleClearingTests(TestCase):
    """Unit tests for scrobble-based now-playing card expiry calculation."""

    def setUp(self):
        """Set up a test user and clear any cached playback state."""
        self.client = Client()
        self.credentials = {
            "username": "testuser",
            "token": "test-token",
            "plex_usernames": "testuser",
        }
        self.user = get_user_model().objects.create_superuser(**self.credentials)
        self.url = reverse("plex_webhook", kwargs={"token": "test-token"})
        live_playback.clear_user_playback_state(self.user.id)

    def test_scrobble_with_duration_and_offset_sets_calculated_expiry(self):
        """Scrobble with known duration/offset sets expiry from remaining time."""
        now = timezone.now()
        duration = 2666  # seconds (~44 min episode)
        offset = 2265  # ~85% through -> 401 seconds remaining

        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type="media.scrobble",
            playback_media_type="episode",
            media_id="1668",
            duration_seconds=duration,
            view_offset_seconds=offset,
        )

        now_ts = int(now.timestamp())
        remaining = duration - offset
        buffer = live_playback.PLAYBACK_SCROBBLE_BUFFER_SECONDS
        expected = now_ts + remaining + buffer
        raw = cache.get(f"{live_playback.PLAYBACK_CACHE_PREFIX}:{self.user.id}")
        self.assertIsNotNone(raw)
        self.assertAlmostEqual(raw["scrobble_expires_at_ts"], expected, delta=5)

    def test_scrobble_without_duration_uses_fallback_expiry(self):
        """Scrobble with no duration uses the fallback grace period."""
        now = timezone.now()

        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type="media.scrobble",
            playback_media_type="movie",
            media_id="550",
            duration_seconds=None,
            view_offset_seconds=None,
        )

        now_ts = int(now.timestamp())
        raw = cache.get(f"{live_playback.PLAYBACK_CACHE_PREFIX}:{self.user.id}")
        self.assertIsNotNone(raw)
        expected = now_ts + live_playback.PLAYBACK_SCROBBLE_FALLBACK_SECONDS
        self.assertAlmostEqual(raw["scrobble_expires_at_ts"], expected, delta=5)

    def test_scrobble_state_clears_after_content_ends(self):
        """State clears when get_user_playback_state is called past scrobble expiry."""
        now = timezone.now()
        duration = 2666
        offset = 2265
        remaining = duration - offset  # 401 seconds

        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type="media.scrobble",
            playback_media_type="episode",
            media_id="1668",
            duration_seconds=duration,
            view_offset_seconds=offset,
        )

        buffer = live_playback.PLAYBACK_SCROBBLE_BUFFER_SECONDS
        before_expiry = now + timedelta(seconds=remaining + buffer - 1)
        self.assertIsNotNone(
            live_playback.get_user_playback_state(self.user.id, now=before_expiry),
        )

        after_expiry = now + timedelta(seconds=remaining + buffer + 1)
        self.assertIsNone(
            live_playback.get_user_playback_state(self.user.id, now=after_expiry),
        )

    def test_library_filter_rejects_unselected_library(self):
        """Webhook events should be ignored when library is not selected."""
        self.user.plex_webhook_libraries = ["machine-a::1"]
        self.user.save(update_fields=["plex_webhook_libraries"])

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Server": {"uuid": "machine-a"},
            "Metadata": {
                "type": "episode",
                "librarySectionID": "2",
                "grandparentTitle": "Friends",
                "index": 1,
                "parentIndex": 1,
                "Guid": [{"id": "tmdb://85987"}],
            },
        }

        with patch.object(PlexWebhookProcessor, "_process_media") as mock_process_media:
            response = self.client.post(
                self.url,
                data={"payload": json.dumps(payload)},
                format="multipart",
            )

        self.assertEqual(response.status_code, 200)
        mock_process_media.assert_not_called()

    def test_library_filter_rejection_logs_reason(self):
        """Rejected library-filtered events should log the reason at info level."""
        self.user.plex_webhook_libraries = ["machine-a::1"]
        self.user.save(update_fields=["plex_webhook_libraries"])

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Server": {"uuid": "machine-a"},
            "Metadata": {
                "type": "movie",
                "title": "Big Hero 6",
                "librarySectionID": "2",
                "Guid": [{"id": "tmdb://177572"}],
            },
        }

        with self.assertLogs("integrations.webhooks.plex", level="INFO") as captured:
            response = self.client.post(
                self.url,
                data={"payload": json.dumps(payload)},
                format="multipart",
            )

        self.assertEqual(response.status_code, 200)
        joined_logs = "\n".join(captured.output)
        self.assertIn("Ignored Plex webhook event=media.scrobble", joined_logs)
        self.assertIn("payload library machine-a::2 is not selected", joined_logs)

    def test_library_filter_accepts_selected_library(self):
        """Webhook events should be accepted when library is selected."""
        self.user.plex_webhook_libraries = ["machine-a::2"]
        self.user.save(update_fields=["plex_webhook_libraries"])

        payload = {
            "event": "media.scrobble",
            "Account": {"title": "testuser"},
            "Server": {"uuid": "machine-a"},
            "Metadata": {
                "type": "episode",
                "librarySectionID": "2",
                "grandparentTitle": "Friends",
                "index": 1,
                "parentIndex": 1,
                "Guid": [{"id": "tmdb://85987"}],
            },
        }

        with patch.object(PlexWebhookProcessor, "_process_media") as mock_process_media:
            response = self.client.post(
                self.url,
                data={"payload": json.dumps(payload)},
                format="multipart",
            )

        self.assertEqual(response.status_code, 200)
        mock_process_media.assert_called_once()
