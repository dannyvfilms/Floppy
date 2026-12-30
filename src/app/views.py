import calendar
import contextlib
import json
import logging
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, timedelta
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse
from uuid import uuid4

import requests
from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required, login_required
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.paginator import EmptyPage, Paginator
from django.db import IntegrityError
from django.db.models import F, Max, Min
from django.db.models.functions import ExtractDay, ExtractMonth, TruncDate
from django.db.utils import OperationalError
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import NoReverseMatch, reverse
from django.utils import formats, timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.utils.timezone import datetime
from django.utils.translation import gettext, pgettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from app import (
    config,
    credits,  # noqa: A004  # app.credits module, not the site builtin
    custom_metadata,
    discover,
    fork_services_episode,
    helpers,
    history_cache,
    history_processor,
    image_cache,
    live_playback,
    metadata_utils,
    statistics_cache,
)

# history_cache is imported above
from app import (
    statistics as stats,
)
from app.activity_builders import (
    DETAIL_EPISODES_PER_PAGE,
    _annotate_home_card_images,
    _build_detail_activity_state,
    _build_detail_activity_subtitle,
    _detail_episode_number_for_pagination,
    _detail_episode_page_label,
    _format_detail_activity_duration,
    _get_game_lengths_refresh_lock,
    _normalize_detail_episode_actions,
    _paginate_detail_episodes,
    _queue_game_lengths_refresh,
    _should_queue_game_lengths_refresh,
)
from app.bulk_action_views import (
    bulk_collection_quick_add,
    bulk_delete,
    bulk_show_plays_start,
    bulk_show_plays_status,
    bulk_status_update,
)
from app.collection_views import (
    _build_collection_episode_audit_entries,
    _build_collection_season_audit_entries,
    _collection_quality_labels_by_item_id,
    _collection_redirect,
    _collection_source_labels_by_item_id,
    _episode_collection_entries,
    _format_collection_progress,
    _format_collection_progress_value,
    _item_has_collection_source_state,
    _most_common_quality_label,
    collection_add,
    collection_fields_save,
    collection_list,
    collection_modal,
    collection_quick_add,
    collection_remove,
    collection_remove_season,
    collection_status_api,
    collection_update,
    collection_update_season,
)
from app.columns import (
    resolve_column_config,
    resolve_columns,
    resolve_default_column_config,
    sanitize_column_prefs,
)
from app.db_retry import run_retryable_db_operation
from app.detail_builders import (
    _apply_cached_hltb_link,
    _build_detail_link_entry,
    _build_detail_person_rows,
    _build_game_length_card,
    _build_game_lengths_context,
    _build_imdb_rating_context,
    _build_mal_rating_context,
    _build_trakt_popularity_context,
    _format_game_length_minutes,
    _format_game_length_seconds,
    _normalize_detail_link_brand_key,
    build_detail_link_sections,
)
from app.discover import tab_cache as discover_tab_cache
from app.discover_views import (
    DISCOVER_ALLOWED_MEDIA_TYPES,
    DISCOVER_FAST_LOCAL_PLANNING_MEDIA_TYPES,
    DISCOVER_HIDDEN_SECTION,
    _apply_discover_response_headers,
    _build_track_modal_discover_tab_context,
    _coerce_discover_debug,
    _coerce_discover_media_type,
    _discover_candidate_seed,
    _discover_hidden_entries,
    _discover_media_options,
    _discover_model_for_media_type,
    _discover_planning_instance,
    _discover_response_rows,
    _discover_rows_context,
    _get_or_create_discover_item,
    _mark_discover_stale_without_refresh,
    _render_discover_row_fragment,
    _render_discover_rows_fragment,
    _resolve_discover_media_type_for_user,
    discover_action,
    discover_page,
    discover_rows,
    discover_toggle_hidden,
    refresh_discover,
)
from app.error_views import retry_startup_check
from app.forms import (
    BulkEpisodeTrackForm,
    CollectionEntryForm,
    EpisodeForm,
    ManualItemForm,
    PodcastShowTrackerForm,
    get_form_class,
)
from app.history_views import (
    _build_anniversary_history_days,
    _build_release_history_days,
    _cached_history_entry_matches_filters,
    _can_use_cached_month_history,
    _filter_cached_history_days,
    _filter_history_by_enabled_media_types,
    activity_sessions_modal,
    history,
    history_day_fragment,
    history_genres,
)
from app.home_artwork import (
    queue_missing_cover_prefetch,
    refresh_home_artwork,
)
from app.home_presentation import (
    deferred_groups_presentation,
    groups_presentation,
    home_labels,
)
from app.log_safety import exception_summary, safe_url
from app.media_details_views import _get_tv_runtime_display_fallback, media_details
from app.media_list_views import (
    MEDIA_LIST_NO_STATUS,
    MEDIA_LIST_NO_STATUS_LABEL,
    MEDIA_RATING_CHOICES,
    RECENTLY_NOT_RATED_DAYS,
    RECENTLY_NOT_RATED_KEY,
    RECENTLY_NOT_RATED_LABEL,
    MediaListEntry,
    _collect_reading_activity_day_keys,
    _tracked_media_entries,
    media_list,
    toggle_pinned_provider,
    update_table_columns,
)
from app.metadata_sync_views import (
    _build_flat_anime_episode_preview,
    _build_local_tv_with_seasons_metadata,
    _build_missing_season_metadata,
    _get_local_show_item,
    _resolve_current_display_metadata_payload,
    _save_provider_metadata_status,
    list_hardcover_editions,
    migrate_grouped_anime,
    move_library_item,
    remap_metadata_provider,
    search_library_move_candidates,
    search_remap_candidates,
    set_hardcover_edition,
    switch_tv_provider,
    sync_metadata,
    update_item_image,
    update_manual_item_metadata,
    update_metadata_language_preference,
    update_metadata_provider_preference,
)
from app.models import (
    TV,
    Album,
    Anime,
    Artist,
    BasicMedia,
    Book,
    CollectionEntry,
    Comic,
    CreditRoleType,
    DiscoverFeedback,
    DiscoverFeedbackType,
    Episode,
    Game,
    Item,
    ItemPersonCredit,
    ItemTag,
    Manga,
    MediaTypes,
    MetadataProviderPreference,
    Movie,
    Music,
    Person,
    PodcastShow,
    ProviderMetadataStatus,
    Season,
    Sources,
    Status,
    Studio,
    Tag,
    Track,
)
from app.music_album_views import (
    album_delete,
    album_save,
    album_track_modal,
    delete_all_album_plays_view,
    delete_all_artist_plays_view,
    list_music_releases,
    set_music_release,
    song_save,
    sync_album_metadata_view,
)
from app.music_views import (
    _build_music_album_activity_subtitle,
    _build_music_artist_activity_subtitle,
    _build_music_detail_secondary_actions,
    _music_activity_date_range,
    _music_album_detail_url,
    _music_artist_detail_url,
    _music_bulk_redirect_url,
    _music_track_detail_url,
    _render_music_album_details,
    _render_music_artist_details,
    _render_music_track_details,
    _render_music_tracker_modal,
    album_detail,
    artist_delete,
    artist_detail,
    artist_discography_more,
    artist_save,
    artist_track_modal,
    create_album_from_search,
    create_artist_from_search,
    music_album_details,
    music_album_track_rows,
    music_artist_details,
    music_repair_status,
    music_track_details,
    music_track_details_no_album,
    music_track_notes,
    music_track_play,
    prefetch_artist_covers,
    prefetch_artist_relation_images,
    sync_artist_discography_view,
    track_detail,
)
from app.people_views import person_credit_facts, person_detail, studio_detail
from app.podcast_views import (
    podcast_episode_add,
    podcast_episode_delete,
    podcast_episode_edit,
    podcast_episodes_api,
    podcast_episodes_manage,
    podcast_mark_all_played,
    podcast_save,
    podcast_show_delete,
    podcast_show_detail,
    podcast_show_save,
    podcast_show_track_modal,
)
from app.providers import (
    comicvine,
    hardcover,
    igdb,
    mangaupdates,
    manual,
    openlibrary,
    rottentomatoes,
    services,
    tmdb,
)
from app.quick_dates import quick_progress_time
from app.save_views import (
    episode_bulk_save,
    episode_drop,
    episode_history_poll,
    episode_save,
    media_delete,
    media_rewatch,
    media_save,
)
from app.score_views import (
    _collect_music_history_day_keys_for_album_ids,
    _collect_music_history_day_keys_for_artist,
    detail_score_poll,
    update_album_score,
    update_artist_score,
    update_episode_score,
    update_media_score,
    update_podcast_show_score,
    update_track_score,
)
from app.search_views import (
    _mark_grouped_anime_route,
    media_search,
    search_results_json,
    search_suggestions,
)
from app.season_details_views import season_details
from app.services import (
    anime_migration,
    bulk_episode_tracking,
    bulk_music_tracking,
    manual_music,
    metadata_resolution,
    rottentomatoes_scores,
)
from app.services import game_lengths as game_length_services
from app.services import music as sync_services
from app.services import trakt_popularity as trakt_popularity_service
from app.services.metadata_fields import (
    apply_detail_selection,
    metadata_preferences,
    observed_rating_chips,
    stored_detail_metadata,
    visible_rating,
)
from app.services.tracking_hydration import (
    ensure_item_metadata,
    ensure_item_metadata_from_discover_seed,
)
from app.signals import suppress_media_cache_change_signals
from app.statistics_views import (
    _STATISTICS_HOURS_DISPLAY_RE,
    STATISTICS_CARD_LAST_YEAR_LABELS,
    STATISTICS_COMPARE_LABELS,
    STATISTICS_COMPARE_LAST_YEAR,
    STATISTICS_COMPARE_NONE,
    STATISTICS_COMPARE_PREVIOUS_PERIOD,
    _adjust_month_delta,
    _build_hours_per_media_type_comparison,
    _dates_close,
    _format_statistics_percent_change,
    _format_statistics_range_label,
    _format_statistics_total_for_media_type,
    _get_predefined_range_date_strings,
    _get_statistics_card_comparison_suffix,
    _get_statistics_card_range_label,
    _get_statistics_card_tooltip_labels,
    _get_statistics_minutes_by_type,
    _identify_predefined_range,
    _normalize_statistics_compare_mode,
    _parse_statistics_total_display_to_minutes,
    _resolve_statistics_comparison_range,
    _resolve_statistics_range_inputs,
    _statistics_day_boundary,
    refresh_statistics,
    select_featured_person,
    statistics,
    statistics_detail,
    statistics_export_view,
    statistics_talent_fragment,
    update_statistics_compare_mode,
    update_statistics_media_types,
    update_statistics_preferences,
    update_top_talent_sort,
)
from app.tag_views import (
    _detail_request_url,
    _parse_detail_tag_preview_genres,
    _render_tag_modal_response,
    _resolve_detail_tag_genres,
    _user_tags_for_item,
    favorite_toggle,
    tag_bulk_toggle,
    tag_create,
    tag_delete,
    tag_index,
    tag_item_toggle,
    tag_people,
    tags_modal,
)
from app.templatetags import app_tags
from app.track_modal_views import (
    _bulk_episode_presentation,
    _DummyPodcastWrapper,
    _render_podcast_show_track_modal,
    _render_standard_track_modal,
    _track_modal_release_date_shortcut,
    _track_modal_release_runtime_minutes,
    track_modal,
)
from app.tv_sort import _sort_tv_media_by_time_left
from app.view_constants import (
    DETAIL_SECONDARY_FRAGMENT,
    LOCAL_ONLY_MISSING_SEASON_BANNER,
)
from integrations import anime_mapping
from integrations.models import CollectionSourceState
from lists.models import CustomList
from lists.views_helpers import get_public_list_for_item
from users.home_screen import (
    build_home_page_groups,
    build_home_page_manifest,
    build_home_row,
    warm_first_group_split,
)
from users.models import (
    HomeSortChoices,
    MediaSortChoices,
    MediaStatusChoices,
    TopTalentSortChoices,
)

