"""Read a Netflix viewing-history export: its columns, dates and title labels.

Netflix writes the file in the account's language, so ``Title,Date`` may be
``Titre,Date`` and ``Season 2`` may be ``Temporada 2``.  Everything here is
text handling; matching a title to TMDB is ``netflix.py``'s job.
"""

import re
from collections import Counter
from datetime import datetime

from django.utils import timezone

from app.models import MediaTypes

# Season labels by the language that uses them.  "Temporada" is Spanish and
# Portuguese; ``detect_language`` tells those apart by the other words.
_SEASON_WORDS = {
    "staffel": "de",
    "saison": "fr",
    "temporada": "es",
    "stagione": "it",
    "seizoen": "nl",
    "säsong": "sv",
    "sæson": "da",
    "sesong": "no",
    "kausi": "fi",
    "sezon": "pl",
}
_EPISODE_WORDS = {
    "folge": "de",
    "épisode": "fr",
    "episodio": "es",
    "episódio": "pt",
    "aflevering": "nl",
    "avsnitt": "sv",
    "afsnit": "da",
    "jakso": "fi",
    "odcinek": "pl",
}
_LIMITED_WORDS = (
    "miniserie", "limited series", "mini-série", "minissérie", "miniseries",
    "série limitée", "serie limitada", "série limitada", "minisérie",
)
_PART_WORDS = r"teil|part|parte|partie|deel|del|część|osa"
_SEASON_LABELS = "|".join(("season", *_SEASON_WORDS))
_EPISODE_LABELS = "|".join(("episode", *_EPISODE_WORDS))

# Labels that mark a row as a series episode.  They are matched as whole
# words so a movie title that merely contains one of the words stays a movie.
_SEASON_RE = re.compile(rf"\b(?:{_SEASON_LABELS})\s*(\d+)", re.IGNORECASE)
_EPISODE_RE = re.compile(rf"\b(?:{_EPISODE_LABELS})\s*(\d+)", re.IGNORECASE)
# A standalone "Part N"/"Teil N" segment names a season (Disenchantment,
# Inside Job); after a known season it names a part of one episode instead
# ("It's Time: Part 2") and is ignored.
_PART_SEGMENT_RE = re.compile(rf"^(?:{_PART_WORDS})\s*(\d+)$", re.IGNORECASE)
# Netflix labels anthology seasons as "Volume N" (Love, Death & Robots);
# like a part segment it only counts as a season with a trailing segment,
# so a two-part movie title keeps its movie status.
_VOL_SEGMENT_RE = re.compile(r"^(?:volumen?|volym)\s*(\d+)$", re.IGNORECASE)
# A whole segment that is one of the labels, e.g. "Season 8", "Limited
# Series" or "Part 5".  Used to find the series prefix and the episode
# title.  Words that are ordinary ones in their language ("del", "parte")
# only count with a number behind them.  "Collection 5" is Netflix's own
# numbering, so it ends the series name but never names a season.
_SEGMENT_MARKER_RE = re.compile(
    r"^(?:(?:staffel|season|folge|episode|teil|part)\b"
    rf"|(?:{'|'.join(map(re.escape, _LIMITED_WORDS))})\b"
    rf"|(?:{_SEASON_LABELS}|{_EPISODE_LABELS}|{_PART_WORDS}|collection)\s*\d)",
    re.IGNORECASE,
)
# A standalone "Part N"/"Teil N" or "Volume N" segment names a season and
# needs something after it; two segments could be a two-part movie title.
_STANDALONE_SEASON_MIN_SEGMENTS = 3
# Netflix logs trailers it autoplayed: "Show: Season 2 (Trailer)",
# "Movie: Trailer" and internal "…_hook_primary_16x9" clips.  Only a whole
# last segment or a closing bracket counts ("Trailer Park Boys" is a show).
_TRAILER_RE = re.compile(
    r":\s*(?:official\s+|(?:season|staffel)\s*\d+\s+)?(?:trailer|teaser)(?:\s*\d+)?$"
    r"|\((?:[^()]*\s)?(?:trailer|teaser)(?:\s*\d+)?\)$"
    r"|_hook(?:_|$)",
    re.IGNORECASE,
)

_TITLE_HEADERS = {
    "title", "titel", "titre", "título", "titulo", "titolo", "tytuł",
    "tittel", "nimi", "otsikko", "ba\u015fl\u0131k", "タイトル", "제목", "标题",
}
_DATE_HEADERS = {
    "date", "datum", "fecha", "data", "dato", "päivämäärä", "tarih",
    "日付", "날짜", "日期",
}
_ENGLISH_TITLE_HEADER = "title"
_TWO_COLUMNS = 2

