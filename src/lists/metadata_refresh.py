"""Refresh the provider metadata of every title in a list, in the background.

One refresh runs per list at a time. It works through the list in small batches,
each its own task, so a long list neither holds a worker nor meets the task time
limit. The state in the cache is the lock and the progress; it expires on its own
if a worker dies.
"""

import logging

from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext, ngettext

from app.log_safety import exception_summary
from app.models import Item, MediaTypes, PodcastEpisode, Sources
from app.progress_log import progress
from app.services.metadata_sync import (
    refresh_item_metadata,
    season_for_episode,
    sync_podcast_show_from_rss,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
STATE_SECONDS = 60 * 60


def _state_key(list_id):
    return f"list-metadata-refresh:{list_id}"


def _items(custom_list):
    """Return the list's items that have a provider to refresh from."""
    return Item.objects.filter(
        pk__in=custom_list.customlistitem_set.values("item_id")
    ).exclude(source=Sources.MANUAL.value)


def refresh_state(list_id):
    """Return the running refresh's {total, done, failed}, or None."""
    return cache.get(_state_key(list_id))


def start(custom_list, user):
    """Queue a refresh. Returns (state, started); nothing to refresh gives total 0."""
    from lists.tasks import refresh_list_metadata_task

    state = {"total": _items(custom_list).count(), "done": 0, "failed": 0}
    if not state["total"]:
        return state, False
    if not cache.add(_state_key(custom_list.pk), state, STATE_SECONDS):
        return refresh_state(custom_list.pk) or state, False
    try:
        refresh_list_metadata_task.delay(
            custom_list.pk, user.pk, timezone.now().isoformat()
        )
    except Exception:
        cache.delete(_state_key(custom_list.pk))
        raise
    return state, True


def describe(state, started):
    """Say what pressing Sync Metadata did, for the web page and the API."""
    if started:
        return ngettext(
            "Syncing %(count)s title in the background.",
            "Syncing %(count)s titles in the background.",
            state["total"],
        ) % {"count": state["total"]}
    if not state["total"]:
        return gettext("Nothing in this list can be synced.")
    return gettext("Already syncing: %(done)s of %(total)s titles done.") % {
        "done": state["done"],
        "total": state["total"],
    }


def _refresh(item, user, started_at, seen):
    """Refresh one title. An episode is refreshed through its season or its show."""
    if item.media_type == MediaTypes.PODCAST.value:
        show = (
            PodcastEpisode.objects.filter(
                episode_uuid=item.media_id, show__source=item.source
            )
            .values_list("show__podcast_uuid", flat=True)
            .first()
        )
        if show and ("podcast", show) not in seen:
            seen.add(("podcast", show))
            sync_podcast_show_from_rss(show, item.source)
        return
    if item.media_type == MediaTypes.EPISODE.value:
        item = season_for_episode(item)
    # Already refreshed by this run: another episode of the season, or a repeated task.
    if item is None or (
        item.metadata_refreshed_at and item.metadata_refreshed_at >= started_at
    ):
        return
    refresh_item_metadata(item, user)


def run_batch(custom_list, user, started_at, after_id):
    """Refresh the next titles. Returns the last item id handled, or None when done."""
    state = refresh_state(custom_list.pk) or {
        "total": _items(custom_list).count(),
        "done": 0,
        "failed": 0,
    }
    if after_id == 0:
        progress(
            "list_metadata_refresh_started list_id=%s total=%s",
            custom_list.pk,
            state["total"],
        )
    items = list(_items(custom_list).filter(pk__gt=after_id).order_by("pk")[:BATCH_SIZE])
    seen = set()
    moment = parse_datetime(started_at)
    for item in items:
        try:
            _refresh(item, user, moment, seen)
        except Exception as error:  # one title's provider failure must not stop the rest
            state["failed"] += 1
            logger.warning(
                "list_metadata_refresh_item_failed list_id=%s item_id=%s error=%s",
                custom_list.pk,
                item.pk,
                exception_summary(error),
            )
        state["done"] += 1
        cache.set(_state_key(custom_list.pk), state, STATE_SECONDS)
    if len(items) == BATCH_SIZE:
        progress(
            "list_metadata_refresh_progress list_id=%s done=%s total=%s failed=%s",
            custom_list.pk,
            state["done"],
            state["total"],
            state["failed"],
        )
        return items[-1].pk
    finish(custom_list, state, moment)
    return None


def finish(custom_list, state, started_at):
    """Release the list and log the outcome."""
    cache.delete(_state_key(custom_list.pk))
    if _items(custom_list).filter(
        source=Sources.IGDB.value, media_type=MediaTypes.GAME.value
    ).exists():
        from app.tasks_imdb import refresh_imdb_game_credits_from_datasets

        refresh_imdb_game_credits_from_datasets.delay()
    progress(
        "list_metadata_refresh_finished list_id=%s done=%s failed=%s duration_ms=%s",
        custom_list.pk,
        state["done"],
        state["failed"],
        int((timezone.now() - started_at).total_seconds() * 1000),
    )
