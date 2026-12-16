"""Shared subjects found in video titles, and what keeps generic words out."""

from django.test import SimpleTestCase

from app.statistics_title_terms import assign_title_terms, candidate_terms


def _rows(titles_by_channel):
    rows = {}
    for channel, titles in titles_by_channel.items():
        for number, title in enumerate(titles):
            rows[f"{channel}:{number}"] = {
                "kind": "video",
                "title": title,
                "channel": channel,
            }
    return rows


def _assign(rows, **overrides):
    options = {"min_videos": 4, "min_channels": 3, "max_share": 1.0}
    options.update(overrides)
    return assign_title_terms(rows, **options)


class CandidateTermTests(SimpleTestCase):
    def test_stop_words_numbers_and_the_channel_name_are_not_terms(self):
        terms = candidate_terms(
            "The Meet Kevin 2021 Bitcoin Crash Is Here", "Meet Kevin"
        )

        self.assertEqual(terms, {"bitcoin", "crash", "bitcoin crash"})

    def test_case_accents_and_apostrophes_fold_together(self):
        self.assertEqual(
            candidate_terms("Café's Bitcoin"), candidate_terms("cafes BITCOIN")
        )


class AssignTitleTermsTests(SimpleTestCase):
    def test_a_subject_used_by_several_channels_is_kept_and_labelled(self):
        rows = _rows(
            {
                "A": [f"Bitcoin price update {n}" for n in range(3)],
                "B": ["Why bitcoin matters", "Bitcoin explained again"],
                "C": ["Bitcoin halving", "Ethereum versus bitcoin"],
            }
        )

        _assign(rows)

        self.assertIn("Bitcoin", rows["A:0"]["titleTerms"])
        self.assertIn("Bitcoin", rows["C:1"]["titleTerms"])

    def test_one_channels_habit_is_not_a_shared_subject(self):
        rows = _rows({"A": [f"Zorblax episode talk {n}" for n in range(10)]})

        _assign(rows)

        self.assertFalse(any(row.get("titleTerms") for row in rows.values()))

    def test_a_word_in_too_large_a_share_of_the_library_is_generic(self):
        rows = _rows(
            {c: [f"Everything about widgets {n}" for n in range(6)] for c in "ABC"}
        )

        _assign(rows, max_share=1.0)
        self.assertTrue(rows["A:0"]["titleTerms"])
        for row in rows.values():
            row.pop("titleTerms")
        _assign(rows, max_share=0.2)

        self.assertFalse(any(row.get("titleTerms") for row in rows.values()))

    def test_a_word_spread_evenly_through_time_is_a_habit_not_an_interest(self):
        rows = _rows({c: [f"Widgets again {n}" for n in range(8)] for c in "ABC"})
        keys = list(rows)
        spread = [set(keys[i::4]) for i in range(4)]

        _assign(rows, periods=spread, min_period_videos=2)

        self.assertFalse(any(row.get("titleTerms") for row in rows.values()))

    def test_a_word_that_clusters_in_one_period_is_kept(self):
        rows = _rows({c: [f"Widgets again {n}" for n in range(8)] for c in "ABC"})
        filler = {
            f"x{n}": {"kind": "video", "title": f"Filler {n}", "channel": "Z"}
            for n in range(200)
        }
        rows.update(filler)
        burst = set(rows) - set(filler)
        periods = [burst, set(filler)]

        _assign(rows, periods=periods, min_period_videos=2)

        self.assertIn("Widgets", rows["A:0"]["titleTerms"])

    def test_a_word_inside_a_kept_phrase_is_dropped(self):
        rows = _rows(
            {c: [f"Flight simulator tips {n}" for n in range(4)] for c in "ABC"}
        )

        _assign(rows)

        terms = rows["A:0"]["titleTerms"]
        self.assertIn("Flight Simulator", terms)
        self.assertNotIn("Flight", terms)

    def test_only_videos_get_terms(self):
        rows = _rows({c: ["Bitcoin talk"] * 4 for c in "ABC"})
        rows["m"] = {"kind": "movie", "title": "Bitcoin the movie", "channel": ""}

        _assign(rows)

        self.assertNotIn("titleTerms", rows["m"])


