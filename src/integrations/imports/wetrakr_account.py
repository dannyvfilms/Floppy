"""Read a connected WeTrakr account for the importer.

``WeTrakrAccountData`` serves the same methods as the export reader
(``integrations.imports.wetrakr.WeTrakrExport``), so ``WeTrakrImporter`` runs
unchanged over either. It follows WeTrakr's sync guide
(https://api.wetrakr.com/#/sync): last activities first, compact rows walked by
cursor, and ``from_date`` to fetch only what changed. Compact episode rows name
their show by TMDB id, which the export does not.

Removals are not mirrored: like the Trakt import, this only adds.
"""

import logging
import time
from datetime import timedelta

from django.utils.dateparse import parse_datetime

from app.providers import services
from integrations.imports.helpers import MediaImportError
from integrations.imports.trakt import TRAKT_UNKNOWN_DATE
from integrations.state.adapters.base import AdapterError, TransientAdapterError

logger = logging.getLogger(__name__)

# WeTrakr's largest compact page, and its largest ordinary one.
COMPACT_PAGE_SIZE = 5000
PAGE_SIZE = 100
# Stops a server that keeps answering "there is more" from looping forever.
MAX_PAGES = 10_000
# A per-minute limit is worth waiting out; a spent daily quota is not.
MAX_RATE_LIMIT_WAIT = 90
RATE_LIMIT_RETRIES = 3
# Re-read a little before the stored mark; the importer skips what it has.
OVERLAP = timedelta(minutes=1)


def _timestamp(value):
    return parse_datetime(value) if value else None


def _year(row):
    date = row.get("release_date") or row.get("first_air_date") or ""
    return int(date[:4]) if date[:4].isdigit() else None


