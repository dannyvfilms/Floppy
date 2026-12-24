"""The Visual Novel Database (VNDB) as a second game source.

Uses the anonymous Kana API (https://api.vndb.org/kana); no account or key.
"""

import re

import requests
from django.conf import settings
from django.core.cache import cache

from app import helpers, request_timing
from app.models import MediaTypes, Sources
from app.providers import services

base_url = "https://api.vndb.org/kana"
site_url = "https://vndb.org"
PER_PAGE = 20
ID_RE = re.compile(r"^v[1-9]\d*$", re.IGNORECASE)

# VNDB's own labelling: an image flagged at 1.3 or more (on 0-2) is explicit.
EXPLICIT_IMAGE_LEVEL = 1.3
MIN_TAG_RATING = 2
MAX_TAGS = 10
MINUTES_PER_HOUR = 60

IMAGE_FIELDS = ("url", "thumbnail", "sexual", "violence", "votecount")
SEARCH_FIELDS = ",".join(
    ["title", "alttitle", "released", *(f"image.{name}" for name in IMAGE_FIELDS)],
)
DETAIL_FIELDS = ",".join(
    [
        SEARCH_FIELDS,
        "description",
        "devstatus",
        "platforms",
        "rating",
        "votecount",
        "length_minutes",
        "developers.name",
        "tags.name",
        "tags.rating",
        "tags.spoiler",
        "tags.category",
        "extlinks.name",
        "extlinks.url",
        "relations.id",
        "relations.relation_official",
        "relations.title",
        "relations.released",
        *(f"relations.image.{name}" for name in IMAGE_FIELDS),
    ],
)

PLATFORMS = {
    "and": "Android",
    "bdp": "Blu-ray Player",
    "dos": "DOS",
    "drc": "Dreamcast",
    "dvd": "DVD Player",
    "fm7": "FM-7",
    "fm8": "FM-8",
    "fmt": "FM Towns",
    "gba": "Game Boy Advance",
    "gbc": "Game Boy Color",
    "ios": "iOS",
    "lin": "Linux",
    "mac": "Mac",
    "mob": "Mobile",
    "msx": "MSX",
    "n3d": "Nintendo 3DS",
    "nds": "Nintendo DS",
    "nes": "Famicom",
    "oth": "Other",
    "p88": "PC-88",
    "p98": "PC-98",
    "pce": "PC Engine",
    "pcf": "PC-FX",
    "ps1": "PlayStation",
    "ps2": "PlayStation 2",
    "ps3": "PlayStation 3",
    "ps4": "PlayStation 4",
    "ps5": "PlayStation 5",
    "psp": "PlayStation Portable",
    "psv": "PlayStation Vita",
    "sat": "Sega Saturn",
    "scd": "Sega Mega-CD",
    "sfc": "Super Famicom",
    "smd": "Sega Mega Drive",
    "sw2": "Nintendo Switch 2",
    "swi": "Nintendo Switch",
    "tdo": "3DO",
    "vnd": "VNDS",
    "web": "Web",
    "wii": "Wii",
    "wiu": "Wii U",
    "win": "Windows",
    "x1s": "Sharp X1",
    "x68": "Sharp X68000",
    "xb1": "Xbox",
    "xb3": "Xbox 360",
    "xbo": "Xbox One",
    "xxs": "Xbox Series X/S",
}
DEVELOPMENT_STATUS = {0: "Finished", 1: "In development", 2: "Cancelled"}
LINK_LABELS = {"howlongtobeat": "HowLongToBeat", "enwiki": "Wikipedia"}


def handle_error(error):
    """Handle VNDB API errors."""
    raise services.ProviderAPIError(Sources.VNDB.value, error)


def _query(body):
    """POST a read-only query to the visual novel endpoint."""
    try:
        return services.api_request(
            Sources.VNDB.value,
            "POST",
            f"{base_url}/vn",
            params=body,
        )
    except requests.exceptions.HTTPError as error:
        handle_error(error)


def search(query, page):
    """Search visual novels by title."""
    if not query.strip():
        return helpers.format_search_response(page, PER_PAGE, 0, [])

    # The flag changes which covers are returned, so it is part of the key.
    cache_key = (
        f"search_{Sources.VNDB.value}_{MediaTypes.GAME.value}_"
        f"nsfw_{settings.VNDB_NSFW}_{query}_{page}"
    )
    data = cache.get(cache_key)

    if data is None:
        response = _query(
            {
                "filters": ["search", "=", query],
                "fields": SEARCH_FIELDS,
                "sort": "searchrank",
                "results": PER_PAGE,
                "page": page,
                "count": True,
            },
        )
        data = helpers.format_search_response(
            page,
            PER_PAGE,
            response["count"],
            [_row(entry) for entry in response["results"]],
        )
        cache.set(cache_key, data)

    return data


