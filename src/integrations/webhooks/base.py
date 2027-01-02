import hashlib
import logging
import re
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime
from http import HTTPStatus

import requests
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

import app
from app import fork_services_play_dedupe as play_dedupe
from app import live_playback
from app.log_safety import exception_summary
from app.models import MediaTypes, ProviderMetadataStatus, Sources, Status
from app.models.item import stored_bucket
from app.providers import tvmaze
from app.providers.services import ProviderAPIError, cached_provider_reads
from app.services.completion import select_preferred_activity_entry
from app.services.episode_coordinates import InvalidEpisodeCoordinateError
from integrations import episode_remap, external_references
from integrations.matching import split_title_country, split_title_year, title_matches
from integrations.webhooks import anime_mappings, write_policy

logger = logging.getLogger(__name__)

# `_handle_anime` matched an anime mapping but the episode falls outside the
# mapped MAL entry (absolute numbering, or a cour boundary). The show is still
# anime, so callers must not fall through to a plain TV row: doing so tracks it
# in both libraries at once (discussion #967).
ANIME_EPISODE_REFUSED = object()

# Bounds the per-candidate show lookups a title tie can cost.
MAX_SEASON_TIEBREAK_CANDIDATES = 5
# A merged file holds a few episodes; a wider range is bad metadata.
MAX_MERGED_EPISODE_SPAN = 10


def _is_transient_provider_error(error):
    """Return whether a provider failure is worth retrying the webhook for.

    A 404 or other client error is an answer (e.g. an episode-level TMDB id);
    a timeout, rate limit, or server error says nothing about the id.
    """
    if isinstance(error, requests.exceptions.RequestException):
        return True
    if not isinstance(error, ProviderAPIError):
        return False
    status = error.status_code
    return (
        status is None
        or status in (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS)
        or status >= HTTPStatus.INTERNAL_SERVER_ERROR
    )


