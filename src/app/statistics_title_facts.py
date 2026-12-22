"""Facts about a title that Statistics ranges need, kept between rebuilds.

Every range rebuild needs the same things about every title in it: its metadata,
the viewer's tags, its studios and the game a video is about. None of that
depends on the range, so it is read once and kept, one entry per title.

A title's entries are dropped when a day holding it is rebuilt
(``statistics_day_builder``) and when the rows behind them are saved or deleted
(``app.signals``). The next range to need the title reads it again. Writes that
skip model signals (bulk updates) are covered by the timeout. The cache is
derived data: losing it only costs one read.
"""

import time

from django.core.cache import cache

_PREFIX = "stats:facts:v1"
TIMEOUT = 6 * 60 * 60

# Facts every viewer shares, and facts that belong to one viewer.
SHARED_KINDS = ("row", "studios")
USER_KINDS = ("tags",)

# Which game a video is about depends on rows across the library (the game, the
# tag, the link), so no single title can be dropped: any such change retires
# every kept answer at once.
_GAMES_GENERATION = f"{_PREFIX}:games-generation"


def games_kind():
    """Return the kind under which video games are currently kept."""
    return f"games.{cache.get(_GAMES_GENERATION, 0)}"


def forget_games():
    """Make every kept video game answer be read again."""
    cache.set(_GAMES_GENERATION, time.time_ns(), timeout=None)


def _key(kind, item_id, user_id=None):
    scope = f"{user_id}:" if user_id is not None else ""
    return f"{_PREFIX}:{kind}:{scope}{item_id}"


def read_through(kind, item_ids, load, user_id=None):
    """Return ``{item_id: value}``, calling ``load`` only for titles not kept.

    ``load(missing_ids)`` returns ``{item_id: value}``. A title it has nothing
    for is remembered as such and left out of the result.
    """
    keys = {
        _key(kind, item_id, user_id): item_id
        for item_id in item_ids
        if item_id is not None
    }
    if not keys:
        return {}
    kept = cache.get_many(list(keys))
    found = {keys[key]: entry[0] for key, entry in kept.items() if entry}
    missing = [item_id for key, item_id in keys.items() if key not in kept]
    if missing:
        loaded = load(missing)
        cache.set_many(
            {
                _key(kind, item_id, user_id): (
                    (loaded[item_id],) if item_id in loaded else ()
                )
                for item_id in missing
            },
            timeout=TIMEOUT,
        )
        found.update(loaded)
    return found


def forget(item_ids, user_ids=()):
    """Drop what is kept about these titles, so the next range reads them again."""
    item_ids = list(item_ids)
    keys = [_key(kind, item_id) for kind in SHARED_KINDS for item_id in item_ids]
    keys += [
        _key(kind, item_id, user_id)
        for kind in USER_KINDS
        for user_id in user_ids
        for item_id in item_ids
    ]
    keys += [
        _key(games_kind(), item_id, user_id)
        for user_id in user_ids
        for item_id in item_ids
    ]
    if keys:
        cache.delete_many(keys)
