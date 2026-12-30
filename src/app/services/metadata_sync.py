"""Shared metadata refresh operations for web and API callers."""

import logging

import requests
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from app import credits as credit_helpers
from app import (
    custom_metadata,
    game_artwork,
    local_covers,
    metadata_utils,
    view_constants,
)
from app.log_safety import exception_summary
from app.models import CollectionEntry, Item, MediaTypes, MetadataFieldOverride, Sources
from app.providers import services
from app.services import game_lengths as game_length_services
from app.services import metadata_resolution
from app.services import trakt_popularity as trakt_popularity_service
from app.services.metadata_fallback import has_synopsis
from app.services.metadata_observations import (
    refresh_secondary_episode_observations,
    refresh_secondary_provider_observations,
)

logger = logging.getLogger(__name__)

MIN_PLAUSIBLE_AIR_YEAR = 1900


def _save_provider_metadata_status(item, status):
    """Persist provider metadata status when it changes."""
    if item is None or item.provider_metadata_status == status:
        return item
    item.provider_metadata_status = status
    item.save(update_fields=["provider_metadata_status"])
    return item


def season_sync_episode_items(season):
    """Return the exact physical season's children, excluding other buckets and orders."""
    bucket = season.library_media_type
    return Item.objects.filter(
        source=season.source,
        media_id=season.media_id,
        media_type="episode",
        season_number=season.season_number,
        episode_order_id=season.episode_order_id,
        library_media_type=bucket if bucket and bucket != "season" else "episode",
    )


def season_for_episode(episode):
    """Return the stored season an episode belongs to, in the same library, or None."""
    seasons = Item.objects.filter(
        source=episode.source,
        media_id=episode.media_id,
        media_type=MediaTypes.SEASON.value,
        season_number=episode.season_number,
        episode_order_id=episode.episode_order_id,
    )
    if episode.library_media_type == MediaTypes.ANIME.value:
        seasons = seasons.filter(library_media_type=MediaTypes.ANIME.value)
    else:
        seasons = seasons.exclude(library_media_type=MediaTypes.ANIME.value)
    return seasons.order_by("pk").first()


def refresh_synced_episodes(episodes, user):
    """Capture secondary fields for existing episodes refreshed with their season."""
    if user.metadata_field_preferences:
        refresh_secondary_episode_observations(episodes, user)


def catalog_sync_payload(media_type, media_id, source, *args, user, item, language):
    """Publish a personal localization but use a neutral response for shared catalog fields."""
    from app.services.metadata_observations import normalize_language

    localized = services.get_media_metadata(
        media_type, media_id, source, *args, language=language
    )
    if (
        source not in {Sources.TMDB.value, Sources.TVDB.value}
        or media_type not in {"movie", "tv", "season", "episode", "anime"}
        or normalize_language(language) == normalize_language(settings.TMDB_LANG)
    ):
        return localized
    scoped = bool(user.metadata_field_preferences)
    if item and not scoped:
        model = apps.get_model("app", item.media_type)
        owner = "related_season__user" if item.media_type == "episode" else "user"
        address = Q(identity__item_id=item.pk)
        if item.media_type == "season":
            address |= Q(
                identity__item_id__in=season_sync_episode_items(item).values("pk")
            )
        scoped = (
            MetadataFieldOverride.objects.filter(address).exists()
            or model.objects.filter(item=item)
            .exclude(**{f"{owner}__metadata_field_preferences": {}})
            .exists()
            or CollectionEntry.objects.filter(item=item)
            .exclude(user__metadata_field_preferences={})
            .exists()
        )
    if scoped:
        return services.get_media_metadata(
            media_type, media_id, source, *args, language=settings.TMDB_LANG
        )
    return localized


