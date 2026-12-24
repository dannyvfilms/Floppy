import uuid

from django.conf import settings
from django.core.validators import (
    DecimalValidator,
    MaxValueValidator,
    MinValueValidator,
)
from django.db import models
from model_utils import FieldTracker

from app.models.choices import ReviewVisibility, Sources, Status
from app.models.media import Media


class Artist(models.Model):
    """Model for music artists."""

    name = models.CharField(max_length=255)
    source = models.CharField(
        max_length=32,
        choices=Sources.choices,
        default=Sources.MUSICBRAINZ.value,
        help_text="Where this artist came from; manual artists are private.",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="manual_music_artists",
        null=True,
        blank=True,
        help_text="The user who created a private manual artist.",
    )
    sort_name = models.CharField(max_length=255, blank=True, default="")
    musicbrainz_id = models.CharField(
        max_length=36,
        unique=True,
        null=True,
        blank=True,
        help_text="MusicBrainz Artist ID (UUID)",
    )
    image = models.TextField(blank=True, default="")
    country = models.CharField(
        max_length=5,
        blank=True,
        default="",
        help_text="ISO country code from MusicBrainz",
    )
    genres = models.JSONField(
        default=list,
        blank=True,
        help_text="Top genres/tags from MusicBrainz",
    )
    artist_type = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="MusicBrainz artist type, e.g. 'Group' or 'Person'",
    )
    discography_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the discography was last synced from MusicBrainz",
    )
    members_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When band members were last synced from MusicBrainz",
    )

    class Meta:
        """Meta options for the model."""

        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["musicbrainz_id"],
                condition=models.Q(musicbrainz_id__isnull=False),
                name="unique_artist_musicbrainz_id",
            ),
        ]

    def __str__(self):
        """Return the name of the artist."""
        return self.name


class Album(models.Model):
    """Model for music albums."""

    title = models.CharField(max_length=255)
    source = models.CharField(
        max_length=32,
        choices=Sources.choices,
        default=Sources.MUSICBRAINZ.value,
        help_text="Where this album came from; manual albums are private.",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="manual_music_albums",
        null=True,
        blank=True,
        help_text="The user who created a private manual album.",
    )
    musicbrainz_release_id = models.CharField(
        max_length=36,
        null=True,
        blank=True,
        help_text="MusicBrainz Release ID (UUID) - one specific release",
    )
    musicbrainz_release_group_id = models.CharField(
        max_length=36,
        null=True,
        blank=True,
        help_text="MusicBrainz Release Group ID (UUID) - groups multiple releases",
    )
    artist = models.ForeignKey(
        Artist,
        on_delete=models.CASCADE,
        related_name="albums",
        null=True,
        blank=True,
    )
    credited_artists = models.ManyToManyField(
        Artist,
        through="AlbumArtist",
        related_name="credited_albums",
        blank=True,
    )
    release_date = models.DateField(null=True, blank=True)
    image = models.TextField(blank=True, default="")
    release_type = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="Album type: Album, EP, Single, Compilation, etc.",
    )
    genres = models.JSONField(
        default=list,
        blank=True,
        help_text="Genres/tags from MusicBrainz release",
    )
    implied_genres = models.JSONField(
        default=list,
        blank=True,
        help_text="Derived parent genres from MusicBrainz genre relationships",
    )
    tracks_populated = models.BooleanField(
        default=False,
        help_text="Whether tracks have been fetched from MusicBrainz",
    )

    class Meta:
        """Meta options for the model."""

        ordering = ["-release_date", "title"]
        constraints = [
            models.UniqueConstraint(
                fields=["artist", "musicbrainz_release_group_id"],
                condition=models.Q(musicbrainz_release_group_id__isnull=False),
                name="unique_album_per_artist_release_group",
            ),
        ]

    def __str__(self):
        """Return the album title with artist."""
        if self.artist:
            return f"{self.title} - {self.artist.name}"
        return self.title


