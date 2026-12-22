import logging
import re

from django.db.models import F, Q

import app
from app import live_playback
from app.log_safety import exception_summary, mapping_keys, presence_map, safe_url
from app.models import MediaTypes, Sources, Status
from app.providers.services import cached_provider_reads
from app.services import music_scrobble
from app.services.completion import select_preferred_activity_entry
from app.services.episode_evidence import record_server_observation
from app.services.sync_lock import state_transaction
from integrations import external_references, plex_audiobook_sync
from integrations import plex as plex_api
from integrations.imports import plex_audiobooks
from integrations.imports.helpers import (
    find_item_across_buckets,
    get_or_create_item_across_buckets,
)
from integrations.matching import unique_title_match
from integrations.models import ExternalReference
from integrations.models import ExternalReferenceReviewStatus as ReviewStatus

from .base import BaseWebhookProcessor

logger = logging.getLogger(__name__)


# Plex ratings arrive on a 0-5, 0-10, or 0-100 scale depending on source; normalize to 0-10.
RATING_HALF_SCALE_MAX = 5
RATING_SCALE_MAX = 10
RATING_PERCENTAGE_SCALE_MAX = 100

# Numeric IDs above this are more likely IMDB-style (tt########) than TMDB IDs.
LIKELY_IMDB_NUMERIC_ID_THRESHOLD = 3_000_000


def extract_plex_webhook_usernames(payload):
    """Return normalized Plex identities present in a webhook payload."""
    account = payload.get("Account") or {}
    values = [
        account.get("title") if isinstance(account, dict) else None,
        payload.get("user"),
        payload.get("owner"),
    ]
    return {
        value.strip().casefold()
        for value in values
        if isinstance(value, str) and value.strip()
    }


class _TasksProxy:
    """Lazily import integrations.tasks to avoid circular imports."""

    def __getattr__(self, name):
        from integrations import tasks as tasks_module

        return getattr(tasks_module, name)


tasks = _TasksProxy()


