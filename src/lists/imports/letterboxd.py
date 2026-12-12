import logging

from django.db import transaction

from integrations.imports import helpers
from integrations.imports.letterboxd import find_tmdb_movie_id
from lists.imports.trakt import _build_item_from_entry
from lists.models import CustomList, CustomListItem

logger = logging.getLogger(__name__)


def import_letterboxd_lists(user, letterboxd_lists):
    """Rebuild a user's Letterboxd lists from ``LetterboxdExport.lists``.

    Lists from an earlier Letterboxd import are replaced, the same way Trakt
    and WeTrakr lists are. Entries resolve to TMDB items here (by id when the
    export carries one, else by a unique title/year match) before the rebuild
    transaction opens, so no provider lookup runs while the write lock is held.
    Per-item notes have no home on ``CustomListItem`` and are not imported.

    Returns ``(lists_created, items_skipped)``.
    """
    cache = {}
    resolved_lists = []
    skipped_items = 0
    for letterboxd_list in letterboxd_lists:
        items = []
        for row in letterboxd_list["items"]:
            tmdb_id = find_tmdb_movie_id(
                row["name"],
                year=row.get("year"),
                tmdb_id=row.get("tmdb_id"),
                imdb_id=row.get("imdb_id"),
                cache=cache,
            )
            item = None
            if tmdb_id:
                item = _build_item_from_entry(
                    {
                        "type": "movie",
                        "movie": {
                            "title": row["name"],
                            "ids": {"tmdb": int(tmdb_id)},
                        },
                    },
                )
            if item is None:
                skipped_items += 1
                continue
            items.append(item)
        resolved_lists.append((letterboxd_list, items))

    with transaction.atomic():
        helpers.retry_on_lock(
            lambda: CustomList.objects.filter(owner=user, source="letterboxd").delete(),
        )
        for letterboxd_list, items in resolved_lists:
            custom_list = CustomList.objects.create(
                name=letterboxd_list["name"],
                description=letterboxd_list.get("description") or "",
                tags=letterboxd_list.get("tags") or [],
                owner=user,
                visibility="private",
                allow_recommendations=False,
                source="letterboxd",
                source_id=letterboxd_list.get("source_id", "")[:100],
            )
            for item in items:
                CustomListItem.objects.get_or_create(
                    custom_list=custom_list,
                    item=item,
                    defaults={"added_by": user},
                )

    logger.info(
        "Imported %s Letterboxd lists for %s (%s items not found in TMDB)",
        len(resolved_lists),
        user.username,
        skipped_items,
    )
    return len(resolved_lists), skipped_items
