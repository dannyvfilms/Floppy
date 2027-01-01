# FORK: full statistics endpoints returning the same cached payload the web
# statistics dashboard renders (resolves the upstream "reuse WebUI
# statistics" TODO). URL wiring lives in fork_urls.py.
import decimal
import json
import logging
from datetime import date, datetime
from http import HTTPStatus as HTTP  # noqa: N814

from django.db.models import Model, Prefetch, prefetch_related_objects
from django.utils import timezone
from django.utils.dateparse import parse_date
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import views as drf_views
from rest_framework.response import Response

from app import statistics_cache, statistics_export, stats_cast_crew
from app import statistics_views as web_statistics
from app.models import MediaTypes
from app.statistics_deferred import lean_streak_data, streak_rankings_detail
from app.statistics_goal_cards import build_goal_cards
from app.statistics_insights import build_insights
from app.statistics_scope import (
    InvalidStatisticsMediaTypeError,
    resolve_statistics_media_type,
    scope_statistics_data,
)
from app.statistics_views import (
    _get_predefined_range_date_strings,
    _identify_predefined_range,
)
from app.stats_utils import MEDIA_TYPE_HOURS_ORDER
from users.models import (
    DurationFormatChoices,
    GenreSortChoices,
    RatingScaleChoices,
    StatisticsActivityTrendChoices,
    StatisticsActivityViewChoices,
    StatisticsCompareChoices,
    TopTalentSortChoices,
    WeekStartDayChoices,
)

from .fork_views_history import django_request
from .schema import STATISTICS_MEDIA_TYPE_PARAM

logger = logging.getLogger(__name__)

_TIME_FORMAT = "%Y-%m-%d"

# Fields to surface for any bare model instance embedded in statistics data
# (top_rated, top_played, and similar lists hold raw Media rows since the
# web template accesses them directly; the API needs a plain projection).
_MODEL_PROJECTION_FIELDS = (
    "id",
    "score",
    "progress",
    "status",
    "start_date",
    "end_date",
    "notes",
)


_PREFETCH_BATCH = 20


def _prefetch_embedded_shows(value):
    """Load the seasons and episodes of every TV row in the data at once.

    A TV row's progress and dates are read from its seasons and episodes, and
    projecting them one row at a time cost a few thousand queries (about 19 s
    on a large library).
    """
    from app.models import TV, Episode

    shows = []

    def collect(item):
        if isinstance(item, TV):
            shows.append(item)
        elif isinstance(item, dict):
            for child in item.values():
                collect(child)
        elif isinstance(item, (list, tuple, set)):
            for child in item:
                collect(child)

    collect(value)
    # In batches: one query over hundreds of shows can pass SQLite's expression limit.
    for start in range(0, len(shows), _PREFETCH_BATCH):
        prefetch_related_objects(
            shows[start : start + _PREFETCH_BATCH],
            "seasons__item",
            # Joined, not prefetched: a second IN query over a long show's
            # episodes fails on SQLite ("expression tree is too large").
            Prefetch("seasons__episodes", queryset=Episode.objects.select_related("item")),
        )


def _json_safe(value):
    """Recursively convert statistics data into JSON-serializable values.

    Model instances (raw Media rows embedded for template rendering) are
    reduced to a plain dict; everything else passes through DRF's encoder.
    """
    if isinstance(value, Model):
        payload = {
            field: _json_safe(getattr(value, field))
            for field in _MODEL_PROJECTION_FIELDS
            if hasattr(value, field)
        }
        item = getattr(value, "item", None)
        if item is not None:
            payload["item"] = {
                "media_id": getattr(item, "media_id", None),
                "source": getattr(item, "source", None),
                "media_type": getattr(item, "media_type", None),
                "title": getattr(item, "title", None),
                "image": getattr(item, "image", None),
            }
        return payload
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value
    return value


