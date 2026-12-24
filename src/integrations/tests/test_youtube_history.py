"""YouTube history sync against synthetic responses; no live account.

``mock_data/youtube_history_*.json`` follow the shapes the YouTube website
reads from ``/youtubei/v1/browse``.
"""

import datetime
import hashlib
import io
import json
import time
from pathlib import Path
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from app.models import (
    Item,
    ItemTag,
    MediaTypes,
    Movie,
    Podcast,
    PodcastEpisode,
    PodcastPlay,
    PodcastShow,
    Sources,
    Status,
    Video,
    VideoPlay,
    YouTubePositionObservation,
)
from app.services import youtube_play_times
from integrations import tasks
from integrations import youtube_history_api as api
from integrations.imports import helpers, youtube_history, youtube_takeout
from integrations.models import ImportRun, YouTubeAccount, YouTubeSeenPlay

MOCK = Path(__file__).parent / "mock_data"
PART = "aaaaaaaaaaa"
BARE = "bbbbbbbbbbb"
# Held before any test patches it.
RealSession = requests.Session
SESSION_VALUE = "sid-value-not-real"  # pragma: allowlist secret
COOKIE = (
    f"SAPISID={SESSION_VALUE}; __Secure-3PAPISID={SESSION_VALUE}; "
    "LOGIN_INFO=login-not-real; NID=dropped; theme=dark"
)
CONFIG_HTML = (
    '<script>ytcfg.set({"LOGGED_IN":true,'
    '"INNERTUBE_CONTEXT_CLIENT_VERSION":"2.20261101.00.00",'
    '"DATASYNC_ID":"%s||","SESSION_INDEX":"0"});</script>'
)


def load(name):
    """Return one fixture response."""
    return json.loads((MOCK / f"youtube_history_{name}.json").read_text())


def video(video_id, percent=None, duration="10:00", title="A video", channel="Chan"):
    """Build one history row."""
    row = {
        "videoId": video_id,
        "title": {"simpleText": title},
        "shortBylineText": {"simpleText": channel},
    }
    if duration:
        row["lengthText"] = {"simpleText": duration}
    if percent is not None:
        row["thumbnailOverlays"] = [
            {
                "thumbnailOverlayResumePlaybackRenderer": {
                    "percentDurationWatched": percent,
                },
            },
        ]
    return {"videoRenderer": row}


def page(*sections, token=""):
    """Build a response from ``(heading, rows)`` pairs."""
    contents = [
        {
            "itemSectionRenderer": {
                "header": {
                    "itemSectionHeaderRenderer": {"title": {"simpleText": heading}},
                },
                "contents": rows,
            },
        }
        for heading, rows in sections
    ]
    if token:
        contents.append(
            {
                "continuationItemRenderer": {
                    "continuationEndpoint": {"continuationCommand": {"token": token}},
                },
            },
        )
    return {"contents": contents}


class FakeResponse:
    """The parts of ``requests.Response`` the client reads."""

    def __init__(self, status=200, payload=None, text="", location=""):
        """Hold one canned answer."""
        self.status_code = status
        self.text = text
        self.headers = {"Location": location} if location else {}
        self._payload = payload

    def json(self):
        """Return the payload, or fail as a non-JSON body would."""
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeYouTube:
    """Answer the two requests the client makes, by continuation token."""

    def __init__(self, first, pages=None, account="account-1"):
        """Serve ``first`` for the newest page and ``pages[token]`` after it."""
        self.first = first
        self.pages = pages or {}
        self.account = account
        self.failure = None
        self.rotate = None
        self.asked = []
        self.requests = []

    def session(self):
        """Return a real session (with its cookie jar) that never leaves."""
        fake = self

        class Session(RealSession):
            def request(self, method, url, **kwargs):
                fake.requests.append((method, url, kwargs))
                if fake.failure:
                    if isinstance(fake.failure, Exception):
                        raise fake.failure
                    return fake.failure
                if method == "GET":
                    return FakeResponse(text=CONFIG_HTML % fake.account)
                if fake.rotate:
                    self.cookies.set(
                        *fake.rotate,
                        domain=".youtube.com",
                        secure=True,
                    )
                token = kwargs["json"].get("continuation", "")
                fake.asked.append(token)
                answer = fake.pages[token] if token else fake.first
                if isinstance(answer, FakeResponse):
                    return answer
                return FakeResponse(payload=answer)

        return Session()