logger = logging.getLogger(__name__)

# The Trakt series graph polls every 5 seconds while ratings are missing; this
# bounds it to about a minute per page view.
TRAKT_SERIES_GRAPH_MAX_POLLS = 12


@login_not_required
@require_GET
def serve_image_cache(request, token):
    """Serve an approved provider image from the public derived-data cache."""
    return image_cache.serve_cached_image(token, request)


@login_not_required
@require_GET
def serve_local_archive(request, token):
    """Serve retained artwork for a tracked entity without provider access."""
    from app import local_archive

    return local_archive.serve_archived_image(token, request)


def home(request):
    """Home page with media items in progress."""
    try:
        items_limit = 14
        try:
            load_row_id = int(request.GET.get("load_row", ""))
        except (TypeError, ValueError):
            load_row_id = None
        try:
            load_row_offset = max(int(request.GET.get("offset", "0")), 0)
        except (TypeError, ValueError):
            load_row_offset = 0
        try:
            # A random shelf's shuffle, carried by its load-more requests so
            # later pages continue the same order.
            load_row_seed = int(request.GET.get("seed", ""))
        except (TypeError, ValueError):
            load_row_seed = None

        # First paint renders only the first group; the rest arrive one row
        # at a time via home_row_fragment. Row-append requests build only
        # their target shelf.
        defer_remaining_groups = load_row_id is None
        manifest = (
            build_home_page_manifest(request.user)
            if defer_remaining_groups
            else None
        )
        deferred_source = []
        if manifest is not None:
            # The shell renders a group only if its shelves are already
            # cached; cold shelves load as their own fragments.
            inline_index, defer_from = warm_first_group_split(
                request.user, manifest, items_limit
            )
            deferred_source = manifest[defer_from:]
            groups = [manifest[inline_index]] if inline_index is not None else []
        else:
            groups = None
        home_groups = (
            build_home_page_groups(
                request.user,
                items_limit,
                load_row_id=load_row_id,
                load_row_offset=load_row_offset,
                load_row_seed=load_row_seed,
                append_only=bool(request.headers.get("HX-Request") and load_row_id),
                only_row_id=load_row_id if request.headers.get("HX-Request") else None,
                first_group_only=defer_remaining_groups,
                groups=groups,
            )
            if groups != []
            else []
        )

        deferred_groups = [
            {
                "key": group.get("key"),
                "media_type": group["media_type"],
                "label": group["label"],
                "icon_svg": group["icon_svg"],
                "row_ids": [row.id for row in group["rows"]],
            }
            for group in deferred_source
        ]

        if request.headers.get("HX-Request") and load_row_id:
            target_row = next(
                (
                    row
                    for group in home_groups
                    for row in group["rows"]
                    if row["row_id"] == load_row_id
                ),
                None,
            )
            if target_row is None:
                return HttpResponse("")
            response = render(
                request,
                "app/components/home_grid.html",
                {
                    "media_list": target_row,
                    "user": request.user,
                    "MediaTypes": MediaTypes,
                    "IMG_NONE": settings.IMG_NONE,
                },
            )
            # The client's data-total-count is frozen at the initial page
            # render (home_grid.html carries no total/loaded data), so
            # report the freshly computed values on every load-more
            # response to keep it in sync.
            response["X-Home-Row-Total"] = str(target_row["total"])
            response["X-Home-Row-Loaded"] = str(target_row["loaded_count"])
            response["X-Home-Row-Seed"] = str(target_row.get("seed", 0))
            return response

        context = {
            "user": request.user,
            "home_groups": home_groups,
            "items_limit": items_limit,
            "active_playback_cards": live_playback.build_home_playback_cards(
                request.user
            ),
            "MediaTypes": MediaTypes,
            "IMG_NONE": settings.IMG_NONE,
            "defer_remaining_groups": bool(deferred_groups),
            "deferred_groups": deferred_groups,
            "home_props": {
                "groups": groups_presentation(
                    home_groups,
                    request.user,
                    request,
                ),
                "deferredGroups": deferred_groups_presentation(deferred_groups),
                "showMediaTypeHeaders": bool(
                    request.user.home_show_media_type_headers
                ),
                "readOnly": not request.user.is_authenticated,
                "itemsLimit": items_limit,
                "settingsUrl": reverse("home_screen"),
                "csrfToken": get_token(request),
                "labels": home_labels(),
            },
        }
        return render(request, "app/home.html", context)
    except OperationalError:
        logger.exception("Database error in home view")
        # Return empty state on database error
        context = {
            "user": request.user,
            "home_groups": [],
            "items_limit": 14,
            "database_error": True,
            "active_playback_cards": [],
            "MediaTypes": MediaTypes,
            "IMG_NONE": settings.IMG_NONE,
            "defer_remaining_groups": False,
            "deferred_groups": [],
            "home_props": {
                "groups": [],
                "deferredGroups": [],
                "showMediaTypeHeaders": False,
                "readOnly": not request.user.is_authenticated,
                "itemsLimit": 14,
                "settingsUrl": reverse("home_screen"),
                "csrfToken": get_token(request),
                "labels": home_labels(),
            },
        }
        return render(request, "app/home.html", context)


@require_GET
def home_row_fragment(request, row_id: int):
    """One deferred Home row, fetched independently as its data becomes ready."""
    try:
        row = build_home_row(request.user, row_id, items_limit=14)
    except OperationalError:
        logger.exception("Database error in deferred home row")
        return HttpResponse(status=503)
    if row is None:
        return HttpResponse("")
    return render(
        request,
        "app/components/_scrollable_row.html",
        {
            "row": row,
            "user": request.user,
            "MediaTypes": MediaTypes,
            "IMG_NONE": settings.IMG_NONE,
            "return_url": reverse("home"),
            "rails_mount": True,
        },
    )


