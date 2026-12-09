"""Named screens for "is this a Duo?", for browser tests and manual checks.

The Duo rows were measured on the iPhone Duo simulator (iOS 27.1) in the
installed web app. See docs/architecture/device-poses.md.
"""

from typing import NamedTuple


class Screen(NamedTuple):
    """A page size with its safe-area insets, in points."""

    width: int
    height: int
    top: int = 0
    right: int = 0
    bottom: int = 0
    left: int = 0


DUO = {
    "closed upright": Screen(466, 657, right=84, bottom=34),
    "closed landscape, camera top left": Screen(678, 445, bottom=34, left=84),
    "closed landscape, camera bottom right": Screen(678, 445, right=84, bottom=34),
    "open landscape": Screen(951, 648, right=84, bottom=34),
    "open upright": Screen(669, 930, top=61, bottom=34),
}

NOT_DUO = {
    "small phone": Screen(375, 667),
    "notched iPhone": Screen(390, 844, top=47, bottom=34),
    "Dynamic Island iPhone": Screen(393, 852, top=59, bottom=34),
    "large Dynamic Island iPhone": Screen(440, 956, top=62, bottom=34),
    "notched iPhone sideways": Screen(844, 390, right=47, bottom=21, left=47),
    "Dynamic Island iPhone sideways": Screen(956, 440, right=62, bottom=21, left=62),
    "widest notch sideways": Screen(956, 440, right=68, bottom=21, left=68),
    "iPad mini upright": Screen(744, 1133, top=24, bottom=20),
    "iPad sideways": Screen(1180, 820, top=24, bottom=20),
}


def apply_screen(page, screen):
    """Size the page and report the screen's insets as the --safe-* properties."""
    page.set_viewport_size({"width": screen.width, "height": screen.height})
    page.evaluate(
        """insets => {
            for (const [side, size] of Object.entries(insets)) {
                document.documentElement.style.setProperty(`--safe-${side}`, `${size}px`);
            }
            window.dispatchEvent(new Event('resize'));
        }""",
        {side: getattr(screen, side) for side in ("top", "right", "bottom", "left")},
    )
