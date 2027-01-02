"""Comics opens on issues when a sync recorded no series (#2753)."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from app.models import (
    Comic,
    ComicIssue,
    Item,
    MediaTypes,
    Sources,
    Status,
)
from users.home_screen import build_home_page_groups
from users.models import (
    DirectionChoices,
    HomeScreenRow,
    HomeScreenRowTypeChoices,
    HomeSortChoices,
)


class ComicDefaultSubviewTests(TestCase):
    """The Comics list, app preferences and Home shelf never hide issues."""

    def setUp(self):
        """Track one comic issue and no series, as a BookOrbit sync does."""
        cache.clear()
        self.user = get_user_model().objects.create_user(username="c", password="x")
        self.client.force_login(self.user)
        self._track(ComicIssue, MediaTypes.COMIC_ISSUE, "1", "Saga #1")

    def _track(self, model, media_type, media_id, title):
        item = Item.objects.create(
            media_id=media_id,
            source=Sources.MANUAL.value,
            media_type=media_type.value,
            title=title,
        )
        model.objects.create(
            item=item, user=self.user, status=Status.IN_PROGRESS.value
        )

    def _list(self, query=""):
        url = reverse("medialist", args=[MediaTypes.COMIC.value])
        return self.client.get(f"{url}{query}")

    def test_list_opens_on_issues_without_series(self):
        """The sidebar link shows the synced issues."""
        response = self._list()
        self.assertEqual(response.context["current_subview"], "issues")
        self.assertContains(response, "Saga #1")

    def test_web_menu_offers_both_levels(self):
        """The filter menu can switch between comics and issues."""
        response = self._list()
        self.assertContains(response, '"subviews"')
        self.assertContains(response, '"subview": "issues"')

    def test_chosen_series_view_is_kept(self):
        """Choosing Comics in the menu is not overridden."""
        response = self._list("?subview=comics")
        self.assertEqual(response.context["current_subview"], "comics")
        self.assertNotContains(response, "Saga #1")

    def test_list_opens_on_series_when_any_is_tracked(self):
        """A tracked series keeps today's default."""
        self._track(Comic, MediaTypes.COMIC, "2", "Saga")
        self.assertEqual(self._list().context["current_subview"], "comics")

    def test_app_preferences_carry_the_default(self):
        """The app asks the server which level to open."""
        response = self.client.get("/api/v1/library/preferences/comic/")
        self.assertEqual(response.json()["defaultSubview"], "issues")

    def _home_titles(self, filters):
        HomeScreenRow.objects.filter(user=self.user).delete()
        cache.clear()
        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.COMIC.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by=HomeSortChoices.RECENT,
            direction=DirectionChoices.DESC,
            filters=filters,
        )
        groups = build_home_page_groups(self.user, items_limit=10)
        sections = [s for g in groups for s in g["rows"] if s["row_id"] == row.id]
        if not sections:
            return [], ""
        titles = [entry.media.item.title for entry in sections[0]["items"]]
        return titles, sections[0]["url"]

    def test_home_shelf_lists_issues_without_series(self):
        """An untouched Comics shelf is not left empty."""
        titles, url = self._home_titles({})
        self.assertEqual(titles, ["Saga #1"])
        self.assertIn("subview=issues", url)

    def test_home_shelf_can_choose_issues(self):
        """A shelf set to Issues lists them even when series are tracked."""
        self._track(Comic, MediaTypes.COMIC, "2", "Saga")
        self.assertEqual(self._home_titles({})[0], ["Saga"])
        self.assertEqual(self._home_titles({"subview": "issues"})[0], ["Saga #1"])
