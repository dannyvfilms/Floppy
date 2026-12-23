import logging
from collections import defaultdict

import requests
from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Max, Min, Q
from django.db.utils import OperationalError
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from app import (
    custom_metadata,
    helpers,
    history_cache,
    image_cache,
    local_covers,
    metadata_utils,
)
from app.cover_views import user_has_item
from app.db_retry import (
    is_contention_error,
    is_retryable_error,
    run_retryable_db_operation,
)
from app.log_safety import exception_summary, safe_url
from app.models import (
    Anime,
    CollectionEntry,
    Episode,
    HardcoverEditionPreference,
    Item,
    MediaTypes,
    MetadataProviderPreference,
    Sources,
)
from app.providers import hardcover, services, tmdb
from app.services import (
    anime_migration,
    bulk_episode_tracking,
    library_migration,
    metadata_resolution,
)
from app.services.floppy_identity import PUBLIC_DETAIL_SOURCES, identity_for_item
from app.services.metadata_fallback import stored_detail_children
from app.services.metadata_observations import capture_provider_observations
from app.services.metadata_sync import (
    _save_provider_metadata_status as _save_provider_metadata_status,  # noqa: PLC0414 -- compatibility export for existing view callers
)
from app.services.metadata_sync import (
    catalog_sync_payload,
    enrich_synced_item,
    refresh_series_episode_titles,
    refresh_synced_episodes,
    season_sync_episode_items,
    sync_podcast_show_from_rss,
)
from app.templatetags.app_tags import media_url
from integrations import anime_mapping

logger = logging.getLogger(__name__)

# Sentinel value on Item.runtime_minutes meaning "aired but runtime unknown"
# (see app.models.episode_runtimes.EXCLUDED_RUNTIME_SENTINELS).
RUNTIME_UNKNOWN_AIRED = 999998

# Air dates before this year are treated as placeholder/invalid data rather
# than real release dates.
MIN_PLAUSIBLE_AIR_YEAR = 1900

# Plex userRating can be reported on a 0-10 scale (Yamtrack's native scale)
# or, in some client integrations, a 0-100 scale that needs dividing by 10.
YAMTRACK_RATING_SCALE_MAX = 10
PLEX_RATING_SCALE_MAX = 100


def _lookup_item_for_metadata_route(media_type, source, media_id):
    """Resolve the tracked Item backing a metadata-provider route."""
    tracking_media_type = metadata_resolution.get_tracking_media_type(
        media_type,
        source=source,
    )
    lookup = {
        "media_id": media_id,
        "source": source,
        "media_type": tracking_media_type,
    }
    if metadata_resolution.is_grouped_anime_route(media_type, source=source):
        lookup["library_media_type"] = MediaTypes.ANIME.value
    return get_object_or_404(Item, **lookup)


@login_required
@require_POST
def update_metadata_provider_preference(request, source, media_type, media_id):
    """Persist a per-item metadata display-provider override."""
    provider = (request.POST.get("provider") or "").strip()
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))

    item = _lookup_item_for_metadata_route(media_type, source, media_id)
    allowed_providers = {
        choice.value
        for choice in metadata_resolution.available_metadata_provider_options(
            media_type,
            identity_provider=item.source,
        )
    }
    if provider not in allowed_providers:
        messages.error(
            request, gettext("That metadata provider is not available for this title.")
        )
    else:
        custom_metadata.set_provider_preference(request.user, item, media_type, provider)
        messages.success(request, gettext("Metadata provider updated."))

    if return_url and url_has_allowed_host_and_scheme(
        return_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(return_url)

    return redirect(
        "media_details",
        source=source,
        media_type=media_type,
        media_id=media_id,
        title=title if (title := item.get_display_title(request.user)) else "item",
    )


@login_required
@require_POST
def update_metadata_language_preference(request, source, media_type, media_id):
    """Persist a per-item metadata display-language override."""
    language = (request.POST.get("language") or "").strip()
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))

    item = _lookup_item_for_metadata_route(media_type, source, media_id)
    try:
        language_choices = tmdb.metadata_languages()
    except Exception as exc:  # pragma: no cover - defensive provider fallback
        logger.warning("Could not load TMDB metadata languages: %s", exc)
        language_choices = [("", f"Server Default ({settings.TMDB_LANG})")]
    valid_codes = {choice[0] for choice in language_choices}
    if language and language not in valid_codes:
        messages.error(request, gettext("That metadata language is not available."))
    else:
        preference, _ = MetadataProviderPreference.objects.get_or_create(
            user=request.user,
            item=item,
        )
        if preference.language != language:
            from app.tasks_metadata_language import reset_metadata_language_repair

            preference.language = language
            preference.save(update_fields=["language"])
            reset_metadata_language_repair(request.user.pk)
        messages.success(request, gettext("Metadata language updated."))

    if return_url and url_has_allowed_host_and_scheme(
        return_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(return_url)

    return redirect(
        "media_details",
        source=source,
        media_type=media_type,
        media_id=media_id,
        title=title if (title := item.get_display_title(request.user)) else "item",
    )


@login_required
@require_GET
def search_remap_candidates(request, source, media_type, media_id):
    """Search a target provider for a manual remap candidate."""
    item = _lookup_item_for_metadata_route(media_type, source, media_id)
    provider = (request.GET.get("provider") or "").strip()
    query = (request.GET.get("q") or "").strip()

    allowed_providers = {
        choice.value
        for choice in metadata_resolution.available_metadata_provider_options(
            media_type,
            identity_provider=item.source,
        )
    }
    results = []
    if provider in allowed_providers and provider != item.source and query:
        response = services.search(
            media_type,
            query,
            page=1,
            source=provider,
            user=request.user,
        )
        results = (response or {}).get("results") or []

    return_url = helpers.normalize_navigation_url(request.GET.get("return_url"))
    provider_label = (
        metadata_resolution.metadata_provider_label(provider) if provider else ""
    )
    return render(
        request,
        "app/components/remap_search_results.html",
        {
            "results": results,
            "provider": provider,
            "source": source,
            "media_type": media_type,
            "media_id": media_id,
            "return_url": return_url,
            "remap_results_props": {
                "labels": {
                    "useMatch": gettext("Use this match"),
                    "noMatches": gettext("No matches found. Try a different search."),
                },
                "model": {
                    "variant": "remap",
                    "provider": provider,
                    "providerLabel": provider_label,
                    "query": query,
                    "results": [
                        {
                            "id": str(result.get("media_id", "")),
                            "title": str(result.get("title", "")),
                            "image": image_cache.rewrite_image_url(
                                result.get("image") or "",
                            ),
                            "meta": provider_label,
                        }
                        for result in results
                    ],
                    "returnUrl": return_url,
                },
                "csrf": get_token(request),
                "actions": {
                    "choose": reverse(
                        "remap_metadata_provider",
                        kwargs={
                            "source": source,
                            "media_type": media_type,
                            "media_id": media_id,
                        },
                    ),
                },
            },
        },
    )


def _library_move_results_props(
    request, item, results=None, query="", error="", move_context=None, return_url="",
):
    """Localized props for the shared library-move result choices."""
    move_context = move_context or {}
    labels = {
        "moveIntro": gettext(
            "Confirm the exact title before moving your tracking identity."
        ),
        "moveTo": gettext("Move"),
        "moving": gettext("Moving..."),
        "noMatches": gettext("No matching titles found."),
    }
    target_source = move_context.get("target_source", "")
    target_source_label = move_context.get("target_source_label", "")
    return {
        "labels": labels,
        "model": {
            "variant": "libraryMove",
            "query": query,
            "error": error,
            "results": [
                {
                    "id": str(result.get("media_id", "")),
                    "title": str(result.get("title", "")),
                    "image": image_cache.rewrite_image_url(result.get("image") or ""),
                    "meta": " · ".join(
                        part for part in (
                            target_source_label,
                            str(result.get("year") or ""),
                        ) if part
                    ),
                }
                for result in (results or [])
            ],
            "target": "#library-move-results",
            "targetSource": target_source,
            "targetMediaType": move_context.get("target_media_type", ""),
            "returnUrl": return_url,
        },
        "csrf": get_token(request),
        "actions": {"choose": reverse("move_library_item", kwargs={"item_id": item.id})},
    }


@login_required
@require_GET
def search_library_move_candidates(request, item_id):
    """Search the configured destination provider for a library move."""
    item = get_object_or_404(Item, id=item_id)
    move_context = library_migration.get_move_context(request.user, item)
    query = (request.GET.get("q") or "").strip()
    results = []
    if move_context and query:
        try:
            response = services.search(
                move_context["target_media_type"],
                query,
                page=1,
                source=move_context["target_source"],
                user=request.user,
                language=metadata_resolution.metadata_language_default(
                    request.user,
                    item,
                ),
            )
            results = (response or {}).get("results") or []
        except services.ProviderAPIError:
            logger.warning(
                "Destination library search failed for item %s",
                item_id,
                exc_info=True,
            )

    return_url = helpers.normalize_navigation_url(request.GET.get("return_url"))
    return render(
        request,
        "app/components/library_move_results.html",
        {
            "results": results,
            "item_id": item.id,
            "query": query,
            "return_url": return_url,
            **(move_context or {}),
            "library_move_results_props": _library_move_results_props(
                request, item, results=results, query=query,
                move_context=move_context, return_url=return_url,
            ),
        },
    )


@login_required
@require_POST
def move_library_item(request, item_id):
    """Move one owned TV/Anime show into an explicit destination identity."""
    item = get_object_or_404(Item, id=item_id)
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))
    target_media_type = request.POST.get("target_media_type")
    target_source = request.POST.get("target_source")
    target_media_id = request.POST.get("target_media_id")
    is_htmx = request.headers.get("HX-Request") == "true"
    try:
        target_item = run_retryable_db_operation(
            lambda: library_migration.migrate_library_item(
                request.user,
                item,
                target_media_type,
                target_source,
                target_media_id,
            ),
            operation_name="TV/Anime library migration",
        ).value
    except OperationalError as error:
        if not is_retryable_error(error):
            raise
        if is_htmx:
            return render(
                request,
                "app/components/library_move_results.html",
                {
                    "error": (
                        "The database is busy with another operation. "
                        "Nothing was changed; please try Move again."
                    ),
                    "library_move_results_props": _library_move_results_props(
                        request,
                        item,
                        error=(
                            "The database is busy with another operation. "
                            "Nothing was changed; please try Move again."
                        ),
                    ),
                },
            )
        raise
    except library_migration.LibraryMigrationError as error:
        if is_htmx:
            return render(
                request,
                "app/components/library_move_results.html",
                {
                    "error": str(error),
                    "library_move_results_props": _library_move_results_props(
                        request, item, error=str(error),
                    ),
                },
            )
        messages.error(request, str(error))
        if return_url and url_has_allowed_host_and_scheme(
            return_url,
            allowed_hosts=None,
        ):
            return redirect(return_url)
        return redirect(
            "media_details",
            source=item.source,
            media_type=library_migration.library_bucket(item),
            media_id=item.media_id,
            title=item.get_display_title(request.user) or "item",
        )

    messages.success(
        request,
        gettext("Moved tracking to %(value_1)s.")
        % {
            "value_1": target_item.get_display_title(request.user)
            or gettext("the selected title")
        },
    )
    destination_url = reverse(
        "media_details",
        kwargs={
            "source": target_item.source,
            "media_type": library_migration.library_bucket(target_item),
            "media_id": target_item.media_id,
            "title": target_item.get_display_title(request.user) or "item",
        },
    )
    if is_htmx:
        response = HttpResponse(status=204)
        response["HX-Redirect"] = destination_url
        return response
    return redirect(destination_url)


