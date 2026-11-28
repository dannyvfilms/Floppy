"""Typed season and episode observations, separated by acquisition and owner."""

from django.conf import settings
from django.db import models
from django.utils import timezone


class EpisodeEvidenceManifest(models.Model):
    """One response revision for a provider, endpoint and addressed subject."""

    provider = models.CharField(max_length=20)
    series_id = models.CharField(max_length=500)
    library_bucket = models.CharField(max_length=32, blank=True)
    season_number = models.PositiveIntegerField()
    subject = models.CharField(max_length=80)
    issuer = models.CharField(max_length=64)
    order_key = models.CharField(max_length=64, blank=True)
    edition = models.CharField(max_length=64, blank=True)
    kind = models.CharField(max_length=12)
    reported_kind = models.CharField(max_length=12)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE
    )
    server_key = models.CharField(max_length=64, blank=True)
    account_key = models.CharField(max_length=64, blank=True)
    scope_key = models.CharField(max_length=64)
    revision = models.CharField(max_length=64)
    started_at = models.DateTimeField(default=timezone.now)
    valid = models.BooleanField()
    current = models.BooleanField(default=False)
    reported_current = models.BooleanField(default=False)

    class Meta:
        """Keep each revision once, with one active response per source address."""

        indexes = [
            models.Index(
                fields=["provider", "series_id", "current"],
                name="episode_evidence_series_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["scope_key", "revision"],
                name="episode_evidence_revision_unique",
            ),
            models.UniqueConstraint(
                fields=["scope_key"],
                condition=models.Q(current=True),
                name="episode_evidence_current_unique",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        kind="provider", reported_kind="provider", owner__isnull=True
                    )
                    | models.Q(kind__in=["server", "restored"], owner__isnull=False)
                ),
                name="episode_evidence_owner_scope",
            ),
        ]

    def __str__(self):
        """Identify this receipt without disclosing a viewer or server."""
        return f"{self.issuer} {self.series_id} {self.subject} ({self.revision[:12]})"


class EpisodeEvidence(models.Model):
    """One native entity and the typed peer identifiers its issuer reported."""

    manifest = models.ForeignKey(
        EpisodeEvidenceManifest,
        related_name="observations",
        on_delete=models.CASCADE,
        db_index=False,
    )
    entity_type = models.CharField(max_length=12)
    native_id = models.CharField(max_length=64, blank=True)
    episode_number = models.PositiveIntegerField(null=True)
    cross_ids = models.JSONField(default=dict)
    digest = models.CharField(max_length=64)

    class Meta:
        """Keep distinct claims and require the matching level of address."""

        indexes = [
            models.Index(
                fields=["manifest", "episode_number"],
                name="episode_evidence_position_idx",
            ),
            models.Index(
                fields=["native_id", "entity_type"], name="episode_evidence_native_idx"
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["manifest", "digest"], name="episode_evidence_row_unique"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(entity_type="episode", episode_number__isnull=False)
                    | models.Q(entity_type="season", episode_number__isnull=True)
                ),
                name="episode_evidence_typed_address",
            ),
        ]

    def __str__(self):
        """Identify the observed record within its receipt."""
        return f"{self.entity_type} {self.native_id or 'unverified'} (receipt {self.manifest_id})"
