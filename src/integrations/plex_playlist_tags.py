"""Preview which of a user's music tracks are in their Plex audio playlists.

Step one of tagging tracks from playlists (issue 2761). Everything here only
reads: nothing is written to Floppy or to Plex.

A Plex track is matched to the user's own music by the first rule that finds
something:

1. MusicBrainz id, when Plex sends one.
2. Plex's own id, but only when the title agrees too: rating keys are only
   unique within one server.
3. Title and artist, ignoring case and extra spaces. When that finds different
   recordings the album title decides, and if it cannot, nothing matches.
"""

import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

from django.utils.translation import gettext as _

from app.models import CollectionEntry, Music
from integrations import plex as plex_api

# A preview reads inside one web request, so it is bounded.
MAX_PLAYLISTS = 25
MAX_TRACKS = 5000

VARIOUS_ARTISTS = "various artists"


class PlaylistTagsError(Exception):
    """The preview cannot be prepared as requested."""


@dataclass(frozen=True)
class LibraryTrack:
    """One of the user's music items, as the matcher sees it."""

    item_id: int
    title: str
    artist: str
    album: str
    media_id: str
    recording_id: str


@dataclass
class PlaylistPreview:
    """How one playlist lines up with the user's music."""

    title: str
    total: int = 0
    #: (Plex title, the Floppy tracks it would tag)
    matched: list[tuple[str, list[LibraryTrack]]] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    unclear: list[str] = field(default_factory=list)


def _normalize(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).casefold()


class LibraryIndex:
    """The user's music, looked up by each matching rule."""

    def __init__(self, user):
        """Load the user's tracks once for the whole preview."""
        rows = Music.objects.filter(user=user).values_list(
            "item_id",
            "item__title",
            "item__media_id",
            "artist__name",
            "album__title",
            "track__musicbrainz_recording_id",
        )
        self.by_id = defaultdict(dict)
        self.by_plex_id = defaultdict(dict)
        self.by_name = defaultdict(dict)
        tracks = {}
        # A track has one row per play; one entry per item is enough.
        for item_id, title, media_id, artist, album, recording_id in rows.iterator():
            track = LibraryTrack(
                item_id=item_id,
                title=title or "",
                artist=artist or "",
                album=album or "",
                media_id=str(media_id or ""),
                recording_id=str(recording_id or ""),
            )
            tracks[item_id] = track
            for identifier in (track.media_id, track.recording_id):
                if identifier:
                    self.by_id[identifier.lower()][item_id] = track
            if track.media_id.isdigit():
                self.by_plex_id[track.media_id][item_id] = track
            self.by_name[(_normalize(title), _normalize(artist))][item_id] = track

        cached = CollectionEntry.objects.filter(
            user=user,
            item_id__in=Music.objects.filter(user=user).values("item_id"),
        ).exclude(plex_rating_key__isnull=True).values_list("item_id", "plex_rating_key")
        for item_id, rating_key in cached:
            if rating_key and item_id in tracks:
                self.by_plex_id[str(rating_key)][item_id] = tracks[item_id]

    def match(self, entry):
        """Return (tracks, unclear) for one Plex playlist entry."""
        for identifier in _musicbrainz_ids(entry):
            if identifier in self.by_id:
                return list(self.by_id[identifier].values()), False

        title = _normalize(entry.get("title"))
        same_id = [
            track
            for track in self.by_plex_id.get(str(entry.get("ratingKey")), {}).values()
            if _normalize(track.title) == title
        ]
        if same_id:
            return same_id, False
        return self._match_by_name(entry, title)

    def _match_by_name(self, entry, title):
        album = _normalize(entry.get("parentTitle"))
        # originalTitle is the track's own artist; grandparentTitle is the
        # album's, which on a soundtrack is often "Various Artists".
        for artist in (entry.get("originalTitle"), entry.get("grandparentTitle")):
            name = _normalize(artist)
            if not title or not name:
                continue
            candidates = list(self.by_name.get((title, name), {}).values())
            same_album = [t for t in candidates if _normalize(t.album) == album]
            if name == VARIOUS_ARTISTS:
                # Not an artist: only the album says it is the same song.
                candidates = same_album
            if not candidates:
                continue
            if len({t.recording_id for t in candidates if t.recording_id}) <= 1:
                return candidates, False
            if len({t.recording_id for t in same_album if t.recording_id}) == 1:
                return same_album, False
            return [], True
        return [], False


def _musicbrainz_ids(entry):
    guids = entry.get("Guid") or []
    for guid in guids:
        value = str(guid.get("id") or "").lower()
        if value.startswith("mbid://"):
            yield value.removeprefix("mbid://")


def list_servers(account):
    """Return the saved servers that have a music library."""
    servers = {}
    for section in account.sections or []:
        if section.get("type") == "artist" and section.get("machine_identifier"):
            servers.setdefault(
                section["machine_identifier"],
                section.get("server_name") or section["machine_identifier"],
            )
    return [{"value": key, "label": name} for key, name in servers.items()]


def _connection(account, machine_identifier):
    uri, token = plex_api.connection_for_machine(
        account.sections, machine_identifier, account.plex_token
    )
    if not uri:
        raise PlaylistTagsError(_("Refresh your Plex libraries in Floppy first"))
    return uri, token


def list_playlists(account, machine_identifier):
    """Return the server's audio playlists."""
    uri, token = _connection(account, machine_identifier)
    return [
        {
            "id": str(playlist.get("ratingKey")),
            "title": str(playlist.get("title") or ""),
            "count": int(playlist.get("leafCount") or 0),
        }
        for playlist in plex_api.fetch_audio_playlists(token, uri)
    ]


def build_preview(user, account, machine_identifier, playlist_ids):
    """Match each chosen playlist against the user's music. Writes nothing."""
    if not playlist_ids:
        raise PlaylistTagsError(_("Tick at least one playlist."))
    if len(playlist_ids) > MAX_PLAYLISTS:
        raise PlaylistTagsError(
            _("Choose up to %(count)s playlists at a time.") % {"count": MAX_PLAYLISTS}
        )

    # Only playlists the server lists are read, whatever ids were posted.
    playlists = {row["id"]: row for row in list_playlists(account, machine_identifier)}
    chosen = [playlists[key] for key in playlist_ids if key in playlists]
    if len(chosen) != len(playlist_ids):
        raise PlaylistTagsError(_("A playlist is gone. Load playlists again."))
    if sum(row["count"] for row in chosen) > MAX_TRACKS:
        raise PlaylistTagsError(
            _("Too many songs at once. Choose fewer playlists.")
        )

    uri, token = _connection(account, machine_identifier)
    library = LibraryIndex(user)
    previews = []
    for playlist in chosen:
        preview = PlaylistPreview(title=playlist["title"])
        for entry in plex_api.fetch_playlist_tracks(token, uri, playlist["id"]):
            preview.total += 1
            label = " · ".join(
                str(part)
                for part in (
                    entry.get("title"),
                    entry.get("originalTitle") or entry.get("grandparentTitle"),
                )
                if part
            )
            tracks, unclear = library.match(entry)
            if tracks:
                preview.matched.append((label, tracks))
            elif unclear:
                preview.unclear.append(label)
            else:
                preview.unmatched.append(label)
        previews.append(preview)
    return previews
