from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    TV,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Podcast,
    PodcastShow,
    PodcastShowTracker,
    Season,
    Sources,
    Status,
)


class CreateEntryViewTests(TestCase):
    """Test the create entry view."""

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def test_create_entry_get(self):
        """Test the GET method of create_entry view."""
        response = self.client.get(reverse("create_entry"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/create_entry.html")
        soup = BeautifulSoup(response.content, "html.parser")
        host = soup.select_one("[data-manual-entry-root]")
        self.assertIsNotNone(host, "the shared Custom Entry island mounts here")
        self.assertIsNotNone(host.parent.find("script", id=host["data-props-id"]))

    def test_create_entry_post_movie(self):
        """Test creating a movie entry."""
        form_data = {
            "title": "Test Movie",
            "media_type": MediaTypes.MOVIE.value,
            "status": Status.COMPLETED.value,
            "score": 8,
            "progress": 1,
            "start_date": "2023-01-01T00:00",
            "end_date": "2023-01-02T00:00",
        }

        response = self.client.post(reverse("create_entry"), form_data, follow=True)

        self.assertRedirects(response, reverse("create_entry"))

        self.assertTrue(
            Item.objects.filter(
                title="Test Movie",
                media_type=MediaTypes.MOVIE.value,
            ).exists(),
        )

        movie = Movie.objects.get(item__title="Test Movie")
        self.assertEqual(movie.status, Status.COMPLETED.value)
        self.assertEqual(movie.score, 8)
        self.assertEqual(movie.progress, 1)
        self.assertEqual(movie.user, self.user)

    def test_create_entry_score_takes_a_decimal(self):
        """The score input offers tenths (step/inputmode) and a decimal posts and stores."""
        response = self.client.post(
            reverse("create_entry"),
            {
                "title": "Decimal Movie",
                "media_type": MediaTypes.MOVIE.value,
                "status": Status.COMPLETED.value,
                "score": "7.5",
                "progress": 1,
            },
            follow=True,
        )

        self.assertRedirects(response, reverse("create_entry"))
        movie = Movie.objects.get(item__title="Decimal Movie")
        self.assertEqual(movie.score, 7.5)

    def test_create_entry_post_tv(self):
        """Test creating a TV show entry."""
        form_data = {
            "title": "Test TV Show",
            "media_type": MediaTypes.TV.value,
            "status": Status.IN_PROGRESS.value,
            "score": 7,
        }

        response = self.client.post(reverse("create_entry"), form_data, follow=True)

        self.assertRedirects(response, reverse("create_entry"))

        self.assertTrue(
            Item.objects.filter(
                title="Test TV Show",
                media_type=MediaTypes.TV.value,
            ).exists(),
        )

        tv = TV.objects.get(item__title="Test TV Show")
        self.assertEqual(tv.status, Status.IN_PROGRESS.value)
        self.assertEqual(tv.score, 7)
        self.assertEqual(tv.user, self.user)

    def test_create_entry_post_season(self):
        """Test creating a season entry with parent TV."""
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="TV Show",
        )
        parent_tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        form_data = {
            "title": "TV Show",
            "media_type": MediaTypes.SEASON.value,
            "season_number": 1,
            "parent_tv": parent_tv.id,
            "status": Status.IN_PROGRESS.value,
            "score": 7,
        }

        response = self.client.post(reverse("create_entry"), form_data, follow=True)

        self.assertRedirects(response, reverse("create_entry"))

        self.assertTrue(
            Item.objects.filter(
                title="TV Show",
                media_type=MediaTypes.SEASON.value,
                season_number=1,
            ).exists(),
        )

        season = Season.objects.get(item__title="TV Show")
        self.assertEqual(season.status, Status.IN_PROGRESS.value)
        self.assertEqual(season.score, 7)
        self.assertEqual(season.user, self.user)
        self.assertEqual(season.related_tv, parent_tv)

    def test_create_entry_post_episode(self):
        """Test creating an episode entry with parent season."""
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="TV Show",
        )
        parent_tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        season_item = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="TV Show",
            season_number=1,
        )
        parent_season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=parent_tv,
            status=Status.IN_PROGRESS.value,
        )

        form_data = {
            "title": "TV Show",
            "media_type": MediaTypes.EPISODE.value,
            "season_number": 1,
            "episode_number": 1,
            "parent_season": parent_season.id,
            "end_date": "2023-01-02T00:00",
        }

        response = self.client.post(reverse("create_entry"), form_data, follow=True)

        self.assertRedirects(response, reverse("create_entry"))

        self.assertTrue(
            Item.objects.filter(
                title="TV Show",
                media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=1,
            ).exists(),
        )

        episode = Episode.objects.get(item__title="TV Show")
        self.assertEqual(episode.related_season, parent_season)
        end_date_local = timezone.localtime(episode.end_date)
        self.assertEqual(end_date_local.strftime("%Y-%m-%d %H:%M"), "2023-01-02 00:00")

    def test_create_entry_post_podcast_creates_show_and_tracker(self):
        """A custom podcast must become a show, not a legacy per-episode Item."""
        form_data = {
            "title": "Test Podcast",
            "media_type": MediaTypes.PODCAST.value,
            "status": Status.IN_PROGRESS.value,
            "score": 7,
            "synopsis": "A podcast description",
            "start_date": "2023-01-01T00:00",
        }

        response = self.client.post(reverse("create_entry"), form_data, follow=True)

        self.assertRedirects(response, reverse("create_entry"))

        show = PodcastShow.objects.get(title="Test Podcast")
        self.assertEqual(show.source, Sources.MANUAL.value)
        self.assertEqual(show.description, "A podcast description")

        tracker = PodcastShowTracker.objects.get(show=show, user=self.user)
        self.assertEqual(tracker.status, Status.IN_PROGRESS.value)
        self.assertEqual(tracker.score, 7)
        self.assertFalse(Podcast.objects.filter(user=self.user).exists())

    def test_create_entry_post_duplicate_item(self):
        """Test creating a duplicate item."""
        tv_item = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="TV Show",
        )
        parent_tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        season_item = Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="TV Show",
            season_number=1,
        )
        Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=parent_tv,
            status=Status.IN_PROGRESS.value,
        )

        initial_count = Item.objects.count()

        form_data = {
            "title": "TV Show",
            "media_type": MediaTypes.SEASON.value,
            "season_number": 1,
            "parent_tv": parent_tv.id,
            "status": Status.IN_PROGRESS.value,
            "score": 7,
            "repeats": 0,
        }

        with transaction.atomic():
            self.client.post(reverse("create_entry"), form_data)

        self.assertEqual(Item.objects.count(), initial_count)


