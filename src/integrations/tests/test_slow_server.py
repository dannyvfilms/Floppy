"""A slow or still-starting self-hosted server (#1592)."""

from unittest.mock import MagicMock, patch

import requests
from billiard.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from integrations import tasks
from integrations.imports import helpers
from integrations.imports.audiobookshelf import (
    AudiobookshelfClient,
    AudiobookshelfImporter,
)
from integrations.imports.radarr import RadarrClient
from integrations.imports.sonarr import SonarrClient, SonarrImporter
from integrations.imports.storyteller import (
    StorytellerClient,
    StorytellerImporter,
    StorytellerUnreachableError,
)
from integrations.models import (
    AudiobookshelfAccount,
    SonarrInstance,
    StorytellerAccount,
)


def _response(status):
    response = MagicMock(status_code=status)
    response.headers = {}
    return response


@patch("integrations.safe_fetch.validate_self_hosted_url")
class SelfHostedTimeoutTests(SimpleTestCase):
    """Library syncs wait longer than pages do."""

    @patch("integrations.imports.radarr.requests.get")
    def test_sync_waits_a_minute_and_connect_check_does_not(self, mock_get, _policy):
        """A sync read waits 60 s; the connect form still gives up at 20 s."""
        mock_get.return_value = _response(200)
        client = RadarrClient("http://radarr:7878", "key")

        client.movies()
        self.assertEqual(mock_get.call_args.kwargs["timeout"], (10, 60))

        client.healthcheck()
        self.assertEqual(mock_get.call_args.kwargs["timeout"], 20)

    @patch("integrations.imports.sonarr.requests.get")
    def test_only_an_unanswered_request_is_unreachable(self, mock_get, _policy):
        """Timeouts and gateway errors can be retried; other failures cannot."""
        client = SonarrClient("http://sonarr:8989", "key")
        for failure in (requests.ReadTimeout("slow"), requests.ConnectionError()):
            mock_get.side_effect = failure
            with self.assertRaises(helpers.ConnectionUnreachableError):
                client.series()

        mock_get.side_effect = None
        mock_get.return_value = _response(503)
        with self.assertRaises(helpers.ConnectionUnreachableError):
            client.series()

        for status in (401, 500):
            mock_get.return_value = _response(status)
            with self.assertRaises(helpers.MediaImportError) as caught:
                client.series()
            self.assertNotIsInstance(caught.exception, helpers.ConnectionUnreachableError)

    @patch("integrations.imports.storyteller.requests.get")
    def test_storyteller_position_does_not_hide_a_hung_server(self, mock_get, _policy):
        """A position lookup that times out must reach the sync's limit."""
        mock_get.side_effect = requests.ReadTimeout("slow")

        with self.assertRaises(StorytellerUnreachableError):
            StorytellerClient("http://story:8001", "token").get_position("abc")


class ArrRetryTests(SimpleTestCase):
    """An unanswered sync is queued again later without holding a worker."""

    def _run(self, error, attempt=0):
        with (
            patch(
                "integrations.tasks._media_imports.import_media", side_effect=error
            ),
            patch.object(tasks.import_sonarr, "apply_async") as queued,
        ):
            result = tasks.import_sonarr(1, instance_id=7, attempt=attempt)
        return result, queued

    def test_retries_after_two_then_ten_minutes_then_stops(self):
        """Two delayed tries, then wait for the next scheduled sync."""
        error = helpers.ConnectionUnreachableError("Could not reach Sonarr")

        for attempt, delay in ((0, 120), (1, 600)):
            result, queued = self._run(error, attempt)
            queued.assert_called_once_with(
                kwargs={
                    "user_id": 1,
                    "mode": "new",
                    "instance_id": 7,
                    "attempt": attempt + 1,
                },
                countdown=delay,
            )
            self.assertIn("Trying again", result)

        result, queued = self._run(error, 2)
        queued.assert_not_called()
        self.assertNotIn("Trying again", result)

    def test_other_failures_are_not_retried(self):
        """A rejected key will be rejected again."""
        _result, queued = self._run(helpers.ConnectionAuthError("bad key"))

        queued.assert_not_called()


