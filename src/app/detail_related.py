"""Build related detail cards without owning request access or fragment decisions."""

import logging

from django.conf import settings
from django.utils.translation import gettext, gettext_noop

from app import helpers
from app.models import Item, MediaTypes, Sources
from app.providers import services, trakt
from app.services import metadata_resolution

logger = logging.getLogger(__name__)

# Stable presentation categories for Related Titles (#2335). Providers return
# relationship keys that are sometimes display names (a Hardcover series name,
# a TMDB collection name); those normalize to ``series``/``collections`` here
# so the viewer's per-media-type display mode never keys off a heading.
RELATED_CATEGORY_LABELS = {
    "series": gettext_noop("Series"),
    "other_editions": gettext_noop("Other Editions"),
    "collections": gettext_noop("Collections"),
    "sequels": gettext_noop("Sequels"),
    "prequels": gettext_noop("Prequels"),
    "parent_game": gettext_noop("Parent game"),
    "expansions": gettext_noop("Expansions"),
    "standalone_expansions": gettext_noop("Standalone expansions"),
    "expanded_games": gettext_noop("Expanded games"),
    "dlcs": gettext_noop("DLCs"),
    "remakes": gettext_noop("Remakes"),
    "remasters": gettext_noop("Remasters"),
    "soundtracks": gettext_noop("Soundtracks"),
    "similar": gettext_noop("Similar media"),
    "related": gettext_noop("Related media"),
    "related_anime": gettext_noop("Related anime"),
    "related_manga": gettext_noop("Related manga"),
    "related_games": gettext_noop("Related games"),
}
RELATED_CATEGORY_ORDER = tuple(RELATED_CATEGORY_LABELS)

_KNOWN_RELATED_KEYS = frozenset(RELATED_CATEGORY_LABELS) | {"recommendations"}

_SUPPORTED_RELATED_CATEGORIES = {
    MediaTypes.BOOK.value: ("series", "other_editions"),
    MediaTypes.MANGA.value: ("related_manga", "series"),
    MediaTypes.COMIC.value: ("series", "related"),
    MediaTypes.MOVIE.value: ("collections", "sequels", "prequels", "similar", "related", "remakes"),
    MediaTypes.TV.value: ("similar", "related", "sequels", "prequels"),
    MediaTypes.ANIME.value: ("related_anime", "similar", "related"),
    MediaTypes.GAME.value: (
        "parent_game", "expansions", "standalone_expansions", "expanded_games", "dlcs",
        "remakes", "remasters", "soundtracks", "collections", "sequels",
    ),
    MediaTypes.SEASON.value: ("similar", "related"),
}


def related_category(name, media_type=None):
    """Map a provider relationship key to its stable presentation category."""
    key = str(name or "")
    if key in _KNOWN_RELATED_KEYS:
        return key
    if media_type == MediaTypes.MOVIE.value:
        return "collections"
    return "series"


def supported_related_categories(media_type):
    """Categories a media type can carry, even when this title has none."""
    return list(_SUPPORTED_RELATED_CATEGORIES.get(str(media_type or ""), ()))


def enrich_detail_seasons(
    media_metadata,
    *,
    media_id,
    source,
    user,
    detail_item,
    render_secondary_only,
    language=None,
):
    """Enrich season metadata in place; defer provider card fetches to the fragment."""
    details = media_metadata.get("details")
    if not isinstance(details, dict):
        details = {}
        media_metadata["details"] = details

    related = media_metadata.setdefault("related", {})
    seasons = related.setdefault("seasons", [])
    has_specials = any(season.get("season_number") == 0 for season in seasons)
    show_title = Item._normalize_title_value(media_metadata.get("title"))

    if (
        render_secondary_only
        and source == Sources.TMDB.value
        and media_metadata.get("tvdb_id")
        and not has_specials
    ):
        try:
            specials_metadata = services.get_media_metadata(
                "tv_with_seasons",
                media_id,
                source,
                [0],
                language=language
                or metadata_resolution.metadata_language_default(user, detail_item),
            )
            if isinstance(specials_metadata, dict) and specials_metadata.get(
                "season/0"
            ):
                enriched_related = specials_metadata.get("related") or {}
                enriched_seasons = enriched_related.get("seasons")
                if isinstance(enriched_seasons, list):
                    related["seasons"] = enriched_seasons
                    seasons = enriched_seasons
        except services.ProviderAPIError:
            logger.warning(
                "Skipping specials enrichment for media_id=%s due to provider API error",
                media_id,
            )

    if (
        render_secondary_only
        and seasons
        and source in {Sources.TMDB.value, Sources.TVDB.value}
    ):
        season_numbers = sorted(
            {
                season_number
                for season in seasons
                for season_number in [season.get("season_number")]
                if season_number is not None
            },
        )
        if season_numbers:
            try:
                grouped_season_metadata = services.get_media_metadata(
                    "tv_with_seasons",
                    media_id,
                    source,
                    season_numbers,
                    language=language
                    or metadata_resolution.metadata_language_default(user, detail_item),
                )
            except services.ProviderAPIError:
                grouped_season_metadata = None
                logger.warning(
                    "Skipping season card enrichment for media_id=%s due to provider API error",
                    media_id,
                )
            if isinstance(grouped_season_metadata, dict):
                for season in seasons:
                    season_number = season.get("season_number")
                    season_payload = grouped_season_metadata.get(
                        f"season/{season_number}",
                    )
                    if not isinstance(season_payload, dict):
                        continue

                    detailed_title = Item._normalize_title_value(
                        season_payload.get("season_title"),
                    )
                    if detailed_title and detailed_title != show_title:
                        season["season_title"] = detailed_title
                    elif season_number == 0:
                        season["season_title"] = gettext("Specials")
                    elif season_number is not None:
                        season["season_title"] = gettext("Season %(number)s") % {"number": season_number}

                    payload_details = season_payload.get("details") or {}
                    if season.get("episode_count") in (None, ""):
                        season["episode_count"] = payload_details.get(
                            "episodes"
                        ) or season_payload.get("max_progress")
                    if season.get("max_progress") in (None, ""):
                        season["max_progress"] = season_payload.get(
                            "max_progress",
                        )
                    merged_details = dict(season.get("details") or {})
                    if merged_details.get("episodes") in (None, ""):
                        merged_details["episodes"] = (
                            season.get("episode_count")
                            or payload_details.get("episodes")
                            or season_payload.get("max_progress")
                        )
                    if merged_details.get("first_air_date") in (None, ""):
                        merged_details["first_air_date"] = payload_details.get(
                            "first_air_date",
                        )
                    season["details"] = merged_details
                    if season.get("first_air_date") in (None, ""):
                        season["first_air_date"] = payload_details.get(
                            "first_air_date",
                        )
                    if season.get("image") in (None, "", settings.IMG_NONE):
                        season["image"] = season_payload.get("image") or season.get(
                            "image",
                        )

    return details, seasons


