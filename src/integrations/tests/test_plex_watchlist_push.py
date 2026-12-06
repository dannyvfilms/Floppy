"""Tests for the Plex watchlist push: API calls, resolution, and the panel."""

from datetime import UTC, datetime, timezone
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.models import CollectionEntry, Item, MediaTypes, Sources
from app.services.metadata_resolution import AnimeTMDBIdentity
from integrations import plex as plex_api
from integrations import plex_watchlist_push_views
from integrations.models import PlexAccount, PlexWatchlistSyncItem
from integrations.plex_watchlist_push import (
    PUSH_MEDIA_TYPES,
    PlexTarget,
    PlexWatchlistPushError,
    candidate_guids,
    cloud_rating_key,
    resolve_target_item,
    target_from_metadata,
    toggle_watchlist,
)

User = get_user_model()

CLOUD_KEY = "5d776884e7e43f001e052d7c"


def _response(status=200, payload=None):
    response = MagicMock()
    response.status_code = status
    response.headers = {"Content-Type": "application/json"}
    response.json.return_value = payload if payload is not None else {}
    return response


def _cloud_entry(kind="movie", rating_key=CLOUD_KEY, extra_guids=()):
    return {
        "ratingKey": rating_key,
        "type": kind,
        "guid": f"plex://{kind}/{rating_key}",
        "Guid": [{"id": f"plex://{kind}/{rating_key}"}, *extra_guids],
    }


def _search_response(entries):
    """Wrap rows in the Discover v2 search envelope the API really returns."""
    return {
        "MediaContainer": {
            "SearchResults": [
                {"SearchResult": [{"Metadata": entry} for entry in entries]}
            ]
        }
    }


def _metadata_response(guids):
    """Wrap a metadata detail payload the way the API returns it."""
    return {
        "MediaContainer": {
            "Metadata": [{"Guid": [{"id": guid} for guid in guids]}],
        }
    }


def _search_row(title, year, kind="movie", rating_key=CLOUD_KEY):
    """A search row as Plex really sends it: only a plex:// guid, no Guid[]."""
    return {
        "ratingKey": rating_key,
        "type": kind,
        "guid": f"plex://{kind}/{rating_key}",
        "title": title,
        "year": year,
    }


class PlexWatchlistPushApiTests(TestCase):
    """The Plex endpoints the feature relies on, mocked at the socket."""

    @patch("integrations.plex.requests.put")
    def test_add_to_watchlist_puts_rating_key_to_discover(self, mock_put):
        mock_put.return_value = _response(200)
        plex_api.add_to_watchlist("token", CLOUD_KEY)
        args, kwargs = mock_put.call_args
        self.assertEqual(args[0], f"{plex_api.WATCHLIST_ACTIONS_URL}/addToWatchlist")
        self.assertEqual(kwargs["params"], {"ratingKey": CLOUD_KEY})

    @patch("integrations.plex.requests.put")
    def test_auth_failure_is_reported_as_expired(self, mock_put):
        mock_put.return_value = _response(401)
        with self.assertRaises(plex_api.PlexAuthError):
            plex_api.remove_from_watchlist("token", CLOUD_KEY)

    @patch("integrations.plex.requests.put")
    def test_server_error_raises_client_error(self, mock_put):
        mock_put.return_value = _response(502)
        with self.assertRaises(plex_api.PlexClientError):
            plex_api.add_to_watchlist("token", CLOUD_KEY)

    @patch("integrations.plex.requests.get")
    def test_watchlisted_at_reads_membership_from_watchlist_section(self, mock_get):
        mock_get.return_value = _response(
            200,
            {
                "MediaContainer": {
                    "Metadata": [{"ratingKey": CLOUD_KEY, "watchlistedAt": 1751000000}],
                    "totalSize": 1,
                }
            },
        )
        self.assertEqual(plex_api.watchlisted_at("token", CLOUD_KEY), "1751000000")

    @patch("integrations.plex.requests.get")
    def test_watchlisted_at_absent_when_section_lacks_key(self, mock_get):
        mock_get.return_value = _response(
            200,
            {"MediaContainer": {"Metadata": [{"ratingKey": "other"}], "totalSize": 1}},
        )
        self.assertIsNone(plex_api.watchlisted_at("token", CLOUD_KEY))

    @patch("integrations.plex.requests.get")
    def test_search_cloud_items_flattens_nested_results(self, mock_get):
        mock_get.return_value = _response(
            200,
            _search_response([_cloud_entry()]),
        )
        entries = plex_api.search_cloud_items("token", "Inception", kind="movie")
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], plex_api.CLOUD_SEARCH_URL)
        self.assertEqual(kwargs["params"]["searchTypes"], "movies")
        self.assertEqual(kwargs["params"]["searchProviders"], "discover")
        self.assertEqual(entries[0]["ratingKey"], CLOUD_KEY)

    @patch("integrations.plex.requests.get")
    def test_fetch_cloud_metadata_exposes_external_guids(self, mock_get):
        mock_get.return_value = _response(
            200, _metadata_response(["imdb://tt5622316", "tmdb://85077"])
        )
        metadata = plex_api.fetch_cloud_metadata("token", CLOUD_KEY)
        args, _ = mock_get.call_args
        self.assertIn(f"/library/metadata/{CLOUD_KEY}", args[0])
        self.assertEqual(metadata["Guid"][1]["id"], "tmdb://85077")


