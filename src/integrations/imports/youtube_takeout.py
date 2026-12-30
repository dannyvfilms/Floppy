"""Importer for YouTube watch history from Google Takeout.

Takeout writes watch history in JSON or HTML format.
Each entry is one view with a title, a watch URL, the channel and a UTC time.
It carries no video length, so completion cannot be inferred: every video in
the history counts as watched, which is what the history means.

Plays follow the same rule as the plays API: one per video and day, keyed
``youtube:<id>:<day>``, so importing twice or alongside a live client never
doubles a play.

Ads are not watches. Earlier imports did not skip them, so importing a file
again also removes the plays that came from entries it marks as ads.
"""

import gzip
import json
import logging
import re
import tarfile
import tempfile
import zipfile
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from itertools import batched
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlparse

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from app import history_cache
from app.helpers import has_real_image
from app.models import Item, MediaTypes, Sources, Status, Video, VideoPlay
from app.models.video import DeletedYouTubePlay
from app.services import video_format as video_format_service
from app.services.youtube_duration import profile_key, reconcile_days
from app.services.youtube_game_watch import invalidate_watch_summaries
from app.signals import (
    _handle_media_cache_change,
    _history_specs,
    batch_video_play_changes,
    importer_replacing_rows,
    suppress_media_change_side_effects,
)
from app.video_helpers import approved_thumbnail_url, set_channel_as_author
from integrations import import_progress, youtube_history_export
from integrations.imports.helpers import MediaImportError

logger = logging.getLogger(__name__)

VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
WATCHED_PREFIX = "Watched "
# Takeout writes several products into one history file.
YOUTUBE_HEADER = "YouTube"
# Takeout translates the file name; "Wiedergabeverlauf" is the German one.
HISTORY_FILE_PREFIXES = ("watch-history", "Wiedergabeverlauf")
MAX_TITLE_LENGTH = 255
MAX_CHANNEL_LENGTH = 255
PLAY_BATCH_SIZE = 500
MAX_HISTORY_FILE_BYTES = 512 * 1024 * 1024
MAX_TGZ_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_TGZ_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MAX_TGZ_MEMBERS = 10_000
TGZ_SPOOL_MEMORY_BYTES = 8 * 1024 * 1024
TGZ_READ_CHUNK_BYTES = 1024 * 1024
HTML_STREAM_CHUNK_SIZE = 64 * 1024


def video_id_from_url(url):
    """Return the 11 character video id in a watch, shorts or youtu.be URL."""
    try:
        parsed = urlparse(str(url or ""))
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    candidate = ""
    if host == "youtu.be":
        candidate = parsed.path.strip("/")
    elif host in ("youtube.com", "music.youtube.com"):
        parts = parsed.path.strip("/").split("/")
        if parts[0] == "watch":
            candidate = (parse_qs(parsed.query).get("v") or [""])[0]
        elif parts[0] in ("shorts", "live") and len(parts) > 1:
            candidate = parts[1]
    return candidate if VIDEO_ID_PATTERN.match(candidate) else ""


# Takeout HTML prints the viewer's local zone as an abbreviation or ``GMT+1``.
# Ambiguous abbreviations (IST, BST, CST outside the US) are read the US/UK way
# for CST and left out otherwise: an unknown zone is refused, never guessed.
ZONE_OFFSETS = {
    "UTC": "+0000",
    "GMT": "+0000",
    "WET": "+0000",
    "WEST": "+0100",
    "CET": "+0100",
    "CEST": "+0200",
    "MEZ": "+0100",  # German for CET
    "MESZ": "+0200",  # German for CEST
    "EET": "+0200",
    "EEST": "+0300",
    "MSK": "+0300",
    "HST": "-1000",
    "AKST": "-0900",
    "AKDT": "-0800",
    "PST": "-0800",
    "PDT": "-0700",
    "MST": "-0700",
    "MDT": "-0600",
    "CST": "-0600",
    "CDT": "-0500",
    "EST": "-0500",
    "EDT": "-0400",
    "AST": "-0400",
    "NST": "-0330",
    "NDT": "-0230",
    "JST": "+0900",
    "KST": "+0900",
    "HKT": "+0800",
    "SGT": "+0800",
    "AWST": "+0800",
    "ACST": "+0930",
    "ACDT": "+1030",
    "AEST": "+1000",
    "AEDT": "+1100",
    "NZST": "+1200",
    "NZDT": "+1300",
}
GMT_OFFSET = re.compile(r"^(?:UTC|GMT)([+-])(\d{1,2})(?::?(\d{2}))?$")
TIME_FORMATS = (
    "%b %d, %Y, %I:%M:%S %p %z",
    "%b %d, %Y, %H:%M:%S %z",
    "%d.%m.%Y, %H:%M:%S %z",  # German exports
)