def add_trakt_related_recommendations(
    metadata, *, source, media_type, media_id, user
):
    """Add Trakt related cards as a second source for Recommendations."""
    related = metadata.get("related")
    if (
        source != Sources.TMDB.value
        or media_type not in (MediaTypes.MOVIE.value, MediaTypes.TV.value)
        or not getattr(user, "show_recommendations", True)
        or not trakt.is_configured(user=user)
        or not isinstance(related, dict)
        or "trakt_recommendations" in related
    ):
        return

    try:
        recommendations = trakt.related_recommendations(
            media_type,
            media_id,
            user=user,
        )
    except services.ProviderAPIError as error:
        logger.warning("Trakt related recommendations unavailable: %s", error)
        return

    if not recommendations:
        return

    # Kept whole, overlaps included: the viewer picks one source at a time.
    related["trakt_recommendations"] = recommendations


def drop_recommendations_if_hidden(request, metadata):
    """Remove the recommendations section when the viewer turned it off.

    Runs before enrichment so the per-card tracking lookups are skipped too.
    """
    if getattr(request.user, "show_recommendations", True):
        return
    related = metadata.get("related")
    if related and {"recommendations", "trakt_recommendations"} & related.keys():
        metadata["related"] = {
            name: items
            for name, items in related.items()
            if name not in ("recommendations", "trakt_recommendations")
        }


def enrich_detail_related_cards(
    request,
    media_metadata,
    *,
    media_type,
    tracking_user,
    preloaded_seasons=None,
):
    """Attach tracking and season labels using the owner selected by the view.

    ``preloaded_seasons`` are the viewer's season rows the page already loaded
    with their episodes; the season cards reuse them.
    """
    for section_name, related_items in media_metadata["related"].items():
        if related_items:
            enriched_related_items = helpers.enrich_items_with_user_data(
                request,
                related_items,
                section_name=section_name,
                user=tracking_user,
                preloaded_seasons=(
                    preloaded_seasons if section_name == "seasons" else None
                ),
                library_media_type=(
                    MediaTypes.ANIME.value
                    if media_type == MediaTypes.ANIME.value
                    and section_name == "seasons"
                    else None
                ),
            )
            if section_name == "seasons":
                for enriched_item, raw_item in zip(
                    enriched_related_items,
                    related_items,
                    strict=False,
                ):
                    if not isinstance(raw_item, dict):
                        continue
                    season_title = Item._normalize_title_value(
                        raw_item.get("season_title"),
                    )
                    show_title = Item._normalize_title_value(raw_item.get("title"))
                    if season_title and season_title != show_title:
                        enriched_item["card_title"] = season_title
                        continue

                    season_number = raw_item.get("season_number")
                    try:
                        season_number = (
                            int(season_number) if season_number is not None else None
                        )
                    except (TypeError, ValueError):
                        season_number = None

                    if season_number == 0:
                        enriched_item["card_title"] = gettext("Specials")
                    elif season_number is not None:
                        enriched_item["card_title"] = gettext("Season %(number)s") % {"number": season_number}

            # For anime shows, tag season items so media_url routes to anime season URLs
            if section_name == "seasons" and media_type == MediaTypes.ANIME.value:
                for enriched_item in enriched_related_items:
                    item_dict = enriched_item.get("item")
                    if isinstance(item_dict, dict):
                        item_dict["route_media_type"] = MediaTypes.ANIME.value

            media_metadata["related"][section_name] = enriched_related_items
