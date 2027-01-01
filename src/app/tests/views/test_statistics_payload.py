"""What the Statistics page carries on first load, and what it reads later.

Detailed data that nobody has opened must not creep back into the first
response (docs/architecture/statistics-payload.md).
"""

import json
import re
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import Item, MediaTypes, Movie, Sources, Status
from app.statistics_deferred import (
    interest_mode_detail,
    lean_rankings,
    lean_story,
    lean_streaks,
    story_scope_detail,
    streak_rankings_detail,
)
from app.statistics_views import _compact_heatmap_weeks

# A first response for a library this small is far below this; a dataset
# that is sent for every media type, mode or day would exceed it.
SMALL_LIBRARY_PROPS_BUDGET = 100_000


def _expand(compact):
    """The same expansion the client does (expandHeatmap)."""
    first = date.fromisoformat(compact["firstDay"])
    last = compact["lastDay"]
    counts = dict(zip(compact["counts"][::2], compact["counts"][1::2], strict=True))
    weeks = []
    for week in range(compact["weekCount"]):
        days = []
        for day in range(min(7, compact["dayCount"] - week * 7)):
            offset = week * 7 + day
            key = (first + timedelta(days=offset)).isoformat()
            future = not last or key > last
            count = 0 if future else counts.get(offset, 0)
            level = next((i for i, cap in enumerate((0, 3, 6, 9)) if count <= cap), 4)
            days.append({"key": key, "count": count, "level": level, "future": future})
        weeks.append({"days": days})
    return weeks


