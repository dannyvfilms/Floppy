"""Say what importing a Trakt data export would change, without writing anything.

Reads the archive and the user's library only: no TMDB requests and no database
writes, so it is safe to run first. A title TMDB no longer has can therefore
still turn out unresolved in the real import.
"""

from collections import Counter

import app
from app import fork_services_play_dedupe as play_dedupe
from app.models import MediaTypes, Sources
from integrations.imports import media_types as media_type_scope
from integrations.imports.trakt import _parse_watched_at
from integrations.imports.trakt_export import TraktExportArchive, stored_plays
from integrations.imports.trakt_export_report import describe
from lists.models import CustomList

NAMED = 20
SECTIONS = (
    ("watchlist", "Watchlist", ("lists-watchlist",)),
    (
        "ratings",
        "Ratings",
        ("ratings-movies", "ratings-shows", "ratings-seasons", "ratings-episodes"),
    ),
    (
        "notes",
        "Notes",
        ("notes-movies", "notes-shows", "notes-seasons", "notes-episodes"),
    ),
    (
        "comments",
        "Comments",
        ("comments-movies", "comments-shows", "comments-seasons", "comments-episodes"),
    ),
    ("collection", "Collection", ("collection-movies", "collection-shows")),
)


def _title_key(entry):
    """Return ``(media_type, tmdb_id)`` for the title a record belongs to."""
    if "movie" in entry:
        media_type, body = MediaTypes.MOVIE.value, entry["movie"]
    elif "show" in entry:
        media_type, body = MediaTypes.TV.value, entry["show"]
    else:
        return None
    tmdb_id = (body.get("ids") or {}).get("tmdb")
    return (media_type, str(tmdb_id)) if tmdb_id else None


def _tracked(user):
    """Return ``{(media_type, tmdb_id): title}`` for tracked movies and shows."""
    tracked = {}
    for media_type, model in (
        (MediaTypes.MOVIE.value, app.models.Movie),
        (MediaTypes.TV.value, app.models.TV),
    ):
        for media_id, title in model.objects.filter(
            user=user, item__source=Sources.TMDB.value,
        ).values_list("item__media_id", "item__title"):
            tracked[media_type, media_id] = title
    return tracked


def _chosen(entry):
    """Whether the import would bring in this record's media type."""
    kind = MediaTypes.MOVIE if "movie" in entry else MediaTypes.TV
    return media_type_scope.selected(kind.value)


def _plural(count, one, many):
    return one if count == 1 else many


def _named(names):
    shown = "; ".join(names[:NAMED])
    if len(names) > NAMED:
        shown = f"{shown}; and {len(names) - NAMED} more"
    return shown


def _record_runtimes(entries, movie_times, episode_times):
    """Give the duplicate check the runtimes already stored, as the import does.

    Returns the keys whose runtime is known.
    """
    wanted = {key[1] for entry in entries if (key := _title_key(entry))}
    known = set()
    for media_type, media_id, season, number, runtime in app.models.Item.objects.filter(
        source=Sources.TMDB.value,
        media_type__in=(MediaTypes.MOVIE.value, MediaTypes.EPISODE.value),
        media_id__in=wanted,
        runtime_minutes__gt=0,
    ).values_list(
        "media_type", "media_id", "season_number", "episode_number", "runtime_minutes",
    ):
        if media_type == MediaTypes.MOVIE.value:
            key, times = media_id, movie_times
        else:
            key, times = (media_id, season, number), episode_times
        times.record_runtime(key, runtime)
        known.add(key)
    return known


def _history_lines(archive, user, mode, keep_plays, tracked, deleted):
    entries = archive.load("watched-history")
    if not entries:
        return []
    replacing = mode == "overwrite"
    stored = stored_plays(user, replacing=replacing)
    if replacing:
        movie_times = episode_times = play_dedupe.PlayTimes()
    else:
        movie_times = play_dedupe.existing_movie_play_times(user, source=Sources.TMDB.value)
        episode_times = play_dedupe.existing_episode_play_times(
            user, source=Sources.TMDB.value,
        )
    runtimes = _record_runtimes(entries, movie_times, episode_times)
    counts = Counter()
    no_match, combined = [], []
    assumed_runtime = False
    seen_ids = set()
    for entry in reversed(entries):
        event_id = entry.get("id")
        key = _title_key(entry)
        watched_at = _parse_watched_at(entry.get("watched_at", ""))
        if event_id is not None and event_id in seen_ids:
            counts["repeated in the file"] += 1
            continue
        seen_ids.add(event_id)
        if not _chosen(entry):
            counts["of a media type you left out"] += 1
            continue
        if not key:
            no_match.append(describe(entry))
            continue
        if key in deleted:
            counts["removed by you earlier"] += 1
            continue
        media_type, tmdb_id = key
        if media_type == MediaTypes.MOVIE.value:
            play_key, times, exact = tmdb_id, movie_times, (tmdb_id, watched_at)
        else:
            episode = entry.get("episode") or {}
            play_key = (tmdb_id, episode.get("season"), episode.get("number"))
            times, exact = episode_times, (*play_key, watched_at)
        # An undated watch of a tracked movie is skipped unless every watch is kept.
        if stored[exact] > 0 or (
            not replacing and not keep_plays and watched_at is None and key in tracked
        ):
            stored[exact] -= 1
            counts["already in your library"] += 1
        elif not keep_plays and times.is_duplicate(play_key, watched_at):
            combined.append(describe(entry))
            assumed_runtime |= play_key not in runtimes
        else:
            counts["new"] += 1
            times.add(play_key, watched_at)

    lines = [
        f"Watch history: {len(entries)} in the file, {counts['new']} would be added.",
    ]
    lines.extend(
        f"- {counts[reason]} {reason}"
        for reason in (
            "already in your library",
            "removed by you earlier",
            "repeated in the file",
            "of a media type you left out",
        )
        if counts[reason]
    )
    if combined:
        lines.append(
            f"- {len(combined)} repeat {_plural(len(combined), 'watch', 'watches')} "
            f"would be combined with a nearby one: "
            f"{_named(combined)}",
        )
    if assumed_runtime:
        lines.append("- Some runtimes are not known yet, so 3 hours was assumed.")
    if no_match:
        lines.append(
            f"- {len(no_match)} with no TMDB number, matched by title if possible: "
            f"{_named(no_match)}",
        )
    if replacing and not keep_plays:
        lines.append(
            "- A finished show may also get watches filled in for episodes not in the file.",
        )
    return lines


