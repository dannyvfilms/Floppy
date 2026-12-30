import re
from datetime import datetime

from django import template
from django.templatetags.static import static
from django.utils import formats, timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext, gettext_noop, ngettext, npgettext

from app.models import MediaTypes
from integrations.messages import translate_integration_message
from users import currency
from users.appearance import (
    BASIC_THEME_KEYS,
    THEME_PRESETS,
    custom_theme_css,
    resolved_detail_layouts,
)
from users.media_tags import MEDIA_TAG_KEYS, MEDIA_TAGS
from users.models import DateFormatChoices, TimeFormatChoices
from users.trakt_messages import translate_trakt_line

register = template.Library()


_IMPORT_MEDIA_LABELS = {
    "TV Show": (gettext_noop("TV Show"), gettext_noop("TV Shows")),
    "TV Season": (gettext_noop("TV Season"), gettext_noop("TV Seasons")),
    "Episode": (gettext_noop("Episode"), gettext_noop("Episodes")),
    "Movie": (gettext_noop("Movie"), gettext_noop("Movies")),
    "Book": (gettext_noop("Book"), gettext_noop("Books")),
    "Anime": (gettext_noop("Anime title"), gettext_noop("Anime titles")),
    "Manga": (gettext_noop("Manga title"), gettext_noop("Manga titles")),
    "Game": (gettext_noop("Game"), gettext_noop("Games")),
    "Comic": (gettext_noop("Comic"), gettext_noop("Comics")),
    "Comic Issue": (gettext_noop("Comic Issue"), gettext_noop("Comic Issues")),
    "Board Game": (gettext_noop("Board Game"), gettext_noop("Board Games")),
    "Music": (gettext_noop("Music item"), gettext_noop("Music items")),
    "Podcast": (gettext_noop("Podcast"), gettext_noop("Podcasts")),
    "list": (gettext_noop("list"), gettext_noop("lists")),
    "collection entry": (
        gettext_noop("collection entry"),
        gettext_noop("collection entries"),
    ),
    "collection entries": (
        gettext_noop("collection entry"),
        gettext_noop("collection entries"),
    ),
}


# Celery stores English messages. Translate them when the viewer opens
# Activity, without changing task results, provider data or tracebacks.
_IMPORT_NOTICES = (
    gettext_noop("%(count)s play(s) could not be matched automatically; resolve them on the Netflix review page."),
    gettext_noop("TMDB was unavailable for %(count)s play(s). Floppy will try them again on its own."),
    gettext_noop("%(count)s trailer(s) were skipped."),
    gettext_noop("%(count)s play(s) were left out because you skipped the same title before."),
    gettext_noop("%(count)s row(s) with an empty title were skipped."),
)


@register.filter
def translate_import_notice(value):
    """Render an import warning, retaining any unknown message verbatim."""
    if not isinstance(value, str) or not value:
        return value
    if trakt := translate_trakt_line(value):
        return trakt
    for message in _IMPORT_NOTICES:
        before, after = message.split("%(count)s")
        if value.startswith(before) and value.endswith(after):
            count = value[len(before):-len(after)]
            if count.isdecimal():
                return gettext(message) % {"count": count}
    if value.startswith("Could not read ") and value.endswith(" from Vestigo"):
        title = value.removeprefix("Could not read ").removesuffix(" from Vestigo")
        return gettext("Could not read %(title)s from Vestigo") % {"title": title}
    return translate_integration_message(value)


