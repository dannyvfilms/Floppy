"""Ordered change feed for resume progress."""

from drf_spectacular.utils import extend_schema
from rest_framework import views as drf_views

from .fork_views_sync import (
    FEED_ERROR_SCHEMA,
    FEED_SCHEMA,
    SYNC_PARAMETERS,
    change_feed,
)


class ProgressChangeFeedView(drf_views.APIView):
    """Serve the ordered resume-progress change feed."""

    @extend_schema(parameters=SYNC_PARAMETERS, responses={200: FEED_SCHEMA, 400: FEED_ERROR_SCHEMA, 409: FEED_ERROR_SCHEMA})
    def get(self, request):
        """Return progress changes after a cursor, in server order."""
        return change_feed(request, "progress")
