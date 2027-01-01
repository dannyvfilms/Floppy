"""Estimate YouTube watch time from source evidence outside the request path."""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from itertools import pairwise
from statistics import mean, median, stdev

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Prefetch, Q
from django.utils import timezone

from app.models import Episode, Movie, Sources, VideoPlay, YouTubePositionObservation
from app.models.video import COMPLETED_RATIO
from app.play_duration import (
    VIDEO_DAY_SECONDS,
    VIDEO_MAX_SYNC_WINDOW,
    tracked_video_play_seconds,
)
from app.services.video_format import effective_format

DAY_SECONDS = VIDEO_DAY_SECONDS
# Provisional eligibility cutoffs. Long gaps remain upper bounds, not samples.
MAX_SESSION_GAP = 30 * 60
MAX_SHORT_GAP = 3 * 60
MAX_SYNC_WINDOW = VIDEO_MAX_SYNC_WINDOW
# YouTube draws no resume bar below a tenth, so 10% only says "opened". Measured
# visits left there lasted well under a minute or two, whatever the length.
LOWEST_BAR_PERCENT = 10
GLANCE_SECONDS = 45
# YouTube reports no position for a Short. Most are played out, but the long ones
# are left early about half the time, so one nothing timed counts up to this.
MAX_UNTIMED_SHORT = 90
MIN_SAMPLES = 8
CHANNEL_PRIOR_SAMPLES = 16
PROFILE_SAMPLE = 4096
PROFILE_TTL = 5 * 60
RELIABLE_VIDEO_SOURCES = ("plex", "jellyfin", "emby", "kodi", "scrobble")


def _youtube_plays():
    return VideoPlay.objects.filter(video__item__source=Sources.YOUTUBE.value)


def _with_metadata(plays):
    return plays.select_related("video__item__video_game_tag")


def _format(play):
    tag = getattr(play.video.item, "video_game_tag", None)
    return effective_format(
        play.video.item,
        watch_url=play.video.watch_url,
        tag_format=tag.content_format if tag else "",
    )


def _runtime(play):
    tag = getattr(play.video.item, "video_game_tag", None)
    return play.video.length_seconds or (tag.runtime_seconds if tag else None)


def _day(play):
    return play.history_day or timezone.localtime(play.end_date).date()


def _events(plays):
    events = []
    for play in plays:
        if play.observed_started_at:
            events.append((play.observed_started_at, play.pk))
        if play.takeout_times:
            events.extend((datetime.fromisoformat(t), play.pk) for t in play.takeout_times)
        elif play.from_takeout and not play.from_progress_report:
            # A legacy merged report may have replaced Takeout's timestamp.
            events.append((play.end_date, play.pk))
    return sorted(set(events))


def _content_keys(play, formats, context):
    kind = formats[play.pk]
    runtime = _runtime(play) or 0
    bucket = bisect_right((300, 1200, 3600, 10800), runtime)
    channel = play.video.channel.strip().casefold()
    return [
        ("video", play.video.item_id, context),
        ("channel", channel, kind) if channel else None,
        ("context", kind, context) if context else None,
        ("range", kind, bucket),
        ("format", kind),
        ("youtube",),
    ]


def _contexts(plays, events, formats):
    contexts = {}
    sequences = [[(when, pk) for when, pk in events]]
    ordered = defaultdict(list)
    for play in plays:
        if play.history_order is not None and play.history_observed_at and play.history_day:
            ordered[play.history_observed_at, play.history_day].append(
                (play.history_order, play.pk),
            )
    sequences.extend(sorted(rows, reverse=True) for rows in ordered.values())
    for sequence in sequences:
        for (before, prev), (when, pk), (after, nxt) in zip(sequence, sequence[1:], sequence[2:], strict=False):
            if pk in contexts or pk in (prev, nxt):
                continue
            if isinstance(when, datetime) and (
                (when - before).total_seconds() > MAX_SESSION_GAP
                or (after - when).total_seconds() > MAX_SESSION_GAP
            ):
                continue
            contexts[pk] = (formats[prev], formats[nxt])
    return contexts


