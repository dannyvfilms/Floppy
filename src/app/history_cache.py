"""Utilities for caching the History page."""

import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta

from django.conf import settings
from django.db import models
from django.utils import formats, timezone

from app import credits as credit_helpers
from app import helpers
from app.history_cache_day_builder import (  # noqa: F401
    _build_and_cache_history_day,
    _cache_history_day_payload,
    _empty_history_day,
    build_history_day,
)
from app.history_cache_index import (  # noqa: F401
    _add_days,
    _missing_history_day_keys,
    build_history_index,
    cache_history_days,
    cache_history_index,
    cache_history_payloads,
)
from app.history_cache_lifecycle import (  # noqa: F401
    _clean_refresh_lock,
    _delete_history_cache_entries,
    invalidate_history_cache,
    invalidate_history_days,
    schedule_history_day_cache_coverage,
    schedule_history_refresh,
)
from app.history_cache_reader import (  # noqa: F401
    get_cached_history_day,
    get_cached_history_page,
    get_cached_history_window,
    get_history_days,
    get_month_history,
    refresh_history_cache,
    repair_history_day_cache_coverage,
)
from app.history_cache_serialization import (  # noqa: F401
    _deserialize_history_day,
    _deserialize_history_entry,
    _serialize_history_day,
    _serialize_history_entry,
)

# Re-export from extracted modules so existing callers using `history_cache.X` continue to work.
from app.history_cache_utils import (  # noqa: F401
    HISTORY_CACHE_PREFIX,
    HISTORY_CACHE_TIMEOUT,
    HISTORY_CACHE_VERSION,
    HISTORY_COLD_MISS_WARM_DAYS,
    HISTORY_COVERAGE_REPAIR_BATCH_SIZE,
    HISTORY_COVERAGE_REPAIR_LOCK_TTL,
    HISTORY_COVERAGE_REPAIR_PREFIX,
    HISTORY_DAY_CACHE_TIMEOUT,
    HISTORY_DAY_PREFIX,
    HISTORY_DAYS_PER_PAGE,
    HISTORY_ENTRIES_PER_DAY_PAGE,
    HISTORY_ERA_TIMEOUT,
    HISTORY_INDEX_PREFIX,
    HISTORY_REFRESH_LOCK_MAX_AGE,
    HISTORY_REFRESH_LOCK_PREFIX,
    HISTORY_STALE_AFTER,
    HISTORY_WARM_DAYS,
    _bump_history_era,
    _cache_key,
    _coerce_genre_list,
    _coerce_timedelta,
    _coverage_repair_key,
    _current_history_era,
    _date_from_day_key,
    _day_cache_key,
    _day_key_for_date,
    _day_key_from_value,
    _get_rss_kb,
    _history_era_key,
    _localize_datetime,
    _music_history_user_q,
    _normalize_logging_style,
    _refresh_lock_key,
    _resolve_genres,
    _resolve_music_genres,
    _touch_history_era,
    _typed_history_index_key,
    _typed_history_index_registry_key,
    expand_history_media_types,
    history_day_key,
    history_day_keys_for_range,
    history_deferred_item_fields,
    history_entry_matches_genres,
    history_entry_sort_key,
    history_genre_names,
)
from app.history_entry_builders import (  # noqa: F401
    _attach_entry_score,
    _build_episode_entry,
    _build_movie_entry,
    _build_music_album_entries,
    _build_video_play_entry,
    _entry_dates,
    _format_boardgame_plays,
    _format_game_hours,
    _get_episode_display_title,
    _get_episode_poster,
    _get_music_runtime_minutes,
    _resolve_runtime_minutes,
    _serialize_album,
    _serialize_item,
    _serialize_show,
    build_anime_movie_entry,
    build_book_page_entries,
    build_listening_session_entry,
    flat_anime_episode_entries,
    flat_anime_episode_watches,
    history_anime_rows,
    history_bound_items,
    history_movie_rows,
)
from app.models import (
    CREDITS_BACKFILL_VERSION,
    AlbumTracker,
    Anime,
    BoardGame,
    Book,
    BookListeningSession,
    Comic,
    CreditRoleType,
    Episode,
    Game,
    Item,
    ItemPersonCredit,
    Manga,
    MediaTypes,
    MetadataBackfillField,
    MetadataBackfillState,
    Movie,
    Music,
    Podcast,
    PodcastPlay,
    Sources,
    Track,
)
from app.play_duration import boardgame_recorded_minutes, elapsed_minutes, play_minutes
from app.services.identity_watches import include_episode_addresses

logger = logging.getLogger(__name__)


