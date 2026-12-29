"""TVmaze votes for shows and episodes (integers 1-10). Needs TVmaze Premium."""

from django.core.cache import cache

from app.models import Sources
from integrations.state.adapters.base import RemoteRating, TerminalAdapterError
from integrations.state.adapters.rating_http import HttpRatingAdapter, NotFound, build

API = "https://api.tvmaze.com"
LOOKUP_SECONDS = 7 * 24 * 60 * 60


class TVmazeRatingAdapter(HttpRatingAdapter):
    """Use the premium user API; show and episode ids come from public lookups."""

    label = "TVmaze"
    media_types = ("tv", "episode")

    def headers(self):
        """Send nothing extra: the user API uses a basic login."""
        return {}

    def send(self, method, url, **kwargs):
        """Sign only the calls that reach the user's own votes."""
        if url.startswith(f"{API}/v1/"):
            kwargs["auth"] = (self.login.username, self.login.secret.get("api_key", ""))
        return super().send(method, url, **kwargs)

    def _lookup(self, key, url, params):
        """Return a TVmaze id from a public lookup, remembering misses too."""
        cache_key = f"tvmaze_rating_{key}"
        found = cache.get(cache_key)
        if found is None:
            try:
                found = (self.json("GET", url, params=params) or {}).get("id") or 0
            except NotFound:
                found = 0
            cache.set(cache_key, found, LOOKUP_SECONDS)
        return found or None

    def _show_id(self, item):
        external = item.provider_external_ids or {}
        tvdb = (
            item.media_id
            if item.source == Sources.TVDB.value
            else external.get("tvdb_id")
        )
        if tvdb:
            params, key = {"thetvdb": tvdb}, f"tvdb_{tvdb}"
        elif imdb := external.get("imdb_id"):
            params, key = {"imdb": imdb}, f"imdb_{imdb}"
        else:
            return None
        return self._lookup(key, f"{API}/lookup/shows", params)

    def resolve_external_id(self, item):
        """Map through TVDB or IMDb ids, never a title."""
        if item.source not in (Sources.TMDB.value, Sources.TVDB.value):
            return None
        if getattr(item, "episode_order_id", None):
            return None
        if item.media_type == "tv":
            show = self._show_id(item)
            return f"shows/{show}" if show else None
        if item.media_type != "episode" or not item.episode_number:
            return None
        show_item = (
            type(item)
            .objects.filter(source=item.source, media_type="tv", media_id=item.media_id)
            .first()
        )
        show = self._show_id(show_item or item)
        if not show or item.season_number is None:
            return None
        episode = self._lookup(
            f"episode_{show}_{item.season_number}_{item.episode_number}",
            f"{API}/shows/{show}/episodebynumber",
            {"season": item.season_number, "number": item.episode_number},
        )
        return f"episodes/{episode}" if episode else None

    def list_ratings(self):
        """Return every show and episode vote."""
        ratings = {}
        for kind, field in (("shows", "show_id"), ("episodes", "episode_id")):
            rows = self.json("GET", f"{API}/v1/user/votes/{kind}")
            if not isinstance(rows, list):
                raise self.unreadable()
            for row in rows:
                ratings[f"{kind}/{row[field]}"] = self.normalize_rating(row["vote"])
        return ratings

    def read_rating(self, external_id):
        """Return one vote; a missing vote is a known unrated title."""
        try:
            data = self.json("GET", f"{API}/v1/user/votes/{external_id}")
        except NotFound:
            return RemoteRating(None)
        return RemoteRating(self.normalize_rating(data["vote"]))

    def write_rating(self, external_id, *, score):
        """Set or remove one vote."""
        url = f"{API}/v1/user/votes/{external_id}"
        try:
            if score is None:
                self.json("DELETE", url)
            else:
                self.json("PUT", url, json={"vote": int(score)})
        except NotFound as error:
            if score is not None:
                message = "TVmaze does not have this title."
                raise TerminalAdapterError(message) from error


def build_adapter(binding):
    """Return the adapter for the connected TVmaze account."""
    return build(TVmazeRatingAdapter, binding, "tvmaze")