class CreateEntryImageLinkTests(TestCase):
    """A custom entry only keeps an image link that is a public web address."""

    def setUp(self):
        """Sign in."""
        self.user = get_user_model().objects.create_user(username="imguser", password="12345")
        self.client.login(username="imguser", password="12345")

    def _create(self, image):
        return self.client.post(
            reverse("create_entry"),
            {
                "title": "Image Movie",
                "media_type": MediaTypes.MOVIE.value,
                "status": Status.PLANNING.value,
                "image": image,
            },
            follow=True,
        )

    def test_private_and_odd_links_are_refused(self):
        """Loopback, private, credentialed, ported and non-web links never save."""
        for image in (
            "http://127.0.0.1/a.jpg",
            "http://localhost/a.jpg",
            "http://192.168.1.5/a.jpg",
            "http://user:pw@example.com/a.jpg",
            "http://example.com:8080/a.jpg",
            "file:///etc/passwd",
        ):
            with self.subTest(image=image):
                self._create(image)
                self.assertFalse(Item.objects.filter(title="Image Movie").exists())

    def test_public_link_is_kept(self):
        """An ordinary public image link still saves."""
        self._create("https://images.example.com/poster.jpg")
        item = Item.objects.get(title="Image Movie")
        self.assertEqual(item.image, "https://images.example.com/poster.jpg")
