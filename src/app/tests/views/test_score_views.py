"""Rating endpoints: clearing a score, and the card fragment a rating returns."""

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from app.models import (
    TV,
    Album,
    AlbumTracker,
    Anime,
    Artist,
    ArtistTracker,
    Item,
    MediaTypes,
    Movie,
    Sources,
    Status,
)
from app.templatetags.app_tags import item_slot_id


class CardRatingFragmentTests(TestCase):
    """Rating an item returns the card's rating, still a button, for the swap."""

    def setUp(self):
        """Log in and track a movie."""
        credentials = {"username": "score-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)
        item = Item.objects.create(
            media_id="score-movie",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Score Movie",
        )
        self.movie = Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )
        self.url = reverse(
            "update_media_score", args=[MediaTypes.MOVIE.value, self.movie.id]
        )

    def test_response_swaps_the_card_rating_and_keeps_it_rateable(self):
        """The swapped-in rating shows the new score and can be clicked again."""
        response = self.client.post(self.url, {"score": "7", "toggle": "true"})

        self.assertContains(response, f'id="{item_slot_id("media-card-rating", self.movie.item)}"')
        self.assertContains(response, "media-card-rate-button")
        self.assertContains(response, f'"postUrl": "{self.url}"')
        self.assertContains(response, "rating: 7")

    def test_clearing_the_rating_leaves_the_empty_star(self):
        """Clicking the current score clears it and the card offers the empty star."""
        self.client.post(self.url, {"score": "7", "toggle": "true"})
        response = self.client.post(self.url, {"score": "7", "toggle": "true"})

        self.movie.refresh_from_db()
        self.assertIsNone(self.movie.score)
        self.assertContains(response, "rating: null")


class MusicScoreToggleTests(TestCase):
    """The music pages' picker clears a score by clicking it again, like every other."""

    def setUp(self):
        """Log in and create an artist and album tracker."""
        credentials = {"username": "music-toggle", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)
        self.artist = Artist.objects.create(name="Toggle Artist")
        self.album = Album.objects.create(title="Toggle Album", artist=self.artist)

    def test_album_score_toggles_off(self):
        """Posting the stored album score with toggle clears it."""
        url = reverse("update_album_score", args=[self.album.id])
        self.client.post(url, {"score": "8", "toggle": "true"})
        tracker = AlbumTracker.objects.get(user=self.user, album=self.album)
        self.assertEqual(tracker.score, 8)

        response = self.client.post(url, {"score": "8", "toggle": "true"})

        tracker.refresh_from_db()
        self.assertIsNone(tracker.score)
        self.assertIsNone(response.json()["score"])

    def test_artist_score_toggles_off(self):
        """Posting the stored artist score with toggle clears it."""
        url = reverse("update_artist_score", args=[self.artist.id])
        self.client.post(url, {"score": "8", "toggle": "true"})
        tracker = ArtistTracker.objects.get(user=self.user, artist=self.artist)
        self.assertEqual(tracker.score, 8)

        self.client.post(url, {"score": "8", "toggle": "true"})

        tracker.refresh_from_db()
        self.assertIsNone(tracker.score)

    def test_score_without_toggle_is_kept(self):
        """A plain post of the same score keeps it, as before."""
        url = reverse("update_album_score", args=[self.album.id])
        self.client.post(url, {"score": "8"})
        self.client.post(url, {"score": "8"})

        tracker = AlbumTracker.objects.get(user=self.user, album=self.album)
        self.assertEqual(tracker.score, 8)


class GroupedAnimeRatingCollisionTests(TestCase):
    """Rating a grouped anime show must never land on a flat Anime row (#2363).

    A grouped anime show is a TV row in the anime library bucket. Anime and
    TV have independent primary keys, so when both tables hold a row with the
    same id, a score URL built from the library type ("anime") resolves to
    the wrong entry. The chip must post the concrete tracking type ("tv").
    """

    def setUp(self):
        """Log in; track a flat anime and a grouped show sharing one pk."""
        credentials = {"username": "grouped-rating-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**credentials)
        self.client.login(**credentials)

        flat_item = Item.objects.create(
            media_id="flat-anime",
            source=Sources.TMDB.value,
            media_type=MediaTypes.ANIME.value,
            title="Flat Anime",
        )
        self.anime = Anime.objects.create(
            item=flat_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )

        grouped_item = Item.objects.create(
            media_id="grouped-show",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Grouped Show",
        )
        # Force the collision: same pk in the TV table as the flat Anime row.
        self.tv = TV.objects.create(
            id=self.anime.id,
            item=grouped_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )

    def _render_chip(self, instance, media_type):
        return render_to_string(
            "app/components/detail_score_chip.html",
            {
                "current_instance": instance,
                "media_type": media_type,
                "user": self.user,
                "csrf_token": "token",
                "derived_tv_score": None,
            },
        )

    def test_grouped_chip_posts_tv_url(self):
        """On the anime-routed grouped page the chip still posts as tv."""
        html = self._render_chip(self.tv, MediaTypes.ANIME.value)

        self.assertIn(f"/update-score/tv/{self.tv.id}", html)
        self.assertNotIn(f"/update-score/anime/{self.tv.id}", html)

    def test_flat_anime_chip_posts_anime_url(self):
        """A flat anime entry keeps posting as anime."""
        html = self._render_chip(self.anime, MediaTypes.ANIME.value)

        self.assertIn(f"/update-score/anime/{self.anime.id}", html)

    def test_rating_grouped_show_leaves_flat_anime_alone(self):
        """Posting the chip's tv URL scores the show, not the colliding row."""
        url = reverse(
            "update_media_score", args=[MediaTypes.TV.value, self.tv.id]
        )
        response = self.client.post(url, {"score": "9"})

        self.tv.refresh_from_db()
        self.anime.refresh_from_db()
        self.assertEqual(self.tv.score, 9)
        self.assertIsNone(self.anime.score)
        # The OOB slot keeps the anime page's id so the chip swap still lands.
        self.assertContains(
            response,
            'id="detail-score-chip-slot-anime-grouped-show-tvdb"',
        )
        self.assertContains(response, f'"postUrl": "{url}"')

    def test_rating_flat_anime_leaves_grouped_show_alone(self):
        """Posting the flat anime URL scores it, not the colliding TV row."""
        url = reverse(
            "update_media_score", args=[MediaTypes.ANIME.value, self.anime.id]
        )
        self.client.post(url, {"score": "8"})

        self.anime.refresh_from_db()
        self.tv.refresh_from_db()
        self.assertEqual(self.anime.score, 8)
        self.assertIsNone(self.tv.score)
