from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Game, Item, MediaTypes, Sources, Status


def _profile(games, name="Grand Theft Auto"):
    return {
        "media_id": "1021",
        "kind": "franchise",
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


def _game(media_id, title, release_date):
    return {
        "media_id": str(media_id),
        "source": Sources.IGDB.value,
        "media_type": MediaTypes.GAME.value,
        "title": title,
        "image": "http://example.com/cover.jpg",
        "year": int(release_date[:4]) if release_date else None,
        "release_date": release_date,
        "role": "",
        "department": "",
        "credit_type": "game",
        "sort_order": 0,
    }


class GameGroupDetailViewTests(TestCase):
    def setUp(self):
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)

    def _url(self, kind="franchise", group_id="1021"):
        return reverse(
            "franchise_detail" if kind == "franchise" else "collection_detail",
            kwargs={"source": Sources.IGDB.value, "group_id": group_id, "name": "x"},
        )

    @patch("app.providers.igdb.game_group_profile")
    def test_franchise_page_lists_tracked_and_untracked_games(self, mock_profile):
        tracked = Item.objects.create(
            media_id="122",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Grand Theft Auto IV",
            image="http://example.com/gta4.jpg",
            provider_franchise_id="1021",
            provider_franchise_name="Grand Theft Auto",
        )
        Game.objects.create(item=tracked, user=self.user, status=Status.COMPLETED.value)
        mock_profile.return_value = _profile(
            [
                _game(122, "Grand Theft Auto IV", "2008-04-29"),
                _game(1191, "Grand Theft Auto VI", "2026-11-19"),
            ]
        )

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/game_group_detail.html")
        self.assertContains(response, "Grand Theft Auto")
        self.assertContains(response, "Grand Theft Auto IV")
        self.assertContains(response, "Grand Theft Auto VI")
        self.assertContains(response, "2 games")
        self.assertEqual(response.context["entity"]["library_count"], 1)
        self.assertEqual(
            [entry["media_id"] for entry in response.context["entries"]],
            ["122", "1191"],
        )
        # Browsing created no tracker rows beyond the one already tracked.
        self.assertEqual(Game.objects.count(), 1)

    @patch("app.providers.igdb.game_group_profile", return_value=None)
    def test_franchise_page_falls_back_to_library_games(self, _mock_profile):
        Item.objects.create(
            media_id="122",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Grand Theft Auto IV",
            provider_franchise_id="1021",
            provider_franchise_name="Grand Theft Auto",
        )

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Grand Theft Auto IV")
        self.assertFalse(response.context["catalogue_available"])

    @patch("app.providers.igdb.game_group_profile", return_value=None)
    def test_unknown_franchise_is_404(self, _mock_profile):
        response = self.client.get(self._url(group_id="99999"))

        self.assertEqual(response.status_code, 404)

    @patch("app.providers.igdb.game_group_profile")
    def test_library_only_filter_and_title_sort(self, mock_profile):
        Item.objects.create(
            media_id="122",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Grand Theft Auto IV",
            provider_franchise_id="1021",
            provider_franchise_name="Grand Theft Auto",
        )
        mock_profile.return_value = _profile(
            [
                _game(1191, "Grand Theft Auto VI", "2026-11-19"),
                _game(122, "Grand Theft Auto IV", "2008-04-29"),
            ]
        )

        response = self.client.get(self._url() + "?library_only=1&sort=title")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [entry["media_id"] for entry in response.context["entries"]], ["122"]
        )
        self.assertContains(response, "1 game")
        self.assertContains(response, "In your library")

    @patch("app.providers.igdb.game_group_profile")
    def test_fragment_page_renders_only_catalogue_cards(self, mock_profile):
        mock_profile.return_value = _profile([
            _game(1191, "Grand Theft Auto VI", "2026-11-19"),
            _game(122, "Grand Theft Auto IV", "2008-04-29"),
        ])

        response = self.client.get(self._url() + "?fragment=1&sort=title_desc")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "app/components/game_group_cards.html")
        self.assertNotContains(response, "<html")
        self.assertContains(response, "Grand Theft Auto VI")
        self.assertContains(response, "Grand Theft Auto IV")
        first = response.content.decode().index("Grand Theft Auto VI")
        second = response.content.decode().index("Grand Theft Auto IV")
        self.assertLess(first, second)

    @patch("app.providers.igdb.game_group_profile")
    def test_last_card_loads_the_next_page_fragment(self, mock_profile):
        mock_profile.return_value = _profile([
            _game(index, f"Game {index:02d}", "2020-01-01") for index in range(1, 62)
        ])

        response = self.client.get(self._url())
        content = response.content.decode()

        self.assertEqual(response.context["pagination"]["next"], 2)
        self.assertEqual(content.count("data-game-group-card"), 60)
        self.assertIn("fragment=1", content)
        self.assertIn('hx-trigger="revealed threshold:200px once"', content)
        self.assertIn("Game 60", content)
        self.assertNotIn("Game 61", content)

        fragment = self.client.get(self._url() + "?page=2&fragment=1")
        self.assertTemplateUsed(fragment, "app/components/game_group_cards.html")
        self.assertContains(fragment, "Game 61")
        self.assertNotIn("hx-get", fragment.content.decode())

    @patch("app.providers.igdb.game_group_profile")
    def test_catalogue_hero_uses_shared_island_and_toolbar(self, mock_profile):
        mock_profile.return_value = _profile([
            _game(122, "Grand Theft Auto IV", "2008-04-29"),
        ])

        response = self.client.get(self._url())

        self.assertContains(response, "data-people-hero-root")
        self.assertContains(response, "data-game-group-card")
        props = response.context["game_group_filter_bar"]
        self.assertEqual(props["filters"]["sort"], "release")
        self.assertEqual(props["filters"]["direction"], "asc")
        self.assertEqual(props["options"]["statuses"], False)
        self.assertEqual(props["options"]["sections"][0]["key"], "library")

    @patch("app.providers.igdb.game_group_profile")
    def test_unconfigured_provider_still_shows_library_games(self, mock_profile):
        from app.providers.services import ProviderNotConfiguredError

        mock_profile.side_effect = ProviderNotConfiguredError("igdb", "not configured")
        Item.objects.create(
            media_id="122",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Grand Theft Auto IV",
            provider_franchise_id="1021",
            provider_franchise_name="Grand Theft Auto",
        )

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Grand Theft Auto IV")
        self.assertFalse(response.context["catalogue_available"])

    @patch("app.providers.igdb.game_group_profile")
    def test_collection_page_uses_the_series_url(self, mock_profile):
        mock_profile.return_value = _profile(
            [_game(122, "Grand Theft Auto IV", "2008-04-29")], name="Grand Theft Auto Series"
        )
        mock_profile.return_value["kind"] = "collection"

        response = self.client.get(self._url(kind="collection"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Series")
        mock_profile.assert_called_with("collection", "1021")
