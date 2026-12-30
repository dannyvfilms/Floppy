"""Read a connected listenbrainz.org account: new listens and full history.

Receive-only. Both paths record listens through the same processor as the
ListenBrainz file import, so a listen seen twice is recorded once.
"""

import logging
import secrets
import tempfile
import zipfile
from datetime import UTC, datetime

from celery import shared_task
from django.core.cache import cache
from django.db import OperationalError
from django.utils import timezone
from django.utils.translation import gettext_noop

from app.log_safety import exception_summary
from app.services import music_scrobble
from app.services.watch_state import importing_watch_state
from integrations import connection_health, listenbrainz_api
from integrations.imports import helpers
from integrations.tasks._import_helpers import (
    LISTENBRAINZ_IMPORT_SOFT_TIME_LIMIT,
    LISTENBRAINZ_IMPORT_TIME_LIMIT,
)
from integrations.webhooks.listenbrainz import ListenBrainzScrobbleProcessor

logger = logging.getLogger(__name__)

LISTENBRAINZ_POLL_TASK_NAME = "Poll ListenBrainz for user"

# Listens are recorded a little late by some clients, so each poll reads this far
# behind the checkpoint again. Duplicates are skipped.
POLL_OVERLAP_SECONDS = 60 * 60
# Bounds one run. The checkpoint moves after every page, so the next run goes on.
MAX_PAGES_PER_POLL = 10
# Export preparation is slow; wait longer between checks, up to two minutes.
EXPORT_FIRST_WAIT_SECONDS = 30
EXPORT_MAX_WAIT_SECONDS = 120
POLL_LOCK_SECONDS = 15 * 60
# About a day of waiting.
EXPORT_MAX_CHECKS = 720


def _listened_at(listen):
    try:
        return int(listen.get("listened_at") or 0)
    except (TypeError, ValueError):
        return 0


def _account(user_id):
    from integrations.models import ListenBrainzAccount

    return (
        ListenBrainzAccount.objects.filter(user_id=user_id)
        .select_related("user")
        .first()
    )


def _token(account):
    return helpers.decrypt_or_raise(account.token) if account.token else ""


def _record(listens, user, processor):
    """Record listens oldest first and return the counts and affected days."""
    from app import history_cache

    processed = skipped = errors = 0
    days = set()
    for listen in sorted(listens, key=_listened_at):
        try:
            event = processor.build_event(listen, user, fast_mode=True)
            if event is None or music_scrobble.is_duplicate_event(event):
                skipped += 1
                continue
            music = helpers.retry_on_lock(
                lambda event=event: music_scrobble.record_music_playback(event)
            )
        except OperationalError:
            raise  # The database is busy: keep the checkpoint and retry later.
        except Exception as error:
            errors += 1
            logger.warning(
                "A ListenBrainz listen for user %s failed: %s",
                user.id,
                exception_summary(error),
            )
            continue
        if music is None:
            skipped += 1
            continue
        processed += 1
        day = history_cache.history_day_key(event.played_at)
        if day:
            days.add(day)
    return {"processed": processed, "skipped": skipped, "errors": errors, "days": days}


def _refresh_after_poll(user_id, days, processed):
    from app import statistics_cache
    from app.tasks import enrich_albums_task, enrich_music_library_task

    if days:
        statistics_cache.invalidate_statistics_days(
            user_id, day_values=list(days), reason="listenbrainz_poll"
        )
        statistics_cache.schedule_all_ranges_refresh(user_id)
    if processed:
        try:
            enrich_music_library_task.delay(user_id)
            enrich_albums_task.delay(user_id)
        except Exception as error:  # pragma: no cover - broker outage
            logger.warning(
                "Could not queue music enrichment after ListenBrainz sync: %s",
                exception_summary(error),
            )


def sync_new_listens(account):
    """Read listens newer than the checkpoint, oldest page first.

    The checkpoint is saved after each recorded page, so a failure part way
    keeps what was read and repeats only the rest.
    """
    token = _token(account)
    processor = ListenBrainzScrobbleProcessor()
    totals = {"processed": 0, "skipped": 0, "errors": 0}
    days = set()
    checkpoint = account.last_fetch_timestamp_uts or 0
    min_ts = max(checkpoint - POLL_OVERLAP_SECONDS, 0)
    try:
        for _page in range(MAX_PAGES_PER_POLL):
            listens = listenbrainz_api.get_listens(
                account.username, token=token, min_ts=min_ts
            )
            if not listens:
                break
            result = _record(listens, account.user, processor)
            for key in totals:
                totals[key] += result[key]
            days |= result["days"]
            newest = max(map(_listened_at, listens))
            checkpoint = max(checkpoint, newest)
            account.last_fetch_timestamp_uts = checkpoint
            helpers.retry_on_lock(
                lambda: account.save(
                    update_fields=["last_fetch_timestamp_uts", "updated_at"]
                )
            )
            if len(listens) < listenbrainz_api.MAX_LISTENS_PER_REQUEST:
                break
            # Ask again from the newest second so none of its listens is missed;
            # step past it if a whole page shares that second.
            min_ts = newest - 1 if newest - 1 > min_ts else newest
    finally:
        _refresh_after_poll(account.user_id, days, totals["processed"])
    return totals


