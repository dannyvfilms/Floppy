"""Calendar-day streak model shared by the Statistics insights and summaries.

A streak is consecutive local calendar days with a qualifying consumption
event. The same model is used at three levels: the union of all selected media
types, one media type's union of qualifying content, and one canonical content
item. Events are attributed to content while the cached day payloads are built;
the range walk only merges compact ``[start_day, length]`` runs per item, so
opening Statistics or a drill-down never rescans history.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from itertools import islice

from django.apps import apps
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from app import config
from app.history_artwork import attach_list_art
from app.models import (
    Album,
    Artist,
    Item,
    MediaTypes,
    Music,
    Podcast,
    PodcastShow,
    Status,
)
from app.statistics_goal_cards import _music_track_href, _podcast_href
from app.templatetags import app_tags

EPOCH_DAY = date(1970, 1, 1)
DATE_ISO_LENGTH = 10
BATCH_SIZE = 400
READING = ("book", "comic", "manga")
SHOW_LEVEL = {"tv", "anime", "podcast"}
MUSIC_GROUPINGS = (
    ("track", "Tracks"),
    ("album", "Albums"),
    ("artist", "Artists"),
)
VIDEO_GROUPINGS = (("video", "Videos"), ("channel", "Channels"))
DEFAULT_GROUPING = {
    "tv": "show",
    "anime": "show",
    "podcast": "show",
    "music": "track",
    "video": "video",
    "movie": "title",
    "game": "title",
    "boardgame": "title",
    "book": "title",
    "comic": "title",
    "manga": "title",
}


def local_day(value):
    """Return the local calendar date of a datetime, date or ISO string."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            return timezone.localtime(value).date()
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)
    if len(text) >= DATE_ISO_LENGTH:
        try:
            return date.fromisoformat(text[:DATE_ISO_LENGTH])
        except ValueError:
            return None
    return None


def day_number(value):
    """Return days since 1970-01-01 for a date-like value."""
    day = local_day(value)
    return (day - EPOCH_DAY).days if day else None


def day_from_number(value):
    """Return a date for an epoch-day number."""
    return EPOCH_DAY + timedelta(days=int(value))


def iso_day(value):
    """Return YYYY-MM-DD for a date-like value."""
    day = local_day(value)
    return day.isoformat() if day else None


def append_day_run(runs, epoch_day):
    """Add one chronologically ordered epoch day to compact runs."""
    if runs and epoch_day <= runs[-1][0] + runs[-1][1] - 1:
        return
    if runs and runs[-1][0] + runs[-1][1] == epoch_day:
        runs[-1][1] += 1
    else:
        runs.append([epoch_day, 1])


def runs_from_days(days):
    """Return compact ``[start, length]`` runs for an iterable of day-like values."""
    numbers = sorted(
        {number for value in days or () if (number := day_number(value)) is not None}
    )
    runs = []
    for number in numbers:
        append_day_run(runs, number)
    return runs


def merge_runs(*groups):
    """Union several run lists into one sorted compact run list."""
    numbers = set()
    for runs in groups:
        for start, length in runs or ():
            numbers.update(range(int(start), int(start) + int(length)))
    return runs_from_days(day_from_number(number) for number in numbers)


def _bound_number(value):
    if value is None:
        return None
    if isinstance(value, int):
        return value
    return day_number(value)


def clip_runs(runs, start_day=None, end_day=None):
    """Clip compact runs to inclusive bounds and merge overlaps/adjacency."""
    lo = _bound_number(start_day)
    hi = _bound_number(end_day)
    spans = []
    for raw_start, raw_length in runs or ():
        start = int(raw_start)
        length = int(raw_length)
        if length <= 0:
            continue
        end = start + length - 1
        if lo is not None and end < lo:
            continue
        if hi is not None and start > hi:
            continue
        new_start = max(start, lo) if lo is not None else start
        new_end = min(end, hi) if hi is not None else end
        if new_start <= new_end:
            spans.append((new_start, new_end))
    spans.sort()
    clipped = []
    for start, end in spans:
        if clipped and start <= clipped[-1][0] + clipped[-1][1]:
            previous_start, previous_length = clipped[-1]
            previous_end = previous_start + previous_length - 1
            clipped[-1][1] = max(previous_end, end) - previous_start + 1
        else:
            clipped.append([start, end - start + 1])
    return clipped


