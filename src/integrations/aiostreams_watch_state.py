"""AIOStreams ``watch_state`` v2: manifest block, event parsing, pull snapshot.

The protocol is an extension of the Stremio add-on interface, so it is served
from the same install URL (``stremio_views``). Pushed events are applied by
``integrations.webhooks.aiostreams``. See docs/integrations/aiostreams.md.
"""

import hashlib
import json
import time

from django.db.models import Max, Q

from app.models import TV, Episode, Item, MediaTypes, Movie, PlaybackProgress, Status
from integrations import stremio_catalog
from integrations.stremio_events import parse_episode_id

PUSH_EVENTS = ("start", "pause", "stop", "played", "unplayed", "dismissed")
PULL_TTL_SECONDS = 300
RESUME_LIMIT = 50
NEXT_UP_LIMIT = 50
MAX_EVENT_ID_LENGTH = 200

# Each pulled part is a complete replacement set on the AIOStreams side, so it
# is offered only to an install whose grant reads both halves of it. Half a set
# would erase the other half over there.
_PART_CATALOGS = {
    "items": ("floppy-in-progress-movies", "floppy-in-progress-series"),
    "watched": ("floppy-history-movies", "floppy-history-series"),
    "watchlist": ("floppy-watchlist-movies", "floppy-watchlist-series"),
}


def pull_parts(grant):
    """Return the pull parts this install may read. A legacy token reads all."""
    return [
        part
        for part, catalog_ids in _PART_CATALOGS.items()
        if grant is None or all(grant.allows_catalog(c) for c in catalog_ids)
    ]


def can_push(grant):
    """Return whether this install may record playback."""
    return grant is None or grant.allow_playback_start


def manifest_block(grant):
    """Return the manifest's ``watchState`` block, or None when nothing is allowed."""
    block = {"version": 2}
    if can_push(grant):
        block["push"] = {"events": list(PUSH_EVENTS), "bulk": False}
    parts = pull_parts(grant)
    if parts:
        block["pull"] = dict.fromkeys(parts, True) | {"ttlSeconds": PULL_TTL_SECONDS}
    return block if len(block) > 1 else None


def parse_event(body, video_id_pattern):
    """Return ``(payload, error)`` for one pushed event.

    ``payload`` is None with no error for a well-formed event Floppy does not
    act on (an unsupported kind, or an id outside the ``tt`` space), which is
    acknowledged so the sender does not retry it.
    """
    if not isinstance(body, dict):
        return None, "Event must be a JSON object"
    event_id = body.get("id")
    if not isinstance(event_id, str) or not 0 < len(event_id) <= MAX_EVENT_ID_LENGTH:
        return None, "Missing event id"
    event = body.get("event")
    if event not in PUSH_EVENTS:
        return None, None
    at = body.get("at")
    if not _is_number(at) or not 0 < at < 10**11:
        return None, "`at` must be Unix seconds"

    video_id = body.get("videoId")
    if not isinstance(video_id, str) or not video_id_pattern.fullmatch(video_id):
        return None, None
    is_episode = parse_episode_id(video_id) is not None

    position_ms = body.get("positionMs", 0)
    duration_ms = body.get("durationMs")
    if not _is_milliseconds(position_ms) or (
        duration_ms is not None and not _is_milliseconds(duration_ms)
    ):
        return None, "Positions must be non-negative milliseconds"

    # A sender clock ahead of ours must not outrank every later event.
    at = min(float(at), time.time())
    played = event == "played" or (event == "stop" and body.get("played") is True)
    return {
        "event_id": event_id,
        "event": event,
        "id": video_id,
        "type": "series" if is_episode else "movie",
        "at": at,
        "position_ms": int(position_ms),
        "duration_ms": int(duration_ms) if duration_ms else None,
        "viewedAt": int(at),
        "_floppy_verified_completion": played,
    }, None


def _is_number(value):
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_milliseconds(value):
    return _is_number(value) and 0 <= value < 10**10


def pull(user, grant, since=None):
    """Return the pull answer for one install.

    Any failed read raises: a partial snapshot would erase state on the other
    side. Titles with no IMDb id cannot be addressed and are left out.
    """
    parts = pull_parts(grant)
    answer = {}
    if "items" in parts:
        answer["items"] = _resume_items(user)
    if "watched" in parts:
        watched = _watched(user)
        version = hashlib.sha256(
            json.dumps(watched, sort_keys=True).encode()
        ).hexdigest()[:16]
        answer["version"] = version
        if since != version:
            answer["watched"] = watched
    if "watchlist" in parts:
        watchlist = _watchlist(user)
        if watchlist is not None:
            answer["watchlist"] = watchlist
    return answer


def _show_imdb_ids(keys):
    """Map ``(source, media_id)`` show keys to IMDb ids."""
    keys = set(keys)
    if not keys:
        return {}
    shows = Item.objects.filter(
        media_type=MediaTypes.TV.value,
        media_id__in={media_id for _source, media_id in keys},
    ).only("source", "media_id", "provider_external_ids")
    found = {}
    for show in shows:
        imdb_id = stremio_catalog.local_imdb_id(show)
        if imdb_id and (show.source, show.media_id) in keys:
            found[(show.source, show.media_id)] = imdb_id
    return found


