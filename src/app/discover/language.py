"""Discover Languages: which movie and TV suggestions a user sees first, or at all.

A title matches when any language a provider reports for it is selected. Trakt
reports spoken languages and an original language, TMDB list results only an
original language; no title costs an extra request. Neither says which audio
track a copy has.

Only new suggestions are affected. Anything the user already tracks (planned,
in progress, completed...), rewatches, search and the RSS feeds are untouched.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.models import MediaTypes, Status
from app.providers import tmdb
from users.models import DiscoverLanguageModeChoices

if TYPE_CHECKING:
    from app.discover.schemas import CandidateItem

logger = logging.getLogger(__name__)

LANGUAGE_MEDIA_TYPES = {MediaTypes.MOVIE.value, MediaTypes.TV.value}
# ISO 639-1 codes, which is what TMDB and Trakt report.
LANGUAGE_CODE_LENGTH = 2
# Rows built from the user's own library are never filtered.
EXEMPT_ROW_KEYS = {"clear_out_next", "comfort_rewatches"}


def normalize_language_codes(values) -> list[str]:
    """Return lower-case two-letter codes, without blanks or repeats."""
    codes: list[str] = []
    for value in values or []:
        code = str(value or "").strip().lower()
        if len(code) == LANGUAGE_CODE_LENGTH and code.isalpha() and code not in codes:
            codes.append(code)
    return codes


def language_choices() -> list[tuple[str, str]]:
    """Return the languages that can be picked, as (code, English name).

    Empty when TMDB cannot be reached.
    """
    try:
        choices = tmdb.metadata_languages()
    except Exception as error:
        logger.warning("Could not load Discover languages: %s", error)
        return []
    return [(code, name) for code, name in choices if normalize_language_codes([code])]


def clean_language_selection(values) -> list[str]:
    """Keep the codes that name a real language.

    When the list is unavailable, well-formed codes are kept as sent, so an
    outage never erases a saved selection.
    """
    codes = normalize_language_codes(values)
    known = {code for code, _name in language_choices()}
    return [code for code in codes if code in known] if known else codes


def active_mode(user, media_type: str, row_key: str) -> str:
    """Return the mode that applies to one row; ``all`` when nothing does."""
    if media_type not in LANGUAGE_MEDIA_TYPES or row_key in EXEMPT_ROW_KEYS:
        return DiscoverLanguageModeChoices.ALL.value
    if not normalize_language_codes(user.discover_languages):
        return DiscoverLanguageModeChoices.ALL.value
    return user.discover_language_mode or DiscoverLanguageModeChoices.ALL.value


def preference_signature(user, media_type: str, row_key: str) -> str:
    """Identify the choice a cached row was built with ('' means unfiltered)."""
    mode = active_mode(user, media_type, row_key)
    if mode == DiscoverLanguageModeChoices.ALL.value:
        return ""
    codes = ",".join(sorted(normalize_language_codes(user.discover_languages)))
    return f"{mode}:{codes}"


def apply_language_preference(
    user,
    media_type: str,
    row_key: str,
    candidates: list[CandidateItem],
) -> list[CandidateItem]:
    """Reorder or filter candidates, keeping their order within each group."""
    mode = active_mode(user, media_type, row_key)
    if mode == DiscoverLanguageModeChoices.ALL.value or not candidates:
        return candidates

    from app.discover.filters import get_tracked_keys_by_media_type

    selected = set(normalize_language_codes(user.discover_languages))
    tracked = get_tracked_keys_by_media_type(
        user,
        media_type,
        statuses=set(Status.values),
    )
    matching: list[CandidateItem] = []
    others: list[CandidateItem] = []
    for candidate in candidates:
        if candidate.identity() in tracked or selected.intersection(
            candidate.languages
        ):
            matching.append(candidate)
        else:
            others.append(candidate)
    if mode == DiscoverLanguageModeChoices.ONLY.value:
        return matching
    return matching + others