def _jellyfin_library_summary(value):
    """Render the library worker's stored progress, partial result or final counts."""
    if progress := re.fullmatch(r"Checked (\d+) movies so far; continuing\.", value):
        count = int(progress[1])
        return ngettext(
            "Checked %(count)s movie so far; continuing.",
            "Checked %(count)s movies so far; continuing.",
            count,
        ) % {"count": count}
    if stopped := re.fullmatch(
        r"Jellyfin stopped answering after (\d+) movies\. "
        r"What was already added is kept; run the import again\.", value,
    ):
        count = int(stopped[1])
        return ngettext(
            "Jellyfin stopped answering after %(count)s movie. What was already added is kept; run the import again.",
            "Jellyfin stopped answering after %(count)s movies. What was already added is kept; run the import again.",
            count,
        ) % {"count": count}
    summary = re.fullmatch(
        r"Checked (\d+) movies: (\d+) new in your collection, (\d+) updated\."
        r"(?: (\d+) had no TMDB, IMDb or TVDB match and were left out\.)?"
        r"(?: (\d+) could not be looked up; run the import again\.)?",
        value,
    )
    if not summary:
        return None
    checked, added, updated, unmatched, failed = summary.groups()
    lines = [ngettext(
        "Checked %(count)s movie: %(added)s new in your collection, %(updated)s updated.",
        "Checked %(count)s movies: %(added)s new in your collection, %(updated)s updated.",
        int(checked),
    ) % {"count": checked, "added": added, "updated": updated}]
    if unmatched:
        lines.append(ngettext(
            "%(count)s had no TMDB, IMDb or TVDB match and was left out.",
            "%(count)s had no TMDB, IMDb or TVDB match and were left out.",
            int(unmatched),
        ) % {"count": unmatched})
    if failed:
        lines.append(gettext("%(count)s could not be looked up; run the import again.") % {"count": failed})
    return " ".join(lines)


@register.filter
def translate_import_summary(value):
    """Localize legacy English import summaries stored by background tasks."""
    if not value:
        return value

    if isinstance(value, str) and "\n" in value:
        # Trakt appends a report to the normal result or returns a preview.
        first, *lines = value.split("\n")
        return "\n".join([translate_import_summary(first), *(translate_import_notice(line) for line in lines)])
    if isinstance(value, str) and (trakt := translate_trakt_line(value)):
        return trakt

    exact = {
        "No media was imported.": gettext("No media was imported."),
        "This task was cancelled before it finished.": gettext(
            "This task was cancelled before it finished."
        ),
        "Unexpected error occurred while processing the task.": gettext(
            "Unexpected error occurred while processing the task."
        ),
    }
    if value in exact:
        return exact[value]

    if (
        isinstance(value, str)
        and value.startswith(("Checked ", "Jellyfin stopped answering "))
        and (summary := _jellyfin_library_summary(value))
    ):
        return summary

    if listens := re.fullmatch(r"Processed (\d+) new ListenBrainz listen\(s\)\.", str(value)):
        count = int(listens[1])
        return ngettext(
            "Processed %(count)s new ListenBrainz listen.",
            "Processed %(count)s new ListenBrainz listens.",
            count,
        ) % {"count": count}

    removed = re.fullmatch(r"Removed (\d+) of (\d+) pending row\(s\)\.", str(value))
    if removed:
        return gettext("Removed %(removed)s of %(total)s pending row(s).") % {
            "removed": removed[1], "total": removed[2],
        }

    match = re.fullmatch(r"Imported (.+)\.", str(value))
    if not match:
        return translate_integration_message(value)

    raw_parts = re.split(r",\s*|\s+and\s+", match.group(1))
    translated = []
    total = 0
    for part in raw_parts:
        item = re.fullmatch(r"(\d+)\s+(.+)", part)
        if not item:
            translated.append(part)
            continue
        count = int(item.group(1))
        total += count
        english_label = item.group(2)
        labels = _IMPORT_MEDIA_LABELS.get(english_label)
        if labels is None:
            labels = _IMPORT_MEDIA_LABELS.get(english_label.removesuffix("s"))
        label = gettext(english_label)
        if labels:
            label = npgettext("import summary", labels[0], labels[1], count)
            if label in labels:
                label = gettext(labels[0 if count == 1 else 1])
        translated.append(f"{count} {label}")

    if len(translated) > 1:
        joined = gettext("%(head)s and %(tail)s") % {
            "head": ", ".join(translated[:-1]),
            "tail": translated[-1],
        }
    else:
        joined = translated[0]
    return ngettext(
        "Imported %(items)s.",
        "Imported %(items)s.",
        total,
    ) % {"items": joined}


@register.simple_tag
def explicit_theme_classes():
    """Return the authoritative set of classes replaced by the theme toggle."""
    return " ".join(theme for theme in THEME_PRESETS if theme != "system")


