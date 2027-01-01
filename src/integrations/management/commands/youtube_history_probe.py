"""Find out whether a connected session can write to YouTube watch history.

Phase 1 of issue #2768: an experiment run by hand, not a sync. Nothing else in
Floppy calls it. It prints no cookies, links or other history entries.
"""

import json
import re
import time

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from integrations.imports import helpers, youtube_history
from integrations.models import YouTubeAccount

VIDEO = re.compile(r"(?:^|[?&]v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})(?:$|[?&#/])")
CHECK_EVERY_SECONDS = 15


class Command(BaseCommand):
    """Report one video as watched and look for it in the account's history."""

    help = (
        "Test writing one video to a connected account's YouTube watch history. "
        "Changes nothing without --send."
    )

    def add_arguments(self, parser):
        """Name the Floppy user, the video and what was really watched."""
        parser.add_argument("--username", required=True)
        parser.add_argument("--video", required=True, help="Video id or URL")
        parser.add_argument(
            "--watched-seconds",
            type=int,
            help="Seconds you really watched. Leave out to report no watch time.",
        )
        parser.add_argument("--send", action="store_true")
        parser.add_argument("--wait", type=int, default=90)

    def handle(self, *_args, **options):
        """Check the video is absent, report it, then read the history back."""
        match = VIDEO.search(options["video"])
        if not match:
            msg = "That is not a YouTube video id or URL."
            raise CommandError(msg)
        user = get_user_model().objects.filter(username=options["username"]).first()
        account = YouTubeAccount.objects.filter(user=user).first() if user else None
        if account is None or not account.is_connected:
            msg = "That user has no working YouTube connection."
            raise CommandError(msg)
        try:
            stored = account.cookies
            client = youtube_history.client_for(
                json.loads(helpers.decrypt_or_raise(stored)),
            )
            try:
                self._probe(client, account, match.group(1), options)
            finally:
                youtube_history.keep_renewed_cookies(account, stored, client)
        except helpers.MediaImportError as error:
            raise CommandError(str(error)) from error

    def _probe(self, client, account, video_id, options):
        watched = options["watched_seconds"]
        before = self._listed(client, video_id)
        if account.account_key and client.account_key != account.account_key:
            msg = "The session now belongs to another account. Reconnect it first."
            raise CommandError(msg)
        if before:
            msg = "That video is already in recent history, so it proves nothing."
            raise CommandError(msg)

        tracking = client.watch_tracking(video_id)
        if tracking.video_id != video_id:
            msg = "YouTube answered for a different video. Nothing was sent."
            raise CommandError(msg)
        length = tracking.length_seconds
        self.stdout.write(f"Video {video_id}: {length} s long, not in recent history.")
        if watched is not None and not 0 < watched <= length:
            msg = f"--watched-seconds must be between 1 and {length}."
            raise CommandError(msg)
        report = "history entry only" if watched is None else f"{watched} s watched"
        if not options["send"]:
            self.stdout.write(f"Dry run ({report}). Nothing sent; add --send.")
            return

        for name, status in client.report_watch(tracking, watched):
            self.stdout.write(f"Sent {name} report ({report}): HTTP {status}.")
        waited = 0
        while waited < options["wait"]:
            time.sleep(CHECK_EVERY_SECONDS)
            waited += CHECK_EVERY_SECONDS
            entry = self._listed(client, video_id)
            if entry:
                bar = entry.percent_watched
                self.stdout.write(
                    f"RECORDED: listed under {entry.day_label!r} after about "
                    f"{waited} s; progress bar "
                    f"{'not shown' if bar is None else f'{bar}%'}."
                    f" Listed as a Short: {'yes' if entry.is_short else 'no'}.",
                )
                return
        self.stdout.write(
            f"NOT RECORDED after {waited} s. Check youtube.com/feed/history later.",
        )

    def _listed(self, client, video_id):
        entries = client.history_page().entries
        return next((entry for entry in entries if entry.video_id == video_id), None)
