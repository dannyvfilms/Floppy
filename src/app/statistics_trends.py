"""Your Media Story: discover interesting changes in a user's activity over time.

The range aggregator walks cached day payloads once (see
``statistics_aggregator._merge_day``). While it does, a ``TrendCollector``
buckets each day's per-title activity into the periods of the stacked
"Played Hours by Media Type" chart. This module then turns those buckets into
candidate observations (a title binge, a genre surge, a cross-media theme,
...), scores them against the user's own median period, and picks one
observation per period with a global, uniqueness-aware assignment.

Buckets mirror the chart exactly: the chart script picks day/week/month/year
from the selected span (``chooseBucket`` in statistics-charts.js), so the
story's cards line up with its bars. Text is produced from stored template
ids and variables so a cached snapshot can be re-localized per request (see
``refresh_media_story``); the scoring/selection code never formats prose.

Discovery works for any range the Statistics page offers. ``build_media_story``
publishes one selection for "all media" plus one per media type, so the
client-side media filter can show observations discovered within that medium
without a second aggregation.
"""

import calendar as _calendar
import logging
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from django.utils import dateformat, timezone
from django.utils.translation import gettext, ngettext

from app.history_artwork import attach_list_art
from app.models import MediaTypes
from app.statistics_goal_cards import _music_track_href, _podcast_href
from app.statistics_rankings import (
    _batches,
    _country_label,
    _decade,
    _read_album_years,
    _read_artist_countries,
    _read_authors,
    _read_metadata,
    _read_studios,
)
from app.stats_utils import (
    MEDIA_TYPE_HOURS_ORDER,
    _coerce_genre_list,
    _format_hours_minutes,
)
from app.templatetags import app_tags

logger = logging.getLogger(__name__)

# Central scoring configuration. Candidate generators and the selector read
# these instead of scattering constants through the discovery code.
TREND_CONFIG = {
    # Hybrid interestingness model (see _score_candidate).
    "smoothing_hours": 2.0,
    "surprise_cap": 3.0,
    "weights": {
        "concentration": 0.25,
        "temporal_concentration": 0.25,
        "media_type_deviation": 0.25,
        "share_deviation": 0.35,
        "breadth": 0.50,
        "cross_media_breadth": 0.30,
        "specificity": 0.25,
    },
    # A candidate must clear this final score to be publishable.
    "min_score": 1.0,
    # Materiality floors, in each candidate's own primary unit.
    "min_timed_minutes": 30,
    "min_count": {"pages": 40, "chapters": 3, "issues": 2, "plays": 2, "units": 2},
    # Count amounts are converted to hour-equivalents only for scoring, so a
    # page count never competes raw against hours.
    "count_units_per_equiv_hour": {
        "pages": 40,
        "chapters": 2,
        "issues": 2,
        "plays": 1,
        "units": 10,
    },
    # Selection penalties (multiplicative) for repeating an earlier choice.
    "penalty_representative_repeat": 0.18,
    "penalty_subject_repeat": 0.35,
    "penalty_overlap_high": 0.40,
    "penalty_overlap_mid": 0.70,
    "overlap_high": 0.75,
    "overlap_mid": 0.50,
    # Bounded published evidence.
    "published_contributors": 5,
    "diagnostic_candidates_per_period": 8,
    "selection_candidates_per_period": 20,
    # Template-choice evidence thresholds.
    "takeover_share": 0.5,
    "record_share": 0.4,
    "share_shift_deviation": 0.35,
    "preference_shift_deviation": 0.3,
    "surge_multiple": 1.5,
    "meaningful_contributor_share": 0.1,
    "meaningful_contributors": 3,
    "min_metadata_coverage": 0.2,
}

# The stacked chart's bucket thresholds (statistics-charts.js chooseBucket).
_CHART_MAX_DAY_LABELS = 45
_CHART_MAX_DAY_SPAN = 31
_CHART_MAX_BARS = 36

READING_KINDS = {"book", "comic", "manga"}
COUNT_UNIT_BY_KIND = {
    "book": "pages",
    "comic": "issues",
    "manga": "chapters",
    "boardgame": "plays",
}
# How distinctive a subject is: a specific theme beats "Drama" beats a decade.
SPECIFICITY_BY_DIMENSION = {
    "title": 1.0,
    "channel": 0.9,
    "artist": 0.9,
    "album": 0.85,
    "platform": 0.85,
    "studio": 0.85,
    "author": 0.85,
    "game_theme": 0.8,
    "provider_keyword": 0.8,
    "tag": 0.6,
    "genre": 0.55,
    "decade": 0.45,
    "country": 0.4,
    "language": 0.4,
    "media_type": 0.3,
    "diversity": 0.35,
    "focus": 0.5,
}
# Dimensions whose subject is a short editorial noun vs. arbitrary provider
# wording. Keywords/themes get neutral templates when the label is unwieldy.
_NEUTRAL_LABEL_RE = re.compile(r"[^A-Za-z0-9 _'\-]")
_MAX_EDITORIAL_LABEL = 32


def _clamp01(value):
    return max(0.0, min(1.0, float(value or 0.0)))


def _median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (float(ordered[mid - 1]) + float(ordered[mid])) / 2.0


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


# --- Periods (the stacked chart's buckets) ---------------------------------


def _bucket_bounds(day, granularity):
    if granularity == "day":
        return day, day
    if granularity == "week":
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)
    if granularity == "month":
        last = _calendar.monthrange(day.year, day.month)[1]
        return date(day.year, day.month, 1), date(day.year, day.month, last)
    return date(day.year, 1, 1), date(day.year, 12, 31)


def _bucket_key(day, granularity):
    start, _end = _bucket_bounds(day, granularity)
    if granularity == "month":
        return f"{day.year:04d}-{day.month:02d}"
    if granularity == "year":
        return f"{day.year:04d}"
    return start.isoformat()


def _choose_granularity(dates, range_start, range_end):
    """Mirror ``chooseBucket`` in statistics-charts.js.

    The chart favours day bars while there are at most 45 daily labels, then
    keeps bars at about 36 or fewer by stepping day -> week -> month -> year.
    """
    if not dates:
        return "month"
    if len(dates) <= _CHART_MAX_DAY_LABELS:
        return "day"
    span_days = (range_end - range_start).days + 1
    if span_days <= _CHART_MAX_DAY_SPAN:
        return "day"
    if math.ceil(span_days / 7) <= _CHART_MAX_BARS:
        return "week"
    span_months = (range_end.year - range_start.year) * 12 + (
        range_end.month - range_start.month
    ) + 1
    if span_months <= _CHART_MAX_BARS:
        return "month"
    return "year"


def build_periods(day_list, start_date=None, end_date=None):
    """Return the chart's time buckets for a range, in chronological order.

    A finite range contributes every bucket it touches (including inactive
    ones, so empty periods keep their place). All Time has no finite bounds:
    the day list is the sparse set of active days, exactly the labels the
    chart aggregates, so its buckets follow those days.
    """
    dates = sorted({day for day in (_as_date(value) for value in day_list or []) if day})
    if not dates:
        return []
    range_start = _as_date(start_date) or dates[0]
    range_end = _as_date(end_date) or dates[-1]
    if range_start > range_end:
        range_start, range_end = range_end, range_start
    granularity = _choose_granularity(dates, range_start, range_end)

    periods = []
    seen = set()

    def add(day):
        key = _bucket_key(day, granularity)
        if key in seen:
            return
        seen.add(key)
        bound_start, bound_end = _bucket_bounds(day, granularity)
        start = max(bound_start, range_start)
        end = min(bound_end, range_end)
        periods.append(
            {
                "id": key,
                "granularity": granularity,
                "start": start,
                "end": end,
                "elapsed_days": max(1, (end - start).days + 1),
            }
        )

    if _as_date(start_date) and _as_date(end_date):
        cursor = range_start
        while cursor <= range_end:
            add(cursor)
            _bound_start, bound_end = _bucket_bounds(cursor, granularity)
            cursor = bound_end + timedelta(days=1)
    else:
        for day in dates:
            add(day)
    periods.sort(key=lambda period: period["start"])
    for index, period in enumerate(periods):
        period["index"] = index
    return periods


def period_label(period, periods):
    """Localized chart-style label for one period."""
    start = period["start"]
    granularity = period["granularity"]
    today = timezone.localdate()
    if granularity == "year":
        return str(start.year)
    if granularity == "month":
        same_year = {item["start"].year for item in periods}
        if len(same_year) == 1 and start.year == today.year:
            return dateformat.format(start, "F")
        return dateformat.format(start, "M Y")
    years = {item["start"].year for item in periods}
    if len(years) == 1 and start.year == today.year:
        return dateformat.format(start, "M j")
    return dateformat.format(start, "M j, Y")


# --- Collection during the aggregator's day walk ---------------------------


