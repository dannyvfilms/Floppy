import logging
import random
import time

from celery import current_task, shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone

from app import cache_safety
from app.log_safety import exception_summary
from app.providers import credentials
from app.services.watch_state import importing_watch_state
from integrations import connection_health

logger = logging.getLogger(__name__)

LASTFM_PARTIAL_SYNC_ERROR = (
    "Last.fm sync ended early during pagination. Imported partial results and will retry "
    "without advancing the cursor."
)


def _mark_lastfm_history_cancelled(account) -> None:
    """Reflect a cancelled backfill in the account's legacy status field."""
    from integrations.models import LastFMHistoryImportStatus

    account.history_import_status = LastFMHistoryImportStatus.FAILED
    account.history_import_last_error_message = "Cancelled by user."
    account.save(
        update_fields=["history_import_status", "history_import_last_error_message"],
    )


def _refresh_lastfm_statistics(user_id: int, affected_day_keys) -> None:
    """Refresh statistics caches for a Last.fm import."""
    if not affected_day_keys:
        return

    from app import statistics_cache

    statistics_cache.invalidate_statistics_days(
        user_id,
        day_values=list(affected_day_keys),
        reason="lastfm_batch_import",
    )
    statistics_cache.schedule_all_ranges_refresh(user_id)


def _enqueue_lastfm_music_enrichment(user_id: int) -> None:
    """Kick off deferred music enrichment after a history backfill."""
    from app.tasks import enrich_albums_task, enrich_music_library_task

    try:
        enrich_music_library_task.delay(user_id)
        enrich_albums_task.delay(user_id)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug(
            "Could not enqueue Last.fm music enrichment for user %s: %s",
            user_id,
            exception_summary(exc),
        )


