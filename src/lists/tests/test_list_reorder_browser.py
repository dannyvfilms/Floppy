"""Browser regression for hand-ordering a list from the mounted toolbar (#2280)."""

import os
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from app.models import Item, MediaTypes, Movie, Status
from app.tests.live_server import SerialStaticLiveServerTestCase
from lists.models import CustomList, CustomListItem

TITLES = ["Alien", "Brazil", "Clue"]


@tag("slow", "playwright")
class ListReorderToolbarTest(SerialStaticLiveServerTestCase):
    """Edit Item Order lives in the React toolbar of both kinds of list."""

    @classmethod
    def setUpClass(cls):
        """Start one browser for the class."""
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        """Stop the browser."""
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def setUp(self):
        """Create an owner with three tracked movies."""
        self.user = get_user_model().objects.create_user(
            username="owner", password="12345"
        )
        self.items = []
        for number, title in enumerate(TITLES, start=1):
            item = Item.objects.create(
                media_id=str(number),
                source="manual",
                media_type=MediaTypes.MOVIE.value,
                title=title,
                image=settings.IMG_NONE,
            )
            Movie.objects.create(
                item=item, user=self.user, status=Status.PLANNING.value
            )
            self.items.append(item)
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        self.page = self.context.new_page()

    def tearDown(self):
        """Close browser connections before Django flushes the database."""
        self.context.close()
        super().tearDown()

    def make_list(self, **kwargs):
        """Create a list holding the three movies in title order."""
        custom_list = CustomList.objects.create(owner=self.user, **kwargs)
        for item in self.items:
            CustomListItem.objects.get_or_create(custom_list=custom_list, item=item)
        return custom_list

    def stored_order(self, custom_list):
        """Return the saved Custom order as titles."""
        return list(
            CustomListItem.objects.filter(custom_list=custom_list)
            .order_by("date_added", "id")
            .values_list("item__title", flat=True)
        )

    def open_list(self, custom_list, query=""):
        """Sign in if needed and wait for the React toolbar."""
        if not self.context.cookies():
            self.page.goto(f"{self.live_server_url}/")
            self.page.get_by_placeholder("Enter your username").fill("owner")
            self.page.get_by_placeholder("Enter your password").fill("12345")
            self.page.get_by_role("button", name="Sign in").click()
            expect(self.page.locator("#global-search")).to_be_visible()
        url = reverse("list_detail", args=[custom_list.public_reference])
        self.page.goto(f"{self.live_server_url}{url}{query}")
        self.toolbar = self.page.locator("[data-filter-bar-root]")
        expect(
            self.toolbar.get_by_role("button", name="Sort: ", exact=False)
        ).to_be_visible()

    def open_sort_menu(self):
        """Open the toolbar's Sort dropdown."""
        self.toolbar.get_by_role("button", name="Sort: ", exact=False).click()

    def drag_first_to_last(self, rows="#items-view > [data-item-id]", count=3):
        """Drag the first card's (or table row's) handle past the last one."""
        cards = self.page.locator(rows)
        expect(cards).to_have_count(count)
        handles = cards.locator(".drag-handle")
        # A card's handle sits in its hover overlay.
        cards.first.hover()
        dragged = cards.first.get_attribute("data-item-id")
        box = handles.first.bounding_box()
        targets = [cards.nth(index).bounding_box() for index in range(1, count)]
        with self.page.expect_response(
            lambda response: "reorder" in response.url
        ) as saved:
            self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 4)
            self.page.mouse.down()
            # One slot at a time: releasing mid-animation drops a slot short.
            for index, target in enumerate(targets, start=1):
                x = target["x"] + target["width"] / 2
                y = target["y"] + target["height"] / 2
                self.page.mouse.move(x, y, steps=15)
                self.page.mouse.move(x + 5, y + 5, steps=3)
                expect(cards.nth(index)).to_have_attribute("data-item-id", dragged)
                self.page.wait_for_timeout(250)
            self.page.mouse.up()
        self.assertEqual(saved.value.status, 204)

    def check_ordering(self, custom_list):
        """Enter editing, drag, finish, reload, then change the sort."""
        self.open_list(custom_list, "?sort=custom&direction=asc")
        requests = []
        self.page.on("request", lambda request: requests.append(request.url))
        self.open_sort_menu()
        self.page.get_by_text("Edit Item Order", exact=True).click()
        done = self.page.get_by_role("button", name="Done Editing Order")
        expect(done).to_be_focused()
        self.assertEqual([url for url in requests if "/list" in url], [])

        self.drag_first_to_last()
        self.assertEqual(self.stored_order(custom_list), ["Brazil", "Clue", "Alien"])

        done.click()
        expect(done).to_have_count(0)
        expect(self.page.locator("#items-view .drag-handle").first).to_be_hidden()

        # The order survives a reload, and a stale descending link cannot flip it.
        self.open_list(custom_list, "?sort=custom&direction=desc")
        expect(
            self.page.locator("#items-view > [data-item-id]").first
        ).to_have_attribute("data-item-id", str(self.items[1].pk))
        expect(self.toolbar.get_by_role("button", name="Sort ascending")).to_have_count(
            0
        )
        self.open_sort_menu()
        self.page.get_by_text("Edit Item Order", exact=True).click()

        # Another sort ends editing.
        self.page.get_by_role("button", name="Done Editing Order").click()
        self.open_sort_menu()
        self.page.get_by_role("radio", name="Title").click()
        expect(self.toolbar.get_by_role("button", name="Sort: Title")).to_be_visible()
        self.open_sort_menu()
        expect(self.page.get_by_text("Edit Item Order", exact=True)).to_have_count(0)

    def test_regular_list(self):
        """A regular list can be put in order from the toolbar."""
        self.check_ordering(self.make_list(name="Regular"))

    def test_smart_list(self):
        """A smart list uses the same toolbar and the same ordering controls."""
        custom_list = self.make_list(
            name="Smart", is_smart=True, smart_media_types=["movie"]
        )
        self.check_ordering(custom_list)
        self.assertTrue(CustomList.objects.get(pk=custom_list.pk).is_smart)

    def test_smart_rule_editing_saves_a_toolbar_filter(self):
        """In rule editing, a filter picked in the React toolbar is saved."""
        custom_list = self.make_list(
            name="Smart", is_smart=True, smart_media_types=["movie"]
        )
        self.open_list(custom_list, "?edit_smart_rules=1")
        with self.page.expect_response(
            lambda response: (
                "smart" in response.url and response.request.method == "POST"
            )
        ):
            self.toolbar.get_by_role("button", name="Status", exact=False).click()
            self.page.get_by_role("checkbox", name="Planning").click()
        custom_list.refresh_from_db()
        self.assertEqual(custom_list.smart_filters["status"], [Status.PLANNING.value])

    def test_viewer_gets_no_ordering_action(self):
        """A signed-out visitor to a public list cannot start ordering."""
        custom_list = self.make_list(name="Shared", visibility="public")
        url = reverse("list_detail", args=[custom_list.public_reference])
        self.page.goto(f"{self.live_server_url}{url}?sort=custom")
        self.toolbar = self.page.locator("[data-filter-bar-root]")
        self.open_sort_menu()
        expect(self.page.get_by_role("radio", name="Title")).to_be_visible()
        expect(self.page.get_by_text("Edit Item Order", exact=True)).to_have_count(0)

    def start_editing(self):
        """Choose Edit Item Order from the Sort menu."""
        self.open_sort_menu()
        self.page.get_by_text("Edit Item Order", exact=True).click()

    def test_table_layout_on_a_mixed_list(self):
        """Editing survives a swap to the table, where rows drag the same way."""
        custom_list = self.make_list(name="Mixed")
        show = Item.objects.create(
            media_id="9",
            source="manual",
            media_type=MediaTypes.TV.value,
            title="Fargo",
            image=settings.IMG_NONE,
        )
        CustomListItem.objects.create(custom_list=custom_list, item=show)
        self.open_list(custom_list, "?sort=custom")
        self.start_editing()
        self.page.get_by_role("button", name="Table View").click()
        self.drag_first_to_last("#list-table-body > tr[data-item-id]", count=4)
        self.assertEqual(
            self.stored_order(custom_list), ["Brazil", "Clue", "Fargo", "Alien"]
        )

    def test_filtered_view_keeps_hidden_items_in_place(self):
        """Ordering a filtered subset leaves the items it hides where they were."""
        custom_list = self.make_list(name="Filtered")
        show = Item.objects.create(
            media_id="9",
            source="manual",
            media_type=MediaTypes.TV.value,
            title="Fargo",
            image=settings.IMG_NONE,
        )
        CustomListItem.objects.create(custom_list=custom_list, item=show)
        CustomListItem.objects.filter(custom_list=custom_list, item=show).update(
            date_added=CustomListItem.objects.get(
                custom_list=custom_list, item=self.items[0]
            ).date_added
        )
        before = self.stored_order(custom_list)
        self.open_list(custom_list, "?sort=custom&type=movie")
        self.start_editing()
        self.drag_first_to_last()
        after = self.stored_order(custom_list)
        self.assertEqual(after.index("Fargo"), before.index("Fargo"))
        self.assertEqual(
            [title for title in after if title != "Fargo"], ["Brazil", "Clue", "Alien"]
        )

    def test_smart_list_keeps_its_order_when_a_new_match_arrives(self):
        """A newly matching item joins a hand-ordered smart list at the end."""
        custom_list = self.make_list(
            name="Smart", is_smart=True, smart_media_types=["movie"]
        )
        self.open_list(custom_list, "?sort=custom")
        self.start_editing()
        self.drag_first_to_last()
        # The reorder stamps run a few seconds ahead of the clock.
        self.page.wait_for_timeout(4000)
        item = Item.objects.create(
            media_id="10",
            source="manual",
            media_type=MediaTypes.MOVIE.value,
            title="Akira",
            image=settings.IMG_NONE,
        )
        Movie.objects.create(item=item, user=self.user, status=Status.PLANNING.value)
        self.open_list(custom_list, "?sort=custom")
        cards = self.page.locator("#items-view > [data-item-id]")
        expect(cards).to_have_count(4)
        expect(cards.last).to_have_attribute("data-item-id", str(item.pk))
        expect(cards.first).to_have_attribute("data-item-id", str(self.items[1].pk))

    def test_collaborator_may_order_but_signed_in_viewer_may_not(self):
        """The action follows edit permission, not just being signed in."""
        owner = self.user
        custom_list = self.make_list(name="Shared", visibility="public")
        custom_list.owner = get_user_model().objects.create_user(
            username="someone", password="12345"
        )
        custom_list.save(update_fields=["owner"])
        self.open_list(custom_list, "?sort=custom")
        self.open_sort_menu()
        expect(self.page.get_by_role("radio", name="Title")).to_be_visible()
        expect(self.page.get_by_text("Edit Item Order", exact=True)).to_have_count(0)

        custom_list.collaborators.add(owner)
        self.open_list(custom_list, "?sort=custom")
        self.open_sort_menu()
        expect(self.page.get_by_text("Edit Item Order", exact=True)).to_be_visible()

    def test_server_toolbar_still_offers_ordering_if_react_fails(self):
        """With the React bundle blocked, the server toolbar can still reorder."""
        custom_list = self.make_list(name="Fallback")
        self.open_list(custom_list, "?sort=custom")
        self.page.route("**/static/ui/**", lambda route: route.abort())
        url = reverse("list_detail", args=[custom_list.public_reference])
        self.page.goto(f"{self.live_server_url}{url}?sort=custom")
        self.page.locator("button:visible", has_text="Custom").first.click()
        self.page.get_by_text("Edit Item Order").locator("visible=true").click()
        self.drag_first_to_last()
        self.assertEqual(self.stored_order(custom_list), ["Brazil", "Clue", "Alien"])

    def test_actions_menu_is_drawn_by_react_and_queues_a_sync(self):
        """The dropdown mounts its React rows; Sync Metadata reports back."""
        custom_list = self.make_list(name="Synced")
        self.open_list(custom_list, "")
        rows = self.page.locator("[data-list-actions-root][data-react-mounted=true]")
        expect(rows).to_have_count(1)
        # A private list takes no recommendations.
        expect(rows.get_by_text("Recommend", exact=False)).to_have_count(0)
        self.page.get_by_role("button", name="More list actions").click()
        state = {"total": 3, "done": 0, "failed": 0}
        with patch("lists.metadata_refresh.start", return_value=(state, True)) as start:
            rows.get_by_role("menuitem", name="Sync Metadata").click()
            expect(self.page.get_by_text("in the background")).to_be_visible()
        start.assert_called_once()
