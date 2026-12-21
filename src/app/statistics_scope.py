"""Server-side media-type scoping of the statistics payload.

The Statistics page loads one cached payload per range and scopes it in the
browser with the per-type buckets that payload already carries. The statistics
API surfaces expose the same payload; ``media_type`` projects it on the server
with those same buckets so a filtered reply never includes another type's
numbers. The source payload is never mutated.

Scoping is exact for buckets the payload stores per type (counts, score and
status charts, minutes, consumption sections, charts, highlights, rankings and
summary rows). Values the payload only stores as one cross-type aggregate are
rebuilt or re-aggregated by the caller from the same sources the page uses.
"""

from app.models import MediaTypes, Status
from app.stats_activity import get_level
from app.stats_utils import MEDIA_TYPE_HOURS_ORDER
from app.templatetags import app_tags

# Kept next to the parser so API error responses carry one canonical list.
STATISTICS_MEDIA_TYPES = list(MEDIA_TYPE_HOURS_ORDER)

_CHART_DATASETS = ("by_month", "by_weekday", "by_time_of_day")
_TOP_PLAYED_BUCKETS = {
    "boardgame_by_time": MediaTypes.BOARDGAME.value,
    "movie_by_repeat": MediaTypes.MOVIE.value,
}
_EMPTY_CHART = {"labels": [], "datasets": []}
_EMPTY_WEEK = [[0 for _hour in range(24)] for _weekday in range(7)]


class InvalidStatisticsMediaTypeError(ValueError):
    """The ``media_type`` query value is not one scoped statistics bucket."""

    def __init__(self):
        """Carry the API's detail and canonical valid-value list."""
        super().__init__("Invalid media_type")
        self.detail = "Invalid media_type"
        self.valid_values = list(STATISTICS_MEDIA_TYPES)


def resolve_statistics_media_type(raw):
    """Return one canonical statistics bucket, or None when unfiltered.

    The legacy endpoint and the overview both take a single value; a list is
    rejected rather than silently keeping one of its entries. Omitted means
    every type, regardless of the user's saved Statistics filter.
    """
    if raw is None:
        return None
    tokens = [token.strip() for token in str(raw).split(",") if token.strip()]
    if len(tokens) != 1 or tokens[0] not in STATISTICS_MEDIA_TYPES:
        raise InvalidStatisticsMediaTypeError
    return tokens[0]


def _media_type_label(media_type):
    return app_tags.media_type_readable(media_type)


def _filter_type_chart(chart, media_type, label):
    """Keep the selected column, including its type key, data and color."""
    chart = chart or {}
    kinds = chart.get("kinds")
    if kinds:
        columns = [index for index, kind in enumerate(kinds) if kind == media_type]
    else:
        # Legacy snapshots only stored display labels.
        names = {label, MediaTypes(media_type).label}
        columns = [index for index, value in enumerate(chart.get("labels") or []) if value in names]
    datasets = []
    for dataset in chart.get("datasets") or []:
        values = dataset.get("data") or []
        filtered = dict(dataset)
        filtered["data"] = [values[index] for index in columns if index < len(values)]
        colors = dataset.get("backgroundColor")
        if isinstance(colors, list):
            filtered["backgroundColor"] = [
                colors[index] for index in columns if index < len(colors)
            ]
        datasets.append(filtered)
    scoped = dict(chart)
    if kinds:
        scoped["kinds"] = [kinds[index] for index in columns]
    scoped["labels"] = [label for _column in columns]
    scoped["datasets"] = datasets
    return scoped


def _status_pie_chart(status_chart):
    """Rebuild the status pie from a filtered status chart's column totals."""
    labels = []
    values = []
    colors = []
    for dataset in status_chart.get("datasets") or []:
        total = int(dataset.get("total") or 0)
        if total <= 0:
            continue
        labels.append(dataset.get("label"))
        values.append(total)
        colors.append(dataset.get("background_color"))
    return {"labels": labels, "datasets": [{"data": values, "backgroundColor": colors}]}