def _run_incremental_lastfm_sync(account) -> dict:
    """Poll new Last.fm scrobbles for a single account."""
    from integrations import lastfm_api, lastfm_sync

    if not getattr(account.user, "music_enabled", False):
        logger.debug(
            "Skipping Last.fm poll for user %s: music disabled",
            account.user.username,
        )
        return {
            "status": "skipped",
            "processed": 0,
            "skipped": 0,
            "errors": 0,
            "message": "Music tracking is disabled.",
        }

    from_timestamp_uts = None
    if account.last_fetch_timestamp_uts:
        from_timestamp_uts = account.last_fetch_timestamp_uts - 60

    try:
        sync_result = lastfm_sync.sync_lastfm_account(
            account,
            from_timestamp_uts=from_timestamp_uts,
            fast_mode=False,
        )
    except lastfm_api.LastFMRateLimitError as exc:
        logger.warning(
            "Rate limit exceeded for user %s, will retry next cycle: %s",
            account.user.username,
            exc,
        )
        now = timezone.now()
        account.connection_broken = False
        account.failure_count += 1
        account.last_error_code = "29"
        account.last_error_message = str(exc)[:500]
        account.last_failed_at = now
        account.save(
            update_fields=[
                "connection_broken",
                "failure_count",
                "last_error_code",
                "last_error_message",
                "last_failed_at",
            ],
        )
        return {
            "status": "error",
            "processed": 0,
            "skipped": 0,
            "errors": 1,
            "message": "Last.fm rate limit exceeded.",
        }
    except lastfm_api.LastFMClientError as exc:
        logger.exception("Last.fm client error for user %s", account.user.username)
        now = timezone.now()
        account.connection_broken = True
        account.failure_count += 1
        account.last_error_code = "6"
        account.last_error_message = str(exc)[:500]
        account.last_failed_at = now
        account.save(
            update_fields=[
                "connection_broken",
                "failure_count",
                "last_error_code",
                "last_error_message",
                "last_failed_at",
            ],
        )
        return {
            "status": "error",
            "processed": 0,
            "skipped": 0,
            "errors": 1,
            "message": "Last.fm account is no longer valid.",
        }
    except lastfm_api.LastFMAuthError as exc:
        # The hourly re-probe (due_for_probe) picks the account up again.
        logger.warning("Last.fm key refused or missing for user %s", account.user_id)
        connection_health.record_failure(account, exc, auth=True)
        return {
            "status": "error",
            "processed": 0,
            "skipped": 0,
            "errors": 1,
            "message": str(exc),
        }
    except lastfm_api.LastFMAPIError as exc:
        logger.exception("Last.fm API error for user %s", account.user.username)
        now = timezone.now()
        account.connection_broken = False
        account.failure_count += 1
        account.last_error_code = "unknown"
        account.last_error_message = str(exc)[:500]
        account.last_failed_at = now
        account.save(
            update_fields=[
                "connection_broken",
                "failure_count",
                "last_error_code",
                "last_error_message",
                "last_failed_at",
            ],
        )
        return {
            "status": "error",
            "processed": 0,
            "skipped": 0,
            "errors": 1,
            "message": "Last.fm API request failed.",
        }
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception(
            "Unexpected error polling Last.fm for user %s", account.user.username
        )
        now = timezone.now()
        account.connection_broken = False
        account.failure_count += 1
        account.last_error_code = "exception"
        account.last_error_message = str(exc)[:500]
        account.last_failed_at = now
        account.save(
            update_fields=[
                "connection_broken",
                "failure_count",
                "last_error_code",
                "last_error_message",
                "last_failed_at",
            ],
        )
        return {
            "status": "error",
            "processed": 0,
            "skipped": 0,
            "errors": 1,
            "message": "Unexpected Last.fm sync error.",
        }

    _refresh_lastfm_statistics(account.user.id, sync_result["affected_day_keys"])

    now = timezone.now()
    update_fields = [
        "last_sync_at",
        "connection_broken",
        "failure_count",
        "last_error_code",
        "last_error_message",
        "last_failed_at",
    ]
    account.last_sync_at = now
    account.connection_broken = False

    if sync_result["complete"]:
        latest_timestamp_uts = account.last_fetch_timestamp_uts or 0
        if sync_result["max_seen_uts"] is not None:
            latest_timestamp_uts = max(
                latest_timestamp_uts, sync_result["max_seen_uts"]
            )
        account.last_fetch_timestamp_uts = latest_timestamp_uts
        account.failure_count = 0
        account.last_error_code = ""
        account.last_error_message = ""
        account.last_failed_at = None
        update_fields.append("last_fetch_timestamp_uts")
        status = "success"
        message = (
            f"Processed {sync_result['processed']} new Last.fm scrobble(s)."
            if sync_result["processed"]
            else "No new Last.fm scrobbles found."
        )
    else:
        account.failure_count += 1
        account.last_error_code = "partial"
        account.last_error_message = LASTFM_PARTIAL_SYNC_ERROR
        account.last_failed_at = now
        status = "partial"
        message = LASTFM_PARTIAL_SYNC_ERROR

    account.save(update_fields=update_fields)
    return {
        "status": status,
        "processed": sync_result["processed"],
        "skipped": sync_result["skipped"],
        "errors": sync_result["errors"],
        "message": message,
    }


@shared_task(name="Poll Last.fm for user")
def poll_lastfm_for_user(user_id):
    """Poll new Last.fm scrobbles for a single user."""
    from integrations.models import LastFMAccount

    account = (
        LastFMAccount.objects.filter(user_id=user_id).select_related("user").first()
    )
    if not account or not account.is_connected:
        logger.debug(
            "Skipping per-user Last.fm poll for user %s: no connected account", user_id
        )
        return {"processed": 0, "errors": 0, "message": "No connected Last.fm account."}

    with credentials.current_user_scope(account.user):
        result = _run_incremental_lastfm_sync(account)
    return {
        "processed": 1 if result["status"] in {"success", "partial"} else 0,
        "errors": 1 if result["status"] in {"partial", "error"} else 0,
        "message": result["message"],
    }