def _fetch_episode_data(
    user,
    filters,
    start_date,
    end_date,
    media_type_filter,
    target_media_id,
    target_source,
    season_number_filter,
    person_source_filter,
    person_id_filter,
    include_undated=False,
):
    """Query and return episode records for history, applying all active filters."""
    if not (
        not media_type_filter
        or MediaTypes.TV.value in media_type_filter
        or filters.get("tv")
        or filters.get("season")
        or season_number_filter is not None
        or (person_source_filter and person_id_filter)
    ):
        return []

    if identity := filters.get("episode_identity"):
        from app.services.identity_watches import addressed_plays

        episodes = addressed_plays(identity, user, "episode")
    else:
        episodes = Episode.all_objects.filter(related_season__user=user)
    if not include_undated:
        # An open play has no end date yet; like a movie, it is listed on the
        # day it started (issue #1278).
        episodes = episodes.filter(
            models.Q(end_date__isnull=False) | models.Q(start_date__isnull=False),
        )
    episodes = (
        episodes.select_related(
            "item",
            "related_season__item",
            "related_season__related_tv__item",
        )
        .defer(
            *history_deferred_item_fields(
                "item",
                "related_season__item",
                "related_season__related_tv__item",
            ),
        )
        .order_by("-end_date", "-start_date")
    )
    episodes = include_episode_addresses(episodes)

    if start_date:
        episodes = episodes.filter(
            models.Q(end_date__gte=start_date)
            | (models.Q(end_date__isnull=True) & models.Q(start_date__gte=start_date))
        )
    if end_date:
        episodes = episodes.filter(
            models.Q(end_date__lte=end_date)
            | (models.Q(end_date__isnull=True) & models.Q(start_date__lte=end_date))
        )
    if filters.get("tv"):
        episodes = episodes.filter(related_season__related_tv_id=filters["tv"])
    if filters.get("season"):
        episodes = episodes.filter(related_season_id=filters["season"])

    if person_source_filter and person_id_filter:
        regular_show_cast_filter = models.Q(role_type=CreditRoleType.CAST.value) & (
            ~models.Q(item__source=Sources.TMDB.value)
            | models.Q(
                sort_order__lt=credit_helpers.TMDB_SHOW_REGULAR_CAST_SORT_ORDER_CUTOFF,
            )
        )
        episode_person_matches = ItemPersonCredit.objects.filter(
            item_id=models.OuterRef("item_id"),
            person__source=person_source_filter,
            person__source_person_id=person_id_filter,
        )
        season_person_matches = ItemPersonCredit.objects.filter(
            item_id=models.OuterRef("related_season__item_id"),
            person__source=person_source_filter,
            person__source_person_id=person_id_filter,
        )
        season_has_cast_credits = models.Exists(
            ItemPersonCredit.objects.filter(
                item_id=models.OuterRef("related_season__item_id"),
                role_type=CreditRoleType.CAST.value,
            ),
        )
        season_has_crew_credits = models.Exists(
            ItemPersonCredit.objects.filter(
                item_id=models.OuterRef("related_season__item_id"),
                role_type=CreditRoleType.CREW.value,
            ),
        )
        season_has_usable_credits = models.Exists(
            MetadataBackfillState.objects.filter(
                item_id=models.OuterRef("related_season__item_id"),
                field=MetadataBackfillField.CREDITS,
                last_success_at__isnull=False,
                strategy_version__gte=CREDITS_BACKFILL_VERSION,
            ),
        )
        show_cast_person_matches = ItemPersonCredit.objects.filter(
            item_id=models.OuterRef("related_season__related_tv__item_id"),
            person__source=person_source_filter,
            person__source_person_id=person_id_filter,
        ).filter(regular_show_cast_filter)
        show_noncast_person_matches = ItemPersonCredit.objects.filter(
            item_id=models.OuterRef("related_season__related_tv__item_id"),
            person__source=person_source_filter,
            person__source_person_id=person_id_filter,
            role_type=CreditRoleType.CREW.value,
        )
        show_has_usable_credits = models.Exists(
            MetadataBackfillState.objects.filter(
                item_id=models.OuterRef("related_season__related_tv__item_id"),
                field=MetadataBackfillField.CREDITS,
                last_success_at__isnull=False,
                strategy_version__gte=CREDITS_BACKFILL_VERSION,
            ),
        )
        episodes = episodes.annotate(
            has_episode_person=models.Exists(episode_person_matches),
            has_season_person=models.Exists(season_person_matches),
            season_has_cast_credits=season_has_cast_credits,
            season_has_crew_credits=season_has_crew_credits,
            season_has_usable_credits=season_has_usable_credits,
            has_show_cast_person=models.Exists(show_cast_person_matches),
            has_show_noncast_person=models.Exists(show_noncast_person_matches),
            show_has_usable_credits=show_has_usable_credits,
        ).filter(
            models.Q(has_episode_person=True)
            | models.Q(has_season_person=True)
            | (
                (
                    models.Q(season_has_cast_credits=False)
                    | models.Q(
                        related_season__item__source=Sources.TMDB.value,
                        season_has_usable_credits=False,
                    )
                )
                & models.Q(has_show_cast_person=True)
                & (
                    ~models.Q(
                        related_season__related_tv__item__source=Sources.TMDB.value
                    )
                    | models.Q(show_has_usable_credits=True)
                )
            )
            | (
                (
                    models.Q(season_has_crew_credits=False)
                    | models.Q(
                        related_season__item__source=Sources.TMDB.value,
                        season_has_usable_credits=False,
                    )
                )
                & models.Q(has_show_noncast_person=True)
                & (
                    ~models.Q(
                        related_season__related_tv__item__source=Sources.TMDB.value
                    )
                    | models.Q(show_has_usable_credits=True)
                )
            ),
        )

    if (
        target_media_id
        and target_source
        and (
            MediaTypes.TV.value in media_type_filter
            or filters.get("tv")
            or filters.get("season")
            or season_number_filter is not None
        )
    ):
        physical = models.Q(
            related_season__related_tv__item__media_id=target_media_id,
            related_season__related_tv__item__source=target_source,
        )
        catalog = Item.objects.filter(
            media_type=MediaTypes.EPISODE.value,
            media_id=target_media_id,
            source=target_source,
        )
        if season_number_filter is not None:
            physical &= models.Q(
                related_season__item__season_number=season_number_filter,
            )
            catalog = catalog.filter(season_number=season_number_filter)
        original = models.Q(history_effective_item_id=models.F("item_id"))
        episodes = episodes.filter(
            (physical & original) | (~original & models.Q(history_effective_item_id__in=catalog.values("pk")))
        )

    if filters.get("episode_number") is not None:
        episodes = episodes.filter(
            history_effective_item_id__in=Item.objects.filter(
                media_type=MediaTypes.EPISODE.value,
                episode_number=filters["episode_number"],
            ).values("pk"),
        )

    return list(episodes)


def _fetch_movie_data(
    user,
    filters,
    start_date,
    end_date,
    media_type_filter,
    target_media_id,
    target_source,
    person_source_filter,
    person_id_filter,
    include_undated=False,
):
    """Query and return movies queryset and play-count map for history."""
    movies_qs = history_movie_rows(user, details=True)
    if not include_undated:
        movies_qs = movies_qs.filter(
            models.Q(history_end__isnull=False) | models.Q(history_start__isnull=False),
        )
    if start_date:
        movies_qs = movies_qs.filter(
            models.Q(history_end__gte=start_date)
            | (models.Q(history_end__isnull=True) & models.Q(history_start__gte=start_date))
        )
    if end_date:
        movies_qs = movies_qs.filter(
            models.Q(history_end__lte=end_date)
            | (models.Q(history_end__isnull=True) & models.Q(history_start__lte=end_date))
        )
    if (
        target_media_id
        and target_source
        and MediaTypes.MOVIE.value in media_type_filter
    ):
        movies_qs = movies_qs.filter(
            history_effective_item_id__in=Item.objects.filter(
                media_id=target_media_id, source=target_source,
                floppy_identity__kind="movie",
            ).values("pk"),
        )
    if person_source_filter and person_id_filter:
        movies_qs = movies_qs.filter(
            history_effective_item_id__in=Item.objects.filter(
                person_credits__person__source=person_source_filter,
                person_credits__person__source_person_id=person_id_filter,
            ).values("pk"),
        )

    movie_play_map = {
        (row["item__media_id"], row["item__source"]): row["play_count"]
        for row in movies_qs.filter(history_play_id__isnull=True).values("item__media_id", "item__source")
        .annotate(play_count=models.Count("id"))
        .order_by()
    }
    return movies_qs.order_by("-history_end"), movie_play_map


