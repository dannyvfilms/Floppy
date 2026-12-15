import asyncio
import json
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings, tag

from app.credits import _normalize_credit_rows
from app.models import Episode, Item, MediaTypes, Sources
from app.providers import (
    comicvine,
    hardcover,
    igdb,
    mal,
    mangaupdates,
    manual,
    openlibrary,
    services,
    tmdb,
    tvdb,
)

mock_path = Path(__file__).resolve().parent.parent / "mock_data"


class Metadata(TestCase):
    """Test the external API calls for media details."""

    @tag("network")
    def test_anime(self):
        """Test the metadata method for anime."""
        response = mal.anime("1")
        self.assertEqual(response["title"], "Cowboy Bebop")
        self.assertEqual(response["details"]["start_date"], "1998-04-03")
        self.assertEqual(response["details"]["status"], "Finished")
        self.assertEqual(response["details"]["episodes"], 26)

    @patch("requests.Session.get")
    def test_anime_unknown(self, mock_data):
        """Test the metadata method for anime with mostly unknown data."""
        with Path(mock_path / "metadata_anime_unknown.json").open() as file:
            anime_response = json.load(file)
        mock_data.return_value.json.return_value = anime_response
        mock_data.return_value.status_code = 200

        # anime without picture, synopsis, duration, or number of episodes
        response = mal.anime("0")
        self.assertEqual(response["title"], "Unknown Example")
        self.assertEqual(response["image"], settings.IMG_NONE)
        self.assertEqual(response["synopsis"], "No synopsis available.")
        self.assertEqual(response["details"]["episodes"], None)
        self.assertEqual(response["details"]["runtime"], None)

    @tag("network")
    def test_manga(self):
        """Test the metadata method for manga."""
        response = mal.manga("1")
        self.assertEqual(response["title"], "Monster")
        self.assertEqual(response["details"]["start_date"], "1994-12-05")
        self.assertEqual(response["details"]["status"], "Finished")
        self.assertEqual(response["details"]["number_of_chapters"], 162)

    @tag("network")
    def test_mangaupdates(self):
        """Test the metadata method for manga from mangaupdates."""
        response = mangaupdates.manga("72274276213")
        self.assertEqual(response["title"], "Monster")
        self.assertEqual(response["details"]["year"], "1994")
        self.assertEqual(response["details"]["format"], "Manga")

    @tag("network")
    def test_tv(self):
        """Test the metadata method for TV shows."""
        response = tmdb.tv("1396")
        self.assertEqual(response["title"], "Breaking Bad")
        self.assertEqual(
            response["details"]["first_air_date"].date().isoformat(), "2008-01-20"
        )
        self.assertEqual(response["details"]["status"], "Ended")
        self.assertEqual(response["details"]["episodes"], 62)

    def test_tmdb_original_title_does_not_backfill_from_random_alternative_when_original_exists(
        self,
    ):
        response = {
            "title": "The Sound of Music",
            "original_title": "The Sound of Music",
            "alternative_titles": {
                "titles": [
                    {"iso_3166_1": "JP", "title": "サウンド・オブ・ミュージック"},
                ],
            },
        }

        self.assertEqual(tmdb.get_original_title(response), "The Sound of Music")

    @patch("app.providers.tvdb.build_specials_season")
    @patch("app.providers.tmdb.get_tvdb_episode_image_map")
    @patch("app.providers.tmdb.services.api_request")
    @override_settings(TVDB_API_KEY="test-tvdb-key")
    def test_tv_with_seasons_adds_specials_when_tmdb_lacks_season_zero(
        self,
        mock_api_request,
        mock_get_tvdb_episode_image_map,
        mock_build_specials_season,
    ):
        """TV details should synthesize season 0 only from TVDB-linked fallback data."""
        tmdb.cache.clear()
        mock_get_tvdb_episode_image_map.return_value = {
            "1": "https://example.com/s0e1.jpg",
        }
        mock_build_specials_season.return_value = {
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.SEASON.value,
            "media_id": "114410",
            "title": "Chainsaw Man",
            "original_title": "Chainsaw Man",
            "localized_title": "Chainsaw Man",
            "season_title": "Specials",
            "season_number": 0,
            "max_progress": 1,
            "image": "https://example.com/s0.jpg",
            "synopsis": "TVDB-only special.",
            "details": {"episodes": 1},
            "episodes": [
                {
                    "episode_number": 1,
                    "air_date": "2022-10-04T00:00:00+00:00",
                    "still_path": None,
                    "image": "https://example.com/s0e1.jpg",
                    "name": "Special 1",
                    "overview": "TVDB-only special.",
                    "runtime": 12,
                },
            ],
            "providers": {},
            "source_url": "https://www.thetvdb.com/dereferrer/series/10196540",
            "tvdb_id": "10196540",
            "external_links": {
                "TVDB": "https://www.thetvdb.com/dereferrer/series/10196540",
            },
        }

        def _mock_api_request(
            source,
            _method,
            url,
            params=None,
            headers=None,
        ):
            if source == Sources.TMDB.value and url.endswith("/tv/114410"):
                return {
                    "id": 114410,
                    "name": "Chainsaw Man",
                    "original_name": "Chainsaw Man",
                    "poster_path": "/chainsaw.jpg",
                    "overview": "A test show",
                    "genres": [],
                    "vote_average": 8.4,
                    "vote_count": 10,
                    "production_companies": [],
                    "production_countries": [],
                    "spoken_languages": [],
                    "recommendations": {"results": []},
                    "external_ids": {"tvdb_id": "10196540"},
                    "watch/providers": {"results": {}},
                    "aggregate_credits": {"cast": [], "crew": []},
                    "alternative_titles": {"results": []},
                    "episode_run_time": [24],
                    "first_air_date": "2022-10-12",
                    "last_air_date": "2022-12-28",
                    "status": "Returning Series",
                    "number_of_seasons": 1,
                    "number_of_episodes": 12,
                    "seasons": [
                        {
                            "season_number": 1,
                            "name": "Season 1",
                            "air_date": "2022-10-12",
                            "episode_count": 12,
                            "poster_path": None,
                        },
                    ],
                }

            raise AssertionError(f"Unexpected request in test: {source} {url}")

        mock_api_request.side_effect = _mock_api_request

        result = tmdb.tv_with_seasons("114410", [0])
        processed_episodes = tmdb.process_episodes(result["season/0"], [])

        self.assertEqual(result["season/0"]["season_title"], "Specials")
        self.assertEqual(result["season/0"]["details"]["episodes"], 1)
        self.assertEqual(
            result["season/0"]["source_url"],
            "https://www.thetvdb.com/dereferrer/series/10196540",
        )
        self.assertTrue(
            any(
                season.get("season_number") == 0
                for season in result["related"]["seasons"]
            ),
        )
        self.assertEqual(processed_episodes[0]["title"], "Special 1")
        self.assertEqual(
            processed_episodes[0]["image"],
            "https://example.com/s0e1.jpg",
        )
        self.assertEqual(
            processed_episodes[0]["air_date"].date().isoformat(),
            "2022-10-04",
        )
        mock_build_specials_season.assert_called_once()

    @patch("app.providers.tvdb.build_specials_season")
    @patch("app.providers.tmdb.services.api_request")
    @override_settings(TVDB_API_KEY="")
    def test_tv_with_seasons_skips_specials_fallback_when_tvdb_unconfigured(
        self,
        mock_api_request,
        mock_build_specials_season,
    ):
        """TMDB TV details should not invoke TVDB specials fallback when disabled."""
        tmdb.cache.clear()

        def _mock_api_request(source, _method, url, params=None):
            if source == Sources.TMDB.value and url.endswith("/tv/114410"):
                return {
                    "id": 114410,
                    "name": "Chainsaw Man",
                    "original_name": "Chainsaw Man",
                    "poster_path": "/chainsaw.jpg",
                    "overview": "A test show",
                    "genres": [],
                    "vote_average": 8.4,
                    "vote_count": 10,
                    "production_companies": [],
                    "production_countries": [],
                    "spoken_languages": [],
                    "recommendations": {"results": []},
                    "external_ids": {"tvdb_id": "10196540"},
                    "watch/providers": {"results": {}},
                    "aggregate_credits": {"cast": [], "crew": []},
                    "alternative_titles": {"results": []},
                    "episode_run_time": [24],
                    "first_air_date": "2022-10-12",
                    "last_air_date": "2022-12-28",
                    "status": "Returning Series",
                    "number_of_seasons": 1,
                    "number_of_episodes": 12,
                    "seasons": [
                        {
                            "season_number": 1,
                            "name": "Season 1",
                            "air_date": "2022-10-12",
                            "episode_count": 12,
                            "poster_path": None,
                        },
                    ],
                }

            raise AssertionError(f"Unexpected request in test: {source} {url}")

        mock_api_request.side_effect = _mock_api_request

        result = tmdb.tv_with_seasons("114410", [0])

        self.assertEqual(result["tvdb_id"], "10196540")
        self.assertNotIn("season/0", result)
        mock_build_specials_season.assert_not_called()

    @patch("app.helpers.get_tmdb_backdrop_image")
    @patch("app.providers.tmdb.get_tvdb_episode_image_map")
    def test_process_episodes_prefers_tvdb_art_before_backdrop(
        self,
        mock_get_tvdb_episode_image_map,
        mock_get_tmdb_backdrop_image,
    ):
        mock_get_tvdb_episode_image_map.return_value = {
            "1": "https://example.com/tvdb-episode.jpg",
        }
        mock_get_tmdb_backdrop_image.return_value = "https://example.com/backdrop.jpg"

        result = tmdb.process_episodes(
            {
                "media_id": "1668",
                "tvdb_id": "998877",
                "season_number": 1,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Episode 1",
                        "overview": "",
                        "runtime": None,
                        "still_path": None,
                    },
                ],
            },
            [],
        )

        self.assertEqual(result[0]["image"], "https://example.com/tvdb-episode.jpg")
        self.assertEqual(result[0]["image_source"], "fallback")

    @patch("app.helpers.get_tmdb_backdrop_image")
    @patch("app.providers.tmdb.get_tvdb_episode_image_map")
    def test_process_episodes_uses_tvdb_art_when_tmdb_season_payload_lacks_tvdb_id(
        self,
        mock_get_tvdb_episode_image_map,
        mock_get_tmdb_backdrop_image,
    ):
        """Episode fallback should still ask TVDB when a TMDB season payload is missing tvdb_id."""
        mock_get_tvdb_episode_image_map.return_value = {
            "1": "https://example.com/tvdb-episode.jpg",
        }
        mock_get_tmdb_backdrop_image.return_value = "https://example.com/backdrop.jpg"

        result = tmdb.process_episodes(
            {
                "media_id": "294737",
                "season_number": 1,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Episode 1",
                        "overview": "",
                        "runtime": None,
                        "still_path": None,
                    },
                ],
            },
            [],
        )

        self.assertEqual(result[0]["image"], "https://example.com/tvdb-episode.jpg")
        self.assertEqual(result[0]["image_source"], "fallback")
        mock_get_tvdb_episode_image_map.assert_called_once_with(
            None,
            1,
            tmdb_media_id="294737",
        )

    @patch("app.helpers.get_tmdb_backdrop_image")
    @patch("app.providers.tmdb.get_tvdb_episode_image_map")
    def test_process_episodes_keeps_season_source(
        self,
        mock_get_tvdb_episode_image_map,
        mock_get_tmdb_backdrop_image,
    ):
        """TVDB season payloads must not be relabelled as TMDB episodes.

        Stamping TMDB on them points episode track/detail routes at
        /tmdb/<tvdb_id>, which 404s at TMDB.
        """
        mock_get_tvdb_episode_image_map.return_value = {}
        mock_get_tmdb_backdrop_image.return_value = None

        season_metadata = {
            "media_id": "480759",
            "source": Sources.TVDB.value,
            "season_number": 1,
            "episodes": [
                {
                    "episode_number": 1,
                    "name": "Episode 1",
                    "overview": "",
                    "runtime": None,
                    "still_path": None,
                },
            ],
        }

        result = tmdb.process_episodes(season_metadata, [])
        self.assertEqual(result[0]["source"], Sources.TVDB.value)

        # A payload without an explicit source still defaults to TMDB.
        del season_metadata["source"]
        result = tmdb.process_episodes(season_metadata, [])
        self.assertEqual(result[0]["source"], Sources.TMDB.value)

    @patch("app.helpers.get_tmdb_backdrop_image")
    def test_process_episodes_uses_show_backdrop_when_still_missing(
        self,
        mock_get_tmdb_backdrop_image,
    ):
        mock_get_tmdb_backdrop_image.return_value = "https://example.com/backdrop.jpg"

        result = tmdb.process_episodes(
            {
                "media_id": "1668",
                "season_number": 1,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Episode 1",
                        "overview": "",
                        "runtime": None,
                        "still_path": None,
                    },
                ],
            },
            [],
        )

        self.assertEqual(result[0]["image"], "https://example.com/backdrop.jpg")
        self.assertEqual(result[0]["image_source"], "fallback")

    @patch("app.helpers.get_tmdb_backdrop_image")
    def test_process_episodes_marks_missing_art_when_no_backdrop_exists(
        self,
        mock_get_tmdb_backdrop_image,
    ):
        mock_get_tmdb_backdrop_image.return_value = None

        result = tmdb.process_episodes(
            {
                "media_id": "1668",
                "season_number": 1,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Episode 1",
                        "overview": "",
                        "runtime": None,
                        "still_path": None,
                    },
                ],
            },
            [],
        )

        self.assertEqual(result[0]["image"], settings.IMG_NONE)
        self.assertEqual(result[0]["image_source"], "none")

    @patch("app.providers.tvdb.build_specials_season")
    @patch("app.providers.tmdb.services.api_request")
    @override_settings(TVDB_API_KEY="test-tvdb-key")
    def test_tv_with_seasons_ignores_missing_tvdb_specials_payload(
        self,
        mock_api_request,
        mock_build_specials_season,
    ):
        """Missing TVDB specials payloads should not crash season 0 fallback."""
        tmdb.cache.clear()
        mock_build_specials_season.return_value = None

        def _mock_api_request(source, _method, url, params=None):
            if source == Sources.TMDB.value and url.endswith("/tv/114410"):
                return {
                    "id": 114410,
                    "name": "Chainsaw Man",
                    "original_name": "Chainsaw Man",
                    "poster_path": "/chainsaw.jpg",
                    "overview": "A test show",
                    "genres": [],
                    "vote_average": 8.4,
                    "vote_count": 10,
                    "production_companies": [],
                    "production_countries": [],
                    "spoken_languages": [],
                    "recommendations": {"results": []},
                    "external_ids": {"tvdb_id": "10196540"},
                    "watch/providers": {"results": {}},
                    "aggregate_credits": {"cast": [], "crew": []},
                    "alternative_titles": {"results": []},
                    "episode_run_time": [24],
                    "first_air_date": "2022-10-12",
                    "last_air_date": "2022-12-28",
                    "status": "Returning Series",
                    "number_of_seasons": 1,
                    "number_of_episodes": 12,
                    "seasons": [
                        {
                            "season_number": 1,
                            "name": "Season 1",
                            "air_date": "2022-10-12",
                            "episode_count": 12,
                            "poster_path": None,
                        },
                    ],
                }

            raise AssertionError(f"Unexpected request in test: {source} {url}")

        mock_api_request.side_effect = _mock_api_request

        result = tmdb.tv_with_seasons("114410", [0])

        self.assertEqual(result["tvdb_id"], "10196540")
        self.assertNotIn("season/0", result)
        mock_build_specials_season.assert_called_once()

    @patch("app.providers.tvdb.build_specials_season")
    @patch("app.providers.tmdb.services.api_request")
    @override_settings(TVDB_API_KEY="test-tvdb-key")
    def test_tv_with_seasons_normalizes_string_season_zero(
        self,
        mock_api_request,
        mock_build_specials_season,
    ):
        """String season numbers from routes should still trigger specials fallback."""
        tmdb.cache.clear()
        mock_build_specials_season.return_value = {
            "source": Sources.TMDB.value,
            "media_type": MediaTypes.SEASON.value,
            "media_id": "114410",
            "title": "Chainsaw Man",
            "original_title": "Chainsaw Man",
            "localized_title": "Chainsaw Man",
            "season_title": "Specials",
            "season_number": 0,
            "max_progress": 1,
            "image": "https://example.com/s0.jpg",
            "synopsis": "TVDB-only special.",
            "details": {"episodes": 1},
            "episodes": [
                {
                    "episode_number": 1,
                    "air_date": "2022-10-04T00:00:00+00:00",
                    "still_path": None,
                    "image": "https://example.com/s0e1.jpg",
                    "name": "Special 1",
                    "overview": "TVDB-only special.",
                    "runtime": 12,
                },
            ],
            "providers": {},
            "source_url": "https://www.thetvdb.com/dereferrer/series/10196540",
            "tvdb_id": "10196540",
            "external_links": {
                "TVDB": "https://www.thetvdb.com/dereferrer/series/10196540",
            },
        }

        def _mock_api_request(source, _method, url, params=None):
            if source == Sources.TMDB.value and url.endswith("/tv/114410"):
                return {
                    "id": 114410,
                    "name": "Chainsaw Man",
                    "original_name": "Chainsaw Man",
                    "poster_path": "/chainsaw.jpg",
                    "overview": "A test show",
                    "genres": [],
                    "vote_average": 8.4,
                    "vote_count": 10,
                    "production_companies": [],
                    "production_countries": [],
                    "spoken_languages": [],
                    "recommendations": {"results": []},
                    "external_ids": {"tvdb_id": "10196540"},
                    "watch/providers": {"results": {}},
                    "aggregate_credits": {"cast": [], "crew": []},
                    "alternative_titles": {"results": []},
                    "episode_run_time": [24],
                    "first_air_date": "2022-10-12",
                    "last_air_date": "2022-12-28",
                    "status": "Returning Series",
                    "number_of_seasons": 1,
                    "number_of_episodes": 12,
                    "seasons": [
                        {
                            "season_number": 1,
                            "name": "Season 1",
                            "air_date": "2022-10-12",
                            "episode_count": 12,
                            "poster_path": None,
                        },
                    ],
                }

            raise AssertionError(f"Unexpected request in test: {source} {url}")

        mock_api_request.side_effect = _mock_api_request

        result = tmdb.tv_with_seasons("114410", ["0"])

        self.assertEqual(result["season/0"]["season_title"], "Specials")
        self.assertEqual(result["season/0"]["max_progress"], 1)
        mock_build_specials_season.assert_called_once()

    @patch("app.providers.tmdb.services.api_request")
    def test_tv_with_seasons_handles_missing_season_watch_providers(
        self,
        mock_api_request,
    ):
        """A season without TMDB provider data should still be cached."""
        tmdb.cache.clear()
        mock_api_request.return_value = {
            "id": 330881,
            "name": "Monster",
            "original_name": "Monster",
            "poster_path": None,
            "overview": "A test show.",
            "genres": [],
            "vote_average": 8.0,
            "vote_count": 10,
            "production_companies": [],
            "production_countries": [],
            "spoken_languages": [],
            "recommendations": {"results": []},
            "external_ids": {"tvdb_id": "12345"},
            "watch/providers": {"results": {}},
            "aggregate_credits": {"cast": [], "crew": []},
            "alternative_titles": {"results": []},
            "episode_run_time": [24],
            "first_air_date": "2004-04-07",
            "last_air_date": "2005-09-28",
            "status": "Ended",
            "number_of_seasons": 2,
            "number_of_episodes": 74,
            "seasons": [
                {
                    "season_number": 2,
                    "name": "Season 2",
                    "air_date": "2005-01-01",
                    "episode_count": 1,
                    "poster_path": None,
                },
            ],
            "season/2": {
                "name": "Season 2",
                "overview": "Season overview",
                "season_number": 2,
                "poster_path": None,
                "air_date": "2005-01-01",
                "vote_average": 8.0,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Episode 1",
                        "overview": "Episode overview",
                        "still_path": None,
                        "runtime": 24,
                        "vote_count": 10,
                        "air_date": "2005-01-01",
                    },
                ],
            },
        }

        result = tmdb.tv_with_seasons("330881", [2])

        self.assertEqual(result["season/2"]["season_number"], 2)
        self.assertEqual(result["season/2"]["providers"], {})

    @patch("app.providers.tvdb._request")
    def test_tvdb_episode_map_normalizes_precise_airstamps(
        self,
        mock_request,
    ):
        """TVDB episode maps should prefer precise default-order airstamps."""
        cache.clear()
        mock_request.return_value = {
            "data": {
                "episodes": [
                    {
                        "seasonNumber": 1,
                        "number": 1,
                        "aired": "2022-10-04T22:00:00+00:00",
                    },
                ],
            },
        }

        result = tvdb.get_episode_airstamp_map("10196540")

        self.assertEqual(result["1_1"], "2022-10-04T22:00:00+00:00")
        mock_request.assert_called_once()

    @patch("app.providers.tmdb.services.api_request")
    def test_tv_with_seasons_refreshes_cached_tvdb_id_when_fetching_uncached_season(
        self,
        mock_api_request,
    ):
        """Season fetches should refresh stale TMDB show external ids from the same response."""
        tmdb.cache.clear()
        tmdb.cache.set(
            f"{Sources.TMDB.value}_{MediaTypes.TV.value}_294737",
            {
                "media_id": "294737",
                "title": "Guz Khan's Custom Cars",
                "original_title": "Guz Khan's Custom Cars",
                "localized_title": "Guz Khan's Custom Cars",
                "image": "https://example.com/show.jpg",
                "synopsis": "A test show.",
                "genres": [],
                "tvdb_id": None,
                "external_links": {},
            },
        )
        mock_api_request.return_value = {
            "id": 294737,
            "name": "Guz Khan's Custom Cars",
            "original_name": "Guz Khan's Custom Cars",
            "poster_path": "/show.jpg",
            "overview": "A test show.",
            "genres": [],
            "vote_average": 0,
            "vote_count": 0,
            "production_companies": [],
            "production_countries": [],
            "spoken_languages": [],
            "recommendations": {"results": []},
            "external_ids": {"tvdb_id": "468632"},
            "watch/providers": {"results": {}},
            "aggregate_credits": {"cast": [], "crew": []},
            "alternative_titles": {"results": []},
            "episode_run_time": [44],
            "first_air_date": "2026-01-19",
            "last_air_date": "2026-03-09",
            "status": "Returning Series",
            "number_of_seasons": 1,
            "number_of_episodes": 8,
            "seasons": [
                {
                    "season_number": 1,
                    "name": "Season 1",
                    "air_date": "2026-01-19",
                    "episode_count": 8,
                    "poster_path": "/season1.jpg",
                },
            ],
            "season/1": {
                "name": "Season 1",
                "overview": "Season overview",
                "season_number": 1,
                "poster_path": "/season1.jpg",
                "air_date": "2026-01-19",
                "vote_average": 0,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Episode 1",
                        "overview": "Episode overview",
                        "still_path": None,
                        "runtime": 44,
                        "vote_count": 0,
                        "air_date": "2026-01-19",
                    },
                ],
            },
            "season/1/watch/providers": {"results": {}},
        }

        result = tmdb.tv_with_seasons("294737", [1])

        self.assertEqual(result["tvdb_id"], "468632")
        self.assertEqual(result["season/1"]["tvdb_id"], "468632")
        self.assertEqual(
            tmdb.cache.get(f"{Sources.TMDB.value}_{MediaTypes.TV.value}_294737")[
                "tvdb_id"
            ],
            "468632",
        )

    @patch("app.providers.tmdb.services.api_request")
    def test_tv_with_seasons_keeps_cached_show_credits_when_refreshing_seasons(
        self,
        mock_api_request,
    ):
        """Season fetches should keep cached TMDB show credits intact."""
        tmdb.cache.clear()
        tv_cache_key = f"{Sources.TMDB.value}_{MediaTypes.TV.value}_1396"
        tmdb.cache.set(
            tv_cache_key,
            {
                "media_id": "1396",
                "source": Sources.TMDB.value,
                "media_type": MediaTypes.TV.value,
                "title": "Breaking Bad",
                "original_title": "Breaking Bad",
                "localized_title": "Breaking Bad",
                "image": "https://example.com/breaking-bad.jpg",
                "synopsis": "A chemistry teacher turns to crime.",
                "genres": [],
                "details": {"episodes": 62},
                "cast": [
                    {
                        "person_id": "10",
                        "name": "John Actor",
                        "role": "Walter White",
                    },
                ],
                "crew": [
                    {
                        "person_id": "11",
                        "name": "Jane Director",
                        "role": "Director",
                        "department": "Directing",
                    },
                ],
                "studios_full": [],
                "related": {"seasons": []},
                "tvdb_id": "81189",
                "external_links": {},
            },
        )

        def _mock_api_request(source, _method, url, params=None):
            self.assertEqual(source, Sources.TMDB.value)
            self.assertEqual(url, "https://api.themoviedb.org/3/tv/1396")
            self.assertIn("season/1", params["append_to_response"])
            self.assertIn("season/1/credits", params["append_to_response"])

            response = {
                "id": 1396,
                "name": "Breaking Bad",
                "original_name": "Breaking Bad",
                "poster_path": "/breaking-bad.jpg",
                "overview": "A chemistry teacher turns to crime.",
                "genres": [],
                "vote_average": 9.5,
                "vote_count": 1000,
                "production_companies": [],
                "production_countries": [],
                "spoken_languages": [],
                "recommendations": {"results": []},
                "external_ids": {"tvdb_id": "81189"},
                "watch/providers": {"results": {}},
                "episode_run_time": [47],
                "first_air_date": "2008-01-20",
                "last_air_date": "2013-09-29",
                "status": "Ended",
                "number_of_seasons": 5,
                "number_of_episodes": 62,
                "seasons": [
                    {
                        "season_number": 1,
                        "name": "Season 1",
                        "air_date": "2008-01-20",
                        "episode_count": 7,
                        "poster_path": "/season1.jpg",
                    },
                ],
                "season/1": {
                    "name": "Season 1",
                    "overview": "Season overview",
                    "season_number": 1,
                    "poster_path": "/season1.jpg",
                    "air_date": "2008-01-20",
                    "vote_average": 9.0,
                    "episodes": [
                        {
                            "episode_number": 1,
                            "name": "Pilot",
                            "overview": "Episode overview",
                            "still_path": None,
                            "runtime": 58,
                            "vote_count": 100,
                            "air_date": "2008-01-20",
                        },
                    ],
                },
                "season/1/credits": {
                    "cast": [
                        {
                            "id": 12,
                            "name": "Season Actor",
                            "profile_path": None,
                            "known_for_department": "Acting",
                            "gender": 2,
                            "order": 0,
                            "character": "Season Character",
                        },
                    ],
                    "crew": [
                        {
                            "id": 13,
                            "name": "Season Director",
                            "profile_path": None,
                            "known_for_department": "Directing",
                            "gender": 1,
                            "department": "Directing",
                            "order": 0,
                            "job": "Director",
                        },
                    ],
                },
                "season/1/watch/providers": {"results": {}},
            }

            if "aggregate_credits" in params["append_to_response"]:
                response["aggregate_credits"] = {
                    "cast": [
                        {
                            "id": 10,
                            "name": "John Actor",
                            "profile_path": None,
                            "known_for_department": "Acting",
                            "gender": 2,
                            "order": 0,
                            "roles": [
                                {
                                    "character": "Walter White",
                                    "episode_count": 62,
                                },
                            ],
                        },
                    ],
                    "crew": [
                        {
                            "id": 11,
                            "name": "Jane Director",
                            "profile_path": None,
                            "known_for_department": "Directing",
                            "gender": 1,
                            "department": "Directing",
                            "order": 0,
                            "jobs": [{"job": "Director"}],
                        },
                    ],
                }

            if "alternative_titles" in params["append_to_response"]:
                response["alternative_titles"] = {"results": []}

            return response

        mock_api_request.side_effect = _mock_api_request

        result = tmdb.tv_with_seasons("1396", [1])

        self.assertEqual(result["cast"][0]["name"], "John Actor")
        self.assertEqual(result["cast"][0]["role"], "Walter White")
        self.assertEqual(result["crew"][0]["name"], "Jane Director")
        self.assertEqual(result["crew"][0]["role"], "Director")
        self.assertEqual(result["season/1"]["cast"][0]["name"], "Season Actor")
        self.assertEqual(result["season/1"]["cast"][0]["role"], "Season Character")
        self.assertEqual(result["season/1"]["crew"][0]["name"], "Season Director")
        self.assertEqual(result["season/1"]["crew"][0]["role"], "Director")
        self.assertEqual(tmdb.cache.get(tv_cache_key)["cast"][0]["name"], "John Actor")
        self.assertEqual(
            tmdb.cache.get(tv_cache_key)["crew"][0]["name"],
            "Jane Director",
        )

    @patch("app.providers.tmdb.services.api_request")
    def test_tv_with_seasons_batches_requests_within_tmdb_append_limit(
        self,
        mock_api_request,
    ):
        """Season fetches should split large TV batches before TMDB rejects them."""
        tmdb.cache.clear()

        def _build_season_payload(season_number):
            episode_date = f"2024-01-{season_number:02d}"
            return {
                "name": f"Season {season_number}",
                "overview": f"Season {season_number} overview",
                "season_number": season_number,
                "poster_path": f"/season{season_number}.jpg",
                "air_date": episode_date,
                "vote_average": 0,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": f"Episode {season_number}-1",
                        "overview": "Episode overview",
                        "still_path": None,
                        "runtime": 29,
                        "vote_count": 0,
                        "air_date": episode_date,
                    },
                ],
            }

        tv_response = {
            "id": 61746,
            "name": "Inside No. 9",
            "original_name": "Inside No. 9",
            "poster_path": "/inside-no-9.jpg",
            "overview": "A test show.",
            "genres": [],
            "vote_average": 8.0,
            "vote_count": 10,
            "production_companies": [],
            "production_countries": [],
            "spoken_languages": [],
            "recommendations": {"results": []},
            "external_ids": {"tvdb_id": "12345"},
            "watch/providers": {"results": {}},
            "aggregate_credits": {"cast": [], "crew": []},
            "alternative_titles": {"results": []},
            "episode_run_time": [29],
            "first_air_date": "2014-05-07",
            "last_air_date": "2023-05-17",
            "status": "Ended",
            "number_of_seasons": 8,
            "number_of_episodes": 8,
            "seasons": [],
        }
        for season_number in range(1, 9):
            tv_response["seasons"].append(
                {
                    "season_number": season_number,
                    "name": f"Season {season_number}",
                    "air_date": f"2024-01-{season_number:02d}",
                    "episode_count": 1,
                    "poster_path": f"/season{season_number}.jpg",
                },
            )
            tv_response[f"season/{season_number}"] = _build_season_payload(
                season_number,
            )
            tv_response[f"season/{season_number}/watch/providers"] = {
                "results": {},
            }

        append_requests = []

        def _mock_api_request(source, _method, url, params=None):
            self.assertEqual(source, Sources.TMDB.value)
            self.assertEqual(url, "https://api.themoviedb.org/3/tv/61746")
            append_to_response = params["append_to_response"]
            append_requests.append(append_to_response)
            self.assertLessEqual(len(append_to_response.split(",")), 20)
            return tv_response

        mock_api_request.side_effect = _mock_api_request

        result = tmdb.tv_with_seasons("61746", list(range(1, 9)))

        self.assertEqual(len(append_requests), 2)
        self.assertEqual(result["title"], "Inside No. 9")
        self.assertIn("season/8", result)
        self.assertEqual(result["season/8"]["season_number"], 8)

        # The base show fields (recommendations, external_ids,
        # aggregate_credits, alternative_titles, watch/providers) don't
        # change between batches for the same show, so they should only be
        # requested on the first batch and reused for the rest (#512).
        # Compare exact comma-separated tokens (not substrings), since
        # "watch/providers" is also a suffix of the per-season
        # "season/N/watch/providers" append token.
        base_fields = set(tmdb.TV_DETAIL_APPEND_RESPONSES.split(","))
        first_batch_fields = set(append_requests[0].split(","))
        second_batch_fields = set(append_requests[1].split(","))
        self.assertTrue(
            base_fields.issubset(first_batch_fields),
            "First batch should request the base show fields.",
        )
        self.assertFalse(
            base_fields & second_batch_fields,
            "Subsequent batches should not re-request the base show fields.",
        )

    @patch("app.providers.tvdb.search")
    @patch("app.providers.tmdb.services.api_request")
    @override_settings(TVDB_API_KEY="test-tvdb-key")
    def test_tv_with_seasons_resolves_missing_tvdb_id_from_exact_tvdb_title_match(
        self,
        mock_api_request,
        mock_tvdb_search,
    ):
        """Season fetches should recover a missing TMDB TVDB id from an exact TVDB title match."""
        tmdb.cache.clear()
        mock_tvdb_search.return_value = {
            "results": [
                {
                    "media_id": "468632",
                    "title": "Guz Khan's Custom Cars",
                    "year": "2026",
                },
            ],
        }
        mock_api_request.return_value = {
            "id": 294737,
            "name": "Guz Khan's Custom Cars",
            "original_name": "Guz Khan's Custom Cars",
            "poster_path": "/show.jpg",
            "overview": "A test show.",
            "genres": [],
            "vote_average": 0,
            "vote_count": 0,
            "production_companies": [],
            "production_countries": [],
            "spoken_languages": [],
            "recommendations": {"results": []},
            "external_ids": {},
            "watch/providers": {"results": {}},
            "aggregate_credits": {"cast": [], "crew": []},
            "alternative_titles": {"results": []},
            "episode_run_time": [44],
            "first_air_date": "2026-01-19",
            "last_air_date": "2026-03-09",
            "status": "Returning Series",
            "number_of_seasons": 1,
            "number_of_episodes": 8,
            "seasons": [
                {
                    "season_number": 1,
                    "name": "Season 1",
                    "air_date": "2026-01-19",
                    "episode_count": 8,
                    "poster_path": "/season1.jpg",
                },
            ],
            "season/1": {
                "name": "Season 1",
                "overview": "Season overview",
                "season_number": 1,
                "poster_path": "/season1.jpg",
                "air_date": "2026-01-19",
                "vote_average": 0,
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Episode 1",
                        "overview": "Episode overview",
                        "still_path": None,
                        "runtime": 44,
                        "vote_count": 0,
                        "air_date": "2026-01-19",
                    },
                ],
            },
            "season/1/watch/providers": {"results": {}},
        }

        result = tmdb.tv_with_seasons("294737", [1])

        self.assertEqual(result["tvdb_id"], "468632")
        self.assertEqual(result["season/1"]["tvdb_id"], "468632")
        self.assertEqual(tmdb.get_tvdb_id_override("294737"), "468632")
        self.assertEqual(
            tmdb.cache.get(f"{Sources.TMDB.value}_{MediaTypes.TV.value}_294737")[
                "tvdb_id"
            ],
            "468632",
        )
        mock_tvdb_search.assert_called_once_with(
            MediaTypes.TV.value,
            "Guz Khan's Custom Cars",
            1,
        )

    @patch("app.providers.tmdb.services.api_request")
    def test_verified_series_id_uses_the_addressed_series_assertion(self, request):
        tmdb.set_tvdb_id_override("1396", "9999")
        self.addCleanup(cache.clear)
        request.return_value = {"id": 1396, "tvdb_id": 81189}
        self.assertEqual(tmdb.verified_tvdb_series_id("1396"), "81189")
        self.assertEqual(request.call_args.args, (
            Sources.TMDB.value, "GET", f"{tmdb.base_url}/tv/1396/external_ids",
        ))
        for payload in (
            None, [], {}, {"tvdb_id": 81189}, {"id": 1, "tvdb_id": 81189},
            {"id": "1396", "tvdb_id": 81189}, {"id": 1396, "tvdb_id": None},
            {"id": 1396, "tvdb_id": -1}, {"id": 1396, "tvdb_id": True},
            {"id": 1396, "tvdb_id": "81189/episodes/3"},
        ):
            with self.subTest(payload=payload):
                request.return_value = payload
                self.assertIsNone(tmdb.verified_tvdb_series_id("1396"))
        request.reset_mock()
        for invalid in (None, "", "0", "01", "12/season/1", "\N{FULLWIDTH DIGIT ONE}"):
            with self.subTest(invalid=invalid):
                self.assertIsNone(tmdb.verified_tvdb_series_id(invalid))
        request.assert_not_called()

    @patch("app.providers.tvdb.search")
    @override_settings(TVDB_API_KEY="test-tvdb-key")
    def test_resolve_tvdb_id_for_tmdb_show_uses_existing_tvdb_id_without_search(
        self,
        mock_tvdb_search,
    ):
        """The TMDB->TVDB resolver should prefer an existing TVDB id from metadata."""
        result = tmdb.resolve_tvdb_id_for_tmdb_show(
            "294737",
            {
                "title": "Guz Khan's Custom Cars",
                "tvdb_id": "468632",
                "details": {"first_air_date": "2026-01-19"},
            },
        )

        self.assertEqual(result, "468632")
        mock_tvdb_search.assert_not_called()

    @patch("app.providers.tvdb.search")
    @override_settings(TVDB_API_KEY="test-tvdb-key")
    def test_resolve_tvdb_id_for_tmdb_show_searches_exact_tvdb_title_match(
        self,
        mock_tvdb_search,
    ):
        """The TMDB->TVDB resolver should fall back to exact TVDB title matching."""
        tmdb.cache.clear()
        mock_tvdb_search.return_value = {
            "results": [
                {
                    "media_id": "468632",
                    "title": "Guz Khan's Custom Cars",
                    "year": "2026",
                },
            ],
        }

        result = tmdb.resolve_tvdb_id_for_tmdb_show(
            "294737",
            {
                "title": "Guz Khan's Custom Cars",
                "details": {"first_air_date": "2026-01-19"},
            },
        )

        self.assertEqual(result, "468632")
        self.assertEqual(tmdb.get_tvdb_id_override("294737"), "468632")
        mock_tvdb_search.assert_called_once_with(
            MediaTypes.TV.value,
            "Guz Khan's Custom Cars",
            1,
        )

    @patch("app.providers.tmdb.timezone.localdate")
    @patch("app.providers.tmdb.services.api_request")
    def test_tv_changes(self, mock_api_request, mock_localdate):
        """Test fetching changed TV ids from TMDB."""
        # get_changed_ids caches per media_type per day (#521), and every
        # test here pins localdate to the same date.
        tmdb.cache.clear()
        mock_localdate.return_value = date(2026, 4, 5)
        mock_api_request.return_value = {
            "results": [{"id": 1}, {"id": 2}],
            "total_pages": 1,
        }

        result = tmdb.tv_changes()

        self.assertEqual(result, {"1", "2"})
        _, kwargs = mock_api_request.call_args
        self.assertEqual(kwargs["params"]["start_date"], "2026-04-02")
        self.assertEqual(kwargs["params"]["end_date"], "2026-04-05")
        self.assertEqual(kwargs["params"]["page"], 1)

    @patch("app.providers.tmdb.timezone.localdate")
    @patch("app.providers.tmdb.services.api_request")
    def test_tv_changes_across_pages(self, mock_api_request, mock_localdate):
        """Test TMDB TV changes pagination and deduplication."""
        # get_changed_ids caches per media_type per day (#521), and every
        # test here pins localdate to the same date.
        tmdb.cache.clear()
        mock_localdate.return_value = date(2026, 4, 5)
        mock_api_request.side_effect = [
            {
                "results": [{"id": 1}, {"id": 2}],
                "total_pages": 2,
            },
            {
                "results": [{"id": 2}, {"id": 3}],
                "total_pages": 2,
            },
        ]

        result = tmdb.tv_changes()

        self.assertEqual(result, {"1", "2", "3"})
        self.assertEqual(mock_api_request.call_count, 2)

    @patch("app.providers.tmdb.timezone.localdate")
    @patch("app.providers.tmdb.services.api_request")
    def test_changes_pagination_is_capped(self, mock_api_request, mock_localdate):
        """An unbounded loop over /changes could make hundreds of calls (#521).

        TMDB's changes endpoint reports every title changed globally in the
        window, so total_pages can run into the hundreds - all sequential, all
        through a 3/s rate limiter.
        """
        tmdb.cache.clear()
        mock_localdate.return_value = date(2026, 4, 5)
        mock_api_request.return_value = {
            "results": [{"id": 1}],
            "total_pages": 500,
        }

        tmdb.get_changed_ids(MediaTypes.TV.value, max_pages=3)

        self.assertEqual(mock_api_request.call_count, 3)

    @patch("app.providers.tmdb.timezone.localdate")
    @patch("app.providers.tmdb.services.api_request")
    def test_changes_are_cached_per_day(self, mock_api_request, mock_localdate):
        """The result for a given day doesn't change once fetched."""
        tmdb.cache.clear()
        mock_localdate.return_value = date(2026, 4, 5)
        mock_api_request.return_value = {
            "results": [{"id": 7}],
            "total_pages": 1,
        }

        first = tmdb.get_changed_ids(MediaTypes.TV.value)
        second = tmdb.get_changed_ids(MediaTypes.TV.value)

        self.assertEqual(first, second)
        self.assertEqual(mock_api_request.call_count, 1)

    @patch("app.providers.tmdb.timezone.localdate")
    @patch("app.providers.tmdb.services.api_request")
    def test_movie_changes(self, mock_api_request, mock_localdate):
        """Test fetching changed movie ids from TMDB."""
        # get_changed_ids caches per media_type per day (#521), and every
        # test here pins localdate to the same date.
        tmdb.cache.clear()
        mock_localdate.return_value = date(2026, 4, 5)
        mock_api_request.return_value = {
            "results": [{"id": 10}, {"id": 20}],
            "total_pages": 1,
        }

        result = tmdb.movie_changes()

        self.assertEqual(result, {"10", "20"})
        _, kwargs = mock_api_request.call_args
        self.assertEqual(kwargs["params"]["start_date"], "2026-04-02")
        self.assertEqual(kwargs["params"]["end_date"], "2026-04-05")
        self.assertEqual(kwargs["params"]["page"], 1)

    @patch("app.providers.tmdb.timezone.localdate")
    @patch("app.providers.tmdb.services.api_request")
    def test_movie_changes_across_pages(self, mock_api_request, mock_localdate):
        """Test TMDB movie changes pagination and deduplication."""
        # get_changed_ids caches per media_type per day (#521), and every
        # test here pins localdate to the same date.
        tmdb.cache.clear()
        mock_localdate.return_value = date(2026, 4, 5)
        mock_api_request.side_effect = [
            {
                "results": [{"id": 10}, {"id": 20}],
                "total_pages": 2,
            },
            {
                "results": [{"id": 20}, {"id": 30}],
                "total_pages": 2,
            },
        ]

        result = tmdb.movie_changes()

        self.assertEqual(result, {"10", "20", "30"})
        self.assertEqual(mock_api_request.call_count, 2)

    def test_tmdb_process_episodes(self):
        """Test the process_episodes function for TMDB episodes."""
        Item.objects.create(
            media_id="proc-5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Process Episodes Test",
            image="http://example.com/process.jpg",
        )

        Item.objects.create(
            media_id="proc-5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Process Episodes Test",
            image="http://example.com/process_s1.jpg",
            season_number=1,
        )

        for i in range(1, 4):
            Item.objects.create(
                media_id="proc-5",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Process Episode {i}",
                image=f"http://example.com/process_s1e{i}.jpg",
                season_number=1,
                episode_number=i,
            )

        season_metadata = {
            "media_id": "1396",  # Breaking Bad
            "season_number": 1,
            "episodes": [
                {
                    "episode_number": 1,
                    "air_date": "2008-01-20",
                    "still_path": "/path/to/still1.jpg",
                    "name": "Pilot",
                    "overview": "overview of the episode",
                    "runtime": 23,
                },
                {
                    "episode_number": 2,
                    "air_date": "2008-01-27",
                    "still_path": "/path/to/still2.jpg",
                    "name": "Cat's in the Bag...",
                    "overview": "overview of the episode",
                    "runtime": 23,
                },
                {
                    "episode_number": 3,
                    "air_date": "2008-02-10",
                    "still_path": "/path/to/still3.jpg",
                    "name": "...And the Bag's in the River",
                    "overview": "overview of the episode",
                    "runtime": 23,
                },
            ],
        }
        episode_item_1 = Item.objects.get(
            media_id="proc-5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
        )
        episode_1 = Episode(item=episode_item_1)

        episode_item_2 = Item.objects.get(
            media_id="proc-5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=2,
        )
        episode_2 = Episode(item=episode_item_2)

        episodes_in_db = [episode_1, episode_2]

        # Call process_episodes
        result = tmdb.process_episodes(season_metadata, episodes_in_db)

        self.assertEqual(len(result), 3)

        self.assertEqual(result[0]["episode_number"], 1)
        self.assertEqual(result[0]["title"], "Pilot")
        self.assertEqual(result[0]["air_date"].date().isoformat(), "2008-01-20")
        self.assertTrue(result[0]["history"], [episode_1])

        self.assertEqual(result[1]["episode_number"], 2)
        self.assertEqual(result[1]["title"], "Cat's in the Bag...")
        self.assertEqual(result[1]["air_date"].date().isoformat(), "2008-01-27")
        self.assertTrue(result[1]["history"], [episode_2])

        self.assertEqual(result[2]["episode_number"], 3)
        self.assertEqual(result[2]["title"], "...And the Bag's in the River")
        self.assertEqual(result[2]["air_date"].date().isoformat(), "2008-02-10")
        self.assertFalse(result[2]["history"], [])

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.services.api_request")
    def test_tmdb_episode(self, mock_api_request, mock_tv_with_seasons):
        """Test the episode method for TMDB episodes."""
        cache_key = f"{Sources.TMDB.value}_{MediaTypes.EPISODE.value}_1396_1_1"
        tmdb.cache.delete(cache_key)

        mock_tv_with_seasons.return_value = {
            "title": "Breaking Bad",
            "season/1": {
                "title": "Breaking Bad",
                "season_title": "Season 1",
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "Pilot",
                        "still_path": "/path/to/still1.jpg",
                    },
                    {
                        "episode_number": 2,
                        "name": "Cat's in the Bag...",
                        "still_path": "/path/to/still2.jpg",
                    },
                ],
            },
        }

        def _mock_episode_request(_source, _method, url, params=None):
            if url.endswith("/episode/1"):
                return {
                    "name": "Pilot",
                    "still_path": "/path/to/still1.jpg",
                    "runtime": 58,
                    "credits": {"cast": [], "crew": []},
                    "guest_stars": [],
                    "crew": [],
                }
            if url.endswith("/episode/3"):
                mock_response = MagicMock()
                mock_response.status_code = 404
                mock_response.text = "Episode not found"
                mock_response.json.return_value = {
                    "status_code": 34,
                    "status_message": "The resource you requested could not be found.",
                }
                error = requests.exceptions.HTTPError("404 Not Found")
                error.response = mock_response
                raise error
            raise AssertionError(f"Unexpected episode URL called in test: {url}")

        mock_api_request.side_effect = _mock_episode_request

        result = tmdb.episode("1396", "1", "1")

        self.assertEqual(result["title"], "Breaking Bad")
        self.assertEqual(result["season_title"], "Season 1")
        self.assertEqual(result["episode_title"], "Pilot")
        self.assertEqual(result["runtime_minutes"], 58)
        self.assertEqual(result["image"], tmdb.get_image_url("/path/to/still1.jpg"))

        # Entries cached before runtime was retained must be fetched again.
        tmdb.cache.set(tmdb._episode_cache_key("1396", "1", "1"), {"title": "old"})
        refreshed = tmdb.episode("1396", "1", "1", require_runtime=True)
        self.assertEqual(refreshed["runtime_minutes"], 58)

        with self.assertRaises(services.ProviderAPIError) as cm:
            tmdb.episode("1396", "1", "3")

        self.assertIn(
            "There was an error contacting The Movie Database (HTTP 404)",
            str(cm.exception),
        )

        mock_tv_with_seasons.assert_called_with("1396", ["1"], None)

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.get_tvdb_episode_image_map")
    @patch("app.helpers.get_tmdb_backdrop_image")
    @patch("app.providers.tmdb.services.api_request")
    def test_tmdb_episode_prefers_tvdb_art_before_backdrop(
        self,
        mock_api_request,
        mock_get_tmdb_backdrop_image,
        mock_get_tvdb_episode_image_map,
        mock_tv_with_seasons,
    ):
        """TMDB episode metadata should use TVDB episode art before a TMDB backdrop."""
        media_id = "1396"
        season_number = "1"
        episode_number = "1"
        cache_key = f"{Sources.TMDB.value}_{MediaTypes.EPISODE.value}_{media_id}_{season_number}_{episode_number}"
        tmdb.cache.delete(cache_key)

        mock_tv_with_seasons.return_value = {
            "title": "Breaking Bad",
            "tvdb_id": "998877",
            "season/1": {
                "title": "Breaking Bad",
                "season_title": "Season 1",
            },
        }
        mock_api_request.return_value = {
            "name": "Pilot",
            "still_path": None,
            "credits": {"cast": [], "crew": []},
            "guest_stars": [],
            "crew": [],
        }
        mock_get_tvdb_episode_image_map.return_value = {
            "1": "https://example.com/tvdb-episode.jpg",
        }
        mock_get_tmdb_backdrop_image.return_value = "https://example.com/backdrop.jpg"

        result = tmdb.episode(media_id, season_number, episode_number)

        self.assertEqual(result["image"], "https://example.com/tvdb-episode.jpg")
        self.assertEqual(result["image_source"], "fallback")

    @patch("app.providers.tmdb.tv_with_seasons")
    @patch("app.providers.tmdb.services.api_request")
    def test_tmdb_episode_prefers_guest_stars_when_present(
        self,
        mock_api_request,
        mock_tv_with_seasons,
    ):
        """Episode cast should prefer guest stars over regular cast when both exist."""
        media_id = "episode-cast-priority"
        season_number = "1"
        episode_number = "1"
        cache_key = f"{Sources.TMDB.value}_{MediaTypes.EPISODE.value}_{media_id}_{season_number}_{episode_number}"
        tmdb.cache.delete(cache_key)

        mock_tv_with_seasons.return_value = {
            "title": "Sample Show",
            "season/1": {
                "title": "Sample Show",
                "season_title": "Season 1",
            },
        }
        mock_api_request.return_value = {
            "name": "Sample Episode",
            "still_path": "/sample.jpg",
            "credits": {
                "cast": [
                    {
                        "id": 11,
                        "name": "Regular Cast",
                        "character": "Lead",
                        "order": 0,
                        "known_for_department": "Acting",
                        "gender": 2,
                    },
                ],
                "crew": [],
            },
            "guest_stars": [
                {
                    "id": 22,
                    "name": "Guest Star",
                    "character": "Guest Role",
                    "order": 500,
                    "known_for_department": "Acting",
                    "gender": 1,
                },
            ],
            "crew": [],
        }

        result = tmdb.episode(media_id, season_number, episode_number)
        cast_names = [row["name"] for row in result["cast"]]

        self.assertEqual(cast_names, ["Guest Star"])

    def test_tmdb_find_next_episode(self):
        """Test the find_next_episode function."""
        episodes_metadata = [
            {"episode_number": 1, "title": "Episode 1"},
            {"episode_number": 2, "title": "Episode 2"},
            {"episode_number": 3, "title": "Episode 3"},
        ]

        next_episode = tmdb.find_next_episode(1, episodes_metadata)
        self.assertEqual(next_episode, 2)

        next_episode = tmdb.find_next_episode(3, episodes_metadata)
        self.assertIsNone(next_episode)

        next_episode = tmdb.find_next_episode(5, episodes_metadata)
        self.assertIsNone(next_episode)

    @tag("network")
    def test_movie(self):
        """Test the metadata method for movies."""
        response = tmdb.movie("10494")
        self.assertEqual(response["title"], "Perfect Blue")
        self.assertEqual(
            response["details"]["release_date"].date().isoformat(), "1998-02-28"
        )
        self.assertEqual(response["details"]["status"], "Released")

    @patch("app.providers.tmdb.services.api_request")
    def test_movie_includes_keywords_certification_and_collection_metadata(
        self, mock_api_request
    ):
        cache_key = f"{Sources.TMDB.value}_{MediaTypes.MOVIE.value}_999"
        tmdb.cache.delete(cache_key)
        mock_api_request.side_effect = [
            {
                "id": 999,
                "title": "Comfort Mystery",
                "original_title": "Comfort Mystery",
                "poster_path": "/comfort.jpg",
                "overview": "A mystery.",
                "genres": [{"id": 1, "name": "Mystery"}],
                "popularity": 77.5,
                "vote_average": 7.7,
                "vote_count": 1200,
                "status": "Released",
                "runtime": 102,
                "production_companies": [
                    {"id": 44, "name": "Pixar Animation Studios", "logo_path": None}
                ],
                "production_countries": [
                    {"iso_3166_1": "US", "name": "United States of America"}
                ],
                "spoken_languages": [{"english_name": "English"}],
                "credits": {"cast": [], "crew": []},
                "recommendations": {"results": []},
                "external_ids": {},
                "watch/providers": {"results": {}},
                "alternative_titles": {"titles": []},
                "keywords": {
                    "keywords": [
                        {"id": 10, "name": "Whodunit"},
                        {"id": 11, "name": "Holiday"},
                    ],
                },
                "release_dates": {
                    "results": [
                        {
                            "iso_3166_1": "US",
                            "release_dates": [{"certification": "PG"}],
                        },
                    ],
                },
                "belongs_to_collection": {"id": 321, "name": "Mystery Collection"},
            },
            {
                "id": 321,
                "name": "Mystery Collection",
                "parts": [],
            },
        ]

        response = tmdb.movie("999")

        self.assertEqual(response["provider_popularity"], 77.5)
        self.assertEqual(response["provider_rating"], 7.7)
        self.assertEqual(response["provider_rating_count"], 1200)
        self.assertEqual(response["provider_keywords"], ["Whodunit", "Holiday"])
        self.assertEqual(response["provider_certification"], "PG")
        self.assertEqual(response["provider_collection_id"], "321")
        self.assertEqual(response["provider_collection_name"], "Mystery Collection")
        self.assertEqual(response["details"]["certification"], "PG")

    @patch("requests.Session.get")
    def test_movie_unknown(self, mock_data):
        """Test the metadata method for movies with mostly unknown data."""
        with Path(mock_path / "metadata_movie_unknown.json").open() as file:
            movie_response = json.load(file)
        mock_data.return_value.json.return_value = movie_response
        mock_data.return_value.status_code = 200

        response = tmdb.movie("0")
        self.assertEqual(response["title"], "Unknown Movie")
        self.assertEqual(response["image"], settings.IMG_NONE)
        self.assertEqual(response["synopsis"], "No synopsis available.")
        self.assertEqual(response["details"]["release_date"], None)
        self.assertEqual(response["details"]["runtime"], None)
        self.assertEqual(response["genres"], None)
        self.assertEqual(response["details"]["studios"], None)
        self.assertEqual(response["details"]["country"], None)
        self.assertEqual(response["details"]["languages"], None)

    def test_get_steam_store_links(self):
        """Build Steam ecosystem links only from an IGDB Steam AppID."""
        response = {
            "external_games": [
                {"uid": "292030", "external_game_source": igdb.ExternalGameSource.STEAM},
                {"uid": "other", "external_game_source": igdb.ExternalGameSource.ITCH_IO},
            ],
        }
        self.assertEqual(
            igdb.get_steam_store_links(response),
            {
                "Steam": "https://store.steampowered.com/app/292030/",
                "SteamDB": "https://steamdb.info/app/292030/",
                "ProtonDB": "https://www.protondb.com/app/292030",
                "PCGamingWiki": (
                    "https://www.pcgamingwiki.com/api/appid.php?appid=292030"
                ),
            },
        )
        self.assertEqual(igdb.get_steam_store_links({"external_games": []}), {})
        self.assertEqual(igdb.get_steam_store_links({}), {})
        self.assertEqual(
            igdb.get_steam_store_links(
                {
                    "external_games": [
                        {
                            "uid": "1116480/invalid",
                            "external_game_source": igdb.ExternalGameSource.STEAM,
                        },
                    ],
                },
            ),
            {},
        )

    @patch("app.providers.igdb.get_steam_dlcs", return_value=[])
    @patch("app.providers.igdb.services.api_request")
    @patch("app.providers.igdb.get_access_token", return_value="test-access-token")
    def test_games(
        self,
        _mock_get_access_token,
        mock_api_request,
        _mock_get_steam_dlcs,
    ):
        """Test the metadata method for games."""
        igdb.cache.clear()
        mock_api_request.return_value = [
            {
                "id": 1942,
                "name": "The Witcher 3: Wild Hunt",
                "cover": {"image_id": "abcd1234"},
                "artworks": [],
                "screenshots": [],
                "url": "https://www.igdb.com/games/the-witcher-3-wild-hunt",
                "summary": "Test summary",
                "game_type": 0,
                "first_release_date": 1431993600,
                "rating": 88.4,
                "rating_count": 98765,
                "aggregated_rating": 92.7,
                "aggregated_rating_count": 123456,
                "genres": [{"name": "RPG"}],
                "themes": [
                    {"name": "Action"},
                    {"name": "Fantasy"},
                    {"name": "Open world"},
                ],
                "platforms": [{"name": "PC"}],
                "franchise": {"id": 10, "name": "The Witcher"},
                "franchises": [{"id": 10, "name": "The Witcher"}],
                "collections": [{"id": 20, "name": "The Witcher Series"}],
                "involved_companies": [
                    {
                        "company": {
                            "id": 1,
                            "name": "CD Projekt Red",
                            "logo": {"image_id": "logo123"},
                        },
                    },
                ],
                "parent_game": None,
                "remasters": [],
                "remakes": [],
                "expansions": [],
                "standalone_expansions": [],
                "expanded_games": [],
                "similar_games": [],
                "dlcs": [],
                "external_games": [
                    {
                        "uid": "292030",
                        "external_game_source": igdb.ExternalGameSource.STEAM,
                    },
                ],
                "websites": [],
            },
        ]

        response = igdb.game("1942")
        self.assertEqual(response["title"], "The Witcher 3: Wild Hunt")
        self.assertEqual(
            response["external_links"],
            {
                "Steam": "https://store.steampowered.com/app/292030/",
                "SteamDB": "https://steamdb.info/app/292030/",
                "ProtonDB": "https://www.protondb.com/app/292030",
                "PCGamingWiki": (
                    "https://www.pcgamingwiki.com/api/appid.php?appid=292030"
                ),
                "HowLongToBeat": "https://howlongtobeat.com/?q=The+Witcher+3%3A+Wild+Hunt",
            },
        )
        self.assertEqual(response["score"], 9.3)
        self.assertEqual(response["score_count"], 123456)
        self.assertEqual(response["igdb_user_rating"], 8.8)
        self.assertEqual(response["igdb_user_rating_count"], 98765)
        self.assertEqual(response["details"]["format"], "Main game")
        self.assertEqual(response["details"]["release_date"], "2015-05-19")
        self.assertEqual(response["details"]["companies"], "CD Projekt Red")
        self.assertEqual(response["provider_franchise_id"], "10")
        self.assertEqual(response["provider_franchise_name"], "The Witcher")
        self.assertEqual(response["provider_collection_id"], "20")
        self.assertEqual(
            response["provider_collection_name"], "The Witcher Series"
        )
        self.assertEqual(
            response["provider_franchise_ids"],
            [{"id": "10", "name": "The Witcher"}],
        )
        self.assertEqual(
            response["provider_collection_ids"],
            [{"id": "20", "name": "The Witcher Series"}],
        )
        self.assertEqual(
            response["details"]["themes"],
            ["Action", "Fantasy", "Open world"],
        )
        self.assertEqual(
            response["studios_full"],
            [
                {
                    "studio_id": "1",
                    "name": "CD Projekt Red",
                    "logo": "https://images.igdb.com/igdb/image/upload/t_logo_med/logo123.png",
                    "sort_order": 0,
                    "role": "",
                },
            ],
        )

    @patch("app.providers.igdb.services.api_request")
    @patch("app.providers.igdb.get_access_token", return_value="test-access-token")
    def test_company_profile(self, _mock_get_access_token, mock_api_request):
        """Test the IGDB company profile metadata helper."""
        igdb.cache.clear()

        def _mock_api_request(
            source, _method, url, data=None, params=None, headers=None
        ):
            if source == Sources.IGDB.value and url.endswith("/companies"):
                self.assertIn(
                    "fields name,description,developed,published,logo.image_id,",
                    data,
                )
                return [
                    {
                        "id": 1,
                        "name": "CD Projekt Red",
                        "description": "We make role-playing games.",
                        "logo": {"image_id": "logo123"},
                        "developed": [1942],
                        "published": [1942, 2077],
                        "url": "https://www.cdprojekt.com/",
                        "start_date": 762489600,
                        "country": 616,
                        "status": 0,
                    },
                ]
            if source == Sources.IGDB.value and url.endswith("/games"):
                self.assertIn(
                    "fields id,name,cover.image_id,first_release_date;",
                    data,
                )
                return [
                    {
                        "id": 1942,
                        "name": "The Witcher 3: Wild Hunt",
                        "cover": {"image_id": "abcd1234"},
                        "first_release_date": 1431993600,
                    },
                    {
                        "id": 2077,
                        "name": "Cyberpunk 2077",
                        "cover": {"image_id": "efgh5678"},
                        "first_release_date": 1607980800,
                    },
                ]

            raise AssertionError(f"Unexpected request in test: {source} {url}")

        mock_api_request.side_effect = _mock_api_request

        response = igdb.company_profile("1")
        self.assertIsNotNone(response)
        self.assertEqual(response["name"], "CD Projekt Red")
        self.assertEqual(response["source_url"], "https://www.cdprojekt.com/")
        self.assertEqual(response["description"], "We make role-playing games.")
        self.assertEqual(response["details"]["founded"], "1994-03-01")
        self.assertEqual(response["details"]["developed_count"], 1)
        self.assertEqual(response["details"]["published_count"], 2)
        self.assertEqual(
            [game["title"] for game in response["games"]],
            ["Cyberpunk 2077", "The Witcher 3: Wild Hunt"],
        )
        self.assertEqual(response["games"][0]["role"], "Publisher")
        self.assertEqual(response["games"][1]["role"], "Developer, Publisher")

    def test_get_group_fields_collects_every_membership(self):
        """Multi-membership keeps each id once, named refs filling bare ids."""
        response = {
            "franchise": 10,
            "franchises": [
                {"id": 10, "name": "The Witcher"},
                {"id": 30, "name": "CD Projekt"},
                40,
                {"id": 30, "name": "Duplicate"},
                None,
                "",
            ],
            "collections": [{"id": 20, "name": "The Witcher Series"}],
        }

        self.assertEqual(
            igdb.get_group_fields(response, "franchise", "franchises"),
            [
                {"id": "10", "name": ""},
                {"id": "30", "name": "CD Projekt"},
                {"id": "40", "name": ""},
            ],
        )
        self.assertEqual(
            igdb.get_group_fields(response, "collections"),
            [{"id": "20", "name": "The Witcher Series"}],
        )
        # The primary (singular) fields keep their first-named-ref behaviour.
        self.assertEqual(
            igdb.get_group_field(response, "franchise", "franchises"),
            ("10", "The Witcher"),
        )

    @patch("app.providers.igdb.services.api_request")
    @patch("app.providers.igdb.get_access_token", return_value="test-access-token")
    def test_game_group_profile(self, _mock_get_access_token, mock_api_request):
        """A franchise entity hydrates its games list, oldest release first."""
        igdb.cache.clear()
        calls = []

        def _mock_api_request(
            source, _method, url, data=None, params=None, headers=None
        ):
            calls.append(url)
            if source == Sources.IGDB.value and url.endswith("/franchises"):
                self.assertIn("fields name,slug,url,games;", data)
                self.assertIn("where id = 10;", data)
                return [
                    {
                        "id": 10,
                        "name": "The Witcher",
                        "slug": "the-witcher",
                        "url": "https://www.igdb.com/franchises/the-witcher",
                        "games": [1942, 3989],
                    }
                ]
            if source == Sources.IGDB.value and url.endswith("/games"):
                self.assertIn("where id = (1942,3989);", data)
                return [
                    {
                        "id": 1942,
                        "name": "The Witcher 3: Wild Hunt",
                        "cover": {"image_id": "abcd1234"},
                        "first_release_date": 1431993600,
                    },
                    {
                        "id": 3989,
                        "name": "The Witcher",
                        "cover": {"image_id": "efgh5678"},
                        "first_release_date": 1318963200,
                    },
                ]
            raise AssertionError(f"Unexpected request in test: {source} {url}")

        mock_api_request.side_effect = _mock_api_request

        response = igdb.game_group_profile("franchise", "10")
        self.assertIsNotNone(response)
        self.assertEqual(response["kind"], "franchise")
        self.assertEqual(response["name"], "The Witcher")
        self.assertEqual(response["slug"], "the-witcher")
        self.assertEqual(
            response["source_url"], "https://www.igdb.com/franchises/the-witcher"
        )
        self.assertEqual(
            [game["title"] for game in response["games"]],
            ["The Witcher", "The Witcher 3: Wild Hunt"],
        )
        self.assertEqual(response["games"][0]["release_date"], "2011-10-18")
        self.assertEqual(response["details"]["games_count"], 2)

        # The cached entity answers without another provider round trip.
        again = igdb.game_group_profile("franchise", "10")
        self.assertEqual(again["games"], response["games"])
        self.assertEqual(len(calls), 2)

    @patch("app.providers.igdb.services.api_request")
    @patch("app.providers.igdb.get_access_token", return_value="test-access-token")
    def test_game_group_profile_rejects_bad_ids_and_missing_entities(
        self, _mock_get_access_token, mock_api_request
    ):
        """Non-numeric ids never reach IGDB; an empty answer means no entity."""
        igdb.cache.clear()
        self.assertIsNone(igdb.game_group_profile("franchise", "10; drop"))
        self.assertIsNone(igdb.game_group_profile("studio", "10"))
        mock_api_request.assert_not_called()

        mock_api_request.return_value = []
        self.assertIsNone(igdb.game_group_profile("collection", "99999"))

    @patch("app.providers.igdb.requests.get")
    def test_get_steam_dlcs(self, mock_get):
        """Steam DLC ids are resolved to names, links and images, then cached."""
        cache.delete("steam_dlcs_v1_100")

        def fake_get(_url, params, timeout):
            app_id = str(params["appids"])
            data = {
                "100": {"dlc": [101, 102]},
                "101": {"name": "Map Pack", "header_image": "https://img/101.jpg"},
                "102": {},
            }[app_id]
            response = MagicMock()
            response.json.return_value = {app_id: {"success": True, "data": data}}
            return response

        mock_get.side_effect = fake_get

        dlcs = igdb.get_steam_dlcs("100")

        self.assertEqual(
            dlcs,
            [
                {
                    "title": "Map Pack",
                    "image": "https://img/101.jpg",
                    "url": "https://store.steampowered.com/app/101/",
                },
            ],
        )
        calls = mock_get.call_count
        igdb.get_steam_dlcs("100")
        self.assertEqual(mock_get.call_count, calls)

    @patch("app.providers.igdb.requests.get")
    def test_get_steam_dlcs_failure_is_not_cached(self, mock_get):
        """A Steam outage returns nothing and is retried on the next call."""
        cache.delete("steam_dlcs_v1_200")
        mock_get.side_effect = requests.exceptions.ConnectionError()

        self.assertEqual(igdb.get_steam_dlcs("200"), [])
        self.assertIsNone(cache.get("steam_dlcs_v1_200"))

    def test_game_non_numeric_id_raises_value_error(self):
        """Non-numeric IGDB IDs should raise ValueError before any API call."""
        with self.assertRaises(ValueError, msg="IGDB game IDs must be numeric"):
            igdb.game("game-123")

    @patch("app.providers.igdb.get_access_token", return_value="token")
    @patch("app.providers.igdb.services.api_request")
    def test_external_games_reads_every_page(self, mock_request, _mock_token):
        """A full page of IGDB rows is followed by the next one."""
        row = {"uid": "10", "game": {"id": 1, "name": "One"}}
        mock_request.side_effect = [
            [row] * 500,
            [{"uid": "11", "game": {"id": 2, "name": "Two"}}, {"uid": "12"}],
        ]

        matches = igdb.external_games(["10", "11", "12"])

        self.assertEqual(set(matches), {"10", "11"})
        self.assertEqual(matches["11"][0]["media_id"], "2")
        self.assertIn("offset 500;", mock_request.call_args.kwargs["data"])

    @tag("network")
    def test_external_game_steam(self):
        """Test the external_game method for Steam games."""
        igdb_game_id = igdb.external_game("292030", igdb.ExternalGameSource.STEAM)

        self.assertEqual(igdb_game_id, 1942)

    @tag("network")
    def test_external_game_not_found(self):
        """Test the external_game method with non-existent Steam ID."""
        igdb_game_id = igdb.external_game("999999999", igdb.ExternalGameSource.STEAM)

        self.assertIsNone(igdb_game_id)

    @tag("network")
    def test_book(self):
        """Test the metadata method for books."""
        response = openlibrary.book("OL21733390M")
        self.assertEqual(response["title"], "Nineteen Eighty-Four")
        self.assertEqual(response["details"]["author"], ["George Orwell"])

    @tag("network")
    def test_comic(self):
        """Test the metadata method for comics."""
        response = comicvine.comic("155969")
        self.assertEqual(response["title"], "Ultimate Spider-Man")

    @patch("app.providers.comicvine.services.api_request")
    def test_comic_survives_issues_provider_error(self, mock_api_request):
        """A failing issues/recommendations call shouldn't discard volume details."""
        media_id = "provider-error-test"
        cache_key = f"{Sources.COMICVINE.value}_{MediaTypes.COMIC.value}_{media_id}"
        comicvine.cache.delete(cache_key)
        self.addCleanup(comicvine.cache.delete, cache_key)

        def side_effect(_source, _method, url, **_kwargs):
            if url.endswith("/issues/"):
                raise services.ProviderAPIError(Sources.COMICVINE.value, Exception())
            return {
                "results": {
                    "site_detail_url": "https://example.com/volume",
                    "name": "Test Volume",
                    "last_issue": {"issue_number": "5", "id": 5},
                    "description": "",
                    "publisher": {"id": None, "name": "Test Publisher"},
                    "start_year": "2020",
                    "count_of_issues": 5,
                    "people": [],
                    "date_last_updated": "2024-01-01 00:00:00",
                },
            }

        mock_api_request.side_effect = side_effect

        response = comicvine.comic(media_id)

        self.assertEqual(response["title"], "Test Volume")
        self.assertEqual(response["details"]["publisher"], "Test Publisher")
        self.assertEqual(response["issues"], [])

    @patch("app.providers.comicvine.services.api_request")
    def test_comic_volume_issues_sort_numerically(self, mock_api_request):
        """Comic volume issues should use numeric rather than lexical ordering."""
        volume_id = "numeric-order-test"
        cache_key = f"{Sources.COMICVINE.value}_volume_{volume_id}_issues"
        comicvine.cache.delete(cache_key)
        self.addCleanup(comicvine.cache.delete, cache_key)
        mock_api_request.return_value = {
            "results": [
                {
                    "id": 1,
                    "name": "Issue One",
                    "issue_number": "1",
                    "image": {"medium_url": "https://example.com/1.jpg"},
                    "cover_date": "2024-01-01",
                    "site_detail_url": "https://example.com/1",
                },
                {
                    "id": 10,
                    "name": "Issue Ten",
                    "issue_number": "10",
                    "image": {"medium_url": "https://example.com/10.jpg"},
                    "cover_date": "2024-10-01",
                    "site_detail_url": "https://example.com/10",
                },
                {
                    "id": 11,
                    "name": "Issue Eleven",
                    "issue_number": "11",
                    "image": {"medium_url": "https://example.com/11.jpg"},
                    "cover_date": "2024-11-01",
                    "site_detail_url": "https://example.com/11",
                },
                {
                    "id": 2,
                    "name": "Issue Two",
                    "issue_number": "2",
                    "image": {"medium_url": "https://example.com/2.jpg"},
                    "cover_date": "2024-02-01",
                    "site_detail_url": "https://example.com/2",
                },
                {
                    "id": 23,
                    "name": "Issue Two-Three",
                    "issue_number": "2-3",
                    "image": {"medium_url": "https://example.com/2-3.jpg"},
                    "cover_date": "2024-03-01",
                    "site_detail_url": "https://example.com/2-3",
                },
                {
                    "id": 90,
                    "name": "Annual",
                    "issue_number": "Annual",
                    "image": {"medium_url": "https://example.com/annual.jpg"},
                    "cover_date": "2024-12-01",
                    "site_detail_url": "https://example.com/annual",
                },
                {
                    "id": 91,
                    "name": "Special",
                    "issue_number": "Special",
                    "image": {"medium_url": "https://example.com/special.jpg"},
                    "cover_date": "2024-12-02",
                    "site_detail_url": "https://example.com/special",
                },
                {
                    "id": 92,
                    "name": "Unknown Issue",
                    "issue_number": None,
                    "image": {"medium_url": "https://example.com/unknown.jpg"},
                    "cover_date": None,
                    "site_detail_url": "https://example.com/unknown",
                },
            ],
        }

        result = comicvine.get_volume_issues(volume_id)

        self.assertEqual(
            [issue["issue_number"] for issue in result],
            ["1", "2", "2-3", "10", "11", "Annual", "Special", ""],
        )
        self.assertEqual(result[0]["media_id"], "1")
        self.assertEqual(result[0]["source"], Sources.COMICVINE.value)
        self.assertEqual(result[0]["media_type"], MediaTypes.COMIC_ISSUE.value)
        self.assertEqual(result[0]["title"], "Issue One")
        self.assertEqual(result[0]["image"], "https://example.com/1.jpg")
        self.assertEqual(result[0]["cover_date"], "2024-01-01")
        self.assertEqual(
            result[0]["site_detail_url"], "https://example.com/1"
        )
        self.assertEqual(result[0]["history"], [])
        self.assertEqual(
            mock_api_request.call_args.kwargs["params"]["sort"],
            "issue_number:asc",
        )

    @patch("app.providers.comicvine.services.api_request")
    def test_comic_volume_issues_request_a_later_page(self, mock_api_request):
        """A later page sends its offset and does not reuse the first page's cache."""
        volume_id = "paged-volume-test"
        first_key = f"{Sources.COMICVINE.value}_volume_{volume_id}_issues"
        second_key = f"{first_key}_offset_100"
        comicvine.cache.set(first_key, [{"issue_number": "1"}])
        self.addCleanup(comicvine.cache.delete, first_key)
        self.addCleanup(comicvine.cache.delete, second_key)
        mock_api_request.return_value = {
            "results": [{"id": 101, "name": "Issue 101", "issue_number": "101"}],
        }

        result = comicvine.get_volume_issues(volume_id, offset=100)

        self.assertEqual([issue["issue_number"] for issue in result], ["101"])
        self.assertEqual(mock_api_request.call_args.kwargs["params"]["offset"], 100)

    @patch("app.providers.comicvine.services.api_request")
    def test_comic_volume_issues_sort_cached_data(self, mock_api_request):
        """Cached volume issues should be corrected without a provider request."""
        volume_id = "cached-order-test"
        cache_key = f"{Sources.COMICVINE.value}_volume_{volume_id}_issues"
        cached_issues = [
            {"issue_number": "1"},
            {"issue_number": "10"},
            {"issue_number": "2"},
        ]
        comicvine.cache.set(cache_key, cached_issues)
        self.addCleanup(comicvine.cache.delete, cache_key)

        result = comicvine.get_volume_issues(volume_id)

        self.assertEqual(
            [issue["issue_number"] for issue in result],
            ["1", "2", "10"],
        )
        mock_api_request.assert_not_called()

    @tag("network")
    def test_hardcover_book(self):
        """Test the metadata method for books from Hardcover."""
        response = hardcover.book("377193")
        self.assertEqual(response["title"], "The Great Gatsby")
        self.assertEqual(response["details"]["author"], "F. Scott Fitzgerald")
        self.assertIn("Fiction", response["genres"])
        self.assertIn("Young Adult", response["genres"])
        self.assertIn("Classics", response["genres"])
        self.assertAlmostEqual(response["score"], 7.4, delta=0.1)

    @tag("network")
    def test_hardcover_book_unknown(self):
        """Test the metadata method for books from Hardcover with minimal data."""
        response = hardcover.book("1265528")
        self.assertEqual(response["title"], "MiNRS")
        self.assertEqual(response["details"]["author"], "Kevin Sylvester")
        self.assertEqual(response["details"]["publish_date"], "2015-09-22")
        # These fields should be None or default values
        self.assertEqual(response["synopsis"], "No synopsis available.")
        self.assertEqual(response["details"]["format"], "Unknown")
        self.assertIsNone(response["genres"])

    def test_hardcover_get_authors_full(self):
        authors = hardcover.get_authors_full(
            [
                {
                    "contribution": "Author",
                    "author": {
                        "id": 1,
                        "name": "Author One",
                        "cached_image": "http://example.com/a1.jpg",
                    },
                },
                {
                    "contribution": "Author",
                    "author": {
                        "id": 2,
                        "name": "Author Two",
                    },
                },
            ],
        )

        self.assertEqual(len(authors), 2)
        self.assertEqual(authors[0]["person_id"], "1")
        self.assertEqual(authors[0]["name"], "Author One")
        self.assertEqual(authors[0]["role"], "Author")

    @patch("app.providers.hardcover.services.api_request")
    def test_hardcover_author_profile_normalization(self, mock_api_request):
        hardcover.cache.delete(f"{Sources.HARDCOVER.value}_person_77")
        mock_api_request.return_value = {
            "data": {
                "authors_by_pk": {
                    "id": 77,
                    "name": "Hardcover Author",
                    "bio": "Hardcover bio",
                    "cached_image": "http://example.com/author.jpg",
                    "born_date": "1970-01-01",
                    "death_date": None,
                    "location": "London",
                    "contributions": [
                        {
                            "contribution": "Author",
                            "book": {
                                "id": 7001,
                                "title": "Hardcover Book",
                                "release_date": "2001-01-01",
                                "cached_image": "http://example.com/book.jpg",
                            },
                        },
                    ],
                },
            },
        }

        response = hardcover.author_profile("77")

        self.assertEqual(response["person_id"], "77")
        self.assertEqual(response["source"], Sources.HARDCOVER.value)
        self.assertEqual(response["name"], "Hardcover Author")
        self.assertEqual(response["known_for_department"], "Author")
        self.assertEqual(response["bibliography"][0]["media_id"], "7001")
        self.assertEqual(
            response["bibliography"][0]["media_type"], MediaTypes.BOOK.value
        )

    @patch("app.providers.openlibrary.fetch_author_data")
    def test_openlibrary_get_authors_full(self, mock_fetch_author_data):
        mock_fetch_author_data.side_effect = [
            {
                "person_id": "OL1A",
                "name": "Open Author",
                "image": "http://example.com/ol-author.jpg",
                "role": "Author",
                "sort_order": 0,
            },
        ]

        authors_full = asyncio.run(
            openlibrary.get_authors_full(
                {"authors": [{"author": {"key": "/authors/OL1A"}}]},
            ),
        )

        self.assertEqual(len(authors_full), 1)
        self.assertEqual(authors_full[0]["person_id"], "OL1A")
        self.assertEqual(authors_full[0]["name"], "Open Author")

    @patch("app.providers.openlibrary.services.api_request")
    def test_openlibrary_author_profile_normalization(self, mock_api_request):
        openlibrary.cache.delete(f"{Sources.OPENLIBRARY.value}_person_OL1A")

        def _mock_api_request(_source, _method, url, params=None, **kwargs):
            if url.endswith("/authors/OL1A.json"):
                return {
                    "name": "Open Author",
                    "bio": {"value": "Open bio"},
                    "photos": [1234],
                    "birth_date": "1940-01-01",
                    "death_date": None,
                }
            if url.endswith("/authors/OL1A/works.json"):
                return {
                    "entries": [
                        {
                            "key": "/works/OL1W",
                            "title": "Work One",
                            "first_publish_year": 1950,
                        },
                        {
                            "key": "/works/OL2W",
                            "title": "Work Two",
                        },
                    ],
                }
            if url.endswith("/works/OL1W/editions.json"):
                return {"entries": [{"key": "/books/OL123M"}]}
            if url.endswith("/works/OL2W/editions.json"):
                return {"entries": []}
            raise AssertionError(f"Unexpected URL in test: {url}")

        mock_api_request.side_effect = _mock_api_request
        response = openlibrary.author_profile("OL1A")

        self.assertEqual(response["person_id"], "OL1A")
        self.assertEqual(response["source"], Sources.OPENLIBRARY.value)
        self.assertEqual(response["name"], "Open Author")
        self.assertEqual(response["biography"], "Open bio")
        self.assertEqual(len(response["bibliography"]), 1)
        self.assertEqual(response["bibliography"][0]["media_id"], "OL123M")
        self.assertEqual(
            response["bibliography"][0]["media_type"], MediaTypes.BOOK.value
        )

    def test_comicvine_get_people_full_writer_only(self):
        people = comicvine.get_people_full(
            {
                "people": [
                    {"id": 1, "name": "Writer One", "role": "writer"},
                    {"id": 2, "name": "Artist One", "role": "artist"},
                    {"id": 3, "name": "Story Lead", "role": "story"},
                ],
            },
        )

        self.assertEqual(len(people), 2)
        self.assertEqual([person["person_id"] for person in people], ["1", "3"])

    @patch("app.providers.comicvine.services.api_request")
    def test_comicvine_person_profile_normalization(self, mock_api_request):
        comicvine.cache.delete(f"{Sources.COMICVINE.value}_person_44")
        mock_api_request.return_value = {
            "results": {
                "id": 44,
                "name": "Comic Writer",
                "deck": "Short bio",
                "image": {"medium_url": "http://example.com/cv-author.jpg"},
                "birth": "1970-01-01",
                "death": None,
                "hometown": "New York",
            },
        }

        response = comicvine.person_profile("44")

        self.assertEqual(response["person_id"], "44")
        self.assertEqual(response["source"], Sources.COMICVINE.value)
        self.assertEqual(response["name"], "Comic Writer")
        self.assertEqual(response["known_for_department"], "Writing")
        self.assertEqual(response["bibliography"], [])

    def test_mangaupdates_get_authors_full(self):
        authors = mangaupdates.get_authors_full(
            [
                {"id": 10, "name": "Mangaka One", "type": "Author"},
                {"id": 11, "name": "Mangaka Two", "type": "Artist"},
            ],
        )

        self.assertEqual(len(authors), 2)
        self.assertEqual(authors[0]["person_id"], "10")
        self.assertEqual(authors[0]["role"], "Author")

    @patch("app.providers.mangaupdates.services.api_request")
    def test_mangaupdates_author_profile_normalization(self, mock_api_request):
        mangaupdates.cache.delete(f"{Sources.MANGAUPDATES.value}_person_55")
        mock_api_request.return_value = {
            "id": 55,
            "name": "Manga Author",
            "description": "Manga bio",
            "image": {"url": {"original": "http://example.com/mu-author.jpg"}},
            "series_list": [
                {"series_id": 777, "title": "Series One", "year": "2010"},
            ],
        }

        response = mangaupdates.author_profile("55")

        self.assertEqual(response["person_id"], "55")
        self.assertEqual(response["source"], Sources.MANGAUPDATES.value)
        self.assertEqual(response["name"], "Manga Author")
        self.assertEqual(response["known_for_department"], "Author")
        self.assertEqual(response["bibliography"][0]["media_id"], "777")
        self.assertEqual(
            response["bibliography"][0]["media_type"], MediaTypes.MANGA.value
        )

    def test_manual_tv(self):
        """Test the metadata method for manually created TV shows."""
        Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Manual TV Show",
            image="http://example.com/manual.jpg",
        )

        Item.objects.create(
            media_id="1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Manual TV Show",
            image="http://example.com/manual_s1.jpg",
            season_number=1,
        )

        for i in range(1, 4):
            Item.objects.create(
                media_id="1",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Episode {i}",
                image=f"http://example.com/manual_s1e{i}.jpg",
                season_number=1,
                episode_number=i,
            )

        response = manual.metadata("1", MediaTypes.TV.value)

        self.assertEqual(response["title"], "Manual TV Show")
        self.assertEqual(response["media_id"], "1")
        self.assertEqual(response["source"], Sources.MANUAL.value)
        self.assertEqual(response["media_type"], MediaTypes.TV.value)
        self.assertEqual(response["synopsis"], "No synopsis available.")

        self.assertEqual(response["details"]["seasons"], 1)
        self.assertEqual(response["details"]["episodes"], 3)
        self.assertEqual(response["max_progress"], 3)
        self.assertEqual(len(response["related"]["seasons"]), 1)

        season_data = response["season/1"]
        self.assertEqual(season_data["season_number"], 1)
        self.assertEqual(season_data["max_progress"], 3)
        self.assertEqual(len(season_data["episodes"]), 3)

    def test_manual_movie(self):
        """Test the metadata method for manually created movies."""
        Item.objects.create(
            media_id="2",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Manual Movie",
            image="http://example.com/manual_movie.jpg",
        )

        response = manual.metadata("2", MediaTypes.MOVIE.value)

        self.assertEqual(response["title"], "Manual Movie")
        self.assertEqual(response["media_id"], "2")
        self.assertEqual(response["source"], Sources.MANUAL.value)
        self.assertEqual(response["media_type"], MediaTypes.MOVIE.value)
        self.assertEqual(response["synopsis"], "No synopsis available.")
        self.assertEqual(response["max_progress"], 1)

    def test_manual_movie_uses_saved_custom_metadata(self):
        """Manual metadata should project saved custom overrides back into details."""
        Item.objects.create(
            media_id="manual-rich-movie",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Manual Rich Movie",
            original_title="Film Original",
            localized_title="Film Localized",
            image="http://example.com/manual-rich-movie.jpg",
            genres=["Drama", "Mystery"],
            studios=["Studio One", "Studio Two"],
            country="Japan",
            languages=["Japanese", "English"],
            runtime="2h 5min",
            status="Released",
            manual_metadata={
                "synopsis": "Stored custom synopsis.",
                "details": {
                    "release_date": "2024-03-01",
                    "status": "Released",
                    "runtime": "2h 5min",
                    "studios": ["Studio One", "Studio Two"],
                    "country": "Japan",
                    "languages": ["Japanese", "English"],
                },
            },
        )

        response = manual.metadata("manual-rich-movie", MediaTypes.MOVIE.value)

        self.assertEqual(response["original_title"], "Film Original")
        self.assertEqual(response["localized_title"], "Film Localized")
        self.assertEqual(response["synopsis"], "Stored custom synopsis.")
        self.assertEqual(response["genres"], ["Drama", "Mystery"])
        self.assertEqual(response["details"]["release_date"], "2024-03-01")
        self.assertEqual(response["details"]["runtime"], "2h 5min")
        self.assertEqual(response["details"]["studios"], ["Studio One", "Studio Two"])
        self.assertEqual(response["details"]["country"], "Japan")
        self.assertEqual(response["details"]["languages"], ["Japanese", "English"])
        self.assertEqual(response["max_progress"], 1)

    def test_manual_season(self):
        """Test the season method for manually created seasons."""
        Item.objects.create(
            media_id="3",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Another TV Show",
            image="http://example.com/another.jpg",
        )

        Item.objects.create(
            media_id="3",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Another TV Show",
            image="http://example.com/another_s1.jpg",
            season_number=1,
        )

        for i in range(1, 3):
            Item.objects.create(
                media_id="3",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Episode {i}",
                image=f"http://example.com/another_s1e{i}.jpg",
                season_number=1,
                episode_number=i,
            )

        response = manual.season("3", 1)

        self.assertEqual(response["season_number"], 1)
        self.assertEqual(response["title"], "Another TV Show")
        self.assertEqual(response["season_title"], "Season 1")
        self.assertEqual(response["max_progress"], 2)
        self.assertEqual(len(response["episodes"]), 2)

    def test_manual_episode(self):
        """Test the episode method for manually created episodes."""
        Item.objects.create(
            media_id="4",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Third TV Show",
            image="http://example.com/third.jpg",
        )

        Item.objects.create(
            media_id="4",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Third TV Show",
            image="http://example.com/third_s1.jpg",
            season_number=1,
        )

        Item.objects.create(
            media_id="4",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            title="Special Episode",
            image="http://example.com/third_s1e1.jpg",
            season_number=1,
            episode_number=1,
        )

        response = manual.episode("4", 1, 1)

        self.assertEqual(response["media_type"], MediaTypes.EPISODE.value)
        self.assertEqual(response["title"], "Third TV Show")
        self.assertEqual(response["season_title"], "Season 1")
        self.assertEqual(response["episode_title"], "Special Episode")

        result = manual.episode("4", 1, 2)
        self.assertIsNone(result)

    def test_manual_episode_uses_custom_episode_title_and_air_date(self):
        """Episode metadata should respect stored episode-level overrides."""
        Item.objects.create(
            media_id="custom-episode-show",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Custom Episode Show",
            image="http://example.com/custom-show.jpg",
        )
        Item.objects.create(
            media_id="custom-episode-show",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Custom Episode Show",
            image="http://example.com/custom-season.jpg",
            season_number=1,
            manual_metadata={"season_title": "Bonus Season"},
        )
        Item.objects.create(
            media_id="custom-episode-show",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            title="Custom Episode Show",
            image="http://example.com/custom-episode.jpg",
            season_number=1,
            episode_number=1,
            manual_metadata={
                "episode_title": "Pilot Override",
                "synopsis": "Episode synopsis override.",
                "details": {
                    "air_date": "2025-05-01",
                    "runtime": "47m",
                },
            },
        )

        result = manual.episode("custom-episode-show", 1, 1)

        self.assertEqual(result["season_title"], "Bonus Season")
        self.assertEqual(result["episode_title"], "Pilot Override")
        self.assertEqual(result["synopsis"], "Episode synopsis override.")
        self.assertEqual(result["details"]["air_date"], "2025-05-01")
        self.assertEqual(result["details"]["runtime"], "47m")

    def test_manual_process_episodes(self):
        """Test the process_episodes function for manual episodes."""
        Item.objects.create(
            media_id="5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            title="Process Episodes Test",
            image="http://example.com/process.jpg",
        )

        Item.objects.create(
            media_id="5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            title="Process Episodes Test",
            image="http://example.com/process_s1.jpg",
            season_number=1,
        )

        for i in range(1, 4):
            Item.objects.create(
                media_id="5",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                title=f"Process Episode {i}",
                image=f"http://example.com/process_s1e{i}.jpg",
                season_number=1,
                episode_number=i,
            )

        season_metadata = {
            "season_number": 1,
            "episodes": [
                {
                    "media_id": "5",
                    "episode_number": 1,
                    "air_date": "2025-01-01",
                    "image": "http://example.com/process_s1e1.jpg",
                    "title": "Process Episode 1",
                },
                {
                    "media_id": "5",
                    "episode_number": 2,
                    "air_date": "2025-01-08",
                    "image": "http://example.com/process_s1e2.jpg",
                    "title": "Process Episode 2",
                },
                {
                    "media_id": "5",
                    "episode_number": 3,
                    "air_date": "2025-01-15",
                    "image": "http://example.com/process_s1e3.jpg",
                    "title": "Process Episode 3",
                },
            ],
        }

        ep_item1 = Item.objects.get(
            media_id="5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
        )
        ep_item2 = Item.objects.get(
            media_id="5",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=2,
        )

        episode_1 = Episode(item=ep_item1)
        episode_2 = Episode(item=ep_item2)

        episodes_in_db = [episode_1, episode_2]

        # Call process_episodes
        result = manual.process_episodes(season_metadata, episodes_in_db)

        self.assertEqual(len(result), 3)

        self.assertEqual(result[0]["episode_number"], 1)
        self.assertEqual(result[0]["title"], "Process Episode 1")
        self.assertEqual(result[0]["air_date"], "2025-01-01")
        self.assertTrue(result[0]["history"], [episode_1])

        self.assertEqual(result[1]["episode_number"], 2)
        self.assertEqual(result[1]["title"], "Process Episode 2")
        self.assertEqual(result[1]["air_date"], "2025-01-08")
        self.assertTrue(result[0]["history"], [episode_2])

        self.assertEqual(result[2]["episode_number"], 3)
        self.assertEqual(result[2]["title"], "Process Episode 3")
        self.assertEqual(result[2]["air_date"], "2025-01-15")
        self.assertFalse(result[2]["history"], [])

    def test_hardcover_get_tags(self):
        """Test the get_tags function from Hardcover provider."""
        tags_data = [{"tag": "Science Fiction"}, {"tag": "Fantasy"}]
        result = hardcover.get_tags(tags_data)
        self.assertEqual(result, ["Science Fiction", "Fantasy"])

        self.assertIsNone(hardcover.get_tags(None))

    def test_hardcover_get_ratings(self):
        """Test the get_ratings function from Hardcover provider."""
        self.assertEqual(hardcover.get_ratings(4.5), 9.0)

        self.assertIsNone(hardcover.get_ratings(None))

    def test_hardcover_get_edition_details(self):
        """Test the get_edition_details function from Hardcover provider."""
        edition_data = {
            "edition_format": "Paperback",
            "isbn_13": "9781234567890",
            "isbn_10": "1234567890",
            "publisher": {"name": "Test Publisher"},
        }

        result = hardcover.get_edition_details(edition_data)
        self.assertEqual(result["format"], "Paperback")
        self.assertEqual(result["publisher"], "Test Publisher")
        self.assertEqual(result["isbn"], ["1234567890", "9781234567890"])

        self.assertEqual(hardcover.get_edition_details(None), {})

        no_publisher = {
            "edition_format": "Paperback",
            "isbn_13": "9781234567890",
        }
        result = hardcover.get_edition_details(no_publisher)
        self.assertEqual(result["publisher"], None)

    def test_handle_error_hardcover_unauthorized(self):
        """Test the handle_error function with Hardcover unauthorized error."""
        mock_response = MagicMock()
        mock_response.status_code = 401  # Unauthorized
        mock_response.json.return_value = {"error": "Invalid API key"}

        error = requests.exceptions.HTTPError("401 Unauthorized")
        error.response = mock_response

        with self.assertRaises(services.ProviderAPIError) as cm:
            hardcover.handle_error(error)

        self.assertEqual(cm.exception.provider, Sources.HARDCOVER.value)

    def test_handle_error_hardcover_other(self):
        """Test the handle_error function with Hardcover other error."""
        mock_response = MagicMock()
        mock_response.status_code = 500  # Server error
        mock_response.json.return_value = {"error": "Server error"}

        error = requests.exceptions.HTTPError("500 Server Error")
        error.response = mock_response

        with self.assertRaises(services.ProviderAPIError) as cm:
            hardcover.handle_error(error)

        self.assertEqual(cm.exception.provider, Sources.HARDCOVER.value)

    def test_handle_error_hardcover_json_error(self):
        """Test the handle_error function with JSON decode error."""
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.json.side_effect = requests.exceptions.JSONDecodeError(
            "Invalid JSON",
            "",
            0,
        )

        error = requests.exceptions.HTTPError("500 Server Error")
        error.response = mock_response

        with self.assertRaises(services.ProviderAPIError) as cm:
            hardcover.handle_error(error)

        self.assertEqual(cm.exception.provider, Sources.HARDCOVER.value)


