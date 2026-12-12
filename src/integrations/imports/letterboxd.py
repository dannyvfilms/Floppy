"""Import from Letterboxd: the official data-export archive, or its loose CSVs.

The export is a ``.zip`` of CSV files at the archive root (or inside one
wrapper folder, as when a downloaded folder is rezipped): ``watched.csv``,
``diary.csv``, ``ratings.csv``, ``reviews.csv`` and ``watchlist.csv``, plus one
file per custom list under ``lists/``. A single loose CSV is also accepted, in
the official per-file shape or in Letterboxd's import format (``Title``,
``WatchedDate``, ``tmdbID`` ...), which is what Floppy's own Letterboxd export
produces.

Letterboxd's export includes deleted and orphaned content in ``deleted/`` and
``orphaned/`` folders; those are never imported. Likes, comments, followers
and profile files are not imported either.

``LetterboxdExport`` converts the rows into the shapes ``TraktImporter``
expects, so ``LetterboxdImporter`` reuses its modes, progress reporting,
duplicate-play prevention and conservative title matching unchanged, the same
way the WeTrakr importer does. Per-diary-entry data has no Trakt equivalent and
is carried on the history entry under private keys and applied by
``LetterboxdImporter`` when the watch row is created:

- A diary entry's rating becomes that watch's score. ``ratings.csv`` is the
  film's current rating and is applied by the ratings stage afterwards, so it
  wins where both exist; a diary rating is the fallback for films absent from
  ``ratings.csv``.
- A review is attached to the watch row for its diary date, or to the film's
  latest watch when it carries no date. Reviews are private notes; Floppy has
  no spoiler flag for notes, so a review Letterboxd marked as containing
  spoilers is imported as a private note like any other.
- Diary and review tags become tags on the film (Floppy tags items, not
  individual watches), except Letterboxd's ``spoilers`` marker tag.

Quirks of the format handled here:

- Official exports carry no TMDB or IMDb ids, only a title, a year and a
  Letterboxd link that cannot be resolved without scraping letterboxd.com.
  Films therefore resolve through the Trakt importer's title/year search,
  which only accepts a single exact match; anything ambiguous or unfound is
  skipped with a warning. Ids are used when a file does carry them.
- ``watched.csv`` dates are when a film was marked watched, not when it was
  seen, so watched-only films import as undated completions rather than
  inventing a viewing date. Only ``diary.csv`` (and dated reviews) carry
  viewing dates.
- Ratings are half-stars from 0.5 to 5; anything outside that grid is kept
  unrated with a warning. Valid ratings convert to Floppy's 0-10 scale by
  doubling, preserving half-star precision.
"""

import contextlib
import csv
import html
import io
import logging
import re
import zipfile
from datetime import UTC, date
from decimal import Decimal

import app.providers
from app.models import ItemTag, MediaTypes, Sources, Tag
from app.providers import services
from integrations import import_progress
from integrations.imports import helpers
from integrations.imports.helpers import MediaImportError, MediaImportUnexpectedError
from integrations.imports.trakt import TRAKT_UNKNOWN_DATE, TraktImporter
from integrations.matching import normalize_title, unique_title_match

logger = logging.getLogger(__name__)

# The archive is read fully into memory, so cap what an upload can expand to.
MAX_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
MAX_MEMBERS = 10_000

SECTIONS = ("watched", "diary", "ratings", "reviews", "watchlist")
SECTION_FILES = {f"{section}.csv": section for section in SECTIONS}
# Folders whose contents are excluded even though their file names look familiar.
EXCLUDED_FOLDERS = frozenset({"deleted", "orphaned", "likes", "__macosx"})

SPOILER_TAGS = frozenset({"spoiler", "spoilers"})
MAX_TAG_LENGTH = Tag._meta.get_field("name").max_length
MIN_STARS = 0.5
MAX_STARS = 5
MIN_YEAR = 1800
MAX_YEAR = 2200

_TRUTHY = frozenset({"1", "true", "yes", "y", "t"})
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
_TAG_RE = re.compile(r"<[^>]+>")


