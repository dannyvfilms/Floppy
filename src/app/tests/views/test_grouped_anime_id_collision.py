from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import TV, Anime, BasicMedia, Item, MediaTypes, Sources, Status


class GroupedAnimeIdCollisionTests(TestCase):
    """A grouped anime TV row and a flat Anime row can share an id."""

    def setUp(self):
        """Track one of each under the same id."""
        self.user = get_user_model().objects.create_user(
            username="test", password="12345"
        )
        self.client.login(username="test", password="12345")
        flat_item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Flat anime",
            image="http://example.com/flat.jpg",
        )
        grouped_item = Item.objects.create(
            media_id="74796",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Grouped anime",
            image="http://example.com/grouped.jpg",
        )
        Anime.objects.bulk_create(
            [Anime(id=304, item=flat_item, user=self.user, status=Status.PLANNING.value)]
        )
        TV.objects.bulk_create(
            [TV(id=304, item=grouped_item, user=self.user, status=Status.PLANNING.value)]
        )

    def test_lookup_follows_the_named_title(self):
        """The id alone still means the flat row; a named title picks its own."""
        lookup = BasicMedia.objects.get_media
        anime = MediaTypes.ANIME.value

        grouped = lookup(
            self.user, anime, 304, source=Sources.TVDB.value, media_id="74796"
        )
        flat = lookup(self.user, anime, 304, source=Sources.MAL.value, media_id="1")

        self.assertIsInstance(grouped, TV)
        self.assertIsInstance(flat, Anime)
        self.assertIsInstance(lookup(self.user, anime, 304), Anime)

    def test_delete_removes_only_the_named_title(self):
        """Deleting the grouped show keeps the flat entry with the same id."""
        self.client.post(
            reverse("media_delete"),
            {
                "instance_id": 304,
                "media_type": MediaTypes.ANIME.value,
                "source": Sources.TVDB.value,
                "media_id": "74796",
            },
        )

        self.assertFalse(TV.objects.filter(id=304).exists())
        self.assertTrue(Anime.objects.filter(id=304).exists())