def _tv_provider_switch_props(request, item, source_label, switch=None, error=None, revision=""):
    """Localized props for the shared provider-move confirmation."""
    labels = {
        "moveTracking": gettext("Move tracking"),
        "confirmation": gettext("Confirm the move"),
        "matchedOn": gettext("Matched on"),
        "trackedSeasons": gettext("Tracked seasons"),
        "watchedEpisodes": gettext("Watched episodes"),
        "missing": gettext("Reason:"),
        "cancel": gettext("Cancel"),
        "back": gettext("Back"),
    }
    back_url = media_url(item)
    model = {
        "itemTitle": item.title,
        "error": error or "",
        "switchRevision": revision,
        "backUrl": back_url,
        "cancelUrl": back_url,
    }
    if switch is not None:
        model.update({
            "sourceLabel": source_label,
            "targetLabel": switch.target_label,
            "targetTitle": switch.target_title,
            "seasons": switch.seasons,
            "episodes": switch.episodes,
            "missing": switch.missing,
            "missingTitle": gettext("This show cannot be moved yet."),
            "moveLabel": gettext("Move to %(target)s") % {"target": switch.target_label},
            "copy": gettext(
                "This show is tracked on %(source)s. Moving it keeps your status, ratings, "
                "notes and every watched episode, and only changes which provider "
                "(%(target)s) supplies its seasons and episodes."
            ) % {"source": source_label, "target": switch.target_label},
        })
    return {
        "labels": labels,
        "model": model,
        "csrf": get_token(request),
        "actions": {"move": request.path},
    }


@login_required
@require_http_methods(["GET", "POST"])
def switch_tv_provider(request, item_id):
    """Preview, then apply, moving one tracked show between TMDB and TVDB."""
    item = get_object_or_404(Item.objects.select_related("floppy_identity"), id=item_id)
    try:
        switch = library_migration.preview_tv_provider_switch(request.user, item)
    except library_migration.LibraryMigrationError as error:
        return render(
            request,
            "app/tv_provider_switch.html",
            {
                "item": item,
                "error": str(error),
                "tv_provider_switch_props": _tv_provider_switch_props(
                    request, item, "", error=str(error),
                ),
            },
        )

    revision = ""
    if switch.plan is not None:
        revision = signing.Signer(salt="app.tv_provider_switch").signature(
            f"{request.user.pk}:{item.pk}:{switch.target_source}:"
            f"{switch.target_media_id}:{switch.decision.revision}"
        )
    submitted = request.method == "POST" and switch.plan is not None
    if submitted and not constant_time_compare(request.POST.get("switch_revision", ""), revision):
        messages.error(request, gettext("The match or your library changed. Review the move again."))
    elif submitted:
        try:
            target_item = run_retryable_db_operation(
                lambda: library_migration.switch_tv_provider(
                    request.user, item, prepared=switch,
                ),
                operation_name="TV provider switch",
            ).value
        except OperationalError as error:
            if not (is_contention_error(error) or is_retryable_error(error)):
                raise
            messages.error(
                request,
                gettext(
                    "The database is busy with another operation. "
                    "Nothing was changed; please try again."
                ),
            )
        except library_migration.LibraryMigrationError as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                gettext("Moved tracking to %(value_1)s.")
                % {"value_1": switch.target_label},
            )
            identity_for_item(target_item)
            return redirect(media_url(target_item))

    source_label = metadata_resolution.metadata_provider_label(item.source)
    return render(
        request,
        "app/tv_provider_switch.html",
        {
            "item": item,
            "switch": switch,
            "source_label": source_label,
            "tv_provider_switch_props": _tv_provider_switch_props(
                request, item, source_label, switch=switch, revision=revision,
            ),
        },
    )


