"""Issue #1714: the shared album merge service and its manual action.

Covers eligibility (automatic vs manual), validated track mapping, lossless
per-user folds for two users, release-preference migration, rollback on a
blocked plan, the durable alias after a cache flush, and reimport protection.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app import music_page_repair
from app.models import (
    Album,
    AlbumArtist,
    AlbumMergeAlias,
    AlbumTracker,
    Artist,
    Item,
    MediaTypes,
    Music,
    MusicReleasePreference,
    Sources,
    Status,
    Track,
)
from app.services.album_merge import (
    AlbumMergeBlockedError,
    automatic_blocked_reasons,
    build_track_mapping,
    match_track_in_album,
    merge_albums,
    merged_album_survivor,
    plan_album_merge,
    survivor_for_identity,
)
from app.services.music import album_for_media_id, merge_album_records
from app.services.music_scrobble import (
    ResolvedMusicMetadata,
    _get_or_create_album,
    dedupe_artist_albums,
)

GROUP = "11111111-1111-1111-1111-111111111111"
GROUP_2 = "22222222-2222-2222-2222-222222222222"
RELEASE = "33333333-3333-3333-3333-333333333333"
RELEASE_2 = "44444444-4444-4444-4444-444444444444"
RELEASE_3 = "55555555-5555-5555-5555-555555555555"
REC_A = "44444444-4444-4444-4444-444444444444"
REC_B = "55555555-5555-5555-5555-555555555555"


def _dt(day):
    return timezone.now().replace(day=day, hour=12, minute=0, second=0, microsecond=0)


def _item(title, media_id):
    return Item.objects.create(
        media_id=media_id,
        media_type=MediaTypes.MUSIC.value,
        source=Sources.MANUAL.value,
        title=title,
    )


def _music(user, artist, album, track, media_id, progress=0):
    return Music.objects.create(
        user=user,
        item=_item(track.title if track else "Play", media_id),
        artist=artist,
        album=album,
        track=track,
        status=Status.COMPLETED.value,
        progress=progress,
    )


class AlbumMergeServiceTests(TestCase):
    """Manual and automatic merges through the one service."""

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            username="merge-admin",
            email="admin@example.com",
            password="pw",
        )
        self.user1 = get_user_model().objects.create_user(username="merge-user1")
        self.user2 = get_user_model().objects.create_user(username="merge-user2")
        self.artist = Artist.objects.create(name="Merge Artist")
        self.known = Album.objects.create(
            title="Joy as Resistance",
            artist=self.artist,
            musicbrainz_release_group_id=GROUP,
            musicbrainz_release_id=RELEASE,
            release_type="Album",
            tracks_populated=True,
        )
        self.unknown = Album.objects.create(
            title="Joy as Resistance",
            artist=self.artist,
            release_type="",
        )
        self.known_t1 = self.known.tracklist.create(
            title="Song One",
            track_number=1,
            musicbrainz_recording_id=REC_A,
            duration_ms=180000,
        )
        self.known_t2 = self.known.tracklist.create(
            title="Song Two",
            track_number=2,
            musicbrainz_recording_id=REC_B,
            duration_ms=200000,
        )

    def test_manual_merge_preserves_history_trackers_and_preferences(self):
        dup_t1 = self.unknown.tracklist.create(
            title="Song One",
            track_number=1,
            musicbrainz_recording_id=REC_A,
            duration_ms=180000,
        )
        dup_t2 = self.unknown.tracklist.create(
            title="Song Two",
            track_number=2,
            duration_ms=200000,
        )
        dup_t3 = self.unknown.tracklist.create(
            title="Bonus Cut",
            track_number=3,
            duration_ms=90000,
        )
        AlbumArtist.objects.create(album=self.unknown, artist=self.artist, position=0)

        # Two users tracked both/one of the rows with different metadata.
        AlbumTracker.objects.create(
            user=self.user1,
            album=self.known,
            status=Status.COMPLETED.value,
            score=Decimal(9),
            notes="known notes",
        )
        AlbumTracker.objects.create(
            user=self.user1,
            album=self.unknown,
            status=Status.PLANNING.value,
            score=Decimal(7),
            notes="dup notes",
            end_date=_dt(9),
        )
        AlbumTracker.objects.create(
            user=self.user2,
            album=self.unknown,
            status=Status.COMPLETED.value,
            score=Decimal(5),
        )
        # Legitimate repeat listens on both rows must survive as two rows
        # with their own progress; merging albums never dedupes plays.
        play_known = _music(
            self.user1, self.artist, self.known, self.known_t1, "m-known", progress=2,
        )
        play_dup = _music(
            self.user1, self.artist, self.unknown, dup_t2, "m-dup", progress=3,
        )
        # user1 chose a release on both rows (survivor wins); user2 only on
        # the duplicate (migrates).
        MusicReleasePreference.objects.create(
            user=self.user1, album=self.known, release_id=RELEASE,
        )
        MusicReleasePreference.objects.create(
            user=self.user1, album=self.unknown, release_id="release-dup-choice",
        )
        MusicReleasePreference.objects.create(
            user=self.user2, album=self.unknown, release_id="release-dup-choice",
        )

        plan = plan_album_merge(self.unknown, self.known, user=self.user1)
        self.assertTrue(plan["eligible"], plan["blocked_reasons"])
        self.assertEqual(plan["counts"]["tracker_conflicts"], 1)
        self.assertEqual(plan["viewer"]["source_listens"], 3)

        unknown_id = self.unknown.id
        merged = merge_albums(self.unknown, self.known, actor=self.admin, origin="manual")

        self.assertEqual(merged.id, self.known.id)
        self.assertFalse(Album.objects.filter(id=unknown_id).exists())
        # Bonus track moved across with its row identity intact.
        self.assertEqual(self.known.tracklist.count(), 3)
        self.assertTrue(Track.objects.filter(id=dup_t3.id, album=self.known).exists())
        # Plays repointed, never merged together; dup play follows its track
        # to the survivor's Song Two, not to an unrelated null-recording row.
        play_known.refresh_from_db()
        play_dup.refresh_from_db()
        self.assertEqual(play_known.album_id, self.known.id)
        self.assertEqual(play_dup.album_id, self.known.id)
        self.assertEqual(play_dup.track_id, self.known_t2.id)
        self.assertEqual(play_known.progress, 2)
        self.assertEqual(play_dup.progress, 3)
        self.assertEqual(Music.objects.filter(user=self.user1).count(), 2)
        # Trackers folded losslessly for user1, moved for user2.
        tracker1 = AlbumTracker.objects.get(user=self.user1)
        self.assertEqual(tracker1.album_id, self.known.id)
        self.assertEqual(tracker1.score, Decimal(9))
        self.assertEqual(tracker1.status, Status.COMPLETED.value)
        self.assertIn("dup notes", tracker1.notes)
        self.assertEqual(tracker1.end_date, _dt(9))
        tracker2 = AlbumTracker.objects.get(user=self.user2)
        self.assertEqual(tracker2.album_id, self.known.id)
        self.assertEqual(tracker2.score, Decimal(5))
        # Preferences: survivor's choice kept for user1, user2's migrated.
        self.assertEqual(
            MusicReleasePreference.objects.get(user=self.user1).release_id,
            RELEASE,
        )
        migrated = MusicReleasePreference.objects.get(user=self.user2)
        self.assertEqual(migrated.album_id, self.known.id)
        self.assertEqual(migrated.release_id, "release-dup-choice")
        # Credits carried over.
        self.assertTrue(
            AlbumArtist.objects.filter(album=self.known, artist=self.artist).exists(),
        )
        # Durable alias: exact mapping, resolvable after a cache flush.
        alias = AlbumMergeAlias.objects.get(source_album_pk=unknown_id)
        self.assertEqual(alias.survivor_album_pk, self.known.id)
        self.assertEqual(alias.track_map[str(dup_t1.id)], self.known_t1.id)
        self.assertEqual(alias.track_map[str(dup_t2.id)], self.known_t2.id)
        self.assertEqual(alias.track_map[str(dup_t3.id)], dup_t3.id)
        cache.clear()
        self.assertEqual(music_page_repair.merged_into("album", unknown_id), self.known.id)
        self.assertEqual(
            merged_album_survivor(unknown_id).id,
            self.known.id,
        )
        self.assertEqual(album_for_media_id(f"album-{unknown_id}").id, self.known.id)

    def test_blocked_merge_writes_nothing(self):
        other = Album.objects.create(
            title="Joy as Resistance",
            artist=self.artist,
            musicbrainz_release_group_id=GROUP_2,
        )
        other_track = other.tracklist.create(title="Song One", track_number=1)
        AlbumTracker.objects.create(user=self.user1, album=other, notes="keep me")
        with self.assertRaises(AlbumMergeBlockedError):
            merge_albums(other, self.known, origin="manual")
        self.assertTrue(Album.objects.filter(id=other.id).exists())
        self.assertTrue(Track.objects.filter(id=other_track.id).exists())
        self.assertEqual(
            AlbumTracker.objects.get(user=self.user1).notes,
            "keep me",
        )
        self.assertFalse(
            AlbumMergeAlias.objects.filter(source_album_pk=other.id).exists(),
        )

    def test_distinct_release_groups_block_manual_and_automatic(self):
        other = Album.objects.create(
            title="Joy as Resistance",
            artist=self.artist,
            musicbrainz_release_group_id=GROUP_2,
        )
        plan = plan_album_merge(other, self.known)
        self.assertFalse(plan["eligible"])
        self.assertTrue(
            any("release group" in reason for reason in plan["blocked_reasons"]),
        )
        self.assertTrue(automatic_blocked_reasons(other, self.known))

    def test_group_moves_to_an_unidentified_survivor_without_a_unique_clash(self):
        # The survivor has no release group; the source owns the artist's only claim to it.
        merge_albums(self.known, self.unknown, actor=self.admin, origin="manual")
        self.unknown.refresh_from_db()
        self.assertEqual(self.unknown.musicbrainz_release_group_id, GROUP)
        self.assertFalse(Album.objects.filter(id=self.known.id).exists())

    def test_different_releases_without_any_group_block_the_merge(self):
        left = Album.objects.create(
            title="Plain", artist=self.artist, musicbrainz_release_id=RELEASE_2,
        )
        right = Album.objects.create(
            title="Plain", artist=self.artist, musicbrainz_release_id=RELEASE_3,
        )
        plan = plan_album_merge(left, right)
        self.assertFalse(plan["eligible"])
        self.assertTrue(automatic_blocked_reasons(left, right))

    def test_stale_identity_blocks_commit_after_preview(self):
        plan = plan_album_merge(self.unknown, self.known)
        self.assertTrue(plan["eligible"], plan["blocked_reasons"])
        # The source's identity changes between preview and commit, into
        # conflict with the survivor's release group.
        self.unknown.musicbrainz_release_group_id = GROUP_2
        self.unknown.save(update_fields=["musicbrainz_release_group_id"])
        with self.assertRaises(AlbumMergeBlockedError):
            merge_albums(self.unknown, self.known, origin="manual")
        self.assertTrue(Album.objects.filter(id=self.unknown.id).exists())

    def test_position_conflict_with_different_recording_blocks(self):
        self.unknown.tracklist.create(
            title="Alternate Take",
            track_number=1,
            musicbrainz_recording_id="66666666-6666-6666-6666-666666666666",
            duration_ms=180000,
        )
        # Same position and duration, different title and recording id: a
        # distinct recording that must not be folded away silently.
        with self.assertRaises(AlbumMergeBlockedError):
            merge_albums(self.unknown, self.known, origin="manual")
        self.assertTrue(Album.objects.filter(id=self.unknown.id).exists())
        self.assertEqual(self.unknown.tracklist.count(), 1)

    def test_null_recording_ids_never_match_each_other(self):
        dup_track = self.unknown.tracklist.create(
            title="Second Song",
            track_number=2,
            duration_ms=123000,
        )
        # Survivor has only a null-recording track 1 with a different title.
        self.known_t2.delete()
        plan = plan_album_merge(self.unknown, self.known)
        mapping = plan["track_mapping"]
        self.assertEqual(mapping["matched"], [])
        self.assertEqual(
            [entry["source_track_id"] for entry in mapping["moved"]],
            [dup_track.id],
        )
        play = _music(self.user1, self.artist, self.unknown, dup_track, "m-null")
        merge_albums(self.unknown, self.known, origin="manual")
        play.refresh_from_db()
        # The play stays on its own (moved) track, not the survivor's
        # unrelated null-recording track.
        self.assertEqual(play.track_id, dup_track.id)
        self.assertEqual(play.album_id, self.known.id)

    def test_automatic_placeholder_requires_matching_tracks(self):
        self.unknown.tracklist.create(title="Unrelated", track_number=1)
        _music(self.user1, self.artist, self.unknown, self.unknown.tracklist.first(), "m-x")
        self.assertTrue(automatic_blocked_reasons(self.unknown, self.known))
        dedupe_artist_albums(self.artist)
        self.assertTrue(Album.objects.filter(id=self.unknown.id).exists())

    def test_automatic_placeholder_with_matching_tracks_merges(self):
        self.unknown.tracklist.create(
            title="Song One",
            track_number=1,
            musicbrainz_recording_id=REC_A,
        )
        self.assertEqual(automatic_blocked_reasons(self.unknown, self.known), [])
        dedupe_artist_albums(self.artist)
        self.assertFalse(Album.objects.filter(id=self.unknown.id).exists())
        self.assertTrue(
            AlbumMergeAlias.objects.filter(
                source_album_pk=self.unknown.id,
                origin="scrobble_dedupe",
            ).exists(),
        )

    def test_detector_ignores_deliberately_separate_releases(self):
        other = Album.objects.create(
            title="Joy as Resistance",
            artist=self.artist,
            musicbrainz_release_group_id=GROUP_2,
        )
        # Without the bare placeholder row, only the two deliberately
        # separate releases remain and no repair is queued.
        self.unknown.delete()
        self.assertFalse(music_page_repair.has_duplicate_album_titles(self.artist))
        # A placeholder whose tracks match the known album is a real repair.
        placeholder = Album.objects.create(
            title="Joy as Resistance", artist=self.artist,
        )
        placeholder.tracklist.create(
            title="Song One", track_number=1, musicbrainz_recording_id=REC_A,
        )
        other.delete()
        self.assertTrue(music_page_repair.has_duplicate_album_titles(self.artist))

    def test_reimport_after_merge_resolves_to_survivor(self):
        merge_albums(self.unknown, self.known, actor=self.admin, origin="manual")
        metadata = ResolvedMusicMetadata(
            track_title="Song One",
            artist_name="Merge Artist",
            album_title="Joy as Resistance",
            duration_ms=180000,
            source="koito",
            media_id="koito-1",
        )
        album, created = _get_or_create_album(metadata, self.artist)
        self.assertFalse(created)
        self.assertEqual(album.id, self.known.id)
        self.assertEqual(
            Album.objects.filter(artist=self.artist, title="Joy as Resistance").count(),
            1,
        )
        self.assertEqual(
            survivor_for_identity(
                self.artist.id, "Joy as Resistance",
            ).id,
            self.known.id,
        )

    def test_title_fallback_refuses_conflicting_identity(self):
        # With only the known album present, a listen carrying a different
        # release group must not be filed under it by title.
        self.unknown.delete()
        metadata = ResolvedMusicMetadata(
            track_title="Song One",
            artist_name="Merge Artist",
            album_title="Joy as Resistance",
            duration_ms=180000,
            source="koito",
            media_id="koito-2",
            musicbrainz_release_group_id=GROUP_2,
        )
        album, created = _get_or_create_album(metadata, self.artist)
        self.assertTrue(created)
        self.assertNotEqual(album.id, self.known.id)
        self.assertEqual(album.musicbrainz_release_group_id, GROUP_2)

    def test_same_group_editions_merge_automatically(self):
        other_artist = Artist.objects.create(name="Merge Artist Row Two")
        edition = Album.objects.create(
            title="Joy as Resistance",
            artist=other_artist,
            musicbrainz_release_group_id=GROUP,
            musicbrainz_release_id="77777777-7777-7777-7777-777777777777",
        )
        self.assertEqual(automatic_blocked_reasons(edition, self.known), [])
        merged = merge_album_records(edition, self.known)
        self.assertEqual(merged.id, self.known.id)
        self.assertFalse(Album.objects.filter(id=edition.id).exists())

    def test_merge_is_idempotent_at_the_service_level(self):
        merge_albums(self.unknown, self.known, origin="manual")
        again = merge_albums(self.known, self.known, origin="manual")
        self.assertEqual(again.id, self.known.id)
        self.assertEqual(Album.objects.filter(artist=self.artist).count(), 1)


class TrackMappingRuleTests(TestCase):
    """The validated matcher behind scrobble-time dedupe."""

    def setUp(self):
        self.artist = Artist.objects.create(name="Mapping Artist")
        self.survivor = Album.objects.create(title="LP", artist=self.artist)
        self.d1t1 = self.survivor.tracklist.create(
            title="Alpha", track_number=1, disc_number=1, musicbrainz_recording_id=REC_B,
        )
        self.d2t1 = self.survivor.tracklist.create(title="Beta", track_number=1, disc_number=2)
        self.d1t2 = self.survivor.tracklist.create(
            title="Gamma",
            track_number=2,
            disc_number=1,
            musicbrainz_recording_id=REC_A,
        )

    def _source_track(self, **kwargs):
        defaults = {"title": "X", "track_number": 1, "disc_number": 1}
        defaults.update(kwargs)
        return Track(title=defaults.pop("title"), **defaults)

    def test_disc_scopes_position_matching(self):
        source = self._source_track(title="Beta", disc_number=2)
        self.assertEqual(
            match_track_in_album(self.survivor, source).id,
            self.d2t1.id,
        )

    def test_missing_source_track_never_matches(self):
        self.assertIsNone(match_track_in_album(self.survivor, None))

    def test_recording_identity_beats_position(self):
        source = self._source_track(
            title="Renamed",
            track_number=7,
            musicbrainz_recording_id=REC_A,
        )
        self.assertEqual(
            match_track_in_album(self.survivor, source).id,
            self.d1t2.id,
        )

    def test_mapping_blocks_position_held_by_other_recording(self):
        source = self._source_track(
            title="Alpha",
            track_number=1,
            musicbrainz_recording_id="88888888-8888-8888-8888-888888888888",
        )
        mapping = build_track_mapping([source], list(self.survivor.tracklist.all()))
        # The title+position match is refused because both recording ids
        # are known and differ: distinct recordings stay distinct.
        self.assertEqual(mapping["matched"], [])


class ManualMergeWebTests(TestCase):
    """The artist page offers the merge action to superusers only."""

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            username="web-admin",
            email="web-admin@example.com",
            password="pw",
        )
        self.user = get_user_model().objects.create_user(username="web-user")
        self.artist = Artist.objects.create(name="Web Merge Artist")
        self.known = Album.objects.create(
            title="Duplicate LP",
            artist=self.artist,
            musicbrainz_release_group_id=GROUP,
            release_type="Album",
        )
        self.unknown = Album.objects.create(title="Duplicate LP", artist=self.artist)
        self.known.tracklist.create(title="One", track_number=1)
        self.unknown.tracklist.create(title="One", track_number=1)

    def _artist_page(self):
        return self.client.get(
            reverse(
                "music_artist_details",
                args=[self.artist.id, "web-merge-artist"],
            ),
        )

    def test_admin_page_mounts_the_merge_island(self):
        self.client.force_login(self.admin)
        page = self._artist_page()
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-album-merge-root")
        self.assertContains(page, "ui/album-merge-island.js")

    def test_non_superuser_and_demo_never_see_the_island(self):
        self.client.force_login(self.user)
        self.assertNotContains(self._artist_page(), "data-album-merge-root")

        demo_admin = get_user_model().objects.create_superuser(
            username="web-demo-admin",
            email="demo@example.com",
            password="pw",
            is_demo=True,
        )
        self.client.force_login(demo_admin)
        self.assertNotContains(self._artist_page(), "data-album-merge-root")
        self.assertTrue(Album.objects.filter(id=self.unknown.id).exists())


class ManualAlbumMergeTests(TestCase):
    """A manually created album is private to its creator and never merged."""

    def test_manual_album_is_not_merged_in_either_direction(self):
        artist = Artist.objects.create(name="Band")
        known = Album.objects.create(artist=artist, title="Record")
        manual = Album.objects.create(
            artist=artist, title="Record", source=Sources.MANUAL.value,
        )

        for source, survivor in ((manual, known), (known, manual)):
            self.assertTrue(automatic_blocked_reasons(source, survivor))
            self.assertFalse(plan_album_merge(source, survivor)["eligible"])