def _zone_offset(zone):
    """Return ``+HHMM`` for a Takeout zone label, or ``""`` when unknown."""
    zone = zone.upper()
    if zone in ZONE_OFFSETS:
        return ZONE_OFFSETS[zone]
    match = GMT_OFFSET.match(zone)
    if match:
        sign, hours, minutes = match.groups()
        return f"{sign}{int(hours):02d}{minutes or '00'}"
    return ""


def parse_time(value):
    """Parse a Takeout ISO time (``2025-03-01T18:22:10.123Z``) into an aware datetime."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        # Takeout HTML uses U+202F or U+00A0 before AM/PM and between the parts.
        text = " ".join(text.replace("\u202f", " ").replace("\xa0", " ").split())
        date_text, separator, zone = text.rpartition(" ")
        offset = _zone_offset(zone) if separator else ""
        if not offset:
            return None
        for time_format in TIME_FORMATS:
            try:
                return datetime.strptime(  # noqa: DTZ007 - every format ends in %z
                    f"{date_text} {offset}", time_format
                )
            except ValueError:
                continue
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, UTC)
    return parsed


def clean_title(title):
    """Drop the ``Watched `` prefix Takeout puts on every English title."""
    text = str(title or "").strip()
    return text.removeprefix(WATCHED_PREFIX).strip()[:MAX_TITLE_LENGTH]


AD_DETAIL = "From Google Ads"


def _is_ad(details):
    """Whether Takeout's ``details`` say the entry is "From Google Ads"."""
    if isinstance(details, str):
        details = [details]
    for detail in details if isinstance(details, list) else []:
        name = detail.get("name") if isinstance(detail, dict) else detail
        if AD_DETAIL in " ".join(str(name or "").split()):
            return True
    return False


def _html_details(card):
    """Return the ``Details:`` value in this card's caption, or ``[]`` when absent."""
    caption = card.select_one(".content-cell.mdl-typography--caption")
    if not caption:
        return []
    text = " ".join(caption.get_text(" ").split())
    match = re.search(r"Details:(.*?)(?:Why is this here\?|$)", text)
    return [match.group(1).strip()] if match and match.group(1).strip() else []


def entry_from_record(record):
    """Turn one Takeout record into a watch, or ``None`` when it is not one.

    Not watches: YouTube Music plays, ads, community posts, and videos that were
    removed (they have no URL and the title is a placeholder).
    """
    if not isinstance(record, dict) or record.get("header") != YOUTUBE_HEADER:
        return None
    if _is_ad(record.get("details")):
        return None
    video_id = video_id_from_url(record.get("titleUrl"))
    when = parse_time(record.get("time"))
    title = clean_title(record.get("title"))
    if not video_id or not when or not title:
        return None
    subtitles = record.get("subtitles") or []
    channel = ""
    if subtitles and isinstance(subtitles[0], dict):
        channel = str(subtitles[0].get("name") or "")[:MAX_CHANNEL_LENGTH]
    return {
        "id": video_id, "title": title, "channel": channel, "time": when,
        "is_short": urlparse(record["titleUrl"]).path.startswith("/shorts/"),
    }


