"""TVDB metadata provider."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from app import helpers
from app.helpers import coerce_int as _coerce_int
from app.helpers import coerce_list as _coerce_list
from app.models import MediaTypes, Sources
from app.providers import credentials, services, tmdb
from app.services import episode_evidence, metadata_observations

logger = logging.getLogger(__name__)

RATING_SCALE_MAX = 10  # upper bound of a 0-10 rating scale
PERCENT_SCALE_MAX = 100  # upper bound of a 0-100 percent-style rating scale

base_url = "https://api4.thetvdb.com/v4"
TVDB_CACHE_NAMESPACE = f"{Sources.TVDB.value}_v4"
TOKEN_CACHE_KEY = f"{TVDB_CACHE_NAMESPACE}_access_token"
TOKEN_CACHE_TIMEOUT = 60 * 60 * 12
TVDB_METADATA_CACHE_TIMEOUT = 60 * 60 * 12
TVDB_TRANSLATION_FAILURE_CACHE_TIMEOUT = 60
PREFERRED_TRANSLATION_CODES = ("eng", "en", "eng-us", "en-us")

# TVDB v4 paginates `series/{id}/episodes/default/{lang}` at 500 rows/page;
# this bounds how many pages `_fetch_series_episode_translations` will follow
# so a malformed/looping `links.next` can't turn into an unbounded fetch.
EPISODE_TRANSLATIONS_MAX_PAGES = 50

# Sentinel distinguishing "no preloaded translation was passed" (fall back to
# the per-entity HTTP fetch) from "a preload was passed and came back empty"
# (skip the fetch, there's nothing to apply). `None` is a valid empty preload.
_NO_PRELOADED_TRANSLATION = object()
_EPISODE_TRANSLATIONS_UNAVAILABLE = "__tvdb_episode_translations_unavailable__"

# ISO 639-1 -> TVDB's ISO 639-2/B three-letter language codes.
# Covers the languages TMDB_LANG is realistically set to; unmapped codes fall
# back to English.
ISO_639_1_TO_TVDB = {
    "en": "eng", "ja": "jpn", "fr": "fra", "de": "deu", "es": "spa",
    "it": "ita", "pt": "por", "ru": "rus", "ko": "kor", "zh": "zho",
    "nl": "nld", "sv": "swe", "no": "nor", "da": "dan", "fi": "fin",
    "pl": "pol", "tr": "tur", "ar": "ara", "he": "heb", "hi": "hin",
    "th": "tha", "vi": "vie", "id": "ind", "cs": "ces", "el": "ell",
    "hu": "hun", "ro": "ron", "uk": "ukr",
}


def _preferred_language_code(language: str | None = None) -> str:
    """Return the TVDB (3-letter) language code for the given (or default) language."""
    primary = str(language or settings.TMDB_LANG or "en").strip().lower().split("-")[0]
    return ISO_639_1_TO_TVDB.get(primary, "eng")


def _cache_key(*parts: object) -> str:
    """Return a versioned TVDB cache key."""
    return "_".join([TVDB_CACHE_NAMESPACE, *[str(part) for part in parts]])


def _series_extended_cache_key(media_id, language=None):
    """Return the cache key for a raw, translated series extended payload."""
    return _cache_key(
        "series_extended",
        media_id,
        _preferred_language_code(language),
    )


def _get_series_extended(media_id, language=None, *, refresh=False):
    """Return one cached, translated series extended payload."""
    cache_key = _series_extended_cache_key(media_id, language)
    data = None if refresh or metadata_observations.needs_fresh_observation() else cache.get(cache_key)
    if data is None:
        record = _unwrap_data(_request(f"series/{media_id}/extended"))
        if not isinstance(record, dict):
            return {}
        data = _with_preferred_translation(
            record,
            "series",
            language,
        )
        if metadata_observations.collecting():
            metadata_observations.tvdb_record(
                "tv", media_id, data, language, artwork_types=_observation_artwork_types(data)
            )
        cache.set(cache_key, data, timeout=TVDB_METADATA_CACHE_TIMEOUT)
    return data


def _observation_artwork_types(row):
    artwork = row.get("artworks")
    if not isinstance(artwork, list) or not artwork:
        return {} if artwork == [] else None
    key = _cache_key("artwork_types")
    types = cache.get(key)
    if types is None:
        try:
            catalogue = _unwrap_data(_request("artwork/types"))
        except services.ProviderAPIError:
            return None
        if not isinstance(catalogue, list):
            return None
        types = {
            str(entry["id"]): str(entry["name"]).strip().lower()
            for entry in catalogue
            if isinstance(entry, dict) and entry.get("id") and entry.get("name")
        }
        if not types:
            return None
        cache.set(key, types, timeout=TVDB_METADATA_CACHE_TIMEOUT)
    if any(not isinstance(entry, dict) or str(entry.get("type")) not in types for entry in artwork):
        return None
    return types


def _series_episode_translations_cache_key(series_id, language=None):
    """Return the cache key for a series' bulk episode translations."""
    return _cache_key(
        "series_episode_translations",
        series_id,
        _preferred_language_code(language),
    )


def metadata_cache_keys(media_id, season_number=None, language=None):
    """Return all versioned TVDB cache keys for a series or season."""
    preferred_language = _preferred_language_code(language)
    keys = []
    for routed_media_type in (MediaTypes.TV.value, MediaTypes.ANIME.value):
        keys.extend(
            [
                _cache_key(routed_media_type, media_id),
                _cache_key(routed_media_type, media_id, preferred_language),
                # Evict route-qualified raw keys written before raw extended
                # payload ownership was shared between TV and anime routes.
                _cache_key(
                    "series_extended",
                    routed_media_type,
                    media_id,
                    preferred_language,
                ),
            ],
        )
        if season_number is not None:
            keys.append(
                _season_cache_key(
                    media_id,
                    season_number,
                    routed_media_type,
                    language,
                ),
            )
    keys.append(_series_extended_cache_key(media_id, language))
    keys.append(_series_episode_translations_cache_key(media_id, language))
    return keys


def enabled(user=None) -> bool:
    """Return whether TVDB is configured."""
    return credentials.is_configured("tvdb", user)


def handle_error(error, user=None, *, expected_status=None):
    """Handle TVDB API errors."""
    response = getattr(error, "response", None)
    status_code = getattr(response, "status_code", None)
    if status_code == requests.codes.unauthorized:
        cache.delete(_token_cache_key(user))
    raise services.ProviderAPIError(
        Sources.TVDB.value, error, expected_status=expected_status
    )


def _unwrap_data(payload: Any):
    """Return the data envelope payload when present."""
    if isinstance(payload, dict) and "data" in payload:
        if "status" in payload and payload["status"] != "success":
            return None
        return payload.get("data")
    return payload


def _coerce_episode_count(series_data) -> int | None:
    """Return the series episode count as a number, never as an episode list.

    TVDB omits `numberOfEpisodes` on some series (e.g. long-running anime) while
    the extended payload carries `episodes` as a list of rows. Returning that
    list left downstream consumers rendering it verbatim, so fall back to its
    length instead.
    """
    count = series_data.get("numberOfEpisodes")
    if isinstance(count, int) and not isinstance(count, bool) and count > 0:
        return count

    episodes = series_data.get("episodes")
    if isinstance(episodes, list):
        return len(episodes) or None
    if isinstance(episodes, int) and not isinstance(episodes, bool) and episodes > 0:
        return episodes
    return None


def _normalize_text_value(value) -> str | None:
    """Collapse provider text payloads into a displayable string."""
    if value in (None, ""):
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    if isinstance(value, dict):
        for key in (
            "name",
            "title",
            "value",
            "text",
            "overview",
            "overviewText",
            "originalName",
            "seriesName",
            "episodeName",
        ):
            normalized = _normalize_text_value(value.get(key))
            if normalized:
                return normalized
        return None
    if isinstance(value, list):
        for entry in value:
            normalized = _normalize_text_value(entry)
            if normalized:
                return normalized
        return None

    text = str(value).strip()
    return text or None


