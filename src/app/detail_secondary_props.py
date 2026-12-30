"""Projection of the detail sidebar's facts, shared by the API and the web page."""

import logging
import time
from datetime import date, datetime
from decimal import Decimal

from django.core.cache import cache
from django.utils.translation import gettext, ngettext

from app.detail_types import HIDDEN_FACT_KEYS
from app.templatetags.app_tags import (
    country_code,
    detail_promoted_facts,
    iso_date_format,
    safe_count,
    translate_detail_value,
    translate_language_code,
)
from users.templatetags.user_tags import user_date_format

logger = logging.getLogger(__name__)


def primitive(value):
    """Convert builder output to JSON-safe values without leaking model objects."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(key): primitive(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [primitive(entry) for entry in value]
    return str(value)


def nonempty_list(value):
    """Return a list of the non-empty entries of ``value``."""
    if isinstance(value, (tuple, list)):
        return [entry for entry in value if entry not in (None, "", [], {})]
    return [value] if value not in (None, "", [], {}) else []


def platform_collection_counts(viewer, item, details):
    """Return, per listed platform, how many of the viewer's games are collected on it."""
    names = [name for name in nonempty_list((details or {}).get("platforms")) if isinstance(name, str)]
    if not getattr(viewer, "is_authenticated", False) or item is None or not names:
        return {}
    from django.db.models import Count

    from app.models import CollectionEntry, MediaTypes

    rows = (
        CollectionEntry.objects.filter(
            user=viewer, item__media_type=MediaTypes.GAME.value, resolution__in=names,
        )
        .values("resolution")
        .annotate(games=Count("item", distinct=True))
    )
    return dict.fromkeys(names, 0) | {row["resolution"]: row["games"] for row in rows}


def _normalize_genre(name):
    return name.strip().lower()


def compute_genre_library_counts(user_id, media_type):
    """Return every genre's tally for one viewer's items of one type, in one query.

    Keys are normalized (trimmed, lower-cased) genre names. Each tracked row
    counts once per genre it carries, duplicates of a genre on the same item
    included once -- the semantics the previous per-genre JSON-array counts
    had. This runs in the refresh task, never during a page render.
    """
    from django.apps import apps

    try:
        model = apps.get_model("app", media_type)
    except LookupError:
        return {}
    counts = {}
    rows = (
        model.objects.filter(user_id=user_id)
        .order_by()
        .values_list("item__genres", flat=True)
    )
    for genres in rows.iterator(chunk_size=1000):
        if not genres:
            continue
        for normalized in {
            _normalize_genre(genre)
            for genre in genres
            if isinstance(genre, str) and genre.strip()
        }:
            counts[normalized] = counts.get(normalized, 0) + 1
    return counts


# How long a queued refresh blocks duplicates before a later view may queue
# another. The refresh itself is one bounded query; the marker is only the
# deduplication claim, released by the task when it finishes.
GENRE_COUNTS_REFRESH_MARKER_TTL = 120  # seconds


def _genre_counts_refresh_marker(user_id, media_type):
    return f"genre_counts_refreshing_{user_id}_{media_type}"


def refresh_genre_counts(user_id, media_type):
    """Rebuild and cache one viewer's genre tallies for one media type."""
    from app import cache_utils

    started = time.perf_counter()
    try:
        counts = compute_genre_library_counts(user_id, media_type)
        key = cache_utils.build_genre_counts_cache_key(user_id, media_type)
        cache.set(key, counts, cache_utils.GENRE_COUNTS_CACHE_TTL)
        cache_utils.register_genre_counts_cache_key(user_id, key)
        logger.info(
            "genre_counts_refreshed user_id=%s media_type=%s genres=%s duration_ms=%.2f",
            user_id,
            media_type,
            len(counts),
            (time.perf_counter() - started) * 1000,
        )
        return counts
    finally:
        cache.delete(_genre_counts_refresh_marker(user_id, media_type))


