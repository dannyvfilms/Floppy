from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from app.statistics_rankings import build_statistics_rankings, refresh_ranking_artwork


class StatisticsRankingTests(SimpleTestCase):
    @patch("app.statistics_rankings.attach_list_art")
    def test_snapshot_picks_up_artwork_after_background_fetch(self, attach):
        row = {"kind": "game", "artItemId": 12, "image": "poster"}
        data = {"rankings": {"content": {"game": [row]}}}

        def attach_backdrop(days):
            entry = days[0]["entries"][0]
            self.assertEqual(entry["item"]["id"], 12)
            entry["landscape"] = "https://example.com/wide.jpg"

        attach.side_effect = attach_backdrop
        refresh_ranking_artwork(data)
        self.assertTrue(row["landscape"].endswith("wide.jpg"))

    @patch("app.statistics_rankings.attach_list_art")
    @patch("app.statistics_rankings._rated_titles", return_value=[])
    @patch("app.statistics_rankings._read_metadata")
    def test_country_aliases_share_one_bucket(self, metadata, _rated, _art):
        items = {
            item_id: {
                "id": item_id,
                "title": f"Movie {item_id}",
                "source": "tmdb",
                "media_id": str(item_id),
                "image": "",
                "genres": [],
                "release_datetime": None,
                "country": country,
                "languages": ["English"],
            }
            for item_id, country in (
                (1, "United States"),
                (2, "United States of America"),
            )
        }
        metadata.return_value = (items, {1: [], 2: []})
        acc = SimpleNamespace(
            top_played_by_type={
                "movie": {
                    item_id: {"item_id": item_id, "minutes": 60, "plays": 1}
                    for item_id in items
                }
            },
            music_rollups={"tracks": {}},
            podcast_rollups={"shows": {}},
            minutes_by_type={"movie": 120},
        )
        user = Mock(rating_scale_max=10)
        user.get_enabled_media_types.return_value = ["movie"]
        rankings = build_statistics_rankings(acc, user, [], None, None)
        countries = rankings["interests"]["countries"]["movie"]
        self.assertEqual(len(countries), 1)
        self.assertEqual(
            (countries[0]["title"], countries[0]["minutes"]), ("United States", 120)
        )
        self.assertEqual(rankings["interestModes"]["languages"], "Languages")
        self.assertEqual(rankings["interestModes"]["countries"], "Countries")

    @patch("app.statistics_rankings._rated_titles", return_value=[])
    @patch("app.statistics_rankings._read_metadata")
    @patch("app.statistics_rankings.attach_list_art")
    def test_ranked_and_interest_art_uses_history_backdrop(
        self, attach, metadata, _rated
    ):
        item = {
            "id": 1,
            "title": "A Movie",
            "source": "tmdb",
            "media_id": "1",
            "image": "https://example.com/poster.jpg",
            "genres": ["Drama"],
            "release_datetime": None,
            "country": "",
            "languages": [],
        }
        metadata.return_value = ({1: item}, {1: []})
        acc = SimpleNamespace(
            top_played_by_type={
                "movie": {1: {"item_id": 1, "minutes": 60, "plays": 1}}
            },
            music_rollups={"tracks": {}},
            podcast_rollups={"shows": {}},
            minutes_by_type={"movie": 60},
        )
        user = Mock(rating_scale_max=10)
        user.get_enabled_media_types.return_value = ["movie"]

        def attach_backdrop(days):
            for entry in days[0]["entries"]:
                entry["landscape"] = "https://example.com/backdrop.jpg"

        attach.side_effect = attach_backdrop
        rankings = build_statistics_rankings(acc, user, [], None, None)
        row = rankings["content"]["movie"][0]
        self.assertTrue(row["landscape"].endswith("backdrop.jpg"))
        self.assertNotIn("_artItem", row)
        self.assertEqual(
            rankings["contributorRows"][row["key"]]["landscape"], row["landscape"]
        )
