"""Read a self-hosted TubeHaus library.

TubeHaus exports the signed-in account's library as JSON. Its own apps sign in
with HTTP Basic on every request, so Floppy does the same.
"""

import base64
import re
from http import HTTPStatus

import requests
from django.utils.translation import gettext_noop

from integrations.imports import helpers
from integrations.safe_fetch import send_to_self_hosted_pinned

EXPORT_FORMAT = "tubehaus-backup"
NOT_A_LIBRARY = gettext_noop("The server's answer is not a TubeHaus library.")
VIDEO_ID = re.compile(r"[\w-]{11}", re.ASCII)
# The most the positions endpoint answers at once.
PAGE_SIZE = 200
SITTINGS_PAGE = 500


class TubeHausClient:
    """Read one account's library from a TubeHaus server."""

    def __init__(self, base_url, username="", password=""):
        """Keep the server address and sign-in. Both are empty without accounts."""
        self.base_url = base_url.rstrip("/")
        self.username = username.strip()
        self.password = password

    def healthcheck(self):
        """Check that the sign-in opens this account's own library."""
        me = self._get("/api/p/auth/me")
        # A server that lets guests in answers a wrong password as a guest.
        if me.get("accounts") and str(me.get("user") or "").lower() != self.username.lower():
            msg = gettext_noop("TubeHaus didn't accept that username and password.")
            raise helpers.ConnectionAuthError(msg)
        self.export()

    def export(self):
        """Return the library: watch history under `hist`, resume points under `pos`."""
        library = self._get("/api/p/yt/export?format=tubehaus")
        if (
            library.get("format") != EXPORT_FORMAT
            or not isinstance(library.get("hist"), list)
            or not isinstance(library.get("pos"), dict)
        ):
            raise helpers.MediaImportError(NOT_A_LIBRARY)
        return library

    def recent(self, since):
        """Return the history watched at or after `since` and its resume points.

        Much smaller than the export, so it can be read every minute.
        """
        history = []
        offset = 0
        while True:
            page = self._get(f"/api/p/yt/hist?n={PAGE_SIZE}&o={offset}").get("items")
            if not isinstance(page, list):
                raise helpers.MediaImportError(NOT_A_LIBRARY)
            fresh = [
                entry for entry in page
                if isinstance(entry, dict)
                and isinstance(entry.get("at"), int)
                and entry["at"] >= since
            ]
            history += fresh
            # Newest first, so the first older entry ends the search.
            if len(fresh) < len(page) or len(page) < PAGE_SIZE:
                break
            offset += PAGE_SIZE

        positions = {}
        ids = [str(entry.get("id")) for entry in history]
        ids = [video_id for video_id in ids if VIDEO_ID.fullmatch(video_id)]
        for start in range(0, len(ids), PAGE_SIZE):
            positions.update(
                self._get(
                    f"/api/p/yt/pos?ids={','.join(ids[start : start + PAGE_SIZE])}",
                ),
            )
        return {"hist": history, "pos": positions}

    def sittings(self, since):
        """Return the sittings that ended at or after `since`.

        Only newer servers record these; their export carries a `plays` list.
        """
        found = {}
        while True:
            page = self._get(f"/api/p/yt/plays?since={since}&n={SITTINGS_PAGE}")
            items = page.get("items")
            if not isinstance(items, list):
                raise helpers.MediaImportError(NOT_A_LIBRARY)
            for item in items:
                if isinstance(item, dict):
                    found[item.get("id"), item.get("started")] = item
            last = items[-1].get("ended") if items and isinstance(items[-1], dict) else None
            if not page.get("more") or not isinstance(last, int) or last <= since:
                return list(found.values())
            since = last

    def _get(self, path):
        headers = {"Accept": "application/json"}
        if self.username:
            token = base64.b64encode(
                f"{self.username}:{self.password}".encode(),
            ).decode()
            headers["Authorization"] = f"Basic {token}"
        try:
            response = send_to_self_hosted_pinned(
                "GET", self.base_url + path, headers=headers,
            )
            status = response.status_code
            if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
                msg = gettext_noop("TubeHaus didn't accept that username and password.")
                raise helpers.ConnectionAuthError(msg)
            if status == HTTPStatus.TOO_MANY_REQUESTS:
                msg = gettext_noop("TubeHaus is refusing requests for a few minutes.")
                raise helpers.MediaImportError(msg)
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.InvalidURL as error:
            raise helpers.MediaImportError(str(error)) from error
        except requests.RequestException as error:
            msg = gettext_noop("Couldn't reach the TubeHaus server.")
            raise helpers.MediaImportError(msg) from error
        except ValueError as error:
            raise helpers.MediaImportError(NOT_A_LIBRARY) from error
        if not isinstance(data, dict):
            raise helpers.MediaImportError(NOT_A_LIBRARY)
        return data
