"""Backloggd community game scores, read from the public game page.

Backloggd has no API or token, so this reads the same public page a browser
does. It stays off unless ``BACKLOGGD_ENABLED`` is set, sends no account
details, and gives no score at all when the page does not look as expected.
"""

from __future__ import annotations

import json
import re

from django.conf import settings

from app.providers import services

PROVIDER = "backloggd"
SITE_URL = "https://backloggd.com"
# Backloggd game addresses are IGDB slugs: https://www.igdb.com/games/<slug>.
_IGDB_SLUG_RE = re.compile(r"igdb\.com/games/([a-z0-9-]+)/?$")


class PageFormatError(Exception):
    """Raised when a page cannot be read, so a cached score is left alone."""


def is_enabled():
    """Return whether the operator has turned Backloggd on."""
    return settings.BACKLOGGD_ENABLED


def slug_from_igdb_url(url):
    """Return the game slug in an IGDB game page address, or None."""
    match = _IGDB_SLUG_RE.search(url or "")
    return match.group(1) if match else None


def game_url(slug):
    """Return the Backloggd page address for a slug."""
    return f"{SITE_URL}/games/{slug}/"


def parse_game_page(html):
    """Return ``{"game_id", "rating", "count"}``, or None for "game not found".

    Backloggd answers a missing game with a normal page, so ``#game-page-meta``
    is what tells a real game page apart. That error page shows other games, so
    nothing else on it may be read. ``rating`` is None for an unrated game.
    """
    # Imported here so starting the web process does not load it.
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    if soup.find(id="game-page-meta") is None:
        return None
    owner = soup.select_one(".game-cover[game_id]") or soup.select_one("[game_id]")
    if owner is None or not owner["game_id"].isdigit():
        message = "no game id on the game page"
        raise PageFormatError(message)
    page = {"game_id": owner["game_id"], "rating": None, "count": None}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.get_text(), strict=False)
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "AggregateRating":
            continue
        try:
            rating = float(data["ratingValue"])
            count = int(data["ratingCount"])
        except (KeyError, TypeError, ValueError) as error:
            message = "unreadable rating block"
            raise PageFormatError(message) from error
        if not 0 <= rating <= 5 or count < 0:  # noqa: PLR2004
            message = "rating out of range"
            raise PageFormatError(message)
        if count:
            page.update(rating=rating, count=count)
        break
    return page


def fetch_game_page(slug):
    """Fetch and parse one game page. Slugs come only from IGDB addresses."""
    html = services.api_request(
        PROVIDER,
        "GET",
        game_url(slug),
        response_format="text",
    )
    return parse_game_page(html)
