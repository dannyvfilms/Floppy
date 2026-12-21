"""Check-in for types with no runtime to assume: a session you end with Stop.

Games, board games, books, comics, manga and videos have no end the app can
assume, so a check-in is a session. It puts a Now Playing card on Home that
shows elapsed time, and what Stop saves depends on the type:

- A game saves a new In Progress entry at the start (each play session is its
  own entry); Stop adds the elapsed minutes and the end time.
- A board game records a session or increments its latest entry at Stop,
  according to the user's game logging preference.
- A book, comic or manga moves its current entry to In Progress (a completed or
  dropped book or comic starts a new entry; manga reuses its entry) and Stop fills in the end
  time, and adds the elapsed minutes to its reading time (an audiobook's progress
  already is its time). Pages and chapters are yours to enter, so the page then
  opens the edit dialog.
- A video with a length is assumed watched to the end; Stop saves how far it got.

A session left running ends after four hours (or at the video's length). Its
entry stays as saved, with no made-up hours.

This keeps its own cache record, apart from ``app.checkin``'s.
"""

import logging
import math
import uuid

from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext

from app import helpers, live_playback
from app.checkin import SETTLE_DELAY_SECONDS, SOURCE_LABEL, CheckInError
from app.models import (
    BoardGame,
    Book,
    Comic,
    Game,
    Item,
    Manga,
    MediaTypes,
    Status,
    Video,
)

logger = logging.getLogger(__name__)

PHASE_IDLE = "idle"
PHASE_SESSION = "session"
PHASE_PAUSED = "paused"

SESSION_TIMEOUT_SECONDS = 4 * 60 * 60
MODELS = {
    MediaTypes.GAME.value: Game,
    MediaTypes.BOARDGAME.value: BoardGame,
    MediaTypes.BOOK.value: Book,
    MediaTypes.COMIC.value: Comic,
    MediaTypes.MANGA.value: Manga,
    MediaTypes.VIDEO.value: Video,
}
# Stop on these hands over to the edit dialog, because only the user knows the pages.
READING = (MediaTypes.BOOK.value, MediaTypes.COMIC.value, MediaTypes.MANGA.value)


def supports(media_type):
    """Return whether this media type is checked in as a session."""
    return media_type in MODELS


def _key(user_id, media_type):
    return f"checkin_session_v3:{user_id}:{media_type}"


def _now_ts():
    return int(timezone.now().timestamp())


def _now_to_minute():
    return timezone.now().replace(second=0, microsecond=0)


def _record(user_id, media_type):
    return cache.get(_key(user_id, media_type))


def _item(user, source, media_type, media_id):
    item = Item.objects.filter(
        media_id=str(media_id),
        source=source,
        media_type=media_type,
    ).first()
    if (
        item is None
        or not MODELS[media_type].objects.filter(item=item, user=user).exists()
    ):
        msg = "Track this before checking in."
        raise CheckInError(msg)
    return item


def _active_record(user, source, media_type, media_id):
    record = _record(user.id, media_type)
    if (
        record is None
        or record["media_id"] != str(media_id)
        or record["source"] != source
    ):
        msg = "No check-in is running here."
        raise CheckInError(msg)
    return record


def _owns_card(user_id, record):
    card = live_playback.peek_user_playback_state(user_id, record["media_type"])
    return card is None or card.get("checkin_token") == record["token"]


def _end(user_id, record):
    """Forget the session and take its card off Home if it is still ours."""
    owned = _owns_card(user_id, record)
    if owned:
        live_playback.clear_user_playback_state(user_id, record["media_type"])
    cache.delete(_key(user_id, record["media_type"]))
    return owned


def _begin_game(user, item):
    row = Game.objects.create(
        item=item,
        user=user,
        status=Status.IN_PROGRESS.value,
        start_date=_now_to_minute(),
        entry_source=SOURCE_LABEL,
    )
    return {"row_id": row.id, "created": True, "previous": None}


def _begin_reading(user, item, media_type):
    """Move the current entry to In Progress, or start a re-read of a finished one.

    Completed and Dropped reads are history, so they stay as they are.
    """
    model = MODELS[media_type]
    latest = max(
        model.objects.filter(item=item, user=user).select_related("item"),
        key=helpers.current_entry_key,
    )
    finished = latest.status in (Status.COMPLETED.value, Status.DROPPED.value)
    if finished and media_type != MediaTypes.MANGA.value:
        row = model.objects.create(
            item=item,
            user=user,
            status=Status.IN_PROGRESS.value,
            start_date=_now_to_minute(),
            entry_source=SOURCE_LABEL,
        )
        return {"row_id": row.id, "created": True, "previous": None}
    previous = {
        "status": latest.status,
        "start_date": latest.start_date,
        "end_date": latest.end_date,
    }
    latest.status = Status.IN_PROGRESS.value
    latest.start_date = latest.start_date or _now_to_minute()
    latest.save()
    return {"row_id": latest.id, "created": False, "previous": previous}


