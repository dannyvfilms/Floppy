"""Published video addresses and explicitly scoped catalog relationships."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models.deletion import ProtectedError


class _PublishedAddresses(models.QuerySet):
    def delete(self):
        msg = "Published Floppy addresses must remain resolvable."
        raise ProtectedError(msg, [])


class FloppyIdentity(models.Model):
    """Permanent address of one original physical catalog record."""

    IMMUTABLE_ITEM_FIELDS = frozenset({"item"})
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.OneToOneField(
        "app.Item",
        null=True,
        on_delete=models.SET_NULL,
        related_name="floppy_identity",
    )
    kind = models.CharField(max_length=10)
    original_item_id = models.BigIntegerField()
    original_title = models.TextField(blank=True)
    source = models.CharField(max_length=20)
    media_id = models.CharField(max_length=500)
    media_type = models.CharField(max_length=10)
    library_media_type = models.CharField(max_length=10)
    season_number = models.PositiveIntegerField(null=True)
    episode_number = models.PositiveIntegerField(null=True)
    provider_episode_id = models.CharField(max_length=255, blank=True)
    order_key = models.CharField(max_length=255, blank=True)
    order_revision = models.CharField(max_length=64, blank=True)
    order_series_id = models.CharField(max_length=500, blank=True)
    has_relationships = models.BooleanField(default=False)
    shared_group = models.ForeignKey(
        "self",
        null=True,
        on_delete=models.PROTECT,
        related_name="shared_members",
    )

    objects = _PublishedAddresses.as_manager()

    class Meta:
        """Catalog permission and original address lookup."""

        permissions = [
            ("manage_floppy_catalog", "Manage shared Floppy catalog relationships")
        ]
        indexes = [
            models.Index(
                fields=[
                    "source",
                    "media_type",
                    "media_id",
                    "season_number",
                    "episode_number",
                ],
                name="floppy_id_source_addr",
            ),
        ]

    def __str__(self):
        """Return the published typed address."""
        return f"{self.kind}/{self.pk}"

    def delete(self, *args, **kwargs):
        """Retain the address after its physical Item disappears."""
        msg = "Published Floppy addresses must remain resolvable."
        raise ProtectedError(msg, [self])


class FloppyIdentityMembership(models.Model):
    """A viewer's effective title group where it differs from the shared catalog."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_index=False
    )
    identity = models.ForeignKey(
        FloppyIdentity, on_delete=models.PROTECT, related_name="personal_memberships"
    )
    group = models.ForeignKey(
        FloppyIdentity, on_delete=models.PROTECT, related_name="personal_members"
    )

    class Meta:
        """Index both membership and group lookup for the viewer."""

        constraints = [
            models.UniqueConstraint(
                fields=["owner", "identity"], name="floppy_identity_personal_member"
            ),
        ]
        indexes = [
            models.Index(fields=["owner", "group"], name="floppy_id_owner_group")
        ]

    def __str__(self):
        """Return this owner's projected membership."""
        return f"{self.owner_id}: {self.identity_id} → {self.group_id}"


class FloppyIdentityDecision(models.Model):
    """One catalog decision; its predecessors remain available after a correction."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE, related_name="+"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    actor_original_id = models.BigIntegerField(null=True)
    left = models.ForeignKey(
        FloppyIdentity, on_delete=models.PROTECT, related_name="left_decisions"
    )
    right = models.ForeignKey(
        FloppyIdentity, on_delete=models.PROTECT, related_name="right_decisions"
    )
    family = models.CharField(max_length=8)
    linked = models.BooleanField()
    current = models.BooleanField(default=True)
    origin = models.CharField(max_length=16, default="manual")
    evidence = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Permit one current decision per scoped relationship."""

        constraints = [
            models.CheckConstraint(
                condition=~models.Q(left=models.F("right")),
                name="floppy_identity_distinct_pair",
            ),
            models.UniqueConstraint(
                fields=["left", "right", "family"],
                condition=models.Q(current=True, owner__isnull=True),
                name="floppy_id_shared_decision",
            ),
            models.UniqueConstraint(
                fields=["owner", "left", "right", "family"],
                condition=models.Q(current=True, owner__isnull=False),
                name="floppy_id_owner_decision",
            ),
        ]

    def __str__(self):
        """Return the relationship and its two addresses."""
        return f"{self.family} {self.left_id} / {self.right_id}"
