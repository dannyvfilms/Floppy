"""Read a person's public listens from listenbrainz.org.

Receive-only and tokenless: a username's listens are public, and nothing here
submits to ListenBrainz.
"""

import time
from urllib.parse import quote

import requests

API_BASE = "https://api.listenbrainz.org/1"
USER_AGENT = "Floppy/1.0 (https://github.com/dannyvfilms/Floppy)"
# The most the listens endpoint returns in one reply.
PAGE_SIZE = 1000
MAX_ATTEMPTS = 3
MAX_RATE_LIMIT_WAIT_SECONDS = 60


class ListenBrainzAPIError(Exception):
    """A request to ListenBrainz failed."""


class ListenBrainzUserNotFoundError(ListenBrainzAPIError):
    """ListenBrainz has no user with this name."""


def _wait_seconds(response, attempt):
    """Return how long ListenBrainz asked us to wait."""
    header = response.headers.get("X-RateLimit-Reset-In") if response is not None else None
    try:
        seconds = int(header)
    except (TypeError, ValueError):
        seconds = 2**attempt
    return min(max(seconds, 1), MAX_RATE_LIMIT_WAIT_SECONDS)


def get_listens(username, *, min_ts=None, max_ts=None, count=PAGE_SIZE):
    """Return one page of listens, newest first.

    `min_ts` gives the oldest listens strictly after it, `max_ts` the newest
    strictly before it. ListenBrainz refuses both at once.
    """
    params = {"count": count}
    if min_ts is not None:
        params["min_ts"] = min_ts
    elif max_ts is not None:
        params["max_ts"] = max_ts
    url = f"{API_BASE}/user/{quote(username, safe='')}/listens"

    for attempt in range(1, MAX_ATTEMPTS + 1):
        response = None
        try:
            response = requests.get(
                url, params=params, headers={"User-Agent": USER_AGENT}, timeout=30
            )
            if response.status_code == requests.codes.not_found:
                msg = f"ListenBrainz has no user named {username}."
                raise ListenBrainzUserNotFoundError(msg)
            response.raise_for_status()
            return response.json()["payload"]["listens"]
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            if attempt == MAX_ATTEMPTS:
                status = getattr(response, "status_code", None)
                msg = f"ListenBrainz did not answer (status {status})."
                raise ListenBrainzAPIError(msg) from error
            time.sleep(_wait_seconds(response, attempt))
    return []