def _resume_items(user):
    rows = list(
        PlaybackProgress.objects.filter(
            user=user,
            completed=False,
            position_seconds__gt=0,
            item__media_type__in=(MediaTypes.MOVIE.value, MediaTypes.EPISODE.value),
        )
        .select_related("item")
        .order_by("-updated_at")[:RESUME_LIMIT]
    )
    shows = _show_imdb_ids(
        (row.item.source, row.item.media_id)
        for row in rows
        if row.item.media_type == MediaTypes.EPISODE.value
    )
    items = []
    for row in rows:
        item = row.item
        if item.media_type == MediaTypes.MOVIE.value:
            meta_id = video_id = stremio_catalog.local_imdb_id(item)
            entry = {"type": "movie"}
        else:
            meta_id = shows.get((item.source, item.media_id))
            video_id = f"{meta_id}:{item.season_number}:{item.episode_number}"
            entry = {
                "type": "series",
                "season": item.season_number,
                "episode": item.episode_number,
            }
        if not meta_id:
            continue
        entry |= {
            "metaId": meta_id,
            "videoId": video_id,
            "positionMs": row.position_seconds * 1000,
            "at": int((row.last_event_at or row.updated_at).timestamp()),
        }
        if row.duration_seconds:
            entry["durationMs"] = row.duration_seconds * 1000
        items.append(entry)
    return items


def _watched(user):
    movie_items = Item.objects.filter(
        pk__in=Movie.objects.filter(
            Q(status=Status.COMPLETED.value)
            | Q(end_date__isnull=False)
            | Q(plays__isnull=False),
            user=user,
        ).values("item_id")
    ).only("source", "media_id", "provider_external_ids")
    movies = {stremio_catalog.local_imdb_id(item) for item in movie_items} - {None}

    plays = list(
        Episode.objects.filter(
            Episode.watch_q(),
            related_season__user=user,
            related_season__order_archived=False,
        )
        .values_list(
            "item__source",
            "item__media_id",
            "item__season_number",
            "item__episode_number",
        )
        .distinct()
    )
    shows = _show_imdb_ids((source, media_id) for source, media_id, _s, _e in plays)
    episodes = {
        f"{shows[(source, media_id)]}:{season}:{episode}"
        for source, media_id, season, episode in plays
        if (source, media_id) in shows
    }
    return {
        "movies": sorted(movies),
        "episodes": sorted(episodes),
        "nextUp": _next_up(user),
    }


def _next_up(user):
    """Return the most recently watched unfinished shows with their next episode.

    AIOStreams reads the show and ``at`` from each entry and works out the
    episode itself, so a show with no local release calendar is still listed,
    pointing one past the last watched episode.
    """
    shows = (
        TV.objects.filter(user=user, status=Status.IN_PROGRESS.value)
        # A join skips the default managers, so leave out archived history
        # here as the prefetches below do.
        .annotate(
            last_watched=Max(
                "seasons__episodes__end_date",
                filter=Episode.watch_q("seasons__episodes__")
                & Q(
                    seasons__order_archived=False,
                    seasons__episodes__order_archived=False,
                ),
            )
        )
        .filter(last_watched__isnull=False)
        .select_related("item")
        .prefetch_related("seasons__item", "seasons__episodes__item")
        .order_by("-last_watched", "-id")[:NEXT_UP_LIMIT]
    )
    entries = []
    for show in shows:
        meta_id = stremio_catalog.local_imdb_id(show.item)
        if not meta_id:
            continue
        target = show.next_episode_target()
        if target is not None:
            season_number, episode = target[0].item.season_number, target[1]
        else:
            season_number, episode = _after_last_watched(show)
        entries.append(
            {
                "type": "series",
                "metaId": meta_id,
                "videoId": f"{meta_id}:{season_number}:{episode}",
                "season": season_number,
                "episode": episode,
                "at": int(show.last_watched.timestamp()),
            }
        )
    return entries


def _after_last_watched(show):
    """Return the coordinates following the show's latest watched play."""
    latest = max(
        (
            play
            for season in show.seasons.all()
            for play in season.episodes.all()
            if Episode.is_watch(play) and play.end_date == show.last_watched
        ),
        key=lambda play: play.item.episode_number,
    )
    return latest.item.season_number, latest.item.episode_number + 1


def _watchlist(user):
    """Return the Watchlist, or None when either half has no source list."""
    entries = []
    for catalog_id in _PART_CATALOGS["watchlist"]:
        stremio_type = "movie" if catalog_id.endswith("movies") else "series"
        spec = stremio_catalog.get_catalog_spec(stremio_type, catalog_id)
        if stremio_catalog.select_source_list(user, spec) is None:
            return None
        for item in stremio_catalog.list_source_items(user, spec):
            imdb_id = stremio_catalog.local_imdb_id(item)
            if imdb_id:
                entries.append({"type": stremio_type, "metaId": imdb_id})
    return entries
