from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import OperationalError
from django.test import TestCase
from django.utils import timezone
from psycopg.errors import LockNotAvailable

from app.interactive_requests import INTERACTIVE_REQUEST_CACHE_KEY
from app.models import (
    TV,
    Episode,
    EpisodeOrder,
    EpisodeOrderChange,
    Item,
    MetadataBackfillField,
    MetadataBackfillState,
    Season,
    Status,
)
from app.services import library_migration
from app.services import tv_switch_decision as migration
from app.tasks_tv_provider_migration import migrate_tv_shows_to_preferred_provider_task


class TvProviderMigrationTests(TestCase):
    def setUp(self):
        cache.delete(INTERACTIVE_REQUEST_CACHE_KEY)
        self.user = get_user_model().objects.create_user(username="viewer")
        self.show = Item.objects.create(
            media_id="1396",
            source="tmdb",
            media_type="tv",
            title="Breaking Bad",
            provider_external_ids={"tvdb_id": "81189"},
        )
        self.tracker = TV.objects.create(
            item=self.show,
            user=self.user,
            status=Status.PLANNING.value,
        )
        self.enterContext(patch("app.providers.tvdb.enabled", return_value=True))
        self.enterContext(
            patch("app.providers.tvdb.series_accepts_tmdb_id", return_value=True)
        )
        self.crosswalk = self.enterContext(
            patch("app.providers.tmdb.verified_tvdb_series_id", return_value="81189"),
        )
        self.metadata = {
            "source": "tvdb",
            "media_type": "tv",
            "media_id": "81189",
            "title": "Breaking Bad (TVDB)",
            "image": "https://example.com/show.jpg",
        }
        self.lookup = self.enterContext(
            patch("app.providers.tvdb.tv_with_seasons", return_value=self.metadata),
        )

    def destination(self):
        return Item.objects.create(
            source="tvdb",
            media_type="tv",
            media_id="81189",
            title="Existing title",
        )

    def add_play(self):
        season_item = Item.objects.create(
            media_id="1396",
            source="tmdb",
            media_type="season",
            season_number=1,
            title="Season one",
        )
        season = Season.objects.create(
            item=season_item,
            related_tv=self.tracker,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        episode = Item.objects.create(
            media_id="1396",
            source="tmdb",
            media_type="episode",
            season_number=1,
            episode_number=1,
            provider_episode_id="111",
            title="Pilot",
            original_title="Pilot Original",
            localized_title="Pilot Localized",
        )
        return Episode.objects.create(related_season=season, item=episode)

    def test_a_short_postgres_lock_is_waited_out(self):
        busy = OperationalError("busy")
        busy.__cause__ = LockNotAvailable()
        for locks, moved in (([busy] * 6, False), ([busy, None], True)):
            with (
                self.subTest(moved=moved),
                patch.object(migration, "lock_switch_inventory", side_effect=locks),
                patch("app.db_retry.time.sleep"),
            ):
                result = migration.migrate_tv_item_to_tvdb(self.show)
                self.assertEqual(result.migrated, moved, result.reason)
                self.assertEqual("Another write" in result.reason, not moved)

    def test_moves_all_trackers_and_retains_the_source_listing(self):
        other = get_user_model().objects.create_user(username="other viewer")
        other_tracker = TV.objects.create(
            item=self.show, user=other, status=Status.PAUSED.value
        )
        with (
            patch.object(
                migration.history_cache, "invalidate_history_cache"
            ) as history,
            patch.object(migration.statistics_cache, "invalidate_all_statistics_days"),
            patch("events.tasks.reload_calendar.apply_async"),
        ):
            with self.captureOnCommitCallbacks(execute=True):
                result = migration.migrate_tv_item_to_tvdb(self.show)
            self.assertCountEqual(
                [call.args[0] for call in history.call_args_list],
                [self.user.pk, other.pk],
            )
        self.assertTrue(result.migrated, result.reason)
        self.crosswalk.assert_called_once_with("1396")
        target = Item.objects.get(source="tvdb", media_id="81189", media_type="tv")
        self.assertEqual(
            (target.title, target.image),
            (self.metadata["title"], self.metadata["image"]),
        )
        self.show.refresh_from_db()
        self.assertEqual((self.show.source, self.show.media_id), ("tmdb", "1396"))
        self.assertCountEqual(
            TV.objects.values_list(
                "pk", "user_id", "status", "item_id", "provider_switch_origin_id"
            ),
            [
                (
                    self.tracker.pk,
                    self.user.pk,
                    Status.PLANNING.value,
                    target.pk,
                    self.show.pk,
                ),
                (
                    other_tracker.pk,
                    other.pk,
                    Status.PAUSED.value,
                    target.pk,
                    self.show.pk,
                ),
            ],
        )

    def test_existing_destination_keeps_its_shared_metadata(self):
        target = self.destination()
        result = migration.migrate_tv_item_to_tvdb(self.show, existing_only=True)
        self.assertTrue(result.migrated, result.reason)
        self.tracker.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual(self.tracker.item_id, target.pk)
        self.assertEqual(target.title, "Existing title")
        self.assertTrue(Item.objects.filter(pk=self.show.pk, source="tmdb").exists())

    def test_separate_anime_bucket_stays_on_tmdb(self):
        other_items = [
            Item.objects.create(
                media_id="1396",
                source="tmdb",
                media_type=kind,
                library_media_type="anime",
                season_number=1,
                episode_number=number,
                title="Anime",
            ).pk
            for kind, number in [("season", None), ("episode", 1)]
        ]
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertTrue(result.migrated, result.reason)
        self.assertEqual(
            Item.objects.filter(pk__in=other_items, source="tmdb").count(), 2
        )

    def test_coordinate_match_cannot_replace_an_episode_identity_or_title(self):
        play = self.add_play()
        before = play.item
        self.metadata["season/1"] = {
            "episodes": [{"episode_number": 1, "name": "Another pilot"}]
        }
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        play.refresh_from_db()
        self.assertEqual(play.item_id, before.pk)
        self.assertEqual(
            (play.item.source, play.item.provider_episode_id), ("tmdb", "111")
        )
        self.assertEqual(
            (play.item.title, play.item.original_title, play.item.localized_title),
            ("Pilot", "Pilot Original", "Pilot Localized"),
        )

    def test_missing_episode_does_not_pin_the_show(self):
        play = self.add_play()
        self.metadata["season/1"] = {"episodes": [{"episode_number": 2}]}
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.show.refresh_from_db()
        self.assertIsNone(self.show.metadata_migration_pinned_at)
        self.assertTrue(
            Episode.objects.filter(pk=play.pk, item_id=play.item_id).exists()
        )

    def test_existing_destination_child_keeps_its_own_details(self):
        self.destination()
        play = self.add_play()
        dest_season = Item.objects.create(
            media_id="81189",
            source="tvdb",
            media_type="season",
            season_number=1,
            title="Season",
        )
        dest_episode = Item.objects.create(
            media_id="81189",
            source="tvdb",
            media_type="episode",
            season_number=1,
            episode_number=1,
            title="Existing pilot",
            provider_episode_id="222",
        )
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        play.refresh_from_db()
        self.assertEqual(play.item.provider_episode_id, "111")
        dest_episode.refresh_from_db()
        self.assertEqual(
            (dest_episode.title, dest_episode.provider_episode_id),
            ("Existing pilot", "222"),
        )
        self.assertTrue(Item.objects.filter(pk=dest_season.pk, source="tvdb").exists())

    def test_conflicting_tracker_for_one_owner_holds_every_viewer(self):
        other = get_user_model().objects.create_user(username="other owner")
        TV.objects.create(item=self.show, user=other, status=Status.PAUSED.value)
        TV.objects.create(
            item=self.destination(), user=other, status=Status.COMPLETED.value
        )
        before = list(
            TV.objects.order_by("pk").values_list("pk", "item_id", "user_id", "status")
        )
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.assertTrue(result.reason)
        self.assertEqual(
            list(
                TV.objects.order_by("pk").values_list(
                    "pk", "item_id", "user_id", "status"
                )
            ),
            before,
        )

    def test_cached_crosswalk_without_provider_assertion_stays_pending(self):
        self.crosswalk.return_value = None
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.lookup.assert_not_called()
        self.show.refresh_from_db()
        self.assertIsNone(self.show.metadata_migration_pinned_at)

    def test_wrong_entity_type_in_the_destination_response_holds_the_show(self):
        self.metadata["media_type"] = "movie"
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.assertFalse(Item.objects.filter(source="tvdb").exists())

    def test_outage_preserves_source_and_does_not_pin(self):
        self.lookup.side_effect = requests.Timeout
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.show.refresh_from_db()
        self.assertIsNone(self.show.metadata_migration_pinned_at)
        self.assertTrue(TV.objects.filter(pk=self.tracker.pk, item=self.show).exists())

    def test_skips_grouped_anime_items(self):
        self.show.library_media_type = "anime"
        self.show.save(update_fields=["library_media_type"])
        result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.crosswalk.assert_not_called()

    def test_late_failure_rolls_back_the_entire_shared_move(self):
        other = get_user_model().objects.create_user(username="second owner")
        TV.objects.create(item=self.show, user=other, status=Status.PLANNING.value)
        transfer = library_migration.transfer_tv_tracking

        def fail_second(user, *args, **kwargs):
            if user.pk == other.pk:
                raise library_migration.LibraryMigrationError("The source changed.")
            return transfer(user, *args, **kwargs)

        with (
            self.captureOnCommitCallbacks() as callbacks,
            patch.object(
                library_migration, "transfer_tv_tracking", side_effect=fail_second
            ),
        ):
            result = migration.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.assertEqual(result.reason, "The source changed.")
        self.assertEqual(
            TV.objects.filter(item=self.show, provider_switch_origin=None).count(), 2
        )
        self.assertFalse(Item.objects.filter(source="tvdb").exists())
        self.assertEqual(callbacks, [])

    def test_worker_reconsiders_a_previously_pinned_show_when_evidence_returns(self):
        self.user.tv_metadata_source_default = "tvdb"
        self.user.tv_auto_move_to_default_provider = True
        self.user.save(
            update_fields=[
                "tv_metadata_source_default",
                "tv_auto_move_to_default_provider",
            ]
        )
        self.show.metadata_migration_pinned_at = timezone.now()
        self.show.save(update_fields=["metadata_migration_pinned_at"])
        self.crosswalk.return_value = None
        first = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual(first["skipped"], 1)
        state = MetadataBackfillState.objects.get(
            item=self.show, field=MetadataBackfillField.TVDB_MIGRATION
        )
        self.assertFalse(state.give_up)
        self.assertGreater(state.next_retry_at, timezone.now())
        self.crosswalk.return_value = "81189"
        state.next_retry_at = timezone.now()
        state.save(update_fields=["next_retry_at"])
        second = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual(second["migrated"], 1)
        self.tracker.refresh_from_db()
        self.assertEqual(
            (self.tracker.item.source, self.tracker.provider_switch_origin_id),
            ("tvdb", self.show.pk),
        )

    def test_worker_moves_only_viewers_who_opt_in_to_tvdb(self):
        self.user.tv_metadata_source_default = "tvdb"
        self.user.tv_auto_move_to_default_provider = True
        self.user.save(
            update_fields=["tv_metadata_source_default", "tv_auto_move_to_default_provider"]
        )
        users = get_user_model().objects
        other = users.create_user(
            username="viewer without opt-in",
            tv_metadata_source_default="tvdb",
            tv_auto_move_to_default_provider=False,
        )
        opted_in = users.create_user(
            username="another opted-in viewer",
            tv_metadata_source_default="tvdb",
            tv_auto_move_to_default_provider=True,
        )
        order = EpisodeOrder.objects.create(
            show=self.show, provider="tvdb", series_id="81189",
            key="dvd", label="DVD order", revision="dvd-revision",
        )
        retained = TV.objects.create(
            item=self.show, user=other, active_episode_order=order,
        )
        ordered_season = Item.objects.create(
            source="tvdb", media_id=order.media_id, media_type="season",
            season_number=1, episode_order=order, title="DVD season",
        )
        Season.all_objects.bulk_create([
            Season(user=other, related_tv=retained, item=ordered_season),
        ])
        EpisodeOrderChange.objects.create(user=other, tv=retained, order=order)
        TV.objects.create(item=self.destination(), user=other)
        moved = TV.objects.create(item=self.show, user=opted_in)

        result = migrate_tv_shows_to_preferred_provider_task()

        self.assertEqual((result["migrated"], result["remaining"]), (1, 0))
        for tracker in (self.tracker, moved):
            tracker.refresh_from_db()
            self.assertEqual(tracker.item.source, "tvdb")
        retained.refresh_from_db()
        self.assertEqual(retained.item_id, self.show.pk)
        self.assertIsNone(retained.provider_switch_origin_id)
        self.assertEqual(retained.active_episode_order_id, order.pk)
        self.assertTrue(Season.all_objects.filter(related_tv=retained, item=ordered_season).exists())

    def test_worker_holds_all_viewers_when_last_opt_in_is_withdrawn(self):
        other = get_user_model().objects.create_user(username="viewer without opt-in")
        TV.objects.create(item=self.show, user=other, status=Status.PLANNING.value)
        self.user.tv_metadata_source_default = "tvdb"
        self.user.tv_auto_move_to_default_provider = True
        self.user.save(
            update_fields=[
                "tv_metadata_source_default",
                "tv_auto_move_to_default_provider",
            ]
        )

        def withdraw_during_fetch(*args):
            self.user.tv_auto_move_to_default_provider = False
            self.user.save(update_fields=["tv_auto_move_to_default_provider"])
            return self.metadata

        self.lookup.side_effect = withdraw_during_fetch
        result = migrate_tv_shows_to_preferred_provider_task()
        self.assertEqual((result["migrated"], result["skipped"]), (0, 1))
        self.assertEqual(
            TV.objects.filter(item=self.show, provider_switch_origin=None).count(), 2
        )
        self.assertFalse(Item.objects.filter(source="tvdb").exists())
