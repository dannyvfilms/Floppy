"""Upgrade existing viewer records and exercise the installed address guards."""

import os
from importlib import import_module
from unittest import skipIf

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


@skipIf(os.environ.get("FLOPPY_TEST_FAST_DB") == "1", "Requires migration replay")
class ProviderSwitchUpgradeTests(TransactionTestCase):
    """An upgrade preserves the original library and protects subsequent moves."""

    def test_sqlite_install_replaces_an_existing_trigger(self):
        if connection.vendor != "sqlite":
            self.skipTest("SQLite trigger replacement")
        migration = import_module("app.migrations.0236_identity_database_triggers")
        with connection.schema_editor() as editor:
            editor.execute("DROP TRIGGER floppy_identity_detach")
            editor.execute(
                "CREATE TRIGGER floppy_identity_detach BEFORE DELETE ON app_item "
                "BEGIN SELECT 1; END"
            )
            migration.install(None, editor)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = %s",
                ["floppy_identity_detach"],
            )
            self.assertIn("UPDATE app_floppyidentity", cursor.fetchone()[0])

    def test_existing_library_and_guard_survive_reinstallation(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        before = [("app", "0234_videoplay_sources")]
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        old = executor.migrate(before).apps
        owner = old.get_model("users", "User").objects.create(username="switch-upgrade")
        item = old.get_model("app", "Item").objects
        show = item.create(
            source="tmdb", media_id="401", media_type="tv", library_media_type="tv"
        )
        season = item.create(
            source="tmdb",
            media_id="401",
            media_type="season",
            library_media_type="season",
            season_number=1,
        )
        episode = item.create(
            source="tmdb",
            media_id="401",
            media_type="episode",
            library_media_type="episode",
            season_number=1,
            episode_number=2,
            provider_episode_id="12",
        )
        movie_item = item.create(
            source="tmdb",
            media_id="501",
            media_type="movie",
            library_media_type="movie",
        )
        anime_item = item.create(
            source="mal",
            media_id="601",
            media_type="anime",
            library_media_type="anime",
            format="Movie",
        )
        tv = old.get_model("app", "TV").objects.create(
            user=owner, item=show, notes="My show"
        )
        parent = old.get_model("app", "Season").objects.create(
            user=owner, item=season, related_tv=tv
        )
        rating = old.get_model("app", "Episode").objects.create(
            related_season=parent,
            item=episode,
            rating_only=True,
            score=8,
        )
        movie = old.get_model("app", "Movie").objects.create(
            user=owner, item=movie_item
        )
        movie_play = old.get_model("app", "MoviePlay").objects.create(movie=movie)
        anime = old.get_model("app", "Anime").objects.create(
            user=owner, item=anime_item
        )
        for _ in range(2):
            executor = MigrationExecutor(connection)
            executor.migrate(latest)
            new = executor.loader.project_state(latest).apps
            tracker = new.get_model("app", "TV").objects.get(pk=tv.pk)
            self.assertEqual(
                (tracker.user_id, tracker.item_id, tracker.notes),
                (owner.pk, show.pk, "My show"),
            )
            self.assertIsNone(tracker.provider_switch_origin_id)
            episode_model = new.get_model("app", "Episode")
            row = episode_model._base_manager.get(pk=rating.pk)
            self.assertEqual(
                (row.item_id, row.related_season_id, row.rating_only, row.score),
                (episode.pk, parent.pk, True, 8),
            )
            identities = new.get_model("app", "FloppyIdentity").objects
            ep_identity = identities.get(item_id=episode.pk)
            movie_identity = identities.get(item_id=movie_item.pk)
            anime_identity = identities.get(item_id=anime_item.pk)
            with transaction.atomic():
                tracker.provider_switch_origin_id = show.pk
                tracker.save(update_fields=["provider_switch_origin_id"])
                with (
                    self.assertRaisesMessage(
                        IntegrityError, "provider_switch_stale_address"
                    ),
                    transaction.atomic(),
                ):
                    new.get_model("app", "TV").objects.filter(pk=tv.pk).update(
                        provider_switch_origin=None
                    )
                episode_model._base_manager.filter(pk=rating.pk).update(
                    provider_switch_origin_id=episode.pk
                )
                with (
                    self.assertRaisesMessage(
                        IntegrityError, "provider_switch_stale_address"
                    ),
                    transaction.atomic(),
                ):
                    episode_model._base_manager.filter(pk=rating.pk).update(
                        provider_switch_origin=None
                    )
                for model_name, row_pk, identity_pk in (
                    ("Episode", rating.pk, ep_identity.pk),
                    ("MoviePlay", movie_play.pk, movie_identity.pk),
                    ("Anime", anime.pk, anime_identity.pk),
                ):
                    manager = new.get_model("app", model_name)._base_manager
                    manager.filter(pk=row_pk).update(
                        addressed_identity_id=identity_pk,
                        selected_edition_id=identity_pk,
                    )
                    with (
                        self.assertRaisesMessage(
                            IntegrityError, "immutable manual watch address"
                        ),
                        transaction.atomic(),
                    ):
                        manager.filter(pk=row_pk).update(addressed_identity=None)
                    with (
                        self.assertRaisesMessage(
                            IntegrityError, "immutable manual watch address"
                        ),
                        transaction.atomic(),
                    ):
                        manager.filter(pk=row_pk).update(selected_edition=None)
                transaction.set_rollback(True)
            MigrationExecutor(connection).migrate(before)
