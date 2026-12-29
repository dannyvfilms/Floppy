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
from integrations.import_scope import ImportRunQuerySet


class PodcastShow(models.Model):
    """Model for podcast shows (container, not Media subclass).

    Similar to Artist in the music hierarchy.
    """

    podcast_uuid = models.CharField(
        max_length=36,
        unique=True,
        help_text="Pocket Casts podcast UUID",
    )
    source = models.CharField(
        max_length=20,
        choices=Sources,
        default=Sources.POCKETCASTS.value,
        help_text="Podcast provider source for this show",
    )
    title = models.CharField(max_length=255)
    slug = models.CharField(max_length=255, blank=True, default="")
    author = models.CharField(max_length=255, blank=True, default="")
    image = models.TextField(blank=True, default="")
    description = models.TextField(
        blank=True, default="", help_text="Show description from Pocket Casts"
    )
    language = models.CharField(max_length=10, blank=True, default="")
    genres = models.JSONField(default=list, blank=True)
    # When the feed's categories were last read to fill empty genres, so a feed
    # that names none is not fetched again every run.
    genres_checked_at = models.DateTimeField(null=True, blank=True)
    rss_feed_url = models.URLField(
        blank=True, default="", help_text="RSS feed URL for fetching full episode list"
    )
    website_url = models.URLField(
        blank=True, default="", help_text="Podcast homepage URL from the RSS <link> element"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Who made this show, for a manual entry",
    )

    class Meta:
        """Meta options for the model."""

        ordering = ["title"]
        verbose_name = "Podcast Show"
        verbose_name_plural = "Podcast Shows"

    def __str__(self):
        """Return the show title."""
        return self.title


class PodcastEpisode(models.Model):
    """Model for podcast episodes (container, not Media subclass).

    Similar to Track in the music hierarchy.
    """

    show = models.ForeignKey(
        PodcastShow,
        on_delete=models.CASCADE,
        related_name="episodes",
    )
    episode_uuid = models.CharField(
        max_length=500,
        help_text="Pocket Casts episode UUID or RSS GUID",
    )
    title = models.CharField(max_length=500)
    slug = models.CharField(max_length=255, blank=True, default="")
    description = models.TextField(
        blank=True,
        default="",
        help_text="Episode description from the feed or manual entry",
    )
    image = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Episode artwork URL, when it differs from the show image",
    )
    published = models.DateTimeField(null=True, blank=True)
    duration = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Duration in seconds",
    )
    audio_url = models.URLField(max_length=500, blank=True, default="")
    website_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Episode webpage URL from the RSS <link> element",
    )
    episode_number = models.PositiveIntegerField(null=True, blank=True)
    season_number = models.PositiveIntegerField(null=True, blank=True)
    file_type = models.CharField(max_length=50, blank=True, default="")
    episode_type = models.CharField(max_length=50, blank=True, default="")
    is_deleted = models.BooleanField(default=False)

    class Meta:
        """Meta options for the model."""

        ordering = ["-published", "episode_number"]
        verbose_name = "Podcast Episode"
        verbose_name_plural = "Podcast Episodes"
        unique_together = [("show", "episode_uuid")]
        indexes = [
            # The catalog sync looks an episode up by uuid alone, thousands of
            # times a run. unique_together's index leads with show_id, so it
            # cannot serve that lookup and every one of them was a table scan.
            # Not unique: migration 0116 removed that constraint deliberately,
            # because RSS-sourced rows key on the feed GUID and two shows can
            # collide.
            models.Index(fields=["episode_uuid"], name="podcast_ep_uuid_idx"),
        ]

    def __str__(self):
        """Return the episode title."""
        return self.title

    @property
    def duration_formatted(self):
        """Return duration as mm:ss or hh:mm:ss string."""
        if not self.duration:
            return None
        # Imported here because app.helpers imports the models.
        from app.helpers import seconds_to_clock

        return seconds_to_clock(self.duration)


