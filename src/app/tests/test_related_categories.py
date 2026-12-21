"""Related Titles presentation categories (#2335)."""

from django.test import SimpleTestCase

from app.detail_related import related_category, supported_related_categories
from app.models import MediaTypes


class RelatedCategoryTests(SimpleTestCase):
    def test_known_keys_keep_their_category(self):
        self.assertEqual(related_category("other_editions", "book"), "other_editions")
        self.assertEqual(related_category("dlcs", "game"), "dlcs")
        self.assertEqual(related_category("standalone_expansions", "game"), "standalone_expansions")
        self.assertEqual(related_category("related_manga", "manga"), "related_manga")
        self.assertEqual(related_category("expanded_games", "game"), "expanded_games")

    def test_provider_named_sections_normalize(self):
        # Hardcover keys related books by the series name itself.
        self.assertEqual(related_category("The Wheel of Time", "book"), "series")
        # TMDB keys movie collections by the collection name.
        self.assertEqual(related_category("Harry Potter Collection", "movie"), "collections")

    def test_supported_categories_by_media_type(self):
        self.assertEqual(supported_related_categories(MediaTypes.BOOK.value), ["series", "other_editions"])
        self.assertIn("dlcs", supported_related_categories(MediaTypes.GAME.value))
        self.assertIn("expanded_games", supported_related_categories(MediaTypes.GAME.value))
        self.assertEqual(supported_related_categories("unknown"), [])
        self.assertEqual(supported_related_categories(None), [])
