"""API for the Netflix review: parked import rows, grouped.

Thin wrappers over ``integrations.netflix_triage``, which the web review page
uses too, so the apps and the browser follow the same rules.
"""

from django.utils.translation import gettext
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import views as drf_views
from rest_framework.response import Response

from app.models import MediaTypes
from integrations import netflix_triage, tasks


def _body(request):
    return request.data if isinstance(request.data, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


# /api/v1/imports/netflix/pending/
class NetflixPendingView(drf_views.APIView):
    """Parked rows as groups, or one group's rows with ``?group=``."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        """Return the groups, or the rows of one group."""
        group_id = request.query_params.get("group")
        if not group_id:
            return Response(netflix_triage.overview(request.user))
        found = netflix_triage.find_group(request.user, group_id)
        if found is None:
            return Response({"group": None, "rows": []})
        summary, rows = found
        return Response(
            {
                "group": summary,
                "rows": [netflix_triage.row_payload(row) for row in rows],
            },
        )


# /api/v1/imports/netflix/search/
class NetflixSearchView(drf_views.APIView):
    """Search TMDB for a show or movie to match rows to."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        """Return the first search results for ``q`` and ``type``."""
        query = (request.query_params.get("q") or "").strip()
        media_type = request.query_params.get("type")
        if media_type not in (MediaTypes.MOVIE.value, MediaTypes.TV.value):
            media_type = MediaTypes.TV.value
        if not query:
            return Response({"results": []})
        return Response(netflix_triage.search(request.user, query, media_type))


# /api/v1/imports/netflix/preview/
class NetflixPreviewView(drf_views.APIView):
    """Say which rows of a group one show would match.  Records nothing."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        """Preview ``group`` against ``tmdb_id``."""
        result = netflix_triage.preview_group(request.user, _body(request))
        if result is None:
            return Response({"detail": gettext("Unknown group or show.")}, status=400)
        return Response(result)


# /api/v1/imports/netflix/apply/
class NetflixApplyView(drf_views.APIView):
    """Record reviewed rows, up to 100 per request."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        """Record each item's play."""
        return Response(
            netflix_triage.apply_items(request.user, _list(_body(request).get("items"))),
        )


# /api/v1/imports/netflix/dismiss/
class NetflixDismissView(drf_views.APIView):
    """Dismiss rows without recording a play."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        """Dismiss ``row_ids``."""
        return Response(
            {
                "dismissed": netflix_triage.dismiss(
                    request.user, _list(_body(request).get("row_ids")),
                ),
            },
        )


# /api/v1/imports/netflix/restore/
class NetflixRestoreView(drf_views.APIView):
    """Undo a dismissal."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        """Restore ``row_ids``."""
        return Response(
            {
                "restored": netflix_triage.restore(
                    request.user, _list(_body(request).get("row_ids")),
                ),
            },
        )


# /api/v1/imports/netflix/history/
class NetflixHistoryView(drf_views.APIView):
    """The latest reviewed plays: what was added, and what was skipped."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        """Return up to 100 plays, newest decision first."""
        return Response(netflix_triage.history(request.user))


# /api/v1/imports/netflix/rematch/
class NetflixRematchView(drf_views.APIView):
    """Match every waiting play again, in the background."""

    @extend_schema(request=None, responses={202: OpenApiTypes.OBJECT})
    def post(self, request):
        """Queue the matching."""
        tasks.retry_netflix_pending.delay(user_id=request.user.id)
        return Response({"queued": True}, status=202)