def _build_reading_entries(
    user,
    filters,
    start_date,
    end_date,
    media_type_filter,
    target_media_id,
    target_source,
    person_source_filter,
    person_id_filter,
    genre_filters,
    reading_media_types,
    process_all=False,
    include_undated=False,
):
    """Build history entries for books, comics, manga, and flat anime.

    These are single-record media types anchored on their completion/activity
    day. They join the general timeline (``process_all``), a matching media-type
    filter, or — for the reading types only — an author/person filter.
    """
    has_person_filter = bool(person_source_filter and person_id_filter)
    has_reading_media_type_filter = bool(media_type_filter & reading_media_types)
    has_anime_filter = MediaTypes.ANIME.value in media_type_filter
    if not (
        process_all
        or has_person_filter
        or has_reading_media_type_filter
        or has_anime_filter
    ):
        return []

    credited_reading_item_ids = None
    if has_person_filter:
        credited_reading_item_ids = set(
            ItemPersonCredit.objects.filter(
                role_type=CreditRoleType.AUTHOR.value,
                person__source=person_source_filter,
                person__source_person_id=person_id_filter,
                item__media_type__in=tuple(reading_media_types),
            ).values_list("item_id", flat=True),
        )

    # Anime is not an authored reading type, so it is excluded from person/author
    # filtering but included in the general timeline and its own media-type filter.
    reading_model_map = {
        MediaTypes.BOOK.value: Book,
        MediaTypes.COMIC.value: Comic,
        MediaTypes.MANGA.value: Manga,
        MediaTypes.ANIME.value: Anime,
    }
    entries = []
    for reading_media_type, model in reading_model_map.items():
        if media_type_filter and reading_media_type not in media_type_filter:
            continue
        if (
            reading_media_type == MediaTypes.ANIME.value
            and has_person_filter
            and not media_type_filter
        ):
            continue
        queryset = (
            model.objects.filter(
                user=user,
                item__media_type=reading_media_type,
            )
            .select_related("item")
            .defer(*history_deferred_item_fields("item"))
        )
        if credited_reading_item_ids is not None:
            if not credited_reading_item_ids:
                continue
            queryset = queryset.filter(item_id__in=credited_reading_item_ids)
        targets_this_media = (
            target_media_id
            and target_source
            and reading_media_type in media_type_filter
        )
        is_anime = reading_media_type == MediaTypes.ANIME.value
        if is_anime:
            queryset = history_anime_rows(queryset)
        if targets_this_media and is_anime:
            queryset = queryset.filter(
                models.Q(
                    history_effective_item_id__in=Item.objects.filter(
                        media_id=target_media_id, source=target_source,
                    ).values("pk")
                )
                | models.Q(
                    history_effective_item_id__isnull=True,
                    addressed_identity__isnull=False,
                    item__media_id=target_media_id,
                    item__source=target_source,
                )
            )
        elif targets_this_media:
            queryset = queryset.filter(
                item__media_id=target_media_id,
                item__source=target_source,
            )
        # A flat anime's episodes are dated by its change log rather than its
        # own dates, so its range is applied to each episode below instead.
        if start_date and not is_anime:
            queryset = queryset.filter(
                models.Q(end_date__gte=start_date)
                | (
                    models.Q(end_date__isnull=True)
                    & models.Q(start_date__gte=start_date)
                ),
            )
        if end_date and not is_anime:
            queryset = queryset.filter(
                models.Q(end_date__lte=end_date)
                | (
                    models.Q(end_date__isnull=True) & models.Q(start_date__lte=end_date)
                ),
            )
        entry_is_undated = include_undated and targets_this_media
        if not entry_is_undated and not is_anime:
            queryset = queryset.filter(
                models.Q(start_date__isnull=False) | models.Q(end_date__isnull=False),
            )
        queryset = list(
            queryset.order_by("-end_date", "-start_date", "-created_at"),
        )
        episode_watches = flat_anime_episode_watches(queryset) if is_anime else {}
        anime_bound_items = history_bound_items(queryset) if is_anime else {}

        for reading_entry in queryset:
            item = getattr(reading_entry, "item", None)
            if not item:
                continue
            if is_anime and reading_entry.history_is_movie_play:
                when = reading_entry.end_date or reading_entry.start_date
                if not when and not entry_is_undated:
                    continue
                if when and ((start_date and when < start_date) or (end_date and when > end_date)):
                    continue
                entry = build_anime_movie_entry(reading_entry, anime_bound_items)
                if genre_filters and not set(genre_filters).intersection(
                    str(genre).lower() for genre in entry.get("genres", [])
                ):
                    continue
                entries.append(entry)
                continue
            runtime_minutes = 0
            if not is_anime and not (reading_media_type == MediaTypes.BOOK.value and item.format == "audiobook"):
                runtime_minutes = play_minutes(
                    reading_entry.start_date, reading_entry.end_date, reading_entry.reading_time
                )
            if genre_filters:
                item_genres = {str(g).lower() for g in _resolve_genres(item)}
                if not item_genres & set(genre_filters):
                    continue
            watches = [
                (number, watched_at)
                for number, watched_at in episode_watches.get(reading_entry.id, [])
                if (not start_date or watched_at >= start_date)
                and (not end_date or watched_at <= end_date)
            ]
            record_date = reading_entry.end_date or reading_entry.start_date
            if reading_entry.id in episode_watches:
                if not watches:
                    continue
                played_at_local = None
            elif not record_date:
                if not entry_is_undated:
                    continue
                played_at_local = None
            else:
                if is_anime and (
                    (start_date and record_date < start_date)
                    or (end_date and record_date > end_date)
                ):
                    continue
                played_at_local = _localize_datetime(record_date)
                if not played_at_local:
                    continue
            entry = {
                "media_type": item.media_type,
                "item": _serialize_item(item),
                "poster": item.image or settings.IMG_NONE,
                "title": item.title,
                "display_title": item.title,
                "episode_label": None,
                "episode_code": None,
                "played_at_local": played_at_local,
                **_entry_dates(reading_entry),
                "runtime_minutes": runtime_minutes,
                "runtime_display": helpers.minutes_to_hhmm(runtime_minutes)
                if runtime_minutes else None,
                "instance_id": reading_entry.id,
                "entry_key": f"{item.media_type}-{reading_entry.id}",
            }
            _attach_entry_score(entry, reading_entry)
            genres = _resolve_genres(item)
            if genres:
                entry["genres"] = genres
            if watches:
                entries.extend(
                    flat_anime_episode_entries(
                        entry,
                        watches,
                        episode_watches[reading_entry.id][-1][0],
                    ),
                )
            else:
                entries.append(entry)

    if not media_type_filter or MediaTypes.BOOK.value in media_type_filter:
        sessions = BookListeningSession.objects.filter(book__user=user)
        if credited_reading_item_ids is not None:
            sessions = sessions.filter(book__item_id__in=credited_reading_item_ids)
        if (
            target_media_id
            and target_source
            and MediaTypes.BOOK.value in media_type_filter
        ):
            sessions = sessions.filter(
                book__item__media_id=target_media_id,
                book__item__source=target_source,
            )
        if start_date:
            sessions = sessions.filter(started_at__gte=start_date)
        if end_date:
            sessions = sessions.filter(started_at__lte=end_date)
        for session in sessions.select_related("book__item").defer(
            *history_deferred_item_fields("book__item"),
        ):
            if genre_filters and not {
                str(g).lower() for g in _resolve_genres(session.book.item)
            } & set(genre_filters):
                continue
            entries.append(build_listening_session_entry(session))

        page_books = Book.objects.filter(user=user).select_related("item").defer(
            *history_deferred_item_fields("item"),
        )
        if credited_reading_item_ids is not None:
            page_books = page_books.filter(item_id__in=credited_reading_item_ids)
        if (
            target_media_id
            and target_source
            and MediaTypes.BOOK.value in media_type_filter
        ):
            page_books = page_books.filter(
                item__media_id=target_media_id,
                item__source=target_source,
            )
        if genre_filters:
            page_books = [
                book
                for book in page_books
                if {str(g).lower() for g in _resolve_genres(book.item)}
                & set(genre_filters)
            ]
        entries.extend(build_book_page_entries(page_books, start_date, end_date))

    return entries


