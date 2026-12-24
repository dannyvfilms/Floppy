from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from app.models import (
    Album,
    AlbumTracker,
    Artist,
    Item,
    MediaTypes,
    Music,
    Sources,
    Status,
)
from app.services.music import resolve_artist_mbid
from app.tasks_music import enrich_music_library_task, prefetch_artist_images_batch


class PrefetchArtistImagesBatchTests(TestCase):
    @patch("app.providers.musicbrainz.get_artist")
    def test_backfills_wikipedia_image_when_no_album_art_available(
        self, mock_get_artist
    ):
        artist = Artist.objects.create(name="Kurt Cobain", musicbrainz_id="member-mbid")
        mock_get_artist.return_value = {"image": "http://example.com/wiki-photo.jpg"}

        result = prefetch_artist_images_batch([artist.id])

        artist.refresh_from_db()
        self.assertEqual(artist.image, "http://example.com/wiki-photo.jpg")
        self.assertEqual(result, {"artists": 1, "images_updated": 1})

    @patch("app.providers.musicbrainz.get_artist")
    def test_sets_img_none_sentinel_when_no_image_found_anywhere(self, mock_get_artist):
        artist = Artist.objects.create(
            name="Obscure Member", musicbrainz_id="member-mbid-2"
        )
        mock_get_artist.return_value = {"image": None}

        result = prefetch_artist_images_batch([artist.id])

        artist.refresh_from_db()
        self.assertEqual(artist.image, settings.IMG_NONE)
        self.assertEqual(result, {"artists": 1, "images_updated": 0})

    @patch("app.providers.musicbrainz.get_artist")
    def test_skips_artists_that_already_have_an_image(self, mock_get_artist):
        artist = Artist.objects.create(
            name="Already Has Photo",
            musicbrainz_id="member-mbid-3",
            image="http://example.com/existing.jpg",
        )

        prefetch_artist_images_batch([artist.id])

        artist.refresh_from_db()
        self.assertEqual(artist.image, "http://example.com/existing.jpg")
        mock_get_artist.assert_not_called()

    @patch("app.services.music.get_artist_hero_image")
    @patch("app.providers.musicbrainz.get_artist")
    def test_prefers_album_hero_image_over_wikipedia(
        self,
        mock_get_artist,
        mock_hero_image,
    ):
        artist = Artist.objects.create(
            name="Has Albums", musicbrainz_id="member-mbid-4"
        )
        mock_hero_image.return_value = "http://example.com/album-cover.jpg"

        result = prefetch_artist_images_batch([artist.id])

        artist.refresh_from_db()
        self.assertEqual(artist.image, "http://example.com/album-cover.jpg")
        self.assertEqual(result, {"artists": 1, "images_updated": 1})
        mock_get_artist.assert_not_called()

    def test_skips_missing_artist_ids_without_error(self):
        result = prefetch_artist_images_batch([999999])

        self.assertEqual(result, {"artists": 1, "images_updated": 0})


class ResolveArtistMbidTests(SimpleTestCase):
    """Automatic MBID attach has to match the name, not the first search hit."""

    @patch("app.providers.musicbrainz.search_artists")
    def test_skips_a_different_person_ranked_first(self, search):
        """Ray Treblo must not become Ray Charles because he was result 1."""
        search.return_value = {
            "results": [
                {
                    "id": "ray-charles",
                    "name": "Ray Charles",
                    "sort_name": "Charles, Ray",
                },
            ],
        }

        mbid, _count, _variant = resolve_artist_mbid("Ray Treblo")

        self.assertIsNone(mbid)

    @patch("app.providers.musicbrainz.search_artists")
    def test_accepts_a_candidate_with_the_same_name(self, search):
        """An exact name match still attaches, even if it is not result 1."""
        search.return_value = {
            "results": [
                {"id": "ray-charles", "name": "Ray Charles"},
                {"id": "ray-treblo", "name": "Ray Treblo"},
            ],
        }

        mbid, _count, _variant = resolve_artist_mbid("Ray Treblo")

        self.assertEqual(mbid, "ray-treblo")


class EnrichMusicLibraryTrackPopulationTests(TestCase):
    """Track population after an import is limited to the user's own albums."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="enrich", password="12345"
        )
        self.artist = Artist.objects.create(name="Band", musicbrainz_id="band-mbid")

    def _album(self, title):
        return Album.objects.create(
            title=title,
            artist=self.artist,
            musicbrainz_release_group_id=f"rg-{title}",
        )

    @patch("app.tasks_music.populate_album_tracks_batch.delay")
    @patch("app.tasks_music.prefetch_album_covers_batch.delay")
    @patch("app.services.music_scrobble.dedupe_artist_albums")
    @patch("app.services.music.sync_artist_discography")
    def test_only_queues_albums_the_user_played_or_tracks(
        self, _sync, _dedupe, _covers, populate
    ):
        played = self._album("played")
        tracked = self._album("tracked")
        self._album("discography-only")
        item = Item.objects.create(
            media_id="rec-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MUSIC.value,
            title="Song",
        )
        Music.objects.create(
            item=item,
            user=self.user,
            album=played,
            artist=self.artist,
            status=Status.COMPLETED.value,
        )
        AlbumTracker.objects.create(user=self.user, album=tracked)

        enrich_music_library_task(self.user.id)

        populate.assert_called_once()
        queued = populate.call_args.args[0]
        self.assertCountEqual(queued, [played.id, tracked.id])
