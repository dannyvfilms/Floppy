"""stats_time.py — Time calculation pipeline for the statistics layer.

Per-entry time helpers used by the day builder, History and talent totals:
game time in a date range, episode and music runtimes, and item metadata.
"""

import logging
from datetime import datetime, timedelta

from django.utils import timezone

from app import providers
from app.models import Track
from app.play_duration import elapsed_minutes

logger = logging.getLogger(__name__)

# Sentinel value on Item.runtime_minutes meaning "aired but runtime unknown"
# (see app.models.episode_runtimes.EXCLUDED_RUNTIME_SENTINELS; the sibling
# 999999 "runtime completely unknown" sentinel is not compared in this file).
RUNTIME_UNKNOWN_AIRED = 999998


# ---------------------------------------------------------------------------
# Game time
# ---------------------------------------------------------------------------


def _calculate_game_time_in_range(media, start_date, end_date):
    """Return game minutes to count within the requested date range."""
    game_total_minutes = getattr(media, "progress", 0) or 0
    if game_total_minutes <= 0:
        if start_date and end_date:
            first = start_date.date() if isinstance(start_date, datetime) else start_date
            last = end_date.date() if isinstance(end_date, datetime) else end_date
            tz = timezone.get_current_timezone()
            range_start = timezone.make_aware(datetime.combine(first, datetime.min.time()), tz)
            range_end = timezone.make_aware(
                datetime.combine(last + timedelta(days=1), datetime.min.time()), tz
            )
            return elapsed_minutes(media.start_date, media.end_date,
                                   range_start=range_start, range_end=range_end)
        if not start_date and not end_date:
            return elapsed_minutes(media.start_date, media.end_date)
        return 0

    game_start_date = media.start_date.date() if media.start_date else None
    game_end_date = media.end_date.date() if media.end_date else None

    if game_start_date and game_end_date:
        game_total_days = (game_end_date - game_start_date).days + 1
        if game_total_days <= 0:
            game_total_days = 1

        if start_date and end_date:
            filter_start = (
                start_date.date() if hasattr(start_date, "date") else start_date
            )
            filter_end = end_date.date() if hasattr(end_date, "date") else end_date

            intersection_start = max(game_start_date, filter_start)
            intersection_end = min(game_end_date, filter_end)

            if intersection_start <= intersection_end:
                intersection_days = (intersection_end - intersection_start).days + 1
                if intersection_days > 0:
                    minutes_per_day = game_total_minutes / game_total_days
                    return minutes_per_day * intersection_days
            return 0

        return game_total_minutes

    if not start_date and not end_date:
        return game_total_minutes

    return 0


# ---------------------------------------------------------------------------
# Season / episode helpers
# ---------------------------------------------------------------------------


def _calculate_episode_time_from_cache(episode, logger):
    """Calculate episode time from cached runtime data."""
    runtime_minutes = getattr(getattr(episode, "item", None), "runtime_minutes", None)
    if not runtime_minutes:
        logger.warning(
            "Runtime data missing for episode %s, skipping",
            episode.item.episode_number if episode.item else "unknown",
        )
        return 0  # Skip this episode instead of failing

    if runtime_minutes >= RUNTIME_UNKNOWN_AIRED:
        logger.warning(
            "Runtime placeholder %s for episode %s, skipping",
            runtime_minutes,
            episode.item.episode_number if episode.item else "unknown",
        )
        return 0  # Skip this episode instead of failing

    return runtime_minutes


# ---------------------------------------------------------------------------
# TV / anime time
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Movie / generic media time
# ---------------------------------------------------------------------------


def _get_media_metadata_for_statistics(media):
    """Get media metadata for statistics calculations."""
    # Use the same approach as media details page to get metadata
    try:
        normalized_type = media.item.media_type.lower()
        return providers.services.get_media_metadata(
            normalized_type,
            media.item.media_id,
            media.item.source,
        )
    except Exception as e:
        msg = f"Failed to get metadata for {media.item.title}: {e}"
        raise ValueError(msg) from e


# ---------------------------------------------------------------------------
# Music time
# ---------------------------------------------------------------------------


def _get_music_runtime_minutes(music_entry, track_duration_cache=None):
    """Get runtime in minutes from a Music entry, checking track and item.

    track_duration_cache (optional) should mirror history cache behavior:
      - (album_id, track_title) -> duration_ms
      - ("recording", recording_id) -> duration_ms
    """
    # First try the linked Track's duration_ms
    if music_entry.track and music_entry.track.duration_ms:
        return music_entry.track.duration_ms // 60000  # ms to minutes

    # Fall back to item runtime_minutes
    if music_entry.item and music_entry.item.runtime_minutes:
        return music_entry.item.runtime_minutes

    if music_entry.item:
        # Try to look up duration from cache (built from album tracklist)
        if track_duration_cache:
            if music_entry.album_id:
                title_key = (music_entry.album_id, music_entry.item.title)
                duration_ms = track_duration_cache.get(title_key)
                if duration_ms:
                    return duration_ms // 60000
            if music_entry.item.media_id:
                recording_key = ("recording", music_entry.item.media_id)
                duration_ms = track_duration_cache.get(recording_key)
                if duration_ms:
                    return duration_ms // 60000

        # Try to look up from album tracklist by recording ID
        if music_entry.album_id and music_entry.item.media_id:
            track = Track.objects.filter(
                album_id=music_entry.album_id,
                musicbrainz_recording_id=music_entry.item.media_id,
                duration_ms__isnull=False,
            ).first()
            if track:
                return track.duration_ms // 60000

        # Try to look up from album tracklist by title
        if music_entry.album_id and music_entry.item.title:
            track = Track.objects.filter(
                album_id=music_entry.album_id,
                title__iexact=music_entry.item.title,
                duration_ms__isnull=False,
            ).first()
            if track:
                return track.duration_ms // 60000

    return 0


# ---------------------------------------------------------------------------
# Main aggregator
# ---------------------------------------------------------------------------
