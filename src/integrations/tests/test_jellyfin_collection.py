"""Jellyfin versions stored as collection copies with their media info (#1599)."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from celery.exceptions import Retry
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from app.collection_helpers import (
    av_values_agree,
    extract_collection_metadata_from_jellyfin,
)
from app.models import (
    CollectionEntry,
    CollectionEntrySource,
    Item,
    MediaTypes,
    Sources,
)
from integrations.exports import _collection_identity_map
from integrations.imports.helpers import encrypt
from integrations.imports.trakt_collection import upsert_collection_entry
from integrations.jellyfin_client import JellyfinAuthError, JellyfinClientError
from integrations.jellyfin_collection import (
    apply_jellyfin_item,
    release_jellyfin_version,
    release_missing_versions,
    title_lock_key,
)
from integrations.models import CollectionSourceState, JellyfinAccount
from integrations.source_sync import (
    remove_collection_source_state,
    upsert_collection_source_state,
)
from integrations.tasks._jellyfin_collection import (
    check_removed_jellyfin_versions,
    store_jellyfin_media_info,
)
from integrations.webhooks.jellyfin import (
    JellyfinWebhookProcessor,
    release_connection_sources,
)

V1 = "a1" * 16
V2 = "b2" * 16
TASKS = "integrations.tasks._jellyfin_collection"
QUEUE = f"{TASKS}.store_jellyfin_media_info.apply_async"
CHECK = f"{TASKS}.check_removed_jellyfin_versions.apply_async"
TASK_CLIENT = f"{TASKS}.JellyfinClient"
METADATA = "integrations.webhooks.jellyfin.services.get_media_metadata"


def _video(width=3840, height=2160, range_type="HDR10Plus", **extra):
    return {
        "Type": "Video",
        "Width": width,
        "Height": height,
        "VideoRangeType": range_type,
        **extra,
    }


def _audio(codec="truehd", layout="7.1", channels=8, **extra):
    return {
        "Type": "Audio",
        "Codec": codec,
        "ChannelLayout": layout,
        "Channels": channels,
        **extra,
    }


ATMOS = _audio(
    Profile="Dolby TrueHD + Dolby Atmos",
    AudioSpatialFormat="DolbyAtmos",
    BitRate=4_608_000,
)


def _source(version_id, *streams, path=None, **extra):
    return {
        "Id": version_id,
        "Path": path or f"/media/{version_id}.mkv",
        "MediaStreams": list(streams),
        **extra,
    }


def _jf_item(item_id, *sources):
    return {"Id": item_id, "Type": "Movie", "MediaSources": list(sources)}


def _uhd(version_id=V1, **extra):
    return _jf_item(version_id, _source(version_id, _video(), ATMOS, **extra))


def _account(user, n, **extra):
    fields = {
        "name": f"Server {n}",
        "base_url": f"https://jf{n}.local:8096",
        "api_key": encrypt(f"key-{n}"),
        "jellyfin_user_id": f"jf-user-{n}",
        "server_id": f"server-{n}",
        **extra,
    }
    return JellyfinAccount.objects.create(user=user, **fields)


def _movie():
    return Item.objects.create(
        media_id="603",
        source=Sources.TMDB.value,
        media_type=MediaTypes.MOVIE.value,
        title="Movie",
    )


class _Server:
    """A Jellyfin server that answers ``get_item`` from the items it holds."""

    def __init__(self, *items):
        self.items = {item["Id"]: item for item in items}

    def get_item(self, item_id):
        return self.items.get(item_id)


class JellyfinMediaInfoLabelTests(SimpleTestCase):
    """Raw stream values become the edit form's labels."""

    def _info(self, *streams, **extra):
        return extract_collection_metadata_from_jellyfin(
            _source(V1, *streams, **extra),
        )

    def test_a_uhd_file_reads_as_the_edit_form_spells_it(self):
        self.assertEqual(
            self._info(_video(), ATMOS),
            {
                "resolution": "4K",
                "hdr": "HDR10+",
                "audio_codec": "Dolby Atmos",
                "audio_channels": "7.1",
                "bitrate": 4608,
                "is_3d": False,
            },
        )

    def test_video(self):
        cases = [
            ((1920, 800, "SDR"), {}, "1080p", ""),
            ((3840, 1600, "DOVIWithHDR10"), {}, "4K", "Dolby Vision"),
            (
                (3840, 2160, "DOVIInvalid"),
                {"ColorTransfer": "smpte2084"},
                "4K",
                "HDR10",
            ),
            ((1920, 1080, "HLG"), {}, "1080p", "HLG"),
            ((1920, 1080, "SDR"), {"IsInterlaced": True}, "1080p", ""),
            ((7680, 4320, "HDR10"), {}, "8K", "HDR10"),
            ((1280, 720, "SDR"), {}, "720p", ""),
            ((720, 576, "SDR"), {}, "576p", ""),
            ((720, 480, "SDR"), {}, "480p", ""),
        ]
        for (width, height, range_type), extra, resolution, hdr in cases:
            with self.subTest(width=width, height=height, range_type=range_type):
                info = self._info(_video(width, height, range_type, **extra))
                self.assertEqual(info["resolution"], resolution)
                self.assertEqual(info["hdr"], hdr)

    def test_audio(self):
        cases = [
            (_audio("dts", "5.1(side)", 6, Profile="DTS-HD MA"), "DTS-HD MA", "5.1"),
            (
                _audio(
                    "dts",
                    "7.1",
                    8,
                    Profile="DTS-HD MA + DTS:X",
                    AudioSpatialFormat="DTSX",
                ),
                "DTS:X",
                "7.1",
            ),
            (_audio("dts", "5.1", 6, Profile="DTS-HD HRA"), "DTS-HD HRA", "5.1"),
            (_audio("dts", "5.1", 6, Profile="DTS"), "DTS", "5.1"),
            (
                _audio("eac3", "5.1", 6, AudioSpatialFormat="DolbyAtmos"),
                "Dolby Atmos",
                "5.1",
            ),
            (_audio("eac3", "5.1", 6), "Dolby Digital Plus", "5.1"),
            (_audio("ac3", "stereo", 2), "Dolby Digital", "Stereo"),
            (_audio("pcm_s24le", "mono", 1), "PCM", "Mono"),
            (_audio("flac", None, 8), "FLAC", "7.1"),
            (_audio("opus", "stereo", 2), "Opus", "Stereo"),
        ]
        for stream, codec, channels in cases:
            with self.subTest(codec=stream["Codec"], profile=stream.get("Profile")):
                info = self._info(_video(), stream)
                self.assertEqual(info["audio_codec"], codec)
                self.assertEqual(info["audio_channels"], channels)

    def test_the_bitrate_is_the_main_tracks_in_kbps_or_unknown(self):
        self.assertEqual(
            self._info(_video(), _audio("eac3", BitRate=768_000))["bitrate"],
            768,
        )
        self.assertIsNone(self._info(_video(), _audio("truehd"))["bitrate"])

    def test_the_main_track_skips_commentary_and_prefers_a_better_twin(self):
        info = self._info(
            _video(),
            _audio("ac3", "5.1", 6, Language="eng", IsDefault=True),
            _audio("flac", "stereo", 2, Language="eng", Title="Director's Commentary"),
            _audio("truehd", "7.1", 8, Language="eng"),
            _audio("dts", "7.1", 8, Language="fre", Profile="DTS-HD MA"),
        )

        self.assertEqual(info["audio_codec"], "Dolby TrueHD")
        self.assertEqual(info["audio_channels"], "7.1")

    def test_a_file_not_read_yet_is_unknown_not_empty(self):
        info = extract_collection_metadata_from_jellyfin(
            {"Id": V1, "MediaStreams": []},
            {"Video3DFormat": "HalfSideBySide"},
        )

        self.assertEqual(
            info,
            {
                "resolution": None,
                "hdr": None,
                "audio_codec": None,
                "audio_channels": None,
                "bitrate": None,
                "is_3d": True,
            },
        )

    def test_a_value_entered_elsewhere_agrees_with_the_same_file(self):
        agree = [
            ("resolution", "4k", "4K"),
            ("resolution", "Remux-2160p", "4K"),
            ("resolution", "uhd_4k", "4K"),
            ("resolution", "hd_1080i", "1080p"),
            ("resolution", "BR-DISK", "4K"),
            ("audio_channels", "2.0", "Stereo"),
            ("audio_channels", "1.0", "Mono"),
            ("audio_channels", "7.1.4", "7.1"),
            ("audio_codec", "DD+ Atmos", "Dolby Atmos"),
            ("audio_codec", "Dolby TrueHD", "Dolby Atmos"),
            ("audio_codec", "DTS-HD MA", "DTS:X"),
            ("audio_codec", "dts_hr", "DTS-HD HRA"),
            ("audio_codec", "LPCM", "PCM"),
            ("audio_codec", "ogg_opus", "Opus"),
            ("hdr", "hdr10_plus", "HDR10+"),
            ("hdr", "HDR10", "Dolby Vision"),
        ]
        for field, stored, measured in agree:
            with self.subTest(field=field, stored=stored):
                self.assertTrue(av_values_agree(field, stored, measured))
        disagree = [
            ("resolution", "WEBDL-1080p", "4K"),
            ("audio_channels", "5.1", "7.1"),
            ("audio_codec", "Dolby Digital", "Dolby Digital Plus"),
            ("hdr", "HLG", "HDR10"),
        ]
        for field, stored, measured in disagree:
            with self.subTest(field=field, stored=stored):
                self.assertFalse(av_values_agree(field, stored, measured))


