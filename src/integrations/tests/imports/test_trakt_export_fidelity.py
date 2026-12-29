"""Keep every watch, preview, and per-record results for Trakt export imports."""

import base64
from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from app.models import (
    Episode,
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    Sources,
    Status,
)
from integrations.imports import media_types
from integrations.imports.helpers import MediaImportError
from integrations.imports.trakt_export import (
    TraktExportImporter,
    importer,
    stored_plays,
)
from integrations.imports.trakt_export_preview import preview
from integrations.imports.trakt_export_report import ImportReport
from integrations.tasks._import_helpers import format_import_message
from integrations.tests.imports.test_trakt_export import (
    _metadata_side_effect,
    _movie,
    _show,
    _zip_bytes,
)
from lists.models import CustomList


def _watch(event_id, media, watched_at, **body):
    return {"id": event_id, "type": media, "watched_at": watched_at, **body}


def _archive():
    """Two close movie watches, two close episode watches and an unmatched one."""
    movie = _movie()
    episode = {"season": 1, "number": 2, "ids": {"tmdb": 9}}
    return _zip_bytes(
        {
            "watched-history-1.json": [
                _watch(1, "movie", "2024-01-01T20:00:00.000Z", movie=movie),
                _watch(2, "movie", "2024-01-01T20:30:00.000Z", movie=movie),
                _watch(3, "episode", "2024-02-01T20:00:00.000Z", show=_show(), episode=episode),
                _watch(4, "episode", "2024-02-01T20:30:00.000Z", show=_show(), episode=episode),
                _watch(5, "movie", "2024-03-01T20:00:00.000Z", movie={"title": "Lost Film", "ids": {}}),
            ],
        },
    )


