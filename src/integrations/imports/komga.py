"""Komga importer for book, comic and manga reading progress.

Each Komga library has a type the user chooses (see ``LIBRARY_KINDS``). Books
and comic issues are written one per Komga book. Manga and comic series are
written from the whole series as the server holds it now, not from the books
that changed, so an incremental sync never forgets earlier reads. Nothing is
written back to Komga. See ``docs/integrations/komga.md``.
"""

import logging
import re
from collections import defaultdict
from datetime import timedelta
from http import HTTPStatus

import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_noop, override

import app
from app import cache_utils, local_covers
from app.models import USER_HELD_STATUSES, Item, MediaTypes, Sources, Status
from app.providers import services
from app.services import manual_access
from app.templatetags.app_tags import media_type_readable_plural
from integrations import import_progress
from integrations.imports import kavita, media_types
from integrations.imports.helpers import (
    SELF_HOSTED_CHECK_TIMEOUT,
    SELF_HOSTED_SYNC_TIMEOUT,
    MediaImportError,
    find_item_across_buckets,
    retry_on_lock,
)
from integrations.imports.mylar import comic_issue_item
from integrations.imports.reading_server import (
    ReadingServerImporter,
    parse_datetime,
    request_json,
    write_reading_progress,
)
from integrations.models import KomgaAccount, KomgaBookLink
from integrations.safe_fetch import SelfHostedUrlError, send_to_self_hosted_pinned

logger = logging.getLogger(__name__)

ENTRY_SOURCE = "komga"
PAGE_SIZE = 100
EPUB_MEDIA_TYPE = "application/epub+zip"
# Comic Vine issue urls end in "4000-<issue id>" (4050 is a volume).
COMICVINE_ISSUE_LINK = re.compile(r"comicvine\.gamespot\.com/.*?4000-(\d+)")
AUTHOR_ROLES = frozenset({"", "author", "writer"})

# What a library holds. "auto" is the behaviour from before the setting: EPUB
# files are books and everything else is a comic issue.
AUTO, BOOKS, COMICS, MANGA, EXCLUDED = "auto", "books", "comics", "manga", "excluded"
LIBRARY_KINDS = (AUTO, BOOKS, COMICS, MANGA, EXCLUDED)

SERIES_KEY = "series:"
COMICVINE_VOLUME_LINK = re.compile(r"comicvine\.gamespot\.com/.*?4050-(\d+)")
MANGA_LINKS = (
    (Sources.MAL, re.compile(r"myanimelist\.net/manga/(\d+)")),
    (Sources.MANGABAKA, re.compile(r"mangabaka\.(?:org|dev)/(\d+)")),
)
# A number is only a chapter or a volume when the file or title says which.
CHAPTER_MARKER = re.compile(
    r"(?<![a-z0-9])(?:chapter|chap\.?|ch\.?|c(?=\d))[\s._#-]*(\d+)",
    re.IGNORECASE,
)
VOLUME_MARKER = re.compile(
    r"(?<![a-z0-9])(?:volume|vol\.?|v(?=\d))[\s._#-]*(\d+)",
    re.IGNORECASE,
)

TRACKING_MODELS = {
    MediaTypes.BOOK.value: app.models.Book,
    MediaTypes.COMIC_ISSUE.value: app.models.ComicIssue,
    MediaTypes.COMIC.value: app.models.Comic,
    MediaTypes.MANGA.value: app.models.Manga,
}

# Covers: how many a run fetches, how soon a missing one is asked for again, and
# how many failures in a row end the attempt until the next run.
COVER_BATCH = 100
COVER_RECHECK = timedelta(days=7)
COVER_FAILURE_LIMIT = 3


