import zipfile
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from app.models import ItemTag, MediaTypes, Movie, Sources, Status
from integrations.imports.helpers import MediaImportError
from integrations.imports.letterboxd import LetterboxdExport, importer
from integrations.upload_staging import discard_staged_upload
from lists.models import CustomList

DIARY_HEADER = "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date\n"
WATCHED_HEADER = "Date,Name,Year,Letterboxd URI\n"
RATINGS_HEADER = "Date,Name,Year,Letterboxd URI,Rating\n"
REVIEWS_HEADER = (
    "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date,Review\n"
)
LIST_PREAMBLE = (
    "Letterboxd list export v7\n"
    "Date,Name,Tags,URL,Description\n"
    '2024-01-01,Favourites,"animated, satoshi",https://boxd.it/list1,My favourite films\n'
    "\n"
    "Position,Name,Year,URL,Description\n"
)

# TMDB stand-ins keyed by the exact title the search is queried with.
SEARCH_RESULTS = {
    "Perfect Blue": [{"media_id": 10494, "title": "Perfect Blue", "year": 1997}],
    "Amélie": [{"media_id": 194, "title": "Amélie", "year": 2001}],
    "Rated Only": [{"media_id": 9001, "title": "Rated Only", "year": 2020}],
    "Watched Only": [{"media_id": 9002, "title": "Watched Only", "year": 2019}],
    "Watchlisted": [{"media_id": 9003, "title": "Watchlisted", "year": 2022}],
    "Diary Film": [{"media_id": 9004, "title": "Diary Film", "year": 2010}],
    "Review Only": [{"media_id": 9005, "title": "Review Only", "year": 2018}],
    "Ambiguous": [
        {"media_id": 9201, "title": "Ambiguous", "year": 2021},
        {"media_id": 9202, "title": "Ambiguous", "year": 2021},
    ],
    "List Film One": [{"media_id": 9101, "title": "List Film One", "year": 2001}],
    "List Film Two": [{"media_id": 9102, "title": "List Film Two", "year": 2002}],
}


