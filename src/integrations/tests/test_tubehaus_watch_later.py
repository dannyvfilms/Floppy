"""Watch Later reads must be complete before Floppy can reconcile TubeHaus."""

from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from requests.cookies import RequestsCookieJar

from integrations import tasks, tubehaus_watch_later
from integrations.imports import helpers, youtube_history
from integrations.models import TubeHausAccount, TubeHausWatchLaterSync, YouTubeAccount
from integrations.tests.test_youtube_history import CONFIG_HTML, FakeResponse
from integrations.tests.test_youtube_history_probe import COOKIES
from integrations.tubehaus_api import TubeHausClient
from integrations.youtube_history_api import (
    YouTubeAccountChangedError,
    YouTubeFormatError,
    YouTubeHistoryClient,
    YouTubeRateLimitError,
)

FIRST = "aaaaaaaaaaa"
SECOND = "bbbbbbbbbbb"
INDEPENDENT = "ccccccccccc"
KEY = "known-account"


def row(video_id):
    return {"playlistVideoRenderer": {"videoId": video_id, "title": {"simpleText": "Example"}}}


def first_page(*rows):
    return {"contents": {"playlistVideoListRenderer": {"playlistId": "WL", "contents": list(rows)}}}


def next_page(*rows):
    return {"onResponseReceivedActions": [{"appendContinuationItemsAction": {"continuationItems": list(rows)}}]}


MORE = {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {"token": "next"}}}}


class WatchLaterClientTests(SimpleTestCase):
    def client_with(self, *pages):
        session = Mock()
        session.cookies = RequestsCookieJar()
        session.request.side_effect = [FakeResponse(text=CONFIG_HTML % "account-1"), *(
            FakeResponse(payload=payload) for payload in pages
        )]
        client = YouTubeHistoryClient(COOKIES, session=session)
        client._load_config()
        return client, session.request

    def test_order_deduplication_and_continuation_request(self):
        client, request = self.client_with(first_page(row(FIRST), MORE), next_page(row(FIRST), row(SECOND)))
        self.assertEqual(list(client.watch_later(client.account_key)), [FIRST, SECOND])
        self.assertEqual(request.call_args_list[1].kwargs["json"]["browseId"], "VLWL")
        self.assertEqual(request.call_args_list[2].kwargs["json"]["continuation"], "next")

    def test_signed_in_and_empty_is_distinct_from_an_error(self):
        client, request = self.client_with(first_page())
        with self.assertRaises(YouTubeAccountChangedError):
            client.watch_later("another-account")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(client.watch_later(client.account_key), {})

    def test_unrecognized_or_repeated_continuation_fails(self):
        for response in ({}, next_page(row(SECOND), MORE), next_page({"unknownRenderer": {}})):
            with self.subTest(response=response):
                client, _ = self.client_with(first_page(row(FIRST), MORE), response)
                with self.assertRaises(YouTubeFormatError):
                    client.watch_later(client.account_key)

    def test_tubehaus_uses_native_list_and_requires_write_acknowledgement(self):
        client = TubeHausClient("https://tubehaus.example", "user", "example")
        with patch("integrations.tubehaus_api.send_to_self_hosted_pinned") as send:
            send.side_effect = [Mock(status_code=200, **{"json.return_value": payload}) for payload in (
                {"accounts": True, "user": "user"}, {"wl": [{"id": FIRST}]}, {"ok": True}, {},
            )]
            self.assertEqual(client.watch_later(), [FIRST])
            client.set_watch_later({"id": SECOND}, on=True)
            self.assertEqual(send.call_args.args, ("POST", "https://tubehaus.example/api/p/yt/list"))
            self.assertEqual(send.call_args.kwargs["json"], {"list": "wl", "on": True, "video": {"id": SECOND}})
            with self.assertRaises(helpers.MediaImportError):
                client.set_watch_later({"id": FIRST}, on=False)

    def test_tubehaus_rejects_an_unexpected_shared_library(self):
        with patch.object(TubeHausClient, "_get", return_value={"accounts": False}):
            with self.assertRaises(helpers.ConnectionAuthError):
                TubeHausClient("https://tubehaus.example", "user", "example").watch_later()


class WatchLaterSyncTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="watch-later")
        self.user.onboarding_status = "completed"
        self.user.save(update_fields=["onboarding_status"])
        self.source = YouTubeAccount.objects.create(
            user=self.user, cookies=youtube_history.encrypt_cookies(COOKIES), account_key=KEY,
        )
        self.destination = TubeHausAccount.objects.create(user=self.user, base_url="https://tubehaus.example")
        self.client.force_login(self.user)
        self.youtube = self.enterContext(patch.object(youtube_history, "client_for")).return_value
        self.youtube.cookies.return_value = COOKIES
        self.tubehaus = self.enterContext(patch("integrations.imports.tubehaus.client_for")).return_value
        self.library = []
        self.tubehaus.watch_later.side_effect = self.library.copy

        def write(video, *, on):
            if on:
                self.library.insert(0, video["id"])
            else:
                self.library.remove(video["id"])

        self.tubehaus.set_watch_later.side_effect = write

    def enable(self):
        tubehaus_watch_later.configure(self.user, enabled=True)

    def sync(self, *video_ids):
        self.youtube.watch_later.return_value = {key: {"id": key} for key in video_ids}
        return tubehaus_watch_later.sync(self.user.pk)

    def test_order_idempotence_removal_and_independent_saves(self):
        self.library.append(INDEPENDENT)
        self.enable()
        self.sync(FIRST, SECOND, INDEPENDENT)
        self.assertEqual(self.library, [FIRST, SECOND, INDEPENDENT])
        self.sync(FIRST, SECOND, INDEPENDENT)
        self.assertEqual(self.tubehaus.set_watch_later.call_count, 2)
        self.library.remove(FIRST)
        self.sync(FIRST, SECOND)
        self.assertEqual(self.library, [SECOND, INDEPENDENT])
        self.sync()
        self.assertEqual(self.library, [INDEPENDENT])
        self.sync(FIRST)
        self.assertEqual(self.library, [FIRST, INDEPENDENT])

    def test_incomplete_playlist_and_rate_limit_perform_no_writes(self):
        self.enable()
        self.sync(FIRST)
        self.tubehaus.reset_mock()
        for error in (YouTubeFormatError("Unreadable playlist."), YouTubeRateLimitError("Rate limited.")):
            TubeHausWatchLaterSync.objects.update(retry_after=None)
            self.youtube.watch_later.side_effect = error
            tubehaus_watch_later.sync(self.user.pk)
            self.tubehaus.watch_later.assert_not_called()
            self.tubehaus.set_watch_later.assert_not_called()
        self.assertEqual(self.library, [FIRST])
        self.source.refresh_from_db()
        self.assertIsNotNone(self.source.retry_after)

    def test_changed_account_stops_sync_and_disconnect_drops_ownership(self):
        self.enable()
        self.sync(FIRST)
        self.youtube.watch_later.side_effect = YouTubeAccountChangedError("Different account.")
        self.sync(FIRST, SECOND)
        state = TubeHausWatchLaterSync.objects.get(destination=self.destination)
        self.assertFalse(state.enabled)
        self.assertEqual(self.library, [FIRST])
        self.client.post(reverse("youtube_disconnect"))
        self.assertFalse(TubeHausWatchLaterSync.objects.exists())
        self.assertEqual(self.library, [FIRST])

    def test_acknowledged_additions_survive_partial_failure(self):
        self.enable()
        write = self.tubehaus.set_watch_later.side_effect
        def flaky_write(video, *, on):
            if video["id"] == FIRST:
                msg = "Temporary write failure."
                raise helpers.MediaImportError(msg)
            write(video, on=on)

        self.tubehaus.set_watch_later.side_effect = flaky_write
        self.sync(FIRST, SECOND)
        state = TubeHausWatchLaterSync.objects.get(destination=self.destination)
        self.assertEqual(state.managed, [SECOND])
        self.assertEqual(self.library, [SECOND])
        TubeHausWatchLaterSync.objects.update(retry_after=None)
        self.tubehaus.set_watch_later.side_effect = write
        self.sync(FIRST, SECOND)
        self.assertEqual(self.library, [FIRST, SECOND])

    def test_disconnect_during_source_read_leaves_destination_untouched(self):
        self.enable()

        def read(_account_key):
            self.destination.delete()
            return {FIRST: {"id": FIRST}}

        self.youtube.watch_later.side_effect = read
        tubehaus_watch_later.sync(self.user.pk)
        self.tubehaus.set_watch_later.assert_not_called()

    def test_manual_sync_respects_the_existing_youtube_session_lock(self):
        self.enable()
        lock = youtube_history.session_lock_key(self.user.pk)
        cache.add(lock, 1, 60)
        self.addCleanup(cache.delete, lock)
        self.assertEqual(tasks.sync_tubehaus_watch_later(self.user.pk), "A YouTube sync is already running.")
        self.youtube.watch_later.assert_not_called()

    def test_shared_provider_api_offers_and_saves_the_sync_switch(self):
        url = reverse("api_provider_detail", args=["tubehaus"])
        detail = self.client.get(url, {"tab": "sync"}).json()
        self.assertFalse(detail["forms"]["tubehaus_watch_later"]["fields"][0]["value"])
        action = reverse("api_provider_form", args=["tubehaus", "tubehaus_watch_later"])
        with patch.object(tasks.sync_tubehaus_watch_later, "delay") as queue:
            result = self.client.post(
                action, {"tab": "sync", "values": {"enabled": True}}, content_type="application/json",
            )
        self.assertEqual(result.status_code, 200)
        self.assertTrue(TubeHausWatchLaterSync.objects.get().enabled)
        queue.assert_called_once_with(user_id=self.user.pk)

    def test_sync_form_and_manual_action_use_the_connected_user(self):
        url = reverse("provider_detail", args=["tubehaus"])
        page = self.client.get(url, {"tab": "sync"})
        field = page.context["provider_forms"]["tubehaus_watch_later"]["fields"][0]
        self.assertFalse(field["value"])
        self.assertFalse(field["disabled"])
        with patch.object(tasks.sync_tubehaus_watch_later, "delay") as queue:
            self.client.post(reverse("tubehaus_watch_later_settings"), {"enabled": "on"})
            queue.assert_called_once_with(user_id=self.user.pk)
            queue.reset_mock()
            self.client.post(reverse("tubehaus_watch_later_now"))
            queue.assert_called_once_with(user_id=self.user.pk)
        self.client.post(reverse("tubehaus_watch_later_settings"))
        self.assertFalse(TubeHausWatchLaterSync.objects.get().enabled)
