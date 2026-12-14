"""MAL manga metadata exposes the edition's total volumes separately."""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app.models import MediaTypes
from app.providers import mal


class MALMangaVolumesTests(TestCase):
    """Total volumes are optional metadata; a missing value stays unknown."""

    def setUp(self):
        cache.clear()

    @patch("app.providers.mal.services.api_request")
    def test_total_volumes_are_requested_and_normalized(self, mock_request):
        mock_request.return_value = {
            "id": 1,
            "title": "Berserk",
            "main_picture": {"large": "https://example.com/cover.jpg"},
            "num_chapters": 380,
            "num_volumes": 42,
            "media_type": "manga",
            "synopsis": "",
            "status": "finished",
            "alternative_titles": {},
            "genres": [],
            "mean": 9.1,
            "num_scoring_users": 10,
        }

        metadata = mal.manga("1")

        self.assertEqual(metadata["max_progress"], 380)
        self.assertEqual(metadata["max_progress_volumes"], 42)
        self.assertEqual(metadata["details"]["number_of_volumes"], 42)
        self.assertIn("num_volumes", mock_request.call_args.kwargs["params"]["fields"])

    @patch("app.providers.mal.services.api_request")
    def test_missing_or_zero_volumes_stay_unknown(self, mock_request):
        mock_request.return_value = {
            "id": 2,
            "title": "Unknown Volumes",
            "main_picture": {"large": "https://example.com/cover.jpg"},
            "num_chapters": 20,
            "num_volumes": 0,
            "media_type": "manga",
            "synopsis": "",
            "status": "finished",
            "alternative_titles": {},
            "genres": [],
            "mean": 8.0,
            "num_scoring_users": 10,
        }

        metadata = mal.manga("2")

        self.assertIsNone(metadata["max_progress_volumes"])
        self.assertIsNone(metadata["details"]["number_of_volumes"])
        self.assertEqual(metadata["media_type"], MediaTypes.MANGA.value)