def _zip_bytes(files):
    """Build an in-memory zip from a {filename: text} mapping."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    buffer.seek(0)
    return buffer


def _metadata_side_effect(media_type, _tmdb_id, _title, _season_number=None, **_kwargs):
    return {"title": _title, "image": "movie.jpg"}


def _search_side_effect(_media_type, query, _page, source=None, **_kwargs):
    return {"results": SEARCH_RESULTS.get(query, [])}


def _find_side_effect(imdb_id, _source):
    return {"movie_results": [{"id": 9300, "title": "By IMDb"}]}


def _full_export():
    """A representative export: diary rewatches, a rating, reviews and a list."""
    return {
        "diary.csv": DIARY_HEADER
        + "2023-06-02,Perfect Blue,1997,https://boxd.it/aaa,4.5,,satoshi kon,2023-06-01\n"
        + '2024-01-16,Perfect Blue,1997,https://boxd.it/bbb,5,yes,"satoshi kon, anime",2024-01-15\n'
        + "2020-05-02,Diary Film,2010,https://boxd.it/ccc,3,,diary tag,2020-05-01\n",
        "watched.csv": WATCHED_HEADER
        + "2024-02-01,Perfect Blue,1997,https://boxd.it/ddd\n"
        + "2019-03-01,Watched Only,2019,https://boxd.it/eee\n",
        "ratings.csv": RATINGS_HEADER
        + "2024-02-01,Perfect Blue,1997,https://boxd.it/ddd,5\n"
        + "2020-06-01,Rated Only,2020,https://boxd.it/fff,4.5\n",
        "reviews.csv": REVIEWS_HEADER
        + "2023-06-02,Perfect Blue,1997,https://boxd.it/aaa2,4.5,,rewatch-feels,2023-06-01,First watch thoughts\n"
        + '2024-01-16,Perfect Blue,1997,https://boxd.it/bbb2,5,yes,spoilers,2024-01-15,"<p>Still great, again.</p>"\n'
        + "2020-05-03,Diary Film,2010,https://boxd.it/ccc2,3,,,,Undated diary review\n",
        "watchlist.csv": WATCHED_HEADER
        + "2024-03-01,Watchlisted,2022,https://boxd.it/ggg\n"
        + "2024-03-02,Perfect Blue,1997,https://boxd.it/hhh\n",
        "lists/favourites.csv": LIST_PREAMBLE
        + "1,List Film One,2001,https://boxd.it/listfilm1,A note\n"
        + "2,List Film Two,2002,https://boxd.it/listfilm2,\n",
        "deleted/diary.csv": DIARY_HEADER
        + "2021-01-01,Deleted Film,2000,https://boxd.it/gone,5,,gone,2021-01-01\n",
        "profile.csv": "Username,Name\nsomeone,Someone\n",
    }


@patch("integrations.imports.letterboxd.services.tmdb.find", side_effect=_find_side_effect)
@patch("app.providers.services.search", side_effect=_search_side_effect)
@patch("lists.imports.trakt._get_metadata", side_effect=_metadata_side_effect)
@patch(
    "integrations.imports.trakt.TraktImporter._get_metadata",
    side_effect=_metadata_side_effect,
)
@patch("app.providers.tmdb.enabled", return_value=True)
class LetterboxdImportTests(TestCase):
    """End-to-end imports with TMDB mocked out."""

    def setUp(self):
        """Create a user and clear cached provider payloads."""
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",
        )

    def test_diary_rewatches_rates_reviews_and_tags(self, *_mocks):
        counts, _ = importer(_zip_bytes(_full_export()), self.user, "new")

        rows = Movie.objects.filter(user=self.user, item__media_id="10494").order_by(
            "end_date",
        )
        self.assertEqual(rows.count(), 2)
        self.assertEqual(
            [row.end_date for row in rows],
            [
                datetime(2023, 6, 1, tzinfo=UTC),
                datetime(2024, 1, 15, tzinfo=UTC),
            ],
        )
        for row in rows:
            self.assertEqual(row.status, Status.COMPLETED.value)
            # ratings.csv is the current rating and wins over diary snapshots.
            self.assertEqual(row.score, Decimal("10.0"))

        first, second = rows
        self.assertEqual(first.notes, "First watch thoughts")
        self.assertEqual(second.notes, "Still great, again.")

        tag_names = set(
            ItemTag.objects.filter(item__media_id="10494").values_list(
                "tag__name",
                flat=True,
            ),
        )
        self.assertEqual(tag_names, {"satoshi kon", "anime", "rewatch-feels"})

        # No ratings.csv row for Diary Film, so its diary rating stays.
        diary_row = Movie.objects.get(user=self.user, item__media_id="9004")
        self.assertEqual(diary_row.score, Decimal("6.0"))
        self.assertEqual(diary_row.notes, "Undated diary review")
        self.assertEqual(counts[MediaTypes.MOVIE.value], 6)

    def test_rating_only_watched_only_and_watchlist_only(self, *_mocks):
        importer(_zip_bytes(_full_export()), self.user, "new")

        rated = Movie.objects.get(user=self.user, item__media_id="9001")
        self.assertIsNone(rated.status)
        self.assertEqual(rated.score, Decimal("9.0"))
        self.assertIsNone(rated.end_date)

        watched = Movie.objects.get(user=self.user, item__media_id="9002")
        self.assertEqual(watched.status, Status.COMPLETED.value)
        self.assertIsNone(watched.end_date)
        self.assertIsNone(watched.score)

        planned = Movie.objects.get(user=self.user, item__media_id="9003")
        self.assertEqual(planned.status, Status.PLANNING.value)

        # The watchlisted Perfect Blue stays completed, never planned.
        self.assertEqual(
            Movie.objects.filter(
                user=self.user,
                item__media_id="10494",
                status=Status.PLANNING.value,
            ).count(),
            0,
        )

    def test_lists_are_imported_privately_in_order(self, *_mocks):
        importer(_zip_bytes(_full_export()), self.user, "new")

        custom_list = CustomList.objects.get(owner=self.user, source="letterboxd")
        self.assertEqual(custom_list.name, "Favourites")
        self.assertEqual(custom_list.description, "My favourite films")
        self.assertEqual(custom_list.tags, ["animated", "satoshi"])
        self.assertEqual(custom_list.visibility, "private")
        titles = list(
            custom_list.items.order_by("customlistitem__list_item_id").values_list(
                "title",
                flat=True,
            ),
        )
        self.assertEqual(titles, ["List Film One", "List Film Two"])

    def test_reimporting_the_same_archive_adds_nothing(self, *_mocks):
        importer(_zip_bytes(_full_export()), self.user, "new")
        counts, _ = importer(_zip_bytes(_full_export()), self.user, "new")

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 6)
        first = Movie.objects.get(
            user=self.user,
            item__media_id="10494",
            end_date=datetime(2023, 6, 1, tzinfo=UTC),
        )
        self.assertEqual(first.notes, "First watch thoughts")
        self.assertEqual(
            ItemTag.objects.filter(item__media_id="10494").count(),
            3,
        )
        self.assertEqual(
            CustomList.objects.filter(owner=self.user, source="letterboxd").count(),
            1,
        )
        self.assertEqual(
            CustomList.objects.get(owner=self.user, source="letterboxd").items.count(),
            2,
        )
        self.assertEqual(counts.get(MediaTypes.MOVIE.value, 0), 0)

    def test_ambiguous_title_is_skipped_with_a_warning(self, *_mocks):
        _, messages = importer(
            _zip_bytes(
                {
                    "diary.csv": DIARY_HEADER
                    + "2021-06-01,Ambiguous,2021,https://boxd.it/amb,4,,,2021-06-01\n",
                },
            ),
            self.user,
            "new",
        )

        self.assertEqual(Movie.objects.filter(user=self.user).count(), 0)
        self.assertIn("Ambiguous", messages)

    def test_unicode_titles_match(self, *_mocks):
        importer(
            _zip_bytes(
                {
                    "diary.csv": DIARY_HEADER
                    + "2001-05-01,Amélie,2001,https://boxd.it/uni,4.5,,french,2001-05-01\n",
                },
            ),
            self.user,
            "new",
        )

        movie = Movie.objects.get(user=self.user, item__media_id="194")
        self.assertEqual(movie.score, Decimal("9.0"))

    def test_imdb_id_resolves_to_tmdb_once(self, *_mocks):
        # The _find_side_effect patch is the first class decorator from below
        # visible here as the last positional mock argument.
        mock_find = _mocks[-1]
        importer(
            _zip_bytes(
                {
                    "diary.csv": "Date,Name,Year,Letterboxd URI,imdbID,Rating,Rewatch,Tags,Watched Date\n"
                    "2020-01-01,By IMDb,2020,https://boxd.it/im,tt1234567,4,,,2020-01-01\n",
                },
            ),
            self.user,
            "new",
        )

        self.assertTrue(Movie.objects.filter(user=self.user, item__media_id="9300").exists())
        self.assertEqual(mock_find.call_count, 1)

    def test_dated_review_without_diary_row_records_the_watch(self, *_mocks):
        importer(
            _zip_bytes(
                {
                    "reviews.csv": REVIEWS_HEADER
                    + "2023-05-06,Review Only,2018,https://boxd.it/ro,3.5,,,2023-05-05,Only a review\n",
                },
            ),
            self.user,
            "new",
        )

        movie = Movie.objects.get(user=self.user, item__media_id="9005")
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.end_date, datetime(2023, 5, 5, tzinfo=UTC))
        self.assertEqual(movie.notes, "Only a review")
        self.assertEqual(movie.score, Decimal("7.0"))

    def test_single_import_format_csv_uses_tmdb_ids_without_search(self, *_mocks):
        mock_search = _mocks[-2]
        content = (
            "tmdbID,imdbID,Title,Year,WatchedDate,Rating,Rewatch,Tags,Review\n"
            '10494,,Perfect Blue,1997,2023-06-01,4.5,,"satoshi kon",Nice\n'
        )
        importer(BytesIO(content.encode()), self.user, "new")

        movie = Movie.objects.get(user=self.user, item__media_id="10494")
        self.assertEqual(movie.end_date, datetime(2023, 6, 1, tzinfo=UTC))
        self.assertEqual(movie.notes, "Nice")
        self.assertEqual(
            ItemTag.objects.filter(item=movie.item, tag__name="satoshi kon").count(),
            1,
        )
        mock_search.assert_not_called()

    def test_watchlist_mode_is_refused(self, *_mocks):
        with self.assertRaisesMessage(
            MediaImportError,
            "supports only the 'new' and 'overwrite' modes",
        ):
            importer(_zip_bytes(_full_export()), self.user, "watchlist")


class LetterboxdExportParsingTests(TestCase):
    """Archive reading: safety limits, exclusions and row-level damage."""

    def test_deleted_and_orphaned_folders_are_excluded(self):
        export = LetterboxdExport(_zip_bytes(_full_export()))

        names = {
            row["name"]
            for section in ("diary", "watched", "ratings", "reviews", "watchlist")
            for row in export.rows[section]
        }
        self.assertNotIn("Deleted Film", names)
        self.assertTrue(any("Excluded" in warning for warning in export.warnings))
        self.assertEqual(len(export.lists), 1)

    def test_wrapper_folder_is_accepted(self):
        export = LetterboxdExport(
            _zip_bytes(
                {
                    "letterboxd-someone/diary.csv": DIARY_HEADER
                    + "2023-06-02,Perfect Blue,1997,https://boxd.it/aaa,4.5,,,2023-06-01\n",
                },
            ),
        )

        self.assertEqual(len(export.rows["diary"]), 1)

    def test_unsafe_member_paths_are_skipped(self):
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("../diary.csv", DIARY_HEADER + "2023-06-02,Evil,1997,x,4,,,2023-06-01\n")
            archive.writestr(
                "diary.csv",
                DIARY_HEADER + "2023-06-02,Perfect Blue,1997,x,4,,,2023-06-01\n",
            )
        buffer.seek(0)

        export = LetterboxdExport(buffer)

        self.assertEqual([row["name"] for row in export.rows["diary"]], ["Perfect Blue"])
        self.assertTrue(any("unsafe path" in warning for warning in export.warnings))

    def test_oversized_archive_is_rejected(self):
        payload = _zip_bytes(
            {
                "diary.csv": DIARY_HEADER
                + "2023-06-02,Perfect Blue,1997,https://boxd.it/aaa,4.5,,,2023-06-01\n",
            },
        )
        with patch(
            "integrations.imports.letterboxd.MAX_UNCOMPRESSED_BYTES",
            10,
        ):
            with self.assertRaisesMessage(MediaImportError, "too large"):
                LetterboxdExport(payload)

    def test_garbage_upload_is_rejected(self):
        with self.assertRaisesMessage(MediaImportError, "not a valid Letterboxd export"):
            LetterboxdExport(BytesIO(b"\x00\x01\xff binary garbage"))

    def test_archive_without_known_sections_is_rejected(self):
        with self.assertRaisesMessage(MediaImportError, "No Letterboxd data was found"):
            LetterboxdExport(_zip_bytes({"profile.csv": "Username\nsomeone\n"}))

    def test_damaged_rows_are_counted_not_fatal(self):
        export = LetterboxdExport(
            _zip_bytes(
                {
                    "diary.csv": DIARY_HEADER
                    + "2023-06-02,,1997,https://boxd.it/x,4,,,2023-06-01\n"
                    + "2023-06-02,Perfect Blue,1997,https://boxd.it/x,7,,,not-a-date\n"
                    + "2023-06-02,Perfect Blue,1997,https://boxd.it/x,4,,,2023-06-01,extra\n",
                },
            ),
        )

        # Only the bad-rating row survives, unrated and undated.
        self.assertEqual(len(export.rows["diary"]), 1)
        self.assertIsNone(export.rows["diary"][0]["rating"])
        self.assertIsNone(export.rows["diary"][0]["watched_date"])
        joined = " ".join(export.warnings)
        self.assertIn("Skipped 2 row(s)", joined)  # titleless + ragged rows
        self.assertIn("not a half-star", joined)
        self.assertIn("could not be read", joined)

    def test_list_preamble_is_parsed(self):
        export = LetterboxdExport(_zip_bytes(_full_export()))

        [custom_list] = export.lists
        self.assertEqual(custom_list["name"], "Favourites")
        self.assertEqual(custom_list["description"], "My favourite films")
        self.assertEqual(custom_list["tags"], ["animated", "satoshi"])
        self.assertEqual(
            [item["name"] for item in custom_list["items"]],
            ["List Film One", "List Film Two"],
        )
        self.assertEqual(export.list_item_notes, 1)


class LetterboxdUploadViewTests(TestCase):
    """The upload view stages files and queues the import task."""

    def setUp(self):
        """Create and sign in a user."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",
        )
        self.client.force_login(self.user)
        self.url = reverse("import_letterboxd")

    @patch("integrations.views.tasks.import_letterboxd.delay")
    def test_zip_upload_is_queued_as_is(self, mock_delay):
        payload = _zip_bytes({"diary.csv": DIARY_HEADER}).getvalue()

        self.client.post(
            self.url,
            {
                "mode": "new",
                "letterboxd_export": SimpleUploadedFile(
                    "export.zip",
                    payload,
                    "application/zip",
                ),
            },
        )

        mock_delay.assert_called_once()
        queued = mock_delay.call_args.kwargs["file"]
        self.addCleanup(discard_staged_upload, queued)
        self.assertTrue(queued.endswith(".zip"))

    @patch("integrations.views.tasks.import_letterboxd.delay")
    def test_loose_csv_files_are_zipped(self, mock_delay):
        uploads = [
            SimpleUploadedFile("diary.csv", DIARY_HEADER.encode(), "text/csv"),
            SimpleUploadedFile("ratings.csv", RATINGS_HEADER.encode(), "text/csv"),
        ]

        self.client.post(self.url, {"mode": "new", "letterboxd_export": uploads})

        queued = mock_delay.call_args.kwargs["file"]
        self.addCleanup(discard_staged_upload, queued)
        with zipfile.ZipFile(queued) as archive:
            self.assertEqual(sorted(archive.namelist()), ["diary.csv", "ratings.csv"])

    @patch("integrations.views.tasks.import_letterboxd.delay")
    def test_selective_modes_are_refused_before_queueing(self, mock_delay):
        payload = _zip_bytes({"diary.csv": DIARY_HEADER}).getvalue()

        for mode in ("watchlist", "update_collection"):
            self.client.post(
                self.url,
                {
                    "mode": mode,
                    "letterboxd_export": SimpleUploadedFile(
                        "export.zip",
                        payload,
                        "application/zip",
                    ),
                },
            )
            mock_delay.assert_not_called()

    @patch("integrations.views.tasks.import_letterboxd.delay")
    def test_missing_file_is_rejected(self, mock_delay):
        self.client.post(self.url, {"mode": "new"})

        mock_delay.assert_not_called()

    def test_provider_import_tab_renders_the_upload(self):
        url = reverse("provider_detail", kwargs={"slug": "letterboxd"}) + "?tab=import"

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "letterboxd_export")
