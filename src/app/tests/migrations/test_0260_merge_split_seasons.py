"""0260 and 0261: a season stored in both buckets becomes one, without loss."""

import os
from unittest import skipIf

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

BEFORE = [("app", "0259_archive_asset_failed_url"), ("integrations", "0075_plex_watched_push")]


@skipIf(os.environ.get("FLOPPY_TEST_FAST_DB") == "1", "Requires migration replay")
class MergeSplitSeasonsMigrationTests(TransactionTestCase):
    """The pair folds onto the older item; separate records stay separate."""

    def setUp(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        self.before = executor.migrate(BEFORE).apps

    def _forward(self):
        executor = MigrationExecutor(connection)
        return executor.migrate([("app", "0261_item_one_season_per_show")]).apps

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
