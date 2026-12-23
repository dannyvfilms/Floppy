"""Saving a play rebuilds its cached History day, for every media type.

The suite leaves that rebuild queued (``TEST_RUN_HISTORY_REFRESH``), so these
tests are what notices one that fails after an ordinary save.
"""

from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from app import history_cache
from app.models import (
    TV,
    Anime,
    BoardGame,
    Book,
    Comic,
    Episode,
    Game,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Music,
    Podcast,
    Season,
    Sources,
    Status,
)

FLAT = {
    MediaTypes.MOVIE: (Movie, Sources.TMDB),
    MediaTypes.ANIME: (Anime, Sources.MAL),
    MediaTypes.MANGA: (Manga, Sources.MAL),
    MediaTypes.BOOK: (Book, Sources.OPENLIBRARY),
    MediaTypes.COMIC: (Comic, Sources.COMICVINE),
    MediaTypes.GAME: (Game, Sources.IGDB),
    MediaTypes.BOARDGAME: (BoardGame, Sources.BGG),
    MediaTypes.MUSIC: (Music, Sources.MUSICBRAINZ),
    MediaTypes.PODCAST: (Podcast, Sources.POCKETCASTS),
}


class HistoryRefreshOnSaveTests(TestCase):
    """The rebuild a save schedules leaves the play in the cached day."""

    def setUp(self):
        """Create a viewer and a play an hour long."""
        cache.clear()
        self.user = get_user_model().objects.create_user(username="refresh-on-save")
        self.end = timezone.make_aware(datetime(2026, 3, 4, 12, 0))
        self.dates = {
            "start_date": self.end - timedelta(hours=1),
            "end_date": self.end,
        }

    def _item(self, media_type, source, **fields):
        return Item.objects.create(
            media_id=f"refresh-{media_type.value}",
            source=source.value,
            media_type=media_type.value,
            title=f"Saved {media_type.value}",
            image="https://example.com/cover.jpg",
            runtime_minutes=60,
            **fields,
        )

    def _save_play(self, media_type):
        with self.captureOnCommitCallbacks(execute=True):
            if media_type is not MediaTypes.EPISODE:
                model, source = FLAT[media_type]
                return model.objects.create(
                    item=self._item(media_type, source),
                    user=self.user,
                    status=Status.COMPLETED.value,
                    progress=1,
                    **self.dates,
                )
            show = {"media_id": "refresh-show", "source": Sources.TMDB.value}
            tv = TV.objects.create(
                item=Item.objects.create(
                    **show, media_type=MediaTypes.TV.value, title="Saved episode"
                ),
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
            season = Season.objects.create(
                item=Item.objects.create(
                    **show,
                    media_type=MediaTypes.SEASON.value,
                    title="Saved episode",
                    season_number=1,
                ),
                user=self.user,
                related_tv=tv,
                status=Status.IN_PROGRESS.value,
            )
            return Episode.objects.create(
                item=Item.objects.create(
                    **show,
                    media_type=MediaTypes.EPISODE.value,
                    title="Saved episode",
                    season_number=1,
                    episode_number=1,
                    runtime_minutes=60,
                ),
                related_season=season,
                end_date=self.end,
            )

    def _cached_day(self):
        day = history_cache.history_day_key(self.end)
        return [
            cache.get(history_cache._day_cache_key(self.user.id, style, day))
            for style in ("sessions", "repeats")
        ]

    @override_settings(TEST_RUN_HISTORY_REFRESH=True)
    def test_every_media_type_reaches_the_cached_day(self):
        for media_type in (*FLAT, MediaTypes.EPISODE):
            with self.subTest(media_type=media_type.value):
                cache.clear()
                self._save_play(media_type)
                self.assertIn(f"Saved {media_type.value}", str(self._cached_day()))

    def test_the_suite_leaves_the_rebuild_queued(self):
        self._save_play(MediaTypes.MOVIE)
        self.assertNotIn("Saved movie", str(self._cached_day()))
