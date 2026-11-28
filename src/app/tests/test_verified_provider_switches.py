"""Exercise provider switches from official response fixtures through saved plays."""

from io import StringIO
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    TV,
    Episode,
    EpisodeEvidenceManifest,
    Item,
    MetadataBackfillField,
    MetadataBackfillState,
    Season,
    Status,
    WatchState,
)
from app.providers import tmdb, tvdb
from app.signals import suppress_media_change_side_effects
from app.tasks_tv_provider_migration import migrate_tv_shows_to_preferred_provider_task


class VerifiedProviderSwitchTests(TestCase):
    """Separate copies of a library exercise the actual preview and write entry points."""

    addresses = {"tmdb": ("1396", "62085"), "tvdb": ("81189", "349232")}

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user(
            username="viewer",
            tv_metadata_source_default="tvdb",
            tv_auto_move_to_default_provider=True,
        )
        self.client.force_login(self.user)
        self.outage = False
        self.withdrawn = False
        self.episode_imdb_id = None
        self.duplicate_tvdb_id = False
        self.tvdb_order = "Aired Order"
        self.tvdb_episode_number = 1
        self.did_detail = []
        self.collecting = False
        self.enterContext(patch("app.providers.tvdb.enabled", return_value=True))
        self.enterContext(
            patch(
                "app.services.metadata_resolution.provider_is_enabled",
                return_value=True,
            )
        )
        self.enterContext(
            patch.object(tmdb.services, "api_request", side_effect=self.tmdb_response)
        )
        self.enterContext(
            patch.object(tvdb, "_request", side_effect=self.tvdb_response)
        )

    def tmdb_response(self, source, method, url, **kwargs):
        self.assert_worker_fetch_outside_transaction()
        self.assertEqual((source, method), ("tmdb", "GET"))
        path = url.removeprefix(tmdb.base_url)
        if path == "/tv/1396/external_ids":
            return {"id": 1396, "tvdb_id": 81189}
        episode = {
            "id": 62085,
            "show_id": 1396,
            "name": "Pilot",
            "season_number": 1,
            "episode_number": 1,
            "air_date": "2008-01-20",
            "runtime": 58,
            "vote_count": 0,
            "still_path": None,
            "overview": "",
        }
        if path == "/tv/1396/season/1/episode/1":
            self.did_detail.append(("tmdb", 62085))
            if self.outage:
                raise requests.Timeout("fixture provider outage")
            self.assertIn("external_ids", kwargs["params"]["append_to_response"])
            return {
                **episode,
                "credits": {"crew": [], "cast": []},
                "external_ids": {
                    "tvdb_id": None if self.withdrawn else 349232,
                    "imdb_id": self.episode_imdb_id,
                },
            }
        season = {
            "id": 3572,
            "name": "Season 1",
            "season_number": 1,
            "episode_count": 1,
            "air_date": "2008-01-20",
            "poster_path": None,
            "vote_average": 0,
            "overview": "",
            "episodes": [episode],
        }
        if path == "/tv/1396/season/1/external_ids":
            return {"id": 3572, "tvdb_id": 30272}
        self.assertEqual(path, "/tv/1396")
        return {
            "id": 1396,
            "name": "Breaking Bad",
            "original_name": "Breaking Bad",
            "poster_path": None,
            "overview": "",
            "genres": [],
            "vote_count": 0,
            "vote_average": 0,
            "number_of_seasons": 1,
            "number_of_episodes": 1,
            "seasons": [season],
            "production_companies": [],
            "production_countries": [],
            "spoken_languages": [],
            "first_air_date": "2008-01-20",
            "last_air_date": "2008-01-20",
            "status": "Ended",
            "episode_run_time": [58],
            "external_ids": {"id": 1396, "tvdb_id": 81189},
            "season/1": season,
            "season/1/external_ids": {"id": 3572, "tvdb_id": 30272},
        }

    def tvdb_response(self, path, **_kwargs):
        self.assert_worker_fetch_outside_transaction()
        season = {
            "id": 30272,
            "seriesId": 81189,
            "number": 1,
            "name": "Season 1",
            "type": {"id": 1, "name": self.tvdb_order},
        }
        episode = {
            "id": 349232,
            "seriesId": 81189,
            "seasonNumber": 1,
            "number": self.tvdb_episode_number,
            "name": "Pilot",
            "aired": "2008-01-20",
            "seasons": [season],
        }
        if path == "series/81189/extended":
            return {
                "data": {
                    "id": 81189,
                    "name": "Breaking Bad",
                    "seasons": [season],
                    "remoteIds": [{"sourceName": "TheMovieDB.com", "id": "1396"}],
                }
            }
        if path == "seasons/30272/extended":
            episodes = [episode]
            if self.duplicate_tvdb_id:
                episodes.append({**episode, "number": 2})
            return {"data": {**season, "episodes": episodes}}
        if path == "episodes/349232/extended":
            self.did_detail.append(("tvdb", 349232))
            return {"data": {**episode, "remoteIds": []}}
        if path in {
            "series/81189/episodes/default",
            "series/81189/episodes/default/eng",
        }:
            return {"data": {"episodes": [episode]}, "links": {"next": None}}
        if "/translations/" in path:
            return {"data": {}}
        raise AssertionError(f"Unexpected TVDB fixture request: {path}")

    def assert_worker_fetch_outside_transaction(self):
        if self.collecting:
            self.assertTrue(
                all(block._from_testcase for block in connection.atomic_blocks)
            )

    def library(self, source, *, log_watch=False):
        media_id, native = self.addresses[source]
        other = "tvdb" if source == "tmdb" else "tmdb"
        address = {"source": source, "media_id": media_id}
        with suppress_media_change_side_effects():
            show = Item.objects.create(
                **address,
                media_type="tv",
                title="Breaking Bad",
                provider_external_ids={f"{other}_id": self.addresses[other][0]},
            )
            tracker = TV.objects.create(
                item=show, user=self.user, status=Status.PLANNING.value
            )
            season = Season.objects.create(
                item=Item.objects.create(
                    **address, media_type="season", season_number=1, title="Season 1"
                ),
                related_tv=tracker,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
        if log_watch:
            return show, season.watch(1, timezone.now()).episode
        return show, Episode.objects.create(
            related_season=season,
            item=Item.objects.create(
                **address,
                media_type="episode",
                season_number=1,
                episode_number=1,
                title="Pilot",
                provider_episode_id=native,
            ),
        )

    def observe_through_provider_adapters(self):
        tmdb.tv_with_seasons("1396", [1], refresh_evidence=True)
        tvdb.tv_with_seasons("81189", [1], refresh_evidence=True)
        tmdb.episode("1396", 1, 1, refresh_evidence=True)
        tvdb.episode("81189", 1, 1, refresh_evidence=True)

    def assert_transfer(self, play, original_item, target):
        play.refresh_from_db()
        self.assertEqual(Episode.ratings.count(), 1)
        self.assertEqual(play.related_season.user_id, self.user.pk)
        self.assertEqual(play.provider_switch_origin_id, original_item)
        self.assertEqual(
            (play.item.source, play.item.media_id, play.item.provider_episode_id),
            (target, *self.addresses[target]),
        )
        source = "tvdb" if target == "tmdb" else "tmdb"
        self.assertTrue(
            Item.objects.filter(
                pk=original_item,
                source=source,
                media_id=self.addresses[source][0],
                provider_episode_id=self.addresses[source][1],
            ).exists()
        )
        self.assertFalse(
            WatchState.objects.filter(
                user=self.user, item_id=original_item, watched=True
            ).exists()
        )
        self.assertTrue(
            WatchState.objects.filter(
                user=self.user, item=play.item, watched=True, play_count=1
            ).exists()
        )

    def test_worker_collects_evidence_withdraws_and_retries(self):
        _, play = self.library("tmdb")
        original = play.item_id
        self.observe_through_provider_adapters()
        self.withdrawn = True
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual((result["skipped"], result["migrated"]), (1, 0))
        state = MetadataBackfillState.objects.get(
            field=MetadataBackfillField.TVDB_MIGRATION
        )
        self.assertFalse(state.give_up)
        self.assertEqual(Episode.ratings.get(pk=play.pk).item_id, original)
        self.withdrawn = False
        self.outage = True
        state.next_retry_at = timezone.now()
        state.save(update_fields=["next_retry_at"])
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual((result["skipped"], result["migrated"]), (1, 0))
        self.outage = False
        state.next_retry_at = timezone.now()
        state.save(update_fields=["next_retry_at"])
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual((result["skipped"], result["migrated"]), (1, 0))
        self.assertEqual(Episode.ratings.get(pk=play.pk).item_id, original)
        # Replaying the exact withdrawn document could be an old provider cache.
        # A new official observation now corroborates the pair with its IMDb ID.
        self.episode_imdb_id = "tt0959621"
        state.next_retry_at = timezone.now()
        state.save(update_fields=["next_retry_at"])
        result = migrate_tv_shows_to_preferred_provider_task()
        state.refresh_from_db()
        self.assertEqual(result["migrated"], 1, (result, state.last_error))
        self.assertIn(("tmdb", 62085), self.did_detail)
        self.assertIn(("tvdb", 349232), self.did_detail)
        self.assert_transfer(play, original, "tvdb")

    def test_worker_populates_a_cold_library_from_the_two_official_adapters(self):
        _, play = self.library("tmdb", log_watch=True)
        self.assertEqual(play.item.provider_episode_id, "62085")
        original = play.item_id
        self.assertFalse(
            EpisodeEvidenceManifest.objects.filter(subject="episode:1").exists()
        )
        self.collecting = True
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual(result["migrated"], 1)
        self.assertIn(("tmdb", 62085), self.did_detail)
        self.assertIn(("tvdb", 349232), self.did_detail)
        self.assert_transfer(play, original, "tvdb")
        self.assertEqual(
            play.related_season.related_tv.item.provider_external_ids,
            {"tmdb_id": "1396", "tvdb_id": "81189"},
        )

    def test_worker_holds_a_duplicate_native_id_after_a_previously_clean_read(self):
        _, play = self.library("tmdb")
        original = play.item_id
        self.observe_through_provider_adapters()
        self.duplicate_tvdb_id = True
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual((result["skipped"], result["migrated"]), (1, 0))
        self.assertEqual(Episode.ratings.get(pk=play.pk).item_id, original)

    def test_worker_uses_the_verified_destination_number(self):
        _, play = self.library("tmdb")
        original = play.item_id
        self.tvdb_episode_number = 8
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual(result["migrated"], 1)
        self.assert_transfer(play, original, "tvdb")
        self.assertEqual(play.item.episode_number, 8)

    def test_worker_does_not_use_an_alternate_edition_for_the_standard_order(self):
        _, play = self.library("tmdb")
        original = play.item_id
        self.tvdb_order = "DVD Order"
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual((result["skipped"], result["migrated"]), (1, 0))
        self.assertEqual(Episode.ratings.get(pk=play.pk).item_id, original)

    def test_cli_previews_then_moves_a_verified_play(self):
        _, play = self.library("tmdb")
        original = play.item_id
        Item.objects.create(
            source="tvdb", media_id="81189", media_type="tv", title="Breaking Bad"
        )
        self.observe_through_provider_adapters()
        calls = list(self.did_detail)
        manifests = EpisodeEvidenceManifest.objects.order_by("pk").values_list(
            "pk", "revision", "started_at", "current", "valid"
        )
        before = list(manifests)
        preview = StringIO()
        call_command("merge_duplicate_provider_items", stdout=preview)
        self.assertIn("Would merge: Breaking Bad", preview.getvalue())
        self.assertEqual(Episode.ratings.get(pk=play.pk).item_id, original)
        self.assertEqual(list(manifests.all()), before)
        output = StringIO()
        call_command("merge_duplicate_provider_items", "--apply", stdout=output)
        self.assertIn("Merged: Breaking Bad", output.getvalue())
        self.assertEqual(self.did_detail, calls)
        self.assert_transfer(play, original, "tvdb")

    def check_settings(self, source, target):
        show, play = self.library(source)
        original = play.item_id
        self.observe_through_provider_adapters()
        calls = list(self.did_detail)
        url = reverse("switch_tv_provider", args=[show.pk])
        preview = self.client.get(url)
        switch = preview.context["switch"]
        self.assertIsNotNone(switch.plan, switch.missing)
        revision = preview.context["tv_provider_switch_props"]["model"][
            "switchRevision"
        ]
        self.assertEqual(
            self.client.post(url, {"switch_revision": revision}).status_code, 302
        )
        self.assertEqual(self.did_detail, calls)
        self.assert_transfer(play, original, target)

    def test_forward_settings_switch(self):
        self.check_settings("tmdb", "tvdb")

    def test_reverse_settings_switch(self):
        self.check_settings("tvdb", "tmdb")
