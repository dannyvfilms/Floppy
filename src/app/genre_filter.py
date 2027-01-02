"""Matching an item against one or more selected genres.

Every surface that filters by genre reads the selection through here, so
"Any", "All" and "Not" mean the same thing in SQL and in Python.
"""

from __future__ import annotations

from functools import reduce
from operator import and_, or_

from django.db.models import Q

GENRE_MODES = ("or", "and", "not")


def genre_values(raw) -> tuple[str, ...]:
    """Return the selected genres from a stored string or a list of strings.

    Genre names are never split on commas: a saved rule or link that names one
    genre keeps meaning exactly that name.
    """
    values = raw if isinstance(raw, (list, tuple)) else (raw,)
    unique = {}
    for value in values:
        text = str(value or "").strip()
        if text:
            unique.setdefault(text.lower(), text)
    return tuple(unique.values())


def genre_mode(raw) -> str:
    """Return a supported genre mode, defaulting to "Any"."""
    mode = str(raw or "").strip().lower()
    return mode if mode in GENRE_MODES else "or"


def genres_q(selected, mode: str = "or", *, field: str = "genres") -> Q:
    """Return the SQL condition for the selection; no selection matches all."""
    # Imported here: the model manager itself reads this module.
    from app.models.manager import JsonArrayHasCI

    conditions = [
        Q(JsonArrayHasCI(field, value.lower())) for value in genre_values(selected)
    ]
    if not conditions:
        return Q()
    if mode == "and":
        return reduce(and_, conditions)
    matched = reduce(or_, conditions)
    return ~matched if mode == "not" else matched


def genres_match(item_genres, selected, mode: str = "or") -> bool:
    """Apply the same rule to genres already loaded in Python."""
    wanted = [value.lower() for value in genre_values(selected)]
    if not wanted:
        return True
    have = {str(genre).strip().lower() for genre in item_genres or []}
    if mode == "and":
        return all(value in have for value in wanted)
    found = any(value in have for value in wanted)
    return not found if mode == "not" else found
