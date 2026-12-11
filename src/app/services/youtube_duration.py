"""Estimate YouTube watch time from source evidence outside the request path."""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from itertools import pairwise
from statistics import mean, median, stdev

from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from app.models import Episode, Movie, Sources, VideoPlay
from app.play_duration import video_play_seconds
from app.services.video_format import effective_format

DAY_SECONDS = 24 * 60 * 60
# Provisional eligibility cutoffs. Long gaps remain upper bounds, not samples.
MAX_SESSION_GAP = 30 * 60
MAX_SHORT_GAP = 3 * 60
MAX_SYNC_WINDOW = 30 * 60
MIN_SAMPLES = 8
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


def _distribution(values):
    """Summarize a sample once; use an empirical ceiling for skewed data."""
    if len(values) < MIN_SAMPLES:
        return None
    values = sorted(values)
    center = median(values)
    mad = median(abs(v - center) for v in values)
    p80 = values[(len(values) - 1) * 4 // 5]
    return {
        "count": len(values),
        "median": center,
        "mean_plus_sd": mean(values) + stdev(values),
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
    return {key: value for key, rows in samples.items() if (value := _distribution(rows))}


# Position is not elapsed playback and fabricated sync timestamps are not events.
FILTER_PROFILE = (
    Q(observed_seconds__isnull=False) | Q(observed_started_at__isnull=False) | Q(from_takeout=True)
)


def _typical(profile, play, formats, context, runtime, *, allow_gap):
    keys = _content_keys(play, formats, context)
    for key in keys:
        if key and (sample := profile.get(("duration", key))):
            return int(sample["p80"]), "profile_duration"
        if allow_gap and key != ("youtube",) and key and (sample := profile.get(("gap", key))):
            # Navigation and idle time may be inside the interval. Use the
            # typical interval as a proxy and keep its distinct provenance.
            return int(sample["median"]), "profile_gap"
    completion = profile.get(("completion", formats[play.pk]))
    if runtime and completion:
        return int(runtime * completion["median"]), "profile_completion"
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


def estimate_day(plays, neighbors, interruptions, profile, *, prepared=None):
    """Estimate a complete viewing date, regardless of page or channel filters."""
    formats, contexts, boundaries, starts, playback_boundaries = (
        _prepare_context(neighbors) if prepared is None else prepared
    )
    results = {}
    uncertain = set()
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
        position_conflict = (
            p.progress and not p.from_progress_report and gap is not None
            and gap <= MAX_SESSION_GAP and p.progress > gap
        )
        if p.progress and not position_conflict:
            results[p.pk] = (video_play_seconds(p.progress, runtime), ["position"])
            continue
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
        if runtime and not position_conflict and not overrun and (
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
        if runtime:
            if seconds is not None:
                seconds = min(seconds, runtime)
            elif archive and not extreme and runtime <= MAX_SESSION_GAP:
                seconds, evidence = runtime, ["runtime"]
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
        known_outliers = {p.pk for p in plays if _runtime(p) or formats[p.pk] == "live"}
        _share_budget(results, ids, uncertain, available, "sync_window", known_outliers)

    daily = profile.get(("daily_observed", "youtube"))
    if daily:
        _share_budget(results, list(results), uncertain, int(daily["p80"]), "daily_profile")
    return results


def _share_budget(results, ids, uncertain, available, reason, known_outliers=()):
    strong = sum(results[pk][0] or 0 for pk in ids if pk not in uncertain)
    remaining = max(0, available - strong)
    estimates = {
        pk: results[pk][0] for pk in ids
        if pk in uncertain and results[pk][0] is not None
    }
    total = sum(estimates.values())
    if total > remaining:
        for pk, seconds in estimates.items():
            results[pk] = (seconds * remaining // total, [*results[pk][1], reason])
    elif known_outliers:
        unknown = [pk for pk in ids if pk in uncertain and results[pk][0] is None]
        # A window is an upper bound. It can bound a single unmeasured outlier
        # after ordinary runtimes, but cannot infer a split among unknown plays.
        if len(unknown) == 1 and unknown[0] in known_outliers and remaining > total:
            results[unknown[0]] = (remaining - total, [reason])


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


def profile_key(user_id):
    """Cache key of the viewing habits estimates are made from."""
    return f"youtube-duration-profile:v1:{user_id}"


def reconcile_days(user_id, days, *, metrics=None):
    """Persist estimates in date blocks, and invalidate effective duration changes."""
    from app.history_cache import history_day_key
    from app.services.youtube_game_watch import invalidate_watch_summaries
    from app.signals import _handle_media_cache_change, _history_specs

    key = profile_key(user_id)
    profile = cache.get(key)
    if profile is None:
        profile = build_profile(user_id)
        cache.set(key, profile, PROFILE_TTL)
    metrics = Counter() if metrics is None else metrics
    changed_days = set()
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
            ))
            by_day = defaultdict(list)
            for p in neighbors:
                by_day[_day(p)].append(p)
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
                    runtime = _runtime(p)
                    before = video_play_seconds(
                        p.progress, runtime, observed=p.observed_seconds,
                        estimated=p.estimated_seconds, evidence=p.duration_evidence,
                    )
                    after = video_play_seconds(
                        p.progress, runtime, observed=p.observed_seconds,
                        estimated=seconds, evidence=evidence,
                    )
                    p.estimated_seconds, p.duration_evidence = seconds, evidence
                    changed.append(p)
                    metrics.update(f"evidence_{reason}" for reason in evidence)
                    if before == after:
                        metrics["evidence_only"] += 1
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
    days = sorted(changed_days - {None})
    if days:
        metrics["dates_invalidated"] += len(days)
        for name, value, compare in (
            ("oldest_date", days[0], min), ("newest_date", days[-1], max),
        ):
            metrics[name] = compare(metrics.get(name, value), value)
        invalidate_watch_summaries(user_id)
        _handle_media_cache_change(
            user_id, "video", reason="youtube_duration_change",
            history_specs=_history_specs(days), statistics_day_values=days,
            history_dates_may_have_moved=False,
        )
    return changed_count
