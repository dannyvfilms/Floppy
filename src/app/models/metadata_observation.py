"""Stored provider display metadata and viewer-owned field overrides."""

from django.conf import settings
from django.db import models
from django.utils import timezone

from app.models.choices import Sources


class MetadataObservation(models.Model):
    """Latest successful metadata for one physical item, provider and language."""

    IMMUTABLE_ITEM_FIELDS = frozenset({"item"})
    item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="metadata_observations",
        db_index=False,
    )
    provider = models.CharField(max_length=20, choices=Sources.choices)
    requested_language = models.CharField(max_length=35, blank=True, default="")
    fields = models.JSONField(default=dict, blank=True)
    ratings = models.JSONField(default=dict, blank=True)
    observed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        """Retain one observation per provider and language on a physical record."""

        constraints = [
            models.UniqueConstraint(
                fields=["item", "provider", "requested_language"],
                name="unique_item_metadata_observation",
            ),
        ]

    def __str__(self):
        """Identify the physical record and language without loading its fields."""
        return (
            f"{self.provider} {self.item_id} ({self.requested_language or 'default'})"
        )


class MetadataFieldOverride(models.Model):
    """A viewer's explicit value, including a blank, for a permanent address."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="metadata_field_overrides",
        db_index=False,
    )
    identity = models.ForeignKey(
        "app.FloppyIdentity",
        on_delete=models.PROTECT,
        related_name="metadata_field_overrides",
    )
    field = models.CharField(max_length=40)
    value = models.JSONField(blank=True)

    class Meta:
        """Keep each viewer's overrides independent."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "identity", "field"],
                name="unique_user_identity_field_override",
            ),
        ]

    def __str__(self):
        """Identify the edited field without including its private value."""
        return f"{self.identity_id} {self.field}"
