"""Browsable IGDB franchise/collection pages for games.

One loader serves the web page and the API: the provider entity's games
(including titles the viewer has never tracked) merged with the viewer's
tracked rows for the same ids, so cards show library state where it exists.
Library-only grouping (``group_by`` on the media list) stays library-scoped;
this page is the full catalogue for one franchise/collection.
"""

from django.conf import settings
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from app.models import Item, MediaTypes, Sources
from app.people_views import _people_credit_contract, attach_card_media
from app.providers import igdb, services

GAME_GROUP_KINDS = {"franchise", "collection"}
GAME_GROUP_SORTS = {"release_asc", "release_desc", "title", "title_desc"}
GAME_GROUP_PAGE_SIZE = 60
NOT_FOUND_MESSAGE = "No such franchise or collection."


def _local_entry(item, name_field):
    return {
        "media_id": str(item.media_id),
        "source": item.source,
        "media_type": item.media_type,
        "title": item.title,
        "image": item.image or settings.IMG_NONE,
        "year": item.release_datetime.year if item.release_datetime else None,
        "release_date": (
            item.release_datetime.date().isoformat() if item.release_datetime else None
        ),
        "role": "",
        "department": "",
        "credit_type": "game",
        "sort_order": 0,
        "tracked_item": item,
        "_group_name": getattr(item, name_field) or "",
    }


def _local_entries(kind, group_id):
    """Tracked IGDB games whose primary group is this entity."""
    id_field = "provider_franchise_id" if kind == "franchise" else "provider_collection_id"
    name_field = "provider_franchise_name" if kind == "franchise" else "provider_collection_name"
    items = Item.objects.filter(
        source=Sources.IGDB.value,
        media_type=MediaTypes.GAME.value,
        **{id_field: group_id},
    ).order_by("title")
    return [_local_entry(item, name_field) for item in items]


def _sort_entries(entries, sort):
    def title_key(row):
        return (row.get("title", "").lower(), str(row.get("media_id") or ""))

    entries = sorted(entries, key=title_key)
    if sort in {"title", "title_desc"}:
        return list(reversed(entries)) if sort == "title_desc" else entries
    dated = [row for row in entries if row.get("release_date")]
    undated = [row for row in entries if not row.get("release_date")]
    dated.sort(key=lambda row: row["release_date"], reverse=sort == "release_desc")
    # Stable sort keeps the title order for games sharing a release date,
    # and undated games stay last in both directions.
    return dated + undated


def load_game_group(kind, source, group_id, *, sort="release_asc", library_only=False):
    """Return ``(entity, entries)`` for one provider franchise/collection.

    Entries carry the viewer's tracked Item where one exists. Raises
    ``Http404`` for an unknown kind/source/id combination with neither a
    provider entity nor tracked games behind it.
    """
    group_id = str(group_id or "").strip()
    if kind not in GAME_GROUP_KINDS or source != Sources.IGDB.value or not group_id.isdigit():
        raise Http404(NOT_FOUND_MESSAGE)
    if sort not in GAME_GROUP_SORTS:
        sort = "release_asc"

    provider_error = None
    try:
        profile = igdb.game_group_profile(kind, group_id)
    except services.ProviderAPIError as exc:
        # No provider, no catalogue: tracked games below still render as a
        # clearly incomplete library-only page instead of an error.
        provider_error = exc
        profile = None
    entries = [dict(entry) for entry in profile.get("games") or []] if profile else []
    known_ids = {str(entry.get("media_id")) for entry in entries}
    local_entries = _local_entries(kind, group_id)
    entries.extend(
        entry
        for entry in local_entries
        if str(entry.get("media_id")) not in known_ids
    )

    if entries:
        tracked_items = Item.objects.filter(
            source=source,
            media_type=MediaTypes.GAME.value,
            media_id__in={str(entry.get("media_id")) for entry in entries},
        )
        tracked_by_id = {str(item.media_id): item for item in tracked_items}
        for entry in entries:
            entry["tracked_item"] = tracked_by_id.get(str(entry.get("media_id")))

    library_count = sum(1 for entry in entries if entry.get("tracked_item"))
    total_count = len(entries)
    if library_only:
        entries = [entry for entry in entries if entry.get("tracked_item")]

    if not entries and not profile:
        if provider_error is not None:
            raise provider_error
        raise Http404(NOT_FOUND_MESSAGE)

    entries = _sort_entries(entries, sort)
    for index, entry in enumerate(entries):
        entry["sort_order"] = index

    name = (profile or {}).get("name") or ""
    if not name:
        name = next((entry.get("_group_name") for entry in local_entries if entry.get("_group_name")), "")
    entity = {
        "kind": kind,
        "source": source,
        "id": group_id,
        "name": name or group_id,
        "slug": (profile or {}).get("slug") or "",
        "source_url": (profile or {}).get("source_url") or "",
        "catalogue_available": profile is not None,
        "provider_error": str(provider_error) if provider_error else "",
        "games_count": total_count,
        "library_count": library_count,
    }
    return entity, entries