def refresh_series_episode_titles(series, user, *, language):
    """Rewrite stored episode titles for each season of a refreshed series.

    Episode titles are saved when an episode is first tracked, so one watched
    while the provider still called it "TBA" keeps that name. History reads the
    stored title, and a series payload carries no episode names, so a series
    refresh fetches each season that has episode rows. A season that cannot be
    fetched is skipped; the series refresh itself has already succeeded.
    """
    from app import history_cache
    from app.models import Episode
    from app.providers import tmdb

    if series.source not in {Sources.TMDB.value, Sources.TVDB.value}:
        return
    seasons = Item.objects.filter(
        source=series.source,
        media_id=series.media_id,
        media_type=MediaTypes.SEASON.value,
    )
    if series.library_media_type == MediaTypes.ANIME.value:
        seasons = seasons.filter(library_media_type=MediaTypes.ANIME.value)
    else:
        seasons = seasons.exclude(library_media_type=MediaTypes.ANIME.value)

    changed_ids = set()
    for season in seasons.order_by("season_number", "pk"):
        existing = {ep.episode_number: ep for ep in season_sync_episode_items(season)}
        if not existing:
            continue
        cache.delete_many(
            metadata_utils.provider_metadata_cache_keys(
                season.source,
                MediaTypes.SEASON.value,
                season.media_id,
                season_number=season.season_number,
                language=language,
            ),
        )
        try:
            metadata = catalog_sync_payload(
                MediaTypes.SEASON.value,
                season.media_id,
                season.source,
                [season.season_number],
                item=season,
                user=user,
                language=language,
            )
            episodes = tmdb.process_episodes(metadata, [])
        except Exception as exc:
            logger.warning(
                "series_episode_titles_season_skipped media_id=%s source=%s season=%s error=%s",
                season.media_id,
                season.source,
                season.season_number,
                exception_summary(exc),
            )
            continue

        to_update = []
        for episode_data in episodes:
            episode_item = existing.get(episode_data.get("episode_number"))
            if episode_item is None:
                continue
            fields = Item.title_fields_from_episode_metadata(episode_data)
            if not fields["title"]:
                continue
            if any(getattr(episode_item, name) != value for name, value in fields.items()):
                for name, value in fields.items():
                    setattr(episode_item, name, value)
                to_update.append(episode_item)
        if to_update:
            Item.objects.bulk_update(
                to_update,
                ["title", "original_title", "localized_title"],
                batch_size=100,
            )
            changed_ids.update(episode_item.pk for episode_item in to_update)

    if changed_ids:
        user_ids = (
            Episode.objects.filter(item_id__in=changed_ids)
            .values_list("related_season__user_id", flat=True)
            .distinct()
        )
        for user_id in user_ids:
            history_cache.invalidate_history_cache(user_id, force=True)