class KomgaClient:
    """Thin API client for the Komga REST API."""

    def __init__(self, base_url: str, api_key: str):
        """Store the server URL and API key."""
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def _get(self, path: str, *, timeout=SELF_HOSTED_SYNC_TIMEOUT, **params):
        return request_json(
            "Komga",
            "get",
            f"{self.base_url}{path}",
            headers={"X-API-Key": self.api_key},
            params=params,
            timeout=timeout,
        )

    def healthcheck(self):
        """Verify the server is reachable and the key is accepted."""
        return self._get("/api/v2/users/me", timeout=SELF_HOSTED_CHECK_TIMEOUT)

    def libraries(self):
        """Return the libraries this user may open."""
        return self._get("/api/v1/libraries") or []

    def series(self, series_id):
        """Return one series with its metadata."""
        return self._get(f"/api/v1/series/{series_id}")

    def recently_read_books(self):
        """Yield books with reading progress, most recently read first."""
        yield from self._books(
            {
                "anyOf": [
                    {"readStatus": {"operator": "is", "value": status}}
                    for status in ("IN_PROGRESS", "READ")
                ],
            },
            "/api/v1/books",
            {"read_status": ["IN_PROGRESS", "READ"]},
            sort="readProgress.readDate,desc",
        )

    def series_books(self, series_id):
        """Return every book of a series."""
        return list(
            self._books(
                {"seriesId": {"operator": "is", "value": series_id}},
                f"/api/v1/series/{series_id}/books",
                {},
                sort="metadata.numberSort,asc",
            ),
        )

    def _books(self, condition, legacy_path, legacy_params, *, sort):
        """Page through ``POST /api/v1/books/list``.

        Older servers have no such endpoint, so they are read with the GET
        endpoint that newer Komga deprecates.
        """
        page = 0
        legacy = False
        while True:
            params = {"sort": sort, "page": page, "size": PAGE_SIZE}
            if not legacy:
                try:
                    payload = self._post(
                        "/api/v1/books/list",
                        {"condition": condition},
                        **params,
                    )
                except MediaImportError as error:
                    missing = (HTTPStatus.NOT_FOUND, HTTPStatus.METHOD_NOT_ALLOWED)
                    if page or getattr(error, "status_code", None) not in missing:
                        raise
                    legacy = True
            if legacy:
                payload = self._get(legacy_path, **legacy_params, **params)
            yield from payload.get("content") or []
            if payload.get("last", True):
                return
            page += 1

    def _post(self, path, body, **params):
        return request_json(
            "Komga",
            "post",
            f"{self.base_url}{path}",
            headers={"X-API-Key": self.api_key},
            params=params,
            json=body,
        )

    def thumbnail(self, resource, resource_id):
        """Return a book's or series' chosen cover, or None when it has none.

        The key travels in a header, so it is never part of a stored URL.
        """
        try:
            response = send_to_self_hosted_pinned(
                "GET",
                f"{self.base_url}/api/v1/{resource}/{resource_id}/thumbnail",
                headers={"X-API-Key": self.api_key},
                max_bytes=local_covers.MAX_COVER_BYTES,
            )
        except (SelfHostedUrlError, requests.RequestException) as error:
            msg = f"Could not fetch a Komga cover ({type(error).__name__})"
            raise MediaImportError(msg) from error
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            msg = f"Komga cover request failed ({response.status_code})"
            raise MediaImportError(msg)
        return response.content


def importer(identifier, user, mode):
    """Import Komga reading progress for a user."""
    return KomgaImporter(user).import_data()


