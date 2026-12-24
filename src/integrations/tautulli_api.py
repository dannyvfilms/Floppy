"""Read-only client for a user's own Tautulli server (``/api/v2``).

Every request is a GET. Floppy never writes to Tautulli or to Plex through it.
See docs/integrations/tautulli.md.
"""

import time
from http import HTTPStatus

import requests

from integrations.safe_fetch import send_to_self_hosted_pinned

REQUEST_TIMEOUT = 20
MAX_ATTEMPTS = 3
HISTORY_PAGE_SIZE = 250
# Stops a server that keeps answering "there is more" from looping forever.
MAX_HISTORY_PAGES = 20_000


class TautulliError(Exception):
    """Tautulli could not be read."""


class TautulliAuthError(TautulliError):
    """Tautulli rejected the API key."""


class TautulliClient:
    """Call one Tautulli server with one API key."""

    def __init__(self, base_url, api_key):
        """Store the server address (a reverse-proxy subpath is allowed)."""
        self.url = f"{base_url.rstrip('/')}/api/v2"
        self.api_key = api_key
        # Tautulli 2.18 reads the key from a header; older versions only from
        # the query string. Learned on the first call.
        self._query_key = False

    def _send(self, command, params):
        query = {"cmd": command, **params}
        headers = {"Accept": "application/json"}
        if self._query_key:
            query["apikey"] = self.api_key
        else:
            headers["X-Api-Key"] = self.api_key
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = send_to_self_hosted_pinned(
                    "GET",
                    self.url,
                    params=query,
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                )
            except requests.RequestException as error:
                # The exception text carries the URL, and with it a query key.
                if attempt == MAX_ATTEMPTS:
                    msg = f"Could not reach Tautulli ({type(error).__name__})."
                    raise TautulliError(msg) from None
            else:
                if response.status_code < HTTPStatus.INTERNAL_SERVER_ERROR:
                    return response
                if attempt == MAX_ATTEMPTS:
                    msg = f"Tautulli returned HTTP {response.status_code}."
                    raise TautulliError(msg)
            time.sleep(2 ** (attempt - 1))
        msg = "Could not reach Tautulli."
        raise TautulliError(msg)

    def _parse(self, response):
        try:
            body = response.json()["response"]
            result = body["result"]
        except (ValueError, KeyError, TypeError):
            body, result = None, None
        message = str((body or {}).get("message") or "")
        if response.status_code in (
            HTTPStatus.UNAUTHORIZED,
            HTTPStatus.FORBIDDEN,
        ) or (result != "success" and "apikey" in message.casefold()):
            msg = "Tautulli rejected the API key."
            raise TautulliAuthError(msg)
        if body is None:
            msg = "That address did not answer like Tautulli. Check the URL."
            raise TautulliError(msg)
        if result != "success":
            msg = f"Tautulli error: {message or 'unknown'}"
            raise TautulliError(msg)
        return body.get("data")

    def call(self, command, **params):
        """Return the ``data`` of one successful API command."""
        try:
            return self._parse(self._send(command, params))
        except TautulliAuthError:
            if self._query_key:
                raise
            self._query_key = True
            return self._parse(self._send(command, params))

    def server_info(self):
        """Return ``(plex_server_id, plex_server_name)``."""
        data = self.call("get_server_info") or {}
        server_id = str(data.get("pms_identifier") or "")
        if not server_id:
            msg = "Tautulli is not linked to a Plex server yet."
            raise TautulliError(msg)
        return server_id, str(data.get("pms_name") or "")

    def version(self):
        """Return the Tautulli version, or ``""`` when it cannot say."""
        try:
            data = self.call("get_tautulli_info") or {}
        except TautulliAuthError:
            raise
        except TautulliError:
            return ""
        return str(data.get("tautulli_version") or "")

    def users(self):
        """Return ``[{"id", "name"}]`` for every Plex user Tautulli knows."""
        rows = self.call("get_user_names", include_archived=1) or []
        users = []
        for row in rows:
            user_id = str(row.get("user_id") or "")
            if user_id and user_id != "0":
                users.append(
                    {"id": user_id, "name": str(row.get("friendly_name") or user_id)},
                )
        return users

    def metadata(self, rating_key):
        """Return Plex metadata for one item, ``{}`` when it no longer exists."""
        try:
            data = self.call("get_metadata", rating_key=rating_key)
        except TautulliError as error:
            if "Unable to retrieve metadata" not in str(error):
                raise
            # Tautulli says this for a deleted item and also while Plex is down.
            # Only the first may be skipped past, or an outage loses history.
            status = self.call("server_status")
            if not isinstance(status, dict) or status.get("connected") is not True:
                msg = "Tautulli cannot reach Plex."
                raise TautulliError(msg) from None
            return {}
        return data if isinstance(data, dict) else {}

    def iter_history(self, user_id, *, after=None):
        """Yield ``(row, total)`` for one user's history, oldest first.

        ``grouping=0`` keeps one row per playback session. Rows added while
        paging land at the end because of the ascending order.
        """
        params = {
            "user_id": user_id,
            "grouping": 0,
            "include_activity": 0,
            "order_column": "date",
            "order_dir": "asc",
            "length": HISTORY_PAGE_SIZE,
        }
        if after:
            params["after"] = after.isoformat()
        start = 0
        seen = set()
        for _page in range(MAX_HISTORY_PAGES):
            data = self.call("get_history", start=start, **params)
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                msg = "Tautulli returned an unexpected history response."
                raise TautulliError(msg)
            rows = data["data"]
            total = int(data.get("recordsFiltered") or 0)
            fresh = [
                row
                for row in rows
                if (row.get("row_id") or row.get("id")) not in seen
            ]
            if not fresh:
                return
            for row in fresh:
                seen.add(row.get("row_id") or row.get("id"))
                yield row, total
            start += len(rows)
            if total and start >= total:
                return
