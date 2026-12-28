# FORK: durable playback progress (resume positions) for third-party clients
# doing bidirectional sync (e.g. CrossWatch). Kept separate from
# fork_views_tracking.py for the same reason as fork_views_scrobble.py: this is
# a public integration surface, not a web-UI parity mirror. See issue #429.
#
# Movies/episodes are stored in app.models.PlaybackProgress; podcasts keep
# using Podcast.played_up_to_seconds, which the podcast UI already reads.
import logging
import threading
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus as HTTP  # noqa: N814

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import views as drf_views
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import APIException
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

import app.providers.tmdb
from app import checkin, checkin_session, live_playback
from app.helpers import build_provider_ids
from app.metadata_utils import read_only_provider_counts
from app.models import (
    TV,
    Item,
    MediaTypes,
    PlaybackProgress,
    Podcast,
    Sources,
    Status,
)
from app.models.episode_runtimes import usable_runtime_minutes
from app.providers import tvdb
from app.providers.services import ProviderAPIError
from app.services.episode_evidence import lock_episode_series, provider_manifests
from app.services.episode_matching import (
    EpisodeCatalogue,
    match_episode,
    verified_episode_ids,
)
from app.services.floppy_identity import identity_for_item, member_item_ids
from app.services.progress_changes import record_progress_change
from app.services.sync_lock import state_transaction
from app.services.tracking_hydration import ensure_item_metadata
from app.templatetags.app_tags import media_url
from integrations.oauth_scope_info import has_full_account_access

from .authentication import APIKeyAuthentication, BearerAuthentication
from .helpers import paginate_data, parse_limit_offset, try_parse_datetime_input
from .idempotency import execute_with_receipt
from .schema import FLOPPY_ADDRESS_PROPERTIES, FLOPPY_REFERENCE_PROPERTIES

logger = logging.getLogger(__name__)


def _async_update_live_playback(user_id, item, position_seconds, duration_seconds):
    """Fire-and-forget update of the live playback cache without blocking the request."""

    def _update():
        try:
            live_playback.update_playback_position(
                user_id=user_id,
                item=item,
                position_seconds=position_seconds,
                duration_seconds=duration_seconds,
            )
        except Exception:
            logger.warning(
                "Could not update live playback for progress write.", exc_info=True
            )
        finally:
            # Prevents connection leaks in the pool, as Django does not automatically close DB connections
            # when manual threads end.
            from django.db import connections

            connections.close_all()

    thread = threading.Thread(target=_update, daemon=True)
    thread.start()


MEDIA_TYPES = (
    MediaTypes.MOVIE.value,
    MediaTypes.EPISODE.value,
    MediaTypes.PODCAST.value,
)
_VIDEO_MEDIA_TYPES = (MediaTypes.MOVIE.value, MediaTypes.EPISODE.value)
_EXTERNAL_ID_KEYS = {
    "tmdb": "tmdb_id",
    "imdb": "imdb_id",
    "tvdb": "tvdb_id",
    "unknown": "unknown_id",
}
_PODCAST_COMPLETED_STATUS = 3  # playingStatus from the podcast provider APIs
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _coerce_position(value):
    """Return a non-negative int, or raise ValueError."""
    position = int(value)
    if position < 0:
        msg = "must be >= 0"
        raise ValueError(msg)
    return position


def _detail_url(item):
    """Return the detail URL for an Item, or None."""
    if item is None:
        return None
    try:
        return media_url(item) or None
    except Exception:
        return None


def resolve_show_tmdb_id(media_type, ids):
    """Resolve an `ids` object to a TMDB movie/show id, or None.

    Tries the ids we've already persisted before falling back to a single
    network `find()` calls — unlike the live-playback card this feeds a durable
    write, so it must not guess.
    """
    if ids.get("tmdb"):
        return str(ids["tmdb"])

    if ids.get("unknown"):
        find_response = app.providers.tmdb.find(ids["unknown"], "tmdb_id")
        result_key = (
            "movie_results" if media_type == MediaTypes.MOVIE.value else "tv_results"
        )
        results = find_response.get(result_key) or []
        if len(results) == 1:
            return str(results[0]["id"])

    for key in ("imdb", "tvdb"):
        if not ids.get(key):
            continue
        entity = (
            MediaTypes.MOVIE.value
            if media_type == MediaTypes.MOVIE.value
            else MediaTypes.TV.value
        )
        known = list(
            Item.objects.filter(
                source=Sources.TMDB.value,
                media_type=entity,
                **{f"provider_external_ids__{_EXTERNAL_ID_KEYS[key]}": str(ids[key])},
            )
            .order_by()
            .values_list("media_id", flat=True)
            .distinct()[:2]
        )
        if len(known) == 1:
            return known[0]

    for key in ("imdb", "tvdb"):
        if not ids.get(key):
            continue
        find_response = app.providers.tmdb.find(ids[key], f"{key}_id")
        result_key = (
            "movie_results" if media_type == MediaTypes.MOVIE.value else "tv_results"
        )
        results = find_response.get(result_key) or []
        if len(results) == 1:
            return str(results[0]["id"])
    return None


class AmbiguousEpisode(APIException):
    """Episode coordinates lack a unique, verified destination in the requested order."""

    status_code = HTTP.CONFLICT
    default_detail = {
        "code": "ambiguous_episode",
        "detail": "The episode could not be uniquely identified in the requested provider order.",
    }