class CastOrderRegressionTests(TestCase):
    """Regression tests for cast ordering (issue #92) and TMDB aggregate role shapes."""

    def test_get_cast_credits_selects_top_role_across_wrapped_and_plain(self):
        """List-wrapped aggregate roles are a valid TMDB shape, not malformed.

        get_cast_credits flattens single-element list-wrapped role dicts and
        plain dicts into one list, then picks the highest-episode_count role
        across both shapes. The list-wrapped role here wins because it has the
        higher episode_count.
        """
        credits_data = {
            "cast": [
                {
                    "id": 1,
                    "name": "Actor",
                    "roles": [
                        [{"character": "Nested Role", "episode_count": 10}],
                        {"character": "Valid Role", "episode_count": 3},
                    ],
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                },
            ],
        }

        result = tmdb.get_cast_credits(credits_data, is_aggregate=True)

        self.assertEqual(result[0]["role"], "Nested Role")
        self.assertEqual(result[0]["episode_count"], 13)

    def test_all_list_wrapped_roles_not_empty(self):
        """A cast whose roles are all single-wrapped lists must still resolve a role.

        Matches the real TMDB shape for shows like The Good Doctor where every
        aggregate role element is a single-element list wrapping a dict.
        """
        credits_data = {
            "cast": [
                {
                    "id": 1,
                    "name": "Actor",
                    "roles": [
                        [{"character": "Wrapped Role", "episode_count": 4}],
                        [{"character": "Another Role", "episode_count": 2}],
                    ],
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                },
            ],
        }

        result = tmdb.get_cast_credits(credits_data, is_aggregate=True)

        self.assertEqual(result[0]["role"], "Wrapped Role")
        self.assertEqual(result[0]["episode_count"], 6)

    def test_get_cast_credits_flat_dict_roles_unchanged(self):
        """The canonical flat-dict aggregate shape must be unaffected by flattening.

        Regression guard: the list-wrapping normalization must not change the
        output for the documented TMDB shape where every role element is a
        plain dict. Top role by episode_count and summed episode_count must
        match the pre-flattening behavior.
        """
        credits_data = {
            "cast": [
                {
                    "id": 1,
                    "name": "Actor",
                    "roles": [
                        {"character": "Main Role", "episode_count": 8},
                        {"character": "Recurring Role", "episode_count": 3},
                    ],
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                },
            ],
        }

        result = tmdb.get_cast_credits(credits_data, is_aggregate=True)

        self.assertEqual(result[0]["role"], "Main Role")
        self.assertEqual(result[0]["episode_count"], 11)

    def test_get_cast_credits_roles_missing_or_empty(self):
        """A cast member with no roles must not crash and must fall back cleanly.

        Covers roles absent, roles=None, and roles=[] — the aggregate branch
        must produce a cast entry with the outer character and no episode count
        rather than raising.
        """
        for roles in (None, []):
            credits_data = {
                "cast": [
                    {
                        "id": 1,
                        "name": "Actor",
                        "character": "Fallback Role",
                        "roles": roles,
                        "known_for_department": "Acting",
                        "gender": 2,
                        "profile_path": None,
                    },
                ],
            }
            result = tmdb.get_cast_credits(credits_data, is_aggregate=True)
            self.assertEqual(result[0]["role"], "Fallback Role")
            self.assertIsNone(result[0]["episode_count"])

        # roles key absent entirely — must behave the same as None/[].
        credits_data = {
            "cast": [
                {
                    "id": 1,
                    "name": "Actor",
                    "character": "Fallback Role",
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                },
            ],
        }
        result = tmdb.get_cast_credits(credits_data, is_aggregate=True)
        self.assertEqual(result[0]["role"], "Fallback Role")
        self.assertIsNone(result[0]["episode_count"])

    def test_get_cast_credits_order_zero_is_first(self):
        """Cast member with order=0 must sort before members with higher orders."""
        credits_data = {
            "cast": [
                {
                    "id": 2,
                    "name": "Second Actor",
                    "character": "Side Role",
                    "order": 1,
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                },
                {
                    "id": 1,
                    "name": "Lead Actor",
                    "character": "Main Role",
                    "order": 0,
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                },
            ],
        }
        result = tmdb.get_cast_credits(credits_data)
        self.assertEqual(result[0]["name"], "Lead Actor")
        self.assertEqual(result[0]["order"], 0)
        self.assertEqual(result[1]["name"], "Second Actor")

    def test_get_cast_credits_order_zero_not_treated_as_missing(self):
        """order=0 must not be conflated with order=None (missing order)."""
        credits_data = {
            "cast": [
                {
                    "id": 10,
                    "name": "No Order Actor",
                    "character": "Unknown Spot",
                    "order": None,
                    "known_for_department": "Acting",
                    "gender": 1,
                    "profile_path": None,
                },
                {
                    "id": 11,
                    "name": "First Billed",
                    "character": "Lead",
                    "order": 0,
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                },
            ],
        }
        result = tmdb.get_cast_credits(credits_data)
        # order=0 must come before order=None
        self.assertEqual(result[0]["name"], "First Billed")
        self.assertEqual(result[1]["name"], "No Order Actor")

    def test_normalize_credit_rows_preserves_order_zero(self):
        """_normalize_credit_rows must store sort_order=0, not None."""
        rows = [
            {
                "person_id": "42",
                "name": "Top Billed",
                "image": "",
                "known_for_department": "Acting",
                "gender": "male",
                "role": "Hero",
                "department": "Acting",
                "order": 0,
            },
        ]
        result = _normalize_credit_rows(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["sort_order"], 0)

    def test_normalize_credit_rows_coerces_non_string_text_fields(self):
        """Provider numeric text fields must not crash credit normalization."""
        result = _normalize_credit_rows(
            [
                {
                    "person_id": 42,
                    "name": 123,
                    "image": 456,
                    "known_for_department": 789,
                    "role": 101,
                    "department": 112,
                },
            ],
        )

        self.assertEqual(result[0]["name"], "123")
        self.assertEqual(result[0]["known_for_department"], "789")
        self.assertEqual(result[0]["role"], "101")

    def test_get_cast_credits_aggregate_roles_wrapped_in_list(self):
        """Roles may ship as a list of lists when a credit repeats per episode.

        Real TMDB aggregate_credits for the-good-doctor (71712) returns each
        role element as a single-element list of a dict, e.g.
        {"roles": [{"credit_id": "...", "character": "Dr. Shaun Murphy",
                    "episode_count": 126}]}. get_cast_credits must not crash
        on the list element and must still pick the top role by episode_count.
        """
        credits_data = {
            "cast": [
                {
                    "id": 1,
                    "name": "Lead",
                    "character": "Dr. Main",
                    "order": 0,
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                    "roles": [
                        [
                            {
                                "credit_id": "x1",
                                "character": "Dr. Main",
                                "episode_count": 126,
                            }
                        ]
                    ],
                },
                {
                    "id": 2,
                    "name": "Supporting",
                    "character": "Side Role",
                    "order": 1,
                    "known_for_department": "Acting",
                    "gender": 2,
                    "profile_path": None,
                    "roles": [
                        [
                            {
                                "credit_id": "x2",
                                "character": "Side Role",
                                "episode_count": 12,
                            }
                        ]
                    ],
                },
            ]
        }
        result = tmdb.get_cast_credits(credits_data, is_aggregate=True)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["name"], "Lead")
        self.assertEqual(result[0]["episode_count"], 126)
        self.assertEqual(result[0]["role"], "Dr. Main")
        self.assertEqual(result[1]["name"], "Supporting")
        self.assertEqual(result[1]["episode_count"], 12)


