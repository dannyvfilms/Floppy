"""Sync IMDB's public aggregate ratings for movies, shows, and episodes.

Movies/shows already carry their IMDB id in ``provider_external_ids["imdb_id"]``
(resolved by TMDB). This module downloads IMDB's public ``title.ratings``
dataset filtered to those ids, and separately uses the public
``title.episode`` dataset to resolve each show's per-episode tconsts (by
season/episode number) so their ratings can be looked up too — no extra API
calls needed for either step.
"""

from __future__ import annotations

import logging

from django.db.models import Case, Count, Min, OuterRef, Q, Subquery, Value, When
from django.db.models.fields.json import KT

from app.models import Item, MediaTypes

logger = logging.getLogger(__name__)

_SHOW_MEDIA_TYPES = (MediaTypes.TV.value, MediaTypes.ANIME.value)

# The sync reads and writes only these columns. Loading whole Items also decodes
# watch_providers (TMDB's availability for every region, ~146 KiB a title), which
# held the task at a ~529 MiB high-water mark on a 1,400-title library.
_RATING_FIELDS = ("imdb_rating", "imdb_rating_count")


def _chunks(values, size=500):
    """Yield lists of at most ``size`` values (SQLite bound-variable limit)."""
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start : start + size]


def sync_movie_and_show_ratings() -> int:
    """Update imdb_rating/imdb_rating_count for movies and shows with a known imdb id.

    Returns the number of Items updated.
    """
    from app.providers import imdb_datasets

    items = list(
        Item.objects.filter(
            media_type__in=(MediaTypes.MOVIE.value, *_SHOW_MEDIA_TYPES),
            provider_external_ids__has_key="imdb_id",
        ).only("provider_external_ids", "imdb_rating_tconst", *_RATING_FIELDS),
    )
    if not items:
        return 0

    tconsts = {item.provider_external_ids["imdb_id"] for item in items}

    try:
        ratings = imdb_datasets.download_ratings(tconsts)
    except Exception:
        logger.warning("imdb_ratings: failed to download title ratings", exc_info=True)
        return 0

    updated = []
    for item in items:
        subject = item.provider_external_ids["imdb_id"]
        rating = ratings.get(subject)
        if rating is None:
            continue
        average_rating, num_votes = rating
        if (
            item.imdb_rating == average_rating
            and item.imdb_rating_count == num_votes
            and item.imdb_rating_tconst == subject
        ):
            continue
        item.imdb_rating_tconst = subject
        item.imdb_rating = average_rating
        item.imdb_rating_count = num_votes
        updated.append(item)

    if updated:
        Item.objects.bulk_update(
            updated,
            ["imdb_rating", "imdb_rating_count", "imdb_rating_tconst"],
            batch_size=500,
        )
        logger.info("imdb_ratings: updated %d movie/show ratings", len(updated))

    return len(updated)


