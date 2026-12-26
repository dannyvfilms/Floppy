"""Portable text and CSV export of the Statistics page (#2316).

The export is fed by the same snapshot the page reads, walked generically, so a
statistic added to the snapshot later appears in the export without any change
here. Nothing in this module names an individual statistic. The only
per-key knowledge is the short ``PRESENTATION_KEYS`` list of layout and artwork
keys, each with its reason, and the shape rules in ``_normalize``.

``tests.test_statistics_export`` fails if a new leaf is dropped silently.
"""

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from django.utils import timezone
from django.utils.translation import gettext

from app import statistics_cache
from app.models import MediaTypes
from app.statistics_goal_cards import build_goal_cards
from app.statistics_insights import build_insights
from app.statistics_rankings import RANKING_LIMIT

# Keys that only draw the page. Everything else in the snapshot is exported.
PRESENTATION_KEYS = {
    "calendar_weeks": "heatmap cells; the same days are in daily_hours_by_media_type",
    "months": "heatmap column headers",
    "weekday_labels": "heatmap row headers",
    "highlight_artwork": "poster selection for cards",
    "statistics_building": "internal flag",
    "interestModes": "dropdown labels; the groups are exported under their own names",
    "typeLabels": "labels already used in every row",
    "available": "list of enabled media types",
    "tooltip": "hover text",
    "today_card": "release and personal anniversary cards are exported separately",
    "runs": "streak runs as internal day numbers; start and end dates are exported",
    "active_runs": "streak runs as internal day numbers",
    "activeRuns": "streak runs as internal day numbers",
    "streak_end_day": "internal day number",
    "streak_range_end_day": "internal day number",
    "moment_time": "epoch seconds; the card's date text is exported",
    "headlineTemplate": "copy scaffolding; the finished headline is exported",
    "subtitleTemplate": "copy scaffolding; the finished subtitle is exported",
    "cardTitleTemplate": "copy scaffolding; the finished card text is exported",
    "cardSubtitleTemplate": "copy scaffolding; the finished card text is exported",
    "variables": "inputs to the copy templates; the finished text is exported",
}
# Key names and suffixes that are identifiers, artwork, links or colours.
_NOISE = re.compile(
    r"(^|_)(id|ids|key|image|images|poster|backdrop|banner|cover|logo|artwork|"
    r"thumb|thumbnail|landscape|url|href|link|color|colour|icon|slug|source|entry)$|^(id|key|href|url)$|(Id|Ids|Key|Href|Url|Image|Color)$|"
    r"^(artItemId|background_color|border_color|backgroundColor|borderColor)$"
)
_URLISH_START = re.compile(r"^(https?:)?//")


def _urlish(value):
    """Report whether a string is a link or root-relative path, in linear time."""
    if _URLISH_START.match(value):
        return True
    return value.startswith("/") and len(value) > 1 and not value[1].isspace() and not any(
        ch.isspace() for ch in value
    ) and "/" in value[1:]
_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_UNITS = (
    ("minutes", "minutes"), ("hours", "hours"), ("percent", "percent"),
    ("days", "days"), ("streak", "days"), ("plays", "plays"), ("count", "count"),
    ("score", "score"), ("total", "count"),
)
_MEDIA_TYPES = set(MediaTypes.values)
# A chart names its points with display labels ("Movie", "TV Show"); map them back to types.
_MEDIA_LABELS = {str(label).lower(): value for value, label in MediaTypes.choices}
_SERIES_INLINE_MIN = 8
_SPARSE_SERIES_MIN = 31


@dataclass
class Scope:
    """One labelled set of figures: the whole period, or one calendar year."""

    label: str
    start: date | None
    end: date | None
    partial: bool = False
    data: dict = field(default_factory=dict)
    building: bool = False


@dataclass
class Export:
    """Everything one export contains, ready for either renderer."""

    user_label: str
    generated_at: datetime
    range_name: str
    timezone_name: str
    media_types: list
    scopes: list
    notes: list


def _humanize(key):
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(key)).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _is_chart(node):
    return (
        isinstance(node, dict)
        and isinstance(node.get("labels"), list)
        and isinstance(node.get("datasets"), list)
        and all(isinstance(d, dict) and "data" in d for d in node["datasets"])
    )


def _scalar(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, datetime):
        return timezone.localtime(value).isoformat() if timezone.is_aware(value) else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if hasattr(value, "value") and not isinstance(value, (str, int)):
        return value.value
    return value


