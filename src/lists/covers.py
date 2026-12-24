"""A list's own cover: a picture the editors chose, or its first title when none is set."""

from django.conf import settings

from app import local_covers
from lists.models import CustomList

CANDIDATE_LIMIT = 60


def set_cover(custom_list, value):
    """Store a local cover path on the list; an empty value goes back to its first title."""
    previous = custom_list.cover_image
    if previous == value:
        return
    custom_list.cover_image = value
    # update(): a cover is not one of the settings save() keeps consistent.
    CustomList.objects.filter(pk=custom_list.pk).update(cover_image=value)
    local_covers.discard_if_unused(previous)


def candidates(custom_list):
    """Return the covers of the titles in the list, in the order they were added."""
    rows = (
        custom_list.customlistitem_set.exclude(
            item__image__in=("", settings.IMG_NONE),
        )
        .order_by("date_added", "pk")
        .values_list("item__title", "item__image")
    )
    found = {}
    for title, image in rows.iterator():
        found.setdefault(image, title)
        if len(found) == CANDIDATE_LIMIT:
            break
    return [{"title": title, "image": image} for image, title in found.items()]
