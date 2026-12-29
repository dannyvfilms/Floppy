"""Opt-in durable archive of tracked media metadata and artwork.

``LOCAL_ARCHIVE`` turns the access-driven image cache into an ownership-driven
archive. The tracked library is inventoried in bounded batches, missing artwork
is fetched through ``app.image_cache``'s approved downloader, and a database
manifest pins the retained files so ordinary stale cleanup and Clear Cache
cannot remove them. The stored metadata fallback already used by detail pages
is filled once for records that were imported without it.

The archive deliberately does not mirror a provider catalogue. Only actual
tracking relations, their stored parent/child rows and first-class music and
podcast entities are included; list-only and collection-only entries are not a
tracking promise and are left to the ordinary cache. See
``docs/architecture/local-archive.md``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import uuid
from copy import copy
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.signing import BadSignature, Signer
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from app import image_cache
from app.artwork_sizes import card_image_url
from app.models import (
    TV,
    Album,
    AlbumTracker,
    Anime,
    ArchiveAsset,
    ArchiveAssetUrl,
    ArchiveEntry,
    Artist,
    ArtistTracker,
    BoardGame,
    Book,
    Comic,
    ComicIssue,
    Episode,
    Game,
    GameArtwork,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Music,
    Podcast,
    PodcastEpisode,
    PodcastShow,
    PodcastShowTracker,
    Season,
    Sources,
    Video,
)
from app.providers.services import ProviderAPIError, ProviderNotConfiguredError

logger = logging.getLogger(__name__)

ARCHIVE_SIGNER_SALT = "floppy.local-archive"
RECONCILE_DEDUPE_SECONDS = 60
TRANSIENT_RETRY_SECONDS = 60 * 60
MAX_RETRY_SECONDS = 24 * 60 * 60
DEFAULT_BATCH_SIZE = 100
STATUS_CACHE_SECONDS = image_cache.SETTING_CACHE_SECONDS

_MEDIA_MODELS = (
    TV,
    Season,
    Anime,
    Movie,
    Manga,
    Book,
    Comic,
    ComicIssue,
    Game,
    BoardGame,
    Music,
    Podcast,
    Video,
)
_VIDEO_ART_TYPES = {
    MediaTypes.TV.value,
    MediaTypes.SEASON.value,
    MediaTypes.EPISODE.value,
    MediaTypes.MOVIE.value,
    MediaTypes.ANIME.value,
}
_LOCAL_ONLY_SOURCES = {Sources.MANUAL.value}
_CORE_METADATA_FIELDS = (
    "title",
    "synopsis",
    "image",
    "release_datetime",
    "runtime_minutes",
    "genres",
)


def is_enabled() -> bool:
    """Return whether this instance opted into the local archive."""
    return bool(getattr(settings, "LOCAL_ARCHIVE", False))


def _hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _identity(kind: str, value: int | str) -> str:
    return f"{kind}:{value}"


def archive_token(asset: ArchiveAsset) -> str:
    """Return a signed, stable token for a retained asset."""
    return Signer(salt=ARCHIVE_SIGNER_SALT).sign(
        f"{asset.pk}:{asset.url_hash}",
    )


def _asset_from_token(token: str) -> ArchiveAsset | None:
    try:
        payload = Signer(salt=ARCHIVE_SIGNER_SALT).unsign(token)
        pk, url_hash = payload.split(":", 1)
        return ArchiveAsset.objects.select_related("entry").get(
            pk=int(pk),
            url_hash=url_hash,
        )
    except (BadSignature, ValueError, ArchiveAsset.DoesNotExist):
        return None


ARCHIVE_URL_CACHE_SECONDS = 300


def _forget_url_hint(url_hash: str) -> None:
    cache.delete(f"local_archive:url:{url_hash}")


def archived_url_for(url: str, request=None) -> str | None:
    """Return a stable archive URL for a URL with retained usable bytes."""
    if not is_enabled() or not image_cache.is_approved_url(url):
        return None
    url_hash = _hash(url)
    hint_key = f"local_archive:url:{url_hash}"
    hint = cache.get(hint_key)
    if hint is not None:
        if not hint:
            return None
        path = hint
        return request.build_absolute_uri(path) if request is not None else path

    asset = (
        ArchiveAsset.objects.filter(
            url_hash=url_hash,
            retained=True,
            status=ArchiveAsset.Status.READY,
        )
        .order_by("pk")
        .first()
    )
    if asset is None:
        alias = (
            ArchiveAssetUrl.objects.select_related("asset")
            .filter(url_hash=url_hash, asset__retained=True, asset__status=ArchiveAsset.Status.READY)
            .first()
        )
        asset = alias.asset if alias else None
    if asset is None or not image_cache.has_cached_image(asset.url):
        cache.set(hint_key, "", ARCHIVE_URL_CACHE_SECONDS)
        return None
    path = reverse("local_archive", kwargs={"token": archive_token(asset)})
    cache.set(hint_key, path, ARCHIVE_URL_CACHE_SECONDS)
    return request.build_absolute_uri(path) if request is not None else path


def archived_backdrop_for(source: str, media_type: str, media_id: str) -> str | None:
    """Return a retained backdrop's provider URL for normal image rewriting."""
    if not is_enabled():
        return None
    url = (
        ArchiveAsset.objects.filter(
            entry__tracked=True,
            entry__item__source=source,
            entry__item__media_type=media_type,
            entry__item__media_id=media_id,
            role="detail_backdrop",
            retained=True,
            status=ArchiveAsset.Status.READY,
        )
        .order_by("pk")
        .values_list("url", flat=True)
        .first()
    )
    return url if url and image_cache.has_cached_image(url) else None


