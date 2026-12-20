"""Optional YouTube Data API lookups: topics, languages, and the 30-day limit."""

from datetime import timedelta
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from app.models import Item, MediaTypes, Sources, Video, YouTubeApiMetadata
from app.services import youtube_api

KEY = "SECRET-KEY-VALUE"


def _entry(video_id, topics=(), language="en"):
    return {
        "id": video_id,
        "snippet": {"defaultLanguage": language, "defaultAudioLanguage": language},
        "topicDetails": {"topicCategories": list(topics)},
    }


def _response(items, status=200):
    response = Mock(status_code=status)
    response.json.return_value = {"items": items}
    response.raise_for_status.return_value = None
    return response


class ParseTests(SimpleTestCase):
    def test_topic_urls_become_labels_once(self):
        parsed = youtube_api.parse_video(
            _entry(
                "a",
                [
                    "https://en.wikipedia.org/wiki/Role-playing_video_game",
                    "https://en.wikipedia.org/wiki/Role-playing_video_game",
                    "https://en.wikipedia.org/wiki/Caf%C3%A9",
                    "https://example.com/not-a-topic",
                ],
            )
        )

        self.assertEqual(
            [t["label"] for t in parsed["topics"]],
            ["Role-playing video game", "Café"],
        )
        self.assertEqual(parsed["default_audio_language"], "en")

    def test_a_video_without_topic_details_has_no_topics(self):
        self.assertEqual(youtube_api.parse_video({"id": "a"})["topics"], [])


@override_settings(YOUTUBE_API_KEY="")
class RefreshTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("viewer", password="x")

    def _video(self, number):
        item = Item.objects.create(
            media_id=f"vid{number:08d}",
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            title=f"Video {number}",
        )
        return Video.objects.create(user=self.user, item=item)

    def _with_key(self):
        return patch.object(youtube_api.credentials, "get", return_value=KEY)

    def test_without_a_key_nothing_is_requested(self):
        self._video(1)
        with patch.object(youtube_api.requests, "get") as get:
            written = youtube_api.refresh_for_user(self.user)

        self.assertEqual(written, 0)
        get.assert_not_called()

    def test_videos_are_looked_up_in_one_batched_request(self):
        videos = [self._video(n) for n in range(1, 4)]
        topics = ["https://en.wikipedia.org/wiki/Video_game"]
        found = _response([_entry(v.item.media_id, topics) for v in videos[:2]])
        with self._with_key(), patch.object(
            youtube_api.requests, "get", return_value=found
        ) as get:
            written = youtube_api.refresh_for_user(self.user)

        self.assertEqual(get.call_count, 1)
        self.assertEqual(written, 3)
        ids = get.call_args.kwargs["params"]["id"].split(",")
        self.assertEqual(len(ids), 3)
        self.assertEqual(
            youtube_api.fresh_topics([v.item_id for v in videos]),
            {videos[0].item_id: ["Video game"], videos[1].item_id: ["Video game"]},
        )

    def test_a_fresh_row_is_not_asked_about_again_but_an_old_one_is(self):
        fresh, old = self._video(1), self._video(2)
        now = timezone.now()
        YouTubeApiMetadata.objects.create(item=fresh.item, fetched_at=now)
        YouTubeApiMetadata.objects.create(
            item=old.item, fetched_at=now - timedelta(days=21)
        )
        with self._with_key(), patch.object(
            youtube_api.requests, "get", return_value=_response([])
        ) as get:
            youtube_api.refresh_for_user(self.user)

        self.assertEqual(get.call_args.kwargs["params"]["id"], old.item.media_id)

    def test_data_past_the_storage_limit_is_purged_and_never_read(self):
        old = self._video(1)
        YouTubeApiMetadata.objects.create(
            item=old.item,
            topics=[{"label": "Video game", "url": "u"}],
            fetched_at=timezone.now() - timedelta(days=31),
        )

        self.assertEqual(youtube_api.fresh_topics([old.item_id]), {})
        self.assertEqual(youtube_api.purge_stale(), 1)
        self.assertFalse(YouTubeApiMetadata.objects.exists())

    def test_a_rejected_key_or_used_quota_stops_the_run(self):
        for n in range(1, 4):
            self._video(n)
        with self._with_key(), patch.object(
            youtube_api.requests, "get", return_value=_response([], status=403)
        ):
            written = youtube_api.refresh_for_user(self.user)

        self.assertEqual(written, 0)
        self.assertFalse(YouTubeApiMetadata.objects.exists())

    def test_the_key_is_never_logged_when_a_request_fails(self):
        self._video(1)
        error = requests.ConnectionError(f"https://x/?key={KEY}")
        with self._with_key(), patch.object(
            youtube_api.requests, "get", side_effect=error
        ), self.assertLogs("app.services.youtube_api", level="INFO") as logs:
            youtube_api.refresh_for_user(self.user)

        self.assertNotIn(KEY, "\n".join(logs.output))

    def test_the_scheduled_task_purges_even_when_no_key_is_set(self):
        old = self._video(1)
        YouTubeApiMetadata.objects.create(
            item=old.item, fetched_at=timezone.now() - timedelta(days=40)
        )

        self.assertEqual(youtube_api.refresh_all(), {"refreshed": 0, "purged": 1})
