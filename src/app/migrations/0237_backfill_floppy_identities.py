"""Install permanent addresses without rewriting or locking the entire Item table."""

import logging
from importlib import import_module

from django.db import migrations, transaction

schema = import_module("app.migrations.0236_identity_database_triggers")
BATCH = 500


def backfill(apps, schema_editor):
    """Assign permanent UUIDs to pre-existing eligible Items in resumable batches."""
    db = schema_editor.connection
    missing = (
        f"{schema.eligible('i')} AND NOT EXISTS "
        "(SELECT 1 FROM app_floppyidentity f WHERE f.item_id=i.id)"
    )
    cursor_id = 0
    while True:
        with transaction.atomic(using=db.alias), db.cursor() as cursor:
            cursor.execute(
                f"SELECT i.id FROM app_item i WHERE i.id > %s AND {missing} ORDER BY i.id LIMIT %s",
                [cursor_id, BATCH],
            )
            ids = [pk for pk, in cursor.fetchall()]
            if not ids:
                break
            cursor.execute(
                schema._insert(
                    db.vendor, "i", "FROM app_item i WHERE i.id > %s AND i.id <= %s"
                ),
                [cursor_id, ids[-1]],
            )
            cursor_id = ids[-1]
    with db.cursor() as cursor:
        cursor.execute(f"SELECT i.id FROM app_item i WHERE {missing} LIMIT 1")
        if cursor.fetchone():
            msg = "An eligible Item is missing its permanent Floppy address."
            raise RuntimeError(msg)
        cursor.execute(
            "SELECT COUNT(*) FROM app_item i WHERE i.media_type='anime' "
            "AND NOT EXISTS (SELECT 1 FROM app_floppyidentity f WHERE f.item_id=i.id)"
        )
        (pending,) = cursor.fetchone()
        if pending:
            logging.getLogger(__name__).warning(
                "%d anime Items await a known format before a Floppy address can be published.",
                pending,
            )


class Migration(migrations.Migration):
    """Non-atomic resumable backfill strictly after identity registration triggers."""

    atomic = False
    dependencies = [("app", "0236_identity_database_triggers")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
