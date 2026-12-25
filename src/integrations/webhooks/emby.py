import logging

from app import live_playback
from app.log_safety import mapping_keys
from app.models import MediaTypes, Sources
from app.services.episode_evidence import record_server_observation
from integrations import external_references

from .base import BaseWebhookProcessor

logger = logging.getLogger(__name__)

EMBY_EVENT_MAP = {
    "playback.start": "media.play",
    "playback.stop": "media.stop",
}


def _ticks_to_seconds(ticks) -> int | None:
    """Convert 100-nanosecond ticks (Emby/Jellyfin) to whole seconds."""
    if ticks is None:
        return None
    try:
        return max(0, int(ticks) // 10_000_000)
    except (TypeError, ValueError):
        return None


class EmbyWebhookProcessor(BaseWebhookProcessor):
    """Processor for Emby webhook events."""

    SOURCE_LABEL = "emby"
    TV_IDS_ARE_EPISODE_LEVEL = True

    def process_payload(self, payload, user):
        """Process the incoming Emby webhook payload."""
        logger.debug(
            "Processing Emby webhook payload keys=%s item_keys=%s",
            mapping_keys(payload),
            mapping_keys(payload.get("Item")),
        )

        event_type = payload.get("Event")
        if not self._is_supported_event(event_type):
            logger.debug("Ignoring Emby webhook event type: %s", event_type)
            return

        ids = self._extract_external_ids(payload)
        logger.info("Extracted IDs from payload: %s", ids)

        item = payload["Item"]
        scope = self._report_scope(user, payload)
        identity = ("item_id", item["Id"]) if item.get("Id") else None
        media_type = str(item.get("Type") or "").lower()
        reference = self._stored_playback_reference(
            user, payload, scope, identity, media_type
        )
        target = external_references.reference_target(reference)
        blocked = reference and reference.review_status != "resolved" and target is None

        playback_media_type = self._get_live_playback_media_type(payload)
        playback_context = (
            None
            if blocked
            else self._update_live_playback_state(
                payload,
                user,
                ids,
                playback_media_type,
                target=target,
            )
        )

        if not self._should_record(
            EMBY_EVENT_MAP[event_type],
            played=self._is_played(payload),
            position_seconds=self._get_position_seconds(payload),
            duration_seconds=_ticks_to_seconds(
                (payload.get("Item") or {}).get("RunTimeTicks"),
            ),
        ):
            return

        if (
            not self._retain_playback(
                user,
                payload,
                scope,
                identity,
                media_type,
            )
            or blocked
        ):
            return
        if target is None and not any(ids.values()):
            logger.warning("Ignoring Emby webhook call because no ID was found.")
            return

        if target:
            processed_item = self._process_stored_playback(
                reference, target, payload, user
            )
        else:
            processed_item = self._process_media(payload, user, ids)
            self._remember_playback_target(
                user, payload, scope, identity, media_type, processed_item
            )
        if processed_item and payload["Item"].get("Type") == "Episode" and scope:
            server, profile = scope
            record_server_observation(
                user,
                processed_item,
                issuer="emby",
                server=server,
                account_id=profile,
                reported_ids=self._extract_external_ids(payload),
            )
        if event_type == "playback.stop" and processed_item and playback_context:
            live_playback.store_playback_progress(
                user.id,
                item=processed_item,
                **playback_context,
            )

    @staticmethod
    def _report_scope(user, payload):
        server = payload.get("Server") or {}
        viewer = payload.get("User") or {}
        if not isinstance(server, dict) or not isinstance(viewer, dict):
            return None
        item_server = payload["Item"].get("ServerId")
        server_id = server.get("Id") or item_server
        profile_id = viewer.get("Id")
        account = getattr(user, "emby_account", None)
        if (
            account
            and account.is_connected
            and server_id
            and server_id == account.server_id
            and (not item_server or item_server == server_id)
            and profile_id
            and profile_id == account.emby_user_id
        ):
            return server_id, profile_id
        return None

    def _is_supported_event(self, event_type):
        return event_type in ("playback.start", "playback.stop")

    def _is_played(self, payload):
        return payload.get("PlaybackInfo", {}).get("PlayedToCompletion", False) is True

    def _get_position_seconds(self, payload):
        """Return the playback position in seconds, or None when not sent."""
        item = payload.get("Item") or {}
        candidates = (
            payload.get("PlaybackPositionTicks"),
            item.get("PlaybackPositionTicks"),
            (payload.get("PlaybackInfo") or {}).get("PositionTicks"),
        )
        # First field present, so a real zero is not mistaken for missing.
        return _ticks_to_seconds(next((t for t in candidates if t is not None), None))

    def _get_media_type(self, payload):
        return self.MEDIA_TYPE_MAPPING.get(payload["Item"].get("Type"))

    def _get_media_title(self, payload):
        """Get media title from payload."""
        title = None

        if self._get_media_type(payload) == MediaTypes.TV.value:
            series_name = payload["Item"].get("SeriesName")
            season_number = payload["Item"].get("ParentIndexNumber")
            episode_number = payload["Item"].get("IndexNumber")
            title = f"{series_name} S{season_number:02d}E{episode_number:02d}"

        elif self._get_media_type(payload) == MediaTypes.MOVIE.value:
            movie_name = payload["Item"].get("Name")
            year = payload["Item"].get("ProductionYear")

            title = f"{movie_name} ({year})" if movie_name and year else movie_name

        return title

    def _extract_external_ids(self, payload):
        provider_ids = payload["Item"].get("ProviderIds", {})
        return {
            "tmdb_id": provider_ids.get("Tmdb"),
            "imdb_id": provider_ids.get("Imdb"),
            "tvdb_id": provider_ids.get("Tvdb"),
        }

    def _extract_season_episode_from_payload(self, payload):
        """Extract season and episode numbers from Emby payload."""
        item = payload.get("Item", {})
        season_number = item.get("ParentIndexNumber")
        episode_number = item.get("IndexNumber")

        # Convert to int if they exist
        try:
            season_number = int(season_number) if season_number is not None else None
            episode_number = int(episode_number) if episode_number is not None else None
        except (ValueError, TypeError):
            return None, None

        return season_number, episode_number

    def _extract_series_title(self, payload):
        """Extract TV series title from Emby payload."""
        if self._get_media_type(payload) == MediaTypes.TV.value:
            return payload.get("Item", {}).get("SeriesName")
        return None

    # -- Live playback --------------------------------------------------

    def _get_live_playback_media_type(self, payload):
        """Map Emby item type to a playback card media type."""
        item_type = (payload.get("Item", {}).get("Type") or "").strip()
        if item_type == "Episode":
            return MediaTypes.EPISODE.value
        if item_type == "Movie":
            return MediaTypes.MOVIE.value
        return None

    def _playback_rating_key(self, payload):
        item = payload.get("Item") or {}
        return str(item.get("Id") or "").strip() or None

    def _update_live_playback_state(
        self,
        payload,
        user,
        ids,
        playback_media_type,
        *,
        target=None,
    ):
        """Update cache-backed live playback state for home-page UI."""
        event_type = EMBY_EVENT_MAP.get(payload.get("Event"))
        if not event_type:
            return None

        if playback_media_type not in (
            MediaTypes.MOVIE.value,
            MediaTypes.EPISODE.value,
        ):
            return None

        item = payload.get("Item", {})
        media_id = None
        season_number = None
        episode_number = None

        if target:
            media_id = target.media_id
            season_number, episode_number = target.season_number, target.episode_number
        elif playback_media_type == MediaTypes.MOVIE.value:
            media_id = ids.get("tmdb_id")
        else:
            season_number, episode_number = self._extract_season_episode_from_payload(
                payload
            )
            # Prefer TVDB/IMDB resolution — they reliably return the
            # show-level TMDB ID via the TMDB find API.
            if ids.get("tvdb_id") or ids.get("imdb_id"):
                alt_ids = dict(ids)
                alt_ids["tmdb_id"] = None
                resolved_id, _, _ = super()._find_tv_media_id(
                    alt_ids,
                    episode_ids=True,
                )
                if resolved_id:
                    media_id = str(resolved_id)

            # Fallback: title search then raw tmdb_id
            if media_id is None:
                series_title = self._extract_series_title(payload)
                resolved_id, _, _ = self._find_tv_media_id(
                    ids,
                    series_title=series_title,
                    allow_title_fallback=True,
                    episode_ids=True,
                )
                if resolved_id:
                    media_id = str(resolved_id)

            if media_id is None:
                media_id = ids.get("tmdb_id")

        # Duration / offset from ticks (100 ns units, same as Jellyfin)
        duration_seconds = _ticks_to_seconds(item.get("RunTimeTicks"))
        offset_seconds = self._get_position_seconds(payload)
        provider_completed = None
        if payload.get("Event") == "playback.stop":
            played = (payload.get("PlaybackInfo") or {}).get("PlayedToCompletion")
            if isinstance(played, bool):
                provider_completed = played

        live_playback.apply_playback_event(
            user_id=user.id,
            event_type=event_type,
            playback_media_type=playback_media_type,
            media_id=media_id,
            source=target.source if target else Sources.TMDB.value,
            mapped_item=target,
            allow_provider_reads=(
                target is None or playback_media_type == MediaTypes.EPISODE.value
            ),
            rating_key=str(item.get("Id") or "").strip() or None,
            title=item.get("Name"),
            series_title=item.get("SeriesName"),
            episode_title=(
                item.get("Name")
                if playback_media_type == MediaTypes.EPISODE.value
                else None
            ),
            season_number=season_number,
            episode_number=episode_number,
            view_offset_seconds=offset_seconds,
            duration_seconds=duration_seconds,
            store_progress=event_type != "media.stop",
            provider_completed=provider_completed,
            event_ts=getattr(self, "_event_ts", None),
        )
        return {
            "event_type": event_type,
            "playback_media_type": playback_media_type,
            "view_offset_seconds": offset_seconds,
            "duration_seconds": duration_seconds,
            "provider_completed": provider_completed,
            "event_at": getattr(self, "_event_ts", None),
        }