def enrich_synced_item(
    item,
    metadata,
    *,
    source,
    route_media_type,
    tracking_media_type,
    season_number,
    user,
    queue_game_credits=True,
):
    """Apply the full metadata refresh to an already title/image-updated item.

    Shared by the Web UI "Sync metadata with provider" action and the REST
    API sync endpoints so both produce the same result. `route_media_type`
    is the movie/tv/season/episode/game/book "route" type used by
    metadata_resolution and trakt_popularity_service — for a season sync
    this is "season", even where a caller's own media_type parameter is
    fixed to "tv" (e.g. the API's season sync endpoint).

    Returns (warnings, preferred_provider_synced_or_none) — the second value
    is the preferred provider's source value if it was successfully synced,
    else None.

    ``queue_game_credits`` is off when many games are refreshed together: that
    job reads whole IMDB files for every game at once, so the caller queues it
    one time at the end.
    """
    warnings = []

    # A successful season re-fetch means the provider now has the season,
    # so the local-only flag and its media-server episode count are stale.
    if (
        route_media_type == MediaTypes.SEASON.value
        and item.provider_metadata_status
        and metadata.get("episodes")
    ):
        _save_provider_metadata_status(item, "")
        if item.local_season_episode_count is not None:
            item.local_season_episode_count = None
            item.save(update_fields=["local_season_episode_count"])

    metadata_update_fields = metadata_utils.apply_item_genres(
        item,
        metadata_utils.extract_metadata_genres(metadata),
    )
    metadata_update_fields.extend(metadata_utils.apply_item_metadata(item, metadata))
    if metadata_update_fields:
        metadata_update_fields = list(dict.fromkeys(metadata_update_fields))
        item.metadata_fetched_at = timezone.now()
        metadata_update_fields.append("metadata_fetched_at")
        item.save(update_fields=metadata_update_fields)

    # A sync just did a live fetch: make sure the detail view's stored-metadata
    # shortcut (media_details_views.can_skip_live_fetch) doesn't serve the
    # impoverished Item-only fallback on the page load(s) that follow (#931).
    cache.set(
        view_constants.force_live_metadata_cache_key(item.id),
        True,
        timeout=view_constants.FORCE_LIVE_METADATA_TIMEOUT,
    )

    if source == Sources.IGDB.value and route_media_type == MediaTypes.GAME.value:
        try:
            game_length_services.refresh_game_lengths(
                item,
                igdb_metadata=metadata,
                force=True,
                fetch_hltb=True,
            )
        except Exception as exc:
            logger.warning(
                "game_lengths_manual_refresh_failed item_id=%s media_id=%s error=%s",
                item.id,
                item.media_id,
                exception_summary(exc),
            )
            warnings.append(
                "Game length metadata could not be refreshed. Cached data will be used if available.",
            )

        # The logo and backdrop are looked up when the page next loads, in the
        # visitor's request, because a personal provider key only applies there.
        try:
            game_artwork.expire(item.media_id)
            cache.delete(f"igdb_carousel_v4_{item.media_id}")
        except Exception as exc:
            logger.warning(
                "game_artwork_refresh_failed item_id=%s media_id=%s error=%s",
                item.id,
                item.media_id,
                exception_summary(exc),
            )

    metadata_resolution.upsert_provider_links(
        item,
        metadata,
        provider=source,
        provider_media_type=tracking_media_type,
        season_number=season_number,
    )

    if source == Sources.TMDB.value and tracking_media_type == MediaTypes.TV.value:
        from app.tasks_genre import populate_genres_for_item_sync

        populate_genres_for_item_sync(item, metadata)

    refresh_secondary_provider_observations(item, user)
    preferred_provider = metadata_resolution.get_preferred_provider(
        user,
        item,
        route_media_type,
    )
    preferred_provider_synced = None
    if preferred_provider not in (source, Sources.MANUAL.value):
        preferred_media_id = metadata_resolution.resolve_provider_media_id(
            item,
            preferred_provider,
            route_media_type=route_media_type,
            season_number=season_number,
        )
        if preferred_media_id:
            language = metadata_resolution.metadata_language_default(user, item)
            preferred_tracking_type = metadata_resolution.get_tracking_media_type(
                route_media_type,
                source=preferred_provider,
            )
            cache.delete_many(
                metadata_utils.provider_metadata_cache_keys(
                    preferred_provider,
                    preferred_tracking_type,
                    preferred_media_id,
                    season_number=season_number,
                    language=language,
                ),
            )
            try:
                preferred_metadata = services.get_media_metadata(
                    metadata_resolution.provider_route_media_type(
                        route_media_type,
                        preferred_provider,
                    ),
                    preferred_media_id,
                    preferred_provider,
                    language=language,
                )
                metadata_resolution.upsert_provider_links(
                    item,
                    preferred_metadata,
                    provider=preferred_provider,
                    provider_media_type=preferred_tracking_type,
                    season_number=season_number,
                )
                preferred_provider_synced = preferred_provider
            except (
                requests.exceptions.RequestException,
                services.ProviderAPIError,
            ) as exc:
                logger.warning(
                    "preferred_provider_sync_failed item_id=%s preferred_provider=%s preferred_media_id=%s error=%s",
                    item.id,
                    preferred_provider,
                    preferred_media_id,
                    exception_summary(exc),
                )

    if trakt_popularity_service.supports_route_media_type(route_media_type):
        try:
            trakt_popularity_service.refresh_trakt_popularity(
                item,
                route_media_type=route_media_type,
                force=True,
            )
        except Exception as exc:
            logger.warning(
                "trakt_popularity_manual_refresh_failed item_id=%s media_id=%s error=%s",
                item.id,
                item.media_id,
                exception_summary(exc),
            )
            warnings.append(
                "Trakt popularity metadata could not be refreshed. Cached data will be used if available.",
            )

    if source == Sources.TMDB.value and tracking_media_type in (
        MediaTypes.MOVIE.value,
        MediaTypes.TV.value,
        MediaTypes.SEASON.value,
    ):
        credit_helpers.sync_item_credits_from_metadata(item, metadata)
    elif (
        queue_game_credits
        and source == Sources.IGDB.value
        and tracking_media_type == MediaTypes.GAME.value
    ):
        # No inline metadata payload for cast here — IMDB cast/crew is a
        # separate best-effort match+download pipeline that's too heavy to
        # run synchronously in a request. Queue it so a manual refresh
        # doesn't have to wait for the nightly job to pick this game up.
        from app.tasks_imdb import refresh_imdb_game_credits_from_datasets

        refresh_imdb_game_credits_from_datasets.apply_async(countdown=2)

    return warnings, preferred_provider_synced


