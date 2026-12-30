from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, tag
from playwright.sync_api import sync_playwright

from app.tests.duo_presets import DUO, NOT_DUO, apply_screen


@tag("slow", "playwright")
class DuoPresetBrowserTests(SimpleTestCase):
    """The --rail-* properties answer "is this a Duo?" for every named screen."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()
        cls.page = cls.browser.new_page()
        cls.page.set_content("<!doctype html><html><body></body></html>")
        css = Path(settings.BASE_DIR) / "static" / "css" / "main.css"
        cls.page.add_style_tag(content=css.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def rail(self, screen):
        apply_screen(self.page, screen)
        return self.page.evaluate(
            """() => {
                const style = getComputedStyle(document.documentElement);
                return ['top', 'right', 'left'].map(
                    side => parseFloat(style.getPropertyValue(`--rail-${side}`)));
            }""",
        )

    def test_every_duo_pose_has_its_rail(self):
        for name, screen in DUO.items():
            with self.subTest(name):
                self.assertEqual(
                    self.rail(screen), [screen.top, screen.right, screen.left]
                )

    def test_no_other_device_has_a_rail(self):
        for name, screen in NOT_DUO.items():
            with self.subTest(name):
                self.assertEqual(self.rail(screen), [0, 0, 0])


HEADER_FIXTURE = """<!doctype html><html><head>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
</head><body>
<div class="app-shell flex min-h-screen bg-[var(--color-page-bg)] text-[var(--color-text)]">
  <div class="flex-1 flex flex-col min-h-screen min-w-0">
    <div class="app-topbar sticky top-0 z-50 pt-[var(--header-safe-top)] bg-[var(--color-sidebar)] border-b border-[var(--color-border)] shadow-md">
      <div class="app-topbar__inner container mx-auto max-lg:max-w-none pl-[max(1rem,var(--safe-left))] pr-[max(1rem,var(--safe-right))]">
        <div class="flex items-center justify-between lg:justify-center gap-2 h-16 min-w-0">
          <button type="button">Menu</button>
          <div class="relative grow min-w-0 max-w-2xl max-lg:max-w-none">
            <input id="global-search" type="search" aria-label="Search" class="w-full py-2 pl-10 pr-4 text-sm">
          </div>
        </div>
      </div>
    </div>
    <main><p>Page body</p></main>
    <div class="fixed inset-0" data-testid="modal-fixture"></div>
  </div>
