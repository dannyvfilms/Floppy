"""MusicBrainz track (recording) ratings, 0-100 over XML.

Only tracks are items in Floppy's sync queue, so artist and album ratings are
not covered. There is no list of a user's ratings: each track is read on its
own, at MusicBrainz's one request a second.
"""

import time
import uuid
from decimal import Decimal
from xml.sax.saxutils import quoteattr

from defusedxml import ElementTree
from django.utils.translation import gettext_noop

from app.models import Sources
from integrations.state import rating_logins
from integrations.state.adapters.base import (
    RemoteRating,
    TerminalAdapterError,
    TransientAdapterError,
)
from integrations.state.adapters.rating_http import HttpRatingAdapter, NotFound, build

API = "https://musicbrainz.org/ws/2"
TOKEN_URL = "https://musicbrainz.org/oauth2/token"  # noqa: S105 - a URL
REDIRECT = "urn:ietf:wg:oauth:2.0:oob"
NS = "{http://musicbrainz.org/ns/mmd-2.0#}"
EARLY = 120


class MusicBrainzRatingAdapter(HttpRatingAdapter):
    """Sync recording ratings with an OAuth login."""

    label = "MusicBrainz"
    media_types = ("music",)
    step = Decimal("0.1")
    low = Decimal("0.1")

    def headers(self):
        """Send the access token once there is one."""
        token = self.login.secret.get("access_token")
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _refresh(self):
        secret = self.login.secret
        if secret.get("expires_at", 0) - EARLY > time.time():
            return
        secret.pop("access_token", None)
        tokens = self.json(
            "POST",
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": secret.get("refresh_token", ""),
                "client_id": secret.get("client_id", ""),
                "client_secret": secret.get("client_secret", ""),
            },
        )
        secret.update(tokens_to_secret(tokens))
        rating_logins.write_secret(self.login.record, secret)

    def resolve_external_id(self, item):
        """Only tracks carrying a recording id."""
        if item.source != Sources.MUSICBRAINZ.value or item.media_type != "music":
            return None
        try:
            return str(uuid.UUID(str(item.media_id)))
        except ValueError:
            return None

    def read_rating(self, external_id):
        """Return the user's own rating of one recording."""
        self._refresh()
        try:
            response = self.send(
                "GET", f"{API}/recording/{external_id}", params={"inc": "user-ratings"}
            )
        except NotFound:
            return None
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError as error:
            message = "MusicBrainz sent a reply Floppy could not read."
            raise TransientAdapterError(message) from error
        recording = root.find(f"{NS}recording")
        if recording is None:
            return None
        value = recording.findtext(f"{NS}user-rating")
        if not value or value == "0":
            return RemoteRating(None)
        return RemoteRating(self.normalize_rating(Decimal(value) / 10))

    def write_rating(self, external_id, *, score):
        """Submit one rating; zero removes it."""
        self._refresh()
        value = 0 if score is None else int(score * 10)
        body = (
            '<metadata xmlns="http://musicbrainz.org/ns/mmd-2.0#"><recording-list>'
            f"<recording id={quoteattr(external_id)}>"
            f"<user-rating>{value}</user-rating></recording></recording-list></metadata>"
        )
        self.send(
            "POST",
            f"{API}/rating",
            params={"client": "floppy-1.0"},
            data=body.encode(),
            headers={"Content-Type": "application/xml; charset=utf-8"},
        )


def tokens_to_secret(tokens):
    """Return what to store from a MusicBrainz token reply."""
    if not isinstance(tokens, dict) or not tokens.get("access_token"):
        message = gettext_noop("MusicBrainz returned no login.")
        raise TerminalAdapterError(message)
    result = {
        "access_token": tokens["access_token"],
        "expires_at": time.time() + tokens.get("expires_in", 0),
    }
    if tokens.get("refresh_token"):
        result["refresh_token"] = tokens["refresh_token"]
    return result


def build_adapter(binding):
    """Return the adapter for the connected MusicBrainz account."""
    return build(MusicBrainzRatingAdapter, binding, "musicbrainz")