class ParserTests(TestCase):
    """What the history response yields, and what it leaves unknown."""

    def test_first_page_keeps_unknown_fields_unknown(self):
        """Missing length and progress are not read as zero percent or done."""
        parsed = api.parse_history_page(load("page"))
        entries = {entry.video_id: entry for entry in parsed.entries}

        self.assertEqual(len(entries), 6)
        short = entries["sssssssssss"]
        self.assertEqual(
            (short.title, short.is_short, short.length_seconds, short.day_label),
            ("A short one", True, 0, "Today"),
        )
        self.assertFalse(entries[PART].is_short)
        part = entries[PART]
        self.assertEqual(
            (part.title, part.channel, part.length_seconds, part.percent_watched),
            ("Part watched video", "Sample Channel", 600, 40),
        )
        self.assertEqual(part.day_label, "Today")
        self.assertEqual(entries[BARE].length_seconds, 0)
        self.assertIsNone(entries[BARE].percent_watched)
        # A live row has a viewer count where the channel would be.
        self.assertEqual(entries["ccccccccccc"].channel, "")
        self.assertEqual(entries["ddddddddddd"].length_seconds, 3723)
        self.assertEqual(entries["ddddddddddd"].day_label, "Mar 5, 2025")
        self.assertEqual(parsed.unreadable, 1)
        self.assertEqual(parsed.continuation, "token-page-2")

    def test_a_short_listed_as_a_video_row_is_still_a_short(self):
        """Its link to the Shorts player is what tells it apart."""
        listed = video(PART)
        listed["videoRenderer"]["navigationEndpoint"] = {
            "reelWatchEndpoint": {"videoId": PART},
        }
        by_url = video(BARE)
        by_url["videoRenderer"]["navigationEndpoint"] = {
            "commandMetadata": {"webCommandMetadata": {"url": f"/shorts/{BARE}"}},
        }
        parsed = api.parse_history_page(
            page(("Today", [listed, by_url, video("ddddddddddd")])),
        )

        self.assertEqual(
            [entry.is_short for entry in parsed.entries],
            [True, True, False],
        )

    def test_continuation_page(self):
        """A continuation answers with appended sections and no further token."""
        parsed = api.parse_history_page(load("continuation"))

        self.assertEqual([entry.video_id for entry in parsed.entries], ["fffffffffff"])
        self.assertEqual(parsed.continuation, "")

    def test_signed_out_and_unknown_layouts_are_errors(self):
        """Neither is reported as an empty history."""
        with self.assertRaises(api.YouTubeAuthError):
            api.parse_history_page(
                {"responseContext": {"mainAppWebResponseContext": {"loggedOut": True}}},
            )
        with self.assertRaises(api.YouTubeFormatError):
            api.parse_history_page({"contents": {"somethingNew": []}})
        empty = {"contents": [{"messageRenderer": {"text": {"simpleText": "None"}}}]}
        self.assertEqual(api.parse_history_page(empty).entries, [])

    def test_day_headings(self):
        """Relative and written headings become dates; others are not guessed."""
        today = datetime.date(2026, 3, 11)  # a Wednesday
        cases = {
            "Today": datetime.date(2026, 3, 11),
            "Yesterday": datetime.date(2026, 3, 10),
            "Monday": datetime.date(2026, 3, 9),
            "Wednesday": datetime.date(2026, 3, 4),
            "Mar 5": datetime.date(2026, 3, 5),
            "Dec 30": datetime.date(2025, 12, 30),
            "Feb 29": datetime.date(2024, 2, 29),
            "Mar 5, 2024": datetime.date(2024, 3, 5),
            "Heute": None,
            "Feb 30, 2025": None,
            "": None,
        }
        for label, expected in cases.items():
            with self.subTest(label=label):
                self.assertEqual(api.parse_day_label(label, today), expected)

    def test_cookie_header_keeps_only_session_cookies(self):
        """Unrelated cookies pasted along are never stored."""
        cookies = api.parse_cookie_header(f"Cookie: {COOKIE}")

        self.assertEqual(
            set(cookies),
            {"SAPISID", "__Secure-3PAPISID", "LOGIN_INFO"},
        )
        for bad in ("", "theme=dark", f"SAPISID={SESSION_VALUE}"):
            with self.subTest(bad=bad), self.assertRaises(helpers.MediaImportError):
                api.parse_cookie_header(bad)

    def test_copy_as_curl_is_accepted_whole(self):
        """The whole copied command works; only the session cookies are kept."""
        pairs = f"SAPISID={SESSION_VALUE}; LOGIN_INFO=a:b%3D; NID=dropped"
        url = "'https://www.youtube.com/feed/history'"
        pastes = {
            "chrome -b": f"curl {url} \\\n  -H 'accept: */*' \\\n  -b '{pairs}' \\\n  -H 'dnt: 1'",
            "header": f"curl {url} -H 'Cookie: {pairs}' -H 'dnt: 1'",
            # A one-line input drops the newlines of a multi-line copy.
            "joined": f"curl {url} \\  -b '{pairs}' \\  -H 'dnt: 1'",
            "windows": (
                'curl ^"https://www.youtube.com/^" ^\n  -b ^"'
                + pairs.replace("%", "^%")
                + '^" ^\n  -H ^"dnt: 1^"'
            ),
            "headers": f"accept: */*\ncookie: {pairs}\ndnt: 1",
        }
        for name, paste in pastes.items():
            with self.subTest(name=name):
                self.assertEqual(
                    api.parse_cookie_header(paste),
                    {"SAPISID": SESSION_VALUE, "LOGIN_INFO": "a:b%3D"},
                )

    def test_safari_copy_and_hostile_pastes(self):
        """Safari's layout reads too, and awkward input stays quick."""
        safari = (
            "curl 'https://www.youtube.com/feed/history' \\\n-X 'GET' \\\n"
            f"-H 'Cookie: SAPISID={SESSION_VALUE}; LOGIN_INFO=x' \\\n-H 'Accept: */*'"
        )
        for paste in (safari, safari.replace("\n", "")):
            self.assertEqual(
                set(api.parse_cookie_header(paste)),
                {"SAPISID", "LOGIN_INFO"},
            )
        started = time.monotonic()
        for paste in ('curl -b "' + " " * 200_000, "cookie:" + " " * 200_000):
            with self.assertRaises(helpers.MediaImportError):
                api.parse_cookie_header(paste)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_request_without_cookies_names_the_one_to_copy(self):
        """A cross-origin request carries no sign-in, and the message says so."""
        paste = (
            "curl 'https://youtube.com/' \\\n-X 'GET' \\\n"
            "-H 'Origin: https://www.youtube.com' \\\n-H 'Accept: */*'"
        )

        with self.assertRaisesMessage(helpers.MediaImportError, "youtubei/v1/guide XHR/Fetch request"):
            api.parse_cookie_header(paste)

    def test_a_link_is_explained(self):
        """An address holds no sign-in, and the message says so."""
        with self.assertRaisesMessage(helpers.MediaImportError, "Copy as cURL"):
            api.parse_cookie_header("https://www.youtube.com/feed/history")

    def test_authorization_header(self):
        """The signature matches the website's SAPISIDHASH scheme."""
        header = api.authorization_header({"SAPISID": "abc"}, timestamp=1000)

        digest = hashlib.sha1(b"1000 abc https://www.youtube.com").hexdigest()  # noqa: S324
        self.assertEqual(header, f"SAPISIDHASH 1000_{digest}")
        self.assertTrue(
            api.authorization_header({"SAPISID": "abc"}, "user", 1000).endswith("_u"),
        )

    def test_only_youtube_cookies_are_kept(self):
        """A lookalike domain's cookie is never saved."""
        client = api.YouTubeHistoryClient({"SID": "real"}, session=RealSession())
        client.session.cookies.set("HSID", "other", domain=".notyoutube.com")
        client.session.cookies.set("SSID", "sub", domain="www.youtube.com")

        self.assertEqual(client.cookies(), {"SID": "real", "SSID": "sub"})

    def test_failures_are_told_apart(self):
        """Sign-out, limits, outages and surprises each get their own error."""
        cases = [
            (FakeResponse(401), api.YouTubeAuthError),
            (
                FakeResponse(302, location="https://accounts.google.com/x"),
                api.YouTubeAuthError,
            ),
            (FakeResponse(429), api.YouTubeRateLimitError),
            (
                FakeResponse(302, location="https://www.google.com/sorry/index"),
                api.YouTubeRateLimitError,
            ),
            (FakeResponse(503), api.YouTubeNetworkError),
            (requests.ConnectionError("down"), api.YouTubeNetworkError),
            (FakeResponse(400), api.YouTubeFormatError),
        ]
        for failure, error in cases:
            fake = FakeYouTube(page())
            fake.failure = failure
            client = api.YouTubeHistoryClient({}, session=fake.session())
            with self.subTest(error=error.__name__), self.assertRaises(error):
                client.history_page()
            # The cookies must not follow a redirect off YouTube.
            self.assertFalse(fake.requests[0][2]["allow_redirects"])