def _header_key(value):
    """Normalize a column title to a compact key (``Letterboxd URI`` -> ``letterboxduri``)."""
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _pick(row, *keys):
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _int(value):
    try:
        return int(float(value)) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _parse_calendar_date(value):
    """Parse a ``YYYY-MM-DD`` calendar date (an ISO datetime keeps its date part)."""
    match = _DATE_RE.match((value or "").strip())
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _parse_stars(value, rating10=""):
    """Return a valid Letterboxd half-star rating (0.5-5), or ``None``."""
    raw = (value or "").strip()
    if not raw and rating10:
        try:
            return float(rating10) / 2
        except (TypeError, ValueError):
            return None
    try:
        rating = float(raw)
    except (TypeError, ValueError):
        return None
    if MIN_STARS <= rating <= MAX_STARS and rating * 2 == int(rating * 2):
        return rating
    return None


def _clean_review(text):
    """Return review text with any HTML markup flattened to plain paragraphs."""
    text = (text or "").strip()
    if "<" not in text:
        return text
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</p>\s*<p[^>]*>", "\n\n", text)
    text = re.sub(r"(?i)</p>", "\n\n", text)
    return html.unescape(_TAG_RE.sub("", text)).strip()


def _split_tags(value):
    return [tag.strip() for tag in (value or "").split(",") if tag.strip()]


def _film_key(row):
    """Cross-file identity of a film within one export, before TMDB resolution."""
    if row.get("tmdb_id"):
        return ("tmdb", row["tmdb_id"])
    if row.get("imdb_id"):
        return ("imdb", row["imdb_id"])
    return ("title", normalize_title(row.get("name", "")), row.get("year"))


def find_tmdb_movie_id(title, year=None, tmdb_id=None, imdb_id=None, cache=None):
    """Resolve one film to a TMDB id: explicit ids first, then a unique title match.

    Shared with the lists importer, whose entries have no Trakt-style title
    search of their own. The search only accepts exactly one result whose
    normalized title (and year, when given) agrees, matching
    ``integrations.matching.unique_title_match``.
    """
    if tmdb_id:
        return str(tmdb_id)
    key = (title, year, imdb_id)
    if cache is not None and key in cache:
        return cache[key]
    resolved = None
    if imdb_id:
        try:
            results = services.tmdb.find(imdb_id, "imdb_id").get("movie_results") or []
        except services.ProviderAPIError:
            logger.warning("TMDB lookup failed for IMDb id %s", imdb_id)
            results = []
        if results:
            resolved = str(results[0]["id"])
    if resolved is None and title:
        try:
            results = services.search(
                MediaTypes.MOVIE.value,
                title,
                1,
                source=Sources.TMDB.value,
            ).get("results", [])
        except services.ProviderAPIError:
            results = []
        match = unique_title_match(results, title, year=year)
        if match:
            resolved = str(match.get("media_id") or match.get("id"))
    if cache is not None:
        cache[key] = resolved
    return resolved


