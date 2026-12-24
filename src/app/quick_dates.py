"""Date a quick progress press the way the edit form would for that viewer."""

import datetime
import zoneinfo

from django.conf import settings
from django.utils import timezone


def quick_progress_time(zone_name, *, keep_instant):
    """Return the time to record for a press made in ``zone_name``.

    The browser's forms store the viewer's wall clock as server time, and the
    app's forms send a true instant (``keep_instant``). With time tracking off,
    both store midnight of the viewer's date. An unknown zone records now.
    """
    now = timezone.now()
    if not zone_name or not isinstance(zone_name, str):
        return now
    try:
        local = now.astimezone(zoneinfo.ZoneInfo(zone_name))
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        return now
    if not settings.TRACK_TIME:
        return timezone.make_aware(
            datetime.datetime.combine(local.date(), datetime.time.min),
        )
    if keep_instant:
        return now
    return timezone.make_aware(local.replace(tzinfo=None, second=0, microsecond=0))
