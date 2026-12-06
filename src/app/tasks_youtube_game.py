"""Celery tasks that look up YouTube game tags and video runtimes."""

from __future__ import annotations

import logging
import uuid

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="Look up YouTube game tag")
def lookup_youtube_game_tag(item_id):
    """Fetch and store the game tag and runtime for one shared YouTube video.

    Runs on the default queue: no page waits on it.
    """
    from app.services import youtube_game

    return youtube_game.refresh_due_item(item_id)


@shared_task(name="Backfill YouTube game tags")
def backfill_youtube_game_tags():
    """Look up a small batch of videos due for game tag or runtime collection."""
    from app.services import youtube_game

    return {"looked_up": youtube_game.backfill_due_items()}


@shared_task(name="Backfill YouTube video runtimes", soft_time_limit=600, time_limit=620)
def backfill_youtube_video_runtimes(token=None):
    """Run one bounded batch, with a single worker across scheduled invocations."""
    from django.core.cache import cache

    from app.cache_safety import ON_ERROR_SKIP, acquire_lock, release_lock
    from app.services import youtube_game

    chain_key = "youtube:runtime-backfill:chain"
    chain_ttl = 1800
    new_chain = token is None
    if new_chain:
        token = uuid.uuid4().hex
        if not cache.add(chain_key, token, timeout=chain_ttl):
            return {"looked_up": 0, "status": "already_running"}
    elif cache.get(chain_key) != token:
        return {"looked_up": 0, "status": "superseded"}

    key = "youtube:runtime-backfill"
    if not acquire_lock(key, timeout=660, on_error=ON_ERROR_SKIP):
        if new_chain and cache.get(chain_key) == token:
            cache.delete(chain_key)
        return {"looked_up": 0, "status": "already_running"}
    logger.info("youtube_runtime_backfill start")
    try:
        count = youtube_game.backfill_runtime_items()
        logger.info("youtube_runtime_backfill finish looked_up=%s", count)
    except Exception:
        if cache.get(chain_key) == token:
            cache.delete(chain_key)
        raise
    finally:
        release_lock(key)
    if count == youtube_game.RUNTIME_BACKFILL_BATCH and not cache.get(youtube_game.RATE_LIMIT_KEY):
        cache.touch(chain_key, timeout=chain_ttl)
        try:
            backfill_youtube_video_runtimes.apply_async(args=[token], countdown=1)
        except Exception:
            if cache.get(chain_key) == token:
                cache.delete(chain_key)
            raise
    elif cache.get(chain_key) == token:
        cache.delete(chain_key)
    return {"looked_up": count}


@shared_task(name="Backfill opened game's YouTube history", ignore_result=True,
             soft_time_limit=120, time_limit=140)
def backfill_youtube_game_detail(user_id, game_id, token):
    """Prioritize a viewer's game in bounded batches on the default worker."""
    from django.core.cache import cache

    from app.models import Item, MediaTypes
    from app.services import youtube_game
    from app.services import youtube_game_watch as watch

    key = watch._game_backfill_key(user_id, game_id)
    if cache.get(key) != token:
        return
    cache.touch(key, watch.GAME_BACKFILL_TTL)
    logger.info("youtube_game_detail_backfill start game=%s", game_id)
    ids = []
    continuing = False
    try:
        game = Item.objects.filter(pk=game_id, media_type=MediaTypes.GAME.value).first()
        if game is None:
            return
        ids = watch.game_backfill_candidates(user_id, game)
        for item_id in ids:
            if youtube_game.refresh_due_item(item_id) == youtube_game.RATE_LIMITED:
                return
        if len(ids) == watch.GAME_BACKFILL_BATCH:
            backfill_youtube_game_detail.apply_async((user_id, game_id, token), countdown=2)
            continuing = True
    finally:
        if not continuing and cache.get(key) == token:
            cache.set(key, "", watch.SUMMARY_TTL)
        logger.info("youtube_game_detail_backfill finish game=%s batch=%s continuing=%s",
                    game_id, len(ids), continuing)
