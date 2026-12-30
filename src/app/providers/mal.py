import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache

from app import helpers
from app.models import MediaTypes, Sources
from app.providers import credentials, services
from app.services import metadata_observations

logger = logging.getLogger(__name__)
base_url = "https://api.myanimelist.net/v2"
base_fields = (
    "title,main_picture,media_type,start_date,end_date,synopsis,status,genres,"
    "mean,num_scoring_users,recommendations,alternative_titles"
)
RATING_FIELDS = "mean,num_scoring_users"
RATING_CACHE_TIMEOUT = 60 * 60 * 24
SEASONAL_CACHE_TIMEOUT = 60 * 60 * 6
SEASONAL_PAGE_SIZE = 100
# MAL reports TV specials separately; the seasonal grid files them as specials.
SEASONAL_FORMAT_ALIASES = {"tv_special": "special"}
MAX_RATING = 10


def handle_error(error):
    """Handle MAL API errors."""
    error_resp = error.response
    status_code = error_resp.status_code

    try:
        error_json = error_resp.json()
    except requests.exceptions.JSONDecodeError as json_error:
        logger.exception("Failed to decode JSON response")
        raise services.ProviderAPIError(Sources.MAL.value, error) from json_error

    if status_code == requests.codes.forbidden:
        details = "API key is missing"
        raise services.ProviderAPIError(Sources.MAL.value, error, details)
    if status_code == requests.codes.bad_request:
        error_message = error_json.get("message")
        if error_message == "Invalid client id":
            details = "Invalid API key"
            raise services.ProviderAPIError(Sources.MAL.value, error, details)
        if error_message == "invalid q":
            return {"data": []}

    raise services.ProviderAPIError(Sources.MAL.value, error)


def rating(media_id):
    """Return a cached MyAnimeList rating pair for an anime ID.

    This deliberately requests only the aggregate rating fields so the daily
    rating sweep does not download full anime metadata for every tracked item.
    ``None`` means MAL returned no usable rating; provider errors are raised so
    callers can preserve the last successful local value.
    """
    normalized_media_id = str(media_id or "").strip()
    if not normalized_media_id:
        return None

    cache_key = f"{Sources.MAL.value}_rating_{normalized_media_id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        response = services.api_request(
            Sources.MAL.value,
            "GET",
            f"{base_url}/anime/{normalized_media_id}",
            params={"fields": RATING_FIELDS},
            headers={"X-MAL-CLIENT-ID": credentials.get("mal", "client_id")},
        )
    except requests.exceptions.HTTPError as error:
        handle_error(error)
        return None

    try:
        mean = float(response.get("mean"))
        rating_count = int(response.get("num_scoring_users"))
    except (AttributeError, TypeError, ValueError):
        result = None
    else:
        result = (
            (mean, rating_count)
            if 0 <= mean <= MAX_RATING and rating_count > 0
            else None
        )

    if result is not None:
        cache.set(cache_key, result, timeout=RATING_CACHE_TIMEOUT)
    return result


def search(media_type, query, page, *, include_nsfw=None):
    """Search for media on MyAnimeList."""
    include_nsfw = settings.MAL_NSFW if include_nsfw is None else include_nsfw
    cache_key = (
        f"search_{Sources.MAL.value}_{media_type}_{query}_{page}_"
        f"nsfw_{int(include_nsfw)}"
    )
    data = cache.get(cache_key)

    if data is None:
        url = f"{base_url}/{media_type}"
        params = {
            "q": query,
            "fields": "media_type,start_date,alternative_titles",
            "limit": settings.PER_PAGE,
        }
        if include_nsfw:
            params["nsfw"] = "true"

        try:
            response = services.api_request(
                Sources.MAL.value,
                "GET",
                url,
                params=params,
                headers={"X-MAL-CLIENT-ID": credentials.get("mal", "client_id")},
            )
        except requests.exceptions.HTTPError as error:
            response = handle_error(error)

        response = response["data"]
        results = [
            {
                "media_id": media["node"]["id"],
                "source": Sources.MAL.value,
                "media_type": media_type,
                "title": get_localized_title(media["node"]) or media["node"]["title"],
                "original_title": media["node"]["title"],
                "localized_title": get_localized_title(media["node"])
                or media["node"]["title"],
                "image": get_image_url(media["node"]),
                "year": get_start_year(media["node"]),
            }
            for media in response
        ]

        data = helpers.format_search_response(
            page,
            100,
            len(results),
            results,
        )

        cache.set(cache_key, data)

    return data


