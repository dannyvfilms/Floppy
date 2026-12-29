"""Helpers for editing and projecting manual/custom item metadata."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime

from django import forms
from django.conf import settings
from django.utils.translation import gettext, gettext_noop

from app import helpers, local_covers
from app.models import MediaTypes
from app.statistics import parse_runtime_to_minutes


@dataclass(frozen=True)
class CustomMetadataFieldSpec:
    """Describe a single editable custom metadata field."""

    name: str
    label: str
    widget: str = "text"
    placeholder: str = ""
    help_text: str = ""
    detail_key: str | None = None
    top_level_key: str | None = None
    required: bool = False
    item_attr: str | None = None
    list_value: bool = False
    numeric_value: bool = False
    media_types: tuple[str, ...] = ()


TITLE_MEDIA_TYPES = (
    MediaTypes.TV.value,
    MediaTypes.MOVIE.value,
    MediaTypes.ANIME.value,
    MediaTypes.MANGA.value,
    MediaTypes.GAME.value,
    MediaTypes.BOOK.value,
    MediaTypes.COMIC.value,
    MediaTypes.COMIC_ISSUE.value,
    MediaTypes.BOARDGAME.value,
)

CUSTOM_PROVIDER_MEDIA_TYPES = TITLE_MEDIA_TYPES

SUPPORTED_MEDIA_TYPES = (
    *TITLE_MEDIA_TYPES,
    MediaTypes.SEASON.value,
    MediaTypes.EPISODE.value,
    MediaTypes.MUSIC.value,
)

FIELD_SPECS: dict[str, CustomMetadataFieldSpec] = {
    "title": CustomMetadataFieldSpec(
        name="title",
        label="Title",
        required=True,
        top_level_key="title",
        item_attr="title",
        placeholder="Enter a title",
        media_types=TITLE_MEDIA_TYPES,
    ),
    "season_title": CustomMetadataFieldSpec(
        name="season_title",
        label="Season Title",
        top_level_key="season_title",
        placeholder="Season 1",
        media_types=(MediaTypes.SEASON.value,),
    ),
    "episode_title": CustomMetadataFieldSpec(
        name="episode_title",
        label="Episode Title",
        top_level_key="episode_title",
        placeholder="Episode 1",
        media_types=(MediaTypes.EPISODE.value,),
    ),
    "artist_name": CustomMetadataFieldSpec(
        name="artist_name",
        label=gettext_noop("Artist"),
        placeholder=gettext_noop("Enter the artist name"),
        media_types=(MediaTypes.MUSIC.value,),
    ),
    "album_title": CustomMetadataFieldSpec(
        name="album_title",
        label=gettext_noop("Album"),
        placeholder=gettext_noop("Enter the album title, or leave blank"),
        media_types=(MediaTypes.MUSIC.value,),
    ),
    "track_number": CustomMetadataFieldSpec(
        name="track_number",
        label=gettext_noop("Track number"),
        widget="number",
        numeric_value=True,
        media_types=(MediaTypes.MUSIC.value,),
    ),
    "disc_number": CustomMetadataFieldSpec(
        name="disc_number",
        label=gettext_noop("Disc number"),
        widget="number",
        numeric_value=True,
        media_types=(MediaTypes.MUSIC.value,),
    ),
    "original_title": CustomMetadataFieldSpec(
        name="original_title",
        label="Original Title",
        top_level_key="original_title",
        item_attr="original_title",
        placeholder="Enter the original title",
        media_types=TITLE_MEDIA_TYPES,
    ),
    "localized_title": CustomMetadataFieldSpec(
        name="localized_title",
        label="Localized Title",
        top_level_key="localized_title",
        item_attr="localized_title",
        placeholder="Enter the localized title",
        media_types=TITLE_MEDIA_TYPES,
    ),
    "image_url": CustomMetadataFieldSpec(
        name="image_url",
        label="Image URL",
        widget="url",
        top_level_key="image",
        placeholder="https://example.com/poster.jpg",
        media_types=SUPPORTED_MEDIA_TYPES,
    ),
    "synopsis": CustomMetadataFieldSpec(
        name="synopsis",
        label="Synopsis",
        widget="textarea",
        top_level_key="synopsis",
        placeholder="Add a synopsis or description...",
        media_types=SUPPORTED_MEDIA_TYPES,
    ),
    "genres": CustomMetadataFieldSpec(
        name="genres",
        label="Genres",
        widget="textarea",
        top_level_key="genres",
        placeholder="Drama, Thriller",
        help_text=gettext_noop("One per line, or comma separated."),
        item_attr="genres",
        list_value=True,
        media_types=SUPPORTED_MEDIA_TYPES,
    ),
    "release_date": CustomMetadataFieldSpec(
        name="release_date",
        label="Release Date",
        widget="date",
        detail_key="release_date",
        media_types=(
            MediaTypes.MOVIE.value,
            MediaTypes.GAME.value,
            MediaTypes.COMIC.value,
            MediaTypes.COMIC_ISSUE.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "first_air_date": CustomMetadataFieldSpec(
        name="first_air_date",
        label="First Air Date",
        widget="date",
        detail_key="first_air_date",
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
        ),
    ),
    "last_air_date": CustomMetadataFieldSpec(
        name="last_air_date",
        label="Last Air Date",
        widget="date",
        detail_key="last_air_date",
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
        ),
    ),
    "start_date": CustomMetadataFieldSpec(
        name="start_date",
        label="Start Date",
        widget="date",
        detail_key="start_date",
        media_types=(
            MediaTypes.ANIME.value,
            MediaTypes.MANGA.value,
        ),
    ),
    "end_date": CustomMetadataFieldSpec(
        name="end_date",
        label="End Date",
        widget="date",
        detail_key="end_date",
        media_types=(
            MediaTypes.ANIME.value,
            MediaTypes.MANGA.value,
        ),
    ),
    "publish_date": CustomMetadataFieldSpec(
        name="publish_date",
        label="Publish Date",
        widget="date",
        detail_key="publish_date",
        media_types=(MediaTypes.BOOK.value,),
    ),
    "air_date": CustomMetadataFieldSpec(
        name="air_date",
        label="Air Date",
        widget="date",
        detail_key="air_date",
        media_types=(MediaTypes.EPISODE.value,),
    ),
    "status": CustomMetadataFieldSpec(
        name="status",
        label="Metadata Status",
        detail_key="status",
        item_attr="status",
        placeholder="Ended, Released, Finished...",
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
            MediaTypes.MANGA.value,
            MediaTypes.GAME.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "season_count": CustomMetadataFieldSpec(
        name="season_count",
        label="Seasons",
        widget="number",
        detail_key="seasons",
        numeric_value=True,
        media_types=(MediaTypes.TV.value,),
    ),
    "episode_count": CustomMetadataFieldSpec(
        name="episode_count",
        label="Episodes",
        widget="number",
        detail_key="episodes",
        numeric_value=True,
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
            MediaTypes.ANIME.value,
        ),
    ),
    "chapter_count": CustomMetadataFieldSpec(
        name="chapter_count",
        label="Chapters",
        widget="number",
        detail_key="number_of_chapters",
        numeric_value=True,
        media_types=(MediaTypes.MANGA.value,),
    ),
    "volume_count": CustomMetadataFieldSpec(
        name="volume_count",
        label=gettext_noop("Volumes"),
        widget="number",
        detail_key="number_of_volumes",
        numeric_value=True,
        media_types=(MediaTypes.MANGA.value,),
    ),
    "issue_count": CustomMetadataFieldSpec(
        name="issue_count",
        label="Issues",
        widget="number",
        detail_key="number_of_issues",
        numeric_value=True,
        media_types=(MediaTypes.COMIC.value,),
    ),
    "page_count": CustomMetadataFieldSpec(
        name="page_count",
        label="Pages",
        widget="number",
        detail_key="number_of_pages",
        item_attr="number_of_pages",
        numeric_value=True,
        media_types=(MediaTypes.BOOK.value,),
    ),
    "runtime": CustomMetadataFieldSpec(
        name="runtime",
        label="Runtime",
        detail_key="runtime",
        item_attr="runtime",
        placeholder="2h 10min or 24m",
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
            MediaTypes.EPISODE.value,
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "format": CustomMetadataFieldSpec(
        name="format",
        label="Format",
        detail_key="format",
        item_attr="format",
        placeholder="Hardcover, Main game, One-shot...",
        media_types=(
            MediaTypes.GAME.value,
            MediaTypes.BOOK.value,
            MediaTypes.COMIC.value,
            MediaTypes.COMIC_ISSUE.value,
            MediaTypes.MANGA.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "studios": CustomMetadataFieldSpec(
        name="studios",
        label="Studios",
        widget="textarea",
        detail_key="studios",
        item_attr="studios",
        list_value=True,
        placeholder="Studio Bones, Madhouse",
        help_text=gettext_noop("One per line, or comma separated."),
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
            MediaTypes.GAME.value,
        ),
    ),
    "country": CustomMetadataFieldSpec(
        name="country",
        label="Country",
        detail_key="country",
        item_attr="country",
        placeholder="Japan",
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
            MediaTypes.MANGA.value,
            MediaTypes.GAME.value,
            MediaTypes.BOOK.value,
            MediaTypes.COMIC.value,
            MediaTypes.COMIC_ISSUE.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "languages": CustomMetadataFieldSpec(
        name="languages",
        label="Languages",
        widget="textarea",
        detail_key="languages",
        item_attr="languages",
        list_value=True,
        placeholder="English, Japanese",
        help_text=gettext_noop("One per line, or comma separated."),
        media_types=(
            MediaTypes.TV.value,
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
            MediaTypes.MANGA.value,
            MediaTypes.GAME.value,
            MediaTypes.BOOK.value,
            MediaTypes.COMIC.value,
            MediaTypes.COMIC_ISSUE.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "authors": CustomMetadataFieldSpec(
        name="authors",
        label="Authors",
        widget="textarea",
        detail_key="author",
        item_attr="authors",
        list_value=True,
        placeholder="Author Name",
        help_text=gettext_noop("One per line, or comma separated."),
        media_types=(
            MediaTypes.BOOK.value,
            MediaTypes.COMIC.value,
            MediaTypes.COMIC_ISSUE.value,
            MediaTypes.MANGA.value,
        ),
    ),
    "publishers": CustomMetadataFieldSpec(
        name="publishers",
        label="Publisher",
        detail_key="publisher",
        item_attr="publishers",
        placeholder="Publisher name",
        media_types=(
            MediaTypes.BOOK.value,
            MediaTypes.COMIC.value,
            MediaTypes.COMIC_ISSUE.value,
            MediaTypes.MANGA.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "isbn": CustomMetadataFieldSpec(
        name="isbn",
        label="ISBN",
        widget="textarea",
        detail_key="isbn",
        item_attr="isbn",
        list_value=True,
        placeholder="9780141187761",
        help_text=gettext_noop("One per line, or comma separated."),
        media_types=(MediaTypes.BOOK.value,),
    ),
    "platforms": CustomMetadataFieldSpec(
        name="platforms",
        label="Platforms",
        widget="textarea",
        detail_key="platforms",
        item_attr="platforms",
        list_value=True,
        placeholder="PC, PlayStation 5",
        help_text=gettext_noop("One per line, or comma separated."),
        media_types=(MediaTypes.GAME.value,),
    ),
    "themes": CustomMetadataFieldSpec(
        name="themes",
        label="Themes",
        widget="textarea",
        detail_key="themes",
        item_attr="themes",
        list_value=True,
        placeholder="Fantasy, Sci-Fi",
        help_text=gettext_noop("One per line, or comma separated."),
        media_types=(
            MediaTypes.GAME.value,
            MediaTypes.BOARDGAME.value,
        ),
    ),
    "source_material": CustomMetadataFieldSpec(
        name="source_material",
        label="Source Material",
        detail_key="source",
        item_attr="source_material",
        placeholder="Manga",
        media_types=(MediaTypes.ANIME.value,),
    ),
    "creators": CustomMetadataFieldSpec(
        name="creators",
        label="Creators",
        widget="textarea",
        detail_key="people",
        item_attr="creators",
        list_value=True,
        placeholder="Creator Name",
        help_text=gettext_noop("One per line, or comma separated."),
        media_types=(MediaTypes.COMIC.value,),
    ),
}

MUSIC_RELATION_FIELDS = frozenset(
    {"artist_name", "album_title", "track_number", "disc_number"}
)

MEDIA_TYPE_FIELD_ORDER: dict[str, list[str]] = {
    MediaTypes.TV.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "first_air_date",
        "last_air_date",
        "status",
        "season_count",
        "episode_count",
        "runtime",
        "studios",
        "country",
        "languages",
    ],
    MediaTypes.SEASON.value: [
        "season_title",
        "image_url",
        "synopsis",
        "first_air_date",
        "last_air_date",
        "episode_count",
        "runtime",
    ],
    MediaTypes.EPISODE.value: [
        "episode_title",
        "image_url",
        "synopsis",
        "air_date",
        "runtime",
    ],
    MediaTypes.MOVIE.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "release_date",
        "status",
        "runtime",
        "studios",
        "country",
        "languages",
    ],
    MediaTypes.ANIME.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "start_date",
        "end_date",
        "status",
        "episode_count",
        "runtime",
        "studios",
        "country",
        "languages",
        "source_material",
    ],
    MediaTypes.MANGA.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "start_date",
        "end_date",
        "status",
        "chapter_count",
        "volume_count",
        "authors",
        "publishers",
        "format",
        "country",
        "languages",
    ],
    MediaTypes.GAME.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "release_date",
        "status",
        "format",
        "platforms",
        "themes",
        "studios",
        "country",
        "languages",
    ],
    MediaTypes.BOOK.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "publish_date",
        "authors",
        "publishers",
        "isbn",
        "page_count",
        "format",
        "country",
        "languages",
    ],
    MediaTypes.COMIC.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "release_date",
        "authors",
        "creators",
        "publishers",
        "issue_count",
        "format",
        "country",
        "languages",
    ],
    MediaTypes.COMIC_ISSUE.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "release_date",
        "authors",
        "publishers",
        "format",
        "country",
        "languages",
    ],
    MediaTypes.BOARDGAME.value: [
        "title",
        "original_title",
        "localized_title",
        "image_url",
        "synopsis",
        "genres",
        "release_date",
        "publishers",
        "runtime",
        "format",
        "themes",
        "country",
        "languages",
    ],
    MediaTypes.MUSIC.value: [
        "title",
        "image_url",
        "synopsis",
        "genres",
        "artist_name",
        "album_title",
        "track_number",
        "disc_number",
    ],
}

DETAIL_VALUE_ORDER: dict[str, list[str]] = {
    media_type: [
        field_name for field_name in field_names if FIELD_SPECS[field_name].detail_key
    ]
    for media_type, field_names in MEDIA_TYPE_FIELD_ORDER.items()
}

MAX_PROGRESS_DETAIL_KEY = {
    MediaTypes.MOVIE.value: None,
    MediaTypes.TV.value: "episodes",
    MediaTypes.SEASON.value: "episodes",
    MediaTypes.ANIME.value: "episodes",
    MediaTypes.BOOK.value: "number_of_pages",
    MediaTypes.MANGA.value: "number_of_chapters",
    MediaTypes.COMIC.value: "number_of_issues",
}

RELEASE_DATE_DETAIL_KEYS = (
    "release_date",
    "first_air_date",
    "start_date",
    "publish_date",
    "air_date",
)

IMAGE_FIELD_NAME = "image_url"
LOCKABLE_COLUMNS = frozenset(
    {"image", "synopsis", "release_datetime", "runtime_minutes"}
    | {spec.item_attr for spec in FIELD_SPECS.values() if spec.item_attr}
)


def supports_custom_metadata(item_or_source, media_type: str | None = None) -> bool:
    """Return whether a media type supports editable custom metadata fields."""
    if hasattr(item_or_source, "media_type"):
        media_type = item_or_source.media_type
    elif media_type is None:
        media_type = item_or_source
    return media_type in MEDIA_TYPE_FIELD_ORDER


def supports_custom_provider(item_or_media_type) -> bool:
    """Return whether a route media type supports the Custom display provider."""
    media_type = (
        item_or_media_type.media_type
        if hasattr(item_or_media_type, "media_type")
        else item_or_media_type
    )
    return media_type in CUSTOM_PROVIDER_MEDIA_TYPES


def field_specs_for_media_type(media_type: str) -> list[CustomMetadataFieldSpec]:
    """Return ordered field specs for the given media type."""
    return [FIELD_SPECS[name] for name in MEDIA_TYPE_FIELD_ORDER.get(media_type, [])]


def field_specs_for_item(item) -> list[CustomMetadataFieldSpec]:
    """Return the fields this item's editor offers.

    Artist, album and track position link a Custom music entry to the manual
    catalog, so a provider track does not offer them.
    """
    from app.models import Sources

    specs = field_specs_for_media_type(item.media_type)
    if item.source == Sources.MANUAL.value:
        return specs
    return [spec for spec in specs if spec.name not in MUSIC_RELATION_FIELDS]


def _music_relation_values(item, viewer=None) -> dict:
    """Return the editor values of a Custom music entry's catalog links.

    The links belong to one person's entry; ``viewer`` picks theirs.
    """
    from app.models import Music, Sources

    if item.media_type != MediaTypes.MUSIC.value or item.source != Sources.MANUAL.value:
        return {}
    music = (
        Music.objects.filter(item=item, **({"user": viewer} if viewer else {}))
        .select_related("artist", "album", "track")
        .first()
    )
    if music is None:
        return {}
    from app.services import manual_music

    relations = manual_music.music_relations_from_item(music.user, item)
    return {
        "artist_name": relations["artist"],
        "album_title": relations["album"],
        "track_number": relations["track_number"],
        "disc_number": relations["disc_number"],
    }


def detail_field_names_for_media_type(media_type: str) -> list[str]:
    """Return ordered detail-backed field names for the given media type."""
    return DETAIL_VALUE_ORDER.get(media_type, [])


def _coerce_text_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(entry).strip() for entry in value if str(entry).strip()]
    if not value:
        return []
    return [str(value).strip()]


def _serialize_list_for_initial(value) -> str:
    return "\n".join(_coerce_text_list(value))


def _split_list_value(value) -> list[str]:
    if not value:
        return []
    parts = []
    for chunk in str(value).replace("\r", "\n").split("\n"):
        for entry in chunk.split(","):
            normalized = entry.strip()
            if normalized:
                parts.append(normalized)
    return list(dict.fromkeys(parts))


def _is_empty_value(value) -> bool:
    return value in (None, "", [], {})


def _date_to_iso(value) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _normalize_stored_value(value, spec: CustomMetadataFieldSpec):
    if spec.list_value:
        return _coerce_text_list(value)
    if spec.numeric_value:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None
    if spec.widget == "date":
        return _date_to_iso(value)
    return str(value).strip() if value not in (None, "") else ""


def _build_field(spec: CustomMetadataFieldSpec) -> forms.Field:
    common_kwargs = {
        "label": gettext(spec.label),
        "required": spec.required,
        "help_text": gettext(spec.help_text),
    }
    if spec.widget == "textarea":
        return forms.CharField(
            widget=forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": gettext(spec.placeholder),
                },
            ),
            **common_kwargs,
        )
    if spec.widget == "url":
        return _CoverAwareURLField(
            # Plain text input: a type="url" box would make the browser refuse
            # the /covers/... path of an uploaded cover. The field validates.
            widget=forms.TextInput(
                attrs={"placeholder": gettext(spec.placeholder), "inputmode": "url"}
            ),
            **common_kwargs,
        )
    if spec.widget == "date":
        return forms.DateField(
            widget=forms.DateInput(attrs={"type": "date"}),
            input_formats=["%Y-%m-%d"],
            **common_kwargs,
        )
    if spec.widget == "number":
        return forms.IntegerField(
            min_value=0,
            widget=forms.NumberInput(attrs={"min": 0}),
            **common_kwargs,
        )
    return forms.CharField(
        widget=forms.TextInput(attrs={"placeholder": gettext(spec.placeholder)}),
        **common_kwargs,
    )


class _CoverAwareURLField(forms.URLField):
    """A URL field that also keeps a cover the person uploaded to Floppy."""

    def clean(self, value):
        if local_covers.is_local(value):
            return value
        return super().clean(value)


def _manual_metadata_map(item) -> dict:
    payload = getattr(item, "manual_metadata", None)
    return payload if isinstance(payload, dict) else {}


def _manual_detail_map(item) -> dict:
    details = _manual_metadata_map(item).get("details")
    return details if isinstance(details, dict) else {}


def _release_date_fallback_value(item, spec: CustomMetadataFieldSpec):
    if spec.detail_key in RELEASE_DATE_DETAIL_KEYS:
        return getattr(item, "release_datetime", None)
    return ""


def _get_item_field_value(item, spec: CustomMetadataFieldSpec):
    value = ""
    if spec.name == "image_url":
        stored_image = _manual_metadata_map(item).get(spec.top_level_key or "")
        if stored_image not in (None, ""):
            value = stored_image
        else:
            image = getattr(item, "image", "") or ""
            value = "" if image == settings.IMG_NONE else image
    elif spec.name == "synopsis":
        value = _manual_metadata_map(item).get("synopsis")
        if value in (None, ""):
            value = getattr(item, "synopsis", "") or ""
    elif spec.name == "genres":
        manual = _manual_metadata_map(item)
        value = manual["genres"] if "genres" in manual else getattr(item, "genres", None)
    elif spec.top_level_key:
        value = _manual_metadata_map(item).get(spec.top_level_key)
        if _is_empty_value(value) and spec.item_attr:
            value = getattr(item, spec.item_attr, None)
        if _is_empty_value(value):
            value = ""
    elif spec.detail_key:
        details = _manual_detail_map(item)
        detail_value = details.get(spec.detail_key)
        if not _is_empty_value(detail_value):
            value = detail_value
        elif spec.item_attr:
            value = getattr(item, spec.item_attr, None)
        else:
            value = _release_date_fallback_value(item, spec)
    elif spec.item_attr:
        value = getattr(item, spec.item_attr, None)
    else:
        value = _release_date_fallback_value(item, spec)

    if spec.widget == "date":
        return _date_to_iso(value)
    return value


def initial_value_for_field(item, field_name: str):
    """Return the initial form value for a field on an item."""
    spec = FIELD_SPECS[field_name]
    value = _get_item_field_value(item, spec)
    if spec.list_value:
        return _serialize_list_for_initial(value)
    if spec.widget == "date":
        return _date_to_iso(value)
    if spec.numeric_value:
        return value if value not in ("", None) else None
    return value


def provider_value_for_item(item, field_name: str, fallback=None):
    """Return a provider-style top-level value for a custom-enabled item field."""
    spec = FIELD_SPECS[field_name]
    value = _get_item_field_value(item, spec)
    if _is_empty_value(value):
        value = fallback

    if spec.name == IMAGE_FIELD_NAME:
        normalized = str(value).strip() if value not in (None, "") else ""
        return normalized or settings.IMG_NONE
    if spec.list_value:
        return _coerce_text_list(value)
    if spec.numeric_value:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None
    if spec.widget == "date":
        return _date_to_iso(value)
    return str(value).strip() if value not in (None, "") else ""


def detail_value_for_item(item, field_name: str, fallback_details: dict | None = None):
    """Return the provider-style detail value for a field."""
    spec = FIELD_SPECS[field_name]
    if not spec.detail_key:
        return None

    details = _manual_detail_map(item)
    fallback_details = fallback_details or {}
    value = details.get(spec.detail_key)
    if _is_empty_value(value):
        if spec.item_attr:
            value = getattr(item, spec.item_attr, None)
        elif spec.detail_key in RELEASE_DATE_DETAIL_KEYS:
            value = getattr(item, "release_datetime", None)
    if _is_empty_value(value):
        value = fallback_details.get(spec.detail_key)

    if spec.widget == "date":
        return _date_to_iso(value)
    if spec.list_value:
        return _coerce_text_list(value)
    if spec.numeric_value:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None
    return str(value).strip() if value not in (None, "") else ""


# Fields a person locked (editing one locks it). A locked field keeps its value
# through provider refreshes; unlocking hands it back to the provider.
LOCKED_FIELDS_KEY = "_locked_fields"
# Form/API key listing every field that should be locked after a save. Absent
# means "leave the locks alone".
LOCKS_INPUT = "locked_fields"


def locked_fields(item) -> list[str]:
    """Return the field names explicitly edited while a provider was displayed."""
    payload = _manual_metadata_map(item)
    marked = payload.get(LOCKED_FIELDS_KEY)
    if not isinstance(marked, list):
        return []
    allowed = {spec.name for spec in field_specs_for_media_type(item.media_type)}
    return [name for name in marked if name in allowed]


def edited_title(item, viewer=None):
    """Return the viewer's own title or the provider-overlay one, or None."""
    if own := own_display_value(item, viewer, "title"):
        return own
    if "title" not in locked_fields(item):
        return None
    value = _manual_metadata_map(item).get("title")
    return value or None


