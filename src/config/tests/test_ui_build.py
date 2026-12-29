"""The React bundles are built, not committed. Everything that needs them builds them."""

import os
import re
import tempfile
from pathlib import Path

from django.core.management import get_commands
from django.test import SimpleTestCase, override_settings

from app.checks import UI_LOADER, ui_bundles_built
from app.management.commands.collectstatic import ui_needs_build

ROOT = Path(__file__).resolve().parents[3]
OUTSIDE = re.compile(r"""(?:from|import)\s*\(?\s*['"]((?:\.\./)+[^'"]+)['"]""")


def _outside_imports():
    """Return the files outside frontend/ that its sources import."""
    found = set()
    for source in (ROOT / "frontend").rglob("*.js*"):
        for target in OUTSIDE.findall(source.read_text(encoding="utf-8")):
            path = (source.parent / target).resolve()
            if not path.is_relative_to(ROOT / "frontend"):
                found.add(str(path.relative_to(ROOT).with_suffix(".js")))
    return found


class UiBuildTests(SimpleTestCase):
    """Guard the places that build the bundles."""

    def test_image_build_copies_every_source_outside_frontend(self):
        """The image build runs on few pull requests, so a missed file shows late."""
        outside = _outside_imports()
        self.assertTrue(outside)
        dockerfile = (ROOT / "Dockerfile").read_text()
        ignore = (ROOT / ".dockerignore").read_text().splitlines()
        for path in outside:
            self.assertIn(f"COPY ./{path} ./{path}", dockerfile)
            self.assertIn(f"!/{path}", ignore)

    def test_image_collects_the_bundles_it_built(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        copy = dockerfile.index("COPY --from=ui /ui/src/static/ui ./static/ui")
        self.assertLess(dockerfile.index("COPY src ./"), copy)
        self.assertLess(copy, dockerfile.index("collectstatic --noinput"))

    def test_source_installer_builds_before_collecting(self):
        script = (ROOT / "scripts/install/source_common.sh").read_text()
        steps = script[script.index("install_source() {") :]
        self.assertLess(steps.index("_source_build_ui"), steps.index("_source_prepare_django"))

    def test_collectstatic_is_the_command_that_builds_the_bundles(self):
        self.assertEqual(get_commands()["collectstatic"], "app")

    def test_source_checkout_builds_when_bundles_are_missing_or_old(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(ui_needs_build(root), "the image has nothing to build")

            (root / "scripts").mkdir()
            (root / "scripts/build_ui.sh").write_text("")
            (root / "frontend").mkdir()
            source = root / "frontend/page.jsx"
            source.write_text("")
            self.assertTrue(ui_needs_build(root))

            loader = root / "src/static" / UI_LOADER
            loader.parent.mkdir(parents=True)
            loader.write_text("")
            os.utime(source, (1000, 1000))
            os.utime(loader, (2000, 2000))
            self.assertFalse(ui_needs_build(root))

            os.utime(source, (3000, 3000))
            self.assertTrue(ui_needs_build(root), "a git pull changed the source")

    def test_missing_bundles_are_reported_with_the_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            static = Path(tmp)
            with override_settings(STATICFILES_DIRS=[static], STATIC_ROOT=static / "root"):
                (warning,) = ui_bundles_built(None)
                self.assertIn("scripts/build_ui.sh", warning.hint)
                (static / UI_LOADER).parent.mkdir()
                (static / UI_LOADER).write_text("x")
                self.assertEqual(ui_bundles_built(None), [])
