"""Choosing a list's cover, on the web and through the API (#2468)."""

import io
import shutil
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from app import image_cache, local_covers
from app.models import Item, MediaTypes, Sources
from lists.models import CustomList, CustomListItem


def _png(color="red"):
    body = io.BytesIO()
    Image.new("RGB", (20, 30), color).save(body, "PNG")
    return body.getvalue()


class ListCoverTests(TestCase):
    """One cover per list, chosen by its editors."""

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        settings = override_settings(FLOPPY_DATA_DIR=folder)
        settings.enable()
        self.addCleanup(settings.disable)
        users = get_user_model().objects
        self.user = users.create_user("owner", password="pw-12345")
        self.viewer = users.create_user("viewer", password="pw-12345")
        self.client.force_login(self.user)
        self.custom_list = CustomList.objects.create(name="Films", owner=self.user)
        self.custom_list.viewers.add(self.viewer)
        for number in (1, 2):
            item = Item.objects.create(
                media_id=str(number),
                source=Sources.TMDB.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Film {number}",
                image=f"https://image.tmdb.org/t/p/w500/{number}.jpg",
            )
            CustomListItem.objects.create(custom_list=self.custom_list, item=item)
        self.url = reverse("list_cover_update", args=[self.custom_list.id])
        self.api_url = reverse("api_list_cover", args=[self.custom_list.id])

    def _upload(self, color="red"):
        return self.client.post(
            self.url, {"cover_file": SimpleUploadedFile("a.png", _png(color))}
        )

    def _cover(self):
        self.custom_list.refresh_from_db()
        return self.custom_list.cover_image

    def test_uploaded_cover_shows_on_the_lists_page(self):
        self._upload()
        cover = self._cover()
        self.assertTrue(local_covers.is_local(cover))
        self.assertContains(self.client.get(reverse("lists")), cover)
        self.assertEqual(
            self.client.get(
                reverse("list_cover_image", args=[self.custom_list.id])
            ).json(),
            {"image": cover},
        )

    def test_the_lists_titles_are_offered(self):
        response = self.client.get(
            reverse("list_cover_candidates", args=[self.custom_list.id]),
            {"format": "json"},
        )
        self.assertEqual(
            [row["title"] for row in response.json()["candidates"]],
            ["Film 1", "Film 2"],
        )

    def test_a_picked_title_is_copied_from_its_original_address(self):
        """With the image cache on, the picker offers Floppy's own address."""
        original = "https://image.tmdb.org/t/p/w500/2.jpg"
        with override_settings(IMAGE_CACHE_ENABLED=True):
            offered = reverse(
                "image_cache", kwargs={"token": image_cache._token_for_url(original)}
            )
        response = type("Response", (), {"headers": {"Content-Type": "image/png"}})
        with patch(
            "app.local_covers._fetch", return_value=(response, _png())
        ) as fetch:
            self.client.post(self.url, {"cover_url": offered})
        self.assertEqual(fetch.call_args.args[0], original)
        self.assertTrue(local_covers.is_local(self._cover()))

    def test_a_title_with_its_own_uploaded_cover_can_be_picked(self):
        stored = local_covers.store_bytes(_png("blue"))
        Item.objects.filter(media_id="2").update(image=stored)
        self.client.post(self.url, {"cover_url": f"http://testserver{stored}"})
        self.assertEqual(self._cover(), stored)

    def test_removing_the_cover_goes_back_to_the_first_title(self):
        self._upload()
        name = self._cover().removeprefix(local_covers.COVER_URL_PREFIX)
        self.client.post(self.url, {"remove_cover": "1"})
        self.assertEqual(self._cover(), "")
        self.assertIsNone(local_covers.path_for(name))

    def test_a_file_a_list_still_uses_is_kept(self):
        self._upload()
        cover = self._cover()
        local_covers.discard_if_unused(cover)
        self.assertIsNotNone(
            local_covers.path_for(cover.removeprefix(local_covers.COVER_URL_PREFIX))
        )

    def test_a_bad_file_changes_nothing(self):
        self.client.post(
            self.url, {"cover_file": SimpleUploadedFile("a.png", b"not a picture")}
        )
        self.assertEqual(self._cover(), "")

    def test_only_editors_can_change_it(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self._upload().status_code, 404)
        self.assertEqual(self.client.get(self.api_url).status_code, 403)
        self.assertEqual(self.client.delete(self.api_url).status_code, 403)

    def test_api_round_trip(self):
        response = self.client.post(
            self.api_url, {"cover_file": SimpleUploadedFile("a.png", _png())}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(self.client.get(self.api_url).json()["custom"])
        listed = self.client.get(f"/api/v1/lists/{self.custom_list.id}/").json()
        self.assertIn(self._cover(), listed["image"])
        self.assertEqual(self.client.delete(self.api_url).status_code, 204)
        self.assertFalse(self.client.get(self.api_url).json()["custom"])

    def test_edit_form_offers_the_picker(self):
        response = self.client.get(
            reverse("list_edit_form", args=[self.custom_list.id])
        )
        self.assertContains(response, self.url)
        self.assertNotContains(response, 'name="remove_cover"')
