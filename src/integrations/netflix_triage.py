"""Group parked Netflix rows and apply one decision to many of them.

The review page triages failures rather than asking for a yes on every row:
rows are grouped by the series name in their title, a person picks the show
once, and ``preview`` says which rows that choice matches cleanly.  Both the
web review page and the API use these functions, so neither owns the rules.
"""

import hashlib
from collections import Counter
from datetime import date, datetime

from django.utils import timezone

from app.models import MediaTypes
from app.providers import services
from integrations.imports import netflix
from integrations.models import NetflixPendingRow

# One request records at most this many rows: every play saves rows and fires
# their signals, so a client sends a large group in slices.
APPLY_LIMIT = 100
HISTORY_LIMIT = 100
SAMPLE_TITLES = 3
# A colon prefix shared by this many movie-shaped rows is treated as a show
# that Netflix exported without season or episode labels.  Two could as well
# be two films of one series ("Mission: Impossible").
SHARED_PREFIX_ROWS = 3

SHOW_GROUP = "show"
TITLE_GROUP = "title"
DATE_PROBLEM = "date"
# More seasons than this are not listed one by one in the episode picker.
MAX_PICKER_SEASONS = 40


def _group_id(kind, key):
    digest = hashlib.sha256(f"{kind}:{key.casefold()}".encode())
    return digest.hexdigest()[:16]


def _prefix(title):
    return title.split(":", 1)[0].strip() if ":" in title else ""


def pending_rows(user):
    """Return the user's unresolved rows, oldest watch first."""
    return list(
        NetflixPendingRow.objects.filter(
            user=user,
            status=NetflixPendingRow.Status.PENDING.value,
        ).order_by("watched_at", "id"),
    )


def group_rows(rows):
    """Bucket pending rows into the entries the review page shows.

    Returns ``[(summary, rows)]`` with the largest first.  Series rows group
    by series name.  Movie-shaped rows sharing a colon prefix are most likely
    unlabelled episodes of one show; every other title stands on its own, so
    one decision is always about one title.
    """
    prefixes = Counter(
        _prefix(row.title).casefold()
        for row in rows
        if row.media_type == MediaTypes.MOVIE.value and _prefix(row.title)
    )
    buckets = {}
    for row in rows:
        kind, name = TITLE_GROUP, row.title
        if row.media_type == MediaTypes.TV.value:
            kind, name = SHOW_GROUP, row.series_key or netflix._split_title(row.title)[0]
        elif prefixes[_prefix(row.title).casefold()] >= SHARED_PREFIX_ROWS:
            kind, name = SHOW_GROUP, _prefix(row.title)
        buckets.setdefault((kind, name.casefold()), (kind, name, []))[2].append(row)

    groups = [
        (_summary(kind, name, members), members)
        for kind, name, members in buckets.values()
    ]
    groups.sort(key=lambda group: (-group[0]["count"], group[0]["name"].casefold()))
    return groups


def _suggested_match(rows):
    """Return the title most of these rows are thought to be, or None."""
    suggested = {}
    votes = Counter()
    for row in rows:
        if row.suggestion:
            key = (row.suggestion["mediaType"], row.suggestion["id"])
            suggested[key] = row.suggestion
            votes[key] += 1
    if not votes:
        return None
    suggestion = suggested[votes.most_common(1)[0][0]]
    return {key: suggestion.get(key) for key in ("id", "title", "year", "image", "mediaType")}


def _ready_item(row, match):
    """Return what ``apply_items`` needs to record a suggested row, or None."""
    suggestion = row.suggestion
    if (
        not match
        or not suggestion
        or suggestion["id"] != match["id"]
        or row.watched_at is None
    ):
        return None
    item = {
        "row_id": row.id,
        "tmdb_id": _positive_int(suggestion["id"]),
        "media_type": suggestion["mediaType"],
    }
    if suggestion["mediaType"] == MediaTypes.TV.value:
        if not suggestion.get("episode"):
            return None
        item.update(season=suggestion["season"], episode=suggestion["episode"])
    return item