def build_provider_overlay_metadata(base_metadata: dict, item) -> dict:
    """Overlay only the fields edited on top of a provider display.

    Fields the user never touched keep following the provider, so opening the
    editor and saving without changes freezes nothing. A marked field the
    user cleared (empty value, no stored key) hides the provider value.
    Marked values are read from the manual payload directly, so a later
    provider sync rewriting the Item columns cannot clobber an edit.
    """
    return _overlay_fields(
        base_metadata,
        item,
        locked_fields(item),
        _manual_metadata_map(item),
        _manual_detail_map(item),
    )


def build_personal_overlay_metadata(base_metadata: dict, item, viewer) -> dict:
    """Overlay the viewer's own values on a details payload.

    Where ``metadata_fields.select_metadata_fields`` ran, a video already has
    them, so callers there pass other types only (``has_item_overrides``).
    """
    if not item or not supports_custom_metadata(item):
        return base_metadata
    private = _private_overrides(item, viewer)
    if not private:
        return base_metadata
    keys = {name: FIELD_SPECS[name] for name in private}
    merged = _overlay_fields(
        base_metadata,
        item,
        list(private),
        {spec.top_level_key: private[name] for name, spec in keys.items() if private[name]},
        {spec.detail_key: private[name] for name, spec in keys.items() if private[name]},
    )
    if private.get("title"):
        merged["selected_title"] = merged["title"]
    return merged


