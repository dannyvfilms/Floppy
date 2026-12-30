"""Sync Metadata on a list refreshes every title in it (#2468)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import Item, MediaTypes, Sources
from app.providers.services import ProviderAPIError
from lists import metadata_refresh
from lists.models import CustomList, CustomListItem

FETCH = "app.services.metadata_sync.services.get_media_metadata"


def _metadata(media_type, media_id, source, *args, **kwargs):
    return {
        "title": f"New {media_id}",
        "original_title": f"New {media_id}",
        "localized_title": f"New {media_id}",
        "image": f"https://example.com/new-{media_id}.jpg",
        "genres": [],
        "details": {},
    }


class ListMetadataRefreshTests(TestCase):
    """The web button, the API and the background work."""

    def setUp(self):
        cache.clear()
        users = get_user_model().objects
        self.user = users.create_user("owner", password="pw-12345")
        self.viewer = users.create_user("viewer", password="pw-12345")
        self.client.force_login(self.user)
        self.custom_list = CustomList.objects.create(name="Books", owner=self.user)
        self.custom_list.viewers.add(self.viewer)
        self.url = reverse("list_refresh_metadata", args=[self.custom_list.id])
        self.api_url = reverse("api_list_metadata_sync", args=[self.custom_list.id])
        patcher = patch.object(Item, "fetch_releases")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _add(self, media_id, source=Sources.OPENLIBRARY.value, **fields):
        item = Item.objects.create(
            media_id=str(media_id),
            source=source,
            media_type=MediaTypes.BOOK.value,
            title=f"Old {media_id}",
            image="https://example.com/old.jpg",
            **fields,
        )
        CustomListItem.objects.create(custom_list=self.custom_list, item=item)
        return item

    def test_every_title_is_refreshed_across_batches(self):
        for number in range(5):
            self._add(number)
        manual = self._add("own", Sources.MANUAL.value)
        with (
            patch.object(metadata_refresh, "BATCH_SIZE", 2),
            patch(FETCH, side_effect=_metadata),
            self.assertLogs("floppy.progress", "INFO") as logs,
        ):
            self.client.post(self.url)
        titles = set(
            Item.objects.exclude(pk=manual.pk).values_list("title", flat=True)
        )
        self.assertEqual(titles, {f"New {number}" for number in range(5)})
        manual.refresh_from_db()
        self.assertEqual(manual.title, "Old own")
        self.assertIn("list_metadata_refresh_started", "".join(logs.output))
        self.assertIn("done=5 failed=0", "".join(logs.output))
        self.assertIsNone(metadata_refresh.refresh_state(self.custom_list.pk))

    def test_one_failing_title_does_not_stop_the_rest(self):
        self._add(1)
        self._add(2)

        def fetch(media_type, media_id, source, *args, **kwargs):
            if media_id == "1":
                raise ProviderAPIError(source, Exception("down"))
            return _metadata(media_type, media_id, source)

        with patch(FETCH, side_effect=fetch):
            self.client.post(self.url)
        self.assertEqual(
            set(Item.objects.values_list("title", flat=True)), {"Old 1", "New 2"}
        )

    def test_an_uploaded_cover_and_a_locked_field_survive(self):
        cover = "/covers/" + "a" * 64 + ".jpg"
        item = self._add(1)
        Item.objects.filter(pk=item.pk).update(image=cover)
        with patch(FETCH, side_effect=_metadata):
            self.client.post(self.url)
        item.refresh_from_db()
        self.assertEqual((item.title, item.image), ("New 1", cover))

    def test_a_second_press_reports_the_running_sync(self):
        self._add(1)
        with patch("lists.tasks.refresh_list_metadata_task.delay") as delay:
            first = self.client.post(self.api_url)
            second = self.client.post(self.api_url)
        self.assertEqual((first.status_code, second.status_code), (202, 200))
        self.assertEqual(delay.call_count, 1)
        self.assertEqual(second.json()["detail"], "Already syncing: 0 of 1 titles done.")

    def test_a_queue_that_is_down_can_be_tried_again(self):
        self._add(1)
        with patch(
            "lists.tasks.refresh_list_metadata_task.delay", side_effect=OSError("down")
        ):
            response = self.client.post(self.url, follow=True)
        self.assertContains(response, "The sync could not be queued.")
        self.assertIsNone(metadata_refresh.refresh_state(self.custom_list.pk))

    def test_a_list_of_manual_titles_has_nothing_to_sync(self):
        self._add("own", Sources.MANUAL.value)
        response = self.client.post(self.api_url)
        self.assertEqual(response.json()["detail"], "Nothing in this list can be synced.")

    def test_viewers_cannot_start_it(self):
        self._add(1)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.api_url).status_code, 403)

    def test_episodes_of_one_season_refresh_the_season_once(self):
        shared = {
            "media_id": "9",
            "source": Sources.TMDB.value,
            "season_number": 1,
            "image": "https://example.com/old.jpg",
        }
        season = Item.objects.create(
            media_type=MediaTypes.SEASON.value, title="Show", **shared
        )
        for number in (1, 2):
            episode = Item.objects.create(
                media_type=MediaTypes.EPISODE.value,
                title=f"Episode {number}",
                episode_number=number,
                **shared,
            )
            CustomListItem.objects.create(custom_list=self.custom_list, item=episode)

        def refresh(item, user):
            Item.objects.filter(pk=item.pk).update(metadata_refreshed_at=timezone.now())

        with patch.object(
            metadata_refresh, "refresh_item_metadata", side_effect=refresh
        ) as call:
            self.client.post(self.url)
        self.assertEqual([args.args[0] for args in call.call_args_list], [season])