def _normalize_language_code(value) -> str:
    """Return a normalized language code string."""
    if not value:
        return ""
    code = str(value).strip().lower().replace("_", "-")
    if code.startswith("eng"):
        return "eng"
    if code.startswith("en"):
        return "en"
    if code == "english":
        return "eng"
    return code


def _is_preferred_translation_code(code: str, language: str | None = None) -> bool:
    """Return whether a language code matches the preferred UI locale."""
    preferred = _preferred_language_code(language)
    normalized = _normalize_language_code(code)
    return normalized in {preferred, preferred[:2]} or (
        preferred == "eng" and normalized in PREFERRED_TRANSLATION_CODES
    )


def _translation_language(entry: dict | None) -> str:
    """Return the language code attached to a translation row."""
    if not isinstance(entry, dict):
        return ""

    for key in (
        "language",
        "languageCode",
        "lang",
        "locale",
        "abbreviation",
        "twoLetterCode",
        "threeLetterCode",
        "iso6391",
        "iso6392",
        "iso_639_1",
        "iso_639_2",
    ):
        raw_value = entry.get(key)
        if isinstance(raw_value, dict):
            raw_value = (
                raw_value.get("code")
                or raw_value.get("abbreviation")
                or raw_value.get("name")
            )
        normalized = _normalize_language_code(raw_value)
        if normalized:
            return normalized

    return ""


def _translation_entry_value(entry: Any, key: str) -> str | None:
    """Return a translated field value from a translation row."""
    if not isinstance(entry, dict):
        return _normalize_text_value(entry)

    candidate_keys = [key]
    if key == "name":
        candidate_keys.extend(
            ["title", "value", "text", "seriesName", "episodeName", "seasonName"],
        )
    elif key == "overview":
        candidate_keys.extend(["overviewText", "text", "value", "description"])
    else:
        candidate_keys.extend(["value", "text"])

    for candidate in candidate_keys:
        normalized = _normalize_text_value(entry.get(candidate))
        if normalized:
            return normalized

    return None


def _pick_preferred_translation(
    entries, key: str, language: str | None = None
) -> str | None:
    """Return the preferred translated value from an entry list."""
    fallback = None
    for entry in _coerce_list(entries):
        value = _translation_entry_value(entry, key)
        if not value:
            continue
        if isinstance(entry, dict) and _is_preferred_translation_code(
            _translation_language(entry),
            language,
        ):
            return value
        if fallback is None:
            fallback = value
    return fallback


def _token_cache_key(user=None) -> str:
    """Return the token cache key for whichever credentials are in play."""
    suffix = credentials.cache_suffix("tvdb", "api_key", "pin", user=user)
    return f"{TOKEN_CACHE_KEY}_{suffix}"


def _get_token(user=None) -> str:
    """Return a cached TVDB bearer token."""
    cache_key = _token_cache_key(user)
    token = cache.get(cache_key)
    if token:
        return token

    payload = {"apikey": credentials.get("tvdb", "api_key", user=user)}
    pin = credentials.get("tvdb", "pin", user=user)
    if pin:
        payload["pin"] = pin

    try:
        response = services.api_request(
            Sources.TVDB.value,
            "POST",
            f"{base_url}/login",
            params=payload,
            headers={"Content-Type": "application/json"},
        )
    except requests.exceptions.HTTPError as error:
        handle_error(error)

    token = (_unwrap_data(response) or {}).get("token")
    if not token:
        msg = "TVDB login did not return a token"
        raise ValueError(msg)

    cache.set(cache_key, token, timeout=TOKEN_CACHE_TIMEOUT)
    return token


def _request(
    path: str, *, params=None, retry: bool = True, user=None, expected_status=None
):
    """Make an authenticated TVDB request."""
    services.require_live_provider(Sources.TVDB.value)
    if not enabled(user):
        msg = "TVDB is not configured"
        raise ValueError(msg)

    try:
        return services.api_request(
            Sources.TVDB.value,
            "GET",
            f"{base_url}/{path.lstrip('/')}",
            params=params,
            headers={
                "Authorization": f"Bearer {_get_token(user)}",
                "Accept": "application/json",
            },
        )
    except requests.exceptions.HTTPError as error:
        if (
            retry
            and getattr(getattr(error, "response", None), "status_code", None)
            == requests.codes.unauthorized
        ):
            cache.delete(_token_cache_key(user))
            return _request(
                path,
                params=params,
                retry=False,
                user=user,
                expected_status=expected_status,
            )
        handle_error(error, user, expected_status=expected_status)


