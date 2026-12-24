"""Keep estimated YouTube play times clear of what was watched on other screens.

YouTube's history names a day, never a time, so the sync guesses: plays are
stacked back from the sync that first saw them. This moves those guesses, and
only those, out of the way of plays whose times are known.

It is worked out from stored data each time, and touches a day only when a
guess overlaps something, so repeating it changes nothing and a movie that
arrives later is taken into account by the next run.
"""

import datetime

from django.utils import timezone

from app.models import Episode, Movie, PodcastPlay, Sources, VideoPlay
from app.signals import batch_video_play_changes

# Room a video of unknown length is given, so several do not share one instant.
# Only for placing them: it is not counted as time watched.
UNKNOWN_LENGTH_SECONDS = 60
# Nothing is squeezed into a shorter break than this between two sessions.
SHORT_BREAK = datetime.timedelta(minutes=10)
# A longer start-to-end span is tracking over days, not one sitting.
LONGEST_SITTING = datetime.timedelta(hours=12)
# Episodes marked watched in one go share an instant; that is not when.
BULK_MARK = 3


def place_days(user_id, days, *, apply=True):
    """Move overlapping estimated plays on these days.

    @returns (play, old end, new end) for each play that moves.
    """
    moves = []
    with batch_video_play_changes():
        for day in sorted(set(days)):
            day_moves = _place_day(user_id, day)
            moves += day_moves
            if apply:
                for play, old, new in day_moves:
                    _move(play, old, new)
    return moves


def movable_plays(user_id):
    """Return the plays whose time is the sync's own guess."""
    return VideoPlay.objects.filter(
        video__user_id=user_id,
        video__item__source=Sources.YOUTUBE.value,
        from_history_sync=True,
        from_takeout=False,
        from_progress_report=False,
        observed_started_at__isnull=True,
        # Only a sync with one before it stacks plays; the others are dated
        # noon or "when seen" and have nothing to stack back from.
        window_start__isnull=False,
        window_end__isnull=False,
    )


def _place_day(user_id, day):
    day_start = _utc(datetime.datetime.combine(day, datetime.time()))
    day_end = _utc(
        datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time()),
    ) - datetime.timedelta(seconds=1)
    plays = [
        play
        for play in movable_plays(user_id).filter(history_day=day).select_related("video")
        # The same rule the sync used to stack it.
        if timezone.localdate(play.window_end) == day
        or day_start <= play.window_start <= day_end
    ]
    if not plays:
        return []
    # Newest first: the latest sync's plays, in the order YouTube listed them.
    plays.sort(key=lambda p: (-p.window_end.timestamp(), p.history_order or 0))

    screens, listening = _sessions(user_id, day_start, day_end)
    everything = _merge(screens + listening)
    if not any(
        _clash(play.end_date, _length(play), everything) for play in plays
    ):
        return []

    placed = _stack(plays, everything, day_start, day_end)
    if len(placed) < len(plays):
        # Not enough room: a podcast can be listened to over a video.
        placed = _stack(plays, _merge(screens), day_start, day_end)
    # What still does not fit keeps its time rather than being forced.
    return [
        (play, play.end_date, placed[play.pk])
        for play in plays
        if play.pk in placed and placed[play.pk] != play.end_date
    ]


def _stack(plays, busy, day_start, day_end):
    """Stack plays back through the free time, stopping when the day runs out."""
    placed = {}
    cursor = day_end
    for play in plays:
        length = _length(play)
        end = min(cursor, play.window_end, day_end)
        # Not before the previous sync, unless something was on then: YouTube
        # can list a watch late.
        floored = min(cursor, max(end, play.window_start))
        if _clash(floored, length, busy):
            while clash := _clash(end, length, busy):
                end = clash[0]
        else:
            end = floored
        if end - length < day_start:
            break
        placed[play.pk] = end
        cursor = end - length
    return placed


def _clash(end, length, busy):
    """Return the session a play ending at ``end`` would overlap, if any."""
    return next((s for s in busy if s[0] < end and s[1] > end - length), None)


def _length(play):
    length = play.video.length_seconds or 0
    seconds = min(play.progress, length) if play.progress and length else length
    return datetime.timedelta(seconds=seconds or UNKNOWN_LENGTH_SECONDS)


def _sessions(user_id, day_start, day_end):
    """Return (on screen, listening) intervals whose times can be trusted."""
    ends = {"end_date__gte": day_start, "end_date__lt": day_end + LONGEST_SITTING}
    fields = ("start_date", "end_date", "item__runtime_minutes")
    movies = list(Movie.objects.filter(user_id=user_id, **ends).values_list(*fields))
    episodes = list(
        Episode.objects.filter(
            related_season__related_tv__user_id=user_id, **ends,
        ).values_list(*fields),
    )
    marked = [end for _start, end, _runtime in episodes]
    episodes = [row for row in episodes if marked.count(row[1]) < BULK_MARK]

    screens = []
    for start, end, runtime in movies + episodes:
        if start and datetime.timedelta() < end - start <= LONGEST_SITTING:
            screens.append((start, end))
        # A date with no time is stored as midnight, or noon by some imports.
        elif runtime and not _placeholder(end):
            screens.append((end - datetime.timedelta(minutes=runtime), end))

    for play in VideoPlay.objects.filter(video__user_id=user_id, **ends).select_related("video"):
        length = play.video.length_seconds or 0
        if play.observed_started_at and play.observed_seconds:
            screens.append((
                play.observed_started_at,
                play.observed_started_at + datetime.timedelta(seconds=play.observed_seconds),
            ))
        elif play.takeout_times and length:
            for value in play.takeout_times:
                start = datetime.datetime.fromisoformat(value)
                screens.append((start, start + datetime.timedelta(seconds=length)))
        elif play.from_progress_report and play.progress:
            screens.append((play.end_date - datetime.timedelta(seconds=play.progress), play.end_date))

    listening = [
        (start, end)
        for start, end in PodcastPlay.objects.filter(
            podcast__user_id=user_id,
            start_date__isnull=False,
            is_end_date_inferred=False,
            **ends,
        ).values_list("start_date", "end_date")
        if datetime.timedelta() < end - start <= LONGEST_SITTING
    ]
    return screens, listening


def _placeholder(value):
    local = timezone.localtime(value)
    return local.hour in (0, 12) and not (local.minute or local.second or local.microsecond)


def _merge(intervals):
    """Join sessions separated by short breaks, latest first."""
    merged = []
    for start, end in sorted(intervals):
        if merged and start - merged[-1][1] < SHORT_BREAK:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [tuple(interval) for interval in reversed(merged)]


def _utc(value):
    return timezone.make_aware(value).astimezone(datetime.UTC)


def _move(play, old, new):
    video = play.video
    play.end_date = new
    play.save(update_fields=["end_date"])
    if video.end_date == old:
        video.end_date = max(video.plays.values_list("end_date", flat=True))
        video.save(update_fields=["end_date"])
