"""Official response boundaries for episode and season identity."""

from copy import deepcopy
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from app.metadata_utils import read_only_provider_counts
from app.providers import tmdb, tvdb
from app.services.episode_evidence import listed_episode_id, provider_manifests


class ProviderEpisodeIdentityTests(TestCase):
    """Exercise typed assertions independently from display metadata."""

    def setUp(self):
        cache.clear()

    @staticmethod
    def tmdb_listing(season=1, number=1):
        return {
            "id": 1396,
            "seasons": [{"id": 3572, "season_number": season}],
            f"season/{season}": {
                "id": 3572,
                "season_number": season,
                "episodes": [
                    {"id": 62085, "season_number": season, "episode_number": number},
                ],
            },
            f"season/{season}/external_ids": {"id": 3572, "tvdb_id": 30272},
        }

    @staticmethod
    def tvdb_listing(season=1, number=1):
        row = {
            "id": 30272,
            "number": season,
            "type": {"id": 1, "name": "Aired Order", "type": "official"},
        }
        return (
            {"id": 81189, "defaultSeasonType": 1, "seasons": [row]},
            row
            | {
                "seriesId": 81189,
                "episodes": [
                    {
                        "id": 349232,
                        "seriesId": 81189,
                        "seasonNumber": season,
                        "number": number,
                    }
                ],
            },
        )

    @patch.object(tmdb, "get_tvdb_episode_image_map", return_value={})
    @patch.object(tmdb, "tv_with_seasons", return_value={"title": "Breaking Bad"})
    @patch.object(tmdb.services, "api_request")
    def test_tmdb_detail_requires_independent_membership_and_keeps_credits(
        self, request, _tv, _images
    ):
        request.return_value = {
            "id": 62085,
            "season_number": 1,
            "episode_number": 1,
            "external_ids": {"id": 62085, "imdb_id": "tt0959621", "tvdb_id": 349232},
            "credits": {
                "crew": [],
                "cast": [{"id": 1, "name": "Guest", "character": "Witness"}],
            },
        }
        with read_only_provider_counts():
            self.assertNotIn("episode_ids", tmdb.episode("1396", 1, 1))
        self.assertFalse(provider_manifests().exists())
        ids = tmdb._record_season_identity(
            "1396", 1, self.tmdb_listing(), timezone.now()
        )
        self.assertEqual(ids, {"tmdb": "3572", "tvdb": "30272"})
        data = tmdb.episode("1396", 1, 1, refresh_evidence=True)
        self.assertEqual(
            data["episode_ids"],
            {"tmdb": "62085", "tvdb": "349232", "imdb": "tt0959621"},
        )
        self.assertEqual(data["cast"][0]["name"], "Guest")
        self.assertNotIn("episode_ids", tmdb.episode("1396", 1, 1))
        self.assertEqual(
            request.call_args.kwargs["params"]["append_to_response"],
            "credits,external_ids",
        )
        good = deepcopy(request.return_value)
        for changes in (
            {"success": False},
            {"id": None},
            {"show_id": 999},
            {"season_number": 2},
            {"episode_number": 3},
            {"external_ids": {"id": 999, "tvdb_id": 349232}},
            {"external_ids": {"tvdb_id": "349232-Pilot"}},
        ):
            with self.subTest(changes=changes):
                request.return_value = good | changes
                self.assertNotIn(
                    "episode_ids", tmdb.episode("1396", 1, 1, refresh_evidence=True)
                )
                self.assertFalse(
                    provider_manifests("tmdb").get(issuer="tmdb_episode_details").valid
                )

    def test_tmdb_listing_rejects_duplicate_positions_native_ids_or_bad_parent(self):
        cases = [
            {"id": 99, "season_number": 1, "episode_number": 1},
            {"id": 62085, "season_number": 1, "episode_number": 9},
            {"id": 99, "season_number": 1, "episode_number": 9, "show_id": 15},
            {"id": 99, "season_number": 5, "episode_number": 9},
            {"id": True, "season_number": 1, "episode_number": 9},
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                raw = self.tmdb_listing()
                raw["season/1"]["episodes"].append(extra)
                self.assertFalse(
                    tmdb._record_season_identity("1396", 1, raw, timezone.now())
                )
                self.assertIsNone(listed_episode_id("tmdb", 1396, 1, 1))
        raw = self.tmdb_listing()
        raw["season/1/external_ids"]["id"] = 99
        self.assertFalse(tmdb._record_season_identity("1396", 1, raw, timezone.now()))
        for reported in (None, "", {}, 99):
            with self.subTest(reported=reported):
                raw = self.tmdb_listing()
                raw["season/1"]["id"] = reported
                self.assertFalse(
                    tmdb._record_season_identity("1396", 1, raw, timezone.now())
                )

    @patch.object(tmdb.services, "api_request")
    def test_tmdb_bulk_listing_captures_native_ids_without_episode_requests(
        self, request
    ):
        raw = self.tmdb_listing()
        del raw["season/1"]["id"]
        del raw["season/1/external_ids"]["id"]
        raw["season/1"]["_id"] = "52542272760ee313280005f8"
        raw["season/1"]["episodes"][0]["show_id"] = 1396
        raw.update(
            name="Breaking Bad",
            original_name="Breaking Bad",
            poster_path=None,
            overview="Series",
            genres=[],
            vote_average=0,
            vote_count=0,
            status="Ended",
            first_air_date="2008-01-20",
            last_air_date="2013-09-29",
            number_of_seasons=1,
            number_of_episodes=1,
            episode_run_time=[],
            production_companies=[],
            production_countries=[],
            spoken_languages=[],
            external_ids={"tvdb_id": 81189},
        )
        raw["seasons"][0].update(
            name="Season 1", air_date="2008-01-20", episode_count=1
        )
        raw["season/1"].update(
            name="Season 1",
            poster_path=None,
            overview="Season",
            vote_average=0,
            air_date="2008-01-20",
        )
        raw["season/1"]["episodes"][0].update(
            name="Pilot", runtime=58, vote_count=10, air_date="2008-01-20"
        )
        request.return_value = raw
        with read_only_provider_counts():
            tmdb.tv_with_seasons("1396", [1])
        self.assertFalse(provider_manifests().exists())
        season = tmdb.tv_with_seasons("1396", [1], refresh_evidence=True)["season/1"]
        self.assertEqual(request.call_count, 2)
        self.assertIn(
            "season/1/external_ids",
            request.call_args.kwargs["params"]["append_to_response"].split(","),
        )
        self.assertEqual(season["provider_season_id"], "3572")
        self.assertEqual(season["season_ids"], {"tmdb": "3572", "tvdb": "30272"})
        self.assertEqual(season["episodes"][0]["provider_episode_id"], "62085")
        self.assertEqual(season["max_progress"], 1)
        self.assertEqual(listed_episode_id("tmdb", 1396, 1, 1), "62085")
        with self.assertNumQueries(0):
            self.assertEqual(tmdb.tv_with_seasons("1396", [1])["season/1"], season)
        self.assertEqual(request.call_count, 2)
        raw["seasons"][0]["episode_count"] = 2
        tmdb.tv_with_seasons("1396", [1], refresh_evidence=True)
        self.assertIsNone(listed_episode_id("tmdb", 1396, 1, 1))

    @patch.object(tvdb, "_request")
    def test_tvdb_extended_records_only_typed_matching_episode_references(
        self, request
    ):
        series, raw = self.tvdb_listing()
        self.assertEqual(
            tvdb._record_season_identity("81189", 1, series, raw, timezone.now()),
            {"tvdb": "30272"},
        )
        remote = {"sourceName": "IMDB", "type": 2, "id": "tt0959621"}
        detail = {
            "id": 349232,
            "seasonNumber": 1,
            "number": 1,
            "seriesId": 81189,
            "remoteIds": [
                remote,
                {
                    "sourceName": "TheMovieDB.com",
                    "type": 9,
                    "id": "1396/season/1/episode/1",
                },
            ],
        }

        def respond(path):
            if path == "sources/types":
                return {
                    "data": [
                        {"id": 2, "name": "IMDB"},
                        {"id": 9, "name": "TheMovieDB.com"},
                    ]
                }
            self.assertEqual(path, "episodes/349232/extended")
            return {"data": detail}

        request.side_effect = respond
        address = {"expected_address": ("81189", 1, 1), "refresh_evidence": True}
        self.assertEqual(
            tvdb.episode_by_id(349232, **address)["episode_ids"],
            {"tvdb": "349232", "imdb": "tt0959621"},
        )
        original = deepcopy(detail)
        detail = original | {"seriesId": 17}
        self.assertEqual(
            tvdb.episode_by_id(349232, refresh_evidence=True)["series_id"], 17
        )
        self.assertFalse(provider_manifests("tvdb", 17).exists())
        for changes in (
            {"remoteIds": [remote, remote | {"id": "tt2"}]},
            {"remoteIds": [remote | {"type": 9}]},
            {"id": None},
            {"id": 18},
            {"seriesId": 77},
            {"number": 2},
            {"seasonNumber": 9},
        ):
            with self.subTest(changes=changes):
                detail = original | changes
                self.assertNotIn(
                    "episode_ids", tvdb.episode_by_id(349232, **address) or {}
                )
                self.assertFalse(
                    provider_manifests("tvdb").get(issuer="tvdb_episode_extended").valid
                )
        request.side_effect = None
        request.return_value = {"status": "failure", "data": original}
        self.assertIsNone(tvdb.episode_by_id(349232, **address))

    def test_tvdb_alternate_order_wrong_parent_and_duplicate_listings_are_held(self):
        series, raw = self.tvdb_listing()
        for root, season in (
            (series | {"id": 42}, raw),
            (series, raw | {"seriesId": 42}),
            (series | {"defaultSeasonType": 2}, raw),
            (series, raw | {"type": {"name": "DVD"}}),
            (series | {"seasons": series["seasons"] * 2}, raw),
            (series, raw | {"episodes": raw["episodes"] * 2}),
            (
                series,
                raw
                | {
                    "episodes": [
                        {"id": 349232, "seriesId": 42, "seasonNumber": 1, "number": 1}
                    ]
                },
            ),
        ):
            with self.subTest(root=root, season=season):
                self.assertFalse(
                    tvdb._record_season_identity(
                        "81189", 1, root, season, timezone.now()
                    )
                )
                self.assertIsNone(listed_episode_id("tvdb", 81189, 1, 1))

    @patch.object(tvdb, "_get_series_episode_translations", return_value={})
    @patch.object(tvdb, "tv", return_value={"title": "Show"})
    @patch.object(tvdb, "_get_series_extended")
    @patch.object(tvdb, "_request")
    def test_zero_season_and_episode_use_normal_tvdb_entry_points(
        self, request, root, _tv, _translations
    ):
        series, raw = self.tvdb_listing(season=0, number=0)
        root.return_value = series

        def respond(path, **_kwargs):
            if path == "seasons/30272/extended":
                return {"data": raw}
            if path == "seasons/30272/translations/eng":
                return {"data": {"name": "Specials"}}
            self.assertEqual(path, "episodes/349232/extended")
            return {"data": raw["episodes"][0] | {"remoteIds": []}}

        request.side_effect = respond
        season = tvdb.tv_with_seasons("81189", [0], refresh_evidence=True)["season/0"]
        self.assertEqual(season["provider_season_id"], "30272")
        self.assertEqual(season["episodes"][0]["provider_episode_id"], "349232")
        self.assertEqual(season["episodes"][0]["episode_number"], 0)
        self.assertEqual(
            tvdb.episode("81189", 0, 0, refresh_evidence=True)["episode_ids"],
            {"tvdb": "349232"},
        )
        self.assertTrue(
            tmdb._record_season_identity(
                "1396", 0, self.tmdb_listing(0, 0), timezone.now()
            )
        )
        self.assertEqual(listed_episode_id("tmdb", 1396, 0, 0), "62085")