@dataclass(frozen=True)
class EpisodeAddress:
    """A translated coordinate and the catalog revisions that supported it."""

    series: str
    season: int
    episode: int
    native_id: str | None = None
    tvdb_series: str | None = None
    revisions: tuple = ()
    source: str = "tmdb"
    peer_address: tuple | None = None
    direct_claims: tuple = ()
    tmdb_series: str | None = None

    def local_home(self, user):
        """Use an already tracked provider home only when its episode is proved."""
        if not self.native_id:
            return self
        if self.source == "tvdb":
            homes = Q(item__source="tvdb", item__media_id=self.series)
            if self.tmdb_series:
                homes |= Q(item__source="tmdb", item__media_id=self.tmdb_series)
            homes |= Q(
                item__source="tmdb",
                item__provider_external_ids__tvdb_id=self.series,
            )
        else:
            homes = Q(item__source="tmdb", item__media_id=self.series)
            if self.tvdb_series:
                homes |= Q(item__source="tvdb", item__media_id=self.tvdb_series)
        tracked = list(
            TV.objects.select_for_update()
            .filter(homes, user=user)
            .values_list(
                "item__source", "active_episode_order_id", "item__library_media_type"
            )
        )
        if self.source == "tvdb":
            native_tracked = [row for row in tracked if row[0] == "tvdb"]
            if native_tracked:
                tracked = native_tracked
        if len(tracked) > 1 or (
            tracked and (tracked[0][1] or tracked[0][2] == MediaTypes.ANIME.value)
        ):
            raise AmbiguousEpisode
        if tracked and tracked[0][0] == "tvdb":
            if self.source == "tvdb":
                return self
            if not self.peer_address:
                raise AmbiguousEpisode
            season, episode, native_id = self.peer_address
            tvdb_revisions = tuple(r for r in self.revisions if r[0] == "tvdb")
            return EpisodeAddress(
                self.tvdb_series,
                season,
                episode,
                native_id,
                self.tvdb_series,
                tvdb_revisions,
                source="tvdb",
            )
        if self.source == "tvdb" and tracked:
            raise AmbiguousEpisode
        return self

    def item(self, user, *, create):
        """Find the exact physical episode; bind a native ID only on first creation."""
        item = _find_existing_item(
            MediaTypes.EPISODE.value,
            self.series,
            self.season,
            self.episode,
            self.source,
        )
        if item is None and create:
            result = ensure_item_metadata(
                user,
                MediaTypes.EPISODE.value,
                self.series,
                self.source,
                season_number=self.season,
                episode_number=self.episode,
            )
            item = result.item
            if (
                item.source,
                item.media_id,
                item.season_number,
                item.episode_number,
                item.episode_order_id,
            ) != (self.source, self.series, self.season, self.episode, None):
                raise AmbiguousEpisode
            if self.native_id and result.created and not item.provider_episode_id:
                item.provider_episode_id = self.native_id
                item.save(update_fields=["provider_episode_id"])
        if item and self.native_id:
            if item.library_media_type not in (
                MediaTypes.TV.value,
                MediaTypes.EPISODE.value,
            ):
                raise AmbiguousEpisode
            if item.provider_episode_id and item.provider_episode_id != self.native_id:
                raise AmbiguousEpisode
            if not item.provider_episode_id:
                if item.provider_episode_id == "" and (
                    self.peer_address or len(self.revisions) > 1
                ):
                    raise AmbiguousEpisode
                item.provider_episode_id = self.native_id
                item.save(update_fields=["provider_episode_id"])
        return item

    def _check_revisions(self):
        for provider, series, revisions in self.revisions:
            current = (
                provider_manifests(provider, series)
                .filter(order_key__in=("", "default"), edition__in=("", "default"))
                .order_by("pk")
                .values_list("pk", "revision", "valid")
            )
            if tuple(current) != revisions:
                raise AmbiguousEpisode

    def _check_native(self):
        items = (
            Item.objects.select_for_update()
            .filter(
                source=self.source,
                media_id=self.series,
                media_type=MediaTypes.EPISODE.value,
                season_number=self.season,
                episode_number=self.episode,
                episode_order__isnull=True,
            )
            .order_by("pk")
            .values_list("provider_episode_id", flat=True)
        )
        if any(native_id and native_id != self.native_id for native_id in items):
            raise AmbiguousEpisode

    @contextmanager
    def for_write(self, user):
        """Hold both catalogs stable through all mutations to a translated episode."""
        if not self.native_id:
            if TV.objects.filter(
                user=user,
                item__source=self.source,
                item__media_id=self.series,
                active_episode_order__isnull=False,
            ).exists():
                raise AmbiguousEpisode
            yield self
            return
        pairs = [(p, series) for p, series, _ in self.revisions] or [
            (self.source, self.series)
        ]
        if self.tvdb_series:
            pairs.append(("tvdb", self.tvdb_series))
        with transaction.atomic(), read_only_provider_counts():
            lock_episode_series(pairs)
            self._check_revisions()
            local_address = self.local_home(user)
            local_address._check_native()
            if not self.revisions:
                local = EpisodeCatalogue(
                    self.source,
                    self.series,
                    "tvdb" if self.source == "tmdb" else "tmdb",
                )
                _, conflict = local.identity(
                    (self.season, self.episode), self.native_id, require_listing=False
                )
                if conflict:
                    raise AmbiguousEpisode
                for provider, claimed_id in self.direct_claims:
                    known, conflict = local.foreign_id(
                        "episode", self.native_id, provider
                    )
                    if conflict or (known and known != claimed_id):
                        raise AmbiguousEpisode
            yield local_address
            self._check_revisions()
            if self.local_home(user) != local_address:
                raise AmbiguousEpisode
            local_address._check_native()


def _resume_episode_address_via_tmdb(
    ids, season, episode, coordinate_source=None, user=None, *, resolved_series=None
):
    """Resolve the supplied order to a series and retain the verified episode pair."""
    tmdb_id = resolved_series or ids.get("tmdb")
    tvdb_id = ids.get("tvdb")
    if ids.get("unknown") and not tmdb_id and not tvdb_id:
        unknown_id = str(ids["unknown"])
        find_response = app.providers.tmdb.find(unknown_id, "tmdb_id")
        results = find_response.get("tv_results") or []
        if len(results) == 1:
            tmdb_id = str(results[0]["id"])
        else:
            find_response = app.providers.tmdb.find(unknown_id, "tvdb_id")
            results = find_response.get("tv_results") or []
            if len(results) == 1:
                tvdb_id = unknown_id
                tmdb_id = str(results[0]["id"])
    imdb_only = not ids.get("tmdb") and not tvdb_id and not coordinate_source
    if imdb_only and not resolved_series:
        raise AmbiguousEpisode
    if ids.get("imdb") and resolved_series is None:
        results = (
            app.providers.tmdb.find(ids["imdb"], "imdb_id").get("tv_results") or []
        )
        if len(results) != 1 or (tmdb_id and str(results[0]["id"]) != str(tmdb_id)):
            raise AmbiguousEpisode
        tmdb_id = results[0]["id"]
    if not tmdb_id and tvdb_id:
        results = app.providers.tmdb.find(tvdb_id, "tvdb_id").get("tv_results") or []
        if len(results) == 1:
            tmdb_id = results[0]["id"]
    if not tmdb_id:
        raise AmbiguousEpisode
    tmdb_id = str(tmdb_id)
    if coordinate_source == "tvdb" and not tvdb_id:
        coordinate_source = "tmdb"
    source_is_tmdb = coordinate_source == "tmdb" or (
        not coordinate_source
        and not tvdb_id
        and (not imdb_only or not tvdb.enabled(user))
    )
    peers = []
    if source_is_tmdb:
        if coordinate_source == "tmdb":
            return EpisodeAddress(tmdb_id, season, episode)
        other_home = Q(
            provider_switch_origin__source="tmdb",
            provider_switch_origin__media_id=tmdb_id,
        )
        other_home |= Q(item__provider_external_ids__tmdb_id=tmdb_id)
        if tmdb_id.isascii() and tmdb_id.isdecimal():
            other_home |= Q(item__provider_external_ids__tmdb_id=int(tmdb_id))
        if user:
            peers = list(
                TV.objects.filter(other_home, user=user, item__source="tvdb")
                .values_list("item__media_id", flat=True)
                .distinct()[:2]
            )
        if len(peers) > 1 or (peers and tvdb_id and str(tvdb_id) != peers[0]):
            raise AmbiguousEpisode
        if peers:
            tvdb_id = peers[0]
        elif not tvdb_id:
            return EpisodeAddress(tmdb_id, season, episode)
    official_tvdb = app.providers.tmdb.verified_tvdb_series_id(tmdb_id)
    if (
        not official_tvdb
        or (tvdb_id and str(tvdb_id) != official_tvdb)
        or not tvdb.series_accepts_tmdb_id(official_tvdb, tmdb_id)
    ):
        raise AmbiguousEpisode
    if source_is_tmdb and not peers:
        return EpisodeAddress(tmdb_id, season, episode)
    source = EpisodeCatalogue("tvdb", official_tvdb, "tmdb")
    target = EpisodeCatalogue("tmdb", tmdb_id, "tvdb")
    revisions = tuple(
        (c.provider, c.series_id, tuple(c.revisions)) for c in (source, target)
    )
    if source_is_tmdb:
        peer_address = match_episode(target, source, season, episode)
        if not peer_address:
            raise AmbiguousEpisode
        return EpisodeAddress(
            tmdb_id,
            season,
            episode,
            target.identity((season, episode))[0],
            official_tvdb,
            revisions,
            peer_address=peer_address,
        )
    translated = match_episode(source, target, season, episode)
    if not translated or (
        coordinate_source is None
        and (ids.get("tmdb") or imdb_only)
        and translated[:2] != (season, episode)
    ):
        if (
            coordinate_source == "tvdb"
            and not translated
            and not (
                user
                and TV.objects.filter(
                    user=user, item__source="tmdb", item__media_id=tmdb_id
                ).exists()
            )
        ):
            native_id, conflict = source.identity((season, episode))
            if native_id and not conflict:
                tvdb_revisions = tuple(r for r in revisions if r[0] == "tvdb")
                return EpisodeAddress(
                    official_tvdb,
                    season,
                    episode,
                    native_id,
                    official_tvdb,
                    tvdb_revisions,
                    source="tvdb",
                )
        raise AmbiguousEpisode
    return EpisodeAddress(
        tmdb_id,
        *translated,
        tvdb_series=official_tvdb,
        revisions=revisions,
        peer_address=(season, episode, source.identity((season, episode))[0]),
    )


def _tvdb_series_matches_tmdb(series_id, tmdb_id):
    if str(tvdb.series_tmdb_id(series_id) or "") != str(tmdb_id):
        return False
    return tvdb.series_accepts_tmdb_id(series_id, str(tmdb_id))


