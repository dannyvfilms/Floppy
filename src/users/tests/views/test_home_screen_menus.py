"""Browser coverage for the shared Home screen editor on the settings page."""

import json
import os
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import tag
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from app.tests.live_server import SerialStaticLiveServerTestCase
from users.home_screen import save_home_screen_configuration
from users.models import HomeScreenRow


@tag("slow", "playwright")
class HomeScreenMenuTests(SerialStaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        environment = patch.dict(os.environ, {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"})
        environment.start()
        cls.addClassCleanup(environment.stop)
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="menu-test")
        save_home_screen_configuration(
            self.user,
            json.dumps(
                [
                    {
                        "media_type": "movie",
                        "rows": [
                            {
                                "row_type": "library_query",
                                "enabled": True,
                                "filters": {"status": [status]},
                                "sort_by": "title",
                            }
                            for status in ("In progress", "Planning", "Completed")
                        ],
                    }
                ]
            ),
        )
        self.client.force_login(self.user)
        # Service-worker requests can bypass the route used to inject filter options.
        self.page = self.browser.new_page(
            viewport={"width": 1280, "height": 900}, service_workers="block"
        )
        self.addCleanup(self.page.close)
        # A request the page made on reload can still be inside a route handler.
        # Let it go before closing, or its error surfaces in a later test.
        self.addCleanup(self.page.unroute_all, behavior="ignoreErrors")
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.context.add_cookies(
            [
                {
                    "name": settings.SESSION_COOKIE_NAME,
                    "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                    "url": self.live_server_url,
                }
            ]
        )
        self.page.goto(self.live_server_url + reverse("home_screen"))
        self.section = self.expand("movie")

    def expand(self, media_type):
        # Rows are one flat list now (#2356): there is no section to expand,
        # and a media type's filter fields load when a row menu opens.
        return self.page

    def rows(self, section=None):
        return self.page.get_by_test_id("home-row")

    def chip(self, row, name):
        return row.get_by_role("button", name=name, exact=True)

    def menu(self):
        return self.page.get_by_role("dialog")

    def option(self, name):
        return self.menu().get_by_role("menuitem", name=name, exact=True)

    def save(self):
        # Saving is a form post; reloading mid-navigation can crash the page.
        with self.page.expect_navigation():
            self.page.get_by_role("button", name="Save Home Screen").click()

    def assert_fits(self):
        self.assertFalse(
            self.page.evaluate("document.documentElement.scrollWidth > innerWidth"),
            "The Home screen editor must fit the viewport",
        )

    def add_all_row(self, name):
        self.page.get_by_role("button", name="Add Row", exact=True).click()
        self.option("All media").click()
        self.option(name).click()
        return self.rows().last

    def test_row_title_headers_and_label_colour_are_saved(self):
        title = self.rows().first.get_by_label("Row name")
        title.click()
        expect(title).to_be_focused()
        title.fill("My movies")
        self.page.get_by_label("Movies label color").fill("#123abc")
        headers = self.page.get_by_role("switch", name="Media Type Headers")
        was_checked = headers.get_attribute("aria-checked")
        headers.click()
        self.save()

        self.user.refresh_from_db()
        self.assertEqual(self.user.home_media_type_chip_colors["movie"], "#123ABC")
        self.assertNotEqual(str(self.user.home_show_media_type_headers).lower(), was_checked)
        section = self.expand("movie")
        expect(self.rows(section).first.get_by_label("Row name")).to_have_value("My movies")
        self.assertEqual(self.errors, [])

    def test_rows_reorder_by_dragging_and_save(self):
        def saved_order():
            return [
                row.filters["status"][0]
                for row in HomeScreenRow.objects.filter(
                    user=self.user, media_type="movie"
                ).order_by("position")
            ]

        handles = self.section.get_by_role("button", name="Reorder row")
        handles.nth(2).drag_to(handles.nth(0))
        expect(self.rows().first).to_contain_text("Completed")
        self.save()
        self.assertEqual(saved_order(), ["Completed", "In progress", "Planning"])

    def test_rows_reorder_from_the_keyboard_and_save(self):
        # The drag handle is the keyboard control too: no pointer gesture needed.
        handle = self.section.get_by_role("button", name="Reorder row: Completed")
        handle.focus()
        self.page.keyboard.press("ArrowUp")
        expect(self.rows().nth(1)).to_contain_text("Completed")
        self.page.keyboard.press("ArrowUp")
        expect(self.rows().first).to_contain_text("Completed")
        self.save()
        self.assertEqual(
            [
                row.filters["status"][0]
                for row in HomeScreenRow.objects.filter(
                    user=self.user, media_type="movie"
                ).order_by("position")
            ],
            ["Completed", "In progress", "Planning"],
        )
        self.assertEqual(self.errors, [])

    def test_last_watched_preset_saves_a_mixed_library_row(self):
        row = self.add_all_row("Last Watched")
        expect(row.get_by_label("Row name")).to_have_value("Last Watched")
        self.save()
        saved = HomeScreenRow.objects.get(user=self.user, title="Last Watched")
        self.assertEqual(saved.row_type, "library_query")
        self.assertEqual(saved.sort_by, "end_date")
        self.assertEqual(saved.direction, "desc")
        self.assertEqual(set(saved.filters["media_types"]), {"movie", "tv"})
        self.assertEqual(
            set(saved.filters["status"]),
            {"In progress", "Completed", "Paused", "Dropped"},
        )
        self.assertEqual(saved.filters["media_subviews"]["tv"], "episodes")

    def test_not_yet_rated_preset_saves_a_mixed_library_row(self):
        row = self.add_all_row("Not Yet Rated")
        expect(row.get_by_label("Row name")).to_have_value("Not Yet Rated")
        self.save()
        saved = HomeScreenRow.objects.get(user=self.user, title="Not Yet Rated")
        self.assertEqual(saved.row_type, "library_query")
        self.assertEqual((saved.sort_by, saved.direction), ("end_date", "desc"))
        self.assertEqual(set(saved.filters["media_types"]), {"movie", "tv"})
        self.assertEqual(saved.filters["media_subviews"]["tv"], "seasons")
        self.assertEqual(saved.filters["status"], ["Completed"])
        self.assertEqual(saved.filters["rating"], "not_rated")
        self.assertEqual(saved.filters["progress"], "all")

    def test_upcoming_preset_saves_a_mixed_library_row(self):
        row = self.add_all_row("Upcoming")
        expect(row.get_by_label("Row name")).to_have_value("Upcoming")
        self.save()
        saved = HomeScreenRow.objects.get(user=self.user, title="Upcoming")
        self.assertEqual(saved.row_type, "library_query")
        self.assertEqual((saved.sort_by, saved.direction), ("upcoming", "asc"))
        self.assertEqual(saved.filters["release"], "upcoming")
        self.assertEqual(
            set(saved.filters["status"]), {"Planning", "In progress", "Completed"}
        )
        self.assertNotIn("music", saved.filters["media_types"])

    def test_all_media_nested_levels_save_and_keyboard_backtracks(self):
        row = self.add_all_row("Library Row")
        trigger = self.chip(row, "Filter")
        trigger.click()
        media_types = self.menu().get_by_role("button", name="Media types", exact=True)
        media_types.click()
        for family, level in (("TV Shows", "Episodes"), ("Music", "Albums"), ("Podcasts", "Shows")):
            arrow = self.menu().get_by_role("button", name=f"Display level for {family}", exact=True)
            arrow.focus()
            self.page.keyboard.press("Enter")
            self.option(level).click()
            expect(self.option(level)).to_have_attribute("aria-pressed", "true")
            self.page.keyboard.press("Escape")
            expect(arrow).to_be_focused()
        self.page.keyboard.press("Escape")
        expect(media_types).to_be_focused()
        self.page.keyboard.press("Escape")
        expect(self.menu()).to_have_count(0)
        expect(trigger).to_have_attribute("aria-expanded", "false")
        expect(trigger).to_be_focused()
        self.save()
        saved = HomeScreenRow.objects.filter(user=self.user, media_type="all").last()
        self.assertEqual(
            saved.filters["media_subviews"],
            {"tv": "episodes", "music": "albums", "podcast": "shows"},
        )
        self.assertEqual(self.errors, [])

    def test_filter_menu_does_not_render_unopened_option_lists(self):
        def many_tags(route):
            response = route.fetch()
            payload = response.json()
            field = next(field for field in payload["filter_fields"] if field["key"] == "tag")
            field["options"] = [{"value": f"Tag {index}", "label": f"Tag {index}"} for index in range(2000)]
            route.fulfill(response=response, json=payload)

        self.page.route("**/filter-fields?media_type=all", many_tags)
        row = self.add_all_row("Library Row")
        self.chip(row, "Filter").click()
        media_types = self.menu().get_by_role("button", name="Media types", exact=True)
        expect(media_types).to_be_visible()
        expect(self.menu().get_by_text("Tag 1999")).to_have_count(0)
        media_types.click()
        expect(self.menu().get_by_role("button", name="Display level for TV Shows")).to_be_visible()
        expect(self.menu().get_by_text("Tag 1999")).to_have_count(0)

    def test_row_menus_work_at_every_width_one_at_a_time(self):
        for width in (1280, 768, 390):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 900})
                self.page.reload()
                self.section = self.expand("movie")
                first, second = self.rows().nth(0), self.rows().nth(1)

                sort = self.chip(first, "Sort: Title")
                sort.focus()
                self.page.keyboard.press("Enter")
                expect(self.menu()).to_have_count(1)
                self.assert_fits()
                self.page.keyboard.press("Escape")
                expect(self.menu()).to_have_count(0)
                expect(sort).to_be_focused()
                sort.click()
                self.option("Date Added").click()
                expect(self.menu()).to_have_count(0)
                expect(self.chip(first, "Sort: Date Added")).to_be_visible()

                # A press outside closes the menu; the next row's menu then opens alone.
                # Status now lives in the same Filter menu as every other field.
                self.chip(second, "Filter").click()
                expect(self.menu()).to_have_count(1)
                self.page.mouse.click(5, 5)
                expect(self.menu()).to_have_count(0)
                self.chip(second, "Filter").click()
                expect(self.menu()).to_have_count(1)
                self.menu().get_by_role("button", name="Status", exact=True).click()
                self.option("Completed").click()
                expect(self.option("Completed")).to_have_attribute("aria-pressed", "true")
                self.assert_fits()
                self.page.keyboard.press("Escape")
                expect(self.menu()).to_have_count(1)
                self.page.keyboard.press("Escape")
                expect(self.menu()).to_have_count(0)

    def test_unified_filter_editor_edits_conditions_without_losing_others(self):
        # The first row starts as Status In progress only; broaden it in one menu.
        row = self.rows().first
        self.chip(row, "Filter").click()
        status_field = self.menu().get_by_role("button", name="Status", exact=True)
        expect(status_field).to_contain_text("In Progress")
        # Progress is a TV/Anime condition, so a Movies row never offers it.
        expect(self.menu().get_by_role("button", name="Progress", exact=True)).to_have_count(0)

        status_field.click()
        self.option("Completed").click()
        expect(self.option("Completed")).to_have_attribute("aria-pressed", "true")
        self.page.keyboard.press("Escape")
        expect(self.menu().get_by_role("button", name="Status", exact=True)).to_contain_text(
            "2 Statuses"
        )

        # A single-value choice returns to the field list with every other
        # condition still showing as active.
        self.menu().get_by_role("button", name="Rating", exact=True).click()
        self.option("Not Rated").click()
        expect(self.menu()).to_have_count(1)
        expect(self.menu().get_by_role("button", name="Rating", exact=True)).to_contain_text(
            "Not Rated"
        )
        expect(self.menu().get_by_role("button", name="Status", exact=True)).to_contain_text(
            "2 Statuses"
        )
        self.page.keyboard.press("Escape")
        expect(self.menu()).to_have_count(0)
        expect(row).to_contain_text("Status: In Progress, Completed")
        expect(row).to_contain_text("Rating: Not Rated")

        self.save()
        saved = HomeScreenRow.objects.filter(
            user=self.user, media_type="movie"
        ).order_by("position")[0]
        self.assertEqual(set(saved.filters["status"]), {"In progress", "Completed"})
        self.assertEqual(saved.filters["rating"], "not_rated")

        # Reopening after saving shows the same conditions, and clearing just
        # Rating leaves the statuses untouched.
        self.section = self.expand("movie")
        row = self.rows().first
        self.chip(row, "Filter").click()
        expect(self.menu().get_by_role("button", name="Status", exact=True)).to_contain_text(
            "2 Statuses"
        )
        expect(self.menu().get_by_role("button", name="Rating", exact=True)).to_contain_text(
            "Not Rated"
        )
        self.menu().get_by_role("button", name="Rating", exact=True).click()
        self.option("All").click()
        expect(self.menu().get_by_role("button", name="Rating", exact=True)).to_contain_text("All")
        expect(self.menu().get_by_role("button", name="Status", exact=True)).to_contain_text(
            "2 Statuses"
        )
        self.page.keyboard.press("Escape")

        # The root All item now clears Status too, in the same menu.
        self.chip(row, "Filter").click()
        self.option("All").click()
        expect(self.menu()).to_have_count(0)
        self.save()
        # Saving recreates the rows, so fetch the first one afresh.
        saved = HomeScreenRow.objects.filter(
            user=self.user, media_type="movie"
        ).order_by("position")[0]
        self.assertEqual(saved.filters["status"], [])
        self.assertEqual(self.errors, [])

    def test_add_row_menu_can_be_closed_from_a_keyboard_focused_option(self):
        trigger = self.page.get_by_role("button", name="Add Row", exact=True)
        trigger.focus()
        self.page.keyboard.press("Enter")
        expect(trigger).to_have_attribute("aria-expanded", "true")
        self.option("All media").focus()
        self.page.keyboard.press("Escape")
        expect(trigger).to_have_attribute("aria-expanded", "false")
        expect(trigger).to_be_focused()

    def test_list_suggestions_pick_a_list_and_close_for_menus(self):
        self.page.route(
            "**/*media_type=movie&q=*",
            lambda route: route.fulfill(
                json={"results": [{"id": 1, "name": "Favorites", "is_smart": False}]}
            ),
        )
        self.page.get_by_role("button", name="Add List", exact=True).click()
        self.option("Movies").click()
        list_row = self.rows().last
        search = list_row.get_by_placeholder("Search lists and smart lists")
        suggestion = list_row.get_by_role("button", name="Favorites")

        search.fill("fav")
        expect(suggestion).to_be_visible()
        self.chip(self.rows().first, "Sort: Title").click()
        expect(suggestion).to_have_count(0)
        self.page.keyboard.press("Escape")
        # The closing menu hands focus back to its chip after it has gone. Typing
        # before that lets the late hand-back blur the search and close the list.
        expect(self.chip(self.rows().first, "Sort: Title")).to_be_focused()

        search.fill("favo")
        expect(suggestion).to_be_visible()
        self.page.keyboard.press("Escape")
        expect(suggestion).to_have_count(0)
        search.fill("favor")
        suggestion.click()
        expect(list_row).to_contain_text("Selected: Favorites")
        expect(search).to_have_value("Favorites")
        self.assertEqual(self.errors, [])