def overlay_own_columns(fields: dict, item, viewer) -> dict:
    """Overlay the viewer's own values on a projection keyed by Item column."""
    if not has_item_overrides(item, viewer):
        return fields
    columns = {"title": "title", "synopsis": "synopsis", IMAGE_FIELD_NAME: "image"}
    merged = dict(fields)
    for name, value in _private_overrides(item, viewer).items():
        column = columns.get(name, "release_datetime")
        merged[column] = value or (settings.IMG_NONE if column == "image" else None)
        if column == "title" and "localized_title" in merged:
            merged["localized_title"] = value
    return merged


def _overlay_fields(base_metadata, item, marked, payload, manual_details) -> dict:
    merged = dict(base_metadata or {})
    if not marked:
        return merged
    details = merged.get("details")
    details = dict(details) if isinstance(details, dict) else {}
    for name in marked:
        spec = FIELD_SPECS[name]
        if spec.top_level_key:
            if spec.top_level_key in payload:
                value = _normalize_stored_value(payload[spec.top_level_key], spec)
            elif name == IMAGE_FIELD_NAME:
                value = settings.IMG_NONE
            else:
                value = [] if spec.list_value else ""
            merged[spec.top_level_key] = value
            if name in {"season_title", "episode_title"}:
                merged["title"] = value
        elif name == "genres":
            if "genres" in payload:
                merged["genres"] = _normalize_stored_value(payload["genres"], spec)
            else:
                merged["genres"] = []
        if spec.detail_key:
            if spec.detail_key in manual_details:
                value = _normalize_stored_value(manual_details[spec.detail_key], spec)
                if _is_empty_value(value):
                    details.pop(spec.detail_key, None)
                else:
                    details[spec.detail_key] = value
            else:
                details.pop(spec.detail_key, None)
    merged["details"] = details
    marked_names = set(marked)
    if "title" in marked_names and "localized_title" not in marked_names:
        merged["localized_title"] = merged.get("title")
    if marked_names & {"episode_count", "season_count", "chapter_count", "issue_count"}:
        merged["max_progress"] = manual_max_progress(
            item,
            details,
            fallback_max_progress=merged.get("max_progress"),
        )
    return merged


