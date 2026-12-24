"""History cache index builder and cache storage helpers."""

import logging
import time
from datetime import datetime, timedelta

from django.apps import apps
from django.core.cache import cache
from django.db import models
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from app.history_cache_serialization import _serialize_history_day
from app.history_cache_utils import (
    HISTORY_CACHE_TIMEOUT,
    HISTORY_CACHE_VERSION,
    HISTORY_DAY_CACHE_TIMEOUT,
    _cache_key,
    _current_history_era,
    _day_cache_key,
    _day_key_for_date,
    _day_key_from_value,
    _localize_datetime,
    _music_history_user_q,
    _normalize_logging_style,
    _touch_history_era,
    _typed_history_index_key,
    _typed_history_index_registry_key,
    expand_history_media_types,
)
from app.history_entry_builders import (
    flat_anime_episode_watches,
    history_anime_rows,
    history_movie_rows,
)
from app.models import (
    Anime,
    BoardGame,
    Book,
    BookListeningSession,
    Comic,
    Episode,
    Game,
    Manga,
    PodcastPlay,
    VideoPlay,
)
from app.play_duration import elapsed_minutes
from app.services import podcast_listening

logger = logging.getLogger(__name__)

HISTORY_SHARED_DAYS_TIMEOUT = 120


def _add_days(days_set, days_iterable):
    added = 0
    for day in days_iterable:
        if day and day not in days_set:
            days_set.add(day)
            added += 1
    return added


def _window_bounds(window):
    """Return aware ``[start, end)`` datetimes for an inclusive local date window.

    ``window`` is ``(first_day, last_day)`` in the current time zone, the zone
    ``TruncDate`` groups by, so a range filter keeps exactly that window's days.
    """
    if window is None:
        return None
    first_day, last_day = window
    zone = timezone.get_current_timezone()
    midnight = datetime.min.time()
    return (
        datetime.combine(first_day, midnight, tzinfo=zone),
        datetime.combine(last_day + timedelta(days=1), midnight, tzinfo=zone),
    )


def _within(queryset, field, bounds):
    if bounds is None:
        return queryset
    return queryset.filter(**{f"{field}__gte": bounds[0], f"{field}__lt": bounds[1]})


