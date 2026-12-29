"""One contract for every rating service, and each provider's own requests."""

import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Item, Manga, MediaTypes, Music, Sources, Status
from integrations import rating_views
from integrations.imports.helpers import encrypt
from integrations.models import (
    CAPABILITY_RATING_PUSH,
    OutboundStateDelivery,
    RatingAccount,
    RatingSyncBaseline,
    SyncBinding,
)
from integrations.rating_login_flows import FLOWS
from integrations.rating_services import SERVICES
from integrations.state import rating_logins, rating_pull, registry
from integrations.state.adapters.base import (
    TerminalAdapterError,
    TransientAdapterError,
)
from integrations.state.adapters.hardcover import HardcoverRatingAdapter
from integrations.state.adapters.mal import MALRatingAdapter
from integrations.state.adapters.mangabaka import MangaBakaRatingAdapter
from integrations.state.adapters.mangaupdates import MangaUpdatesRatingAdapter
from integrations.state.adapters.musicbrainz import MusicBrainzRatingAdapter
from integrations.state.adapters.trakt import TraktRatingAdapter
from integrations.state.adapters.tvmaze import TVmazeRatingAdapter
from integrations.state.rating_logins import Login

SEND = "app.providers.services.session.request"
ADAPTERS = {
    "trakt": TraktRatingAdapter,
    "mal": MALRatingAdapter,
    "hardcover": HardcoverRatingAdapter,
    "mangabaka": MangaBakaRatingAdapter,
    "mangaupdates": MangaUpdatesRatingAdapter,
    "musicbrainz": MusicBrainzRatingAdapter,
    "tvmaze": TVmazeRatingAdapter,
}


class Reply:
    """The parts of a requests response the adapters read."""

    def __init__(self, body=None, status=200, headers=None, content=None):
        """Hold one canned reply."""
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        if content is not None:
            self.content = content
        else:
            self.content = b"" if body is None else json.dumps(body).encode()

    def json(self):
        """Return the body."""
        return self._body


def adapter(cls, user, secret=None, username="me"):
    """Build an adapter around a login that records nothing."""
    return cls(user, Login("p1", username, None, secret or {}))


class SharedContractTests(TestCase):
    """What every service must hold, so a new one cannot quietly break it."""

    def setUp(self):
        """Create one user."""
        self.user = get_user_model().objects.create_user(username="u", password="p")

    def test_every_service_has_an_adapter_and_pages(self):
        """A service without its adapter, or a route, would be a dead switch."""
        for slug, service in SERVICES.items():
            with self.subTest(slug):
                self.assertIn(slug, registry.ADAPTER_MODULES)
                self.assertEqual(service.own_login, slug in FLOWS)
        for slug, cls in ADAPTERS.items():
            with self.subTest(slug):
                self.assertTrue(cls.media_types)
                self.assertEqual(
                    CAPABILITY_RATING_PUSH in cls.CAPABILITIES, SERVICES[slug].sends
                )

    def test_scales_round_to_what_the_service_holds(self):
        """A clear stays a clear, and a low score never turns into one."""
        cases = {
            "trakt": ("7.5", "8.0"),
            "mal": ("7.4", "7.0"),
            "hardcover": ("7.5", "8.0"),
            "mangabaka": ("7.4", "7.4"),
            "mangaupdates": ("7.4", "7.4"),
            "musicbrainz": ("7.4", "7.4"),
            "tvmaze": ("7.5", "8.0"),
        }
        for slug, (given, stored) in cases.items():
            with self.subTest(slug):
                target = adapter(ADAPTERS[slug], self.user)
                self.assertIsNone(target.normalize_rating(None))
                self.assertEqual(
                    target.normalize_rating(Decimal(given)), Decimal(stored)
                )
                self.assertGreater(target.normalize_rating(Decimal(0)), 0)

    def test_failures_are_sorted_into_retry_and_stop(self):
        """Busy services are retried; a rejected login is not."""
        target = adapter(TVmazeRatingAdapter, self.user)
        with patch(SEND, return_value=Reply(status=429, headers={"Retry-After": "7"})):
            with self.assertRaises(TransientAdapterError) as caught:
                target.list_ratings()
        self.assertEqual(caught.exception.retry_after, 7)
        with patch(SEND, return_value=Reply(status=401)):
            with self.assertRaises(TerminalAdapterError):
                target.list_ratings()