def paginate_entries(entries, page, limit):
    """Slice ``entries`` for one page and return ``(page_entries, pagination)``."""
    total = len(entries)
    pages = max(1, -(-total // limit)) if limit else 1
    page = min(max(1, page), pages)
    start = (page - 1) * limit
    pagination = {
        "total": total,
        "page": page,
        "limit": limit,
        "pages": pages,
        "next": page + 1 if page < pages else None,
        "prev": page - 1 if page > 1 else None,
    }
    return entries[start : start + limit], pagination


def _game_group_source_label(source):
    from app.templatetags.app_tags import source_readable

    return "IGDB" if source == "igdb" else source_readable(source)


def _game_group_empty_message(entity, library_only):
    if library_only and entity["games_count"]:
        return str(_("No games from this group are in your library yet."))
    return str(_("No games found."))


def _game_group_catalogue_notice():
    return str(_(
        "The full catalogue is unavailable right now; showing the games "
        "in your library for this group."
    ))


def game_group_labels(empty_message):
    """Localized copy for the shared game-group view and catalogue notice."""
    from users.templatetags.ui_tags import _people_labels

    labels = _people_labels()
    labels.update({
        "games": str(_("Games")),
        "library": str(_("Library")),
        "noTitles": empty_message,
        "catalogueUnavailable": _game_group_catalogue_notice(),
    })
    return labels


def _game_group_filter_bar(sort="release_asc", library_only=False):
    state_sort = "title" if str(sort).startswith("title") else "release"
    state_direction = "desc" if str(sort).endswith("_desc") else "asc"
    filters = {
        "sort": state_sort,
        "direction": state_direction,
        "fields": {"library": "collected" if library_only else "all"},
    }
    options = {
        "filters": True,
        "statuses": False,
        "mediaTypes": [],
        "sorts": [
            {"value": "release", "label": str(_("Release date"))},
            {"value": "title", "label": str(_("Title"))},
        ],
        "views": [],
        "ranges": [],
        "sections": [
            {
                "key": "library",
                "label": str(_("Library")),
                "state": "library",
                "type": "single",
                "options": [
                    {"value": "all", "label": str(_("All games"))},
                    {"value": "collected", "label": str(_("In your library"))},
                ],
                "clearValue": "all",
                "idleLabel": str(_("All games")),
                "searchable": False,
            },
        ],
    }
    labels = {
        "filters": str(_("Filters")),
        "all": str(_("All")),
        "allGames": str(_("All games")),
        "sort": str(_("Sort")),
        "direction": str(_("Direction")),
        "ascending": str(_("ascending")),
        "descending": str(_("descending")),
        "clear": str(_("Clear")),
        "clearAll": str(_("Clear all filters")),
        "any": str(_("Any")),
        "close": str(_("Close")),
        "library": str(_("Library")),
    }
    return {"filters": filters, "options": options, "labels": labels}


def game_group_contract(user, entity, page_entries, pagination, *,
                        sort="release_asc", library_only=False):
    """Shape one page of a game group for the API and native clients."""
    attach_card_media(user, page_entries, entity["source"])
    results = [
        _people_credit_contract(entry, entity["source"], user) for entry in page_entries
    ]
    total = pagination["total"]
    source_name = _game_group_source_label(entity["source"])
    kind_label = _("Franchise") if entity["kind"] == "franchise" else _("Series")
    empty_message = _game_group_empty_message(entity, library_only)
    labels = game_group_labels(empty_message)
    entity_payload = {
        "kind": entity["kind"],
        "source": entity["source"],
        "id": str(entity["id"]),
        "name": entity["name"],
        "slug": entity["slug"],
        "source_url": entity["source_url"],
        "sourceUrl": entity["source_url"],
        "games_count": entity["games_count"],
        "library_count": entity["library_count"],
        "catalogue_available": entity["catalogue_available"],
        "catalogueAvailable": entity["catalogue_available"],
        "provider_error": entity.get("provider_error", ""),
        "providerError": entity.get("provider_error", ""),
        "hero": {
            "name": entity["name"],
            "logoUrl": "",
            "description": "",
            "founded": "",
            "eyebrow": f"{kind_label} · {source_name}",
            "mediaLabel": str(_("Games")),
            "titleCount": entity["games_count"],
            "developedCount": None,
            "publishedCount": None,
            "sourceLabel": source_name,
            "websiteUrl": entity["source_url"],
            "websiteLabel": str(_("View on %(source)s") % {"source": source_name}),
        },
    }
    counts = [
        {
            "label": ngettext("%(value)s game", "%(value)s games", entity["games_count"])
            % {"value": entity["games_count"]}
        },
        {
            "label": ngettext(
                "%(value)s in your library", "%(value)s in your library", entity["library_count"]
            )
            % {"value": entity["library_count"]}
        },
    ]
    return {
        "kind": entity["kind"],
        "source": entity["source"],
        "groupId": str(entity["id"]),
        "entity": entity_payload,
        "gamesCount": entity["games_count"],
        "libraryCount": entity["library_count"],
        "catalogueAvailable": entity["catalogue_available"],
        "counts": counts,
        "labels": labels,
        "filterBar": _game_group_filter_bar(sort, library_only),
        "sort": sort,
        "libraryOnly": bool(library_only),
        "resultsLabel": ngettext("%(value)s game", "%(value)s games", total)
        % {"value": total},
        "emptyLabel": empty_message,
        "pagination": pagination,
        "titlesTotal": total,
        "titlesNextPage": pagination["next"],
        "results": results,
        "titles": results,
    }


def _requested_page(request):
    try:
        return max(1, int(request.GET.get("page") or 1))
    except (TypeError, ValueError):
        return 1


def game_group_detail(request, kind, source, group_id, name=""):
    """Render one IGDB franchise/collection with all of its games."""
    del name  # URL slug is cosmetic; the provider id is canonical.
    sort = request.GET.get("sort") or "release_asc"
    if sort not in GAME_GROUP_SORTS:
        sort = "release_asc"
    library_only = request.GET.get("library_only") in {"1", "true", "yes"}
    try:
        entity, entries = load_game_group(
            kind, source, group_id, sort=sort, library_only=library_only
        )
    except services.ProviderNotConfiguredError as exc:
        return render(
            request,
            "app/game_group_detail.html",
            {
                "entity": None,
                "error": str(exc),
                "group_kind": kind,
                "provider": getattr(exc, "provider", None),
                "provider_label": getattr(exc, "provider_label", ""),
            },
            status=502,
        )
    except services.ProviderAPIError as exc:
        return render(
            request,
            "app/game_group_detail.html",
            {
                "entity": None,
                "error": _("%(provider)s is currently unavailable.")
                % {"provider": getattr(exc, "provider_label", "IGDB")},
                "group_kind": kind,
                "provider": getattr(exc, "provider", None),
                "provider_label": getattr(exc, "provider_label", ""),
            },
            status=502,
        )

    page_entries, pagination = paginate_entries(
        entries, _requested_page(request), GAME_GROUP_PAGE_SIZE
    )
    if request.GET.get("format") == "json":
        return JsonResponse(game_group_contract(
            request.user, entity, page_entries, pagination,
            sort=sort, library_only=library_only,
        ))

    attach_card_media(request.user, page_entries, source)
    if request.GET.get("fragment") == "1":
        return render(request, "app/components/game_group_cards.html", {
            "entries": page_entries,
            "pagination": pagination,
            "sort": sort,
            "library_only": library_only,
            "game_group_url": request.path,
        })

    empty_message = _game_group_empty_message(entity, library_only)
    labels = game_group_labels(empty_message)
    total = pagination["total"]
    context = {
        "entity": entity,
        "group_kind": kind,
        "group_name": entity["name"],
        "is_franchise": kind == "franchise",
        "entries": page_entries,
        "pagination": pagination,
        "sort": sort,
        "sort_choices": [
            ("release_asc", _("Release date (oldest first)")),
            ("release_desc", _("Release date (newest first)")),
            ("title", _("Title (A-Z)")),
            ("title_desc", _("Title (Z-A)")),
        ],
        "library_only": library_only,
        "catalogue_available": entity["catalogue_available"],
        "catalogue_notice": labels["catalogueUnavailable"],
        "empty_message": empty_message,
        "results_label": ngettext("%(value)s game", "%(value)s games", total)
        % {"value": total},
        "game_group_url": request.path,
        "source_label": _game_group_source_label(source),
        "game_group_filter_bar": _game_group_filter_bar(sort, library_only),
        "IMG_NONE": settings.IMG_NONE,
        "source": source,
    }
    return render(request, "app/game_group_detail.html", context)