def serve_archived_image(token: str, request):
    """Serve a retained archive asset without touching the provider."""
    asset = _asset_from_token(token)
    if asset is None:
        from django.http import HttpResponseNotFound

        return HttpResponseNotFound()
    return image_cache.serve_archived_image(asset.url, request)


@dataclass(frozen=True)
class _Entity:
    kind: str
    identity: str
    title: str = ""
    item_id: int | None = None


@dataclass
class _Inventory:
    entities: dict[tuple[str, str], _Entity] = field(default_factory=dict)

    def add(self, entity: _Entity) -> None:
        self.entities[(entity.kind, entity.identity)] = entity


def _add_item_items(inventory: _Inventory) -> None:
    tracked_ids: set[int] = set()
    for model in _MEDIA_MODELS:
        tracked_ids.update(
            model.objects.filter(status__isnull=False).values_list(
                "item_id",
                flat=True,
            ),
        )
    tracked_ids.update(
        Episode.objects.filter(status__isnull=False, item__isnull=False).values_list(
            "item_id",
            flat=True,
        ),
    )

    # A tracked show or season promises its stored seasons and episodes too:
    # the offline detail page and History list read those rows.
    parent_ids = set(
        Season.objects.filter(item_id__in=tracked_ids).values_list(
            "related_tv__item_id",
            flat=True,
        ),
    )
    parent_ids.update(
        Season.objects.filter(related_tv__item_id__in=tracked_ids).values_list(
            "item_id",
            flat=True,
        ),
    )
    episode_ids = set(
        Episode.objects.filter(
            related_season__item_id__in=tracked_ids | parent_ids,
            item__isnull=False,
        ).values_list("item_id", flat=True),
    )
    tracked_ids.update(season_id for season_id in parent_ids if season_id)
    tracked_ids.update(episode_id for episode_id in episode_ids if episode_id)

    for item in Item.objects.filter(id__in=tracked_ids).only("id", "title"):
        inventory.add(
            _Entity(
                kind=ArchiveEntry.Kind.ITEM,
                identity=_identity(ArchiveEntry.Kind.ITEM, item.pk),
                title=item.title or "",
                item_id=item.pk,
            )
        )


