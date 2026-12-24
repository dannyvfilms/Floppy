"""Moving one user's tracked show between TMDB and TVDB (#1242)."""

from unittest.mock import call, patch

import requests
from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.test import TestCase, override_settings
from django.urls import reverse
from psycopg.errors import LockNotAvailable

from app.models import TV, Episode, Item, MediaTypes, Season, Sources, Status
from app.models.credits import MetadataProviderPreference
from app.models.episode_evidence import EpisodeEvidence
from app.models.watch_state import WatchState, WatchStateChange, WatchStateSequence
from app.providers.services import ProviderAPIError
from app.services.episode_evidence import replace_provider_observations
from app.services.episode_matching import episode_imdb_ids, verified_episode_ids
from app.services.library_migration import (
    LibraryMigrationError,
    preview_tv_provider_switch,
    switch_tv_provider,
    tv_provider_switch_target,
)
from app.services.tv_switch_decision import SwitchDecision, _collect_episode_evidence
from integrations.models import PlexWatchlistSyncItem
from lists.models import CustomList, CustomListItem, ListActivity, ListActivityType


def _postgres_busy():
    """Return the error Django raises when a NOWAIT lock is taken."""
    error = OperationalError("busy")
    error.__cause__ = LockNotAvailable()
    return error


def _show_metadata(source, media_id, title):
    return {
        "media_id": media_id,
        "source": source,
        "media_type": MediaTypes.TV.value,
        "title": title,
        "original_title": title,
        "localized_title": title,
        "image": "https://example.com/show.jpg",
        "details": {},
        "related": {},
    }


def _season_payload(*episode_numbers):
    return {
        "season/1": {
            "season_number": 1,
            "title": "Season 1",
            "episodes": [
                {"episode_number": n, "title": f"Episode {n}"}
                for n in episode_numbers
            ],
        },
    }