@require_GET
@login_required
def home_rows_artwork_refresh(request):
    """Coalesced HTMX polling endpoint for music/podcast row artwork.

    One request refreshes every polled row: rebuilds them in a single
    build_home_page_groups pass (bypassing and rewriting the row cache,
    since cover updates don't fire user-scoped invalidation signals),
    returns each row as an out-of-band swap, and re-renders the poller —
    which self-terminates once no row still needs covers.

    Rebuilding the rows materializes the user's whole music/podcast
    library (multi-second on large libraries), so when the missing-cover
    fingerprint is unchanged since the last poll the rebuild is skipped
    and only the poller is re-armed.
    """
    raw_ids = request.GET.get("ids", "")
    row_ids = {int(part) for part in raw_ids.split(",") if part.strip().isdigit()}
    # Deferred rows can still be loading after the first poll. Keep polling
    # cheaply until they settle instead of re-arming the poller from each
    # row fragment (which would replace the poller and re-render rows).
    raw_pending = request.GET.get("pending", "")
    rows_pending = raw_pending.isdigit() and int(raw_pending) > 0
    if not row_ids:
        return render(
            request,
            "app/components/home_artwork_poller.html",
            {
                "poll_row_ids": [],
                "active": rows_pending,
                "retry_soon": rows_pending,
            },
        )

    rows, poll_row_ids, rows_pending = refresh_home_artwork(
        request.user,
        row_ids,
        rows_pending,
    )
    if not rows:
        # No cover changed since the last poll: keep polling (and keep
        # retrying prefetch, it has its own cooldown) without paying the
        # row rebuild.
        return render(
            request,
            "app/components/home_artwork_poller.html",
            {
                "poll_row_ids": poll_row_ids,
                "active": rows_pending,
                "retry_soon": rows_pending,
            },
        )

    row_fragments = [
        render_to_string(
            "app/components/_scrollable_row.html",
            {
                "row": row,
                "user": request.user,
                "MediaTypes": MediaTypes,
                "IMG_NONE": settings.IMG_NONE,
                "force_artwork_anchor": True,
                "oob_swap": True,
                "rails_mount": True,
            },
            request=request,
        )
        for row in rows
    ]
    poller = render_to_string(
        "app/components/home_artwork_poller.html",
        {
            "poll_row_ids": poll_row_ids,
            "active": rows_pending,
            "retry_soon": rows_pending,
        },
        request=request,
    )
    return HttpResponse(poller + "".join(row_fragments))


@require_GET
@login_required
def home_row_artwork_refresh(request, row_id: int):
    """Legacy single-row artwork refresh (superseded by the coalesced poll).

    Re-renders one row, refreshing its cache; still used as a fallback URL.
    """
    home_groups = build_home_page_groups(
        request.user,
        items_limit=14,
        only_row_id=row_id,
        refresh_row_cache=True,
    )
    row = next(
        (r for group in home_groups for r in group["rows"] if r["row_id"] == row_id),
        None,
    )
    if row is None:
        return HttpResponse("")

    if row.get("poll_for_covers"):
        queue_missing_cover_prefetch(request.user)

    return render(
        request,
        "app/components/_scrollable_row.html",
        {
            "row": row,
            "user": request.user,
            "MediaTypes": MediaTypes,
            "IMG_NONE": settings.IMG_NONE,
            "force_artwork_anchor": True,
            "rails_mount": True,
        },
    )


def trakt_series_graph_fragment(request, source, media_id):
    """HTMX polling fragment for the Trakt episode ratings series graph.

    Returns the inner grid content (or skeleton) and drops hx-trigger once
    all episode Items have trakt_rating, so polling stops automatically.
    """
    from app.detail_builders import _build_series_graph_data
    from app.models import Item, MediaTypes

    graph_data = _build_series_graph_data(
        source,
        str(media_id),
        use_trakt=True,
        include_unrated=True,
    )

    # Unaired episodes never get a Trakt rating, and some aired ones never
    # collect votes, so polling stops on its own after a bounded number of
    # tries instead of every 5 seconds for as long as the page stays open.
    try:
        attempt = max(int(request.GET.get("attempt", 0)), 0)
    except (TypeError, ValueError):
        attempt = 0
    poll_for_graph = (
        attempt < TRAKT_SERIES_GRAPH_MAX_POLLS
        and Item.objects.filter(
            media_id=str(media_id),
            source=source,
            media_type=MediaTypes.EPISODE.value,
            season_number__gt=0,
            trakt_rating__isnull=True,
        )
        .exclude(release_datetime__gt=timezone.now())
        .exists()
    )

    return render(
        request,
        "app/components/trakt_series_graph_fragment.html",
        {
            "graph_data": graph_data,
            "poll_for_graph": poll_for_graph,
            "next_attempt": attempt + 1,
            "source": source,
            "media_id": media_id,
        },
    )


@login_not_required
@require_GET
def rt_extras(
    request,
    source,
    media_type,
    media_id,
    season_number=None,
):
    """HTMX fragment: the deferred Rotten Tomatoes extras for a detail page.

    Loaded after the page renders because a cold match searches and scrapes
    rottentomatoes.com; results cache for a week. Returns out-of-band
    Tomatometer/Popcornmeter score cards plus an external-links chip for
    movie/TV/anime/season pages (which warms the match cache
    `build_detail_link_sections` reads on later renders).
    """
    if not visible_rating(metadata_preferences(request.user), "rottentomatoes", True):
        return HttpResponse("")
    rt_link = None
    rt_scores = None

    try:
        if media_type == MediaTypes.SEASON.value:
            tv_metadata = services.get_media_metadata(
                "tv_with_seasons",
                media_id,
                source,
                [season_number],
            )
            rt_scores = rottentomatoes.season_scores(tv_metadata, season_number)
            rottentomatoes_scores.store_fetched(
                media_type, media_id, source, rt_scores, season_number,
            )
            rt_link = (rt_scores or {}).get("url")
        elif media_type in rottentomatoes.LINKED_MEDIA_TYPES:
            media_metadata = services.get_media_metadata(
                media_type, media_id, source
            )
            rt_scores = rottentomatoes.media_scores(media_metadata)
            rottentomatoes_scores.store_fetched(
                media_type, media_id, source, rt_scores,
            )
            rt_link = (rt_scores or {}).get("url")
    except services.ProviderAPIError:
        # the page already showed any provider error; just leave the extras out
        logger.warning(
            "Rotten Tomatoes extras unavailable for %s %s", media_type, media_id
        )

    rt_link_entry = (
        _build_detail_link_entry("Rotten Tomatoes", rt_link, "rottentomatoes")
        if rt_link
        else None
    )
    return render(
        request,
        "app/components/rt_extras.html",
        {
            "rt_link": rt_link_entry,
            "rt_scores": rt_scores,
        },
    )


def active_playback_fragment(request):
    """HTMX fragment: return the active playback cards or empty response."""
    cards = live_playback.build_home_playback_cards(request.user)
    if not cards:
        return HttpResponse("")
    return render(
        request,
        "app/components/active_playback_cards.html",
        {
            "active_playback_cards": cards,
        },
    )


@require_POST
def progress_edit(request, media_type, instance_id):
    """Increase or decrease the progress of a media item from home page."""
    operation = request.POST["operation"]

    media = BasicMedia.objects.get_media_prefetch(
        request.user,
        media_type,
        instance_id,
    )

    if operation == "increase":
        try:
            increase_kwargs = {}
            if media_type in {MediaTypes.TV.value, MediaTypes.SEASON.value}:
                increase_kwargs["watch_operation_id"] = request.POST.get(
                    "watch_operation_id"
                )
            media.quick_time = quick_progress_time(
                request.headers.get("X-Timezone"),
                keep_instant=False,
            )
            media.increase_progress(**increase_kwargs)
        except ValidationError:
            return HttpResponseBadRequest("Invalid watch operation")
        except fork_services_episode.EpisodeWatchConflictError as error:
            return HttpResponse(str(error), status=409)
    elif operation == "decrease":
        media.decrease_progress()

    if media_type in {MediaTypes.TV.value, MediaTypes.SEASON.value}:
        # clear prefetch cache to get the updated episodes
        media = BasicMedia.objects.get_media_prefetch(
            request.user,
            media_type,
            instance_id,
        )

    if media_type == MediaTypes.GAME.value:
        # Keep showing total playtime across sessions, as Home first rendered it.
        entries = list(
            Game.objects.filter(user=request.user, item_id=media.item_id),
        )
        if len(entries) > 1:
            BasicMedia.objects._aggregate_item_data(media, entries)

    context = {
        "media": media,
        "library_card": request.POST.get("library_card") == "1",
    }
    response = render(
        request,
        "app/components/progress_changer.html",
        context,
    )
    # Tell every React card for this item its new status, so a Home or library
    # card's chip follows the quick update without a page reload. Library
    # cards also get their refreshed progress bar and lines.
    from app.card_events import add_card_update
    from app.card_surfaces import card_context

    extra = None
    if request.POST.get("library_card") == "1" and media_type in {
        MediaTypes.TV.value,
        MediaTypes.SEASON.value,
    }:
        card_ctx = card_context(
            {
                "user": request.user,
                "request": request,
                "csrf_token": get_token(request),
            },
            "library",
            {
                "media": media,
                "item": media.item,
                "title": media.item,
                "card_media_type": media_type,
                "image_override": getattr(media, "card_image_override", None)
                or media.item.image,
                "image_source": getattr(media, "card_image_source", None) or "primary",
                "enable_bulk_select": True,
            },
        )
        card_model = (card_ctx.get("react_props") or {}).get("model") or {}
        extra = {
            "progressBar": card_model.get("progressBar"),
            "lines": card_model.get("lines"),
        }
    return add_card_update(response, media.item, media, request.user, extra)


