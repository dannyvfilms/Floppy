"""Durable manifest for the opt-in local archive of tracked media.

The archive is a server-side promise: while an item is tracked, its artwork and
metadata are kept under ``FLOPPY_DATA_DIR`` even when no browser has viewed it
and even after the ordinary image-cache retention window. The rows below are
the durable reference state the file cache cannot provide on its own: they
record which tracked entity owns each artwork role, the last good provider URL,
and the result of the most recent attempt. See ``docs/architecture/local-archive.md``.
"""

from django.db import models


class ArchiveEntry(models.Model):
    """One tracked local entity whose metadata and artwork are worth retaining."""

    class Kind(models.TextChoices):
        """Identity families that can own archived artwork."""

        ITEM = "item", "Item"
        ARTIST = "artist", "Artist"
        ALBUM = "album", "Album"
        PODCAST_SHOW = "podcast_show", "Podcast show"
        PODCAST_EPISODE = "podcast_episode", "Podcast episode"

    class MetadataStatus(models.TextChoices):
        """How complete the stored metadata is, including known absences."""

        PENDING = "pending", "Pending"
        COMPLETE = "complete", "Complete"
        UNAVAILABLE = "unavailable", "Unavailable"
        UNSUPPORTED = "unsupported", "Unsupported"

    kind = models.CharField(max_length=20, choices=Kind.choices)
    identity = models.CharField(max_length=255)
    item = models.ForeignKey(
        "app.Item",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="archive_entries",
    )
    title = models.TextField(blank=True, default="")
    tracked = models.BooleanField(default=True, db_index=True)
    metadata_status = models.CharField(
        max_length=20,
        choices=MetadataStatus.choices,
        default=MetadataStatus.PENDING,
    )
    missing_fields = models.JSONField(default=list, blank=True)
    metadata_attempts = models.PositiveIntegerField(default=0)
    next_metadata_attempt_at = models.DateTimeField(null=True, blank=True)
    last_scanned_at = models.DateTimeField(null=True, blank=True)
    last_processed_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")

    class Meta:
        """Model metadata."""

        ordering = ["kind", "identity"]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "identity"],
                name="app_archiveentry_unique_identity",
            ),
        ]
        indexes = [
            models.Index(fields=["tracked", "kind"]),
            models.Index(fields=["metadata_status", "next_metadata_attempt_at"]),
        ]

    def __str__(self):
        """Return a readable identity."""
        return f"{self.kind}:{self.identity}"


class ArchiveAsset(models.Model):
    """A durable artwork role retained for one archive entry."""

    class Status(models.TextChoices):
        """Whether usable bytes exist for this role."""

        PENDING = "pending", "Pending"
        READY = "ready", "Ready"
        MISSING = "missing", "Missing"
        UNAVAILABLE = "unavailable", "Unavailable"
        UNSUPPORTED = "unsupported", "Unsupported"

    entry = models.ForeignKey(
        ArchiveEntry,
        on_delete=models.CASCADE,
        related_name="assets",
    )
    role = models.CharField(max_length=32, default="cover")
    url = models.TextField(blank=True, default="")
    url_hash = models.CharField(max_length=64, blank=True, default="")
    failed_url_hash = models.CharField(max_length=64, blank=True, default="")
    failure_reason = models.CharField(max_length=20, blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    retained = models.BooleanField(default=True, db_index=True)
    bytes = models.PositiveBigIntegerField(default=0)
    content_type = models.CharField(max_length=100, blank=True, default="")
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")

    class Meta:
        """Model metadata."""

        ordering = ["entry", "role"]
        constraints = [
            models.UniqueConstraint(
                fields=["entry", "role"],
                name="app_archiveasset_unique_role",
            ),
        ]
        indexes = [
            models.Index(fields=["retained", "status"]),
            models.Index(fields=["url_hash"]),
        ]

    def __str__(self):
        """Return a readable role."""
        return f"{self.entry}:{self.role}"


class ArchiveAssetUrl(models.Model):
    """A provider URL that should resolve to a retained artwork asset.

    A provider can change an artwork URL while the replacement is unavailable.
    This alias lets the old good bytes answer for the new URL until a validated
    replacement is committed; the canonical URL is still preferred when it has
    its own ready asset.
    """

    url = models.TextField()
    url_hash = models.CharField(max_length=64, unique=True)
    asset = models.ForeignKey(
        ArchiveAsset,
        on_delete=models.CASCADE,
        related_name="aliases",
    )
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model metadata."""

        ordering = ["url_hash"]

    def __str__(self):
        """Return the hashed URL."""
        return self.url_hash