class PlexWatchlistPushServiceTests(TestCase):
    def setUp(self):
        # The route-level cloud-key cache outlives a test case; start each one
        # with no remembered key so resolution is exercised, not skipped.
        cache.clear()
        self.user = User.objects.create_user(username="john", password="pw")
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.movie = Item.objects.create(
            source=Sources.TMDB.value,
            media_id="603",
            media_type=MediaTypes.MOVIE.value,
            title="Inception",
            provider_external_ids={"imdb_id": "tt1375666"},
            release_datetime=datetime(2010, 7, 16, tzinfo=UTC),
        )
        self.show = Item.objects.create(
            source=Sources.TMDB.value,
            media_id="1399",
            media_type=MediaTypes.TV.value,
            title="Game of Thrones",
            provider_external_ids={},
        )

    def test_resolve_target_item_maps_season_to_show_row(self):
        found = resolve_target_item(Sources.TMDB.value, MediaTypes.SEASON.value, "1399")
        self.assertEqual(found, self.show)

    def test_resolve_target_item_refuses_other_sources(self):
        self.assertIsNone(resolve_target_item("igdb", MediaTypes.MOVIE.value, "603"))

    def test_candidate_guids_include_tmdb_and_imdb(self):
        self.assertEqual(
            candidate_guids(self.movie), ["imdb://tt1375666", "tmdb://603"]
        )

    def test_metadata_target_gears_guids_to_the_route_id(self):
        target = target_from_metadata(
            MediaTypes.SEASON.value,
            "1399",
            {
                "title": "Game of Thrones",
                "provider_external_ids": {"imdb_id": "tt0944947", "tvdb_id": "121361"},
            },
        )
        self.assertEqual(
            candidate_guids(target),
            ["imdb://tt0944947", "tmdb://1399", "tvdb://121361"],
        )
        self.assertEqual(PUSH_MEDIA_TYPES[target.media_type], "show")

    @patch("integrations.plex.requests.get")
    def test_transient_target_does_not_create_an_item(self, mock_get):
        mock_get.return_value = _response(
            200,
            _search_response([_cloud_entry(extra_guids=[{"id": "imdb://tt1375666"}])]),
        )
        target = target_from_metadata(
            MediaTypes.MOVIE.value,
            "1595124",
            {
                "title": "Steps",
                "provider_external_ids": {"imdb_id": "tt1375666"},
                "release_date": "2026-11-20",
            },
        )
        before = Item.objects.count()
        self.assertEqual(cloud_rating_key(target, "token"), CLOUD_KEY)
        self.assertEqual(Item.objects.count(), before)
        self.assertFalse(Item.objects.filter(media_id="1595124").exists())

    def test_stored_cloud_key_avoids_the_network(self):
        self.movie.provider_external_ids = {"plex_cloud_key": "stored-key"}
        self.movie.save()
        self.movie.refresh_from_db()
        with patch("integrations.plex.requests.get") as mock_get:
            key = cloud_rating_key(self.movie, "token")
        self.assertEqual(key, "stored-key")
        mock_get.assert_not_called()

    @patch("integrations.plex.requests.get")
    def test_lookup_by_external_ids_caches_cloud_key(self, mock_get):
        mock_get.return_value = _response(
            200,
            _search_response([_cloud_entry(extra_guids=[{"id": "imdb://tt1375666"}])]),
        )
        key = cloud_rating_key(self.movie, "token")
        self.assertEqual(key, CLOUD_KEY)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.provider_external_ids["plex_cloud_key"], CLOUD_KEY)

    @patch("integrations.plex.requests.get")
    def test_strict_match_needs_an_external_id_agreement(self, mock_get):
        same_name = _cloud_entry(extra_guids=[{"id": "imdb://tt0000000"}])
        same_name["title"] = "Inception"
        mock_get.return_value = _response(200, _search_response([same_name]))
        with self.assertRaisesMessage(PlexWatchlistPushError, "could not match"):
            cloud_rating_key(self.movie, "token")

    @patch("integrations.plex.requests.get")
    def test_id_less_row_matches_only_on_title_and_year(self, mock_get):
        matching = _cloud_entry()
        matching["title"] = "Inception"
        matching["year"] = 2010
        mock_get.return_value = _response(200, _search_response([matching]))
        self.assertEqual(cloud_rating_key(self.movie, "token"), CLOUD_KEY)

    @patch("integrations.plex.requests.get")
    def test_id_less_row_with_wrong_year_is_refused(self, mock_get):
        lookalike = _cloud_entry()
        lookalike["title"] = "Inception"
        lookalike["year"] = 1946
        mock_get.return_value = _response(200, _search_response([lookalike]))
        with self.assertRaisesMessage(PlexWatchlistPushError, "could not match"):
            cloud_rating_key(self.movie, "token")
        self.movie.refresh_from_db()
        self.assertNotIn("plex_cloud_key", self.movie.provider_external_ids)

    @patch("integrations.plex.requests.get")
    def test_ambiguous_id_less_rows_are_refused(self, mock_get):
        twins = []
        for key in ("k1", "k2"):
            twin = _cloud_entry(rating_key=key)
            twin["title"] = "Inception"
            twin["year"] = 2010
            twins.append(twin)
        mock_get.return_value = _response(200, _search_response(twins))
        with self.assertRaisesMessage(PlexWatchlistPushError, "could not match"):
            cloud_rating_key(self.movie, "token")

    @patch("integrations.plex.requests.get")
    def test_unmatched_title_raises_without_side_effects(self, mock_get):
        def side_effect(url, **kwargs):
            return _response(200, _search_response([_cloud_entry(rating_key="zz")]))

        mock_get.side_effect = side_effect
        with self.assertRaisesMessage(PlexWatchlistPushError, "could not match"):
            cloud_rating_key(self.movie, "token")
        self.movie.refresh_from_db()
        self.assertNotIn("plex_cloud_key", self.movie.provider_external_ids)

    @patch("integrations.plex.requests.put")
    @patch("integrations.plex.requests.get")
    def test_toggle_adds_when_absent_and_removes_when_present(self, mock_get, mock_put):
        def state_get(url, **kwargs):
            if "watchlist/all" in url:
                entries = [{"ratingKey": CLOUD_KEY}] if state_get.on_watchlist else []
                return _response(
                    200,
                    {
                        "MediaContainer": {
                            "Metadata": entries,
                            "totalSize": len(entries),
                        }
                    },
                )
            return _response(
                200,
                _search_response(
                    [_cloud_entry(extra_guids=[{"id": "imdb://tt1375666"}])]
                ),
            )

        state_get.on_watchlist = False
        mock_get.side_effect = state_get
        mock_put.return_value = _response(200)

        self.assertTrue(toggle_watchlist(self.user, self.movie))
        self.assertIn("addToWatchlist", mock_put.call_args.args[0])

        state_get.on_watchlist = True
        self.assertFalse(toggle_watchlist(self.user, self.movie))
        self.assertIn("removeFromWatchlist", mock_put.call_args.args[0])

    def test_toggle_without_account_raises(self):
        PlexAccount.objects.filter(user=self.user).delete()
        self.user.refresh_from_db()
        with self.assertRaisesMessage(PlexWatchlistPushError, "Connect Plex"):
            toggle_watchlist(self.user, self.movie)

    @patch("integrations.plex.requests.get")
    def test_search_rows_without_guids_are_proven_by_metadata(self, mock_get):
        """Plex search rows only carry plex:// guids; identity comes from detail."""
        rows = [
            _search_row("Possession", 1981, rating_key="rk1981"),
            _search_row("Possession", 2027, rating_key="rk2027"),
        ]

        def plex_get(url, **kwargs):
            if "/library/metadata/" in url:
                rating_key = url.rsplit("/", 1)[-1]
                guids = ["tmdb://1303855"] if rating_key == "rk2027" else ["tmdb://999"]
                return _response(200, _metadata_response(guids))
            return _response(200, _search_response(rows))

        mock_get.side_effect = plex_get
        target = target_from_metadata(
            MediaTypes.MOVIE.value,
            "1303855",
            {"title": "Possession", "release_date": "2027-01-15"},
        )
        self.assertEqual(cloud_rating_key(target, "token"), "rk2027")

    @patch("integrations.plex.requests.get")
    def test_year_hint_finds_a_row_the_plain_search_misses(self, mock_get):
        def plex_get(url, **kwargs):
            if "/library/metadata/" in url:
                return _response(200, _metadata_response(["tmdb://1303855"]))
            if kwargs["params"]["query"].endswith("2027"):
                return _response(
                    200,
                    _search_response(
                        [_search_row("Possession", 2027, "movie", "rk2027")]
                    ),
                )
            return _response(
                200,
                _search_response(
                    [
                        _search_row("Possession", 1981, "movie", "rk1981"),
                        _search_row("The Possession", 2012, "movie", "rk2012"),
                    ]
                ),
            )

        mock_get.side_effect = plex_get
        target = target_from_metadata(
            MediaTypes.MOVIE.value,
            "1303855",
            {"title": "Possession", "release_date": "2027-01-15"},
        )
        self.assertEqual(cloud_rating_key(target, "token"), "rk2027")

    @patch("integrations.plex.requests.get")
    def test_external_ids_override_a_year_disagreement(self, mock_get):
        """Plex and TMDB date shows differently; a GUID match still decides."""
        rows = [_search_row("The Chosen", 2017, "show", "rkchosen")]

        def plex_get(url, **kwargs):
            if "/library/metadata/" in url:
                return _response(
                    200, _metadata_response(["imdb://tt5622316", "tmdb://85077"])
                )
            return _response(200, _search_response(rows))

        mock_get.side_effect = plex_get
        target = target_from_metadata(
            MediaTypes.TV.value,
            "85077",
            {"title": "The Chosen", "first_air_date": "2019-04-21"},
        )
        self.assertEqual(cloud_rating_key(target, "token"), "rkchosen")

    @patch("integrations.plex.requests.get")
    def test_metadata_ids_that_do_not_agree_are_refused(self, mock_get):
        rows = [_search_row("Inception", 2010, "movie", "rk2010")]

        def plex_get(url, **kwargs):
            if "/library/metadata/" in url:
                return _response(
                    200, _metadata_response(["imdb://tt0000000", "tmdb://999"])
                )
            return _response(200, _search_response(rows))

        mock_get.side_effect = plex_get
        with self.assertRaisesMessage(PlexWatchlistPushError, "could not match"):
            cloud_rating_key(self.movie, "token")
        self.movie.refresh_from_db()
        self.assertNotIn("plex_cloud_key", self.movie.provider_external_ids)

    @patch("integrations.plex.requests.get")
    def test_watchlist_ledger_guid_skips_the_catalog(self, mock_get):
        """An imported watchlist row already holds Plex's own cloud GUID."""
        PlexWatchlistSyncItem.objects.create(
            user=self.user, item=self.movie, plex_guid="movie/ledgerkey"
        )
        key = cloud_rating_key(self.movie, "token", user=self.user)
        self.assertEqual(key, "ledgerkey")
        mock_get.assert_not_called()
        self.movie.refresh_from_db()
        self.assertEqual(
            self.movie.provider_external_ids["plex_cloud_key"], "ledgerkey"
        )

    @patch("integrations.plex.requests.get")
    def test_server_copy_guid_skips_the_catalog(self, mock_get):
        """A library copy's server metadata carries its cloud GUID."""
        CollectionEntry.objects.create(
            user=self.user,
            item=self.movie,
            plex_rating_key="123",
            plex_uri="http://plex.local:32400",
        )
        mock_get.return_value = _response(
            200, _metadata_response(["plex://movie/serverkey", "imdb://tt1375666"])
        )
        key = cloud_rating_key(self.movie, "token", user=self.user)
        self.assertEqual(key, "serverkey")
        urls = [call.args[0] for call in mock_get.call_args_list]
        self.assertTrue(urls)
        self.assertTrue(all("plex.local" in url for url in urls))

    @patch("integrations.plex.requests.get")
    def test_route_cache_skips_a_repeat_lookup(self, mock_get):
        """An untracked title has no row, so the route cache holds its key."""
        mock_get.return_value = _response(
            200,
            _search_response([_cloud_entry(extra_guids=[{"id": "imdb://tt1375666"}])]),
        )
        target = target_from_metadata(
            MediaTypes.MOVIE.value,
            "603",
            {"title": "Inception", "provider_external_ids": {"imdb_id": "tt1375666"}},
        )
        self.assertEqual(cloud_rating_key(target, "token"), CLOUD_KEY)
        mock_get.reset_mock()
        self.assertEqual(cloud_rating_key(target, "token"), CLOUD_KEY)
        mock_get.assert_not_called()


class PlexWatchlistPanelViewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="john", password="pw")
        self.movie = Item.objects.create(
            source=Sources.TMDB.value,
            media_id="603",
            media_type=MediaTypes.MOVIE.value,
            title="Inception",
            provider_external_ids={"plex_cloud_key": CLOUD_KEY},
        )
        self.url = reverse("api_media_plex_watchlist", args=["movie", "tmdb", "603"])

    def test_anonymous_is_refused(self):
        self.assertIn(self.client.get(self.url).status_code, (401, 403))

    def test_without_plex_account_is_404(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_untracked_title_renders_a_panel_from_provider_metadata(self):
        """A Discover title has no Item row; the panel must still work."""
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        metadata = {
            "title": "Steps",
            "provider_external_ids": {"imdb_id": "tt1375666"},
            "release_date": "2026-11-20",
        }

        def plex_get(url, **kwargs):
            if "watchlist/all" in url:
                return _response(
                    200, {"MediaContainer": {"Metadata": [], "totalSize": 0}}
                )
            return _response(
                200,
                _search_response(
                    [_cloud_entry(extra_guids=[{"id": "imdb://tt1375666"}])]
                ),
            )

        with (
            patch(
                "integrations.plex_watchlist_push_views.services.get_media_metadata",
                return_value=metadata,
            ),
            patch("integrations.plex.requests.get", side_effect=plex_get),
        ):
            response = self.client.get(
                reverse("api_media_plex_watchlist", args=["movie", "tmdb", "1595124"])
            )

        self.assertEqual(response.status_code, 200)
        self.assertIs(response.json()["on_watchlist"], False)
        self.assertContains(
            response,
            "tv.plex.provider.discover/details?key=%2Flibrary%2Fmetadata%2F"
            + CLOUD_KEY,
        )
        self.assertFalse(Item.objects.filter(media_id="1595124").exists())

    def test_metadata_failure_still_renders_a_panel(self):
        """A failure is a 200 payload carrying the reason, not a failed request."""
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        with patch(
            "integrations.plex_watchlist_push_views.services.get_media_metadata",
            side_effect=RuntimeError("tmdb down"),
        ):
            response = self.client.get(reverse("api_media_plex_watchlist", args=["movie", "tmdb", "999"]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Could not load this title", response.json()["error"])

    def test_definitive_resolution_failure_shows_its_own_reason(self):
        """A no-match (e.g. an anime with no TMDB identity) must not be masked
        behind a generic metadata-load message.
        """
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        with patch(
            "integrations.plex_watchlist_push_views._resolve_target",
            side_effect=PlexWatchlistPushError(
                "Plex could not identify this anime: no exact TMDB match."
            ),
        ):
            response = self.client.get(reverse("api_media_plex_watchlist", args=["anime", "tmdb", "61990"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Plex could not identify this anime: no exact TMDB match."
        )
        self.assertNotIn("Could not load this title", response.json()["error"])

    @patch("integrations.plex.requests.get")
    def test_get_offers_add_when_absent(self, mock_get):
        mock_get.return_value = _response(
            200, {"MediaContainer": {"Metadata": [], "totalSize": 0}}
        )  # empty watchlist -> not watchlisted
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertIs(response.json()["on_watchlist"], False)
        self.assertContains(
            response,
            "tv.plex.provider.discover/details?key=%2Flibrary%2Fmetadata%2F"
            + CLOUD_KEY,
        )
        self.assertNotIn("section/watchlist", response.json()["url"])

    @patch("integrations.plex.requests.put")
    @patch("integrations.plex.requests.get")
    def test_post_toggles_and_reports_resulting_state(self, mock_get, mock_put):
        states = iter(
            [
                _response(200, {"MediaContainer": {"Metadata": [], "totalSize": 0}}),
                _response(
                    200,
                    {
                        "MediaContainer": {
                            "Metadata": [{"ratingKey": CLOUD_KEY}],
                            "totalSize": 1,
                        }
                    },
                ),
            ]
        )
        mock_get.side_effect = lambda *args, **kwargs: next(states)
        mock_put.return_value = _response(200)
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        response = self.client.post(self.url)
        self.assertIs(response.json()["on_watchlist"], True)
        self.assertIn("addToWatchlist", mock_put.call_args.args[0])

    @patch("integrations.plex.requests.get")
    def test_plex_failure_shows_a_short_error_keeps_panel(self, mock_get):
        mock_get.side_effect = plex_api.PlexClientError("Could not reach Plex.")
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.json()["error"], "Could not reach Plex.")


class PlexAnimeRouteTests(TestCase):
    """MAL anime routes resolve to Plex through their TMDB identity."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="john", password="pw")
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        self.anime = Item.objects.create(
            source=Sources.MAL.value,
            media_id="63367",
            media_type=MediaTypes.ANIME.value,
            title="Dragon Ball Super: Beerus",
        )
        self.url = reverse("api_media_plex_watchlist", args=["anime", "mal", "63367"])

    def test_mapping_identity_builds_a_tmdb_target(self):
        identity = AnimeTMDBIdentity(media_id="312359", media_type="tv")
        metadata = {
            "title": "Dragon Ball Super: Beerus",
            "provider_external_ids": {"tmdb_id": "312359"},
        }
        with (
            patch(
                "integrations.plex_watchlist_push_views.metadata_resolution"
                ".resolve_mal_tmdb_identity",
                return_value=identity,
            ),
            patch(
                "integrations.plex_watchlist_push_views.services.get_media_metadata",
                return_value=metadata,
            ),
        ):
            target = plex_watchlist_push_views._resolve_target(
                "anime", 63367, self.user, Sources.MAL.value
            )
        self.assertEqual(target.media_id, "312359")
        self.assertEqual(target.media_type, MediaTypes.TV.value)
        self.assertEqual(target.source, Sources.TMDB.value)
        self.assertEqual(target.external_ids["tmdb_id"], "312359")
        self.assertEqual(target.cache_item, self.anime)

    @patch("integrations.plex.requests.get")
    def test_panel_renders_for_a_mapped_anime(self, mock_get):
        identity = AnimeTMDBIdentity(media_id="312359", media_type="tv")
        metadata = {
            "title": "Dragon Ball Super: Beerus",
            "provider_external_ids": {"tmdb_id": "312359"},
        }

        def plex_get(url, **kwargs):
            if "watchlist/all" in url:
                return _response(
                    200, {"MediaContainer": {"Metadata": [], "totalSize": 0}}
                )
            if "/library/metadata/" in url:
                return _response(200, _metadata_response(["tmdb://312359"]))
            return _response(
                200,
                _search_response(
                    [_search_row("Dragon Ball Super: Beerus", 2026, "show", "rkanime")]
                ),
            )

        mock_get.side_effect = plex_get
        with (
            patch(
                "integrations.plex_watchlist_push_views.metadata_resolution"
                ".resolve_mal_tmdb_identity",
                return_value=identity,
            ),
            patch(
                "integrations.plex_watchlist_push_views.services.get_media_metadata",
                return_value=metadata,
            ),
        ):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dragon Ball Super: Beerus")
        self.assertIs(response.json()["on_watchlist"], False)

    def test_unmapped_anime_uses_a_unique_exact_tmdb_match(self):
        mal_metadata = {
            "title": "Dragon Ball Super: Beerus",
            "release_date": "2026-10-20",
        }
        tmdb_metadata = {
            "title": "Dragon Ball Super: Beerus",
            "provider_external_ids": {"tmdb_id": "312359"},
        }

        def get_metadata(media_type, media_id, source, **kwargs):
            if source == Sources.MAL.value:
                return mal_metadata
            return tmdb_metadata

        results = {
            "results": [
                {
                    "media_id": 312359,
                    "title": "Dragon Ball Super: Beerus",
                    "original_title": "Dragon Ball Super: Beerus",
                    "localized_title": "Dragon Ball Super: Beerus",
                    "year": None,
                }
            ]
        }
        with (
            patch(
                "integrations.plex_watchlist_push_views.metadata_resolution"
                ".resolve_mal_tmdb_identity",
                return_value=None,
            ),
            patch(
                "integrations.plex_watchlist_push_views.services.get_media_metadata",
                side_effect=get_metadata,
            ),
            patch(
                "integrations.plex_watchlist_push_views.tmdb.search",
                side_effect=lambda media_type, query, page: (
                    results if media_type == MediaTypes.TV.value else {"results": []}
                ),
            ) as mock_search,
        ):
            target = plex_watchlist_push_views._resolve_target(
                "anime", 63367, self.user, Sources.MAL.value
            )
        self.assertEqual(target.media_id, "312359")
        self.assertEqual(mock_search.call_count, 2)  # tv then movie

    def test_ambiguous_exact_matches_are_refused(self):
        mal_metadata = {"title": "Same Name", "release_date": "2020-01-01"}
        rows = {
            "results": [
                {
                    "media_id": 10,
                    "title": "Same Name",
                    "year": 2020,
                }
            ]
        }
        with (
            patch(
                "integrations.plex_watchlist_push_views.metadata_resolution"
                ".resolve_mal_tmdb_identity",
                return_value=None,
            ),
            patch(
                "integrations.plex_watchlist_push_views.services.get_media_metadata",
                return_value=mal_metadata,
            ),
            patch(
                "integrations.plex_watchlist_push_views.tmdb.search",
                return_value=rows,
            ),
        ):
            with self.assertRaisesMessage(PlexWatchlistPushError, "identify"):
                plex_watchlist_push_views._resolve_target(
                    "anime", 63367, self.user, Sources.MAL.value
                )


class PlexExtrasViewTests(TestCase):
    """The deferred Plex Discover chip in the detail links popup."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="john", password="pw")
        PlexAccount.objects.create(user=self.user, plex_token="token")
        self.client.force_login(self.user)
        self.movie = Item.objects.create(
            source=Sources.TMDB.value,
            media_id="603",
            media_type=MediaTypes.MOVIE.value,
            title="Inception",
            provider_external_ids={"plex_cloud_key": CLOUD_KEY},
        )
        self.url = reverse("plex_extras", args=["movie", 603])

    def test_renders_the_discover_chip_from_a_cached_key(self):
        with patch("integrations.plex.requests.get") as mock_get:
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ">Plex</span>")
        self.assertContains(
            response,
            "tv.plex.provider.discover/details?key=%2Flibrary%2Fmetadata%2F"
            + CLOUD_KEY,
        )
        mock_get.assert_not_called()

    def test_anonymous_renders_the_chip_from_a_stored_key(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ">Plex</span>")

    def test_anonymous_searches_the_catalog_without_a_token(self):
        self.client.logout()
        target = PlexTarget(
            media_id="1595124",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Inception",
            external_ids={"imdb_id": "tt1375666"},
        )

        def fake_get(url, *args, **kwargs):
            if "/library/search" in str(url):
                return _response(
                    200, _search_response([_search_row("Inception", 2010)])
                )
            return _response(200, _metadata_response(["imdb://tt1375666"]))

        with (
            patch(
                "integrations.plex_watchlist_push_views._resolve_target",
                return_value=target,
            ),
            patch("integrations.plex.requests.get", side_effect=fake_get) as mock_get,
        ):
            first = self.client.get(reverse("plex_extras", args=["movie", 1595124]))
            second = self.client.get(reverse("plex_extras", args=["movie", 1595124]))
        self.assertEqual(first.status_code, 200)
        self.assertContains(first, ">Plex</span>")
        self.assertContains(second, ">Plex</span>")
        # The second load reuses the shared route cache, so no re-search.
        self.assertEqual(mock_get.call_count, 2)

    def test_no_match_is_remembered_and_not_retried(self):
        with (
            patch(
                "integrations.plex_watchlist_push_views._resolve_target",
                side_effect=PlexWatchlistPushError("Plex could not match"),
            ),
            patch("integrations.plex.requests.get") as mock_get,
        ):
            first = self.client.get(reverse("plex_extras", args=["movie", 1595124]))
            mock_get.assert_not_called()
            second = self.client.get(reverse("plex_extras", args=["movie", 1595124]))
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertNotContains(second, ">Plex</span>")

    @patch("integrations.plex.requests.get")
    def test_transient_failure_is_not_cached(self, mock_get):
        other = Item.objects.create(
            source=Sources.TMDB.value,
            media_id="27205",
            media_type=MediaTypes.MOVIE.value,
            title="Inception",
            provider_external_ids={"imdb_id": "tt1375666"},
        )
        url = reverse("plex_extras", args=["movie", other.media_id])
        mock_get.side_effect = plex_api.PlexClientError("Could not reach Plex.")
        first = self.client.get(url)
        self.assertNotContains(first, ">Plex</span>")

        mock_get.side_effect = None
        mock_get.return_value = _response(
            200,
            _search_response([_cloud_entry(extra_guids=[{"id": "imdb://tt1375666"}])]),
        )
        second = self.client.get(url)
        self.assertContains(second, ">Plex</span>")
