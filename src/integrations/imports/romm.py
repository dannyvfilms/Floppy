"""RomM importer: played games and the play sessions RomM recorded.

Read-only. A RomM client API token needs the ``me.read``, ``roms.read``,
``roms.user.read`` and ``devices.read`` scopes; without the last one RomM
refuses to list sessions across a user's devices.

RomM records each play session with a start, an end and a duration, so each
one becomes its own dated game entry. :class:`RommPlaySession` remembers the
sessions already imported, so a sync only adds new ones and a play deleted in
Floppy is not brought back. A game RomM says was played but has no session for
(played before RomM recorded them) is tracked once, with no time.
"""

import logging
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

import app
from app.image_cache import is_public_image_url
from app.models import MediaTypes, Sources, Status
from app.providers import services
from app.services.synced_status import keep_held_status
from integrations import import_progress
from integrations.imports.helpers import (
    SELF_HOSTED_CHECK_TIMEOUT,
    SELF_HOSTED_SYNC_TIMEOUT,
    ConnectionAuthError,
    MediaImportError,
    bulk_create_media,
    get_deleted_media,
    retry_on_lock,
)
from integrations.imports.reading_server import ReadingServerImporter, request_json
from integrations.models import RommAccount, RommGameLink, RommPlaySession

logger = logging.getLogger(__name__)

ENTRY_SOURCE = "romm"
# RomM 5.4 allows larger pages; newer servers cap them at 1000.
PAGE_SIZE = 1000
RECENTLY_PLAYED_DAYS = 14
# One game RomM cannot answer for is skipped; this many in a row and the
# server is taken to be down, so the run stops instead of timing out on each.
DETAIL_FAILURE_LIMIT = 3


class RommClient:
    """Thin client for the RomM REST API."""

    def __init__(self, base_url: str, api_key: str):
        """Store the server URL and client API token."""
        self.base_url = base_url.rstrip("/").removesuffix("/api")
        self.api_key = api_key

    def _get(self, path: str, *, timeout=SELF_HOSTED_SYNC_TIMEOUT, **params):
        return request_json(
            "RomM",
            "get",
            f"{self.base_url}/api{path}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            params=params or None,
            timeout=timeout,
        )

    def healthcheck(self):
        """Verify the address is a RomM server and the token can read."""
        timeout = SELF_HOSTED_CHECK_TIMEOUT
        heartbeat = self._get("/heartbeat", timeout=timeout)
        if not isinstance(heartbeat, dict) or "SYSTEM" not in heartbeat:
            msg = gettext_noop("That address does not answer as a RomM server")
            raise MediaImportError(msg)
        self._get("/roms", limit=1, timeout=timeout)
        self._get("/play-sessions", limit=1, timeout=timeout)

    def played_roms(self):
        """Yield every ROM the token's user has played."""
        offset = 0
        while True:
            payload = self._get(
                "/roms",
                last_played="true",
                limit=PAGE_SIZE,
                offset=offset,
                with_char_index="false",
                with_rom_id_index="false",
            )
            if not isinstance(payload, dict):
                msg = "RomM returned an unreadable response for /api/roms"
                raise MediaImportError(msg)
            roms = payload.get("items") or []
            # A server that ignores the filter lists the whole library.
            yield from (rom for rom in roms if _last_played(rom))
            offset += len(roms)
            if len(roms) < PAGE_SIZE:
                return

    def play_sessions(self):
        """Yield every play session the token's user has recorded."""
        offset = 0
        while True:
            sessions = self._get("/play-sessions", limit=PAGE_SIZE, offset=offset)
            if not isinstance(sessions, list):
                msg = "RomM returned an unreadable response for /api/play-sessions"
                raise MediaImportError(msg)
            yield from sessions
            offset += len(sessions)
            if len(sessions) < PAGE_SIZE:
                return

    def rom(self, rom_id):
        """Return one ROM's detail."""
        path = f"/roms/{int(rom_id)}"
        rom = self._get(path)
        if not isinstance(rom, dict):
            msg = f"RomM returned an unreadable response for /api{path}"
            raise MediaImportError(msg)
        return rom


def importer(identifier, user, mode):
    """Import RomM games and play sessions for a user."""
    return RommImporter(user).import_data()