def range_context(start_date=None, end_date=None, today=None):
    """Resolve a Statistics range into local-day bounds and its live flag.

    A range whose end is today (or unbounded) is live: an ongoing streak may
    still end yesterday and remain active until today finishes. A historical
    range evaluates its streak at the period's end day.
    """
    today = local_day(today) or timezone.localdate()
    start = local_day(start_date)
    requested_end = local_day(end_date)
    if requested_end is None or requested_end >= today:
        live = True
        end = today
    else:
        live = False
        end = requested_end
    return {
        "start_day": start,
        "end_day": end,
        "live": live,
        "start_day_num": day_number(start) if start else None,
        "end_day_num": day_number(end),
        "today": today,
    }


def _empty_streak(context):
    return {
        "current_streak": 0,
        "current_streak_start": None,
        "current_streak_end": None,
        "longest_streak": 0,
        "longest_streak_start": None,
        "longest_streak_end": None,
        "latest_activity": None,
        "active_days": 0,
        "live": context["live"],
        "range_start": iso_day(context["start_day"]),
        "range_end": iso_day(context["end_day"]),
        "runs": [],
    }


def streak_from_runs(runs, context):
    """Return the shared current/longest streak model for one run list.

    Multiple events on one day count once because ``runs`` is a day union.
    Longest ties prefer the most recent record.
    """
    lo = context["start_day_num"]
    hi = context["end_day_num"]
    clipped = clip_runs(runs, lo, hi)
    if not clipped:
        return _empty_streak(context)

    longest = 0
    longest_start = longest_end = None
    latest = clipped[-1][0] + clipped[-1][1] - 1
    active_days = 0
    for start, length in clipped:
        active_days += length
        end = start + length - 1
        if length > longest or (
            length == longest and longest_end is not None and end > longest_end
        ):
            longest = length
            longest_start = start
            longest_end = end

    current = 0
    current_start = current_end = None
    candidates = [hi]
    if context["live"]:
        candidates.append(hi - 1)
    for candidate in candidates:
        if lo is not None and candidate < lo:
            continue
        for start, length in clipped:
            end = start + length - 1
            if start <= candidate <= end:
                if candidate == end:
                    current = length
                    current_start = start
                    current_end = end
                break
        if current:
            break

    return {
        "current_streak": current,
        "current_streak_start": iso_day(day_from_number(current_start))
        if current_start is not None
        else None,
        "current_streak_end": iso_day(day_from_number(current_end))
        if current_end is not None
        else None,
        "longest_streak": longest,
        "longest_streak_start": iso_day(day_from_number(longest_start))
        if longest_start is not None
        else None,
        "longest_streak_end": iso_day(day_from_number(longest_end))
        if longest_end is not None
        else None,
        "latest_activity": iso_day(day_from_number(latest)),
        "active_days": active_days,
        "live": context["live"],
        "range_start": iso_day(context["start_day"]),
        "range_end": iso_day(context["end_day"]),
        "runs": clipped,
    }


def _end_ordinal(value):
    day = local_day(value)
    return day.toordinal() if day else 0


def row_sort_longest(row):
    """Deterministic Longest ranking: length, recent record, canonical id."""
    return (
        -int(row.get("longest_streak") or 0),
        -_end_ordinal(row.get("longest_streak_end")),
        str(row.get("key") or ""),
    )


def row_sort_current(row):
    """Deterministic Current ranking followed by the Longest record."""
    return (
        -int(row.get("current_streak") or 0),
        -_end_ordinal(row.get("current_streak_end")),
        -int(row.get("longest_streak") or 0),
        -_end_ordinal(row.get("longest_streak_end")),
        str(row.get("key") or ""),
    )


# ---------------------------------------------------------------------------
# Day-payload attribution helpers
# ---------------------------------------------------------------------------


def _history_day_key(value):
    day = local_day(value)
    return day.isoformat() if day else None


def is_completion_autofill(before_progress, before_status, status, rose_time):
    """Whether a rise is Completed filling in the length, not reading.

    Marking an untouched title Completed sets its progress to its length in
    that same save.
    """
    return (
        not rose_time
        and before_progress == 0
        and before_status != Status.COMPLETED.value
        and status == Status.COMPLETED.value
    )