class JellyfinCopyTests(TestCase):
    """Which copy a version gets, what is written to it and when it goes."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="jf-copies")
        self.item = _movie()

    def _apply(self, jellyfin_item, *, key="0", placeholder_id=None):
        return apply_jellyfin_item(
            user=self.user,
            item=self.item,
            key=key,
            jellyfin_item=jellyfin_item,
            placeholder_id=placeholder_id,
        )

    def _copies(self):
        return list(
            CollectionEntry.objects.filter(user=self.user, item=self.item).order_by(
                "id"
            ),
        )

    def _links(self):
        return list(
            CollectionEntrySource.objects.filter(user=self.user)
            .order_by("source_record_id")
            .values_list("source", "source_record_id"),
        )

    def _release(self, version_id=V1, key="0"):
        return release_jellyfin_version(user=self.user, key=key, version_id=version_id)

    def test_a_new_version_becomes_a_digital_copy_with_its_media_info(self):
        self.assertEqual(self._apply(_uhd()), 1)
        self.assertEqual(self._apply(_uhd()), 0)

        [copy] = self._copies()
        self.assertEqual(
            (copy.media_type, copy.resolution, copy.hdr),
            ("Digital", "4K", "HDR10+"),
        )
        self.assertEqual(
            (copy.audio_codec, copy.audio_channels, copy.bitrate),
            ("Dolby Atmos", "7.1", 4608),
        )
        self.assertEqual(self._links(), [("jellyfin", f"0:{V1}")])

    def test_each_version_is_its_own_copy(self):
        self._apply(
            _jf_item(
                V1,
                _source(V2, _video(1920, 1080, "SDR"), _audio("ac3", "5.1", 6)),
                _source(V1, _video(), ATMOS),
            ),
        )

        self.assertEqual(
            sorted(copy.resolution for copy in self._copies()),
            ["1080p", "4K"],
        )
        self.assertEqual(
            self._links(),
            [("jellyfin", f"0:{V1}"), ("jellyfin", f"0:{V2}")],
        )

    def test_the_placeholder_its_own_webhook_made_is_jellyfins(self):
        placeholder = upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )

        self._apply(_uhd(), placeholder_id=placeholder.pk)

        [copy] = self._copies()
        self.assertEqual((copy.media_type, copy.resolution), ("Digital", "4K"))
        self.assertEqual(self._links(), [("jellyfin", f"0:{V1}")])
        self._release()
        self.assertEqual(self._copies(), [])

    def test_a_bare_copy_made_elsewhere_is_matched_and_outlives_the_file(self):
        CollectionEntry.objects.create(user=self.user, item=self.item)
        # As ItemAdded does for a title that already has a copy.
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )

        self._apply(_uhd())
        self._release()

        [copy] = self._copies()
        self.assertEqual((copy.media_type, copy.resolution), ("Digital", "4K"))
        # Jellyfin may report a guessed rate, so a matched copy never gets one.
        self.assertIsNone(copy.bitrate)
        self.assertEqual(self._links(), [])

    def _radarr(self, quality_label="Remux-2160p"):
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="radarr",
            quality_label=quality_label,
        )

    def test_a_radarr_placeholder_is_filled_and_given_back_blank(self):
        self._radarr()
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        [placeholder] = self._copies()

        self._apply(_uhd())
        # Radarr's next sync leaves the resolution read from the file.
        self._radarr()

        [copy] = self._copies()
        self.assertEqual(
            (copy.media_type, copy.resolution, copy.hdr, copy.bitrate),
            ("Digital", "4K", "HDR10+", 4608),
        )
        self.assertEqual(self._links(), [("jellyfin_filled", f"0:{V1}")])

        # As ItemDeleted does: release the version, then Jellyfin's record.
        self._release()
        [copy] = self._copies()
        self.assertEqual((copy.resolution, copy.audio_channels), ("", ""))
        remove_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        [copy] = self._copies()
        self.assertEqual(copy.pk, placeholder.pk)
        self.assertEqual(copy.collected_at, placeholder.collected_at)
        self.assertEqual(
            (copy.media_type, copy.resolution, copy.hdr, copy.audio_codec),
            ("", "Remux-2160p", "", ""),
        )
        self.assertIsNone(copy.bitrate)

        remove_collection_source_state(user=self.user, item=self.item, source="radarr")
        self.assertEqual(self._copies(), [])

    def test_a_trakt_copy_beside_radarr_keeps_its_date_when_the_file_is_renamed(self):
        collected_at = datetime(2019, 4, 2, tzinfo=UTC)
        trakt = upsert_collection_entry(
            self.user,
            self.item,
            mode="new",
            collected_at=collected_at,
        )
        self._radarr()
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        self._apply(_uhd(V1))

        # A Radarr upgrade renames the file: Jellyfin drops the old version
        # (ItemDeleted) and adds the new one (ItemAdded).
        self._release(V1)
        remove_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        self._apply(_uhd(V2))

        [copy] = self._copies()
        self.assertEqual(copy.pk, trakt.pk)
        self.assertEqual(copy.collected_at, collected_at)
        self.assertEqual((copy.resolution, copy.bitrate), ("4K", 4608))
        self.assertEqual(self._links(), [("jellyfin_filled", f"0:{V2}")])

    def test_a_filled_copy_keeps_what_a_person_entered(self):
        for fields in (
            {"purchase_price": Decimal("14.99")},
            {"media_type": "4K Blu-ray"},
        ):
            with self.subTest(**fields):
                CollectionEntry.objects.filter(user=self.user).delete()
                CollectionSourceState.objects.filter(user=self.user).delete()
                self._radarr()
                self._apply(_uhd())
                CollectionEntry.objects.filter(user=self.user).update(**fields)

                self._release()

                [copy] = self._copies()
                self.assertEqual(self._links(), [])
                for field, value in fields.items():
                    self.assertEqual(getattr(copy, field), value)
                # Given back blank, unless a person relabelled it to a disc.
                relabelled = "media_type" in fields
                self.assertEqual(copy.hdr, "HDR10+" if relabelled else "")

    def test_a_copy_beside_radarr_with_values_of_its_own_is_only_matched(self):
        for fields in ({"media_type": "Digital"}, {"resolution": "4k"}):
            with self.subTest(**fields):
                CollectionEntry.objects.filter(user=self.user).delete()
                CollectionSourceState.objects.filter(user=self.user).delete()
                self._radarr()
                CollectionEntry.objects.filter(user=self.user).update(**fields)

                self._apply(_uhd())
                self.assertEqual(self._links(), [("jellyfin_matched", f"0:{V1}")])
                self._release()

                [copy] = self._copies()
                self.assertEqual(copy.hdr, "HDR10+")
                for field, value in fields.items():
                    self.assertEqual(getattr(copy, field), value)

    def test_a_blank_copy_without_a_resolution_beside_radarr_is_filled(self):
        self._radarr()
        CollectionEntry.objects.filter(user=self.user).update(resolution="")

        self._apply(_uhd())

        self.assertEqual(self._links(), [("jellyfin_filled", f"0:{V1}")])

    def test_a_copy_jellyfin_made_that_radarr_owns_too_is_given_back(self):
        placeholder = upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        three_d = {**_uhd(), "Video3DFormat": "HalfSideBySide"}
        self._apply(three_d, placeholder_id=placeholder.pk)
        self._radarr()
        self.assertEqual(self._links(), [("jellyfin", f"0:{V1}")])

        self._release()

        # Given back blank, not deleted and made again dated now.
        [copy] = self._copies()
        self.assertEqual(copy.pk, placeholder.pk)
        self.assertEqual(
            (copy.media_type, copy.resolution, copy.hdr, copy.bitrate, copy.is_3d),
            ("", "", "", None, False),
        )
        remove_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        copy.refresh_from_db()
        self.assertEqual(copy.resolution, "Remux-2160p")

    def test_a_copy_jellyfin_made_that_someone_dated_goes_with_its_file(self):
        self._apply(_uhd())
        # As the edit form or a backup restore does.
        CollectionEntry.objects.filter(user=self.user).update(
            collected_at=datetime(2014, 6, 1, tzinfo=UTC),
        )

        self._release()

        self.assertEqual(self._copies(), [])

    def test_a_radarr_upgrade_to_another_resolution_keeps_one_copy(self):
        self._radarr("Bluray-1080p")
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        [placeholder] = self._copies()
        self._apply(_jf_item(V1, _source(V1, _video(1920, 1080, "SDR"), ATMOS)))

        # The upgrade to 4K: ItemDeleted for the old file, then ItemAdded.
        self._release(V1)
        remove_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        self._apply(_uhd(V2))

        [copy] = self._copies()
        self.assertEqual((copy.pk, copy.resolution), (placeholder.pk, "4K"))
        self.assertEqual(self._links(), [("jellyfin_filled", f"0:{V2}")])

    def test_a_radarr_copy_someone_priced_is_still_filled_through_an_upgrade(self):
        entered = (
            {"purchase_price": Decimal("9.99")},
            {"purchase_location": "Store"},
            {"custom_field_values": {"7": "Steelbook"}},
        )
        for fields in entered:
            for before_the_file in (True, False):
                with self.subTest(**fields, before_the_file=before_the_file):
                    CollectionEntry.objects.filter(user=self.user).delete()
                    CollectionSourceState.objects.filter(user=self.user).delete()
                    self._radarr("Bluray-1080p")
                    upsert_collection_source_state(
                        user=self.user,
                        item=self.item,
                        source="jellyfin",
                    )
                    [placeholder] = self._copies()
                    if before_the_file:
                        CollectionEntry.objects.filter(user=self.user).update(**fields)
                    self._apply(
                        _jf_item(V1, _source(V1, _video(1920, 1080, "SDR"), ATMOS)),
                    )
                    self.assertEqual(self._links(), [("jellyfin_filled", f"0:{V1}")])
                    if not before_the_file:
                        CollectionEntry.objects.filter(user=self.user).update(**fields)

                    # The upgrade to 4K: ItemDeleted, then ItemAdded.
                    self._release(V1)
                    remove_collection_source_state(
                        user=self.user,
                        item=self.item,
                        source="jellyfin",
                    )
                    upsert_collection_source_state(
                        user=self.user,
                        item=self.item,
                        source="jellyfin",
                    )
                    self._apply(_uhd(V2))

                    [copy] = self._copies()
                    self.assertEqual((copy.pk, copy.resolution), (placeholder.pk, "4K"))
                    self.assertEqual(self._links(), [("jellyfin_filled", f"0:{V2}")])
                    for field, value in fields.items():
                        self.assertEqual(getattr(copy, field), value)

    def test_a_dated_copy_jellyfin_made_beside_radarr_survives_an_upgrade(self):
        placeholder = upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        self._apply(
            _jf_item(V1, _source(V1, _video(1920, 1080, "SDR"), ATMOS)),
            placeholder_id=placeholder.pk,
        )
        self._radarr("Bluray-1080p")
        dated = datetime(2019, 4, 2, tzinfo=UTC)
        CollectionEntry.objects.filter(pk=placeholder.pk).update(collected_at=dated)

        # Radarr's upgrade to 4K: ItemDeleted for the old file, then ItemAdded.
        self._release(V1)
        remove_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="jellyfin",
        )
        self._apply(_uhd(V2))

        [copy] = self._copies()
        self.assertEqual(
            (copy.pk, copy.resolution, copy.collected_at),
            (placeholder.pk, "4K", dated),
        )
        self.assertEqual(self._links(), [("jellyfin_filled", f"0:{V2}")])

    def test_an_extra_version_jellyfin_made_beside_radarr_is_deleted(self):
        self._radarr("Bluray-2160p")
        [placeholder] = self._copies()
        self._apply(
            _jf_item(
                V1,
                _source(V1, _video(), ATMOS),
                _source(V2, _video(1920, 1080, "SDR"), ATMOS),
            ),
        )
        self.assertEqual(
            set(self._links()),
            {("jellyfin_filled", f"0:{V1}"), ("jellyfin", f"0:{V2}")},
        )

        self._release(V2)
        self._radarr("Remux-2160p")

        # Not given back as a second, blank copy of Radarr's one file.
        [copy] = self._copies()
        self.assertEqual((copy.pk, copy.resolution), (placeholder.pk, "4K"))

    def test_a_radarr_placeholder_goes_to_the_version_its_quality_names(self):
        self._radarr("Bluray-2160p")
        [placeholder] = self._copies()
        # The item's own version is an extra 1080p file; Radarr's is the 4K.
        self._apply(
            _jf_item(
                V1,
                _source(V1, _video(1920, 1080, "SDR"), ATMOS),
                _source(V2, _video(), ATMOS),
            ),
        )
        entry_of = dict(
            CollectionEntrySource.objects.filter(user=self.user).values_list(
                "source_record_id",
                "entry_id",
            ),
        )
        self.assertEqual(entry_of[f"0:{V2}"], placeholder.pk)
        self.assertEqual(
            set(self._links()),
            {("jellyfin", f"0:{V1}"), ("jellyfin_filled", f"0:{V2}")},
        )

        self._release(V1)
        self._radarr("Remux-2160p")

        [copy] = self._copies()
        self.assertEqual((copy.pk, copy.resolution), (placeholder.pk, "4K"))

    def test_a_quality_name_still_reaches_a_matched_copy(self):
        CollectionEntry.objects.create(
            user=self.user,
            item=self.item,
            media_type="Digital",
        )
        self._apply(_uhd())

        self._radarr("WEBDL-1080p")

        [copy] = self._copies()
        self.assertEqual(copy.resolution, "WEBDL-1080p")

    def test_a_backup_keeps_the_importers_identity_of_a_linked_copy(self):
        copy = CollectionEntry.objects.create(user=self.user, item=self.item)
        CollectionEntrySource.objects.create(
            user=self.user,
            source="api",
            source_record_id="tmdb:movie:603:None:None",
            entry=copy,
        )

        self._apply(_uhd())

        self.assertEqual(len(self._links()), 2)
        identity = json.loads(_collection_identity_map(self.user)[copy.pk])
        self.assertEqual(identity["source"], "api")

    def test_a_digital_copy_entered_by_hand_only_gets_its_blanks_filled(self):
        mine = CollectionEntry.objects.create(
            user=self.user,
            item=self.item,
            media_type="digital",
            resolution="4k",
            bitrate=640,
            purchase_price=Decimal("9.99"),
            purchase_location="Local shop",
            custom_field_values={"7": "Steelbook"},
        )
        collected_at = mine.collected_at

        self._apply(_uhd())
        self._apply(_jf_item(V1, _source(V1, _video(range_type="SDR"), ATMOS)))

        [copy] = self._copies()
        self.assertEqual(copy.pk, mine.pk)
        self.assertEqual(
            (copy.media_type, copy.resolution, copy.hdr, copy.audio_codec),
            ("digital", "4k", "HDR10+", "Dolby Atmos"),
        )
        self.assertEqual(copy.bitrate, 640)
        self.assertEqual(
            (copy.purchase_price, copy.purchase_location, copy.custom_field_values),
            (Decimal("9.99"), "Local shop", {"7": "Steelbook"}),
        )
        self.assertEqual(copy.collected_at, collected_at)
        self.assertEqual(self._links(), [("jellyfin_matched", f"0:{V1}")])

    def test_a_disc_or_a_copy_that_disagrees_is_left_alone(self):
        for fields in (
            {"media_type": "Blu-ray"},
            {"media_type": "Digital", "resolution": "1080p"},
            {"media_type": "", "hdr": "HLG"},
            {"media_type": "", "audio_channels": "5.1"},
        ):
            with self.subTest(**fields):
                CollectionEntry.objects.filter(user=self.user).delete()
                other = CollectionEntry.objects.create(
                    user=self.user,
                    item=self.item,
                    **fields,
                )

                self._apply(_uhd())

                copies = self._copies()
                self.assertEqual(len(copies), 2)
                other.refresh_from_db()
                self.assertFalse(other.source_records.exists())
                self.assertEqual(other.audio_codec, "")
                self.assertEqual(copies[1].resolution, "4K")

    def test_a_created_copy_follows_the_file_but_unknown_values_blank_nothing(self):
        self._apply(_uhd())
        self._apply(_jf_item(V1, _source(V1, _video(range_type="SDR"), ATMOS)))
        [copy] = self._copies()
        self.assertEqual((copy.resolution, copy.hdr), ("4K", ""))

        self._apply(_jf_item(V1, _source(V1)))

        copy.refresh_from_db()
        self.assertEqual(
            (copy.resolution, copy.audio_codec, copy.bitrate),
            ("4K", "Dolby Atmos", 4608),
        )

    def test_a_created_copy_relabelled_as_a_disc_is_not_rewritten(self):
        self._apply(_uhd())
        CollectionEntry.objects.filter(user=self.user).update(media_type="4K Blu-ray")

        self._apply(_jf_item(V1, _source(V1, _video(1920, 1080, "SDR"), ATMOS)))

        [copy] = self._copies()
        self.assertEqual((copy.resolution, copy.hdr), ("4K", "HDR10+"))

    def test_another_file_of_the_title_is_another_copy(self):
        self._apply(_jf_item(V1, _source(V1, _video(), ATMOS, path="/films/a.mkv")))
        self._apply(_jf_item(V2, _source(V2, _video(), ATMOS, path="/films/b.mkv")))

        self.assertEqual(len(self._copies()), 2)

    def test_each_connection_keeps_its_own_links(self):
        self._apply(_uhd(), key="0")
        self._apply(_uhd(), key="5")

        self.assertEqual(len(self._copies()), 2)
        self.assertEqual(
            self._links(),
            [("jellyfin", f"0:{V1}"), ("jellyfin", f"5:{V1}")],
        )

    def test_a_removed_version_deletes_only_a_bare_copy_jellyfin_created(self):
        cases = [
            ({}, False),
            ({"custom_field_values": {"7": False}}, False),
            ({"purchase_price": Decimal("0.00")}, True),
            ({"purchase_location": "Local shop"}, True),
            ({"custom_field_values": {"7": "Steelbook"}}, True),
        ]
        for fields, kept in cases:
            with self.subTest(**fields):
                CollectionEntry.objects.filter(user=self.user).delete()
                self._apply(_uhd())
                CollectionEntry.objects.filter(user=self.user).update(**fields)

                self.assertEqual(self._release(), {self.item.id})
                self.assertEqual(len(self._copies()), int(kept))
                self.assertEqual(self._links(), [])

    def test_a_removed_version_only_unlinks_a_matched_copy(self):
        CollectionEntry.objects.create(
            user=self.user,
            item=self.item,
            media_type="Digital",
        )
        self._apply(_uhd())

        self._release()

        [copy] = self._copies()
        self.assertEqual(copy.resolution, "4K")
        self.assertEqual(self._links(), [])

    def test_versions_the_server_no_longer_has_are_released(self):
        self._apply(_jf_item(V1, _source(V1, _video(), ATMOS), _source(V2, _video())))

        released = release_missing_versions(
            user=self.user,
            item=self.item,
            key="0",
            client=_Server(_uhd(V1)),
        )

        self.assertEqual(released, 1)
        self.assertEqual(self._links(), [("jellyfin", f"0:{V1}")])
        self.assertEqual(len(self._copies()), 1)

    def test_a_created_copy_keeps_its_resolution_over_a_quality_name(self):
        self._apply(_uhd())

        upsert_collection_source_state(
            user=self.user,
            item=self.item,
            source="radarr",
            quality_label="WEBDL-1080p",
        )

        [copy] = self._copies()
        self.assertEqual(copy.resolution, "4K")

    def test_removing_a_connection_drops_its_links_and_rekeys_the_heir(self):
        first = _account(self.user, 1)
        second = _account(self.user, 2)
        third = _account(self.user, 3)
        self._apply(_uhd(V1), key="0")
        self._apply(_uhd(V2), key=str(second.id))
        self._apply(_uhd(V1), key=str(third.id))

        # As the disconnect view does: release, then delete the connection.
        release_connection_sources(self.user, third)
        third.delete()
        release_connection_sources(self.user, first)
        first.delete()

        self.assertEqual(self._links(), [("jellyfin", f"0:{V2}")])
        self.assertEqual(len(self._copies()), 3)

    def test_removing_the_only_connection_frees_its_copies_for_the_next(self):
        only = _account(self.user, 1)
        self._apply(_uhd(V1), key="0")

        release_connection_sources(self.user, only)
        only.delete()
        self._apply(_uhd(V2), key="0")

        [copy] = self._copies()
        self.assertEqual(self._links(), [("jellyfin_matched", f"0:{V2}")])
        self.assertEqual(copy.resolution, "4K")


class JellyfinMediaInfoWebhookTests(TestCase):
    """ItemAdded queues reading the versions; a removal follows the links."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="jf-hooks")
        self.account = _account(self.user, 1)
        self.processor = JellyfinWebhookProcessor()

    def _event(self, event, version_id=V1, **item_extra):
        return {
            "Event": event,
            "ServerId": "server-1",
            "Item": {
                "Type": "Movie",
                "Name": "Movie",
                "Id": version_id,
                "ProviderIds": {"Tmdb": "603"},
                **item_extra,
            },
        }

    def _send(self, payload):
        with (
            patch(METADATA, return_value={"media_id": "603", "title": "Movie"}),
            patch(QUEUE) as queued,
            patch(CHECK) as checked,
        ):
            self.processor.process_payload(payload, self.user)
        return queued, checked

    def _item(self):
        return Item.objects.get(media_id="603", source=Sources.TMDB.value)

    def _added(self, *sources):
        queued, _checked = self._send(self._event("ItemAdded"))
        apply_jellyfin_item(
            user=self.user,
            item=self._item(),
            key="0",
            jellyfin_item=_jf_item(V1, *sources),
            placeholder_id=queued.call_args.kwargs["kwargs"]["placeholder_id"],
        )

    def _state_exists(self):
        return CollectionSourceState.objects.filter(
            user=self.user,
            source="jellyfin",
        ).exists()

    def test_item_added_queues_reading_its_versions(self):
        queued, _checked = self._send(self._event("ItemAdded"))

        placeholder = CollectionEntry.objects.get(user=self.user)
        queued.assert_called_once_with(
            kwargs={
                "user_id": self.user.id,
                "account_id": self.account.id,
                "item_id": self._item().id,
                "jellyfin_item_id": V1,
                "placeholder_id": placeholder.pk,
            },
            countdown=60,
        )

    def test_an_added_title_with_a_copy_has_no_placeholder(self):
        CollectionEntry.objects.create(user=self.user, item=_movie())

        queued, _checked = self._send(self._event("ItemAdded"))

        self.assertIsNone(queued.call_args.kwargs["kwargs"]["placeholder_id"])

    def test_a_repeated_event_keeps_the_placeholder_its_first_run_made(self):
        placeholders = []
        for event_id in ("event-1", "event-1", "event-2"):
            # Each run of the webhook task has its own processor.
            self.processor = JellyfinWebhookProcessor()
            self.processor._event_id = event_id
            queued, _checked = self._send(self._event("ItemAdded"))
            placeholders.append(queued.call_args.kwargs["kwargs"]["placeholder_id"])

        placeholder = CollectionEntry.objects.get(user=self.user)
        # A retry or redelivery is the same event; a later ItemAdded is not.
        self.assertEqual(placeholders, [placeholder.pk, placeholder.pk, None])

    def test_a_webhook_only_setup_records_ownership_alone(self):
        for fields in ({"api_key": ""}, {"jellyfin_user_id": ""}):
            with self.subTest(**fields):
                JellyfinAccount.objects.filter(pk=self.account.pk).update(
                    **{
                        "api_key": encrypt("key-1"),
                        "jellyfin_user_id": "jf-user-1",
                        **fields,
                    },
                )

                queued, _checked = self._send(self._event("ItemAdded"))

                queued.assert_not_called()
                self.assertTrue(self._state_exists())

    def test_item_deleted_removes_the_copy_jellyfin_created(self):
        self._added(_source(V1, _video(), ATMOS))

        _queued, checked = self._send(self._event("ItemDeleted"))

        self.assertFalse(CollectionEntry.objects.filter(user=self.user).exists())
        self.assertFalse(self._state_exists())
        checked.assert_not_called()

    def test_item_deleted_keeps_the_title_and_checks_the_other_versions(self):
        self._added(_source(V1, _video(), ATMOS), _source(V2, _video(1920, 1080)))

        _queued, checked = self._send(self._event("ItemRemoved", version_id=V2))

        [copy] = CollectionEntry.objects.filter(user=self.user)
        self.assertEqual(copy.resolution, "4K")
        self.assertTrue(self._state_exists())
        checked.assert_called_once_with(
            kwargs={
                "user_id": self.user.id,
                "account_id": self.account.id,
                "item_id": self._item().id,
            },
            countdown=60,
        )

    def test_item_deleted_without_provider_ids_still_follows_the_link(self):
        self._added(_source(V1, _video(), ATMOS))

        self._send(self._event("ItemDeleted", ProviderIds={}))

        self.assertFalse(CollectionEntry.objects.filter(user=self.user).exists())
        self.assertFalse(self._state_exists())

    def test_an_episode_deleted_with_its_season_goes_through_its_link(self):
        """Jellyfin 12 sends no season number then: null, or nothing (old template)."""
        episode = Item.objects.create(
            media_id="999",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Series",
            season_number=1,
            episode_number=2,
        )
        url = reverse("jellyfin_webhook", kwargs={"token": self.user.token})
        payload = self._event(
            "ItemDeleted", Type="Episode", ParentIndexNumber=None, IndexNumber=2
        )
        guarded = json.dumps(payload)
        for name, body in (
            ("guarded template", guarded),
            ("old template", guarded.replace("null", "")),
        ):
            with self.subTest(name):
                placeholder = upsert_collection_source_state(
                    user=self.user,
                    item=episode,
                    source="jellyfin",
                    source_instance_id=None,
                )
                copies = CollectionEntry.objects.filter(user=self.user, item=episode)

                # No version link and no number: the episode stays owned.
                response = self.client.post(url, body, content_type="application/json")
                self.assertEqual(response.status_code, 200)
                self.assertTrue(copies.exists())
                self.assertTrue(self._state_exists())

                apply_jellyfin_item(
                    user=self.user,
                    item=episode,
                    key="0",
                    jellyfin_item=_uhd(),
                    placeholder_id=placeholder.pk,
                )
                response = self.client.post(url, body, content_type="application/json")
                self.assertEqual(response.status_code, 200)
                self.assertFalse(copies.exists())
                self.assertFalse(self._state_exists())

    def test_item_deleted_while_a_copy_task_runs_checks_again_after_it(self):
        self._send(self._event("ItemAdded"))
        cache.add(title_lock_key(self.user.id, self._item().id), 1, timeout=60)

        _queued, checked = self._send(self._event("ItemDeleted"))

        checked.assert_called_once()


