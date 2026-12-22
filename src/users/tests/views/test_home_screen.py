import json
import time
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from app.library_query.filters import _progress_predicate
from app.library_query.spec import FilterValues
from app.models import (
    TV,
    Album,
    Artist,
    CollectionEntry,
    Episode,
    Game,
    Item,
    ItemTag,
    MediaTypes,
    Movie,
    Music,
    Season,
    Sources,
    Status,
    Tag,
    Video,
)
from app.services.item_merge import dedupe_cross_provider_items
from app.tests.card_props import card_models
from lists import smart_rules
from lists.models import CustomList
from users import home_screen
from users.home_screen import build_home_page_groups
from users.models import (
    HOME_ALL_MEDIA_TYPE,
    DirectionChoices,
    HomeScreenRow,
    HomeScreenRowTypeChoices,
    HomeSortChoices,
    MediaSortChoices,
)


class HomeScreenViewTests(TestCase):
    """Tests for the Home Screen settings page."""

    def setUp(self):
        self.credentials = {"username": "testuser", "password": "testpass123"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def _set_enabled_media_types(self, *enabled_media_types):
        enabled_set = set(enabled_media_types)
        update_fields = []
        for media_type in MediaTypes.values:
            if media_type in (
                MediaTypes.EPISODE.value,
                MediaTypes.COMIC_ISSUE.value,
            ):
                continue
            field_name = f"{media_type}_enabled"
            setattr(self.user, field_name, media_type in enabled_set)
            update_fields.append(field_name)
        self.user.save(update_fields=update_fields)

    def _props_sections(self, props):
        """Group the row-centric editor props back into per-media-type sections."""
        rows = props["rows"]
        return [
            {
                **entry,
                "rows": [row for row in rows if row["media_type"] == entry["media_type"]],
            }
            for entry in props["mediaTypes"]
        ]

    def test_all_media_settings_selection_round_trips_and_rejects_disabled_family(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.GAME.value)
        payload = [
            {
                "media_type": HOME_ALL_MEDIA_TYPE,
                "rows": [
                    {
                        "row_type": HomeScreenRowTypeChoices.LIBRARY_QUERY,
                        "sort_by": MediaSortChoices.TITLE,
                        "direction": DirectionChoices.ASC,
                        "filters": {"media_types": [MediaTypes.MOVIE.value]},
                    }
                ],
            }
        ]
        home_screen.save_home_screen_configuration(self.user, json.dumps(payload))
        row = HomeScreenRow.objects.get(user=self.user, media_type=HOME_ALL_MEDIA_TYPE)
        self.assertEqual(row.filters["media_types"], [MediaTypes.MOVIE.value])
        self.assertEqual(
            home_screen.serialize_settings_sections(self.user)[0]["rows"][0]["filters"][
                "media_types"
            ],
            [MediaTypes.MOVIE.value],
        )
        payload[0]["rows"][0]["filters"]["media_types"] = []
        home_screen.save_home_screen_configuration(self.user, json.dumps(payload))
        row = HomeScreenRow.objects.get(user=self.user, media_type=HOME_ALL_MEDIA_TYPE)
        self.assertEqual(row.filters["media_types"], [])
        payload[0]["rows"][0]["filters"]["media_types"] = MediaTypes.MOVIE.value
        with self.assertRaises(home_screen.HomeScreenValidationError):
            home_screen.save_home_screen_configuration(self.user, json.dumps(payload))
        for invalid_family in (
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
            MediaTypes.EPISODE.value,
            HOME_ALL_MEDIA_TYPE,
            "unknown",
        ):
            payload[0]["rows"][0]["filters"]["media_types"] = [invalid_family]
            with (
                self.subTest(invalid_family=invalid_family),
                self.assertRaises(home_screen.HomeScreenValidationError),
            ):
                home_screen.save_home_screen_configuration(
                    self.user, json.dumps(payload)
                )

    def test_legacy_all_media_row_without_selection_resolves_to_all_enabled_families(
        self,
    ):
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.GAME.value)
        HomeScreenRow.objects.create(
            user=self.user,
            media_type=HOME_ALL_MEDIA_TYPE,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={},
        )
        section = next(
            section
            for section in home_screen.serialize_settings_sections(self.user)
            if section["media_type"] == HOME_ALL_MEDIA_TYPE
        )
        self.assertEqual(
            section["rows"][0]["filters"]["media_types"],
            [MediaTypes.MOVIE.value, MediaTypes.GAME.value],
        )

    def test_all_media_rows_only_allow_library_query(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        for row_type in (
            HomeScreenRowTypeChoices.CUSTOM_LIST,
            HomeScreenRowTypeChoices.RECENTLY_UNRATED,
        ):
            payload = [
                {
                    "media_type": HOME_ALL_MEDIA_TYPE,
                    "rows": [{"row_type": row_type}],
                }
            ]
            with (
                self.subTest(row_type=row_type),
                self.assertRaises(home_screen.HomeScreenValidationError),
            ):
                home_screen.save_home_screen_configuration(
                    self.user, json.dumps(payload)
                )

    def _flat_library_row(self, media_type, title):
        return {
            "media_type": media_type,
            "row_type": HomeScreenRowTypeChoices.LIBRARY_QUERY,
            "custom_title": title,
            "sort_by": MediaSortChoices.TITLE,
            "direction": DirectionChoices.ASC,
            "filters": {},
        }

    def test_flat_rows_payload_saves_one_global_interleaved_order(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.TV.value)
        home_screen.save_home_screen_configuration(
            self.user,
            json.dumps(
                {
                    "rows": [
                        self._flat_library_row(MediaTypes.MOVIE.value, "First movie"),
                        self._flat_library_row(MediaTypes.TV.value, "TV row"),
                        self._flat_library_row(MediaTypes.MOVIE.value, "Second movie"),
                    ]
                }
            ),
        )

        saved = list(
            HomeScreenRow.objects.filter(user=self.user).order_by("position", "id")
        )
        self.assertEqual(
            [row.title for row in saved],
            ["First movie", "TV row", "Second movie"],
        )
        self.assertEqual([row.position for row in saved], [0, 1, 2])

        editor = home_screen.serialize_settings_editor(self.user)
        self.assertEqual(
            [row["media_type"] for row in editor["rows"]],
            [MediaTypes.MOVIE.value, MediaTypes.TV.value, MediaTypes.MOVIE.value],
        )

        # The Home manifest keeps the interleaving as consecutive runs, each
        # with its own key so the same media type can appear twice.
        manifest = home_screen.build_home_page_manifest(self.user)
        self.assertEqual(
            [(group["media_type"], len(group["rows"])) for group in manifest],
            [
                (MediaTypes.MOVIE.value, 1),
                (MediaTypes.TV.value, 1),
                (MediaTypes.MOVIE.value, 1),
            ],
        )
        self.assertEqual(len({group["key"] for group in manifest}), len(manifest))

    def test_removing_every_row_for_a_type_does_not_recreate_its_defaults(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.TV.value)
        home_screen.ensure_home_screen_rows(self.user)
        self.assertTrue(
            HomeScreenRow.objects.filter(
                user=self.user, media_type=MediaTypes.TV.value
            ).exists()
        )

        home_screen.save_home_screen_configuration(
            self.user,
            json.dumps(
                {"rows": [self._flat_library_row(MediaTypes.MOVIE.value, "Only movie")]}
            ),
        )

        self.assertFalse(
            HomeScreenRow.objects.filter(
                user=self.user, media_type=MediaTypes.TV.value
            ).exists()
        )
        home_screen.ensure_home_screen_rows(self.user)
        self.assertFalse(
            HomeScreenRow.objects.filter(
                user=self.user, media_type=MediaTypes.TV.value
            ).exists()
        )

    def test_legacy_sections_payload_flattens_into_the_global_order(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.TV.value)
        home_screen.save_home_screen_configuration(
            self.user,
            json.dumps(
                [
                    {
                        "media_type": MediaTypes.TV.value,
                        "rows": [
                            {
                                **self._flat_library_row(MediaTypes.TV.value, "TV first"),
                                "media_type": MediaTypes.TV.value,
                            }
                        ],
                    },
                    {
                        "media_type": MediaTypes.MOVIE.value,
                        "rows": [
                            {
                                **self._flat_library_row(
                                    MediaTypes.MOVIE.value, "Movie second"
                                ),
                                "media_type": MediaTypes.MOVIE.value,
                            }
                        ],
                    },
                ]
            ),
        )

        saved = list(
            HomeScreenRow.objects.filter(user=self.user).order_by("position", "id")
        )
        self.assertEqual([row.title for row in saved], ["TV first", "Movie second"])
        self.assertEqual([row.position for row in saved], [0, 1])

    def test_interleaved_rows_keep_the_media_type_headers_preference(self):
        """Headers stay on and repeat per run when types interleave (#2356)."""
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.TV.value)
        self.user.home_show_media_type_headers = True
        self.user.save(update_fields=["home_show_media_type_headers"])
        home_screen.save_home_screen_configuration(
            self.user,
            json.dumps(
                {
                    "rows": [
                        self._flat_library_row(MediaTypes.MOVIE.value, "Movie"),
                        self._flat_library_row(MediaTypes.TV.value, "TV"),
                        self._flat_library_row(MediaTypes.MOVIE.value, "Movie again"),
                    ]
                }
            ),
        )

        self.user.refresh_from_db()
        self.assertTrue(self.user.home_show_media_type_headers)
        manifest = home_screen.build_home_page_manifest(self.user)
        self.assertEqual(
            [group["label"] for group in manifest],
            ["Movies", "TV Shows", "Movies"],
        )

    def test_all_media_not_caught_up_requires_released_regular_episodes(self):
        def entry(title, media_type, *, progress=0, max_progress=None, breakdown=None):
            item = SimpleNamespace(
                title=title,
                media_type=media_type,
                library_media_type="",
            )
            media = SimpleNamespace(
                item=item,
                progress=progress,
                max_progress=max_progress,
                released_episode_breakdown=breakdown,
            )
            return home_screen.HomeRowEntry(item=item, media=media)

        entries = [
            entry("Specials only", MediaTypes.TV.value, breakdown={}),
            entry(
                "Caught up TV",
                MediaTypes.TV.value,
                progress=2,
                max_progress=2,
                breakdown={1: 2},
            ),
            entry(
                "Episode left TV",
                MediaTypes.TV.value,
                progress=1,
                max_progress=2,
                breakdown={1: 2},
            ),
            entry("Current Movie", MediaTypes.MOVIE.value, max_progress=1),
        ]

        values = FilterValues(progress="not_caught_up", progress_needs_released=True)
        result = [
            entry.item.title
            for entry in entries
            if _progress_predicate(SimpleNamespace(media=entry.media), values, None)
        ]

        self.assertEqual(result, ["Episode left TV", "Current Movie"])

    @staticmethod
    def _media_type_chips(response):
        """Return {type: {style, color}} for the media-type chips on the page.

        The card is React: the chip travels in each card's props, not in markup.
        """
        return {
            model["statusChip"]["type"]: {
                "style": model["statusChip"]["style"],
                "color": model["statusChip"]["color"],
            }
            for model in card_models(response.content)
            if model["statusChip"] and model["statusChip"]["kind"] == "media-type"
        }

    def test_all_media_in_progress_row_mixes_selected_families_and_has_no_url(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.GAME.value)
        movie_item = Item.objects.create(
            title="Current Movie",
            media_id="mixed-movie",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
        )
        Movie.objects.create(
            item=movie_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        game_item = Item.objects.create(
            title="Current Game",
            media_id="mixed-game",
            media_type=MediaTypes.GAME.value,
            source=Sources.IGDB.value,
        )
        Game.objects.create(
            item=game_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=HOME_ALL_MEDIA_TYPE,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={
                "status": [Status.IN_PROGRESS.value],
                "media_types": [MediaTypes.MOVIE.value],
            },
        )
        groups = home_screen.build_home_page_groups(
            self.user, items_limit=10, refresh_row_cache=True
        )
        mixed = next(
            group for group in groups if group["media_type"] == HOME_ALL_MEDIA_TYPE
        )
        self.assertEqual(mixed["rows"][0]["url"], "")
        self.assertEqual(
            [entry.item.title for entry in mixed["rows"][0]["items"]], ["Current Movie"]
        )
        build_home_page_groups(self.user, 14)  # the shell only inlines warm shelves
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("movie", self._media_type_chips(response))

    def test_all_media_row_supports_every_all_media_sort_and_progress_filter(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.GAME.value)
        movie_item = Item.objects.create(
            title="Mixed Movie",
            media_id="mixed-sort-movie",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
        )
        Movie.objects.create(
            item=movie_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        game_item = Item.objects.create(
            title="Mixed Game",
            media_id="mixed-sort-game",
            media_type=MediaTypes.GAME.value,
            source=Sources.IGDB.value,
        )
        Game.objects.create(
            item=game_item, user=self.user, status=Status.IN_PROGRESS.value
        )

        for choice in home_screen.get_allowed_sort_choices(
            HOME_ALL_MEDIA_TYPE, HomeScreenRowTypeChoices.LIBRARY_QUERY
        ):
            for progress in ("all", "not_caught_up"):
                with self.subTest(sort=choice["value"], progress=progress):
                    row = HomeScreenRow(
                        user=self.user,
                        media_type=HOME_ALL_MEDIA_TYPE,
                        row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
                        sort_by=choice["value"],
                        direction=DirectionChoices.ASC,
                        filters={
                            "status": [Status.IN_PROGRESS.value],
                            "progress": progress,
                        },
                    )
                    entries, total = home_screen._library_row_window(
                        self.user, row, 0, 10, seed=1
                    )
                    self.assertEqual(total, 2)
                    self.assertEqual(
                        {entry.item.title for entry in entries},
                        {"Mixed Movie", "Mixed Game"},
                    )

    def test_all_media_row_updates_when_a_media_type_is_disabled_in_the_sidebar(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.GAME.value)
        for media_type, model, source in (
            (MediaTypes.MOVIE.value, Movie, Sources.TMDB.value),
            (MediaTypes.GAME.value, Game, Sources.IGDB.value),
        ):
            item = Item.objects.create(
                title=f"Mixed {media_type}",
                media_id=f"sidebar-{media_type}",
                media_type=media_type,
                source=source,
            )
            model.objects.create(
                item=item, user=self.user, status=Status.IN_PROGRESS.value
            )
        HomeScreenRow.objects.create(
            user=self.user,
            media_type=HOME_ALL_MEDIA_TYPE,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": [Status.IN_PROGRESS.value]},
        )

        def mixed_titles():
            groups = home_screen.build_home_page_groups(self.user, items_limit=10)
            mixed = next(g for g in groups if g["media_type"] == HOME_ALL_MEDIA_TYPE)
            return {entry.item.title for entry in mixed["rows"][0]["items"]}

        self.assertEqual(mixed_titles(), {"Mixed movie", "Mixed game"})

        response = self.client.post(
            reverse("sidebar"),
            {
                "media_types_checkboxes": [MediaTypes.MOVIE.value],
                "sidebar_media_type_order": MediaTypes.MOVIE.value,
            },
        )

        self.assertRedirects(response, reverse("sidebar"))
        self.user.refresh_from_db()
        self.assertEqual(mixed_titles(), {"Mixed movie"})

    def test_all_media_row_polls_for_missing_music_artwork(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self._set_enabled_media_types(MediaTypes.MOVIE.value, MediaTypes.MUSIC.value)
        item = Item.objects.create(
            title="Mixed Track",
            media_id="mixed-track",
            media_type=MediaTypes.MUSIC.value,
            source=Sources.MANUAL.value,
            image=settings.IMG_NONE,
        )
        Music.objects.create(item=item, user=self.user, status=Status.IN_PROGRESS.value)
        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=HOME_ALL_MEDIA_TYPE,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": [Status.IN_PROGRESS.value]},
        )

        section = home_screen._build_row_section(
            self.user, row, HOME_ALL_MEDIA_TYPE, 10
        )

        self.assertTrue(section["poll_for_covers"])

    def test_all_media_in_progress_chip_uses_library_family_and_can_be_disabled(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self._set_enabled_media_types(
            MediaTypes.TV.value, MediaTypes.MOVIE.value, MediaTypes.ANIME.value
        )
        self.user.home_media_type_chips_enabled = True
        self.user.home_media_type_chip_style = "outline"
        self.user.home_media_type_chip_colors = {"anime": "#123ABC"}
        self.user.save(
            update_fields=[
                "home_media_type_chips_enabled",
                "home_media_type_chip_style",
                "home_media_type_chip_colors",
            ]
        )

        item = Item.objects.create(
            title="Grouped Anime",
            media_id="mixed-anime-tv-item",
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            source=Sources.TMDB.value,
            image="https://example.com/anime.jpg",
        )
        TV.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        HomeScreenRow.objects.create(
            user=self.user,
            media_type=HOME_ALL_MEDIA_TYPE,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": [Status.IN_PROGRESS.value]},
        )

        build_home_page_groups(self.user, 14)  # the shell only inlines warm shelves
        response = self.client.get(reverse("home"))

        chips = self._media_type_chips(response)
        self.assertEqual(chips.get("anime"), {"style": "outline", "color": "#123ABC"})

        self.user.home_media_type_chips_enabled = False
        self.user.save(update_fields=["home_media_type_chips_enabled"])
        cache.clear()
        response = self.client.get(reverse("home"))
        self.assertNotIn("anime", self._media_type_chips(response))

    def test_home_screen_get_only_serializes_enabled_media_types(self):
        self._set_enabled_media_types(MediaTypes.TV.value, MediaTypes.MOVIE.value)

        response = self.client.get(reverse("home_screen"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "users/home_screen.html")

        sections = self._props_sections(response.context["home_screen_props"])
        # A disabled Season isn't offered as a configurable section here.
        self.assertEqual(
            [section["media_type"] for section in sections],
            [HOME_ALL_MEDIA_TYPE, "tv", "movie"],
        )
        self.assertEqual(sections[0]["rows"], [])
        self.assertContains(response, "Home Screen")
        # The shared React editor mounts here; the browser tests cover its controls.
        self.assertContains(response, "data-home-screen-root")
        self.assertContains(response, 'id="home-screen-props"')
        self.assertContains(response, "data-home-screen-form")
        self.assertContains(response, "sortablejs-1.15.3.min.js")
        self.assertNotContains(response, "cdn.jsdelivr.net/npm/sortablejs")
        self.assertNotIn("icon_svg", sections[0])
        self.assertEqual(
            response.context["home_screen_props"]["labels"]["addRow"], "Add Row"
        )

    def test_home_screen_manages_media_type_label_appearance(self):
        self._set_enabled_media_types(
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
            MediaTypes.BOOK.value,
        )
        self.user.home_media_type_chip_colors = {
            "movie": "#123ABC",
            "podcast": "#112233",
        }
        self.user.save(update_fields=["home_media_type_chip_colors"])

        response = self.client.get(reverse("home_screen"))

        sections = self._props_sections(response.context["home_screen_props"])
        movie_section = next(
            section
            for section in sections
            if section["media_type"] == MediaTypes.MOVIE.value
        )
        self.assertEqual(movie_section["media_type_chip_color"], "#123ABC")
        self.assertEqual(
            response.context["home_screen_props"]["mediaTypeChipStyle"],
            self.user.home_media_type_chip_style,
        )

        response = self.client.post(
            reverse("home_screen"),
            {
                "home_screen_sections": json.dumps(sections),
                "home_media_type_chips_present": "1",
                "home_media_type_chips_enabled": "0",
                "home_media_type_chip_style": "outline",
                "home_media_type_chip_color_movie": "#456def",
                "home_media_type_chip_color_anime": "#ABCDEF",
                "home_media_type_chip_color_book": "javascript:alert(1)",
                "home_media_type_chip_color_unknown": "#654321",
            },
        )

        self.assertRedirects(response, reverse("home_screen"))
        self.user.refresh_from_db()
        self.assertFalse(self.user.home_media_type_chips_enabled)
        self.assertEqual(self.user.home_media_type_chip_style, "outline")
        self.assertEqual(
            self.user.home_media_type_chip_colors,
            {
                "movie": "#456DEF",
                "anime": "#ABCDEF",
                "podcast": "#112233",
            },
        )

    def test_home_rows_progress_filter_ignores_dropped_tv_seasons(self):
        """Home not-caught-up rows should ignore dropped TV seasons."""
        self._set_enabled_media_types(MediaTypes.TV.value)

        dropped_caught_up_item = Item.objects.create(
            title="Dropped Seasons Caught Up",
            media_id="home-tv-dropped-caught-up",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/tv-caught-up.jpg",
        )
        dropped_caught_up_tv = TV.objects.create(
            item=dropped_caught_up_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        still_in_progress_item = Item.objects.create(
            title="Still In Progress TV",
            media_id="home-tv-still-in-progress",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/tv-in-progress.jpg",
        )
        still_in_progress_tv = TV.objects.create(
            item=still_in_progress_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        now = timezone.now()
        for tv, title, season_configs in (
            (
                dropped_caught_up_tv,
                "Dropped Seasons Caught Up",
                [
                    {
                        "season_number": 1,
                        "status": Status.DROPPED.value,
                        "released_episodes": 2,
                        "watched_episodes": 0,
                    },
                    {
                        "season_number": 2,
                        "status": Status.DROPPED.value,
                        "released_episodes": 2,
                        "watched_episodes": 0,
                    },
                    {
                        "season_number": 3,
                        "status": Status.COMPLETED.value,
                        "released_episodes": 3,
                        "watched_episodes": 3,
                    },
                    {
                        "season_number": 4,
                        "status": Status.IN_PROGRESS.value,
                        "released_episodes": 2,
                        "watched_episodes": 2,
                    },
                ],
            ),
            (
                still_in_progress_tv,
                "Still In Progress TV",
                [
                    {
                        "season_number": 1,
                        "status": Status.IN_PROGRESS.value,
                        "released_episodes": 3,
                        "watched_episodes": 1,
                    },
                ],
            ),
        ):
            for season_config in season_configs:
                season_number = season_config["season_number"]
                season_item = Item.objects.create(
                    media_id=tv.item.media_id,
                    source=Sources.TMDB.value,
                    media_type=MediaTypes.SEASON.value,
                    title=f"{title} Season {season_number}",
                    image="https://example.com/tv-season.jpg",
                    season_number=season_number,
                )
                season = Season.objects.create(
                    item=season_item,
                    user=self.user,
                    related_tv=tv,
                    status=season_config["status"],
                )

                for episode_number in range(1, season_config["released_episodes"] + 1):
                    episode_item = Item.objects.create(
                        media_id=tv.item.media_id,
                        source=Sources.TMDB.value,
                        media_type=MediaTypes.EPISODE.value,
                        title=f"{title} S{season_number:02d}E{episode_number:02d}",
                        image="https://example.com/tv-episode.jpg",
                        season_number=season_number,
                        episode_number=episode_number,
                        release_datetime=now - timedelta(days=episode_number),
                    )
                    if episode_number <= season_config["watched_episodes"]:
                        Episode.objects.create(
                            item=episode_item,
                            related_season=season,
                            end_date=now - timedelta(days=episode_number),
                        )

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.TV.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={
                "status": Status.IN_PROGRESS.value,
                "progress": "not_caught_up",
            },
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["rows"]), 1)
        self.assertEqual(
            [entry.item.title for entry in groups[0]["rows"][0]["items"]],
            ["Still In Progress TV"],
        )

    def test_home_tv_row_with_status_all_ignores_collected_episode_items(self):
        """A TV row with status "all" shouldn't crash on collected-but-untracked episodes.

        Episodes tracked under a plain TV show carry `library_media_type="tv"`. A
        row's "status: all" library query falls back to including collection-only
        items, whose lookup matched those episode items directly by
        `library_media_type` even though the Episode model has no `user` field,
        crashing the whole home page with a 500 (issue #397).
        """
        self._set_enabled_media_types(MediaTypes.TV.value)

        tv_item = Item.objects.create(
            media_id="home-tv-episode-tracked",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Episode Tracked Show",
            image="https://example.com/tv-show.jpg",
        )
        TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        untracked_episode_item = Item.objects.create(
            media_id="home-tv-episode-tracked-untracked",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            library_media_type=MediaTypes.TV.value,
            title="Untracked Episode",
            image="https://example.com/tv-episode.jpg",
        )
        CollectionEntry.objects.create(user=self.user, item=untracked_episode_item)

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.TV.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": "all", "progress": "all"},
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["rows"]), 1)
        self.assertEqual(
            [entry.item.title for entry in groups[0]["rows"][0]["items"]],
            ["Episode Tracked Show"],
        )

    @patch("app.models.providers.services.get_media_metadata")
    def test_home_in_progress_row_preserves_caught_up_in_progress_seasons(
        self,
        mock_get_metadata,
    ):
        """Home should preserve in-progress status for caught-up season rows."""
        self._set_enabled_media_types(MediaTypes.SEASON.value)

        stale_season_item = Item.objects.create(
            title="Home Completed Season 1",
            media_id="home-season-stale-complete",
            media_type=MediaTypes.SEASON.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-season-complete.jpg",
            season_number=1,
        )
        stale_tv_item = Item.objects.create(
            title="Home Completed Show",
            media_id="home-season-stale-complete",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-season-complete.jpg",
        )
        stale_tv = TV.objects.create(
            item=stale_tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        stale_season = Season.objects.create(
            item=stale_season_item,
            user=self.user,
            related_tv=stale_tv,
            status=Status.IN_PROGRESS.value,
        )

        active_season_item = Item.objects.create(
            title="Home Active Season 1",
            media_id="home-season-active",
            media_type=MediaTypes.SEASON.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-season-active.jpg",
            season_number=1,
        )
        active_tv_item = Item.objects.create(
            title="Home Active Show",
            media_id="home-season-active",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-season-active.jpg",
        )
        active_tv = TV.objects.create(
            item=active_tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        active_season = Season.objects.create(
            item=active_season_item,
            user=self.user,
            related_tv=active_tv,
            status=Status.IN_PROGRESS.value,
        )

        now = timezone.now()
        for episode_number in range(1, 4):
            stale_episode_item = Item.objects.create(
                media_id=stale_season_item.media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Home Completed Season S01E{episode_number:02d}",
                image="https://example.com/home-season-episode.jpg",
                season_number=1,
                episode_number=episode_number,
                release_datetime=now - timedelta(days=episode_number),
            )
            Episode.objects.create(
                item=stale_episode_item,
                related_season=stale_season,
                end_date=now - timedelta(days=episode_number),
            )

            active_episode_item = Item.objects.create(
                media_id=active_season_item.media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Home Active Season S01E{episode_number:02d}",
                image="https://example.com/home-active-episode.jpg",
                season_number=1,
                episode_number=episode_number,
                release_datetime=now - timedelta(days=episode_number),
            )
            if episode_number == 1:
                Episode.objects.create(
                    item=active_episode_item,
                    related_season=active_season,
                    end_date=now - timedelta(days=episode_number),
                )

        mock_get_metadata.return_value = {"max_progress": 3}

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": Status.IN_PROGRESS.value},
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        self.assertEqual(
            [entry.item.title for entry in groups[0]["rows"][0]["items"]],
            ["Home Active Season 1", "Home Completed Season 1"],
        )
        stale_season.refresh_from_db()
        self.assertEqual(stale_season.status, Status.IN_PROGRESS.value)

    @patch("app.models.providers.services.get_media_metadata")
    def test_home_in_progress_row_shows_seasons_being_rewatched(
        self,
        mock_get_metadata,
    ):
        """A fully watched season with a repeat play is a rewatch, not stale."""
        self._set_enabled_media_types(MediaTypes.SEASON.value)

        season_item = Item.objects.create(
            title="Home Rewatched Season 1",
            media_id="home-season-rewatch",
            media_type=MediaTypes.SEASON.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-season-rewatch.jpg",
            season_number=1,
        )
        tv_item = Item.objects.create(
            title="Home Rewatched Show",
            media_id="home-season-rewatch",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-season-rewatch.jpg",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )

        now = timezone.now()
        episode_items = []
        for episode_number in range(1, 4):
            episode_item = Item.objects.create(
                media_id=season_item.media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Home Rewatched Season S01E{episode_number:02d}",
                image="https://example.com/home-season-episode.jpg",
                season_number=1,
                episode_number=episode_number,
                release_datetime=now - timedelta(days=episode_number),
            )
            episode_items.append(episode_item)
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=now - timedelta(days=episode_number),
            )

        mock_get_metadata.return_value = {"max_progress": 3}

        # A repeat play only counts as a rewatch once a pass is deliberately
        # reopened (issue #929) - historical repeat plays alone must not
        # keep a season stuck In Progress.
        season.start_rewatch()

        # The rewatch itself: episode 1 played a second time.
        Episode.objects.create(
            item=episode_items[0],
            related_season=season,
            end_date=now,
        )

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": Status.IN_PROGRESS.value},
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        titles = [
            entry.item.title
            for group in groups
            for row in group["rows"]
            for entry in row["items"]
        ]
        self.assertEqual(titles, ["Home Rewatched Season 1"])

    def test_library_row_status_all_includes_collected_untracked_items(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)

        tracked_item = Item.objects.create(
            title="Home Library Tracked Movie",
            media_id="home-library-tracked-movie",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-library-tracked.jpg",
        )
        Movie.objects.create(
            item=tracked_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=0,
        )

        untracked_item = Item.objects.create(
            title="Home Library Untracked Movie",
            media_id="home-library-untracked-movie",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-library-untracked.jpg",
        )
        CollectionEntry.objects.create(
            user=self.user,
            item=untracked_item,
            media_type="digital",
        )

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": "all"},
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        self.assertEqual(
            [entry.item.title for entry in groups[0]["rows"][0]["items"]],
            [
                "Home Library Tracked Movie",
                "Home Library Untracked Movie",
            ],
        )

    def test_library_row_lists_in_progress_videos(self):
        # Home rows are cached per user id, which every test reuses.
        cache.clear()
        self._set_enabled_media_types(MediaTypes.VIDEO.value)

        item = Item.objects.create(
            title="Home Video",
            media_id="home-video",
            media_type=MediaTypes.VIDEO.value,
            source=Sources.YOUTUBE.value,
            image="https://example.com/home-video.jpg",
        )
        Video.objects.create(item=item, user=self.user, status=Status.IN_PROGRESS.value)
        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.VIDEO.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": Status.IN_PROGRESS.value},
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        self.assertEqual(
            [entry.item.title for entry in groups[0]["rows"][0]["items"]],
            ["Home Video"],
        )
        self.assertTrue(groups[0]["rows"][0]["video_landscape"])

    def test_empty_library_query_rows_build_quickly_on_cold_cache(self):
        """Regression test for #621: empty rows must not stall the home page.

        Mirrors the issue's repro (enable several default media-type rows,
        clear the cache, load the home page) but also stresses the
        collection-only-untracked resolution path with a "status: all" row
        and a sizeable CollectionEntry table across *other* media types, so
        an unscoped/per-row-repeated collection scan would show up as
        elapsed time here.
        """
        enabled_media_types = [
            MediaTypes.MOVIE.value,
            MediaTypes.TV.value,
            MediaTypes.GAME.value,
            MediaTypes.BOOK.value,
            MediaTypes.MANGA.value,
        ]
        self._set_enabled_media_types(*enabled_media_types)

        # A sizeable collection in media types unrelated to the empty rows,
        # so any unscoped CollectionEntry scan has real work to do.
        for index in range(200):
            collected_item = Item.objects.create(
                title=f"Collected Anime {index}",
                media_id=f"home-cold-cache-collected-{index}",
                media_type=MediaTypes.ANIME.value,
                source=Sources.TMDB.value,
                image="https://example.com/collected.jpg",
            )
            CollectionEntry.objects.create(user=self.user, item=collected_item)

        for media_type in enabled_media_types:
            HomeScreenRow.objects.create(
                user=self.user,
                media_type=media_type,
                position=0,
                enabled=True,
                row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
                sort_by=MediaSortChoices.TITLE,
                direction=DirectionChoices.ASC,
                filters={"status": "all"},
            )

        start = time.perf_counter()
        groups = home_screen.build_home_page_groups(self.user, items_limit=10)
        elapsed = time.perf_counter() - start

        self.assertEqual(groups, [])
        self.assertLess(
            elapsed,
            2.0,
            f"Building only-empty home rows took {elapsed:.2f}s, "
            "which would 504 the home page after a cache clear (#621).",
        )

    def test_library_query_rows_do_not_scan_the_collection_in_python(self):
        """Collection-only items are found in SQL, never by a CollectionEntry scan.

        Rows with an empty status filter include items the user collected but
        never tracked. That used to load the user's whole collection once per
        request (#621); the library-query engine now reads it in SQL.
        """
        enabled_media_types = [
            MediaTypes.MOVIE.value,
            MediaTypes.TV.value,
            MediaTypes.GAME.value,
        ]
        self._set_enabled_media_types(*enabled_media_types)
        for media_type in enabled_media_types:
            HomeScreenRow.objects.create(
                user=self.user,
                media_type=media_type,
                position=0,
                enabled=True,
                row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
                sort_by=MediaSortChoices.TITLE,
                direction=DirectionChoices.ASC,
                filters={"status": "all"},
            )

        with patch(
            "lists.smart_rules._collection_filter_context",
            wraps=smart_rules._collection_filter_context,
        ) as spy:
            home_screen.build_home_page_groups(self.user, items_limit=10)

        self.assertEqual(
            spy.call_count,
            0,
            f"Expected no Python CollectionEntry scan, got {spy.call_count} "
            f"across {len(enabled_media_types)} rows.",
        )

    def test_cached_row_section_skips_rebuild_after_empty_sentinel(self):
        """A warm empty-row cache hit must not re-invoke the row builder."""
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": [Status.IN_PROGRESS.value]},
        )

        first = home_screen._cached_row_section(
            self.user,
            row,
            MediaTypes.MOVIE.value,
            items_limit=10,
        )
        self.assertIsNone(first)

        with patch.object(
            home_screen,
            "_build_row_section",
            side_effect=AssertionError("row builder should not run on a warm hit"),
        ):
            second = home_screen._cached_row_section(
                self.user,
                row,
                MediaTypes.MOVIE.value,
                items_limit=10,
            )

        self.assertIsNone(second)

    def test_home_progress_filter_excludes_collected_untracked_items(self):
        self._set_enabled_media_types(MediaTypes.TV.value)

        tracked_item = Item.objects.create(
            title="Home Progress Tracked TV",
            media_id="home-progress-tracked-tv",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-progress-tracked.jpg",
        )
        tracked_tv = TV.objects.create(
            item=tracked_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        tracked_season_item = Item.objects.create(
            media_id=tracked_item.media_id,
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Home Progress Tracked TV Season 1",
            image="https://example.com/home-progress-season.jpg",
            season_number=1,
        )
        tracked_season = Season.objects.create(
            item=tracked_season_item,
            user=self.user,
            related_tv=tracked_tv,
            status=Status.IN_PROGRESS.value,
        )
        for episode_number in range(1, 4):
            episode_item = Item.objects.create(
                media_id=tracked_item.media_id,
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Home Progress Tracked TV Episode {episode_number}",
                image="https://example.com/home-progress-episode.jpg",
                season_number=1,
                episode_number=episode_number,
                release_datetime=timezone.now() - timedelta(days=episode_number),
            )
            if episode_number == 1:
                Episode.objects.create(
                    item=episode_item,
                    related_season=tracked_season,
                    end_date=timezone.now() - timedelta(days=episode_number),
                )

        Item.objects.create(
            title="Home Progress Untracked TV",
            media_id="home-progress-untracked-tv",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/home-progress-untracked.jpg",
        )
        untracked_episode = Item.objects.create(
            media_id="home-progress-untracked-tv",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Home Progress Untracked TV Episode 1",
            image="https://example.com/home-progress-untracked-ep.jpg",
            season_number=1,
            episode_number=1,
        )
        CollectionEntry.objects.create(
            user=self.user,
            item=untracked_episode,
            media_type="digital",
        )

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.TV.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": "all", "progress": "not_caught_up"},
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        self.assertEqual(
            [entry.item.title for entry in groups[0]["rows"][0]["items"]],
            ["Home Progress Tracked TV"],
        )

    def test_home_rows_support_multi_status_and_tag_filters(self):
        """Home rows use OR status matching and mode-aware tag matching."""
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        both_item = Item.objects.create(
            title="Home Action Comedy",
            media_id="home-multi-1",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
        )
        action_item = Item.objects.create(
            title="Home Action",
            media_id="home-multi-2",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
        )
        comedy_item = Item.objects.create(
            title="Home Comedy",
            media_id="home-multi-3",
            media_type=MediaTypes.MOVIE.value,
            source=Sources.TMDB.value,
        )
        Movie.objects.create(
            item=both_item, user=self.user, status=Status.COMPLETED.value
        )
        Movie.objects.create(
            item=action_item, user=self.user, status=Status.DROPPED.value
        )
        Movie.objects.create(
            item=comedy_item, user=self.user, status=Status.COMPLETED.value
        )
        action_tag = Tag.objects.create(user=self.user, name="Action")
        comedy_tag = Tag.objects.create(user=self.user, name="Comedy")
        ItemTag.objects.create(item=both_item, tag=action_tag)
        ItemTag.objects.create(item=both_item, tag=comedy_tag)
        ItemTag.objects.create(item=action_item, tag=action_tag)
        ItemTag.objects.create(item=comedy_item, tag=comedy_tag)

        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={
                "status": [Status.COMPLETED.value, Status.DROPPED.value],
                "tag": ["Action", "Comedy"],
                "tag_mode": "and",
            },
        )

        entries = home_screen._library_row_window(self.user, row, 0, 1000, seed=0)[0]

        self.assertEqual(
            [entry.item.title for entry in entries], ["Home Action Comedy"]
        )

    def test_library_query_entries_track_falls_back_to_album_cover(self):
        """Issue #974: Home's music track row should fall back to the album's
        cover when the track's own Item.image is stale/missing, matching History.
        """
        self._set_enabled_media_types(MediaTypes.MUSIC.value)
        artist = Artist.objects.create(name="Home Fallback Artist")
        album_image = "http://example.com/home-fallback-album.jpg"
        album = Album.objects.create(
            title="Home Fallback Album", artist=artist, image=album_image
        )
        item = Item.objects.create(
            media_id="home-fallback-track-1",
            source=Sources.MUSICBRAINZ.value,
            media_type=MediaTypes.MUSIC.value,
            title="Home Fallback Track",
            image=settings.IMG_NONE,
        )
        Music.objects.create(
            item=item,
            user=self.user,
            artist=artist,
            album=album,
            status=Status.COMPLETED.value,
            progress=1,
        )
        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.MUSIC.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"subview": "tracks", "status": [Status.COMPLETED.value]},
        )

        entries = home_screen._library_row_window(self.user, row, 0, 1000, seed=0)[0]

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].media.card_image_override, album_image)
        self.assertEqual(entries[0].media.card_image_source, "fallback")

    def test_home_screen_settings_do_not_expose_no_status_option(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)

        response = self.client.get(
            reverse("home_screen_filter_fields"),
            {"media_type": MediaTypes.MOVIE.value},
        )

        self.assertEqual(response.status_code, 200)
        filter_fields = response.json()["filter_fields"]
        status_field = next(
            field for field in filter_fields if field["key"] == "status"
        )
        self.assertNotIn(
            "no_status",
            [option["value"] for option in status_field["options"]],
        )

    def test_home_screen_filter_fields_rejects_disabled_media_type(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)

        response = self.client.get(
            reverse("home_screen_filter_fields"),
            {"media_type": MediaTypes.TV.value},
        )

        self.assertEqual(response.status_code, 404)

    def test_home_screen_get_omits_filter_fields(self):
        """Filter fields are fetched lazily per section, not baked into the GET."""
        self._set_enabled_media_types(MediaTypes.MOVIE.value)

        response = self.client.get(reverse("home_screen"))

        sections = self._props_sections(response.context["home_screen_props"])
        movie_section = next(
            section
            for section in sections
            if section["media_type"] == MediaTypes.MOVIE.value
        )
        self.assertEqual(movie_section["filter_fields"], [])

    def test_all_media_filter_choices_only_query_tags_not_library_facets(self):
        cache.clear()
        self.addCleanup(cache.clear)
        Tag.objects.create(user=self.user, name="Favorite")
        with (
            patch.object(smart_rules, "build_rule_filter_data", side_effect=AssertionError("All Media scanned library facets")),
            self.assertNumQueries(1),
        ):
            fields = home_screen.serialize_settings_filter_fields(self.user, HOME_ALL_MEDIA_TYPE)
        fields = {field["key"]: field for field in fields}
        self.assertEqual(set(fields), {"media_types", "status", "progress", "rating", "collection", "release", "tag"})
        self.assertEqual(fields["tag"]["options"], [{"value": "Favorite", "label": "Favorite"}])
        tv = next(option for option in fields["media_types"]["options"] if option["value"] == "tv")
        self.assertEqual([choice["value"] for choice in tv["subviews"]], ["shows", "seasons", "episodes"])

    def test_home_filter_fields_include_collected_only_untracked_authors(self):
        self._set_enabled_media_types(MediaTypes.BOOK.value)
        untracked_book = Item.objects.create(
            title="Home Untracked Author Book",
            media_id="home-untracked-author-book",
            media_type=MediaTypes.BOOK.value,
            source=Sources.OPENLIBRARY.value,
            image="https://example.com/home-untracked-author-book.jpg",
            authors=["Author Only In Collection"],
        )
        CollectionEntry.objects.create(
            user=self.user,
            item=untracked_book,
            media_type="audiobook",
        )

        filter_fields = home_screen.build_filter_field_data(
            self.user,
            MediaTypes.BOOK.value,
        )
        author_field = next(
            field for field in filter_fields if field["key"] == "author"
        )
        self.assertIn(
            {
                "value": "Author Only In Collection",
                "label": "Author Only In Collection",
            },
            author_field["options"],
        )

    def test_planning_library_row_excludes_duplicate_item_with_newer_in_progress_status(
        self,
    ):
        self._set_enabled_media_types(MediaTypes.GAME.value)
        stale_planning_item = Item.objects.create(
            title="Multi-Session Game",
            media_id="multi-session-game",
            media_type=MediaTypes.GAME.value,
            source=Sources.IGDB.value,
            image="https://example.com/game.jpg",
        )
        visible_planning_item = Item.objects.create(
            title="Planning Only Game",
            media_id="planning-only-game",
            media_type=MediaTypes.GAME.value,
            source=Sources.IGDB.value,
            image="https://example.com/planning-game.jpg",
        )
        planning_game = Game.objects.create(
            item=stale_planning_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        in_progress_game = Game.objects.create(
            item=stale_planning_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=30,
        )
        visible_planning_game = Game.objects.create(
            item=visible_planning_item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        now = timezone.now()
        Game.objects.filter(id=planning_game.id).update(
            created_at=now - timedelta(days=1),
        )
        Game.objects.filter(id=in_progress_game.id).update(created_at=now)
        Game.objects.filter(id=visible_planning_game.id).update(
            created_at=now - timedelta(days=2)
        )

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.GAME.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": Status.PLANNING.value},
        )

        groups = home_screen.build_home_page_groups(self.user, items_limit=10)

        row_items = groups[0]["rows"][0]["items"]
        self.assertEqual(len(row_items), 1)
        self.assertEqual(row_items[0].item.id, visible_planning_item.id)
        self.assertEqual(row_items[0].media.id, visible_planning_game.id)
        self.assertEqual(row_items[0].media.status, Status.PLANNING.value)
        self.assertEqual(
            getattr(row_items[0].media, "aggregated_status", row_items[0].media.status),
            Status.PLANNING.value,
        )

    def test_home_screen_get_seeds_default_rows_for_show_libraries(self):
        self._set_enabled_media_types(
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
            MediaTypes.MOVIE.value,
            MediaTypes.ANIME.value,
        )

        response = self.client.get(reverse("home_screen"))

        sections = {
            section["media_type"]: section
            for section in self._props_sections(response.context["home_screen_props"])
        }
        self.assertEqual(len(sections[MediaTypes.TV.value]["rows"]), 1)
        self.assertEqual(len(sections[MediaTypes.ANIME.value]["rows"]), 1)
        self.assertEqual(len(sections[MediaTypes.SEASON.value]["rows"]), 1)
        self.assertEqual(
            sections[MediaTypes.SEASON.value]["rows"][0]["sort_by"],
            HomeSortChoices.UPCOMING,
        )
        self.assertEqual(len(sections[MediaTypes.MOVIE.value]["rows"]), 1)
        self.assertEqual(
            sections[MediaTypes.MOVIE.value]["rows"][0]["sort_by"],
            HomeSortChoices.RECENT,
        )
        self.assertEqual(
            sections[MediaTypes.TV.value]["rows"][0]["sort_by"],
            MediaSortChoices.NEXT_EPISODE_AIR_DATE,
        )
        self.assertEqual(
            sections[MediaTypes.TV.value]["rows"][0]["direction"],
            DirectionChoices.DESC,
        )
        self.assertEqual(
            sections[MediaTypes.TV.value]["rows"][0]["filters"]["status"],
            [Status.IN_PROGRESS.value],
        )
        self.assertEqual(
            sections[MediaTypes.TV.value]["rows"][0]["filters"]["progress"],
            "not_caught_up",
        )
        self.assertEqual(
            sections[MediaTypes.TV.value]["rows"][0]["title"],
            "In Progress • Not Caught Up",
        )
        self.assertEqual(
            sections[MediaTypes.TV.value]["rows"][0]["summary"],
            "Sorted by Episode Air Date • Descending",
        )
        self.assertEqual(
            sections[MediaTypes.ANIME.value]["rows"][0]["sort_by"],
            MediaSortChoices.NEXT_EPISODE_AIR_DATE,
        )
        self.assertEqual(
            sections[MediaTypes.ANIME.value]["rows"][0]["direction"],
            DirectionChoices.DESC,
        )
        self.assertEqual(
            sections[MediaTypes.ANIME.value]["rows"][0]["filters"]["progress"],
            "not_caught_up",
        )
        self.assertIn(
            {
                "value": MediaSortChoices.NEXT_EPISODE_AIR_DATE,
                "label": "Episode Air Date",
            },
            sections[MediaTypes.TV.value]["sort_choices"][
                HomeScreenRowTypeChoices.LIBRARY_QUERY
            ],
        )
        self.assertFalse(
            HomeScreenRow.objects.filter(
                user=self.user,
                row_type=HomeScreenRowTypeChoices.RECENTLY_UNRATED,
            ).exists(),
        )

    def test_home_screen_get_omits_smart_list_only_filter_keys(self):
        self._set_enabled_media_types(MediaTypes.TV.value)

        response = self.client.get(reverse("home_screen"))

        sections = {
            section["media_type"]: section
            for section in self._props_sections(response.context["home_screen_props"])
        }
        tv_filters = sections[MediaTypes.TV.value]["rows"][0]["filters"]
        for key in (
            "completed_date_within_unit",
            "completed_date_from",
            "completed_date_to",
            "completed_date_within",
            "release_date_from",
            "rating_min",
            "rating_max",
            "sort",
            "list",
        ):
            self.assertNotIn(key, tv_filters)

    def test_home_screen_post_round_trips_seeded_filters_without_error(self):
        """Regression test for #1177: saving unmodified seeded filters must not
        fail with e.g. "Filter 'completed_date_within_unit' is not available".
        """
        self._set_enabled_media_types(MediaTypes.TV.value)

        get_response = self.client.get(reverse("home_screen"))
        sections = {
            section["media_type"]: section
            for section in self._props_sections(get_response.context["home_screen_props"])
        }
        tv_row = sections[MediaTypes.TV.value]["rows"][0]

        payload = [
            {
                "media_type": MediaTypes.TV.value,
                "rows": [
                    {
                        "enabled": True,
                        "row_type": HomeScreenRowTypeChoices.LIBRARY_QUERY,
                        "sort_by": tv_row["sort_by"],
                        "direction": tv_row["direction"],
                        "filters": tv_row["filters"],
                    },
                ],
            },
        ]

        response = self.client.post(
            reverse("home_screen"),
            {"home_screen_sections": json.dumps(payload)},
        )

        self.assertRedirects(response, reverse("home_screen"))
        messages = list(get_messages(response.wsgi_request))
        self.assertEqual(len(messages), 1)
        self.assertIn("updated successfully", str(messages[0]))
        self.assertTrue(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.TV.value,
                row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            ).exists(),
        )

    def test_video_rows_round_trip_when_saving_home_settings(self):
        self._set_enabled_media_types(MediaTypes.VIDEO.value, MediaTypes.TV.value)
        response = self.client.get(reverse("home_screen"))
        sections = self._props_sections(response.context["home_screen_props"])
        video_section = next(section for section in sections if section["media_type"] == "video")
        self.assertTrue(video_section["rows"])
        self.assertIn("status", video_section["rows"][0]["filters"])
        all_section = next(section for section in sections if section["media_type"] == "all")
        all_section["rows"].append({"row_type": "up_next"})
        response = self.client.post(reverse("home_screen"), {"home_screen_sections": json.dumps(sections)})
        self.assertRedirects(response, reverse("home_screen"))
        messages = list(get_messages(response.wsgi_request))
        self.assertTrue(any("updated successfully" in str(message) for message in messages), messages)
        self.assertTrue(HomeScreenRow.objects.filter(user=self.user, media_type="video", row_type="library_query").exists())
        fields = home_screen.serialize_settings_filter_fields(self.user, MediaTypes.VIDEO.value)
        self.assertIn("status", {field["key"] for field in fields})
        self.assertNotIn("provider", {field["key"] for field in fields})

    def test_up_next_hide_caught_up_round_trips(self):
        self._set_enabled_media_types(MediaTypes.TV.value)
        response = self.client.get(reverse("home_screen"))
        sections = self._props_sections(response.context["home_screen_props"])
        all_section = next(section for section in sections if section["media_type"] == "all")
        all_section["rows"].append({"row_type": "up_next", "hide_caught_up": True})
        self.client.post(reverse("home_screen"), {"home_screen_sections": json.dumps(sections)})
        row = HomeScreenRow.objects.get(user=self.user, row_type="up_next")
        self.assertEqual(row.filters, {"hide_caught_up": True})
        response = self.client.get(reverse("home_screen"))
        sections = self._props_sections(response.context["home_screen_props"])
        saved = next(
            row
            for section in sections
            for row in section["rows"]
            if row["row_type"] == "up_next"
        )
        self.assertIs(saved["hide_caught_up"], True)
        self.assertNotIn("hide_caught_up", saved["filters"])

    def test_home_screen_get_upgrades_legacy_seeded_defaults(self):
        self._set_enabled_media_types(
            MediaTypes.SEASON.value,
            MediaTypes.MOVIE.value,
        )
        default_filters = {
            "status": Status.IN_PROGRESS.value,
            "rating": "all",
            "collection": "all",
            "genre": "",
            "year": "",
            "release": "all",
            "source": "",
            "language": "",
            "country": "",
            "platform": "",
            "origin": "",
            "format": "",
            "author": "",
            "tag": "",
            "tag_exclude": "",
        }
        for position, row_type in enumerate(
            [
                HomeScreenRowTypeChoices.LIBRARY_QUERY,
                HomeScreenRowTypeChoices.RECENTLY_UNRATED,
            ],
        ):
            HomeScreenRow.objects.create(
                user=self.user,
                media_type=MediaTypes.SEASON.value,
                position=position,
                enabled=True,
                row_type=row_type,
                sort_by=HomeSortChoices.UPCOMING
                if row_type == HomeScreenRowTypeChoices.LIBRARY_QUERY
                else HomeSortChoices.RECENT,
                direction="asc"
                if row_type == HomeScreenRowTypeChoices.LIBRARY_QUERY
                else "desc",
                filters=default_filters
                if row_type == HomeScreenRowTypeChoices.LIBRARY_QUERY
                else {},
            )
            HomeScreenRow.objects.create(
                user=self.user,
                media_type=MediaTypes.MOVIE.value,
                position=position,
                enabled=True,
                row_type=row_type,
                sort_by=HomeSortChoices.UPCOMING
                if row_type == HomeScreenRowTypeChoices.LIBRARY_QUERY
                else HomeSortChoices.RECENT,
                direction="asc"
                if row_type == HomeScreenRowTypeChoices.LIBRARY_QUERY
                else "desc",
                filters=default_filters
                if row_type == HomeScreenRowTypeChoices.LIBRARY_QUERY
                else {},
            )

        response = self.client.get(reverse("home_screen"))

        self.assertEqual(response.status_code, 200)
        rows = list(
            HomeScreenRow.objects.filter(user=self.user).order_by(
                "media_type", "position", "id"
            ),
        )
        self.assertEqual(
            [(row.media_type, row.row_type, row.sort_by) for row in rows],
            [
                (
                    MediaTypes.MOVIE.value,
                    HomeScreenRowTypeChoices.LIBRARY_QUERY,
                    HomeSortChoices.RECENT,
                ),
                (
                    MediaTypes.SEASON.value,
                    HomeScreenRowTypeChoices.LIBRARY_QUERY,
                    HomeSortChoices.UPCOMING,
                ),
            ],
        )

    def test_home_screen_get_upgrades_legacy_tv_and_anime_defaults(self):
        self._set_enabled_media_types(
            MediaTypes.TV.value,
            MediaTypes.ANIME.value,
        )
        default_filters = {
            "status": Status.IN_PROGRESS.value,
            "rating": "all",
            "collection": "all",
            "genre": "",
            "year": "",
            "release": "all",
            "source": "",
            "language": "",
            "country": "",
            "platform": "",
            "origin": "",
            "format": "",
            "author": "",
            "tag": "",
            "tag_exclude": "",
        }
        for media_type in (MediaTypes.TV.value, MediaTypes.ANIME.value):
            HomeScreenRow.objects.create(
                user=self.user,
                media_type=media_type,
                position=0,
                enabled=True,
                row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
                sort_by=MediaSortChoices.TITLE,
                direction="asc",
                filters=default_filters,
            )
            HomeScreenRow.objects.create(
                user=self.user,
                media_type=media_type,
                position=1,
                enabled=True,
                row_type=HomeScreenRowTypeChoices.RECENTLY_UNRATED,
                sort_by=HomeSortChoices.RECENT,
                direction="desc",
                filters={},
            )

        response = self.client.get(reverse("home_screen"))

        self.assertEqual(response.status_code, 200)
        tv_row = HomeScreenRow.objects.get(
            user=self.user,
            media_type=MediaTypes.TV.value,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
        )
        self.assertEqual(tv_row.sort_by, MediaSortChoices.NEXT_EPISODE_AIR_DATE)
        self.assertEqual(tv_row.direction, DirectionChoices.DESC)
        self.assertEqual(tv_row.filters["status"], [Status.IN_PROGRESS.value])
        self.assertEqual(tv_row.filters["progress"], "not_caught_up")

        anime_row = HomeScreenRow.objects.get(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
        )
        self.assertEqual(anime_row.sort_by, MediaSortChoices.NEXT_EPISODE_AIR_DATE)
        self.assertEqual(anime_row.direction, DirectionChoices.DESC)
        self.assertEqual(anime_row.filters["status"], [Status.IN_PROGRESS.value])
        self.assertEqual(anime_row.filters["progress"], "not_caught_up")

    def test_home_screen_get_upgrades_single_row_legacy_tv_and_anime_defaults(self):
        self._set_enabled_media_types(
            MediaTypes.TV.value,
            MediaTypes.ANIME.value,
        )
        default_filters = {
            "status": Status.IN_PROGRESS.value,
            "rating": "all",
            "collection": "all",
            "genre": "",
            "year": "",
            "release": "all",
            "source": "",
            "language": "",
            "country": "",
            "platform": "",
            "origin": "",
            "format": "",
            "author": "",
            "tag": "",
            "tag_exclude": "",
        }
        for media_type in (MediaTypes.TV.value, MediaTypes.ANIME.value):
            HomeScreenRow.objects.create(
                user=self.user,
                media_type=media_type,
                position=0,
                enabled=True,
                row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
                sort_by=MediaSortChoices.TITLE,
                direction=DirectionChoices.DESC,
                filters=default_filters,
            )

        response = self.client.get(reverse("home_screen"))

        self.assertEqual(response.status_code, 200)
        for media_type in (MediaTypes.TV.value, MediaTypes.ANIME.value):
            row = HomeScreenRow.objects.get(
                user=self.user,
                media_type=media_type,
                row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            )
            self.assertEqual(row.sort_by, MediaSortChoices.NEXT_EPISODE_AIR_DATE)
            self.assertEqual(row.direction, DirectionChoices.DESC)
            self.assertEqual(row.filters["status"], [Status.IN_PROGRESS.value])
            self.assertEqual(row.filters["progress"], "not_caught_up")

    def test_home_screen_get_upgrades_original_single_row_seeded_anime_defaults(self):
        self._set_enabled_media_types(MediaTypes.ANIME.value)

        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=HomeSortChoices.RECENT,
            direction=DirectionChoices.DESC,
            filters={
                "status": Status.IN_PROGRESS.value,
                "rating": "all",
                "collection": "all",
                "genre": "",
                "year": "",
                "release": "all",
                "source": "",
                "language": "",
                "country": "",
                "platform": "",
                "origin": "",
                "format": "",
                "author": "",
                "tag": "",
                "tag_exclude": "",
            },
        )

        response = self.client.get(reverse("home_screen"))

        self.assertEqual(response.status_code, 200)
        anime_row = HomeScreenRow.objects.get(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
        )
        self.assertEqual(anime_row.sort_by, MediaSortChoices.NEXT_EPISODE_AIR_DATE)
        self.assertEqual(anime_row.direction, DirectionChoices.DESC)
        self.assertEqual(anime_row.filters["status"], [Status.IN_PROGRESS.value])
        self.assertEqual(anime_row.filters["progress"], "not_caught_up")

    def test_describe_library_query_uses_static_summary_labels(self):
        """Home row summaries should not rebuild full filter-field option data."""
        filters = {
            "status": "all",
            "rating": "rated",
            "year": "unknown",
            "source": "tmdb",
            "tag_exclude": "rewatch",
        }

        with patch(
            "users.home_screen.build_filter_field_data",
            side_effect=AssertionError("summary labels should not build filter fields"),
        ):
            summary = home_screen.describe_library_query(
                filters,
                self.user,
                MediaTypes.MOVIE.value,
            )

        self.assertEqual(
            summary,
            "Library • Rated • Unknown Year • The Movie Database",
        )

    def test_home_screen_post_persists_row_configuration(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        custom_list = CustomList.objects.create(name="Friday Night", owner=self.user)

        payload = [
            {
                "media_type": MediaTypes.MOVIE.value,
                "rows": [
                    {
                        "enabled": True,
                        "row_type": HomeScreenRowTypeChoices.LIBRARY_QUERY,
                        "sort_by": "title",
                        "direction": "asc",
                        "filters": {
                            "status": Status.COMPLETED.value,
                            "rating": "rated",
                            "tag": "favorite",
                        },
                    },
                    {
                        "enabled": False,
                        "row_type": HomeScreenRowTypeChoices.CUSTOM_LIST,
                        "custom_list_id": custom_list.id,
                        "sort_by": "date_added",
                        "direction": "desc",
                        "filters": {},
                    },
                    {
                        "enabled": True,
                        "row_type": HomeScreenRowTypeChoices.RECENTLY_UNRATED,
                    },
                ],
            },
        ]

        response = self.client.post(
            reverse("home_screen"),
            {"home_screen_sections": json.dumps(payload)},
        )

        self.assertRedirects(response, reverse("home_screen"))

        rows = list(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.MOVIE.value,
            ).order_by("position", "id"),
        )
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            [row.row_type for row in rows],
            [
                HomeScreenRowTypeChoices.LIBRARY_QUERY,
                HomeScreenRowTypeChoices.CUSTOM_LIST,
                HomeScreenRowTypeChoices.RECENTLY_UNRATED,
            ],
        )
        self.assertEqual(rows[0].sort_by, "title")
        self.assertEqual(rows[0].direction, "asc")
        self.assertEqual(rows[0].filters["status"], [Status.COMPLETED.value])
        self.assertEqual(rows[0].filters["rating"], "rated")
        self.assertEqual(rows[0].filters["tag"], ["favorite"])
        self.assertFalse(rows[1].enabled)
        self.assertEqual(rows[1].custom_list_id, custom_list.id)
        self.assertEqual(rows[1].sort_by, "date_added")
        self.assertEqual(rows[2].sort_by, HomeSortChoices.RECENT)

    def test_home_screen_post_persists_custom_title_and_headers_toggle(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)

        payload = [
            {
                "media_type": MediaTypes.MOVIE.value,
                "rows": [
                    {
                        "enabled": True,
                        "custom_title": "  Rewatch Soon  ",
                        "row_type": HomeScreenRowTypeChoices.LIBRARY_QUERY,
                        "sort_by": "title",
                        "direction": "asc",
                        "filters": {"status": Status.PLANNING.value},
                    },
                ],
            },
        ]

        response = self.client.post(
            reverse("home_screen"),
            {
                "home_screen_sections": json.dumps(payload),
                "show_media_type_headers": "1",
            },
        )

        self.assertRedirects(response, reverse("home_screen"))

        row = HomeScreenRow.objects.get(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
        )
        # Stored trimmed; display title prefers the custom name.
        self.assertEqual(row.title, "Rewatch Soon")
        self.assertEqual(home_screen.row_title(row, self.user), "Rewatch Soon")
        title_main, title_detail = home_screen.home_row_header_title_parts(
            row,
            self.user,
        )
        self.assertEqual(title_main, "Rewatch Soon")
        self.assertIsNone(title_detail)

        self.user.refresh_from_db()
        self.assertTrue(self.user.home_show_media_type_headers)

    def test_home_screen_post_without_headers_checkbox_clears_toggle(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        self.user.home_show_media_type_headers = True
        self.user.save(update_fields=["home_show_media_type_headers"])

        payload = [{"media_type": MediaTypes.MOVIE.value, "rows": []}]
        self.client.post(
            reverse("home_screen"),
            {"home_screen_sections": json.dumps(payload)},
        )

        self.user.refresh_from_db()
        self.assertFalse(self.user.home_show_media_type_headers)

    def test_home_screen_save_preserves_existing_rows_for_disabled_season(self):
        """Saving other sections must not wipe pre-existing Season rows.

        Season is excluded from the settings page's configurable sections
        once disabled, so a save payload never resubmits a season section
        for a user who has season_enabled=False. That must not cause the
        save to delete Season's stored rows: they come back when Seasons is
        re-enabled.
        """
        self._set_enabled_media_types(MediaTypes.TV.value, MediaTypes.SEASON.value)
        self.client.get(reverse("home_screen"))
        self.assertTrue(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.SEASON.value,
            ).exists(),
        )

        self.user.season_enabled = False
        self.user.save(update_fields=["season_enabled"])

        payload = [{"media_type": MediaTypes.TV.value, "rows": []}]
        response = self.client.post(
            reverse("home_screen"),
            {"home_screen_sections": json.dumps(payload)},
        )
        self.assertRedirects(response, reverse("home_screen"))

        self.assertTrue(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.SEASON.value,
            ).exists(),
        )

    def test_home_hides_season_row_when_seasons_disabled(self):
        """A tracked season must not show on Home once Seasons is off (#1560)."""
        self._set_enabled_media_types(
            MediaTypes.TV.value,
            MediaTypes.MOVIE.value,
            MediaTypes.SEASON.value,
        )
        home_screen.ensure_home_screen_rows(self.user)
        tv_item = Item.objects.create(
            title="Seasons Off Show",
            media_id="seasons-off",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="https://example.com/seasons-off.jpg",
        )
        season_item = Item.objects.create(
            title="Seasons Off Show",
            media_id="seasons-off",
            media_type=MediaTypes.SEASON.value,
            source=Sources.TMDB.value,
            image="https://example.com/seasons-off.jpg",
            season_number=1,
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )

        def home_group_types():
            cache.clear()
            groups = home_screen.build_home_page_groups(self.user, items_limit=14)
            return [group["media_type"] for group in groups]

        self.assertIn(MediaTypes.SEASON.value, home_group_types())

        self.user.season_enabled = False
        self.user.save(update_fields=["season_enabled"])
        self.assertNotIn(MediaTypes.SEASON.value, home_group_types())

        # Turning Seasons back on restores the stored row, nothing was deleted.
        self.user.season_enabled = True
        self.user.save(update_fields=["season_enabled"])
        self.assertIn(MediaTypes.SEASON.value, home_group_types())

    def test_home_screen_deleted_last_row_does_not_reseed(self):
        self._set_enabled_media_types(MediaTypes.TV.value)

        payload = [{"media_type": MediaTypes.TV.value, "rows": []}]
        self.client.post(
            reverse("home_screen"),
            {"home_screen_sections": json.dumps(payload)},
        )
        self.assertEqual(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.TV.value,
            ).count(),
            0,
        )

        response = self.client.get(reverse("home_screen"))

        self.assertEqual(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.TV.value,
            ).count(),
            0,
        )
        sections = {
            section["media_type"]: section
            for section in self._props_sections(response.context["home_screen_props"])
        }
        self.assertEqual(sections[MediaTypes.TV.value]["rows"], [])

    def test_serialize_sections_includes_custom_title(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.MOVIE.value,
            position=0,
            title="My Movies",
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by="title",
            direction=DirectionChoices.ASC,
            filters={"status": Status.IN_PROGRESS.value},
        )

        response = self.client.get(reverse("home_screen"))
        sections = self._props_sections(response.context["home_screen_props"])
        movie_section = next(
            section
            for section in sections
            if section["media_type"] == MediaTypes.MOVIE.value
        )
        first_row = movie_section["rows"][0]
        self.assertEqual(first_row["custom_title"], "My Movies")
        self.assertEqual(first_row["title"], "My Movies")

    def test_home_screen_row_direction_toggle_persists_to_settings(self):
        self._set_enabled_media_types(MediaTypes.SEASON.value)

        self.client.get(reverse("home_screen"))
        row = HomeScreenRow.objects.get(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            position=0,
        )
        self.assertEqual(row.direction, DirectionChoices.ASC)

        response = self.client.post(
            reverse("toggle_home_screen_row_direction", args=[row.id]),
        )

        self.assertRedirects(response, reverse("home"))
        row.refresh_from_db()
        self.assertEqual(row.direction, DirectionChoices.DESC)

        settings_response = self.client.get(reverse("home_screen"))
        sections = {
            section["media_type"]: section
            for section in self._props_sections(settings_response.context["home_screen_props"])
        }
        self.assertEqual(
            sections[MediaTypes.SEASON.value]["rows"][0]["direction"],
            DirectionChoices.DESC,
        )

    def test_home_screen_row_direction_toggle_htmx_swaps_row_in_place(self):
        """An HTMX toggle request updates the row without a full-page redirect."""
        self._set_enabled_media_types(MediaTypes.SEASON.value)

        season_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test TV Show",
            image="http://example.com/image.jpg",
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Test TV Show",
            image="http://example.com/image.jpg",
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )

        self.client.get(reverse("home_screen"))
        row = HomeScreenRow.objects.get(
            user=self.user,
            media_type=MediaTypes.SEASON.value,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            position=0,
        )
        self.assertEqual(row.direction, DirectionChoices.ASC)

        response = self.client.post(
            reverse("toggle_home_screen_row_direction", args=[row.id]),
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("HX-Redirect", response.headers)
        self.assertContains(response, 'data-home-row-wrapper="true"')
        self.assertContains(response, 'data-home-row-sort-toggle="true"')

        row.refresh_from_db()
        self.assertEqual(row.direction, DirectionChoices.DESC)

    def test_home_screen_post_rejects_unsupported_filter_for_media_type(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        self.client.get(reverse("home_screen"))
        existing_rows = HomeScreenRow.objects.filter(user=self.user).count()

        payload = [
            {
                "media_type": MediaTypes.MOVIE.value,
                "rows": [
                    {
                        "enabled": True,
                        "row_type": HomeScreenRowTypeChoices.LIBRARY_QUERY,
                        "sort_by": "title",
                        "direction": "asc",
                        "filters": {"platform": "Steam"},
                    },
                ],
            },
        ]

        response = self.client.post(
            reverse("home_screen"),
            {"home_screen_sections": json.dumps(payload)},
        )

        self.assertRedirects(response, reverse("home_screen"))
        self.assertEqual(
            HomeScreenRow.objects.filter(user=self.user).count(),
            existing_rows,
        )
        messages = list(get_messages(response.wsgi_request))
        self.assertEqual(len(messages), 1)
        self.assertIn("not available for movie", str(messages[0]))

    def test_home_screen_post_rejects_inaccessible_list_reference(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        other_user = get_user_model().objects.create_user(
            username="other",
            password="secret123",
        )
        other_list = CustomList.objects.create(name="Private Movies", owner=other_user)

        payload = [
            {
                "media_type": MediaTypes.MOVIE.value,
                "rows": [
                    {
                        "enabled": True,
                        "row_type": HomeScreenRowTypeChoices.CUSTOM_LIST,
                        "custom_list_id": other_list.id,
                        "sort_by": "title",
                        "direction": "asc",
                        "filters": {},
                    },
                ],
            },
        ]

        response = self.client.post(
            reverse("home_screen"),
            {"home_screen_sections": json.dumps(payload)},
        )

        self.assertRedirects(response, reverse("home_screen"))
        messages = list(get_messages(response.wsgi_request))
        self.assertEqual(len(messages), 1)
        self.assertIn("Choose an accessible list", str(messages[0]))

    def test_home_screen_list_search_only_returns_accessible_lists(self):
        self._set_enabled_media_types(MediaTypes.MOVIE.value)
        owned = CustomList.objects.create(name="Weekend Watch", owner=self.user)
        smart = CustomList.objects.create(
            name="Weekend Smart",
            owner=self.user,
            is_smart=True,
            smart_media_types=[MediaTypes.MOVIE.value],
        )
        other_user = get_user_model().objects.create_user(
            username="hidden",
            password="secret123",
        )
        CustomList.objects.create(name="Weekend Hidden", owner=other_user)

        response = self.client.get(
            reverse("home_screen_list_search"),
            {"q": "Weekend", "media_type": MediaTypes.MOVIE.value},
        )

        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        returned_ids = {result["id"] for result in results}

        self.assertIn(owned.id, returned_ids)
        self.assertIn(smart.id, returned_ids)
        self.assertTrue(
            next(result for result in results if result["id"] == smart.id)["is_smart"]
        )
        self.assertEqual(len(returned_ids), 2)


class HomeScreenRandomSortTests(TestCase):
    """Tests for the Random sort option."""

    def test_get_allowed_sort_choices_includes_random(self):
        for row_type in HomeScreenRowTypeChoices.values:
            choices = home_screen.get_allowed_sort_choices(
                MediaTypes.GAME.value, row_type
            )
            self.assertIn(
                HomeSortChoices.RANDOM.value,
                {choice["value"] for choice in choices},
            )

    def test_sort_home_entries_random_returns_same_entries(self):
        items = [
            Item.objects.create(
                title=f"Random Game {i}",
                media_id=f"home-random-game-{i}",
                media_type=MediaTypes.GAME.value,
                source=Sources.IGDB.value,
                image="https://example.com/game.jpg",
            )
            for i in range(5)
        ]
        entries = [home_screen.HomeRowEntry(item=item) for item in items]

        result = home_screen.sort_home_entries(
            entries, HomeSortChoices.RANDOM.value, DirectionChoices.DESC
        )

        self.assertCountEqual(result, entries)

    def test_resolve_home_row_direction_random_does_not_raise(self):
        direction = home_screen.resolve_home_row_direction(HomeSortChoices.RANDOM.value)

        self.assertIn(direction, DirectionChoices.values)


class HomeScreenUpcomingSortTests(SimpleTestCase):
    """Tests for season-aware Upcoming sorting."""

    def _entry(
        self,
        title,
        media_type,
        next_episode_air_date,
        release_datetime,
    ):
        item = SimpleNamespace(
            title=title,
            media_type=media_type,
            release_datetime=release_datetime,
        )
        media = SimpleNamespace(
            item=item,
            next_episode_air_date=next_episode_air_date,
            created_at=None,
        )
        return home_screen.HomeRowEntry(item=item, media=media)

    def test_season_upcoming_uses_next_episode_air_date(self):
        now = timezone.now()
        entries = [
            self._entry(
                "Earlier Premiere Season",
                MediaTypes.SEASON.value,
                now + timedelta(days=10),
                now - timedelta(days=100),
            ),
            self._entry(
                "Later Premiere Season",
                MediaTypes.SEASON.value,
                now + timedelta(days=2),
                now + timedelta(days=100),
            ),
        ]

        result = home_screen.sort_home_entries(
            entries,
            HomeSortChoices.UPCOMING,
            DirectionChoices.ASC,
        )

        self.assertEqual(
            [entry.item.title for entry in result],
            ["Later Premiere Season", "Earlier Premiere Season"],
        )

    def test_season_upcoming_keeps_past_next_episode_before_future_dates(self):
        now = timezone.now()
        entries = [
            self._entry(
                "Future Next Episode",
                MediaTypes.SEASON.value,
                now + timedelta(days=2),
                now - timedelta(days=50),
            ),
            self._entry(
                "Past Unwatched Episode",
                MediaTypes.SEASON.value,
                now - timedelta(days=1),
                now - timedelta(days=100),
            ),
        ]

        result = home_screen.sort_home_entries(
            entries,
            HomeSortChoices.UPCOMING,
            DirectionChoices.ASC,
        )

        self.assertEqual(
            [entry.item.title for entry in result],
            ["Past Unwatched Episode", "Future Next Episode"],
        )

    def test_season_upcoming_places_missing_dates_last_in_both_directions(self):
        now = timezone.now()
        entries = [
            self._entry(
                "Earlier Dated Season",
                MediaTypes.SEASON.value,
                now + timedelta(days=2),
                now,
            ),
            self._entry(
                "Later Dated Season",
                MediaTypes.SEASON.value,
                now + timedelta(days=10),
                now,
            ),
            self._entry(
                "Fully Watched Season",
                MediaTypes.SEASON.value,
                None,
                now - timedelta(days=100),
            ),
            self._entry(
                "Date-less Season",
                MediaTypes.SEASON.value,
                None,
                None,
            ),
        ]

        ascending = home_screen.sort_home_entries(
            entries,
            HomeSortChoices.UPCOMING,
            DirectionChoices.ASC,
        )
        descending = home_screen.sort_home_entries(
            entries,
            HomeSortChoices.UPCOMING,
            DirectionChoices.DESC,
        )

        self.assertEqual(
            [entry.item.title for entry in ascending],
            [
                "Earlier Dated Season",
                "Later Dated Season",
                "Date-less Season",
                "Fully Watched Season",
            ],
        )
        self.assertEqual(
            [entry.item.title for entry in descending],
            [
                "Later Dated Season",
                "Earlier Dated Season",
                "Fully Watched Season",
                "Date-less Season",
            ],
        )

    def test_non_season_upcoming_still_uses_next_event(self):
        now = timezone.now()
        earlier_event = SimpleNamespace(datetime=now + timedelta(days=2))
        later_event = SimpleNamespace(datetime=now + timedelta(days=10))
        earlier = self._entry(
            "Earlier Event Movie",
            MediaTypes.MOVIE.value,
            now + timedelta(days=100),
            now - timedelta(days=100),
        )
        later = self._entry(
            "Later Event Movie",
            MediaTypes.MOVIE.value,
            now - timedelta(days=100),
            now + timedelta(days=100),
        )
        earlier.media.item.prefetched_events = [earlier_event]
        later.media.item.prefetched_events = [later_event]

        result = home_screen.sort_home_entries(
            [later, earlier],
            HomeSortChoices.UPCOMING,
            DirectionChoices.ASC,
        )

        self.assertEqual(
            [entry.item.title for entry in result],
            ["Earlier Event Movie", "Later Event Movie"],
        )


class HomeScreenRecentSortTests(SimpleTestCase):
    """Regression for #995: Recent sort must gate created_at on progress."""

    def _entry(
        self,
        title,
        *,
        progress,
        last_played_at,
        progressed_at,
        created_at,
        status=None,
    ):
        item = SimpleNamespace(title=title)
        media = SimpleNamespace(
            progress=progress,
            last_played_at=last_played_at,
            progressed_at=progressed_at,
            created_at=created_at,
            status=status,
        )
        return home_screen.HomeRowEntry(item=item, media=media)

    def test_unstarted_created_at_does_not_outrank_actively_watched_show(self):
        now = timezone.now()
        entries = [
            self._entry(
                "Unstarted Auto-Created Season",
                progress=0,
                last_played_at=None,
                progressed_at=None,
                created_at=now - timedelta(days=1),
            ),
            self._entry(
                "Actively Watched Show",
                progress=5,
                last_played_at=None,
                progressed_at=now - timedelta(days=5),
                created_at=now - timedelta(days=10),
            ),
        ]

        result = home_screen.sort_home_entries(
            entries,
            HomeSortChoices.RECENT,
            DirectionChoices.DESC,
        )

        self.assertEqual(
            [entry.item.title for entry in result],
            ["Actively Watched Show", "Unstarted Auto-Created Season"],
        )

    def test_unplayed_planning_entry_does_not_outrank_in_progress(self):
        """Regression for #1797: a just-added planned game keeps its creation
        progress time, and must not outrank a game actually in progress.
        """
        now = timezone.now()
        entries = [
            self._entry(
                "Just Planned Game",
                progress=0,
                last_played_at=None,
                progressed_at=now,
                created_at=now,
                status=Status.PLANNING.value,
            ),
            self._entry(
                "Game In Progress",
                progress=120,
                last_played_at=None,
                progressed_at=now - timedelta(days=5),
                created_at=now - timedelta(days=30),
                status=Status.IN_PROGRESS.value,
            ),
        ]

        result = home_screen.sort_home_entries(
            entries,
            HomeSortChoices.RECENT,
            DirectionChoices.DESC,
        )

        self.assertEqual(
            [entry.item.title for entry in result],
            ["Game In Progress", "Just Planned Game"],
        )

    def _unstarted_entry(self, title, release_datetime):
        item = SimpleNamespace(title=title, release_datetime=release_datetime)
        media = SimpleNamespace(
            progress=0,
            last_played_at=None,
            progressed_at=None,
            created_at=None,
        )
        return home_screen.HomeRowEntry(item=item, media=media)

    def test_unstarted_items_sort_by_release_status_not_reverse_title(self):
        """Regression for #999: unstarted items fell back to reverse-alpha title."""
        now = timezone.now()
        entries = [
            self._unstarted_entry("Elle Season 2", None),
            self._unstarted_entry("Witch Hat Atelier Season 2", None),
            self._unstarted_entry("Frieren Season 3", now + timedelta(days=30)),
            self._unstarted_entry("Upcoming Soon Season", now + timedelta(days=5)),
            self._unstarted_entry("Bridgerton Season 4", now - timedelta(days=10)),
            self._unstarted_entry("Older Released Season", now - timedelta(days=100)),
        ]

        result = home_screen.sort_home_entries(
            entries,
            HomeSortChoices.RECENT,
            DirectionChoices.DESC,
        )

        self.assertEqual(
            [entry.item.title for entry in result],
            [
                "Bridgerton Season 4",
                "Older Released Season",
                "Upcoming Soon Season",
                "Frieren Season 3",
                "Elle Season 2",
                "Witch Hat Atelier Season 2",
            ],
        )


class CrossProviderDedupTests(TestCase):
    """Home rows must not show duplicate tiles for a verified TMDB/TVDB pair (#620)."""

    def setUp(self):
        self.credentials = {"username": "dedup-user", "password": "testpass123"}
        self.user = get_user_model().objects.create_user(**self.credentials)

    def _tv_pair(self):
        tmdb_item = Item.objects.create(
            title="Breaking Bad",
            media_id="1396",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="",
            provider_external_ids={"tvdb_id": "81189"},
        )
        tvdb_item = Item.objects.create(
            title="Breaking Bad",
            media_id="81189",
            media_type=MediaTypes.TV.value,
            source=Sources.TVDB.value,
            image="",
        )
        TV.objects.create(
            item=tmdb_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        TV.objects.create(
            item=tvdb_item, user=self.user, status=Status.IN_PROGRESS.value
        )
        return tmdb_item, tvdb_item

    def test_prefers_tvdb_item_for_tvdb_preferring_user(self):
        tmdb_item, tvdb_item = self._tv_pair()

        result = dedupe_cross_provider_items(
            [tmdb_item, tvdb_item],
            Sources.TVDB.value,
        )

        self.assertEqual([item.pk for item in result], [tvdb_item.pk])

    def test_prefers_tmdb_item_for_tmdb_preferring_user(self):
        tmdb_item, tvdb_item = self._tv_pair()

        result = dedupe_cross_provider_items(
            [tmdb_item, tvdb_item],
            Sources.TMDB.value,
        )

        self.assertEqual([item.pk for item in result], [tmdb_item.pk])

    def test_never_collapses_on_title_alone(self):
        """Two unrelated items that merely share a title must both survive."""
        remake_item = Item.objects.create(
            title="Breaking Bad",
            media_id="999999",
            media_type=MediaTypes.TV.value,
            source=Sources.TMDB.value,
            image="",
        )
        tvdb_item = Item.objects.create(
            title="Breaking Bad",
            media_id="81189",
            media_type=MediaTypes.TV.value,
            source=Sources.TVDB.value,
            image="",
        )

        result = dedupe_cross_provider_items(
            [remake_item, tvdb_item],
            Sources.TVDB.value,
        )

        self.assertCountEqual(
            [item.pk for item in result],
            [remake_item.pk, tvdb_item.pk],
        )

    def test_library_query_entries_returns_one_entry_for_verified_pair(self):
        from app.services.floppy_identity import set_relationship

        tmdb_item, tvdb_item = self._tv_pair()
        self.user.tv_metadata_source_default = Sources.TVDB.value
        self.user.save()

        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.TV.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=MediaSortChoices.TITLE,
            direction=DirectionChoices.ASC,
            filters={"status": [Status.IN_PROGRESS.value]},
        )

        def displayed():
            entries, total = home_screen._library_row_window(self.user, row, 0, 1000, seed=0)
            self.assertEqual(total, len(entries))
            return [entry.item.pk for entry in entries]

        identities = (tmdb_item.floppy_identity, tvdb_item.floppy_identity)
        self.assertCountEqual(displayed(), [tmdb_item.pk, tvdb_item.pk])
        set_relationship(self.user, *identities, "link")
        self.assertEqual(displayed(), [tmdb_item.pk])
        set_relationship(self.user, *identities, "unlink")
        self.assertCountEqual(displayed(), [tmdb_item.pk, tvdb_item.pk])
