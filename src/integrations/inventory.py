"""Read everything a Plex or Jellyfin server holds and record it.

Radarr, Sonarr, Mylar and Kapowarr already compare their whole library on each
sync. Jellyfin only announced changes by webhook and Plex never announced a
removal, so their rows are refreshed from a full listing here.

Only titles Floppy already stores are matched: a listing creates no items.
"""

import logging

from app.models import Item, MediaTypes, Sources
from integrations import plex as plex_api
from integrations.availability import record_inventory
from integrations.imports.helpers import MediaImportError, decrypt_or_raise
from integrations.jellyfin_client import JellyfinClient
from integrations.webhooks.jellyfin import source_instance_ids

logger = logging.getLogger(__name__)

PLEX_PAGE_SIZE = 500
PLEX_EPISODE_TYPE = 4
QUERY_CHUNK = 500


class Holdings:
    """Provider ids of the movies, shows and episodes one server holds."""

    def __init__(self):
        """Start empty."""
        self.movies = set()
        self.shows = set()
        self.episodes = set()
        self.listed = 0

    def add_episode(self, show_ids, season, episode):
        """Record one episode under each id of its show; the show is held too."""
        if season is None or episode is None:
            return
        for source, media_id in show_ids:
            self.shows.add((source, media_id))
            self.episodes.add((source, media_id, int(season), int(episode)))

    def matching_items(self):
        """Return ``{item_id: item}`` for the stored titles this server holds."""
        found = {}
        for media_type, keys in (
            (MediaTypes.MOVIE.value, self.movies),
            (MediaTypes.TV.value, self.shows),
        ):
            for source, ids in _by_source(keys).items():
                for chunk in _chunks(ids):
                    for item in Item.objects.filter(
                        media_type=media_type, source=source, media_id__in=chunk
                    ):
                        found[item.id] = item
        for source, ids in _by_source((s, m) for s, m, _, _ in self.episodes).items():
            for chunk in _chunks(ids):
                for item in Item.objects.filter(
                    media_type=MediaTypes.EPISODE.value,
                    source=source,
                    media_id__in=chunk,
                ):
                    key = (source, item.media_id, item.season_number, item.episode_number)
                    if key in self.episodes:
                        found[item.id] = item
        return found


def _by_source(keys):
    grouped = {}
    for source, media_id in keys:
        grouped.setdefault(source, set()).add(media_id)
    return grouped


def _chunks(values):
    values = sorted(values)
    for start in range(0, len(values), QUERY_CHUNK):
        yield values[start : start + QUERY_CHUNK]


def _ids(pairs):
    """Return ``(Floppy source, media_id)`` pairs for the ids a server sends."""
    sources = {
        "tmdb": Sources.TMDB.value,
        "tvdb": Sources.TVDB.value,
        "imdb": Sources.IMDB.value,
    }
    return [
        (sources[name], str(value))
        for name, value in pairs
        if name in sources and value
    ]


def jellyfin_holdings(client):
    """Return what one Jellyfin user can see on the server."""
    holdings = Holdings()
    show_ids = {}
    episodes = []
    for row in client.iter_library_items():
        # A "virtual" row is an episode Jellyfin knows about but has no file for.
        if row.get("LocationType") == "Virtual":
            continue
        holdings.listed += 1
        ids = _ids(
            (name.lower(), value)
            for name, value in (row.get("ProviderIds") or {}).items()
        )
        if row.get("Type") == "Movie":
            holdings.movies.update(ids)
        elif row.get("Type") == "Series":
            show_ids[row.get("Id")] = ids
        elif row.get("Type") == "Episode":
            episodes.append(row)
    for row in episodes:
        first = row.get("IndexNumber")
        if first is None:
            continue
        # One file can hold several episodes (S01E01-E02).
        for number in range(first, max(first, row.get("IndexNumberEnd") or first) + 1):
            holdings.add_episode(
                show_ids.get(row.get("SeriesId"), []),
                row.get("ParentIndexNumber"),
                number,
            )
    return holdings


def _plex_pages(token, uri, section_key, item_type=None):
    start = 0
    while True:
        rows, total = plex_api.fetch_section_all_items(
            token,
            uri,
            section_key,
            start=start,
            size=PLEX_PAGE_SIZE,
            item_type=item_type,
        )
        yield from rows
        start += len(rows)
        if start >= total:
            return
        if not rows:
            msg = "Plex stopped listing a library before its end."
            raise MediaImportError(msg)


def _plex_entry_ids(row):
    guids = row.get("Guid") or ([{"id": row["guid"]}] if row.get("guid") else [])
    external = plex_api.extract_external_ids_from_guids(guids)
    return _ids(
        (name, external.get(f"{name}_id")) for name in ("tmdb", "tvdb", "imdb")
    )


def plex_holdings(account):
    """Return what the account's own Plex servers hold.

    Servers shared with the account belong to someone else, so they are not
    read: their titles must not enter this user's Collection.
    """
    resources = [
        row
        for row in plex_api.list_resources(account.plex_token)
        if row.get("owned")
    ]
    owned = {row.get("machine_identifier"): row.get("access_token") for row in resources}
    # Listed fresh every time: cached sections miss a library added since, and
    # titles moved into it would look removed.
    sections = plex_api.list_sections(account.plex_token, resources)
    read = {section.get("machine_identifier") for section in sections}
    if not owned or not set(owned) <= read:
        # A server that answered nothing would look emptied.
        msg = "Could not list every Plex server you own."
        raise MediaImportError(msg)

    holdings = Holdings()
    for section in sections:
        machine = section.get("machine_identifier")
        kind = (section.get("type") or "").lower()
        if machine not in owned or kind not in ("movie", "show"):
            continue
        token = owned[machine] or account.plex_token
        uri = section["uri"]
        key = str(section.get("id") or section.get("key"))
        if kind == "movie":
            for row in _plex_pages(token, uri, key):
                holdings.listed += 1
                holdings.movies.update(_plex_entry_ids(row))
            continue
        show_ids = {}
        for row in _plex_pages(token, uri, key):
            holdings.listed += 1
            show_ids[str(row.get("ratingKey"))] = _plex_entry_ids(row)
        for row in _plex_pages(token, uri, key, item_type=PLEX_EPISODE_TYPE):
            holdings.add_episode(
                show_ids.get(str(row.get("grandparentRatingKey")), []),
                _number(row.get("parentIndex")),
                _number(row.get("index")),
            )
    return holdings


def _number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _record(user, source, instance_id, holdings):
    if not holdings.listed:
        # An account that cannot see any library lists nothing; keep the rows.
        msg = f"{source.title()} listed no library items."
        raise MediaImportError(msg)
    found = {
        item_id: (item, "") for item_id, item in holdings.matching_items().items()
    }
    return record_inventory(
        user=user, source=source, instance_id=instance_id, found=found
    )


def inventory_jellyfin(user, account):
    """Record one Jellyfin connection's library; return ``(changed, removed)``."""
    client = JellyfinClient(
        account.base_url,
        decrypt_or_raise(account.api_key),
        account.jellyfin_user_id or None,
    )
    instance_id, _page_id = source_instance_ids(user, account)
    return _record(user, "jellyfin", instance_id, jellyfin_holdings(client))


def inventory_plex(user):
    """Record the user's Plex libraries; return ``(changed, removed)``."""
    return _record(user, "plex", None, plex_holdings(user.plex_account))
