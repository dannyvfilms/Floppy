"""Run data-migration tests with the model registry and schema they were written for."""

import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipIf
from uuid import uuid4

from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase

from app.tests.sqlite_writes import use_database_file


@contextmanager
def empty_database():
    """Isolate an old forward migration from the test runner's current schema."""
    if connection.vendor == "sqlite":
        with (
            TemporaryDirectory() as directory,
            use_database_file(Path(directory) / "history.sqlite3"),
        ):
            yield
        return

    # Some old PostgreSQL migrations inspect constraint names across schemas.
    original = connections["default"]
    database = f"test_history_{uuid4().hex}"
    quoted_name = original.ops.quote_name(database)
    historical = original.copy()
    historical.settings_dict["NAME"] = database
    historical.settings_dict["OPTIONS"].pop("pool", None)
    with original.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE {quoted_name} TEMPLATE template0")
    try:
        connections["default"] = historical
        yield
    finally:
        connections["default"] = original
        historical.close()
        with original.cursor() as cursor:
            cursor.execute(f"DROP DATABASE {quoted_name}")


@skipIf(os.environ.get("FLOPPY_TEST_FAST_DB") == "1", "Requires migration replay")
class HistoricalSchemaTestCase(TestCase):
    """Use one historical schema for a class of transaction-isolated fixture tests."""

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(empty_database())
        cls.apps = MigrationExecutor(connection).migrate(cls.migrate_from).apps
        super().setUpClass()
