"""Undo a large import outside the web request."""

import logging

from celery import shared_task
from django.contrib.auth import get_user_model

from app import cache_safety
from integrations.models import ImportRun

logger = logging.getLogger(__name__)

# Undo takes a few milliseconds a row. Above this a request would keep the page
# waiting, and a whole watch history would outlive the web server's time limit.
BACKGROUND_ROWS = 500
_TIME_LIMIT = 60 * 60


@shared_task(
    name="Undo import run",
    time_limit=_TIME_LIMIT,
    soft_time_limit=_TIME_LIMIT - 60,
)
def undo_import_run_in_background(user_id, run_id):
    """Undo one run. Safe to repeat: it removes whatever is still there."""
    from app.services.import_undo import undo_import_run

    lock_key = f"undo_import_run_{run_id}"
    if not cache_safety.acquire_lock(
        lock_key, timeout=_TIME_LIMIT, on_error=cache_safety.ON_ERROR_SKIP,
    ):
        return "Skipped: already being undone"
    try:
        user = get_user_model().objects.get(pk=user_id)
        run = ImportRun.objects.get(pk=run_id, user=user)
        logger.info("Undoing import run %s", run_id)
        result = undo_import_run(run, user)
        logger.info("Undid import run %s: %s", run_id, result)
        return result
    finally:
        cache_safety.release_lock(lock_key)