@login_required
@require_POST
def remap_metadata_provider(request, source, media_type, media_id):
    """Persist a user-picked cross-provider ID mapping for an item."""
    item = _lookup_item_for_metadata_route(media_type, source, media_id)
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))
    provider = (request.POST.get("provider") or "").strip()
    provider_media_id = (request.POST.get("provider_media_id") or "").strip()

    allowed_providers = {
        choice.value
        for choice in metadata_resolution.available_metadata_provider_options(
            media_type,
            identity_provider=item.source,
        )
    }
    if (
        provider not in allowed_providers
        or provider == item.source
        or not provider_media_id
    ):
        messages.error(
            request, gettext("That remap target is not valid for this title.")
        )
    else:
        metadata_resolution.upsert_provider_links(
            item,
            {"media_id": provider_media_id},
            provider=provider,
            provider_media_type=metadata_resolution.provider_route_media_type(
                media_type,
                provider,
            ),
        )
        MetadataProviderPreference.objects.update_or_create(
            user=request.user,
            item=item,
            defaults={"provider": provider},
        )
        messages.success(request, gettext("Remapped to the selected match."))

    if return_url and url_has_allowed_host_and_scheme(
        return_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(return_url)

    return redirect(
        "media_details",
        source=source,
        media_type=media_type,
        media_id=media_id,
        title=title if (title := item.get_display_title(request.user)) else "item",
    )


@login_required
@require_GET
def list_hardcover_editions(request, media_id):
    """List Hardcover editions for a book, for the edition picker (#539)."""
    item = Item.objects.filter(
        media_id=media_id,
        source=Sources.HARDCOVER.value,
        media_type=MediaTypes.BOOK.value,
    ).first()
    query = (request.GET.get("q") or "").strip().lower()
    editions = hardcover.editions(media_id, user=request.user)
    if query:
        editions = [
            edition
            for edition in editions
            if query
            in " ".join(
                str(edition.get(field) or "")
                for field in ("title", "language", "format", "publisher")
            ).lower()
        ]
    if request.GET.get("format") == "json":
        return JsonResponse({
            "pickerType": "hardcover",
            "results": [
                {**edition, "image": image_cache.rewrite_image_url(edition.get("image"))}
                for edition in editions
            ],
        })
    return render(
        request,
        "app/components/hardcover_edition_results.html",
        {
            "picker_type": "hardcover",
            "editions": editions,
            "query": query,
            "media_id": media_id,
            "item_id": item.id if item else None,
            "selection_url": (
                reverse("set_hardcover_edition", kwargs={"item_id": item.id})
                if item
                else ""
            ),
            "return_url": helpers.normalize_navigation_url(
                request.GET.get("return_url"),
            ),
        },
    )


@login_required
@require_POST
def set_hardcover_edition(request, item_id):
    """Persist a per-user Hardcover edition choice for a tracked book (#539)."""
    item = get_object_or_404(
        Item,
        id=item_id,
        source=Sources.HARDCOVER.value,
        media_type=MediaTypes.BOOK.value,
    )
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))
    edition_id = (request.POST.get("edition_id") or "").strip()

    if not edition_id:
        messages.error(request, gettext("Select an edition to use."))
    else:
        HardcoverEditionPreference.objects.update_or_create(
            user=request.user,
            item=item,
            defaults={"edition_id": edition_id},
        )
        cache.delete(
            f"{Sources.HARDCOVER.value}_{MediaTypes.BOOK.value}_{item.media_id}",
        )
        cache.delete(
            f"{Sources.HARDCOVER.value}_{MediaTypes.BOOK.value}_"
            f"{item.media_id}_{edition_id}",
        )
        messages.success(request, gettext("Edition updated."))

    if return_url and url_has_allowed_host_and_scheme(
        return_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(return_url)

    return redirect(
        "media_details",
        source=Sources.HARDCOVER.value,
        media_type=MediaTypes.BOOK.value,
        media_id=item.media_id,
        title=title if (title := item.get_display_title(request.user)) else "item",
    )


@login_required
@require_POST
def update_item_image(request, item_id):
    """Persist an image URL override for an item the user tracks or has collected."""
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))
    image_url = (request.POST.get("image_url") or "").strip()

    item = get_object_or_404(Item, id=item_id)
    if not user_has_item(request.user, item):
        messages.error(
            request, gettext("You can only update images for items in your library.")
        )
        return helpers.redirect_back(request)

    if not image_url:
        messages.error(request, gettext("Enter an image URL to save."))
        return helpers.redirect_back(request)

    if item.image != image_url:
        item.image = image_url
        item.save(
            update_fields=[
                "image",
                *custom_metadata.follow_chosen_image(item, image_url),
            ]
        )
        messages.success(request, gettext("Image URL updated."))
    else:
        messages.success(request, gettext("Image URL already matches this item."))

    if return_url and url_has_allowed_host_and_scheme(
        return_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(return_url)

    return helpers.redirect_back(request)


@login_required
@require_POST
def update_manual_item_metadata(request, item_id):
    """Persist custom metadata overrides for a tracked manual item."""
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))
    item = get_object_or_404(Item, id=item_id)
    media_model = apps.get_model("app", item.media_type)
    # Episode rows have no `user` column -- ownership is inherited from the
    # related season -- so filtering them by `user=` raises FieldError.
    if item.media_type == MediaTypes.EPISODE.value:
        owned = media_model.objects.filter(related_season__user=request.user, item=item)
    else:
        owned = media_model.objects.filter(user=request.user, item=item)
    if not owned.exists() and not user_has_item(request.user, item):
        messages.error(
            request, gettext("You can only update metadata for items in your library.")
        )
        return helpers.redirect_back(request)

    if not custom_metadata.supports_custom_metadata(item):
        messages.error(
            request, gettext("Metadata overrides are not available for this item.")
        )
        return helpers.redirect_back(request)

    form = custom_metadata.ManualMetadataForm(
        request.POST,
        item=item,
        prefix="metadata",
        partial=True,
    )
    if form.is_valid():
        try:
            changed = custom_metadata.save_metadata_form_for_viewer(form, request.user)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        except PermissionDenied:
            messages.error(request, gettext("You can only update metadata for items in your library."))
        else:
            if changed:
                messages.success(request, gettext("Custom metadata updated."))
            else:
                messages.success(request, gettext("Custom metadata already matches this item."))
    else:
        logger.error(form.errors.as_json())
        helpers.form_error_messages(form, request)

    if return_url and url_has_allowed_host_and_scheme(
        return_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(return_url)

    return helpers.redirect_back(request)


def _resolve_current_display_metadata_payload(
    *,
    user,
    item,
    media_type: str,
    media_id: str,
    source: str,
):
    """Return the metadata payload currently shown for a tracked item."""
    base_metadata = services.get_media_metadata(
        media_type,
        media_id,
        source,
        language=metadata_resolution.metadata_language_default(user, item),
    )
    current_provider = metadata_resolution.get_preferred_provider(
        user,
        item,
        media_type,
        requested_source=source,
    )
    if current_provider == Sources.MANUAL.value:
        return custom_metadata.build_custom_overlay_metadata(base_metadata, item)
    if current_provider == source:
        return base_metadata

    provider_media_id = metadata_resolution.resolve_provider_media_id(
        item,
        current_provider,
        route_media_type=media_type,
        persist_links=False,
    )
    if not provider_media_id:
        return base_metadata

    return services.get_media_metadata(
        metadata_resolution.provider_route_media_type(
            media_type,
            current_provider,
        ),
        provider_media_id,
        current_provider,
        language=metadata_resolution.metadata_language_default(user, item),
    )


@login_required
@require_POST
def migrate_grouped_anime(request, source, media_type, media_id):
    """Explicitly migrate a flat MAL anime entry into grouped TV-style tracking."""
    return_url = helpers.normalize_navigation_url(request.POST.get("return_url"))
    provider = (request.POST.get("provider") or "").strip()

    item = get_object_or_404(
        Item,
        media_id=media_id,
        source=source,
        media_type=MediaTypes.ANIME.value,
    )
    allowed_providers = {Sources.TMDB.value, Sources.TVDB.value}
    if media_type != MediaTypes.ANIME.value or source != Sources.MAL.value:
        messages.error(
            request, gettext("Only flat MAL anime can be migrated to grouped series.")
        )
    elif provider not in allowed_providers:
        messages.error(
            request, gettext("Choose TMDB or TVDB before migrating this anime.")
        )
    else:
        try:
            result = anime_migration.migrate_flat_anime_to_grouped(
                request.user,
                item,
                provider,
            )
        except anime_migration.AnimeMigrationError as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                gettext("Migrated this anime into grouped series tracking."),
            )
            grouped_item = result.grouped_tv.item
            grouped_title = grouped_item.get_display_title(request.user) or "item"
            return redirect(
                "media_details",
                source=grouped_item.source,
                media_type=MediaTypes.ANIME.value,
                media_id=grouped_item.media_id,
                title=grouped_title,
            )

    if return_url and url_has_allowed_host_and_scheme(return_url, allowed_hosts=None):
        return redirect(return_url)

    return redirect(
        "media_details",
        source=source,
        media_type=media_type,
        media_id=media_id,
        title=item.get_display_title(request.user) or "item",
    )