def _summary(kind, name, rows):
    dates = [row.watched_at for row in rows if row.watched_at]
    reasons = Counter(row.reason or "unknown" for row in rows)
    match = _suggested_match(rows)
    ready = [item for item in (_ready_item(row, match) for row in rows) if item]
    return {
        "id": _group_id(kind, name),
        "kind": kind,
        "name": name,
        "count": len(rows),
        "reason": reasons.most_common(1)[0][0],
        "firstWatched": min(dates).isoformat() if dates else None,
        "lastWatched": max(dates).isoformat() if dates else None,
        "samples": [row.title for row in rows[:SAMPLE_TITLES]],
        "candidates": next((row.candidates for row in rows if row.candidates), []),
        "match": match,
        "ready": ready,
    }


def find_group(user, group_id):
    """Return ``(summary, rows)`` for one group, or None."""
    for summary, rows in group_rows(pending_rows(user)):
        if summary["id"] == group_id:
            return summary, rows
    return None


def overview(user):
    """Return every group, each with its likely title and the plays ready to add."""
    groups = [summary for summary, _rows in group_rows(pending_rows(user))]
    return {"groups": groups, "total": sum(group["count"] for group in groups)}


def preview_group(user, body):
    """Run ``preview`` for a request body naming a group and a title.

    Returns None when the group or the title is not usable.
    """
    found = find_group(user, str(body.get("group") or ""))
    tmdb_id = _positive_int(body.get("tmdb_id"))
    if found is None or tmdb_id is None:
        return None
    summary, rows = found
    if body.get("media_type") == MediaTypes.MOVIE.value:
        results = [_movie_result(row) for row in rows]
        return {
            "rows": results,
            "fits": sum(result["ok"] for result in results),
            "episodes": [],
        }
    resolver = netflix.NetflixResolver(user)
    resolver.export_language = netflix.detect_language(row.title for row in rows)
    results = preview(
        user,
        rows,
        summary["name"],
        str(tmdb_id),
        season=_positive_int(body.get("season")),
        start_episode=_positive_int(body.get("start_episode")),
        resolver=resolver,
    )
    return {
        "rows": results,
        "fits": sum(result["ok"] for result in results),
        "episodes": [] if body.get("count_only") else _episodes(resolver, str(tmdb_id)),
    }


def _movie_result(row):
    return {
        "id": row.id,
        "ok": row.watched_at is not None,
        "season": None,
        "episode": None,
        "episodeName": "",
        "problem": "" if row.watched_at else DATE_PROBLEM,
    }


def _episodes(resolver, tmdb_id):
    """List a show's episodes, for picking the one a play was."""
    episodes = []
    try:
        for season_number in sorted(resolver._show_seasons(tmdb_id))[:MAX_PICKER_SEASONS]:
            metadata = resolver._get_metadata(
                MediaTypes.SEASON.value, tmdb_id, "", season_number,
            )
            episodes += [
                {
                    "season": season_number,
                    "episode": episode["episode_number"],
                    "name": episode.get("name") or episode.get("title") or "",
                }
                for episode in (metadata or {}).get("episodes", [])
            ]
    except services.ProviderAPIError:
        return episodes
    return episodes


def search(user, query, media_type):
    """Search TMDB for a title, saying so when TMDB did not answer."""
    try:
        results = netflix.NetflixResolver(user).search_results(query, media_type)
    except services.ProviderAPIError:
        return {"results": [], "unavailable": True}
    return {
        "results": [netflix.candidate_payload(result, media_type) for result in results],
    }


def row_payload(row):
    """Serialize one pending row for the review page and the API."""
    return {
        "id": row.id,
        "title": row.title,
        "watchedAt": row.watched_at.isoformat() if row.watched_at else None,
        "rawDate": row.raw_date,
        "mediaType": row.media_type,
        "seasonNumber": row.season_number,
        "episodeNumber": row.episode_number,
        "reason": DATE_PROBLEM if row.watched_at is None else row.reason or "unknown",
        "candidates": row.candidates or [],
        "suggestion": row.suggestion or None,
    }


