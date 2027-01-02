"""Helpers for interacting with the Plex APIs."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from typing import Any
from urllib.parse import quote_plus

import requests
from defusedxml import ElementTree
from django.conf import settings
from requests import RequestException

from app.helpers import coerce_int as _coerce_int
from app.log_safety import exception_summary, safe_url
from integrations.safe_fetch import send_to_self_hosted

logger = logging.getLogger(__name__)


class PlexClientError(Exception):
    """Base Plex API error."""


class PlexAuthError(PlexClientError):
    """Raised when Plex authentication fails or a token is invalid."""


def _headers(token: str | None = None) -> dict[str, str]:
    """Return common Plex headers."""
    headers = {
        "Accept": "application/json",
        "X-Plex-Product": settings.PLEX_PRODUCT,
        "X-Plex-Version": settings.PLEX_PLATFORM_VERSION,
        "X-Plex-Platform": settings.PLEX_PLATFORM,
        "X-Plex-Device": settings.PLEX_DEVICE,
        "X-Plex-Client-Identifier": settings.PLEX_CLIENT_IDENTIFIER,
    }
    if token:
        headers["X-Plex-Token"] = token
    return headers


def create_pin() -> dict[str, Any]:
    """Create a Plex pin for the OAuth-style auth flow."""
    response = requests.post(
        "https://plex.tv/api/v2/pins",
        headers=_headers(),
        params={"strong": "true"},
        timeout=10,
    )
    _raise_for_auth(response)
    data = _parse_response(response)

    pin_id = data.get("id") or data.get("pin_id") or data.get("pin", {}).get("id")
    code = data.get("code") or data.get("pin", {}).get("code")

    if not pin_id or not code:
        msg = "Unexpected response when creating Plex pin"
        raise PlexClientError(msg)

    return {"id": pin_id, "code": code}


def build_auth_url(code: str, redirect_uri: str) -> str:
    """Return the Plex auth URL for the pin."""
    encoded_redirect = quote_plus(redirect_uri)
    query = (
        f"clientID={settings.PLEX_CLIENT_IDENTIFIER}"
        f"&code={code}"
        f"&context%5Bdevice%5D%5Bproduct%5D={settings.PLEX_PRODUCT}"
        f"&context%5Bdevice%5D%5Bplatform%5D={settings.PLEX_PLATFORM}"
        f"&context%5Bdevice%5D%5Bdevice%5D={settings.PLEX_DEVICE}"
        f"&forwardUrl={encoded_redirect}"
    )
    return f"https://app.plex.tv/auth#?{query}"


def poll_pin(pin_id: str) -> str:
    """Poll the Plex pin endpoint to exchange for an auth token."""
    response = requests.get(
        f"https://plex.tv/api/v2/pins/{pin_id}",
        headers=_headers(),
        timeout=10,
    )
    _raise_for_auth(response)

    data = _parse_response(response)
    token = data.get("authToken") or data.get("auth_token") or data.get("token")

    if not token:
        msg = "Plex did not return an authentication token"
        raise PlexAuthError(msg)

    return token


def fetch_account(token: str) -> dict[str, Any]:
    """Fetch Plex account details for the given token."""
    response = requests.get(
        "https://plex.tv/api/v2/user",
        headers=_headers(token),
        timeout=10,
    )
    _raise_for_auth(response)

    data = _parse_response(response)
    user = data.get("user") or data

    username = (
        user.get("username")
        or user.get("title")
        or user.get("friendlyName")
        or user.get("email")
    )

    return {
        "username": username,
        "id": user.get("id") or user.get("uuid"),
    }


def list_users(token: str) -> list[dict[str, Any]]:
    """Return Plex users available to the account (home + shared)."""
    users: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_user(user: dict[str, Any]) -> None:
        account_id = (
            user.get("id")
            or user.get("uuid")
            or user.get("account_id")
            or user.get("accountID")
        )
        if not account_id:
            return
        account_id = str(account_id)
        if account_id in seen:
            return
        seen.add(account_id)
        users.append(user)

    # Home users (JSON)
    try:
        response = requests.get(
            "https://plex.tv/api/v2/home/users",
            headers=_headers(token),
            timeout=10,
        )
        _raise_for_auth(response)
        payload = response.json()
        for user in _extract_users_payload(payload):
            if isinstance(user, dict):
                add_user(user)
    except (RequestException, ValueError) as exc:
        logger.debug("Could not fetch Plex home users: %s", exception_summary(exc))

    # Shared users (XML or JSON)
    try:
        response = requests.get(
            "https://plex.tv/api/users",
            headers=_headers(token),
            timeout=10,
        )
        _raise_for_auth(response)

        content_type = response.headers.get("Content-Type", "")
        if "json" in content_type:
            payload = response.json()
            for user in _extract_users_payload(payload):
                if isinstance(user, dict):
                    add_user(user)
        else:
            root = ElementTree.fromstring(response.text or "")
            for node in root.findall("User"):
                add_user(dict(node.attrib))
    except (RequestException, ValueError, ElementTree.ParseError) as exc:
        logger.debug("Could not fetch Plex users: %s", exception_summary(exc))

    return users


def list_resources(token: str) -> list[dict[str, Any]]:
    """Return Plex server resources for the account."""
    response = requests.get(
        "https://plex.tv/api/resources",
        headers=_headers(token),
        params={"includeHttps": 1, "includeRelay": 1},
        timeout=15,
        verify=settings.PLEX_SSL_VERIFY,
    )
    _raise_for_auth(response)

    content = response.text or ""
    try:
        return _parse_resources_xml(content, fallback_token=token)
    except ElementTree.ParseError as exc:  # pragma: no cover - defensive
        logger.warning("Failed to parse Plex resources XML: %s", exception_summary(exc))
        return []


def list_sections(token: str, resources=None) -> list[dict[str, Any]]:
    """Return all accessible library sections for the account.

    Pass ``resources`` to list only those servers.

    Bounded by PLEX_SECTIONS_TIMEOUT_BUDGET so an unreachable server can't
    stall the caller for N servers x M connections x per-connection timeout.
    """
    sections: list[dict[str, Any]] = []
    seen = set()
    deadline = time.monotonic() + settings.PLEX_SECTIONS_TIMEOUT_BUDGET

    for server in list_resources(token) if resources is None else resources:
        if time.monotonic() >= deadline:
            logger.info(
                "Plex section refresh time budget exceeded; stopping early",
            )
            break

        for section in _sections_from_best_connection(server, token, deadline):
            key = (section.get("id"), section.get("machine_identifier"))
            if key in seen:
                continue
            seen.add(key)
            sections.append(section)

    return sections


def _sections_from_best_connection(
    server: dict[str, Any],
    token: str,
    deadline: float,
) -> list[dict[str, Any]]:
    """Return a server's sections over the most direct connection that answers.

    Every connection is tried at once and read in preference order, so an
    unreachable local address costs one connect timeout and cannot use up the
    budget before the remote and relay addresses have had their turn.
    """
    connections = [
        connection
        for connection in _sorted_connections(server.get("connections", []))
        if connection.get("uri")
    ]
    if not connections:
        return []

    server_token = server.get("access_token") or token
    pool = ThreadPoolExecutor(max_workers=len(connections))
    try:
        attempts = [
            (
                connection["uri"],
                pool.submit(
                    _fetch_sections_from_connection,
                    connection,
                    server,
                    server_token,
                ),
            )
            for connection in connections
        ]
        for uri, attempt in attempts:
            try:
                sections = attempt.result(
                    timeout=max(0, deadline - time.monotonic()),
                )
            except (PlexClientError, TimeoutError) as exc:
                logger.info(
                    "Skipping Plex connection %s for %s: %s",
                    safe_url(uri),
                    server.get("name"),
                    exception_summary(exc),
                )
                continue
            if sections:
                return sections
        return []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def use_direct_connections(account, resources) -> list[dict[str, Any]]:
    """Move an account's cached sections off a less direct connection.

    Sections keep the address they were listed through, so an account stored on
    a relay or internet address stays there until it is listed again. That only
    happens when plex.tv advertises something more direct for that server.
    """
    sections = account.sections or []
    ranks = {}
    best = {}
    for resource in resources:
        machine = resource.get("machine_identifier")
        for connection in resource.get("connections") or []:
            rank = _connection_rank(connection)[:2]
            ranks[(machine, connection.get("uri"))] = rank
            best[machine] = min(rank, best.get(machine, rank))

    def is_indirect(section):
        machine = section.get("machine_identifier")
        rank = ranks.get((machine, section.get("uri")))
        return rank is not None and rank > best[machine]

    if not any(is_indirect(section) for section in sections):
        return sections

    try:
        fresh = list_sections(account.plex_token)
    except PlexClientError as exc:
        logger.info("Keeping cached Plex connections: %s", exception_summary(exc))
        return sections

    # A server that did not answer keeps what was cached for it.
    answered = {section.get("machine_identifier") for section in fresh}
    merged = fresh + [
        section
        for section in sections
        if section.get("machine_identifier") not in answered
    ]
    if merged != sections:
        account.store_sections(merged)
    return account.sections


def fetch_watchlist(
    token: str,
    start: int = 0,
    size: int = 100,
) -> tuple[list[dict[str, Any]], int]:
    """Fetch a page of Plex Discover watchlist items."""
    params = {
        "includeCollections": 1,
        "includeExternalMedia": 1,
        "X-Plex-Container-Start": start,
        "X-Plex-Container-Size": size,
    }

    try:
        response = requests.get(
            "https://discover.provider.plex.tv/library/sections/watchlist/all",
            headers=_headers(token),
            params=params,
            timeout=20,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    _raise_for_auth(response)

    content_type = response.headers.get("Content-Type", "")
    if "json" not in content_type:
        msg = "Unexpected Plex watchlist response format"
        raise PlexClientError(msg)

    payload = response.json()
    container = payload.get("MediaContainer") or payload
    entries = _extract_watchlist_entries(container)
    total = (
        container.get("totalSize")
        or container.get("size")
        or container.get("MetadataCount")
        or len(entries)
    )
    return entries, _coerce_int(total, len(entries))


def fetch_watchlist_metadata(token: str, rating_key: str) -> dict[str, Any]:
    """Fetch the full Discover metadata payload for a watchlist item."""
    try:
        response = requests.get(
            f"https://discover.provider.plex.tv/library/metadata/{rating_key}",
            headers=_headers(token),
            timeout=20,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    _raise_for_auth(response)

    content_type = response.headers.get("Content-Type", "")
    if "json" not in content_type:
        msg = "Unexpected Plex watchlist metadata response format"
        raise PlexClientError(msg)

    payload = response.json()
    container = payload.get("MediaContainer") or payload
    metadata = container.get("Metadata")
    if not isinstance(metadata, list) or not metadata:
        msg = "Plex watchlist metadata payload was empty"
        raise PlexClientError(msg)

    return metadata[0]


def fetch_cloud_metadata(token: str, rating_key: str) -> dict[str, Any]:
    """Fetch a catalog title's full metadata, including its external GUIDs.

    Catalog *search* results carry only a ``plex://`` guid, so the external
    ids needed to identify a title without guessing live here. This is the
    same endpoint the watchlist importer already uses, under a name that does
    not imply the item is watchlisted.
    """
    return fetch_watchlist_metadata(token, rating_key)


WATCHLIST_ACTIONS_URL = "https://discover.provider.plex.tv/actions"
METADATA_PROVIDER_URL = "https://metadata.provider.plex.tv"


CLOUD_SEARCH_URL = "https://discover.provider.plex.tv/library/search"
CLOUD_SEARCH_TYPES = {"movie": "movies", "show": "tv"}


def search_cloud_items(
    token: str, query: str, *, kind: str = "", limit: int = 10
) -> list[dict[str, Any]]:
    """Search the Plex catalog (Discover) by title.

    ``kind`` is a Plex push type (``movie``/``show``) mapped to the required
    ``searchTypes`` param; without it Plex rejects the request. Rows arrive
    nested as ``SearchResults[].SearchResult[].Metadata``. A title the user's
    servers do not own still resolves here, because this is Plex's cloud
    catalog, not a library section. Plex will happily answer a query with
    loosely related titles, so callers must match candidates themselves.
    """
    params: dict[str, Any] = {
        "query": query,
        "limit": limit,
        "searchProviders": "discover",
        "includeMetadata": 1,
    }
    if kind:
        params["searchTypes"] = CLOUD_SEARCH_TYPES.get(kind, kind)
    try:
        response = requests.get(
            CLOUD_SEARCH_URL,
            params=params,
            headers=_headers(token),
            timeout=10,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    _raise_for_auth(response)

    if response.status_code != HTTPStatus.OK:
        msg = f"Plex catalog search failed with HTTP {response.status_code}"
        raise PlexClientError(msg)

    container = _parse_response(response).get("MediaContainer") or {}
    entries: list[dict[str, Any]] = []
    for group in container.get("SearchResults") or []:
        if not isinstance(group, dict):
            continue
        for result in group.get("SearchResult") or []:
            if not isinstance(result, dict):
                continue
            metadata = result.get("Metadata")
            if isinstance(metadata, dict):
                entries.append(metadata)
            elif isinstance(metadata, list):
                entries.extend(m for m in metadata if isinstance(m, dict))
    return entries


WATCHLIST_PAGE_SIZE = 100
WATCHLIST_MAX_PAGES = 20


def watchlisted_at(token: str, rating_key: str) -> str | None:
    """Return when the account watchlisted the cloud item, or None if not on it.

    Membership is read from Plex's cloud watchlist section itself, the same
    endpoint Floppy's watchlist import uses; a rating key present there is
    the account's own watchlist state.
    """
    for page in range(WATCHLIST_MAX_PAGES):
        entries, total = fetch_watchlist(
            token, start=page * WATCHLIST_PAGE_SIZE, size=WATCHLIST_PAGE_SIZE
        )
        for entry in entries:
            if str(entry.get("ratingKey") or "") == rating_key:
                stamp = entry.get("watchlistedAt") or entry.get("addedAt")
                return str(stamp) if stamp else "yes"
        if not entries or (page + 1) * WATCHLIST_PAGE_SIZE >= total:
            return None
    return None


def _watchlist_action(token: str, action: str, rating_key: str) -> None:
    try:
        response = requests.put(
            f"{WATCHLIST_ACTIONS_URL}/{action}",
            params={"ratingKey": rating_key},
            headers=_headers(token),
            timeout=10,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    _raise_for_auth(response)

    if response.status_code not in (200, 201, 204):
        msg = f"Plex watchlist '{action}' failed with HTTP {response.status_code}"
        raise PlexClientError(msg)


def add_to_watchlist(token: str, rating_key: str) -> None:
    """Add the cloud item to the connected account's Plex watchlist."""
    _watchlist_action(token, "addToWatchlist", rating_key)


