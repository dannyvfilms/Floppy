"""System checks for files a checkout has to build first."""

from pathlib import Path

from django.conf import settings
from django.core.checks import Tags, register
from django.core.checks import Warning as CheckWarning

UI_LOADER = "ui/settings-islands.js"


@register(Tags.staticfiles)
def ui_bundles_built(app_configs, **kwargs):
    """Say how to build the React bundles, which Git does not hold.

    A warning, not an error: a page without them falls back to what the server
    renders, and commands such as migrate must keep working.
    """
    folders = [*settings.STATICFILES_DIRS, settings.STATIC_ROOT]
    if any((Path(folder) / UI_LOADER).is_file() for folder in folders):
        return []
    return [
        CheckWarning(
            "The web interface bundles have not been built.",
            hint="Run scripts/build_ui.sh from the repository, then collectstatic if you use it.",
            id="floppy.W001",
        )
    ]
