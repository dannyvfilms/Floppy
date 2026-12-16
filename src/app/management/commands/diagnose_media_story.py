"""Inspect Your Media Story candidates, scores and selection decisions.

Development diagnostic only: rebuilds one range's scoring inputs through the
same day walk and prints the full diagnostic report. Normal Statistics
responses never carry the diagnostics block.
"""

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from app import statistics_cache
from app.management.commands.simulate_media_story import build_story_report
from app.statistics_aggregator import collect_media_story_collector
from app.statistics_trends import (
    export_media_story_snapshot,
    replay_media_story_snapshot,
)


class Command(BaseCommand):
    """Print the Media Story diagnostics for one user and range as JSON."""

    help = "Explain Your Media Story selection. Read only apart from day-cache builds."
    requires_system_checks = []

    def add_arguments(self, parser):
        """Accept a user, optional predefined range and candidate limit."""
        parser.add_argument("--user-id", type=int, required=True)
        parser.add_argument("--range-name", default=None)
        parser.add_argument("--candidates", type=int, default=50)
        parser.add_argument("--scope", default="all")

    def handle(self, *args, **options):
        """Rebuild the range inputs with diagnostics and print them."""
        user_model = get_user_model()
        try:
            user = user_model.objects.get(id=options["user_id"])
        except user_model.DoesNotExist as exc:
            msg = f"No user with id {options['user_id']}."
            raise CommandError(msg) from exc
        range_name = options["range_name"]
        if range_name not in statistics_cache.PREDEFINED_RANGES:
            range_name = getattr(user, "statistics_default_range", None)
        if range_name not in statistics_cache.PREDEFINED_RANGES:
            range_name = "Last 12 Months"
        start_date, end_date = statistics_cache._get_predefined_range_dates(range_name)
        day_list = statistics_cache._resolve_day_list(user, start_date, end_date)
        collector, missing_days = collect_media_story_collector(
            user,
            day_list,
            start_date,
            end_date,
            build_missing=True,
        )
        snapshot = export_media_story_snapshot(user, collector)
        candidates = max(1, int(options["candidates"]))
        story = replay_media_story_snapshot(
            snapshot,
            config_overrides={"diagnostic_candidates_per_period": candidates},
            diagnostics=True,
        )
        report = build_story_report(
            story,
            options["scope"],
            candidates,
            missing_days=missing_days,
            source={"user_id": user.id, "range_name": range_name},
        )
        report["user_id"] = user.id
        report["range_name"] = range_name
        report["selectedByScope"] = {
            scope: [
                {
                    "period": obs["periodLabel"],
                    "headline": obs["headline"],
                    "subtitle": obs["subtitle"],
                    "cardTitle": obs.get("cardTitle", ""),
                    "cardSubtitle": obs.get("cardSubtitle", ""),
                    "score": obs["score"],
                }
                for obs in observations
            ]
            for scope, observations in (story.get("byScope") or {}).items()
        }
        self.stdout.write(json.dumps(report, indent=2, default=str))
