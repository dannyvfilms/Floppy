"""Processor for ListenBrainz-compatible scrobble submissions.

Handles listens pushed to Floppy by any client that speaks the ListenBrainz
submit protocol (Multi-Scrobbler, Navidrome, Pano Scrobbler, Feishin, ...).
Receive-only: nothing here submits listens anywhere else.
"""

import logging
from datetime import UTC, datetime
from urllib.parse import urlparse

from django.utils import timezone

from app.helpers import coerce_int as _coerce_int
from app.services import music_scrobble

logger = logging.getLogger(__name__)


class ListenBrainzScrobbleProcessor:
    """Processor for ListenBrainz `submit-listens` payloads."""

    def build_event(
        self, listen: dict, user, *, fast_mode: bool = False
    ) -> music_scrobble.MusicPlaybackEvent | None:
        """Turn one listen into a playback event, or None when it cannot be one.

        Args:
            listen: A submitted listen, or one line of a ListenBrainz export
            user: User instance
            fast_mode: Skip provider enrichment while recording (history imports)
        """
        metadata = listen.get("track_metadata") or {}

        track_title = (metadata.get("track_name") or "").strip()
        artist_name = (metadata.get("artist_name") or "").strip()
        if not track_title or not artist_name:
            logger.debug("Skipping listen without track_name/artist_name")
            return None

        album_title = (metadata.get("release_name") or "").strip() or None

        additional = metadata.get("additional_info") or {}
        # Exports and API reads add ListenBrainz's own best-guess match. What the
        # scrobbling client sent wins; the mapping only fills the gaps.
        mapping = metadata.get("mbid_mapping") or {}

        external_ids = {}
        recording_mbid = additional.get("recording_mbid") or mapping.get(
            "recording_mbid"
        )
        if recording_mbid:
            external_ids["musicbrainz_recording"] = recording_mbid

        release_mbid = additional.get("release_mbid") or mapping.get("release_mbid")
        if release_mbid:
            external_ids["musicbrainz_release"] = release_mbid

        artist_mbids = additional.get("artist_mbids")
        if isinstance(artist_mbids, list) and artist_mbids:
            external_ids["musicbrainz_artist"] = artist_mbids[0]
        elif additional.get("artist_mbid"):
            external_ids["musicbrainz_artist"] = additional["artist_mbid"]
        elif mapping.get("artist_mbids"):
            external_ids["musicbrainz_artist"] = mapping["artist_mbids"][0]

        # listened_at is required for a recorded listen; playing_now is filtered
        # out by the view before it reaches here.
        try:
            played_at_uts = int(listen["listened_at"])
            played_at = datetime.fromtimestamp(played_at_uts, tz=UTC)
            played_at = timezone.localtime(played_at)
        except (KeyError, ValueError, TypeError, OSError, OverflowError) as e:
            logger.warning("Invalid listened_at for track %s: %s", track_title, e)
            return None

        return music_scrobble.MusicPlaybackEvent(
            user=user,
            track_title=track_title,
            artist_name=artist_name,
            album_title=album_title,
            # The ListenBrainz spec (and Navidrome) name it `tracknumber`; some
            # clients send `track_number`.
            track_number=_coerce_int(
                additional.get("tracknumber") or additional.get("track_number")
            ),
            duration_ms=_resolve_duration_ms(additional),
            plex_rating_key=None,
            external_ids=external_ids,
            completed=True,
            played_at=played_at,
            defer_cover_prefetch=fast_mode,
            entry_source="listenbrainz",
            origin_url=_play_origin_url(additional),
        )

    def process_listen(self, listen: dict, user) -> music_scrobble.Music | None:
        """Process a single ListenBrainz listen and record it as a scrobble.

        Args:
            listen: A single entry from the submission `payload` list
            user: User instance

        Returns:
            Music instance if created/updated, None otherwise
        """
        event = self.build_event(listen, user)
        if event is None:
            return None

        if music_scrobble.is_duplicate_event(event):
            logger.debug(
                "Skipping duplicate listen: %s - %s (%s)",
                event.artist_name,
                event.track_title,
                event.played_at,
            )
            return None

        try:
            music_entry = music_scrobble.record_music_playback(event)
        except Exception:
            logger.exception(
                "Error processing ListenBrainz listen for %s: %s - %s",
                user.username,
                event.artist_name,
                event.track_title,
            )
            return None

        if music_entry:
            logger.info(
                "Processed ListenBrainz listen for %s: %s - %s "
                "(status=%s, progress=%s)",
                user.username,
                event.artist_name,
                event.track_title,
                music_entry.status,
                music_entry.progress,
            )
        return music_entry

    def process_listens(self, listens: list[dict], user) -> dict[str, int | set]:
        """Process a batch of ListenBrainz listens.

        Args:
            listens: List of listen dicts from the submission payload
            user: User instance

        Returns:
            Dict with counts: processed, skipped, errors, and affected_day_keys (set)
        """
        from app import history_cache

        stats = {"processed": 0, "skipped": 0, "errors": 0, "affected_day_keys": set()}

        for listen in listens:
            try:
                result = self.process_listen(listen, user)
                if result is None:
                    stats["skipped"] += 1
                else:
                    stats["processed"] += 1
                    if result.end_date:
                        day_key = history_cache.history_day_key(result.end_date)
                        if day_key:
                            stats["affected_day_keys"].add(day_key)
            except Exception:
                logger.exception("Error processing ListenBrainz listen")
                stats["errors"] += 1

        return stats


def _play_origin_url(additional):
    """Return the client origin URL, or a Spotify track URL when that is all that was sent."""
    origin = (additional.get("origin_url") or "").strip()
    if origin:
        return origin
    spotify = (additional.get("spotify_id") or "").strip()
    parsed = urlparse(spotify)
    host = (parsed.hostname or "").lower()
    if parsed.scheme in ("https", "http") and (
        host == "spotify.com" or host.endswith(".spotify.com")
    ):
        return spotify
    return ""


def _resolve_duration_ms(additional: dict) -> int | None:
    """Return duration in milliseconds from either duration_ms or duration."""
    duration_ms = _coerce_int(additional.get("duration_ms"))
    if duration_ms:
        return duration_ms
    # Some clients send whole seconds as `duration` instead.
    duration_s = _coerce_int(additional.get("duration"))
    if duration_s:
        return duration_s * 1000
    return None
