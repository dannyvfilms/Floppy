"""Registered devices for the Now Playing system surface."""

from uuid import uuid4

from django.conf import settings
from django.db import models


class PlaybackSurfaceDevice(models.Model):
    """A revocable, narrowly authorized installation of the Floppy app."""

    class Platform(models.TextChoices):
        """Operating systems with a system playback surface."""

        IOS = "ios", "iOS"
        ANDROID = "android", "Android"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    platform = models.CharField(max_length=8, choices=Platform)
    os_major = models.PositiveSmallIntegerField(default=0)
    credential_hash = models.CharField(max_length=64, unique=True)
    # These tokens are encrypted with the instance's SECRET.
    start_token = models.TextField(blank=True)
    activity_token = models.TextField(blank=True)
    activity_id = models.CharField(max_length=100, blank=True)
    fcm_token = models.TextField(blank=True)
    dismissed_session = models.CharField(max_length=64, blank=True)
    last_session = models.CharField(max_length=64, blank=True)
    last_fingerprint = models.CharField(max_length=64, blank=True)
    last_semantic = models.CharField(max_length=64, blank=True)
    last_offset = models.PositiveIntegerField(default=0)
    last_update_ts = models.BigIntegerField(default=0)
    revision = models.PositiveBigIntegerField(default=0)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    start_pending_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        """Avoid exposing credentials in logs or administration."""
        return f"{self.user_id}:{self.platform}:{self.pk}"
