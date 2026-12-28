"""Undo must reach everything any importer adds, including future ones (#2627)."""

import ast
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    Item,
    Media,
    MediaTypes,
    Movie,
    MoviePlay,
    Sources,
    Status,
    Video,
    VideoPlay,
)
from app.models.video import DeletedYouTubePlay
from app.services.import_undo import PLAY_PARENTS, import_run_models, undo_import_run
from app.tasks_import_undo import undo_import_run_in_background
from integrations import import_progress
from integrations.import_scope import ImportRunQuerySet
from integrations.models import ImportRun

# Named like a play, but not something a user watched.
NOT_A_PLAY = {"app.deletedyoutubeplay"}


class ImportRunCoverageTests(TestCase):
    """Fail when a new model or importer could be left out of Undo."""

    def test_every_tracker_and_play_model_can_be_undone(self):
        """A new media type or play model needs an ``import_run`` field."""
        expected = {
            model._meta.label_lower
            for model in apps.get_app_config("app").get_models()
            if issubclass(model, Media)
            or model._meta.model_name == "episode"
            or model._meta.model_name.endswith("play")
        } - NOT_A_PLAY
        covered = {model._meta.label_lower for model in import_run_models()}

        self.assertEqual(expected - covered, set())

    def test_bulk_create_cannot_skip_the_run(self):
        """``bulk_create`` sends no signal, so the queryset has to stamp."""
        for model in import_run_models():
            if model._meta.app_label != "app":
                continue
            with self.subTest(model=model.__name__):
                self.assertIsInstance(model._default_manager.all(), ImportRunQuerySet)

    def test_every_play_model_names_its_tracker(self):
        """Undo needs the parent to bring it back in step."""
        plays = {
            model._meta.label_lower
            for model in import_run_models()
            if model._meta.model_name.endswith("play")
        }

        self.assertEqual(plays, set(PLAY_PARENTS))

    def test_importers_only_run_inside_an_import_run(self):
        """A task calling ``x.importer(...)`` itself would leave rows with no run."""
        offenders = []
        for path in Path(settings.BASE_DIR, "integrations").rglob("*.py"):
            if "tests" in path.parts:
                continue
            offenders += [
                f"{path.name}:{node.lineno}"
                for node in ast.walk(ast.parse(path.read_text()))
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "importer"
            ]

        self.assertEqual(offenders, [], "Run importers through import_media().")