def _add_music_entities(inventory: _Inventory) -> None:
    album_ids = set(
        AlbumTracker.objects.values_list("album_id", flat=True),
    )
    artist_ids = set(
        ArtistTracker.objects.values_list("artist_id", flat=True),
    )
    artist_ids.update(
        Album.objects.filter(id__in=album_ids).values_list(
            "artist_id",
            flat=True,
        ),
    )
    for album in Album.objects.filter(id__in=album_ids).only("id", "title", "artist_id"):
        inventory.add(
            _Entity(
                kind=ArchiveEntry.Kind.ALBUM,
                identity=_identity(ArchiveEntry.Kind.ALBUM, album.pk),
                title=album.title or "",
            )
        )
        if album.artist_id:
            artist_ids.add(album.artist_id)
    for artist in Artist.objects.filter(id__in=artist_ids).only("id", "name"):
        inventory.add(
            _Entity(
                kind=ArchiveEntry.Kind.ARTIST,
                identity=_identity(ArchiveEntry.Kind.ARTIST, artist.pk),
                title=artist.name or "",
            )
        )


def _add_podcast_entities(inventory: _Inventory) -> None:
    show_ids = set(
        PodcastShowTracker.objects.values_list("show_id", flat=True),
    )
    show_ids.update(
        Podcast.objects.filter(status__isnull=False).values_list(
            "show_id",
            flat=True,
        ),
    )
    show_ids.discard(None)
    for show in PodcastShow.objects.filter(id__in=show_ids).only("id", "title"):
        inventory.add(
            _Entity(
                kind=ArchiveEntry.Kind.PODCAST_SHOW,
                identity=_identity(ArchiveEntry.Kind.PODCAST_SHOW, show.pk),
                title=show.title or "",
            )
        )
    for episode in PodcastEpisode.objects.filter(show_id__in=show_ids).only(
        "id",
        "title",
    ):
        inventory.add(
            _Entity(
                kind=ArchiveEntry.Kind.PODCAST_EPISODE,
                identity=_identity(
                    ArchiveEntry.Kind.PODCAST_EPISODE,
                    episode.pk,
                ),
                title=episode.title or "",
            )
        )


def tracked_entities() -> list[_Entity]:
    """Return the tracked union the archive promises to keep."""
    inventory = _Inventory()
    _add_item_items(inventory)
    _add_music_entities(inventory)
    _add_podcast_entities(inventory)
    return list(inventory.entities.values())


def tracked_item_ids() -> set[int]:
    """Return Item ids in the tracked archive scope."""
    return {
        entity.item_id
        for entity in tracked_entities()
        if entity.item_id is not None
    }


def tracked_item_queryset():
    """Return a queryset limited to Items the archive should fill."""
    return Item.objects.filter(id__in=tracked_item_ids())


def _scan_entries(batch_size: int = 500) -> uuid.UUID:
    """Upsert the tracked inventory and release entities no longer tracked."""
    scan = uuid.uuid4()
    now = timezone.now()
    entities = tracked_entities()
    for start in range(0, len(entities), batch_size):
        rows = [
            ArchiveEntry(
                kind=entity.kind,
                identity=entity.identity,
                title=entity.title,
                item_id=entity.item_id,
                tracked=True,
                last_scanned_at=now,
            )
            for entity in entities[start : start + batch_size]
        ]
        ArchiveEntry.objects.bulk_create(
            rows,
            update_conflicts=True,
            unique_fields=["kind", "identity"],
            update_fields=["title", "item_id", "tracked", "last_scanned_at"],
        )
    ArchiveEntry.objects.exclude(last_scanned_at=now).filter(tracked=True).update(
        tracked=False,
    )
    ArchiveAsset.objects.filter(entry__tracked=False, retained=True).update(
        retained=False,
    )
    return scan


def _release_assets(entry: ArchiveEntry) -> None:
    if entry.tracked:
        return
    entry.assets.update(retained=False)


