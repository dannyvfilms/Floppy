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
