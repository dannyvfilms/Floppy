from drf_spectacular.extensions import (
    OpenApiAuthenticationExtension,
    OpenApiSerializerFieldExtension,
)
from drf_spectacular.renderers import (
    OpenApiJsonRenderer,
    OpenApiJsonRenderer2,
    OpenApiYamlRenderer,
    OpenApiYamlRenderer2,
)
from drf_spectacular.utils import OpenApiParameter, extend_schema
from drf_spectacular.views import SpectacularAPIView

from api.helpers import (
    MEDIA_STATUS_MAP,
    MEDIA_TYPE_COMPLETE_VALID_LIST,
    MEDIA_TYPE_VALID_LIST,
)
from app.services.metadata_fields import CATALOG_PROVIDERS, FIELDS, RATING_PROVIDERS
from app.stats_utils import MEDIA_TYPE_HOURS_ORDER
from integrations.availability import COLLECTION_FILTER_VALUES

FLOPPY_ADDRESS_PROPERTIES = {
    "floppy_id": {"type": "string", "format": "uuid"},
    "floppy_kind": {
        "type": "string",
        "enum": ["movie", "show", "season", "episode"],
    },
}
FLOPPY_REFERENCE_PROPERTIES = {
    **FLOPPY_ADDRESS_PROPERTIES,
    "group_id": {"type": "string", "format": "uuid"},
}


class OpenApiTextYamlRenderer(OpenApiYamlRenderer):
    """Render OpenAPI YAML schemas with text/yaml content-type for in-browser display."""

    media_type = "text/yaml"


@extend_schema(exclude=True)
class LiveSchemaView(SpectacularAPIView):
    """Serve the dynamic OpenAPI schema with text/yaml and inline display headers."""

    renderer_classes = [
        OpenApiTextYamlRenderer,
        OpenApiYamlRenderer,
        OpenApiYamlRenderer2,
        OpenApiJsonRenderer,
        OpenApiJsonRenderer2,
    ]

    # ``URL_FORMAT_OVERRIDE`` is disabled project-wide, so ``?format=`` is
    # honoured here only. Other values fall back to Accept negotiation (#1049).
    FORMAT_QUERY_RENDERERS = {
        "json": OpenApiJsonRenderer2,
        "yaml": OpenApiTextYamlRenderer,
    }

    def perform_content_negotiation(self, request, force=False):
        """Let ``?format=json|yaml`` pick the renderer; otherwise use Accept."""
        renderer_class = self.FORMAT_QUERY_RENDERERS.get(request.query_params.get("format"))
        if renderer_class is not None:
            renderer = renderer_class()
            return renderer, renderer.media_type
        return super().perform_content_negotiation(request, force)

    def get(self, request, *args, **kwargs):
        """Serve dynamic OpenAPI schema with text/yaml content-type and inline disposition."""
        response = super().get(request, *args, **kwargs)
        is_json = request.accepted_renderer.format == "json"
        disposition = "attachment" if request.query_params.get("download") == "1" else "inline"
        response["Content-Disposition"] = (
            f'{disposition}; filename="openapi-live.{"json" if is_json else "yaml"}"'
        )
        return response


STATUS_LABELS_BY_CODE = {code: label for label, code in MEDIA_STATUS_MAP.items()}


_PROVIDER_ORDER = {
    "type": "array", "uniqueItems": True,
    "items": {"type": "string", "enum": list(CATALOG_PROVIDERS)},
}
_FIELD_ENTRY = {
    "type": "object",
    "required": ["value", "origin", "provider", "language"],
    "properties": {
        "value": {"type": "string", "nullable": True},
        "origin": {"type": "string", "enum": ["provider", "manual", "shared", "unknown", "unavailable"]},
        "provider": {"type": "string", "nullable": True},
        "language": {"type": "string", "nullable": True},
        "source_kind": {"type": "string"},
        "source_id": {"type": "string", "format": "uuid"},
        "image_url": {"type": "string", "description": "Renderable artwork URL; value retains the original reference."},
    },
}
_RATING_VISIBILITY = {
    "type": "object", "additionalProperties": False,
    "properties": {provider: {"type": "boolean"} for provider in RATING_PROVIDERS},
}
METADATA_PREFERENCES_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "default_order": _PROVIDER_ORDER,
        "field_orders": {
            "type": "object", "additionalProperties": False,
            "properties": dict.fromkeys(FIELDS, _PROVIDER_ORDER),
        },
        "rating_visibility": _RATING_VISIBILITY,
    },
}
_RATING_ENTRY = {
    "type": "object", "required": ["score", "scale", "vote_count"],
    "properties": {
        "score": {"type": "number"}, "scale": {"type": "number"},
        "vote_count": {"type": "integer", "nullable": True},
    },
}
METADATA_SELECTION_SCHEMA = {
    "type": "object", "additionalProperties": True,
    "properties": {
        "field_selection": {"type": "object", "additionalProperties": _FIELD_ENTRY, "required": list(FIELDS)},
        "provider_ratings": {"type": "object", "additionalProperties": _RATING_ENTRY},
        "metadata_active_fields": {"type": "array", "items": {"type": "string", "enum": list(FIELDS)}},
        "rating_visibility": _RATING_VISIBILITY,
        "metadata_field_url_template": {
            "type": "string", "description": "Private edit URL. Replace {field} with the field name.",
        },
        "editor": {
            "type": "object",
            "description": "Editable custom-metadata specs and current values for PATCH on the item metadata route.",
            "additionalProperties": True,
        },
    },
}

