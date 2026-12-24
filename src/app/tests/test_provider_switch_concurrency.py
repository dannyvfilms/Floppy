from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import (
    IntegrityError,
    OperationalError,
    connection,
    connections,
    transaction,
)
from django.test import RequestFactory, TransactionTestCase

from api.middleware import ApiJsonErrorMiddleware
from app.db_retry import is_contention_error
from app.fork_services_episode import EpisodeWatchConflictError, create_episode_watch
from app.middleware import DatabaseRetryMiddleware
from app.models import TV, Episode, Item, Season
from app.services import library_migration, sync_lock, tv_switch_decision
from app.tests.test_tv_provider_switch import _show_metadata


class ProviderSwitchConcurrencyTests(TransactionTestCase):
    def _pause_autovacuum(self):
        """Keep PostgreSQL's table maintenance out of the NOWAIT switch lock.

        Autovacuum holds a lock that conflicts with it, so on a busy runner the
        switch under test could report contention that no writer caused.
        """
        if connection.vendor != "postgresql":
            return
        tables = [
            connection.ops.quote_name(model._meta.db_table)
            for model in apps.get_models(include_auto_created=True)
            if model._meta.managed and not model._meta.proxy
        ]

        def alter(clause):
            with connection.cursor() as cursor:
                for table in tables:
                    cursor.execute(f"ALTER TABLE {table} {clause}")

        alter("SET (autovacuum_enabled = false)")
        self.addCleanup(alter, "RESET (autovacuum_enabled)")

    def setUp(self):
        self._pause_autovacuum()
        self.user = get_user_model().objects.create_user(username="switch-owner")
        self.show = Item.objects.create(
            source="tmdb", media_id="101", media_type="tv", title="Show"
        )
        self.tv = TV.objects.create(user=self.user, item=self.show, status="Planning")
        self.metadata = _show_metadata("tvdb", "202", "Show")
        self.enterContext(
            patch("app.providers.tmdb.verified_tvdb_series_id", return_value="202")
        )
        self.enterContext(
            patch("app.providers.tvdb.series_accepts_tmdb_id", return_value=True)
        )
        self.enterContext(patch("app.providers.tvdb.enabled", return_value=True))
        self.enterContext(
            patch("app.providers.tvdb.tv_with_seasons", return_value=self.metadata)
        )
        self.enterContext(
            patch(
                "app.services.metadata_resolution.provider_is_enabled",
                return_value=True,
            )
        )
        self.enterContext(
            patch(
                "app.providers.services.get_media_metadata", return_value=self.metadata
            )
        )
        self.enterContext(patch("events.tasks.reload_calendar.apply_async"))
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=1))

    def submit_writer(self, operation):
        main_connection = connection.connection

        def write():
            try:
                connection.ensure_connection()
                self.assertIsNot(connection.connection, main_connection)
                return operation()
            finally:
                connections.close_all()

        return self.pool.submit(write)

    @staticmethod
    def episode_item(show):
        return Item.objects.create(
            source=show.source,
            media_id=show.media_id,
            media_type="episode",
            season_number=1,
            episode_number=1,
            provider_episode_id="301",
            title="Pilot",
        )

    @staticmethod
    def season_item(show):
        return Item.objects.create(
            source=show.source,
            media_id=show.media_id,
            media_type="season",
            season_number=1,
            title="Season one",
        )

    def existing_preview(self):
        preview = library_migration.preview_tv_provider_switch(self.user, self.show)
        self.assertIsNotNone(preview.plan, preview.missing)
        return preview

    def assert_original_play(self, pk):
        episode = Episode.objects.select_related(
            "item", "related_season__related_tv"
        ).get()
        self.assertEqual(episode.pk, pk)
        self.assertEqual(episode.related_season.user_id, self.user.pk)
        self.assertEqual(episode.related_season.related_tv.item_id, self.show.pk)
        self.assertEqual(
            (
                episode.item.source,
                episode.item.media_id,
                episode.item.provider_episode_id,
            ),
            ("tmdb", "101", "301"),
        )

    def test_play_committed_between_settings_preview_and_recheck_holds_switch(self):
        preview = self.existing_preview()

        def insert():
            with transaction.atomic():
                season = Season.objects.create(
                    user=self.user, related_tv=self.tv, item=self.season_item(self.show)
                )
                result = create_episode_watch(
                    season, self.episode_item(self.show), None, external_id="play-1"
                )
                return result.episode.pk

        play_id = self.submit_writer(insert).result(timeout=20)
        with self.assertRaisesMessage(
            library_migration.LibraryMigrationError, "changed"
        ):
            library_migration.switch_tv_provider(self.user, self.show, prepared=preview)
        self.assert_original_play(play_id)
        self.assertFalse(Item.objects.filter(source="tvdb").exists())

    def test_untracked_item_committed_during_shared_preparation_holds_switch(self):
        self.assertFalse(
            tv_switch_decision.migrate_tv_item_to_tvdb(
                self.show, dry_run=True
            ).reason
        )

        def catalog(*args, **kwargs):
            self.submit_writer(lambda: self.episode_item(self.show)).result(timeout=20)
            return self.metadata

        with patch("app.providers.tvdb.tv_with_seasons", side_effect=catalog):
            result = tv_switch_decision.migrate_tv_item_to_tvdb(self.show)
        self.assertFalse(result.migrated)
        self.assertIn("changed", result.reason)
        self.tv.refresh_from_db()
        self.assertEqual(self.tv.item_id, self.show.pk)
        self.assertEqual(
            Item.objects.get(media_type="episode").provider_episode_id, "301"
        )
        self.assertFalse(Item.objects.filter(source="tvdb").exists())

    def delayed_writer(self, operation, move):
        ready, resume = Event(), Event()

        def writer():
            tv = TV.objects.select_related("item", "user").get(pk=self.tv.pk)
            ready.set()
            if not resume.wait(20):
                self.fail("The provider switch did not release the writer.")
            return operation(tv)

        future = self.submit_writer(writer)
        try:
            self.assertTrue(ready.wait(20))
            move()
        finally:
            resume.set()
        return future.result(timeout=20)

    def test_stale_play_writer_rejects_mixed_season_then_retries_original_once(self):
        preview = self.existing_preview()

        def write(old_tv):
            with (
                self.assertRaisesMessage(
                    IntegrityError, "provider_switch_stale_address"
                ),
                transaction.atomic(),
            ):
                season = Season.objects.create(
                    user=old_tv.user,
                    related_tv=old_tv,
                    item=self.season_item(old_tv.item),
                )
                create_episode_watch(
                    season, self.episode_item(old_tv.item), None, external_id="play-1"
                )
            with transaction.atomic():
                tv = TV.objects.create(user=old_tv.user, item=old_tv.item)
                season = Season.objects.create(
                    user=old_tv.user, related_tv=tv, item=self.season_item(old_tv.item)
                )
                item = self.episode_item(old_tv.item)
                first = create_episode_watch(season, item, None, external_id="play-1")
                repeat = create_episode_watch(season, item, None, external_id="play-1")
            self.assertTrue(first.created)
            self.assertFalse(repeat.created)
            self.assertEqual(repeat.episode.pk, first.episode.pk)
            return first.episode.pk

        pk = self.delayed_writer(
            write,
            lambda: library_migration.switch_tv_provider(
                self.user,
                self.show,
                prepared=preview,
            ),
        )
        self.assert_original_play(pk)
        self.tv.refresh_from_db()
        self.assertEqual(
            (self.tv.item.source, self.tv.provider_switch_origin_id),
            ("tvdb", self.show.pk),
        )

    def test_stale_importer_creates_untracked_item_at_its_original_address(self):
        def move():
            result = tv_switch_decision.migrate_tv_item_to_tvdb(self.show)
            self.assertTrue(result.migrated, result.reason)

        item = self.delayed_writer(lambda tv: self.episode_item(tv.item), move)
        item.refresh_from_db()
        self.assertEqual(
            (item.source, item.media_id, item.provider_episode_id),
            ("tmdb", "101", "301"),
        )
        self.tv.refresh_from_db()
        self.assertEqual(
            (self.tv.item.source, self.tv.provider_switch_origin_id),
            ("tvdb", self.show.pk),
        )
        self.assertFalse(Episode.ratings.exists())

    def test_database_barrier_blocks_importer_inserting_after_the_recheck(self):
        preview = self.existing_preview()
        recheck = library_migration.tv_switch_decision.recheck_switch

        def insert_while_locked():
            with connection.cursor() as cursor:
                if connection.vendor == "sqlite":
                    cursor.execute("PRAGMA busy_timeout = 100")
                else:
                    cursor.execute("SET lock_timeout = '100ms'")
            with self.assertRaises(OperationalError) as blocked:
                self.episode_item(self.show)
            self.assertTrue(is_contention_error(blocked.exception))

        def attempt_after_recheck(decision):
            reason = recheck(decision)
            self.assertFalse(reason, reason)
            self.submit_writer(insert_while_locked).result(timeout=20)
            return reason

        with patch.object(
            library_migration.tv_switch_decision,
            "recheck_switch",
            side_effect=attempt_after_recheck,
        ):
            library_migration.switch_tv_provider(self.user, self.show, prepared=preview)
        item = self.submit_writer(lambda: self.episode_item(self.show)).result(
            timeout=20
        )
        self.assertEqual(item.source, "tmdb")
        self.assertEqual(Item.objects.filter(media_type="episode").count(), 1)

    def test_old_tracker_full_save_cannot_undo_a_switch_or_replace_the_first_origin(
        self,
    ):
        preview = self.existing_preview()

        def write(old_tv):
            old_tv.notes = "edited before the switch"
            with self.assertRaisesMessage(
                IntegrityError, "provider_switch_stale_address"
            ) as conflict:
                old_tv.save()
            for path in ("/api/v1/media/tv/", "/tv/"):
                request = RequestFactory().post(path)
                self.assertIsNone(
                    ApiJsonErrorMiddleware(None).process_exception(
                        request, conflict.exception
                    )
                )
                response = DatabaseRetryMiddleware(None).process_exception(
                    request, conflict.exception
                )
                self.assertEqual(response.status_code, 409)
                self.assertIn(b"PROVIDER_SWITCH_STALE_ADDRESS", response.content)
            old_tv.save(update_fields=["notes"])

        self.delayed_writer(
            write,
            lambda: library_migration.switch_tv_provider(
                self.user,
                self.show,
                prepared=preview,
            ),
        )
        self.tv.refresh_from_db()
        self.assertEqual(
            (self.tv.item.source, self.tv.provider_switch_origin_id),
            ("tvdb", self.show.pk),
        )
        self.assertEqual(self.tv.notes, "edited before the switch")
        loaded_before_return = TV.objects.get(pk=self.tv.pk)
        with (
            patch("app.providers.tvdb.series_tmdb_id", return_value="101"),
            patch(
                "app.providers.services.get_media_metadata",
                return_value=_show_metadata("tmdb", "101", "Show"),
            ),
        ):
            library_migration.switch_tv_provider(self.user, self.tv.item)
        with self.assertRaisesMessage(IntegrityError, "provider_switch_stale_address"):
            loaded_before_return.save()
        self.tv.refresh_from_db()
        self.assertEqual(
            (self.tv.item_id, self.tv.provider_switch_origin_id),
            (self.show.pk, self.show.pk),
        )

    def test_moved_play_replays_original_claims_and_rejects_stale_bulk_insert(self):
        old_season_item = self.season_item(self.show)
        old_episode = self.episode_item(self.show)
        new_show = Item.objects.create(
            source="tvdb", media_id="202", media_type="tv", title="Show"
        )
        self.tv.provider_switch_origin = self.show
        self.tv.item = new_show
        self.tv.save(update_fields=["item", "provider_switch_origin"])
        season = Season.objects.create(
            user=self.user,
            related_tv=self.tv,
            item=self.season_item(new_show),
            provider_switch_origin=old_season_item,
        )
        new_episode = self.episode_item(new_show)
        operation = uuid4()
        saved = Episode.objects.create(
            related_season=season,
            item=new_episode,
            provider_switch_origin=old_episode,
            external_id="play-1",
            watch_operation_id=operation,
        )
        original_tv = TV.objects.create(user=self.user, item=self.show)
        fresh_season = Season.objects.create(
            user=self.user, related_tv=original_tv, item=old_season_item
        )
        for addressed_season in (season, fresh_season):
            for claim in ({"external_id": "play-1"}, {"watch_operation_id": operation}):
                replay = create_episode_watch(
                    addressed_season, old_episode, None, **claim
                )
                self.assertFalse(replay.created)
                self.assertEqual(replay.episode.pk, saved.pk)
        with self.assertRaises(EpisodeWatchConflictError):
            create_episode_watch(season, old_episode, None)
        with (
            self.assertRaisesMessage(IntegrityError, "provider_switch_stale_address"),
            transaction.atomic(),
        ):
            Episode.ratings.bulk_create(
                [Episode(related_season=season, item=old_episode)]
            )
        self.assertEqual(
            list(Episode.ratings.values_list("pk", "item_id")),
            [(saved.pk, new_episode.pk)],
        )

    def test_second_switch_cannot_commit_between_full_save_address_check_and_update(
        self,
    ):
        switched = library_migration.switch_tv_provider(self.user, self.show)
        self.tv.refresh_from_db()
        with (
            patch("app.providers.tvdb.series_tmdb_id", return_value="101"),
            patch(
                "app.providers.services.get_media_metadata",
                return_value=_show_metadata("tmdb", "101", "Show"),
            ),
        ):
            preview = library_migration.preview_tv_provider_switch(self.user, switched)
            self.assertIsNotNone(preview.plan, preview.missing)

            def try_reverse():
                with connection.cursor() as cursor:
                    if connection.vendor == "sqlite":
                        cursor.execute("PRAGMA busy_timeout = 100")
                with self.assertRaises(OperationalError) as blocked:
                    library_migration.switch_tv_provider(
                        self.user, switched, prepared=preview
                    )
                self.assertTrue(is_contention_error(blocked.exception))

            check_address = sync_lock.check_tracker_address

            def after_check(tracker, fields):
                check_address(tracker, fields)
                if tracker is self.tv:
                    self.submit_writer(try_reverse).result(timeout=20)

            self.tv.notes = "later edit"
            with patch.object(
                sync_lock, "check_tracker_address", side_effect=after_check
            ):
                self.tv.save()
            self.tv.refresh_from_db()
            self.assertEqual(
                (self.tv.item_id, self.tv.notes), (switched.pk, "later edit")
            )
            library_migration.switch_tv_provider(self.user, switched)
        self.tv.refresh_from_db()
        self.assertEqual((self.tv.item_id, self.tv.notes), (self.show.pk, "later edit"))
