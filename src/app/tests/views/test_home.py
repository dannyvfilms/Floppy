from datetime import UTC, datetime
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app import live_playback
from app.icon_specs import type_icon
from app.models import (
    TV,
    Anime,
    Episode,
    Item,
    MediaTypes,
    Movie,
    Podcast,
    PodcastEpisode,
    PodcastShow,
    PodcastShowTracker,
    ProviderMetadataStatus,
    Season,
    Sources,
    Status,
)
from users import home_screen
from users.home_screen import build_home_page_groups
from users.models import (
    DateFormatChoices,
    DirectionChoices,
    HomeScreenRow,
    HomeSortChoices,
)


class HomeViewTests(TestCase):
    """Test the home view."""

    def _get_deferred_groups(self, response):
        """Fetch each deferred row fragment the shell would load via HTMX."""
        groups = []
        for group in response.context.get("deferred_groups", []):
            rows = []
            for row_id in group["row_ids"]:
                row_response = self.client.get(
                    reverse("home_row_fragment", args=[row_id]),
                )
                row = (row_response.context or {}).get("row")
                if row is not None:
                    rows.append(row)
            if rows:
                groups.append(
                    {
                        "media_type": group["media_type"],
                        "label": group["label"],
                        "icon_svg": group["icon_svg"],
                        "rows": rows,
                    },
                )
        return groups

    def _get_all_groups(self, response):
        """Merge shell groups with the rows deferred to row fragments."""
        return list(response.context["home_groups"]) + self._get_deferred_groups(
            response,
        )

    def _get_hydrated_home(self):
        """Fetch home and append the deferred row fragments' HTML.

        Mirrors what the browser shows once HTMX hydrates the remaining
        rows, so content assertions can target the full page.
        """
        response = self.client.get(reverse("home"))
        for group in response.context.get("deferred_groups", []):
            for row_id in group["row_ids"]:
                rest = self.client.get(reverse("home_row_fragment", args=[row_id]))
                response.content = response.content + rest.content
        return response

    def _get_group(self, response, media_type):
        return next(
            (
                group
                for group in self._get_all_groups(response)
                if group["media_type"] == media_type
            ),
            None,
        )

    def _get_first_row(self, response, media_type):
        group = self._get_group(response, media_type)
        self.assertIsNotNone(group)
        self.assertTrue(group["rows"])
        return group["rows"][0]

    def _get_media_entry(self, response, media_type, media_id):
        row = self._get_first_row(response, media_type)
        return next(entry for entry in row["items"] if entry.item.media_id == media_id)

    def test_deferred_row_placeholders_wait_for_the_island_instead_of_loading_twice(self):
        """The React island loads each row; placeholders must not also fetch on page load."""
        response = self.client.get(reverse("home"))
        content = response.content.decode()
        if "data-home-row-slot" not in content:
            self.skipTest("fixture has no deferred rows")
        self.assertNotRegex(content, r"<div data-home-row-slot[^>]*hx-trigger=\"load")
        self.assertIn('hx-trigger="floppy:home-row-fallback"', content)
        # The fallback fires only when the island never mounted.
        self.assertIn("reactMounted === 'true'", content)

    def setUp(self):
        """Create a user and log in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        season_item, _ = Item.objects.get_or_create(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={
                "title": "Test TV Show",
                "image": "http://example.com/image.jpg",
            },
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        for i in range(1, 6):  # Create 5 episodes
            episode_item, _ = Item.objects.get_or_create(
                media_id="1668",
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=i,
                defaults={
                    "title": "Test TV Show",
                    "image": "http://example.com/image.jpg",
                },
            )
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=timezone.now() - timezone.timedelta(days=i),
            )

        anime_item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Test Anime",
            image="http://example.com/image.jpg",
        )
        Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=10,
        )

    def tearDown(self):
        live_playback.clear_user_playback_state(self.user.id)
        super().tearDown()

    def test_home_view(self):
        """Home should render grouped row data for configured libraries."""
        response = self._get_hydrated_home()

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/home.html")
        self.assertIn("home_groups", response.context)

        season_row = self._get_first_row(response, MediaTypes.SEASON.value)
        anime_row = self._get_first_row(response, MediaTypes.ANIME.value)

        self.assertEqual(season_row["title"], "In Progress")
        self.assertEqual(season_row["title_main"], "In Progress")
        self.assertIsNone(season_row["title_detail"])
        self.assertEqual(len(season_row["items"]), 1)
        self.assertEqual(season_row["items"][0].media.progress, 5)
        self.assertEqual(len(anime_row["items"]), 1)
        # The implicit TV tracker created by the season fixture surfaces a
        # TV group (e.g. the "Not Caught Up" row) on Home.
        self.assertIsNotNone(self._get_group(response, MediaTypes.TV.value))
        self.assertContains(
            response,
            'class="flex flex-nowrap gap-4 overflow-x-auto pb-3 pr-2 home-row-scrollbar-hidden"',
            html=False,
        )
        self.assertContains(response, 'data-home-row-sort-toggle="true"', html=False)
        self.assertContains(
            response, 'aria-label="Toggle sort direction for In Progress"', html=False
        )
        self.assertNotContains(response, "Sorted by Title • Ascending", html=False)
        self.assertContains(response, 'class="home-row-card w-44 shrink-0"', html=False)
        self.assertContains(response, 'data-home-row="true"', html=False)
        self.assertNotContains(
            response, '<h2 class="text-2xl font-semibold">', html=False
        )
        self.assertNotContains(response, "Load All")

    def test_home_row_fragment_cards_return_to_home(self):
        """Cards in a deferred row must not redirect to the fragment URL."""
        self.client.get(reverse("home"))  # seed the default row configuration
        row = HomeScreenRow.objects.filter(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            enabled=True,
        ).first()
        response = self.client.get(reverse("home_row_fragment", args=[row.id]))

        self.assertEqual(response.context["return_url"], reverse("home"))
        self.assertContains(response, '"return_url": "/"', html=False)
        self.assertNotContains(response, '"return_url": "/home/row/', html=False)

    def test_home_first_paint_does_not_build_deferred_rows(self):
        """The shell must leave the remaining rows for their own requests."""
        with patch(
            "users.home_screen._cached_row_section",
            wraps=home_screen._cached_row_section,
        ) as cached:
            response = self.client.get(reverse("home"))

        built_row_ids = {call.args[1].id for call in cached.call_args_list}
        deferred_row_ids = {
            row_id
            for group in response.context["deferred_groups"]
            for row_id in group["row_ids"]
        }
        self.assertTrue(deferred_row_ids)
        self.assertFalse(built_row_ids & deferred_row_ids)

    def test_home_first_paint_names_deferred_rows(self):
        """A waiting row shows the title its loaded row will have."""
        home_screen.ensure_home_screen_rows(self.user)
        HomeScreenRow.objects.filter(
            user=self.user, media_type=MediaTypes.MOVIE.value
        ).update(title="Friday films")
        response = self.client.get(reverse("home"))

        self.assertContains(response, "Friday films")
        for group in response.context["home_props"]["deferredGroups"]:
            self.assertEqual(set(group["rowTitles"]), set(group["rowIds"]))
            self.assertEqual(group["icon"], type_icon(group["mediaType"]))
            for row_id, heading in group["rowTitles"].items():
                row = home_screen.build_home_row(self.user, int(row_id), 14)
                if row is not None:
                    self.assertEqual(heading["titleMain"], row["title_main"])
                    self.assertEqual(heading["titleDetail"], row["title_detail"])
                    self.assertEqual(heading["summaryInline"], row["summary_inline"])

    def test_home_row_fragment_builds_only_its_own_row(self):
        """A deferred row request must not rebuild unrelated shelves."""
        response = self.client.get(reverse("home"))
        row_id = response.context["deferred_groups"][0]["row_ids"][0]

        with patch(
            "users.home_screen._cached_row_section",
            wraps=home_screen._cached_row_section,
        ) as cached:
            fragment = self.client.get(reverse("home_row_fragment", args=[row_id]))

        self.assertEqual(fragment.status_code, 200)
        self.assertEqual(
            [call.args[1].id for call in cached.call_args_list],
            [row_id],
        )

    def test_home_row_direction_matches_persisted_row(self):
        """Each row dict must carry its own direction for the header arrow icon.

        Regression test: the row dict previously omitted "direction" entirely,
        so the template's asc/desc check was always falsy and every row's
        arrow rendered as descending regardless of its actual sort direction.
        """
        # Trigger row creation, then flip one row's direction away from its
        # default so a stale/omitted value would be caught either way.
        self.client.get(reverse("home"))
        row = (
            HomeScreenRow.objects.filter(
                user=self.user, media_type=MediaTypes.SEASON.value
            )
            .order_by("position", "id")
            .first()
        )
        row.direction = (
            DirectionChoices.DESC
            if row.direction == DirectionChoices.ASC
            else DirectionChoices.ASC
        )
        row.save(update_fields=["direction"])

        response = self._get_hydrated_home()
        season_row = self._get_first_row(response, MediaTypes.SEASON.value)

        self.assertEqual(season_row["direction"], row.direction)
        expected_path = (
            'd="M10 5 L16 15 H4 Z"'
            if row.direction == DirectionChoices.ASC
            else 'd="M10 15 L4 5 H16 Z"'
        )
        self.assertContains(response, expected_path, html=False)

    def test_home_groups_include_label_and_icon(self):
        """Each home group exposes a media-type label and icon for headers."""
        build_home_page_groups(self.user, 14)  # the shell only inlines warm shelves
        response = self.client.get(reverse("home"))
        groups = response.context["home_groups"]
        self.assertTrue(groups)
        for group in groups:
            self.assertTrue(group.get("label"))
            self.assertIn("<svg", group.get("icon_svg", ""))

    def test_home_media_type_headers_hidden_by_default(self):
        """Media-type headers are not rendered unless the toggle is enabled."""
        response = self.client.get(reverse("home"))
        self.assertNotContains(
            response,
            '<h2 class="text-3xl font-semibold text-[var(--color-text)]">',
            html=False,
        )

    def test_home_media_type_headers_shown_when_enabled(self):
        """Enabling the toggle renders an icon + label header per group."""
        self.user.home_show_media_type_headers = True
        self.user.save(update_fields=["home_show_media_type_headers"])

        response = self.client.get(reverse("home"))
        self.assertContains(
            response,
            '<h2 class="text-3xl font-semibold text-[var(--color-text)]">',
            html=False,
        )
        anime_group = self._get_group(response, MediaTypes.ANIME.value)
        self.assertIsNotNone(anime_group)
        self.assertContains(response, anime_group["label"], html=False)

    def test_home_row_uses_custom_title(self):
        """A custom row title overrides the auto-derived title on home."""
        self.client.get(reverse("home"))  # seed default rows
        anime_row = HomeScreenRow.objects.filter(
            user=self.user,
            media_type=MediaTypes.ANIME.value,
            row_type="library_query",
        ).first()
        anime_row.title = "My Anime Queue"
        anime_row.save(update_fields=["title"])

        response = self._get_hydrated_home()
        row = self._get_first_row(response, MediaTypes.ANIME.value)
        self.assertEqual(row["title"], "My Anime Queue")
        self.assertEqual(row["title_main"], "My Anime Queue")
        self.assertIsNone(row["title_detail"])
        self.assertContains(response, "My Anime Queue", html=False)

    def test_home_view_planning_rows_show_full_release_date_subtitle(self):
        """Planning rows should show the full release date instead of only the year."""
        self.user.date_format = DateFormatChoices.ISO_8601
        self.user.save(update_fields=["date_format"])

        movie_item = Item.objects.create(
            media_id="planning-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Planning Movie",
            image="http://example.com/planning-movie.jpg",
            release_datetime=datetime(2026, 5, 12, 12, 0, tzinfo=UTC),
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.PLANNING.value,
        )

        self.client.get(reverse("home"))
        movie_row = (
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.MOVIE.value,
                row_type="library_query",
            )
            .order_by("position", "id")
            .first()
        )
        movie_row.filters = {
            **(movie_row.filters or {}),
            "status": Status.PLANNING.value,
        }
        movie_row.save(update_fields=["filters"])

        response = self._get_hydrated_home()

        self.assertContains(response, "2026-05-12")

    def test_home_view_prefills_release_years_for_known_dates(self):
        """Known item release years should render server-side on Home rows."""
        movie_item = Item.objects.create(
            media_id="home-prefill-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Home Prefill Movie",
            image="http://example.com/home-prefill-movie.jpg",
            release_datetime=datetime(2024, 3, 15, 12, 0, tzinfo=UTC),
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )

        response = self._get_hydrated_home()
        entry = self._get_media_entry(
            response, MediaTypes.MOVIE.value, "home-prefill-movie"
        )

        self.assertEqual(entry.item.display_release_year, 2024)
        self.assertContains(response, "2024", html=False)

    def test_home_podcast_cards_use_standard_card_width(self):
        """Podcast Home rows should use the same card width as other media rows."""
        podcast_show = PodcastShow.objects.create(
            podcast_uuid="show-home-width",
            title="Home Width Podcast",
            image="http://example.com/podcast.jpg",
        )
        podcast_episode = PodcastEpisode.objects.create(
            show=podcast_show,
            episode_uuid="episode-home-width",
            title="Podcast Episode",
            duration=1800,
        )
        podcast_item = Item.objects.create(
            media_id="episode-home-width",
            source=Sources.POCKETCASTS.value,
            media_type=MediaTypes.PODCAST.value,
            title="Podcast Episode",
            image="http://example.com/podcast.jpg",
        )
        Podcast.objects.create(
            item=podcast_item,
            user=self.user,
            show=podcast_show,
            episode=podcast_episode,
            status=Status.IN_PROGRESS.value,
            progress=300,
        )
        PodcastShowTracker.objects.create(
            user=self.user,
            show=podcast_show,
            status=Status.IN_PROGRESS.value,
        )

        response = self._get_hydrated_home()

        podcast_row = self._get_first_row(response, MediaTypes.PODCAST.value)
        self.assertEqual(podcast_row["card_width_class"], "w-44")
        self.assertContains(
            response,
            'class="home-row-card w-44 shrink-0 self-start aspect-square min-h-0"',
            html=False,
        )
        self.assertNotContains(response, 'class="w-52 shrink-0"', html=False)

    def test_home_view_hides_disabled_sidebar_media_types_even_when_rows_exist(self):
        """Stored rows for disabled libraries should not render on Home.

        Seasons are exempt: get_home_configurable_media_types always keeps
        MediaTypes.SEASON so the next-episode pill row stays available, so
        this test uses anime as the disabled library type.
        """
        self.client.get(reverse("home"))
        self.assertTrue(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.ANIME.value,
            ).exists(),
        )

        self.user.anime_enabled = False
        self.user.save(update_fields=["anime_enabled"])

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self._get_group(response, MediaTypes.ANIME.value))
        self.assertTrue(
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.ANIME.value,
            ).exists(),
        )

    def test_home_view_uses_saved_home_sort_for_seeded_rows(self):
        """Legacy home sort should seed the default library rows."""
        self.user.home_sort = HomeSortChoices.COMPLETION
        self.user.save(update_fields=["home_sort"])

        response = self.client.get(reverse("home"))

        season_row = self._get_first_row(response, MediaTypes.SEASON.value)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(season_row["summary"], "Sorted by Completion • Descending")

    def test_home_view_defaults_seasons_to_upcoming_and_movies_to_recent(self):
        """Default rows should mirror the old Home behavior by media type."""
        movie_item = Item.objects.create(
            media_id="movie-default",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Default Movie",
            image="http://example.com/movie.jpg",
        )
        Movie.objects.create(
            item=movie_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=1,
        )

        response = self.client.get(reverse("home"))

        season_row = self._get_first_row(response, MediaTypes.SEASON.value)
        movie_row = self._get_first_row(response, MediaTypes.MOVIE.value)
        self.assertEqual(season_row["summary"], "Sorted by Upcoming • Ascending")
        self.assertEqual(season_row["summary_inline"], "Upcoming")
        self.assertEqual(movie_row["summary"], "Sorted by Recent • Descending")
        self.assertEqual(movie_row["summary_inline"], "Recent")
        self.assertEqual(season_row["title_main"], "In Progress")
        self.assertIsNone(season_row["title_detail"])
        self.assertEqual(movie_row["title_main"], "In Progress")
        self.assertIsNone(movie_row["title_detail"])

    def test_home_view_shows_filter_suffix_in_inline_title(self):
        """Filtered rows should keep the filter summary beside the main title."""
        self.client.get(reverse("home"))
        row = (
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.SEASON.value,
                row_type="library_query",
            )
            .order_by("position", "id")
            .first()
        )
        row.filters = {
            **row.filters,
            "release": "not_released",
        }
        row.save(update_fields=["filters"])

        response = self.client.get(reverse("home"))

        season_row = self._get_first_row(response, MediaTypes.SEASON.value)
        self.assertEqual(season_row["title"], "In Progress • Not Released")
        self.assertEqual(season_row["title_main"], "In Progress")
        self.assertEqual(season_row["title_detail"], "Not Released")
        self.assertEqual(len(season_row["items"]), 1)
        self.assertEqual(season_row["summary_inline"], "Upcoming")

    def test_home_view_accepts_legacy_in_progress_status_alias(self):
        """Legacy seeded Home rows using the old status label should still render."""
        self.client.get(reverse("home"))
        row = (
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.SEASON.value,
                row_type="library_query",
            )
            .order_by("position", "id")
            .first()
        )
        row.filters = {
            **row.filters,
            "status": "In Progress",
        }
        row.save(update_fields=["filters"])

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        season_row = self._get_first_row(response, MediaTypes.SEASON.value)
        self.assertEqual(season_row["title"], "In Progress")
        self.assertEqual(len(season_row["items"]), 1)

    def test_home_view_upcoming_falls_back_to_recent_activity_for_movies(self):
        """Legacy Upcoming behavior should sort no-event libraries by last activity."""
        older_item = Item.objects.create(
            media_id="movie-older",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Older Movie",
            image="http://example.com/older.jpg",
        )
        newer_item = Item.objects.create(
            media_id="movie-newer",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Newer Movie",
            image="http://example.com/newer.jpg",
        )
        older_movie = Movie.objects.create(
            item=older_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=1,
        )
        newer_movie = Movie.objects.create(
            item=newer_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=1,
        )
        older_movie.progressed_at = timezone.now() - timezone.timedelta(days=2)
        older_movie.save(update_fields=["progressed_at"])
        newer_movie.progressed_at = timezone.now() - timezone.timedelta(hours=1)
        newer_movie.save(update_fields=["progressed_at"])

        response = self.client.get(reverse("home"))

        movie_row = self._get_first_row(response, MediaTypes.MOVIE.value)
        self.assertEqual(
            [entry.item.media_id for entry in movie_row["items"][:2]],
            ["movie-newer", "movie-older"],
        )

    def test_home_view_includes_active_playback_card_context(self):
        """Active playback cache state should render above the TV seasons section."""
        now_ts = int(timezone.now().timestamp())
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "event_type": "media.play",
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1668",
                "source": Sources.TMDB.value,
                "rating_key": "rk-home-test",
                "title": "Episode Test Title",
                "series_title": "Test TV Show",
                "episode_title": "Episode Test Title",
                "season_number": 1,
                "episode_number": 3,
                "view_offset_seconds": 1447,
                "duration_seconds": 2666,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 600,
                "pause_expires_at_ts": None,
                "scrobble_expires_at_ts": None,
            },
        )

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        card = response.context.get("active_playback_card")
        self.assertIsNotNone(card)
        self.assertEqual(card["title"], "Test TV Show")
        self.assertEqual(card["episode_code"], "S01E03")
        self.assertIn(" / ", card["progress_display"])
        self.assertContains(response, "Now Playing")
        self.assertContains(response, "data-active-playback-card")

    def test_home_view_marks_season_show_poster_as_fallback(self):
        show_image = "https://images.example.com/show-poster.jpg"
        tv_item = Item.objects.create(
            media_id="fallback-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Fallback Show",
            image=show_image,
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="fallback-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Fallback Show",
            image=settings.IMG_NONE,
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="fallback-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Fallback Episode",
            image=settings.IMG_NONE,
            season_number=1,
            episode_number=1,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )

        response = self._get_hydrated_home()

        fallback_season = self._get_media_entry(
            response,
            MediaTypes.SEASON.value,
            "fallback-show",
        ).media
        self.assertEqual(fallback_season.card_image_override, show_image)
        self.assertEqual(fallback_season.card_image_source, "fallback")
        self.assertContains(response, 'data-image-source="fallback"')

    def test_home_view_shows_local_only_chip_for_flagged_season(self):
        season_item = Item.objects.get(
            media_id="1668",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
        )
        season_item.provider_metadata_status = (
            ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value
        )
        season_item.save(update_fields=["provider_metadata_status"])

        response = self._get_hydrated_home()

        flagged_season = self._get_media_entry(
            response,
            MediaTypes.SEASON.value,
            "1668",
        ).media
        self.assertEqual(
            flagged_season.item.provider_metadata_status,
            ProviderMetadataStatus.LOCAL_ONLY_MISSING_SEASON.value,
        )
        self.assertContains(response, "Local only")

    @patch("app.live_playback._fetch_episode_still")
    @patch("app.helpers.get_tmdb_backdrop_image")
    def test_home_playback_card_uses_backdrop_when_episode_image_is_inherited_poster(
        self,
        mock_get_tmdb_backdrop_image,
        mock_fetch_episode_still,
    ):
        show_image = "https://images.example.com/show-poster.jpg"
        backdrop_image = "https://images.example.com/show-backdrop.jpg"
        mock_fetch_episode_still.return_value = (None, "none")
        mock_get_tmdb_backdrop_image.return_value = backdrop_image

        tv_item = Item.objects.create(
            media_id="playback-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Playback Show",
            image=show_image,
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="playback-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Playback Show",
            image=show_image,
            season_number=1,
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_item = Item.objects.create(
            media_id="playback-show",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            title="Playback Episode",
            image=show_image,
            season_number=1,
            episode_number=2,
        )
        Episode.objects.create(
            item=episode_item,
            related_season=season,
            end_date=timezone.now(),
        )

        # Image resolution now happens when the webhook event is applied
        # (in the Celery worker), so drive the state through the event API.
        live_playback.apply_playback_event(
            user_id=self.user.id,
            event_type="media.play",
            playback_media_type=MediaTypes.EPISODE.value,
            media_id="playback-show",
            source=Sources.TMDB.value,
            rating_key="rk-backdrop-fallback",
            title="Playback Episode",
            series_title="Playback Show",
            episode_title="Playback Episode",
            season_number=1,
            episode_number=2,
            view_offset_seconds=180,
            duration_seconds=1800,
        )

        response = self.client.get(reverse("home"))

        card = response.context["active_playback_card"]
        self.assertEqual(card["image"], backdrop_image)
        self.assertEqual(card["image_source"], "fallback")

    def test_home_view_htmx_load_more(self):
        """HTMX row expansion should page filtered rows through a partial tail."""
        for i in range(6, 42):  # 37 raw entries; 8 are filtered out below.
            tv_item = Item.objects.create(
                media_id=str(i),
                source=Sources.TMDB.value,
                media_type=MediaTypes.TV.value,
                title=f"Test TV Show {i}",
                image="http://example.com/image.jpg",
            )
            tv = TV.objects.create(
                item=tv_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )
            season_item = Item.objects.create(
                media_id=str(i),
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title=f"Test TV Show {i}",
                image="http://example.com/image.jpg",
                season_number=1,
                release_datetime=(
                    timezone.now() + timezone.timedelta(days=1)
                    if i < 34
                    else timezone.now() - timezone.timedelta(days=1)
                ),
            )
            Season.objects.create(
                item=season_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
                related_tv=tv,
            )

        self.client.get(reverse("home"))  # seed the default row configuration
        row_config = (
            HomeScreenRow.objects.filter(
                user=self.user,
                media_type=MediaTypes.SEASON.value,
                row_type="library_query",
            )
            .order_by("position", "id")
            .first()
        )
        row_config.filters = {**row_config.filters, "release": "not_released"}
        row_config.save(update_fields=["filters"])

        build_home_page_groups(self.user, 14)  # the shell only inlines warm shelves
        initial_response = self.client.get(reverse("home"))
        season_row = self._get_first_row(initial_response, MediaTypes.SEASON.value)
        self.assertContains(initial_response, 'data-loaded-count="14"', html=False)
        self.assertContains(
            initial_response, 'data-home-row-sentinel="true"', html=False
        )
        self.assertContains(
            initial_response, 'data-home-row-prefetch-distance="1152"', html=False
        )
        self.assertContains(
            initial_response, 'hx-trigger="home-row-load-more"', html=False
        )
        self.assertContains(
            initial_response,
            "hx-vals='js:{offset: Number(event.target.dataset.loadedCount || 0), seed: event.target.dataset.seed || \"\"}'",
            html=False,
        )

        # Loading another page must not touch other shelves, even when their
        # cached rows have expired and would need rebuilding.
        with patch(
            "users.home_screen._cached_row_section",
            side_effect=AssertionError("Load more touched an unrelated home row"),
        ):
            response = self.client.get(
                reverse("home") + f"?load_row={season_row['row_id']}&offset=14",
                headers={"hx-request": "true"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/home_grid.html")
        self.assertIn("media_list", response.context)
        self.assertEqual(season_row["total"], 29)
        self.assertEqual(len(response.context["media_list"]["items"]), 14)
        self.assertEqual(response.context["media_list"]["total"], 29)
        self.assertContains(response, 'class="home-row-card w-44 shrink-0"', html=False)
        self.assertEqual(response["X-Home-Row-Total"], "29")
        self.assertEqual(response["X-Home-Row-Loaded"], "28")

        final_response = self.client.get(
            reverse("home") + f"?load_row={season_row['row_id']}&offset=28",
            headers={"hx-request": "true"},
        )

        self.assertEqual(final_response.status_code, 200)
        self.assertEqual(len(final_response.context["media_list"]["items"]), 1)
        self.assertEqual(final_response["X-Home-Row-Total"], "29")
        self.assertEqual(final_response["X-Home-Row-Loaded"], "29")

    def test_home_view_htmx_load_more_zero_progress(self):
        """A load-more request past the true total returns 0 cards.

        The response must still report the current real total/loaded via
        headers, since the client relies on that to detect a stale offset
        and stop retrying (issue #624: without this, the client would keep
        requesting the same offset forever).
        """
        for i in range(6, 20):  # Create 14 more TV shows (we already have 1)
            season_item = Item.objects.create(
                media_id=str(i),
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title=f"Test TV Show {i}",
                image="http://example.com/image.jpg",
                season_number=1,
            )
            season = Season.objects.create(
                item=season_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
            )

            episode_item, _ = Item.objects.get_or_create(
                media_id=str(i),
                source=Sources.TMDB.value,
                media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=1,
                defaults={
                    "title": f"Test TV Show {i}",
                    "image": "http://example.com/image.jpg",
                },
            )
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=timezone.now(),
            )

        initial_response = self.client.get(reverse("home"))
        season_row = self._get_first_row(initial_response, MediaTypes.SEASON.value)

        # Simulate a client holding a stale offset beyond the real total
        # (e.g. because the underlying row shrank between requests).
        response = self.client.get(
            reverse("home") + f"?load_row={season_row['row_id']}&offset=999",
            headers={"hx-request": "true"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["media_list"]["items"]), 0)
        self.assertEqual(response.context["media_list"]["total"], 15)
        self.assertEqual(response["X-Home-Row-Total"], "15")
        self.assertEqual(response["X-Home-Row-Loaded"], "15")

    def test_home_view_htmx_load_more_duplicate_entries_still_progress(self):
        """Duplicate cards in a response still advance the pagination offset."""
        initial_response = self.client.get(reverse("home"))
        season_row = self._get_first_row(initial_response, MediaTypes.SEASON.value)
        duplicate_entry = season_row["items"][0]

        duplicates = [duplicate_entry] * 37
        with patch(
            "users.home_screen._library_row_window",
            side_effect=lambda _user, _row, offset, limit, **_kw: (
                duplicates[offset : offset + limit],
                len(duplicates),
            ),
        ):
            response = self.client.get(
                reverse("home") + f"?load_row={season_row['row_id']}&offset=14",
                headers={"hx-request": "true"},
            )
            final_response = self.client.get(
                reverse("home") + f"?load_row={season_row['row_id']}&offset=28",
                headers={"hx-request": "true"},
            )

        self.assertEqual(len(response.context["media_list"]["items"]), 14)
        self.assertEqual(response["X-Home-Row-Total"], "37")
        self.assertEqual(response["X-Home-Row-Loaded"], "28")
        self.assertEqual(len(final_response.context["media_list"]["items"]), 9)
        self.assertEqual(final_response["X-Home-Row-Total"], "37")
        self.assertEqual(final_response["X-Home-Row-Loaded"], "37")

    def test_active_playback_fragment_empty(self):
        """Fragment endpoint returns empty body when nothing is playing."""
        response = self.client.get(reverse("active_playback_fragment"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_active_playback_fragment_with_state(self):
        """Fragment endpoint returns card HTML when something is playing."""
        now_ts = int(timezone.now().timestamp())
        live_playback.set_user_playback_state(
            self.user.id,
            {
                "event_type": "media.play",
                "media_type": MediaTypes.EPISODE.value,
                "media_id": "1668",
                "source": Sources.TMDB.value,
                "rating_key": "rk-frag",
                "title": "Frag Episode",
                "series_title": "Test TV Show",
                "episode_title": "Frag Episode",
                "season_number": 1,
                "episode_number": 2,
                "view_offset_seconds": 300,
                "duration_seconds": 2400,
                "status": live_playback.PLAYBACK_STATUS_PLAYING,
                "updated_at_ts": now_ts,
                "expires_at_ts": now_ts + 600,
                "pause_expires_at_ts": None,
                "scrobble_expires_at_ts": None,
            },
        )
        response = self.client.get(reverse("active_playback_fragment"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Now Playing")
        self.assertContains(response, "data-active-playback-card")
        self.assertContains(response, "Test TV Show")
        self.assertContains(response, "S01E02")
        self.assertNotContains(response, "Stop check-in")


class HomeRowCacheTests(TestCase):
    """Per-row home cache: hits skip entry building, media saves invalidate."""

    def setUp(self):
        self.credentials = {"username": "rowcache", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

        season_item, _ = Item.objects.get_or_create(
            media_id="9001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            defaults={
                "title": "Cache Show",
                "image": "http://example.com/image.jpg",
            },
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        episode_item, _ = Item.objects.get_or_create(
            media_id="9001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            defaults={
                "title": "Cache Show",
                "image": "http://example.com/image.jpg",
            },
        )
        with self.captureOnCommitCallbacks(execute=True):
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=timezone.now(),
            )

    def test_second_home_request_serves_rows_from_cache(self):
        from unittest.mock import patch

        build_home_page_groups(self.user, 14)
        first = self.client.get(reverse("home"))
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.context["home_groups"])

        with patch(
            "users.home_screen._library_row_window",
        ) as mock_entries:
            second = self.client.get(reverse("home"))
        self.assertEqual(second.status_code, 200)
        mock_entries.assert_not_called()
        self.assertTrue(second.context["home_groups"])

    def test_cold_shell_defers_every_shelf_and_warm_shell_inlines_first_group(self):
        """The shell never computes a shelf: cold rows load as fragments."""
        from django.core.cache import cache

        cache.clear()
        from unittest.mock import patch

        with patch("users.home_screen._library_row_window") as mock_entries:
            cold = self.client.get(reverse("home"))
        mock_entries.assert_not_called()
        self.assertFalse(cold.context["home_groups"])
        self.assertTrue(cold.context["deferred_groups"])

        build_home_page_groups(self.user, 14)
        warm = self.client.get(reverse("home"))
        self.assertTrue(warm.context["home_groups"])

    def test_media_save_invalidates_row_cache(self):
        from unittest.mock import patch

        build_home_page_groups(self.user, 14)  # warm cache

        season = Season.objects.filter(user=self.user).first()
        episode_item, _ = Item.objects.get_or_create(
            media_id="9001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=2,
            defaults={
                "title": "Cache Show",
                "image": "http://example.com/image.jpg",
            },
        )
        with self.captureOnCommitCallbacks(execute=True):
            Episode.objects.create(
                item=episode_item,
                related_season=season,
                end_date=timezone.now(),
            )

        with patch(
            "users.home_screen._library_row_window",
            return_value=([], 0),
        ) as mock_entries:
            build_home_page_groups(self.user, 14)
        mock_entries.assert_called()


class HomeArtworkPollTests(TestCase):
    """Coalesced artwork poll endpoint behavior."""

    def setUp(self):
        self.credentials = {"username": "artpoll", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def test_no_ids_renders_inert_poller(self):
        response = self.client.get(reverse("home_rows_artwork_refresh"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="home-artwork-poller"', response.content)
        self.assertNotIn(b'data-live-poll="30"', response.content)

    def test_pending_deferred_rows_keep_poller_armed(self):
        """Rows still loading must not stop the poller before they finish."""
        response = self.client.get(
            reverse("home_rows_artwork_refresh") + "?ids=&pending=3",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'data-live-poll="30"', response.content)
        self.assertIn(b'data-live-first="1"', response.content)

    def _build_cover_row(self):
        from unittest import mock

        from django.core.cache import cache

        from app import home_artwork
        from users import home_screen
        from users.models import HomeScreenRow

        cache.clear()
        self.addCleanup(cache.clear)
        row = HomeScreenRow.objects.create(user=self.user, media_type="music", row_type="library_query")
        with mock.patch.object(
            home_screen, "_build_row_section", return_value={"row_id": row.id, "poll_for_covers": True}
        ):
            home_screen._cached_row_section(self.user, row, "music", 14)
        return row, home_artwork

    def test_first_poll_after_a_build_does_not_rebuild_unchanged_rows(self):
        """The page just built these rows; with no new cover the poll must not redo them."""
        from unittest import mock

        row, home_artwork = self._build_cover_row()
        with mock.patch("users.home_screen.build_home_page_groups") as rebuild:
            rows, poll_ids, _pending = home_artwork.refresh_home_artwork(self.user, {row.id}, 0)
        rebuild.assert_not_called()
        self.assertEqual((rows, poll_ids), ([], [row.id]))

    def test_a_cover_that_arrived_since_the_build_still_rebuilds(self):
        from unittest import mock

        row, home_artwork = self._build_cover_row()
        with (
            mock.patch.object(home_artwork, "artwork_cover_fingerprint", return_value=(0, 0, 99)),
            mock.patch("users.home_screen.build_home_page_groups", return_value=[]) as rebuild,
        ):
            home_artwork.refresh_home_artwork(self.user, {row.id}, 0)
        rebuild.assert_called_once()

    def test_rows_return_as_oob_swaps_and_poller_stops_when_covered(self):
        # A music-family row with artwork present should not keep polling.
        from users.home_screen import ensure_home_screen_rows

        anime_item = Item.objects.create(
            media_id="910",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Poll Anime",
            image="http://example.com/image.jpg",
        )
        Anime.objects.create(
            item=anime_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=1,
        )
        rows = ensure_home_screen_rows(self.user)
        anime_row = next(
            row
            for row in rows
            if row.enabled and row.media_type == MediaTypes.ANIME.value
        )

        response = self.client.get(
            reverse("home_rows_artwork_refresh") + f"?ids={anime_row.id}",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            f'id="home-music-row-artwork-{anime_row.id}"'.encode(),
            response.content,
        )
        self.assertIn(b'hx-swap-oob="outerHTML"', response.content)
        # No rows still need covers, so the poller must come back inert.
        self.assertNotIn(b'data-live-poll="30"', response.content)