def private_field_names(item) -> dict[str, str]:
    """Map editor fields to the per-viewer override that stores them."""
    return {
        "title": "title",
        "episode_title": "title",
        "season_title": "title",
        "synopsis": "description",
        IMAGE_FIELD_NAME: "episode_thumbnail"
        if item.media_type == MediaTypes.EPISODE.value
        else "poster",
        "release_date": "release_date",
        "start_date": "release_date",
        "first_air_date": "release_date",
        "air_date": "release_date",
        "publish_date": "release_date",
    }


_VIDEO_TYPES = frozenset(
    {
        MediaTypes.MOVIE.value,
        MediaTypes.TV.value,
        MediaTypes.SEASON.value,
        MediaTypes.EPISODE.value,
        MediaTypes.ANIME.value,
    }
)


def has_item_overrides(item, viewer) -> bool:
    """Return whether this viewer's own values for the title hang off the Item."""
    return bool(
        item
        and item.pk
        and item.media_type not in _VIDEO_TYPES
        and supports_custom_metadata(item)
        and getattr(viewer, "is_authenticated", False)
    )


def own_display_value(item, viewer, field):
    """Return the viewer's own title or cover for lists and cards, or None.

    One query per viewer and request answers every card on the page.
    """
    if not getattr(viewer, "is_authenticated", False) or not getattr(item, "pk", None):
        return None
    values = getattr(viewer, "_own_display_values", None)
    if values is None:
        from django.db.models.functions import Coalesce

        from app.models import MetadataFieldOverride

        values = {
            (item_id, name): value
            for item_id, name, value in MetadataFieldOverride.objects.filter(
                user_id=viewer.pk, field__in=("title", "poster", "episode_thumbnail")
            )
            .exclude(value="")
            .values_list(Coalesce("item_id", "identity__item_id"), "field", "value")
        }
        viewer._own_display_values = values
    if field == "image":
        field = (
            "episode_thumbnail" if item.media_type == MediaTypes.EPISODE.value else "poster"
        )
    return values.get((item.pk, field))


