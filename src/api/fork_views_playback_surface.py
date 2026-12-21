"""Authenticated registration and narrow device actions for Now Playing."""

import secrets
from datetime import timedelta
from http import HTTPStatus

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import authentication, exceptions, serializers, views
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from api.authentication import BearerAuthentication
from api.fork_views_playback import FirstPartyCredential
from app import checkin
from app.models import PlaybackSurfaceDevice
from app.services import playback_surface

AUTH_HEADER_PARTS = 2


class SurfaceDeviceAuthentication(authentication.BaseAuthentication):
    """Accept only the revocable credential issued for this device."""

    def authenticate(self, request):
        """Resolve the credential without granting general API access."""
        header = authentication.get_authorization_header(request).split()
        if not header or header[0].lower() != b"playbacksurface":
            return None
        if len(header) != AUTH_HEADER_PARTS:
            msg = gettext("Invalid device credential.")
            raise exceptions.AuthenticationFailed(msg)
        try:
            credential = header[1].decode("ascii")
        except UnicodeDecodeError as error:
            msg = gettext("Invalid device credential.")
            raise exceptions.AuthenticationFailed(msg) from error
        device = PlaybackSurfaceDevice.objects.select_related("user").filter(
            credential_hash=playback_surface.digest(credential),
            expires_at__gt=timezone.now(), user__is_active=True,
        ).first()
        if not device:
            msg = gettext("Invalid device credential.")
            raise exceptions.AuthenticationFailed(msg)
        return device.user, device

    def authenticate_header(self, request):
        """Advertise the device authentication scheme."""
        return "PlaybackSurface"


class DeviceRegistration(serializers.Serializer):
    """Device identity and initial provider tokens."""

    # Wire names match ActivityKit and the native clients.
    deviceId = serializers.UUIDField()  # noqa: N815
    platform = serializers.ChoiceField(choices=PlaybackSurfaceDevice.Platform.choices)
    osMajor = serializers.IntegerField(min_value=0, max_value=999)  # noqa: N815
    startToken = serializers.CharField(max_length=4096, required=False, allow_blank=True)  # noqa: N815
    fcmToken = serializers.CharField(max_length=4096, required=False, allow_blank=True)  # noqa: N815


class DeviceUpdate(serializers.Serializer):
    """Provider token rotation and system dismissal reports."""

    startToken = serializers.CharField(max_length=4096, required=False, allow_blank=True)  # noqa: N815
    fcmToken = serializers.CharField(max_length=4096, required=False, allow_blank=True)  # noqa: N815
    activityToken = serializers.CharField(max_length=4096, required=False, allow_blank=True)  # noqa: N815
    activityId = serializers.CharField(max_length=100, required=False, allow_blank=True)  # noqa: N815
    endedActivityId = serializers.CharField(max_length=100, required=False)  # noqa: N815
    dismissedSession = serializers.RegexField(r"^[0-9a-f]{64}$", required=False)  # noqa: N815

    def validate(self, attrs):
        """Require an activity ID with an activity token."""
        if bool(attrs.get("activityToken")) != bool(attrs.get("activityId")):
            msg = gettext("Activity ID and token must be supplied together.")
            raise serializers.ValidationError(msg)
        return attrs


class SurfaceAction(serializers.Serializer):
    """A server-issued check-in reference and one permitted action."""

    actionRef = serializers.RegexField(r"^[0-9a-f]{64}$")  # noqa: N815
    action = serializers.ChoiceField(choices=("pause", "finish", "stop", "cancel"))


