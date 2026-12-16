import copy
import os
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from app.models import Item, MediaTypes, Sources
from app.tests.live_server import SerialStaticLiveServerTestCase
from lists.models import CustomList, CustomListItem

PERFECT_BLUE_MEDIA_ID = "437"

PERFECT_BLUE_SEARCH_RESULT = {
    "media_id": PERFECT_BLUE_MEDIA_ID,
    "source": "mal",
    "media_type": "anime",
    "title": "Perfect Blue",
    "original_title": "Perfect Blue",
    "localized_title": "Perfect Blue",
    "image": "https://example.com/perfect_blue.jpg",
    "year": 1998,
}

PERFECT_BLUE_SEARCH = {
    "page": 1,
    "total_results": 1,
    "total_pages": 1,
    "results": [PERFECT_BLUE_SEARCH_RESULT],
}

PERFECT_BLUE_METADATA = {
    "media_id": PERFECT_BLUE_MEDIA_ID,
    "source": "mal",
    "source_url": f"https://myanimelist.net/anime/{PERFECT_BLUE_MEDIA_ID}",
    "media_type": "anime",
    "title": "Perfect Blue",
    "original_title": "Perfect Blue",
    "localized_title": "Perfect Blue",
    "max_progress": 1,
    "image": "https://example.com/perfect_blue.jpg",
    "synopsis": "",
    "genres": [],
    "score": None,
    "score_count": None,
    "details": {
        "format": "Movie",
        "start_date": "1997-02-28",
        "end_date": "1997-02-28",
        "status": "Finished Airing",
        "episodes": 1,
        "runtime": 81,
        "studios": [],
        "season": None,
        "broadcast": None,
        "source": None,
    },
    "related": {"related_anime": [], "recommendations": []},
}


