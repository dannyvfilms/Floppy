"""Inspect YouTube duration evidence without changing it."""

import json
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date, datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import Prefetch
from django.utils import timezone

from app.models import StatisticsSnapshot, YouTubePositionObservation
from app.play_duration import tracked_video_play_seconds
from app.services.youtube_duration import (
    _attach_earlier_positions,
    _day,
    _events,
    _format,
    _interruptions,
    _with_metadata,
    _youtube_plays,
    build_profile,
    estimate_day,
)

MAX_PLAYS = 1000


class Command(BaseCommand):
    """Report persisted and freshly estimated durations without writing estimates."""

    help = "Explain selected YouTube durations. Read only; the JSON is private."
    requires_system_checks = []

    def add_arguments(self, parser):
        """Limit emitted plays while retaining the entire viewing day's evidence."""
        parser.add_argument("--user-id", type=int, required=True)
        parser.add_argument("--channel", action="append")
        parser.add_argument("--play-id", type=int, action="append")
        parser.add_argument("--video-id", action="append")
        parser.add_argument("--from-day", type=date.fromisoformat)
        parser.add_argument("--through-day", type=date.fromisoformat)
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        """Print source evidence and proposed corrections without using cached profiles."""
        limit = options["limit"]
        if not 1 <= limit <= MAX_PLAYS:
            msg = f"--limit must be between 1 and {MAX_PLAYS}."
            raise CommandError(msg)
        sqlite = connection.vendor == "sqlite"
        if sqlite:
            with connection.cursor() as cursor:
                cursor.execute("PRAGMA query_only = ON")
        try:
            self._report(limit, options)
        finally:
            if sqlite:
                with connection.cursor() as cursor:
                    cursor.execute("PRAGMA query_only = OFF")

    def _report(self, limit, options):
        user_id = options["user_id"]
        plays = _youtube_plays().filter(video__user_id=user_id)
        candidates = plays
        for option, field in (
            ("channel", "video__channel__in"), ("play_id", "pk__in"),
            ("video_id", "video__item__media_id__in"),
        ):
            if options[option]:
                candidates = candidates.filter(**{field: options[option]})
        if options["from_day"]:
            candidates = candidates.filter(end_date__date__gte=options["from_day"])
        if options["through_day"]:
            candidates = candidates.filter(end_date__date__lte=options["through_day"])
        selected = list(_with_metadata(candidates).order_by("-end_date", "-pk")[:limit])
        by_day = {}
        for play in selected:
            by_day.setdefault(_day(play), []).append(play)

        profile = build_profile(user_id)
        result = []
        for day, requested in sorted(by_day.items()):
            lower = timezone.make_aware(datetime.combine(day - timedelta(days=1), time.min))
            upper = timezone.make_aware(datetime.combine(day + timedelta(days=2), time.min))
            neighbors = list(_with_metadata(plays.filter(end_date__gte=lower, end_date__lt=upper))
                             .prefetch_related(Prefetch(
                                 "position_observations",
                                 queryset=YouTubePositionObservation.objects.order_by("observed_at"),
                                 to_attr="_position_samples",
                             )))
            _attach_earlier_positions(user_id, neighbors)
            interruptions = _interruptions(user_id, lower, upper)
            proposed = estimate_day([p for p in neighbors if _day(p) == day],
                                    neighbors, interruptions, profile)
            events = _events(neighbors)
            effective_times = [when for when, _ in events]
            starts = {pk: when for when, pk in events}
            for play in requested:
                tag = getattr(play.video.item, "video_game_tag", None)
                start = starts.get(play.pk)
                intervals = {}
                if start:
                    index = bisect_left(effective_times, start)
                    after = bisect_right(effective_times, start)
                    other = bisect_right(interruptions, start)
                    for key, values, pos in (
                        ("previous_youtube", effective_times, index - 1),
                        ("next_youtube", effective_times, after),
                        ("next_other_video", interruptions, other),
                    ):
                        if 0 <= pos < len(values):
                            intervals[key] = {"at": values[pos], "offset_seconds": (
                                values[pos] - start
                            ).total_seconds()}
                result.append({
                    "play_id": play.pk, "provider_id": play.video.item.media_id,
                    "title": play.video.item.title, "channel": play.video.channel,
                    "day": day, "end_date": play.end_date, "format": _format(play),
                    "reported_runtime": play.video.length_seconds,
                    "enriched_runtime": tag.runtime_seconds if tag else None,
                    "position": play.progress, "observed": play.observed_seconds,
                    "observed_started_at": play.observed_started_at,
                    "from_takeout": play.from_takeout, "takeout_times": play.takeout_times,
                    "from_progress_report": play.from_progress_report,
                    "from_history_sync": play.from_history_sync, "history_order": play.history_order,
                    "window": [play.window_start, play.window_end], "intervals": intervals,
                    "reconciled": bool(play.duration_evidence), "estimate": play.estimated_seconds,
                    "evidence": play.duration_evidence, "effective": tracked_video_play_seconds(play),
                    "proposed": proposed.get(play.pk),
                })

        self.stdout.write(json.dumps({
            "user_id": user_id, "matched": candidates.count(), "limit": limit,
            "profile_counts": Counter(key[0] for key in profile),
            "profile": [{"key": key, **value} for key, value in profile.items()],
            "snapshots": list(StatisticsSnapshot.objects.filter(user_id=user_id).values(
                "range_name", "generation", "built_at", "built_day",
            )),
            "plays": result,
        }, default=str, indent=2))
