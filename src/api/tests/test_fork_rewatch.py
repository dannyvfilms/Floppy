# Tests for the TV/season rewatch API (#2291).
"""GET/POST /media/tv/{source}/{id}[/{season}]/rewatch/ over the shared actions."""

from datetime import UTC, datetime
from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from django.utils import timezone
from rest_framework.test import APIClient

from app.models import (
    TV,
    Episode,
    Item,
    MediaTypes,
    RewatchCancellation,
    Season,
    Sources,
    Status,
)
from integrations.models import IntegrationToken

from .base import FloppyApiTestCase

METADATA_PATH = "app.providers.services.get_media_metadata"
EPISODES_PER_SEASON = 3


class MediaRewatchTests(FloppyApiTestCase):
    """A completed two-season show, three episodes each, fully watched once."""

    def setUp(self):
        """Seed the show and install the offline catalogue."""
        super().setUp()
        patcher = patch(METADATA_PATH, side_effect=self._catalogue)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.tv_item = Item.objects.create(
            media_id="2291", source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value, title="Rewatch Show",
        )
        self.tv = TV.objects.create(
            item=self.tv_item, user=self.user1, status=Status.PLANNING.value,
        )
        self.seasons = {}
        self.episode_items = {}
        plays = []
        for season_number in (1, 2):
            season_item = Item.objects.create(
                media_id="2291", source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value, title="Rewatch Show",
                season_number=season_number,
            )
            self.seasons[season_number] = Season.objects.create(
                item=season_item, user=self.user1, related_tv=self.tv,
                status=Status.PLANNING.value,
            )
            for episode_number in range(1, EPISODES_PER_SEASON + 1):
                item = Item.objects.create(
                    media_id="2291", source=Sources.TMDB.value,
                    media_type=MediaTypes.EPISODE.value, title="Rewatch Show",
                    season_number=season_number, episode_number=episode_number,
                )
                self.episode_items[season_number, episode_number] = item
                plays.append(Episode(
                    item=item, related_season=self.seasons[season_number],
                    end_date=datetime(2023, 6, episode_number, tzinfo=UTC),
                ))
        Episode.objects.bulk_create(plays)
        # Complete without the save-time fan-out that would recreate items.
        Season.objects.filter(related_tv=self.tv).update(status=Status.COMPLETED.value)
        TV.objects.filter(pk=self.tv.pk).update(status=Status.COMPLETED.value)
        self.tv.refresh_from_db()
        for season in self.seasons.values():
            season.refresh_from_db()
        self.base = "/api/v1/media/tv/tmdb/2291"
        self.show_path = f"{self.base}/rewatch/"
        self.season_paths = {
            number: f"{self.base}/{number}/rewatch/" for number in (1, 2)
        }
        self.client.force_login(self.user1)

    def _catalogue(self, media_type, media_id, source, season_numbers=None, **kwargs):
        """Serve the two-season catalogue the breakdown and counters read."""
        episodes = [
            {
                "episode_number": number, "name": f"Episode {number}",
                "air_date": "2020-01-01", "runtime": 30,
            }
            for number in range(1, EPISODES_PER_SEASON + 1)
        ]
        if media_type == "tv":
            return {"related": {"seasons": [{"season_number": n} for n in (1, 2)]}}
        if media_type == "tv_with_seasons":
            return {
                f"season/{number}": {
                    "season_title": f"Season {number}", "episodes": episodes,
                    "max_progress": EPISODES_PER_SEASON,
                }
                for number in (season_numbers or [1, 2])
            }
        return {
            "episodes": episodes, "max_progress": EPISODES_PER_SEASON,
            "season_title": "Season",
        }

    def _replay(self, season, episodes, *, at=None):
        """Bulk-create repeat plays, as an import would land them."""
        at = at or datetime(2026, 8, 5, 20, 0, tzinfo=UTC)
        Episode.objects.bulk_create([
            Episode(
                item=self.episode_items[season, episode],
                related_season=self.seasons[season], end_date=at,
            )
            for episode in episodes
        ])

    def _get(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, HTTP.OK, path)
        return response.json()

    def _post(self, path, payload):
        return self.client.post(path, payload, format="json")

    def test_get_inactive_states_keep_lifetime_separate(self):
        """No run: active is false, rewatch is null, lifetime still reads 100%."""
        show = self._get(self.show_path)
        self.assertEqual(show["scope"], "show")
        self.assertNotIn("season_number", show["media"])
        self.assertFalse(show["active"])
        self.assertIsNone(show["kind"])
        self.assertIsNone(show["started_at"])
        self.assertIsNone(show["run_key"])
        self.assertEqual(show["season_numbers"], [])
        self.assertIsNone(show["rewatch"])
        self.assertEqual(show["lifetime"], {"watched": 6, "total": 6, "percent": 100})
        self.assertFalse(show["catalogue_unavailable"])

        season = self._get(self.season_paths[1])
        self.assertEqual(season["scope"], "season")
        self.assertEqual(season["media"]["season_number"], 1)
        self.assertFalse(season["active"])
        self.assertEqual(season["lifetime"], {"watched": 3, "total": 3, "percent": 100})

        # GET never mutates.
        self.assertFalse(RewatchCancellation.objects.exists())
        self.assertFalse(
            Season.objects.filter(rewatch_started_at__isnull=False).exists()
        )

    def test_untracked_other_user_and_non_tv_addresses(self):
        """Only the owner's tracked TV/season addresses answer."""
        self.assertEqual(
            self.client.get("/api/v1/media/tv/tmdb/9999/rewatch/").status_code,
            HTTP.NOT_FOUND,
        )
        self.client.force_login(self.user2)
        self.assertEqual(self.client.get(self.show_path).status_code, HTTP.NOT_FOUND)
        self.client.force_login(self.user1)
        self.assertEqual(
            self.client.get("/api/v1/media/movie/tmdb/2291/rewatch/").status_code,
            HTTP.BAD_REQUEST,
        )
        response = self._post(
            "/api/v1/media/movie/tmdb/2291/rewatch/", {"action": "start"},
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)

    def test_start_season_defaults_to_now(self):
        """A bare start opens an explicit pass at zero pass progress."""
        response = self._post(self.season_paths[1], {"action": "start"})
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        body = response.json()
        self.assertTrue(body["active"])
        self.assertEqual(body["kind"], "explicit")
        self.assertIsNotNone(body["started_at"])
        self.assertEqual(body["season_numbers"], [1])
        self.assertEqual(body["rewatch"], {"watched": 0, "total": 3, "percent": 0})
        self.assertEqual(body["lifetime"], {"watched": 3, "total": 3, "percent": 100})
        self.assertFalse(body["already_active"])
        self.assertEqual(body["skipped_season_numbers"], [])

        self.seasons[1].refresh_from_db()
        self.assertIsNotNone(self.seasons[1].rewatch_started_at)
        self.assertEqual(self.seasons[1].status, Status.IN_PROGRESS.value)

    def test_start_show_accepts_a_backdated_date(self):
        """The date-only form lands on that local day, on every season."""
        response = self._post(
            self.show_path,
            {"action": "start", "rewatch_started_at": "2026-08-01"},
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        body = response.json()
        started = datetime.fromisoformat(body["started_at"])
        self.assertEqual(timezone.localtime(started).date().isoformat(), "2026-08-01")
        self.assertEqual(body["rewatch"], {"watched": 0, "total": 6, "percent": 0})
        for season in self.seasons.values():
            season.refresh_from_db()
            self.assertIsNotNone(season.rewatch_started_at)

    def test_start_accepts_a_timestamp_form(self):
        """An ISO timestamp keeps its time of day."""
        response = self._post(
            self.season_paths[2],
            {"action": "start", "rewatch_started_at": "2026-08-01T12:00:00Z"},
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        started = datetime.fromisoformat(response.json()["started_at"])
        self.assertEqual((started.hour, started.minute), (12, 0))

    def test_invalid_and_future_start_dates_are_rejected(self):
        """Garbage and future dates change nothing."""
        for value in ("last tuesday", "2099-01-01"):
            response = self._post(
                self.season_paths[1],
                {"action": "start", "rewatch_started_at": value},
            )
            self.assertEqual(response.status_code, HTTP.BAD_REQUEST, value)
            self.assertEqual(response.json()["code"], "invalid_rewatch_start")
        self.seasons[1].refresh_from_db()
        self.assertIsNone(self.seasons[1].rewatch_started_at)

    def test_start_retry_keeps_the_original_cutoff(self):
        """Repeating a start is a no-op success, even with another date."""
        first = self._post(
            self.season_paths[1],
            {"action": "start", "rewatch_started_at": "2026-08-01"},
        )
        self.assertEqual(first.status_code, HTTP.OK)
        self.seasons[1].refresh_from_db()
        cutoff = self.seasons[1].rewatch_started_at

        retry = self._post(
            self.season_paths[1],
            {"action": "start", "rewatch_started_at": "2026-08-02"},
        )
        self.assertEqual(retry.status_code, HTTP.OK)
        self.assertTrue(retry.json()["already_active"])
        self.seasons[1].refresh_from_db()
        self.assertEqual(self.seasons[1].rewatch_started_at, cutoff)

    def test_show_start_retry_keeps_every_open_cutoff(self):
        """Repeating a show start is a no-op across its seasons."""
        self._post(
            self.show_path,
            {"action": "start", "rewatch_started_at": "2026-08-01"},
        )
        cutoffs = {}
        for number, season in self.seasons.items():
            season.refresh_from_db()
            cutoffs[number] = season.rewatch_started_at

        retry = self._post(
            self.show_path,
            {"action": "start", "rewatch_started_at": "2026-08-05"},
        )
        self.assertEqual(retry.status_code, HTTP.OK)
        self.assertTrue(retry.json()["already_active"])
        for number, season in self.seasons.items():
            season.refresh_from_db()
            self.assertEqual(season.rewatch_started_at, cutoffs[number])

    def test_stop_one_season_leaves_its_sibling_pass_open(self):
        """A season stop closes only that season's pass, not its sibling's."""
        self._post(self.show_path, {"action": "start"})
        self.seasons[1].refresh_from_db()
        self.seasons[2].refresh_from_db()
        cutoff = self.seasons[2].rewatch_started_at

        response = self._post(self.season_paths[1], {"action": "stop"})
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        self.seasons[1].refresh_from_db()
        self.seasons[2].refresh_from_db()
        self.assertIsNone(self.seasons[1].rewatch_started_at)
        self.assertEqual(self.seasons[1].status, Status.COMPLETED.value)
        self.assertEqual(self.seasons[2].rewatch_started_at, cutoff)
        self.assertEqual(self.seasons[2].status, Status.IN_PROGRESS.value)

        shown = self._get(self.show_path)
        self.assertTrue(shown["active"])
        self.assertEqual(shown["kind"], "explicit")
        self.assertEqual(shown["season_numbers"], [2])
        self.assertFalse(self._get(self.season_paths[1])["active"])

    def test_stop_one_season_leaves_a_sibling_inferred_run_untouched(self):
        """A season stop only suppresses a candidate that includes it."""
        self._post(self.season_paths[1], {"action": "start"})
        self._replay(2, (1, 2))

        response = self._post(self.season_paths[1], {"action": "stop"})
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        self.assertFalse(RewatchCancellation.objects.exists())

        shown = self._get(self.show_path)
        self.assertTrue(shown["active"])
        self.assertEqual(shown["kind"], "inferred")
        self.assertEqual(shown["season_numbers"], [2])

    def test_form_encoded_actions_are_accepted(self):
        """The action body works as form fields, like the web form's POST."""
        response = self.client.post(
            self.season_paths[1],
            {"action": "start", "rewatch_started_at": "2026-08-01"},
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        self.assertEqual(response.json()["kind"], "explicit")

    def test_fully_replayed_backdated_start_is_refused(self):
        """A date that leaves nothing to rewatch is a 400, not a closed pass."""
        self._replay(1, (1, 2, 3))
        response = self._post(
            self.season_paths[1],
            {"action": "start", "rewatch_started_at": "2026-08-01"},
        )
        self.assertEqual(response.status_code, HTTP.BAD_REQUEST)
        self.assertEqual(response.json()["code"], "rewatch_already_complete")
        self.seasons[1].refresh_from_db()
        self.assertIsNone(self.seasons[1].rewatch_started_at)

    def test_partial_show_start_reports_skipped_seasons(self):
        """A covered season is left alone and named in the response."""
        self._replay(1, (1, 2, 3))
        response = self._post(
            self.show_path,
            {"action": "start", "rewatch_started_at": "2026-08-01"},
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        body = response.json()
        self.assertEqual(body["skipped_season_numbers"], [1])
        self.assertEqual(body["kind"], "explicit")
        # The skipped season's replays fall inside the pass window, so the
        # run's recovered scope spans the show even though only season 2
        # carries an open pass flag (asserted below).
        self.assertEqual(body["season_numbers"], [1, 2])
        self.seasons[1].refresh_from_db()
        self.seasons[2].refresh_from_db()
        self.assertIsNone(self.seasons[1].rewatch_started_at)
        self.assertIsNotNone(self.seasons[2].rewatch_started_at)

    def test_stop_explicit_pass_keeps_every_play(self):
        """Stopping closes the pass and restores Completed; plays stay."""
        self._post(self.season_paths[1], {"action": "start"})
        play_count = Episode.objects.count()
        response = self._post(self.season_paths[1], {"action": "stop"})
        self.assertEqual(response.status_code, HTTP.OK)
        body = response.json()
        self.assertFalse(body["active"])
        self.assertIsNone(body["rewatch"])
        self.assertEqual(Episode.objects.count(), play_count)
        self.seasons[1].refresh_from_db()
        self.assertIsNone(self.seasons[1].rewatch_started_at)
        self.assertEqual(self.seasons[1].status, Status.COMPLETED.value)

    def test_stop_when_inactive_is_a_noop_success(self):
        """Stopping nothing answers 200 with the inactive state."""
        response = self._post(self.show_path, {"action": "stop"})
        self.assertEqual(response.status_code, HTTP.OK)
        self.assertFalse(response.json()["active"])

    def test_inferred_run_reads_and_cancels_by_run_key(self):
        """Repeat plays alone show as inferred; cancel suppresses, never deletes."""
        self._replay(2, (1, 2))
        shown = self._get(self.show_path)
        self.assertTrue(shown["active"])
        self.assertEqual(shown["kind"], "inferred")
        self.assertEqual(shown["season_numbers"], [2])
        self.assertEqual(shown["rewatch"], {"watched": 2, "total": 3, "percent": 67})
        self.assertEqual(shown["lifetime"]["percent"], 100)
        self.assertFalse(
            Season.objects.filter(rewatch_started_at__isnull=False).exists()
        )

        play_count = Episode.objects.count()
        response = self._post(
            self.season_paths[2],
            {"action": "cancel", "run_key": shown["run_key"]},
        )
        self.assertEqual(response.status_code, HTTP.OK, response.content)
        self.assertFalse(response.json()["active"])
        self.assertTrue(RewatchCancellation.objects.exists())
        self.assertEqual(Episode.objects.count(), play_count)
        self.assertFalse(self._get(self.show_path)["active"])

    def test_cancel_needs_a_run_key_and_rejects_stale_and_sibling_runs(self):
        """A stale key conflicts; a season cannot cancel its sibling's run."""
        self._replay(1, (1, 2))
        season_one_key = self._get(self.show_path)["run_key"]
        self._replay(
            2, (1, 2), at=datetime(2026, 9, 5, 20, 0, tzinfo=UTC),
        )
        current = self._get(self.show_path)
        self.assertEqual(current["season_numbers"], [2])

        stale = self._post(
            self.show_path, {"action": "cancel", "run_key": season_one_key},
        )
        self.assertEqual(stale.status_code, HTTP.CONFLICT)
        stale_body = stale.json()
        self.assertEqual(stale_body["code"], "rewatch_run_changed")
        self.assertTrue(stale_body["active"])
        self.assertEqual(stale_body["season_numbers"], [2])
        self.assertFalse(RewatchCancellation.objects.exists())

        sibling = self._post(
            self.season_paths[1],
            {"action": "cancel", "run_key": current["run_key"]},
        )
        self.assertEqual(sibling.status_code, HTTP.CONFLICT)
        self.assertFalse(RewatchCancellation.objects.exists())
        self.assertTrue(self._get(self.show_path)["active"])

        missing = self._post(self.show_path, {"action": "cancel"})
        self.assertEqual(missing.status_code, HTTP.BAD_REQUEST)
        self.assertEqual(missing.json()["code"], "rewatch_run_key_required")

    def test_plays_advance_the_pass_and_close_it(self):
        """Logging the pass's episodes moves progress and finishes the pass."""
        self._post(self.season_paths[1], {"action": "start"})
        now = timezone.now()
        for episode_number in (1, 2):
            Episode.objects.create(
                item=self.episode_items[1, episode_number],
                related_season=self.seasons[1], end_date=now,
            )
        shown = self._get(self.season_paths[1])
        self.assertEqual(shown["rewatch"], {"watched": 2, "total": 3, "percent": 67})

        Episode.objects.create(
            item=self.episode_items[1, 3],
            related_season=self.seasons[1], end_date=now,
        )
        self.seasons[1].refresh_from_db()
        self.assertIsNone(self.seasons[1].rewatch_started_at)
        self.assertEqual(self.seasons[1].status, Status.COMPLETED.value)
        # The explicit pass closed; the same plays read back as an inferred
        # show run (season 2 untouched), which is not an open pass.
        after = self._get(self.season_paths[1])
        self.assertEqual(after["kind"], "inferred")

    def test_progress_card_carries_the_same_state(self):
        """The additive progress-card field matches the rewatch read."""
        self._post(self.season_paths[1], {"action": "start"})
        card = self.client.get(f"{self.base}/1/progress-card/")
        self.assertEqual(card.status_code, HTTP.OK)
        state = card.json()["rewatch_state"]
        direct = self._get(self.season_paths[1])
        self.assertEqual(state["run_key"], direct["run_key"])
        self.assertEqual(state["kind"], "explicit")
        self.assertEqual(state["rewatch"], direct["rewatch"])

    def test_unknown_action_demo_and_read_only_token(self):
        """Validation, demo view-only and the write scope are enforced."""
        refused = self._post(self.show_path, {"action": "explode"})
        self.assertEqual(refused.status_code, HTTP.BAD_REQUEST)
        self.assertEqual(refused.json()["code"], "invalid_rewatch_action")

        _token, raw = IntegrationToken.generate(
            user=self.user1, name="rewatch read only", scopes=["watchlist:read"],
        )
        token_client = APIClient()
        headers = {"HTTP_X_API_KEY": raw}
        self.assertEqual(
            token_client.get(self.show_path, **headers).status_code, HTTP.OK,
        )
        self.assertEqual(
            token_client.post(
                self.show_path, {"action": "start"}, format="json", **headers,
            ).status_code,
            HTTP.FORBIDDEN,
        )

        self.user1.is_demo = True
        self.user1.save(update_fields=["is_demo"])
        demo = self._post(self.show_path, {"action": "start"})
        self.assertEqual(demo.status_code, HTTP.FORBIDDEN)
        self.assertFalse(
            Season.objects.filter(rewatch_started_at__isnull=False).exists()
        )
