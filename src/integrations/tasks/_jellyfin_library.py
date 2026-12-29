"""Add the movies already on a Jellyfin server to the collection.

``ItemAdded`` only reports what arrives after the webhook is set up. This reads
everything the connected Jellyfin user can see and records each movie the same
way: ownership, the link to its Jellyfin page, and one copy per version with its
media info. It only adds and updates. Nothing is removed, so a failed or partial
listing can't lose anything, and running it again is safe.

A large library takes longer than one task may run, so a run stops after
``RUN_BUDGET_SECONDS`` and queues the rest.
"""

import logging
import time

from celery import shared_task
from django.contrib.auth import get_user_model
from django.core.cache import cache

import events
from app.mixins import disable_fetch_releases
from app.models import CollectionEntrySource
from app.providers import services
from integrations import import_progress
from integrations.connection_health import record_failure
from integrations.imports.helpers import MediaImportError, decrypt_or_raise
from integrations.jellyfin_client import (
    JellyfinAuthError,
    JellyfinClient,
    JellyfinClientError,
)
from integrations.jellyfin_collection import (
    apply_jellyfin_item,
    connection_key,
    link_record_id,
    title_lock_key,
)
from integrations.source_sync import JELLYFIN_COPY_SOURCES
from integrations.tasks import _jellyfin_health

logger = logging.getLogger(__name__)

JELLYFIN_LIBRARY_TASK_NAME = "Import from Jellyfin Library"
RUN_BUDGET_SECONDS = 600
PROGRESS_LOG_EVERY = 250
# Longer than one run, so a queued continuation keeps the connection claimed.
IMPORT_LOCK_SECONDS = 60 * 60
ERROR_FIELD = "last_pull_error_message"
COUNT_KEYS = ("scanned", "added", "updated", "unmatched", "failed")


@shared_task(bind=True, name=JELLYFIN_LIBRARY_TASK_NAME)
def import_jellyfin_library(self, user_id, account_id, start_index=0, counts=None):
    """Record every movie the connection's Jellyfin user can see."""
    user = get_user_model().objects.filter(id=user_id, is_active=True).first()
    account = _jellyfin_health.get_account(user, account_id) if user else None
    if not _jellyfin_health.has_credentials(account) or not account.jellyfin_user_id:
        msg = "Connect Jellyfin before importing its library."
        raise MediaImportError(msg)

    lock_key = f"jellyfin_library_import:{account.id}"
    owner = self.request.id or "direct"
    # A continuation carries the first run's counts, and takes over its claim.
    if counts is None and not cache.add(lock_key, owner, IMPORT_LOCK_SECONDS):
        return "Skipped: a library import is already running for this connection."
    cache.set(lock_key, owner, IMPORT_LOCK_SECONDS)
    counts = {key: (counts or {}).get(key, 0) for key in COUNT_KEYS}

    more = False
    try:
        more = _run(self, user, account, start_index, counts)
    finally:
        if not more:
            cache.delete(lock_key)

    if more:
        import_jellyfin_library.apply_async(
            kwargs={
                "user_id": user_id,
                "account_id": account_id,
                "start_index": start_index + more,
                "counts": counts,
            },
        )
        return f"Checked {counts['scanned']} movies so far; continuing."
    if counts["added"]:
        events.tasks.reload_calendar.delay()
    logger.info("Jellyfin library import finished for account %s: %s", account_id, counts)
    return _summary(counts)