DETAIL_PAGE_SCHEMA = {
    **METADATA_SELECTION_SCHEMA,
    "properties": {
        **METADATA_SELECTION_SCHEMA["properties"],
        "children": {
            "type": "object",
            "properties": {
                "grouped_anime": {
                    "type": "boolean",
                    "description": "On anime titles, true for a show organized into seasons and false for a flat title.",
                },
            },
            "additionalProperties": True,
        },
    },
}

MEDIA_TYPE_PARAM = OpenApiParameter(
    name="media_type",
    type=str,
    location=OpenApiParameter.PATH,
    enum=MEDIA_TYPE_VALID_LIST,
    description="Media type. Does not include `season`/`episode` — those are "
    "addressed via separate path segments under `tv`.",
)

LIBRARY_MEDIA_TYPE_PARAM = OpenApiParameter(
    name="library_media_type",
    type=str,
    location=OpenApiParameter.QUERY,
    required=False,
    description="Library the tv show, season or episode is stored in. Set to "
    "`anime` for titles in the Anime library; omitted means the regular TV library.",
)

MEDIA_TYPE_COMPLETE_PARAM = OpenApiParameter(
    name="media_type",
    type=str,
    location=OpenApiParameter.PATH,
    enum=MEDIA_TYPE_COMPLETE_VALID_LIST,
    description=(
        "Media type, including `season` and `episode`. POST to a media-type "
        "collection creates a new consumption; omitted status defaults to "
        "Planning. Use the history/{consumption_id} route to update one "
        "specific existing consumption. A `video` is created by its first "
        "play (`/videos/{source}/{media_id}/plays/`), not by this POST."
    ),
)

MEDIA_TYPE_TV_ONLY_PARAM = OpenApiParameter(
    name="media_type",
    type=str,
    location=OpenApiParameter.PATH,
    enum=["tv"],
    description="Episode-level operations are only supported for `tv` media.",
)

STATISTICS_MEDIA_TYPE_PARAM = OpenApiParameter(
    name="media_type",
    type=str,
    location=OpenApiParameter.QUERY,
    required=False,
    enum=list(MEDIA_TYPE_HOURS_ORDER),
    description="Limit statistics to one media type. Send a single bucket from "
    "the statistics list (`tv`, `movie`, `anime`, `manga`, `game`, `boardgame`, "
    "`podcast`, `video`, `music`, `book`, `comic`). Omitted returns every type "
    "and ignores the user's saved Statistics filter. A comma-separated or "
    "unknown value returns 400 with the valid list.",
)

