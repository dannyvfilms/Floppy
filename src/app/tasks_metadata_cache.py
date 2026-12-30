"""Provider metadata cache helpers and item metadata fetch utilities.

Extracted from tasks.py. Re-exported from app.tasks for backward compatibility.
"""

import logging

from django.contrib.auth import get_user_model
from django.core.cache import cache

from app.log_safety import exception_summary
from app.models import Item, MediaTypes, Sources
from app.providers import credentials, services
from app.tasks_backfill_state import MalformedItemIdentityError

logger = logging.getLogger(__name__)


def _exception_with_details(exc: Exception) -> str:
    """Return a compact exception summary that preserves the message when present."""
    summary = exception_summary(exc)
    details = str(exc).strip()
    if details and details != summary:
        return f"{summary}: {details}"
    return summary


def _metadata_cache_keys_for_item(item: Item):
    keys = {
        f"{item.source}_{item.media_type}_{item.media_id}",
    }
    if item.source == Sources.TVDB.value:
        from app.providers import tvdb

        keys.update(
            tvdb.metadata_cache_keys(
                item.media_id,
                item.season_number
                if item.media_type == MediaTypes.SEASON.value
                else None,
            ),
        )
    if item.source == Sources.TMDB.value:
        from app.providers import tmdb

        # Built through the provider's own helpers because the movie and season
        # keys carry a strategy version the hand-rolled key above doesn't have,
        # so clearing by that shape alone would silently miss them (issue #1066).
        keys.update(
            tmdb.metadata_cache_keys(
                item.media_id,
                item.media_type,
                season_number=item.season_number,
                episode_number=item.episode_number,
            ),
        )
    if (
        item.source == Sources.BGG.value
        and item.media_type == MediaTypes.BOARDGAME.value
    ):
        keys.add(f"bgg_boardgame_{item.media_id}")
    if (
        item.source == Sources.MUSICBRAINZ.value
        and item.media_type == MediaTypes.MUSIC.value
    ):
        keys.add(f"musicbrainz_recording_{item.media_id}")
    return [key for key in keys if key]


def _clear_item_metadata_cache(item: Item):
    keys = _metadata_cache_keys_for_item(item)
    if not keys:
        return
    try:
        cache.delete_many(keys)
    except Exception:  # pragma: no cover - cache backends may not support delete_many
        for key in keys:
            try:
                cache.delete(key)
            except Exception:  # noqa: S112  # deliberate best-effort; skip the item and continue
                continue


def _clear_items_metadata_cache(items):
    keys = set()
    for item in items:
        keys.update(_metadata_cache_keys_for_item(item))
    if not keys:
        return
    try:
        cache.delete_many(keys)
    except Exception:  # pragma: no cover - cache backends may not support delete_many
        for key in keys:
            try:
                cache.delete(key)
            except Exception:  # noqa: S112  # deliberate best-effort; skip the key and continue
                continue


def provider_key_scope(item: Item, user_id=None):
    """Return the scope that lets a background fetch use the tracking user's keys.

    A Celery task runs no middleware, so a personal IGDB key is ignored unless
    the task opens the scope itself. Only IGDB games carry per-user keys.
    ``user_id`` is whoever asked for the work: their key comes first, which
    also covers a game nobody tracks yet.
    """
    user = None
    if (
        item.source == Sources.IGDB.value
        and item.media_type == MediaTypes.GAME.value
    ):
        from app.tasks_game_groups import _users_by_item

        if user_id:
            user = get_user_model().objects.filter(pk=user_id).first()
        if user is None or not credentials.is_configured("igdb", user):
            user = _users_by_item([item])(item) or user
    return credentials.current_user_scope(user)


def _fetch_item_metadata(item: Item):
    with provider_key_scope(item):
        return _fetch_item_metadata_unscoped(item)


def _fetch_item_metadata_unscoped(item: Item):
    if item.media_type == MediaTypes.SEASON.value:
        if item.season_number is None:
            msg = "season item missing season_number"
            raise MalformedItemIdentityError(msg)
        return services.get_media_metadata(
            item.media_type,
            item.media_id,
            item.source,
            [item.season_number],
        )
    if item.media_type == MediaTypes.EPISODE.value:
        if item.season_number is None or item.episode_number is None:
            msg = "episode item missing season_number or episode_number"
            raise MalformedItemIdentityError(msg)
        return services.get_media_metadata(
            item.media_type,
            item.media_id,
            item.source,
            [item.season_number],
            item.episode_number,
        )
    return services.get_media_metadata(
        item.media_type,
        item.media_id,
        item.source,
    )