class CompactHeatmapTests(SimpleTestCase):
    def _weeks(self, counts, future_from=None):
        start = date(2026, 3, 2)
        weeks = []
        for week in range(len(counts) // 7):
            days = []
            for day in range(7):
                index = week * 7 + day
                key = (start + timedelta(days=index)).isoformat()
                future = future_from is not None and index >= future_from
                count = 0 if future else counts[index]
                level = next((i for i, cap in enumerate((0, 3, 6, 9)) if count <= cap), 4)
                days.append({"key": key, "count": count, "level": level, "future": future})
            weeks.append({"days": days})
        return weeks

    def test_compact_form_rebuilds_the_same_weeks(self):
        weeks = self._weeks([0, 2, 0, 0, 0, 12, 0, 0, 0, 0, 1, 0, 0, 0, 5, 0, 0, 0, 0, 0, 0], 17)
        compact = _compact_heatmap_weeks(weeks)
        self.assertNotIn("weeks", compact)
        self.assertEqual(_expand(compact), weeks)

    def test_compact_form_only_lists_days_with_activity(self):
        weeks = self._weeks([0] * 13 + [4] + [0] * 7)
        self.assertEqual(_compact_heatmap_weeks(weeks)["counts"], [13, 4])

    def test_a_grid_ending_mid_week_is_still_compact(self):
        weeks = self._weeks([1] * 14)
        del weeks[-1]["days"][4:]
        compact = _compact_heatmap_weeks(weeks)
        self.assertNotIn("weeks", compact)
        self.assertEqual(_expand(compact), weeks)

    def test_weeks_that_are_not_consecutive_keep_every_day(self):
        weeks = self._weeks([1] * 14)
        weeks[1]["days"][0]["key"] = "2030-01-01"
        self.assertEqual(_compact_heatmap_weeks(weeks), {"weeks": weeks})


class DeferredPartsTests(SimpleTestCase):
    rankings = {
        "interests": {
            "genres": {"tv": [{"group": "drama", "rows": ["a"]}]},
            "studios": {"tv": [{"group": "hbo", "rows": ["b"]}], "movie": []},
        },
        "contributorRows": {"a": {"key": "a"}, "b": {"key": "b"}},
        "ratingInterests": {"years": {"movie": [{"group": "2020", "rows": ["c"]}]}},
        "ratingContributorRows": {"c": {"key": "c"}},
        "content": {"tv": []},
    }

    def test_first_response_keeps_one_mode_and_lists_the_rest(self):
        lean = lean_rankings(self.rankings)
        self.assertEqual(list(lean["interests"]), ["genres"])
        self.assertEqual(list(lean["contributorRows"]), ["a"])
        self.assertEqual(lean["interestKinds"], {"genres": ["tv"], "studios": ["tv"]})
        self.assertEqual(lean["ratingInterests"], {})
        self.assertEqual(lean["ratingInterestKinds"], {"years": ["movie"]})
        self.assertEqual(lean["content"], self.rankings["content"])

    def test_a_mode_read_later_is_complete(self):
        detail = interest_mode_detail(self.rankings, "studios")
        self.assertEqual(detail["groups"], self.rankings["interests"]["studios"])
        self.assertEqual(detail["contributorRows"], {"b": {"key": "b"}})
        rating = interest_mode_detail(self.rankings, "years", rating=True)
        self.assertEqual(rating["contributorRows"], {"c": {"key": "c"}})
        self.assertEqual(interest_mode_detail(self.rankings, "nope")["groups"], {})

    def test_nothing_is_changed_in_the_cached_rankings(self):
        before = json.dumps(self.rankings, sort_keys=True)
        lean_rankings(self.rankings)
        self.assertEqual(json.dumps(self.rankings, sort_keys=True), before)

    def test_story_keeps_all_and_names_the_scopes_to_read_later(self):
        story = {"periods": [], "byScope": {"all": [1], "tv": [2], "game": [3]}}
        lean = lean_story(story)
        self.assertEqual(lean["byScope"], {"all": [1]})
        self.assertEqual(lean["deferredScopes"], ["tv", "game"])
        self.assertEqual(story_scope_detail(story, "tv")["observations"], [2])


class StreakRankingsTests(SimpleTestCase):
    streaks = {
        "overall": {"longest": 3},
        "by_type": {"video": {"kind": "video", "rankings": {"title": [1, 2]}, "content_count": 2}},
    }

    def test_ranked_rows_are_left_out_and_the_type_is_marked(self):
        lean = lean_streaks(self.streaks)
        video = lean["by_type"]["video"]
        self.assertNotIn("rankings", video)
        self.assertTrue(video["rankings_deferred"])
        self.assertEqual(video["content_count"], 2)
        self.assertEqual(lean["overall"], {"longest": 3})
        self.assertIn("rankings", self.streaks["by_type"]["video"])

    def test_the_rows_read_later_are_complete(self):
        self.assertEqual(
            streak_rankings_detail(self.streaks, "video"),
            {"kind": "video", "rankings": {"title": [1, 2]}},
        )
        self.assertEqual(streak_rankings_detail(self.streaks, "tv")["rankings"], {})


class StatisticsPayloadTests(TestCase):
    def setUp(self):
        # Use a rolling range that can be rendered as full heatmap weeks.
        self.enterContext(
            patch(
                "django.utils.timezone.now",
                return_value=datetime(2026, 3, 15, 12, 0, tzinfo=UTC),
            )
        )
        # Statistics are cached by user id and range, and ids repeat across tests.
        cache.clear()
        self.addCleanup(cache.clear)
        self.credentials = {"username": "payload", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.login(**self.credentials)
        played = timezone.now() - timedelta(days=2)
        item = Item.objects.create(
            media_id="payload-movie",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MOVIE.value,
            title="Payload Movie",
            runtime_minutes=90,
            genres=["Drama"],
        )
        Movie.objects.create(
            user=self.user, item=item, status=Status.COMPLETED.value,
            progress=1, start_date=played, end_date=played,
        )

    def _page_props(self):
        response = self.client.get(reverse("statistics"))
        self.assertEqual(response.status_code, 200)
        raw = re.search(
            r'id="statistics-summary-props" type="application/json">(.*?)</script>',
            response.content.decode(), re.DOTALL,
        ).group(1)
        return response.context["statistics_react_props"]["summary"], len(raw)

    def test_first_response_leaves_out_unopened_detail(self):
        summary, size = self._page_props()
        activity = summary["activity"]
        self.assertTrue(activity["dailyDeferred"])
        self.assertEqual(activity["dailyHours"], {})
        self.assertTrue(set(summary["rankings"].get("interests", {})) <= {"genres"})
        self.assertTrue(set(summary["rankings"].get("ratingInterests", {})) <= {"genres"})
        self.assertTrue(set(summary["mediaStory"].get("byScope", {})) <= {"all"})
        for chart in [activity["all"], *activity["types"].values()]:
            self.assertNotIn("weeks", chart["heatmap"])
        for item in summary["insights"]["streaks"].get("by_type", {}).values():
            self.assertNotIn("rankings", item)
        self.assertTrue(summary["detailUrl"].startswith(reverse("statistics_detail")))
        self.assertLess(size, SMALL_LIBRARY_PROPS_BUDGET)

    def test_json_model_stays_complete_for_other_consumers(self):
        model = self.client.get(reverse("statistics") + "?format=json").json()["model"]
        activity = model["summary"]["activity"]
        self.assertFalse(activity["dailyDeferred"])
        self.assertIn("weeks", activity["all"]["heatmap"])
        self.assertIn("weeks", activity["types"]["movie"]["heatmap"])
        self.assertNotIn("deferredScopes", model["summary"]["mediaStory"])
        self.assertEqual(model["summary"]["detailUrl"], "")

    def test_detail_serves_each_deferred_part_for_the_pages_range(self):
        url = model_url = self._page_props()[0]["detailUrl"]
        daily = self.client.get(url + "&section=daily")
        self.assertEqual(daily.status_code, 200)
        self.assertIn(
            "movie",
            [row["media_type"] for row in daily.json()["dailyHours"]["datasets"]],
        )
        story = self.client.get(url + "&section=story&scope=all")
        self.assertEqual(story.json()["scope"], "all")
        mode = self.client.get(url + "&section=interests&mode=genres&rating=0")
        self.assertEqual(mode.json()["mode"], "genres")
        self.assertIn("movie", mode.json()["groups"])
        self.assertTrue(model_url)

    def test_detail_for_a_replaced_snapshot_asks_the_page_to_reload(self):
        url = self._page_props()[0]["detailUrl"]
        meta = {"built_at": timezone.now() + timedelta(minutes=5)}
        with patch("app.statistics_sync.load_snapshot_meta", return_value=meta):
            response = self.client.get(url + "&section=daily")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"stale": True})

    def test_detail_while_the_snapshot_builds_is_not_an_answer(self):
        url = self._page_props()[0]["detailUrl"]
        with patch(
            "app.statistics_cache.get_statistics_data",
            return_value={"statistics_building": True},
        ):
            response = self.client.get(url + "&section=daily")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"building": True})

    def test_detail_rejects_unknown_sections_and_signed_out_viewers(self):
        self.assertEqual(
            self.client.get(reverse("statistics_detail") + "?section=everything").status_code,
            400,
        )
        self.client.logout()
        self.assertNotEqual(
            self.client.get(reverse("statistics_detail") + "?section=daily").status_code, 200,
        )