def _episode_label(resolver, tmdb_id, season_number, episode_number):
    metadata = resolver._get_metadata(
        MediaTypes.SEASON.value, tmdb_id, "", season_number,
    )
    for episode in (metadata or {}).get("episodes", []):
        if episode["episode_number"] == episode_number:
            return episode.get("name") or episode.get("title") or ""
    return None


def _preview_row(resolver, row, show_name, tmdb_id, season, order_number):
    """Say where one row would land in one show.  Never records anything."""
    _query, _media_type, parsed_season, parsed_episode = netflix._split_title(row.title)
    season_number = season or row.season_number or parsed_season
    episode_number = row.episode_number or parsed_episode
    episode_title = netflix._episode_title(row.title, show_name)

    guess = None
    if order_number is not None:
        season_number = season_number or 1
        episode_number = order_number
    elif episode_number is None and episode_title:
        located = resolver.locate_episode(
            tmdb_id, show_name, season_number, episode_title,
        )
        if located:
            season_number, episode_number = located
        elif season_number is not None:
            guess = resolver.guess_episode(tmdb_id, season_number, episode_title)

    result = {
        "id": row.id,
        "ok": False,
        "season": season_number,
        "episode": episode_number,
        "episodeName": "",
        "problem": "",
    }
    if guess is not None:
        # Selected for the person when the row opens, never recorded unseen.
        result["guess"] = {"season": season_number, "episode": guess}
    if episode_number is None:
        result["problem"] = "episode_not_found" if episode_title else "no_episode"
        return result
    if season_number is None:
        result["problem"] = "no_season"
        return result
    label = _episode_label(resolver, tmdb_id, season_number, episode_number)
    if label is None:
        result["problem"] = "missing_episode"
        return result
    result["episodeName"] = label
    if row.watched_at is None:
        result["problem"] = DATE_PROBLEM
        return result
    result["ok"] = True
    return result


def preview(user, rows, show_name, tmdb_id, season=None, start_episode=None,
            resolver=None):
    """Match every row against one show.

    ``start_episode`` numbers the rows in watch order instead of reading an
    episode from the title, for exports that name only the show.
    """
    resolver = resolver or netflix.NetflixResolver(user)
    results = []
    for index, row in enumerate(rows):
        order_number = None if start_episode is None else start_episode + index
        name = show_name or netflix._split_title(row.title)[0]
        try:
            results.append(
                _preview_row(resolver, row, name, tmdb_id, season, order_number),
            )
        except services.ProviderAPIError:
            results.append(
                {
                    "id": row.id,
                    "ok": False,
                    "season": None,
                    "episode": None,
                    "episodeName": "",
                    "problem": "provider",
                },
            )
    return results


