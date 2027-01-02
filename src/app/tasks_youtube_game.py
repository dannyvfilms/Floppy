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


@shared_task(name="Backfill podcast categories")
def backfill_podcast_categories():
    """Read the feed categories of a few tracked shows that have none."""
    from app.services import podcast_categories

    return {"checked": podcast_categories.backfill_show_categories()}


@shared_task(name="Refresh YouTube API metadata")
def refresh_youtube_api_metadata():
    """Purge expired YouTube API data, then refresh videos for viewers with a key.

    Default queue: nothing waits on it. Without any key it only purges.
    """
    from app.services import youtube_api

    return youtube_api.refresh_all()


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
        learned = False
        for item_id in ids:
            result = youtube_game.refresh_due_item(item_id)
            if result == youtube_game.RATE_LIMITED:
                return
            learned = learned or result is not None
        # A short batch is not the end: a new tag can name a series whose
        # unchecked episodes only now become candidates.
        if learned:
            backfill_youtube_game_detail.apply_async((user_id, game_id, token), countdown=2)
            continuing = True
    finally:
        if not continuing and cache.get(key) == token:
            cache.set(key, "", watch.SUMMARY_TTL)
        logger.info("youtube_game_detail_backfill finish game=%s batch=%s continuing=%s",
                    game_id, len(ids), continuing)


@shared_task(name="Reconcile YouTube watch durations", ignore_result=True,
             soft_time_limit=100, time_limit=120)
def reconcile_youtube_watch_durations():
    """Resume a bounded sweep of viewing dates, newest first.

    Recent and annual Statistics are what people look at, so they are mended
    first. The cursor is the oldest date done, so a sweep visits each date once.
    """
    from collections import Counter, defaultdict
    from datetime import date, datetime, time, timedelta

    from django.utils import timezone

    from app import reconcile_state
    from app.services.youtube_duration import _youtube_plays, reconcile_days

    key = "youtube-watch-duration"
    state = reconcile_state.should_run(key, 4)
    if state is None:
        return
    try:
        logger.info("youtube_duration reconcile start cursor=%s", state.last_cursor_item_id)
        fields = ("video__user_id", "end_date", "history_day")
        sweep = _youtube_plays()
        if state.last_cursor_item_id:
            oldest_done = date.fromordinal(state.last_cursor_item_id)
            sweep = sweep.filter(
                end_date__lt=timezone.make_aware(datetime.combine(oldest_done, time.min)),
            )
        rows = list(sweep.order_by("-end_date", "-pk").values_list(*fields)[:300])
        # Plays which arrived behind the cursor do not wait for the next sweep.
        arrivals = _youtube_plays().filter(
            duration_evidence=[], created_at__gte=timezone.now() - timedelta(days=1),
        ).order_by("-end_date", "-pk").values_list(*fields)[:100]
        # Drain legacy position estimates promptly while the date sweep continues.
        positions = _youtube_plays().filter(
            duration_evidence=["position"],
        ).order_by("-end_date", "-pk").values_list(*fields)[:100]
        days = defaultdict(set)
        for user_id, when, original_day in [*rows, *arrivals, *positions]:
            days[user_id].add(original_day or timezone.localtime(when).date())
        metrics = Counter()
        changed = sum(
            reconcile_days(user_id, dates, metrics=metrics)
            for user_id, dates in days.items()
        )
        metrics["net_seconds"] = metrics["seconds_added"] - metrics["seconds_removed"]
        state.last_cursor_item_id = (
            timezone.localtime(rows[-1][1]).date().toordinal() if rows else 0
        )
        state.next_run_after = None if rows else timezone.now() + timedelta(hours=6)
        state.save(update_fields=["last_cursor_item_id", "next_run_after"])
        logger.info(
            "youtube_duration reconcile finish rows=%s changed=%s metrics=%s",
            len(rows), changed, dict(sorted(metrics.items())),
        )
    finally:
        reconcile_state.release(key)