@patch(
    "integrations.imports.trakt.TraktImporter._search_tmdb_id_by_title",
    return_value=None,
)
@patch(
    "integrations.imports.trakt.TraktImporter._get_metadata",
    side_effect=_metadata_side_effect,
)
class TraktExportFidelityTests(TestCase):
    """The opt-in options of a Trakt export import."""

    def setUp(self):
        """Create the importing user."""
        self.user = get_user_model().objects.create_user(
            username="test", password="12345",
        )

    def _counts(self):
        return (
            Movie.objects.filter(user=self.user).count(),
            Episode.objects.filter(related_season__user=self.user).count(),
        )

    def test_default_still_combines_nearby_watches(self, *_mocks):
        """Without the option, behaviour is unchanged."""
        importer(_archive(), self.user, "new")

        movies, episodes = self._counts()
        self.assertEqual(movies, 1)
        self.assertEqual(episodes, 1)

    def test_only_the_default_fills_in_watches(self, *_mocks):
        """A finished show fans out to earlier episodes only without the option."""
        with patch("app.models.TV._completed") as completed:
            importer(_archive(), self.user, "new", keep_plays=True)
            completed.assert_not_called()
            importer(_archive(), self.user, "overwrite")
            completed.assert_called()

    def test_media_type_choice_reaches_preview_and_report(self, *_mocks):
        """A type left out is neither previewed as new nor reported as imported."""
        with media_types.scope("trakt_export", ["movie"]):
            text = preview(_archive(), self.user, "new", keep_plays=True)
            report = format_import_message(
                *importer(_archive(), self.user, "new", keep_plays=True),
            )

        self.assertIn("5 in the file, 2 would be added", text)
        self.assertIn("2 of a media type you left out", text)
        self.assertIn("Skipped, media type not chosen (2)", report)
        self.assertEqual(self._counts()[1], 0)

    def test_keep_plays_stores_each_watch_once(self, *_mocks):
        """Every source watch is kept, none invented, and reruns add nothing."""
        importer(_archive(), self.user, "new", keep_plays=True)
        self.assertEqual(self._counts(), (2, 2))

        counts, _ = importer(_archive(), self.user, "new", keep_plays=True)

        self.assertEqual(self._counts(), (2, 2))
        self.assertIn("already in your library (4)", counts["summary"])

    def test_overwrite_with_keep_plays_rebuilds_the_same(self, *_mocks):
        """Overwrite deletes before it rebuilds, so nothing counts as stored."""
        importer(_archive(), self.user, "new", keep_plays=True)

        importer(_archive(), self.user, "overwrite", keep_plays=True)

        self.assertEqual(self._counts(), (2, 2))

    def test_result_names_each_record_left_out(self, *_mocks):
        """The result accounts for every record in the file."""
        counts, warnings = importer(_archive(), self.user, "new")

        message = format_import_message(counts, warnings)
        self.assertIn(
            "Watch history: 5 in the file, 2 imported, 2 skipped, 1 unresolved.",
            message,
        )
        self.assertIn("Unresolved, no TMDB match (1): Lost Film", message)
        self.assertIn("Skipped, combined with a nearby watch (2)", message)

    def test_preview_writes_nothing(self, metadata, *_mocks):
        """A preview needs no TMDB and changes no row."""
        CustomList.objects.create(owner=self.user, name="Old", source="trakt", source_id="7")
        before = (Item.objects.count(), self._counts(), CustomList.objects.count())

        text = preview(_archive(), self.user, "new")

        self.assertEqual(
            (Item.objects.count(), self._counts(), CustomList.objects.count()), before,
        )
        metadata.assert_not_called()
        self.assertIn("Watch history: 5 in the file, 2 would be added.", text)
        self.assertIn("2 repeat watches would be combined", text)
        self.assertIn("Old would be deleted (0 items).", text)

    def test_preview_of_overwrite_names_titles_to_be_rebuilt(self, *_mocks):
        """Overwrite says which tracked titles go and how many watches with them."""
        importer(_archive(), self.user, "new")

        text = preview(_archive(), self.user, "overwrite", keep_plays=True)

        self.assertIn("Overwrite: 2 titles would be deleted and rebuilt", text)
        self.assertIn("including 2 stored watches", text)
        self.assertIn("4 would be added", text)

    def test_failed_save_names_the_section_and_keeps_old_rows(self, *_mocks):
        """A failure while saving an overwrite deletes nothing."""
        importer(_archive(), self.user, "new")
        before = self._counts()

        with (
            patch(
                "integrations.imports.helpers.bulk_create_media",
                side_effect=ValueError("boom"),
            ),
            self.assertRaises(MediaImportError) as raised,
        ):
            importer(_archive(), self.user, "overwrite")

        self.assertEqual(self._counts(), before)
        self.assertIn("Nothing was saved", str(raised.exception))

    def test_failed_list_import_says_watches_were_saved(self, *_mocks):
        """Lists run last; their failure does not undo the watches."""
        with (
            patch(
                "lists.imports.trakt.import_trakt_lists_from_export",
                side_effect=ValueError("boom"),
            ),
            self.assertRaisesMessage(MediaImportError, "were saved, but your lists"),
        ):
            importer(_archive(), self.user, "new")

        self.assertEqual(self._counts()[0], 1)
        self.assertEqual(
            Item.objects.filter(source=Sources.TMDB.value, media_type="movie").count(), 1,
        )

    def test_export_keeps_no_state_between_runs(self, *_mocks):
        """The default importer has the option off."""
        self.assertFalse(TraktExportImporter.keep_plays)


class TraktExportOptionRoutingTests(TestCase):
    """The choices reach the task from the web form, the app and the API."""

    def setUp(self):
        """Sign in with a session, which every route accepts."""
        self.user = get_user_model().objects.create_user(
            username="test", password="12345",
        )
        self.client.force_login(self.user)

    def _queued(self, send):
        with patch("integrations.tasks.import_trakt_export.delay") as queued:
            queued.return_value.id = "task-1"
            send()
        return queued.call_args.kwargs

    def test_web_form(self):
        """The provider page form passes the two choices on."""
        kwargs = self._queued(
            lambda: self.client.post(
                reverse("import_trakt_export_file"),
                {
                    "mode": "new",
                    "keep_plays": "1",
                    "preview": "",
                    "trakt_export": SimpleUploadedFile("export.zip", _archive().read()),
                },
            ),
        )

        self.assertIs(kwargs["keep_plays"], True)
        self.assertNotIn("preview", kwargs)

    def test_app_import_card(self):
        """The native app posts the card's values as JSON."""
        kwargs = self._queued(
            lambda: self.client.post(
                "/api/v1/providers/trakt/file-import/",
                {
                    "files": [
                        {
                            "field": "trakt_export",
                            "name": "export.zip",
                            "contentBase64": base64.b64encode(_archive().read()).decode(),
                        },
                    ],
                    "values": {"mode": "new", "preview": "1", "keep_plays": ""},
                },
                content_type="application/json",
            ),
        )

        self.assertIs(kwargs["preview"], True)
        self.assertNotIn("keep_plays", kwargs)

    def test_import_api(self):
        """The import endpoint takes the same names."""
        kwargs = self._queued(
            lambda: self.client.post(
                "/api/v1/imports/trakt-export/",
                {
                    "keep_plays": "1",
                    "preview": "1",
                    "file": SimpleUploadedFile("export.zip", _archive().read()),
                },
            ),
        )

        self.assertTrue(kwargs["keep_plays"] and kwargs["preview"])


