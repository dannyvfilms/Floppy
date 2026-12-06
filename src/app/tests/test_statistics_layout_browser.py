import datetime
import os
import re
from itertools import pairwise
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import tag
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from app.models import Item, MediaTypes, Movie, Sources, Status
from app.tests.live_server import SerialStaticLiveServerTestCase

# Widths where the five summary cards are narrowest: a phone, and a laptop with the
# sidebar open (the cards only get ~130px each there).
NARROW_WIDTHS = (360, 1024, 1280)


@tag("slow", "playwright")
class StatisticsLayoutTests(SerialStaticLiveServerTestCase):
    """Nothing on Statistics may spill out of its card or off the screen (#1526)."""

    @classmethod
    def setUpClass(cls):
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def setUp(self):
        cache.clear()
        self.credentials = {"username": "stats-layout", "password": "12345"}
        user = get_user_model().objects.create_user(**self.credentials)
        # Most plays on a Wednesday, the longest English weekday name.
        now = timezone.now()
        wednesday = (now - datetime.timedelta(days=(now.weekday() - 2) % 7)).replace(
            hour=12,
            minute=0,
        )
        for index in range(4):
            item = Item.objects.create(
                media_id=f"movie-{index}",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title=(
                    f"Movie {index}: "
                    "An exceptionally long title about the history of everything"
                ),
                runtime_minutes=120,
                release_datetime=datetime.datetime(
                    2004 + index, 6, 1, tzinfo=datetime.UTC
                ),
                genres=["Mystery"],
                image=f"https://example.com/mystery-{index}.jpg",
            )
            Movie.objects.create(
                item=item,
                user=user,
                status=Status.COMPLETED.value,
                score=7,
                start_date=wednesday - datetime.timedelta(days=7 * index),
                end_date=wednesday - datetime.timedelta(days=7 * index),
            )

    def open_statistics(self, width, height=800):
        context = self.browser.new_context(
            viewport={"width": width, "height": height},
        )
        self.addCleanup(context.close)
        page = context.new_page()
        page.route(
            "https://example.com/mystery-*.jpg",
            lambda route: route.fulfill(
                content_type="image/svg+xml",
                body='<svg xmlns="http://www.w3.org/2000/svg" width="2" height="3"/>',
            ),
        )
        page.goto(f"{self.live_server_url}/")
        page.get_by_placeholder("Enter your username").fill(
            self.credentials["username"],
        )
        page.get_by_placeholder("Enter your password").fill(
            self.credentials["password"],
        )
        page.get_by_role("button", name="Sign in").click()
        page.goto(f"{self.live_server_url}/statistics")
        expect(page.locator('[data-testid="stats-hero-count"]')).to_contain_text(
            "4 titles"
        )
        return page

    def test_summary_cards_keep_their_text_inside(self):
        for width in NARROW_WIDTHS:
            with self.subTest(width=width):
                page = self.open_statistics(width)
                expect(
                    page.locator('[data-testid="stats-summary-card"]')
                    .filter(has=page.get_by_text("Busiest Day", exact=True))
                    .locator('[data-testid="stats-summary-value"]'),
                ).to_be_visible()
                spills = page.evaluate(
                    """() => [...document.querySelectorAll('[data-testid="stats-summary-card"]')]
                      .map((card) => {
                        const box = card.getBoundingClientRect();
                        const text = card.querySelector('[data-testid="stats-summary-value"]');
                        return {
                          title: card.querySelector('[data-testid="stats-summary-label"]')?.textContent.trim(),
                          cardOverflows: card.scrollWidth > card.clientWidth,
                          textOverflows: text.scrollWidth > text.clientWidth,
                          offScreen: window.innerWidth >= 1024
                            && (box.left < 0 || box.right > window.innerWidth),
                        };
                      })
                      .filter((c) => c.cardOverflows || c.textOverflows || c.offScreen)""",
                )
                self.assertEqual(spills, [])

    def test_refresh_spinner_tracks_a_background_sweep(self):
        with patch(
            "app.statistics_sync.background_refreshing", return_value=False
        ) as running:
            page = self.open_statistics(390)
            trigger = page.get_by_test_id("stats-refresh-trigger")
            expect(trigger).to_have_attribute("aria-label", "Refresh statistics")
            running.return_value = True
            page.reload()
            expect(trigger).to_have_attribute("aria-label", "Refreshing statistics")
            expect(trigger.get_by_role("progressbar")).to_be_visible()
            running.return_value = False
            expect(trigger).to_have_attribute(
                "aria-label", "Refresh statistics", timeout=10_000
            )

    def test_compact_metrics_scroll_between_headline_and_highlights(self):
        for width, height in ((320, 800), (390, 844), (780, 420)):
            with self.subTest(width=width):
                page = self.open_statistics(width, height)
                row = page.get_by_test_id("stats-summary-cards")
                cards = row.get_by_test_id("stats-summary-card")
                expect(cards).to_have_count(5)
                expect(cards.get_by_test_id("stats-summary-label")).to_have_text(
                    [
                        "Avg. Daily",
                        "Avg. Rating",
                        "Completion",
                        "Busiest Day",
                        "Streak",
                    ],
                )
                boxes = [card.bounding_box() for card in cards.all()]
                self.assertEqual(
                    len(
                        {
                            (round(box["width"], 1), round(box["height"], 1))
                            for box in boxes
                        }
                    ),
                    1,
                )
                expect(cards.nth(2).get_by_test_id("stats-summary-value")).to_have_text(
                    "100%"
                )
                headline = page.get_by_test_id("stats-hero-count").bounding_box()
                row_box = row.bounding_box()
                highlights = page.get_by_test_id(
                    "stats-highlights-heading"
                ).bounding_box()
                self.assertLess(headline["y"], row_box["y"])
                self.assertLessEqual(row_box["y"] + row_box["height"], highlights["y"])
                self.assertEqual(
                    {card.bounding_box()["y"] for card in cards.all()}, {row_box["y"]}
                )
                self.assertTrue(row.evaluate("el => el.scrollWidth > el.clientWidth"))
                row.evaluate("el => { el.scrollLeft = el.scrollWidth; }")
                row.scroll_into_view_if_needed()
                expect(cards.last).to_be_in_viewport(ratio=0.98)
                self.assertLessEqual(
                    page.evaluate("document.documentElement.scrollWidth"), width
                )

    def test_compact_headline_uses_the_selected_activity_comparison(self):
        page = self.open_statistics(390)
        page.goto(f"{self.live_server_url}/statistics?compare=none")
        overview = page.locator("[data-statistics-summary-root]")
        expect(overview.get_by_text(re.compile(r"Keep exploring\."))).to_be_visible()
        page.goto(f"{self.live_server_url}/statistics?compare=previous_period")
        comparison = overview.get_by_test_id("stats-hero-comparison")
        expect(comparison).to_be_visible()
        expect(comparison).to_contain_text("vs")
        expect(comparison).to_contain_text("New")
        expect(
            overview.get_by_test_id("stats-summary-card").filter(has_text="Activity")
        ).to_have_count(0)
        info = comparison.get_by_role("button", name="Show comparison totals")
        info_box = info.bounding_box()
        label_box = comparison.get_by_test_id(
            "stats-hero-comparison-label"
        ).bounding_box()
        self.assertAlmostEqual(
            info_box["y"] + info_box["height"] / 2,
            label_box["y"] + label_box["height"] / 2,
            delta=1,
        )
        info.click()
        tooltip = page.get_by_role("tooltip")
        expect(tooltip).to_contain_text("0h")
        expect(tooltip).to_contain_text("No activity")

    def test_highlights_show_one_subtitle_line_and_append_memories_to_the_rail(self):
        Item.objects.filter(media_id="movie-0").update(runtime_minutes=220)
        Movie.objects.filter(item__media_id="movie-1").update(score=9)
        for width in (320, 390, 430, 780, 1440):
            with self.subTest(width=width):
                page = self.open_statistics(width)
                rail = page.get_by_test_id("stats-highlights-rail")
                cards = rail.get_by_test_id("stats-highlight-card")
                expect(cards.nth(0)).to_contain_text("Most Watched")
                expect(cards.nth(1)).to_contain_text("Highest Rated")
                expect(cards.nth(2)).to_contain_text("Top Medium")
                medium = cards.nth(2)
                expect(medium.locator("img")).to_have_attribute(
                    "src", re.compile(r"mystery-[23]\.jpg$")
                )
                genre = cards.filter(has_text="Top Genre")
                expect(genre.locator("img")).to_have_attribute(
                    "src", re.compile(r"mystery-[23]\.jpg$")
                )
                self.assertNotEqual(
                    medium.locator("img").get_attribute("src"),
                    genre.locator("img").get_attribute("src"),
                )
                expect(genre.locator("a").first).to_have_attribute(
                    "href", re.compile(r"/movie/movie-[23]/")
                )
                expect(rail.get_by_text("Favorite Decade")).to_have_count(0)
                expect(cards.nth(cards.count() - 2)).to_contain_text("First Play")
                expect(cards.last).to_contain_text("Last Play")
                expect(
                    page.get_by_role("heading", name="Memories", exact=True)
                ).to_have_count(0)
                subtitles = cards.first.locator(".media-card-year")
                expect(subtitles).to_have_count(1)
                expect(subtitles).to_contain_text(" · ")
                self.assertEqual(
                    subtitles.evaluate("e => getComputedStyle(e).webkitLineClamp"), "1"
                )
                sizes = {
                    (card.bounding_box()["width"], card.bounding_box()["height"])
                    for card in cards.all()
                }
                self.assertEqual(len(sizes), 1)
                if width <= 430:
                    first, second = (
                        cards.nth(0).bounding_box(),
                        cards.nth(1).bounding_box(),
                    )
                    content = page.get_by_test_id(
                        "stats-highlights-heading"
                    ).bounding_box()
                    self.assertAlmostEqual(first["x"], content["x"], delta=1)
                    self.assertAlmostEqual(
                        second["x"] - first["x"] - first["width"], 12, delta=1
                    )
                    self.assertAlmostEqual(first["width"], 110, delta=1)
                else:
                    self.assertAlmostEqual(
                        cards.first.bounding_box()["width"], 176, delta=1
                    )
                titles = cards.locator(".media-card-title")
                expect(titles.first).to_contain_text("history of everything")
                self.assertTrue(
                    titles.evaluate_all("""titles => titles.every(title => {
                    const box = title.getBoundingClientRect();
                    const card = title.closest('[data-testid="stats-highlight-card"]').getBoundingClientRect();
                    return title.scrollWidth <= title.clientWidth && title.scrollHeight <= title.clientHeight
                        && box.bottom <= card.bottom && box.top >= card.top;
                })""")
                )

    def test_highlights_follow_comfortable_mobile_grid(self):
        get_user_model().objects.filter(username=self.credentials["username"]).update(
            mobile_grid_layout="comfortable"
        )
        page = self.open_statistics(390)
        cards = page.get_by_test_id("stats-highlights-rail").get_by_test_id(
            "stats-highlight-card"
        )
        self.assertAlmostEqual(cards.first.bounding_box()["width"], 168, delta=1)

    def test_movie_filter_uses_matching_decade_artwork(self):
        Item.objects.filter(media_id="movie-0").update(image="")
        page = self.open_statistics(390)
        page.goto(f"{self.live_server_url}/statistics?media-type=movie")
        decade = (
            page.get_by_test_id("stats-highlights-rail")
            .get_by_test_id("stats-highlight-card")
            .filter(
                has_text="Favorite Decade",
            )
        )
        expect(decade).to_contain_text("2000s")
        expect(decade.locator("img")).to_have_attribute(
            "src", re.compile(r"mystery-[1-3]\.jpg$")
        )
        expect(
            page.get_by_test_id("stats-highlights-rail").get_by_text("Top Medium")
        ).to_have_count(0)

    def test_large_bar_chart_values_keep_axis_labels_inside_the_plot(self):
        # Synthetic runtimes give the four existing movies thousands of hours
        # of activity, without creating thousands of database fixtures.
        Item.objects.filter(media_id__startswith="movie-").update(
            runtime_minutes=60_000
        )
        cache.clear()
        for width in (360, 1280):
            with self.subTest(width=width):
                page = self.open_statistics(width)
                hours = page.locator('[data-props-id="statistics-charts-hours"]')
                axes = hours.get_by_test_id("statistics-bar-axis")
                expect(axes).to_have_count(3)
                for axis in axes.all():
                    result = axis.evaluate(
                        """axis => {
                          const bounds = axis.getBoundingClientRect();
                          const ticks = [...axis.querySelectorAll('[data-testid="statistics-bar-tick"]')];
                          const boxes = ticks.map(tick => tick.getBoundingClientRect());
                          return {
                            values: ticks.map(tick => Number(tick.textContent)),
                            inside: boxes.every(box => {
                              const centre = (box.top + box.bottom) / 2;
                              return centre >= bounds.top - 1 && centre <= bounds.bottom + 1;
                            }),
                            overlap: boxes.some((box, index) =>
                              index > 0 && box.top < boxes[index - 1].bottom - 1),
                            aligned: boxes.every((box, index) => Math.abs(
                              (box.top + box.bottom) / 2 - bounds.top
                              - index * bounds.height / (boxes.length - 1)
                            ) <= 1),
                          };
                        }""",
                    )
                    values = result["values"]
                    self.assertGreaterEqual(len(values), 2)
                    self.assertLessEqual(len(values), 6)
                    self.assertGreaterEqual(values[0], 1000)
                    self.assertEqual(values[-1], 0)
                    self.assertEqual(len(set(values)), len(values))
                    self.assertEqual(values, sorted(values, reverse=True))
                    self.assertTrue(result["inside"], result)
                    self.assertFalse(result["overlap"], result)
                    self.assertTrue(result["aligned"], result)

    def test_crowded_bar_charts_keep_bars_apart(self):
        # A play in every hour fills all 24 slots of Hours by Time of Day.
        user = get_user_model().objects.get(username=self.credentials["username"])
        item = Item.objects.get(media_id="movie-0")
        day = timezone.now() - datetime.timedelta(days=60)
        for hour in range(24):
            played = day.replace(hour=hour, minute=30)
            Movie.objects.create(
                item=item,
                user=user,
                status=Status.COMPLETED.value,
                score=hour % 10 + 1,
                start_date=played,
                end_date=played,
            )
        cache.clear()
        for width in (360, 1024, 1280):
            with self.subTest(width=width):
                page = self.open_statistics(width)
                hours = page.locator('[data-props-id="statistics-charts-hours"]')
                chart = hours.get_by_role(
                    "img", name=re.compile("^Hours by Time of Day")
                )
                bars = chart.get_by_test_id("statistics-bar")
                expect(bars).to_have_count(24)
                boxes = [bar.bounding_box() for bar in bars.all()]
                gaps = [
                    right["x"] - (left["x"] + left["width"])
                    for left, right in pairwise(boxes)
                ]
                self.assertGreaterEqual(min(gaps), 1, boxes)
                for label in hours.get_by_role("img").all():
                    shown = label.get_by_test_id("statistics-bar-label").evaluate_all(
                        """els => els.map(el => ({
                          centre: (el.getBoundingClientRect().left + el.getBoundingClientRect().right) / 2,
                          cut: el.scrollWidth > el.clientWidth,
                        }))""",
                    )
                    self.assertFalse(any(entry["cut"] for entry in shown), shown)
                    spacing = [b["centre"] - a["centre"] for a, b in pairwise(shown)]
                    self.assertGreaterEqual(min(spacing), 17, shown)
                values = page.get_by_test_id("statistics-bar-value")
                expect(values.first).to_be_visible()
                ink = values.evaluate_all(
                    """els => els.map(el => {
                      const range = document.createRange();
                      range.selectNodeContents(el);
                      const box = range.getBoundingClientRect();
                      return [box.left, box.right, box.top, box.bottom];
                    })""",
                )
                clashes = [
                    (a, b)
                    for a, b in pairwise(ink)
                    if b[0] < a[1] - 0.5 and b[2] < a[3] and a[2] < b[3]
                ]
                self.assertFalse(clashes, clashes)

    def test_populated_overview_panels_stay_inside_the_page(self):
        for width in (320, 360, 1280):
            with self.subTest(width=width):
                self.check_overview_panels(width)

    def check_overview_panels(self, width):
        page = self.open_statistics(width)
        overview = (
            page.locator('[data-statistics-sections-root][data-section="overview"]')
            .filter(
                has=page.get_by_text("Most Played", exact=True),
            )
            .first
        )
        expect(overview.get_by_text("Most Played", exact=True)).to_be_visible()
        panels = overview.locator('[data-testid="statistics-overview-panel"]')
        self.assertGreater(panels.count(), 0)
        spills = panels.evaluate_all(
            """panels => panels.filter(panel => {
              const box = panel.getBoundingClientRect();
              const parent = panel.closest('[data-statistics-sections-root]').getBoundingClientRect();
              return box.left < parent.left - 1 || box.right > parent.right + 1;
            }).map(panel => panel.textContent.slice(0, 80))""",
        )
        self.assertEqual(spills, [])
        self.assertLessEqual(
            page.evaluate("document.documentElement.scrollWidth"), width
        )

    def test_summary_values_are_not_broken_mid_word(self):
        for width in NARROW_WIDTHS:
            with self.subTest(width=width):
                page = self.open_statistics(width)
                value = (
                    page.locator('[data-testid="stats-summary-card"]')
                    .filter(has=page.get_by_text("Busiest Day", exact=True))
                    .locator('[data-testid="stats-summary-value"]')
                )
                expect(value).to_be_visible()
                lines = value.evaluate(
                    "(el) => Math.round(el.getBoundingClientRect().height"
                    " / parseFloat(getComputedStyle(el).lineHeight))",
                )
                self.assertEqual(lines, 1)

    def test_average_rating_rows_stay_inside_their_card(self):
        for width in NARROW_WIDTHS:
            with self.subTest(width=width):
                page = self.open_statistics(width)
                card = page.locator('[data-testid="stats-summary-card"]').filter(
                    has=page.get_by_text("Avg. Rating", exact=True),
                )
                score = card.locator('[data-testid="stats-summary-value"]')
                expect(score).to_have_text(re.compile(r"^7(?:\.0)?(?:\s*/\s*10)?$"))
                expect(score).to_be_visible()
                inside = page.evaluate(
                    """([cardEl, scoreEl]) =>
                      scoreEl.getBoundingClientRect().right
                        <= cardEl.getBoundingClientRect().right""",
                    [card.element_handle(), score.element_handle()],
                )
                self.assertTrue(inside)

    def test_explore_reveal_reverses_and_respects_reduced_motion(self):
        page = self.open_statistics(1280, height=450)
        button = page.get_by_role("button", name="Explore")
        reveal = page.locator(".sidebar-reveal")
        expect(button).to_have_attribute("aria-expanded", "false")
        self.assertTrue(reveal.locator("..").evaluate("el => el.inert"))
        # Hidden while closed, so the load-time measurement records no layout shift.
        self.assertEqual(
            reveal.locator("..").evaluate("el => getComputedStyle(el).visibility"),
            "hidden",
        )

        button.click()
        expect(button).to_have_attribute("aria-expanded", "true")
        self.assertEqual(
            reveal.locator("..").evaluate("el => getComputedStyle(el).visibility"),
            "visible",
        )
        expect(
            reveal.get_by_role("link", name="Statistics", exact=True)
        ).to_be_visible()
        self.assertFalse(reveal.locator("..").evaluate("el => el.inert"))
        self.assertEqual(
            reveal.evaluate("el => getComputedStyle(el).transitionProperty"),
            "transform",
        )
        self.assertTrue(
            reveal.evaluate("""el => [...el.querySelectorAll('div')].some(
            child => getComputedStyle(child).overflowY === 'auto' && child.scrollHeight > child.clientHeight
        )""")
        )

        # Reverse before the transition ends; the last click must win.
        button.click()
        button.click()
        page.wait_for_timeout(300)
        expect(button).to_have_attribute("aria-expanded", "true")
        self.assertEqual(
            reveal.evaluate("el => getComputedStyle(el).transform"),
            "matrix(1, 0, 0, 1, 0, 0)",
        )
        page.emulate_media(reduced_motion="reduce")
        button.click()
        expect(button).to_have_attribute("aria-expanded", "false")
        self.assertLess(
            float(
                reveal.evaluate(
                    "el => parseFloat(getComputedStyle(el).transitionDuration)"
                )
            ),
            0.001,
        )
        self.assertTrue(reveal.locator("..").evaluate("el => el.inert"))
        self.assertEqual(
            reveal.locator("..").evaluate("el => getComputedStyle(el).visibility"),
            "hidden",
        )

    def test_boosted_sidebar_navigation_initialises_the_page(self):
        # hx-boost swaps the body, and Alpine used to run before the externally
        # loaded date-range.js, leaving the whole component uninitialised (#1667).
        # Build the snapshot through the test client first: a cold Statistics
        # response can take longer than the boosted swap's timeout on CI, and
        # this test is about the swap, not the first build.
        self.client.force_login(
            get_user_model().objects.get(username=self.credentials["username"]),
        )
        self.assertEqual(self.client.get("/statistics").status_code, 200)
        context = self.browser.new_context(viewport={"width": 1280, "height": 800})
        self.addCleanup(context.close)
        page = context.new_page()
        page.goto(f"{self.live_server_url}/")
        page.get_by_placeholder("Enter your username").fill(
            self.credentials["username"],
        )
        page.get_by_placeholder("Enter your password").fill(
            self.credentials["password"],
        )
        page.get_by_role("button", name="Sign in").click()
        # Wait for the post-login document and its deferred Home rows, otherwise
        # the login/navigation can finish after the marker is set or the boosted
        # request can queue behind them on the serial test server.
        expect(
            page.locator('[data-sidebar-root][data-react-mounted="true"]')
        ).to_be_visible()
        page.wait_for_load_state("networkidle")

        # A full page load would drop this marker; a boosted swap keeps it.
        page.evaluate("window.__floppyBoostMarker = 'home'")
        # Statistics moved to Explore; this lower nav remains hx-boosted.
        page.get_by_role("button", name="Explore").click()
        page.get_by_role("link", name="Statistics", exact=True).click()

        expect(page.locator('[data-testid="stats-hero-count"]')).to_contain_text(
            "4 titles",
            timeout=15000,
        )
        expect(page.get_by_test_id("stats-range-trigger")).not_to_be_empty()
        expect(
            page.locator('[data-testid="stats-summary-card"]')
            .filter(has=page.get_by_text("Busiest Day", exact=True))
            .locator('[data-testid="stats-summary-value"]'),
        ).to_be_visible()
        self.assertEqual(page.evaluate("window.__floppyBoostMarker"), "home")

    def test_dropdown_menus_stay_on_a_short_screen(self):
        for width in (1100, 800, 640, 320):
            page = self.open_statistics(width, height=600)
            toolbar = page.get_by_test_id("stats-toolbar")
            buttons = toolbar.get_by_role("button").all()
            self.assertEqual(len(buttons), 3)
            positions = [button.bounding_box() for button in buttons]
            self.assertTrue(
                all(abs(box["y"] - positions[0]["y"]) <= 1 for box in positions)
            )
            if width >= 768:
                hero = page.get_by_test_id("stats-hero-count").bounding_box()
                self.assertLess(positions[0]["y"], hero["y"] + hero["height"])
            menu_names = ("media", "range")
            for name in menu_names:
                with self.subTest(width=width, menu=name):
                    page.get_by_test_id(f"stats-{name}-trigger").click()
                    menu = page.get_by_test_id(f"stats-{name}-menu")
                    expect(menu).to_be_visible()
                    bounds = menu.bounding_box()
                    self.assertGreaterEqual(bounds["y"], 0)
                    self.assertLessEqual(bounds["y"] + bounds["height"], 600)
                    self.assertLessEqual(bounds["x"] + bounds["width"], width)
                    if name == "range":
                        menu.get_by_role("menuitem", name="Compare to:").click()
                        expect(
                            menu.get_by_role("menuitem", name="Previous period")
                        ).to_be_visible()
                        expect(
                            menu.get_by_role("menuitem", name="Last year")
                        ).to_be_visible()
                    page.keyboard.press("Escape")
                    expect(menu).to_be_hidden()

    def test_preferences_button_fits_the_duo_rail_and_saves(self):
        page = self.open_statistics(390, height=700)
        trigger = page.get_by_test_id("stats-preferences-trigger")
        expect(trigger).to_have_css("width", "56px")
        expect(trigger).to_have_css("right", "24px")

        page.evaluate(
            """() => {
                document.documentElement.style.setProperty('--safe-right', '40px');
                window.dispatchEvent(new Event('resize'));
            }""",
        )
        expect(trigger).to_have_css("width", "28px")
        expect(trigger).to_have_css("right", "6px")
        # Safari tabs paint beyond their hit-testable viewport.
        page.evaluate(
            "document.documentElement.toggleAttribute('data-safari-rail', true)"
        )
        expect(trigger).to_have_css("width", "56px")
        expect(trigger).to_have_css("right", "40px")
        page.evaluate("document.documentElement.removeAttribute('data-safari-rail')")
        expect(trigger).to_have_css("width", "28px")
        trigger.click()
        sheet = page.get_by_role("dialog", name="Statistics Preferences")
        save = sheet.get_by_role("button", name="Save", exact=True)
        last_setting = sheet.get_by_role("button", name="Rating Scale:")
        save.click(trial=True)
        self.assertLess(sheet.bounding_box()["height"], 500)
        setting_bounds = last_setting.bounding_box()
        self.assertLess(
            save.bounding_box()["y"] - setting_bounds["y"] - setting_bounds["height"],
            65,
        )
        page.get_by_role("button", name="Week Start Day: Monday").click()
        page.get_by_role("radio", name="Sunday").click()
        with page.expect_response("**/statistics/preferences") as saved:
            page.get_by_role("button", name="Save", exact=True).click()
        self.assertTrue(saved.value.ok)
        self.assertIn("week_start_day=sunday", saved.value.request.post_data)
        expect(trigger).to_be_visible()
        trigger.click()
        expect(
            page.get_by_role("button", name="Week Start Day: Sunday")
        ).to_be_visible()