def _build_missing_season_metadata(
    tv_metadata,
    media_id,
    source,
    season_number,
    episodes_in_db,
    *,
    season_item=None,
    show_item=None,
    addressed_episode=None,
):
    """Build minimal season metadata from local items when provider data is missing."""
    tv_metadata = tv_metadata or {}
    episodes_by_number = defaultdict(list)
    episode_item_by_number = {}
    anchor = season_item or addressed_episode
    anime = anchor is not None and anchor.library_media_type == MediaTypes.ANIME.value

    for episode in episodes_in_db:
        item = getattr(episode, "item", None)
        episode_number = getattr(item, "episode_number", None)
        if episode_number is None:
            continue
        if anchor is not None and (
            item.source != source
            or item.media_id != str(media_id)
            or item.episode_order_id != anchor.episode_order_id
            or (item.library_media_type == MediaTypes.ANIME.value) != anime
        ):
            continue
        episodes_by_number[episode_number].append(episode)
        if item is not None:
            episode_item_by_number.setdefault(episode_number, item)

    if season_item is not None and season_item.source in PUBLIC_DETAIL_SOURCES:
        candidate_items = stored_detail_children(season_item)
    else:
        candidate_items = Item.objects.filter(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.EPISODE.value,
            season_number=season_number,
        ).order_by("episode_number", "id")
        if anchor is not None:
            candidate_items = candidate_items.filter(episode_order_id=anchor.episode_order_id)
            anime_scope = {"library_media_type": MediaTypes.ANIME.value}
            candidate_items = candidate_items.filter(**anime_scope) if anime else candidate_items.exclude(**anime_scope)
    for episode_item in candidate_items.defer("watch_providers"):
        if episode_item.episode_number is None:
            continue
        episode_item_by_number.setdefault(episode_item.episode_number, episode_item)

    episode_numbers = sorted(set(episodes_by_number) | set(episode_item_by_number))
    fallback_episodes = []
    tv_image = helpers.first_real_image(
        getattr(show_item, "image", None),
        tv_metadata.get("image"),
        getattr(season_item, "image", None),
        default=settings.IMG_NONE,
    )
    show_title = (
        tv_metadata.get("title")
        or getattr(show_item, "title", "")
        or getattr(season_item, "title", "")
    )

    for episode_number in episode_numbers:
        history_entries = episodes_by_number.get(episode_number, [])
        episode_item = episode_item_by_number.get(episode_number)
        air_date = None
        runtime = None
        title = f"Episode {episode_number}"
        primary_image = getattr(episode_item, "image", None)

        if (
            helpers.has_real_image(primary_image)
            and helpers.has_real_image(tv_image)
            and primary_image == tv_image
        ):
            primary_image = None

        if episode_item:
            if episode_item.release_datetime:
                air_date = episode_item.release_datetime
            if (
                episode_item.runtime_minutes
                and episode_item.runtime_minutes < RUNTIME_UNKNOWN_AIRED
            ):
                runtime = tmdb.get_readable_duration(episode_item.runtime_minutes)
            if episode_item.title and episode_item.title != show_title:
                title = episode_item.title

        episode_image, image_source = helpers.resolve_image_with_fallback(
            primary_image,
            tv_image,
        )

        fallback_episodes.append(
            {
                "media_id": media_id,
                "media_type": MediaTypes.EPISODE.value,
                "source": source,
                "season_number": season_number,
                "episode_number": episode_number,
                "air_date": air_date,
                "image": episode_image,
                "image_source": image_source,
                "title": title,
                "overview": "",
                "history": history_entries,
                "runtime": runtime,
                "item": episode_item,
            },
        )

    max_episode_number = len(set(episode_numbers)) if episode_numbers else None
    details = {}
    if max_episode_number:
        details["episodes"] = max_episode_number

    air_dates = [ep["air_date"] for ep in fallback_episodes if ep.get("air_date")]
    if air_dates:
        details["first_air_date"] = min(air_dates)
        details["last_air_date"] = max(air_dates)

    source_url = tv_metadata.get("source_url") or ""
    if source == Sources.TMDB.value:
        source_url = f"https://www.themoviedb.org/tv/{media_id}/season/{season_number}"

    synopsis = tv_metadata.get("synopsis") or ""
    if not synopsis and show_item is not None:
        synopsis = (show_item.manual_metadata or {}).get("synopsis") or ""

    return {
        "media_id": media_id,
        "source": source,
        "media_type": MediaTypes.SEASON.value,
        "title": show_title,
        "season_title": f"Season {season_number}",
        "image": helpers.first_real_image(
            getattr(season_item, "image", None),
            tv_image,
            default=settings.IMG_NONE,
        ),
        "season_number": season_number,
        "synopsis": synopsis or "No synopsis available.",
        "genres": tv_metadata.get("genres") or getattr(show_item, "genres", []) or [],
        "max_progress": max_episode_number,
        "score": None,
        "score_count": None,
        "details": details,
        "episodes": fallback_episodes,
        "related": {},
        "source_url": source_url,
        "tvdb_id": tv_metadata.get("tvdb_id"),
        "external_links": tv_metadata.get("external_links"),
    }


def _get_local_show_item(media_id, source, *, parent_media_type=None):
    shows = Item.objects.filter(
        media_id=media_id, source=source,
    ).select_related("floppy_identity")
    if parent_media_type == MediaTypes.ANIME.value:
        return shows.filter(
            Q(media_type=MediaTypes.ANIME.value)
            | Q(media_type=MediaTypes.TV.value, library_media_type=MediaTypes.ANIME.value)
        ).first()
    tv_shows = shows.filter(media_type=MediaTypes.TV.value)
    if parent_media_type == MediaTypes.TV.value:
        return tv_shows.filter(library_media_type=MediaTypes.TV.value).first()
    return tv_shows.first() or shows.filter(media_type=MediaTypes.ANIME.value).first()


def _build_local_related_seasons(media_id, source, show_title, show_image):
    """Return locally persisted season rows for the season dropdown."""
    episode_stats = {
        row["season_number"]: row
        for row in Item.objects.filter(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.EPISODE.value,
            season_number__isnull=False,
        )
        .values("season_number")
        .annotate(
            max_progress=Max("episode_number"),
            first_air_date=Min("release_datetime"),
        )
    }

    related_seasons = []
    for season_item in Item.objects.filter(
        media_id=media_id,
        source=source,
        media_type=MediaTypes.SEASON.value,
        season_number__isnull=False,
    ).order_by("season_number", "id"):
        season_number = season_item.season_number
        if season_number is None:
            continue

        season_title = "Specials" if season_number == 0 else f"Season {season_number}"
        season_stats = episode_stats.get(season_number, {})
        related_seasons.append(
            {
                "source": source,
                "media_type": MediaTypes.SEASON.value,
                "media_id": media_id,
                "title": show_title,
                "season_title": season_title,
                "season_header_title": season_title,
                "season_number": season_number,
                "image": helpers.first_real_image(
                    season_item.image,
                    show_image,
                    default=settings.IMG_NONE,
                ),
                "max_progress": season_stats.get("max_progress") or 0,
                "first_air_date": season_stats.get("first_air_date"),
            },
        )

    return related_seasons


