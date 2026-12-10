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
from django.utils.translation import gettext

from app.models import MediaTypes
from app.providers import services
from integrations.imports import netflix
from integrations.models import NetflixPendingRow

# One request records at most this many rows: every play saves rows and fires
# their signals, so a client sends a large group in slices.
APPLY_LIMIT = 100
SAMPLE_TITLES = 3
# A colon prefix shared by this many movie-shaped rows is treated as a show
# that Netflix exported without season or episode labels.
SHARED_PREFIX_ROWS = 2

DATE_GROUP = "date"
SHOW_GROUP = "show"
TITLES_GROUP = "titles"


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
    """Bucket pending rows into the groups the review page shows.

    Returns ``[(summary, rows)]`` with the largest group first.  Rows without
    a readable date come together, since one fix applies to all of them.
    Series rows group by series name.  Movie-shaped rows sharing a colon
    prefix are most likely unlabelled episodes of one show; the rest group by
    why they were parked.
    """
    prefixes = Counter(
        _prefix(row.title).casefold()
        for row in rows
        if row.media_type == MediaTypes.MOVIE.value and _prefix(row.title)
    )
    buckets = {}
    for row in rows:
        if row.watched_at is None:
            kind, key, name = DATE_GROUP, DATE_GROUP, ""
        elif row.media_type == MediaTypes.TV.value:
            name = row.series_key or netflix._split_title(row.title)[0]
            kind, key = SHOW_GROUP, name
        elif prefixes[_prefix(row.title).casefold()] >= SHARED_PREFIX_ROWS:
            name = _prefix(row.title)
            kind, key = SHOW_GROUP, name
        else:
            kind, key, name = TITLES_GROUP, row.reason or "unknown", ""
        buckets.setdefault((kind, key.casefold()), (kind, key, name, []))[3].append(row)

    groups = [
        (_summary(kind, key, name, members), members)
        for kind, key, name, members in buckets.values()
    ]
    groups.sort(key=lambda group: (-group[0]["count"], group[0]["name"].casefold()))
    return groups


def _summary(kind, key, name, rows):
    dates = [row.watched_at for row in rows if row.watched_at]
    reasons = Counter(row.reason or "unknown" for row in rows)
    candidates = next((row.candidates for row in rows if row.candidates), [])
    return {
        "id": _group_id(kind, key),
        "kind": kind,
        "name": name,
        "count": len(rows),
        "reason": DATE_GROUP if kind == DATE_GROUP else reasons.most_common(1)[0][0],
        "firstWatched": min(dates).isoformat() if dates else None,
        "lastWatched": max(dates).isoformat() if dates else None,
        "samples": [row.title for row in rows[:SAMPLE_TITLES]],
        "candidates": candidates if kind == SHOW_GROUP else [],
    }


def find_group(user, group_id):
    """Return ``(summary, rows)`` for one group, or None."""
    for summary, rows in group_rows(pending_rows(user)):
        if summary["id"] == group_id:
            return summary, rows
    return None


def labels():
    """Return the review page's words, translated for the current request."""
    return {
        "title": gettext("Netflix review"),
        "intro": gettext("Rows from your Netflix history that could not be matched on their own, grouped by show. Fix a group once; rows that match cleanly are recorded together."),
        "netflixReported": gettext("Netflix reported"),
        "moreRows": gettext("+ %(count)s more rows"),
        "filter": gettext("Filter by title"),
        "loading": gettext("Loading"),
        "failed": gettext("Something went wrong. Try again."),
        "retryLoad": gettext("Try again"),
        "empty": gettext("Nothing to review."),
        "needLook": gettext("%(count)s rows to review"),
        "groups": gettext("%(count)s groups"),
        "rows": gettext("%(count)s rows"),
        "noShow": gettext("No show chosen"),
        "unreadableDates": gettext("Unreadable dates"),
        "unmatchedTitles": gettext("Unmatched titles"),
        "ambiguousTitles": gettext("Titles with several matches"),
        "clean": gettext("%(count)s ready"),
        "look": gettext("%(count)s need a look"),
        "fits": gettext("fits %(fits)s of %(count)s"),
        "matchSummary": gettext("%(fits)s of %(count)s rows match this show. Fix or dismiss the rest."),
        "allMatch": gettext("Every row matches. Record to finish this group."),
        "chooseShow": gettext("Choose show"),
        "season": gettext("Season"),
        "episode": gettext("Episode"),
        "auto": gettext("From the title"),
        "showRows": gettext("Show rows"),
        "hideRows": gettext("Hide rows"),
        "recordClean": gettext("Record %(count)s ready rows"),
        "dismissGroup": gettext("Dismiss group"),
        "confirmDismiss": gettext("Press again to dismiss %(count)s rows"),
        "dismissRow": gettext("Dismiss row"),
        "searchRow": gettext("Search TMDB"),
        "search": gettext("Search"),
        "searching": gettext("Searching"),
        "noResults": gettext("No results. Try a shorter title."),
        "movie": gettext("Movie"),
        "tv": gettext("TV show"),
        "selected": gettext("%(count)s selected"),
        "selectRow": gettext("Select row"),
        "selectAll": gettext("Select all rows"),
        "numberInOrder": gettext("Number in watch order"),
        "fromEpisode": gettext("from episode"),
        "dismissSelected": gettext("Dismiss selected"),
        "readyRows": gettext("%(count)s rows are ready to record."),
        "review": gettext("Review"),
        "hide": gettext("Hide"),
        "showMore": gettext("Show more"),
        "watchedDate": gettext("Watched date (YYYY-MM-DD)"),
        "recording": gettext("Recording %(done)s of %(count)s"),
        "recorded": gettext("Recorded %(count)s rows."),
        "recordErrors": gettext("%(count)s rows could not be recorded."),
        "dismissedRows": gettext("Dismissed %(count)s rows."),
        "history": gettext("Recorded and dismissed rows"),
        "rematch": gettext("Re-run auto-matching"),
        "reason_ambiguous": gettext("Several TMDB titles share this name. Pick the one you watched."),
        "reason_no_match": gettext("TMDB search found no title with this name. Search for it, or export your history in English."),
        "reason_no_episode": gettext("Netflix gave no season or episode. Number the rows in the order you watched them."),
        "reason_episode_not_found": gettext("The show was found, but not these episodes."),
        "reason_date": gettext("Netflix wrote a date that could not be read. Set it to record the row."),
        "reason_unknown": gettext("These rows could not be matched automatically."),
        "problem_no_show": gettext("No show chosen"),
        "problem_no_title": gettext("No title chosen"),
        "problem_no_episode": gettext("Netflix gave no episode"),
        "problem_episode_not_found": gettext("Episode name not found"),
        "problem_no_season": gettext("Season unknown"),
        "problem_missing_episode": gettext("That episode is not in the season"),
        "problem_date": gettext("Date needed"),
        "problem_provider": gettext("TMDB is unavailable"),
    }


