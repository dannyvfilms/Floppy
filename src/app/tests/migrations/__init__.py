import os
import sqlite3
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
    if connection.vendor == "sqlite":
        with (
            TemporaryDirectory() as directory,
            use_database_file(Path(directory) / "history.sqlite3"),
        ):
            yield
        return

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
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(empty_database())
        cls.apps = MigrationExecutor(connection).migrate(cls.migrate_from).apps
        super().setUpClass()


class RollbackExecutor(MigrationExecutor):
    """Unapply migrations without rendering every historical model first.

    Django renders all models before the first migration it unapplies, then
    reloads most of them again for each later migration, only to have the states
    ready. With this many related models that is most of a rollback's time. Here
    a state renders when an operation asks for its models. The operations, their
    order and the resulting schema are Django's own; applying is untouched.
    """

    def _migrate_all_backwards(self, plan, full_plan, fake):
        remaining = {migration for migration, _ in plan}
        applied = {
            self.loader.graph.nodes[key]
            for key in self.loader.applied_migrations
            if key in self.loader.graph.nodes
        }
        states = {}
        state = self._create_project_state()
        for migration, _ in full_plan:
            if not remaining:
                break
            if migration in remaining:
                states[migration] = state
                state = migration.mutate_state(state, preserve=True)
                remaining.remove(migration)
            elif migration in applied:
                migration.mutate_state(state, preserve=False)

        last = plan[-1][0]
        for migration, _ in plan:
            before = states[migration] if migration is last else states.pop(migration)
            self.unapply_migration(before, migration, fake=fake)
            applied.remove(migration)

        state = states[last]
        state.__dict__.pop("apps", None)
        for migration, _ in full_plan[[m for m, _ in full_plan].index(last) :]:
            if migration in applied:
                migration.mutate_state(state, preserve=False)
        return state


def _sqlite_copy(source, destination=None):
    """Copy a whole SQLite database, by default into a new in-memory one."""
    destination = destination or sqlite3.connect(":memory:", check_same_thread=False)
    source.backup(destination)
    return destination


def roll_back(case, targets):
    """Roll the test database back to ``targets`` until ``case`` ends.

    Returns the project state there. The rollback runs for real once per test
    class and target. On SQLite, later tests start from a copy of its result and
    the cleanup restores the database as it was, rather than replaying every
    migration to get there. Other databases roll back and forward each time.
    """
    connection.ensure_connection()
    if connection.vendor != "sqlite":
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        case.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        return RollbackExecutor(connection).migrate(targets)

    original = _sqlite_copy(connection.connection)

    def restore():
        connection.ensure_connection()
        _sqlite_copy(original, connection.connection)
        original.close()

    case.addCleanup(restore)
    cls = type(case)
    if "_rollbacks" not in cls.__dict__:
        cls._rollbacks = {}
        cls.addClassCleanup(delattr, cls, "_rollbacks")
    key = tuple(targets)
    if key in cls._rollbacks:
        saved, state = cls._rollbacks[key]
        _sqlite_copy(saved, connection.connection)
    else:
        state = RollbackExecutor(connection).migrate(targets)
        state.__dict__.pop("apps", None)
        cls._rollbacks[key] = _sqlite_copy(connection.connection), state
    # A clone, so one test's models cannot reach the next.
    return state.clone()
