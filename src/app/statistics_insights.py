"""Per-media-type figures behind the Statistics insight sheets.

Built from an already cached statistics payload, so opening a sheet never
recomputes anything. The web page and the API send the same shape, and
``frontend/ui/statisticsInsights.mjs`` turns it into the sheet for whichever
media types are selected.
"""

from app import config
from app.models import MediaTypes, Status
from app.templatetags import app_tags

_RATE_KEYS = ("total", "per_year", "per_month", "per_day")


def _rate(metric):
    if not metric:
        return None
    return {
        "unit": metric.get("unit") or "",
        **{key: round(float(metric.get(key) or 0), 4) for key in _RATE_KEYS},
    }


def _rates(consumption):
    if not consumption or not consumption.get("has_data"):
        return None
    return {
        "primary": _rate(consumption.get("primary")),
        "secondary": _rate(consumption.get("secondary")),
    }


def _reading_length(consumption):
    return next(
        (
            bonus.get("value")
            for bonus in (consumption or {}).get("bonuses") or []
            if bonus.get("kind") == "length"
        ),
        None,
    )


# Games keep their own yearly hours chart, so they are not repeated here.
_YEARLY_PLAYS = ("tv", "anime", "movie", "video", "music", "podcast")
_READING = ("book", "comic", "manga")


def _chart_counts(chart):
    datasets = (chart or {}).get("datasets") or []
    if not datasets:
        return {}
    return {
        str(label): count
        for label, count in zip(chart.get("labels") or [], datasets[0].get("data") or [], strict=False)
        if count
    }


def _history(kind, consumption):
    """Return the figures only the retired Activity Overviews used to show."""
    if kind in _YEARLY_PLAYS:
        history = {"playsByYear": _chart_counts((consumption.get("charts") or {}).get("by_year"))}
        if kind == "podcast":
            history["longest"] = [
                {
                    "title": row.get("title") or "",
                    "show": row.get("show") or "",
                    "duration": row.get("formatted_duration") or "",
                }
                for row in (consumption.get("longest_episodes") or [])[:5]
            ]
        return history
    if kind in _READING:
        return {
            "finishedByYear": _chart_counts(
                (consumption.get("completion_charts") or {}).get("by_year")
            ),
            "finishedByLength": _chart_counts(consumption.get("completed_length_chart")),
            "listening": (consumption.get("listening") or {}).get("formatted") or "",
        }
    return {}


def build_insights(data, user):
    """Return the activity, rating and status figures for every media type."""
    scores = data.get("score_distribution") or {}
    statuses = data.get("status_distribution") or {}
    summary = data.get("summary_stats_by_type") or {}
    consumption = data.get("consumption_stats_by_type") or {}
    media_count = data.get("media_count") or {}
    score_sets = {row.get("label"): row for row in scores.get("datasets") or []}
    status_sets = statuses.get("datasets") or []
    status_types = list(statuses.get("labels") or [])

    types = {}
    for kind in MediaTypes.values:
        label = app_tags.media_type_readable(kind)
        plural = app_tags.media_type_readable_plural(kind)
        score = score_sets.get(label) or {}
        row = summary.get(kind) or {}
        counts = {}
        if label in status_types:
            index = status_types.index(label)
            counts = {
                dataset["label"]: dataset["data"][index]
                for dataset in status_sets
                if index < len(dataset.get("data") or [])
            }
        rates = _rates(consumption.get(kind))
        if not (row or rates or any(score.get("data") or []) or any(counts.values())):
            continue
        types[kind] = {
            "label": plural,
            "color": config.get_stats_color(kind),
            "minutes": row.get("total_minutes") or 0,
            "activeRuns": row.get("active_runs") or [],
            "total": sum(counts.values()) or media_count.get(kind, 0),
            "completed": counts.get(Status.COMPLETED.value, 0),
            "statuses": counts,
            "distribution": score.get("data") or [],
            "exactScores": score.get("exact_scores") or [],
            "scoreSum": score.get("score_sum", row.get("score_sum", 0)),
            "scoreCount": score.get("score_count", row.get("score_count", 0)),
            "rates": rates,
            **_history(kind, data.get(f"{kind}_consumption") or {}),
        }

    return {
        "types": types,
        "ratingLabels": scores.get("labels") or [],
        "scaleMax": scores.get("scale_max") or user.rating_scale_max,
        "statuses": [
            {"label": row.get("label"), "color": row.get("background_color")}
            for row in status_sets
        ],
        "rates": _rates(consumption.get("all")),
        "readingLength": _reading_length(consumption.get("all")),
        "durationFormat": user.duration_format,
        "streaks": data.get("streaks") or {},
    }