def _parse_tvdb_datetime(value):
    """Return a timezone-aware datetime for known TVDB date strings."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if timezone.is_aware(value) else timezone.make_aware(value)

    value = str(value).strip()
    if not value:
        return None

    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            dt = datetime.strptime(value, fmt)  # noqa: DTZ007  # date-only value; no timezone applies
            return dt if timezone.is_aware(dt) else timezone.make_aware(dt)
        except ValueError:
            continue

    normalized = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return dt if timezone.is_aware(dt) else timezone.make_aware(dt)


def _get_name(row: dict | None) -> str:
    """Return the best available title for a TVDB entity."""
    row = row or {}
    return (
        _normalize_text_value(row.get("name"))
        or _normalize_text_value(row.get("seriesName"))
        or _normalize_text_value(row.get("episodeName"))
        or _normalize_text_value(row.get("title"))
        or ""
    )


def _find_translation(row: dict | None, *keys: str, language: str | None = None):
    """Return translated text from nested translation payloads."""
    row = row or {}
    translations = row.get("translations") or {}
    if isinstance(translations, dict):
        preferred = _preferred_language_code(language)
        lang_keys = dict.fromkeys((preferred, preferred[:2], "eng", "en", "eng-US"))
        for lang_key in lang_keys:
            lang_payload = translations.get(lang_key)
            if not isinstance(lang_payload, dict):
                continue
            for key in keys:
                value = _normalize_text_value(lang_payload.get(key))
                if value:
                    return value

        # Some TVDB payloads store translations in arrays keyed by name/overview.
        for key in keys:
            nested = translations.get(key)
            value = _pick_preferred_translation(nested, key, language)
            if value:
                return value
    return None


def _get_translation(entity_type: str, entity_id: Any, *, language: str | None = None):
    """Return a cached TVDB translation payload for an entity when available."""
    if not entity_id:
        return {}

    # `language` here is already a resolved TVDB 3-letter code (see
    # _with_preferred_translation) - only resolve from ISO-639-1 when absent.
    language = language or _preferred_language_code()

    cache_key = _cache_key("translation", entity_type, entity_id, language)
    cached = cache.get(cache_key)
    if cached is not None and (cached or not metadata_observations.collecting()):
        return cached

    try:
        # A 404 means TVDB has no translation in this language, which is common
        # for seasons and not a fault.
        payload = (
            _unwrap_data(
                _request(
                    f"{entity_type}/{entity_id}/translations/{language}",
                    expected_status=requests.codes.not_found,
                )
            )
            or {}
        )
    except services.ProviderAPIError as error:
        if metadata_observations.collecting() and error.status_code != requests.codes.not_found:
            raise
        payload = {}

    cache.set(cache_key, payload)
    return payload


def _fetch_series_episode_translations(
    series_id: Any, language: str
) -> dict[str, dict] | None:
    """Return every episode's translated name/overview for a series, id-keyed.

    TVDB v4's `series/{id}/episodes/default/{lang}` bulk endpoint returns
    every episode across all seasons already translated into `language`, up
    to 500 episodes per page - one or two requests total even for TVDB's
    largest shows, instead of the one-request-per-episode approach this
    replaces. Missing translations come back as `null` name/overview (mirrors
    a 404 from the single-episode `translations/{lang}` endpoint), so those
    episodes are simply left out of the returned map.
    """
    translations: dict[str, dict] = {}
    page = 0
    while page < EPISODE_TRANSLATIONS_MAX_PAGES:
        try:
            raw_response = _request(
                f"series/{series_id}/episodes/default/{language}",
                params={"page": page},
            )
        except services.ProviderAPIError as error:
            if metadata_observations.collecting() and error.status_code != requests.codes.not_found:
                raise
            logger.warning(
                "TVDB bulk episode translation lookup failed "
                "series_id=%s language=%s page=%s: %s",
                series_id,
                language,
                page,
                error,
            )
            return None

        response = _unwrap_data(raw_response) or {}
        rows = response.get("episodes") or []
        for row in rows:
            if not isinstance(row, dict) or row.get("id") is None:
                continue
            entry = {
                key: value
                for key, value in (
                    ("name", _normalize_text_value(row.get("name"))),
                    ("overview", _normalize_text_value(row.get("overview"))),
                )
                if value
            }
            if entry:
                entry["language"] = _translation_language(row) or language
                if not _translation_language(row):
                    entry["_untagged_translation"] = True
                translations[str(row["id"])] = entry

        links = raw_response.get("links") if isinstance(raw_response, dict) else None
        if not isinstance(links, dict) or not links.get("next"):
            break
        if not rows:
            logger.warning(
                "TVDB bulk episode translation lookup returned an empty page "
                "before pagination ended series_id=%s language=%s page=%s",
                series_id,
                language,
                page,
            )
            return None
        page += 1
    else:
        logger.warning(
            "TVDB bulk episode translation lookup reached the page limit "
            "series_id=%s language=%s max_pages=%s",
            series_id,
            language,
            EPISODE_TRANSLATIONS_MAX_PAGES,
        )
        return None

    return translations


def _get_series_episode_translations(
    series_id: Any, language: str | None = None
) -> dict[str, dict]:
    """Return a cached id -> translation map for every episode in a series."""
    if not series_id:
        return {}

    language = _preferred_language_code(language)
    cache_key = _series_episode_translations_cache_key(series_id, language)
    cached = cache.get(cache_key)
    if cached is not None:
        if cached != _EPISODE_TRANSLATIONS_UNAVAILABLE:
            return cached
        if not metadata_observations.collecting():
            return {}

    translations = _fetch_series_episode_translations(series_id, language)
    if translations is None:
        # Do not retain a partial result as if it were complete. The short
        # negative cache prevents every selected season from retrying the same
        # failed bulk lookup while preserving a later recovery attempt.
        cache.set(
            cache_key,
            _EPISODE_TRANSLATIONS_UNAVAILABLE,
            timeout=TVDB_TRANSLATION_FAILURE_CACHE_TIMEOUT,
        )
        return {}

    cache.set(cache_key, translations, timeout=TVDB_METADATA_CACHE_TIMEOUT)
    return translations


def _with_preferred_translation(
    row: dict | None,
    entity_type: str,
    language: str | None = None,
    *,
    preloaded_translation=_NO_PRELOADED_TRANSLATION,
):
    """Attach the preferred translation payload to a TVDB entity.

    `preloaded_translation`, when passed, is used as-is instead of fetching
    one over HTTP. This lets bulk-translation callers (see
    `_normalize_episode_rows`) avoid a per-entity request entirely.
    """
    row = row or {}
    entity_id = row.get("id")
    if not entity_id:
        return row

    language = _preferred_language_code(language)
    translation = (
        _get_translation(entity_type, entity_id, language=language)
        if preloaded_translation is _NO_PRELOADED_TRANSLATION
        else preloaded_translation
    )
    if not isinstance(translation, dict) or not translation:
        return row

    updated = dict(row)
    translations = updated.get("translations") or {}
    translations = {} if not isinstance(translations, dict) else dict(translations)

    preferred_payload = translations.get(language)
    if not isinstance(preferred_payload, dict):
        preferred_payload = {}
    preferred_payload.update(
        {key: value for key, value in translation.items() if value not in (None, "")},
    )
    translations[language] = preferred_payload
    updated["translations"] = translations
    if not _translation_language(translation) or translation.get("_untagged_translation"):
        updated["_untagged_translation"] = language
    return updated


def _get_title_fields(row: dict | None, language: str | None = None):
    """Return normalized title fields for TVDB entities."""
    row = row or {}
    localized_title = _find_translation(row, "name", language=language) or _get_name(row)
    original_title = (
        _normalize_text_value(row.get("originalName"))
        or _normalize_text_value(row.get("original_name"))
        or _normalize_text_value(row.get("aliases"))
        or localized_title
    )
    return {
        "title": localized_title or original_title or "",
        "original_title": original_title,
        "localized_title": localized_title or original_title,
    }


def _search_title_key(value) -> str:
    """Normalize a title for provider-search relevance comparisons."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", str(value or "").casefold())).strip()


def _search_result_rank(result: dict, query: str) -> tuple[int, int]:
    """Rank direct title matches ahead of TVDB's broader search matches."""
    normalized_query = _search_title_key(query)
    if not normalized_query:
        return (0, 0)

    titles = {
        _search_title_key(result.get(field))
        for field in ("title", "localized_title", "original_title")
    }
    titles.discard("")
    if normalized_query in titles:
        return (0, 0)
    if any(title.startswith(normalized_query) for title in titles):
        return (1, 0)
    if any(normalized_query in title for title in titles):
        return (2, 0)
    return (3, 0)


def _artwork_image(artwork: dict) -> str | None:
    """Return the image URL from a single TVDB artwork entry."""
    for key in ("image", "thumbnail", "url"):
        value = artwork.get(key)
        if value:
            return value
    return None


def _get_image(row: dict | None, language: str | None = None):
    """Return the best image URL for a TVDB entity, preferring artwork in language."""
    row = row or {}
    for key in ("image", "image_url", "thumbnail", "poster", "poster_url"):
        value = row.get(key)
        if value:
            return value

    artworks = [a for a in (row.get("artworks") or []) if isinstance(a, dict)]
    if not artworks:
        return settings.IMG_NONE

    preferred = _preferred_language_code(language)
    for artwork in artworks:
        if _normalize_language_code(artwork.get("language")) in {
            preferred,
            preferred[:2],
        }:
            value = _artwork_image(artwork)
            if value:
                return value

    for artwork in artworks:
        if not artwork.get("language"):
            value = _artwork_image(artwork)
            if value:
                return value

    for artwork in artworks:
        value = _artwork_image(artwork)
        if value:
            return value

    return settings.IMG_NONE


def _get_genres(row: dict | None):
    """Return genre names for a TVDB entity."""
    genres = []
    for genre in _coerce_list((row or {}).get("genres")):
        name = genre.get("name") if isinstance(genre, dict) else genre
        if name:
            genres.append(str(name))
    return genres or None


def series_has_anime_genre(
    media_id,
    *,
    routed_media_type=MediaTypes.TV.value,
    tv_data=None,
):
    """Return whether a TVDB series is tagged with the Anime genre."""
    if not enabled():
        return False

    if not isinstance(tv_data, dict):
        tv_data = tv(media_id, routed_media_type=routed_media_type)
    if not isinstance(tv_data, dict):
        return False

    from app import metadata_utils

    genres = metadata_utils.extract_metadata_genres(tv_data)
    return metadata_utils.genre_list_has_name(
        genres,
        metadata_utils.ANIME_SUPPLEMENT_GENRE,
    )


