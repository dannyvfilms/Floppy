"""Grouped anime is stored as a TV row, so it has the show's progress card (#2774)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import TV, Anime, Item, MediaTypes, Season, Sources, Status
from events.models import Event

MEDIA_ID = "46298"


def catalogue(media_type, media_id, source, season_numbers=None, *args, **kwargs):
    """Return a one-season show with no episodes watched."""
    episodes = [
        {
            "episode_number": 1,
            "name": "Departure",
            "air_date": "2011-10-02",
            "still_path": None,
        }
    ]
    season = {"season_number": 1, "season_title": "Season 1", "episodes": episodes}
    show = {
        "media_id": MEDIA_ID,
        "source": Sources.TMDB.value,
        "media_type": MediaTypes.TV.value,
        "title": "Hunter x Hunter",
        "image": "http://example.com/hxh.jpg",
        "max_progress": 1,
        "details": {},
        "related": {"seasons": [{"season_number": 1, "image": ""}]},
    }
    if media_type == "tv_with_seasons":
        return {**show, "season/1": season}
    return season if media_type == MediaTypes.SEASON.value else show


class GroupedAnimeProgressCardTests(TestCase):
    """The card and its API answer for a show filed in the Anime library."""

    def setUp(self):
        """Track one show in the Anime library."""
        patcher = patch(
            "app.providers.services.get_media_metadata", side_effect=catalogue
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = get_user_model().objects.create_user(
            username="test", password="12345"
        )
        self.client.login(username="test", password="12345")
        item = Item.objects.create(
            media_id=MEDIA_ID,
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Hunter x Hunter",
            image="http://example.com/hxh.jpg",
        )
        TV.objects.bulk_create(
            [TV(item=item, user=self.user, status=Status.IN_PROGRESS.value)]
        )
        self.tv = TV.objects.get(item=item)
        # One aired episode, so the show has a total to measure progress against.
        season_item = Item.objects.create(
            media_id=MEDIA_ID,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.ANIME.value,
            season_number=1,
            title="Hunter x Hunter",
            image="http://example.com/hxh.jpg",
        )
        Season.objects.bulk_create(
            [
                Season(
                    item=season_item,
                    user=self.user,
                    related_tv=self.tv,
                    status=Status.IN_PROGRESS.value,
                )
            ]
        )
        Event.objects.bulk_create(
            [Event(item=season_item, content_number=1, datetime=timezone.now())]
        )
        # Rendered only with the card itself; the empty slot div is not enough.
        self.card = f'data-props-id="progress-detail-tv-{MEDIA_ID}-tmdb"'
        self.api = f"/api/v1/media/anime/tmdb/{MEDIA_ID}/progress-card/"

    def test_detail_page_shows_the_card(self):
        """The grouped anime page carries the show's card."""
        response = self.client.get(
            reverse(
                "media_details",
                args=["tmdb", "anime", MEDIA_ID, "hunter-x-hunter"],
            ),
            follow=True,
        )

        self.assertContains(response, self.card)

    def test_saving_from_the_track_dialog_refreshes_the_card(self):
        """The save response swaps the same card back into the page."""
        response = self.client.post(
            reverse("media_save"),
            {
                "instance_id": self.tv.id,
                "media_id": MEDIA_ID,
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.ANIME.value,
                "library_media_type": MediaTypes.ANIME.value,
                "status": Status.IN_PROGRESS.value,
            },
            headers={"HX-Request": "true"},
        )

        self.assertContains(response, self.card)

    def test_api_answers_for_the_anime_route(self):
        """The anime address returns the card, not "Progress is not tracked"."""
        response = self.client.get(self.api)

        self.assertEqual(response.status_code, 200)
        self.assertIn("percent", response.json()["card"])

    def test_flat_anime_still_has_no_card(self):
        """A MAL anime row has no seasons, so no card."""
        item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Flat anime",
            image="http://example.com/flat.jpg",
        )
        Anime.objects.bulk_create(
            [Anime(item=item, user=self.user, status=Status.PLANNING.value)]
        )

        response = self.client.get("/api/v1/media/anime/mal/1/progress-card/")

        self.assertEqual(response.status_code, 404)


GALLERY = {
    "video": None,
    "photos": [],
    "logos": [],
    "backdrop_path": "/backdrop.jpg",
}


class GroupedAnimeBackdropTests(TestCase):
    """Grouped anime gets the TV backdrop layout, which desktop needs for the card."""

    def setUp(self):
        """Sign in and answer artwork lookups without TMDB."""
        patcher = patch("app.providers.tmdb.carousel_media", return_value=GALLERY)
        self.lookup = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch(
            "app.providers.services.get_media_metadata", side_effect=catalogue
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        get_user_model().objects.create_user(username="test", password="12345")
        self.client.login(username="test", password="12345")
        self.page = reverse(
            "media_details", args=["tmdb", "anime", MEDIA_ID, "hunter-x-hunter"]
        )

    def test_page_has_the_backdrop_layout(self):
        """The anime page reserves the carousel, as a TV page does."""
        response = self.client.get(self.page, follow=True)

        self.assertContains(response, 'id="detail-carousel-wrap"')

    def test_artwork_is_looked_up_as_the_tv_show(self):
        """TMDB knows the show as TV, not as anime."""
        response = self.client.get(self.page, {"fragment": "carousel"}, follow=True)

        self.assertContains(response, "data-detail-backdrop-root")
        self.assertEqual(self.lookup.call_args.args, (MediaTypes.TV.value, MEDIA_ID))

    def test_phone_app_gallery_answers(self):
        """The app's artwork endpoint serves the same gallery."""
        response = self.client.get(f"/api/v1/media/anime/tmdb/{MEDIA_ID}/detail/gallery/")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["gallery"]["hero"]["url"])
