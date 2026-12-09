from datetime import UTC, datetime
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase

from app import backdrops
from app.history_artwork import attach_list_art
from app.models import GameArtwork, Item, MediaTypes, Sources

POSTER = "https://image.tmdb.org/t/p/w500/poster.jpg"
STILL = "https://image.tmdb.org/t/p/w500/still.jpg"
WIDE = "https://image.tmdb.org/t/p/w1280/wide.jpg"


class AttachListArtTests(TestCase):
    """Wide thumbnails and release years for History's list layout."""

    def setUp(self):
        cache.clear()

    def _entry(self, media_type, media_id, image, poster=POSTER, **numbers):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=media_type,
            title="Sample",
            image=image,
            release_datetime=datetime(2026, 3, 4, tzinfo=UTC),
            **numbers,
        )
        return {
            "media_type": media_type,
            "poster": poster,
            "item": {
                "id": item.id,
                "media_type": media_type,
                "media_id": media_id,
                "source": Sources.TMDB.value,
            },
        }

    def test_episode_uses_its_still(self):
        entry = self._entry(
            MediaTypes.EPISODE.value, "1", STILL, season_number=1, episode_number=2
        )
        with patch.object(backdrops, "schedule_backdrop_warm") as warm:
            attach_list_art([{"entries": [entry]}])
        self.assertEqual(entry["landscape"], STILL)
        self.assertEqual(entry["release_year"], 2026)
        warm.assert_not_called()

    def test_a_season_poster_is_not_an_episode_still(self):
        Item.objects.create(
            media_id="9",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Sample",
            image=STILL,
            season_number=1,
        )
        entry = self._entry(
            MediaTypes.EPISODE.value, "9", STILL, season_number=1, episode_number=1
        )
        backdrops.remember_tmdb_backdrop(MediaTypes.TV.value, "9", "/wide.jpg")
        attach_list_art([{"entries": [entry]}])
        self.assertEqual(entry["landscape"], WIDE)

    def test_movie_uses_the_cached_backdrop(self):
        entry = self._entry(MediaTypes.MOVIE.value, "2", POSTER)
        backdrops.remember_tmdb_backdrop(MediaTypes.MOVIE.value, "2", "/wide.jpg")
        attach_list_art([{"entries": [entry]}])
        self.assertEqual(entry["landscape"], WIDE)

    def test_missing_backdrops_are_queued_once_per_response(self):
        movie = self._entry(MediaTypes.MOVIE.value, "3", POSTER)
        episode = self._entry(
            MediaTypes.EPISODE.value,
            "4",
            settings.IMG_NONE,
            season_number=1,
            episode_number=1,
        )
        with patch.object(backdrops, "schedule_backdrop_warm") as warm:
            attach_list_art([{"entries": [movie]}, {"entries": [episode]}])
        self.assertIsNone(movie["landscape"])
        self.assertIsNone(episode["landscape"])
        self.assertTrue(movie["landscape_pending"])
        warm.assert_called_once()
        self.assertEqual(len(warm.call_args[0][0]), 2)

    def test_game_uses_its_resolved_backdrop(self):
        entry = self._entry(MediaTypes.GAME.value, "7", POSTER)
        GameArtwork.objects.create(
            source=Sources.TMDB.value, media_id="7", backdrop_url=WIDE
        )
        attach_list_art([{"entries": [entry]}])
        self.assertEqual(entry["landscape"], WIDE)

    def test_square_art_is_left_to_the_poster(self):
        entry = self._entry(MediaTypes.MUSIC.value, "5", POSTER)
        attach_list_art([{"entries": [entry]}])
        self.assertIsNone(entry["landscape"])

    def test_one_query_for_a_whole_page(self):
        entries = [
            self._entry(MediaTypes.MOVIE.value, str(index), POSTER)
            for index in range(10, 15)
        ]
        with patch.object(backdrops, "schedule_backdrop_warm"), self.assertNumQueries(1):
            attach_list_art([{"entries": entries}])