def _time(value):
    """Return an aware datetime from a RomM timestamp (UTC when unmarked)."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _last_played(rom):
    """Return when the user last played ``rom``, or None."""
    return _time((rom.get("rom_user") or {}).get("last_played"))


def _recent_status(played_at):
    """Return In progress for play in the last two weeks, Paused after that."""
    cutoff = timezone.now() - timedelta(days=RECENTLY_PLAYED_DAYS)
    if played_at >= cutoff:
        return Status.IN_PROGRESS.value
    return Status.PAUSED.value


class RommImporter(ReadingServerImporter):
    """Import games and play sessions from RomM."""

    service = "RomM"
    account_attr = "romm_account"
    account_model = RommAccount
    link_model = RommGameLink
    link_field = "romm_rom_key"
    client_class = RommClient

    def _build_library_index(self):
        """Games match by IGDB id, not the book index the readers share."""
        return []

    def sync(self, cutoff, counts, links):
        """Import every session not imported yet.

        The whole history is read each run rather than from ``cutoff``: a
        handheld that was offline uploads sessions that started long ago.
        """
        played = {rom["id"]: rom for rom in self.client.played_roms()}
        imported = set(
            RommPlaySession.objects.filter(user=self.user).values_list(
                "rom_id",
                "started_at",
            ),
        )
        sessions = {}
        with_sessions = set()
        for session in self.client.play_sessions():
            rom_id = session.get("rom_id")
            started = _time(session.get("start_time"))
            minutes = round((session.get("duration_ms") or 0) / 60000)
            if not rom_id or not started:
                continue
            with_sessions.add(rom_id)
            if (rom_id, started) in imported:
                counts["skipped"] += 1
                continue
            # Under half a minute is a launch, not a play.
            if not minutes:
                continue
            ended = _time(session.get("end_time")) or started + timedelta(
                minutes=minutes,
            )
            sessions.setdefault(rom_id, {})[started] = (ended, minutes)

        # Played with no session to show for it, and not seen before.
        untimed = {
            rom_id
            for rom_id in played.keys() - with_sessions
            if not getattr(links.get(self._key(rom_id)), "imported", False)
        }
        deleted = get_deleted_media(self.user)[MediaTypes.GAME.value]
        self._detail_failures = 0
        self._rows = []
        self._imported = []
        self._done = []
        wanted = sorted(sessions.keys() | untimed)
        for index, rom_id in enumerate(wanted, 1):
            import_progress.report(index, len(wanted), "RomM")
            item = self._item(rom_id, played.get(rom_id), links)
            if item is None:
                counts["skipped"] += 1
                continue
            # Remember a deleted game's sessions too, so re-adding the game
            # later does not pull its removed history back in.
            removed = item.media_id in deleted[item.source]
            self._done.append(self._key(rom_id))
            if rom_id in untimed:
                if not removed:
                    self._add_untimed(item, _last_played(played[rom_id]))
                continue
            self._add_sessions(rom_id, item, sessions[rom_id], removed=removed)

        counts["created"] = len(self._rows)
        if self._rows:
            counts[MediaTypes.GAME.value] = len(self._rows)
        retry_on_lock(self._save)

    def _save(self):
        """Write the entries and remember what they came from, all or nothing."""
        with transaction.atomic():
            bulk_create_media(
                {MediaTypes.GAME.value: list(self._rows)},
                self.user,
            )
            RommPlaySession.objects.bulk_create(self._imported)
            RommGameLink.objects.filter(
                user=self.user,
                romm_rom_key__in=self._done,
            ).update(imported=True)

    def _row(self, item, **fields):
        return app.models.Game(
            item=item,
            user=self.user,
            entry_source=ENTRY_SOURCE,
            **fields,
        )

    def _add_untimed(self, item, last_played):
        """Track a played game RomM has no time for, unless already tracked."""
        tracked = app.models.Game.objects.filter(user=self.user, item=item)
        if tracked.exists() or any(row.item == item for row in self._rows):
            return
        self._rows.append(
            self._row(
                item,
                progress=0,
                status=_recent_status(last_played),
                end_date=last_played,
            ),
        )

    def _add_sessions(self, rom_id, item, sessions, *, removed):
        """Queue one entry per session, oldest first."""
        existing = (
            app.models.Game.objects.filter(user=self.user, item=item)
            .order_by("-created_at")
            .first()
        )
        for started, (ended, minutes) in sorted(sessions.items()):
            self._imported.append(
                RommPlaySession(user=self.user, rom_id=rom_id, started_at=started),
            )
            if removed:
                continue
            reported = _recent_status(ended)
            # Older play does not undo a status the user set afterwards.
            status = keep_held_status(existing, {"status": reported}, ended)
            self._rows.append(
                self._row(
                    item,
                    progress=minutes,
                    status=status["status"],
                    start_date=started,
                    end_date=ended,
                ),
            )

    def _key(self, rom_id):
        # RomM ids are small numbers, so keep servers apart.
        return f"{self.client.base_url.lower()}::{rom_id}"

    def _item(self, rom_id, rom, links):
        """Return the Floppy item for a ROM, remembering the match."""
        key = self._key(rom_id)
        if key in links:
            return links[key].item
        if rom is None:
            rom = self._detail(rom_id)
            if rom is None:
                return None
        item = retry_on_lock(lambda: self._resolve_item_for(rom))
        if item is None:
            title = rom.get("name") or rom.get("fs_name") or rom_id
            self.warnings.append(f"Could not match RomM game {title}")
            return None
        links[key] = retry_on_lock(
            lambda: RommGameLink.objects.update_or_create(
                user=self.user,
                romm_rom_key=key,
                defaults={"item": item},
            ),
        )[0]
        return item

    def _detail(self, rom_id):
        """Return a ROM's detail, or None when RomM could not give it.

        A ROM deleted from RomM keeps its sessions, so one failure skips that
        game; a rejected token or several in a row fail the run.
        """
        try:
            rom = self.client.rom(rom_id)
        except ConnectionAuthError:
            raise
        except MediaImportError as error:
            self._detail_failures += 1
            if self._detail_failures >= DETAIL_FAILURE_LIMIT:
                raise
            logger.warning("RomM game %s could not be read: %s", rom_id, error)
            self.warnings.append(f"Could not read game {rom_id} from RomM")
            return None
        self._detail_failures = 0
        return rom

    def _resolve_item_for(self, rom):
        """Match by RomM's IGDB id, then an IGDB title search, then by hand."""
        igdb_id = rom.get("igdb_id")
        title = rom.get("name") or rom.get("fs_name_no_ext") or f"RomM game {rom['id']}"
        cover = rom.get("url_cover")
        # Covers RomM serves itself need its token, so only public links are kept.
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
                self.warnings.append(
                    gettext_noop(
                        "IGDB is not set up in Floppy, so RomM games without an "
                        "IGDB match were skipped"
                    ),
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
