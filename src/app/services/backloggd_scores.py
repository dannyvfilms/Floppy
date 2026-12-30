"""Keep stored Backloggd community scores fresh.

One request per game, only when someone opens its page, shared by everyone on
the instance. There is no backfill: Floppy never crawls Backloggd.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from http import HTTPStatus

import requests
from django.core.cache import cache
from django.utils import timezone

from app.models import MediaTypes, Sources
from app.providers import backloggd, services

logger = logging.getLogger(__name__)

MATCHED_REFRESH_AGE = timedelta(days=7)
UNMATCHED_RETRY_AGE = timedelta(days=30)
QUEUE_LOCK_KEY = "backloggd_refresh:{item_id}"
# Also the wait before retrying a game whose fetch failed.
QUEUE_LOCK_SECONDS = 60 * 60
# Set when Backloggd refuses a request: nothing more is asked for a day.
BLOCKED_KEY = "backloggd_blocked"
BLOCKED_SECONDS = 60 * 60 * 24
_REFUSALS = (HTTPStatus.FORBIDDEN, HTTPStatus.TOO_MANY_REQUESTS)


def needs_refresh(item, now=None):
    """Return whether an IGDB game's stored score is missing or stale."""
    if (
        item is None
        or item.media_type != MediaTypes.GAME.value
        or item.source != Sources.IGDB.value
    ):
        return False
    if item.backloggd_checked_at is None:
        return True
    now = now or timezone.now()
    max_age = MATCHED_REFRESH_AGE if item.backloggd_url else UNMATCHED_RETRY_AGE
    return now - item.backloggd_checked_at >= max_age


def refresh_item(item):
    """Fetch and store one game's score.

    Returns "updated", "unmatched" or "skipped". A page is accepted only when it
    names the same IGDB game number as the item, so a remake or edition sharing
    an address never lends its score. Errors propagate and change nothing.
    """
    if not _may_ask(item):
        return "skipped"

    url = item.backloggd_url
    slug = url.rstrip("/").rsplit("/", 1)[-1] if url else _igdb_slug(item)
    page = _fetch(slug) if slug else None
    matched = page is not None and page["game_id"] == str(item.media_id)

    item.backloggd_url = backloggd.game_url(slug) if matched else None
    item.backloggd_rating = page["rating"] if matched else None
    item.backloggd_rating_count = page["count"] if matched else None
    item.backloggd_checked_at = timezone.now()
    item.save(
        update_fields=[
            "backloggd_url",
            "backloggd_rating",
            "backloggd_rating_count",
            "backloggd_checked_at",
        ],
    )
    return "updated" if matched else "unmatched"


def _may_ask(item):
    """Return whether a request for this game is wanted and welcome."""
    return (
        backloggd.is_enabled()
        and needs_refresh(item)
        and not cache.get(BLOCKED_KEY)
    )


def _fetch(slug):
    """Fetch a game page, backing off for everyone if Backloggd refuses."""
    try:
        return backloggd.fetch_game_page(slug)
    except (services.ProviderAPIError, requests.exceptions.HTTPError) as error:
        # api_request raises either one, depending on the status.
        status = getattr(error.response, "status_code", None)
        if status in _REFUSALS:
            cache.set(BLOCKED_KEY, True, timeout=BLOCKED_SECONDS)
            logger.warning("backloggd_refused status=%s", status)
        raise


def _igdb_slug(item):
    """Return the slug IGDB gives this game."""
    metadata = services.get_media_metadata(
        MediaTypes.GAME.value,
        item.media_id,
        Sources.IGDB.value,
    )
    return backloggd.slug_from_igdb_url((metadata or {}).get("source_url"))


def queue_refresh(item):
    """Queue a background refresh for a game page, at most once per window."""
    if not _may_ask(item):
        return False
    lock_key = QUEUE_LOCK_KEY.format(item_id=item.id)
    if not cache.add(lock_key, True, timeout=QUEUE_LOCK_SECONDS):
        return False
    try:
        from app.tasks_backloggd import refresh_item_backloggd_score

        refresh_item_backloggd_score.delay(item.id)
    except Exception:
        cache.delete(lock_key)
        logger.warning(
            "backloggd_refresh_schedule_failed item_id=%s",
            item.id,
            exc_info=True,
        )
        return False
    return True