class MusicReleasePreference(models.Model):
    """Per-user MusicBrainz release choice for an album."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="music_release_preferences",
    )
    album = models.ForeignKey(
        Album,
        on_delete=models.CASCADE,
        related_name="music_release_preferences",
    )
    release_id = models.CharField(
        max_length=36,
        help_text="MusicBrainz Release ID (UUID) selected for display",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Model and field configuration."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "album"],
                name="unique_music_release_preference_per_user_album",
            ),
        ]

    def __str__(self):
        """Return the selected release label."""
        return f"{self.user_id}:{self.album_id}->release/{self.release_id}"


class AlbumMergeAlias(models.Model):
    """Durable record that one album row was merged into another.

    Album rows are shared catalogue rows, so a merge rewrites every user's
    trackers at once. The alias is the exact source-to-survivor mapping a
    merge produced (plus the track mapping), kept in the database instead of
    a cache entry with a TTL: old links and saved list items resolve through
    it after any cache flush, and an import that would recreate the merged
    album is pointed at the survivor instead. Plain integer ids are stored,
    not foreign keys, because the source row is deleted by the merge itself.
    """

    source_album_pk = models.PositiveIntegerField(unique=True, db_index=True)
    survivor_album_pk = models.PositiveIntegerField(db_index=True)
    source_title = models.CharField(max_length=255, blank=True, default="")
    source_release_id = models.CharField(
        max_length=36, blank=True, default="", db_index=True
    )
    source_release_group_id = models.CharField(
        max_length=36, blank=True, default="", db_index=True
    )
    # The survivor's artist at merge time; plain id so merging or deleting
    # the source artist cannot cascade-delete the alias.
    artist_pk = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    # ``{"<source track pk>": <survivor-side track pk>}`` where a moved track
    # maps to itself under its new album.
    track_map = models.JSONField(default=dict, blank=True)
    # How the merge happened: "manual", "automatic", "scrobble_dedupe",
    # "enrichment", "artist_merge" or "canonical".
    origin = models.CharField(max_length=32, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="album_merges",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model and field configuration."""

        ordering = ["-created_at"]

    def __str__(self):
        """Return the recorded source-to-survivor mapping."""
        return f"Album {self.source_album_pk} merged into {self.survivor_album_pk}"


class AlbumArtist(models.Model):
    """Album artist."""

    album = models.ForeignKey(
        Album,
        on_delete=models.CASCADE,
        related_name="artist_credits",
    )
    artist = models.ForeignKey(
        Artist,
        on_delete=models.CASCADE,
        related_name="album_credits",
    )
    position = models.PositiveIntegerField(default=0)
    join_phrase = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        """Model and field configuration."""

        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(
                fields=["album", "artist"],
                name="unique_album_artist_credit",
            ),
        ]

    def __str__(self):
        """Return the album and artist this link joins."""
        return f"{self.album} - {self.artist}"


class ArtistMember(models.Model):
    """Self-referential membership link between a band and a member artist."""

    band = models.ForeignKey(
        Artist,
        on_delete=models.CASCADE,
        related_name="members",
    )
    member = models.ForeignKey(
        Artist,
        on_delete=models.CASCADE,
        related_name="bands",
    )
    role = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Instrument/role, e.g. 'guitar', 'vocals'",
    )
    joined_date = models.DateField(null=True, blank=True)
    left_date = models.DateField(null=True, blank=True)
    is_current = models.BooleanField(default=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["-is_current", "member__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["band", "member", "role"],
                name="unique_artist_member_role",
            ),
        ]

    def __str__(self):
        """Return the membership label."""
        return f"{self.member.name} - {self.band.name}"


class Track(models.Model):
    """Model for music tracks (like Episode for TV).

    This represents a track from MusicBrainz metadata, independent of user tracking.
    Populated from MusicBrainz when an album is viewed. A manual track may have no
    album and belongs only to the user who created it.
    """

    album = models.ForeignKey(
        Album,
        on_delete=models.CASCADE,
        related_name="tracklist",
        null=True,
        blank=True,
    )
    artist = models.ForeignKey(
        Artist,
        on_delete=models.CASCADE,
        related_name="tracks",
        null=True,
        blank=True,
    )
    source = models.CharField(
        max_length=32,
        choices=Sources.choices,
        default=Sources.MUSICBRAINZ.value,
        help_text="Where this track came from; manual tracks are private.",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="manual_music_tracks",
        null=True,
        blank=True,
        help_text="The user who created a private manual track.",
    )
    title = models.CharField(max_length=500)
    musicbrainz_recording_id = models.CharField(
        max_length=36,
        null=True,
        blank=True,
        help_text="MusicBrainz Recording ID (UUID)",
    )
    track_number = models.PositiveIntegerField(null=True, blank=True)
    disc_number = models.PositiveIntegerField(default=1)
    duration_ms = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Duration in milliseconds",
    )
    genres = models.JSONField(
        default=list,
        blank=True,
        help_text="Genres/tags for this recording",
    )

    class Meta:
        """Meta options for the model."""

        ordering = ["disc_number", "track_number", "title"]
        constraints = [
            models.UniqueConstraint(
                fields=["album", "disc_number", "track_number"],
                condition=models.Q(track_number__isnull=False),
                name="unique_track_per_album_disc",
            ),
        ]

    def __str__(self):
        """Return the track title."""
        if self.track_number:
            return f"{self.track_number}. {self.title}"
        return self.title

    @property
    def duration_formatted(self):
        """Return duration as mm:ss string."""
        if not self.duration_ms:
            return None
        total_seconds = self.duration_ms // 1000
        minutes = total_seconds // 60
        seconds = total_seconds % 60
        return f"{minutes}:{seconds:02d}"

    @property
    def runtime_minutes(self):
        """Return the track duration in whole minutes for date shortcuts."""
        return self.duration_ms // 60000 if self.duration_ms else ""


