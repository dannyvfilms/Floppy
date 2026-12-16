"""Shared concepts behind differently worded provider labels.

Providers describe the same subject in their own words: one source says
"Sci-Fi", another "Science Fiction"; a creator tags a video "crypto", another
"cryptocurrency". Your Media Story groups by concept so that a shared interest
counts once per piece of media and across sources, instead of splitting into
near-identical subjects.

The mapping is deliberately conservative and deterministic:

- Two labels share a concept only when this table says they are the same thing.
  There is no stemming, similarity or model, so nothing merges by accident.
- A related concept (Bitcoin within cryptocurrency) is recorded as a parent
  link, never as equivalence, and does not change what is counted.
- A label with no entry keeps its own normalized form, exactly as before.

Bump ``CONCEPT_VERSION`` whenever an alias is added, moved or removed, so a
stored result can say which table produced it.
"""

import re
import unicodedata

CONCEPT_VERSION = 1

# Short ambiguous forms ("ai", "sf") are left out on purpose: they mean
# different things in different media, and a wrong merge is worse than a miss.
# concept key -> (display label, aliases). Aliases are written as providers
# write them; they are normalized below, so case and punctuation do not matter.
_CONCEPTS = {
    "cryptocurrency": (
        "Cryptocurrency",
        ["crypto", "cryptocurrency", "cryptocurrencies", "crypto currency",
         "digital currency", "digital currencies"],
    ),
    "science-fiction": (
        "Science Fiction",
        ["sci fi", "scifi", "science fiction"],
    ),
    "role-playing": (
        "Role-playing (RPG)",
        ["rpg", "role playing", "role playing game", "role playing games",
         "role playing rpg"],
    ),
    "artificial-intelligence": (
        "Artificial Intelligence",
        ["artificial intelligence"],
    ),
    "hip-hop": ("Hip Hop", ["hip hop", "hiphop"]),
    "formula-1": ("Formula 1", ["formula 1", "formula one", "f1"]),
    "world-war-ii": (
        "World War II",
        ["world war ii", "world war 2", "world war two", "ww2", "wwii"],
    ),
    "dungeons-and-dragons": (
        "Dungeons & Dragons",
        ["dungeons and dragons", "dungeons dragons", "d and d", "dnd"],
    ),
    "true-crime": ("True Crime", ["true crime"]),
    "video-game-music": (
        "Video Game Music",
        ["video game music", "videogame music", "game music", "vgm"],
    ),
}

# Concept -> broader concept. Relatedness only: it never merges counts.
_PARENTS = {
    "bitcoin": "cryptocurrency",
    "ethereum": "cryptocurrency",
    "blockchain": "cryptocurrency",
}


def normalize(label):
    """Fold a label to comparable form: width, case, punctuation, spacing."""
    text = unicodedata.normalize("NFKC", str(label or "")).casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"[^\w\s]|_", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _alias_table():
    table = {}
    for key, (label, aliases) in _CONCEPTS.items():
        for alias in [label, *aliases]:
            table[normalize(alias)] = key
    return table


_ALIASES = _alias_table()


def resolve(label):
    """Return ``(concept key, display label)`` for a known label, else None."""
    key = _ALIASES.get(normalize(label))
    if key is None:
        return None
    return key, _CONCEPTS[key][0]


def parent_of(label):
    """Return the broader concept key for a related label, else None."""
    return _PARENTS.get(normalize(label))