class UndoImportRunTests(TestCase):
    """Undo what an importer wrote in the plainest way, with no run handling."""

    def setUp(self):
        """Create a user and a run."""
        self.user = get_user_model().objects.create_user(username="u", password="p")
        self.run = ImportRun.objects.create(user=self.user, source="newprovider")

    def item(self, media_id, media_type=MediaTypes.VIDEO.value):
        """Create an item."""
        return Item.objects.create(
            media_id=media_id,
            source=Sources.YOUTUBE.value,
            media_type=media_type,
            title=media_id,
        )

    def play(self, video, day, **fields):
        """Create a video play."""
        return VideoPlay.objects.create(
            video=video,
            external_id=f"youtube:{video.item.media_id}:{day}",
            end_date=timezone.now(),
            **fields,
        )

    def finish(self):
        """Close the run."""
        ImportRun.objects.filter(pk=self.run.pk).update(
            finished_at=timezone.now(), status=ImportRun.Status.COMPLETED,
        )
        self.run.refresh_from_db()

    def test_plain_writes_are_undone_and_can_be_imported_again(self):
        """``create`` and ``bulk_create`` are stamped without the importer's help."""
        with import_progress.tracking(None, self.run.pk):
            video = Video.objects.create(item=self.item("aaaaaaaaaaa"), user=self.user)
            self.play(video, 1)
            VideoPlay.objects.bulk_create(
                [VideoPlay(video=video, external_id="youtube:a:2", end_date=timezone.now())],
            )
        self.finish()

        result = undo_import_run(self.run, self.user)

        self.assertEqual((result["items"], result["plays"]), (1, 2))
        self.assertFalse(Video.objects.exists())
        self.assertFalse(VideoPlay.objects.exists())
        self.assertFalse(DeletedYouTubePlay.objects.exists())

    def test_keeps_what_the_run_did_not_add(self):
        """Other plays survive, and so does the tracker holding them."""
        older = Video.objects.create(item=self.item("bbbbbbbbbbb"), user=self.user)
        kept = self.play(older, 1)
        with import_progress.tracking(None, self.run.pk):
            self.play(older, 2)
            created = Video.objects.create(item=self.item("ccccccccccc"), user=self.user)
            self.play(created, 1)
        self.finish()
        watched_since = self.play(created, 2)

        undo_import_run(self.run, self.user)

        self.assertEqual(
            set(VideoPlay.objects.values_list("pk", flat=True)),
            {kept.pk, watched_since.pk},
        )
        self.assertEqual(set(Video.objects.values_list("pk", flat=True)), {older.pk, created.pk})

    def test_keeps_a_play_that_playback_also_reported(self):
        """The same video-day watched through Floppy is not the import's alone."""
        with import_progress.tracking(None, self.run.pk):
            video = Video.objects.create(item=self.item("ggggggggggg"), user=self.user)
            play = self.play(video, 1, from_takeout=True)
        VideoPlay.objects.filter(pk=play.pk).update(from_progress_report=True)
        self.finish()

        undo_import_run(self.run, self.user)

        self.assertTrue(VideoPlay.objects.filter(pk=play.pk).exists())
        self.assertTrue(Video.objects.filter(pk=video.pk).exists())

    def test_keeps_a_play_added_while_the_import_was_running(self):
        """A play from elsewhere keeps its video, whenever it arrived."""
        with import_progress.tracking(None, self.run.pk):
            video = Video.objects.create(item=self.item("hhhhhhhhhhh"), user=self.user)
            self.play(video, 1, from_takeout=True)
        during = self.play(video, 2, from_progress_report=True)
        self.finish()

        undo_import_run(self.run, self.user)

        self.assertEqual(list(VideoPlay.objects.values_list("pk", flat=True)), [during.pk])

    def test_keeps_a_movie_watch_that_was_there_before(self):
        """The play that preserves an older watch belongs to the movie, not the run."""
        movie = Movie.objects.create(
            item=self.item("movie", MediaTypes.MOVIE.value),
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=timezone.now() - timedelta(days=30),
        )
        first_watch = movie.end_date
        with import_progress.tracking(None, self.run.pk):
            movie.watch(timezone.now())
        self.finish()

        undo_import_run(self.run, self.user)

        self.assertEqual(list(MoviePlay.objects.values_list("end_date", flat=True)), [first_watch])
        movie.refresh_from_db()
        self.assertEqual(movie.end_date, first_watch)

    def test_view_reports_the_plays_it_removed(self):
        """The button no longer says there is nothing to remove."""
        video = Video.objects.create(item=self.item("ddddddddddd"), user=self.user)
        with import_progress.tracking(None, self.run.pk):
            self.play(video, 1)
        self.finish()
        self.client.login(username="u", password="p")

        response = self.client.post(
            reverse("rollback_import_run", args=[self.run.pk]), follow=True,
        )

        self.assertEqual(
            [str(message) for message in response.context["messages"]],
            ["Undo complete: removed 1 play(s)."],
        )

    def test_a_large_import_is_undone_in_the_background(self):
        """A whole watch history must not run inside the web request."""
        video = Video.objects.create(item=self.item("fffffffffff"), user=self.user)
        with import_progress.tracking(None, self.run.pk):
            self.play(video, 1)
        self.finish()
        self.client.login(username="u", password="p")

        with patch("users.views.BACKGROUND_ROWS", 0), patch(
            "users.views.undo_import_run_in_background.delay",
        ) as delay:
            self.client.post(reverse("rollback_import_run", args=[self.run.pk]))

        delay.assert_called_once_with(self.user.pk, self.run.pk)
        self.assertTrue(VideoPlay.objects.exists())

        undo_import_run_in_background(self.user.pk, self.run.pk)

        self.assertFalse(VideoPlay.objects.exists())

    def test_backfill_claims_older_takeout_imports(self):
        """Rows written during an old Takeout run can be undone after upgrading."""
        ImportRun.objects.filter(pk=self.run.pk).update(source="youtube_takeout")
        video = Video.objects.create(
            item=self.item("eeeeeeeeeee"), user=self.user, entry_source="youtube",
        )
        self.play(video, 1, from_takeout=True)
        self.finish()
        live = self.play(video, 2, from_takeout=True)
        migration = import_module("app.migrations.0271_backfill_takeout_import_run")
        executor = MigrationExecutor(connection)
        state = executor.loader.project_state(("app", "0271_backfill_takeout_import_run"))

        migration.backfill(state.apps, connection.schema_editor(collect_sql=True))

        video.refresh_from_db()
        self.assertEqual(video.import_run_id, self.run.pk)
        self.assertEqual(
            list(VideoPlay.objects.filter(import_run=None).values_list("pk", flat=True)),
            [live.pk],
        )
