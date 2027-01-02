"""Discover Languages: preference rules, caches, feeds and the two ways to save."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.discover import cache_repo, language, tab_cache
from app.discover.providers.tmdb_adapter import TMDbDiscoverAdapter
from app.discover.providers.trakt_adapter import TraktDiscoverAdapter
from app.discover.schemas import CandidateItem
from app.discover.service import get_discover_rows, get_live_row
from app.models import Item, MediaTypes, Movie, Sources, Status

CHOICES = [("", "Server default"), ("en", "English"), ("fr", "French")]
MOVIE = MediaTypes.MOVIE.value


def _candidate(media_id, languages, media_type=MOVIE):
    return CandidateItem(
        media_type=media_type,
        source=Sources.TMDB.value,
        media_id=media_id,
        title=f"Title {media_id}",
        image="http://example.com/x.jpg",
        languages=languages,
    )


def _pool():
    return [
        _candidate("1", ["en"]),
        _candidate("2", ["fr", "en"]),
        _candidate("3", []),
        _candidate("4", ["fr"]),
    ]


def _ids(candidates):
    return [candidate.media_id for candidate in candidates]


class ApplyLanguagePreferenceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="reader")

    def _apply(self, mode, codes, media_type=MOVIE, row_key="trending_right_now"):
        self.user.discover_language_mode = mode
        self.user.discover_languages = codes
        return _ids(
            language.apply_language_preference(self.user, media_type, row_key, _pool()),
        )

    def test_all_is_the_default_and_changes_nothing(self):
        self.assertEqual(self.user.discover_language_mode, "all")
        self.assertEqual(self._apply("all", ["fr"]), ["1", "2", "3", "4"])

    def test_prefer_moves_matches_first_and_keeps_order(self):
        self.assertEqual(self._apply("prefer", ["fr"]), ["2", "4", "1", "3"])

    def test_only_matches_any_reported_language_and_drops_unknown(self):
        self.assertEqual(self._apply("only", ["en"]), ["1", "2"])
        self.assertEqual(self._apply("only", ["en", "fr"]), ["1", "2", "4"])

    def test_no_selected_language_means_all(self):
        self.assertEqual(self._apply("only", []), ["1", "2", "3", "4"])

    def test_own_library_rows_and_other_media_types_are_untouched(self):
        for row_key in ("clear_out_next", "comfort_rewatches"):
            self.assertEqual(
                self._apply("only", ["fr"], row_key=row_key), ["1", "2", "3", "4"]
            )
        self.assertEqual(
            self._apply("only", ["fr"], media_type=MediaTypes.ANIME.value),
            ["1", "2", "3", "4"],
        )

    def test_tracked_titles_stay_even_without_a_match(self):
        item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MOVIE,
            title="Planned",
            image="http://example.com/x.jpg",
        )
        Movie.objects.bulk_create(
            [Movie(user=self.user, item=item, status=Status.PLANNING.value)],
        )
        self.assertEqual(self._apply("only", ["fr"]), ["1", "2", "4"])

    def test_languages_survive_the_row_cache(self):
        candidate = _candidate("9", ["fr", "en"])
        self.assertEqual(
            CandidateItem.from_dict(candidate.to_dict()).languages, ["fr", "en"]
        )


class ProviderLanguageTests(TestCase):
    def test_trakt_reports_spoken_and_original_languages(self):
        candidate = TraktDiscoverAdapter._show_candidate(
            {
                "title": "Lupin",
                "ids": {"tmdb": 96677},
                "language": "fr",
                "languages": ["fr", "en"],
            },
            media_type=MediaTypes.TV.value,
            row_key="trending_right_now",
            source_reason="Trakt",
            popularity=1,
        )
        self.assertEqual(candidate.languages, ["fr", "en"])

    def test_tmdb_lists_report_the_original_language(self):
        adapter = TMDbDiscoverAdapter()
        with patch.object(adapter, "_genre_id_to_name_map", return_value={}):
            candidates = adapter._normalize_results(
                MOVIE,
                [{"id": 1, "title": "Amélie", "original_language": "fr"}],
                row_key="x",
            )
        self.assertEqual(candidates[0].languages, ["fr"])


@patch("app.providers.tmdb.metadata_languages", return_value=CHOICES)
@patch("app.discover.service._provider_row_candidates", return_value=[])
class DiscoverRowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="viewer")
        self.other = get_user_model().objects.create_user(username="other")

    def _trending(self, user):
        rows = get_discover_rows(user, MOVIE, row_keys=["trending_right_now"])
        return _ids(rows[0].items)

    def _choose(self, mode, codes):
        self.user.discover_language_mode = mode
        self.user.discover_languages = codes
        self.user.save()

    def test_a_change_rebuilds_only_that_users_rows(self, provider, _languages):
        provider.side_effect = lambda *_args: _pool()
        self.assertEqual(self._trending(self.user), ["1", "2", "3", "4"])
        self.assertEqual(self._trending(self.other), ["1", "2", "3", "4"])

        self._choose("only", ["fr"])

        self.assertEqual(self._trending(self.user), ["2", "4"])
        self.assertEqual(self._trending(self.other), ["1", "2", "3", "4"])

    def test_rss_feed_rows_are_never_filtered(self, provider, _languages):
        provider.side_effect = lambda *_args: _pool()
        self._choose("only", ["fr"])

        row = get_live_row(self.user, MOVIE, "trending_right_now")

        self.assertEqual(_ids(row.items), ["1", "2", "3", "4"])

    def test_reset_drops_cached_page_and_rows(self, provider, _languages):
        provider.side_effect = lambda *_args: _pool()
        rows = get_discover_rows(self.user, MOVIE, row_keys=["trending_right_now"])
        tab_cache.set_tab_cache(self.user.id, MOVIE, rows)

        tab_cache.reset_for_language_change(self.user.id)

        self.assertEqual(tab_cache.get_tab_cache(self.user.id, MOVIE), (None, False))
        self.assertEqual(
            cache_repo.get_row_cache(self.user.id, MOVIE, "trending_right_now"),
            (None, False),
        )


@patch("app.providers.tmdb.watch_provider_regions", return_value=[("UNSET", "Off")])
@patch("app.providers.tmdb.metadata_languages", return_value=CHOICES)
class SavePreferenceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="saver")
        self.client.force_login(self.user)

    def test_web_form_saves_mode_and_known_languages(self, *_mocks):
        with patch(
            "app.discover.tab_cache.reset_for_language_change"
        ) as reset:
            self.client.post(
                reverse("preferences"),
                {"discover_language_mode": "prefer", "discover_languages": "fr,xx,en"},
            )
        self.user.refresh_from_db()
        self.assertEqual(self.user.discover_language_mode, "prefer")
        self.assertEqual(self.user.discover_languages, ["fr", "en"])
        reset.assert_called_once_with(self.user.pk)

    def test_web_form_without_the_control_keeps_the_choice(self, *_mocks):
        self.user.discover_language_mode = "only"
        self.user.discover_languages = ["fr"]
        self.user.save()
        self.client.post(reverse("preferences"), {"date_format": "m_d_yyyy"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.discover_languages, ["fr"])
        self.assertEqual(self.user.discover_language_mode, "only")

    def test_api_reads_writes_and_rejects_unknown_codes(self, *_mocks):
        url = reverse("api_user_preferences")
        response = self.client.patch(
            url,
            {"discover_language_mode": "only", "discover_languages": ["fr"]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        preferences = response.json()["preferences"]
        self.assertEqual(preferences["discover_language_mode"], "only")
        self.assertEqual(preferences["discover_languages"], ["fr"])

        for bad in (["xx"], "fr"):
            response = self.client.patch(
                url, {"discover_languages": bad}, content_type="application/json"
            )
            self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.discover_languages, ["fr"])

    def test_options_come_from_the_language_list(self, *_mocks):
        response = self.client.get(reverse("api_settings_user_preferences_choices"))
        self.assertEqual(
            response.json()["discover_languages"], [["en", "English"], ["fr", "French"]]
        )
