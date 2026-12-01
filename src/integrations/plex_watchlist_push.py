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

from app import helpers
from app.models import Item, MediaTypes, Sources
from integrations import plex as plex_api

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
    """Raised when a title cannot be pushed to the Plex watchlist."""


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
    item_or_target: Item | PlexTarget, plex_token: str, *, refresh: bool = False
) -> str:
    """Resolve (and cache) the Plex cloud rating key for an item.

    The lookup order is deliberately deterministic: a stored key needs no
    request; otherwise search the catalog (with a year hint) and match a
    candidate strictly on our external ids. Search rows rarely carry those
    ids themselves, so plausible candidates are hydrated one at a time and
    compared on the authoritative GUID list. Only when Plex reports no
    external ids at all does a unique title-and-year agreement count.
    """
    target = _as_target(item_or_target)
    kind = PUSH_MEDIA_TYPES.get(target.media_type)
    if kind is None:
        msg = f"Plex watchlist does not support {target.media_type} items"
        raise PlexWatchlistPushError(msg)

    stored = (target.external_ids or {}).get(CLOUD_KEY_FIELD)
    if stored and not refresh:
        return str(stored)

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
    return rating_key


def watchlist_state(user, item_or_target: Item | PlexTarget) -> PlexWatchlistState:
    """Return whether the connected Plex account has the item watchlisted."""
    target = _as_target(item_or_target)
    plex_account = getattr(user, "plex_account", None)
    if plex_account is None or not plex_account.plex_token:
        msg = "Connect Plex before changing the watchlist."
        raise PlexWatchlistPushError(msg)
    token = plex_account.plex_token
    rating_key = cloud_rating_key(target, token)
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
