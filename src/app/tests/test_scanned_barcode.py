"""A searched barcode prefills the copy's Barcode field (#2204)."""

import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app import scanned_barcode
from app.models import (
    CollectionEntry,
    CollectionField,
    CollectionFieldGroup,
    Item,
    MediaTypes,
    Sources,
)

# An ISBN-13 with its 5 digit price supplement, as a person might enter it.
TYPED = "978-0306406157 51299"
NO_RESULTS = {"page": 1, "total_results": 0, "total_pages": 0, "results": []}


class ScannedBarcodeTests(TestCase):
    """Search for a barcode, open the add-copy form, save the copy."""

    def setUp(self):
        """Sign in and create the title the search finds."""
        cache.clear()
        self.user = get_user_model().objects.create_user("scan", password="12345")
        self.client.login(username="scan", password="12345")
        self.item = self._book("OL1M", "Found by barcode")
        self.other = self._book("OL2M", "Unrelated")

    def _book(self, media_id, title):
        return Item.objects.create(
            media_id=media_id,
            source=Sources.OPENLIBRARY.value,
            media_type=MediaTypes.BOOK.value,
            title=title,
            image="http://example.com/image.jpg",
        )

    def _search(self, query):
        """Search all types, with the provider knowing only the found book."""
        hit = {
            "media_id": self.item.media_id,
            "source": self.item.source,
            "media_type": self.item.media_type,
            "title": self.item.title,
            "image": self.item.image,
        }

        def fake(media_type, *_args, **_kwargs):
            if media_type == MediaTypes.BOOK.value:
                return {**NO_RESULTS, "total_results": 1, "results": [hit]}
            return NO_RESULTS

        with patch("app.providers.services.search", side_effect=fake):
            response = self.client.get(reverse("search"), {"media_type": "all", "q": query})
        self.assertEqual(response.status_code, 200)

    def _form_fields(self, item):
        """Return the filled custom-field inputs of the add-copy form."""
        url = reverse("collection_modal", args=(item.source, item.media_type, item.media_id))
        with patch("app.providers.services.get_media_metadata", return_value={"title": item.title}):
            response = self.client.get(url)
        return dict(
            re.findall(
                r'name="(custom_field_[a-z0-9]+)"[^>]*?value="([^"]+)"',
                response.content.decode(),
            ),
        )

    def _add(self, values):
        return self.client.post(
            reverse("collection_add"),
            {"item_id": self.item.id, **values},
            HTTP_HX_REQUEST="true",
        )

    def test_only_the_searched_title_is_prefilled_and_nothing_is_added(self):
        """The text is kept as typed, and another title's form stays empty."""
        self._search(TYPED)

        self.assertEqual(self._form_fields(self.item), {"custom_field_barcode": TYPED})
        self.assertEqual(self._form_fields(self.other), {})
        self.assertFalse(CollectionEntry.objects.exists())
        self.assertFalse(CollectionField.objects.exists())

    def test_saving_creates_the_field_and_stores_the_reviewed_value(self):
        """A corrected value is saved, and the next form is not prefilled again."""
        self._search(TYPED)

        self.assertEqual(self._add({"custom_field_barcode": "012345678905"}).status_code, 200)

        field = CollectionField.objects.get(label="Barcode")
        entry = CollectionEntry.objects.get()
        self.assertEqual(entry.custom_field_values, {str(field.id): "012345678905"})
        self.assertEqual(scanned_barcode.recall(self.user, self.item), "")

    def test_an_existing_barcode_field_is_reused_and_old_copies_kept(self):
        """A second copy takes the new code; the first keeps its own."""
        group = CollectionFieldGroup.objects.create(user=self.user, name="Mine")
        field = CollectionField.objects.create(
            group=group, label="barcode", media_types=[MediaTypes.MOVIE.value],
        )
        first = CollectionEntry.objects.create(
            user=self.user, item=self.item, custom_field_values={str(field.id): "111111111111"},
        )
        self._search(TYPED)

        self._add({"custom_field_barcode": TYPED})

        self.assertEqual(CollectionField.objects.get().media_types, ["movie", "book"])
        first.refresh_from_db()
        self.assertEqual(first.custom_field_values, {str(field.id): "111111111111"})
        self.assertEqual(
            CollectionEntry.objects.exclude(pk=first.pk).get().custom_field_values,
            {str(field.id): TYPED},
        )

    def test_a_title_search_remembers_nothing(self):
        """Ordinary text is not a barcode."""
        self._search("Found by barcode")

        self.assertEqual(scanned_barcode.recall(self.user, self.item), "")