def sync_episode_ratings() -> int:
    """Update public episode scores and their rating subjects without changing IDs."""
    from app.providers import imdb_datasets
    from app.services.episode_matching import episode_imdb_ids

    anime_bucket = Case(
        When(
            Q(media_type=MediaTypes.ANIME.value)
            | Q(library_media_type=MediaTypes.ANIME.value),
            then=Value(True),
        ),
        default=Value(False),
    )
    parents = (
        Item.objects.filter(
            media_type__in=_SHOW_MEDIA_TYPES,
            source=OuterRef("source"),
            media_id=OuterRef("media_id"),
            provider_external_ids__has_key="imdb_id",
        )
        .annotate(anime_bucket=anime_bucket)
        .filter(anime_bucket=OuterRef("anime_bucket"))
        .order_by()
        .values("source", "media_id")
        .annotate(
            count=Count(KT("provider_external_ids__imdb_id"), distinct=True),
            subject=Min(KT("provider_external_ids__imdb_id")),
        )
        .filter(count=1)
        .values("subject")
    )
    episodes = list(
        Item.objects.filter(media_type=MediaTypes.EPISODE.value)
        .annotate(anime_bucket=anime_bucket, parent_tconst=Subquery(parents))
        .filter(
            Q(parent_tconst__isnull=False, episode_order_id__isnull=True)
            | (Q(source__in=("tmdb", "tvdb")) & ~Q(provider_episode_id=""))
            | Q(imdb_rating_match="provider")
        )
        .only(
            "source",
            "media_id",
            "season_number",
            "episode_number",
            "episode_order_id",
            "provider_episode_id",
            "library_media_type",
            "imdb_rating_tconst",
            "imdb_rating_match",
            *_RATING_FIELDS,
        )
    )
    if not episodes:
        return 0

    verified = episode_imdb_ids(item for item in episodes if item.provider_episode_id)
    parent_ids = {
        item.parent_tconst
        for item in episodes
        if item.parent_tconst
        and item.episode_order_id is None
        and verified.get(item.pk, (None, False)) == (None, False)
    }
    episode_map = {}
    if parent_ids:
        try:
            episode_map = imdb_datasets.download_episode_map(parent_ids)
        except Exception:
            logger.warning(
                "imdb_ratings: failed to download episode map", exc_info=True
            )
    targets = {}
    for item in episodes:
        subject, conflict = verified.get(item.pk, (None, False))
        if subject or conflict:
            targets[item.pk] = (subject, "provider")
        elif item.episode_order_id is None:
            positions = episode_map.get(item.parent_tconst, {})
            position = (item.season_number, item.episode_number)
            if position in positions:
                targets[item.pk] = (positions[position], "position")
        if item.imdb_rating_match == "provider" and item.pk not in targets:
            # Successful catalog updates may withdraw a previously published IMDb ID.
            targets[item.pk] = (None, "provider")

    tconsts = {subject for subject, _ in targets.values() if subject}
    ratings = {}
    if tconsts:
        try:
            ratings = imdb_datasets.download_ratings(tconsts)
        except Exception:
            logger.warning(
                "imdb_ratings: failed to download episode title ratings", exc_info=True
            )

    updated = []
    changed_ratings = 0
    for item in episodes:
        if item.pk not in targets:
            continue
        subject, method = targets[item.pk]
        rating = ratings.get(subject)
        if rating is None:
            if subject and subject == item.imdb_rating_tconst:
                # Keep the same subject's score if the ratings download is unavailable.
                rating = (item.imdb_rating, item.imdb_rating_count)
            elif subject and method == "position" and not item.imdb_rating_tconst:
                continue
            else:
                # A conflict or a different rating subject invalidates the old score.
                rating = (None, None)
                subject = method = None
        old_rating = (item.imdb_rating, item.imdb_rating_count)
        if old_rating == rating and (
            item.imdb_rating_tconst,
            item.imdb_rating_match,
        ) == (subject, method):
            continue
        changed_ratings += int(old_rating != rating)
        item.imdb_rating, item.imdb_rating_count = rating
        item.imdb_rating_tconst, item.imdb_rating_match = subject, method
        updated.append(item)

    if updated:
        Item.objects.bulk_update(
            updated,
            [*_RATING_FIELDS, "imdb_rating_tconst", "imdb_rating_match"],
            batch_size=500,
        )
        logger.info("imdb_ratings: updated %d episode ratings", changed_ratings)
    return changed_ratings


def sync_season_ratings() -> int:
    """Derive season imdb_rating/imdb_rating_count from their episodes' ratings.

    IMDB's public dataset has no season-granular title id, so a season's rating
    is instead computed locally as a vote-weighted average of its episode
    Items' ratings (synced separately by sync_episode_ratings) and written
    back onto the season's Item row.

    Returns the number of Items updated.
    """
    # Item.save() defaults library_media_type to media_type when it was never
    # set explicitly, so an episode/season pair in the same (non-anime) bucket
    # can carry different raw values ("episode" vs "season"). Group by whether
    # the bucket is the anime one instead of by the raw stored value, mirroring
    # api.helpers.resolve_item_queryset's "anime vs everything else" split.
    # One pass over the rated episodes, grouped per (show, bucket, season).
    totals = {}
    for media_id, source, library_media_type, season_number, rating, count in (
        Item.objects.filter(
            media_type=MediaTypes.EPISODE.value,
            imdb_rating_count__isnull=False,
            imdb_rating__isnull=False,
            season_number__isnull=False,
        )
        .values_list(
            "media_id",
            "source",
            "library_media_type",
            "season_number",
            "imdb_rating",
            "imdb_rating_count",
        )
        .iterator(chunk_size=2000)
    ):
        key = (
            media_id,
            source,
            library_media_type == MediaTypes.ANIME.value,
            season_number,
        )
        weighted_sum, vote_count = totals.get(key, (0.0, 0))
        totals[key] = (weighted_sum + rating * count, vote_count + count)
    if not totals:
        return 0

    updated = []
    media_ids = {key[0] for key in totals}
    for media_id_chunk in _chunks(media_ids):
        season_items = Item.objects.filter(
            media_id__in=media_id_chunk,
            media_type=MediaTypes.SEASON.value,
            season_number__isnull=False,
        ).only(
            "media_id", "source", "library_media_type", "season_number", *_RATING_FIELDS
        )
        for season_item in season_items.iterator(chunk_size=2000):
            weighted_sum, vote_count = totals.get(
                (
                    season_item.media_id,
                    season_item.source,
                    season_item.library_media_type == MediaTypes.ANIME.value,
                    season_item.season_number,
                ),
                (0.0, 0),
            )
            if vote_count == 0:
                continue
            average_rating = round(weighted_sum / vote_count, 1)
            if (
                season_item.imdb_rating == average_rating
                and season_item.imdb_rating_count == vote_count
            ):
                continue
            season_item.imdb_rating = average_rating
            season_item.imdb_rating_count = vote_count
            updated.append(season_item)

    if updated:
        Item.objects.bulk_update(
            updated, ["imdb_rating", "imdb_rating_count"], batch_size=500
        )
        logger.info("imdb_ratings: updated %d season ratings", len(updated))

    return len(updated)