class TrendCollector:
    """Per-period title activity, filled by the aggregator's day walk.

    The aggregator already merges every day payload into range totals; the
    collector keeps the same per-title rows bucketed by chart period so the
    discovery engine needs no second walk and no per-period queries.
    """

    def __init__(self, periods):
        """Bucket activity into ``periods`` (see TrendCollector)."""
        self.periods = periods
        self._index_by_day = {}
        for period in periods:
            cursor = period["start"]
            # A bucket may extend past the range on the chart (weeks), but
            # collector days only ever fall inside the clipped bounds.
            _bound_start, bound_end = _bucket_bounds(cursor, period["granularity"])
            cursor = period["start"]
            while cursor <= period["end"]:
                self._index_by_day[cursor] = period["index"]
                cursor += timedelta(days=1)
            del bound_end
        self.buckets = [
            {
                "titles": {},
                "minutes_by_type": Counter(),
                "plays_by_type": Counter(),
                "units_by_type": Counter(),
            }
            for _periods in periods
        ]

    def _bucket_for(self, day):
        index = self._index_by_day.get(day)
        return self.buckets[index] if index is not None else None

    def add_day(self, day, day_stats):
        """Add one day payload's title activity to its period bucket."""
        day = _as_date(day)
        bucket = self._bucket_for(day) if day else None
        if bucket is None or not isinstance(day_stats, dict):
            return
        totals = day_stats.get("totals") or {}
        for kind, minutes in (totals.get("minutes_by_type") or {}).items():
            if minutes:
                bucket["minutes_by_type"][kind] += float(minutes)
        for kind, plays in (totals.get("plays_by_type") or {}).items():
            if plays:
                bucket["plays_by_type"][kind] += float(plays)
        for kind, units in (day_stats.get("daily_reading_units") or {}).items():
            if units:
                bucket["units_by_type"][kind] += float(units)

        for kind, entries in (day_stats.get("top_played") or {}).items():
            # Music and podcast titles come from their rollups below: the day
            # payloads keep those per track/show, and music's top_played rows
            # are keyed by the track's item, which would double-count.
            if kind in {"music", "podcast", MediaTypes.SEASON.value, MediaTypes.EPISODE.value}:
                continue
            for item_id, entry in entries.items():
                key = f"{kind}:{item_id}"
                activity = bucket["titles"].setdefault(
                    key,
                    {
                        "key": key,
                        "kind": kind,
                        "item_id": _safe_int(item_id),
                        "media_id": entry.get("media_id"),
                        "title": "",
                        "minutes": 0.0,
                        "plays": 0.0,
                        "episode_count": 0.0,
                        "duration_minutes": 0.0,
                        "channel": entry.get("channel") or "",
                    },
                )
                activity["minutes"] += float(entry.get("minutes") or 0)
                activity["plays"] += float(entry.get("plays") or 0)
                activity["episode_count"] += float(entry.get("episode_count") or 0)
                activity["duration_minutes"] += float(entry.get("duration_minutes") or 0)
                if entry.get("channel"):
                    activity["channel"] = entry["channel"]
                if entry.get("media_id"):
                    activity["media_id"] = entry["media_id"]

        for track_key, payload in ((day_stats.get("music") or {}).get("tracks") or {}).items():
            if not (payload.get("plays") or payload.get("minutes")):
                continue
            track_id = payload.get("id") or track_key
            key = f"music:track:{track_id}"
            activity = bucket["titles"].setdefault(
                key,
                {
                    "key": key,
                    "kind": "music",
                    "item_id": None,
                    "media_id": None,
                    "title": payload.get("title") or "",
                    "minutes": 0.0,
                    "plays": 0.0,
                    "episode_count": 0.0,
                    "duration_minutes": 0.0,
                    "channel": "",
                    "image": payload.get("album_image") or "",
                    "track": dict(payload),
                },
            )
            activity["minutes"] += float(payload.get("minutes") or 0)
            activity["plays"] += float(payload.get("plays") or 0)
            activity["track"] = dict(payload)

        for show_key, payload in ((day_stats.get("podcast") or {}).get("shows") or {}).items():
            if not (payload.get("plays") or payload.get("minutes")):
                continue
            show_id = payload.get("show_id") or payload.get("slug") or show_key
            key = f"podcast:show:{show_id}"
            activity = bucket["titles"].setdefault(
                key,
                {
                    "key": key,
                    "kind": "podcast",
                    "item_id": None,
                    "media_id": None,
                    "title": payload.get("show") or payload.get("title") or "",
                    "minutes": 0.0,
                    "plays": 0.0,
                    "episode_count": 0.0,
                    "duration_minutes": 0.0,
                    "channel": "",
                    "image": payload.get("image") or "",
                    "show": dict(payload),
                },
            )
            activity["minutes"] += float(payload.get("minutes") or 0)
            activity["plays"] += float(payload.get("plays") or 0)
            activity["show"] = dict(payload)


def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --- Metadata enrichment (batched, after the walk) -------------------------


def _name_list(value):
    """Coerce a provider name list (strings or {name} dicts) to labels."""
    names = []
    if isinstance(value, str):
        return [value] if value.strip() else []
    for entry in value or []:
        if isinstance(entry, dict):
            name = entry.get("name") or entry.get("title") or ""
        else:
            name = str(entry or "")
        if name.strip():
            names.append(name.strip())
    return names


def _subject_key(label):
    return re.sub(r"\s+", " ", str(label).strip().casefold())


def _memberships():
    """Dimension -> function(enriched activity) -> [subject labels]."""
    return {
        "genre": lambda act: act["genres"],
        "provider_keyword": lambda act: act["keywords"],
        "game_theme": lambda act: act["themes"] if act["kind"] == "game" else [],
        "tag": lambda act: act["tags"],
        "decade": lambda act: act["decades"],
        "studio": lambda act: act["studios"],
        "author": lambda act: act["authors"] if act["kind"] in READING_KINDS else [],
        "artist": lambda act: act["artists"],
        "album": lambda act: act["albums"],
        "channel": lambda act: [act["channel"]] if act.get("channel") else [],
        "platform": lambda act: act["platforms"] if act["kind"] == "game" else [],
        "country": lambda act: act["countries"],
        "language": lambda act: act["languages"],
    }


def _enrich_activities(user, period_buckets):
    """Resolve titles and dimension memberships for every collected title."""
    identities = {}
    for bucket in period_buckets:
        for activity in bucket["titles"].values():
            identities.setdefault(activity["key"], activity)
    item_ids = {
        activity["item_id"]
        for activity in identities.values()
        if activity.get("item_id") and activity["kind"] not in {"music", "podcast"}
    }
    items, tags = (
        _read_metadata(user, item_ids) if item_ids and user is not None else ({}, defaultdict(list))
    )
    studios = _read_studios(list(item_ids)) if item_ids and user is not None else {}
    reading_ids = list(
        {
            activity["item_id"]
            for activity in identities.values()
            if activity.get("item_id") and activity["kind"] in READING_KINDS
        }
    )
    authors = {}
    if reading_ids and user is not None:
        authors, _people = _read_authors(reading_ids)
    music_activities = [act for act in identities.values() if act["kind"] == "music"]
    track_hints = [
        act.get("track") or {} for act in music_activities
    ]
    album_years = _read_album_years(track_hints) if music_activities and user is not None else {}
    artist_countries = (
        _read_artist_countries(track_hints) if music_activities and user is not None else {}
    )

    enriched = {}
    for key, activity in identities.items():
        kind = activity["kind"]
        row = {
            "key": key,
            "kind": kind,
            "item_id": activity.get("item_id"),
            "title": activity.get("title") or "",
            "image": activity.get("image") or "",
            "href": "",
            "artItemId": activity.get("item_id"),
            "genres": [],
            "keywords": [],
            "themes": [],
            "tags": [],
            "studios": [],
            "authors": [],
            "decades": [],
            "countries": [],
            "languages": [],
            "platforms": [],
            "artists": [],
            "albums": [],
            "channel": activity.get("channel") or "",
        }
        if kind == "music":
            track = activity.get("track") or {}
            row["title"] = track.get("title") or row["title"]
            row["image"] = track.get("album_image") or row["image"]
            row["href"] = _music_track_href(track)
            row["artItemId"] = None
            row["genres"] = _name_list(track.get("genres"))
            row["artists"] = [track["artist"]] if track.get("artist") else []
            row["albums"] = [track["album"]] if track.get("album") else []
            if track.get("album_id") in album_years:
                row["decades"] = [_decade(album_years[track["album_id"]])]
            if track.get("album_artist_id") in artist_countries:
                row["countries"] = [artist_countries[track["album_artist_id"]]]
        elif kind == "podcast":
            show = activity.get("show") or {}
            row["title"] = show.get("show") or show.get("title") or row["title"]
            row["image"] = show.get("image") or row["image"]
            row["href"] = _podcast_href(show)
            row["artItemId"] = None
        else:
            item = items.get(activity.get("item_id")) or {}
            if item:
                row["title"] = item.get("title") or row["title"]
                image = item.get("image") or ""
                row["image"] = (
                    app_tags.image_url(image)
                    if image and not str(image).startswith("data:")
                    else ""
                )
                # Detail URLs are reversed lazily for published rows only;
                # reversing one per collected title dominated large ranges.
                row["_url_item"] = {**item, "media_type": kind}
                row["genres"] = _name_list(_coerce_genre_list(item.get("genres")))
                row["countries"] = (
                    [_country_label(item["country"])] if item.get("country") else []
                )
                row["languages"] = _name_list(_coerce_genre_list(item.get("languages")))
                release = item.get("release_datetime")
                row["decades"] = [_decade(release.year)] if release else []
                row["tags"] = [str(name) for name in tags.get(item["id"], []) if name]
                row["studios"] = studios.get(item["id"], [])
                row["authors"] = authors.get(item["id"], []) if kind in READING_KINDS else []
                row["keywords"] = _name_list(item.get("provider_keywords"))
                row["themes"] = _name_list(item.get("themes"))
                row["platforms"] = _name_list(item.get("platforms"))
                if kind == "game" and len(row["platforms"]) != 1:
                    # Only an unambiguous platform names the subject, matching
                    # the platform breakdown's metadata rule.
                    row["platforms"] = []
        enriched[key] = row
    return enriched