@login_not_required
@never_cache
@require_GET
@stored_detail_metadata
def episode_details(
    request,
    source,
    media_id,
    title,
    season_number,
    episode_number,
    parent_media_type=None,
):
    """Return the details page for a single episode."""
    identity = getattr(request, "floppy_identity", None)
    field_selection = getattr(request, "metadata_field_selection", None)
    addressed_item = identity.item if identity is not None else None
    is_anonymous = not request.user.is_authenticated
    public_list_view = request.GET.get("public_view") == "1"
    public_view = is_anonymous or public_list_view
    if parent_media_type is None:
        parent_media_type = metadata_resolution.show_page_library(
            request.user,
            source,
            media_id,
            addressed_item=addressed_item,
        )

    # Match season/media detail pages: honor the user's metadata language
    # (and any per-show override) instead of always using TMDB_LANG.
    show_media_type = (
        MediaTypes.ANIME.value
        if parent_media_type == MediaTypes.ANIME.value
        else MediaTypes.TV.value
    )
    show_item = _get_local_show_item(media_id, source, parent_media_type=show_media_type)
    metadata_language = metadata_resolution.metadata_language_default(
        None if is_anonymous else request.user,
        show_item,
    )

    try:
        tv_with_seasons_metadata = services.get_media_metadata(
            "tv_with_seasons",
            media_id,
            source,
            [season_number],
            language=metadata_language,
            user=None if is_anonymous else request.user,
        )
    except services.ProviderAPIError:
        if not (field_selection and field_selection["stored_only"]):
            raise
        tv_with_seasons_metadata = _build_local_tv_with_seasons_metadata(
            media_id, source, show_item=show_item,
        )
    season_key = f"season/{season_number}"
    season_metadata = tv_with_seasons_metadata.get(season_key) or {}

    if public_view:
        current_season_instance = None
        episodes_in_db = []
    else:
        season_library_media_type = (
            MediaTypes.ANIME.value
            if parent_media_type == MediaTypes.ANIME.value
            else None
        )
        user_seasons = BasicMedia.objects.filter_media_prefetch(
            request.user,
            media_id,
            MediaTypes.SEASON.value,
            source,
            season_number=season_number,
            library_media_type=season_library_media_type,
        )
        current_season_instance = user_seasons[0] if user_seasons else None
        episodes_in_db = (
            current_season_instance.episodes.all() if current_season_instance else []
        )

    processed_episodes = []
    if season_metadata.get("episodes"):
        if source == Sources.MANUAL.value:
            from app.providers import manual

            processed_episodes = manual.process_episodes(
                season_metadata,
                episodes_in_db,
                season=current_season_instance,
            )
        else:
            processed_episodes = tmdb.process_episodes(
                season_metadata,
                episodes_in_db,
                season=current_season_instance,
            )
    elif field_selection and field_selection["stored_only"]:
        processed_episodes = _build_missing_season_metadata(
            tv_with_seasons_metadata, media_id, source, season_number, episodes_in_db,
            show_item=show_item, addressed_episode=addressed_item,
        )["episodes"]

    processed_episodes = _normalize_detail_episode_actions(processed_episodes)
    episode_data = next(
        (ep for ep in processed_episodes if ep["episode_number"] == episode_number),
        None,
    )

    episode_numbers = [ep["episode_number"] for ep in processed_episodes]
    current_episode_index = (
        episode_numbers.index(episode_number)
        if episode_number in episode_numbers
        else None
    )
    prev_episode_number = (
        episode_numbers[current_episode_index - 1]
        if current_episode_index is not None and current_episode_index > 0
        else None
    )
    next_episode_number = (
        episode_numbers[current_episode_index + 1]
        if current_episode_index is not None
        and current_episode_index < len(episode_numbers) - 1
        else None
    )

    episode_metadata = {}
    if source == Sources.TMDB.value:
        with contextlib.suppress(Exception):
            episode_metadata = tmdb.episode(
                media_id,
                season_number,
                episode_number,
                language=metadata_language,
            )

    episode_item_qs = Item.objects.filter(
        media_id=media_id,
        source=source,
        media_type=MediaTypes.EPISODE.value,
        season_number=season_number,
        episode_number=episode_number,
    )
    if parent_media_type == MediaTypes.ANIME.value:
        episode_item_qs = episode_item_qs.filter(
            library_media_type=MediaTypes.ANIME.value,
        )
    else:
        episode_item_qs = episode_item_qs.exclude(
            library_media_type=MediaTypes.ANIME.value,
        )
    episode_item = addressed_item or episode_item_qs.first()

    if not public_view and identity is not None:
        from app.services.identity_watches import episode_plays

        if episode_data is not None:
            plays = list(episode_plays(identity, request.user))
            original = episode_data.get("all_history", episode_data.get("history", []))
            if identity.has_relationships or {play.pk for play in plays} != {
                play.pk for play in original
            }:
                pass_plays, all_plays = helpers.split_pass_history(plays, current_season_instance)
                episode_data["history"] = pass_plays
                episode_data["all_history"] = all_plays

    list_owner = None
    public_notes_view = False
    if public_list_view:
        public_list = get_public_list_for_item(
            request.GET.get("public_list"),
            episode_item,
        )
        if public_list:
            list_owner = public_list.owner
            public_notes_view = public_list.include_notes

    if episode_data is not None and episode_item is not None:
        episode_data["item"] = episode_item

    imdb_score = _build_imdb_rating_context(episode_item, MediaTypes.EPISODE.value)
    if field_selection:
        episode = episode_data or {}
        episode_metadata = apply_detail_selection(
            request,
            {
                "synopsis": episode.get("overview"),
                "episode_thumbnail": episode.get("image"),
                "release_date": episode.get("air_date"),
                **episode_metadata,
                "title": (
                    episode_metadata.get("episode_title")
                    or episode.get("title")
                    or pgettext("episode picker", "Episode %(value_1)s") % {"value_1": episode_number}
                ),
                "source": source,
            },
            field_selection,
        )
        imdb_score = visible_rating(field_selection, "imdb", imdb_score)
        if episode_data is not None:
            active_fields = field_selection["active_fields"]
            if "title" in active_fields:
                episode_data["title"] = episode_metadata["title"]
                episode_metadata["episode_title"] = episode_metadata["title"]
            if "description" in active_fields:
                episode_data["overview"] = episode_metadata["synopsis"]
            if "episode_thumbnail" in active_fields:
                episode_data["image"] = episode_metadata["episode_thumbnail"] or settings.IMG_NONE
            if "release_date" in active_fields:
                episode_data["air_date"] = episode_metadata["release_date"]
    # Score-chip source links. The TMDB episode URL is derivable from the route;
    # the IMDb tconst is stored by imdb_ratings.sync_episode_ratings.
    tmdb_episode_url = (
        f"https://www.themoviedb.org/tv/{media_id}/season/{season_number}"
        f"/episode/{episode_number}"
        if source == Sources.TMDB.value
        else ""
    )
    imdb_episode_id = episode_item.imdb_rating_tconst if episode_item else None
    imdb_episode_url = (
        f"https://www.imdb.com/title/{imdb_episode_id}/" if imdb_episode_id else ""
    )

    season_url = reverse(
        "anime_season_details"
        if parent_media_type == MediaTypes.ANIME.value
        else "season_details",
        kwargs={
            "source": source,
            "media_id": media_id,
            "title": title,
            "season_number": season_number,
        },
    )

    # Surface the note from the most recent watch that has one, the same way
    # the movie/season pages do (issue #377). Keep all notes-holding watches
    # so the notes section can list every watch (see notes_entries).
    notes_entry = None
    notes_entries = []
    if not public_view:
        history = (episode_data or {}).get("history", [])
        notes_entries = [
            watch for watch in history if watch.notes and watch.notes.strip()
        ]
        notes_entry = notes_entries[0] if notes_entries else None
    elif public_notes_view and list_owner:
        public_user_medias = list(
            BasicMedia.objects.filter_media_prefetch(
                list_owner,
                media_id,
                MediaTypes.EPISODE.value,
                source,
                season_number=season_number,
                episode_number=episode_number,
                library_media_type=(
                    episode_item.library_media_type if episode_item else None
                ),
                item_id=episode_item.pk if addressed_item else None,
            ),
        )
        notes_entries = [
            entry for entry in public_user_medias if entry.notes and entry.notes.strip()
        ]
        notes_entry = notes_entries[0] if notes_entries else None

    episode_title = (
        episode_metadata["selected_title"]
        if "selected_title" in episode_metadata
        else episode_metadata.get("episode_title")
        or (episode_data or {}).get("title")
        or pgettext("episode picker", "Episode %(value_1)s") % {"value_1": episode_number}
    )
    show_title = tv_with_seasons_metadata.get("title") or title
    show_url = app_tags.media_url(show_item) or reverse(
        "media_details",
        kwargs={
            "source": source,
            "media_type": parent_media_type,
            "media_id": media_id,
            "title": slugify(show_title) or "show",
        },
    )
    # The shape the shared detail page reads for every type.
    media = {
        "media_type": MediaTypes.EPISODE.value,
        "source": source,
        "media_id": media_id,
        "title": episode_title,
        "show_title": show_title,
        "show_url": show_url,
        "image": (episode_data or {}).get("image"),
        "synopsis": (episode_data or {}).get("overview") or "",
        "score": episode_metadata.get("score"),
        # A score nobody voted on is not shown.
        "score_count": episode_metadata.get("score_count") or None,
        "genres": season_metadata.get("genres") or [],
        "details": {},
    }
    context = {
        "user": request.user,
        "media": media,
        "media_type": MediaTypes.EPISODE.value,
        "page_title": f"{episode_title} - {show_title}",
        "display_provider": source,
        "score_link_url": tmdb_episode_url,
        "imdb_score_link_url": imdb_episode_url,
        # Provider text is plain; the synopsis must not treat it as markup.
        "synopsis_plain": True,
        "episode": episode_data,
        "notes_entry": notes_entry,
        "notes_entries": notes_entries,
        "episode_notes_modal_target_id": (
            f"episode-notes-modal-{source}-{media_id}-{season_number}-{episode_number}"
        ),
        "detail_notes_target_id": (
            f"episode-notes-modal-{source}-{media_id}-{season_number}-{episode_number}"
        ),
        "detail_notes_modal_url": reverse(
            "track_modal",
            kwargs={
                "source": source,
                "media_type": MediaTypes.EPISODE.value,
                "media_id": media_id,
                "season_number": season_number,
            },
        ),
        "episodes": processed_episodes,
        "prev_episode_number": prev_episode_number,
        "next_episode_number": next_episode_number,
        "episode_metadata": episode_metadata,
        "imdb_score": imdb_score,
        "observed_rating_chips": observed_rating_chips(field_selection, exclude={
            source if episode_metadata.get("score_count") is not None else None,
            "imdb" if imdb_score else None,
        }),
        "season_metadata": season_metadata,
        "current_instance": current_season_instance,
        "public_view": public_view,
        "public_notes_view": public_notes_view,
        "show_notes": not public_view or public_notes_view,
        "parent_media_type": parent_media_type,
        "season_url": season_url,
        "show_url": show_url,
        "media_id": media_id,
        "source": source,
        "season_number": season_number,
        "episode_number": episode_number,
        "show_title": show_title,
        "season_title": season_metadata.get("season_title")
        or f"Season {season_number}",
        "episode_title": episode_title,
        "picker_number": (episode_data or {}).get("display_episode_number")
        or (episode_data or {}).get("episode_number"),
        "detail_return_url": request.build_absolute_uri(),
        "detail_link_sections": build_detail_link_sections(
            {**episode_metadata, "media_id": media_id}, MediaTypes.EPISODE.value,
            source, source, item=episode_item, viewer=None if public_view else request.user,
        ),
        **_build_detail_person_rows(episode_metadata),
    }
    return render(request, "app/media_details.html", context)