@register.filter
def is_basic_theme(theme):
    """Return whether the compact light/dark switcher may change this theme."""
    return theme in BASIC_THEME_KEYS


@register.filter
def get_attr(obj, attr):
    """Get attribute from object dynamically."""
    return getattr(obj, attr, None)


SOURCES_CONFIG = {
    "kitsu": {
        "name": "Kitsu",
        "logo": static("img/kitsu-logo.png"),
    },
    "trakt": {
        "name": "Trakt",
        "logo": static("img/trakt-logo.svg"),
    },
    "myanimelist": {
        "name": "MyAnimeList",
        "logo": static("img/mal-logo.ico"),
    },
    "anilist": {
        "name": "AniList",
        "logo": static("img/anilist-logo.svg"),
    },
    "mangabaka": {
        "name": "MangaBaka",
        "logo": static("img/mangabaka-logo.png"),
    },
    "simkl": {
        "name": "SIMKL",
        "logo": static("img/simkl-logo.png"),
    },
    # Source key stays "yamtrack": it is persisted on import records and the
    # CSV format is shared with upstream Yamtrack.
    "yamtrack": {
        "name": "Floppy",
        "logo": static("favicon/apple-touch-icon.png"),
    },
    # Display-only entry: same "yamtrack" import backend/CSV format as above,
    # shown as a separate source tile for users importing a Yamtrack export.
    "yamtrack_native": {
        "name": "Yamtrack",
        "logo": static("img/yamtrack-logo.png"),
    },
    "hltb": {
        "name": "HowLongToBeat",
        "logo": static("img/hltb-logo.png"),
    },
    "playnite": {
        "name": "Playnite",
        "logo": static("img/playnite-logo.svg"),
    },
    "grouvee": {
        "name": "Grouvee",
        "logo": static("img/grouvee_logo.png"),
    },
    "imdb": {
        "name": "IMDB",
        "logo": static("img/imdb-logo.png"),
    },
    "steam": {
        "name": "Steam",
        "logo": static("img/steam-logo.ico"),
    },
    "xbox": {
        "name": "Xbox",
        "logo": static("img/xbox-logo.svg"),
    },
    "psn": {
        "name": "PlayStation",
        "logo": static("img/playstation-logo.svg"),
    },
    "goodreads": {
        "name": "Goodreads",
        "logo": static("img/logo-goodreads.svg"),
    },
    "mdblist": {
        "name": "MDBList",
        "logo": static("img/mdblist-logo.png"),
    },
    "plex": {
        "name": "Plex",
        "logo": static("img/plex-logo.svg"),
    },
    "jellyfin": {
        "name": "Jellyfin",
        "logo": static("img/jellyfin-logo.svg"),
    },
    "jellyfin_library": {
        "name": gettext_noop("Jellyfin Library"),
        "logo": static("img/jellyfin-logo.svg"),
    },
    "emby": {
        "name": "Emby",
        "logo": static("img/emby-logo.png"),
    },
    "seerr": {
        "name": "Seerr",
        "logo": static("img/seerr-logo.svg"),
    },
    "audiobookshelf": {
        "name": "Audiobookshelf",
        "logo": static("img/audiobookshelf-logo.svg"),
    },
    "storyteller": {
        "name": "Storyteller",
        "logo": static("img/storyteller-logo.svg"),
    },
    "kavita": {
        "name": "Kavita",
        "logo": static("img/kavita-logo.svg"),
    },
    "bookorbit": {
        "name": "BookOrbit",
        "logo": static("img/bookorbit-logo.svg"),
    },
    "romm": {
        "name": "RomM",
        "logo": static("img/romm-logo.svg"),
    },
    "tubehaus": {
        "name": "TubeHaus",
        "logo": static("img/tubehaus-logo.svg"),
    },
    "vestigo": {
        "name": "Vestigo",
        "logo": static("img/vestigo-logo.svg"),
    },
    "komga": {
        "name": "Komga",
        "logo": static("img/komga-logo.svg"),
    },
    "koreader": {
        "name": "KOReader",
        "logo": static("img/koreader-logo.svg"),
    },
    "stremio": {
        "name": "Stremio",
        "logo": static("img/stremio-logo.svg"),
    },
    "pocketcasts": {
        "name": "Pocket Casts",
        "logo": static("img/pocketcasts-logo.svg"),
    },
    "gpodder": {
        "name": "GPodder",
        "logo": static("img/gpodder-logo.svg"),
    },
    "lastfm": {
        "name": "Last.fm",
        "logo": static("img/lastfm-logo.png"),
    },
    "tautulli": {
        "name": "Tautulli",
        "logo": static("img/tautulli-logo.svg"),
    },
    "gonic": {
        "name": "Gonic",
        "logo": static("img/gonic-logo.png"),
    },
    "navidrome": {
        "name": "Navidrome",
        "logo": static("img/navidrome-logo.png"),
    },
    "kodi": {
        "name": "Kodi",
        "logo": static("img/kodi-logo.png"),
    },
    "koito": {
        "name": "Koito",
        "logo": static("img/koito-logo.svg"),
    },
    "tmdb": {
        "name": "TMDB",
        "logo": static("img/tmdb-logo.png"),
    },
    "tvdb": {
        "name": "TheTVDB",
        "logo": static("img/tvdb-logo.png"),
    },
    "igdb": {
        "name": "IGDB",
        "logo": static("img/igdb-logo.png"),
    },
    "backloggd": {
        "name": "Backloggd",
        "logo": static("img/backloggd-logo.svg"),
    },
    "opencritic": {
        "name": "OpenCritic",
        "logo": static("img/opencritic-logo.svg"),
    },
    "hardcover": {
        "name": "Hardcover",
        "logo": static("img/hardcover-logo.png"),
    },
    "letterboxd": {
        "name": "Letterboxd",
        "logo": static("img/letterboxd-logo.png"),
    },
    "listenbrainz": {
        "name": "ListenBrainz",
        "logo": static("img/listenbrainz-logo.svg"),
    },
    "calibre": {
        "name": "Calibre",
        "logo": static("img/calibre-logo.png"),
    },
    "storygraph": {
        "name": "StoryGraph",
        "logo": static("img/storygraph-logo.png"),
    },
    "youtube": {
        "name": "YouTube",
        "logo": static("img/youtube-logo.svg"),
    },
    "tvtime": {
        "name": "TV Time",
        "logo": static("img/tvtime-logo.png"),
    },
    "wetrakr": {
        "name": "WeTrakr",
        "logo": static("img/wetrakr-logo.svg"),
    },
    "radarr": {
        "name": "Radarr",
        "logo": static("img/radarr-logo.svg"),
    },
    "sonarr": {
        "name": "Sonarr",
        "logo": static("img/sonarr-logo.svg"),
    },
    "mylar": {
        "name": "Mylar3",
        "logo": static("img/mylar-logo.png"),
    },
    "kapowarr": {
        "name": "Kapowarr",
        "logo": static("img/kapowarr-logo.png"),
    },
    "gcd": {
        "name": "Grand Comics Database",
        "logo": static("img/gcd-logo.png"),
    },
    "bgg": {
        "name": "BoardGameGeek",
        "logo": static("img/bgg-logo.png"),
    },
    "googlebooks": {
        "name": "Google Books",
        "logo": static("img/googlebooks-logo.png"),
    },
    "libretro": {
        "name": "Libretro",
        "logo": static("img/libretro-logo.png"),
    },
    "mangaupdates": {
        "name": "MangaUpdates",
        "logo": static("img/mangaupdates-logo.svg"),
    },
    "musicbrainz": {
        "name": "MusicBrainz",
        "logo": static("img/musicbrainz-logo.png"),
    },
    "netflix": {
        "name": "Netflix",
        "logo": static("img/netflix-logo.png"),
    },
    "nuvio": {
        "name": "Nuvio",
        "logo": static("img/nuvio-logo.png"),
    },
    "openlibrary": {
        "name": "Open Library",
        "logo": static("img/openlibrary-logo.png"),
    },
    "podcastindex": {
        "name": "Podcast Index",
        "logo": static("img/podcastindex-logo.png"),
    },
    "screenscraper": {
        "name": "ScreenScraper",
        "logo": static("img/screenscraper-logo.png"),
    },
    "steamgriddb": {
        "name": "SteamGridDB",
        "logo": static("img/steamgriddb-logo.png"),
    },
    "thegamesdb": {
        "name": "TheGamesDB",
        "logo": static("img/thegamesdb-logo.png"),
    },
    "tvmaze": {
        "name": "TVmaze",
        "logo": static("img/tvmaze-logo.png"),
    },
    "vndb": {
        "name": "Visual Novel Database",
        "logo": static("img/vndb-logo.png"),
    },
}