def _scope_score_distribution(chart, media_type, label):
    """Keep one type's score dataset and recompute the combined average."""
    chart = chart or {}
    keys = {media_type, label, MediaTypes(media_type).label}
    datasets = [
        {**dataset, "label": label}
        for dataset in chart.get("datasets") or []
        if (dataset.get("kind") or dataset.get("label")) in keys
    ]
    score_sum = sum(float(dataset.get("score_sum") or 0) for dataset in datasets)
    total_scored = sum(int(dataset.get("score_count") or 0) for dataset in datasets)
    scoped = dict(chart)
    scoped["datasets"] = datasets
    scoped["total_scored"] = total_scored
    scoped["average_score"] = (
        round(score_sum / total_scored, 2) if total_scored else None
    )
    return scoped


def _status_counts(chart, label):
    """Return (completed, total) for one type from a filtered status chart."""
    if label not in (chart.get("labels") or []):
        return 0, None
    completed = 0
    total = 0
    for dataset in chart.get("datasets") or []:
        values = dataset.get("data") or []
        value = int(values[0] or 0) if values else 0
        total += value
        if dataset.get("label") == Status.COMPLETED.value:
            completed = value
    return completed, total


def _summary_row(
    data,
    media_type,
    label,
    status_chart,
    score_chart,
    media_count,
    minutes,
):
    """Return one type's summary row, rebuilding it when the cache omits it.

    The range aggregate only stores a row for types with elapsed activity, so
    a type that is tracked but has no timed plays in the range still needs its
    own completion and score totals.
    """
    existing = (data.get("summary_stats_by_type") or {}).get(media_type)
    if existing:
        return dict(existing)
    completed, status_total = _status_counts(status_chart, label)
    score_dataset = next(
        (dataset for dataset in score_chart.get("datasets") or [] if dataset.get("label") == label),
        {},
    )
    total = status_total if status_total is not None else media_count.get(media_type, 0)
    return {
        "completed": completed,
        "total": total,
        "total_minutes": float(minutes or 0),
        "average_score": score_chart.get("average_score"),
        "has_score": bool(score_chart.get("total_scored")),
        "most_active_day": None,
        "most_active_day_percentage": 0,
        "current_streak": 0,
        "current_streak_start": None,
        "current_streak_end": None,
        "longest_streak": 0,
        "longest_streak_start": None,
        "longest_streak_end": None,
        "latest_activity": None,
        "active_day_count": 0,
        "score_count": int(score_dataset.get("score_count") or 0),
        "score_sum": float(score_dataset.get("score_sum") or 0),
        "weekday_minutes": [0, 0, 0, 0, 0, 0, 0],
        "active_runs": [],
        "streak_live": False,
        "streak_end_day": None,
        "streak_range_end_day": None,
    }


def _scope_activity(activity, media_type, summary):
    """Rebuild the heatmap and its stats for one type's own activity."""
    activity = activity or {}
    weeks = []
    for week in activity.get("calendar_weeks") or []:
        days = []
        for day in week:
            by_type = day.get("by_type") or {}
            count = int(by_type.get(media_type) or 0)
            scoped_day = dict(day)
            scoped_day["count"] = count
            scoped_day["level"] = get_level(count)
            scoped_day["by_type"] = {media_type: count} if count else {}
            days.append(scoped_day)
        weeks.append(days)
    scoped = dict(activity)
    scoped["calendar_weeks"] = weeks
    scoped["stats"] = {
        "most_active_day": summary.get("most_active_day"),
        "most_active_day_percentage": summary.get("most_active_day_percentage", 0),
        "current_streak": summary.get("current_streak", 0),
        "longest_streak": summary.get("longest_streak", 0),
        "longest_streak_start": summary.get("longest_streak_start"),
        "longest_streak_end": summary.get("longest_streak_end"),
    }
    return scoped