class TrendWiringTests(SimpleTestCase):
    def test_independent_channels_need_a_real_share_each(self):
        from app.statistics_trends import TREND_CONFIG, _independent_channels

        spread = [("A", 100.0), ("B", 90.0), ("C", 80.0), ("A", 10.0)]
        lopsided = [("A", 1000.0), ("B", 20.0), ("C", 20.0)]

        self.assertEqual(_independent_channels(spread, TREND_CONFIG), 3)
        self.assertEqual(_independent_channels(lopsided, TREND_CONFIG), 1)

    def test_an_old_snapshot_gets_terms_derived_from_its_titles_and_periods(self):
        from app.statistics_trends import _derive_title_terms

        rows = _rows({c: [f"Bitcoin talk {n}" for n in range(8)] for c in "ABC"})
        filler = {
            f"x{n}": {"kind": "video", "title": f"Filler {n}", "channel": "Z"}
            for n in range(1500)
        }
        rows.update(filler)
        buckets = [
            {
                "titles": {
                    k: {"key": k, "kind": "video"} for k in rows if k not in filler
                }
            },
            {"titles": {k: {"key": k, "kind": "video"} for k in filler}},
        ]

        _derive_title_terms(rows, buckets)

        self.assertIn("Bitcoin Talk", rows["A:0"]["titleTerms"])


class GroupRelatedTermsTests(SimpleTestCase):
    @staticmethod
    def _agg(channel_minutes):
        return {
            "minutes": sum(channel_minutes.values()),
            "contributors": {
                f"{channel}:{n}": {"key": f"{channel}:{n}", "minutes": minutes}
                for n, (channel, minutes) in enumerate(channel_minutes.items())
            },
        }

    def _group(self, aggs, **options):
        from app.statistics_title_terms import group_related_terms

        options = {"threshold": 0.5, "max_members": 8, **options}
        return group_related_terms(aggs, lambda key: key.split(":")[0], **options)

    def test_subjects_carried_by_the_same_channels_form_one_group(self):
        aggs = {
            "bitcoin": self._agg({"A": 100, "B": 80, "C": 40}),
            "ethereum": self._agg({"A": 60, "B": 50, "C": 30}),
        }

        self.assertEqual(self._group(aggs), [("bitcoin", ["ethereum"])])

    def test_subjects_that_only_share_one_channel_stay_apart(self):
        aggs = {
            "bitcoin": self._agg({"A": 100, "B": 80, "C": 40}),
            "minecraft": self._agg({"D": 100, "E": 60, "A": 10}),
        }

        self.assertEqual(self._group(aggs), [])

    def test_a_group_stops_at_its_member_limit(self):
        aggs = {f"term{n}": self._agg({"A": 100 - n, "B": 90 - n}) for n in range(6)}

        (head, members), *rest = self._group(aggs, max_members=2)

        self.assertEqual(head, "term0")
        self.assertEqual(len(members), 2)
        self.assertTrue(rest)


class GroupedPeriodTests(SimpleTestCase):
    def test_members_merge_into_the_largest_subject_once_per_period(self):
        from app.statistics_trends import _group_related_title_terms

        def contributor(key, minutes):
            return {
                "key": key,
                "kind": "video",
                "title": key,
                "minutes": minutes,
                "count": 1.0,
                "units": 0.0,
            }

        def agg(*contributors):
            return {
                "minutes": sum(c["minutes"] for c in contributors),
                "count": float(len(contributors)),
                "units": 0.0,
                "kinds": {"video"},
                "contributors": {c["key"]: c for c in contributors},
            }

        shared = contributor("A:1", 60)
        subjects = {
            ("title_term", "video", "bitcoin"): {
                "dimension": "title_term",
                "scope_kind": "video",
                "label": "Bitcoin",
                "kinds": {"video"},
                "periods": [agg(shared, contributor("B:1", 40)), None],
            },
            ("title_term", "video", "ethereum"): {
                "dimension": "title_term",
                "scope_kind": "video",
                "label": "Ethereum",
                "kinds": {"video"},
                "periods": [
                    agg(dict(shared), contributor("B:2", 30)),
                    agg(contributor("C:1", 5)),
                ],
            },
        }
        enriched = {key: {"channel": key[0]} for key in ("A:1", "B:1", "B:2", "C:1")}

        _group_related_title_terms(subjects, [{}, {}], enriched, 2)

        head = subjects[("title_term", "video", "bitcoin")]["periods"][0]
        member = subjects[("title_term", "video", "ethereum")]
        self.assertEqual(head["group"], ["Bitcoin", "Ethereum"])
        self.assertEqual(head["minutes"], 130)  # the shared video counts once
        self.assertEqual(len(head["contributors"]), 3)
        self.assertIsNone(member["periods"][0])
        self.assertIsNotNone(member["periods"][1])  # other periods are untouched