@register.filter
def source_name(slug):
    """Return a source's display name (e.g. "plex" -> "Plex") for plain-text use."""
    info = SOURCES_CONFIG.get(slug)
    return gettext(info["name"]) if info else slug


@register.simple_tag
def source_display(source_name, label=None, heading_level=4):
    """Render the shared source identity, with a label fallback for catalog entries."""
    info = SOURCES_CONFIG.get(source_name)
    name = label or (gettext(info["name"]) if info else source_name)
    heading = f"h{heading_level}" if heading_level in {2, 3, 4} else "span"
    if not info:
        return format_html('<{} class="font-medium min-w-0 break-words">{}</{}>', heading, name, heading)
    return format_html(
        '<div class="flex items-center min-w-0">'
        '<img alt="{}" class="w-6 h-6 mr-2 shrink-0" src="{}">'
        '<{} class="font-medium min-w-0 break-words">{}</{}></div>',
        name, info["logo"], heading, name, heading,
    )


@register.filter
def date_format_display(format_value):
    """Display the human-readable name for date format values."""
    format_display_map = {
        "system_default": "System default: Aug 12, 2025 / 12 Aug 2025",
        "iso_8601": "ISO 8601: 2025-08-12",
        "month_d_yyyy": "Month D, YYYY: Aug 12, 2025",
        "d_mon_yyyy": "D Mon YYYY: 12 Aug 2025",
        "m_d_yyyy": "M/D/YYYY: 08/12/2025",
        "d_m_yyyy": "D/M/YYYY: 12/08/2025",
        "dd_mm_yyyy": "DD.MM.YYYY: 12.08.2025",
        "yyyy_mm_dd": "YYYY/MM/DD: 2025/08/12",
    }
    return format_display_map.get(format_value, format_value)