def _activity_amount(activity, enriched_row):
    """Primary amount/count for one title in one period."""
    kind = activity["kind"]
    minutes = float(activity.get("minutes") or 0)
    if kind in READING_KINDS:
        count = round(minutes)
        return {
            "mode": "count",
            "unit": COUNT_UNIT_BY_KIND[kind],
            "amount": float(count),
            "minutes": float(activity.get("duration_minutes") or 0),
            "count": float(count),
        }
    if kind == "boardgame":
        count = float(activity.get("plays") or 0)
        return {
            "mode": "count",
            "unit": "plays",
            "amount": count,
            "minutes": float(activity.get("duration_minutes") or 0),
            "count": count,
        }
    if kind in {"tv", "anime"}:
        count = float(activity.get("episode_count") or activity.get("plays") or 0)
        unit = "episodes"
    else:
        count = float(activity.get("plays") or 0)
        unit = "plays"
    return {
        "mode": "timed",
        "unit": unit,
        "amount": minutes,
        "minutes": minutes,
        "count": count,
    }


# --- Candidate generation ---------------------------------------------------


def _subject_mode(kinds):
    if kinds and kinds <= READING_KINDS:
        return "count"
    if kinds == {"boardgame"}:
        return "count"
    return "timed"


def _generate_subjects(periods, period_buckets, enriched):
    """Aggregate every dimension per period, keeping contributor detail."""
    memberships = _memberships()
    # subject_id -> per-period aggregates (list aligned with periods)
    subjects = {}

    def record(subject_id, dimension, scope_kind, label, period_index, contributor, amounts):
        series = subjects.setdefault(
            subject_id,
            {
                "dimension": dimension,
                "scope_kind": scope_kind,
                "label": label,
                "periods": [None] * len(periods),
                "kinds": set(),
            },
        )
        agg = series["periods"][period_index]
        if agg is None:
            agg = {
                "minutes": 0.0,
                "count": 0.0,
                "units": 0.0,
                "contributors": {},
                "kinds": set(),
            }
            series["periods"][period_index] = agg
        agg["minutes"] += amounts["minutes"]
        agg["count"] += amounts["count"]
        agg["units"] += amounts["amount"] if amounts["mode"] == "count" else 0.0
        agg["kinds"].add(contributor["kind"])
        series["kinds"].add(contributor["kind"])
        contrib = agg["contributors"].setdefault(
            contributor["key"],
            {
                "key": contributor["key"],
                "kind": contributor["kind"],
                "title": contributor["title"],
                "minutes": 0.0,
                "count": 0.0,
                "units": 0.0,
            },
        )
        contrib["minutes"] += amounts["minutes"]
        contrib["count"] += amounts["count"]
        contrib["units"] += amounts["amount"] if amounts["mode"] == "count" else 0.0

    for period_index, bucket in enumerate(period_buckets):
        activities = []
        for activity in bucket["titles"].values():
            row = enriched.get(activity["key"]) or {}
            amounts = _activity_amount(activity, row)
            contributor = {
                "key": activity["key"],
                "kind": activity["kind"],
                "title": row.get("title") or activity.get("title") or activity["key"],
            }
            activities.append((activity, row, amounts, contributor))
            # The title itself is a subject.
            record(
                ("title", activity["kind"], _subject_key(contributor["title"]) or activity["key"]),
                "title",
                activity["kind"],
                contributor["title"],
                period_index,
                contributor,
                amounts,
            )
            for dimension, extract in memberships.items():
                seen_labels = {}
                for label in extract(row):
                    seen_labels[_subject_key(label)] = str(label).strip()
                for subject_key, label in seen_labels.items():
                    if not subject_key:
                        continue
                    record(
                        (dimension, activity["kind"], subject_key),
                        dimension,
                        activity["kind"],
                        label,
                        period_index,
                        contributor,
                        amounts,
                    )
                    record(
                        (dimension, None, subject_key),
                        dimension,
                        None,
                        label,
                        period_index,
                        contributor,
                        amounts,
                    )
        # Media-type and whole-period subjects.
        by_kind = defaultdict(lambda: {"minutes": 0.0, "count": 0.0, "units": 0.0})
        for _activity, _row, amounts, contributor in activities:
            kind_agg = by_kind[contributor["kind"]]
            kind_agg["minutes"] += amounts["minutes"]
            kind_agg["count"] += amounts["count"]
            kind_agg["units"] += amounts["amount"] if amounts["mode"] == "count" else 0.0
        for kind, kind_agg in by_kind.items():
            label = app_tags.media_type_readable(kind)
            record(
                ("media_type", kind, kind),
                "media_type",
                kind,
                label,
                period_index,
                {"key": f"media_type:{kind}", "kind": kind, "title": label},
                {
                    "mode": "count" if kind in READING_KINDS or kind == "boardgame" else "timed",
                    "minutes": kind_agg["minutes"],
                    "count": kind_agg["count"],
                    "amount": kind_agg["units"]
                    if kind in READING_KINDS or kind == "boardgame"
                    else kind_agg["minutes"],
                },
            )
            # Fix the pseudo-contributor amounts just recorded: aggregate the
            # kind's real contributors under the media-type subject instead.
            agg = subjects[("media_type", kind, kind)]["periods"][period_index]
            agg["contributors"] = {}
            for _activity, _row, amounts, contributor in activities:
                if contributor["kind"] != kind:
                    continue
                contrib = agg["contributors"].setdefault(
                    contributor["key"],
                    {
                        "key": contributor["key"],
                        "kind": contributor["kind"],
                        "title": contributor["title"],
                        "minutes": 0.0,
                        "count": 0.0,
                        "units": 0.0,
                    },
                )
                contrib["minutes"] += amounts["minutes"]
                contrib["count"] += amounts["count"]
                contrib["units"] += amounts["amount"] if amounts["mode"] == "count" else 0.0
        if activities:
            top = max(activities, key=lambda item: (item[2]["amount"], item[3]["title"]))
            total_timed = sum(item[2]["minutes"] for item in activities)
            record(
                ("diversity", None, "range"),
                "diversity",
                None,
                "",
                period_index,
                {"key": "diversity:range", "kind": top[3]["kind"], "title": top[3]["title"]},
                {
                    "mode": "count",
                    "minutes": total_timed,
                    "count": float(len(activities)),
                    "amount": float(len(activities)),
                },
            )
            agg = subjects[("diversity", None, "range")]["periods"][period_index]
            agg["contributors"] = {}
            for _activity, _row, amounts, contributor in activities:
                contrib = agg["contributors"].setdefault(
                    contributor["key"],
                    {
                        "key": contributor["key"],
                        "kind": contributor["kind"],
                        "title": contributor["title"],
                        "minutes": 0.0,
                        "count": 0.0,
                        "units": 0.0,
                    },
                )
                contrib["minutes"] += amounts["minutes"]
                contrib["count"] += amounts["count"]
                contrib["units"] += amounts["amount"] if amounts["mode"] == "count" else 0.0
            record(
                ("focus", None, "period"),
                "focus",
                None,
                top[3]["title"],
                period_index,
                top[3],
                top[2],
            )
    return subjects


def _relevant_totals(period_buckets, period_index, scope_kind, mode):
    bucket = period_buckets[period_index]
    if mode == "count":
        if scope_kind:
            return float(bucket["units_by_type"].get(scope_kind, 0.0))
        return float(sum(bucket["units_by_type"].values()))
    if scope_kind:
        return float(bucket["minutes_by_type"].get(scope_kind, 0.0))
    return float(sum(bucket["minutes_by_type"].values()))


def _to_equiv_hours(amount, mode, unit, config):
    if mode == "timed":
        return float(amount) / 60.0
    per_hour = config["count_units_per_equiv_hour"].get(unit, 10)
    return float(amount) / per_hour if per_hour else 0.0


