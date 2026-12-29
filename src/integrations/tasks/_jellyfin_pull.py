"""Celery tasks for automatic Jellyfin watch-history import.

No manual TSV export/upload required. Two tiers, tried in order for each run:

1. Playback Reporting plugin REST API (``submit_custom_query``) -- full
   per-play history with stable rowids, but only reachable with an admin
   API key and the plugin installed.
2. Core Jellyfin API UserData backfill -- one watch event per played item,
   works with any connected account, used as the fallback when tier 1
   isn't reachable.
"""

import logging

from celery import shared_task
from django.contrib.auth import get_user_model
from django.utils import timezone

import events
from app.mixins import disable_fetch_releases
from integrations.imports import media_types
from integrations.imports.helpers import MediaImportError, decrypt_or_raise
from integrations.imports.jellyfin_playback_reporting import (
    JellyfinPlaybackReportingImporter,
)
from integrations.jellyfin_client import JellyfinClient, JellyfinClientError
from integrations.tasks import _jellyfin_health

logger = logging.getLogger(__name__)

JELLYFIN_PULL_TASK_NAME = "Pull Jellyfin watch history"
JELLYFIN_PULL_INTERVAL_MINUTES = 240
PLAYBACK_ACTIVITY_PAGE_SIZE = 2000
# Safety cap on pages fetched per run; a very large backlog just continues
# on the next scheduled/manual run rather than blocking the worker.
PLAYBACK_ACTIVITY_MAX_PAGES = 25

ACCOUNT_UPDATE_FIELDS = [
    "playback_reporting_available",
    "library_backfill_completed_at",
    "last_pull_at",
    "last_pull_error_message",
    "connection_broken",
]


def _fetch_new_playback_activity(client, account):
    """Page through new Playback Reporting rows since the stored cursor."""
    starting_cursor = account.playback_reporting_last_rowid or 0
    since_rowid = starting_cursor

    entries: list[dict] = []
    for _ in range(PLAYBACK_ACTIVITY_MAX_PAGES):
        page = client.fetch_playback_activity(since_rowid, PLAYBACK_ACTIVITY_PAGE_SIZE)
        if not page:
            break
        entries.extend(page)
        next_cursor = max(
            (entry["rowid"] for entry in page if type(entry.get("rowid")) is int),
            default=since_rowid,
        )
        if next_cursor <= since_rowid or len(page) < PLAYBACK_ACTIVITY_PAGE_SIZE:
            break
        since_rowid = next_cursor
    return entries, starting_cursor


def _run_playback_activity_pull(user, account, client) -> dict | None:
    """Try the Playback Reporting API tier; return None if it's unavailable."""
    # Reprobe whenever it isn't confirmed available, not just on the very
    # first run: a prior "unavailable" result can be a transient outage, a
    # plugin installed after the fact, or a key that later gained admin
    # access. The probe is a single cheap GET, so retrying it every run
    # this tier is skipped is worth the self-healing.
    available = account.playback_reporting_available
    if not available:
        available = client.probe_playback_reporting()
    if not available:
        return None

    try:
        entries, starting_cursor = _fetch_new_playback_activity(client, account)
    except JellyfinClientError as exc:
        # The probe endpoint can succeed while the actual query endpoint
        # still fails (e.g. a broken/incompatible Playback Reporting plugin
        # on the user's server) -- treat it the same as "unavailable" and
        # fall back to the library backfill tier instead of failing the run.
        logger.warning(
            "Jellyfin Playback Reporting fetch failed for user %s, "
            "falling back to library backfill: %s",
            user.id,
            exc,
        )
        return None

    importer = JellyfinPlaybackReportingImporter(user, account)
    counts, warnings, _ = importer.import_activity_rows(entries, minimum_cursor=starting_cursor)

    account.playback_reporting_available = True
    return {"tier": "playback_reporting", "counts": counts, "warnings": warnings}


def _run_library_backfill(user, account) -> dict:
    """Fall back to the core-API UserData backfill tier."""
    importer = JellyfinPlaybackReportingImporter(user, account)
    counts, warnings = importer.import_library_backfill()
    account.playback_reporting_available = False
    account.library_backfill_completed_at = timezone.now()
    return {"tier": "library_backfill", "counts": counts, "warnings": warnings}


