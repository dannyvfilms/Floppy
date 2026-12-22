import datetime
from collections import defaultdict

from django.apps import apps
from django.core.cache import cache
from django.db.models import Prefetch, Q

from app.models import (
    CreditRoleType,
    ItemPersonCredit,
)
from app.statistics_talent import STATISTICS_TOP_N


def _reading_entry_in_range(entry, start_date, end_date):
    """Return True if a reading entry overlaps the requested date range."""
    from app.statistics import _get_activity_datetime, _localize_datetime

    if not (start_date and end_date):
        return True

    filter_start = start_date.date() if hasattr(start_date, "date") else start_date
    filter_end = end_date.date() if hasattr(end_date, "date") else end_date

    entry_start = entry.start_date.date() if entry.start_date else None
    entry_end = entry.end_date.date() if entry.end_date else None

    if entry_start and entry_end:
        return not (entry_end < filter_start or entry_start > filter_end)
    if entry_end:
        return filter_start <= entry_end <= filter_end
    if entry_start:
        return filter_start <= entry_start <= filter_end

    activity_datetime = _get_activity_datetime(entry)
    if activity_datetime is None:
        return False
    activity_date = _localize_datetime(activity_datetime).date()
    return filter_start <= activity_date <= filter_end


def _reading_entry_range_filter(start_date, end_date):
    """Narrow a reading queryset to rows ``_reading_entry_in_range`` may keep.

    The predicate compares stored calendar dates while these boundaries are
    instants, so one day of slack is added: the SQL filter must only remove
    rows the predicate would certainly reject, never one it would keep.
    Returns None for an unbounded range, which the predicate treats as all.
    """
    if not (start_date and end_date):
        return None
    start = start_date - datetime.timedelta(days=1)
    end = end_date + datetime.timedelta(days=1)
    return (
        Q(
            start_date__isnull=False,
            end_date__isnull=False,
            start_date__lte=end,
            end_date__gte=start,
        )
        | Q(start_date__isnull=True, end_date__gte=start, end_date__lte=end)
        | Q(end_date__isnull=True, start_date__gte=start, start_date__lte=end)
        | Q(
            start_date__isnull=True,
            end_date__isnull=True,
            created_at__gte=start,
            created_at__lte=end,
        )
    )


def _format_reading_unit(value, unit_name):
    numeric = round(value or 0)
    unit_lower = (unit_name or "Unit").lower()
    if numeric == 1:
        return f"{numeric} {unit_lower}"
    return f"{numeric} {unit_lower}s"


def _normalize_item_author_names(raw_authors):
    """Normalize stored item authors into a unique list of display names."""
    if not raw_authors:
        return []
    if not isinstance(raw_authors, list):
        raw_authors = [raw_authors]

    names = []
    seen = set()
    for raw_author in raw_authors:
        if isinstance(raw_author, dict):
            author_name = (
                raw_author.get("name")
                or raw_author.get("person")
                or raw_author.get("author")
            )
        else:
            author_name = raw_author

        author_text = str(author_name).strip() if author_name else ""
        if not author_text:
            continue

        dedupe_key = author_text.casefold()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        names.append(author_text)

    return names


def _extract_cached_item_authors(item):
    """Return author names from provider cache for legacy items without persisted authors."""
    if not item:
        return []

    cache_key = f"{item.source}_{item.media_type}_{item.media_id}"
    cached = cache.get(cache_key)
    if not isinstance(cached, dict):
        return []

    details = cached.get("details") if isinstance(cached.get("details"), dict) else {}
    raw_authors = (
        details.get("authors")
        or details.get("author")
        or details.get("people")
        or cached.get("authors")
        or cached.get("author")
        or cached.get("people")
    )
    author_names = _normalize_item_author_names(raw_authors)
    if author_names:
        return author_names
    return _normalize_item_author_names(cached.get("authors_full"))


# Columns the reading rollups read from a fetched item: the author payload,
# the release date, and the fields the cached-metadata author fallback keys on.
# Everything else, notably the wide provider JSON, stays out of the query.
_READING_ITEM_FIELDS = (
    "id",
    "authors",
    "release_datetime",
    "source",
    "media_type",
    "media_id",
)


def _fetch_reading_items_with_authors(item_ids):
    """Fetch Item objects with author credits prefetched for reading rollups."""
    if not item_ids:
        return {}

    Item = apps.get_model("app", "Item")
    author_credit_prefetch = Prefetch(
        "person_credits",
        queryset=ItemPersonCredit.objects.filter(
            role_type=CreditRoleType.AUTHOR.value,
        ).select_related("person"),
        to_attr="prefetched_author_credits",
    )
    return {
        item.id: item
        for item in Item.objects.filter(id__in=item_ids)
        .only(*_READING_ITEM_FIELDS)
        .prefetch_related(author_credit_prefetch)
    }


def _extract_item_authors(item):
    """Return normalized author payloads for an item, preferring persisted credits."""
    if not item:
        return []

    authors = []
    seen = set()

    author_credits = getattr(item, "prefetched_author_credits", None)
    if author_credits is None and hasattr(item, "person_credits"):
        author_credits = item.person_credits.filter(
            role_type=CreditRoleType.AUTHOR.value,
        ).select_related("person")

    for credit in author_credits or []:
        person = getattr(credit, "person", None)
        name = (getattr(person, "name", "") or "").strip()
        person_id = getattr(person, "source_person_id", "")
        source = getattr(person, "source", "")
        if not name or not source or not person_id:
            continue

        dedupe_key = (source, str(person_id))
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        authors.append(
            {
                "name": name,
                "image": getattr(person, "image", "") or "",
                "source": source,
                "person_id": str(person_id),
            },
        )

    if authors:
        return authors

    fallback_names = _normalize_item_author_names(getattr(item, "authors", None))
    if not fallback_names:
        fallback_names = _extract_cached_item_authors(item)

    authors.extend(
        {
            "name": name,
            "image": "",
            "source": "",
            "person_id": "",
        }
        for name in fallback_names
    )
    return authors


def _build_reading_top_authors(item_units, unit_name, limit=STATISTICS_TOP_N):
    """Aggregate reading units by author for top-author overview cards."""
    author_stats = defaultdict(
        lambda: {
            "units": 0,
            "titles": set(),
            "name": "",
            "image": "",
            "source": "",
            "person_id": "",
        },
    )

    for item, units in item_units:
        if not item or (units or 0) <= 0:
            continue

        item_id = getattr(item, "id", None)
        for author in _extract_item_authors(item):
            name = (author.get("name") or "").strip()
            if not name:
                continue

            source = author.get("source") or ""
            person_id = author.get("person_id") or ""
            if source and person_id:
                dedupe_key = (source, str(person_id))
            else:
                dedupe_key = ("name", name.casefold())

            payload = author_stats[dedupe_key]
            payload["units"] += units
            if item_id is not None:
                payload["titles"].add(item_id)
            for field in ("name", "image", "source", "person_id"):
                if author.get(field) and not payload.get(field):
                    payload[field] = author.get(field)

    top_authors = sorted(
        author_stats.values(),
        key=lambda item: (-item["units"], -len(item["titles"]), item["name"].lower()),
    )[:limit]

    return [
        {
            "name": payload["name"],
            "image": payload["image"],
            "source": payload["source"],
            "person_id": payload["person_id"],
            "units": payload["units"],
            "titles": len(payload["titles"]),
            "formatted_units": _format_reading_unit(payload["units"], unit_name),
        }
        for payload in top_authors
    ]