def _build_music_entries(user, music_entries, genre_filters, start_date, end_date):
    """Build history entries for music, grouped by album and day."""
    music_history_records_scanned = 0
    music_by_album_day = defaultdict(list)
    album_lookup = {}

    for music in music_entries:
        album_id = music.album_id if music.album else None
        if album_id and music.album:
            album_lookup[album_id] = music.album

        days_played = set()
        for history_record in music.history.all():
            music_history_records_scanned += 1
            history_user = getattr(history_record, "history_user", None)
            if history_user is not None and history_user != user:
                continue
            history_end_date = getattr(history_record, "end_date", None)
            if history_end_date:
                if start_date and history_end_date < start_date:
                    continue
                if end_date and history_end_date > end_date:
                    continue
                play_time = _localize_datetime(history_end_date)
                if play_time:
                    days_played.add(play_time.date())

        for day_date in days_played:
            key = (album_id, day_date)
            if music not in music_by_album_day[key]:
                music_by_album_day[key].append(music)

    track_duration_cache = {}
    album_ids_with_music = list(album_lookup.keys())
    if album_ids_with_music:
        tracks_qs = Track.objects.filter(
            album_id__in=album_ids_with_music,
            duration_ms__isnull=False,
        ).values("album_id", "title", "duration_ms", "musicbrainz_recording_id")
        for track_data in tracks_qs:
            track_duration_cache[(track_data["album_id"], track_data["title"])] = (
                track_data["duration_ms"]
            )
            if track_data["musicbrainz_recording_id"]:
                track_duration_cache[
                    ("recording", track_data["musicbrainz_recording_id"])
                ] = track_data["duration_ms"]

    album_scores = {}
    if album_ids_with_music:
        for tracker in AlbumTracker.objects.filter(
            user=user, album_id__in=album_ids_with_music
        ).values("album_id", "score"):
            if tracker["score"] is not None:
                album_scores[tracker["album_id"]] = tracker["score"]

    entries = []
    for (album_id, day_date), album_music_entries in music_by_album_day.items():
        album = album_lookup.get(album_id)
        if genre_filters and album:
            album_genres = _coerce_genre_list(album.genres) if album.genres else []
            artist_genres = (
                _coerce_genre_list(album.artist.genres)
                if album.artist and album.artist.genres
                else []
            )
            all_genres_lower = {str(g).lower() for g in album_genres + artist_genres}
            if not all_genres_lower & set(genre_filters):
                continue
        entry = _build_music_album_entries(
            album_music_entries,
            album,
            day_date,
            user,
            track_duration_cache,
            album_scores,
        )
        if entry:
            entries.append(entry)

    return entries, music_history_records_scanned, len(music_by_album_day)


def _build_podcast_entries(user, podcast_history_records, podcasts_lookup):
    """Build history entries for podcasts from pre-fetched history records."""
    podcast_play_counts = {}
    for history_record in podcast_history_records:
        podcast = podcasts_lookup.get(history_record.podcast_id)
        if not podcast or not podcast.item:
            continue
        key = (podcast.item.media_id, podcast.item.source)
        podcast_play_counts[key] = podcast_play_counts.get(key, 0) + 1

    entries = []
    for history_record in podcast_history_records:
        podcast = podcasts_lookup.get(history_record.podcast_id)
        if not podcast:
            continue
        if not podcast.item:
            logger.warning("Skipping podcast entry %s without item", podcast.id)
            continue
        try:
            history_end_date = getattr(history_record, "end_date", None)
            if not history_end_date:
                continue
            played_at_local = _localize_datetime(history_end_date)
            if not played_at_local:
                continue

            show = None
            if podcast.episode:
                show = podcast.episode.show
            if not show:
                show = podcast.show

            show_podcast_uuid = show.podcast_uuid if show else None
            show_slug = (
                show.slug if show and show.slug else (show.title if show else "")
            )

            poster = settings.IMG_NONE
            if show and show.image:
                poster = show.image
            elif podcast.item.image:
                poster = podcast.item.image

            minutes_listened = podcast.progress or 0
            runtime_minutes = podcast.item.runtime_minutes or minutes_listened
            play_count = podcast_play_counts.get(
                (podcast.item.media_id, podcast.item.source), 1
            )

            entry = {
                "media_type": MediaTypes.PODCAST.value,
                "item": _serialize_item(podcast.item),
                "show": _serialize_show(show),
                "show_podcast_uuid": show_podcast_uuid,
                "website_url": podcast.episode.website_url
                if podcast.episode
                else "",
                "show_slug": show_slug,
                "poster": poster,
                "title": podcast.item.title,
                "display_title": podcast.item.title,
                "progress_display": f"{minutes_listened}m",
                "date_range_display": None,
                "episode_label": None,
                "episode_code": None,
                "played_at_local": played_at_local,
                **_entry_dates(history_record, added_from=podcast),
                "runtime_minutes": runtime_minutes,
                "runtime_display": helpers.minutes_to_hhmm(runtime_minutes)
                if runtime_minutes
                else None,
                "play_count": play_count,
                "instance_id": podcast.id,
                "entry_key": str(history_record.id),
            }
            _attach_entry_score(entry, podcast)
            entries.append(entry)
        except Exception:
            logger.exception(
                "Error processing podcast history record %s", history_record.id
            )
    return entries