def _dates_in_range(start_dt, end_dt):
    return Q(end_date__gte=start_dt, end_date__lt=end_dt) | Q(
        end_date__isnull=True,
        start_date__gte=start_dt,
        start_date__lt=end_dt,
    )


def progress_streak_days(user, model_name, media_type, range_start, range_end, days):
    """Return qualifying reading/flat-anime progress days inside ``days``.

    Positive progress rises and reading-time increases come from the history
    change log, dated by the save's local day. A baseline-only imported row
    counts once on its own end/start date; it is never spread across the
    interval. This is the same source History uses for page-based books.
    """
    model = apps.get_model("app", model_name)
    historical = apps.get_model("app", f"Historical{model_name}")
    days_set = set(days)
    wanted_days = {day: set() for day in days_set}
    if not days_set:
        return wanted_days

    has_reading_time = model_name != "Anime"
    history_fields = ["id", "progress", "history_date", "end_date", "status"]
    if has_reading_time:
        history_fields.insert(2, "reading_time")
    rows_in_range = list(
        historical.objects.filter(
            id__in=model.objects.filter(user=user).values("id"),
            history_date__gte=range_start,
            history_date__lt=range_end,
        )
        .order_by("id", "history_date", "history_id")
        .values(*history_fields),
    )
    changed_ids = sorted({row["id"] for row in rows_in_range})
    item_by_row_id = {}
    if changed_ids:
        for batch_start in range(0, len(changed_ids), BATCH_SIZE):
            batch = changed_ids[batch_start : batch_start + BATCH_SIZE]
            item_by_row_id.update(
                model.objects.filter(user=user, id__in=batch).values_list(
                    "id", "item_id"
                )
            )

    previous = {}
    if changed_ids:
        prior_fields = ["id", "progress", "status"]
        if has_reading_time:
            prior_fields.append("reading_time")
        prior_rows = historical.objects.filter(
            id__in=changed_ids, history_date__lt=range_start
        ).order_by("id", "-history_date", "-history_id")
        for row in prior_rows.values(*prior_fields):
            row_id = row["id"]
            if row_id not in previous:
                previous[row_id] = (
                    row.get("progress") or 0,
                    row.get("reading_time") or 0,
                    row.get("status"),
                )

    rows_with_activity = set()

    def _record(row_id, progress, reading_time, history_date, end_date, status):
        before = previous.get(row_id)
        if before is None:
            # The first "+" row is an import/add baseline, not an event.
            previous[row_id] = (progress, reading_time, status)
            return
        rose_progress = progress > before[0]
        rose_time = reading_time > before[1]
        # Marking a book Completed auto-fills its progress to its page count;
        # that status-only write is not reading progress. A later page rise,
        # or any rise that also records reading time, still qualifies.
        if rose_progress and is_completion_autofill(
            before[0], before[2], status, rose_time
        ):
            rose_progress = False
        rose = rose_progress or rose_time
        previous[row_id] = (progress, reading_time, status)
        if not rose:
            return
        row_item_id = item_by_row_id.get(row_id)
        if not row_item_id:
            return
        # A backdated finish date places the reading, not the day it was typed.
        anchor = min(history_date, end_date) if end_date else history_date
        day = local_day(anchor)
        if day in wanted_days:
            wanted_days[day].add(f"item:{row_item_id}")
            rows_with_activity.add(row_id)

    for row in rows_in_range:
        _record(
            row["id"],
            row["progress"] or 0,
            row.get("reading_time") or 0,
            row["history_date"],
            row.get("end_date"),
            row.get("status"),
        )
    previous_for_rows = dict(previous)

    # A row with only a baseline change-log entry (an import/creation) dates
    # one completion/reading day on its own end or start date.
    window_fields = ["id", "item_id", "progress", "end_date", "start_date"]
    if has_reading_time:
        window_fields.insert(3, "reading_time")
    window_rows = list(
        model.objects.filter(user=user)
        .filter(_dates_in_range(range_start, range_end))
        .values(*window_fields)
    )
    candidates = {}
    for row in window_rows:
        progress = row.get("progress") or 0
        reading_time = row.get("reading_time") or 0
        if progress <= 0 and reading_time <= 0:
            continue
        if row["id"] in rows_with_activity:
            continue
        anchor = local_day(row.get("end_date") or row.get("start_date"))
        if anchor in wanted_days and row.get("item_id"):
            candidates[row["id"]] = row
    # Also consider rows that did have an event earlier today inside the span.
    if candidates:
        candidate_ids = sorted(candidates)
        with_updates = set(
            historical.objects.filter(
                id__in=candidate_ids, history_type="~"
            ).values_list("id", flat=True)
        )
        for row_id, row in candidates.items():
            if row_id in with_updates:
                continue
            anchor = local_day(row.get("end_date") or row.get("start_date"))
            wanted_days[anchor].add(f"item:{row['item_id']}")
    del previous_for_rows
    return wanted_days


