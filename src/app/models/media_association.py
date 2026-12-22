"""A viewer's own links from tracked media to titles and people (issue #1978).

Personal only: an association never becomes a shared provider credit, never
touches ``VideoGameLink`` game attribution, and is visible solely to its owner.
"""

from django.conf import settings
from django.db import models
from django.db.models import CheckConstraint, Q, UniqueConstraint

from app.models.credits import Person
from app.models.item import Item

# Item types a personal association may point at. A video, season or episode is
# a tracking row of its own rather than a title one links *to* in this feature.
TARGET_ITEM_TYPES = frozenset({"movie", "tv", "anime", "game", "book", "manga", "comic", "boardgame"})


class MediaAssociation(models.Model):
    """One viewer-owned link from a source item to exactly one target."""

    class TargetKind(models.TextChoices):
        """What kind of target an association points at."""

        ITEM = "item", "Title"
        PERSON = "person", "Person"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="media_associations"
    )
    source_item = models.ForeignKey(
        Item, on_delete=models.CASCADE, related_name="outgoing_media_associations"
    )
    target_kind = models.CharField(max_length=8, choices=TargetKind.choices)
    target_item = models.ForeignKey(
        Item, null=True, blank=True, on_delete=models.CASCADE, related_name="incoming_media_associations"
    )
    target_person = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.CASCADE, related_name="media_associations"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Typed target, uniqueness per owner and indexed reverse lookups."""

        ordering = ["created_at", "id"]
        constraints = [
            CheckConstraint(
                condition=Q(target_kind="item", target_item__isnull=False, target_person__isnull=True)
                | Q(target_kind="person", target_person__isnull=False, target_item__isnull=True),
                name="mediaassoc_one_typed_target",
            ),
            UniqueConstraint(
                fields=["user", "source_item", "target_item"],
                condition=Q(target_item__isnull=False),
                name="mediaassoc_unique_item_target",
            ),
            UniqueConstraint(
                fields=["user", "source_item", "target_person"],
                condition=Q(target_person__isnull=False),
                name="mediaassoc_unique_person_target",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "source_item"], name="mediaassoc_user_source_idx"),
            models.Index(fields=["user", "target_item"], name="mediaassoc_user_titem_idx"),
            models.Index(fields=["user", "target_person"], name="mediaassoc_user_tperson_idx"),
        ]

    def __str__(self):
        """Return the link."""
        target = self.target_item or self.target_person
        return f"{self.source_item_id} -> {target}"