def forget_own_display_values(viewer):
    """Read the viewer's own values again after one changed, on every page."""
    from app.cache_utils import clear_library_view_caches

    viewer._own_display_values = None
    clear_library_view_caches(viewer.pk)


def edits_are_personal(item, viewer) -> bool:
    """Return whether this viewer edits their own view of someone else's title."""
    from app.services.manual_access import may_change_original

    return not may_change_original(viewer, item)


def personal_field_names(item) -> set[str]:
    """Return the editor fields a person can change for themselves alone.

    A music entry's artist, album and track position are that person's own too.
    A video without its permanent address has nowhere to keep them.
    """
    from app.services.floppy_identity import identity_for_item

    if item.media_type in _VIDEO_TYPES and identity_for_item(item) is None:
        return set()
    names = {spec.name for spec in field_specs_for_item(item)}
    return names & (private_field_names(item).keys() | MUSIC_RELATION_FIELDS)


def _write_override(item, viewer, field, value):
    """Store one private value under the title's address."""
    from django.core.exceptions import ValidationError

    from app.services.floppy_identity import identity_for_item
    from app.services.metadata_fields import (
        write_item_override,
        write_metadata_override,
    )

    if item.media_type not in _VIDEO_TYPES:
        write_item_override(item, viewer, field, value)
        return
    identity = identity_for_item(item)
    if identity is None:
        message = gettext("A permanent title address is needed to save a private display field.")
        raise ValidationError(message)
    write_metadata_override(identity, viewer, field, value)


def _clear_override(item, viewer, field):
    """Drop one private value, so the original shows again."""
    from app.services.floppy_identity import identity_for_item
    from app.services.metadata_fields import (
        clear_item_override,
        clear_metadata_override,
    )

    if item.media_type not in _VIDEO_TYPES:
        clear_item_override(item, viewer, field)
    elif identity := identity_for_item(item):
        clear_metadata_override(identity, viewer, field)


def may_set_image(item, viewer) -> bool:
    """Return whether this viewer can change the cover, for everyone or themselves."""
    return not edits_are_personal(item, viewer) or IMAGE_FIELD_NAME in personal_field_names(item)


def creator_only_message() -> str:
    """Say why a change to someone else's title was refused."""
    return gettext("Only the person who added this title can change that.")


def personal_image(item, viewer):
    """Return the cover this viewer set for themselves, or None."""
    return _private_overrides(item, viewer).get(IMAGE_FIELD_NAME)


def save_personal_image(item, viewer, value) -> bool:
    """Store a cover for this viewer alone when the title is someone else's.

    Returns False when the viewer may change the title itself, so the caller
    saves it there; a cover of their own that would hide it is dropped. Raises
    ``ValidationError`` when neither is possible.
    """
    from django.core.exceptions import ValidationError

    from app import local_covers
    field = private_field_names(item)[IMAGE_FIELD_NAME]
    if not edits_are_personal(item, viewer):
        own = personal_image(item, viewer)
        if own == value:
            # The form posted back what it showed: keep it theirs, not shared.
            return bool(own)
        if own:
            _clear_override(item, viewer, field)
            local_covers.discard_if_unused(own)
        return False
    if not may_set_image(item, viewer):
        raise ValidationError(creator_only_message())
    previous = personal_image(item, viewer)
    if (previous or item.image) != value:
        _write_override(item, viewer, field, value)
        local_covers.discard_if_unused(previous)
    return True


