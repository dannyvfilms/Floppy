"""Inspect Your Media Story candidates, scores and selection decisions.

Development diagnostic only: rebuilds one range with trend diagnostics so
rejected candidates and dedup choices can be reviewed against real history.
Normal Statistics responses never carry the diagnostics block.
"""

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from app import statistics_cache
from app.statistics_aggregator import _aggregate_statistics_from_days


class Command(BaseCommand):
    """Print the Media Story diagnostics for one user and range as JSON."""

    help = "Explain Your Media Story selection. Read only apart from day-cache builds."
    requires_system_checks = []

    def add_arguments(self, parser):
        """Accept a user and an optional predefined range name."""
        parser.add_argument("--user-id", type=int, required=True)
        parser.add_argument("--range-name", default=None)

    def handle(self, *args, **options):
        """Rebuild the range with diagnostics and print them."""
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
        data = _aggregate_statistics_from_days(
            user,
            day_list,
            start_date,
            end_date,
            build_missing=True,
            include_trend_diagnostics=True,
        )
        story = data.get("media_story") or {}
        report = {
            "user_id": user.id,
            "range_name": range_name,
            "granularity": story.get("granularity"),
            "periods": story.get("periods"),
            "selected": {
                scope: [
                    {
                        "period": obs["periodLabel"],
                        "headline": obs["headline"],
                        "subtitle": obs["subtitle"],
                        "score": obs["score"],
                    }
                    for obs in observations
                ]
                for scope, observations in (story.get("byScope") or {}).items()
            },
            "diagnostics": story.get("diagnostics"),
        }
        self.stdout.write(json.dumps(report, indent=2, default=str))