# ---------------------------------------------------------------------------
# Metadata hydration and payload building
# ---------------------------------------------------------------------------


def _image_url(image):
    if image and image != settings.IMG_NONE and not str(image).startswith("data:"):
        return app_tags.image_url(image)
    return ""


def _batches(values):
    iterator = iter(values)
    while batch := list(islice(iterator, BATCH_SIZE)):
        yield batch


def _item_entries(kind, keys):
    ids = []
    for key in keys:
        if key.startswith("item:"):
            try:
                ids.append(int(key.split(":", 1)[1]))
            except (TypeError, ValueError):
                continue
    items = {}
    for batch in _batches(ids):
        items.update(
            (row["id"], row)
            for row in Item.objects.filter(pk__in=batch).values(
                "id",
                "title",
                "image",
                "source",
                "media_id",
                "media_type",
                "library_media_type",
            )
        )
    entries = {}
    art = []
    for key in keys:
        if not key.startswith("item:"):
            continue
        try:
            item_id = int(key.split(":", 1)[1])
        except (TypeError, ValueError):
            continue
        item = items.get(item_id)
        if not item:
            continue
        href = app_tags.media_url({**item, "media_type": kind})
        entry = {
            "title": item["title"] or "Unknown",
            "image": _image_url(item["image"]),
            "href": href,
            "kind": kind,
            "item_id": item_id,
        }
        entries[key] = entry
        if kind not in {"music", "podcast"}:
            art.append((entry, {"item": {"id": item_id}, "media_type": kind}))
    if art:
        for batch in _batches(art):
            attach_list_art([{"entries": [entry for _, entry in batch]}])
        for entry, attached in art:
            if attached.get("landscape"):
                entry["landscape"] = app_tags.image_url(attached["landscape"])
    return entries


def _podcast_entries(keys, user):
    show_ids = [
        int(key.split(":", 1)[1])
        for key in keys
        if key.startswith("show:") and key.split(":", 1)[1].isdigit()
    ]
    podcast_ids = [
        int(key.split(":", 1)[1])
        for key in keys
        if key.startswith("podcast:") and key.split(":", 1)[1].isdigit()
    ]
    shows = {}
    for batch in _batches(show_ids):
        shows.update(
            (row["id"], row)
            for row in PodcastShow.objects.filter(id__in=batch).values(
                "id", "title", "image", "podcast_uuid", "slug"
            )
        )
    podcasts = {}
    for batch in _batches(podcast_ids):
        podcasts.update(
            (row["id"], row)
            for row in Podcast.objects.filter(id__in=batch, user=user)
            .values(
                "id",
                "item__title",
                "item__image",
                "item__source",
                "item__media_id",
                "item__media_type",
            )
        )
    entries = {}
    for key in keys:
        if key.startswith("show:"):
            try:
                show_id = int(key.split(":", 1)[1])
            except (TypeError, ValueError):
                continue
            show = shows.get(show_id)
            if not show:
                continue
            entries[key] = {
                "title": show["title"] or "Unknown",
                "image": _image_url(show["image"]),
                "href": _podcast_href(
                    {
                        "podcast_uuid": show.get("podcast_uuid"),
                        "show_id": show["id"],
                        "show": show["title"],
                    }
                ),
                "kind": "podcast",
            }
        elif key.startswith("podcast:"):
            try:
                podcast_id = int(key.split(":", 1)[1])
            except (TypeError, ValueError):
                continue
            row = podcasts.get(podcast_id)
            if not row:
                continue
            title = row.get("item__title") or "Unknown"
            entries[key] = {
                "title": title,
                "image": _image_url(row.get("item__image")),
                "href": app_tags.media_url(
                    {
                        "title": title,
                        "source": row.get("item__source") or "",
                        "media_id": row.get("item__media_id") or "",
                        "media_type": row.get("item__media_type")
                        or MediaTypes.PODCAST.value,
                    }
                ),
                "kind": "podcast",
            }
    return entries


