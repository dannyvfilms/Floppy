from datetime import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.history_cache_day_builder import build_history_day
from app.history_entry_builders import _day_entry_played_at
from app.history_views import _history_row_date_line
from app.models import Game, Item, MediaTypes, Sources, Status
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

    def test_game_day_entry_is_ordered_by_when_it_was_played(self):
        item = Item.objects.create(
            media_id="52189",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Grand Theft Auto VI",
            image="none.svg",
        )
        ended = self._at(29, 21, 40)
        with patch("app.models.Item.fetch_releases"):
            Game.objects.create(
                item=item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
                progress=75,
                start_date=self._at(29, 20, 25),
                end_date=ended,
            )

        day = build_history_day(self.user, "20261229", "repeats")

        self.assertEqual(day["entries"][0]["played_at_local"], ended)
        self.assertEqual(
            self._line(
                day["entries"][0].pop("media_type"), **day["entries"][0]
            ).split(" · ")[0],
            user_datetime_format(ended, self.user),
        )

    def test_day_entry_time_follows_how_long_the_play_lasted(self):
        day = self._at(25)

        def played_at(start, end):
            return _day_entry_played_at(Game(start_date=start, end_date=end), day)

        # A check-in past midnight keeps its real time on both days.
        self.assertEqual(played_at(self._at(25, 23), self._at(26, 1)), self._at(25, 23))
        self.assertEqual(played_at(self._at(24, 23), self._at(25, 1)), self._at(25, 1))
        # Old data spread over weeks has no real time on any of its days.
        self.assertEqual(played_at(self._at(1, 12), self._at(25, 18)), day)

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
