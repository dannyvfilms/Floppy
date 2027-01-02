from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from app.models import Book, Comic, Item, Manga, MediaTypes, Sources, Status
from app.statistics_cache import get_statistics_data
from app.statistics_day_builder import build_stats_for_day
from app.statistics_scope import scope_statistics_data


class ReadingPageDatingTests(TestCase):
    """Pages are credited to the day the progress was saved."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="reader", password="password123"
        )
        self.now = timezone.make_aware(
            datetime.combine(timezone.localdate(), datetime.min.time())
        ) + timedelta(hours=12)

    def tearDown(self):
        cache.clear()

    def _at(self, days_ago):
        return self.now - timedelta(days=days_ago)

    def _row(self, model=Book, media_type=MediaTypes.BOOK.value, saved=3, **fields):
        item = Item.objects.create(
            media_id=f"{media_type}-{saved}-{len(fields)}",
            source=Sources.MANUAL.value,
            media_type=media_type,
            title="Title",
            number_of_pages=400,
        )
        row = model(
            user=self.user,
            item=item,
            status=fields.pop("status", Status.IN_PROGRESS.value),
            **fields,
        )
        row._history_date = self._at(saved)
        row.save()
        return row

    def _save(self, row, days_ago, **fields):
        for name, value in fields.items():
            setattr(row, name, value)
        row._history_date = self._at(days_ago)
        row.save()

    def _pages(self, days_ago, kind="book"):
        day = timezone.localdate(self._at(days_ago))
        stats = build_stats_for_day(self.user.id, day)
        return stats["daily_reading_units"].get(kind, 0)

    def test_each_logged_day_gets_its_own_pages(self):
        book = self._row(progress=0, start_date=self._at(3))
        for days_ago, page in ((2, 20), (1, 90), (0, 100)):
            self._save(book, days_ago, progress=page)

        self.assertEqual([self._pages(d) for d in (3, 2, 1, 0)], [0, 20, 70, 10])

    def test_range_totals_match_day_builds(self):
        book = self._row(progress=0)
        self._save(book, 2, progress=30)
        self._save(book, 0, progress=75)

        data = get_statistics_data(self.user, self._at(5), self.now)

        self.assertEqual(data["book_consumption"]["units"]["total"], 75)
        self.assertEqual(self._pages(2), 30)

    def test_unlogged_progress_keeps_the_dates_it_had(self):
        book = self._row(progress=200, start_date=self._at(6))
        self._save(book, 1, progress=250)

        self.assertEqual(self._pages(6), 200)
        self.assertEqual(self._pages(1), 50)

    def test_imported_book_with_no_updates_is_spread_over_its_dates(self):
        self._row(
            progress=400,
            saved=0,
            status=Status.COMPLETED.value,
            start_date=self._at(12),
            end_date=self._at(10),
        )

        self.assertEqual([self._pages(d) for d in (12, 11, 10)], [400 / 3] * 3)

    def test_a_corrected_page_number_takes_back_the_earlier_day(self):
        book = self._row(progress=0)
        self._save(book, 2, progress=350)
        self.assertEqual(self._pages(2), 350)
        self._save(book, 0, progress=90)

        self.assertEqual(self._pages(2), 90)
        self.assertEqual(self._pages(0), 0)

    def test_marking_completed_does_not_invent_a_reading_day(self):
        book = self._row(progress=0, start_date=self._at(8))
        self._save(
            book, 0, progress=400, status=Status.COMPLETED.value,
            end_date=self._at(8),
        )

        self.assertEqual(self._pages(8), 400)
        self.assertEqual(self._pages(0), 0)

    def test_a_backdated_finish_dates_the_pages_and_the_streak(self):
        book = self._row(progress=0, saved=0)
        self._save(
            book, 0, progress=400, status=Status.COMPLETED.value,
            start_date=self._at(20), end_date=self._at(20), reading_time=60,
        )

        self.assertEqual(self._pages(20), 400)
        self.assertEqual(self._pages(0), 0)
        data = get_statistics_data(self.user, None, None)
        self.assertEqual(data["streaks"]["overall"]["current_streak"], 0)

    def test_comic_issues_and_manga_chapters_are_dated_too(self):
        comic = self._row(Comic, MediaTypes.COMIC.value, progress=0)
        manga = self._row(Manga, MediaTypes.MANGA.value, progress=0)
        self._save(comic, 1, progress=2)
        self._save(manga, 1, progress=5)

        self.assertEqual(self._pages(1, "comic"), 2)
        self.assertEqual(self._pages(1, "manga"), 5)

    def test_daily_reading_series_keeps_units_apart(self):
        book = self._row(progress=0)
        comic = self._row(Comic, MediaTypes.COMIC.value, progress=0)
        self._save(book, 1, progress=40)
        self._save(comic, 1, progress=3)

        data = get_statistics_data(self.user, self._at(3), self.now)
        chart = data["daily_hours_by_media_type"]
        day = chart["labels"].index(timezone.localdate(self._at(1)).isoformat())
        series = {row["media_type"]: row for row in chart["reading"]}

        self.assertEqual((series["book"]["unit"], series["book"]["data"][day]), ("page", 40))
        self.assertEqual((series["comic"]["unit"], series["comic"]["data"][day]), ("issue", 3))
        scoped = scope_statistics_data(data, "comic")
        self.assertEqual(
            [row["media_type"] for row in scoped["daily_hours_by_media_type"]["reading"]],
            ["comic"],
        )
