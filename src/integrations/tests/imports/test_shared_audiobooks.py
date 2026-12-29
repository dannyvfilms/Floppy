"""One audiobook synced from both Audiobookshelf and BookOrbit (#1822)."""

from app.models import Book, Item, Status
from integrations.imports import helpers
from integrations.imports.audiobookshelf import AudiobookshelfImporter
from integrations.models import AudiobookshelfAccount, BookOrbitBookLink
from integrations.tests.imports import test_bookorbit as orbit

HOURS_10 = 36000


class SharedAudiobookTests(orbit.BookOrbitSyncTestCase):
    """Neither server may duplicate the book or move it backwards."""

    def setUp(self):
        super().setUp()
        AudiobookshelfAccount.objects.create(
            user=self.user,
            base_url="https://abs.example.com",
            api_token=helpers.encrypt("token"),
        )

    def _abs(self, seconds, *, title="Dune", duration=HOURS_10, finished=False, item_id=None):
        importer = AudiobookshelfImporter(self.user)
        importer.enable_provider_enrichment = False
        importer._upsert_book(
            {
                "libraryItemId": item_id or title,
                "currentTime": seconds,
                "duration": duration,
                "isFinished": finished,
                "lastUpdate": 1_790_000_000_000,
            },
            {
                "media": {
                    "duration": duration,
                    "metadata": {"title": title, "authorName": "Frank Herbert"},
                },
            },
        )

    def _orbit(self, percent, *, title="Dune", duration=HOURS_10, status="reading"):
        self.details[7] = {"audioMetadata": {"durationSeconds": duration}}
        self._sync(
            orbit._book(
                7,
                status,
                progress=percent,
                file_format="m4b",
                title=title,
                authors=["Herbert, Frank"],
            ),
        )

    def _progress(self):
        return list(
            Book.objects.filter(user=self.user)
            .order_by("item__title")
            .values_list("item__title", "progress"),
        )

    def test_audiobookshelf_first_keeps_the_furthest_position(self):
        self._abs(3600)
        self._orbit(50)
        self._abs(3600)

        self.assertEqual(self._progress(), [("Dune", 300)])

    def test_bookorbit_first_does_not_list_the_book_twice(self):
        self._orbit(50)
        self._abs(3600)

        self.assertEqual(self._progress(), [("Dune", 300)])
        self.assertEqual(Item.objects.count(), 1)
        book = Book.objects.get()
        self.assertEqual(book.item.source, "audiobookshelf")
        self.assertEqual(BookOrbitBookLink.objects.get().item, book.item)

        self._orbit(60)
        self.assertEqual(self._progress(), [("Dune", 360)])

    def test_bookorbit_want_to_read_does_not_reset_a_started_book(self):
        self._abs(3600)
        self._orbit(0, status="want_to_read")

        book = Book.objects.get()
        self.assertEqual((book.status, book.progress), (Status.IN_PROGRESS.value, 60))

    def test_finishing_on_either_server_finishes_the_book(self):
        self._orbit(50)
        self._abs(HOURS_10, finished=True)

        book = Book.objects.get()
        self.assertEqual((book.status, book.progress), (Status.COMPLETED.value, 600))

    def test_one_server_may_still_rewind(self):
        self._abs(7200)
        self._abs(3600)

        self.assertEqual(self._progress(), [("Dune", 60)])

    def test_a_sequel_stays_a_separate_book(self):
        self._abs(3600)
        self._orbit(50, title="Dune Messiah", duration=18000)

        self.assertEqual(
            self._progress(),
            [("Dune", 60), ("Dune Messiah", 150)],
        )

    def test_a_different_recording_is_not_merged(self):
        self._orbit(50, duration=18000)
        self._abs(3600)

        self.assertEqual(Book.objects.count(), 2)

    def test_the_takeover_keeps_what_only_the_copy_had(self):
        self._orbit(50)
        copy = Item.objects.get()
        copy.synopsis = "Sand and spice."
        copy.series_name = "Dune"
        copy.save(update_fields=["synopsis", "series_name"])

        self._abs(3600)
        self._abs(3600)

        item = Item.objects.get()
        self.assertEqual(
            (item.synopsis, item.series_name),
            ("Sand and spice.", "Dune"),
        )
        self.assertEqual(BookOrbitBookLink.objects.get().details_state, "")

    def test_bookorbit_picks_the_matching_recording(self):
        self._abs(0, duration=18000, item_id="short")
        self._abs(3600, item_id="long")

        self._orbit(50)

        self.assertEqual(Item.objects.count(), 2)
        self.assertEqual(
            BookOrbitBookLink.objects.get().item.runtime_minutes,
            600,
        )
