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

from dataclasses import dataclass, field
from urllib.parse import quote

from django.core.cache import cache

from app import helpers
from app.models import Item, MediaTypes, Sources
from integrations import plex as plex_api

# Plex Web's Discover page deep link: the cloud rating key is the last segment
# of the item's plex:// GUID, not a server library key.
PLEX_ITEM_PAGE_URL = (
    "https://app.plex.tv/desktop/#!/provider/tv.plex.provider.discover/details"
    "?key=%2Flibrary%2Fmetadata%2F{rating_key}"
)

# A resolved cloud key is title identity, not account state, so it can be
# shared across users. Tracked items persist it on the row; untracked Discover
# titles have nowhere to store it, so a route-level cache keeps repeat page
# loads from re-searching Plex.
CLOUD_KEY_CACHE_TTL = 60 * 60 * 24 * 7
# A miss expires sooner: Plex fixes catalog metadata over time, and a title
# should be able to gain its link without waiting a week.
CLOUD_KEY_MISS_TTL = 60 * 60 * 6


def item_page_url(rating_key: str) -> str:
    """Return the Plex Web Discover page for a cloud rating key."""
    return PLEX_ITEM_PAGE_URL.format(rating_key=quote(str(rating_key), safe=""))


def _cache_media_type(source: str, media_type: str) -> str:
    """Collapse routes that resolve to the same Plex show into one cache slot."""
    if source == Sources.TMDB.value and media_type in (
        MediaTypes.SEASON.value,
        MediaTypes.ANIME.value,
    ):
        return MediaTypes.TV.value
    return media_type


def cloud_key_cache_key(source: str, media_type: str, media_id: object) -> str:
    """Return the cache key for a route's resolved Plex cloud rating key."""
    return (
        f"plex_cloud_key:{source}:{_cache_media_type(source, media_type)}:{media_id}"
    )


def cached_cloud_key(source: str, media_type: str, media_id: object) -> str | None:
    """Return a previously resolved cloud key for this route, if any.

    ``None`` means nothing is known yet; an empty string means a lookup was
    attempted and Plex could not identify the title, so callers should not
    retry on every page load.
    """
    value = cache.get(cloud_key_cache_key(source, media_type, media_id))
    return None if value is None else str(value)


def remember_cached_cloud_key(
    source: str, media_type: str, media_id: object, rating_key: str
) -> None:
    """Cache a route's resolved cloud key, or "" for a known miss."""
    cache.set(
        cloud_key_cache_key(source, media_type, media_id),
        str(rating_key),
        CLOUD_KEY_CACHE_TTL,
    )


def remember_cloud_key_miss(source: str, media_type: str, media_id: object) -> None:
    """Remember that Plex could not identify a route, so it is not retried."""
    cache.set(
        cloud_key_cache_key(source, media_type, media_id),
        "",
        CLOUD_KEY_MISS_TTL,
    )


_PLEX_GUID_PREFIXES = ("movie/", "show/", "episode/", "season/", "collection/")


def cloud_key_from_guid(value: object) -> str:
    """Return the cloud rating key from a Plex GUID or its bare suffix.

    Accepts ``plex://movie/<key>`` and the ``movie/<key>`` form Floppy stores
    after stripping the scheme. A non-Plex GUID (``imdb://...``) yields an
    empty string so it can never be mistaken for a cloud key.
    """
    text = str(value or "").strip()
    if text.startswith("plex://"):
        text = text[len("plex://") :]
    elif not text.startswith(_PLEX_GUID_PREFIXES):
        return ""
    text = text.split("?", 1)[0].rstrip("/")
    return text.rsplit("/", 1)[-1] if "/" in text else ""


def cloud_key_from_metadata(metadata: dict | None) -> str:
    """Return the cloud rating key from a Plex metadata payload, if present."""
    if not isinstance(metadata, dict):
        return ""
    for guid in metadata.get("Guid") or []:
        value = guid.get("id") if isinstance(guid, dict) else guid
        key = cloud_key_from_guid(value)
        if key:
            return key
    return cloud_key_from_guid(metadata.get("guid"))


def _synced_cloud_key(target: PlexTarget) -> str:
    """Return a cloud key Floppy already cached for this title.

    Two existing caches carry Plex's own identity, so neither needs a search:
    a ``plex_guid`` stored on the item, and the inbound watchlist ledger's
    ``plex_guid``. Both are cloud GUIDs, not server library keys.
    """
    external_ids = target.external_ids or {}
    for name in (CLOUD_KEY_FIELD, "plex_guid"):
        key = cloud_key_from_guid(external_ids.get(name))
        if key:
            return key

    item = target.cache_item
    if item is None or item.pk is None:
        return ""
    from integrations.models import PlexWatchlistSyncItem

    guid = (
        PlexWatchlistSyncItem.objects.filter(item=item)
        .exclude(plex_guid="")
        .values_list("plex_guid", flat=True)
        .first()
    )
    return cloud_key_from_guid(guid)