class SonarrStoppedAnsweringTests(TestCase):
    """A hung Sonarr costs three timeouts, not one per series."""

    def setUp(self):
        """Create a user with one connected Sonarr."""
        user = get_user_model().objects.create_user(username="u", password="p")
        self.instance = SonarrInstance.objects.create(
            user=user,
            base_url="http://sonarr:8989",
            api_key=helpers.encrypt("key"),
        )
        self.user = user

    def _series(self, count):
        return [
            {"id": n, "tmdbId": n, "statistics": {"episodeFileCount": 1}}
            for n in range(1, count + 1)
        ]

    @patch("integrations.imports.sonarr.prune_collection_source_states")
    @patch.object(SonarrImporter, "_resolve_series_item")
    @patch.object(SonarrClient, "episodes")
    @patch.object(SonarrClient, "series")
    def test_stops_after_three_unanswered_series(
        self, mock_series, mock_episodes, mock_resolve, mock_prune
    ):
        """The sync ends, records the error and removes nothing."""
        mock_series.return_value = self._series(20)
        mock_resolve.return_value = MagicMock(title="Show")
        mock_episodes.side_effect = helpers.ConnectionUnreachableError("slow")

        with self.assertRaises(helpers.ConnectionUnreachableError):
            SonarrImporter(self.user, instance=self.instance).import_data()

        self.assertEqual(mock_episodes.call_count, 3)
        mock_prune.assert_not_called()
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.last_error_message, "slow")
        self.assertFalse(self.instance.connection_broken)

    @patch("integrations.imports.sonarr.prune_collection_source_states")
    @patch.object(SonarrImporter, "_resolve_series_item")
    @patch.object(SonarrClient, "episodes")
    @patch.object(SonarrClient, "series")
    def test_time_limit_does_not_prune_unreached_series(
        self, mock_series, mock_episodes, mock_resolve, mock_prune
    ):
        """A slow run cut off by the task time limit removes nothing."""
        mock_series.return_value = self._series(5)
        mock_resolve.return_value = MagicMock(title="Show", id=1)
        mock_episodes.side_effect = SoftTimeLimitExceeded()

        SonarrImporter(self.user, instance=self.instance).import_data()

        mock_prune.assert_not_called()


class StoppedAnsweringTests(TestCase):
    """Storyteller and Audiobookshelf stop after three in a row too."""

    def setUp(self):
        """Create a user with both accounts."""
        self.user = get_user_model().objects.create_user(username="u", password="p")
        self.storyteller = StorytellerAccount.objects.create(
            user=self.user,
            server_url="http://story:8001",
            auth_token=helpers.encrypt("token"),
        )
        self.abs = AudiobookshelfAccount.objects.create(
            user=self.user,
            base_url="http://abs:13378",
            api_token=helpers.encrypt("token"),
        )

    @patch.object(StorytellerClient, "get_position")
    @patch.object(StorytellerClient, "get_books")
    def test_storyteller(self, mock_books, mock_position):
        """The error is recorded and the credentials stay good."""
        mock_books.return_value = [{"uuid": str(n)} for n in range(20)]
        mock_position.side_effect = StorytellerUnreachableError("slow")

        with self.assertRaises(helpers.ConnectionUnreachableError):
            StorytellerImporter(self.user).import_data()

        self.assertEqual(mock_position.call_count, 3)
        self.storyteller.refresh_from_db()
        self.assertEqual(self.storyteller.last_error_message, "slow")
        self.assertFalse(self.storyteller.connection_broken)

    @patch.object(AudiobookshelfClient, "get_library_item")
    def test_audiobookshelf(self, mock_item):
        """A third unanswered lookup in a row ends the import."""
        mock_item.side_effect = requests.ReadTimeout("slow")
        importer = AudiobookshelfImporter(self.user)

        self.assertIsNone(importer._fetch_library_item("a"))
        self.assertIsNone(importer._fetch_library_item("b"))
        with self.assertRaises(helpers.ConnectionUnreachableError):
            importer._fetch_library_item("c")

        self.abs.refresh_from_db()
        self.assertFalse(self.abs.connection_broken)
