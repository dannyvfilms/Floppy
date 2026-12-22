from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from app.bulk_actions import posted_item_ids
from app.models import (
    TV,
    CollectionEntry,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Sources,
    Status,
)


class PostedItemIdsTests(SimpleTestCase):
    """Test the shared item-id payload parser."""

    def test_accepts_one_field_per_id_or_comma_joined_ids(self):
        data = QueryDict("item_ids=3,4,4&item_ids[]=5&item_ids[]=bad&item_ids[]=-1")

        self.assertEqual(posted_item_ids(data), [3, 4, 5])


class BulkStatusViewTests(TestCase):
    """Test item-based bulk status updates."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="bulk-status-user",
            password="test-password",
        )
        self.client.login(username="bulk-status-user", password="test-password")
        self.existing_item = Item.objects.create(
            media_id="existing-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Existing Movie",
        )
        self.missing_tracker_item = Item.objects.create(
            media_id="missing-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Missing Tracker Movie",
        )
        self.episode_item = Item.objects.create(
            media_id="episode-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            title="Episode",
        )
        Movie.objects.create(
            item=self.existing_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

    def _post(self, item_ids, status=Status.PAUSED.value):
        # A plain dict with a list value, not a QueryDict: the test client's
        # multipart encoder iterates data.items(), and QueryDict.items()
        # yields only the last value per key, so every id but the last would
        # be dropped before the request was sent.
        payload = {
            "item_ids": [str(item_id) for item_id in item_ids],
            "status": status,
        }
        return self.client.post(reverse("bulk_status_update"), payload)

    def test_updates_existing_creates_missing_and_skips_episode(self):
        response = self._post(
            [self.existing_item.id, self.missing_tracker_item.id, self.episode_item.id],
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["updated"], 1)
        self.assertEqual(response.json()["created"], 1)
        self.assertEqual(response.json()["skipped"], 1)
        self.assertEqual(
            Movie.objects.get(item=self.existing_item, user=self.user).status,
            Status.PAUSED.value,
        )
        self.assertTrue(
            Movie.objects.filter(
                item=self.missing_tracker_item,
                user=self.user,
                status=Status.PAUSED.value,
            ).exists(),
        )
        self.assertFalse(Episode.objects.filter(item=self.episode_item).exists())

    def test_clears_status(self):
        response = self._post([self.existing_item.id], status="no_status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["updated"], 1)
        self.assertIsNone(
            Movie.objects.get(item=self.existing_item, user=self.user).status,
        )

    def test_rejects_invalid_status(self):
        response = self._post([self.existing_item.id], status="invalid")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])

    def test_reports_unknown_items_as_skipped(self):
        response = self._post([self.existing_item.id, 999999])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["updated"], 1)
        self.assertEqual(response.json()["skipped"], 1)

    def test_accepts_a_selection_larger_than_the_default_field_limit(self):
        # Django rejects a body with more than 1,000 form fields. Select all
        # matching can easily exceed that, so ids travel comma-joined.
        missing_ids = [str(item_id) for item_id in range(100001, 101002)]
        response = self.client.post(
            reverse("bulk_status_update"),
            {"item_ids": ",".join(missing_ids), "status": Status.PAUSED.value},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["skipped"], len(missing_ids))


class BulkDeleteViewTests(TestCase):
    """Test item-based bulk deletes of the caller's own trackers."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="bulk-delete-user",
            password="test-password",
        )
        self.other = get_user_model().objects.create_user(
            username="bulk-delete-other",
            password="test-password",
        )
        self.client.login(username="bulk-delete-user", password="test-password")
        self.movie_item = Item.objects.create(
            media_id="delete-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Delete Movie",
        )
        self.untracked_item = Item.objects.create(
            media_id="delete-untracked",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Untracked Movie",
        )
        self.show_item = Item.objects.create(
            media_id="delete-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Delete Show",
        )
        Movie.objects.create(
            item=self.movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        Movie.objects.create(
            item=self.movie_item,
            user=self.other,
            status=Status.PLANNING.value,
        )
        TV.objects.create(
            item=self.show_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )

    def _post(self, item_ids):
        # A plain dict with a list value, not a QueryDict: the test client's
        # multipart encoder iterates data.items(), and QueryDict.items()
        # yields only the last value per key, so every id but the last would
        # be dropped before the request was sent.
        payload = {"item_ids": [str(item_id) for item_id in item_ids]}
        return self.client.post(reverse("bulk_delete"), payload)

    def test_deletes_only_the_callers_trackers_and_keeps_catalogue_items(self):
        response = self._post(
            [self.movie_item.id, self.show_item.id, self.untracked_item.id, 999999],
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deleted"], 2)
        self.assertEqual(response.json()["skipped"], 2)
        self.assertFalse(Movie.objects.filter(item=self.movie_item, user=self.user).exists())
        self.assertFalse(TV.objects.filter(item=self.show_item, user=self.user).exists())
        # The shared catalogue item and the other user's tracker survive.
        self.assertTrue(Item.objects.filter(pk=self.movie_item.pk).exists())
        self.assertTrue(Movie.objects.filter(item=self.movie_item, user=self.other).exists())

    def test_requires_at_least_one_item(self):
        response = self.client.post(reverse("bulk_delete"), {"item_ids": ""})

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])


