"""Upgrade and roll back display metadata on an existing video library."""

import os
from unittest import skipIf

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase


@skipIf(os.environ.get("FLOPPY_TEST_FAST_DB") == "1", "Requires migration replay")
class MetadataObservationUpgradeTests(TransactionTestCase):
    """Display metadata tables and user preferences survive upgrade and rollback."""

    def test_existing_address_and_owner_survive_upgrade_and_rollback(self):
        before = [
            ("app", "0234_videoplay_sources"),
            ("users", "0159_custom_rating_scales"),
        ]
        after = [
            ("app", "0237_backfill_floppy_identities"),
            ("users", "0160_metadata_field_preferences"),
        ]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        owner = old.get_model("users", "User").objects.create(username="metadata-owner")
        item = old.get_model("app", "Item").objects.create(
            media_type="movie", library_media_type="movie", source="tmdb", media_id="90"
        )

        apps = MigrationExecutor(connection).migrate(after).apps
        address = apps.get_model("app", "FloppyIdentity").objects.get(item_id=item.pk)
        users = apps.get_model("users", "User").objects
        observations = apps.get_model("app", "MetadataObservation").objects
        overrides = apps.get_model("app", "MetadataFieldOverride").objects
        self.assertEqual(users.get(pk=owner.pk).metadata_field_preferences, {})
        source = {"item_id": item.pk, "provider": "tmdb", "requested_language": "en-us"}
        observations.create(**source, fields={"title": "Hello"})
        with self.assertRaises(IntegrityError), transaction.atomic():
            observations.create(**source)
        observations.create(**(source | {"requested_language": "fr"}))
        override = {"identity_id": address.pk, "field": "title", "value": ""}
        overrides.create(user_id=owner.pk, **override)
        with self.assertRaises(IntegrityError), transaction.atomic():
            overrides.create(user_id=owner.pk, **override)
        other = users.create(username="metadata-other")
        overrides.create(user_id=other.pk, **override)
        choices = {"default": ["tmdb"], "fields": {}, "hidden_ratings": ["imdb"]}
        users.filter(pk=owner.pk).update(metadata_field_preferences=choices)
        MigrationRecorder(connection).record_unapplied(*after[1])
        recovered = MigrationExecutor(connection).migrate(after).apps
        self.assertEqual(
            recovered.get_model("users", "User")
            .objects.get(pk=owner.pk)
            .metadata_field_preferences,
            choices,
        )
        self.assertEqual(users.get(pk=other.pk).metadata_field_preferences, {})

        rollback = MigrationExecutor(connection)
        rollback.migrate(before)
        rolled_back = rollback.loader.project_state(before).apps
        self.assertTrue(
            rolled_back.get_model("users", "User").objects.filter(pk=owner.pk).exists()
        )
        self.assertTrue(
            rolled_back.get_model("app", "Item").objects.filter(pk=item.pk).exists()
        )
        with connection.cursor() as cursor:
            tables = connection.introspection.table_names(cursor)
            columns = connection.introspection.get_table_description(
                cursor, "users_user"
            )
        self.assertNotIn("app_metadataobservation", tables)
        self.assertNotIn("app_metadatafieldoverride", tables)
        self.assertNotIn("app_floppyidentity", tables)
        self.assertNotIn(
            "metadata_field_preferences", [column.name for column in columns]
        )

        restored = MigrationExecutor(connection).migrate(after).apps
        restored_address = restored.get_model("app", "FloppyIdentity").objects.get(
            item_id=item.pk
        )
        restored_observations = restored.get_model("app", "MetadataObservation").objects
        restored_overrides = restored.get_model("app", "MetadataFieldOverride").objects
        restored_observations.create(**source)
        restored_overrides.create(
            user_id=owner.pk,
            identity_id=restored_address.pk,
            field="title",
            value="",
        )
        restored.get_model("app", "Item").objects.get(pk=item.pk).delete()
        archived = restored.get_model("app", "FloppyIdentity").objects.get(
            pk=restored_address.pk
        )
        self.assertIsNone(archived.item_id)
        self.assertFalse(restored_observations.filter(item_id=item.pk).exists())
        self.assertEqual(
            restored_overrides.get(identity_id=restored_address.pk).value, ""
        )
