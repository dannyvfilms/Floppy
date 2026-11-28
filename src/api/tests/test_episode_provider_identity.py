"""Exercise playback and sync with mismatched default catalog orders."""

import json
from contextvars import Context
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext

from api import fork_views_playback as playback
from api.fork_views_playback import item_reference, item_reference_maps
from app import live_playback, reconcile_state
from app.models import TV, Episode, Item, PlaybackProgress, Season
from app.services.episode_evidence import replace_provider_observations
from app.tasks_watch_state import REPAIR_KEY, REPAIR_VERSION
from integrations.models import IntegrationEventReceipt

from .base import FloppyApiTestCase


class EpisodeProviderIdentityTests(FloppyApiTestCase):
    """The second provider lists one verified episode under a different season."""

    def setUp(self):
        super().setUp()
        self.show = Item.objects.create(
            media_type="tv",
            source="tmdb",
            media_id="91001",
            title="Catalog series",
            provider_external_ids={
                "tmdb_id": "91001",
                "tvdb_id": "82002",
                "imdb_id": "tt3333",
            },
        )
        self.target = self.episode(1, 8, "71008")
        self.other = self.episode(2, 3, "72003")
        self.listing(
            "tmdb", "91001", 1, [(8, "71008", {"imdb": "tt1111", "tvdb": "82003"})]
        )
        self.listing("tmdb", "91001", 2, [(3, "72003", {"imdb": "tt2222"})])
        self.listing("tvdb", "82002", 2, [(3, "82003", {})])
        self.enterContext(
            patch(
                "app.providers.tmdb.find", return_value={"tv_results": [{"id": 91001}]}
            )
        )
        self.enterContext(
            patch("app.providers.tmdb.verified_tvdb_series_id", return_value="82002")
        )
        self.enterContext(
            patch("app.providers.tvdb.series_accepts_tmdb_id", return_value=True)
        )
        self.source = {
            "media_type": "episode",
            "ids": {"tvdb": "82002"},
            "season_number": 2,
            "episode_number": 3,
        }

    def episode(self, season, number, native_id):
        # Real server reports can repeat the same show ID on every episode row.
        return Item.objects.create(
            media_type="episode",
            source="tmdb",
            media_id="91001",
            title=f"Episode {number}",
            season_number=season,
            episode_number=number,
            provider_episode_id=native_id,
            provider_external_ids={"imdb_id": "tt3333"},
        )

    def listing(self, provider, series, season, rows, *, valid=True):
        return replace_provider_observations(
            provider,
            series,
            season,
            issuer=f"{provider}_season_listing",
            subject=f"season:{season}",
            observations=[
                {"episode_number": n, "native_id": eid, "cross_ids": ids}
                for n, eid, ids in rows
            ],
            order_key="default",
            edition="default",
            valid=valid,
        )

    def progress(self, method="put", **changes):
        return self.call_api(
            method,
            "api_playback_progress",
            payload={**self.source, **changes},
            headers=self.auth_headers,
        )

    def test_foreign_write_and_clear_translate_before_touching_resume(self):
        other = PlaybackProgress.objects.create(
            user=self.user1, item=self.other, position_seconds=12
        )
        response = self.progress(position_seconds=75)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            response.data["ids"], {"tmdb": "91001", "tvdb": "82002", "imdb": "tt3333"}
        )
        self.assertEqual(
            response.data["episode_ids"],
            {"tmdb": "71008", "tvdb": "82003", "imdb": "tt1111"},
        )
        self.assertEqual(
            (response.data["season_number"], response.data["episode_number"]), (1, 8)
        )
        self.assertEqual(
            PlaybackProgress.objects.get(
                user=self.user1, item=self.target
            ).position_seconds,
            75,
        )
        self.assertEqual(self.progress("delete").status_code, 204)
        self.assertFalse(
            PlaybackProgress.objects.filter(item=self.target, user=self.user1).exists()
        )
        other.refresh_from_db()
        self.assertEqual(other.position_seconds, 12)

    def test_mixed_parent_ids_require_an_order_when_the_numbers_disagree(self):
        ids = {"tmdb": "91001", "tvdb": "82002"}
        self.assertEqual(self.progress(ids=ids, position_seconds=3).status_code, 409)
        for provider, expected in (("tmdb", self.other), ("tvdb", self.target)):
            response = self.progress(
                ids=ids, coordinate_source=provider, position_seconds=60
            )
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(
                response.data["episode_ids"]["tmdb"], expected.provider_episode_id
            )

    def test_unproved_order_holds_put_clear_and_scrobble_without_recording_receipt(
        self,
    ):
        self.listing("tvdb", "82002", 2, [(3, "82003", {}), (4, "82003", {})])
        original = PlaybackProgress.objects.create(
            user=self.user1, item=self.other, position_seconds=8
        )
        before = (
            Item.objects.count(),
            Episode.ratings.count(),
            IntegrationEventReceipt.objects.count(),
        )
        for method, name, more in (
            ("put", "api_playback_progress", {"position_seconds": 123}),
            ("put", "api_playback_progress", {"position_seconds": None}),
            ("delete", "api_playback_progress", {}),
            ("post", "api_scrobble", {"action": "stop", "completed": True, "score": 8}),
            ("post", "api_scrobble", {"action": "unwatch"}),
            (
                "post",
                "api_scrobble",
                {"action": "stop", "position_seconds": 123, "completed": True},
            ),
        ):
            with self.subTest(method=method, more=more):
                result = self.call_api(
                    method,
                    name,
                    payload={**self.source, **more, "client_event_id": "ambiguous"},
                    headers=self.auth_headers,
                )
                self.assertEqual(result.status_code, 409, result.data)
                self.assertEqual(result.data["code"], "ambiguous_episode")
        original.refresh_from_db()
        self.assertEqual(original.position_seconds, 8)
        self.assertFalse(
            PlaybackProgress.objects.filter(user=self.user1, item=self.target).exists()
        )
        self.assertEqual(
            (
                Item.objects.count(),
                Episode.ratings.count(),
                IntegrationEventReceipt.objects.count(),
            ),
            before,
        )

    def test_different_provider_parent_and_local_id_conflict_hold_the_resume(self):
        with patch("app.providers.tmdb.verified_tvdb_series_id", return_value="82004"):
            self.assertEqual(self.progress(position_seconds=30).status_code, 409)
        self.target.provider_episode_id = "999"
        self.target.save(update_fields=["provider_episode_id"])
        self.assertEqual(self.progress(position_seconds=30).status_code, 409)

    def scrobble(self, **changes):
        return self.call_api(
            "post",
            "api_scrobble",
            payload={**self.source, **changes},
            headers=self.auth_headers,
        )

    def test_imdb_only_legacy_stop_needs_agreement_between_enabled_catalogs(self):
        self.enterContext(patch("app.providers.tvdb.enabled", return_value=True))
        body = {"action": "stop", "completed": True, "ids": {"imdb": "tt3333"}}
        refused = self.scrobble(**body)
        self.assertEqual(refused.status_code, 409, refused.data)
        self.assertFalse(
            Episode.objects.filter(item__in=[self.target, self.other]).exists()
        )
        self.listing("tvdb", "82002", 2, [(3, "82004", {"tmdb": "72003"})])
        accepted = self.scrobble(**body)
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.assertEqual(
            list(
                Episode.objects.filter(
                    related_season__user=self.user1, item__in=[self.target, self.other]
                ).values_list("item_id", flat=True)
            ),
            [self.other.pk],
        )

    def test_catalog_withdrawal_between_resolution_and_save_rejects_event(self):
        resolve = playback.resume_episode_address

        def withdrawn(*args):
            decision = resolve(*args)
            self.listing("tvdb", "82002", 2, [], valid=False)
            return decision

        with patch.object(playback, "resume_episode_address", side_effect=withdrawn):
            result = self.progress(position_seconds=120, client_event_id="withdrew")
        self.assertEqual(result.status_code, 409, result.data)
        self.assertFalse(
            PlaybackProgress.objects.filter(user=self.user1, item=self.target).exists()
        )
        self.assertFalse(
            IntegrationEventReceipt.objects.filter(client_event_id="withdrew").exists()
        )

    def test_catalog_withdrawal_during_write_rolls_back_resume(self):
        upsert = playback.upsert_playback_progress

        def withdrawn(*args, **kwargs):
            Context().run(self.listing, "tvdb", "82002", 2, [], valid=False)
            return upsert(*args, **kwargs)

        with patch.object(playback, "upsert_playback_progress", side_effect=withdrawn):
            result = self.progress(position_seconds=120)
        self.assertEqual(result.status_code, 409, result.data)
        self.assertFalse(
            PlaybackProgress.objects.filter(user=self.user1, item=self.target).exists()
        )

    def test_legacy_blank_target_holds_but_fresh_episode_binds_under_lock(self):
        self.target.provider_episode_id = ""
        self.target.save(update_fields=["provider_episode_id"])
        self.assertEqual(self.progress(position_seconds=7).status_code, 409)
        self.target.delete()
        result = self.progress(position_seconds=7)
        self.assertEqual(result.status_code, 200, result.data)
        fresh = PlaybackProgress.objects.get(
            user=self.user1, item__media_id="91001"
        ).item
        self.assertEqual(fresh.provider_episode_id, "71008")

    def test_completed_only_score_and_unwatch_use_the_verified_episode(self):
        tv = TV.objects.create(item=self.show, user=self.user1, status="In progress")
        season_item = Item.objects.create(
            source="tmdb",
            media_type="season",
            media_id="91001",
            season_number=1,
            title="Catalog season",
        )
        season = Season.objects.create(
            item=season_item, related_tv=tv, user=self.user1, status="In progress"
        )
        other = PlaybackProgress.objects.create(
            user=self.user1, item=self.other, position_seconds=44
        )
        for _ in range(2):
            result = self.scrobble(action="stop", completed=True, manual=True, score=8)
            self.assertEqual(result.status_code, 200, result.data)
        watches = Episode.objects.filter(related_season=season)
        self.assertEqual(
            list(watches.values_list("item_id", "score")), [(self.target.pk, 8)]
        )
        self.assertEqual(self.scrobble(action="unwatch").status_code, 200)
        self.assertFalse(watches.exists())
        other.refresh_from_db()
        self.assertEqual(other.position_seconds, 44)

    def test_tmdb_coordinates_follow_a_viewers_verified_tvdb_home(self):
        show = Item.objects.create(
            source="tvdb",
            media_type="tv",
            media_id="82002",
            title="Official TVDB series",
            provider_external_ids={"tmdb_id": "91001"},
        )
        TV.objects.create(
            user=self.user1,
            item=show,
            provider_switch_origin=self.show,
            status="Planning",
        )
        local = Item.objects.create(
            source="tvdb",
            media_type="episode",
            media_id="82002",
            season_number=2,
            episode_number=3,
            provider_episode_id="82003",
            title="Local episode",
        )
        result = self.progress(
            ids={"tmdb": "91001"},
            season_number=1,
            episode_number=8,
            position_seconds=42,
        )
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(
            (
                result.data["source"],
                result.data["season_number"],
                result.data["episode_number"],
            ),
            ("tvdb", 2, 3),
        )
        self.assertEqual(result.data["ids"], {"tmdb": "91001", "tvdb": "82002"})
        self.assertEqual(result.data["episode_ids"]["tmdb"], "71008")
        self.assertEqual(
            PlaybackProgress.objects.get(user=self.user1, item=local).position_seconds,
            42,
        )
        self.assertFalse(
            PlaybackProgress.objects.filter(user=self.user1, item=self.target).exists()
        )

    def test_direct_native_episode_id_keeps_its_parent_and_episode(self):
        found = {
            "tv_episode_results": [
                {"show_id": 91001, "id": 71008, "season_number": 1, "episode_number": 8}
            ]
        }
        with patch("app.providers.tmdb.find", return_value=found):
            result = self.scrobble(
                action="stop",
                ids={"imdb": "tt1111"},
                season_number=1,
                episode_number=8,
                position_seconds=98,
                completed=False,
            )
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(
            PlaybackProgress.objects.get(
                user=self.user1, item=self.target
            ).position_seconds,
            98,
        )
        self.assertFalse(
            PlaybackProgress.objects.filter(user=self.user1, item=self.other).exists()
        )

    def test_live_start_uses_the_translated_episode_in_get_and_webhook(self):
        self.user1.playback_webhook_url = "https://example.com/playback"
        self.user1.save(update_fields=["playback_webhook_url"])
        self.addCleanup(live_playback.clear_user_playback_state, self.user1.pk)
        with patch("requests.post") as post:
            started = self.scrobble(
                action="start",
                title="Verified episode",
                position_seconds=3,
                duration_seconds=100,
            )
        self.assertEqual(started.status_code, 200)
        read = self.client.get(
            "/api/v1/playback/now-playing/", **self.auth_headers
        ).data
        self.assertTrue(read["active"], read)
        self.assertEqual(read["episode_ids"]["tmdb"], self.target.provider_episode_id)
        self.assertEqual(read["ids"]["tmdb"], self.show.media_id)
        sent = json.loads(post.call_args.kwargs["data"])
        self.assertEqual(sent["episode_ids"], read["episode_ids"])
        self.assertEqual(sent["ids"], read["ids"])

    def test_catalog_correction_resets_strict_state_without_fabricating_activity(self):
        for user in (self.user1, self.user2):
            key = f"{REPAIR_KEY}_user_{user.pk}"
            reconcile_state.get_state(key, REPAIR_VERSION)
            reconcile_state.mark_complete(key, REPAIR_VERSION)
        PlaybackProgress.objects.create(
            user=self.user1, item=self.target, position_seconds=80
        )
        path = "/api/v1/sync/progress-changes/"
        snapshot = "/api/v1/sync/snapshot/"
        k = self.auth_headers
        old = self.client.post("/api/v1/sync/bootstrap/", **k).data
        other = self.client.post("/api/v1/sync/bootstrap/", **self.auth_headers2).data
        cursor = self.client.get(path, **k).data["next_cursor"]

        def progress_row(context):
            reply = self.client.get(
                snapshot, {"context": context, "resource": "progress"}, **k
            )
            self.assertEqual(reply.status_code, 200, reply.data)
            return next(
                row
                for row in reply.data["results"]
                if row["media_id"] == self.show.media_id
            )

        self.assertEqual(progress_row(old["context"])["episode_ids"]["tvdb"], "82003")
        self.listing("tvdb", "82002", 2, [(3, "82003", {})])
        self.assertEqual(progress_row(old["context"])["episode_ids"]["tvdb"], "82003")
        self.listing("tvdb", "82002", 2, [], valid=False)

        for name, resource in (
            ("changes", "watched"),
            ("progress-changes", "progress"),
        ):
            response = self.client.get(
                f"/api/v1/sync/{name}/",
                {
                    "context": old["context"],
                    "contract": 2,
                    "cursor": old["cursors"][resource],
                },
                **k,
            )
            self.assertEqual(response.status_code, 409, response.data)
            self.assertEqual(response.data["code"], "sync_reset_required")
        refreshed = self.client.post("/api/v1/sync/bootstrap/", **k)
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        self.assertNotIn("tvdb", progress_row(refreshed.data["context"])["episode_ids"])
        unrelated = self.client.get(
            snapshot,
            {"context": other["context"], "resource": "progress"},
            **self.auth_headers2,
        )
        self.assertEqual(unrelated.status_code, 200, unrelated.data)
        legacy = self.client.get(path, {"cursor": cursor}, **k)
        self.assertEqual(legacy.status_code, 200, legacy.data)
        self.assertEqual(legacy.data["results"], [])
        self.assertEqual(
            PlaybackProgress.objects.get(
                user=self.user1, item=self.target
            ).position_seconds,
            80,
        )

    def test_ids_in_legacy_and_strict_feeds_keep_episode_and_parent_separate(self):
        reconcile_state.get_state(f"{REPAIR_KEY}_user_{self.user1.pk}", REPAIR_VERSION)
        reconcile_state.mark_complete(
            f"{REPAIR_KEY}_user_{self.user1.pk}", REPAIR_VERSION
        )
        bootstrap = self.client.post(
            "/api/v1/sync/bootstrap/", **self.auth_headers
        ).data
        for item in (self.target, self.other):
            PlaybackProgress.objects.create(
                user=self.user1, item=item, position_seconds=8
            )
        feed = "/api/v1/sync/progress-changes/"
        params = {
            "contract": 2,
            "context": bootstrap["context"],
            "cursor": bootstrap["cursors"]["progress"],
        }
        snapshot = self.client.post("/api/v1/sync/bootstrap/", **self.auth_headers).data
        for url, query in (
            ("/api/v1/playback/progress/", {}),
            (feed, {}),
            (feed, params),
            (
                "/api/v1/sync/snapshot/",
                {"context": snapshot["context"], "contract": 2, "resource": "progress"},
            ),
        ):
            with self.subTest(url=url, contract=query.get("contract")):
                reply = self.client.get(url, query, **self.auth_headers)
                self.assertEqual(reply.status_code, 200, reply.data)
                results = [
                    row for row in reply.data["results"] if row["media_id"] == "91001"
                ]
                self.assertEqual(len(results), 2)
                self.assertEqual({row["ids"]["imdb"] for row in results}, {"tt3333"})
                self.assertEqual(
                    {row["episode_ids"]["imdb"] for row in results},
                    {"tt1111", "tt2222"},
                )
        with CaptureQueriesContext(connection) as one:
            maps = item_reference_maps([self.target])
            item_reference(self.target, maps)
        with CaptureQueriesContext(connection) as several:
            maps = item_reference_maps([self.target, self.other])
            for item in (self.target, self.other):
                item_reference(item, maps)
        self.assertEqual(len(several), len(one))
