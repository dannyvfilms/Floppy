"""Personal media associations for tracked videos (issue #1978).

The caller's own links from a tracked video to a title or a person. Shared
provider metadata and YouTube game attribution are never touched: these rows
live beside ``VideoGameLink`` without feeding it.
"""

from http import HTTPStatus as HTTP  # noqa: N814

from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models import MediaAssociation
from app.services import media_associations as service

from .fork_views_video import _tracked_video


def _forbidden(request):
    return Response(
        {"detail": "This section is view-only for demo accounts."}, status=HTTP.FORBIDDEN
    )


def _number(request, name):
    """Read an optional non-negative query number; anything else is absent."""
    value = request.query_params.get(name, "")
    return int(value) if value.isdecimal() else None


def _source_item(request, source, media_id, media_type=None):
    """Resolve a tracked source without exposing another viewer's media."""
    if media_type is None:
        video = _tracked_video(request, source, media_id)
        return video.item if video else None
    item = service.find_item(
        source,
        media_id,
        media_type,
        user=request.user,
        season_number=_number(request, "season_number"),
        episode_number=_number(request, "episode_number"),
    )
    return item if service.user_tracks_item(request.user, item) else None


class VideoAssociationCandidatesView(APIView):
    """GET /api/v1/associations/candidates/?target_type=item|person&q=text.

    Searches titles and people Floppy already knows, returning the stable
    identities an association is created from. No free-text target is accepted.
    """

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        """Return known titles or people matching the query."""
        target_type = request.query_params.get("target_type")
        query = request.query_params.get("q", "")
        if target_type == "item":
            results = service.candidate_items(query, user=request.user)
        elif target_type == "person":
            results = service.candidate_people(query)
        else:
            return Response(
                {"detail": "target_type must be 'item' or 'person'."}, status=HTTP.BAD_REQUEST
            )
        return Response({"results": results})


class VideoAssociationsView(APIView):
    """GET and POST /api/v1/videos/<source>/<media_id>/associations/."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, source, media_id, media_type=None):
        """List the caller's associations for this tracked video."""
        item = _source_item(request, source, media_id, media_type)
        if item is None:
            return Response({"detail": "Media not found"}, status=HTTP.NOT_FOUND)
        rows = service.associations_for_source(request.user, item)
        return Response({"results": [service.association_payload(row) for row in rows]})

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request, source, media_id, media_type=None):
        """Associate this tracked video with one known title or person."""
        if getattr(request.user, "is_demo", False):
            return _forbidden(request)
        item = _source_item(request, source, media_id, media_type)
        if item is None:
            return Response({"detail": "Media not found"}, status=HTTP.NOT_FOUND)
        data = request.data if isinstance(request.data, dict) else {}
        target_type = str(data.get("target_type") or "").strip()
        target_item = target_person = None
        if target_type == MediaAssociation.TargetKind.ITEM:
            target_source = str(data.get("target_source") or data.get("source") or "").strip()
            target_media_id = str(
                data.get("target_media_id") or data.get("media_id") or ""
            ).strip()
            target_media_type = str(data.get("target_media_type") or "").strip() or None
            if target_source and target_media_id:
                target_item = service.find_item(target_source, target_media_id, target_media_type, user=request.user)
            if target_item is None:
                return Response({"detail": "Target title not found"}, status=HTTP.NOT_FOUND)
        elif target_type == MediaAssociation.TargetKind.PERSON:
            person_source = str(
                data.get("person_source") or data.get("target_source") or data.get("source") or ""
            ).strip()
            person_id = str(
                data.get("person_id") or data.get("target_media_id") or data.get("media_id") or ""
            ).strip()
            if person_source and person_id:
                target_person = service.find_person(person_source, person_id)
            if target_person is None:
                return Response({"detail": "Target person not found"}, status=HTTP.NOT_FOUND)
        try:
            row = service.add_association(
                request.user,
                item,
                target_type,
                target_item=target_item,
                target_person=target_person,
            )
        except service.AssociationError as exc:
            status = (
                HTTP.CONFLICT
                if exc.code == "duplicate"
                else HTTP.NOT_FOUND
                if exc.code == "not_found"
                else HTTP.BAD_REQUEST
            )
            return Response({"detail": str(exc.messages[0])}, status=status)
        return Response(service.association_payload(row), status=HTTP.CREATED)


class VideoAssociationDetailView(APIView):
    """DELETE /api/v1/videos/<source>/<media_id>/associations/<id>/."""

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    def delete(self, request, source, media_id, association_id, media_type=None):
        """Remove one of the caller's associations; other targets are untouched."""
        if getattr(request.user, "is_demo", False):
            return _forbidden(request)
        item = _source_item(request, source, media_id, media_type)
        if item is None:
            return Response({"detail": "Media not found"}, status=HTTP.NOT_FOUND)
        removed = MediaAssociation.objects.filter(
            user=request.user, source_item=item, pk=association_id
        ).delete()[0]
        if not removed:
            return Response({"detail": "Association not found"}, status=HTTP.NOT_FOUND)
        return Response(status=HTTP.NO_CONTENT)


class PersonalMediaView(APIView):
    """GET /api/v1/associations/personal/ - the caller's media linked to a target.

    Query: ``target_type=item&source=&media_id=&media_type=`` or
    ``target_type=person&source=&person_id=``. Only the signed-in viewer's
    associations are ever returned.
    """

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        """Return the caller's linked media for the requested target."""
        target_type = request.query_params.get("target_type")
        if target_type == "item":
            source = request.query_params.get("source", "")
            media_id = request.query_params.get("media_id", "")
            media_type = request.query_params.get("media_type") or None
            target = service.find_item(source, media_id, media_type, user=request.user) if source and media_id else None
            if target is None:
                return Response({"results": []})
            rows = service.associations_for_target_item(request.user, target)
        elif target_type == "person":
            source = request.query_params.get("source", "")
            person_id = request.query_params.get("person_id", "")
            target = service.find_person(source, person_id) if source and person_id else None
            if target is None:
                return Response({"results": []})
            rows = service.associations_for_target_person(request.user, target)
        else:
            return Response(
                {"detail": "target_type must be 'item' or 'person'."}, status=HTTP.BAD_REQUEST
            )
        return Response({"results": service.personal_media_payloads(rows, request.user)})
