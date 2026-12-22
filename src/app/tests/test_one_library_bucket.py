"""A show, season or episode is one record, whichever library bucket a caller names."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, models, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.helpers import get_tracked_season, resolve_item_queryset
from app import fork_services_episode
from app.models import TV, Episode, FloppyIdentity, Item, Season
from app.services import library_migration
from app.services.floppy_identity import identity_for_item
from app.services.identity_watches import record_addressed_watch
from events.calendar.tv import process_season_episodes
from integrations.imports.trakt import TraktImporter
from users.home_screen import _recently_unrated_episode_entries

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


class OneRecordPerShowItemTests(TestCase):
    """Naming the older "tv" bucket must not make a second record."""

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

    def _episode_item(self, bucket="", number=1):
        return Item.objects.create(
            **COMMON,
            media_type="episode",
            season_number=3,
            episode_number=number,
            library_media_type=bucket,
            title="Show",
        )

    def test_every_write_stores_the_items_own_bucket(self):
        season = self._season_item("tv")
        episode = self._episode_item("tv")
        bulk = Item.objects.bulk_create(
            [
                Item(
                    **COMMON,
                    media_type="episode",
                    season_number=3,
                    episode_number=2,
                    library_media_type="tv",
                    title="Show",
                )
            ]
        )[0]
        for item, bucket in ((season, "season"), (episode, "episode"), (bulk, "episode")):
            with self.subTest(item=str(item)):
                self.assertEqual(
                    Item.objects.get(pk=item.pk).library_media_type, bucket
                )

    def test_the_database_refuses_a_second_copy(self):
        # A write that skips save() cannot relabel its way to a second copy.
        season = self._season_item("season")
        episode = self._episode_item()
        for item in (self.show, season, episode):
            with self.subTest(item=str(item)):
                twin = Item.objects.get(pk=item.pk)
                twin.pk, twin.library_media_type = None, "movie"
                twin._state.adding = True
                with self.assertRaises(IntegrityError), transaction.atomic():
                    models.Model.save_base(twin, raw=True)

    def test_recently_unrated_row_lists_the_shows_episodes(self):
        Episode.objects.create(
            item=self._episode_item(),
            related_season=self._track(self._season_item("season")),
            end_date=timezone.now(),
        )

        for media_type, expected in (("tv", 1), ("anime", 0)):
            with self.subTest(media_type=media_type):
                self.assertEqual(
                    len(_recently_unrated_episode_entries(self.user, media_type)),
                    expected,
                )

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

    def test_get_or_create_reuses_the_episode(self):
        episode = self._episode_item()
        for asked in ("tv", "season", "episode", ""):
            with self.subTest(asked=asked):
                found, created = Item.objects.get_or_create(
                    **COMMON,
                    media_type="episode",
                    season_number=3,
                    episode_number=1,
                    library_media_type=asked,
                    defaults={"title": "Copy"},
                )
                self.assertEqual((found, created), (episode, False))

    def test_an_older_bucket_name_still_finds_the_item(self):
        self._track(self._season_item("season"))
        for asked in ("tv", "season", None):
            with self.subTest(asked=asked):
                self.assertIsNotNone(
                    get_tracked_season(self.user, COMMON["media_id"], "tmdb", 3, asked)
                )
                self.assertEqual(
                    resolve_item_queryset(
                        COMMON["media_id"],
                        "tmdb",
                        "season",
                        season_number=3,
                        library_media_type=asked,
                    ).count(),
                    1,
                )
        self.assertIsNone(
            get_tracked_season(self.user, COMMON["media_id"], "tmdb", 3, "anime")
        )

    def test_get_or_create_reuses_the_show(self):
        for asked in ("tv", "season", ""):
            with self.subTest(asked=asked):
                found, created = Item.objects.get_or_create(
                    **COMMON,
                    media_type="tv",
                    library_media_type=asked,
                    defaults={"title": "Copy"},
                )
                self.assertEqual((found, created), (self.show, False))

    def test_season_page_reuses_the_calendars_episodes(self):
        season = self._season_item("tv")
        self._track(season)
        with patch("events.calendar.tv.get_tvmaze_episode_map", return_value={}):
            process_season_episodes(season, SEASON_METADATA, [])
        episodes = Item.objects.filter(**COMMON, media_type="episode")
        stored = list(episodes.values_list("pk", flat=True))
        self.assertEqual(len(stored), 1)

        self.client.force_login(self.user)
        page = {**SEASON_METADATA, **COMMON, "media_type": "season", "details": {}}
        with patch(
            "app.providers.services.get_media_metadata",
            return_value={**SHOW_METADATA, "season/3": page},
        ):
            response = self.client.get(
                reverse("season_details", args=["tmdb", COMMON["media_id"], "show", 3]),
                {"fragment": "secondary"},  # the part that stores the episodes
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(episodes.values_list("pk", flat=True)), stored)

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

    def test_an_address_skips_a_merged_copys_address(self):
        season = self._season_item("season")
        self._track(season)
        episode = self._episode_item()
        self.client.force_login(self.user)
        for item, route, extra in (
            (season, "season_details", []),
            (episode, "episode_details", [1]),
        ):
            with self.subTest(route=route):
                FloppyIdentity.objects.create(
                    kind=item.media_type,
                    original_item_id=item.pk + 1000,
                    original_title="Show",
                    library_media_type="tv",
                    media_type=item.media_type,
                    season_number=3,
                    episode_number=item.episode_number,
                    **COMMON,
                )

                response = self.client.get(
                    reverse(route, args=["tmdb", COMMON["media_id"], "show", 3, *extra])
                )

                self.assertEqual(response.status_code, 302)
                self.assertIn(str(identity_for_item(item).pk), response["Location"])