</div>
</body></html>"""

# The pose pose.web.js reports for each named Duo screen (its thresholds are
# the window size alone: under 600 on a side is closed, at least 600 open).
POSE_FOR_SCREEN = {
    "closed upright": "closed-vertical",
    "open landscape": "open-horizontal",
    "open upright": "open-vertical",
}


@tag("slow", "playwright")
class DuoHeaderGeometryBrowserTests(SimpleTestCase):
    """The mounted header settles by the current pose alone (#2354).

    Chromium re-evaluates media queries and env() on every resize. On the
    Duo PWA WebKit instead commits an inset layout viewport after rotating
    (669x869 portrait, env() insets 0 — see the inset case below); the
    header must then sit at the top of the available viewport, and at the
    normal full-viewport position whenever the full viewport is available.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()
        cls.page = cls.browser.new_page()
        # Motion off before the styles land: adding them starts a transition on
        # the input's size, and a slow runner would read it mid-flight.
        cls.page.emulate_media(reduced_motion="reduce")
        cls.page.set_content(HEADER_FIXTURE)
        css = Path(settings.BASE_DIR) / "static" / "css" / "main.css"
        cls.page.add_style_tag(content=css.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def settle(self, screen, pose=None):
        apply_screen(self.page, screen)
        if pose is not None:
            self.page.evaluate(
                """pose => {
                    const root = document.documentElement;
                    root.dataset.pose = pose;
                    root.dataset.poseFold = pose.split('-')[0];
                    root.dataset.poseOrientation = pose.split('-')[1];
                }""",
                pose,
            )
        self.page.evaluate(
            "() => new Promise(r => requestAnimationFrame("
            "  () => requestAnimationFrame(() => setTimeout(r, 50))))"
        )
        return self.page.evaluate(
            """() => {
                const root = document.documentElement;
                const style = getComputedStyle(root);
                const topbar = document.querySelector('.app-topbar');
                const inner = document.querySelector('.app-topbar__inner');
                const input = document.getElementById('global-search');
                const modal = document.querySelector('[data-testid="modal-fixture"]');
                const num = value => parseFloat(value) || 0;
                // --header-safe-top is unregistered, so its computed value
                // can stay an unresolved calc(); read it through padding.
                const probe = document.createElement('div');
                probe.style.paddingTop = 'var(--header-safe-top)';
                document.body.appendChild(probe);
                const headerSafeTop = num(getComputedStyle(probe).paddingTop);
                probe.remove();
                return {
                    headerSafeTop,
                    railTop: num(style.getPropertyValue('--rail-top')),
                    topbarPadTop: num(getComputedStyle(topbar).paddingTop),
                    inputY: input.getBoundingClientRect().y,
                    innerPadRight: num(getComputedStyle(inner).paddingRight),
                    modalBorderTop: num(getComputedStyle(modal).borderTopWidth),
                };
            }""",
        )

    def test_header_round_trip_depends_only_on_the_current_pose(self):
        # The exact #2354 sequence, in one page session, then back again.
        sequence = [
            "closed upright",
            "open landscape",
            "open upright",
            "open landscape",
            "open upright",
            "closed upright",
        ]
        settled = {}
        for name in sequence:
            with self.subTest(name=name):
                geometry = self.settle(DUO[name], POSE_FOR_SCREEN[name])
                if name in settled:
                    # Every settled value repeats exactly except the input's
                    # fractional offset, which layout rounding moves by a
                    # pixel between visits at different viewport sizes.
                    self.assertAlmostEqual(
                        geometry.pop("inputY"), settled[name]["inputY"], delta=2
                    )
                    self.assertEqual(geometry, {
                        key: value
                        for key, value in settled[name].items()
                        if key != "inputY"
                    })
                settled.setdefault(name, geometry)

        self.assertEqual(settled["open upright"]["headerSafeTop"], 0)
        self.assertEqual(settled["open upright"]["topbarPadTop"], 0)
        self.assertEqual(settled["open upright"]["railTop"], 61)
        self.assertEqual(settled["open upright"]["modalBorderTop"], 61)
        self.assertEqual(settled["open upright"]["innerPadRight"], 128)
        # The search shares the status row: the 64px bar's input sits 5px
        # above centre, level with the clock, not below the row. (Absolute
        # offsets vary with the test font, so these are bands, not pixels.)
        self.assertLess(settled["open upright"]["inputY"], 12)
        self.assertEqual(settled["open landscape"]["headerSafeTop"], 0)
        self.assertGreater(settled["open landscape"]["inputY"], 12)
        self.assertGreater(settled["closed upright"]["inputY"], 12)

    def test_inset_viewport_after_rotation_keeps_header_at_drawable_top(self):
        # #2354 graceful degradation: after rotating in the installed PWA,
        # WebKit commits an inset layout viewport (669x869 portrait,
        # env() insets all 0; 951x587 landscape, right inset 84). The full
        # display is no longer drawable, so the header correctly sits at
        # the top of the *available* viewport: no safe-area padding, no
        # rail, no corner reserve needed (the clock row is outside the
        # drawable area), and popups start at the drawable top.
        from app.tests.duo_presets import Screen

        inset_portrait = Screen(669, 869)
        geometry = self.settle(inset_portrait, "open-vertical")
        self.assertEqual(geometry["headerSafeTop"], 0)
        self.assertEqual(geometry["railTop"], 0)
        self.assertEqual(geometry["topbarPadTop"], 0)
        self.assertEqual(geometry["modalBorderTop"], 0)
        self.assertEqual(geometry["innerPadRight"], 16)
        self.assertGreater(geometry["inputY"], 8)
        self.assertLess(geometry["inputY"], 20)

        inset_landscape = Screen(951, 587, right=84, bottom=34)
        geometry = self.settle(inset_landscape, "open-horizontal")
        self.assertEqual(geometry["headerSafeTop"], 0)
        self.assertEqual(geometry["topbarPadTop"], 0)
        self.assertEqual(geometry["innerPadRight"], 84)
        self.assertGreater(geometry["inputY"], 8)
        self.assertLess(geometry["inputY"], 20)

    def test_wide_window_leaves_a_tablet_status_bar_alone(self):
        # Same wide window, a tablet's 24px top inset: no rail, no sharing,
        # the header keeps its safe-area padding.
        from app.tests.duo_presets import Screen

        tablet = Screen(900, 1200, top=24, bottom=20)
        geometry = self.settle(tablet, "open-vertical")
        self.assertEqual(geometry["headerSafeTop"], 24)
        self.assertEqual(geometry["railTop"], 0)
        self.assertEqual(geometry["modalBorderTop"], 0)
        self.assertEqual(geometry["innerPadRight"], 16)
        self.assertAlmostEqual(geometry["inputY"], 24 + 15, delta=4)
