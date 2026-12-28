from types import SimpleNamespace

from django.test import SimpleTestCase

from api.serializers import _entry_progress, _episode_remaining
from app.models import MediaTypes


class ShowProgressTest(SimpleTestCase):
    """API clients read watched episodes for a show, not the furthest-episode sum."""

    def test_continuous_numbering_reports_watched_episodes(self):
        """One Piece reads 623 watched with 557 left, not 6737 with none left (#2673)."""
        show = SimpleNamespace(
            item=SimpleNamespace(media_type=MediaTypes.TV.value),
            progress=6737,
            completed_episode_count=623,
            max_progress=1180,
            total_episode_count=1180,
        )
        self.assertEqual(_entry_progress(show), 623)
        self.assertEqual(_episode_remaining(show), (557, 557))

    def test_other_types_keep_their_stored_progress(self):
        """A game's progress is its playtime."""
        game = SimpleNamespace(item=SimpleNamespace(media_type=MediaTypes.GAME.value), progress=90)
        self.assertEqual(_entry_progress(game), 90)
