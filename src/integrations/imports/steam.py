import logging
import time
from collections import defaultdict

import requests
from billiard.exceptions import SoftTimeLimitExceeded
from django.db import transaction

import app
from app import cache_utils
from app.models import MediaTypes, Sources, Status
from app.providers import credentials, services
from app.providers.igdb import ExternalGameSource, describe_credentials, external_games
from integrations import import_progress
from integrations.imports import helpers
from integrations.imports.helpers import MediaImportError, MediaImportUnexpectedError

logger = logging.getLogger(__name__)

STEAM_API_BASE_URL = "https://api.steampowered.com"
IMPORT_NOTE = "Imported from Steam"
# App IDs per IGDB request, and games per database commit.
BATCH_SIZE = 100


def importer(steam_id, user, mode):
    """Import the user's games from Steam."""
    steam_importer = SteamImporter(steam_id, user, mode)
    return steam_importer.import_data()


class SteamImporter:
    """Class to handle importing user game data from Steam."""

    def __init__(self, steam_id, user, mode):
        """Initialize the importer with user details and mode.

        Args:
            steam_id (str): Steam user ID (64-bit SteamID) to import from
            user: Django user object to import data for
            mode (str): Import mode ("new" or "overwrite")
        """
        self.steam_id = steam_id
        self.user = user
        self.mode = mode
        self.warnings = []
        self.api_key = credentials.get("steam", "api_key", user=user)

        if not self.api_key:
            msg = "Steam API key not configured in environment variables"
            raise MediaImportError(msg)

        logger.info(
            "Initialized Steam importer for Steam ID %s with mode %s "
            "(steam_key_from=%s; igdb %s)",
            steam_id,
            mode,
            credentials.source_of("steam", "api_key", user),
            describe_credentials(user),
        )

    def import_data(self):
        """Import user's Steam game library."""
        owned_games = self._get_owned_games()

        if not owned_games:
            logger.info("No games found for Steam user %s", self.steam_id)
            return {}, ""

        self.created = 0
        self.updated = 0
        try:
            self._save_games(self._match_games(owned_games))
        except SoftTimeLimitExceeded:
            logger.warning(
                "Steam import for %s hit the time limit with %s games saved",
                self.user.username,
                self.created + self.updated,
            )
            self.warnings.append(
                "Import stopped partway through because it was taking too "
                "long. Run the import again to pick up the remaining games.",
            )

        # Updates are reported too: a sync that only raised hours otherwise
        # reads as "No media was imported" and skips the cache refresh that
        # makes the new hours show up in History and Statistics.
        imported_counts = {
            MediaTypes.GAME.value: self.created,
            "created": self.created,
            "updated": self.updated,
        }

        logger.info(
            "Steam import completed for user %s: %s",
            self.user.username,
            imported_counts,
        )

        return imported_counts, "\n".join(self.warnings) if self.warnings else ""

    def _get_owned_games(self):
        """Fetch owned games from Steam API with retry logic for rate limiting."""
        url = f"{STEAM_API_BASE_URL}/IPlayerService/GetOwnedGames/v0001/"
        params = {
            "key": self.api_key,
            "steamid": self.steam_id,
            "include_appinfo": 1,
            "include_played_free_games": 1,
            "format": "json",
        }

        max_retries = 3
        base_delay = 15

        for attempt in range(max_retries):
            try:
                response = services.api_request("STEAM", "GET", url, params=params)

                if "response" not in response:
                    msg = "Invalid response from Steam API"
                    raise MediaImportError(msg)

                if "games" not in response["response"]:
                    # User might have private profile or no games
                    logger.warning(
                        "No games found in Steam response for user %s",
                        self.steam_id,
                    )
                    return []

                games = response["response"]["games"]
                logger.info(
                    "Found %d games for Steam user %s",
                    len(games),
                    self.steam_id,
                )
                return games  # noqa: TRY300

            except requests.HTTPError as e:
                if e.response.status_code == requests.codes.too_many_requests:
                    if attempt < max_retries - 1:
                        delay = base_delay * (2**attempt)
                        logger.warning(
                            "Steam API rate limited (429). "
                            "Retrying in %d seconds (attempt %d/%d)",
                            delay,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(delay)
                        continue
                    msg = "Steam API rate limit exceeded. Please try again later."
                    raise MediaImportError(msg) from e
                if e.response.status_code == requests.codes.forbidden:
                    msg = "Steam profile is private or invalid"
                    raise MediaImportError(msg) from e
                if e.response.status_code == requests.codes.bad_request:
                    msg = "Bad request to Steam API. Please check the Steam ID."
                    raise MediaImportError(msg) from e
                if e.response.status_code == requests.codes.unauthorized:
                    msg = "Invalid Steam API key"
                    raise MediaImportError(msg) from e
                msg = f"Steam API error: {e.response.status_code}"
                raise MediaImportError(msg) from e

        msg = "Steam API request failed after all retries"
        raise MediaImportUnexpectedError(msg)

    def _match_games(self, owned_games):
        """Match the library to IGDB, one entry per IGDB game."""
        app_ids = [str(game_data["appid"]) for game_data in owned_games]
        total = len(app_ids)
        matches = {}
        for start in range(0, total, BATCH_SIZE):
            batch = app_ids[start : start + BATCH_SIZE]
            matches.update(external_games(batch, ExternalGameSource.STEAM))
            import_progress.report(start + len(batch), total, "Matching Steam games")

        tracked = set(
            self._user_games().values_list("item__media_id", flat=True),
        )
        games = {}
        for app_id, game_data in zip(app_ids, owned_games, strict=True):
            candidates = matches.get(app_id)
            if not candidates:
                name = game_data.get("name", f"Unknown Game {app_id}")
                self.warnings.append(
                    f"{name} ({app_id}): Couldn't find a match in {Sources.IGDB.label}",
                )
                continue

            # IGDB can list one App ID under several games: keep the one the
            # user already tracks, otherwise the oldest record.
            match = min(
                candidates,
                key=lambda c: (c["media_id"] not in tracked, int(c["media_id"])),
            )
            game = games.setdefault(
                match["media_id"],
                {**match, "playtime_forever": 0, "playtime_2weeks": 0},
            )
            # Several App IDs can be one IGDB game; its hours are their sum.
            game["playtime_forever"] += game_data.get("playtime_forever", 0)
            game["playtime_2weeks"] += game_data.get("playtime_2weeks", 0)

        return list(games.values())

    def _user_games(self):
        """Return the user's IGDB game entries."""
        return app.models.Game.objects.filter(
            user=self.user,
            item__source=Sources.IGDB.value,
        )

    def _save_games(self, games):
        """Commit the matched games in batches, so a cut-off run keeps them."""
        total = len(games)
        try:
            for start in range(0, total, BATCH_SIZE):
                batch = games[start : start + BATCH_SIZE]
                created, updated = helpers.retry_on_lock(
                    lambda batch=batch: self._save_batch(batch),
                )
                self.created += created
                self.updated += updated
                import_progress.report(start + len(batch), total, "Saving Steam games")
        except SoftTimeLimitExceeded:
            raise
        except Exception:
            # The import task refreshes pages only for a run that returns, so
            # announce the batches already committed before failing.
            if self.created or self.updated:
                helpers.publish_everything(self.user.id)
                cache_utils.clear_library_view_caches(self.user.id)
            raise

    @transaction.atomic
    def _save_batch(self, games):
        """Create or update one batch of games."""
        # Read here, not at the start of the run, so edits made meanwhile hold.
        entries = defaultdict(list)
        for entry in (
            self._user_games()
            .filter(item__media_id__in=[game["media_id"] for game in games])
            .select_related("item")
        ):
            entries[entry.item.media_id].append(entry)

        bulk_media = defaultdict(list)
        to_update = []
        to_update_meta = []
        for game in games:
            playtime_forever = game["playtime_forever"]
            status = self._determine_game_status(
                playtime_forever,
                game["playtime_2weeks"],
            )
            if existing_entries := entries.get(game["media_id"]):
                existing = existing_entries[-1]
                # In "new" mode, existing games keep their hours and status.
                if self.mode == "overwrite":
                    # Hours held by other Steam-imported entries of this game
                    # are part of the total, so don't count them twice.
                    held_elsewhere = sum(
                        entry.progress
                        for entry in existing_entries[:-1]
                        if entry.entry_source == "steam"
                    )
                    existing.progress = max(playtime_forever - held_elsewhere, 0)
                    # Conscious choice: User manually set status to Completed/Dropped, we should not change it
                    if existing.status not in {
                        Status.COMPLETED.value,
                        Status.DROPPED.value,
                    }:
                        existing.status = status
                    to_update.append(existing)

                item = existing.item
                item.title = game["title"]
                item.image = game["image"]
                to_update_meta.append(item)
                continue

            item, _ = app.models.Item.objects.get_or_create(
                media_id=game["media_id"],
                source=Sources.IGDB.value,
                media_type=MediaTypes.GAME.value,
                defaults={"title": game["title"], "image": game["image"]},
            )
            bulk_media[MediaTypes.GAME.value].append(
                app.models.Game(
                    item=item,
                    user=self.user,
                    status=status,
                    score=None,
                    progress=playtime_forever,
                    notes=IMPORT_NOTE,
                    start_date=None,
                    end_date=None,
                ),
            )

        helpers.bulk_create_media(bulk_media, self.user)

        if to_update:
            app.models.Game.objects.bulk_update(
                to_update,
                fields=["progress", "status"],
            )
            # bulk_update sends no save signal; publish these rows' days.
            helpers.note_bulk_rows(to_update)
        if to_update_meta:
            app.models.Item.objects.bulk_update(
                to_update_meta,
                fields=["title", "image"],
            )

        return len(bulk_media[MediaTypes.GAME.value]), len(to_update)

    def _determine_game_status(self, playtime_forever, playtime_2weeks):
        """Determine game status based on Steam playtime data.

        Args:
            playtime_forever (int): Total playtime in minutes
            playtime_2weeks (int): Playtime in last 2 weeks in minutes

        Returns:
            str: Status value from Status choices
        """
        # Games with no playtime are considered "Planning"
        if playtime_forever == 0:
            return Status.PLANNING.value

        # Games played in the last 2 weeks are "In Progress"
        if playtime_2weeks > 0:
            return Status.IN_PROGRESS.value

        # Games with total playtime but no recent activity are "On Hold"
        return Status.PAUSED.value