def _score_candidate(candidate, periods, series_amounts, series_minutes, shares):
    config = TREND_CONFIG
    index = candidate["period_index"]
    elapsed = periods[index]["elapsed_days"]
    amount = candidate["amount"]
    mode = candidate["mode"]
    unit = candidate["unit"]
    others = [i for i in range(len(periods)) if i != index]
    other_rates = [
        series_amounts[i] / periods[i]["elapsed_days"] for i in others if periods[i]["elapsed_days"]
    ]
    median_rate = _median(other_rates) or 0.0
    baseline_amount = median_rate * elapsed
    hours = _to_equiv_hours(amount, mode, unit, config)
    baseline_hours = _to_equiv_hours(baseline_amount, mode, unit, config)
    excess = max(0.0, hours - baseline_hours)
    surprise = max(
        0.0,
        min(
            config["surprise_cap"],
            math.log2((hours + config["smoothing_hours"]) / (baseline_hours + config["smoothing_hours"])),
        ),
    )
    base_score = excess * surprise

    share = shares[index]
    other_shares = [shares[i] for i in others if shares[i] is not None]
    baseline_share = _median(other_shares)
    if share is not None and baseline_share is not None and share > baseline_share:
        share_deviation = _clamp01((share - baseline_share) / max(1.0 - baseline_share, 0.05))
        share_surprise = min(
            config["surprise_cap"],
            math.log2((share + 0.02) / (baseline_share + 0.02)),
        )
        share_score = hours * share_deviation * max(0.0, share_surprise)
    else:
        share_deviation = 0.0
        share_score = 0.0

    total_range = sum(series_amounts)
    temporal = (amount / total_range) if total_range > 0 else 0.0

    contributors = candidate["contributors"]
    weights = {
        contrib["key"]: (contrib["units"] if mode == "count" else contrib["minutes"])
        for contrib in contributors
    }
    weight_total = sum(weights.values())
    if weight_total > 0 and len(weights) > 1:
        shares_w = [value / weight_total for value in weights.values()]
        effective = 1.0 / sum(value * value for value in shares_w)
        breadth = _clamp01((math.sqrt(effective) - 1.0) / (math.sqrt(8) - 1.0))
    else:
        breadth = 0.0

    # The dominant kind's own deviation from its median period.
    kind_series = candidate["_kind_series"]
    kind_rate = kind_series[index] / elapsed if elapsed else 0.0
    other_kind_rates = [
        kind_series[i] / periods[i]["elapsed_days"] for i in others if periods[i]["elapsed_days"]
    ]
    median_kind_rate = _median(other_kind_rates) or 0.0
    if median_kind_rate > 0 and kind_rate > median_kind_rate:
        media_type_deviation = _clamp01(
            math.log2((kind_rate + 1e-9) / (median_kind_rate + 1e-9)) / 3.0
        )
    elif median_kind_rate == 0 and kind_series[index] > 0:
        media_type_deviation = 1.0
    else:
        media_type_deviation = 0.0

    relevant_total = candidate["_relevant_total"]
    concentration = _clamp01(amount / relevant_total) if relevant_total > 0 else 0.0
    cross_media = _clamp01((len(candidate["media_types"]) - 1) / 2.0)
    specificity = SPECIFICITY_BY_DIMENSION.get(candidate["dimension"], 0.5)

    modifiers = {
        "concentration": concentration,
        "temporal_concentration": _clamp01(temporal),
        "media_type_deviation": media_type_deviation,
        "share_deviation": share_deviation,
        "breadth": breadth,
        "cross_media_breadth": cross_media,
        "specificity": specificity,
    }
    activity_confidence = _clamp01(hours / 4.0)
    if mode == "count":
        floor = config["min_count"].get(unit, 2)
        activity_confidence = max(activity_confidence, _clamp01(amount / (floor * 4)))
    comparison_factor = 1.0 if len(others) >= 3 else 0.85 if len(others) == 2 else 0.7 if len(others) == 1 else 0.55  # noqa: PLR2004
    coverage = candidate["_coverage"]
    confidence = _clamp01(
        activity_confidence * (0.65 + 0.35 * coverage) * comparison_factor
    )
    if hours > 0:
        confidence = max(confidence, 0.05)

    weights_config = config["weights"]
    multiplier = 1.0 + sum(weights_config[name] * modifiers[name] for name in weights_config)
    score = max(base_score, share_score) * multiplier * confidence

    candidate.update(
        {
            "score": round(score, 4),
            "base_score": round(base_score, 4),
            "share_score": round(share_score, 4),
            "confidence": round(confidence, 4),
            "modifiers": {name: round(value, 4) for name, value in modifiers.items()},
            "baseline_amount": baseline_amount,
            "baseline_share": baseline_share,
            "share": share,
            "excess_equiv_hours": excess,
            "surprise": surprise,
        }
    )
    return candidate


def _below_materiality(candidate, config):
    if candidate["mode"] == "timed":
        return candidate["minutes"] < config["min_timed_minutes"]
    floor = config["min_count"].get(candidate["unit"])
    return floor is not None and candidate["amount"] < floor


def _candidate_gates(candidate, config):
    """Return a rejection reason, or None when the candidate is eligible."""
    if candidate["mode"] == "timed":
        if candidate["minutes"] < config["min_timed_minutes"]:
            return "insufficient_activity"
    else:
        floor = config["min_count"].get(candidate["unit"])
        if floor is not None and candidate["amount"] < floor:
            return "insufficient_activity"
    if candidate["score"] < config["min_score"]:
        return "below_minimum_score"
    if candidate["_coverage"] < config["min_metadata_coverage"] and candidate["dimension"] not in {"title", "media_type", "diversity", "focus"} and len(candidate["contributors"]) < 2:  # noqa: PLR2004
        return "insufficient_metadata"
    return None


def _agg_amount(agg, dimension, mode):
    if agg is None:
        return 0.0
    if dimension == "diversity":
        return float(len(agg["contributors"]))
    if mode == "count":
        return float(agg["units"])
    return float(agg["minutes"])


def _dimension_coverage(period_buckets, enriched):
    """Per period/dimension/scope, the share of activity carrying the dimension.

    Returns ``{(period_index, dimension, scope_kind): (timed_frac, count_frac)}``
    computed in one pass over the period buckets. Title and media-type
    subjects do not use it (their coverage is always full).
    """
    memberships = _memberships()
    # (period, dimension, scope) -> [covered_minutes, total_minutes, covered_units, total_units]
    totals = {}
    for period_index, bucket in enumerate(period_buckets):
        for activity in bucket["titles"].values():
            row = enriched.get(activity["key"]) or {}
            amounts = _activity_amount(activity, row)
            for dimension, extract in memberships.items():
                has = bool(extract(row))
                for scope_kind in (activity["kind"], None):
                    key = (period_index, dimension, scope_kind)
                    cell = totals.setdefault(key, [0.0, 0.0, 0.0, 0.0])
                    cell[1] += amounts["minutes"]
                    cell[3] += amounts["amount"] if amounts["mode"] == "count" else 0.0
                    if has:
                        cell[0] += amounts["minutes"]
                        cell[2] += amounts["amount"] if amounts["mode"] == "count" else 0.0
    return {
        key: (
            (cell[0] / cell[1]) if cell[1] > 0 else 0.0,
            (cell[2] / cell[3]) if cell[3] > 0 else 0.0,
        )
        for key, cell in totals.items()
    }


