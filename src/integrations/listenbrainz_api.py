"""Client for reading a user's history from listenbrainz.org.

Receive-only: Floppy never submits listens. (The ListenBrainz-compatible API
Floppy serves itself, for scrobblers to submit to, is `api.listenbrainz_views`.)
"""

import logging
import re
import time
from http import HTTPStatus
from urllib.parse import quote

import requests
from django.utils.translation import gettext, gettext_noop

logger = logging.getLogger(__name__)

API_ROOT = "https://api.listenbrainz.org/1"
USER_AGENT = "Floppy/1.0 (https://github.com/dannyvfilms/Floppy)"
# The most one listens request may return.
MAX_LISTENS_PER_REQUEST = 1000
REQUEST_TIMEOUT = 30
DOWNLOAD_TIMEOUT = 120
DOWNLOAD_CHUNK = 1024 * 1024
MAX_EXPORT_BYTES = 2 * 1024 * 1024 * 1024
MAX_RETRIES = 3
MAX_RATE_LIMIT_WAIT = 60


class ListenBrainzAPIError(Exception):
    """ListenBrainz could not answer."""


class ListenBrainzAuthError(ListenBrainzAPIError):
    """The user token was rejected."""


class ListenBrainzNotFoundError(ListenBrainzAPIError):
    """The user or export does not exist."""


class ListenBrainzExportPendingError(ListenBrainzAPIError):
    """An export is already queued, so another cannot be requested."""


def translate_error(message):
    """Localize both connection failures and errors saved by background imports."""
    if match := re.fullmatch(r"ListenBrainz answered with HTTP (\d{3})\.", message):
        return gettext("ListenBrainz answered with HTTP %(status)s.") % {"status": match[1]}
    if match := re.fullmatch(r"Could not reach ListenBrainz \((\w+)\)\.", message):
        return gettext("Could not reach ListenBrainz (%(error)s).") % {"error": match[1]}
    return gettext(message)


def _rate_limit_wait(response, attempt):
    try:
        wait = float(response.headers.get("X-RateLimit-Reset-In", ""))
    except ValueError:
        wait = 2**attempt
    return min(max(wait, 1), MAX_RATE_LIMIT_WAIT)


def _request(method, path, *, token="", timeout=REQUEST_TIMEOUT, **kwargs):
    """Call the API, waiting out rate limits, and return a successful response."""
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Token {token}"
    for attempt in range(MAX_RETRIES):
        try:
            response = requests.request(
                method,
                f"{API_ROOT}{path}",
                headers=headers,
                timeout=timeout,
                **kwargs,
            )
        except requests.RequestException as error:
            msg = f"Could not reach ListenBrainz ({type(error).__name__})."
            raise ListenBrainzAPIError(msg) from error
        status = response.status_code
        if status == HTTPStatus.TOO_MANY_REQUESTS and attempt < MAX_RETRIES - 1:
            time.sleep(_rate_limit_wait(response, attempt))
            continue
        if status == HTTPStatus.UNAUTHORIZED:
            msg = gettext_noop("ListenBrainz rejected the user token. Enter a current one.")
            raise ListenBrainzAuthError(msg)
        if status == HTTPStatus.NOT_FOUND:
            msg = gettext_noop("ListenBrainz did not find that user or export.")
            raise ListenBrainzNotFoundError(msg)
        if status >= HTTPStatus.BAD_REQUEST:
            msg = f"ListenBrainz answered with HTTP {status}."
            raise ListenBrainzAPIError(msg)
        return response
    msg = gettext_noop("ListenBrainz is rate limiting requests. Try again later.")
    raise ListenBrainzAPIError(msg)


def _json(response):
    try:
        return response.json()
    except ValueError as error:
        msg = gettext_noop("ListenBrainz sent a response that is not JSON.")
        raise ListenBrainzAPIError(msg) from error


def validate_token(token):
    """Return the user name the token belongs to.

    A rejected token answers HTTP 200 with ``valid: false``.
    """
    data = _json(_request("GET", "/validate-token", token=token))
    if not data.get("valid") or not data.get("user_name"):
        msg = gettext_noop("ListenBrainz rejected the user token.")
        raise ListenBrainzAuthError(msg)
    return data["user_name"]


def get_listens(username, *, token="", min_ts=None, count=MAX_LISTENS_PER_REQUEST):
    """Return listens newer than ``min_ts``, newest first.

    With ``min_ts`` ListenBrainz selects the *oldest* ``count`` listens after it
    (then sorts them newest first), so a long gap is walked forwards.
    """
    params = {"count": count}
    if min_ts is not None:
        params["min_ts"] = int(min_ts)
    data = _json(
        _request(
            "GET",
            f"/user/{quote(username, safe='')}/listens",
            token=token,
            params=params,
        )
    )
    try:
        listens = data["payload"]["listens"]
    except (KeyError, TypeError) as error:
        msg = gettext_noop("ListenBrainz sent a response without listens.")
        raise ListenBrainzAPIError(msg) from error
    return [listen for listen in listens if isinstance(listen, dict)]


def list_exports(token):
    """Return the user's data exports, newest first."""
    data = _json(_request("GET", "/export/list", token=token))
    if not isinstance(data, list):
        msg = gettext_noop("ListenBrainz sent an unexpected export list.")
        raise ListenBrainzAPIError(msg)
    return data


def get_export(token, export_id):
    """Return one data export."""
    return _json(_request("GET", f"/export/{int(export_id)}", token=token))


def create_export(token):
    """Ask ListenBrainz to prepare a full export and return it."""
    try:
        return _json(_request("POST", "/export/", token=token))
    except ListenBrainzAuthError:
        raise
    except ListenBrainzAPIError as error:
        # One pending export per user: adopt it instead of asking again. This
        # also covers a create that succeeded but whose answer was lost.
        for export in list_exports(token):
            if export.get("status") in {"waiting", "in_progress"}:
                return export
        msg = gettext_noop("ListenBrainz did not accept the export request.")
        raise ListenBrainzExportPendingError(msg) from error


def download_export(token, export_id, target):
    """Write a completed export zip into the binary file ``target``."""
    response = _request(
        "GET",
        f"/export/{int(export_id)}/download",
        token=token,
        stream=True,
        timeout=DOWNLOAD_TIMEOUT,
    )
    size = 0
    try:
        for chunk in response.iter_content(DOWNLOAD_CHUNK):
            size += len(chunk)
            if size > MAX_EXPORT_BYTES:
                msg = gettext_noop("This ListenBrainz export is too large to import.")
                raise ListenBrainzAPIError(msg)
            target.write(chunk)
    except requests.RequestException as error:
        msg = gettext_noop("The export download was interrupted.")
        raise ListenBrainzAPIError(msg) from error
    finally:
        response.close()
    target.flush()
    target.seek(0)
