"""Editing provider-backed metadata in place (issue #1798)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app import custom_metadata
from app.models import (
    Comic,
    Item,
    MediaTypes,
    MetadataFieldOverride,
    Movie,
    Sources,
    Status,
)
from app.services import metadata_resolution


class ProviderMetadataEditTests(TestCase):
    """Provider displays keep untouched fields and apply the edited ones."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="editor", password="12345"
        )
        self.client.force_login(self.user)
        self.mock_metadata = patch(
            "app.providers.services.get_media_metadata",
            return_value={"max_progress": 1},
        )
        self.mock_metadata.start()
        self.addCleanup(self.mock_metadata.stop)
        self.comic = Item.objects.create(
            media_id="9001",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC.value,
            title="Fabulas",
            synopsis="Spanish publication.",
            genres=["Fantasy"],
        )
        Comic.objects.create(item=self.comic, user=self.user, status=Status.PLANNING.value)

    def _post(self, item, data):
        return self.client.post(
            reverse("update_manual_item_metadata", args=[item.id]),
            {"return_url": "/home", **data},
        )

    def test_comic_edit_marks_only_changed_fields_and_overlays_them(self):
        response = self._post(
            self.comic,
            {
                "metadata-title": "Fables: Deluxe Edition",
                "metadata-synopsis": "Spanish publication.",
                "metadata-genres": "Fantasy, Drama",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.comic.refresh_from_db()
        self.assertEqual(self.comic.title, "Fables: Deluxe Edition")
        self.assertEqual(self.comic.genres, ["Fantasy", "Drama"])
        self.assertEqual(
            self.comic.manual_metadata[custom_metadata.PROVIDER_EDIT_FIELDS_KEY],
            ["genres", "title"],
        )
        self.assertEqual(self.comic.manual_metadata["genres"], ["Fantasy", "Drama"])

        base = {
            "title": "Fabulas",
            "synopsis": "Spanish publication.",
            "genres": ["Fantasy"],
            "details": {"publisher": "Vertigo"},
        }
        merged = custom_metadata.build_provider_overlay_metadata(base, self.comic)
        self.assertEqual(merged["title"], "Fables: Deluxe Edition")
        self.assertEqual(merged["genres"], ["Fantasy", "Drama"])
        self.assertEqual(merged["synopsis"], "Spanish publication.")
        self.assertEqual(merged["details"]["publisher"], "Vertigo")

        resolved = metadata_resolution.resolve_detail_metadata(
            self.user,
            item=self.comic,
            route_media_type=MediaTypes.COMIC.value,
            media_id=self.comic.media_id,
            source=self.comic.source,
            base_metadata=dict(base),
            persist_links=False,
        )
        self.assertEqual(resolved.header_metadata["title"], "Fables: Deluxe Edition")

    def test_cleared_synopsis_hides_the_provider_synopsis(self):
        self._post(self.comic, {"metadata-synopsis": ""})
        self.comic.refresh_from_db()
        self.assertIn(
            "synopsis",
            self.comic.manual_metadata[custom_metadata.PROVIDER_EDIT_FIELDS_KEY],
        )
        merged = custom_metadata.build_provider_overlay_metadata(
            {"title": "Fabulas", "synopsis": "Spanish publication."}, self.comic
        )
        self.assertEqual(merged["synopsis"], "")

    def test_unchanged_video_submit_freezes_nothing(self):
        movie_item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            synopsis="A film.",
        )
        Movie.objects.create(
            item=movie_item, user=self.user, status=Status.PLANNING.value
        )
        response = self._post(
            movie_item,
            {
                "metadata-title": "Test Movie",
                "metadata-synopsis": "A film.",
                "metadata-genres": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        movie_item.refresh_from_db()
        self.assertFalse(
            MetadataFieldOverride.objects.filter(user=self.user).exists()
        )
        self.assertNotIn(
            custom_metadata.PROVIDER_EDIT_FIELDS_KEY,
            movie_item.manual_metadata or {},
        )

    def test_custom_snapshot_without_marker_does_not_leak_to_provider(self):
        movie_item = Item.objects.create(
            media_id="239",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Snapshot Movie",
            manual_metadata={
                "genres": ["Drama"],
                "details": {"runtime": "9h"},
            },
        )
        Movie.objects.create(
            item=movie_item, user=self.user, status=Status.PLANNING.value
        )
        resolved = metadata_resolution.resolve_detail_metadata(
            self.user,
            item=movie_item,
            route_media_type=MediaTypes.MOVIE.value,
            media_id=movie_item.media_id,
            source=movie_item.source,
            base_metadata={
                "title": "Snapshot Movie",
                "genres": ["Comedy"],
                "details": {"runtime": "2h"},
            },
            persist_links=False,
        )
        self.assertEqual(resolved.header_metadata["genres"], ["Comedy"])
        self.assertEqual(resolved.header_metadata["details"]["runtime"], "2h")

    def test_track_modal_shows_editor_for_provider_movie(self):
        movie_item = Item.objects.create(
            media_id="240",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Provider Movie",
        )
        Movie.objects.create(
            item=movie_item, user=self.user, status=Status.PLANNING.value
        )
        response = self.client.get(
            reverse(
                "track_modal",
                kwargs={
                    "source": Sources.TMDB.value,
                    "media_type": MediaTypes.MOVIE.value,
                    "media_id": "240",
                },
            )
            + "?return_url=/home"
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_edit_custom_metadata"])
        self.assertIsNotNone(response.context["manual_metadata_form"])
        self.assertContains(response, "Custom Metadata")
        self.assertContains(response, "on top of the provider shown above")