def _poll(account):
    if not getattr(account.user, "music_enabled", False):
        return {"processed": 0, "errors": 0, "message": gettext_noop("Music tracking is disabled.")}
    if account.history_import_is_active and account.history_import_stage == "importing":
        # The checkpoint does not move, so the next run reads what was missed.
        return {"processed": 0, "errors": 0, "message": gettext_noop("History import running.")}
    lock_key = f"listenbrainz_poll:{account.user_id}"
    if not cache.add(lock_key, 1, timeout=POLL_LOCK_SECONDS):
        return {"processed": 0, "errors": 0, "message": gettext_noop("Already checking.")}
    try:
        with importing_watch_state():
            totals = sync_new_listens(account)
    except Exception as error:
        auth = isinstance(error, listenbrainz_api.ListenBrainzAuthError)
        known = isinstance(
            error, (listenbrainz_api.ListenBrainzAPIError, helpers.MediaImportError)
        )
        message = str(error) if known else gettext_noop("Unexpected ListenBrainz sync error.")
        logger.warning(
            "ListenBrainz sync failed for user %s: %s",
            account.user_id,
            exception_summary(error),
        )
        connection_health.record_failure(account, message, auth=auth)
        return {"processed": 0, "errors": 1, "message": message}
    finally:
        cache.delete(lock_key)
    account.last_sync_at = timezone.now()
    connection_health.record_success(account, extra_fields=("last_sync_at",))
    return {
        "processed": totals["processed"],
        "errors": totals["errors"],
        "message": f"Processed {totals['processed']} new ListenBrainz listen(s).",
    }


@shared_task(name=LISTENBRAINZ_POLL_TASK_NAME)
def poll_listenbrainz_for_user(user_id, manual=False):  # Celery kwargs
    """Read new listens for one user. A schedule respects the auto-sync switch."""
    account = _account(user_id)
    if account is None or not account.username:
        return {"processed": 0, "errors": 0, "message": gettext_noop("No connected account.")}
    if not manual and not (
        account.auto_sync and connection_health.due_for_probe(account)
    ):
        return {"processed": 0, "errors": 0, "message": gettext_noop("Automatic updates are off.")}
    return _poll(account)


def queue_history_import(account):
    """Claim the account for a new import chain and start it."""
    from integrations.models import LastFMHistoryImportStatus

    account.history_import_status = LastFMHistoryImportStatus.QUEUED
    account.history_import_token = secrets.token_hex(16)
    account.history_import_stage = "preparing"
    account.history_import_heartbeat_at = timezone.now()
    account.history_import_last_error_message = ""
    account.save(
        update_fields=[
            "history_import_status",
            "history_import_token",
            "history_import_stage",
            "history_import_heartbeat_at",
            "history_import_last_error_message",
            "updated_at",
        ]
    )
    prepare_listenbrainz_history.delay(
        user_id=account.user_id, run_token=account.history_import_token
    )


def cancel_history_import(account):
    """Stop the current import chain. Listens already imported are kept."""
    from integrations.models import LastFMHistoryImportStatus

    _update_history(
        account.user_id,
        account.history_import_token,
        history_import_status=LastFMHistoryImportStatus.FAILED,
        history_import_token="",
        history_import_stage="",
        history_import_last_error_message=gettext_noop("Cancelled by user."),
    )


def _update_history(user_id, run_token, **fields):
    """Write import state only while ``run_token`` still owns the import."""
    from integrations.models import ListenBrainzAccount

    return helpers.retry_on_lock(
        lambda: ListenBrainzAccount.objects.filter(
            user_id=user_id, history_import_token=run_token
        ).update(updated_at=timezone.now(), **fields)
    )


def _pick_export(token, account):
    """Return a usable export: ours, one being prepared, or a new one."""
    if account.history_export_id:
        try:
            export = listenbrainz_api.get_export(token, account.history_export_id)
        except listenbrainz_api.ListenBrainzNotFoundError:
            export = None
        if export and export.get("status") != "failed":
            return export
    for export in listenbrainz_api.list_exports(token):
        # A bounded export is someone's partial range, not the full history.
        if (
            export.get("status") in {"waiting", "in_progress"}
            and not export.get("start_time")
            and not export.get("end_time")
        ):
            return export
    return listenbrainz_api.create_export(token)


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp())


def _fail_history(user_id, run_token, error):
    """Record why the import stopped, for the provider page."""
    from integrations.models import LastFMHistoryImportStatus

    known = isinstance(
        error, (listenbrainz_api.ListenBrainzAPIError, helpers.MediaImportError)
    )
    owned = _update_history(
        user_id,
        run_token,
        history_import_status=LastFMHistoryImportStatus.FAILED,
        history_import_stage="",
        history_import_last_error_message=(
            str(error)[:500] if known else gettext_noop("The history import failed.")
        ),
    )
    account = _account(user_id)
    if (
        owned
        and account
        and isinstance(error, listenbrainz_api.ListenBrainzAuthError)
    ):
        connection_health.record_failure(account, str(error), auth=True)


