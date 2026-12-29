"""A merged file (S03E11E12) records every episode it holds (#2016)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app import live_playback
from app.models import TV, Episode, EpisodeOrder, Item, Status
from integrations import tasks
from integrations.models import JellyfinAccount
from integrations.webhooks.jellyfin import (
    JELLYFIN_EPISODE_END_MISSING_KEY,
    JellyfinWebhookProcessor,
    jellyfin_template_outdated,
)

SEASON = {
    "image": "",
    "season_number": 3,
    "episodes": [{"episode_number": n, "runtime": 22} for n in (11, 12)],
}
SHOW = {
    "media_id": "2004",
    "title": "Malcolm in the Middle",
    "image": "",
    "season/3": SEASON,
    "related": {"seasons": [{"season_number": 3}]},
}
FOUND = {
    "tv_episode_results": [
        {"show_id": 2004, "season_number": 3, "episode_number": 11},
    ],
    "tv_results": [],
}


@patch("app.providers.services.get_media_metadata", return_value=SEASON)
@patch("app.providers.tmdb.tv_with_seasons", return_value=SHOW)
@patch("app.providers.tmdb.find", return_value=FOUND)
class MergedEpisodeWebhookTests(TestCase):
    """Jellyfin and Emby report the last episode of a file as IndexNumberEnd."""

    def setUp(self):
        """Create a viewer."""
        self.user = get_user_model().objects.create_superuser(
            username="testuser", token="test-token"
        )

    def tearDown(self):
        """Clear cached state."""
        live_playback.clear_user_playback_state(self.user.id)
        cache.delete(JELLYFIN_EPISODE_END_MISSING_KEY.format(user_id=self.user.id))

    def _item(self, **extra):
        return {
            "Id": "jf-merged",
            "Type": "Episode",
            "Name": "Malcolm",
            "SeriesName": "Malcolm in the Middle",
            "ParentIndexNumber": 3,
            "IndexNumber": 11,
            "ProviderIds": {"Tvdb": "301234"},
            **extra,
        }

    def _jellyfin(self, event, item, *, played, **extra):
        response = self.client.post(
            reverse("jellyfin_webhook", kwargs={"token": "test-token"}),
            data={
                "Event": event,
                "Item": {**item, "UserData": {"Played": played}},
                **extra,
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)

    def _watched(self):
        return sorted(
            Episode.objects.filter(related_season__user=self.user).values_list(
                "item__episode_number", flat=True
            )
        )

    def test_play_then_stop_records_both_episodes_once(self, *_mocks):
        """The reported file marks E11 and E12; a resent Stop adds nothing."""
        item = self._item(IndexNumberEnd=12)
        self._jellyfin("Play", item, played=False)
        self.assertEqual(self._watched(), [])
        self._jellyfin("Stop", item, played=True)
        self._jellyfin("Stop", item, played=True)

        self.assertEqual(self._watched(), [11, 12])
        self.assertFalse(jellyfin_template_outdated(self.user.id))

    def test_connected_server_records_both_from_its_stored_match(self, *_mocks):
        """A file already matched to E11 still adds E12."""
        identity = self._connect()
        # The first delivery only knows the file held E11, and remembers that.
        self._jellyfin("Stop", self._item(), played=True, **identity)
        self.assertEqual(self._watched(), [11])

        with self._spy_stored_playback() as stored:
            self._jellyfin(
                "Stop", self._item(IndexNumberEnd=12), played=True, **identity
            )
        stored.assert_called_once()
        self.assertEqual(self._watched(), [11, 12])

    def _spy_stored_playback(self):
        return patch.object(
            JellyfinWebhookProcessor,
            "_process_stored_playback",
            autospec=True,
            side_effect=JellyfinWebhookProcessor._process_stored_playback,
        )

    def _connect(self):
        JellyfinAccount.objects.create(
            user=self.user,
            base_url="http://jellyfin.local",
            api_key="key",
            server_id="server",
            jellyfin_user_id="viewer",
        )
        return {"ServerId": "server", "UserId": "viewer"}

    def test_failure_part_way_is_retried_in_full(self, *_mocks):
        """A failed second episode leaves nothing behind for the retry to skip."""
        identity = self._connect()
        payload = {
            "Event": "Stop",
            "Item": {**self._item(IndexNumberEnd=12), "UserData": {"Played": True}},
            **identity,
        }
        record = JellyfinWebhookProcessor.record_episode_play

        def fail_on_second(processor, user, episode_item, *args):
            if episode_item.episode_number == 12:
                raise RuntimeError("database write failed")
            return record(processor, user, episode_item, *args)

        def send():
            tasks.process_webhook(
                "jellyfin",
                payload,
                self.user.id,
                received_at="2026-01-01T12:00:00+00:00",
                event_id="same-delivery",
            )

        with (
            patch.object(
                JellyfinWebhookProcessor, "record_episode_play", fail_on_second
            ),
            self.assertRaises(RuntimeError),
        ):
            send()
        self.assertEqual(self._watched(), [])

        send()
        self.assertEqual(self._watched(), [11, 12])

    def test_custom_episode_order_uses_the_mapped_episodes(self, *_mocks):
        """E11 and E12 are E10 and E20 in the chosen order, never E11."""
        show = Item.objects.create(
            source="tmdb",
            media_type="tv",
            media_id="2004",
            title="Malcolm in the Middle",
            image="",
        )
        order = EpisodeOrder.objects.create(
            show=show,
            provider="tmdb",
            series_id="2004",
            key="edit",
            label="Edit",
            revision="v1",
            catalogue={},
        )
        fields = {
            "source": "tmdb",
            "media_id": order.media_id,
            "episode_order": order,
            "season_number": 1,
            "title": "Malcolm",
            "image": "",
        }
        Item.objects.create(media_type="season", **fields)
        for number, native in ((10, "a"), (11, "other"), (20, "b")):
            Item.objects.create(
                media_type="episode",
                episode_number=number,
                provider_episode_id=native,
                **fields,
            )
        TV.objects.create(
            user=self.user,
            item=show,
            active_episode_order=order,
            status=Status.IN_PROGRESS.value,
        )
        catalogue = {
            "episodes": [
                {
                    "season_number": 3,
                    "episode_number": number,
                    "provider_episode_id": native,
                }
                for number, native in ((11, "a"), (12, "b"))
            ]
        }
        identity = self._connect()
        item = self._item(IndexNumberEnd=12)

        with patch(
            "app.providers.episode_orders.fetch_order", return_value=catalogue
        ):
            self._jellyfin("Stop", item, played=True, **identity)
            self.assertEqual(self._watched(), [10, 20])
            with self._spy_stored_playback() as stored:
                self._jellyfin("Stop", item, played=True, **identity)
            stored.assert_called_once()
            self.assertEqual(self._watched(), [10, 20])

    def test_range_past_the_season_keeps_the_real_episodes(self, *_mocks):
        """A wrong end number does not fail the webhook or invent episodes."""
        self._jellyfin("Stop", self._item(IndexNumberEnd=14), played=True)

        self.assertEqual(self._watched(), [11, 12])

    def test_single_episode_records_one(self, *_mocks):
        """The template sends null for an ordinary file."""
        self._jellyfin("Stop", self._item(IndexNumberEnd=None), played=True)

        self.assertEqual(self._watched(), [11])
        self.assertFalse(jellyfin_template_outdated(self.user.id))

    def test_old_template_asks_to_be_recopied(self, *_mocks):
        """Without the field Floppy cannot see the second episode."""
        self._jellyfin("Stop", self._item(), played=True)

        self.assertEqual(self._watched(), [11])
        self.assertTrue(jellyfin_template_outdated(self.user.id))

    def test_emby_records_both_episodes(self, *_mocks):
        """Emby sends IndexNumberEnd without any template."""
        response = self.client.post(
            reverse("emby_webhook", kwargs={"token": "test-token"}),
            data={
                "data": (
                    '{"Event": "playback.stop", "PlaybackInfo": '
                    '{"PlayedToCompletion": true}, "Item": {"Type": "Episode", '
                    '"Name": "Malcolm", "SeriesName": "Malcolm in the Middle", '
                    '"ParentIndexNumber": 3, "IndexNumber": 11, '
                    '"IndexNumberEnd": 12, "ProviderIds": {"Tvdb": "301234"}}}'
                )
            },
        )
        self.assertEqual(response.status_code, 200)

        self.assertEqual(self._watched(), [11, 12])