class SyncTestCase(TestCase):
    """A connected user and a fake YouTube."""

    def setUp(self):
        """Connect one account."""
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="viewer",
            password="12345",
        )
        self.account = self.connect(self.user)
        self.today = timezone.localdate()
        self.youtube = FakeYouTube(page(("Today", [video(PART, 40)])))
        pause = patch.object(youtube_history, "PAGE_PAUSE_SECONDS", 0)
        pause.start()
        self.addCleanup(pause.stop)
        sessions = patch.object(
            api.requests,
            "Session",
            # Looked up per call: a test may swap in another fake.
            side_effect=lambda: self.youtube.session(),  # noqa: PLW0108
        )
        sessions.start()
        self.addCleanup(sessions.stop)

    def connect(self, user):
        """Save a session for a user."""
        return YouTubeAccount.objects.create(
            user=user,
            cookies=youtube_history.encrypt_cookies(api.parse_cookie_header(COOKIE)),
        )

    def sync(self, user=None, **kwargs):
        """Run one sync the way the task does."""
        return tasks.import_youtube_history((user or self.user).id, **kwargs)

    def plays(self, video_id=PART, user=None):
        """Return the user's plays of a video, oldest first."""
        return list(
            VideoPlay.objects.filter(
                video__user=user or self.user,
                video__item__media_id=video_id,
            ).order_by("end_date"),
        )