class WeTrakrAccountData:
    """Serve a WeTrakr account's data as Trakt-shaped entries."""

    def __init__(self, client, since=None):
        """Read through ``client``; ``since`` limits reads to what changed."""
        self.client = client
        self.since = since
        self.username = client.account.username or "WeTrakr"
        self.warnings = []
        # Set when something could not be read now but may be readable later.
        self.incomplete = False
        self._unmatched = set()
        self._tmdb_ids = {}
        self._dropped = None

    # --- requests ------------------------------------------------------------

    def _get(self, path, params=None):
        """Make one read, waiting out a short rate limit."""
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            try:
                return self.client.get(path, params)
            except TransientAdapterError as error:
                wait = getattr(error, "retry_after", None)
                if (
                    wait is None
                    or wait > MAX_RATE_LIMIT_WAIT
                    or attempt == RATE_LIMIT_RETRIES
                ):
                    raise MediaImportError(str(error)) from error
                logger.info("WeTrakr rate limit; waiting %s seconds", wait)
                time.sleep(wait)
            except AdapterError as error:
                raise MediaImportError(str(error)) from error
        msg = "WeTrakr could not be read."
        raise MediaImportError(msg)

    def _from_date(self):
        if self.since is None:
            return {}
        return {"from_date": (self.since - OVERLAP).isoformat()}

    def _compact(self, path):
        """Walk a compact list to its end by cursor."""
        params = {"compact": "true", "limit": COMPACT_PAGE_SIZE, **self._from_date()}
        for _page in range(MAX_PAGES):
            rows, headers = self._get(path, params)
            yield from self._rows(rows)
            after = headers.get("X-Pagination-Next")
            if not after or after == params.get("after"):
                return
            params = {**params, "after": after}

    def _paged(self, path, params=None):
        """Walk a page-numbered list to its end."""
        params = {**(params or {}), "limit": PAGE_SIZE}
        for page in range(1, MAX_PAGES + 1):
            rows, headers = self._get(path, {**params, "page": page})
            rows = self._rows(rows)
            yield from rows
            try:
                pages = int(headers.get("X-Pagination-Page-Count"))
            except (TypeError, ValueError):
                # Without the header, a short page is the only sign of the end.
                pages = page + 1 if len(rows) >= PAGE_SIZE else page
            if not rows or page >= pages:
                return

    def _rows(self, rows):
        if not isinstance(rows, list):
            msg = "WeTrakr returned an unexpected response."
            raise MediaImportError(msg)
        return [row for row in rows if isinstance(row, dict)]

    def last_activities(self):
        """Return when anything, and the lists, last changed."""
        body, _headers = self._get("/sync/last_activities")
        if not isinstance(body, dict):
            msg = "WeTrakr returned an unexpected response."
            raise MediaImportError(msg)
        lists = body.get("lists")
        return (
            _timestamp(body.get("all")),
            _timestamp(lists.get("all") if isinstance(lists, dict) else None),
        )

    # --- shaping -------------------------------------------------------------

    def _tmdb_id(self, ids, kind):
        """Return the TMDB id, looking it up by IMDb id when WeTrakr has none."""
        ids = ids or {}
        if ids.get("tmdb"):
            return ids["tmdb"]
        imdb_id = ids.get("imdb")
        if not imdb_id:
            return None
        key = (kind, imdb_id)
        if key not in self._tmdb_ids:
            results_key = "movie_results" if kind == "movie" else "tv_results"
            try:
                results = services.tmdb.find(imdb_id, "imdb_id").get(results_key)
            except services.ProviderAPIError:
                logger.warning("TMDB lookup failed for WeTrakr title %s", imdb_id)
                self.incomplete = True
                return None
            self._tmdb_ids[key] = results[0]["id"] if results else None
        return self._tmdb_ids[key]

    def _media(self, row, kind, ids):
        """Return a Trakt movie or show payload, or ``None`` if it has no TMDB id."""
        tmdb_id = self._tmdb_id(ids, kind)
        if not tmdb_id:
            self._unmatched.add((kind, str(row.get("id") or ids)))
            return None
        # Compact rows have no title; the importer takes it from TMDB.
        return {
            "title": row.get("title") or f"TMDB {tmdb_id}",
            "year": _year(row),
            "ids": {"tmdb": tmdb_id, "imdb": (ids or {}).get("imdb")},
        }

    def _entry(self, row, kind=None, **extra):
        """Build a Trakt-shaped entry from a compact row or a media object."""
        kind = kind or row.get("type")
        if kind in {"movie", "show"}:
            media = self._media(row, kind, row.get("ids"))
            return {"type": kind, kind: media, **extra} if media else None
        if kind not in {"season", "episode"}:
            return None

        show = row.get("show") or {}
        media = self._media(
            {"id": row.get("show_id") or show.get("id"), "title": show.get("title")},
            "show",
            row.get("show_ids") or show.get("ids"),
        )
        number = row.get("number")
        season_number = row.get("season_number", number if kind == "season" else None)
        if not media or season_number is None or number is None:
            return None
        if kind == "season":
            return {
                "type": "season",
                "season": {"number": season_number},
                "show": media,
                **extra,
            }
        return {
            "type": "episode",
            "episode": {"season": season_number, "number": number},
            "show": media,
            **extra,
        }

    # --- sections, matching WeTrakrExport -------------------------------------

    def history(self):
        """Return every movie and episode play, newest first like Trakt."""
        plays = []
        for target, kind in (("movies", "movie"), ("episodes", "episode")):
            for row in self._compact(f"/sync/tracking/watched/history/{target}"):
                watched_at = (
                    None
                    if row.get("watched_at_unknown")
                    else _timestamp(row.get("watched_at"))
                )
                entry = self._entry(
                    row,
                    kind,
                    watched_at=watched_at.isoformat()
                    if watched_at
                    else TRAKT_UNKNOWN_DATE,
                )
                if entry:
                    sort_key = watched_at.timestamp() if watched_at else float("-inf")
                    plays.append((sort_key, entry))
        plays.sort(key=lambda pair: pair[0], reverse=True)
        return [entry for _, entry in plays]

    def _tracking(self, status, targets):
        entries = []
        for target in targets:
            kind = target.removesuffix("s")
            for row in self._compact(f"/sync/tracking/{status}/{target}"):
                entry = self._entry(row, kind, listed_at=row.get("tracked_at"))
                if entry:
                    entries.append(entry)
        return entries

    def watchlist(self):
        """Return movies and shows planned to watch."""
        return self._tracking("planning", ("movies", "shows"))

    def dropped(self):
        """Return dropped movies and shows."""
        if self._dropped is None:
            self._dropped = self._tracking("dropped", ("movies", "shows"))
        return self._dropped

    def dropped_shows(self):
        """Return dropped shows only."""
        return [entry for entry in self.dropped() if entry["type"] == "show"]

    def paused(self):
        """Return shows put on hold."""
        return self._tracking("hold", ("shows",))

    def ratings(self):
        """Return movie, show, season and episode ratings."""
        entries = []
        for target in ("movies", "shows", "seasons", "episodes"):
            kind = target.removesuffix("s")
            for row in self._compact(f"/sync/ratings/{target}"):
                if row.get("status") == "removed" or row.get("rating") is None:
                    continue
                entry = self._entry(
                    row,
                    kind,
                    rating=row["rating"],
                    rated_at=row.get("rated_at"),
                )
                if entry:
                    entries.append(entry)
        return entries

    def notes(self):
        """Return private notes on movies and shows."""
        entries = []
        for target in ("movies", "shows"):
            kind = target.removesuffix("s")
            for row in self._paged(f"/sync/notes/{target}", self._from_date()):
                text = (row.get("text") or "").strip()
                if not text or row.get("status") == "removed":
                    continue
                media = row.get(kind)
                if not isinstance(media, dict):
                    continue
                entry = self._entry(media, kind, note={"notes": text})
                if entry:
                    entries.append(entry)
        return entries

    def lists(self):
        """Return ``([(name, description, entries)], names_that_stay_as_they_are)``.

        Every list is read in full, never with ``from_date``: the list import
        replaces what it imported before. A list WeTrakr has locked is named in
        the second value so its earlier copy is kept.
        """
        result = []
        locked = []
        unreadable = 0
        for row in self._paged("/sync/lists"):
            name = (row.get("name") or "").strip()
            if not name or not row.get("id"):
                continue
            if row.get("locked"):
                locked.append(name)
                self.warnings.append(
                    f"{name}: WeTrakr has locked this list, so it was not updated.",
                )
                continue
            entries = []
            for item in self._paged(f"/sync/lists/{row['id']}/items"):
                entry = self._entry(item)
                if entry:
                    entries.append(entry)
                else:
                    unreadable += 1
            result.append((name, row.get("description") or "", entries))
        if unreadable:
            self.warnings.append(
                f"Skipped {unreadable} list item(s) that could not be identified.",
            )
        return result, locked

    def finish_warnings(self):
        """Report titles that had no usable id."""
        if self._unmatched:
            self.warnings.append(
                f"Skipped {len(self._unmatched)} title(s) WeTrakr has no TMDB or "
                "IMDb match for.",
            )