def seasonal_anime(year, season):
    """Return a cached, normalized MAL seasonal anime listing."""
    cache_key = (
        f"{Sources.MAL.value}_season_{year}_{season}_nsfw_{int(settings.MAL_NSFW)}"
    )
    data = cache.get(cache_key)
    if data is not None:
        return data

    data = []
    offset = 0
    while True:
        try:
            response = services.api_request(
                Sources.MAL.value,
                "GET",
                f"{base_url}/anime/season/{year}/{season}",
                params={
                    "fields": "media_type,start_date,alternative_titles,mean,popularity",
                    "limit": SEASONAL_PAGE_SIZE,
                    "offset": offset,
                    **({"nsfw": "true"} if settings.MAL_NSFW else {}),
                },
                headers={"X-MAL-CLIENT-ID": credentials.get("mal", "client_id")},
            )
        except requests.exceptions.HTTPError as error:
            # Raises ProviderAPIError with a readable reason (e.g. invalid key).
            handle_error(error)
            raise
        for entry in response.get("data", []):
            node = entry.get("node") or {}
            media_id = node.get("id")
            if media_id is None:
                continue
            localized_title = get_localized_title(node) or node.get("title") or ""
            media_format = (node.get("media_type") or "").lower()
            data.append(
                {
                    "media_id": str(media_id),
                    "source": Sources.MAL.value,
                    "media_type": MediaTypes.ANIME.value,
                    "title": localized_title,
                    "original_title": node.get("title") or "",
                    "localized_title": localized_title,
                    "image": get_image_url(node),
                    "release_date": node.get("start_date"),
                    "format": SEASONAL_FORMAT_ALIASES.get(media_format, media_format),
                    "score": node.get("mean"),
                    "popularity_rank": node.get("popularity"),
                },
            )
        if not (response.get("paging") or {}).get("next"):
            break
        offset += SEASONAL_PAGE_SIZE

    cache.set(cache_key, data, timeout=SEASONAL_CACHE_TIMEOUT)
    return data


def anime(media_id):
    """Return the metadata for the selected anime or manga from MyAnimeList."""
    cache_key = f"{Sources.MAL.value}_{MediaTypes.ANIME.value}_{media_id}"
    data = None if metadata_observations.needs_fresh_observation() else cache.get(cache_key)

    if data is None:
        url = f"{base_url}/anime/{media_id}"
        params = {
            "fields": f"{base_fields},num_episodes,average_episode_duration,studios,start_season,broadcast,source,related_anime",
        }

        try:
            response = services.api_request(
                Sources.MAL.value,
                "GET",
                url,
                params=params,
                headers={"X-MAL-CLIENT-ID": credentials.get("mal", "client_id")},
            )
        except requests.exceptions.HTTPError as error:
            handle_error(error)

        metadata_observations.mal_record("anime", media_id, response)
        num_episodes = get_number_of_episodes(response)

        data = {
            "media_id": media_id,
            "source": Sources.MAL.value,
            "source_url": f"https://myanimelist.net/anime/{media_id}",
            "media_type": MediaTypes.ANIME.value,
            **get_title_fields(response),
            "max_progress": num_episodes,
            "image": get_image_url(response),
            "synopsis": get_synopsis(response),
            "genres": get_genres(response),
            "score": get_score(response),
            "score_count": response.get("num_scoring_users"),
            "details": {
                "format": get_format(response),
                "start_date": response.get("start_date"),
                "end_date": response.get("end_date"),
                "status": get_readable_status(response),
                "episodes": num_episodes,
                "runtime": get_runtime(response),
                "studios": get_studios(response),
                "season": get_season(response),
                "broadcast": get_broadcast(response),
                "source": get_source(response),
            },
            "related": {
                "related_anime": get_related(
                    response.get("related_anime"),
                    MediaTypes.ANIME.value,
                ),
                "recommendations": get_related(
                    response.get("recommendations"),
                    MediaTypes.ANIME.value,
                ),
            },
        }

        cache.set(cache_key, data)

    return data


