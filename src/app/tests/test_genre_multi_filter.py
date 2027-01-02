"""Several genres can be picked at once: Any, All or Not (issue 2770)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.genre_filter import genre_values, genres_match
from app.models import Item, MediaTypes, Movie, Sources, Status
from lists.models import CustomList
from lists.smart_rules import normalize_rule_payload

TITLES = {"Both": ["Drama", "Comedy"], "Drama": ["Drama"], "Comedy": ["Comedy"], "None": []}


class GenreMultiFilterTests(TestCase):
    """The media list, smart rules and list pages agree on the selection."""

    def setUp(self):
        """Track one movie per genre combination."""
        self.user = get_user_model().objects.create_user("genres", password="x")
        self.client.force_login(self.user)
        for index, (title, genres) in enumerate(TITLES.items()):
            item = Item.objects.create(
                media_id=str(index),
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title=title,
                genres=genres,
            )
            Movie.objects.create(item=item, user=self.user, status=Status.COMPLETED.value)

    def _titles(self, query):
        response = self.client.get(
            reverse("medialist", args=[MediaTypes.MOVIE.value]),
            {"status": "All", **query},
        )
        self.assertEqual(response.status_code, 200)
        return {entry.item.title for entry in response.context["media_list"]}

    def test_media_list_modes(self):
        """Any is the default; All and Not narrow as named."""
        both = ["Drama", "Comedy"]
        self.assertEqual(self._titles({"genre": both}), {"Both", "Drama", "Comedy"})
        self.assertEqual(self._titles({"genre": both, "genre_mode": "and"}), {"Both"})
        self.assertEqual(self._titles({"genre": both, "genre_mode": "not"}), {"None"})
        self.assertEqual(self._titles({"genre": "Drama"}), {"Both", "Drama"})
        self.assertEqual(self._titles({"genre": ""}), set(TITLES))

    def test_smart_list_rules(self):
        """A saved rule accepts one old string or a list."""
        for stored, mode, expected in (
            ("Drama", "or", {"Both", "Drama"}),
            (["Drama", "Comedy"], "or", {"Both", "Drama", "Comedy"}),
            (["Drama", "Comedy"], "and", {"Both"}),
            (["Drama", "Comedy"], "not", {"None"}),
        ):
            smart_list = CustomList.objects.create(
                name="s",
                owner=self.user,
                is_smart=True,
                smart_media_types=[MediaTypes.MOVIE.value],
                smart_filters={"genre": stored, "genre_mode": mode},
            )
            smart_list.sync_smart_items()
            self.assertEqual(
                set(smart_list.items.values_list("title", flat=True)), expected
            )

    def test_rule_payload_and_python_match(self):
        """Names are never split on commas and Python matches like SQL."""
        rules = normalize_rule_payload(
            {"genre": ["Drama", "drama", "", "A, B"]}, self.user
        )
        self.assertEqual(rules["genre"], ["Drama", "A, B"])
        self.assertEqual(genre_values("A, B"), ("A, B",))
        self.assertTrue(genres_match(["drama"], ["Drama", "Comedy"]))
        self.assertFalse(genres_match(["drama"], ["Drama", "Comedy"], "and"))
        self.assertFalse(genres_match(["drama"], ["Drama"], "not"))
