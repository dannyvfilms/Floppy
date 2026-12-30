"""BoardGameGeek (BGG) API provider for board game metadata.

API Documentation: https://boardgamegeek.com/wiki/page/BGG_XML_API2
API Terms: https://boardgamegeek.com/wiki/page/XML_API_Terms_of_Use
"""

import logging
from collections import Counter

import requests
from django.conf import settings
from django.core.cache import cache

from app import helpers
from app.models import MediaTypes, Sources
from app.providers import credentials, services

logger = logging.getLogger(__name__)

base_url = "https://boardgamegeek.com/xmlapi2"

# BGG's /thing endpoint has a max of 20 IDs per request
RESULTS_PER_PAGE = 20

# BGG tags each edition with an English language name, not a code. English is
# left out on purpose: the primary name is already the English title.
LANGUAGE_NAMES = {
    "af": "Afrikaans",
    "ar": "Arabic",
    "bg": "Bulgarian",
    "ca": "Catalan",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "es": "Spanish",
    "et": "Estonian",
    "eu": "Basque",
    "fa": "Persian",
    "fi": "Finnish",
    "fr": "French",
    "he": "Hebrew",
    "hr": "Croatian",
    "hu": "Hungarian",
    "id": "Indonesian",
    "is": "Icelandic",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "nl": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sr": "Serbian",
    "sv": "Swedish",
    "th": "Thai",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "vi": "Vietnamese",
    "zh": "Chinese",
}


def handle_error(error):
    """Handle BGG API errors."""
    if error.response.status_code == requests.codes.unauthorized:
        raise services.ProviderAPIError(
            Sources.BGG.value,
            error,
            "BGG API requires authorization",
        )
    raise services.ProviderAPIError(Sources.BGG.value, error)


def search(query, page):
    """Search for board games on BoardGameGeek."""
    cache_key = (
        f"search_{Sources.BGG.value}_{MediaTypes.BOARDGAME.value}_{query}_{page}"
    )
    data = cache.get(cache_key)

    if data is None:
        # Cache search results separately so page changes don't re-query BGG
        search_results_cache_key = (
            f"search_results_{Sources.BGG.value}_{MediaTypes.BOARDGAME.value}_{query}"
        )
        all_results = cache.get(search_results_cache_key)

        if all_results is None:
            try:
                root = services.api_request(
                    Sources.BGG.value,
                    "GET",
                    f"{base_url}/search",
                    params={"query": query, "type": "boardgame"},
                    headers={
                        "Authorization": f"Bearer {credentials.get('bgg', 'token')}"
                    },
                    response_format="xml",
                )
            except requests.exceptions.HTTPError as error:
                handle_error(error)

            # Parse all results (BGG returns all at once, no server-side pagination)
            all_results = []
            for item in root.findall(".//item"):
                game_id = item.get("id")
                name_elem = item.find("name")
                if name_elem is not None and game_id:
                    all_results.append(
                        {
                            "id": game_id,
                            "name": name_elem.get("value", "Unknown"),
                        }
                    )

            cache.set(search_results_cache_key, all_results)

        # Client-side pagination
        total_results = len(all_results)
        start_idx = (page - 1) * RESULTS_PER_PAGE
        end_idx = start_idx + RESULTS_PER_PAGE
        page_results = all_results[start_idx:end_idx]

        # Fetch thumbnails for this page
        thumbnails = _fetch_thumbnails([r["id"] for r in page_results])

        results = [
            {
                "media_id": r["id"],
                "source": Sources.BGG.value,
                "media_type": MediaTypes.BOARDGAME.value,
                "title": r["name"],
                "image": thumbnails.get(r["id"], settings.IMG_NONE),
            }
            for r in page_results
        ]

        data = helpers.format_search_response(
            page,
            RESULTS_PER_PAGE,
            total_results,
            results,
        )

        cache.set(cache_key, data)

    return data


def _fetch_thumbnails(game_ids):
    """Fetch thumbnail images for a list of game IDs.

    BGG's /thing endpoint accepts at most RESULTS_PER_PAGE IDs per request,
    so we chunk the list and merge the results.
    """
    if not game_ids:
        return {}

    thumbnails = {}
    id_list = list(game_ids)
    for start in range(0, len(id_list), RESULTS_PER_PAGE):
        batch = id_list[start : start + RESULTS_PER_PAGE]
        try:
            root = services.api_request(
                Sources.BGG.value,
                "GET",
                f"{base_url}/thing?id={','.join(batch)}",
                headers={"Authorization": f"Bearer {credentials.get('bgg', 'token')}"},
                response_format="xml",
            )
        except (requests.exceptions.HTTPError, services.ProviderAPIError):
            logger.exception("Failed to fetch thumbnails from BGG")
            continue

        for item in root.findall(".//item"):
            game_id = item.get("id")
            thumbnail_elem = item.find("thumbnail")
            if thumbnail_elem is not None and thumbnail_elem.text:
                thumbnails[game_id] = thumbnail_elem.text
            else:
                image_elem = item.find("image")
                if image_elem is not None and image_elem.text:
                    thumbnails[game_id] = image_elem.text

    return thumbnails


