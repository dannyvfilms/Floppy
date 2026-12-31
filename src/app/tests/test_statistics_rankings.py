from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from app.models import Album, Artist, Item, MediaTypes, Music, Sources
from app.statistics_aggregator import _build_scores_and_top_rated
from app.statistics_rankings import (
    _rated_music_metadata,
    build_statistics_rankings,
    refresh_ranking_artwork,
)


class StatisticsRatingMetadataTests(TestCase):
    def test_music_metadata_is_batched_by_item_identity(self):
        user = get_user_model().objects.create_user(username="rating-music")
        artist = Artist.objects.create(name="Artist")
        album = Album.objects.create(title="Album", artist=artist)
        items = Item.objects.bulk_create([
            Item(title=f"Track {index}", source=Sources.MANUAL.value,
                 media_id=f"provider-{index}", media_type=MediaTypes.MUSIC.value)
            for index in range(25)
        ])
        Music.objects.bulk_create([
            Music(user=user, item=item, album=album, artist=artist, score=8) for item in items
        ])
        metas = [{"item_id": item.pk, "media_id": item.media_id} for item in items]
        metas.append({"album_id": album.pk})
        with self.assertNumQueries(2):
            tracks, albums = _rated_music_metadata(metas, user)
        self.assertEqual(set(tracks), {item.pk for item in items})
        self.assertEqual(albums[album.pk]["artist__name"], "Artist")


