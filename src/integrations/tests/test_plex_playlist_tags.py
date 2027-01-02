from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.models import (
    Album,
    Artist,
    CollectionEntry,
    Item,
    ItemTag,
    MediaTypes,
    Music,
    Sources,
    Tag,
    Track,
)
from integrations import plex as plex_api
from integrations import plex_playlist_tags
from integrations.models import PlexAccount

SERVER = "server-1"


def _response(payload, status=200):
    response = Mock()
    response.status_code = status
    response.headers = {"Content-Type": "application/json"}
    response.json.return_value = {"MediaContainer": payload}
    response.raise_for_status.return_value = None
    return response


def _entry(title, artist="Artist", album="Album", rating_key="900", **extra):
    return {
        "title": title,
        "grandparentTitle": artist,
        "parentTitle": album,
        "ratingKey": rating_key,
        **extra,
    }


class LibraryMixin:
    def add_track(self, title, artist="Artist", album="Album", media_id=None,
                  recording_id=None, user=None):
        number = Item.objects.count() + 1
        item = Item.objects.create(
            media_id=media_id or f"slug-{number}",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MUSIC.value,
            title=title,
        )
        artist_row, _ = Artist.objects.get_or_create(name=artist)
        album_row, _ = Album.objects.get_or_create(title=album, artist=artist_row)
        track = None
        if recording_id:
            track = Track.objects.create(
                title=title, album=album_row, musicbrainz_recording_id=recording_id,
            )
        Music.objects.create(
            user=user or self.user, item=item, artist=artist_row,
            album=album_row, track=track,
        )
        return item