@shared_task(name="Import from Last.fm History")
def import_lastfm_history(user_id, reset=False, import_run_id=None):
    """Import a user's historical Last.fm scrobbles in bounded chunks."""
    user = get_user_model().objects.filter(id=user_id).first()
    with credentials.current_user_scope(user):
        return _import_lastfm_history_chunk(user_id, reset, import_run_id)


def _import_lastfm_history_chunk(user_id, reset, import_run_id):
    """Run one chunk of the Last.fm history import."""
    from integrations import import_progress, lastfm_api, lastfm_sync
    from integrations.models import ImportRun, LastFMAccount, LastFMHistoryImportStatus

    account = (
        LastFMAccount.objects.filter(user_id=user_id).select_related("user").first()
    )
    if not account or not account.is_connected:
        logger.debug(
            "Skipping Last.fm history import for user %s: no connected account",
            user_id,
        )
        return {"message": "No connected Last.fm account."}

    task_id = current_task.request.id if current_task and current_task.request else None
    # A fresh backfill (reset=True) always starts a new run; otherwise reuse the
    # run passed in from the previous self-requeued chunk, if any.
    import_run = None
    if import_run_id and not reset:
        import_run = ImportRun.objects.filter(id=import_run_id).first()
    if import_run is None:
        import_run = ImportRun.objects.create(user_id=user_id, source="lastfm", task_id=task_id)
    elif task_id and import_run.task_id != task_id:
        ImportRun.objects.filter(id=import_run.id).update(task_id=task_id)

    if import_run.cancel_requested:
        # A cancel can only take effect between chunks (see below); this
        # covers the case where it was requested after this chunk was
        # already queued but before it started running.
        logger.debug("Skipping Last.fm history chunk for user %s: cancelled", user_id)
        _mark_lastfm_history_cancelled(account)
        return {"message": "Last.fm history import cancelled."}

    if reset:
        cutoff_uts = (account.last_fetch_timestamp_uts or int(time.time())) - 1
        account.reset_history_import(cutoff_uts)
        account.save(
            update_fields=[
                "history_import_status",
                "history_import_cutoff_uts",
                "history_import_next_page",
                "history_import_total_pages",
                "history_import_started_at",
                "history_import_completed_at",
                "history_import_last_error_message",
            ],
        )

    if not getattr(account.user, "music_enabled", False):
        account.history_import_status = LastFMHistoryImportStatus.FAILED
        account.history_import_last_error_message = (
            "Enable music tracking before importing Last.fm history."
        )
        account.save(
            update_fields=["history_import_status", "history_import_last_error_message"]
        )
        msg = "Enable music tracking before importing Last.fm history."
        raise ValueError(msg)

    if account.history_import_cutoff_uts is None:
        cutoff_uts = (account.last_fetch_timestamp_uts or int(time.time())) - 1
        account.reset_history_import(cutoff_uts)
        account.save(
            update_fields=[
                "history_import_status",
                "history_import_cutoff_uts",
                "history_import_next_page",
                "history_import_total_pages",
                "history_import_started_at",
                "history_import_completed_at",
                "history_import_last_error_message",
            ],
        )

    lock_key = lastfm_sync.get_lastfm_history_import_lock_key(user_id)
    if not cache.add(lock_key, {"started_at": timezone.now().isoformat()}, timeout=600):
        logger.debug("Last.fm history import already running for user %s", user_id)
        return {"message": "Full Last.fm history import already running."}

    try:
        now = timezone.now()
        account.refresh_from_db()
        if not account.is_connected:
            return {"message": "No connected Last.fm account."}

        account.history_import_status = LastFMHistoryImportStatus.RUNNING
        if not account.history_import_started_at:
            account.history_import_started_at = now
        account.history_import_last_error_message = ""
        account.save(
            update_fields=[
                "history_import_status",
                "history_import_started_at",
                "history_import_last_error_message",
            ],
        )

        try:
            with import_progress.tracking(task_id, import_run.id), importing_watch_state():
                sync_result = lastfm_sync.sync_lastfm_account(
                    account,
                    to_timestamp_uts=account.history_import_cutoff_uts,
                    page_start=account.history_import_next_page,
                    max_pages=getattr(settings, "LASTFM_HISTORY_PAGES_PER_TASK", 5),
                    fast_mode=True,
                )
        except lastfm_api.LastFMClientError as exc:
            account.refresh_from_db()
            account.connection_broken = True
            account.failure_count += 1
            account.last_error_code = "6"
            account.last_error_message = str(exc)[:500]
            account.last_failed_at = timezone.now()
            account.history_import_status = LastFMHistoryImportStatus.FAILED
            account.history_import_last_error_message = str(exc)[:500]
            account.save(
                update_fields=[
                    "connection_broken",
                    "failure_count",
                    "last_error_code",
                    "last_error_message",
                    "last_failed_at",
                    "history_import_status",
                    "history_import_last_error_message",
                ],
            )
            ImportRun.objects.filter(id=import_run.id).update(
                status=ImportRun.Status.FAILED,
                finished_at=timezone.now(),
            )
            raise
        except lastfm_api.LastFMAPIError as exc:
            account.refresh_from_db()
            account.history_import_status = LastFMHistoryImportStatus.FAILED
            account.history_import_last_error_message = str(exc)[:500]
            account.save(
                update_fields=[
                    "history_import_status",
                    "history_import_last_error_message",
                ]
            )
            ImportRun.objects.filter(id=import_run.id).update(
                status=ImportRun.Status.FAILED,
                finished_at=timezone.now(),
            )
            raise

        # "processed" mixes newly-created and incremented-in-place Music rows
        # (see app.services.music_scrobble.record_music_playback) -- there is
        # no cheap way to split created vs. updated here, so it's counted as
        # created, matching the level of granularity import_media() uses for
        # the other importers.
        ImportRun.objects.filter(id=import_run.id).update(
            created_count=F("created_count") + sync_result["processed"],
            skipped_count=F("skipped_count") + sync_result["skipped"],
            failed_count=F("failed_count") + sync_result["errors"],
        )

        _refresh_lastfm_statistics(user_id, sync_result["affected_day_keys"])

        account.refresh_from_db()
        account.history_import_total_pages = sync_result["total_pages"]
        account.history_import_next_page = (
            account.history_import_next_page + sync_result["pages_fetched"]
        )

        if sync_result["interrupted"]:
            account.history_import_status = LastFMHistoryImportStatus.FAILED
            account.history_import_last_error_message = LASTFM_PARTIAL_SYNC_ERROR
            account.save(
                update_fields=[
                    "history_import_status",
                    "history_import_total_pages",
                    "history_import_next_page",
                    "history_import_last_error_message",
                ],
            )
            ImportRun.objects.filter(id=import_run.id).update(
                status=ImportRun.Status.FAILED,
                finished_at=timezone.now(),
            )
            raise ValueError(LASTFM_PARTIAL_SYNC_ERROR)

        if sync_result["complete"]:
            account.history_import_status = LastFMHistoryImportStatus.COMPLETED
            account.history_import_completed_at = timezone.now()
            account.history_import_last_error_message = ""
            account.save(
                update_fields=[
                    "history_import_status",
                    "history_import_total_pages",
                    "history_import_next_page",
                    "history_import_completed_at",
                    "history_import_last_error_message",
                ],
            )
            ImportRun.objects.filter(id=import_run.id).update(
                status=ImportRun.Status.COMPLETED,
                remaining_estimate=0,
                finished_at=timezone.now(),
            )
            _enqueue_lastfm_music_enrichment(user_id)
            return {
                "message": "Completed Last.fm history import. Music enrichment queued.",
            }

        account.history_import_status = LastFMHistoryImportStatus.QUEUED
        account.save(
            update_fields=[
                "history_import_status",
                "history_import_total_pages",
                "history_import_next_page",
            ],
        )
        ImportRun.objects.filter(id=import_run.id).update(
            remaining_estimate=max(
                sync_result["total_pages"] - account.history_import_next_page, 0
            ),
        )
        # Re-check just before requeuing: a cancel may have been requested
        # while this chunk was running, and this is the only point that can
        # stop the chain -- once requeued, the next chunk won't run for a
        # while and the cache lock would otherwise let it start anyway.
        import_run.refresh_from_db(fields=["cancel_requested"])
        if import_run.cancel_requested:
            _mark_lastfm_history_cancelled(account)
            return {"message": "Last.fm history import cancelled."}
        import_lastfm_history.delay(
            user_id=user_id, reset=False, import_run_id=import_run.id
        )
        current_page = min(account.history_import_next_page, sync_result["total_pages"])
        return {
            "message": (
                f"Imported {sync_result['processed']} history scrobble(s). "
                f"Continuing with page {current_page} of {sync_result['total_pages']}."
            ),
        }
    finally:
        cache.delete(lock_key)


