from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.http import HttpRequest
from django.test import TestCase
from django.utils import timezone

from app.helpers import (
    enrich_items_with_user_data,
    extract_release_datetime,
    form_error_messages,
    minutes_to_hhmm,
    normalize_navigation_url,
    progress_activity,
    redirect_back,
    supports_oauth_redirect,
)
from app.models import Game, Item, MediaTypes, Movie, Sources, Status


class HelpersTest(TestCase):
    """Test helper functions."""

    def test_minutes_to_hhmm(self):
        """Test conversion of minutes to HH:MM format."""
        # Test minutes only
        self.assertEqual(minutes_to_hhmm(30), "30min")

        # Test hours and minutes
        self.assertEqual(minutes_to_hhmm(90), "1h 30min")
        self.assertEqual(minutes_to_hhmm(125), "2h 05min")

        # Test zero
        self.assertEqual(minutes_to_hhmm(0), "0min")

    @patch("app.helpers.url_has_allowed_host_and_scheme")
    @patch("app.helpers.HttpResponseRedirect")
    @patch("app.helpers.redirect")
    def test_redirect_back_with_next(self, _, mock_http_redirect, mock_url_check):
        """Test redirect_back with a 'next' parameter."""
        mock_url_check.return_value = True
        mock_http_redirect.return_value = "redirected"

        request = MagicMock()
        request.GET = {"next": "http://example.com/path?page=2&sort=name"}

        result = redirect_back(request)

        # Check that we redirected to the URL without the page parameter
        mock_http_redirect.assert_called_once()
        redirect_url = mock_http_redirect.call_args[0][0]
        self.assertEqual(redirect_url, "http://example.com/path?sort=name")
        self.assertEqual(result, "redirected")

    @patch("app.helpers.url_has_allowed_host_and_scheme")
    @patch("app.helpers.redirect")
    def test_redirect_back_without_next(self, mock_redirect, mock_url_check):
        """Test redirect_back without a 'next' parameter."""
        mock_url_check.return_value = False
        mock_redirect.return_value = "home_redirect"

        request = MagicMock()
        request.GET = {}

        result = redirect_back(request)

        mock_redirect.assert_called_once_with("home")
        self.assertEqual(result, "home_redirect")

    @patch("app.helpers.url_has_allowed_host_and_scheme")
    @patch("app.helpers.HttpResponseRedirect")
    @patch("app.helpers.redirect")
    def test_redirect_back_uses_post_next(self, _, mock_http_redirect, mock_url_check):
        """Test redirect_back with a POST-backed 'next' parameter."""
        mock_url_check.return_value = True
        mock_http_redirect.return_value = "redirected"

        request = MagicMock()
        request.GET = {}
        request.POST = {
            "next": "/details/tmdb/movie/118340/guardians-of-the-galaxy?page=2"
        }

        result = redirect_back(request)

        mock_http_redirect.assert_called_once_with(
            "/details/tmdb/movie/118340/guardians-of-the-galaxy",
        )
        self.assertEqual(result, "redirected")

    def test_extract_release_datetime_valid_date_string(self):
        """A normal release_date string is parsed into a UTC datetime."""
        result = extract_release_datetime({"release_date": "2020-05-15"})
        self.assertEqual((result.year, result.month, result.day), (2020, 5, 15))

    def test_extract_release_datetime_valid_year_only(self):
        """A plausible year-only value produces January 1st of that year."""
        result = extract_release_datetime({"year": 1999})
        self.assertEqual((result.year, result.month, result.day), (1999, 1, 1))

    def test_extract_release_datetime_rejects_sentinel_year_one_string(self):
        """A year-0001 date string must not produce the OverflowError sentinel."""
        self.assertIsNone(extract_release_datetime({"release_date": "0001-01-01"}))

    def test_extract_release_datetime_rejects_implausible_year(self):
        """An implausible bare year (e.g. 1) must not produce a datetime."""
        self.assertIsNone(extract_release_datetime({"year": 1}))

    def test_normalize_navigation_url_decodes_encoded_query_separators(self):
        """Navigation URLs from modal forms should restore their query separators."""
        self.assertEqual(
            normalize_navigation_url(
                "/medialist/movie%3Fstatus%3DPlanning&sort%3Drelease_date&direction%3Ddesc&layout%3Dgrid",
            ),
            "/medialist/movie?status=Planning&sort=release_date&direction=desc&layout=grid",
        )

    @patch("app.helpers.messages")
    def test_form_error_messages(self, mock_messages):
        """Test form_error_messages function."""
        form = MagicMock()
        form.errors = {
            "title": ["This field is required."],
            "release_date": ["Enter a valid date."],
        }
        request = HttpRequest()

        form_error_messages(form, request)

        # Check that error messages were added
        self.assertEqual(mock_messages.error.call_count, 2)
        mock_messages.error.assert_any_call(request, "Title: This field is required.")
        mock_messages.error.assert_any_call(
            request,
            "Release Date: Enter a valid date.",
        )


