"""Keep the collection copies of Jellyfin versions in step with the server.

One task stores an added item's versions; another, after a removal that left
versions linked, releases the ones the server no longer has. Both hold a
per-title lock, so two runs never link the same title at once.
"""

import logging
from contextlib import contextmanager

from celery import shared_task
from django.contrib.auth import get_user_model
from django.core.cache import cache

from app.models import Item
from integrations.connection_health import caused_by, record_failure
from integrations.imports.helpers import MediaImportError, decrypt_or_raise
from integrations.jellyfin_client import (
    JellyfinAuthError,
    JellyfinClient,
    JellyfinClientError,
)
from integrations.jellyfin_collection import (
    apply_jellyfin_item,
    connection_key,
    jellyfin_links_remain,
    release_missing_versions,
    sibling_keys,
    title_lock_key,
)
from integrations.source_sync import remove_collection_source_state
from integrations.tasks import _jellyfin_health

logger = logging.getLogger(__name__)

JELLYFIN_MEDIA_INFO_TASK_NAME = "Store Jellyfin media info"
JELLYFIN_VERSION_CHECK_TASK_NAME = "Check removed Jellyfin versions"
# Jellyfin can announce an item before it has read the file's streams, so
# the webhook waits a minute, and an item still without streams is read once
# more later.
JELLYFIN_MEDIA_INFO_DELAY_SECONDS = 60
NOT_PROBED_DELAY_SECONDS = 300
TITLE_LOCK_SECONDS = 300
TITLE_LOCK_RETRY_SECONDS = 30
TITLE_LOCK_RETRIES = 10
ERROR_FIELD = "last_pull_error_message"


@shared_task(bind=True, name=JELLYFIN_MEDIA_INFO_TASK_NAME)
def store_jellyfin_media_info(
    self,
    user_id,
    account_id,
    item_id,
    jellyfin_item_id,
    placeholder_id=None,
    waited_for_streams=False,
):
    """Store each version of one Jellyfin item as a copy of a Floppy item."""
    context = _context(user_id, account_id, item_id)
    if context is None:
        return "Skipped: the item or the Jellyfin connection is gone."
    user, account, item = context
    with _title_lock(self, user_id, item_id), _failures(self, account):
        client = _client(account)
        if client is None:
            return "Skipped: Jellyfin rejected the API key. Reconnect Jellyfin."
        jellyfin_item = client.get_item(jellyfin_item_id)
        if jellyfin_item is None:
            return "Skipped: Jellyfin no longer shows this item."
        if not _has_streams(jellyfin_item) and not waited_for_streams:
            store_jellyfin_media_info.apply_async(
                kwargs={
                    "user_id": user_id,
                    "account_id": account_id,
                    "item_id": item_id,
                    "jellyfin_item_id": jellyfin_item_id,
                    "placeholder_id": placeholder_id,
                    "waited_for_streams": True,
                },
                countdown=NOT_PROBED_DELAY_SECONDS,
            )
            return "Waiting for Jellyfin to read the file."
        changed = apply_jellyfin_item(
            user=user,
            item=item,
            key=_key(user, account),
            jellyfin_item=jellyfin_item,
            placeholder_id=placeholder_id,
            siblings=sibling_keys(user, account),
        )
    logger.info(
        "Stored Jellyfin media info for item %s: %s copies changed",
        item_id,
        changed,
    )
    return f"Stored Jellyfin media info: {changed} copies changed."


@shared_task(bind=True, name=JELLYFIN_VERSION_CHECK_TASK_NAME)
def check_removed_jellyfin_versions(self, user_id, account_id, item_id):
    """Release a title's linked versions the server no longer has.

    Once none is left, the title's Jellyfin ownership goes too.
    """
    from integrations.webhooks.jellyfin import (
        JELLYFIN_COLLECTION_SOURCE,
        source_instance_ids,
    )

    context = _context(user_id, account_id, item_id)
    if context is None:
        return "Skipped: the item or the Jellyfin connection is gone."
    user, account, item = context
    with _title_lock(self, user_id, item_id), _failures(self, account):
        client = _client(account)
        if client is None:
            return "Skipped: Jellyfin rejected the API key. Reconnect Jellyfin."
        collection_instance_id, _page_instance_id = source_instance_ids(user, account)
        key = connection_key(collection_instance_id)
        released = release_missing_versions(
            user=user, item=item, key=key, client=client
        )
        if not jellyfin_links_remain(user=user, item=item, key=key):
            remove_collection_source_state(
                user=user,
                item=item,
                source=JELLYFIN_COLLECTION_SOURCE,
                source_instance_id=collection_instance_id,
            )
    return f"Released {released} removed Jellyfin versions."


def _context(user_id, account_id, item_id):
    """Return ``(user, account, item)``, or None when one is gone or unusable."""
    user = get_user_model().objects.filter(id=user_id, is_active=True).first()
    account = _jellyfin_health.get_account(user, account_id) if user else None
    item = Item.objects.filter(id=item_id).first()
    if (
        item is None
        or not _jellyfin_health.has_credentials(account)
        or not account.jellyfin_user_id
    ):
        return None
    return user, account, item


def _client(account):
    """Return a client for the account, or None while its key is rejected."""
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
        return None
    return client


def _key(user, account):
    from integrations.webhooks.jellyfin import source_instance_ids

    collection_instance_id, _page_instance_id = source_instance_ids(user, account)
    return connection_key(collection_instance_id)


@contextmanager
def _title_lock(task, user_id, item_id):
    """Hold the title's lock, retrying the task while another run has it.

    After the retries run out (a stuck lock, or no cache), the run goes
    ahead unlocked rather than never.
    """
    key = title_lock_key(user_id, item_id)
    locked = bool(cache.add(key, task.request.id or 1, timeout=TITLE_LOCK_SECONDS))
    if not locked and task.request.retries < TITLE_LOCK_RETRIES:
        raise task.retry(
            countdown=TITLE_LOCK_RETRY_SECONDS,
            max_retries=TITLE_LOCK_RETRIES,
        )
    try:
        yield
    finally:
        if locked:
            cache.delete(key)


@contextmanager
def _failures(task, account):
    """Retry a transient Jellyfin error; record only a rejected API key.

    A rejected key marks the connection broken, which the user must fix. A
    transient error is no news for the connection page, so it is only logged.
    """
    try:
        yield
    except (JellyfinClientError, MediaImportError) as exc:
        logger.warning(
            "Jellyfin copy update failed for user %s account %s: %s",
            account.user_id,
            account.id,
            exc,
        )
        if caused_by(exc, JellyfinAuthError):
            record_failure(account, exc, auth=True, error_field=ERROR_FIELD)
        elif (
            caused_by(exc, JellyfinClientError)
            and task.request.retries < _jellyfin_health.MAX_RETRIES
        ):
            countdown = _jellyfin_health.RETRY_BASE_SECONDS * 2**task.request.retries
            raise task.retry(
                exc=exc,
                countdown=countdown,
                max_retries=_jellyfin_health.MAX_RETRIES,
            ) from exc
        raise


def _has_streams(jellyfin_item):
    return any(
        source.get("MediaStreams") for source in jellyfin_item.get("MediaSources") or []
    )
