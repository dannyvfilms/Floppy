from django.db import migrations

from integrations.schedule_expiry import apply_expiry


def add_expiry(apps, _schema_editor):
    periodic_task = apps.get_model("django_celery_beat", "PeriodicTask")
    for task in periodic_task.objects.select_related("interval", "crontab"):
        if apply_expiry(task):
            task.save(update_fields=["expire_seconds"])


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0077_pocketcastsaccount_history_server_modified"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [migrations.RunPython(add_expiry, migrations.RunPython.noop)]
