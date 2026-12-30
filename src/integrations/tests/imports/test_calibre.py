"""Calibre catalog CSV import."""

from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from app.models import (
    Book,
    CollectionEntry,
    Item,
    ItemTag,
    MediaTypes,
    Sources,
    Status,
)
from app.providers import services
from integrations.imports import calibre
from integrations.imports.helpers import MediaImportError

# The shape calibre/library/catalogs/csv_xml.py writes: BOM, internal field
# names, everything quoted, ratings already converted to 0-5 stars.
CATALOG = (
    "﻿title,authors,identifiers,isbn,rating,series,series_index,tags,"
    "timestamp,pubdate,publisher,comments,uuid,#myread\n"
    '"The Example Book","Ann Author & Barry && Co",'
    "\"{'isbn': '9781234567897', 'goodreads': '1'}\",\"\",\"4.5\","
    '"Example Series","2.5","Fantasy, Fiction","2026-10-01T12:00:00+00:00",'
    '"0101-01-01T00:00:00+00:00","Pub ""Quoted""","A story.","uuid-1","yes"\n'
    '"Unrated Bög","Cee Writer","","","","","1","",'
    '"","","","","uuid-2",""\n'
)


class CalibreImportTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="reader", password="password"
        )
        patcher = patch.object(calibre.BookResolver, "resolve", return_value=None)
        self.resolve = patcher.start()
        self.addCleanup(patcher.stop)

    def run_import(self, content=CATALOG, mode="new", rating_status=None):
        return calibre.importer(
            BytesIO(content.encode("utf-8")), self.user, mode, rating_status
        )

    def test_books_become_owned_copies_without_reading_history(self):
        counts, warnings = self.run_import()

        self.assertEqual(counts["collection"], 2)
        self.assertEqual(Book.objects.count(), 0)
        item = Item.objects.get(title="The Example Book")
        self.assertEqual(item.source, Sources.MANUAL.value)
        self.assertEqual(item.created_by, self.user)
        self.assertEqual(item.authors, ["Ann Author", "Barry & Co"])
        self.assertEqual(item.isbn, ["9781234567897"])
        self.assertEqual(item.series_name, "Example Series")
        self.assertEqual(item.series_position, 2.5)
        self.assertEqual(item.publishers, 'Pub "Quoted"')
        self.assertIsNone(item.release_datetime)
        entry = CollectionEntry.objects.get(item=item)
        self.assertEqual(entry.media_type, "digital")
        self.assertEqual(entry.collected_at.year, 2026)
        self.assertEqual(
            sorted(ItemTag.objects.values_list("tag__name", flat=True)),
            ["Fantasy", "Fiction"],
        )
        self.assertIn("manual book", warnings)

    def test_reimport_creates_nothing_new(self):
        self.run_import()
        counts, _warnings = self.run_import()

        self.assertEqual(counts, {"skipped": 2})
        self.assertEqual(Item.objects.count(), 2)
        self.assertEqual(CollectionEntry.objects.count(), 2)

    def test_overwrite_updates_copies_in_place(self):
        self.run_import()
        counts, _warnings = self.run_import(mode="overwrite")

        self.assertEqual(counts["updated"], 2)
        self.assertEqual(CollectionEntry.objects.count(), 2)

    def test_rating_status_tracks_only_rated_books(self):
        self.run_import()
        # Choosing ratings on a later run still applies them.
        counts, _warnings = self.run_import(rating_status=Status.COMPLETED.value)

        self.assertEqual(counts[MediaTypes.BOOK.value], 1)
        book = Book.objects.get()
        self.assertEqual(book.score, 9)
        self.assertEqual(book.status, Status.COMPLETED.value)
        self.assertIsNone(book.end_date)

    def test_ratings_never_change_status_of_a_tracked_book(self):
        self.run_import(rating_status=Status.PLANNING.value)
        Book.objects.update(status=Status.DROPPED.value, score=2)

        self.run_import(rating_status=Status.COMPLETED.value)
        self.assertEqual(Book.objects.get().score, 2)

        self.run_import(mode="overwrite", rating_status=Status.COMPLETED.value)
        book = Book.objects.get()
        self.assertEqual((book.score, book.status), (9, Status.DROPPED.value))
        self.assertEqual(Book.objects.count(), 1)

    def test_owned_book_is_matched_by_isbn_before_any_provider(self):
        item = Item.objects.create(
            media_id="100",
            source=Sources.HARDCOVER.value,
            media_type=MediaTypes.BOOK.value,
            title="Another Title",
            image="",
            isbn=["9781234567897"],
        )
        CollectionEntry.objects.create(user=self.user, item=item)

        self.run_import()

        self.assertEqual(CollectionEntry.objects.filter(item=item).count(), 2)
        self.assertNotIn(
            "The Example Book",
            [call.args[0] for call in self.resolve.call_args_list],
        )

    def test_provider_match_is_used(self):
        self.resolve.side_effect = lambda title, authors, isbn: (
            (Sources.HARDCOVER.value, "55", {"title": title, "image": "x.jpg"})
            if isbn
            else None
        )
        self.run_import()

        item = Item.objects.get(media_id="55")
        self.assertEqual(item.source, Sources.HARDCOVER.value)
        self.assertEqual(item.title, "The Example Book")

    def test_provider_outage_skips_the_book_instead_of_guessing(self):
        error = services.ProviderAPIError(Sources.HARDCOVER.value, OSError("down"))
        self.resolve.side_effect = error
        counts, warnings = self.run_import()

        self.assertEqual(counts, {"failed": 2})
        self.assertEqual(Item.objects.count(), 0)
        self.assertIn("Run the import again", warnings)

    def test_non_latin_titles_stay_distinct(self):
        self.run_import("title,authors\nОснование,Айзек Азимов\n")  # noqa: RUF001
        self.run_import("title,authors\nНемезида,Айзек Азимов\n")  # noqa: RUF001

        self.assertEqual(Item.objects.count(), 2)

    def test_same_id_from_two_libraries_is_two_books(self):
        self.run_import("title,authors,id\nFirst,A,1\n")
        counts, _warnings = self.run_import("title,authors,id\nSecond,B,1\n")

        self.assertEqual(counts["collection"], 1)
        self.assertEqual(CollectionEntry.objects.count(), 2)

    def test_minimal_columns_and_missing_title(self):
        counts, _warnings = self.run_import('authors,title\n"A","Only Title"\n')
        self.assertEqual(counts["collection"], 1)
        with self.assertRaises(MediaImportError):
            self.run_import("authors\nA\n")

    def test_web_upload_queues_the_task(self):
        self.client.force_login(self.user)
        with patch("integrations.tasks.import_calibre.delay") as queued:
            response = self.client.post(
                reverse("import_calibre"),
                {
                    "calibre_csv": SimpleUploadedFile("c.csv", CATALOG.encode()),
                    "mode": "new",
                    "calibre_ratings": Status.PLANNING.value,
                },
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            queued.call_args.kwargs["rating_status"], Status.PLANNING.value
        )
