"""TubeHaus watch history sync."""

import base64
import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from app.models import Item, MediaTypes, Sources, Status, Video, VideoPlay
from integrations import tasks
from integrations.imports import helpers, tubehaus
from integrations.models import TubeHausAccount, YouTubeAccount, YouTubeHistoryExport
from integrations.tubehaus_api import TubeHausClient

VIDEO_ID = "dQw4w9WgXcQ"
WATCHED_AT = datetime.datetime(2026, 3, 4, 20, 30, tzinfo=datetime.UTC)


class Response:
    """A canned TubeHaus reply."""

    def __init__(self, data, status_code=200):
        """Keep the reply body and status."""
        self.data = data
        self.status_code = status_code

    def json(self):
        return self.data

    def raise_for_status(self):
        return None


def library(*, position=30, at=WATCHED_AT, **entry):
    at = int(at.timestamp())
    return {
        "format": "tubehaus-backup",
        "hist": [
            {
                "id": VIDEO_ID,
                "title": "Never Gonna Give You Up",
                "author": "Rick Astley",
                "len": 200,
                "at": at,
                **entry,
            },
        ],
        "pos": {VIDEO_ID: [position, 200, at]},
    }


class TubeHausSyncTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="u", password="p")
        self.account = TubeHausAccount.objects.create(
            user=self.user,
            base_url="http://tubehaus.test:8080",
            username="sam",
            password=helpers.encrypt("secret"),
        )

    def sync(self, data):
        with patch(
            "integrations.tubehaus_api.send_to_self_hosted_pinned",
            return_value=Response(data),
        ) as send:
            result = tubehaus.importer(None, self.user, "new")
        self.send = send
        return result

    def test_imports_play_with_time_position_and_channel(self):
        counts, warnings = self.sync(library())

        play = VideoPlay.objects.get(video__user=self.user)
        self.assertEqual(play.end_date, WATCHED_AT)
        self.assertEqual(play.progress, 30)
        self.assertEqual(
            play.external_id,
            f"youtube:{VIDEO_ID}:{timezone.localtime(WATCHED_AT).date()}",
        )
        self.assertEqual(play.video.status, Status.IN_PROGRESS.value)
        self.assertEqual(play.video.channel, "Rick Astley")
        self.assertEqual(play.video.entry_source, "tubehaus")
        self.assertEqual((counts["created"], warnings), (1, ""))
        headers = self.send.call_args.kwargs["headers"]
        self.assertEqual(
            headers["Authorization"],
            f"Basic {base64.b64encode(b'sam:secret').decode()}",
        )

    def test_repeating_a_sync_adds_nothing_and_progress_only_grows(self):
        self.sync(library())
        counts, _warnings = self.sync(library())
        self.assertNotIn("created", counts)
        self.assertNotIn("updated", counts)

        counts, _warnings = self.sync(library(position=190))
        play = VideoPlay.objects.get(video__user=self.user)
        self.assertEqual((play.progress, counts["updated"]), (190, 1))
        self.assertEqual(Video.objects.get(user=self.user).status, Status.COMPLETED.value)

        self.sync(library(position=5))
        self.assertEqual(VideoPlay.objects.get().progress, 190)

    def poll(self, data):
        """Run the minute poll against the light history and position replies."""
        TubeHausAccount.objects.update(
            last_sync_at=timezone.now() - datetime.timedelta(minutes=1),
        )
        replies = [
            Response({"items": data["hist"], "total": len(data["hist"])}),
            Response({key: value[:2] for key, value in data["pos"].items()}),
        ]
        with patch(
            "integrations.tubehaus_api.send_to_self_hosted_pinned",
            side_effect=replies,
        ):
            return tasks.import_tubehaus_recurring(self.user.id)

    def test_polls_measure_time_watched_and_ignore_skips(self):
        self.sync(library(position=30))
        self.assertIsNone(VideoPlay.objects.get().observed_seconds)
        runs = self.user.import_runs.count()
        minute = datetime.timedelta(minutes=1)

        self.poll(library(position=90, at=WATCHED_AT + minute))
        self.poll(library(position=90, at=WATCHED_AT + minute))
        play = VideoPlay.objects.get()
        self.assertEqual(play.observed_seconds, 60)
        self.assertEqual(play.observed_started_at, WATCHED_AT)

        self.poll(library(position=190, at=WATCHED_AT + minute * 1.1))
        self.poll(library(position=20, at=WATCHED_AT + minute * 2))
        self.poll(library(position=50, at=WATCHED_AT + minute * 2.5))
        play.refresh_from_db()
        self.assertEqual((play.observed_seconds, play.progress), (90, 190))
        self.assertEqual(self.user.import_runs.count(), runs)

    def test_a_video_started_between_polls_is_measured(self):
        data = library()
        data["hist"], data["pos"] = [], {}
        self.sync(data)
        self.poll(library(position=40))
        self.assertEqual(VideoPlay.objects.get().observed_seconds, 40)

    def first_seen(self, **entry):
        """Poll one new video after a save made long before; return its play."""
        self.sync(library(position=0, id="aaaaaaaaaaa"))
        self.poll(library(at=timezone.now(), **entry))
        return VideoPlay.objects.get(video__item__media_id=VIDEO_ID)

    def test_a_short_seen_only_at_its_end_is_guessed_up_to_one_poll(self):
        play = self.first_seen(position=83, len=83)

        # A minute since the last reading, plus the player's save interval.
        self.assertEqual(play.observed_seconds, 70)
        self.assertEqual(play.video.status, Status.COMPLETED.value)

    def test_a_fresh_long_mark_stays_hidden_on_poll_restart_and_full_sync(self):
        empty = {"format": "tubehaus-backup", "hist": [], "pos": {}}
        self.sync(empty)
        YouTubeAccount.objects.create(
            user=self.user, cookies="unused", send_history=True,
            send_since=timezone.now() - datetime.timedelta(days=1),
        )
        mark = library(position=770, len=770, at=timezone.now())
        other = library(position=25, id="bbbbbbbbbbb", at=timezone.now())
        mark["hist"] += other["hist"]
        mark["pos"]["bbbbbbbbbbb"] = other["pos"][VIDEO_ID]
        self.poll(mark)
        self.account.refresh_from_db()
        self.assertEqual(self.account.seen[VIDEO_ID][:1], [770])
        self.assertTrue(self.account.seen[VIDEO_ID][2])
        self.assertFalse(Video.objects.filter(item__media_id=VIDEO_ID).exists())
        self.assertEqual(VideoPlay.objects.count(), 1)
        self.assertFalse(YouTubeHistoryExport.objects.filter(video_id=VIDEO_ID).exists())
        self.poll(mark)  # inclusive cursor
        self.sync(mark)  # a new importer instance and full export
        self.poll(mark)
        self.assertFalse(Video.objects.filter(item__media_id=VIDEO_ID).exists())
        self.assertEqual(VideoPlay.objects.count(), 1)
        self.assertFalse(YouTubeHistoryExport.objects.filter(video_id=VIDEO_ID).exists())

    def test_a_real_long_finish_is_measured(self):
        self.sync(library(position=730, len=770))
        self.poll(library(position=770, len=770, at=WATCHED_AT + datetime.timedelta(seconds=40)))
        play = VideoPlay.objects.get()
        self.assertEqual((play.progress, play.observed_seconds), (770, 40))

    def test_initial_history_and_long_gaps_do_not_infer_a_mark(self):
        self.sync(library(position=770, len=770))
        self.assertEqual(VideoPlay.objects.get().progress, 770)
        self.assertIsNone(VideoPlay.objects.get().observed_seconds)
        TubeHausAccount.objects.update(last_sync_at=timezone.now() - datetime.timedelta(minutes=5))
        data = library(position=770, len=770, id="ccccccccccc", at=timezone.now())
        with patch(
            "integrations.tubehaus_api.send_to_self_hosted_pinned",
            side_effect=[Response({"items": data["hist"]}), Response(data["pos"])],
        ):
            tasks.import_tubehaus_recurring(self.user.id)
        self.assertTrue(VideoPlay.objects.filter(video__item__media_id="ccccccccccc").exists())

    def test_positive_sitting_overrides_mark_sentinel(self):
        data = library(position=1, len=0)
        data["pos"][VIDEO_ID][1] = 1
        start = int(WATCHED_AT.timestamp()) - 40
        data["plays"] = [{
            "id": VIDEO_ID, "started": start, "ended": start + 40,
            "to": 40, "watched": 40, "len": 200,
        }]
        self.sync(data)
        play = VideoPlay.objects.get()
        self.assertEqual((play.progress, play.observed_seconds), (40, 40))
        self.assertEqual(play.video.status, Status.IN_PROGRESS.value)

    def test_rejected_mark_does_not_delete_independent_history(self):
        self.sync({"format": "tubehaus-backup", "hist": [], "pos": {}})
        at = timezone.now()
        mark = library(position=770, len=770, at=at)
        self.poll(mark)
        # Another source can independently report this same video and day.
        item = Item.objects.create(
            media_id=VIDEO_ID, source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value, library_media_type=MediaTypes.VIDEO.value,
            title="Independent history",
        )
        video = Video.objects.create(user=self.user, item=item, length_seconds=770)
        play = VideoPlay.objects.create(
            video=video, external_id=f"youtube:{VIDEO_ID}:{timezone.localtime(at).date()}",
            progress=20, end_date=at, from_history_sync=True,
        )
        before = (play.progress, play.end_date, play.observed_seconds)
        self.poll(mark)
        self.sync(mark)
        play.refresh_from_db()
        self.assertEqual((play.progress, play.end_date, play.observed_seconds), before)
        self.assertTrue(play.from_history_sync)

    def test_jump_to_end_preserves_existing_play_and_rewind_counts_first_save(self):
        self.sync(library(position=30, len=770))
        self.poll(library(position=60, len=770, at=WATCHED_AT + datetime.timedelta(seconds=30)))
        play = VideoPlay.objects.get()
        before = (play.progress, play.observed_seconds, play.end_date, play.video.status)
        self.poll(library(position=770, len=770, at=WATCHED_AT + datetime.timedelta(seconds=60)))
        self.poll(library(position=770, len=770, at=WATCHED_AT + datetime.timedelta(seconds=60)))
        play.refresh_from_db()
        play.video.refresh_from_db()
        self.assertEqual((play.progress, play.observed_seconds, play.end_date, play.video.status), before)
        self.poll(library(position=15, len=770, at=WATCHED_AT + datetime.timedelta(seconds=75)))
        play.refresh_from_db()
        self.assertEqual((play.progress, play.observed_seconds), (60, 45))
        # A delayed mark cannot replace the newer cursor or grow the play.
        self.poll(library(position=770, len=770, at=WATCHED_AT + datetime.timedelta(seconds=60)))
        self.account.refresh_from_db()
        self.assertEqual(self.account.seen[VIDEO_ID][0], 15)
        self.sync(library(position=770, len=770, at=WATCHED_AT + datetime.timedelta(seconds=60)))
        play.refresh_from_db()
        self.assertEqual((play.progress, play.observed_seconds), (60, 45))

    def test_shorts_saved_moments_apart_share_that_time(self):
        self.sync(library(position=0, id="aaaaaaaaaaa"))
        now = timezone.now()
        data = library(position=60, at=now - datetime.timedelta(seconds=5), len=60)
        second = library(position=60, at=now, id="bbbbbbbbbbb", len=60)
        data["hist"] += second["hist"]
        data["pos"]["bbbbbbbbbbb"] = second["pos"][VIDEO_ID]

        self.poll(data)

        play = VideoPlay.objects.get(video__item__media_id="bbbbbbbbbbb")
        self.assertEqual(play.observed_seconds, 5)

    def test_marking_a_started_video_watched_keeps_its_time(self):
        self.sync(library(position=30, at=timezone.now() - datetime.timedelta(days=1)))
        play = VideoPlay.objects.get()
        before = (play.progress, play.observed_seconds, play.end_date, play.video.status)

        self.poll(library(position=200, at=timezone.now()))

        play.refresh_from_db()
        play.video.refresh_from_db()
        self.assertEqual((play.progress, play.observed_seconds, play.end_date, play.video.status), before)

    def test_marking_watched_without_a_length_is_not_a_second_long(self):
        self.sync(library(position=0, id="aaaaaaaaaaa"))
        TubeHausAccount.objects.update(
            last_sync_at=timezone.now() - datetime.timedelta(minutes=1),
        )
        data = library(position=1, at=timezone.now(), len=0)
        data["pos"][VIDEO_ID][1] = 1

        self.poll(data)

        play = VideoPlay.objects.get(video__item__media_id=VIDEO_ID)
        self.assertEqual((play.progress, play.observed_seconds), (0, 70))
        self.assertEqual(play.video.length_seconds, 0)
        self.assertEqual(play.video.status, Status.COMPLETED.value)

    def test_recorded_sittings_are_read_incrementally(self):
        start = int(WATCHED_AT.timestamp())

        def sitting(watched, ended):
            return {
                "id": VIDEO_ID, "started": start, "ended": ended, "from": 0,
                "to": watched, "watched": watched, "len": 200,
                "title": "Never Gonna Give You Up", "author": "Rick Astley",
            }

        self.sync({**library(position=40), "plays": [sitting(40, start)]})
        play = VideoPlay.objects.get()
        self.assertEqual((play.observed_seconds, play.observed_started_at), (40, WATCHED_AT))

        TubeHausAccount.objects.update(last_sync_at=WATCHED_AT)
        page = {"items": [sitting(100, start + 90)], "more": False}
        for _again in range(2):
            with patch(
                "integrations.tubehaus_api.send_to_self_hosted_pinned",
                return_value=Response(page),
            ) as send:
                tasks.import_tubehaus_recurring(self.user.id)
            TubeHausAccount.objects.update(last_sync_at=WATCHED_AT)
            since = start + (90 if _again else 0)
            self.assertIn(f"/api/p/yt/plays?since={since}&", send.call_args.args[1])
        play.refresh_from_db()
        self.assertEqual((play.observed_seconds, play.progress), (100, 100))

    def test_a_sitting_with_no_new_watched_seconds_does_not_move_the_play(self):
        start = int(WATCHED_AT.timestamp())
        sitting = {
            "id": VIDEO_ID, "started": start - 40, "ended": start,
            "to": 40, "watched": 40, "len": 770,
        }
        self.sync({**library(position=40, len=770), "plays": [sitting]})
        play = VideoPlay.objects.get()
        before = (play.progress, play.observed_seconds, play.end_date, play.video.status)
        tubehaus._record(self.account, self.user, {
            "hist": [], "pos": {}, "plays": [{**sitting, "ended": start + 10, "to": 770}],
        })
        play.refresh_from_db()
        play.video.refresh_from_db()
        self.assertEqual((play.progress, play.observed_seconds, play.end_date, play.video.status), before)

    def test_repeat_and_late_readings_count_a_sitting_once(self):
        start = int(WATCHED_AT.timestamp())

        def sitting(watched, began):
            return {
                "id": VIDEO_ID, "started": began, "ended": began + watched,
                "to": watched, "watched": watched, "len": 200,
            }

        # Two sittings of one day, more than the sitting gap apart.
        both = [sitting(40, start - 7200), sitting(60, start)]
        data = {**library(position=60), "plays": both}
        self.sync(data)
        counts, _warnings = self.sync(data)
        self.assertEqual(VideoPlay.objects.get().observed_seconds, 100)
        self.assertNotIn("updated", counts)

        def poll(records):
            TubeHausAccount.objects.update(last_sync_at=WATCHED_AT)
            with patch(
                "integrations.tubehaus_api.send_to_self_hosted_pinned",
                return_value=Response({"items": records, "more": False}),
            ):
                tasks.import_tubehaus_recurring(self.user.id)

        poll([sitting(100, start)])
        poll([sitting(40, start - 7200), sitting(60, start)])  # answered late
        poll([sitting(100, start)])
        self.assertEqual(VideoPlay.objects.get().observed_seconds, 140)

    def test_a_rewatch_on_another_day_is_a_second_play(self):
        self.sync(library())
        self.sync(library(at=WATCHED_AT + datetime.timedelta(days=3)))
        self.assertEqual(VideoPlay.objects.filter(video__user=self.user).count(), 2)

    def test_a_deleted_play_stays_deleted(self):
        self.sync(library())
        VideoPlay.objects.get().delete()
        self.sync(library(position=60))
        self.assertFalse(VideoPlay.objects.exists())

    def test_unreadable_entries_are_counted(self):
        data = library()
        data["hist"] += [{"id": "short", "at": 1}, {"id": VIDEO_ID}]
        _counts, warnings = self.sync(data)
        self.assertIn("2 history entries", warnings)
        self.assertEqual(VideoPlay.objects.count(), 1)

    def test_rejected_password_marks_the_connection_broken(self):
        with (
            patch(
                "integrations.tubehaus_api.send_to_self_hosted_pinned",
                return_value=Response({}, 401),
            ),
            self.assertRaises(helpers.ConnectionAuthError),
        ):
            tubehaus.importer(None, self.user, "new")
        self.account.refresh_from_db()
        self.assertTrue(self.account.connection_broken)

    def test_a_guest_answer_is_not_a_sign_in(self):
        with (
            patch(
                "integrations.tubehaus_api.send_to_self_hosted_pinned",
                return_value=Response({"accounts": True, "user": None}),
            ),
            self.assertRaises(helpers.ConnectionAuthError),
        ):
            TubeHausClient("http://tubehaus.test", "sam", "wrong").healthcheck()

    def test_connect_stores_an_encrypted_password_and_schedules(self):
        self.account.delete()
        self.client.force_login(self.user)
        answers = [Response({"accounts": True, "user": "sam"}), Response(library())]
        with (
            patch(
                "integrations.tubehaus_api.send_to_self_hosted_pinned",
                side_effect=answers,
            ),
            patch("integrations.tasks.import_tubehaus.apply_async"),
        ):
            self.client.post(
                reverse("tubehaus_connect"),
                {"base_url": "http://tubehaus.test", "username": "sam", "password": "pw"},
            )
        account = TubeHausAccount.objects.get(user=self.user)
        self.assertEqual(helpers.decrypt(account.password), "pw")
        self.assertTrue(
            PeriodicTask.objects.filter(task="Import from TubeHaus (Recurring)").exists(),
        )

        self.client.post(reverse("tubehaus_disconnect"))
        self.assertFalse(TubeHausAccount.objects.exists())
        self.assertFalse(
            PeriodicTask.objects.filter(task="Import from TubeHaus (Recurring)").exists(),
        )


class TubeHausSendToYouTubeTests(TestCase):
    """A measured poll queues viewing for YouTube; a library read does not."""

    setUp = TubeHausSyncTests.setUp
    sync = TubeHausSyncTests.sync
    poll = TubeHausSyncTests.poll

    def test_only_viewing_measured_after_opt_in_is_queued_and_sent(self):
        account = YouTubeAccount.objects.create(
            user=self.user,
            cookies="unused",
            send_history=True,
            send_since=WATCHED_AT - datetime.timedelta(hours=1),
        )
        self.sync(library(position=30))
        self.assertFalse(account.exports.exists())

        later = WATCHED_AT + datetime.timedelta(minutes=1)
        with patch("integrations.tasks.send_youtube_history.delay") as delay:
            self.poll(library(position=90, at=later))
            row = account.exports.get()
            self.assertEqual(
                (row.status, row.watched_seconds, row.position_seconds),
                ("pending", 60, 90),
            )
            delay.assert_not_called()
            account.exports.update(next_attempt_at=timezone.now())
            self.poll(library(position=90, at=later))
        delay.assert_called_once_with(user_id=self.user.id)
