"""The Discover page's data for the shared React page (DiscoverView)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.discover.schemas import CandidateItem, RowResult
from app.models import DiscoverFeedback, Item

JSON = {"HTTP_ACCEPT": "application/json"}


def _row(media_type, *media_ids):
    return RowResult(
        key="top_picks_for_you",
        title="Top Picks For You",
        mission="",
        why="",
        source="local",
        items=[
            CandidateItem(
                media_type=media_type,
                source="tmdb",
                media_id=media_id,
                title=f"{media_type} {media_id}",
            )
            for media_id in media_ids
        ],
    )


class DiscoverPagePropsTest(TestCase):
    """Page load, tab switch and card actions all send the same shape."""

    def setUp(self):
        """Sign in a user."""
        self.user = get_user_model().objects.create_user("page-user", password="x")
        self.client.force_login(self.user)
        for target in (
            "app.middleware.discover_tab_cache.maybe_schedule_user_warmup",
            "app.discover_views.discover_tab_cache.warm_sibling_tabs",
            "app.discover_views.invalidate_discover_after_action",
        ):
            patcher = patch(target, return_value=0)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _rows(self, *rows):
        patcher = patch(
            "app.discover_views.discover_tab_cache.get_tab_rows",
            return_value=list(rows),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_page_carries_chips_shelves_and_a_fallback(self):
        """The first load needs no second request, and works without JavaScript."""
        self._rows(_row("movie", "1", "2"), _row("tv", "3"))
        response = self.client.get(reverse("discover"), {"media_type": "all"})

        props = response.context["discover_page_props"]
        self.assertEqual(props["mediaOptions"][0], {"value": "all", "label": "All Media"})
        self.assertEqual(props["mediaOptions"][-1]["value"], "hidden")
        # The All tab repeats a shelf per media type; each needs its own key.
        self.assertEqual(
            [row["key"] for row in props["rows"]],
            ["top_picks_for_you:movie", "top_picks_for_you:tv"],
        )
        self.assertEqual(props["urls"]["rows"], reverse("discover_rows"))
        self.assertContains(response, 'href="?media_type=movie&amp;show_more=0"')

    def test_rows_answer_with_json_or_markup(self):
        """The shared page asks for JSON; the debug page's htmx still gets markup."""
        self._rows(_row("movie", "1"))
        page = self.client.get(
            reverse("discover_rows"), {"media_type": "movie"}, **JSON
        ).json()["page"]

        self.assertEqual(page["mediaType"], "movie")
        self.assertEqual(page["rows"][0]["items"][0]["title"], "movie 1")
        markup = self.client.get(reverse("discover_rows"), {"media_type": "movie"})
        self.assertContains(markup, 'id="discover-row-top_picks_for_you"')

    def test_hiding_on_all_returns_every_shelf(self):
        """A title in the second shelf of a repeated key leaves that shelf."""
        cache = "app.discover_views.discover_tab_cache"
        with (
            patch(f"{cache}.store_undo_snapshot", return_value="undo-1"),
            patch(
                f"{cache}.apply_cached_action",
                return_value=[_row("movie", "1", "2"), _row("tv", "4")],
            ),
        ):
            answer = self.client.post(
                reverse("discover_action"),
                {
                    "action": "dismiss",
                    "active_media_type": "all",
                    "candidate_media_type": "tv",
                    "source": "tmdb",
                    "media_id": "3",
                    "title": "tv 3",
                    "row_key": "top_picks_for_you",
                },
                **JSON,
            ).json()

        self.assertEqual(
            [[card["title"] for card in row["items"]] for row in answer["page"]["rows"]],
            [["movie 1", "movie 2"], ["tv 4"]],
        )
        self.assertEqual(answer["feedback"]["message"], 'Hidden "tv 3" from Discover.')
        self.assertEqual(answer["feedback"]["undo_token"], "undo-1")

    def test_hidden_tab_lists_what_was_hidden(self):
        """The Hidden tab sends its grid and count."""
        item = Item.objects.create(
            media_id="9", source="tmdb", media_type="movie", title="Gone", image=""
        )
        DiscoverFeedback.objects.create(
            user=self.user, item=item, feedback_type="not_interested"
        )
        page = self.client.get(
            reverse("discover_rows"), {"media_type": "hidden"}, **JSON
        ).json()["page"]

        self.assertEqual(page["hidden"]["count"], 1)
        self.assertEqual(page["hidden"]["entries"][0]["title"], "Gone")
        self.assertFalse(page["loading"])
