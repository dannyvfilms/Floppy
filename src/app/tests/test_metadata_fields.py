"""Metadata choices must preserve provider evidence and isolate viewer edits."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse

from app.models import TV, Item, MetadataObservation
from app.services.floppy_identity import set_relationship
from app.services.metadata_fields import (
    apply_metadata_fields,
    clear_metadata_override,
    display_field_sources,
    select_metadata_fields,
    update_metadata_preferences,
    write_metadata_override,
)
from app.templatetags.app_tags import display_title


class MetadataFieldTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.viewer = users.objects.create_user("field-owner", metadata_language="en")
        cls.other = users.objects.create_user(
            "other-field-viewer", metadata_language="fr"
        )
        cls.admin = users.objects.create_superuser("field-catalog-editor")
        cls.tmdb = Item.objects.create(
            source="tmdb", media_type="tv", media_id="46648", title="Legacy title"
        )
        cls.tvdb = Item.objects.create(
            source="tvdb", media_type="tv", media_id="270633", title="Catalog peer"
        )
        TV.objects.create(user=cls.viewer, item=cls.tmdb)
        TV.objects.create(user=cls.other, item=cls.tvdb)
        set_relationship(
            cls.admin,
            cls.tmdb.floppy_identity,
            cls.tvdb.floppy_identity,
            "link",
            shared=True,
        )
        cls.image = "https://image.tmdb.org/t/p/w500/tmdb-image.jpg"
        cls.peer_image = "https://artworks.thetvdb.com/banners/posters/tvdb-image.jpg"
        for item, tag, title, image in (
            (cls.tmdb, "en", "Original title", cls.image),
            (cls.tmdb, "fr", "Titre du catalogue", cls.image),
            (cls.tvdb, "en", "TMDB alternative", cls.peer_image),
        ):
            MetadataObservation.objects.create(
                item=item,
                provider=item.source,
                requested_language=tag,
                fields={
                    "title": {"value": title, "language": tag},
                    "poster": {"value": image, "language": None},
                },
                ratings={item.source: {"score": 0, "scale": 10, "vote_count": None}},
            )

    def fields(self, viewer=None):
        return select_metadata_fields(self.tmdb, viewer or self.viewer)[
            "field_selection"
        ]

    def test_cold_older_canonical_item_needs_no_provider_network(self):
        MetadataObservation.objects.all().delete()
        self.client.force_login(self.viewer)
        url = reverse(
            "floppy_identity_detail", args=["show", self.tmdb.floppy_identity.pk]
        )
        with patch("requests.sessions.Session.request") as outbound:
            response = self.client.get(url)
        outbound.assert_not_called()
        self.assertEqual(response.context["media"]["title"], "Legacy title")

    def test_cold_canonical_show_exposes_selected_date_to_web_details(self):
        identity = self.tmdb.floppy_identity
        write_metadata_override(identity, self.viewer, "release_date", "2002-01-23")
        self.viewer.date_format = "month_d_yyyy"
        self.viewer.save(update_fields=["date_format"])
        self.client.force_login(self.viewer)
        url = reverse("floppy_identity_detail", args=["show", identity.pk])

        response = self.client.get(url, {"fragment": "secondary"})

        self.assertContains(response, "Jan 23, 2002")
        self.assertEqual(
            response.context["media"].get("details", {}).get("first_air_date"),
            "2002-01-23",
        )

    def test_catalog_priority_preserves_unobserved_fields_and_withdrawal_falls_back(
        self,
    ):
        update_metadata_preferences(
            self.viewer, {"field_orders": {"poster": ["tvdb", "tmdb"]}}
        )
        self.assertEqual(self.fields()["poster"]["value"], self.peer_image)
        self.assertEqual(self.fields()["title"]["value"], "Original title")
        merged = apply_metadata_fields(
            {"title": "Legacy title", "synopsis": "Other legacy description"},
            select_metadata_fields(self.tmdb, self.viewer),
        )
        self.assertEqual(merged["title"], "Original title")
        self.assertEqual(merged["image"], self.peer_image)
        self.assertEqual(
            display_field_sources(
                merged, select_metadata_fields(self.tmdb, self.viewer)
            )["description"]["origin"],
            "unknown",
        )
        MetadataObservation.objects.create(
            item=self.tvdb,
            provider="tvdb",
            requested_language="fr",
            fields={"poster": {"value": self.peer_image, "language": None}},
        )
        MetadataObservation.objects.filter(
            item=self.tvdb, requested_language="en"
        ).update(fields={"poster": {"value": None, "language": None}})
        self.assertEqual(self.fields()["poster"]["value"], self.image)
        update_metadata_preferences(self.viewer, {"field_orders": {"poster": []}})
        self.assertEqual(self.fields()["poster"]["value"], self.image)

    def test_private_explicit_blanks_and_titles_preserve_shared_cover_and_other_viewer(
        self,
    ):
        identity = self.tmdb.floppy_identity
        cover = f"/covers/{'a' * 64}.jpg"
        self.tmdb.image = cover
        self.tmdb.save(update_fields=["image"])
        write_metadata_override(identity, self.viewer, "title", "My private title")
        write_metadata_override(identity, self.viewer, "poster", "")
        update_metadata_preferences(self.other, {"default_order": ["tmdb", "tvdb"]})
        self.assertEqual(self.fields()["poster"]["value"], "")
        self.assertEqual(self.fields()["poster"]["origin"], "manual")
        self.assertEqual(self.fields()["title"]["value"], "My private title")
        self.assertEqual(
            self.fields(self.other)["title"]["value"], "Titre du catalogue"
        )
        self.assertEqual(self.fields(self.other)["poster"]["value"], cover)
        with self.assertRaises(PermissionDenied):
            write_metadata_override(identity, self.other, "title", "Wrong owner")
        clear_metadata_override(identity, self.viewer, "title")
        clear_metadata_override(identity, self.viewer, "poster")
        self.assertEqual(self.fields()["title"]["value"], "Original title")
        self.assertEqual(self.fields()["poster"]["value"], cover)
        self.tmdb.refresh_from_db()
        self.assertEqual((self.tmdb.title, self.tmdb.image), ("Legacy title", cover))

    def test_provider_rating_visibility_retains_zero_and_missing_count_independently(
        self,
    ):
        update_metadata_preferences(self.viewer, {"rating_visibility": {"tvdb": False}})
        selection = select_metadata_fields(self.tmdb, self.viewer)
        self.assertEqual(selection["active_fields"], {"title", "poster"})
        self.assertEqual(
            selection["provider_ratings"],
            {"tmdb": {"score": 0, "scale": 10, "vote_count": None}},
        )
        self.assertIn(
            "tvdb", select_metadata_fields(self.tmdb, self.other)["provider_ratings"]
        )
        with self.assertRaises(ValidationError):
            update_metadata_preferences(
                self.viewer, {"rating_visibility": {"tvdb": "false"}}
            )

    def test_canonical_web_displays_private_title_and_real_poster_without_cold_fetch(
        self,
    ):
        update_metadata_preferences(
            self.viewer, {"field_orders": {"poster": ["tvdb", "tmdb"]}}
        )
        write_metadata_override(
            self.tmdb.floppy_identity, self.viewer, "title", "My private title"
        )
        self.viewer.title_display_preference = "original"
        self.viewer.save(update_fields=["title_display_preference"])
        self.tmdb.original_title = "Original catalog title"
        self.tmdb.save(update_fields=["original_title"])
        self.client.force_login(self.viewer)
        url = reverse(
            "floppy_identity_detail", args=["show", self.tmdb.floppy_identity.pk]
        )
        with patch("requests.sessions.Session.request") as outbound:
            response = self.client.get(url)
        outbound.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My private title")
        self.assertEqual(
            display_title(response.context["media"], self.viewer), "My private title"
        )
        self.assertEqual(response.context["media"]["image"], self.peer_image)
        write_metadata_override(self.tmdb.floppy_identity, self.viewer, "title", "")
        response = self.client.get(url)
        self.assertEqual(display_title(response.context["media"], self.viewer), "")
        response = self.client.get(f"{url}?public_view=1")
        self.assertNotContains(response, "My private title")
