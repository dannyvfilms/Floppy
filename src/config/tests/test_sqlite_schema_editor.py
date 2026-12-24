import copy
from unittest.mock import patch

from django.db import connections
from django.test import SimpleTestCase

from config.sqlite_backend.base import DatabaseWrapper


class ScopedSchemaEditorTests(SimpleTestCase):
    def setUp(self):
        settings_dict = copy.deepcopy(connections["default"].settings_dict)
        settings_dict.update(
            ENGINE="config.sqlite_backend",
            NAME=":memory:",
            OPTIONS={"transaction_mode": "IMMEDIATE"},
        )
        self.db = DatabaseWrapper(settings_dict, alias="schema-editor-test")
        connections[self.db.alias] = self.db
        self.addCleanup(self._close)
        with self.db.cursor() as cursor:
            cursor.execute("CREATE TABLE t (id integer PRIMARY KEY, v integer)")
            cursor.execute("INSERT INTO t (v) VALUES (1)")

    def _close(self):
        self.db.close()
        del connections[self.db.alias]

    def _foreign_key_scans(self, work):
        return len(self._checks(work))

    def _checks(self, work):
        """Return the table lists passed to each foreign-key check."""
        # Patched on the class: a check set on the connection is a migration's
        # own override, which the editor deliberately leaves to Django.
        with patch.object(
            DatabaseWrapper,
            "check_constraints",
            autospec=True,
            side_effect=DatabaseWrapper.check_constraints,
        ) as check:
            with self.db.schema_editor() as editor:
                work(editor)
        return [
            call.args[1] if len(call.args) > 1 else None
            for call in check.call_args_list
        ]

    def test_index_only_migration_skips_foreign_key_scan(self):
        def work(editor):
            editor.execute('CREATE INDEX "t_v_idx" ON "t" ("v")')
            editor.execute('DROP INDEX "t_v_idx"')

        self.assertEqual(self._foreign_key_scans(work), 0)
        self.assertTrue(self.db.features.supports_foreign_keys)
        self.assertTrue(self.db.connection.execute("PRAGMA foreign_keys").fetchone()[0])

    def test_migration_record_insert_keeps_scan_skipped(self):
        def work(editor):
            editor.execute('CREATE INDEX "t_v_idx" ON "t" ("v")')
            with self.db.cursor() as cursor:
                cursor.execute("CREATE TABLE django_migrations (id integer)")
                cursor.execute("INSERT INTO django_migrations (id) VALUES (1)")

        self.assertEqual(self._foreign_key_scans(work), 0)

    def test_table_change_keeps_foreign_key_scan(self):
        def work(editor):
            editor.execute('CREATE INDEX "t_v_idx" ON "t" ("v")')
            editor.execute("CREATE TABLE u (id integer PRIMARY KEY)")

        self.assertEqual(self._foreign_key_scans(work), 1)

    def test_row_change_keeps_foreign_key_scan(self):
        def work(editor):
            editor.execute('CREATE INDEX "t_v_idx" ON "t" ("v")')
            with self.db.cursor() as cursor:
                cursor.execute("UPDATE t SET v = 2")

        self.assertEqual(self._foreign_key_scans(work), 1)

    def test_failed_migration_still_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with self.db.schema_editor() as editor:
                editor.execute('CREATE INDEX "t_v_idx" ON "t" ("v")')
                raise RuntimeError
        with self.db.cursor() as cursor:
            cursor.execute("SELECT name FROM sqlite_master WHERE name = 't_v_idx'")
            self.assertEqual(cursor.fetchall(), [])

    def test_check_covers_touched_and_referencing_tables_only(self):
        with self.db.cursor() as cursor:
            cursor.execute("CREATE TABLE other (id integer PRIMARY KEY)")
            cursor.execute(
                "CREATE TABLE child (id integer PRIMARY KEY, "
                "t_id integer REFERENCES t (id))"
            )

        def work(editor):
            with self.db.cursor() as cursor:
                cursor.execute("DELETE FROM t")

        self.assertEqual(self._checks(work), [["child", "t"]])

    def test_new_empty_table_checks_only_itself(self):
        def work(editor):
            editor.execute("CREATE TABLE fresh (id integer PRIMARY KEY)")

        self.assertEqual(self._checks(work), [["fresh"]])

    def test_table_rebuild_checks_the_rebuilt_table(self):
        from django.db import models

        class Rebuilt(models.Model):
            v = models.IntegerField()
            flag = models.BooleanField(default=False)

            class Meta:
                app_label = "config"
                db_table = "t"

            def __str__(self):
                return "rebuilt"

        def work(editor):
            editor.add_field(Rebuilt, Rebuilt._meta.get_field("flag"))

        self.assertEqual(self._checks(work), [["t"]])

    def test_unclassified_statement_falls_back_to_full_scan(self):
        def work(editor):
            with self.db.cursor() as cursor:
                cursor.execute(
                    "CREATE TRIGGER trg AFTER INSERT ON t BEGIN SELECT 1; END"
                )

        self.assertEqual(self._checks(work), [None])

    def test_scoped_check_still_catches_a_dangling_key(self):
        from django.db import IntegrityError

        with self.db.cursor() as cursor:
            cursor.execute(
                "CREATE TABLE child (id integer PRIMARY KEY, "
                "t_id integer REFERENCES t (id))"
            )
        with self.assertRaises(IntegrityError):
            with self.db.schema_editor():
                with self.db.cursor() as cursor:
                    cursor.execute("INSERT INTO child (t_id) VALUES (999)")

    def test_failed_migration_skips_the_scan(self):
        with patch.object(DatabaseWrapper, "check_constraints") as check:
            with self.assertRaises(RuntimeError):
                with self.db.schema_editor() as editor:
                    editor.execute("CREATE TABLE fresh (id integer PRIMARY KEY)")
                    raise RuntimeError
        check.assert_not_called()

    def test_existing_trigger_falls_back_to_full_scan(self):
        # A trigger's writes never reach the statement trace.
        with self.db.cursor() as cursor:
            cursor.execute("CREATE TABLE child (id integer PRIMARY KEY, t_id integer)")
            cursor.execute(
                "CREATE TRIGGER trg AFTER INSERT ON t "
                "BEGIN INSERT INTO child (t_id) VALUES (999); END"
            )

        def work(editor):
            with self.db.cursor() as cursor:
                cursor.execute("INSERT INTO t (v) VALUES (2)")

        self.assertEqual(self._checks(work), [None])

    def test_schema_qualified_name_falls_back_to_full_scan(self):
        def work(editor):
            with self.db.cursor() as cursor:
                cursor.execute("INSERT INTO main.t (v) VALUES (2)")

        self.assertEqual(self._checks(work), [None])

    def test_quoted_name_with_punctuation_falls_back_to_full_scan(self):
        def work(editor):
            editor.execute('CREATE TABLE "a b" (id integer PRIMARY KEY)')

        self.assertEqual(self._checks(work), [None])
