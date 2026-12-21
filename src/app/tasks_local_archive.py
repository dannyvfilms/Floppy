"""Background tasks for the opt-in local archive."""

import logging

from celery import shared_task
from django.conf import settings

from app import local_archive

logger = logging.getLogger(__name__)


@shared_task(name="Reconcile local archive", ignore_result=False)
def reconcile_local_archive(batch_size=None):
    """Inventory tracked media and archive one bounded batch of assets."""
    if not local_archive.is_enabled():
        return {"enabled": False, "processed": 0}
    size = batch_size or getattr(
        settings,
        "LOCAL_ARCHIVE_BATCH_SIZE",
        local_archive.DEFAULT_BATCH_SIZE,
    )
    logger.info("Local archive reconcile started (batch=%s)", size)
    summary = local_archive.reconcile(batch_size=size)
    logger.info(
        "Local archive reconcile finished: processed=%s assets=%s",
        summary.get("processed"),
        summary.get("assets"),
    )
    return summary