def _build_local_tv_with_seasons_metadata(
    media_id,
    source,
    *,
    tv_metadata=None,
    show_item=None,
    season_item=None,
):
    """Return TV metadata enriched with locally persisted season rows."""
    tv_metadata = dict(tv_metadata or {})
    show_item = show_item or _get_local_show_item(media_id, source)
    show_title = (
        tv_metadata.get("title")
        or getattr(show_item, "title", "")
        or getattr(season_item, "title", "")
    )
    show_image = helpers.first_real_image(
        getattr(show_item, "image", None),
        tv_metadata.get("image"),
        getattr(season_item, "image", None),
        default=settings.IMG_NONE,
    )

    related = dict(tv_metadata.get("related") or {})
    provider_related_seasons = []
    seen_season_numbers = set()
    for season in related.get("seasons") or []:
        if not isinstance(season, dict):
            continue
        season_copy = dict(season)
        raw_season_number = season_copy.get("season_number")
        try:
            normalized_season_number = (
                int(raw_season_number) if raw_season_number is not None else None
            )
        except (TypeError, ValueError):
            normalized_season_number = None
        season_copy["season_number"] = normalized_season_number
        if normalized_season_number is not None:
            season_title = (
                "Specials"
                if normalized_season_number == 0
                else f"Season {normalized_season_number}"
            )
            season_copy.setdefault("title", show_title)
            season_copy.setdefault("season_title", season_title)
            season_copy.setdefault(
                "season_header_title",
                season_copy.get("season_title") or season_title,
            )
            season_copy.setdefault("media_id", media_id)
            season_copy.setdefault("media_type", MediaTypes.SEASON.value)
            season_copy.setdefault("source", source)
            season_copy.setdefault("image", show_image)
        provider_related_seasons.append(season_copy)
        seen_season_numbers.add(normalized_season_number)

    local_related_seasons = _build_local_related_seasons(
        media_id,
        source,
        show_title,
        show_image,
    )
    provider_related_seasons.extend(
        local_season
        for local_season in local_related_seasons
        if local_season["season_number"] not in seen_season_numbers
    )

    provider_related_seasons.sort(
        key=lambda season: (
            season.get("season_number") is None,
            season.get("season_number")
            if season.get("season_number") is not None
            else 999999,
        ),
    )
    related["seasons"] = provider_related_seasons

    provider_external_ids = getattr(show_item, "provider_external_ids", {}) or {}
    tv_metadata.update(
        {
            "media_id": media_id,
            "source": source,
            "media_type": MediaTypes.TV.value,
            "title": show_title,
            "image": show_image,
            "synopsis": tv_metadata.get("synopsis")
            or ((show_item.manual_metadata or {}).get("synopsis") if show_item else "")
            or "",
            "genres": tv_metadata.get("genres")
            or getattr(show_item, "genres", [])
            or [],
            "related": related,
            "tvdb_id": (
                tv_metadata.get("tvdb_id") or provider_external_ids.get("tvdb_id")
            ),
        },
    )
    tv_metadata.setdefault("source_url", "")
    tv_metadata.setdefault("external_links", {})
    return tv_metadata


def _flat_anime_episode_preview_candidates(user, metadata_resolution_result=None):
    """Return grouped providers to try for flat MAL anime episode previews."""
    candidates = []

    def add_candidate(provider):
        if (
            provider in metadata_resolution.GROUPED_ANIME_PROVIDERS
            and metadata_resolution.provider_is_enabled(provider)
            and provider not in candidates
        ):
            candidates.append(provider)

    if metadata_resolution_result is not None:
        add_candidate(metadata_resolution_result.display_provider)

    if user and getattr(user, "is_authenticated", False):
        add_candidate(
            metadata_resolution.metadata_default_source(
                user,
                MediaTypes.ANIME.value,
            ),
        )

    add_candidate(Sources.TVDB.value)
    add_candidate(Sources.TMDB.value)
    return candidates


def _flat_anime_preview_season_numbers(
    grouped_series_metadata,
    grouped_preview_target,
):
    """Return grouped season numbers needed for a flat anime episode slice."""
    if not isinstance(grouped_preview_target, dict):
        return []

    season_number = grouped_preview_target.get("season_number")
    try:
        season_number = int(season_number) if season_number is not None else None
    except (TypeError, ValueError):
        season_number = None

    if season_number is not None and season_number >= 0:
        return [season_number]

    related = (
        grouped_series_metadata.get("related")
        if isinstance(grouped_series_metadata, dict)
        else {}
    )
    # "seasons" can be present but null, which used to crash the details page.
    seasons = (related.get("seasons") or []) if isinstance(related, dict) else []
    target_total = grouped_preview_target.get("episode_total")
    try:
        target_total = int(target_total) if target_total is not None else None
    except (TypeError, ValueError):
        target_total = None
    episode_offset = grouped_preview_target.get("episode_offset") or 0
    try:
        episode_offset = int(episode_offset)
    except (TypeError, ValueError):
        episode_offset = 0

    sortable_seasons = []
    for season in seasons:
        if not isinstance(season, dict):
            continue
        raw_number = season.get("season_number")
        try:
            normalized_number = int(raw_number)
        except (TypeError, ValueError):
            continue
        sortable_seasons.append((normalized_number, season))

    sortable_seasons.sort(key=lambda pair: pair[0])

    season_numbers = []
    covered_episodes = 0
    for normalized_number, season in sortable_seasons:
        if normalized_number < 0 or normalized_number == 0:
            continue
        season_numbers.append(normalized_number)
        episode_count = (
            season.get("episode_count")
            or (season.get("details") or {}).get("episodes")
            or season.get("max_progress")
        )
        try:
            episode_count = int(episode_count)
        except (TypeError, ValueError):
            episode_count = None
        if episode_count is not None:
            covered_episodes += episode_count
        if (
            target_total is not None
            and episode_count is not None
            and covered_episodes >= episode_offset + target_total
        ):
            break

    if season_numbers:
        return season_numbers

    if any(number == 0 for number, _season in sortable_seasons):
        return [0]
    return []


def _flat_anime_preview_episode_rows(grouped_preview, grouped_preview_target):
    """Return mapped episode rows for a flat anime preview."""
    if not isinstance(grouped_preview, dict) or not isinstance(
        grouped_preview_target, dict
    ):
        return []

    target_total = grouped_preview_target.get("episode_total")
    try:
        target_total = int(target_total) if target_total is not None else None
    except (TypeError, ValueError):
        target_total = None
    episode_offset = grouped_preview_target.get("episode_offset") or 0
    try:
        episode_offset = int(episode_offset)
    except (TypeError, ValueError):
        episode_offset = 0
    target_season = grouped_preview_target.get("season_number")
    try:
        target_season = int(target_season) if target_season is not None else None
    except (TypeError, ValueError):
        target_season = None

    def season_rows(season_number):
        season_payload = grouped_preview.get(f"season/{season_number}")
        if not isinstance(season_payload, dict):
            return []
        season_title = season_payload.get("season_title") or (
            "Specials" if season_number == 0 else f"Season {season_number}"
        )
        rows = []
        for raw_episode in season_payload.get("episodes") or []:
            provider_episode_number = raw_episode.get("episode_number")
            if provider_episode_number is None:
                continue
            rows.append(
                {
                    "season_number": season_number,
                    "season_title": season_title,
                    "provider_episode_number": provider_episode_number,
                    "raw_episode": raw_episode,
                },
            )
        return rows

    ordered_rows = []
    if target_season is not None and target_season >= 0:
        ordered_rows.extend(season_rows(target_season))
    else:
        season_numbers = _flat_anime_preview_season_numbers(
            grouped_preview,
            grouped_preview_target,
        )
        if not season_numbers:
            season_numbers = sorted(
                {
                    int(key.split("/", 1)[1])
                    for key, value in grouped_preview.items()
                    if key.startswith("season/")
                    and isinstance(value, dict)
                    and key.split("/", 1)[1].lstrip("-").isdigit()
                    and int(key.split("/", 1)[1]) >= 0
                },
            )
        for season_number in season_numbers:
            ordered_rows.extend(season_rows(season_number))

    if episode_offset > 0:
        ordered_rows = ordered_rows[episode_offset:]
    if target_total is not None:
        ordered_rows = ordered_rows[:target_total]

    mapped_rows = []
    for mapped_episode_number, row in enumerate(ordered_rows, start=1):
        mapped_rows.append(
            {
                **row,
                "mapped_episode_number": mapped_episode_number,
            },
        )
    return mapped_rows


