"""Preview or repair estimated YouTube times that overlap other viewing."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from app.services.youtube_duration import reconcile_days
from app.services.youtube_play_times import movable_plays, place_days


class Command(BaseCommand):
    """Dry run by default; --apply writes."""

    help = "Move estimated YouTube play times off movies and other sessions."

    def add_arguments(self, parser):
        """Take a user, an optional first day and the write switch."""
        parser.add_argument("username")
        parser.add_argument("--since", help="First day to check, as YYYY-MM-DD.")
        parser.add_argument("--apply", action="store_true", help="Save the new times.")

    def handle(self, *_args, **options):
        """List each move, and save them only with --apply."""
        user = get_user_model().objects.filter(username=options["username"]).first()
        if user is None:
            msg = f"No user named {options['username']}."
            raise CommandError(msg)
        plays = movable_plays(user.id)
        if options["since"]:
            plays = plays.filter(history_day__gte=options["since"])
        days = sorted(set(plays.values_list("history_day", flat=True)))
        moves = place_days(user.id, days, apply=options["apply"])
        for play, old, new in moves:
            self.stdout.write(
                f"{timezone.localtime(old):%Y-%m-%d %H:%M} -> "
                f"{timezone.localtime(new):%H:%M}  {play.video.item.title}",
            )
        if options["apply"]:
            reconcile_days(user.id, {play.history_day for play, _old, _new in moves})
            self.stdout.write(f"Moved {len(moves)} plays.")
        else:
            self.stdout.write(f"{len(moves)} plays would move. Add --apply to save.")
