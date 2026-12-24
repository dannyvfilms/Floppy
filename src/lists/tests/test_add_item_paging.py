"""The add-title search on a list can reach every page of results (#2468)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from app.helpers import format_search_response
from app.models import MediaTypes, Sources
from lists.models import CustomList


class TotalPagesTests(SimpleTestCase):
    """An exact multiple must not promise an empty last page."""

    def test_total_pages(self):
        for total, expected in ((0, 1), (1, 1), (20, 1), (21, 2), (40, 2)):
            with self.subTest(total=total):
                response = format_search_response(1, 20, total, [])
                self.assertEqual(response["total_pages"], expected)


class ListSearchPagingTests(TestCase):
    """Both list searches: the owner's add page and the visitor's suggestion page."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", password="pw-12345")
        self.client.force_login(self.user)
        self.custom_list = CustomList.objects.create(
            name="Films",
            owner=self.user,
            visibility="public",
            allow_recommendations=True,
        )

    def _search(self, name, page, total_results=60, **params):
        results = [
            {
                "media_id": "1",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Match",
                "image": "",
            }
        ]
        data = format_search_response(page, 20, total_results, results)
        with patch("app.providers.services.search", return_value=data) as search:
            response = self.client.get(
                reverse(name, args=[self.custom_list.id]),
                {"q": "star & co", "media_type": "movie", "page": page, **params},
            )
        return response, search

    def test_the_last_card_asks_for_the_next_page(self):
        for name in ("list_add_item_search", "recommend_search"):
            with self.subTest(name=name):
                response, _ = self._search(name, 1)
                self.assertContains(response, "revealed threshold:200px once")
                self.assertContains(
                    response, "q=star+%26+co&amp;media_type=movie&amp;page=2&amp;more=1"
                )

    def test_a_later_page_is_only_its_cards(self):
        for name in ("list_add_item_search", "recommend_search"):
            with self.subTest(name=name):
                response, search = self._search(name, 2, more=1)
                self.assertEqual(search.call_args.args[2], 2)
                self.assertContains(response, "data-search-result")
                self.assertContains(response, "page=3&amp;more=1")
                self.assertNotContains(response, 'loading-indicator" class')

    def test_the_last_page_asks_for_nothing(self):
        for name in ("list_add_item_search", "recommend_search"):
            with self.subTest(name=name):
                response, _ = self._search(name, 3, more=1)
                self.assertNotContains(response, "revealed")

    def test_a_later_page_that_fails_can_be_asked_again(self):
        for name in ("list_add_item_search", "recommend_search"):
            with (
                self.subTest(name=name),
                patch("app.providers.services.search", side_effect=RuntimeError("down")),
            ):
                response = self.client.get(
                    reverse(name, args=[self.custom_list.id]),
                    {"q": "star", "media_type": "movie", "page": 2, "more": 1},
                )
                self.assertContains(response, "Try again")
                self.assertContains(response, "page=2&amp;more=1")

    def test_a_page_below_one_is_the_first_page(self):
        _, search = self._search("list_add_item_search", -4)
        self.assertEqual(search.call_args.args[2], 1)