class SyncTests(SyncTestCase):
    """Plays, timestamps, progress and duplicates."""

    def test_sync_preserves_changed_positions_without_duplicating_plays(self):
        self.sync()
        self.sync()
        for percent in (80, 10, 10):
            self.youtube.first = page(("Today", [video(PART, percent)]))
            self.sync()
        play = self.plays()[0]
        self.assertEqual(len(self.plays()), 1)
        self.assertEqual(play.progress, 480)
        self.assertEqual(
            list(YouTubePositionObservation.objects.filter(play=play).values_list("percent", flat=True)),
            [40, 80, 10],
        )

    def sync_after(self, minutes, *rows):
        """Sync again as if the last successful one was ``minutes`` ago."""
        YouTubeAccount.objects.filter(pk=self.account.pk).update(
            last_sync_at=timezone.now() - datetime.timedelta(minutes=minutes),
        )
        self.youtube.first = page(("Today", list(rows)))
        self.sync()

    def test_live_badge_is_read_without_waiting_for_metadata(self):
        """The row says it is live; a brief visit is neither finished nor long."""
        live = video(PART, 100, duration=None)
        live["videoRenderer"]["thumbnailOverlays"].append(
            {"thumbnailOverlayTimeStatusRenderer": {"style": "LIVE", "text": {"simpleText": "EN DIRECTO"}}},
        )
        self.sync_after(15, live)
        play = self.plays()[0]
        self.assertEqual(play.video.item.video_format, "live")
        self.assertEqual(play.position_observations.get().video_format, "live")
        # The stream ends and gets a length; its bar is still at the edge.
        self.sync_after(15, video(PART, 100, duration="16:32:46"))
        play = self.plays()[0]
        self.assertEqual(play.video.status, Status.IN_PROGRESS.value)
        self.assertNotEqual(play.estimated_seconds, 59566)

    def test_unclassified_broadcast_at_its_edge_is_not_completed(self):
        self.sync_after(15, video(PART, 100, duration="16:32:46"))
        self.assertEqual(self.plays()[0].video.status, Status.IN_PROGRESS.value)

    def test_replay_played_to_the_end_is_completed(self):
        self.sync_after(15, video(PART, 70, duration="1:00:00"))
        Item.objects.filter(media_id=PART).update(video_format="archive")
        self.sync_after(15, video(PART, 95, duration="1:00:00"))
        self.assertEqual(self.plays()[0].video.status, Status.COMPLETED.value)

    def test_sync_settles_its_estimates(self):
        """History shows one number after a sync, not one now and one later."""
        self.sync_after(15, video(PART, 40))
        play = self.plays()[0]
        self.assertEqual((play.estimated_seconds, play.duration_evidence), (240, ["resume_position"]))

    def test_repeated_row_does_not_hide_the_position(self):
        self.sync_after(15, video(PART, 40), video(PART))
        self.assertEqual(self.plays()[0].position_observations.get().percent, 40)

    def test_new_plays_get_honest_times(self):
        """Today is dated when seen; older days noon, never the sync time."""
        self.youtube.first = page(
            ("Today", [video(PART, 40)]),
            ("Yesterday", [video(BARE, None)]),
            ("Mar 5, 2025", [video("ddddddddddd", 100)]),
        )
        before = timezone.now()

        self.sync()

        today_play = self.plays()[0]
        self.assertGreaterEqual(today_play.end_date, before)
        self.assertEqual(today_play.external_id, f"youtube:{PART}:{self.today}")
        self.assertEqual(today_play.progress, 240)
        self.assertTrue(today_play.from_history_sync)
        self.assertFalse(today_play.from_progress_report)
        old = timezone.localtime(self.plays("ddddddddddd")[0].end_date)
        self.assertEqual((old.date(), old.hour), (datetime.date(2025, 3, 5), 12))
        yesterday = timezone.localtime(self.plays(BARE)[0].end_date)
        self.assertEqual(yesterday.date(), self.today - datetime.timedelta(days=1))
        self.assertEqual(yesterday.hour, 12)

    def test_progress_and_status(self):
        """Unknown progress is not completion; a high position is."""
        self.youtube.first = page(
            ("Today", [video(BARE, None), video("ddddddddddd", 90), video(PART, 40)]),
        )

        self.sync()

        statuses = {
            row.item.media_id: (row.status, row.progress)
            for row in Video.objects.filter(user=self.user).select_related("item")
        }
        self.assertEqual(statuses[BARE], (Status.IN_PROGRESS.value, 0))
        self.assertEqual(statuses[PART], (Status.IN_PROGRESS.value, 240))
        # Floppy fills a completed video's bar; the play keeps the real position.
        self.assertEqual(statuses["ddddddddddd"], (Status.COMPLETED.value, 600))
        self.assertEqual(self.plays("ddddddddddd")[0].progress, 540)

    def test_older_videos_get_no_date_from_today(self):
        """Saving an old watch never stamps the sync time on the video."""
        self.youtube.first = page(
            ("Mar 5, 2025", [video(PART, 100), video(BARE, None)]),
        )

        self.sync()

        for tracked in Video.objects.filter(user=self.user):
            dates = (tracked.start_date, tracked.end_date, tracked.progressed_at)
            for value in filter(None, dates):
                self.assertEqual(
                    timezone.localtime(value).date(),
                    datetime.date(2025, 3, 5),
                    (tracked.item.media_id, dates),
                )

    def test_repeated_syncs_update_one_play(self):
        """A further position raises the play; the time stays as first seen."""
        self.sync()
        first_seen = self.plays()[0].end_date
        self.sync()
        self.youtube.first = page(("Today", [video(PART, 95)]))

        self.sync()

        plays = self.plays()
        self.assertEqual(len(plays), 1)
        self.assertEqual((plays[0].progress, plays[0].end_date), (570, first_seen))
        self.assertEqual(plays[0].video.status, Status.COMPLETED.value)
        self.assertEqual(
            ImportRun.objects.filter(user=self.user, source="youtube_history").count(),
            3,
        )

    def test_a_page_of_plays_announces_once_and_a_noop_sync_never(self):
        """A sync page's plays batch their History announcement (#2327)."""
        ids = [f"{index:011d}" for index in range(40)]
        self.youtube.first = page(
            ("Today", [video(video_id) for video_id in ids]),
            ("Yesterday", [video(f"yesterday{i:02d}") for i in range(5)]),
        )

        with patch("app.signals._handle_media_cache_change") as announce:
            with self.captureOnCommitCallbacks(execute=True):
                self.sync()
            self.assertEqual(VideoPlay.objects.count(), 45)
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

            announce.reset_mock()
            with self.captureOnCommitCallbacks(execute=True):
                self.sync()
            self.assertEqual(
                [
                    call
                    for call in announce.call_args_list
                    if call.kwargs.get("reason") == "video_play_change"
                ],
                [],
            )

    def test_position_never_moves_back(self):
        """Seeking back, or a vanished progress bar, changes nothing."""
        self.sync()
        for percent in (5, None):
            self.youtube.first = page(("Today", [video(PART, percent)]))
            self.sync()

        self.assertEqual(self.plays()[0].progress, 240)

    def test_rewatch_on_another_day_is_a_second_play(self):
        """The current position belongs to the newest day only."""
        self.youtube.first = page(
            ("Today", [video(PART, 50)]),
            ("Mar 5, 2025", [video(PART, 50)]),
        )

        self.sync()

        self.assertEqual([play.progress for play in self.plays()], [0, 300])

    def test_scrobbled_play_is_not_overwritten(self):
        """A client that saw playback keeps its figures and gets no twin."""
        self.sync()
        tracked = Video.objects.get(user=self.user)
        VideoPlay.objects.all().delete()
        YouTubeSeenPlay.objects.all().delete()
        reported = timezone.now() - datetime.timedelta(hours=1)
        tracked.upsert_play(f"youtube:{PART}:{self.today}", 100, end_date=reported)
        self.youtube.first = page(("Today", [video(PART, 95)]))

        self.sync()

        plays = self.plays()
        self.assertEqual(len(plays), 1)
        self.assertEqual((plays[0].progress, plays[0].end_date), (100, reported))
        self.assertTrue(plays[0].from_history_sync)

    def test_scrobbler_after_sync_updates_the_same_play(self):
        """Both name the day the same way."""
        self.sync()

        Video.objects.get(user=self.user).upsert_play(
            f"youtube:{PART}:{self.today}",
            500,
        )

        plays = self.plays()
        self.assertEqual(len(plays), 1)
        self.assertEqual(plays[0].progress, 500)

    def test_takeout_after_sync_corrects_the_estimated_time(self):
        """Takeout knows when; the synced play takes that time, not a twin."""
        self.sync()
        watched = timezone.now().replace(microsecond=0) - datetime.timedelta(minutes=30)
        watched = max(
            watched,
            timezone.make_aware(datetime.datetime.combine(self.today, datetime.time())),
        )
        record = {
            "header": "YouTube",
            "title": "Watched A video",
            "titleUrl": f"https://www.youtube.com/watch?v={PART}",
            "time": watched.astimezone(datetime.UTC).isoformat(),
        }

        youtube_takeout.importer(
            io.BytesIO(json.dumps([record]).encode()),
            self.user,
            "new",
        )

        plays = self.plays()
        self.assertEqual(len(plays), 1)
        self.assertEqual(plays[0].end_date, watched)
        self.assertEqual(plays[0].progress, 240)
        self.assertEqual(plays[0].video.end_date, watched)

    def test_deleted_play_stays_deleted(self):
        """The next sync does not bring back what the user removed."""
        self.sync()
        VideoPlay.objects.all().delete()
        self.youtube.first = page(("Today", [video(PART, 95)]))

        self.sync()

        self.assertEqual(self.plays(), [])

    def test_deleted_video_stays_deleted(self):
        """Removing the video is respected too."""
        self.sync()
        Video.objects.all().delete()
        self.youtube.first = page(("Today", [video(PART, 95)]))

        self.sync()

        self.assertFalse(Video.objects.exists())

    def test_users_do_not_share_plays(self):
        """The item is shared; plays, positions and ledgers are not."""
        other = get_user_model().objects.create_user(
            username="other",
            password="12345",
        )
        self.connect(other)
        self.sync()
        self.youtube = FakeYouTube(
            page(("Today", [video(PART, 10)])),
            account="account-2",
        )

        self.sync(other)

        self.assertEqual(Item.objects.filter(media_id=PART).count(), 1)
        self.assertEqual([play.progress for play in self.plays()], [240])
        self.assertEqual([play.progress for play in self.plays(user=other)], [60])
        self.assertEqual(YouTubeSeenPlay.objects.count(), 2)

    def test_routine_sync_reads_only_what_is_new(self):
        """Older pages are not fetched again."""
        self.youtube.first = page(
            ("Today", [video(PART, 40)]),
            ("Mar 5, 2025", [video(BARE)]),
            token="p2",
        )

        self.sync()
        self.sync()

        self.assertEqual(self.youtube.asked, ["", ""])

    def test_full_import_walks_older_pages_in_batches(self):
        """The place is kept between runs until the history ends."""
        self.youtube.first = page(("Today", [video(PART, 40)]), token="p2")
        self.youtube.pages = {
            "p2": page(("Mar 5, 2025", [video(BARE)]), token="p3"),
            "p3": page(("Mar 4, 2025", [video("ddddddddddd")])),
        }

        with patch.object(youtube_history, "BACKFILL_PAGES", 1):
            self.sync(full=True)
            self.account.refresh_from_db()
            self.assertEqual(
                (self.account.backfill_active, self.account.backfill_cursor),
                (True, "p3"),
            )
            self.youtube.first = page(("Today", [video(PART, 40)]), token="p2")
            self.sync()

        self.account.refresh_from_db()
        self.assertFalse(self.account.backfill_active)
        # The second run reads down past yesterday, then resumes at its place.
        self.assertEqual(self.youtube.asked, ["", "p2", "", "p2", "p3"])
        self.assertEqual(VideoPlay.objects.count(), 3)

    def test_long_gap_is_handed_to_the_backfill(self):
        """More unread pages than one run covers are not silently dropped."""
        self.account.synced_through = self.today - datetime.timedelta(days=30)
        self.account.save()
        self.youtube.first = page(("Today", [video(PART)]), token="p2")
        self.youtube.pages = {
            "p2": page(("Yesterday", [video(BARE)]), token="p3"),
            "p3": page(("Mar 4, 2025", [video("ddddddddddd")])),
        }

        with (
            patch.object(youtube_history, "ROUTINE_PAGES", 2),
            patch.object(youtube_history, "BACKFILL_PAGES", 5),
        ):
            self.sync()

        self.account.refresh_from_db()
        self.assertFalse(self.account.backfill_active)
        self.assertEqual(
            self.account.backfill_until,
            self.today - datetime.timedelta(days=31),
        )
        self.assertEqual(VideoPlay.objects.count(), 3)

    def test_expired_backfill_place_starts_again(self):
        """An old token is dropped and the backfill still pending."""
        self.youtube.first = page(("Today", [video(PART)]), token="p2")
        self.youtube.pages = {"p2": FakeResponse(400)}

        self.sync(full=True)

        self.account.refresh_from_db()
        self.assertTrue(self.account.backfill_active)
        self.assertEqual(self.account.backfill_cursor, "")
        self.assertEqual(self.account.synced_through, self.today)
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_expired_session_asks_for_reconnection(self):
        """Only a rejected session marks the account broken."""
        self.youtube.failure = FakeResponse(401)

        self.assertIn("signed this session out", self.sync())

        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)
        self.assertIsNone(self.account.retry_after)
        requests_made = len(self.youtube.requests)
        tasks.import_youtube_history_recurring(self.user.id)
        self.assertEqual(len(self.youtube.requests), requests_made)

    def test_unreadable_saved_session_needs_attention(self):
        """A cookie that cannot be decrypted asks for a reconnect."""
        YouTubeAccount.objects.filter(pk=self.account.pk).update(cookies="garbled")

        self.sync()

        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)
        self.assertEqual(self.youtube.requests, [])

    def test_rate_limit_backs_off(self):
        """Scheduled runs wait, longer each time, and the account stays good."""
        self.youtube.failure = FakeResponse(429)
        self.sync()
        self.account.refresh_from_db()
        first = self.account.retry_after - timezone.now()
        self.sync()
        self.account.refresh_from_db()
        second = self.account.retry_after - timezone.now()

        self.assertFalse(self.account.connection_broken)
        self.assertGreater(first, datetime.timedelta(minutes=55))
        self.assertGreater(second, datetime.timedelta(minutes=115))
        made = len(self.youtube.requests)
        self.assertIn("Waiting", tasks.import_youtube_history_recurring(self.user.id))
        self.assertEqual(len(self.youtube.requests), made)

        self.youtube.failure = None
        self.sync()
        self.account.refresh_from_db()
        self.assertEqual(
            (self.account.failure_count, self.account.last_error_message),
            (0, ""),
        )
        self.assertIsNone(self.account.retry_after)

    def test_overlapping_sync_is_skipped(self):
        """One run per account at a time."""
        cache.add(f"youtube-history:{self.user.id}", 1, 60)

        self.assertIn("already running", self.sync())

        self.assertEqual(self.youtube.requests, [])

    def test_renewed_cookies_are_kept_encrypted(self):
        """YouTube's renewals extend the session across restarts."""
        self.youtube.rotate = ("SIDCC", "renewed-value")

        self.sync()

        self.account.refresh_from_db()
        self.assertNotIn("renewed-value", self.account.cookies)
        stored = json.loads(helpers.decrypt(self.account.cookies))
        self.assertEqual(stored["SIDCC"], "renewed-value")

    def test_another_account_starts_its_own_ledger(self):
        """Reconnecting as someone else forgets the first account's place."""
        self.sync()
        self.youtube.account = "account-2"
        self.youtube.first = page(("Today", [video(BARE)]))

        self.sync()

        self.assertEqual(
            list(YouTubeSeenPlay.objects.values_list("key", flat=True)),
            [f"{BARE}:{self.today}"],
        )

    def test_shorts_are_kept_and_tagged(self):
        """Shorts are collected, tagged for filtering, and the tag stays off."""
        short = {
            "shortsLockupViewModel": {
                "onTap": {
                    "innertubeCommand": {"reelWatchEndpoint": {"videoId": BARE}},
                },
                "overlayMetadata": {"primaryText": {"content": "Quick one"}},
            },
        }
        self.youtube.first = page(
            ("Today", [{"reelShelfRenderer": {"items": [short]}}, video(PART)]),
        )

        self.sync()

        tags = ItemTag.objects.filter(tag__user=self.user, tag__name="Shorts")
        self.assertEqual([row.item.media_id for row in tags], [BARE])
        tracked = Video.objects.get(user=self.user, item__media_id=BARE)
        self.assertEqual(tracked.watch_url, f"https://www.youtube.com/shorts/{BARE}")
        # The shared item is classified separately from the per-user tag.
        self.assertEqual(tracked.item.video_format, "short")
        self.assertEqual(len(self.plays(BARE)), 1)

        tags.delete()
        self.youtube.first = page(("Today", [{"reelShelfRenderer": {"items": [short]}}]))
        self.sync()

        self.assertFalse(ItemTag.objects.exists())

    def test_new_watches_are_placed_since_the_last_sync(self):
        """Back to back by length, newest first, never before the last sync."""
        now = datetime.datetime(2026, 3, 11, 15, 0, tzinfo=datetime.UTC)
        previous = now - datetime.timedelta(minutes=15)
        self.account.last_sync_at = previous
        self.account.synced_through = now.date()
        self.account.save()
        self.youtube.first = page(
            (
                "Today",
                [
                    video(PART, duration="5:00"),
                    video(BARE, duration="1:00:00"),
                    video("ddddddddddd", duration="3:00"),
                ],
            ),
        )

        with patch("django.utils.timezone.now", return_value=now):
            self.sync()

        self.assertEqual(self.plays()[0].end_date, now)
        self.assertEqual(
            self.plays(BARE)[0].end_date,
            now - datetime.timedelta(minutes=5),
        )
        self.assertEqual(self.plays("ddddddddddd")[0].end_date, previous)

    def test_watch_just_before_midnight_keeps_its_hour(self):
        """A past day seen right after its last sync is not moved to noon."""
        previous = datetime.datetime(2026, 3, 10, 23, 50, tzinfo=datetime.UTC)
        self.account.last_sync_at = previous
        self.account.synced_through = previous.date()
        self.account.save()
        self.youtube.first = page(("Yesterday", [video(PART)]))
        now = datetime.datetime(2026, 3, 11, 0, 5, tzinfo=datetime.UTC)

        with patch("django.utils.timezone.now", return_value=now):
            self.sync()

        self.assertEqual(
            self.plays()[0].end_date,
            datetime.datetime(2026, 3, 10, 23, 59, 59, tzinfo=datetime.UTC),
        )

    def test_unreadable_dates_are_a_format_error(self):
        """Nothing is dated by guesswork."""
        self.youtube.first = page(("Heute", [video(PART)]))

        self.assertIn("dates", self.sync())

        self.assertFalse(VideoPlay.objects.exists())