def manga(media_id):
    """Return the metadata for the selected anime or manga from MyAnimeList."""
    cache_key = f"{Sources.MAL.value}_{MediaTypes.MANGA.value}_{media_id}"
    data = cache.get(cache_key)

    if data is None:
        url = f"{base_url}/manga/{media_id}"
        params = {
            "fields": f"{base_fields},num_chapters,num_volumes,related_manga,recommendations",
        }

        try:
            response = services.api_request(
                Sources.MAL.value,
                "GET",
                url,
                params=params,
                headers={"X-MAL-CLIENT-ID": credentials.get("mal", "client_id")},
            )
        except requests.exceptions.HTTPError as error:
            handle_error(error)

        num_chapters = get_number_of_episodes(response)
        num_volumes = _positive_int(response.get("num_volumes"))

        data = {
            "media_id": media_id,
            "source": Sources.MAL.value,
            "source_url": f"https://myanimelist.net/manga/{media_id}",
            "media_type": MediaTypes.MANGA.value,
            **get_title_fields(response),
            "image": get_image_url(response),
            "synopsis": get_synopsis(response),
            "max_progress": num_chapters,
            "max_progress_volumes": num_volumes,
            "genres": get_genres(response),
            "score": get_score(response),
            "score_count": get_score_count(response),
            "details": {
                "format": get_format(response),
                "start_date": response.get("start_date"),
                "end_date": response.get("end_date"),
                "status": get_readable_status(response),
                "number_of_chapters": num_chapters,
                "number_of_volumes": num_volumes,
            },
            "related": {
                "related_manga": get_related(
                    response.get("related_manga"),
                    MediaTypes.MANGA.value,
                ),
                "recommendations": get_related(
                    response.get("recommendations"),
                    MediaTypes.MANGA.value,
                ),
            },
        }

        cache.set(cache_key, data)

    return data