def _is_scalar(value):
    return isinstance(value, (str, int, float, bool, date, datetime)) or (
        hasattr(value, "value") and not isinstance(value, (dict, list, tuple))
    )


def _excluded_type(path, wanted):
    """Report whether a path belongs to a media type the user filtered out."""
    if wanted is None:
        return False
    for segment in path:
        text = str(segment)
        if text == "all":
            return True
        head = text.split("_", 1)[0]
        if text in _MEDIA_TYPES and text not in wanted:
            return True
        if head in _MEDIA_TYPES and head not in wanted and text[len(head):].startswith("_"):
            return True
    return False


def _label_excluded(label, wanted):
    """Report whether a chart point or series is named for a filtered-out media type."""
    if wanted is None:
        return False
    text = str(label).strip().lower()
    kind = text if text in _MEDIA_TYPES else _MEDIA_LABELS.get(text)
    return kind is not None and kind not in wanted


def _normalize(node, path, wanted):
    """Clean a snapshot subtree into plain dicts and scalars; None means drop."""
    if node is None or _excluded_type(path, wanted):
        return None
    if _is_scalar(node):
        value = _scalar(node)
        if isinstance(value, str) and (not value.strip() or _urlish(value)):
            return None
        return value
    if _is_chart(node):
        series = {}
        for index, dataset in enumerate(node["datasets"]):
            name = str(dataset.get("label") or dataset.get("name") or gettext("Value"))
            if _label_excluded(name, wanted):
                continue
            # A long series (every day of a range) lists only the days with
            # activity; a short one (months, weekdays) keeps its zeros.
            sparse = len(node["labels"]) > _SPARSE_SERIES_MIN
            values = {
                str(label): _scalar(value)
                for label, value in zip(node["labels"], dataset["data"], strict=False)
                if not _label_excluded(label, wanted)
                and value is not None and not isinstance(value, (dict, list))
                and not (sparse and not value)
            }
            if values:
                series[name if name not in series else f"{name} {index + 1}"] = values
        return series or None
    if isinstance(node, dict):
        if node.get("has_data") is False:
            return None
        owner = node.get("media_type") or node.get("kind")
        if wanted is not None and owner in _MEDIA_TYPES and owner not in wanted:
            return None  # a row about a title of a type the user filtered out
        if node.get("empty") is True:
            return None  # a period with nothing in it (Media Story)
        node = {k: v for k, v in node.items() if k != "has_data"}
        if wanted is not None and path and path[-1] == "media_count" and isinstance(node.get("total"), (int, float)):
            # The all-media total would contradict the filtered view; total only what is kept.
            node["total"] = sum(
                v for k, v in node.items() if k in wanted and isinstance(v, (int, float))
            )
        out = {}
        for key, child in node.items():
            name = str(key)
            if name in PRESENTATION_KEYS or _NOISE.search(name):
                continue
            cleaned = _normalize(child, (*path, name), wanted)
            if cleaned not in (None, {}, [], ""):
                out[name] = cleaned
        return out or None
    if isinstance(node, (list, tuple)):
        if len(node) == len(_WEEKDAYS) and all(isinstance(r, (list, tuple)) for r in node):
            # The weekday by hour matrix: name the rows and columns.
            rows = {
                _WEEKDAYS[i]: {f"{h:02d}:00": _scalar(v) for h, v in enumerate(row) if v}
                for i, row in enumerate(node)
                if isinstance(row, (list, tuple))
            }
            return {k: v for k, v in rows.items() if v} or None
        items = []
        for child in node:
            cleaned = _normalize(child, path, wanted)
            if cleaned not in (None, {}, [], ""):
                items.append(cleaned)
        return items or None
    return _describe(node)


def _describe(obj):
    """Name a tracked title that a snapshot row holds as a model instance."""
    item = getattr(obj, "item", obj)
    title = getattr(item, "title", None)
    if not title:
        return None
    described = {"title": title, "media_type": getattr(item, "media_type", None)}
    for attribute in ("status", "score"):
        value = getattr(obj, attribute, None)
        if value not in (None, ""):
            described[attribute] = _scalar(value)
    return {k: v for k, v in described.items() if v is not None}


