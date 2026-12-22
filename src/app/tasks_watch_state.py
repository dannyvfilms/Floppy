"""Backfill the canonical watched-state projection over an existing library.

The projection maintains itself from here on through signals, but a library
tracked before it existed has no rows at all. This walks those items once and
projects them.

It emits **no changes and no deliveries**, by construction: ``project_watch_state``
only records a change when the user is already synchronizing, and a user cannot
be synchronizing before their first connection is activated. That is load
bearing — a backfill that emitted changes would push a user's entire library out
to every connected provider the moment they upgraded.
"""

import logging
import time

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model

from app import reconcile_state
from app.models import BackfillReconcileState, Item, MediaTypes, WatchState
from app.services.sync_lock import state_transaction
from app.services.watch_state import PROJECTED_MEDIA_TYPES, project_watch_state

logger = logging.getLogger(__name__)

BACKGROUND_TASK_PRIORITY = getattr(settings, "CELERY_TASK_PRIORITY_BACKGROUND", 9)
BACKFILL_BATCH_SIZE = 500

# Libraries tracked before the projection had no rows, and bulk imports before
# 2026-10-18 left stale ones behind (an overwrite deleted rows, which projected
# "unwatched", then wrote them back without projecting). Bump the version to
# re-check every library after another such write path is found.
# Version 2: migration 0230 folded empty-bucket item twins with frozen models,
# so no signal re-projected the surviving item (prompt 63).
REPAIR_KEY = "watch_state_repair"
# Version 3: migration 0260 folded seasons stored twice, also with frozen models.
REPAIR_VERSION = 3
# Leaves room under the soft time limit; an unfinished sweep resumes next run.
REPAIR_TIME_BUDGET_SECONDS = 5 * 60


def _tracked_item_ids(user, media_type):
    """Return ids of items this user has tracking rows for, for one type."""
    if media_type == MediaTypes.EPISODE.value:
        from app.models import Episode

        return Episode.objects.filter(
            related_season__user=user,
            item__isnull=False,
        ).values_list("item_id", flat=True)

    from django.apps import apps

    model = apps.get_model(app_label="app", model_name=media_type)
    manager = getattr(model, "all_objects", model.objects)
    return manager.filter(user=user).values_list("item_id", flat=True)


def backfill_user_watch_state(user, *, after_item_id=0, limit=BACKFILL_BATCH_SIZE):
    """Project one batch of a user's library.

    Returns the last item id processed, or None when the user is done. Batching
    by item id makes the walk resumable after a crash without a cursor table.
    """
    item_ids = set()
    for media_type in PROJECTED_MEDIA_TYPES:
        item_ids.update(_tracked_item_ids(user, media_type))

    items = (
        Item.objects.filter(id__in=item_ids, id__gt=after_item_id)
        .order_by("id")[:limit]
    )
    items = list(items)
    if not items:
        return None

    from app.signals import suppress_media_change_side_effects

    # The baseline is not a new decision for legacy provider save signals.
    with suppress_media_change_side_effects():
        for item in items:
            project_watch_state(user, item, record_changes=False)

    return items[-1].id


@shared_task(name="Backfill canonical watch state")
def backfill_watch_state(user_id=None, *, only_if_pending=False):
    """Project canonical state for one user, or for everyone."""
    user_model = get_user_model()
    users = (
        user_model.objects.filter(id=user_id)
        if user_id
        else user_model.objects.all().order_by("id")
    )

    projected = 0
    for user in users:
        key = f"{REPAIR_KEY}_user_{user.pk}"
        if only_if_pending:
            state = reconcile_state.get_state(key, REPAIR_VERSION)
            if state.completed_at is not None or not reconcile_state.acquire(key, state):
                continue
        try:
            with state_transaction(user.pk) as sequence:
                generation = sequence.sync_generation
            cursor = 0
            while True:
                cursor = backfill_user_watch_state(user, after_item_id=cursor)
                if cursor is None:
                    break
                projected += 1
            with state_transaction(user.pk) as sequence:
                if sequence.sync_generation == generation:
                    reconcile_state.get_state(f"{REPAIR_KEY}_user_{user.pk}", REPAIR_VERSION)
                    reconcile_state.mark_complete(f"{REPAIR_KEY}_user_{user.pk}", REPAIR_VERSION)
        finally:
            if only_if_pending:
                reconcile_state.release(key)

    logger.info(
        "Watch state backfill complete (users=%s, batches=%s, rows=%s)",
        users.count(),
        projected,
        WatchState.objects.count(),
    )
    return projected


def repair_watch_state(time_budget=REPAIR_TIME_BUDGET_SECONDS):
    """Backfill every library once, resuming per user after a time budget.

    Returns whether every user is done. Each user keeps its own cursor row, so
    a large library is never restarted from the top.
    """
    deadline = time.monotonic() + time_budget
    for user in get_user_model().objects.order_by("id").iterator():
        key = f"{REPAIR_KEY}_user_{user.pk}"
        with state_transaction(user.pk) as sequence:
            state = reconcile_state.get_state(key, REPAIR_VERSION)
            if state.completed_at is not None:
                continue
            generation = sequence.sync_generation
            cursor = state.last_cursor_item_id
        while True:
            if time.monotonic() > deadline:
                return False
            cursor = backfill_user_watch_state(user, after_item_id=cursor)
            with state_transaction(user.pk) as sequence:
                if sequence.sync_generation != generation:
                    return False
                if cursor is None:
                    reconcile_state.mark_complete(key, REPAIR_VERSION)
                    break
                BackfillReconcileState.objects.filter(key=key).update(
                    last_cursor_item_id=cursor,
                )
    return True


@shared_task(name="Ensure watch state repair")
def ensure_watch_state_repair():
    """Run the one-time watch state repair unless it is finished or running."""
    state = reconcile_state.should_run(REPAIR_KEY, REPAIR_VERSION)
    if state is None:
        return {"skipped": True, "reason": "not_due"}
    if not reconcile_state.acquire(REPAIR_KEY, state):
        return {"skipped": True, "reason": "already_running"}
    try:
        if repair_watch_state():
            reconcile_state.mark_complete(REPAIR_KEY, REPAIR_VERSION)
            return {"complete": True}
        reconcile_state.mark_progress(REPAIR_KEY, REPAIR_VERSION, cursor=0, enqueued=1)
        return {"complete": False}
    finally:
        reconcile_state.release(REPAIR_KEY)
