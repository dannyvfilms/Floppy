"""Sync a connected YouTube account's watch history into video plays.

Plays follow the same rule as the plays API and the Takeout import: one per
video and day, keyed ``youtube:<id>:<day>``.

What the history can and cannot say:

* The provider supplies a day. Newly discovered plays are provisionally placed
  back to back, newest first, for display, then moved off movies and other
  sessions with known times (app.services.youtube_play_times). The window between successful syncs
  describes observation, and reporting can arrive late. Without a previous sync
  that day, today's plays display the time seen and older plays display noon.
* A resume position (percent of the video), not time spent watching, and only
  the video's current one. It is applied to the newest day only, and never over
  a position a scrobbler reported.

See docs/integrations/youtube-history.md.
"""

import datetime
import json
import logging
import time

from django.conf import settings
from django.db import transaction
from django.db.models import Max, OuterRef, Subquery
from django.utils import timezone

from app.helpers import has_real_image
from app.models import (
    Item,
    ItemTag,
    MediaTypes,
    Sources,
    Status,
    Tag,
    Video,
    VideoPlay,
    YouTubePositionObservation,
)
from app.models.video import COMPLETED_RATIO, DeletedYouTubePlay
from app.services import video_format as video_format_service
from app.services.youtube_duration import MAX_SESSION_GAP, reconcile_days
from app.services.youtube_play_times import UNKNOWN_LENGTH_SECONDS, place_days
from app.signals import batch_video_play_changes
from app.video_helpers import approved_thumbnail_url, set_channel_as_author
from integrations import (
    connection_health,
    import_progress,
    youtube_history_api,
    youtube_history_export,
)
from integrations.imports import helpers
from integrations.models import YouTubeAccount, YouTubeSeenPlay

logger = logging.getLogger(__name__)

# A routine sync reads until it reaches what the last one saw. These bound how
# far it goes, and how much older history one run brings in.
ROUTINE_PAGES = 5
BACKFILL_PAGES = 10
PAGE_PAUSE_SECONDS = 2
FIRST_RETRY = {
    youtube_history_api.YouTubeRateLimitError: datetime.timedelta(hours=1),
    youtube_history_api.YouTubeNetworkError: datetime.timedelta(minutes=15),
    youtube_history_api.YouTubeFormatError: datetime.timedelta(hours=1),
}
MAX_RETRY = datetime.timedelta(hours=24)
MAX_TITLE_LENGTH = 255
MAX_CHANNEL_LENGTH = 255
# A video this long whose format is not known yet is treated as a broadcast.
UNCLASSIFIED_BROADCAST_SECONDS = 3 * 60 * 60
# Shorts are kept, and tagged so lists and filters can leave them out.
SHORTS_TAG = "Shorts"


def encrypt_cookies(cookies):
    """Return the stored form of a session's cookies."""
    return helpers.encrypt(json.dumps(cookies, sort_keys=True))


def session_lock_key(user_id):
    """Use one lock for jobs that can renew the saved YouTube session."""
    return f"youtube-history:{user_id}"


def client_for(cookies):
    """Return a history client that reads days in the server's time zone."""
    return youtube_history_api.YouTubeHistoryClient(
        cookies,
        time_zone=settings.TIME_ZONE,
    )


def keep_renewed_cookies(account, stored_cookies, client):
    """Save cookies YouTube renewed, unless the user reconnected meanwhile."""
    cookies = client.cookies()
    if not youtube_history_api.is_signed_in_cookie_set(cookies):
        return
    stored = json.loads(helpers.decrypt_or_raise(stored_cookies))
    if cookies != stored:
        YouTubeAccount.objects.filter(
            pk=account.pk,
            cookies=stored_cookies,
        ).update(cookies=encrypt_cookies(cookies))


# Passed as the importer's identifier to also bring in all older history.
FULL = "full"


def importer(identifier, user, mode):
    """Run one sync for the user's connected account."""
    account = YouTubeAccount.objects.filter(user=user).first()
    if account is None:
        msg = "Connect a YouTube account first."
        raise helpers.MediaImportError(msg)
    return YouTubeHistorySync(account, user, full=identifier == FULL).run()