def _resolve_rankings(rankings):
    """Replace contributor keys with the contributing rows they point to."""
    if not isinstance(rankings, dict):
        return rankings
    out = dict(rankings)
    for groups, rows in (
        ("interests", "contributorRows"),
        ("ratingInterests", "ratingContributorRows"),
    ):
        lookup = rankings.get(rows) or {}
        resolved = {}
        for dimension, kinds in (rankings.get(groups) or {}).items():
            resolved[dimension] = {
                kind: [
                    {**group, "rows": [lookup[key] for key in group.get("rows", []) if key in lookup]}
                    for group in sorted(
                        entries, key=lambda g: -(g.get("minutes") or g.get("scoreTenths") or 0)
                    )
                ]
                for kind, entries in (kinds or {}).items()
            }
        out[groups] = resolved
        out.pop(rows, None)
    return out


def _year_bounds(user, start, end):
    """Calendar years the range touches, each clipped to the range."""
    if start is None or end is None:
        from app import statistics_refresh

        days = sorted(statistics_refresh._get_sparse_activity_days(user))
        if not days:
            return []
        first, last = days[0], min(days[-1], timezone.localdate())
        first = first.date() if isinstance(first, datetime) else first
        last = last.date() if isinstance(last, datetime) else last
    else:
        first, last = timezone.localtime(start).date(), timezone.localtime(end).date()
    return [
        (max(first, date(year, 1, 1)), min(last, date(year, 12, 31)))
        for year in range(first.year, last.year + 1)
    ]


def _aware(day, *, end=False):
    return timezone.make_aware(
        datetime.combine(day, datetime.max.time() if end else datetime.min.time()),
        timezone.get_current_timezone(),
    )


def _scope_data(user, start, end, range_name, wanted):
    snapshot = statistics_cache.get_statistics_data(user, start, end, range_name=range_name)
    building = bool(snapshot.get("statistics_building"))
    data = {key: value for key, value in snapshot.items() if key != "statistics_building"}
    data["rankings"] = _resolve_rankings(data.get("rankings"))
    data["insights"] = build_insights(snapshot, user)
    data["goals"] = build_goal_cards(
        snapshot, user, start, end, media_types=None if wanted is None else sorted(wanted)
    )
    return _normalize(data, (), wanted) or {}, building


def build_export(user, start, end, range_name, media_types=(), *, per_year=True):
    """Collect the combined period and, for a multi-year range, each year."""
    wanted = None if not media_types else set(media_types)
    today = timezone.localdate()
    years = _year_bounds(user, start, end)
    first = (
        timezone.localtime(start).date() if start else (years[0][0] if years else None)
    )
    last = (
        min(timezone.localtime(end).date(), today) if end else (years[-1][1] if years else None)
    )
    combined = Scope(range_name or gettext("Custom range"), first, last)
    combined.data, combined.building = _scope_data(user, start, end, range_name, wanted)
    scopes = [combined]
    if per_year and len(years) > 1:
        for year_start, year_end in years:
            partial = (year_start, year_end) != (date(year_start.year, 1, 1), date(year_start.year, 12, 31))
            scope = Scope(str(year_start.year), year_start, year_end, partial)
            scope.data, scope.building = _scope_data(
                user, _aware(year_start), _aware(year_end, end=True), None, wanted
            )
            scopes.append(scope)
    notes = [
        gettext(
            "Ranked lists (Top Content, top rated, interest contributors) keep the top %(n)s per media type."
        ) % {"n": RANKING_LIMIT},
        gettext("Figures come from the same cached snapshot the Statistics page shows."),
        gettext("Times are in minutes unless a row says otherwise. Dates are in %(tz)s, inclusive.")
        % {"tz": timezone.get_current_timezone_name()},
    ]
    if wanted is not None:
        notes.append(
            gettext("Media filter on: rows for other media types and the all-media totals are left out.")
        )
    if len(scopes) > 1:
        notes.append(gettext("Year sections are clipped to the selected range; partial years are marked."))
    if any(scope.building for scope in scopes):
        notes.append(gettext("A section marked building was still being prepared; export again shortly."))
    return Export(
        user_label=user.username,
        generated_at=timezone.now(),
        range_name=range_name or gettext("Custom range"),
        timezone_name=timezone.get_current_timezone_name(),
        media_types=sorted(wanted) if wanted else [],
        scopes=scopes,
        notes=notes,
    )


def _scope_title(scope):
    dates = (
        f"{scope.start.isoformat()} to {scope.end.isoformat()}"
        if scope.start and scope.end
        else gettext("All time")
    )
    flags = (gettext(" (partial year)") if scope.partial else "") + (
        gettext(" (building)") if scope.building else ""
    )
    return f"{scope.label}: {dates}{flags}"


