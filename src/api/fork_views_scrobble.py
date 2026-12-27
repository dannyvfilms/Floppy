# FORK: generic scrobble endpoint for third-party playback clients (e.g.
# streaming apps that aren't Plex/Jellyfin/Emby). Kept separate from
# fork_views_tracking.py since it's a public integration surface rather
# than a web-UI parity mirror. URL wiring lives in fork_urls.py.
import logging
import math
from datetime import UTC
from functools import partial
from http import HTTPStatus as HTTP  # noqa: N814
from uuid import UUID

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework import views as drf_views
from rest_framework.response import Response

import app.providers.tmdb
import app.providers.tvdb
from app import live_playback
from app.fork_services_episode import create_episode_watch, resolve_or_create_season
from app.metadata_utils import read_only_provider_counts
from app.models import (
    Episode,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    PlaybackProgress,
    Season,
    Sources,
    Status,
)
from app.providers import services
from app.providers.services import ProviderAPIError
from app.services.completion import select_preferred_activity_entry
from app.services.episode_scores import rate_episode
from app.services.sync_lock import state_transaction
from app.services.unwatch import retract_watch
from app.stats_utils import parse_runtime_to_minutes
from integrations.delivery import get_or_record_atomic_receipt
from integrations.models import IntegrationToken
from integrations.webhooks.generic_scrobble import (
    SCROBBLE_MIN_PROGRESS_MAX,
    SCROBBLE_MIN_PROGRESS_MIN,
    GenericScrobbleProcessor,
    is_played,
)
from integrations.webhooks.write_policy import minimum_stop_position_seconds

from . import fork_views_playback
from .helpers import (
    apply_episode_score,
    get_tracked_season,
    try_parse_datetime_input,
    validate_episode_score,
)
from .idempotency import execute_with_receipt

logger = logging.getLogger(__name__)

_ACTIONS = ("start", "pause", "stop", "unwatch")
_MEDIA_TYPES = (MediaTypes.MOVIE.value, MediaTypes.EPISODE.value)
_EVENT_TYPE_MAP = {
    "start": "media.play",
    "pause": "media.pause",
    "stop": "media.stop",
}
_UNSET = object()


class CompletionIdentitySerializer(serializers.Serializer):
    """A TMDB movie or a canonical TMDB series, season and episode."""

    media_type = serializers.ChoiceField(choices=("movie", "episode"), default="movie")
    tmdb = serializers.RegexField(r"\A[1-9][0-9]{0,19}\Z")
    season_number = serializers.IntegerField(
        min_value=0, max_value=2_147_483_647, required=False
    )
    episode_number = serializers.IntegerField(
        min_value=1, max_value=2_147_483_647, required=False
    )

    def validate(self, attrs):
        """Require both episode coordinates together and exclude them from movies."""
        coordinates = {"season_number", "episode_number"} & attrs.keys()
        expected = (
            {"season_number", "episode_number"}
            if attrs["media_type"] == "episode"
            else set()
        )
        if coordinates != expected:
            detail = "Provide season_number and episode_number only for episodes."
            raise serializers.ValidationError(detail)
        return attrs


class CompletionTimestampField(serializers.DateTimeField):
    """Require an explicit offset on the source viewing timestamp."""

    def enforce_timezone(self, value):
        """Reject naive wall-clock values before DRF applies the server timezone."""
        if timezone.is_naive(value):
            detail = "played_at must include a UTC offset."
            raise serializers.ValidationError(detail)
        return super().enforce_timezone(value)


class CompletionSerializer(CompletionIdentitySerializer):
    """A dated viewing and optional final resume position."""

    played_at = CompletionTimestampField()
    position_seconds = serializers.IntegerField(
        min_value=0, max_value=2_147_483_647, required=False
    )
    duration_seconds = serializers.IntegerField(
        min_value=1, max_value=2_147_483_647, required=False
    )


class CompletionCapabilitySerializer(serializers.Serializer):
    """Describe the exact type and supported episode coordinate."""

    version = serializers.IntegerField()
    media_type = serializers.CharField()
    tmdb = serializers.CharField(required=False)
    season_number = serializers.IntegerField(required=False)
    episode_number = serializers.IntegerField(required=False)


class CompletionReceiptSerializer(serializers.Serializer):
    """Describe one committed viewing and its original instant."""

    event_id = serializers.UUIDField()
    play_id = serializers.IntegerField()
    played_at = serializers.DateTimeField()
    media_type = serializers.CharField(required=False)
    tmdb = serializers.CharField(required=False)
    season_number = serializers.IntegerField(required=False)
    episode_number = serializers.IntegerField(required=False)