@register.filter
def theme_display(theme_value):
    """Display the human-readable name for theme values."""
    preset = THEME_PRESETS.get(theme_value)
    return preset["label"] if preset else theme_value


@register.simple_tag
def custom_theme_style(user):
    """Return validated inline theme tokens for the custom preset."""
    if not getattr(user, "is_authenticated", False) or user.theme != "custom":
        return ""
    return custom_theme_css(user.custom_theme)


@register.simple_tag
def detail_has_sidebar(user, media_type, genres):
    """Say whether a detail page draws the information column.

    An episode's column holds only Genres, so it is left out without any to show.
    """
    if media_type != MediaTypes.EPISODE.value:
        return True
    layouts = resolved_detail_layouts(
        getattr(user, "detail_page_layouts", {}) if user.is_authenticated else {}
    )
    return bool(genres) and "genres" in layouts["episode"]["sidebar"]


@register.simple_tag
def detail_section_attrs(user, family, zone, section, visibility_only=False):
    """Return safe server-rendered visibility and order attributes."""
    layouts = resolved_detail_layouts(
        getattr(user, "detail_page_layouts", {}) if user.is_authenticated else {}
    )
    section_order = layouts.get(family, {}).get(zone, [])
    if zone == "sidebar" and section == "personal_media":
        if visibility_only:
            return format_html('data-detail-section="{}"', section)
        # The sidebar includes personal media immediately after Details in DOM order.
        order = section_order.index("details") if "details" in section_order else -1
        return format_html('data-detail-section="{}" style="order: {}"', section, order)
    if section not in section_order:
        return format_html('data-detail-section="{}" hidden', section)
    if visibility_only:
        return format_html('data-detail-section="{}"', section)
    return format_html(
        'data-detail-section="{}" style="order: {}"',
        section,
        section_order.index(section),
    )


