"""Report or move tracking from TMDB to an existing, verified TVDB show."""

from django.core.management.base import BaseCommand

from app.models import Item, MediaTypes, Sources
from app.providers import tvdb
from app.services.tv_switch_decision import migrate_tv_item_to_tvdb


class Command(BaseCommand):
    """Merge duplicate TMDB/TVDB Items for the same TV show."""

    help = (
        "Move tracking to an existing TVDB listing when the two shows can be "
        "matched safely. Both provider listings are retained."
    )

    def add_arguments(self, parser):
        """Add command line arguments."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the changes (default is a read-only report)",
        )
        parser.add_argument(
            "--username",
            type=str,
            default=None,
            help="Select shows tracked by this user. The move covers every owner of a selected show.",
        )

    def handle(self, *_args, **options):
        """Execute the command."""
        self.apply = options["apply"]

        if not tvdb.enabled():
            self.stdout.write("TVDB not configured; nothing to do.")
            return

        queryset = Item.objects.filter(
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
        ).exclude(library_media_type=MediaTypes.ANIME.value)
        if options["username"]:
            queryset = queryset.filter(
                tv__user__username=options["username"],
            ).distinct()

        items = list(queryset.order_by("media_id"))
        mode = "APPLYING" if self.apply else "DRY RUN (no changes written)"
        self.stdout.write(f"{mode} - checking {len(items)} TMDB TV item(s)\n")

        counts = {"merged": 0, "would_merge": 0, "skipped": 0, "errored": 0}
        for item in items:
            self._process_item(item, counts)

        self.stdout.write(
            "\nMerged: {merged}  Would merge: {would_merge}  "
            "Skipped: {skipped}  Errored: {errored}".format(**counts),
        )
        if not self.apply and counts["would_merge"]:
            self.stdout.write(
                self.style.WARNING("\nRe-run with --apply to write these changes."),
            )

    def _process_item(self, item, counts):
        """Check one TMDB show for a verified TVDB duplicate and act on it."""
        label = f"{item.title} (TMDB {item.media_id})"
        try:
            result = migrate_tv_item_to_tvdb(
                item, dry_run=not self.apply, existing_only=True
            )
        except Exception as exc:
            self.stdout.write(self.style.ERROR(f"Error merging {label}: {exc}"))
            counts["errored"] += 1
            return

        if result.target_media_id:
            label += f" -> TVDB {result.target_media_id}"
        if result.migrated:
            self.stdout.write(f"Merged: {label}")
            counts["merged"] += 1
        elif not self.apply and not result.reason:
            self.stdout.write(f"Would merge: {label}")
            counts["would_merge"] += 1
        else:
            self.stdout.write(f"Skipped {label}: {result.reason}")
            counts["skipped"] += 1