def queue_genre_counts_refresh(user_id, media_type):
    """Queue a deduplicated genre-tally rebuild; True if this call queued it."""
    marker = _genre_counts_refresh_marker(user_id, media_type)
    if not cache.add(marker, 1, GENRE_COUNTS_REFRESH_MARKER_TTL):
        return False
    try:
        from app.tasks_genre import refresh_genre_counts_task

        refresh_genre_counts_task.delay(user_id, media_type)
    except Exception:
        logger.warning(
            "genre_counts_refresh_queue_failed user_id=%s media_type=%s",
            user_id,
            media_type,
            exc_info=True,
        )
        cache.delete(marker)
        return False
    return True


def genre_library_counts(viewer, item, media_type, genres):
    """Return cached per-genre tallies, or {} while a refresh is outstanding.

    The request path never queries for these counts: a cache miss queues a
    deduplicated rebuild and reports the counts as unknown (callers render
    the genre without a number rather than a false zero), so a slow or
    contended database cannot stall the detail page on a sidebar nicety.
    """
    names = [name for name in nonempty_list(genres) if isinstance(name, str)]
    if not getattr(viewer, "is_authenticated", False) or item is None or not names:
        return {}
    user_id = getattr(viewer, "pk", None)
    if user_id is None:
        return {}
    from django.apps import apps

    try:
        apps.get_model("app", media_type)
    except LookupError:
        return {}
    from app import cache_utils

    counts = cache.get(cache_utils.build_genre_counts_cache_key(user_id, media_type))
    if counts is None:
        # Every sidebar card asks, so only the call that queues the rebuild
        # logs; the rest are deduplicated misses until it lands.
        if queue_genre_counts_refresh(user_id, media_type):
            logger.info(
                "genre_counts_refresh_queued user_id=%s media_type=%s",
                user_id,
                media_type,
            )
        return {}
    return {name: counts.get(_normalize_genre(name), 0) for name in names}


def sidebar_labels():
    """Return the sidebar's translated labels."""
    return {
        "unknown": gettext("Unknown"),
        "airDates": gettext("AIR DATES"),
        "runtime": gettext("RUNTIME"),
        "anime": gettext("Anime"),
        "format": gettext("Format"),
        "author": gettext("AUTHOR"),
        "authors": gettext("AUTHORs"),
        "details": gettext("Details"),
        "noDetails": gettext("No details available"),
        "streaming": gettext("STREAMING"),
        "noWatchProviders": gettext("No watch providers"),
        "franchise": gettext("FRANCHISE"),
        "franchises": gettext("Franchises"),
        "collection": gettext("COLLECTION"),
        "collections": gettext("Series"),
        "series": gettext("Series"),
    }


def project_details(metadata_details, media_type, viewer):
    """Return ``(details, display_details, promotion)`` for a detail payload."""
    details = metadata_details or {}
    if not isinstance(details, dict):
        details = {}
    details = {key: value for key, value in details.items() if key not in HIDDEN_FACT_KEYS}
    display_details = {}
    for key, value in details.items():
        if key in {"first_air_date", "last_air_date"}:
            display = user_date_format(value, viewer) if viewer else value
            if key == "first_air_date" and details.get("last_air_date"):
                end = details["last_air_date"]
                display = f"{display} \u2013 {user_date_format(end, viewer) if viewer else end}"
        elif key in {"total_runtime", "runtime"} and details.get("episodes"):
            count = details["episodes"]
            display = str(value if value is not None else gettext("Unknown")) + " · " + ngettext("%(count)s episode", "%(count)s episodes", safe_count(count)) % {"count": count}
        elif key in {"start_date", "end_date", "publish_date", "release_date", "last_updated"}:
            display = iso_date_format(value, viewer)
        elif key == "language":
            display = translate_language_code(value)
        elif key in {"season", "broadcast", "source", "players"}:
            display = translate_detail_value(value)
        elif key == "format" and media_type == "anime":
            display = gettext("Anime")
        elif key in {"format", "status", "country", "countries", "production_countries", "origin_country", "languages"}:
            display = [gettext(str(entry)) if entry else gettext("Unknown") for entry in value] if isinstance(value, list) else gettext(str(value)) if value else gettext("Unknown")
        else:
            display = value
        display_details[key] = primitive(display)
    promotion = detail_promoted_facts(media_type, details)
    for field in promotion["fields"]:
        key, value = field["key"], field["value"]
        if key == "locale":
            languages = ", ".join(translate_detail_value(entry) for entry in nonempty_list(value.get("languages")))
            countries = ", ".join(translate_detail_value(country_code(entry)) for entry in nonempty_list(value.get("country")))
            display = f"{languages} ({countries})" if languages and countries else languages or countries
        elif key == "air_dates":
            display = " \u2013 ".join(str(user_date_format(entry, viewer) if viewer else entry) for entry in value if entry)
        elif key == "release_date":
            display = iso_date_format(value, viewer)
        elif key == "episodes":
            display = ngettext("%(count)s episode", "%(count)s episodes", safe_count(value)) % {"count": value}
        elif key == "total_runtime" and media_type == "tv" and details.get("episodes"):
            count = details["episodes"]
            display = str(value) + " · " + ngettext("%(count)s episode", "%(count)s episodes", safe_count(count)) % {"count": count}
        elif isinstance(value, list):
            display = ", ".join(str(entry) for entry in value)
        else:
            display = display_details.get(key, value)
        field["display_value"] = primitive(display)
    return details, display_details, promotion


