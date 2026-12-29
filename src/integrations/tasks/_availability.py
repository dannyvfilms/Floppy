"""Keep the server availability of users who show it on cards up to date."""

import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model

from app.log_safety import exception_summary
from integrations.availability import selected_providers
from integrations.inventory import inventory_jellyfin, inventory_plex
from integrations.models import JellyfinAccount, PlexAccount

logger = logging.getLogger(__name__)

AVAILABILITY_TASK_NAME = "Sync server availability"


def queue_availability_sync(user_id):
    """Ask for a user's servers to be read now; the schedule covers a failure."""
    try:
        sync_server_availability.apply_async(kwargs={"user_id": user_id})
    except Exception:
        logger.warning("Could not queue the availability sync", exc_info=True)


@shared_task(name=AVAILABILITY_TASK_NAME)
def sync_server_availability(user_id=None):
    """Read the Plex and Jellyfin libraries of users who show availability.

    The scheduled run (no ``user_id``) queues one task per user, so one large
    library cannot use up another user's time limit.
    """
    users = (
        get_user_model()
        .objects.filter(is_active=True)
        .exclude(availability_providers=[])
    )
    if user_id is None:
        ids = list(users.values_list("pk", flat=True))
        for pk in ids:
            queue_availability_sync(pk)
        return {"queued": len(ids)}
    totals = {"changed": 0, "removed": 0, "failed": 0}
    for user in users.filter(pk=user_id):
        chosen = selected_providers(user)
        runs = []
        if "plex" in chosen and PlexAccount.objects.filter(user=user).exclude(
            plex_token=""
        ):
            runs.append(("Plex", lambda user=user: inventory_plex(user)))
        if "jellyfin" in chosen:
            runs += [
                (
                    "Jellyfin",
                    lambda user=user, account=account: inventory_jellyfin(
                        user, account
                    ),
                )
                for account in JellyfinAccount.objects.filter(
                    user=user, connection_broken=False
                )
            ]
        for name, run in runs:
            # One unreachable server must not stop the others; its rows are
            # left as they were because nothing is pruned on failure.
            try:
                changed, removed = run()
            except SoftTimeLimitExceeded:
                raise
            except Exception as error:
                totals["failed"] += 1
                logger.warning(
                    "%s availability sync failed for user %s: %s",
                    name,
                    user.pk,
                    exception_summary(error),
                )
                continue
            totals["changed"] += changed
            totals["removed"] += removed
    return totals
