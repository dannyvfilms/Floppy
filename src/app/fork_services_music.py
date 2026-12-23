# FORK: shared music domain logic used by the web music views and the REST
# API — song play recording (extracted from music_album_views.song_save) and
# MusicBrainz artist creation (extracted from music_views.create_artist_from_search).
import logging

from django.conf import settings
from django.utils import timezone

from app.models import Artist, Item, MediaTypes, Music, Sources, Status

logger = logging.getLogger(__name__)


def record_song_play(user, album, track=None, recording_id=None, end_date=None):
    """Record a listen for a song, with or without an album.

    One Music row exists per (user, track); a listen updates end_date (each
    save adds a history record), and the first listen creates the row
    Completed. A provider-backed track's backing Item is keyed on the
    MusicBrainz recording id. A deliberately manual track keeps its own manual
    Item and media id; it is never given a synthetic MusicBrainz identity.
    """
    completed_at = end_date if end_date is not None else timezone.now()
    if track is not None:
        existing_music = Music.objects.filter(user=user, track=track).first()
    else:
        existing_music = Music.objects.filter(
            user=user,
            album=album,
            track__isnull=True,
        ).first()

    runtime_minutes = None
    if track and track.duration_ms:
        runtime_minutes = track.duration_ms // 60000  # Convert ms to minutes

    if existing_music:
        existing_music.end_date = completed_at
        existing_music.status = Status.COMPLETED.value
        existing_music.save()

        if (
            runtime_minutes
            and existing_music.item
            and not existing_music.item.runtime_minutes
        ):
            existing_music.item.runtime_minutes = runtime_minutes
            existing_music.item.save(update_fields=["runtime_minutes"])
        return existing_music

    artist = (track.artist if track else None) or (
        album.artist if album else None
    )
    image = (album.image if album else "") or (
        artist.image if artist else ""
    ) or settings.IMG_NONE
    item_defaults = {
        "title": track.title if track else "Unknown Track",
        "image": image,
    }
    if runtime_minutes:
        item_defaults["runtime_minutes"] = runtime_minutes

    manual_track = bool(track and track.source == Sources.MANUAL.value)
    if manual_track:
        media_id = Item.generate_manual_id()
        source = Sources.MANUAL.value
    else:
        media_id = recording_id or f"track_{track.id if track else ''}"
        source = Sources.MUSICBRAINZ.value
    item, created = Item.objects.get_or_create(
        media_id=media_id,
        source=source,
        media_type=MediaTypes.MUSIC.value,
        defaults=item_defaults,
    )
    if not created and not item.runtime_minutes and runtime_minutes:
        item.runtime_minutes = runtime_minutes
        item.save(update_fields=["runtime_minutes"])

    return Music.objects.create(
        item=item,
        user=user,
        artist=artist,
        album=album,
        track=track,
        status=Status.COMPLETED.value,
        end_date=completed_at,
    )


def music_entry_for_track(user, track):
    """Return this user's Music row for a catalog track, or None."""
    by_track_id = {}
    entries = Music.objects.filter(
        user=user,
        track=track,
    ).select_related("item", "track")
    if not entries.exists() and track.album_id:
        entries = Music.objects.filter(
            user=user,
            album=track.album,
        ).select_related("item", "track")
    for music in entries:
        if music.track_id:
            by_track_id[music.track_id] = music
        if music.item and music.item.media_id:
            by_track_id[f"recording_{music.item.media_id}"] = music

    music = by_track_id.get(track.id)
    if not music and track.musicbrainz_recording_id:
        music = by_track_id.get(f"recording_{track.musicbrainz_recording_id}")
    return music


def set_track_notes(user, track, notes):
    """Save private track notes without recording a listen.

    Mirrors music_views.music_track_notes: a note edit never creates a
    history record, and a blank note leaves an untracked track untouched.
    """
    notes = notes or ""
    music = music_entry_for_track(user, track)
    if music is None and not notes:
        return None
    if music is None:
        artist = track.artist or (track.album.artist if track.album else None)
        image = (track.album.image if track.album else "") or (
            artist.image if artist else ""
        ) or settings.IMG_NONE
        manual_track = track.source == Sources.MANUAL.value
        music = Music(
            user=user,
            album=track.album,
            artist=artist,
            track=track,
            status=Status.PLANNING.value,
        )
        music.item, _ = Item.objects.get_or_create(
            source=Sources.MANUAL.value
            if manual_track
            else Sources.MUSICBRAINZ.value,
            media_type=MediaTypes.MUSIC.value,
            media_id=(
                Item.generate_manual_id()
                if manual_track
                else track.musicbrainz_recording_id or f"track_{track.id}"
            ),
            defaults={"title": track.title, "image": image},
        )
    music.notes = notes
    music.save_without_historical_record(
        update_fields=["notes"] if music.pk else None,
    )
    return music


def get_or_create_artist_from_musicbrainz(musicbrainz_artist_id):
    """Return the Artist for a MusicBrainz id, creating and syncing if new.

    Mirrors the web create_artist_from_search: a newly created artist gets
    an immediate discography sync.
    """
    from app.providers import musicbrainz
    from app.services.music import sync_artist_discography

    artist = Artist.objects.filter(musicbrainz_id=musicbrainz_artist_id).first()
    if artist:
        return artist

    artist_data = musicbrainz.get_artist(musicbrainz_artist_id)
    artist = Artist.objects.create(
        name=artist_data.get("name", "Unknown Artist"),
        sort_name=artist_data.get("sort_name", ""),
        musicbrainz_id=musicbrainz_artist_id,
        country=artist_data.get("country", "") or "",
        genres=[g.get("name") for g in artist_data.get("genres", []) if g.get("name")]
        if artist_data.get("genres")
        else [],
    )
    logger.info("Created artist %s from MusicBrainz", artist.name)
    sync_artist_discography(artist)
    return artist