def _tracked_episode(user, identity):
    """Resolve one canonical episode in this user's tracked TV library entirely locally."""
    tmdb = identity["tmdb"]
    season_number = identity["season_number"]
    seasons = (
        Season.objects.select_related("related_tv", "item")
        .filter(
            user=user,
            related_tv__user=user,
            related_tv__item__media_type="tv",
            related_tv__item__source="tmdb",
            related_tv__item__media_id=tmdb,
            related_tv__active_episode_order__isnull=True,
            item__source="tmdb",
            item__media_type="season",
            item__media_id=tmdb,
            item__episode_order__isnull=True,
            item__season_number=season_number,
            item__episode_number__isnull=True,
            order_archived=False,
        )
        .exclude(item__library_media_type="anime")
    )
    try:
        season = seasons.get()
        bucket = season.item.library_media_type
        item = Item.objects.get(
            source="tmdb",
            media_type="episode",
            media_id=tmdb,
            episode_order__isnull=True,
            library_media_type="episode" if bucket == "season" else bucket,
            season_number=season_number,
            episode_number=identity["episode_number"],
        )
    except (
        Season.DoesNotExist,
        Season.MultipleObjectsReturned,
        Item.DoesNotExist,
        Item.MultipleObjectsReturned,
    ):
        return None
    return season, item


class CompletionView(drf_views.APIView):
    """Record a replay-safe completion for an existing tracked TMDB movie or episode."""

    @staticmethod
    def _tracked_movie(user, tmdb):
        return select_preferred_activity_entry(
            Movie.objects.filter(
                user=user,
                item__source=Sources.TMDB.value,
                item__media_type=MediaTypes.MOVIE.value,
                item__media_id=tmdb,
            )
        )

    @staticmethod
    def _unavailable():
        return Response(
            {"code": "ATOMIC_COMPLETION_UNAVAILABLE"},
            status=HTTP.SERVICE_UNAVAILABLE,
        )

    @staticmethod
    def _missing(media_type="movie"):
        return Response(
            {"code": f"{media_type.upper()}_NOT_TRACKED"}, status=HTTP.NOT_FOUND
        )

    @extend_schema(
        parameters=[CompletionIdentitySerializer],
        responses={200: CompletionCapabilitySerializer},
    )
    def get(self, request):
        """Confirm the credential, receiver and exact local media before a guarded POST."""
        if connection.vendor != "postgresql":
            return self._unavailable()
        serializer = CompletionIdentitySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        identity = serializer.validated_data
        if identity["media_type"] == "episode":
            if not _tracked_episode(request.user, identity):
                return self._missing("episode")
            return Response({"version": 1, **identity})
        if not self._tracked_movie(request.user, identity["tmdb"]):
            return self._missing()
        return Response({"version": 1, "media_type": "movie"})

    @extend_schema(
        request=CompletionSerializer,
        parameters=[
            OpenApiParameter(
                "Idempotency-Key", UUID, OpenApiParameter.HEADER, required=True
            ),
        ],
        responses={200: CompletionReceiptSerializer},
    )
    def post(self, request):
        """Append one dated watch. Replay only the same key and payload."""
        if connection.vendor != "postgresql":
            return self._unavailable()
        try:
            event_id = str(UUID(request.headers.get("Idempotency-Key", "")))
        except ValueError:
            return Response({"code": "INVALID_COMPLETION_KEY"}, status=HTTP.BAD_REQUEST)
        receipt_key = f"scrobble-completion-v1:{event_id}"
        serializer = CompletionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tmdb = serializer.validated_data["tmdb"]
        played_at = serializer.validated_data["played_at"]
        position = serializer.validated_data.get("position_seconds")
        duration = serializer.validated_data.get("duration_seconds")
        token = request.auth if isinstance(request.auth, IntegrationToken) else None

        is_episode = serializer.validated_data["media_type"] == "episode"
        episode_identity = (
            {
                key: serializer.validated_data[key]
                for key in ("media_type", "tmdb", "season_number", "episode_number")
            }
            if is_episode
            else {}
        )

        def stop_live_playback():
            state = live_playback.peek_user_playback_state(request.user.pk)
            expected_type = (
                MediaTypes.EPISODE.value if is_episode else MediaTypes.MOVIE.value
            )
            if not state or state.get("media_type") != expected_type:
                return
            if str(state.get("media_id")) != tmdb:
                return
            if is_episode and any(
                state.get(k) != episode_identity[k]
                for k in ("season_number", "episode_number")
            ):
                return
            live_playback.apply_playback_event(
                user_id=request.user.pk,
                event_type="media.stop",
                playback_media_type=expected_type,
                **(
                    {
                        k: episode_identity[k]
                        for k in ("season_number", "episode_number")
                    }
                    if is_episode
                    else {}
                ),
                media_id=tmdb,
                source=Sources.TMDB.value,
                view_offset_seconds=position,
                duration_seconds=duration,
                event_ts=min(played_at.timestamp(), timezone.now().timestamp()),
            )

        def record():
            # Keep this path local. Generic scrobbling can resolve remote
            # metadata and SQLite would hold its global writer lock here.
            with state_transaction(request.user.pk):
                if is_episode:
                    target = _tracked_episode(request.user, episode_identity)
                    if target is None:
                        return self._missing("episode")
                    season, item = target
                    result = create_episode_watch(
                        season,
                        item,
                        played_at,
                        external_id=receipt_key,
                        entry_source="scrobble",
                        project_after_commit=True,
                    )
                    play = result.episode
                    current = (
                        result.created
                        and not Episode.objects.filter(
                            related_season=season, item=item, end_date__gt=played_at
                        ).exists()
                    )
                else:
                    movie = self._tracked_movie(request.user, tmdb)
                    if movie is None:
                        return self._missing()
                    play, created = movie.watch(
                        played_at, external_id=receipt_key, entry_source="scrobble"
                    )
                    current = created and movie.end_date == played_at
                    item = movie.item
                if current:
                    if position is not None:
                        fork_views_playback.upsert_playback_progress(
                            request.user, item, position, duration, completed=True
                        )
                    transaction.on_commit(stop_live_playback, robust=True)
            return Response(
                {
                    "event_id": event_id,
                    "play_id": play.pk,
                    "played_at": play.end_date.astimezone(UTC).isoformat(),
                    **episode_identity,
                },
                status=HTTP.OK,
            )

        response, _ = get_or_record_atomic_receipt(
            request.user,
            receipt_key,
            request.data,
            record,
            token=token,
        )
        return response


