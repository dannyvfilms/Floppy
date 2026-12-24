"""Free-text search ignores capitals and accents on every surface (#2468)."""

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from app.models import Item, MediaTypes, Movie, Sources, Status
from app.text_search import fold_text
from lists.models import CustomList, CustomListItem

SPELLINGS = ("ultima", "Ultima", "última", "Última", "ÚLTIMA OPORTUNIDAD")


class FoldTextTests(SimpleTestCase):
    """The Python half of the rule."""

    def test_every_spelling_folds_to_the_same_text(self):
        self.assertEqual({fold_text(word) for word in SPELLINGS[:4]}, {"ultima"})

    def test_missing_text_stays_missing(self):
        self.assertIsNone(fold_text(None))

    def test_marks_that_spell_another_letter_are_kept(self):
        self.assertNotEqual(fold_text("が"), fold_text("か"))


class FoldedSearchTests(TestCase):
    """The database half, through the pages a person searches."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", password="pw-12345")
        self.client.force_login(self.user)
        self.custom_list = CustomList.objects.create(
            name="Películas pendientes", owner=self.user
        )
        self.match = self._movie("1", "Última oportunidad")
        self._movie("2", "Otra cosa 100%")

    def _movie(self, media_id, title):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title=title,
        )
        Movie.objects.create(
            item=item, user=self.user, status=Status.PLANNING.value
        )
        CustomListItem.objects.create(custom_list=self.custom_list, item=item)
        return item

    def test_database_agrees_with_python(self):
        for query in SPELLINGS:
            with self.subTest(query=query):
                found = Item.objects.filter(title__folded__contains=query)
                self.assertEqual(list(found), [self.match])
        self.assertTrue(
            Item.objects.filter(title__folded__exact="ULTIMA OPORTUNIDAD").exists()
        )

    def test_like_wildcards_are_plain_characters(self):
        self.assertEqual(Item.objects.filter(title__folded__contains="0%").count(), 1)
        self.assertEqual(Item.objects.filter(title__folded__contains="o_r").count(), 0)

    def test_list_page_search(self):
        url = reverse("list_detail", args=[self.custom_list.public_reference])
        for query in SPELLINGS:
            with self.subTest(query=query):
                response = self.client.get(url, {"q": query})
                self.assertEqual(
                    [item.id for item in response.context["items"]], [self.match.id]
                )

    def test_library_page_search(self):
        url = reverse("medialist", args=[MediaTypes.MOVIE.value])
        for query in SPELLINGS:
            with self.subTest(query=query):
                response = self.client.get(url, {"search": query})
                self.assertContains(response, "Última oportunidad")
                self.assertNotContains(response, "Otra cosa")

    def test_lists_page_search(self):
        response = self.client.get(reverse("lists"), {"q": "peliculas"})
        self.assertContains(response, "Películas pendientes")