def record_row(row, tmdb_id, media_type, season_number=None, episode_number=None,
               watched_on=None, resolver=None):
    """Record the play for one pending row and mark it resolved.

    Returns ``(item, None, created)`` or ``(None, message, False)``.  The play
    belongs to the import run that parked the row, so undoing that run removes
    it too.
    """
    watched_on = row.watched_at or watched_on
    if watched_on is None:
        return None, "This row has no readable date, so it can't be recorded.", False
    if media_type not in (MediaTypes.MOVIE.value, MediaTypes.TV.value):
        return None, "Choose a movie or a TV show.", False
    watched_at = datetime(
        watched_on.year,
        watched_on.month,
        watched_on.day,
        tzinfo=timezone.get_current_timezone(),
    )
    resolver = resolver or netflix.NetflixResolver(row.user)
    resolver.import_run_id = row.import_run_id
    try:
        item, error, created = resolver.record_play(
            row.title,
            watched_at,
            media_type,
            str(tmdb_id),
            season_number=season_number,
            episode_number=episode_number,
        )
    except services.ProviderAPIError:
        return None, "TMDB is unavailable. Try again.", False
    if error:
        return None, error, False
    row.status = NetflixPendingRow.Status.RESOLVED.value
    row.media_type = media_type
    if media_type == MediaTypes.TV.value:
        row.season_number = season_number
        row.episode_number = episode_number
    row.resolved_item = item
    row.resolved_at = timezone.now()
    # The watched date stays as parked: a date typed during review is used for
    # the play only, so the one-pending-row constraint is never disturbed.
    row.save()
    return item, None, created


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _iso_date(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def apply_items(user, items):
    """Record a slice of reviewed rows.

    Each item names ``row_id``, ``tmdb_id``, ``media_type`` and, for TV,
    ``season`` and ``episode``; ``date`` fills a row Netflix dated unreadably.
    Returns ``{"recorded": [ids], "errors": [{"id", "message"}]}``.
    """
    items = [item for item in items if isinstance(item, dict)][:APPLY_LIMIT]
    wanted = {_positive_int(item.get("row_id")) for item in items}
    rows = {
        row.id: row
        for row in NetflixPendingRow.objects.filter(
            user=user,
            id__in=wanted - {None},
            status=NetflixPendingRow.Status.PENDING.value,
        )
    }
    recorded, errors = [], []
    # One resolver for the slice, so a show's seasons are read once.
    resolver = netflix.NetflixResolver(user)
    for item in items:
        row = rows.pop(_positive_int(item.get("row_id")), None)
        if row is None:
            continue
        tmdb_id = _positive_int(item.get("tmdb_id"))
        if tmdb_id is None:
            errors.append({"id": row.id, "message": "Choose a title to record."})
            continue
        _item, error, _created = record_row(
            row,
            tmdb_id,
            item.get("media_type"),
            season_number=_positive_int(item.get("season")),
            episode_number=_positive_int(item.get("episode")),
            watched_on=_iso_date(item.get("date") or ""),
            resolver=resolver,
        )
        if error:
            errors.append({"id": row.id, "message": error})
        else:
            recorded.append(row.id)
    return {"recorded": recorded, "errors": errors}


def dismiss(user, row_ids):
    """Dismiss rows without recording a play.  Returns the ids dismissed."""
    ids = [number for number in map(_positive_int, row_ids) if number]
    rows = NetflixPendingRow.objects.filter(
        user=user,
        id__in=ids,
        status=NetflixPendingRow.Status.PENDING.value,
    )
    dismissed = list(rows.values_list("id", flat=True))
    rows.update(
        status=NetflixPendingRow.Status.DISMISSED.value,
        resolved_at=timezone.now(),
    )
    return dismissed


def restore(user, row_ids):
    """Put dismissed rows back on the review page.  Returns the ids restored.

    A row whose play was parked again meanwhile stays dismissed, so one play
    is never listed twice.
    """
    ids = [number for number in map(_positive_int, row_ids) if number]
    restored = []
    for row in NetflixPendingRow.objects.filter(
        user=user, id__in=ids, status=NetflixPendingRow.Status.DISMISSED.value,
    ):
        if NetflixPendingRow.objects.filter(
            user=user,
            title=row.title,
            watched_at=row.watched_at,
            status=NetflixPendingRow.Status.PENDING.value,
        ).exists():
            continue
        row.status = NetflixPendingRow.Status.PENDING.value
        row.resolved_at = None
        row.save(update_fields=["status", "resolved_at"])
        restored.append(row.id)
    return restored


def history(user):
    """List the latest reviewed plays, newest first, with what each became."""
    rows = (
        NetflixPendingRow.objects.filter(user=user)
        .exclude(status=NetflixPendingRow.Status.PENDING.value)
        .select_related("resolved_item")
        .order_by("-resolved_at", "-id")[:HISTORY_LIMIT]
    )
    return {
        "rows": [
            {
                "id": row.id,
                "title": row.title,
                "watchedAt": row.watched_at.isoformat() if row.watched_at else None,
                "skipped": row.status == NetflixPendingRow.Status.DISMISSED.value,
                "addedAs": row.resolved_item.title if row.resolved_item else "",
                "seasonNumber": row.season_number,
                "episodeNumber": row.episode_number,
            }
            for row in rows
        ],
    }