def _build_candidates(periods, period_buckets, subjects, enriched):
    config = TREND_CONFIG
    coverage_table = _dimension_coverage(period_buckets, enriched)
    candidates_by_period = [[] for _periods in periods]

    # Per-kind timed/count series for media-type deviation.
    kind_series_cache = {}

    def kind_series(kind, mode):
        cache_key = (kind, mode)
        if cache_key not in kind_series_cache:
            series = []
            for bucket in period_buckets:
                if mode == "count":
                    series.append(float(bucket["units_by_type"].get(kind, 0.0)))
                else:
                    series.append(float(bucket["minutes_by_type"].get(kind, 0.0)))
            kind_series_cache[cache_key] = series
        return kind_series_cache[cache_key]

    for subject_id, subject in subjects.items():
        dimension, scope_kind, subject_key_name = subject_id
        kinds = subject["kinds"]
        mode = _subject_mode(kinds)
        if dimension == "media_type":
            mode = "count" if scope_kind in READING_KINDS or scope_kind == "boardgame" else "timed"
        if scope_kind is None and dimension not in {"diversity", "focus"} and len(kinds) < 2:  # noqa: PLR2004
            continue  # cross-kind subjects need at least two kinds
        if dimension == "diversity":
            mode = "count"

        series_amounts = [
            _agg_amount(agg, dimension, mode) for agg in subject["periods"]
        ]
        shares = []
        relevant_series = []
        for index in range(len(periods)):
            relevant = _relevant_totals(period_buckets, index, scope_kind, mode)
            if dimension == "genre" and mode == "count" and scope_kind in READING_KINDS:
                relevant = float(period_buckets[index]["units_by_type"].get(scope_kind, 0.0))
            relevant_series.append(relevant)
            # Focus/diversity subjects are measured by concentration and
            # breadth, not by share of a wider denominator.
            if dimension in {"focus", "diversity"}:
                shares.append(None)
            else:
                shares.append((series_amounts[index] / relevant) if relevant > 0 else None)

        for index, agg in enumerate(subject["periods"]):
            if agg is None:
                continue
            amount = series_amounts[index]
            if amount <= 0:
                continue
            if dimension == "diversity":
                # Diversity is measured in distinct titles; its unit never
                # enters the count-unit conversion tables.
                unit = "titles"
            elif mode == "count":
                unit = COUNT_UNIT_BY_KIND.get(scope_kind, "units")
                if scope_kind is None:
                    # Cross-kind subjects carry no single unit; a focus
                    # subject over one kind keeps that kind's unit so its
                    # hour-equivalent conversion matches the title's.
                    kinds_here = agg["kinds"]
                    unit = (
                        COUNT_UNIT_BY_KIND.get(sorted(kinds_here)[0], "units")
                        if len(kinds_here) == 1
                        else "units"
                    )
            else:
                unit = "plays"
            contributors = list(agg["contributors"].values())
            if len(contributors) > 1:
                contributors.sort(
                    key=lambda contrib: (
                        -(contrib["units"] if mode == "count" else contrib["minutes"]),
                        contrib["title"].casefold(),
                        contrib["key"],
                    )
                )
            candidate = {
                "period_index": index,
                "dimension": dimension,
                "scope_kind": scope_kind,
                "subject_key": subject_key_name,
                "subject_label": subject["label"],
                "mode": mode,
                "unit": unit,
                "amount": amount,
                "minutes": float(agg["minutes"]),
                "count": float(agg["count"]),
                "media_types": sorted(agg["kinds"]),
                "primary_kind": sorted(agg["kinds"])[0] if agg["kinds"] else scope_kind,
                "contributors": contributors,
                "_kind_series": kind_series(scope_kind or sorted(agg["kinds"])[0], mode)
                if agg["kinds"]
                else [0.0] * len(periods),
                "_relevant_total": relevant_series[index],
                "_coverage": (
                    coverage_table.get(
                        (index, dimension, scope_kind), (1.0, 1.0)
                    )[1 if mode == "count" else 0]
                ),
                "_series_amounts": series_amounts,
                "_shares": shares,
            }
            if dimension == "media_type":
                candidate["primary_kind"] = scope_kind
                candidate["_kind_series"] = kind_series(scope_kind, mode)
            candidates_by_period[index].append(candidate)

    scored = []
    for period_candidates in candidates_by_period:
        kept = []
        for candidate in period_candidates:
            series = candidate["_series_amounts"]
            if _below_materiality(candidate, config):
                candidate.update(
                    {
                        "score": 0,
                        "base_score": 0,
                        "share_score": 0,
                        "confidence": 0,
                        "modifiers": {},
                        "baseline_amount": 0.0,
                        "baseline_share": None,
                        "share": None,
                        "excess_equiv_hours": 0,
                        "surprise": 0,
                        "rejection": "insufficient_activity",
                    }
                )
                kept.append(candidate)
                continue
            _score_candidate(candidate, periods, series, [], candidate["_shares"])
            reason = _candidate_gates(candidate, config)
            candidate["rejection"] = reason
            kept.append(candidate)
        kept.sort(
            key=lambda cand: (
                -cand["score"],
                cand["dimension"],
                cand["subject_key"],
                str(cand["scope_kind"]),
            )
        )
        scored.append(kept)
    return scored


# --- Selection ---------------------------------------------------------------


def _contributor_weights(candidate):
    cached = candidate.get("_weights")
    if cached is not None:
        return cached
    mode = candidate["mode"]
    weights = {}
    for contrib in candidate["contributors"]:
        weights[contrib["key"]] = float(
            contrib["units"] if mode == "count" else contrib["minutes"]
        )
    total = sum(weights.values())
    if total > 0:
        weights = {key: value / total for key, value in weights.items()}
    candidate["_weights"] = weights
    return weights


def _overlap(left, right):
    left_w = _contributor_weights(left)
    right_w = _contributor_weights(right)
    return sum(
        min(left_w.get(key, 0.0), right_w.get(key, 0.0))
        for key in left_w.keys() & right_w.keys()
    )


def _representative_options(candidate, enriched):
    cached = candidate.get("_rep_options")
    if cached is not None:
        return cached
    options = []
    for contrib in candidate["contributors"]:
        row = enriched.get(contrib["key"]) or {}
        options.append(
            {
                "key": contrib["key"],
                "kind": contrib["kind"],
                "title": row.get("title") or contrib["title"],
                "image": row.get("image") or "",
                "landscape": row.get("landscape") or "",
                "href": row.get("href") or "",
                "artItemId": row.get("artItemId"),
                "minutes": contrib["minutes"],
                "count": contrib["count"],
                "unit": _contributor_unit(contrib["kind"]),
                "dedup_key": row.get("href") or row.get("image") or contrib["key"],
            }
        )
    options.sort(
        key=lambda option: (
            -(1 if (option["image"] or option["href"]) else 0),
            -option["minutes"],
            option["title"].casefold(),
            option["key"],
        )
    )
    candidate["_rep_options"] = options
    return options


def _contributor_unit(kind):
    if kind in {"tv", "anime"}:
        return "episodes"
    return COUNT_UNIT_BY_KIND.get(kind, "plays")


def _choose_representative(candidate, enriched, used_dedup_keys):
    options = _representative_options(candidate, enriched)
    for option in options:
        if option["dedup_key"] not in used_dedup_keys:
            return option, False
    return (options[0] if options else None), bool(options)


def _adjusted_score(candidate, assigned, enriched, used_dedup_keys):
    config = TREND_CONFIG
    representative, is_repeat = _choose_representative(candidate, enriched, used_dedup_keys)
    factor = 1.0
    if is_repeat:
        factor *= config["penalty_representative_repeat"]
    subject_ids = {item["_subject_id"] for item in assigned}
    if candidate["_subject_id"] in subject_ids:
        factor *= config["penalty_subject_repeat"]
    for other in assigned:
        overlap = _overlap(candidate, other)
        if overlap >= config["overlap_high"]:
            factor *= config["penalty_overlap_high"]
            break
        if overlap >= config["overlap_mid"]:
            factor *= config["penalty_overlap_mid"]
            break
    families = {
        (item["family"], item["dimension"], item["primary_kind"]) for item in assigned
    }
    if (candidate["family"], candidate["dimension"], candidate["primary_kind"]) in families:
        factor *= 0.9
    return candidate["score"] * factor, representative


def _classify_family(candidate, periods, series_amounts):
    index = candidate["period_index"]
    previous = series_amounts[:index]
    gap = 0
    for amount in reversed(previous):
        if amount > 0:
            break
        gap += 1
    has_prior = any(amount > 0 for amount in previous)
    candidate["_has_prior"] = has_prior
    candidate["_first_in_range"] = not has_prior and index > 0
    candidate["_returning"] = has_prior and gap >= 1
    candidate["_inactive_days"] = sum(
        periods[i]["elapsed_days"] for i in range(index - gap, index)
    ) if gap else 0
    rates = [
        series_amounts[i] / periods[i]["elapsed_days"] if periods[i]["elapsed_days"] else 0.0
        for i in range(len(periods))
    ]
    candidate["_is_record"] = (
        len(periods) >= 2  # noqa: PLR2004
        and rates[index] > 0
        and all(rates[index] >= rate for i, rate in enumerate(rates) if i != index)
        and any(rate < rates[index] for i, rate in enumerate(rates) if i != index)
    )
    dimension = candidate["dimension"]
    if dimension == "diversity":
        family = "diversity"
    elif dimension == "focus":
        family = "focus"
    elif dimension == "media_type":
        family = "media_type_surge"
    elif len(candidate["media_types"]) >= 2:  # noqa: PLR2004  # noqa: PLR2004
        family = "cross_media"
    elif candidate["_returning"] and dimension == "title":
        family = "returning_title"
    elif candidate["_returning"]:
        family = "returning_interest"
    elif candidate["_is_record"] and dimension == "title":
        family = "personal_record"
    elif dimension == "title":
        family = "title_binge"
    elif candidate["_is_record"]:
        family = "personal_record"
    else:
        family = "interest_surge"
    candidate["family"] = family
    candidate["_subject_id"] = (
        candidate["dimension"],
        candidate["scope_kind"],
        candidate["subject_key"],
    )