class ViewTests(SyncTestCase):
    """Connecting, disconnecting and what the pages show."""

    def setUp(self):
        """Start disconnected and signed in."""
        super().setUp()
        self.account.delete()
        self.client.force_login(self.user)

    def test_connect_stores_encrypted_and_schedules(self):
        """The cookie is checked, encrypted, scheduled and synced."""
        response = self.client.post(reverse("youtube_connect"), {"cookie": COOKIE})

        self.assertEqual(response.status_code, 302)
        account = YouTubeAccount.objects.get(user=self.user)
        self.assertNotIn(SESSION_VALUE, account.cookies)
        schedule = PeriodicTask.objects.get(
            task=tasks.YOUTUBE_HISTORY_RECURRING_TASK_NAME,
        )
        self.assertEqual(schedule.interval.every, 15)
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_refusal_is_logged_without_the_paste(self):
        """The reason reaches the log; the cookie does not."""
        self.youtube.failure = FakeResponse(401)

        with self.assertLogs("integrations", level="WARNING") as logs:
            self.client.post(reverse("youtube_connect"), {"cookie": COOKIE})

        text = "\n".join(logs.output)
        self.assertIn("answered 401", text)
        self.assertIn("connect refused", text)
        self.assertNotIn(SESSION_VALUE, text)

    def test_rejected_cookie_saves_nothing(self):
        """A dead session is refused up front."""
        self.youtube.failure = FakeResponse(401)

        self.client.post(reverse("youtube_connect"), {"cookie": COOKIE})

        self.assertFalse(YouTubeAccount.objects.exists())
        self.assertFalse(PeriodicTask.objects.exists())

    def test_disconnect_removes_session_and_keeps_plays(self):
        """History already imported stays."""
        self.client.post(reverse("youtube_connect"), {"cookie": COOKIE})

        self.client.post(reverse("youtube_disconnect"))

        self.assertFalse(YouTubeAccount.objects.exists())
        self.assertFalse(YouTubeSeenPlay.objects.exists())
        self.assertFalse(PeriodicTask.objects.exists())
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_overview_does_not_call_youtube_file_only(self):
        """Before connecting, automatic import is off, not impossible."""
        url = reverse("provider_detail", args=["youtube"])
        cards = self.client.get(url).context["provider_page"]["overviewCards"]
        card = next(card for card in cards if card["key"] == "import")
        preferences = self.client.get(url, {"tab": "import"}).context[
            "import_preferences"
        ]

        self.assertEqual(card["badge"], "Inactive")
        # The Takeout upload itself still runs once.
        self.assertTrue(preferences["fixedFrequency"])

    def test_connection_tab_lists_the_steps_in_order(self):
        """The steps follow what a person does in the browser."""
        url = reverse("provider_detail", args=["youtube"]) + "?tab=connection"

        response = self.client.get(url)

        guide = response.context["setup_guides"][0]
        self.assertEqual(len(guide["steps"]), 6)
        self.assertFalse(guide["collapsed"])
        self.assertContains(response, "Copy as cURL")

    def test_provider_pages_never_show_the_cookie(self):
        """Every tab renders, connected or not, without the secret."""
        for connected in (False, True):
            if connected:
                self.connect(self.user)
            for tab in ("overview", "connection", "import", "activity"):
                with self.subTest(connected=connected, tab=tab):
                    url = reverse("provider_detail", args=["youtube"])
                    response = self.client.get(f"{url}?tab={tab}")
                    self.assertEqual(response.status_code, 200)
                    self.assertNotContains(response, SESSION_VALUE)
        response = self.client.get(
            reverse("provider_detail", args=["youtube"]) + "?tab=import",
        )
        self.assertContains(response, "Import all history")


