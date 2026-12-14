"""IGDB franchise/collection catalogue endpoints (#2260)."""

from http import HTTPStatus as HTTP  # noqa: N814
from unittest.mock import patch

from app.models import Game, Item, Sources, Status
from app.providers.services import ProviderNotConfiguredError

from .base import FloppyApiTestCase


def _game(media_id, title, release_date):
    return {
        "media_id": str(media_id),
        "source": Sources.IGDB.value,
        "media_type": "game",
        "title": title,
        "image": "http://example.com/cover.jpg",
        "year": int(release_date[:4]) if release_date else None,
        "release_date": release_date,
        "role": "",
        "department": "",
        "credit_type": "game",
        "sort_order": 0,
    }


def _profile(kind, group_id, games, name="Grand Theft Auto"):
    return {
        "media_id": str(group_id),
        "kind": kind,
        "source": Sources.IGDB.value,
        "source_url": "https://www.igdb.com/franchises/grand-theft-auto",
        "title": name,
        "name": name,
        "slug": "grand-theft-auto",
        "image": "",
        "description": "",
        "details": {"games_count": len(games)},
        "games": games,
    }


FRANCHISE_GAMES = [
    _game(1191, "Grand Theft Auto VI", "2026-11-19"),
    _game(122, "Grand Theft Auto IV", "2008-04-29"),
    _game(102, "Grand Theft Auto III", "2001-10-22"),
]


class GameGroupApiTests(FloppyApiTestCase):
    def setUp(self):
        super().setUp()
        tracked = Item.objects.create(
            media_id="122",
            source=Sources.IGDB.value,
            media_type="game",
            title="Grand Theft Auto IV",
            image="http://example.com/gta4.jpg",
            provider_franchise_id="1021",
            provider_franchise_name="Grand Theft Auto",
        )
        Game.objects.create(item=tracked, user=self.user1, status=Status.COMPLETED.value)
        self.profile_patch = patch(
            "app.providers.igdb.game_group_profile",
            side_effect=lambda kind, group_id: _profile(kind, group_id, FRANCHISE_GAMES)
            if str(group_id) == "1021"
            else None,
        )
        self.mock_profile = self.profile_patch.start()
        self.addCleanup(self.profile_patch.stop)

    def test_franchise_entity_includes_untracked_catalogue_games(self):
        item_count = Item.objects.count()
        game_count = Game.objects.count()

        response = self.client.get("/api/v1/franchises/igdb/1021/", **self.auth_headers)

        self.assertEqual(response.status_code, HTTP.OK)
        body = response.json()
        self.assertEqual(body["kind"], "franchise")
        self.assertEqual(body["entity"]["name"], "Grand Theft Auto")
        self.assertEqual(body["entity"]["id"], "1021")
        self.assertEqual(body["gamesCount"], 3)
        self.assertEqual(body["libraryCount"], 1)
        self.assertEqual(
            [entry["mediaId"] for entry in body["results"]], ["102", "122", "1191"]
        )
        self.assertEqual(body["pagination"]["total"], 3)
        self.assertEqual(body["resultsLabel"], "3 games")
        self.assertEqual(body["filterBar"]["filters"]["sort"], "release")
        self.assertEqual(body["filterBar"]["filters"]["direction"], "asc")
        self.assertEqual(body["filterBar"]["options"]["statuses"], False)
        self.assertEqual(
            body["filterBar"]["options"]["sections"][0]["options"][1],
            {"value": "collected", "label": "In your library"},
        )
        self.assertEqual(body["entity"]["hero"]["eyebrow"], "Franchise · IGDB")
        self.assertEqual(body["labels"]["noTitles"], "No games found.")
        # A read never creates trackers or items for untracked catalogue games.
        self.assertEqual(Item.objects.count(), item_count)
        self.assertEqual(Game.objects.count(), game_count)

    def test_games_endpoint_paginates_without_overlap(self):
        first = self.client.get(
            "/api/v1/franchises/igdb/1021/games/?limit=2&page=1", **self.auth_headers
        ).json()
        second = self.client.get(
            "/api/v1/franchises/igdb/1021/games/?limit=2&page=2", **self.auth_headers
        ).json()

        self.assertEqual([entry["mediaId"] for entry in first["results"]], ["102", "122"])
        self.assertEqual(first["pagination"]["next"], 2)
        self.assertEqual([entry["mediaId"] for entry in second["results"]], ["1191"])
        self.assertIsNone(second["pagination"]["next"])

    def test_library_only_and_title_sort(self):
        body = self.client.get(
            "/api/v1/franchises/igdb/1021/games/?library_only=true&sort=title",
            **self.auth_headers,
        ).json()

        self.assertEqual([entry["mediaId"] for entry in body["results"]], ["122"])
        self.assertEqual(body["pagination"]["total"], 1)
        self.assertEqual(body["resultsLabel"], "1 game")
        self.assertEqual(body["counts"][0]["label"], "3 games")
        self.assertEqual(body["filterBar"]["filters"]["fields"]["library"], "collected")
        self.assertEqual(body["labels"]["noTitles"], "No games from this group are in your library yet.")

    def test_title_desc_sort_orders_games_reverse_alpha(self):
        body = self.client.get(
            "/api/v1/franchises/igdb/1021/games/?sort=title_desc",
            **self.auth_headers,
        ).json()

        self.assertEqual(
            [entry["mediaId"] for entry in body["results"]], ["1191", "122", "102"]
        )
        self.assertEqual(body["sort"], "title_desc")

    def test_collection_route_is_a_distinct_kind(self):
        body = self.client.get("/api/v1/collections/igdb/1021/", **self.auth_headers).json()

        self.assertEqual(body["kind"], "collection")
        self.assertEqual(self.mock_profile.call_args.args[0], "collection")

    def test_unknown_group_and_source_are_404(self):
        unknown = self.client.get("/api/v1/franchises/igdb/99999/", **self.auth_headers)
        wrong_source = self.client.get("/api/v1/franchises/tmdb/1021/", **self.auth_headers)

        self.assertEqual(unknown.status_code, HTTP.NOT_FOUND)
        self.assertEqual(wrong_source.status_code, HTTP.NOT_FOUND)

    def test_bad_pagination_and_sort_are_400(self):
        for path in (
            "/api/v1/franchises/igdb/1021/games/?sort=score",
            "/api/v1/franchises/igdb/1021/games/?limit=0",
            "/api/v1/franchises/igdb/1021/games/?limit=201",
            "/api/v1/franchises/igdb/1021/games/?page=abc",
        ):
            response = self.client.get(path, **self.auth_headers)
            self.assertEqual(response.status_code, HTTP.BAD_REQUEST, path)

    def test_unconfigured_provider_falls_back_to_library_games(self):
        self.mock_profile.side_effect = ProviderNotConfiguredError(
            "igdb", "IGDB is not configured."
        )

        response = self.client.get("/api/v1/franchises/igdb/1021/", **self.auth_headers)

        self.assertEqual(response.status_code, HTTP.OK)
        body = response.json()
        self.assertFalse(body["catalogueAvailable"])
        self.assertEqual([entry["mediaId"] for entry in body["results"]], ["122"])

    def test_unconfigured_provider_without_library_games_is_502(self):
        self.mock_profile.side_effect = ProviderNotConfiguredError(
            "igdb", "IGDB is not configured."
        )

        response = self.client.get("/api/v1/franchises/igdb/4242/", **self.auth_headers)

        self.assertEqual(response.status_code, HTTP.BAD_GATEWAY)
        self.assertEqual(response.json()["errors"]["provider"], "igdb")
        self.assertIn("settings_path", response.json()["errors"])