def _entry_image_urls(
    entry: ArchiveEntry,
    *,
    allow_network: bool,
) -> list[tuple[str, str]]:
    """Return ``(role, url)`` pairs this entry needs, including the card size."""
    roles: list[tuple[str, str]] = []
    if entry.kind == ArchiveEntry.Kind.ITEM and entry.item_id:
        item = (
            Item.objects.filter(pk=entry.item_id)
            .only("id", "image", "source", "media_id", "media_type")
            .first()
        )
        if item:
            roles.append(("cover", item.image or ""))
            if item.source == Sources.IGDB.value or item.media_type == MediaTypes.GAME.value:
                artwork = GameArtwork.objects.filter(
                    source=item.source,
                    media_id=item.media_id,
                ).first()
                if artwork:
                    if artwork.logo_url:
                        roles.append(("logo", artwork.logo_url))
                    if artwork.backdrop_url:
                        roles.append(("backdrop", artwork.backdrop_url))
            if item.media_type in _VIDEO_ART_TYPES:
                from app import backdrops

                backdrop = backdrops.resolve_backdrop(item, allow_network=allow_network)
                if backdrop and backdrop != settings.IMG_NONE:
                    roles.append(("detail_backdrop", backdrop))
    elif entry.kind == ArchiveEntry.Kind.ARTIST:
        artist = Artist.objects.filter(
            pk=int(entry.identity.split(":", 1)[1]),
        ).only("image").first()
        if artist:
            roles.append(("cover", artist.image or ""))
    elif entry.kind == ArchiveEntry.Kind.ALBUM:
        album = Album.objects.filter(
            pk=int(entry.identity.split(":", 1)[1]),
        ).only("image").first()
        if album:
            roles.append(("cover", album.image or ""))
    elif entry.kind == ArchiveEntry.Kind.PODCAST_SHOW:
        show = PodcastShow.objects.filter(
            pk=int(entry.identity.split(":", 1)[1]),
        ).only("image").first()
        if show:
            roles.append(("cover", show.image or ""))
    elif entry.kind == ArchiveEntry.Kind.PODCAST_EPISODE:
        episode = PodcastEpisode.objects.filter(
            pk=int(entry.identity.split(":", 1)[1]),
        ).only("image").first()
        if episode:
            roles.append(("cover", episode.image or ""))
    # Cards ask the provider for a smaller file than the stored cover, which is
    # a different URL, so offline grids need their own copy of it.
    for role, url in list(roles):
        if role == "cover" and card_image_url(url) != url:
            roles.append(("card_cover", card_image_url(url)))
    return roles


def _storage_ready() -> bool:
    root = image_cache.cache_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        return os.access(root, os.W_OK)
    except OSError:
        return False


def _egress_allowed(source: str) -> bool:
    """Return whether a provider's own circuit breaker says it is reachable."""
    from app.providers.services import provider_is_down

    return not provider_is_down(source)


def _entry_source(entry: ArchiveEntry) -> str:
    """Return the provider whose circuit breaker governs this entry's fetch."""
    if entry.kind == ArchiveEntry.Kind.ITEM and entry.item_id:
        return (
            Item.objects.filter(pk=entry.item_id)
            .values_list("source", flat=True)
            .first()
            or ""
        )
    if entry.kind in {ArchiveEntry.Kind.ARTIST, ArchiveEntry.Kind.ALBUM}:
        return Sources.MUSICBRAINZ.value
    if entry.kind in {
        ArchiveEntry.Kind.PODCAST_SHOW,
        ArchiveEntry.Kind.PODCAST_EPISODE,
    }:
        show_id = entry.identity.split(":", 1)[-1]
        if entry.kind == ArchiveEntry.Kind.PODCAST_EPISODE:
            show_id = (
                PodcastEpisode.objects.filter(pk=int(show_id))
                .values_list("show_id", flat=True)
                .first()
                or ""
            )
        return (
            PodcastShow.objects.filter(pk=int(show_id))
            .values_list("source", flat=True)
            .first()
            or ""
        )
    return ""


def _next_attempt(attempts: int) -> datetime:
    delay = min(TRANSIENT_RETRY_SECONDS * (2 ** max(attempts - 1, 0)), MAX_RETRY_SECONDS)
    return timezone.now() + timedelta(seconds=delay)