def _server_cloud_key(user, target: PlexTarget, plex_token: str) -> str:
    """Return the cloud key from the copy's Plex server metadata, if known.

    The Players link already caches the server rating key and URI. Plex's
    server metadata for that copy carries its ``plex://`` GUID, so one local
    request proves identity without a cloud search. A missing server copy, an
    unreachable server, or a legacy agent GUID all fall through to the search.
    """
    item = target.cache_item
    if user is None or item is None or item.pk is None:
        return ""
    from app.models import CollectionEntry

    entry = (
        CollectionEntry.objects.filter(
            user=user,
            item=item,
            plex_rating_key__isnull=False,
        )
        .exclude(plex_rating_key="")
        .values("plex_rating_key", "plex_uri")
        .first()
    )
    if not entry or not entry["plex_uri"]:
        return ""
    try:
        # Opportunistic: a slow or offline server must not stall the chip, so
        # time out quickly and fall through to the catalog search.
        metadata = plex_api.fetch_metadata(
            plex_token, entry["plex_uri"], entry["plex_rating_key"], timeout=5
        )
    except plex_api.PlexClientError:
        return ""
    return cloud_key_from_metadata(metadata)


PUSH_MEDIA_TYPES = {
    MediaTypes.MOVIE.value: "movie",
    MediaTypes.TV.value: "show",
    MediaTypes.ANIME.value: "show",
    MediaTypes.SEASON.value: "show",
}

CLOUD_KEY_FIELD = "plex_cloud_key"

# Plex's catalog search carries no external ids in its rows, so a popular title
# can bury the exact match. A wide limit plus a year-hinted second query keeps
# obscure releases (a 2027 film sharing a name with a 1981 one) in reach.
CLOUD_SEARCH_LIMIT = 30
# Cap per-candidate metadata requests: each one proves identity, but a title
# with many same-name releases should not turn one panel open into 30 calls.
MAX_METADATA_LOOKUPS = 20
MAX_YEAR_HINTED_ALIASES = 5


class PlexWatchlistPushError(Exception):
    """Raised when a title cannot be pushed to the Plex watchlist.

    ``reason`` is a sentence written here, safe to show the viewer. Callers show
    that, never the exception's string, which for other errors can hold URLs.
    """

    def __init__(self, reason: str):
        """Keep the user-facing reason apart from the exception chain."""
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class PlexWatchlistState:
    """What the Plex panel shows: the resolved item and its watchlist state."""

    title: str
    rating_key: str
    on_watchlist: bool


@dataclass(frozen=True)
class PlexTarget:
    """A title Plex can identify, whether or not Floppy has an Item row.

    Discover pages render catalog titles that were never tracked, so the panel
    cannot require a DB row: without one the target is rebuilt from provider
    metadata. When a row does exist it is kept in ``cache_item`` so a resolved
    cloud key can be cached on the item; a transient target simply skips that
    optimization.
    """

    media_id: str
    source: str
    media_type: str
    title: str
    year: int | None = None
    external_ids: dict[str, str] = field(default_factory=dict)
    cache_item: Item | None = field(default=None, compare=False, repr=False)


def target_from_item(item: Item) -> PlexTarget:
    """Return the push target for a stored item, keeping it as the cache sink."""
    release = item.release_datetime
    return PlexTarget(
        media_id=str(item.media_id),
        source=item.source,
        media_type=item.media_type,
        title=str(item.title or ""),
        year=release.year if release else None,
        external_ids=dict(item.provider_external_ids or {}),
        cache_item=item,
    )


def target_from_metadata(
    media_type: str,
    media_id: str,
    metadata: dict,
    *,
    source: str = Sources.TMDB.value,
) -> PlexTarget:
    """Return a push target from provider metadata for an untracked title.

    ``media_type`` stays the route type (season included) because it decides
    the Plex push kind; ``media_id`` is the route id, which for a season is the
    show's id, exactly what the Plex watchlist needs.
    """
    external_ids = {
        str(key): str(value)
        for key, value in (metadata.get("provider_external_ids") or {}).items()
        if value
    }
    for key in ("imdb_id", "tvdb_id", "tmdb_id"):
        value = metadata.get(key)
        if value and key not in external_ids:
            external_ids[key] = str(value)
    release = helpers.extract_release_datetime(metadata)
    return PlexTarget(
        media_id=str(media_id),
        source=source,
        media_type=media_type,
        title=str(metadata.get("title") or ""),
        year=release.year if release else None,
        external_ids=external_ids,
    )


