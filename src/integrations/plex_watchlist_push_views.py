"""The Plex watchlist panel on media detail pages.

Renders the modal body opened by the Plex chip in the detail action row and
toggles the title on the connected account's Plex watchlist. Resolution and
toggling live in ``integrations.plex_watchlist_push``; this view only wires
the request to it and keeps Plex failures inside the panel, the same way the
Seerr request modal contains its own errors (#2087 pattern).
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace

from django.contrib.auth.decorators import login_not_required
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_http_methods

from app import helpers
from app.detail_builders import _build_detail_link_entry
from app.log_safety import exception_summary
from app.models import Item, MediaTypes, Sources
from app.providers import services, tmdb
from app.services import metadata_resolution
from integrations import plex as plex_api
from integrations.plex_watchlist_push import (
    PUSH_MEDIA_TYPES,
    PlexTarget,
    PlexWatchlistPushError,
    cached_cloud_key,
    cloud_rating_key,
    item_page_url,
    remember_cached_cloud_key,
    remember_cloud_key_miss,
    resolve_target_item,
    target_from_item,
    target_from_metadata,
    toggle_watchlist,
    watchlist_state,
)

logger = logging.getLogger(__name__)


def _supports_plex(source: str, media_type: str) -> bool:
    """Return whether this route can resolve to a Plex catalog title."""
    if source == Sources.TMDB.value:
        return media_type in PUSH_MEDIA_TYPES
    # A MAL anime row carries no TMDB/IMDb ids of its own, but Plex's catalog
    # is identified by them, so the route resolves through Floppy's anime map.
    return source == Sources.MAL.value and media_type == MediaTypes.ANIME.value


def _normalized_title(value: object) -> str:
    """Fold a title to letters and digits for an exact comparison."""
    return re.sub(r"[\W_]+", " ", str(value or "").lower(), flags=re.UNICODE).strip()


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


def _resolve_mal_anime_target(media_type: str, media_id: int, user) -> PlexTarget:
    """Resolve a MAL anime route to Plex's TMDB identity.

    Plex's catalog is keyed by external ids; a MAL row has none of its own, so
    the route goes through the same MAL→TMDB mapping the metadata overlay uses.
    When the pinned mapping has no entry (new or obscure titles), an exact,
    unique TMDB title match is used instead; ambiguity refuses rather than
    guesses. The resolved identity stays transient — the Plex match is still
    proven against Plex's own external GUIDs.
    """
    if media_type != MediaTypes.ANIME.value:
        msg = "Plex can only match anime routes through their anime identity."
        raise PlexWatchlistPushError(msg)

    item = Item.objects.filter(
        source=Sources.MAL.value,
        media_type=MediaTypes.ANIME.value,
        media_id=str(media_id),
    ).first()
    identity = metadata_resolution.resolve_mal_tmdb_identity(media_id)
    if identity is None:
        identity = _tmdb_identity_from_title(media_type, media_id, user)
    if identity is None:
        msg = "Plex could not identify this anime: no exact TMDB match."
        raise PlexWatchlistPushError(msg)

    with services.interactive_request_scope():
        metadata = services.get_media_metadata(
            identity.media_type,
            identity.media_id,
            Sources.TMDB.value,
            user=user,
        )
    if not isinstance(metadata, dict) or not metadata.get("title"):
        msg = "TMDB returned no usable metadata for this anime."
        raise PlexWatchlistPushError(msg)

    target = target_from_metadata(
        identity.media_type,
        identity.media_id,
        metadata,
        source=Sources.TMDB.value,
    )
    external_ids = dict(target.external_ids)
    external_ids["tmdb_id"] = str(identity.media_id)
    if identity.tvdb_id:
        external_ids.setdefault("tvdb_id", identity.tvdb_id)
    if identity.imdb_id:
        external_ids.setdefault("imdb_id", identity.imdb_id)
    # Keep the MAL row as the cache sink: it is the item the collection entry
    # and the watchlist ledger point at, even though the ids are TMDB's.
    return replace(target, external_ids=external_ids, cache_item=item)


def _tmdb_identity_from_title(media_type: str, media_id: int, user):
    """Return a unique exact TMDB identity for a MAL title, or None.

    Only accepts a single exact, folded title match across movies and shows;
    a year disagreement beyond one year, or a second exact match, refuses.
    """
    with services.interactive_request_scope():
        mal_metadata = services.get_media_metadata(
            MediaTypes.ANIME.value,
            str(media_id),
            Sources.MAL.value,
            user=user,
        )
    if not isinstance(mal_metadata, dict):
        return None
    title = str(mal_metadata.get("title") or "")
    wanted = _normalized_title(title)
    if not wanted:
        return None
    release = helpers.extract_release_datetime(mal_metadata)
    wanted_year = release.year if release else None

    matches: list[metadata_resolution.AnimeTMDBIdentity] = []
    for tmdb_type in (MediaTypes.TV.value, MediaTypes.MOVIE.value):
        try:
            results = tmdb.search(tmdb_type, title, 1)
        except Exception:
            logger.warning(
                "TMDB search failed for anime media_id=%s type=%s",
                media_id,
                tmdb_type,
                exc_info=True,
            )
            continue
        for row in results.get("results") or []:
            names = {
                _normalized_title(row.get(field))
                for field in ("title", "original_title", "localized_title")
            }
            if wanted not in names:
                continue
            year = row.get("year")
            if wanted_year and year and abs(int(year) - int(wanted_year)) > 1:
                continue
            matches.append(
                metadata_resolution.AnimeTMDBIdentity(
                    media_id=str(row["media_id"]), media_type=tmdb_type
                )
            )
    if len(matches) == 1:
        return matches[0]
    return None


def _resolve_target(
    media_type: str,
    media_id: int,
    user,
    source: str = Sources.TMDB.value,
) -> PlexTarget:
    """Resolve the push target for this route, tracked or not.

    Discover pages open catalog titles that were never tracked, so there is no
    Item row to read identity from. In that case the panel uses TMDB metadata
    directly; the strict external-id matching in the service is unchanged, so
    an untracked title is no easier to mis-match than a tracked one.
    """
    if source != Sources.TMDB.value:
        return _resolve_mal_anime_target(media_type, media_id, user)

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


def _panel_context(
    media_type: str, media_id: int, state, error: str, source: str
) -> dict:
    # The panel re-posts to the same route, like the Seerr panel does.
    plex_item_url = ""
    if state is not None and state.rating_key:
        plex_item_url = item_page_url(state.rating_key)
    return {
        "media_type": media_type,
        "media_id": media_id,
        "source": source,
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
    source = request.GET.get("source") or Sources.TMDB.value
    if (
        not plex_account
        or not plex_account.plex_token
        or not _supports_plex(source, media_type)
    ):
        raise Http404

    error = ""
    state = None
    target = None
    try:
        target = _resolve_target(media_type, media_id, user, source)
    except PlexWatchlistPushError as exc:
        # A definitive resolution failure (e.g. an anime with no TMDB identity)
        # carries its own reason; show it instead of a generic metadata error.
        # HTMX does not swap 4xx/5xx responses, so a failure here would look
        # like a click that only dims the page. Always answer with a panel.
        logger.warning(
            "Plex watchlist could not resolve media_type=%s media_id=%s source=%s: %s",
            media_type,
            media_id,
            source,
            exception_summary(exc),
        )
        error = str(exc) or "Could not load this title's metadata. Try again shortly."
    except Exception as exc:
        # A transient failure (metadata provider unreachable) gets the generic
        # message, the same as any other render failure.
        logger.warning(
            "Plex watchlist could not resolve media_type=%s media_id=%s source=%s: %s",
            media_type,
            media_id,
            source,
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
        _panel_context(media_type, media_id, state, error, source),
    )


@login_not_required
@require_GET
def plex_extras(request, media_type: str, media_id: int):
    """HTMX fragment: the deferred Plex link for the detail links popup.

    Plex's cloud rating key is not part of TMDB metadata, so resolving it means
    a catalog search. Doing that on the render path would put a Plex request in
    front of every detail page, so the chip is resolved after the page renders
    and swapped into the "External links" section, the same pattern as the
    Rotten Tomatoes extras. An unresolved or unsupported title leaves the slot
    empty without failing the page.

    The chip is a public catalog link: it renders for logged-out visitors too.
    A connected account still wins because the cheapest-first lookup reuses
    cached identity (item key, watchlist ledger, server copy) before the
    catalog search, and the search itself needs no account.
    """
    user = request.user if request.user.is_authenticated else None
    plex_account = getattr(user, "plex_account", None)
    source = request.GET.get("source") or Sources.TMDB.value
    token = plex_account.plex_token if plex_account and plex_account.plex_token else ""
    plex_link = None
    if _supports_plex(source, media_type):
        try:
            rating_key = cached_cloud_key(source, media_type, media_id)
            if rating_key is None:
                target = _resolve_target(media_type, media_id, user, source)
                rating_key = cloud_rating_key(target, token, user=user)
                # A MAL anime route resolves through TMDB, so its key would
                # otherwise only be cached under the TMDB identity. Remember
                # the route too, so the anime page can render the chip inline.
                remember_cached_cloud_key(source, media_type, media_id, rating_key)
            if rating_key:
                plex_link = _build_detail_link_entry(
                    "Plex Discover", item_page_url(rating_key), "plexdiscover"
                )
        except PlexWatchlistPushError as exc:
            # A definitive no-match is worth remembering so the title does not
            # re-search the catalog on every page load. Transient Plex errors
            # are not cached: one outage must not hide the link for everyone.
            remember_cloud_key_miss(source, media_type, media_id)
            logger.warning(
                "Plex link unavailable for media_type=%s media_id=%s source=%s: %s",
                media_type,
                media_id,
                source,
                exception_summary(exc),
            )
        except plex_api.PlexClientError as exc:
            logger.warning(
                "Plex link lookup failed for media_type=%s media_id=%s source=%s: %s",
                media_type,
                media_id,
                source,
                exception_summary(exc),
            )
        except Exception:  # pragma: no cover - never break the links popup
            logger.exception("Unexpected Plex link error")

    return render(
        request,
        "integrations/plex_extras.html",
        {"plex_link": plex_link},
    )
