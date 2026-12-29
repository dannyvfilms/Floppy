"""A merged file (S03E11E12) records every episode it holds (#2016)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app import live_playback
from app.models import Episode
from integrations.models import JellyfinAccount
from integrations.webhooks.jellyfin import (
    JELLYFIN_EPISODE_END_MISSING_KEY,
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
        """The Play remembers E11 for the file; the Stop still adds E12."""
        JellyfinAccount.objects.create(
            user=self.user,
            base_url="http://jellyfin.local",
            api_key="key",
            server_id="server",
            jellyfin_user_id="viewer",
        )
        item = self._item(IndexNumberEnd=12)
        identity = {"ServerId": "server", "UserId": "viewer"}
        self._jellyfin("Play", item, played=False, **identity)
        self._jellyfin("Stop", item, played=True, **identity)
        self.assertEqual(self._watched(), [11, 12])

        self._jellyfin("Stop", item, played=True, **identity)
        self.assertEqual(self._watched(), [11, 12])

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