def _as_target(item_or_target: Item | PlexTarget) -> PlexTarget:
    """Accept either a stored item or an already-built target."""
    if isinstance(item_or_target, PlexTarget):
        return item_or_target
    return target_from_item(item_or_target)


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


def candidate_guids(item_or_target: Item | PlexTarget) -> list[str]:
    """Return the Plex GUIDs that can identify this item in the catalog."""
    target = _as_target(item_or_target)
    external_ids = target.external_ids or {}
    guids = []
    imdb_id = external_ids.get("imdb_id")
    if imdb_id:
        guids.append(f"imdb://{imdb_id}")
    if target.source == Sources.TMDB.value:
        tmdb_id = external_ids.get("tmdb_id") or target.media_id
        guids.append(f"tmdb://{tmdb_id}")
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


def _external_guids(entry: dict) -> set[str]:
    """Return the non-Plex GUIDs an entry carries (the identity-bearing ones)."""
    return {guid for guid in _entry_guids(entry) if not guid.startswith("plex://")}


def _year_gap(entry: dict, year: int | None) -> int:
    """Distance from the wanted year, so the likeliest candidate is tried first."""
    if not year:
        return 0
    try:
        entry_year = int(str(entry.get("year") or "")[:4])
    except ValueError:
        return 9999
    return abs(entry_year - year)


def _search_candidates(plex_token: str, target: PlexTarget, kind: str) -> list[dict]:
    """Search the catalog for the title, adding a year-hinted query when known.

    Plex's search endpoint returns no external ids, so a title with many
    same-name releases can put the right row past the first page. Appending
    the year (for example ``Possession 2027``) floats it to the top; results
    from both queries are merged and deduplicated by rating key.
    """
    queries = [target.title]
    if target.year:
        queries.append(f"{target.title} {target.year}")
    entries: list[dict] = []
    seen: set[str] = set()
    for query in queries:
        for entry in plex_api.search_cloud_items(
            plex_token, query, kind=kind, limit=CLOUD_SEARCH_LIMIT
        ):
            key = str(entry.get("ratingKey") or entry.get("guid") or "")
            if not key:
                key = f"{entry.get('title')}|{entry.get('year')}|{entry.get('type')}"
            if key in seen:
                continue
            seen.add(key)
            entries.append(entry)
    return entries


def _hydrate_entry(plex_token: str, entry: dict) -> dict | None:
    """Fetch an entry's full metadata so its external GUIDs can be checked."""
    rating_key = _entry_rating_key(entry)
    if not rating_key:
        return None
    try:
        return plex_api.fetch_cloud_metadata(plex_token, rating_key)
    except plex_api.PlexClientError:
        return None


def _resolve_cloud_entry(
    plex_token: str,
    target: PlexTarget,
    kind: str,
    candidates: list[dict],
    guids: list[str],
) -> dict | None:
    """Return the catalog entry that provably is this title, or None.

    Search rows only carry ``plex://`` guids, so matching usually means
    fetching each plausible candidate's metadata and comparing its external
    ids. Candidates whose title and year agree are tried first; a title that
    disagrees on year is still accepted when its GUIDs agree (Plex and TMDB
    often date a show by different episodes). Rows with external ids that do
    not intersect ours are a different title and are never guessed.
    """
    entry = _matching_entry(candidates, kind, guids)
    if entry is not None:
        return entry

    wanted = set(guids)
    if not wanted:
        return _title_year_match(candidates, kind, target.title, target.year)

    wanted_title = _normalise_title(target.title)
    same_kind = [
        candidate
        for candidate in candidates
        if candidate.get("type") == kind and _entry_rating_key(candidate)
    ]
    exact = [
        candidate
        for candidate in same_kind
        if _normalise_title(candidate.get("title")) == wanted_title
    ]
    aliases = [
        candidate
        for candidate in same_kind
        if candidate not in exact
        and target.year
        and _year_gap(candidate, target.year) <= 1
    ]
    exact.sort(key=lambda candidate: _year_gap(candidate, target.year))
    aliases.sort(key=lambda candidate: _year_gap(candidate, target.year))
    ordered = (exact + aliases[:MAX_YEAR_HINTED_ALIASES])[:MAX_METADATA_LOOKUPS]

    saw_external_ids = False
    for candidate in ordered:
        detail = _hydrate_entry(plex_token, candidate)
        if detail is None:
            continue
        external = _external_guids(detail)
        if external:
            saw_external_ids = True
        if wanted.intersection(external):
            resolved = dict(candidate)
            if detail.get("Guid"):
                resolved["Guid"] = detail["Guid"]
            resolved["ratingKey"] = _entry_rating_key(detail) or _entry_rating_key(
                candidate
            )
            return resolved

    if saw_external_ids:
        return None
    return _title_year_match(candidates, kind, target.title, target.year)


