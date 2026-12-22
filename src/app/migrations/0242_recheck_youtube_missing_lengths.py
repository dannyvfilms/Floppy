"""Ask YouTube again about videos saved as having no length.

A page that left out the video's details was saved the same way as a video that
publishes no length. The two cannot be told apart now, so every such row goes
back to unknown and the runtime backfill looks it up again.
"""

from django.db import migrations


def recheck_missing_lengths(apps, schema_editor):
    tags = apps.get_model("app", "VideoGameTag").objects.using(schema_editor.connection.alias)
    tags.filter(runtime_seconds=0).exclude(content_format="live").update(
        runtime_seconds=None, failures=0,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0241_restore_youtube_takeout_times"),
    ]

    operations = [
        migrations.RunPython(recheck_missing_lengths, migrations.RunPython.noop, elidable=True),
    ]
