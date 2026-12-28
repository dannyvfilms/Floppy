import re

from django.db import OperationalError
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.backends.sqlite3.base import DatabaseWrapper as SQLiteDatabaseWrapper
from django.db.backends.sqlite3.features import (
    DatabaseFeatures as SQLiteDatabaseFeatures,
)
from django.db.backends.sqlite3.schema import (
    DatabaseSchemaEditor as SQLiteDatabaseSchemaEditor,
)
from django.db.models.fields.tuple_lookups import TupleIn
from django.db.models.lookups import In
from django.db.models.sql.where import WhereNode
from django.utils.functional import cached_property

# SQLite refuses an expression more than 1000 levels deep, and each term of a
# flat ``a OR b OR c`` adds a level ("Expression tree is too large").
_MAX_TERMS = 500


def _grouped_where(node, compiler, connection):
    """Compile a long AND/OR chain as parenthesised groups, so it stays shallow."""
    if len(node.children) > _MAX_TERMS:
        groups = [
            node.create(node.children[i : i + _MAX_TERMS], node.connector)
            for i in range(0, len(node.children), _MAX_TERMS)
        ]
        node = node.create(groups, node.connector, node.negated)
    return node.as_sql(compiler, connection)


def _tuple_in(node, compiler, connection):
    """Compile a one-column tuple IN as a plain ``column IN (...)``.

    Django 5.2 writes it as ``column = a OR column = b OR ...`` on SQLite, and
    every foreign-key ``prefetch_related`` goes through it (#2646).
    """
    if node.rhs_is_direct_value() and len(node.lhs) == 1:
        (column,) = node.lhs
        return compiler.compile(In(column, [value for (value,) in node.rhs]))
    return node.as_sql(compiler, connection)


# Django picks ``as_sqlite`` over ``as_sql`` for SQLite connections only.
WhereNode.as_sqlite = _grouped_where
TupleIn.as_sqlite = _tuple_in


class DatabaseFeatures(SQLiteDatabaseFeatures):
    """Keep capability detection independent of SQLite's writer lock."""

    @cached_property
    def supports_json_field(self):
        """Probe JSON without taking IMMEDIATE's write lock for a SELECT.

        Django 5.2 wraps this in atomic() and treats every OperationalError,
        including a busy database, as missing JSON support. A standalone
        SQLite SELECT needs no transaction wrapper; operational failures must
        remain visible instead of being cached as a capability result.
        """
        with self.connection.cursor() as cursor:
            try:
                cursor.execute('SELECT JSON(\'{"a": "b"}\')')
                cursor.fetchone()
            except OperationalError as error:
                if str(error).lower() == "no such function: json":
                    return False
                raise
        return True


# One whole, unqualified identifier. A schema-qualified (``main.t``) or quoted
# name with punctuation does not match, so the statement is unclassified and
# gets the full scan instead of being scoped to a fragment of the name.
_NAME = r'(?:"(\w+)"|`(\w+)`|\[(\w+)\]|(\w+))(?=[\s(,;]|$)'
# Statements that read, control transactions or only add or drop an index
# change no row and no foreign key.
_NO_EFFECT = re.compile(
    r"\s*(SELECT|SAVEPOINT|RELEASE|BEGIN|COMMIT|ROLLBACK|PRAGMA|"
    r"CREATE\s+(UNIQUE\s+)?INDEX|DROP\s+INDEX)\b",
    re.IGNORECASE,
)
# Statements that change one table (or two, for a rename). Group 1 and the
# optional group 2 are the table names.
_TOUCHES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\s*CREATE\s+(?:TEMP\w*\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{_NAME}",
        rf"\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?{_NAME}",
        rf"\s*ALTER\s+TABLE\s+{_NAME}(?:\s+RENAME\s+TO\s+{_NAME})?",
        rf"\s*(?:INSERT|REPLACE)\s+(?:OR\s+\w+\s+)?INTO\s+{_NAME}",
        rf"\s*UPDATE\s+(?:OR\s+\w+\s+)?{_NAME}",
        rf"\s*DELETE\s+FROM\s+{_NAME}",
    )
)
_WRITABLE_SCHEMA = re.compile(r"\s*PRAGMA\s+writable_schema", re.IGNORECASE)
# Django records the migration in django_migrations inside the editor's
# ``with``; that table has no foreign keys.
_MIGRATION_RECORD = "django_migrations"


