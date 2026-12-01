"""Push a detail-page title to the connected Plex account's watchlist.

The read side (``integrations.plex_watchlist``) mirrors Plex's watchlist
into Floppy Planning. This module is the only writer in the opposite
direction: it puts a catalog title on the Plex watchlist, which downstream
tools such as watchlistarr then feed into Sonarr/Radarr.

Plex keys the watchlist by the item's cloud (Discover) identity, not by a
library rating key: a catalog title always has a ``plex://`` GUID, and the
cloud rating key is that GUID's last segment. So a title the user's servers
do not own can still be watchlisted. The resolved key is cached on the
item under ``provider_external_ids["plex_cloud_key"]``; provider syncs may
overwrite that dictionary wholesale, which is safe — a missing key simply
triggers a fresh lookup, the same convergence rule the Trakt chip ships
with (#2171).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models import Item, MediaTypes, Sources
from integrations import plex as plex_api

PUSH_MEDIA_TYPES = {
    MediaTypes.MOVIE.value: "movie",
    MediaTypes.TV.value: "show",
    MediaTypes.ANIME.value: "show",
    MediaTypes.SEASON.value: "show",
}

CLOUD_KEY_FIELD = "plex_cloud_key"


class PlexWatchlistPushError(Exception):
    """Raised when a title cannot be pushed to the Plex watchlist."""


@dataclass(frozen=True)
class PlexWatchlistState:
    """What the Plex panel shows: the resolved item and its watchlist state."""

    title: str
    rating_key: str
    on_watchlist: bool


def resolve_target_item(source: str, media_type: str, media_id: str) -> Item | None:
    """Return the Item a detail page's Plex watchlist action should use.

    Seasons are keyed by the show's media id, and the Plex watchlist acts on
    shows as a whole, so season and anime routes land on the TV row. Anime
    shows exist both as anime rows and as TV rows grouped into the anime
    library bucket, so both media types are accepted.
    """
    if media_type not in PUSH_MEDIA_TYPES:
        return None
    if source != Sources.TMDB.value:
        return None
    wanted_types = {
        MediaTypes.MOVIE.value: [MediaTypes.MOVIE.value],
        MediaTypes.TV.value: [MediaTypes.TV.value, MediaTypes.ANIME.value],
        MediaTypes.ANIME.value: [MediaTypes.ANIME.value, MediaTypes.TV.value],
        MediaTypes.SEASON.value: [MediaTypes.TV.value, MediaTypes.ANIME.value],
    }[media_type]
    for item_type in wanted_types:
        item = Item.objects.filter(
            source=source, media_type=item_type, media_id=str(media_id)
        ).first()
        if item is not None:
            return item
    return None


def candidate_guids(item: Item) -> list[str]:
    """Return the Plex GUIDs that can identify this item in the catalog."""
    external_ids = item.provider_external_ids or {}
    guids = []
    imdb_id = external_ids.get("imdb_id")
    if imdb_id:
        guids.append(f"imdb://{imdb_id}")
    if item.source == Sources.TMDB.value:
        guids.append(f"tmdb://{item.media_id}")
    tvdb_id = external_ids.get("tvdb_id")
    if tvdb_id:
        guids.append(f"tvdb://{tvdb_id}")
    return list(dict.fromkeys(guids))


def _entry_guids(entry: dict) -> list[str]:
    """Return the plain GUID strings a Plex metadata entry carries."""
    guids = []
    for guid in entry.get("Guid") or []:
        value = guid.get("id") if isinstance(guid, dict) else guid
        if value:
            guids.append(str(value))
    guid = entry.get("guid")
    if guid:
        guids.append(str(guid))
    return guids


def _entry_rating_key(entry: dict) -> str:
    """Return the cloud rating key: the stored key or the plex:// suffix."""
    rating_key = str(entry.get("ratingKey") or "").strip()
    if rating_key:
        return rating_key
    for guid in _entry_guids(entry):
        if guid.startswith("plex://"):
            return guid.rsplit("/", 1)[-1]
    return ""


def _matching_entry(entries: list[dict], kind: str, guids: list[str]) -> dict | None:
    """Return the catalog entry whose type and external ids match the item.

    No leniency: a same-titled entry that does not carry one of our external
    ids is a different title, and guessing here would watchlist the wrong
    thing on someone's Plex account.
    """
    wanted = set(guids)
    for entry in entries:
        if entry.get("type") == kind and wanted.intersection(_entry_guids(entry)):
            return entry
    return None