def boardgame(media_id, language=None):
    """Return the metadata for the selected board game from BGG.

    A non-English ``language`` swaps the title for that language's edition name
    and keeps the English primary name as the original title.
    """
    language_name = LANGUAGE_NAMES.get(
        str(language or "").lower().replace("_", "-").split("-")[0],
    )
    # One cached payload per game, so the existing refresh paths can clear it.
    cache_key = f"{Sources.BGG.value}_{MediaTypes.BOARDGAME.value}_{media_id}"
    data = cache.get(cache_key)

    # The edition list is large (hundreds of KB for popular games), so it is
    # only requested when a localized name is actually wanted.
    if data is None or (language_name and "localized_names" not in data):
        params = {"id": media_id, "stats": "1"}
        if language_name:
            params["versions"] = "1"
        try:
            root = services.api_request(
                Sources.BGG.value,
                "GET",
                f"{base_url}/thing",
                params=params,
                headers={"Authorization": f"Bearer {credentials.get('bgg', 'token')}"},
                response_format="xml",
            )
        except requests.exceptions.HTTPError as error:
            handle_error(error)

        item = root.find(".//item")
        if item is None:
            services.raise_not_found_error(Sources.BGG.value, media_id, "boardgame")

        data = {
            "media_id": media_id,
            "source": Sources.BGG.value,
            "source_url": f"https://boardgamegeek.com/boardgame/{media_id}",
            "media_type": MediaTypes.BOARDGAME.value,
            "title": get_title(item),
            "max_progress": None,
            "image": get_image(item),
            "synopsis": get_description(item),
            "genres": get_categories(item),
            "score": get_score(item),
            "score_count": get_score_count(item),
            "details": {
                "year": get_year(item),
                "players": get_players(item),
                "playtime": get_playtime(item),
                "min_age": get_min_age(item),
                "designers": get_designers(item),
                "publishers": get_publishers(item),
            },
        }

        if language_name:
            data["localized_names"] = get_localized_names(item)

        cache.set(cache_key, data)

    data = dict(data)
    localized = data.pop("localized_names", {}).get(language_name)
    if localized and localized != data["title"]:
        data["original_title"] = data["title"]
        data["title"] = data["localized_title"] = localized

    return data


def get_localized_names(item):
    """Return ``{language name: title}`` from the game's editions.

    An edition's ``name`` describes the printing ("German edition 2015"); the
    title on its box is ``canonicalname``. The most common title wins, the
    newest breaking a tie, so one oddly named printing does not decide.
    Editions in one language are trusted first. A multilingual box lists several
    languages but has one title, so it only counts when a language has no
    edition of its own and none of those boxes carries the primary name.
    """
    single, multi = {}, {}
    for version in item.findall("versions/item"):
        name_elem = version.find("canonicalname")
        name = (name_elem.get("value") or "").strip() if name_elem is not None else ""
        if not name:
            continue
        year_elem = version.find("yearpublished")
        year = int(year_elem.get("value") or 0) if year_elem is not None else 0
        languages = [
            link.get("value") for link in version.findall("link[@type='language']")
        ]
        target = single if len(languages) == 1 else multi
        for language in languages:
            target.setdefault(language, []).append((name, year))

    primary = get_title(item)
    names = {}
    for language, editions in {**multi, **single}.items():
        if language not in single and any(name == primary for name, _ in editions):
            continue
        counts = Counter(name for name, _ in editions)
        names[language] = max(
            editions,
            key=lambda edition: (counts[edition[0]], edition[1]),
        )[0]
    return names


def get_title(item):
    """Return the primary name of the game."""
    name_elem = item.find(".//name[@type='primary']")
    return name_elem.get("value", "Unknown") if name_elem is not None else "Unknown"


def get_image(item):
    """Return the image URL."""
    image_elem = item.find("image")
    if image_elem is not None and image_elem.text:
        return image_elem.text
    return settings.IMG_NONE


def get_description(item):
    """Return the description."""
    desc_elem = item.find("description")
    if desc_elem is not None and desc_elem.text:
        return desc_elem.text
    return "No synopsis available"


def get_year(item):
    """Return the year published."""
    year_elem = item.find("yearpublished")
    return year_elem.get("value") if year_elem is not None else None


def get_players(item):
    """Return the player count range."""
    minplayers_elem = item.find("minplayers")
    maxplayers_elem = item.find("maxplayers")
    minplayers = minplayers_elem.get("value") if minplayers_elem is not None else None
    maxplayers = maxplayers_elem.get("value") if maxplayers_elem is not None else None

    if minplayers and maxplayers:
        if minplayers == maxplayers:
            return f"{minplayers} players"
        return f"{minplayers}-{maxplayers} players"
    return None


def get_playtime(item):
    """Return the playing time."""
    playtime_elem = item.find("playingtime")
    playtime = playtime_elem.get("value") if playtime_elem is not None else None
    return f"{playtime} min" if playtime else None


def get_min_age(item):
    """Return the minimum age."""
    minage_elem = item.find("minage")
    minage = minage_elem.get("value") if minage_elem is not None else None
    return f"{minage}+" if minage else None


def get_score(item):
    """Return the average rating."""
    avg_rating_elem = item.find(".//statistics/ratings/average")
    if avg_rating_elem is not None:
        try:
            return round(float(avg_rating_elem.get("value", 0)), 1)
        except ValueError:
            return None
    return None


def get_score_count(item):
    """Return the number of ratings."""
    usersrated_elem = item.find(".//statistics/ratings/usersrated")
    if usersrated_elem is not None:
        try:
            return int(usersrated_elem.get("value", 0))
        except ValueError:
            return None
    return None


def get_categories(item):
    """Return the list of categories."""
    categories = [
        link.get("value")
        for link in item.findall(".//link[@type='boardgamecategory']")
        if link.get("value")
    ]
    return categories or None


def get_designers(item):
    """Return the list of designers."""
    designers = [
        link.get("value")
        for link in item.findall(".//link[@type='boardgamedesigner']")
        if link.get("value")
    ]
    return ", ".join(designers) if designers else None


def get_publishers(item):
    """Return the first few publishers."""
    publishers = [
        link.get("value")
        for link in item.findall(".//link[@type='boardgamepublisher']")[:3]
        if link.get("value")
    ]
    return ", ".join(publishers) if publishers else None
