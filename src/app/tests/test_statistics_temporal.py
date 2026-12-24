import json
from datetime import date

from django.test import SimpleTestCase

from app.statistics_temporal import classify_year, seasonal_check
from app.statistics_trends import (
    TREND_CONFIG,
    TrendCollector,
    _snapshot_buckets,
    snapshot_inputs,
)

SCOPE = dict.fromkeys(range(1, 13), 6000.0)


def _classify(own, scope=SCOPE, *, prior=True):
    return classify_year(own, scope, TREND_CONFIG, prior_observed=prior)


class ClassifyYearTests(SimpleTestCase):
    def test_steady_activity_across_the_year_is_sustained(self):
        own = dict.fromkeys((1, 3, 5, 7, 9, 11, 12), 600.0)

        result = _classify(own)

        self.assertEqual(result["pattern"], "sustained")
        self.assertEqual(result["activeMonths"], 7)

    def test_one_month_holding_most_of_it_is_concentrated(self):
        result = _classify({6: 5000.0, 7: 200.0})

        self.assertEqual(result["pattern"], "concentrated")

    def test_growth_from_little_to_a_lot_is_emerging(self):
        own = {2: 70.0, 5: 100.0, 8: 300.0, 9: 400.0, 10: 500.0, 11: 500.0}

        result = _classify(own)

        self.assertEqual(result["pattern"], "emerging")

    def test_first_import_is_not_an_emerging_interest(self):
        scope = dict.fromkeys(range(1, 13), 6000.0)
        scope.update(dict.fromkeys(range(1, 7), 0.0))
        own = {7: 300.0, 8: 400.0, 9: 500.0, 10: 500.0}

        result = _classify(own, scope, prior=False)

        self.assertNotEqual(result["pattern"], "emerging")

    def test_a_large_share_jump_between_halves_is_a_transition(self):
        own = dict.fromkeys(range(7, 13), 2400.0)

        result = _classify(own)

        self.assertEqual(result["pattern"], "transition")

    def test_too_few_observed_months_makes_no_claim(self):
        scope = {1: 6000.0, 2: 6000.0}

        self.assertIsNone(_classify({1: 900.0, 2: 900.0}, scope))

    def test_unobserved_months_are_not_zero_activity(self):
        scope = dict.fromkeys(range(1, 5), 6000.0)
        own = {1: 600.0, 2: 600.0, 3: 600.0, 4: 600.0}

        result = _classify(own, scope)

        self.assertEqual(result["observedMonths"], 4)
        self.assertEqual(result["pattern"], "sustained")


def _day_stats(minutes, kind="game", item="1"):
    return {
        "totals": {"minutes_by_type": {kind: minutes}},
        "top_played": {kind: {item: {"minutes": minutes, "plays": 1}}},
    }


def _year(year, index):
    return {
        "id": str(year),
        "granularity": "year",
        "start": date(year, 1, 1),
        "end": date(year, 12, 31),
        "elapsed_days": 365,
        "index": index,
    }


class CollectorMonthsTests(SimpleTestCase):
    def _collector(self):
        return TrendCollector([_year(2022, 0), _year(2023, 1)])

    def test_year_buckets_keep_months(self):
        collector = self._collector()
        collector.add_day(date(2023, 2, 3), _day_stats(30))
        collector.add_day(date(2023, 2, 9), _day_stats(30))
        collector.add_day(date(2023, 7, 1), _day_stats(45))

        bucket = collector.buckets[1]
        self.assertEqual(bucket["months"][2]["titles"]["game:1"], [60.0, 2.0, 0.0])
        self.assertEqual(bucket["months"][7]["minutes_by_type"]["game"], 45.0)
        self.assertEqual(bucket["titles"]["game:1"]["minutes"], 105.0)

    def test_month_buckets_keep_no_subdivisions(self):
        month = {**_year(2023, 0), "granularity": "month"}
        collector = TrendCollector([month])

        self.assertNotIn("months", collector.buckets[0])

    def test_snapshot_round_trip_keeps_months(self):
        collector = self._collector()
        collector.add_day(date(2023, 2, 3), _day_stats(30))
        periods = [
            {
                "id": p["id"],
                "granularity": p["granularity"],
                "start": p["start"].isoformat(),
                "end": p["end"].isoformat(),
                "elapsedDays": p["elapsed_days"],
                "index": p["index"],
            }
            for p in collector.periods
        ]

        buckets = snapshot_inputs(
            {
                "schema": "floppy.media-story.snapshot",
                "periods": periods,
                "periodBuckets": _snapshot_buckets(collector.buckets),
            }
        )[1]

        self.assertEqual(buckets[1]["months"][2]["titles"]["game:1"][0], 30.0)
        self.assertNotIn("months", json.loads(json.dumps(_snapshot_buckets(
            TrendCollector([{**_year(2023, 0), "granularity": "month"}]).buckets
        )[0])))


def _winter(minutes=900.0):
    return {12: minutes, 1: minutes, 2: minutes}


class SeasonalCheckTests(SimpleTestCase):
    def _check(self, owns, scopes=None, index=None):
        scopes = scopes or [SCOPE] * len(owns)
        return seasonal_check(owns, scopes, len(owns) - 1 if index is None else index, TREND_CONFIG)

    def test_the_same_window_in_three_years_is_seasonal_across_year_end(self):
        result = self._check([_winter(), _winter(), _winter()])

        self.assertEqual(result, {"peakMonth": 1, "seasonalYears": 3})

    def test_two_years_are_not_enough_evidence(self):
        self.assertIsNone(self._check([_winter(), _winter()]))

    def test_years_without_months_are_skipped_not_counted_against(self):
        result = self._check([None, _winter(), _winter(), _winter()])

        self.assertEqual(result["seasonalYears"], 3)

    def test_a_year_of_activity_elsewhere_outweighs_a_thin_recurrence(self):
        summer = {6: 900.0, 7: 900.0, 8: 900.0}

        self.assertIsNone(
            self._check([_winter(), _winter(), _winter(), summer, summer, summer, summer])
        )

    def test_a_window_with_unrecorded_months_makes_no_claim(self):
        scope = {**SCOPE, 1: 0.0}

        self.assertIsNone(self._check([_winter()] * 3, [scope] * 3))

    def test_flat_activity_is_not_seasonal(self):
        flat = dict.fromkeys(range(1, 13), 300.0)

        self.assertIsNone(self._check([flat, flat, flat]))