def _native_tvdb_address(tvdb_id, season, episode, user, *, direct=False, tmdb_id=None):
    """Resolve one TVDB coordinate without requiring a TMDB episode mapping."""
    if not tvdb.enabled(user):
        logger.debug(
            "_native_tvdb_address: TVDB not enabled for user %s",
            user.pk if user else None,
        )
        return None
    if direct:
        try:
            origin = tvdb.episode_by_id(tvdb_id)
        except ProviderAPIError as exc:
            if exc.status_code == HTTP.NOT_FOUND:
                logger.debug(
                    "_native_tvdb_address: episode_by_id %s not found", tvdb_id
                )
                return None
            raise
        if not isinstance(origin, dict) or (
            str(origin.get("season_number")) != str(season)
            or str(origin.get("episode_number")) != str(episode)
        ):
            logger.debug(
                "_native_tvdb_address: episode_by_id %s season/episode mismatch",
                tvdb_id,
            )
            return None
        series_id = str(origin.get("series_id") or "")
        native_id = str(origin.get("episode_id") or "")
        if not series_id or not native_id:
            logger.debug(
                "_native_tvdb_address: episode_by_id %s missing series_id/native_id",
                tvdb_id,
            )
            return None
    else:
        series_id = str(tvdb_id)
        native_id = None

    if not series_id or (tmdb_id and not _tvdb_series_matches_tmdb(series_id, tmdb_id)):
        logger.debug(
            "_native_tvdb_address: series_id %s does not match tmdb_id %s",
            series_id,
            tmdb_id,
        )
        return None

    catalogue = EpisodeCatalogue("tvdb", series_id, "tmdb")
    if direct:
        listed, conflict = catalogue.identity((season, episode), native_id)
        if conflict or listed != native_id:
            logger.debug(
                "_native_tvdb_address: direct identity conflict for %s S%sE%s",
                series_id,
                season,
                episode,
            )
            return None
    else:
        listed, conflict = catalogue.identity((season, episode))
        if conflict:
            logger.debug(
                "_native_tvdb_address: catalogue identity conflict for %s S%sE%s",
                series_id,
                season,
                episode,
            )
            return None
        if not listed:
            logger.debug(
                "_native_tvdb_address: catalogue has no listing for %s S%sE%s, trying TVDB API",
                series_id,
                season,
                episode,
            )
            try:
                with read_only_provider_counts():
                    metadata = tvdb.tv_with_seasons(series_id, [season])
            except ProviderAPIError as exc:
                if exc.status_code == HTTP.NOT_FOUND:
                    logger.debug(
                        "_native_tvdb_address: tv_with_seasons %s S%s not found",
                        series_id,
                        season,
                    )
                    return None
                raise
            if not isinstance(metadata, dict):
                logger.debug(
                    "_native_tvdb_address: tv_with_seasons %s returned non-dict",
                    series_id,
                )
                return None
            season_metadata = metadata.get(f"season/{season}") or {}
            if not isinstance(season_metadata, dict):
                logger.debug(
                    "_native_tvdb_address: tv_with_seasons %s S%s metadata not dict",
                    series_id,
                    season,
                )
                return None
            rows = season_metadata.get("episodes") or []
            if not isinstance(rows, list):
                logger.debug(
                    "_native_tvdb_address: tv_with_seasons %s S%s episodes not list",
                    series_id,
                    season,
                )
                return None
            matches = [
                row
                for row in rows
                if isinstance(row, dict)
                and str(row.get("episode_number")) == str(episode)
            ]
            if len(matches) != 1:
                logger.debug(
                    "_native_tvdb_address: tv_with_seasons %s S%sE%s found %d matches (expected 1)",
                    series_id,
                    season,
                    episode,
                    len(matches),
                )
                return None
            native_id = str(matches[0].get("provider_episode_id") or "")
            if not native_id:
                logger.debug(
                    "_native_tvdb_address: tv_with_seasons %s S%sE%s match has no provider_episode_id",
                    series_id,
                    season,
                    episode,
                )
                return None
            catalogue = EpisodeCatalogue("tvdb", series_id, "tmdb")
            listed, conflict = catalogue.identity((season, episode), native_id)
            if conflict or listed != native_id:
                logger.debug(
                    "_native_tvdb_address: post-fetch identity conflict for %s S%sE%s native_id=%s",
                    series_id,
                    season,
                    episode,
                    native_id,
                )
                return None
        else:
            # Katalog kennt die Folge bereits; ohne native_id faellt der Scrobble
            # auf den unverified TMDB-Pfad zurueck und scheitert mit 409.
            native_id = listed

    return EpisodeAddress(
        series_id,
        season,
        episode,
        native_id,
        revisions=(("tvdb", series_id, tuple(catalogue.revisions)),),
        source="tvdb",
        tmdb_series=str(tmdb_id) if tmdb_id else None,
    )


def tvdb_fallback_address(
    ids, season, episode, coordinate_source, user, resolved_series
):
    """Return a verified native TVDB address for an eligible request."""
    if ids.get("tmdb") or ids.get("imdb") or not ids.get("tvdb"):
        return None
    if coordinate_source not in (None, "tvdb"):
        return None

    tvdb_id = ids["tvdb"]
    if coordinate_source == "tvdb":
        address = _native_tvdb_address(
            tvdb_id,
            season,
            episode,
            user,
            tmdb_id=resolved_series,
        )
        if address:
            return address
        return _native_tvdb_address(
            tvdb_id,
            season,
            episode,
            user,
            direct=True,
            tmdb_id=resolved_series,
        )

    direct = _native_tvdb_address(
        tvdb_id,
        season,
        episode,
        user,
        direct=True,
        tmdb_id=resolved_series,
    )
    series = _native_tvdb_address(
        tvdb_id,
        season,
        episode,
        user,
        tmdb_id=resolved_series,
    )
    if direct and series:
        direct_identity = (
            direct.series,
            direct.season,
            direct.episode,
            direct.native_id,
        )
        series_identity = (
            series.series,
            series.season,
            series.episode,
            series.native_id,
        )
        if direct_identity != series_identity:
            raise AmbiguousEpisode
        return series
    return direct or series


def resume_episode_address(
    ids, season, episode, coordinate_source=None, user=None, *, resolved_series=None
):
    """Resolve an episode, retaining a verified native TVDB fallback."""
    if coordinate_source == "tvdb" and ids.get("tvdb"):
        address = tvdb_fallback_address(
            ids,
            season,
            episode,
            coordinate_source,
            user,
            resolved_series,
        )
        if address is not None:
            return address
    try:
        return _resume_episode_address_via_tmdb(
            ids,
            season,
            episode,
            coordinate_source,
            user,
            resolved_series=resolved_series,
        )
    except AmbiguousEpisode:
        address = tvdb_fallback_address(
            ids,
            season,
            episode,
            coordinate_source,
            user,
            resolved_series,
        )
        if address is not None:
            return address
        raise


def _find_existing_item(
    media_type, media_id, season_number, episode_number, source=Sources.TMDB.value
):
    """Cheap DB lookup for an already-known movie/episode Item.

    The same show can have Item rows in more than one library bucket
    (e.g. grouped anime on TV rows), so this can match either bucket;
    ordering by id keeps the choice deterministic. A resume position is
    bucket-agnostic, so picking the oldest row is safe here.
    """
    filters = {
        "source": source,
        "media_id": str(media_id),
        "media_type": media_type,
    }
    if media_type == MediaTypes.EPISODE.value:
        filters["season_number"] = season_number
        filters["episode_number"] = episode_number
        filters["episode_order__isnull"] = True
    return (
        Item.objects.filter(**filters)
        .select_related("floppy_identity")
        .order_by("id")
        .first()
    )