class MediaListBulkIdsViewTests(TestCase):
    """Test the ids behind the list filters used by Select all matching."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="bulk-ids-user",
            password="test-password",
        )
        self.client.login(username="bulk-ids-user", password="test-password")
        self.planned = Item.objects.create(
            media_id="planned-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Planned Movie",
        )
        self.completed = Item.objects.create(
            media_id="completed-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Completed Movie",
        )
        Movie.objects.create(
            item=self.planned,
            user=self.user,
            status=Status.PLANNING.value,
        )
        Movie.objects.create(
            item=self.completed,
            user=self.user,
            status=Status.COMPLETED.value,
        )

    def test_library_page_passes_the_bulk_delete_url(self):
        response = self.client.get(reverse("medialist", args=[MediaTypes.MOVIE.value]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["bulk_action_data"]["deleteUrl"],
            reverse("bulk_delete"),
        )

    def test_returns_only_items_matching_the_requested_status(self):
        response = self.client.get(
            reverse("medialist", args=[MediaTypes.MOVIE.value]),
            {"bulk_ids": "1", "status": Status.PLANNING.value},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["item_ids"], [self.planned.id])


class BulkCollectionViewTests(TestCase):
    """Test idempotent item-based collection quick-adds."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="bulk-collection-user",
            password="test-password",
        )
        self.client.login(
            username="bulk-collection-user",
            password="test-password",
        )
        self.movie = Item.objects.create(
            media_id="collection-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Collection Movie",
        )
        self.show = Item.objects.create(
            media_id="collection-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Collection Show",
        )
        for episode_number in (1, 2):
            Item.objects.create(
                media_id=self.show.media_id,
                source=self.show.source,
                media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=episode_number,
                title=f"Episode {episode_number}",
            )

    def _post(self, item_ids):
        # A plain dict with a list value, not a QueryDict: the test client's
        # multipart encoder iterates data.items(), and QueryDict.items()
        # yields only the last value per key, so every id but the last would
        # be dropped before the request was sent.
        payload = {"item_ids": [str(item_id) for item_id in item_ids]}
        return self.client.post(reverse("bulk_collection_quick_add"), payload)

    def test_creates_ordinary_and_expanded_entries_idempotently(self):
        response = self._post([self.movie.id, self.show.id, 999999])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["created"], 3)
        self.assertEqual(response.json()["skipped"], 1)
        self.assertEqual(CollectionEntry.objects.filter(user=self.user).count(), 3)

        response = self._post([self.movie.id, self.show.id, 999999])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["created"], 0)
        self.assertEqual(response.json()["already_present"], 3)
        self.assertEqual(response.json()["skipped"], 1)
