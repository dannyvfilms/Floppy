"""Wide artwork and release year for History's list layout.

History entries carry portrait posters. The list layout shows a 16:9 thumbnail
instead, so a client asks for it and this adds, per entry, ``landscape`` (or
``None``), ``landscape_pending`` (a backdrop is being fetched) and
``release_year``. It runs when a response is built, never when a day is cached,
with a few bounded queries and one cache read per response page.
"""

from django.conf import settings
from django.core.cache import cache

from app import backdrops
from app.models import GameArtwork, Item, MediaTypes

# Album and podcast art is square and a video's own thumbnail is already wide.
_OWN_ART_TYPES = {
    MediaTypes.MUSIC.value,
    MediaTypes.PODCAST.value,
    "video",
}


def _item_id(entry):
    item = entry.get("item")
    return item.get("id") if isinstance(item, dict) else None


def _poster_images(rows):
    """Show and season posters of these episodes, which are not episode stills."""
    media_ids = {row["media_id"] for row in rows}
    if not media_ids:
        return set()
    return set(
        Item.objects.filter(
            media_id__in=media_ids,
            media_type__in=(MediaTypes.TV.value, MediaTypes.SEASON.value),
        ).values_list("source", "media_id", "image"),
    )


def _game_backdrops(rows):
    """Backdrops already resolved for these games, keyed by source and id."""
    if not rows:
        return {}
    return {
        (source, media_id): url
        for source, media_id, url in GameArtwork.objects.filter(
            media_id__in={row["media_id"] for row in rows},
        )
        .exclude(backdrop_url="")
        .values_list("source", "media_id", "backdrop_url")
    }


def attach_list_art(days):
    """Add ``landscape`` and ``release_year`` to every entry of these days."""
    entries = [entry for day in days for entry in day.get("entries", [])]
    rows = {
        row["id"]: row
        for row in Item.objects.filter(
            id__in={_item_id(entry) for entry in entries} - {None},
        ).values("id", "image", "release_datetime", "source", "media_id", "provider_external_ids")
    }
    posters = _poster_images(
        [
            rows[_item_id(entry)]
            for entry in entries
            if entry.get("media_type") == MediaTypes.EPISODE.value
            and _item_id(entry) in rows
        ],
    )

    games = _game_backdrops(
        [
            rows[_item_id(entry)]
            for entry in entries
            if entry.get("media_type") == MediaTypes.GAME.value
            and _item_id(entry) in rows
        ],
    )

    wanted = []
    for entry in entries:
        row = rows.get(_item_id(entry)) or {}
        released = row.get("release_datetime")
        entry["release_year"] = released.year if released else None
        entry["landscape"] = None
        entry["landscape_pending"] = False
        media_type = entry.get("media_type")
        if media_type in _OWN_ART_TYPES:
            continue
        # An episode's own image is its still, unless it only repeats a poster.
        still = row.get("image")
        if (
            media_type == MediaTypes.EPISODE.value
            and still not in (None, "", settings.IMG_NONE, entry.get("poster"))
            and (row.get("source"), row.get("media_id"), still) not in posters
        ):
            entry["landscape"] = still
            continue
        resolved = games.get((row.get("source"), row.get("media_id")))
        if media_type == MediaTypes.GAME.value and resolved:
            entry["landscape"] = resolved
            continue
        identity = {**row, **(entry.get("item") or {}), "media_type": media_type}
        key = backdrops.backdrop_cache_key(identity)
        if key:
            wanted.append((entry, key, identity))

    cached = cache.get_many({key for _, key, _ in wanted})
    missing = []
    for entry, key, identity in wanted:
        backdrop = cached.get(key)
        if backdrop is None:
            entry["landscape_pending"] = True
            missing.append(identity)
        elif backdrop != settings.IMG_NONE:
            entry["landscape"] = backdrop
    if missing:
        backdrops.schedule_backdrop_warm(missing)
    return days