class KomgaImporter(ReadingServerImporter):
    """Import reading progress from Komga."""

    service = "Komga"
    account_attr = "komga_account"
    account_model = KomgaAccount
    link_model = KomgaBookLink
    link_field = "komga_book_id"
    client_class = KomgaClient

    def sync(self, cutoff, counts, links):
        """Import every book with reading progress newer than the cutoff."""
        self._kinds = self._refresh_libraries()
        series_kinds = {}
        # Per series: each book's link key and whether it was imported on its own.
        series_books = defaultdict(list)
        for index, book in enumerate(self.client.recently_read_books(), start=1):
            # Pages arrive lazily, so there is no total to report.
            import_progress.report(index, None, "Komga")
            progress = book.get("readProgress") or {}
            read_at = parse_datetime(
                progress.get("readDate") or progress.get("lastModified"),
            )
            if cutoff and read_at and read_at < cutoff:
                break
            kind = self._kinds.get(book.get("libraryId"), AUTO)
            if kind == EXCLUDED:
                continue
            self._warn_type_off(book.get("libraryId"), kind)
            series_id = book.get("seriesId")
            if series_id and kind in (COMICS, MANGA):
                series_kinds[series_id] = kind
            imported = None
            if kind != MANGA:
                imported = self._import_book(book, links, counts, kind)
            if series_id:
                series_books[series_id].append((str(book.get("id") or ""), imported))

        tracked = {
            series_id
            for series_id, kind in series_kinds.items()
            if self._import_series(series_id, kind, links, counts)
        }
        # Old entries go only once what replaces them has been saved.
        for series_id, books in series_books.items():
            kind = series_kinds.get(series_id)
            if kind == MANGA:
                if series_id in tracked:
                    for book_id, _imported in books:
                        self._release_link(links, book_id)
            elif kind is None and cutoff is None:
                # Back to per-book tracking: every book must have made it over.
                results = {imported for _book_id, imported in books}
                if True in results and False not in results:
                    self._release_link(links, f"{SERIES_KEY}{series_id}")
        self._fill_covers()

    def _warn_type_off(self, library_id, kind):
        """Say when Media types leaves out what a library was set to hold."""
        media_type = {
            BOOKS: MediaTypes.BOOK,
            COMICS: MediaTypes.COMIC,
            MANGA: MediaTypes.MANGA,
        }.get(kind)
        if media_type is None or media_types.selected(media_type.value):
            return
        name = next(
            row["name"] for row in self.account.libraries if row["id"] == library_id
        )
        # Keep the stored warning in English until the viewer opens Activity.
        with override(None):
            label = media_type_readable_plural(media_type.value)
        self.warnings.append(
            f"Skipped library {name}: {label} turned off in Media types",
        )

    def save_sync_position(self, started_at):
        """Read everything again if the library types changed during this run."""
        self.account.refresh_from_db(fields=["libraries"])
        current = {row["id"]: row["kind"] for row in self.account.libraries}
        changed = any(current.get(key) != kind for key, kind in self._kinds.items())
        self.account.last_sync_at = None if changed else started_at

    def _refresh_libraries(self):
        """Store the server's libraries, keeping the type chosen for each."""
        rows = self.client.libraries()
        self.account.refresh_from_db(fields=["libraries"])
        chosen = {row["id"]: row["kind"] for row in self.account.libraries}
        libraries = [
            {
                "id": str(row["id"]),
                "name": row.get("name") or str(row["id"]),
                "kind": chosen.get(str(row["id"]), AUTO),
            }
            for row in rows
        ]
        if libraries != self.account.libraries:
            self.account.libraries = libraries
            retry_on_lock(lambda: self.account.save(update_fields=["libraries"]))
        return {row["id"]: row["kind"] for row in libraries}

    def _release_link(self, links, key):
        """Drop a link that something else now replaces.

        The entry goes with it only if this sync made it, nobody has touched it
        and no other Komga book or series still points at it.
        """
        link = links.get(key)
        if link is None:
            return
        shared = self._is_shared(links, key, link.item)
        if not shared and self._keep_edited(link.item):
            return
        if not shared:
            self._delete_entries(link.item)
        retry_on_lock(link.delete)
        del links[key]

    @staticmethod
    def _is_shared(links, key, item):
        """Whether another Komga book or series is tracked on this item."""
        return any(
            other.item_id == item.id
            for other_key, other in links.items()
            if other_key != key
        )

    def _entries(self, item):
        model = TRACKING_MODELS.get(item.media_type)
        return list(model.objects.filter(user=self.user, item=item)) if model else []

    def _keep_edited(self, item):
        """Warn and return True when the user has made an entry their own."""
        entries = self._entries(item)
        touched = len(entries) > 1 or any(
            entry.entry_source != ENTRY_SOURCE
            or entry.score is not None
            or entry.notes
            or entry.status in USER_HELD_STATUSES
            for entry in entries
        )
        if touched:
            self.warnings.append(
                f"Kept your edited entry for {item.title}. Remove it and sync "
                "again to import it under the library's new type.",
            )
        return touched

    def _delete_entries(self, item):
        for entry in self._entries(item):
            retry_on_lock(entry.delete)

    def _import_linked(
        self, links, key, label, counts, media_type, resolve, write
    ):
        """Import one entry and return True once it is tracked as ``media_type``.

        A link made under another library type keeps its old entry until the
        replacement is matched and saved.
        """
        old = links.get(key)
        if old is None or old.item.media_type == media_type.value:
            self.import_entry(
                links, key, label, counts, media_type, resolve, write
            )
        else:
            old_item = old.item
            shared = self._is_shared(links, key, old_item)
            if not shared and self._keep_edited(old_item):
                counts["skipped"] += 1
                return False
            item = retry_on_lock(resolve)
            if item is None:
                self.warnings.append(f"Could not match {self.service} item {label}")
                counts["skipped"] += 1
                return False
            del links[key]
            self.import_entry(
                links, key, label, counts, media_type, lambda: item, write
            )
            if not shared:
                self._delete_entries(old_item)
        link = links.get(key)
        return link is not None and link.item.media_type == media_type.value

    def _import_book(self, book, links, counts, kind=AUTO):
        """Write one Komga book's progress, counting the outcome.

        Returns None when there is nothing to import, else whether it is tracked.
        """
        progress = book.get("readProgress") or {}
        completed = bool(progress.get("completed"))
        page = int(progress.get("page") or 0)
        if not completed and page <= 0:
            return None

        metadata = book.get("metadata") or {}
        title = metadata.get("title") or book.get("name") or ""
        is_book = kind == BOOKS or (
            kind == AUTO
            and (book.get("media") or {}).get("mediaType") == EPUB_MEDIA_TYPE
        )
        media_type = MediaTypes.BOOK if is_book else MediaTypes.COMIC_ISSUE
        if not media_types.selected(media_type.value):
            return False
        book_id = str(book.get("id") or "")

        return self._import_linked(
            links,
            book_id,
            title or book_id,
            counts,
            media_type,
            lambda: self._resolve_book_item(book, is_book),
            lambda item: self._write_progress(item, media_type, book, completed, page),
        )

    def _resolve_book_item(self, book, is_book):
        """Return the Floppy item a Komga book maps to, or None."""
        metadata = book.get("metadata") or {}
        title = metadata.get("title") or book.get("name") or ""
        if is_book:
            authors = [
                author["name"]
                for author in metadata.get("authors") or []
                if author.get("name")
                and str(author.get("role") or "").lower() in AUTHOR_ROLES
            ]
            return self.resolve_book_item(title, authors, metadata.get("isbn"))

        series = book.get("seriesTitle") or ""
        number = metadata.get("number") or book.get("number")
        label = f"{series} #{number}" if series and number else title or series
        for link in metadata.get("links") or []:
            match = COMICVINE_ISSUE_LINK.search(str(link.get("url") or ""))
            if match:
                return comic_issue_item(match.group(1), label, None)
        if not self.account.create_missing or not label:
            return None
        return self.manual_item(MediaTypes.COMIC_ISSUE, label)

    def _write_progress(self, item, media_type, book, completed, page):
        """Save the reading progress; return True if created, False if updated.

        Returns None when nothing changed.
        """
        model = (
            app.models.Book
            if media_type == MediaTypes.BOOK
            else app.models.ComicIssue
        )
        progress = book.get("readProgress") or {}
        pages_total = int((book.get("media") or {}).get("pagesCount") or 0)
        return write_reading_progress(
            self.user,
            item,
            model,
            progress=max(pages_total, page) if completed else page,
            completed=completed,
            read_at=parse_datetime(progress.get("readDate")) or timezone.now(),
            started_at=parse_datetime(progress.get("created")),
            entry_source=ENTRY_SOURCE,
        )

    def _import_series(self, series_id, kind, links, counts):
        """Write one manga or comic series from everything the server holds.

        Returns True once the series is tracked.
        """
        series = self.client.series(series_id)
        books = self.client.series_books(series_id)
        metadata = series.get("metadata") or {}
        title = metadata.get("title") or series.get("name") or series_id
        media_type = MediaTypes.MANGA if kind == MANGA else MediaTypes.COMIC
        if not media_types.selected(media_type.value):
            return False

        started = [book for book in books if _is_started(book)]
        if not started:
            return False
        read = [
            book
            for book in books
            if (book.get("readProgress") or {}).get("completed")
        ]
        read_at = max(
            (
                value
                for value in (
                    parse_datetime((book.get("readProgress") or {}).get("readDate"))
                    for book in started
                )
                if value
            ),
            default=timezone.now(),
        )
        # An ongoing series, or one of unknown length, is never finished.
        total = int(metadata.get("totalBookCount") or 0)
        completed = (
            metadata.get("status") == "ENDED"
            and total > 0
            and len(_distinct_numbers(read)) >= total
        )

        if kind == MANGA:
            chapters, volumes = _manga_progress(read)
            if read and not chapters and not volumes:
                self.warnings.append(
                    f"Could not tell chapters from volumes for {title}, so its "
                    "progress was not counted",
                )
            resolve = lambda: self._resolve_manga_item(title, metadata)  # noqa: E731
        else:
            chapters, volumes = len(_distinct_numbers(read)), None
            resolve = lambda: self._resolve_comic_item(title, metadata)  # noqa: E731

        return self._import_linked(
            links,
            f"{SERIES_KEY}{series_id}",
            title,
            counts,
            media_type,
            resolve,
            lambda item: self._write_series(
                item,
                chapters,
                volumes,
                completed=completed,
                read_at=read_at,
            ),
        )

    def _write_series(self, item, progress, volumes, *, completed, read_at):
        """Save series progress, never lowering what is already recorded."""
        model = TRACKING_MODELS[item.media_type]
        existing = model.objects.filter(user=self.user, item=item).first()
        if existing:
            progress = max(progress, existing.progress)
        extra = {}
        if volumes:
            extra["progress_volumes"] = max(
                volumes,
                (existing.progress_volumes or 0) if existing else 0,
            )
        return write_reading_progress(
            self.user,
            item,
            model,
            progress=progress,
            completed=completed
            or bool(existing and existing.status == Status.COMPLETED.value),
            read_at=read_at,
            started_at=None,
            entry_source=ENTRY_SOURCE,
            extra=extra,
        )

    def _tracked_series_item(self, model, titles):
        """Return the one series the user already tracks under any of these titles."""
        wanted = {_plain_title(title) for title in titles} - {""}
        matches = {
            entry.item_id: entry.item
            for entry in model.objects.filter(user=self.user).select_related("item")
            if _plain_title(entry.item.title) in wanted
        }
        return next(iter(matches.values())) if len(matches) == 1 else None

    def _resolve_manga_item(self, title, metadata):
        """Match a manga by its links, then the user's library, else add it."""
        urls = [str(link.get("url") or "") for link in metadata.get("links") or []]
        for source, pattern in MANGA_LINKS:
            for url in urls:
                if match := pattern.search(url):
                    return _manga_item(source, match.group(1), title)
        titles = [title] + [
            row.get("title") for row in metadata.get("alternateTitles") or []
        ]
        item = self._tracked_series_item(app.models.Manga, titles)
        if item:
            return item
        if not self.account.create_missing:
            return None
        return self.manual_item(MediaTypes.MANGA, title)

    def _resolve_comic_item(self, title, metadata):
        """Match a comic series by its Comic Vine link, else the user's library."""
        for link in metadata.get("links") or []:
            match = COMICVINE_VOLUME_LINK.search(str(link.get("url") or ""))
            if not match:
                continue
            try:
                return kavita.provider_item(
                    match.group(1),
                    MediaTypes.COMIC,
                    title,
                    self.user,
                    self.enable_provider_enrichment,
                )
            except services.ProviderAPIError as error:
                if not (
                    kavita.provider_unavailable(error)
                    or kavita.provider_not_found(error)
                ):
                    raise
                self.warnings.append(
                    f"Comic Vine could not identify Komga series {title}",
                )
                return None
        item = self._tracked_series_item(app.models.Comic, [title])
        if item:
            return item
        if not self.account.create_missing:
            return None
        return self.manual_item(MediaTypes.COMIC, title)

    def _fill_covers(self):
        """Give Komga items without artwork the server's cover.

        Only self-made titles this user may change: an item from a metadata
        provider is shared by the whole instance, and a private server's picture
        must not appear for other people. A failure never fails the sync.
        """
        stale = timezone.now() - COVER_RECHECK
        candidates = (
            KomgaBookLink.objects.filter(
                Q(cover_checked_at=None) | Q(cover_checked_at__lt=stale),
                user=self.user,
                item__source=Sources.MANUAL.value,
                item__image__in=["", settings.IMG_NONE],
            )
            .select_related("item")
            .order_by("cover_checked_at", "id")[:COVER_BATCH]
        )
        failures = 0
        filled = set()
        for link in candidates:
            try:
                if self._fill_cover(link):
                    filled.add(link.item.media_type)
                failures = 0
            except (MediaImportError, local_covers.CoverError, OSError) as error:
                logger.warning("Komga cover for %s failed: %s", link.komga_book_id, error)
                self.warnings.append(gettext_noop("Some Komga covers could not be fetched"))
                failures += 1
                if failures >= COVER_FAILURE_LIMIT:
                    break
        if filled:
            cache_utils.clear_library_view_caches(
                self.user.id,
                media_types=tuple(filled),
            )

    def _fill_cover(self, link):
        """Fetch and store one item's cover; return whether it got one."""
        item = link.item
        custom = item.manual_metadata or {}
        data = None
        if custom.get("image") in (
            None,
            "",
            settings.IMG_NONE,
        ) and manual_access.may_change_original(self.user, item):
            if link.komga_book_id.startswith(SERIES_KEY):
                resource, resource_id = "series", link.komga_book_id[len(SERIES_KEY) :]
            else:
                resource, resource_id = "books", link.komga_book_id
            data = self.client.thumbnail(resource, resource_id)
        if data:
            item.image = local_covers.store_bytes(data)
            retry_on_lock(lambda: item.save(update_fields=["image"]))
        link.cover_checked_at = timezone.now()
        retry_on_lock(lambda: link.save(update_fields=["cover_checked_at"]))
        return bool(data)