def _unit(path):
    text = " ".join(str(p).lower() for p in path[-2:])
    for needle, unit in _UNITS:
        if needle in text:
            return unit
    return ""


def _media_type(path):
    for segment in path:
        text = str(segment)
        if text in _MEDIA_TYPES:
            return text
        head = text.split("_", 1)[0]
        if head in _MEDIA_TYPES:
            return head
    return ""


def _leaves(node, path=()):
    """Yield (path, value) for every scalar; list items are numbered from 1."""
    if isinstance(node, dict):
        for key, child in node.items():
            yield from _leaves(child, (*path, key))
    elif isinstance(node, list):
        for index, child in enumerate(node, 1):
            yield from _leaves(child, (*path, f"#{index}"))
    else:
        yield path, node


def render_csv(export):
    """One long-format table: every figure with its scope, section and unit."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        ["scope", "start_date", "end_date", "partial_year", "building", "section", "media_type", "rank", "path", "unit", "value"]
    )
    for scope in export.scopes:
        for path, value in _leaves(scope.data):
            rank = next((p[1:] for p in reversed(path) if str(p).startswith("#")), "")
            names = [str(p) for p in path if not str(p).startswith("#")]
            writer.writerow([
                scope.label,
                scope.start.isoformat() if scope.start else "",
                scope.end.isoformat() if scope.end else "",
                "true" if scope.partial else "false",
                "true" if scope.building else "false",
                names[0] if names else "",
                _media_type(names),
                rank,
                " > ".join(_humanize(n) for n in names),
                _unit(names),
                value,
            ])
    return buffer.getvalue()


def _inline(mapping):
    return ", ".join(f"{k}: {v}" for k, v in mapping.items())


def _text_lines(node, depth):
    pad = "  " * depth
    if isinstance(node, dict):
        if len(node) >= _SERIES_INLINE_MIN and all(_is_scalar(v) for v in node.values()):
            yield f"{pad}{_inline(node)}"
            return
        for key, child in node.items():
            if _is_scalar(child):
                yield f"{pad}{_humanize(key)}: {child}"
            else:
                yield f"{pad}{_humanize(key)}"
                yield from _text_lines(child, depth + 1)
    elif isinstance(node, list):
        for index, child in enumerate(node, 1):
            if isinstance(child, dict) and all(_is_scalar(v) for v in child.values()):
                yield f"{pad}{index}. " + "; ".join(f"{_humanize(k)}: {v}" for k, v in child.items())
            elif _is_scalar(child):
                yield f"{pad}{index}. {child}"
            else:
                yield f"{pad}{index}."
                yield from _text_lines(child, depth + 1)
    else:
        yield f"{pad}{node}"


def render_text(export):
    """Sectioned Markdown meant to be pasted whole into a conversation."""
    lines = [
        f"# {gettext('Floppy Statistics export')}",
        "",
        f"- {gettext('Range')}: {export.range_name}",
        f"- {gettext('Media')}: {', '.join(export.media_types) or gettext('All media')}",
        f"- {gettext('Generated')}: {timezone.localtime(export.generated_at).isoformat(timespec='minutes')}",
        f"- {gettext('Timezone')}: {export.timezone_name}",
        f"- {gettext('Sections')}: " + "; ".join(_scope_title(s) for s in export.scopes),
        "",
        f"## {gettext('Notes')}",
        *[f"- {note}" for note in export.notes],
        "",
    ]
    for scope in export.scopes:
        lines += [f"## {_scope_title(scope)}", ""]
        if not scope.data:
            lines += [gettext("No activity in this period."), ""]
            continue
        for section, body in scope.data.items():
            lines.append(f"### {_humanize(section)}")
            lines.extend(_text_lines(body, 0) if not _is_scalar(body) else [str(body)])
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def export_filename(export, extension):
    """Name the file after its dates and media filter."""
    first, last = export.scopes[0].start, export.scopes[0].end
    span = f"{first}_{last}" if first and last else "all-time"
    media = "-".join(export.media_types) or "all-media"
    return f"floppy-statistics_{span}_{media}.{extension}"


def build_document(user, start, end, range_name, media_types, kind, *, per_year=True):
    """Build the finished file for the web download and the API: name, type, text."""
    export = build_export(user, start, end, range_name, media_types, per_year=per_year)
    if kind == "csv":
        return export_filename(export, "csv"), "text/csv", render_csv(export)
    return export_filename(export, "md"), "text/markdown", render_text(export)
