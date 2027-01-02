from django.conf import settings
from django.db import models
from django.db.models import UniqueConstraint

from app.models.item import Item


class CollectionEntry(models.Model):
    """Model to store user-owned copies of media items with optional A/V metadata."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)

    # Timestamps
    collected_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When the item was added to collection",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        help_text="When the collection entry was last updated",
    )

    # Media source/format metadata
    media_type = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Physical/digital source: bluray, dvd, digital, etc.",
    )

    # Video metadata
    resolution = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Resolution: 720p, 1080p, 4k, etc.",
    )
    hdr = models.CharField(
        max_length=30,
        blank=True,
        default="",
        help_text="HDR format: HDR10, Dolby Vision, etc.",
    )
    is_3d = models.BooleanField(
        default=False,
        help_text="Whether the media is 3D",
    )

    # Audio metadata
    audio_codec = models.CharField(
        max_length=30,
        blank=True,
        default="",
        help_text="Audio codec: AAC, DTS, TrueHD, Atmos, etc.",
    )
    audio_channels = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Audio channels: 2.0, 5.1, 7.1.2, etc.",
    )
    bitrate = models.IntegerField(
        null=True,
        blank=True,
        help_text="Audio bitrate in kbps (e.g., 128, 320, 1411)",
    )

    # Purchase metadata
    purchase_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Purchase price",
    )
    purchase_location = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Where the item was purchased or which service/retailer it's tied to",
    )

    # User-defined custom fields
    custom_field_values = models.JSONField(
        default=dict,
        blank=True,
        help_text="Values for user-defined CollectionField entries, keyed by field id",
    )

    # Plex rating key cache (for faster bulk imports)
    plex_rating_key = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        db_index=True,
        help_text="Cached Plex rating key for this item (populated from webhook events)",
    )
    plex_uri = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        help_text="Cached Plex server URI for this item",
    )
    plex_rating_key_updated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the Plex rating key was last updated",
    )

    # This copy's own cover (a volume's jacket). Blank shows the item's artwork.
    image = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        """Model and field configuration."""

        ordering = ["-collected_at"]
        indexes = [
            models.Index(fields=["user", "-collected_at"]),
            models.Index(fields=["user", "item"]),
            models.Index(fields=["user", "plex_rating_key"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.user.username} - {self.item.title}"


class WantedCopy(models.Model):
    """A volume or edition the user wants but does not own.

    Kept apart from ``CollectionEntry`` so no "what do I own" query can count
    it. Buying it creates the entry and points ``acquired_entry`` at it, which
    keeps a later re-import from wishing for it again.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    media_type = models.CharField(
        max_length=20, blank=True, default="", help_text="Physical format."
    )
    image = models.CharField(max_length=500, blank=True, default="")
    custom_field_values = models.JSONField(default=dict, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)
    # The import record this came from; blank when added by hand.
    source = models.CharField(max_length=32, blank=True, default="")
    source_record_id = models.CharField(max_length=200, blank=True, default="")
    occurrence = models.PositiveIntegerField(default=0)
    acquired_entry = models.ForeignKey(
        CollectionEntry,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="acquired_wishes",
    )

    class Meta:
        """Model and field configuration."""

        ordering = ["added_at", "id"]
        indexes = [models.Index(fields=["user", "item"])]
        constraints = [
            UniqueConstraint(
                fields=["user", "source", "source_record_id", "occurrence"],
                condition=~models.Q(source=""),
                name="%(app_label)s_wantedcopy_unique_source_record",
            ),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.user.username} wants {self.item.title}"