# Netflix dates carry a two-digit year (M/D/YY or D/M/YY); it is rolled to
# the 1900s at/above this pivot and to the 2000s below it.
_DATE_RE = re.compile(r"^(\d{1,4})([/.\-])\s*(\d{1,2})\2\s*(\d{4}|\d{1,2})\.?$")
_YEAR_DIGITS = 4
_MONTH_MAX = 12
_TWO_DIGIT_YEAR_MAX = 99
_YEAR_CENTURY_PIVOT = 70


def _decode_csv(file):
    """Decode an uploaded CSV file's bytes, tolerating non-UTF-8 exports."""
    raw_file = file.read()
    try:
        return raw_file.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        return raw_file.decode("latin-1").splitlines()


def _normalize_rows(rows):
    """Map localized headers (``Titel,Datum``, ``Título,Fecha``) onto Title/Date.

    A two-column file whose headers are not known is still readable: the
    column that holds dates is the date and the other one is the title.
    """
    if not rows:
        return rows
    header_map = {}
    keys = [key for key in rows[0] if key is not None]
    for key in keys:
        lowered = key.strip().casefold()
        if lowered in _TITLE_HEADERS:
            header_map[key] = "Title"
        elif lowered in _DATE_HEADERS:
            header_map[key] = "Date"
    if len(header_map) < _TWO_COLUMNS and len(keys) == _TWO_COLUMNS:
        dated = {
            key: sum(bool(_DATE_RE.match((row.get(key) or "").strip())) for row in rows)
            for key in keys
        }
        first, second = keys
        if dated[first] != dated[second]:
            date_key = max(keys, key=dated.get)
            title_key = second if date_key == first else first
            header_map = {title_key: "Title", date_key: "Date"}
    if not header_map:
        return rows
    return [
        {header_map.get(key, key): value for key, value in row.items() if key is not None}
        for row in rows
    ]


def _detect_date_layout(dates, default="mdy"):
    """Guess ``mdy`` vs ``dmy`` from any component that can only be a day.

    Netflix exports dates in the account's locale, both two-digit
    (``11/20/26``) and single-digit (``10/7/18``).  When neither component
    ever exceeds 12 the file is ambiguous and ``default`` decides.
    """
    for raw in dates:
        match = _DATE_RE.match(raw)
        if not match or len(match.group(1)) == _YEAR_DIGITS:
            continue
        if int(match.group(1)) > _MONTH_MAX:
            return "dmy"
        if int(match.group(3)) > _MONTH_MAX:
            return "mdy"
    return default


def _parse_netflix_date(raw, layout):
    """Parse one export date, or None when unparseable.

    Slashes and hyphens follow the file's ``layout``, dots always mean day
    first, and a leading four-digit year is ISO order.
    """
    match = _DATE_RE.match((raw or "").strip())
    if not match:
        return None
    first, separator, second, third = match.groups()
    if len(first) == _YEAR_DIGITS:
        year, month, day = int(first), int(second), int(third)
    else:
        year = int(third)
        if year <= _TWO_DIGIT_YEAR_MAX:
            year += 1900 if year >= _YEAR_CENTURY_PIVOT else 2000
        month_first = layout == "mdy" and separator != "."
        month, day = (
            (int(first), int(second)) if month_first else (int(second), int(first))
        )
    try:
        return datetime(
            year,
            month,
            day,
            tzinfo=timezone.get_current_timezone(),
        )
    except ValueError:
        return None


def has_english_header(lines):
    """Whether the file starts with Netflix's English ``Title`` column."""
    first = next(iter(lines), "").split(",")[0]
    return first.strip().strip('"').casefold() == _ENGLISH_TITLE_HEADER


def parse_dates(rows, *, month_first=True):
    """Return one date (or None) per row, filling gaps the file itself answers.

    The export is in viewing order, so an unreadable date between two rows
    of the same day can only be that day.  ``month_first`` decides a file in
    which no date tells the two orders apart.
    """
    raw_dates = [(row.get("Date") or "").strip() for row in rows]
    layout = _detect_date_layout(raw_dates, "mdy" if month_first else "dmy")
    parsed = [_parse_netflix_date(raw, layout) for raw in raw_dates]

    following = [None] * len(parsed)
    upcoming = None
    for index in range(len(parsed) - 1, -1, -1):
        following[index] = upcoming
        upcoming = parsed[index] or upcoming
    previous = None
    for index, value in enumerate(parsed):
        if value is not None:
            previous = value
        elif previous is not None and previous == following[index]:
            parsed[index] = previous
    return parsed


