import datetime
import gzip
import json
import logging
import uuid
from collections import defaultdict
from contextlib import suppress
from csv import DictReader
from decimal import Decimal, InvalidOperation
from io import TextIOWrapper

from billiard.exceptions import SoftTimeLimitExceeded
from django.apps import apps
from django.conf import settings
from django.db import IntegrityError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

import app
from app import config, favorites, local_covers
from app import forms as app_forms
from app.collection_field_import import (
    ImportColumn,
    ImportedFieldResolver,
)
from app.collection_field_import import normalize_label as normalize_field_label
from app.log_safety import mapping_keys
from app.models import (
    Album,
    AlbumTracker,
    Artist,
    ArtistTracker,
    CollectionEntry,
    CollectionEntrySource,
    CollectionField,
    CollectionFieldGroup,
    CollectionFieldSource,
    CollectionFieldType,
    FloppyIdentity,
    ItemTag,
    MediaTypes,
    Sources,
    Status,
    Tag,
    WantedCopy,
)
from app.models.item import stored_bucket
from app.providers import services
from app.services.floppy_identity import PUBLIC_DETAIL_SOURCES, can_view_identity
from app.services.manual_access import can_open_manual_title, title_items
from app.signals import importer_replacing_rows
from app.templatetags import app_tags
from integrations import import_progress, playback_portable
from integrations.imports import helpers, media_types
from integrations.imports.helpers import MediaImportError, MediaImportUnexpectedError
from lists.models import CustomList, CustomListItem

logger = logging.getLogger(__name__)

YAMTRACK_IMPORT_BATCH_SIZE = 500
MAX_PROVIDER_EPISODE_ID_LENGTH = app.models.Item._meta.get_field("provider_episode_id").max_length
GZIP_MAGIC = b"\x1f\x8b"
_MEDIA_IMPORT_TYPES = (
    *MediaTypes.values,
    "music_artist",
    "music_album",
)
_LIST_PHASES = ("list", "list_item")
_ARCHIVE_PHASES = (
    *_LIST_PHASES,
    "collection_schema",
    "collection",
    "wanted_copy",
    "episode_evidence",
)
_RECEIPT_PHASES = ("manual_play", "source_playback_event")
_NEW_CATALOG_ITEM = object()
_TYPED_VIDEO_KINDS = {
    "movie": ("movie",),
    "tv": ("show",),
    "anime": ("movie", "show"),
    "season": ("season",),
    "episode": ("episode",),
}


def _row_phases(row):
    row_type = (row.get("row_type") or "").strip().lower()
    if row_type in ("", "media"):
        media_type = (row.get("media_type") or "").strip().lower()
        if row.get("manual_play_data"):
            phases = ("manual_media", "manual_play")
            return phases if media_type in _MEDIA_IMPORT_TYPES else ("unknown", *phases)
        return (media_type,) if media_type in _MEDIA_IMPORT_TYPES else ("unknown",)
    if row_type in _ARCHIVE_PHASES or row_type in _RECEIPT_PHASES:
        return (row_type,)
    return ("unknown",)


def _restorable_cover(value):
    """Keep a cover this installation can show: a web link or a stored file."""
    value = (value or "").strip()
    if local_covers.is_local(value):
        name = value.removeprefix(local_covers.COVER_URL_PREFIX)
        return value if local_covers.path_for(name) else ""
    return value[:500] if value.startswith(("https://", "http://")) else ""


