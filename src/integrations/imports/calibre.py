"""Import a Calibre "Create catalog" CSV as owned books.

A catalog is an inventory, not a reading history: every row becomes an owned
copy, and nothing is marked read unless the person asks for rated books to be
tracked. Columns are configurable in Calibre, so only ``title`` is required and
anything unrecognised is ignored.

Format reference: ``calibre/library/catalogs/csv_xml.py``.
"""

import csv
import io
import logging
import re
from collections import defaultdict
from datetime import datetime
from hashlib import blake2s

from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_noop

import app
from app.models import (
    CollectionEntry,
    CollectionEntrySource,
    Item,
    ItemTag,
    MediaTypes,
    Sources,
    Status,
    Tag,
)
from app.providers import services
from app.services.manual_access import can_open_item
from app.services.metadata_fallback import has_synopsis
from integrations import import_progress
from integrations.imports import helpers
from integrations.imports.helpers import MediaImportError
from integrations.imports.reading_server import clean_isbn
from integrations.imports.storygraph import (
    BookResolver,
    classify_authors,
    extract_provider_authors,
    normalize_name,
)

logger = logging.getLogger(__name__)

SOURCE = "calibre"
RATING_STATUSES = (Status.COMPLETED.value, Status.PLANNING.value)
MAX_STARS = 5
# Calibre writes year 101 for an unset publication date.
EARLIEST_REAL_YEAR = 1000
# Catalog CSV prints identifiers as "isbn:978...,goodreads:1" or as a Python
# dict; both are read with a pattern so no file content is ever evaluated.
IDENTIFIER_ISBN_RE = re.compile(r"""\bisbn['"]?\s*:\s*['"]?([0-9Xx -]{9,17})""")


def parse_authors(value):
    """Split Calibre's ``A & B`` author string; a literal ``&`` is doubled."""
    names = str(value or "").replace("&&", "\0").split("&")
    return [name.replace("\0", "&").strip() for name in names if name.strip()]


def parse_isbn(row):
    """Return the row's ISBN from the ``isbn`` or ``identifiers`` column."""
    isbn = clean_isbn(row.get("isbn"))
    if isbn:
        return isbn
    match = IDENTIFIER_ISBN_RE.search(row.get("identifiers", ""))
    return clean_isbn(match.group(1)) if match else ""


def parse_rating(value):
    """Convert the catalog's 0-5 stars into a 0-10 score."""
    try:
        stars = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 < stars <= MAX_STARS:
        return None
    return round(stars * 2, 1)


def parse_datetime(value):
    """Return an aware datetime from a catalog date column, or None."""
    text = str(value or "").strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.year < EARLIEST_REAL_YEAR:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def importer(file, user, mode, rating_status=None):
    """Import a Calibre catalog CSV."""
    return CalibreImporter(file, user, mode, rating_status).import_data()