def _music_track_entries(keys):
    ids = [
        int(key.split(":", 1)[1])
        for key in keys
        if key.startswith("music:") and key.split(":", 1)[1].isdigit()
    ]
    rows = {}
    for batch in _batches(ids):
        rows.update(
            (row["id"], row)
            for row in Music.objects.filter(id__in=batch).values(
                "id",
                "item_id",
                "item__title",
                "item__image",
                "item__source",
                "item__media_id",
                "item__media_type",
                "album_id",
                "album__title",
                "album__image",
                "album__artist_id",
                "album__artist__name",
                "artist_id",
                "artist__name",
            )
        )
    entries = {}
    for key in keys:
        if not key.startswith("music:"):
            continue
        try:
            music_id = int(key.split(":", 1)[1])
        except (TypeError, ValueError):
            continue
        row = rows.get(music_id)
        if not row:
            continue
        album_id = row.get("album_id")
        artist_id = row.get("artist_id") or row.get("album__artist_id")
        title = row.get("item__title") or "Unknown"
        if album_id:
            href = _music_track_href(
                {
                    "album_id": album_id,
                    "album": row.get("album__title") or "",
                    "album_artist_id": row.get("album__artist_id") or artist_id,
                    "album_artist_name": row.get("album__artist__name")
                    or row.get("artist__name")
                    or "",
                }
            )
        else:
            href = app_tags.media_url(
                {
                    "title": title,
                    "source": row.get("item__source") or "",
                    "media_id": row.get("item__media_id") or "",
                    "media_type": row.get("item__media_type")
                    or MediaTypes.MUSIC.value,
                }
            )
        entries[key] = {
            "title": title,
            "image": _image_url(row.get("album__image") or row.get("item__image")),
            "href": href,
            "kind": "music",
            "item_id": row.get("item_id"),
            "album": album_id,
            "artist": artist_id,
        }
    return entries


def _album_entries(keys):
    ids = [
        int(key.split(":", 1)[1])
        for key in keys
        if key.startswith("album:") and key.split(":", 1)[1].isdigit()
    ]
    rows = {}
    for batch in _batches(ids):
        rows.update(
            (row["id"], row)
            for row in Album.objects.filter(id__in=batch).values(
                "id", "title", "image", "artist_id", "artist__name"
            )
        )
    entries = {}
    for key in keys:
        if not key.startswith("album:"):
            continue
        try:
            album_id = int(key.split(":", 1)[1])
        except (TypeError, ValueError):
            continue
        row = rows.get(album_id)
        if not row:
            continue
        entries[key] = {
            "title": row["title"] or "Unknown",
            "image": _image_url(row["image"]),
            "href": app_tags.music_album_url(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "artist_id": row.get("artist_id"),
                    "artist_name": row.get("artist__name") or "",
                }
            ),
            "kind": "music",
            "album": row["id"],
            "artist": row.get("artist_id"),
            "detail": row.get("artist__name") or "",
        }
    return entries


def _artist_entries(keys):
    ids = [
        int(key.split(":", 1)[1])
        for key in keys
        if key.startswith("artist:") and key.split(":", 1)[1].isdigit()
    ]
    rows = {}
    for batch in _batches(ids):
        rows.update(
            (row["id"], row)
            for row in Artist.objects.filter(id__in=batch).values(
                "id", "name", "image"
            )
        )
    entries = {}
    for key in keys:
        if not key.startswith("artist:"):
            continue
        try:
            artist_id = int(key.split(":", 1)[1])
        except (TypeError, ValueError):
            continue
        row = rows.get(artist_id)
        if not row:
            continue
        entries[key] = {
            "title": row["name"] or "Unknown",
            "image": _image_url(row["image"]),
            "href": app_tags.music_artist_url(
                {"id": row["id"], "name": row["name"]}
            ),
            "kind": "music",
            "artist": row["id"],
        }
    return entries


