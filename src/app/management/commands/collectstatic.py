"""``collectstatic`` that first builds the React bundles in a source checkout.

The bundles are not in Git. Source installers, including third-party ones such as
the Proxmox community script, run ``collectstatic`` but may not know about
``scripts/build_ui.sh``. Without the bundles the pages render without their React
styles and scripts, so this command builds them when they are missing or older
than their source. The Docker image has no ``scripts/`` or ``frontend/`` folder
and builds them in its own stage, so nothing happens there.
"""

import subprocess
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.management.commands import collectstatic

from app.checks import UI_LOADER

_UI_INPUTS = (
    "frontend",
    "scripts/build_ui.mjs",
    "package-lock.json",
    "expo/app/data/musicTransportCore.js",
)


def ui_needs_build(root):
    """Return whether this checkout can build the bundles and needs to."""
    if not (root / "scripts/build_ui.sh").is_file() or not (root / "frontend").is_dir():
        return False
    loader = root / "src/static" / UI_LOADER
    if not loader.is_file():
        return True
    built = loader.stat().st_mtime
    for name in _UI_INPUTS:
        source = root / name
        files = source.rglob("*") if source.is_dir() else [source]
        if any(path.is_file() and path.stat().st_mtime > built for path in files):
            return True
    return False


class Command(collectstatic.Command):
    """Build missing or outdated UI bundles, then collect as Django does."""

    def handle(self, **options):
        """Build first so the new files are part of this collection."""
        root = Path(settings.BASE_DIR).parent
        if not options["dry_run"] and ui_needs_build(root):
            self._build_ui(root)
        return super().handle(**options)

    def _build_ui(self, root):
        self.stdout.write("Building the web interface (scripts/build_ui.sh)...")
        self.stdout.flush()
        try:
            subprocess.run(  # noqa: S603
                ["bash", str(root / "scripts/build_ui.sh")],  # noqa: S607
                check=True,
            )
        except (OSError, subprocess.CalledProcessError) as error:
            # Keep collecting: an upgrade must still be able to start the server.
            self.stderr.write(
                self.style.ERROR(
                    f"The web interface was not built ({error}). Pages will look "
                    "unstyled. Run scripts/build_ui.sh, then collectstatic again.",
                ),
            )
