from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from app.models import Item, MediaTypes, Movie, Sources, Status
from lists.models import CustomList, CustomListItem


class ListSharingTest(TestCase):
    """Read-only sharing to installed users and link-only (unlisted) lists."""

    def setUp(self):
        """Create an owner, collaborator, viewer and outsider with one list."""
        users = get_user_model()
        self.owner = users.objects.create_user(username="owner", password="12345")
        self.collaborator = users.objects.create_user(
            username="collaborator",
            password="12345",
        )
        self.viewer = users.objects.create_user(username="viewer", password="12345")
        self.outsider = users.objects.create_user(username="outsider", password="12345")

        self.custom_list = CustomList.objects.create(name="Planning", owner=self.owner)
        self.custom_list.collaborators.add(self.collaborator)
        self.custom_list.viewers.add(self.viewer)

        self.item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Shared Movie",
        )
        CustomListItem.objects.create(custom_list=self.custom_list, item=self.item)

    def test_viewer_can_view_but_not_edit(self):
        """A viewer reads everything but has no write permission."""
        self.assertTrue(self.custom_list.user_can_view(self.viewer))
        self.assertFalse(self.custom_list.user_can_edit(self.viewer))
        self.assertEqual(self.custom_list.user_role(self.viewer), "Viewer")

    def test_viewer_sees_the_list_on_the_lists_page_as_read_only(self):
        """The viewer's Lists hub includes the shared list and says view only."""
        self.client.login(username="viewer", password="12345")
        response = self.client.get(reverse("lists"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Planning")
        # The card reads this line from its JSON props, where the middle dot is escaped.
        self.assertContains(response, "Shared with you \\u00b7 view only")

    def test_viewer_opens_the_list_without_edit_controls(self):
        """The detail page renders for a viewer without add or edit actions."""
        self.client.login(username="viewer", password="12345")
        response = self.client.get(
            reverse("list_detail", args=[self.custom_list.id]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Shared Movie")
        self.assertNotContains(response, "Add Item")
        self.assertNotContains(response, "Edit List")

    def test_api_says_who_can_add_to_each_list(self):
        """The apps' Add to list pickers drop lists the server marks read-only."""
        for username, expected in (
            ("owner", True),
            ("collaborator", True),
            ("viewer", False),
        ):
            user = get_user_model().objects.get(username=username)
            response = self.client.get(
                reverse("api_lists"),
                headers={"Authorization": f"Bearer {user.token}"},
            )
            entry = next(
                entry
                for entry in response.json()["results"]
                if entry["id"] == self.custom_list.id
            )
            self.assertIs(entry["can_edit"], expected, username)

    def test_viewer_cannot_change_list_membership(self):
        """A viewer posting to a write endpoint is rejected."""
        self.client.login(username="viewer", password="12345")
        response = self.client.post(
            reverse("list_item_toggle"),
            {
                "item_id": self.item.id,
                "custom_list_id": self.custom_list.id,
                "format": "json",
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.custom_list.items.filter(id=self.item.id).exists())

    def test_viewer_cannot_edit_list_metadata(self):
        """The edit action rejects a viewer instead of silently redirecting."""
        self.client.login(username="viewer", password="12345")
        response = self.client.post(
            reverse("list_edit"),
            {"list_id": self.custom_list.id, "name": "Renamed"},
        )

        self.assertEqual(response.status_code, 403)
        self.custom_list.refresh_from_db()
        self.assertEqual(self.custom_list.name, "Planning")

    def test_viewer_cannot_reach_add_or_reorder_endpoints(self):
        """Read-only access is enforced server-side beyond the hidden controls."""
        self.client.login(username="viewer", password="12345")
        self.assertEqual(
            self.client.get(
                reverse("list_add_item", args=[self.custom_list.id]),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("list_reorder_all", args=[self.custom_list.id]),
                {"item_ids[]": [self.item.id]},
            ).status_code,
            403,
        )

    def test_outsider_still_gets_404_for_private_list(self):
        """A user without any access cannot tell the private list exists."""
        self.client.login(username="outsider", password="12345")
        response = self.client.get(
            reverse("list_detail", args=[self.custom_list.id]),
        )

        self.assertEqual(response.status_code, 404)


    def test_viewer_sees_a_smart_lists_recomputed_contents(self):
        """Viewers read the owner's smart-list evaluation, not an empty shell."""
        smart_list = CustomList.objects.create(
            name="Owner Completed",
            owner=self.owner,
            is_smart=True,
            smart_media_types=[MediaTypes.MOVIE.value],
            smart_filters={"status": ["Completed"]},
        )
        smart_list.viewers.add(self.viewer)
        watched = Item.objects.create(
            media_id="550",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Completed Smart Movie",
        )
        Movie.objects.create(item=watched, user=self.owner, status=Status.COMPLETED.value)

        self.client.login(username="viewer", password="12345")
        response = self.client.get(
            reverse("list_detail", args=[smart_list.id]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Completed Smart Movie")
        self.assertNotContains(response, "Add Item")


class UnlistedListTest(TestCase):
    """Unlisted lists are reachable by link but absent from the public profile."""

    def setUp(self):
        """Create an unlisted list with a slug and one item."""
        self.owner = get_user_model().objects.create_user(
            username="owner",
            password="12345",
        )
        self.custom_list = CustomList.objects.create(
            name="Secret Planning",
            owner=self.owner,
            visibility="unlisted",
            public_slug="secret-planning",
        )
        self.item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Secret Movie",
        )
        CustomListItem.objects.create(custom_list=self.custom_list, item=self.item)

    def test_anonymous_visitor_can_open_an_unlisted_list_by_slug(self):
        """The custom link opens without authentication."""
        response = self.client.get(
            reverse("list_detail", args=["secret-planning"]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Secret Movie")

    def test_unlisted_list_is_omitted_from_the_public_profile(self):
        """Being link-visible does not add the list to the profile listing."""
        response = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Secret Planning")

    def test_unlisted_list_exposes_link_feeds(self):
        """RSS and automation links work for unlisted lists."""
        rss = self.client.get(reverse("list_rss", args=["secret-planning"]))
        radarr = self.client.get(
            reverse("list_json", args=["secret-planning"]) + "?arr=radarr",
        )

        self.assertEqual(rss.status_code, 200)
        self.assertEqual(radarr.status_code, 200)

    def test_owner_sees_unlisted_state(self):
        """The list header names the visibility instead of calling it public."""
        self.client.login(username="owner", password="12345")
        response = self.client.get(
            reverse("list_detail", args=["secret-planning"]),
        )

        self.assertContains(response, "Unlisted")


class UnlistedLinkTest(TestCase):
    """Only its private link opens an unlisted list, never its number."""

    def setUp(self):
        """Create an unlisted list without a chosen link, and people around it."""
        users = get_user_model()
        self.owner, self.viewer, self.outsider = (
            users.objects.create_user(username=name, password="12345")
            for name in ("owner", "viewer", "outsider")
        )
        self.custom_list = CustomList.objects.create(
            name="Surprise Party", owner=self.owner, visibility="unlisted",
        )
        self.custom_list.viewers.add(self.viewer)
        self.item = Item.objects.create(
            media_id="238", source="tmdb", media_type="movie", title="Party Film",
        )
        CustomListItem.objects.create(custom_list=self.custom_list, item=self.item)

    def addresses(self, reference):
        """Return every read-only address of the list page and its links."""
        return [
            reverse("list_detail", args=[reference]),
            reverse("list_rss", args=[reference]),
            reverse("list_json", args=[reference]) + "?arr=radarr",
            reverse("list_export_csv", args=[reference]),
        ]

    def test_a_link_is_made_and_kept(self):
        """The link is long, random and stable; clearing it makes a new one."""
        first = self.custom_list.public_slug
        other = CustomList.objects.create(
            name="Surprise Party", owner=self.owner, visibility="unlisted",
        )
        self.assertGreaterEqual(len(first), 32)
        self.assertNotEqual(first, other.public_slug)

        self.custom_list.save()
        self.assertEqual(self.custom_list.public_slug, first)
        self.custom_list.public_slug = ""
        self.custom_list.save(update_fields=["name"])
        self.custom_list.refresh_from_db()
        self.assertGreaterEqual(len(self.custom_list.public_slug), 32)
        self.assertNotEqual(self.custom_list.public_slug, first)

    def test_other_lists_get_no_link_of_their_own(self):
        """Public and private lists keep an empty custom link."""
        for visibility in ("public", "private"):
            made = CustomList.objects.create(
                name="Plain", owner=self.owner, visibility=visibility,
            )
            self.assertEqual(made.public_slug, "")

    def test_the_number_does_not_open_it_for_others(self):
        """Signed in or not, someone else gets the answer for a missing list."""
        people = Client(), Client()
        people[1].force_login(self.outsider)
        for client in people:
            for url in self.addresses(self.custom_list.pk):
                with self.subTest(url=url):
                    response = client.get(url)
                    self.assertEqual(response.status_code, 404)
                    self.assertNotIn(b"Surprise Party", response.content)

    def test_the_link_opens_it_for_anyone(self):
        """The private link keeps working on the page and everything it offers."""
        people = Client(), Client()
        people[1].force_login(self.outsider)
        for client in people:
            for url in self.addresses(self.custom_list.public_slug):
                with self.subTest(url=url):
                    self.assertEqual(client.get(url).status_code, 200)

    def test_a_signed_in_visitor_can_still_arrange_the_page(self):
        """Sort and column choices, and the tier picture, use the link too."""
        self.client.force_login(self.outsider)
        for reference, status in ((self.custom_list.public_slug, 200), (self.custom_list.pk, 404)):
            tiers = self.client.get(reverse("list_tier_export", args=[reference]))
            self.assertEqual(tiers.status_code, status)
        for name, data in (
            ("list_sort_default", {"scope": "list", "sort": "title", "direction": "asc"}),
            ("list_detail_columns", {"order": "[]", "hidden": "[]"}),
        ):
            with self.subTest(name=name):
                by_link = reverse(name, args=[self.custom_list.public_slug])
                by_number = reverse(name, args=[self.custom_list.pk])
                page = self.client.get(
                    self.custom_list.get_absolute_url() + "?layout=table",
                )
                self.assertContains(page, by_link)
                self.assertNotContains(page, by_number)
                self.assertLess(self.client.post(by_link, data).status_code, 400)
                self.assertEqual(self.client.post(by_number, data).status_code, 404)

    def test_the_number_sends_its_own_people_to_the_link(self):
        """An address the owner copies from the browser is one others can open."""
        for user in (self.owner, self.viewer):
            self.client.force_login(user)
            response = self.client.get(
                reverse("list_detail", args=[self.custom_list.pk]) + "?layout=table",
            )
            self.assertRedirects(
                response, self.custom_list.get_absolute_url() + "?layout=table",
            )

    def test_api_answers_only_its_own_people(self):
        """The apps address lists by number, which opens it for members only."""
        paths = ("", "items/", "tiers/", "sort-default/")
        for user, allowed in ((self.outsider, False), (self.viewer, True), (self.owner, True)):
            client = Client(headers={"Authorization": f"Bearer {user.token}"})
            client.force_login(user)
            for path in paths:
                with self.subTest(user=user.username, path=path):
                    response = client.get(f"/api/v1/lists/{self.custom_list.pk}/{path}")
                    self.assertEqual(response.status_code == 200, allowed)
                    if not allowed:
                        self.assertNotIn(b"Surprise Party", response.content)

    def test_a_public_list_still_opens_by_number(self):
        """Public lists are listed on a profile, so their number stays valid."""
        self.custom_list.visibility = "public"
        self.custom_list.save()
        for url in self.addresses(self.custom_list.pk):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_upgrade_gives_existing_unlisted_lists_a_link(self):
        """Lists from before this rule get a link; chosen links are kept."""
        chosen = CustomList.objects.create(
            name="Chosen", owner=self.owner, visibility="unlisted", public_slug="chosen",
        )
        private = CustomList.objects.create(name="Private", owner=self.owner)
        CustomList.objects.filter(pk=self.custom_list.pk).update(public_slug="")

        migration = import_module("lists.migrations.0023_unlisted_list_links")
        migration.give_links(apps, None)

        for row in (self.custom_list, chosen, private):
            row.refresh_from_db()
        self.assertGreaterEqual(len(self.custom_list.public_slug), 32)
        self.assertEqual(chosen.public_slug, "chosen")
        self.assertEqual(private.public_slug, "")


class ListViewerManagerTest(TestCase):
    """The list browser resolves lists shared with a viewer."""

    def test_get_user_lists_includes_viewer_lists_but_not_for_editing(self):
        """Viewers see shared lists; the editable set stays owner/collaborator."""
        users = get_user_model()
        owner = users.objects.create_user(username="owner2", password="12345")
        viewer = users.objects.create_user(username="viewer2", password="12345")
        shared = CustomList.objects.create(name="Shared", owner=owner)
        shared.viewers.add(viewer)

        self.assertIn(shared, CustomList.objects.get_user_lists(viewer))
        self.assertNotIn(shared, CustomList.objects.get_editable_lists(viewer))