class YouTubeHistorySync:
    """One bounded pass: the recent history, then a slice of any backfill."""

    def __init__(self, account, user, *, full=False):
        """Keep the connection and the user the plays belong to."""
        self.full = full
        self.account = account
        self.user = user
        self.stored_cookies = account.cookies
        self.client = None
        self.today = timezone.localdate()
        self.observed_at = timezone.now()
        self.new_videos = 0
        self.changed_videos = set()
        self.new_plays = 0
        # Read before this run replaces it. Only the recent pages use it: older
        # history was not necessarily watched since then.
        self.previous_sync = account.last_sync_at
        self.recent = True
        self.next_end = {}
        self.unreadable = 0
        self.provider_order = 0
        self.window_play_ids = []
        self.observed_days = set()

    def run(self):
        """Sync and record the connection's health either way."""
        # Kept before anything can fail, so a later run still does the backfill.
        if self.full:
            self._save(backfill_active=True, backfill_until=None, backfill_cursor="")
        try:
            cookies = self._saved_cookies()
            self.client = client_for(cookies)
            self._sync_recent()
            self._clear_of_other_viewing()
            # Settle estimates now, so History does not show one number until
            # the next sweep and another after it.
            if self.observed_days:
                reconcile_days(self.user.id, self.observed_days)
            self._sync_backfill()
        except helpers.MediaImportError as error:
            self._record_failure(error)
            raise
        finally:
            self._keep_renewed_cookies()
        return self._summary()

    def _clear_of_other_viewing(self):
        """Move guessed times off movies and other sessions.

        Yesterday is included for a movie that arrived after its videos did.
        """
        days = {self.today, self.today - datetime.timedelta(days=1)}
        moves = place_days(self.user.id, days | self.observed_days)
        self.observed_days.update(play.history_day for play, _old, _new in moves)

    def _saved_cookies(self):
        """Decrypt the session; an unreadable one needs a reconnect."""
        try:
            return json.loads(helpers.decrypt_or_raise(self.account.cookies))
        except helpers.MediaImportError as error:
            raise youtube_history_api.YouTubeAuthError(str(error)) from error

    def _sync_recent(self):
        """Read from the top down to the last day already synced."""
        account = self.account
        page = self.client.history_page()
        self._forget_other_account()
        reach_back = (
            account.synced_through - datetime.timedelta(days=1)
            if account.synced_through
            else None
        )
        pages = 1
        oldest = self._store(page)
        while (
            reach_back
            and page.continuation
            and (oldest is None or oldest >= reach_back)
            and pages < ROUTINE_PAGES
        ):
            time.sleep(PAGE_PAUSE_SECONDS)
            page = self.client.history_page(page.continuation)
            oldest = self._store(page) or oldest
            pages += 1

        # A long outage can leave more than one run's worth unread. The rest is
        # handed to the backfill, which carries on from here.
        if (
            reach_back
            and page.continuation
            and oldest
            and oldest >= reach_back
            and pages >= ROUTINE_PAGES
        ):
            everything = account.backfill_active and account.backfill_until is None
            account.backfill_active = True
            account.backfill_until = None if everything else reach_back
            account.backfill_cursor = page.continuation
        elif account.backfill_active and not account.backfill_cursor:
            # A backfill that was just asked for starts below what was read.
            account.backfill_cursor = page.continuation
            account.backfill_active = bool(page.continuation)

        account.synced_through = self.today
        account.last_sync_at = timezone.now()
        account.retry_after = None
        if YouTubeAccount.objects.filter(pk=account.pk).exists():
            connection_health.record_success(
                account,
                extra_fields=[
                    "synced_through",
                    "last_sync_at",
                    "retry_after",
                    "account_key",
                    "backfill_active",
                    "backfill_until",
                    "backfill_cursor",
                ],
            )
            if self.previous_sync and self.window_play_ids:
                VideoPlay.objects.filter(pk__in=self.window_play_ids).update(
                    window_start=self.previous_sync, window_end=self.observed_at,
                )

    def _sync_backfill(self):
        """Bring in the next few pages of older history, keeping the place."""
        account = self.account
        self.recent = False
        if not account.backfill_active or not account.backfill_cursor:
            return
        for number in range(1, BACKFILL_PAGES + 1):
            import_progress.report(number, BACKFILL_PAGES, "Older YouTube history")
            time.sleep(PAGE_PAUSE_SECONDS)
            try:
                page = self.client.history_page(account.backfill_cursor)
            except youtube_history_api.YouTubeFormatError:
                # A saved place can expire. The next run starts again from the
                # top; days already imported are skipped over.
                self._save(backfill_cursor="")
                raise
            oldest = self._store(page)
            done = not page.continuation or (
                account.backfill_until
                and oldest
                and oldest < account.backfill_until
            )
            self._save(
                backfill_cursor="" if done else page.continuation,
                backfill_active=not done,
            )
            if done:
                return

    def _store(self, page):
        """Write a page's videos and return the oldest day on it."""
        self.unreadable += page.unreadable
        dated = []
        for entry in page.entries:
            day = youtube_history_api.parse_day_label(entry.day_label, self.today)
            if day is None:
                self.unreadable += 1
                continue
            dated.append((entry, day))
        if page.entries and not dated:
            msg = "Couldn't read the dates in YouTube's history."
            raise youtube_history_api.YouTubeFormatError(msg)
        if not dated:
            return None

        ids = {entry.video_id for entry, _day in dated}
        videos = {
            video.item.media_id: video
            for video in Video.objects.filter(
                user=self.user,
                item__source=Sources.YOUTUBE.value,
                item__media_type=MediaTypes.VIDEO.value,
                item__media_id__in=ids,
            )
            .select_related("item", "user")
            .prefetch_related("plays")
        }
        seen = set(
            YouTubeSeenPlay.objects.filter(
                account=self.account,
                key__in=[f"{entry.video_id}:{day}" for entry, day in dated],
            ).values_list("key", flat=True),
        )
        # One bounded page: the plays it creates announce History and
        # Statistics once for the page's days, not once per play (#2327).
        with batch_video_play_changes():
            for entry, day in dated:
                self.provider_order += 1
                key = f"{entry.video_id}:{day}"
                video = videos.get(entry.video_id)
                existing_play = _play_for_day(video, entry.video_id, day) if video else None
                needs_order = existing_play is not None and existing_play.history_day is None
                if key in seen and not needs_order and not self._may_have_moved(video, entry, day):
                    continue
                videos[entry.video_id] = self._store_view(entry, day, key in seen)
                if key not in seen:
                    YouTubeSeenPlay.objects.get_or_create(account=self.account, key=key)
                    seen.add(key)
        if self.recent:
            self._record_positions(dated)
        return min(day for _entry, day in dated)

    def _record_positions(self, dated):
        """Retain changed observations from the recent page without creating plays."""
        entries = {}
        for entry, day in dated:
            # Newest first. A repeated row counts only if it adds the position.
            key = f"youtube:{entry.video_id}:{day}"
            if key not in entries or entries[key].percent_watched is None:
                entries[key] = entry
        plays = list(VideoPlay.objects.filter(
            video__user=self.user, video__item__source=Sources.YOUTUBE.value,
            external_id__in=entries, from_history_sync=True,
        ).select_related("video__item__video_game_tag"))
        latest_ids = YouTubePositionObservation.objects.filter(
            play_id=OuterRef("play_id"),
        ).order_by("-observed_at").values("pk")[:1]
        latest = {}
        for play_id, percent, runtime, kind in YouTubePositionObservation.objects.filter(
            play_id__in=[p.pk for p in plays],
        ).filter(pk=Subquery(latest_ids)).values_list(
            "play_id", "percent", "runtime_seconds", "video_format",
        ):
            latest.setdefault(play_id, (percent, runtime, kind))
        newest = dict(VideoPlay.objects.filter(
            video_id__in=[p.video_id for p in plays],
        ).values("video_id").annotate(day=Max("history_day"))
          .values_list("video_id", "day"))
        samples = []
        for play in plays:
            if play.history_day != newest.get(play.video_id):
                continue
            entry = entries[play.external_id]
            kind = _format_now(play.video, entry)
            sample = (entry.percent_watched, entry.length_seconds or None, kind)
            if latest.get(play.pk) == sample:
                continue
            samples.append(YouTubePositionObservation(
                play=play, observed_at=self.observed_at, percent=sample[0],
                runtime_seconds=sample[1], video_format=sample[2],
            ))
            self.observed_days.add(play.history_day)
        YouTubePositionObservation.objects.bulk_create(samples, ignore_conflicts=True)

    def _may_have_moved(self, video, entry, day):
        """Whether an already imported day has a further resume position."""
        if video is None or not entry.percent_watched or not entry.length_seconds:
            return False
        position = _position(entry, video.length_seconds)
        play = _play_for_day(video, entry.video_id, day)
        return bool(
            play
            and not play.from_progress_report
            and position > play.progress
        )

    def _store_view(self, entry, day, already_seen):
        """Create or update one video's play for one day.

        @returns The video, or None when the user deleted it and it stays gone.
        """
        video_id = entry.video_id
        with transaction.atomic():
            external_id = f"youtube:{video_id}:{day}"
            if DeletedYouTubePlay.objects.filter(user=self.user, external_id=external_id).exists():
                return None
            video = (
                Video.objects.filter(
                    user=self.user,
                    item__source=Sources.YOUTUBE.value,
                    item__media_type=MediaTypes.VIDEO.value,
                    item__media_id=video_id,
                )
                .select_related("item", "user")
                .first()
            )
            if video is None and (
                already_seen
                or youtube_history_export.is_echo(self.user, video_id, day)
            ):
                return None
            created_video = video is None
            play = _play_for_day(video, video_id, day) if video else None
            when = None
            if play is None and not already_seen:
                when = self._viewed_at(
                    day,
                    _position(entry, video.length_seconds if video else 0)
                    or (video.length_seconds if video else 0)
                    or entry.length_seconds,
                )
            if created_video:
                video = self._create_video(entry, when)
            else:
                # Lock the video so a scrobble cannot add the same day meanwhile.
                Video.objects.select_for_update().filter(pk=video.pk).first()
                video.refresh_from_db(
                    fields=["progress", "status", "end_date", "length_seconds"],
                )
            _fill_item(video.item, entry)
            if entry.is_short:
                # Renderer/route evidence classifies the shared item. The
                # per-user Shorts tag below stays a tag, never the record.
                video_format_service.record(
                    video.item, video_format_service.SHORT,
                    video_format_service.SOURCE_SHORTS_RENDERER,
                )
            elif entry.is_live:
                video_format_service.record(
                    video.item, video_format_service.LIVE,
                    video_format_service.SOURCE_HISTORY_BADGE,
                )
            if entry.is_short and not already_seen:
                self._tag_short(video, video_id)

            play = _play_for_day(video, video_id, day)
            # A day this account has already delivered, now gone, was deleted.
            if play is None and already_seen:
                return video
            # What Floppy sent is listed under the day it was sent.
            if play is None and youtube_history_export.is_echo(self.user, video_id, day):
                return video

            newest = not any(
                timezone.localtime(other.end_date).date() > day
                for other in video.plays.all()
            )
            position = _position(entry, video.length_seconds) if newest else 0
            if play is not None and play.from_progress_report:
                # A scrobbler watched this one happen; its figures stand.
                position = 0

            changed = self._fill_video(video, entry)
            before = play.progress if play is not None else 0
            if play is None:
                # Normally dated above; not if the play vanished meanwhile.
                when = when or self._viewed_at(day, 0)
                play = VideoPlay.objects.create(
                    video=video,
                    external_id=external_id,
                    history_order=self.provider_order,
                    history_day=day,
                    history_observed_at=self.observed_at,
                    progress=position,
                    end_date=when,
                    from_history_sync=True,
                )
                if self.recent and not already_seen:
                    self.window_play_ids.append(play.pk)
                self.new_plays += 1
                if not video.end_date or when > video.end_date:
                    video.end_date = when
                    changed.add("end_date")
            elif position > play.progress or not play.from_history_sync or play.history_day is None:
                if position > play.progress:
                    play.estimated_seconds = None
                    play.duration_evidence = []
                    play.progress = position
                    self.changed_videos.add(video.pk)
                play.from_history_sync = True
                if play.history_day is None:
                    play.history_day = day
                    play.history_order = self.provider_order
                    play.history_observed_at = self.observed_at
                play.save(update_fields=[
                    "progress", "from_history_sync", "history_day",
                    "history_order", "history_observed_at", "estimated_seconds", "duration_evidence",
                ])

            if position > video.progress:
                video.progress = position
                changed.add("progress")
            if video.status != Status.COMPLETED.value and self._finished(
                video, play, entry, position, before,
            ):
                video.status = Status.COMPLETED.value
                changed.add("status")
            if changed:
                video.save(update_fields=sorted(changed))
        if created_video:
            self.new_videos += 1
        elif changed:
            self.changed_videos.add(video.pk)
        return video

    def _finished(self, video, play, entry, position, before):
        """Whether a reported position shows the video was watched to the end.

        A livestream's bar sits at the broadcast's edge, live or replayed, so
        for one of those the position must also have been reachable by playing
        since the last sync.
        """
        length = video.length_seconds
        if not position or not length or position < COMPLETED_RATIO * length:
            return False
        kind = _format_now(video, entry)
        if kind == video_format_service.LIVE or play.position_observations.filter(
            video_format=video_format_service.LIVE,
        ).exists():
            return False
        # The class arrives minutes after the video. Until then, a runtime this
        # long is more often a broadcast than an upload.
        broadcast = (kind == video_format_service.ARCHIVE and length > MAX_SESSION_GAP) or (
            kind == video_format_service.UNKNOWN and length >= UNCLASSIFIED_BROADCAST_SECONDS
        )
        if not broadcast:
            return True
        if not self.recent or not self.previous_sync:
            return False
        elapsed = (self.observed_at - self.previous_sync).total_seconds()
        return position - before <= 2 * elapsed

    def _create_video(self, entry, viewed_at):
        item, _ = Item.objects.get_or_create(
            media_id=entry.video_id,
            source=Sources.YOUTUBE.value,
            media_type=MediaTypes.VIDEO.value,
            library_media_type=MediaTypes.VIDEO.value,
            defaults={"title": entry.title[:MAX_TITLE_LENGTH]},
        )
        video, _ = Video.objects.get_or_create(
            item=item,
            user=self.user,
            defaults={
                # The history does not say a video was finished, so it is not
                # marked finished until a position says so.
                "status": Status.IN_PROGRESS.value,
                "channel": entry.channel[:MAX_CHANNEL_LENGTH],
                "watch_url": _watch_url(entry.video_id, short=entry.is_short),
                "length_seconds": entry.length_seconds,
                "entry_source": "youtube",
                # Recency sorts read this; a backfilled watch is not recent.
                "progressed_at": viewed_at,
            },
        )
        return video

    def _fill_video(self, video, entry):
        """Fill missing metadata and retain explicit Shorts routes."""
        changed = set()
        if entry.channel and not video.channel:
            video.channel = entry.channel[:MAX_CHANNEL_LENGTH]
            changed.add("channel")
        if not video.watch_url or (entry.is_short and "/shorts/" not in video.watch_url):
            video.watch_url = _watch_url(entry.video_id, short=entry.is_short)
            changed.add("watch_url")
        if entry.length_seconds and not video.length_seconds:
            video.length_seconds = entry.length_seconds
            changed.add("length_seconds")
        return changed

    def _viewed_at(self, day, seconds):
        """Estimate when a newly seen watch ended.

        @param day - The history heading it is under.
        @param seconds - How long it likely played, to place the one before it.
        """
        start = timezone.make_aware(datetime.datetime.combine(day, datetime.time()))
        end = start + datetime.timedelta(days=1, seconds=-1)
        latest = min(end, self.observed_at)
        previous = self.previous_sync
        # New since the last sync: it happened between then and now. Today
        # qualifies after any earlier sync; a past day only if that sync was
        # during it (a watch just before midnight).
        if (
            self.recent
            and previous
            and (day == self.today or start <= previous <= end)
        ):
            when = max(self.next_end.get(day, latest), previous, start)
            self.next_end[day] = when - datetime.timedelta(
                seconds=seconds or UNKNOWN_LENGTH_SECONDS,
            )
            return when
        if day == self.today:
            return self.observed_at
        return start + datetime.timedelta(hours=12)

    def _tag_short(self, video, video_id):
        """Tag a Short the first time the history delivers it.

        A tag the user removed is not put back on a later rewatch.
        """
        if YouTubeSeenPlay.objects.filter(
            account=self.account,
            key__startswith=f"{video_id}:",
        ).exists():
            return
        tag = Tag.objects.filter(user=self.user, name__iexact=SHORTS_TAG).first()
        if tag is None:
            tag = Tag.objects.create(user=self.user, name=SHORTS_TAG)
        ItemTag.objects.get_or_create(tag=tag, item=video.item)

    def _forget_other_account(self):
        """Start over when the saved session now belongs to someone else."""
        key = self.client.account_key
        if not key or key == self.account.account_key:
            return
        if self.account.account_key:
            YouTubeSeenPlay.objects.filter(account=self.account).delete()
            self.account.synced_through = None
            self.previous_sync = None
            self.account.backfill_active = False
            self.account.backfill_cursor = ""
            youtube_history_export.stop(
                self.account, "a different account connected", new_account=True,
            )
        self.account.account_key = key

    def _save(self, **values):
        for name, value in values.items():
            setattr(self.account, name, value)
        YouTubeAccount.objects.filter(pk=self.account.pk).update(**values)

    def _keep_renewed_cookies(self):
        if self.client is not None:
            keep_renewed_cookies(self.account, self.stored_cookies, self.client)

    def _record_failure(self, error):
        """Note what went wrong and how long to leave YouTube alone."""
        if not YouTubeAccount.objects.filter(
            pk=self.account.pk,
            cookies=self.stored_cookies,
        ).exists():
            return
        auth = isinstance(error, helpers.ConnectionAuthError)
        connection_health.record_failure(self.account, error, auth=auth)
        first = FIRST_RETRY.get(type(error))
        if first:
            doublings = min(max(self.account.failure_count - 1, 0), 10)
            self._save(
                retry_after=timezone.now() + min(first * 2**doublings, MAX_RETRY),
            )

    def _summary(self):
        updated = len(self.changed_videos)
        counts = {MediaTypes.VIDEO.value: self.new_videos}
        if self.new_videos:
            counts["created"] = self.new_videos
        if updated:
            counts["updated"] = updated
        logger.info(
            "YouTube history sync for user %s: %s new videos, %s new plays, "
            "%s updated, %s entries unreadable, backfill=%s",
            self.user.id,
            self.new_videos,
            self.new_plays,
            updated,
            self.unreadable,
            self.account.backfill_active,
        )
        warnings = ""
        if self.unreadable:
            warnings = f"{self.unreadable} history entries couldn't be read."
        return counts, warnings