@patch(TASK_CLIENT)
class JellyfinMediaInfoTaskTests(TestCase):
    """The queued tasks read the server and write the copies."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="jf-task")
        self.account = _account(self.user, 1)
        self.item = _movie()

    def _run(self, account=None, **extra):
        return store_jellyfin_media_info(
            self.user.id,
            (account or self.account).id,
            self.item.id,
            V1,
            **extra,
        )

    def test_the_task_stores_each_version(self, client_class):
        client_class.return_value.get_item.return_value = _uhd()

        self._run()

        client_class.assert_called_once_with(
            "https://jf1.local:8096",
            "key-1",
            "jf-user-1",
        )
        [copy] = CollectionEntry.objects.filter(user=self.user)
        self.assertEqual(copy.resolution, "4K")
        self.assertIsNone(cache.get(title_lock_key(self.user.id, self.item.id)))

    def test_a_second_connection_writes_under_its_own_key(self, client_class):
        client_class.return_value.get_item.return_value = _uhd()
        second = _account(self.user, 2)

        self._run(second)

        self.assertEqual(
            list(
                CollectionEntrySource.objects.values_list("source_record_id", flat=True)
            ),
            [f"{second.id}:{V1}"],
        )

    def test_an_item_jellyfin_no_longer_shows_is_skipped(self, client_class):
        client_class.return_value.get_item.return_value = None

        self.assertIn("Skipped", self._run())
        self.assertFalse(CollectionEntry.objects.exists())

    def test_an_item_not_read_yet_is_read_once_more_later(self, client_class):
        client_class.return_value.get_item.return_value = _jf_item(V1, _source(V1))

        with patch(QUEUE) as queued:
            self._run()

        self.assertFalse(CollectionEntry.objects.exists())
        self.assertTrue(queued.call_args.kwargs["kwargs"]["waited_for_streams"])
        self.assertEqual(queued.call_args.kwargs["countdown"], 300)

        self._run(waited_for_streams=True)

        [copy] = CollectionEntry.objects.filter(user=self.user)
        self.assertEqual((copy.media_type, copy.resolution), ("Digital", ""))

    def test_a_title_another_run_is_writing_is_retried(self, client_class):
        cache.add(title_lock_key(self.user.id, self.item.id), 1, timeout=60)

        with self.assertRaises(Retry):
            self._run()
        client_class.return_value.get_item.assert_not_called()

    def test_a_transient_error_is_retried_and_not_shown_on_the_connection(
        self,
        client_class,
    ):
        client_class.return_value.get_item.side_effect = JellyfinClientError("503")

        with self.assertRaises(JellyfinClientError):
            self._run()

        self.account.refresh_from_db()
        self.assertEqual(self.account.last_pull_error_message, "")
        self.assertFalse(self.account.connection_broken)
        self.assertIsNone(cache.get(title_lock_key(self.user.id, self.item.id)))

    def test_a_rejected_key_marks_the_connection_broken(self, client_class):
        client_class.return_value.get_item.side_effect = JellyfinAuthError("401")

        with self.assertRaises(JellyfinAuthError):
            self._run()

        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)

    def test_the_version_check_releases_what_the_server_lost(self, client_class):
        upsert_collection_source_state(
            user=self.user, item=self.item, source="jellyfin"
        )
        apply_jellyfin_item(
            user=self.user,
            item=self.item,
            key="0",
            jellyfin_item=_uhd(),
        )
        client_class.return_value.get_item.return_value = _uhd()

        check_removed_jellyfin_versions(self.user.id, self.account.id, self.item.id)

        self.assertTrue(CollectionEntrySource.objects.exists())

        client_class.return_value.get_item.return_value = None

        check_removed_jellyfin_versions(self.user.id, self.account.id, self.item.id)

        self.assertFalse(CollectionEntrySource.objects.exists())
        self.assertFalse(
            CollectionSourceState.objects.filter(
                user=self.user, source="jellyfin"
            ).exists(),
        )
