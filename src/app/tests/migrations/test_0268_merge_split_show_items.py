"""0268 and 0269: a show item stored in two buckets becomes one, without loss."""

import os
from unittest import skipIf

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

BEFORE = [("app", "0267_person_profile_dates_checked_at"), ("integrations", "0075_plex_watched_push")]


@skipIf(os.environ.get("FLOPPY_TEST_FAST_DB") == "1", "Requires migration replay")
class MergeSplitShowItemsMigrationTests(TransactionTestCase):
    """Copies fold onto one item; separate records stay separate."""

    def setUp(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor.migrate(BEFORE)
        # migrate() can return a state that still has fields from migrations it
        # just unapplied, so build the state from what is applied now.
        loader = MigrationExecutor(connection).loader
        self.before = loader.project_state(
            list(loader.applied_migrations.keys() & loader.graph.nodes.keys()),
        ).apps

    def _forward(self):
        executor = MigrationExecutor(connection)
        return executor.migrate([("app", "0269_item_one_copy_per_show")]).apps

    def _item(self, media_type, bucket, media_id="100", **extra):
        return self.before.get_model("app", "Item").objects.create(
            media_id=media_id,
            source="tmdb",
            media_type=media_type,
            library_media_type=bucket,
            title="Show",
            **extra,
        )

    def test_folds_the_pair_and_blocks_another(self):
        app = self.before.get_model
        user = app("users", "User").objects.create(username="alice")
        other = app("users", "User").objects.create(username="bob")
        show = self._item("tv", "tv")
        original = self._item("season", "tv", season_number=3)
        copy = self._item("season", "season", season_number=3)
        anime = self._item("season", "anime", season_number=3)
        episode_item = self._item("episode", "tv", season_number=3, episode_number=1)
        tv = app("app", "TV").objects.create(user=user, item=show, status="In progress")
        season_model = app("app", "Season")
        kept = season_model.objects.create(
            user=user, item=original, related_tv=tv, status="In progress"
        )
        split = season_model.objects.create(
            user=user, item=copy, related_tv=tv, status="Completed", score=8, notes="Great"
        )
        play = app("app", "Episode").objects.create(
            item=episode_item,
            related_season=split,
            status="Completed",
            end_date=timezone.now(),
        )
        bob_tv = app("app", "TV").objects.create(user=other, item=show, status="In progress")
        bob_season = season_model.objects.create(
            user=other, item=copy, related_tv=bob_tv, status="In progress"
        )
        event = app("events", "Event").objects
        event.create(item=original, content_number=1, datetime=timezone.now())
        event.create(item=copy, content_number=1, datetime=timezone.now())
        event.create(item=copy, content_number=2, datetime=timezone.now())
        app("app", "MetadataObservation").objects.filter(item=copy).delete()
        identity = app("app", "FloppyIdentity").objects.get(item=copy)

        after = self._forward().get_model

        item_model = after("app", "Item")
        self.assertEqual(
            set(item_model.objects.filter(media_type="season").values_list("pk", flat=True)),
            {original.pk, anime.pk},
        )
        merged = after("app", "Season").objects.get(user_id=user.pk)
        self.assertEqual(
            (merged.pk, merged.item_id, merged.status, merged.score, merged.notes),
            (kept.pk, original.pk, "Completed", 8, "Great"),
        )
        self.assertEqual(
            after("app", "Episode").objects.get(pk=play.pk).related_season_id, kept.pk
        )
        self.assertEqual(
            after("app", "Season").objects.get(pk=bob_season.pk).item_id, original.pk
        )
        self.assertEqual(
            sorted(
                after("events", "Event")
                .objects.filter(item_id=original.pk)
                .values_list("content_number", flat=True)
            ),
            [1, 2],
        )
        # The copy's published address stays, detached.
        self.assertIsNone(
            after("app", "FloppyIdentity").objects.get(pk=identity.pk).item_id
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            item_model.objects.create(
                media_id="100",
                source="tmdb",
                media_type="season",
                library_media_type="season",
                season_number=3,
                title="Show",
            )

    def test_a_provider_switch_origin_follows_the_merge(self):
        app = self.before.get_model
        user = app("users", "User").objects.create(username="alice")
        original = self._item("season", "tv", season_number=3)
        copy = self._item("season", "season", season_number=3)
        show = self._item("tv", "tv", media_id="900")
        current = self._item("season", "season", media_id="900", season_number=3)
        tv = app("app", "TV").objects.create(user=user, item=show, status="In progress")
        switched = app("app", "Season").objects.create(
            user=user,
            item=current,
            related_tv=tv,
            status="In progress",
            provider_switch_origin=copy,
        )

        after = self._forward().get_model

        season_model = after("app", "Season")
        self.assertEqual(
            season_model.objects.get(pk=switched.pk).provider_switch_origin_id, original.pk
        )
        # The guard that keeps an origin fixed is back in place.
        with self.assertRaises(IntegrityError), transaction.atomic():
            season_model.objects.filter(pk=switched.pk).update(
                provider_switch_origin_id=current.pk
            )

    def test_folds_split_episodes_and_keeps_their_watches(self):
        app = self.before.get_model
        user = app("users", "User").objects.create(username="alice")
        show = self._item("tv", "season")
        season_item = self._item("season", "tv", season_number=1)
        address = {"season_number": 1, "episode_number": 4}
        original = self._item("episode", "tv", **address)
        copy = self._item(
            "episode", "episode", provider_episode_id="77", runtime_minutes=50, **address
        )
        unused = {"season_number": 1, "episode_number": 5}
        kept_unused = self._item("episode", "tv", **unused)
        self._item("episode", "episode", **unused)
        anime = self._item("episode", "anime", **address)
        tv = app("app", "TV").objects.create(user=user, item=show, status="In progress")
        season = app("app", "Season").objects.create(
            user=user, item=season_item, related_tv=tv, status="In progress"
        )
        identities = app("app", "FloppyIdentity").objects
        watch = {
            "related_season": season,
            "status": "Completed",
            "end_date": timezone.now(),
        }
        episodes = app("app", "Episode").objects
        episodes.create(item=original, **watch)
        manual = episodes.create(
            item=copy, addressed_identity=identities.get(item=copy), **watch
        )

        after = self._forward().get_model

        self.assertEqual(
            set(
                after("app", "Item").objects.values_list(
                    "pk", "media_type", "library_media_type"
                )
            ),
            {
                (show.pk, "tv", "tv"),
                (season_item.pk, "season", "season"),
                (original.pk, "episode", "episode"),
                (kept_unused.pk, "episode", "episode"),
                (anime.pk, "episode", "anime"),
            },
        )
        merged = after("app", "Item").objects.get(pk=original.pk)
        self.assertEqual((merged.provider_episode_id, merged.runtime_minutes), ("77", 50))
        # Both watches stay, and the manual one counts for the kept episode.
        plays = after("app", "Episode").objects.filter(item_id=original.pk)
        self.assertEqual(plays.count(), 2)
        self.assertEqual(
            plays.get(pk=manual.pk).addressed_identity.item_id, original.pk
        )

    def test_folds_a_split_show_and_its_trackers(self):
        app = self.before.get_model
        user = app("users", "User").objects.create(username="alice")
        original = self._item("tv", "tv")
        copy = self._item("tv", "season")
        anime = self._item("tv", "anime")
        season_item = self._item("season", "season", season_number=1)
        tv_model = app("app", "TV")
        kept = tv_model.objects.create(user=user, item=original, status="In progress")
        split = tv_model.objects.create(
            user=user, item=copy, status="In progress", score=9
        )
        season = app("app", "Season").objects.create(
            user=user, item=season_item, related_tv=split, status="In progress"
        )

        after = self._forward().get_model

        self.assertEqual(
            set(
                after("app", "Item")
                .objects.filter(media_type="tv")
                .values_list("pk", flat=True)
            ),
            {original.pk, anime.pk},
        )
        merged = after("app", "TV").objects.get(user_id=user.pk)
        self.assertEqual((merged.pk, merged.item_id, merged.score), (kept.pk, original.pk, 9))
        self.assertEqual(
            after("app", "Season").objects.get(pk=season.pk).related_tv_id, kept.pk
        )

    def test_a_copy_linked_to_other_titles_is_the_one_kept(self):
        app = self.before.get_model
        address = {"season_number": 1, "episode_number": 4}
        self._item("episode", "tv", **address)
        linked = self._item("episode", "episode", **address)
        app("app", "FloppyIdentity").objects.filter(item=linked).update(
            has_relationships=True
        )

        after = self._forward().get_model

        self.assertEqual(
            list(after("app", "Item").objects.values_list("pk", flat=True)), [linked.pk]
        )

    def test_a_shared_watch_follows_its_show(self):
        app = self.before.get_model
        users = app("users", "User").objects
        original = self._item("tv", "tv")
        copy = self._item("tv", "season")
        episode = self._item("episode", "episode", season_number=1, episode_number=1)
        share = app("app", "SharedWatch").objects.create(
            sender=users.create(username="alice"),
            recipient=users.create(username="bob"),
            item=episode,
            library_item=copy,
            entry_type="episode",
            entry_id=1,
            status="Completed",
        )

        after = self._forward().get_model

        self.assertEqual(
            after("app", "SharedWatch").objects.get(pk=share.pk).library_item_id,
            original.pk,
        )

    def test_copies_in_a_custom_episode_order_are_folded(self):
        app = self.before.get_model
        show = self._item("tv", "tv")
        plain = self._item("season", "season", season_number=1)
        order = app("app", "EpisodeOrder").objects.create(
            show=show, provider="tmdb", series_id="100", key="dvd", revision="1"
        )
        address = {
            "media_id": f"order_{order.pk}",
            "season_number": 1,
            "episode_order": order,
        }
        original = self._item("season", "tv", **address)
        self._item("season", "season", **address)

        after = self._forward().get_model

        self.assertEqual(
            set(
                after("app", "Item")
                .objects.filter(media_type="season")
                .values_list("pk", "library_media_type", "episode_order_id")
            ),
            {(plain.pk, "season", None), (original.pk, "season", order.pk)},
        )

    def test_a_cancelled_rewatch_follows_its_show(self):
        app = self.before.get_model
        users = app("users", "User").objects
        both, copy_only = users.create(username="alice"), users.create(username="bob")
        original = self._item("tv", "tv")
        copy = self._item("tv", "season")
        trackers = app("app", "TV").objects
        kept = trackers.create(user=both, item=original, status="In progress")
        split = trackers.create(user=both, item=copy, status="In progress")
        moved = trackers.create(user=copy_only, item=copy, status="In progress")
        cancellations = app("app", "RewatchCancellation").objects
        for tracker, item, run in (
            (kept, original, "shared"),
            (split, copy, "shared"),
            (split, copy, "split"),
            (moved, copy, "moved"),
        ):
            cancellations.create(
                tv=tracker,
                order_key=f"item:{item.pk}",
                run_key=run,
                anchor=timezone.now(),
            )

        after = self._forward().get_model

        key = f"item:{original.pk}"
        self.assertEqual(
            sorted(
                after("app", "RewatchCancellation").objects.values_list(
                    "tv_id", "order_key", "run_key"
                )
            ),
            [(kept.pk, key, "shared"), (kept.pk, key, "split"), (moved.pk, key, "moved")],
        )
