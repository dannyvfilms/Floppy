"""Cache-backed live playback state for webhook-driven now-playing UI."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Q
from django.urls import get_script_prefix
from django.utils import timezone
from django.utils.http import RFC3986_SUBDELIMS, escape_leading_slashes
from django.utils.text import slugify

from app import backdrops, helpers
from app.helpers import coerce_int as _coerce_int
from app.metadata_utils import ANIME_SUPPLEMENT_GENRE, genre_list_has_name
from app.models import Item, ItemProviderLink, MediaTypes, Sources
from app.models.episode_runtimes import (
    EXCLUDED_RUNTIME_SENTINELS,
    usable_runtime_minutes,
)

logger = logging.getLogger(__name__)

PLAYBACK_CACHE_PREFIX = "active_playback_v2"
PLAYBACK_CACHE_TIMEOUT_SECONDS = 6 * 60 * 60
PLAYBACK_HARD_STALE_SECONDS = 4 * 60 * 60
PLAYBACK_PAUSE_STALE_SECONDS = 45 * 60
PLAYBACK_END_BUFFER_SECONDS = 30
PLAYBACK_SCROBBLE_BUFFER_SECONDS = 30  # small buffer after calculated end time
# Watched threshold the media servers scrobble at, used as the floor for a
# scrobbled title's progress when the event carries no view offset.
PLAYBACK_SCROBBLE_MIN_PROGRESS_RATIO = 0.9
PLAYBACK_SCROBBLE_FALLBACK_SECONDS = 15 * 60  # fallback when duration unavailable
PLAYBACK_STOP_GRACE_SECONDS = 60

PLAYBACK_STATUS_PLAYING = "playing"
PLAYBACK_STATUS_PAUSED = "paused"
PLAYBACK_STATUS_STOPPED = "stopped"
# A stop the receiver has accepted but the worker has not applied yet. Only the
# Home cards show it; the public now-playing API keeps its three statuses.
PLAYBACK_STATUS_SAVING = "saving"
PLAYBACK_SAVING_TIMEOUT_SECONDS = 60 * 60

PLAYBACK_PROGRESS_EVENTS = (
    "media.pause",
    "media.resume",
    "media.stop",
    "media.scrobble",
)
PLAYBACK_COMPLETION_TAIL_RATIO = 0.1

# Receipt time of the webhook being processed. Watching a title closes its
# resume point from a post_save signal, which no caller can hand the time to.
_WEBHOOK_EVENT_AT: ContextVar[float | None] = ContextVar(
    "webhook_event_at",
    default=None,
)


@contextmanager
def webhook_event_time(event_at: float | None):
    """Date progress completions inside the block with a webhook's receipt time.

    A completion with a receipt time is ordered against ``last_event_at`` like
    any other webhook progress write. Outside a block, completions come from the
    UI or API and leave the clock alone.
    """
    token = _WEBHOOK_EVENT_AT.set(event_at)
    try:
        yield
    finally:
        _WEBHOOK_EVENT_AT.reset(token)


def current_webhook_event_at() -> float | None:
    """Return the receipt time of the webhook being processed, if any."""
    return _WEBHOOK_EVENT_AT.get()


def close_resume_point_without_play(user_id: int, item_id: int) -> None:
    """Date a watched title's resume point when no play row was saved.

    A deduplicated completion saves no history, so the post_save signal that
    closes the resume point never runs. Its receipt time must still move the
    clock, or an older pause processed later reopens the title. Outside a
    webhook there is no receipt time and nothing to order, so this does nothing.
    """
    event_at = current_webhook_event_at()
    if event_at is None:
        return
    from api.fork_views_playback import complete_playback_progress

    complete_playback_progress(user_id, item_id, event_at=event_at)

# Types a manual Check-in can put on the card. Media servers only report movies
# and episodes; these have no runtime to play against, so the card shows elapsed
# time instead of progress.
SESSION_MEDIA_TYPES = (
    MediaTypes.GAME.value,
    MediaTypes.BOARDGAME.value,
    MediaTypes.BOOK.value,
    MediaTypes.COMIC.value,
    MediaTypes.MANGA.value,
    MediaTypes.VIDEO.value,
)

IMAGE_RESOLVE_GUARD_PREFIX = "playback_img_fill"
IMAGE_RESOLVE_GUARD_SECONDS = 60
EPISODE_STILL_CACHE_PREFIX = "playback_ep_still"
EPISODE_STILL_SUCCESS_SECONDS = 60 * 60 * 24 * 7
EPISODE_STILL_FAILURE_SECONDS = 60 * 60
PLAYBACK_IMAGE_RESOLVER_VERSION = 2
SEASON_BACKDROP_CACHE_PREFIX = "playback_season_backdrop"
SEASON_BACKDROP_SUCCESS_SECONDS = 60 * 60 * 24 * 7
SEASON_BACKDROP_FAILURE_SECONDS = 60 * 60


# Manual check-ins each get their own card, one per media type (see
# ``app.checkin``). A real scrobble keeps using the default, unnamed card.
CHECKIN_SLOTS = (
    MediaTypes.MOVIE.value,
    MediaTypes.TV.value,
    *SESSION_MEDIA_TYPES,
)


def _cache_key(user_id: int, slot: str | None = None) -> str:
    if slot:
        return f"{PLAYBACK_CACHE_PREFIX}:{user_id}:checkin:{slot}"
    return f"{PLAYBACK_CACHE_PREFIX}:{user_id}"


def _coerce_float(value, default=None):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _now_ts(now=None) -> int:
    current = now or timezone.now()
    return int(current.timestamp())


def _extract_ms_value(payload: dict, *keys) -> int | None:
    metadata = payload.get("Metadata", {}) or {}
    for key in keys:
        value = metadata.get(key)
        if value is None:
            value = payload.get(key)
        parsed = _coerce_int(value)
        if parsed is not None and parsed >= 0:
            return parsed
    return None


def _extract_duration_seconds(payload: dict) -> int | None:
    duration_ms = _extract_ms_value(payload, "duration", "Duration")
    if duration_ms is None:
        return None
    return max(0, duration_ms // 1000)


def _extract_offset_seconds(payload: dict) -> int | None:
    offset_ms = _extract_ms_value(payload, "viewOffset", "ViewOffset")
    if offset_ms is None:
        return None
    return max(0, offset_ms // 1000)


def position_from_percent(percent, duration_seconds) -> int | None:
    """Turn "how far through" into seconds, or None when the length is unknown."""
    duration = _coerce_int(duration_seconds, 0) or 0
    if percent is None or duration <= 0:
        return None
    return round(duration * min(max(float(percent), 0.0), 100.0) / 100)


def runtime_seconds(item) -> int:
    """Return the provider runtime of a tracked item in seconds, 0 if unknown."""
    minutes = usable_runtime_minutes(item.runtime_minutes if item else None)
    return minutes * 60 if minutes else 0


def _offset_from_percent(percent, *, duration_seconds, ref) -> int | None:
    """Seconds for a client that reports only a percentage.

    The event's own duration wins; otherwise the runtime Floppy holds for the
    title. `ref` is any dict `_resolve_state_item` can read.
    """
    if percent is None:
        return None
    duration = _coerce_int(duration_seconds, 0) or 0
    if duration <= 0 and ref.get("media_type") in (
        MediaTypes.MOVIE.value,
        MediaTypes.EPISODE.value,
    ):
        duration = runtime_seconds(_resolve_state_item(ref))
    return position_from_percent(percent, duration)


def _extract_episode_numbers(payload: dict) -> tuple[int | None, int | None]:
    metadata = payload.get("Metadata", {}) or {}
    season_number = _coerce_int(metadata.get("parentIndex"))
    episode_number = _coerce_int(metadata.get("index"))
    return season_number, episode_number


def set_user_playback_state(
    user_id: int,
    state: dict,
    slot: str | None = None,
) -> None:
    """Write playback state dict to cache."""
    cache.set(
        _cache_key(user_id, slot),
        state,
        timeout=PLAYBACK_CACHE_TIMEOUT_SECONDS,
    )
    _queue_playback_webhook(user_id)
    _queue_system_surfaces(user_id)


def _queue_system_surfaces(user_id):
    """Notify registered system surfaces after a playback state change."""
    from app.services.playback_surface import queue_refresh

    queue_refresh(user_id)


def _queue_playback_webhook(user_id: int) -> None:
    """Queue the outgoing playback webhook, for users who configured one.

    Hung off the single writer rather than the event handlers so it cannot
    miss a state change: play, pause, resume, stop, scrobble and the deferred
    artwork fill all land here.

    A user who has configured nothing pays one indexed EXISTS query and no
    more — everything past that check happens in a separate task, so a slow
    endpoint cannot delay the state write that just succeeded. The media-server
    webhooks all reach this from a Celery worker (`process_webhook.delay`), but
    `ScrobbleView._update_live_playback` reaches it in-request, so that query is
    on the response path for the scrobble API.
    """
    has_webhook = (
        get_user_model()
        .objects.filter(pk=user_id)
        .exclude(playback_webhook_url="")
        .exists()
    )
    if not has_webhook:
        return

    from app.tasks import post_playback_webhook

    post_playback_webhook.delay(user_id)


def peek_user_playback_state(user_id: int, slot: str | None = None) -> dict | None:
    """Return the cached card state as stored, without expiry side effects."""
    return cache.get(_cache_key(user_id, slot))


def clear_user_playback_state(user_id: int, slot: str | None = None) -> None:
    """Remove playback state from cache."""
    if cache.delete(_cache_key(user_id, slot)):
        _queue_system_surfaces(user_id)


def _saving_key(user_id: int) -> str:
    return f"{_cache_key(user_id)}:saving"


def mark_playback_saving(
    user_id: int,
    *,
    event_id: str,
    rating_key: str | None,
    received_ts: float,
) -> None:
    """Note a stop that is queued, so the card does not just disappear.

    Called by the webhook receiver, so it is one cache write and never touches
    the card state the worker orders events against.
    """
    cache.set(
        _saving_key(user_id),
        {"event_id": event_id, "rating_key": rating_key, "at": received_ts},
        timeout=PLAYBACK_SAVING_TIMEOUT_SECONDS,
    )


def finish_playback_saving(user_id: int, event_id: str | None) -> None:
    """Drop the note once the worker is done with that event."""
    pending = cache.get(_saving_key(user_id))
    if pending and pending.get("event_id") == event_id:
        cache.delete(_saving_key(user_id))


def _is_saving(user_id: int, state: dict) -> bool:
    """Whether a queued stop applies to this card."""
    pending = cache.get(_saving_key(user_id))
    if not pending or state.get("checkin_token"):
        return False
    rating_key = str(pending.get("rating_key") or "").strip()
    if rating_key and rating_key != str(state.get("rating_key") or "").strip():
        return False
    # A later play of the same title is playing again, not saving.
    state_ts = _coerce_float(
        state.get("event_ts"), _coerce_int(state.get("updated_at_ts"), 0)
    )
    return state_ts <= pending["at"]


def get_session_start(
    user_id: int,
    *,
    playback_media_type: str,
    media_id,
    rating_key: str | None = None,
):
    """Return when Now Playing first saw this title playing, or None.

    A stop or scrobble is what writes a tracking row, but by then the
    play has already been underway; the session start is the real start time.
    None when nothing is cached for this title (e.g. after a restart), or when
    the cached state was created by the event being processed (a scrobble that
    arrives with a cold cache starts and updates its state in the same second).
    """
    state = cache.get(_cache_key(user_id))
    if not _state_matches(
        state,
        rating_key=rating_key,
        media_id=media_id,
        playback_media_type=playback_media_type,
    ):
        return None
    started_at_ts = _coerce_int(state.get("started_at_ts"))
    updated_at_ts = _coerce_int(state.get("updated_at_ts"))
    if not started_at_ts or (updated_at_ts and started_at_ts >= updated_at_ts):
        return None
    return datetime.fromtimestamp(started_at_ts, tz=UTC).replace(
        second=0,
        microsecond=0,
    )


def _state_matches(
    state: dict | None,
    *,
    rating_key: str | None,
    media_id: str | None,
    playback_media_type: str | None,
    season_number: int | None = None,
    episode_number: int | None = None,
) -> bool:
    if not state:
        return False

    if playback_media_type == MediaTypes.EPISODE.value and (
        season_number is not None or episode_number is not None
    ):
        if state.get("media_type") != playback_media_type:
            return False
        if season_number is not None and _coerce_int(
            state.get("season_number")
        ) != _coerce_int(season_number):
            return False
        if episode_number is not None and _coerce_int(
            state.get("episode_number")
        ) != _coerce_int(episode_number):
            return False

    stored_rating_key = str(state.get("rating_key") or "").strip()
    if rating_key and stored_rating_key:
        return stored_rating_key == rating_key

    stored_media_id = str(state.get("media_id") or "").strip()
    if media_id and stored_media_id:
        return (
            str(media_id).strip() == stored_media_id
            and state.get("media_type") == playback_media_type
        )

    return False


def _identifiers_from_state(
    state: dict | None,
    *,
    rating_key: str | None,
    media_id: str | None,
    season_number: int | None,
    episode_number: int | None,
) -> tuple[str | None, int | None, int | None]:
    """Recover identifiers omitted by a pause/stop event from matching state."""
    if media_id is not None or not rating_key or not state:
        return media_id, season_number, episode_number

    if str(state.get("rating_key") or "") != str(rating_key):
        return media_id, season_number, episode_number

    return (
        state.get("media_id"),
        season_number if season_number is not None else state.get("season_number"),
        episode_number if episode_number is not None else state.get("episode_number"),
    )


def _state_matches_item(state: dict | None, item: Item | None) -> bool:
    if not state or item is None:
        return False
    if state.get("mapped_item_id") is not None:
        return str(state["mapped_item_id"]) == str(item.pk)
    if state.get("media_type") != item.media_type:
        return False
    if item.media_type == MediaTypes.EPISODE.value and (
        _coerce_int(state.get("season_number")) != item.season_number
        or _coerce_int(state.get("episode_number")) != item.episode_number
    ):
        return False
    return (state.get("source") or Sources.TMDB.value) == item.source and str(
        state.get("media_id") or ""
    ) == str(item.media_id)


def update_playback_position(
    *,
    user_id: int,
    item: Item,
    position_seconds: int,
    duration_seconds: int | None = None,
) -> bool:
    """Move an existing real playback card without changing its session state."""
    state = get_user_playback_state(user_id)
    if (
        not state
        or state.get("checkin_token")
        or state.get("status") not in (PLAYBACK_STATUS_PLAYING, PLAYBACK_STATUS_PAUSED)
        or not _state_matches_item(state, item)
    ):
        return False

    now_ts = _now_ts()
    updated = dict(state)
    updated.pop("estimated_progress_seconds", None)
    updated.update(
        {
            "view_offset_seconds": max(0, int(position_seconds)),
            "updated_at_ts": now_ts,
            "event_ts": float(now_ts),
            "expires_at_ts": now_ts + PLAYBACK_HARD_STALE_SECONDS,
            "progress_percent": None,
            "scrobble_expires_at_ts": None,
            "stop_expires_at_ts": None,
        }
    )
    if duration_seconds is not None:
        updated["duration_seconds"] = max(0, int(duration_seconds))
    updated["pause_expires_at_ts"] = (
        now_ts + PLAYBACK_PAUSE_STALE_SECONDS
        if updated.get("status") == PLAYBACK_STATUS_PAUSED
        else None
    )
    set_user_playback_state(user_id, updated)
    return True


def _store_playback_progress(
    user_id: int,
    *,
    event_type: str,
    playback_media_type: str | None,
    media_id: str | None = None,
    source: str = Sources.TMDB.value,
    season_number: int | None = None,
    episode_number: int | None = None,
    view_offset_seconds: int | None,
    duration_seconds: int | None,
    item: Item | None = None,
    provider_completed: bool | None = None,
    event_at: float | None = None,
) -> None:
    """Mirror a webhook position into the durable progress store.

    ``item`` is supplied after webhook media processing for first-session and
    cold-cache stops.  When it is absent, only an exact existing Item lookup
    is allowed; no provider or title-based guess is made.

    ``event_at`` is when the webhook request arrived, so a queued event that is
    processed after a newer one cannot overwrite that newer progress.
    """
    if event_type not in PLAYBACK_PROGRESS_EVENTS:
        return

    completion_only = event_type == "media.scrobble" and view_offset_seconds is None
    if view_offset_seconds is None and not completion_only:
        return

    try:
        if item is None:
            item = _resolve_state_item(
                {
                    "media_id": media_id,
                    "source": source,
                    "media_type": playback_media_type,
                    "season_number": season_number,
                    "episode_number": episode_number,
                },
            )
        if item is None or item.media_type != playback_media_type:
            return

        from api.fork_views_playback import upsert_playback_progress

        user = get_user_model().objects.get(pk=user_id)
        duration = _coerce_int(duration_seconds)
        duration = max(0, duration) if duration is not None else None
        if duration == 0:
            duration = None

        if completion_only:
            upsert_playback_progress(
                user,
                item,
                None,
                duration,
                completed=True,
                preserve_position=True,
                fill_missing_duration=True,
                event_at=event_at,
            )
            return

        position = _coerce_int(view_offset_seconds)
        if position is None:
            return
        position = max(0, position)

        completion = (
            provider_completed
            if provider_completed is not None
            else event_type == "media.scrobble"
        )
        in_tail = (
            provider_completed is None
            and event_type != "media.scrobble"
            and duration is not None
            and position >= duration * (1 - PLAYBACK_COMPLETION_TAIL_RATIO)
        )
        # A stop in the last 10% finishes the title, as a scrobble would.
        completion = completion or in_tail
        preserve_completion = False
        upsert_playback_progress(
            user,
            item,
            position,
            duration,
            completed=completion,
            preserve_duration=duration is None,
            preserve_completed=preserve_completion,
            event_at=event_at,
        )
    except Exception:
        logger.warning("Webhook playback-progress update failed", exc_info=True)


def store_playback_progress(
    user_id: int,
    *,
    event_type: str,
    playback_media_type: str | None,
    view_offset_seconds: int | None,
    duration_seconds: int | None,
    item: Item,
    provider_completed: bool | None = None,
    event_at: float | None = None,
) -> None:
    """Persist a stop position against an Item resolved by webhook processing."""
    _store_playback_progress(
        user_id,
        event_type=event_type,
        playback_media_type=playback_media_type,
        view_offset_seconds=view_offset_seconds,
        duration_seconds=duration_seconds,
        item=item,
        provider_completed=provider_completed,
        event_at=event_at,
    )


def _release_checkin_card(
    user_id: int,
    playback_media_type: str | None,
    media_id: str | None,
) -> None:
    """Tell a check-in of the same title that a real event is taking its card.

    Only the check-in for this very title is affected; check-ins of other
    media types keep their own cards (see ``app.checkin``).
    """
    slot = (
        MediaTypes.TV.value
        if playback_media_type == MediaTypes.EPISODE.value
        else playback_media_type
    )
    if slot not in CHECKIN_SLOTS:
        return
    card = cache.get(_cache_key(user_id, slot))
    if not card or not card.get("checkin_token"):
        return
    if media_id is None or str(card.get("media_id")) != str(media_id):
        return
    from app import checkin

    cache.delete(_cache_key(user_id, slot))
    checkin.mark_taken_over(user_id, card["checkin_token"])


def apply_playback_event(
    *,
    user_id: int,
    event_type: str,
    playback_media_type: str | None,
    media_id: str | None = None,
    source: str = Sources.TMDB.value,
    rating_key: str | None = None,
    title: str | None = None,
    series_title: str | None = None,
    episode_title: str | None = None,
    season_number: int | None = None,
    episode_number: int | None = None,
    view_offset_seconds: int | None = None,
    duration_seconds: int | None = None,
    progress_percent: float | None = None,
    store_progress: bool = False,
    provider_completed: bool | None = None,
    image: str | None = None,
    image_is_poster: bool = False,
    mapped_item: Item | None = None,
    allow_provider_reads: bool | None = None,
    checkin_token: str | None = None,
    ends_at_ts: int | None = None,
    event_ts: float | None = None,
    slot: str | None = None,
) -> None:
    """Update live playback cache state from a webhook event.

    All fields are pre-extracted by the caller (Plex / Jellyfin
    processor) so this function is source-agnostic.  Event types
    use the normalised ``media.*`` naming regardless of origin.

    ``progress_percent`` is for clients that cannot report seconds: it is
    turned into a position with the event's duration, else the title's runtime,
    and only used when the event carries no offset of its own.
    ``store_progress`` mirrors webhook positions into the durable store.
    ``provider_completed`` is an explicit completion value when the source
    provides one; ``None`` leaves completion inference source-agnostic.

    ``slot`` names the card a manual Check-in keeps for its media type, so
    check-ins of different types show side by side; real events leave it unset.

    ``checkin_token`` marks the card as a manual Check-in's (see
    ``app.checkin``); any later event for the title rebuilds the state without
    it, which is how a real scrobble takes the card over. ``ends_at_ts`` closes
    the card at an assumed end.

    ``event_ts`` is when the request arrived, not when it was processed. A
    queued play can otherwise overtake the scrobble that finished after it and
    leave the card (or progress row) showing an earlier state. It keeps its
    fraction of a second, stored on the card as ``event_ts``; the card's other
    timestamps stay whole seconds.
    """
    if playback_media_type not in (
        MediaTypes.MOVIE.value,
        MediaTypes.EPISODE.value,
        *SESSION_MEDIA_TYPES,
    ):
        return

    if not event_type:
        return

    source_event_type = event_type
    if event_type == "media.resume":
        event_type = "media.play"

    key = _cache_key(user_id, slot)
    existing_state = cache.get(key)
    now_ts = _now_ts()
    event_ts = _coerce_float(event_ts)
    effective_ts = int(event_ts) if event_ts is not None else now_ts
    out_of_order = bool(
        event_ts is not None
        and existing_state
        and _state_matches(
            existing_state,
            rating_key=rating_key,
            media_id=media_id,
            playback_media_type=playback_media_type,
            season_number=season_number,
            episode_number=episode_number,
        )
        # Cards written before ``event_ts`` was stored, or by a write with no
        # receipt time, only have the whole-second ``updated_at_ts``.
        and event_ts
        < max(
            _coerce_float(existing_state.get("event_ts"), 0),
            _coerce_int(existing_state.get("updated_at_ts"), 0),
        )
    )
    if out_of_order:
        logger.info(
            "Ignoring out-of-order playback event: event_ts=%s state_ts=%s",
            event_ts,
            existing_state.get("updated_at_ts"),
        )

    if event_type == "media.stop":
        if not out_of_order:
            _release_checkin_card(user_id, playback_media_type, media_id)
        if not out_of_order and (
            existing_state
            and (
                _state_matches(
                    existing_state,
                    rating_key=rating_key,
                    media_id=media_id,
                    playback_media_type=playback_media_type,
                    season_number=season_number,
                    episode_number=episode_number,
                )
                or not rating_key
            )
        ):
            # Grace period instead of immediate deletion — keeps the
            # card visible across auto-play transitions and brief gaps.
            stop_offset = view_offset_seconds
            if stop_offset is None:
                stop_offset = _offset_from_percent(
                    progress_percent,
                    duration_seconds=duration_seconds
                    or existing_state.get("duration_seconds"),
                    ref=existing_state,
                )
            if stop_offset is not None:
                existing_state["view_offset_seconds"] = max(0, stop_offset)
            if duration_seconds is not None:
                existing_state["duration_seconds"] = max(0, duration_seconds)
            existing_state["progress_percent"] = (
                progress_percent if stop_offset is None else None
            )
            existing_state["updated_at_ts"] = effective_ts
            if event_ts is not None:
                existing_state["event_ts"] = event_ts
            existing_state["pause_expires_at_ts"] = None
            existing_state["scrobble_expires_at_ts"] = None
            existing_state["status"] = PLAYBACK_STATUS_STOPPED
            existing_state["stop_expires_at_ts"] = (
                effective_ts + PLAYBACK_STOP_GRACE_SECONDS
            )
            set_user_playback_state(user_id, existing_state)
        if store_progress:
            stop_media_id, stop_season, stop_episode = _identifiers_from_state(
                existing_state,
                rating_key=rating_key,
                media_id=media_id,
                season_number=season_number,
                episode_number=episode_number,
            )
            _store_playback_progress(
                user_id,
                event_type=source_event_type,
                playback_media_type=playback_media_type,
                media_id=stop_media_id,
                source=source,
                season_number=stop_season,
                episode_number=stop_episode,
                view_offset_seconds=view_offset_seconds,
                duration_seconds=duration_seconds,
                item=mapped_item,
                provider_completed=provider_completed,
                event_at=event_ts,
            )
        return

    if event_type not in ("media.play", "media.pause", "media.scrobble"):
        return

    if out_of_order:
        if store_progress:
            store_media_id, store_season, store_episode = _identifiers_from_state(
                existing_state,
                rating_key=rating_key,
                media_id=media_id,
                season_number=season_number,
                episode_number=episode_number,
            )
            _store_playback_progress(
                user_id,
                event_type=source_event_type,
                playback_media_type=playback_media_type,
                media_id=store_media_id,
                source=source,
                season_number=store_season,
                episode_number=store_episode,
                view_offset_seconds=view_offset_seconds,
                duration_seconds=duration_seconds,
                item=mapped_item,
                provider_completed=provider_completed,
                event_at=event_ts,
            )
        return

    if not checkin_token:
        _release_checkin_card(user_id, playback_media_type, media_id)

    offset_seconds = view_offset_seconds
    dur_seconds = duration_seconds
    percent_unplaced = None

    if offset_seconds is None and progress_percent is not None:
        matches_existing = _state_matches(
            existing_state,
            rating_key=rating_key,
            media_id=media_id,
            playback_media_type=playback_media_type,
            season_number=season_number,
            episode_number=episode_number,
        )
        offset_seconds = _offset_from_percent(
            progress_percent,
            duration_seconds=duration_seconds
            or (existing_state.get("duration_seconds") if matches_existing else None),
            ref={
                "media_type": playback_media_type,
                "media_id": media_id,
                "source": source,
                "season_number": season_number,
                "episode_number": episode_number,
            },
        )
        if offset_seconds is None:
            percent_unplaced = progress_percent

    if _state_matches(
        existing_state,
        rating_key=rating_key,
        media_id=media_id,
        playback_media_type=playback_media_type,
        season_number=season_number,
        episode_number=episode_number,
    ):
        if offset_seconds is None:
            # **The estimate, not the raw stored offset.**
            #
            # Not every client reports a view offset on every event — some send
            # none at all. While playing that costs nothing, because
            # `_estimate_progress_seconds` adds wall-clock on read. But a pause
            # writes a new state, and storing the raw offset there discards the
            # position the server had just computed: a session that started at
            # zero and ran for two minutes was stored as zero the moment it was
            # paused, and every reader — the web card, the API, a client's Lock
            # Screen — showed 0:00 for something two minutes in.
            #
            # Taking the estimate keeps what playing had already established,
            # and is a no-op when the event does carry an offset, since this
            # branch only runs when it does not.
            offset_seconds = _estimate_progress_seconds(existing_state, effective_ts)
        if dur_seconds is None:
            dur_seconds = _coerce_int(
                existing_state.get("duration_seconds"),
                0,
            )

    started_at_ts = effective_ts
    if _state_matches(
        existing_state,
        rating_key=rating_key,
        media_id=media_id,
        playback_media_type=playback_media_type,
        season_number=season_number,
        episode_number=episode_number,
    ):
        existing_started_at_ts = _coerce_int(
            existing_state.get("started_at_ts"),
            None,
        )
        if existing_started_at_ts is not None and (
            existing_state.get("status") != PLAYBACK_STATUS_STOPPED
        ):
            started_at_ts = existing_started_at_ts

    is_paused = event_type == "media.pause"
    status = PLAYBACK_STATUS_PAUSED if is_paused else PLAYBACK_STATUS_PLAYING

    state = {
        "event_type": event_type,
        "media_type": playback_media_type,
        "media_id": str(media_id) if media_id is not None else None,
        "source": source,
        "rating_key": rating_key or None,
        "title": title,
        "series_title": series_title,
        "episode_title": episode_title,
        "season_number": season_number,
        "episode_number": episode_number,
        "view_offset_seconds": max(0, offset_seconds or 0),
        "duration_seconds": max(0, dur_seconds or 0),
        "progress_percent": percent_unplaced,
        "started_at_ts": started_at_ts,
        "status": status,
        "updated_at_ts": effective_ts,
        "event_ts": event_ts,
        "expires_at_ts": effective_ts + PLAYBACK_HARD_STALE_SECONDS,
        "pause_expires_at_ts": None,
        "scrobble_expires_at_ts": None,
    }
    if mapped_item is not None:
        state["mapped_item_id"] = mapped_item.pk

    if checkin_token:
        state["checkin_token"] = checkin_token
        state["scrobble_expires_at_ts"] = ends_at_ts

    if event_type == "media.pause":
        state["pause_expires_at_ts"] = effective_ts + PLAYBACK_PAUSE_STALE_SECONDS
    elif event_type == "media.scrobble":
        dur = dur_seconds or 0
        off = offset_seconds or 0
        if dur > 0:
            if view_offset_seconds is None:
                # Plex sends the scrobble itself without a view offset, and the
                # last one it did report can be far behind after a seek. The
                # event does say the server considers the title watched, so
                # take its threshold as the floor rather than trusting a stale
                # position. An offset the event actually carries is kept.
                off = max(off, int(dur * PLAYBACK_SCROBBLE_MIN_PROGRESS_RATIO))
                state["view_offset_seconds"] = off
            remaining = max(0, dur - off)
            state["scrobble_expires_at_ts"] = (
                effective_ts + remaining + PLAYBACK_SCROBBLE_BUFFER_SECONDS
            )
        else:
            state["scrobble_expires_at_ts"] = (
                effective_ts + PLAYBACK_SCROBBLE_FALLBACK_SECONDS
            )

    state["image_resolver_version"] = PLAYBACK_IMAGE_RESOLVER_VERSION

    if helpers.has_real_image(image):
        # A caller can supply artwork for identities the provider resolver cannot map.
        state["image"] = image
        state["image_source"] = "primary"
        state["image_explicit"] = True
        state["image_resolved_at_ts"] = now_ts
        if image_is_poster:
            state["image_poster_url"] = image
    elif _state_matches(
        existing_state,
        rating_key=rating_key,
        media_id=media_id,
        playback_media_type=playback_media_type,
        season_number=season_number,
        episode_number=episode_number,
    ) and (
        existing_state.get("image_resolver_version") == PLAYBACK_IMAGE_RESOLVER_VERSION
        and helpers.has_real_image(existing_state.get("image"))
        and existing_state.get("mapped_item_id") == state.get("mapped_item_id")
        and not (
            mapped_item
            and state["source"] == Sources.TMDB.value
            and existing_state["image"] == mapped_item.image
            and existing_state.get("image_source") != "fallback"
        )
    ):
        state["image"] = existing_state["image"]
        state["image_source"] = existing_state.get("image_source")
        if existing_state.get("image_explicit"):
            state["image_explicit"] = True
        if existing_state.get("image_poster_url"):
            state["image_poster_url"] = existing_state["image_poster_url"]
        state["image_resolved_at_ts"] = existing_state.get(
            "image_resolved_at_ts",
        )
    else:
        # Runs in the webhook Celery worker, so provider calls are
        # allowed here; the request path only ever reads the result.
        from app.providers.services import cached_provider_reads

        if allow_provider_reads is None:
            allow_provider_reads = (
                mapped_item is None or playback_media_type == MediaTypes.EPISODE.value
            )
        with cached_provider_reads(enabled=not allow_provider_reads):
            _attach_resolved_image(state)

    set_user_playback_state(user_id, state, slot)

    if not checkin_token:
        _learn_runtime(state, dur_seconds)

    if store_progress:
        store_media_id, store_season, store_episode = _identifiers_from_state(
            existing_state,
            rating_key=rating_key,
            media_id=media_id,
            season_number=season_number,
            episode_number=episode_number,
        )
        _store_playback_progress(
            user_id,
            event_type=source_event_type,
            playback_media_type=playback_media_type,
            media_id=store_media_id,
            source=source,
            season_number=store_season,
            episode_number=store_episode,
            view_offset_seconds=view_offset_seconds,
            duration_seconds=duration_seconds,
            item=mapped_item,
            provider_completed=provider_completed,
            event_at=event_ts,
        )


def apply_plex_event(
    *,
    user_id: int,
    payload: dict,
    playback_media_type: str | None,
    media_id: str | None = None,
    source: str = Sources.TMDB.value,
    mapped_item: Item | None = None,
    season_number: int | None = None,
    episode_number: int | None = None,
    store_progress: bool = True,
    provider_completed: bool | None = None,
    event_ts: float | None = None,
) -> None:
    """Plex-specific wrapper: extract fields and delegate."""
    event_type = payload.get("event")
    if not event_type:
        return

    metadata = payload.get("Metadata", {}) or {}
    raw_rk = metadata.get("ratingKey") or metadata.get("ratingkey") or ""

    payload_season, payload_episode = _extract_episode_numbers(payload)

    apply_playback_event(
        user_id=user_id,
        event_type=event_type,
        playback_media_type=playback_media_type,
        media_id=media_id,
        source=source,
        mapped_item=mapped_item,
        allow_provider_reads=(
            mapped_item is None or playback_media_type == MediaTypes.EPISODE.value
        ),
        rating_key=str(raw_rk).strip() or None,
        title=metadata.get("title"),
        series_title=metadata.get("grandparentTitle"),
        episode_title=(
            metadata.get("title")
            if playback_media_type == MediaTypes.EPISODE.value
            else None
        ),
        season_number=(season_number if season_number is not None else payload_season),
        episode_number=(
            episode_number if episode_number is not None else payload_episode
        ),
        view_offset_seconds=_extract_offset_seconds(payload),
        duration_seconds=_extract_duration_seconds(payload),
        store_progress=store_progress,
        provider_completed=provider_completed,
        event_ts=event_ts,
    )


def _estimate_progress_seconds(state: dict, now_ts: int) -> int:
    offset_seconds = max(0, _coerce_int(state.get("view_offset_seconds"), 0))
    duration_seconds = max(0, _coerce_int(state.get("duration_seconds"), 0))
    updated_at_ts = _coerce_int(state.get("updated_at_ts"), now_ts)
    status = state.get("status")

    estimated = offset_seconds
    if status == PLAYBACK_STATUS_PLAYING:
        estimated += max(0, now_ts - updated_at_ts)

    if duration_seconds:
        estimated = min(estimated, duration_seconds)
    return max(0, estimated)


def get_user_playback_state(
    user_id: int,
    now=None,
    slot: str | None = None,
    *,
    include_saving: bool = False,
) -> dict | None:
    """Return active playback state if it is still valid."""
    state = cache.get(_cache_key(user_id, slot))
    if not state:
        return None

    now_ts = _now_ts(now)
    # Ahead of every expiry: a finished film is past its estimated end exactly
    # when its stop is waiting in the queue.
    if include_saving and slot is None and _is_saving(user_id, state):
        saving = {**state, "status": PLAYBACK_STATUS_SAVING}
        saving["estimated_progress_seconds"] = _estimate_progress_seconds(
            state, now_ts
        )
        return saving
    expires_at_ts = _coerce_int(state.get("expires_at_ts"), 0)
    if expires_at_ts and now_ts >= expires_at_ts:
        clear_user_playback_state(user_id, slot)
        return None

    if state.get("status") == PLAYBACK_STATUS_PAUSED:
        pause_expires_at_ts = _coerce_int(state.get("pause_expires_at_ts"), 0)
        if pause_expires_at_ts and now_ts >= pause_expires_at_ts:
            clear_user_playback_state(user_id, slot)
            return None

    if state.get("status") == PLAYBACK_STATUS_STOPPED:
        stop_expires_at_ts = _coerce_int(state.get("stop_expires_at_ts"), 0)
        if stop_expires_at_ts and now_ts >= stop_expires_at_ts:
            clear_user_playback_state(user_id, slot)
            return None

    scrobble_expires_at_ts = _coerce_int(state.get("scrobble_expires_at_ts"), 0)
    if scrobble_expires_at_ts and now_ts >= scrobble_expires_at_ts:
        clear_user_playback_state(user_id, slot)
        return None

    if (
        state.get("status") == PLAYBACK_STATUS_PLAYING
        and state.get("event_type") == "media.play"
        and not state.get("checkin_token")
    ):
        duration = _coerce_int(state.get("duration_seconds"), 0)
        offset = max(0, _coerce_int(state.get("view_offset_seconds"), 0))
        updated_at = _coerce_int(state.get("updated_at_ts"), 0)
        if duration > 0 and updated_at > 0:
            estimated_end = updated_at + max(0, duration - offset)
            if now_ts >= estimated_end + PLAYBACK_END_BUFFER_SECONDS:
                # Keep the last event available for ordering and a late stop.
                return None

    state_copy = dict(state)
    state_copy["estimated_progress_seconds"] = _estimate_progress_seconds(
        state_copy,
        now_ts,
    )
    return state_copy


def _format_clock(total_seconds: int) -> str:
    """Return clock text for a playback position; missing or negative is "0:00"."""
    return helpers.seconds_to_clock(max(0, int(total_seconds or 0)))


def _learn_runtime(state: dict, duration_seconds: int | None) -> None:
    """Fill an unknown runtime from the duration the media server reported.

    Only items marked unknown (999998/999999) are touched, so a runtime from a
    provider is never overwritten by a server's file length.
    """
    minutes = (_coerce_int(duration_seconds, 0) or 0) // 60
    if minutes < 1 or usable_runtime_minutes(minutes) is None:
        return
    if state.get("media_type") not in (
        MediaTypes.MOVIE.value,
        MediaTypes.EPISODE.value,
    ):
        return
    item = _resolve_state_item(state)
    if item is None or item.runtime_minutes not in EXCLUDED_RUNTIME_SENTINELS:
        return
    Item.objects.filter(
        pk=item.pk,
        runtime_minutes__in=EXCLUDED_RUNTIME_SENTINELS,
    ).update(runtime_minutes=minutes)


def _resolve_state_item(state: dict):
    """Look up a DB Item matching the playback state."""
    items = Item.objects.select_related("floppy_identity")
    if mapped_item_id := state.get("mapped_item_id"):
        return items.filter(pk=mapped_item_id).first()

    media_id = str(state.get("media_id") or "").strip()
    if not media_id:
        return None

    source = state.get("source") or Sources.TMDB.value
    playback_media_type = state.get("media_type")

    if playback_media_type == MediaTypes.MOVIE.value:
        return items.filter(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.MOVIE.value,
        ).first()

    if playback_media_type == MediaTypes.EPISODE.value:
        season_number = _coerce_int(state.get("season_number"))
        episode_number = _coerce_int(state.get("episode_number"))

        if season_number is None or episode_number is None:
            return None

        return items.filter(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.EPISODE.value,
            season_number=season_number,
            episode_number=episode_number,
        ).first()

    if playback_media_type in SESSION_MEDIA_TYPES:
        return items.filter(
            media_id=media_id,
            source=source,
            media_type=playback_media_type,
        ).first()

    return None


def _slugify_title(title: str, media_id: str | None = None) -> str:
    """Slugify a title, matching the template ``slug`` filter behaviour."""
    from urllib.parse import quote

    from unidecode import unidecode

    cleaned = slugify(title)
    if not cleaned:
        cleaned = slugify(quote(unidecode(title), safe=""))
    if not cleaned:
        fallback = str(media_id) if media_id else "item"
        cleaned = slugify(fallback) or "item"
    return cleaned


def _app_path(path: str = "") -> str:
    """Return the absolute path to an app page, exactly as ``reverse()`` would.

    Built by hand because the outgoing playback webhook renders this card in a
    Celery worker, whose ROOT_URLCONF (``config.celery_urls``) is deliberately
    empty, so every ``reverse()`` there raises NoReverseMatch. Pointing
    ``reverse()`` at ``config.urls`` instead is no way out: resolving it
    imports allauth, which workers leave out of INSTALLED_APPS — the same
    constraint ``audiobookshelf_cover.build_cover_proxy_url`` works around.
    Callers pass the route from ``app/urls.py`` (``home``, ``media_details``,
    ``season_details``, ``floppy_identity_detail``); tests hold them to it.

    A worker also never handles a request, so the script prefix stays at its
    "/" default and never picks up a BASE_URL subpath. Apply it by hand only
    while that default is in effect, so a request with the real prefix already
    set is not double-prefixed. Quoting matches ``reverse()`` byte for byte.
    """
    prefix = get_script_prefix()
    if prefix == "/" and settings.FORCE_SCRIPT_NAME:
        prefix = settings.FORCE_SCRIPT_NAME.rstrip("/") + "/"
    return escape_leading_slashes(
        quote(prefix + path, safe=RFC3986_SUBDELIMS + "/~:@"),
    )


def _build_details_url(state: dict, library_media_type: str | None = None) -> str:
    """Build a URL to the media details page for the playing item."""
    media_id = state.get("media_id")
    source = state.get("source") or Sources.TMDB.value
    playback_media_type = state.get("media_type")
    if not media_id:
        return _app_path()

    title = (state.get("series_title") or state.get("title") or "").strip()
    slug_title = _slugify_title(title, media_id)

    if playback_media_type == MediaTypes.EPISODE.value:
        if library_media_type == MediaTypes.ANIME.value:
            return _app_path(
                f"details/{source}/{MediaTypes.ANIME.value}/{media_id}/{slug_title}",
            )
        season_number = _coerce_int(state.get("season_number"))
        if season_number is not None:
            return _app_path(
                f"details/{source}/{MediaTypes.TV.value}/{media_id}/{slug_title}"
                f"/season/{season_number}",
            )
        # No season number — fall back to TV show details
        return _app_path(
            f"details/{source}/{MediaTypes.TV.value}/{media_id}/{slug_title}",
        )

    media_type = playback_media_type or MediaTypes.MOVIE.value
    return _app_path(f"details/{source}/{media_type}/{media_id}/{slug_title}")


def _resolve_card_title(state, state_item):
    """Resolve the main display title from playback state."""
    media_type = state.get("media_type")
    if media_type == MediaTypes.EPISODE.value:
        title = (state.get("series_title") or "").strip()
    else:
        title = (state.get("title") or "").strip()
    if not title and state_item:
        title = state_item.title
    return title or "Now Playing"


def _resolve_card_subtitle(state, title):
    """Resolve the subtitle line (episode code + title) for episodes."""
    if state.get("media_type") != MediaTypes.EPISODE.value:
        return None, None
    season_number = _coerce_int(state.get("season_number"))
    episode_number = _coerce_int(state.get("episode_number"))
    episode_code = None
    if season_number is not None and episode_number is not None:
        episode_code = f"S{season_number:02d}E{episode_number:02d}"
    elif episode_number is not None:
        # Flat MAL anime cours have no season; show the cour-relative number.
        episode_code = f"E{episode_number:02d}"
    episode_title = (state.get("episode_title") or "").strip()
    if episode_code and episode_title and episode_title != title:
        return episode_code, f"{episode_code} • {episode_title}"
    if episode_code:
        return episode_code, episode_code
    if episode_title and episode_title != title:
        return None, episode_title
    return episode_code, None


def _resolve_progress(state, state_item):
    """Compute duration, progress, display string, and percent."""
    duration = max(0, _coerce_int(state.get("duration_seconds"), 0))
    # A card cached before the sentinel runtime was excluded still carries it.
    if duration in {m * 60 for m in EXCLUDED_RUNTIME_SENTINELS}:
        duration = 0
    runtime_minutes = usable_runtime_minutes(
        state_item.runtime_minutes if state_item else None,
    )
    if (
        not duration
        and runtime_minutes
        and state.get("media_type") not in SESSION_MEDIA_TYPES
    ):
        duration = runtime_minutes * 60
    progress = max(
        0,
        _coerce_int(
            state.get("estimated_progress_seconds"),
            0,
        ),
    )
    if duration:
        progress = min(progress, duration)
    if duration:
        display = f"{_format_clock(progress)} / {_format_clock(duration)}"
        percent = round((progress / duration) * 100, 2)
    else:
        reported = state.get("progress_percent")
        if reported is None:
            display = _format_clock(progress)
            percent = 0
        else:
            # A client that reports only a percentage, for a title whose
            # length Floppy does not know: show what it told us.
            percent = round(float(reported), 2)
            display = f"{round(percent)}%"
    return duration, progress, display, percent


def _resolve_show_media_id(state, state_item, source):
    """Resolve the TV show-level TMDB ID for backdrop fallback."""
    state_media_id = str(state.get("media_id") or "").strip()

    if state_item:
        return str(state_item.media_id or "").strip()

    # state_item is None — try finding the TV show by series_title.
    series_title = (state.get("series_title") or "").strip()
    if series_title:
        tv_item = Item.objects.filter(
            title=series_title,
            source=source,
            media_type=MediaTypes.TV.value,
        ).first()
        if tv_item:
            return str(tv_item.media_id or "").strip()

    return state_media_id


def _resolve_tvdb_show_id(state, state_item):
    """Resolve a TVDB series to one stored TMDB series cross-reference."""
    media_id = state_item.media_id if state_item else state.get("media_id")
    tvdb_series_id = str(media_id or "").strip()
    if not tvdb_series_id:
        return ""

    show_item = Item.objects.filter(
        media_id=tvdb_series_id,
        source=Sources.TVDB.value,
        media_type=MediaTypes.TV.value,
    ).first()
    if show_item is not None:
        tmdb_id = (show_item.provider_external_ids or {}).get("tmdb_id")
        if tmdb_id:
            return str(tmdb_id)
    if state_item:
        tmdb_id = (state_item.provider_external_ids or {}).get("tmdb_id")
        if tmdb_id:
            return str(tmdb_id)

    external_id_filter = Q(provider_external_ids__tvdb_id=tvdb_series_id)
    if tvdb_series_id.isdecimal():
        external_id_filter |= Q(
            provider_external_ids__tvdb_id=int(tvdb_series_id),
        )
    candidates = set(
        Item.objects.filter(
            external_id_filter,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
        )
        .values_list("media_id", flat=True)
        .distinct()[:2]
    )
    candidates.update(
        ItemProviderLink.objects.filter(
            provider=Sources.TVDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id=tvdb_series_id,
            item__source=Sources.TMDB.value,
            item__media_type=MediaTypes.TV.value,
        )
        .values_list("item__media_id", flat=True)
        .distinct()[:2]
    )
    if len(candidates) == 1:
        return str(candidates.pop())
    return ""


def _fetch_episode_still(show_id, season_number, episode_number):
    """Fetch episode artwork from TMDB episode API.

    Results (including failures) are cached so repeated resolution
    attempts never hammer the provider.
    """
    cache_key = (
        f"{EPISODE_STILL_CACHE_PREFIX}:{show_id}:{season_number}:{episode_number}"
    )
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    from app.providers import services, tmdb

    result = (None, "none")
    try:
        ep_data = tmdb.episode(show_id, season_number, episode_number)
        image = ep_data.get("image")
        if helpers.has_real_image(image):
            result = (image, ep_data.get("image_source") or "primary")
    except services.ProviderCacheMissError:
        return result
    except Exception:  # noqa: S110
        pass

    ttl = EPISODE_STILL_SUCCESS_SECONDS if result[0] else EPISODE_STILL_FAILURE_SECONDS
    cache.set(cache_key, result, ttl)
    return result


def _fetch_tmdb_season_backdrop(show_id, season_number):
    """Return TMDB season artwork shared by all episodes in that season.

    The season carousel payload is cached by TMDB itself; this small result
    cache also keeps repeated playback events from repeating the lookup.
    """
    cache_key = f"{SEASON_BACKDROP_CACHE_PREFIX}:{show_id}:{season_number}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    from app.providers import services, tmdb

    result = (None, "none")
    try:
        data = tmdb.carousel_media(
            MediaTypes.SEASON.value,
            show_id,
            season_number=season_number,
        )
        backdrop_path = data.get("backdrop_path") or next(
            (
                photo["file_path"]
                for photo in data.get("photos") or []
                if photo.get("file_path")
            ),
            None,
        )
        if backdrop_path:
            image = tmdb.get_carousel_image_url(backdrop_path, size="w1280")
            if helpers.has_real_image(image):
                result = (image, "primary")
    except services.ProviderCacheMissError:
        return result
    except Exception:  # noqa: S110
        pass

    ttl = (
        SEASON_BACKDROP_SUCCESS_SECONDS
        if result[0]
        else SEASON_BACKDROP_FAILURE_SECONDS
    )
    cache.set(cache_key, result, ttl)
    return result


def _attach_resolved_image(state: dict) -> None:
    """Resolve artwork for a playback state and store it on the dict.

    May call metadata providers — only invoke from Celery workers,
    never from the HTTP request path.
    """
    try:
        state_item = _resolve_state_item(state)
        image, image_source = _resolve_landscape_image(state, state_item)
    except Exception:
        logger.debug("Live playback image resolution failed", exc_info=True)
        return
    if helpers.has_real_image(image):
        state.pop("image_explicit", None)
        state["image"] = image
        state["image_source"] = image_source
        state["image_resolved_at_ts"] = _now_ts()
        state["image_resolver_version"] = PLAYBACK_IMAGE_RESOLVER_VERSION


def resolve_state_image(user_id: int, slot: str | None = None) -> None:
    """Resolve and persist artwork for the cached playback state."""
    state = cache.get(_cache_key(user_id, slot))
    if not state:
        return
    original = state.copy()
    backdrop = _cached_playback_backdrop(state, _resolve_state_item(state))
    if backdrop and backdrop == state.get("image"):
        return
    from app.providers.services import cached_provider_reads

    # An episode with no art yet must run the resolver to find its still.
    if backdrop and (
        state.get("media_type") != MediaTypes.EPISODE.value
        or helpers.has_real_image(state.get("image"))
    ):
        state.pop("image_explicit", None)
        state.update(image=backdrop, image_source="primary", image_resolved_at_ts=_now_ts())
    else:
        allow_provider_reads = (
            state.get("mapped_item_id") is None
            or state.get("media_type") == MediaTypes.EPISODE.value
        )
        with cached_provider_reads(enabled=not allow_provider_reads):
            _attach_resolved_image(state)
        if allow_provider_reads and not _cached_playback_backdrop(
            state, _resolve_state_item(state)
        ):
            # Warm through the shared backdrop cache on the worker. Publishing
            # the new image also refreshes registered system surfaces.
            item = _resolve_state_item(state) or state
            if backdrop := backdrops.resolve_backdrop(item):
                state.pop("image_explicit", None)
                state.update(image=backdrop, image_source="primary", image_resolved_at_ts=_now_ts())
    # A later playback event may have replaced the session while artwork loaded.
    if (
        state.get("image") != original.get("image")
        and helpers.has_real_image(state.get("image"))
        and cache.get(_cache_key(user_id, slot)) == original
    ):
        set_user_playback_state(user_id, state, slot)


def _stored_episode_image_is_inherited(state_item):
    """Return whether stored episode art matches season/show fallback art."""
    if not state_item or not helpers.has_real_image(getattr(state_item, "image", None)):
        return False

    shared_filters = {
        "media_id": state_item.media_id,
        "source": state_item.source,
    }
    show_image = (
        Item.objects.filter(
            **shared_filters,
            media_type=MediaTypes.TV.value,
        )
        .values_list("image", flat=True)
        .first()
    )
    season_image = (
        Item.objects.filter(
            **shared_filters,
            media_type=MediaTypes.SEASON.value,
            season_number=state_item.season_number,
        )
        .values_list("image", flat=True)
        .first()
    )

    return any(
        helpers.has_real_image(parent_image) and state_item.image == parent_image
        for parent_image in (season_image, show_image)
    )


def _stored_episode_parent_image(state, state_item):
    """Return stored season or show artwork for an episode without a still."""
    if state_item:
        media_id = state_item.media_id
        source = state_item.source
        season_number = state_item.season_number
    else:
        media_id = state.get("media_id")
        source = state.get("source") or Sources.TMDB.value
        season_number = _coerce_int(state.get("season_number"))

    media_id = str(media_id or "").strip()
    if not media_id:
        return None

    shared_filters = {"media_id": media_id, "source": source}
    season_image = None
    if season_number is not None:
        season_image = (
            Item.objects.filter(
                **shared_filters,
                media_type=MediaTypes.SEASON.value,
                season_number=season_number,
            )
            .values_list("image", flat=True)
            .first()
        )
    show_image = (
        Item.objects.filter(
            **shared_filters,
            media_type=MediaTypes.TV.value,
        )
        .values_list("image", flat=True)
        .first()
    )
    return helpers.first_real_image(season_image, show_image, default=None)


def _tmdb_show_poster(show_id):
    """Return stored or provider artwork for a resolved TMDB series."""
    if not show_id:
        return None
    stored = (
        Item.objects.filter(
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            media_id=str(show_id),
        )
        .values_list("image", flat=True)
        .order_by("id")
        .first()
    )
    if helpers.has_real_image(stored):
        return stored
    try:
        from app.providers import tmdb

        poster = tmdb.tv(show_id).get("image")
    except Exception:
        logger.debug("TMDB show poster lookup failed", exc_info=True)
        return None
    return poster if helpers.has_real_image(poster) else None


def _cached_playback_backdrop(state, state_item, fields=None):
    """Select landscape artwork for every Now Playing surface without network reads."""
    fields = fields or {}
    backdrop = fields.get("backdrop", {})
    if backdrop.get("origin") == "manual":
        # An empty manual value deliberately hides the backdrop.
        return backdrop.get("value") or None

    image = state.get("image")
    stored_image = getattr(state_item, "image", None)
    episode = state.get("media_type") == MediaTypes.EPISODE.value
    episode_still = bool(
        episode and state_item and state_item.media_type == MediaTypes.EPISODE.value
        and helpers.has_real_image(stored_image) and not _stored_episode_image_is_inherited(state_item)
    )
    if (
        state.get("image_explicit")
        and helpers.has_real_image(image)
        and image != state.get("image_poster_url")
        and (image != stored_image or episode_still)
    ):
        return image

    if episode:
        thumbnail = fields.get("episode_thumbnail", {})
        if thumbnail.get("origin") in {"manual", "provider"} and helpers.has_real_image(thumbnail.get("value")):
            return thumbnail["value"]
        # TVDB prefers season and show backdrops to the stored still.
        if (
            episode_still
            and thumbnail.get("origin") != "manual"
            and state.get("source") != Sources.TVDB.value
        ):
            return stored_image
        if (state.get("source") or Sources.TMDB.value) == Sources.TMDB.value and thumbnail.get("origin") != "manual":
            show_id = _resolve_show_media_id(state, state_item, Sources.TMDB.value)
            season = _coerce_int(state.get("season_number"))
            number = _coerce_int(state.get("episode_number"))
            if show_id and season is not None and number is not None:
                still = cache.get(f"{EPISODE_STILL_CACHE_PREFIX}:{show_id}:{season}:{number}")
                if still and helpers.has_real_image(still[0]):
                    return still[0]

    if helpers.has_real_image(backdrop.get("value")):
        return backdrop["value"]

    # An episode's resolved still or season art outranks generic show artwork.
    if (
        episode
        and helpers.has_real_image(image)
        and image not in {state.get("image_poster_url"), stored_image}
    ):
        return image

    source = state_item.source if state_item else state.get("source") or Sources.TMDB.value
    media_type = state_item.media_type if state_item else state.get("media_type")
    media_id = state_item.media_id if state_item else state.get("media_id")
    # Imported here: carousel reaches the providers package, which imports this module.
    from app import carousel

    if media_id and carousel.carousel_supported(media_type, source):
        try:
            gallery = carousel.resolve_carousel_media(
                media_type, source, media_id, season_number=state.get("season_number"), cached_only=True,
            )
            if gallery:
                hero = (gallery.get("hero") or {}).get("url") or (gallery.get("overview") or {}).get("url")
                if helpers.has_real_image(hero):
                    return hero
        except Exception:
            logger.debug("Unable to read cached playback gallery", exc_info=True)

    if source == Sources.IGDB.value and media_type == MediaTypes.GAME.value:
        from app.game_artwork import peek

        artwork = peek(media_id) if media_id else None
        if artwork and artwork["backdrop"]:
            return artwork["backdrop"].url

    cached = backdrops.cached_backdrop(state_item or {
        "source": source, "media_type": media_type, "media_id": media_id,
    })
    if cached:
        return cached

    # Older cached states can contain resolved landscape art without an explicit marker.
    # A stored item image is usually a portrait poster, except for episode stills.
    if (
        helpers.has_real_image(image)
        and image != state.get("image_poster_url")
        and (image != stored_image or episode_still)
    ):
        return image
    return None


def _poster(state, image, image_source):
    """Return poster fallback art, noting it so system surfaces can exclude it."""
    state["image_poster_url"] = image
    return image, image_source


def _resolve_landscape_image(state, state_item):
    """Resolve a landscape image for the playback card.

    TMDB episodes prefer the episode still (the same image shown on the
    media-details page) over the show backdrop. TVDB episodes use the season or
    show backdrop from their TMDB cross-reference, then stored artwork.
    Movies use the TMDB movie backdrop.
    """
    media_type = state.get("media_type")
    # Episodes resolve in their own order below: any cached show backdrop would
    # otherwise win before the still or season art has been fetched.
    if media_type != MediaTypes.EPISODE.value:
        cached = _cached_playback_backdrop(state, state_item)
        if cached:
            return cached, "primary"

    source = state.get("source") or Sources.TMDB.value

    if media_type == MediaTypes.EPISODE.value and source == Sources.TMDB.value:
        show_id = _resolve_show_media_id(state, state_item, source)

        # 1. Episode Item already in DB → use its stored still unless it is
        # inherited show/season poster art.
        if (
            state_item
            and helpers.has_real_image(state_item.image)
            and not _stored_episode_image_is_inherited(state_item)
        ):
            return state_item.image, "primary"

        # 2. Fetch the episode still from TMDB episode API
        season = _coerce_int(state.get("season_number"))
        episode = _coerce_int(state.get("episode_number"))
        if show_id and season is not None and episode is not None:
            still, image_source = _fetch_episode_still(show_id, season, episode)
            if still:
                return still, image_source

        # 3. Fall back to TV show backdrop
        backdrop = helpers.get_tmdb_backdrop_image(MediaTypes.TV.value, show_id)
        if backdrop:
            return backdrop, "fallback"
        if state.get("mapped_item_id") and state_item and helpers.has_real_image(state_item.image):
            return _poster(state, state_item.image, "fallback")
        # A poster beats an empty card when there is no still or backdrop.
        poster = _tmdb_show_poster(show_id)
        if poster:
            return _poster(state, poster, "fallback")
        return settings.IMG_NONE, "none"

    if media_type == MediaTypes.EPISODE.value and source == Sources.TVDB.value:
        show_id = _resolve_tvdb_show_id(state, state_item)
        season = _coerce_int(state.get("season_number"))
        if show_id and season is not None:
            backdrop, image_source = _fetch_tmdb_season_backdrop(show_id, season)
            if backdrop:
                return backdrop, image_source
        if show_id:
            backdrop = helpers.get_tmdb_backdrop_image(MediaTypes.TV.value, show_id)
            if backdrop:
                return backdrop, "fallback"
        parent_image = _stored_episode_parent_image(state, state_item)
        if parent_image:
            return _poster(state, parent_image, "fallback")
        if (
            state_item
            and helpers.has_real_image(state_item.image)
            and not _stored_episode_image_is_inherited(state_item)
        ):
            return state_item.image, "primary"
        if state.get("mapped_item_id") and state_item and helpers.has_real_image(state_item.image):
            return _poster(state, state_item.image, "fallback")
        poster = _tmdb_show_poster(show_id)
        if poster:
            return _poster(state, poster, "fallback")
        return settings.IMG_NONE, "none"

    # ── Movie / other: use backdrop ────────────────────────────
    media_id = str(state.get("media_id") or "").strip()
    if media_id and source == Sources.TMDB.value:
        lookup_type = media_type
        if media_type in (
            MediaTypes.EPISODE.value,
            MediaTypes.SEASON.value,
        ):
            lookup_type = MediaTypes.TV.value

        backdrop = helpers.get_tmdb_backdrop_image(lookup_type, media_id)
        if backdrop:
            return backdrop, "primary"

    if state_item and helpers.has_real_image(getattr(state_item, "image", None)):
        return _poster(
            state,
            state_item.image,
            "fallback" if state.get("mapped_item_id") else "primary",
        )

    if media_type == MediaTypes.EPISODE.value:
        parent_image = _stored_episode_parent_image(state, state_item)
        if parent_image:
            return _poster(state, parent_image, "fallback")

    return settings.IMG_NONE, "none"


def active_slots(
    user_id: int, *, include_saving: bool = False
) -> list[str | None]:
    """Return the cards showing now: the real playback first (``None``), then check-ins.

    Check-ins are ordered by when they started, oldest first.
    """
    slots: list[str | None] = []
    if get_user_playback_state(user_id, include_saving=include_saving):
        slots.append(None)
    running = []
    for slot in CHECKIN_SLOTS:
        state = get_user_playback_state(user_id, slot=slot)
        if state:
            running.append(
                (_coerce_int(state.get("started_at_ts"), 0), CHECKIN_SLOTS.index(slot), slot),
            )
    slots.extend(slot for *_, slot in sorted(running))
    return slots


def build_home_playback_cards(user) -> list[dict]:
    """Build the template context for every live playback card on Home."""
    cards = []
    for slot in active_slots(user.id, include_saving=True):
        card = build_home_playback_card(user, slot=slot, include_saving=True)
        if card:
            cards.append(card)
    return cards


def build_home_playback_card(
    user, slot: str | None = None, *, include_saving: bool = False
) -> dict | None:
    """Build template context for one home-page live playback card."""
    state = get_user_playback_state(
        user.id, slot=slot, include_saving=include_saving
    )
    if not state:
        return None

    from app import checkin
    from app.services import metadata_fields
    from app.services.floppy_identity import identity_for_item

    control = checkin.card_control(user.id, state)
    state_item = _resolve_state_item(state)
    title = _resolve_card_title(state, state_item)
    episode_code, subtitle = _resolve_card_subtitle(state, title)
    duration_seconds, _, progress_display, progress_percent = _resolve_progress(
        state, state_item
    )

    # Both Home and system surfaces use this landscape selection. Home can
    # additionally display a poster while a backdrop is unavailable.
    selection = (
        metadata_fields.select_metadata_fields(state_item, user)
        if state_item and identity_for_item(state_item) else None
    )
    fields = selection["field_selection"] if selection else {}
    backdrop = _cached_playback_backdrop(state, state_item, fields)
    image = backdrop
    image_source = state.get("image_source") or "primary"
    if backdrop and backdrop != state.get("image"):
        image_source = "primary"
    if not image:
        cached_image = state.get("image")
        if (
            helpers.has_real_image(cached_image)
            and cached_image == state.get("image_poster_url")
        ):
            image = cached_image
        elif state_item and helpers.has_real_image(
            getattr(state_item, "image", None),
        ):
            image, image_source = state_item.image, "primary"
        else:
            parent_image = (
                _stored_episode_parent_image(state, state_item)
                if state.get("media_type") == MediaTypes.EPISODE.value
                else None
            )
            if parent_image:
                image, image_source = parent_image, "fallback"
            else:
                image, image_source = settings.IMG_NONE, "pending"
    if (
        not backdrop
        and fields.get("backdrop", {}).get("origin") != "manual"
        and (
            not helpers.has_real_image(state.get("image"))
            or backdrops.backdrop_cache_key(state_item or state)
        )
    ):
        guard_key = f"{IMAGE_RESOLVE_GUARD_PREFIX}:{user.id}:{slot or ''}"
        if cache.add(guard_key, True, IMAGE_RESOLVE_GUARD_SECONDS):
            from app.tasks_interactive import resolve_playback_image

            resolve_playback_image.delay(user.id, slot)

    status = state.get("status") or PLAYBACK_STATUS_PLAYING

    episode_title = (state.get("episode_title") or "").strip() or None

    library_media_type = None
    if state.get("media_type") == MediaTypes.EPISODE.value and getattr(
        user, "anime_enabled", False
    ):
        _ep_media_id = state.get("media_id")
        _ep_source = state.get("source") or Sources.TMDB.value
        if _ep_source == Sources.MAL.value:
            # A MAL-sourced episode card is a flat anime cour by construction
            # (see GenericScrobbleProcessor.resolve_anime_live_identity).
            library_media_type = MediaTypes.ANIME.value
        elif _ep_media_id:
            tv_item = (
                Item.objects.filter(
                    media_id=_ep_media_id,
                    source=_ep_source,
                    media_type=MediaTypes.TV.value,
                )
                .values("library_media_type", "genres")
                .first()
            )
            if tv_item and (
                tv_item["library_media_type"] == MediaTypes.ANIME.value
                or genre_list_has_name(tv_item["genres"], ANIME_SUPPLEMENT_GENRE)
            ):
                library_media_type = MediaTypes.ANIME.value

    identity = identity_for_item(state_item)
    return {
        "floppy_reference": (
            {"floppy_id": str(identity.pk), "floppy_kind": identity.kind} if identity else {}
        ),
        "checkin_control": control,
        "title": title,
        "subtitle": subtitle,
        "episode_code": episode_code,
        "episode_title": episode_title,
        "image": image,
        "backdrop": backdrop,
        "image_source": image_source,
        "status": status,
        "status_label": (
            "Paused"
            if status in (PLAYBACK_STATUS_PAUSED, PLAYBACK_STATUS_STOPPED)
            else "Playing"
        ),
        "details_url": (
            _app_path(f"floppy/{identity.kind}/{identity.pk}/")
            if identity
            else _build_details_url(state, library_media_type=library_media_type)
        ),
        "progress_display": progress_display,
        "progress_percent": progress_percent,
        "offset_seconds": max(0, _coerce_int(state.get("view_offset_seconds"), 0)),
        "duration_seconds": duration_seconds,
        "updated_at_ts": _coerce_int(state.get("updated_at_ts"), _now_ts()),
    }
