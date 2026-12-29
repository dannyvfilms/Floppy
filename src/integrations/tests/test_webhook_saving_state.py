"""A queued stop stays on the Home card as "saving" until it is applied (#1869)."""

import json
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from app import live_playback
from app.task_cooperation import higher_priority_task_waiting
from integrations import tasks


class QueuedWebhookYieldTests(SimpleTestCase):
    """A long sync steps aside for a webhook queued above its own level."""

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_a_queued_webhook_is_seen_from_a_lower_priority(self):
        with patch("config.celery.app.pool.acquire") as acquire:
            channel = acquire.return_value.__enter__.return_value.default_channel
            channel._q_for_pri = lambda queue, level: f"{queue}:{level}"
            channel.client.llen = lambda key: int(key == "interactive:0")

            self.assertTrue(higher_priority_task_waiting("interactive", 1))


class WebhookSavingStateTests(TestCase):
    """The receiver marks the card; finishing the task clears the mark."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user(
            username="viewer", token="token"
        )

    def play(self, *, ago):
        """Cache a Now Playing card last heard from ``ago`` seconds back."""
        now = int(timezone.now().timestamp())
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "event_type": "media.play",
                "media_type": "movie",
                "media_id": "603",
                "rating_key": "abc",
                "title": "The Matrix",
                "status": "playing",
                "view_offset_seconds": 7000,
                "duration_seconds": 7200,
                "updated_at_ts": now - ago,
                "started_at_ts": now - ago - 7000,
                "expires_at_ts": now + 3600,
                "image": "https://example.com/matrix.jpg",
            },
        )

    def post(self, name, payload):
        """Send a webhook and return the task call, leaving it unprocessed."""
        with patch.object(tasks.process_webhook, "delay") as delay:
            url = reverse(f"{name}_webhook", args=["token"])
            body = json.dumps(payload)
            response = (
                # Emby sends its JSON as a multipart form field.
                self.client.post(url, {"data": body})
                if name == "emby"
                else self.client.post(url, body, content_type="application/json")
            )
        self.assertEqual(response.status_code, 200)
        return delay.call_args

    def card_status(self):
        cards = live_playback.build_home_playback_cards(self.user)
        return cards[0]["status"] if cards else None

    def test_late_stop_keeps_the_card_as_saving_until_processed(self):
        self.play(ago=600)
        self.assertIsNone(self.card_status())

        call = self.post("jellyfin", {"Event": "Stop", "Item": {"Id": "abc"}})

        self.assertEqual(self.card_status(), "saving")
        # The public now-playing state is unchanged.
        self.assertIsNone(live_playback.get_user_playback_state(self.user.id))

        tasks.process_webhook(*call.args, **call.kwargs)

        self.assertNotEqual(self.card_status(), "saving")

    def test_progress_and_other_titles_are_not_saving(self):
        self.play(ago=5)
        self.post("jellyfin", {"Event": "Play", "Item": {"Id": "abc"}})
        self.assertEqual(self.card_status(), "playing")

        self.post("jellyfin", {"Event": "Stop", "Item": {"Id": "other"}})
        self.assertEqual(self.card_status(), "playing")

    def test_emby_and_kodi_stops_are_marked(self):
        for name, payload in (
            ("emby", {"Event": "playback.stop", "Item": {"Id": "abc"}}),
            ("kodi", {"event": "end"}),
        ):
            with self.subTest(name):
                cache.clear()
                self.play(ago=5)
                self.post(name, payload)
                self.assertEqual(self.card_status(), "saving")

    def test_webhooks_outrank_every_other_waiting_task(self):
        webhook = settings.CELERY_TASK_ROUTES["Process media server webhook"]
        self.assertLess(webhook["priority"], settings.CELERY_TASK_PRIORITY_INTERACTIVE)
        self.assertLess(
            webhook["priority"], settings.CELERY_TASK_PRIORITY_STATISTICS_SYNC
        )
