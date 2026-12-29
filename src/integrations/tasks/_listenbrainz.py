"""Celery tasks that pull a connected ListenBrainz account's listens.

Plays go through the same processor as listens pushed to Floppy and the export
file import, so all three agree on what a play is and skip each other's copies.
"""

import logging

from celery import current_task, shared_task
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone

from app.log_safety import exception_summary
from app.services import music_scrobble
from app.services.watch_state import importing_watch_state
from integrations import connection_health, listenbrainz_api
from integrations.imports.helpers import retry_on_lock
from integrations.webhooks.listenbrainz import ListenBrainzScrobbleProcessor

logger = logging.getLogger(__name__)

LISTENBRAINZ_POLL_TASK_NAME = "Poll ListenBrainz for user"
# Its own source: the export file import is "listenbrainz", runs as one task and
# is cancelled by revoking it, while this one requeues itself.
LISTENBRAINZ_SYNC_SOURCE = "listenbrainz_sync"
# Offline scrobblers submit hours late with the original time, so each poll
# looks back a day. Anything later than that needs a full history import.
POLL_REWIND_SECONDS = 24 * 60 * 60
POLL_MAX_PAGES = 5
HISTORY_PAGES_PER_TASK = 3
LOCK_TIMEOUT = 60 * 60


def _record(listens, user, *, fast_mode):
    """Record listens oldest first and return counts and the days touched."""
    from app import history_cache

    processor = ListenBrainzScrobbleProcessor()
    stats = {"processed": 0, "skipped": 0, "errors": 0, "affected_day_keys": set()}
    for listen in sorted(listens, key=lambda row: row.get("listened_at") or 0):
        try:
            event = processor.build_event(listen, user, fast_mode=fast_mode)
            if event is None or music_scrobble.is_duplicate_event(event):
                stats["skipped"] += 1
                continue
            music = retry_on_lock(
                lambda event=event: music_scrobble.record_music_playback(event)
            )
        except Exception as error:
            stats["errors"] += 1
            logger.warning(
                "ListenBrainz listen failed for user %s: %s",
                user.id,
                exception_summary(error),
            )
            continue
        if music is None:
            stats["skipped"] += 1
            continue
        stats["processed"] += 1
        if music.end_date:
            day_key = history_cache.history_day_key(music.end_date)
            if day_key:
                stats["affected_day_keys"].add(day_key)
    return stats


def _refresh_statistics(user_id, day_keys):
    if not day_keys:
        return
    from app import statistics_cache

    statistics_cache.invalidate_statistics_days(
        user_id, day_values=list(day_keys), reason="listenbrainz_batch_import"
    )
    statistics_cache.schedule_all_ranges_refresh(user_id)


def _record_failure(account, error):
    connection_health.record_failure(
        account,
        error,
        auth=isinstance(error, listenbrainz_api.ListenBrainzUserNotFoundError),
    )


def _run_incremental_listenbrainz_sync(account) -> dict:
    """Pull the listens newer than the saved cursor."""
    user = account.user
    if not getattr(user, "music_enabled", False):
        return {"status": "skipped", "message": "Music tracking is disabled."}

    cursor = account.last_fetch_timestamp_uts or int(timezone.now().timestamp())
    min_ts = cursor - POLL_REWIND_SECONDS
    totals = {"processed": 0, "affected_day_keys": set()}
    errors = 0
    try:
        for _page in range(POLL_MAX_PAGES):
            listens = listenbrainz_api.get_listens(account.username, min_ts=min_ts)
            if not listens:
                break
            stats = _record(listens, user, fast_mode=False)
            totals["processed"] += stats["processed"]
            totals["affected_day_keys"] |= stats["affected_day_keys"]
            errors += stats["errors"]
            newest = max(row.get("listened_at") or 0 for row in listens)
            cursor = max(cursor, newest)
            if len(listens) < listenbrainz_api.PAGE_SIZE:
                break
            # One second back, so listens sharing the boundary time are not lost.
            min_ts = max(newest - 1, min_ts + 1)
    except listenbrainz_api.ListenBrainzAPIError as error:
        logger.warning(
            "ListenBrainz poll failed for user %s: %s",
            user.id,
            exception_summary(error),
        )
        _refresh_statistics(user.id, totals["affected_day_keys"])
        _record_failure(account, error)
        return {"status": "error", "message": str(error)}

    _refresh_statistics(user.id, totals["affected_day_keys"])
    account.last_sync_at = timezone.now()
    extra = ["last_sync_at"]
    # A play that failed to save keeps the cursor, so the next poll retries it.
    if not errors:
        account.last_fetch_timestamp_uts = cursor
        extra.append("last_fetch_timestamp_uts")
    retry_on_lock(
        lambda: connection_health.record_success(account, extra_fields=extra)
    )
    return {
        "status": "success",
        "message": f"Processed {totals['processed']} new ListenBrainz listen(s).",
    }


@shared_task(name=LISTENBRAINZ_POLL_TASK_NAME)
def poll_listenbrainz_for_user(user_id):
    """Poll one account; a broken one only once it is due a re-probe."""
    from integrations.models import ListenBrainzAccount

    account = (
        ListenBrainzAccount.objects.filter(user_id=user_id)
        .select_related("user")
        .first()
    )
    if not account or not connection_health.due_for_probe(account):
        return {"message": "No ListenBrainz account is due."}
    return {"message": _run_incremental_listenbrainz_sync(account)["message"]}