def _is_started(book):
    progress = book.get("readProgress") or {}
    return bool(progress.get("completed")) or int(progress.get("page") or 0) > 0


def _distinct_numbers(books):
    """Return each issue number once, so two copies of an issue count once."""
    return {
        str((book.get("metadata") or {}).get("number") or book.get("id"))
        for book in books
    }


def _manga_progress(books):
    """Return the highest chapter and volume the finished books name."""
    chapter = volume = 0
    for book in books:
        names = f"{(book.get('metadata') or {}).get('title') or ''} | {book.get('name') or ''}"
        if match := CHAPTER_MARKER.search(names):
            chapter = max(chapter, int(match.group(1)))
        elif match := VOLUME_MARKER.search(names):
            volume = max(volume, int(match.group(1)))
    return chapter, volume


def _plain_title(value):
    return " ".join(re.sub(r"[\W_]+", " ", str(value or "").casefold()).split())


def _manga_item(source, media_id, title):
    """Return the Item for a manga identified by a provider link."""
    if source == Sources.MAL:
        return kavita.mal_manga_item(media_id, title)
    identity = {
        "media_id": str(media_id),
        "source": source.value,
        "media_type": MediaTypes.MANGA.value,
    }
    existing = find_item_across_buckets(**identity)
    if existing:
        return existing
    item, _ = Item.objects.get_or_create(
        **identity,
        library_media_type=MediaTypes.MANGA.value,
        season_number=None,
        episode_number=None,
        defaults={
            "title": title,
            "original_title": title,
            "localized_title": title,
            "image": settings.IMG_NONE,
        },
    )
    return item