def resolve_video_item(user, media_type, ids, season_number, episode_number, *, create):
    """Resolve a movie/episode `ids` object to an Item, optionally creating it.

    When created, only the metadata Item is written — never a Movie/Episode
    tracking row — so pushing a resume position never fabricates watch history.
    """
    tmdb_id = resolve_show_tmdb_id(media_type, ids)
    if not tmdb_id:
        return None

    item = _find_existing_item(media_type, tmdb_id, season_number, episode_number)
    if item or not create:
        return item

    return ensure_item_metadata(
        user,
        media_type,
        str(tmdb_id),
        Sources.TMDB.value,
        season_number=season_number if media_type == MediaTypes.EPISODE.value else None,
        episode_number=(
            episode_number if media_type == MediaTypes.EPISODE.value else None
        ),
    ).item


def write_with_resume_item(user, data, *, create, write):
    """Run one atomic item write, retrying an ambiguous episode as native TVDB."""
    media_type = data["media_type"]
    ids = data["ids"]
    season, episode = data.get("season_number"), data.get("episode_number")

    if media_type != MediaTypes.EPISODE.value:
        try:
            item = resolve_video_item(
                user, media_type, ids, season, episode, create=create
            )
        except Exception:
            logger.warning(
                "Could not resolve media for playback progress.", exc_info=True
            )
            item = None
        return write(item)

    try:
        address = resume_episode_address(
            ids, int(season), int(episode), data.get("coordinate_source"), user
        )
    except AmbiguousEpisode:
        raise
    except Exception:
        logger.warning("Could not resolve media for playback progress.", exc_info=True)
        return write(None)

    def attempt_write(candidate):
        stack = ExitStack()
        try:
            local = stack.enter_context(candidate.for_write(user))
            item = local.item(user, create=create)
        except AmbiguousEpisode as exc:
            stack.__exit__(type(exc), exc, exc.__traceback__)
            raise
        except Exception as exc:
            stack.__exit__(type(exc), exc, exc.__traceback__)
            logger.warning(
                "Could not resolve media for playback progress.", exc_info=True
            )
            return write(None)
        with stack:
            return write(item)

    try:
        return attempt_write(address)
    except AmbiguousEpisode:
        fallback = tvdb_fallback_address(
            ids,
            int(season),
            int(episode),
            data.get("coordinate_source"),
            user,
            (
                address.series
                if address.source == "tmdb"
                else getattr(address, "tmdb_series", None)
            ),
        )
        if fallback is None:
            raise
    return attempt_write(fallback)


def _resolve_podcast(user, ids):
    """Resolve a podcast `ids` object to the user's existing Podcast row."""
    episode_uuid = ids.get("episode_uuid")
    if not episode_uuid:
        return None
    return (
        Podcast.objects.filter(user=user, episode__episode_uuid=str(episode_uuid))
        .select_related("item", "episode", "show")
        .order_by("-id")
        .first()
    )


def complete_playback_progress(user_id, item_id, *, event_at=None):
    """Close the resume point of an item that has just become watched.

    ``event_at`` is the receipt time of the webhook that marked it watched, and
    orders the closure as ``upsert_playback_progress`` orders a write: one older
    than ``last_event_at`` is dropped without saving, and an applied one
    advances the clock, so an older pause processed later cannot reopen it.
    Without it (UI, API) an open row closes and its clock is left alone.
    """
    if event_at is None:
        open_rows = PlaybackProgress.objects.filter(
            user_id=user_id,
            item_id=item_id,
            completed=False,
        ).select_related("user", "item")
        for progress in open_rows:
            with transaction.atomic():
                progress.completed = True
                progress.save(update_fields=["completed", "updated_at"])
                record_progress_change(
                    progress.user,
                    progress.item,
                    position_seconds=progress.position_seconds,
                    duration_seconds=progress.duration_seconds,
                    completed=True,
                )
        return

    event_time = datetime.fromtimestamp(event_at, tz=UTC)
    with state_transaction(user_id):
        progress = (
            PlaybackProgress.objects.select_for_update()
            .filter(user_id=user_id, item_id=item_id)
            .first()
        )
        if progress is None:
            return
        if progress.last_event_at and event_time < progress.last_event_at:
            logger.info(
                "Dropping out-of-order playback completion: event_at=%s "
                "last_event_at=%s",
                event_at,
                progress.last_event_at,
            )
            return
        progress.last_event_at = event_time
        # An already closed row only moves its clock, which is not a change.
        update_fields = ["last_event_at"]
        if not progress.completed:
            progress.completed = True
            update_fields += ["completed", "updated_at"]
        progress.save(update_fields=update_fields)


def upsert_playback_progress(
    user,
    item,
    position_seconds,
    duration_seconds=None,
    *,
    completed=False,
    preserve_position=False,
    preserve_duration=False,
    fill_missing_duration=False,
    preserve_completed=False,
    event_at=None,
):
    """Store playback progress while serializing updates for one item.

    The optional preservation flags are used by webhook events whose payload
    intentionally omits one field.  The row lock keeps those field-specific
    updates from becoming a stale read-modify-write race.

    ``event_at`` is when the source event was received, in epoch seconds with
    its fraction. An older event processed after a newer one (a queued play
    overtaking a scrobble) must not overwrite the newer row, so a write older
    than ``last_event_at`` is dropped without saving; an equal time applies in
    processing order. A row with no ``last_event_at`` (created before it
    existed, or only ever written without ``event_at``) has an unknown clock,
    so the next event applies and starts it. Writes without ``event_at`` (API,
    UI) always apply and leave the clock alone: they have no receipt time
    comparable to a webhook's.
    """
    position = 0 if position_seconds is None else position_seconds
    event_time = None if event_at is None else datetime.fromtimestamp(event_at, tz=UTC)
    with state_transaction(user.pk):
        progress, created = PlaybackProgress.objects.select_for_update().get_or_create(
            user=user,
            item=item,
            defaults={
                "position_seconds": position,
                "duration_seconds": duration_seconds,
                "completed": completed,
                "last_event_at": event_time,
            },
        )
        if created:
            return progress

        update_fields = []
        if event_time is not None:
            if progress.last_event_at and event_time < progress.last_event_at:
                logger.info(
                    "Dropping out-of-order playback progress: event_at=%s "
                    "last_event_at=%s",
                    event_at,
                    progress.last_event_at,
                )
                return progress
            progress.last_event_at = event_time

        if not preserve_position:
            progress.position_seconds = position
            update_fields.append("position_seconds")

        if fill_missing_duration:
            if progress.duration_seconds is None and duration_seconds is not None:
                progress.duration_seconds = duration_seconds
                update_fields.append("duration_seconds")
        elif not preserve_duration:
            progress.duration_seconds = duration_seconds
            update_fields.append("duration_seconds")

        if not preserve_completed:
            progress.completed = completed
            update_fields.append("completed")

        if update_fields:
            update_fields.append("updated_at")
        if event_time is not None:
            # A clock-only change is not a progress change, so it leaves
            # ``updated_at`` alone.
            update_fields.append("last_event_at")
        if update_fields:
            progress.save(update_fields=update_fields)
    return progress


def item_reference_maps(items, *, minimal=False, viewer=None):
    """Read parent shows and verified episode identifiers once for a response page."""
    from app.services.floppy_identity import identity_refs

    refs = identity_refs(items, viewer)
    episode_media_ids = {
        (item.source, item.media_id)
        for item in items
        if item.media_type == MediaTypes.EPISODE.value
    }
    if not episode_media_ids:
        return {}, {}, refs

    shows = (
        Item.objects.filter(
            media_type__in=(MediaTypes.TV.value, MediaTypes.ANIME.value),
            media_id__in=[media_id for _, media_id in episode_media_ids],
        )
        .select_related("floppy_identity")
        .order_by("id")
    )
    if minimal:
        shows = shows.only(
            "source",
            "media_id",
            "provider_external_ids",
            "library_media_type",
            "floppy_identity",
        )
    return (
        {(show.source, show.media_id, show.library_media_type): show for show in shows},
        verified_episode_ids(
            [item for item in items if item.media_type == MediaTypes.EPISODE.value]
        ),
        refs,
    )


