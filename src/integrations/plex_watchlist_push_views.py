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
from django.views.decorators.http import require_http_methods

from app.models import Sources
from integrations import plex as plex_api
from integrations.plex_watchlist_push import (
    PUSH_MEDIA_TYPES,
    PlexWatchlistPushError,
    resolve_target_item,
    toggle_watchlist,
    watchlist_state,
)

logger = logging.getLogger(__name__)

PLEX_WATCHLIST_PAGE_URL = "https://app.plex.tv/desktop/#!/section/watchlist"


def _panel_context(item, media_type: str, media_id: int, state, error: str) -> dict:
    # The panel re-posts to the same route, like the Seerr panel does.
    return {
        "media_type": media_type,
        "media_id": media_id,
        "watchlist_state": state,
        "error": error,
        "watchlist_page_url": PLEX_WATCHLIST_PAGE_URL,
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

    item = resolve_target_item(Sources.TMDB.value, media_type, str(media_id))
    if item is None:
        raise Http404

    error = ""
    state = None
    try:
        if request.method == "POST":
            on_watchlist = toggle_watchlist(user, item)
            state = watchlist_state(user, item)
            # The toggle asked Plex to remove and re-read said it is still
            # there (or the reverse): surface it instead of lying.
            if state.on_watchlist != on_watchlist:
                error = "Plex did not confirm the change. Try again shortly."
        else:
            state = watchlist_state(user, item)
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
        _panel_context(item, media_type, media_id, state, error),
    )