def _build_game_entries(
    games,
    boardgames,
    game_logging_style,
    process_games,
    process_boardgames,
    genre_filters,
):
    """Build history entries for games and boardgames in sessions or repeats mode."""
    entries = []

    if game_logging_style == "sessions":
        if process_games:
            for game in games:
                if not (game.start_date or game.end_date):
                    continue
                if genre_filters and not {
                    str(g).lower() for g in _resolve_genres(game.item)
                } & set(genre_filters):
                    continue
                activity_dt = game.end_date or game.start_date or game.created_at
                played_at_local = _localize_datetime(activity_dt)
                if not played_at_local:
                    continue
                runtime_minutes = play_minutes(game.start_date, game.end_date, game.progress)
                start_local = (
                    _localize_datetime(game.start_date).date()
                    if game.start_date
                    else None
                )
                end_local = (
                    _localize_datetime(game.end_date).date()
                    if game.end_date
                    else played_at_local.date()
                )
                if not start_local:
                    start_local = end_local
                date_range_display = (
                    f"{formats.date_format(start_local, 'M j')} - "
                    f"{formats.date_format(end_local, 'M j')}"
                )
                genres = _resolve_genres(game.item)
                entry = {
                    "media_type": MediaTypes.GAME.value,
                    "item": _serialize_item(game.item),
                    "poster": game.item.image or settings.IMG_NONE,
                    "title": game.item.title,
                    "display_title": game.item.title,
                    "progress_display": _format_game_hours(int(runtime_minutes)),
                    "date_range_display": date_range_display,
                    "episode_label": None,
                    "episode_code": None,
                    "played_at_local": played_at_local,
                    **_entry_dates(game),
                    "runtime_minutes": runtime_minutes,
                    "runtime_display": helpers.minutes_to_hhmm(runtime_minutes)
                    if runtime_minutes
                    else None,
                    "instance_id": game.id,
                    "entry_key": str(game.id),
                }
                _attach_entry_score(entry, game)
                if genres:
                    entry["genres"] = genres
                entries.append(entry)

        if process_boardgames:
            for boardgame in boardgames:
                if not (boardgame.start_date or boardgame.end_date):
                    continue
                if genre_filters and not {
                    str(g).lower() for g in _resolve_genres(boardgame.item)
                } & set(genre_filters):
                    continue
                activity_dt = (
                    boardgame.end_date or boardgame.start_date or boardgame.created_at
                )
                played_at_local = _localize_datetime(activity_dt)
                if not played_at_local:
                    continue
                plays = boardgame.progress or 0
                runtime_minutes = play_minutes(
                    boardgame.start_date, boardgame.end_date,
                    boardgame_recorded_minutes(boardgame.item.runtime_minutes, plays),
                )
                start_local = (
                    _localize_datetime(boardgame.start_date).date()
                    if boardgame.start_date
                    else None
                )
                end_local = (
                    _localize_datetime(boardgame.end_date).date()
                    if boardgame.end_date
                    else played_at_local.date()
                )
                if not start_local:
                    start_local = end_local
                date_range_display = (
                    f"{formats.date_format(start_local, 'M j')} - "
                    f"{formats.date_format(end_local, 'M j')}"
                )
                progress_display = _format_boardgame_plays(plays)
                genres = _resolve_genres(boardgame.item)
                entry = {
                    "media_type": MediaTypes.BOARDGAME.value,
                    "item": _serialize_item(boardgame.item),
                    "poster": boardgame.item.image or settings.IMG_NONE,
                    "title": boardgame.item.title,
                    "display_title": boardgame.item.title,
                    "progress_display": progress_display,
                    "date_range_display": date_range_display,
                    "episode_label": None,
                    "episode_code": None,
                    "played_at_local": played_at_local,
                    **_entry_dates(boardgame),
                    "runtime_minutes": runtime_minutes,
                    "runtime_display": (
                        f"{progress_display} · {helpers.minutes_to_hhmm(runtime_minutes)}"
                        if runtime_minutes else progress_display
                    ),
                    "instance_id": boardgame.id,
                    "entry_key": str(boardgame.id),
                }
                _attach_entry_score(entry, boardgame)
                if genres:
                    entry["genres"] = genres
                entries.append(entry)

    else:
        # repeats style: spread playtime evenly across date range
        if process_games:
            for game in games:
                if not (game.start_date or game.end_date):
                    continue
                if genre_filters and not {
                    str(g).lower() for g in _resolve_genres(game.item)
                } & set(genre_filters):
                    continue
                total_minutes = play_minutes(game.start_date, game.end_date, game.progress)
                if total_minutes <= 0:
                    continue
                start_dt = game.start_date or game.end_date or game.created_at
                end_dt = game.end_date or game.start_date or game.created_at
                if not start_dt or not end_dt:
                    continue
                start_local = _localize_datetime(start_dt).date()
                end_local = _localize_datetime(end_dt).date()
                if start_local > end_local:
                    start_local, end_local = end_local, start_local
                day_count = max((end_local - start_local).days + 1, 1)
                base = total_minutes // day_count
                remainder = total_minutes % day_count
                date_range_display = (
                    f"{formats.date_format(start_local, 'M j')} - "
                    f"{formats.date_format(end_local, 'M j')}"
                )
                total_progress_display = _format_game_hours(int(total_minutes))
                genres = _resolve_genres(game.item)
                for offset in range(day_count):
                    day = start_local + timedelta(days=offset)
                    minutes_for_day = base + (1 if offset < remainder else 0)
                    day_dt = timezone.make_aware(
                        datetime.combine(day, datetime.min.time()),
                        timezone.get_current_timezone(),
                    )
                    if not game.progress:
                        minutes_for_day = elapsed_minutes(
                            game.start_date, game.end_date, range_start=day_dt,
                            range_end=day_dt + timedelta(days=1),
                        )
                    entry = {
                        "media_type": MediaTypes.GAME.value,
                        "item": _serialize_item(game.item),
                        "poster": game.item.image or settings.IMG_NONE,
                        "title": game.item.title,
                        "display_title": game.item.title,
                        "progress_display": total_progress_display,
                        "date_range_display": date_range_display,
                        "episode_label": None,
                        "episode_code": None,
                        "played_at_local": day_dt,
                        **_entry_dates(game),
                        "runtime_minutes": minutes_for_day,
                        "runtime_display": helpers.minutes_to_hhmm(minutes_for_day)
                        if minutes_for_day
                        else None,
                        "instance_id": game.id,
                        "entry_key": f"{game.id}-{day.strftime('%Y%m%d')}",
                    }
                    _attach_entry_score(entry, game)
                    if genres:
                        entry["genres"] = genres
                    entries.append(entry)

        if process_boardgames:
            for boardgame in boardgames:
                if not (boardgame.start_date or boardgame.end_date):
                    continue
                if genre_filters and not {
                    str(g).lower() for g in _resolve_genres(boardgame.item)
                } & set(genre_filters):
                    continue
                total_plays = boardgame.progress or 0
                recorded_minutes = boardgame_recorded_minutes(
                    boardgame.item.runtime_minutes, total_plays
                )
                if total_plays <= 0 and not elapsed_minutes(boardgame.start_date, boardgame.end_date):
                    continue
                start_dt = (
                    boardgame.start_date or boardgame.end_date or boardgame.created_at
                )
                end_dt = (
                    boardgame.end_date or boardgame.start_date or boardgame.created_at
                )
                if not start_dt or not end_dt:
                    continue
                start_local = _localize_datetime(start_dt).date()
                end_local = _localize_datetime(end_dt).date()
                if start_local > end_local:
                    start_local, end_local = end_local, start_local
                day_count = max((end_local - start_local).days + 1, 1)
                base = total_plays // day_count
                remainder = total_plays % day_count
                date_range_display = (
                    f"{formats.date_format(start_local, 'M j')} - "
                    f"{formats.date_format(end_local, 'M j')}"
                )
                total_progress_display = _format_boardgame_plays(total_plays)
                genres = _resolve_genres(boardgame.item)
                for offset in range(day_count):
                    day = start_local + timedelta(days=offset)
                    plays_for_day = base + (1 if offset < remainder else 0)
                    day_dt = timezone.make_aware(
                        datetime.combine(day, datetime.min.time()),
                        timezone.get_current_timezone(),
                    )
                    minutes_for_day = (recorded_minutes / day_count if recorded_minutes else
                        elapsed_minutes(boardgame.start_date, boardgame.end_date,
                                        range_start=day_dt, range_end=day_dt + timedelta(days=1)))
                    entry = {
                        "media_type": MediaTypes.BOARDGAME.value,
                        "item": _serialize_item(boardgame.item),
                        "poster": boardgame.item.image or settings.IMG_NONE,
                        "title": boardgame.item.title,
                        "display_title": boardgame.item.title,
                        "progress_display": total_progress_display,
                        "date_range_display": date_range_display,
                        "episode_label": None,
                        "episode_code": None,
                        "played_at_local": day_dt,
                        **_entry_dates(boardgame),
                        "runtime_minutes": minutes_for_day,
                        "runtime_display": " · ".join(filter(None, (
                            _format_boardgame_plays(plays_for_day) if plays_for_day else None,
                            helpers.minutes_to_hhmm(minutes_for_day) if minutes_for_day else None,
                        ))) or None,
                        "instance_id": boardgame.id,
                        "entry_key": f"{boardgame.id}-{day.strftime('%Y%m%d')}",
                    }
                    _attach_entry_score(entry, boardgame)
                    if genres:
                        entry["genres"] = genres
                    entries.append(entry)

    return entries


