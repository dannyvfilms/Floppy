"""Import Jellyfin Playback Reporting TSV backups."""

from __future__ import annotations

import hashlib
import logging
import re
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from django.db import DatabaseError, models, transaction
from django.db.models.functions import Coalesce, Greatest
from django.utils import timezone

from app import fork_services_episode, fork_services_movie
from app import fork_services_play_dedupe as play_dedupe
from app.models import Anime, Episode, MediaTypes, MoviePlay, Sources, Status
from app.providers import services, tmdb, tvdb
from app.providers.services import cached_provider_reads
from app.services.episode_evidence import (
    imdb_id,
    listed_episode_id,
    lock_episode_series,
    native_id,
)
from integrations import external_references, import_progress
from integrations.imports import media_types
from integrations.imports.helpers import (
    MediaImportError,
    decrypt_or_raise,
    find_item_across_buckets,
    retry_on_lock,
)
from integrations.jellyfin_client import (
    JellyfinAuthError,
    JellyfinClient,
    JellyfinClientError,
)
from integrations.jellyfin_sync import (
    _PROVIDER_FIELD_ORDER,
    _SOURCE_TO_JELLYFIN_PROVIDER,
)
from integrations.models import ImportRun, JellyfinAccount, SourcePlaybackEvent

logger = logging.getLogger(__name__)

PLAYBACK_REPORTING_SOURCE = "jellyfin-playback-reporting"
LIBRARY_BACKFILL_SOURCE = "jellyfin-library-backfill"
MAX_WARNING_SAMPLES = 20
MIN_COLUMNS = 9
RECEIPT_BATCH_SIZE = 500
_JELLYFIN_PROVIDER_TO_SOURCE = {
    provider: source for source, provider in _SOURCE_TO_JELLYFIN_PROVIDER.items()
}


class PlaybackReportingRowError(ValueError):
    """Raised when one exported row cannot be normalized."""


@dataclass(frozen=True, slots=True)
class PlaybackReportingRow:
    """One normalized row from Playback Reporting's nine-column TSV export."""

    date_created: datetime
    user_id: str
    item_id: str
    item_type: str
    item_name: str
    playback_method: str
    client_name: str
    device_name: str
    play_duration: int
    line_number: int

    def source_identity(
        self,
        *,
        rowid: str | int | None = None,
        scope: str = "",
    ) -> str:
        """Return a stable identity for this source event.

        TSV backups do not contain SQLite's ``rowid``. The optional argument
        keeps the identity rule explicit for a future supported API adapter.
        """
        if rowid is not None:
            # A rowid is only unique within one server's database. ``scope``
            # is empty for the first connection, whose stored identities
            # predate it, and names the server for every later one.
            if scope:
                return f"{PLAYBACK_REPORTING_SOURCE}:{scope}:rowid:{rowid}"
            return f"{PLAYBACK_REPORTING_SOURCE}:rowid:{rowid}"

        fields = (
            self.date_created.isoformat(),
            self.user_id,
            self.item_id,
            self.item_type,
            self.item_name,
            self.playback_method,
            self.client_name,
            self.device_name,
            str(self.play_duration),
        )
        digest = hashlib.sha256("\x1f".join(fields).encode("utf-8")).hexdigest()
        return f"{PLAYBACK_REPORTING_SOURCE}:hash:{digest}"


@dataclass(frozen=True, slots=True)
class PlaybackReportingParseResult:
    """Parsed rows plus bounded diagnostics for rejected export lines."""

    rows: list[PlaybackReportingRow]
    warnings: list[str]
    rejected_count: int


def _parse_datetime(value: str) -> datetime:
    """Parse Playback Reporting/.NET timestamps and retain their wall time."""
    value = value.strip()
    if not value or (" " not in value and "T" not in value):
        message = "missing or invalid DateCreated"
        raise PlaybackReportingRowError(message)

    if value.endswith("Z"):
        value = f"{value[:-1]}+00:00"

    # Python accepts microseconds up to six digits. .NET's ``fffffff`` can
    # contain seven; truncating the final digit preserves the representable
    # timestamp without changing the second or first six fractional digits.
    match = re.search(r"\.(\d+)(?P<suffix>(?:[+-]\d\d:\d\d)?)$", value)
    if match:
        fraction = match.group(1)[:6].ljust(6, "0")
        value = f"{value[:match.start() + 1]}{fraction}{match.group('suffix')}"

    parsed = datetime.fromisoformat(value.replace(" ", "T", 1))
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_default_timezone())
    return parsed


def _append_warning(warnings: list[str], message: str) -> None:
    """Keep diagnostics bounded so a bad export cannot flood task output."""
    if len(warnings) < MAX_WARNING_SAMPLES:
        warnings.append(message)