class StatisticsRankingTests(SimpleTestCase):
    def test_exact_distribution_preserves_fractional_and_zero_scores(self):
        acc = SimpleNamespace(items_by_type={"game": {
            i: {"score": score, "media_id": None} for i, score in enumerate((0, 0.5, 1, 8.5, None))
        }})
        with patch("app.statistics_aggregator._shared_media_objects", return_value={}):
            distribution, _, _, average, count = _build_scores_and_top_rated(acc, ["game"], 5, {})
        dataset = distribution["datasets"][0]
        self.assertEqual(dataset["exact_scores"], [(0, 1), (0.25, 1), (0.5, 1), (4.25, 1)])
        self.assertEqual(dataset["data"], [3, 0, 0, 0, 1, 0])
        self.assertEqual((average, count), (1.25, 4))

    @patch("app.statistics_rankings.attach_list_art")
    @patch("app.statistics_rankings._rated_titles", return_value=[])
    @patch("app.statistics_rankings._collection_platforms", return_value={1: "Nintendo Wii"})
    @patch("app.statistics_rankings._read_metadata")
    def test_rating_groups_use_all_range_items_and_resolve_platforms(self, metadata, _platforms, _rated, _art):
        items = {i: {"id": i, "title": f"Game {i}", "source": "igdb", "media_id": str(i),
                     "image": "", "genres": ["Drama", "drama"], "release_datetime": None,
                     "country": "", "languages": [],
                     "provider_franchise_ids": [{"name": "Zelda"}],
                     "provider_collection_name": "zelda",
                     "platforms": ["PC", "Switch"] if i < 3 else ["PC"]}
                 for i in range(1, 28)}
        metadata.return_value = (items, {})
        acc = SimpleNamespace(top_played_by_type={}, music_rollups={"tracks": {}},
                              podcast_rollups={"shows": {}}, minutes_by_type={})
        ratings = {i: {"item_id": i, "score": None if i == 27 else (0 if i == 1 else 8.5),
                       "media_type": "game"} for i in items}
        user = Mock(rating_scale_max=5)
        user.get_enabled_media_types.return_value = ["game"]
        with (patch("app.statistics_rankings.app_tags.media_url", side_effect=lambda item: f"/game/{item['id']}"),
              patch("app.statistics_rankings.app_tags.score_display", side_effect=lambda score, _: score / 2)):
            result = build_statistics_rankings(acc, user, [], None, None,
                rating_items={"game": ratings}, score_scale_max=5)
        drama = result["ratingInterests"]["genres"]["game"][0]
        self.assertEqual((drama["count"], drama["scoreTenths"], len(drama["rows"])), (26, 2125, 20))
        self.assertTrue(all(result["ratingContributorRows"][key]["score"] == 4.25 for key in drama["rows"]))
        platforms = {row["title"]: row for row in result["ratingInterests"]["platforms"]["game"]}
        self.assertEqual((platforms["Nintendo Wii"]["count"], platforms["Nintendo Wii"]["scoreTenths"]), (1, 0))
        self.assertEqual(platforms["PC"]["count"], 24)
        self.assertNotIn("Switch", platforms)
        franchise = result["ratingInterests"]["franchises"]["game"]
        self.assertEqual([(row["title"], row["count"]) for row in franchise], [("Zelda", 26)])

    def setUp(self):
        patcher = patch("app.statistics_rankings._read_studios", return_value={})
        self.studios = patcher.start()
        self.addCleanup(patcher.stop)
        for name, empty in (("_read_artist_countries", {}), ("_read_authors", ({}, {}))):
            patcher = patch(f"app.statistics_rankings.{name}", return_value=empty)
            patcher.start()
            self.addCleanup(patcher.stop)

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
                "provider_franchise_name": "Example Series",
                "provider_collection_name": "example series",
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
        franchises = rankings["interests"]["franchises"]["movie"]
        self.assertEqual([(row["title"], row["minutes"]) for row in franchises], [("Example Series", 120)])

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

    @patch("app.statistics_rankings.attach_list_art")
    @patch("app.statistics_rankings._rated_titles", return_value=[])
    @patch("app.statistics_rankings._read_album_years", return_value={7: 1994})
    @patch("app.statistics_rankings._read_metadata")
    def test_decades_studios_and_complete_type_counts(
        self, metadata, _years, _rated, _art
    ):
        item = {
            "id": 1,
            "title": "A Movie",
            "source": "tmdb",
            "media_id": "1",
            "image": "",
            "genres": [],
            "release_datetime": datetime(1999, 3, 31, tzinfo=UTC),
            "country": "",
            "languages": [],
        }
        metadata.return_value = ({1: item}, {1: []})
        # Two spellings of one studio on one title count that title once.
        self.studios.return_value = {1: ["Northlight", "NORTHLIGHT"]}
        acc = SimpleNamespace(
            top_played_by_type={
                "movie": {1: {"item_id": 1, "minutes": 120, "plays": 2}}
            },
            music_rollups={
                "tracks": {
                    "9": {
                        "id": 9,
                        "title": "Song",
                        "album_id": 7,
                        "minutes": 4,
                        "plays": 1,
                    }
                }
            },
            podcast_rollups={"shows": {}},
            minutes_by_type={"movie": 120, "music": 4},
        )
        user = Mock(rating_scale_max=10)
        user.get_enabled_media_types.return_value = ["movie", "music"]
        with patch("app.statistics_rankings._read_track_tags", return_value={}):
            rankings = build_statistics_rankings(acc, user, [], None, None)
        decades = rankings["interests"]["decades"]
        self.assertEqual(decades["movie"][0]["title"], "1990s")
        self.assertEqual(decades["music"][0]["title"], "1990s")
        studio = rankings["interests"]["studios"]["movie"]
        self.assertEqual(len(studio), 1)
        self.assertEqual((studio[0]["minutes"], studio[0]["count"]), (120, 1))
        self.assertEqual(studio[0]["titleKeys"], ["movie:1"])
        self.assertEqual(studio[0]["creditRank"], 0)
        for row in rankings["contributorRows"].values():
            self.assertNotIn("_studioRanks", row)
        self.assertEqual(rankings["counts"]["movie"], {"count": 2, "unit": "plays"})
        self.assertEqual(rankings["counts"]["music"], {"count": 1, "unit": "plays"})
        self.assertIn("decades", rankings["interestModes"])
        self.assertIn("studios", rankings["interestModes"])

    def _studio_rankings(self, titles):
        """Build rankings for movies given as (item_id, minutes, studio names)."""
        items = {
            item_id: {
                "id": item_id,
                "title": f"Movie {item_id}",
                "source": "tmdb",
                "media_id": str(item_id),
                "image": "",
                "genres": [],
                "release_datetime": None,
                "country": "",
                "languages": [],
            }
            for item_id, _minutes, _studios in titles
        }
        self.studios.return_value = {
            item_id: studios for item_id, _minutes, studios in titles
        }
        acc = SimpleNamespace(
            top_played_by_type={
                "movie": {
                    item_id: {"item_id": item_id, "minutes": minutes, "plays": 1}
                    for item_id, minutes, _studios in titles
                }
            },
            music_rollups={"tracks": {}},
            podcast_rollups={"shows": {}},
            minutes_by_type={"movie": sum(minutes for _, minutes, _ in titles)},
        )
        user = Mock(rating_scale_max=10)
        user.get_enabled_media_types.return_value = ["movie"]
        with (
            patch(
                "app.statistics_rankings._read_metadata",
                return_value=(items, {item_id: [] for item_id in items}),
            ),
            patch("app.statistics_rankings._rated_titles", return_value=[]),
            patch("app.statistics_rankings.attach_list_art"),
        ):
            return build_statistics_rankings(acc, user, [], None, None)

    def test_studio_buckets_carry_full_title_sets_and_best_credit_ranks(self):
        rankings = self._studio_rankings(
            [
                (1, 60, ["Alpha Studio", "Beta Studio"]),
                (2, 90, ["Beta Studio", "Alpha Studio"]),
                (3, 60, ["Gamma Studio"]),
            ]
        )
        studios = {
            row["title"]: row for row in rankings["interests"]["studios"]["movie"]
        }
        self.assertEqual(studios["Alpha Studio"]["titleKeys"], ["movie:1", "movie:2"])
        self.assertEqual(studios["Beta Studio"]["titleKeys"], ["movie:1", "movie:2"])
        self.assertEqual(studios["Alpha Studio"]["creditRank"], 0)
        self.assertEqual(studios["Beta Studio"]["creditRank"], 0)
        self.assertEqual(studios["Gamma Studio"]["titleKeys"], ["movie:3"])
        self.assertEqual(studios["Gamma Studio"]["creditRank"], 0)
        self.assertEqual(studios["Alpha Studio"]["minutes"], 150)
        self.assertEqual(studios["Alpha Studio"]["count"], 2)

    def test_studio_title_keys_keep_kinds_and_raw_minutes_apart(self):
        rankings = self._studio_rankings(
            [
                (1, 60, ["Alpha Studio"]),
                (2, 60, ["Beta Studio"]),
                (3, 60.4, ["Alpha Studio", "Delta Studio"]),
            ]
        )
        studios = {
            row["title"]: row for row in rankings["interests"]["studios"]["movie"]
        }
        self.assertEqual(studios["Beta Studio"]["titleKeys"], ["movie:2"])
        self.assertEqual(studios["Delta Studio"]["titleKeys"], ["movie:3"])
        self.assertEqual(studios["Alpha Studio"]["titleKeys"], ["movie:1", "movie:3"])
        self.assertEqual(studios["Alpha Studio"]["minutes"], 120.4)
