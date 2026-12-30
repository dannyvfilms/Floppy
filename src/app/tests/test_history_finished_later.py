from datetime import datetime

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from app import history_cache
from app.models import Item, MediaTypes, Movie, Sources, Status


class HistoryFinishedLaterTests(TestCase):
    """A title finished on a later day must leave its first day (#2718)."""

    def setUp(self):
        """Drop history days cached for a reused user id by earlier tests."""
        cache.clear()

    def test_completion_next_day_removes_the_in_progress_card(self):
        user = get_user_model().objects.create_user(username="viewer", password="pw")
        item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Film",
            image="https://example.com/poster.jpg",
            runtime_minutes=107,
        )
        tz = timezone.get_current_timezone()
        with self.captureOnCommitCallbacks(execute=True):
            movie = Movie.objects.create(
                user=user,
                item=item,
                status=Status.IN_PROGRESS.value,
                start_date=datetime(2026, 12, 26, 21, 56, tzinfo=tz),
            )
        first_day = history_cache.get_cached_history_day(user, "20261226")
        self.assertEqual([entry["status"] for entry in first_day["entries"]], ["In progress"])

        with self.captureOnCommitCallbacks(execute=True):
            movie.end_date = datetime(2026, 12, 27, 20, 0, tzinfo=tz)
            movie.status = Status.COMPLETED.value
            movie.progress = 1
            movie.save()

        first_day = history_cache.get_cached_history_day(user, "20261226")
        self.assertFalse(first_day and first_day["entries"])