def _validate_row_fields(
    user_id: str,
    item_id: str,
    item_type: str,
    duration_value: str,
) -> int:
    """Validate structural row fields and return a positive duration."""
    play_duration = int(duration_value)
    if play_duration <= 0:
        message = "PlayDuration must be positive"
        raise PlaybackReportingRowError(message)
    if not user_id or not item_id or not item_type:
        message = "UserId, ItemId, and ItemType are required"
        raise PlaybackReportingRowError(message)
    return play_duration


def parse_tsv(payload: bytes | str) -> PlaybackReportingParseResult:
    """Parse a Playback Reporting export, which has no header row.

    The plugin writes nine tab-separated fields. Item names are not escaped,
    so a literal tab in a title is handled by treating the first four and last
    four columns as structural and joining the middle columns back together.
    """
    if isinstance(payload, bytes):
        try:
            text = payload.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            message = "Playback Reporting export is not valid UTF-8."
            raise MediaImportError(message) from error
    else:
        text = payload.lstrip("\ufeff")

    rows: list[PlaybackReportingRow] = []
    warnings: list[str] = []
    rejected_count = 0

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            continue

        parts = line.split("\t")
        if line_number == 1 and parts[0].strip().casefold() == "datecreated":
            _append_warning(warnings, "Line 1: skipped a Playback Reporting header row.")
            continue
        if len(parts) < MIN_COLUMNS:
            rejected_count += 1
            _append_warning(
                warnings,
                f"Line {line_number}: expected at least 9 tab-separated columns.",
            )
            continue

        date_created, user_id, item_id, item_type = (part.strip() for part in parts[:4])
        item_name = "\t".join(parts[4:-4])
        playback_method, client_name, device_name, duration_value = (
            part.strip() for part in parts[-4:]
        )
        try:
            date_value = _parse_datetime(date_created)
            play_duration = _validate_row_fields(
                user_id,
                item_id,
                item_type,
                duration_value,
            )
        except (TypeError, PlaybackReportingRowError, ValueError) as error:
            rejected_count += 1
            _append_warning(warnings, f"Line {line_number}: {error}.")
            continue

        rows.append(
            PlaybackReportingRow(
                date_created=date_value,
                user_id=user_id,
                item_id=item_id,
                item_type=item_type,
                item_name=item_name,
                playback_method=playback_method,
                client_name=client_name,
                device_name=device_name,
                play_duration=play_duration,
                line_number=line_number,
            ),
        )

    if rejected_count > len(warnings):
        warnings.append(
            f"{rejected_count - len(warnings)} additional malformed or invalid row(s) were skipped."
        )
    return PlaybackReportingParseResult(rows, warnings, rejected_count)


def _provider_candidates(item: dict) -> list[tuple[str, str]]:
    """Return supported provider IDs in the same deterministic order as push."""
    provider_ids = item.get("ProviderIds") or {}
    candidates = []
    for provider in _PROVIDER_FIELD_ORDER:
        value = provider_ids.get(provider)
        source = _JELLYFIN_PROVIDER_TO_SOURCE.get(provider)
        if value and source:
            candidates.append((source, str(value)))
    return candidates


def _find_tmdb_movie_id(candidates):
    ids = dict(candidates)
    checked_imdb_id = imdb_id(ids.get(Sources.IMDB.value))
    if checked_imdb_id and (match := _tmdb_movie_by_imdb(checked_imdb_id)):
        return match
    if tvdb_id := ids.get(Sources.TVDB.value):
        remote_ids = tvdb.movie_external_ids(tvdb_id)
        if tmdb_id := remote_ids.get(Sources.TMDB.value):
            return tmdb_id
        remote_imdb_id = remote_ids.get(Sources.IMDB.value)
        if remote_imdb_id and remote_imdb_id != checked_imdb_id:
            return _tmdb_movie_by_imdb(remote_imdb_id)
    return None


def _tmdb_movie_by_imdb(external_id):
    response = tmdb.find(external_id, "imdb_id")
    ids = {
        media_id
        for result in (response or {}).get("movie_results") or []
        if isinstance(result, dict) and (media_id := native_id(result.get("id")))
    }
    return next(iter(ids)) if len(ids) == 1 else None


def _row_from_api(entry: dict) -> PlaybackReportingRow | None:
    """Build a row from one Playback Reporting REST API result entry."""
    try:
        date_value = _parse_datetime(str(entry["date_created"]))
        play_duration = _validate_row_fields(
            str(entry["user_id"]),
            str(entry["item_id"]),
            str(entry["item_type"]),
            str(entry["play_duration"]),
        )
    except (KeyError, PlaybackReportingRowError, TypeError, ValueError):
        return None

    return PlaybackReportingRow(
        date_created=date_value,
        user_id=str(entry["user_id"]),
        item_id=str(entry["item_id"]),
        item_type=str(entry["item_type"]),
        item_name=str(entry.get("item_name") or ""),
        playback_method=str(entry.get("playback_method") or ""),
        client_name=str(entry.get("client_name") or ""),
        device_name=str(entry.get("device_name") or ""),
        play_duration=play_duration,
        line_number=int(entry.get("rowid") or 0),
    )


