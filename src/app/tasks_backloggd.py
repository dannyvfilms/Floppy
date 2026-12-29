"""Celery task for Backloggd community scores."""

from __future__ import annotations

from celery import shared_task


@shared_task(name="Refresh item Backloggd score")
def refresh_item_backloggd_score(item_id):
    """Refresh one game's Backloggd score, queued when its page is opened.

    The queue lock is left to expire, so a failing game is not retried at once.
    """
    from app.models import Item
    from app.services import backloggd_scores

    item = Item.objects.filter(id=item_id).first()
    if item is None:
        return {"result": "missing_item"}
    return {"result": backloggd_scores.refresh_item(item)}
