"""Bounded reads for explicit rating export; delivery uses the shared outbox."""

from celery import shared_task
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_noop

from app.models import Item
from integrations.models import (
    CAPABILITY_RATING_PUSH,
    RatingSyncEdit,
    SyncBinding,
    SyncDirection,
)
from integrations.rating_services import SERVICES
from integrations.state import rated_rows, rating_pull, registry
from integrations.state.adapters.base import AdapterError
from integrations.state.outbound import enqueue_rating_change
from integrations.state.rating_pull import latest_rating

EXPORT_BATCH_SIZE = 100


@shared_task(name=gettext_noop("Export TMDb ratings"), queue="celery")
def export_tmdb_ratings(user_id):
    """Run an export queued under the task name used before other services."""
    return export_ratings(user_id, "tmdb")


@shared_task(name=gettext_noop("Export ratings"), queue="celery")
def export_ratings(user_id, slug):
    """Export one item per destination, re-reading under the direct-edit lock."""
    user = get_user_model().objects.filter(pk=user_id).first()
    if user is None or slug not in SERVICES:
        return 0
    bindings = SyncBinding.objects.filter(user=user, client_kind=slug)
    adapter = next(filter(None, map(registry.build_adapter, bindings)), None)
    if adapter is None:
        return 0
    types = adapter.media_types
    items = Item.objects.filter(
        rated_rows.item_filter(user, types, rated_rows.RATED)
        | Q(pk__in=RatingSyncEdit.objects.filter(user=user).values("item_id")),
        media_type__in=types,
    )
    upper_id = items.order_by("-pk").values_list("pk", flat=True).first()
    if upper_id is None:
        return 0
    items = items.filter(pk__lte=upper_id)
    last_id = 0
    exported = 0
    while batch := list(
        items.filter(pk__gt=last_id).order_by("pk")[:EXPORT_BATCH_SIZE]
    ):
        for item in batch:
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=user_id)
                bindings = SyncBinding.objects.filter(user=user, client_kind=slug)
                if not any(
                    binding.allows(SyncDirection.OUTBOUND.value, CAPABILITY_RATING_PUSH)
                    for binding in bindings
                ):
                    return exported
                found, score = latest_rating(user, item)
                if found:
                    # Enqueue only the explicitly requested destination; the
                    # public shared helper otherwise fans out to all providers.
                    exported += len(
                        enqueue_rating_change(user, item, score, client_kind=slug)
                    )
        last_id = batch[-1].pk
    return exported


@shared_task(name=gettext_noop("Sync incoming ratings"), queue="celery")
def sync_incoming_ratings(binding_id, mode):
    """Run one comparison for one connected profile and save what happened."""
    binding = SyncBinding.objects.select_related("user").filter(pk=binding_id).first()
    if binding is None or mode not in rating_pull.MODES:
        return
    allowed = rating_pull.can_pull(binding) or rating_pull.can_push(binding)
    if mode in (rating_pull.IMPORT, rating_pull.AUTOMATIC):
        allowed = rating_pull.can_pull(binding)
    if not allowed:
        return
    report = {"mode": mode, "at": timezone.now().isoformat()}
    adapter = registry.build_adapter(binding)
    try:
        if adapter is None:
            report["error"] = "Reconnect your account, then try again."
        else:
            report.update(rating_pull.reconcile(binding, adapter, mode))
    except AdapterError as error:
        report["error"] = str(error)
    fields = {"rating_report": report}
    # Scheduled imports start only after a first import the user asked for.
    if mode in (rating_pull.IMPORT, rating_pull.MERGE) and "error" not in report:
        fields["last_reconciled_at"] = timezone.now()
    SyncBinding.objects.filter(pk=binding.pk).update(**fields)


@shared_task(name="Schedule incoming rating sync", queue="celery")
def schedule_incoming_rating_sync():
    """Queue a check for every profile that has finished its first import."""
    bindings = SyncBinding.objects.filter(
        client_kind__in=list(SERVICES),
        last_reconciled_at__isnull=False,
    )
    queued = 0
    for binding in bindings:
        if rating_pull.can_pull(binding):
            sync_incoming_ratings.delay(binding.pk, rating_pull.AUTOMATIC)
            queued += 1
    return queued