class CollectionFieldGroup(models.Model):
    """User-defined header grouping custom Collection fields."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="collection_field_groups",
    )
    name = models.CharField(max_length=100)
    position = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model and field configuration."""

        ordering = ["position", "id"]
        indexes = [
            models.Index(fields=["user", "position"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.user.username} - {self.name}"


class CollectionFieldType(models.TextChoices):
    """Widget types available for a user-defined Collection field."""

    TEXT = "text", "Text"
    NUMBER = "number", "Number"
    DATE = "date", "Date"
    SELECT = "select", "Select"
    CHECKBOX = "checkbox", "Checkbox"


class CollectionField(models.Model):
    """User-defined custom field belonging to a CollectionFieldGroup."""

    group = models.ForeignKey(
        CollectionFieldGroup,
        on_delete=models.CASCADE,
        related_name="fields",
    )
    label = models.CharField(max_length=100)
    field_type = models.CharField(
        max_length=20,
        choices=CollectionFieldType,
        default=CollectionFieldType.TEXT,
    )
    options = models.JSONField(
        default=list,
        blank=True,
        help_text="Selectable choices, only used when field_type is 'select'",
    )
    media_types = models.JSONField(
        default=list,
        help_text="MediaTypes values this field applies to",
    )
    position = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model and field configuration."""

        ordering = ["position", "id"]
        indexes = [
            models.Index(fields=["group", "position"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.group.name} - {self.label}"


class CollectionEntrySource(models.Model):
    """Links an owned copy back to the source record that produced it.

    Repeat imports reuse the copy behind the same source record instead of
    duplicating it, and an overwrite run only touches copies it owns, so
    manually created copies survive. ``occurrence`` distinguishes rows a
    source cannot tell apart itself (identical duplicates in one export).
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="collection_entry_sources",
    )
    source = models.CharField(
        max_length=32,
        help_text="Importer that produced the copy, e.g. 'clz'",
    )
    source_record_id = models.CharField(
        max_length=200,
        help_text="Stable record id from the source, or a derived identity",
    )
    occurrence = models.PositiveIntegerField(
        default=0,
        help_text="Index among rows sharing a source_record_id in one export",
    )
    derived_identity = models.BooleanField(
        default=False,
        help_text="Whether source_record_id was derived rather than supplied",
    )
    entry = models.ForeignKey(
        CollectionEntry,
        on_delete=models.CASCADE,
        related_name="source_records",
    )
    created_by_import_run = models.ForeignKey(
        "integrations.ImportRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model and field configuration."""

        constraints = [
            UniqueConstraint(
                fields=["user", "source", "source_record_id", "occurrence"],
                name="app_collectionentrysource_unique_user_record",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "source"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.source}:{self.source_record_id}#{self.occurrence}"


class CollectionFieldSource(models.Model):
    """Maps an import source's column key to the CollectionField it feeds.

    The mapping is keyed by the *source* column, not by label, so renaming or
    moving a field in the configuration UI leaves subsequent imports pointing
    at the same row. It also records which import run first created a field.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="collection_field_sources",
    )
    source = models.CharField(
        max_length=32,
        help_text="Importer that produced the column, e.g. 'clz' or 'yamtrack'",
    )
    source_key = models.CharField(
        max_length=200,
        help_text="Normalized column key as it appears in the source export",
    )
    source_label = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Original column label, preserved verbatim for provenance",
    )
    field = models.ForeignKey(
        CollectionField,
        on_delete=models.CASCADE,
        related_name="source_mappings",
    )
    created_field = models.BooleanField(
        default=False,
        help_text="Whether this import created the field rather than reusing one",
    )
    created_by_import_run = models.ForeignKey(
        "integrations.ImportRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model and field configuration."""

        constraints = [
            UniqueConstraint(
                fields=["user", "source", "source_key"],
                name="app_collectionfieldsource_unique_user_source_key",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "source"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.source}:{self.source_key} -> {self.field_id}"


class Tag(models.Model):
    """User-defined tag for organizing media items."""

    class Kind(models.TextChoices):
        """Reserved tag identities that the app manages itself."""

        FAVORITES = "favorites", "Favorites"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tags",
    )
    name = models.CharField(max_length=50)
    # Empty for an ordinary user tag. A reserved kind gives the tag a stable
    # identity independent of its (editable) display name.
    kind = models.CharField(max_length=20, blank=True, default="")
    # Shown in place of the name; the name stays the identity that filters,
    # imports and exports use.
    display_name = models.CharField(max_length=80, blank=True, default="")
    cover_image = models.CharField(max_length=100, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model and field configuration."""

        ordering = ["name"]
        constraints = [
            UniqueConstraint(
                models.functions.Lower("name"),
                "user",
                name="app_tag_unique_user_name_ci",
            ),
            UniqueConstraint(
                fields=["user", "kind"],
                condition=models.Q(kind__gt=""),
                name="app_tag_unique_user_reserved_kind",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "name"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return self.name

    def save(self, *args, **kwargs):
        """Return the save."""
        self.name = " ".join(self.name.split())
        super().save(*args, **kwargs)

    @property
    def label(self):
        """Return the name a person should read."""
        return self.display_name or self.name


class ItemTag(models.Model):
    """Join table linking tags to items for a user."""

    tag = models.ForeignKey(
        Tag,
        on_delete=models.CASCADE,
        related_name="item_tags",
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="item_tags",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model and field configuration."""

        ordering = ["-created_at"]
        constraints = [
            UniqueConstraint(
                fields=["tag", "item"],
                name="app_itemtag_unique_tag_item",
            ),
        ]
        indexes = [
            models.Index(fields=["item", "tag"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.tag.name} -> {self.item.title}"


class PersonTag(models.Model):
    """Join table linking a user's tag to a person (actor, author, director).

    The person-side twin of ItemTag. A person is its own catalog row, so it
    gets its own association instead of a synthetic media Item.
    """

    tag = models.ForeignKey(
        Tag,
        on_delete=models.CASCADE,
        related_name="person_tags",
    )
    person = models.ForeignKey(
        "app.Person",
        on_delete=models.CASCADE,
        related_name="person_tags",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model and field configuration."""

        ordering = ["-created_at"]
        constraints = [
            UniqueConstraint(
                fields=["tag", "person"],
                name="app_persontag_unique_tag_person",
            ),
        ]
        indexes = [
            models.Index(fields=["person", "tag"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.tag.name} -> {self.person.name}"


class DiscoverFeedbackType(models.TextChoices):
    """Choices for hidden Discover feedback on an item."""

    NOT_INTERESTED = "not_interested", "Not interested"


class DiscoverFeedback(models.Model):
    """Hidden per-item Discover feedback used for recommendation suppression."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discover_feedback",
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="discover_feedback",
    )
    feedback_type = models.CharField(
        max_length=32,
        choices=DiscoverFeedbackType,
        default=DiscoverFeedbackType.NOT_INTERESTED,
    )
    source_context = models.CharField(max_length=32, default="discover")
    row_key = models.CharField(max_length=100, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model and field configuration."""

        ordering = ["user_id", "feedback_type", "-updated_at"]
        constraints = [
            UniqueConstraint(
                fields=["user", "item", "feedback_type"],
                name="discover_feedback_unique_user_item_feedback_type",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "feedback_type", "updated_at"]),
            models.Index(fields=["item"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.user_id}:{self.item_id}:{self.feedback_type}"


class DiscoverApiCache(models.Model):
    """DB-backed cache for external Discover endpoint payloads."""

    provider = models.CharField(max_length=32)
    endpoint = models.CharField(max_length=255)
    params_hash = models.CharField(max_length=64)
    payload = models.JSONField(default=dict, blank=True)
    fetched_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField()

    class Meta:
        """Model and field configuration."""

        ordering = ["-fetched_at"]
        constraints = [
            UniqueConstraint(
                fields=["provider", "endpoint", "params_hash"],
                name="discover_api_cache_unique_endpoint_params",
            ),
        ]
        indexes = [
            models.Index(fields=["provider", "endpoint"]),
            models.Index(fields=["expires_at"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.provider}:{self.endpoint}"


class DiscoverTasteProfile(models.Model):
    """Persisted Discover taste profile vectors per user and media type."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discover_taste_profiles",
    )
    media_type = models.CharField(max_length=20, default="all")
    genre_affinity = models.JSONField(default=dict, blank=True)
    recent_genre_affinity = models.JSONField(default=dict, blank=True)
    phase_genre_affinity = models.JSONField(default=dict, blank=True)
    genre_primacy_ratio = models.JSONField(default=dict, blank=True)
    tag_affinity = models.JSONField(default=dict, blank=True)
    recent_tag_affinity = models.JSONField(default=dict, blank=True)
    phase_tag_affinity = models.JSONField(default=dict, blank=True)
    keyword_affinity = models.JSONField(default=dict, blank=True)
    recent_keyword_affinity = models.JSONField(default=dict, blank=True)
    phase_keyword_affinity = models.JSONField(default=dict, blank=True)
    studio_affinity = models.JSONField(default=dict, blank=True)
    recent_studio_affinity = models.JSONField(default=dict, blank=True)
    phase_studio_affinity = models.JSONField(default=dict, blank=True)
    collection_affinity = models.JSONField(default=dict, blank=True)
    recent_collection_affinity = models.JSONField(default=dict, blank=True)
    phase_collection_affinity = models.JSONField(default=dict, blank=True)
    director_affinity = models.JSONField(default=dict, blank=True)
    recent_director_affinity = models.JSONField(default=dict, blank=True)
    phase_director_affinity = models.JSONField(default=dict, blank=True)
    lead_cast_affinity = models.JSONField(default=dict, blank=True)
    recent_lead_cast_affinity = models.JSONField(default=dict, blank=True)
    phase_lead_cast_affinity = models.JSONField(default=dict, blank=True)
    certification_affinity = models.JSONField(default=dict, blank=True)
    recent_certification_affinity = models.JSONField(default=dict, blank=True)
    phase_certification_affinity = models.JSONField(default=dict, blank=True)
    runtime_bucket_affinity = models.JSONField(default=dict, blank=True)
    recent_runtime_bucket_affinity = models.JSONField(default=dict, blank=True)
    phase_runtime_bucket_affinity = models.JSONField(default=dict, blank=True)
    decade_affinity = models.JSONField(default=dict, blank=True)
    recent_decade_affinity = models.JSONField(default=dict, blank=True)
    phase_decade_affinity = models.JSONField(default=dict, blank=True)
    comfort_library_affinity = models.JSONField(default=dict, blank=True)
    comfort_rewatch_affinity = models.JSONField(default=dict, blank=True)
    person_affinity = models.JSONField(default=dict, blank=True)
    negative_genre_affinity = models.JSONField(default=dict, blank=True)
    negative_tag_affinity = models.JSONField(default=dict, blank=True)
    negative_person_affinity = models.JSONField(default=dict, blank=True)
    world_rating_profile = models.JSONField(default=dict, blank=True)
    world_alignment_offsets = models.JSONField(default=dict, blank=True)
    world_alignment_offset_samples = models.JSONField(default=dict, blank=True)
    avoidance_offsets = models.JSONField(default=dict, blank=True)
    avoidance_baselines = models.JSONField(default=dict, blank=True)
    profile_schema_version = models.IntegerField(default=1)
    activity_snapshot_at = models.DateTimeField(null=True, blank=True)
    computed_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField()

    class Meta:
        """Model and field configuration."""

        ordering = ["user_id", "media_type"]
        constraints = [
            UniqueConstraint(
                fields=["user", "media_type"],
                name="discover_taste_profile_unique_user_media_type",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "media_type"]),
            models.Index(fields=["expires_at"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.user_id}:{self.media_type}"


class DiscoverRowCache(models.Model):
    """DB-backed row cache for Discover page rendering."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discover_row_caches",
    )
    media_type = models.CharField(max_length=20, default="all")
    row_key = models.CharField(max_length=100)
    payload = models.JSONField(default=dict, blank=True)
    built_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField()

    class Meta:
        """Model and field configuration."""

        ordering = ["user_id", "media_type", "row_key"]
        constraints = [
            UniqueConstraint(
                fields=["user", "media_type", "row_key"],
                name="discover_row_cache_unique_user_media_row",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "media_type"]),
            models.Index(fields=["expires_at"]),
        ]

    def __str__(self):
        """Return a readable label for this record."""
        return f"{self.user_id}:{self.media_type}:{self.row_key}"