def _build_flat_anime_episode_preview(
    request,
    *,
    detail_item,
    media_id,
    base_metadata,
    metadata_resolution_result=None,
    retry_max_retries: int | None = None,
    on_persistence_deferred=None,
):
    """Return a read-only mapped episode slice for flat MAL anime details."""
    if not isinstance(base_metadata, dict):
        return None

    identity_source = detail_item.source if detail_item else base_metadata.get("source")
    identity_media_type = (
        detail_item.media_type if detail_item else base_metadata.get("media_type")
    )
    if (
        identity_source != Sources.MAL.value
        or identity_media_type != MediaTypes.ANIME.value
    ):
        return None

    if base_metadata.get("episodes"):
        return None

    provider = None
    provider_media_id = None
    grouped_preview = None
    grouped_preview_target = None

    if metadata_resolution_result is not None:
        provider = metadata_resolution_result.display_provider
        provider_media_id = metadata_resolution_result.provider_media_id
        grouped_preview = metadata_resolution_result.grouped_preview
        grouped_preview_target = metadata_resolution_result.grouped_preview_target

    if (
        provider not in metadata_resolution.GROUPED_ANIME_PROVIDERS
        or not provider_media_id
        or not isinstance(grouped_preview, dict)
        or not isinstance(grouped_preview_target, dict)
    ):
        provider = None
        provider_media_id = None
        grouped_preview = None
        grouped_preview_target = None

        for candidate in _flat_anime_episode_preview_candidates(
            request.user if request.user.is_authenticated else None,
            metadata_resolution_result,
        ):
            candidate_media_id = (
                metadata_resolution.resolve_provider_media_id(
                    detail_item,
                    candidate,
                    route_media_type=MediaTypes.ANIME.value,
                    persistence_mode="best_effort",
                    retry_max_retries=retry_max_retries,
                    on_deferred=on_persistence_deferred,
                    persist_links=False,
                )
                if detail_item is not None
                else anime_mapping.resolve_provider_series_id(media_id, candidate)
            )
            if not candidate_media_id:
                continue

            preview_target = metadata_resolution._grouped_preview_target(
                item=detail_item,
                media_id=media_id,
                provider=candidate,
                provider_media_id=candidate_media_id,
                base_metadata=base_metadata,
                grouped_preview=None,
            )
            if not isinstance(preview_target, dict):
                continue

            season_number = preview_target.get("season_number")
            if season_number is None:
                continue

            season_numbers = _flat_anime_preview_season_numbers(
                {},
                preview_target,
            )
            if season_numbers:
                preview_payload = services.get_media_metadata(
                    "tv_with_seasons",
                    candidate_media_id,
                    candidate,
                    season_numbers,
                )
            else:
                grouped_series_metadata = services.get_media_metadata(
                    MediaTypes.ANIME.value,
                    candidate_media_id,
                    candidate,
                )
                season_numbers = _flat_anime_preview_season_numbers(
                    grouped_series_metadata,
                    preview_target,
                )
                if not season_numbers:
                    continue
                preview_payload = services.get_media_metadata(
                    "tv_with_seasons",
                    candidate_media_id,
                    candidate,
                    season_numbers,
                )

            preview_payload = metadata_resolution._enrich_grouped_preview(
                preview_payload,
            )
            if not any(
                isinstance(preview_payload.get(f"season/{number}"), dict)
                for number in season_numbers
            ):
                continue
            preview_target = metadata_resolution._grouped_preview_target(
                item=detail_item,
                media_id=media_id,
                provider=candidate,
                provider_media_id=candidate_media_id,
                base_metadata=base_metadata,
                grouped_preview=preview_payload,
            )
            if not isinstance(preview_target, dict):
                continue

            provider = candidate
            provider_media_id = candidate_media_id
            grouped_preview = preview_payload
            grouped_preview_target = preview_target
            break

    if not isinstance(grouped_preview_target, dict) or not isinstance(
        grouped_preview, dict
    ):
        return None

    preview_rows = _flat_anime_preview_episode_rows(
        grouped_preview,
        grouped_preview_target,
    )
    if not preview_rows:
        return None

    history_by_episode_key = defaultdict(list)
    item_by_episode_key = {}
    collection_entry_by_episode_key = {}
    rating_season_id_by_episode_key = {}
    preview_episode_keys = {
        (row["season_number"], row["provider_episode_number"]) for row in preview_rows
    }
    preview_season_numbers = sorted({row["season_number"] for row in preview_rows})
    # A flat entry records progress, not episodes, so the rows it covers show
    # as watched without converting the entry to grouped tracking.
    flat_progress = 0

    if request.user.is_authenticated:
        if detail_item is not None:
            flat_progress = (
                Anime.objects.filter(user=request.user, item=detail_item).aggregate(
                    progress=Max("progress"),
                )["progress"]
                or 0
            )

        tracked_episodes = list(
            Episode.objects.filter(
                related_season__related_tv__user=request.user,
                item__media_id=provider_media_id,
                item__source=provider,
                item__media_type=MediaTypes.EPISODE.value,
                item__season_number__in=preview_season_numbers,
            )
            .select_related("item")
            .order_by("-end_date", "-id"),
        )

        for tracked_episode in tracked_episodes:
            episode_item = getattr(tracked_episode, "item", None)
            episode_key = (
                getattr(episode_item, "season_number", None),
                getattr(episode_item, "episode_number", None),
            )
            if None in episode_key or episode_key not in preview_episode_keys:
                continue
            history_by_episode_key[episode_key].append(tracked_episode)
            item_by_episode_key.setdefault(episode_key, episode_item)
            rating_season_id_by_episode_key.setdefault(
                episode_key,
                tracked_episode.related_season_id,
            )

        if item_by_episode_key:
            collection_entries = (
                CollectionEntry.objects.filter(
                    user=request.user,
                    item_id__in=[item.id for item in item_by_episode_key.values()],
                )
                .select_related("item")
                .order_by("-collected_at", "-id")
            )
            for entry in collection_entries:
                episode_key = (
                    entry.item.season_number,
                    entry.item.episode_number,
                )
                if (
                    None not in episode_key
                    and episode_key in preview_episode_keys
                    and episode_key not in collection_entry_by_episode_key
                ):
                    collection_entry_by_episode_key[episode_key] = entry

    episodes = []
    episode_backdrop = None
    tvdb_episode_images_by_season = {}
    if provider == Sources.TMDB.value:
        episode_backdrop = helpers.get_tmdb_backdrop_image(
            MediaTypes.TV.value,
            provider_media_id,
        )

    for row in preview_rows:
        raw_episode = row["raw_episode"]
        season_number = row["season_number"]
        provider_episode_number = row["provider_episode_number"]
        episode_key = (season_number, provider_episode_number)
        episode_number = row["mapped_episode_number"]
        tvdb_episode_image = None

        if provider == Sources.TMDB.value:
            if season_number not in tvdb_episode_images_by_season:
                season_payload = grouped_preview.get(f"season/{season_number}", {})
                season_tvdb_id = None
                if isinstance(season_payload, dict):
                    season_tvdb_id = season_payload.get("tvdb_id")
                if not season_tvdb_id and isinstance(grouped_preview, dict):
                    season_tvdb_id = grouped_preview.get("tvdb_id")
                tvdb_episode_images_by_season[season_number] = (
                    tmdb.get_tvdb_episode_image_map(
                        season_tvdb_id,
                        season_number,
                        tmdb_media_id=provider_media_id,
                    )
                )
            tvdb_episode_image = tvdb_episode_images_by_season.get(
                season_number,
                {},
            ).get(str(provider_episode_number))

        image, image_source = helpers.resolve_image_with_fallback(
            tmdb.get_image_url(raw_episode["still_path"])
            if raw_episode.get("still_path")
            else None,
            tvdb_episode_image,
            helpers.first_real_image(raw_episode.get("image"), default=None),
            episode_backdrop,
        )

        runtime_value = raw_episode.get("runtime")
        runtime = (
            tmdb.get_readable_duration(runtime_value)
            if isinstance(runtime_value, (int, float)) and runtime_value > 0
            else runtime_value
        )

        episodes.append(
            {
                "media_id": provider_media_id,
                "media_type": MediaTypes.EPISODE.value,
                "source": provider,
                "season_number": season_number,
                "episode_number": provider_episode_number,
                "display_episode_number": episode_number,
                "provider_episode_number": provider_episode_number,
                "season_title": row["season_title"],
                "air_date": bulk_episode_tracking.coerce_episode_datetime(
                    raw_episode.get("air_date"),
                ),
                "image": image,
                "image_source": image_source,
                "title": raw_episode.get("name")
                or raw_episode.get("title")
                or f"Episode {episode_number}",
                "overview": raw_episode.get("overview") or "",
                "runtime": runtime,
                "history": history_by_episode_key.get(episode_key, []),
                "watched_by_progress": episode_number <= flat_progress,
                "item": item_by_episode_key.get(episode_key),
                "collection_entry": collection_entry_by_episode_key.get(
                    episode_key,
                ),
                "rating_season_id": rating_season_id_by_episode_key.get(
                    episode_key,
                ),
                "library_media_type": MediaTypes.ANIME.value,
            },
        )

    return episodes or None