def _backing_show(item, show_map):
    """Return the show row behind an episode item, or None for anything else."""
    if item.media_type != MediaTypes.EPISODE.value:
        return None
    bucket = (
        MediaTypes.ANIME.value
        if item.library_media_type == MediaTypes.ANIME.value
        else MediaTypes.TV.value
    )
    return show_map.get((item.source, item.media_id, bucket))


def item_reference(item, references):
    """Return what a client needs to tell one item from another.

    An episode shares its show's media_id, so without the season and episode
    numbers a change to one episode cannot be told from a change to any other.
    Episode Items are created without provider links, so their show-level ids
    (which is what clients match on) come from the show row.
    """
    shows, episode_ids, refs = references
    is_episode = item.media_type == MediaTypes.EPISODE.value
    show = _backing_show(item, shows)
    ids = build_provider_ids(show if is_episode else item)
    if is_episode and item.source in ("tmdb", "tvdb") and not item.episode_order_id:
        ids[item.source] = str(item.media_id)
    return {
        **refs.get(item.pk, {}),
        "season_number": item.season_number,
        "episode_number": item.episode_number,
        "ids": ids,
        **({"episode_ids": episode_ids.get(item.pk, {})} if is_episode else {}),
    }


def _serialize_progress(progress, references):
    """Serialize a PlaybackProgress row into the API entry shape."""
    item = progress.item
    show = _backing_show(item, references[0])
    reference = item_reference(item, references)
    image = item.image or (show.image if show else None)
    url = _detail_url(item) or (_detail_url(show) if show else None)

    return {
        "media_type": item.media_type,
        "source": item.source,
        "media_id": item.media_id,
        **reference,
        "title": item.title,
        "series_title": show.title if show else None,
        "image": image,
        "url": url,
        "position_seconds": progress.position_seconds,
        "duration_seconds": progress.duration_seconds,
        "completed": progress.completed,
        "updated_at": progress.updated_at,
    }


def _serialize_progress_minimal(progress, item):
    """Serialize a progress write response without expensive identity lookups.

    Includes the identity fields clients match on (ids, episode_ids, season,
    episode, series_title, image, url) but skips the floppy_identity group
    resolution that _serialize_progress performs for list endpoints.
    """
    from app.helpers import build_provider_ids
    from app.services.episode_matching import verified_episode_ids

    is_episode = item.media_type == MediaTypes.EPISODE.value
    ids_source = item
    show = None
    if is_episode:
        bucket = (
            MediaTypes.ANIME.value
            if item.library_media_type == MediaTypes.ANIME.value
            else MediaTypes.TV.value
        )
        show = (
            Item.objects.filter(
                media_type=bucket,
                media_id=item.media_id,
                source=item.source,
            )
            .order_by("id")
            .first()
        )
        if show:
            ids_source = show
    ids = build_provider_ids(ids_source)
    if is_episode and item.source in ("tmdb", "tvdb") and not item.episode_order_id:
        ids[item.source] = str(item.media_id)

    data = {
        "media_type": item.media_type,
        "source": item.source,
        "media_id": item.media_id,
        "season_number": item.season_number,
        "episode_number": item.episode_number,
        "ids": ids,
        "title": item.title,
        "series_title": show.title if show else None,
        "image": item.image or (show.image if show else None),
        "url": _detail_url(item) or (_detail_url(show) if show else None),
        "position_seconds": progress.position_seconds,
        "duration_seconds": progress.duration_seconds,
        "completed": progress.completed,
        "updated_at": progress.updated_at,
    }
    if is_episode:
        data["episode_ids"] = verified_episode_ids([item]).get(item.pk, {})
    return data


def _podcast_updated_at(podcast):
    """Best-effort mutation time for a podcast position.

    Rows last written before position_updated_at existed fall back to
    progressed_at.
    """
    return podcast.position_updated_at or podcast.progressed_at


def _serialize_podcast(podcast):
    """Serialize a Podcast row into the API entry shape."""
    item = podcast.item
    episode = podcast.episode

    duration_seconds = None
    if episode and episode.duration:
        duration_seconds = episode.duration
    elif item and (minutes := usable_runtime_minutes(item.runtime_minutes)):
        duration_seconds = minutes * 60

    return {
        "media_type": MediaTypes.PODCAST.value,
        "source": item.source if item else None,
        "media_id": item.media_id if item else None,
        "season_number": episode.season_number if episode else None,
        "episode_number": episode.episode_number if episode else None,
        "ids": {"episode_uuid": episode.episode_uuid} if episode else {},
        "title": item.title if item else None,
        "series_title": podcast.show.title if podcast.show else None,
        "image": item.image if item else None,
        "url": _detail_url(item),
        "position_seconds": podcast.played_up_to_seconds,
        "duration_seconds": duration_seconds,
        "completed": (
            podcast.last_seen_status == _PODCAST_COMPLETED_STATUS
            or podcast.status == Status.COMPLETED.value
        ),
        "updated_at": _podcast_updated_at(podcast),
    }


def _parse_list_filters(request):
    """Return (filters, error_response) for the GET query params."""
    raw_media_types = request.GET.get("media_type") or ""
    media_types = [part for part in raw_media_types.split(",") if part]
    invalid = [part for part in media_types if part not in MEDIA_TYPES]
    if invalid:
        return None, Response(
            {"detail": f"'media_type' must be one of {MEDIA_TYPES}."},
            status=HTTP.BAD_REQUEST,
        )

    updated_since = None
    raw_updated_since = request.GET.get("updated_since")
    if raw_updated_since:
        try:
            updated_since = try_parse_datetime_input(raw_updated_since)
        except (TypeError, ValueError):
            return None, Response(
                {"detail": "Invalid updated_since format."},
                status=HTTP.BAD_REQUEST,
            )

    completed = None
    raw_completed = request.GET.get("completed")
    if raw_completed is not None and raw_completed != "":
        if raw_completed.lower() not in ("true", "false"):
            return None, Response(
                {"detail": "'completed' must be 'true' or 'false'."},
                status=HTTP.BAD_REQUEST,
            )
        completed = raw_completed.lower() == "true"

    return {
        "media_types": media_types or list(MEDIA_TYPES),
        "updated_since": updated_since,
        "completed": completed,
    }, None


def identifier_error(data, media_type):
    """Return a 400 Response if the media identifiers are unusable, else None."""
    ids = data.get("ids") or {}
    if not isinstance(ids, dict):
        return Response({"detail": "'ids' must be an object."}, status=HTTP.BAD_REQUEST)
    coordinate_source = data.get("coordinate_source")
    if coordinate_source is not None and (
        media_type != MediaTypes.EPISODE.value
        or coordinate_source not in ("tmdb", "tvdb")
    ):
        return Response(
            {"detail": "'coordinate_source' must be tmdb or tvdb for an episode."},
            status=HTTP.BAD_REQUEST,
        )
    if media_type == MediaTypes.PODCAST.value:
        if not ids.get("episode_uuid"):
            return Response(
                {"detail": "'ids' must include 'episode_uuid' for podcasts."},
                status=HTTP.BAD_REQUEST,
            )
        return None

    if not any(ids.get(key) for key in _EXTERNAL_ID_KEYS):
        return Response(
            {"detail": "'ids' must include at least one of tmdb/imdb/tvdb."},
            status=HTTP.BAD_REQUEST,
        )

    if media_type == MediaTypes.EPISODE.value and (
        data.get("season_number") is None or data.get("episode_number") is None
    ):
        return Response(
            {
                "detail": (
                    "'season_number' and 'episode_number' are required "
                    "for media_type 'episode'."
                ),
            },
            status=HTTP.BAD_REQUEST,
        )

    if media_type == MediaTypes.EPISODE.value and any(
        not str(data[name]).isascii() or not str(data[name]).isdecimal()
        for name in ("season_number", "episode_number")
    ):
        return Response(
            {"detail": "Episode coordinates must be non-negative integers."},
            status=HTTP.BAD_REQUEST,
        )

    return None


