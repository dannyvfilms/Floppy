from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app import fork_services_episode
from app.models import TV, Item, MediaTypes, Season, Sources, Status


class ResolveOrCreateSeasonMalformedMetadataTests(TestCase):
    """Regression test for #957: malformed provider metadata must not leak
    a raw AttributeError ("'list' object has no attribute 'get'").
    """

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="owner")

    def test_list_season_payload_does_not_raise(self):
        with patch(
            "app.fork_services_episode.services.get_media_metadata",
            return_value={
                "season/1": ["not", "a", "dict"],
                "title": "Show",
                "image": "/show.jpg",
            },
        ):
            season = fork_services_episode.resolve_or_create_season(
                self.user,
                media_id="show",
                source=Sources.TMDB.value,
                season_number=1,
            )

        self.assertIsNotNone(season)
        self.assertEqual(season.item.media_type, MediaTypes.SEASON.value)
        self.assertEqual(season.item.title, "Show")
        self.assertEqual(season.item.image, "/show.jpg")

    def test_missing_season_key_does_not_raise(self):
        with patch(
            "app.fork_services_episode.services.get_media_metadata",
            return_value={"title": "Show", "image": "/show.jpg"},
        ):
            season = fork_services_episode.resolve_or_create_season(
                self.user,
                media_id="show",
                source=Sources.TMDB.value,
                season_number=1,
            )

        self.assertIsNotNone(season)
        self.assertEqual(season.item.title, "Show")
        self.assertEqual(season.item.image, "/show.jpg")


class UntrackedAnimeEpisodeBucketTests(TestCase):
    """#2307: logging an episode of an untracked anime keeps it in Anime."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="owner",
            password="test-pass",  # pragma: allowlist secret
        )
        metadata = {
            "title": "To Be Hero X",
            "image": "/show.jpg",
            "details": {"seasons": 1},
            "related": {"seasons": []},
            "season/1": {"image": "/season.jpg"},
        }
        patcher = patch(
            "app.providers.services.get_media_metadata", return_value=metadata
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _show_item(self, bucket):
        return Item.objects.create(
            media_id="459453",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=bucket,
            title="To Be Hero X",
        )

    def _resolve(self, library_media_type=""):
        return fork_services_episode.resolve_or_create_season(
            self.user,
            "459453",
            Sources.TVDB.value,
            1,
            library_media_type=library_media_type,
        )

    def _assert_bucket(self, season, show_bucket, season_bucket):
        self.assertEqual(season.item.library_media_type, season_bucket)
        self.assertEqual(season.related_tv.item.library_media_type, show_bucket)

    def test_anime_only_show_stays_anime(self):
        show = self._show_item(MediaTypes.ANIME.value)

        for omitted in ("", MediaTypes.SEASON.value):
            with self.subTest(posted=omitted):
                Season.objects.all().delete()
                TV.objects.all().delete()
                season = self._resolve(omitted)

                self._assert_bucket(season, "anime", "anime")
                self.assertEqual(season.related_tv.item, show)

    def test_tracked_anime_show_wins_over_a_tv_catalogue_entry(self):
        self._show_item(MediaTypes.TV.value)
        tv = TV(
            item=self._show_item(MediaTypes.ANIME.value),
            user=self.user,
            status=Status.PLANNING.value,
        )
        TV.save_base(tv)

        season = self._resolve()

        self.assertEqual(season.related_tv, tv)
        self.assertEqual(TV.objects.count(), 1)

    def test_regular_show_parent_is_in_the_tv_bucket(self):
        season = self._resolve()

        self._assert_bucket(season, "tv", "season")

    def test_anime_page_decides_when_both_catalogue_entries_exist(self):
        self._show_item(MediaTypes.TV.value)
        anime = self._show_item(MediaTypes.ANIME.value)
        password = "test-pass"  # pragma: allowlist secret
        self.client.login(username="owner", password=password)
        page = "/details/tvdb/anime/459453/to-be-hero-x/season/1"

        with (
            patch("app.save_views.resolve_episode_coordinate"),
            patch("app.models.Season.watch") as watch,
            patch("app.fork_services_episode.drop_episode"),
        ):
            watch.side_effect = fork_services_episode.EpisodeWatchConflictError
            for route in ("episode_save", "episode_drop"):
                with self.subTest(route=route):
                    Season.objects.all().delete()
                    TV.objects.all().delete()
                    self.client.post(
                        f"{reverse(route)}?next={page}",
                        {
                            "media_id": "459453",
                            "source": Sources.TVDB.value,
                            "season_number": 1,
                            "episode_number": 1,
                        },
                    )

                    season = Season.objects.get(user=self.user)
                    self._assert_bucket(season, "anime", "anime")
                    self.assertEqual(season.related_tv.item, anime)

    def test_anime_page_never_moves_a_show_tracked_as_tv(self):
        """Includes shows already filed under "season" by the bug."""
        self._show_item(MediaTypes.ANIME.value)

        for bucket in (MediaTypes.TV.value, MediaTypes.SEASON.value):
            with self.subTest(bucket=bucket):
                Season.objects.all().delete()
                TV.objects.all().delete()
                tv = TV(
                    item=self._show_item(bucket),
                    user=self.user,
                    status=Status.IN_PROGRESS.value,
                )
                TV.save_base(tv)

                season = fork_services_episode.resolve_or_create_season(
                    self.user,
                    "459453",
                    Sources.TVDB.value,
                    1,
                    page_library_media_type=MediaTypes.ANIME.value,
                )

                self.assertEqual(season.related_tv, tv)
                tv.item.refresh_from_db()
                self.assertEqual(tv.item.library_media_type, bucket)


class ResolveOrCreateSeasonArchivedTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="archived-owner")
        show = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Show",
        )
        self.tv = TV.objects.create(
            item=show,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="451479",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Show",
        )
        self.season = Season.all_objects.create(
            item=season_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.IN_PROGRESS.value,
            order_archived=True,
        )

    def test_existing_archived_row_is_reused_instead_of_inserting_duplicate(self):
        with patch(
            "app.fork_services_episode.services.get_media_metadata",
            return_value={
                "title": "Show",
                "image": "",
                "season/1": {"image": "", "episodes": []},
            },
        ):
            resolved = fork_services_episode.resolve_or_create_season(
                self.user,
                "451479",
                Sources.TVDB.value,
                1,
            )

        self.assertEqual(resolved.pk, self.season.pk)
        self.assertEqual(Season.all_objects.count(), 1)

    def test_competing_insert_is_reused_instead_of_raising(self):
        original_filter = Season.all_objects.filter
        identity_lookups = 0

        def hide_existing_on_first_lookup(*args, **kwargs):
            nonlocal identity_lookups
            if (
                kwargs.get("related_tv") == self.tv
                and kwargs.get("item") == self.season.item
            ):
                identity_lookups += 1
                if identity_lookups == 1:
                    return original_filter(*args, **kwargs).none()
            return original_filter(*args, **kwargs)

        with (
            patch(
                "app.fork_services_episode.services.get_media_metadata",
                return_value={
                    "title": "Show",
                    "image": "",
                    "season/1": {"image": "", "episodes": []},
                },
            ),
            patch.object(
                Season.all_objects, "filter", new=hide_existing_on_first_lookup
            ),
        ):
            resolved = fork_services_episode.resolve_or_create_season(
                self.user,
                "451479",
                Sources.TVDB.value,
                1,
            )

        self.assertEqual(resolved.pk, self.season.pk)
        self.assertEqual(identity_lookups, 2)
        self.assertEqual(Season.all_objects.count(), 1)
        self.assertFalse(resolved.order_archived)
