"""Adding an entry to a manual title that already exists."""

from django.contrib.auth import get_user_model
from django.urls import reverse

from app.models import TV, CollectionEntry, Item, Movie, Season

from .base import FloppyApiTestCase

User = get_user_model()


class ExistingManualEntryTests(FloppyApiTestCase):
    """``POST /media/<type>/`` with the id of an existing manual title."""

    def setUp(self):
        super().setUp()
        # These titles are manual, so the real manual provider answers.
        self._metadata_patcher.stop()
        self.item = Item.objects.create(
            source="manual", media_id="mine-1", media_type="movie", title="Home Film",
        )
        Movie.objects.create(item=self.item, user=self.user1)

    def post(self, media_type="movie", headers=None, **body):
        return self.client.post(
            reverse("api_media_type_list", kwargs={"media_type": media_type}),
            {"source": "manual", **body},
            format="json",
            **(headers or self.auth_headers),
        )

    def manual_items(self):
        return Item.objects.filter(source="manual").count()

    def test_adds_an_entry_to_the_existing_title_without_a_title(self):
        before = self.manual_items()
        response = self.post(media_id="mine-1", status="Completed")

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Movie.objects.filter(item=self.item, user=self.user1).count(), 2)
        self.assertEqual(self.manual_items(), before)

    def test_another_users_title_looks_like_an_unknown_one(self):
        before = self.manual_items()
        other = self.post(media_id="mine-1", headers=self.auth_headers2)
        unknown = self.post(media_id="nope", headers=self.auth_headers2)

        self.assertEqual(other.status_code, 404, other.data)
        self.assertEqual(unknown.status_code, 404, unknown.data)
        self.assertEqual(other.data, unknown.data)
        self.assertNotIn("Home Film", str(other.data))
        self.assertFalse(Movie.objects.filter(item=self.item, user=self.user2).exists())
        self.assertEqual(self.manual_items(), before)

    def test_a_title_of_its_own_still_creates_a_separate_item(self):
        before = self.manual_items()
        response = self.post(
            media_id="mine-1", title="Copy", status="Completed", headers=self.auth_headers2,
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(self.manual_items(), before + 1)
        self.assertFalse(Movie.objects.filter(item=self.item, user=self.user2).exists())

    def test_collecting_another_users_title_does_not_open_it(self):
        CollectionEntry.objects.create(user=self.user2, item=self.item)

        response = self.post(media_id="mine-1", headers=self.auth_headers2)

        self.assertEqual(response.status_code, 404, response.data)

    def test_a_collected_untracked_title_can_be_tracked(self):
        book = Item.objects.create(
            source="manual", media_id="book-1", media_type="book", title="Owned Book",
        )
        CollectionEntry.objects.create(user=self.user1, item=book)

        response = self.post("book", media_id="book-1", status="Completed", progress=0)

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(book.book_set.get().user, self.user1)

    def state(self, media_type, media_id, headers=None):
        return self.client.get(
            reverse(
                "api_media_state",
                kwargs={
                    "media_type": media_type,
                    "source": "manual",
                    "media_id": media_id,
                },
            ),
            **(headers or self.auth_headers),
        )

    def test_a_collected_untracked_title_has_a_state_to_add_from(self):
        book = Item.objects.create(
            source="manual", media_id="book-1", media_type="book", title="Owned Book",
        )
        CollectionEntry.objects.create(user=self.user1, item=book)

        response = self.state("book", "book-1")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["tracked"])
        self.assertEqual(response.data["media"]["title"], "Owned Book")
        self.assertEqual(response.data["consumptions"], [])
        other = self.state("book", "book-1", self.auth_headers2)
        unknown = self.state("book", "nope", self.auth_headers2)
        self.assertEqual(other.status_code, 404)
        self.assertEqual(other.data, unknown.data)

    def test_collecting_another_users_title_does_not_reveal_its_state(self):
        CollectionEntry.objects.create(user=self.user2, item=self.item)

        response = self.state("movie", "mine-1", self.auth_headers2)

        self.assertEqual(response.status_code, 404, response.data)

    def test_without_an_id_a_new_title_is_still_created(self):
        before = self.manual_items()

        self.assertEqual(self.post(title="Brand New").status_code, 201)
        self.assertEqual(self.post().status_code, 400)
        self.assertEqual(self.manual_items(), before + 1)

    def test_a_repeated_request_with_the_same_key_adds_one_entry(self):
        headers = {**self.auth_headers, "HTTP_IDEMPOTENCY_KEY": "manual-repeat"}

        first = self.post(media_id="mine-1", headers=headers)
        second = self.post(media_id="mine-1", headers=headers)

        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(Movie.objects.filter(item=self.item).count(), 2)

    def test_tracks_an_existing_season_once(self):
        show = Item.objects.create(
            source="manual", media_id="show-1", media_type="tv", title="Home Show",
        )
        TV.objects.create(item=show, user=self.user1)
        season = Item.objects.create(
            source="manual",
            media_id="show-1",
            media_type="season",
            season_number=1,
            title="Home Show",
        )

        first = self.post("season", media_id="show-1", season_number=1)
        second = self.post("season", media_id="show-1", season_number=1)
        other = self.post(
            "season", media_id="show-1", season_number=1, headers=self.auth_headers2,
        )

        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(other.status_code, 404, other.data)
        self.assertEqual(Season.objects.get(item=season).user, self.user1)

    def test_batch_does_not_attach_to_another_users_title(self):
        response = self.client.post(
            reverse("api_consumption_batch"),
            {
                "items": [
                    {
                        "client_ref": "a",
                        "media_type": "movie",
                        "source": "manual",
                        "media_id": "mine-1",
                    },
                ],
            },
            format="json",
            **self.auth_headers2,
        )

        self.assertEqual(response.data["results"][0]["outcome"], "not_found", response.data)
        self.assertNotIn("Home Film", str(response.data))