@never_cache
@require_GET
def anime_next_episode(request, media_id, title):
    """Redirect a flat MAL anime to its next unwatched mapped episode page.

    Home cards can't resolve the MAL→provider mapping per card at render time,
    so this resolves it once at click time and falls back to the anime detail
    page when no mapping (or no next episode) exists.
    """
    detail_url = reverse(
        "media_details",
        kwargs={
            "source": Sources.MAL.value,
            "media_type": MediaTypes.ANIME.value,
            "media_id": media_id,
            "title": title,
        },
    )
    if not request.user.is_authenticated:
        return redirect(detail_url)

    anime = Anime.objects.filter(
        user=request.user,
        item__media_id=media_id,
        item__source=Sources.MAL.value,
        item__media_type=MediaTypes.ANIME.value,
    ).first()
    progress = int(anime.progress or 0) if anime else 0

    detail_item = Item.objects.filter(
        media_id=media_id,
        source=Sources.MAL.value,
        media_type=MediaTypes.ANIME.value,
    ).first()

    try:
        base_metadata = services.get_media_metadata(
            MediaTypes.ANIME.value,
            media_id,
            Sources.MAL.value,
        )
    except Exception:
        return redirect(detail_url)

    try:
        preview_episodes = (
            _build_flat_anime_episode_preview(
                request,
                detail_item=detail_item,
                media_id=media_id,
                base_metadata=base_metadata,
            )
            or []
        )
    except Exception:
        logger.warning(
            "Failed to resolve next-episode mapping for MAL anime %s",
            media_id,
            exc_info=True,
        )
        preview_episodes = []

    next_ep = next(
        (
            ep
            for ep in preview_episodes
            if ep.get("display_episode_number") == progress + 1
        ),
        None,
    )
    if not next_ep:
        return redirect(detail_url)

    return redirect(
        reverse(
            "anime_episode_details",
            kwargs={
                "source": next_ep["source"],
                "media_id": next_ep["media_id"],
                "title": title,
                "season_number": next_ep["season_number"],
                "episode_number": next_ep["episode_number"],
            },
        ),
    )


@require_POST
def music_bulk_save(request):
    """Dispatch a bulk music play range as a background task and return immediately."""
    context_kind = (request.POST.get("context_kind") or "").strip()
    context_id = request.POST.get("context_id")
    discover_tab_cache.mark_active_from_request(
        request,
        fallback_media_type=MediaTypes.MUSIC.value,
    )

    if context_kind not in {"artist", "album"}:
        return HttpResponseBadRequest("Invalid music bulk tracking context.")

    start_date_str = (request.POST.get("start_date") or "").strip()
    end_date_str = (request.POST.get("end_date") or "").strip()

    if not start_date_str or not end_date_str:
        if request.headers.get("HX-Request"):
            response = HttpResponse(status=422)
            response["HX-Trigger"] = json.dumps(
                {
                    "showToast": {
                        "message": gettext("Start and end dates are required."),
                        "type": "error",
                    },
                }
            )
            return response
        messages.error(request, gettext("Start and end dates are required."))
        return redirect(helpers.safe_return_url(request, request.POST.get("return_url")))

    try:
        first_season_number = int(request.POST["first_season_number"])
        first_episode_number = int(request.POST["first_episode_number"])
        last_season_number = int(request.POST["last_season_number"])
        last_episode_number = int(request.POST["last_episode_number"])
    except (KeyError, ValueError):
        if request.headers.get("HX-Request"):
            response = HttpResponse(status=422)
            response["HX-Trigger"] = json.dumps(
                {
                    "showToast": {
                        "message": gettext("Invalid track range."),
                        "type": "error",
                    },
                }
            )
            return response
        messages.error(request, gettext("Invalid track range."))
        return redirect(helpers.safe_return_url(request, request.POST.get("return_url")))

    track_count = max(int(request.POST.get("episode_count") or 0), 0)
    write_mode = request.POST.get("write_mode", "add")
    distribution_mode = request.POST.get("distribution_mode", "even")

    from app.tasks import bulk_music_plays_task

    task = bulk_music_plays_task.apply_async(
        kwargs={
            "user_id": request.user.id,
            "context_kind": context_kind,
            "context_id": int(context_id),
            "first_season_number": first_season_number,
            "first_episode_number": first_episode_number,
            "last_season_number": last_season_number,
            "last_episode_number": last_episode_number,
            "write_mode": write_mode,
            "distribution_mode": distribution_mode,
            "start_date_str": start_date_str,
            "end_date_str": end_date_str,
        },
        priority=settings.CELERY_TASK_PRIORITY_INTERACTIVE,
    )
    logger.info(
        "bulk_music_plays_task_dispatched task_id=%s user_id=%d context_kind=%s context_id=%s",
        task.id,
        request.user.id,
        context_kind,
        context_id,
    )

    if request.headers.get("HX-Request"):
        plural = "s" if track_count != 1 else ""
        response = HttpResponse(status=204)
        response["HX-Trigger"] = json.dumps(
            {
                "closeModal": {},
                "showToast": {
                    "message": f"Adding plays to {track_count} track{plural}.",
                    "type": "info",
                },
            }
        )
        return response

    messages.info(
        request,
        gettext("Adding plays to %(value_1)s tracks.") % {"value_1": track_count},
    )
    return redirect(helpers.safe_return_url(request, request.POST.get("return_url")))


def _create_manual_podcast_show(request, form):
    """Create a manual podcast as a show plus the user's show tracker.

    Podcasts are tracked at the show level (PodcastShow/PodcastShowTracker), so
    a custom entry has to create those instead of the legacy per-episode Item
    and Podcast rows the generic manual path would otherwise produce.
    """
    updated_request = request.POST.copy()
    updated_request["show_id"] = "0"
    tracker_form = PodcastShowTrackerForm(updated_request, user=request.user)

    if not tracker_form.is_valid():
        logger.error(tracker_form.errors.as_json())
        helpers.form_error_messages(tracker_form, request)
        return redirect("create_entry")

    item = form.save()
    show = PodcastShow.objects.create(
        created_by=request.user,
        podcast_uuid=item.media_id,
        source=Sources.MANUAL.value,
        title=item.title,
        image=item.image or "",
        description=item.synopsis or "",
        rss_feed_url=form.cleaned_data.get("rss_feed_url") or "",
    )

    tracker = tracker_form.save(commit=False)
    tracker.user = request.user
    tracker.show = show
    tracker.save()

    if show.rss_feed_url:
        try:
            from app.tasks_podcast import refresh_podcast_show_from_rss_task

            refresh_podcast_show_from_rss_task.delay(show.id)
        except Exception:
            logger.exception("Could not queue the RSS import for %s", show.title)

    msg = gettext("%(value_1)s added successfully.") % {"value_1": item}
    messages.success(request, msg)
    logger.info(msg)

    return redirect("create_entry")


