"""AIOStreams ``watch_state`` events, applied through the Stremio processor.

AIOStreams speaks the Stremio add-on protocol, so identities and history
attribution are Stremio's. Unlike Stremio's start-only ping it reports real
transitions and positions, and explicit watched/unwatched marks. The payload is
built by ``integrations.aiostreams_watch_state.parse_event``.

See docs/integrations/aiostreams.md.
"""

from django.core.cache import cache

from app import live_playback
from integrations import stremio_tracker

from .stremio import StremioWebhookProcessor

_PLAYBACK_EVENT_TYPES = {
    "start": "media.play",
    "pause": "media.pause",
    "stop": "media.stop",
}

# AIOStreams gives up on a failed delivery after about a day.
_EVENT_ORDER_SECONDS = 7 * 24 * 60 * 60


def _is_overtaken(user_id, video_id, at):
    """Return whether a newer event for this video was already applied."""
    key = f"aiostreams_latest:{user_id}:{video_id}"
    latest = cache.get(key)
    if latest is not None and at < latest:
        return True
    cache.set(key, at, timeout=_EVENT_ORDER_SECONDS)
    return False


class AIOStreamsWebhookProcessor(StremioWebhookProcessor):
    """Processor for AIOStreams watch-state push events."""

    def process_payload(self, payload, user):
        """Apply one playback transition or watched mark."""
        # Order by when the event happened, not when it arrived: AIOStreams
        # retries, so a backlog can deliver an old pause after a newer stop.
        self._event_ts = payload["at"]
        ids = self._extract_external_ids(payload)
        if not ids["imdb_id"]:
            return
        event = payload["event"]
        overtaken = _is_overtaken(user.id, payload["id"], self._event_ts)
        # A retried start or unwatch must not undo what happened after it. A
        # late completion or watched mark is still history worth keeping.
        if overtaken and event in {"start", "unplayed", "dismissed"}:
            return
        if event == "dismissed":
            self._clear_resume_point(payload, user, ids["imdb_id"])
            return
        played = self._is_played(payload)

        with live_playback.webhook_event_time(self._event_ts):
            if event in _PLAYBACK_EVENT_TYPES:
                self._update_live_playback_state(payload, user, ids)
            # A pause or an unfinished stop only moves the resume point.
            if not (event == "start" or played or self._is_unplayed(payload)):
                return
            if self._should_record(
                "media.play" if event == "start" else "mark",
                played=played,
                position_seconds=None,
            ):
                self._process_media(payload, user, ids)

    def _clear_resume_point(self, payload, user, imdb_id):
        """Forget the resume point only; history and statuses stay."""
        video_id = payload["id"] if payload["type"] == "series" else ""
        stremio_tracker.record_library_event(
            user,
            payload["type"],
            imdb_id,
            f"action=libraryRemove&videoId={video_id}",
        )

    def _playback_event_fields(self, payload):
        duration_ms = payload.get("duration_ms")
        return {
            "event_type": _PLAYBACK_EVENT_TYPES[payload["event"]],
            "view_offset_seconds": payload["position_ms"] // 1000,
            "duration_seconds": duration_ms // 1000 if duration_ms else None,
            "provider_completed": self._is_played(payload),
            "store_progress": True,
            "event_ts": self._event_ts,
        }

    def _is_unplayed(self, payload):
        return payload.get("event") == "unplayed"

    def _is_manual_mark(self, payload):
        return payload.get("event") in {"played", "unplayed"}

    def _record_mapped_movie(self, user, movie_item, payload):
        if self._is_unplayed(payload):
            from app.services.unwatch import retract_movie_watch

            retract_movie_watch(user, movie_item)
            return None
        return super()._record_mapped_movie(user, movie_item, payload)

    def _handle_anime(self, media_id, episode_number, payload, user):
        # A MAL-tracked anime counts episodes, so there is no single play to
        # retract; ignoring the mark is safer than writing progress for it.
        if self._is_unplayed(payload):
            return True
        return super()._handle_anime(media_id, episode_number, payload, user)
