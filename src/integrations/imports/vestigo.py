"""Vestigo importer: game status, time played, ratings and dates.

Read-only: nothing is written back to Vestigo, and a read-only Vestigo API
token is enough. The API shapes below are the same in Vestigo 1.0 and 1.1.

Each run lists the library and asks for a game's detail (its IGDB id and
dates) only when the list shows the game changed, so a run with nothing new
costs one request per thousand games. Each link remembers what Vestigo last
reported and a game is written only when that changes, so a sync with nothing
new for a game does not undo an edit or deletion made in Floppy. The first
sync of a connection reads every game, as it does for the other servers.
"""

import json
import logging
import re
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal

from django.conf import settings
from django.utils.translation import gettext_noop

import app
from app.image_cache import is_public_image_url
from app.models import MediaTypes, Sources, Status
from app.providers import services
from app.services.synced_status import keep_held_status
from integrations import import_progress
from integrations.imports.helpers import (
    ConnectionAuthError,
    MediaImportError,
    retry_on_lock,
    save_tracked_entry,
)
from integrations.imports.reading_server import (
    ReadingServerImporter,
    parse_datetime,
    request_json,
)
from integrations.models import VestigoAccount, VestigoGameLink

logger = logging.getLogger(__name__)

ENTRY_SOURCE = "vestigo"
PAGE_SIZE = 1000
# One game Vestigo cannot answer for is skipped; this many in a row and the
# server is taken to be down, so the run stops instead of timing out on each.
DETAIL_FAILURE_LIMIT = 3
# Vestigo status -> Floppy status. "unset" follows play instead (_status).
STATUSES = {
    "playing": Status.IN_PROGRESS.value,
    "paused": Status.PAUSED.value,
    "beaten": Status.COMPLETED.value,
    "completed": Status.COMPLETED.value,
    "dropped": Status.DROPPED.value,
    "backlog": Status.PLANNING.value,
    "wishlist": Status.PLANNING.value,
}
# Vestigo keeps a date known only to its year or month ("2004", "2004-06");
# Floppy stores a day, so only whole days are imported.
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Where a date is not set, Vestigo offers a "clue" and says what it rests on.
# Clues are guesses Vestigo shows and never stores: the first day it tracked
# play (the game may be older than the tracking), a first day estimated from
# older play, the last day played standing in for a finish. Only the day the
# last achievement was unlocked is one Vestigo itself counts as the finish of
# a Completed game, so that is the one clue taken; a date once in Floppy is
# not replaced.
COUNTED_CLUES = {"achievements"}


class VestigoClient:
    """Thin client for the Vestigo REST API."""

    def __init__(self, base_url: str, api_key: str):
        """Store the server URL and API token."""
        self.base_url = base_url.rstrip("/").removesuffix("/api/v1")
        self.api_key = api_key

    def _get(self, path: str, **params):
        return request_json(
            "Vestigo",
            "get",
            f"{self.base_url}/api/v1{path}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            params=params or None,
        )

    def healthcheck(self):
        """Verify the address is a Vestigo server and the token is accepted."""
        health = self._get("/health")
        if not isinstance(health, dict) or health.get("app") != "vestigo":
            msg = gettext_noop("That address does not answer as a Vestigo server")
            raise MediaImportError(msg)
        return self._get("/games", limit=1)

    def games(self):
        """Yield ``(game, total)`` for every game Vestigo lists.

        Hidden games are left out, as Vestigo leaves them out of its own lists.
        """
        offset = 0
        seen = set()
        while True:
            payload = self._get(
                "/games",
                limit=PAGE_SIZE,
                offset=offset,
                sort="added",
            )
            if not isinstance(payload, dict):
                msg = gettext_noop("Vestigo returned an unreadable response for /api/v1/games")
                raise MediaImportError(msg)
            games = payload.get("items") or []
            total = payload.get("total") or 0
            for game in games:
                # A game added while paging moves the rest down one place.
                if game["id"] not in seen:
                    seen.add(game["id"])
                    yield game, total
            offset += PAGE_SIZE
            if not games or offset >= total:
                return

    def game(self, game_id):
        """Return one game's detail."""
        path = f"/games/{int(game_id)}"
        detail = self._get(path)
        if not isinstance(detail, dict):
            msg = f"Vestigo returned an unreadable response for /api/v1{path}"
            raise MediaImportError(msg)
        return detail


def importer(identifier, user, mode):
    """Import Vestigo game data for a user."""
    return VestigoImporter(user).import_data()


def _status(game):
    """Return the Floppy status for a listed game, or None to leave it out.

    A game with no status in Vestigo is In progress while it was played in the
    last two weeks and Paused after that, as Floppy's Steam import decides.
    One never played is left out. ``played`` is Vestigo's own word for it: it
    also covers a console that reports achievements and no time, so the answer
    does not turn on whether Vestigo's estimated hours are switched on.
    """
    status = STATUSES.get(game.get("status"))
    if status:
        return status
    if not (game.get("played") or game.get("minutes")):
        return None
    return (
        Status.IN_PROGRESS.value if game.get("recent_minutes") else Status.PAUSED.value
    )