def ad_view(record):
    """Return ``(video_id, time)`` for an entry marked as an ad, or ``None``."""
    if not isinstance(record, dict) or record.get("header") != YOUTUBE_HEADER:
        return None
    if not _is_ad(record.get("details")):
        return None
    video_id = video_id_from_url(record.get("titleUrl"))
    when = parse_time(record.get("time"))
    return (video_id, when) if video_id and when else None


def _second(when):
    """Drop what the HTML export does not carry, so either format matches."""
    return when.replace(microsecond=0)


def load_records(file):
    """Read the history list from uploaded JSON, HTML, ZIP, or TGZ."""
    try:
        magic = file.read(2)
        file.seek(0)
    except (AttributeError, OSError) as error:
        msg = "Invalid file. Upload watch-history.json or watch-history.html from Google Takeout."
        raise MediaImportError(msg) from error

    # A zip is opened from the file itself, so a large export is not held in memory.
    if magic == b"PK":
        raw = _history_from_zip(file)
    elif magic == b"\x1f\x8b":
        raw = _history_from_tgz(file)
    else:
        raw = file.read(MAX_HISTORY_FILE_BYTES + 1)
        if len(raw) > MAX_HISTORY_FILE_BYTES:
            msg = "The YouTube watch history file is too large."
            raise MediaImportError(msg)
    try:
        content = raw.decode("utf-8-sig")
        del raw
        if content.lstrip().lower().startswith(("<html", "<!doctype html")):
            return _records_from_html(content)
        records = json.loads(content)
    except (UnicodeDecodeError, ValueError) as error:
        msg = "Couldn't read this file. Upload YouTube watch history in JSON or HTML format."
        raise MediaImportError(msg) from error
    if not isinstance(records, list):
        msg = "This isn't a YouTube watch history. Upload watch-history.json or watch-history.html."
        raise MediaImportError(msg)
    return records


