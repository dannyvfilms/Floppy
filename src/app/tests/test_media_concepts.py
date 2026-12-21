from django.test import SimpleTestCase

from app import media_concepts


class ConceptTests(SimpleTestCase):
    def test_equivalent_wordings_share_one_concept(self):
        keys = {
            media_concepts.resolve(label)[0]
            for label in ("crypto", "Cryptocurrency", "CRYPTOCURRENCIES", "Digital  Currency")
        }
        self.assertEqual(keys, {"cryptocurrency"})

    def test_punctuation_and_ampersand_fold(self):
        self.assertEqual(media_concepts.resolve("Sci-Fi")[0], "science-fiction")
        self.assertEqual(media_concepts.resolve("D&D")[0], "dungeons-and-dragons")

    def test_related_subjects_are_not_equivalent(self):
        self.assertIsNone(media_concepts.resolve("Bitcoin"))
        self.assertEqual(media_concepts.parent_of("Bitcoin"), "cryptocurrency")
        self.assertIsNone(media_concepts.resolve("Investing"))

    def test_ambiguous_short_forms_are_not_mapped(self):
        self.assertIsNone(media_concepts.resolve("AI"))
        self.assertIsNone(media_concepts.resolve("SF"))

    def test_unknown_labels_are_untouched(self):
        self.assertIsNone(media_concepts.resolve("Heist"))