class TvProviderSwitchTests(TestCase):
    """The move is per user, all-or-nothing, and works both ways."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="provider-switch",
            password="pw12345",
        )
        enabled = patch(
            "app.services.library_migration.metadata_resolution.provider_is_enabled",
            return_value=True,
        )
        enabled.start()
        self.addCleanup(enabled.stop)
        verified = patch("app.providers.tmdb.verified_tvdb_series_id", return_value="81189")
        verified.start()
        self.addCleanup(verified.stop)
        corroborated = patch("app.providers.tvdb.series_accepts_tmdb_id", return_value=True)
        corroborated.start()
        self.addCleanup(corroborated.stop)

    def _tracked_show(self, source, media_id, external_ids, *, episodes=(1, 2)):
        show = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.TV.value,
            title="Show",
            provider_external_ids=external_ids,
        )
        tv = TV.objects.create(
            item=show,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=8,
            notes="keep me",
        )
        if episodes is None:
            return show, tv
        season_item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Season 1",
        )
        season = Season.objects.create(item=season_item, user=self.user, related_tv=tv)
        for number in episodes:
            episode_item = Item.objects.create(
                media_id=media_id,
                source=source,
                media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=number,
                title=f"Episode {number}",
            )
            Episode.objects.create(item=episode_item, related_season=season)
        return show, tv

    def _metadata_mock(self, target_source, target_id, episode_numbers):
        def side_effect(media_type, media_id, source, *args, **kwargs):
            metadata = _show_metadata(source, media_id, "Show (new)")
            if media_type == "tv_with_seasons":
                metadata.update(_season_payload(*episode_numbers))
            return metadata

        return patch(
            "app.services.library_migration.services.get_media_metadata",
            side_effect=side_effect,
        )

    def _catalog(
        self,
        provider,
        number,
        season_id,
        episodes,
        *,
        cross_season=None,
        revision="",
        edition="default",
        order_key="default",
    ):
        series = {"tmdb": "1396", "tvdb": "81189"}[provider]
        other = "tvdb" if provider == "tmdb" else "tmdb"
        rows = [
            {
                "entity_type": "season",
                "native_id": season_id,
                "cross_ids": {other: cross_season} if cross_season else {},
            }
        ]
        rows.extend(
            {
                "entity_type": "episode",
                "episode_number": n,
                "native_id": native,
                "cross_ids": {other: peer} if peer else {},
            }
            for n, native, peer in episodes
        )
        replace_provider_observations(
            provider,
            series,
            number,
            issuer=f"{provider}_season_listing",
            subject=f"season:{number}",
            observations=rows,
            order_key=order_key,
            edition=edition,
            revision=revision,
        )
        return {
            f"season/{number}": {
                "season_number": number,
                "provider_season_id": season_id,
                "episodes": [
                    {"episode_number": n, "id": native, "title": "Pilot"}
                    for n, native, _ in episodes
                ],
            }
        }

    def _tracked_pilot(self):
        show, tv = self._tracked_show(
            "tmdb", "1396", {"tvdb_id": "81189"}, episodes=(1,)
        )
        episode = Episode.ratings.get(related_season__related_tv=tv)
        Item.objects.filter(pk=episode.item_id).update(provider_episode_id="62085")
        Episode.ratings.filter(pk=episode.pk).update(score=8, notes="keep this play")
        return show, tv, episode

    def test_verified_episode_translates_both_directions_and_keeps_original_rows(self):
        show, tv, episode = self._tracked_pilot()
        season = episode.related_season
        old_episode, old_season = episode.item_id, season.item_id
        state = WatchState.objects.get(user=self.user, item_id=old_episode)
        initial = (
            state.revision,
            state.state_digest,
            state.origin_kind,
            state.play_count,
        )
        generation = WatchStateSequence.objects.get(user=self.user).sync_generation
        history = list(
            WatchStateChange.objects.filter(user=self.user).values_list("pk", "item_id")
        )
        source = self._catalog(
            "tmdb", 1, "3572", [(1, "62085", "349232")], cross_season="4567"
        )
        target = self._catalog("tvdb", 2, "4567", [(3, "349232", None)])

        def metadata(kind, series, provider, **kwargs):
            self.assertEqual(kind, "tv_with_seasons")
            self.assertEqual(
                kwargs["season_numbers"], [1] if provider == "tmdb" else [2]
            )
            return _show_metadata(provider, series, "Show") | (
                source if provider == "tmdb" else target
            )

        with patch(
            "app.services.library_migration.services.get_media_metadata",
            side_effect=metadata,
        ) as fetch:
            preview = preview_tv_provider_switch(self.user, show)
            self.assertEqual(preview.missing, [])
            target_show = switch_tv_provider(self.user, show, prepared=preview)
            fetch.assert_called_once()
            tv.refresh_from_db()
            episode.refresh_from_db()
            season.refresh_from_db()
            state.refresh_from_db()
            self.assertEqual(
                target_show.provider_external_ids,
                {"tmdb_id": "1396", "tvdb_id": "81189"},
            )
            self.assertEqual(
                verified_episode_ids([episode.item])[episode.item_id],
                {"tvdb": "349232", "tmdb": "62085"},
            )
            self.assertEqual(
                (
                    state.item_id,
                    state.revision,
                    state.state_digest,
                    state.origin_kind,
                    state.play_count,
                ),
                (episode.item_id, *initial),
            )
            self.assertNotEqual(
                WatchStateSequence.objects.get(user=self.user).sync_generation,
                generation,
            )
            self.assertEqual(
                list(
                    WatchStateChange.objects.filter(user=self.user).values_list(
                        "pk", "item_id"
                    )
                ),
                history,
            )
            self.assertEqual(
                (tv.item_id, season.item.season_number, episode.item.episode_number),
                (target_show.pk, 2, 3),
            )
            self.assertEqual(
                (
                    episode.item.provider_episode_id,
                    episode.provider_switch_origin_id,
                    season.provider_switch_origin_id,
                    tv.provider_switch_origin_id,
                ),
                ("349232", old_episode, old_season, show.pk),
            )
            self.assertEqual(
                (
                    episode.related_season_id,
                    season.related_tv_id,
                    season.user_id,
                    episode.score,
                    episode.notes,
                ),
                (season.pk, tv.pk, self.user.pk, 8, "keep this play"),
            )
            self.assertEqual(
                Item.objects.get(pk=old_episode).provider_episode_id, "62085"
            )
            with patch(
                "app.services.library_migration.metadata_resolution.resolve_provider_media_id",
                return_value="1396",
            ):
                self.assertEqual(switch_tv_provider(self.user, target_show).pk, show.pk)
        episode.refresh_from_db()
        season.refresh_from_db()
        self.assertEqual(
            (episode.item_id, season.item_id, episode.provider_switch_origin_id),
            (old_episode, old_season, old_episode),
        )

    def test_preview_collects_missing_evidence_once(self):
        self._preview_collects_missing_evidence()

    def test_preview_collects_episode_details_when_both_listings_exist(self):
        self._preview_collects_missing_evidence(with_listings=True)

    @patch("app.services.tv_switch_decision.tmdb.episode")
    @patch("app.services.tv_switch_decision.tmdb.find")
    @patch("app.services.tv_switch_decision.tmdb.tv_with_seasons")
    @patch("app.services.tv_switch_decision.tmdb.tv")
    @patch("app.services.tv_switch_decision.tvdb.episode")
    @patch("app.services.tv_switch_decision.tvdb.tv_with_seasons")
    def test_tvdb_evidence_probes_shifted_episode_after_missing_coordinate(
        self, tvdb_list, tvdb_episode, tmdb_show, tmdb_list, find, tmdb_episode,
    ):
        decision = SwitchDecision(
            1, "tvdb", "81189", "tmdb", "1396", self.user.pk,
            evidence_seasons=(1,), evidence_episodes=((1, 1), (1, 2)),
        )
        tvdb_list.return_value = {"season/1": {"season_ids": {"tvdb": "4567"}}}
        tvdb_episode.side_effect = [
            {"episode_ids": {"tvdb": "349232"}},
            {"episode_ids": {"tvdb": "349233", "tmdb": "62086"}},
        ]
        tmdb_show.return_value = {"related": {"seasons": [{"season_number": 2}]}}
        tmdb_list.return_value = {
            "season/2": {"episodes": [{"provider_episode_id": "62086", "episode_number": 5}]},
        }
        find.return_value = {"tv_episode_results": []}
        missing = requests.Response()
        missing.status_code = 404
        tmdb_episode.side_effect = [
            ProviderAPIError("tmdb", requests.HTTPError(response=missing)),
            {"episode_ids": {"tmdb": "62086", "tvdb": "349233"}},
        ]

        self.assertEqual(_collect_episode_evidence(decision), tmdb_list.return_value)
        self.assertEqual(tmdb_episode.call_args_list, [
            call("1396", 1, 1, refresh_evidence=True),
            call("1396", 2, 5, refresh_evidence=True),
        ])

    def _preview_collects_missing_evidence(self, *, with_listings=False):
        show, _, episode = self._tracked_pilot()

        target_metadata = {}
        if with_listings:
            self._catalog("tmdb", 1, "3572", [(1, "62085", None)], cross_season="4567")
            target = self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
            target_metadata.update(_show_metadata("tvdb", "81189", "Show") | target)

        def collect(decision):
            self.assertEqual(decision.evidence_episodes, ((1, 1),))
            if with_listings:
                replace_provider_observations(
                    "tmdb", show.media_id, 1, issuer="tmdb_episode_details",
                    subject="episode:1", order_key="default", edition="default",
                    observations=[{
                        "entity_type": "episode", "native_id": "62085",
                        "episode_number": 1, "cross_ids": {"tvdb": "349232"},
                    }],
                )
                return target_metadata
            self._catalog(
                "tmdb", 1, "3572", [(1, "62085", "349232")], cross_season="4567",
            )
            target = self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
            target_metadata.update(_show_metadata("tvdb", "81189", "Show") | target)
            return target_metadata

        with (
            patch(
                "app.services.tv_switch_decision._collect_episode_evidence",
                side_effect=collect,
            ) as collector,
            patch(
                "app.services.library_migration.services.get_media_metadata",
                return_value=target_metadata,
            ),
        ):
            preview = preview_tv_provider_switch(self.user, show)
            self.assertFalse(preview.missing)
            self.assertEqual(Episode.ratings.get(pk=episode.pk).item_id, episode.item_id)
            next_preview = preview_tv_provider_switch(self.user, show)
            self.assertEqual(next_preview.decision.revision, preview.decision.revision)
        collector.assert_called_once()

    def test_complete_bijection_needed_without_cross_season_id(self):
        show, _, _ = self._tracked_pilot()
        self._catalog(
            "tmdb", 1, "3572", [(1, "62085", "349232"), (2, "62086", "349233")]
        )
        self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        self.assertTrue(preview_tv_provider_switch(self.user, show).missing)
        target = self._catalog(
            "tvdb", 1, "4567", [(1, "349232", None), (2, "349233", None)]
        )
        with patch(
            "app.services.library_migration.services.get_media_metadata",
            return_value=_show_metadata("tvdb", "81189", "Show") | target,
        ):
            self.assertEqual(preview_tv_provider_switch(self.user, show).missing, [])

    def test_withdrawal_or_conflicting_destination_holds_signed_preview(self):
        show, _, episode = self._tracked_pilot()
        self._catalog("tmdb", 1, "3572", [(1, "62085", "349232")], cross_season="4567")
        target = self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        payload = _show_metadata("tvdb", "81189", "Show") | target
        with patch(
            "app.services.library_migration.services.get_media_metadata",
            return_value=payload,
        ):
            self.client.force_login(self.user)
            url = reverse("switch_tv_provider", args=[show.pk])
            preview = preview_tv_provider_switch(self.user, show)
            self.assertFalse(preview.missing)
            revision = self.client.get(url).context["tv_provider_switch_props"][
                "model"
            ]["switchRevision"]
            self._catalog("tvdb", 1, "4567", [(1, "349232", None), (2, "349232", None)])
            with self.assertRaisesMessage(LibraryMigrationError, "changed"):
                switch_tv_provider(self.user, show, prepared=preview)
            self.assertEqual(
                self.client.post(url, {"switch_revision": revision}).status_code, 200
            )
            self.assertTrue(preview_tv_provider_switch(self.user, show).missing)
        self.assertEqual(Episode.ratings.get(pk=episode.pk).item_id, episode.item_id)

    def test_catalog_payload_disagreement_and_unknown_order_hold(self):
        show, _, _ = self._tracked_pilot()
        self._catalog("tmdb", 1, "3572", [(1, "62085", "349232")], cross_season="4567")
        target = self._catalog(
            "tvdb", 1, "4567", [(1, "349232", None)], order_key="dvd"
        )
        with patch(
            "app.services.library_migration.services.get_media_metadata"
        ) as fetch:
            self.assertTrue(preview_tv_provider_switch(self.user, show).missing)
            fetch.assert_not_called()
        self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        target["season/1"]["episodes"][0]["id"] = "777"
        with patch(
            "app.services.library_migration.services.get_media_metadata",
            return_value=_show_metadata("tvdb", "81189", "Show") | target,
        ):
            self.assertTrue(preview_tv_provider_switch(self.user, show).missing)

    def test_withdrawn_listing_overrides_old_detail_but_an_outage_retains_observations(
        self,
    ):
        show, _, episode = self._tracked_pilot()
        old = Item.objects.get(pk=episode.item_id)
        self._catalog("tmdb", 1, "3572", [(1, "62085", None)], cross_season="4567")
        self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        replace_provider_observations(
            "tmdb",
            "1396",
            1,
            issuer="tmdb_episode_details",
            subject="episode:1",
            order_key="default",
            edition="default",
            observations=[
                {
                    "native_id": "62085",
                    "episode_number": 1,
                    "cross_ids": {"tvdb": "349232", "imdb": "tt0959621"},
                }
            ],
        )
        with patch(
            "app.services.library_migration.services.get_media_metadata",
            side_effect=requests.ConnectionError,
        ):
            self.assertTrue(preview_tv_provider_switch(self.user, show).missing)
        with self.assertNumQueries(2):
            self.assertEqual(episode_imdb_ids([old])[old.pk], ("tt0959621", False))
        self.assertEqual(
            verified_episode_ids([old])[old.pk],
            {"tmdb": "62085", "tvdb": "349232", "imdb": "tt0959621"},
        )
        old.provider_episode_id = ""
        self.assertEqual(verified_episode_ids([old])[old.pk], {})
        self.assertEqual(episode_imdb_ids([old])[old.pk], (None, False))
        old.provider_episode_id = "62085"
        self._catalog("tmdb", 1, "3572", [], cross_season="4567")
        self.assertEqual(verified_episode_ids([old])[old.pk], {})
        self.assertEqual(episode_imdb_ids([old])[old.pk], (None, True))

    def test_changed_play_between_preview_and_write_keeps_current_values(self):
        show, tv, episode = self._tracked_pilot()
        self._catalog("tmdb", 1, "3572", [(1, "62085", "349232")], cross_season="4567")
        target = self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        with patch(
            "app.services.library_migration.services.get_media_metadata",
            return_value=_show_metadata("tvdb", "81189", "Show") | target,
        ):
            before = preview_tv_provider_switch(self.user, show)
        self.assertEqual(before.missing, [])
        Episode.ratings.filter(pk=episode.pk).update(score=7)
        with self.assertRaisesMessage(LibraryMigrationError, "changed"):
            switch_tv_provider(self.user, show, prepared=before)
        tv.refresh_from_db()
        self.assertEqual(tv.item_id, show.pk)
        self.assertEqual(Episode.ratings.get(pk=episode.pk).score, 7)

    def test_one_episode_read_does_not_load_all_season_observations(self):
        _, _, episode = self._tracked_pilot()
        old = Item.objects.get(pk=episode.item_id)
        rows = [
            (1, "62085", "349232"),
            *((n, str(70000 + n), None) for n in range(2, 302)),
        ]
        self._catalog("tmdb", 1, "3572", rows, cross_season="4567")
        self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        with patch.object(
            EpisodeEvidence, "from_db", wraps=EpisodeEvidence.from_db
        ) as load:
            self.assertEqual(
                verified_episode_ids([old])[old.pk], {"tmdb": "62085", "tvdb": "349232"}
            )
            self.assertLessEqual(load.call_count, 4)
        old.provider_episode_id = "777"
        self.assertEqual(verified_episode_ids([old])[old.pk], {})
        self.assertEqual(episode_imdb_ids([old])[old.pk], (None, True))

    def test_reverse_only_claim_cannot_override_a_different_native_competitor(self):
        show, _, episode = self._tracked_pilot()
        old = Item.objects.get(pk=episode.item_id)
        self._catalog(
            "tmdb",
            1,
            "3572",
            [(1, "62085", None), (2, "62086", "349232")],
            cross_season="4567",
        )
        self._catalog("tvdb", 1, "4567", [(1, "349232", "62085")])
        self.assertEqual(verified_episode_ids([old])[old.pk], {"tmdb": "62085"})
        self.assertTrue(preview_tv_provider_switch(self.user, show).missing)

    def test_new_valid_manifest_revision_requires_new_signed_confirmation(self):
        show, tv, _ = self._tracked_pilot()
        self._catalog("tmdb", 1, "3572", [(1, "62085", "349232")], cross_season="4567")
        target = self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        url = reverse("switch_tv_provider", args=[show.pk])
        self.client.force_login(self.user)
        with patch(
            "app.services.library_migration.services.get_media_metadata",
            return_value=_show_metadata("tvdb", "81189", "Show") | target,
        ):
            revision = self.client.get(url).context["tv_provider_switch_props"][
                "model"
            ]["switchRevision"]
            self._catalog("tvdb", 1, "4567", [(1, "349232", None)], revision="updated")
            changed = self.client.post(url, {"switch_revision": revision})
            self.assertEqual(changed.status_code, 200)
            fresh = changed.context["tv_provider_switch_props"]["model"][
                "switchRevision"
            ]
            self.assertNotEqual(fresh, revision)
            tv.refresh_from_db()
            self.assertEqual(tv.item_id, show.pk)
            self.assertEqual(
                self.client.post(url, {"switch_revision": fresh}).status_code, 302
            )

    def _assert_child_list_holds(self, *, tracked_by_other):
        show, tv = self._tracked_show("tmdb", "1396", {"tvdb_id": "81189"}, episodes=())
        child = Item.objects.create(
            source="tmdb",
            media_id="1396",
            media_type="episode",
            season_number=1,
            episode_number=1,
            provider_episode_id="62085",
        )
        if tracked_by_other:
            other = get_user_model().objects.create_user(username="child-tracker")
            other_tv = TV.objects.create(
                user=other, item=show, status=Status.IN_PROGRESS.value
            )
            other_season = Season.objects.create(
                user=other,
                item=Season.objects.get(related_tv=tv).item,
                related_tv=other_tv,
            )
            Episode.objects.create(item=child, related_season=other_season)
        custom_list = CustomList.objects.create(owner=self.user, name="Saved episodes")
        saved = CustomListItem.objects.create(item=child, custom_list=custom_list)
        self._catalog("tmdb", 1, "3572", [(1, "62085", "349232")], cross_season="4567")
        dest = self._catalog("tvdb", 1, "4567", [(1, "349232", None)])
        with patch(
            "app.services.library_migration.services.get_media_metadata",
            return_value=_show_metadata("tvdb", "81189", "Show") | dest,
        ):
            request = preview_tv_provider_switch(self.user, show)
            self.assertIn("no tracking parent", " ".join(request.missing))
            with self.assertRaisesMessage(LibraryMigrationError, "no tracking parent"):
                switch_tv_provider(self.user, show, prepared=request)
        saved.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual((saved.item_id, tv.item_id), (child.pk, show.pk))

    def test_saved_unwatched_child_needs_a_qualified_transfer(self):
        self._assert_child_list_holds(tracked_by_other=False)

    def test_second_viewers_episode_cannot_move_first_viewers_saved_item(self):
        self._assert_child_list_holds(tracked_by_other=True)

    def test_target_is_the_other_provider(self):
        tmdb_show, _ = self._tracked_show(
            Sources.TMDB.value, "1396", {"tvdb_id": "81189"}
        )
        self.assertEqual(
            tv_provider_switch_target(self.user, tmdb_show),
            Sources.TVDB.value,
        )

    def test_not_offered_for_a_show_the_user_does_not_track(self):
        other = get_user_model().objects.create_user(username="other", password="pw")
        show, _ = self._tracked_show(Sources.TMDB.value, "1396", {"tvdb_id": "81189"})
        self.assertIsNone(tv_provider_switch_target(other, show))

    def test_tmdb_to_tvdb_preserves_tracker_and_origin(self):
        show, tv = self._tracked_show(
            "tmdb", "1396", {"tvdb_id": "81189"}, episodes=None
        )
        with self._metadata_mock("tvdb", "81189", ()):
            target = switch_tv_provider(self.user, show)

        self.assertEqual((target.source, target.media_id), ("tvdb", "81189"))
        tv.refresh_from_db()
        self.assertEqual(
            (tv.item_id, tv.provider_switch_origin_id), (target.pk, show.pk)
        )
        self.assertEqual((tv.score, tv.notes), (8, "keep me"))
        self.assertTrue(
            Item.objects.filter(pk=show.pk, source="tmdb", media_id="1396").exists()
        )

    def test_grouped_anime_at_the_same_provider_address_stays_separate(self):
        show, tv = self._tracked_show("tmdb", "1396", {}, episodes=None)
        anime = Item.objects.create(
            source="tvdb",
            media_id="81189",
            media_type="tv",
            library_media_type="anime",
            title="Other owner's anime",
        )
        other = get_user_model().objects.create_user(username="anime-viewer")
        other_tv = TV.objects.create(
            user=other, item=anime, status=Status.PLANNING.value
        )
        with self._metadata_mock("tvdb", "81189", ()):
            destination = switch_tv_provider(self.user, show)
        tv.refresh_from_db()
        other_tv.refresh_from_db()
        anime.refresh_from_db()
        self.assertEqual(
            (tv.item_id, tv.item.library_media_type), (destination.pk, "tv")
        )
        self.assertEqual(
            (other_tv.item_id, anime.library_media_type, anime.title),
            (anime.pk, "anime", "Other owner's anime"),
        )

    def test_reverse_switch_preserves_the_first_origin(self):
        show, tv = self._tracked_show(
            "tvdb", "81189", {"tmdb_id": "1396"}, episodes=None
        )
        with self._metadata_mock("tmdb", "1396", ()):
            tmdb_item = switch_tv_provider(self.user, show)
        self.assertEqual((tmdb_item.source, tmdb_item.media_id), ("tmdb", "1396"))
        tv.refresh_from_db()
        self.assertEqual(
            (tv.item_id, tv.provider_switch_origin_id), (tmdb_item.pk, show.pk)
        )

        with self._metadata_mock("tvdb", "81189", ()):
            target = switch_tv_provider(self.user, tmdb_item)
        tv.refresh_from_db()
        self.assertEqual(target.pk, show.pk)
        self.assertEqual((tv.item_id, tv.provider_switch_origin_id), (show.pk, show.pk))

    def test_move_reloads_the_calendar_of_the_target_show(self):
        show, _tv = self._tracked_show(
            "tvdb", "81189", {"tmdb_id": "1396"}, episodes=None
        )
        with (
            self._metadata_mock("tmdb", "1396", ()),
            patch("events.tasks.reload_calendar.apply_async") as reload_calendar,
            self.captureOnCommitCallbacks(execute=True),
        ):
            target = switch_tv_provider(self.user, show)
        reload_calendar.assert_called_once_with(
            kwargs={"item_ids": [target.pk]}, countdown=3
        )

    def test_episode_numbers_alone_cannot_authorize_a_move(self):
        show, tv = self._tracked_show("tmdb", "1396", {"tvdb_id": "81189"})
        before = list(Episode.ratings.values_list("pk", "item_id", "related_season_id"))
        with self._metadata_mock("tvdb", "81189", (1, 2)):
            preview = preview_tv_provider_switch(self.user, show)
            self.assertIsNone(preview.plan)
            with self.assertRaisesMessage(LibraryMigrationError, preview.missing[0]):
                switch_tv_provider(self.user, show, prepared=preview)
        tv.refresh_from_db()
        self.assertEqual(tv.item_id, show.pk)
        self.assertEqual(
            list(Episode.ratings.values_list("pk", "item_id", "related_season_id")),
            before,
        )

    def test_missing_destination_season_is_preserved(self):
        show, tv = self._tracked_show("tmdb", "1396", {"tvdb_id": "81189"}, episodes=())
        season = Season.all_objects.get(related_tv=tv)
        with self._metadata_mock("tvdb", "81189", ()):
            preview = preview_tv_provider_switch(self.user, show)
            self.assertIsNone(preview.plan)
            with self.assertRaisesMessage(LibraryMigrationError, preview.missing[0]):
                switch_tv_provider(self.user, show, prepared=preview)
        self.assertTrue(
            Season.all_objects.filter(
                pk=season.pk, item_id=season.item_id, related_tv=tv
            ).exists()
        )

    def test_other_users_keep_the_original_show(self):
        other = get_user_model().objects.create_user(username="other")
        show, _ = self._tracked_show(
            "tmdb", "1396", {"tvdb_id": "81189"}, episodes=None
        )
        other_tv = TV.objects.create(
            item=show, user=other, status=Status.PLANNING.value
        )
        with self._metadata_mock("tvdb", "81189", ()):
            preview = preview_tv_provider_switch(self.user, show)
            with self.assertRaises(LibraryMigrationError):
                switch_tv_provider(other, show, prepared=preview)
            switch_tv_provider(self.user, show, prepared=preview)
        other_tv.refresh_from_db()
        self.assertEqual(
            (other_tv.item_id, other_tv.provider_switch_origin_id), (show.pk, None)
        )

    def test_no_known_match_is_reported(self):
        show, _ = self._tracked_show("tmdb", "1396", {}, episodes=None)
        with patch("app.providers.tmdb.verified_tvdb_series_id", return_value=None):
            preview = preview_tv_provider_switch(self.user, show)
            self.assertIsNone(preview.plan)
            with self.assertRaisesMessage(LibraryMigrationError, preview.missing[0]):
                switch_tv_provider(self.user, show, prepared=preview)

    def test_malformed_target_response_is_a_hold(self):
        source, tracker = self._tracked_show("tmdb", "1396", {}, episodes=None)
        with patch("app.providers.services.get_media_metadata", return_value=["invalid series"]):
            preview = preview_tv_provider_switch(self.user, source)
            self.assertIsNone(preview.plan)
            with self.assertRaisesMessage(LibraryMigrationError, preview.missing[0]):
                switch_tv_provider(self.user, source, prepared=preview)
        tracker.refresh_from_db()
        self.assertEqual(tracker.item_id, source.pk)

    def test_preferences_follow_only_the_viewer_and_list_history_keeps_its_source(self):
        source, _ = self._tracked_show("tmdb", "1396", {}, episodes=None)
        other = get_user_model().objects.create_user(username="second-viewer")
        pref = MetadataProviderPreference.objects.create(
            user=self.user, item=source, language="de"
        )
        other_pref = MetadataProviderPreference.objects.create(
            user=other, item=source, language="es"
        )
        custom_list = CustomList.objects.create(owner=self.user, name="TV")
        event = ListActivity.objects.create(
            user=self.user,
            item=source,
            custom_list=custom_list,
            activity_type=ListActivityType.ITEM_ADDED,
        )
        with self._metadata_mock("tvdb", "81189", ()):
            target = switch_tv_provider(self.user, source)
        pref.refresh_from_db()
        other_pref.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(
            (pref.user_id, pref.item_id, pref.language), (self.user.pk, target.pk, "de")
        )
        self.assertEqual(
            (other_pref.user_id, other_pref.item_id, other_pref.language),
            (other.pk, source.pk, "es"),
        )
        self.assertEqual((event.user_id, event.item_id), (self.user.pk, source.pk))

    def test_source_bound_watchlist_entry_blocks_move(self):
        source, tv = self._tracked_show("tmdb", "1396", {}, episodes=None)
        synced = PlexWatchlistSyncItem.objects.create(
            user=self.user, item=source, source_server_id="media-room"
        )
        with self._metadata_mock("tvdb", "81189", ()):
            preview = preview_tv_provider_switch(self.user, source)
            self.assertIsNone(preview.plan)
            with self.assertRaisesMessage(LibraryMigrationError, preview.missing[0]):
                switch_tv_provider(self.user, source, prepared=preview)
        synced.refresh_from_db()
        tv.refresh_from_db()
        self.assertEqual((tv.item_id, synced.item_id, synced.source_server_id), (source.pk, source.pk, "media-room"))

    def test_view_previews_then_applies(self):
        show, tv = self._tracked_show(
            "tmdb", "1396", {"tvdb_id": "81189"}, episodes=None
        )
        self.client.force_login(self.user)
        url = reverse("switch_tv_provider", args=[show.pk])
        with self._metadata_mock("tvdb", "81189", ()) as fetch:
            preview = self.client.get(url)
            self.assertContains(preview, "Move to TheTVDB")
            tv.refresh_from_db()
            self.assertEqual(tv.item_id, show.pk)
            fetch.reset_mock()
            response = self.client.post(
                url,
                {
                    "switch_revision": preview.context["tv_provider_switch_props"][
                        "model"
                    ]["switchRevision"],
                },
            )
        self.assertEqual(response.status_code, 302)
        fetch.assert_called_once()
        tv.refresh_from_db()
        self.assertEqual(tv.item.source, "tvdb")
        self.assertEqual(
            response.url, reverse("floppy_identity_detail", args=["show", tv.item.floppy_identity.pk])
        )

    def test_view_requires_confirmation_of_the_destination_shown(self):
        show, tv = self._tracked_show("tmdb", "1396", {}, episodes=None)
        self.client.force_login(self.user)
        url = reverse("switch_tv_provider", args=[show.pk])
        with (
            self._metadata_mock("tvdb", "81189", ()),
            patch(
                "app.providers.tmdb.verified_tvdb_series_id", return_value="81189"
            ) as series,
        ):
            first = self.client.get(url).context["tv_provider_switch_props"]["model"][
                "switchRevision"
            ]
            series.return_value = "90001"
            for stale in ("", first):
                response = self.client.post(url, {"switch_revision": stale})
                self.assertEqual(response.status_code, 200)
                tv.refresh_from_db()
                self.assertEqual(tv.item_id, show.pk)
            updated = response.context["tv_provider_switch_props"]["model"][
                "switchRevision"
            ]
            self.assertNotEqual(first, updated)
            self.assertEqual(
                self.client.post(url, {"switch_revision": updated}).status_code, 302
            )
        tv.refresh_from_db()
        self.assertEqual(tv.item.media_id, "90001")

    def test_view_lists_why_the_move_is_held(self):
        show, _ = self._tracked_show("tmdb", "1396", {"tvdb_id": "81189"})
        self.client.force_login(self.user)
        with self._metadata_mock("tvdb", "81189", (1,)):
            response = self.client.get(reverse("switch_tv_provider", args=[show.pk]))
        self.assertContains(response, response.context["switch"].missing[0])
        self.assertContains(response, "disabled")

    def test_busy_postgres_switch_returns_the_confirmation(self):
        show, tv = self._tracked_show("tmdb", "1396", {}, episodes=None)
        self.client.force_login(self.user)
        url = reverse("switch_tv_provider", args=[show.pk])
        with self._metadata_mock("tvdb", "81189", ()):
            preview = self.client.get(url).context["tv_provider_switch_props"]
            with (
                patch(
                    "app.services.library_migration.lock_switch_inventory",
                    side_effect=_postgres_busy(),
                ),
                patch("app.db_retry.time.sleep"),
            ):
                response = self.client.post(
                    url, {"switch_revision": preview["model"]["switchRevision"]}
                )
        self.assertContains(response, "The database is busy")
        tv.refresh_from_db()
        self.assertEqual(tv.item_id, show.pk)

    def test_switch_waits_out_a_short_postgres_lock(self):
        show, tv = self._tracked_show("tmdb", "1396", {}, episodes=None)
        self.client.force_login(self.user)
        url = reverse("switch_tv_provider", args=[show.pk])
        with self._metadata_mock("tvdb", "81189", ()):
            preview = self.client.get(url).context["tv_provider_switch_props"]
            with (
                patch(
                    "app.services.library_migration.lock_switch_inventory",
                    side_effect=[_postgres_busy(), _postgres_busy(), None],
                ) as lock,
                patch("app.db_retry.time.sleep"),
            ):
                response = self.client.post(
                    url, {"switch_revision": preview["model"]["switchRevision"]}
                )
        self.assertEqual((response.status_code, lock.call_count), (302, 3))
        tv.refresh_from_db()
        self.assertEqual((tv.item.source, tv.item.media_id), ("tvdb", "81189"))


@override_settings(TVDB_API_KEY="test-tvdb-key")
class TvProviderReviewTests(TestCase):
    """Switching the TV default leaves existing shows visible and movable."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="provider-prompt",
            password="pw12345",
        )
        self.client.force_login(self.user)

    def _track(self, source, media_id="1396"):
        item = Item.objects.create(
            media_id=media_id,
            source=source,
            media_type=MediaTypes.TV.value,
            title=f"Show {media_id}",
        )
        TV.objects.create(item=item, user=self.user, status=Status.IN_PROGRESS.value)
        return item

    def _switch_default(self, source):
        return self.client.post(
            reverse("set_media_type_provider", args=[MediaTypes.TV.value]),
            {
                "source": source,
                "next": reverse("provider_detail", args=["tmdb"]) + "?tab=metadata",
            },
            follow=True,
        )

    def test_existing_shows_stay_visible_with_an_explicit_move_action(self):
        self._track(Sources.TMDB.value)

        response = self._switch_default(Sources.TVDB.value)

        tv_source = next(
            source for source in response.context["provider_page"]["metadata"]["sources"]
            if source["key"] == "tv"
        )
        self.assertEqual(tv_source["existingCount"], 1)
        self.assertEqual(tv_source["current"], Sources.TVDB.value)
        self.assertEqual(tv_source["moveAction"], reverse("convert_tv_library"))
        self.assertContains(response, reverse("convert_tv_library"))
        # The preference change alone never touches the existing item or
        # turns on an automatic migration.
        item = Item.objects.get(source=Sources.TMDB.value, media_id="1396")
        self.assertEqual(item.source, Sources.TMDB.value)
        self.user.refresh_from_db()
        self.assertTrue(self.user.tv_auto_move_to_default_provider)

        # The review surface is persistent, not a one-time modal.
        again = self.client.get(
            reverse("provider_detail", args=["tmdb"]) + "?tab=metadata",
        )
        tv_source = next(
            source for source in again.context["provider_page"]["metadata"]["sources"]
            if source["key"] == "tv"
        )
        self.assertEqual(tv_source["existingCount"], 1)
        self.assertEqual(tv_source["moveAction"], reverse("convert_tv_library"))

    def test_no_move_notice_when_nothing_is_on_the_other_provider(self):
        self._track(Sources.TVDB.value, "81189")

        response = self._switch_default(Sources.TVDB.value)

        tv_source = next(
            source for source in response.context["provider_page"]["metadata"]["sources"]
            if source["key"] == "tv"
        )
        self.assertEqual(tv_source["existingCount"], 0)
        self.assertEqual(tv_source["moveAction"], "")
        self.assertNotContains(response, reverse("convert_tv_library"))

    def test_move_endpoint_queues_the_task(self):
        with patch(
            "app.tasks_tv_provider_migration.move_user_tv_library_task.delay",
        ) as mock_delay:
            response = self.client.post(reverse("convert_tv_library"))

        self.assertEqual(response.status_code, 302)
        mock_delay.assert_called_once_with(self.user.id)

    def test_nightly_provider_move_is_not_scheduled(self):
        from django.conf import settings

        self.assertNotIn(
            "migrate_tv_shows_to_preferred_provider",
            settings.CELERY_BEAT_SCHEDULE,
        )

    def test_task_moves_what_it_can_and_names_what_it_leaves(self):
        from app.tasks_tv_provider_migration import move_user_tv_library_task

        self.user.tv_metadata_source_default = Sources.TVDB.value
        self.user.save(update_fields=["tv_metadata_source_default"])
        movable = self._track(Sources.TMDB.value, "1")
        blocked = self._track(Sources.TMDB.value, "2")
        self._track(Sources.TVDB.value, "3")  # already on the default provider

        def fake_switch(user, item):
            if item.pk == blocked.pk:
                raise LibraryMigrationError("missing episodes")
            return item

        with patch(
            "app.services.library_migration.switch_tv_provider",
            side_effect=fake_switch,
        ) as mock_switch:
            result = move_user_tv_library_task(self.user.id)

        self.assertEqual(result, {"moved": 1, "skipped": 1, "unresolved": [blocked.title]})
        self.assertEqual(
            {call.args[1].pk for call in mock_switch.call_args_list},
            {movable.pk, blocked.pk},
        )

    def test_task_waits_out_a_short_postgres_lock(self):
        from app.tasks_tv_provider_migration import move_user_tv_library_task

        self.user.tv_metadata_source_default = Sources.TVDB.value
        self.user.save(update_fields=["tv_metadata_source_default"])
        item = self._track(Sources.TMDB.value, "1")
        with (
            patch(
                "app.services.library_migration.switch_tv_provider",
                side_effect=[_postgres_busy(), item],
            ),
            patch("app.db_retry.time.sleep"),
        ):
            result = move_user_tv_library_task(self.user.id)
        self.assertEqual(result, {"moved": 1, "skipped": 0, "unresolved": []})
