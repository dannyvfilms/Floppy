"""BookOrbit importer: reading status, progress, ratings and listening history.

Read-only: nothing is written back to BookOrbit. The API shapes below follow
BookOrbit v3.11.0; API keys need v3.8.0 or newer.

Every run lists every book that has a status, because marking a book Want to
Read involves no reading and so moves no "last read" time. Each link remembers
what BookOrbit last reported and a book is written only when that changes, so a
sync does not undo an edit or deletion made in Floppy.
"""

import html
import json
import logging
from datetime import datetime
from http import HTTPStatus

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.translation import gettext_noop

import app
from app import cache_utils, local_covers
from app.models import MediaTypes, Sources, Status
from app.providers import services
from app.services.metadata_fallback import has_synopsis
from app.services.synced_status import keep_furthest, keep_held_status
from integrations import import_progress
from integrations.imports import media_types
from integrations.imports.helpers import (
    MediaImportError,
    retry_on_lock,
    same_audio_length,
    save_tracked_entry,
)
from integrations.imports.reading_server import (
    ReadingServerImporter,
    clean_isbn,
    parse_datetime,
    request_json,
)
from integrations.imports.storygraph import BookResolver
from integrations.models import BookOrbitAccount, BookOrbitBookLink
from integrations.safe_fetch import SelfHostedUrlError, send_to_self_hosted_pinned

logger = logging.getLogger(__name__)

ENTRY_SOURCE = "bookorbit"
PAGE_SIZE = 200
SESSION_PAGE_SIZE = 100
SESSION_MAX_PAGES = 20
# A server that stops answering for covers and details is given up on for the run.
DETAIL_FAILURE_LIMIT = 5
ISBN10_LENGTH = 10
AUDIO_FORMATS = frozenset({"m4b", "mp3", "m4a", "opus", "ogg", "flac"})
COMIC_FORMATS = frozenset({"cbz", "cbr", "cb7", "cbx"})
# BookOrbit status -> Floppy status. "unread" is never imported.
STATUSES = {
    "want_to_read": Status.PLANNING.value,
    "reading": Status.IN_PROGRESS.value,
    "rereading": Status.IN_PROGRESS.value,
    "on_hold": Status.PAUSED.value,
    "read": Status.COMPLETED.value,
    "skimmed": Status.COMPLETED.value,
    "abandoned": Status.DROPPED.value,
}


class BookOrbitClient:
    """Thin API client for the BookOrbit REST API."""

    def __init__(self, base_url: str, api_key: str):
        """Store the server URL and API key."""
        self.base_url = base_url.rstrip("/").removesuffix("/api/v1")
        self.api_key = api_key

    def _request(self, method: str, path: str, **kwargs):
        return request_json(
            "BookOrbit",
            method,
            f"{self.base_url}/api/v1{path}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            **kwargs,
        )

    def healthcheck(self):
        """Verify the server is reachable and the key is accepted."""
        return self._request("get", "/auth/me")

    def books_with_status(self):
        """Yield ``(book, total)`` for every book the user gave a status."""
        page = 0
        while True:
            # A POST, but one BookOrbit allows a read-only key to call.
            payload = self._request(
                "post",
                "/books/query",
                json={
                    "filter": {
                        "type": "group",
                        "join": "AND",
                        "rules": [
                            {
                                "type": "rule",
                                "field": "readStatus",
                                "operator": "includesAny",
                                "value": list(STATUSES),
                            },
                        ],
                    },
                    "sort": [{"field": "addedAt", "dir": "asc"}],
                    "pagination": {"page": page, "size": PAGE_SIZE},
                },
            )
            books = payload.get("items") or []
            total = payload.get("total") or 0
            for book in books:
                yield book, total
            page += 1
            if not books or page * PAGE_SIZE >= total:
                return

    def book(self, book_id):
        """Return one book's detail."""
        return self._request("get", f"/books/{book_id}")

    def cover(self, book_id):
        """Return the book's cover image bytes, or None when it has none."""
        try:
            response = send_to_self_hosted_pinned(
                "GET",
                f"{self.base_url}/api/v1/books/{book_id}/cover",
                headers={"Authorization": f"Bearer {self.api_key}"},
                max_bytes=local_covers.MAX_COVER_BYTES,
            )
        except (SelfHostedUrlError, requests.RequestException) as error:
            msg = f"Could not fetch a BookOrbit cover ({type(error).__name__})"
            raise MediaImportError(msg) from error
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            msg = f"BookOrbit cover request failed ({response.status_code})"
            raise MediaImportError(msg)
        return response.content

    def sessions(self, book_id, page):
        """Return one page of a book's sessions, newest first (pages from 1)."""
        return self._request(
            "get",
            f"/books/{book_id}/sessions",
            params={
                "page": page,
                "pageSize": SESSION_PAGE_SIZE,
                "sortBy": "startedAt",
                "sortDir": "desc",
            },
        )