def _get_remote_ids_map(row: dict | None) -> dict[str, str]:
    """Return normalized remote IDs for a TVDB entity."""
    remote_ids: dict[str, str] = {}
    for remote_id in _coerce_list((row or {}).get("remoteIds")):
        if not isinstance(remote_id, dict):
            continue
        source_name = str(
            remote_id.get("sourceName")
            or remote_id.get("type")
            or remote_id.get("source")
            or ""
        ).lower()
        value = str(remote_id.get("id") or remote_id.get("value") or "").strip()
        if not value:
            continue
        if "imdb" in source_name:
            remote_ids["imdb_id"] = value
        elif "tmdb" in source_name or "themoviedb" in source_name:
            # TVDB sometimes stores TMDB's URL form "<id>-<slug>"; keep the number.
            tmdb_match = re.match(r"\d+", value)
            if tmdb_match:
                remote_ids["tmdb_id"] = tmdb_match.group()
        elif "tvdb" in source_name:
            remote_ids["tvdb_id"] = value
        elif "mal" in source_name or "myanimelist" in source_name:
            remote_ids["mal_id"] = value
        elif "anilist" in source_name:
            remote_ids["anilist_id"] = value

    if (row or {}).get("id"):
        remote_ids.setdefault("tvdb_id", str(row["id"]))
    return remote_ids


def _get_external_links(row: dict | None):
    """Return external links for a TVDB entity."""
    remote_ids = _get_remote_ids_map(row)
    links = {
        "TVDB": f"https://www.thetvdb.com/dereferrer/series/{remote_ids['tvdb_id']}"
        if remote_ids.get("tvdb_id")
        else None,
        "IMDb": f"https://www.imdb.com/title/{remote_ids['imdb_id']}/"
        if remote_ids.get("imdb_id")
        else None,
        "TMDB": f"https://www.themoviedb.org/tv/{remote_ids['tmdb_id']}"
        if remote_ids.get("tmdb_id")
        else None,
        "MyAnimeList": f"https://myanimelist.net/anime/{remote_ids['mal_id']}"
        if remote_ids.get("mal_id")
        else None,
        "AniList": f"https://anilist.co/anime/{remote_ids['anilist_id']}"
        if remote_ids.get("anilist_id")
        else None,
    }
    return {name: url for name, url in links.items() if url}


def _get_synopsis(row: dict | None, language: str | None = None):
    """Return overview text for a TVDB entity."""
    row = row or {}
    return (
        _find_translation(row, "overview", language=language)
        or _normalize_text_value(row.get("overview"))
        or _normalize_text_value(row.get("overviewText"))
        or "No synopsis available."
    )


def _coerce_float(value) -> float | None:
    """Return a numeric float when possible."""
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _get_rating_pair(row: dict | None) -> tuple[float | None, int | None]:
    """Return a normalized TVDB rating and vote count pair."""
    row = row or {}
    candidates = (
        (
            _coerce_float(row.get("siteRating")),
            _coerce_int(row.get("siteRatingCount")),
            False,
        ),
        (
            _coerce_float(row.get("averageRating")),
            _coerce_int(row.get("scoreCount") or row.get("siteRatingCount")),
            True,
        ),
        (
            _coerce_float(row.get("averageScore")),
            _coerce_int(row.get("scoreCount") or row.get("siteRatingCount")),
            True,
        ),
        (
            _coerce_float(row.get("score")),
            _coerce_int(row.get("scoreCount") or row.get("siteRatingCount")),
            False,
        ),
    )

    for score, score_count, allow_percent_scale in candidates:
        if score is None:
            continue
        if 0 <= score <= RATING_SCALE_MAX:
            return round(score, 1), score_count
        if allow_percent_scale and RATING_SCALE_MAX < score <= PERCENT_SCALE_MAX:
            return round(score / 10, 1), score_count

    return None, None


def _get_score(row: dict | None):
    """Return a normalized average score."""
    score, _score_count = _get_rating_pair(row)
    return score


def _get_score_count(row: dict | None):
    """Return a normalized vote count."""
    _score, score_count = _get_rating_pair(row)
    return score_count


def _get_company_names(row: dict | None):
    """Return production company names."""
    companies = []
    for company in _coerce_list((row or {}).get("companies")):
        name = company.get("name") if isinstance(company, dict) else company
        if name:
            companies.append(str(name))
    return companies or None


def _season_type_name(row: dict | None) -> str:
    """Return the human-readable season type name."""
    row = row or {}
    season_type = row.get("type") or {}
    if isinstance(season_type, dict):
        return str(season_type.get("name") or season_type.get("type") or "").strip()
    return str(season_type or "").strip()


def _season_number(row: dict | None):
    """Return the normalized season number."""
    row = row or {}
    for key in ("number", "seasonNumber", "season_number"):
        value = row.get(key)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _is_aired_order(row: dict | None) -> bool:
    """Return True when a season belongs to the default aired order."""
    type_name = _season_type_name(row).lower()
    if not type_name:
        return True
    return type_name in {"default", "aired order", "official order"}


def _pick_series_seasons(series_data: dict | None):
    """Return the default-aired-order season list."""
    seasons = [
        season
        for season in _coerce_list((series_data or {}).get("seasons"))
        if isinstance(season, dict)
    ]
    filtered = [season for season in seasons if _is_aired_order(season)]
    if not filtered:
        filtered = seasons
    filtered.sort(
        key=lambda season: (
            _season_number(season) is None,
            _season_number(season) if _season_number(season) is not None else 999999,
            str(season.get("id") or ""),
        ),
    )
    return filtered


def _season_related_entry(
    series_data: dict, season_data: dict, *, media_type: str, language: str | None = None
):
    """Return a related-season card entry."""
    season_no = _season_number(season_data)
    episode_rows = _coerce_list(season_data.get("episodes"))
    episode_count = _coerce_int(season_data.get("episodeCount"))
    if episode_count is None and episode_rows:
        episode_count = len(episode_rows)
    first_air = None
    last_air = None
    if episode_rows:
        air_dates = [
            air for air in (_parse_tvdb_datetime(ep.get("aired")) for ep in episode_rows) if air
        ]
        if air_dates:
            first_air = min(air_dates)
            last_air = max(air_dates)

    return {
        "source": Sources.TVDB.value,
        "media_type": MediaTypes.SEASON.value,
        "image": _get_image(season_data, language) or _get_image(series_data, language),
        "media_id": str(series_data.get("id")),
        **_get_title_fields(series_data, language),
        "season_number": season_no,
        "season_title": _get_name(season_data)
        or ("Specials" if season_no == 0 else f"Season {season_no}"),
        "first_air_date": first_air,
        "last_air_date": last_air,
        "max_progress": episode_count,
        "episode_count": episode_count,
        "details": {
            "episodes": episode_count,
        },
        "library_media_type": media_type,
        "identity_media_type": MediaTypes.TV.value,
    }


def _normalize_characters(series_data: dict | None):
    """Return normalized cast/crew rows."""
    cast_rows = []
    crew_rows = []
    for character in _coerce_list((series_data or {}).get("characters")):
        if not isinstance(character, dict):
            continue
        people = character.get("personName") or character.get("peopleType") or {}
        person_name = character.get("personName") or character.get("name") or ""
        if not person_name and isinstance(people, dict):
            person_name = people.get("name") or ""
        person_id = (
            character.get("peopleId")
            or character.get("personId")
            or character.get("id")
        )
        row = {
            "person_id": str(person_id or ""),
            "name": person_name,
            "image": character.get("image") or settings.IMG_NONE,
            "known_for_department": character.get("type") or "",
            "gender": "unknown",
            "department": "Acting",
            "role": character.get("name") or character.get("character") or "",
            "order": character.get("sort") or character.get("order"),
        }
        if str(character.get("type") or "").lower() in {"actor", "guest star", "voice"}:
            cast_rows.append(row)
        else:
            row["department"] = character.get("type") or "Crew"
            crew_rows.append(row)
    cast_rows.sort(
        key=lambda value: (value.get("order") is None, value.get("order") or 999999)
    )
    crew_rows.sort(
        key=lambda value: (value.get("department") or "", value.get("order") or 999999)
    )
    return cast_rows, crew_rows


