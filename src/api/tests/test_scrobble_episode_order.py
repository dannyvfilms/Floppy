"""Scrobbling a show whose owner selected another provider's episode order (#2760)."""

from unittest.mock import patch

from api.fork_views_playback import AmbiguousEpisode
from app import live_playback
from app.models import TV, Episode, Item, PlaybackProgress
from app.services.episode_ordering import apply_change, persist_order, preview_change

from .base import FloppyApiTestCase

TMDB_ID = "57706"
TVDB_ID = "76932"


def _row(native_id, season, episode):
    return {
        "provider_episode_id": native_id,
        "season_number": season,
        "episode_number": episode,
        "title": f"Episode {native_id}",
        "image": "",
    }


# The two providers number these differently on purpose, so a positional match
# would land on the wrong episode: TMDB S1E2 is TVDB S1E3.
TVDB_ROWS = [_row("9001", 1, 1), _row("9002", 1, 2), _row("9003", 1, 3)]
TMDB_ROWS = [_row("501", 1, 1), _row("503", 1, 2)]
TMDB_TO_TVDB = {(1, 1): ("501", "9001"), (1, 2): ("503", "9003")}


class _OrderedShow:
    """Track a TMDB show with a selected order and fake both providers."""

    order_provider = "tvdb"
    order_series = TVDB_ID
    order_rows = TVDB_ROWS

    def setUp(self):
        """Track the show and select the order the way the web UI does."""
        super().setUp()
        # An order's metadata comes from its stored catalogue, so use the real
        # lookup rather than the shared fake.
        self._metadata_patcher.stop()
        self.show = Item.objects.create(
            media_type="tv",
            source="tmdb",
            media_id=TMDB_ID,
            title="Ranma ½",
            provider_external_ids={"tvdb_id": TVDB_ID},
        )
        self.tv = TV.objects.create(
            user=self.user1, item=self.show, status="In progress"
        )
        self.order = persist_order(
            self.show,
            self.order_provider,
            self.order_series,
            "default",
            "Aired",
            {"episodes": self.order_rows},
        )
        preview = preview_change(self.tv, self.order)
        apply_change(self.tv, self.order, token=preview["token"], resolutions=[])
        # The shared API fixtures already hold other shows and plays.
        self.other_shows = TV.objects.filter(user=self.user1).count() - 1
        self.other_plays = set(
            Episode.objects.values_list("pk", flat=True),
        )

        def fetch_order(provider, _series, _key, **_kwargs):
            return {"episodes": TVDB_ROWS if provider == "tvdb" else TMDB_ROWS}

        def find(external_id, source):
            tmdb_ids = {tvdb: tmdb for tmdb, tvdb in TMDB_TO_TVDB.values()}
            episodes = []
            if source == "tvdb_id" and external_id in tmdb_ids:
                episodes = [{"id": int(tmdb_ids[external_id]), "show_id": 57706}]
            return {"tv_results": [], "tv_episode_results": episodes}

        for target, replacement in (
            ("app.providers.episode_orders.fetch_order", fetch_order),
            ("app.providers.tmdb.find", find),
            (
                "app.providers.tmdb.verified_episode_tvdb_id",
                lambda _series, season, episode: TMDB_TO_TVDB.get((season, episode)),
            ),
            ("app.providers.tmdb.verified_tvdb_series_id", lambda _series: TVDB_ID),
        ):
            patcher = patch(target, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def scrobble(self, action, ids, source, episode, **extra):
        """Send one scrobble event for season 1."""
        data = {
            "action": action,
            "media_type": "episode",
            "ids": ids,
            "season_number": 1,
            "episode_number": episode,
            "position_seconds": 600,
            "duration_seconds": 1400,
            **extra,
        }
        if source:
            data["coordinate_source"] = source
        return self.call_api(
            "post", "api_scrobble", payload=data, headers=self.auth_headers
        )

    def plays(self):
        """Return the recorded plays as (order, season, episode, provider ID)."""
        return list(
            Episode.objects.filter(related_season__user=self.user1)
            .exclude(pk__in=self.other_plays)
            .values_list(
                "item__episode_order_id",
                "item__season_number",
                "item__episode_number",
                "item__provider_episode_id",
            )
        )

    def assert_one_play_in_order(self, episode, native_id):
        """Check one play on the order's episode, with no second show row."""
        self.assertEqual(self.plays(), [(self.order.pk, 1, episode, native_id)])
        self.assertEqual(
            TV.objects.filter(user=self.user1).count(), self.other_shows + 1
        )
        play = Episode.objects.exclude(pk__in=self.other_plays).get()
        self.assertEqual(play.related_season.related_tv_id, self.tv.pk)

    def preference(self):
        """Ask which provider's numbering a client should send."""
        return self.call_api(
            "get",
            "api_provider_preference",
            params={"tmdb": TMDB_ID},
            headers=self.auth_headers,
        ).json()


class OrderedShowScrobbleTests(_OrderedShow, FloppyApiTestCase):
    """A TMDB show kept in TVDB's aired order."""

    def test_tmdb_numbers_are_followed_to_the_same_episode(self):
        """TMDB S1E2 is recorded on the order's S1E3, not its S1E2."""
        for action in ("start", "stop"):
            response = self.scrobble(
                action, {"tmdb": TMDB_ID}, "tmdb", 2, completed=action == "stop"
            )
            self.assertEqual(response.status_code, 200, response.content)

        self.assert_one_play_in_order(3, "9003")

    def test_tvdb_numbers_are_read_in_the_order(self):
        """TVDB IDs and numbering work too."""
        response = self.scrobble(
            "stop", {"tvdb": TVDB_ID}, "tvdb", 2, completed=True
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assert_one_play_in_order(2, "9002")

    def test_both_ids_without_a_source_need_the_numberings_to_agree(self):
        """Without a stated source, disagreeing numbers are not guessed."""
        ids = {"tmdb": TMDB_ID, "tvdb": TVDB_ID}
        response = self.scrobble("stop", ids, None, 1, completed=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.assert_one_play_in_order(1, "9001")

        response = self.scrobble("stop", ids, None, 2, completed=True)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(len(self.plays()), 1)

    def test_unprovable_episode_writes_nothing(self):
        """An episode TMDB does not tie to TVDB is refused."""
        response = self.scrobble("stop", {"tmdb": TMDB_ID}, "tmdb", 3, completed=True)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], AmbiguousEpisode.default_detail["code"])
        self.assertEqual(self.plays(), [])

    def test_start_shows_the_episode_as_now_playing(self):
        """The Now Playing card names the order's episode."""
        response = self.scrobble("start", {"tmdb": TMDB_ID}, "tmdb", 2)

        self.assertEqual(response.status_code, 200, response.content)
        state = live_playback.get_user_playback_state(self.user1.id)
        self.assertEqual(
            (state["media_id"], state["season_number"], state["episode_number"]),
            (self.order.media_id, 1, 3),
        )

    def test_pause_then_unwatch_uses_the_same_episode(self):
        """A resume point and an unwatch both act on the order's episode."""
        self.scrobble("pause", {"tmdb": TMDB_ID}, "tmdb", 2)
        progress = PlaybackProgress.objects.get(user=self.user1)
        self.assertEqual(progress.item.provider_episode_id, "9003")

        self.scrobble("stop", {"tmdb": TMDB_ID}, "tmdb", 2, completed=True)
        response = self.scrobble("unwatch", {"tmdb": TMDB_ID}, "tmdb", 2)

        self.assertEqual(response.json()["retracted"], True)
        self.assertEqual(self.plays(), [])

    def test_playback_progress_endpoint_uses_the_order(self):
        """The resume-position API resolves the same way as scrobbling."""
        response = self.call_api(
            "put",
            "api_playback_progress",
            payload={
                "media_type": "episode",
                "ids": {"tmdb": TMDB_ID},
                "coordinate_source": "tmdb",
                "season_number": 1,
                "episode_number": 2,
                "position_seconds": 600,
                "duration_seconds": 1400,
            },
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, 200, response.content)
        progress = PlaybackProgress.objects.get(user=self.user1)
        self.assertEqual(progress.item.provider_episode_id, "9003")

    def test_provider_preference_follows_the_order(self):
        """Clients are told TVDB, although the show's home is TMDB."""
        self.assertEqual(self.preference(), {"preferred_provider": "tvdb"})


class TmdbOrderScrobbleTests(_OrderedShow, FloppyApiTestCase):
    """A TMDB episode group whose numbering differs from TMDB's aired order."""

    order_provider = "tmdb"
    order_series = TMDB_ID
    order_rows = [_row("503", 2, 7)]

    def test_provider_preference_follows_the_order(self):
        """Clients are told TMDB for a TMDB group order."""
        self.assertEqual(self.preference(), {"preferred_provider": "tmdb"})

    def test_aired_numbers_from_either_provider_reach_the_group_episode(self):
        """TMDB S1E2 and TVDB S1E3 are both the group's S2E7."""
        for ids, source, episode in (
            ({"tmdb": TMDB_ID}, "tmdb", 2),
            ({"tvdb": TVDB_ID}, "tvdb", 3),
        ):
            with self.subTest(source=source):
                response = self.scrobble("stop", ids, source, episode, completed=True)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(
                    self.plays()[0], (self.order.pk, 2, 7, "503")
                )
