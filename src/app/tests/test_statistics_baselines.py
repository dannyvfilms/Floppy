from datetime import date

from django.test import SimpleTestCase

from app.statistics_baselines import (
    baseline_sets,
    combine_scores,
    comparable_indices,
    subject_available,
)
from app.statistics_trends import TREND_CONFIG


def _years(first, last):
    return [
        {"id": str(year), "start": date(year, 1, 1), "elapsed_days": 365}
        for year in range(first, last + 1)
    ]


class ComparablePeriodTests(SimpleTestCase):
    def test_unobserved_years_are_not_comparable_not_zero(self):
        periods = _years(2015, 2020)
        relevant = [0, 0, 50, 60, 55, 70]

        found = comparable_indices(5, periods, relevant, TREND_CONFIG, "genre", "x")

        self.assertEqual(found, [2, 3, 4])

    def test_sparsely_documented_year_is_left_out(self):
        periods = _years(2015, 2018)
        relevant = [1, 100, 120, 110]

        found = comparable_indices(3, periods, relevant, TREND_CONFIG, "genre", "x")

        self.assertEqual(found, [1, 2])

    def test_release_decade_is_unavailable_before_it_began(self):
        periods = _years(2005, 2025)

        self.assertFalse(subject_available("decade", "2020s", periods[0]))
        self.assertTrue(subject_available("decade", "2020s", periods[-1]))
        self.assertTrue(subject_available("genre", "2020s", periods[0]))

    def test_decade_baseline_ignores_years_before_the_decade(self):
        periods = _years(2015, 2025)
        relevant = [100] * 11

        found = comparable_indices(8, periods, relevant, TREND_CONFIG, "decade", "2020s")

        self.assertEqual(found, [5, 6, 7, 9, 10])


class BaselineSetTests(SimpleTestCase):
    def test_local_is_nearest_either_side_and_transition_only_before(self):
        comparable = [0, 1, 2, 3, 5, 6, 7, 8, 9]

        sets = baseline_sets(4, comparable, TREND_CONFIG)

        self.assertEqual(sets["local"], [2, 3, 5, 6])
        self.assertEqual(sets["historical"], comparable)
        self.assertEqual(sets["transition"], [0, 1, 2, 3])

    def test_first_year_has_no_transition_and_too_few_neighbours_drop_out(self):
        self.assertNotIn("transition", baseline_sets(0, [1, 2, 3], TREND_CONFIG))
        self.assertEqual(baseline_sets(0, [1], TREND_CONFIG), {})


class CombineTests(SimpleTestCase):
    def test_weights_renormalise_over_available_baselines(self):
        full = combine_scores({"local": 10, "historical": 0, "transition": 0}, TREND_CONFIG)
        local_only = combine_scores({"local": 10}, TREND_CONFIG)

        self.assertAlmostEqual(full, 6.5)
        self.assertAlmostEqual(local_only, 10)
