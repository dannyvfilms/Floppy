"""Keep Rotten Tomatoes scores stored on titles so lists can sort by them.

A title page saves what it fetches; a scheduled batch looks up the rest of the
titles people track or list, a few at a time. The site has no API, so requests
are rate limited and a run stops as soon as the site keeps failing.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import requests
from django.conf import settings
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from app.models import TV, Anime, Item, MediaTypes, Movie, Season
from app.providers import rottentomatoes
from lists.models import CustomListItem

logger = logging.getLogger(__name__)

SCORED_MEDIA_TYPES = rottentomatoes.LINKED_MEDIA_TYPES
MATCHED_REFRESH_AGE = timedelta(days=30)
UNMATCHED_RETRY_AGE = timedelta(days=60)
FAILED_RETRY_AGE = timedelta(days=1)
BATCH_SIZE = 50
MAX_FAILURES_IN_A_ROW = 5


def store(item, data, now=None):
    """Save one lookup's result; an empty result records that nothing matched."""
    item.rt_tomatometer = (data.get("tomatometer") or {}).get("value")
    item.rt_popcornmeter = (data.get("popcornmeter") or {}).get("value")
    item.rt_url = data.get("url") or ""
    item.rt_checked_at = now or timezone.now()
    Item.objects.filter(pk=item.pk).update(
        rt_tomatometer=item.rt_tomatometer,
        rt_popcornmeter=item.rt_popcornmeter,
        rt_url=item.rt_url,
        rt_checked_at=item.rt_checked_at,
    )


def store_fetched(media_type, media_id, source, data, season_number=None):
    """Save the scores a title page just fetched, if it found any."""
    if not data:
        return
    # A grouped anime is stored as a TV item filed in the anime library.
    items = Item.objects.filter(
        Q(media_type=media_type) | Q(library_media_type=media_type),
        media_id=media_id,
        source=source,
    )
    if season_number is not None:
        items = items.filter(season_number=season_number)
    else:
        items = items.filter(season_number__isnull=True)
    for item in items:
        store(item, data)


def fetch(item):
    """Return the scores for a stored title; raise when the site fails."""
    resolved = rottentomatoes.stored_lookup(item)
    if resolved is None:
        return {}
    match = rottentomatoes.find_match(*resolved)
    if not match:
        return {}
    url = match["url"]
    if item.media_type == MediaTypes.SEASON.value:
        if not item.season_number:
            return {}
        url = f"{url}/s{item.season_number:02d}"
    try:
        page = rottentomatoes.page_scores(url)
    except requests.exceptions.RequestException as error:
        if rottentomatoes.is_not_found(error):
            return {}
        raise
    return {**page, "url": url} if page else {}


def candidates(now=None):
    """Return tracked or listed titles due a lookup, never-checked first."""
    now = now or timezone.now()
    wanted = Q(Exists(CustomListItem.objects.filter(item_id=OuterRef("pk"))))
    for model in (Movie, TV, Season, Anime):
        wanted |= Q(Exists(model.objects.filter(item_id=OuterRef("pk"))))
    due = (
        Q(rt_checked_at__isnull=True)
        | Q(rt_url__gt="", rt_checked_at__lte=now - MATCHED_REFRESH_AGE)
        | Q(rt_url="", rt_checked_at__lte=now - UNMATCHED_RETRY_AGE)
    )
    return (
        Item.objects.filter(wanted, due, media_type__in=SCORED_MEDIA_TYPES)
        .exclude(season_number=0)
        .order_by(F("rt_checked_at").asc(nulls_first=True), "-id")
    )


def backfill(limit=BATCH_SIZE):
    """Look up one batch of titles. Returns how many were saved."""
    if not settings.ROTTEN_TOMATOES:
        return 0
    saved = failures = 0
    for item in candidates()[:limit]:
        try:
            data = fetch(item)
        except Exception:
            logger.warning(
                "rottentomatoes_backfill_item_failed item_id=%s",
                item.id,
                exc_info=True,
            )
            # Come back tomorrow, so a title that always fails cannot block
            # the ones behind it.
            Item.objects.filter(pk=item.pk).update(
                rt_checked_at=timezone.now() - UNMATCHED_RETRY_AGE + FAILED_RETRY_AGE,
                rt_url="",
            )
            failures += 1
            if failures >= MAX_FAILURES_IN_A_ROW:
                break
            continue
        failures = 0
        store(item, data)
        saved += 1
    return saved
