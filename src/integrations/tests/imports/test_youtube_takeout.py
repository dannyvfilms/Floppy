import io
import json
import tarfile
import zipfile
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from app.models import Item, MediaTypes, Sources, Status, Video, VideoPlay
from app.models.video import DeletedYouTubePlay
from app.services.youtube_duration import reconcile_days
from integrations import import_progress
from integrations.imports import youtube_takeout
from integrations.imports.helpers import MediaImportError
from integrations.tasks._import_helpers import format_import_message


def watch(video_id, time, title="Watched A Video", channel="A Channel", **extra):
    """Build one Takeout watch record."""
    record = {
        "header": "YouTube",
        "title": title,
        "titleUrl": f"https://www.youtube.com/watch?v={video_id}",
        "subtitles": [{"name": channel, "url": "https://www.youtube.com/channel/x"}],
        "time": time,
        "products": ["YouTube"],
    }
    record.update(extra)
    return record


def as_file(records):
    """Return an upload-like file holding the records as JSON."""
    return BytesIO(json.dumps(records).encode())


class YouTubeTakeoutParsingTests(TestCase):
    """Pure parsing rules."""

    @patch("integrations.imports.youtube_takeout.zipfile.ZipFile")
    def test_large_zip_member_is_rejected_before_decompression(self, zip_file):
        """A compressed export cannot allocate an unbounded history payload."""
        archive = zip_file.return_value.__enter__.return_value
        archive.namelist.return_value = ["watch-history.json"]
        archive.getinfo.return_value.file_size = youtube_takeout.MAX_HISTORY_FILE_BYTES + 1
        with self.assertRaisesRegex(MediaImportError, "too large"):
            youtube_takeout._history_from_zip(BytesIO())
        archive.read.assert_not_called()

    def test_youtube_task_is_tracked_in_import_activity(self):
        from app.signals import _is_tracked_task
        from integrations import tasks

        self.assertTrue(_is_tracked_task(tasks.import_youtube_takeout.name))

    def test_youtube_task_has_a_long_but_bounded_runtime(self):
        from integrations import tasks

        self.assertEqual(tasks.import_youtube_takeout.soft_time_limit, 4 * 60 * 60)
        self.assertEqual(tasks.import_youtube_takeout.time_limit, 4 * 60 * 60 + 300)

    def test_video_id_from_the_url_shapes_takeout_uses(self):
        """Watch, shorts and youtu.be URLs give the id. Posts and junk give none."""
        self.assertEqual(
            youtube_takeout.video_id_from_url(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            ),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            youtube_takeout.video_id_from_url(
                "https://www.youtube.com/shorts/dQw4w9WgXcQ"
            ),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            youtube_takeout.video_id_from_url("https://youtu.be/dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            youtube_takeout.video_id_from_url("https://www.youtube.com/post/Ugkx123"),
            "",
        )
        self.assertEqual(
            youtube_takeout.video_id_from_url(
                "https://example.com/watch?v=dQw4w9WgXcQ"
            ),
            "",
        )
        self.assertEqual(youtube_takeout.video_id_from_url(None), "")

    def test_non_watches_are_left_out(self):
        """Music, ads, removed videos and posts are not watches."""
        good = watch("dQw4w9WgXcQ", "2026-03-01T18:00:00.000Z")
        self.assertIsNotNone(youtube_takeout.entry_from_record(good))
        music = {**good, "header": "YouTube Music"}
        ad = {**good, "details": [{"name": "From Google Ads"}]}
        removed = {
            "header": "YouTube",
            "title": "Watched a video that has been removed",
            "time": good["time"],
        }
        bad_time = {**good, "time": "soon"}
        for record in (music, ad, removed, bad_time, "text", None):
            self.assertIsNone(youtube_takeout.entry_from_record(record))

    def test_title_loses_the_watched_prefix(self):
        """Takeout writes 'Watched ' before every English title."""
        entry = youtube_takeout.entry_from_record(
            watch("dQw4w9WgXcQ", "2026-03-01T18:00:00Z", title="Watched Rick Roll"),
        )
        self.assertEqual(entry["title"], "Rick Roll")
        self.assertEqual(entry["channel"], "A Channel")

    def test_html_parses_one_outer_cell_at_a_time(self):
        """Large Takeout HTML should not be materialized as one BeautifulSoup tree."""
        cards = []
        for video_id, title in (
            ("vidAAAAAAAA", "First video"),
            ("vidBBBBBBBB", "Second video"),
        ):
            cards.append(
                f"""<div class="outer-cell"><div class="header-cell">YouTube</div>
                <div class="content-cell mdl-typography--body-1">Watched
                <a href="https://www.youtube.com/watch?v={video_id}">{title}</a><br>
                Jan 9, 2023, 11:45:14 AM CDT<br></div></div>"""
            )
        html = "<html><body>" + "".join(cards) + "</body></html>"

        original_init = BeautifulSoup.__init__
        parsed_fragments = []

        def track_parse(instance, markup="", *args, **kwargs):
            parsed_fragments.append(markup)
            original_init(instance, markup, *args, **kwargs)

        with (
            patch.object(BeautifulSoup, "__init__", track_parse),
            patch.object(youtube_takeout, "HTML_STREAM_CHUNK_SIZE", 17, create=True),
        ):
            records = youtube_takeout._records_from_html(html)

        self.assertEqual(
            [record["title"] for record in records], ["First video", "Second video"]
        )
        self.assertEqual(len(parsed_fragments), 2)
        self.assertTrue(
            all(
                "outer-cell" in fragment and len(fragment) < len(html)
                for fragment in parsed_fragments
            )
        )


class YouTubeTakeoutImportTests(TestCase):
    """Importing writes videos and one play per video and day."""

    def setUp(self):
        """Create the user."""
        self.user = get_user_model().objects.create_user(username="t", password="x")

    def run_import(self, records):
        """Import the records for the user."""
        return youtube_takeout.importer(as_file(records), self.user, "new")

    def test_deleted_day_is_not_recreated_by_takeout(self):
        """A deleted daily play also suppresses later records for that day."""
        records = [
            watch("vidAAAAAAAA", "2026-03-02T10:00:00Z"),
            watch("vidAAAAAAAA", "2026-03-01T10:00:00Z"),
        ]
        self.run_import(records)
        VideoPlay.objects.get(external_id="youtube:vidAAAAAAAA:2026-03-02").delete()
        self.run_import([*records, watch("vidAAAAAAAA", "2026-03-02T12:00:00Z")])
        self.assertEqual(
            list(VideoPlay.objects.filter(video__user=self.user).values_list("external_id", flat=True)),
            ["youtube:vidAAAAAAAA:2026-03-01"],
        )

    def test_reports_reading_before_loading_history(self):
        def load(_file):
            progress = import_progress.get_progress("youtube-task")
            self.assertEqual(progress["current"], 0)
            self.assertIsNone(progress["total"])
            self.assertEqual(progress["label"], "Reading YouTube history")
            return []

        with import_progress.tracking("youtube-task"), patch.object(
            youtube_takeout, "load_records", side_effect=load
        ):
            self.run_import([])

    def test_creates_completed_videos_and_plays(self):
        """Each video is Completed with a channel, URL and poster, one play per day."""
        counts, report = self.run_import(
            [
                watch("vidAAAAAAAA", "2026-03-02T10:00:00Z", title="Watched B"),
                watch("vidAAAAAAAA", "2026-03-01T10:00:00Z", title="Watched B"),
                watch("vidBBBBBBBB", "2026-03-01T09:00:00Z", title="Watched C"),
                {
                    "header": "YouTube Music",
                    "title": "Watched Song",
                    "time": "2026-03-01T09:00:00Z",
                },
            ],
        )
        self.assertEqual(counts["created"], 2)
        self.assertEqual(Video.objects.filter(user=self.user).count(), 2)
        self.assertEqual(VideoPlay.objects.count(), 3)
        self.assertEqual(VideoPlay.objects.filter(from_takeout=True, from_progress_report=False).count(), 3)
        video = Video.objects.get(item__media_id="vidAAAAAAAA")
        self.assertEqual(video.status, Status.COMPLETED.value)
        self.assertEqual(video.entry_source, "youtube")
        self.assertEqual(video.channel, "A Channel")
        self.assertEqual(video.watch_url, "https://www.youtube.com/watch?v=vidAAAAAAAA")
        self.assertEqual(video.end_date.isoformat()[:10], "2026-03-02")
        self.assertEqual(video.item.title, "B")
        self.assertIn("i.ytimg.com/vi/vidAAAAAAAA/", video.item.image)
        self.assertEqual(report, "")

    def test_same_day_repeats_make_one_play(self):
        """Two views on one day are one play, as with the plays API."""
        self.run_import(
            [
                watch("vidAAAAAAAA", "2026-03-01T10:00:00Z"),
                watch("vidAAAAAAAA", "2026-03-01T11:00:00Z"),
            ],
        )
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_a_shorts_route_classifies_the_shared_item_forever(self):
        """Shorts evidence sticks even when a later export uses a watch URL."""
        self.run_import(
            [watch(
                "vidAAAAAAAA", "2026-03-01T10:00:00Z",
                titleUrl="https://www.youtube.com/shorts/vidAAAAAAAA",
            )],
        )
        item = Item.objects.get(media_id="vidAAAAAAAA")
        self.assertEqual(item.video_format, "short")
        self.assertEqual(item.video_format_source, "shorts_url")

        self.run_import([watch("vidAAAAAAAA", "2026-03-02T10:00:00Z")])
        item.refresh_from_db()
        self.assertEqual(item.video_format, "short")

        plain = Item.objects.create(
            media_id="vidBBBBBBBB", source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value, title="Plain",
        )
        self.run_import([watch("vidBBBBBBBB", "2026-03-02T10:00:00Z")])
        plain.refresh_from_db()
        self.assertEqual(plain.video_format, "")

    def test_importing_twice_adds_nothing(self):
        """A second run of the same file changes nothing and says so."""
        records = [watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")]
        self.run_import(records)
        counts, report = self.run_import(records)
        self.assertEqual(counts[MediaTypes.VIDEO.value], 0)
        self.assertEqual(VideoPlay.objects.count(), 1)
        self.assertNotIn("created", counts)
        self.assertNotIn("updated", counts)

    def test_reimport_updating_many_plays_announces_once(self):
        """Plays updated by save() during one import batch their announcement (#2327)."""
        records = [
            watch(f"vid{index:08d}", f"2026-03-0{day}T10:00:00Z")
            for index in range(20)
            for day in (1, 2)
        ]
        self.run_import(records)
        self.assertEqual(VideoPlay.objects.count(), 40)
        # Force the re-import down the per-play save path, as a file with
        # fuller evidence for already-imported days would.
        VideoPlay.objects.all().update(takeout_times=[], from_takeout=False)

        with patch("app.signals._handle_media_cache_change") as announce:
            with self.captureOnCommitCallbacks(execute=True):
                self.run_import(records)
            play_announcements = [
                call
                for call in announce.call_args_list
                if call.kwargs.get("reason") == "video_play_change"
            ]
            self.assertEqual(len(play_announcements), 1)
            announced = {
                day
                for day_keys, _styles in play_announcements[0].kwargs["history_specs"]
                for day in day_keys
            }
            self.assertEqual(len(announced), 2)

    def test_new_plays_on_a_tracked_video_are_added(self):
        """A later export adds plays without touching the video's status or rating."""
        self.run_import([watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")])
        video = Video.objects.get()
        video.status = Status.DROPPED.value
        video.score = 7
        video.save()
        counts, _ = self.run_import(
            [
                watch("vidAAAAAAAA", "2026-03-05T10:00:00Z"),
                watch("vidAAAAAAAA", "2026-03-01T10:00:00Z"),
            ],
        )
        video.refresh_from_db()
        self.assertEqual(VideoPlay.objects.count(), 2)
        self.assertEqual(counts["updated"], 1)
        self.assertEqual(video.status, Status.DROPPED.value)
        self.assertEqual(video.score, 7)
        self.assertEqual(video.end_date.isoformat()[:10], "2026-03-05")

    def test_shares_plays_with_the_plays_api_key(self):
        """A play the API already stored for that day is not duplicated."""
        item = Item.objects.create(
            media_id="vidAAAAAAAA",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            library_media_type=MediaTypes.VIDEO.value,
            title="B",
        )
        video = Video.objects.create(
            item=item, user=self.user, status=Status.IN_PROGRESS.value
        )
        day = timezone.localtime(
            youtube_takeout.parse_time("2026-03-01T10:00:00Z"),
        ).date()
        video.upsert_play(f"youtube:vidAAAAAAAA:{day}", 100)
        self.run_import([watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")])
        self.assertEqual(VideoPlay.objects.count(), 1)
        play = VideoPlay.objects.get()
        self.assertTrue(play.from_takeout)
        self.assertTrue(play.from_progress_report)
        self.assertEqual(play.progress, 100)

    def test_accepts_the_takeout_zip(self):
        """watch-history.json inside any folder of a zip is found."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(
                "Takeout/YouTube and YouTube Music/history/search-history.json", "[]"
            )
            archive.writestr(
                "Takeout/YouTube and YouTube Music/history/watch-history.json",
                json.dumps([watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")]),
            )
        buffer.seek(0)
        counts, _ = youtube_takeout.importer(buffer, self.user, "new")
        self.assertEqual(counts["created"], 1)

    def test_accepts_takeout_tgz(self):
        """watch-history.json inside a gzip-compressed tar is imported."""
        payload = json.dumps([watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")]).encode()
        buffer = BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            info = tarfile.TarInfo("Takeout/YouTube/history/watch-history.json")
            info.size = len(payload)
            archive.addfile(info, BytesIO(payload))
        buffer.seek(0)
        counts, _ = youtube_takeout.importer(buffer, self.user, "new")
        self.assertEqual(counts["created"], 1)
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_tgz_prefers_json_to_html_even_when_html_appears_first(self):
        buffer = BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for name, payload in (
                ("Takeout/YouTube/history/watch-history.html", b"<html></html>"),
                ("watch-history.json", b"[]"),
            ):
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                archive.addfile(info, BytesIO(payload))
        buffer.seek(0)

        self.assertEqual(youtube_takeout.load_records(buffer), [])

    def test_rejects_oversized_tgz_before_parsing(self):
        """A small compressed archive cannot expand past the scan budget."""
        buffer = BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            payload = b"x" * 4096
            info = tarfile.TarInfo("unrelated.bin")
            info.size = len(payload)
            archive.addfile(info, BytesIO(payload))
        buffer.seek(0)

        with patch.object(
            youtube_takeout, "MAX_TGZ_UNCOMPRESSED_BYTES", 1024, create=True
        ):
            with self.assertRaisesMessage(MediaImportError, "too large"):
                youtube_takeout.load_records(buffer)

    def test_rejects_tgz_over_compressed_archive_limit(self):
        """The uploaded compressed container is capped before decompression."""
        buffer = BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            payload = json.dumps(
                [watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")]
            ).encode()
            info = tarfile.TarInfo("watch-history.json")
            info.size = len(payload)
            archive.addfile(info, BytesIO(payload))
        buffer.seek(0)

        with patch.object(youtube_takeout, "MAX_TGZ_ARCHIVE_BYTES", 8, create=True):
            with self.assertRaisesMessage(MediaImportError, "archive is too large"):
                youtube_takeout.load_records(buffer)

    def test_rejects_tgz_with_too_many_members(self):
        """Tar metadata scanning stops at the configured member bound."""
        buffer = BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for name in ("first.txt", "second.txt"):
                payload = b"x"
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                archive.addfile(info, BytesIO(payload))
        buffer.seek(0)

        with patch.object(youtube_takeout, "MAX_TGZ_MEMBERS", 1, create=True):
            with self.assertRaisesMessage(MediaImportError, "too many files"):
                youtube_takeout.load_records(buffer)

    def test_html_skips_google_ads_by_caption_details_only(self):
        def card(vid, details):
            return f"""<div class="outer-cell"><div class="mdl-grid">
            <div class="header-cell">YouTube<br></div>
            <div class="content-cell mdl-typography--body-1">Watched&nbsp;
            <a href="https://www.youtube.com/watch?v={vid}">T {vid}</a><br>
            Oct 27, 2026, 7:12:45 PM CDT<br></div>
            <div class="content-cell mdl-typography--caption">
            <b>Products:</b><br>&emsp;YouTube<br>{details}
            <b>Why is this here?</b><br>&emsp;Settings were on.</div>
            </div></div>"""

        html = (
            "<html><body>"
            + card("adAAAAAAAAA", "<b>Details:</b><br>&emsp;From&nbsp;Google  Ads<br>")
            + card("okAAAAAAAAA", "")
            + card("othAAAAAAAA", "<b>Details:</b><br>&emsp;Something else<br>")
            + "</body></html>"
        ).encode()
        counts, _ = youtube_takeout.importer(BytesIO(html), self.user, "new")
        self.assertEqual(counts["created"], 2)
        self.assertFalse(Video.objects.filter(item__media_id="adAAAAAAAAA").exists())

    def test_json_other_details_are_not_ads(self):
        good = watch("dQw4w9WgXcQ", "2026-03-01T18:00:00.000Z")
        other = {**good, "details": [{"name": "Something else"}]}
        self.assertIsNotNone(youtube_takeout.entry_from_record(other))

    def test_imports_html_directly_and_from_zip(self):
        html = b"""<html><body><div class="outer-cell"><div>
        <div class="header-cell">YouTube<br></div>
        <div class="content-cell mdl-typography--body-1">Watched&nbsp;
        <a href="https://www.youtube.com/watch?v=vidAAAAAAAA">A &amp; B</a><br>
        <a href="https://www.youtube.com/channel/abc">Channel</a><br>
        Jan 9, 2023, 11:45:14&#8239;AM CDT<br></div></div></div></body></html>"""
        counts, _ = youtube_takeout.importer(BytesIO(html), self.user, "new")
        self.assertEqual(counts["created"], 1)
        video = Video.objects.get()
        self.assertEqual(video.item.title, "A & B")
        self.assertEqual(
            VideoPlay.objects.get().end_date,
            youtube_takeout.parse_time("2023-01-09T16:45:14Z"),
        )
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("Takeout/history/watch-history.html", html)
        buffer.seek(0)
        youtube_takeout.importer(buffer, self.user, "new")
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_html_timestamps_in_non_us_zones_and_24_hour_clocks(self):
        """Takeout writes the viewer's own zone, so #2105 must read more than US ones."""
        expected = datetime(2023, 1, 9, 10, 45, 14, tzinfo=UTC)
        for text in (
            "Jan 9, 2023, 11:45:14\u202fAM CET",
            "Jan 9, 2023, 11:45:14\u00a0AM GMT+1",
            "Jan 9, 2023, 11:45:14 AM UTC+01:00",
            "Jan 9, 2023, 11:45:14 CET",
            "Jan 9, 2023, 9:45:14 PM AEDT",
        ):
            with self.subTest(text=text):
                self.assertEqual(youtube_takeout.parse_time(text), expected)
        self.assertIsNone(youtube_takeout.parse_time("Jan 9, 2023, 11:45:14 AM XYZ"))

    def test_html_timestamps_from_a_german_export(self):
        """German Takeout writes day.month.year with MEZ or MESZ (#2286)."""
        for text, expected in (
            ("05.12.2026, 07:00:25 MEZ", datetime(2026, 12, 5, 6, 0, 25, tzinfo=UTC)),
            (
                "05.07.2026, 10:39:21\u00a0MESZ",
                datetime(2026, 7, 5, 8, 39, 21, tzinfo=UTC),
            ),
        ):
            with self.subTest(text=text):
                self.assertEqual(youtube_takeout.parse_time(text), expected)

    def test_imports_a_german_export_directly_and_from_zip_and_tgz(self):
        """Wiedergabeverlauf.html is the history file in a German export (#2286)."""
        html = b"""<html><body><div class="outer-cell"><div>
        <div class="header-cell">YouTube<br></div>
        <div class="content-cell mdl-typography--body-1">
        <a href="https://www.youtube.com/watch?v=vidAAAAAAAA">Ein Video</a>
        angesehen<br>
        <a href="https://www.youtube.com/channel/abc">Kanal</a><br>
        05.07.2026, 10:39:21 MESZ<br></div></div></div></body></html>"""
        folder = "Takeout/YouTube und YouTube Music/Verlauf"
        members = (
            (f"{folder}/Suchverlauf.html", b"<html></html>"),
            (f"{folder}/Wiedergabeverlauf.html", html),
        )
        zipped = BytesIO()
        with zipfile.ZipFile(zipped, "w") as archive:
            for name, payload in members:
                archive.writestr(name, payload)
        tarred = BytesIO()
        with tarfile.open(fileobj=tarred, mode="w:gz") as archive:
            for name, payload in members:
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                archive.addfile(info, BytesIO(payload))

        for label, upload in (
            ("html", BytesIO(html)),
            ("zip", zipped),
            ("tgz", tarred),
        ):
            with self.subTest(upload=label):
                upload.seek(0)
                records = youtube_takeout.load_records(upload)
                entry = youtube_takeout.entry_from_record(records[0])
                self.assertEqual(len(records), 1)
                self.assertEqual(entry["title"], "Ein Video")
                self.assertEqual(entry["channel"], "Kanal")
                self.assertEqual(
                    entry["time"], datetime(2026, 7, 5, 8, 39, 21, tzinfo=UTC)
                )

    def test_html_rejects_an_unrecognized_watch_timestamp(self):
        html = b"""<html><div class="outer-cell"><div class="header-cell">YouTube</div>
        <div class="content-cell mdl-typography--body-1">
        Watched <a href="https://www.youtube.com/watch?v=vidAAAAAAAA">Video</a><br>
        Jan 9, 2023, 11:45:14 AM XYZ</div></div></html>"""
        with self.assertRaisesMessage(
            MediaImportError, "Could not read a YouTube watch timestamp"
        ):
            youtube_takeout.load_records(BytesIO(html))

    def test_zip_is_opened_in_place_not_read_whole(self):
        """A big export is never loaded into memory just to find the history."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(
                "Takeout/history/watch-history.json",
                json.dumps([watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")]),
            )
        buffer.seek(0)

        class NoFullRead(io.BytesIO):
            def read(self, size=-1):
                if (size is None or size < 0) and self.tell() == 0:
                    msg = "read the whole upload"
                    raise AssertionError(msg)
                return super().read(size)

        upload = NoFullRead(buffer.getvalue())
        counts, _ = youtube_takeout.importer(upload, self.user, "new")
        self.assertEqual(counts["created"], 1)

    def test_import_locks_the_video_before_adding_plays(self):
        """The plays API takes the same row lock, so a day is never added twice."""
        locked = []
        original = youtube_takeout.Video.objects.select_for_update

        def spy(*args, **kwargs):
            locked.append(True)
            return original(*args, **kwargs)

        with patch.object(youtube_takeout.Video.objects, "select_for_update", spy):
            self.run_import([watch("vidAAAAAAAA", "2026-03-01T10:00:00Z")])
        self.assertTrue(locked)
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_bad_files_get_plain_errors(self):
        """Unrelated files and a zip without history fail clearly."""
        for payload, text in (
            (b"<html></html>", "isn't a YouTube watch history"),
            (b'{"a": 1}', "isn't a YouTube watch history"),
        ):
            with self.assertRaisesMessage(MediaImportError, text):
                youtube_takeout.importer(BytesIO(payload), self.user, "new")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("other.txt", "x")
        buffer.seek(0)
        with self.assertRaisesMessage(MediaImportError, "No watch-history.json"):
            youtube_takeout.importer(buffer, self.user, "new")
        with self.assertRaises(MediaImportError):
            youtube_takeout.importer(BytesIO(b"PK\x03\x04junk"), self.user, "new")

    def test_rejects_oversized_direct_history_upload(self):
        """Direct JSON/HTML uploads obey the same selected-history size cap."""
        with patch.object(youtube_takeout, "MAX_HISTORY_FILE_BYTES", 8):
            with self.assertRaisesMessage(MediaImportError, "too large"):
                youtube_takeout.load_records(BytesIO(b"[123456789]"))

    def test_empty_history_imports_nothing(self):
        """An empty list is a valid file with nothing to add."""
        counts, _ = self.run_import([])
        self.assertEqual(Video.objects.count(), 0)
        self.assertEqual(counts[MediaTypes.VIDEO.value], 0)


class YouTubeTakeoutViewTests(TestCase):
    """The settings upload queues the task."""

    def setUp(self):
        """Sign in."""
        self.user = get_user_model().objects.create_user(username="v", password="x")
        self.client.force_login(self.user)

    def test_upload_queues_the_import(self):
        """A posted file is staged and queued with the user and mode."""
        from unittest.mock import patch

        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.urls import reverse

        from integrations.upload_staging import discard_staged_upload

        upload = SimpleUploadedFile("watch-history.json", b"[]")
        with patch("integrations.views.tasks.import_youtube_takeout.delay") as delay:
            response = self.client.post(
                reverse("import_youtube_takeout"),
                {"youtube_takeout": upload, "mode": "new"},
            )
        self.assertEqual(response.status_code, 302)
        kwargs = delay.call_args.kwargs
        self.addCleanup(discard_staged_upload, kwargs["file"])
        self.assertEqual(kwargs["user_id"], self.user.id)
        self.assertEqual(kwargs["mode"], "new")

    def test_missing_file_is_refused(self):
        """No file queues nothing."""
        from unittest.mock import patch

        from django.urls import reverse

        with patch("integrations.views.tasks.import_youtube_takeout.delay") as delay:
            response = self.client.post(
                reverse("import_youtube_takeout"), {"mode": "new"}
            )
        self.assertEqual(response.status_code, 302)
        delay.assert_not_called()


class YouTubeTakeoutAdCleanupTests(TestCase):
    """Importing again removes plays an earlier import made from ads."""

    AD = {"details": [{"name": "From Google Ads"}]}

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="ads", password="12345")

    def run_import(self, records):
        return youtube_takeout.importer(as_file(records), self.user, "new")[0]

    def ids(self):
        return sorted(VideoPlay.objects.filter(video__user=self.user)
                      .values_list("video__item__media_id", flat=True))

    def earlier_import(self):
        """What an import made before ads were skipped: ads look like videos."""
        records = [
            watch("adadadadada", "2026-03-01T18:05:00.250Z", channel="", **self.AD),
            watch("longvideooo", "2026-03-01T18:00:00.000Z"),
        ]
        self.run_import([{k: v for k, v in r.items() if k != "details"} for r in records])
        return records

    def test_ad_plays_and_their_videos_are_removed(self):
        records = self.earlier_import()

        counts = self.run_import(records)

        self.assertEqual(counts["removed_ads"], 1)
        self.assertEqual(self.ids(), ["longvideooo"])
        self.assertFalse(Video.objects.filter(item__media_id="adadadadada").exists())
        self.assertFalse(DeletedYouTubePlay.objects.exists())
        self.assertNotIn("removed_ads", self.run_import(records))

    def test_html_precision_without_milliseconds_still_matches(self):
        records = self.earlier_import()
        records[0]["time"] = "2026-03-01T18:05:00Z"

        self.assertEqual(self.run_import(records)["removed_ads"], 1)

    def test_a_real_watch_of_the_same_video_survives(self):
        """The ad's time goes; the real watch that day is written in its place."""
        self.run_import([watch("samevideooo", "2026-03-01T20:00:00Z")])
        records = [
            watch("samevideooo", "2026-03-01T20:00:00Z", **self.AD),
            watch("samevideooo", "2026-03-01T09:00:00Z"),
        ]

        self.run_import(records)

        play = VideoPlay.objects.get(video__user=self.user)
        self.assertEqual(play.end_date, datetime(2026, 3, 1, 9, tzinfo=UTC))
        self.assertEqual(play.video.end_date, play.end_date)

    def test_plays_seen_by_another_source_are_kept(self):
        records = self.earlier_import()
        VideoPlay.objects.filter(video__item__media_id="adadadadada").update(from_history_sync=True)

        self.assertNotIn("removed_ads", self.run_import(records))
        self.assertEqual(self.ids(), ["adadadadada", "longvideooo"])

    def test_a_rated_video_is_kept_without_the_ad_play(self):
        records = self.earlier_import()
        Video.objects.filter(item__media_id="adadadadada").update(score=7)

        self.run_import(records)

        self.assertEqual(self.ids(), ["longvideooo"])
        self.assertTrue(Video.objects.filter(item__media_id="adadadadada").exists())

    def test_other_users_are_untouched(self):
        records = self.earlier_import()
        other = get_user_model().objects.create_user(username="other", password="12345")
        youtube_takeout.importer(as_file([records[1], watch("adadadadada", records[0]["time"])]), other, "new")

        self.run_import(records)

        self.assertEqual(VideoPlay.objects.filter(video__user=other).count(), 2)

    def test_the_video_an_ad_interrupted_gets_its_time_back(self):
        records = [
            watch("nextvideooo", "2026-03-01T18:20:00Z"),
            watch("adadadadada", "2026-03-01T18:05:00Z", channel="", **self.AD),
            watch("longvideooo", "2026-03-01T18:00:00Z"),
        ]
        self.run_import([{k: v for k, v in r.items() if k != "details"} for r in records])
        Video.objects.filter(item__media_id="longvideooo").update(length_seconds=900)
        long_play = VideoPlay.objects.filter(video__item__media_id="longvideooo")
        reconcile_days(self.user.pk, {datetime(2026, 3, 1, tzinfo=UTC).date()})
        self.assertEqual(long_play.get().estimated_seconds, 300)

        self.run_import(records)

        self.assertEqual(long_play.get().estimated_seconds, 900)

    def test_the_result_message_counts_removed_ads(self):
        message = format_import_message({"video": 0, "removed_ads": 3})

        self.assertEqual(message, "No media was imported. 3 removed as ads.")