class OpenLibraryPublishDateTests(TestCase):
    """Cover the free-form publish_date formats OpenLibrary returns."""

    def test_abbreviated_month_comma(self):
        result = openlibrary.get_publish_date({"publish_date": "Sep 27, 2016"})
        self.assertEqual(result, "2016-09-27")

    def test_full_month_comma(self):
        result = openlibrary.get_publish_date({"publish_date": "January 19, 2001"})
        self.assertEqual(result, "2001-01-19")

    def test_day_full_month(self):
        result = openlibrary.get_publish_date({"publish_date": "18 March 2025"})
        self.assertEqual(result, "2025-03-18")

    def test_day_abbreviated_month(self):
        result = openlibrary.get_publish_date({"publish_date": "27 Sep 2016"})
        self.assertEqual(result, "2016-09-27")

    def test_month_and_year_only(self):
        self.assertEqual(
            openlibrary.get_publish_date({"publish_date": "March 2025"}),
            "2025-03-01",
        )
        self.assertEqual(
            openlibrary.get_publish_date({"publish_date": "Mar 2025"}),
            "2025-03-01",
        )

    def test_year_only(self):
        result = openlibrary.get_publish_date({"publish_date": "2016"})
        self.assertEqual(result, "2016-01-01")

    def test_copyright_prefix_stripped(self):
        result = openlibrary.get_publish_date({"publish_date": "cop. Sep 27, 2016"})
        self.assertEqual(result, "2016-09-27")

    def test_unparseable_returns_original(self):
        result = openlibrary.get_publish_date({"publish_date": "sometime in spring"})
        self.assertEqual(result, "sometime in spring")

    def test_missing_publish_date_returns_none(self):
        self.assertIsNone(openlibrary.get_publish_date({}))