def _format_pull_message(result: dict) -> str:
    counts = result["counts"]
    imported = sum(counts.values())
    tier_label = (
        "Playback Reporting history"
        if result["tier"] == "playback_reporting"
        else "current watched state"
    )
    message = (
        f"Jellyfin auto-import ({tier_label}): imported {imported} new play(s)."
        if imported
        else f"Jellyfin auto-import ({tier_label}): nothing new to import."
    )
    if result["warnings"]:
        message = f"{message}\n{result['warnings']}"
    return message


@shared_task(name="Retry retained Jellyfin playback events")
def retry_jellyfin_source_events(user_id, account_id):
    """Reconsider retained events against the connection's current catalog."""
    from integrations.models import JellyfinAccount

    account = (
        JellyfinAccount.objects.select_related("user")
        .filter(pk=account_id, user_id=user_id, user__is_active=True)
        .first()
    )
    if account and account.is_connected and not account.connection_broken:
        with disable_fetch_releases(), media_types.scope(
            "jellyfin_playback_reporting",
            media_types.saved(account.user, "jellyfin_playback_reporting"),
        ):
            counts, _warnings, _cursor = JellyfinPlaybackReportingImporter(
                account.user, account
            ).import_activity_rows([])
        if any(counts.values()):
            events.tasks.reload_calendar.delay()


@shared_task(name="Retry retained Trakt playback events")
def retry_trakt_source_events(user_id, reference_id):
    """Reconsider only this viewer's saved Trakt observations."""
    from integrations.imports.trakt import retry_retained_playback

    return retry_retained_playback(user_id, reference_id)


@shared_task(bind=True, name=JELLYFIN_PULL_TASK_NAME)
def pull_jellyfin_history(self, user_id, account_id=None):
    """Pull one Jellyfin connection's watch history -- no manual export needed."""
    user = get_user_model().objects.get(id=user_id)
    account, queued = _jellyfin_health.pick_account(
        pull_jellyfin_history,
        user,
        account_id,
    )
    if queued:
        return queued
    if not _jellyfin_health.has_credentials(account):
        msg = "Connect Jellyfin before importing history."
        raise MediaImportError(msg)

    try:
        api_key = decrypt_or_raise(account.api_key)
        client = JellyfinClient(
            account.base_url,
            api_key,
            account.jellyfin_user_id or None,
        )
        if not _jellyfin_health.reprobe_if_broken(
            account,
            error_field="last_pull_error_message",
            client=client,
        ):
            return "Skipped: Jellyfin rejected the API key. Reconnect Jellyfin."

        # A large initial backfill can complete thousands of movies/episodes
        # in one run; each one would otherwise trigger its own per-item
        # Item.fetch_releases()/reload_calendar task. Suppress those (same
        # as import_media()) and do a single bounded catch-up afterward.
        with disable_fetch_releases(), media_types.scope(
            "jellyfin_playback_reporting",
            media_types.saved(user, "jellyfin_playback_reporting"),
        ):
            result = _run_playback_activity_pull(user, account, client)
            if result is None:
                account.playback_reporting_available = False
                result = _run_library_backfill(user, account)
    except (JellyfinClientError, MediaImportError) as exc:
        logger.warning(
            "Jellyfin history pull failed for user %s account %s: %s",
            user_id,
            account_id,
            exc,
        )
        _jellyfin_health.handle_failure(
            self,
            account,
            exc,
            error_field="last_pull_error_message",
        )
        raise

    account.last_pull_at = timezone.now()
    account.last_pull_error_message = ""
    account.connection_broken = False
    saved = type(account).objects.filter(
        pk=account.pk, user_id=user.pk, server_id=account.server_id,
        jellyfin_user_id=account.jellyfin_user_id, base_url=account.base_url,
    ).update(**{field: getattr(account, field) for field in ACCOUNT_UPDATE_FIELDS})
    if not saved:
        message = "The Jellyfin connection changed before the history pull finished."
        raise MediaImportError(message)

    if sum(result["counts"].values()):
        events.tasks.reload_calendar.delay()

    return _format_pull_message(result)
