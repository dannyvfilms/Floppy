"""Let a queued scheduled import expire once the next one is due.

A worker that stops consuming does not stop beat publishing. Without a lifetime
every missed run waits in the queue and they all run back to back on recovery.
"""

from datetime import timedelta

from django.db.models.signals import pre_save
from django.dispatch import receiver

# Every scheduled provider pull, including list and watchlist syncs.
IMPORT_TASK_PREFIXES = ("Import ", "Sync Plex Watchlist")


def _every(field: str, unit_seconds: int) -> int | None:
    """Return the period of a ``*`` or ``*/N`` crontab field."""
    if field == "*":
        return unit_seconds
    if field.startswith("*/"):
        return int(field[2:]) * unit_seconds
    return None


def apply_expiry(task) -> bool:
    """Give a recurring import schedule one period to be picked up."""
    if (
        not task.task.startswith(IMPORT_TASK_PREFIXES)
        or task.one_off
        or task.expires
        or task.expire_seconds
    ):
        return False
    if task.interval:
        period = timedelta(**{task.interval.period: task.interval.every})
        seconds = int(period.total_seconds())
    elif task.crontab:
        # A schedule fetched by get_or_create still holds the values passed in.
        hour, minute = str(task.crontab.hour), str(task.crontab.minute)
        if hour == "*":
            seconds = _every(minute, 60) or 3600
        else:
            seconds = _every(hour, 3600) if hour.startswith("*") else 86400
    else:
        return False
    task.expire_seconds = seconds or 86400
    return True


@receiver(pre_save, sender="django_celery_beat.PeriodicTask")
def expire_scheduled_import(sender, instance, **_kwargs):
    """Cover every place that creates or edits an import schedule."""
    apply_expiry(instance)
