"""Statistics text and CSV export (#2316)."""

import csv
import io
from datetime import date, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from app import statistics_cache, statistics_export
from app.models import Item, MediaTypes, Movie, Sources, Status


class StatisticsExportTests(TestCase):
    """The export reads the page's own snapshot, whatever it contains."""

    def setUp(self):
        """Create a user and log in, with no snapshot left over from another test."""
        cache.clear()  # rolled-back user ids are reused, and snapshots are keyed by them
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def _create_movie_play(self, media_id, title, played_on, runtime_minutes):
        played_at = timezone.make_aware(datetime.combine(played_on, datetime.min.time()))
        item = Item.objects.create(
            media_id=media_id, source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value, title=title,
            image=f"http://example.com/{media_id}.jpg", runtime_minutes=runtime_minutes,
        )
        return Movie.objects.create(
            user=self.user, item=item, status=Status.COMPLETED.value, progress=1,
            start_date=played_at, end_date=played_at,
        )

    def get(self, kind="text", **params):
        params = {key.replace("_", "-"): value for key, value in params.items()}
        return self.client.get(reverse("statistics_export"), {"format": kind, **params})

    def seed(self):
        self._create_movie_play(1, "Alpha", date(2025, 3, 1), 100)
        self._create_movie_play(2, "Beta", date(2026, 3, 1), 90)

    def rows(self, **params):
        response = self.get("csv", **params)
        self.assertEqual(response.status_code, 200)
        return list(csv.DictReader(io.StringIO(response.content.decode())))

    def test_single_year_text_has_every_section(self):
        self.seed()
        response = self.get(start_date="2026-01-01", end_date="2026-12-31")
        text = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("# Floppy Statistics export", text)
        end = min(date(2026, 12, 31), timezone.localdate())
        self.assertIn(f"2026-01-01 to {end}", text)  # a future end is clipped to today
        self.assertIn("Beta", text)
        self.assertNotIn("Alpha", text)
        self.assertNotIn("### 2025", text)  # one year: no yearly sections
        self.assertIn("keep the top 20 per media type", text)
        self.assertNotIn("http", text)  # artwork and links stay out

    def test_multi_year_adds_labelled_year_sections(self):
        self.seed()
        text = self.get(start_date="2025-06-01", end_date="2026-03-15").content.decode()
        self.assertIn("2025: 2025-06-01 to 2025-12-31 (partial year)", text)
        self.assertIn("2026: 2026-01-01 to 2026-03-15 (partial year)", text)
        rows = self.rows(start_date="2025-06-01", end_date="2026-03-15")
        self.assertEqual({row["scope"] for row in rows} - {"2025", "2026"}, {"Custom range"})
        self.assertTrue(all(r["partial_year"] == "true" for r in rows if r["scope"] in ("2025", "2026")))

    def test_per_year_can_be_left_out(self):
        self.seed()
        rows = self.rows(start_date="2025-01-01", end_date="2026-12-31", per_year="0")
        self.assertEqual({row["scope"] for row in rows}, {"Custom range"})

    def test_all_time_splits_by_each_year_with_activity(self):
        self.seed()
        text = self.get(start_date="all", end_date="all").content.decode()
        self.assertIn("All Time: 2025-03-01 to 2026-03-01", text)
        self.assertIn("2025: 2025-03-01 to 2025-12-31 (partial year)", text)
        self.assertIn("Alpha", text)
        self.assertIn("Beta", text)

    def test_csv_is_long_format_with_units_and_numbers(self):
        self.seed()
        rows = self.rows(start_date="2025-01-01", end_date="2025-12-31")
        self.assertEqual(
            list(rows[0]),
            ["scope", "start_date", "end_date", "partial_year", "building", "section",
             "media_type", "rank", "path", "unit", "value"],
        )
        minutes = [r for r in rows if r["path"] == "Minutes per media type > Movie"]
        self.assertEqual(minutes[0]["value"], "100.0")
        self.assertEqual(minutes[0]["unit"], "minutes")
        self.assertEqual(minutes[0]["media_type"], "movie")

    def test_media_filter_drops_other_types_and_all_totals(self):
        self.seed()
        movies = self.rows(start_date="2025-01-01", end_date="2025-12-31", media_type="movie")
        self.assertTrue(any(r["media_type"] == "movie" for r in movies))
        self.assertFalse(any(r["path"].startswith("Summary stats by type > All") for r in movies))
        tv_only = self.get(
            start_date="2025-01-01", end_date="2025-12-31", media_type="tv"
        ).content.decode()
        self.assertNotIn("Alpha", tv_only)
        self.assertIn("Media filter on", tv_only)

    def test_media_filter_scopes_chart_points_and_the_media_total(self):
        self.seed()
        rows = self.rows(start_date="2025-01-01", end_date="2025-12-31", media_type="movie")
        minutes = [r for r in rows if r["path"].startswith("Minutes per media type")]
        self.assertTrue(minutes)
        self.assertTrue(all(r["path"].endswith("Movie") for r in minutes))
        total = [r for r in rows if r["path"] == "Media count > total"]
        movie = [r for r in rows if r["path"] == "Media count > movie"]
        if total and movie:
            self.assertEqual(total[0]["value"], movie[0]["value"])

    def test_csv_carries_the_building_flag(self):
        self.seed()
        real = statistics_cache.get_statistics_data
        with patch.object(
            statistics_cache, "get_statistics_data",
            side_effect=lambda *a, **k: {**real(*a, **k), "statistics_building": True},
        ):
            rows = self.rows(start_date="2025-01-01", end_date="2025-12-31")
        self.assertTrue(rows)
        self.assertEqual({r["building"] for r in rows}, {"true"})

    def test_empty_range_still_explains_itself(self):
        text = self.get(start_date="2024-01-01", end_date="2024-12-31").content.decode()
        self.assertIn("# Floppy Statistics export", text)
        self.assertIn("2024-01-01 to 2024-12-31", text)
        csv_rows = self.rows(start_date="2024-01-01", end_date="2024-12-31")
        self.assertIsInstance(csv_rows, list)

    def test_download_names_the_file(self):
        response = self.get("csv", start_date="2025-01-01", end_date="2025-12-31", download="1", media_type="movie")
        self.assertEqual(
            response["Content-Disposition"],
            'attachment; filename="floppy-statistics_2025-01-01_2025-12-31_movie.csv"',
        )
        self.assertNotIn("Content-Disposition", self.get(start_date="2025-01-01", end_date="2025-12-31"))

    def test_a_new_statistic_is_exported_without_any_change_here(self):
        self.seed()
        real = statistics_cache.get_statistics_data

        def with_new_key(*args, **kwargs):
            data = dict(real(*args, **kwargs))
            data["brand_new_metric"] = {
                "widgets_per_day": 7.5,
                "calendar_weeks": [[{"date": "x"}]],  # presentation only
                "poster_url": "http://example.com/x.jpg",
            }
            return data

        with patch.object(statistics_cache, "get_statistics_data", with_new_key):
            text = self.get(start_date="2025-01-01", end_date="2025-12-31").content.decode()
            rows = self.rows(start_date="2025-01-01", end_date="2025-12-31")
        self.assertIn("Widgets per day: 7.5", text)
        self.assertNotIn("calendar", text.lower().replace("calendar-day", ""))
        self.assertNotIn("example.com", text)
        self.assertTrue(any(r["path"] == "Brand new metric > Widgets per day" and r["value"] == "7.5" for r in rows))

    def test_presentation_exclusions_are_documented(self):
        self.assertTrue(all(reason for reason in statistics_export.PRESENTATION_KEYS.values()))

    def test_requires_login_and_validates_input(self):
        self.assertEqual(Client().get(reverse("statistics_export")).status_code, 302)
        self.assertEqual(self.get("pdf").status_code, 400)
        self.assertEqual(self.get(start_date="nope", end_date="2025-01-01").status_code, 400)

    def test_other_users_data_is_never_included(self):
        self.seed()
        other = get_user_model().objects.create_user(username="other", password="x")
        client = Client()
        client.login(username="other", password="x")
        text = client.get(
            reverse("statistics_export"), {"start-date": "2025-01-01", "end-date": "2026-12-31"}
        ).content.decode()
        self.assertNotIn("Alpha", text)
        self.assertNotIn("test", text.split("Notes")[0].lower().replace("statistics export", ""))
        self.assertEqual(other.username, "other")