def _save_asset_failure(
    asset: ArchiveAsset,
    reason: str,
    message: str = "",
    *,
    url: str = "",
) -> None:
    now = timezone.now()
    asset.attempts += 1
    asset.last_attempt_at = now
    asset.last_error = message or reason
    asset.failed_url_hash = _hash(url) if url else ""
    asset.failure_reason = reason
    if url and asset.status != ArchiveAsset.Status.READY:
        asset.url = url
        asset.url_hash = _hash(url)
    if reason in {"unsupported", "missing"}:
        # A permanent provider absence is not retried on every reconciliation;
        # the explicit retry action can reconsider it after a provider change.
        if asset.status != ArchiveAsset.Status.READY:
            asset.status = (
                ArchiveAsset.Status.UNSUPPORTED
                if reason == "unsupported"
                else ArchiveAsset.Status.MISSING
            )
        asset.next_attempt_at = None
    else:
        if asset.status != ArchiveAsset.Status.READY:
            asset.status = ArchiveAsset.Status.UNAVAILABLE
        asset.next_attempt_at = _next_attempt(asset.attempts)
    asset.save(
        update_fields=[
            "attempts",
            "last_attempt_at",
            "last_error",
            "status",
            "next_attempt_at",
            "url",
            "url_hash",
            "failed_url_hash",
            "failure_reason",
        ],
    )


def _process_asset(entry: ArchiveEntry, role: str, url: str) -> str:
    asset, _created = ArchiveAsset.objects.get_or_create(
        entry=entry,
        role=role,
        defaults={"retained": entry.tracked},
    )
    if not entry.tracked:
        if asset.retained:
            asset.retained = False
            asset.save(update_fields=["retained"])
        return "released"
    if not asset.retained:
        asset.retained = True

    if not url:
        now = timezone.now()
        if asset.status != ArchiveAsset.Status.READY:
            asset.status = ArchiveAsset.Status.MISSING
            asset.last_attempt_at = now
            asset.last_error = "entity has no artwork for this role"
            asset.next_attempt_at = None
            asset.save(
                update_fields=[
                    "retained",
                    "status",
                    "last_attempt_at",
                    "last_error",
                    "next_attempt_at",
                ],
            )
        elif asset.retained:
            asset.save(update_fields=["retained"])
        return "missing" if asset.status == ArchiveAsset.Status.MISSING else "ready"

    url_hash = _hash(url)
    now = timezone.now()
    _forget_url_hint(url_hash)
    if asset.failed_url_hash and asset.failed_url_hash != url_hash:
        asset.failed_url_hash = ""
        asset.failure_reason = ""
        asset.next_attempt_at = None
        asset.save(update_fields=["failed_url_hash", "failure_reason", "next_attempt_at"])
    if asset.status == ArchiveAsset.Status.READY and asset.url_hash == url_hash:
        if image_cache.has_cached_image(url):
            if asset.retained:
                asset.save(update_fields=["retained"])
            ArchiveAssetUrl.objects.update_or_create(
                url_hash=url_hash,
                defaults={"url": url, "asset": asset},
            )
            return "ready"
        asset.status = ArchiveAsset.Status.UNAVAILABLE
        asset.last_error = "archived file is missing"

    # The provider changed the URL. Keep a resolver alias for the new URL now,
    # so a failed replacement still serves the last good bytes instead of
    # losing the poster.
    if asset.status == ArchiveAsset.Status.READY and asset.url_hash != url_hash:
        ArchiveAssetUrl.objects.update_or_create(
            url_hash=url_hash,
            defaults={"url": url, "asset": asset},
        )

    if asset.next_attempt_at and asset.next_attempt_at > now:
        asset.save(update_fields=["retained", "status", "last_error"])
        return asset.status
    if (
        asset.failed_url_hash == url_hash
        and asset.failure_reason in {"missing", "unsupported"}
    ):
        # A replacement can fail permanently while the previous bytes remain ready.
        asset.save(update_fields=["retained"])
        return asset.status
    if (
        asset.status
        in {ArchiveAsset.Status.MISSING, ArchiveAsset.Status.UNSUPPORTED}
        and asset.url_hash == url_hash
        and asset.last_attempt_at is not None
    ):
        # A known absence for this exact URL is not retried on every scan; an
        # explicit retry clears the state.
        asset.save(update_fields=["retained"])
        return asset.status

    if not image_cache.is_approved_url(url):
        _save_asset_failure(asset, "unsupported", url=url)
        return asset.status

    if not _storage_ready():
        _save_asset_failure(
            asset,
            "unavailable",
            "archive storage is not writable",
            url=url,
        )
        return asset.status
    source = _entry_source(entry)
    if source and not _egress_allowed(source):
        _save_asset_failure(asset, "unavailable", "provider is marked down", url=url)
        return asset.status

    reason, content_type, size = image_cache.fetch_archive_image(url)
    if reason:
        _save_asset_failure(asset, reason, url=url)
        return asset.status

    # Point the alias at the bytes before publishing the new canonical URL, so
    # a page that saw the new provider URL can still be answered while a later
    # replacement fails.
    ArchiveAssetUrl.objects.update_or_create(
        url_hash=url_hash,
        defaults={"url": url, "asset": asset},
    )
    asset.url = url
    asset.url_hash = url_hash
    asset.status = ArchiveAsset.Status.READY
    asset.retained = True
    asset.bytes = size
    asset.content_type = content_type
    asset.attempts = 0
    asset.next_attempt_at = None
    asset.last_attempt_at = now
    asset.last_success_at = now
    asset.last_error = ""
    asset.failed_url_hash = ""
    asset.failure_reason = ""
    asset.save()
    return "ready"