def _private_overrides(item, viewer) -> dict:
    """Return this viewer's private values, keyed by editor field name."""
    from app.models import MetadataFieldOverride
    from app.services.floppy_identity import identity_for_item

    if not getattr(viewer, "is_authenticated", False):
        return {}
    if item.media_type in _VIDEO_TYPES:
        address = {"identity": identity_for_item(item)}
        if address["identity"] is None:
            return {}
    else:
        address = {"item": item}
    stored = dict(
        MetadataFieldOverride.objects.filter(user=viewer, **address).values_list(
            "field", "value"
        )
    )
    names = {spec.name for spec in field_specs_for_media_type(item.media_type)}
    return {
        name: stored[field]
        for name, field in private_field_names(item).items()
        if name in names and field in stored
    }


def uses_custom_display(item, viewer) -> bool:
    """Return whether no provider refresh can reach what this viewer sees."""
    from app.models import MetadataProviderPreference, Sources

    if item.source == Sources.MANUAL.value:
        return True
    return viewer.is_authenticated and (
        MetadataProviderPreference.objects.filter(
            item=item, user=viewer, provider=Sources.MANUAL.value
        ).exists()
    )


def editor_state(item, viewer) -> dict:
    """Return the current values and locks the editor shows this viewer."""
    values = {
        spec.name: initial_value_for_field(item, spec.name)
        for spec in field_specs_for_item(item)
    }
    if edits_are_personal(item, viewer):
        # Someone else's title: only this viewer's own values are theirs to lock.
        values.update(_music_relation_values(item, viewer))
        private = _private_overrides(item, viewer)
        return {"values": values | private, "lockable": True, "locked": set(private)}
    values.update(_music_relation_values(item))
    lockable = not uses_custom_display(item, viewer)
    locked = set()
    if lockable:
        private = _private_overrides(item, viewer)
        values.update(private)
        locked = set(locked_fields(item)) | set(private)
    return {"values": values, "lockable": lockable, "locked": locked}


def locked_columns(item) -> dict:
    """Return the Item columns that locked fields pin, with their values."""
    payload = _manual_metadata_map(item)
    details = _manual_detail_map(item)
    columns = {}
    for name in locked_fields(item):
        spec = FIELD_SPECS[name]
        if name == IMAGE_FIELD_NAME:
            columns["image"] = payload.get("image") or settings.IMG_NONE
            continue
        if spec.detail_key in RELEASE_DATE_DETAIL_KEYS:
            columns["release_datetime"] = helpers.extract_release_datetime(
                {"details": details}
            )
        column = "synopsis" if name == "synopsis" else spec.item_attr
        if name == "genres":
            column, value = "genres", payload.get("genres")
        elif spec.top_level_key in payload:
            value = payload[spec.top_level_key]
        else:
            value = details.get(spec.detail_key)
        if not column:
            continue
        if _is_empty_value(value):
            # A cleared field stays cleared, but a title is never blank.
            if name == "title":
                continue
            # Numbers and dates clear to null; text columns cannot hold it.
            nullable = item._meta.get_field(column).null
            value = [] if spec.list_value else None if nullable else ""
        columns[column] = value
        if name == "runtime":
            columns["runtime_minutes"] = (
                parse_runtime_to_minutes(str(value)) if value else None
            )
    return columns


def follow_chosen_image(item, url) -> list[str]:
    """Move a locked artwork field to the picture a person just chose."""
    if IMAGE_FIELD_NAME not in locked_fields(item):
        return []
    item.manual_metadata = {**item.manual_metadata, "image": url}
    return ["manual_metadata"]


_FIELD_ICONS = {
    "title": "edit",
    "original_title": "edit",
    "localized_title": "globe",
    "image": "image",
    "image_url": "image",
    "genres": "tag",
    "release_date": "calendar",
    "start_date": "calendar",
    "end_date": "calendar",
    "status": "circleCheck",
    "runtime": "clock",
    "studios": "building",
    "country": "mapPin",
    "languages": "globe",
}


def field_icon(name) -> str:
    """Return the icon of an editor field; web and app rows show the same one."""
    return _FIELD_ICONS.get(name, "page")


def is_list_field(name) -> bool:
    """Return True for a field holding several names, shown as one row per name."""
    spec = FIELD_SPECS.get(name)
    return bool(spec and spec.list_value)


def editor_payload(item, viewer) -> dict:
    """Return the editable field specs and current values for API clients."""
    state = editor_state(item, viewer)
    personal = personal_field_names(item) if edits_are_personal(item, viewer) else None
    fields = []
    for spec in field_specs_for_item(item):
        if personal is not None and spec.name not in personal:
            continue
        value = state["values"][spec.name]
        fields.append(
            {
                "name": spec.name,
                "icon": field_icon(spec.name),
                "label": gettext(spec.label),
                "widget": spec.widget,
                "list": spec.list_value,
                "value": "" if value is None else str(value),
                "placeholder": gettext(spec.placeholder),
                "help": gettext(spec.help_text),
                "required": spec.required,
                "locked": spec.name in state["locked"],
            }
        )
    return {"fields": fields, "lockable": state["lockable"]}


def build_manual_detail_payload(
    item,
    *,
    fallback_details: dict | None = None,
) -> OrderedDict:
    """Return ordered detail metadata for a manual/custom item."""
    details = OrderedDict()
    for field_name in detail_field_names_for_media_type(item.media_type):
        spec = FIELD_SPECS[field_name]
        value = detail_value_for_item(
            item,
            field_name,
            fallback_details=fallback_details,
        )
        if _is_empty_value(value):
            continue
        details[spec.detail_key] = value
    return details


def get_manual_synopsis(item) -> str:
    """Return a stored manual synopsis or the default fallback."""
    synopsis = str(_manual_metadata_map(item).get("synopsis") or "").strip()
    return synopsis or "No synopsis available."


def get_manual_top_level_value(item, key: str):
    """Return a stored manual top-level metadata value."""
    value = _manual_metadata_map(item).get(key)
    if isinstance(value, str):
        return value.strip()
    return value


