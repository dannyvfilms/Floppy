"""Who watched something with whom, and what each person agreed to."""

from django.conf import settings
from django.db import models

from app.models.choices import Status
from app.models.item import Item


class SharedWatch(models.Model):
    """One entry a person logged with someone else.

    It records the invitation, not a shared entry: each account keeps its own
    copy, so editing or deleting one never touches the other. The score and
    notes of the sender are deliberately not stored here.
    """

    class State(models.TextChoices):
        """What the recipient answered."""

        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shared_watches_sent"
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shared_watches_received"
    )
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="shared_watches")
    # The show an episode or season belongs to, so the library can be filtered by it.
    library_item = models.ForeignKey(
        Item, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    # The sender's own row ("movie", 12). It may be deleted later; nothing depends on it.
    entry_type = models.CharField(max_length=20)
    entry_id = models.PositiveBigIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices)
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    entry_source = models.CharField(max_length=50, blank=True, default="")
    state = models.CharField(max_length=10, choices=State.choices, default=State.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """One invitation per entry and person."""

        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["sender", "recipient", "entry_type", "entry_id"],
                name="app_sharedwatch_unique_entry_recipient",
            ),
            models.CheckConstraint(
                condition=~models.Q(sender=models.F("recipient")),
                name="app_sharedwatch_not_self",
            ),
        ]
        indexes = [
            models.Index(fields=["recipient", "state"], name="app_sharedwatch_inbox"),
        ]

    def __str__(self):
        """Describe the invitation."""
        return f"{self.sender} with {self.recipient}: {self.item} ({self.state})"


class TrustedWatcher(models.Model):
    """``user`` lets ``person`` add watches to their account without asking."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trusted_watchers"
    )
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )

    class Meta:
        """Each person is trusted once."""

        constraints = [
            models.UniqueConstraint(fields=["user", "person"], name="app_trustedwatcher_unique"),
        ]

    def __str__(self):
        """Describe the permission."""
        return f"{self.user} trusts {self.person}"
