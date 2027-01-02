"""Queue one more lookup for videos recorded as having no game (#2203).

The lookup missed YouTube's newer "Game" row, and saved bot-check pages as
"no game". Clearing the marker puts those rows in the backfill's existing
bounded queue; nothing is fetched here.
"""

from django.db import migrations


def queue_recheck(apps, schema_editor):
    VideoGameTag = apps.get_model("app", "VideoGameTag")
    VideoGameTag.objects.using(schema_editor.connection.alias).filter(
        status="not_found",
    ).update(metadata_checked_at=None, failures=0)


class Migration(migrations.Migration):
    dependencies = [("app", "0276_tag_display_name_cover_image")]

    operations = [migrations.RunPython(queue_recheck, migrations.RunPython.noop)]
