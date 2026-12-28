"""Saved default sorts for list detail pages (#1761).

Browsing a sort is transient; only the explicit save actions persist —
for one list, for all lists, or clearing an override back to the global.
"""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from app.models import Item, MediaTypes, Sources
from lists.models import CustomList, CustomListItem
from users.models import UserListSortPreference


class ListSortPreferenceTests(TestCase):
    """Web behaviour of the saved list sort defaults."""

    def setUp(self):
        """Create a user, a second user, and two owned lists."""
        self.user = get_user_model().objects.create_user(
            username="sorter", password="12345"
        )
        self.other = get_user_model().objects.create_user(
            username="other", password="12345"
        )
        self.list1 = CustomList.objects.create(name="One", owner=self.user)
        self.list2 = CustomList.objects.create(name="Two", owner=self.user)
        for title, media_id in (("Beta", "1"), ("Alpha", "2")):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=title,
            )
            CustomListItem.objects.create(custom_list=self.list1, item=item)
        self.client.force_login(self.user)

    def detail_url(self, custom_list, query=""):
        return reverse("list_detail", args=[custom_list.public_reference]) + query

    def save_url(self, custom_list):
        return reverse("list_sort_default", args=[custom_list.id])

    def save(self, custom_list, **payload):
        return self.client.post(
            self.save_url(custom_list),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def current(self, custom_list, query=""):
        response = self.client.get(self.detail_url(custom_list, query))
        self.assertEqual(response.status_code, 200)
        return response

    def test_browsing_a_sort_does_not_rewrite_the_saved_default(self):
        """An explicit ?sort= changes this view only (#1761)."""
        response = self.current(self.list1, "?sort=title&direction=asc")
        self.assertEqual(response.context["current_sort"], "title")
        self.assertEqual(response.context["current_direction"], "asc")

        self.user.refresh_from_db()
        self.assertEqual(self.user.list_detail_sort, "date_added")
        self.assertEqual(self.user.list_detail_direction, "")
        self.assertFalse(
            UserListSortPreference.objects.filter(user=self.user).exists()
        )
        # The saved state still reports the untouched global default.
        state = response.context["sort_default_state"]
        self.assertEqual(state["source"], "global")
        self.assertEqual(state["effective"], {"sort": "date_added", "direction": "desc"})

    def test_global_save_applies_on_reopen_with_its_direction(self):
        """Saving for all lists makes every list open in that order."""
        response = self.save(
            self.list1, scope="global", sort="rating", direction="asc"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["global"], {"sort": "rating", "direction": "asc"})
        self.assertEqual(payload["source"], "global")

        self.user.refresh_from_db()
        self.assertEqual(self.user.list_detail_sort, "rating")
        self.assertEqual(self.user.list_detail_direction, "asc")

        for custom_list in (self.list1, self.list2):
            reopened = self.current(custom_list)
            self.assertEqual(reopened.context["current_sort"], "rating")
            self.assertEqual(reopened.context["current_direction"], "asc")

    def test_list_override_beats_global_and_clearing_inherits_again(self):
        """A per-list save wins on that list; clearing restores the global."""
        self.save(self.list1, scope="global", sort="release_date", direction="desc")
        self.save(self.list1, scope="list", sort="title", direction="asc")

        overridden = self.current(self.list1)
        self.assertEqual(overridden.context["current_sort"], "title")
        self.assertEqual(overridden.context["sort_default_state"]["source"], "list")

        inherited = self.current(self.list2)
        self.assertEqual(inherited.context["current_sort"], "release_date")
        self.assertEqual(inherited.context["current_direction"], "desc")

        self.save(self.list1, scope="clear")
        cleared = self.current(self.list1)
        self.assertEqual(cleared.context["current_sort"], "release_date")
        self.assertIsNone(cleared.context["sort_default_state"]["override"])

    def test_preexisting_global_sort_derives_its_direction(self):
        """Users saved before directions existed keep their sort default."""
        self.user.list_detail_sort = "release_date"
        self.user.save(update_fields=["list_detail_sort"])

        response = self.current(self.list1)
        self.assertEqual(response.context["current_sort"], "release_date")
        self.assertEqual(response.context["current_direction"], "asc")

    def test_explicit_url_beats_saved_and_direction_alone_applies(self):
        """A URL sort wins over the saved order; ?direction= flips it only."""
        self.save(self.list1, scope="list", sort="title", direction="asc")

        explicit = self.current(self.list1, "?sort=date_added")
        self.assertEqual(explicit.context["current_sort"], "date_added")
        self.assertEqual(explicit.context["current_direction"], "desc")

        flipped = self.current(self.list1, "?direction=desc")
        self.assertEqual(flipped.context["current_sort"], "title")
        self.assertEqual(flipped.context["current_direction"], "desc")

    def test_two_users_keep_independent_overrides_on_a_shared_list(self):
        """Overrides are personal to the viewing user, not the list."""
        self.list1.viewers.add(self.other)
        self.save(self.list1, scope="list", sort="title", direction="asc")

        self.client.force_login(self.other)
        self.save(self.list1, scope="list", sort="rating", direction="desc")
        other_view = self.current(self.list1)
        self.assertEqual(other_view.context["current_sort"], "rating")

        self.client.force_login(self.user)
        own_view = self.current(self.list1)
        self.assertEqual(own_view.context["current_sort"], "title")

        self.save(self.list1, scope="clear")
        self.assertTrue(
            UserListSortPreference.objects.filter(
                user=self.other, custom_list=self.list1
            ).exists()
        )

    def test_invalid_and_forbidden_saves_are_rejected(self):
        """Bad sorts/scopes fail; private lists of others are not found."""
        self.assertEqual(
            self.save(self.list1, scope="list", sort="bogus", direction="asc").status_code,
            400,
        )
        self.assertEqual(
            self.save(self.list1, scope="bogus", sort="title", direction="asc").status_code,
            400,
        )
        self.assertFalse(
            UserListSortPreference.objects.filter(user=self.user).exists()
        )

        self.client.force_login(self.other)
        response = self.save(self.list1, scope="list", sort="title", direction="asc")
        self.assertEqual(response.status_code, 404)

    def test_anonymous_viewer_gets_the_fallback_and_no_state(self):
        """Signed-out visitors keep the old behaviour, with nothing to save."""
        self.list1.visibility = "public"
        self.list1.save(update_fields=["visibility"])
        self.client.logout()

        response = self.current(self.list1)
        self.assertEqual(response.context["current_sort"], "date_added")
        self.assertIsNone(response.context["sort_default_state"])

    def test_smart_list_rule_is_the_default_until_overridden(self):
        """Smart rule order outranks the global; editing rules ignores both."""
        smart_list = CustomList.objects.create(
            name="Smart",
            owner=self.user,
            is_smart=True,
            smart_media_types=[MediaTypes.MOVIE.value],
            smart_filters={"status": "all", "sort": "title", "sort_direction": "asc"},
        )
        self.save(self.list1, scope="global", sort="rating", direction="desc")

        browsing = self.current(smart_list)
        self.assertEqual(browsing.context["current_sort"], "title")
        self.assertEqual(browsing.context["current_direction"], "asc")
        self.assertEqual(browsing.context["sort_default_state"]["source"], "smart_rule")

        self.save(smart_list, scope="list", sort="rating", direction="desc")
        overridden = self.current(smart_list)
        self.assertEqual(overridden.context["current_sort"], "rating")

        editing = self.current(smart_list, "?edit_smart_rules=1")
        self.assertEqual(editing.context["current_sort"], "title")
        self.assertIsNone(editing.context["sort_default_state"])
        smart_list.refresh_from_db()
        self.assertEqual(smart_list.smart_filters["sort"], "title")


class ListRatingSortTests(TestCase):
    """Lists sort by audience or critic score, unrated titles last (#2671)."""

    def setUp(self):
        """Create a list with a low, a high and an unrated title."""
        self.user = get_user_model().objects.create_user(
            username="critic", password="12345"
        )
        self.list = CustomList.objects.create(name="Rated", owner=self.user)
        for title, media_id, rating in (
            ("Low", "1", 5.0),
            ("Unrated", "2", None),
            ("High", "3", 9.0),
        ):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                title=title,
                provider_rating=rating,
            )
            CustomListItem.objects.create(custom_list=self.list, item=item)
        self.client.force_login(self.user)

    def page_titles(self, query):
        url = reverse("list_detail", args=[self.list.public_reference])
        response = self.client.get(url + query)
        return response, [item.title for item in response.context["items"]]

    def test_list_page_offers_and_applies_audience_rating(self):
        """The menu lists Audience Rating and it orders highest first."""
        response, titles = self.page_titles("?sort=audience_rating")
        self.assertIn(
            "audience_rating", [value for value, _ in response.context["sort_choices"]]
        )
        self.assertEqual(response.context["current_direction"], "desc")
        self.assertEqual(titles, ["High", "Low", "Unrated"])

        _, titles = self.page_titles("?sort=audience_rating&direction=asc")
        self.assertEqual(titles, ["Low", "High", "Unrated"])

    def test_audience_rating_can_be_saved_as_the_default(self):
        """The saved default passes the database constraint and applies."""
        response = self.client.post(
            reverse("list_sort_default", args=[self.list.id]),
            data=json.dumps(
                {"scope": "list", "sort": "audience_rating", "direction": "desc"}
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        response, titles = self.page_titles("")
        self.assertEqual(response.context["current_sort"], "audience_rating")
        self.assertEqual(titles, ["High", "Low", "Unrated"])

    def test_api_list_items_sort_by_audience_rating(self):
        """The phone app's sort keeps unrated titles last both ways."""
        token = self.user.token
        for direction, expected in (
            ("desc", ["High", "Low", "Unrated"]),
            ("asc", ["Low", "High", "Unrated"]),
        ):
            response = self.client.get(
                f"/api/v1/lists/{self.list.id}/?sort=audience_rating_{direction}",
                HTTP_AUTHORIZATION=f"Bearer {token}",
            )
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(
                [row["item"]["title"] for row in response.json()["items"]["results"]],
                expected,
            )

    def test_games_keep_critic_and_audience_scores_apart(self):
        """A game's critic and audience sorts use different numbers."""
        CustomListItem.objects.filter(custom_list=self.list).delete()
        for title, media_id, critic, users in (
            ("Loved by critics", "11", 9.0, 5.0),
            ("Loved by players", "12", 6.0, 8.0),
        ):
            item = Item.objects.create(
                media_id=media_id,
                source=Sources.IGDB.value,
                media_type=MediaTypes.GAME.value,
                title=title,
                provider_rating=critic,
                igdb_user_rating=users,
            )
            CustomListItem.objects.create(custom_list=self.list, item=item)

        response, titles = self.page_titles("?sort=critic_rating")
        self.assertIn(
            "critic_rating", [value for value, _ in response.context["sort_choices"]]
        )
        self.assertEqual(titles, ["Loved by critics", "Loved by players"])
        _, titles = self.page_titles("?sort=audience_rating")
        self.assertEqual(titles, ["Loved by players", "Loved by critics"])

    def test_shows_sort_by_their_tomatometer(self):
        """A show's critic order comes from the stored Tomatometer."""
        Item.objects.filter(title="Low").update(rt_tomatometer=95)
        Item.objects.filter(title="High").update(rt_tomatometer=40)

        response, titles = self.page_titles("?sort=critic_rating")

        self.assertIn(
            "critic_rating", [value for value, _ in response.context["sort_choices"]]
        )
        self.assertEqual(titles, ["Low", "High", "Unrated"])

    @override_settings(ROTTEN_TOMATOES=False)
    def test_critic_rating_is_not_offered_without_a_critic_source(self):
        """With Rotten Tomatoes off, shows have no critic score to sort by."""
        response, _ = self.page_titles("")
        self.assertNotIn(
            "critic_rating", [value for value, _ in response.context["sort_choices"]]
        )

    def test_visual_novel_scores_are_audience_scores(self):
        """VNDB publishes a player average, so it is never a critic score."""
        item = Item.objects.create(
            media_id="v1",
            source=Sources.VNDB.value,
            media_type=MediaTypes.GAME.value,
            title="Novel",
            provider_rating=7.5,
        )
        self.assertEqual(item.audience_rating, 7.5)
        self.assertIsNone(item.critic_rating)