def _row_from_library_item(item: dict) -> PlaybackReportingRow | None:
    """Synthesize a single-play row from a Jellyfin item's current played state.

    Jellyfin's core API only exposes ``UserData.Played``/``LastPlayedDate``,
    not a per-play log, so this can only ever produce one watch event per
    item regardless of how many times it was actually replayed.
    """
    user_data = item.get("UserData") or {}
    raw_timestamp = user_data.get("LastPlayedDate")
    item_id = str(item.get("Id") or "")
    item_type = str(item.get("Type") or "")
    if not raw_timestamp or not item_id or not item_type:
        return None

    try:
        date_value = _parse_datetime(str(raw_timestamp))
    except PlaybackReportingRowError:
        return None

    return PlaybackReportingRow(
        date_created=date_value,
        user_id="",
        item_id=item_id,
        item_type=item_type,
        item_name=str(item.get("Name") or ""),
        playback_method="",
        client_name="",
        device_name="",
        play_duration=1,
        line_number=0,
    )


def _playback_window(row: PlaybackReportingRow, item: dict) -> tuple[datetime, datetime]:
    """Return when a start-stamped play began and roughly when it stopped.

    A stored play is usually stamped at playback-stop (the webhook, a manual
    log), so this play matches it near its end, not its start. The library
    backfill has no session length (``play_duration`` is a placeholder 1), so
    it falls back to the item's runtime.
    """
    seconds = row.play_duration
    if seconds <= 1:
        runtime_ticks = item.get("RunTimeTicks")
        seconds = runtime_ticks // 10_000_000 if isinstance(runtime_ticks, int) else 0
    return row.date_created, row.date_created + timedelta(seconds=seconds)


def _episode_numbers(item: dict) -> tuple[int, int] | None:
    """Return Jellyfin's season/episode numbers when both are usable."""
    try:
        season_number = int(item.get("ParentIndexNumber"))
        episode_number = int(item.get("IndexNumber"))
    except (TypeError, ValueError):
        return None
    if season_number < 0 or episode_number <= 0:
        return None
    return season_number, episode_number


