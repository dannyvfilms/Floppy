from types import SimpleNamespace

from django.test import SimpleTestCase

from app import statistics_aggregator
from app.models import MediaTypes, Status
from app.statistics_streaks import range_context, streak_from_runs


class StatisticsCompletionTests(SimpleTestCase):
    def test_finished_seasons_never_push_tv_past_all_complete(self):
        completed = {"status": Status.COMPLETED.value}
        acc = SimpleNamespace(
            items_by_type={
                MediaTypes.TV.value: {1: dict(completed)},
                MediaTypes.SEASON.value: {2: dict(completed), 3: dict(completed)},
            },
            minutes_by_type={MediaTypes.TV.value: 60},
            day_minutes_by_type={MediaTypes.TV.value: {}},
            day_minutes={},
        )
        # Seasons switched off: they still roll into the TV status counts.
        active = [MediaTypes.TV.value]
        media_count, _, distribution, payload = (
            statistics_aggregator._build_status_distribution(acc, active)
        )

        streak_context = range_context(None, None)
        summary = statistics_aggregator._build_summary_stats_by_type(
            acc,
            active_types=active,
            day_list=[],
            end_date=None,
            score_scale_max=10,
            media_count=media_count,
            status_distribution=distribution,
            status_distribution_payload=payload,
            average_score=None,
            total_scored=0,
            activity_data={"stats": {}},
            streak_context=streak_context,
            overall_streak=streak_from_runs([], streak_context),
            type_streaks={},
        )

        for key in ("all", MediaTypes.TV.value):
            self.assertEqual(summary[key]["completed"], 3)
            self.assertEqual(summary[key]["total"], 3)