def _parse_min_progress(raw_value):
    """Parse the optional completion threshold query parameter, or return an error."""
    if raw_value is None:
        return None, None
    try:
        value = float(raw_value)
    except (TypeError, ValueError):
        value = None
    if (
        value is None
        or not math.isfinite(value)
        or not SCROBBLE_MIN_PROGRESS_MIN <= value <= SCROBBLE_MIN_PROGRESS_MAX
    ):
        return None, Response(
            {
                "detail": (
                    f"'min_progress' must be a number from "
                    f"{SCROBBLE_MIN_PROGRESS_MIN} to {SCROBBLE_MIN_PROGRESS_MAX}."
                ),
            },
            status=HTTP.BAD_REQUEST,
        )
    return value, None


def _scrobble_request_error(data):
    """Return a 400 Response if the scrobble payload is malformed, else None."""
    action = data.get("action")
    if action not in _ACTIONS:
        return Response(
            {"detail": f"'action' must be one of {_ACTIONS}."},
            status=HTTP.BAD_REQUEST,
        )

    media_type = data.get("media_type")
    if media_type not in _MEDIA_TYPES:
        return Response(
            {"detail": f"'media_type' must be one of {_MEDIA_TYPES}."},
            status=HTTP.BAD_REQUEST,
        )

    ids = data.get("ids") or {}
    if not isinstance(ids, dict) or not any(
        ids.get(key) for key in ("tmdb", "imdb", "tvdb")
    ):
        return Response(
            {"detail": "'ids' must include at least one of tmdb/imdb/tvdb."},
            status=HTTP.BAD_REQUEST,
        )

    if media_type == MediaTypes.EPISODE.value and (
        data.get("season_number") is None or data.get("episode_number") is None
    ):
        return Response(
            {
                "detail": (
                    "'season_number' and 'episode_number' are required "
                    "for media_type 'episode'."
                ),
            },
            status=HTTP.BAD_REQUEST,
        )

    percent = data.get("progress_percent")
    if percent is not None and (
        isinstance(percent, bool)
        or not isinstance(percent, int | float)
        or not 0 <= percent <= 100  # noqa: PLR2004
    ):
        return Response(
            {"detail": "'progress_percent' must be a number from 0 to 100."},
            status=HTTP.BAD_REQUEST,
        )

    raw_played_at = data.get("played_at")
    if raw_played_at:
        try:
            try_parse_datetime_input(raw_played_at)
        except (TypeError, ValueError):
            return Response(
                {"detail": "Invalid played_at format."},
                status=HTTP.BAD_REQUEST,
            )

    if data.get("manual") is not None and not isinstance(data.get("manual"), bool):
        return Response(
            {"detail": "'manual' must be a boolean."},
            status=HTTP.BAD_REQUEST,
        )

    if "score" in data:
        _, score_error = validate_episode_score(data.get("score"))
        if score_error:
            return score_error

    return None


def _resolve_live_playback_media_id(media_type, ids):
    """Best-effort tmdb id resolution for the Now Playing card.

    Falls back to TMDB find() lookups when only imdb/tvdb ids are
    given. Failures are swallowed — the live card is best-effort and must
    never block a client's playback loop.
    """
    if ids.get("tmdb"):
        return str(ids["tmdb"])

    for key in ("imdb", "tvdb"):
        if not ids.get(key):
            continue
        try:
            find_response = app.providers.tmdb.find(ids[key], f"{key}_id")
        except Exception:
            logger.warning("Scrobble live-playback id resolution failed", exc_info=True)
            continue
        result_key = (
            "movie_results" if media_type == MediaTypes.MOVIE.value else "tv_results"
        )
        results = find_response.get(result_key) or []
        if results:
            return str(results[0]["id"])
    return None


