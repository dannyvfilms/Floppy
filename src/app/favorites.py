"""Favorites backed by the user's tags.

A favorite is membership of one reserved tag per user (``Tag.kind`` =
``favorites``). There is no separate favorites table or media flag: tag
filtering, smart lists, saved views, bulk tag editing and export/import all
work because the favorite is an ordinary tag after its first use.

The tag is created only on the first successful favorite action. Merely
rendering a rating surface or visiting Tags never creates it.
"""

from django.db import IntegrityError, transaction

from app import cache_utils, tag_presentation
from app.models import Item, ItemTag, Person, PersonTag, Tag

BASE_NAME = "Favorites"


def favorite_tag(user):
    """Return the user's reserved favorites tag, or None when unused."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return Tag.objects.filter(user=user, kind=Tag.Kind.FAVORITES).first()


def _available_name(user):
    """Return a display name that does not collide with an ordinary tag.

    A user may already have a tag called "Favorites" (or "favourites").
    Reclassifying it would silently turn ordinary tagged items into favorites,
    so the reserved tag takes the next free numbered name instead.
    """
    name = BASE_NAME
    suffix = 2
    while Tag.objects.filter(user=user, name__iexact=name).exists():
        name = f"{BASE_NAME} {suffix}"
        suffix += 1
    return name


def ensure_favorite_tag(user):
    """Return the reserved favorites tag, creating it on first use."""
    tag = favorite_tag(user)
    if tag is not None:
        return tag
    if user is None or not getattr(user, "is_authenticated", False):
        return None

    # Two concurrent first favorites (two tabs, or web and native) must not
    # create two tags: the (user, kind) constraint is the arbiter. A name
    # collision with an ordinary tag raises IntegrityError too, so retry with
    # the next free name; another request may also have won the kind race.
    for _attempt in range(5):
        try:
            with transaction.atomic():
                tag, _created = Tag.objects.get_or_create(
                    user=user,
                    kind=Tag.Kind.FAVORITES,
                    defaults={"name": _available_name(user)},
                )
        except IntegrityError:
            tag = favorite_tag(user)
            if tag is not None:
                return tag
        else:
            return tag
    tag = favorite_tag(user)
    if tag is None:
        message = "Could not create the favorites tag."
        raise IntegrityError(message)
    return tag


def _membership(target):
    """Return ``(join model, field name)`` for an Item or a Person target."""
    if isinstance(target, Person):
        return PersonTag, "person"
    if isinstance(target, Item):
        return ItemTag, "item"
    message = f"Cannot favorite {type(target).__name__}."
    raise TypeError(message)


def is_favorite(user, target):
    """Return whether the item or person carries the user's favorites tag."""
    if target is None or user is None or not getattr(user, "is_authenticated", False):
        return False
    model, field = _membership(target)
    return model.objects.filter(
        tag__user=user,
        tag__kind=Tag.Kind.FAVORITES,
        **{field: target},
    ).exists()


def _clear_caches(user):
    cache_utils.clear_library_view_caches(user.id, cache_utils.TAGS)


def set_favorite(user, target, favorited):
    """Add or remove the favorites tag on an item or person; return the state.

    Writes the desired state rather than flipping it, so a retried request
    cannot undo itself.
    """
    if target is None:
        return False
    model, field = _membership(target)
    if favorited:
        tag = ensure_favorite_tag(user)
        model.objects.get_or_create(tag=tag, **{field: target})
    else:
        tag = favorite_tag(user)
        if tag is not None:
            model.objects.filter(tag=tag, **{field: target}).delete()
    _clear_caches(user)
    return bool(favorited)


def toggle_favorite(user, target):
    """Flip the item's or person's favorite state and return the new state."""
    return set_favorite(user, target, not is_favorite(user, target))


def person_tag_state(user, person):
    """Return the viewer's tags with membership on a person, plus the heart.

    One projection for the web page, the native contract and the API, so the
    heart, the tag preview and the tag editor read the same rows. Reading it
    never creates the favorites tag.
    """
    applied = set(
        PersonTag.objects.filter(person=person, tag__user=user).values_list(
            "tag_id",
            flat=True,
        ),
    )
    media_types = tag_presentation.media_types_by_tag(user)
    tags = [
        {
            "id": tag.id,
            "name": tag.name,
            "displayName": tag.display_name,
            "mediaTypes": media_types.get(tag.id, []),
            "hasTag": tag.id in applied,
            "owned": True,
            "reserved": bool(tag.kind),
        }
        for tag in Tag.objects.filter(user=user).order_by("name")
    ]
    return {
        "favorited": any(tag["hasTag"] and tag["reserved"] for tag in tags),
        "tags": tags,
    }