def overview(user):
    """Return every group with the counts the page header shows."""
    groups = [summary for summary, _rows in group_rows(pending_rows(user))]
    return {"groups": groups, "total": sum(group["count"] for group in groups)}


def preview_group(user, body):
    """Run ``preview`` for a request body naming a group and a show.

    Returns None when the group or the show id is not usable.  ``row_ids``
    narrows the preview to a selection, which is what watch-order numbering
    counts over.
    """
    found = find_group(user, str(body.get("group") or ""))
    tmdb_id = _positive_int(body.get("tmdb_id"))
    if found is None or tmdb_id is None:
        return None
    summary, rows = found
    row_ids = body.get("row_ids")
    if isinstance(row_ids, list):
        wanted = set(map(_positive_int, row_ids))
        rows = [row for row in rows if row.id in wanted]
    results = preview(
        user,
        rows,
        summary["name"],
        str(tmdb_id),
        season=_positive_int(body.get("season")),
        start_episode=_positive_int(body.get("start_episode")),
    )
    try:
        seasons = sorted(netflix.NetflixResolver(user)._show_seasons(str(tmdb_id)))
    except services.ProviderAPIError:
        seasons = []
    return {
        "rows": results,
        "fits": sum(result["ok"] for result in results),
        "seasons": seasons,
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
        "reason": DATE_GROUP if row.watched_at is None else row.reason or "unknown",
        "candidates": row.candidates or [],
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

    if order_number is not None:
        season_number = season_number or 1
        episode_number = order_number
    elif episode_number is None and episode_title:
        seasons = resolver._show_seasons(tmdb_id)
        if season_number in seasons:
            episode_number = resolver.match_episode_number(
                tmdb_id, show_name, season_number, episode_title,
            )
        else:
            found = resolver._unique_episode_across(
                [tmdb_id], netflix._normalize_match(episode_title),
            )
            if found:
                _show, season_number, episode_number = found

    result = {
        "id": row.id,
        "ok": False,
        "season": season_number,
        "episode": episode_number,
        "episodeName": "",
        "problem": "",
    }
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
        result["problem"] = DATE_GROUP
        return result
    result["ok"] = True
    return result


def preview(user, rows, show_name, tmdb_id, season=None, start_episode=None):
    """Match every row against one show.

    ``start_episode`` numbers the rows in watch order instead of reading an
    episode from the title, for exports that name only the show.
    """
    resolver = netflix.NetflixResolver(user)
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
               watched_on=None):
    """Record the play for one pending row and mark it resolved.

    Returns ``(item, None)`` or ``(None, message)``.  The play belongs to the
    import run that parked the row, so undoing that run removes it too.
    """
    watched_on = row.watched_at or watched_on
    if watched_on is None:
        return None, "This row has no readable date, so it can't be recorded."
    if media_type not in (MediaTypes.MOVIE.value, MediaTypes.TV.value):
        return None, "Choose a movie or a TV show."
    watched_at = datetime(
        watched_on.year,
        watched_on.month,
        watched_on.day,
        tzinfo=timezone.get_current_timezone(),
    )
    resolver = netflix.NetflixResolver(row.user, import_run_id=row.import_run_id)
    try:
        item, error, _created = resolver.record_play(
            row.title,
            watched_at,
            media_type,
            str(tmdb_id),
            season_number=season_number,
            episode_number=episode_number,
        )
    except services.ProviderAPIError:
        return None, "TMDB is unavailable. Try again."
    if error:
        return None, error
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
    return item, None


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
    for item in items:
        row = rows.pop(_positive_int(item.get("row_id")), None)
        if row is None:
            continue
        tmdb_id = _positive_int(item.get("tmdb_id"))
        if tmdb_id is None:
            errors.append({"id": row.id, "message": "Choose a title to record."})
            continue
        _item, error = record_row(
            row,
            tmdb_id,
            item.get("media_type"),
            season_number=_positive_int(item.get("season")),
            episode_number=_positive_int(item.get("episode")),
            watched_on=_iso_date(item.get("date") or ""),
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