def _create_manual_music(request, form):
    """Create a music track with its manual Artist, optional Album and Track."""
    item = form.save(commit=False)
    updated_request = request.POST.copy()
    updated_request.update({"source": item.source, "media_id": item.media_id})
    if updated_request.get("progress") in (None, ""):
        updated_request["progress"] = "0"
    media_form = get_form_class(item.media_type)(updated_request, user=request.user)
    if not media_form.is_valid():
        logger.error(media_form.errors.as_json())
        helpers.form_error_messages(media_form, request)
        return redirect("create_entry")

    try:
        item, _music = manual_music.save_manual_music(
            user=request.user,
            item_form=form,
            tracker_form=media_form,
            item=item,
        )
    except manual_music.ManualMusicError as error:
        logger.exception("Manual music validation failed")
        for field, messages_for_field in error.errors.items():
            for message in messages_for_field:
                messages.error(request, f"{field}: {message}")
        return redirect("create_entry")
    except IntegrityError:
        logger.exception("Manual music could not be created")
        messages.error(
            request,
            gettext("This music entry already exists in the database."),
        )
        return redirect("create_entry")

    msg = gettext("%(value_1)s added successfully.") % {"value_1": item}
    messages.success(request, msg)
    logger.info(msg)
    return redirect("create_entry")


@require_http_methods(["GET", "POST"])
def create_entry(request):
    """Return the form for manually adding media items."""
    if request.method == "GET":
        return render(
            request,
            "app/create_entry.html",
            {
                "manual_entry_props": {
                    "csrfToken": get_token(request),
                    "loading": gettext("Loading..."),
                    "retry": gettext("Try again"),
                },
            },
        )

    # Process the form submission
    form = ManualItemForm(request.POST, user=request.user)
    if not form.is_valid():
        # Handle form validation errors
        logger.error(form.errors.as_json())
        helpers.form_error_messages(form, request)
        return redirect("create_entry")

    if form.cleaned_data["media_type"] == MediaTypes.PODCAST.value:
        return _create_manual_podcast_show(request, form)

    if form.cleaned_data["media_type"] == MediaTypes.MUSIC.value:
        return _create_manual_music(request, form)

    # Try to save the item
    try:
        item = form.save()
    except IntegrityError:
        # Handle duplicate item
        media_name = form.cleaned_data["title"]
        if form.cleaned_data.get("season_number"):
            media_name += f" - Season {form.cleaned_data['season_number']}"
        if form.cleaned_data.get("episode_number"):
            media_name += f" - Episode {form.cleaned_data['episode_number']}"

        logger.exception("%s already exists in the database.", media_name)
        messages.error(
            request,
            gettext("%(value_1)s already exists in the database.")
            % {"value_1": media_name},
        )
        return redirect("create_entry")

    # Prepare and validate the media form
    updated_request = request.POST.copy()
    updated_request.update({"source": item.source, "media_id": item.media_id})
    media_form = get_form_class(item.media_type)(updated_request, user=request.user)

    if not media_form.is_valid():
        # Handle media form validation errors
        logger.error(media_form.errors.as_json())
        helpers.form_error_messages(media_form, request)

        # Delete the item since the media creation failed
        item.delete()
        logger.info("%s was deleted due to media form validation failure", item)
        return redirect("create_entry")

    # Save the media instance
    media_form.instance.user = request.user
    media_form.instance.item = item

    # Handle relationships based on media type
    if item.media_type == MediaTypes.SEASON.value:
        media_form.instance.related_tv = form.cleaned_data["parent_tv"]
    elif item.media_type == MediaTypes.EPISODE.value:
        media_form.instance.related_season = form.cleaned_data["parent_season"]

    media_form.save()

    # Success message
    msg = gettext("%(value_1)s added successfully.") % {"value_1": item}
    messages.success(request, msg)
    logger.info(msg)

    return redirect("create_entry")


@require_GET
def _parent_picker_payload(request, query, rows):
    """Return JSON rows for the shared parent picker."""
    if request.GET.get("format") != "json":
        return None
    return JsonResponse({"query": query, "results": rows})


def search_parent_tv(request):
    """Return the search results for parent TV shows."""
    query = request.GET.get("q", "").strip()

    if len(query) <= 1:
        payload = _parent_picker_payload(request, query, [])
        if payload is not None:
            return payload
        return render(request, "app/components/search_parent_tv.html")

    logger.debug(
        "%s - Searching for TV shows with query: %s",
        request.user.username,
        query,
    )

    parent_tvs = TV.objects.filter(
        user=request.user,
        item__source=Sources.MANUAL.value,
        item__media_type=MediaTypes.TV.value,
        item__title__folded__contains=query,
    )[:5]

    payload = _parent_picker_payload(
        request,
        query,
        [
            {
                "id": parent_tv.id,
                "title": parent_tv.item.title,
                "label": parent_tv.item.title,
            }
            for parent_tv in parent_tvs
        ],
    )
    if payload is not None:
        return payload

    return render(
        request,
        "app/components/search_parent_tv.html",
        {"results": parent_tvs, "query": query},
    )


@require_GET
def search_parent_season(request):
    """Return the search results for parent seasons."""
    query = request.GET.get("q", "").strip()

    if len(query) <= 1:
        payload = _parent_picker_payload(request, query, [])
        if payload is not None:
            return payload
        return render(request, "app/components/search_parent_tv.html")

    logger.debug(
        "%s - Searching for seasons with query: %s",
        request.user.username,
        query,
    )

    parent_seasons = Season.objects.filter(
        user=request.user,
        item__source=Sources.MANUAL.value,
        item__media_type=MediaTypes.SEASON.value,
        item__title__folded__contains=query,
    )[:5]

    payload = _parent_picker_payload(
        request,
        query,
        [
            {
                "id": season.id,
                "title": gettext("%(title)s - Season %(number)s")
                % {"title": season.item.title, "number": season.item.season_number},
                "label": gettext("Season %(number)s of %(title)s")
                % {"title": season.item.title, "number": season.item.season_number},
            }
            for season in parent_seasons
        ],
    )
    if payload is not None:
        return payload

    return render(
        request,
        "app/components/search_parent_season.html",
        {"results": parent_seasons, "query": query},
    )


def _track_modal_url(source, media_type, media_id, season_number):
    """Return the track modal URL for these identifiers, or "" when unroutable."""
    kwargs = {
        "source": source,
        "media_type": media_type,
        "media_id": media_id,
    }
    if season_number is not None:
        kwargs["season_number"] = season_number
    try:
        return reverse("track_modal", kwargs=kwargs)
    except NoReverseMatch:
        return ""


@require_GET
def history_modal(
    request,
    source,
    media_type,
    media_id,
    season_number=None,
    episode_number=None,
):
    """Return the history page for a media item."""
    instance_id = request.GET.get("instance_id")
    user_medias = None
    if instance_id:
        with contextlib.suppress(ObjectDoesNotExist, ValueError, TypeError):
            user_medias = [
                BasicMedia.objects.get_media(request.user, media_type, instance_id)
            ]
    if user_medias is None:
        user_medias = BasicMedia.objects.filter_media(
            request.user,
            media_id,
            media_type,
            source,
            season_number=season_number,
            episode_number=episode_number,
        )
        if media_type == MediaTypes.EPISODE.value:
            from app.services.identity_watches import episode_plays

            anchors = list(
                Item.objects.filter(
                    media_type=media_type,
                    source=source,
                    media_id=media_id,
                    season_number=season_number,
                    episode_number=episode_number,
                )
                .select_related("floppy_identity")
                .order_by("pk")[:2]
            )
            if len(anchors) == 1:
                identity = getattr(anchors[0], "floppy_identity", None)
                if identity is not None:
                    user_medias = episode_plays(identity, request.user)

    if hasattr(user_medias, "order_by"):
        # Number instances in the order they were added: date order puts an
        # entry without an end date first or last depending on the database.
        user_medias = user_medias.order_by("created_at", "pk")
    try:
        total_medias = user_medias.count()
    except TypeError:
        total_medias = len(user_medias)
    timeline_entries = []
    for media_entry_number, media in enumerate(user_medias, start=1):
        if media_type == MediaTypes.PODCAST.value:
            # A podcast's timeline is its plays, one entry per listen.
            timeline_entries.extend(
                history_processor.process_podcast_plays(
                    media.plays.order_by("-end_date", "-id"),
                    media_entry_number,
                    request.user,
                ),
            )
            continue
        history = media.history.all()
        timeline_entries.extend(
            history_processor.process_history_entries(
                history,
                media_type,
                media_entry_number,
                request.user,
            ),
        )
    return render(
        request,
        "app/components/fill_history.html",
        {
            "user": request.user,
            "media_type": media_type,
            "timeline": timeline_entries,
            "total_medias": total_medias,
            "return_url": request.GET.get("return_url", ""),
            # Lets each entry reopen the play it describes, which is the only
            # way to edit an earlier watch while a rewatch pass hides it from
            # the season page.
            "edit_modal_url": _track_modal_url(
                source,
                media_type,
                media_id,
                season_number,
            ),
            "episode_number": episode_number,
        },
    )