def store_synced_metadata(
    item,
    metadata,
    *,
    media_id,
    source,
    route_media_type,
    tracking_media_type,
    season_number,
    library_media_type,
    user,
    language,
    queue_game_credits=True,
):
    """Write freshly fetched provider metadata to its Item, creating it if needed.

    The one place a metadata refresh is stored: the title page, the REST API and
    the refresh of a whole list all end here.

    Returns (item, warnings, preferred_provider_synced_or_none).
    """
    from app import history_cache
    from app.models import Episode
    from app.providers import tmdb

    # Extract number_of_pages for books
    number_of_pages = None
    if route_media_type == MediaTypes.BOOK.value:
        number_of_pages = metadata.get("max_progress") or metadata.get(
            "details", {}
        ).get("number_of_pages")

    library_media_type_value = (
        library_media_type or metadata.get("library_media_type") or route_media_type
    )
    item_fields = {
        **Item.title_fields_from_metadata(metadata),
        "image": metadata["image"],
    }
    # Only books resolve a page count here, so writing it unconditionally would
    # null a comic/manga count another path stored (#1077).
    if number_of_pages is not None:
        item_fields["number_of_pages"] = number_of_pages
    # Stamped at the single point provider metadata is written, so
    # freshness cannot drift from the data it describes.
    item_fields["metadata_refreshed_at"] = timezone.now()
    if item is None:
        item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=tracking_media_type,
            season_number=season_number,
            library_media_type=library_media_type_value,
            **item_fields,
        )
    else:
        item_fields["image"] = local_covers.provider_image_update(item_fields["image"])
        Item.objects.filter(pk=item.pk).update(
            **{**item_fields, **custom_metadata.locked_columns(item)}
        )
        item.refresh_from_db()

    # Update number_of_pages if it wasn't set but we have it now
    if (
        route_media_type == MediaTypes.BOOK.value
        and not item.number_of_pages
        and number_of_pages
    ):
        item.number_of_pages = number_of_pages
        item.save(update_fields=["number_of_pages"])

    warnings, preferred_provider_synced = enrich_synced_item(
        item,
        metadata,
        source=source,
        route_media_type=route_media_type,
        tracking_media_type=tracking_media_type,
        season_number=season_number,
        user=user,
        queue_game_credits=queue_game_credits,
    )

    title = metadata["title"]
    if season_number:
        title += f" - Season {season_number}"

    if route_media_type == MediaTypes.SEASON.value:
        # Store raw episodes before processing (for runtime extraction)
        raw_episodes = metadata.get("episodes", [])

        metadata["episodes"] = tmdb.process_episodes(
            metadata,
            [],
        )

        # Create a dictionary of existing episodes keyed by episode number
        existing_episodes = {
            ep.episode_number: ep
            for ep in season_sync_episode_items(item).order_by("pk")
        }

        episodes_to_update = []
        episode_item_ids_with_title_changes = set()
        episode_count = 0

        # Create a lookup for raw episode data by episode_number
        raw_episode_map = {ep["episode_number"]: ep for ep in raw_episodes}

        for episode_data in metadata["episodes"]:
            episode_number = episode_data["episode_number"]
            if episode_number in existing_episodes:
                episode_item = existing_episodes[episode_number]
                episode_title_fields = Item.title_fields_from_episode_metadata(
                    episode_data,
                )
                if episode_title_fields["title"]:
                    if any(
                        getattr(episode_item, field) != value
                        for field, value in episode_title_fields.items()
                    ):
                        episode_item_ids_with_title_changes.add(episode_item.pk)
                    for field, value in episode_title_fields.items():
                        setattr(episode_item, field, value)
                episode_item.image = local_covers.provider_image_update(episode_data["image"])

                # bulk_update skips Item.save, which is what holds locked fields.
                overview = episode_data.get("overview")
                if has_synopsis(
                    overview
                ) and "synopsis" not in custom_metadata.locked_fields(episode_item):
                    episode_item.synopsis = overview

                # Extract and update release_datetime from TMDB air_date
                air_date = episode_data.get("air_date")
                if air_date is not None:
                    # air_date is already converted to datetime by process_episodes
                    # or it's None if TMDB returned null
                    # Use same logic as process_season_episodes: only store meaningful dates
                    if (
                        hasattr(air_date, "year")
                        and air_date.year > MIN_PLAUSIBLE_AIR_YEAR
                    ):
                        local_air_date = timezone.localtime(air_date)
                        if (
                            local_air_date.hour,
                            local_air_date.minute,
                            local_air_date.second,
                            local_air_date.microsecond,
                        ) == (0, 0, 0, 0):
                            # process_episodes anchors a date-only value at
                            # local midnight. Store the unknown-time
                            # sentinel so release state treats it as an
                            # all-day date, not as released at midnight.
                            from events.calendar.helpers import date_parser

                            episode_item.release_datetime = date_parser(
                                local_air_date.date(),
                            )
                        else:
                            episode_item.release_datetime = air_date
                    else:
                        episode_item.release_datetime = None
                # If air_date is None, don't update release_datetime (keep existing or None)

                # Extract and update runtime_minutes from raw episode data
                raw_episode = raw_episode_map.get(episode_number)
                if raw_episode and raw_episode.get("runtime") is not None:
                    # Raw episode runtime is an integer (minutes) from TMDB
                    runtime_minutes = int(raw_episode["runtime"])
                    if runtime_minutes > 0:
                        episode_item.runtime_minutes = runtime_minutes

                episodes_to_update.append(episode_item)
                episode_count += 1

        logger.info(
            "Found %s existing episodes to update for %s",
            episode_count,
            title,
        )

        if episodes_to_update:
            updated_count = Item.objects.bulk_update(
                episodes_to_update,
                [
                    "title",
                    "original_title",
                    "localized_title",
                    "image",
                    "synopsis",
                    "release_datetime",
                    "runtime_minutes",
                ],
                batch_size=100,
            )
            logger.info(
                "Successfully updated %s episodes for %s (including release_datetime and runtime_minutes)",
                updated_count,
                title,
            )
            refresh_synced_episodes(episodes_to_update, user)

        if episode_item_ids_with_title_changes:
            history_user_ids = (
                Episode.objects.filter(
                    item_id__in=episode_item_ids_with_title_changes,
                )
                .values_list("related_season__user_id", flat=True)
                .distinct()
            )
            for user_id in history_user_ids:
                history_cache.invalidate_history_cache(user_id, force=True)
    elif tracking_media_type == MediaTypes.TV.value:
        refresh_series_episode_titles(item, user, language=language)

    item.fetch_releases(delay=False)
    return item, warnings, preferred_provider_synced


