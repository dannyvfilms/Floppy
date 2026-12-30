import json
from datetime import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django_celery_beat.models import PeriodicTask

from app.models import Anime, Item, Manga, MediaTypes, Movie, Sources, Status
from integrations import tasks
from integrations.imports import helpers, komga, mal, media_types, netflix, yamtrack
from integrations.imports.trakt_collection import importer as collection_importer
from integrations.models import ImportRun, KomgaAccount, NetflixPendingRow
from users import provider_forms

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


def _mal_responses(*kinds):
    responses = []
    for kind in kinds:
        response = MagicMock()
        response.json.return_value = json.loads((mock_path / f"import_mal_{kind}.json").read_text())
        responses.append(response)
    return responses


class MediaTypeChoiceTests(TestCase):
    """One import brings in only the media types picked for it (#1636)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="test", password="12345")

    def test_everything_or_nothing_picked_means_no_choice(self):
        self.assertIsNone(media_types.clean("mal", []))
        self.assertIsNone(media_types.clean("mal", ["manga", "anime"]))
        self.assertIsNone(media_types.clean("mal", ["movie"]))
        self.assertIsNone(media_types.clean("goodreads", ["book"]))
        self.assertEqual(media_types.clean("mal", ["manga", "movie"]), ["manga"])

    def test_seasons_and_episodes_follow_tv(self):
        with media_types.scope("simkl", ["movie"]):
            self.assertFalse(media_types.selected(MediaTypes.EPISODE.value))
            self.assertFalse(media_types.selected(MediaTypes.SEASON.value))
            self.assertTrue(media_types.selected(MediaTypes.MOVIE.value))
        self.assertTrue(media_types.selected(MediaTypes.EPISODE.value))

    @patch("requests.Session.get")
    def test_mal_anime_only(self, mock_request):
        mock_request.side_effect = _mal_responses("anime", "manga")

        with media_types.scope("mal", ["anime"]):
            mal.importer("bloodthirstiness", self.user, "new")

        self.assertTrue(Anime.objects.filter(user=self.user).exists())
        self.assertFalse(Manga.objects.filter(user=self.user).exists())

    @patch("requests.Session.get")
    def test_overwrite_leaves_a_type_that_was_not_picked(self, mock_request):
        manga = json.loads((mock_path / "import_mal_manga.json").read_text())
        item = Item.objects.create(
            media_id=str(manga["data"][0]["node"]["id"]), source=Sources.MAL.value,
            media_type=MediaTypes.MANGA.value, title="Mine",
        )
        Manga.objects.create(user=self.user, item=item, status=Status.DROPPED.value, progress=1)
        mock_request.side_effect = _mal_responses("anime", "manga")

        with media_types.scope("mal", ["anime"]):
            mal.importer("bloodthirstiness", self.user, "overwrite")

        row = Manga.objects.get(user=self.user, item=item)
        self.assertEqual((row.status, row.progress), (Status.DROPPED.value, 1))

    @patch("integrations.tasks.import_kitsu.delay")
    def test_view_passes_a_partial_choice_to_the_task(self, delay):
        self.client.force_login(self.user)
        data = {"user": "1", "mode": "new", "frequency": "once", "media_types": ["manga"]}
        self.client.post(reverse("import_kitsu"), data)
        self.assertEqual(delay.call_args.kwargs["media_types"], ["manga"])

        self.client.post(reverse("import_kitsu"), {**data, "media_types": ["anime", "manga"]})
        self.assertNotIn("media_types", delay.call_args.kwargs)

    def test_schedule_keeps_the_choice(self):
        self.client.force_login(self.user)
        self.client.post(reverse("import_kitsu"), {
            "user": "1", "mode": "new", "frequency": "daily", "time": time(9).strftime("%H:%M"),
            "media_types": ["anime"],
        })
        task = PeriodicTask.objects.get(task="Import from Kitsu")
        self.assertEqual(json.loads(task.kwargs)["media_types"], ["anime"])

    @patch("integrations.tasks.import_anilist.delay")
    def test_app_import_passes_the_choice(self, delay):
        self.client.force_login(self.user)
        response = self.client.post(
            "/api/v1/providers/anilist/import/",
            {"user": "me", "media_types": ["manga"]}, content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(delay.call_args.kwargs["media_types"], ["manga"])

    def test_yamtrack_leaves_out_types_not_picked(self):
        columns = (
            "media_id,source,media_type,title,image,season_number,episode_number,"
            "score,progress,status,start_date,end_date,notes,progressed_at"
        )
        rows = (
            f"{columns}\n"
            "1,manual,movie,A film,,,,,1,Completed,,,,\n"
            "2,manual,anime,A show,,,,,1,Completed,,,,\n"
        )
        with media_types.scope("yamtrack", ["anime"]):
            yamtrack.importer(SimpleUploadedFile("backup.csv", rows.encode()), self.user, "new")

        self.assertTrue(Anime.objects.filter(user=self.user).exists())
        self.assertFalse(Movie.objects.filter(user=self.user).exists())

    def test_provider_pages_offer_the_control_only_where_it_applies(self):
        self.client.force_login(self.user)
        for slug, expected in (("kitsu", True), ("anilist", True), ("steam", False)):
            page = self.client.get(reverse("provider_detail", args=[slug]) + "?tab=import")
            self.assertEqual('"name": "media_types"' in page.content.decode(), expected, slug)

    def test_netflix_neither_records_nor_queues_a_type_not_picked(self):
        csv = b"Title,Date\nA Film That Does Not Exist: Season 1: Episode 2,not a date\n"
        with media_types.scope("netflix", ["movie"]):
            netflix.NetflixImporter(SimpleUploadedFile("n.csv", csv), self.user, "new").import_data()

        self.assertFalse(NetflixPendingRow.objects.filter(user=self.user).exists())

    @patch("app.providers.services.get_media_metadata")
    def test_trakt_collection_csv_leaves_out_a_type_not_picked(self, metadata):
        csv = b"type,title,tmdb_id\nmovie,A Film,1\n"
        with media_types.scope("trakt_collection", ["tv"]):
            collection_importer(SimpleUploadedFile("c.csv", csv), self.user, "new")

        metadata.assert_not_called()

    def test_komga_leaves_out_comics(self):
        KomgaAccount.objects.create(user=self.user, base_url="https://komga.local/", api_key=helpers.encrypt("k"))
        book = {
            "id": "1", "media": {"mediaType": "application/vnd.comicbook+zip", "pagesCount": 3},
            "metadata": {"title": "One"}, "readProgress": {"page": 1},
        }
        with media_types.scope("komga", ["book"]), patch.object(
            komga.KomgaImporter, "import_entry",
        ) as write:
            importer_ = komga.KomgaImporter(self.user)
            importer_._import_book(book, {}, {})

        write.assert_not_called()

    def test_a_connected_sync_keeps_its_saved_choice(self):
        KomgaAccount.objects.create(user=self.user, base_url="https://komga.local/", api_key=helpers.encrypt("k"))
        self.client.force_login(self.user)
        with patch("integrations.tasks.import_komga.delay"):
            self.client.post(reverse("import_komga"), {"media_types": ["book"]})
        self.user.refresh_from_db()
        self.assertEqual(self.user.import_media_types, {"komga": ["book"]})

        seen = []

        def fake_sync(identifier, user, mode):
            seen.append(media_types.selected(MediaTypes.COMIC_ISSUE.value))
            return {}, ""

        fake_sync.__module__ = "integrations.imports.komga"
        tasks.import_media(fake_sync, None, self.user.id, "new")
        self.assertEqual(seen, [False])

        with patch("integrations.tasks.import_komga.delay"):
            self.client.post(
                reverse("import_komga"), {"media_types": ["manga", "comic", "book"]}
            )
        self.user.refresh_from_db()
        self.assertEqual(self.user.import_media_types, {})

    def test_app_sync_now_saves_the_choice(self):
        KomgaAccount.objects.create(user=self.user, base_url="https://komga.local/", api_key=helpers.encrypt("k"))
        self.client.force_login(self.user)
        with patch("integrations.tasks.import_komga.delay"):
            response = self.client.post(
                "/api/v1/providers/komga/sync/", {"media_types": ["comic"]}, content_type="application/json",
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.import_media_types, {"komga": ["comic"]})

    def test_backup_watch_receipts_follow_the_choice(self):
        importer_ = yamtrack.YamtrackImporter(
            SimpleUploadedFile("b.csv", b"row_type\n"), self.user, "new",
        )
        row = {"row_type": "manual_play", "manual_play_data": '{"model": "movieplay"}'}
        with media_types.scope("yamtrack", ["book"]), patch(
            "integrations.playback_portable.restore_manual",
        ) as restore:
            importer_._process_row(row)

        restore.assert_not_called()

    def test_choosing_all_clears_an_old_schedule_choice(self):
        request = RequestFactory().post("/")
        request.user = self.user
        with patch("integrations.imports.helpers.messages"):
            for extra in ({"media_types": ["tv"]}, {}):
                helpers.create_import_schedule(
                    "name", request, "new", "Daily", "01:00", "Trakt",
                    extra_kwargs=extra, replace_existing=True,
                )

        self.assertNotIn("media_types", json.loads(PeriodicTask.objects.get().kwargs))

    def test_an_interrupted_trakt_import_keeps_its_choice(self):
        def fake(identifier, user, mode, **kwargs):
            return {}, ""

        fake.__module__ = "integrations.imports.trakt"
        with patch("integrations.imports.trakt.importer", fake):
            for chosen in (None, ["tv"]):
                tasks.import_media(fake, None, self.user.id, "new", media_types=chosen)

        keys = {run.prepared_state["request_key"] for run in ImportRun.objects.all()}
        self.assertEqual(len(keys), 2)

    def test_an_uploaded_file_ignores_the_saved_server_choice(self):
        self.user.import_media_types = {"jellyfin_playback_reporting": ["movie"]}
        self.user.save()
        seen = []

        def fake(identifier, user, mode):
            seen.append(media_types.selected(MediaTypes.TV.value))
            return {}, ""

        fake.__module__ = "integrations.imports.jellyfin_playback_reporting"
        with patch("integrations.imports.jellyfin_playback_reporting.importer", fake):
            tasks.import_media(fake, None, self.user.id, "new")

        self.assertEqual(seen, [True])

    def test_app_forms_keep_the_media_type_field(self):
        request = RequestFactory().get("/")
        request.user = self.user
        account = MagicMock(tautulli_user_id="1")
        forms = provider_forms.tautulli_forms(request, "import", account)

        for form in forms.values():
            self.assertIn("media_types", [field["name"] for field in form["fields"]])

    def test_comic_issues_follow_comics(self):
        offered = media_types.SOURCE_MEDIA_TYPES["yamtrack"]

        self.assertNotIn(MediaTypes.COMIC_ISSUE.value, offered)
