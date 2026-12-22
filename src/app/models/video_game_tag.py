"""The game YouTube associates with a video, kept apart from any Floppy game."""

from django.db import models

from app.models.item import Item
from app.models.video import Video


class VideoGameTag(models.Model):
    """What a lookup of a video's watch page found. One row per shared video item.

    Besides the game tag it keeps the stable category and channel ids and the
    publication date, which a watch page states for the video.

    The title and id are YouTube's own words. Matching them to a Floppy game is a
    separate step, so nothing here touches a game's playtime or status.
    """

    class Status(models.TextChoices):
        """Outcome of the last lookup."""

        FOUND = "found", "Found"
        NOT_FOUND = "not_found", "Not found"
        UNAVAILABLE = "unavailable", "Unavailable"

    item = models.OneToOneField(
        Item, on_delete=models.CASCADE, related_name="video_game_tag"
    )
    status = models.CharField(max_length=16, choices=Status.choices)
    game_title = models.CharField(max_length=255, blank=True, default="")
    # YouTube's own game id (a channel-style `UC...` browse id), stable across videos.
    game_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    release_year = models.CharField(max_length=8, blank=True, default="")
    # Every game the video's own panel listed (title, id, year), in page order.
    # game_title above is the first of them; more than one is a conflict that
    # automatic association must not resolve by guessing.
    game_signals = models.JSONField(default=list, blank=True)
    # Null predates runtime collection. Zero means YouTube supplied no runtime.
    runtime_seconds = models.PositiveIntegerField(null=True, blank=True)
    content_format = models.CharField(max_length=16, blank=True, default="")
    # What the same watch page states about the video itself (see
    # app.services.youtube_metadata). Blank means the page did not say.
    category_id = models.CharField(max_length=8, blank=True, default="")
    channel_id = models.CharField(max_length=32, blank=True, default="")
    published_on = models.DateField(null=True, blank=True)
    # Null until a lookup read the player response; a page that states none of
    # these still counts as read, so it is not asked again and again.
    metadata_checked_at = models.DateTimeField(null=True, blank=True)
    checked_at = models.DateTimeField()
    failures = models.PositiveSmallIntegerField(default=0)

    class Meta:
        """Covering index so listing the found tags reads ~1k entries, not the table."""

        indexes = [
            models.Index(
                fields=["status", "item", "game_title", "release_year"],
                name="vgtag_status_cover_idx",
            ),
        ]

    def __str__(self):
        """Return the lookup outcome."""
        return f"{self.item_id}: {self.status} {self.game_title}"


class YouTubeApiMetadata(models.Model):
    """What the official YouTube Data API says about a video, when a key is set.

    Kept apart from the watch-page fields because YouTube's developer policies
    limit how long API data may be stored: ``fetched_at`` is refreshed within
    20 days or the row is deleted after 30 (app.services.youtube_api). Topics
    are the video's own; a channel's topics are never copied onto its videos.
    """

    item = models.OneToOneField(
        Item, on_delete=models.CASCADE, related_name="youtube_api_metadata"
    )
    # One entry per topic: its label and its Wikipedia URL.
    topics = models.JSONField(default=list, blank=True)
    default_language = models.CharField(max_length=16, blank=True, default="")
    default_audio_language = models.CharField(max_length=16, blank=True, default="")
    fetched_at = models.DateTimeField(db_index=True)

    def __str__(self):
        """Return the item and its topic count."""
        return f"{self.item_id}: {len(self.topics)} topics"


class VideoGameLink(models.Model):
    """A viewer's own choice of game for a video, over what YouTube's tag suggests.

    Per user, because the shared video item carries only the tag. A null game
    means the viewer unlinked the video, so the tag no longer counts for them.
    """

    video = models.OneToOneField(
        Video, on_delete=models.CASCADE, related_name="game_link"
    )
    game_item = models.ForeignKey(
        Item, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    class Source(models.TextChoices):
        """Who chose the game."""

        MANUAL = "manual", "Manual"
        INFERRED = "inferred", "Inferred from the series"

    # An inferred link is a suggestion the viewer can replace or unlink. It is
    # never evidence for another inference.
    source = models.CharField(
        max_length=16, choices=Source.choices, default=Source.MANUAL
    )
    # How many distinct explicitly tagged videos of the series agreed.
    evidence_count = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        """Return the link."""
        return f"{self.video_id} -> {self.game_item_id}"
