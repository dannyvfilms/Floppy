"""Sync a TubeHaus account's watch history into video plays.

The first and manual syncs read the whole library. Every minute after that,
`poll` reads what changed, and the movement of each resume point between two
readings is the time watched.

A newer server records each sitting itself, with its start, end and seconds
played. Then nothing has to be measured: each poll reads the sittings that ended
since the last one.

Plays follow the rule shared with the plays API, the YouTube history sync and
Takeout: one per video and day, keyed ``youtube:<id>:<day>``. TubeHaus keeps
only the last time each video was watched, with its resume position.

See docs/integrations/tubehaus.md.
"""

import datetime
import logging

from django.db import transaction
from django.utils import timezone

from app.helpers import has_real_image
from app.models import Item, MediaTypes, Sources, Status, Video, VideoPlay
from app.models.video import DeletedYouTubePlay
from app.services import video_format as video_format_service
from app.services.watch_state import importing_watch_state
from app.signals import batch_video_play_changes
from app.video_helpers import approved_thumbnail_url, set_channel_as_author
from integrations import connection_health, import_progress, youtube_history_export
from integrations.imports import helpers
from integrations.models import TubeHausAccount
from integrations.tubehaus_api import VIDEO_ID, TubeHausClient

logger = logging.getLogger(__name__)

MAX_TEXT = 255
MAX_SECONDS = 2_147_483_647
BATCH_SIZE = 200
# A position that moves further than this between two readings was skipped, not
# watched. It covers one missed poll at up to double speed.
MAX_STEP_SECONDS = 150
# TubeHaus stamps whole seconds and its player saves about every ten.
STEP_SLACK_SECONDS = 5
SAVE_INTERVAL_SECONDS = 10
# The longest a Short can be. A video this short can be watched to its end with
# no save on the way, so its time is guessed rather than dropped.
SHORT_MAX_SECONDS = 180
# What "Mark as watched" saves as position and length when it knows no length.
# A player never saves this: its first save is at 3 seconds.
MARKED_WITHOUT_LENGTH = [1, 1]
# TubeHaus ends a sitting after this long without a save, so older ones are final.
SITTING_GAP_SECONDS = 30 * 60
# How often a server that records sittings is read.
SITTING_POLL_SECONDS = 15 * 60


def client_for(account):
    """Return a client for a saved account."""
    password = helpers.decrypt_or_raise(account.password) if account.password else ""
    return TubeHausClient(account.base_url, account.username, password)


def importer(identifier, user, mode):
    """Read the whole library from the user's connected server."""
    account = _account(user)
    library = _read(account, lambda client: client.export())
    return _record(account, user, library, replace=True)


def poll(user):
    """Read what was watched since the last reading."""
    account = _account(user)
    if account.sittings is None:
        since = max((cursor[1] for cursor in account.seen.values()), default=0)
        library = _read(account, lambda client: client.recent(since))
    else:
        if (
            account.last_sync_at
            and (timezone.now() - account.last_sync_at).total_seconds()
            < SITTING_POLL_SECONDS
        ):
            return {}, ""
        since = account.sittings["since"]
        sittings = _read(account, lambda client: client.sittings(since))
        library = {"hist": [], "pos": {}, "plays": sittings}
    with importing_watch_state():
        return _record(account, user, library)


def _account(user):
    account = TubeHausAccount.objects.filter(user=user).first()
    if account is None:
        msg = "Connect a TubeHaus server first."
        raise helpers.MediaImportError(msg)
    return account


def _read(account, request):
    try:
        return request(client_for(account))
    except helpers.MediaImportError as error:
        connection_health.record_failure(
            account, error, auth=isinstance(error, helpers.ConnectionAuthError),
        )
        raise