def _remote_state(game):
    """Return what Vestigo's list says about a game, to spot changes between runs."""
    return json.dumps(
        [
            game.get("status"),
            game.get("minutes"),
            game.get("rating"),
            game.get("notes"),
            game.get("last_played_at"),
            game.get("updated_at"),
            # Decides an unset game's status, and changes as play goes stale.
            bool(game.get("recent_minutes")),
        ],
        separators=(",", ":"),
    )


def _minutes(detail):
    """Return the time played, leaving out what Vestigo only estimates.

    Vestigo's optional "assumed hours" guess a time for consoles that report
    none, and copies the user stopped counting are excluded from its totals.
    """
    return sum(
        entry.get("playtime_min") or 0
        for entry in detail.get("entries") or []
        if not entry.get("excluded") and entry.get("kind") != "assumed"
    )


def _day(dates, kind):
    """Return the day Vestigo has for ``kind``: the one set, else a clue it counts."""
    value = (dates or {}).get(kind) or {}
    day = value.get("on")
    if not day:
        clue = value.get("clue") or {}
        day = clue.get("on") if clue.get("from") in COUNTED_CLUES else None
    return parse_datetime(day) if day and DAY_RE.match(str(day)) else None


def _time(millis):
    """Return an aware datetime from Vestigo's milliseconds, or None."""
    if not millis:
        return None
    return datetime.fromtimestamp(millis / 1000, tz=UTC)


