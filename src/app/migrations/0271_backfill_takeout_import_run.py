"""Let Undo reach YouTube Takeout imports made before plays named their run (#2627)."""

from django.db import migrations


def backfill(apps, schema_editor):
    """Claim what each Takeout run created, judged by when it was written."""
    db = schema_editor.connection.alias
    ImportRun = apps.get_model("integrations", "ImportRun")
    Video = apps.get_model("app", "Video")
    VideoPlay = apps.get_model("app", "VideoPlay")
    runs = ImportRun.objects.using(db).filter(
        source="youtube_takeout", finished_at__isnull=False,
    )
    for run in runs.order_by("started_at"):
        written = (run.started_at, run.finished_at)
        # A play a scrobbler or the history sync also saw is not Takeout's alone.
        VideoPlay.objects.using(db).filter(
            video__user_id=run.user_id,
            import_run__isnull=True,
            from_takeout=True,
            from_progress_report=False,
            from_history_sync=False,
            created_at__range=written,
        ).update(import_run_id=run.pk)
        Video.objects.using(db).filter(
            user_id=run.user_id,
            import_run__isnull=True,
            entry_source="youtube",
            created_at__range=written,
            pk__in=VideoPlay.objects.using(db)
            .filter(import_run_id=run.pk)
            .values("video_id"),
        ).update(import_run_id=run.pk)
        # Everything that is this run's alone now names it.
        ImportRun.objects.using(db).filter(pk=run.pk).update(rows_stamped=True)


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0270_play_import_run"),
        ("integrations", "0083_importrun_rows_stamped"),
    ]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
