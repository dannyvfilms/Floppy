"""Trakt ratings for movies, shows, seasons and episodes (integers 1-10)."""

import time

from django.utils.translation import gettext_noop

from app.models import Sources
from app.providers import credentials
from integrations.state import rating_logins
from integrations.state.adapters.base import RemoteRating, TerminalAdapterError
from integrations.state.adapters.rating_http import MAX_PAGES, HttpRatingAdapter, build

API = "https://api.trakt.tv"
# Refresh a little early so a long run does not expire halfway.
EARLY = 300
NAMESPACES = ("tmdb", "tvdb", "imdb")


class TraktRatingAdapter(HttpRatingAdapter):
    """Read and write through /sync/ratings; nothing else is touched."""

    label = "Trakt"
    media_types = ("movie", "tv", "season", "episode")

    def __init__(self, user, login):
        """Keep the listing so single reads do not fetch it again."""
        super().__init__(user, login)
        self.aliases = {}
        self._listing = None

    def _client_id(self):
        return credentials.get("trakt", "client_id", user=self.user)

    def headers(self):
        """Trakt wants the app key alongside the user's token."""
        result = {"trakt-api-version": "2", "trakt-api-key": self._client_id()}
        if token := self.login.secret.get("access_token"):
            result["Authorization"] = f"Bearer {token}"
        return result

    def _refresh(self):
        secret = self.login.secret
        if secret.get("expires_at", 0) - EARLY > time.time():
            return
        refresh_token = secret.pop("access_token", None) and secret.get(
            "refresh_token"
        )
        if not refresh_token:
            message = gettext_noop("Connect Trakt again.")
            raise TerminalAdapterError(message)
        tokens = self.json(
            "POST",
            f"{API}/oauth/token",
            json={
                "refresh_token": refresh_token,
                "client_id": self._client_id(),
                "client_secret": credentials.get(
                    "trakt", "client_secret", user=self.user
                ),
                "redirect_uri": "urn:ietf:wg:oauth:2.0:oob",
                "grant_type": "refresh_token",
            },
        )
        secret.update(tokens_to_secret(tokens))
        rating_logins.write_secret(self.login.record, secret)

    def resolve_external_id(self, item):
        """Use a TMDB, TVDB or IMDb id; never a title match."""
        if item.source not in (Sources.TMDB.value, Sources.TVDB.value):
            return None
        if getattr(item, "episode_order_id", None) or not str(item.media_id).isdigit():
            return None
        base = f"{item.source}:{item.media_id}"
        if item.media_type == "movie":
            return f"movie:{base}"
        if item.media_type == "tv":
            return f"show:{base}"
        if item.season_number is None:
            return None
        if item.media_type == "season":
            return f"season:{base}:{item.season_number}"
        if item.episode_number is None:
            return None
        return f"episode:{base}:{item.season_number}:{item.episode_number}"

    def list_ratings(self):
        """Return every rating, keyed by TMDB id with the other ids as aliases."""
        self._refresh()
        ratings, aliases = {}, {}
        for kind in ("movies", "shows", "seasons", "episodes"):
            page = 1
            while True:
                response = self.send(
                    "GET",
                    f"{API}/sync/ratings/{kind}",
                    params={"page": page, "limit": 1000},
                )
                rows = response.json()
                total = response.headers.get("X-Pagination-Page-Count", "1")
                if not isinstance(rows, list) or not total.isdigit():
                    raise self.unreadable()
                if int(total) > MAX_PAGES:
                    message = gettext_noop("Your Trakt rating list is too large to compare safely.")
                    raise TerminalAdapterError(message)
                for row in rows:
                    self._add(ratings, aliases, row)
                if page >= int(total):
                    break
                page += 1
        self.aliases, self._listing = aliases, ratings
        return ratings

    def _add(self, ratings, aliases, row):
        kind, score = row.get("type"), row.get("rating")
        parent = row.get("movie" if kind == "movie" else "show") or {}
        ids = parent.get("ids") or {}
        names = [f"{ns}:{ids[ns]}" for ns in NAMESPACES if ids.get(ns)]
        if kind not in ("movie", "show", "season", "episode") or not score:
            raise self.unreadable()
        suffix = ""
        if kind == "season":
            suffix = f":{row['season']['number']}"
        elif kind == "episode":
            suffix = f":{row['episode']['season']}:{row['episode']['number']}"
        if not names:
            return  # Nothing Floppy could match it by.
        keys = [f"{kind}:{name}{suffix}" for name in names]
        ratings[keys[0]] = self.normalize_rating(score)
        aliases.update(dict.fromkeys(keys[1:], keys[0]))

    def read_rating(self, external_id):
        """Trakt has no single-title read, so look in the listing."""
        if self._listing is None:
            self.list_ratings()
        key = self.aliases.get(external_id, external_id)
        return RemoteRating(self._listing.get(key))

    def write_rating(self, external_id, *, score):
        """Add or remove one rating."""
        self._refresh()
        kind, namespace, media_id, *numbers = external_id.split(":")
        entry = {
            "ids": {namespace: int(media_id) if media_id.isdigit() else media_id}
        }
        rating = {} if score is None else {"rating": int(score)}
        if kind == "season":
            entry["seasons"] = [{"number": int(numbers[0]), **rating}]
        elif kind == "episode":
            entry["seasons"] = [
                {
                    "number": int(numbers[0]),
                    "episodes": [{"number": int(numbers[1]), **rating}],
                }
            ]
        else:
            entry.update(rating)
        path = "sync/ratings" if score is not None else "sync/ratings/remove"
        body = {"movies" if kind == "movie" else "shows": [entry]}
        result = self.json("POST", f"{API}/{path}", json=body) or {}
        self._listing = None
        if any((result.get("not_found") or {}).values()):
            message = "Trakt does not have this title."
            raise TerminalAdapterError(message)


def tokens_to_secret(tokens):
    """Return what to store from a Trakt token reply."""
    if not isinstance(tokens, dict) or not tokens.get("access_token"):
        message = gettext_noop("Trakt returned no login.")
        raise TerminalAdapterError(message)
    return {
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token", ""),
        "expires_at": time.time() + tokens.get("expires_in", 0),
    }


def build_adapter(binding):
    """Return the adapter for a connected Trakt profile."""
    return build(TraktRatingAdapter, binding, "trakt")