class BaseWebhookProcessor:
    """Base class for webhook processors."""

    # Short label recorded on `Media.entry_source`/`MoviePlay.entry_source`/
    # `Episode.entry_source` for rows this processor creates. Subclasses set
    # their provider name.
    SOURCE_LABEL = ""

    MEDIA_TYPE_MAPPING = {
        "Episode": MediaTypes.TV.value,
        "Movie": MediaTypes.MOVIE.value,
    }
    # True when an episode payload's TVDB/IMDb ids name the episode itself
    # (Jellyfin, Emby). See `_find_tv_media_id(episode_ids=...)`. A processor
    # that only knows this per payload sets ``ids["tvdb_is_episode"]`` instead.
    TV_IDS_ARE_EPISODE_LEVEL = False

    # Structured result of this run, logged by the worker so a delayed event
    # can be followed from receipt to persisted row. Subclasses overwrite it
    # at each decision point; see docs/architecture/webhook-delivery.md.
    outcome = "skipped"

    def process_payload(self, payload, user):
        """Process webhook payload."""
        raise NotImplementedError

    def _set_outcome(self, outcome):
        """Record this run's structured outcome for the worker's log line."""
        self.outcome = outcome

    def _playback_reference_scope(self, payload, scope, identity):
        server, profile = scope
        metadata = {}
        if self.SOURCE_LABEL == "plex":
            source_account = f"{server}::{profile}"
        else:
            media_source_id = payload.get("MediaSourceId") or (
                payload.get("PlaybackInfo") or {}
            ).get("MediaSourceId")
            if (
                isinstance(media_source_id, str)
                and media_source_id
                and media_source_id != str(identity[1])
            ):
                # Only keep an opaque version key. Plugins may use paths or URLs as source IDs.
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", media_source_id):
                    media_source_id = (
                        "hash:"
                        + hashlib.sha256(
                            media_source_id.encode("utf-8", errors="surrogatepass")
                        ).hexdigest()
                    )
                metadata["media_source_id"] = media_source_id
            source_account = external_references.server_account_scope(
                profile, server, media_source_id=metadata.get("media_source_id", "")
            )
        return source_account, metadata

    def _stored_playback_reference(self, user, payload, scope, identity, media_type):
        if not scope or not identity:
            return None
        source_account, _ = self._playback_reference_scope(payload, scope, identity)
        return external_references.lookup_reference(
            user, self.SOURCE_LABEL, source_account, *identity, media_type,
            include_show_for_episode=False,
        )

    def _remember_playback_target(self, user, payload, scope, identity, media_type, target):
        if not getattr(target, "pk", None) or not scope or not identity:
            return
        source_account, metadata = self._playback_reference_scope(payload, scope, identity)
        external_references.save_observation(
            user, self.SOURCE_LABEL, source_account, *identity, media_type,
            matched_item=target, metadata=metadata,
        )

    def _retain_playback(
        self, user, payload, scope, identity, media_type, *, allow_held=False,
    ):
        self._source_event = None
        if (
            not scope
            or not identity
            or media_type not in {"movie", "episode"}
            or not self._is_played(payload)
        ):
            return True
        server, profile = scope
        source_account, metadata = self._playback_reference_scope(payload, scope, identity)
        reference = external_references.save_observation(
            user,
            self.SOURCE_LABEL,
            source_account,
            *identity,
            media_type,
            metadata=metadata,
        )
        self._source_event = external_references.retain_playback_event(
            reference,
            account_key=profile,
            server_key=server,
            event_id=None,
            delivery_id=getattr(self, "_event_id", "") or "",
            occurred_at=self._get_played_at(payload) or self._event_now(),
        )
        if (
            self._source_event.status != "uncertain"
            or reference.review_status == "ignored"
            or (reference.review_status == "needs_review" and not allow_held)
        ):
            return False
        return not reference.sourceplaybackevent_set.filter(
            status="deleted",
            occurred_at=self._source_event.occurred_at,
        ).exists()

    def _claim_playback(self):
        from integrations.models import SourcePlaybackEvent

        event = getattr(self, "_source_event", None)
        if not event:
            return True
        observation = SourcePlaybackEvent.objects.filter(
            pk=event.pk, reference_id=event.reference_id, user_id=event.user_id
        )
        reference = external_references.lock_playback_references(observation).get(
            event.reference_id
        )
        if not reference or reference.review_status in {"ignored", "needs_review"}:
            return False
        return observation.filter(status="uncertain").update(status="applying")

    def _save_movie_state(self, movie, *, played):
        event = getattr(self, "_source_event", None)
        with transaction.atomic():
            if played and not self._claim_playback():
                return
            movie.save()
            if event and played:
                play = app.models.MoviePlay.objects.create(
                    movie=movie, end_date=movie.end_date, entry_source=self.SOURCE_LABEL
                )
                external_references.bind_source_play(event, play)

    def _event_now(self):
        """Return when this event happened, to the minute, for a new play.

        Inside the worker that is the HTTP receipt time, not the processing
        time: a redelivered or backlogged event runs late, and dating its play
        by the clock would put it outside the duplicate-play window of the
        original and save a second play (see webhook-delivery.md,
        "Redelivery"). Outside the worker there is no receipt time.
        """
        event_ts = getattr(self, "_event_ts", None)
        if event_ts is not None:
            try:
                moment = datetime.fromtimestamp(event_ts, tz=UTC)
            except (OverflowError, OSError, TypeError, ValueError):
                moment = None
            if moment is not None:
                return moment.replace(second=0, microsecond=0)
        return timezone.now().replace(second=0, microsecond=0)

    def _get_played_at(self, payload):
        """Extract played-at timestamp if provided by the payload."""
        metadata = payload.get("Metadata", {}) or {}
        ts = (
            metadata.get("viewedAt")
            or metadata.get("lastViewedAt")
            or payload.get("viewedAt")
        )
        try:
            ts_int = int(ts)
        except (TypeError, ValueError):
            return None

        played_at = datetime.fromtimestamp(ts_int, tz=UTC)
        return timezone.localtime(played_at)

    def _is_supported_event(self, event_type):
        """Check if event type is supported."""
        raise NotImplementedError

    def _is_played(self, payload):
        """Check if media is marked as played."""
        raise NotImplementedError

    def _is_unplayed(self, _payload):
        """Check if media is marked as unplayed."""
        return False

    def _is_manual_mark(self, _payload):
        """Check if the event is a user toggling watched state, not a playback.

        A manual mark for something already watched is agreement, not a
        rewatch. It is also what our own watched-state push echoes back as,
        stamped with the push time, so the play-time dedupe cannot catch it.
        """
        return False

    def _playback_rating_key(self, _payload):
        """Return the server's own item key, as stored in Now Playing state."""
        return

    def _should_record(
        self,
        event,
        *,
        played,
        position_seconds,
        duration_seconds=None,
    ):
        """Check this integration's write policy before touching tracking rows.

        See integrations/webhooks/write_policy.py.
        """
        return write_policy.should_record(
            self.SOURCE_LABEL,
            event,
            played=played,
            position_seconds=position_seconds,
            duration_seconds=duration_seconds,
        )

    def _extract_external_ids(self, payload):
        """Extract external IDs from payload."""
        raise NotImplementedError

    def _get_media_type(self, payload):
        """Get media type from payload."""
        raise NotImplementedError

    def _get_media_title(self, payload):
        """Get media title from payload."""
        raise NotImplementedError

    def _extract_season_episode_from_payload(self, payload):
        """Extract season and episode numbers from payload.

        Override in subclasses if payload structure differs.
        Returns (season_number, episode_number) or (None, None) if not found.
        """
        return None, None

    def _payload_numbering_is_tvdb(self):
        """Return whether payload season/episode numbers follow TVDB, not TMDB.

        Override in subclasses whose clients number episodes the TVDB way.
        """
        return False

    def _extract_series_title(self, payload):
        """Extract TV series title from payload for title-based TMDB search.

        Override in subclasses if payload structure differs.
        Returns series title string or None if not found.
        """
        return

    def _merged_episode_offsets(self, payload):
        """Return offsets of the later episodes held by a merged file.

        Jellyfin and Emby name a file such as S03E11E12 by its first episode
        (``IndexNumber``) and report the last one as ``IndexNumberEnd``.
        """
        item = payload.get("Item")
        if not isinstance(item, dict):
            return range(0)
        try:
            span = int(item.get("IndexNumberEnd")) - int(item.get("IndexNumber"))
        except (TypeError, ValueError):
            return range(0)
        if not 0 < span <= MAX_MERGED_EPISODE_SPAN:
            return range(0)
        return range(1, span + 1)

    @contextmanager
    def _merged_episode(self, payload):
        """Yield the payload for a later episode of a merged file.

        The provider ids name the first episode only, and a playback receipt
        can be claimed by one play only, so neither applies to the others.
        """
        event = getattr(self, "_source_event", None)
        self._source_event = None
        try:
            yield {**payload, "Item": {**payload["Item"], "ProviderIds": {}}}
        finally:
            self._source_event = event

    def _apply_merged_targets(self, user, target, season, payload):
        """Apply a stored episode target's playback to the rest of its file."""
        from app.services.unwatch import retract_watch

        if target.episode_order_id:
            self._apply_merged_order_targets(user, target, payload)
            return

        for offset in self._merged_episode_offsets(payload):
            number = target.episode_number + offset
            with self._merged_episode(payload) as part:
                if season is None:
                    item = app.models.Item.objects.filter(
                        media_id=target.media_id,
                        source=target.source,
                        media_type=MediaTypes.EPISODE.value,
                        library_media_type=target.library_media_type,
                        episode_order_id=target.episode_order_id,
                        season_number=target.season_number,
                        episode_number=number,
                    ).first()
                    if item:
                        retract_watch(user, item)
                    continue
                try:
                    item = season.get_episode_item(number)
                except InvalidEpisodeCoordinateError:
                    logger.warning(
                        "Merged file reaches past the season at episode %s", number
                    )
                    return
                self.record_episode_play(user, item, season, season.related_tv, part)

    def _apply_merged_order_targets(self, user, target, payload):
        """Map later episodes from air-order positions, as a first delivery does.

        Episodes that sit together in the file need not sit together in a
        custom episode order, so the stored target's number cannot be offset.
        """
        from app.providers.episode_orders import fetch_order
        from integrations.episode_orders import apply_targets, resolve_incoming

        offsets = self._merged_episode_offsets(payload)
        if not offsets:
            return
        order = target.episode_order
        source = None
        if order.provider == Sources.TMDB.value:
            rows = fetch_order(order.provider, order.series_id, "aired", user=user)
            source = next(
                (
                    row
                    for row in rows["episodes"]
                    if str(row["provider_episode_id"]) == target.provider_episode_id
                ),
                None,
            )
        if source is None:
            logger.warning("No air-order position for the merged file's first episode")
            return
        watched_at = None
        if self._is_played(payload):
            watched_at = self._get_played_at(payload) or self._event_now()
        for offset in offsets:
            targets = resolve_incoming(
                user,
                order.series_id,
                order.provider,
                source["season_number"],
                source["episode_number"] + offset,
                integration=type(self).__name__,
            )
            if targets:
                apply_targets(
                    user,
                    targets,
                    watched_at=watched_at,
                    unplayed=self._is_unplayed(payload),
                )

    def _process_stored_playback(self, reference, target, payload, user):
        from app.services.unwatch import retract_watch
        from integrations.imports.trakt import _retained_season

        with cached_provider_reads(), transaction.atomic():
            current = type(reference).objects.select_for_update().get(pk=reference.pk)
            if external_references.reference_target(current) != target:
                return None
            if target.media_type == MediaTypes.MOVIE.value:
                return self._apply_stored_movie(user, target, payload)
            if self._is_unplayed(payload):
                retract_watch(user, target)
                if target.media_type == MediaTypes.EPISODE.value:
                    self._apply_merged_targets(user, target, None, payload)
                return None
            if target.media_type == MediaTypes.ANIME.value and reference.media_type == "movie":
                event = getattr(self, "_source_event", None)
                if self._is_played(payload):
                    self._record_mapped_anime(user, target, 1, 1, payload, event)
                return target
            if target.media_type == MediaTypes.EPISODE.value:
                season = _retained_season(user.pk, target)
                if season is None:
                    return None
                self.record_episode_play(user, target, season, season.related_tv, payload)
                self._apply_merged_targets(user, target, season, payload)
                self._queue_collection_metadata_update_for_tv(payload, user, season.related_tv.item)
                return target
        return None

    def _process_media(self, payload, user, ids):
        """Route processing based on media type."""
        media_type = self._get_media_type(payload)
        if not media_type:
            logger.debug("Ignoring unsupported media type")
            return None

        logger.info("Received webhook for media_type=%s", media_type)

        if media_type == MediaTypes.TV.value:
            return self._process_tv(payload, user, ids)
        if media_type == MediaTypes.MOVIE.value:
            return self._process_movie(payload, user, ids)
        return None

    def _process_tv(
        self, payload, user, ids, season_number=None, episode_number=None, *,
        allow_title_fallback=True,
    ):
        """Process TV episode webhook.

        Args:
            payload: Webhook payload
            user: User instance
            ids: Extracted external IDs
            season_number: Season number from payload (optional, will be extracted if None)
            episode_number: Episode number from payload (optional, will be extracted if None)
        """
        from app.services import metadata_resolution as _metadata_resolution

        anidb_id = ids.get("anidb_id")
        if user.anime_enabled and anidb_id:
            mapping_data = anime_mappings.fetch_mapping_data()
            resolved_episode = episode_number
            if resolved_episode is None:
                _, resolved_episode = self._extract_season_episode_from_payload(payload)
            mal_id = None
            mal_episode_number = None
            if not resolved_episode:
                logger.warning(
                    "No episode number found for AniDB ID: %s",
                    anidb_id,
                )
            else:
                mal_id, mal_episode_number = anime_mappings.get_mal_id_from_anidb(
                    mapping_data,
                    anidb_id,
                    resolved_episode,
                )
            if resolved_episode and not mal_id:
                logger.info(
                    "AniDB ID %s not found in mapping, falling through to TV processing",
                    anidb_id,
                )
            elif resolved_episode:
                # An AniDB id names the exact MAL cour. It must not also decide
                # the library shape: that follows the user's Anime Provider and
                # is sticky once a show has a home. Plex/HAMA sends an anidb id
                # with no TMDB/TVDB guid, so backfill a franchise identity from
                # the same mapping before the routing decision can run.
                if not ids.get("tmdb_id") and not ids.get("tvdb_id"):
                    ids, season_number, episode_number = self._backfill_ids_from_mal(
                        mapping_data,
                        mal_id,
                        ids,
                        mal_episode_number,
                        season_number,
                        episode_number,
                    )

                # With no franchise identity - before or after the backfill -
                # the grouped decision has nothing to resolve or classify, so
                # the mapping's flat entry is the only shape available.
                home_kind = None
                defer_to_grouped = False
                if ids.get("tmdb_id") or ids.get("tvdb_id"):
                    anime_home = self._find_existing_anime_home(
                        user,
                        ids.get("tmdb_id"),
                        ids.get("tvdb_id"),
                    )
                    home_kind = anime_home[0] if anime_home else None
                    defer_to_grouped = home_kind == "grouped" or (
                        home_kind is None
                        and _metadata_resolution.prefers_grouped_anime(user)
                    )
                if defer_to_grouped:
                    logger.info(
                        "AniDB ID %s maps to MAL %s, but this show's Anime home "
                        "is grouped (existing home=%s). Routing it through the "
                        "normal grouped-anime decision instead of a flat row.",
                        anidb_id,
                        mal_id,
                        home_kind or "none",
                    )
                else:
                    logger.info(
                        "Detected anime via AniDB ID: %s. Matching MAL ID: %s, Episode: %d",
                        anidb_id,
                        mal_id,
                        mal_episode_number,
                    )
                    anime_outcome = self._handle_anime(
                        mal_id,
                        mal_episode_number,
                        payload,
                        user,
                    )
                    if anime_outcome is ANIME_EPISODE_REFUSED:
                        # No MAL entry covers this episode. Fall through so a
                        # later mapping or the grouped fallback can take it,
                        # rather than dropping the scrobble silently.
                        logger.info(
                            "MAL %s refused episode %s; falling through to the "
                            "normal routing decision",
                            mal_id,
                            mal_episode_number,
                        )
                    elif anime_outcome:
                        return None

        series_title = self._extract_series_title(payload)
        payload_season = (
            season_number
            if season_number is not None
            else self._extract_season_episode_from_payload(payload)[0]
        )
        media_id, found_season, found_episode = self._find_tv_media_id(
            ids,
            series_title=series_title,
            allow_title_fallback=allow_title_fallback,
            season_number=payload_season,
            episode_ids=self.TV_IDS_ARE_EPISODE_LEVEL,
            user=user,
            raise_transient=True,
        )
        if not media_id:
            logger.warning("No matching TMDB ID found for TV show")
            return None

        # Use season/episode from parameters if provided, otherwise from lookup
        season_number = season_number or found_season
        episode_number = episode_number or found_episode

        # If we still don't have season/episode, try to get from payload
        if season_number is None or episode_number is None:
            season_number, episode_number = self._extract_season_episode_from_payload(
                payload,
            )

        if season_number is None or episode_number is None:
            logger.warning(
                "Could not determine season/episode numbers for webhook payload",
            )
            return None

        # Pull TMDB metadata; if the TMDB ID is actually episode-level, fall back to
        # TVDB/IMDB to resolve the show ID instead of erroring and losing the scrobble.
        tv_metadata = None
        try:
            tv_metadata = app.providers.tmdb.tv_with_seasons(media_id, [season_number])
        except Exception as exc:
            if _is_transient_provider_error(exc):
                # The show id may well be right; TMDB just did not answer.
                # Guessing by title here recorded watches on unrelated
                # same-title shows (#1279). Let the webhook task retry.
                logger.warning(
                    "TMDB unavailable loading show %s season %s; retrying the "
                    "webhook: %s",
                    media_id,
                    season_number,
                    exception_summary(exc),
                )
                raise
            # A missing season is omitted from the payload rather than
            # returned as a 404, so this failure is never season-shaped and
            # re-requesting the root TV payload would not help.
            logger.warning(
                "Failed tmdb.tv_with_seasons for season %s: %s",
                season_number,
                exception_summary(exc),
            )

            # If TMDB lookup failed, try resolving the show via TVDB/IMDB and retry.
            fallback_media_id = None
            if ids.get("tmdb_id") and (ids.get("tvdb_id") or ids.get("imdb_id")):
                alt_ids = dict(ids)
                alt_ids["tmdb_id"] = None
                fallback_media_id, alt_season, alt_episode = self._find_tv_media_id(
                    alt_ids,
                    episode_ids=self.TV_IDS_ARE_EPISODE_LEVEL,
                    user=user,
                    raise_transient=True,
                )

                if fallback_media_id:
                    media_id = fallback_media_id
                    season_number = season_number or alt_season
                    episode_number = episode_number or alt_episode
                    self._remember_tvdb_override(media_id, ids)
                    try:
                        tv_metadata = app.providers.tmdb.tv_with_seasons(
                            media_id,
                            [season_number],
                        )
                        logger.info("Recovered TMDB lookup using TVDB/IMDB mapping")
                    except Exception as fallback_exc:  # pragma: no cover - defensive
                        logger.warning(
                            "Fallback tmdb.tv_with_seasons failed: %s",
                            exception_summary(fallback_exc),
                        )
                        fallback_media_id = None  # Mark as failed so title search runs

            # Last resort: search by title if all ID-based lookups failed
            if allow_title_fallback and not fallback_media_id and not tv_metadata:
                series_title = self._extract_series_title(payload)
                if series_title:
                    logger.info(
                        "Attempting title-based TMDB search for webhook payload"
                    )
                    try:
                        media_id = self._resolve_tv_by_title(
                            series_title,
                            self._extract_series_year(payload),
                            season_number=season_number,
                        )
                        if media_id:
                            tv_metadata = app.providers.tmdb.tv_with_seasons(
                                media_id,
                                [season_number],
                            )
                            logger.info("Recovered TMDB lookup using title search")
                    except Exception as search_exc:
                        logger.warning(
                            "Title-based search failed: %s",
                            exception_summary(search_exc),
                        )

        if not tv_metadata:
            logger.warning("All TMDB lookup attempts failed for webhook show payload")
            return None

        if self._should_recover_tv_show_from_external_ids(
            payload,
            ids,
            media_id,
            tv_metadata,
        ):
            alt_ids = dict(ids)
            alt_ids["tmdb_id"] = None
            fallback_media_id, alt_season, alt_episode = self._find_tv_media_id(
                alt_ids,
                series_title=series_title,
                allow_title_fallback=True,
                season_number=season_number,
                episode_ids=self.TV_IDS_ARE_EPISODE_LEVEL,
                user=user,
                raise_transient=True,
            )
            if fallback_media_id:
                media_id = fallback_media_id
                season_number = season_number or alt_season
                episode_number = episode_number or alt_episode
                self._remember_tvdb_override(media_id, ids)
                try:
                    tv_metadata = app.providers.tmdb.tv_with_seasons(
                        media_id,
                        [season_number],
                    )
                    logger.info(
                        "Recovered TMDB lookup after suspicious raw TMDB match: TMDB show %s",
                        media_id,
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning(
                        "Recovery tmdb.tv_with_seasons failed for show %s: %s",
                        media_id,
                        exc,
                    )
                    return None
        elif (
            ids.get("tvdb_id")
            and not self.TV_IDS_ARE_EPISODE_LEVEL
            and not ids.get("tvdb_is_episode")
            and not self._extract_payload_tmdb_id(payload)
            and str(tv_metadata.get("tvdb_id") or "") != str(ids["tvdb_id"])
        ):
            self._remember_tvdb_override(media_id, ids)
            try:
                tv_metadata = app.providers.tmdb.tv_with_seasons(
                    media_id,
                    [season_number],
                )
                logger.info(
                    "Rebuilt TMDB TV metadata using preferred TVDB ID for show %s",
                    media_id,
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(
                    "Preferred TVDB TMDB lookup refresh failed for show %s: %s",
                    media_id,
                    exc,
                )

        tvdb_id = tv_metadata.get("tvdb_id") if tv_metadata else None
        # Existing tracking wins over the current provider preference. A user
        # who switches Anime Provider still expects later episodes of a show
        # they already track to land on that show, not to open a second home
        # under the new provider. This is the same rule the importers apply
        # through `AnimeRouteResolver`.
        existing_anime_home = (
            self._find_existing_anime_home(user, media_id, tvdb_id)
            if user.anime_enabled
            else None
        )

        # A TVDB-numbered payload can name a season TMDB also has but fills
        # differently (TVDB Medabots S2E1 is TMDB S1E27), which the
        # missing-season remap never sees. Lookups keyed by TVDB keep the
        # payload's numbers; everything filed under the TMDB show uses these.
        tmdb_season, tmdb_episode = season_number, episode_number
        translated = None
        if self._payload_numbering_is_tvdb():
            try:
                translated = episode_remap.remap_via_anibridge(
                    anime_mappings.fetch_mapping_data(),
                    media_id,
                    season_number,
                    episode_number,
                    {"tvdb_id": tvdb_id},
                    lambda season: self._load_tmdb_season(media_id, season),
                )
            except Exception as exc:  # pragma: no cover - defensive network guard
                logger.warning(
                    "Failed to fetch anime mappings for TVDB numbering: %s",
                    exception_summary(exc),
                )
                translated = None
            if translated is not None:
                tmdb_season, tmdb_episode, _ = translated
                logger.info(
                    "Translated TVDB-numbered episode %s S%sE%s to TMDB S%sE%s",
                    media_id,
                    season_number,
                    episode_number,
                    tmdb_season,
                    tmdb_episode,
                )
        tvdb_coord_kwargs = (
            {"tvdb_coordinates": (season_number, episode_number)}
            if translated is not None
            else {}
        )

        prefers_grouped_anime = _metadata_resolution.prefers_grouped_anime(user)

        grouped_anime_match = None
        existing_tv_item = (
            self._find_existing_tracked_tv_item(
                user, ids, media_id,
                preferred_library_media_type=MediaTypes.ANIME.value,
            )
            if user.anime_enabled else None
        )
        if (
            user.anime_enabled
            and prefers_grouped_anime
            and not (existing_anime_home and existing_anime_home[0] == "flat")
            and not (
                existing_tv_item
                and existing_tv_item.library_media_type != MediaTypes.ANIME.value
                and (
                    self._tv_row_has_history(user, existing_tv_item)
                    or not app.models.TV.objects.filter(
                        user=user, item=existing_tv_item, entry_source="jellyseerr",
                    ).exists()
                )
            )
        ):
            grouped_anime_match = self._classify_grouped_anime(tv_metadata)
            if grouped_anime_match is not None and grouped_anime_match.is_grouped_anime:
                logger.info(
                    "Detected grouped anime via exact Anime-IDs match: TMDB %s",
                    media_id,
                )
                return self._handle_tv_episode(
                    media_id,
                    tmdb_season,
                    tmdb_episode,
                    payload,
                    user,
                    library_media_type=MediaTypes.ANIME.value,
                    grouped_anime_match=grouped_anime_match,
                    **tvdb_coord_kwargs,
                )

        if user.anime_enabled:
            anime_route_refused = False
            # A stray TV-bucket row (e.g. one a Plex show rating created) must
            # not take episodes from a show the user tracks as flat MAL anime.
            # Nor may a bare Seerr request take them from a user who keeps anime
            # as MAL titles (#1598).
            # A row with its own episode history is real tracking and keeps them.
            if (
                existing_tv_item
                and existing_tv_item.library_media_type != MediaTypes.ANIME.value
                and not self._tv_row_has_history(user, existing_tv_item)
                and (
                    (existing_anime_home and existing_anime_home[0] == "flat")
                    or (
                        not prefers_grouped_anime
                        and app.models.TV.objects.filter(
                            user=user,
                            item=existing_tv_item,
                            entry_source="jellyseerr",
                        ).exists()
                    )
                )
            ):
                existing_tv_item = None
            if existing_tv_item:
                logger.info(
                    "Routing episode to existing TV tracking item instead of flat "
                    "anime mapping: %s (library bucket=%s)",
                    existing_tv_item.title,
                    existing_tv_item.library_media_type or "default",
                )
                return self._handle_tv_episode(
                    media_id,
                    tmdb_season,
                    tmdb_episode,
                    payload,
                    user,
                    library_media_type=existing_tv_item.library_media_type or None,
                    **tvdb_coord_kwargs,
                )

            link_sources = [
                (
                    "stored TMDB",
                    *self._get_mal_id_from_provider_links(
                        Sources.TMDB.value,
                        media_id,
                        tmdb_season,
                        tmdb_episode,
                    ),
                ),
                (
                    "stored TVDB",
                    *self._get_mal_id_from_provider_links(
                        Sources.TVDB.value,
                        tvdb_id,
                        season_number,
                        episode_number,
                    ),
                ),
            ]
            for mapping_source, mal_id, mapped_episode in link_sources:
                if not mal_id:
                    continue
                logger.info(
                    "Detected anime episode via %s mapping: MAL ID %s, Episode: %d",
                    mapping_source,
                    mal_id,
                    mapped_episode,
                )
                anime_outcome = self._handle_anime(
                    mal_id,
                    mapped_episode,
                    payload,
                    user,
                )
                if anime_outcome is ANIME_EPISODE_REFUSED:
                    # A later mapping may cover this episode (next cour), so
                    # keep looking; remember the refusal in case none do.
                    anime_route_refused = True
                    continue
                if anime_outcome:
                    return None

            # The AniBridge mapping is keyed by TVDB show. When TMDB carries no
            # TVDB external id, resolve one rather than skipping the lookup:
            # otherwise a TMDB-only anime routes to the flat library only when
            # some other user on this instance happened to watch it first and
            # seeded the shared provider-link cache, and the shape is sticky.
            mapping_tvdb_id = tvdb_id
            if not mapping_tvdb_id and app.providers.tvdb.enabled():
                try:
                    mapping_tvdb_id = (
                        app.providers.tmdb.resolve_tvdb_id_for_tmdb_show(
                            media_id,
                            tv_metadata,
                        )
                    )
                except Exception as exc:  # pragma: no cover - defensive guard
                    logger.warning(
                        "Failed TVDB id resolution for show %s: %s",
                        media_id,
                        exception_summary(exc),
                    )
                    mapping_tvdb_id = None

            mapping_data = anime_mappings.fetch_mapping_data()
            mapping_sources = []
            if anidb_id:
                # The client named the exact cour; prefer it over inferring one
                # from a TVDB season and episode number.
                mapping_sources.append(
                    (
                        "AniDB",
                        *anime_mappings.get_mal_id_from_anidb(
                            mapping_data,
                            anidb_id,
                            episode_number,
                        ),
                    ),
                )
            mapping_sources.append(
                (
                    "TVDB",
                    *anime_mappings.get_mal_id_from_tvdb(
                        mapping_data,
                        mapping_tvdb_id,
                        season_number,
                        episode_number,
                    ),
                ),
            )
            # TMDB numbers some shows differently from TVDB (one long season
            # where TVDB has three), so an episode in TMDB numbering needs the
            # TMDB side of the mapping too (#1598). A payload with no TVDB id
            # can only be TMDB-numbered, so TMDB is asked first.
            if not self._payload_numbering_is_tvdb() or translated is not None:
                tmdb_source = (
                    "TMDB",
                    *anime_mappings.get_mal_id_from_series(
                        mapping_data,
                        "tmdb",
                        media_id,
                        tmdb_season,
                        tmdb_episode,
                    ),
                )
                if ids.get("tvdb_id"):
                    mapping_sources.append(tmdb_source)
                else:
                    mapping_sources.insert(len(mapping_sources) - 1, tmdb_source)
            for mapping_source, mal_id, mapped_episode in mapping_sources:
                if not mal_id:
                    continue
                logger.info(
                    "Detected anime episode via %s mapping: MAL ID %s, Episode: %d",
                    mapping_source,
                    mal_id,
                    mapped_episode,
                )
                anime_outcome = self._handle_anime(
                    mal_id,
                    mapped_episode,
                    payload,
                    user,
                )
                if anime_outcome is ANIME_EPISODE_REFUSED:
                    # A later mapping may cover this episode (next cour), so
                    # keep looking; remember the refusal in case none do.
                    anime_route_refused = True
                    continue
                if anime_outcome:
                    return None

            if self._try_route_tvdb_anime(
                payload,
                user,
                media_id,
                episode_number,
                tv_metadata,
                # Reuse the id resolved above rather than resolving twice.
                mapping_tvdb_id or tvdb_id,
            ):
                return None

            anime_home = existing_anime_home
            if anime_home is not None:
                home_kind, home_item = anime_home
                if home_kind == "grouped":
                    logger.info(
                        "Routing episode to existing grouped-anime tracking: %s",
                        home_item.title,
                    )
                    return self._handle_tv_episode(
                        media_id,
                        tmdb_season,
                        tmdb_episode,
                        payload,
                        user,
                        library_media_type=MediaTypes.ANIME.value,
                        **tvdb_coord_kwargs,
                    )
                logger.warning(
                    "Dropping episode for TMDB %s S%sE%s: this show is tracked "
                    "in the Anime library as MAL %s, but no MAL entry covers "
                    "this episode. Not creating a TV-library row.",
                    media_id,
                    season_number,
                    episode_number,
                    home_item.media_id,
                )
                return None

            if not prefers_grouped_anime:
                # The user prefers flat MAL rows, but no MAL entry took this
                # episode. Keeping it in the Anime library matters more than
                # keeping the preferred shape, so fall back to grouping rather
                # than letting the show leak into TV Shows.
                grouped_anime_match = self._classify_grouped_anime(tv_metadata)
                if (
                    grouped_anime_match is not None
                    and grouped_anime_match.is_grouped_anime
                ):
                    logger.info(
                        "No MAL entry covered TMDB %s S%sE%s; storing it as "
                        "grouped anime rather than in the TV library",
                        media_id,
                        season_number,
                        episode_number,
                    )
                    return self._handle_tv_episode(
                        media_id,
                        tmdb_season,
                        tmdb_episode,
                        payload,
                        user,
                        library_media_type=MediaTypes.ANIME.value,
                        grouped_anime_match=grouped_anime_match,
                        **tvdb_coord_kwargs,
                    )

            if anime_route_refused:
                logger.warning(
                    "Dropping episode for TMDB %s S%sE%s: an anime mapping "
                    "matched this show but no MAL entry covers this episode. "
                    "Not creating a TV-library row.",
                    media_id,
                    season_number,
                    episode_number,
                )
                return None

        logger.info(
            "Detected TV episode via TMDB ID: %s, Season: %d, Episode: %d",
            media_id,
            season_number,
            episode_number,
        )
        # Record a decisive "not anime" verdict as the `tv` bucket. An empty
        # bucket means nobody decided - typically the Anime-IDs snapshot failed
        # to load - and stays eligible for later reclassification. Conflating
        # the two lets the classifier silently overrule a settled verdict.
        classified_not_anime = (
            grouped_anime_match is not None
            and not grouped_anime_match.is_grouped_anime
        )
        return self._handle_tv_episode(
            media_id,
            tmdb_season,
            tmdb_episode,
            payload,
            user,
            library_media_type=MediaTypes.TV.value if classified_not_anime else None,
            **tvdb_coord_kwargs,
        )

    def _backfill_ids_from_mal(
        self,
        mapping_data,
        mal_id,
        ids,
        mal_episode_number,
        season_number,
        episode_number,
    ):
        """Derive a TMDB/TVDB identity for a payload that carries only an AniDB id.

        Plex/HAMA identifies an episode as `anidb-<id>` and nothing else, so the
        grouped-anime decision has nothing to resolve or classify. The pinned
        mapping already answers this: `_handle_anime` reads the same reverse
        entries to write provider links after the fact. Reading them first lets
        every payload reach the one routing decision instead of an AniDB-only
        shortcut past it.

        Returns the (possibly enriched) ids plus the season and episode numbers
        to use. When no entry carries a franchise identity, everything is
        returned unchanged: there is no TMDB/TVDB identity for this MAL entry,
        so a flat row is the only shape the mapping can express.
        """
        entries = anime_mappings.find_entries_for_mal_id(mapping_data, mal_id)
        entry = next(
            (e for e in entries if e.get("tvdb_id") and e.get("season_number")),
            None,
        ) or next((e for e in entries if e.get("tvdb_id") or e.get("tmdb_id")), None)
        if entry is None:
            logger.info(
                "No TMDB/TVDB identity in the mapping for MAL %s; the flat Anime "
                "row is the only shape available for this payload",
                mal_id,
            )
            return ids, season_number, episode_number

        ids = dict(ids)
        for key in ("tvdb_id", "tmdb_id"):
            if entry.get(key):
                ids[key] = str(entry[key])

        # `episode_offset` is the source-to-MAL offset, so the show's episode is
        # the MAL episode plus the offset. It only pairs with a known season.
        if entry.get("season_number") is not None:
            season_number = entry["season_number"]
            episode_number = mal_episode_number + (entry.get("episode_offset") or 0)

        logger.info(
            "Derived franchise identity for MAL %s from the anime mapping: "
            "tvdb=%s tmdb=%s season=%s episode=%s",
            mal_id,
            ids.get("tvdb_id"),
            ids.get("tmdb_id"),
            season_number,
            episode_number,
        )
        return ids, season_number, episode_number

    def _has_existing_tv_tracking(self, media_id, tvdb_id=None):
        """Return whether the TMDB/TVDB show is already tracked locally."""
        media_id = str(media_id)

        if app.models.Item.objects.filter(
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            media_id=media_id,
        ).exists():
            return True

        if app.models.ItemProviderLink.objects.filter(
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.TV.value,
            provider_media_id=media_id,
        ).exists():
            return True

        return bool(
            tvdb_id not in (None, "")
            and app.models.ItemProviderLink.objects.filter(
                provider=Sources.TVDB.value,
                provider_media_type=MediaTypes.TV.value,
                provider_media_id=str(tvdb_id),
            ).exists()
        )

    def _classify_grouped_anime(self, tv_metadata):
        """Return the grouped-anime verdict for a show, or None when unknown.

        Returns None both when the show is not anime and when the Anime-IDs
        snapshot could not be loaded; grouping is fail-closed on load failure
        so the ordinary TV path still records progress.
        """
        from app.services import grouped_anime

        snapshot = grouped_anime.UNSET
        if getattr(self, "_grouped_anime_mapping_loaded", False):
            snapshot = self._grouped_anime_snapshot
        return grouped_anime.classify(tv_metadata, snapshot=snapshot)

    def _tmdb_season_available(self, tmdb_id, season_number):
        """Return whether TMDB can describe this season right now."""
        try:
            metadata = app.providers.tmdb.tv_with_seasons(str(tmdb_id), [season_number])
        except ProviderAPIError:
            return False
        return bool(metadata.get(f"season/{season_number}"))

    def _tv_row_has_history(self, user, tv_item):
        """Return whether the user's TV row for this show has any episode logged."""
        return app.models.Episode.objects.filter(
            related_season__related_tv__user=user,
            related_season__related_tv__item=tv_item,
        ).exists()

    def _find_existing_anime_home(self, user, tmdb_media_id, tvdb_id=None):
        """Return the user's existing Anime-library home for this show.

        See `metadata_resolution.find_existing_anime_home`; kept as a method so
        `PlexImporter` can keep calling it through its processor.
        """
        from app.services import metadata_resolution as _metadata_resolution

        return _metadata_resolution.find_existing_anime_home(
            user,
            tmdb_id=tmdb_media_id,
            tvdb_id=tvdb_id,
        )

    def _find_existing_tracked_tv_item(
        self,
        user,
        ids,
        tmdb_media_id,
        preferred_library_media_type=None,
    ):
        """Return a TV Item this user already tracks matching an incoming external ID.

        Returns None when nothing matches.

        Checked before creating a new TMDB-sourced item so that users who
        track a show via TVDB don't end up with a duplicate entry.
        """
        from django.db.models import Q

        tvdb_id = ids.get("tvdb_id")

        filters = Q()
        if tmdb_media_id:
            filters |= Q(
                provider=Sources.TMDB.value,
                provider_media_id=str(tmdb_media_id),
            )
        if tvdb_id:
            filters |= Q(
                provider=Sources.TVDB.value,
                provider_media_id=str(tvdb_id),
            )

        if filters:
            links = app.models.ItemProviderLink.objects.filter(
                filters,
                provider_media_type=MediaTypes.TV.value,
                item__media_type=MediaTypes.TV.value,
                item__tv__user=user,
            ).select_related("item")
            link = None
            if preferred_library_media_type:
                link = (
                    links.filter(
                        item__library_media_type=preferred_library_media_type,
                    )
                    .order_by("item_id")
                    .first()
                )
            if link is None:
                link = links.order_by("item_id").first()
            if link:
                return link.item

        # Direct match for manually-added TMDB/TVDB items without a cross-provider link
        direct_filters = Q()
        if tmdb_media_id:
            direct_filters |= Q(
                source=Sources.TMDB.value,
                media_id=str(tmdb_media_id),
            )
        if tvdb_id:
            direct_filters |= Q(
                source=Sources.TVDB.value,
                media_id=str(tvdb_id),
            )
        if direct_filters:
            direct_items = app.models.Item.objects.filter(
                direct_filters,
                media_type=MediaTypes.TV.value,
                tv__user=user,
            )
            if preferred_library_media_type:
                direct = (
                    direct_items.filter(
                        library_media_type=preferred_library_media_type,
                    )
                    .order_by("id")
                    .first()
                )
                if direct:
                    return direct
            direct = direct_items.order_by("id").first()
            if direct:
                return direct

        return None

    def _try_route_tvdb_anime(
        self,
        payload,
        user,
        media_id,
        episode_number,
        tv_metadata,
        tvdb_id,
    ):
        """Probe TVDB for Anime before falling back to a TV track."""
        if not user.anime_enabled or not app.providers.tvdb.enabled():
            return False

        if self._has_existing_tv_tracking(media_id, tvdb_id):
            return False

        resolved_tvdb_id = tvdb_id or app.providers.tmdb.resolve_tvdb_id_for_tmdb_show(
            media_id,
            tv_metadata,
        )
        if not resolved_tvdb_id:
            return False

        if self._has_existing_tv_tracking(media_id, resolved_tvdb_id):
            return False

        try:
            tvdb_metadata = app.providers.tvdb.tv(resolved_tvdb_id)
        except Exception as exc:  # pragma: no cover - defensive network guard
            logger.warning(
                "Failed TVDB anime probe for show %s via TVDB ID %s: %s",
                media_id,
                resolved_tvdb_id,
                exception_summary(exc),
            )
            return False

        if not app.providers.tvdb.series_has_anime_genre(
            resolved_tvdb_id,
            tv_data=tvdb_metadata,
        ):
            return False

        mal_id = (tvdb_metadata.get("provider_external_ids") or {}).get("mal_id")
        if not mal_id:
            logger.info(
                "TVDB anime probe matched show %s but no MAL ID was available",
                media_id,
            )
            return False

        logger.info(
            "Detected anime episode via TVDB genre probe: TVDB ID %s, MAL ID %s, Episode: %s",
            resolved_tvdb_id,
            mal_id,
            episode_number,
        )
        return self._handle_anime(mal_id, episode_number, payload, user)

    def _normalize_series_title(self, title):
        """Normalize series titles for loose webhook-vs-TMDB comparisons."""
        if not title:
            return None
        # NFKC so "Ranma \u00bd" and "Ranma1/2" compare equal (#2525).
        title_str = unicodedata.normalize("NFKC", str(title)[:500]).strip()
        title_str = re.sub(r"\s*\(\d{4}\)$", "", title_str).strip().casefold()
        # Providers also disagree on spacing and punctuation. NFKC turns a
        # vulgar fraction's slash into U+2044, which is a symbol, not punctuation.
        compact = "".join(
            char
            for char in title_str
            if char != "\u2044" and unicodedata.category(char)[0] not in "PZ"
        )
        return compact or title_str

    def _remember_tvdb_override(self, media_id, ids):
        """Persist a preferred TVDB ID for a resolved TMDB show when available."""
        tvdb_id = ids.get("tvdb_id")
        if (
            not media_id
            or not tvdb_id
            or self.TV_IDS_ARE_EPISODE_LEVEL
            or ids.get("tvdb_is_episode")
        ):
            return

        app.providers.tmdb.set_tvdb_id_override(media_id, tvdb_id)

    def _extract_payload_tmdb_id(self, payload):
        """Extract a raw TMDB ID directly from provider payload GUID fields."""
        metadata = payload.get("Metadata", {}) or {}
        guids = metadata.get("Guid", [])
        if not guids:
            single_guid = metadata.get("guid")
            if single_guid:
                guids = [{"id": single_guid}]

        for guid in guids:
            guid_value = guid.get("id") if isinstance(guid, dict) else guid
            if not guid_value:
                continue

            guid_lower = str(guid_value).lower()
            if "tmdb" not in guid_lower and "themoviedb" not in guid_lower:
                continue

            cleaned = str(guid_value).split("?", 1)[0]
            if "://" in cleaned:
                cleaned = cleaned.split("://", 1)[1]
            cleaned = cleaned.lstrip("/")
            if "/" in cleaned:
                cleaned = cleaned.split("/", 1)[0]

            match = re.search(r"\d+", cleaned)
            if match:
                return match.group(0)

        return None

    def _should_recover_tv_show_from_external_ids(
        self,
        payload,
        ids,
        media_id,
        tv_metadata,
    ):
        """Detect when a raw Plex TMDB GUID appears to map to the wrong show."""
        if not tv_metadata:
            return False

        raw_tmdb_id = self._extract_payload_tmdb_id(payload)
        if not raw_tmdb_id or str(media_id) != str(raw_tmdb_id):
            return False

        expected_tvdb_id = ids.get("tvdb_id")
        actual_tvdb_id = tv_metadata.get("tvdb_id")
        if (
            expected_tvdb_id
            and actual_tvdb_id
            and str(expected_tvdb_id) != str(actual_tvdb_id)
        ):
            logger.info(
                "TV metadata mismatch for raw TMDB ID %s: expected TVDB %s, got %s",
                media_id,
                expected_tvdb_id,
                actual_tvdb_id,
            )
            return True

        expected_title = self._normalize_series_title(
            self._extract_series_title(payload),
        )
        actual_title = self._normalize_series_title(tv_metadata.get("title"))
        if expected_title and actual_title and expected_title != actual_title:
            logger.info(
                "TV metadata mismatch for raw TMDB ID %s: expected title '%s', got '%s'",
                media_id,
                expected_title,
                actual_title,
            )
            return True

        return False

    def _user_tracks_movie(self, user, tmdb_id):
        """Whether the user already tracks this TMDB title as a movie."""
        if not tmdb_id:
            return False
        return app.models.Movie.objects.filter(
            user=user,
            item__source=Sources.TMDB.value,
            item__media_id=str(tmdb_id),
            item__media_type=MediaTypes.MOVIE.value,
        ).exists()

    def _process_movie(self, payload, user, ids):
        tmdb_id = ids["tmdb_id"]
        imdb_id = ids["imdb_id"]
        find_response = None

        # Try to detect anime first if user has anime enabled
        if user.anime_enabled:
            mapping_data = anime_mappings.fetch_mapping_data()
            mal_id = None
            source = None
            resolved_tmdb_id = tmdb_id

            if tmdb_id:
                mal_id = anime_mappings.get_mal_id_from_tmdb_movie(
                    mapping_data, tmdb_id
                )
                source = "TMDB"

            if not mal_id and imdb_id:
                mal_id = anime_mappings.get_mal_id_from_imdb(mapping_data, imdb_id)
                source = "IMDB"

            if not mal_id and imdb_id and not resolved_tmdb_id:
                try:
                    find_response = app.providers.tmdb.find(imdb_id, "imdb_id")
                except Exception as exc:  # pragma: no cover - defensive network guard
                    logger.warning(
                        "Failed TMDB lookup for movie IMDB ID %s: %s",
                        imdb_id,
                        exception_summary(exc),
                    )
                else:
                    movie_results = find_response.get("movie_results") or []
                    if movie_results:
                        resolved_tmdb_id = str(movie_results[0].get("id") or "")
                        if resolved_tmdb_id:
                            mal_id = anime_mappings.get_mal_id_from_tmdb_movie(
                                mapping_data,
                                resolved_tmdb_id,
                            )
                            source = "IMDB->TMDB"
                            tmdb_id = resolved_tmdb_id

            if mal_id:
                logger.info(
                    "Detected anime movie with MAL ID: %s (via %s)",
                    mal_id,
                    source,
                )
                # The user's own Movie tracking wins over MAL classification:
                # diverting would open a second, independent Anime record
                # for a title already tracked as a movie (#2284).
                if not self._user_tracks_movie(user, tmdb_id) and self._handle_anime(
                    mal_id, 1, payload, user
                ):
                    return None

        # Handle as regular movie
        if tmdb_id:
            logger.info("Detected movie via TMDB ID: %s", tmdb_id)
            return self._handle_movie(tmdb_id, payload, user)
        if imdb_id:
            logger.debug("No TMDB ID found, looking up via IMDB ID: %s", imdb_id)
            try:
                response = find_response or app.providers.tmdb.find(imdb_id, "imdb_id")
            except Exception as exc:  # pragma: no cover - defensive network guard
                logger.warning(
                    "Failed IMDB->TMDB lookup for movie %s: %s",
                    imdb_id,
                    exception_summary(exc),
                )
                return None

            if response.get("movie_results"):
                media_id = response["movie_results"][0]["id"]
                logger.info("Found matching TMDB ID: %s", media_id)
                return self._handle_movie(media_id, payload, user)
            logger.warning(
                "No matching TMDB ID found for IMDB ID: %s",
                imdb_id,
            )
            return None

        logger.warning("No TMDB or IMDB ID found for movie, skipping processing")
        return None

    def _find_local_tv_media_id(self, user, ids):
        """Return a tracked show's TMDB id from its stored external IDs.

        A webhook can know the show by TVDB/IMDb while TMDB is unreachable or
        simply did not return it from ``find``. If the user already tracks the
        show, its provider link is the answer and no provider request is needed.
        """
        tvdb_id = ids.get("tvdb_id")
        imdb_id = ids.get("imdb_id")
        if not tvdb_id and not imdb_id:
            return None

        filters = Q()
        if tvdb_id:
            filters |= Q(
                provider=Sources.TVDB.value,
                provider_media_id=str(tvdb_id),
            )
        if imdb_id:
            filters |= Q(
                provider=Sources.IMDB.value,
                provider_media_id=str(imdb_id),
            )

        linked_item_ids = app.models.ItemProviderLink.objects.filter(
            filters,
            provider_media_type=MediaTypes.TV.value,
            item__media_type=MediaTypes.TV.value,
            item__tv__user=user,
        ).values("item_id")

        direct_filter = Q()
        if imdb_id:
            direct_filter = Q(provider_external_ids__imdb_id=str(imdb_id))

        tmdb_item = (
            app.models.Item.objects.filter(
                Q(id__in=linked_item_ids) | direct_filter,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                tv__user=user,
            )
            .order_by("id")
            .first()
        )
        if tmdb_item:
            return str(tmdb_item.media_id)

        # A manually-tracked TVDB row can still carry the show's TMDB link.
        tmdb_link = (
            app.models.ItemProviderLink.objects.filter(
                provider=Sources.TMDB.value,
                provider_media_type=MediaTypes.TV.value,
                item_id__in=linked_item_ids,
                item__media_type=MediaTypes.TV.value,
                item__tv__user=user,
            )
            .order_by("item_id")
            .first()
        )
        return str(tmdb_link.provider_media_id) if tmdb_link else None

    def _find_tv_media_id(
        self,
        ids,
        series_title=None,
        allow_title_fallback=False,
        year=None,
        season_number=None,
        episode_ids=False,
        user=None,
        raise_transient=False,
        show_ids_only=False,
    ):
        """Find TV media ID from external IDs, with optional title search fallback.

        Args:
            ids: Dict of external IDs (tmdb_id, tvdb_id, imdb_id, anidb_id,
                tvmaze_id). Only Kodi populates tvmaze_id.
            series_title: Show title used for title-search fallback.
            allow_title_fallback: Enable title-search when all ID lookups fail.
            year: First-air year used to disambiguate title-search results.
            season_number: Played season, used only to break a title tie.
            episode_ids: The TVDB/IMDb ids name one episode, not a show. TMDB's
                find returns a bare show when an episode's TVDB id happens to
                equal an unrelated series' TVDB id (#876, #1312), so that hit
                is ignored and lookup moves on to the TVDB episode / title
                fallbacks.
            user: User whose existing library can satisfy a TVDB/IMDb lookup
                without a provider request.
            raise_transient: Re-raise a provider outage from the title search
                so a tracking caller retries instead of dropping the event.
                Live-playback helpers leave this off so a UI lookup cannot
                block the scrobble itself.
            show_ids_only: External IDs identify shows, never episodes.

        Returns:
            tuple: (media_id, season_number, episode_number)
        """
        ids = dict(ids)
        episode_ids = episode_ids or bool(ids.get("tvdb_is_episode"))
        if ids.get("tvmaze_id") and not (
            ids.get("tvdb_id") or ids.get("imdb_id") or ids.get("tmdb_id")
        ):
            try:
                resolved = tvmaze.external_ids(ids["tvmaze_id"])
            except Exception as exc:  # pragma: no cover - defensive network guard
                resolved = None
                logger.warning(
                    "TVMaze resolution failed for %s: %s",
                    ids["tvmaze_id"],
                    exception_summary(exc),
                )
            if resolved:
                ids["tvdb_id"] = resolved.get("tvdb_id")
                ids["imdb_id"] = resolved.get("imdb_id")

        # A show already in this user's library is known by its stored TVDB/IMDb
        # link. Prefer that over a provider request, which may be unavailable or
        # may not return a result even though the show is tracked (#1703).
        if user is not None and not episode_ids and not ids.get("tmdb_id"):
            local_media_id = self._find_local_tv_media_id(user, ids)
            if local_media_id:
                logger.info(
                    "Resolved TV show %s from the user's existing library link",
                    local_media_id,
                )
                return local_media_id, None, None

        # Try external IDs in order, respecting whether they identify a show or episode.
        for ext_id, ext_type in [
            (ids["tvdb_id"], "tvdb_id"),
            (ids["imdb_id"], "imdb_id"),
        ]:
            if ext_id:
                response = app.providers.tmdb.find(ext_id, ext_type)
                if not show_ids_only and response.get("tv_episode_results"):
                    candidates = response["tv_episode_results"]
                    if episode_ids and len(candidates) != 1:
                        logger.warning(
                            "Ignoring ambiguous episode identifier from TMDB find"
                        )
                        return None, None, None
                    result = candidates[0]
                    return (
                        result.get("show_id"),
                        result.get("season_number"),
                        result.get("episode_number"),
                    )
                if response.get("tv_results") and not (
                    episode_ids and ext_type == "tvdb_id"
                ):
                    result = response["tv_results"][0]
                    return result.get("id"), None, None

        # Jellyfin and other media servers can send a TVDB episode ID here.
        # TMDB's find endpoint does not resolve every TVDB episode, but TVDB
        # can map that ID to its series and the series' TMDB ID directly.
        tvdb_episode_id = ids.get("tvdb_id")
        if not show_ids_only and tvdb_episode_id and app.providers.tvdb.enabled():
            try:
                tvdb_episode = app.providers.tvdb.episode_by_id(tvdb_episode_id)
                if tvdb_episode:
                    media_id = app.providers.tvdb.series_tmdb_id(
                        tvdb_episode.get("series_id"),
                    )
                    if media_id:
                        logger.info(
                            "Resolved TVDB episode %s to TMDB show %s",
                            tvdb_episode_id,
                            media_id,
                        )
                        return (
                            media_id,
                            tvdb_episode.get("season_number"),
                            tvdb_episode.get("episode_number"),
                        )
            except Exception as exc:  # pragma: no cover - defensive network guard
                logger.warning(
                    "TVDB episode resolution failed for %s: %s",
                    tvdb_episode_id,
                    exception_summary(exc),
                )

        # Direct TMDB ID fallback (may be episode-level; _process_tv handles that case)
        if ids["tmdb_id"]:
            try:
                return str(ids["tmdb_id"]), None, None
            except (ValueError, TypeError):
                logger.debug("Invalid TMDB ID format: %s", ids["tmdb_id"])

        if not allow_title_fallback or not series_title:
            return None, None, None

        # Title search fallback when all ID-based resolution fails
        logger.debug(
            "TV ID missing; attempting title fallback search for: %s", series_title
        )
        try:
            found_id = self._resolve_tv_by_title(
                series_title,
                year,
                season_number=season_number,
            )
        except Exception as exc:
            if raise_transient and _is_transient_provider_error(exc):
                # Let the webhook task retry instead of recording a successful
                # run that silently dropped the scrobble.
                raise
            logger.warning(
                "Title search failed during TV resolution: %s",
                exception_summary(exc),
            )
            found_id = None
        if found_id:
            logger.info("Resolved TV entry via title search")
            return found_id, None, None

        return None, None, None

    def _extract_series_year(self, payload):
        """Return the show's first-air year from the payload, if it has one.

        Override in subclasses. Never return an episode's or season's air
        year: it selects whichever same-title show premiered that year.
        """
        return

    def _resolve_tv_by_title(self, series_title, year=None, *, season_number=None):
        """Return the show-level TMDB id of a unique exact-title match.

        This is the one title-search path for TV webhooks. ``year`` is the
        show's first-air year; a trailing "(YYYY)" in the title supplies it
        when absent, and a trailing country qualifier such as "(US)" keeps
        only shows from that origin country. The provider is searched with
        the bare title. When
        several shows share the title, the played season breaks the tie: a
        show that has no such season cannot be the one being watched. A miss
        or a remaining tie is remembered so the caller can queue the event
        for review instead of dropping it silently (issue #1279).
        """
        title, title_year = split_title_year(series_title)
        title, country = split_title_country(title)
        if not title:
            return None
        search_results = app.providers.tmdb.search(
            MediaTypes.TV.value,
            title,
            page=1,
        )
        matches = title_matches(
            (search_results or {}).get("results") or [],
            title,
            year=year or title_year,
        )
        if country:
            # A show with no listed origin country stays a candidate.
            matches = [
                result
                for result in matches
                if not result.get("origin_country")
                or country in result["origin_country"]
            ]
        candidate_ids = [
            str(result["media_id"]) for result in matches if result.get("media_id")
        ]
        if (
            len(candidate_ids) > 1
            and season_number not in (None, 0)
            and len(candidate_ids) <= MAX_SEASON_TIEBREAK_CANDIDATES
        ):
            candidate_ids = [
                media_id
                for media_id in candidate_ids
                if self._show_has_season(media_id, season_number)
            ]
            if len(candidate_ids) == 1:
                logger.info(
                    "Resolved same-title TV show %s by its season %s",
                    candidate_ids[0],
                    season_number,
                )
        if len(candidate_ids) == 1:
            return candidate_ids[0]
        self._unresolved_series_title = series_title
        return None

    def _show_has_season(self, media_id, season_number):
        """Return whether TMDB lists ``season_number`` for the show."""
        try:
            seasons = (
                app.providers.tmdb.tv(media_id).get("related") or {}
            ).get("seasons") or []
        except ProviderAPIError as exc:
            if _is_transient_provider_error(exc):
                raise
            return False
        return any(
            str(season.get("season_number")) == str(season_number)
            for season in seasons
        )

    def _get_mal_id_from_provider_links(
        self,
        provider,
        provider_media_id,
        season_number,
        episode_number,
    ):
        """Prefer explicit season-aware anime links before global mapping data."""
        if (
            provider_media_id in (None, "")
            or season_number is None
            or episode_number is None
        ):
            return None, None

        exact_links = sorted(
            app.models.ItemProviderLink.objects.filter(
                provider=provider,
                provider_media_type=MediaTypes.TV.value,
                provider_media_id=str(provider_media_id),
                season_number=season_number,
                item__source=Sources.MAL.value,
                item__media_type=MediaTypes.ANIME.value,
            ).select_related("item"),
            key=lambda link: (int(link.episode_offset or 0), link.item_id),
        )
        # Several MAL entries can share one grouped season at different
        # offsets; the episode belongs to the last entry whose offset
        # precedes it. The caller still refuses episodes past that entry.
        exact_link = None
        for candidate in exact_links:
            if int(candidate.episode_offset or 0) < episode_number:
                exact_link = candidate
        if exact_links and exact_link is None:
            return None, None
        if exact_link is None:
            exact_link = (
                app.models.ItemProviderLink.objects.filter(
                    provider=provider,
                    provider_media_type=MediaTypes.TV.value,
                    provider_media_id=str(provider_media_id),
                    season_number__isnull=True,
                    item__source=Sources.MAL.value,
                    item__media_type=MediaTypes.ANIME.value,
                )
                .select_related("item")
                .first()
            )

        if exact_link is None:
            return None, None

        mapped_episode = episode_number - int(exact_link.episode_offset or 0)
        if mapped_episode <= 0:
            return None, None

        return str(exact_link.item.media_id), mapped_episode

    def _handle_movie(self, media_id, payload, user):
        """Handle movie playback event."""
        from app.services import metadata_resolution
        from integrations.imports import helpers as import_helpers

        movie_metadata = app.providers.tmdb.movie(media_id)
        movie_item, _ = import_helpers.get_or_create_item_across_buckets(
            user=user,
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            defaults={
                "title": movie_metadata["title"],
                "image": movie_metadata["image"],
            },
        )
        movie_external_ids = self._extract_external_ids(payload)
        metadata_resolution.upsert_provider_links(
            movie_item,
            movie_metadata
            | {
                "provider_external_ids": {
                    **(movie_metadata.get("provider_external_ids") or {}),
                    "tmdb_id": str(media_id),
                    "imdb_id": movie_external_ids.get("imdb_id"),
                    "tvdb_id": movie_external_ids.get("tvdb_id"),
                },
            },
            provider=Sources.TMDB.value,
            provider_media_type=MediaTypes.MOVIE.value,
        )

        return self._record_mapped_movie(user, movie_item, payload)

    def _apply_stored_movie(self, user, movie_item, payload):
        """Apply an event for a movie matched on an earlier delivery."""
        from app.services.unwatch import retract_movie_watch

        if self._is_unplayed(payload):
            retract_movie_watch(user, movie_item)
            return None
        return self._record_mapped_movie(user, movie_item, payload)

    def _record_mapped_movie(self, user, movie_item, payload):
        media_id = movie_item.media_id
        movie_instances = app.models.Movie.objects.filter(item=movie_item, user=user)
        current_instance = select_preferred_activity_entry(movie_instances)
        movie_played = self._is_played(payload)

        progress = 1 if movie_played else 0
        now = self._get_played_at(payload) or self._event_now()

        # Play never writes, so the row is created at stop/scrobble. Now Playing
        # saw the play start; use that as the start date (#1482).
        started_at = live_playback.get_session_start(
            user.id,
            playback_media_type=MediaTypes.MOVIE.value,
            media_id=media_id,
            rating_key=self._playback_rating_key(payload),
        )
        if started_at is None or started_at > now:
            started_at = None

        # Kodi and generic scrobbles can describe one player session. A
        # non-completing stop delivered after its completed event is not a
        # second viewing and must not open another In Progress row.
        same_session = (
            started_at is not None
            and self.SOURCE_LABEL in {"kodi", "scrobble"}
        )
        if same_session and not movie_played and movie_instances.filter(
            start_date=started_at,
            status=Status.COMPLETED.value,
            end_date__isnull=False,
            entry_source__in=("kodi", "scrobble"),
        ).exists():
            logger.info(
                "Ignoring unfinished movie stop after same-session completion: %s",
                movie_item,
            )
            return movie_item

        if current_instance and current_instance.status != Status.COMPLETED.value:
            current_instance.progress = progress

            if movie_played:
                current_instance.end_date = now
                current_instance.status = Status.COMPLETED.value
                if not current_instance.start_date:
                    current_instance.start_date = started_at

            elif current_instance.status != Status.IN_PROGRESS.value:
                current_instance.start_date = started_at or now
                current_instance.status = Status.IN_PROGRESS.value

            if self.SOURCE_LABEL and not current_instance.entry_source:
                current_instance.entry_source = self.SOURCE_LABEL

            if current_instance.tracker.changed():
                self._save_movie_state(current_instance, played=movie_played)
                logger.info(
                    "Updated existing movie instance to status: %s",
                    current_instance.status,
                )
            else:
                logger.debug(
                    "No changes detected for existing movie instance: %s",
                    current_instance.item,
                )
        else:
            # A second row here is a rewatch, but the same play may already have
            # been recorded by a repeated webhook or by a Trakt/Plex history
            # import, so measure it against the plays already stored (#642).
            already_watched = (
                self._is_manual_mark(payload)
                and current_instance is not None
                and current_instance.status == Status.COMPLETED.value
            )
            duplicate = movie_played and (
                already_watched
                or play_dedupe.existing_movie_play_times(
                    user,
                    media_ids=[movie_item.media_id],
                    source=movie_item.source,
                ).is_duplicate(movie_item.media_id, now)
            )

            if duplicate:
                logger.debug(
                    "Skipping duplicate movie record near %s: %s",
                    now,
                    movie_item,
                )
                live_playback.close_resume_point_without_play(user.id, movie_item.id)
            else:
                new_movie = app.models.Movie(
                    item=movie_item,
                    user=user,
                    progress=progress,
                    status=Status.COMPLETED.value
                    if movie_played
                    else Status.IN_PROGRESS.value,
                    start_date=started_at or (now if not movie_played else None),
                    end_date=now if movie_played else None,
                    entry_source=self.SOURCE_LABEL,
                )
                self._save_movie_state(new_movie, played=movie_played)
                logger.info(
                    "Created new movie instance with status: %s",
                    Status.COMPLETED.value
                    if movie_played
                    else Status.IN_PROGRESS.value,
                )

        if same_session:
            self._reconcile_kodi_scrobble_movie_session(user, movie_item, started_at)

        # Queue collection metadata update if supported
        self._queue_collection_metadata_update(payload, user, movie_item)
        return movie_item

    def _reconcile_kodi_scrobble_movie_session(self, user, item, started_at):
        """Collapse a competing unfinished write for the same player session.

        A generic stop and a Kodi end can race. A timestamp-based completed
        play check cannot dedupe the unfinished row, and their initial reads
        can both predate either write. Only merge rows sharing the exact
        session start; a later rewatch has a different start.
        """
        rows = app.models.Movie.objects.filter(
            user=user,
            item=item,
            start_date=started_at,
            entry_source__in=("kodi", "scrobble"),
        )
        completed = (
            rows.filter(status=Status.COMPLETED.value, end_date__isnull=False)
            .order_by("-end_date", "-pk")
            .first()
        )
        if completed is None:
            return

        for pending in rows.filter(
            status=Status.IN_PROGRESS.value,
            end_date__isnull=True,
        ):
            if (
                completed.score is not None
                and pending.score is not None
                and completed.score != pending.score
            ) or (
                completed.notes
                and pending.notes
                and completed.notes != pending.notes
            ):
                logger.warning(
                    "Retaining conflicting same-session movie rows: %s and %s",
                    completed.pk,
                    pending.pk,
                )
                continue

            updates = []
            if completed.score is None and pending.score is not None:
                completed.score = pending.score
                updates.append("score")
            if not completed.notes and pending.notes:
                completed.notes = pending.notes
                updates.append("notes")
            if updates:
                completed.save(update_fields=updates)
            pending.delete()
            logger.info(
                "Reconciled same-session Kodi/scrobble movie rows: kept=%s removed=%s",
                completed.pk,
                pending.pk,
            )

    def _queue_collection_metadata_update_for_tv(self, payload, user, tv_item):
        """Queue collection metadata update for TV show (not episode-specific)."""
        self._queue_collection_metadata_update(payload, user, tv_item)

    def _build_fallback_episode_metadata(self, payload, episode_number, tv_metadata):
        """Build minimal episode metadata from payload when TMDB season data is missing."""
        metadata = payload.get("Metadata", {}) or {}

        duration_ms = metadata.get("duration") or metadata.get("Duration")
        runtime = None
        try:
            runtime_minutes = int(duration_ms) // 60000 if duration_ms else None
            runtime = (
                runtime_minutes if runtime_minutes and runtime_minutes > 0 else None
            )
        except (TypeError, ValueError):
            runtime = None

        air_date = metadata.get("originallyAvailableAt") or metadata.get(
            "originally_available_at"
        )

        return {
            "episode_number": int(episode_number),
            "runtime": runtime,
            "air_date": air_date,
            "still_path": None,
            "image": tv_metadata.get("image"),
            "name": metadata.get("title") or f"Episode {episode_number}",
            "overview": metadata.get("summary") or "",
        }

    def _build_fallback_season_metadata(
        self,
        payload,
        season_number,
        episode_number,
        tv_metadata,
    ):
        """Build minimal season metadata for missing TMDB seasons."""
        metadata = payload.get("Metadata", {}) or {}
        try:
            fallback_episode = self._build_fallback_episode_metadata(
                payload,
                episode_number,
                tv_metadata,
            )
        except (TypeError, ValueError):
            return None

        return {
            "season_number": int(season_number),
            "season_title": (
                "Specials"
                if int(season_number) == 0
                else metadata.get("parentTitle") or f"Season {season_number}"
            ),
            "synopsis": tv_metadata.get("synopsis") or "No synopsis available.",
            "image": tv_metadata.get("image"),
            "max_progress": int(episode_number),
            "episodes": [fallback_episode],
            "details": {
                "episodes": int(episode_number),
            },
            "providers": {},
            "source_url": tv_metadata.get("external_links", {}).get("TVDB"),
        }

    def _load_tv_metadata_with_required_season(
        self,
        media_id,
        season_number,
        *,
        reason,
    ):
        """Return TMDB show metadata only when the requested season exists."""
        try:
            tv_metadata = app.providers.tmdb.tv_with_seasons(media_id, [season_number])
        except Exception as exc:  # pragma: no cover - defensive network guard
            logger.warning(
                "TV season recovery failed for candidate %s via %s: %s",
                media_id,
                reason,
                exception_summary(exc),
            )
            return None

        if f"season/{season_number}" not in tv_metadata:
            logger.info(
                "TV season recovery candidate %s via %s still missing season %s",
                media_id,
                reason,
                season_number,
            )
            return None

        return tv_metadata

    def _recover_tv_metadata_for_missing_season(
        self,
        media_id,
        season_number,
        payload,
        ids,
    ):
        """Try one bounded recovery pass when the resolved show lacks the season."""
        if season_number in (None, 0):
            return None, None

        seen_media_ids = {str(media_id)}
        alt_ids = dict(ids)
        alt_ids["tmdb_id"] = None
        recovered_media_id, _alt_season, _alt_episode = self._find_tv_media_id(
            alt_ids,
            episode_ids=self.TV_IDS_ARE_EPISODE_LEVEL,
        )
        if recovered_media_id and str(recovered_media_id) not in seen_media_ids:
            recovered_tv_metadata = self._load_tv_metadata_with_required_season(
                recovered_media_id,
                season_number,
                reason="external_ids",
            )
            if recovered_tv_metadata is not None:
                return str(recovered_media_id), recovered_tv_metadata
            seen_media_ids.add(str(recovered_media_id))

        series_title = self._extract_series_title(payload)
        if not series_title:
            return None, None

        try:
            candidate_media_id = self._resolve_tv_by_title(
                series_title,
                self._extract_series_year(payload),
                season_number=season_number,
            )
        except Exception as exc:  # pragma: no cover - defensive network guard
            logger.warning(
                "TV title-search recovery failed for '%s': %s",
                series_title,
                exception_summary(exc),
            )
            return None, None

        if candidate_media_id and str(candidate_media_id) not in seen_media_ids:
            recovered_tv_metadata = self._load_tv_metadata_with_required_season(
                candidate_media_id,
                season_number,
                reason=f"title_search:{series_title}",
            )
            if recovered_tv_metadata is not None:
                return str(candidate_media_id), recovered_tv_metadata

        return None, None

    def _fetch_local_season_episode_count(self, user, payload):
        """Return the media server's episode count for the played season.

        Subclasses whose source exposes this override it; the default means
        "unknown", which keeps a local-only season conservatively in progress.
        """
        return

    def _load_tmdb_season(self, media_id, season_number):
        """Return TMDB's payload for one season of a show, or None."""
        try:
            metadata = app.providers.tmdb.tv_with_seasons(media_id, [season_number])
        except Exception as exc:  # pragma: no cover - defensive network guard
            logger.warning(
                "Season lookup failed during webhook remap of %s season %s: %s",
                media_id,
                season_number,
                exception_summary(exc),
            )
            return None
        return metadata.get(f"season/{season_number}")

    def _remap_episode_numbering(
        self,
        media_id,
        season_number,
        episode_number,
        tv_metadata,
        external_ids,
        anime_mapping_data=None,
        anibridge_only=False,
    ):
        """Recover TMDB's real (season, episode) for a Plex/TVDB-numbered event.

        Mirrors the Plex importer's remap so live webhooks file the watch under
        the season TMDB actually has instead of a local-only placeholder.

        Returns:
            tuple: (season_number, episode_number, season_metadata), or None.
        """

        def load_season(candidate_season):
            return self._load_tmdb_season(media_id, candidate_season)

        if anime_mapping_data:
            remapped = episode_remap.remap_via_anibridge(
                anime_mapping_data,
                media_id,
                season_number,
                episode_number,
                tv_metadata,
                load_season,
            )
            if remapped is not None:
                return remapped

        if anibridge_only:
            return None

        return episode_remap.remap_via_tmdb_find(
            external_ids,
            media_id,
            load_season,
        ) or episode_remap.remap_via_cumulative_numbering(
            season_number,
            episode_number,
            tv_metadata,
            load_season,
        )

    def _resolve_tv_genesis_identity(
        self,
        user,
        media_id,
        tv_metadata,
        season_metadata,
        season_number,
    ):
        """Return the identity to track a never-before-seen show under.

        Defaults to the resolved TMDB identity. Switches to TVDB when the
        user prefers TVDB for TV (issue #387) and a matching TVDB show/season
        is resolvable; falls back to TMDB on any TVDB lookup failure so
        genesis never blocks on TVDB availability.

        Returns:
            tuple: (source, media_id, tv_metadata, season_metadata)
        """
        from app.services import metadata_resolution

        show_tvdb_id = tv_metadata.get("tvdb_id")
        preferred_source = metadata_resolution.metadata_default_source(
            user,
            MediaTypes.TV.value,
        )
        if preferred_source == Sources.TVDB.value and show_tvdb_id:
            tvdb_metadata = self._tvdb_season_metadata(show_tvdb_id, season_number)
            if tvdb_metadata is not None:
                return (Sources.TVDB.value, str(show_tvdb_id), *tvdb_metadata)

        return Sources.TMDB.value, str(media_id), tv_metadata, season_metadata

    @staticmethod
    def _tvdb_season_metadata(show_tvdb_id, season_number):
        """Return TVDB ``(show_metadata, season_metadata)``, or None.

        None when TVDB is not configured, the lookup fails, or TVDB has no such
        season, so callers can fall back to TMDB instead of blocking on TVDB.
        """
        if not app.providers.tvdb.enabled():
            return None
        try:
            show_metadata = app.providers.tvdb.tv_with_seasons(
                show_tvdb_id,
                [season_number],
            )
        except Exception as exc:  # pragma: no cover - defensive network guard
            logger.warning(
                "TVDB lookup failed for show %s season %s: %s",
                show_tvdb_id,
                season_number,
                exception_summary(exc),
            )
            return None
        season_metadata = show_metadata.get(f"season/{season_number}")
        if not season_metadata:
            return None
        return show_metadata, season_metadata

    def _resolve_tvdb_season_metadata(
        self,
        show_tvdb_id,
        season_number,
        episode_number,
        original_season_number,
        original_episode_number,
    ):
        """Return TVDB metadata and coordinates, or None when TVDB is unavailable.

        When TMDB remapping changed the incoming coordinates (for example TVDB
        S2E9 remapped to TMDB S1E21), try the pre-remap coordinates against
        TVDB first so a TVDB-tracked show is not validated against TMDB's
        season splitting (#2791). Fall back to the remapped coordinates only
        when TVDB does not contain the pre-remap episode.
        """
        if not app.providers.tvdb.enabled():
            return None

        if (original_season_number, original_episode_number) == (
            season_number,
            episode_number,
        ):
            tvdb_metadata = self._tvdb_season_metadata(show_tvdb_id, season_number)
            if tvdb_metadata is None:
                return None
            return (*tvdb_metadata, season_number, episode_number)

        orig_tvdb = self._tvdb_season_metadata(show_tvdb_id, original_season_number)
        if orig_tvdb is not None:
            orig_season_meta = orig_tvdb[1]
            if not isinstance(orig_season_meta.get("episodes"), list) or (
                episode_remap.episode_in_season(
                    int(original_episode_number),
                    orig_season_meta,
                )
            ):
                return (*orig_tvdb, original_season_number, original_episode_number)

        remapped_tvdb = self._tvdb_season_metadata(show_tvdb_id, season_number)
        if remapped_tvdb is not None:
            remapped_season_meta = remapped_tvdb[1]
            if (
                orig_tvdb is None
                or not isinstance(remapped_season_meta.get("episodes"), list)
                or episode_remap.episode_in_season(
                    int(episode_number),
                    remapped_season_meta,
                )
            ):
                return (*remapped_tvdb, season_number, episode_number)

        if orig_tvdb is not None:
            return (*orig_tvdb, original_season_number, original_episode_number)
        return None

    def _status_change_reason(self):
        """Label recorded in history when this webhook changes a status."""
        source = (self.SOURCE_LABEL or "webhook").capitalize()
        return f"{source} playback"

    @staticmethod
    def _show_deleted_by_user(user, tv_item, tmdb_id, tvdb_id):
        """Return whether the user deleted this show under any of its ids.

        The tombstone keeps the identity the show was tracked under, which can
        differ from the one this event resolved to (a TVDB-tracked show seen
        here through TMDB, say), so check every id the show is known by.
        """
        identities = Q(source=tv_item.source, media_id=tv_item.media_id)
        if tmdb_id:
            identities |= Q(source=Sources.TMDB.value, media_id=str(tmdb_id))
        if tvdb_id:
            identities |= Q(source=Sources.TVDB.value, media_id=str(tvdb_id))
        return app.models.DeletedMedia.objects.filter(
            identities,
            user=user,
            media_type=MediaTypes.TV.value,
        ).exists()

    def _handle_tv_episode(
        self,
        media_id,
        season_number,
        episode_number,
        payload,
        user,
        *,
        library_media_type=None,
        grouped_anime_match=None,
        tvdb_coordinates=None,
    ):
        """Handle playback of one episode, or of every episode in a merged file."""
        options = {
            "library_media_type": library_media_type,
            "grouped_anime_match": grouped_anime_match,
            "tvdb_coordinates": tvdb_coordinates,
        }
        offsets = self._merged_episode_offsets(payload)
        if not offsets:
            return self._handle_single_episode(
                media_id, season_number, episode_number, payload, user, **options
            )
        # One transaction: the first episode spends the playback receipt, so a
        # failure part way would otherwise leave a retry unable to finish.
        with cached_provider_reads(), transaction.atomic():
            first = self._handle_single_episode(
                media_id, season_number, episode_number, payload, user, **options
            )
            self._handle_later_episodes(
                media_id, season_number, episode_number, payload, user, **options
            )
        return first

    def _handle_later_episodes(
        self, media_id, season_number, episode_number, payload, user, **options
    ):
        """Handle the episodes that follow the first one in a merged file."""
        tvdb_coordinates = options.get("tvdb_coordinates")
        for offset in self._merged_episode_offsets(payload):
            number = episode_number + offset
            part_options = options
            if tvdb_coordinates is not None:
                part_options = {
                    **options,
                    "tvdb_coordinates": (
                        tvdb_coordinates[0],
                        tvdb_coordinates[1] + offset,
                    ),
                }
            try:
                with self._merged_episode(payload) as part:
                    self._handle_single_episode(
                        media_id, season_number, number, part, user, **part_options
                    )
            except InvalidEpisodeCoordinateError:
                logger.warning(
                    "Merged file reaches past the season at episode %s", number
                )
                break

    def _handle_single_episode(
        self,
        media_id,
        season_number,
        episode_number,
        payload,
        user,
        *,
        library_media_type,
        grouped_anime_match,
        tvdb_coordinates=None,
    ):
        """Handle TV episode playback event."""
        from app.services import metadata_resolution
        from integrations.episode_orders import apply_targets, resolve_incoming

        original_season_number, original_episode_number = (
            tvdb_coordinates
            if tvdb_coordinates is not None
            else (season_number, episode_number)
        )

        targets = resolve_incoming(
            user, media_id, Sources.TMDB.value, season_number, episode_number,
            integration=type(self).__name__,
        )
        if targets is not None:
            apply_targets(
                user,
                targets,
                watched_at=(
                    self._get_played_at(payload) or self._event_now()
                ) if self._is_played(payload) else None,
                unplayed=self._is_unplayed(payload),
            )
            return targets[0] if targets else None

        if self._is_unplayed(payload):
            # As above: retract the latest play, keep the rest. Also scoped to
            # the library bucket, because the same show can exist as both a TV
            # and a grouped-anime item and retracting the wrong one is silent.
            from app.services.unwatch import retract_watch

            unplayed_items = app.models.Item.objects.filter(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                season_number=season_number,
                episode_number=episode_number,
            )
            if library_media_type is not None:
                unplayed_items = unplayed_items.filter(
                    library_media_type=stored_bucket(
                        MediaTypes.EPISODE.value, library_media_type
                    ),
                )

            unplayed_item = unplayed_items.first()
            if unplayed_item is None:
                logger.debug(
                    "Episode marked as unplayed but no item exists: %s S%02dE%02d",
                    media_id,
                    season_number,
                    episode_number,
                )
                return None

            result = retract_watch(user, unplayed_item)
            logger.info(
                "Marked episode as unplayed: %s S%02dE%02d (plays kept=%s)",
                media_id,
                season_number,
                episode_number,
                result.preserved_plays,
            )
            return None

        tv_metadata = app.providers.tmdb.tv_with_seasons(media_id, [season_number])
        external_ids = self._extract_external_ids(payload)

        season_key = f"season/{season_number}"
        season_metadata = tv_metadata.get(season_key)
        season_metadata_authoritative = (
            isinstance(season_metadata, dict)
            and isinstance(season_metadata.get("episodes"), list)
        )
        used_local_only_fallback = False

        # Try remapping before show recovery: the payload's episode-level GUID
        # is authoritative, while recovery's title search only guesses at a
        # different show that happens to have a season with this number.
        # A season TMDB has but that lacks the episode is a TVDB/TMDB split
        # (TVDB Demon Slayer S2E10 is TMDB S3E3), where only AniBridge may speak.
        season_lacks_episode = (
            season_metadata_authoritative
            and bool(season_metadata)
            and not episode_remap.episode_in_season(
                int(episode_number),
                season_metadata,
            )
        )
        if int(season_number) != 0 and (not season_metadata or season_lacks_episode):
            anime_mapping_data = None
            if user.anime_enabled:
                try:
                    anime_mapping_data = anime_mappings.fetch_mapping_data()
                except Exception as exc:  # pragma: no cover - defensive network guard
                    logger.warning(
                        "AniBridge mapping lookup unavailable for webhook episode: %s",
                        exception_summary(exc),
                    )
            remapped = self._remap_episode_numbering(
                media_id,
                season_number,
                episode_number,
                tv_metadata,
                external_ids,
                anime_mapping_data,
                anibridge_only=season_lacks_episode,
            )
            if remapped is not None:
                remapped_season, remapped_episode, season_metadata = remapped
                season_metadata_authoritative = (
                    isinstance(season_metadata, dict)
                    and isinstance(season_metadata.get("episodes"), list)
                )
                logger.info(
                    "Remapped TV episode %s S%sE%s to TMDB S%sE%s",
                    media_id,
                    season_number,
                    episode_number,
                    remapped_season,
                    remapped_episode,
                )
                season_number = remapped_season
                episode_number = remapped_episode
                season_key = f"season/{season_number}"

        if not season_metadata and int(season_number) != 0:
            (
                recovered_media_id,
                recovered_tv_metadata,
            ) = self._recover_tv_metadata_for_missing_season(
                media_id,
                season_number,
                payload,
                external_ids,
            )
            if recovered_media_id and recovered_tv_metadata:
                media_id = recovered_media_id
                tv_metadata = recovered_tv_metadata
                self._remember_tvdb_override(media_id, external_ids)
                season_metadata = tv_metadata.get(season_key)
                season_metadata_authoritative = (
                    isinstance(season_metadata, dict)
                    and isinstance(season_metadata.get("episodes"), list)
                )
                logger.info(
                    "Recovered missing season %s using TMDB show %s",
                    season_number,
                    media_id,
                )

        if not season_metadata:
            logger.warning(
                "Season %s metadata missing for TMDB ID %s and no remap found "
                "(episode %s); Plex and TMDB disagree on this show's season "
                "structure, using payload fallback",
                season_number,
                media_id,
                episode_number,
            )
            season_metadata = self._build_fallback_season_metadata(
                payload,
                season_number,
                episode_number,
                tv_metadata,
            )
            season_metadata_authoritative = False
            if season_metadata and int(season_number) == 0:
                cached_fallback = app.providers.tmdb.cache_fallback_season_metadata(
                    media_id,
                    season_number,
                    tv_metadata,
                    season_metadata,
                )
                if cached_fallback:
                    season_metadata = cached_fallback
            elif season_metadata:
                used_local_only_fallback = True

        if not season_metadata:
            logger.warning(
                "Failed to build fallback season metadata for TMDB ID %s season %s",
                media_id,
                season_number,
            )
            return None

        # `grouped_anime_match` was classified against whatever media_id was
        # current at that time, but remap/season-recovery above may have since
        # resolved a different show. Applying a stale match would promote the
        # wrong (or, as in issue #1246, a different but real) item into the
        # anime bucket using another show's external IDs.
        if (
            grouped_anime_match is not None
            and grouped_anime_match.tmdb_id is not None
            and str(grouped_anime_match.tmdb_id) != str(media_id)
        ):
            logger.warning(
                "Discarding grouped-anime match for TMDB %s: episode resolved "
                "to a different show (TMDB %s) during season recovery",
                grouped_anime_match.tmdb_id,
                media_id,
            )
            grouped_anime_match = None
            if library_media_type == MediaTypes.ANIME.value:
                library_media_type = None

        existing_tv_item = self._find_existing_tracked_tv_item(
            user,
            external_ids,
            media_id,
            preferred_library_media_type=library_media_type or None,
        )
        item_source = Sources.TMDB.value
        item_media_id = str(media_id)
        item_tv_metadata = tv_metadata
        item_season_metadata = season_metadata
        tvdb_show_id = None
        if existing_tv_item:
            tv_item = existing_tv_item
            if tv_item.source == Sources.TVDB.value:
                tvdb_show_id = tv_item.media_id
        else:
            show_tvdb_id = tv_metadata.get("tvdb_id")
            if (
                show_tvdb_id
                and metadata_resolution.metadata_default_source(
                    user,
                    MediaTypes.TV.value,
                )
                == Sources.TVDB.value
            ):
                tvdb_show_id = str(show_tvdb_id)

        # `tv_metadata`/`season_metadata` were fetched (and possibly remapped)
        # against TMDB above regardless of whether the target show is tracked
        # from TVDB. A TVDB-tracked show's season and episode items are keyed
        # by TVDB ids and TVDB's own season splitting (#2522, #2791), so use
        # the show's TVDB metadata and pre-remap coordinates when TVDB can
        # supply them; otherwise keep the TMDB data and coordinates.
        if tvdb_show_id:
            tvdb_resolved = self._resolve_tvdb_season_metadata(
                tvdb_show_id,
                season_number,
                episode_number,
                original_season_number,
                original_episode_number,
            )
            if tvdb_resolved is not None:
                item_source = Sources.TVDB.value
                item_media_id = tvdb_show_id
                (
                    item_tv_metadata,
                    item_season_metadata,
                    season_number,
                    episode_number,
                ) = tvdb_resolved
                used_local_only_fallback = False
                season_metadata_authoritative = (
                    isinstance(item_season_metadata, dict)
                    and isinstance(item_season_metadata.get("episodes"), list)
                )

        if existing_tv_item:
            logger.info(
                "Webhook using existing %s-tracked item for show: %s",
                tv_item.source,
                tv_item.title,
            )

        if season_metadata_authoritative:
            from app.services.episode_coordinates import (
                InvalidEpisodeCoordinateError,
                cleanup_episode_history_for_route,
                resolve_episode_coordinate,
            )

            try:
                resolve_episode_coordinate(
                    item_media_id,
                    item_source,
                    season_number,
                    episode_number,
                    season_metadata=item_season_metadata,
                )
            except InvalidEpisodeCoordinateError:
                cleanup_episode_history_for_route(
                    user,
                    item_media_id,
                    item_source,
                    season_number,
                    episode_number,
                    library_media_type=library_media_type,
                )
                logger.warning(
                    "Ignoring webhook for absent episode coordinate: %s S%02dE%02d",
                    media_id,
                    season_number,
                    episode_number,
                )
                return None

        if not existing_tv_item:
            from integrations.imports import helpers as import_helpers

            # Item uniqueness includes `library_media_type`, so a plain
            # get_or_create on (media_id, source, media_type) raises
            # MultipleObjectsReturned as soon as this show exists in two
            # buckets. Prefer the requested bucket, else reuse the oldest row.
            tv_item = import_helpers.find_item_across_buckets(
                preferred_bucket=library_media_type or None,
                media_id=item_media_id,
                source=item_source,
                media_type=MediaTypes.TV.value,
            )
            if tv_item is None:
                tv_item = app.models.Item.objects.create(
                    media_id=item_media_id,
                    source=item_source,
                    media_type=MediaTypes.TV.value,
                    title=item_tv_metadata["title"],
                    image=item_tv_metadata["image"],
                    library_media_type=library_media_type or "",
                )

        if (
            library_media_type == MediaTypes.ANIME.value
            and grouped_anime_match is not None
        ):
            from app.services import grouped_anime

            if not grouped_anime.promote_grouped_anime(
                tv_item,
                grouped_anime_match,
            ):
                logger.warning(
                    "Keeping TV bucket for TMDB %s: grouped-anime target is "
                    "occupied by another item",
                    media_id,
                )
                library_media_type = None
        # `external_ids` describes the EPISODE that triggered this webhook
        # event, not the show. TVDB/IMDB assign distinct IDs per episode, so
        # episode-level values must never be written as the show's provider
        # link (issue #326). Only `tv_metadata.get("tvdb_id")` (the show-level
        # id, cross-referenced by TMDB itself) is valid here.
        tv_provider_external_ids = {
            **(item_tv_metadata.get("provider_external_ids") or {}),
            metadata_resolution.PROVIDER_EXTERNAL_ID_KEYS[item_source]: str(
                tv_item.media_id,
            ),
        }
        show_level_tvdb_id = tv_metadata.get("tvdb_id")
        if show_level_tvdb_id:
            tv_provider_external_ids["tvdb_id"] = show_level_tvdb_id
        metadata_resolution.upsert_provider_links(
            tv_item,
            item_tv_metadata | {"provider_external_ids": tv_provider_external_ids},
            provider=item_source,
            provider_media_type=MediaTypes.TV.value,
        )

        # A playback-start event proves nothing was watched yet, so it must not
        # undo a status the user chose or bring back a show they deleted. Only
        # a real play may do that (#1133).
        played = self._is_played(payload)
        if (
            not played
            and not app.models.TV.objects.filter(item=tv_item, user=user).exists()
            and self._show_deleted_by_user(
                user,
                tv_item,
                media_id,
                tv_metadata.get("tvdb_id"),
            )
        ):
            logger.info(
                "Ignoring playback start for deleted show: %s",
                item_tv_metadata["title"],
            )
            return None
        start_keeps = {*app.models.USER_HELD_STATUSES, Status.COMPLETED.value}

        tv_instance, tv_created = app.models.TV.objects.get_or_create(
            item=tv_item,
            user=user,
            defaults={
                "status": Status.IN_PROGRESS.value,
                "entry_source": self.SOURCE_LABEL,
            },
        )

        if tv_created:
            logger.info("Created new TV instance: %s", item_tv_metadata["title"])
        elif not played and tv_instance.status in start_keeps:
            logger.info(
                "Keeping %s status on playback start: %s",
                tv_instance.status,
                item_tv_metadata["title"],
            )
        elif not played and tv_instance.status != Status.IN_PROGRESS.value:
            # A completed show is only reopened by a play that is actually
            # recorded; reopening it here would strand it in progress when the
            # scrobble below turns out to be a duplicate.
            tv_instance.status = Status.IN_PROGRESS.value
            tv_instance._change_reason = self._status_change_reason()
            tv_instance.save()
            logger.info(
                "Updated TV instance status to %s: %s",
                Status.IN_PROGRESS.value,
                item_tv_metadata["title"],
            )

        # Use season poster if available, otherwise fallback to TV show poster
        season_image = item_season_metadata.get("image") or item_tv_metadata.get(
            "image",
        )

        # If the user is already tracking this show via the anime pathway (TMDB-based
        # anime, separate from MAL anime), keep scrobbles in that same bucket so that
        # anime-scoped Season Items stay separate from TV-scoped ones.
        #
        # Decide the bucket from tv_item itself first — it's a single,
        # already-resolved row for this show, not a global/sticky check (see
        # issue #326: a DB-wide "does any anime-bucket Item exist for this
        # media_id" check would permanently mis-route every future call for
        # this show once any Item anywhere flipped it true). Only fall back
        # to a user-scoped check for the rare case of un-normalised legacy
        # data (library_media_type == "").
        if metadata_resolution.item_uses_grouped_anime(tv_item):
            season_library_media_type = MediaTypes.ANIME.value
        elif tv_item.library_media_type == MediaTypes.TV.value:
            season_library_media_type = MediaTypes.SEASON.value
        else:
            uses_anime_tracking = app.models.Item.objects.filter(
                media_id=tv_item.media_id,
                source=tv_item.source,
                media_type=MediaTypes.SEASON.value,
                library_media_type=MediaTypes.ANIME.value,
                season__user=user,
            ).exists()
            season_library_media_type = (
                MediaTypes.ANIME.value
                if uses_anime_tracking
                else MediaTypes.SEASON.value
            )

        # No webhook source exposes a season-scoped TVDB/IMDB id — only
        # per-episode ids are available in the payload, and tv_metadata's
        # tvdb_id is show-level, not season-level. Attaching either to the
        # Season item's provider link corrupts ItemProviderLink's unique
        # constraint over time as different episodes are played (issue #326).
        # Only tmdb_id (season-identifying via media_id + season_number) is
        # safe to write here.
        season_item = metadata_resolution.get_or_create_tracked_season_item(
            tv_item.media_id,
            tv_item.source,
            season_number,
            provider=item_source,
            library_media_type=season_library_media_type,
            metadata=item_season_metadata
            | {
                "provider_external_ids": {
                    **(item_season_metadata.get("provider_external_ids") or {}),
                    metadata_resolution.PROVIDER_EXTERNAL_ID_KEYS[item_source]: str(
                        tv_item.media_id,
                    ),
                },
            },
            defaults={
                "title": item_tv_metadata["title"],
                "image": season_image,
                "provider_metadata_status": (
                    ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value
                    if used_local_only_fallback
                    else ""
                ),
            },
        )
        desired_provider_metadata_status = (
            ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value
            if used_local_only_fallback
            else ""
        )
        # Only a local-only season needs an externally sourced episode count;
        # once the provider has the season, its own count is authoritative.
        desired_local_episode_count = (
            self._fetch_local_season_episode_count(user, payload)
            or season_item.local_season_episode_count
            if used_local_only_fallback
            else None
        )

        season_item_updates = []
        if season_item.provider_metadata_status != desired_provider_metadata_status:
            season_item.provider_metadata_status = desired_provider_metadata_status
            season_item_updates.append("provider_metadata_status")
        if season_item.local_season_episode_count != desired_local_episode_count:
            season_item.local_season_episode_count = desired_local_episode_count
            season_item_updates.append("local_season_episode_count")
        if season_item_updates:
            season_item.save(update_fields=season_item_updates)

        season_instance, season_created = app.models.Season.objects.get_or_create(
            item=season_item,
            user=user,
            related_tv=tv_instance,
            defaults={
                "status": (
                    tv_instance.status
                    if not played
                    and tv_instance.status in app.models.USER_HELD_STATUSES
                    else Status.IN_PROGRESS.value
                ),
                "entry_source": self.SOURCE_LABEL,
            },
        )

        if season_created:
            logger.info(
                "Created new season instance: %s S%02d",
                tv_metadata["title"],
                season_number,
            )
        elif not played and season_instance.status in start_keeps:
            pass
        elif not played and season_instance.status != Status.IN_PROGRESS.value:
            # Played events leave the status alone until the duplicate check
            # below decides whether a play is really being added. The episode
            # save derives the correct season status from the resulting
            # history; a duplicate scrobble must not reopen a completed season.
            season_instance.status = Status.IN_PROGRESS.value
            season_instance._change_reason = self._status_change_reason()
            season_instance.save()
            logger.info(
                "Updated season instance status to %s: %s S%02d",
                Status.IN_PROGRESS.value,
                tv_metadata["title"],
                season_number,
            )

        episode_item = season_instance.get_episode_item(
            episode_number,
            item_season_metadata,
        )

        if self.record_episode_play(user, episode_item, season_instance, tv_instance, payload) is False:
            return None

        self._queue_collection_metadata_update_for_tv(payload, user, tv_item)
        return episode_item

    def record_episode_play(
        self, user, episode_item, season_instance, tv_instance, payload
    ):
        """Apply the shared play, duplicate, manual-mark and open-check-in rules."""
        season_number = episode_item.season_number
        episode_number = episode_item.episode_number
        if self._is_played(payload):
            now = self._get_played_at(payload) or self._event_now()
            # Check for duplicate episode records: webhooks are sometimes
            # triggered multiple times (#689), and the same play may already
            # have been recorded by a Trakt or Plex history import (#642).
            play_key = (
                episode_item.media_id,
                episode_item.season_number,
                episode_item.episode_number,
            )
            existing_plays = play_dedupe.existing_episode_play_times(
                user,
                media_ids=[episode_item.media_id],
                source=episode_item.source,
            )
            should_create = not existing_plays.is_duplicate(play_key, now) and not (
                self._is_manual_mark(payload) and existing_plays.times_for(play_key)
            )
            if not should_create:
                logger.debug(
                    "Skipping duplicate episode record near %s: %s S%02dE%02d",
                    now,
                    tv_instance.item.title,
                    season_number,
                    episode_number,
                )
                live_playback.close_resume_point_without_play(user.id, episode_item.id)

            if should_create:
                # A real new play starts a planning show/season and reopens one
                # the user had dropped or paused. Completed statuses are left
                # for the episode save to derive, so a replay of an
                # already-watched episode does not reopen them.
                resumable_statuses = {
                    Status.PLANNING.value,
                    *app.models.USER_HELD_STATUSES,
                }
                if tv_instance.status in resumable_statuses:
                    tv_instance.status = Status.IN_PROGRESS.value
                    tv_instance._change_reason = self._status_change_reason()
                    tv_instance.save()
                if season_instance.status in resumable_statuses:
                    season_instance.status = Status.IN_PROGRESS.value
                    season_instance._change_reason = self._status_change_reason()
                    season_instance.save()

                # A manual check-in leaves an open play for this episode; the
                # real play completes it rather than adding a second row.
                with transaction.atomic():
                    event = getattr(self, "_source_event", None)
                    if event and event.reference.media_type != "episode":
                        return
                    if not self._claim_playback():
                        return
                    play = app.models.Episode.objects.select_for_update().filter(
                        item=episode_item,
                        related_season=season_instance,
                        status=Status.IN_PROGRESS.value,
                        end_date__isnull=True,
                    ).first()
                    if play is None:
                        play = app.models.Episode.objects.create(
                            item=episode_item, related_season=season_instance,
                            end_date=now, entry_source=self.SOURCE_LABEL,
                        )
                    else:
                        play.status = Status.COMPLETED.value
                        play.end_date = now
                        play.save()
                    if event:
                        external_references.bind_source_play(event, play)
                if self.SOURCE_LABEL and not season_instance.entry_source:
                    season_instance.entry_source = self.SOURCE_LABEL
                    season_instance.save(update_fields=["entry_source"])
                logger.info(
                    "Marked episode as played: %s S%02dE%02d",
                    tv_instance.item.title,
                    season_number,
                    episode_number,
                )
        else:
            logger.debug(
                "Episode not marked as played: %s S%02dE%02d",
                tv_instance.item.title,
                season_number,
                episode_number,
            )

    def _save_flat_anime(self, play, event):
        if event is None:
            play.save()
            return
        with transaction.atomic():
            if not self._claim_playback():
                return
            if app.models.Anime.objects.filter(
                user=play.user,
                item=play.item,
                status=Status.COMPLETED.value,
                end_date=event.occurred_at,
            ).exists():
                type(event).objects.filter(pk=event.pk).update(status="uncertain")
                return
            play.entry_source = self.SOURCE_LABEL
            play.save()
            external_references.bind_source_play(event, play)

    def _handle_anime(self, media_id, episode_number, payload, user):
        """Handle anime playback event."""
        from app.services import metadata_resolution

        anime_metadata = app.providers.mal.anime(media_id)
        if not self._is_played(payload):
            episode_number = max(0, episode_number - 1)

        max_progress = anime_metadata.get("max_progress")
        if (
            isinstance(max_progress, int)
            and max_progress > 0
            and episode_number > max_progress
        ):
            logger.warning(
                "Skipping anime mapping for MAL ID %s: episode %s exceeds max_progress %s",
                media_id,
                episode_number,
                max_progress,
            )
            return ANIME_EPISODE_REFUSED

        from integrations.imports import helpers as import_helpers

        event = getattr(self, "_source_event", None)
        reported_movie = (
            event is not None
            and event.reference.media_type == "movie"
            and anime_metadata.get("source") == Sources.MAL.value
            and str(anime_metadata.get("media_id")) == str(media_id)
            and anime_metadata.get("media_type") == MediaTypes.ANIME.value
            and (anime_metadata.get("details") or {}).get("format") == "Movie"
        )
        if event and event.reference.media_type == "movie" and (
            not reported_movie or user.group_scrobbled_anime
        ):
            return ANIME_EPISODE_REFUSED
        anime_item, _ = import_helpers.get_or_create_item_across_buckets(
            user=user,
            media_id=media_id,
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            defaults={
                "title": anime_metadata["title"],
                "image": anime_metadata["image"],
                **({"format": "Movie"} if reported_movie else {}),
            },
        )
        if reported_movie and not anime_item.format:
            app.models.Item.objects.filter(
                pk=anime_item.pk, format=anime_item.format
            ).update(format="Movie")
            anime_item.refresh_from_db()
        from app.services.floppy_identity import identity_for_item

        movie_event = (
            event
            if reported_movie
            and getattr(identity_for_item(anime_item), "kind", None) == "movie"
            else None
        )
        metadata_resolution.upsert_provider_links(
            anime_item,
            anime_metadata | {"media_id": str(media_id)},
            provider=Sources.MAL.value,
            provider_media_type=MediaTypes.ANIME.value,
        )

        anibridge_data = anime_mappings.fetch_mapping_data()
        mapping_entries = anime_mappings.find_entries_for_mal_id(
            anibridge_data, media_id
        )
        for mapping_entry in mapping_entries:
            tmdb_id = mapping_entry.get("tmdb_id")
            tvdb_id = mapping_entry.get("tvdb_id")
            season_number = mapping_entry.get("season_number")
            episode_offset = mapping_entry.get("episode_offset") or 0

            if tmdb_id not in (None, ""):
                metadata_resolution.upsert_provider_links(
                    anime_item,
                    {
                        "media_id": str(tmdb_id),
                        "source": Sources.TMDB.value,
                        "media_type": MediaTypes.ANIME.value,
                        "identity_media_type": MediaTypes.TV.value,
                        "provider_external_ids": {"tmdb_id": str(tmdb_id)},
                    },
                    provider=Sources.TMDB.value,
                    provider_media_type=MediaTypes.TV.value,
                    season_number=season_number,
                    episode_offset=episode_offset,
                )

            if tvdb_id not in (None, ""):
                metadata_resolution.upsert_provider_links(
                    anime_item,
                    {
                        "media_id": str(tvdb_id),
                        "source": Sources.TVDB.value,
                        "media_type": MediaTypes.ANIME.value,
                        "identity_media_type": MediaTypes.TV.value,
                        "provider_external_ids": {"tvdb_id": str(tvdb_id)},
                    },
                    provider=Sources.TVDB.value,
                    provider_media_type=MediaTypes.TV.value,
                    season_number=season_number,
                    episode_offset=episode_offset,
                )

        if (
            user.group_scrobbled_anime
            and self._is_played(payload)
            and self._scrobble_to_grouped_anime(
                anime_item, episode_number, anibridge_data, payload, user
            )
        ):
            return True

        # A merged file finishes on its last episode, unless that one belongs
        # to the next MAL entry.
        offsets = self._merged_episode_offsets(payload)
        if offsets and self._is_played(payload):
            episode_number += offsets[-1]
            if isinstance(max_progress, int) and max_progress > 0:
                episode_number = min(episode_number, max_progress)

        return self._record_mapped_anime(user, anime_item, episode_number, anime_metadata["max_progress"], payload, movie_event)

    def _record_mapped_anime(self, user, anime_item, episode_number, max_progress, payload, movie_event):
        anime_instances = app.models.Anime.objects.filter(item=anime_item, user=user)
        current_instance = select_preferred_activity_entry(anime_instances)
        if movie_event and current_instance and current_instance.addressed_identity_id:
            current_instance = None

        if self._is_manual_mark(payload) and current_instance is not None:
            # A tap on something already watched is agreement: it adds no
            # rewatch row, and it never winds the saved progress back.
            if current_instance.status == Status.COMPLETED.value:
                return True
            episode_number = max(episode_number, current_instance.progress or 0)

        now = movie_event.occurred_at if movie_event else self._event_now()
        is_completed = episode_number == max_progress
        status = Status.COMPLETED.value if is_completed else Status.IN_PROGRESS.value

        if current_instance and current_instance.status != Status.COMPLETED.value:
            current_instance.progress = episode_number

            if is_completed:
                current_instance.end_date = now
                current_instance.status = status

            elif current_instance.status != Status.IN_PROGRESS.value:
                current_instance.start_date = now
                current_instance.status = status

            if current_instance.tracker.changed():
                self._save_flat_anime(
                    current_instance, movie_event if is_completed else None
                )
                logger.info(
                    "Updated existing anime instance to status: %s with progress %d",
                    current_instance.status,
                    episode_number,
                )
            else:
                logger.debug(
                    "No changes detected for existing anime instance: %s",
                    current_instance.item,
                )
        else:
            play = app.models.Anime(
                item=anime_item,
                user=user,
                progress=episode_number,
                status=status,
                start_date=now if not is_completed else None,
                end_date=now if is_completed else None,
            )
            self._save_flat_anime(play, movie_event if is_completed else None)
            logger.info(
                "Created new anime instance with status: %s and progress %d",
                status,
                episode_number,
            )
        return True

    def _scrobble_to_grouped_anime(
        self, anime_item, mal_episode_number, mapping_data, payload, user
    ):
        """Log a MAL-mapped episode as grouped anime, converting a flat entry first.

        Returns False when no single TMDB season covers the MAL episode or the
        conversion is refused, so the caller keeps the flat entry.
        """
        from app.services import anime_migration

        target = anime_mappings.get_series_episode_from_mal(
            mapping_data, anime_item.media_id, mal_episode_number,
        )
        if target is None:
            return False
        tmdb_id, season_number, tmdb_episode = target

        if app.models.Anime.objects.filter(
            user=user,
            item=anime_item,
            migrated_to_item__isnull=True,
        ).exists():
            # The episode must be loggable before the flat entry goes: after
            # the conversion there's no flat entry to fall back to.
            if not self._tmdb_season_available(tmdb_id, season_number):
                logger.warning(
                    "Keeping MAL %s flat; TMDB %s season %s is unavailable",
                    anime_item.media_id,
                    tmdb_id,
                    season_number,
                )
                return False
            try:
                anime_migration.migrate_flat_anime_to_grouped(
                    user,
                    anime_item,
                    Sources.TMDB.value,
                )
            # A refused conversion, or TMDB being unreachable for its
            # preflight, keeps the flat entry so the play is still recorded.
            except (anime_migration.AnimeMigrationError, ProviderAPIError) as exc:
                logger.warning(
                    "Keeping MAL %s flat; per-episode conversion refused: %s",
                    anime_item.media_id,
                    exc,
                )
                return False
            logger.info(
                "Converted MAL %s to per-episode tracking on scrobble",
                anime_item.media_id,
            )

        logged = self._handle_tv_episode(
            str(tmdb_id),
            season_number,
            tmdb_episode,
            payload,
            user,
            library_media_type=MediaTypes.ANIME.value,
        )
        if logged is None:
            # Past the conversion a flat fallback would start a second entry.
            logger.error(
                "Per-episode scrobble for MAL %s was not logged at TMDB %s S%sE%s",
                anime_item.media_id,
                tmdb_id,
                season_number,
                tmdb_episode,
            )
        return True

    def _queue_collection_metadata_update(self, payload, user, item):
        """Queue collection metadata update task if media server info is available.

        This is a no-op by default. Subclasses should override to implement
        collection metadata extraction for their specific media server.
        """
