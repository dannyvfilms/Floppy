"""MangaBaka library ratings (0-100). Only series already in the library."""

from decimal import Decimal

from cryptography.fernet import InvalidToken
from django.utils.translation import gettext_noop

from app.models import Sources
from app.providers import mangabaka
from integrations.imports.helpers import decrypt
from integrations.state.adapters.base import RemoteRating, TerminalAdapterError
from integrations.state.adapters.rating_http import (
    MAX_PAGES,
    HttpRatingAdapter,
    NotFound,
    build,
)


class MangaBakaRatingAdapter(HttpRatingAdapter):
    """Patch only the rating field, so nothing else in the entry changes."""

    label = "MangaBaka"
    media_types = ("manga",)
    step = Decimal("0.1")
    low = Decimal("0.1")

    def headers(self):
        """Use the personal access token the import already stores."""
        try:
            return {"x-api-key": decrypt(self.login.record.api_token)}
        except InvalidToken as error:
            message = gettext_noop("Connect MangaBaka again.")
            raise TerminalAdapterError(message) from error

    def resolve_external_id(self, item):
        """Only titles tracked from MangaBaka itself."""
        if item.source != Sources.MANGABAKA.value or item.media_type != "manga":
            return None
        return str(item.media_id)

    def list_ratings(self):
        """Return every rated series in the library."""
        ratings = {}
        for page in range(1, MAX_PAGES + 1):
            data = self.json(
                "GET",
                f"{mangabaka.base_url}/my/library",
                params={"page": page, "limit": 100},
            )
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                raise self.unreadable()
            for entry in data["data"]:
                if entry.get("rating") is not None:
                    ratings[str(entry["series_id"])] = self.normalize_rating(
                        Decimal(entry["rating"]) / 10
                    )
            if not (data.get("pagination") or {}).get("next"):
                return ratings
        raise self.unreadable()

    def read_rating(self, external_id):
        """Return one entry's rating; not in the library means unknown."""
        try:
            data = self.json("GET", f"{mangabaka.base_url}/my/library/{external_id}")
        except NotFound:
            return None
        rating = ((data or {}).get("data") or {}).get("rating")
        return RemoteRating(
            None if rating is None else self.normalize_rating(Decimal(rating) / 10)
        )

    def write_rating(self, external_id, *, score):
        """Change the rating of an existing entry; never add one."""
        try:
            self.json(
                "PATCH",
                f"{mangabaka.base_url}/my/library/{external_id}",
                json={"rating": None if score is None else int(score * 10)},
            )
        except NotFound as error:
            message = gettext_noop("Not in your MangaBaka library.")
            raise TerminalAdapterError(message) from error


def build_adapter(binding):
    """Return the adapter for the connected MangaBaka token."""
    return build(MangaBakaRatingAdapter, binding, "mangabaka")