class GameGroupDetailProjectionTests(FloppyApiTestCase):
    """Structured franchise/collection refs on the game detail read."""

    @patch(
        "api.fork_views_detail.services.get_media_metadata",
        return_value={
            "title": "Grand Theft Auto IV",
            "details": {},
            "related": {},
            "provider_franchise_id": "1021",
            "provider_franchise_name": "Grand Theft Auto",
            "provider_franchise_ids": [
                {"id": "1021", "name": "Grand Theft Auto"},
                {"id": "555", "name": "Rockstar Universe"},
            ],
            "provider_collection_id": "777",
            "provider_collection_name": "",
            "provider_collection_ids": [{"id": "777", "name": ""}],
        },
    )
    def test_untracked_game_detail_carries_structured_refs(self, _metadata):
        response = self.client.get(
            "/api/v1/media/game/igdb/122/detail/", **self.auth_headers
        )

        self.assertEqual(response.status_code, HTTP.OK)
        secondary = response.json()["secondary"]
        self.assertEqual(
            [(ref["kind"], ref["id"], ref["name"]) for ref in secondary["franchises_linked"]],
            [("franchise", "1021", "Grand Theft Auto"), ("franchise", "555", "Rockstar Universe")],
        )
        self.assertEqual(
            secondary["franchises_linked"][0]["href"],
            "/franchise/igdb/1021/grand-theft-auto",
        )
        self.assertEqual(
            [(ref["kind"], ref["id"]) for ref in secondary["collections_linked"]],
            [("collection", "777")],
        )
        self.assertEqual(
            secondary["collections_linked"][0]["href"], "/collection/igdb/777/777"
        )
