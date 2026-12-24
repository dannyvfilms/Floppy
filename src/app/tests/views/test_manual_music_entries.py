"""Manual Artist -> Album -> Track music entries and their private catalog."""

from http import HTTPStatus as HTTP  # noqa: N814

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.tests.base import FloppyApiTestCase
from app.models import (
    Album,
    Artist,
    Item,
    MediaTypes,
    Music,
    Sources,
    Status,
    Track,
)


class ManualMusicEntryTests(TestCase):
    """The web Custom Entry form creates a real music hierarchy."""

    def setUp(self):
        self.credentials = {"username": "music-user", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def _post(self, **overrides):
        data = {
            "media_type": MediaTypes.MUSIC.value,
            "title": "Example Song",
            "status": Status.COMPLETED.value,
        }
        data.update(overrides)
        return self.client.post(reverse("create_entry"), data, follow=True)

    def test_new_artist_new_album_and_track(self):
        response = self._post(
            new_artist_name="Example Artist",
            new_album_title="Example Album",
            track_number="1",
            disc_number="1",
        )

        self.assertRedirects(response, reverse("create_entry"))
        artist = Artist.objects.get(name="Example Artist")
        self.assertEqual(artist.source, Sources.MANUAL.value)
        self.assertEqual(artist.owner, self.user)
        album = Album.objects.get(title="Example Album")
        self.assertEqual(album.artist, artist)
        self.assertEqual(album.source, Sources.MANUAL.value)
        self.assertEqual(album.owner, self.user)
        track = Track.objects.get(title="Example Song")
        self.assertEqual(track.artist, artist)
        self.assertEqual(track.album, album)
        self.assertEqual(track.track_number, 1)
        self.assertEqual(track.source, Sources.MANUAL.value)
        self.assertEqual(track.owner, self.user)
        music = Music.objects.get(user=self.user, track=track)
        self.assertEqual(music.item.source, Sources.MANUAL.value)
        self.assertEqual(music.artist, artist)
        self.assertEqual(music.album, album)
        self.assertEqual(music.item.media_type, MediaTypes.MUSIC.value)
        self.assertEqual(
            Item.objects.filter(media_type=MediaTypes.MUSIC.value).count(),
            1,
        )

        from app.templatetags.app_tags import music_album_url

        album_page = self.client.get(music_album_url(album))
        self.assertEqual(album_page.status_code, 200)

    def test_albumless_track_is_routable_and_on_the_artist_page(self):
        self._post(new_artist_name="Lone Artist", track_number="")

        track = Track.objects.get(title="Example Song")
        self.assertIsNone(track.album)
        self.assertIsNone(track.track_number)
        music = Music.objects.get(user=self.user, track=track)
        self.assertIsNone(music.album)

        artist = track.artist
        artist_url = reverse(
            "music_artist_details",
            args=[artist.id, "lone-artist"],
        )
        self.assertContains(self.client.get(artist_url), "Example Song")

        from app.templatetags.app_tags import music_track_url

        track_url = music_track_url(track)
        response = self.client.get(track_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Example Song")
        self.assertContains(response, "Lone Artist")

        item_id = music.item_id
        history_before = music.history.count()
        play_response = self.client.post(
            reverse("music_track_play", args=[track.id]),
            follow=True,
        )
        self.assertEqual(play_response.status_code, 200)
        music.refresh_from_db()
        self.assertEqual(music.item_id, item_id)
        self.assertEqual(music.history.count(), history_before + 1)
        self.assertEqual(
            Item.objects.filter(media_type=MediaTypes.MUSIC.value).count(),
            1,
        )
        from app import statistics_refresh

        stats = statistics_refresh.refresh_statistics_cache(
            self.user.id, "All Time",
        )["music_consumption"]
        self.assertEqual(stats["top_artists"][0]["name"], "Lone Artist")
        self.assertEqual(stats["top_tracks"][0]["title"], "Example Song")
        self.assertEqual(stats["top_albums"], [])

        self.assertEqual(self.client.get(reverse("history")).status_code, 200)
        self.assertEqual(self.client.get(reverse("statistics")).status_code, 200)

    def test_existing_provider_artist_and_album_get_a_private_manual_track(self):
        artist = Artist.objects.create(
            name="Provider Artist",
            musicbrainz_id="11111111-1111-1111-1111-111111111111",
        )
        album = Album.objects.create(title="Provider Album", artist=artist)

        self._post(
            parent_artist=str(artist.id),
            parent_album=str(album.id),
            title="Private Song",
        )

        track = Track.objects.get(title="Private Song")
        self.assertEqual(track.album, album)
        self.assertEqual(track.artist, artist)
        self.assertEqual(track.source, Sources.MANUAL.value)
        self.assertEqual(track.owner, self.user)

        other = get_user_model().objects.create_user(username="other-music-user")
        other_client = self.client_class()
        other_client.force_login(other)
        from app.models.music import visible_music_catalog

        self.assertFalse(
            visible_music_catalog(Track.objects.filter(id=track.id), other).exists(),
        )
        self.assertTrue(
            visible_music_catalog(Track.objects.filter(id=track.id), self.user).exists(),
        )

    def test_mismatched_album_is_rejected_without_rows(self):
        first = Artist.objects.create(name="First Artist")
        second = Artist.objects.create(name="Second Artist")
        album = Album.objects.create(title="Second Album", artist=second)

        response = self._post(
            parent_artist=str(first.id),
            parent_album=str(album.id),
        )

        self.assertEqual(response.status_code, HTTP.OK)
        self.assertFalse(Music.objects.filter(user=self.user).exists())
        self.assertFalse(Track.objects.filter(title="Example Song").exists())
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertTrue(messages)

    def test_track_position_conflict_rolls_back_the_new_manual_rows(self):
        artist = Artist.objects.create(name="Existing Artist")
        album = Album.objects.create(title="Existing Album", artist=artist)
        Track.objects.create(album=album, title="First", track_number=1)

        self._post(
            parent_artist=str(artist.id),
            parent_album=str(album.id),
            track_number="1",
        )

        self.assertEqual(Track.objects.filter(album=album).count(), 1)
        self.assertEqual(Album.objects.filter(title="Existing Album").count(), 1)
        self.assertFalse(Music.objects.filter(user=self.user).exists())

    def test_failed_tracking_validation_creates_no_catalog_rows(self):
        self._post(
            new_artist_name="Rollback Artist",
            new_album_title="Rollback",
            score="999",
        )

        self.assertFalse(Artist.objects.filter(name="Rollback Artist").exists())
        self.assertFalse(Album.objects.filter(title="Rollback").exists())


    def test_existing_artist_with_a_new_album(self):
        artist = Artist.objects.create(name="Existing Artist")

        self._post(
            parent_artist=str(artist.id),
            new_album_title="Brand New Album",
            track_number="1",
        )

        album = Album.objects.get(title="Brand New Album")
        self.assertEqual(album.artist, artist)
        self.assertEqual(album.source, Sources.MANUAL.value)
        self.assertEqual(album.owner, self.user)

    def test_repeating_a_new_artist_name_reuses_the_owner_manual_artist(self):
        self._post(new_artist_name="Repeat Artist", title="First Song")
        self._post(new_artist_name="repeat artist", title="Second Song")

        self.assertEqual(
            Artist.objects.filter(name__iexact="Repeat Artist").count(),
            1,
        )
        self.assertEqual(Music.objects.filter(user=self.user).count(), 2)
        self.assertEqual(
            Track.objects.filter(artist__name__iexact="Repeat Artist").count(),
            2,
        )

    def test_tracks_without_numbers_stay_null(self):
        self._post(
            new_artist_name="Numberless Artist",
            new_album_title="Numberless Album",
            title="First",
        )
        self._post(
            new_artist_name="Numberless Artist",
            new_album_title="Numberless Album",
            title="Second",
        )

        tracks = Track.objects.filter(title__in=["First", "Second"])
        self.assertEqual(tracks.count(), 2)
        self.assertEqual(
            [track.track_number for track in tracks],
            [None, None],
        )

    def test_private_artist_routes_are_hidden_from_another_user(self):
        self._post(
            new_artist_name="Private Artist",
            new_album_title="Private Album",
            title="Private Song",
        )
        artist = Artist.objects.get(name="Private Artist")
        album = Album.objects.get(title="Private Album")
        track = Track.objects.get(title="Private Song")

        from app.templatetags.app_tags import music_track_url

        other = get_user_model().objects.create_user(username="route-stranger")
        self.client.force_login(other)
        for url in (
            reverse("music_artist_details", args=[artist.id, "private-artist"]),
            reverse("music_album_details", args=[
                artist.id, "private-artist", album.id, "private-album",
            ]),
            music_track_url(track),
            reverse("music_album_track_rows", args=[album.id]),
            reverse("artist_track_modal", args=[artist.id]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, HTTP.NOT_FOUND)
        self.assertEqual(
            self.client.post(
                reverse("artist_save"),
                {"artist_id": artist.id, "status": Status.COMPLETED.value},
            ).status_code,
            HTTP.NOT_FOUND,
        )

class ManualMusicApiTests(FloppyApiTestCase):
    """The native create endpoint shares the same transaction and catalog."""

    def test_create_manual_music_through_api(self):
        response = self.call_api(
            "post",
            "api_search_manual_entry",
            payload={
                "media_type": MediaTypes.MUSIC.value,
                "title": "API Song",
                "new_artist_name": "API Artist",
                "new_album_title": "API Album",
                "track_number": 2,
                "status": Status.COMPLETED.value,
            },
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, HTTP.CREATED)
        payload = response.json()
        self.assertIsNotNone(payload["music_id"])
        track = Track.objects.get(id=payload["track_id"])
        self.assertEqual(track.title, "API Song")
        self.assertEqual(track.album.title, "API Album")
        self.assertEqual(track.artist.name, "API Artist")

    def test_album_picker_is_owner_scoped(self):
        Artist.objects.create(name="Private Artist", source=Sources.MANUAL.value, owner=self.user1)
        response = self.call_api(
            "get",
            "api_search_parents",
            params={"kind": "artist", "q": "Private"},
            headers=self.auth_headers2,
        )
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertEqual(response.json()["results"], [])

    def test_private_manual_catalog_is_hidden_from_another_user(self):
        created = self.call_api(
            "post",
            "api_search_manual_entry",
            payload={
                "media_type": MediaTypes.MUSIC.value,
                "title": "Hidden Song",
                "new_artist_name": "Hidden Artist",
                "new_album_title": "Hidden Album",
                "status": Status.COMPLETED.value,
            },
            headers=self.auth_headers,
        )
        self.assertEqual(created.status_code, HTTP.CREATED)
        payload = created.json()

        self.assertEqual(
            self.call_api(
                "get",
                "api_music_artist_detail",
                args=(payload["artist_id"],),
                headers=self.auth_headers2,
            ).status_code,
            HTTP.NOT_FOUND,
        )
        self.assertEqual(
            self.call_api(
                "get",
                "api_music_album_detail",
                args=(payload["album_id"],),
                headers=self.auth_headers2,
            ).status_code,
            HTTP.NOT_FOUND,
        )
        self.assertEqual(
            self.call_api(
                "get",
                "api_music_track_detail",
                args=(payload["track_id"],),
                headers=self.auth_headers2,
            ).status_code,
            HTTP.NOT_FOUND,
        )
        self.assertEqual(
            self.call_api(
                "get",
                "api_music_track_detail",
                args=(payload["track_id"],),
                headers=self.auth_headers,
            ).status_code,
            HTTP.OK,
        )

    def test_albumless_manual_track_records_a_listen_on_the_same_row(self):
        created = self.call_api(
            "post",
            "api_search_manual_entry",
            payload={
                "media_type": MediaTypes.MUSIC.value,
                "title": "Device Song",
                "new_artist_name": "Device Artist",
                "status": Status.COMPLETED.value,
            },
            headers=self.auth_headers,
        )
        self.assertEqual(created.status_code, HTTP.CREATED)
        payload = created.json()
        music = Music.objects.get(id=payload["music_id"], user=self.user1)
        item_id = music.item_id
        history_before = music.history.count()

        response = self.call_api(
            "post",
            "api_music_track_plays",
            args=(payload["track_id"],),
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, HTTP.CREATED)
        music.refresh_from_db()
        self.assertEqual(music.item_id, item_id)
        self.assertEqual(music.history.count(), history_before + 1)
        self.assertEqual(
            Item.objects.filter(media_type=MediaTypes.MUSIC.value).count(),
            1,
        )

    def test_private_manual_track_under_provider_album_has_a_scoped_tracklist(self):
        artist = Artist.objects.create(
            name="Shared Artist",
            musicbrainz_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        )
        album = Album.objects.create(
            title="Shared Album",
            artist=artist,
            tracks_populated=True,
        )
        provider_track = Track.objects.create(
            album=album,
            title="Provider Song",
            track_number=1,
        )
        created = self.call_api(
            "post",
            "api_search_manual_entry",
            payload={
                "media_type": MediaTypes.MUSIC.value,
                "title": "My Private Song",
                "parent_artist": artist.id,
                "parent_album": album.id,
                "track_number": 2,
                "status": Status.COMPLETED.value,
            },
            headers=self.auth_headers,
        )
        self.assertEqual(created.status_code, HTTP.CREATED)

        own = self.call_api(
            "get",
            "api_music_album_tracks",
            args=(album.id,),
            headers=self.auth_headers,
        )
        other = self.call_api(
            "get",
            "api_music_album_tracks",
            args=(album.id,),
            headers=self.auth_headers2,
        )

        self.assertEqual(
            {row["title"] for row in own.json()["results"]},
            {"Provider Song", "My Private Song"},
        )
        self.assertEqual(
            {row["title"] for row in other.json()["results"]},
            {"Provider Song"},
        )
        self.assertEqual(provider_track.album, album)



class ManualTrackProviderSyncTests(TestCase):
    """Provider tracklist rebuilds never overwrite a manual track."""

    def test_provider_sync_keeps_the_manual_track_and_its_metadata(self):
        from unittest.mock import patch

        from app.services.music import populate_album_tracks

        user = get_user_model().objects.create_user(username="sync-owner")
        artist = Artist.objects.create(
            name="Shared Artist",
            musicbrainz_id="bbbbbbbb-cccc-dddd-eeee-ffffffffffff",
        )
        album = Album.objects.create(
            title="Shared Album",
            artist=artist,
            musicbrainz_release_id="release-id",
        )
        manual = Track.objects.create(
            album=album,
            artist=artist,
            title="My Recording",
            track_number=1,
            disc_number=1,
            source=Sources.MANUAL.value,
            owner=user,
        )
        release = {
            "tracks": [
                {
                    "title": "Provider Recording",
                    "track_number": 1,
                    "disc_number": 1,
                    "recording_id": "recording-id",
                },
            ],
            "image": "",
            "genres": [],
        }

        with patch(
            "app.providers.musicbrainz.get_release",
            return_value=release,
        ):
            populate_album_tracks(album)

        manual.refresh_from_db()
        self.assertEqual(manual.title, "My Recording")
        self.assertEqual(manual.owner, user)
        self.assertEqual(manual.track_number, 1)
        provider = Track.objects.get(title="Provider Recording")
        self.assertIsNone(provider.track_number)
        self.assertEqual(provider.source, Sources.MUSICBRAINZ.value)
