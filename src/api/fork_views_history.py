# FORK: History endpoints the native app needs beyond GET /api/v1/history/:
# genre options, an item's sessions, one day's overflow, release-date days,
# editing/deleting a feed entry, and saving a History view. Each reuses the
# query and service code behind the web History page; URL wiring lives in
# fork_urls.py.
import json
import logging
from functools import partial
from http import HTTPStatus as HTTP  # noqa: N814

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Q
from django.http import QueryDict
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework import views as drf_views
from rest_framework.response import Response

from app import history_cache
from app import history_views as web_history
from app.fork_services_history import (
    HistoryDeletionError,
    HistoryRecordNotFoundError,
    delete_history_record_core,
    delete_instance_without_history,
)
from app.history_artwork import attach_list_art
from app.history_entry_builders import _serialize_item, _serialize_show
from app.models import Anime, BasicMedia, MediaTypes, Movie, MoviePlay, Status
from app.services.sync_lock import state_transaction
from integrations.state.ratings import rating_edit
from users.models import HISTORY_VIEW_TYPE, SavedView
from users.views import _saved_history_query

from .fork_helpers import history_movie_play
from .helpers import paginate_data, parse_limit_offset, validate_body

logger = logging.getLogger(__name__)

# Types whose feed entry is the tracked row itself, so deleting the entry
# deletes the play (same set the web delete core uses).
INSTANCE_ENTRY_TYPES = {
    MediaTypes.MOVIE.value,
    MediaTypes.EPISODE.value,
    MediaTypes.GAME.value,
    MediaTypes.BOARDGAME.value,
}
_EDITABLE_ENTRY_TYPES = {
    MediaTypes.MOVIE.value,
    MediaTypes.EPISODE.value,
    MediaTypes.ANIME.value,
    MediaTypes.MANGA.value,
    MediaTypes.GAME.value,
    MediaTypes.BOOK.value,
    MediaTypes.COMIC.value,
    MediaTypes.BOARDGAME.value,
}
_FEED_PARAMS = [
    OpenApiParameter("media_type", str),
    OpenApiParameter("media_id", str),
    OpenApiParameter("source", str),
    OpenApiParameter("season_number", int),
    OpenApiParameter("album", int),
    OpenApiParameter("podcast_show", int),
    OpenApiParameter("genre", str),
    OpenApiParameter("implied_genre", str),
    OpenApiParameter("genre_any", str),
    OpenApiParameter("logging_style", str),
]
_ENTRY_ID_DESCRIPTION = (
    "Use the returned instance ID unchanged. Negative movie IDs address concrete "
    "plays. Positive untyped movie IDs address trackers."
)
_ENTRY_ID_PARAM = OpenApiParameter(
    "instance_id",
    int,
    OpenApiParameter.PATH,
    description=_ENTRY_ID_DESCRIPTION,
)


def history_entry_for_api(entry):
    """Encode movie plays separately from tracker IDs on the wire."""
    if entry.get("record_type") == "movie_play":
        return {**entry, "instance_id": -entry["instance_id"]}
    return entry.copy()


def history_day_for_api(day):
    """Return API entry IDs without changing a shared cached day."""
    return {
        **day,
        "entries": [history_entry_for_api(entry) for entry in day["entries"]],
    }


_ARTWORK_PARAM = OpenApiParameter(
    "artwork",
    str,
    description="`list` adds `landscape`, `landscape_pending` and `release_year` to every entry.",
)

HISTORY_LAYOUT_PARAM = OpenApiParameter(
    "layout", str,
    description="`grid` groups music listens by album and day. Omit or use `list` for individual plays.",
)


def django_request(request, **updates):
    """Hand the shared web helpers a plain request carrying the API user."""
    plain = request._request
    plain.user = request.user
    if updates:
        query = QueryDict(mutable=True)
        query.update(request.GET)
        for key, value in updates.items():
            query[key] = value
        plain.GET = query
    return plain


# /api/v1/history/genres/
class HistoryGenresView(drf_views.APIView):
    """Genre and implied-genre options for the History filter panel."""

    @extend_schema(
        operation_id="listHistoryGenres",
        responses={200: inline_serializer(
            name="HistoryGenreOptions",
            fields={
                "genres": serializers.ListField(child=serializers.CharField()),
                "implied_genres": serializers.ListField(child=serializers.CharField()),
                "genre_groups": serializers.DictField(
                    child=serializers.ListField(child=serializers.CharField()),
                ),
            },
        )},
    )
    def get(self, request):
        """Return legacy genre lists and the combined genre_groups by media type."""
        response = web_history.history_genres(django_request(request))
        return Response(_json(response), status=HTTP.OK)


