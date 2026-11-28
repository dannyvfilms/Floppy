"""Metadata choices must preserve provider evidence and isolate viewer edits."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from app.models import TV, Item, MetadataObservation
from app.services.floppy_identity import set_relationship
from app.services.metadata_fields import (
    apply_carousel_fields,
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

    def test_thumbnail_override_rejects_show_and_artwork_rejects_credentials(self):
        identity = self.tmdb.floppy_identity
        with self.assertRaisesMessage(ValidationError, "only available for episodes"):
            write_metadata_override(identity, self.viewer, "episode_thumbnail", self.image)
        for url in ("https://name@example.com/cover.jpg", "https://:secret@example.com/cover.jpg"):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                write_metadata_override(identity, self.viewer, "poster", url)

    def test_logo_override_renders_without_backdrop(self):
        selection = {
            "active_fields": {"logo", "backdrop"},
            "field_selection": {"logo": {"value": self.image}, "backdrop": {"value": ""}},
        }
        carousel = apply_carousel_fields(None, selection)
        self.assertEqual(carousel["hero"]["logo_url"], self.image)
        self.assertFalse(carousel["hero"]["url"])
        self.assertIsNone(carousel["overview"])
        html = render_to_string("app/components/detail_carousel_fragment.html", {"carousel": carousel})
        self.assertIn(self.image, html)
        self.assertNotIn("detail-mobile-hero__backdrop", html)
        self.assertNotIn("detail-carousel-content", html)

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

    @patch("app.views.tmdb.episode")
    @patch("app.views.services.get_media_metadata")
    def test_web_episode_title_and_rating_visibility(self, season, episode):
        item = Item.objects.create(
            source="tmdb", media_type="episode", media_id=self.tmdb.media_id,
            season_number=1, episode_number=1, title="Pilot",
        )
        season.return_value = {
            "title": "Show title",
            "season/1": {
                "media_id": item.media_id,
                "season_number": 1,
                "episodes": [{"title": "Pilot", "episode_number": 1}],
            },
        }
        episode.return_value = {
            "title": "Show title", "episode_title": "Pilot",
            "score": 8.3, "score_count": 150,
        }
        self.client.force_login(self.viewer)
        url = reverse("floppy_identity_detail", args=["episode", item.floppy_identity.pk])
        baseline = self.client.get(url)
        self.assertContains(baseline, "Open TMDB episode page")
        self.assertContains(
            baseline,
            reverse("floppy_identity_detail", args=["show", self.tmdb.floppy_identity.pk]),
        )

        update_metadata_preferences(self.viewer, {"rating_visibility": {"tmdb": False}})
        response = self.client.get(url)
        self.assertNotContains(response, "Open TMDB episode page")
        self.assertEqual(response.context["episode_title"], "Pilot")
        fields = response.wsgi_request.floppy_controls["model"]["field_selection"]
        self.assertEqual(fields["title"]["value"], "Pilot")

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

    def test_linked_overrides_inherit_exact_blanks_and_clear_for_viewer_only(self):
        left, right = self.tmdb.floppy_identity, self.tvdb.floppy_identity
        TV.objects.create(user=self.viewer, item=self.tvdb)
        write_metadata_override(left, self.viewer, "title", "My show")
        write_metadata_override(right, self.other, "title", "Another viewer's title")

        def title(item, viewer):
            return select_metadata_fields(item, viewer)["field_selection"]["title"]

        self.assertEqual(title(self.tvdb, self.viewer)["value"], "My show")
        self.assertEqual(title(self.tmdb, self.other)["value"], "Another viewer's title")
        write_metadata_override(right, self.viewer, "title", "")
        self.assertEqual(title(self.tvdb, self.viewer)["value"], "")
        self.assertEqual(title(self.tmdb, self.viewer)["value"], "My show")

        clear_metadata_override(right, self.viewer, "title")
        for item in (self.tmdb, self.tvdb):
            self.assertNotEqual(title(item, self.viewer)["origin"], "manual")
        self.assertEqual(title(self.tvdb, self.other)["value"], "Another viewer's title")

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