def _build_series_metadata(series_data: dict, *, media_type: str, language: str | None = None):
    """Return normalized series metadata."""
    seasons = _pick_series_seasons(series_data)
    cast_rows, crew_rows = _normalize_characters(series_data)
    episode_runtime = series_data.get("averageRuntime") or series_data.get("runtime")
    details = {
        "format": "TV",
        "first_air_date": _parse_tvdb_datetime(
            series_data.get("firstAired") or series_data.get("first_air_time"),
        ),
        "last_air_date": _parse_tvdb_datetime(series_data.get("lastAired")),
        "status": (series_data.get("status") or {}).get("name")
        if isinstance(series_data.get("status"), dict)
        else series_data.get("status"),
        "seasons": len(seasons),
        "episodes": _coerce_episode_count(series_data),
        "runtime": tmdb.get_readable_duration(episode_runtime),
        "studios": _get_company_names(series_data),
        "country": None,
        "languages": None,
    }

    remote_ids = _get_remote_ids_map(series_data)
    return {
        "media_id": str(series_data.get("id")),
        "source": Sources.TVDB.value,
        "source_url": f"https://www.thetvdb.com/dereferrer/series/{series_data.get('id')}",
        "media_type": media_type,
        **_get_title_fields(series_data, language),
        "max_progress": details["episodes"],
        "image": _get_image(series_data, language),
        "synopsis": _get_synopsis(series_data, language),
        "genres": _get_genres(series_data),
        "score": _get_score(series_data),
        "score_count": _get_score_count(series_data),
        "details": details,
        "cast": cast_rows,
        "crew": crew_rows,
        "studios_full": [],
        "related": {
            "seasons": [
                _season_related_entry(
                    series_data, season, media_type=media_type, language=language
                )
                for season in seasons
            ],
            "recommendations": [],
        },
        "tvdb_id": str(series_data.get("id")),
        "external_links": _get_external_links(series_data),
        "providers": {},
        "provider_external_ids": remote_ids,
        "identity_media_type": MediaTypes.TV.value,
        "library_media_type": media_type,
    }


def _person_cache_key(person_id, language: str | None = None):
    """Return the cache key for a person profile payload."""
    return _cache_key("person", person_id, _preferred_language_code(language))


def _person_filmography_entries(characters, language: str | None = None):
    """Return normalized filmography entries from a TVDB person's characters."""
    entries = []
    for character in _coerce_list(characters):
        if not isinstance(character, dict):
            continue
        series_id = character.get("seriesId") or character.get("series_id")
        if not series_id:
            continue
        series_row = character.get("series")
        series_row = series_row if isinstance(series_row, dict) else {}
        title = (
            _find_translation(series_row, "name", language=language)
            or _get_name(series_row)
            or _normalize_text_value(character.get("seriesName"))
            or "Unknown Title"
        )
        year = None
        first_aired = _parse_tvdb_datetime(
            series_row.get("firstAired") or character.get("year"),
        )
        if first_aired:
            year = first_aired.year
        is_cast = str(character.get("type") or "").lower() in {
            "actor",
            "guest star",
            "voice",
        }
        entries.append(
            {
                "media_id": str(series_id),
                "source": Sources.TVDB.value,
                "media_type": MediaTypes.TV.value,
                "title": title,
                "image": _get_image(series_row, language),
                "year": year,
                "credit_type": "cast" if is_cast else "crew",
                "role": character.get("name") or character.get("character") or "",
                "department": "Acting" if is_cast else (character.get("type") or "Crew"),
            },
        )

    # Deduplicate by media + credit + role in case TVDB returns duplicates.
    deduped = {}
    for entry in entries:
        key = (entry["media_id"], entry["credit_type"], entry["role"])
        deduped.setdefault(key, entry)
    return list(deduped.values())


def _person_biography(response: dict | None, language: str | None = None) -> str:
    """Return the preferred-language biography from a TVDB people/extended payload.

    TVDB v4 exposes localized biographies as a `biographies` array (each row
    keyed by `language`), not under `translations.overview` or a singular
    `biography` field - those are only checked as a defensive fallback.
    """
    response = response or {}
    biographies = [
        row for row in _coerce_list(response.get("biographies")) if isinstance(row, dict)
    ]

    def _text(row: dict) -> str | None:
        return _normalize_text_value(
            row.get("biography") or row.get("overview") or row.get("text"),
        )

    preferred = _preferred_language_code(language)
    lang_keys = dict.fromkeys((preferred, preferred[:2], "eng", "en"))
    for lang_key in lang_keys:
        for row in biographies:
            if _normalize_language_code(row.get("language")) == lang_key:
                text = _text(row)
                if text:
                    return text

    for row in biographies:
        text = _text(row)
        if text:
            return text

    return (
        _find_translation(response, "overview", language=language)
        or _normalize_text_value(response.get("biography"))
        or ""
    )


def person(person_id, language=None):
    """Return metadata for a TVDB person profile."""
    cache_key = _person_cache_key(person_id, language)
    data = cache.get(cache_key)
    if data is not None:
        return data

    response = _unwrap_data(_request(f"people/{person_id}/extended")) or {}
    if not response:
        return None

    data = {
        "person_id": str(response.get("id") or person_id),
        "source": Sources.TVDB.value,
        "name": _get_name(response),
        "image": response.get("image") or settings.IMG_NONE,
        "biography": _person_biography(response, language),
        "known_for_department": _normalize_text_value(response.get("peopleType")) or "",
        "gender": "unknown",
        "birth_date": _normalize_text_value(response.get("birth")),
        "death_date": _normalize_text_value(response.get("death")),
        "place_of_birth": _normalize_text_value(response.get("birthPlace")) or "",
        "filmography": _person_filmography_entries(
            response.get("characters"), language,
        ),
    }

    cache.set(cache_key, data, timeout=TVDB_METADATA_CACHE_TIMEOUT)

    return data


def _normalize_episode_rows(
    season_data: dict | None, language: str | None = None, *, series_id: Any = None, observed_season=None
):
    """Return normalized episode rows for a season.

    Episode name/overview translations are fetched once for the whole series
    (see `_get_series_episode_translations`) rather than once per episode -
    the previous per-episode fetch was an N+1 that, on a cold cache, cost one
    rate-limited HTTP round trip per episode.
    """
    episode_rows = _coerce_list((season_data or {}).get("episodes"))
    resolved_language = _preferred_language_code(language)
    translations_by_id = (
        _get_series_episode_translations(series_id, resolved_language)
        if series_id and episode_rows
        else None
    )

    normalized = []
    for episode in episode_rows:
        if not isinstance(episode, dict):
            continue
        # Without a series_id we can't batch, so fall back to the (slower but
        # correct) per-episode fetch inside `_with_preferred_translation`
        # rather than silently dropping translations.
        preloaded = (
            translations_by_id.get(str(episode.get("id")))
            if translations_by_id is not None
            else _NO_PRELOADED_TRANSLATION
        )
        episode = _with_preferred_translation(  # noqa: PLW2901  # deliberate in-loop normalisation
            episode, "episodes", language, preloaded_translation=preloaded,
        )
        if observed_season is not None:
            metadata_observations.tvdb_record(
                "episode", series_id, episode, language, season=observed_season,
                episode=episode_evidence.coordinate(episode.get("number")),
            )
        air_date = (
            _parse_tvdb_datetime(episode.get("aired"))
            or _parse_tvdb_datetime(episode.get("firstAired"))
            or _parse_tvdb_datetime(episode.get("airDate"))
        )
        normalized.append(
            {
                "provider_episode_id": episode_evidence.native_id(episode.get("id")),
                "episode_number": _coerce_int(
                    episode.get("number", episode.get("episodeNumber")),
                ),
                "air_date": air_date,
                "still_path": None,
                "image": _get_image(episode, language),
                "name": _find_translation(episode, "name", language=language)
                or _get_name(episode),
                "overview": _get_synopsis(episode, language),
                "runtime": episode.get("runtime") or episode.get("airsAfterSeason"),
                "score": _get_score(episode),
                "score_count": _get_score_count(episode),
            },
        )
    normalized.sort(
        key=lambda episode: (
            episode.get("episode_number") is None,
            episode.get("episode_number")
            if episode.get("episode_number") is not None
            else 999999,
        ),
    )
    return normalized


