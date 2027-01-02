"""Every movie and episode play of a user, as one list (#2785)."""

from django.db.models import Exists, OuterRef, Q

from app.models import (
    DeletedEntry,
    Episode,
    MediaTypes,
    Movie,
    MoviePlay,
    Season,
    Status,
)

MOVIE = MediaTypes.MOVIE.value
EPISODE = MediaTypes.EPISODE.value
TV = MediaTypes.TV.value
SEASON = MediaTypes.SEASON.value


def _movie_plays(user):
    return MoviePlay.objects.filter(movie__user=user).select_related("movie__item")


def _bare_movies(user):
    """Movies finished without a play row: the tracker itself is the play."""
    return (
        Movie.objects.filter(
            Q(status=Status.COMPLETED.value) | Q(end_date__isnull=False),
            ~Exists(MoviePlay.objects.filter(movie_id=OuterRef("pk"))),
            user=user,
        )
        .select_related("item")
    )


def _episodes(user):
    return Episode.objects.filter(related_season__user=user).select_related(
        "item", "related_season__item"
    )


def _row(item, media_type, end_date, record_id, record_type, **extra):
    return {
        "media_type": media_type,
        "source": item.source,
        "media_id": item.media_id,
        "library_media_type": item.library_media_type,
        "season_number": None,
        "episode_number": None,
        "end_date": end_date,
        "consumption_id": record_id,
        "record_type": record_type,
        "external_id": None,
        **extra,
    }


def _movie_play_row(play):
    return _row(
        play.movie.item,
        MOVIE,
        play.end_date,
        play.pk,
        "movie_play",
        external_id=play.external_id,
    )


def _bare_movie_row(movie):
    return _row(movie.item, MOVIE, movie.end_date, movie.pk, MOVIE)


def _in_library(episodes, library):
    """Narrow to one library. A show's seasons are the anime one or the TV one."""
    if not library:
        return episodes
    anime = Q(related_season__item__library_media_type=MediaTypes.ANIME.value)
    return episodes.filter(anime if library == MediaTypes.ANIME.value else ~anime)


def _episode_row(episode):
    show = episode.related_season.item
    row = _row(
        show,
        EPISODE,
        episode.end_date,
        episode.pk,
        EPISODE,
        season_number=show.season_number,
        episode_number=episode.item.episode_number,
        external_id=episode.external_id,
    )
    if row["library_media_type"] != MediaTypes.ANIME.value:
        row["library_media_type"] = TV
    return row


def title_plays(user, media_type, source, media_id, kwargs, library=""):
    """Return the plays of one movie or one episode."""
    if media_type == MOVIE:
        title = {"item__source": source, "item__media_id": media_id}
        if library:
            title["item__library_media_type"] = library
        movie_title = {f"movie__{key}": value for key, value in title.items()}
        return [
            *map(_movie_play_row, _movie_plays(user).filter(**movie_title)),
            *map(_bare_movie_row, _bare_movies(user).filter(**title)),
        ]
    episodes = _episodes(user).filter(
        related_season__item__source=source,
        related_season__item__media_id=media_id,
        related_season__item__season_number=kwargs["season_number"],
        item__episode_number=kwargs["episode_number"],
    )
    return [_episode_row(episode) for episode in _in_library(episodes, library)]


def latest(rows):
    """Return the most recent of a title's plays."""
    return max(
        rows,
        key=lambda row: (
            row["end_date"] is not None,
            row["end_date"].timestamp() if row["end_date"] else 0,
            row["consumption_id"],
        ),
    )


def is_watched(user, media_type, source, media_id, kwargs, library=""):
    """Whether the user has finished this movie or episode at least once."""
    if media_type == MOVIE:
        return bool(title_plays(user, media_type, source, media_id, kwargs, library))
    watched = _episodes(user).filter(
        related_season__item__source=source,
        related_season__item__media_id=media_id,
        related_season__item__season_number=kwargs["season_number"],
        item__episode_number=kwargs["episode_number"],
        status=Status.COMPLETED.value,
    )
    return _in_library(watched, library).exists()


def changed_titles(user, since):
    """Return the ``(media_type, source, media_id)`` titles changed since then.

    ``media_type`` is ``movie`` or ``tv``. A title whose plays were all removed
    is included, so a client can drop them.
    """
    movies = Movie.objects.filter(
        Q(updated_at__gte=since)
        | Q(pk__in=MoviePlay.objects.filter(created_at__gte=since).values("movie_id")),
        user=user,
    ).values_list("item__source", "item__media_id")
    titles = {(MOVIE, source, media_id) for source, media_id in movies}

    # A new or edited episode play does not always move its season.
    episode_ids = Episode.history.model.objects.filter(history_date__gte=since)
    seasons = Season.objects.filter(
        Q(updated_at__gte=since)
        | Q(
            pk__in=Episode.objects.filter(
                Q(created_at__gte=since) | Q(pk__in=episode_ids.values("id")),
            ).values("related_season_id"),
        ),
        user=user,
    ).values_list("item__source", "item__media_id")
    titles |= {(TV, source, media_id) for source, media_id in seasons}

    removed = DeletedEntry.objects.filter(
        user=user,
        deleted_at__gte=since,
        media_type__in=(MOVIE, TV, SEASON),
    ).values_list("media_type", "source", "media_id")
    titles |= {
        (MOVIE if media_type == MOVIE else TV, source, media_id)
        for media_type, source, media_id in removed
    }
    return sorted(titles)


def _ids(queryset, prefix, titles, media_type):
    """Narrow a play queryset to the changed titles of one kind."""
    by_source = {}
    for kind, source, media_id in titles:
        if kind == media_type:
            by_source.setdefault(source, []).append(media_id)
    if not by_source:
        return queryset.none()
    condition = Q()
    for source, media_ids in by_source.items():
        condition |= Q(
            **{f"{prefix}source": source, f"{prefix}media_id__in": media_ids}
        )
    return queryset.filter(condition)


def page(user, titles, limit, offset):
    """Return ``(count, rows)``: one stable page across all three kinds of play.

    ``titles`` is ``None`` for every play, else the result of ``changed_titles``.
    """
    sources = [
        (_movie_plays(user), "movie__item__", MOVIE, _movie_play_row),
        (_bare_movies(user), "item__", MOVIE, _bare_movie_row),
        (_episodes(user), "related_season__item__", TV, _episode_row),
    ]
    count, rows = 0, []
    for everything, prefix, media_type, to_row in sources:
        matching = (
            everything
            if titles is None
            else _ids(everything, prefix, titles, media_type)
        )
        queryset = matching.order_by("pk")
        size = queryset.count()
        start = max(offset - count, 0)
        wanted = limit - len(rows)
        if wanted > 0 and start < size:
            rows.extend(map(to_row, queryset[start : start + wanted]))
        count += size
    return count, rows