def _resolve_range(request):
    """Resolve start/end datetimes like the web statistics view.

    Returns (start_date, end_date, range_name, error_response). Defaults to
    the user's preferred predefined range; start_date=end_date="all" selects
    All Time.
    """
    today = timezone.localdate()
    one_year_ago = today.replace(year=today.year - 1)
    start_date_param = request.GET.get("start_date")
    end_date_param = request.GET.get("end_date")
    requested_range = request.GET.get("range_name")
    named_range = (
        requested_range
        if requested_range in statistics_cache.PREDEFINED_RANGES
        else None
    )

    if named_range:
        # A named range resolves on the server so the dates use the account's
        # timezone, not the device's.
        start_date_param, end_date_param = _get_predefined_range_date_strings(
            named_range,
            today,
            _TIME_FORMAT,
        )

    if not start_date_param and not end_date_param:
        preferred_range = getattr(request.user, "statistics_default_range", None)
        if preferred_range not in statistics_cache.PREDEFINED_RANGES:
            preferred_range = "Last 12 Months"
        named_range = preferred_range
        preferred_start, preferred_end = _get_predefined_range_date_strings(
            preferred_range,
            today,
            _TIME_FORMAT,
        )
        start_date_str = preferred_start or one_year_ago.strftime(_TIME_FORMAT)
        end_date_str = preferred_end or today.strftime(_TIME_FORMAT)
    else:
        start_date_str = start_date_param or one_year_ago.strftime(_TIME_FORMAT)
        end_date_str = end_date_param or today.strftime(_TIME_FORMAT)

    if start_date_str == "all" and end_date_str == "all":
        start_date = None
        end_date = None
    else:
        start = parse_date(start_date_str)
        end = parse_date(end_date_str)
        if start is None or end is None:
            return (
                None,
                None,
                None,
                Response(
                    {"detail": "Invalid date format (expected YYYY-MM-DD or 'all')."},
                    status=HTTP.BAD_REQUEST,
                ),
            )
        tz = timezone.get_current_timezone()
        start_date = timezone.make_aware(
            datetime.combine(start, datetime.min.time()),
            tz,
        )
        end_date = timezone.make_aware(
            datetime.combine(end, datetime.max.time()),
            tz,
        )

    # A requested or saved range keeps its name: on the 30th of a month
    # "Last 30 Days" and "This Month" cover the same dates, and re-labelling
    # them would name the other one.
    range_name = named_range or _identify_predefined_range(start_date, end_date)
    return start_date, end_date, range_name, None


def _media_type_gate(user):
    """Return the media types the filter may offer and the selected ones."""
    allowed = set(user.get_enabled_media_types()) | {
        MediaTypes.TV.value,
        MediaTypes.MOVIE.value,
        MediaTypes.ANIME.value,
        MediaTypes.GAME.value,
    }
    return {
        "available": [m for m in MEDIA_TYPE_HOURS_ORDER if m in allowed],
        "selected": web_statistics._normalize_statistics_media_types(
            getattr(user, "statistics_default_media_types", ""),
            allowed=allowed,
        ),
    }


def _scoped_top_talent(user, start_date, end_date, media_type):
    """Re-aggregate talent for one type, as the page's filtered section does.

    The published range payload stores one cross-type talent rollup, so it is
    rebuilt from the same source the Statistics page uses rather than filtered
    from truncated top-N lists. Types without cast or crew have no talent.
    """
    from app.statistics_aggregator import _empty_top_talent_payload
    from app.statistics_talent import TALENT_MEDIA_TYPES, _aggregate_top_talent

    sort_by = getattr(user, "top_talent_sort_by", "plays")
    if media_type not in TALENT_MEDIA_TYPES:
        return _empty_top_talent_payload(sort_by=sort_by)
    return _aggregate_top_talent(
        user,
        start_date,
        end_date,
        media_type=media_type,
        is_all_time=start_date is None and end_date is None,
    )


