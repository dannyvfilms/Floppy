"""Sittings within a podcast listen, and the rows History and Statistics read.

``listen_rows`` is the one answer to "what was listened to in this span": a play
with sittings contributes each sitting at its real time, any other play
contributes itself at its end date.
"""

from datetime import timedelta
from typing import NamedTuple

from django.db.models import F, OuterRef, Subquery, Value

from app.models import PodcastListenSession, PodcastPlay, Status
from users.templatetags.user_tags import user_time_format

# A new stretch starting this soon after the last one is the same sitting. Longer
# than the check interval, so listening straight through stays one row.
SAME_SITTING_GAP = timedelta(minutes=20)
# Shorter than this is a seek or a rounding wobble, not listening.
MIN_SITTING_SECONDS = 30
# The fastest playback speed Pocket Casts offers. A position that moved further
# than this since the last sitting was skipped over, not heard.
MAX_PLAYBACK_SPEED = 3


class ListenRow(NamedTuple):
    """One listening entry: a sitting, or a whole play that has none."""

    podcast_id: int
    start_date: object
    end_date: object
    id: str
    # Minutes of this sitting; None for a whole play.
    minutes: int | None
    is_end_date_inferred: bool
    counts_as_play: bool


def heard(row, podcast, user):
    """Return ``(minutes, time range)`` for a row's History entry.

    A whole play has the tracker's progress and no time range.
    """
    if row.minutes is None:
        return podcast.progress or 0, None
    start = user_time_format(row.start_date, user)
    end = user_time_format(row.end_date, user)
    return row.minutes, f"{start}–{end}"  # noqa: RUF001 - time range


def record_sitting(play, ended_at, seconds):
    """Add ``seconds`` of listening ending at ``ended_at``, or extend a sitting."""
    last = play.sittings.order_by("-ended_at").first()
    if last:
        if ended_at <= last.ended_at:
            return None
        elapsed = (ended_at - last.ended_at).total_seconds()
        seconds = min(seconds, int(elapsed * MAX_PLAYBACK_SPEED))
    if seconds < MIN_SITTING_SECONDS:
        return None

    started_at = ended_at - timedelta(seconds=seconds)
    if last and started_at - last.ended_at <= SAME_SITTING_GAP:
        last.ended_at = ended_at
        last.seconds += seconds
        last.save(update_fields=["ended_at", "seconds"])
        return last
    if last:
        started_at = max(started_at, last.ended_at)
    return PodcastListenSession.objects.create(
        play=play,
        started_at=started_at,
        ended_at=ended_at,
        seconds=seconds,
    )


def sittings_for(user):
    """Return the user's sittings."""
    return PodcastListenSession.objects.filter(play__podcast__user=user)


def listen_rows(user, start=None, end=None):
    """Return the listening entries ending in ``[start, end)``."""
    plays = PodcastPlay.objects.filter(
        podcast__user=user,
        end_date__isnull=False,
        sittings__isnull=True,
    )
    latest = PodcastListenSession.objects.filter(play=OuterRef("play")).order_by(
        "-ended_at",
    )
    sittings = sittings_for(user).annotate(
        latest_id=Subquery(latest.values("id")[:1]),
    )
    if start is not None:
        plays = plays.filter(end_date__gte=start)
        sittings = sittings.filter(ended_at__gte=start)
    if end is not None:
        plays = plays.filter(end_date__lt=end)
        sittings = sittings.filter(ended_at__lt=end)

    # One UNION query: Statistics calls this once per chunk of days and its
    # request has a query budget. Both sides list their columns in one order.
    plays = plays.annotate(
        seconds=Value(-1),
        play_status=F("status"),
        latest_id=Value(0),
    ).values_list(
        "podcast_id",
        "start_date",
        "end_date",
        "id",
        "is_end_date_inferred",
        "seconds",
        "play_status",
        "latest_id",
    )
    sittings = sittings.annotate(inferred=Value(False)).values_list(
        "play__podcast_id",
        "started_at",
        "ended_at",
        "id",
        "inferred",
        "seconds",
        "play__status",
        "latest_id",
    )
    rows = []
    for row in (
        plays.order_by().union(sittings.order_by(), all=True).iterator(chunk_size=1000)
    ):
        podcast_id, start_date, end_date, pk, inferred, seconds, status, last = row
        if seconds < 0:  # a whole play
            rows.append(
                ListenRow(
                    podcast_id,
                    start_date,
                    end_date,
                    str(pk),
                    None,
                    bool(inferred),
                    True,
                ),
            )
            continue
        rows.append(
            ListenRow(
                podcast_id,
                start_date,
                end_date,
                f"sitting-{pk}",
                max(1, round(seconds / 60)),
                False,
                status == Status.COMPLETED.value and pk == last,
            ),
        )
    return rows
