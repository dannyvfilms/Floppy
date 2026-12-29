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
        # The name is this viewer's own; genres stay shared.
        self.assertEqual(self.comic.title, "Fabulas")
        self.assertEqual(self.comic.genres, ["Fantasy", "Drama"])
        self.assertEqual(
            self.comic.manual_metadata[custom_metadata.LOCKED_FIELDS_KEY],
            ["genres"],
        )
        self.assertEqual(self.comic.manual_metadata["genres"], ["Fantasy", "Drama"])

        base = {
            "title": "Fabulas",
            "synopsis": "Spanish publication.",
            "genres": ["Fantasy"],
            "details": {"publisher": "Vertigo"},
        }
        merged = custom_metadata.build_personal_overlay_metadata(
            custom_metadata.build_provider_overlay_metadata(base, self.comic),
            self.comic,
            self.user,
        )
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
        self.assertEqual(resolved.header_metadata["genres"], ["Fantasy", "Drama"])

    def test_cleared_synopsis_hides_the_provider_synopsis(self):
        self._post(self.comic, {"metadata-synopsis": ""})
        self.comic.refresh_from_db()
        self.assertEqual(self.comic.synopsis, "Spanish publication.")
        merged = custom_metadata.build_personal_overlay_metadata(
            {"title": "Fabulas", "synopsis": "Spanish publication."}, self.comic, self.user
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
            custom_metadata.LOCKED_FIELDS_KEY,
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
        self.assertContains(response, "Tap a field icon to lock it.")

    def test_a_refresh_cannot_overwrite_a_locked_column(self):
        self._post(self.comic, {"metadata-title": "Fables", "metadata-genres": "Drama"})
        item = Item.objects.get(pk=self.comic.pk)
        item.title = "Provider title"
        item.genres = ["Provider genre"]
        item.save(update_fields=["title", "genres"])
        item.title = "Provider title"
        item.save()

        item.refresh_from_db()
        self.assertEqual((item.title, item.genres), ("Provider title", ["Drama"]))
        self.assertEqual(item.get_display_title(self.user), "Fables")

    def test_a_cleared_page_count_stays_empty(self):
        book = Item.objects.create(
            media_id="book-1",
            source=Sources.OPENLIBRARY.value,
            media_type=MediaTypes.BOOK.value,
            title="Ficciones",
            number_of_pages=224,
        )
        book.manual_metadata = {custom_metadata.LOCKED_FIELDS_KEY: ["page_count"]}
        book.save()
        book.save()

        book.refresh_from_db()
        self.assertIsNone(book.number_of_pages)

    def test_name_lists_are_marked_for_one_line_per_name(self):
        fields = {
            field["name"]: field
            for field in custom_metadata.editor_payload(self.comic, self.user)["fields"]
        }
        self.assertTrue(fields["genres"]["list"])
        self.assertFalse(fields["synopsis"]["list"])

    def test_locking_without_editing_pins_the_current_value(self):
        self._post(self.comic, {"metadata-locked_fields": "synopsis"})
        item = Item.objects.get(pk=self.comic.pk)
        item.synopsis = "Rewritten by a refresh."
        item.save(update_fields=["synopsis"])

        merged = custom_metadata.build_personal_overlay_metadata(
            {"synopsis": item.synopsis}, item, self.user
        )
        self.assertEqual(merged["synopsis"], "Spanish publication.")

    def test_unlocking_hands_the_field_back_to_the_provider(self):
        self._post(self.comic, {"metadata-title": "Fables"})
        self._post(
            self.comic,
            {"metadata-title": "Fables", "metadata-locked_fields": ""},
        )
        item = Item.objects.get(pk=self.comic.pk)
        self.assertEqual(custom_metadata.locked_fields(item), [])
        self.assertNotIn("title", item.manual_metadata)
        item.title = "Provider title"
        item.save(update_fields=["title"])

        item.refresh_from_db()
        self.assertEqual(item.title, "Provider title")

    def test_unlocking_a_video_title_drops_only_this_viewers_value(self):
        movie = Item.objects.create(
            media_id="27",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Provider Movie",
            image="https://example.com/poster.jpg",
        )
        Movie.objects.create(item=movie, user=self.user, status=Status.PLANNING.value)
        self._post(movie, {"metadata-title": "My Title"})
        state = custom_metadata.editor_state(movie, self.user)
        self.assertEqual(state["values"]["title"], "My Title")
        self.assertIn("title", state["locked"])

        self._post(
            movie, {"metadata-title": "My Title", "metadata-locked_fields": ""}
        )
        self.assertFalse(MetadataFieldOverride.objects.filter(field="title").exists())

    def test_a_chosen_cover_replaces_a_locked_one(self):
        self._post(self.comic, {"metadata-locked_fields": "image_url"})
        item = Item.objects.get(pk=self.comic.pk)
        url = "https://example.com/chosen.jpg"
        item.image = url
        item.save(
            update_fields=["image", *custom_metadata.follow_chosen_image(item, url)]
        )

        item.refresh_from_db()
        self.assertEqual(item.image, url)

    def test_a_locked_title_outranks_the_localized_one(self):
        Item.objects.filter(pk=self.comic.pk).update(localized_title="Fables (es)")
        self._post(self.comic, {"metadata-title": "Fables"})

        item = Item.objects.get(pk=self.comic.pk)
        self.assertEqual(item.get_display_title(self.user), "Fables")
        overlay = custom_metadata.build_personal_overlay_metadata(
            {"title": "Fabulas", "localized_title": "Fables (es)"}, item, self.user
        )
        self.assertEqual(overlay["localized_title"], "Fables")

    def test_the_app_detail_response_shows_locked_fields(self):
        self._post(self.comic, {"metadata-title": "Fables: Deluxe Edition"})
        self.user.token = "detail-token"
        self.user.save(update_fields=["token"])

        response = self.client.get(
            f"/api/v1/media/comic/comicvine/{self.comic.media_id}/",
            HTTP_AUTHORIZATION="Bearer detail-token",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["title"], "Fables: Deluxe Edition")

    def test_a_lock_without_a_stored_title_keeps_the_column(self):
        self.comic.manual_metadata = {custom_metadata.LOCKED_FIELDS_KEY: ["title"]}
        self.comic.save()

        self.comic.refresh_from_db()
        self.assertEqual(self.comic.title, "Fabulas")
