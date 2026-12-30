"""Sign-ins that exist only for rating sync.

Each flow declares the fields it asks for and turns a posted form into stored
credentials. A flow with a second step returns ``pending`` from the first.
"""

import time
from urllib.parse import urlencode

from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from app.providers import credentials
from integrations.state.adapters import mangaupdates, musicbrainz, trakt, tvmaze
from integrations.state.adapters.base import AdapterError, TerminalAdapterError
from integrations.state.rating_logins import Login


def _probe(adapter_class, user, username="", secret=None):
    """Return an adapter that can sign requests before anything is stored."""
    return adapter_class(user, Login("", username, None, secret or {}))


def _required(data, *names):
    values = [str(data.get(name, "")).strip() for name in names]
    if not all(values):
        message = gettext_noop("Fill in every field.")
        raise TerminalAdapterError(message)
    return values


class Flow:
    """One service's way of signing in."""

    def step(self, user, pending):
        """Return {fields, intro, submit, link} for the next form."""
        raise NotImplementedError

    def submit(self, user, data, pending):
        """Return {account_id, username, secret, pending}."""
        raise NotImplementedError


class TVmazeFlow(Flow):
    """Username and API key; the user API is for Premium members."""

    def step(self, user, pending):
        """Ask for both, and say what is needed first."""
        return {
            "fields": [("username", _("Username"), "text"), ("api_key", _("API key"), "password")],
            "intro": _("Needs TVmaze Premium."),
            "link": (_("About TVmaze Premium"), "https://www.tvmaze.com/premium"),
        }

    def submit(self, user, data, pending):
        """Prove the key works by listing the votes."""
        username, api_key = _required(data, "username", "api_key")
        adapter = _probe(tvmaze.TVmazeRatingAdapter, user, username, {"api_key": api_key})
        adapter.json("GET", f"{tvmaze.API}/v1/user/votes/shows")
        return {"account_id": username.lower(), "username": username, "secret": {"api_key": api_key}}


class MangaUpdatesFlow(Flow):
    """Username and password, which MangaUpdates exchanges for a session."""

    def step(self, user, pending):
        """Say that the password is kept, since sessions expire."""
        return {
            "fields": [("username", _("Username"), "text"), ("password", _("Password"), "password")],
            "intro": _("Your password is stored encrypted."),
        }

    def submit(self, user, data, pending):
        """Log in once to prove it works."""
        username, password = _required(data, "username", "password")
        adapter = _probe(mangaupdates.MangaUpdatesRatingAdapter, user, username)
        token = mangaupdates.log_in(adapter, username, password)
        return {
            "account_id": username.lower(), "username": username,
            "secret": {"session_token": token, "password": password},
        }


class TraktFlow(Flow):
    """Trakt's device code: approve on trakt.tv, then press the button."""

    def _app(self, user):
        client_id = credentials.get("trakt", "client_id", user=user)
        client_secret = credentials.get("trakt", "client_secret", user=user)
        if not client_id or not client_secret:
            message = gettext_noop("Add your Trakt app keys first.")
            raise TerminalAdapterError(message)
        return client_id, client_secret

    def step(self, user, pending):
        """Show the code once there is one."""
        if not pending:
            return {"fields": [], "intro": _("Uses your Trakt app keys."), "submit": _("Get a code")}
        return {
            "fields": [],
            "intro": _("Enter code %(code)s on Trakt.") % {"code": pending["user_code"]},
            "link": (_("Open Trakt"), pending["url"]),
            "submit": _("I approved it"),
        }

    def submit(self, user, data, pending):
        """Start the flow, or collect the tokens after approval."""
        client_id, client_secret = self._app(user)
        adapter = _probe(trakt.TraktRatingAdapter, user)
        if not pending or pending.get("expires", 0) <= time.time():
            code = adapter.json("POST", f"{trakt.API}/oauth/device/code", json={"client_id": client_id})
            return {"pending": True, "secret": {
                "device_code": code["device_code"], "user_code": code["user_code"],
                "url": code["verification_url"], "expires": time.time() + code["expires_in"],
            }}
        try:
            tokens = adapter.json("POST", f"{trakt.API}/oauth/device/token", json={
                "code": pending["device_code"], "client_id": client_id, "client_secret": client_secret,
            })
        except AdapterError as error:
            message = gettext_noop("Not approved yet. Try again.")
            raise TerminalAdapterError(message) from error
        secret = trakt.tokens_to_secret(tokens)
        adapter.login.secret.update(secret)
        profile = adapter.json("GET", f"{trakt.API}/users/settings")["user"]
        return {
            "account_id": str(profile["ids"]["slug"]), "username": profile["username"], "secret": secret,
        }


class MusicBrainzFlow(Flow):
    """OAuth with the user's own MusicBrainz application and a pasted code."""

    def step(self, user, pending):
        """Ask for the app keys, then for the code."""
        if not pending:
            return {
                "fields": [("client_id", _("Client ID"), "text"), ("client_secret", _("Client secret"), "password")],
                "intro": _("From your MusicBrainz application."),
                "link": (_("Register an application"), "https://musicbrainz.org/account/applications"),
                "submit": _("Continue"),
            }
        query = urlencode({
            "response_type": "code", "client_id": pending["client_id"],
            "redirect_uri": musicbrainz.REDIRECT, "scope": "profile rating", "access_type": "offline",
        })
        return {
            "fields": [("code", _("Code"), "text")],
            "intro": _("Approve, then paste the code."),
            "link": (_("Approve on MusicBrainz"), f"https://musicbrainz.org/oauth2/authorize?{query}"),
        }

    def submit(self, user, data, pending):
        """Keep the app keys, then exchange the code."""
        if not pending:
            client_id, client_secret = _required(data, "client_id", "client_secret")
            return {"pending": True, "secret": {"client_id": client_id, "client_secret": client_secret}}
        (code,) = _required(data, "code")
        adapter = _probe(musicbrainz.MusicBrainzRatingAdapter, user)
        tokens = adapter.json("POST", musicbrainz.TOKEN_URL, data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": musicbrainz.REDIRECT,
            "client_id": pending["client_id"], "client_secret": pending["client_secret"],
        })
        secret = {**pending, **musicbrainz.tokens_to_secret(tokens)}
        adapter.login.secret.update(secret)
        name = adapter.json("GET", "https://musicbrainz.org/oauth2/userinfo")["sub"]
        return {"account_id": name, "username": name, "secret": secret}


FLOWS = {
    "trakt": TraktFlow(),
    "tvmaze": TVmazeFlow(),
    "mangaupdates": MangaUpdatesFlow(),
    "musicbrainz": MusicBrainzFlow(),
}