def game_group_links(item=None, metadata=None, *, source=None):
    """Return structured IGDB franchise/collection refs for a game detail.

    Stored Item memberships lead (they survive a provider outage); live
    provider metadata fills in anything stored rows lack, including games the
    viewer has never tracked. Each ref is provider-qualified so a name shared
    by a franchise and a collection never merges the two.
    """
    from django.urls import reverse
    from django.utils.text import slugify

    refs = {"franchise": {}, "collection": {}}

    def add(kind, group_id, name):
        group_id = str(group_id or "").strip()
        if not group_id.isdigit():
            return
        name = str(name or "").strip()
        existing = refs[kind].get(group_id)
        if existing is None:
            refs[kind][group_id] = {"id": group_id, "name": name}
        elif name and not existing["name"]:
            existing["name"] = name

    def add_payload(kind, payload):
        if isinstance(payload, dict):
            add(kind, payload.get("id"), payload.get("name"))
        elif payload not in (None, ""):
            add(kind, payload, "")

    if (
        item is not None
        and getattr(item, "source", None) == "igdb"
        and getattr(item, "media_type", None) == "game"
    ):
        add("franchise", item.provider_franchise_id, item.provider_franchise_name)
        for ref in item.provider_franchise_ids or []:
            add_payload("franchise", ref)
        add("collection", item.provider_collection_id, item.provider_collection_name)
        for ref in item.provider_collection_ids or []:
            add_payload("collection", ref)

    if isinstance(metadata, dict) and source == "igdb":
        add(
            "franchise",
            metadata.get("provider_franchise_id"),
            metadata.get("provider_franchise_name"),
        )
        for ref in metadata.get("provider_franchise_ids") or []:
            add_payload("franchise", ref)
        add(
            "collection",
            metadata.get("provider_collection_id"),
            metadata.get("provider_collection_name"),
        )
        for ref in metadata.get("provider_collection_ids") or []:
            add_payload("collection", ref)

    linked = {}
    for kind, by_id in refs.items():
        route = "franchise_detail" if kind == "franchise" else "collection_detail"
        linked[kind] = [
            {
                "kind": kind,
                "source": "igdb",
                "id": ref["id"],
                "name": ref["name"],
                "href": reverse(
                    route,
                    kwargs={
                        "source": "igdb",
                        "group_id": ref["id"],
                        "name": slugify(ref["name"]) or ref["id"],
                    },
                ),
            }
            for ref in by_id.values()
        ]
    return linked


