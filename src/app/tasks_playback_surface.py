"""Deliver and reconcile Now Playing system surfaces."""

from celery import shared_task
from django.utils import timezone

from app.models import PlaybackSurfaceDevice
from app.services.playback_surface import deliver_device, push_configured


@shared_task(name="Refresh playback surfaces", ignore_result=True)
def refresh_playback_surfaces(user_id):
    """Send the latest state to each active device belonging to a user."""
    devices = PlaybackSurfaceDevice.objects.filter(
        user_id=user_id, expires_at__gt=timezone.now(),
    ).values_list("pk", "platform")
    for device_id, platform in devices.iterator():
        if push_configured(platform):
            deliver_device(device_id)


@shared_task(name="Reconcile playback surfaces", ignore_result=True)
def reconcile_playback_surfaces():
    """Recover missed events, retry delivery and expire abandoned devices."""
    PlaybackSurfaceDevice.objects.filter(expires_at__lte=timezone.now()).delete()
    for platform in ("ios", "android"):
        if not push_configured(platform):
            continue
        devices = PlaybackSurfaceDevice.objects.filter(platform=platform).values_list("pk", flat=True)
        for device_id in devices.iterator():
            deliver_device(device_id)
