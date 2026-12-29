"""Create and relink deliberately manual Artist -> Album -> Track music.

The manual entry form and the metadata editor both need the same rules: an
artist is required, an album is optional, a selected album must belong to the
selected artist, and a manual track under a shared provider album stays private
to its owner. Catalog rows are written in the same transaction as the Item and
Music rows so a failed submission never leaves an orphan artist or album.
"""

from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from app.models import (
    Album,
    Artist,
    Item,
    MediaTypes,
    Music,
    Sources,
    Track,
)
from app.models.music import visible_music_catalog


class ManualMusicError(ValueError):
    """A manual music relationship could not be saved."""

    def __init__(self, errors):
        """Store field errors keyed the way a form reports them."""
        self.errors = errors
        super().__init__("; ".join(str(value) for value in errors.values()))


def _clean_name(value):
    return (value or "").strip()


def _visible_artists(user):
    return visible_music_catalog(Artist.objects.all(), user)


def _visible_albums(user):
    return visible_music_catalog(Album.objects.all(), user)


def resolve_artist(user, *, artist=None, name=""):
    """Return the selected artist or create a private manual artist."""
    if artist is not None:
        if not _visible_artists(user).filter(pk=artist.pk).exists():
            raise ManualMusicError({"parent_artist": [gettext("Artist not found.")]})
        return artist

    name = _clean_name(name)
    if not name:
        raise ManualMusicError({"parent_artist": [gettext("Select or create an artist.")]})
    existing = Artist.objects.filter(
        owner=user,
        source=Sources.MANUAL.value,
        name__iexact=name,
    ).first()
    if existing is not None:
        return existing
    return Artist.objects.create(
        name=name,
        source=Sources.MANUAL.value,
        owner=user,
    )


def resolve_album(user, *, artist, album=None, title=""):
    """Return the selected album, create a manual album, or return None."""
    if album is not None:
        if not _visible_albums(user).filter(pk=album.pk).exists():
            raise ManualMusicError({"parent_album": [gettext("Album not found.")]})
        if album.artist_id and album.artist_id != artist.id:
            raise ManualMusicError(
                {"parent_album": [gettext("The album does not belong to that artist.")]},
            )
        return album

    title = _clean_name(title)
    if not title:
        return None
    existing = Album.objects.filter(
        owner=user,
        source=Sources.MANUAL.value,
        artist=artist,
        title__iexact=title,
    ).first()
    if existing is not None:
        return existing
    return Album.objects.create(
        title=title,
        artist=artist,
        source=Sources.MANUAL.value,
        owner=user,
    )


def _track_position_available(album, disc_number, track_number, *, exclude_id=None):
    if album is None or not track_number:
        return True
    rows = Track.objects.filter(
        album=album,
        disc_number=disc_number or 1,
        track_number=track_number,
    )
    if exclude_id is not None:
        rows = rows.exclude(pk=exclude_id)
    return not rows.exists()


def _create_manual_track(
    user,
    *,
    artist,
    album,
    title,
    track_number,
    disc_number,
):
    title = _clean_name(title)
    if not title:
        raise ManualMusicError({"title": [gettext("Title is required for this media type.")]})
    if not _track_position_available(album, disc_number, track_number):
        raise ManualMusicError(
            {
                "track_number": [
                    gettext("That track number already exists on this album."),
                ],
            },
        )
    try:
        return Track.objects.create(
            album=album,
            artist=artist,
            title=title,
            track_number=track_number,
            disc_number=disc_number or 1,
            source=Sources.MANUAL.value,
            owner=user,
        )
    except IntegrityError as error:
        raise ManualMusicError(
            {"track_number": [gettext("That track number already exists on this album.")]},
        ) from error


def save_manual_music(*, user, item_form, tracker_form, item=None):
    """Create the catalog rows, manual Item and tracked Music row atomically."""
    with transaction.atomic():
        data = item_form.cleaned_data
        artist = resolve_artist(
            user,
            artist=data.get("parent_artist"),
            name=data.get("new_artist_name"),
        )
        album = resolve_album(
            user,
            artist=artist,
            album=data.get("parent_album"),
            title=data.get("new_album_title"),
        )
        track = _create_manual_track(
            user,
            artist=artist,
            album=album,
            title=data.get("title"),
            track_number=data.get("track_number"),
            disc_number=data.get("disc_number"),
        )

        if item is None:
            item = item_form.save(commit=False)
        item.source = Sources.MANUAL.value
        item.media_id = item.media_id or Item.generate_manual_id()
        item.save()

        music = tracker_form.save(commit=False)
        music.user = user
        music.item = item
        music.artist = artist
        music.album = album
        music.track = track
        music.save()
        return item, music


