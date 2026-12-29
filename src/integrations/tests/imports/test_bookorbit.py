"""Tests for the BookOrbit sync."""

import io
import tempfile
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django_celery_beat.models import PeriodicTask
from PIL import Image

from app.models import (
    Book,
    BookListeningSession,
    ComicIssue,
    Item,
    MediaTypes,
    Sources,
    Status,
)
from integrations.imports import bookorbit, helpers
from integrations.models import BookOrbitAccount, BookOrbitBookLink


# Shapes follow BookOrbit v3.11.0's BookCard, BookDetail and session list types.
def _book(book_id, status, *, progress=None, file_format="epub", **overrides):
    book = {
        "id": book_id,
        "title": f"Book {book_id}",
        "authors": ["Ann Author"],
        "isbn13": "9780000000001",
        "pageCount": 200,
        "rating": None,
        "seriesName": None,
        "seriesIndex": None,
        "readingProgress": progress,
        "files": [{"id": book_id * 10, "format": file_format, "role": "primary"}],
        "readStatus": {
            "status": status,
            "source": "manual",
            "startedAt": "2026-09-01T10:00:00.000Z",
            "finishedAt": "2026-09-20T12:00:00.000Z" if status == "read" else None,
            "updatedAt": "2026-09-20T12:00:00.000Z",
        },
    }
    book.update(overrides)
    return book


def _response(payload, status_code=200):
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    return response


_ORIGINAL_INIT = bookorbit.BookOrbitImporter.__init__


def _with_enrichment(importer, user):
    _ORIGINAL_INIT(importer, user)
    importer.enable_provider_enrichment = True