class SurfaceState(serializers.Serializer):
    """The selected playing card exposed to a registered device."""

    sessionId = serializers.CharField()  # noqa: N815
    title = serializers.CharField()
    episode = serializers.CharField(allow_blank=True)
    offsetSeconds = serializers.IntegerField()  # noqa: N815
    durationSeconds = serializers.IntegerField()  # noqa: N815
    updatedAt = serializers.IntegerField()  # noqa: N815
    staleAt = serializers.IntegerField()  # noqa: N815
    actions = serializers.ListField(child=serializers.CharField())
    actionRef = serializers.CharField(allow_blank=True)  # noqa: N815
    actionTarget = serializers.DictField(allow_null=True)  # noqa: N815
    source = serializers.CharField()
    mediaType = serializers.CharField()  # noqa: N815
    mediaId = serializers.CharField()  # noqa: N815
    href = serializers.CharField(allow_blank=True)
    artworkKey = serializers.CharField(allow_blank=True)  # noqa: N815


class SurfaceSnapshot(serializers.Serializer):
    """A device registration or current playback snapshot."""

    deviceId = serializers.UUIDField()  # noqa: N815
    pushEnabled = serializers.BooleanField()  # noqa: N815
    state = SurfaceState(allow_null=True)
    revision = serializers.IntegerField()
    credential = serializers.CharField(required=False)


def _apply_tokens(device, data):
    fields = {"startToken": "start_token", "fcmToken": "fcm_token", "activityToken": "activity_token"}
    for key, field in fields.items():
        if key in data:
            playback_surface.set_push_token(device, field, data[key])
    if data.get("activityId"):
        device.activity_id = data["activityId"]
        device.start_pending_at = None
    if data.get("endedActivityId") and data["endedActivityId"] == device.activity_id:
        device.activity_id = ""
        device.start_pending_at = None
        playback_surface.set_push_token(device, "activity_token", "")
    if data.get("dismissedSession"):
        device.dismissed_session = data["dismissedSession"]


def _snapshot(device, **extra):
    response = Response({
        "deviceId": str(device.pk), "pushEnabled": playback_surface.push_configured(device.platform),
        "state": playback_surface.selected_surface(device.user), "revision": device.revision,
        **extra,
    })
    response["Cache-Control"] = "no-store"
    return response


