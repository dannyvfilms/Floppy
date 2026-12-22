import io
import json
import zipfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from app.models import Music
from integrations.imports import listenbrainz
from integrations.imports.helpers import MediaImportError
from integrations.webhooks.listenbrainz import ListenBrainzScrobbleProcessor

RECORDING = "11111111-1111-1111-1111-111111111111"


def listen(listened_at, track="Song", artist="Band", release="Record", mapping=None):
    metadata = {"track_name": track, "artist_name": artist}
    if release:
        metadata["release_name"] = release
    if mapping:
        metadata["mbid_mapping"] = mapping
    return {"listened_at": listened_at, "track_metadata": metadata}


def export_zip(months):
    """Build a zip like ListenBrainz's data export."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("user.json", json.dumps({"username": "someone"}))
        for path, listens in months.items():
            archive.writestr(path, "".join(json.dumps(item) + "\n" for item in listens))
    buffer.seek(0)
    return buffer


def play_times(user):
    """Every distinct play time recorded for the user."""
    return sorted(
        {
            int(row.end_date.timestamp())
            for row in Music.history.filter(
                id__in=Music.objects.filter(user=user).values_list("id", flat=True)
            )
            if row.end_date
        }
    )


@patch("app.tasks.enrich_albums_task.delay")
@patch("app.tasks.enrich_music_library_task.delay")
class ImportListenBrainzTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="lb", password="12345"
        )
        self.user.music_enabled = True
        self.user.save(update_fields=["music_enabled"])

    def run_import(self, file):
        return listenbrainz.importer(file, self.user, "new")

    def test_zip_records_every_play_with_its_date(self, music_task, album_task):
        months = {
            "listens/2024/10.jsonl": [listen(1728000000.5)],
            "listens/2024/2.jsonl": [
                listen(1707000000),
                listen(1707003600),
                listen(1707000600, track="Other", release=None),
            ],
        }

        counts, warnings = self.run_import(export_zip(months))

        self.assertEqual(counts["music"], 4)
        self.assertEqual(counts["music_unique_tracks"], 2)
        self.assertEqual(warnings, "")
        self.assertEqual(
            play_times(self.user), [1707000000, 1707000600, 1707003600, 1728000000]
        )
        song = Music.objects.get(user=self.user, track__title="Song")
        self.assertEqual(song.progress, 3)
        self.assertEqual(song.entry_source, "listenbrainz")
        self.assertEqual(int(song.end_date.timestamp()), 1728000000)
        music_task.assert_called_once_with(self.user.id)
        album_task.assert_called_once_with(self.user.id)

    def test_importing_again_adds_no_plays(self, *_mocks):
        months = {
            "listens/2024/2.jsonl": [
                listen(1707000000),
                listen(1707003600),
                listen(1707000600, track="No release", release=None),
                listen(1707007200),
            ]
        }
        self.run_import(export_zip(months))
        before = dict(Music.objects.values_list("id", "progress"))

        counts, _warnings = self.run_import(export_zip(months))

        self.assertEqual(counts["music"], 0)
        self.assertEqual(counts["skipped"], 4)
        self.assertEqual(dict(Music.objects.values_list("id", "progress")), before)

    def test_plays_already_scrobbled_live_are_skipped(self, *_mocks):
        ListenBrainzScrobbleProcessor().process_listens(
            [listen(1707000000), listen(1707003600)], self.user
        )

        counts, _warnings = self.run_import(
            export_zip({"listens/2024/2.jsonl": [listen(1707000000)]})
        )

        self.assertEqual(counts["music"], 0)
        self.assertEqual(counts["skipped"], 1)

    def test_mbid_mapping_fills_missing_ids(self, *_mocks):
        mapping = {"recording_mbid": RECORDING, "artist_mbids": []}

        self.run_import(
            export_zip({"listens/2024/2.jsonl": [listen(1707000000, mapping=mapping)]})
        )

        self.assertEqual(Music.objects.get(user=self.user).item.media_id, RECORDING)

    def test_jsonl_and_json_files(self, *_mocks):
        jsonl = io.BytesIO(
            (json.dumps(listen(1707000000)) + "\nnot json\n").encode()
        )
        counts, warnings = self.run_import(jsonl)
        self.assertEqual(counts["music"], 1)
        self.assertEqual(counts["failed"], 1)
        self.assertIn("1 listens could not be imported", warnings)

        listens = [listen(1707007200), listen(1707003600)]
        for payload in (listens, {"payload": {"listens": [listen(1707010800)]}}):
            counts, _warnings = self.run_import(
                io.BytesIO(json.dumps(payload).encode())
            )
            self.assertGreater(counts["music"], 0)
        self.assertEqual(len(play_times(self.user)), 4)

    def test_rejects_files_without_listens(self, *_mocks):
        for upload in (
            export_zip({"feedback.jsonl": []}),
            io.BytesIO(b"[]"),
            io.BytesIO(b"artist,track\nBand,Song\n"),
        ):
            with self.subTest(), self.assertRaises(MediaImportError):
                self.run_import(upload)

    def test_requires_music_tracking(self, *_mocks):
        self.user.music_enabled = False

        with self.assertRaises(MediaImportError):
            self.run_import(io.BytesIO(json.dumps([listen(1707000000)]).encode()))

    def test_upload_queues_the_import(self, *_mocks):
        self.client.login(username="lb", password="12345")
        upload = SimpleUploadedFile("export.zip", export_zip({}).read())

        with patch("integrations.views._queue_staged_task_or_message") as queue:
            self.client.post(
                reverse("import_listenbrainz"), {"listenbrainz_export": upload}
            )

        self.assertEqual(queue.call_args.kwargs["user_id"], self.user.id)
