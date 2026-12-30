"""Last.fm API client for fetching user scrobbles."""

import logging
import random
import time
from dataclasses import dataclass
from typing import Any

import requests
from django.utils.translation import gettext_noop

from app.providers import credentials

logger = logging.getLogger(__name__)

LASTFM_API_BASE = "https://ws.audioscrobbler.com/2.0/"
USER_AGENT = "Floppy/1.0 (https://github.com/dannyvfilms/Floppy)"

# Last.fm API error codes: https://www.last.fm/api/errorcodes
LASTFM_ERROR_RATE_LIMIT_EXCEEDED = 29
LASTFM_ERROR_INVALID_USER = 6
# Invalid API key, suspended API key.
LASTFM_AUTH_ERROR_CODES = {10, 26}
LASTFM_AUTH_MESSAGE = gettext_noop(
    "Last.fm did not accept an API key. Last.fm requires a key whose owner has "
    "Last.fm Pro."
)


class LastFMAPIError(Exception):
    """Base exception for Last.fm API errors."""


class LastFMRateLimitError(LastFMAPIError):
    """Raised when rate limit is exceeded (error code 29)."""


class LastFMClientError(LastFMAPIError):
    """Raised for client errors (invalid user, etc.)."""


class LastFMAuthError(LastFMAPIError):
    """Raised when there is no usable API key."""


@dataclass
class LastFMRecentTracksResult:
    """Structured response for paginated recent-track fetches."""

    tracks: list[dict[str, Any]]
    pages_fetched: int
    total_pages: int
    complete: bool
    interrupted: bool = False
    max_seen_uts: int | None = None


def _error_code(response) -> int | None:
    """Return the Last.fm error code of a response, if it carries one."""
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload.get("error") if isinstance(payload, dict) else None