def _record(account, user, library, *, replace=False):
    """Store a reading and remember its positions for the next one."""
    watched, unreadable = _watched(library)
    # One transaction with the account locked, so two syncs can't both count the
    # same stretch, and a failed one counts it again from the same start.
    with transaction.atomic():
        account = TubeHausAccount.objects.select_for_update().get(pk=account.pk)
        now = timezone.now()
        read = watched
        read_keys = {watch["key"] for watch in read}
        known = set(account.seen)
        if "plays" in library:
            _, position_rejections = _measure(account, watched, now)
            watched, gains, sittings, broken = _sittings(
                account, library["plays"], watched, whole=replace,
            )
            unreadable += broken
            rejected = position_rejections - gains.keys()
            for watch in watched:
                previous = account.seen.get(watch["id"])
                if watch["key"] in gains:
                    # A recorded sitting is stronger evidence than a mark sentinel.
                    watch["marked"] = False
                elif previous and previous[-1] is True and previous[0] == watch["position"]:
                    rejected.add(watch["key"])
        else:
            gains, rejected = _measure(account, watched, now)
            sittings = None
        # A late position must not overwrite a newer cursor or recreate a
        # previously rejected mark after the cursor has moved on.
        for watch in watched:
            previous = account.seen.get(watch["id"])
            if previous and int(watch["at"].timestamp()) < previous[1] and "plays" not in library:
                rejected.add(watch["key"])
        accepted = [
            watch for watch in watched
            if watch["key"] not in rejected
            and ("plays" not in library or watch["key"] in gains or watch["key"] in read_keys)
        ]
        counts = _store(user, accepted, gains)
        # Only a whole reading can tell that the server stopped recording them.
        account.sittings = sittings if replace or sittings else account.sittings
        seen = (
            {key: value for key, value in account.seen.items() if value[-1] is True}
            if replace else dict(account.seen)
        )
        for watch in read:
            previous = account.seen.get(watch["id"])
            stamp = int(watch["at"].timestamp())
            # A reading that arrives late must not wind a position back.
            if previous and previous[1] > stamp:
                seen[watch["id"]] = previous
            else:
                # A third element marks a rejected position. Older two-element
                # cursors remain valid and the flag survives full exports.
                cursor = [watch["position"], stamp]
                if watch["key"] in rejected:
                    cursor.append(True)
                seen[watch["id"]] = cursor
        account.seen = seen
        account.last_sync_at = now
        connection_health.record_success(
            account, extra_fields=["seen", "sittings", "last_sync_at"],
        )
    if not replace:
        # A whole-library read is history, not new viewing, and is never sent.
        youtube_history_export.queue(
            user,
            accepted,
            {key: gain for key, gain in gains.items() if gain[0]},
            None if "plays" in library else known,
        )
    warnings = f"{unreadable} history entries couldn't be read." if unreadable else ""
    return counts, warnings


def _measure(account, watched, now):
    """Return the seconds watched of each video since the last reading.

    TubeHaus's apps save a Short only at its end, or when marked watched, and the
    two look alike. A short video first seen there gets a guess: no more than its
    length, the time since the reading before, or the time since the save before.

    Zero seconds means the resume point moved without the video playing, as
    after a skip or marking a longer video watched. A video with no entry
    couldn't be judged.
    """
    since_read = (
        (now - account.last_sync_at).total_seconds() if account.last_sync_at else None
    )
    # How long anything saved since the last reading can have been playing. It
    # uses only Floppy's clock, so TubeHaus's may differ.
    window = (
        int(since_read) + SAVE_INTERVAL_SECONDS
        if since_read is not None and since_read <= MAX_STEP_SECONDS else 0
    )
    newest = max((cursor[1] for cursor in account.seen.values()), default=0)
    last_save = newest
    gains = {}
    rejected = set()
    # Oldest first, so each entry follows the save made before it.
    for watch in watched:
        saved_at = int(watch["at"].timestamp())
        previous = account.seen.get(watch["id"])
        seconds = None
        if previous and previous[-1] is True and watch["position"] == previous[0]:
            # Keep the rejected save in the cursor without turning it into a play.
            rejected.add(watch["key"])
            continue
        if previous:
            moved = watch["position"] - previous[0]
            elapsed = saved_at - previous[1]
            fresh = elapsed > 0
            short_gap = 0 <= elapsed <= MAX_STEP_SECONDS
            if previous[-1] is True and moved < 0:
                # The player started over after a mark. Measure from zero.
                moved = watch["position"]
            if window:
                elapsed = min(elapsed, window)
            limit = min(2 * elapsed, MAX_STEP_SECONDS) + STEP_SLACK_SECONDS
            if elapsed > 0 and 0 < moved <= limit:
                seconds = moved
            elif window and fresh and moved > 0:
                seconds = 0
            if (
                moved > limit and ((window and fresh) or short_gap)
                and 0 < watch["length"] <= watch["position"]
                and watch["length"] > SHORT_MAX_SECONDS
            ):
                rejected.add(watch["key"])
        else:
            moved = watch["position"]
            # An older entry that only now turns up is history, not a new save.
            fresh = saved_at >= newest
            ended = watch["marked"] or 0 < watch["length"] <= moved
            if window and fresh and ended:
                if watch["length"] > SHORT_MAX_SECONDS:
                    rejected.add(watch["key"])
                else:
                    since_save = saved_at - last_save if last_save else window
                    seconds = max(
                        min(watch["length"] or window, window, since_save), 0,
                    )
            elif window and 0 < moved <= min(2 * window, MAX_STEP_SECONDS) + STEP_SLACK_SECONDS:
                # A video first seen between two polls was started between them.
                seconds = moved
            elif window and fresh and moved > 0:
                seconds = 0
        if fresh:
            last_save = max(last_save, saved_at)
        if seconds is not None:
            started = watch["at"] - datetime.timedelta(seconds=seconds)
            gains[watch["key"]] = (seconds, started if seconds else None)
    return gains, rejected


