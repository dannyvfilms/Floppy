"""Run a caller-named batch of consumption creates one item at a time.

Each item commits in its own short transaction (the consumption and its
``ConsumptionBatchItem`` row together), so one bad item never rolls back the
others and the SQLite writer lock is released between items.

A worker takes an item by writing a fresh ``claim_token``. The token is re-read
inside the write transaction and the receipt is finished with a conditional
update, so a worker whose 15-minute claim was reclaimed cannot commit a second
consumption or overwrite the newer receipt.
"""

import logging
import time
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from app.db_retry import run_retryable_db_operation
from app.models import ConsumptionBatchItem
from integrations.delivery import calculate_payload_digest

from .consumption_create import (
    ConsumptionError,
    create_provider_consumption,
    normalize_body,
    plan_consumption,
)

logger = logging.getLogger(__name__)

Outcome = ConsumptionBatchItem.Outcome
TERMINAL = (Outcome.CREATED, Outcome.SKIPPED)
# A claimed item that never finished committed nothing (create + row are one
# transaction), so after this long it is safe to hand out again.
STALE_RUNNING = timedelta(minutes=15)
INTER_ITEM_PAUSE_SECONDS = 0.05


class ClaimLostError(Exception):
    """Another worker owns this item now; leave its receipt alone."""


def max_items():
    """Return the per-request item cap."""
    return getattr(settings, "CONSUMPTION_BATCH_MAX_ITEMS", 100)


def item_digest(spec):
    """Return the digest that identifies a requested item's content."""
    return calculate_payload_digest(spec)


def plan_result(user, spec):
    """Return the dry-run result for one item. Writes nothing."""
    plan = plan_consumption(user, spec)
    result = {
        "client_ref": spec["client_ref"],
        "outcome": plan.outcome,
        "existing": plan.existing,
    }
    if plan.item is not None:
        result["item"] = {
            "media_id": plan.item.media_id,
            "source": plan.item.source,
            "title": plan.item.title,
        }
    for key in ("errors", "detail", "consumption_id"):
        value = getattr(plan, key, None)
        if value:
            result[key] = value
    if "progress" in spec:
        result["progress_source"] = "request"
    return result


def _finish(row_id, claim_token, outcome, consumption_id=None, detail=None):
    """Finish a claimed row only while this worker still holds the claim."""
    updated = ConsumptionBatchItem.objects.filter(
        pk=row_id,
        claim_token=claim_token,
    ).update(
        outcome=outcome,
        consumption_id=consumption_id,
        detail=detail or {},
        updated_at=timezone.now(),
    )
    return bool(updated)


def _claim(row_id):
    """Take a pending/failed row; return this worker's token or ``None``."""
    token = uuid4()
    updated = ConsumptionBatchItem.objects.filter(
        pk=row_id,
        outcome__in=[Outcome.PENDING, Outcome.FAILED],
    ).update(
        outcome=Outcome.RUNNING,
        claim_token=token,
        updated_at=timezone.now(),
    )
    return token if updated else None


def release_stale(user, operation_id):
    """Return interrupted items to pending so a resubmit can finish them."""
    return ConsumptionBatchItem.objects.filter(
        user=user,
        operation_id=operation_id,
        outcome=Outcome.RUNNING,
        updated_at__lt=timezone.now() - STALE_RUNNING,
    ).update(outcome=Outcome.PENDING, claim_token=None, updated_at=timezone.now())


def _still_owns(row_id, claim_token):
    return (
        ConsumptionBatchItem.objects.select_for_update()
        .filter(
            pk=row_id,
            claim_token=claim_token,
            outcome=Outcome.RUNNING,
        )
        .exists()
    )


def _apply(user, row, spec, claim_token):
    """Create (or skip) one item inside one transaction."""
    plan = plan_consumption(user, spec)
    if plan.outcome == "skip":
        _finish(
            row.pk,
            claim_token,
            Outcome.SKIPPED,
            plan.consumption_id,
            {"detail": plan.detail},
        )
        return
    if plan.outcome not in ("would_create", "would_append"):
        _finish(
            row.pk,
            claim_token,
            Outcome.FAILED,
            None,
            {
                "reason": plan.outcome,
                "detail": plan.detail,
                "errors": plan.errors,
            },
        )
        return
    body = normalize_body(
        spec["media_type"],
        {k: v for k, v in spec.items() if k not in {"client_ref", "skip_if_existing"}},
    )
    with transaction.atomic():
        if not _still_owns(row.pk, claim_token):
            raise ClaimLostError
        try:
            instance = create_provider_consumption(user, spec["media_type"], body)
        except ConsumptionError as error:
            _finish(
                row.pk,
                claim_token,
                Outcome.FAILED,
                None,
                {"reason": "invalid", **error.payload},
            )
            return
        # The conditional receipt is the commit point: if the claim moved to
        # another worker after the ownership read above, this fails and the
        # consumption rolls back with it.
        if not _finish(
            row.pk,
            claim_token,
            Outcome.CREATED,
            instance.id,
            {"detail": plan.outcome},
        ):
            raise ClaimLostError


def _payload_matches(row, spec):
    return row.payload_digest == item_digest(spec)


def run_batch(user, operation_id, specs, apply=None):
    """Process every unfinished item of an operation; return its rows' results.

    ``apply(user, row, spec, claim_token)`` writes one item and finishes its
    receipt in one transaction; the default creates a consumption.
    """
    apply = apply or _apply
    by_ref = {spec["client_ref"]: spec for spec in specs}
    rows = ConsumptionBatchItem.objects.filter(
        user=user,
        operation_id=operation_id,
        client_ref__in=list(by_ref),
    ).order_by("id")
    for row in rows:
        spec = by_ref[row.client_ref]
        if row.outcome in TERMINAL:
            continue
        if not _payload_matches(row, spec):
            # A competing submission won this reference with different
            # content; never apply the losing payload over its receipt.
            logger.warning(
                "Consumption batch %s item %s payload does not match its receipt",
                operation_id,
                row.client_ref,
            )
            continue
        claim_token = _claim(row.pk)
        if claim_token is None:
            continue
        row.refresh_from_db()
        try:
            run_retryable_db_operation(
                lambda row=row, spec=spec, claim_token=claim_token: apply(
                    user, row, spec, claim_token
                ),
                mode="required",
                operation_name="consumption_batch_item",
            )
        except ClaimLostError:
            logger.info(
                "Consumption batch %s item %s was reclaimed",
                operation_id,
                row.client_ref,
            )
        except Exception as error:
            logger.warning("Batch item %s failed: %s", row.client_ref, error)
            _finish(
                row.pk,
                claim_token,
                Outcome.FAILED,
                None,
                {"reason": "error", "detail": type(error).__name__},
            )
        time.sleep(INTER_ITEM_PAUSE_SECONDS)
    return operation_results(user, operation_id)


def operation_results(user, operation_id):
    """Return the stored per-item results for an operation."""
    results = []
    for row in ConsumptionBatchItem.objects.filter(
        user=user,
        operation_id=operation_id,
    ).order_by("id"):
        stale = (
            row.outcome == Outcome.RUNNING
            and row.updated_at < timezone.now() - STALE_RUNNING
        )
        result = {
            "client_ref": row.client_ref,
            "outcome": "interrupted" if stale else row.outcome,
        }
        if row.consumption_id is not None:
            result["consumption_id"] = row.consumption_id
        if row.detail:
            result["detail"] = row.detail
        results.append(result)
    return results