class ProviderRequestTests(TestCase):
    """The exact requests each provider receives."""

    def setUp(self):
        """Create one user."""
        self.user = get_user_model().objects.create_user(username="u", password="p")

    def sent(self, call, **replies):
        """Run ``call`` and return (method, url, json) for each request."""
        answers = replies.pop("answers", None) or [Reply({})]
        with patch(SEND, side_effect=answers) as send:
            call()
        return [
            (c.args[0], c.args[1], c.kwargs.get("json")) for c in send.call_args_list
        ]

    def test_trakt_sends_one_episode_and_removes_it(self):
        """Only the rating endpoints are touched."""
        target = adapter(
            TraktRatingAdapter,
            self.user,
            {"access_token": "t", "expires_at": 9999999999},
        )
        ((method, url, body),) = self.sent(
            lambda: target.write_rating("episode:tmdb:5:1:2", score=Decimal(8))
        )
        self.assertEqual((method, url), ("POST", "https://api.trakt.tv/sync/ratings"))
        self.assertEqual(
            body["shows"][0],
            {
                "ids": {"tmdb": 5},
                "seasons": [{"number": 1, "episodes": [{"number": 2, "rating": 8}]}],
            },
        )
        ((_, url, body),) = self.sent(
            lambda: target.write_rating("movie:tmdb:5", score=None)
        )
        self.assertTrue(url.endswith("/sync/ratings/remove"))
        self.assertEqual(body, {"movies": [{"ids": {"tmdb": 5}}]})

    def test_trakt_listing_matches_by_any_shared_id(self):
        """A title Floppy knows by IMDb id still finds its Trakt rating."""
        target = adapter(
            TraktRatingAdapter,
            self.user,
            {"access_token": "t", "expires_at": 9999999999},
        )
        movie = {
            "type": "movie",
            "rating": 7,
            "movie": {"ids": {"tmdb": 5, "imdb": "tt1"}},
        }
        empty = Reply([])
        with patch(SEND, side_effect=[Reply([movie]), empty, empty, empty]):
            ratings = target.list_ratings()
        self.assertEqual(ratings, {"movie:tmdb:5": Decimal("7.0")})
        self.assertEqual(target.aliases["movie:imdb:tt1"], "movie:tmdb:5")

    def test_mangabaka_changes_only_the_rating(self):
        """0-100 on the wire, one field, and null to clear."""
        account = type(
            "A",
            (),
            {
                "api_token": encrypt("pat"),
                "connection_broken": False,
                "last_error_message": "",
            },
        )()
        target = MangaBakaRatingAdapter(self.user, Login("p", "", account))
        with patch.object(target, "record"):
            ((method, _, body),) = self.sent(
                lambda: target.write_rating("9", score=Decimal("7.4"))
            )
            self.assertEqual((method, body), ("PATCH", {"rating": 74}))
            ((_, _, body),) = self.sent(lambda: target.write_rating("9", score=None))
        self.assertEqual(body, {"rating": None})

    def test_tvmaze_signs_only_user_calls(self):
        """The key goes to the user API, never to public lookups."""
        target = adapter(TVmazeRatingAdapter, self.user, {"api_key": "k"})
        with patch(SEND, return_value=Reply({"id": 3})) as send:
            target.write_rating("shows/3", score=Decimal(9))
            target.json("GET", "https://api.tvmaze.com/lookup/shows")
        signed, public = send.call_args_list
        self.assertEqual(signed.kwargs["auth"], ("me", "k"))
        self.assertEqual(signed.kwargs["json"], {"vote": 9})
        self.assertNotIn("auth", public.kwargs)

    def test_mangaupdates_clear_uses_delete(self):
        """An absent rating is already cleared."""
        target = adapter(MangaUpdatesRatingAdapter, self.user, {"session_token": "s"})
        ((method, url, _),) = self.sent(
            lambda: target.write_rating("12", score=None),
            answers=[Reply(status=404)],
        )
        self.assertEqual(method, "DELETE")
        self.assertTrue(url.endswith("/series/12/rating"))
        with patch(SEND, return_value=Reply(status=404)):
            self.assertIsNone(target.read_rating("12").score)

    def test_musicbrainz_reads_and_writes_xml(self):
        """Recording ratings are 0-100; zero removes."""
        target = adapter(
            MusicBrainzRatingAdapter,
            self.user,
            {"access_token": "t", "expires_at": 9999999999},
        )
        xml = (
            b'<metadata xmlns="http://musicbrainz.org/ns/mmd-2.0#">'
            b'<recording id="a"><user-rating>60</user-rating></recording></metadata>'
        )
        with patch(SEND, return_value=Reply(content=xml)):
            self.assertEqual(target.read_rating("a").score, Decimal("6.0"))
        with patch(SEND, return_value=Reply()) as send:
            target.write_rating("a", score=None)
        self.assertIn(b"<user-rating>0</user-rating>", send.call_args.kwargs["data"])

    def test_hardcover_never_adds_a_book(self):
        """A book outside the library is reported, not created."""
        target = adapter(HardcoverRatingAdapter, self.user)
        with (
            patch.object(target, "headers", return_value={}),
            patch(
                SEND, return_value=Reply({"data": {"me": [{"user_books": []}]}})
            ) as send,
            self.assertRaises(TerminalAdapterError),
        ):
            target.write_rating("4", score=Decimal(8))
        self.assertEqual(send.call_count, 1)

    def test_mal_reads_both_lists(self):
        """Zero is unrated, and anime and manga keep separate ids."""
        target = adapter(MALRatingAdapter, self.user)
        page = lambda score: Reply(  # noqa: E731
            {"data": [{"node": {"id": 1}, "list_status": {"score": score}}]}
        )
        with (
            patch.object(target, "headers", return_value={}),
            patch(SEND, side_effect=[page(8), page(0)]),
        ):
            self.assertEqual(target.list_ratings(), {"anime/1": Decimal("8.0")})