def interrupt(user, media_type):
    """End the running session of this type because another is replacing it.

    Keeps what it measured: a game's minutes, a reading end, a video's progress.
    Sessions of other media types keep running.
    """
    _settle_slot(user.id, media_type)
    running = _record(user.id, media_type)
    if running is None:
        return
    _end(user.id, running)
    if running["media_type"] != MediaTypes.BOARDGAME.value:
        _save(user, running, running["media_type"])


def start(user, source, media_type, media_id):
    """Start a session and put its card on Home."""
    item = _item(user, source, media_type, media_id)
    interrupt(user, media_type)
    row = {"row_id": None, "created": False, "previous": None}
    if media_type == MediaTypes.GAME.value:
        row = _begin_game(user, item)
    elif media_type == MediaTypes.BOARDGAME.value and user.game_logging_style == "sessions":
        entry = BoardGame.objects.create(
            item=item, user=user, status=Status.IN_PROGRESS.value,
            start_date=_now_to_minute(), entry_source=SOURCE_LABEL,
        )
        row = {"row_id": entry.id, "created": True, "previous": None}
    elif media_type in READING:
        row = _begin_reading(user, item, media_type)

    now_ts = _now_ts()
    length = (
        Video.objects.filter(item=item, user=user)
        .values_list(
            "length_seconds",
            flat=True,
        )
        .first()
        if media_type == MediaTypes.VIDEO.value
        else 0
    )
    end_ts = now_ts + (length or SESSION_TIMEOUT_SECONDS)
    token = uuid.uuid4().hex
    record = {
        "token": token,
        "source": source,
        "media_type": media_type,
        "media_id": str(media_id),
        "item_id": item.id,
        "started_at_ts": now_ts,
        "end_ts": end_ts,
        "length": length or 0,
        "boardgame_logging_style": user.game_logging_style if media_type == MediaTypes.BOARDGAME.value else None,
        **row,
    }
    live_playback.apply_playback_event(
        user_id=user.id,
        event_type="media.play",
        playback_media_type=media_type,
        media_id=str(media_id),
        source=source,
        title=item.title,
        image=item.image,
        view_offset_seconds=0,
        checkin_token=token,
        ends_at_ts=end_ts,
        slot=media_type,
    )
    cache.set(_key(user.id, media_type), record, timeout=end_ts - now_ts + SETTLE_DELAY_SECONDS * 2)
    # The playback writer runs before the session record exists.
    live_playback._queue_system_surfaces(user.id)

    from app.tasks import settle_checkin_session

    settle_checkin_session.apply_async(
        args=[user.id],
        countdown=end_ts - now_ts + SETTLE_DELAY_SECONDS,
    )


def _save_video(user, record, progress_seconds):
    video = Video.objects.filter(item_id=record["item_id"], user=user).first()
    if video is not None:
        video.upsert_play(f"check-in:{record['token']}", progress_seconds)


def _is_audiobook(record):
    """Return whether the item is an audiobook, whose progress already is its time."""
    return Item.objects.filter(id=record["item_id"], format="audiobook").exists()


def _save(user, record, media_type):
    """Save what a session measured so far: a game's minutes, a reading end, a video's progress."""
    elapsed = _elapsed(record)
    if media_type == MediaTypes.VIDEO.value:
        length = record["length"]
        _save_video(user, record, min(elapsed, length) if length else elapsed)
        return
    row = MODELS[media_type].objects.filter(id=record["row_id"], user=user).first()
    if row is None:
        return
    minutes = max(1, math.ceil(elapsed / 60))
    if media_type == MediaTypes.GAME.value:
        row.progress += max(0, minutes - record.get("saved_minutes", 0))
    elif media_type in READING and not _is_audiobook(record):
        row.reading_time += minutes
    row.end_date = _now_to_minute()
    row.save()


def _elapsed(record):
    return record.get("elapsed_seconds", 0) + (
        0 if record.get("paused_at_ts") is not None else max(0, _now_ts() - record["started_at_ts"])
    )


def pause(user, source, media_type, media_id):
    """Pause a game without ending its entry or counting time spent paused."""
    if media_type != MediaTypes.GAME.value:
        msg = gettext("This check-in cannot be paused.")
        raise CheckInError(msg)
    record = _active_record(user, source, media_type, media_id)
    if record.get("paused_at_ts") is not None:
        msg = gettext("This check-in is already paused.")
        raise CheckInError(msg)
    elapsed = _elapsed(record)
    minutes = math.ceil(elapsed / 60)
    row = Game.objects.filter(id=record["row_id"], user=user).first()
    if row is not None:
        row.progress += max(0, minutes - record.get("saved_minutes", 0))
        row.save()
    record.update(elapsed_seconds=elapsed, saved_minutes=minutes, paused_at_ts=_now_ts())
    if _owns_card(user.id, record):
        live_playback.clear_user_playback_state(user.id, media_type)
    cache.set(_key(user.id, media_type), record, timeout=SESSION_TIMEOUT_SECONDS + SETTLE_DELAY_SECONDS * 2)
    live_playback._queue_system_surfaces(user.id)