def _seconds_error(data, *, require_position):
    """Return a 400 Response if the seconds fields are unusable, else None."""
    raw_position = data.get("position_seconds")
    if raw_position is None and require_position and "position_seconds" not in data:
        return Response(
            {
                "detail": (
                    "'position_seconds' is required (send null to clear "
                    "the saved position)."
                ),
            },
            status=HTTP.BAD_REQUEST,
        )

    for field in ("position_seconds", "duration_seconds"):
        value = data.get(field)
        if value is None:
            continue
        try:
            _coerce_position(value)
        except (TypeError, ValueError):
            return Response(
                {"detail": f"'{field}' must be an integer >= 0."},
                status=HTTP.BAD_REQUEST,
            )

    return None


def _write_request_error(data, *, require_position):
    """Return a 400 Response if the write payload is malformed, else None."""
    media_type = data.get("media_type")
    if media_type not in MEDIA_TYPES:
        return Response(
            {"detail": f"'media_type' must be one of {MEDIA_TYPES}."},
            status=HTTP.BAD_REQUEST,
        )

    return identifier_error(data, media_type) or _seconds_error(
        data,
        require_position=require_position,
    )


EPISODE_IDS_SCHEMA = {
    "type": "object",
    "description": "Verified provider identifiers for this episode. A missing or conflicting observation is omitted.",
    "properties": {provider: {"type": "string"} for provider in _EXTERNAL_ID_KEYS},
}


_ENTRY_SCHEMA = {
    "type": "object",
    "properties": {
        "media_type": {"type": "string", "enum": list(MEDIA_TYPES)},
        "source": {"type": "string", "nullable": True},
        "media_id": {"type": "string", "nullable": True},
        "season_number": {"type": "integer", "nullable": True},
        "episode_number": {"type": "integer", "nullable": True},
        "ids": {
            "type": "object",
            "description": "An episode carries its parent show identifiers.",
        },
        **FLOPPY_REFERENCE_PROPERTIES,
        "episode_ids": EPISODE_IDS_SCHEMA,
        "title": {"type": "string", "nullable": True},
        "series_title": {"type": "string", "nullable": True},
        "image": {"type": "string", "nullable": True},
        "url": {"type": "string", "nullable": True},
        "position_seconds": {"type": "integer", "nullable": True},
        "duration_seconds": {"type": "integer", "nullable": True},
        "completed": {"type": "boolean"},
        "updated_at": {"type": "string", "format": "date-time", "nullable": True},
    },
}

COORDINATE_SOURCE_SCHEMA = {
    "type": "string",
    "enum": ["tmdb", "tvdb"],
    "description": "Provider whose default season and episode numbers are supplied.",
}


_WRITE_SCHEMA = {
    "type": "object",
    "required": ["media_type", "ids"],
    "properties": {
        "media_type": {"type": "string", "enum": list(MEDIA_TYPES)},
        "ids": {
            "type": "object",
            "description": (
                "Movies: at least one of tmdb/imdb/tvdb. Episodes: series IDs under those keys. "
                "Podcasts: episode_uuid (Pocket Casts UUID or RSS GUID)."
            ),
            "properties": {
                "tmdb": {"type": "string", "nullable": True},
                "imdb": {"type": "string", "nullable": True},
                "tvdb": {"type": "string", "nullable": True},
                "episode_uuid": {"type": "string", "nullable": True},
            },
        },
        "coordinate_source": COORDINATE_SOURCE_SCHEMA,
        "season_number": {
            "type": "integer",
            "nullable": True,
            "description": "Required for media_type 'episode'.",
        },
        "episode_number": {
            "type": "integer",
            "nullable": True,
            "description": "Required for media_type 'episode'.",
        },
        "position_seconds": {
            "type": "integer",
            "nullable": True,
            "description": "Absolute resume position. null clears it.",
        },
        "duration_seconds": {"type": "integer", "nullable": True},
        "completed": {"type": "boolean", "nullable": True},
    },
}

_DETAIL_SCHEMA = {"type": "object", "properties": {"detail": {"type": "string"}}}
EPISODE_CONFLICT_SCHEMA = {
    "type": "object",
    "required": ["code", "detail"],
    "properties": {
        "code": {"type": "string", "enum": ["ambiguous_episode"]},
        "detail": {"type": "string"},
    },
}


# /api/v1/playback/progress/
class PlaybackProgressView(drf_views.APIView):
    """Durable resume positions for movies, episodes and podcasts.

    Complements /api/v1/scrobble/, which can push playback progress in but
    can't read saved positions back out. Positions here are written by API
    clients, by scrobble 'stop', and by media-server webhooks reporting a
    position (Plex pause/resume/stop/scrobble, Jellyfin pause/stop,
    Emby stop).
    """

    @extend_schema(
        description=(
            "List saved resume positions, newest first. Supports "
            "?updated_since= for delta sync, ?media_type= (comma separated) "
            "and ?completed=true|false, plus the standard limit/offset."
        ),
        responses={
            200: {
                "type": "object",
                "properties": {
                    "pagination": {"type": "object"},
                    "results": {"type": "array", "items": _ENTRY_SCHEMA},
                },
            },
            400: _DETAIL_SCHEMA,
        },
    )
    def get(self, request):
        """Return the user's saved resume positions."""
        limit, offset, error = parse_limit_offset(request)
        if error:
            return error

        filters, error = _parse_list_filters(request)
        if error:
            return error

        entries = []
        video_types = [
            media_type
            for media_type in filters["media_types"]
            if media_type in _VIDEO_MEDIA_TYPES
        ]
        if video_types:
            entries.extend(self._video_entries(request.user, video_types, filters))
        if MediaTypes.PODCAST.value in filters["media_types"]:
            entries.extend(self._podcast_entries(request.user, filters))

        entries.sort(key=lambda entry: entry["updated_at"] or _EPOCH, reverse=True)
        return Response(paginate_data(request, entries, limit, offset), status=HTTP.OK)

    def _video_entries(self, user, media_types, filters):
        """Serialize PlaybackProgress rows matching the request filters."""
        queryset = PlaybackProgress.objects.filter(
            user=user,
            item__media_type__in=media_types,
        ).select_related("item__floppy_identity")
        if filters["updated_since"]:
            queryset = queryset.filter(updated_at__gte=filters["updated_since"])
        if filters["completed"] is not None:
            queryset = queryset.filter(completed=filters["completed"])

        rows = list(queryset)
        references = item_reference_maps([row.item for row in rows], viewer=user)
        return [_serialize_progress(row, references) for row in rows]

    def _podcast_entries(self, user, filters):
        """Serialize Podcast rows that carry a resume position."""
        queryset = Podcast.objects.filter(
            user=user,
            played_up_to_seconds__gt=0,
        ).select_related("item", "episode", "show")

        entries = [_serialize_podcast(podcast) for podcast in queryset]
        since = filters["updated_since"]
        if since:
            entries = [
                entry
                for entry in entries
                if entry["updated_at"] and entry["updated_at"] >= since
            ]
        if filters["completed"] is not None:
            entries = [
                entry for entry in entries if entry["completed"] == filters["completed"]
            ]
        return entries

    @extend_schema(
        description=(
            "Set an absolute resume position. Sending "
            '"position_seconds": null clears it, for clients that cannot '
            "send a DELETE body. Movies/episodes create the metadata item "
            "if it isn't known yet, without creating a watch record; "
            "podcasts require an already-tracked episode."
        ),
        request={"application/json": _WRITE_SCHEMA},
        responses={
            200: _ENTRY_SCHEMA,
            400: _DETAIL_SCHEMA,
            404: _DETAIL_SCHEMA,
            409: EPISODE_CONFLICT_SCHEMA,
        },
    )
    def put(self, request):
        """Set or clear a resume position."""

        def _execute():
            error = _write_request_error(request.data, require_position=True)
            if error:
                return error

            if request.data.get("position_seconds") is None:
                return self._clear(request)

            media_type = request.data.get("media_type")
            if media_type == MediaTypes.PODCAST.value:
                return self._put_podcast(request)
            return self._put_video(request, media_type)

        return execute_with_receipt(request, _execute)

    def _put_video(self, request, media_type):
        """Upsert a movie/episode position, creating the Item if needed."""
        data = request.data
        position = None
        duration = None
        written_item = None

        def write(item):
            nonlocal position, duration, written_item
            if item is None:
                return Response(
                    {"detail": "Could not resolve media."},
                    status=HTTP.NOT_FOUND,
                )

            position = _coerce_position(data.get("position_seconds"))
            raw_duration = data.get("duration_seconds")
            duration = (
                _coerce_position(raw_duration) if raw_duration is not None else None
            )
            written_item = item
            progress = upsert_playback_progress(
                request.user,
                item,
                position,
                duration,
                completed=bool(data.get("completed")),
            )
            return Response(
                _serialize_progress_minimal(progress, item),
                status=HTTP.OK,
            )

        response = write_with_resume_item(request.user, data, create=True, write=write)
        if response.status_code == HTTP.OK and written_item is not None:
            _async_update_live_playback(
                user_id=request.user.id,
                item=written_item,
                position_seconds=position,
                duration_seconds=duration,
            )
        return response

    def _put_podcast(self, request):
        """Write a podcast position onto the existing Podcast row."""
        podcast = _resolve_podcast(request.user, request.data.get("ids") or {})
        if podcast is None:
            return Response(
                {"detail": "No tracked podcast episode matches that episode_uuid."},
                status=HTTP.NOT_FOUND,
            )

        podcast.played_up_to_seconds = _coerce_position(
            request.data.get("position_seconds"),
        )
        podcast.position_updated_at = timezone.now()
        update_fields = ["played_up_to_seconds", "position_updated_at"]
        if request.data.get("completed"):
            podcast.status = Status.COMPLETED.value
            podcast.last_seen_status = _PODCAST_COMPLETED_STATUS
            update_fields += ["status", "last_seen_status"]
        podcast.save(update_fields=update_fields)

        return Response(_serialize_podcast(podcast), status=HTTP.OK)

    @extend_schema(
        description="Clear a saved resume position.",
        request={"application/json": _WRITE_SCHEMA},
        responses={
            204: None,
            400: _DETAIL_SCHEMA,
            404: _DETAIL_SCHEMA,
            409: EPISODE_CONFLICT_SCHEMA,
        },
    )
    def delete(self, request):
        """Clear a saved resume position."""

        def _execute():
            error = _write_request_error(request.data, require_position=False)
            if error:
                return error
            return self._clear(request)

        return execute_with_receipt(request, _execute)

    def _clear(self, request):
        """Delete the stored position for the identified media."""
        data = request.data
        media_type = data.get("media_type")

        if media_type == MediaTypes.PODCAST.value:
            podcast = _resolve_podcast(request.user, data.get("ids") or {})
            if podcast is None:
                return Response(
                    {"detail": "No tracked podcast episode matches that episode_uuid."},
                    status=HTTP.NOT_FOUND,
                )
            podcast.played_up_to_seconds = None
            podcast.position_updated_at = timezone.now()
            podcast.save(
                update_fields=["played_up_to_seconds", "position_updated_at"],
            )
            return Response(status=HTTP.NO_CONTENT)

        def write(item):
            if item is None:
                return Response(
                    {"detail": "Could not resolve media."},
                    status=HTTP.NOT_FOUND,
                )

            # A position is bucket-agnostic, but the same provider media can have
            # an Item row per library bucket and a check-in may have saved against
            # any of them, so clear every one or the delete can succeed and leave
            # the position behind (#1873).
            same_media = Item.objects.filter(
                source=item.source,
                media_id=item.media_id,
                media_type=item.media_type,
                season_number=item.season_number,
                episode_number=item.episode_number,
                episode_order_id=item.episode_order_id,
            )
            with state_transaction(request.user.pk):
                scope = Q(item__in=same_media)
                if (identity := identity_for_item(item)) and (
                    identity.has_relationships or identity.shared_group_id
                ):
                    scope |= Q(item_id__in=member_item_ids(identity, request.user))
                PlaybackProgress.objects.filter(scope, user=request.user).delete()
            return Response(status=HTTP.NO_CONTENT)

        return write_with_resume_item(request.user, data, create=False, write=write)