@register.simple_tag
def detail_layout_family(media_type, music_detail_kind=""):
    """Map generic media types to their shared detail layout family."""
    if music_detail_kind == "album":
        return "music_album"
    if media_type in {"tv", "anime", "season"}:
        return "series"
    if media_type in {"game", "boardgame"}:
        return "game"
    if media_type == "comic":
        return "comic"
    if media_type == "comicissue":
        return "comic_issue"
    if media_type == "podcast":
        return "podcast"
    if media_type == "episode":
        return "episode"
    return "media"


@register.filter
def time_format_display(format_value):
    """Display the human-readable name for time format values."""
    format_display_map = {
        "system_default": "System default: 6:45 PM / 18:45",
        "h_mm_ampm": "12-hour (h:mm AM/PM): 6:45 PM",
        "hh_mm_ampm": "12-hour, leading zero (hh:mm AM/PM): 06:45 PM",
        "hh_mm": "24-hour (HH:mm): 18:45",
        "hh_mm_ss": "24-hour with seconds (HH:mm:ss): 18:45:00",
    }
    return format_display_map.get(format_value, format_value)


@register.filter
def user_uses_12_hour_format(user):
    """Return whether the user's time format preference is 12-hour."""
    preference = getattr(user, "time_format", None)
    if preference == TimeFormatChoices.SYSTEM_DEFAULT:
        # Match user_time_format in the active language. H and G are Django's
        # 24-hour directives, while P (the English default) uses a 12-hour clock.
        pattern = formats.get_format("TIME_FORMAT")
        return "H" not in pattern and "G" not in pattern
    return preference in (
        TimeFormatChoices.H_MM_AMPM,
        TimeFormatChoices.HH_MM_AMPM,
    )


@register.filter
def user_date_format(date, user):
    """Use the preferred date layout with month names in the active UI language."""
    if not date or not user:
        return ""

    try:
        # Simplified version - just handle the basic case
        if isinstance(date, str):
            try:
                # Try to parse the date string
                date_obj = datetime.strptime(date, "%Y-%m-%d")  # noqa: DTZ007  # date-only value; no timezone applies
                date = timezone.make_aware(date_obj, timezone.get_current_timezone())
            except (ValueError, TypeError):
                # If parsing fails, return the original string
                return date

        # Ensure we have a datetime object
        if not hasattr(date, "month"):
            return str(date)

        local_dt = timezone.localtime(date)

        # Simple formatting based on user preference
        if user.date_format == DateFormatChoices.ISO_8601:
            return local_dt.strftime("%Y-%m-%d")
        if user.date_format == DateFormatChoices.MONTH_D_YYYY:
            return formats.date_format(local_dt, "M d, Y")
        if user.date_format == DateFormatChoices.D_MON_YYYY:
            return formats.date_format(local_dt, "d M Y")
        if user.date_format == DateFormatChoices.M_D_YYYY:
            return f"{local_dt.month}/{local_dt.day}/{local_dt.year}"
        if user.date_format == DateFormatChoices.D_M_YYYY:
            return f"{local_dt.day}/{local_dt.month}/{local_dt.year}"
        if user.date_format == DateFormatChoices.DD_MM_YYYY:
            return local_dt.strftime("%d.%m.%Y")
        if user.date_format == DateFormatChoices.YYYY_MM_DD:
            return f"{local_dt.year}/{local_dt.month:02d}/{local_dt.day:02d}"
        if user.date_format == DateFormatChoices.LONG_EU:
            return formats.date_format(local_dt, "j M, Y")
        # Default to system format
        return formats.date_format(local_dt, "DATE_FORMAT")

    except (ValueError, TypeError, AttributeError, OverflowError):
        # Fallback to default format if there's an error
        try:
            return formats.date_format(date, "DATE_FORMAT")
        except (ValueError, TypeError, AttributeError, OverflowError):
            # If all else fails, return the original value as a string
            return str(date)