class LetterboxdExport:
    """Read a Letterboxd export archive (or one loose CSV) into normalized rows."""

    def __init__(self, file):
        """Open the archive and parse every known section."""
        self.warnings = []
        self.rows = {section: [] for section in SECTIONS}
        self.lists = []
        # Sections present in the upload, even when a file has no rows.
        self.sections_found = set()
        self.list_item_notes = 0
        self.excluded_entries = 0
        self._imdb_tmdb = {}
        self._parse_counts = {"skipped_rows": 0, "invalid_ratings": 0, "invalid_dates": 0}

        texts = self._read_texts(file)
        seen_lists = set()
        for label, text in texts:
            section = SECTION_FILES.get(label.rsplit("/", 1)[-1].lower())
            if section is not None:
                self._read_section(section, label, text)
            elif self._is_list_path(label):
                parsed = self._read_list_file(label, text)
                if parsed is not None and parsed["source_id"] in seen_lists:
                    self.warnings.append(
                        f"{label}: duplicate list in the archive, skipped.",
                    )
                elif parsed is not None:
                    seen_lists.add(parsed["source_id"])
                    self.lists.append(parsed)
                    self.sections_found.add("lists")
            # Anything else (profile, comments, likes indexes, ...) is not imported.

        if not any(self.rows[s] for s in SECTIONS) and not self.lists:
            msg = (
                "No Letterboxd data was found. Upload the export .zip from "
                "Letterboxd (Settings -> Import & Export -> Export your data), "
                "or its diary, watched, ratings, reviews or watchlist .csv files."
            )
            raise MediaImportError(msg)

        self._finish_warnings()

    # -- archive reading -----------------------------------------------------

    def _read_texts(self, file):
        """Return ``[(member name, text)]`` for the supported CSVs in an upload."""
        try:
            archive = zipfile.ZipFile(file)
        except zipfile.BadZipFile:
            return [("diary.csv", self._read_single_csv(file))]
        except (OSError, EOFError, zipfile.LargeZipFile) as error:
            msg = "The uploaded file is not a valid Letterboxd export."
            raise MediaImportError(msg) from error

        texts = []
        seen_sections = {}
        total_size = 0
        members = [info for info in archive.infolist() if not info.is_dir()]
        if len(members) > MAX_MEMBERS:
            msg = "The Letterboxd export has too many files to import."
            raise MediaImportError(msg)
        for info in members:
            total_size += info.file_size
            if total_size > MAX_UNCOMPRESSED_BYTES:
                msg = "The Letterboxd export is too large to import."
                raise MediaImportError(msg)
            label = self._member_label(info.filename)
            if label is None:
                continue
            if not label.lower().endswith(".csv"):
                continue
            section = SECTION_FILES.get(label.rsplit("/", 1)[-1].lower())
            if section is not None:
                if section in seen_sections:
                    self.warnings.append(
                        f"Multiple {section}.csv files were found; only the first was imported.",
                    )
                    continue
                seen_sections[section] = label
            try:
                text = archive.read(info.filename).decode("utf-8-sig")
            except UnicodeDecodeError:
                self.warnings.append(f"{info.filename}: could not be read, skipped.")
                continue
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError):
                self.warnings.append(f"{info.filename}: could not be read, skipped.")
                continue
            texts.append((label, text))
        return texts

    def _member_label(self, filename):
        """Normalize a member path, or ``None`` when it must not be read.

        Paths with traversal or absolute components are skipped outright, as
        is anything under a deleted/orphaned/likes folder. The upload is only
        ever read in memory, but classification still refuses unsafe names so
        a crafted archive cannot smuggle a section past the exclusions.
        """
        path = (filename or "").replace("\\", "/")
        segments = [segment for segment in path.split("/") if segment not in ("", ".")]
        if not segments:
            return None
        if path.startswith("/") or ".." in segments or "\x00" in path:
            self.warnings.append(f"{filename}: unsafe path in the archive, skipped.")
            return None
        folders = [segment.casefold() for segment in segments[:-1]]
        if any(folder in EXCLUDED_FOLDERS for folder in folders):
            self.excluded_entries += 1
            return None
        return "/".join(segments)

    @staticmethod
    def _is_list_path(label):
        segments = label.split("/")
        return (
            len(segments) in (2, 3)
            and segments[-2].casefold() == "lists"
            and segments[-1].lower().endswith(".csv")
        )

    @staticmethod
    def _read_single_csv(file):
        if isinstance(file, (str, bytes)) or hasattr(file, "__fspath__"):
            with open(file, "rb") as handle:  # noqa: PTH123 - staged uploads are paths
                data = handle.read()
        else:
            with contextlib.suppress(OSError, AttributeError):
                file.seek(0)
            data = file.read()
        if isinstance(data, str):
            return data
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            msg = "The uploaded file is not a valid Letterboxd export."
            raise MediaImportError(msg) from error

    def _finish_warnings(self):
        counts = self._parse_counts
        if counts["skipped_rows"]:
            self.warnings.append(
                f"Skipped {counts['skipped_rows']} row(s) without a film title "
                "or with the wrong number of columns.",
            )
        if counts["invalid_ratings"]:
            self.warnings.append(
                f"{counts['invalid_ratings']} rating(s) were not a half-star value "
                "between 0.5 and 5, so those films were imported unrated.",
            )
        if counts["invalid_dates"]:
            self.warnings.append(
                f"{counts['invalid_dates']} diary date(s) could not be read, so "
                "those watches were imported undated.",
            )
        if self.excluded_entries:
            self.warnings.append(
                f"Excluded {self.excluded_entries} file(s) from deleted, orphaned "
                "or likes folders in the export.",
            )

    # -- CSV section reading ---------------------------------------------------

    def _read_section(self, section, label, text):
        rows = self._parse_csv(text, label)
        if rows is None:
            return
        self.sections_found.add(section)
        for row in rows:
            parsed = self._film_row(row, section)
            if parsed is not None:
                self.rows[section].append(parsed)

    def _parse_csv(self, text, label):
        """Parse CSV text into header-normalized dicts; ``None`` when unusable."""
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            return []
        keymap = {
            fieldname: _header_key(fieldname)
            for fieldname in reader.fieldnames
            if fieldname is not None
        }
        normalized = set(keymap.values())
        if not normalized & {"name", "title", "filmtitle", "filmname"}:
            self.warnings.append(
                f"{label}: no Name or Title column was found, so the file was skipped.",
            )
            return None
        rows = []
        for raw in reader:
            if raw.get(None):
                # More columns than the header declares: a shifted field would
                # land in the wrong column, so the row cannot be trusted.
                self._parse_counts["skipped_rows"] += 1
                continue
            if not any(str(value or "").strip() for value in raw.values()):
                continue
            rows.append(
                {keymap[key]: (value or "") for key, value in raw.items() if key is not None},
            )
        return rows

    def _film_row(self, row, section):
        name = _pick(row, "name", "title", "filmtitle", "filmname")
        if not name:
            self._parse_counts["skipped_rows"] += 1
            return None

        year = _int(_pick(row, "year", "releaseyear"))
        if year is not None and not MIN_YEAR <= year <= MAX_YEAR:
            year = None

        tmdb_raw = _pick(row, "tmdbid", "tmdb")
        tmdb_id = tmdb_raw if tmdb_raw.isdigit() else None
        imdb_raw = _pick(row, "imdbid", "imdb")
        imdb_id = imdb_raw if re.fullmatch(r"tt\d+", imdb_raw) else None

        rating = None
        if _pick(row, "rating", "yourrating", "rating10"):
            rating = _parse_stars(_pick(row, "rating", "yourrating"), _pick(row, "rating10"))
            if rating is None:
                self._parse_counts["invalid_ratings"] += 1

        watched_date = None
        if section in ("diary", "reviews"):
            raw_date = _pick(row, "watcheddate", "watched")
            if raw_date:
                watched_date = _parse_calendar_date(raw_date)
                if watched_date is None:
                    self._parse_counts["invalid_dates"] += 1

        return {
            "name": name,
            "year": year,
            "tmdb_id": tmdb_id,
            "imdb_id": imdb_id,
            "rating": rating,
            "watched_date": watched_date,
            "logged_date": _parse_calendar_date(_pick(row, "date")),
            "review": _clean_review(_pick(row, "review", "reviewtext")),
            "tags": _split_tags(_pick(row, "tags", "tag")),
            "rewatch": _pick(row, "rewatch", "rewatched").lower() in _TRUTHY,
        }

    def _read_list_file(self, label, text):
        """Parse one official list file: a metadata preamble, then item rows."""
        stem = label.rsplit("/", 1)[-1][: -len(".csv")]
        handle = io.StringIO(text)
        first_line = handle.readline()
        metadata = {}
        if first_line.casefold().startswith("letterboxd list export"):
            reader = csv.reader(handle)
            preamble = []
            for row in reader:
                if not any(cell.strip() for cell in row):
                    break
                preamble.append(row)
            if len(preamble) > 1:
                headers = [_header_key(cell) for cell in preamble[0]]
                values = preamble[1]
                metadata = {
                    headers[index]: (values[index].strip() if index < len(values) else "")
                    for index in range(len(headers))
                }
            item_rows = self._parse_csv(handle.read(), label) or []
        else:
            handle.seek(0)
            item_rows = self._parse_csv(text, label)
            if item_rows is None:
                return None

        items = []
        for index, row in enumerate(item_rows):
            name = _pick(row, "name", "title", "filmtitle", "filmname")
            if not name:
                self._parse_counts["skipped_rows"] += 1
                continue
            year = _int(_pick(row, "year", "releaseyear"))
            if year is not None and not MIN_YEAR <= year <= MAX_YEAR:
                year = None
            tmdb_raw = _pick(row, "tmdbid", "tmdb")
            imdb_raw = _pick(row, "imdbid", "imdb")
            note = _pick(row, "description", "note", "notes")
            if note:
                self.list_item_notes += 1
            items.append(
                {
                    "name": name,
                    "year": year,
                    "tmdb_id": tmdb_raw if tmdb_raw.isdigit() else None,
                    "imdb_id": imdb_raw if re.fullmatch(r"tt\d+", imdb_raw) else None,
                    "position": _int(_pick(row, "position")) or index + 1,
                    "note": note,
                },
            )
        items.sort(key=lambda item: item["position"])

        url = metadata.get("url", "")
        slug = url.rstrip("/").rsplit("/", 1)[-1] if url else stem
        return {
            "name": metadata.get("name") or stem,
            "description": metadata.get("description", ""),
            "tags": _split_tags(metadata.get("tags", "")),
            "source_id": (slug or stem)[:100],
            "items": items,
        }

    # -- Trakt-shaped conversion -------------------------------------------------

    @property
    def username(self):
        """Label for progress reporting; Letterboxd exports carry no account key need."""
        return "Letterboxd export"

    def _tmdb_from_imdb(self, imdb_id):
        if not imdb_id or imdb_id in self._imdb_tmdb:
            return self._imdb_tmdb.get(imdb_id)
        resolved = find_tmdb_movie_id("", imdb_id=imdb_id)
        self._imdb_tmdb[imdb_id] = resolved
        return resolved

    def _payload(self, row):
        tmdb_id = row.get("tmdb_id") or self._tmdb_from_imdb(row.get("imdb_id"))
        return {
            "title": row["name"],
            "year": row.get("year"),
            "ids": {
                "tmdb": int(tmdb_id) if tmdb_id and str(tmdb_id).isdigit() else None,
                "imdb": row.get("imdb_id"),
            },
        }

    def _history_entry(self, row):
        watched_date = row.get("watched_date")
        return {
            "type": "movie",
            "watched_at": (
                f"{watched_date.isoformat()}T00:00:00.000Z" if watched_date else TRAKT_UNKNOWN_DATE
            ),
            "movie": self._payload(row),
            "_letterboxd_score": (
                Decimal(str(row["rating"] * 2)) if row.get("rating") else None
            ),
            "_letterboxd_tags": [
                tag for tag in row.get("tags", []) if tag.casefold() not in SPOILER_TAGS
            ],
            "_letterboxd_review": row.get("review") or "",
            "_letterboxd_dated": bool(watched_date),
        }

    def history(self):
        """Return watch entries: dated diary watches, then undated watched-only films.

        Newest first, like the Trakt API order the importer expects. A film in
        ``diary.csv`` is not repeated from ``watched.csv``; a dated review with
        no diary row still records its watch.
        """
        entries = []
        diary_film_keys = set()
        diary_watch_keys = set()
        for row in self.rows["diary"]:
            entries.append(self._history_entry(row))
            diary_film_keys.add(_film_key(row))
            if row.get("watched_date"):
                diary_watch_keys.add((_film_key(row), row["watched_date"]))
        for row in self.rows["reviews"]:
            key = (_film_key(row), row.get("watched_date"))
            if row.get("watched_date") and key not in diary_watch_keys:
                entries.append(self._history_entry(row))
                diary_film_keys.add(_film_key(row))
                diary_watch_keys.add(key)
        entries.extend(
            self._history_entry(row)
            for row in self.rows["watched"]
            if _film_key(row) not in diary_film_keys
        )
        dated = [entry for entry in entries if entry["_letterboxd_dated"]]
        undated = [entry for entry in entries if not entry["_letterboxd_dated"]]
        return dated[::-1] + undated

    def watchlist(self):
        """Return watchlist entries, excluding films the history already covers."""
        watched_keys = {
            _film_key(row)
            for section in ("diary", "watched", "reviews")
            for row in self.rows[section]
        }
        entries = []
        for row in self.rows["watchlist"]:
            if _film_key(row) in watched_keys:
                continue
            entries.append(
                {
                    "type": "movie",
                    "listed_at": (
                        f"{row['logged_date'].isoformat()}T00:00:00.000Z"
                        if row.get("logged_date")
                        else None
                    ),
                    "movie": self._payload(row),
                },
            )
        return entries

    def ratings(self):
        """Return one current rating per film from ``ratings.csv`` (last row wins)."""
        by_key = {}
        order = []
        for row in self.rows["ratings"]:
            if not row.get("rating"):
                continue
            key = _film_key(row)
            if key not in by_key:
                order.append(key)
            by_key[key] = row
        return [
            {
                "type": "movie",
                "rating": Decimal(str(by_key[key]["rating"] * 2)),
                "rated_at": (
                    f"{by_key[key]['logged_date'].isoformat()}T00:00:00.000Z"
                    if by_key[key].get("logged_date")
                    else None
                ),
                "movie": self._payload(by_key[key]),
            }
            for key in order
        ]

    def review_rows(self):
        """Return the written reviews with text, in export order."""
        return [row for row in self.rows["reviews"] if row.get("review")]


