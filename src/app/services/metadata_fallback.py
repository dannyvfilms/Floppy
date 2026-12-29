"""Fallback metadata builders for provider-unavailable views."""

from django.db.models import Q

from app.models import CreditRoleType, Item, ItemPersonCredit
from app.services.floppy_identity import PUBLIC_DETAIL_SOURCES


def stored_detail_children(item):
    """Return local catalog children in this public series, episode order and library."""
    if not item or item.source not in PUBLIC_DETAIL_SOURCES or item.media_type not in {"tv", "season"}:
        return Item.objects.none()
    rows = Item.objects.in_series(item)
    if item.media_type == "season":
        return rows.filter(media_type="episode", season_number=item.season_number).order_by("episode_number", "pk")
    return rows.filter(media_type="season").order_by("season_number", "pk")


# Detail pages save this placeholder on the item, so it does not count as a synopsis.
NO_SYNOPSIS = "No synopsis available."


def has_synopsis(value):
    """Return whether ``value`` is real synopsis text."""
    return value not in (None, "", NO_SYNOPSIS)


def with_stored_book_details(metadata, item):
    """Fill a book's missing synopsis and series from what an import stored."""
    if not item or item.media_type != "book" or not isinstance(metadata, dict):
        return metadata
    filled = dict(metadata)
    if has_synopsis(item.synopsis) and not has_synopsis(filled.get("synopsis")):
        filled["synopsis"] = item.synopsis
    if item.series_name and not filled.get("series_name"):
        filled["series_name"] = item.series_name
        filled["series_position"] = item.series_position
    return filled


def _stored_parent_show(item):
    """Return the stored show a season belongs to, in the season's library."""
    if not item or item.media_type != "season":
        return None
    shows = Item.objects.filter(media_id=item.media_id, source=item.source)
    if item.library_media_type == "anime":
        anime = shows.filter(
            Q(media_type="anime") | Q(media_type="tv", library_media_type="anime"),
        ).first()
        if anime:
            return anime
    return shows.filter(media_type="tv").first() or shows.filter(media_type="anime").first()


def stored_people_and_providers(item, *, parent=None):
    """Return the stored cast, crew and streaming availability for an item.

    ``parent`` supplies what the item has none of, as a season borrows its show's.
    """
    metadata = {"cast": [], "crew": []}
    for owner in (item, parent):
        if owner is None:
            continue
        if not metadata["cast"] and not metadata["crew"]:
            # Rows are written in the provider's order, which pk preserves.
            for credit in (
                ItemPersonCredit.objects.filter(
                    item=owner,
                    role_type__in=(CreditRoleType.CAST.value, CreditRoleType.CREW.value),
                )
                .select_related("person")
                .order_by("pk")
            ):
                person = credit.person
                row = {
                    "name": person.name,
                    "image": person.image,
                    "role": credit.role,
                    "department": credit.department,
                }
                # Person links are built with the page's source.
                if person.source == owner.source:
                    row["person_id"] = person.source_person_id
                metadata[credit.role_type].append(row)
        if "providers" not in metadata and owner.watch_providers:
            metadata["providers"] = owner.watch_providers
    return metadata


def stored_metadata_fallback(item, *, include_children=False):
    """Build minimal metadata from a stored Item when the provider is unavailable."""
    metadata = {
        "media_id": item.media_id,
        "source": item.source,
        "media_type": item.media_type,
        "title": item.title,
        "original_title": item.original_title,
        "localized_title": item.localized_title,
        "image": item.image,
        "synopsis": item.synopsis,
        "source_url": item.source_url,
        "genres": item.genres,
        # Stored counterparts of live-payload keys the detail shell reads; without
        # them a synced item loses its rating chip and book series line (#1077).
        "score": item.provider_rating,
        "score_count": item.provider_rating_count,
        "provider_franchise_id": item.provider_franchise_id,
        "provider_franchise_name": item.provider_franchise_name,
        "provider_franchise_ids": list(item.provider_franchise_ids or []),
        "provider_collection_id": item.provider_collection_id,
        "provider_collection_name": item.provider_collection_name,
        "provider_collection_ids": list(item.provider_collection_ids or []),
        "series_name": item.series_name,
        "series_position": item.series_position,
        "max_progress": item.book_max_progress,
        "max_progress_volumes": (
            item.provider_volume_count
            if item.media_type == "manga"
            else None
        ),
        "studios_full": [],
        **stored_people_and_providers(item, parent=_stored_parent_show(item)),
    }
    if include_children and item.source in PUBLIC_DETAIL_SOURCES and item.media_type in {"tv", "season"}:
        child_type = "episode" if item.media_type == "season" else "season"
        rows = []
        for child in stored_detail_children(item).only(
            "title", "image", "synopsis", "runtime", "season_number", "episode_number", "release_datetime",
        ):
            number = child.episode_number if child_type == "episode" else child.season_number
            title = child.title if child.title and child.title != item.title else f"{child_type.title()} {number}"
            row = {
                "source": item.source, "media_id": item.media_id, "media_type": child_type,
                "title": title, "season_number": child.season_number, "image": child.image,
                "overview": child.synopsis, "runtime": child.runtime,
            }
            if child_type == "episode":
                row.update(episode_number=number, air_date=child.release_datetime, stored_item_id=child.pk)
            else:
                row.update(season_title=title, first_air_date=child.release_datetime)
            rows.append(row)
        if item.media_type == "season":
            metadata["episodes"] = rows
        else:
            metadata["related"] = {"seasons": rows}
    return metadata