class DatabaseSchemaEditor(SQLiteDatabaseSchemaEditor):
    """Check foreign keys only where the migration could have broken them.

    Django's SQLite editor runs ``foreign_key_check`` over every table when it
    exits, so every migration on a multi-GB database re-reads every child table
    and probes its parents: 5 migrations took 87 minutes on a 2.5 GB database,
    even creating empty tables. A migration can only break a key on a table it
    wrote to, or on a table whose rows reference one it wrote to. This editor
    records the tables each statement touches and checks just those and their
    referencing tables. Index DDL touches no rows, so an index-only migration
    checks nothing. A statement it cannot classify (a trigger, a ``WITH``
    write, ``writable_schema``) falls back to Django's full check, and so does
    a migration that installed its own ``check_constraints`` (older
    migrations did, one by one; new ones should not). A failed migration skips
    the check, which would only mask the real error before the rollback.
    """

    def __enter__(self):
        """Start recording the tables this migration touches."""
        self._touched = set()
        self._unscoped = False
        editor = super().__enter__()
        self.connection.connection.set_trace_callback(self._watch_statement)
        return editor

    def _watch_statement(self, statement):
        """Record the tables a statement writes, or give up on scoping."""
        if _MIGRATION_RECORD in statement:
            return
        if _WRITABLE_SCHEMA.match(statement):
            self._unscoped = True
            return
        if _NO_EFFECT.match(statement):
            return
        for pattern in _TOUCHES:
            match = pattern.match(statement)
            if match:
                self._touched.update(name for name in match.groups() if name)
                return
        self._unscoped = True

    def _has_triggers(self):
        """Report whether any trigger exists, since its writes are not traced."""
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM sqlite_master WHERE type = 'trigger' LIMIT 1")
            return cursor.fetchone() is not None

    def _tables_to_check(self):
        """Return the existing touched tables plus those referencing them."""
        with self.connection.cursor() as cursor:
            existing = set(self.connection.introspection.table_names(cursor))
            tables = self._touched & existing
            for table in existing:
                cursor.execute(f'PRAGMA foreign_key_list("{table}")')
                if any(row[2] in self._touched for row in cursor.fetchall()):
                    tables.add(table)
        return sorted(tables)

    def __exit__(self, exc_type, exc_value, traceback):
        """Run a scoped foreign-key check instead of Django's full scan."""
        self.connection.connection.set_trace_callback(None)
        own_check = "check_constraints" in self.connection.__dict__
        if own_check or (exc_type is None and self._unscoped):
            super().__exit__(exc_type, exc_value, traceback)
            return
        if exc_type is None and self._touched and self._has_triggers():
            # A trigger's own writes are not in the statement trace.
            super().__exit__(exc_type, exc_value, traceback)
            return
        if exc_type is None and self._touched:
            tables = self._tables_to_check()
            if tables:
                self.connection.check_constraints(tables)
        BaseDatabaseSchemaEditor.__exit__(self, exc_type, exc_value, traceback)
        self.connection.enable_constraint_checking()


class DatabaseWrapper(SQLiteDatabaseWrapper):
    """Use Django's SQLite backend with the corrected JSON probe and scoped checks."""

    features_class = DatabaseFeatures
    SchemaEditorClass = DatabaseSchemaEditor

    def get_new_connection(self, conn_params):
        """Add the text folding function search uses (``app.text_search``)."""
        # Imported here: the backend loads before the app's models can.
        from app.text_search import SQLITE_FUNCTION, fold_text

        connection = super().get_new_connection(conn_params)
        connection.create_function(SQLITE_FUNCTION, 1, fold_text, deterministic=True)
        return connection
