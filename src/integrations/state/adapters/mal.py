"""MyAnimeList scores, read only.

Sending stays with the existing MyAnimeList sync (``integrations.mal_sync``),
which already writes each score as it is edited. A second writer would fight it.
"""

from django.utils.translation import gettext_noop

from app.models import Sources
from integrations import mal_sync
from integrations.models import CAPABILITY_RATING_PULL
from integrations.state.adapters.base import RemoteRating, TerminalAdapterError
from integrations.state.adapters.rating_http import (
    MAX_PAGES,
    HttpRatingAdapter,
    NotFound,
    build,
)

API = "https://api.myanimelist.net/v2"


class MALRatingAdapter(HttpRatingAdapter):
    """Whole scores 1-10; 0 means unrated."""

    label = "MyAnimeList"
    media_types = ("anime", "manga")
    CAPABILITIES = frozenset({CAPABILITY_RATING_PULL})

    def headers(self):
        """Use the OAuth token the MyAnimeList connection already keeps."""
        try:
            token = mal_sync.get_valid_access_token(self.login.record)
        except mal_sync.MALAuthError as error:
            raise TerminalAdapterError(str(error)) from error
        return {"Authorization": f"Bearer {token}"}

    def resolve_external_id(self, item):
        """Only titles tracked from MyAnimeList itself."""
        if item.source != Sources.MAL.value or item.media_type not in self.media_types:
            return None
        return f"{item.media_type}/{item.media_id}"

    def list_ratings(self):
        """Return every scored title on both lists."""
        ratings = {}
        for kind in self.media_types:
            url = f"{API}/users/@me/{kind}list"
            params = {"fields": "list_status", "limit": 1000, "nsfw": "true"}
            for _ in range(MAX_PAGES):
                data = self.json("GET", url, params=params)
                if not isinstance(data, dict) or "data" not in data:
                    raise self.unreadable()
                for row in data["data"]:
                    if score := row["list_status"].get("score"):
                        ratings[f"{kind}/{row['node']['id']}"] = self.normalize_rating(
                            score
                        )
                url, params = (data.get("paging") or {}).get("next"), None
                if not url:
                    break
            else:
                raise self.unreadable()
        return ratings

    def read_rating(self, external_id):
        """Return one title's score; a title off the list is unrated."""
        try:
            data = self.json(
                "GET", f"{API}/{external_id}", params={"fields": "my_list_status"}
            )
        except NotFound:
            return None
        score = ((data or {}).get("my_list_status") or {}).get("score")
        return RemoteRating(self.normalize_rating(score) if score else None)

    def write_rating(self, external_id, *, score):
        """Never called: this adapter does not offer sending."""
        message = gettext_noop("Send ratings through the MyAnimeList sync.")
        raise TerminalAdapterError(message)


def build_adapter(binding):
    """Return the adapter for the connected MyAnimeList profile."""
    return build(MALRatingAdapter, binding, "mal")
