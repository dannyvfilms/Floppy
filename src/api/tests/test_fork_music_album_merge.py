# FORK: tests for the manual duplicate-album merge endpoints (issue #1714).
import json
from http import HTTPStatus as HTTP  # noqa: N814

from django.contrib.auth import get_user_model

from app.models import Album, Artist

from .base import FloppyApiTestCase

GROUP = "11111111-1111-1111-1111-111111111111"
GROUP_2 = "22222222-2222-2222-2222-222222222222"


class ArtistAlbumMergeApiTests(FloppyApiTestCase):
    """Candidates, preview and merge are superuser-session only."""

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser(
            username="merge-api-admin",
            email="merge-admin@example.com",
            password="pw",
        )
        self.artist = Artist.objects.create(name="Merge API Artist")
        self.known = Album.objects.create(
            title="Duplicate LP",
            artist=self.artist,
            musicbrainz_release_group_id=GROUP,
            release_type="Album",
        )
        self.unknown = Album.objects.create(title="Duplicate LP", artist=self.artist)
        self.known.tracklist.create(title="One", track_number=1)
        self.unknown.tracklist.create(title="One", track_number=1)

    def _post(self, url_name, payload):
        return self.client.post(
            self._url(url_name),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def _url(self, url_name):
        from django.urls import reverse

        return reverse(url_name, args=[self.artist.id])

    def test_candidates_preview_and_merge_for_superuser(self):
        self.client.force_login(self.admin)
        candidates = self.client.get(self._url("api_music_artist_album_merge_candidates"))
        self.assertEqual(candidates.status_code, HTTP.OK)
        groups = candidates.json()["groups"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["albums"]), 2)
        self.assertEqual(groups[0]["albums"][0]["track_count"], 1)

        preview = self._post(
            "api_music_artist_album_merge_preview",
            {"source_album_id": self.unknown.id, "survivor_album_id": self.known.id},
        )
        self.assertEqual(preview.status_code, HTTP.OK)
        plan = preview.json()
        self.assertTrue(plan["eligible"], plan["blocked_reasons"])
        self.assertEqual(plan["counts"]["matched_tracks"], 1)
        self.assertEqual(plan["source"]["id"], self.unknown.id)

        merged = self._post(
            "api_music_artist_album_merges",
            {"source_album_id": self.unknown.id, "survivor_album_id": self.known.id},
        )
        self.assertEqual(merged.status_code, HTTP.OK)
        self.assertEqual(merged.json()["survivor"]["id"], self.known.id)
        self.assertFalse(Album.objects.filter(id=self.unknown.id).exists())

    def test_non_superuser_is_refused_and_nothing_merges(self):
        self.client.force_login(self.user1)
        candidates = self.client.get(self._url("api_music_artist_album_merge_candidates"))
        self.assertEqual(candidates.status_code, HTTP.FORBIDDEN)
        merged = self._post(
            "api_music_artist_album_merges",
            {"source_album_id": self.unknown.id, "survivor_album_id": self.known.id},
        )
        self.assertEqual(merged.status_code, HTTP.FORBIDDEN)
        self.assertTrue(Album.objects.filter(id=self.unknown.id).exists())

    def test_demo_superuser_is_refused(self):
        demo_admin = get_user_model().objects.create_superuser(
            username="merge-api-demo",
            email="merge-demo@example.com",
            password="pw",
            is_demo=True,
        )
        self.client.force_login(demo_admin)
        merged = self._post(
            "api_music_artist_album_merges",
            {"source_album_id": self.unknown.id, "survivor_album_id": self.known.id},
        )
        self.assertEqual(merged.status_code, HTTP.FORBIDDEN)
        self.assertTrue(Album.objects.filter(id=self.unknown.id).exists())

    def test_conflicting_release_groups_return_conflict(self):
        other = Album.objects.create(
            title="Duplicate LP",
            artist=self.artist,
            musicbrainz_release_group_id=GROUP_2,
        )
        self.client.force_login(self.admin)
        merged = self._post(
            "api_music_artist_album_merges",
            {"source_album_id": other.id, "survivor_album_id": self.known.id},
        )
        self.assertEqual(merged.status_code, HTTP.CONFLICT)
        self.assertTrue(merged.json()["blocked_reasons"])
        self.assertTrue(Album.objects.filter(id=other.id).exists())

    def test_pair_must_belong_to_this_artist(self):
        outsider = Album.objects.create(title="Elsewhere")
        self.client.force_login(self.admin)
        merged = self._post(
            "api_music_artist_album_merges",
            {"source_album_id": outsider.id, "survivor_album_id": self.known.id},
        )
        self.assertEqual(merged.status_code, HTTP.NOT_FOUND)

    def test_artist_detail_reports_can_merge_for_superuser_only(self):
        self.client.force_login(self.admin)
        detail = self.client.get(self._url("api_music_artist_detail"))
        self.assertEqual(detail.status_code, HTTP.OK)
        self.assertTrue(detail.json()["can_merge_albums"])

        self.client.force_login(self.user1)
        detail = self.client.get(self._url("api_music_artist_detail"))
        self.assertFalse(detail.json()["can_merge_albums"])