def remove_from_watchlist(token: str, rating_key: str) -> None:
    """Remove the cloud item from the connected account's Plex watchlist."""
    _watchlist_action(token, "removeFromWatchlist", rating_key)


def fetch_history(
    token: str,
    uri: str,
    section_id: str | None,
    start: int,
    size: int | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Fetch Plex watch/listen history for a section."""
    page_size = size or settings.PLEX_HISTORY_PAGE_SIZE
    params = {
        "X-Plex-Token": token,
        "sort": "viewedAt:desc",
        "X-Plex-Container-Start": start,
        "X-Plex-Container-Size": page_size,
        # Ask Plex to include each history row's external Guid[] values so the
        # importer can avoid one /library/metadata/{ratingKey} request per row.
        # Older servers may ignore this, in which case the existing detail
        # lookup remains the fallback.
        "includeGuids": 1,
    }
    if section_id and section_id != "all":
        params["librarySectionID"] = section_id

    try:
        response = send_to_self_hosted(
            requests.get,
            f"{uri}/status/sessions/history/all",
            headers=_headers(token),
            params=params,
            timeout=20,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    _raise_for_auth(response)

    if response.status_code != HTTPStatus.OK:
        msg = f"Plex history read failed with HTTP {response.status_code}"
        raise PlexClientError(msg)

    content_type = response.headers.get("Content-Type", "")
    if "json" in content_type:
        payload = response.json()
        container = payload.get("MediaContainer") or {}
        entries = container.get("Metadata") or []
        total = container.get("totalSize") or container.get("size") or len(entries)
        return entries, _coerce_int(total, len(entries))

    try:
        entries, total = _parse_history_xml(response.text)
    except ElementTree.ParseError as exc:  # pragma: no cover - defensive
        msg = f"Could not parse Plex history: {exc}"
        raise PlexClientError(msg) from exc
    return entries, total


def fetch_section_all_items(
    token: str,
    uri: str,
    section_key: str,
    start: int = 0,
    size: int | None = None,
    max_retries: int = 3,
    item_type: int | None = None,
    extra_params: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Fetch all items from a Plex library section.

    Args:
        token: Plex authentication token
        uri: Plex server URI
        section_key: Section key (from section.get("key") or section.get("id"))
        start: Starting offset for pagination
        size: Number of items to fetch per page
        max_retries: Maximum number of retry attempts for network errors
        item_type: Plex metadata type to list instead of the section's
            top-level items, e.g. 4 for every episode of a TV section
        extra_params: Extra query parameters (e.g. ``type`` and ``sort``)

    Returns:
        Tuple of (items list, total count)
    """
    import time

    page_size = size or settings.PLEX_HISTORY_PAGE_SIZE
    params = {
        "X-Plex-Token": token,
        "X-Plex-Container-Start": start,
        "X-Plex-Container-Size": page_size,
        # Include each item's full external-id Guid[] array in the list
        # response so callers don't need a per-item detail fetch to
        # resolve TMDB/IMDB/TVDB ids.
        "includeGuids": 1,
        **(extra_params or {}),
    }
    if item_type is not None:
        params["type"] = item_type

    # Ensure section_key is numeric (section ID) or use it as-is if it's already a path
    if not section_key.startswith("/"):
        section_key = f"/library/sections/{section_key}"

    for attempt in range(max_retries):
        try:
            response = send_to_self_hosted(
                requests.get,
                f"{uri}{section_key}/all",
                headers=_headers(token),
                params=params,
                timeout=30,  # Increased timeout
                verify=settings.PLEX_SSL_VERIFY,
            )
            _raise_for_auth(response)
            break  # Success, exit retry loop
        except (RequestException, TimeoutError, ConnectionError) as exc:
            if attempt < max_retries - 1:
                # Exponential backoff: 1s, 2s, 4s
                wait_time = 2**attempt
                logger.debug(
                    "Plex API request failed (attempt %d/%d), retrying in %ds: %s",
                    attempt + 1,
                    max_retries,
                    wait_time,
                    exc,
                )
                time.sleep(wait_time)
            else:
                # Last attempt failed
                logger.warning(
                    "Plex API request failed after %d attempts: %s",
                    max_retries,
                    exc,
                )
                msg = f"Failed after {max_retries} attempts: {exc}"
                raise PlexClientError(msg) from exc

    if response.status_code != HTTPStatus.OK:
        msg = f"Plex library read failed with HTTP {response.status_code}"
        raise PlexClientError(msg)

    content_type = response.headers.get("Content-Type", "")
    if "json" in content_type:
        payload = response.json()
        container = payload.get("MediaContainer") or {}
        entries = container.get("Metadata") or []
        total = container.get("totalSize") or container.get("size") or len(entries)
        return entries, _coerce_int(total, len(entries))

    try:
        entries, total = _parse_history_xml(response.text)
    except ElementTree.ParseError as exc:  # pragma: no cover - defensive
        msg = f"Could not parse Plex library items: {exc}"
        raise PlexClientError(msg) from exc
    return entries, total


def fetch_metadata(
    token: str, uri: str, rating_key: str, timeout: int = 20
) -> dict[str, Any] | None:
    """Fetch rich metadata for a history item.

    Args:
        token: Plex authentication token
        uri: Plex server URI
        rating_key: Plex rating key
        timeout: Request timeout in seconds (default: 20)
    """
    try:
        response = send_to_self_hosted(
            requests.get,
            f"{uri}/library/metadata/{rating_key}",
            headers=_headers(token),
            params={"X-Plex-Token": token},
            timeout=timeout,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    if response.status_code == HTTPStatus.NOT_FOUND:
        return None
    _raise_for_auth(response)

    content_type = response.headers.get("Content-Type", "")
    if "json" in content_type:
        container = response.json().get("MediaContainer") or {}
        metadata = container.get("Metadata") or []
        return metadata[0] if metadata else None

    try:
        entries, _ = _parse_history_xml(response.text)
    except ElementTree.ParseError as exc:  # pragma: no cover - defensive
        msg = f"Could not parse Plex metadata: {exc}"
        raise PlexClientError(msg) from exc
    return entries[0] if entries else None


def list_home_users(token: str) -> list[dict[str, Any]]:
    """Return the Plex Home users of the account, the owner included.

    Unlike ``list_users`` this raises on failure, for callers that must not
    mistake an outage for an empty Home.
    """
    try:
        response = requests.get(
            "https://plex.tv/api/v2/home/users",
            headers=_headers(token),
            timeout=10,
        )
    except RequestException as exc:
        raise PlexClientError(exception_summary(exc)) from exc
    _raise_for_auth(response)
    try:
        payload = response.json()
    except ValueError as exc:
        msg = "Could not parse Plex Home users"
        raise PlexClientError(msg) from exc
    return [user for user in _extract_users_payload(payload) if isinstance(user, dict)]


def switch_home_user(token: str, user_uuid: str, pin: str | None = None) -> str:
    """Return an auth token for one Plex Home user of the owner's account.

    The token acts as that user, so it is meant for the request at hand and
    must not be stored. A protected Home user needs their PIN. A response
    naming a different user is refused rather than trusted.
    """
    params = {"pin": pin} if pin else {}
    try:
        response = requests.post(
            f"https://plex.tv/api/v2/home/users/{quote_plus(user_uuid)}/switch",
            headers=_headers(token),
            params=params,
            timeout=15,
        )
    except RequestException as exc:
        raise PlexClientError(exception_summary(exc)) from exc
    if response.status_code == HTTPStatus.FORBIDDEN:
        msg = "Plex rejected the Home user PIN"
        raise PlexAuthError(msg)
    _raise_for_auth(response)

    try:
        payload = response.json()
    except ValueError as exc:
        msg = "Could not parse the Plex Home user switch response"
        raise PlexClientError(msg) from exc
    returned_uuid = payload.get("uuid")
    if returned_uuid and returned_uuid != user_uuid:
        msg = "Plex switched to a different Home user than requested"
        raise PlexClientError(msg)
    auth_token = payload.get("authToken")
    if not auth_token:
        msg = "Plex did not return a token for the Home user"
        raise PlexClientError(msg)
    return auth_token


def mark_watched(token: str, uri: str, rating_key: str) -> None:
    """Mark one movie or episode watched for the user the token belongs to.

    ``/:/scrobble`` is undocumented and adds a play rather than setting a flag,
    so callers must confirm the item is unwatched first or every call becomes
    another play in that user's Plex history.
    """
    try:
        response = send_to_self_hosted(
            requests.get,
            f"{uri}/:/scrobble",
            headers=_headers(token),
            params={
                "key": rating_key,
                "identifier": "com.plexapp.plugins.library",
            },
            timeout=15,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(exception_summary(exc)) from exc
    _raise_for_auth(response)


def find_cached_section(
    sections: list[dict[str, Any]] | None,
    machine_identifier: str | None,
    section_id: Any = None,
) -> dict[str, Any] | None:
    """Return a cached section for a server, optionally a specific library.

    Plex rating keys and section ids are only unique within a server, so
    anything resolving a server connection has to match the machine identifier
    rather than taking whichever section happens to be cached first.
    """
    if not sections or not machine_identifier:
        return None

    fallback = None
    for section in sections:
        if not isinstance(section, dict):
            continue
        if section.get("machine_identifier") != machine_identifier:
            continue
        if not section.get("uri"):
            continue
        if section_id is None:
            return section
        if str(section.get("id")) == str(section_id):
            return section
        fallback = fallback or section
    return fallback


def connection_for_machine(
    sections: list[dict[str, Any]] | None,
    machine_identifier: str | None,
    token: str | None = None,
    section_id: Any = None,
) -> tuple[str | None, str | None]:
    """Return (uri, token) for a cached server connection, or (None, None).

    Prefers the section's own access token, which is what a server shared by
    another user requires.
    """
    section = find_cached_section(sections, machine_identifier, section_id)
    if not section:
        return None, None
    return section.get("uri"), section.get("access_token") or token


def fetch_children(
    token: str, uri: str, rating_key: str, timeout: int = 20
) -> list[dict[str, Any]]:
    """Fetch the children of a Plex item (e.g. the tracks of an album).

    Args:
        token: Plex authentication token
        uri: Plex server URI
        rating_key: Plex rating key of the parent item
        timeout: Request timeout in seconds
    """
    try:
        response = send_to_self_hosted(
            requests.get,
            f"{uri}/library/metadata/{rating_key}/children",
            headers=_headers(token),
            params={"X-Plex-Token": token},
            timeout=timeout,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    if response.status_code == HTTPStatus.NOT_FOUND:
        return []
    _raise_for_auth(response)

    content_type = response.headers.get("Content-Type", "")
    if "json" in content_type:
        container = response.json().get("MediaContainer") or {}
        return container.get("Metadata") or []

    try:
        entries, _ = _parse_history_xml(response.text)
    except ElementTree.ParseError as exc:  # pragma: no cover - defensive
        msg = f"Could not parse Plex children: {exc}"
        raise PlexClientError(msg) from exc
    return entries


def _fetch_container_page(token, url, start, size, params):
    """Return (entries, total) for one page of a server listing."""
    try:
        response = send_to_self_hosted(
            requests.get,
            url,
            headers=_headers(token),
            params={
                "X-Plex-Token": token,
                "X-Plex-Container-Start": start,
                "X-Plex-Container-Size": size,
                **params,
            },
            timeout=30,
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    _raise_for_auth(response)
    if response.status_code != HTTPStatus.OK:
        msg = f"Plex read failed with HTTP {response.status_code}"
        raise PlexClientError(msg)

    try:
        if "json" in response.headers.get("Content-Type", ""):
            container = response.json().get("MediaContainer") or {}
            entries = container.get("Metadata") or []
            total = container.get("totalSize") or start + len(entries)
            return entries, _coerce_int(total, len(entries))
        return _parse_history_xml(response.text)
    except (ValueError, ElementTree.ParseError) as exc:
        msg = f"Could not parse Plex listing: {exc}"
        raise PlexClientError(msg) from exc


def _fetch_all_pages(token, url, params):
    """Return every entry of a paged server listing."""
    size = settings.PLEX_HISTORY_PAGE_SIZE
    entries = []
    while True:
        page, total = _fetch_container_page(token, url, len(entries), size, params)
        entries.extend(page)
        if not page or len(entries) >= total:
            return entries


def fetch_audio_playlists(token: str, uri: str) -> list[dict[str, Any]]:
    """Return the server's audio playlists, smart ones included."""
    return _fetch_all_pages(token, f"{uri}/playlists", {"playlistType": "audio"})


def fetch_playlist_tracks(token: str, uri: str, rating_key: str) -> list[dict[str, Any]]:
    """Return a playlist's tracks in order, with their external ids."""
    return _fetch_all_pages(
        token,
        f"{uri}/playlists/{quote_plus(str(rating_key))}/items",
        {"includeGuids": 1},
    )


def _fetch_sections_from_connection(
    connection: dict[str, Any],
    server: dict[str, Any],
    token: str,
) -> list[dict[str, Any]]:
    """Fetch library sections from a specific Plex server connection."""
    uri = connection.get("uri")
    if not uri:
        msg = "Connection is missing a URI"
        raise PlexClientError(msg)

    try:
        response = send_to_self_hosted(
            requests.get,
            f"{uri}/library/sections",
            headers=_headers(token),
            params={"X-Plex-Token": token},
            # Short connect: an address this install cannot route to must not
            # hold up the next one.
            timeout=(3, 10),
            verify=settings.PLEX_SSL_VERIFY,
        )
    except RequestException as exc:
        raise PlexClientError(str(exc)) from exc
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        msg = "Plex token is unauthorized for this server"
        raise PlexAuthError(msg)

    if not response.ok:
        msg = f"Failed to fetch library sections: {response.text}"
        raise PlexClientError(msg)

    content_type = response.headers.get("Content-Type", "")
    if "json" in content_type:
        payload = response.json()
        container = payload.get("MediaContainer") or {}
        directories = container.get("Directory") or []
    else:
        try:
            directories = _parse_sections_xml(response.text)
        except ElementTree.ParseError as exc:  # pragma: no cover - defensive
            msg = f"Could not parse library response: {exc}"
            raise PlexClientError(msg) from exc

    sections: list[dict[str, Any]] = []
    for directory in directories:
        attrs = (
            directory
            if isinstance(directory, dict)
            else getattr(directory, "attrib", {})
        )
        sections.append(
            {
                "id": attrs.get("key"),
                "title": attrs.get("title"),
                "type": attrs.get("type"),
                # agent/scanner identify audiobook-specific metadata agents
                # (Audnexus, Booksonic, lazyAudiobooks) in a music library.
                "agent": attrs.get("agent"),
                "scanner": attrs.get("scanner"),
                "uuid": attrs.get("uuid"),
                "server_name": server.get("name"),
                "machine_identifier": server.get("machine_identifier"),
                "uri": uri,
                "access_token": token,
            },
        )
    return sections


def _connection_rank(conn: dict[str, Any]) -> tuple[bool, bool, bool]:
    """Rank a connection, lowest first: local, then remote, then relay."""
    uri = conn.get("uri", "")
    protocol = (conn.get("protocol") or "").lower()
    is_https = uri.startswith("https://") or protocol == "https"
    is_relay = str(conn.get("relay", "")).lower() in ("1", "true")
    is_local = str(conn.get("local", "")).lower() in ("1", "true")
    return (is_relay, not is_local, not is_https)


def _sorted_connections(connections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort connections from most to least direct, HTTPS first within each."""
    return sorted(connections, key=_connection_rank)


def _parse_sections_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse a Plex library sections XML payload."""
    root = ElementTree.fromstring(xml_text)
    return [child.attrib for child in root.findall("Directory")]


def _parse_resources_xml(
    xml_text: str,
    fallback_token: str | None = None,
) -> list[dict[str, Any]]:
    """Parse Plex resources XML payload into server connection info."""
    root = ElementTree.fromstring(xml_text)
    servers: list[dict[str, Any]] = []

    for device in root.findall("Device"):
        provides = device.attrib.get("provides", "")
        if "server" not in provides:
            continue

        connections = [
            dict(conn.attrib)
            for conn in device.findall("Connection")
            if conn.attrib.get("uri")
        ]

        servers.append(
            {
                "name": device.attrib.get("name"),
                "machine_identifier": device.attrib.get("clientIdentifier"),
                "access_token": device.attrib.get("accessToken") or fallback_token,
                "owned": device.attrib.get("owned") in ("1", "true"),
                "connections": connections,
            },
        )

    return servers


def _parse_history_xml(xml_text: str) -> tuple[list[dict[str, Any]], int]:
    """Parse Plex history XML into dictionaries."""
    root = ElementTree.fromstring(xml_text)
    entries: list[dict[str, Any]] = []

    for child in root:
        data = dict(child.attrib)
        data["type"] = data.get("type") or child.tag.lower()
        data["Guid"] = [guid.attrib for guid in child.findall("Guid")]
        # Genre/Style/Mood carry the audiobook signal for music libraries and
        # are child elements, so they would otherwise be dropped here.
        for tag_name in ("Genre", "Style", "Mood"):
            tags = [tag.attrib for tag in child.findall(tag_name)]
            if tags:
                data[tag_name] = tags
        entries.append(data)

    total_size = _coerce_int(
        root.attrib.get("totalSize") or root.attrib.get("size"), len(entries)
    )
    return entries, total_size


def _parse_response(response: requests.Response) -> dict[str, Any]:
    """Parse Plex API responses that may be JSON or XML."""
    content_type = response.headers.get("Content-Type", "")

    if "json" in content_type:
        try:
            return response.json()
        except ValueError as exc:  # pragma: no cover - defensive
            msg = "Invalid JSON from Plex"
            raise PlexClientError(msg) from exc

    try:
        root = ElementTree.fromstring(response.text or "")
    except ElementTree.ParseError as exc:  # pragma: no cover - defensive
        msg = "Invalid XML from Plex"
        raise PlexClientError(msg) from exc

    # Flatten simple XML responses (like pin endpoints)
    data = dict(root.attrib)
    for child in root:
        data[child.tag.lower()] = child.attrib
    return data


def _extract_users_payload(payload: Any) -> list[dict[str, Any]]:
    """Extract user lists from Plex API payloads."""
    if isinstance(payload, dict):
        users = payload.get("users")
        if isinstance(users, list):
            return users

        container = payload.get("MediaContainer") or {}
        users = container.get("User")
        if isinstance(users, list):
            return users
        if isinstance(users, dict):
            return [users]

    return []


def extract_external_ids_from_guids(
    guids: list[dict[str, Any] | str],
) -> dict[str, str]:
    """Extract external IDs (TMDB, IMDB, TVDB) from Plex GUIDs.

    Args:
        guids: List of GUID dictionaries or strings from Plex metadata

    Returns:
        Dictionary with keys: 'tmdb_id', 'imdb_id', 'tvdb_id', 'plex_guid' (if found)
    """
    import re

    external_ids = {}

    for guid in guids:
        guid_value = guid.get("id") if isinstance(guid, dict) else guid
        if not guid_value:
            continue

        guid_lower = guid_value.lower()

        if guid_lower.startswith("plex://") and "plex_guid" not in external_ids:
            external_ids["plex_guid"] = guid_value.split("plex://", 1)[1]

        # Extract TMDB ID
        if "tmdb" in guid_lower or "themoviedb" in guid_lower:
            match = re.search(r"\d+", guid_value)
            if match and "tmdb_id" not in external_ids:
                external_ids["tmdb_id"] = match.group(0)

        # Extract IMDB ID (changed from elif to if so all IDs can be extracted)
        if "imdb" in guid_lower:
            match = re.search(r"tt\d+", guid_value)
            if match and "imdb_id" not in external_ids:
                external_ids["imdb_id"] = match.group(0)

        # Extract TVDB ID (changed from elif to if so all IDs can be extracted)
        if "tvdb" in guid_lower:
            match = re.search(r"\d+", guid_value)
            if match and "tvdb_id" not in external_ids:
                external_ids["tvdb_id"] = match.group(0)

    return external_ids


def _extract_watchlist_entries(container: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize common Plex watchlist payload shapes into entry dictionaries."""
    metadata = container.get("Metadata")
    if isinstance(metadata, list):
        return metadata

    hub_entries = container.get("Hub")
    if isinstance(hub_entries, list):
        collected: list[dict[str, Any]] = []
        for hub in hub_entries:
            hub_metadata = hub.get("Metadata")
            if isinstance(hub_metadata, list):
                collected.extend(hub_metadata)
        if collected:
            return collected

    return []


def _raise_for_auth(response: requests.Response):
    """Raise auth errors consistently."""
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        msg = "Plex token is invalid or expired"
        raise PlexAuthError(msg)
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        msg = f"Plex request failed with status {response.status_code}"
        raise PlexClientError(
            msg,
        ) from exc
