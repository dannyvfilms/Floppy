"""How an open page learns that something changed elsewhere.

A page left open asks on a timer. Most of the time the answer is "nothing", so
that answer must cost almost nothing: :func:`live_poll` compares the change
stamp the page last saw with the user's current one and replies 204 before the
view does any work. Contract: docs/architecture/live-updates.md.
"""

from __future__ import annotations

import functools
import hashlib
import time

from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponse

from app import feed_validation

LIVE_STAMP_HEADER = "X-Live-Stamp"
# How long a removed play or rating is remembered. Matches the longest gap a
# returning tab asks about (save_views.POLL_MAX_GAP_SECONDS).
REMOVED_EPISODES_SECONDS = 24 * 60 * 60


def _key(user_id: int) -> str:
    return f"live_updates:{user_id}"


def _removed_key(user_id: int) -> str:
    return f"live_updates:removed_episodes:{user_id}"


def live_stamp(user_id: int) -> str:
    """Return a value that moves whenever the user's tracking changes.

    Joins two markers. The Statistics one lives in the database and covers bulk
    writes and imports. The cached one covers single saves, including those
    Statistics has no day for (episode ratings, undated plays). Losing the
    cache makes a new stamp, so a page asks once more; it never misses a change.
    """
    parts = (
        feed_validation.user_change_marker(user_id),
        feed_validation.shared_marker(_key(user_id)),
    )
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:20]


def note_change(user_id: int | None) -> None:
    """Move the user's stamp once the current transaction commits.

    Before the commit, a page could store the new stamp with the old data and
    then never ask again.
    """
    if user_id:
        transaction.on_commit(
            functools.partial(feed_validation.bump_shared_marker, _key(user_id)),
            robust=True,
        )


def note_removed_episode(user_id: int, item_id: int) -> None:
    """Remember an episode whose play or rating row was deleted.

    A deleted row leaves nothing to find by date, so the Season page could not
    tell which episode to redraw. Waits for the commit, so call it before
    :func:`note_change`: the page must find the episode when the stamp moves.
    """
    transaction.on_commit(
        functools.partial(_remember_removed_episode, user_id, item_id), robust=True
    )


def _remember_removed_episode(user_id: int, item_id: int) -> None:
    key = _removed_key(user_id)
    now = time.time()
    removed = {
        item: at
        for item, at in (cache.get(key) or {}).items()
        if at > now - REMOVED_EPISODES_SECONDS
    }
    removed[item_id] = now
    cache.set(key, removed, REMOVED_EPISODES_SECONDS)


def removed_episodes_since(user_id: int, since) -> set[int]:
    """Return episode item ids whose rows were deleted after ``since``."""
    removed = cache.get(_removed_key(user_id)) or {}
    return {item for item, at in removed.items() if at >= since.timestamp()}


def live_poll(view):
    """Answer 204 without running ``view`` when nothing changed since last time.

    The page repeats the ``X-Live-Stamp`` it was last given. The stamp is read
    before the view runs, so a change made meanwhile is caught next time. Also
    marks the request as a poll, so an open tab never counts as a person using
    Floppy (``app.interactive_requests``).
    """

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        stamp = live_stamp(request.user.id)
        if request.headers.get(LIVE_STAMP_HEADER) == stamp:
            response = HttpResponse(status=204)
        else:
            response = view(request, *args, **kwargs)
        if response.status_code in {200, 204}:
            response[LIVE_STAMP_HEADER] = stamp
        response["Cache-Control"] = "no-store"
        return response

    wrapped.live_poll = True
    return wrapped