def _scrobble_episode_address(data, user):
    ids = data["ids"]
    season, episode = int(data["season_number"]), int(data["episode_number"])
    source = data.get("coordinate_source")
    if source in ("tmdb", "tvdb"):
        return fork_views_playback.resume_episode_address(
            ids,
            season,
            episode,
            source,
            user,
        )
    episode_matches = set()
    direct_claims = []
    series_matches = {str(ids["tmdb"])} if ids.get("tmdb") else set()
    for key in ("tvdb", "imdb"):
        if not ids.get(key):
            continue
        try:
            found = app.providers.tmdb.find(ids[key], f"{key}_id")
        except ProviderAPIError as exc:
            if exc.status_code == HTTP.NOT_FOUND:
                continue
            raise
        episodes = found.get("tv_episode_results") or []
        shows = found.get("tv_results") or []
        series_coordinate = (
            source == "tvdb"
            and key == "tvdb"
            and not ids.get("tmdb")
            and not ids.get("imdb")
        )
        if series_coordinate:
            episodes = []
        if len(episodes) + len(shows) > 1:
            raise fork_views_playback.AmbiguousEpisode
        if not episodes and not shows:
            continue
        if shows:
            series_matches.add(str(shows[0]["id"]))
            continue
        result = episodes[0]
        direct_claims.append((key, str(ids[key])))
        if not all(
            type(result.get(field)) is int
            for field in ("show_id", "season_number", "episode_number", "id")
        ):
            raise fork_views_playback.AmbiguousEpisode
        episode_matches.add(
            (
                str(result["show_id"]),
                result["season_number"],
                result["episode_number"],
                str(result["id"]),
            )
        )
    if len(series_matches) > 1 or len(episode_matches) > 1:
        raise fork_views_playback.AmbiguousEpisode
    if not episode_matches:
        return fork_views_playback.resume_episode_address(
            ids,
            season,
            episode,
            source,
            user,
            resolved_series=next(iter(series_matches), None),
        )
    series, here_season, here_episode, native_id = episode_matches.pop()
    if series_matches and series not in series_matches:
        raise fork_views_playback.AmbiguousEpisode
    peer_series = None
    if (season, episode) != (here_season, here_episode) or source == "tvdb":
        if source == "tmdb" or not ids.get("tvdb"):
            raise fork_views_playback.AmbiguousEpisode
        peer_series = app.providers.tmdb.verified_tvdb_series_id(series)
        with read_only_provider_counts():
            origin = app.providers.tvdb.episode_by_id(ids["tvdb"])
        if not origin or (
            str(origin.get("episode_id")) != str(ids["tvdb"])
            or (origin.get("season_number"), origin.get("episode_number"))
            != (season, episode)
            or str(origin.get("series_id")) != peer_series
            or not app.providers.tvdb.series_accepts_tmdb_id(peer_series, series)
        ):
            raise fork_views_playback.AmbiguousEpisode
    return fork_views_playback.EpisodeAddress(
        series,
        here_season,
        here_episode,
        native_id,
        peer_series,
        peer_address=(season, episode, str(ids["tvdb"])) if peer_series else None,
        direct_claims=tuple(direct_claims),
    )


def _runtime_seconds(item):
    """Return the title's length in seconds, asking the provider if need be.

    A title scrobbled for the first time has no stored runtime yet (a
    background task fills it in later), and a percentage-only client has no
    other way to say how long it is. Failures give 0, never an error.
    """
    seconds = live_playback.runtime_seconds(item)
    if seconds:
        return seconds
    try:
        metadata = services.get_media_metadata(
            item.media_type.lower(),
            item.media_id,
            item.source,
        )
        minutes = parse_runtime_to_minutes(
            ((metadata or {}).get("details") or {}).get("runtime"),
        )
    except Exception:
        logger.warning("Scrobble runtime lookup failed", exc_info=True)
        return 0
    usable = live_playback.usable_runtime_minutes(minutes)
    return usable * 60 if usable else 0


def _has_remaining_viewing(user, item):
    """Whether a finished viewing of a movie is still recorded after unwatch.

    The saved resume point is only cleared once none is left, so unmarking one
    viewing never wipes the position of another one in progress (#2210).
    """
    if item.media_type != MediaTypes.MOVIE.value:
        return False
    movies = Movie.objects.filter(user=user, item=item)
    return (
        movies.filter(
            Q(status=Status.COMPLETED.value) | Q(end_date__isnull=False)
        ).exists()
        or MoviePlay.objects.filter(movie__in=movies).exists()
    )


