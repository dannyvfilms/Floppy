"""A tag's display name, artwork and the media types that use it."""

import io
import shutil
import tempfile
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from app import local_covers, tag_presentation
from app.models import Item, ItemTag, MediaTypes, Music, Sources, Tag
from app.statistics_rankings import _present_tags, build_statistics_rankings


def _png():
    body = io.BytesIO()
    Image.new("RGB", (20, 30), "red").save(body, "PNG")
    return body.getvalue()


class TagPresentationTests(TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        settings = override_settings(FLOPPY_DATA_DIR=folder)
        settings.enable()
        self.addCleanup(settings.disable)
        users = get_user_model().objects
        self.user = users.create_user("owner", password="pw-12345")
        self.other = users.create_user("other", password="pw-12345")
        self.client.force_login(self.user)
        self.tag = Tag.objects.create(user=self.user, name="ost")
        self.url = reverse("api_tag_detail", args=[self.tag.id])
        self.cover_url = reverse("api_tag_cover", args=[self.tag.id])
        self.song = self._item("1", MediaTypes.MUSIC.value)
        ItemTag.objects.create(tag=self.tag, item=self.song)

    def _item(self, media_id, media_type, **extra):
        return Item.objects.create(
            media_id=media_id,
            source=Sources.MANUAL.value,
            media_type=media_type,
            title=f"Title {media_id}",
            image="https://example.com/a.jpg",
            **extra,
        )

    def _upload(self):
        return self.client.post(
            self.cover_url,
            {"cover_file": SimpleUploadedFile("a.png", _png(), "image/png")},
        )

    def test_display_name_is_set_without_renaming_the_tag(self):
        response = self.client.patch(
            self.url, {"display_name": "  Film  Scores "}, content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.tag.refresh_from_db()
        self.assertEqual((self.tag.name, self.tag.label), ("ost", "Film Scores"))
        self.client.patch(self.url, {"display_name": ""}, content_type="application/json")
        self.tag.refresh_from_db()
        self.assertEqual(self.tag.label, "ost")

    def test_rename_alone_keeps_the_display_name(self):
        Tag.objects.filter(pk=self.tag.pk).update(display_name="Scores")
        self.client.patch(self.url, {"name": "scores"}, content_type="application/json")
        self.tag.refresh_from_db()
        self.assertEqual((self.tag.name, self.tag.display_name), ("scores", "Scores"))

    def test_list_reports_media_types(self):
        episode = self._item("2", MediaTypes.EPISODE.value, season_number=1, episode_number=1)
        ItemTag.objects.create(tag=self.tag, item=episode)
        rows = self.client.get(reverse("api_tags")).json()["results"]
        self.assertEqual(sorted(rows[0]["media_types"]), ["music", "tv"])

    def test_artwork_upload_offer_and_removal(self):
        offered = self.client.get(self.cover_url).json()
        self.assertEqual([row["title"] for row in offered["candidates"]], ["Title 1"])
        self.assertEqual(self._upload().status_code, 200)
        image = Tag.objects.get(pk=self.tag.pk).cover_image
        self.assertTrue(local_covers.is_local(image))
        path = local_covers.path_for(image.removeprefix(local_covers.COVER_URL_PREFIX))
        self.assertTrue(path.exists())
        self.assertEqual(self.client.delete(self.cover_url).status_code, 204)
        self.assertFalse(path.exists())

    def test_deleting_the_tag_removes_its_file(self):
        self._upload()
        image = Tag.objects.get(pk=self.tag.pk).cover_image
        path = local_covers.path_for(image.removeprefix(local_covers.COVER_URL_PREFIX))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.delete(self.url)
        self.assertFalse(path.exists())

    def test_another_user_cannot_reach_the_tag(self):
        self.client.force_login(self.other)
        for response in (
            self.client.get(self.cover_url),
            self._upload(),
            self.client.delete(self.cover_url),
            self.client.patch(self.url, {"display_name": "x"}, content_type="application/json"),
        ):
            self.assertEqual(response.status_code, 404)

    def test_statistics_groups_show_display_name_and_artwork(self):
        Tag.objects.filter(pk=self.tag.pk).update(
            display_name="Film Scores", cover_image="/covers/a.png",
        )
        group = {"group": "ost", "title": "ost"}
        _present_tags(self.user, {"tags": {"music": [group]}})
        self.assertEqual(group["title"], "Film Scores")
        self.assertIn("a.png", group["cover"])

    def test_listened_tracks_rank_under_their_tags(self):
        [track] = Music.objects.bulk_create(
            [Music(user=self.user, item=self.song)],
        )
        Tag.objects.filter(pk=self.tag.pk).update(display_name="Film Scores")
        acc = SimpleNamespace(
            top_played_by_type={},
            minutes_by_type={"music": 4},
            podcast_rollups={"shows": {}},
            music_rollups={
                "tracks": {
                    track.id: {"id": track.id, "title": "Song", "minutes": 4, "plays": 1},
                },
            },
        )

        rankings = build_statistics_rankings(acc, self.user, [], None, None)

        [group] = rankings["interests"]["tags"]["music"]
        self.assertEqual((group["title"], group["minutes"]), ("Film Scores", 4))

    def test_picker_type_for_an_item(self):
        episode = self._item("3", MediaTypes.EPISODE.value, season_number=1, episode_number=1)
        self.assertEqual(tag_presentation.item_type_key(self.user, episode), "tv")
