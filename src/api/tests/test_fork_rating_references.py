"""Which title Compare offers next."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from app.models import Item, ItemTag, MediaTypes, Movie, Sources, Status, Tag


class CompareOpponentTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("compare", password="pw")
        self.client.force_authenticate(self.user)
        self.subject = self.movie("1", None)
        self.first = self.movie("2", 7)
        self.second = self.movie("3", 7)

    def movie(self, media_id, score):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=f"Movie {media_id}",
            image="https://example.com/poster.jpg",
        )
        with patch.object(Item, "fetch_releases"):
            Movie.objects.create(
                item=item, user=self.user, score=score, status=Status.COMPLETED.value
            )
        return item

    def offered(self):
        response = self.client.get(
            reverse("api_ratings_references"),
            {
                "compare": 1,
                "media_type": "movie",
                "kind": "movie",
                "item_id": self.subject.id,
                "score": 7,
            },
        )
        return [row["item_id"] for row in response.data["results"]]

    def test_a_title_that_could_not_be_placed_is_offered_after_the_others(self):
        top = self.offered()[0]
        response = self.client.post(reverse("api_ratings_references"), {"item_id": top})

        self.assertEqual(response.status_code, 204)
        self.user.refresh_from_db()
        self.assertEqual(self.user.rating_compare_forgotten, {str(top): 1})
        order = self.offered()
        self.assertEqual(order[-1], top)
        self.assertEqual(len(order), 2)

    def test_a_shared_tag_puts_a_title_first(self):
        tag = Tag.objects.create(user=self.user, name="Heists")
        last = self.offered()[-1]
        for item_id in (self.subject.id, last):
            ItemTag.objects.create(tag=tag, item_id=item_id)

        self.assertEqual(self.offered()[0], last)