def _comparison_block(request, data, start_date, end_date, range_name, media_type=None):
    """Return the Compare-to section: options plus per-type deltas."""
    web = web_statistics
    requested = request.GET.get("compare")
    if requested is None:
        requested = getattr(
            request.user,
            "statistics_compare_mode",
            StatisticsCompareChoices.PREVIOUS_PERIOD,
        )
    selected = web._normalize_statistics_compare_mode(
        requested,
        finite_range=start_date is not None and end_date is not None,
    )
    compare_start, compare_end = web._resolve_statistics_comparison_range(
        start_date,
        end_date,
        selected,
    )
    comparison_minutes = {}
    if compare_start and compare_end:
        comparison_minutes = statistics_cache.get_statistics_minutes_by_type(
            request.user,
            compare_start,
            compare_end,
            range_name=_identify_predefined_range(compare_start, compare_end),
        )
        if media_type:
            comparison_minutes = {
                key: value
                for key, value in comparison_minutes.items()
                if key == media_type
            }
    current_tooltip, compare_tooltip = web._get_statistics_card_tooltip_labels(
        range_name,
        selected,
    )
    suffix = web._get_statistics_card_comparison_suffix(
        request.user,
        range_name,
        selected,
        compare_start,
        compare_end,
    )
    context = {
        "selected_compare_mode": selected,
        "hours_per_media_type_comparison": web._build_hours_per_media_type_comparison(
            web._get_statistics_minutes_by_type(data),
            comparison_minutes,
            selected,
            suffix,
            current_tooltip,
            compare_tooltip,
            duration_format=getattr(request.user, "duration_format", "hours_minutes"),
        ),
        "media_type_colors": {},
    }
    total_minutes = sum(web._get_statistics_minutes_by_type(data).values())
    total_comparison = web._build_hours_per_media_type_comparison(
        {"all": total_minutes},
        {"all": sum(float(v or 0) for v in comparison_minutes.values())},
        selected,
        suffix,
        current_tooltip,
        compare_tooltip,
        duration_format=getattr(request.user, "duration_format", "hours_minutes"),
    ).get("all")
    section = web._statistics_comparison_section(request.user, context, data)
    period_label = web._statistics_activity_period_label(range_name, selected)
    section["total"] = {
        "periodLabel": period_label,
        **web._statistics_comparison(total_comparison or {}, period_label),
    }
    section["rangeLabel"] = web._format_statistics_range_label(
        request.user,
        compare_start,
        compare_end,
    )
    # The web page hides its own colour fallback; clients pick theme colours.
    for row in section["rows"]:
        row.pop("color", None)
    return _json_safe(section)