def detect_language(titles):
    """Return the export's language as a TMDB code, or None when unclear."""
    seen = Counter()
    for title in titles:
        lowered = title.casefold()
        for words in (_SEASON_WORDS, _EPISODE_WORDS):
            for word, language in words.items():
                if re.search(rf"\b{word}\s*\d", lowered):
                    seen[language] += 1
        if re.search(r"\b(?:season|limited series)\b", lowered):
            seen["en"] += 1
    if not seen:
        return None
    language = seen.most_common(1)[0][0]
    # "Temporada" alone cannot tell Portuguese from Spanish; "episódio" can.
    if language == "es" and seen["pt"]:
        return "pt"
    return language


def is_trailer(title):
    """Whether a row is a trailer Netflix logged rather than a watch."""
    return _TRAILER_RE.search(title) is not None


def _marker_segment(part, total_segments):
    """Check whether a title segment starts the coordinate part of a title.

    Numbered label segments always count; a standalone ``Part N``/``Teil
    N``/``Volume N`` counts only with a trailing segment, because two
    segments could be a two-part movie title.
    """
    if _PART_SEGMENT_RE.match(part) or _VOL_SEGMENT_RE.match(part):
        return total_segments >= _STANDALONE_SEASON_MIN_SEGMENTS
    return _SEGMENT_MARKER_RE.match(part) is not None


def _split_title(title):
    """Split a Netflix title into (query, media_type, season, episode).

    A plain title is a movie.  The first labelled segment ends the series
    name, so a show whose own name contains a colon keeps it ("Tour de
    France: Unchained: Season 3: …"); the coordinates come from the labels.
    A standalone ``Part``/``Teil``/``Volume`` segment after the series name
    is a season (``Disenchantment: Part 5: …``); ``Teil 2`` inside an
    already labelled episode names a part of that episode, not its number.
    A limited series that labels its episodes ``Part 1`` … ``Part N``
    carries the episode number there.
    """
    lowered = title.lower()
    limited_series = any(word in lowered for word in _LIMITED_WORDS)
    season_match = _SEASON_RE.search(title)
    episode_match = _EPISODE_RE.search(title)
    parts = [part.strip() for part in title.split(":")]
    first_marker = next(
        (
            index
            for index in range(1, len(parts))
            if _marker_segment(parts[index], len(parts))
        ),
        None,
    )
    if not limited_series and first_marker is None:
        return title, MediaTypes.MOVIE.value, None, None
    query = (
        ": ".join(parts[:first_marker]) if first_marker is not None else title
    )
    season_number = int(season_match.group(1)) if season_match else None
    if season_number is None and first_marker is not None:
        standalone = (
            _PART_SEGMENT_RE.match(parts[first_marker])
            or _VOL_SEGMENT_RE.match(parts[first_marker])
        )
        if standalone:
            season_number = int(standalone.group(1))
    if limited_series and season_number is None:
        season_number = 1
    episode_number = int(episode_match.group(1)) if episode_match else None
    if (
        episode_number is None
        and season_number == 1
        and first_marker is not None
    ):
        tail = parts[first_marker + 1 :]
        if tail and all(
            _SEGMENT_MARKER_RE.match(part) or _PART_SEGMENT_RE.match(part)
            for part in parts[first_marker:]
        ):
            # "…: Limited Series: Part 6": the part label is the episode.
            part_match = _PART_SEGMENT_RE.match(tail[-1])
            if part_match:
                episode_number = int(part_match.group(1))
    return (
        query,
        MediaTypes.TV.value,
        season_number,
        episode_number,
    )


def _episode_title(title, query):
    """Return the trailing episode title of a series row, or None.

    Drops the series prefix, the label segments (``Season 8``,
    ``Limited Series``, ``Volume 3`` …) and a trailing part-of-episode
    segment, so ``"Weeds: Season 8: It's Time: Part 2"`` yields
    ``"It's Time"``.
    """
    if query == title:
        return None
    title_parts = [part.strip() for part in title.split(":")]
    tail = title_parts[len(query.split(":")):]
    while tail and (
        _SEGMENT_MARKER_RE.match(tail[0]) or _VOL_SEGMENT_RE.match(tail[0])
    ):
        tail = tail[1:]
    if len(tail) > 1 and _PART_SEGMENT_RE.match(tail[-1]):
        tail = tail[:-1]
    return " ".join(part for part in tail if part) or None