def remember_cloud_key(item_or_target: Item | PlexTarget, rating_key: str) -> None:
    """Cache the resolved cloud key on the item without clobbering other ids.

    A transient target (an untracked Discover title) has no row to write to; it
    is rebuilt on the next panel open, which is cheaper than persisting a
    half-populated Item just to hold one key.
    """
    target = _as_target(item_or_target)
    item = target.cache_item
    if item is None or item.pk is None:
        return
    external_ids = dict(item.provider_external_ids or {})
    if external_ids.get(CLOUD_KEY_FIELD) == rating_key:
        return
    external_ids[CLOUD_KEY_FIELD] = rating_key
    item.provider_external_ids = external_ids
    item.save(update_fields=["provider_external_ids"])


def cloud_rating_key(
    item_or_target: Item | PlexTarget,
    plex_token: str,
    *,
    user=None,
    refresh: bool = False,
) -> str:
    """Resolve (and cache) the Plex cloud rating key for an item.

    The lookup order is deliberately deterministic and cheapest-first:

    1. a key stored on the item (no request at all);
    2. a ``plex://`` GUID Floppy already recorded for the title, from the
       watchlist sync ledger (DB only);
    3. the GUID on the copy's Plex server metadata, when the title is on the
       user's server and the Players link already cached its rating key (one
       local request);
    4. the catalog search, matching a candidate strictly on our external ids.
       Search rows rarely carry those ids themselves, so plausible candidates
       are hydrated one at a time and compared on the authoritative GUID list.
       Only when Plex reports no external ids at all does a unique
       title-and-year agreement count.

    Steps 2 and 3 reuse identity Plex already gave Floppy, so a title on the
    server or in the watchlist never pays for a catalog search.
    """
    target = _as_target(item_or_target)
    kind = PUSH_MEDIA_TYPES.get(target.media_type)
    if kind is None:
        msg = f"Plex watchlist does not support {target.media_type} items"
        raise PlexWatchlistPushError(msg)

    if not refresh:
        stored = (target.external_ids or {}).get(CLOUD_KEY_FIELD)
        if stored:
            return str(stored)

        for lookup in (
            lambda: _synced_cloud_key(target),
            lambda: _server_cloud_key(user, target, plex_token),
        ):
            cached = lookup()
            if cached:
                remember_cloud_key(target, cached)
                return cached

        # Untracked Discover titles have no row to hold the key, so the route
        # cache keeps repeat page loads and panel opens from re-searching.
        route_key = cached_cloud_key(target.source, target.media_type, target.media_id)
        if route_key:
            return route_key

    if not target.title:
        msg = "Plex cannot match this title without a name."
        raise PlexWatchlistPushError(msg)

    guids = candidate_guids(target)
    candidates = _search_candidates(plex_token, target, kind)
    entry = _resolve_cloud_entry(plex_token, target, kind, candidates, guids)

    if entry is None:
        msg = f"Plex could not match {target.title} in its catalog."
        raise PlexWatchlistPushError(msg)

    rating_key = _entry_rating_key(entry)
    if not rating_key:
        msg = f"Plex returned no watchlist key for {target.title}."
        raise PlexWatchlistPushError(msg)

    remember_cloud_key(target, rating_key)
    remember_cached_cloud_key(
        target.source, target.media_type, target.media_id, rating_key
    )
    return rating_key


def watchlist_state(user, item_or_target: Item | PlexTarget) -> PlexWatchlistState:
    """Return whether the connected Plex account has the item watchlisted."""
    target = _as_target(item_or_target)
    plex_account = getattr(user, "plex_account", None)
    if plex_account is None or not plex_account.plex_token:
        msg = "Connect Plex before changing the watchlist."
        raise PlexWatchlistPushError(msg)
    token = plex_account.plex_token
    rating_key = cloud_rating_key(target, token, user=user)
    on_watchlist = bool(plex_api.watchlisted_at(token, rating_key))
    return PlexWatchlistState(
        title=target.title, rating_key=rating_key, on_watchlist=on_watchlist
    )


def toggle_watchlist(user, item_or_target: Item | PlexTarget) -> bool:
    """Add the item to the Plex watchlist, or remove it when already there.

    Returns the resulting state: True when the title ended up watchlisted.
    """
    target = _as_target(item_or_target)
    state = watchlist_state(user, target)
    token = user.plex_account.plex_token
    if state.on_watchlist:
        plex_api.remove_from_watchlist(token, state.rating_key)
        return False
    plex_api.add_to_watchlist(token, state.rating_key)
    return True
