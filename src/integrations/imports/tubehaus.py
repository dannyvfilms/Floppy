"""Sync a TubeHaus account's watch history into video plays.

Plays follow the rule shared with the plays API, the YouTube history sync and
Takeout: one per video and day, keyed ``youtube:<id>:<day>``. TubeHaus keeps
only the last time each video was watched, with its resume position.

See docs/integrations/tubehaus.md.
"""

import datetime
import logging
import re

from django.utils import timezone

from app.helpers import has_real_image
from app.models import Item, MediaTypes, Sources, Status, Video, VideoPlay
from app.models.video import DeletedYouTubePlay
from app.services import video_format as video_format_service
from app.signals import batch_video_play_changes
from app.video_helpers import approved_thumbnail_url, set_channel_as_author
from integrations import connection_health, import_progress
from integrations.imports import helpers
from integrations.models import TubeHausAccount
from integrations.tubehaus_api import TubeHausClient

logger = logging.getLogger(__name__)

VIDEO_ID = re.compile(r"[\w-]{11}", re.ASCII)
MAX_TEXT = 255
MAX_SECONDS = 2_147_483_647
BATCH_SIZE = 200


def client_for(account):
    """Return a client for a saved account."""
    password = helpers.decrypt_or_raise(account.password) if account.password else ""
    return TubeHausClient(account.base_url, account.username, password)


def importer(identifier, user, mode):
    """Run one sync for the user's connected server."""
    account = TubeHausAccount.objects.filter(user=user).first()
    if account is None:
        msg = "Connect a TubeHaus server first."
        raise helpers.MediaImportError(msg)
    try:
        library = client_for(account).export()
    except helpers.MediaImportError as error:
        connection_health.record_failure(
            account, error, auth=isinstance(error, helpers.ConnectionAuthError),
        )
        raise
    result = _store(user, library)
    account.last_sync_at = timezone.now()
    connection_health.record_success(account, extra_fields=["last_sync_at"])
    return result


def _store(user, library):
    """Write the library's history and report what changed."""
    watched, unreadable = _watched(library)
    deleted = set(
        DeletedYouTubePlay.objects.filter(user=user).values_list("external_id", flat=True),
    )
    created = updated = 0
    for start in range(0, len(watched), BATCH_SIZE):
        import_progress.report(start, len(watched), "TubeHaus history")
        batch = watched[start : start + BATCH_SIZE]
        stored = {
            (play.video.item.media_id, play.external_id): play
            for play in VideoPlay.objects.filter(
                video__user=user,
                video__item__source=Sources.YOUTUBE.value,
                external_id__in=[watch["key"] for watch in batch],
            ).select_related("video__item")
        }
        with batch_video_play_changes():
            for watch in batch:
                play = stored.get((watch["id"], watch["key"]))
                if watch["key"] in deleted or (
                    play
                    and play.progress >= watch["position"]
                    and play.end_date >= watch["at"]
                ):
                    continue
                if _store_watch(user, watch):
                    created += 1
                elif play:
                    updated += 1
    counts = {MediaTypes.VIDEO.value: created}
    if created:
        counts["created"] = created
    if updated:
        counts["updated"] = updated
    warnings = f"{unreadable} history entries couldn't be read." if unreadable else ""
    return counts, warnings


def _watched(library):
    """Return the readable history entries, oldest first, and how many were not."""
    watched = []
    unreadable = 0
    now = timezone.now()
    for entry in library["hist"]:
        try:
            video_id = str(entry["id"])
            at = datetime.datetime.fromtimestamp(int(entry["at"]), tz=datetime.UTC)
            if not VIDEO_ID.fullmatch(video_id) or at.timestamp() <= 0:
                unreadable += 1
                continue
            resume = library["pos"].get(video_id) or [0, 0]
            position = _seconds(resume[0])
            length = _seconds(entry.get("len")) or _seconds(resume[1])
        except (KeyError, TypeError, ValueError, OverflowError, OSError, IndexError):
            unreadable += 1
            continue
        at = min(at, now)
        watched.append({
            "id": video_id,
            "key": f"youtube:{video_id}:{timezone.localtime(at).date()}",
            "at": at,
            "position": min(position, length) if length else position,
            "length": length,
            "title": str(entry.get("title") or "")[:MAX_TEXT] or video_id,
            "channel": str(entry.get("author") or "")[:MAX_TEXT],
            "live": bool(entry.get("live")),
        })
    watched.sort(key=lambda watch: watch["at"])
    return watched, unreadable


def _seconds(value):
    return min(max(int(value or 0), 0), MAX_SECONDS)


def _store_watch(user, watch):
    """Create or raise one video's play; return whether the play is new."""
    item, _ = Item.objects.get_or_create(
        media_id=watch["id"],
        source=Sources.YOUTUBE.value,
        media_type=MediaTypes.VIDEO.value,
        library_media_type=MediaTypes.VIDEO.value,
        defaults={"title": watch["title"]},
    )
    thumbnail = approved_thumbnail_url(
        f"https://i.ytimg.com/vi/{watch['id']}/hqdefault.jpg", watch["id"],
    )
    if thumbnail and not has_real_image(item.image):
        item.image = thumbnail
        item.save(update_fields=["image"])
    set_channel_as_author(item, watch["channel"])
    if watch["live"]:
        video_format_service.record(
            item, video_format_service.LIVE, video_format_service.SOURCE_HISTORY_BADGE,
        )
    video, _ = Video.objects.get_or_create(
        item=item,
        user=user,
        defaults={
            "status": Status.IN_PROGRESS.value,
            "entry_source": "tubehaus",
            # Recency sorts read this; an old watch is not recent.
            "progressed_at": watch["at"],
        },
    )
    video.channel = video.channel or watch["channel"]
    video.watch_url = video.watch_url or f"https://www.youtube.com/watch?v={watch['id']}"
    video.length_seconds = video.length_seconds or watch["length"]
    _play, created = video.upsert_play(watch["key"], watch["position"], watch["at"])
    return created