# /api/v1/scrobble/
class ScrobbleView(drf_views.APIView):
    """Generic start/pause/stop/unwatch events for third-party clients.

    Authenticated the same way as the rest of the API (Bearer/API-Key
    token). "start" only updates the home page's Now Playing card; "pause" does
    too, and also stores a resume point when it carries a position (a player
    can exit while paused without ever sending "stop");
    "stop" additionally persists a durable progress/status update via the
    same shared logic the Plex/Jellyfin/Emby webhooks use internally.
    "unwatch" retracts a watch and clears its resume point, so a client that
    marked a title watched by hand can undo that mark without deleting the
    user's other plays.
    """

    @extend_schema(
        description=(
            "Record a playback start/pause/stop event from a third-party "
            "client, or retract a watch. Movies are identified by tmdb/imdb "
            "id; episodes additionally require season_number/episode_number. "
            "Anime clients may add an anidb id to pin the exact MyAnimeList "
            "cour. 'start' only updates the live Now Playing card; 'pause' "
            "also stores a resume point when it carries a position past the "
            "skim floor; 'stop' persists a durable watch/progress update; 'unwatch' "
            "retracts the recorded watch and clears the saved resume position."
        ),
        parameters=[
            OpenApiParameter(
                "min_progress",
                float,
                OpenApiParameter.QUERY,
                required=False,
                default=90,
                description=(
                    "Optional completion threshold percentage from 50 to 100 "
                    "for 'stop' events. Defaults to 90 when omitted. An explicit "
                    "'completed' flag still wins, and a supplied threshold "
                    "without a calculable progress value never falls back to "
                    "elapsed seconds."
                ),
            ),
        ],
        request={
            "application/json": {
                "type": "object",
                "required": ["action", "media_type", "ids"],
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(_ACTIONS),
                    },
                    "media_type": {
                        "type": "string",
                        "enum": list(_MEDIA_TYPES),
                    },
                    "ids": {
                        "type": "object",
                        "description": "At least one of tmdb/imdb/tvdb is required. For an episode, supply series IDs or a uniquely identified TVDB or IMDb episode.",
                        "properties": {
                            "tmdb": {"type": "string", "nullable": True},
                            "imdb": {"type": "string", "nullable": True},
                            "tvdb": {"type": "string", "nullable": True},
                            "anidb": {
                                "type": "string",
                                "nullable": True,
                                "description": "Optional, and never sufficient "
                                "on its own. When the user's Anime library "
                                "stores flat MyAnimeList rows, this names the "
                                "exact cour instead of inferring one from the "
                                "season and episode numbers. It selects the "
                                "entry, not the library shape: that follows "
                                "the user's Anime Provider and stays with the "
                                "show once it is tracked.",
                            },
                        },
                    },
                    "title": {"type": "string", "nullable": True},
                    "series_title": {
                        "type": "string",
                        "nullable": True,
                        "description": "Required (in effect) for media_type "
                        "'episode' to power live-card display and title "
                        "search fallback.",
                    },
                    "coordinate_source": fork_views_playback.COORDINATE_SOURCE_SCHEMA,
                    "season_number": {
                        "type": "integer",
                        "nullable": True,
                        "description": "Required for media_type 'episode'.",
                    },
                    "episode_number": {
                        "type": "integer",
                        "nullable": True,
                        "description": "Required for media_type 'episode'.",
                    },
                    "position_seconds": {"type": "integer", "nullable": True},
                    "duration_seconds": {"type": "integer", "nullable": True},
                    "progress_percent": {
                        "type": "number",
                        "nullable": True,
                        "minimum": 0,
                        "maximum": 100,
                        "description": "For a player that knows how far "
                        "through a title it is but not in seconds. Floppy "
                        "turns it into a position with duration_seconds, or "
                        "else the title's runtime. Ignored when "
                        "position_seconds is sent.",
                    },
                    "completed": {
                        "type": "boolean",
                        "nullable": True,
                        "description": "Only used by 'stop'. Overrides the "
                        "position/duration completion heuristic when given.",
                    },
                    "manual": {
                        "type": "boolean",
                        "nullable": True,
                        "description": "Only used by 'stop'. True when the "
                        "user marked the title watched by hand instead of "
                        "playing it. Something already watched is left as "
                        "it is rather than recorded again as a rewatch, so "
                        "the call is safe to repeat.",
                    },
                    "played_at": {
                        "type": "string",
                        "format": "date-time",
                        "nullable": True,
                        "description": "Used by 'stop' (defaults to now) and "
                        "by movie 'unwatch', where it names which viewing to "
                        "retract: the one finished at this time.",
                    },
                    "score": {
                        "type": "number",
                        "nullable": True,
                        "description": "Only used by 'stop', for media_type "
                        "'episode'. Sets the user's rating (0-10) on the "
                        "episode.",
                    },
                },
            },
        },
        responses={
            200: {
                "type": "object",
                "properties": {"detail": {"type": "string"}},
            },
            400: {
                "type": "object",
                "properties": {"detail": {"type": "string"}},
            },
            404: {
                "type": "object",
                "properties": {
                    "detail": {"type": "string"},
                    "errors": {"type": "string"},
                    "code": {"type": "string"},
                },
            },
            409: fork_views_playback.EPISODE_CONFLICT_SCHEMA,
            503: {
                "type": "object",
                "properties": {
                    "detail": {"type": "string"},
                    "code": {"type": "string"},
                    "retryable": {"type": "boolean"},
                },
            },
        },
    )
    def post(self, request):
        """Validate and apply a scrobble event."""

        def _execute():
            error = _scrobble_request_error(request.data)
            if error:
                return error
            min_progress, error = _parse_min_progress(
                request.query_params.get("min_progress"),
            )
            if error:
                return error

            data = {**request.data, "min_progress": min_progress}
            action = data.get("action")
            media_type = data.get("media_type")
            ids = data.get("ids") or {}
            if media_type == MediaTypes.EPISODE.value:
                error = fork_views_playback.identifier_error(data, media_type)
                if error:
                    return error
                try:
                    address = _scrobble_episode_address(data, request.user)
                except (fork_views_playback.AmbiguousEpisode, ProviderAPIError) as exc:
                    if action in ("start", "pause"):
                        if ids.get("anidb") and request.user.anime_enabled:
                            self._update_live_playback(
                                request.user,
                                action,
                                media_type,
                                ids,
                                data,
                                require_anime=True,
                            )
                        else:
                            self._update_live_playback(
                                request.user,
                                action,
                                media_type,
                                ids,
                                data,
                            )
                        return Response({"detail": "accepted"}, status=HTTP.OK)
                    if isinstance(exc, fork_views_playback.AmbiguousEpisode):
                        raise
                    if exc.status_code == HTTP.NOT_FOUND:
                        raise fork_views_playback.AmbiguousEpisode from exc
                    return Response(
                        {
                            "detail": "Could not verify the episode.",
                            "code": "PROVIDER_UNAVAILABLE",
                            "retryable": True,
                        },
                        status=HTTP.SERVICE_UNAVAILABLE,
                    )
                try:
                    return self._apply_episode_address(request, data, address)
                except fork_views_playback.AmbiguousEpisode:
                    resolved_series = (
                        address.series
                        if address.source == "tmdb"
                        else getattr(address, "tmdb_series", None)
                    )
                    fallback = fork_views_playback.tvdb_fallback_address(
                        ids,
                        int(data["season_number"]),
                        int(data["episode_number"]),
                        data.get("coordinate_source"),
                        request.user,
                        resolved_series,
                    )
                    if fallback is None:
                        raise
                    return self._apply_episode_address(request, data, fallback)
            return self._apply_scrobble(request, data)

        raw_min_progress = request.query_params.get("min_progress")
        receipt_payload = (
            {
                "body": request.data,
                "query": {"min_progress": raw_min_progress},
            }
            if raw_min_progress is not None
            else None
        )
        return execute_with_receipt(request, _execute, payload=receipt_payload)

    def _apply_episode_address(self, request, data, address):
        ids = data["ids"]
        action = data["action"]
        media_type = data["media_type"]
        with address.for_write(request.user) as local:
            normalized = {
                **data,
                "ids": {local.source: local.series},
                "season_number": local.season,
                "episode_number": local.episode,
            }
            if ids.get("anidb"):
                normalized["ids"]["anidb"] = ids["anidb"]
            if action == "start":
                self._update_live_playback(
                    request.user,
                    action,
                    media_type,
                    normalized["ids"],
                    normalized,
                    address=local,
                )
                return Response({"detail": "accepted"}, status=HTTP.OK)
            if local.native_id:
                return self._apply_verified_episode(request, normalized, local)
            return self._apply_scrobble(request, normalized, address=local)

    def _apply_verified_episode(self, request, data, address):
        user = request.user
        action = data["action"]
        unwatch = action == "unwatch"
        if unwatch:
            item = address.item(user, create=False)
            retracted = False
            if item:
                raw_played_at = data.get("played_at")
                result = retract_watch(
                    user,
                    item,
                    played_at=try_parse_datetime_input(raw_played_at)
                    if raw_played_at
                    else None,
                )
                retracted = bool(result.deleted_plays or result.rows_reverted)
                if not _has_remaining_viewing(user, item):
                    with state_transaction(user.pk):
                        PlaybackProgress.objects.filter(user=user, item=item).delete()
            return Response(
                {"detail": "accepted", "retracted": retracted},
                status=HTTP.OK,
            )
        is_pause = action == "pause"
        if is_pause:
            existing = address.item(user, create=False)
            if not self._pause_is_resumable(
                user, "episode", data["ids"], data, item=existing
            ):
                self._update_live_playback(
                    user, "pause", "episode", data["ids"], data, address=address
                )
                return Response({"detail": "accepted"}, status=HTTP.OK)
        item = address.item(user, create=True)
        if item is None:
            raise fork_views_playback.AmbiguousEpisode
        parsed = {
            **data,
            "completed": False if is_pause else data.get("completed"),
            "manual": None if is_pause else data.get("manual"),
            "played_at": try_parse_datetime_input(data["played_at"])
            if data.get("played_at") and action == "stop"
            else None,
        }
        completed = False if is_pause else is_played(parsed)
        if completed or (action == "stop" and "score" in data):
            season = resolve_or_create_season(
                user,
                item.media_id,
                item.source,
                item.season_number,
                "anime" if item.library_media_type == "anime" else "",
            )
            if completed:
                GenericScrobbleProcessor().record_episode_play(
                    user, item, season, season.related_tv, parsed
                )
            if action == "stop" and "score" in data:
                score, _ = validate_episode_score(data["score"])
                rate_episode(season, item.episode_number, score, item=item)
        self._store_playback_progress(user, parsed, completed=completed, item=item)
        transaction.on_commit(
            partial(
                self._update_live_playback,
                user,
                action,
                "episode",
                parsed["ids"],
                parsed,
                address=address,
            )
        )
        return Response({"detail": "accepted"}, status=HTTP.OK)

    def _apply_scrobble(self, request, data, *, address=None):
        action = data["action"]
        media_type = data["media_type"]
        ids = data["ids"]

        if action == "unwatch":
            return self._unwatch(request, data)

        self._update_live_playback(
            request.user, action, media_type, ids, data, address=address
        )

        if action == "pause" and not self._pause_is_resumable(
            request.user, media_type, ids, data
        ):
            return Response({"detail": "accepted"}, status=HTTP.OK)
        if action not in ("stop", "pause"):
            return Response({"detail": "accepted"}, status=HTTP.OK)

        raw_played_at = data.get("played_at")
        payload = {
            "media_type": media_type,
            "ids": ids,
            "title": data.get("title"),
            "series_title": data.get("series_title"),
            "season_number": data.get("season_number"),
            "episode_number": data.get("episode_number"),
            "position_seconds": data.get("position_seconds"),
            "duration_seconds": data.get("duration_seconds"),
            "progress_percent": data.get("progress_percent"),
            "min_progress": data.get("min_progress"),
            # A pause is never a finished play, whatever the position.
            "completed": False if action == "pause" else data.get("completed"),
            "manual": None if action == "pause" else data.get("manual"),
            "played_at": try_parse_datetime_input(raw_played_at)
            if raw_played_at and action == "stop"
            else None,
        }
        try:
            GenericScrobbleProcessor().process_payload(payload, request.user)
        except ProviderAPIError as exc:
            logger.warning(
                "Scrobble stop media resolution failed: provider=%s status=%s",
                exc.provider,
                exc.status_code,
                exc_info=True,
            )
            if exc.status_code == HTTP.NOT_FOUND:
                return Response(
                    {
                        "detail": "Could not resolve media.",
                        "code": "MEDIA_NOT_FOUND",
                    },
                    status=HTTP.NOT_FOUND,
                )
            return Response(
                {
                    "detail": "Could not resolve media.",
                    "code": "PROVIDER_UNAVAILABLE",
                    "retryable": True,
                },
                status=HTTP.SERVICE_UNAVAILABLE,
            )
        except Exception:
            logger.exception("Failed to process generic scrobble payload.")
            return Response(
                {"detail": "Could not resolve media."},
                status=HTTP.NOT_FOUND,
            )

        self._store_playback_progress(
            request.user,
            payload,
            completed=is_played(payload),
        )

        if (
            action == "stop"
            and "score" in request.data
            and media_type == MediaTypes.EPISODE.value
        ):
            self._apply_episode_score(request.user, payload, request.data["score"])

        return Response({"detail": "accepted"}, status=HTTP.OK)

    def _unwatch(self, request, data):
        """Retract a watch and clear its resume point.

        Resolves the item with the same ids a stop uses, then hands off to
        ``retract_watch`` so an attributable play is removed while the user's
        other plays are left alone. An item Floppy never tracked is accepted
        as a no-op: unmarking something that is already unmarked is the same
        outcome, and a retry must not fail.
        """
        try:
            item = fork_views_playback.resolve_video_item(
                request.user,
                data.get("media_type"),
                data.get("ids") or {},
                data.get("season_number"),
                data.get("episode_number"),
                create=False,
            )
        except ProviderAPIError as exc:
            logger.warning(
                "Scrobble unwatch media resolution failed: provider=%s status=%s",
                exc.provider,
                exc.status_code,
                exc_info=True,
            )
            if exc.status_code == HTTP.NOT_FOUND:
                return Response(
                    {"detail": "Could not resolve media.", "code": "MEDIA_NOT_FOUND"},
                    status=HTTP.NOT_FOUND,
                )
            return Response(
                {
                    "detail": "Could not resolve media.",
                    "code": "PROVIDER_UNAVAILABLE",
                    "retryable": True,
                },
                status=HTTP.SERVICE_UNAVAILABLE,
            )
        except Exception:
            logger.exception("Failed to resolve media for scrobble unwatch.")
            return Response(
                {"detail": "Could not resolve media."},
                status=HTTP.NOT_FOUND,
            )

        retracted = False
        if item is not None:
            raw_played_at = data.get("played_at")
            result = retract_watch(
                request.user,
                item,
                played_at=try_parse_datetime_input(raw_played_at)
                if raw_played_at
                else None,
            )
            retracted = bool(result.deleted_plays or result.rows_reverted)
            if not _has_remaining_viewing(request.user, item):
                with state_transaction(request.user.pk):
                    PlaybackProgress.objects.filter(
                        user=request.user,
                        item=item,
                    ).delete()

        return Response({"detail": "accepted", "retracted": retracted}, status=HTTP.OK)

    def _pause_is_resumable(self, user, media_type, ids, data, *, item=_UNSET):
        """Whether a pause is a real resume point worth persisting.

        A client that exits while paused never sends a stop, so a pause is the
        last durable signal. It must carry a position (or percentage), clear
        the same skim floor a stop does, and never overwrite a finished play's
        stored progress.
        """
        position = data.get("position_seconds")
        percent = data.get("progress_percent")
        if position is not None:
            floor = minimum_stop_position_seconds(data.get("duration_seconds"))
            if position < floor:
                return False
        elif percent is None or percent < 1:
            return False
        try:
            if item is _UNSET:
                item = fork_views_playback.resolve_video_item(
                    user,
                    media_type,
                    ids,
                    data.get("season_number"),
                    data.get("episode_number"),
                    create=False,
                )
            return (
                item is None
                or not PlaybackProgress.objects.filter(
                    user=user, item=item, completed=True
                ).exists()
            )
        except Exception:
            logger.warning("Scrobble pause pre-check failed", exc_info=True)
            return True

    def _apply_episode_score(self, user, payload, raw_score):
        """Set the episode's rating; failures are logged, never raised.

        Validity was already checked in `_scrobble_request_error`; this just
        resolves the already-persisted episode and applies it.
        """
        score, _ = validate_episode_score(raw_score)
        try:
            item = fork_views_playback.resolve_video_item(
                user,
                payload["media_type"],
                payload["ids"],
                payload.get("season_number"),
                payload.get("episode_number"),
                create=False,
            )
            if item is None:
                return
            season = get_tracked_season(
                user, item.media_id, item.source, item.season_number
            )
            if season is None:
                return
            apply_episode_score(season, item.episode_number, score)
        except Exception:
            logger.warning("Scrobble episode-score update failed", exc_info=True)

    def _store_playback_progress(self, user, payload, *, completed, item=None):
        """Persist the durable resume position; failures are never raised.

        The processor has just resolved/created the Item, so this is a cheap
        lookup. Exposed to clients via /api/v1/playback/progress/.
        """
        position = payload.get("position_seconds")
        percent = payload.get("progress_percent")
        if position is None and percent is None:
            return
        try:
            if item is None:
                item = fork_views_playback.resolve_video_item(
                    user,
                    payload["media_type"],
                    payload["ids"],
                    payload.get("season_number"),
                    payload.get("episode_number"),
                    create=False,
                )
            if item is None:
                return
            duration = payload.get("duration_seconds")
            if position is None:
                # Percentage-only client: the length comes from the title.
                duration = duration or _runtime_seconds(item) or None
                position = live_playback.position_from_percent(percent, duration)
                if position is None:
                    return
            fork_views_playback.upsert_playback_progress(
                user,
                item,
                max(0, int(position)),
                max(0, int(duration)) if duration is not None else None,
                completed=completed,
            )
        except Exception:
            logger.warning("Scrobble playback-progress update failed", exc_info=True)

    def _update_live_playback(
        self, user, action, media_type, ids, data, *, address=None, require_anime=False
    ):
        """Update the Now Playing card; failures are logged, never raised."""
        try:
            source = address.source if address else Sources.TMDB.value
            media_id = (
                address.series
                if address
                else (
                    None
                    if require_anime
                    else _resolve_live_playback_media_id(media_type, ids)
                )
            )
            season_number = data.get("season_number")
            episode_number = data.get("episode_number")
            series_title = data.get("series_title")
            image = None

            if (
                media_type == MediaTypes.EPISODE.value
                and ids.get("anidb")
                and not (address and address.native_id)
            ):
                identity = GenericScrobbleProcessor().resolve_anime_live_identity(
                    user,
                    {
                        "tmdb_id": ids.get("tmdb"),
                        "imdb_id": ids.get("imdb"),
                        "tvdb_id": ids.get("tvdb"),
                        "anidb_id": ids.get("anidb"),
                    },
                    season_number,
                    episode_number,
                )
                if require_anime and not identity:
                    return
                if identity:
                    source = identity["source"]
                    media_id = identity["media_id"]
                    season_number = identity["season_number"]
                    episode_number = identity["episode_number"]
                    series_title = identity.get("series_title") or series_title
                    image = identity.get("image")

            live_playback.apply_playback_event(
                user_id=user.id,
                event_type=_EVENT_TYPE_MAP[action],
                playback_media_type=media_type,
                media_id=media_id,
                source=source,
                title=data.get("title"),
                series_title=series_title,
                episode_title=data.get("title")
                if media_type == MediaTypes.EPISODE.value
                else None,
                season_number=season_number,
                episode_number=episode_number,
                view_offset_seconds=data.get("position_seconds"),
                duration_seconds=data.get("duration_seconds"),
                progress_percent=data.get("progress_percent"),
                image=image,
            )
        except Exception:
            logger.warning("Scrobble live-playback update failed", exc_info=True)