@request_timing.timed_provider_call
def game(media_id):
    """Get the metadata for a visual novel."""
    media_id = str(media_id).strip().lower()
    if not ID_RE.match(media_id):
        services.raise_not_found_error(Sources.VNDB.value, media_id, "game")

    # The unfiltered entry is cached, so VNDB_NSFW applies without a refetch
    # and a metadata refresh only has the standard key to clear.
    cache_key = f"{Sources.VNDB.value}_{MediaTypes.GAME.value}_{media_id}"
    entry = cache.get(cache_key)

    if entry is None:
        response = _query({"filters": ["id", "=", media_id], "fields": DETAIL_FIELDS})
        if not response["results"]:
            services.raise_not_found_error(Sources.VNDB.value, media_id, "game")
        entry = response["results"][0]
        cache.set(cache_key, entry)

    return _metadata(entry)


def _metadata(entry):
    """Map a VNDB entry onto Floppy's game metadata."""
    developers = [row["name"] for row in entry.get("developers") or []]
    platforms = [
        PLATFORMS.get(code, code) for code in entry.get("platforms") or []
    ]
    rating = entry.get("rating")
    data = {
        "media_id": entry["id"],
        "source": Sources.VNDB.value,
        "source_url": f"{site_url}/{entry['id']}",
        "media_type": MediaTypes.GAME.value,
        "title": entry["title"],
        "max_progress": None,
        "image": get_image_url(entry),
        "synopsis": clean_description(entry.get("description"))
        or "No synopsis available.",
        "genres": None,
        "score": round(rating / 10, 1) if rating else None,
        "score_count": entry.get("votecount"),
        "details": {
            "format": "Visual Novel",
            "release_date": get_release_date(entry),
            "status": DEVELOPMENT_STATUS.get(entry.get("devstatus")),
            "length": get_length(entry),
            "platforms": platforms or None,
            "companies": developers or None,
            "tags": get_tags(entry),
        },
        "related": {
            "related_games": [
                _row(relation)
                for relation in entry.get("relations") or []
                if relation.get("relation_official")
            ],
        },
    }

    if entry.get("alttitle"):
        data["original_title"] = entry["alttitle"]
        data["localized_title"] = entry["title"]

    external_links = {
        LINK_LABELS[link["name"]]: link["url"]
        for link in entry.get("extlinks") or []
        if link.get("name") in LINK_LABELS
    }
    if external_links:
        data["external_links"] = external_links

    return data


def _row(entry):
    """Map a search or relation entry onto a result card."""
    release_date = get_release_date(entry)
    return {
        "media_id": entry["id"],
        "source": Sources.VNDB.value,
        "media_type": MediaTypes.GAME.value,
        "title": entry["title"],
        "image": get_image_url(entry),
        "year": int(release_date[:4]) if release_date else None,
    }


def get_image_url(entry):
    """Return the cover, withholding explicit and unrated art unless allowed."""
    image = entry.get("image") or {}
    url = image.get("url")
    if not url:
        return settings.IMG_NONE
    if settings.VNDB_NSFW:
        return url
    # No votes means nobody has judged the image yet.
    explicit = not image.get("votecount") or any(
        (image.get(flag) or 0) >= EXPLICIT_IMAGE_LEVEL
        for flag in ("sexual", "violence")
    )
    return settings.IMG_NONE if explicit else url


def get_release_date(entry):
    """Return the release date, which may be only a year or a year and month."""
    released = entry.get("released") or ""
    # "TBA" and "unknown" are valid values with no date in them.
    return released if released[:4].isdigit() else None


def get_length(entry):
    """Return the community play time estimate as hours and minutes."""
    minutes = entry.get("length_minutes")
    if not minutes:
        return None
    hours, rest = divmod(minutes, MINUTES_PER_HOUR)
    return f"{hours}h {rest}min" if hours else f"{rest}min"


def get_tags(entry):
    """Return the strongest spoiler-free tags."""
    tags = [
        tag
        for tag in entry.get("tags") or []
        if not tag.get("spoiler")
        and (tag.get("rating") or 0) >= MIN_TAG_RATING
        and (settings.VNDB_NSFW or tag.get("category") != "ero")
    ]
    tags.sort(key=lambda tag: tag["rating"], reverse=True)
    return [tag["name"] for tag in tags[:MAX_TAGS]] or None


def clean_description(text):
    """Strip VNDB's formatting markup, dropping spoiler passages entirely."""
    if not text:
        return ""
    text = re.sub(r"\[spoiler\].*?(\[/spoiler\]|$)", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\[/?(?:b|i|u|s|url|quote|code|raw)(?:=[^\]]*)?\]", "", text, flags=re.IGNORECASE)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