class VestigoImporter(ReadingServerImporter):
    """Import games from Vestigo."""

    service = "Vestigo"
    account_attr = "vestigo_account"
    account_model = VestigoAccount
    link_model = VestigoGameLink
    link_field = "vestigo_game_id"
    client_class = VestigoClient

    def _build_library_index(self):
        """Games match by IGDB id, not the book index the readers share."""
        return []

    def sync(self, cutoff, counts, links):
        """Import every game whose Vestigo data changed since the last run.

        A connection's first run has no ``cutoff`` and reads every game, so
        connecting again brings back games removed in Floppy. Edits made in
        Floppy still stand (_write_game).
        """
        first_run = cutoff is None
        server = self.client.base_url.lower()
        # Vestigo ids are small numbers, so keep servers apart.
        games = [
            (f"{server}::{game['id']}", game, _status(game))
            for game, _total in self.client.games()
        ]
        # Most played first: of two games that are one game here, the one
        # that keeps the entry is written before the other gives way.
        games.sort(
            key=lambda listed: (-(listed[1].get("minutes") or 0), listed[1]["id"])
        )
        # No status and never played: nothing to track yet.
        self._listed = {key: game for key, game, status in games if status}
        # Which listed games each Floppy item is linked to (_more_played).
        self._claims = defaultdict(set)
        self._detail_failures = 0
        for key in self._listed:
            if key in links:
                self._claims[links[key].item_id].add(key)
        for index, (key, game, status) in enumerate(games, 1):
            import_progress.report(index, len(games), "Vestigo")
            if status is None:
                continue
            state = _remote_state(game)
            link = links.get(key)
            if link and link.remote_state == state and not first_run:
                counts["skipped"] += 1
                continue
            self._import_game(game, status, key, state, links, counts)

    def _more_played(self, item, key):
        """Return another listed Vestigo game on ``item`` with more play, or None.

        Vestigo can hold two games that are one game here (two editions it
        keeps apart, or two titles that match the same IGDB game). They share
        one Floppy entry, so the one with the most time played is the one
        synced, the older of the two on a tie. A game Vestigo no longer lists
        has no say.
        """

        def rank(other):
            game = self._listed[other]
            return (game.get("minutes") or 0, -game["id"])

        self._claims[item.id].add(key)
        best = max(self._claims[item.id], key=rank)
        return None if best == key else self._listed[best]

    def _detail(self, game, title):
        """Return a game's detail, or None when Vestigo could not give it.

        One game Vestigo cannot answer for (deleted since the list was read,
        or an error on that game alone) does not stop the others: it is left
        for the next run with a warning. A rejected token, or several failures
        in a row, fail the run as a failed list request does.
        """
        try:
            detail = self.client.game(game["id"])
        except ConnectionAuthError:
            raise
        except MediaImportError as error:
            self._detail_failures += 1
            if self._detail_failures >= DETAIL_FAILURE_LIMIT:
                raise
            logger.warning("Vestigo game %s could not be read: %s", game["id"], error)
            self.warnings.append(f"Could not read {title} from Vestigo")
            return None
        self._detail_failures = 0
        return detail

    def _import_game(self, game, status, key, state, links, counts):
        """Write one game, then remember what was written."""
        title = game.get("title") or f"Vestigo game {game['id']}"
        detail = self._detail(game, title)
        if detail is None:
            counts["skipped"] += 1
            return
        written = []
        link = links.get(key)
        previous = json.loads(link.remote_state) if link and link.remote_state else None

        def write(item):
            written.append(item)
            twin = self._more_played(item, key)
            if twin:
                self.warnings.append(
                    f"{title} was not synced: it is the same game in Floppy as "
                    f"{twin.get('title') or 'another Vestigo game'}, "
                    "which has more time played",
                )
                return None
            return self._write_game(item, game, detail, status, previous)

        self.import_entry(
            links,
            key,
            title,
            counts,
            MediaTypes.GAME,
            lambda: self._resolve_game(game, detail, title),
            write,
        )
        if not written:
            return
        link = links[key]
        link.remote_state = state
        retry_on_lock(lambda: link.save(update_fields=["remote_state"]))

    def _resolve_game(self, game, detail, title):
        """Return the Floppy item a Vestigo game maps to, or None."""
        igdb_id = (detail.get("meta") or {}).get("igdb_id")
        cover = game.get("cover_url")
        # Vestigo serves some covers itself, at a path only it can answer. A
        # cover is kept under the rule for a picture link typed in by hand.
        image = cover if is_public_image_url(cover) else settings.IMG_NONE
        if not igdb_id and self.enable_provider_enrichment:
            try:
                results = services.search(
                    MediaTypes.GAME.value,
                    title,
                    1,
                    source=Sources.IGDB.value,
                ).get("results", [])
            except services.ProviderNotConfiguredError:
                # Nothing to search with. Games Vestigo matched itself still
                # sync; say once why the others wait.
                self.warnings.append(
                    gettext_noop("IGDB is not set up in Floppy, so Vestigo games without an "
                    "IGDB match were skipped"),
                )
                return None
            except services.ProviderAPIError:
                # An outage is not "no such game": try again on the next run.
                return None
            if results:
                igdb_id = results[0]["media_id"]
                title = results[0].get("title") or title
                image = results[0].get("image") or image
        if not igdb_id:
            if not self.account.create_missing:
                return None
            item = self.manual_item(MediaTypes.GAME, title)
            # A manual item made by hand in Floppy never has an empty picture.
            item.image = image
            item.save(update_fields=["image"])
            return item
        return app.models.Item.objects.get_or_create(
            media_id=str(igdb_id),
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            defaults={"title": title, "image": image},
        )[0]

    def _write_game(self, item, game, detail, status, previous=None):
        """Save one game; return True if created, False if updated.

        ``previous`` is what Vestigo said at the last run (``_remote_state``),
        or None. A status set in Vestigo since then applies even over one set
        in Floppy; otherwise a Paused, Dropped or Completed status set in
        Floppy stands until Vestigo shows later play. A rating or notes
        changed in Floppy stand; ones still as Vestigo last sent follow
        Vestigo. Returns None when nothing changed.
        """
        model = app.models.Game
        existing = model.objects.filter(user=self.user, item=item).first()
        if (
            existing
            and game.get("status") not in STATUSES
            and existing.status in {Status.COMPLETED.value, Status.DROPPED.value}
        ):
            # Vestigo has no status for it, so time played after a game was
            # finished or dropped in Floppy does not reopen it.
            status = existing.status
        dates = detail.get("dates")
        completed = status == Status.COMPLETED.value
        planning = status == Status.PLANNING.value
        finished_on = (
            _day(dates, "completed")
            if game.get("status") == "completed"
            else _day(dates, "beaten")
        )
        defaults = {
            "progress": _minutes(detail),
            "status": status,
            "start_date": (existing.start_date if existing else None)
            or (None if planning else _day(dates, "started")),
            "end_date": (
                (existing.end_date if existing else None) or finished_on
                if completed
                else None
            ),
        }
        last_status, _, last_rating, last_notes = (previous or [None] * 4)[:4]
        chosen = previous is not None and game.get("status") != last_status
        if not (chosen and game.get("status") in STATUSES):
            defaults = keep_held_status(
                existing,
                defaults,
                _time(game.get("last_played_at")),
            )
        rating = game.get("rating")
        sent = None if last_rating is None else Decimal(str(round(last_rating, 1)))
        if rating is not None and (existing is None or existing.score in {None, sent}):
            defaults["score"] = round(float(rating), 1)
        notes = (game.get("notes") or "").strip()
        if notes and (
            existing is None
            or not existing.notes
            or existing.notes == (last_notes or "").strip()
        ):
            defaults["notes"] = notes

        if existing and all(
            getattr(existing, field) == value for field, value in defaults.items()
        ):
            return None
        import_run_id = import_progress.get_current_import_run_id()
        if import_run_id:
            defaults["import_run_id"] = import_run_id
        save_tracked_entry(
            model,
            self.user,
            item,
            existing,
            defaults,
            {**defaults, "entry_source": ENTRY_SOURCE},
        )
        return existing is None
