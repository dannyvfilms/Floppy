"""Copies a shared watch to someone who always accepts the sender."""

from celery import shared_task

from app.providers import services
from app.services import watch_together


@shared_task(
    name="Copy shared watch",
    autoretry_for=(services.ProviderAPIError,),
    retry_backoff=60,
    max_retries=5,
)
def copy_shared_watch_task(share_id):
    """Copy one invitation. A copy that keeps failing stays in the recipient's inbox."""
    watch_together.copy_share(share_id)