@require_POST
@capture_provider_observations()
def sync_metadata(request, source, media_type, media_id, season_number=None):
    """Refresh the metadata for a media item."""

    def _sync_redirect_response():
        if request.headers.get("HX-Request"):
            return HttpResponse(
                status=204,
                headers={
                    "HX-Redirect": helpers.safe_return_url(
                        request, request.POST.get("next", "/")
                    ),
                },
            )
        return helpers.redirect_back(request)

    def _restore_cached_metadata(cache_key, cached_metadata, cached_ttl):
        if cached_metadata is None:
            return

        timeout = (
            cached_ttl
            if isinstance(cached_ttl, int | float) and cached_ttl > 0
            else settings.CACHE_TIMEOUT
        )
        cache.set(cache_key, cached_metadata, timeout=timeout)

    if source == Sources.MANUAL.value:
        msg = gettext("Manual items cannot be synced.")
        messages.error(request, msg)
        return HttpResponse(
            msg,
            status=400,
            headers={
                "HX-Redirect": helpers.safe_return_url(
                    request, request.POST.get("next", "/")
                )
            },
        )

    if media_type == MediaTypes.PODCAST.value:
        try:
            synced_show = sync_podcast_show_from_rss(media_id, source)
        except Exception as exc:
            logger.warning(
                "podcast_show_rss_sync_failed media_id=%s source=%s error=%s",
                media_id,
                source,
                exception_summary(exc),
            )
            messages.error(
                request,
                gettext("Could not read the podcast's RSS feed right now."),
            )
            return _sync_redirect_response()
        if synced_show is not None:
            messages.success(request, gettext("Metadata synced successfully."))
            return _sync_redirect_response()

    tracking_media_type = metadata_resolution.get_tracking_media_type(
        media_type,
        source=source,
    )
    item_qs = Item.objects.filter(
        media_id=media_id,
        source=source,
        media_type=tracking_media_type,
        season_number=season_number,
    )
    library_media_type_param = request.POST.get("library_media_type")
    if tracking_media_type in (
        MediaTypes.TV.value,
        MediaTypes.SEASON.value,
        MediaTypes.EPISODE.value,
    ):
        if library_media_type_param == MediaTypes.ANIME.value:
            item_qs = item_qs.filter(library_media_type=MediaTypes.ANIME.value)
        else:
            item_qs = item_qs.exclude(library_media_type=MediaTypes.ANIME.value)
    if item_qs.count() > 1:
        logger.warning(
            "Multiple Item rows for media_id=%s source=%s media_type=%s season=%s — using oldest",
            media_id,
            source,
            tracking_media_type,
            season_number,
        )
    item = item_qs.order_by("id").first()
    language = metadata_resolution.metadata_language_default(request.user, item)
    provider_cache_keys = metadata_utils.provider_metadata_cache_keys(
        source,
        tracking_media_type,
        media_id,
        season_number=season_number,
        route_media_type=media_type,
        language=language,
    )
    cache_key = provider_cache_keys[0]

    cached_metadata = cache.get(cache_key)
    ttl = cache.ttl(cache_key)
    logger.debug("%s - Cache TTL for: %s", cache_key, ttl)

    if ttl is not None and ttl > (settings.CACHE_TIMEOUT - 3):
        msg = gettext("The data was recently synced, please wait a few seconds.")
        messages.error(request, msg)
        logger.error(msg)
    else:
        deleted = cache.delete_many(provider_cache_keys)
        logger.debug("%s - Old cache deleted: %s", cache_key, deleted)

        try:
            metadata = catalog_sync_payload(
                media_type, media_id, source, [season_number],
                item=item, user=request.user, language=language,
            )
        except (requests.exceptions.RequestException, services.ProviderAPIError) as exc:
            _restore_cached_metadata(cache_key, cached_metadata, ttl)
            provider_label = Sources(source).label
            logger.warning(
                "metadata_manual_refresh_failed cache_key=%s media_id=%s source=%s error=%s",
                cache_key,
                media_id,
                source,
                exception_summary(exc),
            )
            if isinstance(exc, services.ProviderAPIError):
                msg = str(exc)
            else:
                msg = gettext(
                    "Could not sync with %(value_1)s right now because the provider could not be reached."
                ) % {"value_1": provider_label}
            if cached_metadata is not None:
                msg += " Cached data has been kept."
            messages.error(request, msg)
            return _sync_redirect_response()

        # Extract number_of_pages for books
        number_of_pages = None
        if media_type == MediaTypes.BOOK.value:
            number_of_pages = metadata.get("max_progress") or metadata.get(
                "details", {}
            ).get("number_of_pages")

        library_media_type_value = (
            library_media_type_param or metadata.get("library_media_type") or media_type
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
            media_type == MediaTypes.BOOK.value
            and not item.number_of_pages
            and number_of_pages
        ):
            item.number_of_pages = number_of_pages
            item.save(update_fields=["number_of_pages"])

        warnings, preferred_provider_synced = enrich_synced_item(
            item,
            metadata,
            source=source,
            route_media_type=media_type,
            tracking_media_type=tracking_media_type,
            season_number=season_number,
            user=request.user,
        )
        for warning in warnings:
            messages.warning(request, warning)

        title = metadata["title"]
        if season_number:
            title += f" - Season {season_number}"

        if media_type == MediaTypes.SEASON.value:
            # Store raw episodes before processing (for runtime extraction)
            raw_episodes = metadata.get("episodes", [])

            metadata["episodes"] = tmdb.process_episodes(
                metadata,
                [],
            )

            # Create a dictionary of existing episodes keyed by episode number
            existing_episodes = {
                ep.episode_number: ep
                for ep in season_sync_episode_items(item)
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
                refresh_synced_episodes(episodes_to_update, request.user)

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
            refresh_series_episode_titles(item, request.user, language=language)

        item.fetch_releases(delay=False)

        # Sync rating from Plex if user has Plex connected and webhooks configured
        _sync_plex_rating(request, item, media_type)

        if preferred_provider_synced:
            msg = gettext(
                "%(value_1)s was synced to %(value_2)s and %(value_3)s successfully."
            ) % {
                "value_1": title,
                "value_2": Sources(source).label,
                "value_3": Sources(preferred_provider_synced).label,
            }
        else:
            msg = gettext("%(value_1)s was synced to %(value_2)s successfully.") % {
                "value_1": title,
                "value_2": Sources(source).label,
            }
        messages.success(request, msg)

    return _sync_redirect_response()


def _sync_plex_rating(request, item, media_type):
    """Sync user rating from Plex for a specific item.

    This is called when syncing metadata if the user has Plex connected
    and webhooks configured (indicating they want Plex integration).
    """
    from app.models import CollectionEntry, MediaTypes, Status
    from integrations import plex as plex_api

    # Check if user has Plex connected and webhooks configured
    plex_account = getattr(request.user, "plex_account", None)
    if not plex_account or not plex_account.plex_token:
        return

    # Check if user has webhooks configured (has plex_usernames set)
    if not getattr(request.user, "plex_usernames", None):
        return

    # Only sync ratings for Movies and TV shows
    if media_type not in (MediaTypes.MOVIE.value, MediaTypes.TV.value):
        return

    logger.info("Attempting to sync Plex rating for media_type=%s", media_type)

    # Try to get rating key from cached CollectionEntry
    rating_key = None
    plex_uri = None

    collection_entry = CollectionEntry.objects.filter(
        user=request.user,
        item=item,
        plex_rating_key__isnull=False,
        plex_uri__isnull=False,
    ).first()

    if collection_entry:
        rating_key = collection_entry.plex_rating_key
        plex_uri = collection_entry.plex_uri
        logger.debug("Using cached Plex rating key for rating sync")
    else:
        # Search for item in Plex library
        try:
            plex_api.list_resources(plex_account.plex_token)
        except Exception as exc:
            logger.debug(
                "Failed to list Plex resources for rating sync: %s",
                exception_summary(exc),
            )
            return

        # Get sections
        sections = plex_account.sections or []
        if not sections:
            try:
                sections = plex_api.list_sections(plex_account.plex_token)
            except Exception as exc:
                logger.debug(
                    "Failed to list Plex sections for rating sync: %s",
                    exception_summary(exc),
                )
                return

        # Find matching item in Plex
        for section in sections:
            section_type = (section.get("type") or "").lower()
            if media_type == MediaTypes.MOVIE.value and section_type != "movie":
                continue
            if media_type == MediaTypes.TV.value and section_type != "show":
                continue

            section_uri = section.get("uri")
            if not section_uri:
                continue

            try:
                # Search library items (first 100 should be enough for most cases)
                library_items, _total = plex_api.fetch_section_all_items(
                    plex_account.plex_token,
                    section_uri,
                    str(section.get("key") or section.get("id")),
                    start=0,
                    size=100,
                )

                for plex_item in library_items:
                    # Extract external IDs
                    guids = plex_item.get("Guid", [])
                    if not guids:
                        single_guid = plex_item.get("guid")
                        if single_guid:
                            guids = [{"id": single_guid}]

                    external_ids = plex_api.extract_external_ids_from_guids(guids)

                    # Check if this matches our item
                    matches = False
                    if (
                        (
                            item.source == "tmdb"
                            and external_ids.get("tmdb_id") == str(item.media_id)
                        )
                        or (
                            item.source == "imdb"
                            and external_ids.get("imdb_id") == item.media_id
                        )
                        or (
                            item.source == "tvdb"
                            and external_ids.get("tvdb_id") == str(item.media_id)
                        )
                    ):
                        matches = True

                    if matches:
                        rating_key = plex_item.get("ratingKey") or plex_item.get(
                            "ratingkey"
                        )
                        plex_uri = section_uri
                        logger.info("Found matching Plex item for rating sync")
                        break

                if rating_key:
                    break
            except Exception as exc:
                logger.debug(
                    "Failed to search Plex section for rating sync: %s",
                    exception_summary(exc),
                )
                continue

    if not rating_key or not plex_uri:
        logger.debug("Could not find Plex rating key for rating sync")
        return

    # Fetch metadata from Plex to get user rating
    # Use longer timeout for rating sync (30 seconds)
    try:
        plex_metadata = plex_api.fetch_metadata(
            plex_account.plex_token,
            plex_uri,
            str(rating_key),
            timeout=30,
        )
    except Exception as exc:
        logger.warning(
            "Failed to fetch Plex metadata for rating sync: %s",
            exception_summary(exc),
        )
        # Try HTTPS if HTTP failed, or vice versa
        if plex_uri.startswith("http://"):
            https_uri = plex_uri.replace("http://", "https://")
            logger.debug(
                "Retrying Plex rating sync with HTTPS: %s", safe_url(https_uri)
            )
            try:
                plex_metadata = plex_api.fetch_metadata(
                    plex_account.plex_token,
                    https_uri,
                    str(rating_key),
                    timeout=30,
                )
            except Exception as https_exc:
                logger.debug(
                    "HTTPS retry also failed during Plex rating sync: %s",
                    exception_summary(https_exc),
                )
                return
        elif plex_uri.startswith("https://"):
            http_uri = plex_uri.replace("https://", "http://")
            logger.debug("Retrying Plex rating sync with HTTP: %s", safe_url(http_uri))
            try:
                plex_metadata = plex_api.fetch_metadata(
                    plex_account.plex_token,
                    http_uri,
                    str(rating_key),
                    timeout=30,
                )
            except Exception as http_exc:
                logger.debug(
                    "HTTP retry also failed during Plex rating sync: %s",
                    exception_summary(http_exc),
                )
                return
        else:
            return

    if not plex_metadata:
        logger.debug("No Plex metadata returned for rating sync")
        return

    user_rating = plex_metadata.get("userRating")
    if user_rating is None:
        logger.debug("No userRating found in Plex metadata for rating sync")
        return

    # Check if this is a rating removal event (-1.0)
    try:
        rating_float = float(user_rating)
        if rating_float == -1.0:
            logger.info(
                "Detected Plex rating removal event for media_type=%s", media_type
            )
            # Remove rating from existing instances only
            if media_type == MediaTypes.MOVIE.value:
                from app.models import Movie

                movie_instance = Movie.objects.filter(
                    item=item, user=request.user
                ).first()
                if movie_instance:
                    movie_instance.score = None
                    movie_instance.save(update_fields=["score"])
                    logger.info("Removed movie rating from Plex sync")
                else:
                    logger.debug("No movie instance found to remove Plex rating")
            elif media_type == MediaTypes.TV.value:
                from app.models import TV

                tv_instance = TV.objects.filter(item=item, user=request.user).first()
                if tv_instance:
                    tv_instance.score = None
                    tv_instance.save(update_fields=["score"])
                    logger.info("Removed TV rating from Plex sync")
                else:
                    logger.debug("No TV instance found to remove Plex rating")
            return
    except (TypeError, ValueError):
        logger.debug("Invalid rating value returned during Plex sync")
        return

    # Normalize rating (Plex userRating is typically 0-10, Floppy uses 0-10)
    if rating_float <= YAMTRACK_RATING_SCALE_MAX:
        normalized_rating = rating_float
    elif rating_float <= PLEX_RATING_SCALE_MAX:
        normalized_rating = rating_float / YAMTRACK_RATING_SCALE_MAX
    else:
        logger.debug("Rating from Plex sync was out of expected range")
        return

    normalized_rating = round(normalized_rating, 1)
    if normalized_rating < 0 or normalized_rating > YAMTRACK_RATING_SCALE_MAX:
        logger.debug("Normalized Plex rating was out of range")
        return

    if normalized_rating is None:
        logger.debug("Invalid normalized rating returned during Plex sync")
        return

    # Apply rating to media instance
    if media_type == MediaTypes.MOVIE.value:
        from app.models import Movie

        movie_instance = Movie.objects.filter(item=item, user=request.user).first()
        if movie_instance:
            movie_instance.score = normalized_rating
            movie_instance.save(update_fields=["score"])
            logger.info("Synced Plex movie rating")
        else:
            # Create movie instance if it doesn't exist
            Movie.objects.create(
                item=item,
                user=request.user,
                status=Status.COMPLETED.value,
                progress=1,
                score=normalized_rating,
            )
            logger.info("Created movie instance from Plex rating sync")
    elif media_type == MediaTypes.TV.value:
        from app.models import TV

        tv_instance = TV.objects.filter(item=item, user=request.user).first()
        if tv_instance:
            tv_instance.score = normalized_rating
            tv_instance.save(update_fields=["score"])
            logger.info("Synced Plex TV rating")
        else:
            # Create TV instance if it doesn't exist
            TV.objects.create(
                item=item,
                user=request.user,
                status=Status.IN_PROGRESS.value,
                score=normalized_rating,
            )
            logger.info("Created TV instance from Plex rating sync")
