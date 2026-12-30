"""Where Floppy keeps the rating for each kind of title."""

from django.db.models import Q

from app.models import (
    TV,
    Anime,
    Book,
    Episode,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Music,
    Season,
)

# Episodes are separate: their rows belong to a user through the season.
MODELS = {
    MediaTypes.MOVIE.value: Movie,
    MediaTypes.TV.value: TV,
    MediaTypes.SEASON.value: Season,
    MediaTypes.ANIME.value: Anime,
    MediaTypes.MANGA.value: Manga,
    MediaTypes.BOOK.value: Book,
    MediaTypes.MUSIC.value: Music,
}
EPISODE = MediaTypes.EPISODE.value
RATED = Q(score__isnull=False) | Q(scored_at__isnull=False)


def rows(user, item):
    """Return the user's tracker rows that can hold this item's rating."""
    if item.media_type == EPISODE:
        return Episode.ratings.filter(related_season__user=user, item=item)
    return MODELS[item.media_type].objects.filter(user=user, item=item)


def item_filter(user, media_types, condition=None):
    """Return a Q matching items the user tracks, optionally narrowed per row."""
    condition = condition if condition is not None else Q()
    matched = Q(pk__in=[])
    for media_type in media_types:
        if media_type == EPISODE:
            owned = Episode.ratings.filter(condition, related_season__user=user)
        else:
            owned = MODELS[media_type].objects.filter(condition, user=user)
        matched |= Q(pk__in=owned.values("item_id"))
    return matched


def items(user, media_types, condition=None):
    """Return the tracked items of these kinds."""
    return Item.objects.filter(
        item_filter(user, media_types, condition), media_type__in=media_types
    )
