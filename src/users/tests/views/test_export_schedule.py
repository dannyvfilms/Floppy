import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import translation
from django_celery_beat.models import CrontabSchedule, PeriodicTask

from users.settings_copy import settings_copy


class ExportScheduleTests(TestCase):
    """Tests for combined one-time export and recurring export schedule flow."""

    def setUp(self):
        """Create and login user for the tests."""
        self.credentials = {"username": "testuser", "password": "testpass123"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def test_export_once_returns_csv_without_schedule(self):
        """One-time export should return CSV response and not create a schedule."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {
                "frequency": "once",
                "media_types": ["tv", "movie"],
                "include_lists": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv")
        self.assertIn("attachment; filename=", response["Content-Disposition"])
        self.assertEqual(PeriodicTask.objects.count(), 0)

    @patch("users.views.exports.generate_rows", return_value=iter(()))
    def test_export_once_allows_lists_only(self, generate_rows):
        """No media types with Lists enabled exports a valid subset."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {"frequency": "once", "include_lists": "on"},
        )
        list(response.streaming_content)

        self.assertEqual(response.status_code, 200)
        generate_rows.assert_called_once_with(
            self.user,
            media_types=[],
            include_lists=True,
            include_collection=False,
        )
        self.assertEqual(PeriodicTask.objects.count(), 0)

    @patch("users.views.exports.generate_rows", return_value=iter(()))
    def test_export_once_allows_collection_only(self, generate_rows):
        """No media types with Collection enabled exports a valid subset."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {"frequency": "once", "include_collection": "on"},
        )
        list(response.streaming_content)

        self.assertEqual(response.status_code, 200)
        generate_rows.assert_called_once_with(
            self.user,
            media_types=[],
            include_lists=False,
            include_collection=True,
        )
        self.assertEqual(PeriodicTask.objects.count(), 0)

    @patch("users.views.exports.generate_rows", return_value=iter(()))
    def test_export_once_allows_media_only(self, generate_rows):
        """Selected media types remain valid when Lists and Collection are off."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {"frequency": "once", "media_types": ["movie"]},
        )
        list(response.streaming_content)

        self.assertEqual(response.status_code, 200)
        generate_rows.assert_called_once_with(
            self.user,
            media_types=["movie"],
            include_lists=False,
            include_collection=False,
        )
        self.assertEqual(PeriodicTask.objects.count(), 0)

    def test_export_rejects_empty_selection(self):
        """An export with no selected content is rejected without a schedule."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {"frequency": "once"},
        )

        self.assertRedirects(response, reverse("export_data"), fetch_redirect_response=False)
        self.assertEqual(PeriodicTask.objects.count(), 0)
        self.assertIn(
            "Select at least one media type, Custom Lists, or Collection to export.",
            [str(message) for message in get_messages(response.wsgi_request)],
        )

    @patch("users.views.exports.generate_rows", return_value=iter(()))
    def test_recurring_subset_export_persists_empty_media_types(self, generate_rows):
        """A recurring subset keeps the same no-media selection as its first export."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {
                "frequency": "daily",
                "time": "04:30",
                "include_collection": "on",
            },
        )
        list(response.streaming_content)

        self.assertEqual(response.status_code, 200)
        generate_rows.assert_called_once_with(
            self.user,
            media_types=[],
            include_lists=False,
            include_collection=True,
        )
        task = PeriodicTask.objects.get()
        self.assertEqual(json.loads(task.kwargs)["media_types"], [])
        self.assertTrue(json.loads(task.kwargs)["include_collection"])

    def test_export_page_distinguishes_all_and_subset_schedules(self):
        """Scheduled export details distinguish all-media and no-media subsets."""
        crontab = CrontabSchedule.objects.create(
            minute="0",
            hour="4",
            day_of_week="*",
            day_of_month="*",
            month_of_year="*",
            timezone="UTC",
        )
        PeriodicTask.objects.create(
            name="All media export",
            task="Scheduled backup export",
            crontab=crontab,
            kwargs=json.dumps(
                {
                    "user_id": self.user.id,
                    "media_types": None,
                    "include_lists": True,
                    "include_collection": True,
                },
            ),
            enabled=True,
        )
        PeriodicTask.objects.create(
            name="Collection-only export",
            task="Scheduled backup export",
            crontab=crontab,
            kwargs=json.dumps(
                {
                    "user_id": self.user.id,
                    "media_types": [],
                    "include_lists": False,
                    "include_collection": True,
                },
            ),
            enabled=True,
        )

        schedules = self.client.get("/api/v1/exports/schedules/").json()["results"]

        self.assertEqual(sorted(row["all_media_types"] for row in schedules), [False, True])
        self.assertEqual([row["media_types"] for row in schedules], [[], []])
        self.assertEqual([row["include_collection"] for row in schedules], [True, True])

    def test_recurring_export_creates_schedule_and_returns_csv(self):
        """Recurring export should create schedule and return immediate CSV."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {
                "frequency": "daily",
                "time": "04:30",
                "media_types": ["tv", "movie"],
                "include_lists": "on",
                "include_collection": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv")
        self.assertIn("attachment; filename=", response["Content-Disposition"])

        self.assertEqual(PeriodicTask.objects.count(), 1)
        task = PeriodicTask.objects.first()
        self.assertEqual(task.task, "Scheduled backup export")
        self.assertIn('"user_id"', task.kwargs)
        self.assertIn('"media_types": ["tv", "movie"]', task.kwargs)
        self.assertIn('"include_lists": true', task.kwargs)
        self.assertIn('"include_collection": true', task.kwargs)

    def test_invalid_frequency_redirects_without_schedule(self):
        """Invalid frequency should redirect and avoid schedule creation."""
        response = self.client.post(
            reverse("create_export_schedule"),
            {
                "frequency": "monthly",
                "time": "04:30",
                "media_types": ["movie"],
            },
        )

        self.assertRedirects(response, reverse("export_data"), fetch_redirect_response=False)
        self.assertEqual(PeriodicTask.objects.count(), 0)


class DatabaseSnapshotStatusTests(SimpleTestCase):
    @override_settings(USING_SQLITE_DATABASE=True)
    def test_counts_only_published_snapshot_files(self):
        from users.views import _db_snapshot_status

        with (
            tempfile.TemporaryDirectory() as temporary,
            override_settings(BACKUP_DIR=temporary),
        ):
            directory = Path(temporary) / "database"
            directory.mkdir()
            (directory / "good.sqlite3").touch()
            (directory / ".interrupted.sqlite3.tmp").touch()
            (directory / ".hidden.sqlite3").touch()
            (directory / "unrelated.txt").touch()
            (directory / "link.sqlite3").symlink_to(directory / "good.sqlite3")
            status = _db_snapshot_status()
        self.assertTrue(status["supported"])
        self.assertEqual(status["file_count"], 1)

    @override_settings(USING_SQLITE_DATABASE=False)
    def test_postgres_does_not_claim_automatic_database_backups(self):
        from users.views import _db_snapshot_status, backup_panel_props

        status = _db_snapshot_status()
        self.assertEqual(status, {"supported": False})
        backup = {
            "path": "/b/alice",
            "freshness": {
                "last_success_age_seconds": None,
                "last_failure_age_seconds": None,
                "failing": False,
            },
            "destination": {"writable": True, "free_bytes": 2048},
        }
        snapshot = backup_panel_props(backup, status)[-1]
        self.assertEqual(snapshot["rows"], [{"label": "Managed by Floppy", "value": "No"}])
        self.assertIn("PostgreSQL", snapshot["note"])
        self.assertEqual(snapshot["path"], "")


class BackupPanelPropsTests(SimpleTestCase):
    def _backup(self, freshness):
        return {
            "path": "/b/alice",
            "freshness": freshness,
            "destination": {"writable": True, "free_bytes": 2048},
        }

    def test_failure_newer_than_success_is_a_warning(self):
        from users.views import backup_panel_props

        fresh = {
            "last_success_age_seconds": 7200,
            "last_success_name": "a.csv",
            "last_failure_age_seconds": 60,
            "last_failure": "disk full",
            "failing": True,
        }
        sections = backup_panel_props(self._backup(fresh), {"supported": False})
        tones = [row.get("tone") for row in sections[0]["rows"]]
        self.assertIn("warning", tones)
        self.assertIn("PostgreSQL", sections[1]["note"])

    def test_no_history_says_so_and_disabled_snapshot_is_flagged(self):
        from users.views import backup_panel_props

        empty = {
            "last_success_age_seconds": None,
            "last_failure_age_seconds": None,
            "failing": False,
        }
        snapshot = {
            "supported": True,
            "enabled": False,
            "path": "/b/database",
            "freshness": empty,
            "destination": {"writable": True, "free_bytes": None},
        }
        sections = backup_panel_props(self._backup(empty), snapshot)
        self.assertEqual(sections[0]["rows"][0]["tone"], "warning")
        self.assertEqual(sections[1]["rows"][0]["value"], "Off")


class SettingsCopyTests(SimpleTestCase):
    """The shared settings screens keep the translations the old pages had."""

    def test_known_strings_are_translated_for_the_page(self):
        with translation.override("es"):
            copy = settings_copy()
        self.assertIn("Skip Planning", copy)
        self.assertNotEqual(copy["Skip Planning"], "Skip Planning")