class BookOrbitSyncTestCase(TestCase):
    """A connected user and a fake BookOrbit server."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="orbit-user")
        self.account = BookOrbitAccount.objects.create(
            user=self.user,
            base_url="https://orbit.local/",
            api_key=helpers.encrypt("bok_key"),
        )
        self.books = []
        self.details = {}
        self.sessions = {}
        self.covers = {}
        self.gets = []
        self.data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)
        overrides = override_settings(FLOPPY_DATA_DIR=self.data_dir.name)
        overrides.enable()
        self.addCleanup(overrides.disable)

    def _post(self, url, **kwargs):
        self.query = (url, kwargs)
        return _response({"items": self.books, "total": len(self.books)})

    def _get(self, url, **kwargs):
        book_id = int(url.split("/books/")[1].split("/")[0])
        self.gets.append(url)
        if url.endswith("/sessions"):
            rows = self.sessions.get(book_id, [])
            return _response({"items": rows, "total": len(rows)})
        return _response(self.details.get(book_id, {}))

    def _cover(self, method, url, **kwargs):
        book_id = int(url.split("/books/")[1].split("/")[0])
        self.gets.append(url)
        data = self.covers.get(book_id)
        response = _response({}, 200 if data else 404)
        response.content = data
        return response

    def _sync(self, *books):
        if books:
            self.books = list(books)
        with (
            patch(
                "integrations.imports.reading_server.requests.post",
                side_effect=self._post,
            ),
            patch(
                "integrations.imports.reading_server.requests.get",
                side_effect=self._get,
            ),
            patch(
                "integrations.imports.bookorbit.send_to_self_hosted_pinned",
                side_effect=self._cover,
            ),
        ):
            return bookorbit.importer(None, self.user, "new")

    def _entry(self, title):
        return Book.objects.get(user=self.user, item__title=title)

    def _png(self):
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(buffer, format="PNG")
        return buffer.getvalue()


class BookOrbitImporterTests(BookOrbitSyncTestCase):
    """Cover what the sync writes and what it leaves alone."""

    def _offer_details(self):
        self.covers[1] = self._png()
        self.details[1] = {"description": "<p>A <b>fine</b> tale &amp; more.</p>"}
        return _book(
            1,
            "reading",
            file_format="m4b",
            hasCover=True,
            coverVersion="a",
            seriesName="The Saga",
            seriesIndex="2.5",
        )

    def test_an_audiobook_arrives_with_cover_synopsis_and_series(self):
        self._sync(self._offer_details())

        item = self._entry("Book 1").item
        self.assertTrue(item.image.startswith("/covers/"), item.image)
        self.assertEqual(item.synopsis, "A fine tale & more.")
        self.assertEqual(item.manual_metadata["synopsis"], item.synopsis)
        self.assertEqual((item.series_name, item.series_position), ("The Saga", 2.5))

    def test_home_card_covers_are_full_addresses_for_the_app(self):
        self._sync(self._offer_details())
        self.client.force_login(self.user)

        response = self.client.get("/api/v1/home/?presentation=1&limit=14")

        self.assertContains(response, '"src":"http://testserver/covers/')
        self.assertNotContains(response, '"src":"/covers/')

    def test_an_earlier_import_is_filled_in_without_touching_progress(self):
        self._sync(_book(1, "reading", file_format="m4b"))
        entry = self._entry("Book 1")
        entry.score = 7
        entry.save()
        # What opening the bare book's page leaves behind.
        Item.objects.update(synopsis="No synopsis available.")

        counts, _ = self._sync(self._offer_details())

        entry.refresh_from_db()
        self.assertEqual(float(entry.score), 7.0)
        self.assertEqual(counts["skipped"], 1)
        self.assertTrue(entry.item.image.startswith("/covers/"))
        self.assertEqual(entry.item.series_name, "The Saga")
        self.assertEqual(entry.item.synopsis, "A fine tale & more.")

    def test_details_already_on_the_item_are_kept(self):
        self._sync(_book(1, "reading", file_format="m4b"))
        Item.objects.update(
            image="https://example.com/mine.jpg",
            synopsis="Mine",
            series_name="My series",
        )

        self._sync(self._offer_details())

        item = self._entry("Book 1").item
        self.assertEqual(item.image, "https://example.com/mine.jpg")
        self.assertEqual(item.synopsis, "Mine")
        self.assertEqual(item.series_name, "My series")
        self.assertFalse([url for url in self.gets if url.endswith("/cover")])

    def test_a_synopsis_added_later_is_picked_up(self):
        book = _book(1, "reading", file_format="m4b", updatedAt="2026-10-01")
        self._sync(book)
        self.details[1] = {"description": "Added later."}

        self._sync({**book, "updatedAt": "2026-10-02"})

        self.assertEqual(self._entry("Book 1").item.synopsis, "Added later.")

    def test_unchanged_details_are_not_requested_again(self):
        book = self._offer_details()
        self._sync(book)
        self.gets.clear()

        self._sync(book)

        self.assertEqual(self.gets, [])

    def test_a_failed_cover_is_retried_and_does_not_fail_the_sync(self):
        book = self._offer_details()
        with patch.object(
            bookorbit.BookOrbitClient,
            "cover",
            side_effect=helpers.MediaImportError("down"),
        ):
            counts, warnings = self._sync(book)
        self.assertEqual(counts["created"], 1)
        self.assertIn("could not be fetched", warnings)

        self._sync(book)

        self.assertTrue(self._entry("Book 1").item.image.startswith("/covers/"))

    def test_a_reread_book_updates_only_its_newest_entry(self):
        self._sync(_book(1, "read"))
        first = self._entry("Book 1")
        second = Book.objects.create(
            user=self.user,
            item=first.item,
            status=Status.IN_PROGRESS.value,
        )

        self._sync(_book(1, "reading", progress=50))

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(second.progress, 100)
        self.assertEqual(first.status, Status.COMPLETED.value)
        self.assertEqual(Book.objects.filter(user=self.user).count(), 2)

    def test_query_asks_for_every_status_with_the_bearer_key(self):
        self._sync(_book(1, "want_to_read"))

        url, kwargs = self.query
        self.assertEqual(url, "https://orbit.local/api/v1/books/query")
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer bok_key"})
        rule = kwargs["json"]["filter"]["rules"][0]
        self.assertEqual(rule["field"], "readStatus")
        self.assertNotIn("unread", rule["value"])

    def test_statuses_map_to_floppy_statuses(self):
        expected = {
            "want_to_read": Status.PLANNING,
            "reading": Status.IN_PROGRESS,
            "rereading": Status.IN_PROGRESS,
            "on_hold": Status.PAUSED,
            "read": Status.COMPLETED,
            "skimmed": Status.COMPLETED,
            "abandoned": Status.DROPPED,
        }
        # Unrelated titles and authors, so no two match the same item.
        names = ["Emma", "Dune", "Beloved", "Ulysses", "Walden", "Ivanhoe", "Solaris"]
        titles = dict(zip(expected, names, strict=True))
        books = [
            _book(number, status, title=name, authors=[name], isbn13=None)
            for number, (status, name) in enumerate(titles.items(), 1)
        ]

        counts, warnings = self._sync(*books)

        for status, floppy_status in expected.items():
            entry = self._entry(titles[status])
            self.assertEqual(entry.status, floppy_status.value, status)
        self.assertEqual(counts["created"], len(expected))
        self.assertEqual(warnings, "")

    def test_progress_pages_dates_and_rating(self):
        self._sync(
            _book(1, "reading", progress=25, rating=4, ratingExact=4.5),
            _book(2, "read", title="Done", authors=["B"], isbn13=None, progress=40),
        )

        reading = self._entry("Book 1")
        self.assertEqual(reading.progress, 50)
        self.assertEqual(float(reading.score), 9.0)
        self.assertEqual(reading.entry_source, "bookorbit")
        self.assertEqual(reading.start_date, datetime(2026, 9, 1, 10, tzinfo=UTC))
        self.assertEqual(reading.item.isbn, ["9780000000001"])
        done = self._entry("Done")
        self.assertEqual(done.progress, 200)
        self.assertEqual(done.end_date, datetime(2026, 9, 20, 12, tzinfo=UTC))

    def test_full_progress_without_a_read_status_stays_in_progress(self):
        self._sync(_book(1, "reading", progress=100))

        entry = self._entry("Book 1")
        self.assertEqual(entry.status, Status.IN_PROGRESS.value)
        self.assertEqual(entry.progress, 199)

    def test_unchanged_book_is_not_written_again(self):
        """A Floppy edit or deletion stands until BookOrbit reports a change."""
        book = _book(1, "reading", progress=25)
        self._sync(book)
        Book.objects.get(user=self.user).delete()

        counts, _ = self._sync(book)

        self.assertFalse(Book.objects.filter(user=self.user).exists())
        self.assertEqual(counts["skipped"], 1)

    def test_changed_book_updates_and_keeps_a_floppy_rating(self):
        self._sync(_book(1, "reading", progress=25))
        entry = self._entry("Book 1")
        entry.score = 3
        entry.save()

        self._sync(_book(1, "reading", progress=50, rating=5))

        entry.refresh_from_db()
        self.assertEqual(entry.progress, 100)
        self.assertEqual(float(entry.score), 3.0)
        self.assertEqual(Item.objects.count(), 1)

    def test_matches_a_library_book_by_isbn(self):
        item = Item.objects.create(
            media_id="mine",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            title="A different title",
            isbn=["978-0000000001"],
            number_of_pages=100,
        )
        Book.objects.create(user=self.user, item=item, status=Status.PLANNING.value)

        self._sync(_book(1, "reading", progress=50))

        entry = Book.objects.get(user=self.user)
        self.assertEqual(entry.item, item)
        self.assertEqual(entry.progress, 50)
        self.assertEqual(entry.status, Status.IN_PROGRESS.value)

    def test_unknown_ebook_is_looked_up_by_isbn(self):
        """The ISBN picks the edition even when its catalogued title differs."""
        metadata = {
            "title": "Book 1, or, The Longer Title",
            "max_progress": 720,
            "details": {"isbn": ["0000000000"]},
        }
        found = {"media_id": "OL1M", "source": Sources.OPENLIBRARY.value}
        with (
            patch.object(
                bookorbit.BookOrbitImporter,
                "__init__",
                autospec=True,
                side_effect=_with_enrichment,
            ),
            patch(
                "app.providers.services.search",
                return_value={"results": [found]},
            ),
            patch(
                "app.providers.services.get_media_metadata",
                return_value=metadata,
            ),
        ):
            self._sync(_book(1, "reading", progress=25))

        entry = Book.objects.get(user=self.user)
        self.assertEqual(entry.item.media_id, "OL1M")
        self.assertEqual(entry.item.source, Sources.OPENLIBRARY.value)
        self.assertEqual(entry.progress, 180)

    def test_openlibrary_aiohttp_outage_skips_book_instead_of_failing_import(self):
        """An Open Library aiohttp disconnect skips only that book and continues."""
        import aiohttp

        session = MagicMock()
        session.__aenter__.return_value = session
        session.__aexit__.return_value = None
        session.get.side_effect = aiohttp.ClientConnectorError(
            MagicMock(),
            OSError("Connection reset by peer"),
        )

        def fake_search(media_type, query, page, source):
            if source == Sources.OPENLIBRARY.value:
                if "Book 1" in query or "9780000000001" in query:
                    return {
                        "results": [
                            {
                                "media_id": "OL1M",
                                "source": Sources.OPENLIBRARY.value,
                                "title": "Book 1",
                            },
                        ],
                    }
                return {"results": []}
            raise bookorbit.services.ProviderAPIError(
                source,
                RuntimeError("Provider unavailable"),
            )

        def fake_api_request(provider, method, url, **kwargs):
            if provider == Sources.OPENLIBRARY.value:
                if url.endswith("/books/OL1M.json"):
                    return {"title": "Book 1", "works": [{"key": "/works/OL1W"}]}
                if url.endswith("/works/OL1W.json"):
                    return {"key": "/works/OL1W"}
            raise AssertionError(f"Unexpected call: {provider} {method} {url}")

        with (
            patch.object(
                bookorbit.BookOrbitImporter,
                "__init__",
                autospec=True,
                side_effect=_with_enrichment,
            ),
            patch(
                "integrations.imports.storygraph.BOOK_METADATA_PROVIDER_ORDER",
                (Sources.OPENLIBRARY.value,),
            ),
            patch("app.providers.services.search", side_effect=fake_search),
            patch("app.providers.openlibrary.cache.get", return_value=None),
            patch("app.providers.openlibrary.cache.set"),
            patch(
                "app.providers.openlibrary.services.api_request",
                side_effect=fake_api_request,
            ),
            patch("aiohttp.ClientSession", return_value=session),
        ):
            counts, _ = self._sync(
                _book(1, "reading", progress=25, isbn13="9780000000001"),
                _book(2, "reading", progress=50, title="Book 2", isbn13=None),
            )

        self.assertEqual(counts["created"], 1)
        self.assertFalse(
            Book.objects.filter(user=self.user, item__title="Book 1").exists(),
        )
        self.assertTrue(
            Book.objects.filter(user=self.user, item__title="Book 2").exists(),
        )

    def test_audiobook_counts_minutes_and_imports_listening_sessions(self):
        """An audio copy is its own item, apart from the ebook of the same title."""
        self.details[2] = {"audioMetadata": {"durationSeconds": 36000}}
        self.sessions[2] = [
            {
                "id": 7,
                "sessionType": "listen",
                "format": "m4b",
                "startedAt": "2026-09-19T08:00:00.000Z",
                "durationSeconds": 1800,
                "endProgress": 25,
            },
        ]
        audio = _book(2, "reading", progress=25, file_format="m4b", title="Book 1")

        self._sync(_book(1, "reading", progress=25), audio)

        self.assertEqual(Item.objects.count(), 2)
        entry = Book.objects.get(user=self.user, item__format="audiobook")
        self.assertEqual(entry.item.runtime_minutes, 600)
        self.assertEqual(entry.progress, 150)
        session = BookListeningSession.objects.get(book=entry)
        self.assertEqual((session.minutes, session.position_minutes), (30, 150))

    def test_comic_becomes_a_comic_issue(self):
        self._sync(
            _book(
                1,
                "reading",
                progress=50,
                file_format="cbz",
                seriesName="Saga",
                seriesIndex="2",
                pageCount=30,
            ),
        )

        entry = ComicIssue.objects.get(user=self.user)
        self.assertEqual(entry.item.title, "Saga #2")
        self.assertEqual(entry.progress, 15)

    def test_rejected_key_marks_the_connection_broken(self):
        with (
            patch(
                "integrations.imports.reading_server.requests.post",
                return_value=_response({}, status_code=401),
            ),
            self.assertRaises(helpers.ConnectionAuthError),
        ):
            bookorbit.importer(None, self.user, "new")

        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)

    def test_links_are_kept_apart_per_server(self):
        self._sync(_book(1, "reading", progress=25))

        link = BookOrbitBookLink.objects.get(user=self.user)
        self.assertEqual(link.bookorbit_book_id, "https://orbit.local::1")


class BookOrbitViewTests(TestCase):
    """Cover connecting, the provider tabs and disconnecting."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="orbit-view",
            password="test-password",
        )
        self.client.force_login(self.user)

    def test_connect_saves_encrypted_key_and_schedules_then_disconnects(self):
        with (
            patch(
                "integrations.imports.reading_server.requests.get",
                return_value=_response({"id": 1}),
            ) as get,
            patch("integrations.tasks.import_bookorbit.delay"),
        ):
            self.client.post(
                reverse("bookorbit_connect"),
                {"base_url": "https://orbit.local/api/v1/", "api_key": "bok_key"},
            )

        self.assertEqual(get.call_args.args[0], "https://orbit.local/api/v1/auth/me")
        account = BookOrbitAccount.objects.get(user=self.user)
        self.assertNotEqual(account.api_key, "bok_key")
        self.assertTrue(
            PeriodicTask.objects.filter(task="Import from BookOrbit (Recurring)"),
        )

        self.client.post(reverse("bookorbit_disconnect"))

        self.assertFalse(BookOrbitAccount.objects.exists())
        self.assertFalse(
            PeriodicTask.objects.filter(task="Import from BookOrbit (Recurring)"),
        )

    def test_provider_tabs_show_setup_and_sync(self):
        url = reverse("provider_detail", args=["bookorbit"])

        connection = self.client.get(f"{url}?tab=connection")
        self.assertContains(connection, "set Expires to Never")

        BookOrbitAccount.objects.create(
            user=self.user,
            base_url="https://orbit.local",
            api_key=helpers.encrypt("bok_key"),
        )
        imports = self.client.get(f"{url}?tab=import")
        self.assertTrue(imports.context["provider_detail"]["connection"]["canSync"])
        self.assertContains(imports, "Every 15 minutes")
