"""Exercise a real partially upgraded library and a restarted address backfill."""

import os
from importlib import import_module
from types import SimpleNamespace
from unittest import skipIf
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from app.models import Item


@skipIf(os.environ.get("FLOPPY_TEST_FAST_DB") == "1", "Requires migration replay")
class IdentityUpgradeTests(TransactionTestCase):
    def test_restart_keeps_writes_during_upgrade_and_previously_published_uuids(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        before = [("app", "0235_provider_independent_identity_schema")]
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        items = old.get_model("app", "Item").objects
        addresses = old.get_model("app", "FloppyIdentity").objects
        existing = [
            items.create(
                media_type="movie",
                library_media_type="movie",
                source="tmdb",
                media_id=f"early-{i}",
                title="Before upgrade",
            )
            for i in range(2)
        ]
        unknown = items.create(
            media_type="anime",
            library_media_type="anime",
            source="mal",
            media_id="untyped",
            title="Unknown format",
        )
        self.assertFalse(
            addresses.filter(item_id__in=[i.pk for i in existing]).exists()
        )
        MigrationExecutor(connection).migrate(
            [("app", "0236_identity_database_triggers")]
        )
        current = items.create(
            media_type="episode",
            library_media_type="episode",
            source="tvdb",
            media_id="during",
            season_number=0,
            episode_number=1,
            title="New special",
        )
        current_id = addresses.get(item_id=current.pk).pk
        migration = import_module("app.migrations.0237_backfill_floppy_identities")
        blocks = []

        def interrupt(execute, sql, params, many, context):
            if sql.startswith("INSERT INTO app_floppyidentity"):
                if blocks:
                    msg = "interrupted after one committed page"
                    raise RuntimeError(msg)
                blocks.append(params)
            return execute(sql, params, many, context)

        with (
            patch.object(migration, "BATCH", 1),
            connection.execute_wrapper(interrupt),
            self.assertRaises(RuntimeError),
        ):
            migration.backfill(old, SimpleNamespace(connection=connection))
        previous_id = addresses.get(item_id=existing[0].pk).pk
        self.assertFalse(addresses.filter(item_id=existing[1].pk).exists())
        with self.assertLogs(migration.__name__, level="WARNING") as log:
            MigrationExecutor(connection).migrate(latest)
        self.assertIn("1 anime Items await a known format", " ".join(log.output))
        self.assertFalse(addresses.filter(item_id=unknown.pk).exists())
        items.filter(pk=unknown.pk).update(format="Movie")
        self.assertEqual(addresses.get(item_id=unknown.pk).kind, "movie")
        self.assertEqual(addresses.get(item_id=existing[0].pk).pk, previous_id)
        self.assertEqual(addresses.get(item_id=current.pk).pk, current_id)
        self.assertEqual(
            addresses.get(item_id=existing[1].pk).original_title, "Before upgrade"
        )
