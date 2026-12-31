"""Send new TubeHaus viewing to a connected account's YouTube watch history.

Unofficial and opt-in (issue #2768). Only viewing TubeHaus measured, after the
switch was turned on, is queued; imports, Takeout, backfills and manual plays
never reach here. One delivery per video and day. An accepted request is not
proof, so each one is looked for in the history afterwards.

Every decision is logged as ``youtube_send ...`` with video ids, never titles,
cookies or links. See docs/integrations/youtube-history.md.
"""

import datetime
import json
import logging
import time

from django.db.models import Count
from django.utils import timezone

from app import cache_safety
from app.models.video import DeletedYouTubePlay
from integrations import connection_health, youtube_history_api
from integrations.imports import helpers
from integrations.models import YouTubeAccount, YouTubeHistoryExport

logger = logging.getLogger(__name__)

Status = YouTubeHistoryExport.Status

# A watch counts after this long, or after half of a shorter video.
MIN_WATCHED_SECONDS = 30
# Sent once viewing has been quiet this long, so a sitting goes out once.
SETTLE = datetime.timedelta(minutes=5)
CHECK_AFTER = (
    datetime.timedelta(minutes=2),
    datetime.timedelta(minutes=5),
    datetime.timedelta(minutes=15),
)
MAX_ATTEMPTS = 5
PER_RUN = 5
PAUSE_SECONDS = 2
RATE_LIMIT_PAUSE = datetime.timedelta(hours=1)
LOCK_SECONDS = 10 * 60


def set_enabled(account, enabled):
    """Turn sending on from this moment, or off and drop what was not sent."""
    if not enabled:
        stop(account, "turned off")
        return
    if not account.send_history:
        account.send_history = True
        account.send_since = timezone.now()
        account.save(update_fields=["send_history", "send_since", "updated_at"])
        logger.info("youtube_send user=%s event=enabled", account.user_id)


def stop(account, reason, *, new_account=False):
    """Stop sending and forget anything still waiting.

    A different YouTube account also forgets what was sent to the old one.
    """
    forget = account.exports.all()
    if not new_account:
        forget = forget.filter(status__in=(Status.WAITING, Status.PENDING))
    dropped, _details = forget.delete()
    account.send_history = False
    YouTubeAccount.objects.filter(pk=account.pk).update(send_history=False)
    logger.info(
        "youtube_send user=%s event=stopped reason=%r dropped=%s",
        account.user_id,
        reason,
        dropped,
    )


def queue(user, watched, gains, seen_before):
    """Note what a TubeHaus poll measured. Never raises into the import.

    @param watched - The poll's videos; ``gains`` maps their keys to
        ``(seconds, started_at)``.
    @param seen_before - Video ids already being followed when the time watched
        is measured from resume positions; None when TubeHaus recorded it.
    """
    try:
        _queue(user, watched, gains, seen_before)
    except Exception:
        logger.exception("youtube_send user=%s event=queue_failed", user.pk)


