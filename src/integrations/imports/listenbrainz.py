"""Import listening history from a ListenBrainz data export.

ListenBrainz (Settings, Export data) produces a zip with one JSON-lines file per
month under `listens/<year>/<month>.jsonl`. A single `.jsonl` file or a `.json`
list of listens is accepted too. Listens are recorded through the same processor
as live ListenBrainz scrobbles, so both agree on what a play is.
"""

import json
import logging
import re
import zipfile

from django.utils.translation import gettext as _

from app.log_safety import exception_summary
from app.models import MediaTypes
from app.services import music_scrobble
from integrations import import_progress
from integrations.imports import helpers
from integrations.imports.helpers import MediaImportError
from integrations.webhooks.listenbrainz import ListenBrainzScrobbleProcessor

logger = logging.getLogger(__name__)

LISTENS_ENTRY = re.compile(r"(?:^|/)listens/(\d{4})/(\d{1,2})\.jsonl$")
# A listen is about 1 KB, so these allow millions of them while still refusing a
# zip bomb.
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
# A plain .json list is read whole, so it gets a smaller bound than the zip.
MAX_JSON_BYTES = 200 * 1024 * 1024
PROGRESS_EVERY = 100
# How many listens are recorded between cancellation checks.
STOP_CHECK_EVERY = 25


def importer(file, user, mode, *, should_stop=None):
    """Import a ListenBrainz export. Plays already recorded are skipped."""
    del mode  # Listens are plays: there is nothing to overwrite.
    return ListenBrainzImporter(file, user, should_stop).import_data()


class ListenBrainzImporter:
    """Record every listen in a ListenBrainz export."""

    def __init__(self, file, user, should_stop=None):
        """Store the upload and the importing user."""
        self.file = file
        self.user = user
        self.should_stop = should_stop
        self.processor = ListenBrainzScrobbleProcessor()
        self.unreadable = 0

    def import_data(self):
        """Record the listens and return the counts and warnings."""
        if not getattr(self.user, "music_enabled", False):
            raise MediaImportError(
                _("Turn on music tracking before importing ListenBrainz history.")
            )

        total = sum(1 for _listen in self._listens())
        if not total:
            raise MediaImportError(_("No listens were found in this file."))
        logger.info(
            "ListenBrainz import for user %s: %s listens", self.user.id, total
        )

        self.unreadable = 0
        plays = skipped = failed = 0
        tracks = set()
        for index, listen in enumerate(self._listens(), start=1):
            if index == 1 or index % PROGRESS_EVERY == 0 or index == total:
                import_progress.report(index, total, "Importing listens")
            if self.should_stop and index % STOP_CHECK_EVERY == 1 and self.should_stop():
                logger.info(
                    "ListenBrainz import for user %s cancelled at listen %s",
                    self.user.id,
                    index,
                )
                break
            try:
                event = self.processor.build_event(listen, self.user, fast_mode=True)
                if event is None or music_scrobble.is_duplicate_event(event):
                    skipped += 1
                    continue
                music = helpers.retry_on_lock(
                    lambda event=event: music_scrobble.record_music_playback(event)
                )
            except Exception as error:
                failed += 1
                logger.warning(
                    "ListenBrainz listen %s of %s failed: %s",
                    index,
                    total,
                    exception_summary(error),
                )
                continue
            if music is None:
                skipped += 1
                continue
            plays += 1
            tracks.add(music.item_id)

        if plays:
            self._enqueue_enrichment()

        warnings = []
        failed += self.unreadable
        if failed:
            warnings.append(
                _("%(count)s listens could not be imported.") % {"count": failed}
            )
        counts = {
            MediaTypes.MUSIC.value: plays,
            "music_unique_tracks": len(tracks),
            "skipped": skipped,
            "failed": failed,
        }
        logger.info(
            "ListenBrainz import for user %s: %s plays, %s skipped, %s failed",
            self.user.id,
            plays,
            skipped,
            failed,
        )
        return counts, "\n".join(warnings)

    def _enqueue_enrichment(self):
        """Fill artwork and genres afterwards; the import itself skips lookups."""
        from app.tasks import enrich_albums_task, enrich_music_library_task

        try:
            enrich_music_library_task.delay(self.user.id)
            enrich_albums_task.delay(self.user.id)
        except Exception as error:  # pragma: no cover - broker outage
            logger.warning(
                "Could not queue music enrichment after ListenBrainz import: %s",
                exception_summary(error),
            )

    def _listens(self):
        """Yield listen dicts oldest first, one at a time."""
        self.file.seek(0)
        is_zip = zipfile.is_zipfile(self.file)
        self.file.seek(0)
        if is_zip:
            yield from self._zip_listens()
            return

        start = self.file.read(4096).lstrip(b"\xef\xbb\xbf \t\r\n")
        self.file.seek(0)
        if start.startswith(b"{") and self._is_jsonl():
            yield from self._lines(self.file)
        elif start.startswith((b"[", b"{")):
            yield from self._json_listens()
        else:
            raise MediaImportError(
                _("This is not a ListenBrainz export. Upload the .zip, .jsonl or .json file.")
            )

    def _zip_listens(self):
        try:
            with zipfile.ZipFile(self.file) as archive:
                entries = []
                for info in archive.infolist():
                    match = LISTENS_ENTRY.search(info.filename)
                    if match:
                        entries.append((int(match[1]), int(match[2]), info))
                if not entries:
                    raise MediaImportError(
                        _("This zip has no ListenBrainz listens folder.")
                    )
                if sum(info.file_size for *_date, info in entries) > MAX_UNCOMPRESSED_BYTES:
                    raise MediaImportError(_("This export is too large to import."))
                for *_date, info in sorted(entries, key=lambda entry: entry[:2]):
                    with archive.open(info) as member:
                        yield from self._lines(member)
        except zipfile.BadZipFile as error:
            raise MediaImportError(_("This zip file is damaged.")) from error

    def _is_jsonl(self):
        """Return whether the first line is a whole listen on its own."""
        line = self.file.readline(MAX_LINE_BYTES)
        self.file.seek(0)
        try:
            first = json.loads(line.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        return isinstance(first, dict) and "listened_at" in first

    def _lines(self, stream):
        while line := stream.readline(MAX_LINE_BYTES):
            if not line.strip():
                continue
            try:
                listen = json.loads(line.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.unreadable += 1
                continue
            if isinstance(listen, dict):
                yield listen
            else:
                self.unreadable += 1

    def _json_listens(self):
        data = self.file.read(MAX_JSON_BYTES + 1)
        if len(data) > MAX_JSON_BYTES:
            raise MediaImportError(_("This export is too large to import."))
        try:
            payload = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise MediaImportError(_("This file is not valid JSON.")) from error
        # The API wraps listens as {"payload": {"listens": [...]}}.
        if isinstance(payload, dict):
            payload = payload.get("payload", payload).get("listens")
        if not isinstance(payload, list):
            raise MediaImportError(_("No listens were found in this file."))

        def listened_at(listen):
            try:
                return float(listen.get("listened_at") or 0)
            except (TypeError, ValueError):
                return 0

        listens = [listen for listen in payload if isinstance(listen, dict)]
        yield from sorted(listens, key=listened_at)