def _normalize_season_metadata(
    series_data: dict, season_data: dict, *, media_type: str, language: str | None = None, observed_season=None
):
    """Return normalized season metadata."""
    episodes = _normalize_episode_rows(
        season_data, language, series_id=series_data.get("id"), observed_season=observed_season
    )
    runtimes = [
        episode["runtime"]
        for episode in episodes
        if isinstance(episode.get("runtime"), int)
    ]
    total_runtime = sum(runtimes) if runtimes else 0
    air_dates = [episode["air_date"] for episode in episodes if episode.get("air_date")]
    season_no = _season_number(season_data)
    return {
        "source": Sources.TVDB.value,
        "media_type": MediaTypes.SEASON.value,
        "season_title": _get_name(season_data)
        or ("Specials" if season_no == 0 else f"Season {season_no}"),
        # Count, not the last number: anime seasons continue the numbering
        # (51-100), so the last number is not how many episodes the season has.
        "max_progress": (
            len([e for e in episodes if e["episode_number"] is not None])
            if not episodes or episodes[-1]["episode_number"] is not None
            else None
        ),
        "last_episode_number": episodes[-1]["episode_number"] if episodes else 0,
        "image": _get_image(season_data, language) or _get_image(series_data, language),
        "season_number": season_no,
        "synopsis": _get_synopsis(season_data, language),
        "score": _get_score(season_data),
        "score_count": _get_score_count(season_data),
        "details": {
            "first_air_date": min(air_dates) if air_dates else None,
            "last_air_date": max(air_dates) if air_dates else None,
            "episodes": len(episodes),
            "runtime": tmdb.get_readable_duration(sum(runtimes) / len(runtimes))
            if runtimes
            else None,
            "total_runtime": tmdb.get_readable_duration(total_runtime)
            if total_runtime
            else None,
        },
        "episodes": episodes,
        "providers": {},
        "media_id": str(series_data.get("id")),
        **_get_title_fields(series_data, language),
        "tvdb_id": str(series_data.get("id")),
        "external_links": _get_external_links(series_data),
        "genres": _get_genres(series_data),
        "source_url": f"https://www.thetvdb.com/dereferrer/series/{series_data.get('id')}",
        "identity_media_type": MediaTypes.TV.value,
        "library_media_type": media_type,
    }


def _season_cache_key(media_id, season_number, media_type, language=None):
    return _cache_key(
        media_type, media_id, season_number, _preferred_language_code(language)
    )


def search_remote_id(remote_id: str):
    """Return raw TVDB remote-ID search results."""
    cache_key = _cache_key("remoteid", remote_id)
    data = cache.get(cache_key)
    if data is None:
        data = _unwrap_data(_request(f"search/remoteid/{remote_id}")) or []
        cache.set(cache_key, data)
    return data


def search(media_type, query, page, language=None):
    """Search TVDB for TV or grouped anime titles."""
    cache_key = _cache_key(
        "search_v2", media_type, query, page, _preferred_language_code(language)
    )
    data = cache.get(cache_key)
    if data is not None:
        return data

    results = _coerce_list(
        _unwrap_data(
            _request(
                "search",
                params={
                    "query": query,
                    "type": "series",
                    "page": max(page - 1, 0),
                    "lang": _preferred_language_code(language),
                },
            ),
        ),
    )

    normalized_results = []
    for row in results:
        if not isinstance(row, dict):
            continue
        entity_id = row.get("tvdb_id") or row.get("id")
        row = _with_preferred_translation(  # noqa: PLW2901
            {**row, "id": entity_id}, "series", language
        )
        title_fields = _get_title_fields(row, language)
        result = {
            "media_id": str(row.get("tvdb_id") or row.get("id")),
            "source": Sources.TVDB.value,
            "media_type": media_type,
            "identity_media_type": MediaTypes.TV.value,
            "library_media_type": media_type,
            **title_fields,
            "image": _get_image(row, language),
            "year": row.get("year")
            or tmdb.get_year({"first_air_date": row.get("firstAired")}),
        }
        if result["media_id"]:
            normalized_results.append(result)

    normalized_results.sort(key=lambda result: _search_result_rank(result, query))

    data = helpers.format_search_response(
        page, 20, len(normalized_results), normalized_results
    )
    cache.set(cache_key, data)
    return data


def movie_external_ids(media_id):
    """Return unambiguous IMDb and TMDB IDs from the official movie record."""
    if not (media_id := episode_evidence.native_id(media_id)):
        return {}
    row = _unwrap_data(_request(f"movies/{media_id}/extended"))
    if not isinstance(row, dict) or episode_evidence.native_id(row.get("id")) != media_id:
        return {}

    tmdb_ids, imdb_ids = set(), set()
    for remote in _coerce_list(row.get("remoteIds")):
        if not isinstance(remote, dict):
            continue
        name = str(remote.get("sourceName") or "").strip().casefold()
        value = str(remote.get("id") or "").strip()
        if name == "imdb" and (external_id := episode_evidence.imdb_id(value)):
            imdb_ids.add(external_id)
        elif name in {"themoviedb.com", "themoviedb.com - movie", "tmdb", "tmdb movie"}:
            match = re.fullmatch(
                r"([1-9][0-9]{0,19})(?:-[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*)?", value,
            )
            if match:
                tmdb_ids.add(match[1])
    return {
        provider: next(iter(ids))
        for provider, ids in (("tmdb", tmdb_ids), ("imdb", imdb_ids))
        if len(ids) == 1
    }


def observe_movie_fields(media_id, language=None):
    """Capture a movie's official fields without changing the tracked catalog."""
    row = _unwrap_data(_request(f"movies/{media_id}/extended"))
    if not isinstance(row, dict) or episode_evidence.native_id(row.get("id")) != media_id:
        return
    row = _with_preferred_translation(row, "movies", language)
    if isinstance(first_release := row.get("first_release"), dict) and "date" in first_release:
        row = {**row, "firstAired": first_release["date"]}
    metadata_observations.tvdb_record(
        "movie", media_id, row, language, artwork_types=_observation_artwork_types(row),
    )


def tv(media_id, *, routed_media_type=MediaTypes.TV.value, language=None):
    """Return normalized TVDB series metadata."""
    cache_key = _cache_key(
        routed_media_type, media_id, _preferred_language_code(language)
    )
    data = None if metadata_observations.needs_fresh_observation() else cache.get(cache_key)
    if data is None:
        response = _get_series_extended(media_id, language)
        data = _build_series_metadata(
            response, media_type=routed_media_type, language=language
        )
        cache.set(cache_key, data, timeout=TVDB_METADATA_CACHE_TIMEOUT)
    return data


def _store_fetched_season_episode_count(media_id, season_number, season_metadata):
    """Keep the stored season episode count in step with a payload just fetched."""
    from app import metadata_utils

    episodes = season_metadata.get("episodes")
    if isinstance(episodes, list):
        metadata_utils.store_provider_episode_count(
            media_id,
            Sources.TVDB.value,
            len(episodes),
            season_number=season_number,
        )


