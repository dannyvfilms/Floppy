"""Typed public Floppy addresses and owner-bound catalog and watch actions."""

from http import HTTPStatus

from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models import Episode, FloppyIdentity, MoviePlay
from app.services.floppy_identity import can_view_identity, set_relationship
from app.services.identity_watches import (
    IdentityWatchError,
    addressed_plays,
    addressed_watch_transaction,
    play_reference,
    record_addressed_watch,
    watch_summary,
)
from app.services.metadata_fields import archived_metadata_fields, selection_controls

from .authentication import HasScope
from .fork_views_detail import (
    DETAIL_TRACKING_LIMIT,
    DetailPageView,
    PublicDetailRead,
    detail_identity_controls,
)
from .fork_views_metadata import PRIVATE_METADATA_HEADERS
from .helpers import try_parse_datetime_input
from .schema import DETAIL_PAGE_SCHEMA, FLOPPY_ADDRESS_PROPERTIES


def _visible(kind, public_id, viewer, *, public_list=None):
    rows = FloppyIdentity.objects.select_related("item")
    identity = get_object_or_404(rows, pk=public_id, **({"kind": kind} if kind else {}))
    if not can_view_identity(identity, viewer, public_list=public_list):
        raise Http404
    return identity


def _error(code, status):
    messages = {
        "invalid_relationship": "Choose a valid relationship and scope.",
        "identity_kind_mismatch": "These identity types do not support this relationship.",
        "explicit_non_link": "An explicit unlink prevents this relationship.",
        "identity_unavailable": "This source is unavailable.",
        "unsupported_watch": "Select an individual episode or movie to add a watch.",
        "missing_source": "This source is unavailable.",
        "invalid_edition": "Choose an edition of this title.",
        "edition_required": "Choose which edition you watched.",
        "watch_conflict": "This watch operation already addresses another play.",
        "invalid_entry": "The selected edition does not support these entry fields.",
        "invalid_date": "Supply an ISO date or date and time.",
    }
    return Response(
        {"code": code, "detail": messages.get(code, "This action is unavailable.")},
        status=status,
    )


_DETAIL_SCHEMA = {
    "type": "object",
    "properties": {
        **DETAIL_PAGE_SCHEMA["properties"],
        **FLOPPY_ADDRESS_PROPERTIES,
        "canonical_url": {"type": "string"},
        "source_available": {"type": "boolean"},
        "metadata_archived": {"type": "boolean"},
        "unavailable_title": {"type": "string"},
        "identity_actions": {"type": "object"},
        "editions": {"type": "array", "items": {"type": "object"}},
        "relationships": {"type": "array", "items": {"type": "object"}},
        "watch_count": {"type": "integer"},
        "watches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "play_type": {
                        "type": "string",
                        "enum": ["movieplay", "anime", "episode"],
                    },
                    "play_id": {"type": "integer"},
                    "play_url": {"type": "string"},
                    "played_at": {
                        "type": "string",
                        "format": "date-time",
                        "nullable": True,
                    },
                    "selected_edition": {
                        "type": "string",
                        "format": "uuid",
                        "nullable": True,
                    },
                    "addressed_identity": {
                        "type": "string",
                        "format": "uuid",
                        "nullable": True,
                    },
                },
            },
        },
    },
    "required": ["floppy_id", "floppy_kind", "canonical_url", "source_available"],
    "additionalProperties": True,
}


