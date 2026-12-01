"""The Plex watchlist panel on media detail pages.

Renders the modal body opened by the Plex chip in the detail action row and
toggles the title on the connected account's Plex watchlist. Resolution and
toggling live in ``integrations.plex_watchlist_push``; this view only wires
the request to it and keeps Plex failures inside the panel, the same way the
Seerr request modal contains its own errors (#2087 pattern).
"""

from __future__ import annotations

import logging
from urllib.parse import quote

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from app.log_safety import exception_summary
from app.models import MediaTypes, Sources
from app.providers import services
from app.services import metadata_resolution
from integrations import plex as plex_api
from integrations.plex_watchlist_push import (
    PUSH_MEDIA_TYPES,
    PlexTarget,
    PlexWatchlistPushError,
    resolve_target_item,
    target_from_item,
    target_from_metadata,
    toggle_watchlist,
    watchlist_state,
)

logger = logging.getLogger(__name__)

# Plex Web's Discover page deep link: the cloud rating key is the last segment
# of the item's plex:// GUID, not a server library key.
PLEX_ITEM_PAGE_URL = (
    "https://app.plex.tv/desktop/#!/provider/tv.plex.provider.discover/details"
    "?key=%2Flibrary%2Fmetadata%2F{rating_key}"
)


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
        plex_item_url = PLEX_ITEM_PAGE_URL.format(
            rating_key=quote(str(state.rating_key), safe="")
        )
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
