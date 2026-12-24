# FORK: /api/v1/live/ — the cheap "did anything change?" check behind the
# Floppy app's open pages. The stamp itself lives in app.live_updates so web and
# native share it; URL wiring is in fork_urls.py.
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework import views as drf_views
from rest_framework.response import Response

from app.live_updates import live_stamp


# /api/v1/live/
class LiveStampView(drf_views.APIView):
    """A value that moves whenever the user's tracking changes."""

    @extend_schema(
        operation_id="getLiveStamp",
        description=(
            "Return the signed-in user's change stamp. It is opaque: compare it "
            "with the last one you saw and reload what you show only when it "
            "differs. It can move without a visible change, never the reverse."
        ),
        responses={
            200: inline_serializer("LiveStamp", {"stamp": serializers.CharField()})
        },
    )
    def get(self, request):
        """Return the current stamp."""
        response = Response({"stamp": live_stamp(request.user.id)})
        response["Cache-Control"] = "no-store"
        return response