def resume(user, source, media_type, media_id):
    """Resume the same game entry with its previously measured time."""
    if media_type != MediaTypes.GAME.value:
        msg = gettext("This check-in cannot be resumed.")
        raise CheckInError(msg)
    record = _active_record(user, source, media_type, media_id)
    if record.get("paused_at_ts") is None:
        msg = gettext("This check-in is already running.")
        raise CheckInError(msg)
    now = _now_ts()
    remaining = max(1, SESSION_TIMEOUT_SECONDS - record.get("elapsed_seconds", 0))
    record.pop("paused_at_ts")
    record.update(started_at_ts=now, end_ts=now + remaining, token=uuid.uuid4().hex)
    item = Item.objects.get(id=record["item_id"])
    live_playback.apply_playback_event(
        user_id=user.id, event_type="media.play", playback_media_type=media_type,
        media_id=str(media_id), source=source, title=item.title, image=item.image,
        view_offset_seconds=record.get("elapsed_seconds", 0), checkin_token=record["token"],
        ends_at_ts=record["end_ts"], slot=media_type,
    )
    cache.set(_key(user.id, media_type), record, timeout=remaining + SETTLE_DELAY_SECONDS * 2)
    live_playback._queue_system_surfaces(user.id)
    from app.tasks import settle_checkin_session

    settle_checkin_session.apply_async(args=[user.id], countdown=remaining + SETTLE_DELAY_SECONDS)


def stop(user, source, media_type, media_id):
    """End the session and save what it measured."""
    record = _active_record(user, source, media_type, media_id)
    _end(user.id, record)
    if media_type == MediaTypes.BOARDGAME.value:
        if record.get("boardgame_logging_style") == "sessions":
            row = BoardGame.objects.filter(id=record["row_id"], user=user).first()
            if row is not None:
                row.progress = 1
                row.status = Status.COMPLETED.value
                row.end_date = _now_to_minute()
                row.save()
        else:
            _increment_boardgame(user, record["item_id"])
    else:
        _save(user, record, media_type)


def cancel(user, source, media_type, media_id):
    """Drop the session, and put back or remove the entry it touched."""
    record = _active_record(user, source, media_type, media_id)
    _end(user.id, record)
    if not record["row_id"]:
        return
    rows = MODELS[media_type].objects.filter(id=record["row_id"], user=user)
    if record["created"]:
        # A game entry someone has since edited is theirs now.
        rows.filter(progress=record.get("saved_minutes", 0), end_date__isnull=True).delete()
        return
    row = rows.first()
    if row is not None and record["previous"]:
        for field, value in record["previous"].items():
            setattr(row, field, value)
        row.save()


def log_play(user, source, media_id):
    """Record a board-game play in the user's chosen logging style."""
    item = _item(user, source, MediaTypes.BOARDGAME.value, media_id)
    if user.game_logging_style == "sessions":
        now = _now_to_minute()
        BoardGame.objects.create(
            item=item, user=user, status=Status.COMPLETED.value, progress=1,
            start_date=now, end_date=now, entry_source=SOURCE_LABEL,
        )
        return
    _increment_boardgame(user, item.id)


def _increment_boardgame(user, item_id):
    row = BoardGame.objects.filter(item_id=item_id, user=user).order_by("-created_at").first()
    if row is None:
        msg = "Track this before checking in."
        raise CheckInError(msg)
    row.increase_progress()


def settle(user_id):
    """End sessions that ran out their time; a video with a length counts as watched."""
    for media_type in MODELS:
        _settle_slot(user_id, media_type)


def _settle_slot(user_id, media_type):
    record = _record(user_id, media_type)
    if not record or record.get("paused_at_ts") is not None or _now_ts() < record["end_ts"]:
        return
    owned = _end(user_id, record)
    if owned and record["media_type"] == MediaTypes.VIDEO.value and record["length"]:
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.filter(pk=user_id).first()
        if user is not None:
            _save_video(user, record, record["length"])


def phase(user, instance):
    """Return the session phase for a detail page."""
    item = instance.item
    _settle_slot(user.id, item.media_type)
    record = _record(user.id, item.media_type)
    if (
        record
        and record["media_id"] == str(item.media_id)
        and record["source"] == item.source
    ):
        return {
            "phase": PHASE_PAUSED if record.get("paused_at_ts") is not None else PHASE_SESSION,
            "reload_in": None,
            "kind": "session",
            "started_at_ts": record.get("started_at_ts"),
        }
    return {"phase": PHASE_IDLE, "reload_in": None, "kind": "session"}