def is_manual_music(obj):
    """Return True when a catalog object was deliberately created by a user."""
    return getattr(obj, "source", None) == Sources.MANUAL.value


def visible_music_catalog(queryset, user):
    """Limit an Artist, Album or Track queryset to provider and viewer-owned rows.

    Manual catalog rows are private to the user who created them. Provider rows
    have no owner and stay visible to everyone. Signed-out callers never see
    private rows.
    """
    if user is not None and getattr(user, "is_authenticated", False):
        return queryset.filter(
            models.Q(source=Sources.MUSICBRAINZ.value) | models.Q(owner=user),
        )
    return queryset.filter(source=Sources.MUSICBRAINZ.value)


class Music(Media):
    """Model for music tracks.

    This is the trackable unit for music (per-user tracking),
    backed by an Item with media_type='music'.
    Optionally links to a Track (MusicBrainz catalog entry) for metadata.
    """

    tracker = FieldTracker()

    album = models.ForeignKey(
        Album,
        on_delete=models.SET_NULL,
        related_name="music_entries",
        null=True,
        blank=True,
    )
    artist = models.ForeignKey(
        Artist,
        on_delete=models.SET_NULL,
        related_name="music_entries",
        null=True,
        blank=True,
        help_text="Convenience FK to artist (can be derived via album)",
    )
    track = models.ForeignKey(
        Track,
        on_delete=models.SET_NULL,
        related_name="music_entries",
        null=True,
        blank=True,
        help_text="Link to Track catalog entry from MusicBrainz",
    )
    origin_url = models.CharField(
        max_length=500,
        blank=True,
        default="",
        help_text="Client origin URL for this play, when the scrobble sent one.",
    )

    @property
    def formatted_progress(self):
        """Return progress as play count."""
        plays = self.progress or 0
        return f"{plays} play{'s' if plays != 1 else ''}"

    @property
    def progress_unit(self):
        """Return the unit `progress` is measured in."""
        return "plays"

    @property
    def formatted_aggregated_progress(self):
        """Return aggregated progress as play count."""
        plays = getattr(self, "aggregated_progress", None)
        value = plays if plays is not None else self.progress
        return f"{value} play{'s' if value != 1 else ''}"


class ArtistTracker(models.Model):
    """Model for tracking artists in user's library.

    This mirrors the Media model fields so artist tracking feels identical
    to TV/Movie tracking in terms of status, score, dates, and notes.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="artist_trackers",
    )
    artist = models.ForeignKey(
        Artist,
        on_delete=models.CASCADE,
        related_name="trackers",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS.value,
    )
    score = models.DecimalField(
        null=True,
        blank=True,
        max_digits=3,
        decimal_places=1,
        validators=[
            DecimalValidator(3, 1),
            MinValueValidator(0),
            MaxValueValidator(10),
        ],
    )
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    # Review publication for this note (issue #2449); see Media.
    review_visibility = models.CharField(
        max_length=10,
        choices=ReviewVisibility.choices,
        default=ReviewVisibility.PRIVATE,
    )
    review_contains_spoilers = models.BooleanField(default=False)
    review_uuid = models.UUIDField(
        null=True, blank=True, default=uuid.uuid4, editable=False, db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "artist"],
                name="unique_artist_tracker_per_user",
            ),
        ]

    def __str__(self):
        """Return the tracker string."""
        return f"{self.user.username} - {self.artist.name}"

    @property
    def status_readable(self):
        """Return the human-readable status."""
        return dict(Status.choices).get(self.status, self.status)


class AlbumTracker(models.Model):
    """Model for tracking albums in user's library.

    This mirrors the Media model fields so album tracking feels identical
    to TV/Movie tracking in terms of status, score, dates, and notes.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="album_trackers",
    )
    album = models.ForeignKey(
        Album,
        on_delete=models.CASCADE,
        related_name="trackers",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS.value,
    )
    score = models.DecimalField(
        null=True,
        blank=True,
        max_digits=3,
        decimal_places=1,
        validators=[
            DecimalValidator(3, 1),
            MinValueValidator(0),
            MaxValueValidator(10),
        ],
    )
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    # Review publication for this note (issue #2449); see Media.
    review_visibility = models.CharField(
        max_length=10,
        choices=ReviewVisibility.choices,
        default=ReviewVisibility.PRIVATE,
    )
    review_contains_spoilers = models.BooleanField(default=False)
    review_uuid = models.UUIDField(
        null=True, blank=True, default=uuid.uuid4, editable=False, db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "album"],
                name="unique_album_tracker_per_user",
            ),
        ]

    def __str__(self):
        """Return the tracker string."""
        return f"{self.user.username} - {self.album.title}"

    @property
    def status_readable(self):
        """Return the human-readable status."""
        return dict(Status.choices).get(self.status, self.status)