# /api/v1/statistics/overview/
class StatisticsOverviewView(drf_views.APIView):
    """The full statistics payload the web dashboard renders.

    Includes media counts, activity heatmap data, media-type/score
    distributions, top rated/played, talent and studio boards, and the
    per-domain (video/music/podcast/reading/game) breakdowns.
    """

    @extend_schema(
        operation_id="getStatisticsOverview",
        parameters=[
            STATISTICS_MEDIA_TYPE_PARAM,
            OpenApiParameter("start_date", str),
            OpenApiParameter("end_date", str),
            OpenApiParameter(
                "compare",
                str,
                description="previous_period, last_year or none (default: preference)",
            ),
            OpenApiParameter(
                "lean",
                str,
                description=(
                    "1 leaves each streak type's ranked rows out (marked "
                    "rankings_deferred); read them with getStatisticsStreakRankings. "
                    "They are tens of megabytes on a long video or music history."
                ),
            ),
        ],
    responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return statistics for the date range (default: user's preference)."""
        try:
            media_type = resolve_statistics_media_type(
                request.query_params.get("media_type")
            )
        except InvalidStatisticsMediaTypeError as exc:
            return Response(
                {"detail": exc.detail, "valid_values": exc.valid_values},
                status=HTTP.BAD_REQUEST,
            )
        start_date, end_date, range_name, error = _resolve_range(request)
        if error:
            return error
        data = statistics_cache.get_statistics_data(
            request.user,
            start_date,
            end_date,
            range_name=range_name,
        )
        building = bool(data.pop("statistics_building", False))
        if request.query_params.get("lean") == "1":
            data = lean_streak_data(data)
        if media_type:
            data = scope_statistics_data(data, media_type)
            # A range with no snapshot yet is served empty while it builds;
            # leave talent empty too instead of scanning the library inline.
            data["top_talent"] = (
                {} if building else _scoped_top_talent(
                    request.user, start_date, end_date, media_type
                )
            )
        from app import statistics_sync

        entry = statistics_sync.load_snapshot_meta(request.user.id, range_name) if range_name else None
        range_stale = bool(range_name and statistics_sync.entry_is_stale(entry, user_id=request.user.id))
        compare = _comparison_block(
            request,
            data,
            start_date,
            end_date,
            range_name,
            media_type=media_type,
        )
        goals = build_goal_cards(
            data,
            request.user,
            start_date,
            end_date,
            media_types=[media_type] if media_type else None,
        )
        public_cards = [*goals["all"], *goals["mediumByType"].values(), *goals["memories"]["all"]]
        for groups in (goals["byType"], goals["candidatesByType"], goals["genresByType"], goals["memories"]["byType"]):
            for cards in groups.values():
                public_cards.extend(cards)
        for card in public_cards:
            for cover in (card, *card.get("artworkChoices", [])):
                if cover["image"].startswith("/"):
                    cover["image"] = request.build_absolute_uri(cover["image"])
        _prefetch_embedded_shows(data)
        statistics = _json_safe(data)
        rankings = statistics.get("rankings", {})
        ranked_rows = list(rankings.get("contributorRows", {}).values())
        ranked_rows.extend(rankings.get("ratingContributorRows", {}).values())
        for group in ("content", "rated"):
            for rows in rankings.get(group, {}).values():
                ranked_rows.extend(rows)
        for entry in ranked_rows:
            for field in ("image", "landscape"):
                if isinstance(entry.get(field), str) and entry[field].startswith("/"):
                    entry[field] = request.build_absolute_uri(entry[field])
        for field in ("interests", "ratingInterests"):
            for groups in (rankings.get(field) or {}).get("tags", {}).values():
                for group in groups:
                    if str(group.get("cover", "")).startswith("/"):
                        group["cover"] = request.build_absolute_uri(group["cover"])
        # Media Story artwork follows the same rule as ranking rows.
        story_rows = []
        for observations in (statistics.get("media_story") or {}).get("byScope", {}).values():
            for observation in observations or []:
                if observation.get("representative"):
                    story_rows.append(observation["representative"])
                story_rows.extend(observation.get("contributors") or [])
                story_rows.extend(observation.get("artworkCandidates") or [])
        for row in story_rows:
            for field in ("image", "landscape"):
                if isinstance(row.get(field), str) and row[field].startswith("/"):
                    row[field] = request.build_absolute_uri(row[field])
        return Response(
            {
                "range": {
                    "start_date": start_date,
                    "end_date": end_date,
                    "range_name": range_name,
                    "days": web_statistics._statistics_range_days(
                        start_date, end_date, data.get("summary_stats_by_type") or {},
                    ),
                    "label": web_statistics._format_statistics_range_label(
                        request.user,
                        start_date,
                        end_date,
                    ),
                },
                "building": building,
                "refreshing": statistics_sync.background_refreshing(request.user.id),
                "range_stale": range_stale,
                "comparison": compare,
                "media_types": _media_type_gate(request.user),
                "highlightGoals": goals,
                "insights": build_insights(data, request.user),
                "statistics": statistics,
            },
            status=HTTP.OK,
        )


# /api/v1/statistics/streak-rankings/
class StatisticsStreakRankingsView(drf_views.APIView):
    """One media type's complete ranked streak rows, left out of a lean overview."""

    @extend_schema(
        operation_id="getStatisticsStreakRankings",
        parameters=[
            OpenApiParameter("kind", str, required=True, description="Media type, as in streaks.by_type."),
            OpenApiParameter("start_date", str),
            OpenApiParameter("end_date", str),
            OpenApiParameter("range_name", str),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return the ranked streak rows for one type in the range."""
        kind = request.query_params.get("kind")
        if not kind:
            return Response({"detail": "kind is required."}, status=HTTP.BAD_REQUEST)
        start_date, end_date, range_name, error = _resolve_range(request)
        if error:
            return error
        data = statistics_cache.get_statistics_data(
            request.user, start_date, end_date, range_name=range_name,
        )
        if data.get("statistics_building"):
            return Response({"building": True}, status=HTTP.ACCEPTED)
        return Response(_json_safe(streak_rankings_detail(data.get("streaks"), kind)))


# /api/v1/statistics/export/
class StatisticsExportView(drf_views.APIView):
    """Every statistic for a range and media filter as one text or CSV document."""

    @extend_schema(
        operation_id="getStatisticsExport",
        parameters=[
            OpenApiParameter("media_type", str, description="Comma-separated media types; omit for all."),
            OpenApiParameter("range_name", str),
            OpenApiParameter("start_date", str),
            OpenApiParameter("end_date", str),
            OpenApiParameter("format", str, enum=["text", "csv"], description="Default text."),
            OpenApiParameter("per_year", bool, description="Add a section per calendar year (default true)."),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return the export as ``{filename, content_type, content}``."""
        kind = request.query_params.get("format", "text")
        if kind not in ("text", "csv"):
            return Response({"detail": "format must be text or csv."}, status=HTTP.BAD_REQUEST)
        start_date, end_date, range_name, error = _resolve_range(request)
        if error:
            return error
        media_types = web_statistics._normalize_statistics_media_types(
            request.query_params.get("media_type", ""),
            allowed=set(request.user.get_enabled_media_types())
            | {MediaTypes.TV.value, MediaTypes.MOVIE.value,
               MediaTypes.ANIME.value, MediaTypes.GAME.value},
        )
        filename, content_type, content = statistics_export.build_document(
            request.user, start_date, end_date, range_name, media_types, kind,
            per_year=request.query_params.get("per_year", "true").lower() not in ("0", "false"),
        )
        return Response(
            {"filename": filename, "content_type": content_type, "content": content},
            status=HTTP.OK,
        )


# /api/v1/statistics/refresh/
class StatisticsRefreshView(drf_views.APIView):
    """Force a statistics-cache refresh (mirrors web refresh_statistics)."""

    @extend_schema(
        operation_id="getStatisticsRefreshStatus",
        parameters=[OpenApiParameter("range_name", str, required=False)],
        responses={200: OpenApiTypes.OBJECT},
        extensions={"x-required-scope": "statistics:read"},
    )
    def get(self, request):
        """Report background work and whether a named range is ready."""
        from app import statistics_sync

        range_name = request.query_params.get("range_name")
        if range_name and range_name not in statistics_cache.PREDEFINED_RANGES:
            return Response({"detail": "Invalid range_name."}, status=HTTP.BAD_REQUEST)
        entry = statistics_sync.load_snapshot_meta(request.user.id, range_name) if range_name else None
        return Response({
            "refreshing": statistics_sync.background_refreshing(request.user.id),
            "range_stale": bool(range_name and statistics_sync.entry_is_stale(entry, user_id=request.user.id)),
        })

    def post(self, request):
        """Invalidate and rebuild the given predefined range."""
        range_name = request.data.get("range_name")
        if not range_name:
            return Response(
                {
                    "detail": "range_name is required.",
                    "choices": list(statistics_cache.PREDEFINED_RANGES),
                },
                status=HTTP.BAD_REQUEST,
            )
        if range_name not in statistics_cache.PREDEFINED_RANGES:
            return Response(
                {
                    "detail": "Invalid range_name.",
                    "choices": list(statistics_cache.PREDEFINED_RANGES),
                },
                status=HTTP.BAD_REQUEST,
            )
        from app import statistics_sync

        statistics_sync.request_manual_refresh(request.user, range_name)
        return Response({"scheduled": True}, status=HTTP.ACCEPTED)


_PREFERENCE_CHOICES = {
    "compare_mode": ("statistics_compare_mode", StatisticsCompareChoices.values),
    "default_range": (
        "statistics_default_range",
        list(statistics_cache.PREDEFINED_RANGES),
    ),
    "top_talent_sort_by": ("top_talent_sort_by", TopTalentSortChoices.values),
    "genre_sort_by": ("genre_sort_by", GenreSortChoices.values),
    "studio_sort_by": ("studio_sort_by", GenreSortChoices.values),
    "statistics_activity_trend": (
        "statistics_activity_trend",
        StatisticsActivityTrendChoices.values,
    ),
    "statistics_activity_view": (
        "statistics_activity_view",
        StatisticsActivityViewChoices.values,
    ),
}


# The statistics modal's display preferences (web update_statistics_preferences).
# Changing any of them reshapes the day payloads, so every day rebuilds.
_DISPLAY_CHOICES = {
    "duration_format": DurationFormatChoices.values,
    "week_start_day": WeekStartDayChoices.values,
    "rating_scale": RatingScaleChoices.values,
}


def _preferences_payload(user):
    from app.providers import tvdb

    return {
        # Read only, for app builds from before the activity row: their
        # preferences sheet will not save while this is missing.
        "activity_history_view": (
            "stacked" if user.statistics_activity_view == "media_types" else "heatmap"
        ),
        "statistics_activity_trend": user.statistics_activity_trend,
        "statistics_activity_view": user.statistics_activity_view,
        "duration_format": user.duration_format,
        "week_start_day": user.week_start_day,
        "rating_scale": user.rating_scale,
        # The Anime split only exists when TVDB can tag a show as anime.
        "stats_split_tv_anime": user.stats_split_tv_anime,
        "stats_split_available": bool(not user.anime_enabled and tvdb.enabled()),
        "display_choices": {
            "activity_history_view": ["heatmap", "stacked"],
            **{key: list(values) for key, values in _DISPLAY_CHOICES.items()},
        },
        "compare_mode": user.statistics_compare_mode,
        "default_range": user.statistics_default_range,
        "top_talent_sort_by": user.top_talent_sort_by,
        "genre_sort_by": user.genre_sort_by,
        "studio_sort_by": user.studio_sort_by,
        "media_types": _media_type_gate(user),
        "choices": {
            "compare_mode": list(StatisticsCompareChoices.values),
            "default_range": list(statistics_cache.PREDEFINED_RANGES),
            "top_talent_sort_by": list(TopTalentSortChoices.values),
            "genre_sort_by": list(GenreSortChoices.values),
            "studio_sort_by": list(GenreSortChoices.values),
        },
    }


# /api/v1/statistics/preferences/
class StatisticsPreferencesView(drf_views.APIView):
    """The statistics page's autosaved choices (compare, range, sorts, types)."""

    @extend_schema(operation_id="getStatisticsPreferences", responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        """Return the saved statistics preferences and their valid values."""
        return Response(_preferences_payload(request.user), status=HTTP.OK)

    @extend_schema(operation_id="updateStatisticsPreferences", request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def patch(self, request):
        """Save any of compare_mode, default_range, sorts and media_types."""
        data = request.data
        for key, (_field, valid) in _PREFERENCE_CHOICES.items():
            if key in data and data[key] not in valid:
                return Response(
                    {"detail": f"Invalid {key}", "valid_values": list(valid)},
                    status=HTTP.BAD_REQUEST,
                )
        media_types = None
        if "media_types" in data:
            raw = data["media_types"]
            tokens = (
                [str(t).strip() for t in raw]
                if isinstance(raw, (list, tuple))
                else [t.strip() for t in str(raw or "").split(",")]
            )
            tokens = [t for t in tokens if t]
            if any(t not in MEDIA_TYPE_HOURS_ORDER for t in tokens):
                return Response(
                    {
                        "detail": "Invalid media_types",
                        "valid_values": list(MEDIA_TYPE_HOURS_ORDER),
                    },
                    status=HTTP.BAD_REQUEST,
                )
            media_types = ",".join(
                web_statistics._normalize_statistics_media_types(",".join(tokens)),
            )
        for key, valid in _DISPLAY_CHOICES.items():
            if key in data and data[key] not in valid:
                return Response(
                    {"detail": f"Invalid {key}", "valid_values": list(valid)},
                    status=HTTP.BAD_REQUEST,
                )
        if "stats_split_tv_anime" in data and not isinstance(
            data["stats_split_tv_anime"],
            bool,
        ):
            return Response(
                {"detail": "Invalid stats_split_tv_anime"},
                status=HTTP.BAD_REQUEST,
            )
        for key, (field, _valid) in _PREFERENCE_CHOICES.items():
            if key in data:
                request.user.update_preference(field, data[key])
        changed = []
        for key in _DISPLAY_CHOICES:
            if key in data and getattr(request.user, key) != data[key]:
                setattr(request.user, key, data[key])
                changed.append(key)
        if (
            "stats_split_tv_anime" in data
            and request.user.stats_split_tv_anime != data["stats_split_tv_anime"]
        ):
            request.user.stats_split_tv_anime = data["stats_split_tv_anime"]
            changed.append("stats_split_tv_anime")
        if changed:
            request.user.save(update_fields=changed)
            statistics_cache.invalidate_all_statistics_days(
                request.user.id,
                reason="statistics_preferences_changed",
            )
        if media_types is not None:
            request.user.update_preference("statistics_default_media_types", media_types)
        return Response(_preferences_payload(request.user), status=HTTP.OK)


# /api/v1/statistics/talent/
class StatisticsTalentView(drf_views.APIView):
    """Top talent, studios, taste signals and the featured repeat player."""

    @extend_schema(
        operation_id="getStatisticsTalent",
        parameters=[
            OpenApiParameter("range_name", str),
            OpenApiParameter("start_date", str),
            OpenApiParameter("end_date", str),
            OpenApiParameter("compare", str),
        ],
    responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return the web talent section as JSON."""
        updates = {"format": "json"}
        for source, target in (("start_date", "start-date"), ("end_date", "end-date")):
            if request.GET.get(source):
                updates[target] = request.GET[source]
        response = web_statistics.statistics_talent_fragment(
            django_request(request, **updates),
        )
        return Response(json.loads(response.content), status=HTTP.OK)


# /api/v1/statistics/featured-person/
class StatisticsFeaturedPersonView(drf_views.APIView):
    """Pick the person the Featured Repeat Player card shows."""

    @extend_schema(operation_id="selectStatisticsFeaturedPerson", request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        """Return the person's card data and media strip for the range."""
        data = request.data
        person_source = data.get("person_source")
        person_id = data.get("person_id")
        if not person_source or not person_id:
            return Response(
                {"detail": "person_source and person_id are required."},
                status=HTTP.BAD_REQUEST,
            )
        sort_by = data.get("sort_by") or getattr(request.user, "top_talent_sort_by", "plays")
        if sort_by not in TopTalentSortChoices.values:
            return Response({"detail": "Invalid sort_by"}, status=HTTP.BAD_REQUEST)
        start_date, end_date = web_statistics._resolve_statistics_range_inputs(
            data.get("range_name"),
            data.get("start_date"),
            data.get("end_date"),
        )
        try:
            total = int(data.get("total_library_titles"))
        except (TypeError, ValueError):
            total = None
        if total is None or total < 0:
            total = statistics_cache.get_statistics_media_count(
                request.user,
                start_date,
                end_date,
                range_name=data.get("range_name"),
            ).get("total", 0)
        person, strip = stats_cast_crew.get_featured_person_with_strip(
            request.user,
            person_source,
            person_id,
            start_date,
            end_date,
            total_library_titles=total,
            sort_by=sort_by,
        )
        if not person:
            return Response({"detail": "Person not found."}, status=HTTP.NOT_FOUND)
        return Response(
            {
                "featured_person": _json_safe(person),
                "media_strip": _json_safe(
                    stats_cast_crew.build_media_strip_row(
                        strip,
                        person_name=person.get("name"),
                        total_titles=person.get("unique_titles"),
                        sort_by=sort_by,
                    ),
                ),
            },
            status=HTTP.OK,
        )
