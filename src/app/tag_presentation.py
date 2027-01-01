"""What a tag looks like and which media types use it."""

from django.conf import settings
from django.db.models import Count

from app import local_covers
from app.models import ItemTag, MediaTypes, PersonTag, Tag
from app.services import metadata_resolution

PEOPLE_TYPE_KEY = "people"
COVER_CANDIDATE_LIMIT = 60

# Media types without a library of their own count towards their parent's.
_PARENT_TYPES = {
    MediaTypes.SEASON.value: MediaTypes.TV.value,
    MediaTypes.EPISODE.value: MediaTypes.TV.value,
    MediaTypes.COMIC_ISSUE.value: MediaTypes.COMIC.value,
}


def _type_key(media_type, library_media_type, include_anime):
    key = _PARENT_TYPES.get(media_type, media_type)
    # Grouped anime is stored as TV in the anime bucket.
    if (
        key == MediaTypes.TV.value
        and library_media_type == MediaTypes.ANIME.value
        and include_anime
    ):
        return MediaTypes.ANIME.value
    return key


def item_type_key(user, item):
    """Return the media type a tag picker should start on for this item."""
    include_anime, _ = metadata_resolution.anime_library_visibility(user)
    return _type_key(item.media_type, item.library_media_type, include_anime)


def display_labels(user):
    """Return ``{raw name: display name}`` for the tags that have one."""
    return dict(
        Tag.objects.filter(user=user)
        .exclude(display_name="")
        .values_list("name", "display_name")
    )


def media_types_by_tag(user):
    """Return ``{tag_id: [media type keys]}``, most used first."""
    include_anime, _ = metadata_resolution.anime_library_visibility(user)
    counts = {}
    rows = (
        ItemTag.objects.filter(tag__user=user)
        .values("tag_id", "item__media_type", "item__library_media_type")
        .annotate(count=Count("id"))
        .order_by()
    )
    for row in rows:
        key = _type_key(
            row["item__media_type"], row["item__library_media_type"], include_anime,
        )
        by_type = counts.setdefault(row["tag_id"], {})
        by_type[key] = by_type.get(key, 0) + row["count"]
    people = PersonTag.objects.filter(tag__user=user).values_list("tag_id", flat=True)
    for tag_id in people:
        by_type = counts.setdefault(tag_id, {})
        by_type[PEOPLE_TYPE_KEY] = by_type.get(PEOPLE_TYPE_KEY, 0) + 1
    return {
        tag_id: sorted(by_type, key=lambda key: (-by_type[key], key))
        for tag_id, by_type in counts.items()
    }


def set_cover(tag, value):
    """Store a local cover path on the tag; an empty value removes it."""
    previous = tag.cover_image
    if previous == value:
        return
    tag.cover_image = value
    # save(): the signal retires the statistics that show this cover.
    tag.save(update_fields=["cover_image"])
    local_covers.discard_if_unused(previous)


def cover_candidates(tag):
    """Return the covers of the titles carrying this tag, oldest first."""
    rows = (
        ItemTag.objects.filter(tag=tag)
        .exclude(item__image__in=("", settings.IMG_NONE))
        .order_by("created_at", "pk")
        .values_list("item__title", "item__image")
    )
    found = {}
    for title, image in rows.iterator():
        found.setdefault(image, title)
        if len(found) == COVER_CANDIDATE_LIMIT:
            break
    return [{"title": title, "image": image} for image, title in found.items()]