class GetTvdbEpisodeImageMapErrorLogging(TestCase):
    """A TVDB 404 means the TMDB season/episode doesn't exist under TVDB's own
    numbering (common for grouped-anime shows) - expected, not a warning.
    """

    def setUp(self):
        cache.clear()

    @staticmethod
    def _provider_error(status_code):
        error = Exception("boom")
        error.response = MagicMock(status_code=status_code, headers={})
        return services.ProviderAPIError(Sources.TVDB.value, error)

    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tvdb.enabled", return_value=True)
    def test_404_logs_at_info(self, _mock_enabled, mock_tv_with_seasons):
        mock_tv_with_seasons.side_effect = self._provider_error(404)

        with self.assertLogs("app.providers.tmdb", level="INFO") as captured:
            result = tmdb.get_tvdb_episode_image_map("352408", 1, tmdb_media_id="82684")

        self.assertEqual(result, {})
        self.assertTrue(
            any(record.levelname == "INFO" for record in captured.records),
        )
        self.assertFalse(
            any(record.levelname == "WARNING" for record in captured.records),
        )

    @patch("app.providers.tvdb.tv_with_seasons")
    @patch("app.providers.tvdb.enabled", return_value=True)
    def test_non_404_still_logs_at_warning(self, _mock_enabled, mock_tv_with_seasons):
        mock_tv_with_seasons.side_effect = self._provider_error(500)

        with self.assertLogs("app.providers.tmdb", level="INFO") as captured:
            result = tmdb.get_tvdb_episode_image_map("352408", 1, tmdb_media_id="82684")

        self.assertEqual(result, {})
        self.assertTrue(
            any(record.levelname == "WARNING" for record in captured.records),
        )
