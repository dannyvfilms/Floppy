"""Mark the Takeout plays imported before plays recorded their source.

Their times are the account's real watch times, but duration estimates only
trust a time whose source is known. Before the source columns existed there were
two writers: a Takeout import kept the watch time, and the plays API always
stored noon UTC with no other time. A row with no source, no playback figures, a
video-day key matching its own date and a time other than noon UTC is Takeout.
"""

from datetime import UTC, time
from itertools import batched

from django.db import migrations
from django.utils import timezone

BATCH = 2000


def restore_takeout_source(apps, schema_editor):
    plays = apps.get_model("app", "VideoPlay").objects.using(schema_editor.connection.alias)
    candidates = plays.filter(
        video__item__source="youtube",
        from_takeout=False,
        from_progress_report=False,
        from_history_sync=False,
        observed_seconds__isnull=True,
        observed_started_at__isnull=True,
        progress=0,
    ).values_list("pk", "external_id", "end_date", "video__item__media_id")
    # One read: paging this join by id re-sorted every row for each page.
    found = [
        pk
        for pk, external_id, end_date, media_id in candidates.iterator(chunk_size=BATCH)
        if external_id == f"youtube:{media_id}:{timezone.localtime(end_date).date()}"
        and end_date.astimezone(UTC).time() != time(12, 0)
    ]
    for chunk in batched(found, BATCH):
        plays.filter(pk__in=chunk).update(from_takeout=True)


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0240_youtube_watch_evidence"),
    ]

    operations = [
        migrations.RunPython(restore_takeout_source, migrations.RunPython.noop, elidable=True),
    ]