@require_GET
def cache_status(request):
    """Return cache status metadata for history, statistics, or discover cache.

    Query params:
        cache_type: 'history', 'statistics', or 'discover'
        range_name: Required for statistics, ignored for history
        logging_style: Optional for history, defaults to 'repeats'

    Returns JSON with:
        exists: bool - Whether cache exists
        built_at: str - ISO format timestamp when cache was built (or None)
        is_stale: bool - Whether cache is considered stale
        is_refreshing: bool - Whether a refresh is currently in progress
        recently_built: bool - Whether cache was built in the last 30 seconds
    """
    cache_type = request.GET.get("cache_type")
    if cache_type not in ("history", "statistics", "discover"):
        return JsonResponse(
            {
                "error": "Invalid cache_type. Must be 'history', 'statistics', or 'discover'"
            },
            status=400,
        )

    if cache_type == "history":
        logging_style = request.GET.get("logging_style")
        if logging_style not in ("sessions", "repeats"):
            logging_style = "repeats"
        cache_entry = cache.get(
            history_cache._cache_key(request.user.id, logging_style)
        )
        refresh_lock_key = history_cache._refresh_lock_key(
            request.user.id, logging_style
        )
        refresh_lock = history_cache._clean_refresh_lock(refresh_lock_key)
        lock_has_day_keys = isinstance(refresh_lock, dict) and bool(
            refresh_lock.get("day_keys")
        )

        # Also check dedupe_key if lock has day_keys (for page_days refreshes)
        dedupe_key = None
        if lock_has_day_keys and isinstance(refresh_lock, dict):
            dedupe_key = refresh_lock.get("dedupe_key")
            if dedupe_key and dedupe_key != refresh_lock_key:
                # Check if dedupe lock is stale
                dedupe_lock = history_cache._clean_refresh_lock(dedupe_key)
                if dedupe_lock is None:
                    # Dedupe lock is stale/missing, clear main lock too
                    cache.delete(refresh_lock_key)
                    refresh_lock = None
                    lock_has_day_keys = False

        # Debug logging to help diagnose lock issues
        logger.debug(
            "Cache status check for user %s, logging_style %s: lock_key=%s, lock_exists=%s",
            request.user.id,
            logging_style,
            refresh_lock_key,
            refresh_lock is not None,
        )

        if cache_entry:
            built_at = cache_entry.get("built_at")
            is_stale = False
            recently_built = False
            if built_at:
                age = timezone.now() - built_at
                is_stale = age > history_cache.HISTORY_STALE_AFTER
                # Consider cache "recently built" if it was built in the last 60 seconds
                # This helps catch refreshes that completed just before or during page load
                recently_built = age < timedelta(seconds=60)
                # If the cache was just rebuilt but the lock is still set, clear it
                # to avoid a stuck "refreshing" state on the frontend.
                if refresh_lock and recently_built and not lock_has_day_keys:
                    cache.delete(refresh_lock_key)
                    refresh_lock = None
                # If cache is fresh (not stale), ignore lingering locks for index rebuilds.
                # Page-day refresh locks should remain until the task completes.
                if not is_stale and refresh_lock and not lock_has_day_keys:
                    cache.delete(refresh_lock_key)
                    refresh_lock = None

            return JsonResponse(
                {
                    "exists": True,
                    "built_at": built_at.isoformat() if built_at else None,
                    "is_stale": is_stale,
                    "is_refreshing": refresh_lock is not None,
                    "recently_built": recently_built,
                }
            )
        return JsonResponse(
            {
                "exists": False,
                "built_at": None,
                "is_stale": False,
                "is_refreshing": refresh_lock is not None,
                "recently_built": False,
            }
        )

    if cache_type == "statistics":
        range_name = request.GET.get("range_name")
        if not range_name:
            return JsonResponse(
                {"error": "range_name is required for statistics cache"}, status=400
            )

        if range_name not in statistics_cache.PREDEFINED_RANGES:
            return JsonResponse(
                {
                    "exists": False,
                    "built_at": None,
                    "is_stale": False,
                    "is_refreshing": False,
                    "recently_built": False,
                    "any_range_refreshing": False,
                }
            )

        # Reports the published snapshot and never touches a running sync. A
        # stale snapshot only makes sure a sync is queued; the page itself
        # polls this only after a manual Refresh or for a never-built range.
        from app import statistics_sync

        entry = statistics_sync.load_snapshot_meta(request.user.id, range_name)
        is_stale = statistics_sync.entry_is_stale(entry, user_id=request.user.id)
        if is_stale:
            statistics_sync.ensure_sync(request.user.id, urgent=entry is None)
        sync_running = statistics_sync.sync_is_running(request.user.id)
        built_at = entry.get("built_at") if entry else None
        recently_built = bool(
            built_at and timezone.now() - built_at < timedelta(seconds=60)
        )
        return JsonResponse(
            {
                "exists": entry is not None,
                "built_at": built_at.isoformat() if built_at else None,
                "is_stale": bool(entry) and is_stale,
                "is_refreshing": is_stale,
                "recently_built": recently_built,
                "any_range_refreshing": sync_running,
                "background_refreshing": statistics_sync.background_refreshing(request.user.id),
                "refresh_scheduled": False,
            }
        )

    media_type = _resolve_discover_media_type_for_user(
        request.user,
        request.GET.get("media_type"),
    )
    show_more = request.GET.get("show_more") in {"1", "true", "True"}
    return JsonResponse(
        discover_tab_cache.get_tab_status(
            request.user.id,
            media_type,
            show_more=show_more,
        ),
    )


@require_GET
def date_range_script(request):
    """Serve the statistics date-range picker script."""
    script_path = Path(settings.STATICFILES_DIRS[0]) / "js" / "date-range.js"
    with script_path.open(encoding="utf-8") as script_file:
        return HttpResponse(
            script_file.read(),
            content_type="application/javascript",
        )


@login_not_required
@require_GET
def web_manifest(request):
    """Serve the installed app's addresses under its deployment prefix."""
    manifest_path = Path(settings.STATICFILES_DIRS[0]) / "favicon" / "site.webmanifest"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    prefix = reverse("home").rstrip("/")

    def prefix_addresses(value):
        if isinstance(value, list):
            return [prefix_addresses(item) for item in value]
        if isinstance(value, dict):
            return {
                key: (
                    prefix + item
                    if key in {"id", "start_url", "scope", "url", "src"}
                    and isinstance(item, str)
                    and item.startswith("/")
                    and not item.startswith("//")
                    else prefix_addresses(item)
                )
                for key, item in value.items()
            }
        return value

    return JsonResponse(prefix_addresses(manifest), content_type="application/manifest+json")