def _distribution(values, *, minimum=MIN_SAMPLES):
    """Summarize a sample once; use an empirical ceiling for skewed data."""
    if len(values) < minimum:
        return None
    values = sorted(values)
    center = median(values)
    mad = median(abs(v - center) for v in values)
    p80 = values[(len(values) - 1) * 4 // 5]
    return {
        "count": len(values),
        "median": center,
        "mean_plus_sd": mean(values) + (stdev(values) if len(values) > 1 else 0),
        "mad": mad,
        "p80": p80,
    }


def build_profile(user_id):
    """Use measured elapsed playback and attested gaps as separate observations."""
    plays = list(_with_metadata(
        _youtube_plays().filter(video__user_id=user_id)
        .filter(FILTER_PROFILE).order_by("-end_date", "-pk")[:PROFILE_SAMPLE]
    ))
    by_id = {p.pk: p for p in plays}
    formats = {p.pk: _format(p) for p in plays}
    events = _events(plays)
    contexts = _contexts(plays, events, formats)
    samples = defaultdict(list)
    days = defaultdict(int)
    for p in plays:
        duration = p.observed_seconds
        if duration is None:
            continue
        days[_day(p)] += duration
        for key in _content_keys(p, formats, contexts.get(p.pk)):
            if key:
                samples["duration", key].append(duration)
        if formats[p.pk] in ("live", "archive"):
            samples["duration", ("live_replay",)].append(duration)
        runtime = _runtime(p)
        if runtime and duration <= runtime:
            samples["completion", formats[p.pk]].append(duration / runtime)
        if runtime:
            samples["runtime", formats[p.pk]].append(runtime)

    session_start = None
    short_start = None
    short_count = 0
    for (a, pk), (b, next_pk) in pairwise(events):
        gap = (b - a).total_seconds()
        kind, next_kind = formats[pk], formats[next_pk]
        samples["time_of_day", kind].append(timezone.localtime(a).hour)
        if 0 < gap <= MAX_SESSION_GAP:
            samples["transition", kind, next_kind].append(gap)
            if kind != "short" or (next_kind == "short" and gap <= MAX_SHORT_GAP):
                for key in _content_keys(by_id[pk], formats, contexts.get(pk)):
                    if key:
                        samples["gap", key].append(gap)
            session_start = session_start or a
        elif gap > MAX_SESSION_GAP:
            if session_start:
                samples["session_span", "youtube"].append((a - session_start).total_seconds())
                session_start = None
            samples["session_gap", "youtube"].append(gap)
        if kind == next_kind == "short" and 0 < gap <= MAX_SHORT_GAP:
            short_start = short_start or a
            short_count += 1
        elif short_start:
            samples["short_run_count", "short"].append(short_count + 1)
            samples["short_run_span", "short"].append((a - short_start).total_seconds())
            short_start, short_count = None, 0
    samples["daily_observed", "youtube"] = list(days.values())
    return {
        key: value for key, rows in samples.items()
        if (value := _distribution(
            rows, minimum=1 if key[0] in ("duration", "gap") and key[1][0] == "channel" else MIN_SAMPLES,
        ))
    }


# Position is not elapsed playback and fabricated sync timestamps are not events.
FILTER_PROFILE = (
    Q(observed_seconds__isnull=False) | Q(observed_started_at__isnull=False) | Q(from_takeout=True)
)


def _typical(profile, play, formats, context, runtime, *, allow_gap):
    keys = _content_keys(play, formats, context)
    sparse = None
    sparse_gap = None
    for key in keys:
        if (
            key == ("youtube",) and formats[play.pk] in ("live", "archive")
            and (sample := profile.get(("duration", ("live_replay",))))
        ):
            if sparse:
                count = sparse["count"]
                value = (sparse["p80"] * count + sample["p80"] * CHANNEL_PRIOR_SAMPLES) / (count + CHANNEL_PRIOR_SAMPLES)
                return int(value), "profile_duration"
            return int(sample["p80"]), "profile_duration"
        if key and (sample := profile.get(("duration", key))):
            if key[0] == "channel" and sample["count"] < MIN_SAMPLES:
                sparse = sample
                continue
            if sparse:
                count = sparse["count"]
                value = (sparse["p80"] * count + sample["p80"] * CHANNEL_PRIOR_SAMPLES) / (count + CHANNEL_PRIOR_SAMPLES)
                return int(value), "profile_duration"
            return int(sample["p80"]), "profile_duration"
        if not sparse and allow_gap and key != ("youtube",) and key and (sample := profile.get(("gap", key))):
            # Navigation and idle time may be inside the interval. Use the
            # typical interval as a proxy and keep its distinct provenance.
            if key[0] == "channel" and sample["count"] < MIN_SAMPLES:
                sparse_gap = sample
                continue
            if sparse_gap:
                count = sparse_gap["count"]
                value = (sparse_gap["median"] * count + sample["median"] * CHANNEL_PRIOR_SAMPLES) / (count + CHANNEL_PRIOR_SAMPLES)
                return int(value), "profile_gap"
            return int(sample["median"]), "profile_gap"
    completion = profile.get(("completion", formats[play.pk]))
    if runtime and completion:
        return int(runtime * completion["median"]), "profile_completion"
    if sparse:
        return int(sparse["p80"]), "profile_duration"
    if sparse_gap:
        return int(sparse_gap["median"]), "profile_gap"
    if formats[play.pk] in ("live", "archive") and (sample := profile.get(("duration", ("live_replay",)))):
        return int(sample["p80"]), "profile_duration"
    return None, None


def _prepare_context(neighbors):
    """Derive all timeline facts once for a loaded block of viewing dates."""
    formats = {p.pk: _format(p) for p in neighbors}
    events = _events(neighbors)
    contexts = _contexts(neighbors, events, formats)
    boundaries = {}
    starts = {}
    direct = {p.pk: p.observed_started_at for p in neighbors if p.observed_started_at}
    playback_boundaries = set()
    for (a, pk), (b, next_pk) in pairwise(events):
        gap = int((b - a).total_seconds())
        # A video started more than once is bounded by its roomiest start.
        if pk != next_pk and a < b and gap >= boundaries.get(pk, 0):
            starts[pk] = a
            boundaries[pk] = gap
            if direct.get(pk) == a or direct.get(next_pk) == b:
                playback_boundaries.add(pk)
            else:
                playback_boundaries.discard(pk)
    for when, pk in events:
        starts.setdefault(pk, when)
    if events:
        # Nothing followed the newest start, so it was not cut off.
        boundaries.pop(events[-1][1], None)

    return formats, contexts, boundaries, starts, playback_boundaries


def _progress_estimate(samples, runtime, *, broadcast=False):
    """Credit plausible changes between observations of a finite video.

    @param broadcast - A replay's bar can jump to the live edge, so a jump too
        fast to have been played earns nothing.
    """
    total = 0
    previous = None
    for sample in samples:
        length = sample.runtime_seconds or runtime
        if sample.video_format == "live" or not length or sample.percent is None:
            previous = None
            continue
        position = length * sample.percent // 100
        if previous:
            old, when, old_length = previous
            elapsed = (sample.observed_at - when).total_seconds()
            delta = position - old
            if length == old_length and elapsed > 0 and delta > 0:
                # Allow percent rounding and ordinary playback speed.
                if delta <= elapsed * 2 + length / 100:
                    total += min(delta, int(elapsed * 2))
                elif not broadcast and elapsed <= MAX_SYNC_WINDOW:
                    # The viewer skipped ahead. They can have watched no longer
                    # than the time between the two syncs.
                    total += min(delta, int(elapsed))
        previous = position, sample.observed_at, length
    return total or None


def _opening_credit(play, position):
    """How much of a first seen position was watched on this day.

    @returns Seconds, or 0 when the bar only shows an earlier day's position.
    """
    # A single early position is as likely a preview as a sitting, so a later
    # watch is not reduced by it. A sustained earlier watch is a continuation.
    resumed = max((
        earlier for earlier, changes in getattr(play, "_earlier_positions", ())
        if changes > 1 or earlier > MAX_SYNC_WINDOW
    ), default=0)
    if position > resumed:
        return position - resumed
    finished = (_runtime(play) or 0) * COMPLETED_RATIO
    return 0 if position == resumed and position < finished else position


def _unsupported_opening(play, position, runtime, gap, start, kind):
    """Whether a first history position exceeds plausible playback in its sync window."""
    if (
        kind not in ("regular", "unknown") or not play.from_history_sync
        or play.from_progress_report or play.from_takeout
        or gap is not None or start is not None or not runtime
        or not getattr(play, "_position_samples", ())
        or not play.window_start or not play.window_end
    ):
        return False
    elapsed = (play.window_end - play.window_start).total_seconds()
    first = play._position_samples[0]
    if (
        not 0 < elapsed <= MAX_SYNC_WINDOW
        or not play.window_start <= first.observed_at <= play.window_end
        or _day(play) not in (
            timezone.localtime(play.window_start).date(), timezone.localtime(play.window_end).date(),
        )
    ):
        return False
    # A resume bar can predate this window. Earlier-day continuation is already
    # accounted for, and one percent permits rounding of the reported bar.
    return _opening_credit(play, position) > elapsed * 2 + runtime / 100


def _only_opened(play, position, runtime):
    """Whether the bar sits at YouTube's lowest mark, which is not a position."""
    samples = [s.percent for s in getattr(play, "_position_samples", ()) if s.percent]
    percent = max(samples) if samples else position * 100 / runtime
    return percent <= LOWEST_BAR_PERCENT


def _short_estimate(play, profile, formats, context, runtime):
    """Estimate a Short nothing timed. The sync lists it but never how far it got."""
    if not runtime:
        if getattr(play.video.item, "video_game_tag", None) is None:
            # Its length is still being looked up. A guess now would only be
            # replaced minutes later.
            return None, ["unknown"]
        seconds, reason = _typical(profile, play, formats, context, None, allow_gap=True)
        return seconds, [reason or "unknown"]
    seconds, reason = _typical(profile, play, formats, context, runtime, allow_gap=False)
    if seconds is None:
        seconds, reason = min(runtime, MAX_UNTIMED_SHORT), "runtime"
        if runtime > seconds:
            reason = "short_cap"
    evidence = [reason]
    seconds = min(seconds, runtime)
    if play.progress and play.progress < seconds:
        seconds = play.progress
        evidence.append("position_bound")
    return seconds, evidence


def _live_visit_estimate(play, profile, formats, context, companions):
    """Estimate a live visit nothing timed from what was watched around it.

    YouTube lists a day's Shorts apart from its other videos, so list order
    cannot show that a stream came up between two Shorts. Arriving in the same
    sync as mostly Shorts can.
    """
    shorts = [p for p in companions if formats[p.pk] == "short"]
    if context == ("short", "short") or len(shorts) * 2 > len(companions):
        runtimes = [min(r, MAX_UNTIMED_SHORT) for p in shorts if (r := _runtime(p))]
        usual = profile.get(("duration", ("format", "short"))) or profile.get(("gap", ("format", "short")))
        if runtimes or usual:
            return int(median(runtimes) if runtimes else usual["median"]), ["nearby_shorts"]
    seconds, reason = _typical(profile, play, formats, context, None, allow_gap=True)
    return seconds, [reason or "unknown"]


def estimate_day(plays, neighbors, interruptions, profile, *, prepared=None):
    """Estimate a complete viewing date, regardless of page or channel filters."""
    formats, contexts, boundaries, starts, playback_boundaries = (
        _prepare_context(neighbors) if prepared is None else prepared
    )
    results = {}
    uncertain = set()
    positions = set()
    windowed = defaultdict(list)
    for p in plays:
        if p.window_start and p.window_end:
            windowed[p.window_start, p.window_end].append(p)
    # How long this viewer's sittings run, never less than the session limit.
    sitting = max(MAX_SESSION_GAP, profile.get(("session_span", "youtube"), {}).get("p80", 0))
    for p in plays:
        runtime = _runtime(p)
        kind = formats[p.pk]
        gap = boundaries.get(p.pk)
        start = starts.get(p.pk)
        if p.observed_seconds is not None:
            results[p.pk] = (p.observed_seconds, ["observed"])
            continue
        samples = getattr(p, "_position_samples", ())
        # A video may be classified as an archive after a live visit.
        seen_live = any(sample.video_format == "live" for sample in samples)
        broadcast = seen_live or kind in ("live", "archive")
        progression = _progress_estimate(samples, runtime, broadcast=broadcast)
        if progression:
            # What was already on the bar when the video was first seen.
            first = samples[0]
            if first.percent and runtime and not seen_live:
                opening = runtime * first.percent // 100
                window = (p.window_end - p.window_start).total_seconds() if p.window_start and p.window_end else 0
                if (
                    not _unsupported_opening(p, opening, runtime, gap, start, kind)
                    and (not broadcast or (
                        first.observed_at == p.window_end and opening <= window <= MAX_SYNC_WINDOW
                    ))
                ):
                    progression += _opening_credit(p, opening)
            results[p.pk] = (progression, ["position_change"])
            positions.add(p.pk)
            continue
        if seen_live:
            kind = "live"
        # A long replay's bar fills at once, so on its own it is a visit too.
        unplayed_replay = kind == "archive" and (runtime or 0) > MAX_SESSION_GAP
        if unplayed_replay and gap is None and p.progress and _only_opened(p, p.progress, runtime):
            results[p.pk] = (GLANCE_SECONDS, ["lowest_bar"])
            positions.add(p.pk)
            continue
        if gap is None and start is None and (kind == "live" or unplayed_replay):
            companions = [other for other in windowed.get((p.window_start, p.window_end), ()) if other.pk != p.pk]
            results[p.pk] = _live_visit_estimate(p, profile, formats, contexts.get(p.pk), companions)
            uncertain.add(p.pk)
            continue
        if gap is None and start is None and kind == "short" and p.from_history_sync:
            results[p.pk] = _short_estimate(p, profile, formats, contexts.get(p.pk), runtime)
            uncertain.add(p.pk)
            continue
        # A reported position is more specific than a viewing profile. Keep a
        # real earlier boundary when one exists, and never count a live edge as
        # elapsed playback. Position remains a proxy for watch time. A livestream
        # replay reports a full bar however little of it was played, so only a
        # replay short enough for one sitting may use its position.
        if (
            p.progress and runtime and 0 < runtime < DAY_SECONDS
            and (
                kind in ("regular", "short", "unknown")
                or (kind == "archive" and runtime <= MAX_SESSION_GAP)
            )
        ):
            position = min(p.progress, runtime)
            if (gap is None or gap >= runtime) and _only_opened(p, position, runtime):
                results[p.pk] = (min(position, GLANCE_SECONDS), ["lowest_bar"])
                positions.add(p.pk)
                continue
            if gap is None:
                first = samples[0] if samples else None
                opening = runtime * first.percent // 100 if first and first.percent else position
                if _unsupported_opening(p, opening, runtime, gap, start, kind):
                    results[p.pk] = (None, ["unknown"])
                    uncertain.add(p.pk)
                    continue
                position = _opening_credit(p, position)
                if not position:
                    results[p.pk] = (None, ["unknown"])
                    uncertain.add(p.pk)
                    continue
            if gap is None or gap >= runtime:
                evidence = ["resume_position"]
                # A replay's position is a proxy, so a media-server play that
                # started first still ends it, as for any other replay.
                index = bisect_right(interruptions, start) if kind == "archive" and start else None
                if index is not None and index < len(interruptions):
                    available = int((interruptions[index] - start).total_seconds())
                    if available < position:
                        position, evidence = available, [*evidence, "other_video"]
                results[p.pk] = (position, evidence)
                positions.add(p.pk)
                continue
        position_conflict = (
            p.progress and not p.from_progress_report and gap is not None
            and gap <= MAX_SESSION_GAP and p.progress > gap
        )
        # A runtime which closely fits a real interval can support an extended
        # watch. A long silence or a synthetic history date cannot do so.
        fits = runtime and gap and runtime <= gap <= runtime + MAX_SESSION_GAP
        extreme = (runtime or 0) >= DAY_SECONDS or kind == "live"
        # The next video started first, so this one cannot have finished. For
        # a day-long or live video a long silence is not a measure of watching.
        overrun = bool(
            runtime and gap is not None and gap < runtime
            and (not extreme or gap <= sitting)
        )
        archive = kind == "archive" and not fits
        if runtime and not p.progress and not position_conflict and not overrun and (
            fits or not (extreme or archive)
        ):
            results[p.pk] = (runtime, ["runtime"])
            continue
        context = contexts.get(p.pk)
        plausible_gap = MAX_SHORT_GAP if kind == "short" else MAX_SESSION_GAP
        interval = "playback_interval" if p.pk in playback_boundaries else "takeout_interval"
        seconds, reason = None, None
        if gap is not None and (gap <= plausible_gap or overrun):
            # This play's own interval beats what is typical of other plays.
            seconds, evidence = gap, [interval]
        else:
            if runtime or context or kind != "unknown":
                seconds, reason = _typical(profile, p, formats, context, runtime, allow_gap=True)
            evidence = [reason] if reason else []
            if gap is not None and seconds is not None:
                seconds = min(seconds, gap)
                evidence.append(interval)
        if runtime and kind != "live":
            if seconds is not None:
                seconds = min(seconds, runtime)
            elif (
                not position_conflict and not overrun and not (extreme or archive)
            ) or (archive and not extreme and runtime <= MAX_SESSION_GAP):
                seconds, evidence = runtime, ["runtime"]
        # A resume position can bound a plausible estimate for a finite video.
        # Live positions may be at the broadcast edge and carry no elapsed time.
        if (
            p.progress and runtime and kind in ("regular", "short", "unknown")
            and seconds is not None and p.progress < seconds
            and evidence[0] in ("runtime", "profile_duration", "profile_gap", "profile_completion")
        ):
            seconds = p.progress
            evidence.append("position_bound")
        if start and (extreme or archive or overrun or not runtime):
            index = bisect_right(interruptions, start)
            if index < len(interruptions):
                available = int((interruptions[index] - start).total_seconds())
                if seconds is not None and available < seconds:
                    seconds = available
                    evidence.append("other_video")
                elif seconds is None and gap and available < gap and (
                    timezone.localtime(interruptions[index]).date() == _day(p)
                ):
                    seconds = min(available, runtime) if runtime else available
                    evidence.append("other_video")
        results[p.pk] = (seconds, evidence or ["unknown"])
        # A video left within one sitting is measured by its own start times,
        # so a daily or sync budget must not scale it down further.
        measured = overrun and gap <= MAX_SESSION_GAP
        if results[p.pk][1] != ["runtime"] and not measured:
            uncertain.add(p.pk)

    # History order is useful only within one provider observation. Real starts
    # can bound the group between them; the fetch time is never a playback time.
    ordered = defaultdict(list)
    for p in neighbors:
        if p.history_order is not None and p.history_observed_at and p.history_day:
            ordered[p.history_observed_at, p.history_day].append(p)
    for group in ordered.values():
        group.sort(key=lambda p: p.history_order, reverse=True)
        times = defaultdict(list)
        for when, pk in _events(group):
            times[pk].append(when)
        anchors = [(i, times[p.pk][0]) for i, p in enumerate(group) if len(times[p.pk]) == 1]
        for (i, start), (j, end) in pairwise(anchors):
            width = int((end - start).total_seconds())
            ids = [p.pk for p in group[i:j] if p.pk in results]
            if ids and 0 < width <= MAX_SESSION_GAP:
                _share_budget(results, ids, uncertain | positions, width, "history_order_window")

    windows = defaultdict(list)
    for p in plays:
        if p.window_start and p.window_end:
            width = (p.window_end - p.window_start).total_seconds()
            if 0 < width <= MAX_SYNC_WINDOW and _day(p) in (
                timezone.localtime(p.window_start).date(), timezone.localtime(p.window_end).date(),
            ):
                windows[p.window_start, p.window_end].append(p.pk)
    for (start, end), ids in windows.items():
        # Clip midnight-spanning syncs to the viewing date before allocating.
        day_start = timezone.make_aware(datetime.combine(_day(plays[0]), time.min))
        day_end = day_start + timedelta(days=1)
        available = max(0, int((min(end, day_end) - max(start, day_start)).total_seconds()))
        proxies = {}
        for p in windowed[start, end]:
            if p.pk in positions and p.pk in ids:
                first = next(iter(getattr(p, "_position_samples", ())), None)
                opening = (_runtime(p) or 0) * (first.percent or 0) // 100 if first else results[p.pk][0]
                proxies[p.pk] = min(results[p.pk][0], opening, available)
        _share_budget(results, ids, uncertain, available, "sync_window", proxies)

    daily = profile.get(("daily_observed", "youtube"))
    if daily:
        _share_budget(results, list(results), uncertain, int(daily["p80"]), "daily_profile")
    return results


def _share_budget(results, ids, uncertain, available, reason, proxies=None):
    """Scale uncertain estimates down to the time available. Unused time is idle.

    @param proxies - Position based seconds that fell inside the interval, by
        play. They share the time with the estimates instead of claiming it
        first, because a long watch can run far past the interval it began in.
    """
    proxies = proxies or {}
    strong = sum(results[pk][0] or 0 for pk in ids if pk not in uncertain and pk not in proxies)
    remaining = max(0, available - strong)
    estimates = {
        pk: results[pk][0] for pk in ids
        if pk in uncertain and results[pk][0] is not None
    }
    total = sum(estimates.values()) + sum(proxies.values())
    if total > remaining:
        for pk, seconds in estimates.items():
            results[pk] = (seconds * remaining // total, [*results[pk][1], reason])


def _interruptions(user_id, lower, upper):
    filters = {
        "start_date__gte": lower, "start_date__lt": upper,
        "end_date__gt": F("start_date"), "entry_source__in": RELIABLE_VIDEO_SOURCES,
    }
    movies = Movie.objects.filter(user_id=user_id, **filters).values_list("start_date", flat=True)
    episodes = Episode.objects.filter(
        related_season__related_tv__user_id=user_id, **filters,
    ).values_list("start_date", flat=True)
    return sorted(set(movies) | set(episodes))


def _attach_earlier_positions(user_id, plays):
    """Give sampled plays the positions their video reached on earlier days."""
    sampled = [p for p in plays if p._position_samples]
    if not sampled:
        return
    earlier = defaultdict(list)
    for video_id, day, progress, changes in (
        _youtube_plays()
        .filter(video__user_id=user_id, video_id__in={p.video_id for p in sampled}, progress__gt=0)
        .annotate(changes=Count("position_observations"))
        .values_list("video_id", "history_day", "progress", "changes")
    ):
        if day:
            earlier[video_id].append((day, progress, changes))
    for p in sampled:
        p._earlier_positions = [
            (progress, changes) for day, progress, changes in earlier[p.video_id] if day < _day(p)
        ]


def profile_key(user_id):
    """Cache key of the viewing habits estimates are made from."""
    return f"youtube-duration-profile:v4:{user_id}"


def announce_duration_change(user_id, days, *, reason):
    """Refresh every total built from these days after a bulk duration write."""
    from app.services.youtube_game_watch import invalidate_watch_summaries
    from app.signals import _handle_media_cache_change, _history_specs

    invalidate_watch_summaries(user_id)
    _handle_media_cache_change(
        user_id, "video", reason=reason,
        history_specs=_history_specs(days), statistics_day_values=days,
        history_dates_may_have_moved=False,
    )


def reconcile_days(user_id, days, *, metrics=None):
    """Persist estimates in date blocks, and invalidate effective duration changes."""
    from app.history_cache import history_day_key
    from app.history_cache_lifecycle import invalidate_history_days

    key = profile_key(user_id)
    profile = cache.get(key)
    if profile is None:
        profile = build_profile(user_id)
        cache.set(key, profile, PROFILE_TTL)
    metrics = Counter() if metrics is None else metrics
    changed_days = set()
    evidence_days = set()
    changed_count = 0
    # Coalesce nearby dates, without loading an entire sparse history at once.
    blocks = []
    for day in sorted(set(days)):
        if blocks and day - blocks[-1][0] < timedelta(days=7):
            blocks[-1].append(day)
        else:
            blocks.append([day])
    for block in blocks:
        lower = timezone.make_aware(datetime.combine(block[0] - timedelta(days=1), time.min))
        upper = timezone.make_aware(datetime.combine(block[-1] + timedelta(days=2), time.min))
        with transaction.atomic():
            neighbors = list(_with_metadata(
                _youtube_plays().filter(video__user_id=user_id, end_date__gte=lower, end_date__lt=upper)
                .order_by("pk")
            ).prefetch_related(Prefetch(
                "position_observations",
                queryset=YouTubePositionObservation.objects.order_by("observed_at"),
                to_attr="_position_samples",
            )))
            by_day = defaultdict(list)
            for p in neighbors:
                by_day[_day(p)].append(p)
            _attach_earlier_positions(user_id, neighbors)
            prepared = None
            changed = []
            for day in block:
                plays = by_day[day]
                if not plays:
                    continue
                if prepared is None:
                    interruptions = _interruptions(user_id, lower, upper)
                    prepared = _prepare_context(neighbors)
                metrics["dates_examined"] += 1
                results = estimate_day(plays, neighbors, interruptions, profile, prepared=prepared)
                for p in plays:
                    seconds, evidence = results[p.pk]
                    metrics["plays_examined"] += 1
                    metrics["previously_unreconciled"] += int(not p.duration_evidence)
                    if (p.estimated_seconds, p.duration_evidence) == (seconds, evidence):
                        continue
                    before = tracked_video_play_seconds(p)
                    p.estimated_seconds, p.duration_evidence = seconds, evidence
                    after = tracked_video_play_seconds(p)
                    changed.append(p)
                    metrics.update(f"evidence_{reason}" for reason in evidence)
                    if before == after:
                        metrics["evidence_only"] += 1
                        evidence_days.add(history_day_key(p.end_date))
                        continue
                    metrics["effective_changed"] += 1
                    metrics["from_unknown"] += int(before is None)
                    metrics["to_unknown"] += int(after is None)
                    delta = (after or 0) - (before or 0)
                    if delta > 0:
                        metrics["increased"] += 1
                        metrics["seconds_added"] += delta
                    elif delta < 0:
                        metrics["decreased"] += 1
                        metrics["seconds_removed"] -= delta
                    metrics["extreme_reduced"] += int(
                        before is not None and before >= DAY_SECONDS and delta < 0
                    )
                    changed_days.add(history_day_key(p.end_date))
            if changed:
                VideoPlay.objects.bulk_update(changed, ["estimated_seconds", "duration_evidence"])
                changed_count += len(changed)
    if evidence_days - changed_days - {None}:
        invalidate_history_days(user_id, evidence_days - changed_days - {None},
                                reason="youtube_duration_evidence")
    days = sorted(changed_days - {None})
    if days:
        metrics["dates_invalidated"] += len(days)
        for name, value, compare in (
            ("oldest_date", days[0], min), ("newest_date", days[-1], max),
        ):
            metrics[name] = compare(metrics.get(name, value), value)
        announce_duration_change(user_id, days, reason="youtube_duration_change")
    return changed_count