def _select_observations(periods, candidates_by_period, enriched):
    """Assign one candidate per period, strongest claims first.

    Each round takes the best adjusted (period, candidate) edge over the
    still-unassigned periods, so a title goes to the period where it has the
    strongest claim instead of the earliest period that wants it. Repeat
    artwork, repeated subjects and contributor overlap are penalized, never
    forbidden: a repeat stays available as a fallback.
    """
    config = TREND_CONFIG
    eligible = []
    for period_candidates in candidates_by_period:
        pool = [
            candidate
            for candidate in period_candidates
            if not candidate.get("rejection")
        ][: config["selection_candidates_per_period"]]
        eligible.append(pool)

    assigned = {}
    remaining = set(range(len(periods)))
    used_dedup_keys = set()
    while remaining:
        best = None
        for index in sorted(remaining):
            for candidate in eligible[index]:
                adjusted, representative = _adjusted_score(
                    candidate,
                    list(assigned.values()),
                    enriched,
                    used_dedup_keys,
                )
                # Highest adjusted score wins; ties break deterministically
                # toward the earlier period, then the alphabetically first
                # dimension/subject.
                key = (adjusted, candidate["score"])
                tiebreak = (index, candidate["dimension"], candidate["subject_key"])
                if (
                    best is None
                    or key > best[0]
                    or (key == best[0] and tiebreak < best[5])
                ):
                    best = (key, index, candidate, representative, adjusted, tiebreak)
        if best is None:
            break
        _key, index, candidate, representative, adjusted, _tiebreak = best
        candidate = dict(candidate)
        candidate["_representative"] = representative
        candidate["_adjusted_score"] = adjusted
        candidate["_selection_note"] = (
            "repeated representative artwork (fallback)"
            if representative and representative["dedup_key"] in used_dedup_keys
            else "selected"
        )
        assigned[index] = candidate
        remaining.discard(index)
        if representative:
            used_dedup_keys.add(representative["dedup_key"])
    return assigned


# --- Headline / subtitle templates ------------------------------------------


def _period_unit_words(granularity):
    return {
        "month": (gettext("Month"), gettext("month")),
        "week": (gettext("Week"), gettext("week")),
        "day": (gettext("Day"), gettext("day")),
        "year": (gettext("Year"), gettext("year")),
    }.get(granularity, (gettext("Month"), gettext("month")))


def _format_count_phrase(count, unit):
    count = round(count or 0)
    if unit == "episodes":
        return ngettext("%(count)s episode", "%(count)s episodes", count) % {"count": count}
    if unit == "pages":
        return ngettext("%(count)s page", "%(count)s pages", count) % {"count": count}
    if unit == "chapters":
        return ngettext("%(count)s chapter", "%(count)s chapters", count) % {"count": count}
    if unit == "issues":
        return ngettext("%(count)s issue", "%(count)s issues", count) % {"count": count}
    if unit == "plays":
        return ngettext("%(count)s play", "%(count)s plays", count) % {"count": count}
    return ngettext("%(count)s unit", "%(count)s units", count) % {"count": count}


def _format_inactive_phrase(days):
    days = round(days or 0)
    if days >= 28:  # noqa: PLR2004 - about a month
        months = max(1, round(days / 30.4375))
        return ngettext("%(count)s month", "%(count)s months", months) % {"count": months}
    if days >= 7:  # noqa: PLR2004
        weeks = max(1, round(days / 7))
        return ngettext("%(count)s week", "%(count)s weeks", weeks) % {"count": weeks}
    return ngettext("%(count)s day", "%(count)s days", days) % {"count": days}


def _join_names(names):
    names = [name for name in names if name]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:  # noqa: PLR2004
        return gettext("%(first)s and %(second)s") % {"first": names[0], "second": names[1]}
    return gettext("%(pairs)s, and %(last)s") % {
        "pairs": ", ".join(names[:-1]),
        "last": names[-1],
    }


def _format_multiple(value):
    if value is None:
        return ""
    return f"{float(value):.1f}".rstrip("0").rstrip(".")


def _editorial_label(candidate):
    """Subject wording safe to drop into an editorial headline."""
    label = candidate["subject_label"]
    if candidate["dimension"] in {"provider_keyword", "game_theme"} and (
        not label
        or len(label) > _MAX_EDITORIAL_LABEL
        or _NEUTRAL_LABEL_RE.search(label)
    ):
        return None
    return label


def _choose_templates(candidate):
    dimension = candidate["dimension"]
    share = candidate.get("share") or 0.0
    record = candidate.get("_is_record")
    returning = candidate.get("_returning")
    first = candidate.get("_first_in_range")
    multiple = candidate.get("_multiple")
    editorial = _editorial_label(candidate)
    contributors = candidate["contributors"]
    meaningful = [
        contrib
        for contrib in contributors
        if candidate["_relevant_total"] <= 0
        or (contrib["minutes"] / max(candidate["minutes"], 1)) >= TREND_CONFIG["meaningful_contributor_share"]
    ]

    if candidate["dimension"] == "diversity":
        headline_template = "diversity"
    elif editorial is None:
        headline_template = "neutral"
    elif returning:
        headline_template = "returning"
    elif record and (share >= TREND_CONFIG["record_share"] or candidate["mode"] == "count"):
        headline_template = "record"
    elif share >= TREND_CONFIG["takeover_share"]:
        headline_template = "takes_over"
    elif first and dimension == "title":
        headline_template = "discovering"
    elif first:
        headline_template = "exploring"
    elif candidate["modifiers"]["share_deviation"] >= TREND_CONFIG["share_shift_deviation"]:
        headline_template = "shift"
    else:
        headline_template = "month_for"

    if returning and candidate["_inactive_days"] > 0:
        subtitle_template = "returning"
    elif len(meaningful) >= TREND_CONFIG["meaningful_contributors"] and dimension != "title":
        subtitle_template = "led_by"
    elif record and candidate["_is_record"]:
        subtitle_template = "record"
    elif dimension == "title" and candidate["count"] >= 2 and candidate["mode"] == "timed":  # noqa: PLR2004
        subtitle_template = "title_count"
    elif len(candidate["media_types"]) >= 2:  # noqa: PLR2004  # noqa: PLR2004
        subtitle_template = "cross_media"
    elif (
        candidate["modifiers"]["share_deviation"] >= TREND_CONFIG["preference_shift_deviation"]
        and candidate.get("baseline_share") is not None
        and share is not None
    ):
        subtitle_template = "preference_shift"
    elif multiple is not None and multiple >= TREND_CONFIG["surge_multiple"]:
        subtitle_template = "surge_multiple"
    elif len(meaningful) >= TREND_CONFIG["meaningful_contributors"]:
        subtitle_template = "led_by"
    elif dimension in {"genre", "provider_keyword", "game_theme", "tag", "decade"}:
        subtitle_template = "concentration"
    elif dimension == "diversity":
        subtitle_template = "diversity"
    elif candidate["mode"] == "count":
        subtitle_template = "count_amount"
    else:
        subtitle_template = "duration_with"
    return headline_template, subtitle_template


def _template_variables(candidate, period, periods):
    top_titles = [
        contrib["title"] for contrib in candidate["contributors"][:3] if contrib["title"]
    ]
    return {
        "periodLabel": period_label(period, periods),
        "periodUnit": _period_unit_words(period["granularity"])[1],
        "periodUnitTitle": _period_unit_words(period["granularity"])[0],
        "subject": candidate["subject_label"],
        "durationMinutes": candidate["minutes"],
        "count": candidate["count"],
        "unit": candidate["unit"],
        "sharePct": (
            round(candidate["share"] * 100) if candidate.get("share") is not None else None
        ),
        "baselineSharePct": (
            round(candidate["baseline_share"] * 100)
            if candidate.get("baseline_share") is not None
            else None
        ),
        "multiple": candidate.get("_multiple"),
        "titleCount": len(candidate["contributors"]),
        "mediaTypeCount": len(candidate["media_types"]),
        "mediaTypes": candidate["media_types"],
        "mediaTypeLabel": _media_scope_label(candidate),
        "contributors": top_titles,
        "inactiveDays": candidate.get("_inactive_days") or 0,
    }


def _media_scope_label(candidate):
    kinds = candidate["media_types"]
    if candidate["dimension"] == "media_type" and candidate.get("scope_kind"):
        return app_tags.media_type_readable(candidate["scope_kind"])
    if len(kinds) == 1:
        return app_tags.media_type_readable(kinds[0])
    return gettext("media")