class EnrichItemsWithUserDataTest(TestCase):
    """Test the enrich_items_with_user_data function."""

    def setUp(self):
        """Set up test data."""
        self.credentials = {"username": "test", "password": "testpass"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.request = MagicMock()
        self.request.user = self.user

        # Create test items in the database
        self.movie_item = Item.objects.create(
            media_id="238",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Test Movie",
            image="http://example.com/movie.jpg",
        )

        self.season_item = Item.objects.create(
            media_id="67890",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            title="Test TV Show",
            image="http://example.com/show.jpg",
            season_number=1,
        )

        # Create user tracking data for the movie
        self.movie_media = Movie.objects.create(
            item=self.movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            progress=1,
        )

    def test_enrich_items_with_user_data(self):
        """Test enriching items with multiple scenarios."""
        raw_items = [
            # Scenario 1: Existing movie with user tracking data
            {
                "media_id": "238",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Test Movie",
                "image": "http://example.com/movie.jpg",
                "release_date": "2023-01-01",
                "rating": 8.5,
                "genre": "Action",
            },
            # Scenario 2: Existing season without user tracking data
            {
                "media_id": "67890",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.SEASON.value,
                "title": "Test TV Show",
                "season_title": "Season 1",
                "season_number": 1,
                "image": "http://example.com/show.jpg",
            },
            # Scenario 3: Non-existent item (raw data only)
            {
                "media_id": "99999",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Unknown Movie",
                "image": "http://example.com/unknown.jpg",
                "description": "This movie doesn't exist in our database",
            },
        ]

        enriched_items = enrich_items_with_user_data(self.request, raw_items)
        self.assertEqual(len(enriched_items), 3)

        # Scenario 1: Existing movie with user tracking data
        movie_enriched = enriched_items[0]
        self.assertEqual(movie_enriched["media"], self.movie_media)
        self.assertEqual(movie_enriched["item"]["title"], "Test Movie")
        self.assertEqual(movie_enriched["item"]["media_id"], "238")
        # Verify additional properties are preserved
        self.assertEqual(movie_enriched["item"]["release_date"], "2023-01-01")
        self.assertEqual(movie_enriched["item"]["rating"], 8.5)
        self.assertEqual(movie_enriched["item"]["genre"], "Action")

        # Scenario 2: Existing season without user tracking data
        season_enriched = enriched_items[1]
        self.assertEqual(
            season_enriched["media"],
            None,
        )  # No user tracking for this season
        self.assertEqual(
            season_enriched["item"]["season_title"],
            "Season 1",
        )  # Should use season_title
        self.assertEqual(season_enriched["item"]["season_number"], 1)

        # Scenario 3: Non-existent movie (raw data)
        unknown_movie_enriched = enriched_items[2]
        self.assertEqual(
            unknown_movie_enriched["item"]["media_id"],
            raw_items[2]["media_id"],
        )
        self.assertEqual(unknown_movie_enriched["media"], None)
        self.assertEqual(unknown_movie_enriched["item"]["title"], "Unknown Movie")
        self.assertEqual(unknown_movie_enriched["item"]["media_id"], "99999")
        self.assertEqual(
            unknown_movie_enriched["item"]["description"],
            "This movie doesn't exist in our database",
        )

    def test_enrich_items_with_user_data_aggregates_game_progress(self):
        """Ensure game entries aggregate progress across duplicates."""
        game_item = Item.objects.create(
            media_id="game-1",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Test Game",
            image="http://example.com/game.jpg",
        )

        # Older in-progress session
        older_session = Game.objects.create(
            item=game_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=60,
            end_date=timezone.now(),
        )
        Game.objects.filter(id=older_session.id).update(
            created_at=timezone.now() - timedelta(days=2),
        )

        # Newer session
        newer_session = Game.objects.create(
            item=game_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=45,
            end_date=timezone.now(),
        )
        Game.objects.filter(id=newer_session.id).update(
            created_at=timezone.now() - timedelta(days=1),
        )

        raw_items = [
            {
                "media_id": "game-1",
                "source": Sources.IGDB.value,
                "media_type": MediaTypes.GAME.value,
                "title": "Test Game",
                "image": "http://example.com/game.jpg",
            },
        ]

        enriched_items = enrich_items_with_user_data(self.request, raw_items)
        self.assertEqual(len(enriched_items), 1)
        media = enriched_items[0]["media"]
        self.assertIsNotNone(media)
        self.assertEqual(media.aggregated_progress, 105)

    def test_hide_completed_recommendations_enabled(self):
        """Completed recommendations should be hidden when preference is enabled."""
        self.user.hide_completed_recommendations = True
        self.user.save(update_fields=["hide_completed_recommendations"])

        raw_items = [
            {
                "media_id": "238",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Test Movie",
                "image": "http://example.com/movie.jpg",
            },
            {
                "media_id": "99999",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Unknown Movie",
                "image": "http://example.com/unknown.jpg",
            },
        ]

        enriched_items = enrich_items_with_user_data(
            self.request,
            raw_items,
            "recommendations",
        )
        self.assertEqual(len(enriched_items), 1)
        self.assertEqual(enriched_items[0]["item"]["media_id"], "99999")

    def test_hide_completed_recommendations_disabled(self):
        """Recommendations should include completed items when preference is disabled."""
        self.user.hide_completed_recommendations = False
        self.user.save(update_fields=["hide_completed_recommendations"])

        raw_items = [
            {
                "media_id": "238",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Test Movie",
                "image": "http://example.com/movie.jpg",
            },
            {
                "media_id": "99999",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.MOVIE.value,
                "title": "Unknown Movie",
                "image": "http://example.com/unknown.jpg",
            },
        ]

        enriched_items = enrich_items_with_user_data(
            self.request,
            raw_items,
            "recommendations",
        )
        self.assertEqual(len(enriched_items), 2)


class SupportsOAuthRedirect(TestCase):
    """Trakt rejects non-HTTPS redirect URIs unless the host is loopback (#681)."""

    def test_https_is_accepted(self):
        self.assertTrue(supports_oauth_redirect("https://floppy.example.com/import"))

    def test_http_loopback_hosts_are_accepted(self):
        for url in (
            "http://localhost:8000/import",
            "http://127.0.0.1:8000/import",
            "http://127.5.5.5:8000/import",
            "http://[::1]:8000/import",
        ):
            with self.subTest(url=url):
                self.assertTrue(supports_oauth_redirect(url))

    def test_http_lan_address_is_rejected(self):
        self.assertFalse(supports_oauth_redirect("http://192.168.1.50:8000/import"))

    def test_http_hostname_is_rejected(self):
        self.assertFalse(supports_oauth_redirect("http://floppy.local:8000/import"))

    def test_missing_url_is_rejected(self):
        self.assertFalse(supports_oauth_redirect(None))
        self.assertFalse(supports_oauth_redirect(""))

    def test_non_http_scheme_is_rejected(self):
        self.assertFalse(supports_oauth_redirect("ftp://floppy.example.com/import"))


class ProgressActivityTest(TestCase):
    """The progress-time fallback behind every Last Watched ordering."""

    def test_completed_entry_without_watch_date_has_no_activity(self):
        """A completed entry's progress time only records when it was logged."""
        entry = MagicMock(status=Status.COMPLETED.value, progressed_at=timezone.now())
        self.assertIsNone(progress_activity(entry))

    def test_unfinished_entry_uses_its_progress_time(self):
        """An in-progress entry still counts as recently watched."""
        now = timezone.now()
        entry = MagicMock(status=Status.IN_PROGRESS.value, progressed_at=now)
        self.assertEqual(progress_activity(entry), now)

    def test_unplayed_planning_entry_has_no_activity(self):
        """A just-added planned entry was never played (#1797).

        Its progress time is its creation time, so it must not rank as just
        played ahead of an entry actually in progress.
        """
        now = timezone.now()
        entry = MagicMock(
            status=Status.PLANNING.value, progressed_at=now, progress=0
        )
        self.assertIsNone(progress_activity(entry))

    def test_planning_entry_with_recorded_progress_uses_its_progress_time(self):
        """Progress recorded against a planned entry is real play activity."""
        now = timezone.now()
        entry = MagicMock(
            status=Status.PLANNING.value, progressed_at=now, progress=45
        )
        self.assertEqual(progress_activity(entry), now)

    def test_media_list_sort_value_ignores_undated_completion(self):
        """The media list ranks an undated completion below dated and playing ones."""
        from app.media_list_filters import _sort_value

        now = timezone.now()

        def value(**fields):
            media = MagicMock(
                spec=["status", "end_date", "progressed_at", "progress"]
            )
            for name, field in fields.items():
                setattr(media, name, field)
            entry = MagicMock(media=media)
            return _sort_value(entry, "last_watched", None)

        self.assertIsNone(
            value(status=Status.COMPLETED.value, end_date=None, progressed_at=now),
        )
        self.assertIsNone(
            value(
                status=Status.PLANNING.value,
                end_date=None,
                progressed_at=now,
                progress=0,
            ),
        )
        self.assertEqual(
            value(status=Status.IN_PROGRESS.value, end_date=None, progressed_at=now),
            now,
        )
        self.assertEqual(
            value(status=Status.COMPLETED.value, end_date=now, progressed_at=now),
            now,
        )
