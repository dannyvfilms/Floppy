"""Lists that follow the films a TMDB person directed (#2758).

The members come from the provider's filmography, not the viewer's library, so
they include films nobody has tracked. Adding one never tracks it. Rows the
sync adds have no ``added_by``; rows a person added by hand are left alone.
"""

import logging

from django.db import transaction
from django.utils.translation import gettext as _

from app.models import Item, MediaTypes
from app.providers import tmdb
from integrations.imports import helpers
from lists import smart_rules
from lists.imports.trakt import get_or_create_tmdb_item
from lists.models import CustomList, CustomListItem

logger = logging.getLogger(__name__)

SOURCE = "tmdb_director"


def is_movie_director_credit(entry):
    """Return True for a filmography entry crediting the person as a film's director."""
    return (
        entry.get("media_type") == MediaTypes.MOVIE.value
        and entry.get("credit_type") == "crew"
        and entry.get("role") == "Director"
    )


def find_list(user, person_id):
    """Return the user's list following this director, if any."""
    return CustomList.objects.filter(
        owner=user, source=SOURCE, source_id=str(person_id)
    ).first()


def follow(user, person_id):
    """Create (or reuse) and fill the user's list for this director.

    Returns None when the person has no directed films.
    """
    existing = find_list(user, person_id)
    if existing:
        return existing
    person = tmdb.person(person_id)
    films = _directed_films(person)
    if not films:
        return None
    name = _("Directed by %(name)s") % {"name": person.get("name") or person_id}
    custom_list = CustomList.objects.create(
        owner=user,
        name=name[:255],
        description=_("Updates daily from TMDB."),
        source=SOURCE,
        source_id=str(person_id),
    )
    sync(custom_list, films)
    return custom_list


def sync(custom_list, films=None):
    """Make the list match the director's filmography.

    An empty filmography removes nothing: it is far likelier to be a provider
    fault than a director losing every credit.
    """
    if films is None:
        films = _directed_films(tmdb.person(custom_list.source_id))
    if not films:
        return

    item_ids = [_item_for(film).id for film in films]

    def _apply():
        with transaction.atomic():
            members = CustomListItem.objects.filter(custom_list=custom_list)
            existing = set(members.values_list("item_id", flat=True))
            added = [item_id for item_id in item_ids if item_id not in existing]
            stale = members.filter(added_by__isnull=True).exclude(
                item_id__in=item_ids
            )
            removed = list(stale.values_list("item_id", flat=True))
            stale.delete()
            CustomListItem.objects.bulk_create(
                [
                    CustomListItem(custom_list=custom_list, item_id=item_id)
                    for item_id in added
                ]
            )
            return added + removed

    changed = helpers.retry_on_lock(_apply)
    if changed:
        # bulk_create and queryset delete send no membership signal.
        smart_rules.sync_smart_lists_for_items(
            custom_list.owner, [Item(id=item_id) for item_id in changed]
        )


def _directed_films(person):
    """Return one entry per directed film, oldest first so newest sorts last added."""
    films = {}
    for entry in (person or {}).get("filmography") or []:
        if is_movie_director_credit(entry):
            films.setdefault(str(entry["media_id"]), entry)
    return sorted(
        films.values(), key=lambda film: (film.get("year") or 9999, film["title"])
    )


def _item_for(film):
    """Return the Item for a filmography entry, without a per-film provider call."""
    release = film.get("release_date")
    return get_or_create_tmdb_item(
        MediaTypes.MOVIE.value,
        str(film["media_id"]),
        defaults={
            **Item.title_fields_from_metadata(film, fallback_title=film["title"]),
            "image": film["image"],
            "release_datetime": release if hasattr(release, "year") else None,
        },
    )