def _official_season(row):
    if not isinstance(row, dict):
        return False
    kind = row.get("type")
    labels = [kind.get("name"), kind.get("type")] if isinstance(kind, dict) else [kind]
    labels = [str(label).strip().casefold() for label in labels if label]
    return bool(labels) and all(
        label in {"official", "official order", "aired", "aired order", "default"}
        for label in labels
    )


def _record_season_identity(media_id, number, series, season, started_at):
    native = episode_evidence.native_id(season.get("id"))
    catalogue = series.get("seasons")
    official = (
        [row for row in catalogue if _official_season(row)]
        if isinstance(catalogue, list)
        else []
    )
    members = [
        row
        for row in official
        if episode_evidence.coordinate(row.get("number")) == number
    ]
    rows = season.get("episodes")
    season_type = members[0].get("type") if len(members) == 1 else None
    official_order = bool(season_type) and (
        "type" not in season or _official_season(season)
    )
    if "defaultSeasonType" in series:
        type_id = (
            episode_evidence.native_id(season_type.get("id"))
            if isinstance(season_type, dict)
            else None
        )
        official_order = (
            official_order
            and bool(type_id)
            and episode_evidence.native_id(series["defaultSeasonType"]) == type_id
        )
    valid = (
        official_order
        and all(isinstance(row, dict) for row in catalogue)
        and all(
            episode_evidence.native_id(row.get("id"))
            and episode_evidence.coordinate(row.get("number")) is not None
            for row in official
        )
        and episode_evidence.native_id(series.get("id")) == str(media_id)
        and native
        and len(members) == 1
        and episode_evidence.native_id(members[0].get("id")) == native
        and sum(episode_evidence.native_id(row.get("id")) == native for row in official)
        == 1
        and all(
            "seriesId" not in slot
            or episode_evidence.native_id(slot["seriesId"]) == str(media_id)
            for slot in (season, members[0])
        )
        and episode_evidence.coordinate(season.get("number")) == number
        and isinstance(rows, list)
        and all(
            "episodeCount" not in slot
            or episode_evidence.coordinate(slot["episodeCount"]) == len(rows)
            for slot in (season, members[0])
        )
    )
    observations = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            valid = False
            continue
        observations.append(
            (
                episode_evidence.native_id(row.get("id")),
                episode_evidence.coordinate(row.get("number")),
                (
                    "seriesId" not in row
                    or episode_evidence.native_id(row["seriesId"]) == str(media_id)
                )
                and (
                    "seasonId" not in row
                    or episode_evidence.native_id(row["seasonId"]) == native
                )
                and (
                    "seasonNumber" not in row
                    or episode_evidence.coordinate(row["seasonNumber"]) == number
                ),
            )
        )
    return episode_evidence.record_listing(
        "tvdb",
        media_id,
        number,
        native,
        {},
        observations,
        valid=valid,
        started_at=started_at,
        order_key="default" if official_order else "",
    )


def tv_with_seasons(
    media_id,
    season_numbers,
    *,
    routed_media_type=MediaTypes.TV.value,
    language=None,
    refresh_evidence=False,
):
    """Return a TVDB series payload enriched with selected seasons."""
    if not season_numbers:
        return tv(media_id, routed_media_type=routed_media_type, language=language)
    normalized_numbers = []
    for season_number in season_numbers:
        try:
            normalized_numbers.append(int(season_number))
        except (TypeError, ValueError):
            continue

    if not normalized_numbers:
        return tv(media_id, routed_media_type=routed_media_type, language=language)

    started_at = timezone.now()
    series_data = (
        _get_series_extended(media_id, language, refresh=True)
        if refresh_evidence
        else _get_series_extended(media_id, language)
    )
    seasons_by_number = {
        _season_number(season): season
        for season in _pick_series_seasons(series_data)
        if _season_number(season) is not None
    }

    season_payloads = {}
    for season_number in normalized_numbers:
        cache_key = _season_cache_key(
            media_id, season_number, routed_media_type, language
        )
        season_metadata = None if refresh_evidence or metadata_observations.needs_fresh_observation() else cache.get(cache_key)
        if season_metadata is None:
            season_row = seasons_by_number.get(season_number)
            if not season_row:
                _record_season_identity(
                    media_id, season_number, series_data, {}, started_at
                )
                continue
            season_id = episode_evidence.native_id(season_row.get("id"))
            if not season_id:
                _record_season_identity(
                    media_id, season_number, series_data, {}, started_at
                )
                continue
            raw_season = _unwrap_data(_request(f"seasons/{season_id}/extended"))
            raw_season = raw_season if isinstance(raw_season, dict) else {}
            season_ids = _record_season_identity(
                media_id, season_number, series_data, raw_season, started_at
            )
            season_data = _with_preferred_translation(
                raw_season,
                "seasons",
                language,
            )
            observed_season = None
            if season_ids and metadata_observations.collecting():
                observed_season = season_number
                metadata_observations.tvdb_record(
                    "season", media_id, season_data, language, season=season_number,
                    artwork_types=_observation_artwork_types(season_data),
                )
            season_metadata = _normalize_season_metadata(
                series_data,
                season_data,
                media_type=routed_media_type,
                language=language,
                observed_season=observed_season,
            )
            if season_ids:
                season_metadata["season_ids"] = season_ids
                season_metadata["provider_season_id"] = season_ids["tvdb"]
            cache.set(
                cache_key,
                season_metadata,
                timeout=TVDB_METADATA_CACHE_TIMEOUT,
            )
            if not refresh_evidence:
                _store_fetched_season_episode_count(
                    media_id, season_number, season_metadata
                )
        season_payloads[f"season/{season_number}"] = season_metadata

    series_metadata = (
        _build_series_metadata(series_data, media_type=routed_media_type, language=language)
        if metadata_observations.needs_fresh_observation()
        else tv(media_id, routed_media_type=routed_media_type, language=language)
    )
    return series_metadata | season_payloads


def episode_by_id(episode_id, *, refresh_evidence=False, expected_address=None):
    """Return the series and numbering for a TVDB episode ID."""
    requested = episode_evidence.native_id(episode_id)
    if not requested:
        return None

    cache_key = _cache_key("verified_episode_by_id", episode_id)
    cached = None if refresh_evidence or expected_address else cache.get(cache_key)
    if cached is not None:
        return cached

    started_at = timezone.now()
    episode_data = _unwrap_data(_request(f"episodes/{requested}/extended"))
    episode_data = episode_data if isinstance(episode_data, dict) else {}
    native = episode_evidence.native_id(episode_data.get("id"))
    parent = episode_evidence.native_id(episode_data.get("seriesId"))
    season = episode_evidence.coordinate(episode_data.get("seasonNumber"))
    number = episode_evidence.coordinate(episode_data.get("number"))
    address = (parent, season, number)
    target = expected_address or address
    matches = (
        native == requested
        and parent is not None
        and season is not None
        and number is not None
        and address == target
    )
    if not matches and expected_address is None:
        return None
    aliases, valid = _episode_remote_claims(episode_data) if matches else ([], False)
    typed_ids = episode_evidence.record_detail(
        "tvdb",
        *target,
        native,
        aliases,
        valid=matches and valid,
        started_at=started_at,
        scoped_address=expected_address is not None,
    )
    if not matches:
        return None
    data = {
        "episode_id": episode_data["id"],
        "series_id": episode_data["seriesId"],
        "season_number": season,
        "episode_number": number,
    }
    cache.set(cache_key, data)
    return data | {"episode_ids": typed_ids} if typed_ids else data


