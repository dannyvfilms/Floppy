"""Serialize and deserialize history day/entry dicts for cache storage."""

from datetime import datetime

from django.utils import formats, timezone

from app import helpers
from app.history_entry_builders import (
    _serialize_album,
    _serialize_item,
    _serialize_show,
)
from app.models import MediaTypes

# played_at_local drives ordering; the other three feed the card properties.
_ENTRY_DATETIME_KEYS = ("played_at_local", "created_at", "start_date", "end_date")


def _serialize_history_entry(entry):
    data = dict(entry)
    data["item"] = _serialize_item(data.get("item"))
    data["album"] = _serialize_album(data.get("album"))
    data["show"] = _serialize_show(data.get("show"))
    data.pop("episode_modal", None)
    for key in _ENTRY_DATETIME_KEYS:
        value = data.get(key)
        if isinstance(value, datetime):
            data[key] = value.isoformat()
    return data


def _deserialize_history_entry(entry):
    data = dict(entry)
    for key in _ENTRY_DATETIME_KEYS:
        value = data.get(key)
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
                if timezone.is_naive(parsed):
                    parsed = timezone.make_aware(
                        parsed, timezone.get_current_timezone()
                    )
                data[key] = parsed
            except ValueError:
                data[key] = None
    return data


def _group_music_history_entries(entries):
    """Project a day's listens onto grid cards without changing the cached plays.

    Music merges into album cards. A podcast episode's sittings merge into one
    card with the time heard that day; the list layout keeps each sitting.
    """
    result = []
    groups = {}
    sittings = {}
    for entry in entries:
        if entry.get("media_type") == MediaTypes.PODCAST.value and entry.get(
            "time_range_display"
        ):
            item = entry.get("item") or {}
            identity = (_item_value(item, "source"), _item_value(item, "media_id"))
            if identity not in sittings:
                sittings[identity] = []
                result.append(sittings[identity])
            sittings[identity].append(_deserialize_history_entry(entry))
            continue
        if entry.get("media_type") != MediaTypes.MUSIC.value:
            result.append(entry)
            continue
        play = _deserialize_history_entry(entry)
        album = play.get("album") or {}
        identity = ("album", album["id"]) if album.get("id") else (
            "track", play.get("instance_id") or play.get("entry_key")
        )
        played = play.get("played_at_local")
        if identity not in groups:
            card = dict(play)
            card["music_grouped"] = True
            if album.get("id"):
                card["title"] = card["display_title"] = album.get("title") or card.get("title")
            day = played.date().isoformat() if played else ""
            card["entry_key"] = f"music-{identity[0]}-{identity[1]}-{day}"
            groups[identity] = (card, [])
            result.append(card)
        else:
            card, _times = groups[identity]
            card["play_count"] = (card.get("play_count") or 1) + (play.get("play_count") or 1)
            card["runtime_minutes"] = (card.get("runtime_minutes") or 0) + (play.get("runtime_minutes") or 0)
        card, times = groups[identity]
        if played:
            times.append(played)
    for card, times in groups.values():
        if times:
            first, last = min(times), max(times)
            end = formats.time_format(last, "g:i A")
            if first.replace(second=0, microsecond=0) == last.replace(second=0, microsecond=0):
                card["time_range_display"] = end
            else:
                same_period = formats.time_format(first, "A") == formats.time_format(last, "A")
                start = formats.time_format(first, "g:i" if same_period else "g:i A")
                card["time_range_display"] = f"{start}–{end}"  # noqa: RUF001 - time range
        minutes = card.get("runtime_minutes") or 0
        card["runtime_display"] = helpers.minutes_to_hhmm(minutes) if minutes else None
    return [
        _merge_sittings(entry) if isinstance(entry, list) else entry
        for entry in result
    ]


def _item_value(item, name):
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def _merge_sittings(sittings):
    """One card for an episode's sittings: all the minutes, first start to last end."""
    if len(sittings) == 1:
        return sittings[0]
    ordered = sorted(sittings, key=lambda entry: entry["played_at_local"])
    card = dict(ordered[-1])
    minutes = sum(entry.get("runtime_minutes") or 0 for entry in ordered)
    card["runtime_minutes"] = minutes
    card["runtime_display"] = helpers.minutes_to_hhmm(minutes) if minutes else None
    card["progress_display"] = f"{minutes}m"
    start = ordered[0]["time_range_display"].split("–")[0]  # noqa: RUF001
    end = ordered[-1]["time_range_display"].split("–")[-1]  # noqa: RUF001
    card["time_range_display"] = f"{start}–{end}"  # noqa: RUF001 - time range
    card["session_count"] = len(ordered)
    return card


def _serialize_history_day(day):
    date_value = day.get("date")
    if hasattr(date_value, "isoformat"):
        date_value = date_value.isoformat()
    return {
        "date": date_value,
        "weekday": day.get("weekday", ""),
        "date_display": day.get("date_display", ""),
        "entries": [
            _serialize_history_entry(entry) for entry in day.get("entries", [])
        ],
        "total_minutes": day.get("total_minutes", 0),
        "total_runtime_display": day.get("total_runtime_display", "0min"),
    }


def _deserialize_history_day(
    day,
    *,
    entry_offset=0,
    max_entries=None,
    media_types=None,
    entry_filter=None,
    group_music=False,
):
    """Deserialize one day while materializing only the requested entry window."""
    date_value = day.get("date")
    if isinstance(date_value, str):
        try:
            date_value = datetime.strptime(date_value, "%Y-%m-%d").date()  # noqa: DTZ007  # date-only value; no timezone applies
        except ValueError:
            date_value = None
    raw_entries = day.get("entries", [])
    entry_offset = max(int(entry_offset or 0), 0)
    stop = None if max_entries is None else entry_offset + max(int(max_entries), 0)
    selected_entries = []
    entry_count = 0
    filtered_minutes = 0
    filtering = media_types is not None or entry_filter is not None
    if group_music:
        raw_entries = _group_music_history_entries(
            entry for entry in raw_entries
            if (media_types is None or entry.get("media_type") in media_types)
            and (entry_filter is None or entry_filter(entry))
        )
        media_types = entry_filter = None
    for entry in raw_entries:
        if media_types is not None and entry.get("media_type") not in media_types:
            continue
        if entry_filter is not None and not entry_filter(entry):
            continue
        if filtering:
            filtered_minutes += entry.get("runtime_minutes") or 0
        if entry_count >= entry_offset and (stop is None or entry_count < stop):
            selected_entries.append(_deserialize_history_entry(entry))
        entry_count += 1

    result = {
        "date": date_value,
        "weekday": day.get("weekday", ""),
        "date_display": day.get("date_display", ""),
        "entries": selected_entries,
        "total_minutes": (
            filtered_minutes if filtering else day.get("total_minutes", 0)
        ),
        "total_runtime_display": day.get("total_runtime_display", "0min"),
    }
    if max_entries is not None or entry_offset or filtering:
        result.update(
            {
                "entry_count": entry_count,
                "entries_truncated": len(selected_entries) < entry_count,
                "_entry_window_offset": entry_offset,
                "_entries_filtered": filtering,
            }
        )
    return result