def format_observation_text(observation, duration_format="hours_minutes"):
    """Fill headline/subtitle (and the period label) from stored evidence."""
    variables = observation.get("variables") or {}
    period_label_text = variables.get("periodLabel") or observation.get("periodId") or ""
    headline_template = observation.get("headlineTemplate") or "month_for"
    subtitle_template = observation.get("subtitleTemplate") or "duration_with"
    subject = variables.get("subject") or ""
    period_unit = variables.get("periodUnit") or "month"
    minutes = float(variables.get("durationMinutes") or 0)
    if minutes > 0:
        duration = _format_hours_minutes(minutes, duration_format)
    else:
        duration = _format_count_phrase(variables.get("count") or 0, variables.get("unit") or "plays")
    count_phrase = _format_count_phrase(variables.get("count") or 0, variables.get("unit") or "plays")
    multiple = _format_multiple(variables.get("multiple"))
    contributors = _join_names(variables.get("contributors") or [])
    inactive = _format_inactive_phrase(variables.get("inactiveDays") or 0)
    share_pct = variables.get("sharePct")
    baseline_share_pct = variables.get("baselineSharePct")
    media_label = variables.get("mediaTypeLabel") or gettext("media")
    title_count = int(variables.get("titleCount") or 0)
    media_type_count = int(variables.get("mediaTypeCount") or 0)

    if observation.get("empty"):
        observation["headline"] = (
            f"{period_label_text}: {gettext('Nothing tracked')}"
            if period_label_text
            else gettext("Nothing tracked")
        )
        observation["subtitle"] = gettext("No activity was recorded in this period.")
        return observation

    # Headline copy is deliberately telegraphic: the UI fits it to one line
    # at hero size, so every saved word buys font size.
    headlines = {
        "month_for": gettext("%(period)s: A %(unit_title)s for %(subject)s"),
        "takes_over": gettext("%(period)s: %(subject)s Takes Over"),
        "shift": gettext("%(period)s: Shifting to %(subject)s"),
        "returning": gettext("%(period)s: Back to %(subject)s"),
        "discovering": gettext("%(period)s: Discovering %(subject)s"),
        "exploring": gettext("%(period)s: Exploring %(subject)s"),
        "record": gettext("%(period)s: New High for %(subject)s"),
        "diversity": gettext("%(period)s: A Little of Everything"),
        "neutral": gettext("%(period)s: A Shift in What You Watched"),
    }
    headline_format = headlines.get(headline_template, headlines["month_for"])
    # Templates without a %(subject)s slot simply ignore the extra values.
    observation["headline"] = headline_format % {
        "period": period_label_text,
        "unit_title": (variables.get("periodUnitTitle") or "Month"),
        "subject": subject,
    }

    titles_phrase = ngettext(
        "%(count)s distinct title",
        "%(count)s distinct titles",
        title_count,
    ) % {"count": title_count}
    # Subtitle copy stays under roughly two lines on a phone.
    subtitles = {
        "concentration": gettext(
            "You spent %(duration)s on %(subject)s, across %(titles)s."
        ),
        "surge_multiple": gettext(
            "You spent %(duration)s with %(subject)s — %(multiple)sx your usual %(unit)s."
        ),
        "preference_shift": gettext(
            "%(subject)s was %(share)s%% of your %(media)s activity, usually %(baseline)s%%."
        ),
        "led_by": gettext("You spent %(duration)s with %(subject)s, led by %(contributors)s."),
        "title_count": gettext(
            "%(count)s of %(subject)s — %(share)s%% of your %(media)s activity."
        ),
        "returning": gettext(
            "After %(inactive)s away, you returned for %(duration)s."
        ),
        "cross_media": gettext(
            "You spent %(duration)s with %(subject)s across %(media_count)s media types and %(titles)s."
        ),
        "record": gettext(
            "More time with %(subject)s this %(unit)s than any other %(unit)s in this range."
        ),
        "diversity": gettext(
            "%(count)s distinct titles this %(unit)s — a broad spread."
        ),
        "count_amount": gettext("You spent %(duration)s on %(subject)s."),
        "duration_with": None,
    }
    template = subtitles.get(subtitle_template)
    if template is not None:
        values = {
            "duration": duration,
            "subject": subject,
            "multiple": multiple,
            "unit": period_unit,
            "share": share_pct if share_pct is not None else 0,
            "baseline": baseline_share_pct if baseline_share_pct is not None else 0,
            "media": media_label,
            "contributors": contributors,
            "count": count_phrase,
            "inactive": inactive,
            "media_count": media_type_count,
            "titles": titles_phrase,
        }
        try:
            observation["subtitle"] = template % values
        except (KeyError, TypeError, ValueError):
            observation["subtitle"] = ""
    else:
        observation["subtitle"] = gettext("You spent %(duration)s with %(subject)s.") % {
            "duration": duration,
            "subject": subject,
        }
    return observation


# --- Publishing ---------------------------------------------------------------


def _public_contributor(contrib, enriched):
    row = enriched.get(contrib["key"]) or {}
    if not row.get("href") and row.get("_url_item"):
        row["href"] = app_tags.media_url(row["_url_item"])
    minutes = float(contrib["minutes"])
    if contrib["kind"] in READING_KINDS:
        count = round(contrib["units"])
        count_minutes = minutes
    elif contrib["kind"] == "boardgame":
        count = round(contrib["count"])
        count_minutes = minutes
    else:
        count = round(contrib["count"])
        count_minutes = minutes
    return {
        "key": contrib["key"],
        "kind": contrib["kind"],
        "typeLabel": app_tags.media_type_readable(contrib["kind"]),
        "title": row.get("title") or contrib["title"],
        "image": row.get("image") or "",
        "landscape": row.get("landscape") or "",
        "href": row.get("href") or "",
        "artItemId": row.get("artItemId"),
        "minutes": count_minutes,
        "count": count,
        "unit": _contributor_unit(contrib["kind"]),
    }


def _public_representative(representative):
    if not representative:
        return None
    return {
        "key": representative["key"],
        "kind": representative["kind"],
        "typeLabel": app_tags.media_type_readable(representative["kind"]),
        "title": representative["title"],
        "image": representative["image"],
        "landscape": representative.get("landscape") or "",
        "href": representative["href"],
        "artItemId": representative.get("artItemId"),
        "minutes": representative["minutes"],
        "count": round(representative["count"]),
        "unit": representative["unit"],
    }


def _publish_observation(candidate, period, periods, enriched, artwork_rows):
    config = TREND_CONFIG
    representative = candidate.get("_representative")
    if representative and not representative.get("href"):
        row = enriched.get(representative["key"]) or {}
        if row.get("_url_item"):
            representative = {
                **representative,
                "href": app_tags.media_url(row["_url_item"]),
            }
            candidate["_representative"] = representative
    contributors = [
        _public_contributor(contrib, enriched)
        for contrib in candidate["contributors"][: config["published_contributors"]]
    ]
    artwork_candidates = [
        {
            "key": row["key"],
            "kind": row["kind"],
            "title": row["title"],
            "image": row["image"],
            "landscape": row.get("landscape") or "",
            "href": row["href"],
            "artItemId": row.get("artItemId"),
        }
        for row in contributors
        if row["image"] or row["href"]
    ]
    for row in contributors:
        if row.get("artItemId"):
            artwork_rows.append((row, row["kind"]))
    # The representative's backdrop (landscape) resolves with the same
    # bounded attach pass as the contributors; the UI backdrop must come
    # from this, never from the poster's portrait crop.
    representative_row = _public_representative(candidate.get("_representative"))
    if representative_row and representative_row.get("artItemId"):
        artwork_rows.append((representative_row, representative_row["kind"]))
    baseline_amount = candidate.get("baseline_amount") or 0.0
    multiple = None
    if baseline_amount > 0 and candidate["amount"] > 0:
        multiple = candidate["amount"] / baseline_amount
    candidate["_multiple"] = multiple
    headline_template, subtitle_template = _choose_templates(candidate)
    variables = _template_variables(candidate, period, periods)
    variables["multiple"] = round(multiple, 3) if multiple is not None else None
    observation = {
        "periodId": period["id"],
        "periodIndex": period["index"],
        "granularity": period["granularity"],
        "start": period["start"].isoformat(),
        "end": period["end"].isoformat(),
        "elapsedDays": period["elapsed_days"],
        "periodLabel": variables["periodLabel"],
        "empty": False,
        "family": candidate["family"],
        "observationType": candidate["family"],
        "dimension": candidate["dimension"],
        "subjectKey": candidate["subject_key"],
        "subjectLabel": candidate["subject_label"],
        "score": candidate["score"],
        "confidence": candidate["confidence"],
        "modifiers": candidate["modifiers"],
        "amount": {
            "minutes": candidate["minutes"],
            "count": candidate["count"],
            "unit": candidate["unit"],
            "mode": candidate["mode"],
            "amount": candidate["amount"],
        },
        "baseline": {
            "medianAmount": baseline_amount,
            "baselineShare": candidate.get("baseline_share"),
            "share": candidate.get("share"),
            "multiple": round(multiple, 3) if multiple is not None else None,
            "excessEquivHours": candidate.get("excess_equiv_hours"),
            "previousAmount": None,
        },
        "mediaTypes": candidate["media_types"],
        "contributors": contributors,
        "representative": representative_row,
        "artworkCandidates": artwork_candidates,
        "headlineTemplate": headline_template,
        "subtitleTemplate": subtitle_template,
        "variables": variables,
        "headline": "",
        "subtitle": "",
    }
    format_observation_text(observation)
    return observation