def _build_shared_history_days(user, requested_media_types, bounds=None):
    """Return the days both logging styles index, and the per-type counts.

    Games and board games are the only types whose days depend on the style.
    ``bounds`` (from ``_window_bounds``) restricts every scan to one window.
    """
    include_episode = requested_media_types is None or "episode" in requested_media_types
    include_movie = requested_media_types is None or "movie" in requested_media_types
    include_music = requested_media_types is None or "music" in requested_media_types
    include_podcast = requested_media_types is None or "podcast" in requested_media_types
    include_video = requested_media_types is None or "video" in requested_media_types
    days = set()

    episode_days = (
        _within(
            Episode.all_objects.filter(
                related_season__user=user,
                end_date__isnull=False,
            ),
            "end_date",
            bounds,
        )
        .annotate(
            day=TruncDate("end_date"),
        )
        .order_by()
        .values_list("day", flat=True)
        .distinct()
    ) if include_episode else []
    # An open play is indexed on the day it started, as a movie is.
    episode_start_days = (
        _within(
            Episode.all_objects.filter(
                related_season__user=user,
                end_date__isnull=True,
                start_date__isnull=False,
            ),
            "start_date",
            bounds,
        )
        .annotate(
            day=TruncDate("start_date"),
        )
        .order_by()
        .values_list("day", flat=True)
        .distinct()
    ) if include_episode else []
    episode_count = _add_days(days, episode_days)
    episode_count += _add_days(days, episode_start_days)

    movie_count = 0
    if include_movie:
        movies = history_movie_rows(user)
        for field in ("history_end", "history_start"):
            dated = movies.filter(**{f"{field}__isnull": False})
            if field == "history_start":
                dated = dated.filter(history_end__isnull=True)
            movie_count += _add_days(days, _within(dated, field, bounds).annotate(
                day=TruncDate(field)
            ).order_by().values_list("day",flat=True).distinct())

    # Reading (books, comics, manga) and flat anime. These are rendered by
    # build_history_day() in exactly this shape, so they have to be indexed
    # here too - a day whose only activity is a finished book is otherwise
    # never asked for, and the read silently never appears in history.
    reading_count = 0
    for model, media_type in (
        (Book, "book"),
        (Comic, "comic"),
        (Manga, "manga"),
        (Anime, "anime"),
    ):
        if not (
            requested_media_types is None or media_type in requested_media_types
        ):
            continue
        if model is Anime:
            # Flat anime episodes are dated by the entry's change log, so the
            # days come from the same expansion the day builder renders.
            anime_records = list(
                history_anime_rows(Anime.objects.filter(user=user), details=False).only(
                    "id",
                    "progress",
                    "start_date",
                    "end_date",
                ),
            )
            episode_watches = flat_anime_episode_watches(anime_records)
            anime_days = set()
            for record in anime_records:
                watches = episode_watches.get(record.id)
                if watches:
                    anime_days.update(
                        _localize_datetime(watched_at).date()
                        for _number, watched_at in watches
                    )
                elif record.end_date or record.start_date:
                    anime_days.add(
                        _localize_datetime(record.end_date or record.start_date).date(),
                    )
            reading_count += _add_days(days, anime_days)
            continue
        reading_qs = model.objects.filter(user=user)
        reading_end_days = (
            _within(reading_qs.filter(end_date__isnull=False), "end_date", bounds)
            .annotate(day=TruncDate("end_date"))
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        reading_start_days = (
            _within(
                reading_qs.filter(end_date__isnull=True, start_date__isnull=False),
                "start_date",
                bounds,
            )
            .annotate(day=TruncDate("start_date"))
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        reading_count += _add_days(days, reading_end_days)
        reading_count += _add_days(days, reading_start_days)

    music_days = []
    if include_music:
        HistoricalMusic = apps.get_model("app", "HistoricalMusic")
        music_days = (
            _within(
                HistoricalMusic.objects.filter(
                    _music_history_user_q(user),
                    end_date__isnull=False,
                ),
                "end_date",
                bounds,
            )
            .annotate(
                day=TruncDate("end_date"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
    music_count = _add_days(days, music_days)

    # Audiobook listening sessions are dated on their own, so a day with only a
    # listen (no start or end of the book) still has to be asked for.
    if requested_media_types is None or "book" in requested_media_types:
        session_days = (
            _within(
                BookListeningSession.objects.filter(book__user=user),
                "started_at",
                bounds,
            )
            .annotate(day=TruncDate("started_at"))
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        reading_count += _add_days(days, session_days)

        # Page-based books are dated by the days their progress was saved.
        HistoricalBook = apps.get_model("app", "HistoricalBook")
        page_days = (
            _within(
                HistoricalBook.objects.filter(
                    id__in=Book.objects.filter(user=user)
                    .exclude(item__format="audiobook")
                    .values("id"),
                    history_type="~",
                ),
                "history_date",
                bounds,
            )
            .annotate(day=TruncDate("history_date"))
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        reading_count += _add_days(days, page_days)

    podcast_days = []
    if include_podcast:
        podcast_days = (
            _within(
                PodcastPlay.objects.filter(
                    podcast__user=user,
                    end_date__isnull=False,
                ),
                "end_date",
                bounds,
            )
            .annotate(
                day=TruncDate("end_date"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
    podcast_count = _add_days(days, podcast_days)
    if include_podcast:
        podcast_count += _add_days(
            days,
            _within(podcast_listening.sittings_for(user), "ended_at", bounds)
            .annotate(day=TruncDate("ended_at"))
            .order_by()
            .values_list("day", flat=True)
            .distinct(),
        )

    video_count = 0
    if include_video:
        video_days = (
            _within(VideoPlay.objects.filter(video__user=user), "end_date", bounds)
            .annotate(day=TruncDate("end_date"))
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        video_count = _add_days(days, video_days)

    return days, (
        episode_count,
        movie_count,
        reading_count,
        music_count,
        podcast_count,
        video_count,
    )


def _shared_history_days(user, requested_media_types, memo_eras):
    """``_build_shared_history_days``, reused across the styles of one save.

    A save refreshes the sessions and repeats indexes back to back and the
    shared scan is identical for both. ``memo_eras`` is the pair of style eras
    captured before the build: any invalidation bumps an era and so changes the
    key, and the short TTL bounds anything that changes rows without one.
    """
    if memo_eras is None:
        return _build_shared_history_days(user, requested_media_types)
    key = "history_shared_days_v{}:{}:{}:{}".format(
        HISTORY_CACHE_VERSION,
        user.id,
        ",".join(sorted(requested_media_types or ["*"])),
        ":".join(memo_eras),
    )
    hit = cache.get(key)
    if hit is not None:
        return set(hit[0]), hit[1]
    days, counts = _build_shared_history_days(user, requested_media_types)
    cache.set(key, (sorted(days), counts), timeout=HISTORY_SHARED_DAYS_TIMEOUT)
    return days, counts


def _spans_overlapping(queryset, bounds):
    """Keep play spans that touch the window, as the repeats loop expands them.

    The loop spans ``coalesce(start, end, created)`` to
    ``coalesce(end, start, created)`` in either order, so a span touches
    ``[lo, hi)`` when either end is before ``hi`` and either end is at or
    after ``lo``.
    """
    if bounds is None:
        return queryset
    lo, hi = bounds
    queryset = queryset.annotate(
        _span_a=Coalesce("start_date", "end_date", "created_at"),
        _span_b=Coalesce("end_date", "start_date", "created_at"),
    )
    return queryset.filter(
        models.Q(_span_a__lt=hi) | models.Q(_span_b__lt=hi),
        models.Q(_span_a__gte=lo) | models.Q(_span_b__gte=lo),
    )


def build_history_index(
    user,
    logging_style_override=None,
    media_types=None,
    memo_eras=None,
    window=None,
):
    """Build an ordered list of active history days for a user.

    ``window`` (``(first_day, last_day)``, inclusive, local dates) restricts the
    build to that window's days, which are exactly the days a full build would
    list there. A windowed result is not the index: never publish it as one.
    """
    build_start = time.perf_counter()
    logging_style = _normalize_logging_style(logging_style_override, user)
    requested_media_types = expand_history_media_types(media_types)
    include_game = requested_media_types is None or "game" in requested_media_types
    include_boardgame = requested_media_types is None or "boardgame" in requested_media_types
    bounds = _window_bounds(window)
    if bounds is None:
        shared = _shared_history_days(user, requested_media_types, memo_eras)
    else:
        # The memo holds whole-history scans; a window never reads or fills it.
        shared = _build_shared_history_days(user, requested_media_types, bounds)
    days, (
        episode_count,
        movie_count,
        reading_count,
        music_count,
        podcast_count,
        video_count,
    ) = shared

    game_count = 0
    boardgame_count = 0
    if logging_style == "sessions":
        games = Game.objects.filter(user=user) if include_game else Game.objects.none()
        game_end_days = (
            _within(games.filter(end_date__isnull=False), "end_date", bounds)
            .annotate(
                day=TruncDate("end_date"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        game_start_days = (
            _within(
                games.filter(end_date__isnull=True, start_date__isnull=False),
                "start_date",
                bounds,
            )
            .annotate(
                day=TruncDate("start_date"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        game_created_days = (
            _within(
                games.filter(end_date__isnull=True, start_date__isnull=True),
                "created_at",
                bounds,
            )
            .annotate(
                day=TruncDate("created_at"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        game_count += _add_days(days, game_end_days)
        game_count += _add_days(days, game_start_days)
        game_count += _add_days(days, game_created_days)

        boardgames = (
            BoardGame.objects.filter(user=user)
            if include_boardgame
            else BoardGame.objects.none()
        )
        boardgame_end_days = (
            _within(boardgames.filter(end_date__isnull=False), "end_date", bounds)
            .annotate(
                day=TruncDate("end_date"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        boardgame_start_days = (
            _within(
                boardgames.filter(end_date__isnull=True, start_date__isnull=False),
                "start_date",
                bounds,
            )
            .annotate(
                day=TruncDate("start_date"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        boardgame_created_days = (
            _within(
                boardgames.filter(end_date__isnull=True, start_date__isnull=True),
                "created_at",
                bounds,
            )
            .annotate(
                day=TruncDate("created_at"),
            )
            .order_by()
            .values_list("day", flat=True)
            .distinct()
        )
        boardgame_count += _add_days(days, boardgame_end_days)
        boardgame_count += _add_days(days, boardgame_start_days)
        boardgame_count += _add_days(days, boardgame_created_days)
    else:
        games = (
            Game.objects.filter(user=user).only(
                "start_date",
                "end_date",
                "created_at",
                "progress",
            )
            if include_game
            else Game.objects.none()
        )
        for game in _spans_overlapping(games, bounds).iterator():
            total_minutes = game.progress or elapsed_minutes(game.start_date, game.end_date)
            if total_minutes <= 0:
                continue
            start_dt = game.start_date or game.end_date or game.created_at
            end_dt = game.end_date or game.start_date or game.created_at
            if not start_dt or not end_dt:
                continue
            start_local = _localize_datetime(start_dt)
            end_local = _localize_datetime(end_dt)
            if not start_local or not end_local:
                continue
            start_date = start_local.date()
            end_date = end_local.date()
            if start_date > end_date:
                start_date, end_date = end_date, start_date
            day_count = (end_date - start_date).days + 1
            for offset in range(day_count):
                day_value = start_date + timedelta(days=offset)
                if day_value not in days:
                    days.add(day_value)
                    game_count += 1

        boardgames = (
            BoardGame.objects.filter(user=user).only(
                "start_date",
                "end_date",
                "created_at",
                "progress",
            )
            if include_boardgame
            else BoardGame.objects.none()
        )
        for boardgame in _spans_overlapping(boardgames, bounds).iterator():
            total_plays = boardgame.progress or 0
            if total_plays <= 0 and not elapsed_minutes(boardgame.start_date, boardgame.end_date):
                continue
            start_dt = (
                boardgame.start_date or boardgame.end_date or boardgame.created_at
            )
            end_dt = boardgame.end_date or boardgame.start_date or boardgame.created_at
            if not start_dt or not end_dt:
                continue
            start_local = _localize_datetime(start_dt)
            end_local = _localize_datetime(end_dt)
            if not start_local or not end_local:
                continue
            start_date = start_local.date()
            end_date = end_local.date()
            if start_date > end_date:
                start_date, end_date = end_date, start_date
            day_count = (end_date - start_date).days + 1
            for offset in range(day_count):
                day_value = start_date + timedelta(days=offset)
                if day_value not in days:
                    days.add(day_value)
                    boardgame_count += 1

    if window is not None:
        # Spans and change-log dated anime can reach outside the window.
        days = {day for day in days if window[0] <= day <= window[1]}
    day_list = sorted(days, reverse=True)
    day_keys = [_day_key_for_date(day) for day in day_list]
    logger.info(
        "history_index_build user_id=%s logging_style=%s window=%s days=%s episode_days=%s movie_days=%s reading_days=%s music_days=%s podcast_days=%s video_days=%s game_days=%s boardgame_days=%s elapsed_ms=%.2f",
        user.id,
        logging_style,
        f"{window[0]}..{window[1]}" if window else "all",
        len(day_keys),
        episode_count,
        movie_count,
        reading_count,
        music_count,
        podcast_count,
        video_count,
        game_count,
        boardgame_count,
        (time.perf_counter() - build_start) * 1000,
    )
    return day_keys


def cache_history_days(user_id: int, logging_style: str, history_days):
    """Persist the grouped history in cache."""
    cache_history_payloads(user_id, logging_style, history_days)


def cache_history_payloads(
    user_id: int,
    logging_style: str,
    history_days,
    era: str | None = None,
):
    """Persist index + per-day history payloads in cache."""
    logging_style = _normalize_logging_style(logging_style)
    index_days = []
    day_payloads = {}
    total_entries = 0
    for day in history_days:
        day_date = day.get("date")
        if not day_date:
            continue
        if isinstance(day_date, str):
            try:
                day_date = datetime.strptime(day_date, "%Y-%m-%d").date()  # noqa: DTZ007  # date-only value; no timezone applies
            except ValueError:
                continue
        day_key = _day_key_for_date(day_date)
        index_days.append(day_key)
        total_entries += len(day.get("entries", []))
        day_payloads[_day_cache_key(user_id, logging_style, day_key)] = (
            _serialize_history_day(day)
        )

    if era is None:
        era = _current_history_era(user_id, logging_style)
    cache.set(
        _cache_key(user_id, logging_style),
        {
            "days": index_days,
            "built_at": timezone.now(),
            "era": era,
        },
        timeout=HISTORY_CACHE_TIMEOUT,
    )
    # The index above is tagged with the builder's era and discarded by readers
    # once invalidation retires it, but day payloads carry no era. A builder
    # that read its rows before an invalidation would otherwise republish
    # outdated days after they were cleared (#1873).
    if day_payloads and era == _current_history_era(user_id, logging_style):
        cache.set_many(day_payloads, timeout=HISTORY_DAY_CACHE_TIMEOUT)
    elif day_payloads:
        logger.info(
            "history_day_publish_skipped user_id=%s logging_style=%s days=%s "
            "reason=era_retired",
            user_id,
            logging_style,
            len(day_payloads),
        )
    logger.info(
        "history_cache_store user_id=%s logging_style=%s days=%s entries=%s",
        user_id,
        logging_style,
        len(index_days),
        total_entries,
    )


def cache_history_index(
    user_id: int,
    logging_style: str,
    day_keys,
    built_at=None,
    media_types=None,
    era: str | None = None,
):
    """Return the cache history index.

    ``era`` must be the token captured *before* the rows the index was built
    from were read (callers that build from rows pass their captured token;
    callers without row reads may omit it and the current era is resolved at
    publish time). The token is embedded in the payload and, for typed
    indexes, namespaced into the key, which is what lets invalidation retire
    a concurrent builder's publish without deleting it first.
    """
    logging_style = _normalize_logging_style(logging_style)
    if built_at is None:
        built_at = timezone.now()
    if era is None:
        era = _current_history_era(user_id, logging_style)
    cache_key = _cache_key(user_id, logging_style)
    if media_types is not None:
        cache_key = _typed_history_index_key(
            user_id,
            logging_style,
            media_types,
            era,
        )
    cache.set(
        cache_key,
        {
            "days": day_keys,
            "built_at": built_at,
            "era": era,
        },
        timeout=HISTORY_CACHE_TIMEOUT,
    )
    _touch_history_era(user_id, logging_style)
    if media_types is not None:
        registry_key = _typed_history_index_registry_key(user_id, logging_style)
        registry = cache.get(registry_key) or []
        if cache_key not in registry:
            registry.append(cache_key)
            cache.set(
                registry_key,
                registry,
                timeout=HISTORY_CACHE_TIMEOUT,
            )
    return built_at


def _missing_history_day_keys(user_id: int, logging_style: str, day_keys):
    """Return normalized day keys that do not currently have cached payloads."""
    normalized_keys = []
    for value in day_keys or []:
        day_key = _day_key_from_value(value)
        if day_key:
            normalized_keys.append(day_key)

    if not normalized_keys:
        return []

    payloads = cache.get_many(
        [
            _day_cache_key(user_id, logging_style, day_key)
            for day_key in normalized_keys
        ],
    )
    return [
        day_key
        for day_key in normalized_keys
        if _day_cache_key(user_id, logging_style, day_key) not in payloads
    ]