def _section_lines(archive, mode, tracked):
    lines = []
    for name, label, prefixes in SECTIONS:
        entries = archive.load(*prefixes)
        if not entries:
            continue
        if name == "collection":
            lines.append(f"{label}: {len(entries)} movies and shows in the file.")
            continue
        total = len(entries)
        entries = [entry for entry in entries if _chosen(entry)]
        left_out = total - len(entries)
        already = sum(_title_key(entry) in tracked for entry in entries)
        note = "skipped" if mode == "new" else "rebuilt"
        lines.append(
            f"{label}: {total} in the file, {already} for titles you already "
            f"track ({note}).",
        )
        if left_out:
            lines.append(f"- {left_out} of a media type you left out")
    return lines


def _overwrite_lines(archive, user, mode, tracked):
    if mode != "overwrite":
        return []
    named = set()
    for prefixes in (("watched-history",), *(section[2] for section in SECTIONS[:-1])):
        named.update(
            _title_key(entry) for entry in archive.load(*prefixes) if _chosen(entry)
        )
    replaced = named & tracked.keys()
    if not replaced:
        return ["Overwrite: no titles you track would be replaced."]
    movies = app.models.Movie.objects.filter(
        user=user,
        item__source=Sources.TMDB.value,
        item__media_id__in=[key[1] for key in replaced if key[0] == MediaTypes.MOVIE.value],
    )
    watches = (
        app.models.Episode.objects.filter(
            related_season__user=user,
            item__source=Sources.TMDB.value,
            item__media_id__in=[key[1] for key in replaced if key[0] == MediaTypes.TV.value],
        ).count()
        + movies.exclude(end_date=None).count()
    )
    titles = sorted(tracked[key] for key in replaced)
    return [
        f"Overwrite: {len(replaced)} {_plural(len(replaced), 'title', 'titles')} "
        f"would be deleted and rebuilt from the file, including {watches} stored "
        f"{_plural(watches, 'watch', 'watches')}: {_named(titles)}",
    ]


def _list_lines(archive, user):
    incoming = {}
    items_by_list_id = archive.list_item_files()
    for trakt_list in archive.read_json("lists-lists", default=[]) or []:
        list_id = (trakt_list.get("ids") or {}).get("trakt")
        if not list_id:
            continue
        entries = [
            entry
            for base_name in items_by_list_id.get(str(list_id), [])
            for entry in archive.read_json(base_name, default=[]) or []
        ]
        incoming[str(list_id)] = (trakt_list.get("name", "Trakt List"), entries)
    incoming["watchlist"] = ("Watchlist", archive.load("lists-watchlist"))

    existing = {
        custom_list.source_id: custom_list
        for custom_list in CustomList.objects.filter(owner=user, source="trakt")
    }
    lines = [f"Lists: {len(incoming)} would be written from the file."]
    for source_id, custom_list in existing.items():
        items = custom_list.items.all()
        if source_id not in incoming:
            lines.append(
                f"- {custom_list.name} would be deleted "
                f"({items.count()} {_plural(items.count(), 'item', 'items')}).",
            )
            continue
        kept = {
            str(((entry.get(entry.get("type")) or entry.get("show") or {}).get("ids") or {}).get("tmdb"))
            for entry in incoming[source_id][1]
        }
        lost = [item.title for item in items if item.media_id not in kept]
        if lost:
            lines.append(
                f"- {custom_list.name} would be replaced and lose {len(lost)} "
                f"{_plural(len(lost), 'item', 'items')}: {_named(lost)}",
            )
        else:
            lines.append(f"- {custom_list.name} would be replaced.")
    return lines


def preview(file, user, mode, *, keep_plays=False):
    """Return a plain-text account of what an import of ``file`` would do."""
    archive = TraktExportArchive(file)
    tracked = _tracked(user)
    deleted = set(
        app.models.DeletedMedia.objects.filter(
            user=user, source=Sources.TMDB.value,
        ).values_list("media_type", "media_id"),
    )
    lines = [
        "Preview only. Nothing was changed.",
        "",
        *_history_lines(archive, user, mode, keep_plays, tracked, deleted),
        *_section_lines(archive, mode, tracked),
        *_overwrite_lines(archive, user, mode, tracked),
        *_list_lines(archive, user),
    ]
    lines.extend(archive.warnings)
    return "\n".join(lines)