class _OuterCellHTMLParser(HTMLParser):
    """Buffer one Takeout outer-cell fragment at a time from streamed HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self._parts = None
        self._div_depth = 0
        self._ready = []

    def handle_starttag(self, tag, attrs):
        """Start buffering at an outer-cell div and retain markup inside it."""
        start_tag = self.get_starttag_text() or f"<{tag}>"
        if self._parts is None:
            classes = (dict(attrs).get("class", "") or "").split()
            if tag == "div" and "outer-cell" in classes:
                self._parts = [start_tag]
                self._div_depth = 1
            return
        self._parts.append(start_tag)
        if tag == "div":
            self._div_depth += 1

    def handle_startendtag(self, tag, attrs):
        """Retain self-closing markup within the current card."""
        if self._parts is not None:
            self._parts.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag):
        """Finish a card when its outermost div closes."""
        if self._parts is None:
            return
        self._parts.append(f"</{tag}>")
        if tag == "div":
            self._div_depth -= 1
            if self._div_depth == 0:
                self._ready.append("".join(self._parts))
                self._parts = None

    def handle_data(self, data):
        """Retain text for the per-card parser."""
        if self._parts is not None:
            self._parts.append(data)

    def handle_entityref(self, name):
        """Retain named entities without changing their HTML meaning."""
        if self._parts is not None:
            self._parts.append(f"&{name};")

    def handle_charref(self, name):
        """Retain numeric entities without changing their HTML meaning."""
        if self._parts is not None:
            self._parts.append(f"&#{name};")

    def handle_comment(self, data):
        """Retain comments inside a card, if any."""
        if self._parts is not None:
            self._parts.append(f"<!--{data}-->")

    def take_cards(self):
        """Return completed card fragments and release their temporary storage."""
        cards, self._ready = self._ready, []
        return cards

    def finish(self):
        """Flush the final incomplete card as HTML parsers do at end-of-file."""
        super().close()
        if self._parts is not None:
            self._ready.append("".join(self._parts))
            self._parts = None
        return self.take_cards()


def _record_from_html_card(card):
    """Convert one parsed Takeout HTML card into a JSON-shaped record."""
    header = card.select_one(".header-cell")
    cell = card.select_one(
        ".content-cell.mdl-typography--body-1:not(.mdl-typography--text-right)"
    )
    if not header or not cell:
        return None
    links = cell.find_all("a")
    lines = cell.get_text("|", strip=True).split("|")
    when = next((line for line in reversed(lines) if parse_time(line)), "")
    if links and video_id_from_url(links[0].get("href")) and not when:
        msg = "Could not read a YouTube watch timestamp in the HTML file."
        raise MediaImportError(msg)
    return {
        "header": header.get_text(strip=True),
        "title": links[0].get_text(strip=True) if links else "",
        "titleUrl": links[0].get("href") if links else "",
        "subtitles": [{"name": links[1].get_text(strip=True)}]
        if len(links) > 1
        else [],
        "time": when,
        "details": _html_details(card),
    }


def _records_from_html(content):
    """Convert Takeout HTML to records without building a document-sized tree."""
    from bs4 import BeautifulSoup

    parser = _OuterCellHTMLParser()
    records = []
    cards_seen = 0

    def process_card(fragment):
        nonlocal cards_seen
        cards_seen += 1
        if cards_seen % 5000 == 0:
            logger.info("YouTube Takeout: read %s HTML cards", cards_seen)
            import_progress.report(cards_seen, None, "Reading YouTube history")
        card = BeautifulSoup(fragment, "html.parser").select_one(".outer-cell")
        if card is None:
            return
        record = _record_from_html_card(card)
        if record is not None:
            records.append(record)

    for offset in range(0, len(content), HTML_STREAM_CHUNK_SIZE):
        parser.feed(content[offset : offset + HTML_STREAM_CHUNK_SIZE])
        for fragment in parser.take_cards():
            process_card(fragment)
    for fragment in parser.finish():
        process_card(fragment)

    if not cards_seen:
        msg = "This isn't a YouTube watch history HTML file."
        raise MediaImportError(msg)
    return records


def _history_from_zip(file):
    """Return the history bytes inside a Takeout zip."""
    try:
        with zipfile.ZipFile(file) as archive:
            names = [
                name
                for name in archive.namelist()
                if PurePosixPath(name).name.startswith(HISTORY_FILE_PREFIXES)
                and name.lower().endswith((".json", ".html"))
            ]
            if not names:
                msg = "No watch-history.json or watch-history.html in this zip."
                raise MediaImportError(msg)
            name = min(
                names,
                key=lambda name: (not name.lower().endswith(".json"), len(name)),
            )
            info = archive.getinfo(name)
            if info.file_size > MAX_HISTORY_FILE_BYTES:
                msg = "The YouTube watch history file is too large."
                raise MediaImportError(msg)
            return archive.read(info)
    except zipfile.BadZipFile as error:
        msg = "This zip can't be opened."
        raise MediaImportError(msg) from error


def _history_from_tgz(file):
    """Read a matching history member from a gzip-compressed Takeout tar."""
    try:
        file.seek(0, 2)
        archive_size = file.tell()
        file.seek(0)
        if archive_size > MAX_TGZ_ARCHIVE_BYTES:
            msg = "This tgz archive is too large."
            raise MediaImportError(msg)

        # Bound gzip expansion before tarfile parses headers or caches members.
        # SpooledTemporaryFile keeps ordinary exports in memory and rolls larger
        # archives to disk, with a hard cap on total decompressed bytes.
        with (
            gzip.GzipFile(fileobj=file, mode="rb") as compressed,
            tempfile.SpooledTemporaryFile(
                max_size=TGZ_SPOOL_MEMORY_BYTES,
            ) as expanded,
        ):
            expanded_size = 0
            while chunk := compressed.read(TGZ_READ_CHUNK_BYTES):
                expanded_size += len(chunk)
                if expanded_size > MAX_TGZ_UNCOMPRESSED_BYTES:
                    msg = "This tgz archive is too large after decompression."
                    raise MediaImportError(msg)
                expanded.write(chunk)

            expanded.seek(0)
            with tarfile.open(fileobj=expanded, mode="r|") as archive:
                member_count = 0
                selected = None
                selected_key = None
                selected_size = None
                for member in archive:
                    member_count += 1
                    if member_count > MAX_TGZ_MEMBERS:
                        msg = "This tgz archive contains too many files."
                        raise MediaImportError(msg)
                    if not (
                        member.isfile()
                        and PurePosixPath(member.name).name.startswith(
                            HISTORY_FILE_PREFIXES
                        )
                        and member.name.lower().endswith((".json", ".html"))
                    ):
                        continue

                    key = (
                        not member.name.lower().endswith(".json"),
                        len(member.name),
                    )
                    if selected_key is not None and key >= selected_key:
                        continue
                    selected_key = key
                    selected_size = member.size
                    selected = None
                    if member.size > MAX_HISTORY_FILE_BYTES:
                        continue
                    stream = archive.extractfile(member)
                    if stream is None:
                        msg = "The YouTube watch history file can't be read."
                        raise MediaImportError(msg)
                    selected = stream.read(MAX_HISTORY_FILE_BYTES + 1)

        if selected_key is None:
            msg = "No watch-history.json or watch-history.html in this tgz."
            raise MediaImportError(msg)
        if selected_size > MAX_HISTORY_FILE_BYTES or selected is None:
            msg = "The YouTube watch history file is too large."
            raise MediaImportError(msg)
        if len(selected) > MAX_HISTORY_FILE_BYTES:
            msg = "The YouTube watch history file is too large."
            raise MediaImportError(msg)
    except (tarfile.ReadError, tarfile.CompressionError, EOFError, OSError) as error:
        msg = "This tgz can't be opened."
        raise MediaImportError(msg) from error
    else:
        return selected


def importer(file, user, mode):
    """Import a Takeout watch history. ``mode`` does not matter: plays are idempotent."""
    return YouTubeTakeoutImporter(file, user).import_data()


class YouTubeTakeoutImporter:
    """Write one video per id and one play per video and day."""

    def __init__(self, file, user):
        """Keep the upload and the user the history belongs to."""
        self.file = file
        self.user = user
        self.skipped = 0

    def import_data(self):
        """Import every watch and return the counts."""
        logger.info("YouTube Takeout import for user %s: reading history", self.user.id)
        import_progress.report(0, None, "Reading YouTube history")
        records = load_records(self.file)
        logger.info("YouTube Takeout: read %s history records; preparing videos", len(records))
        import_progress.report(0, len(records), "Preparing YouTube history")
        watches = defaultdict(list)
        ads = defaultdict(set)
        titles = {}
        for index, record in enumerate(records, start=1):
            if index % 5000 == 0:
                logger.info("YouTube Takeout: prepared %s of %s records", index, len(records))
                import_progress.report(index, len(records), "Preparing YouTube history")
            entry = entry_from_record(record)
            if entry is None:
                self.skipped += 1
                if ad := ad_view(record):
                    ads[ad[0]].add(_second(ad[1]))
                continue
            watches[entry["id"]].append(entry["time"])
            # Entries run newest first, so the first title seen is the latest.
            newest = titles.setdefault(entry["id"], entry)
            if entry["is_short"]:
                newest["is_short"] = True

        # First, so a day that also had a real watch is written again below.
        removed_ads, ad_days = self._remove_ad_plays(ads, watches)

        total = len(watches)
        logger.info("YouTube Takeout: importing %s videos", total)
        created_videos = 0
        updated_videos = 0
        created_plays = 0
        # Plays this import updates through save() announce once per batch
        # (see batch_video_play_changes); the loop is bounded by the batch
        # limit, and each video still commits on its own (#2327).
        with batch_video_play_changes():
            for index, (video_id, times) in enumerate(watches.items(), start=1):
                import_progress.report(index, total, "YouTube")
                video_created, plays_created = self._import_video(titles[video_id], times)
                created_videos += video_created
                created_plays += plays_created
                updated_videos += int(not video_created and plays_created > 0)

        if ad_days:
            # An ad looked like moving on, so the video around it was cut short.
            import_progress.report(0, None, "Updating watch time")
            reconcile_days(
                self.user.pk, ad_days | {day - timedelta(days=1) for day in ad_days},
            )

        counts = {MediaTypes.VIDEO.value: created_videos}
        if removed_ads:
            counts["removed_ads"] = removed_ads
        if created_videos:
            counts["created"] = created_videos
        if updated_videos:
            counts["updated"] = updated_videos
        # The second value is shown as errors, and skipped entries are not one.
        logger.info(
            "YouTube Takeout import for user %s: %s videos, %s new plays, %s skipped, "
            "%s ad plays removed",
            self.user.id,
            total,
            created_plays,
            self.skipped,
            removed_ads,
        )
        return counts, ""

    def _remove_ad_plays(self, ads, watches):
        """Delete plays an earlier import made from ads; return count and dates.

        A play goes only when every time it holds is an ad's time in this file
        and no source other than Takeout has seen it.
        """
        removed = 0
        days = set()
        history_days = set()
        for media_ids in batched(ads, PLAY_BATCH_SIZE):
            # No tombstones: the same video may be watched for real later.
            with transaction.atomic(), importer_replacing_rows(), suppress_media_change_side_effects():
                plays = VideoPlay.objects.filter(
                    video__user=self.user,
                    video__item__source=Sources.YOUTUBE.value,
                    video__item__media_id__in=media_ids,
                    from_progress_report=False,
                    from_history_sync=False,
                    observed_seconds__isnull=True,
                ).select_related("video__item")
                doomed = []
                for play in plays:
                    media_id = play.video.item.media_id
                    ad_times = ads[media_id] - {_second(x) for x in watches.get(media_id, ())}
                    times = {_second(play.end_date)} | {
                        _second(datetime.fromisoformat(x)) for x in play.takeout_times
                    }
                    if times <= ad_times:
                        doomed.append(play)
                if not doomed:
                    continue
                VideoPlay.objects.filter(pk__in=[play.pk for play in doomed]).delete()
                self._tidy_videos({play.video_id for play in doomed})
            removed += len(doomed)
            days.update(play.history_day or timezone.localtime(play.end_date).date() for play in doomed)
            history_days.update(history_cache.history_day_key(play.end_date) for play in doomed)
        if removed:
            cache.delete(profile_key(self.user.pk))
            invalidate_watch_summaries(self.user.pk)
            history_days = sorted(history_days - {None})
            _handle_media_cache_change(
                self.user.pk, MediaTypes.VIDEO.value, reason="youtube_ads_removed",
                history_specs=_history_specs(history_days), statistics_day_values=history_days,
            )
        return removed, days

    def _tidy_videos(self, video_ids):
        """Drop videos that were only ads, and re-date the ones still watched."""
        for video in Video.objects.filter(pk__in=video_ids):
            latest = video.plays.order_by("-end_date").values_list("end_date", flat=True).first()
            if latest is None:
                # A rating or a note is the user's own, so that video stays.
                if video.score is None and not video.notes:
                    video.delete()
            elif video.end_date != latest:
                video.end_date = latest
                video.save(update_fields=["end_date"])

    def _import_video(self, entry, times):
        """Create the video if needed and add its missing daily plays."""
        video_id = entry["id"]
        with transaction.atomic():
            keys = {f"youtube:{video_id}:{timezone.localtime(when).date()}" for when in times}
            removed = set(DeletedYouTubePlay.objects.filter(
                user=self.user, external_id__in=keys,
            ).values_list("external_id", flat=True))
            times = [
                when for when in times
                if f"youtube:{video_id}:{timezone.localtime(when).date()}" not in removed
            ]
            if not times:
                return 0, 0
            item, _ = Item.objects.get_or_create(
                media_id=video_id,
                source=Sources.YOUTUBE.value,
                media_type=MediaTypes.VIDEO.value,
                library_media_type=MediaTypes.VIDEO.value,
                defaults={"title": entry["title"]},
            )
            thumbnail = approved_thumbnail_url(
                f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                video_id,
            )
            if thumbnail and not has_real_image(item.image):
                item.image = thumbnail
                item.save(update_fields=["image"])

            set_channel_as_author(item, entry["channel"])

            if entry.get("is_short"):
                watch_url = f"https://www.youtube.com/shorts/{video_id}"
                # An explicit Shorts route is positive evidence on the shared
                # item; a plain watch URL says nothing either way.
                video_format_service.record(
                    item, video_format_service.SHORT,
                    video_format_service.SOURCE_SHORTS_URL,
                )
            else:
                watch_url = f"https://www.youtube.com/watch?v={video_id}"
            video, video_created = Video.objects.get_or_create(
                item=item,
                user=self.user,
                defaults={
                    # In the history means watched. No length is known here.
                    "status": Status.COMPLETED.value,
                    "channel": entry["channel"],
                    "watch_url": watch_url,
                    "entry_source": "youtube",
                },
            )
            if not video_created:
                changed = []
                if entry["channel"] and not video.channel:
                    video.channel = entry["channel"]
                    changed.append("channel")
                if not video.watch_url or (entry.get("is_short") and "/shorts/" not in video.watch_url):
                    video.watch_url = watch_url
                    changed.append("watch_url")
                if changed:
                    video.save(update_fields=changed)

            # Lock the video so a plays API call cannot insert the same day meanwhile.
            video = Video.objects.select_for_update().get(pk=video.pk)
            plays_created, provenance_updated = self._add_plays(video, video_id, times)
            if (plays_created or provenance_updated) and not video_created:
                invalidate_watch_summaries(self.user.pk)
            latest = max(times)
            synced = video.plays.filter(from_history_sync=True, from_progress_report=False)
            if synced.exists():
                # An estimate may have just been moved earlier.
                latest = video.plays.order_by("-end_date").values_list("end_date", flat=True)[0]
                if video.end_date != latest:
                    video.end_date = latest
                    video.save(update_fields=["end_date"])
            elif not video.end_date or latest > video.end_date:
                video.end_date = latest
                video.save(update_fields=["end_date"])
        return int(video_created), plays_created

    def _add_plays(self, video, video_id, times):
        """Record Takeout evidence and return counts of new and newly attested plays."""
        by_day = defaultdict(set)
        for when in times:
            day = timezone.localtime(when).date().isoformat()
            by_day[f"youtube:{video_id}:{day}"].add(when)
        found = {
            play.external_id: play
            for play in VideoPlay.objects.filter(video=video, external_id__in=by_day)
        }
        new_plays = []
        updated = 0
        for external_id, events in by_day.items():
            play = found.get(external_id)
            when = max(events)
            day = date.fromisoformat(external_id.rsplit(":", 1)[1])
            if play is None and youtube_history_export.is_echo(video.user, video_id, day):
                continue
            if play is None:
                new_plays.append(VideoPlay(
                    video=video, external_id=external_id, end_date=when,
                    from_takeout=True, takeout_times=sorted(x.isoformat() for x in events),
                ))
                continue
            times = sorted(set(play.takeout_times) | {x.isoformat() for x in events})
            if times != play.takeout_times or not play.from_takeout:
                fields = ["takeout_times", "from_takeout"]
                if play.from_history_sync and not (play.from_takeout or play.from_progress_report):
                    play.end_date = when
                    fields.append("end_date")
                play.takeout_times = times
                play.from_takeout = True
                play.save(update_fields=fields)
                updated += 1
        VideoPlay.objects.bulk_create(new_plays, batch_size=PLAY_BATCH_SIZE)
        return len(new_plays), updated
