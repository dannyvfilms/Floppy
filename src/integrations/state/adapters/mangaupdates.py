"""MangaUpdates series ratings (1-10, one decimal).

There is no list of a user's ratings, so each tracked series is read on its own.
"""

from decimal import Decimal

from django.utils.translation import gettext_noop

from app.models import Sources
from integrations.state import rating_logins
from integrations.state.adapters.base import RemoteRating, TerminalAdapterError
from integrations.state.adapters.rating_http import HttpRatingAdapter, NotFound, build

API = "https://api.mangaupdates.com/v1"


def log_in(adapter, username, password):
    """Return a session token for a username and password."""
    data = adapter.json(
        "PUT",
        f"{API}/account/login",
        json={"username": username, "password": password},
    )
    token = ((data or {}).get("context") or {}).get("session_token")
    if not token:
        message = gettext_noop("MangaUpdates did not accept that login.")
        raise TerminalAdapterError(message)
    return token


class MangaUpdatesRatingAdapter(HttpRatingAdapter):
    """Ratings only; reading lists are never touched."""

    label = "MangaUpdates"
    media_types = ("manga",)
    step = Decimal("0.1")

    def headers(self):
        """Send the session token once there is one."""
        token = self.login.secret.get("session_token")
        return {"Authorization": f"Bearer {token}"} if token else {}

    def send(self, method, url, **kwargs):
        """Log in again once when the session has expired."""
        try:
            return super().send(method, url, **kwargs)
        except NotFound:
            raise
        except TerminalAdapterError:
            account = self.login.record
            if url.endswith("/account/login") or not account.connection_broken:
                raise
            secret = self.login.secret
            secret.pop("session_token", None)
            secret["session_token"] = log_in(
                self, self.login.username, secret.get("password", "")
            )
            rating_logins.write_secret(account, secret)
            return super().send(method, url, **kwargs)

    def resolve_external_id(self, item):
        """Only titles tracked from MangaUpdates itself."""
        if item.source != Sources.MANGAUPDATES.value or item.media_type != "manga":
            return None
        return str(item.media_id) if str(item.media_id).isdigit() else None

    def read_rating(self, external_id):
        """No stored rating is a known unrated series."""
        try:
            data = self.json("GET", f"{API}/series/{external_id}/rating")
        except NotFound:
            return RemoteRating(None)
        value = (data or {}).get("rating")
        return None if value is None else RemoteRating(self.normalize_rating(value))

    def write_rating(self, external_id, *, score):
        """Set or remove one rating."""
        url = f"{API}/series/{external_id}/rating"
        if score is not None:
            self.json("PUT", url, json={"rating": float(score)})
            return
        try:
            self.json("DELETE", url)
        except NotFound:
            return  # Already unrated.


def build_adapter(binding):
    """Return the adapter for the connected MangaUpdates account."""
    return build(MangaUpdatesRatingAdapter, binding, "mangaupdates")