def _missing_metadata_fields(item: Item) -> list[str]:
    missing = []
    for field_name in _CORE_METADATA_FIELDS:
        value = getattr(item, field_name, None)
        if value in (None, "", [], {}):
            missing.append(field_name)
    return missing


def _metadata_unavailable(entry: ArchiveEntry, error: str) -> str:
    entry.metadata_status = ArchiveEntry.MetadataStatus.UNAVAILABLE
    entry.last_error = error
    entry.next_metadata_attempt_at = _next_attempt(entry.metadata_attempts)
    entry.save(
        update_fields=[
            "metadata_attempts",
            "metadata_status",
            "last_error",
            "last_processed_at",
            "next_metadata_attempt_at",
        ],
    )
    return entry.metadata_status


def _process_metadata(entry: ArchiveEntry, *, allow_network: bool = True) -> str:
    if entry.kind != ArchiveEntry.Kind.ITEM or not entry.item_id:
        return entry.metadata_status
    item = Item.objects.filter(pk=entry.item_id).first()
    if item is None:
        return entry.metadata_status
    if item.source in _LOCAL_ONLY_SOURCES:
        entry.metadata_status = ArchiveEntry.MetadataStatus.UNSUPPORTED
        entry.last_error = "local-only item has no provider metadata"
        entry.save(update_fields=["metadata_status", "last_error"])
        return entry.metadata_status

    now = timezone.now()
    if item.metadata_fetched_at and entry.metadata_status != ArchiveEntry.MetadataStatus.PENDING:
        return entry.metadata_status
    if entry.next_metadata_attempt_at and entry.next_metadata_attempt_at > now:
        return entry.metadata_status
    if not allow_network:
        return entry.metadata_status

    from app import metadata_utils
    from app.tasks_metadata_cache import _fetch_item_metadata

    entry.metadata_attempts += 1
    entry.last_processed_at = now
    try:
        metadata = _fetch_item_metadata(item)
        if not isinstance(metadata, dict) or not metadata:
            return _metadata_unavailable(entry, "provider returned no metadata")
        candidate = copy(item)
        changed_fields = metadata_utils.apply_item_metadata(
            candidate,
            metadata,
            include_core=True,
            include_provider=True,
            include_release=True,
        )
        update_fields = []
        for name in changed_fields:
            value = getattr(candidate, name)
            if getattr(item, name) in (None, "", [], {}) and value not in (None, "", [], {}):
                setattr(item, name, value)
                update_fields.append(name)
        # The shared metadata updater handles descriptive fields. Archive the
        # missing identity and artwork fields as well, preserving stored values.
        for name, value in Item.title_fields_from_metadata(metadata).items():
            if not getattr(item, name) and value:
                setattr(item, name, value)
                update_fields.append(name)
        image = metadata.get("image")
        if not item.image and isinstance(image, str) and image.strip():
            item.image = image.strip()
            update_fields.append("image")
        if not item.genres:
            update_fields.extend(
                metadata_utils.apply_item_genres(
                    item, metadata_utils.extract_metadata_genres(metadata),
                ),
            )
        if not item.runtime_minutes:
            from app.stats_utils import parse_runtime_to_minutes

            details = metadata.get("details")
            details = details if isinstance(details, dict) else {}
            runtime = parse_runtime_to_minutes(
                metadata.get("runtime_minutes") or details.get("runtime"),
            )
            if runtime and runtime > 0:
                item.runtime_minutes = runtime
                update_fields.append("runtime_minutes")
        item.metadata_fetched_at = now
        update_fields.append("metadata_fetched_at")
        item.save(update_fields=update_fields)
    except (ProviderAPIError, ProviderNotConfiguredError) as error:
        return _metadata_unavailable(entry, str(error))
    except Exception as error:  # one bad record must not stop the batch
        logger.info("Local archive metadata fetch failed for %s: %s", entry, error)
        return _metadata_unavailable(entry, str(error))

    missing = _missing_metadata_fields(item)
    # A successful provider fetch that still leaves fields empty is a known
    # absence, not a pending retry: recording it here stops every nightly
    # pass from re-fetching metadata the provider genuinely does not have
    # (for example an episode with no artwork). Only a failed fetch, handled
    # above, backs off and retries.
    entry.metadata_status = ArchiveEntry.MetadataStatus.COMPLETE
    entry.missing_fields = missing
    entry.next_metadata_attempt_at = None
    entry.last_success_at = now
    entry.last_error = ""
    entry.save(
        update_fields=[
            "metadata_attempts",
            "metadata_status",
            "missing_fields",
            "last_processed_at",
            "last_success_at",
            "last_error",
            "next_metadata_attempt_at",
        ],
    )
    return entry.metadata_status


