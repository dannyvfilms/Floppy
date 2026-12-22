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


class ManualMangaVolumesTests(TestCase):
    """The manual provider response carries the volume total too."""

    @patch("app.custom_metadata.build_manual_detail_payload")
    def test_manual_manga_metadata_includes_the_volume_total(self, mock_details):
        from app.models import Item, Sources
        from app.providers import manual

        Item.objects.create(
            media_id="manual-manga",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Manual Manga",
            image="http://example.com/image.jpg",
        )

        mock_details.return_value = {"number_of_volumes": 12}
        metadata = manual.metadata("manual-manga", MediaTypes.MANGA.value)
        self.assertEqual(metadata["max_progress_volumes"], 12)

        mock_details.return_value = {}
        metadata = manual.metadata("manual-manga", MediaTypes.MANGA.value)
        self.assertIsNone(metadata["max_progress_volumes"])