def refresh_item_metadata(item, user):
    """Fetch and store one existing item's provider metadata, outside a request.

    What the title page's "Sync metadata" does, for callers that refresh many
    titles. A provider failure keeps the metadata Floppy already had and raises.
    """
    language = metadata_resolution.metadata_language_default(user, item)
    cache_keys = metadata_utils.provider_metadata_cache_keys(
        item.source,
        item.media_type,
        item.media_id,
        season_number=item.season_number,
        language=language,
    )
    previous = cache.get_many(cache_keys)
    cache.delete_many(cache_keys)
    try:
        metadata = catalog_sync_payload(
            item.media_type,
            item.media_id,
            item.source,
            [item.season_number],
            item=item,
            user=user,
            language=language,
        )
    except Exception:
        cache.set_many(previous, settings.CACHE_TIMEOUT)
        raise
    return store_synced_metadata(
        item,
        metadata,
        media_id=item.media_id,
        source=item.source,
        route_media_type=item.media_type,
        tracking_media_type=item.media_type,
        season_number=item.season_number,
        library_media_type=item.library_media_type,
        user=user,
        language=language,
        queue_game_credits=False,
    )


def sync_podcast_show_from_rss(media_id, source):
    """Re-read a podcast show's RSS feed. Returns the show, or None if not one.

    Podcast shows have no upstream metadata provider to sync against -- the
    feed is the provider -- and they have no Item row of their own, since
    Items are per-episode. So this runs the feed reconcile and returns before
    the generic Item create/update path, which would otherwise mint a bogus
    show-level Item.
    """
    from app.fork_services_podcast import refresh_show_from_rss
    from app.models import PodcastShow

    show = PodcastShow.objects.filter(
        podcast_uuid=media_id,
        source=source,
    ).first()
    if show is None:
        return None
    refresh_show_from_rss(show)
    return show
