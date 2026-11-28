"""Storage, freshness and portable trust boundaries for official episode evidence."""

import csv
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO, StringIO
from threading import Barrier, Event
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from app.metadata_utils import read_only_provider_counts
from app.models import (
    TV,
    EpisodeEvidenceManifest,
    EpisodeOrder,
    Item,
    PlaybackProgress,
    WatchState,
    WatchStateSequence,
)
from app.services.episode_evidence import (
    listed_episode_id,
    provider_manifests,
    provider_observations,
    record_server_observation,
    replace_provider_observations,
    restore_legacy_episode,
)
from integrations import exports
from integrations.imports.yamtrack import importer


def listing(rows, *, started_at=None, valid=True):
    return replace_provider_observations(
        "tmdb",
        "12",
        0,
        issuer="tmdb_season_listing",
        subject="season:0",
        observations=rows,
        order_key="default",
        edition="default",
        valid=valid,
        started_at=started_at,
    )


SEASON = {
    "entity_type": "season",
    "episode_number": None,
    "native_id": "21",
    "cross_ids": {"tvdb": "45"},
}
EPISODE = {
    "entity_type": "episode",
    "episode_number": 1,
    "native_id": "31",
    "cross_ids": {"imdb": "tt000031"},
}


class CatalogEvidenceTests(TestCase):
    def test_only_committed_new_valid_evidence_wakes_pending_playback(self):
        with (
            patch(
                "integrations.external_references.schedule_playback_retries"
            ) as retry,
            self.captureOnCommitCallbacks(execute=True),
        ):
            listing([EPISODE])
            listing([EPISODE])
            listing([], valid=False)
            with self.assertRaises(RuntimeError), transaction.atomic():
                listing([SEASON, EPISODE])
                raise RuntimeError("roll back")
            retry.assert_not_called()
        retry.assert_called_once_with(provider="tmdb", series_id="12")

    def test_progress_only_child_follows_parent_alias_lifecycle_and_exact_bucket(self):
        items = [
            Item.objects.create(
                source="tmdb",
                media_type="episode",
                media_id="12",
                season_number=0,
                episode_number=1,
                library_media_type=bucket,
            )
            for bucket in ("episode", "anime")
        ]
        sequences = []
        for item in items:
            owner = get_user_model().objects.create_user(username=f"resume-{item.pk}")
            seq = WatchStateSequence.objects.create(user=owner, api_feed_enabled=True)
            PlaybackProgress.objects.create(user=owner, item=item, position_seconds=80)
            seq.refresh_from_db()
            sequences.append(seq)
        tv, anime = sequences
        previous, stable = tv.sync_generation, anime.sync_generation
        show = Item.objects.create(
            source="tmdb",
            media_type="tv",
            media_id="12",
            title="Show",
            provider_external_ids={"tvdb_id": "400"},
        )
        tv.refresh_from_db()
        self.assertNotEqual(tv.sync_generation, previous)
        previous = tv.sync_generation
        show.provider_external_ids["trakt_id"] = "91"
        show.save(update_fields=["provider_external_ids"])
        Item.objects.bulk_update([show], ["provider_external_ids"])
        Item.objects.bulk_create(
            [
                Item(
                    source="tmdb",
                    media_type="tv",
                    media_id="12",
                    provider_external_ids={"tvdb_id": "ignored"},
                )
            ],
            ignore_conflicts=True,
        )
        Item.objects.filter(pk=show.pk).update(title="New title")
        tv.refresh_from_db()
        self.assertEqual(tv.sync_generation, previous)
        show.provider_external_ids["tvdb_id"] = "401"
        Item.objects.bulk_update([show], ["provider_external_ids"])
        tv.refresh_from_db()
        self.assertNotEqual(tv.sync_generation, previous)
        previous = tv.sync_generation
        show.provider_external_ids = {"imdb_id": "tt12"}
        show.save(update_fields=["provider_external_ids"])
        tv.refresh_from_db()
        self.assertNotEqual(tv.sync_generation, previous)
        previous = tv.sync_generation
        show.delete()
        tv.refresh_from_db()
        anime.refresh_from_db()
        self.assertNotEqual(tv.sync_generation, previous)
        self.assertEqual(anime.sync_generation, stable)

    def test_detail_compares_only_touched_physical_id_and_its_competing_claims(self):
        from app.services.episode_matching import verified_episode_ids

        rows = [
            EPISODE,
            {**EPISODE, "episode_number": 2, "native_id": "32", "cross_ids": {}},
            {**EPISODE, "episode_number": 3, "native_id": "33", "cross_ids": {}},
        ]
        listing(rows)
        owner = get_user_model().objects.create_user(username="sparse-catalog")
        items = [
            Item.objects.create(
                source="tmdb",
                media_type="episode",
                media_id="12",
                season_number=0,
                episode_number=row["episode_number"],
                provider_episode_id=row["native_id"],
            )
            for row in rows
        ]
        for item in items:
            WatchState.objects.create(user=owner, item=item, watched=True)
        with patch(
            "app.services.episode_matching.verified_episode_ids",
            wraps=verified_episode_ids,
        ) as project:
            replace_provider_observations(
                "tmdb",
                "12",
                0,
                issuer="tmdb_episode_details",
                subject="episode:2",
                order_key="default",
                edition="default",
                observations=[{**rows[1], "cross_ids": EPISODE["cross_ids"]}],
            )
        self.assertEqual(
            [[item.pk for item in call.args[0]] for call in project.call_args_list],
            [[items[0].pk, items[1].pk]] * 2,
        )

    def test_native_binding_resets_its_progress_owner_once_without_play_events(self):
        listing([EPISODE])
        item = Item.objects.create(
            source="tmdb",
            media_type="episode",
            media_id="12",
            season_number=0,
            episode_number=1,
            title="Special",
        )
        owner = get_user_model().objects.create_user(username="binding-owner")
        sequence = WatchStateSequence.objects.create(user=owner, api_feed_enabled=True)
        PlaybackProgress.objects.create(user=owner, item=item, position_seconds=80)
        sequence.refresh_from_db()
        generation, high_water = sequence.sync_generation, sequence.last_sequence
        item.provider_episode_id = "31"
        item.save(update_fields=["provider_episode_id"])
        sequence.refresh_from_db()
        self.assertNotEqual(sequence.sync_generation, generation)
        bound = sequence.sync_generation
        Item.objects.filter(pk=item.pk).update(provider_episode_id="31")
        item.save(update_fields=["provider_episode_id"])
        sequence.refresh_from_db()
        self.assertEqual(
            (sequence.sync_generation, sequence.last_sequence), (bound, high_water)
        )
        replace_provider_observations(
            "tmdb",
            "12",
            0,
            issuer="tmdb_season_listing",
            subject="season:0",
            order_key="default",
            edition="default",
            observations=[EPISODE],
            revision="new-catalog-receipt",
        )
        sequence.refresh_from_db()
        self.assertEqual(
            (sequence.sync_generation, sequence.last_sequence), (bound, high_water)
        )

    def test_listing_and_detail_do_not_share_a_revision_or_issuer(self):
        original = listing([SEASON, EPISODE])
        repeat = listing([EPISODE, SEASON])
        self.assertEqual(original.pk, repeat.pk)
        conflicting = {**EPISODE, "cross_ids": {"imdb": "tt000099"}}
        replace_provider_observations(
            "tmdb",
            "12",
            0,
            issuer="tmdb_episode_details",
            subject="episode:1",
            observations=[EPISODE, conflicting],
            valid=False,
            order_key="default",
            edition="default",
        )
        manifests = provider_manifests("tmdb", "12")
        self.assertEqual(manifests.count(), 2)
        detail = manifests.get(subject="episode:1")
        self.assertFalse(detail.valid)
        self.assertCountEqual(
            [row.cross_ids for row in detail.observations.all()],
            [EPISODE["cross_ids"], conflicting["cross_ids"]],
        )
        self.assertSetEqual(
            set(provider_observations().values_list("native_id", flat=True)),
            {"21", "31"},
        )
        self.assertEqual(listed_episode_id("tmdb", "12", 0, 1), "31")
        self.assertIsNone(listed_episode_id("tmdb", "13", 0, 1))

    def test_empty_current_and_old_revision_do_not_republish_retired_membership(self):
        first = listing([EPISODE])
        listing([])
        self.assertIsNone(listed_episode_id("tmdb", "12", 0, 1))
        listing([EPISODE])
        self.assertFalse(provider_manifests().get().valid)
        first.refresh_from_db()
        self.assertFalse(first.current)
        self.assertEqual(first.observations.count(), 1)
        listing([{**EPISODE, "native_id": "32"}])
        self.assertEqual(listed_episode_id("tmdb", "12", 0, 1), "32")

    def test_dry_run_and_failed_fetch_do_not_replace_an_observation(self):
        saved = listing([EPISODE])
        with read_only_provider_counts():
            self.assertIsNone(listing([]))
        self.assertEqual(provider_manifests().get().pk, saved.pk)

    def test_unordered_conflicting_responses_hold_the_scope_and_preserve_both(self):
        start = timezone.now()
        listing([EPISODE], started_at=start)
        listing([{**EPISODE, "native_id": "99"}], started_at=start)
        self.assertFalse(provider_manifests().get().valid)
        self.assertFalse(provider_observations().exists())
        self.assertEqual(
            EpisodeEvidenceManifest.objects.filter(current=False, valid=True).count(), 2
        )

    def test_unknown_order_or_edition_and_missing_native_are_ineligible(self):
        replace_provider_observations(
            "tmdb",
            "12",
            0,
            issuer="tmdb_season_listing",
            subject="season:0",
            observations=[{**EPISODE, "native_id": ""}],
            order_key="",
            edition="",
        )
        self.assertFalse(provider_manifests().get().valid)
        self.assertFalse(provider_observations().exists())

    def test_restoring_legacy_ids_does_not_populate_official_identity(self):
        owner = get_user_model().objects.create_user(username="legacy-viewer")
        restore_legacy_episode(
            owner,
            {
                "source": "tmdb",
                "media_id": "12",
                "season_number": "0",
                "episode_number": "1",
                "provider_episode_id": "31",
                "provider_external_ids": "{'tmdb_id': '12', 'imdb_id': 'tt000031'}",
            },
        )
        row = EpisodeEvidenceManifest.objects.get()
        self.assertEqual(
            (row.kind, row.reported_kind, row.owner_id),
            ("restored", "legacy", owner.pk),
        )
        self.assertEqual(
            row.observations.get().cross_ids, {"tmdb": "12", "imdb": "tt000031"}
        )
        self.assertFalse(provider_observations().exists())

    def test_zero_native_claim_rejects_a_mixed_server_report(self):
        owner = get_user_model().objects.create_user(username="server-evidence")
        item = Item.objects.create(
            source="tmdb",
            media_type="episode",
            media_id="12",
            season_number=0,
            episode_number=1,
        )
        report = record_server_observation(
            owner,
            item,
            server="local-server",
            account_id="local-account",
            issuer="jellyfin",
            reported_ids={"tvdb_id": "0", "imdb_id": "tt000031"},
        )
        self.assertIsNone(report)
        self.assertFalse(EpisodeEvidenceManifest.objects.filter(owner=owner).exists())

    def test_server_reports_remain_separate_for_two_revisions_of_the_same_personal_order(
        self,
    ):
        owner = get_user_model().objects.create_user(username="orders")
        show = Item.objects.create(
            source="tmdb", media_type="tv", media_id="12", title="Show"
        )
        for revision in ("a" * 64, "b" * 64):
            order = EpisodeOrder.objects.create(
                show=show,
                provider="tmdb",
                series_id="12",
                key="x" * 200,
                label="Personal",
                revision=revision,
            )
            item = Item.objects.create(
                source="tmdb",
                media_type="episode",
                media_id=order.media_id,
                season_number=0,
                episode_number=1,
                episode_order=order,
                title="Special",
            )
            record_server_observation(
                owner,
                item,
                issuer="jellyfin",
                server="server",
                account_id=1,
                reported_ids={"tmdb_id": "12"},
            )
        rows = EpisodeEvidenceManifest.objects.filter(current=True, owner=owner)
        self.assertEqual(len(set(rows.values_list("order_key", flat=True))), 2)
        self.assertEqual(set(rows.values_list("series_id", flat=True)), {"12"})
        self.assertFalse(provider_manifests().exists())

    def test_csv_backup_preserves_sources_without_transferring_trust_or_other_viewer_reports(
        self,
    ):
        users = get_user_model().objects
        owner, other, restored = (
            users.create_user(username=name) for name in ("owner", "other", "restored")
        )
        show = Item.objects.create(
            media_type="tv", media_id="12", source="tmdb", title="Show"
        )
        TV.objects.create(item=show, user=owner, status="Planning")
        item = Item.objects.create(
            media_type="episode",
            media_id="12",
            source="tmdb",
            title="Special",
            season_number=0,
            episode_number=1,
        )
        official = listing([SEASON, EPISODE])
        local = record_server_observation(
            owner,
            item,
            issuer="jellyfin",
            server="server-a",
            account_id=100,
            reported_ids={"tmdb_id": "12", "imdb_id": "tt000099"},
        )
        record_server_observation(
            other,
            item,
            issuer="jellyfin",
            server="server-b",
            account_id=200,
            reported_ids={"imdb_id": "tt000202"},
        )
        text = "".join(
            exports.generate_rows(
                owner, ["tv"], include_lists=False, include_collection=False
            )
        )
        self.assertNotIn("tt000202", text)
        self.assertNotIn("server-a", text)
        rows = [
            json.loads(r["episode_evidence_data"])
            for r in csv.DictReader(StringIO(text))
            if r["row_type"] == "episode_evidence"
        ]
        self.assertEqual(len(rows), 3)
        official.delete()
        local.delete()
        for _ in range(2):
            importer(BytesIO(text.encode()), restored, "new")
        by_issuer = {
            m.issuer: m for m in EpisodeEvidenceManifest.objects.filter(owner=restored)
        }
        self.assertEqual(set(by_issuer), {"tmdb_season_listing", "jellyfin"})
        self.assertEqual(by_issuer["tmdb_season_listing"].revision, official.revision)
        self.assertEqual(by_issuer["tmdb_season_listing"].observations.count(), 2)
        self.assertEqual(by_issuer["jellyfin"].server_key, local.server_key)
        self.assertEqual(by_issuer["jellyfin"].account_key, local.account_key)
        self.assertEqual(by_issuer["jellyfin"].library_bucket, "episode")
        self.assertEqual(by_issuer["jellyfin"].kind, "restored")
        self.assertFalse(provider_manifests().exists())