def _json(response):
    return json.loads(response.content)


# /api/v1/history/sessions/
class HistorySessionsView(drf_views.APIView):
    """Every logged session of one item, with the activity stats."""

    @extend_schema(
        operation_id="listHistorySessions",
        parameters=[
            *_FEED_PARAMS,
            OpenApiParameter("floppy_kind", str, enum=["episode"]),
            OpenApiParameter("floppy_id", str, description="Permanent episode UUID."),
        ],
        responses={
            200: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
            409: OpenApiTypes.OBJECT,
        },
    )
    def get(self, request):
        """Return sessions, stats and per-day activity intensity for the filtered history."""
        response = web_history.activity_sessions_modal(
            django_request(request, format="json"),
        )
        data = _json(response)
        if response.status_code == HTTP.OK:
            data["sessions"] = [history_entry_for_api(row) for row in data["sessions"]]
        return Response(data, status=response.status_code)


# /api/v1/history/days/<day_key>/
class HistoryDayView(drf_views.APIView):
    """One bounded page of a day's entries, for days that overflow the feed."""

    @extend_schema(
        operation_id="getHistoryDay",
        parameters=[
            OpenApiParameter(
                "day_key",
                str,
                OpenApiParameter.PATH,
                description="Calendar day in YYYYMMDD form.",
            ),
            OpenApiParameter("entry_offset", int),
            _ARTWORK_PARAM,
            HISTORY_LAYOUT_PARAM,
            *_FEED_PARAMS,
        ],
        responses={
            200: {
                "type": "object",
                "required": ["day"],
                "properties": {
                    "day": {
                        "type": "object",
                        "properties": {
                            "entries": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "media_type": {"type": "string"},
                                        "record_type": {
                                            "type": "string",
                                            "description": "Pass this value with the supplied instance ID when editing or deleting a typed watch.",
                                        },
                                        "instance_id": {
                                            "type": "integer",
                                            "nullable": True,
                                            "description": _ENTRY_ID_DESCRIPTION,
                                        },
                                        "tracker_id": {
                                            "type": "integer",
                                            "description": "Owning tracker of a concrete movie or video play.",
                                        },
                                        "play_delete_url": {
                                            "type": "string",
                                            "description": "Authenticated DELETE URL for a concrete video play.",
                                        },
                                    },
                                },
                            }
                        },
                    }
                },
            }
        },
    )
    def get(self, request, day_key):
        """Return one page of the day starting at entry_offset."""
        if history_cache.history_day_key(day_key) != day_key:
            return Response(
                {"detail": "Invalid history day key."}, status=HTTP.BAD_REQUEST
            )
        try:
            history_cache._date_from_day_key(day_key)
            offset = int(request.GET.get("entry_offset", "0"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "Invalid history day key or offset."},
                status=HTTP.BAD_REQUEST,
            )
        if offset < 0:
            return Response(
                {"detail": "Invalid history entry offset."}, status=HTTP.BAD_REQUEST
            )
        plain = django_request(request)
        filters, logging_style = web_history._parse_history_filters(plain)
        day = history_cache.get_cached_history_day(
            request.user,
            day_key,
            logging_style_override=logging_style,
            entry_offset=offset,
            max_entries=history_cache.HISTORY_ENTRIES_PER_DAY_PAGE,
            entry_filter=partial(
                web_history._cached_history_entry_is_visible,
                filters=filters,
                allowed_types=web_history._enabled_history_media_types(request.user),
            ),
            group_music=request.GET.get("layout") == "grid",
        )
        if day is None:
            return Response({"detail": "History day not found."}, status=HTTP.NOT_FOUND)
        day = history_day_for_api(day)
        if request.GET.get("artwork") == "list":
            attach_list_art([day])
        return Response({"day": day}, status=HTTP.OK)