def _run(task, user, account, start_index, counts):
    """Work through the listing; return how many were read if the time ran out."""
    try:
        client = JellyfinClient(
            account.base_url,
            decrypt_or_raise(account.api_key),
            account.jellyfin_user_id,
        )
        if not _jellyfin_health.reprobe_if_broken(
            account,
            error_field=ERROR_FIELD,
            client=client,
        ):
            msg = "Jellyfin rejected the API key. Reconnect Jellyfin."
            raise MediaImportError(msg)

        logger.info(
            "Jellyfin library import started for account %s at %s",
            account.id,
            start_index,
        )
        started = time.monotonic()
        movies = client.iter_library_items(
            start_index=start_index,
            IncludeItemTypes="Movie",
            Fields="ProviderIds,MediaSources",
            # A stable order, with new files at the end, so a continuation
            # neither skips nor repeats titles.
            SortBy="DateCreated,SortName",
            SortOrder="Ascending",
        )
        with disable_fetch_releases(), import_progress.tracking(task.request.id):
            for read, movie in enumerate(movies, start=1):
                _import_movie(user, account, movie, counts)
                import_progress.report(start_index + read, None, "Jellyfin library")
                if read % PROGRESS_LOG_EVERY == 0:
                    logger.info(
                        "Jellyfin library import progress for account %s: %s",
                        account.id,
                        counts,
                    )
                if time.monotonic() - started > RUN_BUDGET_SECONDS:
                    return read
    except JellyfinAuthError as exc:
        record_failure(account, exc, auth=True, error_field=ERROR_FIELD)
        msg = "Jellyfin rejected the API key. Reconnect Jellyfin."
        raise MediaImportError(msg) from exc
    except JellyfinClientError as exc:
        msg = (
            f"Jellyfin stopped answering after {counts['scanned']} movies. "
            "What was already added is kept; run the import again."
        )
        raise MediaImportError(msg) from exc
    return 0


def _import_movie(user, account, movie, counts):
    """Record one listed movie, counting what happened to it."""
    from integrations.webhooks.jellyfin import (
        JellyfinWebhookProcessor,
        source_instance_ids,
    )

    # A placeholder Jellyfin lists for a film it has no file for.
    if movie.get("LocationType") == "Virtual" or not movie.get("Id"):
        return
    counts["scanned"] += 1
    try:
        recorded = JellyfinWebhookProcessor().add_library_movie(user, account, movie)
        if recorded is None:
            counts["unmatched"] += 1
            return
        item, created_id = recorded
        counts["added"] += int(created_id is not None)

        lock_key = title_lock_key(user.id, item.id)
        if not cache.add(lock_key, "library-import", timeout=300):
            # An ItemAdded is writing this title: its task reads it again.
            _queue_media_info(user, account, item, movie["Id"], created_id)
            return
        try:
            collection_instance_id, _page_instance_id = source_instance_ids(
                user,
                account,
            )
            changed = apply_jellyfin_item(
                user=user,
                item=item,
                key=connection_key(collection_instance_id),
                jellyfin_item=_without_sibling_versions(user, account, movie),
                placeholder_id=created_id,
            )
        finally:
            cache.delete(lock_key)
        counts["updated"] += int(bool(changed) and created_id is None)
    except services.ProviderAPIError as exc:
        logger.warning("Jellyfin library import could not look up a movie: %s", exc)
        counts["failed"] += 1


def _queue_media_info(user, account, item, jellyfin_item_id, placeholder_id):
    from integrations.tasks._jellyfin_collection import store_jellyfin_media_info

    store_jellyfin_media_info.apply_async(
        kwargs={
            "user_id": user.id,
            "account_id": account.id,
            "item_id": item.id,
            "jellyfin_item_id": jellyfin_item_id,
            "placeholder_id": placeholder_id,
        },
        countdown=60,
    )


def _without_sibling_versions(user, account, movie):
    """Drop versions another connection to the same server already copied.

    Two Jellyfin users on one server see the same files; each file keeps one
    copy.
    """
    from integrations.webhooks.jellyfin import source_instance_ids

    if not account.server_id:
        return movie
    prefixes = [
        connection_key(source_instance_ids(user, sibling)[0])
        for sibling in user.jellyfin_accounts.filter(
            server_id=account.server_id,
        ).exclude(pk=account.pk)
    ]
    if not prefixes:
        return movie
    sources = [
        source
        for source in movie.get("MediaSources") or []
        if not CollectionEntrySource.objects.filter(
            user=user,
            source__in=JELLYFIN_COPY_SOURCES,
            source_record_id__in=[
                link_record_id(prefix, source.get("Id")) for prefix in prefixes
            ],
        ).exists()
    ]
    return {**movie, "MediaSources": sources}


def _summary(counts):
    line = (
        f"Checked {counts['scanned']} movies: {counts['added']} new in your "
        f"collection, {counts['updated']} updated."
    )
    if counts["unmatched"]:
        line += (
            f" {counts['unmatched']} had no TMDB, IMDb or TVDB match and were "
            "left out."
        )
    if counts["failed"]:
        line += f" {counts['failed']} could not be looked up; run the import again."
    return line