def _owned_account(user_id, run_token):
    account = _account(user_id)
    if account is None or not run_token or account.history_import_token != run_token:
        return None
    return account


def _require_music(user):
    if not getattr(user, "music_enabled", False):
        msg = gettext_noop("Turn on music tracking before importing ListenBrainz history.")
        raise helpers.MediaImportError(msg)


def _check_export(export, checks):
    """Return the export's status, or raise when waiting cannot help."""
    status = export.get("status")
    if status == "failed":
        msg = gettext_noop("ListenBrainz could not prepare the export. Try again later.")
        raise listenbrainz_api.ListenBrainzAPIError(msg)
    if status != "completed" and checks >= EXPORT_MAX_CHECKS:
        msg = gettext_noop("ListenBrainz did not finish the export in a day. Try again later.")
        raise listenbrainz_api.ListenBrainzAPIError(msg)
    return status


@shared_task(name="Wait for ListenBrainz export")
def prepare_listenbrainz_history(user_id, run_token, checks=0):
    """Ask ListenBrainz for a full export and check until it is ready.

    Waiting is done by scheduling the next check, so no worker sits idle.
    """
    account = _owned_account(user_id, run_token)
    if account is None:
        return gettext_noop("ListenBrainz history import cancelled.")

    try:
        _require_music(account.user)
        export = _pick_export(_token(account), account)
        status = _check_export(export, checks)
        export_id = export["export_id"]
    except Exception as error:
        _fail_history(user_id, run_token, error)
        raise

    owned = _update_history(
        user_id,
        run_token,
        history_export_id=export_id,
        history_import_stage="downloading" if status == "completed" else "preparing",
        history_import_heartbeat_at=timezone.now(),
    )
    if not owned:
        return gettext_noop("ListenBrainz history import cancelled.")
    if status == "completed":
        import_listenbrainz_history.delay(user_id=user_id, run_token=run_token)
        return gettext_noop("ListenBrainz export ready.")
    prepare_listenbrainz_history.apply_async(
        kwargs={"user_id": user_id, "run_token": run_token, "checks": checks + 1},
        countdown=min(
            EXPORT_FIRST_WAIT_SECONDS * (checks + 1), EXPORT_MAX_WAIT_SECONDS
        ),
    )
    return gettext_noop("Waiting for ListenBrainz to prepare the export.")


def _import_export(account, run_token):
    """Download the prepared export and run the ListenBrainz file import on it."""
    from integrations.imports import listenbrainz
    from integrations.models import LastFMHistoryImportStatus
    from integrations.tasks._media_imports import import_media

    user_id = account.user_id
    token = _token(account)
    export = listenbrainz_api.get_export(token, account.history_export_id)
    _update_history(
        user_id,
        run_token,
        history_import_status=LastFMHistoryImportStatus.RUNNING,
        history_import_stage="downloading",
        history_import_heartbeat_at=timezone.now(),
    )
    with tempfile.NamedTemporaryFile(suffix=".zip") as archive:
        listenbrainz_api.download_export(token, account.history_export_id, archive)
        if not zipfile.is_zipfile(archive):
            msg = gettext_noop("The export download was incomplete. Import again to retry.")
            raise listenbrainz_api.ListenBrainzAPIError(msg)
        archive.seek(0)
        # A cancel during the download must not start the import.
        if not _update_history(
            user_id,
            run_token,
            history_import_stage="importing",
            history_import_heartbeat_at=timezone.now(),
        ):
            return gettext_noop("ListenBrainz history import cancelled.")

        def cancelled():
            # Writing the heartbeat also asks whether this run still owns the
            # import: nothing is updated after a cancel or restart.
            return not _update_history(
                user_id, run_token, history_import_heartbeat_at=timezone.now()
            )

        message = import_media(
            listenbrainz.importer, archive, user_id, "new", should_stop=cancelled
        )

    # The export holds nothing newer than the moment it was requested, so make
    # sure polling starts no later than that.
    requested = _timestamp(export.get("created"))
    fields = {}
    current = _account(user_id)
    if requested and current and (current.last_fetch_timestamp_uts or 0) > requested:
        fields["last_fetch_timestamp_uts"] = requested
    _update_history(
        user_id,
        run_token,
        history_import_status=LastFMHistoryImportStatus.COMPLETED,
        history_import_stage="",
        history_export_id=None,
        history_import_completed_at=timezone.now(),
        history_import_last_error_message="",
        **fields,
    )
    return message


@shared_task(
    name="Import from ListenBrainz History",
    soft_time_limit=LISTENBRAINZ_IMPORT_SOFT_TIME_LIMIT,
    time_limit=LISTENBRAINZ_IMPORT_TIME_LIMIT,
)
def import_listenbrainz_history(user_id, run_token):
    """Download a prepared ListenBrainz export and import its listens."""
    account = _owned_account(user_id, run_token)
    if account is None or not account.history_export_id:
        return gettext_noop("ListenBrainz history import cancelled.")
    try:
        return _import_export(account, run_token)
    except Exception as error:
        _fail_history(user_id, run_token, error)
        raise
