"""Hardcover book ratings (0.5-5 stars). Only books already in the library."""

from decimal import Decimal

from django.utils.translation import gettext_noop

from app.models import Sources
from app.providers import hardcover
from integrations.state.adapters.base import (
    RemoteRating,
    TerminalAdapterError,
    TransientAdapterError,
)
from integrations.state.adapters.rating_http import MAX_PAGES, HttpRatingAdapter, build

PAGE = 500
LIST_QUERY = """
query Ratings($offset: Int!) {
  me { user_books(limit: 500, offset: $offset, order_by: {id: asc}) {
    id book_id rating } }
}"""
ONE_QUERY = """
query Rating($book: Int!) {
  me { user_books(where: {book_id: {_eq: $book}}, limit: 1) { id book_id rating } }
}"""
UPDATE = """
mutation Rate($id: Int!, $rating: numeric) {
  update_user_book(id: $id, object: {rating: $rating}) { error }
}"""


class HardcoverRatingAdapter(HttpRatingAdapter):
    """Update the rating on the user's own book entry and nothing else."""

    label = "Hardcover"
    media_types = ("book",)
    # Half stars out of five are whole points out of ten.
    step = Decimal(1)

    def headers(self):
        """Use the user's personal token, never the instance's."""
        return {"Authorization": hardcover._authorization_header(self.user)}

    def resolve_external_id(self, item):
        """Only books tracked from Hardcover itself."""
        if item.source != Sources.HARDCOVER.value or item.media_type != "book":
            return None
        return str(item.media_id) if str(item.media_id).isdigit() else None

    def _graphql(self, query, variables):
        data = self.json(
            "POST",
            hardcover.base_url,
            json={"query": query, "variables": variables},
        )
        if not isinstance(data, dict) or data.get("errors"):
            message = gettext_noop("Hardcover could not answer. Floppy will try again.")
            raise TransientAdapterError(message)
        return data["data"]

    def _books(self, query, variables):
        me = self._graphql(query, variables).get("me")
        if not me:
            raise self.unreadable()
        return me[0]["user_books"]

    def _score(self, stars):
        return self.normalize_rating(Decimal(str(stars)) * 2)

    def list_ratings(self):
        """Return every rated book in the library."""
        ratings = {}
        for page in range(MAX_PAGES):
            rows = self._books(LIST_QUERY, {"offset": page * PAGE})
            for row in rows:
                if row.get("rating") is not None:
                    ratings[str(row["book_id"])] = self._score(row["rating"])
            if len(rows) < PAGE:
                return ratings
        raise self.unreadable()

    def read_rating(self, external_id):
        """Return one book's rating; not in the library means unknown."""
        rows = self._books(ONE_QUERY, {"book": int(external_id)})
        if not rows:
            return None
        stars = rows[0].get("rating")
        return RemoteRating(None if stars is None else self._score(stars))

    def write_rating(self, external_id, *, score):
        """Change the rating of an existing entry; never add a book."""
        rows = self._books(ONE_QUERY, {"book": int(external_id)})
        if not rows:
            message = gettext_noop("Not in your Hardcover library.")
            raise TerminalAdapterError(message)
        result = self._graphql(
            UPDATE,
            {
                "id": rows[0]["id"],
                "rating": None if score is None else float(score / 2),
            },
        )
        if (result.get("update_user_book") or {}).get("error"):
            message = gettext_noop("Hardcover refused the rating.")
            raise TerminalAdapterError(message)


def build_adapter(binding):
    """Return the adapter for the user's Hardcover token."""
    return build(HardcoverRatingAdapter, binding, "hardcover")
