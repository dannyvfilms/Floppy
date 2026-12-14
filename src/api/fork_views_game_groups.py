# FORK: browsable IGDB franchise/collection catalogue endpoints for games.
# They delegate to `app.game_group_views.load_game_group`, the same loader the
# web franchise/series pages use, so web and API membership never diverge:
# every catalogue game is returned, tracked or not, with the viewer's card
# state attached where a tracked row exists. No tracker is ever written here.
import logging
from http import HTTPStatus as HTTP  # noqa: N814

from django.http import Http404
from django.urls import reverse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import views as drf_views
from rest_framework.response import Response

from app import game_group_views
from app.providers import services

from .contract_serializers import DetailErrorSerializer

logger = logging.getLogger(__name__)

GAME_GROUP_PARAMS = [
    OpenApiParameter(name="page", type=int, location=OpenApiParameter.QUERY),
    OpenApiParameter(name="limit", type=int, location=OpenApiParameter.QUERY),
    OpenApiParameter(
        name="sort",
        type=str,
        location=OpenApiParameter.QUERY,
        description="release_asc (default), release_desc, title, or title_desc",
    ),
    OpenApiParameter(
        name="library_only",
        type=bool,
        location=OpenApiParameter.QUERY,
        description="Only games the viewer already tracks",
    ),
]

DEFAULT_LIMIT = 60
MAX_LIMIT = 200


def _bad_request(detail):
    return Response({"detail": detail}, status=HTTP.BAD_REQUEST)


def _game_group_response(request, kind, source, group_id):
    sort = request.query_params.get("sort") or "release_asc"
    if sort not in game_group_views.GAME_GROUP_SORTS:
        return _bad_request(
            "sort must be one of: release_asc, release_desc, title, title_desc.",
        )
    try:
        page = int(request.query_params.get("page") or 1)
        limit = int(request.query_params.get("limit") or DEFAULT_LIMIT)
    except (TypeError, ValueError):
        return _bad_request("page and limit must be integers.")
    if page < 1 or not 1 <= limit <= MAX_LIMIT:
        return _bad_request(f"page must be at least 1 and limit between 1 and {MAX_LIMIT}.")
    library_only = request.query_params.get("library_only") in {"1", "true", "yes", True}

    try:
        entity, entries = game_group_views.load_game_group(
            kind, source, group_id, sort=sort, library_only=library_only
        )
    except Http404:
        return Response(
            {"detail": "Franchise or collection not found."}, status=HTTP.NOT_FOUND
        )
    except services.ProviderNotConfiguredError as exc:
        logger.warning("Game group provider failed: %s", exc)
        return Response(
            {
                "detail": str(exc),
                "errors": {
                    "provider": exc.provider,
                    "provider_label": exc.provider_label,
                    "settings_path": reverse(
                        "provider_detail", kwargs={"slug": exc.provider}
                    ),
                },
            },
            status=HTTP.BAD_GATEWAY,
        )
    except services.ProviderAPIError as exc:
        logger.warning("Game group provider failed: %s", exc)
        return Response(
            {"detail": f"{exc.provider_label} is currently unavailable."},
            status=HTTP.BAD_GATEWAY,
        )

    page_entries, pagination = game_group_views.paginate_entries(entries, page, limit)
    return Response(
        game_group_views.game_group_contract(
            request.user, entity, page_entries, pagination,
            sort=sort, library_only=library_only,
        )
    )


class _GameGroupView(drf_views.APIView):
    kind = None
    operation_id = None
    summary = ""

    def get(self, request, source, group_id):
        return _game_group_response(request, self.kind, source, group_id)


def _entity_schema(operation_id, summary):
    return extend_schema(
        operation_id=operation_id,
        summary=summary,
        parameters=GAME_GROUP_PARAMS,
        responses={200: dict, 400: DetailErrorSerializer, 404: DetailErrorSerializer, 502: DetailErrorSerializer},
    )


# /api/v1/franchises/[source]/[group_id]/ (+ /games/)
class FranchiseView(_GameGroupView):
    """One IGDB franchise and a page of its games."""

    kind = "franchise"

    @_entity_schema("getFranchise", "One IGDB franchise and a page of its games")
    def get(self, request, source, group_id):
        """Return one IGDB franchise and a page of its games."""
        return super().get(request, source, group_id)


class FranchiseGamesView(_GameGroupView):
    """One page of an IGDB franchise's games."""

    kind = "franchise"

    @_entity_schema("listFranchiseGames", "One page of an IGDB franchise's games")
    def get(self, request, source, group_id):
        """Return one page of an IGDB franchise's games."""
        return super().get(request, source, group_id)


# /api/v1/collections/[source]/[group_id]/ (+ /games/)
class CollectionView(_GameGroupView):
    """One IGDB collection/series and a page of its games."""

    kind = "collection"

    @_entity_schema("getCollection", "One IGDB collection/series and a page of its games")
    def get(self, request, source, group_id):
        """Return one IGDB collection/series and a page of its games."""
        return super().get(request, source, group_id)


class CollectionGamesView(_GameGroupView):
    """One page of an IGDB collection/series's games."""

    kind = "collection"

    @_entity_schema("listCollectionGames", "One page of an IGDB collection/series's games")
    def get(self, request, source, group_id):
        """Return one page of an IGDB collection/series's games."""
        return super().get(request, source, group_id)