def _scope_top_played(top_played, media_type):
    scoped = {}
    for key, entries in (top_played or {}).items():
        bucket_type = _TOP_PLAYED_BUCKETS.get(key, key)
        scoped[key] = entries if bucket_type == media_type else []
    return scoped


def _scope_rankings(rankings, media_type):
    """Keep the selected type's ranking rows and drop other types' buckets."""
    rankings = rankings or {}
    scoped = dict(rankings)
    for key in ("rated", "content"):
        by_type = rankings.get(key) or {}
        scoped[key] = {media_type: by_type[media_type]} if media_type in by_type else {}
    for field in ("interests", "ratingInterests"):
        scoped[field] = {
            dimension: {media_type: groups[media_type]}
            for dimension, groups in (rankings.get(field) or {}).items()
            if media_type in groups
        }
    for field in ("contributorRows", "ratingContributorRows"):
        scoped[field] = {
            key: row for key, row in (rankings.get(field) or {}).items()
            if row.get("kind") == media_type
        }
    totals = rankings.get("totals") or {}
    scoped["totals"] = {media_type: totals[media_type]} if media_type in totals else {}
    counts = rankings.get("counts") or {}
    scoped["counts"] = {media_type: counts[media_type]} if media_type in counts else {}
    type_labels = rankings.get("typeLabels") or {}
    scoped["typeLabels"] = (
        {media_type: type_labels[media_type]} if media_type in type_labels else {}
    )
    return scoped


def _scope_consumption_sections(data, media_type):
    sections = {}
    for bucket in MEDIA_TYPE_HOURS_ORDER:
        key = f"{bucket}_consumption"
        if key in data:
            sections[key] = data[key] if bucket == media_type else {}
    return sections


def _scope_daily_hours(chart, media_type, label):
    chart = chart or {}
    datasets = [
        dict(dataset)
        for dataset in chart.get("datasets") or []
        if (dataset.get("media_type") or dataset.get("label")) in (media_type, label)
    ]
    scoped = dict(chart)
    scoped["datasets"] = datasets
    return scoped


def _scope_streaks(streaks, media_type):
    """Keep one media type's streak rankings and overall streak."""
    if not isinstance(streaks, dict) or not streaks:
        return {}
    by_type = streaks.get("by_type") or {}
    type_entry = by_type.get(media_type)
    scoped = dict(streaks)
    if not type_entry:
        overall = dict(streaks.get("overall") or {})
        for key in (
            "current_streak",
            "longest_streak",
            "active_days",
        ):
            overall[key] = 0
        for key in (
            "current_streak_start",
            "current_streak_end",
            "longest_streak_start",
            "longest_streak_end",
            "latest_activity",
        ):
            overall[key] = None
        overall["runs"] = []
        scoped["overall"] = overall
        scoped["by_type"] = {}
        scoped["top_content"] = []
        return scoped
    group = type_entry.get("grouping") or ""
    rankings = type_entry.get("rankings") or {}
    default_rows = rankings.get(group) or []
    top_content = [
        row for row in streaks.get("top_content") or [] if row.get("kind") == media_type
    ]
    if not top_content and default_rows:
        top_content = [dict(default_rows[0], grouping=group)]
    scoped["overall"] = type_entry.get("streak") or {}
    scoped["by_type"] = {media_type: type_entry}
    scoped["top_content"] = top_content
    return scoped


def _scope_combined_charts(charts, media_type):
    scoped = {}
    for key in _CHART_DATASETS:
        by_type = (charts or {}).get(key) or {}
        chart = by_type.get(media_type) or dict(_EMPTY_CHART)
        scoped[key] = {"all": chart, media_type: chart}
    return scoped


def _scope_weekday_hours(charts, media_type):
    matrix = (charts or {}).get(media_type) or _EMPTY_WEEK
    return {"all": matrix, media_type: matrix}