class JellyfinPlaybackReportingImporter:
    """Replay Playback Reporting rows for one connected Jellyfin user."""

    def __init__(self, user, account):
        """Store the Floppy user and connected Jellyfin account."""
        self.user = user
        self.account = account
        self.counts = {MediaTypes.MOVIE.value: 0, MediaTypes.EPISODE.value: 0}
        self.skipped_count = 0
        self.warnings: list[str] = []
        if account and account.user_id != user.pk:
            message = "This Jellyfin connection belongs to a different viewer."
            raise MediaImportError(message)

    def import_data(self, payload: bytes | str) -> tuple[dict[str, int], str]:
        """Import rows and return created counts plus human-readable diagnostics."""
        parse_result = parse_tsv(payload)
        self.warnings.extend(parse_result.warnings)
        self.skipped_count = parse_result.rejected_count

        if not self.account or not self.account.is_connected:
            message = "Connect Jellyfin before importing Playback Reporting data."
            raise MediaImportError(message)
        if not self.account.jellyfin_user_id:
            message = "Jellyfin user identity is missing. Reconnect Jellyfin before importing."
            raise MediaImportError(message)

        api_key = decrypt_or_raise(self.account.api_key)
        client = JellyfinClient(
            self.account.base_url,
            api_key,
            self.account.jellyfin_user_id,
        )
        user_id = str(self.account.jellyfin_user_id)
        library = self._load_items(
            client,
            (row.item_id for row in parse_result.rows if row.user_id == user_id),
        )

        total = len(parse_result.rows)
        for index, row in enumerate(parse_result.rows, start=1):
            import_progress.report(index, total, "Jellyfin Playback Reporting")
            if row.user_id != user_id:
                self._skip(f"Line {row.line_number}: row belongs to another Jellyfin user.")
                continue
            self._observe_without_event_id(row, library)

        self._save_skipped_count()
        if self.skipped_count:
            self.warnings.append(
                f"Playback Reporting skipped {self.skipped_count} row(s); see the details above."
            )
        return self.counts, "\n".join(dict.fromkeys(self.warnings))

    def import_activity_rows(
        self,
        entries: list[dict],
        *,
        minimum_cursor=0,
    ) -> tuple[dict[str, int], str, int | None]:
        """Import rows fetched from the Playback Reporting REST API.

        Unlike ``import_data``, ``entries`` come with a stable ``rowid`` from
        the plugin's own database, so each row gets a rowid-based identity
        instead of the TSV path's content hash. Returns counts, warnings, and
        the highest rowid retained by this call.
        """
        if not self.account or not self.account.is_connected:
            message = "Connect Jellyfin before importing Playback Reporting data."
            raise MediaImportError(message)
        if not self.account.jellyfin_user_id:
            message = "Jellyfin user identity is missing. Reconnect Jellyfin before importing."
            raise MediaImportError(message)

        scope = self._scope()
        ordered = sorted(
            entries,
            key=lambda entry: (
                entry.get("rowid") if type(entry.get("rowid")) is int else 0
            ),
        )
        max_rowid = minimum_cursor
        for start in range(0, max(1, len(ordered)), RECEIPT_BATCH_SIZE):
            batch = ordered[start : start + RECEIPT_BATCH_SIZE]
            max_rowid = retry_on_lock(
                lambda batch=batch, cursor=max_rowid: self._retain_activity(
                    batch, scope, cursor
                )
            )
        pending = SourcePlaybackEvent.objects.filter(**scope, status="pending")
        total = retry_on_lock(pending.count)
        if not total:
            return self.counts, "\n".join(self.warnings), max_rowid
        api_key = decrypt_or_raise(self.account.api_key)
        client = JellyfinClient(
            self.account.base_url,
            api_key,
            self.account.jellyfin_user_id,
        )
        # Read only what the pending events name. Paging a large library can
        # outlast the task's time limit, leaving every event pending for good.
        item_ids = retry_on_lock(
            lambda: set(
                pending.values_list("reference__external_identity", flat=True)
            )
        )
        library = self._load_items(client, item_ids)
        index = last_pk = 0

        def next_batch():
            return list(
                pending.filter(pk__gt=last_pk)
                .select_related("reference")
                .order_by("pk")[:RECEIPT_BATCH_SIZE]
            )

        while batch := retry_on_lock(next_batch):
            for event in batch:
                index += 1
                import_progress.report(index, total, "Jellyfin Playback Activity")
                retry_on_lock(lambda event=event: self._retry_event(event, library))
            last_pk = batch[-1].pk

        self._save_skipped_count()
        if self.skipped_count:
            self.warnings.append(
                f"Playback Reporting skipped {self.skipped_count} row(s); see the details above."
            )
        return self.counts, "\n".join(dict.fromkeys(self.warnings)), max_rowid

    def _retain_activity(self, entries, scope, minimum_cursor):
        maximum = minimum_cursor
        account = self._connected_account()
        with transaction.atomic():
            # This first write also serializes SQLite, which has no row locks.
            if not account.update(
                playback_reporting_last_rowid=models.F("playback_reporting_last_rowid")
            ):
                message = "The Jellyfin connection changed while fetching its activity."
                raise MediaImportError(message)
            for entry in entries:
                rowid = entry.get("rowid")
                if type(rowid) is int and rowid > 0:
                    maximum = max(maximum, rowid)
                else:
                    rowid = None
                row = _row_from_api({**entry, "rowid": rowid})
                if not row:
                    self._skip(f"Row {rowid}: could not parse Playback Activity entry.")
                    continue
                if row.user_id != scope["account_key"] or row.item_type.lower() not in {
                    "movie",
                    "episode",
                }:
                    continue
                self._retain_row(row, rowid, scope)
            account.update(
                playback_reporting_last_rowid=Greatest(
                    Coalesce(
                        "playback_reporting_last_rowid",
                        0,
                        output_field=models.BigIntegerField(),
                    ),
                    models.Value(maximum),
                    output_field=models.BigIntegerField(),
                ),
            )
        return maximum

    def _connected_account(self):
        return JellyfinAccount.objects.filter(
            pk=self.account.pk,
            user=self.user,
            user__is_active=True,
            server_id=self.account.server_id,
            jellyfin_user_id=self.account.jellyfin_user_id,
            base_url=self.account.base_url,
            connection_broken=False,
        ).exclude(api_key="")

    def _scope(self):
        return {
            "user": self.user,
            "provider": "jellyfin",
            "account_key": self.account.jellyfin_user_id,
            "server_key": self.account.server_id
            or hashlib.sha256(self.account.base_url.encode()).hexdigest(),
        }

    def _retain_row(self, row, rowid, scope):
        source_account = external_references.server_account_scope(
            scope["account_key"], scope["server_key"]
        )
        reference = external_references.save_observation(
            self.user,
            "jellyfin",
            source_account,
            "item_id",
            row.item_id,
            row.item_type.lower(),
        )
        return external_references.retain_playback_event(
            reference,
            account_key=scope["account_key"],
            server_key=scope["server_key"],
            event_id=rowid,
            occurred_at=row.date_created,
            duration_seconds=row.play_duration,
        )

    def _observe_without_event_id(self, row, library, *, source_id=None, played=False):
        if row.item_type.lower() not in {"movie", "episode"}:
            self._skip(
                f"Line {row.line_number}: unsupported item type {row.item_type!r}."
            )
            return
        with ExitStack() as provider_scope, transaction.atomic():
            if not self._connected_account().update(
                playback_reporting_last_rowid=models.F("playback_reporting_last_rowid")
            ):
                message = "The Jellyfin connection changed while fetching its activity."
                raise MediaImportError(message)
            event = self._retain_row(row, None, self._scope())
            if event.reference.review_status in {"ignored", "needs_review"}:
                return
            if SourcePlaybackEvent.objects.filter(
                reference=event.reference,
                status="deleted",
                occurred_at=row.date_created,
            ).exists():
                self._skip(
                    f"Line {row.line_number}: an earlier delivery at this time was deleted."
                )
                return
            before = self.counts[row.item_type.lower()]
            target = external_references.reference_target(event.reference)
            provider_scope.enter_context(cached_provider_reads(enabled=target is not None))
            play = self._import_row(
                row, library, source_id=source_id, played=played, event=event, target=target,
            )
            if play is not None and self.counts[row.item_type.lower()] > before:
                external_references.bind_source_play(event, play)

    def _retry_event(self, event, library):
        row = PlaybackReportingRow(
            event.occurred_at,
            event.account_key,
            event.reference.external_identity,
            event.reference.media_type,
            "",
            "",
            "",
            "",
            event.duration_seconds,
            int(event.event_id),
        )
        with ExitStack() as provider_scope, transaction.atomic():
            if not self._connected_account().update(
                playback_reporting_last_rowid=models.F("playback_reporting_last_rowid")
            ):
                return
            pending = SourcePlaybackEvent.objects.filter(
                pk=event.pk, reference_id=event.reference_id, status="pending",
                reference__user=self.user, **self._scope(),
            )
            reference = external_references.lock_playback_references(pending).get(
                event.reference_id
            )
            if not reference or not pending.update(status="applying"):
                return
            event.reference = reference
            play = None
            if reference.review_status not in {"ignored", "needs_review"}:
                target = external_references.reference_target(reference)
                provider_scope.enter_context(cached_provider_reads(enabled=target is not None))
                play = self._import_row(
                    row,
                    library,
                    source_id=f"{PLAYBACK_REPORTING_SOURCE}:event:{event.pk}",
                    event=event,
                    target=target,
                )
            if play is None:
                SourcePlaybackEvent.objects.filter(pk=event.pk).update(
                    status=event.status
                )
                return
            external_references.bind_source_play(event, play)

    def import_library_backfill(self) -> tuple[dict[str, int], str]:
        """Backfill history from Jellyfin's current Played/LastPlayedDate state.

        Used when the Playback Reporting plugin's API is unavailable. Since
        the core Jellyfin API only exposes the current played flag and the
        last-played date, this produces at most one watch event per item --
        no play counts, no per-rewatch history.
        """
        if not self.account or not self.account.is_connected:
            message = "Connect Jellyfin before importing history."
            raise MediaImportError(message)
        if not self.account.jellyfin_user_id:
            message = "Jellyfin user identity is missing. Reconnect Jellyfin before importing."
            raise MediaImportError(message)

        api_key = decrypt_or_raise(self.account.api_key)
        client = JellyfinClient(
            self.account.base_url,
            api_key,
            self.account.jellyfin_user_id,
        )
        library = self._load_played_items(client)
        played_items = [
            item
            for item in library.values()
            if str(item.get("Type", "")).casefold() in ("movie", "episode")
            and (item.get("UserData") or {}).get("Played")
        ]

        total = len(played_items)
        for index, item in enumerate(played_items, start=1):
            import_progress.report(index, total, "Jellyfin Watch History")
            item_id = str(item.get("Id") or "")
            row = _row_from_library_item(item)
            if row is None:
                self._skip(f"Item {item_id}: missing a usable last-played date.")
                continue
            self._observe_without_event_id(
                row,
                library,
                source_id=f"{LIBRARY_BACKFILL_SOURCE}:{item_id}",
                played=True,
            )

        self._save_skipped_count()
        if self.skipped_count:
            self.warnings.append(
                f"Jellyfin history backfill skipped {self.skipped_count} item(s); "
                "see the details above."
            )
        return self.counts, "\n".join(dict.fromkeys(self.warnings))

    def _load_items(self, client: JellyfinClient, item_ids) -> dict[str, dict]:
        """Read these ItemIds, plus the parent series of any episode."""
        return self._read_items(client, lambda: client.iter_items_by_id(item_ids))

    def _load_played_items(self, client: JellyfinClient) -> dict[str, dict]:
        """Read the viewer's played movies and episodes, plus their series."""
        return self._read_items(
            client,
            lambda: client.iter_library_items(
                Filters="IsPlayed",
                IncludeItemTypes="Movie,Episode",
            ),
        )

    def _read_items(self, client: JellyfinClient, fetch) -> dict[str, dict]:
        """Key items by ItemId and add the series that episodes belong to."""
        try:
            library = {str(item["Id"]): item for item in fetch() if item.get("Id")}
            series_ids = {
                str(item["SeriesId"])
                for item in library.values()
                if str(item.get("Type", "")).casefold() == "episode"
                and item.get("SeriesId")
            }
            library.update(
                (str(item["Id"]), item)
                for item in client.iter_items_by_id(series_ids - library.keys())
            )
        except (JellyfinAuthError, JellyfinClientError) as error:
            message = f"Could not read Jellyfin library: {error}"
            raise MediaImportError(message) from error
        return library

    def _import_row(
        self,
        row: PlaybackReportingRow,
        library: dict[str, dict],
        *,
        source_id: str | None = None,
        played: bool = False,
        event=None,
        target=None,
    ):
        item = library.get(row.item_id)
        normalized_type = row.item_type.casefold()
        if not media_types.selected(normalized_type):
            # Settled, so a later retry of this held event does not add it.
            if event:
                event.status = "ineligible"
            return None
        if item is None:
            self._skip(
                f"Line {row.line_number}: Jellyfin item {row.item_id} was not found."
            )
            return None
        if normalized_type not in {"movie", "episode"}:
            self._skip(
                f"Line {row.line_number}: unsupported item type {row.item_type!r}."
            )
            return None
        if str(item.get("Type", "")).casefold() != normalized_type:
            self._skip(
                f"Line {row.line_number}: Jellyfin item type did not match the export."
            )
            return None

        # Played is authoritative only for the core-library backfill. The
        # library's current Played flag cannot prove a historical session ended.
        if not played:
            runtime_ticks = item.get("RunTimeTicks")
            if not isinstance(runtime_ticks, int) or runtime_ticks <= 0:
                self._skip(
                    f"Line {row.line_number}: Jellyfin runtime was missing or invalid."
                )
                return None
            if row.play_duration * 10_000_000 * 5 < runtime_ticks * 4:
                if event:
                    event.status = "ineligible"
                self._skip(f"Line {row.line_number}: session was below 80% of runtime.")
                return None

        candidates = _provider_candidates(item)
        series_item = None
        episode_numbers = None
        if event and event.reference.review_status == "corrected" and target is None:
            self._skip(f"Line {row.line_number}: the saved correction is unavailable.")
            return None
        if normalized_type == "episode" and not target:
            series_item = library.get(str(item.get("SeriesId")))
            episode_numbers = _episode_numbers(item)
            if (
                series_item is None
                or str(series_item.get("Type", "")).casefold() != "series"
            ):
                self._skip(
                    f"Line {row.line_number}: parent Jellyfin series was not found."
                )
                return None
            if episode_numbers is None:
                self._skip(
                    f"Line {row.line_number}: season/episode numbers were invalid."
                )
                return None
            candidates = _provider_candidates(series_item)

        anime_movie = bool(
            target and normalized_type == "movie" and target.media_type == MediaTypes.ANIME.value
        )
        if target and target.media_type != normalized_type and not anime_movie:
            self._skip(
                f"Line {row.line_number}: the saved correction has a different type."
            )
            return None
        if target:
            candidates = [(target.source, target.media_id)]
            episode_numbers = (target.season_number, target.episode_number)
        if not candidates:
            self._skip(f"Line {row.line_number}: no supported provider ID was found.")
            return None

        source, media_id = candidates[0]
        if normalized_type == "movie" and target is None and source != Sources.TMDB.value:
            target = find_item_across_buckets(
                user=self.user, preferred_bucket=MediaTypes.MOVIE.value,
                media_id=media_id, source=source, media_type=MediaTypes.MOVIE.value,
            )
            if target is None:
                try:
                    tmdb_id = _find_tmdb_movie_id(candidates)
                except (services.ProviderAPIError, ValueError) as error:
                    self._skip(
                        f"Line {row.line_number}: could not resolve movie metadata ({error})."
                    )
                    return None
                if not tmdb_id:
                    self._skip(f"Line {row.line_number}: no matching TMDB movie was found.")
                    return None
                source, media_id = Sources.TMDB.value, tmdb_id
        if event and normalized_type == "episode" and not target:
            reported = set(_provider_candidates(item))
            providers = {provider for provider, _ in reported}
            eligible = [(provider, series) for provider, series in candidates if provider in providers]
            lock_episode_series(eligible)
            verified = next((
                (provider, series, native)
                for provider, series in eligible
                if (native := listed_episode_id(provider, series, *episode_numbers))
                and (provider, native) in reported
            ), None)
            if verified:
                source, media_id, official = verified
            else:
                source, media_id = (eligible or candidates)[0]
            SourcePlaybackEvent.objects.filter(pk=event.pk).update(
                candidate_provider=source, candidate_series=media_id,
            )
            if not verified:
                self._skip(
                    f"Line {row.line_number}: waiting for verified episode identity."
                )
                return None
        if event and event.event_id:
            legacy_id = row.source_identity(
                rowid=event.event_id, scope=self.account.identity_scope
            )
            if normalized_type == "movie":
                legacy = MoviePlay.objects.filter(
                    movie__user=self.user,
                    movie__item__source=source,
                    movie__item__media_id=media_id,
                    external_id=legacy_id,
                    end_date=row.date_created,
                ).first()
            else:
                legacy = Episode.all_objects.filter(
                    related_season__user=self.user,
                    item__source=source,
                    item__media_id=media_id,
                    item__season_number=episode_numbers[0],
                    item__episode_number=episode_numbers[1],
                    watch_operation_id=uuid5(NAMESPACE_URL, legacy_id),
                    end_date=row.date_created,
                ).first()
            if legacy is not None:
                if not self.account.identity_scope:
                    event.status = "uncertain"
                    self._skip(
                        f"Line {row.line_number}: the earlier row ID has no server scope."
                    )
                    return None
                if hasattr(legacy, "source_event"):
                    self._skip(
                        f"Line {row.line_number}: the old play has a different source binding."
                    )
                    return None
                actual = (
                    legacy.movie.item if normalized_type == "movie" else legacy.item
                )
                if (target and actual.pk != target.pk) or (
                    normalized_type == "episode"
                    and not target
                    and (
                        actual.episode_order_id
                        or actual.provider_episode_id not in ("", official)
                    )
                ):
                    self._skip(
                        f"Line {row.line_number}: the old play's physical target is unresolved."
                    )
                    return None
                return legacy
            if self._overlaps_unidentified_play(
                event, row, source, media_id, episode_numbers, item
            ):
                event.status = "uncertain"
                self._skip(
                    f"Line {row.line_number}: an earlier import has no event ID to compare."
                )
                return None
        source_id = source_id or row.source_identity()
        window = _playback_window(row, item)
        prior_count = self.counts[normalized_type]
        try:
            with transaction.atomic():
                if anime_movie:
                    play = self._import_anime_movie(row, target, window, event)
                elif normalized_type == "movie":
                    play = self._import_movie(
                        row, media_id, source, source_id, window, event=event, target=target
                    )
                else:
                    play = self._import_episode(
                        row,
                        media_id,
                        source,
                        source_id,
                        episode_numbers,
                        window,
                        event=event,
                        target=target,
                    )
                if event and play is not None:
                    actual = (
                        play.movie.item if isinstance(play, MoviePlay) else play.item
                    )
                    if (
                        (actual.source, actual.media_id) != (source, media_id)
                        or (target and actual.pk != target.pk)
                        or (
                            not target
                            and normalized_type == "episode"
                            and (
                                actual.episode_order_id
                                # Blank means saved before episodes carried an
                                # ID; the listing check below still applies.
                                or actual.provider_episode_id not in ("", official)
                                or listed_episode_id(source, media_id, *episode_numbers)
                                != official
                            )
                        )
                    ):
                        transaction.set_rollback(True)
                        self.counts[normalized_type] = prior_count
                        # The "created successfully" line above is now undone.
                        logger.warning(
                            "Jellyfin play of item %s was not saved: "
                            "playback target changed during resolution",
                            actual.pk,
                        )
                        self._skip(
                            f"Line {row.line_number}: playback target changed during resolution."
                        )
                        return None
                return play
        except DatabaseError:
            self.counts[normalized_type] = prior_count
            raise
        except Exception as error:  # provider metadata failures are row-level skips
            self.counts[normalized_type] = prior_count
            logger.warning(
                "Playback Reporting row %s could not be imported: %s",
                row.line_number,
                error,
            )
            self._skip(f"Line {row.line_number}: could not resolve metadata ({error}).")

    def _overlaps_unidentified_play(self, event, row, source, media_id, numbers, item):
        if SourcePlaybackEvent.objects.filter(
            user_id=event.user_id,
            provider=event.provider,
            account_key=event.account_key,
            server_key=event.server_key,
            reference__external_identity=event.reference.external_identity,
            reference__media_type=event.reference.media_type,
            event_id="",
            status__in=("played", "deleted"),
            occurred_at__range=_playback_window(row, item),
        ).exists():
            return True
        if row.item_type.lower() == "movie":
            candidates = MoviePlay.objects.filter(
                movie__user=self.user,
                movie__item__source=source,
                movie__item__media_id=media_id,
                source_event__isnull=True,
                entry_source="jellyfin",
            ).filter(
                models.Q(external_id__startswith=f"{PLAYBACK_REPORTING_SOURCE}:hash:")
                | models.Q(external_id__startswith=f"{LIBRARY_BACKFILL_SOURCE}:")
            )
        else:
            candidates = Episode.all_objects.filter(
                related_season__user=self.user,
                item__source=source,
                item__media_id=media_id,
                item__season_number=numbers[0],
                item__episode_number=numbers[1],
                source_event__isnull=True,
                entry_source="jellyfin",
                watch_operation_id__isnull=False,
            )
        start, end = _playback_window(row, item)
        return candidates.filter(end_date__gte=start, end_date__lte=end).exists()

    def _import_movie(
        self,
        row: PlaybackReportingRow,
        media_id: str,
        source: str,
        source_id: str,
        window: tuple[datetime, datetime],
        *,
        event=None,
        target=None,
    ):
        existing = MoviePlay.objects.filter(
            movie__user=self.user,
            external_id=source_id,
        ).first()
        if existing:
            self._skip(f"Line {row.line_number}: already imported.")
            return existing

        # The same play may already have been recorded by the Jellyfin webhook
        # (#1162), which timestamps a play at playback-stop while this import
        # uses playback-start, so the two rows never share an external_id.
        if not event or not event.event_id:
            known = play_dedupe.existing_movie_play_times(
                self.user, media_ids=[media_id], source=source
            )
            if any(known.is_duplicate(media_id, moment) for moment in window):
                self._skip(
                    f"Line {row.line_number}: possible overlap with an existing play."
                )
                return None

        movie = fork_services_movie.resolve_or_create_movie(self.user, media_id, source, item=target)
        import_run_id = import_progress.get_current_import_run_id()
        if import_run_id and movie.import_run_id != import_run_id:
            movie.import_run_id = import_run_id
            movie.save(update_fields=["import_run"])
        play, created = movie.watch(
            row.date_created,
            external_id=source_id,
            entry_source="jellyfin",
        )
        if created:
            self.counts[MediaTypes.MOVIE.value] += 1
        else:
            self._skip(f"Line {row.line_number}: already imported.")
        return play

    def _import_anime_movie(self, row, target, window, event):
        dates = (row.date_created, row.date_created) if event.event_id else window
        if Anime.objects.filter(
            user=self.user, item=target, status=Status.COMPLETED.value,
            end_date__range=dates,
        ).exists():
            event.status = "uncertain"
            self._skip(f"Line {row.line_number}: possible overlap with an existing play.")
            return None
        play = Anime.objects.create(
            user=self.user, item=target, progress=1, status=Status.COMPLETED.value,
            end_date=row.date_created, entry_source="jellyfin",
            import_run_id=import_progress.get_current_import_run_id(),
        )
        self.counts[MediaTypes.MOVIE.value] += 1
        return play

    def _import_episode(
        self,
        row: PlaybackReportingRow,
        media_id: str,
        source: str,
        source_id: str,
        episode_numbers: tuple[int, int] | None,
        window: tuple[datetime, datetime],
        *,
        event=None,
        target=None,
    ):
        if episode_numbers is None:
            self._skip(f"Line {row.line_number}: season/episode numbers were invalid.")
            return None
        season_number, episode_number = episode_numbers
        operation_id = uuid5(NAMESPACE_URL, source_id)
        existing = Episode.objects.filter(
            watch_operation_id=operation_id, related_season__user=self.user
        ).first()
        if existing:
            self._skip(f"Line {row.line_number}: already imported.")
            return existing

        # The same play may already have been recorded by the Jellyfin webhook
        # (#1162), which timestamps a play at playback-stop while this import
        # uses playback-start, so the two rows never share a watch_operation_id.
        if not event or not event.event_id:
            known = play_dedupe.existing_episode_play_times(
                self.user, media_ids=[media_id], source=source
            )
            if any(
                known.is_duplicate((media_id, season_number, episode_number), moment)
                for moment in window
            ):
                self._skip(
                    f"Line {row.line_number}: possible overlap with an existing play."
                )
                return None

        if target:
            from integrations.imports.trakt import _retained_season

            season = _retained_season(self.user.pk, target)
            if season is None:
                self._skip(f"Line {row.line_number}: saved episode has no unambiguous active season.")
                return None
        else:
            season = fork_services_episode.resolve_or_create_season(
                self.user,
                media_id,
                source,
                season_number,
            )
        result = season.watch(
            episode_number,
            row.date_created,
            watch_operation_id=operation_id,
            entry_source="jellyfin",
            episode_item=target,
        )
        if result.created:
            self.counts[MediaTypes.EPISODE.value] += 1
        else:
            self._skip(f"Line {row.line_number}: already imported.")
        return result.episode

    def _skip(self, message: str) -> None:
        self.skipped_count += 1
        _append_warning(self.warnings, message)

    def _save_skipped_count(self) -> None:
        import_run_id = import_progress.get_current_import_run_id()
        if import_run_id:
            ImportRun.objects.filter(id=import_run_id).update(
                skipped_count=self.skipped_count,
            )


def importer(file, user, mode, account_id=None):
    """Import a Playback Reporting TSV for one of the user's Jellyfin accounts."""
    del mode  # Playback Reporting identities make repeated uploads idempotent.
    payload = file.read() if hasattr(file, "read") else file
    accounts = user.jellyfin_accounts.all()
    if account_id is not None:
        account = accounts.filter(id=account_id).first()
    else:
        # A queued message from before multiple connections names no account;
        # it is unambiguous only when the user has exactly one.
        only = list(accounts[:2])
        account = only[0] if len(only) == 1 else None
    return JellyfinPlaybackReportingImporter(user, account).import_data(payload)