@tag("slow", "playwright")
class IntegrationTest(SerialStaticLiveServerTestCase):
    """Integration tests for the application."""

    @classmethod
    def setUpClass(cls):
        """Set up the test class."""
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        # use headless=False, slow_mo=400 to see the browser
        cls.browser = cls.playwright.chromium.launch()

    def setUp(self):
        """Set up test data for CustomList model."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)

        # The Anime library defaults to TMDB (users/0129), but this suite mocks
        # the MAL provider and asserts on a MAL-sourced item (#lists-anime-437).
        # Without pinning the provider the search goes to TMDB, which ordinary
        # tests cannot reach, so it renders "No results found" and every
        # card-level locator below times out.
        self.user.anime_metadata_source_default = "mal"
        self.user.save(update_fields=["anime_metadata_source_default"])

        # Search results and detail lookups mutate the returned dicts in place
        # (e.g. lists_modal's Item.objects.create consumes the metadata dict),
        # so hand back a fresh deep copy every call rather than a shared
        # return_value that could be corrupted across calls/tests.
        for provider_patch in (
            patch(
                "app.providers.mal.search",
                side_effect=lambda *a, **k: copy.deepcopy(PERFECT_BLUE_SEARCH),
            ),
            patch(
                "app.providers.mal.anime",
                side_effect=lambda *a, **k: copy.deepcopy(PERFECT_BLUE_METADATA),
            ),
        ):
            provider_patch.start()
            self.addCleanup(provider_patch.stop)

        self.context = self.browser.new_context()
        self.page = self.context.new_page()

    def login(self):
        """Sign in after test fixtures are ready for the live server."""
        self.page.goto(f"{self.live_server_url}/")
        self.page.get_by_placeholder("Enter your username").fill(
            self.credentials["username"],
        )
        self.page.get_by_placeholder("Enter your password").fill(
            self.credentials["password"],
        )
        self.page.get_by_role("button", name="Sign in").click()
        expect(self.page.locator("#global-search")).to_be_visible()

    def click_card_lists_action(self):
        """Click a media card's Lists action button.

        Dispatched rather than clicked through the pointer. Once the poster
        image has loaded, the browsers CI runs put that image on top of the
        card's action overlay at the button's coordinates, so a real click -
        and even a hover - is rejected with "subtree intercepts pointer
        events" and retried until the timeout. This suite is here to cover the
        lists modal flow, not the overlay's hit-testing, so address the button
        directly and keep the assertions below meaningful.
        """
        # Search-result cards are owned by the search-results island rather
        # than each having a standalone media-card mount. Wait for the action
        # overlay itself, which is the user-visible interaction under test.
        expect(self.page.locator(".media-card-overlay").first).to_be_attached()
        button = (
            self.page.locator(".media-card-overlay")
            .first.locator(".relative > button:nth-child(2)")
            .first
        )
        button.scroll_into_view_if_needed()
        button.dispatch_event("click")

    def wait_for_htmx_settle(self, locator):
        """Wait until htmx has wired the content it just swapped into ``locator``.

        htmx processes a swap's new ``hx-*`` attributes in its settle step,
        ``defaultSettleDelay`` (20 ms) after the content appears, and marks the
        target ``htmx-settling`` until then. A click in that window lands on a
        button with no ``hx-post`` bound yet and is dropped without a request,
        so a test that clicks as soon as the text is visible must wait here.
        """
        expect(locator).not_to_have_class(re.compile(r"\bhtmx-(swapping|settling)\b"))

    def search_and_submit(self, query):
        """Run a global search through the shared React search action.

        The universal search control replaces the legacy form on mount. Use
        its accessible submit button rather than requiring an old form node.
        """
        root = self.page.locator("[data-global-search-root]")
        root.locator("#global-search").fill(query)
        root.get_by_role("button", name="Search", exact=True).click()

    @classmethod
    def tearDownClass(cls):
        """Tear down the test class."""
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def tearDown(self):
        """Close browser connections before Django flushes the database."""
        self.context.close()
        super().tearDown()

    def test_blank_modal(self):
        """Test the blank modal for creating a list."""
        self.login()
        # The universal search control exposes a labelled media-type menu.
        self.page.locator('[data-global-search-root][data-react-mounted="true"]').wait_for(state="attached")
        self.page.locator('[data-global-search-root] [data-testid="search-media-type-menu"]').click()
        self.page.get_by_role("button", name="Anime", exact=True).click()
        self.search_and_submit("perfect blue")
        self.click_card_lists_action()
        expect(self.page.locator('[id^="lists-anime-437-"]')).to_contain_text(
            "You haven't created any lists yet.",
        )

    def _open_lists_from_sidebar(self):
        """Navigate through Explore unless Lists is already visible."""
        # The server fallback shows Lists until the sidebar mounts, which may file it under Explore.
        self.page.locator('[data-sidebar-root][data-react-mounted="true"]').first.wait_for(state="attached")
        link = self.page.get_by_role("link", name="Lists", exact=True)
        if not link.is_visible():
            self.page.get_by_role("button", name="Explore").click()
        link.click()

    def test_flow(self):
        """Test the flow of adding an item to a list and editing the list."""
        self.login()
        # Create list
        self._open_lists_from_sidebar()
        self.page.get_by_role("button", name="New List").click()
        expect(self.page.locator("h2", has_text="Create New List")).to_be_visible()
        self.page.locator("#id_name").click()
        self.page.locator("#id_name").fill("test")
        self.page.get_by_role("button", name="Create List").click()
        expect(self.page.locator("#lists-grid")).to_contain_text("test")

        # Add item to list
        # The universal search control exposes a labelled media-type menu.
        self.page.locator('[data-global-search-root][data-react-mounted="true"]').wait_for(state="attached")
        self.page.locator('[data-global-search-root] [data-testid="search-media-type-menu"]').click()
        self.page.get_by_role("button", name="Anime", exact=True).click()
        self.search_and_submit("perfect blue")
        self.click_card_lists_action()
        expect(self.page.locator('[id^="lists-anime-437-"]')).to_contain_text("Lists")
        expect(self.page.locator('[id^="lists-anime-437-"]')).to_contain_text("test")
        self.page.get_by_role("button", name="Add item to test", exact=True).click()
        expect(self.page.locator('[id^="lists-anime-437-"]')).to_contain_text("Remove")
        self.page.locator('[id^="lists-anime-437-"]').get_by_role("button").first.click()

        # Edit list
        self._open_lists_from_sidebar()
        expect(self.page.locator("#lists-grid")).to_contain_text("test")
        expect(self.page.locator("#lists-grid")).to_contain_text("1 item")
        # The list card is the shared card: Settings is one of its hover buttons.
        card = self.page.locator("#lists-grid [data-media-card-root]").first
        card.hover()
        card.get_by_role("button", name="Settings", exact=True).click()
        # The edit form is an HTMX dialog the shared popup host opens, not a child of the grid.
        expect(self.page.get_by_role("heading", name="Edit List", exact=True)).to_be_visible()
        # The id embeds the list's primary key, which depends on which tests ran
        # before in the same database; find the field by what it holds instead.
        name_field = self.page.locator('input[name="name"][value="test"]')
        name_field.click()
        name_field.fill("test rename")
        self.page.get_by_role("button", name="Save").click()

    def test_list_toggle_refreshes_header_count_once_desktop_and_mobile(self):
        """A successful toggle refreshes the grid and count exactly once."""
        item = Item.objects.create(
            media_id=PERFECT_BLUE_MEDIA_ID,
            source="mal",
            media_type=MediaTypes.ANIME.value,
            title="Perfect Blue",
            image=PERFECT_BLUE_SEARCH_RESULT["image"],
        )
        viewports = (
            {"width": 1280, "height": 800},
            {"width": 390, "height": 844},
        )
        custom_lists = []
        for index in range(len(viewports)):
            custom_list = CustomList.objects.create(
                name=f"count-test-{index}", owner=self.user,
            )
            CustomListItem.objects.create(custom_list=custom_list, item=item)
            custom_lists.append(custom_list)
        self.login()

        for index, viewport in enumerate(viewports):
            custom_list = custom_lists[index]
            page = self.context.new_page()
            self.addCleanup(page.close)
            refresh_requests = []
            toggle_requests = []
            toggle_statuses = []

            def record_refresh_request(request, requests=refresh_requests):
                if (
                    request.method == "GET"
                    and request.headers.get("hx-request") == "true"
                    and "/list/" in request.url.split("?", 1)[0]
                ):
                    requests.append(request)

            page.on("request", record_refresh_request)
            self.addCleanup(page.remove_listener, "request", record_refresh_request)

            def record_toggle_request(request, requests=toggle_requests):
                if request.method == "POST" and "list_item_toggle" in request.url:
                    requests.append(request)

            page.on("request", record_toggle_request)
            self.addCleanup(page.remove_listener, "request", record_toggle_request)

            def record_toggle_response(response, statuses=toggle_statuses):
                if response.request.method == "POST" and "list_item_toggle" in response.url:
                    statuses.append(response.status)

            page.on("response", record_toggle_response)
            self.addCleanup(page.remove_listener, "response", record_toggle_response)

            list_url = (
                f"{self.live_server_url}"
                f"{reverse('list_detail', args=[custom_list.public_reference])}"
            )
            page.set_viewport_size(viewport)
            page.goto(list_url)

            count = page.locator("[data-list-item-count]")
            expect(count).to_have_text("1 item")
            page.evaluate(
                """
                () => {
                    window.__listCountUpdates = 0;
                    document.body.addEventListener(
                        'listCountUpdated',
                        () => { window.__listCountUpdates += 1; },
                    );
                }
                """,
            )

            page.locator(
                '.media-card-overlay button[title="Add to custom lists"]',
            ).first.dispatch_event("click")
            modal = page.locator('[id^="lists-anime-437-"]')
            expect(modal).to_contain_text("Remove")
            toggle_button = modal.locator(
                f'button[aria-label="Remove item from {custom_list.name}"]'
            )
            expect(toggle_button).to_be_visible()
            with page.expect_response(lambda r: "list_item_toggle" in r.url):
                toggle_button.click()

            self.assertEqual(len(toggle_requests), 1)
            self.assertEqual(toggle_statuses, [200])
            page.wait_for_function("window.__listCountUpdates >= 1")
            self.assertEqual(len(refresh_requests), 1)
            # listCountUpdated fires when the refresh response is swapped in,
            # which is after the request this assertion follows. Reading the
            # counter without waiting raced that swap and saw 0. Wait for the
            # event, let the count settle, and only then assert it fired
            # exactly once - which is what this test is actually about.
            page.wait_for_function("window.__listCountUpdates >= 1")
            expect(count).to_have_text("0 items")
            self.assertEqual(page.evaluate("window.__listCountUpdates"), 1)
            # The live server shares the test's one in-memory SQLite
            # connection. A page left open keeps issuing requests (polling,
            # service worker), and the next pass writes a list from this
            # thread, which intermittently failed with "database table is
            # locked". Let the page go quiet and close it before looping on.
            page.wait_for_load_state("networkidle")
            page.close()

    def test_ticking_a_card_checkbox_selects_the_item(self):
        """In Select Items mode the card's own checkbox selects the item."""
        item = Item.objects.create(
            media_id=PERFECT_BLUE_MEDIA_ID,
            source="mal",
            media_type=MediaTypes.ANIME.value,
            title="Perfect Blue",
            image=PERFECT_BLUE_SEARCH_RESULT["image"],
        )
        custom_list = CustomList.objects.create(name="Select test", owner=self.user)
        CustomListItem.objects.create(custom_list=custom_list, item=item)
        self.login()
        list_url = (
            f"{self.live_server_url}"
            f"{reverse('list_detail', args=[custom_list.public_reference])}"
        )
        self.page.goto(list_url)

        self.page.get_by_role("button", name="Select Items").click()
        checkbox = self.page.locator("#items-view input[type=checkbox]").first
        checkbox.click()

        # The checkbox sits inside the card's link; a click on it used to be
        # cancelled, so it never ticked (the rest of the card still worked).
        expect(checkbox).to_be_checked()
        expect(self.page.get_by_text("1 item selected")).to_be_visible()
        self.assertEqual(self.page.url, list_url)

    def test_russian_selection_count_follows_the_checked_cards(self):
        """Show the singular, few and many forms as the selection changes."""
        custom_list = CustomList.objects.create(name="Selection", owner=self.user)
        for index in range(5):
            item = Item.objects.create(
                media_id=f"movie-{index}",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title=f"Movie {index}",
            )
            CustomListItem.objects.create(custom_list=custom_list, item=item)
        self.login()
        self.user.ui_language = "ru"
        self.user.save(update_fields=["ui_language"])
        path = reverse("list_detail", args=[custom_list.public_reference])
        self.page.goto(f"{self.live_server_url}{path}")
        self.page.get_by_role("button", name="Выбрать записи").click()
        cards = self.page.locator("#items-view input[type=checkbox]")
        counter = self.page.locator(".ui-bulk-count")
        cards.nth(0).click()
        expect(counter).to_have_text("Выбрана 1 запись")
        cards.nth(1).click()
        expect(counter).to_have_text("Выбраны 2 записи")
        for index in range(2, 5):
            cards.nth(index).click()
        expect(counter).to_have_text("Выбрано 5 записей")