@login_not_required
@require_GET
def service_worker(request):
    """Serve the service worker file from static files."""
    sw_path = Path(settings.STATICFILES_DIRS[0]) / "js" / "serviceworker.js"
    with sw_path.open(encoding="utf-8") as sw_file:
        response = HttpResponse(sw_file.read(), content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


__all__ = [
    "DETAIL_EPISODES_PER_PAGE",
    "DETAIL_SECONDARY_FRAGMENT",
    "DISCOVER_ALLOWED_MEDIA_TYPES",
    "DISCOVER_FAST_LOCAL_PLANNING_MEDIA_TYPES",
    "DISCOVER_HIDDEN_SECTION",
    "LOCAL_ONLY_MISSING_SEASON_BANNER",
    "MEDIA_LIST_NO_STATUS",
    "MEDIA_LIST_NO_STATUS_LABEL",
    "MEDIA_RATING_CHOICES",
    "RECENTLY_NOT_RATED_DAYS",
    "RECENTLY_NOT_RATED_KEY",
    "RECENTLY_NOT_RATED_LABEL",
    "ROUND_DOWN",
    "STATISTICS_CARD_LAST_YEAR_LABELS",
    "STATISTICS_COMPARE_LABELS",
    "STATISTICS_COMPARE_LAST_YEAR",
    "STATISTICS_COMPARE_NONE",
    "STATISTICS_COMPARE_PREVIOUS_PERIOD",
    "UTC",
    "_STATISTICS_HOURS_DISPLAY_RE",
    "Album",
    "Artist",
    "Book",
    "BulkEpisodeTrackForm",
    "CollectionEntry",
    "CollectionEntryForm",
    "CollectionSourceState",
    "Comic",
    "Counter",
    "CreditRoleType",
    "CustomList",
    "Decimal",
    "DiscoverFeedback",
    "DiscoverFeedbackType",
    "EmptyPage",
    "Episode",
    "EpisodeForm",
    "ExtractDay",
    "ExtractMonth",
    "F",
    "Game",
    "HomeSortChoices",
    "InvalidOperation",
    "ItemPersonCredit",
    "ItemTag",
    "Manga",
    "Max",
    "MediaListEntry",
    "MediaSortChoices",
    "MediaStatusChoices",
    "MetadataProviderPreference",
    "Min",
    "Movie",
    "Music",
    "Paginator",
    "Person",
    "PodcastShow",
    "ProviderMetadataStatus",
    "Status",
    "Studio",
    "Tag",
    "TopTalentSortChoices",
    "Track",
    "TruncDate",
    "_DummyPodcastWrapper",
    "_adjust_month_delta",
    "_annotate_home_card_images",
    "_apply_cached_hltb_link",
    "_apply_discover_response_headers",
    "_build_anniversary_history_days",
    "_build_collection_episode_audit_entries",
    "_build_collection_season_audit_entries",
    "_build_detail_activity_state",
    "_build_detail_activity_subtitle",
    "_build_detail_link_entry",
    "_build_game_length_card",
    "_build_game_lengths_context",
    "_build_hours_per_media_type_comparison",
    "_build_imdb_rating_context",
    "_build_local_tv_with_seasons_metadata",
    "_build_mal_rating_context",
    "_build_missing_season_metadata",
    "_build_music_album_activity_subtitle",
    "_build_music_artist_activity_subtitle",
    "_build_music_detail_secondary_actions",
    "_build_release_history_days",
    "_build_track_modal_discover_tab_context",
    "_build_trakt_popularity_context",
    "_bulk_episode_presentation",
    "_cached_history_entry_matches_filters",
    "_can_use_cached_month_history",
    "_coerce_discover_debug",
    "_coerce_discover_media_type",
    "_collect_music_history_day_keys_for_album_ids",
    "_collect_music_history_day_keys_for_artist",
    "_collect_reading_activity_day_keys",
    "_collection_quality_labels_by_item_id",
    "_collection_redirect",
    "_collection_source_labels_by_item_id",
    "_dates_close",
    "_detail_episode_number_for_pagination",
    "_detail_episode_page_label",
    "_detail_request_url",
    "_discover_candidate_seed",
    "_discover_hidden_entries",
    "_discover_media_options",
    "_discover_model_for_media_type",
    "_discover_planning_instance",
    "_discover_response_rows",
    "_discover_rows_context",
    "_episode_collection_entries",
    "_filter_cached_history_days",
    "_filter_history_by_enabled_media_types",
    "_format_collection_progress",
    "_format_collection_progress_value",
    "_format_detail_activity_duration",
    "_format_game_length_minutes",
    "_format_game_length_seconds",
    "_format_statistics_percent_change",
    "_format_statistics_range_label",
    "_format_statistics_total_for_media_type",
    "_get_game_lengths_refresh_lock",
    "_get_local_show_item",
    "_get_or_create_discover_item",
    "_get_predefined_range_date_strings",
    "_get_statistics_card_comparison_suffix",
    "_get_statistics_card_range_label",
    "_get_statistics_card_tooltip_labels",
    "_get_statistics_minutes_by_type",
    "_get_tv_runtime_display_fallback",
    "_identify_predefined_range",
    "_item_has_collection_source_state",
    "_mark_discover_stale_without_refresh",
    "_mark_grouped_anime_route",
    "_most_common_quality_label",
    "_music_activity_date_range",
    "_music_album_detail_url",
    "_music_artist_detail_url",
    "_music_bulk_redirect_url",
    "_music_track_detail_url",
    "_normalize_detail_link_brand_key",
    "_normalize_statistics_compare_mode",
    "_paginate_detail_episodes",
    "_parse_detail_tag_preview_genres",
    "_parse_statistics_total_display_to_minutes",
    "_queue_game_lengths_refresh",
    "_render_discover_row_fragment",
    "_render_discover_rows_fragment",
    "_render_music_album_details",
    "_render_music_artist_details",
    "_render_music_track_details",
    "_render_music_tracker_modal",
    "_render_podcast_show_track_modal",
    "_render_standard_track_modal",
    "_render_tag_modal_response",
    "_resolve_current_display_metadata_payload",
    "_resolve_detail_tag_genres",
    "_resolve_statistics_comparison_range",
    "_resolve_statistics_range_inputs",
    "_save_provider_metadata_status",
    "_should_queue_game_lengths_refresh",
    "_sort_tv_media_by_time_left",
    "_statistics_day_boundary",
    "_track_modal_release_date_shortcut",
    "_track_modal_release_runtime_minutes",
    "_tracked_media_entries",
    "_user_tags_for_item",
    "activity_sessions_modal",
    "album_delete",
    "album_detail",
    "album_save",
    "album_track_modal",
    "anime_mapping",
    "anime_migration",
    "app_tags",
    "artist_delete",
    "artist_detail",
    "artist_discography_more",
    "artist_save",
    "artist_track_modal",
    "bulk_collection_quick_add",
    "bulk_delete",
    "bulk_episode_tracking",
    "bulk_music_tracking",
    "bulk_show_plays_start",
    "bulk_show_plays_status",
    "bulk_status_update",
    "calendar",
    "collection_add",
    "collection_fields_save",
    "collection_list",
    "collection_modal",
    "collection_quick_add",
    "collection_remove",
    "collection_remove_season",
    "collection_status_api",
    "collection_update",
    "collection_update_season",
    "comicvine",
    "config",
    "create_album_from_search",
    "create_artist_from_search",
    "credits",
    "custom_metadata",
    "dataclass",
    "date",
    "datetime",
    "defaultdict",
    "delete_all_album_plays_view",
    "delete_all_artist_plays_view",
    "detail_score_poll",
    "discover",
    "discover_action",
    "discover_page",
    "discover_rows",
    "discover_toggle_hidden",
    "ensure_item_metadata",
    "ensure_item_metadata_from_discover_seed",
    "episode_bulk_save",
    "episode_drop",
    "episode_history_poll",
    "episode_save",
    "exception_summary",
    "favorite_toggle",
    "formats",
    "game_length_services",
    "get_object_or_404",
    "hardcover",
    "history",
    "history_day_fragment",
    "history_genres",
    "igdb",
    "list_hardcover_editions",
    "list_music_releases",
    "login_not_required",
    "mangaupdates",
    "manual",
    "math",
    "media_delete",
    "media_details",
    "media_list",
    "media_rewatch",
    "media_save",
    "media_search",
    "metadata_resolution",
    "metadata_utils",
    "migrate_grouped_anime",
    "move_library_item",
    "music_album_details",
    "music_album_track_rows",
    "music_artist_details",
    "music_repair_status",
    "music_track_details",
    "music_track_details_no_album",
    "music_track_notes",
    "music_track_play",
    "openlibrary",
    "parse_date",
    "person_credit_facts",
    "person_detail",
    "podcast_episode_add",
    "podcast_episode_delete",
    "podcast_episode_edit",
    "podcast_episodes_api",
    "podcast_episodes_manage",
    "podcast_mark_all_played",
    "podcast_save",
    "podcast_show_delete",
    "podcast_show_detail",
    "podcast_show_save",
    "podcast_show_track_modal",
    "prefetch_artist_covers",
    "prefetch_artist_relation_images",
    "quote",
    "re",
    "refresh_discover",
    "refresh_statistics",
    "relativedelta",
    "remap_metadata_provider",
    "requests",
    "resolve_column_config",
    "resolve_columns",
    "resolve_default_column_config",
    "retry_startup_check",
    "run_retryable_db_operation",
    "safe_url",
    "sanitize_column_prefs",
    "search_library_move_candidates",
    "search_remap_candidates",
    "search_results_json",
    "search_suggestions",
    "season_details",
    "select_featured_person",
    "set_hardcover_edition",
    "set_music_release",
    "slugify",
    "song_save",
    "static",
    "statistics",
    "statistics_detail",
    "statistics_export_view",
    "statistics_talent_fragment",
    "stats",
    "studio_detail",
    "suppress_media_cache_change_signals",
    "switch_tv_provider",
    "sync_album_metadata_view",
    "sync_artist_discography_view",
    "sync_metadata",
    "sync_services",
    "tag_bulk_toggle",
    "tag_create",
    "tag_delete",
    "tag_index",
    "tag_item_toggle",
    "tag_people",
    "tags_modal",
    "time",
    "toggle_pinned_provider",
    "track_detail",
    "track_modal",
    "trakt_popularity_service",
    "update_album_score",
    "update_artist_score",
    "update_episode_score",
    "update_item_image",
    "update_manual_item_metadata",
    "update_media_score",
    "update_metadata_language_preference",
    "update_metadata_provider_preference",
    "update_podcast_show_score",
    "update_statistics_compare_mode",
    "update_statistics_media_types",
    "update_statistics_preferences",
    "update_table_columns",
    "update_top_talent_sort",
    "update_track_score",
    "url_has_allowed_host_and_scheme",
    "urlencode",
    "urlparse",
    "uuid4",
]
