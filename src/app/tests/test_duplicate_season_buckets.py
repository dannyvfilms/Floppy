"""One TV season is one record, whichever of its two buckets it is stored in."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from app import fork_services_episode
from app.models import TV, FloppyIdentity, Item, Season
from app.services import library_migration
from app.services.floppy_identity import identity_for_item
from app.services.identity_watches import record_addressed_watch
from integrations.imports.trakt import TraktImporter

COMMON = {"source": "tmdb", "media_id": "226698"}
SEASON_METADATA = {
    "title": "Show",
    "image": "https://example.com/season.jpg",
    "season_number": 3,
    "max_progress": 1,
    "episodes": [{"episode_number": 1, "air_date": "2020-01-01"}],
}
SHOW_METADATA = {
    **COMMON,
    "media_type": "tv",
    "title": "Show",
    "image": "https://example.com/show.jpg",
    "max_progress": 1,
    "details": {},
    "related": {"seasons": [SEASON_METADATA]},
    "season/3": SEASON_METADATA,
}


class OneSeasonPerShowTests(TestCase):
    """A season stored in the older "tv" bucket must stay one season."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="season-keeper")
        self.show = Item.objects.create(**COMMON, media_type="tv", title="Show")
        self.tv = TV.objects.create(user=self.user, item=self.show, status="In progress")

    def _season_item(self, bucket, **extra):
        return Item.objects.create(
            **COMMON,
            media_type="season",
            season_number=3,
            library_media_type=bucket,
            title="Show",
            **extra,
        )

    def _track(self, item, tv=None):
        return Season.objects.create(
            user=self.user, item=item, related_tv=tv or self.tv, status="In progress"
        )

    def _assert_one_season(self, item, season):
        self.assertEqual(
            list(
                Item.objects.filter(**COMMON, media_type="season").exclude(
                    library_media_type="anime"
                )
            ),
            [item],
        )
        self.assertEqual(
            list(Season.objects.filter(user=self.user, item__season_number=3)), [season]
        )

    def test_the_database_refuses_a_second_copy(self):
        for first, second in (("tv", "season"), ("season", "tv")):
            with self.subTest(second=second):
                item = self._season_item(first)
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self._season_item(second)
                item.delete()

    def test_grouped_anime_keeps_its_own_copy(self):
        tv_copy = self._season_item("tv")
        anime, created = Item.objects.get_or_create(
            **COMMON,
            media_type="season",
            season_number=3,
            library_media_type="anime",
            defaults={"title": "Show"},
        )
        self.assertTrue(created)
        self.assertNotEqual(anime, tv_copy)

    def test_get_or_create_reuses_the_other_bucket(self):
        for stored in ("tv", "season"):
            item = self._season_item(stored)
            for asked in ("tv", "season", ""):
                with self.subTest(stored=stored, asked=asked):
                    found, created = Item.objects.get_or_create(
                        **COMMON,
                        media_type="season",
                        season_number=3,
                        episode_number=None,
                        library_media_type=asked,
                        defaults={"title": "Copy"},
                    )
                    self.assertFalse(created)
                    self.assertEqual(found, item)
            item.delete()

    def test_get_or_create_survives_a_copy_stored_meanwhile(self):
        item = self._season_item("tv")
        stored_season = type(Item.objects.all())._stored_season
        answers = [None]

        def race(queryset, lookup):
            return answers.pop() if answers else stored_season(queryset, lookup)

        with patch.object(type(Item.objects.all()), "_stored_season", race):
            found, created = Item.objects.get_or_create(
                **COMMON,
                media_type="season",
                season_number=3,
                library_media_type="season",
                defaults={"title": "Copy"},
            )
        self.assertFalse(created)
        self.assertEqual(found, item)

    def test_episode_page_watch_reuses_the_tracked_season(self):
        item = self._season_item("tv")
        season = self._track(item)
        episode = Item.objects.create(
            **COMMON,
            media_type="episode",
            season_number=3,
            episode_number=1,
            library_media_type="tv",
            title="Show",
        )

        play, created = record_addressed_watch(self.user, identity_for_item(episode))

        self.assertTrue(created)
        self.assertEqual(play.related_season_id, season.pk)
        self._assert_one_season(item, season)

    def test_completing_the_show_reuses_the_tracked_season(self):
        for bucket in ("tv", "season"):
            with self.subTest(bucket=bucket), transaction.atomic():
                item = self._season_item(bucket)
                season = self._track(item)
                with patch(
                    "app.providers.services.get_media_metadata",
                    side_effect=lambda kind, *_args, **_kwargs: (
                        SEASON_METADATA if kind == "season" else SHOW_METADATA
                    ),
                ):
                    self.tv.status = "Completed"
                    self.tv.save()
                self._assert_one_season(item, season)
                transaction.set_rollback(True)
            self.tv = TV.objects.get(pk=self.tv.pk)

    def test_trakt_import_picks_the_tracked_season(self):
        item = self._season_item("tv")
        importer = TraktImporter.__new__(TraktImporter)
        importer.user = self.user
        self.assertEqual(
            importer._get_or_create_item("season", COMMON["media_id"], SEASON_METADATA, 3),
            item,
        )

    def test_moving_anime_to_tv_joins_the_tracked_season(self):
        item = self._season_item("season")
        season = self._track(item)
        anime_show = Item.objects.create(
            **COMMON, media_type="tv", library_media_type="anime", title="Show"
        )
        anime_tv = TV.objects.create(user=self.user, item=anime_show, status="In progress")
        self._track(self._season_item("anime"), anime_tv)
        plan = library_migration.LibraryMigrationPlan(
            source_item_id=anime_show.pk,
            target_media_type="tv",
            target_source="tmdb",
            target_media_id=COMMON["media_id"],
            target_bucket="tv",
            target_metadata=SHOW_METADATA,
            target_seasons={3: SEASON_METADATA},
            source_shape="grouped",
        )

        with patch.object(library_migration, "_target_item", return_value=self.show):
            library_migration._move_grouped(self.user, anime_show, plan)

        self._assert_one_season(item, season)

    def test_relabelling_does_not_collide_with_the_library_copy(self):
        self._season_item("season")
        anime_copy = self._season_item("anime")
        season = self._track(anime_copy)

        fork_services_episode._sync_library_media_type(season, "tv")

        anime_copy.refresh_from_db()
        self.assertEqual(anime_copy.library_media_type, "anime")

    def test_season_address_skips_a_merged_copys_address(self):
        item = self._season_item("tv")
        self._track(item)
        FloppyIdentity.objects.create(
            kind="season",
            original_item_id=item.pk + 1000,
            original_title="Show",
            library_media_type="season",
            media_type="season",
            season_number=3,
            **COMMON,
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("season_details", args=["tmdb", COMMON["media_id"], "show", 3])
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(str(identity_for_item(item).pk), response["Location"])