def _normalise_title(title: object) -> str:
    return str(title or "").casefold().strip().strip("?!: ")


def _title_year_match(
    entries: list[dict], kind: str, title: str, year: int | None
) -> dict | None:
    """Last resort when the catalog row carries no external ids at all.

    Accepts exactly one candidate whose title is equal (case-insensitive) and,
    when we know the release year, whose year agrees. Ambiguity is refusal:
    if several rows tie, none is trusted.
    """
    wanted_title = _normalise_title(title)
    if not wanted_title:
        return None
    matches = []
    for entry in entries:
        if entry.get("type") != kind:
            continue
        if [g for g in _entry_guids(entry) if not g.startswith("plex://")]:
            continue  # rows with external ids are the strict matcher's business
        if _normalise_title(entry.get("title")) != wanted_title:
            continue
        if (
            year
            and str(entry.get("year") or "")
            and not str(entry.get("year")).startswith(str(year))
        ):
            continue
        matches.append(entry)
    return matches[0] if len(matches) == 1 else None


def remember_cloud_key(item: Item, rating_key: str) -> None:
    """Cache the resolved cloud key on the item without clobbering other ids."""
    external_ids = dict(item.provider_external_ids or {})
    if external_ids.get(CLOUD_KEY_FIELD) == rating_key:
        return
    external_ids[CLOUD_KEY_FIELD] = rating_key
    item.provider_external_ids = external_ids
    item.save(update_fields=["provider_external_ids"])


def cloud_rating_key(item: Item, plex_token: str, *, refresh: bool = False) -> str:
    """Resolve (and cache) the Plex cloud rating key for an item.

    The lookup order is deliberately deterministic: a stored key needs no
    request; otherwise a catalog search by title is matched strictly on our
    external ids, and only when Plex's own rows carry no ids at all does a
    unique title-and-year agreement count.
    """
    kind = PUSH_MEDIA_TYPES.get(item.media_type)
    if kind is None:
        msg = f"Plex watchlist does not support {item.media_type} items"
        raise PlexWatchlistPushError(msg)

    stored = (item.provider_external_ids or {}).get(CLOUD_KEY_FIELD)
    if stored and not refresh:
        return str(stored)

    if not item.title:
        msg = f"Plex cannot match {item.pk} without a title."
        raise PlexWatchlistPushError(msg)

    guids = candidate_guids(item)
    candidates = plex_api.search_cloud_items(plex_token, item.title, kind=kind)
    entry = _matching_entry(candidates, kind, guids)
    if entry is None:
        year = item.release_datetime.year if item.release_datetime else None
        entry = _title_year_match(candidates, kind, item.title, year)

    if entry is None:
        msg = f"Plex could not match {item.title} in its catalog."
        raise PlexWatchlistPushError(msg)

    rating_key = _entry_rating_key(entry)
    if not rating_key:
        msg = f"Plex returned no watchlist key for {item.title}."
        raise PlexWatchlistPushError(msg)

    remember_cloud_key(item, rating_key)
    return rating_key


def watchlist_state(user, item: Item) -> PlexWatchlistState:
    """Return whether the connected Plex account has the item watchlisted."""
    plex_account = getattr(user, "plex_account", None)
    if plex_account is None or not plex_account.plex_token:
        msg = "Connect Plex before changing the watchlist."
        raise PlexWatchlistPushError(msg)
    token = plex_account.plex_token
    rating_key = cloud_rating_key(item, token)
    on_watchlist = bool(plex_api.watchlisted_at(token, rating_key))
    return PlexWatchlistState(
        title=item.title, rating_key=rating_key, on_watchlist=on_watchlist
    )


def toggle_watchlist(user, item: Item) -> bool:
    """Add the item to the Plex watchlist, or remove it when already there.

    Returns the resulting state: True when the title ended up watchlisted.
    """
    state = watchlist_state(user, item)
    token = user.plex_account.plex_token
    if state.on_watchlist:
        plex_api.remove_from_watchlist(token, state.rating_key)
        return False
    plex_api.add_to_watchlist(token, state.rating_key)
    return True