def build_custom_overlay_metadata(base_metadata: dict, item) -> dict:
    """Overlay stored custom metadata onto provider metadata for any tracked item."""
    merged = dict(base_metadata or {})
    base_details = merged.get("details")
    base_details = dict(base_details) if isinstance(base_details, dict) else {}

    merged["title"] = provider_value_for_item(
        item,
        "title",
        fallback=merged.get("title"),
    )
    merged["original_title"] = provider_value_for_item(
        item,
        "original_title",
        fallback=merged.get("original_title"),
    )
    merged["localized_title"] = provider_value_for_item(
        item,
        "localized_title",
        fallback=merged.get("localized_title") or merged.get("title"),
    )
    merged["image"] = provider_value_for_item(
        item,
        IMAGE_FIELD_NAME,
        fallback=merged.get("image"),
    )
    merged["synopsis"] = provider_value_for_item(
        item,
        "synopsis",
        fallback=merged.get("synopsis"),
    )
    merged["genres"] = provider_value_for_item(
        item,
        "genres",
        fallback=merged.get("genres"),
    )

    custom_details = build_manual_detail_payload(
        item,
        fallback_details=base_details,
    )
    merged["details"] = base_details | dict(custom_details)
    merged["max_progress"] = manual_max_progress(
        item,
        merged["details"],
        fallback_max_progress=merged.get("max_progress"),
    )
    merged["max_progress_volumes"] = manual_max_progress_volumes(
        item,
        merged["details"],
        fallback_max_progress=merged.get("max_progress_volumes"),
    )
    return merged


def set_provider_preference(user, item, media_type, provider):
    """Persist a viewer's choice together with any first-use shared snapshot."""
    from app.models import MetadataProviderPreference, Sources
    from app.services.sync_lock import run_catalog_write

    def save():
        if provider == Sources.MANUAL.value and supports_custom_provider(media_type):
            snapshot_custom_metadata(item)
        MetadataProviderPreference.objects.update_or_create(
            user=user, item=item, defaults={"provider": provider}
        )

    run_catalog_write(save, "set metadata provider preference")


def snapshot_custom_metadata(item) -> list[str]:
    """Initialize the shared Custom snapshot once from stored catalog fields."""
    if not item or not supports_custom_metadata(item):
        return []
    from django.db import transaction

    from app.models import Item

    with transaction.atomic():
        stored = Item.objects.select_for_update().get(pk=item.pk)
        if stored.manual_metadata:
            item.manual_metadata = stored.manual_metadata
            return []
        payload = {"details": {}}
        for spec in field_specs_for_media_type(stored.media_type):
            if spec.name == "synopsis":
                value = stored.synopsis
            elif spec.name in {"season_title", "episode_title"}:
                value = stored.title
            else:
                value = _get_item_field_value(stored, spec)
            value = _normalize_stored_value(value, spec)
            if not _is_empty_value(value):
                if spec.top_level_key:
                    payload[spec.top_level_key] = value
                if spec.detail_key:
                    payload["details"][spec.detail_key] = value
                if spec.name == "genres":
                    payload["genres"] = value
        if Item.objects.filter(pk=stored.pk, manual_metadata={}).update(
            manual_metadata=payload
        ):
            item.manual_metadata = payload
            return ["manual_metadata"]
        item.refresh_from_db(fields=["manual_metadata"])
        return []


def manual_max_progress(item, details: dict | None = None, fallback_max_progress=None):
    """Return the best max_progress value for a manual/custom item."""
    if item.media_type == MediaTypes.MOVIE.value:
        return 1

    details = details or {}
    detail_key = MAX_PROGRESS_DETAIL_KEY.get(item.media_type)
    if detail_key:
        try:
            value = details.get(detail_key)
            if value not in (None, ""):
                return int(value)
        except (TypeError, ValueError):
            pass
    return fallback_max_progress


def manual_max_progress_volumes(
    item,
    details: dict | None = None,
    fallback_max_progress=None,
):
    """Return a manual volume total for manga, or the provider fallback."""
    if item.media_type != MediaTypes.MANGA.value:
        return fallback_max_progress

    details = details or {}
    try:
        value = details.get("number_of_volumes")
        if value not in (None, ""):
            return int(value)
    except (TypeError, ValueError):
        pass
    return fallback_max_progress


class ManualMetadataForm(forms.Form):
    """Edit metadata for a manual/custom library item."""

    def __init__(self, *args, item=None, partial=False, **kwargs):
        """Build the media-type-specific metadata form for a manual item."""
        self.item = item
        super().__init__(*args, **kwargs)

        if not item or not supports_custom_metadata(item):
            return

        for spec in field_specs_for_item(item):
            if (
                partial
                and self.is_bound
                and self.add_prefix(spec.name) not in self.data
            ):
                continue
            self.fields[spec.name] = _build_field(spec)
            if partial and spec.name == "title":
                self.fields[spec.name].required = False

        if not self.is_bound:
            for spec in field_specs_for_item(item):
                self.initial[spec.name] = initial_value_for_field(item, spec.name)
            self.initial.update(_music_relation_values(item))

    lockable = False
    locked_names = frozenset()

    def show_viewer_state(self, viewer):
        """Fill the form with what this viewer sees, and which fields are locked."""
        state = editor_state(self.item, viewer)
        self.initial.update(state["values"])
        self.lockable = state["lockable"]
        self.locked_names = state["locked"]
        if edits_are_personal(self.item, viewer):
            for name in self.fields.keys() - personal_field_names(self.item):
                del self.fields[name]

    def _clean_field_value(self, spec: CustomMetadataFieldSpec):
        value = self.cleaned_data.get(spec.name)
        if spec.list_value:
            return _split_list_value(value)
        if spec.numeric_value:
            return int(value) if value not in (None, "") else None
        if spec.widget == "date":
            return _date_to_iso(value)
        return str(value).strip() if value not in (None, "") else ""

    def _assign_item_value(
        self,
        attr_name: str,
        new_value,
        update_fields: list[str],
    ) -> None:
        item = self.item
        if getattr(item, attr_name) != new_value:
            setattr(item, attr_name, new_value)
            update_fields.append(attr_name)

    def _sync_release_datetime(self, details: dict, update_fields: list[str]) -> None:
        release_datetime = helpers.extract_release_datetime({"details": details})
        self._assign_item_value("release_datetime", release_datetime, update_fields)

    def _sync_runtime_minutes(self, update_fields: list[str]) -> None:
        runtime_value = str(self.item.runtime or "").strip()
        runtime_minutes = (
            parse_runtime_to_minutes(runtime_value) if runtime_value else None
        )
        self._assign_item_value("runtime_minutes", runtime_minutes, update_fields)

    def save(self, *, field_names=None, viewer=None, lock=False, release=()):
        """Merge only the supplied shared fields into the current catalog snapshot.

        With ``lock``, the saved names are also recorded in the
        payload marker so the provider display can overlay exactly those
        fields (see ``build_provider_overlay_metadata``).
        """
        if not self.item or not supports_custom_metadata(self.item):
            return []
        if field_names is None:
            field_names = {
                name for name in self.fields if self.add_prefix(name) in self.data
            }
        if not field_names and not release:
            return []

        payload = dict(_manual_metadata_map(self.item))
        details = dict(_manual_detail_map(self.item))
        update_fields = []
        for name in release:
            spec = FIELD_SPECS[name]
            payload.pop(spec.top_level_key, None)
            details.pop(spec.detail_key, None)
            if name == "genres":
                payload.pop("genres", None)
        for name in field_names:
            spec = FIELD_SPECS[name]
            value = self._clean_field_value(spec)
            for key, values in (
                (spec.top_level_key, payload),
                (spec.detail_key, details),
            ):
                if key:
                    if _is_empty_value(value):
                        values.pop(key, None)
                    else:
                        values[key] = value
            if name == "genres":
                # Genres have no top-level or detail key; keep them in the
                # payload so a provider sync cannot clobber the edit.
                if _is_empty_value(value):
                    payload.pop("genres", None)
                else:
                    payload["genres"] = value
            if name == IMAGE_FIELD_NAME:
                self._assign_item_value(
                    "image", value or settings.IMG_NONE, update_fields
                )
            elif spec.item_attr:
                self._assign_item_value(spec.item_attr, value, update_fields)

        if details or "details" in payload:
            payload["details"] = details
        if lock or release:
            marked = set(payload.get(LOCKED_FIELDS_KEY) or [])
            if lock:
                marked |= set(field_names)
            payload[LOCKED_FIELDS_KEY] = sorted(marked - set(release))
        self._assign_item_value("manual_metadata", payload, update_fields)
        if any(
            FIELD_SPECS[name].detail_key in RELEASE_DATE_DETAIL_KEYS
            for name in field_names
        ):
            self._sync_release_datetime(details, update_fields)
        if "runtime" in field_names:
            self._sync_runtime_minutes(update_fields)

        if update_fields:
            self.item.save(update_fields=update_fields)

        if self.save_music_relations(field_names, viewer):
            update_fields.append("music_relationships")
        return update_fields

    def save_music_relations(self, field_names, viewer=None) -> bool:
        """Link the viewer's own music entry to the artist, album and position."""
        if (
            self.item.media_type == MediaTypes.MUSIC.value
            and MUSIC_RELATION_FIELDS.intersection(field_names)
        ):
            from app.services import manual_music

            music = manual_music.manual_music_for_item(
                viewer or self._music_owner(),
                self.item,
            )
            if music is None:
                message = gettext(
                    "This music entry has no tracked row to attach relationships to."
                )
                raise forms.ValidationError(message)
            current = manual_music.music_relations_from_item(music.user, self.item)
            artist_name = (
                self.cleaned_data.get("artist_name")
                if "artist_name" in field_names
                else current["artist"]
            )
            album_title = (
                self.cleaned_data.get("album_title")
                if "album_title" in field_names
                else current["album"]
            )
            track_number = (
                self.cleaned_data.get("track_number")
                if "track_number" in field_names
                else current["track_number"]
            )
            disc_number = (
                self.cleaned_data.get("disc_number")
                if "disc_number" in field_names
                else current["disc_number"]
            )
            manual_music.attach_manual_music_from_metadata(
                user=viewer or music.user,
                music=music,
                title=self.item.title,
                artist_name=artist_name,
                album_title=album_title,
                track_number=track_number,
                disc_number=disc_number,
            )
            return True
        return False

    def _music_owner(self):
        from app.models import Music

        music = Music.objects.filter(item=self.item).only("user_id").first()
        return music.user if music is not None else None


