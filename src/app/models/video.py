"""YouTube-style video tracker and one play per watched day."""

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone
from model_utils import FieldTracker

from app import helpers
from app.models.choices import Status
from app.models.media import Media
from integrations.import_scope import ImportRunQuerySet

COMPLETED_RATIO = 0.8


class Video(Media):
    """A video that is not a movie. YouTube first, other sources later."""

    tracker = FieldTracker()
    channel = models.CharField(max_length=255, blank=True, default="")
    watch_url = models.URLField(max_length=500, blank=True, default="")
    length_seconds = models.PositiveIntegerField(default=0)

    class Meta(Media.Meta):
        """One row per user and item.

        Inherits Media's indexes: without them a status or date filter reads all of
        a user's videos (tens of thousands of wide rows, a seek each on a cold disk).
        Ordering stays off, as before, so existing queries are unchanged.
        """

        ordering = []
        unique_together = ("item", "user")

    @property
    def progress_unit(self):
        """Return the unit `progress` is measured in."""
        return "seconds"

    @property
    def formatted_progress(self):
        """Return the position reached as clock text, such as "1:09:05".

        YouTube often reports no position, stored as 0. That is unknown, not
        "watched nothing", so it reads as a dash.
        """
        return helpers.seconds_to_clock(self.progress) if self.progress else "-"

    @property
    def formatted_aggregated_progress(self):
        """Return the position across entries as clock text."""
        total = getattr(self, "aggregated_progress", None)
        return helpers.seconds_to_clock(total) if total else self.formatted_progress

    @property
    def formatted_max_progress(self):
        """Return the total length as clock text, or "" when it is not known."""
        total = getattr(self, "max_progress", None)
        return "" if total is None else helpers.seconds_to_clock(total)

    def upsert_play(
        self, external_id, progress_seconds, end_date=None, *,
        observed_seconds=None, observed_started_at=None,
    ):
        """Create or raise the play for this external id.

        @param external_id - Idempotency key, `youtube:<id>:<day>`.
        @param progress_seconds - Position reached in this report, in seconds.
        @param end_date - When the watch counts. Defaults to now.
        @returns The play and whether it was created.
        """
        when = end_date or timezone.now()
        # Two retries of the same report can arrive together. Locking the video
        # row makes the second wait, so it sees the first one's play and
        # progress instead of racing to insert the same play.
        with transaction.atomic():
            Video.objects.select_for_update().filter(pk=self.pk).first()
            if external_id.startswith("youtube:"):
                DeletedYouTubePlay.objects.filter(user_id=self.user_id, external_id=external_id).delete()
            self.refresh_from_db(fields=["progress", "status", "end_date"])
            # A report can arrive late or out of order, so nothing here moves
            # backwards: progress and dates only grow, and a completed video
            # stays completed when a later day is reported at a lower position.
            self.progress = max(self.progress, progress_seconds)
            completed = (
                self.length_seconds > 0
                and self.item.video_format != "live"
                and self.progress >= COMPLETED_RATIO * self.length_seconds
            )
            if completed or self.status == Status.COMPLETED.value:
                self.status = Status.COMPLETED.value
            else:
                self.status = Status.IN_PROGRESS.value
            if not self.end_date or when > self.end_date:
                self.end_date = when
            self.save(
                update_fields=[
                    "progress",
                    "status",
                    "end_date",
                    "channel",
                    "watch_url",
                    "length_seconds",
                ]
            )

            play, created = VideoPlay.objects.get_or_create(
                video=self,
                external_id=external_id,
                defaults={
                    "progress": progress_seconds,
                    "observed_seconds": observed_seconds,
                    "observed_started_at": observed_started_at,
                    "end_date": when,
                    "from_progress_report": True,
                },
            )
            if not created:
                if progress_seconds > play.progress:
                    play.estimated_seconds = None
                    play.duration_evidence = []
                play.progress = max(play.progress, progress_seconds)
                play.end_date = max(play.end_date, when)
                play.from_progress_report = True
                if observed_seconds is not None:
                    play.observed_seconds = max(
                        observed_seconds, play.observed_seconds or 0,
                    )
                if observed_started_at is not None:
                    play.observed_started_at = min(
                        observed_started_at, play.observed_started_at or observed_started_at,
                    )
                play.save(update_fields=[
                    "progress", "end_date", "from_progress_report", "observed_seconds",
                    "observed_started_at",
                    "estimated_seconds", "duration_evidence",
                ])
        return play, created


class VideoPlay(models.Model):
    """One viewing of a video, keyed by external id."""

    created_at = models.DateTimeField(auto_now_add=True)
    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name="plays")
    external_id = models.CharField(max_length=255)
    progress = models.PositiveIntegerField(default=0)
    observed_seconds = models.PositiveIntegerField(null=True, blank=True)
    observed_started_at = models.DateTimeField(null=True, blank=True)
    estimated_seconds = models.PositiveIntegerField(null=True, blank=True)
    duration_evidence = models.JSONField(default=list, blank=True)
    takeout_times = models.JSONField(default=list, blank=True)
    history_order = models.PositiveIntegerField(null=True, blank=True)
    history_observed_at = models.DateTimeField(null=True, blank=True)
    history_day = models.DateField(null=True, blank=True)
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField()
    # A Takeout row and a progress report can describe the same video-day.
    # All false means no source has been recorded for the play.
    from_takeout = models.BooleanField(default=False)
    from_progress_report = models.BooleanField(default=False)
    # Seen in the account's own history. A play only this saw has an estimated
    # time (the history gives a day) that a Takeout import may correct.
    from_history_sync = models.BooleanField(default=False)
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
        """Same external id updates one play."""

        constraints = [
            models.UniqueConstraint(
                fields=["video", "external_id"],
                name="app_videoplay_unique_video_external_id",
            ),
        ]
        indexes = [
            models.Index(
                fields=["video", "end_date"],
                name="app_videoplay_video_end_idx",
            ),
        ]

    def __str__(self):
        """Return the play's external id."""
        return self.external_id


class YouTubePositionObservation(models.Model):
    """A changed history position observed at sync time, never a separate play."""

    play = models.ForeignKey(VideoPlay, on_delete=models.CASCADE, related_name="position_observations")
    observed_at = models.DateTimeField()
    percent = models.PositiveSmallIntegerField(null=True, blank=True)
    runtime_seconds = models.PositiveIntegerField(null=True, blank=True)
    video_format = models.CharField(max_length=32, blank=True, default="")

    class Meta:
        """Keep one observation per play and sync time."""

        constraints = [
            models.UniqueConstraint(
                fields=["play", "observed_at"], name="app_youtube_position_sample_unique",
            ),
        ]
        ordering = ["observed_at"]

    def __str__(self):
        """Identify this observation by play and time."""
        return f"Play {self.play_id} at {self.observed_at}"


class DeletedYouTubePlay(models.Model):
    """Keep imports from recreating an intentionally removed video-day."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    external_id = models.CharField(max_length=255)

    class Meta:
        """Keep one deletion marker per user and video-day."""

        constraints = [
            models.UniqueConstraint(
                fields=["user", "external_id"], name="app_deleted_youtube_play_key",
            ),
        ]

    def __str__(self):
        """Return the deleted play key."""
        return self.external_id