def _empty_observation(period, periods):
    variables = {
        "periodLabel": period_label(period, periods),
        "periodUnit": _period_unit_words(period["granularity"])[1],
        "periodUnitTitle": _period_unit_words(period["granularity"])[0],
        "subject": "",
        "durationMinutes": 0,
        "count": 0,
        "unit": "plays",
        "sharePct": None,
        "baselineSharePct": None,
        "multiple": None,
        "titleCount": 0,
        "mediaTypeCount": 0,
        "mediaTypes": [],
        "mediaTypeLabel": gettext("media"),
        "contributors": [],
        "inactiveDays": 0,
    }
    observation = {
        "periodId": period["id"],
        "periodIndex": period["index"],
        "granularity": period["granularity"],
        "start": period["start"].isoformat(),
        "end": period["end"].isoformat(),
        "elapsedDays": period["elapsed_days"],
        "periodLabel": variables["periodLabel"],
        "empty": True,
        "family": "empty",
        "observationType": "empty",
        "dimension": "empty",
        "subjectKey": "",
        "subjectLabel": "",
        "score": 0,
        "confidence": 0,
        "modifiers": {},
        "amount": {"minutes": 0, "count": 0, "unit": "plays", "mode": "timed", "amount": 0},
        "baseline": {
            "medianAmount": 0,
            "baselineShare": None,
            "share": None,
            "multiple": None,
            "excessEquivHours": 0,
            "previousAmount": None,
        },
        "mediaTypes": [],
        "contributors": [],
        "representative": None,
        "artworkCandidates": [],
        "headlineTemplate": "empty",
        "subtitleTemplate": "empty",
        "variables": variables,
        "headline": "",
        "subtitle": "",
    }
    format_observation_text(observation)
    return observation


def build_media_story(user, collector, *, diagnostics=False, duration_format="hours_minutes"):
    """Build the published Media Story payload from a filled collector."""
    if collector is None or not collector.periods:
        return {"granularity": "month", "periods": [], "byScope": {}}
    periods = collector.periods
    period_buckets = collector.buckets
    enriched = _enrich_activities(user, period_buckets)
    subjects = _generate_subjects(periods, period_buckets, enriched)
    candidates_by_period = _build_candidates(periods, period_buckets, subjects, enriched)

    for period_candidates in candidates_by_period:
        for candidate in period_candidates:
            series = candidate.get("_series_amounts") or []
            _classify_family(candidate, periods, series)
            # Previous-period amount for the published evidence.
            index = candidate["period_index"]
            candidate["_previous_amount"] = (
                series[index - 1] if index > 0 and index - 1 < len(series) else None
            )
            baseline_amount = candidate.get("baseline_amount") or 0.0
            candidate["_multiple"] = (
                candidate["amount"] / baseline_amount if baseline_amount > 0 else None
            )

    kinds_present = [
        kind
        for kind in MEDIA_TYPE_HOURS_ORDER
        if any(
            bucket["minutes_by_type"].get(kind) or bucket["units_by_type"].get(kind)
            for bucket in period_buckets
        )
    ]

    def scope_candidates(scope):
        if scope == "all":
            return candidates_by_period
        return [
            [
                candidate
                for candidate in period_candidates
                if candidate["media_types"] == [scope]
            ]
            for period_candidates in candidates_by_period
        ]

    by_scope = {}
    artwork_rows = []
    for scope in ["all", *kinds_present]:
        assigned = _select_observations(periods, scope_candidates(scope), enriched)
        observations = []
        for period in periods:
            candidate = assigned.get(period["index"])
            if candidate is None:
                observations.append(_empty_observation(period, periods))
                continue
            observation = _publish_observation(
                candidate, period, periods, enriched, artwork_rows
            )
            observation["baseline"]["previousAmount"] = candidate.get("_previous_amount")
            format_observation_text(observation, duration_format)
            observations.append(observation)
        by_scope[scope] = observations

    # Backdrops for the bounded published rows, like Top Content's artwork.
    entries = [
        (row, {"item": {"id": row["artItemId"]}, "media_type": row["kind"]})
        for row, _kind in artwork_rows
        if row.get("artItemId")
    ]
    for batch in _batches(entries):
        attach_list_art([{"entries": [entry for _row, entry in batch]}])
    for row, entry in entries:
        if entry.get("landscape"):
            row["landscape"] = app_tags.image_url(entry["landscape"])
    # Artwork candidates were copied before the attach pass; sync their
    # backdrops from the contributor rows they came from.
    for observations in by_scope.values():
        for observation in observations:
            by_key = {row["key"]: row for row in observation.get("contributors") or []}
            for candidate_row in observation.get("artworkCandidates") or []:
                match = by_key.get(candidate_row["key"])
                if match:
                    candidate_row["landscape"] = match.get("landscape") or ""

    story = {
        "granularity": periods[0]["granularity"] if periods else "month",
        "periods": [
            {
                "id": period["id"],
                "granularity": period["granularity"],
                "start": period["start"].isoformat(),
                "end": period["end"].isoformat(),
                "elapsedDays": period["elapsed_days"],
                "label": period_label(period, periods),
            }
            for period in periods
        ],
        "byScope": by_scope,
    }
    if diagnostics:
        story["diagnostics"] = _diagnostics(candidates_by_period, by_scope)
    return story


def _diagnostics(candidates_by_period, by_scope):
    config = TREND_CONFIG
    periods_diag = []
    for index, period_candidates in enumerate(candidates_by_period):
        rows = [
            {
                "dimension": candidate["dimension"],
                "subject": candidate["subject_label"],
                "subjectKey": candidate["subject_key"],
                "family": candidate.get("family"),
                "score": candidate["score"],
                "adjustedScore": candidate.get("_adjusted_score"),
                "baseScore": candidate.get("base_score"),
                "shareScore": candidate.get("share_score"),
                "confidence": candidate["confidence"],
                "modifiers": candidate["modifiers"],
                "amount": candidate["amount"],
                "baselineAmount": candidate.get("baseline_amount"),
                "share": candidate.get("share"),
                "baselineShare": candidate.get("baseline_share"),
                "contributors": [
                    {"title": contrib["title"], "minutes": contrib["minutes"]}
                    for contrib in candidate["contributors"][:5]
                ],
                "rejection": candidate.get("rejection"),
                "selection": candidate.get("_selection_note"),
            }
            for candidate in period_candidates[
                : config["diagnostic_candidates_per_period"]
            ]
        ]
        periods_diag.append({"periodIndex": index, "candidates": rows})
    return {
        "periods": periods_diag,
        "selectedByScope": {
            scope: [
                {
                    "periodIndex": obs["periodIndex"],
                    "family": obs["family"],
                    "subject": obs["subjectLabel"],
                    "score": obs["score"],
                    "representative": (
                        obs["representative"]["title"] if obs.get("representative") else None
                    ),
                }
                for obs in observations
            ]
            for scope, observations in by_scope.items()
        },
    }


def refresh_media_story(data, user=None):
    """Re-localize story text and warm backdrops for a cached snapshot read."""
    if not isinstance(data, dict):
        return
    story = data.get("media_story") or {}
    if not story:
        return
    duration_format = getattr(user, "duration_format", "hours_minutes") if user else "hours_minutes"
    periods = []
    for raw in story.get("periods") or []:
        start = _as_date(raw.get("start"))
        if start:
            periods.append(
                {
                    "id": raw.get("id"),
                    "granularity": raw.get("granularity") or "month",
                    "start": start,
                    "end": _as_date(raw.get("end")) or start,
                    "elapsed_days": raw.get("elapsedDays") or 1,
                    "index": len(periods),
                }
            )
    rows = []
    for observations in (story.get("byScope") or {}).values():
        for observation in observations or []:
            variables = observation.setdefault("variables", {})
            match = next(
                (p for p in periods if p["id"] == observation.get("periodId")), None
            )
            if match is not None:
                variables["periodLabel"] = period_label(match, periods)
                observation["periodLabel"] = variables["periodLabel"]
            format_observation_text(observation, duration_format)
            representative = observation.get("representative") or {}
            if representative.get("artItemId"):
                rows.append(representative)
            rows.extend(
                contrib
                for contrib in observation.get("contributors") or []
                if contrib.get("artItemId")
            )
    entries = [
        (row, {"item": {"id": row["artItemId"]}, "media_type": row.get("kind")})
        for row in rows
        if row.get("kind")
    ]
    for batch in _batches(entries):
        attach_list_art([{"entries": [entry for _row, entry in batch]}])
    for row, entry in entries:
        if entry.get("landscape"):
            row["landscape"] = app_tags.image_url(entry["landscape"])
    for observations in (story.get("byScope") or {}).values():
        for observation in observations or []:
            by_key = {row["key"]: row for row in observation.get("contributors") or []}
            for candidate_row in observation.get("artworkCandidates") or []:
                match = by_key.get(candidate_row["key"])
                if match:
                    candidate_row["landscape"] = match.get("landscape") or ""