def save_metadata_form_for_viewer(form, viewer):
    """Route each submitted field to its current private or shared scope atomically."""
    from django.core.exceptions import ValidationError

    from app.models import Item, Sources
    from app.services.sync_lock import run_catalog_write

    def save():
        item = Item.objects.select_for_update().get(pk=form.item.pk)
        form.item = item

        def require_shared_title():
            if (
                "title" in form.fields
                and form.add_prefix("title") in form.data
                and not form.cleaned_data["title"]
            ):
                message = gettext("Enter a title for shared metadata.")
                raise ValidationError(message)

        personal = edits_are_personal(item, viewer)
        if uses_custom_display(item, viewer) and not personal:
            require_shared_title()
            if item.source == Sources.MANUAL.value or item.media_type not in _VIDEO_TYPES:
                # A value of their own from before would hide this edit.
                for name in _private_overrides(item, viewer).keys() & form.fields.keys():
                    if form.add_prefix(name) in form.data:
                        _clear_override(item, viewer, private_field_names(item)[name])
            return form.save(viewer=viewer)

        private_names = private_field_names(item)
        private = _private_overrides(item, viewer)
        locked = set(private) if personal else set(locked_fields(item)) | set(private)
        names = {spec.name for spec in field_specs_for_item(item)}
        raw = form.data.get(form.add_prefix(LOCKS_INPUT))
        if raw is None:
            wanted = None
        else:
            listed = raw if isinstance(raw, list) else str(raw).split(",")
            wanted = names & set(listed)
        released = set() if wanted is None else locked - wanted
        pinned = set() if wanted is None else wanted - locked

        submitted = [n for n in form.fields if form.add_prefix(n) in form.data]
        for name in pinned - set(submitted):
            form.cleaned_data[name] = initial_value_for_field(item, name)

        def changed_by_viewer(name):
            spec = FIELD_SPECS[name]
            if personal and name in MUSIC_RELATION_FIELDS:
                current = _music_relation_values(item, viewer).get(name)
            else:
                current = private.get(name, _get_item_field_value(item, spec))
            return form._clean_field_value(spec) != _normalize_stored_value(
                current, spec
            )

        # An untouched field must not freeze the provider value: only edits and
        # explicit locks are saved, and both lock the field.
        keep = [n for n in submitted if n not in released and changed_by_viewer(n)]
        keep += [n for n in sorted(pinned) if n not in keep]
        if (
            item.media_type not in _VIDEO_TYPES
            and "title" in keep
            and not form.cleaned_data["title"]
        ):
            message = gettext("Enter a title.")
            raise ValidationError(message)

        music = []
        if personal:
            if set(keep) - personal_field_names(item):
                raise ValidationError(creator_only_message())
            if form.save_music_relations(keep, viewer):
                music = ["music_relationships"]
                keep = [name for name in keep if name not in MUSIC_RELATION_FIELDS]

        changed = music
        shared = []
        for name in sorted(released):
            field = private_names.get(name)
            if field and name in private:
                _clear_override(item, viewer, field)
                changed.append(field)
        for name in keep:
            if field := private_names.get(name):
                _write_override(
                    item, viewer, field, form._clean_field_value(FIELD_SPECS[name])
                )
                changed.append(field)
            else:
                shared.append(name)
        # Books and the like were once edited for everyone. Unlocking such a
        # field still returns the provider's value; a value of their own goes first.
        once_shared = set() if item.media_type in _VIDEO_TYPES else set(locked_fields(item))
        once_shared -= private.keys()
        return changed + form.save(
            field_names=shared,
            viewer=viewer,
            lock=True,
            release=[
                n
                for n in released
                if not personal and (n not in private_names or n in once_shared)
            ],
        )

    return run_catalog_write(save, "save scoped metadata fields")