@method_decorator(never_cache, name="dispatch")
class SurfaceRegistrationView(views.APIView):
    """Register from a first-party account session."""

    authentication_classes = (BearerAuthentication, SessionAuthentication)
    permission_classes = (IsAuthenticated, FirstPartyCredential)

    @extend_schema(operation_id="registerPlaybackSurface", request=DeviceRegistration, responses={200: SurfaceSnapshot})
    def post(self, request):
        """Create or renew a device credential for this account."""
        form = DeviceRegistration(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        credential = secrets.token_urlsafe(32)
        with transaction.atomic():
            device = PlaybackSurfaceDevice.objects.select_for_update().filter(pk=data["deviceId"]).first()
            if device and (device.user_id != request.user.pk or device.platform != data["platform"]):
                return Response({"detail": gettext("Device registration belongs to another account.")}, status=HTTPStatus.CONFLICT)
            if not device:
                device = PlaybackSurfaceDevice(id=data["deviceId"], user=request.user, platform=data["platform"])
            device.os_major = data["osMajor"]
            device.credential_hash = playback_surface.digest(credential)
            device.expires_at = timezone.now() + timedelta(days=30)
            _apply_tokens(device, data)
            device.save()
        playback_surface.queue_refresh(device.user_id)
        return _snapshot(device, credential=credential)


@method_decorator(never_cache, name="dispatch")
class SurfaceDeviceView(views.APIView):
    """Read, rotate or revoke a device using its restricted credential."""

    authentication_classes = (SurfaceDeviceAuthentication,)
    permission_classes = (IsAuthenticated,)

    @extend_schema(operation_id="getPlaybackSurface", responses={200: SurfaceSnapshot})
    def get(self, request, device_id):
        """Return the current selected card."""
        if request.auth.pk != device_id:
            raise exceptions.NotFound
        return _snapshot(request.auth)

    @extend_schema(operation_id="updatePlaybackSurface", request=DeviceUpdate, responses={200: SurfaceSnapshot})
    def patch(self, request, device_id):
        """Update tokens and report system dismissal."""
        if request.auth.pk != device_id:
            raise exceptions.NotFound
        form = DeviceUpdate(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            device = PlaybackSurfaceDevice.objects.select_for_update().filter(
                pk=device_id, credential_hash=request.auth.credential_hash,
            ).first()
            if not device:
                msg = gettext("Invalid device credential.")
                raise exceptions.AuthenticationFailed(msg)
            _apply_tokens(device, form.validated_data)
            device.save()
        playback_surface.queue_refresh(device.user_id)
        return _snapshot(device)

    @extend_schema(operation_id="updatePlaybackSurfaceTokens", request=DeviceUpdate, responses={200: SurfaceSnapshot})
    def post(self, request, device_id):
        """Allow Android's HTTP client to report token rotation without PATCH."""
        return self.patch(request, device_id)

    @extend_schema(operation_id="revokePlaybackSurface", responses={204: None})
    def delete(self, request, device_id):
        """Revoke this device immediately."""
        if request.auth.pk != device_id:
            raise exceptions.NotFound
        PlaybackSurfaceDevice.objects.filter(pk=device_id, credential_hash=request.auth.credential_hash).delete()
        return Response(status=HTTPStatus.NO_CONTENT)


@method_decorator(never_cache, name="dispatch")
class SurfaceActionView(views.APIView):
    """Run a current check-in action from a system surface."""

    authentication_classes = (SurfaceDeviceAuthentication,)
    permission_classes = (IsAuthenticated,)

    @extend_schema(operation_id="actOnPlaybackSurface", request=SurfaceAction, responses={200: SurfaceSnapshot})
    def post(self, request, device_id):
        """Reject stale references and actions before touching tracking data."""
        if request.auth.pk != device_id:
            raise exceptions.NotFound
        form = SurfaceAction(data=request.data)
        form.is_valid(raise_exception=True)
        try:
            applied = playback_surface.perform_action(
                request.auth, form.validated_data["actionRef"], form.validated_data["action"],
            )
        except checkin.CheckInError as error:
            return Response({"detail": error.message}, status=HTTPStatus.BAD_REQUEST)
        if not applied:
            return Response({"detail": gettext("This check-in has changed.")}, status=HTTPStatus.CONFLICT)
        playback_surface.queue_refresh(request.user.pk)
        return _snapshot(request.auth)


@method_decorator(never_cache, name="dispatch")
class SurfaceArtworkView(views.APIView):
    """Return artwork only for the device's currently selected playback."""

    authentication_classes = (SurfaceDeviceAuthentication,)
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        operation_id="getPlaybackSurfaceArtwork",
        parameters=[
            OpenApiParameter("session", str, OpenApiParameter.QUERY, required=True),
            OpenApiParameter("key", str, OpenApiParameter.QUERY, required=True),
            OpenApiParameter("variant", str, OpenApiParameter.QUERY, enum=["display"]),
        ],
        responses={(200, "image/jpeg"): OpenApiTypes.BINARY},
    )
    def get(self, request, device_id):
        """Fetch a bounded thumbnail without exposing the artwork source URL."""
        if request.auth.pk != device_id:
            raise exceptions.NotFound
        surface = playback_surface.selected_surface(request.user, with_artwork_source=True)
        session, requested_key = request.query_params.get("session", ""), request.query_params.get("key", "")
        if not surface or not session.isascii() or not secrets.compare_digest(surface["sessionId"], session):
            raise exceptions.NotFound
        key = surface["artworkKey"]
        if not key or not requested_key.isascii() or not secrets.compare_digest(key, requested_key):
            raise exceptions.NotFound
        image = playback_surface.artwork_thumbnail(
            surface["_artworkSource"], key, display=request.query_params.get("variant") == "display",
        )
        if not image:
            raise exceptions.NotFound
        response = HttpResponse(image, content_type="image/jpeg")
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response