def update_manual_music_relationships(
    *,
    user,
    music,
    artist_name="",
    album_title="",
    title="",
    track_number=None,
    disc_number=None,
):
    """Attach or reassign relationships on an existing manual Music row.

    The caller has already saved the Item's textual metadata. The Item, its
    media id, plays, ratings, notes and tags stay untouched; only the catalog
    links and a manual Track row change.
    """
    artist_name = _clean_name(artist_name)
    if not artist_name:
        raise ManualMusicError({"artist_name": [gettext("Artist is required.")]})

    # Keep an unchanged provider relationship. A renamed artist or album is an
    # explicit manual choice: reuse the viewer's own manual row of that name,
    # never silently attach the item to a different provider catalog row.
    artist = music.artist
    if artist is None or artist.name.casefold() != artist_name.casefold():
        artist = (
            Artist.objects.filter(
                owner=user,
                source=Sources.MANUAL.value,
                name__iexact=artist_name,
            )
            .order_by("id")
            .first()
        )
    if artist is None:
        artist = Artist.objects.create(
            name=artist_name,
            source=Sources.MANUAL.value,
            owner=user,
        )

    album_title = _clean_name(album_title)
    album = None
    if album_title:
        album = music.album
        if (
            album is None
            or album.artist_id not in (None, artist.id)
            or album.title.casefold() != album_title.casefold()
        ):
            album = (
                Album.objects.filter(
                    owner=user,
                    source=Sources.MANUAL.value,
                    artist=artist,
                    title__iexact=album_title,
                )
                .order_by("id")
                .first()
            )
        if album is None:
            album = Album.objects.create(
                title=album_title,
                artist=artist,
                source=Sources.MANUAL.value,
                owner=user,
            )

    track = music.track
    title = _clean_name(title) or (music.item.title if music.item else "")
    if track is not None and track.source != Sources.MANUAL.value:
        # Never mutate a shared provider track from a private manual item.
        track = None
    if (
        track is not None
        and track.source == Sources.MANUAL.value
        and track.owner_id not in (None, user.id)
    ):
        track = None
    if track is None:
        track = _create_manual_track(
            user,
            artist=artist,
            album=album,
            title=title,
            track_number=track_number,
            disc_number=disc_number,
        )
    else:
        if not _track_position_available(
            album,
            disc_number,
            track_number,
            exclude_id=track.id,
        ):
            raise ManualMusicError(
                {
                    "track_number": [
                        gettext("That track number already exists on this album."),
                    ],
                },
            )
        track.artist = artist
        track.album = album
        track.title = title
        track.track_number = track_number
        track.disc_number = disc_number or 1
        track.source = Sources.MANUAL.value
        track.owner = user
        track.save(
            update_fields=[
                "artist",
                "album",
                "title",
                "track_number",
                "disc_number",
                "source",
                "owner",
            ],
        )

    music.artist = artist
    music.album = album
    music.track = track
    music.save_without_historical_record(
        update_fields=["artist", "album", "track"],
    )
    return music


def manual_music_for_item(user, item):
    """Return a user's Music row backed by a manual Item, if one exists."""
    if item is None or item.media_type != MediaTypes.MUSIC.value:
        return None
    return (
        Music.objects.filter(user=user, item=item)
        .select_related("artist", "album", "track")
        .first()
    )


def music_relations_from_item(user, item):
    """Return the current artist/album/track names for a manual music item."""
    music = manual_music_for_item(user, item)
    if music is None:
        return {
            "artist": "",
            "album": "",
            "track_number": None,
            "disc_number": 1,
        }
    track = music.track
    artist = music.artist or (track.artist if track else None)
    album = music.album or (track.album if track else None)
    return {
        "artist": artist.name if artist else "",
        "album": album.title if album else "",
        "track_number": track.track_number if track else None,
        "disc_number": track.disc_number if track else 1,
    }


def attach_manual_music_from_metadata(
    *,
    user,
    music,
    title,
    artist_name,
    album_title,
    track_number,
    disc_number,
):
    """Transactional wrapper used by the metadata editor."""
    with transaction.atomic():
        update_manual_music_relationships(
            user=user,
            music=music,
            title=title,
            artist_name=artist_name,
            album_title=album_title,
            track_number=track_number,
            disc_number=disc_number,
        )

    def _invalidate():
        from app import history_cache, statistics_cache
        from app.cache_utils import clear_library_view_caches

        clear_library_view_caches(user.id)
        history_cache.invalidate_history_cache(user.id, force=True)
        statistics_cache.invalidate_statistics_cache(user.id)

    transaction.on_commit(_invalidate)
    return music
