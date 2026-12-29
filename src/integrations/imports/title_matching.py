"""Shared title normalisation for matching imported names.

Game stores decorate titles in ways IGDB doesn't -- trademark symbols,
platform suffixes, edition names, publisher brand prefixes. These helpers
strip that decoration so a name search can recover the base title. The
platform-specific store suffix pattern (Xbox's "(Windows)", PlayStation's
"PS4 & PS5", ...) is supplied by each importer; everything else is common.
"""

import re
import unicodedata

DASHES = "-" + chr(0x2013) + chr(0x2014)  # hyphen, en dash, em dash
TRADEMARK_RE = re.compile(r"[®™©]")
# Curly apostrophes and superscript digits never appear in IGDB names.
CHAR_NORMALIZATIONS = str.maketrans(
    {"\u2018": "'", "\u2019": "'", "\u00b2": " 2", "\u00b3": " 3"},
)
BRACKETED_TITLE_RE = re.compile(r"^\[(.+)\]$")

# Edition suffixes and publisher brand prefixes rename the same game; IGDB
# indexes the plain title.
EDITION_SUFFIX_RE = re.compile(
    r"\s*(?:[" + DASHES + r":]\s*)?(?:"
    r"(?:definitive|standard|ultimate|deluxe|complete|enhanced|gold|special|"
    r"digital|campaign|game\s+of\s+the\s+year|goty)\s+edition"
    r"|base\s+game"
    r"|complete"
    r")\s*$",
    re.IGNORECASE,
)
BRAND_PREFIX_RE = re.compile(r"^(?:ea\s+sports|ea|disney)\s+", re.IGNORECASE)


def search_names(name, store_suffix_re):
    """Yield search candidates, most faithful first.

    The title as the store reports it, then simplified, then with
    edition/brand decorations stripped. Numeral variants ("Alan Wake 2" vs
    "Alan Wake II") are covered by the IGDB search matching alternative names.
    """
    simplified = simplify_title(name, store_suffix_re)
    seen = []
    for candidate in (name, simplified, strip_decorations(simplified)):
        cleaned = candidate.strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
            yield cleaned


def simplify_title(name, store_suffix_re):
    """Strip trademark symbols and store decorations from a title."""
    simplified = TRADEMARK_RE.sub("", name).translate(CHAR_NORMALIZATIONS)
    # Applied repeatedly: "Ghost Recon Breakpoint - Xbox Series X|S (Windows)".
    while True:
        stripped = store_suffix_re.sub("", simplified).strip(" " + DASHES + ":")
        if stripped == simplified or not stripped:
            break
        simplified = stripped
    bracketed = BRACKETED_TITLE_RE.match(simplified)
    if bracketed:
        simplified = bracketed.group(1)
    return " ".join(simplified.split())


def strip_decorations(name):
    """Strip edition suffixes and publisher brand prefixes from a title."""
    stripped = EDITION_SUFFIX_RE.sub("", name).strip(" " + DASHES + ":")
    stripped = BRAND_PREFIX_RE.sub("", stripped).strip()
    return stripped or name


def normalize_name(value):
    """Casefold and strip punctuation while keeping non-ASCII letters.

    The old form was ``re.sub(r"[^a-z0-9]+", " ", value.lower())``, which
    deleted every non-ASCII character: a Cyrillic or Japanese title
    normalised to the empty string and so could never match a provider
    result, and accented Latin titles were degraded below
    TITLE_MATCH_THRESHOLD (see #861).

    Accents are folded off Latin letters, so "Zeitbrüch" still matches
    "Zeitbruch". They are *not* folded off other scripts, where a
    combining mark changes the word rather than its spelling: stripping
    them would collapse Japanese は/ば/ぱ and the Cyrillic ye/yo pair,
    scoring different works as a perfect match and letting a provider
    overwrite the item's metadata with another book's.
    """
    decomposed = unicodedata.normalize("NFKD", str(value or ""))
    kept = []
    base_is_ascii = False
    for char in decomposed:
        if unicodedata.combining(char):
            # NFKD decomposes an accented Latin letter to an ASCII base
            # plus its mark, so an ASCII base is exactly the case where
            # dropping the mark is a spelling variant rather than a
            # different character.
            if not base_is_ascii:
                kept.append(char)
            continue
        base_is_ascii = char.isascii()
        kept.append(char)
    # Recompose so a mark kept above rejoins its base into a single
    # alphanumeric character; left bare it would read as punctuation
    # below and split the word in half.
    recomposed = unicodedata.normalize("NFC", "".join(kept))
    normalized = re.sub(r"[\W_]+", " ", recomposed.casefold())
    return re.sub(r"\s+", " ", normalized).strip()