def _process_entry(
    entry: ArchiveEntry,
    *,
    allow_network: bool,
) -> dict[str, int]:
    counts = {"ready": 0, "pending": 0, "missing": 0, "unavailable": 0}
    if not entry.tracked:
        _release_assets(entry)
        return counts

    _process_metadata(entry, allow_network=allow_network)
    roles = _entry_image_urls(entry, allow_network=allow_network)
    for role, url in roles:
        result = _process_asset(entry, role, url)
        if result in counts:
            counts[result] += 1
    # A role that is temporarily unreported (for example a detail backdrop
    # whose short-lived Redis hint expired) keeps its last good bytes. Only an
    # explicit release or purge removes archive artwork.
    entry.last_processed_at = timezone.now()
    entry.save(update_fields=["last_processed_at"])
    return counts


def reconcile(*, batch_size: int = DEFAULT_BATCH_SIZE, allow_network: bool = True) -> dict:
    """Scan the tracked catalog and process one bounded batch of entries."""
    if not is_enabled():
        return {"enabled": False, "processed": 0}
    batch_size = max(int(batch_size), 0)
    _scan_entries()
    entries = list(
        ArchiveEntry.objects.filter(tracked=True)
        .order_by(F("last_processed_at").asc(nulls_first=True), "pk")[:batch_size],
    )
    counts = {"ready": 0, "pending": 0, "missing": 0, "unavailable": 0}
    for entry in entries:
        try:
            entry_counts = _process_entry(entry, allow_network=allow_network)
        except Exception as error:  # keep the bounded batch moving
            logger.exception("Local archive entry failed")
            entry.last_error = str(error)
            # Marked as checked so a full pass cannot loop on one bad row.
            entry.last_processed_at = timezone.now()
            entry.save(update_fields=["last_error", "last_processed_at"])
            continue
        for key, value in entry_counts.items():
            counts[key] += value
    return {
        "enabled": True,
        "processed": len(entries),
        "assets": counts,
        "status": status(),
    }