class ConcurrentCatalogEvidenceTests(TransactionTestCase):
    def test_postgres_publisher_yields_item_to_sequence_first_progress_writer(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks and deferred foreign keys.")
        from app.services import episode_evidence
        from app.services.sync_lock import state_transaction

        listing([EPISODE])
        owner = get_user_model().objects.create_user(username="publication-race")
        item = Item.objects.create(
            source="tmdb",
            media_type="episode",
            media_id="12",
            season_number=0,
            episode_number=1,
            title="Special",
            provider_episode_id="31",
        )
        sequence = WatchStateSequence.objects.create(user=owner, api_feed_enabled=True)
        WatchState.objects.create(user=owner, item=item, watched=True)
        sequence_locked, item_locked = Event(), Event()
        collect_items = episode_evidence._sync_episode_items

        def after_item_lock(*args):
            items = collect_items(*args)
            item_locked.set()
            return items

        def write_progress():
            try:
                with state_transaction(owner.pk):
                    sequence_locked.set()
                    self.assertTrue(item_locked.wait(10))
                    PlaybackProgress.objects.create(
                        user=owner, item=item, position_seconds=80
                    )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            writer = workers.submit(write_progress)
            self.assertTrue(sequence_locked.wait(10))
            with patch.object(
                episode_evidence, "_sync_episode_items", side_effect=after_item_lock
            ):
                with self.assertLogs("app.db_retry", level="WARNING") as captured:
                    # Production may receive an official response inside a caller's transaction.
                    with transaction.atomic():
                        receipt = listing([])
            writer.result(timeout=15)
        self.assertTrue(
            any(
                "Retrying episode catalog observation" in msg for msg in captured.output
            )
        )
        self.assertTrue(receipt.current)
        self.assertEqual(PlaybackProgress.objects.get(user=owner).position_seconds, 80)
        original = sequence.sync_generation
        sequence.refresh_from_db()
        self.assertNotEqual(original, sequence.sync_generation)
        self.assertIsNone(listed_episode_id("tmdb", "12", 0, 1))

    def test_racing_first_publications_keep_both_receipts_and_only_the_newest_current(
        self,
    ):
        early = timezone.now()
        begin = Barrier(2)

        def publish(native, start):
            try:
                begin.wait(15)
                return listing([{**EPISODE, "native_id": native}], started_at=start).pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            older = workers.submit(publish, "31", early)
            newer = workers.submit(publish, "99", early + timedelta(seconds=1))
            first_id, second_id = older.result(timeout=20), newer.result(timeout=20)
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(EpisodeEvidenceManifest.objects.count(), 2)
        self.assertEqual(provider_manifests().get().pk, second_id)
        self.assertEqual(listed_episode_id("tmdb", "12", 0, 1), "99")

    def test_older_response_arriving_after_newer_response_cannot_replace_it(self):
        early = timezone.now()
        newer_saved = Event()

        def late_completion():
            try:
                self.assertTrue(newer_saved.wait(15))
                return listing([EPISODE], started_at=early).pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(late_completion)
            try:
                fresh = listing(
                    [{**EPISODE, "native_id": "99"}],
                    started_at=early + timedelta(seconds=1),
                )
            finally:
                newer_saved.set()
            old = future.result(timeout=15)
        self.assertNotEqual(fresh.pk, old)
        self.assertEqual(provider_manifests().get().pk, fresh.pk)
        self.assertEqual(listed_episode_id("tmdb", "12", 0, 1), "99")
