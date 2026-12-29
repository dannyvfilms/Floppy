from contextlib import contextmanager, nullcontext
from unittest.mock import Mock, patch

from rest_framework.response import Response

from api import fork_views_playback
from api.fork_views_playback import AmbiguousEpisode, EpisodeAddress
from app import live_playback
from app.models import TV, Episode, Item, PlaybackProgress, Season

from .base import FloppyApiTestCase


class TvdbScrobbleFallbackTests(FloppyApiTestCase):
    def setUp(self):
        super().setUp()
        self.show = Item.objects.create(
            media_type="tv",
            source="tvdb",
            media_id="451479",
            title="Ranma ½ (2024)",
            library_media_type="tv",
            provider_external_ids={"tvdb_id": "451479", "tmdb_id": "259140"},
        )
        self.tv = TV.objects.create(
            user=self.user1,
            item=self.show,
            status="In progress",
        )
        self.season_item = Item.objects.create(
            media_type="season",
            source="tvdb",
            media_id="451479",
            title="Ranma ½ (2024)",
            library_media_type="season",
            season_number=2,
        )
        self.season = Season.objects.create(
            user=self.user1,
            item=self.season_item,
            related_tv=self.tv,
            status="In progress",
        )
        self.episode_item = Item.objects.create(
            media_type="episode",
            source="tvdb",
            media_id="451479",
            title="Ranmas Schwäche",
            library_media_type="episode",
            season_number=2,
            episode_number=1,
            provider_episode_id="10862517",
        )

    def payload(self, ids, coordinate_source=None):
        data = {
            "action": "stop",
            "media_type": "episode",
            "ids": ids,
            "series_title": "Ranma ½ (2024)",
            "title": "Ranmas Schwäche",
            "season_number": 2,
            "episode_number": 1,
            "position_seconds": 100,
            "duration_seconds": 1200,
            "completed": True,
        }
        if coordinate_source:
            data["coordinate_source"] = coordinate_source
        return data

    def request(
        self,
        data,
        direct_origin=None,
        find_response=None,
        catalogue_conflict=False,
        catalogue_listed=False,
        real_catalogue=False,
        method="post",
        endpoint="api_scrobble",
    ):
        catalogue = Mock()
        catalogue.revisions = []
        catalogue.identity.side_effect = (
            (lambda _coord, _native_id=None, **_kwargs: (None, True))
            if catalogue_conflict
            else (
                lambda _coord, native_id=None, **_kwargs: (
                    (native_id, False) if native_id else (None, False)
                )
            )
        )
        if catalogue_listed:
            catalogue.identity.side_effect = lambda _coord, native_id=None, **_kwargs: (
                native_id or "10862517",
                False,
            )
            catalogue.foreign_id.return_value = (None, False)
            catalogue.claimants = {}
            catalogue.addresses = {}
        metadata = {
            "tvdb_id": "451479",
            "season/2": {
                "episodes": [
                    {
                        "episode_number": 1,
                        "provider_episode_id": "10862517",
                    }
                ]
            },
        }
        if find_response is None:
            find_response = {"tv_results": [], "tv_episode_results": []}
        live_event = Mock()
        self.live_event = live_event
        with (
            patch("app.providers.tmdb.find", return_value=find_response),
            patch("app.providers.tvdb.enabled", return_value=True),
            patch("app.providers.tvdb.series_tmdb_id", return_value="259140"),
            patch("app.providers.tvdb.series_accepts_tmdb_id", return_value=True),
            patch(
                "app.providers.tvdb.episode_by_id",
                return_value=direct_origin,
            ),
            patch(
                "app.providers.tvdb.tv_with_seasons",
                side_effect=lambda series_id, _seasons, **_kwargs: (
                    metadata if str(series_id) == "451479" else {}
                ),
            ),
            patch(
                "app.providers.tmdb.verified_tvdb_series_id",
                return_value="999999",
            ),
            (
                nullcontext()
                if real_catalogue
                else patch(
                    "api.fork_views_playback.EpisodeCatalogue",
                    return_value=catalogue,
                )
            ),
            patch(
                "api.fork_views_scrobble.live_playback.apply_playback_event",
                new=live_event,
            ),
        ):
            return self.call_api(
                method,
                endpoint,
                payload=data,
                headers=self.auth_headers,
            )

    def assert_recorded_on_tvdb_episode(self, response):
        self.assertEqual(response.status_code, 200, response.data)
        play = Episode.objects.get(
            related_season=self.season,
            item=self.episode_item,
        )
        self.assertEqual(play.item.source, "tvdb")
        self.assertEqual(play.item.provider_episode_id, "10862517")

    def test_tvdb_series_id_uses_native_tvdb_v4_episode(self):
        response = self.request(
            self.payload({"tvdb": "451479"}, coordinate_source="tvdb"),
            find_response={
                "tv_results": [{"id": 259140}],
                "tv_episode_results": [],
            },
        )

        self.assert_recorded_on_tvdb_episode(response)

    def test_tvdb_series_id_works_before_the_show_is_catalogued(self):
        response = self.request(
            self.payload({"tvdb": "451479"}, coordinate_source="tvdb"),
            find_response={
                "tv_results": [{"id": 259140}],
                "tv_episode_results": [],
            },
            real_catalogue=True,
        )

        self.assert_recorded_on_tvdb_episode(response)

    def test_provider_preference_finds_a_tvdb_show_without_a_stored_tmdb_id(self):
        self.show.provider_external_ids = {"tvdb_id": "451479"}
        self.show.save(update_fields=["provider_external_ids"])

        with patch(
            "app.providers.tmdb.verified_tvdb_series_id", return_value="451479"
        ):
            response = self.call_api(
                "get",
                "api_provider_preference",
                params={"tmdb": "259140"},
                headers=self.auth_headers,
            )

        self.assertEqual(response.json(), {"preferred_provider": "tvdb"})

    def test_tvdb_series_id_already_catalogued_keeps_native_id(self):
        response = self.request(
            self.payload({"tvdb": "451479"}, coordinate_source="tvdb"),
            find_response={
                "tv_results": [{"id": 259140}],
                "tv_episode_results": [],
            },
            catalogue_listed=True,
        )

        self.assert_recorded_on_tvdb_episode(response)

    def test_tvdb_series_id_start_updates_native_now_playing(self):
        data = self.payload({"tvdb": "451479"}, coordinate_source="tvdb")
        data.update({"action": "start", "completed": False})

        response = self.request(
            data,
            find_response={
                "tv_results": [{"id": 259140}],
                "tv_episode_results": [],
            },
        )

        self.assertEqual(response.status_code, 200, response.data)
        kwargs = self.live_event.call_args.kwargs
        self.assertEqual(kwargs["event_type"], "media.play")
        self.assertEqual(kwargs["source"], "tvdb")
        self.assertEqual(kwargs["media_id"], "451479")

    def test_tvdb_series_id_ignores_unrelated_tmdb_episode_collision(self):
        data = self.payload({"tvdb": "451479"}, coordinate_source="tvdb")
        data.update(
            {
                "completed": False,
                "position_seconds": 240,
                "duration_seconds": 1464,
            }
        )
        response = self.request(
            data,
            find_response={
                "tv_results": [{"id": 259140}],
                "tv_episode_results": [
                    {
                        "id": 123456,
                        "show_id": 999999,
                        "season_number": 9,
                        "episode_number": 9,
                    }
                ],
            },
        )

        self.assertEqual(response.status_code, 200, response.data)
        progress = PlaybackProgress.objects.get(
            user=self.user1,
            item=self.episode_item,
        )
        self.assertEqual(progress.position_seconds, 240)
        self.assertFalse(progress.completed)
        self.assertFalse(Episode.objects.filter(related_season=self.season).exists())

    def test_seek_progress_uses_native_tvdb_address(self):
        tmdb_show = Item.objects.create(
            media_type="tv",
            source="tmdb",
            media_id="259140",
            title="Ranma ½ (2024)",
            provider_external_ids={"tmdb_id": "259140", "tvdb_id": "451479"},
        )
        TV.objects.create(user=self.user1, item=tmdb_show, status="In progress")
        response = self.request(
            {
                "media_type": "episode",
                "ids": {"tvdb": "451479"},
                "series_title": "Ranma ½ (2024)",
                "season_number": 2,
                "episode_number": 1,
                "coordinate_source": "tvdb",
                "position_seconds": 240,
                "duration_seconds": 1464,
                "completed": False,
            },
            method="put",
            endpoint="api_playback_progress",
            find_response={
                "tv_results": [{"id": 259140}],
                "tv_episode_results": [
                    {
                        "id": 123456,
                        "show_id": 999999,
                        "season_number": 9,
                        "episode_number": 9,
                    }
                ],
            },
        )

        self.assertEqual(response.status_code, 200, response.data)
        progress = PlaybackProgress.objects.get(
            user=self.user1,
            item=self.episode_item,
        )
        self.assertEqual(progress.position_seconds, 240)

    def test_seek_progress_updates_only_the_existing_now_playing_card(self):
        now = live_playback._now_ts()
        live_playback.set_user_playback_state(
            self.user1.id,
            {
                "event_type": "media.play",
                "media_type": "episode",
                "media_id": "451479",
                "source": "tvdb",
                "title": "Ranmas Schwäche",
                "series_title": "Ranma ½ (2024)",
                "season_number": 2,
                "episode_number": 1,
                "view_offset_seconds": 60,
                "duration_seconds": 1200,
                "started_at_ts": now - 120,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now - 120,
                "expires_at_ts": now + 3600,
                "image": "https://example.com/ranma.jpg",
                "image_source": "primary",
            },
        )
        self.addCleanup(live_playback.clear_user_playback_state, self.user1.id)
        payload = {
            "media_type": "episode",
            "ids": {"tvdb": "451479"},
            "series_title": "Ranma ½ (2024)",
            "season_number": 2,
            "episode_number": 1,
            "coordinate_source": "tvdb",
            "position_seconds": 240,
            "duration_seconds": 1464,
            "completed": False,
        }

        response = self.request(
            payload,
            method="put",
            endpoint="api_playback_progress",
        )

        self.assertEqual(response.status_code, 200, response.data)
        state = live_playback.get_user_playback_state(self.user1.id)
        self.assertEqual(state["view_offset_seconds"], 240)
        self.assertEqual(state["duration_seconds"], 1464)
        self.assertEqual(state["status"], live_playback.PLAYBACK_STATUS_PLAYING)
        card = live_playback.build_home_playback_card(self.user1)
        self.assertEqual(card["offset_seconds"], 240)
        self.assertEqual(card["duration_seconds"], 1464)

        live_playback.clear_user_playback_state(self.user1.id)
        response = self.request(
            {**payload, "position_seconds": 300},
            method="put",
            endpoint="api_playback_progress",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(live_playback.peek_user_playback_state(self.user1.id))

    def test_progress_write_conflict_retries_native_tvdb_address(self):
        original = EpisodeAddress("259140", 2, 1, "tmdb-episode")
        fallback = EpisodeAddress(
            "451479",
            2,
            1,
            "10862517",
            source="tvdb",
        )

        @contextmanager
        def for_write(address, _user):
            if address is original:
                raise AmbiguousEpisode
            yield address

        with (
            patch(
                "api.fork_views_playback.resume_episode_address",
                return_value=original,
            ),
            patch(
                "api.fork_views_playback.tvdb_fallback_address",
                return_value=fallback,
            ) as fallback_resolver,
            patch.object(EpisodeAddress, "for_write", new=for_write),
        ):
            response = self.request(
                {
                    "media_type": "episode",
                    "ids": {"tvdb": "451479"},
                    "season_number": 2,
                    "episode_number": 1,
                    "coordinate_source": "tvdb",
                    "position_seconds": 240,
                    "duration_seconds": 1464,
                    "completed": False,
                },
                method="put",
                endpoint="api_playback_progress",
            )

        self.assertEqual(response.status_code, 200, response.data)
        fallback_resolver.assert_called_once()

    def test_progress_write_conflict_retries_after_rollback(self):
        original = EpisodeAddress("259140", 2, 1, "tmdb-episode")
        fallback = EpisodeAddress(
            "451479",
            2,
            1,
            "10862517",
            source="tvdb",
        )
        upsert = fork_views_playback.upsert_playback_progress
        calls = 0

        def conflict_then_write(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise AmbiguousEpisode
            return upsert(*args, **kwargs)

        with (
            patch(
                "api.fork_views_playback.resume_episode_address",
                return_value=original,
            ),
            patch(
                "api.fork_views_playback.tvdb_fallback_address",
                return_value=fallback,
            ) as fallback_resolver,
            patch.object(EpisodeAddress, "item", return_value=self.episode_item),
            patch(
                "api.fork_views_playback.upsert_playback_progress",
                side_effect=conflict_then_write,
            ),
        ):
            response = self.request(
                {
                    "media_type": "episode",
                    "ids": {"tvdb": "451479"},
                    "season_number": 2,
                    "episode_number": 1,
                    "coordinate_source": "tvdb",
                    "position_seconds": 240,
                    "duration_seconds": 1464,
                    "completed": False,
                },
                method="put",
                endpoint="api_playback_progress",
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(calls, 2)
        fallback_resolver.assert_called_once()
        progress = PlaybackProgress.objects.get(
            user=self.user1,
            item=self.episode_item,
        )
        self.assertEqual(progress.position_seconds, 240)

    def test_direct_tvdb_v4_episode_id_uses_native_tvdb_address(self):
        response = self.request(
            self.payload({"tvdb": "10862517"}),
            direct_origin={
                "episode_id": 10862517,
                "series_id": 451479,
                "season_number": 2,
                "episode_number": 1,
            },
        )

        self.assert_recorded_on_tvdb_episode(response)

    def test_tvdb_series_id_creates_missing_episode_item(self):
        self.episode_item.delete()

        response = self.request(
            self.payload({"tvdb": "451479"}, coordinate_source="tvdb")
        )

        self.assertEqual(response.status_code, 200, response.data)
        item = Item.objects.get(
            source="tvdb",
            media_id="451479",
            media_type="episode",
            season_number=2,
            episode_number=1,
        )
        self.assertEqual(item.provider_episode_id, "10862517")
        self.assertTrue(
            Episode.objects.filter(related_season=self.season, item=item).exists()
        )

    def test_write_time_conflict_retries_with_native_tvdb_address(self):
        original = EpisodeAddress("259140", 2, 1, "tmdb-episode")
        fallback = EpisodeAddress(
            "451479",
            2,
            1,
            "10862517",
            source="tvdb",
        )

        @contextmanager
        def for_write(address, _user):
            yield address

        with (
            patch(
                "api.fork_views_scrobble._scrobble_episode_address",
                return_value=original,
            ),
            patch.object(EpisodeAddress, "for_write", new=for_write),
            patch(
                "api.fork_views_playback.tvdb_fallback_address",
                return_value=fallback,
            ) as fallback_resolver,
            patch(
                "api.fork_views_scrobble.ScrobbleView._apply_verified_episode",
                side_effect=[
                    AmbiguousEpisode,
                    Response({"detail": "accepted"}, status=200),
                ],
            ) as apply_verified,
        ):
            response = self.call_api(
                "post",
                "api_scrobble",
                payload=self.payload({"tvdb": "451479"}, coordinate_source="tvdb"),
                headers=self.auth_headers,
            )

        self.assertEqual(response.status_code, 200, response.data)
        fallback_resolver.assert_called_once()
        self.assertEqual(apply_verified.call_count, 2)
        self.assertIs(apply_verified.call_args.args[2], fallback)

    def test_conflicting_tvdb_observation_remains_a_conflict(self):
        response = self.request(
            self.payload({"tvdb": "451479"}, coordinate_source="tvdb"),
            catalogue_conflict=True,
        )

        self.assertEqual(response.status_code, 409, response.data)
        self.assertFalse(Episode.objects.filter(related_season=self.season).exists())

    def test_additional_tmdb_identity_does_not_bypass_conflict_check(self):
        response = self.request(
            self.payload(
                {"tvdb": "451479", "tmdb": "259140"},
                coordinate_source="tvdb",
            )
        )

        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data["code"], "ambiguous_episode")
        self.assertFalse(Episode.objects.filter(related_season=self.season).exists())

    def test_tvdb_series_id_binds_existing_unbound_episode_item(self):
        self.episode_item.provider_episode_id = ""
        self.episode_item.save(update_fields=["provider_episode_id"])
        response = self.request(
            self.payload({"tvdb": "451479"}, coordinate_source="tvdb"),
            find_response={
                "tv_results": [{"id": 259140}],
                "tv_episode_results": [],
            },
            catalogue_listed=True,
        )

        self.assert_recorded_on_tvdb_episode(response)
        self.episode_item.refresh_from_db()
        self.assertEqual(self.episode_item.provider_episode_id, "10862517")

    def test_tvdb_play_of_a_show_tracked_under_tmdb_is_translated(self):
        self.tv.delete()
        show = Item.objects.create(
            media_type="tv",
            source="tmdb",
            media_id="259140",
            title="Ranma ½ (2024)",
            provider_external_ids={"tvdb_id": "451479"},
        )
        TV.objects.create(user=self.user1, item=show, status="In progress")
        translated = EpisodeAddress("259140", 1, 3)

        with (
            patch.object(
                fork_views_playback,
                "_resume_episode_address_via_tmdb",
                return_value=translated,
            ),
            patch.object(fork_views_playback, "tvdb_fallback_address") as native,
        ):
            address = fork_views_playback.resume_episode_address(
                {"tvdb": "451479"}, 1, 3, "tvdb", self.user1
            )

        self.assertIs(address, translated)
        native.assert_not_called()

    def test_rating_from_the_other_provider_uses_the_mapped_episode(self):
        with patch(
            "api.fork_views_metadata.match_episode", return_value=(2, 1, "x")
        ), patch(
            "app.providers.tmdb.verified_tvdb_series_id", return_value="451479"
        ), patch(
            "app.providers.services.get_media_metadata",
            return_value={
                "title": "Ranma",
                "image": "",
                "episodes": [{"episode_number": 1}],
                "season/2": {"episodes": [{"episode_number": 1}]},
            },
        ):
            response = self.call_api(
                "patch",
                "api_media_episode_score",
                args=("tv", "tmdb", "259140", 1, 8),
                payload={"score": 7},
                headers=self.auth_headers,
            )

        self.assertEqual(response.status_code, 200, response.data)
        rated = Episode.ratings.get(related_season=self.season, score=7)
        self.assertEqual(rated.item.episode_number, 1)