def _row(kind, key, entry, streak, grouping):
    return {
        "key": str(key),
        "kind": kind,
        "grouping": grouping,
        "title": entry.get("title") or "Unknown",
        "image": entry.get("image") or "",
        "landscape": entry.get("landscape") or "",
        "href": entry.get("href") or "",
        "detail": entry.get("detail") or "",
        "type_label": app_tags.media_type_readable(kind),
        **streak,
    }


def _sorted_rows(rows, sort_key):
    ordered = sorted(rows, key=sort_key)
    return [row for row in ordered if row.get("longest_streak") or row.get("current_streak")]


def build_streak_payload(acc, user, start_date, end_date, active_types, context=None):
    """Build the cached three-level streak payload from the day-walk accumulator."""
    context = context or range_context(start_date, end_date)
    item_runs = getattr(acc, "streak_item_runs", {}) or {}
    type_runs = getattr(acc, "streak_type_runs", {}) or {}
    all_runs = getattr(acc, "streak_all_runs", []) or []
    overall = streak_from_runs(all_runs, context)
    enabled = set(active_types or [])
    if enabled:
        enabled -= {MediaTypes.SEASON.value, MediaTypes.EPISODE.value}

    by_type = {}
    top_content = []
    order = list(MediaTypes.values)
    kinds = sorted(
        [kind for kind in type_runs if kind in enabled or not enabled],
        key=lambda kind: order.index(kind) if kind in order else len(order),
    )
    for kind in kinds:
        kind_items = item_runs.get(kind) or {}
        if not kind_items:
            continue
        type_streak = streak_from_runs(type_runs.get(kind) or [], context)
        if not type_streak["longest_streak"] and not type_streak["current_streak"]:
            continue
        keys = list(kind_items)
        if kind == MediaTypes.MUSIC.value:
            track_meta = _music_track_entries([key for key in keys if key.startswith("music:")])
            entries_by_grouping = {"track": track_meta}
        elif kind == MediaTypes.PODCAST.value:
            entries_by_grouping = {"show": _podcast_entries(keys, user)}
        elif kind == MediaTypes.VIDEO.value:
            item_keys = [key for key in keys if key.startswith("item:")]
            entries_by_grouping = {"video": _item_entries(kind, item_keys)}
        else:
            entries_by_grouping = {
                DEFAULT_GROUPING.get(kind, "title"): _item_entries(kind, keys)
            }

        groupings = []
        ranking_sets = {}

        if kind == MediaTypes.MUSIC.value:
            track_entries = entries_by_grouping["track"]
            album_runs = defaultdict(list)
            artist_runs = defaultdict(list)
            album_first = {}
            artist_first = {}
            for key, item in kind_items.items():
                if not key.startswith("music:"):
                    continue
                meta = item.get("meta") or {}
                album_id = meta.get("album")
                artist_id = meta.get("artist")
                if album_id:
                    album_key = f"album:{album_id}"
                    album_runs[album_key] = merge_runs(
                        album_runs[album_key], item["runs"]
                    )
                    album_first.setdefault(album_key, key)
                if artist_id:
                    artist_key = f"artist:{artist_id}"
                    artist_runs[artist_key] = merge_runs(
                        artist_runs[artist_key], item["runs"]
                    )
                    artist_first.setdefault(artist_key, key)
            album_entries = _album_entries(list(album_runs))
            artist_entries = _artist_entries(list(artist_runs))
            definitions = [
                ("track", "Tracks", kind_items, track_entries),
                ("album", "Albums", None, album_entries),
                ("artist", "Artists", None, artist_entries),
            ]
            for grouping, label, runs_map, entries in definitions:
                rows = []
                if runs_map is not None:
                    for key, item in runs_map.items():
                        entry = entries.get(key)
                        if not entry:
                            continue
                        rows.append(
                            _row(
                                kind,
                                key,
                                entry,
                                streak_from_runs(item["runs"], context),
                                grouping,
                            )
                        )
                else:
                    runs_source = album_runs if grouping == "album" else artist_runs
                    for key, runs in runs_source.items():
                        entry = entries.get(key)
                        if not entry:
                            continue
                        rows.append(
                            _row(
                                kind,
                                key,
                                entry,
                                streak_from_runs(runs, context),
                                grouping,
                            )
                        )
                ranking_sets[grouping] = _sorted_rows(rows, row_sort_longest)
                groupings.append(
                    {
                        "id": grouping,
                        "label": label,
                        "default": grouping == "track",
                        "count": len(ranking_sets[grouping]),
                    }
                )
        elif kind == MediaTypes.VIDEO.value:
            item_entries = entries_by_grouping["video"]
            channel_runs = defaultdict(list)
            channel_meta = {}
            for key, item in kind_items.items():
                if not key.startswith("item:"):
                    continue
                meta = item.get("meta") or {}
                channel = str(meta.get("channel") or "").strip()
                if not channel:
                    continue
                channel_key = f"channel:{channel.casefold()}"
                channel_runs[channel_key] = merge_runs(
                    channel_runs[channel_key], item["runs"]
                )
                record = channel_meta.setdefault(
                    channel_key,
                    {"title": channel, "image": "", "href": ""},
                )
                entry = item_entries.get(key)
                if entry and not record["image"]:
                    record["image"] = entry.get("image") or ""
            video_rows = [
                _row(
                    kind,
                    key,
                    entry,
                    streak_from_runs((kind_items.get(key) or {}).get("runs"), context),
                    "video",
                )
                for key, entry in item_entries.items()
                if (kind_items.get(key) or {}).get("runs")
            ]
            ranking_sets["video"] = _sorted_rows(video_rows, row_sort_longest)
            channel_rows = [
                _row(
                    kind,
                    key,
                    channel_meta.get(key, {"title": key.split(":", 1)[-1]}),
                    streak_from_runs(runs, context),
                    "channel",
                )
                for key, runs in channel_runs.items()
            ]
            ranking_sets["channel"] = _sorted_rows(channel_rows, row_sort_longest)
            groupings = [
                {
                    "id": "video",
                    "label": "Videos",
                    "default": True,
                    "count": len(ranking_sets["video"]),
                },
                {
                    "id": "channel",
                    "label": "Channels",
                    "default": False,
                    "count": len(ranking_sets["channel"]),
                },
            ]
        else:
            grouping = DEFAULT_GROUPING.get(kind, "title")
            entries = entries_by_grouping.get(grouping, {})
            rows = []
            for key, item in kind_items.items():
                entry = entries.get(key)
                if not entry:
                    continue
                rows.append(
                    _row(
                        kind,
                        key,
                        entry,
                        streak_from_runs(item["runs"], context),
                        grouping,
                    )
                )
            ranking_sets[grouping] = _sorted_rows(rows, row_sort_longest)
            groupings = [
                {
                    "id": grouping,
                    "label": app_tags.media_type_readable(kind),
                    "default": True,
                    "count": len(ranking_sets[grouping]),
                }
            ]

        default_grouping = DEFAULT_GROUPING.get(kind, "title")
        default_rows = ranking_sets.get(default_grouping) or []
        if not default_rows:
            continue
        winner = default_rows[0]
        top_content.append({**winner, "grouping": default_grouping})
        by_type[kind] = {
            "kind": kind,
            "label": app_tags.media_type_readable_plural(kind),
            "singular_label": app_tags.media_type_readable(kind),
            "color": config.get_stats_color(kind),
            "streak": type_streak,
            "grouping": default_grouping,
            "groupings": groupings,
            "rankings": ranking_sets,
            "content_count": len(default_rows),
        }

    top_content.sort(
        key=lambda row: (
            -int(row.get("longest_streak") or 0),
            -_end_ordinal(row.get("longest_streak_end")),
            row["kind"],
            row["key"],
        )
    )
    return {
        "overall": overall,
        "by_type": by_type,
        "top_content": top_content,
        "range": {
            "live": context["live"],
            "start": iso_day(context["start_day"]),
            "end": iso_day(context["end_day"]),
        },
    }
