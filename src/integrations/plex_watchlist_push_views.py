"""The Plex watchlist panel on media detail pages.

Renders the modal body opened by the Plex chip in the detail action row and
toggles the title on the connected account's Plex watchlist. Resolution and
toggling live in ``integrations.plex_watchlist_push``; this view only wires
the request to it and keeps Plex failures inside the panel, the same way the
Seerr request modal contains its own errors (#2087 pattern).
"""

from __future__ import annotations

import logging

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from app.detail_builders import _build_detail_link_entry
from app.log_safety import exception_summary
from app.models import MediaTypes, Sources
from app.providers import services
from app.services import metadata_resolution
from integrations import plex as plex_api
from integrations.plex_watchlist_push import (
    PUSH_MEDIA_TYPES,
    PlexTarget,
    PlexWatchlistPushError,
    cached_cloud_key,
    cloud_rating_key,
    item_page_url,
    remember_cloud_key_miss,
    resolve_target_item,
    target_from_item,
    target_from_metadata,
    toggle_watchlist,
    watchlist_state,
)

logger = logging.getLogger(__name__)


def _metadata_media_type(media_type: str) -> str:
    """Return the provider type that holds a route's title metadata.

    A season route carries the show's TMDB id and the Plex watchlist acts on
    shows as a whole, so its metadata comes from the show. Grouped anime is
    stored as a TV show by the TMDB provider, matching the tracking type.
    """
    if media_type == MediaTypes.SEASON.value:
        return MediaTypes.TV.value
    return metadata_resolution.get_tracking_media_type(
        media_type, source=Sources.TMDB.value
    )


def _resolve_target(media_type: str, media_id: int, user) -> PlexTarget:
    """Resolve the push target for this route, tracked or not.

    Discover pages open catalog titles that were never tracked, so there is no
    Item row to read identity from. In that case the panel uses TMDB metadata
    directly; the strict external-id matching in the service is unchanged, so
    an untracked title is no easier to mis-match than a tracked one.
    """
    item = resolve_target_item(Sources.TMDB.value, media_type, str(media_id))
    if item is not None:
        return target_from_item(item)
    with services.interactive_request_scope():
        metadata = services.get_media_metadata(
            _metadata_media_type(media_type),
            str(media_id),
            Sources.TMDB.value,
            user=user,
        )
    if not isinstance(metadata, dict) or not metadata.get("title"):
        msg = "TMDB returned no usable metadata for this title."
        raise PlexWatchlistPushError(msg)
    return target_from_metadata(media_type, media_id, metadata)


def _panel_context(media_type: str, media_id: int, state, error: str) -> dict:
    # The panel re-posts to the same route, like the Seerr panel does.
    plex_item_url = ""
    if state is not None and state.rating_key:
        plex_item_url = item_page_url(state.rating_key)
    return {
        "media_type": media_type,
        "media_id": media_id,
        "watchlist_state": state,
        "error": error,
        "plex_item_url": plex_item_url,
    }


@require_http_methods(["GET", "POST"])
def plex_watchlist(request, media_type: str, media_id: int):
    """Render or toggle the Plex watchlist panel for one title.

    Gated on the same grounds as the Seerr chip (TMDB titles the Plex
    integration understands) plus a connected Plex account: without one
    there is no watchlist to speak of, so the route 404s like any other
    unknown resource and cannot be reached by curl either.
    """
    user = request.user
    plex_account = getattr(user, "plex_account", None)
    if (
        not plex_account
        or not plex_account.plex_token
        or media_type not in PUSH_MEDIA_TYPES
    ):
        raise Http404

    error = ""
    state = None
    target = None
    try:
        target = _resolve_target(media_type, media_id, user)
    except Exception as exc:
        # HTMX does not swap 4xx/5xx responses, so a failure here would look
        # like a click that only dims the page. Always answer with a panel.
        logger.warning(
            "Plex watchlist could not resolve media_type=%s media_id=%s: %s",
            media_type,
            media_id,
            exception_summary(exc),
        )
        error = "Could not load this title's metadata. Try again shortly."

    if target is not None:
        try:
            if request.method == "POST":
                on_watchlist = toggle_watchlist(user, target)
                state = watchlist_state(user, target)
                # The toggle asked Plex to remove and re-read said it is still
                # there (or the reverse): surface it instead of lying.
                if state.on_watchlist != on_watchlist:
                    error = "Plex did not confirm the change. Try again shortly."
            else:
                state = watchlist_state(user, target)
        except PlexWatchlistPushError as exc:
            error = str(exc)
        except plex_api.PlexClientError as exc:
            # Plex tokens expire; the message is safe to show, the URL is not.
            error = str(exc) or "Plex could not be reached."
        except Exception:  # pragma: no cover - defensive; never break a detail render
            logger.exception("Unexpected Plex watchlist error")
            error = "Unexpected Plex error."

    return render(
        request,
        "integrations/plex_watchlist_panel.html",
        _panel_context(media_type, media_id, state, error),
    )


@require_GET
def plex_extras(request, media_type: str, media_id: int):
    """HTMX fragment: the deferred Plex link for the detail links popup.

    Plex's cloud rating key is not part of TMDB metadata, so resolving it means
    a catalog search. Doing that on the render path would put a Plex request in
    front of every detail page, so the chip is resolved after the page renders
    and swapped into the "External links" section, the same pattern as the
    Rotten Tomatoes extras. An unresolved or unsupported title leaves the slot
    empty without failing the page.
    """
    user = request.user
    plex_account = getattr(user, "plex_account", None)
    plex_link = None
    if plex_account and plex_account.plex_token and media_type in PUSH_MEDIA_TYPES:
        try:
            rating_key = cached_cloud_key(Sources.TMDB.value, media_type, media_id)
            if rating_key is None:
                target = _resolve_target(media_type, media_id, user)
                rating_key = cloud_rating_key(
                    target, plex_account.plex_token, user=user
                )
            if rating_key:
                plex_link = _build_detail_link_entry(
                    "Plex Discover", item_page_url(rating_key), "plexdiscover"
                )
        except PlexWatchlistPushError as exc:
            # A definitive no-match is worth remembering so the title does not
            # re-search the catalog on every page load. Transient Plex errors
            # are not cached: one outage must not hide the link for everyone.
            remember_cloud_key_miss(Sources.TMDB.value, media_type, media_id)
            logger.warning(
                "Plex link unavailable for media_type=%s media_id=%s: %s",
                media_type,
                media_id,
                exception_summary(exc),
            )
        except plex_api.PlexClientError as exc:
            logger.warning(
                "Plex link lookup failed for media_type=%s media_id=%s: %s",
                media_type,
                media_id,
                exception_summary(exc),
            )
        except Exception:  # pragma: no cover - never break the links popup
            logger.exception("Unexpected Plex link error")

    return render(
        request,
        "integrations/plex_extras.html",
        {"plex_link": plex_link},
    )
