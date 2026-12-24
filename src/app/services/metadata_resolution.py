"""Metadata provider resolution and grouped-anime helper utilities."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.db import IntegrityError, transaction

from app import config
from app.db_retry import run_retryable_db_operation, update_or_create_race_safe
from app.models import (
    Episode,
    Item,
    ItemProviderLink,
    MediaTypes,
    MetadataProviderPreference,
    Season,
    Sources,
    Status,
)
from app.providers import credentials, services
from integrations import anime_mapping

GROUPED_ANIME_PROVIDERS = {
    Sources.TMDB.value,
    Sources.TVDB.value,
}

logger = logging.getLogger(__name__)
PREFERENCE_NOT_LOADED = object()

if TYPE_CHECKING:
    from collections.abc import Callable

PROVIDER_EXTERNAL_ID_KEYS = {
    Sources.TMDB.value: "tmdb_id",
    Sources.TVDB.value: "tvdb_id",
    Sources.MAL.value: "mal_id",
}
EXTERNAL_ID_KEY_PROVIDERS = {
    key: provider for provider, key in PROVIDER_EXTERNAL_ID_KEYS.items()
}


@dataclass(slots=True)
class MetadataResolutionResult:
    """Resolved provider payload for a details page."""

    display_provider: str
    identity_provider: str
    mapping_status: str
    header_metadata: dict
    grouped_preview: dict | None
    provider_media_id: str | None
    preference: MetadataProviderPreference | None = None
    grouped_preview_target: dict | None = None


@dataclass(frozen=True, slots=True)
class MetadataProviderOption:
    """Template-ready metadata-provider option."""

    value: str
    label: str


@dataclass(frozen=True, slots=True)
class AnimeTMDBIdentity:
    """One exact TMDB identity resolved from a MAL title."""

    media_id: str
    media_type: str
    tvdb_id: str | None = None
    imdb_id: str | None = None


def provider_is_enabled(provider: str, user=None) -> bool:
    """Return whether a provider is configured for live use.

    ``user`` opts a provider back in when the credential can be personal rather
    than instance-wide; callers with no user get the instance-level answer.
    """
    spec = credentials.get_spec(provider)
    if spec is None:
        return True
    return credentials.is_configured(provider, user)


def available_metadata_sources(media_type: str, user=None) -> list[Sources]:
    """Return configured metadata sources for a route media type."""
    candidates = []
    for source in config.get_sources(media_type) or []:
        provider = source.value if isinstance(source, Sources) else str(source)
        if provider_is_enabled(provider, user):
            candidates.append(
                source if isinstance(source, Sources) else Sources(provider),
            )
    return candidates


def metadata_provider_label(provider: str) -> str:
    """Return the display label for a metadata-provider choice."""
    if provider == Sources.MANUAL.value:
        return "Custom"
    try:
        return Sources(provider).label
    except ValueError:
        return provider


def available_metadata_provider_values(
    media_type: str,
    *,
    identity_provider: str | None = None,
) -> list[str]:
    """Return the supported metadata-provider values for an item route."""
    from app import custom_metadata

    values: list[str] = []
    if media_type in {MediaTypes.TV.value, MediaTypes.ANIME.value}:
        values.extend(choice.value for choice in available_metadata_sources(media_type))
    elif identity_provider and provider_is_enabled(identity_provider):
        values.append(identity_provider)
    else:
        default_choices = available_metadata_sources(media_type)
        if default_choices:
            values.append(default_choices[0].value)

    if custom_metadata.supports_custom_provider(media_type):
        values.append(Sources.MANUAL.value)

    return list(dict.fromkeys(values))


def available_metadata_provider_options(
    media_type: str,
    *,
    identity_provider: str | None = None,
) -> list[MetadataProviderOption]:
    """Return template-ready provider choices for the metadata tab."""
    return [
        MetadataProviderOption(
            value=provider,
            label=metadata_provider_label(provider),
        )
        for provider in available_metadata_provider_values(
            media_type,
            identity_provider=identity_provider,
        )
    ]


def metadata_default_source(user, media_type: str) -> str:
    """Return the effective default display provider for a media type."""
    provider = None
    if user and getattr(user, "is_authenticated", False):
        if media_type == MediaTypes.TV.value:
            provider = getattr(user, "tv_metadata_source_default", None)
        elif media_type == MediaTypes.ANIME.value:
            provider = getattr(user, "anime_metadata_source_default", None)
        elif media_type == MediaTypes.BOOK.value:
            provider = getattr(user, "book_metadata_source_default", None)
        elif media_type in (MediaTypes.COMIC.value, MediaTypes.COMIC_ISSUE.value):
            provider = getattr(user, "comic_metadata_source_default", None)

    provider = provider or config.get_default_source_name(media_type).value
    if provider_is_enabled(provider, user):
        return provider

    available = [
        source
        for source in available_metadata_sources(media_type, user)
        if source.value not in config.NEVER_STAND_IN_SOURCES
    ]

    if media_type == MediaTypes.ANIME.value and provider in GROUPED_ANIME_PROVIDERS:
        # For anime the provider decides the library's storage shape, not just
        # which API supplies the metadata. Anime's source order is
        # [MAL, TMDB, TVDB], so the generic "first available" fallback below
        # would send a user who picked TVDB-but-has-no-API-key to flat MAL
        # rows, silently changing the shape of their library. Keep them on a
        # grouped provider whenever one is usable.
        grouped = [
            source for source in available if source.value in GROUPED_ANIME_PROVIDERS
        ]
        if grouped:
            return grouped[0].value

    return available[0].value if available else provider


def metadata_provider_preference(user, item: Item | None):
    """Read the preference for a single authenticated viewer and physical Item."""
    if item is not None and user and getattr(user, "is_authenticated", False):
        return MetadataProviderPreference.objects.filter(user=user, item=item).first()
    return None


def metadata_language_default(
    user,
    item: Item | None = None,
    *,
    preference=PREFERENCE_NOT_LOADED,
) -> str:
    """Return the effective preferred metadata language for a user/item."""
    if preference is PREFERENCE_NOT_LOADED:
        preference = metadata_provider_preference(user, item)
    if preference and preference.language:
        return preference.language

    language = None
    if user and getattr(user, "is_authenticated", False):
        language = getattr(user, "metadata_language", None) or None
    return language or settings.TMDB_LANG


def get_tracking_media_type(
    media_type: str,
    *,
    source: str | None = None,
    identity_media_type: str | None = None,
) -> str:
    """Return the persisted Item/media model type for a route."""
    if media_type == MediaTypes.ANIME.value and (
        identity_media_type == MediaTypes.TV.value or source in GROUPED_ANIME_PROVIDERS
    ):
        return MediaTypes.TV.value
    return media_type


def get_library_media_type(
    media_type: str,
    *,
    library_media_type: str | None = None,
) -> str:
    """Return the library bucket used for the route."""
    return library_media_type or media_type


def is_grouped_anime_route(
    media_type: str,
    *,
    source: str | None = None,
    identity_media_type: str | None = None,
    library_media_type: str | None = None,
) -> bool:
    """Return True when an anime route is backed by TV structure."""
    return (
        media_type == MediaTypes.ANIME.value
        and get_tracking_media_type(
            media_type,
            source=source,
            identity_media_type=identity_media_type,
        )
        == MediaTypes.TV.value
        and get_library_media_type(
            media_type,
            library_media_type=library_media_type,
        )
        == MediaTypes.ANIME.value
    )


def anime_library_visibility(user) -> tuple[bool, bool]:
    """Return whether grouped anime shows in the Anime and TV libraries.

    Grouped anime is one Item (a TV row in the anime bucket). ``anime_library_mode``
    decides which library surfaces it, so every list, search and filter path must
    read it the same way or the same query returns different rows depending on
    which code path served it.

    Returns ``(include_in_anime, include_in_tv)``.
    """
    mode = getattr(user, "anime_library_mode", MediaTypes.ANIME.value)
    return (
        mode in {MediaTypes.ANIME.value, "both"},
        mode in {MediaTypes.TV.value, "both"},
    )


def show_page_library(user, source, media_id, *, addressed_item=None) -> str:
    """Return the library of a season or episode page whose URL names none.

    The viewer's own tracking decides. Item rows are shared by every user and
    outlive tracking, so with nothing tracked they mean anime only when the show
    has no TV row. Otherwise a TV show turned into anime halfway through
    browsing (#2284).
    """
    if addressed_item is not None:
        libraries = {addressed_item.library_media_type}
    elif getattr(user, "anime_enabled", False):
        # One query: every show row, with whoever tracks it.
        rows = list(
            Item.objects.filter(
                source=source,
                media_id=media_id,
                media_type=MediaTypes.TV.value,
            ).values_list("library_media_type", "tv__user"),
        )
        libraries = {library for library, owner in rows if owner == user.pk} or {
            library for library, _ in rows
        }
    else:
        libraries = set()
    if libraries == {MediaTypes.ANIME.value}:
        return MediaTypes.ANIME.value
    return MediaTypes.TV.value


def prefers_grouped_anime(user) -> bool:
    """Return whether this user's Anime library stores TV-shaped grouped rows.

    The Anime library's storage shape follows the provider the user chose for
    it: MAL keeps flat per-cour Anime rows, TMDB/TVDB keep TV-shaped grouped
    rows. Read through `metadata_default_source`, which falls back when the
    chosen provider is disabled (e.g. TVDB with no API key).
    """
    if not getattr(user, "anime_enabled", False):
        return False
    return (
        metadata_default_source(user, MediaTypes.ANIME.value) in GROUPED_ANIME_PROVIDERS
    )


def find_existing_anime_home(user, tmdb_id=None, tvdb_id=None):
    """Return the user's existing Anime-library home for this show.

    Routing must be sticky. Once a show lives in the Anime library, every later
    episode belongs there too - whether or not the grouped-anime snapshot
    happened to load on this request, and whether or not the per-season mapping
    covers this particular episode. Without this the same show oscillates
    between libraries and accrues progress in both (discussion #967).

    The `ItemProviderLink` table is global by design - it caches a content fact,
    not user state - so the link lookup is unscoped while the Item queries are
    scoped to this user's tracking rows.

    Returns ``("grouped", item)`` for anime stored on TV rows, ``("flat", item)``
    for a MAL-sourced Anime row, or ``None``.
    """
    from django.db.models import Q

    identities = []
    if tmdb_id:
        identities.append((Sources.TMDB.value, str(tmdb_id)))
    if tvdb_id:
        identities.append((Sources.TVDB.value, str(tvdb_id)))
    if not identities:
        return None

    link_filter = Q()
    direct_filter = Q()
    for provider, provider_media_id in identities:
        link_filter |= Q(provider=provider, provider_media_id=provider_media_id)
        direct_filter |= Q(source=provider, media_id=provider_media_id)

    linked_item_ids = ItemProviderLink.objects.filter(
        link_filter,
        provider_media_type=MediaTypes.TV.value,
    ).values("item_id")

    # Grouped anime: a TV row this user tracks, sitting in the anime bucket.
    grouped = (
        Item.objects.filter(
            Q(id__in=linked_item_ids) | direct_filter,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            tv__user=user,
        )
        .order_by("id")
        .first()
    )
    if grouped:
        return "grouped", grouped

    # Flat MAL: an Anime row this user tracks that is linked to this show.
    flat = (
        Item.objects.filter(
            media_type=MediaTypes.ANIME.value,
            anime__user=user,
            id__in=linked_item_ids,
        )
        .order_by("id")
        .first()
    )
    if flat:
        return "flat", flat

    flat = _find_flat_anime_by_mapping(user, tmdb_id, tvdb_id)
    if flat:
        return "flat", flat

    return None


def _find_flat_anime_by_mapping(user, tmdb_id, tvdb_id):
    """Return a tracked MAL title the episode mapping places in this show.

    A MAL title added from search carries no TMDB or TVDB link, so without the
    mapping a media-server event for the same show opens a second entry (#1598).
    """
    from integrations.webhooks import anime_mappings

    tracked = Item.objects.filter(
        media_type=MediaTypes.ANIME.value,
        source=Sources.MAL.value,
        anime__user=user,
        anime__migrated_to_item__isnull=True,
    )
    if not tracked.exists():
        return None

    try:
        mal_ids = anime_mappings.get_mal_ids_for_series(
            anime_mappings.fetch_mapping_data(),
            tmdb_id=tmdb_id,
            tvdb_id=tvdb_id,
        )
    except Exception:  # an unreachable mapping must not lose the event
        logger.warning("anime_mapping_unavailable_for_home_lookup", exc_info=True)
        return None

    return tracked.filter(media_id__in=mal_ids).order_by("id").first()


def item_uses_grouped_anime(item: Item | None) -> bool:
    """Return True when an Item is a grouped anime title stored on TV rows."""
    return bool(
        item
        and item.media_type == MediaTypes.TV.value
        and item.library_media_type == MediaTypes.ANIME.value
    )


def provider_route_media_type(route_media_type: str, provider: str) -> str:
    """Return the provider-facing media type for a routed request."""
    if (
        route_media_type == MediaTypes.ANIME.value
        and provider in GROUPED_ANIME_PROVIDERS
    ):
        return MediaTypes.ANIME.value
    return route_media_type


def get_media_model_name(media_type: str, *, source: str | None = None) -> str:
    """Return the concrete media model backing a route."""
    if media_type == MediaTypes.ANIME.value and source in GROUPED_ANIME_PROVIDERS:
        return MediaTypes.TV.value
    return media_type


def get_preferred_provider(
    user,
    item: Item | None,
    route_media_type: str,
    *,
    requested_source: str | None = None,
    preference=PREFERENCE_NOT_LOADED,
) -> str:
    """Return the effective display provider for a detail route."""
    identity_provider = (
        item.source
        if item
        else requested_source or metadata_default_source(user, route_media_type)
    )
    allowed = available_metadata_provider_values(
        route_media_type,
        identity_provider=identity_provider,
    )
    allowed_set = set(allowed)
    if (
        identity_provider == Sources.MANUAL.value
        and identity_provider not in allowed_set
    ):
        allowed.append(identity_provider)
        allowed_set.add(identity_provider)

    if preference is PREFERENCE_NOT_LOADED:
        preference = metadata_provider_preference(user, item)

    if (
        preference
        and preference.provider in allowed_set
        and provider_is_enabled(preference.provider)
    ):
        provider = preference.provider
    elif identity_provider in allowed_set and provider_is_enabled(identity_provider):
        provider = identity_provider
    else:
        provider = metadata_default_source(user, route_media_type)

    if provider not in allowed_set:
        if identity_provider in allowed_set:
            provider = identity_provider
        elif allowed:
            provider = allowed[0]
        else:
            provider = identity_provider
    return provider


def _normalize_external_ids(
    metadata: dict | None,
    *,
    provider: str | None = None,
) -> dict[str, str]:
    """Return a normalized external-ID payload from provider metadata."""
    metadata = metadata or {}
    external_ids = dict(metadata.get("provider_external_ids") or {})

    if metadata.get("tvdb_id"):
        external_ids.setdefault("tvdb_id", str(metadata["tvdb_id"]))

    media_id = metadata.get("media_id")
    if provider == Sources.TMDB.value and media_id:
        external_ids.setdefault("tmdb_id", str(media_id))
    if provider == Sources.TVDB.value and media_id:
        external_ids.setdefault("tvdb_id", str(media_id))
    if provider == Sources.MAL.value and media_id:
        external_ids.setdefault("mal_id", str(media_id))

    return {
        key: str(value)
        for key, value in external_ids.items()
        if value not in (None, "")
    }


def _upsert_provider_link(*, defaults: dict, **lookup):
    """Upsert one provider link, skipping the write when nothing changed.

    Detail pages and the track modal call this on GET. update_or_create saves
    an existing row even when every field matches, and on SQLite that write
    queues behind any background writer; a matching row needs no write.
    """
    existing = ItemProviderLink.objects.filter(**lookup).first()
    if existing is not None and all(
        getattr(existing, field) == value for field, value in defaults.items()
    ):
        return existing, False
    return update_or_create_race_safe(
        ItemProviderLink.objects,
        defaults=defaults,
        **lookup,
    )


def _contradicts_item_identity(
    item: Item,
    provider: str | None,
    provider_media_id,
    provider_media_type: str | None,
    season_number: int | None,
) -> bool:
    """Return whether a show-level ID would contradict the item's own identity.

    The item's media_id belongs to its source: a link to that source must carry
    it, and a link to any other provider must not. Either write means an ID was
    read under the wrong provider - D.Gray-man Hallow, a TVDB show, got its own
    TVDB id stored as its TMDB link and its TVDB link replaced, after which no
    import could match it and Plex created a duplicate.
    """
    if (
        not provider
        or season_number is not None
        or provider_media_type != item.media_type
    ):
        return False
    carries_own_id = str(provider_media_id) == str(item.media_id)
    if carries_own_id == (provider == item.source):
        return False
    logger.warning(
        "provider_link_refused item_id=%s item=%s:%s provider=%s provider_media_id=%s",
        item.id,
        item.source,
        item.media_id,
        provider,
        provider_media_id,
    )
    return True


def _supports_item_external_ids(item, normalized_media_type):
    return MediaTypes.EPISODE.value not in (item.media_type, normalized_media_type)


def upsert_provider_links(
    item: Item | None,
    metadata: dict | None,
    *,
    provider: str | None = None,
    provider_media_type: str | None = None,
    season_number: int | None = None,
    episode_offset: int | None = None,
    extra_metadata: dict[str, Any] | None = None,
    persistence_mode: str = "required",
    retry_max_retries: int | None = None,
    on_deferred: Callable[[Exception], None] | None = None,
) -> dict[str, str]:
    """Persist cross-provider IDs discovered in provider metadata."""
    if item is None or not isinstance(metadata, dict):
        return {}

    normalized_provider = provider or metadata.get("source") or item.source
    normalized_media_type = (
        provider_media_type
        or metadata.get("identity_media_type")
        or metadata.get("media_type")
        or item.media_type
    )
    if not _supports_item_external_ids(item, normalized_media_type):
        return {}

    external_ids = _normalize_external_ids(metadata, provider=normalized_provider)
    external_ids = {
        key: value
        for key, value in external_ids.items()
        if not _contradicts_item_identity(
            item,
            EXTERNAL_ID_KEY_PROVIDERS.get(key),
            value,
            normalized_media_type,
            season_number,
        )
    }
    metadata_payload = dict(extra_metadata) if extra_metadata else {}
    retry_kwargs = (
        {"max_retries": retry_max_retries} if retry_max_retries is not None else {}
    )

    if (
        normalized_provider
        and metadata.get("media_id")
        and not _contradicts_item_identity(
            item,
            normalized_provider,
            metadata["media_id"],
            normalized_media_type,
            season_number,
        )
    ):
        link_defaults = {
            "provider_media_id": str(metadata["media_id"]),
            "metadata": metadata_payload,
        }
        if episode_offset is not None:
            link_defaults["episode_offset"] = episode_offset
        provider_link_outcome = run_retryable_db_operation(
            lambda: _upsert_provider_link(
                item=item,
                provider=normalized_provider,
                provider_media_type=normalized_media_type,
                season_number=season_number,
                defaults=link_defaults,
            ),
            mode=persistence_mode,
            fallback=lambda: (None, False),
            operation_name="item provider-link upsert",
            operation_logger=logger,
            on_deferred=on_deferred,
            **retry_kwargs,
        )
        provider_link, _ = provider_link_outcome.value
        external_key = (
            PROVIDER_EXTERNAL_ID_KEYS.get(provider_link.provider)
            if provider_link is not None
            else None
        )
        if external_key and provider_link and provider_link.provider_media_id:
            external_ids.setdefault(external_key, provider_link.provider_media_id)

    for candidate_provider, external_key in PROVIDER_EXTERNAL_ID_KEYS.items():
        external_id = external_ids.get(external_key)
        if not external_id:
            continue

        def _upsert_external_provider_link(
            candidate_provider=candidate_provider,
            external_id=external_id,
        ):
            return _upsert_provider_link(
                item=item,
                provider=candidate_provider,
                provider_media_type=normalized_media_type,
                season_number=season_number,
                defaults={
                    "provider_media_id": external_id,
                    "metadata": metadata_payload,
                },
            )

        run_retryable_db_operation(
            _upsert_external_provider_link,
            mode=persistence_mode,
            fallback=lambda: (None, False),
            operation_name=f"{candidate_provider} provider-link upsert",
            operation_logger=logger,
            on_deferred=on_deferred,
            **retry_kwargs,
        )

    if external_ids:
        merged_external_ids = dict(item.provider_external_ids or {})
        if merged_external_ids != (merged_external_ids | external_ids):
            item.provider_external_ids = merged_external_ids | external_ids
            run_retryable_db_operation(
                lambda: item.save(update_fields=["provider_external_ids"]),
                mode=persistence_mode,
                operation_name="item provider-external-id save",
                operation_logger=logger,
                on_deferred=on_deferred,
                **retry_kwargs,
            )

    return external_ids


def find_tracked_season(
    user,
    media_id: str,
    source: str,
    season_number: int,
    *,
    library_media_type: str | None = None,
) -> Season | None:
    """Return the user's existing tracked Season for this show/season, if any.

    A given (user, show, season) can only be tracked once in practice, even
    though grouped-anime shows expose it under two Item buckets (anime vs.
    TV identity) — see #623, where the anime-bucket page and the TV-identity
    `related_tv` link disagreed and a duplicate row was inserted. This looks
    across buckets so read and write paths agree on "the" tracked season
    instead of missing it. Prefers `library_media_type` when given, but
    falls back to any bucket. Never creates — see
    `get_or_create_tracked_season_item` / `fork_services_episode.
    resolve_or_create_season` for get-or-create semantics.
    """
    queryset = Season.objects.filter(
        item__media_id=media_id,
        item__source=source,
        item__media_type=MediaTypes.SEASON.value,
        item__season_number=season_number,
        item__episode_number=None,
        user=user,
    ).select_related("item", "related_tv", "related_tv__item")

    if library_media_type:
        match = (
            queryset.filter(item__library_media_type=library_media_type)
            .order_by("id")
            .first()
        )
        if match is not None:
            return match

    return queryset.order_by("id").first()


def get_or_create_tracked_season_item(
    media_id: str,
    source: str,
    season_number: int,
    *,
    provider: str = Sources.TMDB.value,
    library_media_type: str,
    metadata: dict | None = None,
    defaults: dict[str, Any] | None = None,
) -> Item:
    """Resolve (or create) the canonical Season Item for a show/season.

    Looks up an existing ItemProviderLink first (mirrors
    `_find_existing_tracked_tv_item`'s pattern for the TV item) so resolution
    is immune to bucket-heuristic bugs, only falling back to a caller-scoped
    `get_or_create` when no link exists yet. `library_media_type` must be
    decided by the caller — this function does not re-derive it, since a
    centralized global bucket heuristic was the root cause of issue #326.

    After resolving, self-heals: any other Item sharing the same identity but
    a different `library_media_type` gets merged into (or deleted in favor
    of) the resolved item, so corruption repairs itself the next time any
    caller touches that show/season, with no manual command required.
    """
    from app.services.order_resolution import order_from_media_id

    order = order_from_media_id(media_id, source)
    if order is not None:
        item, _ = Item.objects.get_or_create(
            episode_order=order,
            media_id=order.media_id,
            source=order.provider,
            media_type=MediaTypes.SEASON.value,
            season_number=season_number,
            episode_number=None,
            library_media_type=library_media_type,
            defaults=defaults or {},
        )
        return item

    link = (
        ItemProviderLink.objects.filter(
            provider=provider,
            provider_media_type=MediaTypes.SEASON.value,
            provider_media_id=str(media_id),
            season_number=season_number,
        )
        .select_related("item")
        .order_by("-updated_at")
        .first()
    )
    if link is not None:
        item = link.item
    else:
        item, _ = Item.objects.get_or_create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.SEASON.value,
            season_number=season_number,
            library_media_type=library_media_type,
            defaults=defaults or {},
        )

    if metadata is not None:
        upsert_provider_links(
            item,
            metadata,
            provider=provider,
            provider_media_type=MediaTypes.SEASON.value,
            season_number=season_number,
        )

    _heal_stray_season_duplicates(
        item,
        media_id=media_id,
        source=source,
        season_number=season_number,
    )

    return item


def _heal_stray_season_duplicates(
    canonical_item: Item,
    *,
    media_id: str,
    source: str,
    season_number: int,
) -> None:
    """Merge/delete Item rows sharing canonical_item's identity in another bucket.

    Best-effort — never raises, since this runs inline on normal request
    paths and must not break them.
    """
    try:
        strays = list(
            Item.objects.filter(
                media_id=media_id,
                source=source,
                media_type=MediaTypes.SEASON.value,
                season_number=season_number,
            )
            .exclude(pk=canonical_item.pk)
            .exclude(library_media_type=canonical_item.library_media_type),
        )
    except Exception:  # self-heal must never break the caller
        logger.exception(
            "Season-item self-heal lookup failed for media_id=%s source=%s season=%s",
            media_id,
            source,
            season_number,
        )
        return

    for stray in strays:
        try:
            _merge_stray_season_item(canonical_item, stray)
        except Exception:  # self-heal must never break the caller
            logger.exception(
                "Failed to merge stray season item pk=%s into canonical "
                "pk=%s; leaving duplicate in place",
                stray.pk,
                canonical_item.pk,
            )


def _merge_stray_season_item(canonical_item: Item, stray_item: Item) -> None:
    """Fold a stray duplicate Season Item into the canonical one.

    Preserves Season/Episode watch-history data by reconciling it onto the
    canonical Season before deleting the stray, rather than blindly
    repointing/deleting (which would CASCADE-delete Episode progress). Every
    other relation on Item is repointed generically, falling back to delete
    on conflict — the same pattern already used by the one-off migration
    `0125_fix_episode_season_library_bucket.py` for the equivalent
    episode-level problem.
    """
    try:
        with transaction.atomic():
            for stray_season in Season.objects.filter(item=stray_item):
                canonical_season = Season.objects.filter(
                    item=canonical_item,
                    user_id=stray_season.user_id,
                ).first()
                if canonical_season is None:
                    stray_season.item = canonical_item
                    stray_season.save(update_fields=["item"])
                else:
                    _reconcile_competing_seasons(canonical_season, stray_season)
                    stray_season.delete()

            for relation in Item._meta.related_objects:
                related_model = relation.related_model
                field_name = relation.field.name
                if field_name in getattr(related_model, "IMMUTABLE_ITEM_FIELDS", ()):
                    continue
                for obj in related_model.objects.filter(**{field_name: stray_item}):
                    try:
                        with transaction.atomic():
                            setattr(obj, field_name, canonical_item)
                            obj.save(update_fields=[relation.field.attname])
                    except IntegrityError:
                        obj.delete()

            stray_item.delete()
    except Exception:  # self-heal must never break the caller
        logger.exception(
            "Failed to merge stray season item pk=%s into canonical pk=%s; "
            "leaving duplicate in place",
            stray_item.pk,
            canonical_item.pk,
        )


def _reconcile_competing_seasons(canonical_season, stray_season) -> None:
    """Move Episode progress from stray_season onto canonical_season.

    Preferring whichever side has more complete data per episode, then
    merges scalar Season fields the same way.
    """
    for stray_ep in Episode.objects.filter(related_season=stray_season):
        stray_episode_number = stray_ep.item.episode_number if stray_ep.item else None
        existing = Episode.objects.filter(
            related_season=canonical_season,
            item__episode_number=stray_episode_number,
        ).first()
        if existing is None:
            stray_ep.related_season = canonical_season
            stray_ep.save(update_fields=["related_season"])
        elif stray_ep.end_date and (
            existing.end_date is None or stray_ep.end_date > existing.end_date
        ):
            existing.end_date = stray_ep.end_date
            existing.start_date = stray_ep.start_date
            existing.status = stray_ep.status
            existing.notes = stray_ep.notes
            existing.score = stray_ep.score
            existing.dropped = stray_ep.dropped
            existing.save(
                update_fields=[
                    "end_date",
                    "start_date",
                    "status",
                    "notes",
                    "score",
                    "dropped",
                ],
            )
            stray_ep.delete()
        else:
            stray_ep.delete()

    if (
        canonical_season.status == Status.PLANNING.value
        and stray_season.status != Status.PLANNING.value
    ):
        canonical_season.status = stray_season.status
    if canonical_season.score is None and stray_season.score is not None:
        canonical_season.score = stray_season.score
    if not canonical_season.notes and stray_season.notes:
        canonical_season.notes = stray_season.notes
    canonical_season.save(update_fields=["status", "score", "notes"])


def _tmdb_identity_from_external_id(
    external_id: str,
    external_source: str,
    *,
    allowed_media_types: tuple[str, ...],
) -> AnimeTMDBIdentity | None:
    """Return one exact TMDB result for an external provider ID."""
    from app.providers import tmdb

    find_response = tmdb.find(external_id, external_source)

    if not isinstance(find_response, dict):
        return None

    result_keys = {
        MediaTypes.TV.value: "tv_results",
        MediaTypes.MOVIE.value: "movie_results",
    }
    identities = {
        (str(result["id"]), media_type)
        for media_type in allowed_media_types
        for result in find_response.get(result_keys[media_type], [])
        if isinstance(result, dict) and result.get("id") not in (None, "")
    }
    if len(identities) != 1:
        return None

    media_id, media_type = identities.pop()
    return AnimeTMDBIdentity(media_id=media_id, media_type=media_type)


def resolve_mal_tmdb_identity(mal_id: str | int) -> AnimeTMDBIdentity | None:
    """Resolve one exact TMDB movie or TV identity for a MAL title."""
    direct_tv_id = anime_mapping.resolve_provider_id(
        mal_id,
        Sources.TMDB.value,
        media_type=MediaTypes.TV.value,
    )
    direct_movie_id = anime_mapping.resolve_provider_id(
        mal_id,
        Sources.TMDB.value,
        media_type=MediaTypes.MOVIE.value,
    )
    direct_identities = {
        (direct_tv_id, MediaTypes.TV.value) if direct_tv_id else None,
        (direct_movie_id, MediaTypes.MOVIE.value) if direct_movie_id else None,
    } - {None}
    if len(direct_identities) == 1:
        media_id, media_type = direct_identities.pop()
        return AnimeTMDBIdentity(media_id=media_id, media_type=media_type)
    if len(direct_identities) > 1:
        return None

    tvdb_id = anime_mapping.resolve_provider_id(mal_id, Sources.TVDB.value)
    if tvdb_id:
        identity = _tmdb_identity_from_external_id(
            tvdb_id,
            "tvdb_id",
            allowed_media_types=(MediaTypes.TV.value,),
        )
        if identity:
            return AnimeTMDBIdentity(
                media_id=identity.media_id,
                media_type=identity.media_type,
                tvdb_id=tvdb_id,
            )

    imdb_id = anime_mapping.resolve_provider_id(mal_id, Sources.IMDB.value)
    if not imdb_id:
        return None
    identity = _tmdb_identity_from_external_id(
        imdb_id,
        "imdb_id",
        allowed_media_types=(MediaTypes.TV.value, MediaTypes.MOVIE.value),
    )
    if not identity:
        return None
    return AnimeTMDBIdentity(
        media_id=identity.media_id,
        media_type=identity.media_type,
        tvdb_id=tvdb_id,
        imdb_id=imdb_id,
    )


def persist_mal_tmdb_identity(
    item: Item,
    identity: AnimeTMDBIdentity,
    *,
    persistence_mode: str = "required",
    retry_max_retries: int | None = None,
    on_deferred: Callable[[Exception], None] | None = None,
) -> None:
    """Persist an exact MAL-to-TMDB identity through existing provider links."""
    external_ids = {"tmdb_id": identity.media_id}
    if identity.tvdb_id:
        external_ids["tvdb_id"] = identity.tvdb_id
    if identity.imdb_id:
        external_ids["imdb_id"] = identity.imdb_id
    upsert_provider_links(
        item,
        {
            "media_id": identity.media_id,
            "provider_external_ids": external_ids,
        },
        provider=Sources.TMDB.value,
        provider_media_type=identity.media_type,
        persistence_mode=persistence_mode,
        retry_max_retries=retry_max_retries,
        on_deferred=on_deferred,
    )


def resolve_provider_media_id(
    item: Item | None,
    provider: str,
    *,
    route_media_type: str,
    season_number: int | None = None,
    persistence_mode: str = "required",
    retry_max_retries: int | None = None,
    on_deferred: Callable[[Exception], None] | None = None,
    persist_links: bool = True,
) -> str | None:
    """Return the mapped provider ID for a tracked item."""
    if item is None:
        return None

    provider_media_type = get_tracking_media_type(
        route_media_type,
        source=provider,
    )

    if item.source == provider and item.media_type == provider_media_type:
        return str(item.media_id)

    retry_kwargs = (
        {"max_retries": retry_max_retries} if retry_max_retries is not None else {}
    )

    provider_links = ItemProviderLink.objects.filter(item=item, provider=provider)
    provider_link = (
        provider_links.filter(
            provider_media_type=provider_media_type,
            season_number=season_number,
        )
        .order_by("-updated_at")
        .first()
    )
    if provider_link:
        return provider_link.provider_media_id

    external_key = PROVIDER_EXTERNAL_ID_KEYS.get(provider)
    external_id = (item.provider_external_ids or {}).get(external_key) if external_key else None
    tmdb_media_types = (MediaTypes.TV.value, MediaTypes.MOVIE.value)
    if external_id and not (
        item.source == Sources.MAL.value
        and provider == Sources.TMDB.value
        and provider_media_type in tmdb_media_types
        and provider_links.filter(provider_media_type__in=tmdb_media_types)
        .exclude(provider_media_type=provider_media_type)
        .exists()
    ):
        return str(external_id)

    if (
        item.source == Sources.MAL.value
        and route_media_type == MediaTypes.ANIME.value
        and provider in GROUPED_ANIME_PROVIDERS
    ):
        if provider == Sources.TMDB.value:
            try:
                identity = resolve_mal_tmdb_identity(item.media_id)
            except services.ProviderAPIError:
                logger.warning(
                    "Skipping TMDB resolution for MAL anime media_id=%s: "
                    "provider request failed",
                    item.media_id,
                )
                return None
            if not identity or identity.media_type != MediaTypes.TV.value:
                return None
            if persist_links:
                persist_mal_tmdb_identity(
                    item,
                    identity,
                    persistence_mode=persistence_mode,
                    retry_max_retries=retry_max_retries,
                    on_deferred=on_deferred,
                )
            return identity.media_id

        mapped_series_id = anime_mapping.resolve_provider_series_id(
            item.media_id,
            provider,
        )

        if mapped_series_id:
            if persist_links:
                run_retryable_db_operation(
                    lambda: update_or_create_race_safe(
                        ItemProviderLink.objects,
                        item=item,
                        provider=provider,
                        provider_media_type=provider_media_type,
                        season_number=season_number,
                        defaults={"provider_media_id": str(mapped_series_id)},
                    ),
                    mode=persistence_mode,
                    fallback=lambda: (None, False),
                    operation_name="grouped-anime provider-link upsert",
                    operation_logger=logger,
                    on_deferred=on_deferred,
                    **retry_kwargs,
                )
            return str(mapped_series_id)

    return None


def _overlay_header_metadata(
    base_metadata: dict,
    overlay_metadata: dict,
    *,
    provider: str,
) -> dict:
    """Overlay display metadata onto the tracked metadata shell."""
    if not isinstance(base_metadata, dict):
        return overlay_metadata

    tracking_external_links = dict(base_metadata.get("external_links") or {})
    display_external_links = dict(overlay_metadata.get("external_links") or {})
    merged_external_links = dict(tracking_external_links)
    merged_external_links.update(
        {name: url for name, url in display_external_links.items() if name and url},
    )

    merged = dict(base_metadata)
    for key in (
        "title",
        "original_title",
        "localized_title",
        "image",
        "synopsis",
        "genres",
        "score",
        "score_count",
        "tvdb_id",
    ):
        if key in overlay_metadata and overlay_metadata.get(key) not in (None, ""):
            merged[key] = overlay_metadata[key]

    merged["display_source"] = provider
    merged["display_source_url"] = overlay_metadata.get("source_url")
    merged["display_external_links"] = display_external_links
    merged["tracking_source_url"] = base_metadata.get("source_url")
    merged["tracking_external_links"] = tracking_external_links
    merged["external_links"] = merged_external_links
    merged["source_url"] = base_metadata.get("source_url")
    merged.setdefault("identity_media_type", base_metadata.get("identity_media_type"))
    merged.setdefault("library_media_type", base_metadata.get("library_media_type"))
    return merged


def _provider_series_id(entry: dict, provider: str) -> str | None:
    """Return the grouped-series ID for a mapping entry/provider pair."""
    if provider == Sources.TVDB.value:
        value = entry.get("tvdb_id")
        return str(value) if value not in (None, "") else None

    if provider == Sources.TMDB.value:
        for key in ("tmdb_show_id", "tmdb_id", "tmdb_tv_id"):
            value = entry.get(key)
            if value not in (None, ""):
                return str(value)

    return None


def _provider_season_number(entry: dict, provider: str) -> int | None:
    """Return the mapped grouped-season number for a mapping entry."""
    keys = (
        ["tvdb_season"]
        if provider == Sources.TVDB.value
        else [
            "tmdb_season",
            "tvdb_season",
            "season",
        ]
    )
    for key in keys:
        value = entry.get(key)
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _provider_episode_offset(entry: dict, provider: str) -> int:
    """Return the mapped grouped-season episode offset for a mapping entry."""
    keys = (
        ["tvdb_epoffset"]
        if provider == Sources.TVDB.value
        else [
            "tmdb_epoffset",
            "tvdb_epoffset",
        ]
    )
    for key in keys:
        value = entry.get(key)
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return 0


def _safe_int(value) -> int | None:
    """Return an int for scalar provider values when possible."""
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _enrich_grouped_preview(grouped_preview: dict | None) -> dict | None:
    """Fill grouped-preview season cards from fetched season payloads when needed."""
    if not isinstance(grouped_preview, dict):
        return grouped_preview

    related = grouped_preview.get("related")
    seasons = related.get("seasons") if isinstance(related, dict) else None
    if not isinstance(seasons, list):
        return grouped_preview

    enriched_seasons = []
    for season in seasons:
        if not isinstance(season, dict):
            enriched_seasons.append(season)
            continue

        merged = dict(season)
        season_number = merged.get("season_number")
        season_payload = (
            grouped_preview.get(f"season/{season_number}")
            if season_number is not None
            else None
        )
        if isinstance(season_payload, dict):
            payload_details = season_payload.get("details") or {}
            if merged.get("max_progress") in (None, ""):
                merged["max_progress"] = season_payload.get("max_progress")
            if merged.get("episode_count") in (None, ""):
                merged["episode_count"] = payload_details.get("episodes")
            merged_details = dict(merged.get("details") or {})
            if merged_details.get("episodes") in (None, ""):
                merged_details["episodes"] = (
                    merged.get("episode_count")
                    or payload_details.get("episodes")
                    or season_payload.get("max_progress")
                )
            if merged.get("first_air_date") in (None, ""):
                merged["first_air_date"] = merged_details.get(
                    "first_air_date"
                ) or payload_details.get("first_air_date")
            merged["details"] = merged_details

        enriched_seasons.append(merged)

    grouped_preview = dict(grouped_preview)
    grouped_preview["related"] = dict(related or {})
    grouped_preview["related"]["seasons"] = enriched_seasons
    return grouped_preview


def grouped_mapping_entries(
    mal_id: str,
    provider: str,
    series_id: str,
) -> list[dict]:
    """Return the mapping entries that place a MAL title in a grouped series.

    Community mapping entries are TVDB-first: most carry a tvdb_id but no
    tmdb_*id field at all. An entry naming this series wins; otherwise one that
    is silent on this provider still has valid season and episode-offset data.
    """
    entries = anime_mapping.find_entries_for_mal_id(mal_id)
    series_ids = [(_provider_series_id(entry, provider), entry) for entry in entries]
    return [entry for found, entry in series_ids if found == str(series_id)] or [
        entry for found, entry in series_ids if found is None
    ]


def single_season_entry(
    mal_id: str,
    series_metadata: dict | None,
    episode_total: int | None,
) -> dict | None:
    """Place a MAL title the mapping data does not list, only if unambiguous.

    The series must have exactly one regular season, holding exactly as many
    episodes as the MAL title.
    """
    if not episode_total or anime_mapping.find_entries_for_mal_id(mal_id):
        return None
    related = (series_metadata or {}).get("related") or {}
    seasons = [
        season
        for season in related.get("seasons") or []
        if (_safe_int(season.get("season_number")) or 0) > 0
    ]
    if len(seasons) != 1:
        return None
    season = seasons[0]
    season_episodes = (
        _safe_int(season.get("episode_count"))
        or _safe_int((season.get("details") or {}).get("episodes"))
        or _safe_int(season.get("max_progress"))
    )
    if season_episodes != episode_total:
        return None
    # TMDB reads the TVDB season key as its fallback.
    return {"tvdb_season": _safe_int(season["season_number"])}


def mal_episode_total(metadata: dict) -> int | None:
    """Return the episode count of a flat MAL title."""
    total = _safe_int((metadata.get("details") or {}).get("episodes"))
    return total if total is not None else _safe_int(metadata.get("max_progress"))


def _grouped_preview_target(
    *,
    item: Item | None,
    media_id: str,
    provider: str,
    provider_media_id: str | None,
    base_metadata: dict,
    grouped_preview: dict | None,
) -> dict | None:
    """Return the grouped season/episode target for a flat MAL anime entry."""
    if provider not in GROUPED_ANIME_PROVIDERS or not provider_media_id:
        return None

    identity_provider = item.source if item else base_metadata.get("source")
    identity_media_type = item.media_type if item else base_metadata.get("media_type")
    if (
        identity_provider != Sources.MAL.value
        or identity_media_type != MediaTypes.ANIME.value
    ):
        return None

    episode_total = mal_episode_total(base_metadata)
    matching_entries = grouped_mapping_entries(media_id, provider, provider_media_id)
    mapping_entry = (
        matching_entries[0]
        if matching_entries
        else single_season_entry(media_id, grouped_preview, episode_total)
    )
    if not mapping_entry:
        return None

    season_number = _provider_season_number(mapping_entry, provider)
    episode_offset = _provider_episode_offset(mapping_entry, provider)

    target = {
        "season_number": season_number,
        "episode_offset": episode_offset,
        "episode_total": episode_total,
    }
    if season_number is not None:
        target["episode_start"] = episode_offset + 1
        if episode_total is not None:
            target["episode_end"] = episode_offset + episode_total

    if not isinstance(grouped_preview, dict) or season_number is None:
        return target

    related = grouped_preview.get("related") or {}
    seasons = related.get("seasons") if isinstance(related, dict) else []
    season_payload = grouped_preview.get(f"season/{season_number}")
    if not isinstance(season_payload, dict):
        season_payload = next(
            (
                season
                for season in seasons
                if isinstance(season, dict)
                and season.get("season_number") == season_number
            ),
            None,
        )

    if isinstance(season_payload, dict):
        payload_details = season_payload.get("details") or {}
        target["season_title"] = season_payload.get("season_title") or (
            "Specials" if season_number == 0 else f"Season {season_number}"
        )
        target["season_episode_count"] = (
            _safe_int(season_payload.get("episode_count"))
            or _safe_int(payload_details.get("episodes"))
            or _safe_int(season_payload.get("max_progress"))
        )
        target["first_air_date"] = season_payload.get(
            "first_air_date"
        ) or payload_details.get("first_air_date")
    else:
        target["season_title"] = (
            "Specials" if season_number == 0 else f"Season {season_number}"
        )

    return target


def _annotate_grouped_preview_target(
    grouped_preview: dict | None,
    grouped_preview_target: dict | None,
) -> dict | None:
    """Mark the grouped-preview season card that the flat anime maps into."""
    if not isinstance(grouped_preview, dict) or not isinstance(
        grouped_preview_target,
        dict,
    ):
        return grouped_preview

    target_season = grouped_preview_target.get("season_number")
    related = grouped_preview.get("related")
    seasons = related.get("seasons") if isinstance(related, dict) else None
    if not isinstance(seasons, list):
        return grouped_preview

    annotated_seasons = []
    for season in seasons:
        if not isinstance(season, dict):
            annotated_seasons.append(season)
            continue

        merged = dict(season)
        if merged.get("season_number") == target_season:
            merged["is_mapped_target"] = True
            merged["mapped_episode_start"] = grouped_preview_target.get("episode_start")
            merged["mapped_episode_end"] = grouped_preview_target.get("episode_end")
            merged["mapped_episode_total"] = grouped_preview_target.get("episode_total")
        annotated_seasons.append(merged)

    grouped_preview = dict(grouped_preview)
    grouped_preview["related"] = dict(related or {})
    grouped_preview["related"]["seasons"] = annotated_seasons
    return grouped_preview


def resolve_detail_metadata(
    user,
    *,
    item: Item | None,
    route_media_type: str,
    media_id: str,
    source: str,
    base_metadata: dict,
    persistence_mode: str = "required",
    retry_max_retries: int | None = None,
    on_persistence_deferred: Callable[[Exception], None] | None = None,
    persist_links: bool = True,
    preference=PREFERENCE_NOT_LOADED,
) -> MetadataResolutionResult:
    """Resolve the detail-page display provider and overlay metadata when mapped."""
    if preference is PREFERENCE_NOT_LOADED:
        preference = metadata_provider_preference(user, item)
    provider = get_preferred_provider(
        user,
        item,
        route_media_type,
        requested_source=source,
        preference=preference,
    )

    identity_provider = item.source if item else source
    mapping_status = "identity"
    provider_media_id = media_id if provider == identity_provider else None
    header_metadata = base_metadata
    grouped_preview = None
    grouped_preview_target = None

    if provider == Sources.MANUAL.value and item is not None:
        from app import custom_metadata

        provider_media_id = f"item:{item.id}"
        header_metadata = custom_metadata.build_custom_overlay_metadata(
            base_metadata,
            item,
        )
        mapping_status = (
            "identity" if identity_provider == Sources.MANUAL.value else "custom"
        )
    elif provider != identity_provider:
        provider_media_id = resolve_provider_media_id(
            item,
            provider,
            route_media_type=route_media_type,
            persistence_mode=persistence_mode,
            retry_max_retries=retry_max_retries,
            on_deferred=on_persistence_deferred,
            persist_links=persist_links,
        )
        if provider_media_id:
            language = metadata_language_default(user, item, preference=preference)
            overlay_metadata = services.get_media_metadata(
                provider_route_media_type(route_media_type, provider),
                provider_media_id,
                provider,
                language=language,
            )
            header_metadata = _overlay_header_metadata(
                base_metadata,
                overlay_metadata,
                provider=provider,
            )
            mapping_status = "mapped"
            if (
                route_media_type == MediaTypes.ANIME.value
                and provider in GROUPED_ANIME_PROVIDERS
            ):
                related_seasons = (overlay_metadata.get("related", {}) or {}).get(
                    "seasons", []
                )
                grouped_preview = services.get_media_metadata(
                    "tv_with_seasons",
                    provider_media_id,
                    provider,
                    [
                        season.get("season_number")
                        for season in related_seasons
                        if season.get("season_number") is not None
                    ],
                    language=language,
                )
                grouped_preview = _enrich_grouped_preview(grouped_preview)
                grouped_preview_target = _grouped_preview_target(
                    item=item,
                    media_id=media_id,
                    provider=provider,
                    provider_media_id=provider_media_id,
                    base_metadata=base_metadata,
                    grouped_preview=grouped_preview,
                )
                grouped_preview = _annotate_grouped_preview_target(
                    grouped_preview,
                    grouped_preview_target,
                )
        else:
            mapping_status = "missing"
    elif persist_links and item is not None and isinstance(base_metadata, dict):
        upsert_provider_links(
            item,
            base_metadata,
            provider=identity_provider,
            provider_media_type=get_tracking_media_type(
                route_media_type,
                source=identity_provider,
            ),
            persistence_mode=persistence_mode,
            retry_max_retries=retry_max_retries,
            on_deferred=on_persistence_deferred,
        )

    if (
        provider != Sources.MANUAL.value
        and item is not None
        and isinstance(header_metadata, dict)
    ):
        from app import custom_metadata

        # Fields edited on top of a provider display stay applied whichever
        # provider is shown; untouched fields keep following the provider.
        header_metadata = custom_metadata.build_provider_overlay_metadata(
            header_metadata, item
        )

    return MetadataResolutionResult(
        display_provider=provider,
        identity_provider=identity_provider,
        mapping_status=mapping_status,
        header_metadata=header_metadata,
        grouped_preview=grouped_preview,
        provider_media_id=provider_media_id,
        preference=preference,
        grouped_preview_target=grouped_preview_target,
    )