def importer(identifier, user, mode):
    """Import BookOrbit reading data for a user."""
    return BookOrbitImporter(user).import_data()


def _primary_format(book):
    files = book.get("files") or []
    primary = next(
        (row for row in files if row.get("role") == "primary"),
        files[0] if files else {},
    )
    return str(primary.get("format") or "").lower()


def _details_state(book):
    """Return what tells us BookOrbit's details may have changed."""
    return json.dumps(
        [
            # Moves on a metadata edit, such as a synopsis added later.
            book.get("updatedAt"),
            bool(book.get("hasCover")),
            book.get("coverVersion"),
            book.get("seriesName"),
            book.get("seriesIndex"),
        ],
        separators=(",", ":"),
    )


def _plain_text(value):
    """Return a BookOrbit description without its markup."""
    text = str(value or "")
    for tag in ("<br>", "<br/>", "<br />", "</p>"):
        text = text.replace(tag, f"{tag}\n")
    return html.unescape(strip_tags(text)).strip()


def _series_position(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _remote_state(book):
    """Return what BookOrbit says about a book, to spot changes between runs."""
    status = book.get("readStatus") or {}
    return json.dumps(
        [
            status.get("status"),
            status.get("updatedAt"),
            status.get("startedAt"),
            status.get("finishedAt"),
            book.get("readingProgress"),
            book.get("ratingExact") or book.get("rating"),
        ],
        separators=(",", ":"),
    )


class BookOrbitImporter(ReadingServerImporter):
    """Import reading data from BookOrbit."""

    service = "BookOrbit"
    account_attr = "bookorbit_account"
    account_model = BookOrbitAccount
    link_model = BookOrbitBookLink
    link_field = "bookorbit_book_id"
    client_class = BookOrbitClient

    def __init__(self, user):
        """Set up the importer and this run's detail counters."""
        super().__init__(user)
        self._detail_failures = 0
        self._details_filled = set()

    def sync(self, cutoff, counts, links):
        """Import every book whose BookOrbit data changed since the last run."""
        server = self.client.base_url.lower()
        for index, (book, total) in enumerate(self.client.books_with_status(), 1):
            import_progress.report(index, total, "BookOrbit")
            # BookOrbit ids are small numbers, so keep servers apart.
            key = f"{server}::{book['id']}"
            state = _remote_state(book)
            link = links.get(key)
            if link and link.remote_state == state:
                counts["skipped"] += 1
            else:
                self._import_book(book, key, state, links, counts)
            link = links.get(key)
            if link:
                self._fill_details(book, link)
        if self._details_filled:
            cache_utils.clear_library_view_caches(
                self.user.id,
                media_types=tuple(self._details_filled),
            )

    def _fill_details(self, book, link):
        """Give the item the cover, synopsis and series it is missing.

        Runs for books imported earlier too, and only asks BookOrbit again when
        what it offers has changed. Nothing already on the item is replaced.
        A failure here never fails the sync; the book is retried next run.
        """
        state = _details_state(book)
        if link.details_state == state or self._detail_failures >= DETAIL_FAILURE_LIMIT:
            return
        item = link.item
        try:
            item.refresh_from_db()
            filled = retry_on_lock(lambda: self._apply_details(book, item))
        except MediaImportError as error:
            self._detail_failures += 1
            logger.warning("BookOrbit book %s details failed: %s", book["id"], error)
            self.warnings.append(gettext_noop("Some BookOrbit covers or details could not be fetched"))
            return
        self._detail_failures = 0
        if filled:
            self._details_filled.add(item.media_type)
        link.details_state = state
        retry_on_lock(lambda: link.save(update_fields=["details_state"]))

    def _apply_details(self, book, item):
        """Write what ``item`` is missing and return whether anything changed."""
        manual = item.source == Sources.MANUAL.value
        custom = dict(item.manual_metadata or {})
        fields = []

        series = book.get("seriesName")
        if series and not item.series_name:
            item.series_name = series
            item.series_position = _series_position(book.get("seriesIndex"))
            fields += ["series_name", "series_position"]

        if not (has_synopsis(item.synopsis) or has_synopsis(custom.get("synopsis"))):
            synopsis = _plain_text(self.client.book(book["id"]).get("description"))
            if synopsis:
                item.synopsis = synopsis
                fields.append("synopsis")
                # A manual item's page reads its synopsis from here.
                if manual:
                    item.manual_metadata = {**custom, "synopsis": synopsis}
                    fields.append("manual_metadata")

        no_cover = item.image in ("", settings.IMG_NONE) and custom.get("image") in (
            None,
            "",
            settings.IMG_NONE,
        )
        if no_cover and book.get("hasCover"):
            data = self.client.cover(book["id"])
            if data:
                try:
                    item.image = local_covers.store_bytes(data)
                    fields.append("image")
                except local_covers.CoverError as error:
                    logger.warning("BookOrbit book %s cover: %s", book["id"], error)

        if fields:
            item.save(update_fields=fields)
        return bool(fields)

    def _import_book(self, book, key, state, links, counts):
        """Write one book, then remember what was written."""
        book_format = _primary_format(book)
        is_audio = book_format in AUDIO_FORMATS
        is_comic = book_format in COMIC_FORMATS
        media_type = MediaTypes.COMIC_ISSUE if is_comic else MediaTypes.BOOK
        if not media_types.selected(media_type.value):
            return
        title = book.get("title") or f"BookOrbit {book['id']}"
        written = []

        def write(item):
            result = self._write_book(item, book, is_audio)
            written.append(item)
            return result

        self.import_entry(
            links,
            key,
            title,
            counts,
            media_type,
            lambda: self._resolve_book(book, title, is_audio, is_comic),
            write,
        )
        if not written:
            return
        if is_audio:
            self._import_sessions(book["id"], written[-1])
        link = links[key]
        link.remote_state = state
        retry_on_lock(lambda: link.save(update_fields=["remote_state"]))

    def _resolve_book(self, book, title, is_audio, is_comic):
        """Return the Floppy item a BookOrbit book maps to, or None."""
        authors = book.get("authors") or []
        isbn = clean_isbn(book.get("isbn13"))
        if is_comic:
            series = book.get("seriesName")
            number = book.get("seriesIndex")
            label = f"{series} #{number}" if series and number else title
            if not self.account.create_missing:
                return None
            return self.manual_item(MediaTypes.COMIC_ISSUE, label)

        # An audiobook counts minutes and an ebook counts pages, so each only
        # matches an item of its own kind.
        library = self._library_items
        self._library_items = [
            item for item in library if (item.format == "audiobook") == is_audio
        ]
        try:
            if is_audio:
                existing = self._find_recording(book, title, authors)
            elif isbn and self.account.create_missing and self.enable_provider_enrichment:
                existing = self._resolve_by_isbn(title, authors, isbn)
            else:
                existing = self.resolve_book_item(title, authors, isbn)
        except services.ProviderAPIError:
            # An outage is not "no such book": try again on the next run.
            return None
        finally:
            self._library_items = library
        if existing or not self.account.create_missing:
            return existing

        item = self.manual_item(MediaTypes.BOOK, title)
        item.authors = authors
        item.isbn = [isbn] if isbn else []
        item.format = "audiobook" if is_audio else "ebook"
        item.number_of_pages = None if is_audio else book.get("pageCount")
        item.save(update_fields=["authors", "isbn", "format", "number_of_pages"])
        library.append(item)
        return item

    def _find_recording(self, book, title, authors):
        """Return the library audiobook with this title and running time.

        A title match alone takes "Dune Messiah" for "Dune", and one book can
        have several recordings, so a wrong length moves on to the next match.
        """
        minutes = None
        while existing := self._find_existing_library_item(title, authors):
            if not existing.runtime_minutes:
                return existing
            if minutes is None:
                audio = self.client.book(book["id"]).get("audioMetadata") or {}
                minutes = int((audio.get("durationSeconds") or 0) // 60)
            if same_audio_length(existing.runtime_minutes, minutes):
                return existing
            self._library_items = [
                item for item in self._library_items if item is not existing
            ]
        return None

    def _resolve_by_isbn(self, title, authors, isbn):
        """Match the library first, then ask providers for this ISBN's edition.

        A title search alone can land on another edition with a very different
        page count, which would skew the progress.
        """
        for item in self._library_items:
            if isbn in {clean_isbn(value) for value in item.isbn or []}:
                return item
        existing = self._find_existing_library_item(title, authors)
        if existing:
            return existing
        resolved = self._provider_edition(isbn) or BookResolver({}).resolve(
            title,
            authors,
            isbn,
        )
        if not resolved:
            return None
        source, media_id, metadata = resolved
        return self._upsert_provider_item(source, str(media_id), title, metadata)

    def _provider_edition(self, isbn):
        """Return the provider record that carries this exact ISBN, if any.

        Editions are often catalogued under a longer title than BookOrbit's
        ("Moby-Dick, or, The whale"), so a matching ISBN is trusted over the
        title.
        """
        # An ISBN-10 shares these nine digits with its 978 ISBN-13.
        core = isbn[3:12] if isbn.startswith("978") else None
        for source in (Sources.HARDCOVER.value, Sources.OPENLIBRARY.value):
            try:
                results = services.search(MediaTypes.BOOK.value, isbn, 1, source)
                for result in (results.get("results") or [])[:3]:
                    found_source = result.get("source") or source
                    media_id = str(result["media_id"])
                    metadata = services.get_media_metadata(
                        MediaTypes.BOOK.value,
                        media_id,
                        found_source,
                    )
                    for value in (metadata.get("details") or {}).get("isbn") or []:
                        found = clean_isbn(value)
                        if found == isbn or (
                            len(found) == ISBN10_LENGTH and found[:9] == core
                        ):
                            return found_source, media_id, metadata
            except services.ProviderAPIError as error:
                # The title search that follows reports a total outage.
                logger.debug("BookOrbit ISBN lookup failed: %s", error)
        return None

    def _total_units(self, item, book, is_audio):
        """Return the book's length: minutes for audio, otherwise pages."""
        if not is_audio:
            if item.number_of_pages:
                return item.number_of_pages
            fetched = (
                None
                if item.source == Sources.MANUAL.value
                else self._fetch_page_count(item)
            )
            return fetched or book.get("pageCount")
        if not item.runtime_minutes:
            audio = self.client.book(book["id"]).get("audioMetadata") or {}
            seconds = audio.get("durationSeconds")
            if seconds:
                item.runtime_minutes = int(seconds // 60)
                item.save(update_fields=["runtime_minutes"])
        return item.runtime_minutes

    def _write_book(self, item, book, is_audio):
        """Save one book's status; return True if created, False if updated.

        Returns None when nothing changed.
        """
        read_status = book.get("readStatus") or {}
        status = STATUSES.get(read_status.get("status"))
        if status is None:
            return None
        comic = item.media_type == MediaTypes.COMIC_ISSUE.value
        model = app.models.ComicIssue if comic else app.models.Book
        existing = model.objects.filter(user=self.user, item=item).first()
        completed = status == Status.COMPLETED.value
        total = None if comic else self._total_units(item, book, is_audio)
        if comic:
            total = book.get("pageCount")
        percentage = book.get("readingProgress")

        if completed:
            if existing and existing.status == status:
                progress = existing.progress
            else:
                progress = total or (existing.progress if existing else 0)
        elif status == Status.PLANNING.value:
            progress = 0
        elif percentage is not None and total:
            # Reaching the last page would mark the book finished, and only
            # BookOrbit's status says whether it is.
            progress = min(round(total * percentage / 100), max(total - 1, 0))
        else:
            progress = existing.progress if existing else 0

        started_at = parse_datetime(read_status.get("startedAt"))
        finished_at = parse_datetime(read_status.get("finishedAt"))
        planning = status == Status.PLANNING.value
        defaults = {
            "progress": progress,
            "status": status,
            "start_date": (existing.start_date if existing else None)
            or (None if planning else started_at),
            "end_date": (
                (existing.end_date if existing else None) or finished_at
                if completed
                else None
            ),
        }
        defaults = keep_held_status(
            existing,
            defaults,
            parse_datetime(read_status.get("updatedAt")),
        )
        if self._shared_with_audiobookshelf(item):
            defaults = keep_furthest(existing, defaults)
        rating = book.get("ratingExact") or book.get("rating")
        if rating and (existing is None or existing.score is None):
            defaults["score"] = round(float(rating) * 2, 1)

        if existing and all(
            getattr(existing, field) == value for field, value in defaults.items()
        ):
            return None
        import_run_id = import_progress.get_current_import_run_id()
        if import_run_id:
            defaults["import_run_id"] = import_run_id
        save_tracked_entry(
            model,
            self.user,
            item,
            existing,
            defaults,
            {**defaults, "entry_source": ENTRY_SOURCE},
        )
        return existing is None

    def _shared_with_audiobookshelf(self, item):
        """Return whether Audiobookshelf also reports this audiobook."""
        return item.source == Sources.AUDIOBOOKSHELF.value and hasattr(
            self.user,
            "audiobookshelf_account",
        )

    def _import_sessions(self, book_id, item):
        """Store an audiobook's dated listening sessions.

        Sessions are newest first, so paging stops at the first page that holds
        nothing new. A server that cannot list them only costs a warning.
        """
        tracked = app.models.Book.objects.filter(user=self.user, item=item).first()
        if tracked is None:
            return
        for page in range(1, SESSION_MAX_PAGES + 1):
            try:
                payload = self.client.sessions(book_id, page)
            except MediaImportError:
                self.warnings.append("BookOrbit listening history unavailable")
                return
            rows = payload.get("items") or []
            created = sum(
                retry_on_lock(lambda row=row: self._store_session(tracked, row))
                for row in rows
            )
            if not created or page * SESSION_PAGE_SIZE >= (payload.get("total") or 0):
                return

    def _store_session(self, tracked, row):
        """Save one listening session; return whether it was new."""
        audio = (
            row.get("sessionType") == "listen"
            or str(row.get("format") or "").lower() in AUDIO_FORMATS
        )
        started_at = parse_datetime(row.get("startedAt"))
        minutes = round((row.get("durationSeconds") or 0) / 60)
        if not audio or not isinstance(started_at, datetime) or minutes < 1:
            return False
        runtime = tracked.item.runtime_minutes
        end_progress = row.get("endProgress")
        values = {
            "started_at": started_at.astimezone(timezone.get_current_timezone()),
            "minutes": minutes,
            "position_minutes": round(runtime * end_progress / 100)
            if runtime and end_progress is not None
            else None,
        }
        sessions = app.models.BookListeningSession.objects
        existing = sessions.filter(book=tracked, session_id=str(row["id"])).first()
        # Re-saving an unchanged session would rebuild History for its day.
        if existing and all(
            getattr(existing, field) == value for field, value in values.items()
        ):
            return False
        _, created = sessions.update_or_create(
            book=tracked,
            session_id=str(row["id"]),
            defaults=values,
        )
        return created