class SettingsAndSyncTests(TestCase):
    """The shared pages and the shared compare, on services other than TMDB."""

    def setUp(self):
        """Sign in one user with a connected MangaUpdates login."""
        self.user = get_user_model().objects.create_user(username="u", password="p")
        self.client.login(username="u", password="p")
        account = RatingAccount.objects.create(
            user=self.user, provider="mangaupdates", account_id="me", username="me"
        )
        rating_logins.write_secret(account, {"session_token": "s"})
        self.item = Item.objects.create(
            media_id="12",
            source=Sources.MANGAUPDATES.value,
            media_type=MediaTypes.MANGA.value,
            title="Series",
        )

    def enable(self, **data):
        """Turn directions on through the real page."""
        self.client.post(reverse("rating_settings", args=["mangaupdates"]), data)
        return SyncBinding.objects.get(user=self.user, client_kind="mangaupdates")

    def track(self, score=None):
        """Track the series."""
        return Manga.objects.bulk_create(
            [
                Manga(
                    user=self.user,
                    item=self.item,
                    score=score,
                    status=Status.COMPLETED.value,
                )
            ]
        )[0]

    def test_switches_start_off_and_send_nothing(self):
        """Connecting never publishes what is already there."""
        self.track(8)
        self.assertFalse(SyncBinding.objects.exists())
        binding = self.enable()
        self.assertFalse(rating_pull.can_push(binding))
        self.assertFalse(OutboundStateDelivery.objects.exists())

    def test_import_reads_a_service_with_no_rating_list(self):
        """Each tracked title is read, and unrated ones take the rating."""
        self.track()
        binding = self.enable(import_enabled="on")
        with patch(SEND, return_value=Reply({"rating": 7.5})):
            report = rating_pull.reconcile(
                binding, registry.build_adapter(binding), rating_pull.IMPORT
            )
        self.assertEqual(report["imported"], 1)
        self.assertEqual(Manga.objects.get().score, Decimal("7.5"))
        self.assertFalse(OutboundStateDelivery.objects.exists())
        self.assertEqual(RatingSyncBaseline.objects.get().score, Decimal("7.5"))

    def test_disagreement_is_a_conflict(self):
        """Neither side is overwritten."""
        self.track(3)
        binding = self.enable(enabled="on", import_enabled="on")
        with patch(SEND, return_value=Reply({"rating": 7.5})):
            report = rating_pull.reconcile(
                binding, registry.build_adapter(binding), rating_pull.MERGE
            )
        self.assertEqual(report["conflicts"], 1)
        self.assertEqual(Manga.objects.get().score, 3)

    def test_another_kind_of_title_is_not_queued(self):
        """A track never becomes a skipped row under a manga service."""
        binding = self.enable(enabled="on")
        track = Item.objects.create(
            media_id="0b9d8b0e-0000-0000-0000-000000000000",
            source=Sources.MUSICBRAINZ.value,
            media_type=MediaTypes.MUSIC.value,
            title="Song",
        )
        from integrations.state.outbound import enqueue_rating_change

        self.assertEqual(enqueue_rating_change(self.user, track, 8), [])
        self.assertFalse(binding.deliveries.exists())
        self.assertFalse(Music.objects.exists())

    def test_disconnect_forgets_the_login_and_stops_sending(self):
        """Nothing is left that could write later."""
        self.enable(enabled="on")
        self.client.post(reverse("rating_disconnect", args=["mangaupdates"]))
        self.assertFalse(RatingAccount.objects.exists())
        self.assertFalse(rating_pull.can_push(SyncBinding.objects.get(user=self.user)))

    def test_signing_in_and_out_is_on_connection_never_on_sync(self):
        """Every service signs in on Connection; Sync only holds sync choices."""

        def actions(slug, tab):
            response = self.client.get(
                reverse("provider_detail", args=[slug]), {"tab": tab}
            )
            return [
                form["action"]
                for form in response.context["provider_forms"].values()
                if form.get("tab") == tab
            ]

        RatingAccount.objects.all().delete()
        for slug, service in SERVICES.items():
            login = reverse("rating_login", args=[slug])
            leave = reverse("rating_disconnect", args=[slug])
            with self.subTest(slug=slug):
                self.assertEqual(actions(slug, "sync"), [])
                self.assertEqual(login in actions(slug, "connection"), service.own_login)
                if not service.own_login:
                    continue
                account = RatingAccount.objects.create(
                    user=self.user, provider=slug, account_id="1", username="moviefan"
                )
                rating_logins.write_secret(
                    account, {"session_token": "s", "access_token": "s", "api_key": "s"}
                )
                self.assertIn(leave, actions(slug, "connection"))
                self.assertNotIn(leave, actions(slug, "sync"))

    def test_every_provider_page_opens(self):
        """Connection and Sync render before and after connecting."""
        for slug in SERVICES:
            for tab in ("connection", "sync", "activity"):
                with self.subTest(slug=slug, tab=tab):
                    response = self.client.get(
                        reverse("provider_detail", args=[slug]), {"tab": tab}
                    )
                    self.assertEqual(response.status_code, 200)
        self.assertFalse(rating_views.status(self.user, "trakt")["connected"])