class FloppyIdentityView(APIView):
    """Read this permanent address, including its visible relationship controls."""

    permission_classes = [PublicDetailRead]

    @extend_schema(responses={200: _DETAIL_SCHEMA})
    def get(self, request, kind, public_id):
        """Read one typed address in the current viewer or explicit public context."""
        viewer = (
            request.user
            if request.user.is_authenticated
            and request.query_params.get("public_view") != "1"
            else None
        )
        public_list = request.query_params.get("public_list")
        identity = _visible(kind, public_id, viewer, public_list=public_list)
        item = identity.item
        if item is None:
            # Its published metadata survives an unavailable source. Other
            # members may be private and are not a substitute for this address.
            info = detail_identity_controls(request, identity, viewer)
            archived = archived_metadata_fields(identity, viewer)
            can_clear = bool(
                archived["active_fields"] and viewer and not viewer.is_demo
                and HasScope("metadata:write").has_permission(request, None)
            )
            detail = Response({
                **info, **selection_controls(archived, identity, can_edit=can_clear),
                "source_available": False, "metadata_archived": True, "unavailable_title": identity.original_title,
                "title": archived["field_selection"]["title"]["value"],
            }, headers=PRIVATE_METADATA_HEADERS)
        else:
            is_child = item.media_type in ("season", "episode")
            media_type = item.media_type
            if item.library_media_type == "anime":
                media_type = "anime"
            elif is_child:
                media_type = "tv"
            detail = DetailPageView().get(
                request, media_type, item.source, item.media_id, addressed_item=item
            )
            if detail.status_code == HTTPStatus.OK:
                detail.data.update(
                    source_available=True,
                    source=item.source,
                    media_id=item.media_id,
                    media_type=item.media_type if is_child else media_type,
                    season_number=item.season_number,
                    episode_number=item.episode_number,
                )
        if detail.status_code == HTTPStatus.OK:
            detail.data.update(
                watch_summary(identity, viewer, limit=DETAIL_TRACKING_LIMIT)
            )
        return detail


class FloppyRelationshipRequest(serializers.Serializer):
    """A decision explicitly names its other endpoint, family and authority."""

    target = serializers.UUIDField(required=False)
    source_reference_id = serializers.IntegerField(required=False, min_value=1)
    relationship = serializers.ChoiceField(
        choices=("title", "edition", "version", "part", "source")
    )
    scope = serializers.ChoiceField(choices=("personal", "shared"))


class FloppyRelationshipView(APIView):
    """Make an explicit relationship decision in the viewer's permitted scope."""

    @extend_schema(
        request=FloppyRelationshipRequest,
        responses={
            200: OpenApiTypes.OBJECT,
            400: OpenApiTypes.OBJECT,
            409: OpenApiTypes.OBJECT,
        },
    )
    def post(self, request, kind, public_id, operation):
        """Apply one catalog decision after checking both endpoints."""
        if request.user.is_demo:
            raise PermissionDenied
        data = FloppyRelationshipRequest(data=request.data)
        data.is_valid(raise_exception=True)
        submitted = data.validated_data
        shared = submitted["scope"] == "shared"
        if shared and not request.user.has_perm("app.manage_floppy_catalog"):
            return Response(
                {"detail": "Catalog permission is required."},
                status=HTTPStatus.FORBIDDEN,
            )
        identity = _visible(kind, public_id, request.user)
        source_relation = submitted["relationship"] == "source"
        if source_relation:
            from integrations.external_references import set_playback_source_target
            from integrations.models import ExternalReference

            if (
                shared
                or "target" in submitted
                or "source_reference_id" not in submitted
            ):
                return _error("invalid_relationship", HTTPStatus.BAD_REQUEST)
            if operation == "link" and not identity.item_id:
                raise Http404
            try:
                changed = set_playback_source_target(
                    request.user,
                    submitted["source_reference_id"],
                    identity.item if operation == "link" else None,
                    addressed=identity,
                )
            except ExternalReference.DoesNotExist as exc:
                raise Http404 from exc
            return Response({"changed": changed, "floppy_id": str(identity.pk)})
        if "target" not in submitted or "source_reference_id" in submitted:
            return _error("invalid_relationship", HTTPStatus.BAD_REQUEST)
        target = _visible(None, submitted["target"], request.user)
        actions = {
            ("link", "title"): "link",
            ("unlink", "title"): "unlink",
            ("link", "edition"): "link_edition",
            ("unlink", "edition"): "unlink_edition",
            ("link", "version"): "same_edition",
            ("unlink", "version"): "different_edition",
            ("link", "part"): "add_part",
            ("unlink", "part"): "remove_part",
        }
        try:
            changed = set_relationship(
                request.user,
                identity,
                target,
                actions[operation, submitted["relationship"]],
                shared=shared,
            )
        except ValidationError as exc:
            return _error(
                exc.code,
                HTTPStatus.CONFLICT
                if exc.code == "explicit_non_link"
                else HTTPStatus.BAD_REQUEST,
            )
        return Response({"changed": changed, "floppy_id": str(identity.pk)})


