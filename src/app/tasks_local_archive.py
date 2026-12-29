"""Background tasks for the opt-in local archive."""

import logging

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from app import local_archive

logger = logging.getLogger(__name__)

# Holds the start time of the newest full pass, so only one chain keeps going.
NEWEST_FULL_RUN = "local_archive:full_pass"
FULL_RUN_SECONDS = 60 * 60


@shared_task(name="Reconcile local archive", ignore_result=False)
def reconcile_local_archive(batch_size=None, *, full=False, started=None):
    """Inventory tracked media and archive one bounded batch of assets.

    With ``full`` the task queues the next batch until every tracked entry has
    been checked once since the pass started.
    """
    if not local_archive.is_enabled():
        return {"enabled": False, "processed": 0}
    size = batch_size or getattr(
        settings,
        "LOCAL_ARCHIVE_BATCH_SIZE",
        local_archive.DEFAULT_BATCH_SIZE,
    )
    if full:
        if started is None:
            started = timezone.now().isoformat()
            cache.set(NEWEST_FULL_RUN, started, FULL_RUN_SECONDS)
        elif cache.get(NEWEST_FULL_RUN) not in (None, started):
            return {"enabled": True, "processed": 0}
    logger.info("Local archive reconcile started (batch=%s)", size)
    summary = local_archive.reconcile(batch_size=size)
    logger.info(
        "Local archive reconcile finished: processed=%s assets=%s",
        summary.get("processed"),
        summary.get("assets"),
    )
    if (
        full
        and summary.get("processed")
        and local_archive.has_unchecked_entries(parse_datetime(started))
    ):
        cache.set(NEWEST_FULL_RUN, started, FULL_RUN_SECONDS)
        reconcile_local_archive.apply_async(
            kwargs={"batch_size": batch_size, "full": True, "started": started},
            countdown=10,
        )
    return summary