def _finish_history(account, run, status, message=""):
    """Close the run and leave the account in a state that can be restarted."""
    from integrations.models import ImportRun, LastFMHistoryImportStatus

    account.history_import_status = status
    account.history_import_last_error_message = message[:500]
    fields = ["history_import_status", "history_import_last_error_message"]
    if status == LastFMHistoryImportStatus.COMPLETED:
        account.history_import_completed_at = timezone.now()
        fields.append("history_import_completed_at")
    retry_on_lock(lambda: account.save(update_fields=fields))
    run_status = (
        ImportRun.Status.COMPLETED
        if status == LastFMHistoryImportStatus.COMPLETED
        else ImportRun.Status.FAILED
    )
    ImportRun.objects.filter(id=run.id, status=ImportRun.Status.RUNNING).update(
        status=run_status, finished_at=timezone.now()
    )


@shared_task(name="Import from ListenBrainz History")
def import_listenbrainz_history(user_id, import_run_id=None):
    """Walk a whole history oldest first, a few pages per task.

    Oldest first, so each song's last play is the one left showing on it.
    With no `import_run_id` this starts at the first listen. The saved cursor
    lets the next task carry on where this one stopped.
    """
    from integrations.models import (
        ImportRun,
        LastFMHistoryImportStatus,
        ListenBrainzAccount,
    )

    account = (
        ListenBrainzAccount.objects.filter(user_id=user_id)
        .select_related("user")
        .first()
    )
    if not account or not account.is_connected:
        return {"message": "No connected ListenBrainz account."}
    if not getattr(account.user, "music_enabled", False):
        return {"message": "Music tracking is disabled."}

    lock_key = f"listenbrainz_history_import_lock:{user_id}"
    if not cache.add(lock_key, "1", timeout=LOCK_TIMEOUT):
        return {"message": "Full ListenBrainz history import already running."}

    try:
        task_id = current_task.request.id if current_task else None
        if import_run_id:
            run = ImportRun.objects.filter(
                id=import_run_id, status=ImportRun.Status.RUNNING
            ).first()
            if run is None:
                return {"message": "Full ListenBrainz history import stopped."}
        else:
            run = ImportRun.objects.create(
                user_id=user_id, source=LISTENBRAINZ_SYNC_SOURCE, task_id=task_id
            )
            account.history_import_cursor_uts = None
            account.history_import_started_at = timezone.now()
            account.history_import_completed_at = None
        if run.cancel_requested:
            _finish_history(
                account, run, LastFMHistoryImportStatus.FAILED, "Cancelled by user."
            )
            return {"message": "Full ListenBrainz history import cancelled."}

        account.history_import_status = LastFMHistoryImportStatus.RUNNING
        account.history_import_last_error_message = ""
        retry_on_lock(account.save)

        day_keys = set()
        complete = False
        try:
            for _page in range(HISTORY_PAGES_PER_TASK):
                cursor = account.history_import_cursor_uts or 0
                listens = listenbrainz_api.get_listens(account.username, min_ts=cursor)
                if not listens:
                    complete = True
                    break
                with importing_watch_state():
                    stats = _record(listens, account.user, fast_mode=True)
                day_keys |= stats["affected_day_keys"]
                ImportRun.objects.filter(id=run.id).update(
                    created_count=F("created_count") + stats["processed"],
                    skipped_count=F("skipped_count") + stats["skipped"],
                    failed_count=F("failed_count") + stats["errors"],
                )
                newest = max(row.get("listened_at") or 0 for row in listens)
                # One second back, so listens sharing the boundary time are
                # read again (and skipped) rather than lost.
                next_cursor = newest - 1 if newest - 1 > cursor else newest
                account.history_import_cursor_uts = next_cursor
                retry_on_lock(
                    lambda: account.save(update_fields=["history_import_cursor_uts"])
                )
                if len(listens) < listenbrainz_api.PAGE_SIZE:
                    complete = True
                    break
        except listenbrainz_api.ListenBrainzAPIError as error:
            _record_failure(account, error)
            _finish_history(
                account, run, LastFMHistoryImportStatus.FAILED, str(error)
            )
            raise
        except Exception as error:
            _finish_history(
                account,
                run,
                LastFMHistoryImportStatus.FAILED,
                exception_summary(error),
            )
            raise
        finally:
            _refresh_statistics(user_id, day_keys)

        run.refresh_from_db(fields=["cancel_requested"])
        if run.cancel_requested:
            _finish_history(
                account, run, LastFMHistoryImportStatus.FAILED, "Cancelled by user."
            )
            return {"message": "Full ListenBrainz history import cancelled."}
        if complete:
            _finish_history(account, run, LastFMHistoryImportStatus.COMPLETED)
            _enqueue_enrichment(user_id)
            return {"message": "ListenBrainz history imported."}
    finally:
        cache.delete(lock_key)

    import_listenbrainz_history.delay(user_id=user_id, import_run_id=run.id)
    return {"message": "ListenBrainz history import continuing."}


def _enqueue_enrichment(user_id):
    """Fill artwork and genres afterwards; the backfill skips those lookups."""
    from app.tasks import enrich_albums_task, enrich_music_library_task

    try:
        enrich_music_library_task.delay(user_id)
        enrich_albums_task.delay(user_id)
    except Exception as error:  # pragma: no cover - broker outage
        logger.warning(
            "Could not queue music enrichment: %s", exception_summary(error)
        )