MEDIA_LIST_FILTER_PARAMS = [
    OpenApiParameter(
        name="representation",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["full", "sync"],
        description=(
            "Defaults to full. For movie and tv, sync returns only item identity, "
            "basic metadata, status, dates, progress, notes and next-episode coordinates. "
            "The pagination envelope is unchanged."
        ),
    ),
    OpenApiParameter(
        name="updated_since",
        type=str,
        location=OpenApiParameter.QUERY,
        description=(
            "ISO 8601 date or datetime. Only entries changed at or after it, "
            "judged by each result's `updated_at`, which moves on any edit "
            "(status, score, progress, dates, notes, lists, tags, episodes). "
            "Pair with `GET /library/activity/` to skip a sync when nothing "
            "changed and `GET /library/deleted/` for removed entries."
        ),
    ),
    OpenApiParameter(
        name="status",
        type=str,
        location=OpenApiParameter.QUERY,
        many=True,
        description=(
            "Repeated status values. Accepts numeric codes 0=Planning, "
            "1=In progress, 2=Paused, 3=Completed, 4=Dropped; labels; "
            "`all`; and `no_status`."
        ),
    ),
    OpenApiParameter(
        name="rating",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["all", "rated", "not_rated"],
    ),
    OpenApiParameter(
        name="rating_min",
        type=float,
        location=OpenApiParameter.QUERY,
        description="Match items rated at or above this score (0-10).",
    ),
    OpenApiParameter(
        name="rating_max",
        type=float,
        location=OpenApiParameter.QUERY,
        description="Match items rated at or below this score (0-10).",
    ),
    OpenApiParameter(
        name="collection",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=sorted(COLLECTION_FILTER_VALUES),
    ),
    OpenApiParameter(
        name="progress",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["all", "caught_up", "not_caught_up"],
        description="Currently meaningful for TV and anime lists.",
    ),
    OpenApiParameter(
        name="initial",
        type=str,
        location=OpenApiParameter.QUERY,
        description="A to Z rail: `a`-`z`, `0-9` or `other`; anything else means all titles.",
    ),
    OpenApiParameter(
        name="separate_entries", type=str, enum=["0", "1"], location=OpenApiParameter.QUERY,
        description="Show each matching tracking entry separately for movies, anime, manga, games and books.",
    ),
    OpenApiParameter(name="group_by", type=str, enum=["item", "series", "franchise"], location=OpenApiParameter.QUERY),
    OpenApiParameter(name="group", type=str, location=OpenApiParameter.QUERY, description="Games group key from the library groups response."),
    OpenApiParameter(
        name="genre",
        type=str,
        location=OpenApiParameter.QUERY,
        many=True,
        description="Repeat for multiple genres.",
    ),
    OpenApiParameter(
        name="genre_mode",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["and", "or", "not"],
    ),
    OpenApiParameter(
        name="implied_genre",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Music-only implied genre filter.",
    ),
    OpenApiParameter(name="year", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(
        name="completed_date_from",
        type=str,
        location=OpenApiParameter.QUERY,
        description=(
            "Match items completed on or after this date (YYYY-MM-DD), "
            "independent of release year."
        ),
    ),
    OpenApiParameter(
        name="completed_date_to",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Match items completed on or before this date (YYYY-MM-DD).",
    ),
    OpenApiParameter(
        name="release_date_from",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Match items released on or after this date (YYYY-MM-DD).",
    ),
    OpenApiParameter(
        name="release_date_to",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Match items released on or before this date (YYYY-MM-DD).",
    ),
    OpenApiParameter(
        name="date_added_from",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Match items added to the library on or after this date (YYYY-MM-DD).",
    ),
    OpenApiParameter(
        name="date_added_to",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Match items added to the library on or before this date (YYYY-MM-DD).",
    ),
    OpenApiParameter(
        name="completed_date_within",
        type=int,
        location=OpenApiParameter.QUERY,
        description=(
            "Match the last N units instead of a completed_date_from/_to range "
            "(1-999); see completed_date_within_unit."
        ),
    ),
    OpenApiParameter(
        name="completed_date_within_unit",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["days", "weeks", "months", "years"],
    ),
    OpenApiParameter(
        name="release_date_within",
        type=int,
        location=OpenApiParameter.QUERY,
        description=(
            "Match the last N units instead of a release_date_from/_to range "
            "(1-999); see release_date_within_unit."
        ),
    ),
    OpenApiParameter(
        name="release_date_within_unit",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["days", "weeks", "months", "years"],
    ),
    OpenApiParameter(
        name="date_added_within",
        type=int,
        location=OpenApiParameter.QUERY,
        description=(
            "Match the last N units instead of a date_added_from/_to range "
            "(1-999); see date_added_within_unit."
        ),
    ),
    OpenApiParameter(
        name="date_added_within_unit",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["days", "weeks", "months", "years"],
    ),
    OpenApiParameter(
        name="release",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["all", "released", "not_released"],
    ),
    OpenApiParameter(name="source", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(
        name="media_status",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Provider metadata status, not the user's tracking status.",
    ),
    OpenApiParameter(name="language", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(name="country", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(
        name="platform",
        type=str,
        location=OpenApiParameter.QUERY,
        many=True,
        description="Repeat for multiple platforms; comma-separated values are also accepted.",
    ),
    OpenApiParameter(
        name="platform_mode",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["and", "or", "not"],
    ),
    OpenApiParameter(name="origin", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(name="format", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(
        name="video_format",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["short", "regular", "live", "archive", "unknown"],
        description=(
            "Videos only: the item's format class. `unknown` matches videos "
            "whose format has not been classified. Separate from `format`, "
            "which matches a collected copy's format."
        ),
    ),
    OpenApiParameter(name="author", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(name="provider", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(
        name="tag",
        type=str,
        location=OpenApiParameter.QUERY,
        many=True,
        description="Repeat for multiple tags; comma-separated values are also accepted.",
    ),
    OpenApiParameter(
        name="tag_mode",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["and", "or", "not"],
    ),
    OpenApiParameter(
        name="tag_exclude",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Legacy alias for `tag=<value>&tag_mode=not`.",
    ),
    OpenApiParameter(name="search", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(name="title", type=str, location=OpenApiParameter.QUERY),
    OpenApiParameter(
        name="title_mode", type=str, location=OpenApiParameter.QUERY,
        enum=["contains", "not_contains", "is", "is_not", "starts_with", "ends_with"],
    ),
    OpenApiParameter(
        name="sort",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=[
            "score",
            "audience_rating",
            "critic_rating",
            "title",
            "author",
            "popularity",
            "progress",
            "runtime",
            "time_to_beat",
            "platform",
            "plays",
            "time_watched",
            "release_date",
            "date_added",
            "start_date",
            "end_date",
            "last_watched",
            "next_episode_air_date",
            "activity_or_release",
            "time_left",
            "added",
            "updated",
            "itemid",
            "mediaid",
            "type",
            "source",
            "id",
            "ended",
            "started",
        ],
        description="Legacy `field_asc`/`field_desc` suffixes remain accepted.",
    ),
    OpenApiParameter(
        name="direction",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["asc", "desc"],
    ),
    OpenApiParameter(
        name="limit",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Maximum 200; defaults to 20.",
    ),
    OpenApiParameter(
        name="offset",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Zero-based result offset; defaults to 0.",
    ),
]

MEDIA_LIST_ROOT_PARAMS = [
    OpenApiParameter(
        name="media_type",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=MEDIA_TYPE_COMPLETE_VALID_LIST,
        description="Optional type restriction; omitted returns the default media types.",
    ),
    OpenApiParameter(
        name="exclude",
        type=str,
        location=OpenApiParameter.QUERY,
        many=True,
        description="Root-list type exclusions; repeated and comma-separated syntax are accepted.",
    ),
    *MEDIA_LIST_FILTER_PARAMS,
]

MEDIA_LIST_INCLUDE_PARAM = OpenApiParameter(
    name="include",
    type=str,
    location=OpenApiParameter.QUERY,
    description=(
        "Optional comma-separated extra item fields. `backdrop` adds "
        "`results[].item.backdrop`: a 16:9 artwork URL, or null when no usable "
        "backdrop is cached yet. Omitted means not requested. A null does not "
        "always mean the artwork does not exist: a background warm may fill it "
        "for a later request, so clients should use their own fallback and "
        "avoid polling every null. Applies to the full representation."
    ),
)

HISTORY_LIST_PARAMS = [
    OpenApiParameter(
        name="artwork",
        type=str,
        location=OpenApiParameter.QUERY,
        description="`list` adds `landscape`, `landscape_pending` and `release_year` to every grouped entry.",
    ),
    OpenApiParameter(
        name="limit",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Maximum days (or entries, when `flat=1`); maximum 200, defaults to 20.",
    ),
    OpenApiParameter(
        name="offset",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Zero-based offset over days (or entries, when `flat=1`); defaults to 0.",
    ),
    OpenApiParameter(
        name="max_entries_per_day",
        type=int,
        location=OpenApiParameter.QUERY,
        description=(
            "Override the per-day entry cap (default and max 200) applied to "
            "day-grouped results. Ignored when `flat=1`, which paginates over "
            "individual entries instead of days and is never capped per day."
        ),
    ),
    OpenApiParameter(
        name="flat",
        type=str,
        location=OpenApiParameter.QUERY,
        description="`1` or `true` returns a flat, per-entry list (paginated by "
        "`limit`/`offset` over entries) instead of day-grouped buckets.",
    ),
    OpenApiParameter(
        name="logging_style",
        type=str,
        location=OpenApiParameter.QUERY,
        enum=["sessions", "repeats"],
        description="Overrides the user's saved game history logging style for this request.",
    ),
    OpenApiParameter(
        name="types",
        type=str,
        location=OpenApiParameter.QUERY,
        many=True,
        description="Media type filter; repeated and comma-separated syntax are "
        "accepted. Alias of `media_type`.",
    ),
    OpenApiParameter(
        name="media_type",
        type=str,
        location=OpenApiParameter.QUERY,
        many=True,
        description="Media type filter; repeated and comma-separated syntax are "
        "accepted. Alias of `types`.",
    ),
    OpenApiParameter(
        name="start_date",
        type=str,
        location=OpenApiParameter.QUERY,
        description="ISO date; restricts results to entries on/after this date.",
    ),
    OpenApiParameter(
        name="end_date",
        type=str,
        location=OpenApiParameter.QUERY,
        description="ISO date; restricts results to entries on/before this date.",
    ),
    OpenApiParameter(
        name="genre",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Filter by genre name.",
    ),
    OpenApiParameter(
        name="implied_genre",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Filter music entries by an implied (derived) genre name.",
    ),
    OpenApiParameter(
        name="genre_any",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Match any comma-separated name across genres and implied genres.",
    ),
    OpenApiParameter(
        name="media_id",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Restrict to entries for one item's media_id (requires `source`).",
    ),
    OpenApiParameter(
        name="source",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Restrict to entries for one item's provider source (requires `media_id`).",
    ),
    OpenApiParameter(
        name="person_source",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Restrict to entries credited to a person, by provider source "
        "(requires `person_id`).",
    ),
    OpenApiParameter(
        name="person_id",
        type=str,
        location=OpenApiParameter.QUERY,
        description="Restrict to entries credited to a person, by provider person "
        "id (requires `person_source`).",
    ),
    OpenApiParameter(
        name="album",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Restrict music entries to one album id.",
    ),
    OpenApiParameter(
        name="artist",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Restrict music entries to one artist's album id.",
    ),
    OpenApiParameter(
        name="tv",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Restrict episode entries to one TV show id.",
    ),
    OpenApiParameter(
        name="season",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Restrict episode entries to one season id.",
    ),
    OpenApiParameter(
        name="season_number",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Restrict episode entries to a season number (requires "
        "`media_id`/`source`).",
    ),
    OpenApiParameter(
        name="podcast_show",
        type=int,
        location=OpenApiParameter.QUERY,
        description="Restrict podcast entries to one show id.",
    ),
]


class BearerAuthenticationScheme(OpenApiAuthenticationExtension):
    """Describe the custom bearer token auth scheme for OpenAPI generation."""

    target_class = "api.authentication.BearerAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, _auto_schema):
        """Return the OpenAPI security scheme for bearer authentication."""
        return {
            "type": "http",
            "scheme": "bearer",
        }


class ApiKeyAuthenticationScheme(OpenApiAuthenticationExtension):
    """Describe the custom API key auth scheme for OpenAPI generation."""

    target_class = "api.authentication.APIKeyAuthentication"
    name = "ApiKeyAuth"

    def get_security_definition(self, _auto_schema):
        """Return the OpenAPI security scheme for header-based API keys."""
        return {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
        }


class ListenBrainzAuthenticationScheme(OpenApiAuthenticationExtension):
    """Describe the ListenBrainz-compatible token header."""

    target_class = "api.authentication.ListenBrainzTokenAuthentication"
    name = "listenBrainzToken"

    def get_security_definition(self, _auto_schema):
        """Return the protocol's ``Authorization: Token <token>`` scheme."""
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "ListenBrainz token in the form `Token <token>`.",
        }


class PlaybackSurfaceAuthenticationScheme(OpenApiAuthenticationExtension):
    """Describe the revocable, device-only playback surface credential."""

    target_class = "api.fork_views_playback_surface.SurfaceDeviceAuthentication"
    name = "playbackSurface"

    def get_security_definition(self, _auto_schema):
        """Return the authorization header used by registered devices."""
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "Device credential in the form `PlaybackSurface <credential>`.",
        }


class StatusFieldExtension(OpenApiSerializerFieldExtension):
    """Describe the real wire format of StatusField for OpenAPI generation."""

    target_class = "api.serializers.StatusField"

    def map_serializer_field(self, auto_schema, direction):
        """Return the OpenAPI schema for status: integer code, string label on write."""
        return {
            "type": "integer",
            "enum": sorted(STATUS_LABELS_BY_CODE),
            "x-enumNames": [
                STATUS_LABELS_BY_CODE[code] for code in sorted(STATUS_LABELS_BY_CODE)
            ],
            "description": (
                "Responses always return the integer code. Requests (POST/PATCH) "
                "may alternatively send the status label as a case-insensitive "
                'string (e.g. "completed", "In Progress") instead of the integer '
                "code.\n\nInteger mapping: "
                + ", ".join(
                    f"{code} = {STATUS_LABELS_BY_CODE[code]}"
                    for code in sorted(STATUS_LABELS_BY_CODE)
                )
            ),
            "nullable": True,
        }