def _make_api_request(method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Make a request to Last.fm API with rate limit handling."""
    api_key = credentials.get("lastfm", "api_key")
    if not api_key:
        raise LastFMAuthError(LASTFM_AUTH_MESSAGE)

    # Add required parameters
    params["method"] = method
    params["api_key"] = api_key
    params["format"] = "json"

    url = LASTFM_API_BASE
    headers = {"User-Agent": USER_AGENT}

    max_retries = 3
    retry_delay = 1

    for attempt in range(max_retries):
        try:
            start_time = time.time()
            response = requests.get(url, params=params, headers=headers, timeout=10)
            duration = time.time() - start_time

            # Log request metadata (not full payload)
            logger.debug(
                "Last.fm API request: method=%s, status=%s, duration=%.2fs, params_keys=%s",
                method,
                response.status_code,
                duration,
                list(params.keys()),
            )

            # Retrying a refused key cannot help. The error code arrives with
            # a 403, so read it before raise_for_status.
            if response.status_code in (401, 403) or (
                _error_code(response) in LASTFM_AUTH_ERROR_CODES
            ):
                raise LastFMAuthError(LASTFM_AUTH_MESSAGE)

            response.raise_for_status()
            data = response.json()

            # Check for API errors in response
            if "error" in data:
                error_code = data.get("error")
                error_message = data.get("message", "Unknown error")

                logger.warning(
                    "Last.fm API error: code=%s, message=%s, method=%s",
                    error_code,
                    error_message,
                    method,
                )

                # Handle rate limit specifically
                if error_code == LASTFM_ERROR_RATE_LIMIT_EXCEEDED:
                    if attempt < max_retries - 1:
                        # Exponential backoff with jitter
                        delay = retry_delay * (2**attempt) + random.uniform(0, 1)  # noqa: S311  # sampling/jitter only, not cryptographic
                        logger.info(
                            "Rate limit exceeded, retrying after %.2fs (attempt %d/%d)",
                            delay,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(delay)
                        retry_delay = delay
                        continue
                    msg = f"Rate limit exceeded: {error_message}"
                    raise LastFMRateLimitError(msg)

                # Handle invalid user (code 6)
                if error_code == LASTFM_ERROR_INVALID_USER:
                    msg = f"User not found: {error_message}"
                    raise LastFMClientError(msg)

                # Other errors
                msg = f"API error {error_code}: {error_message}"
                raise LastFMAPIError(msg)

        except requests.exceptions.RequestException as e:
            logger.exception("Last.fm API request failed")
            if attempt < max_retries - 1:
                delay = retry_delay * (2**attempt) + random.uniform(0, 1)  # noqa: S311  # sampling/jitter only, not cryptographic
                time.sleep(delay)
                retry_delay = delay
                continue
            msg = f"Request failed: {e}"
            raise LastFMAPIError(msg) from e
        else:
            return data

    msg = "Max retries exceeded"
    raise LastFMAPIError(msg)


def get_recent_tracks(
    username: str,
    from_timestamp_uts: int | None = None,
    to_timestamp_uts: int | None = None,
    limit: int = 200,
    page: int = 1,
    extended: int = 1,
) -> dict[str, Any]:
    """Fetch recent tracks for a user.

    Args:
        username: Last.fm username
        from_timestamp_uts: Unix timestamp (seconds) to fetch tracks from (optional)
        to_timestamp_uts: Unix timestamp (seconds) upper bound for fetches (optional)
        limit: Maximum tracks per page (max 200)
        page: Page number (1-indexed)
        extended: Include extended metadata (1 = yes, 0 = no)

    Returns:
        Dict with 'recenttracks' key containing track list and '@attr' metadata

    Raises:
        LastFMAPIError: For API errors
        LastFMRateLimitError: For rate limit errors
        LastFMClientError: For client errors (invalid user)
    """
    params: dict[str, Any] = {
        "user": username,
        "limit": min(limit, 200),  # Enforce max limit
        "page": page,
        "extended": extended,
    }

    if from_timestamp_uts is not None:
        params["from"] = from_timestamp_uts
    if to_timestamp_uts is not None:
        params["to"] = to_timestamp_uts

    return _make_api_request("user.getRecentTracks", params)


def get_recent_tracks_window(
    username: str,
    from_timestamp_uts: int | None = None,
    to_timestamp_uts: int | None = None,
    extended: int = 1,
    page_start: int = 1,
    max_pages: int | None = None,
) -> LastFMRecentTracksResult:
    """Fetch a recent-track window for a user, handling pagination.

    Args:
        username: Last.fm username
        from_timestamp_uts: Unix timestamp (seconds) to fetch tracks from (optional)
        to_timestamp_uts: Unix timestamp (seconds) upper bound for fetches (optional)
        extended: Include extended metadata (1 = yes, 0 = no)
        page_start: Page number to begin fetching from
        max_pages: Maximum number of pages to fetch in this call

    Returns:
        Structured page result with completion metadata

    Raises:
        LastFMAPIError: For API errors
        LastFMRateLimitError: For rate limit errors
        LastFMClientError: For client errors (invalid user)
    """
    all_tracks = []
    page = max(page_start, 1)
    total_pages = None
    pages_fetched = 0
    complete = True
    interrupted = False
    max_seen_uts = None

    while True:
        try:
            data = get_recent_tracks(
                username=username,
                from_timestamp_uts=from_timestamp_uts,
                to_timestamp_uts=to_timestamp_uts,
                limit=200,
                page=page,
                extended=extended,
            )

            recenttracks = data.get("recenttracks", {})
            tracks = recenttracks.get("track", [])

            # Handle single track (API returns dict) vs multiple tracks (list)
            if isinstance(tracks, dict):
                tracks = [tracks]

            # Get pagination info
            attr = recenttracks.get("@attr", {})
            if total_pages is None:
                total_pages = int(attr.get("totalPages", 1))
                logger.debug(
                    "Last.fm pagination: total_pages=%d, username=%s",
                    total_pages,
                    username,
                )

            all_tracks.extend(tracks)
            pages_fetched += 1

            for track in tracks:
                date_attr = track.get("date", {})
                date_uts = date_attr.get("uts")
                if not date_uts:
                    continue
                try:
                    track_timestamp = int(date_uts)
                except (TypeError, ValueError):
                    continue
                if max_seen_uts is None or track_timestamp > max_seen_uts:
                    max_seen_uts = track_timestamp

            # Check if we've fetched all pages
            current_page = int(attr.get("page", page))
            if current_page >= total_pages or not tracks:
                break

            if max_pages is not None and pages_fetched >= max_pages:
                complete = False
                break

            page += 1

            # Small delay between pages to be respectful
            time.sleep(0.2)

        except LastFMRateLimitError:
            # Re-raise rate limit errors immediately
            raise
        except Exception:
            logger.exception("Error fetching page %d for user %s", page, username)
            # If we got some tracks, return what we have
            if all_tracks:
                logger.warning(
                    "Returning partial results (%d tracks) due to error",
                    len(all_tracks),
                )
                complete = False
                interrupted = True
                break
            raise

    logger.info(
        "Fetched %d tracks across %d pages for user %s (complete=%s)",
        len(all_tracks),
        pages_fetched,
        username,
        complete,
    )

    return LastFMRecentTracksResult(
        tracks=all_tracks,
        pages_fetched=pages_fetched,
        total_pages=total_pages or 1,
        complete=complete,
        interrupted=interrupted,
        max_seen_uts=max_seen_uts,
    )


def get_all_recent_tracks(
    username: str,
    from_timestamp_uts: int | None = None,
    to_timestamp_uts: int | None = None,
    extended: int = 1,
) -> list[dict[str, Any]]:
    """Fetch all recent tracks for a user (handles pagination)."""
    result = get_recent_tracks_window(
        username=username,
        from_timestamp_uts=from_timestamp_uts,
        to_timestamp_uts=to_timestamp_uts,
        extended=extended,
    )
    return result.tracks