def _sittings(account, records, watched, *, whole):
    """Fold the server's sittings into the watched list, one entry per video and day.

    A poll counts what is new since the last one. A whole library holds every
    sitting again, so it gives each day's total instead.

    Returns that list, the seconds for each entry, what to remember for the next
    reading, and how many records were unreadable.
    """
    # The first reading of sittings also replaces anything measured from
    # positions, so it is a total too.
    total_only = whole or account.sittings is None
    state = account.sittings or {"since": 0, "counted": {}}
    counted = dict(state["counted"])
    since = state["since"]
    by_key = {watch["key"]: watch for watch in watched}
    gains = {}
    unreadable = 0
    for record in records:
        try:
            video_id = str(record["id"])
            started = int(record["started"])
            ended = int(record["ended"])
            seconds = _seconds(record["watched"])
            position = _seconds(record["to"])
            length = _seconds(record.get("len"))
            at = datetime.datetime.fromtimestamp(ended, tz=datetime.UTC)
            began = datetime.datetime.fromtimestamp(started, tz=datetime.UTC)
            if not VIDEO_ID.fullmatch(video_id) or not 0 < started <= ended:
                unreadable += 1
                continue
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            unreadable += 1
            continue
        # A poll that answers late can repeat a sitting already forgotten.
        if not total_only and ended < state["since"] - SITTING_GAP_SECONDS:
            continue
        watch = by_key.setdefault(
            f"youtube:{video_id}:{timezone.localtime(at).date()}",
            {
                "id": video_id,
                "key": f"youtube:{video_id}:{timezone.localtime(at).date()}",
                "at": at,
                "position": min(position, length) if length else position,
                "length": length,
                "title": str(record.get("title") or "")[:MAX_TEXT] or video_id,
                "channel": str(record.get("author") or "")[:MAX_TEXT],
                "live": False,
                "marked": False,
            },
        )
        watch["at"] = max(watch["at"], at)
        watch["position"] = max(watch["position"], min(position, length) if length else position)
        key = f"{video_id}:{started}"
        done, done_until = counted.get(key, (0, 0))
        gain = seconds if total_only else seconds - done
        if gain > 0:
            total, first = gains.get(watch["key"], (0, began))
            gains[watch["key"]] = (total + gain, min(first, began))
        # Never backwards, or a late answer would count the same stretch again.
        counted[key] = [max(seconds, done), max(ended, done_until)]
        since = max(since, ended)
    counted = {
        key: value for key, value in counted.items()
        if value[1] >= since - SITTING_GAP_SECONDS
    }
    result = sorted(by_key.values(), key=lambda watch: watch["at"])
    for watch in result:
        watch["total_only"] = total_only
    return result, gains, {"since": since, "counted": counted}, unreadable


def _store(user, watched, gains):
    """Write the watched videos and report what changed."""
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
                gain = gains.get(watch["key"])
                if (
                    gain and play and watch.get("total_only")
                    and gain[0] <= (play.observed_seconds or 0)
                ):
                    gain = None
                if watch["key"] in deleted or (
                    not gain
                    and play
                    and play.progress >= watch["position"]
                    and play.end_date >= watch["at"]
                ):
                    continue
                if _store_watch(user, watch, play, gain):
                    created += 1
                elif play:
                    updated += 1
    counts = {MediaTypes.VIDEO.value: created}
    if created:
        counts["created"] = created
    if updated:
        counts["updated"] = updated
    return counts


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
            marked = list(resume[:2]) == MARKED_WITHOUT_LENGTH and not entry.get("len")
            position = 0 if marked else _seconds(resume[0])
            length = 0 if marked else (
                _seconds(entry.get("len")) or _seconds(resume[1])
            )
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
            "marked": marked,
        })
    watched.sort(key=lambda watch: watch["at"])
    return watched, unreadable


def _seconds(value):
    return min(max(int(value or 0), 0), MAX_SECONDS)


def _store_watch(user, watch, play, gain):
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
    observed = started = None
    if gain:
        seconds, started = gain
        before = 0
        if play and not watch.get("total_only"):
            before = play.observed_seconds or 0
            # Nothing new played, so an earlier estimate must not grow with the
            # resume point.
            if play.observed_seconds is None and not seconds:
                before = play.progress
        observed = before + seconds
    _play, created = video.upsert_play(
        watch["key"],
        watch["position"],
        watch["at"],
        observed_seconds=observed,
        observed_started_at=started,
    )
    if watch["marked"] and video.status != Status.COMPLETED.value:
        # With no length, the position can't say it was finished.
        video.status = Status.COMPLETED.value
        video.save(update_fields=["status"])
    return created