class FloppyWatchEntry(serializers.Serializer):
    """Optional tracking-form values for a new manual consumption."""

    criteria = serializers.DictField(required=False)
    score_is_manual = serializers.BooleanField(required=False)
    start_date = serializers.CharField(required=False, allow_null=True)
    score = serializers.DecimalField(
        max_digits=3,
        decimal_places=1,
        min_value=0,
        max_value=10,
        required=False,
        allow_null=True,
    )
    notes = serializers.CharField(required=False, allow_blank=True)
    entry_source = serializers.CharField(
        required=False, allow_blank=True, max_length=50
    )
    progress = serializers.IntegerField(required=False, min_value=0)

    def validate_start_date(self, value):
        """Use the same ISO date and timezone rules as the watch date."""
        if value is None:
            return None
        try:
            return try_parse_datetime_input(value)
        except (ValueError, TypeError) as error:
            message = "Supply an ISO date or date and time."
            raise serializers.ValidationError(message) from error


class FloppyWatchRequest(serializers.Serializer):
    """Optional edition, watch time and replay identifier selected by the caller."""

    entry = FloppyWatchEntry(required=False)
    edition = serializers.UUIDField(required=False)
    played_at = serializers.CharField(required=False)
    operation_id = serializers.UUIDField(required=False)


class FloppyWatchView(APIView):
    """Record a true movie or episode play for the authenticated account."""

    @extend_schema(
        request=FloppyWatchRequest,
        responses={
            200: OpenApiTypes.OBJECT,
            201: OpenApiTypes.OBJECT,
            409: OpenApiTypes.OBJECT,
        },
    )
    def post(self, request, kind, public_id):
        """Append or replay a manual watch for the caller."""
        form = FloppyWatchRequest(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        identity = _visible(kind, public_id, request.user)
        edition = (
            _visible(kind, data["edition"], request.user)
            if data.get("edition")
            else None
        )
        try:
            at = (
                try_parse_datetime_input(data["played_at"])
                if data.get("played_at")
                else None
            )
        except (TypeError, ValueError):
            return _error("invalid_date", HTTPStatus.BAD_REQUEST)
        try:
            play, created = record_addressed_watch(
                request.user,
                identity,
                edition,
                played_at=at,
                operation_id=data.get("operation_id"),
                entry=data.get("entry"),
            )
        except IdentityWatchError as exc:
            status = (
                HTTPStatus.CONFLICT
                if exc.code in ("edition_required", "watch_conflict")
                else HTTPStatus.BAD_REQUEST
            )
            return _error(
                exc.code,
                HTTPStatus.NOT_FOUND if exc.code == "missing_source" else status,
            )
        return Response(
            {
                "floppy_id": str(identity.pk),
                **play_reference(identity, play._meta.model_name, play.pk),
                "created": created,
            },
            status=HTTPStatus.CREATED if created else HTTPStatus.OK,
        )


class FloppyPlayView(APIView):
    """Edit or remove one of this viewer's plays using its concrete instance ID."""

    @extend_schema(
        request=inline_serializer(
            name="FloppyPlayDate", fields={"played_at": serializers.CharField()}
        ),
        responses={200: OpenApiTypes.OBJECT},
    )
    def patch(self, request, kind, public_id, play_type, play_id):
        """Set the date of the selected, privately owned play."""
        try:
            played_at = try_parse_datetime_input(request.data.get("played_at"))
        except (TypeError, ValueError):
            return _error("invalid_date", HTTPStatus.BAD_REQUEST)
        with addressed_watch_transaction(request.user):
            identity = _visible(kind, public_id, request.user)
            play = get_object_or_404(
                addressed_plays(identity, request.user, play_type), pk=play_id
            )
            if isinstance(play, MoviePlay):
                movie = play.movie
                movie.set_play_date(play, played_at)
                movie.save(update_fields=["end_date"])
            else:
                play.end_date = played_at
                if isinstance(play, Episode):
                    play.save(update_fields=["end_date"], project_after_commit=True)
                else:
                    play.save(update_fields=["end_date"])
        return Response(
            {"floppy_id": str(identity.pk), "play_id": play_id, "played_at": played_at}
        )

    @extend_schema(responses={204: None})
    def delete(self, request, kind, public_id, play_type, play_id):
        """Delete the selected play while preserving other viewers and instances."""
        with addressed_watch_transaction(request.user):
            identity = _visible(kind, public_id, request.user)
            play = get_object_or_404(
                addressed_plays(identity, request.user, play_type), pk=play_id
            )
            if isinstance(play, MoviePlay):
                play.movie.remove_play(play)
            else:
                play.delete()
        return Response(status=HTTPStatus.NO_CONTENT)