_NOW_PLAYING_SCHEMA = {
    "type": "object",
    "properties": {
        **FLOPPY_ADDRESS_PROPERTIES,
        "active": {"type": "boolean"},
        "media_type": {"type": "string", "nullable": True},
        "source": {"type": "string", "nullable": True},
        "media_id": {"type": "string", "nullable": True},
        "ids": {"type": "object"},
        "episode_ids": EPISODE_IDS_SCHEMA,
        "title": {"type": "string", "nullable": True},
        "subtitle": {"type": "string", "nullable": True},
        "episode_code": {"type": "string", "nullable": True},
        "episode_title": {"type": "string", "nullable": True},
        "image": {"type": "string", "nullable": True},
        "status": {"type": "string", "nullable": True},
        "url": {"type": "string", "nullable": True},
        # A percentage rounded to two decimals, not an integer — 13.99 is
        # a value this really returns. Declared as `integer` since the
        # route was added, which would tell a generated client to
        # truncate it.
        "progress_percent": {"type": "number", "nullable": True},
        "offset_seconds": {"type": "integer", "nullable": True},
        "duration_seconds": {"type": "integer", "nullable": True},
        "updated_at": {"type": "string", "format": "date-time", "nullable": True},
        # Null for an episode, which carries a subtitle instead, and for
        # anything undated. A film has no subtitle line, so this is the
        # one other fact a client can show about it.
        "release_year": {"type": "integer", "nullable": True},
    },
}


def build_now_playing_payload(user):
    """Build the now-playing body for a user, or None when nothing is playing.

    Shared by the read route and the outgoing playback webhook so both speak
    exactly one shape; a client that parses one parses the other.
    """
    # The read route and webhook speak of one session: real playback first,
    # else the check-in that started first.
    slots = live_playback.active_slots(user.id)
    if not slots:
        return None
    slot = slots[0]
    state = live_playback.get_user_playback_state(user.id, slot=slot)
    if not state:
        return None

    card = live_playback.build_home_playback_card(user, slot=slot)
    if not card:
        # `build_home_playback_card` re-reads the cache and can find it gone —
        # the state expires lazily, on read. Treat a vanished session as
        # nothing playing rather than dereferencing None.
        return None

    state_item = live_playback._resolve_state_item(state)
    ids = {"ids": build_provider_ids(state_item)}
    if state.get("media_type") == MediaTypes.EPISODE.value:
        if state_item:
            reference = item_reference(
                state_item, item_reference_maps([state_item], minimal=True, viewer=user)
            )
            ids = {key: reference[key] for key in ("ids", "episode_ids")}
        else:
            ids = {"ids": {}, "episode_ids": {}}

    return {
        "active": True,
        "media_type": state.get("media_type"),
        "source": state.get("source"),
        "media_id": state.get("media_id"),
        **ids,
        **card.get("floppy_reference", {}),
        "title": card["title"],
        "subtitle": card["subtitle"],
        "episode_code": card["episode_code"],
        "episode_title": card["episode_title"],
        "image": card["image"],
        "status": card["status"],
        "url": card["details_url"],
        "progress_percent": card["progress_percent"],
        "offset_seconds": card["offset_seconds"],
        "duration_seconds": card["duration_seconds"],
        # A film has no subtitle line to render — `_resolve_card_subtitle`
        # builds one only for an episode — so the year is the one true thing a
        # client can put there. Null whenever the item is unknown or undated,
        # which a client must handle rather than printing an empty line.
        "release_year": (
            state_item.release_datetime.year
            if state_item is not None and state_item.release_datetime
            else None
        ),
        "updated_at": datetime.fromtimestamp(
            card["updated_at_ts"],
            tz=UTC,
        ).isoformat(),
    }


