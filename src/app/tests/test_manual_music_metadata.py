"""Relinking an existing manual music item preserves its tracking history."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.tests.base import FloppyApiTestCase
from app import custom_metadata
from app.models import (
    Album,
    Artist,
    CollectionEntry,
    Item,
    ItemTag,
    MediaTypes,
    Music,
    Sources,
    Status,
    Tag,
    Track,
)


class ManualMusicMetadataTests(TestCase):
    """The metadata editor attaches relationships in place, never replacing rows."""

    def setUp(self):
        self.credentials = {"username": "metadata-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
        self.item = Item.objects.create(
            media_id="manual-music-item",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MUSIC.value,
            title="Old Song",
            image="https://example.com/old.jpg",
        )
        self.music = Music.objects.create(
            user=self.user,
            item=self.item,
            status=Status.COMPLETED.value,
            score=8,
            notes="Keep these notes",
            start_date=timezone.now(),
            end_date=timezone.now(),
        )
        self.music.end_date = timezone.now()
        self.music.save()
        self.tag = Tag.objects.create(user=self.user, name="private")
        ItemTag.objects.create(tag=self.tag, item=self.item)
        CollectionEntry.objects.create(user=self.user, item=self.item)
        self.item_id = self.item.id
        self.music_id = self.music.id
        self.media_id = self.item.media_id
        self.history_count = self.music.history.count()

    def _relink(self, **overrides):
        data = {
            "metadata-artist_name": "Corrected Artist",
            "metadata-album_title": "Corrected Album",
            "metadata-track_number": "2",
            "metadata-disc_number": "1",
            "return_url": reverse("create_entry"),
        }
        data.update(overrides)
        return self.client.post(
            reverse("update_manual_item_metadata", args=[self.item.id]),
            data,
            follow=True,
        )

    def test_the_editor_shows_the_current_catalog_links(self):
        self._relink()

        payload = custom_metadata.editor_payload(self.item, self.user)

        values = {field["name"]: field["value"] for field in payload["fields"]}
        self.assertEqual(values["artist_name"], "Corrected Artist")
        self.assertEqual(values["album_title"], "Corrected Album")
        self.assertEqual(values["track_number"], "2")

    def test_a_provider_track_does_not_offer_catalog_links(self):
        item = Item.objects.create(
            media_id="provider-track",
            source=Sources.MUSICBRAINZ.value,
            media_type=MediaTypes.MUSIC.value,
            title="Provider Song",
        )

        payload = custom_metadata.editor_payload(item, self.user)

        names = {field["name"] for field in payload["fields"]}
        self.assertIn("title", names)
        self.assertFalse(names & custom_metadata.MUSIC_RELATION_FIELDS)

    def test_relink_attaches_artist_album_and_track_in_place(self):
        response = self._relink()

        self.assertEqual(response.status_code, 200)
        self.item.refresh_from_db()
        self.music.refresh_from_db()
        self.assertEqual(self.item.id, self.item_id)
        self.assertEqual(self.item.media_id, self.media_id)
        self.assertEqual(self.item.source, Sources.MANUAL.value)
        self.assertEqual(self.item.title, "Old Song")
        self.assertEqual(self.music.id, self.music_id)
        self.assertEqual(self.music.score, 8)
        self.assertEqual(self.music.notes, "Keep these notes")
        self.assertEqual(self.music.history.count(), self.history_count)

        artist = Artist.objects.get(name="Corrected Artist")
        album = Album.objects.get(title="Corrected Album")
        track = Track.objects.get(title="Old Song")
        self.assertEqual(artist.source, Sources.MANUAL.value)
        self.assertEqual(artist.owner, self.user)
        self.assertEqual(album.artist, artist)
        self.assertEqual(album.source, Sources.MANUAL.value)
        self.assertEqual(track.artist, artist)
        self.assertEqual(track.album, album)
        self.assertEqual(track.track_number, 2)
        self.assertEqual(self.music.artist, artist)
        self.assertEqual(self.music.album, album)
        self.assertEqual(self.music.track, track)

        self.assertEqual(Item.objects.filter(pk=self.item_id).count(), 1)
        self.assertTrue(ItemTag.objects.filter(item=self.item, tag=self.tag).exists())
        self.assertTrue(CollectionEntry.objects.filter(item=self.item).exists())

    def test_relink_reuses_the_same_manual_track(self):
        self._relink()
        first_track = Track.objects.get(title="Old Song")

        self._relink(
            **{
                "metadata-album_title": "Another Album",
                "metadata-track_number": "3",
            },
        )

        track = Track.objects.get(title="Old Song")
        self.assertEqual(track.id, first_track.id)
        self.assertEqual(track.album.title, "Another Album")
        self.assertEqual(track.track_number, 3)
        self.assertEqual(self.music.history.count(), self.history_count)

    def test_relink_does_not_create_another_listen(self):
        self._relink()
        self.music.refresh_from_db()
        self.assertEqual(self.music.history.count(), self.history_count)

    def test_track_modal_offers_the_relationship_editor(self):
        response = self.client.get(
            reverse(
                "track_modal",
                args=[Sources.MANUAL.value, MediaTypes.MUSIC.value, self.media_id],
            ),
        )

        self.assertEqual(response.status_code, 200)
        form = response.context["manual_metadata_form"]
        self.assertIsNotNone(form)
        self.assertIn("artist_name", form.fields)
        self.assertIn("album_title", form.fields)
        self.assertIn("track_number", form.fields)


class ManualMusicMetadataApiTests(FloppyApiTestCase):
    """The app's metadata endpoint relinks the same tracked row, never a copy."""

    def _create_manual_music(self):
        item = Item.objects.create(
            media_id="api-manual-music-item",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MUSIC.value,
            title="API Old Song",
        )
        music = Music.objects.create(
            user=self.user1,
            item=item,
            status=Status.COMPLETED.value,
            end_date=timezone.now(),
        )
        return item, music

    def test_api_relinks_relationships_without_creating_a_listen(self):
        item, music = self._create_manual_music()
        history_count = music.history.count()

        response = self.call_api(
            "patch",
            "api_item_metadata",
            args=(item.id,),
            payload={
                "artist_name": "API Artist",
                "album_title": "API Album",
                "track_number": 4,
                "disc_number": 1,
            },
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, 200)
        music.refresh_from_db()
        self.assertEqual(music.id, music.id)
        self.assertEqual(music.artist.name, "API Artist")
        self.assertEqual(music.album.title, "API Album")
        self.assertEqual(music.track.track_number, 4)
        self.assertEqual(music.track.source, Sources.MANUAL.value)
        self.assertEqual(music.history.count(), history_count)
        self.assertEqual(Item.objects.filter(pk=item.id).count(), 1)

    def test_another_user_cannot_relink_the_item(self):
        item, _music = self._create_manual_music()

        response = self.call_api(
            "patch",
            "api_item_metadata",
            args=(item.id,),
            payload={"artist_name": "Stolen Artist"},
            headers=self.auth_headers2,
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(Artist.objects.filter(name="Stolen Artist").exists())
