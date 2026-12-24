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

    def test_shared_mobile_action_control_lives_on_media_cards(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, "html.parser")
        control = soup.select_one('select[name="clickable_media_cards"]')
        self.assertIsNotNone(control)
        self.assertEqual({o["value"] for o in control.select("option")}, {"on", "off"})
        self.assertNotIn('name="clickable_media_cards"', self.client.get(reverse("sidebar")).content.decode())
        self.assertContains(response, "Title overflow")
        self.assertContains(response, "Add to this line")
        self.assertContains(response, "Always show")
        self.assertNotContains(response, 'class="cards-seg"')

    def test_person_age_is_a_removable_card_property(self):
        """Age is offered beside Role, and removing it keeps Role."""
        url = reverse("cards_type", kwargs={"media_type": "person"})
        soup = BeautifulSoup(self.client.get(url).content, "html.parser")
        catalog = json.loads(soup.select_one("#card-catalog").string)
        person = next(entry for entry in catalog if entry["id"] == "person")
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

    def test_preview_applies_touch_behavior_without_saving_it(self):
        response = self.client.post(reverse("cards_preview"), {
            "type": "tv", "draft": self.profile, "clickable_media_cards": True,
        }, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "media-card-hide-overlay")
        self.assertContains(response, "width: 100%; max-width: 16rem")
        self.user.refresh_from_db()
        self.assertFalse(self.user.clickable_media_cards)
        self.assertEqual(self.user.card_metadata, {})

    def test_preview_get_still_works(self):
        self.assertEqual(self.client.get(reverse("cards_preview")).status_code, 200)

    def test_person_preview_draws_the_age_only_while_selected(self):
        """The live preview follows the draft's Person properties."""
        for fields, expected in ((["role", "event_age"], True), (["role"], False)):
            response = self.client.post(
                reverse("cards_preview"),
                {"type": "person", "draft": {"version": 1, "types": {"person": {"fields": fields}}}},
                content_type="application/json",
            )
            self.assertContains(response, "Sample Person")
            self.assertEqual("Age at release" in response.content.decode(), expected)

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
        response = self.client.post(
            reverse("cards_preview"),
            {
                "type": "person",
                "draft": {"version": 1, "types": {"person": {"fields": ["event_age"]}}},
            },
            content_type="application/json",
        )
        self.assertContains(response, "29 yo at release")

    def test_demo_account_cannot_save_card_behavior(self):
        self.user.is_demo = True
        self.user.save(update_fields=["is_demo"])
        self.client.post(self.url, {"card_metadata": json.dumps(self.profile), "clickable_media_cards": "on"})
        self.user.refresh_from_db()
        self.assertFalse(self.user.clickable_media_cards)
        self.assertEqual(self.user.card_metadata, {})
