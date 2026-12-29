"""Media Cards settings keep shared behavior and per-type drafts separate."""

import json
from datetime import UTC, date, datetime

from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import (
    CreditRoleType,
    Item,
    ItemPersonCredit,
    MediaTypes,
    Movie,
    Person,
    Sources,
    Status,
)


class MediaCardsSettingsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="card-settings", password="test")
        self.client.force_login(self.user)
        self.url = reverse("cards_type", kwargs={"media_type": "tv"})
        self.profile = {
            "version": 1,
            "types": {"tv": {
                "lines": [{"fields": ["release_year", "genres"], "display": "dormant"}],
                "options": {"title": {"overflow": "wrap", "lines": 2, "hover": "stay"}},
            }},
        }

    def _props(self, url=None):
        """Return what the shared editor receives."""
        return self.client.get(url or self.url).context["cards_props"]

    def test_page_gives_the_shared_editor_everything_it_needs(self):
        """The island gets the type in the address, saved layouts and real defaults."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, "html.parser")
        root = soup.select_one("[data-cards-settings-root]")
        self.assertIsNotNone(soup.find(id=root["data-props-id"]))
        form = soup.select_one("form[data-cards-settings-form]")
        self.assertEqual(
            {field["name"] for field in form.select("input")},
            {
                "csrfmiddlewaretoken",
                "card_metadata",
                "clickable_media_cards",
                "availability_providers",
            },
        )
        props = self._props()
        self.assertEqual(props["active"], "tv")
        self.assertFalse(props["touchActions"])
        self.assertNotIn('name="clickable_media_cards"', self.client.get(reverse("sidebar")).content.decode())

    def test_use_defaults_has_real_defaults_after_a_save(self):
        """The default layout does not follow what the viewer saved."""
        self.client.post(self.url, {"card_metadata": json.dumps(self.profile)})
        props = self._props()
        entry = next(entry for entry in props["catalog"] if entry["id"] == "tv")
        self.assertEqual(props["saved"]["tv"]["lines"], self.profile["types"]["tv"]["lines"])
        self.assertEqual(entry["default"]["fields"], ["release_year", "progress"])

    def test_person_age_is_a_removable_card_property(self):
        """Age is offered beside Role, and removing it keeps Role."""
        url = reverse("cards_type", kwargs={"media_type": "person"})
        person = next(entry for entry in self._props(url)["catalog"] if entry["id"] == "person")
        self.assertEqual({field["id"] for field in person["fields"]}, {"role", "event_age"})

        profile = {"version": 1, "types": {"person": {"fields": ["role"]}}}
        response = self.client.post(url, {"card_metadata": json.dumps(profile)})
        self.assertRedirects(response, url)
        self.user.refresh_from_db()
        self.assertEqual(self.user.card_metadata["types"]["person"]["fields"], ["role"])

    def test_save_updates_mobile_behavior_and_preserves_per_type_options(self):
        response = self.client.post(self.url, {
            "card_metadata": json.dumps(self.profile), "clickable_media_cards": "on",
        })
        self.assertRedirects(response, self.url)
        self.user.refresh_from_db()
        self.assertTrue(self.user.clickable_media_cards)
        profile = self.user.card_metadata["types"]["tv"]
        self.assertEqual(profile["lines"], self.profile["types"]["tv"]["lines"])
        self.assertEqual(profile["options"]["title"]["lines"], 2)
        self.assertEqual(profile["options"]["title"]["hover"], "stay")
        self.client.post(self.url, {"card_metadata": json.dumps(self.profile), "clickable_media_cards": "off"})
        self.user.refresh_from_db()
        self.assertFalse(self.user.clickable_media_cards)

    def test_older_card_form_does_not_reset_mobile_behavior(self):
        self.user.clickable_media_cards = True
        self.user.save(update_fields=["clickable_media_cards"])
        self.client.post(self.url, {"card_metadata": json.dumps(self.profile)})
        self.user.refresh_from_db()
        self.assertTrue(self.user.clickable_media_cards)

    def test_saving_sidebar_does_not_reset_mobile_behavior(self):
        self.user.clickable_media_cards = True
        self.user.save(update_fields=["clickable_media_cards"])
        self.client.post(reverse("sidebar"), {"media_types_checkboxes": ["tv"], "show_discover": "on"})
        self.user.refresh_from_db()
        self.assertTrue(self.user.clickable_media_cards)

    def _preview(self, media_type, profile):
        """Return the title and line texts of the previewed card."""
        response = self.client.post(
            self._props()["previewUrl"],
            {"type": media_type, "draft": {"types": {media_type: profile}}},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        card = response.json()["card"]
        if media_type == "person":
            self.assertIsNone(card["statusChip"])
        return card["title"], [[part["text"] for part in line["parts"]] for line in card["lines"]]

    def test_preview_draws_the_draft_without_saving_it(self):
        """The preview follows unsaved choices and leaves the account alone."""
        title, lines = self._preview("tv", self.profile["types"]["tv"])
        self.assertEqual(title, "Sample Show")
        self.assertEqual(lines, [["2024", "Drama, Thriller"]])
        self.user.refresh_from_db()
        self.assertEqual(self.user.card_metadata, {})

    def test_person_preview_draws_the_age_only_while_selected(self):
        """The live preview follows the draft's Person properties."""
        joined = {"lines": [{"fields": ["role", "event_age"], "display": "dormant"}]}
        title, lines = self._preview("person", joined)
        self.assertEqual(title, "Sample Person")
        self.assertIn(["Lead", "Age 29"], lines)
        self.assertNotIn("Age 29", str(self._preview("person", {"fields": ["role"]})))

    def test_person_preview_of_a_real_credit_draws_its_age(self):
        """An account with credits previews a real person, age included."""
        item = Item.objects.create(
            media_id="9495",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Crow",
            release_datetime=datetime(1994, 5, 11, tzinfo=UTC),
        )
        Movie.objects.bulk_create(
            [Movie(item=item, user=self.user, status=Status.COMPLETED.value)]
        )
        person = Person.objects.create(
            source=Sources.TMDB.value,
            source_person_id="57700",
            name="Brandon Lee",
            birth_date=date(1965, 2, 1),
            death_date=date(1993, 3, 31),
        )
        ItemPersonCredit.objects.create(
            item=item, person=person, role_type=CreditRoleType.CAST.value
        )
        title, lines = self._preview("person", {"fields": ["event_age"]})
        self.assertEqual(title, "Brandon Lee")
        self.assertIn(["Died at 28"], lines)

    def test_demo_account_cannot_save_card_behavior(self):
        self.user.is_demo = True
        self.user.save(update_fields=["is_demo"])
        self.client.post(self.url, {"card_metadata": json.dumps(self.profile), "clickable_media_cards": "on"})
        self.user.refresh_from_db()
        self.assertFalse(self.user.clickable_media_cards)
        self.assertEqual(self.user.card_metadata, {})
