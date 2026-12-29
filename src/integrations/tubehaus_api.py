"""Read a self-hosted TubeHaus library.

TubeHaus exports the signed-in account's library as JSON. Its own apps sign in
with HTTP Basic on every request, so Floppy does the same.
"""

import base64
from http import HTTPStatus

import requests

from integrations.imports import helpers
from integrations.safe_fetch import send_to_self_hosted_pinned

EXPORT_FORMAT = "tubehaus-backup"
NOT_A_LIBRARY = "The server's answer is not a TubeHaus library."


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
            msg = "TubeHaus didn't accept that username and password."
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
                msg = "TubeHaus didn't accept that username and password."
                raise helpers.ConnectionAuthError(msg)
            if status == HTTPStatus.TOO_MANY_REQUESTS:
                msg = "TubeHaus is refusing requests for a few minutes."
                raise helpers.MediaImportError(msg)
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.InvalidURL as error:
            raise helpers.MediaImportError(str(error)) from error
        except requests.RequestException as error:
            msg = "Couldn't reach the TubeHaus server."
            raise helpers.MediaImportError(msg) from error
        except ValueError as error:
            raise helpers.MediaImportError(NOT_A_LIBRARY) from error
        if not isinstance(data, dict):
            raise helpers.MediaImportError(NOT_A_LIBRARY)
        return data