def web_sidebar_payload(context, kind, title=""):
    """Return the detail sidebar's data in the shape the shared React cards read.

    The web page already holds these values in its template context; this only
    projects them (formatted details, links, image URLs) so the React cards need
    no second fetch.
    """
    if kind == "heading":
        return {"kind": kind, "title": title, "payload": {}}

    from urllib.parse import quote

    from django.urls import reverse
    from django.utils.text import slugify

    from app.templatetags.app_tags import image_url, studio_url

    region = context.get("watch_provider_region")
    providers = context.get("watch_providers")
    if providers is not None:
        providers = [
            {**provider, "image": image_url(provider.get("image"))}
            for provider in providers
        ]
    if kind == "providers":
        return {"kind": kind, "title": title, "payload": primitive({"secondary": {
            "labels": sidebar_labels(),
            "watch_providers": providers,
            "watch_provider_region": region or "UNSET",
        }})}

    media = context.get("media") or {}
    media_type = context.get("media_type")
    viewer = context.get("user")
    viewer = viewer if getattr(viewer, "is_authenticated", False) else None
    from app.services.media_associations import related_media_detail
    from app.services.video_game_associations import video_game_detail
    details, display_details, promotion = project_details(
        media.get("details"), media_type, viewer,
    )
    authors = [
        {
            "name": author.get("name", ""),
            "href": reverse("person_detail", kwargs={
                "source": author["source"],
                "person_id": author["person_id"],
                "name": slugify(author.get("name", "")),
            }),
        }
        for author in context.get("authors_linked") or []
    ]
    studios = [
        {
            "name": studio.get("name") or gettext("Unknown Studio"),
            "href": studio_url(studio),
            "logo": image_url(studio.get("logo")) if studio.get("logo") else "",
        }
        for studio in (context.get("studios_linked") or [])[:12]
    ]
    list_url = reverse(
        "medialist",
        kwargs={"media_type": context.get("parent_media_type") or media_type},
    )
    genre_counts = genre_library_counts(
        viewer, context.get("match_item"), media_type, media.get("genres"),
    )
    genres = [
        {
            "label": gettext(genre),
            "url": f"{list_url}?genre={quote(str(genre))}",
            # None while the tallies are uncached: the cards hide a missing
            # count, but a false zero would read as a real tally.
            "count": genre_counts.get(genre),
        }
        for genre in media.get("genres") or []
    ]
    stats = context.get("collection_stats") or {}
    collection_rows = list(context.get("album_collection_rows") or [])
    for key, label in (
        ("seasons", gettext("Seasons")),
        ("episodes", gettext("Episodes")),
    ):
        if key == "seasons" and media_type == "season":
            continue
        if not stats:
            continue
        collected = stats.get(f"collected_{key}") or 0
        total = stats.get(f"total_{key}") or 0
        value = f"{collected}/{total}"
        if total > 0:
            value += f" \u2022 {round(collected * 100 / total)}%"
        collection_rows.append({"key": key, "label": label, "value": value})
    owned = context.get("collection_entries") or context.get("collection_entry")
    return {"kind": kind, "title": title, "payload": primitive({
        "collection_rows": collection_rows,
        # The empty card's one row; blank whenever there is something to show.
        "collection_empty": "" if collection_rows or owned else gettext("No collection data available"),
        "identity": {"media_type": media_type},
        "public_view": bool(context.get("public_view")),
        "secondary": {
            "related_media": related_media_detail(viewer if not context.get("public_view") else None,
                                                  context.get("match_item")) if kind == "details" else None,
            "video_game": video_game_detail(viewer if not context.get("public_view") else None,
                                             context.get("match_item")) if kind == "details" else None,
            "details": details,
            "display_details": display_details,
            "labels": sidebar_labels(),
            "authors_linked": authors,
            "studios_linked": studios,
            "franchises_linked": context.get("franchises_linked") or [],
            "collections_linked": context.get("collections_linked") or [],
            "author_detail_keys": ["author", "authors", "people"],
            "studio_detail_keys": ["studios", "companies"],
            "book_formats_replaces": "format" if context.get("book_formats") else "",
            "promotion": {
                "fields": promotion["fields"],
                "suppressed_keys": sorted(promotion["suppressed_keys"]),
            },
            "watch_providers": providers,
            "watch_provider_region": region or "UNSET",
            "platform_counts": platform_collection_counts(
                viewer, context.get("match_item"), media.get("details"),
            ),
        },
        "collected_platforms": [
            entry.resolution
            for entry in context.get("collection_entries") or []
            if media_type == "game" and getattr(entry, "resolution", "")
        ],
        "book_formats": context.get("book_formats") or [],
        "tag_sections": [{"title": "Genres", "entries": genres}] if genres else [],
        "titles": {
            "genres": gettext("Genres"),
            "studios": gettext("Studios"),
        },
    })}