def _format_now(video, entry):
    """Classify a video from what this response shows, then what is stored."""
    if entry.is_short:
        return video_format_service.SHORT
    if entry.is_live:
        return video_format_service.LIVE
    tag = getattr(video.item, "video_game_tag", None)
    return video_format_service.effective_format(
        video.item, watch_url=video.watch_url, tag_format=tag.content_format if tag else "",
    )


def _watch_url(video_id, *, short=False):
    if short:
        return f"https://www.youtube.com/shorts/{video_id}"
    return f"https://www.youtube.com/watch?v={video_id}"


def _position(entry, known_length):
    """Return the resume position in seconds, or 0 when it is unknown."""
    length = known_length or entry.length_seconds
    if not entry.percent_watched or not length:
        return 0
    return length * entry.percent_watched // 100


def _play_for_day(video, video_id, day):
    """Find this day's play, whichever source recorded it."""
    external_id = f"youtube:{video_id}:{day}"
    plays = list(video.plays.all())
    return next(
        (play for play in plays if play.external_id == external_id),
        None,
    ) or next(
        (play for play in plays if timezone.localtime(play.end_date).date() == day),
        None,
    )


def _fill_item(item, entry):
    """Give the shared item a poster and channel when it has none."""
    thumbnail = approved_thumbnail_url(
        f"https://i.ytimg.com/vi/{entry.video_id}/hqdefault.jpg",
        entry.video_id,
    )
    if thumbnail and not has_real_image(item.image):
        item.image = thumbnail
        item.save(update_fields=["image"])
    set_channel_as_author(item, entry.channel[:MAX_CHANNEL_LENGTH])