def has_unchecked_entries(since: datetime) -> bool:
    """Return whether a tracked entry has not been processed since ``since``."""
    return (
        ArchiveEntry.objects.filter(tracked=True)
        .exclude(last_processed_at__gte=since)
        .exists()
    )


def retry_unavailable() -> int:
    """Clear backoff and known absences so the next reconcile tries again."""
    now = timezone.now()
    entries = ArchiveEntry.objects.filter(
        metadata_status=ArchiveEntry.MetadataStatus.UNAVAILABLE,
    ).update(next_metadata_attempt_at=now)
    assets = ArchiveAsset.objects.filter(
        status=ArchiveAsset.Status.UNAVAILABLE,
    ).update(next_attempt_at=now, failed_url_hash="", failure_reason="")
    permanent = ArchiveAsset.objects.filter(
        status__in=[
            ArchiveAsset.Status.MISSING,
            ArchiveAsset.Status.UNSUPPORTED,
        ],
    ).update(
        status=ArchiveAsset.Status.PENDING, next_attempt_at=now,
        failed_url_hash="", failure_reason="",
    )
    replacements = ArchiveAsset.objects.filter(
        status=ArchiveAsset.Status.READY,
    ).exclude(failure_reason="").update(
        next_attempt_at=None, failed_url_hash="", failure_reason="",
    )
    return int(entries) + int(assets) + int(permanent) + int(replacements)


def request_reconcile(*, retry: bool = False) -> bool:
    """Queue a background reconcile once, deduplicated across workers."""
    if not is_enabled():
        return False
    if retry:
        retry_unavailable()
    # A full pass has its own key: a queued single batch must not swallow it.
    key = f"local_archive:reconcile_queued:{'full' if retry else 'batch'}"
    if not cache.add(key, True, RECONCILE_DEDUPE_SECONDS):
        return False
    from app.tasks_local_archive import reconcile_local_archive

    try:
        reconcile_local_archive.apply_async(
            kwargs={"full": True} if retry else {},
            countdown=10,
        )
    except Exception as error:  # a broker outage must not break tracking
        logger.warning("Could not queue local archive reconcile: %s", error)
        cache.delete(key)
        return False
    return True


def _unique_archived_bytes() -> int:
    total = 0
    urls = (
        ArchiveAsset.objects.filter(
            retained=True,
            status=ArchiveAsset.Status.READY,
        )
        .exclude(url="")
        .values_list("url", flat=True)
        .distinct()
    )
    for url in urls:
        data_path, _metadata_path = image_cache._paths(url)
        try:
            total += data_path.stat().st_size
        except OSError:
            continue
    return total


def status() -> dict:
    """Return the operator-facing archive summary."""
    enabled = is_enabled()
    entries = ArchiveEntry.objects.filter(tracked=True)
    assets = ArchiveAsset.objects.filter(entry__tracked=True)
    ready = assets.filter(status=ArchiveAsset.Status.READY, retained=True)
    pending = assets.filter(status=ArchiveAsset.Status.PENDING)
    missing = assets.filter(status=ArchiveAsset.Status.MISSING)
    unavailable = assets.filter(status=ArchiveAsset.Status.UNAVAILABLE)
    last_scan = entries.order_by("-last_scanned_at").values_list(
        "last_scanned_at",
        flat=True,
    ).first()
    last_result = (
        ArchiveEntry.objects.exclude(last_processed_at=None)
        .order_by("-last_processed_at")
        .values_list("last_processed_at", flat=True)
        .first()
    )
    return {
        "enabled": enabled,
        "tracked_entries": entries.count(),
        "tracked_items": entries.filter(kind=ArchiveEntry.Kind.ITEM).count(),
        "ready_assets": ready.count(),
        "pending_assets": pending.count(),
        "missing_assets": missing.count(),
        "unavailable_assets": unavailable.count(),
        "bytes": _unique_archived_bytes(),
        "last_scan_at": last_scan,
        "last_reconcile_at": last_result,
        "storage_writable": _storage_ready(),
    }
