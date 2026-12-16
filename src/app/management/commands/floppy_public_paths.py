"""Print the request paths a gateway must allow for shared lists to render.

Use it when you put Cloudflare Zero Trust, Authelia or another access gate in
front of Floppy and only want shared lists to be public:

    docker exec floppy python manage.py floppy_public_paths

Nothing is changed. The list comes from ``app.public_surface``.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from app.public_surface import PUBLIC_LIST_PATHS


class Command(BaseCommand):
    """List the paths to exempt from an access gateway."""

    help = "Print the request paths an access gateway must allow for shared lists."

    def add_arguments(self, parser):
        """Add the output format option."""
        parser.add_argument(
            "--json",
            action="store_true",
            help="Print the paths as a JSON list of {path, purpose}.",
        )

    def handle(self, *args, **options):
        """Write the paths to stdout."""
        if options["json"]:
            rows = [
                {"path": path, "purpose": purpose}
                for path, purpose in PUBLIC_LIST_PATHS
            ]
            self.stdout.write(json.dumps(rows, indent=2))
            return
        width = max(len(path) for path, _purpose in PUBLIC_LIST_PATHS)
        for path, purpose in PUBLIC_LIST_PATHS:
            self.stdout.write(f"{path.ljust(width)}  {purpose}")
