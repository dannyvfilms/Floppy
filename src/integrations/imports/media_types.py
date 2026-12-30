"""Which media types one import brings in, when the user picks only some (#1636).

A selection is stored as the chosen types only, so an import or schedule with no
selection behaves as it always did and picks up types added later.
"""

import contextlib
from contextvars import ContextVar

from django.utils.translation import gettext as _

from app.models import MediaTypes
from app.templatetags.app_tags import media_type_readable_plural

_TV = MediaTypes.TV.value
_MOVIE = MediaTypes.MOVIE.value
_ANIME = MediaTypes.ANIME.value
_MANGA = MediaTypes.MANGA.value
_BOOK = MediaTypes.BOOK.value
_MUSIC = MediaTypes.MUSIC.value
_COMIC = MediaTypes.COMIC.value
_PODCAST = MediaTypes.PODCAST.value

# Keyed by importer module name. Only sources that bring in two or more types.
SOURCE_MEDIA_TYPES = {
    "anilist": (_ANIME, _MANGA),
    "kitsu": (_ANIME, _MANGA),
    "mal": (_ANIME, _MANGA),
    "simkl": (_TV, _MOVIE, _ANIME),
    "trakt": (_TV, _MOVIE),
    "trakt_export": (_TV, _MOVIE),
    "mdblist": (_TV, _MOVIE),
    "imdb": (_TV, _MOVIE),
    "plex": (_TV, _MOVIE, _MUSIC, _BOOK),
    "netflix": (_TV, _MOVIE),
    "wetrakr": (_TV, _MOVIE),
    "trakt_collection": (_TV, _MOVIE),
    "tautulli": (_TV, _MOVIE),
    "jellyfin_playback_reporting": (_TV, _MOVIE),
    "stremio": (_TV, _MOVIE, _ANIME),
    "audiobookshelf": (_BOOK, _PODCAST),
    "kavita": (_MANGA, _COMIC, _BOOK),
    "komga": (_MANGA, _COMIC, _BOOK),
    "bookorbit": (_BOOK, _COMIC),
    "yamtrack": tuple(
        value for value in MediaTypes.values
        if value not in {
            MediaTypes.SEASON.value, MediaTypes.EPISODE.value, MediaTypes.COMIC_ISSUE.value,
        }
    ),
}

# Connected accounts sync on their own, so their choice is saved on the user.
CONNECTED_SOURCES = frozenset({
    "audiobookshelf", "bookorbit", "jellyfin_playback_reporting", "kavita", "komga",
    "stremio", "tautulli", "wetrakr",
})

# Child rows follow the type the user picks.
_PARENT = {MediaTypes.SEASON.value: _TV, MediaTypes.EPISODE.value: _TV, MediaTypes.COMIC_ISSUE.value: _COMIC}

_excluded: ContextVar[frozenset] = ContextVar("import_excluded_media_types", default=frozenset())


def clean(source, chosen):
    """Return the chosen types to persist, or None when that means everything."""
    offered = SOURCE_MEDIA_TYPES.get(source, ())
    picked = [value for value in offered if value in set(chosen or ())]
    if not picked or len(picked) == len(offered):
        return None
    return picked


def saved(user, source):
    """Return the choice saved for a connected account, or None for everything."""
    return (user.import_media_types or {}).get(source)


def remember(user, source, chosen):
    """Save a connected account's choice. Nothing posted leaves it as it was."""
    if source not in CONNECTED_SOURCES or not chosen:
        return
    choices = dict(user.import_media_types or {})
    picked = clean(source, chosen)
    if picked:
        choices[source] = picked
    else:
        choices.pop(source, None)
    if choices != user.import_media_types:
        user.import_media_types = choices
        user.save(update_fields=["import_media_types"])


def field(source, chosen=None):
    """Describe the Media types control for a source's import card, if it has one."""
    offered = SOURCE_MEDIA_TYPES.get(source)
    if not offered:
        return None
    return {
        "name": "media_types", "type": "media_types", "label": _("Media types"), "allLabel": _("All"),
        "options": [{"value": value, "label": str(media_type_readable_plural(value))} for value in offered],
        "value": clean(source, chosen) or list(offered),
    }


@contextlib.contextmanager
def scope(source, chosen):
    """Leave out the types this source offers that were not chosen.

    A type the source does not offer a switch for is never dropped, so anime
    that Trakt routes to its own tracker still imports with TV.
    """
    picked = clean(source, chosen)
    excluded = frozenset(SOURCE_MEDIA_TYPES[source]) - set(picked) if picked else frozenset()
    token = _excluded.set(excluded)
    try:
        yield
    finally:
        _excluded.reset(token)


def selected(media_type):
    """Whether the running import brings in this media type."""
    return _PARENT.get(media_type, media_type) not in _excluded.get()
