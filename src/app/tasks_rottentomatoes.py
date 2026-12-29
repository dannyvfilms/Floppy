"""Celery task for stored Rotten Tomatoes scores."""

from __future__ import annotations

from celery import shared_task


@shared_task(name="Backfill Rotten Tomatoes scores")
def backfill_rottentomatoes_scores():
    """Look up the next batch of tracked and listed titles."""
    from app.services import rottentomatoes_scores

    return {"saved": rottentomatoes_scores.backfill()}
