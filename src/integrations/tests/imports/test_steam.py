from pathlib import Path
from unittest.mock import patch

from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from requests import Response
from requests.exceptions import HTTPError

from app.models import (
    Game,
    MediaTypes,
    Sources,
    Status,
)
from integrations.imports import (
    helpers,
    steam,
)

mock_path = Path(__file__).resolve().parent.parent / "mock_data"
app_mock_path = (
    Path(__file__).resolve().parent.parent.parent.parent / "app" / "tests" / "mock_data"
)


def _match(media_id, title=None):
    return {
        "media_id": str(media_id),
        "title": title or f"Game {media_id}",
        "image": "http://example.com/cover.jpg",
    }


def _library(*entries):
    """Build a GetOwnedGames response from (appid, minutes) pairs."""
    return {
        "response": {
            "games": [
                {"appid": appid, "name": f"App {appid}", "playtime_forever": minutes}
                for appid, minutes in entries
            ],
        },
    }


def _lookup(batch, _source):
    """Match every App ID to the IGDB game with the same number."""
    return {app_id: [_match(app_id)] for app_id in batch}


class ImportSteam(TestCase):
    """Test importing media from Steam."""

    def setUp(self):
        """Create user for the tests."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

    @patch("integrations.imports.steam.services.api_request")
    @patch("integrations.imports.steam.external_games")
    def test_import_steam_games(
        self,
        mock_external_games,
        mock_api_request,
    ):
        """Test importing games from Steam."""
        mock_api_request.return_value = {
            "response": {
                "games": [
                    {
                        "appid": 730,
                        "name": "Counter-Strike 2",
                        "playtime_forever": 1250,
                        "playtime_2weeks": 120,  # Recent activity
                        "rtime_last_played": 1704067200,  # Recent timestamp
                    },
                    {
                        "appid": 570,
                        "name": "Dota 2",
                        "playtime_forever": 0,  # Never played
                        "playtime_2weeks": 0,  # No recent activity
                    },
                    {
                        "appid": 440,
                        "name": "Team Fortress 2",
                        "playtime_forever": 500,
                        "playtime_2weeks": 0,  # No recent activity
                        "rtime_last_played": 1672531200,  # Old timestamp (over 14 days)
                    },
                ],
            },
        }

        mock_external_games.return_value = {
            "730": [_match(1, "Counter-Strike 2")],
            "570": [_match(2, "Dota 2")],
            "440": [_match(3, "Team Fortress 2")],
        }

        imported_counts, _ = steam.importer(
            "76561198000000000",
            self.user,
            "new",
        )

        self.assertEqual(imported_counts[MediaTypes.GAME.value], 3)

        games = Game.objects.filter(user=self.user)
        self.assertEqual(games.count(), 3)

        cs2_game = games.get(item__title="Counter-Strike 2")
        self.assertEqual(cs2_game.status, Status.IN_PROGRESS.value)
        self.assertEqual(cs2_game.progress, 1250)

        dota_game = games.get(item__title="Dota 2")
        self.assertEqual(dota_game.status, Status.PLANNING.value)
        self.assertEqual(dota_game.progress, 0)

        tf2_game = games.get(item__title="Team Fortress 2")
        self.assertEqual(tf2_game.status, Status.PAUSED.value)
        self.assertEqual(tf2_game.progress, 500)

    @patch("integrations.imports.steam.services.api_request")
    def test_import_steam_private_profile(self, mock_api_request):
        """Test handling of private Steam profile."""
        response = Response()
        response.status_code = 403
        mock_api_request.side_effect = HTTPError(response=response)

        with self.assertRaises(helpers.MediaImportError) as context:
            steam.importer("76561198000000000", self.user, "new")

        self.assertIn("private or invalid", str(context.exception))

    @patch("integrations.imports.steam.services.api_request")
    @patch("integrations.imports.steam.external_games")
    def test_import_steam_game_not_found_in_igdb(
        self,
        mock_external_games,
        mock_api_request,
    ):
        """Test handling of games not found in IGDB."""
        mock_api_request.return_value = {
            "response": {
                "games": [
                    {
                        "appid": 999,
                        "name": "Unknown Game",
                        "playtime_forever": 100,
                        "playtime_2weeks": 0,
                    },
                ],
            },
        }

        mock_external_games.return_value = {}

        imported_counts, warnings = steam.importer(
            "76561198000000000",
            self.user,
            "new",
        )

        self.assertEqual(imported_counts.get(MediaTypes.GAME.value, 0), 0)

        self.assertIn("Unknown Game (999)", warnings)
        self.assertIn(f"Couldn't find a match in {Sources.IGDB.label}", warnings)

        self.assertEqual(Game.objects.filter(user=self.user).count(), 0)

    def test_determine_game_status_logic(self):
        """Test the status determination logic."""
        importer_instance = steam.SteamImporter("76561198000000000", self.user, "new")

        status = importer_instance._determine_game_status(0, 0)
        self.assertEqual(status, Status.PLANNING.value)

        status = importer_instance._determine_game_status(100, 50)
        self.assertEqual(status, Status.IN_PROGRESS.value)

        status = importer_instance._determine_game_status(100, 0)
        self.assertEqual(status, Status.PAUSED.value)

        status = importer_instance._determine_game_status(100, 0)
        self.assertEqual(status, Status.PAUSED.value)

    @patch("integrations.imports.steam.services.api_request")
    def test_import_steam_no_api_key(self, _mock_api_request):
        """Test handling when Steam API key is not configured."""
        # A key another test stored would still be cached.
        cache.clear()
        with patch.object(settings, "STEAM_API_KEY", ""):
            with self.assertRaises(helpers.MediaImportError) as context:
                steam.importer("76561198000000000", self.user, "new")

            self.assertIn("Steam API key not configured", str(context.exception))

    @patch("integrations.imports.steam.services.api_request")
    @patch("integrations.imports.steam.external_games")
    def test_overwrite_reports_the_games_it_updates(
        self,
        mock_external_games,
        mock_api_request,
    ):
        """bulk_update sends no signal, so the import must name the rows it changed."""
        mock_external_games.return_value = {"730": [_match(1, "Counter-Strike 2")]}
        for playtime in (100, 250):
            mock_api_request.return_value = {
                "response": {
                    "games": [
                        {
                            "appid": 730,
                            "name": "Counter-Strike 2",
                            "playtime_forever": playtime,
                            "playtime_2weeks": 0,
                        },
                    ],
                },
            }
            with helpers.record_bulk_rows() as recorded:
                steam.importer("76561198000000000", self.user, "overwrite")

        game = Game.objects.get(user=self.user)
        self.assertEqual(game.progress, 250)
        self.assertEqual([row.pk for row in recorded], [game.pk])

    @patch("integrations.imports.steam.external_games", side_effect=_lookup)
    @patch("integrations.imports.steam.services.api_request")
    def test_large_library_is_matched_in_batches(
        self,
        mock_api_request,
        mock_external_games,
    ):
        """#2216: a 3,095-game library took thousands of requests and timed out."""
        mock_api_request.return_value = _library(
            *((appid, 0) for appid in range(1, 3096)),
        )

        counts, warnings = steam.importer("1", self.user, "new")

        self.assertEqual(counts["created"], 3095)
        self.assertEqual(warnings, "")
        self.assertEqual(mock_external_games.call_count, 31)
        self.assertEqual(Game.objects.filter(user=self.user).count(), 3095)

        counts, _ = steam.importer("1", self.user, "new")

        self.assertEqual(counts["created"], 0)
        self.assertEqual(Game.objects.filter(user=self.user).count(), 3095)

    @patch("integrations.imports.steam.external_games", side_effect=_lookup)
    @patch("integrations.imports.steam.services.api_request")
    def test_cut_off_run_keeps_saved_games_and_the_next_one_finishes(
        self,
        mock_api_request,
        _mock_external_games,
    ):
        """Batches already saved survive a time limit, and a rerun adds the rest."""
        mock_api_request.return_value = _library(
            *((appid, 10) for appid in range(1, 251)),
        )
        save_batch = steam.SteamImporter._save_batch
        calls = []

        def stop_on_second_batch(importer, games):
            calls.append(games)
            if len(calls) == 2:
                raise SoftTimeLimitExceeded
            return save_batch(importer, games)

        with patch.object(
            steam.SteamImporter,
            "_save_batch",
            stop_on_second_batch,
        ):
            counts, warnings = steam.importer("1", self.user, "new")

        self.assertEqual(counts["created"], 100)
        self.assertIn("stopped partway through", warnings)
        self.assertEqual(Game.objects.filter(user=self.user).count(), 100)

        counts, warnings = steam.importer("1", self.user, "new")

        self.assertEqual(counts["created"], 150)
        self.assertEqual(warnings, "")
        self.assertEqual(Game.objects.filter(user=self.user).count(), 250)

    @patch("integrations.imports.steam.cache_utils.clear_library_view_caches")
    @patch("integrations.imports.steam.helpers.publish_everything")
    @patch("integrations.imports.steam.external_games", side_effect=_lookup)
    @patch("integrations.imports.steam.services.api_request")
    def test_failed_run_still_announces_the_games_it_saved(
        self,
        mock_api_request,
        _mock_external_games,
        mock_publish,
        mock_clear,
    ):
        """A failure after a saved batch must not leave stale library pages."""
        mock_api_request.return_value = _library(
            *((appid, 10) for appid in range(1, 151)),
        )
        save_batch = steam.SteamImporter._save_batch
        calls = []

        def fail_on_second_batch(importer, games):
            calls.append(games)
            if len(calls) == 2:
                msg = "disk full"
                raise RuntimeError(msg)
            return save_batch(importer, games)

        with (
            patch.object(steam.SteamImporter, "_save_batch", fail_on_second_batch),
            self.assertRaises(RuntimeError),
        ):
            steam.importer("1", self.user, "new")

        mock_publish.assert_called_once_with(self.user.id)
        mock_clear.assert_any_call(self.user.id)

    @patch("integrations.imports.steam.external_games")
    @patch("integrations.imports.steam.services.api_request")
    def test_app_ids_sharing_a_game_make_one_entry(
        self,
        mock_api_request,
        mock_external_games,
    ):
        """Two App IDs for one IGDB game add up instead of duplicating it."""
        mock_external_games.return_value = {"10": [_match(1)], "11": [_match(1)]}
        mock_api_request.return_value = _library((10, 60), (11, 30))

        for mode in ("new", "overwrite"):
            steam.importer("1", self.user, mode)

            self.assertEqual(Game.objects.get(user=self.user).progress, 90)

    @patch("integrations.imports.steam.external_games")
    @patch("integrations.imports.steam.services.api_request")
    def test_overwrite_does_not_double_count_older_duplicates(
        self,
        mock_api_request,
        mock_external_games,
    ):
        """Earlier imports could leave two entries; their total must stay right."""
        mock_external_games.return_value = {"10": [_match(1)], "11": [_match(1)]}
        mock_api_request.return_value = _library((10, 60))
        steam.importer("1", self.user, "new")
        first = Game.objects.get(user=self.user)
        Game.objects.filter(pk=first.pk).update(entry_source="steam")
        Game.objects.create(
            user=self.user,
            item=first.item,
            progress=30,
            status=Status.PAUSED.value,
            entry_source="steam",
        )

        mock_api_request.return_value = _library((10, 60), (11, 30))
        steam.importer("1", self.user, "overwrite")

        self.assertEqual(
            sum(Game.objects.filter(user=self.user).values_list("progress", flat=True)),
            90,
        )

    @patch("integrations.imports.steam.external_games")
    @patch("integrations.imports.steam.services.api_request")
    def test_app_id_with_two_games_keeps_the_tracked_one(
        self,
        mock_api_request,
        mock_external_games,
    ):
        """A conflicting IGDB mapping never adds a second copy of a game."""
        mock_api_request.return_value = _library((10, 60))
        mock_external_games.return_value = {"10": [_match(9)]}
        steam.importer("1", self.user, "new")

        mock_external_games.return_value = {"10": [_match(2), _match(9)]}
        steam.importer("1", self.user, "new")

        self.assertEqual(Game.objects.get(user=self.user).item.media_id, "9")
