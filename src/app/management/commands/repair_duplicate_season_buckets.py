from collections import defaultdict

from django.core.management.base import BaseCommand

from app import cache_utils
from app.models import Item, MediaTypes, Season
from app.services.identity_watches import LEGACY_SEASON_BUCKETS
from app.services.item_merge import merge_item


class Command(BaseCommand):
    """Merge a TV season stored in both its legacy "tv" and its "season" bucket."""

    help = (
        "Find TV seasons that exist as two Items, one in the legacy 'tv' bucket "
        "and one in the 'season' bucket, and merge the newer into the older, "
        "moving its plays, trackers and references. Read-only unless --apply."
    )

    def add_arguments(self, parser):
        """Add command line arguments."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the changes (default is a read-only report)",
        )

    def handle(self, *_args, **options):
        """Execute the command."""
        apply = options["apply"]
        groups = defaultdict(list)
        items = Item.objects.filter(
            media_type=MediaTypes.SEASON.value,
            library_media_type__in=LEGACY_SEASON_BUCKETS,
            episode_order__isnull=True,
            season_number__isnull=False,
        ).order_by("pk")
        for item in items:
            groups[(item.source, item.media_id, item.season_number)].append(item)
        duplicates = [group for group in groups.values() if len(group) > 1]

        mode = "APPLYING" if apply else "DRY RUN (no changes written)"
        self.stdout.write(f"{mode} - {len(duplicates)} duplicated season(s)")
        for keeper, *losers in duplicates:
            for loser in losers:
                self._report(keeper, loser)
                if apply:
                    users = set(
                        Season.objects.filter(item__in=[keeper, loser]).values_list(
                            "user_id", flat=True
                        )
                    )
                    merge_item(loser, keeper)
                    for user_id in users:
                        cache_utils.clear_library_view_caches(
                            user_id,
                            media_types=(
                                MediaTypes.SEASON.value,
                                MediaTypes.EPISODE.value,
                            ),
                        )
        if duplicates and not apply:
            self.stdout.write(
                self.style.WARNING("Re-run with --apply to write these changes."),
            )

    def _report(self, keeper, loser):
        """Describe one merge and the trackers it folds together."""
        self.stdout.write(
            f"{keeper.title} S{keeper.season_number} "
            f"({keeper.source}/{keeper.media_id}): item {loser.pk} "
            f"[{loser.library_media_type}] -> item {keeper.pk} "
            f"[{keeper.library_media_type}]",
        )
        for season in Season.objects.filter(item=loser).order_by("pk"):
            target = (
                Season.objects.filter(item=keeper, related_tv_id=season.related_tv_id)
                .order_by("pk")
                .first()
            )
            self.stdout.write(
                f"  season {season.pk} (user {season.user_id}, "
                f"{season.episodes.count()} play(s)) -> "
                + (f"season {target.pk}" if target else "moved onto the kept item"),
            )