# Longer than the fan-out's jitter spread, shorter than the 15 minute cadence:
# a repeat of the global poll (broker redelivery, beat catching up) skips
# accounts whose poll is already queued instead of stacking a second copy.
LASTFM_POLL_QUEUED_TTL_SECONDS = 10 * 60
LASTFM_POLL_MAX_JITTER_SECONDS = 300
LASTFM_ACCOUNT_POLL_SOFT_TIME_LIMIT = 300


@shared_task(
    name="Poll Last.fm account",
    soft_time_limit=LASTFM_ACCOUNT_POLL_SOFT_TIME_LIMIT,
)
def poll_lastfm_account(account_id):
    """Poll one Last.fm account queued by the global poll.

    Unlike ``poll_lastfm_for_user`` this does not require ``is_connected``: a
    broken account is probed here once it is due, so it can heal on its own.
    """
    from integrations.models import LastFMAccount

    account = LastFMAccount.objects.filter(pk=account_id).select_related("user").first()
    if account is None or not connection_health.due_for_probe(account):
        return {"status": "skipped", "message": "Account not due."}

    with credentials.current_user_scope(account.user):
        return _run_incremental_lastfm_sync(account)


@shared_task(name="Poll Last.fm for all users")
def poll_all_lastfm_scrobbles():
    """Global task: queue one poll per connected Last.fm account.

    Accounts used to be polled one after another in this task, so one slow
    provider call delayed every account behind it and the task held a worker
    for N x latency. Each account is now its own task, spread over a short
    jitter window; a failure or time-out in one cannot block the others.
    """
    from integrations.models import LastFMAccount

    # Broken accounts are included once they are due for a re-probe: a
    # successful sync clears the flag, a rejected one re-records it.
    accounts = [
        account
        for account in LastFMAccount.objects.only("id")
        if connection_health.due_for_probe(account)
    ]
    if not accounts:
        logger.debug("No Last.fm accounts to poll")
        return {"processed": 0, "errors": 0, "message": "No accounts to poll"}

    logger.info("Queueing Last.fm polls for %d users", len(accounts))

    spread = min(LASTFM_POLL_MAX_JITTER_SECONDS, len(accounts))
    queued = 0
    for account in accounts:
        if not cache_safety.acquire_lock(
            f"lastfm_poll_queued_{account.pk}",
            timeout=LASTFM_POLL_QUEUED_TTL_SECONDS,
            on_error=cache_safety.ON_ERROR_SKIP,
            value="1",
        ):
            continue
        poll_lastfm_account.apply_async(
            args=[account.pk],
            countdown=random.uniform(0, spread),  # noqa: S311  # jitter only
            expires=LASTFM_POLL_QUEUED_TTL_SECONDS,
        )
        queued += 1

    return {
        "queued": queued,
        "total_accounts": len(accounts),
        "message": f"Queued {queued} Last.fm poll(s).",
    }