class LetterboxdImporter(TraktImporter):
    """Run the standard Trakt import over Letterboxd data instead of Trakt's API."""

    # Worst case ~16 MB: entries over METADATA_MEMO_MAX_BYTES are never kept.
    metadata_memo_size = 128

    def __init__(self, export, user, mode):
        """Initialize from ``export``, a parsed Letterboxd archive."""
        self.export = export
        super().__init__(export.username, user, mode)
        # Saved match decisions are keyed by Trakt ids, which Letterboxd lacks.
        self.external_reference_integration = None
        # TMDB id -> tag names from diary entries and reviews, applied after saving.
        self._tags_by_tmdb = {}
        self._spoiler_reviews = 0
        self._long_tags = 0

    def _validate_username(self):
        """No Letterboxd account to validate."""

    def _make_api_request(self, url):
        """Guard against an unconverted code path silently calling Trakt."""
        msg = f"Letterboxd import attempted a Trakt request to {url}."
        raise MediaImportUnexpectedError(msg)

    def _get_paginated_data(self, endpoint, item_type="items"):
        """Serve the export rows standing in for a Trakt ``endpoint``."""
        # No "/notes" reader: process_notes is overridden to attach reviews to
        # their own watch rows instead of the generic tracker-note path.
        sections = {
            "/history": self.export.history,
            "/watchlist": self.export.watchlist,
            "/ratings": self.export.ratings,
        }
        path = endpoint.removeprefix(self.user_base_url)
        for suffix, reader in sections.items():
            if path.endswith(suffix):
                return reader()
        return []

    def process_watched_movie(self, entry):
        """Process one watch, keeping its diary rating and tags for its own row."""
        tmdb_id = self._get_tmdb_id(entry["movie"], MediaTypes.MOVIE.value)
        tags = entry.get("_letterboxd_tags") or []
        if tmdb_id and tags:
            self._tags_by_tmdb.setdefault(str(tmdb_id), set()).update(tags)

        key = str(tmdb_id) if tmdb_id else None
        before = (
            len(self.media_instances[MediaTypes.MOVIE.value].get(key, [])) if key else 0
        )
        super().process_watched_movie(entry)
        if not key:
            return
        instances = self.media_instances[MediaTypes.MOVIE.value].get(key, [])
        if len(instances) > before:
            score = entry.get("_letterboxd_score")
            if score is not None and instances[-1].score is None:
                instances[-1].score = score
            # A Review column on the diary row itself (Letterboxd import-format
            # CSVs, including Floppy's own export) belongs to this watch.
            review = entry.get("_letterboxd_review")
            if review and not instances[-1].notes:
                instances[-1].notes = review

    def process_notes(self):
        """Attach written reviews to their watch rows as private notes.

        A review with a watched date belongs to that diary entry's row; an
        undated review (or one whose film was never logged) goes to the film's
        latest watch, or to a new statusless row, via the generic note path.
        """
        reviews = self.export.review_rows()
        total = len(reviews)
        for i, row in enumerate(reviews, start=1):
            import_progress.report(i, total, "Letterboxd: reviews")
            if row.get("tags") and any(
                tag.casefold() in SPOILER_TAGS for tag in row["tags"]
            ):
                self._spoiler_reviews += 1
            payload = self.export._payload(row)
            tmdb_id = self._get_tmdb_id(payload, MediaTypes.MOVIE.value)
            if not tmdb_id:
                continue
            self._tags_by_tmdb.setdefault(str(tmdb_id), set()).update(
                tag for tag in row.get("tags", []) if tag.casefold() not in SPOILER_TAGS
            )
            instances = self.media_instances[MediaTypes.MOVIE.value].get(str(tmdb_id), [])
            target = self._review_target(instances, row.get("watched_date"))
            if target is not None:
                if row["review"] not in target.notes:
                    target.notes = (
                        f"{target.notes}\n\n{row['review']}" if target.notes else row["review"]
                    )
            else:
                self._process_generic_entry(
                    {"type": "movie", "movie": payload},
                    "note",
                    {"notes": row["review"]},
                )

    @staticmethod
    def _review_target(instances, watched_date):
        """Pick the watch row a review belongs to: its date, else the latest watch."""
        if not instances:
            return None
        if watched_date:
            for instance in instances:
                end_date = instance.end_date
                if end_date is not None and end_date.astimezone(UTC).date() == watched_date:
                    return instance
        dated = [instance for instance in instances if instance.end_date is not None]
        if dated:
            return max(dated, key=lambda instance: instance.end_date)
        return instances[0]

    def import_data(self):
        """Import the export, then apply film tags and surface export warnings."""
        imported_counts, messages = super().import_data()
        self._apply_tags()
        if self._spoiler_reviews:
            self.warnings.append(
                f"{self._spoiler_reviews} review(s) Letterboxd marked as containing "
                "spoilers were imported as private notes; Floppy notes have no "
                "spoiler marker.",
            )
        if self._long_tags:
            self.warnings.append(
                f"Skipped {self._long_tags} tag(s) longer than {MAX_TAG_LENGTH} characters.",
            )
        extra = [w for w in self.export.warnings if w not in messages]
        if extra:
            messages = "\n".join(filter(None, [messages, *dict.fromkeys(extra)]))
        return imported_counts, messages

    def _apply_tags(self):
        """Attach collected diary/review tags to their films' items."""
        for tmdb_id, names in self._tags_by_tmdb.items():
            item = helpers.find_item_across_buckets(
                MediaTypes.MOVIE.value,
                self.user,
                source=Sources.TMDB.value,
                media_id=str(tmdb_id),
                media_type=MediaTypes.MOVIE.value,
            )
            if item is None:
                continue
            for name in sorted(names):
                cleaned = " ".join(name.split())
                if not cleaned:
                    continue
                if len(cleaned) > MAX_TAG_LENGTH:
                    self._long_tags += 1
                    continue
                tag = Tag.objects.filter(user=self.user, name__iexact=cleaned).first()
                if tag is None:
                    tag = Tag.objects.create(user=self.user, name=cleaned)
                ItemTag.objects.get_or_create(tag=tag, item=item)


