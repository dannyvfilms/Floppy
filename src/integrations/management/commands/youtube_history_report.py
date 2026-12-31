"""Print what sending to YouTube watch history has done, for a bug report."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from integrations.models import TubeHausAccount, YouTubeAccount


class Command(BaseCommand):
    """Report the settings and recent deliveries. Read only, no requests."""

    help = "Explain YouTube watch history sending. Shows video ids, no secrets."

    def add_arguments(self, parser):
        """Name the Floppy user."""
        parser.add_argument("--username", required=True)
        parser.add_argument("--limit", type=int, default=50)

    def handle(self, *_args, **options):
        """Print plain lines that can be pasted into a chat."""
        user = get_user_model().objects.filter(username=options["username"]).first()
        if user is None:
            msg = "No such user."
            raise CommandError(msg)
        account = YouTubeAccount.objects.filter(user=user).first()
        tubehaus = TubeHausAccount.objects.filter(user=user).first()
        if account is None:
            self.stdout.write("YouTube: not connected")
            return
        self.stdout.write(
            f"YouTube: sending={account.send_history} since={account.send_since} "
            f"reconnect_needed={account.connection_broken} "
            f"paused_until={account.retry_after} last_error={account.last_error_message!r}",
        )
        if tubehaus is None:
            self.stdout.write("TubeHaus: not connected")
        else:
            evidence = "positions only" if tubehaus.sittings is None else "sittings"
            self.stdout.write(
                f"TubeHaus: last_sync={tubehaus.last_sync_at} evidence={evidence} "
                f"reconnect_needed={tubehaus.connection_broken}",
            )
        for status, total in account.exports.values_list("status").annotate(n=Count("pk")):
            self.stdout.write(f"count {status}={total}")
        for row in account.exports.order_by("-updated_at")[: options["limit"]]:
            self.stdout.write(
                f"{row.updated_at:%Y-%m-%d %H:%M} {row.video_id} day={row.day} "
                f"{row.status} watched={row.watched_seconds}s "
                f"position={row.position_seconds}s attempts={row.attempts} "
                f"sent={row.sent_at:%H:%M} {row.detail}" if row.sent_at else
                f"{row.updated_at:%Y-%m-%d %H:%M} {row.video_id} day={row.day} "
                f"{row.status} watched={row.watched_seconds}s "
                f"position={row.position_seconds}s attempts={row.attempts} {row.detail}",
            )
