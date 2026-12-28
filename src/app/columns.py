from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.utils.translation import gettext_noop

from app.models import MediaTypes
from app.models.item import critic_rating_media_types

TableType = str
VisibilityRule = Callable[[str, str, Any], bool]


@dataclass(frozen=True)
class ColumnDef:
    """Definition for a table column in media/artist list views."""

    key: str
    label: str
    th_classes: str
    td_classes: str
    cell_template: str
    table_types: tuple[TableType, ...]
    is_visible: VisibilityRule | None = None
    default_order: int = 0
    user_hideable: bool = True


def _show_progress(media_type: str, current_sort: str, _user: Any) -> bool:
    return media_type != MediaTypes.MOVIE.value and current_sort != "time_left"


def _show_episodes_left(media_type: str, current_sort: str, _user: Any) -> bool:
    return media_type == MediaTypes.TV.value and current_sort == "time_left"


def _show_time_left(media_type: str, current_sort: str, _user: Any) -> bool:
    return media_type == MediaTypes.TV.value and current_sort == "time_left"


def _show_game_time_to_beat(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type == MediaTypes.GAME.value


def _show_igdb_user_rating(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type == MediaTypes.GAME.value


def _show_platform(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type == MediaTypes.GAME.value


def _show_runtime(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type in (
        MediaTypes.MOVIE.value,
        MediaTypes.TV.value,
        MediaTypes.ANIME.value,
    )


def _show_time_watched(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type in (
        MediaTypes.MOVIE.value,
        MediaTypes.TV.value,
        MediaTypes.ANIME.value,
    )


def _show_popularity(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type in (
        MediaTypes.MOVIE.value,
        MediaTypes.TV.value,
        MediaTypes.ANIME.value,
    )


def _show_critic_rating(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type in critic_rating_media_types()


def _show_audience_rating(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type not in (
        MediaTypes.MUSIC.value,
        MediaTypes.PODCAST.value,
    )


def _show_last_watched(media_type: str, current_sort: str, _user: Any) -> bool:
    return media_type == MediaTypes.TV.value and current_sort != "time_left"


def _show_next_episode_air_date(media_type: str, current_sort: str, _user: Any) -> bool:
    return (
        media_type
        in (
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
            MediaTypes.ANIME.value,
        )
        and current_sort == "next_episode_air_date"
    )


def _show_author(media_type: str, _current_sort: str, _user: Any) -> bool:
    return media_type in (
        MediaTypes.BOOK.value,
        MediaTypes.COMIC.value,
        MediaTypes.MANGA.value,
    )


def _show_channel(media_type: str, _current_sort: str, _user: Any) -> bool:
    # A video's channel is stored as its author.
    return media_type == MediaTypes.VIDEO.value


MEDIA_COLUMNS: list[ColumnDef] = [
    ColumnDef(
        key="image",
        label="",
        th_classes="p-2 w-15",
        td_classes="p-2 relative",
        cell_template="app/components/cells/media_image_cell.html",
        table_types=("media",),
        default_order=10,
        user_hideable=False,
    ),
    ColumnDef(
        key="title",
        label=gettext_noop("Title"),
        th_classes="p-2 pe-8 w-2/5",
        td_classes="p-2 pe-8 font-medium",
        cell_template="app/components/cells/media_title_cell.html",
        table_types=("media",),
        default_order=20,
        user_hideable=False,
    ),
    ColumnDef(
        key="author",
        label=gettext_noop("Author"),
        th_classes="p-2 pe-6",
        td_classes="p-2 pe-6 text-gray-200",
        cell_template="app/components/cells/media_author_cell.html",
        table_types=("media",),
        is_visible=_show_author,
        default_order=25,
    ),
    ColumnDef(
        key="channel",
        label=gettext_noop("Channel"),
        th_classes="p-2 pe-6",
        td_classes="p-2 pe-6 text-gray-200",
        cell_template="app/components/cells/media_author_cell.html",
        table_types=("media",),
        is_visible=_show_channel,
        default_order=25,
    ),
    ColumnDef(
        key="media_type",
        label=gettext_noop("Media Type"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_media_type_cell.html",
        table_types=("list",),
        default_order=27,
    ),
    ColumnDef(
        key="score",
        label=gettext_noop("Score"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_score_cell.html",
        table_types=("media",),
        default_order=30,
    ),
    ColumnDef(
        key="audience_rating",
        label=gettext_noop("Audience Rating"),
        th_classes="p-2 text-center w-28",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/audience_rating_cell.html",
        table_types=("media",),
        is_visible=_show_audience_rating,
        default_order=34,
    ),
    ColumnDef(
        key="critic_rating",
        label=gettext_noop("Critic Rating"),
        th_classes="p-2 text-center w-28",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/critic_rating_cell.html",
        table_types=("media",),
        is_visible=_show_critic_rating,
        default_order=35,
    ),
    ColumnDef(
        key="progress",
        label=gettext_noop("Progress"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/progress_cell.html",
        table_types=("media",),
        is_visible=_show_progress,
        default_order=40,
    ),
    ColumnDef(
        key="episodes_left",
        label=gettext_noop("Episodes Left"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/episodes_left_cell.html",
        table_types=("media",),
        is_visible=_show_episodes_left,
        default_order=50,
    ),
    ColumnDef(
        key="time_left",
        label=gettext_noop("Time Left"),
        th_classes="p-2 text-center w-24",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/time_left_cell.html",
        table_types=("media",),
        is_visible=_show_time_left,
        default_order=60,
    ),
    ColumnDef(
        key="time_to_beat",
        label=gettext_noop("Time to Beat"),
        th_classes="p-2 text-center w-28",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/time_to_beat_cell.html",
        table_types=("media",),
        is_visible=_show_game_time_to_beat,
        default_order=65,
    ),
    ColumnDef(
        key="runtime",
        label=gettext_noop("Runtime"),
        th_classes="p-2 text-center w-28",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/runtime_cell.html",
        table_types=("media",),
        is_visible=_show_runtime,
        default_order=66,
    ),
    ColumnDef(
        key="time_watched",
        label=gettext_noop("Time Watched"),
        th_classes="p-2 text-center w-28",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/time_watched_cell.html",
        table_types=("media",),
        is_visible=_show_time_watched,
        default_order=67,
    ),
    ColumnDef(
        key="popularity",
        label=gettext_noop("Popularity"),
        th_classes="p-2 text-center w-24",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/popularity_cell.html",
        table_types=("media",),
        is_visible=_show_popularity,
        default_order=68,
    ),
    ColumnDef(
        key="user_rating",
        label=gettext_noop("User Rating"),
        th_classes="p-2 text-center w-28",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/user_rating_cell.html",
        table_types=("media",),
        is_visible=_show_igdb_user_rating,
        default_order=69,
    ),
    ColumnDef(
        key="platform",
        label=gettext_noop("Platform"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/platform_cell.html",
        table_types=("media",),
        is_visible=_show_platform,
        default_order=71,
    ),
    ColumnDef(
        key="last_watched",
        label=gettext_noop("Last Watched"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/last_watched_cell.html",
        table_types=("media",),
        is_visible=_show_last_watched,
        default_order=70,
    ),
    ColumnDef(
        key="genres",
        label=gettext_noop("Genres"),
        th_classes="p-2 max-w-[16rem]",
        td_classes="p-2 max-w-[16rem]",
        cell_template="app/components/cells/media_genres_cell.html",
        table_types=("media",),
        default_order=78,
    ),
    ColumnDef(
        key="tags",
        label=gettext_noop("Tags"),
        th_classes="p-2 max-w-[16rem]",
        td_classes="p-2 max-w-[16rem]",
        cell_template="app/components/cells/media_tags_cell.html",
        table_types=("media",),
        default_order=79,
    ),
    ColumnDef(
        key="status",
        label=gettext_noop("Status"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_status_cell.html",
        table_types=("media",),
        default_order=80,
    ),
    ColumnDef(
        key="release_date",
        label=gettext_noop("Release Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_release_date_cell.html",
        table_types=("media",),
        default_order=85,
    ),
    ColumnDef(
        key="next_episode_air_date",
        label=gettext_noop("Episode Air Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/next_episode_air_date_cell.html",
        table_types=("media",),
        is_visible=_show_next_episode_air_date,
        default_order=86,
    ),
    ColumnDef(
        key="date_added",
        label=gettext_noop("Date Added"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_date_added_cell.html",
        table_types=("media",),
        default_order=87,
    ),
    ColumnDef(
        key="start_date",
        label=gettext_noop("Start Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_start_date_cell.html",
        table_types=("media",),
        default_order=90,
    ),
    ColumnDef(
        key="end_date",
        label=gettext_noop("End Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_end_date_cell.html",
        table_types=("media",),
        default_order=100,
    ),
    ColumnDef(
        key="entry_source",
        label=gettext_noop("Source"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/media_entry_source_cell.html",
        table_types=("media",),
        default_order=102,
    ),
    ColumnDef(
        key="notes",
        label=gettext_noop("Notes"),
        th_classes="p-2",
        td_classes="p-2",
        cell_template="app/components/cells/media_notes_cell.html",
        table_types=("media",),
        default_order=105,
    ),
    ColumnDef(
        key="synopsis",
        label=gettext_noop("Description"),
        th_classes="p-2",
        td_classes="p-2",
        cell_template="app/components/cells/media_synopsis_cell.html",
        table_types=("media",),
        default_order=106,
    ),
    ColumnDef(
        key="image",
        label="",
        th_classes="p-2 w-15",
        td_classes="p-2 relative",
        cell_template="app/components/cells/artist_image_cell.html",
        table_types=("artist",),
        default_order=10,
        user_hideable=False,
    ),
    ColumnDef(
        key="artist_name",
        label=gettext_noop("Artist"),
        th_classes="p-2 pe-8 w-2/5",
        td_classes="p-2 pe-8 font-medium",
        cell_template="app/components/cells/artist_name_cell.html",
        table_types=("artist",),
        default_order=20,
        user_hideable=False,
    ),
    ColumnDef(
        key="score",
        label=gettext_noop("Score"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/artist_score_cell.html",
        table_types=("artist",),
        default_order=30,
    ),
    ColumnDef(
        key="status",
        label=gettext_noop("Status"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/artist_status_cell.html",
        table_types=("artist",),
        default_order=40,
    ),
    ColumnDef(
        key="release_date",
        label=gettext_noop("Release Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/artist_release_date_cell.html",
        table_types=("artist",),
        default_order=45,
    ),
    ColumnDef(
        key="date_added",
        label=gettext_noop("Date Added"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/artist_date_added_cell.html",
        table_types=("artist",),
        default_order=47,
    ),
    ColumnDef(
        key="start_date",
        label=gettext_noop("Start Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/artist_start_date_cell.html",
        table_types=("artist",),
        default_order=50,
    ),
    ColumnDef(
        key="end_date",
        label=gettext_noop("End Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/artist_end_date_cell.html",
        table_types=("artist",),
        default_order=60,
    ),
    # Album columns
    ColumnDef(
        key="image",
        label="",
        th_classes="p-2 w-15",
        td_classes="p-2 relative",
        cell_template="app/components/cells/album_image_cell.html",
        table_types=("album",),
        default_order=10,
        user_hideable=False,
    ),
    ColumnDef(
        key="album_title",
        label=gettext_noop("Album"),
        th_classes="p-2 pe-8 w-2/5",
        td_classes="p-2 pe-8 font-medium",
        cell_template="app/components/cells/album_title_cell.html",
        table_types=("album",),
        default_order=20,
        user_hideable=False,
    ),
    ColumnDef(
        key="album_artist",
        label=gettext_noop("Artist"),
        th_classes="p-2 pe-8",
        td_classes="p-2 pe-8",
        cell_template="app/components/cells/album_artist_cell.html",
        table_types=("album",),
        default_order=30,
    ),
    ColumnDef(
        key="album_score",
        label=gettext_noop("Score"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/album_score_cell.html",
        table_types=("album",),
        default_order=40,
    ),
    ColumnDef(
        key="album_status",
        label=gettext_noop("Status"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/album_status_cell.html",
        table_types=("album",),
        default_order=50,
    ),
    ColumnDef(
        key="album_release_date",
        label=gettext_noop("Release Date"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/album_release_date_cell.html",
        table_types=("album",),
        default_order=60,
    ),
    ColumnDef(
        key="album_date_added",
        label=gettext_noop("Date Added"),
        th_classes="p-2 text-center",
        td_classes="p-2 text-center",
        cell_template="app/components/cells/album_date_added_cell.html",
        table_types=("album",),
        default_order=70,
    ),
]


def _matches_table_type(column: ColumnDef, table_type: TableType) -> bool:
    if table_type in column.table_types:
        return True
    return table_type == "list" and "media" in column.table_types


def _get_media_type_prefs(
    user: Any,
    media_type: str,
    table_type: TableType,
) -> tuple[list[str], list[str]]:
    prefs = getattr(user, "table_column_prefs", None) or {}
    raw = prefs.get(media_type, {})
    if not isinstance(raw, dict):
        return [], []

    # Support both flat and table-type-scoped shapes.
    media_prefs = raw if "order" in raw or "hidden" in raw else raw.get(table_type, {})

    raw_order = media_prefs.get("order", [])
    raw_hidden = media_prefs.get("hidden", [])

    order = [str(key) for key in raw_order if isinstance(key, str)]
    hidden = [str(key) for key in raw_hidden if isinstance(key, str)]
    return order, hidden


def _base_columns(
    media_type: str,
    current_sort: str,
    user: Any,
    table_type: TableType,
) -> list[ColumnDef]:
    columns = [
        column for column in MEDIA_COLUMNS if _matches_table_type(column, table_type)
    ]
    visible_columns = []
    for column in columns:
        if column.is_visible and not column.is_visible(media_type, current_sort, user):
            continue
        visible_columns.append(column)
    return sorted(visible_columns, key=lambda col: col.default_order)


def _split_fixed_and_flex(
    columns: list[ColumnDef],
) -> tuple[list[ColumnDef], list[ColumnDef]]:
    fixed_columns = [column for column in columns if not column.user_hideable]
    flex_columns = [column for column in columns if column.user_hideable]
    return fixed_columns, flex_columns


def _resolve_order_and_hidden(
    media_type: str,
    current_sort: str,
    user: Any,
    table_type: TableType,
) -> tuple[list[ColumnDef], set[str]]:
    base_columns = _base_columns(media_type, current_sort, user, table_type)
    fixed_columns, flex_columns = _split_fixed_and_flex(base_columns)
    flex_by_key = {column.key: column for column in flex_columns}

    saved_order, saved_hidden = _get_media_type_prefs(user, media_type, table_type)

    ordered_flex_keys: list[str] = []
    for key in saved_order:
        if key in flex_by_key and key not in ordered_flex_keys:
            ordered_flex_keys.append(key)
    for column in flex_columns:
        if column.key not in ordered_flex_keys:
            ordered_flex_keys.append(column.key)

    hidden_keys = {key for key in saved_hidden if key in flex_by_key}

    ordered_columns = fixed_columns + [flex_by_key[key] for key in ordered_flex_keys]
    return ordered_columns, hidden_keys


def resolve_columns(
    media_type: str,
    current_sort: str,
    user: Any,
    table_type: TableType,
) -> list[ColumnDef]:
    """Resolve visible columns in final left-to-right order."""
    ordered_columns, hidden_keys = _resolve_order_and_hidden(
        media_type,
        current_sort,
        user,
        table_type,
    )
    return [column for column in ordered_columns if column.key not in hidden_keys]


def resolve_column_config(
    media_type: str,
    current_sort: str,
    user: Any,
    table_type: TableType,
) -> list[dict[str, Any]]:
    """Return ordered, user-hideable columns for the table config dropdown."""
    ordered_columns, hidden_keys = _resolve_order_and_hidden(
        media_type,
        current_sort,
        user,
        table_type,
    )
    config = []
    for column in ordered_columns:
        if not column.user_hideable:
            continue
        config.append(
            {
                "key": column.key,
                "label": column.label,
                "visible": column.key not in hidden_keys,
            },
        )
    return config


def sanitize_column_prefs(
    media_type: str,
    current_sort: str,
    user: Any,
    table_type: TableType,
    order: list[str],
    hidden: list[str],
) -> tuple[list[str], list[str]]:
    """Sanitize user prefs against current flexible (hideable) columns only."""
    base_columns = _base_columns(media_type, current_sort, user, table_type)
    _, flex_columns = _split_fixed_and_flex(base_columns)
    flex_by_key = {column.key: column for column in flex_columns}

    clean_order: list[str] = []
    for key in order:
        if key in flex_by_key and key not in clean_order:
            clean_order.append(key)
    for column in flex_columns:
        if column.key not in clean_order:
            clean_order.append(column.key)

    clean_hidden: list[str] = []
    for key in hidden:
        if key in flex_by_key and key not in clean_hidden:
            clean_hidden.append(key)

    return clean_order, clean_hidden


def resolve_default_column_config(
    media_type: str,
    current_sort: str,
    table_type: TableType,
) -> list[dict[str, Any]]:
    """Return default user-hideable column order for reset actions."""
    base_columns = _base_columns(
        media_type,
        current_sort,
        user=None,
        table_type=table_type,
    )
    return [
        {
            "key": column.key,
            "label": column.label,
            "visible": True,
        }
        for column in base_columns
        if column.user_hideable
    ]