class MatchingTests(LibraryMixin, TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("u", password="p")

    def match(self, entry):
        tracks, unclear = plex_playlist_tags.LibraryIndex(self.user).match(entry)
        return {track.item_id for track in tracks}, unclear

    def test_musicbrainz_id_wins_over_a_different_title(self):
        item = self.add_track("Old Name", recording_id="abc-123")
        entry = _entry("New Name", Guid=[{"id": "mbid://ABC-123"}])

        self.assertEqual(self.match(entry), ({item.id}, False))

    def test_plex_id_needs_the_title_to_agree(self):
        item = self.add_track("Song", artist="Someone", media_id="900")

        self.assertEqual(self.match(_entry("Song", artist="Else")), ({item.id}, False))
        self.assertEqual(self.match(_entry("Other", artist="Else")), (set(), False))

    def test_cached_collection_rating_key(self):
        item = self.add_track("Song", artist="Someone")
        CollectionEntry.objects.create(
            user=self.user, item=item, plex_rating_key="77",
        )

        entry = _entry("Song", artist="Else", rating_key="77")

        self.assertEqual(self.match(entry), ({item.id}, False))

    def test_title_and_artist_ignore_case_and_spaces(self):
        item = self.add_track("Blue  Monday", artist="New Order")

        entry = _entry("blue monday", artist="NEW ORDER ")

        self.assertEqual(self.match(entry), ({item.id}, False))

    def test_soundtrack_uses_the_track_artist(self):
        item = self.add_track("Song", artist="Real Artist", album="Compilation")

        entry = _entry(
            "Song", artist="Various Artists", album="Soundtrack",
            originalTitle="Real Artist",
        )

        self.assertEqual(self.match(entry), ({item.id}, False))

    def test_various_artists_alone_needs_the_same_album(self):
        item = self.add_track("Intro", artist="Various Artists", album="One")

        self.assertEqual(
            self.match(_entry("Intro", artist="Various Artists", album="One")),
            ({item.id}, False),
        )
        self.assertEqual(
            self.match(_entry("Intro", artist="Various Artists", album="Two")),
            (set(), False),
        )

    def test_same_song_on_two_albums_matches_both(self):
        first = self.add_track("Song", album="One")
        second = self.add_track("Song", album="Two")

        self.assertEqual(
            self.match(_entry("Song", album="One")),
            ({first.id, second.id}, False),
        )

    def test_different_recordings_are_decided_by_album_or_left_out(self):
        first = self.add_track("Song", album="One", recording_id="r-1")
        self.add_track("Song", album="Two", recording_id="r-2")

        self.assertEqual(self.match(_entry("Song", album="One")), ({first.id}, False))
        self.assertEqual(self.match(_entry("Song", album="Three")), (set(), True))

    def test_another_users_music_never_matches(self):
        other = get_user_model().objects.create_user("other", password="p")
        self.add_track("Song", user=other)

        self.assertEqual(self.match(_entry("Song")), (set(), False))


class PagingTests(TestCase):
    @patch("integrations.plex.requests.get")
    def test_reads_every_page(self, mock_get):
        mock_get.side_effect = [
            _response({"totalSize": 3, "Metadata": [_entry("A"), _entry("B")]}),
            _response({"totalSize": 3, "Metadata": [_entry("C")]}),
        ]

        with patch("integrations.plex.send_to_self_hosted", lambda fn, *a, **k: fn(*a, **k)):
            tracks = plex_api.fetch_playlist_tracks("t", "http://plex", "5")

        self.assertEqual([track["title"] for track in tracks], ["A", "B", "C"])
        self.assertEqual(
            mock_get.call_args.kwargs["params"]["X-Plex-Container-Start"], 2,
        )


class PreviewViewTests(LibraryMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("u", password="p")
        self.client.force_login(self.user)
        PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="u",
            sections=[{
                "type": "artist", "machine_identifier": SERVER,
                "server_name": "Home", "uri": "http://plex", "access_token": "t",
            }],
        )

    def post(self, step="preview", playlists="5"):
        with (
            patch("integrations.plex.fetch_audio_playlists", return_value=[
                {"ratingKey": "5", "title": "K-ROSE", "leafCount": 2},
            ]),
            patch("integrations.plex.fetch_playlist_tracks", return_value=[
                _entry("Song"), _entry("Missing"),
            ]),
        ):
            return self.client.post(
                reverse(f"plex_playlist_tags_{step}"),
                {"machine_identifier": SERVER, "playlists": playlists},
            ).json()

    def test_preview_counts_add_up_and_write_nothing(self):
        self.add_track("Song")
        Tag.objects.create(user=self.user, name="Mine")
        counts = (Item.objects.count(), Music.objects.count(), Tag.objects.count())

        result = self.post()["playlists"][0]

        self.assertEqual(result["total"], 2)
        self.assertEqual([row["title"] for row in result["matched"]], ["Song · Artist"])
        self.assertEqual(result["unmatched"], [{"title": "Missing · Artist"}])
        self.assertEqual(
            (Item.objects.count(), Music.objects.count(), Tag.objects.count()), counts,
        )
        self.assertFalse(ItemTag.objects.exists())

    def test_only_listed_playlists_are_read(self):
        self.assertIn("gone", self.post(playlists="999")["error"])

    def test_track_limit(self):
        with patch.object(plex_playlist_tags, "MAX_TRACKS", 1):
            self.assertIn("Too many", self.post()["error"])

    def test_server_list_and_unknown_server(self):
        reply = self.client.get(reverse("plex_playlist_tags_targets")).json()
        self.assertEqual(reply, {"servers": [{"value": SERVER, "label": "Home"}]})

        reply = self.client.post(
            reverse("plex_playlist_tags_playlists"), {"machine_identifier": "x"},
        ).json()
        self.assertIn("Refresh", reply["error"])

    def test_app_route_and_import_tab(self):
        url = reverse("api_plex_playlist_tags", args=["targets"])
        self.assertEqual(self.client.get(url).json()["servers"][0]["value"], SERVER)

        page = self.client.get(
            reverse("provider_detail", args=["plex"]) + "?tab=import",
        )
        self.assertContains(page, "playlistTags")

    def test_anonymous_requests_are_refused(self):
        self.client.logout()

        response = self.client.get(reverse("plex_playlist_tags_targets"))

        self.assertEqual(response.status_code, 302)