def _parse_bool(value):
    """Parse truthy values from CSV strings."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "t"}


def _parse_tags(value):
    """Parse list tags from JSON or comma-delimited string."""
    if not value:
        return []
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError:
        pass
    return [tag.strip() for tag in str(value).split(",") if tag.strip()]


def _backup_datetime(value):
    """Return an exported timestamp as an aware datetime, or None if unusable."""
    try:
        parsed = parse_datetime(value or "")
    except ValueError:  # well formed but impossible, such as month 13
        return None
    if parsed is not None and timezone.is_naive(parsed):
        return timezone.make_aware(parsed)
    return parsed


def _parse_json_dict(value):
    """Parse a JSON object string, defaulting to an empty dict."""
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    return {}


def _normalize_status(value):
    """Normalize status strings to match Status choices."""
    if value is None:
        return None
    raw = str(value).strip()
    if raw == "":
        return ""
    lowered = raw.lower()

    for status in Status:
        if lowered in (status.value.lower(), status.label.lower()):
            return status.value

    aliases = {
        "inprogress": Status.IN_PROGRESS.value,
        "in-progress": Status.IN_PROGRESS.value,
        "on hold": Status.PAUSED.value,
        "hold": Status.PAUSED.value,
        "paused": Status.PAUSED.value,
        "plan": Status.PLANNING.value,
        "planned": Status.PLANNING.value,
        "plan to watch": Status.PLANNING.value,
        "plan to read": Status.PLANNING.value,
        "want to watch": Status.PLANNING.value,
        "watchlist": Status.PLANNING.value,
        "complete": Status.COMPLETED.value,
        "finished": Status.COMPLETED.value,
        "done": Status.COMPLETED.value,
        "abandoned": Status.DROPPED.value,
    }
    return aliases.get(lowered, raw)


def _is_ragged_row(row):
    """Return whether a CSV row has more columns than the header declares.

    ``csv.DictReader`` doesn't raise when a row has extra values - they're
    silently dropped under a ``None`` key instead, which otherwise means an
    unescaped delimiter earlier in the row shifted every field after it into
    the wrong column. A *short* row is not flagged: several exported CSVs in
    this codebase (e.g. list-item rows) intentionally omit trailing columns,
    and ``csv.DictReader`` fills those in with ``None`` by design (via
    ``restval``), not because anything shifted.
    """
    return bool(row.get(None))


# Providers whose catalog ids are always numeric. A non-numeric id for one of
# these can never resolve: the provider lookup 404s on every metadata, genre
# and runtime backfill, leaving the item permanently without genres/runtime.
# Treating such an id as missing lets the row be resolved by title instead.
_NUMERIC_MEDIA_ID_SOURCES = {
    Sources.TMDB.value,
    Sources.TVDB.value,
    Sources.MAL.value,
    Sources.MANGAUPDATES.value,
    Sources.MANGABAKA.value,
    Sources.IGDB.value,
    Sources.COMICVINE.value,
    Sources.BGG.value,
    Sources.HARDCOVER.value,
}


def _is_resolvable_media_id(row, media_type):
    """Return whether a row's provider media_id matches its provider's format."""
    media_id = (row.get("media_id") or "").strip()
    if not media_id:
        return True
    source = (row.get("source") or "").strip()
    if not source:
        media_config = config.get_config(media_type)
        if not media_config:
            return True
        source = media_config["default_source"].value
    if source in _NUMERIC_MEDIA_ID_SOURCES:
        return media_id.isdigit()
    return True


_PRIVATE_VIDEO_TYPES = {"movie", "tv", "season", "episode", "anime"}


def _private_video(row, media_type):
    return media_type in _PRIVATE_VIDEO_TYPES and row.get("source") not in PUBLIC_DETAIL_SOURCES


def _has_typed_address(row):
    return bool(row.get("floppy_id") or row.get("floppy_kind"))


def _overwrite_key(media_type, source, media_id):
    parent_type = "tv" if media_type in ("season", "episode") else media_type
    return parent_type, source, media_id


def _typed_address_matches(identity, coordinates, media_id, order):
    item = identity.item
    if item is None or any(
        getattr(identity, key) != value for key, value in coordinates.items()
    ):
        return False
    if not order:
        return item.media_id == media_id
    show = order.get("show")
    if not isinstance(show, dict) or not item.episode_order_id:
        return False
    local_order = item.episode_order
    return (
        all(
            getattr(local_order, key) == order.get(key)
            for key in ("provider", "series_id", "key", "revision")
        )
        and all(
            getattr(local_order.show, key) == show.get(key)
            for key in ("source", "media_id", "library_media_type")
        )
        and local_order.show.media_id == media_id
    )


def _find_item_after_integrity_error(lookup, original_exc):
    """Return the Item that caused a UniqueViolation during get_or_create.

    Two-stage search:
    1. Exact match on all lookup fields (covers PostgreSQL race-window case).
    2. Broader match ignoring library_media_type, for items whose
       library_media_type was '' in the DB but exported as 'tv'/'anime'/etc.
    Raises the original IntegrityError if no row is found either way.
    """
    item = app.models.Item.objects.filter(**lookup).first()
    if item is not None:
        return item
    partial = {k: v for k, v in lookup.items() if k != "library_media_type"}
    item = app.models.Item.objects.filter(**partial).first()
    if item is not None:
        return item
    raise original_exc


def importer(file, user, mode, lists_only=False):
    """Import media from CSV file using the class-based importer."""
    csv_importer = YamtrackImporter(file, user, mode, lists_only=lists_only)
    return csv_importer.import_data()


class YamtrackImporter:
    """Class to handle importing user data from CSV files."""

    def __init__(self, file, user, mode, lists_only=False):
        """Initialize the importer with file, user, and mode.

        Args:
            file: Uploaded CSV file object
            user: Django user object to import data for
            mode (str): Import mode ("new" or "overwrite")
            lists_only (bool): When True, only process ``list``/``list_item``
                rows and skip ``media``/``collection`` rows.
        """
        self.file = file
        self.user = user
        self.mode = mode
        self.lists_only = lists_only
        self.warnings = []

        # Track existing media for "new" mode
        self.existing_media = helpers.get_existing_media(user)
        self.existing_children = helpers.get_existing_children(user)

        # Track media IDs to delete in overwrite mode
        self.to_delete = defaultdict(lambda: defaultdict(set))
        self._typed_overwrites = defaultdict(set)
        self._wiped_typed_overwrites = defaultdict(set)

        # Track bulk creation lists for each media type
        self.bulk_media = defaultdict(list)
        # Items resolved for a whole chunk of rows at once (see _preload_items).
        self._item_cache = {}
        self._identity_cache = None
        # The id each manual row is stored under (see _keep_manual_titles_apart).
        self._manual_ids = {}
        self._blocked_media_overwrites = set()
        self._blocked_list_overwrites = set()
        self._private_list_items = defaultdict(set)
        self._created_private_items = set()
        self.music_tracker_counts = defaultdict(int)
        self.list_map = {}
        self.smart_lists = []
        self.status_overrides = {
            MediaTypes.TV.value: {},
            MediaTypes.SEASON.value: {},
        }
        self.collection_count = 0
        self.imported_counts = defaultdict(int)
        self.completed_season_ids = set()
        self.seen_media_keys = set()
        self.processed_media_rows = 0
        self.total_rows = 0
        # Set when the task's soft time limit fires: the loops stop early and
        # the importer finishes with what is already staged.
        self.time_limited = False
        # Item ids whose existing collection entries were already wiped
        # this run (overwrite mode wipes once per item, then recreates
        # every CSV copy).
        self._collection_overwritten_item_ids = set()
        # (parent_type, source, media_id) keys whose overwrite-mode delete
        # has actually run this run (marked in _cleanup_pending_overwrite,
        # not merely when first queued - see the comment there). Without
        # this, a repeat watch of the same item arriving in a later batch
        # would look "existing" again (existing_media is intentionally
        # never updated mid-run, see _flush_media_batch) and get re-queued
        # for deletion, wiping the repeat an earlier batch had already
        # recreated.
        self._overwrite_wiped_media_keys = set()
        self.collection_field_resolver = ImportedFieldResolver(
            user,
            "yamtrack",
            import_run=None,
        )
        # Portable field uid -> destination CollectionField, built from the
        # export's collection_schema row.
        self._collection_field_by_uid = {}

        logger.info(
            "Initialized Yamtrack CSV importer for user %s with mode %s",
            user.username,
            mode,
        )

    def import_data(self):
        """Import all user data from the CSV file."""
        present = set()
        typed_overwrites = []
        self.total_rows = 0
        for row in self._iter_rows():
            self.total_rows += 1
            present.update(_row_phases(row))
            if (
                self.mode == "overwrite"
                and _has_typed_address(row)
                and not row.get("manual_play_data")
                and (row.get("row_type") or "").strip().lower()
                in ("", "media", "list_item")
            ):
                typed_overwrites.append(row)
                if len(typed_overwrites) >= YAMTRACK_IMPORT_BATCH_SIZE:
                    self._check_typed_overwrites(typed_overwrites)
                    typed_overwrites.clear()
        if typed_overwrites:
            self._check_typed_overwrites(typed_overwrites)

        phases = _LIST_PHASES if self.lists_only else (
            *_MEDIA_IMPORT_TYPES, *_ARCHIVE_PHASES, "unknown",
        )
        for phase in phases:
            if phase in present:
                self._process_phase(phase)

        self._flush_media_batch()
        self._cleanup_pending_overwrite()
        if not self.lists_only:
            if "manual_media" in present:
                self._process_phase("manual_media")
                self._flush_media_batch()
            for phase in _RECEIPT_PHASES:
                if phase in present:
                    self._process_phase(phase)
        self.warnings.extend(
            helpers.backfill_completed_seasons(self.completed_season_ids),
        )
        self._apply_status_overrides()

        for custom_list in self.smart_lists:
            custom_list.sync_smart_items()

        imported_counts = dict(self.imported_counts)
        imported_counts.update(self.music_tracker_counts)
        if self.collection_count:
            imported_counts["collection"] = self.collection_count

        messages = [
            *self.collection_field_resolver.report.messages(),
            *self.warnings,
        ]
        deduplicated_messages = "\n".join(dict.fromkeys(messages))
        return imported_counts, deduplicated_messages

    def _iter_rows(self):
        """Yield CSV rows from the seekable staged file without materializing it.

        Scheduled backups are gzip-compressed, so the gzip signature is
        detected here rather than trusting the upload's filename. Older plain
        CSV backups keep importing unchanged.
        """
        self.file.seek(0)
        compressed = self.file.read(2) == GZIP_MAGIC
        self.file.seek(0)
        stream = (
            gzip.GzipFile(fileobj=self.file, mode="rb") if compressed else self.file
        )
        text_file = TextIOWrapper(stream, encoding="utf-8", newline="")
        try:
            for row in DictReader(text_file):
                self._keep_manual_titles_apart(row)
                yield row
        except (UnicodeDecodeError, EOFError, OSError) as error:
            msg = "Invalid file format. Please upload a CSV or gzip-compressed CSV file."
            raise MediaImportError(msg) from error
        finally:
            # The task owns the binary file and closes it after the importer;
            # detach here so a wrapper created for a pass does not close it.
            stream = text_file.detach()
            if compressed:
                with suppress(OSError):
                    stream.close()

    def _keep_manual_titles_apart(self, row):
        """Give a row its own title when its manual id is another person's.

        Manual titles are stored once for the whole server, so linking the row
        would open theirs to whoever imports its id. The replacement id is
        derived from the user and the id, so importing again finds the same
        copy. Video rows are decided by ``_can_restore_private_item``.
        """
        media_id = (row.get("media_id") or "").strip()
        if self._normalize_source(row) != Sources.MANUAL.value or not media_id:
            return
        media_type = (row.get("media_type") or "").strip().lower()
        if media_type in _PRIVATE_VIDEO_TYPES:
            return
        key = (media_type, media_id)
        if key not in self._manual_ids:
            taken = title_items(media_type, media_id).exists() and not can_open_manual_title(
                self.user, media_type, media_id,
            )
            self._manual_ids[key] = (
                str(uuid.uuid5(uuid.NAMESPACE_OID, f"floppy:{self.user.pk}:{media_id}"))
                if taken
                else row["media_id"]
            )
        row["media_id"] = self._manual_ids[key]

    def _process_phase(self, phase):
        """Process one dependency-safe row phase from the staged CSV."""
        if self.time_limited:
            return
        chunk = []
        batch_media = phase in _MEDIA_IMPORT_TYPES or phase == "manual_media"
        for row_number, row in enumerate(self._iter_rows(), start=1):
            if self.time_limited:
                break
            if phase not in _row_phases(row):
                continue
            if batch_media:
                chunk.append((row_number, row))
                if len(chunk) >= YAMTRACK_IMPORT_BATCH_SIZE:
                    self._process_media_chunk(chunk)
                    chunk = []
            else:
                if phase == "manual_play":
                    row["row_type"] = phase
                self._process_row_with_error_handling(row, row_number)
        if chunk:
            self._process_media_chunk(chunk)

    def _process_media_chunk(self, chunk):
        """Resolve the chunk's Items together, then process its rows."""
        self._preload_items([row for _, row in chunk])
        self._preload_typed_identities(row for _, row in chunk)
        for row_number, row in chunk:
            if self.time_limited:
                break
            self._process_row_with_error_handling(row, row_number)
            self._flush_media_batch_if_needed()
        self._item_cache.clear()
        self._identity_cache = None

    def _check_typed_overwrites(self, rows):
        self._preload_typed_identities(rows)
        for row in rows:
            media_type = (row.get("media_type") or "").strip().lower()
            row["source"] = self._normalize_source(row)
            library_type = (row.get("library_media_type") or "").strip().lower()
            try:
                season = int(row["season_number"]) if row.get("season_number") else None
                episode = (
                    int(row["episode_number"]) if row.get("episode_number") else None
                )
                match = self._match_typed_item(
                    row, media_type, library_type, season, episode
                )
            except ValueError:
                match = None
            if (row.get("row_type") or "").strip().lower() == "list_item":
                list_keys = [
                    (key, value)
                    for key in ("list_uid", "list_name")
                    if (value := (row.get(key) or "").strip())
                ]
                if match is None:
                    self._blocked_list_overwrites.update(list_keys)
                elif match is not _NEW_CATALOG_ITEM and _private_video(row, media_type):
                    for key in list_keys:
                        self._private_list_items[key].add(match.pk)
            elif match is None:
                self._blocked_media_overwrites.add(
                    _overwrite_key(media_type, row["source"], row.get("media_id"))
                )
        self._identity_cache = None

    def _preload_items(self, rows):
        """Resolve Items for rows that already carry their own metadata."""
        specs = []
        for row in rows:
            media_type = (row.get("media_type") or "").strip().lower()
            if (
                media_type in ("music_artist", "music_album")
                or _private_video(row, media_type)
                or row.get("episode_order_data")
                or row.get("manual_play_data")
                or _has_typed_address(row)
                or _is_ragged_row(row)
                or not _is_resolvable_media_id(row, media_type)
            ):
                continue
            try:
                season_number = (
                    int(row["season_number"]) if row["season_number"] != "" else None
                )
                episode_number = (
                    int(row["episode_number"])
                    if row["episode_number"] != ""
                    else None
                )
                specs.append(
                    {
                        "media_id": row["media_id"],
                        "source": row["source"],
                        "media_type": media_type,
                        "library_media_type": (
                            (row.get("library_media_type") or "").strip().lower()
                        ),
                        "season_number": season_number,
                        "episode_number": episode_number,
                        "title": row["title"],
                        "image": row["image"],
                    },
                )
            except (KeyError, ValueError, TypeError):
                continue
        specs = [
            spec
            for spec in specs
            if spec["title"] != ""
            and spec["image"] != ""
            and spec["media_id"] != ""
            and spec["source"] in Sources.values
            and spec["media_type"] in MediaTypes.values
        ]
        self._item_cache = helpers.bulk_resolve_items(specs)

    def _process_row_with_error_handling(self, row, row_number):
        """Process a row and retain the importer's existing error messages."""
        if _is_ragged_row(row):
            self.warnings.append(
                f"Skipping row {row_number}: it has more columns than the header.",
            )
            return

        self.processed_media_rows += 1
        import_progress.report(
            self.processed_media_rows,
            self.total_rows,
            "Yamtrack",
        )
        try:
            self._process_row(row)
        except services.ProviderAPIError as error:
            error_msg = (
                f"Error processing entry with ID {row['media_id']} "
                f"({app_tags.media_type_readable(row['media_type'])}): {error}"
            )
            self.warnings.append(error_msg)
        except SoftTimeLimitExceeded:
            # Rate-limited provider lookups can sleep long enough to trip the
            # task's soft time limit. Stop processing rows; the flush at the
            # end of the import persists what is already staged, and "new"
            # mode skips it on the re-run.
            self.time_limited = True
            logger.warning(
                "Yamtrack import for %s hit the time limit at row %s/%s",
                self.user.username,
                self.processed_media_rows,
                self.total_rows,
            )
            self.warnings.append(
                "Import stopped partway through because it was taking too "
                "long. Run the import again to pick up the remaining entries.",
            )
            return
        except Exception as error:
            error_msg = f"Error processing entry: {row}"
            raise MediaImportUnexpectedError(error_msg) from error

    def _flush_media_batch_if_needed(self):
        """Persist the current media buffers once they reach the batch size."""
        if (
            sum(len(media_list) for media_list in self.bulk_media.values())
            >= YAMTRACK_IMPORT_BATCH_SIZE
        ):
            self._flush_media_batch()

    def _flush_media_batch(self):
        """Persist and clear buffered media while retaining import state."""
        if not any(self.bulk_media.values()):
            return

        batch = {
            media_type: list(media_list)
            for media_type, media_list in self.bulk_media.items()
        }
        self._cleanup_pending_overwrite()
        self.warnings.extend(
            helpers.bulk_create_media(
                batch,
                self.user,
                backfill_completed=False,
            ),
        )
        self._restore_backup_dates(batch)
        # existing_media/existing_children are intentionally left as the
        # pre-import snapshot from __init__ and not updated with what this
        # loop just created: a repeat watch of an already-tracked item is a
        # legitimate new row (issue #1183), and treating media created
        # earlier in this same run as "already existing" would incorrectly
        # block it once a batch boundary separates the two rows. Duplicate
        # rows within this run are still caught by seen_media_keys (which
        # spans the whole run, not just one batch), and any row that would
        # violate a real one-row-per-item DB constraint (TV, Season) is
        # merged by helpers.bulk_create_media before insert.
        for media_type, media_list in batch.items():
            self.imported_counts[media_type] += len(media_list)
            if media_type == MediaTypes.SEASON.value:
                for media in media_list:
                    if media.status == Status.COMPLETED.value and media.pk:
                        self.completed_season_ids.add(media.pk)
        self.bulk_media.clear()

    def _restore_backup_dates(self, batch):
        """Put the backup's dates back on the rows this flush inserted.

        The insert stamps "now" over both fields, so they are written after it.
        ``batch`` holds only new rows: ones already tracked keep their dates.
        """
        for media_type, media_list in batch.items():
            by_fields = defaultdict(list)
            for media in media_list:
                dates = getattr(media, "_backup_dates", None)
                if not media.pk or not dates:
                    continue
                for field, value in dates.items():
                    setattr(media, field, value)
                by_fields[tuple(dates)].append(media)
            model = apps.get_model("app", media_type)
            for fields, rows in by_fields.items():
                model._base_manager.bulk_update(
                    rows,
                    fields,
                    batch_size=YAMTRACK_IMPORT_BATCH_SIZE,
                )

    def _cleanup_pending_overwrite(self):
        """Delete old overwrite rows before persisting their replacements."""
        for media_type, item_ids in self._typed_overwrites.items():
            model = apps.get_model("app", media_type)
            owner = "related_season__user" if media_type == "episode" else "user"
            targets = model.objects.filter(item_id__in=item_ids, **{owner: self.user})
            with importer_replacing_rows():
                helpers.retry_on_lock(targets.delete)
            self._wiped_typed_overwrites[media_type].update(item_ids)
        self._typed_overwrites.clear()
        for parent_type, sources in self.to_delete.items():
            for source, media_ids in sources.items():
                for media_id in media_ids:
                    self._overwrite_wiped_media_keys.add(
                        (parent_type, source, media_id),
                    )
        if self.to_delete:
            helpers.cleanup_existing_media(self.to_delete, self.user)
        self.to_delete.clear()

    def _apply_status_overrides(self):
        """Apply explicit TV/Season status values from the CSV after import."""
        for item_id, status in self.status_overrides[MediaTypes.TV.value].items():
            app.models.TV.objects.filter(user=self.user, item_id=item_id).exclude(
                status=status
            ).update(status=status)
        for item_id, status in self.status_overrides[MediaTypes.SEASON.value].items():
            app.models.Season.objects.filter(user=self.user, item_id=item_id).exclude(
                status=status
            ).update(status=status)

    @staticmethod
    def _normalize_source(row):
        """Return the row's source, lowercased and stripped."""
        return (row.get("source") or "").strip().lower()

    def is_valid_source(self, row):
        """Return whether the row's source is acceptable.

        An empty source is allowed (it is resolved by title/ISBN later); a
        non-empty source must be a member of the Sources enum. On rejection a
        warning is recorded and ``False`` is returned.
        """
        source = self._normalize_source(row)
        if source == "" or source in Sources.values:
            return True

        error_msg = (
            f"Skipping entry with invalid source '{source}' "
            f"({row.get('media_type') or 'unknown'}): "
            f"source must be one of {Sources.values}"
        )
        self.warnings.append(error_msg)
        logger.warning(
            "Yamtrack CSV import rejected row with invalid source=%s "
            "media_type=%s media_id=%s",
            source,
            row.get("media_type"),
            row.get("media_id"),
        )
        return False

    def _process_row(self, row):
        """Process a single row from the CSV file."""
        row_type = (row.get("row_type") or "").strip().lower()
        if row_type in ("", "media", "list_item", "collection", "wanted_copy"):
            row["source"] = self._normalize_source(row)
            if not self.is_valid_source(row):
                return
        if row_type == "list":
            self._process_list_row(row)
            return
        if row_type == "list_item":
            self._process_list_item_row(row)
            return
        if self.lists_only:
            return
        if row_type == "manual_play":
            payload = _parse_json_dict(row.get("manual_play_data"))
            model = (payload or {}).get("model")
            if not media_types.selected("movie" if model == "movieplay" else model):
                return
            if not playback_portable.restore_manual(
                self.user, row.get("portable_tracker_id"), payload
            ):
                self.warnings.append("Skipped a malformed manual watch receipt.")
            return
        if row_type == "source_playback_event":
            payload = _parse_json_dict(row.get("source_playback_data"))
            record = (payload or {}).get("record")
            if isinstance(record, dict) and not media_types.selected(record.get("media_type")):
                return
            if not playback_portable.restore_source(self.user, payload):
                self.warnings.append("Skipped a malformed playback source observation.")
            return
        if row_type == "episode_evidence":
            from app.services.episode_evidence import restore_portable_observation

            if not restore_portable_observation(self.user, _parse_json_dict(row.get("episode_evidence_data"))):
                self.warnings.append("Skipped a malformed episode catalog observation.")
            return
        if row_type in ("", "media"):
            self._process_media_row(row)
            return
        if row_type == "collection_schema":
            self._process_collection_schema_row(row)
            return
        if row_type == "collection":
            self._process_collection_row(row)
            return
        if row_type == "wanted_copy":
            self._process_wanted_copy_row(row)
            return

        self.warnings.append(f"Skipping unknown row type: {row_type}")

    def _process_media_row(self, row):
        """Process a single media row from the CSV file."""
        chosen_type = (row.get("media_type") or "").strip().lower()
        if not media_types.selected("music" if chosen_type.startswith("music_") else chosen_type):
            return
        media_type = (row.get("media_type") or "").strip().lower()
        if media_type == "music_artist":
            media_key = (
                media_type,
                (row.get("source") or "").strip().lower(),
                (row.get("media_id") or "").strip(),
            )
            if media_key in self.seen_media_keys:
                return
            self._process_music_artist_row(row)
            self.seen_media_keys.add(media_key)
            return
        if media_type == "music_album":
            media_key = (
                media_type,
                (row.get("source") or "").strip().lower(),
                (row.get("media_id") or "").strip(),
            )
            if media_key in self.seen_media_keys:
                return
            self._process_music_album_row(row)
            self.seen_media_keys.add(media_key)
            return

        library_media_type = (row.get("library_media_type") or "").strip().lower()
        typed_item = None
        if _has_typed_address(row) and not row.get("manual_play_data"):
            typed_item = self._restore_row_item(
                row,
                media_type,
                library_media_type,
                int(row["season_number"]) if row.get("season_number") else None,
                int(row["episode_number"]) if row.get("episode_number") else None,
            )
            if typed_item is None:
                return
        if media_type == MediaTypes.EPISODE.value:
            from app.services.episode_evidence import restore_legacy_episode

            restore_legacy_episode(self.user, row)
        row["media_type"] = media_type
        normalized_status = _normalize_status(row.get("status"))
        if normalized_status is not None:
            # An exported blank means the media has no tracking status (a
            # rating-only row); store a real NULL, not an empty string.
            row["status"] = normalized_status or None

        season_number = (
            int(row["season_number"]) if row["season_number"] != "" else None
        )
        episode_number = (
            int(row["episode_number"]) if row["episode_number"] != "" else None
        )
        # A rewatch of the same item is exported as another row sharing the
        # same media_id/season/episode, distinguished only by its watch date
        # (issue #1183) - so the watch date has to be part of the dedup key,
        # or every repeat watch after the first collapses into it.
        progressed_at = row.get("progressed_at") or row.get("end_date")
        watch_instance = parse_datetime(progressed_at) if progressed_at else None
        if watch_instance is not None and timezone.is_naive(watch_instance):
            watch_instance = timezone.make_aware(watch_instance)
        if watch_instance is None:
            watch_instance = progressed_at
        portable_tracker = (
            playback_portable.archive_uuid(row.get("portable_tracker_id"))
            if media_type == "movie"
            else None
        )
        payload = playback_portable.validated_payload(
            _parse_json_dict(row.get("manual_play_data"))
        )
        if row.get("manual_play_data") and (
            not payload or payload["model"] != media_type
        ):
            self.warnings.append("Skipped a malformed manual watch receipt.")
            return
        portable_key = portable_tracker or (payload and payload["play_key"])
        media_key = (
            media_type,
            row["source"],
            row["media_id"],
            library_media_type,
            season_number,
            episode_number,
            portable_key or watch_instance,
        )
        if media_key in self.seen_media_keys:
            return

        if row["progress"] == "":
            row["progress"] = 0

        overwrite_key = _overwrite_key(media_type, row["source"], row["media_id"])
        parent_type = overwrite_key[0]
        mode = "new" if overwrite_key in self._blocked_media_overwrites else self.mode

        exact_season = None
        exact_item = typed_item
        if payload:
            physical = playback_portable.existing_portable_identity(self.user, payload["physical"])
            if physical is None or not physical.item_id:
                return
            exact_item = physical.item
            if media_type == "episode":
                from app.services.identity_watches import (
                    IdentityWatchError,
                    season_for_address,
                )

                try:
                    exact_season = season_for_address(self.user, exact_item)
                except IdentityWatchError:
                    return

        if exact_item is None and _private_video(row, media_type):
            exact_item = self._restore_row_item(
                row, media_type, library_media_type, season_number, episode_number
            )
            if exact_item is None:
                return
        typed_overwrite = typed_item is not None and mode == "overwrite"
        should_process = (
            bool(payload)
            or typed_overwrite
            or helpers.should_process_media(
                self.existing_media,
                self.to_delete,
                parent_type,
                row["source"],
                row["media_id"],
                mode,
            )
        )
        if (
            mode == "overwrite"
            and not typed_overwrite
            and overwrite_key in self._overwrite_wiped_media_keys
        ):
            self.to_delete[parent_type][row["source"]].discard(row["media_id"])
        if (
            not should_process
            and mode == "new"
            and media_type
            in (
                MediaTypes.SEASON.value,
                MediaTypes.EPISODE.value,
            )
        ):
            # The parent show already existing shouldn't block a season/episode
            # it doesn't have yet - check this row's own granularity instead.
            child_key = (
                (row["media_id"], season_number)
                if media_type == MediaTypes.SEASON.value
                else (row["media_id"], season_number, episode_number)
            )
            should_process = (
                child_key not in self.existing_children[media_type][row["source"]]
            )
        if not should_process and not (mode == "new" and portable_key):
            return

        item = exact_item or self._restore_row_item(
            row,
            media_type,
            library_media_type,
            season_number,
            episode_number,
        )
        if item is None:
            return
        if mode == "new" and portable_tracker:
            if playback_portable.find_tracker(self.user, portable_tracker, item):
                return
            if app.models.Movie.objects.filter(
                user=self.user, portable_tracker_id=portable_tracker
            ).exists():
                self.warnings.append(
                    "Skipped a movie tracker whose archive key belongs to another physical title."
                )
                return
        if payload and playback_portable.original_entry(self.user, payload, item):
            return
        model = apps.get_model(app_label="app", model_name=media_type)
        instance = model(item=item)
        if portable_tracker:
            instance.portable_tracker_id = portable_tracker
        if payload:
            instance.portable_play_id = payload["play_key"]
            for field, value in (
                playback_portable.confirmed_selections(self.user, payload) or {}
            ).items():
                setattr(instance, field, value)
            if exact_season:
                instance.related_season = exact_season
        if media_type != MediaTypes.EPISODE.value:  # episode has no user field
            instance.user = self.user

        row["item"] = item
        form = app_forms.get_form_class(media_type)(
            row,
            instance=instance,
        )

        if form.is_valid():
            if (
                typed_overwrite
                and item.pk not in self._wiped_typed_overwrites[media_type]
            ):
                self._typed_overwrites[media_type].add(item.pk)
            self.seen_media_keys.add(media_key)
            if isinstance(watch_instance, datetime.datetime):
                form.instance._history_date = watch_instance
            if media_type in (MediaTypes.TV.value, MediaTypes.SEASON.value):
                status_value = row.get("status")
                if status_value:
                    self.status_overrides[media_type][item.pk] = status_value
            # Keep the backup's rating time; otherwise the insert stamps "now".
            scored_at = parse_datetime(row.get("scored_at") or "")
            # A cleared rating keeps its time too, so the removal survives.
            if scored_at:
                form.instance.scored_at = scored_at
            dates = {
                "created_at": _backup_datetime(row.get("created_at")),
                # Without a Last Played column the watch date is the best record.
                "progressed_at": watch_instance
                if isinstance(watch_instance, datetime.datetime)
                else None,
            }
            concrete = {field.name for field in form.instance._meta.concrete_fields}
            form.instance._backup_dates = {
                field: value
                for field, value in dates.items()
                if value and field in concrete
            }
            self.bulk_media[media_type].append(form.instance)
        else:
            error_msg = f"{row['title']} ({media_type}): {form.errors.as_json()}"
            self.warnings.append(error_msg)
            logger.error(
                "Yamtrack import validation failed media_type=%s error_fields=%s",
                media_type,
                mapping_keys(form.errors),
            )

    def _process_list_row(self, row):
        """Process a list definition row."""
        list_uid = (row.get("list_uid") or "").strip()
        list_name = (row.get("list_name") or "").strip()
        if not list_name:
            self.warnings.append("Skipping list row without a name.")
            return

        list_source = (row.get("list_source") or "local").strip() or "local"
        list_source_id = (row.get("list_source_id") or "").strip()
        list_visibility = (row.get("list_visibility") or "private").strip() or "private"
        list_description = row.get("list_description") or ""
        list_allow_recommendations = _parse_bool(row.get("list_allow_recommendations"))
        list_include_notes = _parse_bool(row.get("list_include_notes"))
        list_tags = _parse_tags(row.get("list_tags"))
        list_is_smart = _parse_bool(row.get("list_is_smart"))
        list_smart_media_types = _parse_tags(row.get("list_smart_media_types"))
        list_smart_excluded_media_types = _parse_tags(
            row.get("list_smart_excluded_media_types")
        )
        list_smart_filters = _parse_json_dict(row.get("list_smart_filters"))

        existing = None
        if list_source_id:
            existing = CustomList.objects.filter(
                owner=self.user,
                source=list_source,
                source_id=list_source_id,
            ).first()
        if not existing:
            existing = CustomList.objects.filter(
                owner=self.user, name=list_name
            ).first()

        seen_key = list_uid or list_name
        already_seen = bool(seen_key and seen_key in self.list_map)

        if existing:
            if self.mode == "overwrite":
                existing.description = list_description
                existing.tags = list_tags
                existing.visibility = list_visibility
                existing.allow_recommendations = list_allow_recommendations
                existing.include_notes = (
                    list_include_notes if list_visibility == "public" else False
                )
                existing.source = list_source
                existing.source_id = list_source_id
                existing.is_smart = list_is_smart
                existing.smart_media_types = list_smart_media_types
                existing.smart_excluded_media_types = list_smart_excluded_media_types
                existing.smart_filters = list_smart_filters
                existing.save(
                    update_fields=[
                        "description",
                        "tags",
                        "visibility",
                        "allow_recommendations",
                        "include_notes",
                        "source",
                        "source_id",
                        "is_smart",
                        "smart_media_types",
                        "smart_excluded_media_types",
                        "smart_filters",
                    ],
                )
                if (
                    not already_seen
                    and ("list_uid", list_uid) not in self._blocked_list_overwrites
                    and ("list_name", list_name) not in self._blocked_list_overwrites
                ):
                    retained = self._private_list_items.get(
                        ("list_uid", list_uid), set()
                    ) | self._private_list_items.get(("list_name", list_name), set())
                    CustomListItem.objects.filter(custom_list=existing).exclude(
                        item_id__in=retained
                    ).delete()
            custom_list = existing
        else:
            custom_list = CustomList.objects.create(
                name=list_name,
                description=list_description,
                tags=list_tags,
                visibility=list_visibility,
                allow_recommendations=list_allow_recommendations,
                include_notes=(
                    list_include_notes if list_visibility == "public" else False
                ),
                source=list_source,
                source_id=list_source_id,
                is_smart=list_is_smart,
                smart_media_types=list_smart_media_types,
                smart_excluded_media_types=list_smart_excluded_media_types,
                smart_filters=list_smart_filters,
                owner=self.user,
            )

        if custom_list.is_smart:
            self.smart_lists.append(custom_list)

        if list_uid:
            self.list_map[list_uid] = custom_list
        else:
            self.list_map[list_name] = custom_list

    def _process_list_item_row(self, row):
        """Process a list item row without creating tracked media."""
        list_uid = (row.get("list_uid") or "").strip()
        list_name = (row.get("list_name") or "").strip()

        custom_list = None
        if list_uid:
            custom_list = self.list_map.get(list_uid)
        typed = _has_typed_address(row)
        if typed and custom_list and custom_list.name != list_name:
            custom_list = None
        if typed and not custom_list and list_name:
            candidates = list(
                CustomList.objects.filter(owner=self.user, name=list_name)[:2]
            )
            if len(candidates) > 1:
                self._retain_catalog_row(row)
                return
            if candidates:
                custom_list = candidates[0]
        elif not custom_list and list_name:
            custom_list = (
                self.list_map.get(list_name)
                or CustomList.objects.filter(
                    owner=self.user,
                    name=list_name,
                ).first()
            )
        if not custom_list and list_name:
            custom_list = CustomList.objects.create(
                name=list_name,
                owner=self.user,
            )
            if list_uid:
                self.list_map[list_uid] = custom_list
            else:
                self.list_map[list_name] = custom_list
        if not custom_list:
            if typed:
                self._retain_catalog_row(row)
                return
            self.warnings.append("Skipping list item row without a list reference.")
            return

        media_type = row.get("media_type") or ""
        if not media_type:
            self.warnings.append(
                f"Skipping list item without media_type for list {custom_list.name}."
            )
            return

        library_media_type = (row.get("library_media_type") or "").strip().lower()

        season_number = (
            int(row["season_number"]) if row.get("season_number") else None
        )
        episode_number = (
            int(row["episode_number"]) if row.get("episode_number") else None
        )

        item = self._restore_row_item(row, media_type, library_media_type, season_number, episode_number)
        if item is None:
            return

        list_item, created = CustomListItem.objects.get_or_create(
            custom_list=custom_list,
            item=item,
            defaults={"added_by": self.user},
        )
        list_item_date = row.get("list_item_date_added")
        if (created or self.mode == "overwrite") and list_item_date:
            parsed_date = parse_datetime(list_item_date)
            if parsed_date:
                CustomListItem.objects.filter(pk=list_item.pk).update(
                    date_added=parsed_date,
                )

    @staticmethod
    def _typed_identities():
        return FloppyIdentity.objects.select_related("item__episode_order__show").defer(
            *helpers.PRELOAD_DEFERRED_ITEM_FIELDS,
            "item__episode_order__show__watch_providers",
        )

    def _preload_typed_identities(self, rows):
        identifiers = {
            key
            for row in rows
            if row.get("floppy_id")
            and (key := playback_portable.archive_uuid(row["floppy_id"]))
        }
        self._identity_cache = self._typed_identities().in_bulk(identifiers)

    def _match_typed_item(self, row, media_type, library_type, season, episode):
        identifier = playback_portable.archive_uuid(row.get("floppy_id"))
        kind = row.get("floppy_kind")
        source = row.get("source")
        media_id = row.get("media_id")
        if (
            identifier is None
            or kind not in _TYPED_VIDEO_KINDS.get(media_type, ())
            or source not in Sources.values
            or not media_id
        ):
            return None

        coordinates = {
            "kind": kind,
            "source": source,
            "media_type": media_type,
            "library_media_type": library_type or media_type,
            "season_number": season,
            "episode_number": episode,
        }
        native_id = row.get("provider_episode_id") or ""
        if native_id and (
            media_type != "episode" or len(native_id) > MAX_PROVIDER_EPISODE_ID_LENGTH
        ):
            return None
        order = _parse_json_dict(row.get("episode_order_data"))
        if row.get("episode_order_data") and not order:
            return None
        known = (
            self._identity_cache.get(identifier)
            if self._identity_cache is not None
            else self._typed_identities().filter(pk=identifier).first()
        )
        if known is not None:
            if (
                _typed_address_matches(known, coordinates, media_id, order)
                and native_id
                in {known.provider_episode_id, known.item.provider_episode_id}
                and can_view_identity(known, self.user)
            ):
                return known.item
            return None

        if order:
            lookup = {
                "order_key": order.get("key"),
                "order_revision": order.get("revision"),
                "order_series_id": order.get("series_id"),
            }
            if not all(isinstance(value, str) and value for value in lookup.values()):
                return None
        elif not _is_resolvable_media_id(row, media_type):
            return None
        else:
            lookup = {"media_id": media_id}
        candidates = list(self._typed_identities().filter(**coordinates, **lookup)[:2])
        if candidates:
            identity = candidates[0]
            if (
                len(candidates) != 1
                or not _typed_address_matches(identity, coordinates, media_id, order)
                or (
                    identity.item_id not in self._created_private_items
                    and not can_view_identity(identity, self.user)
                )
            ):
                return None
            current_native = identity.item.provider_episode_id
            if native_id != current_native and (
                current_native
                or identity.provider_episode_id
                or not native_id
                or not playback_portable.matches_catalog_native_claim(
                    self.user, identity, identifier, native_id
                )
            ):
                return None
            return identity.item

        if order or not row.get("title"):
            return None
        return _NEW_CATALOG_ITEM

    def _restore_row_item(self, row, media_type, library_type, season, episode):
        if _has_typed_address(row):
            item = self._match_typed_item(
                row, media_type, library_type, season, episode
            )
            if item is _NEW_CATALOG_ITEM:
                item = self._resolve_item(
                    row, media_type, library_type, season, episode, require_new=True
                )
                if item is not None and (native_id := row.get("provider_episode_id")):
                    playback_portable.matches_catalog_native_claim(
                        self.user,
                        item.floppy_identity,
                        playback_portable.archive_uuid(row["floppy_id"]),
                        native_id,
                        remember=True,
                    )
            if item is not None:
                self._apply_item_tags(item, row.get("item_tags"))
            else:
                self._retain_catalog_row(row)
            if item is None and _private_video(row, media_type):
                self.warnings.append(
                    "Skipped a private source without an accessible catalog address."
                )
            return item

        private_video = _private_video(row, media_type)
        invalid_id = self._discard_unresolvable_media_id(row, media_type)
        needs_metadata = (
            invalid_id
            or not row.get("media_id")
            or not row.get("title")
            or not row.get("image")
        )
        item = None
        if row.get("episode_order_data"):
            data = _parse_json_dict(row["episode_order_data"])
            show = data.get("show")
            if isinstance(show, dict):
                item = (
                    app.models.Item.objects.filter(
                        episode_order__provider=data.get("provider"),
                        episode_order__series_id=data.get("series_id"),
                        episode_order__key=data.get("key"),
                        episode_order__revision=data.get("revision"),
                        episode_order__show__source=show.get("source"),
                        episode_order__show__media_id=show.get("media_id"),
                        episode_order__show__library_media_type=show.get(
                            "library_media_type"
                        ),
                        source=row["source"],
                        media_type=media_type,
                        library_media_type=stored_bucket(media_type, library_type),
                        season_number=season,
                        episode_number=episode,
                    )
                    .select_related("floppy_identity")
                    .first()
                )
            if item is None:
                self.warnings.append(
                    "Skipped tracking in an unavailable episode order."
                )
                return None
        elif (
            (needs_metadata or private_video) and not invalid_id and row.get("media_id")
        ):
            item = (
                app.models.Item.objects.filter(
                    source=row["source"],
                    media_id=row["media_id"],
                    media_type=media_type,
                    library_media_type=stored_bucket(media_type, library_type),
                    season_number=season,
                    episode_number=episode,
                    episode_order__isnull=True,
                )
                .select_related("floppy_identity")
                .first()
            )
        if item:
            if private_video and not self._can_restore_private_item(item):
                return None
            self._apply_item_tags(item, row.get("item_tags"))
            return item
        if needs_metadata and not self._handle_missing_metadata(
            row, media_type, season, episode
        ):
            return None
        return self._resolve_item(
            row, media_type, library_type, season, episode, check_private=private_video
        )

    def _retain_catalog_row(self, row):
        if playback_portable.retain_catalog_row(self.user, row):
            self.warnings.append(
                "Kept an unresolved catalog row in your private archive."
            )
        else:
            self.warnings.append(
                "Skipped an unresolved catalog row that could not be archived."
            )

    def _resolve_item(
        self,
        row,
        media_type,
        library_media_type,
        season_number,
        episode_number,
        *,
        check_private=False,
        require_new=False,
    ):
        """Reuse shared metadata without letting a user's CSV overwrite it."""
        cached = self._item_cache.get(
            (
                row["media_id"],
                row["source"],
                media_type,
                library_media_type or media_type,
                season_number,
                episode_number,
            ),
        )
        if cached is not None and not require_new:
            self._apply_item_tags(cached, row.get("item_tags"))
            return cached
        item_lookup = {
            "media_id": row["media_id"],
            "source": row["source"],
            "media_type": media_type,
            "library_media_type": library_media_type,
            "season_number": season_number,
            "episode_number": episode_number,
        }
        try:
            item, created = helpers.retry_on_lock(
                lambda: app.models.Item.objects.get_or_create(
                    **item_lookup,
                    defaults={"title": row["title"], "image": row.get("image") or ""},
                ),
            )
        except IntegrityError as exc:
            item = _find_item_after_integrity_error(item_lookup, exc)
            created = False
        if require_new:
            if not created:
                return None
            self._created_private_items.add(item.pk)
            return item
        if check_private:
            if created:
                self._created_private_items.add(item.pk)
            elif not self._can_restore_private_item(item):
                return None
        self._apply_item_tags(item, row.get("item_tags"))
        return item

    def _can_restore_private_item(self, item):
        identity = getattr(item, "floppy_identity", None)
        if item.pk in self._created_private_items or (identity and can_view_identity(identity, self.user)):
            return True
        self.warnings.append("Skipped a private source without an accessible catalog address.")
        return False

    def _apply_item_tags(self, item, raw_tags):
        """Get-or-create Tag/ItemTag rows for this item from the CSV item_tags column."""
        for raw_tag in _parse_tags(raw_tags):
            if isinstance(raw_tag, dict):
                # The reserved Favorites tag: restore the user's own one, not a
                # tag that merely shares its display name.
                if raw_tag.get("kind") == Tag.Kind.FAVORITES:
                    ItemTag.objects.get_or_create(
                        tag=favorites.ensure_favorite_tag(self.user),
                        item=item,
                    )
                    continue
                name = str(raw_tag.get("name") or "").strip()
            else:
                name = str(raw_tag).strip()
            if not name:
                continue
            tag = Tag.objects.filter(user=self.user, name__iexact=name).first()
            if tag is None:
                tag = Tag.objects.create(user=self.user, name=name)
            ItemTag.objects.get_or_create(tag=tag, item=item)

    def _process_collection_schema_row(self, row):
        """Rebuild the exported custom-field schema for the importing user.

        Field ids are per-user and never portable, so the export addresses
        fields by group name plus label and this remaps them onto the
        destination user's own rows, reusing anything compatible that
        already exists rather than duplicating it.
        """
        raw = (row.get("collection_custom_fields") or "").strip()
        if not raw:
            return
        try:
            schema = json.loads(raw)
        except ValueError:
            self.warnings.append("Skipping unreadable collection field schema.")
            return

        for raw_group in schema.get("groups") or []:
            group_name = (raw_group.get("name") or "").strip()
            if not group_name:
                continue
            group, _ = CollectionFieldGroup.objects.get_or_create(
                user=self.user,
                name=group_name,
                defaults={"position": raw_group.get("position") or 0},
            )
            for raw_field in raw_group.get("fields") or []:
                field = self._resolve_schema_field(group, raw_field)
                if field is None:
                    continue
                uid = raw_field.get("uid")
                if uid:
                    self._collection_field_by_uid[uid] = field
                    self.collection_field_resolver.register(uid, field)
                self._record_schema_sources(field, raw_field)

    def _resolve_schema_field(self, group, raw_field):
        """Return the destination field for one exported field definition."""
        label = (raw_field.get("label") or "").strip()
        if not label:
            return None

        target = normalize_field_label(label)
        for candidate in CollectionField.objects.filter(group__user=self.user):
            if normalize_field_label(candidate.label) == target:
                # An existing field keeps its own type and options; only the
                # media types it covers are widened.
                missing = [
                    media_type
                    for media_type in raw_field.get("media_types") or []
                    if media_type not in candidate.media_types
                ]
                if missing:
                    candidate.media_types = [*candidate.media_types, *missing]
                    candidate.save(update_fields=["media_types", "updated_at"])
                return candidate

        field_type = raw_field.get("field_type")
        if field_type not in CollectionFieldType.values:
            field_type = CollectionFieldType.TEXT
        return CollectionField.objects.create(
            group=group,
            label=label[:100],
            field_type=field_type,
            options=raw_field.get("options") or [],
            media_types=raw_field.get("media_types") or [],
            position=raw_field.get("position") or 0,
        )

    def _record_schema_sources(self, field, raw_field):
        """Carry source-to-field mappings across into the destination user."""
        for raw_source in raw_field.get("sources") or []:
            source = (raw_source.get("source") or "").strip()
            source_key = (raw_source.get("source_key") or "").strip()
            if not source or not source_key:
                continue
            CollectionFieldSource.objects.update_or_create(
                user=self.user,
                source=source[:32],
                source_key=source_key[:200],
                defaults={
                    "source_label": (raw_source.get("source_label") or "")[:200],
                    "field": field,
                    "created_field": bool(raw_source.get("created_field")),
                },
            )

    def _collection_custom_values(self, row, media_type):
        """Return custom_field_values for a collection row, remapped by uid."""
        raw = (row.get("collection_custom_fields") or "").strip()
        if not raw:
            return {}
        try:
            portable = json.loads(raw)
        except ValueError:
            self.warnings.append(
                f"{row.get('title', '')}: unreadable custom field values, skipped.",
            )
            return {}
        if not isinstance(portable, dict):
            return {}

        unknown = [uid for uid in portable if uid not in self._collection_field_by_uid]
        if unknown:
            # A value whose definition never arrived (partial export, or a
            # field deleted before the export ran). Resolve it like any other
            # unmapped source column rather than dropping it.
            self.collection_field_resolver.prepare(
                [
                    ImportColumn(
                        key=uid,
                        label=str(uid).split("\u001f")[-1] or "Imported field",
                        values=[portable[uid]],
                        media_types=[media_type],
                    )
                    for uid in unknown
                ],
            )

        return self.collection_field_resolver.build_values(portable, media_type)

    def _link_collection_source(self, entry, row):
        """Recreate the source identity an exported copy carried."""
        raw = (row.get("collection_source_identity") or "").strip()
        if not raw:
            return
        try:
            identity = json.loads(raw)
        except ValueError:
            return
        source = (identity.get("source") or "").strip()
        record_id = (identity.get("record_id") or "").strip()
        if not source or not record_id:
            return
        CollectionEntrySource.objects.update_or_create(
            user=self.user,
            source=source[:32],
            source_record_id=record_id[:200],
            occurrence=identity.get("occurrence") or 0,
            defaults={
                "derived_identity": bool(identity.get("derived")),
                "entry": entry,
            },
        )

    def _process_collection_row(self, row):
        """Process a collection (owned media) row from the CSV file."""
        if not media_types.selected((row.get("media_type") or "").strip().lower()):
            return
        media_type = (row.get("media_type") or "").strip().lower()
        if not media_type:
            self.warnings.append("Skipping collection row without media_type.")
            return

        row["media_type"] = media_type
        library_media_type = (row.get("library_media_type") or "").strip().lower()

        season_number = int(row["season_number"]) if row.get("season_number") else None
        episode_number = (
            int(row["episode_number"]) if row.get("episode_number") else None
        )

        item = self._restore_row_item(row, media_type, library_media_type, season_number, episode_number)
        if item is None:
            return

        entry_fields = {
            "media_type": (row.get("collection_format") or "").strip(),
            "resolution": (row.get("collection_resolution") or "").strip(),
            "hdr": (row.get("collection_hdr") or "").strip(),
            "is_3d": _parse_bool(row.get("collection_is_3d")),
            "audio_codec": (row.get("collection_audio_codec") or "").strip(),
            "audio_channels": (row.get("collection_audio_channels") or "").strip(),
        }
        bitrate_raw = (row.get("collection_bitrate") or "").strip()
        try:
            entry_fields["bitrate"] = int(bitrate_raw) if bitrate_raw else None
        except ValueError:
            self.warnings.append(
                f"{row.get('title', row['media_id'])}: invalid collection "
                f"bitrate {bitrate_raw!r}, ignoring.",
            )
            entry_fields["bitrate"] = None

        entry_fields["purchase_location"] = (
            row.get("collection_purchase_location") or ""
        ).strip()
        price_raw = (row.get("collection_purchase_price") or "").strip()
        try:
            entry_fields["purchase_price"] = Decimal(price_raw) if price_raw else None
        except InvalidOperation:
            self.warnings.append(
                f"{row.get('title', row['media_id'])}: invalid collection "
                f"price {price_raw!r}, ignoring.",
            )
            entry_fields["purchase_price"] = None

        custom_values = self._collection_custom_values(row, item.media_type)
        entry_fields["image"] = _restorable_cover(row.get("collection_cover"))

        existing = CollectionEntry.objects.filter(user=self.user, item=item)
        if self.mode == "overwrite":
            if item.id not in self._collection_overwritten_item_ids:
                existing.delete()
                self._collection_overwritten_item_ids.add(item.id)
        elif any(
            all(getattr(entry, field) == value for field, value in entry_fields.items())
            for entry in existing
        ):
            # "new" mode: an identical copy already exists, skip.
            return

        entry = helpers.retry_on_lock(
            lambda: CollectionEntry.objects.create(
                user=self.user,
                item=item,
                custom_field_values=custom_values,
                **entry_fields,
            ),
        )
        self._link_collection_source(entry, row)

        collected_at = parse_datetime(
            (row.get("collection_collected_at") or "").strip(),
        )
        if collected_at:
            # collected_at is auto_now_add, so it must be set post-create.
            CollectionEntry.objects.filter(id=entry.id).update(
                collected_at=collected_at,
            )

        self.collection_count += 1

    def _process_wanted_copy_row(self, row):
        """Restore a wanted volume without adding it to the collection."""
        media_type = (row.get("media_type") or "").strip().lower()
        if not media_type or not media_types.selected(media_type):
            return
        row["media_type"] = media_type
        item = self._restore_row_item(
            row,
            media_type,
            (row.get("library_media_type") or "").strip().lower(),
            int(row["season_number"]) if row.get("season_number") else None,
            int(row["episode_number"]) if row.get("episode_number") else None,
        )
        if item is None:
            return
        fields = {
            "media_type": (row.get("collection_format") or "").strip()[:20],
            "image": _restorable_cover(row.get("collection_cover")),
            "custom_field_values": self._collection_custom_values(row, item.media_type),
        }
        existing = WantedCopy.objects.filter(
            user=self.user, item=item, acquired_entry__isnull=True
        )
        if any(
            all(getattr(copy, name) == value for name, value in fields.items())
            for copy in existing
        ):
            return
        WantedCopy.objects.create(user=self.user, item=item, **fields)

    def _discard_unresolvable_media_id(self, row, media_type):
        """Clear a provider media_id that cannot match its provider's format.

        Returns True when an id was discarded, so the caller resolves the row
        by title instead of persisting an item that can never fetch metadata.
        """
        if _is_resolvable_media_id(row, media_type):
            return False
        logger.warning(
            "Yamtrack import discarding unresolvable media_id=%s for %r; "
            "resolving by title",
            row.get("media_id"),
            row.get("title"),
        )
        row["media_id"] = ""
        return True

    def _handle_missing_metadata(self, row, media_type, season_number, episode_number):
        """Handle missing metadata by fetching from provider.

        Returns False when the row cannot be resolved and should be skipped.
        """
        if row["source"] == Sources.MANUAL.value and row["image"] == "":
            row["image"] = settings.IMG_NONE
            return True

        if row.get("media_id", "") != "":
            metadata = services.get_media_metadata(
                media_type,
                row["media_id"],
                row["source"],
                [season_number],
                episode_number,
            )
            row["title"] = metadata["title"]
            row["image"] = metadata["image"]
            return True

        if row.get("title", "") != "":
            source = row.get("source", "")
            if source == "":
                source = config.get_default_source_name(media_type).value

            metadata = services.search(
                media_type,
                row["title"],
                1,
                source,
            )

            results = metadata.get("results") or []
            if not results:
                self.warnings.append(
                    f"Could not resolve {row['title']} ({media_type}) by title; "
                    "skipping.",
                )
                return False

            first_result = results[0]
            row["title"] = first_result["title"]
            row["source"] = first_result["source"]
            row["media_id"] = first_result["media_id"]
            row["media_type"] = media_type
            row["image"] = first_result["image"]

            logger.info(
                "Resolved missing metadata for Yamtrack import row from %s",
                source,
            )
            return True

        msg = f"Missing metadata for: {row}"
        raise MediaImportError(msg)

    def _create_artist_from_musicbrainz(self, musicbrainz_id, fallback_name):
        """Fetch and create an Artist from MusicBrainz, syncing its discography."""
        from app.providers import musicbrainz
        from app.services.music import sync_artist_discography

        try:
            artist_data = musicbrainz.get_artist(musicbrainz_id)
        except Exception:
            logger.exception(
                "Failed to fetch artist %s from MusicBrainz during import",
                musicbrainz_id,
            )
            return None
        if not artist_data:
            return None

        artist = Artist.objects.create(
            name=artist_data.get("name") or fallback_name or "Unknown Artist",
            sort_name=artist_data.get("sort_name", ""),
            musicbrainz_id=musicbrainz_id,
            country=artist_data.get("country", "") or "",
            genres=[
                genre.get("name")
                for genre in artist_data.get("genres", [])
                if genre.get("name")
            ],
        )
        try:
            sync_artist_discography(artist)
        except Exception:
            logger.exception(
                "Failed to sync discography for artist %s during import",
                artist.name,
            )
        return artist

    def _create_album_from_musicbrainz(self, release_group_id, fallback_title):
        """Fetch and create an Album (and its Artist, if needed) from MusicBrainz."""
        from app.providers import musicbrainz

        try:
            release_id = musicbrainz.get_release_for_group(release_group_id)
            release_data = (
                musicbrainz.get_release(release_id, skip_cover_art=True)
                if release_id
                else None
            )
        except Exception:
            logger.exception(
                "Failed to fetch release for group %s from MusicBrainz during import",
                release_group_id,
            )
            return None
        if not release_data:
            return None

        artist = None
        artist_id = release_data.get("artist_id")
        artist_name = release_data.get("artist_name")
        if artist_id:
            artist = Artist.objects.filter(musicbrainz_id=artist_id).first()
            if artist is None:
                artist = self._create_artist_from_musicbrainz(
                    artist_id, artist_name or ""
                )
        if artist is None and artist_name:
            artist = Artist.objects.filter(name=artist_name).first()
            if artist is None:
                artist = Artist.objects.create(name=artist_name)
        if artist is None:
            return None

        # sync_artist_discography (triggered above) may have already created
        # this album via its release-group; reuse it instead of duplicating.
        album = Album.objects.filter(
            artist=artist,
            musicbrainz_release_group_id=release_group_id,
        ).first()
        if album:
            return album

        return Album.objects.create(
            title=release_data.get("title") or fallback_title or "Unknown Album",
            artist=artist,
            musicbrainz_release_id=release_id,
            musicbrainz_release_group_id=release_group_id,
        )

    def _restore_tracker_date_added(self, tracker, row):
        """Put the backup's Date Added back on a followed artist or album."""
        created_at = _backup_datetime(row.get("created_at"))
        if created_at:
            type(tracker).objects.filter(pk=tracker.pk).update(created_at=created_at)

    def _process_music_artist_row(self, row):
        """Process a music_artist tracker row from the CSV."""
        musicbrainz_id = (row.get("media_id") or "").strip()
        if not musicbrainz_id:
            self.warnings.append("Skipping music_artist row with empty media_id.")
            return

        artist = Artist.objects.filter(musicbrainz_id=musicbrainz_id).first()
        if artist is None:
            artist = self._create_artist_from_musicbrainz(
                musicbrainz_id, row.get("title") or ""
            )
        if artist is None:
            self.warnings.append(
                f"Skipping music_artist row: could not fetch artist musicbrainz_id={musicbrainz_id}."
            )
            return

        score_raw = row.get("score") or ""
        try:
            score = Decimal(score_raw) if score_raw != "" else None
        except InvalidOperation:
            score = None

        normalized_status = (
            _normalize_status(row.get("status")) or Status.IN_PROGRESS.value
        )
        tracker_defaults = {
            "status": normalized_status,
            "score": score,
            "notes": row.get("notes") or "",
            "start_date": parse_datetime(row.get("start_date") or "")
            if row.get("start_date")
            else None,
            "end_date": parse_datetime(row.get("end_date") or "")
            if row.get("end_date")
            else None,
        }

        if self.mode == "overwrite":
            tracker, _ = ArtistTracker.objects.update_or_create(
                user=self.user,
                artist=artist,
                defaults=tracker_defaults,
            )
            self._restore_tracker_date_added(tracker, row)
        else:
            tracker, created = ArtistTracker.objects.get_or_create(
                user=self.user,
                artist=artist,
                defaults=tracker_defaults,
            )
            if created:
                self._restore_tracker_date_added(tracker, row)

        self.music_tracker_counts["music_artist"] += 1

    def _process_music_album_row(self, row):
        """Process a music_album tracker row from the CSV."""
        release_group_id = (row.get("media_id") or "").strip()
        if not release_group_id:
            self.warnings.append("Skipping music_album row with empty media_id.")
            return

        album = Album.objects.filter(
            musicbrainz_release_group_id=release_group_id
        ).first()
        if album is None:
            album = self._create_album_from_musicbrainz(
                release_group_id, row.get("title") or ""
            )
        if album is None:
            self.warnings.append(
                f"Skipping music_album row: could not fetch release_group_id={release_group_id}."
            )
            return

        score_raw = row.get("score") or ""
        try:
            score = Decimal(score_raw) if score_raw != "" else None
        except InvalidOperation:
            score = None

        normalized_status = (
            _normalize_status(row.get("status")) or Status.IN_PROGRESS.value
        )
        tracker_defaults = {
            "status": normalized_status,
            "score": score,
            "notes": row.get("notes") or "",
            "start_date": parse_datetime(row.get("start_date") or "")
            if row.get("start_date")
            else None,
            "end_date": parse_datetime(row.get("end_date") or "")
            if row.get("end_date")
            else None,
        }

        if self.mode == "overwrite":
            tracker, _ = AlbumTracker.objects.update_or_create(
                user=self.user,
                album=album,
                defaults=tracker_defaults,
            )
            self._restore_tracker_date_added(tracker, row)
        else:
            tracker, created = AlbumTracker.objects.get_or_create(
                user=self.user,
                album=album,
                defaults=tracker_defaults,
            )
            if created:
                self._restore_tracker_date_added(tracker, row)

        self.music_tracker_counts["music_album"] += 1