# /api/v1/history/release/
class HistoryReleaseDaysView(drf_views.APIView):
    """Days grouped by release date instead of play date."""

    @extend_schema(
        operation_id="listHistoryReleaseDays",
        parameters=[
            OpenApiParameter("start_date", str),
            OpenApiParameter("end_date", str),
            OpenApiParameter("media_type", str),
            OpenApiParameter("genre", str),
            OpenApiParameter("implied_genre", str),
            OpenApiParameter("genre_any", str),
            OpenApiParameter("limit", int, description="Days per page."),
            OpenApiParameter("offset", int, description="Days to skip."),
            _ARTWORK_PARAM,
        ],
    responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        """Return one page of release-date days, newest first.

        Paged by day like the web page so the response stays bounded
        (docs/architecture/history-memory.md).
        """
        limit, offset, err = parse_limit_offset(request)
        if err:
            return err
        plain = django_request(request)
        filters, _style = web_history._parse_history_filters(plain)
        date_filters = {
            key: request.GET[key]
            for key in ("start_date", "end_date")
            if request.GET.get(key)
        }
        days = web_history._build_release_history_days(
            request.user,
            date_filters=date_filters,
            filters=filters,
        )
        page = paginate_data(request, days, limit, offset)
        for day in page["results"]:
            for entry in day["entries"]:
                entry["item"] = _serialize_item(entry.get("item"))
                if entry.get("show") is not None:
                    entry["show"] = _serialize_show(entry["show"])
        if request.GET.get("artwork") == "list":
            attach_list_art(page["results"])
        return Response(page, status=HTTP.OK)


# /api/v1/history/entries/<media_type>/<instance_id>/
class HistoryEntryView(drf_views.APIView):
    """Edit or delete the tracked row behind one History feed entry.

    ``instance_id`` is the feed entry's own ``instance_id``; no history-record
    id is needed. Only the fields the web edit form changes are accepted.
    """

    def _instance(self, request, media_type, instance_id):
        if media_type not in _EDITABLE_ENTRY_TYPES:
            return None, Response(
                {"detail": "This history entry cannot be changed."},
                status=HTTP.BAD_REQUEST,
            )
        record_type = request.query_params.get("record_type")
        try:
            entry_id = int(instance_id)
        except ValueError:
            return None, Response(
                {"detail": "History entry not found."}, status=HTTP.NOT_FOUND
            )
        if entry_id < 0:
            if media_type != "movie" or record_type not in (None, "", "movie_play"):
                return None, Response(
                    {"detail": "Unknown history entry type."}, status=HTTP.BAD_REQUEST
                )
            record_type = "movie_play"
            entry_id = -entry_id
        if media_type == "anime" and record_type == "anime_movie_play":
            row = Anime.objects.filter(
                Q(addressed_identity__kind="movie")
                | Q(source_event__reference__media_type="movie"),
                item__floppy_identity__kind="movie",
                user=request.user,
                pk=entry_id,
                status=Status.COMPLETED.value,
            ).first()
            if row is None:
                return None, Response(
                    {"detail": "History entry not found."}, status=HTTP.NOT_FOUND
                )
            return row, None
        if record_type and (
            media_type != "movie" or record_type not in {"movie_play", "movie_tracker"}
        ):
            return None, Response(
                {"detail": "Unknown history entry type."}, status=HTTP.BAD_REQUEST
            )
        if record_type == "movie_play":
            play = history_movie_play(Movie.objects.filter(user=request.user), entry_id)
            if play:
                return play, None
            return None, Response(
                {"detail": "History entry not found."}, status=HTTP.NOT_FOUND
            )
        try:
            tracker = BasicMedia.objects.get_media(request.user, media_type, entry_id)
        except (ObjectDoesNotExist, ValueError):
            return None, Response(
                {"detail": "History entry not found."},
                status=HTTP.NOT_FOUND,
            )

        if record_type == "movie_tracker" and tracker.plays.exists():
            return None, Response(
                {"detail": "Choose the current movie play.", "code": "stale_tracker"},
                status=HTTP.CONFLICT,
            )
        return tracker, None

    record_param = OpenApiParameter(
        "record_type",
        str,
        OpenApiParameter.QUERY,
        enum=["movie_play", "movie_tracker", "anime_movie_play"],
        description="Required for anime movie plays and accepted with positive movie play IDs.",
    )

    @extend_schema(
        operation_id="updateHistoryEntry",
        parameters=[
            record_param,
            _ENTRY_ID_PARAM,
            OpenApiParameter("media_type", str, OpenApiParameter.PATH),
        ],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT},
    )
    @rating_edit
    def patch(self, request, media_type, instance_id):
        """Update date, score, status or notes of the entry."""
        instance, error = self._instance(request, media_type, instance_id)
        if error:
            return error
        body = (
            request.data.dict()
            if hasattr(request.data, "dict")
            else dict(request.data or {})
        )
        if "date" in body and "end_date" not in body:
            body["end_date"] = body.pop("date")
        validated, problem = validate_body(body, media_type)
        if problem:
            return Response(
                {"detail": HTTP.BAD_REQUEST.phrase, "errors": str(problem)},
                status=HTTP.BAD_REQUEST,
            )
        if (
            request.query_params.get("record_type") == "anime_movie_play"
            and validated.get("status", Status.COMPLETED.value)
            != Status.COMPLETED.value
        ):
            return Response(
                {"detail": "A recorded movie watch must be completed."},
                status=HTTP.BAD_REQUEST,
            )
        if isinstance(instance, MoviePlay):
            with state_transaction(request.user.pk):
                instance, error = self._instance(request, media_type, instance_id)
                if error:
                    return error
                tracker = instance.movie
                if "end_date" in validated:
                    tracker.set_play_date(instance, validated.pop("end_date"))
                    validated["end_date"] = tracker.end_date
                for field, value in validated.items():
                    setattr(tracker, field, value)
                if validated:
                    tracker.save(update_fields=list(validated))
            return Response(
                {
                    "instance_id": int(instance_id),
                    "media_type": "movie",
                    "record_type": "movie_play",
                    "end_date": instance.end_date,
                    "score": tracker.score,
                    "status": tracker.status,
                }
            )
        for field, value in validated.items():
            if hasattr(instance, field):
                setattr(instance, field, value)
        instance.save()
        return Response(
            {
                "instance_id": instance.id,
                "media_type": media_type,
                "end_date": getattr(instance, "end_date", None),
                "score": getattr(instance, "score", None),
                "status": getattr(instance, "status", None),
            },
            status=HTTP.OK,
        )

    @extend_schema(
        operation_id="deleteHistoryEntry",
        parameters=[
            record_param,
            _ENTRY_ID_PARAM,
            OpenApiParameter("media_type", str, OpenApiParameter.PATH),
        ],
        responses={204: None, 409: OpenApiTypes.OBJECT},
    )
    def delete(self, request, media_type, instance_id):
        """Delete the play behind the entry (play-per-instance types only)."""
        if (
            media_type == "anime"
            and request.query_params.get("record_type") == "anime_movie_play"
        ):
            with state_transaction(request.user.pk):
                instance, error = self._instance(request, media_type, instance_id)
                if error:
                    return error
                instance.delete()
            return Response(status=HTTP.NO_CONTENT)
        if media_type not in INSTANCE_ENTRY_TYPES:
            return Response(
                {"detail": "This history entry cannot be deleted."},
                status=HTTP.BAD_REQUEST,
            )
        instance, error = self._instance(request, media_type, instance_id)
        if error:
            return error
        if isinstance(instance, MoviePlay):
            with state_transaction(request.user.pk):
                instance, error = self._instance(request, media_type, instance_id)
                if error:
                    return error
                instance.movie.remove_play(instance)
            return Response(status=HTTP.NO_CONTENT)
        historical = instance.history.order_by("-history_date").first()
        if historical is None:
            delete_instance_without_history(request.user, media_type, instance)
            return Response(status=HTTP.NO_CONTENT)
        try:
            delete_history_record_core(request.user, media_type, historical.history_id)
        except HistoryRecordNotFoundError:
            return Response(
                {"detail": "History record not found."}, status=HTTP.NOT_FOUND
            )
        except HistoryDeletionError as exc:
            return Response({"detail": exc.message}, status=HTTP.INTERNAL_SERVER_ERROR)
        return Response(status=HTTP.NO_CONTENT)


# /api/v1/history/saved-views/
class HistorySavedViewsView(drf_views.APIView):
    """Save the current History filters as a named sidebar view."""

    @extend_schema(
        operation_id="createHistorySavedView",
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        """Create a saved History view from {name, query}."""
        if request.user.is_demo:
            return Response(
                {"detail": "This section is view-only for demo accounts."},
                status=HTTP.FORBIDDEN,
            )
        name = str(request.data.get("name") or "").strip()[:100]
        if not name:
            return Response(
                {"detail": "Give the view a name."}, status=HTTP.BAD_REQUEST
            )
        last = (
            SavedView.objects.filter(user=request.user, media_type=HISTORY_VIEW_TYPE)
            .order_by("-position")
            .first()
        )
        saved = SavedView.objects.create(
            user=request.user,
            media_type=HISTORY_VIEW_TYPE,
            name=name,
            query=_saved_history_query({"query": str(request.data.get("query") or "")}),
            position=last.position + 1 if last else 0,
        )
        return Response(
            {"id": saved.id, "name": saved.name, "query": saved.query},
            status=HTTP.CREATED,
        )