class TraktExportReviewCaseTests(TestCase):
    """Stored plays, preview runtimes and interrupted imports."""

    def setUp(self):
        """Create the importing user and a stored movie item."""
        self.user = get_user_model().objects.create_user(
            username="test", password="12345",
        )
        self.item = Item.objects.create(
            media_id=str(_movie()["ids"]["tmdb"]),
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Stored",
            image="",
            runtime_minutes=90,
        )

    def test_two_stored_plays_at_one_time_both_count(self):
        """Identical MoviePlay rows are two watches; the row's mirror is not a third."""
        watched_at = datetime(2024, 1, 1, 20, tzinfo=UTC)
        movie = Movie(item=self.item, user=self.user, status=Status.COMPLETED.value)
        movie.end_date = watched_at
        Movie.objects.bulk_create([movie])
        movie = Movie.objects.get(user=self.user)
        MoviePlay.objects.bulk_create(
            [MoviePlay(movie=movie, end_date=watched_at) for _ in range(2)],
        )

        plays = stored_plays(self.user, replacing=False)

        self.assertEqual(plays[self.item.media_id, watched_at], 2)

    def test_preview_uses_a_stored_runtime(self):
        """Watches two hours apart of a 90 minute film are not combined."""
        archive = _zip_bytes(
            {
                "watched-history-1.json": [
                    _watch(1, "movie", "2024-01-01T18:00:00.000Z", movie=_movie()),
                    _watch(2, "movie", "2024-01-01T20:00:00.000Z", movie=_movie()),
                ],
            },
        )

        text = preview(archive, self.user, "overwrite")

        self.assertIn("2 in the file, 2 would be added", text)
        self.assertNotIn("assumed", text)

    def test_report_does_not_count_unreached_records_as_imported(self):
        """A time limit leaves the current and later records out of the total."""
        report = ImportReport()
        report.stage = "history"
        entries = [_watch(n, "movie", "", movie=_movie()) for n in range(3)]
        report.add_records(3)
        report.begin(entries[0])
        report.begin(entries[1])
        report.note("unresolved", "ran out of time")

        self.assertIn(
            "3 in the file, 1 imported, 0 skipped, 1 unresolved, 1 not reached.",
            report.render(),
        )


@patch(
    "integrations.imports.trakt.TraktImporter._get_metadata",
    side_effect=_metadata_side_effect,
)
class TraktExportRatingRollbackTests(TestCase):
    """A rating on a stored episode waits for the final save."""

    def test_failed_save_leaves_the_stored_rating_alone(self, _metadata):
        """The failure message promises no rating was saved."""
        user = get_user_model().objects.create_user(username="test", password="12345")
        episode = {"season": 1, "number": 2, "ids": {"tmdb": 9}}
        watched = _zip_bytes(
            {
                "watched-history-1.json": [
                    _watch(1, "episode", "2024-02-01T20:00:00.000Z", show=_show(), episode=episode),
                ],
            },
        )
        importer(watched, user, "new")
        rated = _zip_bytes(
            {
                "ratings-episodes.json": [
                    {"type": "episode", "rating": 8, "show": _show(), "episode": episode},
                ],
            },
        )

        with (
            patch(
                "integrations.imports.helpers.bulk_create_media",
                side_effect=RuntimeError("boom"),
            ),
            self.assertRaises(MediaImportError),
        ):
            importer(rated, user, "new")

        self.assertIsNone(Episode.objects.get(related_season__user=user).score)

        importer(rated, user, "new")

        self.assertEqual(Episode.objects.get(related_season__user=user).score, 8)