# /api/v1/playback/now-playing/
class NowPlayingView(drf_views.APIView):
    """Read-only snapshot of the user's active playback (from scrobble/webhook state)."""

    # Home-style endpoint: the Expo app authenticates with the signed-in
    # browser session, the same way the web Home endpoints do. Without
    # SessionAuthentication here DRF answers 403 for that session.
    authentication_classes = (
        BearerAuthentication,
        APIKeyAuthentication,
        SessionAuthentication,
    )

    @extend_schema(
        description=(
            "Return the user's current playback, sourced from the same live "
            "state the home page 'now playing' card renders. `active` is "
            "false with no other fields when nothing is playing."
        ),
        responses={200: _NOW_PLAYING_SCHEMA},
    )
    def get(self, request):
        """Return the user's active playback state, or {"active": false}."""
        payload = build_now_playing_payload(request.user)
        if payload is None:
            return Response({"active": False}, status=HTTP.OK)
        return Response(payload, status=HTTP.OK)


class FirstPartyCredential(BasePermission):
    """A browser session or the Floppy app's own full-access Bearer token.

    Playback controls are user actions, not a capability for integration
    tokens: scoped tokens and the legacy account key are refused.
    """

    def has_permission(self, request, view):
        """Allow a session login or a first-party full-account token."""
        if not request.user or not request.user.is_authenticated:
            return False
        if isinstance(request.successful_authenticator, SessionAuthentication):
            return True
        return has_full_account_access(request.auth)


class HomePlaybackCardsView(drf_views.APIView):
    """Home playback cards and their native check-in controls."""

    # A session (CSRF enforced by SessionAuthentication) or the built-in
    # app's Bearer device token; see FirstPartyCredential.
    authentication_classes = (BearerAuthentication, SessionAuthentication)
    permission_classes = (IsAuthenticated, FirstPartyCredential)

    @extend_schema(
        description="Return the signed-in user's active Home playback cards.",
        responses={
            200: {
                "type": "object",
                "properties": {
                    "cards": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": FLOPPY_ADDRESS_PROPERTIES,
                        },
                    },
                },
            }
        },
    )
    def get(self, request):
        """Project all active slots without returning check-in tokens."""
        cards = []
        for slot in live_playback.active_slots(request.user.id, include_saving=True):
            state = live_playback.get_user_playback_state(
                request.user.id, slot=slot, include_saving=True
            )
            card = live_playback.build_home_playback_card(
                request.user, slot=slot, include_saving=True
            )
            if not state or not card:
                continue
            source = state.get("source") or Sources.TMDB.value
            media_type = state.get("media_type")
            media_id = state.get("media_id")
            identity = {
                "source": source,
                "media_type": media_type,
                "media_id": str(media_id),
            }
            cards.append(
                {
                    "id": f"{source}-{media_type}-{media_id}",
                    **identity,
                    **card.get("floppy_reference", {}),
                    "title": card["title"],
                    "subtitle": card["subtitle"],
                    "episode_code": card["episode_code"],
                    "episode_title": card["episode_title"],
                    "image": card["image"],
                    "status": card["status"],
                    "stale_after_seconds": (
                        live_playback.PLAYBACK_PAUSE_STALE_SECONDS
                        if card["status"]
                        in (
                            live_playback.PLAYBACK_STATUS_PAUSED,
                            live_playback.PLAYBACK_STATUS_STOPPED,
                        )
                        else live_playback.PLAYBACK_HARD_STALE_SECONDS
                    ),
                    "url": card["details_url"],
                    "progress_percent": card["progress_percent"],
                    "offset_seconds": card["offset_seconds"],
                    "duration_seconds": card["duration_seconds"],
                    "updated_at": datetime.fromtimestamp(
                        card["updated_at_ts"],
                        tz=UTC,
                    ).isoformat(),
                    "actions": (
                        ["pause", "finish"]
                        if card["checkin_control"]
                        and card["checkin_control"]["action"] == "pause"
                        else (
                            ["stop", "cancel"]
                            if card["checkin_control"]
                            and card["checkin_control"]["action"] == "stop"
                            else []
                        )
                    ),
                }
            )
        return Response({"cards": cards}, status=HTTP.OK)

    @extend_schema(
        description=(
            "Stop or cancel a current Home check-in. The server resolves the "
            "check-in from the supplied card identity; no check-in token is exposed."
        ),
        request={
            "application/json": {
                "type": "object",
                "required": ["source", "media_type", "media_id", "action"],
                "properties": {
                    "source": {"type": "string"},
                    "media_type": {"type": "string"},
                    "media_id": {"type": "string"},
                    "action": {
                        "type": "string",
                        "enum": ["pause", "finish", "stop", "cancel"],
                    },
                },
            },
        },
        responses={204: None, 400: _DETAIL_SCHEMA, 502: _DETAIL_SCHEMA},
    )
    def post(self, request):
        """Run a current card action after resolving its server-owned control."""
        source = request.data.get("source")
        media_type = request.data.get("media_type")
        media_id = str(request.data.get("media_id", ""))
        action = request.data.get("action")
        if not all((source, media_type, media_id)) or action not in (
            "pause",
            "finish",
            "stop",
            "cancel",
        ):
            return Response(
                {"detail": "Invalid playback action."}, status=HTTP.BAD_REQUEST
            )

        control = None
        for slot in live_playback.active_slots(request.user.id):
            state = live_playback.get_user_playback_state(request.user.id, slot=slot)
            if not state or (
                (state.get("source") or Sources.TMDB.value) != source
                or state.get("media_type") != media_type
                or str(state.get("media_id")) != media_id
            ):
                continue
            control = checkin.card_control(request.user.id, state)
            break
        if control is None:
            return Response(
                {"detail": "This check-in is no longer active."},
                status=HTTP.BAD_REQUEST,
            )

        try:
            if action == "stop" and control["action"] == "stop":
                checkin_session.stop(request.user, source, media_type, media_id)
            elif action == "cancel" and control["action"] == "stop":
                checkin_session.cancel(request.user, source, media_type, media_id)
            elif action == "pause" and control["action"] == "pause":
                checkin.pause(request.user, media_type, media_id, source=source)
            elif action == "finish" and control["action"] == "pause":
                checkin.finish(request.user, media_type, media_id, source=source)
            else:
                return Response(
                    {"detail": "Unsupported check-in action."}, status=HTTP.BAD_REQUEST
                )
        except checkin.CheckInError as error:
            return Response({"detail": error.message}, status=HTTP.BAD_REQUEST)
        except Exception:
            logger.exception("Native playback action failed")
            return Response(
                {"detail": "Playback action failed."}, status=HTTP.BAD_GATEWAY
            )
        return Response(status=HTTP.NO_CONTENT)


class ProviderPreferenceView(drf_views.APIView):
    """Return the user's preferred provider for a given TMDB show ID.

    Used by third-party clients (e.g. Kodi plugin) to determine which
    coordinate_source to send when both TMDB and TVDB IDs are available.
    """

    @extend_schema(
        description=(
            "Return the user's preferred metadata provider (tvdb or tmdb) "
            "for a TV show, based on which provider the show is tracked under. "
            "Used by third-party clients to select the coordinate_source."
        ),
        parameters=[
            OpenApiParameter(
                name="tmdb",
                type=str,
                location=OpenApiParameter.QUERY,
                required=True,
                description="TMDB series ID",
            )
        ],
        responses={
            200: {
                "type": "object",
                "properties": {
                    "preferred_provider": {
                        "type": "string",
                        "enum": ["tmdb", "tvdb"],
                    }
                },
                "required": ["preferred_provider"],
            },
            400: _DETAIL_SCHEMA,
        },
    )
    def get(self, request):
        """Return the preferred provider for a TMDB show ID."""
        tmdb_id = request.query_params.get("tmdb")
        if not tmdb_id:
            return Response(
                {"detail": "'tmdb' query parameter is required."},
                status=HTTP.BAD_REQUEST,
            )
        tmdb_id = str(tmdb_id)

        tvdb_tracked = TV.objects.filter(
            user=request.user,
            item__source="tvdb",
            item__provider_external_ids__tmdb_id=tmdb_id,
        ).exists()
        if tvdb_tracked:
            return Response({"preferred_provider": "tvdb"})

        tmdb_tracked = TV.objects.filter(
            user=request.user,
            item__source="tmdb",
            item__media_id=tmdb_id,
        ).exists()
        if tmdb_tracked:
            return Response({"preferred_provider": "tmdb"})

        return Response({"preferred_provider": "tmdb"})