@register.filter
def user_time_format(datetime_obj, user):
    """Format a time according to user's time format preference."""
    if not datetime_obj or not user:
        return ""

    try:
        # Parse string dates if needed
        datetime_obj = _parse_datetime_string(datetime_obj)

        # Ensure we have a datetime object
        if not hasattr(datetime_obj, "hour"):
            return str(datetime_obj)

        local_dt = timezone.localtime(datetime_obj)
        return _format_time_by_preference(local_dt, user, formats)

    except (ValueError, TypeError, AttributeError, OverflowError):
        # Fallback to default format if there's an error
        try:
            return formats.date_format(datetime_obj, "TIME_FORMAT")
        except (ValueError, TypeError, AttributeError, OverflowError):
            # If all else fails, return the original value as a string
            return str(datetime_obj)


def _parse_datetime_string(datetime_obj):
    """Parse string dates into datetime objects."""
    if isinstance(datetime_obj, str):
        try:
            # Try to parse common datetime formats
            for fmt in [
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%d %H:%M",
                "%H:%M:%S",
                "%H:%M",
            ]:
                try:
                    return datetime.strptime(datetime_obj, fmt)  # noqa: DTZ007  # date-only value; no timezone applies
                except ValueError:
                    continue
            # If we can't parse the string, return it as-is
        except (ValueError, TypeError):
            # If parsing fails, return the original string
            return datetime_obj
        else:
            return datetime_obj
    return datetime_obj


def _format_time_by_preference(local_dt, user, formats):
    """Format time according to user preference."""
    if user.time_format == TimeFormatChoices.SYSTEM_DEFAULT:
        return formats.date_format(local_dt, "TIME_FORMAT")
    if user.time_format == TimeFormatChoices.H_MM_AMPM:
        # Use %I and manually remove leading zero for cross-platform compatibility
        hour = str(local_dt.hour % 12 or 12)  # Convert 0 to 12 for 12-hour format
        return f"{hour}:{local_dt.strftime('%M %p')}"
    if user.time_format == TimeFormatChoices.HH_MM_AMPM:
        return local_dt.strftime("%I:%M %p")
    if user.time_format == TimeFormatChoices.HH_MM:
        return local_dt.strftime("%H:%M")
    if user.time_format == TimeFormatChoices.HH_MM_SS:
        return local_dt.strftime("%H:%M:%S")
    return formats.date_format(local_dt, "TIME_FORMAT")


@register.filter
def user_datetime_format(datetime_obj, user):
    """Format a datetime according to user's date and time format preferences."""
    if not datetime_obj or not user:
        return ""

    try:
        # Parse string dates if needed
        datetime_obj = _parse_datetime_string(datetime_obj)

        # Ensure we have a datetime object
        if not hasattr(datetime_obj, "month") or not hasattr(datetime_obj, "hour"):
            return str(datetime_obj)

        date_part = user_date_format(datetime_obj, user)
        time_part = user_time_format(datetime_obj, user)
    except (ValueError, TypeError, AttributeError, OverflowError):
        # Fallback to default format if there's an error
        try:
            return formats.date_format(datetime_obj, "DATETIME_FORMAT")
        except (ValueError, TypeError, AttributeError, OverflowError):
            # If all else fails, return the original value as a string
            return str(datetime_obj)
    else:
        return f"{date_part} {time_part}"


@register.simple_tag(takes_context=True)
def user_price(context, amount):
    """Format a collection price in the user's currency (#1100)."""
    code = currency.resolve_currency(context.get("user"), context.get("request"))
    return currency.format_price(amount, code)


@register.simple_tag
def media_tag_choices(keys=""):
    """Return the media type filter options, limited to ``keys`` when given.

    ``keys`` is a space-separated list so a page can offer only the groups it
    has cards for. The options keep the canonical order from MEDIA_TAGS.
    """
    wanted = set(keys.split()) if keys else None
    return [
        {"key": key, "label": gettext(label)}
        for key, label in MEDIA_TAGS
        if wanted is None or key in wanted
    ]


@register.filter
def media_tag_list(tags):
    """Render media tag keys as a JS array literal that is safe in an attribute.

    Single quotes keep it valid inside a double-quoted Alpine expression, and
    unknown keys are dropped so nothing user-controlled can reach the page.
    """
    keys = [tag for tag in tags or [] if tag in MEDIA_TAG_KEYS]
    return mark_safe("[" + ", ".join(f"'{key}'" for key in keys) + "]")  # noqa: S308