def build_history_days(
    user, filters=None, date_filters=None, logging_style_override=None
):
    """Build the list of grouped history entries for a user.

    Args:
        user: User instance
        filters: Optional dict of filter parameters:
            - album: Filter music entries by album_id
            - artist: Filter music entries by album__artist_id
            - tv: Filter episodes by related_season__related_tv_id
            - season: Filter episodes by related_season_id
            - person_source: Filter by credited person source (e.g. "tmdb", "openlibrary")
            - person_id: Filter by credited provider person ID
            - media_id: Filter entries by item media_id
            - source: Filter entries by item source
            - season_number: Filter episodes by season number (requires media_id/source)
            - podcast_show: Filter podcast plays by show id
            - genre: Filter by genre name (string)
            - media_type: Filter by media type (string: 'movie', 'tv', 'music', etc.)
        date_filters: Optional dict with 'start_date' and 'end_date' (date strings)
        logging_style_override: Optional override for game logging style ("sessions" or "repeats")
    """
    filters = filters or {}
    date_filters = date_filters or {}
    build_start = time.perf_counter()
    rss_kb_start = _get_rss_kb()
    entry_counts = {
        "episodes": 0,
        "movies": 0,
        "music": 0,
        "podcasts": 0,
        "games": 0,
        "boardgames": 0,
        "books": 0,
        "comics": 0,
        "manga": 0,
        "anime": 0,
        "videos": 0,
    }

    # Parse date filters
    start_date = None
    end_date = None
    if date_filters.get("start_date"):
        from django.utils import timezone as tz
        from django.utils.dateparse import parse_date

        parsed = parse_date(date_filters["start_date"])
        if parsed:
            start_date = tz.make_aware(datetime.combine(parsed, datetime.min.time()))
    if date_filters.get("end_date"):
        from django.utils import timezone as tz
        from django.utils.dateparse import parse_date

        parsed = parse_date(date_filters["end_date"])
        if parsed:
            end_date = tz.make_aware(datetime.combine(parsed, datetime.max.time()))
    if logging_style_override not in ("sessions", "repeats"):
        logging_style_override = None
    game_logging_style = logging_style_override or getattr(
        user, "game_logging_style", "repeats"
    )

    logger.info(
        "history_build_start user_id=%s filters=%s date_filters=%s logging_style=%s",
        user.id,
        filters,
        date_filters,
        game_logging_style,
    )

    media_type_filter = expand_history_media_types(filters.get("media_type")) or set()
    target_media_id = filters.get("media_id")
    target_source = filters.get("source")
    season_number_filter = filters.get("season_number")
    podcast_show_filter = filters.get("podcast_show")
    person_source_filter = filters.get("person_source")
    person_id_filter = filters.get("person_id")
    reading_media_types = {
        MediaTypes.BOOK.value,
        MediaTypes.COMIC.value,
        MediaTypes.MANGA.value,
    }
    if target_media_id is not None:
        target_media_id = str(target_media_id)
    if target_source is not None:
        target_source = str(target_source)
    if person_source_filter is not None:
        person_source_filter = str(person_source_filter)
    if person_id_filter is not None:
        person_id_filter = str(person_id_filter)

    # Single-item filtered requests (per-entry "History" view) also surface
    # records with no date at all, grouped into a trailing "Unknown date"
    # section. The unfiltered global history page never does this.
    include_undated = bool(filters.get("episode_identity") or (target_media_id and target_source))

    # Decide which categories are needed before creating any querysets. This
    # is important for API type filters: pagination is over days, so building
    # every category before slicing defeats the filter's purpose.
    has_music_filter = bool(filters.get("album") or filters.get("artist"))
    has_tv_filter = bool(
        filters.get("tv") or filters.get("season") or season_number_filter is not None
    )
    has_podcast_filter = bool(podcast_show_filter)
    has_person_filter = bool(person_source_filter and person_id_filter)
    process_all = not (
        has_music_filter
        or has_tv_filter
        or has_podcast_filter
        or has_person_filter
        or media_type_filter
    )
    process_episodes = (
        process_all
        or has_tv_filter
        or has_person_filter
        or bool(
            media_type_filter
            & {
                MediaTypes.TV.value,
                MediaTypes.SEASON.value,
                MediaTypes.EPISODE.value,
            },
        )
    )
    process_movies = (
        process_all or has_person_filter or MediaTypes.MOVIE.value in media_type_filter
    )
    process_reading = (
        process_all
        or has_person_filter
        or bool(
            media_type_filter
            & {
                MediaTypes.BOOK.value,
                MediaTypes.COMIC.value,
                MediaTypes.MANGA.value,
                MediaTypes.ANIME.value,
            },
        )
    )
    process_music = (
        process_all or has_music_filter or MediaTypes.MUSIC.value in media_type_filter
    )
    process_podcasts = (
        process_all
        or has_podcast_filter
        or MediaTypes.PODCAST.value in media_type_filter
    )
    process_games = process_all or MediaTypes.GAME.value in media_type_filter
    process_boardgames = process_all or MediaTypes.BOARDGAME.value in media_type_filter

    # --- Fetch querysets ---
    episodes_start = time.perf_counter()
    episodes = (
        _fetch_episode_data(
            user,
            filters,
            start_date,
            end_date,
            media_type_filter,
            target_media_id,
            target_source,
            season_number_filter,
            person_source_filter,
            person_id_filter,
            include_undated,
        )
        if process_episodes
        else []
    )
    logger.info(
        "history_build_episodes user_id=%s count=%s elapsed_ms=%.2f",
        user.id,
        len(episodes),
        (time.perf_counter() - episodes_start) * 1000,
    )

    movies_start = time.perf_counter()
    movies, movie_play_map = (
        _fetch_movie_data(
            user,
            filters,
            start_date,
            end_date,
            media_type_filter,
            target_media_id,
            target_source,
            person_source_filter,
            person_id_filter,
            include_undated,
        )
        if process_movies
        else (Movie.objects.none(), {})
    )
    logger.info(
        "history_build_movies user_id=%s play_map=%s elapsed_ms=%.2f",
        user.id,
        len(movie_play_map),
        (time.perf_counter() - movies_start) * 1000,
    )

    games_start = time.perf_counter()
    games = Game.objects.none()
    boardgames = BoardGame.objects.none()
    if process_games:
        games = (
            Game.objects.filter(user=user)
            .select_related("item")
            .defer(*history_deferred_item_fields("item"))
            .order_by("-end_date", "-created_at")
        )
    if process_boardgames:
        boardgames = (
            BoardGame.objects.filter(user=user)
            .select_related("item")
            .defer(*history_deferred_item_fields("item"))
            .order_by("-end_date", "-created_at")
        )
    if target_media_id and target_source:
        if MediaTypes.GAME.value in media_type_filter:
            games = games.filter(
                item__media_id=target_media_id, item__source=target_source
            )
        if MediaTypes.BOARDGAME.value in media_type_filter:
            boardgames = boardgames.filter(
                item__media_id=target_media_id, item__source=target_source
            )
    if start_date:
        if game_logging_style == "repeats":
            range_filter = models.Q(end_date__gte=start_date) | models.Q(start_date__gte=start_date)
        else:
            range_filter = models.Q(end_date__gte=start_date) | (
                models.Q(end_date__isnull=True) & models.Q(start_date__gte=start_date)
            )
        games = games.filter(range_filter)
        boardgames = boardgames.filter(range_filter)
    if end_date:
        if game_logging_style == "repeats":
            range_filter = models.Q(start_date__lte=end_date) | models.Q(end_date__lte=end_date)
        else:
            range_filter = models.Q(end_date__lte=end_date) | (
                models.Q(end_date__isnull=True) & models.Q(start_date__lte=end_date)
            )
        games = games.filter(range_filter)
        boardgames = boardgames.filter(range_filter)

    music_start = time.perf_counter()
    music_entries = Music.objects.none()
    if process_music:
        music_entries = (
            Music.objects.filter(user=user, end_date__isnull=False)
            .select_related("item", "album", "album__artist", "track")
            .defer(*history_deferred_item_fields("item"))
            .order_by("-end_date")
        )
    if filters.get("album"):
        music_entries = music_entries.filter(album_id=filters["album"])
    if filters.get("artist"):
        music_entries = music_entries.filter(album__artist_id=filters["artist"])
    if (
        target_media_id
        and target_source
        and MediaTypes.MUSIC.value in media_type_filter
    ):
        music_entries = music_entries.filter(
            item__media_id=target_media_id,
            item__source=target_source,
        )

    podcast_start = time.perf_counter()
    podcast_history_records = []
    podcasts_lookup = {}
    if process_podcasts:
        podcast_history_records = PodcastPlay.objects.filter(
            podcast__user=user,
            end_date__isnull=False,
        ).order_by("-end_date")
    if process_podcasts and start_date:
        podcast_history_records = podcast_history_records.filter(
            end_date__gte=start_date
        )
    if process_podcasts and end_date:
        podcast_history_records = podcast_history_records.filter(end_date__lte=end_date)
    if process_podcasts and podcast_show_filter:
        podcast_history_records = podcast_history_records.filter(
            podcast__show_id=podcast_show_filter
        )
    podcast_ids = (
        list(set(podcast_history_records.values_list("podcast_id", flat=True)))
        if process_podcasts
        else []
    )
    if process_podcasts and podcast_ids:
        podcasts_lookup = {
            p.id: p
            for p in Podcast.objects.filter(
                id__in=podcast_ids, user=user
            )
            .select_related("item", "episode", "episode__show", "show")
            .defer(*history_deferred_item_fields("item"))
        }
    if (
        target_media_id
        and target_source
        and MediaTypes.PODCAST.value in media_type_filter
        and not podcast_show_filter
    ):
        podcast_history_records = [
            record
            for record in podcast_history_records
            if (
                (pod := podcasts_lookup.get(record.podcast_id))
                and pod.item
                and str(pod.item.media_id) == target_media_id
                and str(pod.item.source) == target_source
            )
        ]

    genre_filter = filters.get("genre")
    implied_genre_filter = filters.get("implied_genre")
    genre_filters = (
        [g.strip().lower() for g in genre_filter.split(",") if g.strip()]
        if genre_filter
        else []
    )
    implied_genre_filters = (
        [g.strip().lower() for g in implied_genre_filter.split(",") if g.strip()]
        if implied_genre_filter
        else []
    )
    genre_cache = {}

    def matches_genre(media_entry, media_type):
        """Check if media entry matches genre filter by checking metadata."""
        if not genre_filters:
            return True
        cache_key = None
        if media_type == MediaTypes.EPISODE.value and hasattr(
            media_entry, "related_season"
        ):
            if (
                hasattr(media_entry.related_season, "related_tv")
                and media_entry.related_season.related_tv
            ):
                tv_show = media_entry.related_season.related_tv
                if hasattr(tv_show, "item") and tv_show.item:
                    cache_key = (
                        MediaTypes.TV.value,
                        tv_show.item.media_id,
                        tv_show.item.source,
                    )
        elif hasattr(media_entry, "item") and media_entry.item:
            cache_key = (media_type, media_entry.item.media_id, media_entry.item.source)
        if cache_key and cache_key in genre_cache:
            return genre_cache[cache_key] is True
        try:
            from app.statistics import (
                _coerce_genre_list,
                _get_media_metadata_for_statistics,
            )

            if media_type == MediaTypes.EPISODE.value and hasattr(
                media_entry, "related_season"
            ):
                if (
                    hasattr(media_entry.related_season, "related_tv")
                    and media_entry.related_season.related_tv
                ):
                    metadata = _get_media_metadata_for_statistics(
                        media_entry.related_season.related_tv
                    )
                else:
                    metadata = None
            else:
                metadata = _get_media_metadata_for_statistics(media_entry)
            if not metadata:
                if cache_key:
                    genre_cache[cache_key] = False
                return False
            genres = []
            details = metadata.get("details") if isinstance(metadata, dict) else None
            if isinstance(details, dict):
                genres_raw = details.get("genres", [])
                if genres_raw:
                    genres = _coerce_genre_list(genres_raw)
            if not genres:
                genres_raw = metadata.get("genres", [])
                if genres_raw:
                    genres = _coerce_genre_list(genres_raw)
            matches = bool({str(g).lower() for g in genres} & set(genre_filters))
            if cache_key:
                genre_cache[cache_key] = matches
        except Exception as e:
            logger.debug("Error checking genre for %s: %s", media_entry, e)
            if cache_key:
                genre_cache[cache_key] = False
            return False
        else:
            return matches

    def entry_matches_implied_genre(entry):
        """Check if a built entry matches the implied-genre filter."""
        if not implied_genre_filters:
            return True
        item = entry.get("item") or {}
        if isinstance(item, dict):
            implied_genres = item.get("implied_genres") or []
        else:
            implied_genres = getattr(item, "implied_genres", None) or []
        entry_implied_genres = entry.get("implied_genres") or implied_genres
        return bool(
            {str(genre).lower() for genre in entry_implied_genres}
            & set(implied_genre_filters),
        )

    # --- Build entries per media type ---
    entries = []

    if (
        process_all
        or has_tv_filter
        or has_person_filter
        or bool(
            media_type_filter
            & {
                MediaTypes.TV.value,
                MediaTypes.SEASON.value,
                MediaTypes.EPISODE.value,
            },
        )
    ):
        episode_keys = [
            (
                getattr(ep.item, "media_id", None),
                getattr(ep.item, "source", None),
                getattr(ep.item, "season_number", None),
                getattr(ep.item, "episode_number", None),
                getattr(ep.item, "library_media_type", None),
            )
            for ep in episodes
            if getattr(ep, "item", None)
        ]
        episode_keys = [k for k in episode_keys if all(k[:4])]
        episode_title_map = {}
        if episode_keys:
            media_ids = {k[0] for k in episode_keys}
            sources = {k[1] for k in episode_keys}
            season_numbers = {k[2] for k in episode_keys}
            episode_numbers = {k[3] for k in episode_keys}
            library_media_types = {k[4] for k in episode_keys}
            # Only the key and the title are used, and there is one row per
            # episode played, so selecting whole items here would reintroduce
            # the cost the deferred fetch above removes.
            for row in (
                Item.objects.filter(
                    media_type=MediaTypes.EPISODE.value,
                    media_id__in=media_ids,
                    source__in=sources,
                    season_number__in=season_numbers,
                    episode_number__in=episode_numbers,
                    library_media_type__in=library_media_types,
                )
                .exclude(title__isnull=True)
                .exclude(title="")
                .values_list(
                    "media_id",
                    "source",
                    "season_number",
                    "episode_number",
                    "library_media_type",
                    "title",
                )
            ):
                key = row[:5]
                if key not in episode_title_map:
                    episode_title_map[key] = row[5]
        episode_bound_items = history_bound_items(episodes)
        for episode in episodes:
            if genre_filters and not matches_genre(episode, MediaTypes.EPISODE.value):
                continue
            entry = _build_episode_entry(episode, episode_title_map, episode_bound_items)
            if entry:
                if include_undated and not episode.end_date and not episode.start_date:
                    entry["played_at_local"] = None
                entries.append(entry)
                entry_counts["episodes"] += 1

    if process_all or has_person_filter or MediaTypes.MOVIE.value in media_type_filter:
        bound_items = history_bound_items(movies)
        for movie in movies:
            if genre_filters and not matches_genre(movie, MediaTypes.MOVIE.value):
                continue
            entry = _build_movie_entry(movie, bound_items)
            if not entry:
                continue
            if include_undated and not movie.history_end and not movie.history_start:
                entry["played_at_local"] = None
            if not movie.history_play_id:
                key = (movie.item.media_id, movie.item.source)
                entry["play_count"] = movie_play_map.get(key) or getattr(movie, "repeats", None) or 1
            entries.append(entry)
            entry_counts["movies"] += 1

    if process_all or MediaTypes.VIDEO.value in media_type_filter:
        from app.models import VideoPlay

        plays = (
            VideoPlay.objects.filter(video__user=user)
            .select_related("video__item__video_game_tag")
            .defer(*history_deferred_item_fields("video__item"))
        )
        if start_date:
            plays = plays.filter(end_date__gte=start_date)
        if end_date:
            plays = plays.filter(end_date__lte=end_date)
        if target_media_id:
            plays = plays.filter(video__item__media_id=target_media_id)
        for play in plays:
            entry = _build_video_play_entry(play)
            if entry:
                entries.append(entry)
                entry_counts["videos"] += 1

    reading_entries = (
        _build_reading_entries(
            user,
            filters,
            start_date,
            end_date,
            media_type_filter,
            target_media_id,
            target_source,
            person_source_filter,
            person_id_filter,
            genre_filters,
            reading_media_types,
            process_all=process_all,
            include_undated=include_undated,
        )
        if process_reading
        else []
    )
    for entry in reading_entries:
        entries.append(entry)
        mt = entry["media_type"]
        if mt == MediaTypes.BOOK.value:
            entry_counts["books"] += 1
        elif mt == MediaTypes.COMIC.value:
            entry_counts["comics"] += 1
        elif mt == MediaTypes.MANGA.value:
            entry_counts["manga"] += 1
        elif mt == MediaTypes.ANIME.value:
            entry_counts["anime"] += 1

    if process_all or has_music_filter or MediaTypes.MUSIC.value in media_type_filter:
        music_entry_list, music_history_records_scanned, music_album_day_groups = (
            _build_music_entries(
                user, music_entries, genre_filters, start_date, end_date
            )
        )
        entries.extend(music_entry_list)
        entry_counts["music"] = len(music_entry_list)
        logger.info(
            "history_build_music user_id=%s history_records_scanned=%s "
            "album_day_groups=%s entries=%s elapsed_ms=%.2f",
            user.id,
            music_history_records_scanned,
            music_album_day_groups,
            entry_counts["music"],
            (time.perf_counter() - music_start) * 1000,
        )

    if (
        process_all
        or has_podcast_filter
        or MediaTypes.PODCAST.value in media_type_filter
    ):
        podcast_entry_list = _build_podcast_entries(
            user, podcast_history_records, podcasts_lookup
        )
        entries.extend(podcast_entry_list)
        entry_counts["podcasts"] = len(podcast_entry_list)
        logger.info(
            "history_build_podcasts user_id=%s podcast_ids=%s entries=%s elapsed_ms=%.2f",
            user.id,
            len(podcast_ids),
            entry_counts["podcasts"],
            (time.perf_counter() - podcast_start) * 1000,
        )

    process_games = process_all or MediaTypes.GAME.value in media_type_filter
    process_boardgames = process_all or MediaTypes.BOARDGAME.value in media_type_filter
    if process_games or process_boardgames:
        for entry in _build_game_entries(
            games,
            boardgames,
            game_logging_style,
            process_games,
            process_boardgames,
            genre_filters,
        ):
            if game_logging_style == "repeats" and (
                (start_date and entry["played_at_local"].date() < start_date.date())
                or (end_date and entry["played_at_local"].date() > end_date.date())
            ):
                continue
            entries.append(entry)
            if entry["media_type"] == MediaTypes.GAME.value:
                entry_counts["games"] += 1
            else:
                entry_counts["boardgames"] += 1
        logger.info(
            "history_build_games user_id=%s entries_games=%s "
            "entries_boardgames=%s logging_style=%s elapsed_ms=%.2f",
            user.id,
            entry_counts["games"],
            entry_counts["boardgames"],
            game_logging_style,
            (time.perf_counter() - games_start) * 1000,
        )

    # --- Post-process: genre filter, sort, group by day ---
    if implied_genre_filters:
        entries = [e for e in entries if entry_matches_implied_genre(e)]

    if genre_any := filters.get("genre_any"):
        names = history_genre_names(genre_any)
        entries = [entry for entry in entries if history_entry_matches_genres(entry, names)]

    undated_entries = [e for e in entries if e["played_at_local"] is None]
    entries = [e for e in entries if e["played_at_local"] is not None]

    entries.sort(key=history_entry_sort_key, reverse=True)

    grouped_entries = defaultdict(list)
    for entry in entries:
        grouped_entries[entry["played_at_local"].date()].append(entry)

    history_days = []
    for _, day_entries in sorted(
        grouped_entries.items(), key=lambda x: x[0], reverse=True
    ):
        day_entries.sort(key=history_entry_sort_key, reverse=True)
        first_entry_time = day_entries[0]["played_at_local"]
        total_minutes = sum(e["runtime_minutes"] or 0 for e in day_entries)
        history_days.append(
            {
                "date": first_entry_time.date(),
                "weekday": formats.date_format(first_entry_time, "l"),
                "date_display": formats.date_format(first_entry_time, "F j, Y"),
                "entries": day_entries,
                "total_minutes": total_minutes,
                "total_runtime_display": helpers.minutes_to_hhmm(total_minutes)
                if total_minutes
                else "0min",
            },
        )

    if undated_entries:
        undated_entries.sort(key=lambda e: e.get("instance_id") or 0, reverse=True)
        total_minutes = sum(e["runtime_minutes"] or 0 for e in undated_entries)
        history_days.append(
            {
                "date": None,
                "weekday": "Unknown",
                "date_display": "Unknown date",
                "entries": undated_entries,
                "total_minutes": total_minutes,
                "total_runtime_display": helpers.minutes_to_hhmm(total_minutes)
                if total_minutes
                else "0min",
            },
        )

    rss_kb_end = _get_rss_kb()
    rss_kb_delta = (
        rss_kb_end - rss_kb_start
        if rss_kb_start is not None and rss_kb_end is not None
        else None
    )
    logger.info(
        "history_build_end user_id=%s entries=%s history_days=%s entry_counts=%s "
        "elapsed_ms=%.2f rss_kb_start=%s rss_kb_end=%s rss_kb_delta=%s",
        user.id,
        len(entries),
        len(history_days),
        entry_counts,
        (time.perf_counter() - build_start) * 1000,
        rss_kb_start,
        rss_kb_end,
        rss_kb_delta,
    )

    return history_days