class Podcast(Media):
    """Model for podcast episodes (per-user tracking).

    This is the trackable unit for podcasts (per-user tracking),
    backed by an Item with media_type='podcast'.
    Links to PodcastEpisode and PodcastShow for metadata.
    """

    tracker = FieldTracker()

    LAST_SEEN_STATUS_IN_PROGRESS = 2  # playingStatus from API

    show = models.ForeignKey(
        PodcastShow,
        on_delete=models.SET_NULL,
        related_name="podcast_entries",
        null=True,
        blank=True,
    )
    episode = models.ForeignKey(
        PodcastEpisode,
        on_delete=models.SET_NULL,
        related_name="podcast_entries",
        null=True,
        blank=True,
    )
    played_up_to_seconds = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Last seen playedUpTo in seconds from API",
    )
    last_seen_status = models.IntegerField(
        null=True,
        blank=True,
        help_text="Last seen playingStatus from API (2=in-progress, 3=completed)",
    )
    position_updated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When played_up_to_seconds last changed. Media.progressed_at only "
            "monitors 'progress', so the playback progress API needs its own "
            "timestamp for ?updated_since= delta sync."
        ),
    )
    is_end_date_inferred = models.BooleanField(
        default=False,
        help_text=(
            "True when end_date is a synthetic estimate (e.g. derived from "
            "publication time + duration, or distributed across the sync "
            "window) rather than a timestamp backed by real provider "
            "listening evidence."
        ),
    )

    @property
    def completed_play_count(self):
        """Return count of completed plays (excludes in-progress plays)."""
        return self.plays.filter(end_date__isnull=False).count()

    @property
    def formatted_progress(self):
        """Return progress as minutes listened.

        For in-progress episodes, shows actual progress from played_up_to_seconds.
        Otherwise shows progress from the progress field.
        """
        is_in_progress = (
            self.status == Status.IN_PROGRESS.value
            or self.last_seen_status == self.LAST_SEEN_STATUS_IN_PROGRESS
        )

        if (
            is_in_progress
            and self.played_up_to_seconds
            and self.played_up_to_seconds > 0
        ):
            minutes = self.played_up_to_seconds // 60
            return f"{minutes}m"

        return f"{self.progress or 0}m"

    @property
    def progress_unit(self):
        """Return the unit `progress` is measured in."""
        return "minutes"

    @property
    def progress_percentage(self):
        """Return percent listened through the current episode (0-100), or None.

        Podcasts are tracked per episode, so this is the playback position within
        a single episode relative to its runtime. Prefers the episode's precise
        duration and falls back to the item runtime; returns None when the
        position or a runtime is unavailable.
        """
        if not self.played_up_to_seconds:
            return None

        total_seconds = None
        episode = self.episode
        if episode and episode.duration:
            total_seconds = episode.duration
        elif self.item and self.item.runtime_minutes:
            total_seconds = self.item.runtime_minutes * 60

        if not total_seconds:
            return None

        percentage = round(self.played_up_to_seconds / total_seconds * 100)
        return max(0, min(percentage, 100))


class PodcastShowTracker(models.Model):
    """Model for tracking podcast shows in user's library.

    This mirrors the Media model fields so show tracking feels identical
    to TV/Movie tracking in terms of status, score, dates, and notes.
    Similar to ArtistTracker for music.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="podcast_show_trackers",
    )
    show = models.ForeignKey(
        PodcastShow,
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
                fields=["user", "show"],
                name="unique_podcast_show_tracker_per_user",
            ),
        ]

    def __str__(self):
        """Return the tracker string."""
        return f"{self.user.username} - {self.show.title}"

    @property
    def status_readable(self):
        """Return the human-readable status."""
        return dict(Status.choices).get(self.status, self.status)


class PodcastPlay(models.Model):
    """One listen of a podcast episode.

    ``Podcast`` is the per-user tracker for an episode (score, notes, current
    state). A listen is its own row, so editing a listen never adds another
    one and deleting a listen removes only that one. ``id`` is the
    ``consumption_id`` the API returns.
    """

    podcast = models.ForeignKey(
        Podcast,
        on_delete=models.CASCADE,
        related_name="plays",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.COMPLETED.value,
    )
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    progress = models.PositiveIntegerField(
        default=0,
        help_text="Minutes listened.",
    )
    played_up_to_seconds = models.PositiveIntegerField(null=True, blank=True)
    is_end_date_inferred = models.BooleanField(default=False)
    external_id = models.CharField(max_length=255, null=True, blank=True)
    entry_source = models.CharField(max_length=50, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    import_run = models.ForeignKey(
        "integrations.ImportRun",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    objects = ImportRunQuerySet.as_manager()

    class Meta:
        """Meta options for PodcastPlay."""

        ordering = ["podcast", "-end_date", "-created_at"]
        indexes = [models.Index(fields=["end_date"], name="app_podplay_end_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["podcast", "external_id"],
                name="app_podcastplay_unique_podcast_external_id",
                condition=models.Q(external_id__isnull=False)
                & ~models.Q(external_id=""),
            ),
        ]

    def __str__(self):
        """Return a description of the play."""
        return f"{self.podcast} play ({self.end_date})"

    def save(self, *args, **kwargs):
        """Save the play, then bring its tracker in step (admin, generic API)."""
        super().save(*args, **kwargs)
        self._sync_tracker(keep_status=True)

    def delete(self, *args, **kwargs):
        """Delete the play, then bring its tracker in step."""
        result = super().delete(*args, **kwargs)
        self._sync_tracker(keep_status=False)
        return result

    def _sync_tracker(self, *, keep_status):
        from app.services import podcast_plays

        if not podcast_plays.in_service_write():
            podcast_plays.sync_tracker(self.podcast, keep_status=keep_status)

    # The track modal and episode list templates were written for history rows
    # and read these two attributes; a play answers them the same way.
    history_user = None

    @property
    def history_id(self):
        """Return the play id under the name those templates read."""
        return self.id


class PodcastListenSession(models.Model):
    """One sitting within a listen: when it was heard and for how long.

    A ``PodcastPlay`` is a whole listen of an episode. A provider that says when
    an episode was last heard lets each separate stretch of it be kept, so
    History and Statistics show the morning and the evening rather than one
    finish time. Plays without sittings are unaffected.
    """

    play = models.ForeignKey(
        PodcastPlay,
        on_delete=models.CASCADE,
        related_name="sittings",
    )
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField()
    seconds = models.PositiveIntegerField(help_text="Audio heard, in seconds.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options for PodcastListenSession."""

        ordering = ["play", "ended_at"]
        indexes = [models.Index(fields=["ended_at"], name="app_podsit_end_idx")]

    def __str__(self):
        """Return a description of the sitting."""
        return f"{self.play} sitting ({self.ended_at})"
