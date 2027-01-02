from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Item, MediaTypes, Sources, Tag
from lists.models import CustomList, CustomListItem, ListActivity, ListActivityType


class BulkListAddViewTests(TestCase):
    """Test bulk additions to editable manual lists."""

    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="bulk-list-owner",
            password="test-password",
        )
        self.collaborator = user_model.objects.create_user(
            username="bulk-list-collaborator",
            password="test-password",
        )
        self.outsider = user_model.objects.create_user(
            username="bulk-list-outsider",
            password="test-password",
        )
        self.custom_list = CustomList.objects.create(
            name="Bulk List",
            owner=self.owner,
        )
        self.custom_list.collaborators.add(self.collaborator)
        self.smart_list = CustomList.objects.create(
            name="Smart List",
            owner=self.owner,
            is_smart=True,
        )
        self.items = [
            Item.objects.create(
                media_id=f"bulk-list-{index}",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Bulk List Movie {index}",
            )
            for index in range(2)
        ]

    def _post(self, user, custom_list, item_ids):
        self.client.force_login(user)
        # A plain dict with a list value, not a QueryDict: the test client's
        # multipart encoder iterates data.items(), and QueryDict.items()
        # yields only the last value per key, so every id but the last would
        # be dropped before the request was sent.
        payload = {
            "item_ids": [str(item_id) for item_id in item_ids],
            "custom_list_id": str(custom_list.id),
        }
        return self.client.post(reverse("bulk_list_add"), payload)

    def test_owner_adds_items_once_and_records_activity_and_order(self):
        response = self._post(
            self.owner,
            self.custom_list,
            [item.id for item in self.items],
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["added"], 2)
        list_items = list(
            CustomListItem.objects.filter(custom_list=self.custom_list).order_by(
                "list_item_id",
            ),
        )
        self.assertEqual([entry.item_id for entry in list_items], [item.id for item in self.items])
        self.assertEqual(
            ListActivity.objects.filter(
                custom_list=self.custom_list,
                activity_type=ListActivityType.ITEM_ADDED,
            ).count(),
            2,
        )

        response = self._post(
            self.owner,
            self.custom_list,
            [item.id for item in self.items],
        )
        self.assertEqual(response.json()["added"], 0)
        self.assertEqual(response.json()["already_present"], 2)

    def test_collaborator_can_add_but_outsider_and_smart_list_cannot(self):
        response = self._post(self.collaborator, self.custom_list, [self.items[0].id])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            CustomListItem.objects.filter(
                custom_list=self.custom_list,
                item=self.items[0],
                added_by=self.collaborator,
            ).count(),
            1,
        )

        response = self._post(self.outsider, self.custom_list, [self.items[1].id])
        self.assertEqual(response.status_code, 404)

        response = self._post(self.owner, self.smart_list, [self.items[1].id])
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            CustomListItem.objects.filter(
                custom_list=self.smart_list,
                item=self.items[1],
            ).exists(),
        )


class BulkListRemoveViewTests(TestCase):
    """Test taking several items off an editable manual list."""

    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="bulk-remove-owner",
            password="test-password",
        )
        self.outsider = user_model.objects.create_user(
            username="bulk-remove-outsider",
            password="test-password",
        )
        self.custom_list = CustomList.objects.create(name="Keep", owner=self.owner)
        self.items = [
            Item.objects.create(
                media_id=f"bulk-remove-{index}",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Movie {index}",
            )
            for index in range(3)
        ]
        for item in self.items:
            CustomListItem.objects.create(custom_list=self.custom_list, item=item)

    def _post(self, user, item_ids, custom_list=None):
        self.client.force_login(user)
        return self.client.post(
            reverse("bulk_list_remove"),
            {
                "item_ids": ",".join(str(item_id) for item_id in item_ids),
                "custom_list_id": str((custom_list or self.custom_list).id),
            },
        )

    def test_removes_only_the_selected_items_and_records_activity(self):
        response = self._post(self.owner, [self.items[0].id, self.items[1].id])

        self.assertEqual(response.json()["removed"], 2)
        self.assertEqual(list(self.custom_list.items.all()), [self.items[2]])
        self.assertEqual(Item.objects.filter(pk__in=[i.pk for i in self.items]).count(), 3)
        self.assertEqual(
            ListActivity.objects.filter(
                activity_type=ListActivityType.ITEM_REMOVED,
            ).count(),
            2,
        )

    def test_refuses_outsiders_and_smart_lists(self):
        self.assertEqual(self._post(self.outsider, [self.items[0].id]).status_code, 404)
        smart = CustomList.objects.create(name="Smart", owner=self.owner, is_smart=True)
        self.assertEqual(
            self._post(self.owner, [self.items[0].id], smart).status_code,
            403,
        )
        self.assertEqual(self.custom_list.items.count(), 3)