def _remote_source_names():
    key = _cache_key("remote_source_names")
    names = cache.get(key)
    if names is None:
        sources = _unwrap_data(_request("sources/types"))
        if not isinstance(sources, list):
            return {}
        names = {}
        for source in sources:
            if not isinstance(source, dict):
                return {}
            number, name = source.get("id"), source.get("name")
            if (
                type(number) is not int
                or not isinstance(name, str)
                or str(number) in names
            ):
                return {}
            names[str(number)] = name.strip().casefold()
        cache.set(key, names, timeout=TVDB_METADATA_CACHE_TIMEOUT)
    return names


def _episode_remote_claims(row):
    remotes = row.get("remoteIds", [])
    if not isinstance(remotes, list):
        return [], False
    aliases = {}
    valid = True
    source_names = None
    for remote in remotes:
        if not isinstance(remote, dict) or not isinstance(
            remote.get("sourceName"), str
        ):
            valid = False
            continue
        name = remote["sourceName"].strip().casefold()
        if not name:
            valid = False
            continue
        if "type" in remote:
            if source_names is None:
                source_names = _remote_source_names()
            if (
                type(remote["type"]) is not int
                or source_names.get(str(remote["type"])) != name
            ):
                valid = False
                continue
        value = remote.get("id")
        if name == "imdb":
            provider = "imdb"
            value = (
                value
                if isinstance(value, str) and re.fullmatch(r"tt[0-9]{1,20}", value)
                else None
            )
        elif name in {"tmdb episode", "themoviedb.com - episode"}:
            provider = "tmdb"
            value = episode_evidence.native_id(value)
        else:
            # TVDB's generic TMDB TV link can be a series ID or numbered path.
            # Only an authority that identifies an episode can supply a peer native ID.
            continue
        if not value:
            valid = False
            continue
        aliases.setdefault(provider, set()).add(value)
    claims = [
        {provider: value}
        for provider in sorted(aliases)
        for value in sorted(aliases[provider])
    ]
    return claims, valid and all(len(values) == 1 for values in aliases.values())


def series_accepts_tmdb_id(series_id, tmdb_id):
    """Check every TMDB claim in TVDB's raw series record before a switch."""
    series = _get_series_extended(series_id)
    if (
        not isinstance(series, dict)
        or type(series.get("id")) is not int
        or str(series["id"]) != series_id
    ):
        return False
    remotes = series.get("remoteIds", [])
    if not isinstance(remotes, list):
        return False
    source_names = None
    for remote in remotes:
        if not isinstance(remote, dict) or not isinstance(
            remote.get("sourceName"), str
        ):
            return False
        name = remote["sourceName"].strip().casefold()
        if not name:
            return False
        if "type" in remote:
            number = remote["type"]
            if type(number) is not int:
                return False
            if source_names is None:
                source_names = _remote_source_names()
            if source_names.get(str(number)) != name:
                return False
        if name not in {"themoviedb.com", "themoviedb.com - tv", "tmdb"}:
            compact = re.sub(r"[^a-z0-9]", "", name)
            if "tmdb" in compact or "moviedb" in compact or "moviedatabase" in compact:
                return False
            continue
        # TVDB also stores the TMDB series slug. Paths can address a different entity.
        value = remote.get("id")
        match = (
            re.fullmatch(r"([1-9][0-9]*)(?:-[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*)?", value)
            if isinstance(value, str)
            else None
        )
        if not match or match[1] != tmdb_id:
            return False
    return True


def series_tmdb_id(series_id):
    """Return the TMDB series ID from a TVDB series extended record."""
    if series_id in (None, ""):
        return None

    # Reuse _get_series_extended's own 12h cache instead of independently
    # re-fetching and caching the same endpoint under a separate key.
    series_data = _get_series_extended(series_id)
    tmdb_id = _get_remote_ids_map(series_data).get("tmdb_id")
    if not tmdb_id:
        logger.debug("TVDB series metadata has no TMDB ID for %s", series_id)
        return None

    return tmdb_id


def episode(
    media_id,
    season_number,
    episode_number,
    *,
    routed_media_type=MediaTypes.TV.value,
    language=None,
    refresh_evidence=False,
):
    """Return normalized episode metadata from a TVDB season payload."""
    series_payload = tv_with_seasons(
        media_id,
        [season_number],
        routed_media_type=routed_media_type,
        language=language,
    )
    season_payload = series_payload.get(f"season/{season_number}", {})
    matched_episode = None
    for episode_row in season_payload.get("episodes", []):
        if str(episode_row.get("episode_number")) == str(episode_number):
            matched_episode = episode_row
            break

    matched_episode = matched_episode or {}
    data = {
        "title": season_payload.get("title") or series_payload.get("title") or "",
        "original_title": season_payload.get("original_title")
        or series_payload.get("original_title"),
        "localized_title": season_payload.get("localized_title")
        or series_payload.get("localized_title"),
        "season_title": season_payload.get("season_title") or f"Season {season_number}",
        "episode_title": matched_episode.get("name") or f"Episode {episode_number}",
        "runtime_minutes": matched_episode.get("runtime"),
        "image": matched_episode.get("image") or settings.IMG_NONE,
        "cast": [],
        "crew": [],
    }
    if refresh_evidence:
        season = episode_evidence.coordinate(season_number)
        number = episode_evidence.coordinate(episode_number)
        native = episode_evidence.listed_episode_id("tvdb", str(media_id), season, number)
        if native:
            extended = episode_by_id(
                native,
                refresh_evidence=True,
                expected_address=(str(media_id), season, number),
            )
            if extended and extended.get("episode_ids"):
                data["episode_ids"] = extended["episode_ids"]
    return data


def get_episode_airstamp_map(tvdb_id):
    """Return precise air datetimes for all default-order episodes."""
    cache_key = _cache_key("episode_map", tvdb_id)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    response = (
        _unwrap_data(
            _request(
                f"series/{tvdb_id}/episodes/default",
                params={"page": 0},
            ),
        )
        or {}
    )
    episode_rows = response.get("episodes") or response.get("data") or []
    result = {}
    for row in episode_rows:
        if not isinstance(row, dict):
            continue
        season_number = (
            row.get("seasonNumber") or row.get("season") or row.get("airedSeason")
        )
        episode_number = (
            row.get("number")
            or row.get("episodeNumber")
            or row.get("airedEpisodeNumber")
        )
        air_date = _parse_tvdb_datetime(
            row.get("aired") or row.get("firstAired") or row.get("airDate")
        )
        if season_number is None or episode_number is None or air_date is None:
            continue
        result[f"{int(season_number)}_{int(episode_number)}"] = air_date.isoformat()

    cache.set(cache_key, result)
    return result


def build_specials_season(tvdb_id, *, media_id, source, tv_data):
    """Return a TMDB-compatible specials season payload using TVDB episode data."""
    season_payload = tv_with_seasons(
        str(tvdb_id),
        [0],
        routed_media_type=tv_data.get("library_media_type") or MediaTypes.TV.value,
    ).get("season/0")
    if not season_payload:
        return None

    season_payload = dict(season_payload)
    season_payload["source"] = source
    season_payload["media_type"] = MediaTypes.SEASON.value
    season_payload["media_id"] = str(media_id)
    season_payload["title"] = tv_data.get("title") or season_payload.get("title") or ""
    season_payload["original_title"] = tv_data.get("original_title")
    season_payload["localized_title"] = tv_data.get("localized_title")
    season_payload["image"] = (
        season_payload.get("image") or tv_data.get("image") or settings.IMG_NONE
    )
    season_payload["synopsis"] = (
        season_payload.get("synopsis")
        or tv_data.get("synopsis")
        or "No synopsis available."
    )
    season_payload["genres"] = tv_data.get("genres") or season_payload.get("genres")
    season_payload["source_url"] = tv_data.get("external_links", {}).get(
        "TVDB"
    ) or season_payload.get("source_url")
    season_payload["external_links"] = (
        tv_data.get("external_links") or season_payload.get("external_links") or {}
    )
    season_payload["tvdb_id"] = str(tvdb_id)
    return season_payload