def importer(file, user, mode):
    """Import watched films, diary entries, ratings, reviews, watchlist and lists."""
    # Imported here to keep the integrations -> lists dependency at call time.
    from lists.imports.letterboxd import import_letterboxd_lists

    if mode not in helpers.LETTERBOXD_IMPORT_MODES:
        raise MediaImportError(helpers.LETTERBOXD_IMPORT_UNSUPPORTED_MODE_MESSAGE)
    # Every film resolves through TMDB (official exports carry no provider ids),
    # so an unconfigured provider would skip the whole archive and still report
    # a completed import.
    if not app.providers.tmdb.enabled(user):
        msg = (
            "TMDB is not configured. Add your TMDB API key in Settings → "
            "Metadata providers before importing Letterboxd data."
        )
        raise MediaImportError(msg)

    export = LetterboxdExport(file)
    overwrite_skipped = (
        mode == "overwrite"
        and not export.sections_found & {"diary", "watched", "reviews"}
    )
    if overwrite_skipped:
        # Overwrite replaces each film it touches with what the upload says.
        # Without any watch data, that would strip the watch status of every
        # rated or watchlisted film, so only add what is new.
        mode = "new"
    imported_counts, messages = LetterboxdImporter(export, user, mode).import_data()
    if overwrite_skipped:
        messages = "\n".join(
            filter(
                None,
                [
                    "No diary, watched or reviews file was uploaded, so existing "
                    "items were kept instead of overwritten.",
                    messages,
                ],
            ),
        )

    if export.lists:
        lists_created, items_skipped = import_letterboxd_lists(user, export.lists)
        if lists_created:
            imported_counts["lists"] = lists_created
        if items_skipped:
            messages = "\n".join(
                filter(
                    None,
                    [
                        messages,
                        f"Skipped {items_skipped} list item(s) that could not be "
                        "matched in TMDB.",
                    ],
                ),
            )
    if export.list_item_notes:
        messages = "\n".join(
            filter(
                None,
                [
                    messages,
                    f"{export.list_item_notes} list item note(s) were not imported: "
                    "Floppy lists have no per-item notes.",
                ],
            ),
        )

    return imported_counts, messages