class ListPageBulkActionDataTests(TestCase):
    """The list pages must hand the bulk-action controller a JSON object.

    A stray trailing comma once turned it into a one-item list, so the Select
    Items menus came up empty (no statuses, tags or lists, no endpoint URLs).
    """

    def setUp(self):
        self.owner = get_user_model().objects.create_user(
            username="bulk-data-owner",
            password="test-password",
        )
        self.client.force_login(self.owner)

    def _assert_bulk_data(self, custom_list, *, remove_url=""):
        response = self.client.get(
            reverse("list_detail", args=[custom_list.public_reference]),
        )
        self.assertEqual(response.status_code, 200)
        data = response.context["bulk_action_data"]
        self.assertIsInstance(data, dict)
        self.assertEqual(data["statusUrl"], reverse("bulk_status_update"))
        self.assertEqual(data["listUrl"], reverse("bulk_list_add"))
        self.assertEqual(data["collectionUrl"], reverse("bulk_collection_quick_add"))
        self.assertEqual(data["tagUrl"], reverse("tag_bulk_toggle"))
        # Bulk delete is a library action; list pages do not offer it.
        self.assertEqual(data["deleteUrl"], "")
        # Smart lists follow their rules, so only manual lists offer removal.
        self.assertEqual(data["removeUrl"], remove_url)
        self.assertTrue(data["csrfToken"])
        self.assertTrue(data["statuses"])
        self.assertEqual([entry["label"] for entry in data["lists"]], ["Target List"])
        self.assertEqual(data["tags"], ["favorite"])
        self.assertEqual(
            data["tagOptions"],
            [{"id": Tag.objects.get(user=self.owner, name="favorite").id, "name": "favorite", "count": 0,
              "displayName": "", "mediaTypes": []}],
        )

    def test_manual_and_smart_list_pages_pass_bulk_action_data(self):
        Tag.objects.create(user=self.owner, name="favorite")
        target = CustomList.objects.create(name="Target List", owner=self.owner)
        smart = CustomList.objects.create(
            name="Smart Page",
            owner=self.owner,
            is_smart=True,
        )
        self._assert_bulk_data(target, remove_url=reverse("bulk_list_remove"))
        self._assert_bulk_data(smart)


class ListSelectAllTests(TestCase):
    """"Select all matching" returns every list item the filters match."""

    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="select-all-owner",
            password="test-password",
        )
        self.viewer = user_model.objects.create_user(
            username="select-all-viewer",
            password="test-password",
        )
        self.custom_list = CustomList.objects.create(name="Long", owner=self.owner)
        self.custom_list.viewers.add(self.viewer)
        # More than one page (16) of the list.
        self.items = [
            Item.objects.create(
                media_id=f"select-all-{index}",
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"{'Alpha' if index < 3 else 'Beta'} {index}",
            )
            for index in range(20)
        ]
        for item in self.items:
            CustomListItem.objects.create(custom_list=self.custom_list, item=item)
        self.url = reverse("list_detail", args=[self.custom_list.public_reference])

    def test_page_offers_select_all(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.url)

        self.assertEqual(
            response.context["bulk_action_data"]["selectAllUrl"],
            f"{self.url}?bulk_ids=1",
        )

    def test_ids_span_every_page(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.url, {"bulk_ids": "1"})

        self.assertEqual(
            response.json()["item_ids"],
            sorted(item.id for item in self.items),
        )

    def test_ids_follow_the_search(self):
        self.client.force_login(self.owner)

        response = self.client.get(self.url, {"bulk_ids": "1", "q": "Alpha"})

        self.assertEqual(
            response.json()["item_ids"],
            sorted(item.id for item in self.items[:3]),
        )

    def test_smart_list_ids_span_every_page(self):
        smart_list = CustomList.objects.create(
            name="Smart",
            owner=self.owner,
            is_smart=True,
            smart_media_types=[MediaTypes.MOVIE.value],
            smart_filters={"list": [str(self.custom_list.id)]},
        )
        url = reverse("list_detail", args=[smart_list.public_reference])
        self.client.force_login(self.owner)
        page = self.client.get(url)

        response = self.client.get(url, {"bulk_ids": "1"})

        self.assertEqual(
            page.context["bulk_action_data"]["selectAllUrl"],
            f"{url}?bulk_ids=1",
        )
        self.assertEqual(len(response.json()["item_ids"]), 20)
        self.assertEqual(
            len(response.json()["item_ids"]),
            page.context["filtered_items_count"],
        )

    def test_viewer_gets_the_page_not_ids(self):
        self.client.force_login(self.viewer)

        response = self.client.get(self.url, {"bulk_ids": "1"})

        self.assertTemplateUsed(response, "lists/list_detail.html")
