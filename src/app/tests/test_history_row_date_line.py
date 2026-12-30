from datetime import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.history_views import _history_row_date_line
from app.models import MediaTypes
from users.templatetags.user_tags import user_date_format, user_datetime_format


class HistoryRowDateLineTests(TestCase):
    """A History list row says when a play happened and for how long."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="rows",
            password="pw",
        )

    def _at(self, day, hour=0, minute=0):
        return timezone.make_aware(datetime(2026, 12, day, hour, minute))

    def _line(self, media_type, mode="activity", **entry):
        return _history_row_date_line(entry, media_type, mode, self.user)

    def test_day_entry_for_a_game_shows_when_it_was_played_and_how_long(self):
        ended = self._at(25, 19, 13)
        line = self._line(
            MediaTypes.GAME.value,
            played_at_local=self._at(25),
            start_date=self._at(25, 18, 14),
            end_date=ended,
            runtime_display="59min",
        )

        self.assertEqual(line, f"{user_datetime_format(ended, self.user)} · 59min")

    def test_game_spanning_days_shows_the_date_without_a_made_up_time(self):
        line = self._line(
            MediaTypes.GAME.value,
            played_at_local=self._at(25),
            start_date=self._at(24, 22),
            end_date=self._at(25, 1),
            runtime_display="1h 30min",
        )

        self.assertEqual(
            line,
            f"{user_date_format(self._at(25), self.user)} · 1h\u00a030min",
        )

    def test_movie_shows_time_and_runtime(self):
        played = self._at(25, 20, 5)
        line = self._line(
            MediaTypes.MOVIE.value,
            played_at_local=played,
            runtime_display="1h 40min",
        )

        self.assertEqual(line, f"{user_datetime_format(played, self.user)} · 1h\u00a040min")

    def test_video_and_release_rows_add_no_runtime(self):
        played = self._at(25, 20, 5)

        self.assertEqual(
            self._line(
                MediaTypes.VIDEO.value,
                played_at_local=played,
                runtime_display="10min",
            ),
            user_datetime_format(played, self.user),
        )
        self.assertEqual(
            self._line(
                MediaTypes.MOVIE.value,
                mode="release",
                played_at_local=played,
                runtime_display="10min",
            ),
            user_date_format(played, self.user),
        )