class CalibreImporter:
    """Turn catalog rows into owned copies, and optionally rated books."""

    def __init__(self, file, user, mode, rating_status=None):
        """Store the upload and the choices the run was requested with."""
        self.file = file
        self.user = user
        self.mode = mode
        self.rating_status = rating_status if rating_status in RATING_STATUSES else None
        self.counts = defaultdict(int)
        self.warnings = []
        self.resolver = BookResolver({})
        self.new_books = {}
        self.seen_records = defaultdict(int)
        self.import_run_id = import_progress.get_current_import_run_id()

    def import_data(self):
        """Import every row and return counts plus warnings."""
        rows = self._read_rows()
        if not rows:
            return {}, gettext_noop("The Calibre catalog contained no books.")

        self.isbn_items, self.title_items = self._index_library()
        total = len(rows)
        for number, row in enumerate(rows, start=1):
            import_progress.report(number, total, "Calibre")
            title = row.get("title", "")
            try:
                if not title:
                    self.counts["rejected"] += 1
                    self.warnings.append(f"Row {number}: no title, so it was skipped.")
                    continue
                self._process_row(row)
            except SoftTimeLimitExceeded:
                logger.warning("Calibre import hit the time limit at %s", number)
                self.warnings.append(
                    gettext_noop(
                        "Import stopped partway through because it was taking too "
                        "long. Run the import again to pick up the remaining books."
                    ),
                )
                break
            except services.ProviderAPIError as error:
                self.counts["failed"] += 1
                self.warnings.append(f"{title}: {error}. Run the import again later.")
            except Exception as error:
                logger.exception("Calibre row %s failed", number)
                self.counts["failed"] += 1
                self.warnings.append(f"Row {number} ({title}): {error}")

        if self.new_books:
            helpers.bulk_create_media(
                {MediaTypes.BOOK.value: list(self.new_books.values())},
                self.user,
            )
            self.counts[MediaTypes.BOOK.value] = len(self.new_books)
        if self.counts["updated"]:
            # The run's history counts "created" once anything is "updated".
            self.counts["created"] = self.counts["collection"] + len(self.new_books)
        return (
            {key: value for key, value in self.counts.items() if value},
            "\n".join(dict.fromkeys(self.warnings)),
        )

    def _read_rows(self):
        """Parse the CSV into dicts keyed by lowercase column name."""
        raw = self.file.read()
        try:
            text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
            reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff"), newline=""))
            columns = [str(name).strip().lower() for name in reader.fieldnames or []]
            if "title" not in columns:
                msg = gettext_noop(
                    "This file has no 'title' column. In Calibre, use Convert "
                    "books > Create catalog, choose CSV and include the title."
                )
                raise MediaImportError(msg)
            reader.fieldnames = columns
            return [
                {key: (value or "").strip() for key, value in row.items() if key}
                for row in reader
            ]
        except (UnicodeDecodeError, csv.Error) as error:
            msg = gettext_noop(
                "Could not read this file. Export a CSV catalog from Calibre."
            )
            raise MediaImportError(msg) from error

    def _index_library(self):
        """Index the books this person already tracks or owns."""
        tracked = app.models.Book.objects.filter(user=self.user)
        owned = CollectionEntry.objects.filter(
            user=self.user,
            item__media_type=MediaTypes.BOOK.value,
        )
        items = Item.objects.filter(
            Q(id__in=tracked.values("item_id")) | Q(id__in=owned.values("item_id")),
        )
        by_isbn, by_title = {}, defaultdict(list)
        for item in items:
            for value in item.isbn or []:
                by_isbn[clean_isbn(value)] = item
            by_title[normalize_name(item.title)].append(item)
        return by_isbn, by_title

    def _record_id(self, row, authors, isbn):
        """Return a stable identity for this catalog row within its library."""
        if row.get("uuid"):
            return row["uuid"][:200]
        # Calibre ids repeat between libraries, so one alone identifies nothing.
        if row.get("id") and row.get("library_name"):
            return f"{row['library_name']}:{row['id']}"[:200]
        key = "|".join(
            (row["title"].casefold(), normalize_name(" ".join(authors)), isbn),
        )
        return blake2s(key.encode()).hexdigest()

    def _process_row(self, row):
        """Import one book: find its item, keep its copy, apply its rating."""
        authors = parse_authors(row.get("authors"))
        isbn = parse_isbn(row)
        record_id = self._record_id(row, authors, isbn)
        occurrence = self.seen_records[record_id]
        self.seen_records[record_id] += 1
        link = (
            CollectionEntrySource.objects.select_related("entry__item")
            .filter(
                user=self.user,
                source=SOURCE,
                source_record_id=record_id,
                occurrence=occurrence,
            )
            .first()
        )
        # A provider lookup is slow, so it happens outside the transaction.
        resolved = None if link else self._find_item(row, authors, isbn)

        with transaction.atomic():
            if link is None:
                item = resolved or self._manual_item(row, authors, isbn)
                self._create_copy(row, item, record_id, occurrence)
            else:
                item = link.entry.item
                if self.mode == "overwrite":
                    self._update_copy(row, link.entry)
                else:
                    self.counts["skipped"] += 1
            if link is None or self.mode == "overwrite":
                self._apply_tags(item, row)
            self._apply_rating(item, row)

        for value in [isbn, *(item.isbn or [])]:
            if value:
                self.isbn_items[clean_isbn(value)] = item

    def _find_item(self, row, authors, isbn):
        """Match the library first, then the book providers."""
        if isbn in self.isbn_items:
            return self.isbn_items[isbn]
        # A title of only punctuation has no key to compare.
        key = normalize_name(row["title"])
        for item in self.title_items.get(key, []) if key else []:
            if authors and classify_authors(authors, item.authors or []) == "match":
                return item
        resolved = self.resolver.resolve(row["title"], authors, isbn)
        if not resolved:
            return None
        source, media_id, metadata = resolved
        item, _ = helpers.get_or_create_item_across_buckets(
            preferred_bucket=MediaTypes.BOOK.value,
            user=self.user,
            media_id=str(media_id),
            source=source,
            media_type=MediaTypes.BOOK.value,
            defaults={
                **Item.title_fields_from_metadata(
                    metadata,
                    fallback_title=row["title"],
                ),
                "image": metadata.get("image") or settings.IMG_NONE,
                "authors": extract_provider_authors(metadata),
                "isbn": (metadata.get("details") or {}).get("isbn") or [],
                "number_of_pages": metadata.get("max_progress") or None,
                "series_name": metadata.get("series_name"),
                "series_position": metadata.get("series_position"),
                "format": "ebook",
            },
        )
        return item

    def _manual_item(self, row, authors, isbn):
        """Keep a book no provider knows as this person's own title."""
        for item in Item.objects.filter(
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            title=row["title"],
        ).order_by("id"):
            if (
                can_open_item(self.user, item)
                and classify_authors(authors, item.authors or []) == "match"
            ):
                return item

        synopsis = row.get("comments", "")
        series = row.get("series") or None
        position = None
        if series:
            try:
                position = float(row.get("series_index", ""))
            except ValueError:
                position = None
        self.warnings.append(
            f"{row['title']}: not found on Hardcover or Open Library, so it was "
            "added as a manual book.",
        )
        return Item.objects.create(
            created_by=self.user,
            media_id=Item.generate_manual_id(),
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            library_media_type=MediaTypes.BOOK.value,
            title=row["title"],
            image="",
            authors=authors,
            isbn=[isbn] if isbn else [],
            publishers=row.get("publisher", "")[:255],
            series_name=series,
            series_position=position,
            release_datetime=parse_datetime(row.get("pubdate")),
            format="ebook",
            synopsis=synopsis if has_synopsis(synopsis) else "",
            manual_metadata={"synopsis": synopsis} if synopsis else {},
        )

    def _create_copy(self, row, item, record_id, occurrence):
        """Add the owned copy this catalog row describes."""
        entry = CollectionEntry.objects.create(
            user=self.user,
            item=item,
            media_type="digital",
        )
        CollectionEntrySource.objects.create(
            user=self.user,
            source=SOURCE,
            source_record_id=record_id,
            occurrence=occurrence,
            entry=entry,
            created_by_import_run_id=self.import_run_id,
        )
        self._set_collected_at(row, entry)
        self.counts["collection"] += 1

    def _update_copy(self, row, entry):
        """Refresh what Calibre owns on an existing copy."""
        self._set_collected_at(row, entry)
        self.counts["updated"] += 1

    def _set_collected_at(self, row, entry):
        """Use the date the book was added to Calibre, never as a read date."""
        added = parse_datetime(row.get("timestamp"))
        if added:
            # collected_at is auto_now_add, so it must be set post-save.
            CollectionEntry.objects.filter(id=entry.id).update(collected_at=added)

    def _apply_tags(self, item, row):
        """Keep Calibre tags as the person's own tags on the book."""
        for name in row.get("tags", "").split(","):
            cleaned = " ".join(name.split())[:50]
            if not cleaned:
                continue
            tag = Tag.objects.filter(user=self.user, name__iexact=cleaned).first()
            if tag is None:
                tag = Tag.objects.create(user=self.user, name=cleaned)
            ItemTag.objects.get_or_create(tag=tag, item=item)

    def _apply_rating(self, item, row):
        """Track a rated book, only when the person chose a status for them.

        A book already tracked keeps its status and dates; its score changes
        only in overwrite mode, or never when the catalog has no rating.
        """
        score = parse_rating(row.get("rating"))
        if score is None or self.rating_status is None or item.id in self.new_books:
            return
        tracked = (
            app.models.Book.objects.filter(user=self.user, item=item)
            .order_by("-id")
            .first()
        )
        if tracked:
            if self.mode == "overwrite" and tracked.score != score:
                tracked.score = score
                tracked.save(update_fields=["score"])
                self.counts["updated"] += 1
            return
        completed = self.rating_status == Status.COMPLETED.value
        book = app.models.Book(
            item=item,
            user=self.user,
            status=self.rating_status,
            score=score,
            progress=(item.number_of_pages or 0) if completed else 0,
        )
        book._history_date = parse_datetime(row.get("timestamp")) or timezone.now()
        self.new_books[item.id] = book
