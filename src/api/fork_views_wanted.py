# FORK: per-copy covers and wanted volumes (physical manga and comics).
"""Endpoints for a copy's own cover and for volumes the user wants."""

from http import HTTPStatus as HTTP  # noqa: N814

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import views as drf_views
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from app import cover_views, image_cache, local_covers
from app.models import CollectionEntry, WantedCopy
from app.services import wanted_copies

from .fork_views_metadata import ItemCoverView
from .helpers import body_too_large_response


def _not_found():
    return Response({"detail": "Copy not found."}, status=HTTP.NOT_FOUND)


class _CopyCoverView(drf_views.APIView):
    """One copy's cover, in the contract the shared cover editor reads."""

    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def _copy(self, request, copy_id):
        raise NotImplementedError

    def _get(self, request, copy_id):
        copy = self._copy(request, copy_id)
        if copy is None:
            return _not_found()

        def shown(url):
            return image_cache.rewrite_image_url(url, request=request)

        return Response({
            "current": shown(copy.image or copy.item.image),
            # DELETE is offered only when there is a cover of its own to drop.
            "custom": bool(copy.image),
            "candidates": [
                {"title": row["title"], "image": shown(row["image"])}
                for row in cover_views._candidates(request.user, copy.item)
            ],
        })

    def _post(self, request, copy_id):
        too_large = body_too_large_response(
            request, local_covers.MAX_COVER_BYTES, "That image is larger than 10 MB.",
        )
        if too_large is not None:
            return too_large
        copy = self._copy(request, copy_id)
        if copy is None:
            return _not_found()
        try:
            value = ItemCoverView.stored_cover(request, local_covers)
        except local_covers.CoverError as error:
            return Response({"detail": error.message}, status=HTTP.BAD_REQUEST)
        wanted_copies.set_copy_cover(copy, value)
        return Response({"id": copy.id, "image": value}, status=HTTP.OK)

    def _delete(self, request, copy_id):
        copy = self._copy(request, copy_id)
        if copy is None:
            return _not_found()
        wanted_copies.set_copy_cover(copy, "")
        return Response(status=HTTP.NO_CONTENT)


# /api/v1/collection/[entry_id]/cover/
class CollectionEntryCoverView(_CopyCoverView):
    """The cover of one owned copy."""

    def _copy(self, request, copy_id):
        return (
            CollectionEntry.objects.select_related("item")
            .filter(id=copy_id, user=request.user)
            .first()
        )

    @extend_schema(operation_id="getCollectionEntryCover", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, entry_id):
        """Return the copy's cover and other covers on offer."""
        return self._get(request, entry_id)

    @extend_schema(operation_id="setCollectionEntryCover", request=OpenApiTypes.OBJECT,
                   responses={200: OpenApiTypes.OBJECT})
    def post(self, request, entry_id):
        """Give the copy an uploaded or linked cover."""
        return self._post(request, entry_id)

    @extend_schema(operation_id="removeCollectionEntryCover", responses={204: None})
    def delete(self, request, entry_id):
        """Go back to the item's artwork."""
        return self._delete(request, entry_id)


# /api/v1/collection/wanted/[wanted_id]/cover/
class WantedCopyCoverView(_CopyCoverView):
    """The cover of one wanted copy."""

    def _copy(self, request, copy_id):
        return wanted_copies.pending(request.user, id=copy_id).first()

    @extend_schema(operation_id="getWantedCopyCover", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, wanted_id):
        """Return the wanted copy's cover and other covers on offer."""
        return self._get(request, wanted_id)

    @extend_schema(operation_id="setWantedCopyCover", request=OpenApiTypes.OBJECT,
                   responses={200: OpenApiTypes.OBJECT})
    def post(self, request, wanted_id):
        """Give the wanted copy an uploaded or linked cover."""
        return self._post(request, wanted_id)

    @extend_schema(operation_id="removeWantedCopyCover", responses={204: None})
    def delete(self, request, wanted_id):
        """Go back to the item's artwork."""
        return self._delete(request, wanted_id)


# /api/v1/collection/wanted/[wanted_id]/
class WantedCopyView(drf_views.APIView):
    """Stop wanting one volume."""

    @extend_schema(operation_id="removeWantedCopy", responses={204: None})
    def delete(self, request, wanted_id):
        """Remove a wanted copy. The collection is untouched."""
        copy = wanted_copies.pending(request.user, id=wanted_id).first()
        if copy is None:
            return _not_found()
        cover = copy.image
        WantedCopy.objects.filter(id=copy.id).delete()
        local_covers.discard_if_unused(cover)
        return Response(status=HTTP.NO_CONTENT)


# /api/v1/collection/wanted/[wanted_id]/acquire/
class WantedCopyAcquireView(drf_views.APIView):
    """Add a wanted volume to the collection."""

    @extend_schema(operation_id="acquireWantedCopy", request=None,
                   responses={201: OpenApiTypes.OBJECT})
    def post(self, request, wanted_id):
        """Create the owned copy, keeping its number, format and cover."""
        entry = wanted_copies.acquire(request.user, wanted_id)
        if entry is None:
            return _not_found()
        return Response({"id": entry.id}, status=HTTP.CREATED)