def _queue(user, watched, gains, seen_before):
    account = YouTubeAccount.objects.filter(user=user, send_history=True).first()
    if account is None or not gains:
        return
    deleted = set(
        DeletedYouTubePlay.objects.filter(
            user=user, external_id__in=gains,
        ).values_list("external_id", flat=True),
    )
    for watch in watched:
        if watch["key"] not in gains:
            continue
        seconds, started = gains[watch["key"]]
        video_id = watch["id"]
        day = datetime.date.fromisoformat(watch["key"].rsplit(":", 1)[1])
        reason = ""
        if started < account.send_since:
            reason = "watched before sending was turned on"
        elif watch["key"] in deleted:
            reason = "play was deleted in Floppy"
        elif watch["live"]:
            reason = "live stream"
        elif seen_before is not None and video_id not in seen_before:
            # A first position may be a jump into the video, not time watched.
            reason = "only one reading so far; waiting for the position to move"
        if reason:
            logger.info(
                "youtube_send user=%s video=%s event=skipped reason=%r",
                user.pk, video_id, reason,
            )
            continue
        row, _created = YouTubeHistoryExport.objects.get_or_create(
            account=account,
            video_id=video_id,
            day=day,
            defaults={"status": Status.WAITING},
        )
        if row.status not in (Status.WAITING, Status.PENDING):
            logger.info(
                "youtube_send user=%s video=%s event=skipped reason='already %s today'",
                user.pk, video_id, row.status,
            )
            continue
        row.watched_seconds += seconds
        row.position_seconds = watch["position"]
        needed = MIN_WATCHED_SECONDS
        if watch["length"]:
            needed = min(needed, max(watch["length"] // 2, 1))
        if row.watched_seconds >= needed:
            row.status = Status.PENDING
            row.next_attempt_at = timezone.now() + SETTLE
        row.save()
        logger.info(
            "youtube_send user=%s video=%s event=queued status=%s watched=%s "
            "needed=%s position=%s evidence=%s",
            user.pk, video_id, row.status, row.watched_seconds, needed,
            row.position_seconds,
            "tubehaus_sitting" if seen_before is None else "position_movement",
        )


def _due(user_id):
    return YouTubeHistoryExport.objects.filter(
        account__user_id=user_id,
        account__send_history=True,
        status__in=(Status.PENDING, Status.SENT),
        next_attempt_at__lte=timezone.now(),
    )


def has_due(user_id):
    """Whether anything is ready to send or check."""
    return _due(user_id).exists()


def send(user_id):
    """Deliver and confirm what is due, one run at a time per user."""
    key = f"youtube_send_lock_{user_id}"
    if not cache_safety.acquire_lock(
        key, timeout=LOCK_SECONDS, on_error=cache_safety.ON_ERROR_SKIP,
    ):
        return "Already sending."
    try:
        return _send(user_id)
    finally:
        cache_safety.release_lock(key)


def _send(user_id):
    # Imported here: the history importer imports this module.
    from integrations.imports import youtube_history

    account = YouTubeAccount.objects.filter(user_id=user_id).select_related("user").first()
    if account is None or not account.send_history or not account.user.is_active:
        return "Sending is off."
    if not account.is_connected:
        logger.info("youtube_send user=%s event=paused reason=reconnect_needed", user_id)
        return "Waiting for YouTube to be reconnected."
    if account.retry_after and account.retry_after > timezone.now():
        logger.info(
            "youtube_send user=%s event=paused until=%s", user_id, account.retry_after,
        )
        return "Waiting before asking YouTube again."
    rows = list(_due(user_id).order_by("next_attempt_at")[:PER_RUN])
    if not rows:
        return "Nothing to send."
    stored = account.cookies
    client = None
    try:
        client = youtube_history.client_for(
            json.loads(helpers.decrypt_or_raise(stored)),
        )
        listed = _listed(client)
        if account.account_key and client.account_key != account.account_key:
            stop(
                account, "the session belongs to a different account",
                new_account=True,
            )
            return "Stopped: a different YouTube account is connected."
        for row in rows:
            # Turning it off stops the rest of a run too.
            if not YouTubeAccount.objects.filter(pk=account.pk, send_history=True).exists():
                break
            _deliver(client, row, listed)
    except youtube_history_api.YouTubeRateLimitError as error:
        YouTubeAccount.objects.filter(pk=account.pk).update(
            retry_after=timezone.now() + RATE_LIMIT_PAUSE,
        )
        logger.warning("youtube_send user=%s event=rate_limited error=%r", user_id, str(error))
        return str(error)
    except helpers.MediaImportError as error:
        auth = isinstance(error, helpers.ConnectionAuthError)
        connection_health.record_failure(account, error, auth=auth)
        # Read again later rather than on the next minute's poll.
        _due(user_id).update(next_attempt_at=timezone.now() + CHECK_AFTER[-1])
        logger.warning(
            "youtube_send user=%s event=stopped_run error_type=%s error=%r",
            user_id, type(error).__name__, str(error),
        )
        return str(error)
    finally:
        if client is not None:
            youtube_history.keep_renewed_cookies(account, stored, client)
    return f"Checked {len(rows)} videos."


def _listed(client):
    """Return ``{(video id, day)}`` for the newest history page."""
    today = timezone.localdate()
    return {
        (entry.video_id, youtube_history_api.parse_day_label(entry.day_label, today))
        for entry in client.history_page().entries
    }


def _deliver(client, row, listed):
    # A play can be deleted while its delivery waits.
    if row.status == Status.PENDING and DeletedYouTubePlay.objects.filter(
        user_id=row.account.user_id,
        external_id=f"youtube:{row.video_id}:{row.day}",
    ).exists():
        logger.info(
            "youtube_send user=%s video=%s event=dropped reason='play was deleted'",
            row.account.user_id, row.video_id,
        )
        row.delete()
        return
    today = timezone.localdate()
    days = {row.day, today}
    if row.sent_at:
        days.add(timezone.localtime(row.sent_at).date())
    if any((row.video_id, day) in listed for day in days):
        _finish(row, Status.RECORDED if row.sent_at else Status.ALREADY_THERE)
        return
    if row.status == Status.SENT:
        _check_later(row)
        return
    time.sleep(PAUSE_SECONDS)
    row.attempts += 1
    try:
        tracking = client.watch_tracking(row.video_id)
        if tracking.video_id != row.video_id:
            _finish(row, Status.FAILED, "YouTube answered for a different video.")
            return
        end = max(row.position_seconds, row.watched_seconds)
        if tracking.length_seconds:
            end = min(end, tracking.length_seconds)
        start = max(end - row.watched_seconds, 0)
        # Saved first: a request that times out may still have arrived, so from
        # here the history is only checked and nothing is sent again.
        row.sent_at = timezone.now()
        row.status = Status.SENT
        row.attempts = 0
        row.next_attempt_at = row.sent_at + CHECK_AFTER[0]
        row.save()
        sent = client.report_watch(tracking, end - start, start_seconds=start)
    except (
        youtube_history_api.YouTubeFormatError,
        youtube_history_api.YouTubeNetworkError,
    ) as error:
        if row.status != Status.SENT:
            _retry(row, str(error))
            return
        row.detail = str(error)[:255]
        row.save()
        logger.warning(
            "youtube_send user=%s video=%s event=send_uncertain error=%r",
            row.account.user_id, row.video_id, str(error),
        )
        return
    row.detail = ", ".join(f"{name} HTTP {status}" for name, status in sent)
    row.save()
    logger.info(
        "youtube_send user=%s video=%s event=sent from=%s to=%s answers=%r",
        row.account.user_id, row.video_id, start, end, row.detail,
    )


def _retry(row, error):
    if row.attempts >= MAX_ATTEMPTS:
        _finish(row, Status.FAILED, error)
        return
    row.detail = error[:255]
    row.next_attempt_at = timezone.now() + CHECK_AFTER[-1] * 2 ** (row.attempts - 1)
    row.save()
    logger.warning(
        "youtube_send user=%s video=%s event=retry attempt=%s error=%r",
        row.account.user_id, row.video_id, row.attempts, error,
    )


def _check_later(row):
    # For a sent row, attempts counts the looks that found nothing.
    row.attempts += 1
    if row.attempts >= len(CHECK_AFTER):
        _finish(row, Status.UNCONFIRMED, row.detail)
        return
    row.next_attempt_at = timezone.now() + CHECK_AFTER[row.attempts]
    row.save()
    logger.info(
        "youtube_send user=%s video=%s event=not_listed_yet checks=%s",
        row.account.user_id, row.video_id, row.attempts,
    )


def _finish(row, status, detail=""):
    row.status = status
    row.detail = (detail or row.detail)[:255]
    row.next_attempt_at = None
    row.save()
    logger.log(
        logging.WARNING if status in (Status.FAILED, Status.UNCONFIRMED) else logging.INFO,
        "youtube_send user=%s video=%s event=%s detail=%r",
        row.account.user_id, row.video_id, status, row.detail,
    )


def is_echo(user, video_id, day):
    """Whether a history row for this day is only what Floppy itself sent.

    YouTube lists a write under the day it arrived, which after midnight is not
    the day the video was watched.
    """
    return (
        YouTubeHistoryExport.objects.filter(
            account__user=user, video_id=video_id, sent_at__date=day,
        )
        .exclude(day=day)
        .exists()
    )


def summary(account):
    """One short line per fact for the settings card."""
    counts = dict(
        account.exports.values_list("status").annotate(total=Count("pk")),
    )
    if not counts:
        return ""
    in_history = counts.get(Status.RECORDED, 0) + counts.get(Status.ALREADY_THERE, 0)
    waiting = sum(counts.get(name, 0) for name in (Status.WAITING, Status.PENDING, Status.SENT))
    problems = counts.get(Status.FAILED, 0) + counts.get(Status.UNCONFIRMED, 0)
    return f"In history: {in_history}\nWaiting: {waiting}\nNot confirmed: {problems}"