def _positive_int(value):
    """Return a positive integer from a provider field, or None."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def get_format(response):
    """Return the original type of the media."""
    media_format = response["media_type"]

    # MAL return tv in metadata for anime
    if media_format == "tv":
        return "Anime"
    if media_format in ("ova", "ona"):
        return media_format.upper()
    return media_format.replace("_", " ").title()


def get_image_url(response):
    """Return the image URL for the media."""
    # when no picture, main_picture is not present in the response
    # e.g anime: 38869
    picture = response.get("main_picture")
    return (picture.get("large") or settings.IMG_NONE) if isinstance(picture, dict) else settings.IMG_NONE


def get_localized_title(response):
    """Return an English/localized MAL title when available."""
    alternative_titles = response.get("alternative_titles") or {}
    english_title = alternative_titles.get("en")

    if isinstance(english_title, list):
        english_title = next(
            (
                title
                for title in english_title
                if isinstance(title, str) and title.strip()
            ),
            None,
        )

    if isinstance(english_title, str):
        english_title = english_title.strip()

    if english_title:
        return english_title

    # MAL leaves "en" blank for some entries and keeps the English name only
    # in synonyms, which carry no language tag; use the first one that is not
    # a copy of the main title.
    original_title = (response.get("title") or "").strip()
    return next(
        (
            title.strip()
            for title in alternative_titles.get("synonyms") or []
            if isinstance(title, str)
            and title.strip()
            and title.strip() != original_title
        ),
        None,
    )


def get_title_fields(response):
    """Return normalized title fields for MAL metadata."""
    original_title = response.get("title")
    localized_title = get_localized_title(response) or original_title

    return {
        "title": localized_title or original_title or "",
        "original_title": original_title,
        "localized_title": localized_title,
    }


def get_start_year(response):
    """Return the start year for a MAL search node if present."""
    start_date = response.get("start_date")
    if start_date:
        try:
            return int(str(start_date).split("-")[0])
        except (TypeError, ValueError):
            return None

    start_season = response.get("start_season")
    if start_season and isinstance(start_season, dict):
        return start_season.get("year")

    return None


def get_readable_status(response):
    """Return the status in human-readable format."""
    # Map status to human-readable values
    status_map = {
        "finished_airing": "Finished",
        "currently_airing": "Airing",
        "not_yet_aired": "Upcoming",
        "finished": "Finished",
        "currently_publishing": "Publishing",
        "not_yet_published": "Upcoming",
        "on_hiatus": "On Hiatus",
        "discontinued": "Discontinued",
    }
    if response["status"] in status_map:
        return status_map[response["status"]]
    return response["status"].replace("_", " ").title()


def get_synopsis(response):
    """Add the synopsis to the response."""
    # when no synopsis, value from response is empty string
    # e.g manga: 160219
    if response["synopsis"] == "":
        return "No synopsis available."
    return response["synopsis"]


def get_number_of_episodes(response):
    """Return the number of episodes for the media."""
    # when unknown episodes, value from response is 0
    # e.g manga: 160219
    try:
        episodes = response["num_episodes"]
    except KeyError:
        episodes = response["num_chapters"]

    return episodes if episodes != 0 else None


def get_runtime(response):
    """Return the average episode duration."""
    # when unknown duration, value from response is 0
    # e.g anime: 43333
    duration = response["average_episode_duration"]

    # Convert average_episode_duration to hours and minutes
    if duration:
        # duration are in seconds
        hours, minutes = divmod(int(duration / 60), 60)
        return f"{hours}h {minutes}m" if hours > 0 else f"{minutes} min"
    return None


def get_genres(response):
    """Return the genres for the media."""
    # when unknown genres, genres key is not present in the response
    # e.g manga: 151971
    if response.get("genres"):
        return [genre["name"] for genre in response["genres"]]
    return None


def get_studios(response):
    """Return the studios for the media."""
    # when unknown studio, studios is an empty list
    # e.g anime: 43333

    if response["studios"]:
        return [studio["name"] for studio in response["studios"]]
    return None


def get_season(response):
    """Return the season for the media."""
    # when unknown start season, no start_season key in response
    # e.g anime: 43333
    try:
        season = response["start_season"]
        return f"{season['season'].title()} {season['year']}"
    except KeyError:
        return None


def get_broadcast(response):
    """Return the broadcast day and time for the media."""
    start_date = response.get("start_date")
    if not start_date:
        return None

    # when unknown broadcast, value is not present in the response
    # e.g anime: 38869
    broadcast = response.get("broadcast")
    if not broadcast:
        return None

    # when unknown start time, value is not present in the broadcast dict
    start_time = broadcast.get("start_time") if broadcast else None
    if not start_time:
        return None

    japan_timezone = ZoneInfo("Asia/Tokyo")
    # Try parsing with different date formats
    try:
        date_obj = datetime.strptime(start_date, "%Y-%m-%d").replace(
            tzinfo=japan_timezone,
        )
    except ValueError:
        date_obj = datetime.strptime(start_date, "%Y-%m").replace(tzinfo=japan_timezone)

    broadcast_time_japan = datetime.strptime(
        f"{date_obj.strftime('%Y-%m-%d')} {start_time}",
        "%Y-%m-%d %H:%M",
    ).replace(tzinfo=japan_timezone)

    broadcast_time_local = broadcast_time_japan.astimezone(settings.TZ)
    return broadcast_time_local.strftime("%A %H:%M")


def get_source(response):
    """Return the source for the media."""
    # when unknown source, value from response is empty string
    # e.g anime: 32253
    try:
        return response["source"].replace("_", " ").title()
    except KeyError:
        return None


def get_score(response):
    """Return the score for the media."""
    # when num_scoring_users is small, the response does not include this field.
    score = response.get("mean")
    return round(score, 1) if type(score) in (int, float) else None


def get_score_count(response):
    """Return the score count for the media."""
    if get_score(response):
        return response["num_scoring_users"]
    return 0


def get_related(related_medias, media_type):
    """Return list of related media for the selected media."""
    if related_medias:
        return [
            {
                "media_id": media["node"]["id"],
                "source": Sources.MAL.value,
                "title": media["node"]["title"],
                "media_type": media_type,
                "image": get_image_url(media["node"]),
                "year": get_start_year(media["node"]),
            }
            for media in related_medias
        ]
    return []