class PlexWebhookProcessor(BaseWebhookProcessor):
    """Processor for Plex webhook events."""

    SOURCE_LABEL = "plex"

    MEDIA_TYPE_MAPPING = {
        **BaseWebhookProcessor.MEDIA_TYPE_MAPPING,
        "Track": MediaTypes.MUSIC.value,
    }

    def process_payload(
        self,
        payload,
        user,
        *,
        source_account=None,
        source_username=None,
        source_libraries=None,
    ):
        """Process the incoming Plex webhook payload."""
        self._source_plex_account = source_account
        self._source_plex_usernames = (
            {
                username.strip().casefold()
                for username in source_username.split(",")
                if username.strip()
            }
            if source_username is not None
            else None
        )
        self._source_plex_libraries = source_libraries
        event_type = payload.get("event")
        logger.info(
            "Received Plex webhook event: %s event_id=%s",
            event_type,
            getattr(self, "_event_id", None),
        )
        logger.debug(
            "Received Plex webhook payload keys=%s metadata_keys=%s",
            mapping_keys(payload),
            mapping_keys(payload.get("Metadata")),
        )

        if not self._is_supported_event(payload.get("event")):
            self._set_outcome("ignored")
            logger.debug("Ignoring Plex webhook event type: %s", event_type)
            return None

        payload_user = (
            ((payload.get("Account") or {}).get("title") or "").strip().casefold()
        )
        rejection_reason = self._get_user_rejection_reason(payload_user, payload, user)
        if rejection_reason is not None:
            self._set_outcome("ignored")
            metadata = payload.get("Metadata", {}) or {}
            media_label = (
                self._get_media_title(payload) or metadata.get("title") or "<unknown>"
            )
            logger.info(
                "Ignored Plex webhook event=%s title=%s for yamtrack_user=%s: %s",
                event_type,
                media_label,
                user.username,
                rejection_reason,
            )
            return None

        is_rating = event_type == "media.rate"
        media_type = (
            self._get_rating_media_type(payload) if is_rating else self._get_media_type(payload)
        )
        reference_media_type = (
            MediaTypes.EPISODE.value
            if media_type == MediaTypes.TV.value
            and (payload.get("Metadata") or {}).get("type") == "episode"
            else media_type
        )
        raw_media = payload.get("Metadata") or {}
        scope = self._report_scope(user, payload)
        identity = external_references.plex_identity(raw_media)
        if identity and identity[0] != "plex_rating_key":
            identity = None
        exact_reference = self._stored_playback_reference(
            user, payload, scope, identity, reference_media_type,
        )
        reference = exact_reference
        if reference is None and not (scope and identity):
            reference = external_references.lookup_plex_reference(
                user, self._source_plex_account, raw_media, reference_media_type,
                payload=payload, include_parent=False,
            )
        if reference_media_type == MediaTypes.EPISODE.value and (
            reference is None
            or reference.review_status not in (ReviewStatus.CORRECTED, ReviewStatus.IGNORED)
        ):
            parent = external_references.lookup_plex_parent_reference(
                user, self._source_plex_account, raw_media, payload=payload,
            )
            if parent and (
                parent.review_status in (ReviewStatus.CORRECTED, ReviewStatus.IGNORED)
                or reference is None
                or (
                    reference.review_status == ReviewStatus.RESOLVED
                    and (
                        parent.review_status != ReviewStatus.RESOLVED
                        or external_references.reference_target(reference) is None
                    )
                )
            ):
                reference = parent
        accepted_target = external_references.reference_target(reference)
        corrected = reference and reference.review_status == ReviewStatus.CORRECTED
        stored_target = (
            accepted_target
            if reference
            and reference.media_type == reference_media_type
            and (reference == exact_reference or corrected)
            else None
        )
        self._episode_parent_correction = (
            reference
            if corrected and accepted_target
            and reference_media_type == MediaTypes.EPISODE.value
            and reference.media_type == MediaTypes.TV.value
            else None
        )
        self._active_match_reference = reference
        if reference and reference.review_status == ReviewStatus.IGNORED:
            self._set_outcome("ignored")
            return None
        if reference and (
            reference.review_status == ReviewStatus.NEEDS_REVIEW
            or (corrected and accepted_target is None)
        ):
            if not is_rating and self._should_record_playback(event_type, payload):
                self._retain_playback(user, payload, scope, identity, raw_media.get("type"))
            self._set_outcome("unmatched")
            return None

        if media_type == MediaTypes.MUSIC.value:
            if event_type not in ("media.play", "media.resume", "media.scrobble"):
                self._set_outcome("ignored")
                logger.debug(
                    "Ignoring Plex music webhook event type: %s",
                    event_type,
                )
                return None

            audiobook_kind = self._audiobook_routing(payload, user)
            if audiobook_kind == "book":
                return self._process_audiobook_scrobble(payload, user)

            if not getattr(user, "music_enabled", False):
                self._set_outcome("ignored")
                logger.debug(
                    "Ignoring Plex music webhook because music tracking is disabled"
                )
                return None

            music_event = self._build_music_event(payload, user)
            if audiobook_kind == "music_no_lookup":
                # Audiobook-shaped, but the user wants this library kept as
                # music. Searching MusicBrainz for "Chapter 7" only ever
                # produces a junk match, so use the local Plex tags as-is.
                music_event.defer_cover_prefetch = True
            music_entry = music_scrobble.record_music_playback(music_event)
            if music_entry is None:
                self._set_outcome("unmatched")
                logger.info(
                    "Processed Plex music %s event (tracking deferred)",
                    "scrobble" if music_event.completed else "play",
                )
                return None
            self._set_outcome("persisted")
            logger.info(
                "Processed Plex music %s event (status=%s progress=%s)",
                "scrobble" if music_event.completed else "play",
                music_entry.status,
                music_entry.progress,
            )

            # Queue collection metadata update for music
            if music_entry.item:
                logger.debug(
                    "Queueing collection metadata update for Plex music track",
                )
                self._queue_collection_metadata_update(payload, user, music_entry.item)
            else:
                logger.warning(
                    "Cannot queue collection metadata update: music_entry has no item"
                )

            return music_entry

        # Handle rating events separately
        if is_rating:
            result = self._process_rating(payload, user, reference=reference)
            self._set_outcome("persisted")
            return result

        ids = {}
        if not stored_target and self._episode_parent_correction is None:
            ids = self.resolve_external_ids(
                payload,
                allow_title_search=event_type not in ("media.pause", "media.stop"),
            )
        if (
            accepted_target
            and accepted_target.source == Sources.TMDB.value
            and accepted_target.media_type in (MediaTypes.TV, MediaTypes.EPISODE, MediaTypes.MOVIE)
        ):
            ids = dict(ids)
            ids["tmdb_id"] = str(accepted_target.media_id)
        logger.info(
            "Extracted Plex ID presence from payload: %s event_id=%s",
            presence_map(ids, ("tmdb_id", "imdb_id", "tvdb_id", "anidb_id")),
            getattr(self, "_event_id", None),
        )

        playback_media_type = self._get_live_playback_media_type(payload)
        playback_context = self._update_live_playback_state(
            payload,
            user,
            ids,
            playback_media_type,
            event_ts=getattr(self, "_event_ts", None),
            mapped_item=stored_target,
        )

        if not self._should_record_playback(event_type, payload):
            # Play/resume/pause still updated the Now Playing card above.
            self._set_outcome("live")
            return None

        if not self._retain_playback(
            user, payload, scope, identity, raw_media.get("type"),
            allow_held=self._episode_parent_correction is not None,
        ):
            return None
        if stored_target is None and self._episode_parent_correction is None and not any(
            ids.get(key) for key in ("tmdb_id", "imdb_id", "tvdb_id", "anidb_id")
        ):
            self._remember_plex_reference(
                payload,
                user,
                matched_item=None,
                needs_review=True,
            )
            self._set_outcome("unmatched")
            logger.warning("Ignoring Plex webhook call because no ID was found.")
            return None

        # Only a title search made while processing this event can queue it
        # for review; earlier ID pre-resolution may legitimately miss.
        self._unresolved_series_title = None
        if stored_target:
            processed_item = self._process_stored_playback(reference, stored_target, payload, user)
        else:
            processed_item = self._process_media(payload, user, ids)
        if processed_item and raw_media.get("type") == "episode" and scope:
            self._record_episode_report(user, processed_item, payload, scope)
        # A title search that could not pick one show is the last guess
        # before the event is dropped; queue it for review rather than lose
        # it silently (issue #1279).
        if stored_target is None:
            self._remember_plex_reference(
                payload,
                user,
                matched_item=processed_item,
                needs_review=processed_item is None and bool(self._unresolved_series_title),
            )
        self._set_outcome("persisted" if processed_item else "unmatched")
        if (
            event_type in ("media.stop", "media.scrobble")
            and processed_item
            and playback_context
        ):
            live_playback.store_playback_progress(
                user.id,
                item=processed_item,
                **playback_context,
            )
        return None

    def _should_record_playback(self, event_type, payload):
        offset = (payload.get("Metadata") or {}).get("viewOffset") or 0
        return self._should_record(
            event_type,
            played=self._is_played(payload),
            position_seconds=offset / 1000,
            duration_seconds=live_playback._extract_duration_seconds(payload),
        )

    def _report_scope(self, user, payload):
        profile = getattr(user, "plex_account", None)
        account = self._plex_account(user)
        server = self._server_uuid(payload)
        profile_id = str((payload.get("Account") or {}).get("id") or "")
        if (
            not profile
            or not profile.is_connected
            or not re.fullmatch(r"[0-9]+", profile_id)
            or profile_id != profile.plex_account_id
            or not account
            or not account.is_connected
            or not isinstance(server, str)
            or not server
            or (
                server != account.machine_identifier
                and not plex_api.find_cached_section(account.sections, server)
            )
        ):
            return None
        return server, profile.plex_account_id

    @staticmethod
    def _record_episode_report(user, item, payload, scope):
        server, profile_id = scope
        metadata = payload["Metadata"]
        claims = {}
        for guid in metadata.get("Guid") or [metadata.get("guid")]:
            raw = guid.get("id") if isinstance(guid, dict) else guid
            if not isinstance(raw, str):
                continue
            match = re.fullmatch(r"(tmdb|tvdb)://([1-9][0-9]*)|imdb://(tt[0-9]+)", raw)
            if match:
                provider = match[1] or "imdb"
                native_id = match[2] or match[3]
                if provider in claims and claims[provider] != native_id:
                    return
                claims[provider] = native_id
        if claims:
            record_server_observation(
                user,
                item,
                issuer="plex",
                server=server,
                account_id=profile_id,
                reported_ids=claims,
            )

    def _get_live_playback_media_type(self, payload):
        """Map raw Plex metadata type into a playback card media type."""
        metadata_type = (
            ((payload.get("Metadata", {}) or {}).get("type") or "").strip().lower()
        )
        if metadata_type == "episode":
            return MediaTypes.EPISODE.value
        if metadata_type == "movie":
            return MediaTypes.MOVIE.value
        return None

    def _playback_rating_key(self, payload):
        metadata = payload.get("Metadata") or {}
        raw_rk = metadata.get("ratingKey") or metadata.get("ratingkey") or ""
        return str(raw_rk).strip() or None

    def _update_live_playback_state(
        self,
        payload,
        user,
        ids,
        playback_media_type,
        *,
        event_ts=None,
        mapped_item=None,
    ):
        """Update cache-backed live playback state for home-page UI."""
        if playback_media_type not in (
            MediaTypes.MOVIE.value,
            MediaTypes.EPISODE.value,
        ):
            return None

        event_type = payload.get("event")
        media_id = None
        season_number = None
        episode_number = None
        target = mapped_item

        if target:
            media_id = target.media_id
            season_number, episode_number = target.season_number, target.episode_number
        elif playback_media_type == MediaTypes.MOVIE.value:
            media_id = ids.get("tmdb_id")
        else:
            season_number, episode_number = self._extract_season_episode_from_payload(
                payload,
            )
            correction = getattr(self, "_episode_parent_correction", None)
            reference = getattr(self, "_active_match_reference", None)
            target = (
                correction.corrected_item
                if correction
                else external_references.reference_target(reference, source=Sources.TMDB.value)
            )
            if target and target.media_type == MediaTypes.EPISODE.value:
                media_id = str(target.media_id)
                season_number = target.season_number
                episode_number = target.episode_number
            elif target and target.media_type == MediaTypes.TV.value:
                media_id = str(target.media_id)
                season_number, episode_number = external_references.map_episode_coordinates(
                    reference,
                    season_number,
                    episode_number,
                )
            resolve_media_id = event_type in (
                "media.play",
                "media.resume",
                "media.scrobble",
            )
            if resolve_media_id and media_id is None:
                # Prefer TVDB/IMDB resolution — they reliably return the
                # show-level TMDB ID via the TMDB find API.  The raw
                # tmdb_id from Plex GUIDs is often an episode-level ID
                # that would 404 on /tv/{id}.
                if ids.get("tvdb_id") or ids.get("imdb_id"):
                    alt_ids = dict(ids)
                    alt_ids["tmdb_id"] = None
                    resolved_id, _, _ = super()._find_tv_media_id(
                        alt_ids,
                        user=user,
                    )
                    if resolved_id:
                        media_id = str(resolved_id)
                        logger.debug(
                            "Live playback resolved show ID via TVDB/IMDB",
                        )

                # Fallback: title search. The raw tmdb_id is stripped before
                # calling _find_tv_media_id so its "direct TMDB ID" branch
                # can't short-circuit the title search with a possibly
                # episode-level ID — see the final fallback note below.
                if media_id is None:
                    series_title = self._extract_series_title(payload)
                    if series_title:
                        alt_ids = dict(ids)
                        alt_ids["tmdb_id"] = None
                        resolved_media_id, _, _ = self._find_tv_media_id(
                            alt_ids,
                            series_title=series_title,
                            allow_title_fallback=True,
                            season_number=season_number,
                            user=user,
                        )
                        if resolved_media_id:
                            media_id = str(resolved_media_id)
            # Deliberately no further fallback to the raw ids["tmdb_id"] here:
            # for TV episodes it may be episode-level (a separate TMDB ID
            # namespace from the show), which would 404 the details page.
            # Leaving media_id as None degrades gracefully — the card links to
            # home instead of a URL that 500s. See issue #547.

        live_playback.apply_plex_event(
            user_id=user.id,
            payload=payload,
            playback_media_type=playback_media_type,
            media_id=media_id,
            source=target.source if target else Sources.TMDB.value,
            mapped_item=mapped_item,
            season_number=season_number,
            episode_number=episode_number,
            store_progress=event_type not in ("media.stop", "media.scrobble"),
            event_ts=event_ts,
        )
        return {
            "event_type": event_type,
            "playback_media_type": playback_media_type,
            "view_offset_seconds": live_playback._extract_offset_seconds(payload),
            "duration_seconds": live_playback._extract_duration_seconds(payload),
            "provider_completed": None,
            "event_at": event_ts,
        }

    def resolve_external_ids(self, payload, allow_title_search=True):
        """Extract external IDs, optionally allowing title search fallback."""
        ids = self._extract_external_ids(payload)
        if allow_title_search:
            ids = self._resolve_ids_if_missing(payload, ids)
        return ids

    def _resolve_ids_if_missing(self, payload, ids):
        """Attempt to resolve TMDB ID when it is missing from extracted IDs."""
        media_type = self._get_media_type(payload)
        metadata = payload.get("Metadata", {})
        if ids.get("tmdb_id") and not (
            media_type == MediaTypes.TV.value and metadata.get("type") == "episode"
        ):
            return ids
        if media_type == MediaTypes.TV.value and metadata.get("type") == "episode":
            raw_tmdb_id = ids.get("tmdb_id")
            if raw_tmdb_id and not (ids.get("tvdb_id") or ids.get("imdb_id")):
                # Keep a lone TMDB ID for _process_tv, which verifies it by
                # loading show/season metadata. Rating events use the stricter
                # _resolve_tv_rating_ids check below.
                return ids
            if raw_tmdb_id:
                ids = dict(ids)
                ids["tmdb_id"] = None
        else:
            raw_tmdb_id = None

        # Attempt TMDB 'find' if we have an external ID (TVDB or IMDB)
        external_id = ids.get("tvdb_id") or ids.get("imdb_id")
        if external_id and media_type in (MediaTypes.TV.value, MediaTypes.MOVIE.value):
            source = "tvdb_id" if ids.get("tvdb_id") else "imdb_id"
            try:
                from app.providers import tmdb

                find_results = tmdb.find(external_id, source)

                tmdb_id = None
                if media_type == MediaTypes.TV.value:
                    episode_results = find_results.get("tv_episode_results") or []
                    if episode_results:
                        tmdb_id = episode_results[0].get("show_id")
                    elif not (source == "tvdb_id" and ids.get("tvdb_is_episode")):
                        tv_results = find_results.get("tv_results") or []
                        if tv_results:
                            tmdb_id = tv_results[0].get("id")
                else:
                    results = find_results.get("movie_results") or []
                    if results:
                        tmdb_id = results[0].get("id")

                if tmdb_id:
                    ids["tmdb_id"] = str(tmdb_id)
                    logger.info("Resolved Plex external ID to TMDB using find API")
                    return ids

                logger.debug("TMDB find returned no results for source=%s", source)
            except Exception as exc:
                logger.warning(
                    "TMDB find fallback failed for source=%s: %s",
                    source,
                    exception_summary(exc),
                )

        # If provider IDs did not resolve, retain the raw TMDB value so the
        # TV metadata loader can verify whether it is a show ID. It must not
        # be accepted as a show solely because Plex supplied it.
        if raw_tmdb_id:
            ids["tmdb_id"] = raw_tmdb_id
            return ids

        # An episode TVDB id still resolves through the TVDB episode lookup in
        # _find_tv_media_id, which every caller runs; a title guess here would
        # only pre-empt it.
        if ids.get("tvdb_is_episode"):
            return ids

        # Fallback to title search for TV shows and Movies
        if media_type not in (MediaTypes.TV.value, MediaTypes.MOVIE.value):
            return ids

        # For episodes, use series title (grandparentTitle) falling back to episode title if needed
        # For movies, use the movie title
        search_title = (
            metadata.get("grandparentTitle") or metadata.get("title")
            if media_type == MediaTypes.TV.value
            else metadata.get("title")
        )
        if not search_title:
            logger.debug("Cannot resolve plex:// GUID without title")
            return ids

        try:
            if media_type == MediaTypes.TV.value:
                tmdb_id = self._resolve_tv_by_title(
                    search_title,
                    self._extract_series_year(payload),
                    season_number=self._played_season_number(payload),
                )
            else:
                from app.providers import tmdb

                search_results = tmdb.search(
                    media_type,
                    search_title,
                    page=1,
                )
                original_date = metadata.get("originallyAvailableAt") or metadata.get(
                    "year",
                )
                matched = unique_title_match(
                    search_results.get("results") or [],
                    search_title,
                    year=str(original_date).split("-")[0] if original_date else None,
                )
                tmdb_id = matched.get("media_id") if matched else None
        except Exception:  # pragma: no cover - defensive
            logger.exception("Failed TMDB search while resolving plex:// GUID")
            return ids

        if tmdb_id:
            ids["tmdb_id"] = str(tmdb_id)
            logger.info("Resolved plex:// GUID via title search")
        else:
            logger.debug("Title search returned no confident Plex GUID match")

        return ids

    def _resolve_tv_rating_ids(self, payload, ids):
        """Resolve Plex TV rating IDs to a show-level TMDB identity."""
        raw_tmdb_id = ids.get("tmdb_id")
        if raw_tmdb_id and (ids.get("tvdb_id") or ids.get("imdb_id")):
            # resolve_external_ids got this show ID from the provider ID and
            # should not repeat that lookup for the same rating event.
            return ids
        if raw_tmdb_id and (payload.get("Metadata") or {}).get("type") == "episode":
            try:
                app.providers.tmdb.tv(raw_tmdb_id)
            except Exception:
                ids = dict(ids)
                ids["tmdb_id"] = None
            else:
                # A rating can safely use a verified show-level TMDB ID. This
                # also avoids repeating an external-ID lookup already done by
                # resolve_external_ids.
                return ids
        lookup_ids = dict(ids)
        lookup_ids["tmdb_id"] = None

        # TVDB and IMDb IDs may identify the episode in a rating payload. Resolve
        # those first so an episode-level TMDB ID cannot short-circuit the lookup.
        resolved_id, _, _ = self._find_tv_media_id(lookup_ids)
        if resolved_id:
            ids["tmdb_id"] = str(resolved_id)
            logger.info(
                "Resolved Plex TV rating to show-level TMDB ID: %s",
                ids["tmdb_id"],
            )
            return ids

        # A raw TMDB ID is usable only if it is actually a TV show. Episode IDs
        # return a provider error here and must fall through to title resolution.
        if raw_tmdb_id:
            try:
                app.providers.tmdb.tv(raw_tmdb_id)
            except Exception as exc:
                logger.info(
                    "Plex TMDB rating ID %s is not a TV show; trying title "
                    "resolution: %s",
                    raw_tmdb_id,
                    exception_summary(exc),
                )
                ids["tmdb_id"] = None
            else:
                ids["tmdb_id"] = str(raw_tmdb_id)
                logger.info(
                    "Validated Plex TV rating TMDB show ID: %s",
                    ids["tmdb_id"],
                )
                return ids

        # Last resort for payloads that contain only a Plex GUID or an
        # episode-level TMDB ID with unusable external IDs.
        resolved_id, _, _ = self._find_tv_media_id(
            lookup_ids,
            series_title=self._extract_series_title(payload),
            allow_title_fallback=True,
            year=self._extract_series_year(payload),
        )
        if resolved_id:
            ids["tmdb_id"] = str(resolved_id)
            logger.info(
                "Resolved Plex TV rating via title to show-level TMDB ID: %s",
                ids["tmdb_id"],
            )
        return ids

    def _resolve_season_rating_ids(self, payload, ids):
        """Resolve a Plex season rating to the owning show's TMDB ID.

        A season payload's TVDB/IMDB GUIDs identify the season, not the show,
        so the shared TV resolution cannot be reused as-is. TMDB's find endpoint
        returns the owning show under ``tv_season_results``; title search on the
        season's ``parentTitle`` is the fallback.
        """
        metadata = payload.get("Metadata") or {}
        ids = dict(ids)
        ids["tmdb_id"] = None

        external_id = ids.get("tvdb_id") or ids.get("imdb_id")
        if external_id:
            source = "tvdb_id" if ids.get("tvdb_id") else "imdb_id"
            try:
                find_results = app.providers.tmdb.find(external_id, source)
            except Exception as exc:
                logger.warning(
                    "TMDB find failed while resolving Plex season rating "
                    "source=%s: %s",
                    source,
                    exception_summary(exc),
                )
            else:
                for key in ("tv_season_results", "tv_episode_results"):
                    results = find_results.get(key) or []
                    if results and results[0].get("show_id"):
                        ids["tmdb_id"] = str(results[0]["show_id"])
                        return ids
                tv_results = find_results.get("tv_results") or []
                if tv_results and tv_results[0].get("id"):
                    ids["tmdb_id"] = str(tv_results[0]["id"])
                    return ids

        series_title = metadata.get("parentTitle") or metadata.get("grandparentTitle")
        if series_title:
            try:
                matched_id = self._resolve_tv_by_title(
                    series_title,
                    self._extract_series_year(payload),
                    season_number=self._resolve_season_number(payload),
                )
            except Exception as exc:
                logger.warning(
                    "Title search failed while resolving Plex season rating: %s",
                    exception_summary(exc),
                )
            else:
                if matched_id:
                    ids["tmdb_id"] = matched_id
                    logger.info(
                        "Resolved Plex season rating via title to show-level "
                        "TMDB ID: %s",
                        ids["tmdb_id"],
                    )

        return ids

    def _process_rating(self, payload, user, *, reference=None):
        """Process media.rate webhook events to update user ratings.

        Note: Plex may not send media.rate webhook events reliably.
        Ratings are primarily synced via the Plex import process which
        fetches ratings from library items.
        """
        logger.info("Processing media.rate webhook event")
        logger.debug(
            "Plex rating payload keys=%s metadata_keys=%s",
            mapping_keys(payload),
            mapping_keys(payload.get("Metadata")),
        )

        metadata = payload.get("Metadata", {})
        # Try different possible field names for user rating (preserve 0 values)
        user_rating = None
        rating_source = None
        rating_fields = [
            ("userRating", metadata.get("userRating")),
            ("user_rating", metadata.get("user_rating")),
            ("rating", metadata.get("rating")),
            ("payload_rating", payload.get("rating")),
            ("payload_userRating", payload.get("userRating")),
        ]
        for source, value in rating_fields:
            if value is not None:
                user_rating = value
                rating_source = source
                break

        logger.debug("Rating payload metadata keys: %s", list(metadata.keys()))
        logger.debug(
            "Plex rating payload contains user_rating=%s source=%s",
            user_rating is not None,
            rating_source,
        )

        if user_rating is None:
            logger.warning(
                "No userRating found in Plex rating payload. "
                "Available metadata keys: %s, Top-level payload keys: %s",
                list(metadata.keys()),
                list(payload.keys()),
            )
            # Try fetching rating from Plex API as fallback
            rating_key = metadata.get("ratingKey") or metadata.get("ratingkey")
            if rating_key:
                logger.info("Attempting to fetch rating from Plex API")
                user_rating = self._fetch_rating_from_plex_api(
                    user, rating_key, payload
                )
                if user_rating is None:
                    logger.warning("Could not fetch rating from Plex API either")
                    return None
                rating_source = "userRating"
            else:
                logger.warning(
                    "No ratingKey found in payload, cannot fetch rating from API"
                )
                return None

        title = self._get_media_title(payload)
        media_type = self._get_rating_media_type(payload)

        logger.debug("Plex rating payload media_type=%s", media_type)

        if not media_type:
            logger.warning(
                "Ignoring rating for unsupported media type. Payload type: %s",
                metadata.get("type"),
            )
            return None

        season_number = None
        if media_type == MediaTypes.SEASON.value:
            season_number = self._resolve_season_number(payload)
            if season_number is None:
                logger.warning(
                    "Ignoring Plex season rating because no season number was found"
                )
                return None

        corrected = reference and reference.review_status == ReviewStatus.CORRECTED
        try:
            rating_float = float(user_rating)
        except (TypeError, ValueError):
            rating_float = None
        if rating_float == -1.0:
            if corrected:
                return self._apply_corrected_rating(payload, user, reference, None)
            logger.info(
                "Detected Plex webhook rating removal for media_type=%s", media_type
            )
            ids = self.resolve_external_ids(payload)
            target = external_references.reference_target(reference, source=Sources.TMDB.value)
            if target and target.media_type == media_type:
                ids = dict(ids)
                ids["tmdb_id"] = str(target.media_id)
            if media_type == MediaTypes.TV.value:
                ids = self._resolve_tv_rating_ids(payload, ids)
            elif media_type == MediaTypes.SEASON.value:
                ids = self._resolve_season_rating_ids(payload, ids)
            has_rating_id = (
                bool(ids.get("tmdb_id"))
                if media_type in (MediaTypes.TV.value, MediaTypes.SEASON.value)
                else any(ids.get(key) for key in ("tmdb_id", "imdb_id", "tvdb_id"))
            )
            if not has_rating_id:
                logger.warning("Ignoring Plex rating removal webhook because no ID was found")
                return None
            if self._is_episode_rating(payload, media_type):
                self._apply_episode_rating(payload, user, ids, None, reference)
            else:
                self._remove_rating(payload, user, ids, media_type)
            return None

        # Normalize rating
        normalized_rating = self._normalize_rating(
            user_rating,
            title,
            rating_source=rating_source,
        )
        if normalized_rating is None:
            logger.warning("Invalid Plex rating value received; skipped")
            return None
        if corrected:
            return self._apply_corrected_rating(payload, user, reference, normalized_rating)

        logger.info("Processing Plex rating for media_type=%s", media_type)

        # Resolve external IDs
        ids = self.resolve_external_ids(payload)
        target = external_references.reference_target(reference, source=Sources.TMDB.value)
        if target and target.media_type == media_type:
            ids = dict(ids)
            ids["tmdb_id"] = str(target.media_id)
        if media_type == MediaTypes.TV.value:
            ids = self._resolve_tv_rating_ids(payload, ids)
        elif media_type == MediaTypes.SEASON.value:
            ids = self._resolve_season_rating_ids(payload, ids)
        has_rating_id = (
            bool(ids.get("tmdb_id"))
            if media_type in (MediaTypes.TV.value, MediaTypes.SEASON.value)
            else any(ids.get(key) for key in ("tmdb_id", "imdb_id", "tvdb_id"))
        )
        if not has_rating_id:
            logger.warning("Ignoring Plex rating webhook because no ID was found")
            return None

        # Apply rating based on media type
        if self._is_episode_rating(payload, media_type):
            return self._apply_episode_rating(
                payload,
                user,
                ids,
                normalized_rating,
                reference,
            )
        if media_type == MediaTypes.MOVIE.value:
            self._apply_movie_rating(payload, user, ids, normalized_rating)
        elif media_type == MediaTypes.TV.value:
            self._apply_tv_rating(payload, user, ids, normalized_rating)
        elif media_type == MediaTypes.SEASON.value:
            self._apply_season_rating(
                payload,
                user,
                ids,
                normalized_rating,
                season_number,
            )
        else:
            logger.debug("Rating sync not supported for media type: %s", media_type)
            return None

        return normalized_rating

    @cached_provider_reads()
    def _apply_corrected_rating(self, payload, user, reference, rating):
        with state_transaction(user.pk):
            current = ExternalReference.objects.select_for_update().get(pk=reference.pk)
            if current.review_status != ReviewStatus.CORRECTED:
                return None
            target = external_references.reference_target(current)
            if target is None:
                return None
            if (payload.get("Metadata") or {}).get("type") == "episode":
                return self._rate_corrected_episode(payload, user, current, target, rating)
            model = {"anime": app.models.Anime, "movie": app.models.Movie, "tv": app.models.TV}.get(target.media_type)
            if model is None:
                return None
            entries = model.objects.filter(user=user, item=target)
            if rating is not None and target.media_type != MediaTypes.ANIME.value and not entries.exists():
                defaults = {"status": Status.IN_PROGRESS.value}
                if target.media_type == MediaTypes.MOVIE.value:
                    defaults = {"status": Status.COMPLETED.value, "progress": 1}
                entries.get_or_create(user=user, item=target, defaults=defaults)
            for entry in entries.exclude(score=rating):
                entry.score = rating
                entry.save(update_fields=["score"])
        return rating

    def _rate_corrected_episode(self, payload, user, reference, target, rating):
        from app.services.episode_scores import set_episode_score

        episodes = app.models.Episode.objects.filter(related_season__user=user)
        if target.media_type == MediaTypes.EPISODE.value:
            episodes = episodes.filter(item=target)
        elif target.media_type == MediaTypes.TV.value:
            season_number, episode_number = external_references.map_episode_coordinates(
                reference, *self._extract_season_episode_from_payload(payload),
            )
            season = self._corrected_episode_season(user, target.pk, season_number)
            if season is None:
                return None
            episodes = episodes.filter(related_season=season, item__episode_number=episode_number)
        else:
            return None
        set_episode_score(episodes, rating, user.pk)
        return rating

    def _is_episode_rating(self, payload, media_type):
        metadata_type = (
            ((payload.get("Metadata") or {}).get("type") or "").strip().lower()
        )
        return media_type == MediaTypes.TV.value and metadata_type == "episode"

    def _apply_episode_rating(self, payload, user, ids, rating, reference):
        """Rate (or clear, when ``rating`` is None) an episode's plays.

        An episode rating never touches the show's score, and a rating alone
        never creates a watch record.
        """
        from app.models import Sources
        from app.services.episode_scores import (
            set_episode_score,
            tracked_episode_plays,
        )

        media_id = ids.get("tmdb_id")
        season_number, episode_number = self._extract_season_episode_from_payload(
            payload,
        )
        target = external_references.reference_target(reference, source=Sources.TMDB.value)
        if target and target.media_type == MediaTypes.EPISODE.value:
            media_id = str(target.media_id)
            season_number = target.season_number
            episode_number = target.episode_number
        elif target and target.media_type == MediaTypes.TV.value:
            season_number, episode_number = external_references.map_episode_coordinates(
                reference,
                season_number,
                episode_number,
            )
        if not media_id or season_number is None or episode_number is None:
            logger.warning(
                "Ignoring Plex episode rating without a show ID or episode numbers",
            )
            return None

        episodes = tracked_episode_plays(
            user,
            media_id,
            Sources.TMDB.value,
            season_number,
            episode_number,
        )
        if rating is None:
            changed = episodes.exclude(score__isnull=True)
        else:
            changed = episodes.exclude(score=rating)
        if set_episode_score(changed, rating, user.id):
            logger.info(
                "Updated episode rating from Plex webhook: S%sE%s=%s",
                season_number,
                episode_number,
                rating,
            )
        elif not episodes.exists():
            logger.info(
                "Ignoring Plex rating for untracked episode S%sE%s",
                season_number,
                episode_number,
            )
            return None
        return rating

    def _apply_movie_rating(self, payload, user, ids, rating):
        """Apply rating to a movie instance."""
        from app.models import Sources, Status

        tmdb_id = ids.get("tmdb_id")
        if not tmdb_id:
            logger.warning("Cannot apply movie rating: no TMDB ID found")
            return

        try:
            movie_metadata = app.providers.tmdb.movie(tmdb_id)
        except Exception as exc:
            logger.warning(
                "Failed to fetch movie metadata during Plex rating sync: %s",
                exception_summary(exc),
            )
            return

        movie_item, _ = get_or_create_item_across_buckets(
            user=user,
            media_id=tmdb_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            defaults={
                "title": movie_metadata["title"],
                "image": movie_metadata["image"],
            },
        )

        # A rewatched movie has one Movie row per play. Rate the one the web UI
        # and Jellyfin pick, and create a row only when none exists.
        entries = app.models.Movie.objects.filter(item=movie_item, user=user)
        movie_instance = select_preferred_activity_entry(entries)
        created = movie_instance is None
        if created:
            app.models.Movie.objects.create(
                item=movie_item,
                user=user,
                status=Status.COMPLETED.value,
                progress=1,
                score=rating,
            )
        elif movie_instance.score != rating:
            # Plex is master, overwrites existing. Skip an unchanged score:
            # a redelivered event must not add a history row
            # (webhook-delivery.md, "Redelivery").
            movie_instance.score = rating
            movie_instance.save(update_fields=["score"])

        action = "Created" if created else "Updated"
        logger.info(
            "%s movie rating from Plex webhook",
            action,
        )

    def _apply_flat_anime_rating(self, user, tmdb_id, rating, season_number=None):
        """Rate the flat MAL anime entry instead, when that is how the show is tracked.

        A TV or Season row would sit in the TV library, where the anime details
        page and MAL sync never look. Returns True when the rating was handled
        here, including when it had to be skipped as ambiguous.
        """
        from django.db.models import Q

        anime_home = self._find_existing_anime_home(user, tmdb_id)
        if anime_home is None or anime_home[0] != "flat":
            return False
        # A show the user really tracks in the TV library keeps its rating
        # there, even when an OVA or one cour is also a flat MAL entry.
        tv_row = app.models.TV.objects.filter(
            user=user,
            item__source=Sources.TMDB.value,
            item__media_id=str(tmdb_id),
        ).select_related("item").first()
        if tv_row is not None and self._tv_row_has_history(user, tv_row.item):
            return False

        links = app.models.ItemProviderLink.objects.filter(
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id=str(tmdb_id),
            item__source=Sources.MAL.value,
            item__media_type=MediaTypes.ANIME.value,
        )
        if season_number is not None:
            links = links.filter(
                Q(season_number=season_number) | Q(season_number__isnull=True),
            )
        entries = list(
            app.models.Anime.objects.filter(
                user=user,
                item_id__in=links.values("item_id"),
            ).select_related("item"),
        )
        # A rewatch is another row for the same title, not another title.
        item_ids = {anime.item_id for anime in entries}
        if not item_ids:
            # No flat entry covers this season: rate it the normal TV way.
            return False
        if len(item_ids) > 1:
            logger.info(
                "Skipping Plex rating for TMDB %s season %s: it matches %d tracked "
                "MAL anime titles",
                tmdb_id,
                season_number,
                len(item_ids),
            )
            return True

        # Every row carries the title's rating, so MAL sync and the details
        # page agree whichever row they read.
        for anime in entries:
            if anime.score != rating:
                anime.score = rating
                anime.save()
        logger.info(
            "%s Plex rating on flat MAL anime %s",
            "Removed" if rating is None else "Applied",
            entries[0].item.media_id,
        )
        return True

    def _apply_tv_rating(self, payload, user, ids, rating):
        """Apply rating to a TV show instance (show-level rating)."""
        tmdb_id = ids.get("tmdb_id")
        if not tmdb_id:
            logger.warning("Cannot apply TV rating: no TMDB ID found")
            return
        if self._apply_flat_anime_rating(user, tmdb_id, rating):
            return

        try:
            tv_metadata = app.providers.tmdb.tv(tmdb_id)
        except Exception as exc:
            logger.warning(
                "Failed to fetch TV metadata during Plex rating sync: %s",
                exception_summary(exc),
            )
            return

        _, tv_instance = self._get_or_create_tv_rating_target(
            user,
            ids,
            tmdb_id,
            tv_metadata,
        )

        # Update rating (Plex is master, overwrites existing)
        if tv_instance.score != rating:
            tv_instance.score = rating
            tv_instance.save(update_fields=["score"])
        logger.info("Updated TV rating from Plex webhook")

    def _get_or_create_tv_rating_target(self, user, ids, tmdb_id, tv_metadata):
        """Return the (tv_item, tv_instance) a Plex rating should attach to."""
        from app.models import Status

        tv_item = self._find_existing_tracked_tv_item(user, ids, tmdb_id)
        if tv_item is None:
            tv_item = find_item_across_buckets(
                media_id=tmdb_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
            )
        if tv_item is None:
            tv_item, _ = app.models.Item.objects.get_or_create(
                media_id=tmdb_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                defaults={
                    "title": tv_metadata["title"],
                    "image": tv_metadata["image"],
                },
            )
        logger.info(
            "Using TV rating tracking item: %s (library bucket=%s)",
            tv_item.title,
            tv_item.library_media_type or "default",
        )

        tv_instance, _ = app.models.TV.objects.get_or_create(
            item=tv_item,
            user=user,
            defaults={"status": Status.IN_PROGRESS.value},
        )
        return tv_item, tv_instance

    def _apply_season_rating(self, payload, user, ids, rating, season_number):
        """Apply a Plex season rating to the show's season instance."""
        from app.models import Status
        from app.services import metadata_resolution

        tmdb_id = ids.get("tmdb_id")
        if not tmdb_id or season_number is None:
            logger.warning(
                "Cannot apply season rating: missing show TMDB ID or season number"
            )
            return
        if self._apply_flat_anime_rating(user, tmdb_id, rating, season_number):
            return

        try:
            tv_metadata = app.providers.tmdb.tv_with_seasons(tmdb_id, [season_number])
        except Exception as exc:
            logger.warning(
                "Failed to fetch TV metadata during Plex season rating sync: %s",
                exception_summary(exc),
            )
            return

        tv_item, tv_instance = self._get_or_create_tv_rating_target(
            user,
            ids,
            tmdb_id,
            tv_metadata,
        )
        season_metadata = tv_metadata.get(f"season/{season_number}") or {}
        season_library_media_type = self._season_library_media_type(tv_item, user)
        season_item = metadata_resolution.get_or_create_tracked_season_item(
            tmdb_id,
            Sources.TMDB.value,
            season_number,
            library_media_type=season_library_media_type,
            defaults={
                "title": tv_metadata["title"],
                "image": season_metadata.get("image") or tv_metadata["image"],
            },
        )
        season_instance = metadata_resolution.find_tracked_season(
            user,
            tmdb_id,
            Sources.TMDB.value,
            season_number,
            library_media_type=season_library_media_type,
        )
        if season_instance is None:
            season_instance = app.models.Season.objects.create(
                item=season_item,
                user=user,
                related_tv=tv_instance,
                # Rating a season of a show the user dropped or paused must not
                # put it back on the In progress shelf.
                status=(
                    tv_instance.status
                    if tv_instance.status in app.models.USER_HELD_STATUSES
                    else Status.IN_PROGRESS.value
                ),
            )

        # Update rating (Plex is master, overwrites existing)
        if season_instance.score != rating:
            season_instance.score = rating
            season_instance.save(update_fields=["score"])
        logger.info("Updated season rating from Plex webhook")

    def _season_library_media_type(self, tv_item, user):
        """Return the Season bucket that matches the show's tracking item."""
        from app.services import metadata_resolution

        if metadata_resolution.item_uses_grouped_anime(tv_item):
            return MediaTypes.ANIME.value
        if tv_item.library_media_type == MediaTypes.TV.value:
            return MediaTypes.SEASON.value
        uses_anime_tracking = app.models.Item.objects.filter(
            media_id=tv_item.media_id,
            source=tv_item.source,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.ANIME.value,
            season__user=user,
        ).exists()
        return (
            MediaTypes.ANIME.value if uses_anime_tracking else MediaTypes.SEASON.value
        )

    def _remove_rating(self, payload, user, ids, media_type):
        """Remove rating from a movie or TV instance.

        Only removes ratings from existing instances; does not create new instances.
        """
        from app.models import Sources

        tmdb_id = ids.get("tmdb_id")
        if not tmdb_id:
            logger.warning("Cannot remove rating: no TMDB ID found")
            return

        if media_type == MediaTypes.MOVIE.value:
            try:
                movie_metadata = app.providers.tmdb.movie(tmdb_id)
            except Exception as exc:
                logger.warning(
                    "Failed to fetch movie metadata for Plex rating removal: %s",
                    exception_summary(exc),
                )
                return

            movie_item, _ = get_or_create_item_across_buckets(
                user=user,
                media_id=tmdb_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                defaults={
                    "title": movie_metadata["title"],
                    "image": movie_metadata["image"],
                },
            )

            # Only remove rating from existing instances
            movie_instance = select_preferred_activity_entry(
                app.models.Movie.objects.filter(item=movie_item, user=user),
            )

            if movie_instance:
                if movie_instance.score is not None:
                    movie_instance.score = None
                    movie_instance.save(update_fields=["score"])
                logger.info("Removed movie rating from Plex webhook")
            else:
                logger.debug("No movie instance found for Plex rating removal")

        elif media_type == MediaTypes.TV.value:
            if self._apply_flat_anime_rating(user, tmdb_id, None):
                return
            try:
                tv_metadata = app.providers.tmdb.tv(tmdb_id)
            except Exception as exc:
                logger.warning(
                    "Failed to fetch TV metadata for Plex rating removal: %s",
                    exception_summary(exc),
                )
                return

            tv_item = self._find_existing_tracked_tv_item(user, ids, tmdb_id)
            if tv_item is None:
                tv_item = find_item_across_buckets(
                    media_id=tmdb_id,
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.TV.value,
                )
            if tv_item is None:
                tv_item, _ = app.models.Item.objects.get_or_create(
                    media_id=tmdb_id,
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.TV.value,
                    defaults={
                        "title": tv_metadata["title"],
                        "image": tv_metadata["image"],
                    },
                )
            logger.info(
                "Using TV rating removal item: %s (library bucket=%s)",
                tv_item.title,
                tv_item.library_media_type or "default",
            )

            # Only remove rating from existing instances
            tv_instance = app.models.TV.objects.filter(
                item=tv_item,
                user=user,
            ).first()

            if tv_instance:
                if tv_instance.score is not None:
                    tv_instance.score = None
                    tv_instance.save(update_fields=["score"])
                logger.info("Removed TV rating from Plex webhook")
            else:
                logger.debug("No TV instance found for Plex rating removal")
        elif media_type == MediaTypes.SEASON.value:
            from app.services import metadata_resolution

            season_number = self._resolve_season_number(payload)
            if season_number is None:
                logger.warning("Cannot remove season rating: no season number found")
                return
            if self._apply_flat_anime_rating(user, tmdb_id, None, season_number):
                return

            # Only remove from an existing tracked season; never create one.
            season_instance = metadata_resolution.find_tracked_season(
                user,
                tmdb_id,
                Sources.TMDB.value,
                season_number,
            )
            if season_instance:
                if season_instance.score is not None:
                    season_instance.score = None
                    season_instance.save(update_fields=["score"])
                logger.info("Removed season rating from Plex webhook")
            else:
                logger.debug("No season instance found for Plex rating removal")
        else:
            logger.debug("Rating removal not supported for media type: %s", media_type)

    def _process_media(self, payload, user, ids):
        """Route processing based on media type, extracting season/episode for TV."""
        media_type = self._get_media_type(payload)
        if not media_type:
            logger.debug("Ignoring unsupported media type")
            return None

        logger.info("Received Plex webhook for media_type=%s", media_type)

        if media_type == MediaTypes.TV.value:
            # Extract season/episode from Plex payload
            season_number, episode_number = self._extract_season_episode_from_payload(
                payload,
            )
            correction = getattr(self, "_episode_parent_correction", None)
            if correction and correction.corrected_item.source != Sources.TMDB.value:
                return self._process_corrected_episode(payload, user, correction)
            reference = getattr(self, "_active_match_reference", None)
            target = external_references.reference_target(reference, source=Sources.TMDB.value)
            if target and target.media_type == MediaTypes.EPISODE.value:
                season_number = target.season_number
                episode_number = target.episode_number
            else:
                season_number, episode_number = external_references.map_episode_coordinates(
                    reference,
                    season_number,
                    episode_number,
                )
            routing = {} if self._payload_numbering_is_tvdb() else {"allow_title_fallback": False}
            return self._process_tv(
                payload, user, ids, season_number, episode_number, **routing,
            )
        if media_type == MediaTypes.MOVIE.value:
            return self._process_movie(payload, user, ids)
        return None

    @staticmethod
    def _corrected_episode_season(user, show_id, season_number):
        seasons = app.models.Season.objects.filter(
            user=user, related_tv__user=user, related_tv__item_id=show_id,
            item__season_number=season_number,
        ).filter(
            Q(item__episode_order_id=F("related_tv__active_episode_order_id"))
            | Q(item__episode_order__isnull=True, related_tv__active_episode_order__isnull=True),
        ).select_related("item", "related_tv")
        candidates = list(seasons[:2])
        return candidates[0] if len(candidates) == 1 else None

    @cached_provider_reads()
    def _process_corrected_episode(self, payload, user, correction):
        season_number, episode_number = external_references.map_episode_coordinates(
            correction, *self._extract_season_episode_from_payload(payload),
        )
        season = self._corrected_episode_season(user, correction.corrected_item_id, season_number)
        if season is None or episode_number is None:
            return None
        parent = season.item
        episode_bucket = parent.library_media_type
        if episode_bucket == MediaTypes.SEASON.value:
            episode_bucket = MediaTypes.EPISODE.value
        episode = app.models.Item.objects.filter(
            media_type=MediaTypes.EPISODE.value, source=parent.source, media_id=parent.media_id,
            season_number=season_number, episode_number=episode_number,
            episode_order_id=parent.episode_order_id, library_media_type=episode_bucket,
        ).first()
        if episode is None:
            return None
        if self.record_episode_play(user, episode, season, season.related_tv, payload) is False:
            return None
        return episode

    def record_episode_play(self, user, episode_item, season_instance, tv_instance, payload):
        """Resolve a held receipt only after its corrected parent yields the exact episode."""
        correction = getattr(self, "_episode_parent_correction", None)
        event = getattr(self, "_source_event", None)
        if not correction or not event:
            return super().record_episode_play(user, episode_item, season_instance, tv_instance, payload)
        with state_transaction(user.pk):
            locked = {
                ref.pk: ref for ref in ExternalReference.objects.select_for_update()
                .filter(user=user, pk__in=(correction.pk, event.reference_id)).order_by("pk")
            }
            parent, child = locked.get(correction.pk), locked.get(event.reference_id)
            if (
                parent is None or child is None
                or parent.review_status != ReviewStatus.CORRECTED
                or parent.episode_mapping != correction.episode_mapping
                or parent.corrected_item_id != correction.corrected_item_id
                or external_references.reference_target(parent) is None
                or child.review_status in (ReviewStatus.CORRECTED, ReviewStatus.IGNORED)
            ):
                return False
            if child.review_status == ReviewStatus.NEEDS_REVIEW:
                coordinates = external_references.map_episode_coordinates(
                    parent, *self._extract_season_episode_from_payload(payload),
                )
                if (
                    tv_instance.item_id != parent.corrected_item_id
                    or coordinates != (episode_item.season_number, episode_item.episode_number)
                ):
                    return False
                child.review_status = ReviewStatus.RESOLVED
                child.matched_item = episode_item
                child.save(update_fields=["review_status", "matched_item", "updated_at"])
            return super().record_episode_play(user, episode_item, season_instance, tv_instance, payload)

    def _remember_plex_reference(
        self,
        payload,
        user,
        *,
        matched_item=None,
        needs_review=False,
    ):
        """Persist webhook source identities without replacing decisions."""
        metadata = payload.get("Metadata") or {}
        media_type = self._get_media_type(payload)
        scope = external_references.plex_source_account(
            getattr(self, "_source_plex_account", None),
            payload=payload,
        )
        identities = []
        if media_type == MediaTypes.TV.value and metadata.get("type") == "episode":
            episode_identity = external_references.plex_identity(metadata)
            show_identity = external_references.plex_identity(metadata, show=True)
            if episode_identity:
                identities.append((episode_identity, MediaTypes.EPISODE.value, matched_item))
            if show_identity:
                show_item = matched_item
                if matched_item is not None:
                    show_item = app.models.Item.objects.filter(
                        media_id=matched_item.media_id,
                        source=Sources.TMDB.value,
                        media_type=MediaTypes.TV.value,
                    ).first()
                identities.append((show_identity, MediaTypes.TV.value, show_item))
        elif media_type in (MediaTypes.MOVIE.value, MediaTypes.TV.value):
            identity = external_references.plex_identity(
                metadata,
                show=media_type == MediaTypes.TV.value,
            )
            if identity:
                identities.append((identity, media_type, matched_item))
        for (namespace, identity), identity_type, item in identities:
            external_references.save_observation(
                user,
                "plex",
                scope,
                namespace,
                identity,
                identity_type,
                matched_item=item,
                metadata=metadata,
                needs_review=needs_review,
            )

    def _is_supported_event(self, event_type):
        return event_type in (
            "media.scrobble",
            "media.play",
            "media.resume",
            "media.pause",
            "media.stop",
            "media.rate",
        )

    def _resolve_plex_server(self, user, payload):
        """Return (plex_account, server_uri) for API callbacks, or (None, None)."""
        plex_account = getattr(self, "_source_plex_account", None) or getattr(
            user,
            "plex_account",
            None,
        )
        if not plex_account or not plex_account.plex_token:
            logger.debug("No Plex account found for API callback")
            return None, None

        # Get server URI from payload or account
        plex_uri = None
        server_info = payload.get("Server", {})
        if server_info:
            if isinstance(server_info, dict):
                plex_uri = server_info.get("uri") or server_info.get("Uri")
            elif isinstance(server_info, str):
                plex_uri = server_info

        if not plex_uri and plex_account.sections:
            for section in plex_account.sections:
                if isinstance(section, dict):
                    section_uri = section.get("uri")
                    if section_uri:
                        plex_uri = section_uri
                        break

        if not plex_uri:
            logger.debug("No Plex server URI found for API callback")
            return None, None

        return plex_account, plex_uri

    def _fetch_local_season_episode_count(self, user, payload):
        """Ask the Plex server how many episodes the played season really has.

        Used only when TMDB has no metadata for the season, so an otherwise
        unresolvable local-only season can still reach Completed.
        """
        parent_rating_key = (payload.get("Metadata") or {}).get("parentRatingKey")
        if not parent_rating_key:
            return None

        plex_account, plex_uri = self._resolve_plex_server(user, payload)
        if not plex_uri:
            return None

        try:
            metadata = plex_api.fetch_metadata(
                plex_account.plex_token,
                plex_uri,
                str(parent_rating_key),
            )
        except Exception as exc:
            logger.warning(
                "Failed to fetch season episode count from Plex API: %s",
                exception_summary(exc),
            )
            return None

        if not metadata:
            return None

        try:
            leaf_count = int(metadata.get("leafCount"))
        except (TypeError, ValueError):
            return None

        return leaf_count if leaf_count > 0 else None

    def _fetch_rating_from_plex_api(self, user, rating_key, payload):
        """Fetch user rating from Plex API as fallback if not in webhook payload."""
        plex_account, plex_uri = self._resolve_plex_server(user, payload)
        if not plex_uri:
            return None

        try:
            metadata = plex_api.fetch_metadata(
                plex_account.plex_token,
                plex_uri,
                str(rating_key),
            )
            if metadata:
                user_rating = metadata.get("userRating")
                logger.debug("Fetched user rating from Plex API")
                return user_rating
        except Exception as exc:
            logger.warning(
                "Failed to fetch rating from Plex API: %s",
                exception_summary(exc),
            )

        return None

    def _normalize_rating(
        self,
        rating_value,
        title: str | None = None,
        rating_source: str | None = None,
    ) -> float | None:
        """Normalize Plex rating values onto a 0-10 scale.

        Plex userRating values are typically on a 0-10 scale (even for 5-star UI).
        Some metadata sources may report 0-100, which we normalize down.
        """
        if rating_value in (None, ""):
            return None

        try:
            rating = float(rating_value)
        except (TypeError, ValueError):
            logger.warning("Invalid Plex rating received (non-numeric)")
            return None

        if rating < 0:
            logger.warning("Invalid Plex rating received (negative)")
            return None

        if rating_source in {"userRating", "user_rating", "payload_userRating"}:
            if rating <= RATING_SCALE_MAX:
                pass  # value already in the expected range
            elif rating <= RATING_PERCENTAGE_SCALE_MAX:
                rating /= 10
            else:
                logger.warning("Invalid Plex rating received (out of range)")
                return None
        elif rating <= RATING_HALF_SCALE_MAX:
            rating *= 2
        elif rating <= RATING_SCALE_MAX:
            pass  # value already in the expected range
        elif rating <= RATING_PERCENTAGE_SCALE_MAX:
            rating /= 10
        else:
            logger.warning("Invalid Plex rating received (out of range)")
            return None

        rating = round(rating, 1)
        if rating < 0 or rating > RATING_SCALE_MAX:
            logger.warning("Invalid Plex rating received (normalized out of range)")
            return None

        return rating

    def _is_valid_user(self, payload_user, payload, user):
        return self._get_user_rejection_reason(payload_user, payload, user) is None

    def _get_user_rejection_reason(self, payload_user, payload, user):
        source_usernames = getattr(self, "_source_plex_usernames", None)
        if source_usernames is not None:
            stored_usernames = source_usernames
            plex_account = getattr(self, "_source_plex_account", None)
        else:
            stored_usernames = {
                u.strip().casefold()
                for u in (user.plex_usernames or "").split(",")
                if u.strip()
            }
            plex_account = getattr(user, "plex_account", None)
            plex_username = str(
                getattr(plex_account, "plex_username", "") or ""
            ).strip()
            if plex_username:
                stored_usernames.add(plex_username.casefold())

        payload_usernames = extract_plex_webhook_usernames(payload)
        if payload_user:
            payload_usernames.add(payload_user)
        logger.debug(
            "Checking Plex webhook payload user against configured usernames",
        )

        if stored_usernames and payload_usernames.intersection(stored_usernames):
            return self._get_library_rejection_reason(payload, user)

        if source_usernames is not None:
            configured_usernames = (
                sorted(stored_usernames) if stored_usernames else ["<none>"]
            )
            payload_username_values = (
                sorted(payload_usernames) if payload_usernames else ["<none>"]
            )
            return (
                "payload user did not match the shared Plex identities "
                f"(payload_usernames={payload_username_values}, "
                f"configured_usernames={configured_usernames})"
            )

        payload_account_id = self._extract_payload_account_id(payload)
        connected_account_id = str(
            getattr(plex_account, "plex_account_id", "") or "",
        ).strip()
        if (
            payload_account_id
            and connected_account_id
            and payload_account_id == connected_account_id
        ):
            return self._get_library_rejection_reason(payload, user)

        configured_usernames = (
            sorted(stored_usernames) if stored_usernames else ["<none>"]
        )
        payload_username_values = (
            sorted(payload_usernames) if payload_usernames else ["<none>"]
        )
        return (
            "payload user/account did not match configured Plex identity "
            f"(payload_usernames={payload_username_values}, "
            f"payload_account_id={payload_account_id or '<none>'}, "
            f"configured_usernames={configured_usernames}, "
            f"connected_account_id={connected_account_id or '<none>'})"
        )

    def _extract_payload_username(self, payload):
        """Extract any alternate Plex username field from a webhook payload."""
        for value in (
            payload.get("user"),
            payload.get("owner"),
        ):
            if isinstance(value, str) and value.strip():
                return value.strip().lower()
        return None

    def _extract_payload_account_id(self, payload):
        """Extract Plex account id from webhook payload when available."""
        account = payload.get("Account", {}) or {}
        for key in ("id", "accountID", "accountId", "account_id"):
            value = account.get(key)
            if value is None:
                continue
            value = str(value).strip()
            if value:
                return value
        return None

    def _is_valid_library(self, payload, user):
        return self._get_library_rejection_reason(payload, user) is None

    def _get_library_rejection_reason(self, payload, user):
        is_shared = getattr(self, "_source_plex_usernames", None) is not None
        selected_libraries = (
            getattr(self, "_source_plex_libraries", None)
            if is_shared
            else user.plex_webhook_libraries
        )
        if selected_libraries is None or (not is_shared and not selected_libraries):
            return None

        machine_identifier = payload.get("Server", {}).get("uuid")
        section_id = payload.get("Metadata", {}).get("librarySectionID")
        if not machine_identifier or not section_id:
            logger.debug(
                "Rejecting Plex webhook event because library info is missing while library filtering is enabled.",
            )
            return (
                "library filtering is enabled but the webhook payload is missing "
                "Server.uuid or Metadata.librarySectionID"
            )

        payload_library = f"{machine_identifier}::{section_id}"
        logger.debug(
            "Checking Plex webhook payload library against configured libraries",
        )
        if payload_library in selected_libraries:
            return None

        return (
            f"payload library {payload_library} is not selected "
            f"(selected_libraries={sorted(selected_libraries)})"
        )

    def _is_played(self, payload):
        return payload["event"] == "media.scrobble"

    def _get_media_type(self, payload):
        media_type = payload["Metadata"].get("type")
        if not media_type:
            return None

        return self.MEDIA_TYPE_MAPPING.get(media_type.title())

    def _get_rating_media_type(self, payload):
        """Resolve a media type for media.rate events.

        Plex rates shows and seasons directly, but the shared MEDIA_TYPE_MAPPING
        deliberately omits them: other events (scrobble/play) must not treat a
        show or season as a playable item. Ratings are the only path where they
        map to a trackable Floppy row.
        """
        metadata_type = (
            ((payload.get("Metadata") or {}).get("type") or "").strip().lower()
        )
        if metadata_type == "show":
            return MediaTypes.TV.value
        if metadata_type == "season":
            return MediaTypes.SEASON.value
        return self._get_media_type(payload)

    def _played_season_number(self, payload):
        """Return the season being played, for episode or season payloads.

        An episode's ``index`` is the episode number, so only ``parentIndex``
        names its season; a season payload's own ``index`` is the season.
        """
        metadata = payload.get("Metadata") or {}
        if metadata.get("type") == "season":
            return self._resolve_season_number(payload)
        season_number, _episode_number = self._extract_season_episode_from_payload(
            payload,
        )
        return season_number

    def _resolve_season_number(self, payload):
        """Return the season number for a Plex season payload."""
        metadata = payload.get("Metadata") or {}
        for value in (metadata.get("index"), metadata.get("parentIndex")):
            try:
                if value is not None:
                    return int(value)
            except (TypeError, ValueError):
                continue

        match = re.search(
            r"season\s+(\d+)",
            str(metadata.get("title") or ""),
            re.IGNORECASE,
        )
        if match:
            return int(match.group(1))
        return None

    def _get_media_title(self, payload):
        """Get media title from payload."""
        title = None

        media_type = self._get_media_type(payload)

        if media_type == MediaTypes.TV.value:
            series_name = payload["Metadata"].get("grandparentTitle")
            season_number = payload["Metadata"].get("parentIndex")
            episode_number = payload["Metadata"].get("index")
            if season_number is not None and episode_number is not None:
                title = f"{series_name} S{season_number:02d}E{episode_number:02d}"
            else:
                title = series_name or payload["Metadata"].get("title")

        elif media_type == MediaTypes.MOVIE.value:
            title = payload["Metadata"].get("title")

        elif media_type == MediaTypes.MUSIC.value:
            metadata = payload.get("Metadata", {})
            artist = metadata.get("grandparentTitle")
            track = metadata.get("title")
            title = f"{artist} - {track}" if artist and track else track or artist

        return title

    def _extract_series_title(self, payload):
        """Extract TV series title from Plex payload."""
        if self._get_media_type(payload) == MediaTypes.TV.value:
            return payload.get("Metadata", {}).get("grandparentTitle")
        return None

    def _extract_series_year(self, payload):
        """Return the show's first-air year from a Plex payload.

        Episode payloads carry the episode's air date in ``year`` and
        ``originallyAvailableAt`` and a season's ``year`` is the season's, so
        only the show-level fields count (issues #1239, #1279).
        """
        metadata = payload.get("Metadata") or {}
        kind = metadata.get("type")
        if kind == "episode":
            value = metadata.get("grandparentOriginallyAvailableAt") or metadata.get(
                "grandparentYear",
            )
        elif kind == "season":
            value = metadata.get("parentYear")
        elif kind == "show":
            value = metadata.get("originallyAvailableAt") or metadata.get("year")
        else:
            value = None
        return str(value).split("-", 1)[0] if value else None

    def _extract_external_ids(self, payload):
        metadata = payload.get("Metadata", {})
        guids = metadata.get("Guid", [])
        if not guids:
            single_guid = metadata.get("guid")
            if single_guid:
                guids = [{"id": single_guid}]

        ids = {
            "tmdb_id": None,
            "imdb_id": None,
            "tvdb_id": None,
            "plex_guid": None,
            "anidb_id": None,
        }
        # The modern Plex agent gives an episode its own tvdb:// id, which can
        # equal an unrelated series' TVDB id (Medabots S3E25 is TVDB episode
        # 220181, the series id of Norwegian Cozy). The legacy agent's
        # com.plexapp.agents.thetvdb://<series>/<season>/<episode> names the show.
        ids["tvdb_is_episode"] = False

        logger.debug("Extracting external IDs from %d GUIDs", len(guids))

        def extract_hama_anidb_id(guid_value):
            """Extract the AniDB ID from a Hama agent GUID string."""
            if not guid_value:
                return None

            guid_lower = guid_value.lower()
            if "hama://anidb-" not in guid_lower:
                return None

            match = re.search(r"anidb-(\d+)", guid_lower)
            if match:
                return match.group(1)
            return None

        for guid in guids:
            guid_value = guid.get("id") if isinstance(guid, dict) else guid
            if not guid_value:
                continue

            guid_lower = guid_value.lower()

            if ids["anidb_id"] is None:
                anidb_id = extract_hama_anidb_id(guid_value)
                if anidb_id:
                    ids["anidb_id"] = anidb_id
                    logger.debug("Found AniDB ID in Plex GUIDs")

            if ids["plex_guid"] is None and guid_lower.startswith("plex://"):
                ids["plex_guid"] = guid_value.split("plex://", 1)[1]
                logger.debug("Found Plex GUID in payload")

            # Priority 1: Explicitly labeled IMDB or 'tt' prefix anywhere
            if ids["imdb_id"] is None:
                imdb_id = self._extract_imdb_id(guid_value)
                if imdb_id:
                    ids["imdb_id"] = imdb_id
                    logger.debug("Found IMDB ID in Plex GUIDs")
                    if "imdb" in guid_lower:
                        continue

            # Priority 2: TMDB
            if ids["tmdb_id"] is None and (
                "tmdb" in guid_lower or "themoviedb" in guid_lower
            ):
                tmdb_id = self._extract_numeric_guid_id(guid_value)
                if tmdb_id:
                    # If it looks like an IMDB ID (7+ digits) and we don't
                    # have an IMDB ID yet, be skeptical of treating it as
                    # TMDB — but discard it rather than coining an IMDB ID
                    # from it: renaming it to "tt<n>" invents an identifier
                    # in a different namespace that could collide with an
                    # unrelated real IMDB entry. See issue #1239.
                    if (
                        int(tmdb_id) > LIKELY_IMDB_NUMERIC_ID_THRESHOLD
                        and ids["imdb_id"] is None
                    ):
                        logger.debug(
                            "Discarding large TMDB-style GUID; too ambiguous "
                            "to trust as a show ID",
                        )
                    else:
                        ids["tmdb_id"] = tmdb_id
                        logger.debug("Found TMDB ID in Plex GUIDs")

            # Priority 3: TVDB
            if ids["tvdb_id"] is None and (
                "tvdb" in guid_lower or "thetvdb" in guid_lower
            ):
                tvdb_id = self._extract_numeric_guid_id(guid_value)
                if tvdb_id:
                    ids["tvdb_id"] = tvdb_id
                    ids["tvdb_is_episode"] = metadata.get(
                        "type"
                    ) == "episode" and guid_lower.startswith("tvdb://")
                    logger.debug("Found TVDB ID in Plex GUIDs")

            if all(
                ids.get(key)
                for key in ("tmdb_id", "imdb_id", "tvdb_id", "plex_guid", "anidb_id")
            ):
                break

        return ids

    def _extract_numeric_guid_id(self, guid_value):
        """Extract the first numeric identifier from a Plex GUID string."""
        cleaned = guid_value.split("?", 1)[0]
        if "://" in cleaned:
            cleaned = cleaned.split("://", 1)[1]
        cleaned = cleaned.lstrip("/")
        if "/" in cleaned:
            cleaned = cleaned.split("/", 1)[0]

        match = re.search(r"\d+", cleaned)
        return match.group(0) if match else None

    def _extract_imdb_id(self, guid_value):
        """Extract IMDB ID from a Plex GUID string."""
        match = re.search(r"tt\d+", guid_value)
        return match.group(0) if match else None

    def _extract_music_ids(self, metadata):
        """Extract MusicBrainz IDs from a Plex track payload."""
        guids = metadata.get("Guid", [])
        if not guids:
            single_guid = metadata.get("guid")
            if single_guid:
                guids = [{"id": single_guid}]

        ids = {}
        for guid in guids:
            guid_value = guid.get("id") or ""
            guid_lower = guid_value.lower()
            uuid = self._extract_uuid(guid_value)

            if "musicbrainz" in guid_lower or "mbid" in guid_lower:
                if "recording" in guid_lower or "track" in guid_lower:
                    ids.setdefault("musicbrainz_recording", uuid or guid_value)
                elif "release-group" in guid_lower or "release_group" in guid_lower:
                    ids.setdefault("musicbrainz_release_group", uuid or guid_value)
                elif "release" in guid_lower or "album" in guid_lower:
                    ids.setdefault("musicbrainz_release", uuid or guid_value)
                elif "artist" in guid_lower:
                    ids.setdefault("musicbrainz_artist", uuid or guid_value)
                else:
                    ids.setdefault("musicbrainz_recording", uuid or guid_value)

        return ids

    def _extract_uuid(self, value):
        """Extract UUID from a string."""
        match = re.search(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            value,
        )
        return match.group(0) if match else None

    @staticmethod
    def _server_uuid(payload):
        """Return the Plex server's machine identifier from a webhook payload."""
        server = payload.get("Server")
        return server.get("uuid") if isinstance(server, dict) else None

    def _audiobook_routing(self, payload, user):
        """Decide how a Plex music scrobble should be handled.

        Returns "book" to track it as an audiobook, "music_no_lookup" to keep
        it as music but skip the MusicBrainz search, or None for normal music.
        """
        plex_account = self._plex_account(user)
        if not plex_account:
            return None

        metadata = payload.get("Metadata", {}) or {}
        kind = plex_account.content_kind(
            self._server_uuid(payload),
            metadata.get("librarySectionID"),
        )

        if kind == plex_audiobooks.CONTENT_KIND_AUDIOBOOK:
            return "book"

        # A webhook fires per track, so only spend the album lookup when the
        # single track in hand already looks like a chapter.
        if not plex_audiobooks.track_looks_like_audiobook(metadata):
            return None

        if kind == plex_audiobooks.CONTENT_KIND_MUSIC:
            return "music_no_lookup"
        return "book" if self._confirm_audiobook_album(payload, user) else None

    def _confirm_audiobook_album(self, payload, user):
        """Confirm an auto-detected audiobook by scoring its whole album.

        Uses the same section hint the history importer applies, so a
        borderline album in an audiobook library can't import as a book and
        then have its live scrobbles recorded as music.
        """
        album, tracks = self._fetch_audiobook_album(payload, user)
        if not album:
            return False
        return plex_audiobooks.is_audiobook_album(
            album,
            tracks,
            section_hint=self._section_audiobook_hint(payload, user),
        )

    def _section_audiobook_hint(self, payload, user):
        """Return whether the payload's Plex library looks like audiobooks."""
        section = self._cached_section(payload, user)
        if not section:
            return False
        return plex_audiobooks.is_music_section(
            section,
        ) and plex_audiobooks.section_audiobook_hint(section)

    def _cached_section(self, payload, user):
        """Return the cached Plex section the payload's library belongs to."""
        plex_account = self._plex_account(user)
        if not plex_account:
            return None
        metadata = payload.get("Metadata", {}) or {}
        return plex_api.find_cached_section(
            plex_account.sections,
            self._server_uuid(payload),
            metadata.get("librarySectionID"),
        )

    def _plex_account(self, user):
        """Return the Plex account this event should be attributed to."""
        return getattr(self, "_source_plex_account", None) or getattr(
            user,
            "plex_account",
            None,
        )

    def _fetch_audiobook_album(self, payload, user):
        """Return (album metadata, tracks) for the played track's album."""
        metadata = payload.get("Metadata", {}) or {}
        album_key = metadata.get("parentRatingKey") or metadata.get("parentKey")
        if not album_key:
            return None, []
        album_key = str(album_key).rsplit("/", 1)[-1]

        plex_account = self._plex_account(user)
        if not plex_account or not plex_account.plex_token:
            return None, []

        # Rating keys are only unique within a server, so the album must be
        # fetched from the server the event came from. A Plex webhook's Server
        # block carries a uuid but no uri, so _resolve_plex_server's fallback
        # would pick whichever section is cached first — the wrong server on a
        # multi-server account. Match the uuid, and prefer the section's own
        # access token, which a server shared by another user requires.
        plex_uri, plex_token = plex_api.connection_for_machine(
            plex_account.sections,
            self._server_uuid(payload),
            plex_account.plex_token,
            metadata.get("librarySectionID"),
        )
        if not plex_uri:
            plex_account, plex_uri = self._resolve_plex_server(user, payload)
            if not plex_account or not plex_uri:
                return None, []
            plex_token = plex_account.plex_token

        try:
            album = plex_api.fetch_metadata(plex_token, plex_uri, album_key)
            tracks = plex_api.fetch_children(plex_token, plex_uri, album_key)
        except plex_api.PlexClientError as exc:
            logger.debug(
                "Could not fetch Plex album for audiobook webhook: %s",
                exception_summary(exc),
            )
            return None, []
        return album, tracks

    def _process_audiobook_scrobble(self, payload, user):
        """Update the book tracking a Plex audiobook after a chapter plays."""
        if not getattr(user, "book_enabled", False):
            logger.debug(
                "Ignoring Plex audiobook webhook because book tracking is disabled",
            )
            return None

        album, tracks = self._fetch_audiobook_album(payload, user)
        if not album:
            return None

        plex_account = self._plex_account(user)
        book = plex_audiobook_sync.upsert_plex_audiobook(
            user,
            album,
            tracks,
            machine_identifier=self._server_uuid(payload),
            account_id=plex_account.id if plex_account else None,
        )
        if book is None:
            return None
        logger.info(
            "Processed Plex audiobook event (status=%s progress=%s)",
            book.status,
            book.progress,
        )
        return book

    def _build_music_event(self, payload, user):
        """Build a normalized music playback event from Plex payload."""
        metadata = payload.get("Metadata", {}) or {}
        played_at = self._get_played_at(payload) or self._event_now()
        duration_ms = metadata.get("duration")
        try:
            duration_ms = int(duration_ms) if duration_ms is not None else None
        except (TypeError, ValueError):
            duration_ms = None
        track_number = metadata.get("index")
        try:
            track_number = int(track_number) if track_number is not None else None
        except (TypeError, ValueError):
            track_number = None

        return music_scrobble.MusicPlaybackEvent(
            user=user,
            artist_name=metadata.get("grandparentTitle"),
            album_title=metadata.get("parentTitle"),
            track_title=metadata.get("title") or "Unknown Track",
            track_number=track_number,
            duration_ms=duration_ms,
            plex_rating_key=metadata.get("ratingKey"),
            external_ids=self._extract_music_ids(metadata),
            completed=payload.get("event") == "media.scrobble",
            played_at=played_at,
            defer_cover_prefetch=bool(payload.get("_import_batch")),
        )

    def _payload_numbering_is_tvdb(self):
        """Plex numbers episodes the TVDB way; a user's correction is TMDB's."""
        reference = getattr(self, "_active_match_reference", None)
        return not (
            reference is not None
            and reference.review_status
            == external_references.ExternalReferenceReviewStatus.CORRECTED
            and external_references.reference_target(reference, source=Sources.TMDB.value)
        )

    def _extract_season_episode_from_payload(self, payload):
        """Extract season and episode numbers from Plex payload."""
        metadata = payload.get("Metadata", {})
        season_number = metadata.get("parentIndex")
        episode_number = metadata.get("index")

        # Convert to int if they exist
        try:
            season_number = int(season_number) if season_number is not None else None
            episode_number = int(episode_number) if episode_number is not None else None
        except (ValueError, TypeError):
            return None, None

        return season_number, episode_number

    def _queue_collection_metadata_update(self, payload, user, item):
        """Queue collection metadata update task for Plex webhook."""
        # Get Plex account
        plex_account = getattr(self, "_source_plex_account", None) or getattr(
            user,
            "plex_account",
            None,
        )
        if not plex_account or not plex_account.plex_token:
            logger.debug("No Plex account found, skipping collection update")
            return

        # Extract rating key from payload
        metadata = payload.get("Metadata", {})
        rating_key = metadata.get("ratingKey") or metadata.get("ratingkey")
        if not rating_key:
            logger.debug(
                "No rating key found in Plex payload, skipping collection update"
            )
            return

        # Get server URI - try multiple methods, prioritizing known-good sources
        plex_uri = None

        # Method 1: Try to get from Server info in payload (most reliable from webhook)
        server_info = payload.get("Server", {})
        if server_info:
            if isinstance(server_info, dict):
                plex_uri = server_info.get("uri") or server_info.get("Uri")
            elif isinstance(server_info, str):
                plex_uri = server_info

        # Method 2: Use Plex account sections (known to work, already tested)
        if not plex_uri and plex_account.sections:
            # Get first section's URI
            for section in plex_account.sections:
                if isinstance(section, dict):
                    section_uri = section.get("uri")
                    if section_uri:
                        plex_uri = section_uri
                        break

        # Method 3: Try to get from Plex resources API
        if not plex_uri:
            try:
                resources = plex_api.list_resources(plex_account.plex_token)
                for resource in resources:
                    connections = resource.get("connections", [])
                    if connections:
                        # Use first connection
                        if isinstance(connections[0], dict):
                            plex_uri = connections[0].get("uri")
                        else:
                            plex_uri = connections[0]
                        if plex_uri:
                            break
            except Exception as exc:
                logger.debug(
                    "Failed to get Plex URI from resources API: %s",
                    exception_summary(exc),
                )

        # Method 4: Last resort - try Player addresses (may not be server URI)
        if not plex_uri:
            player_info = payload.get("Player", {})
            if player_info and isinstance(player_info, dict):
                # Prefer localAddress over publicAddress for local connections
                plex_uri = player_info.get("localAddress") or player_info.get(
                    "publicAddress"
                )

        if not plex_uri:
            logger.warning(
                "No Plex server URI found for collection update after checking payload, sections, and resources API.",
            )
            return

        # Normalize URI to ensure it has a scheme
        # If URI is just an IP address or hostname without scheme, add http://
        if plex_uri and not plex_uri.startswith(("http://", "https://")):
            # Prefer localAddress for local connections (usually http)
            # publicAddress might be remote, but default to http for compatibility
            plex_uri = f"http://{plex_uri}"
            logger.debug(
                "Normalized Plex URI for collection update: %s", safe_url(plex_uri)
            )

        # Queue the collection metadata update task
        try:
            tasks.update_collection_metadata_from_plex_webhook.delay(
                user.id,
                item.id,
                str(rating_key),
                plex_uri,
                plex_account.plex_token,
            )
            logger.info("Queued collection metadata update from Plex webhook")
        except Exception as exc:
            logger.warning(
                "Failed to queue collection metadata update from Plex webhook: %s",
                exception_summary(exc),
                exc_info=True,
            )