class EstimatedTimeTests(SyncTestCase):
    """Guessed times stay clear of what was watched on another screen."""

    def at(self, hour, minute=0):
        return timezone.make_aware(
            datetime.datetime.combine(self.day, datetime.time(hour, minute)),
        )

    def setUp(self):
        super().setUp()
        self.day = self.today - datetime.timedelta(days=1)

    def movie(self, end, minutes, *, started=False, media_id="1"):
        item = Item.objects.create(
            media_id=media_id, source=Sources.TMDB.value, media_type=MediaTypes.MOVIE.value,
            title=f"Movie {media_id}", runtime_minutes=minutes,
        )
        Movie.objects.bulk_create([Movie(
            item=item, user=self.user, status=Status.COMPLETED.value, end_date=end,
            start_date=end - datetime.timedelta(minutes=minutes) if started else None,
        )])

    def guess(self, name, end, *, length=600, order=1, seen=None, previous=None):
        """Store a play the way a sync that ran at ``seen`` leaves it."""
        item = Item.objects.create(
            media_id=name, source=Sources.YOUTUBE.value, media_type=MediaTypes.VIDEO.value,
            library_media_type=MediaTypes.VIDEO.value, title=name,
        )
        video_row = Video.objects.create(
            item=item, user=self.user, status=Status.IN_PROGRESS.value,
            length_seconds=length, end_date=end,
        )
        return VideoPlay.objects.create(
            video=video_row, external_id=f"youtube:{name}:{self.day}", end_date=end,
            from_history_sync=True, history_day=self.day, history_order=order,
            history_observed_at=seen or self.at(19, 33),
            window_start=previous or self.at(15, 40), window_end=seen or self.at(19, 33),
        )

    def place(self, **kwargs):
        return youtube_play_times.place_days(self.user.id, {self.day}, **kwargs)

    def end(self, play):
        play.refresh_from_db()
        return timezone.localtime(play.end_date)

    def evening_of_movies(self):
        self.movie(self.at(18, 54), 100, media_id="polar")
        self.movie(self.at(19, 20), 25, media_id="christmas")
        self.movie(self.at(19, 44), 24, media_id="christmastime")

    def test_videos_move_before_the_movies_and_stay_in_order(self):
        newest = self.guess("short", self.at(19, 33), length=0, order=1)
        older = self.guess("shortb", self.at(19, 33), length=0, order=2)
        oldest = self.guess("long", self.at(18, 37), length=1800, order=3)
        self.evening_of_movies()

        self.place()

        # Polar Express began at 17:14, before the previous sync's 15:40 floor.
        self.assertEqual(self.end(newest), self.at(17, 14))
        self.assertEqual(self.end(older), self.at(17, 13))
        self.assertEqual(self.end(oldest), self.at(17, 12))
        newest.video.refresh_from_db()
        self.assertEqual(newest.video.end_date, newest.end_date)
        self.assertEqual(self.place(), [])

    def test_preview_changes_nothing(self):
        play = self.guess("short", self.at(19, 33))
        self.evening_of_movies()
        self.assertEqual(len(self.place(apply=False)), 1)
        self.assertEqual(self.end(play), self.at(19, 33))

    def test_a_day_without_overlap_is_left_alone(self):
        play = self.guess("short", self.at(16))
        self.movie(self.at(21), 100)
        self.assertEqual(self.place(), [])
        self.assertEqual(self.end(play), self.at(16))

    def test_known_times_never_move(self):
        real = self.guess("real", self.at(19, 33))
        VideoPlay.objects.filter(pk=real.pk).update(from_takeout=True)
        self.evening_of_movies()
        self.assertEqual(self.place(), [])
        self.assertEqual(self.end(real), self.at(19, 33))

    def test_date_only_movies_do_not_block(self):
        self.guess("short", self.at(12, 5))
        self.movie(self.at(12), 100)
        self.assertEqual(self.place(), [])

    def test_a_podcast_is_avoided_while_there_is_room(self):
        play = self.guess(
            "short", self.at(17, 5), seen=self.at(17, 5), previous=self.at(15),
        )
        show = PodcastShow.objects.create(podcast_uuid="s", title="Show")
        episode = PodcastEpisode.objects.create(show=show, episode_uuid="e", title="Ep")
        item = Item.objects.create(
            media_id="e", source=Sources.POCKETCASTS.value,
            media_type=MediaTypes.PODCAST.value, title="Ep",
        )
        podcast = Podcast.objects.create(
            item=item, user=self.user, show=show, episode=episode,
            status=Status.COMPLETED.value,
        )
        PodcastPlay.objects.create(
            podcast=podcast, start_date=self.at(16, 59), end_date=self.at(17, 16),
        )

        self.place()

        self.assertEqual(self.end(play), self.at(16, 59))

    def test_what_cannot_fit_keeps_its_time(self):
        play = self.guess(
            "long", self.at(9), length=3600, seen=self.at(9), previous=self.at(1),
        )
        self.movie(self.at(9, 30), 9 * 60, started=True)
        self.assertEqual(self.place(), [])
        self.assertEqual(self.end(play), self.at(9))

    def test_two_syncs_share_the_free_time_without_drifting(self):
        later = self.guess("later", self.at(19, 33))
        earlier = self.guess(
            "earlier", self.at(18), seen=self.at(18), previous=self.at(15),
        )
        self.evening_of_movies()

        self.place()

        self.assertEqual(self.end(later), self.at(17, 14))
        self.assertEqual(self.end(earlier), self.at(17, 4))
        self.assertEqual(self.place(), [])

    def test_sync_takes_a_late_movie_into_account(self):
        self.youtube.first = page(("Yesterday", [video(PART, 100)]))
        play = self.guess(PART, self.at(19, 33))
        YouTubeSeenPlay.objects.create(account=self.account, key=f"{PART}:{self.day}")
        self.evening_of_movies()

        self.sync()

        self.assertEqual(self.end(play), self.at(17, 14))
