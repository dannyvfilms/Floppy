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

from app.models import (
    Album,
    Artist,
    Game,
    Item,
    MediaTypes,
    Movie,
    Music,
    Sources,
    Status,
)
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
        if wednesday > now:  # a play dated later today is not history yet
            wednesday -= datetime.timedelta(days=7)
        if timezone.localdate(wednesday) == timezone.localdate():
            # A play dated today is "Today in Your History" and adds a card.
            wednesday -= datetime.timedelta(days=7)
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

    def open_statistics(self, width, height=800, titles=4):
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
            f"{titles} titles"
        )
        # The theme-reveal transform can move the row between two measurements.
        # Wait for the page to settle before comparing exact card coordinates.
        expect(page.locator("main > .container")).to_have_css("transform", "none")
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
                        const text = card.querySelector('[data-testid="stats-summary-value"]');
                        return {
                          title: card.querySelector('[data-testid="stats-summary-label"]')?.textContent.trim(),
                          cardOverflows: card.scrollWidth > card.clientWidth,
                          textOverflows: text.scrollWidth > text.clientWidth,
                        };
                      })
                      .filter((c) => c.cardOverflows || c.textOverflows)""",
                )
                self.assertEqual(spills, [])

    def assert_rows_line_up(self, page, card_width):
        cards = page.get_by_test_id("stats-summary-card")
        highlights = page.get_by_test_id("stats-highlight-card")
        expect(cards).to_have_count(5)
        expect(highlights.first).to_be_visible()
        rows = [
            page.get_by_test_id(name).bounding_box()
            for name in ("stats-summary-cards", "stats-highlights-rail")
        ]
        # Same left and right edge, so both rows cut off at the same place.
        self.assertAlmostEqual(rows[0]["x"], rows[1]["x"], delta=1)
        self.assertAlmostEqual(rows[0]["width"], rows[1]["width"], delta=1)
        pairs = list(zip(cards.all(), highlights.all(), strict=False))
        self.assertGreaterEqual(len(pairs), 3)
        for card, highlight in pairs:
            box, other = card.bounding_box(), highlight.bounding_box()
            self.assertAlmostEqual(box["width"], card_width, delta=1)
            self.assertAlmostEqual(box["width"], other["width"], delta=1)
            self.assertAlmostEqual(box["x"], other["x"], delta=1)

    def test_summary_cards_line_up_with_highlight_cards(self):
        for width, card_width in (
            (320, 110),
            (390, 110),
            (620, 176),
            (1024, 176),
            (1440, 176),
        ):
            with self.subTest(width=width):
                page = self.open_statistics(width)
                self.assert_rows_line_up(page, card_width)
                cut = page.get_by_test_id("stats-summary-label").evaluate_all(
                    # A range sees the sub-pixel overflow that still draws "...".
                    """els => els.filter(el => {
                      const range = document.createRange();
                      range.selectNodeContents(el);
                      return range.getBoundingClientRect().width
                        > el.getBoundingClientRect().width + 0.05;
                    }).map(el => el.textContent)"""
                )
                self.assertEqual(cut, [])

    def test_summary_cards_line_up_on_a_comfortable_grid(self):
        get_user_model().objects.filter(
            username=self.credentials["username"]
        ).update(mobile_grid_layout="comfortable")
        self.assert_rows_line_up(self.open_statistics(390), 168)

    def test_insight_sheet_sections_are_summary_cards_that_open(self):
        page = self.open_statistics(390)
        for card, label in (
            ("Avg. Daily", None),
            ("Avg. Rating", "scores"),
            ("Completion", "statuses"),
        ):
            with self.subTest(card=card):
                page.get_by_role(
                    "button", name=re.compile(rf"^{re.escape(card)}.*Show details$")
                ).click()
                sheet = page.get_by_role("dialog")
                if card == "Avg. Rating":
                    expect(sheet.get_by_test_id("stats-insight-rating")).to_be_visible()
                    expect(
                        sheet.get_by_role("heading", name="Rating Distribution")
                    ).to_be_visible()
                    expect(
                        sheet.get_by_role(
                            "button", name=re.compile(r"^Ratings by Interest:")
                        )
                    ).to_be_visible()
                    sheet.get_by_role("button", name="Close").click()
                    expect(page.get_by_role("dialog")).to_have_count(0)
                    continue
                expect(sheet.get_by_test_id("stats-insight-value")).to_be_visible()
                if card == "Avg. Daily":
                    expect(sheet.get_by_role("heading", name="Daily Mix")).to_be_visible()
                    self.assertLessEqual(
                        page.evaluate("document.documentElement.scrollWidth"), 390
                    )
                    sheet.get_by_role("button", name="Close").click()
                    expect(page.get_by_role("dialog")).to_have_count(0)
                    continue
                summary = sheet.get_by_role(
                    "button", name=re.compile(f"expand {label}$")
                ).first
                summary.click()
                expect(
                    sheet.get_by_role("button", name=re.compile(f"collapse {label}$"))
                ).to_have_attribute("aria-expanded", "true")
                self.assertLessEqual(
                    page.evaluate("document.documentElement.scrollWidth"), 390
                )
                sheet.get_by_role("button", name="Close").click()
                expect(page.get_by_role("dialog")).to_have_count(0)

    def test_cached_insights_follow_a_change_to_russian(self):
        # Warm the snapshot in English before the user switches languages.
        page = self.open_statistics(390)
        get_user_model().objects.filter(
            username=self.credentials["username"]
        ).update(ui_language="ru")
        page.reload()
        expect(page.get_by_test_id("stats-hero-comparison")).to_contain_text(
            "Новая активность"
        )
        page.get_by_role(
            "button", name=re.compile("оценка.*Показать подробности$")
        ).click()
        sheet = page.get_by_role("dialog", name="Средняя оценка")
        expect(sheet).to_contain_text("12 месяцев")
        expect(sheet.get_by_test_id("stats-rating-interests")).to_contain_text("Фильмы")
        expect(sheet).to_contain_text("4 произведения")
        sheet.get_by_role("button", name="Закрыть").click()
        expect(sheet).to_have_count(0)

        page.get_by_role(
            "button", name=re.compile(r"^Дней подряд.*Показать подробности$")
        ).click()
        overview = page.get_by_role("dialog", name="Серии активности")
        expect(overview.get_by_test_id("stats-insight-streak-longest")).to_contain_text(
            "1 день"
        )
        overview.get_by_test_id("stats-streak-type-movie").click()
        ranking = page.get_by_role("dialog", name="Серии · Фильм")
        ranking.get_by_role("button", name="Назад к разделу «Серии активности»").click()
        expect(overview.get_by_test_id("stats-streak-type-movie")).to_be_visible()
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)

    def test_streak_sheet_opens_overview_and_drills_down_in_the_same_sheet(self):
        page = self.open_statistics(390)
        page.get_by_role(
            "button", name=re.compile(r"^Streak.*Show details$")
        ).click()
        sheet = page.get_by_role("dialog")
        expect(sheet.get_by_test_id("stats-insight-value")).to_be_visible()
        expect(sheet.get_by_test_id("stats-insight-streak-longest")).to_contain_text(
            "Longest streak"
        )
        expect(sheet.get_by_test_id("stats-streak-headline")).to_be_visible()
        # At the root the header offers Close only; Back appears once a type is open.
        expect(sheet.get_by_role("button", name=re.compile(r"^Back to"))).to_have_count(0)
        type_row = sheet.get_by_test_id("stats-streak-type-movie")
        expect(type_row).to_be_visible()
        type_row.click()
        # The presenter's title follows the drill-down; the body repeats no heading.
        expect(sheet.get_by_role("heading", name="Movie Streaks")).to_have_count(1)
        expect(sheet.get_by_test_id("stats-streak-rankings")).to_be_visible()
        back = sheet.get_by_role("button", name="Back to Streaks")
        close = sheet.get_by_role("button", name="Close")
        expect(back).to_be_visible()
        expect(close).to_be_visible()
        # Back leads and Close trails, both above the content they navigate.
        back_box, close_box = back.bounding_box(), close.bounding_box()
        headline_box = sheet.get_by_test_id("stats-streak-headline").bounding_box()
        self.assertLess(back_box["x"], close_box["x"])
        self.assertLess(back_box["y"] + back_box["height"], headline_box["y"])
        self.assertLess(close_box["y"] + close_box["height"], headline_box["y"])
        # Rank by lives in the ranked section's heading, trailing the title.
        heading = sheet.get_by_test_id("stats-streak-ranking-heading")
        rank = heading.get_by_role("button", name="Rank by: Longest")
        rank.click()
        page.get_by_role("menuitem", name=re.compile(r"^(Current|At period end)")).first.click()
        expect(heading.get_by_role("button", name=re.compile(r"^Rank by: (Current|At period end)"))).to_be_visible()
        back.click()
        expect(sheet.get_by_test_id("stats-streak-headline")).to_be_visible()
        expect(sheet.get_by_role("heading", name="Streaks", exact=True)).to_have_count(1)
        self.assertLessEqual(
            page.evaluate("document.documentElement.scrollWidth"), 390
        )
        sheet.get_by_role("button", name="Close").click()
        expect(page.get_by_role("dialog")).to_have_count(0)

    def seed_music(self):
        user = get_user_model().objects.get(username=self.credentials["username"])
        artist = Artist.objects.create(name="Streak Artist")
        album = Album.objects.create(title="Streak Album", artist=artist)
        today = timezone.localdate()
        for index in range(2):
            item = Item.objects.create(
                media_id=f"track-{index}",
                source=Sources.MUSICBRAINZ.value,
                media_type=MediaTypes.MUSIC.value,
                title=f"Track {index}",
            )
            Music.objects.create(
                user=user,
                item=item,
                artist=artist,
                album=album,
                status=Status.COMPLETED.value,
                progress=1,
                end_date=timezone.make_aware(
                    datetime.datetime.combine(
                        today - datetime.timedelta(days=index + 1),
                        datetime.time(12),
                    )
                ),
            )
        cache.clear()

    def test_streak_drilldown_with_two_selectors_keeps_each_in_its_slot(self):
        self.seed_music()
        for width in (320, 390, 1280):
            with self.subTest(width=width):
                page = self.open_statistics(width, titles=6)
                page.get_by_role(
                    "button", name=re.compile(r"^Streak.*Show details$")
                ).click()
                sheet = page.get_by_role("dialog")
                sheet.get_by_test_id("stats-streak-type-music").click()
                expect(sheet.get_by_role("heading", name="Music Streaks")).to_be_visible()
                heading = sheet.get_by_test_id("stats-streak-ranking-heading")
                title = heading.get_by_role("heading", name="Ranked Streaks")
                rank = heading.get_by_role("button", name="Rank by: Longest")
                group = heading.get_by_role("button", name=re.compile(r"^Group by: "))
                secondary = heading.get_by_test_id("stats-streak-ranking-heading-secondary")
                expect(rank).to_be_visible()
                expect(group).to_be_visible()
                # The drill-down slides up on phones; boxes read mid-slide do not compare.
                heading.evaluate(
                    """node => new Promise(done => {
                        let last, still = 0;
                        const tick = () => {
                            const top = node.getBoundingClientRect().top;
                            still = top === last ? still + 1 : 0;
                            last = top;
                            still < 10 ? requestAnimationFrame(tick) : done();
                        };
                        tick();
                    })"""
                )
                title_box, rank_box = title.bounding_box(), rank.bounding_box()
                group_box = group.bounding_box()
                # Primary selector trails the title on the heading line (vertical centres align).
                self.assertGreater(rank_box["x"], title_box["x"])
                self.assertLess(
                    abs((rank_box["y"] + rank_box["height"] / 2) - (title_box["y"] + title_box["height"] / 2)),
                    title_box["height"],
                )
                # The grouping selector sits on its own line below, ending where the first ends.
                self.assertGreater(group_box["y"], rank_box["y"] + rank_box["height"] - 1)
                self.assertAlmostEqual(
                    group_box["x"] + group_box["width"],
                    rank_box["x"] + rank_box["width"],
                    delta=1,
                )
                self.assertTrue(secondary.is_visible())
                group.click()
                page.get_by_role("menuitem", name="Albums").click()
                expect(heading.get_by_role("button", name="Group by: Albums")).to_be_visible()
                expect(sheet.get_by_text("Streak Album").first).to_be_visible()
                self.assertLessEqual(
                    page.evaluate("document.documentElement.scrollWidth"), width
                )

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
                # Five cards and their gaps: 598px compact, 928px otherwise.
                self.assertEqual(
                    row.evaluate("el => el.scrollWidth > el.clientWidth"),
                    row_box["width"] < (598 if width <= 600 else 928),
                )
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
                # One short detail on the card; the full text stays on hover.
                expect(subtitles).not_to_contain_text(" · ")
                expect(subtitles).to_have_attribute("title", re.compile(" · "))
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
                # The standard card title: one line at rest, so the artwork
                # stays in view, with the full text on hover.
                page.mouse.move(0, 0)
                rows = cards.locator(".media-card-title-row")
                self.assertTrue(
                    rows.evaluate_all("""rows => rows.every(row => {
                    const box = row.getBoundingClientRect();
                    const card = row.closest('[data-testid="stats-highlight-card"]').getBoundingClientRect();
                    return box.height <= 24 && box.bottom <= card.bottom && box.top >= card.top;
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

    def pick(self, page, menu, option):
        page.get_by_test_id(f"stats-{menu}-trigger").click()
        page.get_by_role("menuitem", name=option).click()

    def test_activity_row_splits_wide_and_stacks_narrow(self):
        for width in (360, 820, 1280):
            with self.subTest(width=width):
                page = self.open_statistics(width)
                row = page.get_by_test_id("stats-activity")
                expect(row).to_be_visible()
                trends = page.get_by_test_id("stats-activity-trends").bounding_box()
                overview = page.get_by_test_id("stats-activity-overview").bounding_box()
                story = page.get_by_test_id("stats-media-story").bounding_box()
                self.assertGreaterEqual(trends["y"], story["y"] + story["height"] - 1)
                if width >= 1280:
                    self.assertAlmostEqual(trends["y"], overview["y"], delta=1)
                    self.assertAlmostEqual(
                        overview["width"] / trends["width"], 2, delta=0.02
                    )
                else:
                    self.assertGreater(
                        overview["y"], trends["y"] + trends["height"] - 1
                    )
                for view in ("Activity Rhythm", "Hours by Media Type"):
                    self.pick(page, "activity-view", view)
                    box = page.get_by_test_id("stats-activity-overview").bounding_box()
                    self.assertLessEqual(box["x"] + box["width"], width + 1)

    def test_activity_trends_stay_readable_and_are_remembered(self):
        # A play in every hour fills all 24 slots, and huge runtimes make long
        # figures for the headline.
        Item.objects.filter(media_id__startswith="movie-").update(
            runtime_minutes=60_000
        )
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
        page = self.open_statistics(360)
        trends = page.get_by_test_id("stats-activity-trends")
        with page.expect_response(re.compile("update-preferences|preferences")):
            self.pick(page, "activity-trend", "Most Active Time")
        expect(trends).to_contain_text("Your most active hour of the day with")
        bars = trends.get_by_test_id("stats-activity-bar-fill")
        expect(bars).to_have_count(24)
        boxes = [bar.bounding_box() for bar in bars.all()]
        gaps = [
            right["x"] - (left["x"] + left["width"])
            for left, right in pairwise(boxes)
        ]
        self.assertGreaterEqual(min(gaps), 1, boxes)
        cut = trends.get_by_test_id("stats-activity-bar-label").evaluate_all(
            "els => els.some(el => el.scrollWidth > el.clientWidth)"
        )
        self.assertFalse(cut)
        page.reload()
        expect(page.get_by_test_id("stats-activity-trend-trigger")).to_have_accessible_name(
            "Activity Trends: Most Active Time"
        )

    def test_video_game_charts_stay_inside_the_page(self):
        user = get_user_model().objects.get(username=self.credentials["username"])
        item = Item.objects.create(
            media_id="layout-game",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.GAME.value,
            title="Layout Game",
        )
        Game.objects.create(
            item=item,
            user=user,
            status=Status.IN_PROGRESS.value,
            progress=600,
            start_date=timezone.now() - datetime.timedelta(days=2),
            end_date=timezone.now() - datetime.timedelta(days=1),
        )
        cache.clear()
        for width in (320, 360, 1280):
            with self.subTest(width=width):
                page = self.open_statistics(width, titles=5)
                overview = page.locator(
                    '[data-statistics-sections-root][data-section="overview"]'
                )
                charts = overview.get_by_role("img")
                expect(charts.first).to_be_visible()
                box = overview.bounding_box()
                for chart in charts.all():
                    inner = chart.bounding_box()
                    self.assertGreaterEqual(inner["x"], box["x"] - 1)
                    self.assertLessEqual(
                        inner["x"] + inner["width"], box["x"] + box["width"] + 1
                    )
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
            self.assertEqual(len(buttons), 4)  # media, range, share, refresh
            positions = [button.bounding_box() for button in buttons]
            self.assertTrue(
                all(abs(box["y"] - positions[0]["y"]) <= 1 for box in positions)
            )
            if width >= 768:
                hero = page.get_by_test_id("stats-hero-count").bounding_box()
                self.assertLess(positions[0]["y"], hero["y"] + hero["height"])
            menu_names = ("media", "range", "export")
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
                document.documentElement.style.setProperty('--safe-right', '84px');
                window.dispatchEvent(new Event('resize'));
            }""",
        )
        expect(trigger).to_have_css("width", "44px")
        expect(trigger).to_have_css("right", "20px")
        # Safari tabs paint beyond their hit-testable viewport.
        page.evaluate(
            "document.documentElement.toggleAttribute('data-safari-rail', true)"
        )
        expect(trigger).to_have_css("width", "56px")
        expect(trigger).to_have_css("right", "84px")
        page.evaluate("document.documentElement.removeAttribute('data-safari-rail')")
        expect(trigger).to_have_css("width", "44px")
        trigger.click()
        sheet = page.get_by_role("dialog", name="Statistics Preferences")
        save = sheet.get_by_role("button", name="Save", exact=True)
        last_setting = sheet.get_by_role("button", name="Week Start Day:")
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

    def test_popups_stay_clear_of_a_side_rail(self):
        """Dialogs and menus keep out of the closed Duo's 84px rail."""
        page = self.open_statistics(466, height=678)
        width = page.evaluate("document.documentElement.clientWidth")

        def open_sheet():
            page.get_by_test_id("stats-preferences-trigger").click()
            sheet = page.get_by_role("dialog", name="Statistics Preferences")
            save = sheet.get_by_role("button", name="Save", exact=True)
            save.click(trial=True)
            return save

        def server_overlay():
            return page.evaluate(
                """() => {
                    const overlay = document.createElement('div');
                    overlay.className = 'fixed inset-0 flex justify-end p-4';
                    overlay.innerHTML = '<div style="width:10px"></div>';
                    document.body.append(overlay);
                    const right = overlay.firstChild.getBoundingClientRect().right;
                    const box = overlay.getBoundingClientRect();
                    overlay.remove();
                    return { right, cover: box.width };
                }""",
            )

        # An ordinary phone has no side inset, so nothing moves.
        before = open_sheet().bounding_box()
        page.keyboard.press("Escape")
        self.assertEqual(server_overlay(), {"right": width - 16, "cover": width})

        # A notch is not a status rail: a sideways iPhone's insets move nothing.
        page.evaluate(
            """() => {
                const style = document.documentElement.style;
                style.setProperty('--safe-left', '68px');
                style.setProperty('--safe-right', '68px');
            }""",
        )
        self.assertEqual(server_overlay(), {"right": width - 16, "cover": width})
        page.reload()

        for side in ("right", "left"):
            with self.subTest(side=side):
                page.evaluate(
                    """side => {
                        const style = document.documentElement.style;
                        style.removeProperty('--safe-left');
                        style.removeProperty('--safe-right');
                        style.setProperty(`--safe-${side}`, '84px');
                        window.dispatchEvent(new Event('resize'));
                    }""",
                    side,
                )
                box = open_sheet().bounding_box()
                # The dimmed background still reaches both screen edges.
                for x in (2, width - 2):
                    self.assertTrue(
                        page.evaluate(
                            """x => {
                                const hit = document.elementFromPoint(x, 300);
                                return getComputedStyle(hit).backgroundColor !== 'rgba(0, 0, 0, 0)'
                                    || [...hit.children].some(c =>
                                        getComputedStyle(c).backgroundColor !== 'rgba(0, 0, 0, 0)');
                            }""",
                            x,
                        ),
                    )
                self.assertLess(box["width"], before["width"] + 1)
                if side == "right":
                    self.assertLessEqual(box["x"] + box["width"], width - 84)
                else:
                    self.assertGreaterEqual(box["x"], 84)
                page.get_by_role("button", name="Week Start Day: Monday").click()
                option = page.get_by_role("radio", name="Sunday").bounding_box()
                self.assertGreaterEqual(option["x"], 84 if side == "left" else 0)
                self.assertLessEqual(
                    option["x"] + option["width"],
                    width - (84 if side == "right" else 0),
                )
                page.reload()
        self.assertEqual(server_overlay()["cover"], width)