def scope_statistics_data(data, media_type):
    """Return a copy of a statistics payload scoped to one media type.

    Every per-type bucket is reduced to ``media_type``; combined "all"
    entries become that type's values, and sections for other types are
    emptied. Unknown aggregate fields are preserved, because the payload is
    the contract the page already consumes.
    """
    label = _media_type_label(media_type)
    scoped = dict(data)
    media_count = dict(data.get("media_count") or {})
    count = int(media_count.get(media_type) or 0)
    filtered_count = {"total": count}
    if count:
        filtered_count[media_type] = count
    scoped["media_count"] = filtered_count

    status_chart = _filter_type_chart(data.get("status_distribution"), media_type, label)
    status_completed = 0
    for dataset in status_chart.get("datasets") or []:
        value = int((dataset.get("data") or [0])[0] or 0)
        dataset["total"] = value
        if dataset.get("label") == Status.COMPLETED.value:
            status_completed = value
    status_chart["total_completed"] = status_completed
    scoped["status_distribution"] = status_chart
    scoped["status_pie_chart_data"] = _status_pie_chart(status_chart)

    score_chart = _scope_score_distribution(data.get("score_distribution"), media_type, label)
    scoped["score_distribution"] = score_chart
    scoped["media_type_distribution"] = _filter_type_chart(
        data.get("media_type_distribution"), media_type, label
    )

    minutes = (data.get("minutes_per_media_type") or {}).get(media_type)
    scoped["minutes_per_media_type"] = (
        {media_type: minutes} if minutes is not None else {}
    )
    hours = (data.get("hours_per_media_type") or {}).get(media_type)
    scoped["hours_per_media_type"] = {media_type: hours} if hours is not None else {}

    summary = _summary_row(
        data,
        media_type,
        label,
        status_chart,
        score_chart,
        media_count,
        minutes,
    )
    scoped["summary_stats_by_type"] = {"all": dict(summary), media_type: summary}

    consumption = (data.get("consumption_stats_by_type") or {}).get(media_type)
    if consumption is None:
        consumption = {
            "primary": None,
            "secondary": None,
            "bonuses": [],
            "has_data": False,
        }
    scoped["consumption_stats_by_type"] = {
        "all": dict(consumption),
        media_type: consumption,
    }

    top_rated_by_type = data.get("top_rated_by_type") or {}
    top_rated = list(top_rated_by_type.get(media_type) or [])
    scoped["top_rated"] = top_rated
    scoped["top_rated_by_type"] = (
        {media_type: top_rated} if media_type in top_rated_by_type else {}
    )
    scoped["top_played"] = _scope_top_played(data.get("top_played"), media_type)
    scoped["rankings"] = _scope_rankings(data.get("rankings"), media_type)
    scoped["streaks"] = _scope_streaks(data.get("streaks"), media_type)

    scoped["activity_data"] = _scope_activity(
        data.get("activity_data"), media_type, summary
    )
    scoped["daily_hours_by_media_type"] = _scope_daily_hours(
        data.get("daily_hours_by_media_type"), media_type, label
    )
    scoped["weekday_hour_chart_data"] = _scope_weekday_hours(
        data.get("weekday_hour_chart_data"), media_type
    )
    scoped["combined_plays_charts"] = _scope_combined_charts(
        data.get("combined_plays_charts"), media_type
    )

    highlights_by_type = data.get("history_highlights_by_type") or {}
    if media_type in highlights_by_type:
        scoped["history_highlights"] = highlights_by_type[media_type]
        scoped["history_highlights_by_type"] = {
            media_type: highlights_by_type[media_type]
        }
    else:
        scoped["history_highlights"] = {}
        scoped["history_highlights_by_type"] = {}

    scoped.update(_scope_consumption_sections(data, media_type))
    for key in ("highlight_artwork", "highlight_genre_artwork"):
        if key in data:
            by_type = data.get(key) or {}
            scoped[key] = {media_type: by_type[media_type]} if media_type in by_type else {}

    # Re-aggregated by the caller from the same source the page uses.
    scoped["top_talent"] = {}
    return scoped
