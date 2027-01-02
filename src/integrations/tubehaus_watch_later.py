"""Reconcile YouTube's Watch Later with a connected TubeHaus library."""

import json
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from integrations import connection_health, youtube_history_api
from integrations.imports import helpers, tubehaus, youtube_history
from integrations.models import TubeHausAccount, TubeHausWatchLaterSync, YouTubeAccount
from integrations.tubehaus_api import WATCH_LATER_LIMIT

logger = logging.getLogger(__name__)


@transaction.atomic
def configure(user, *, enabled):
    """Bind an opt-in to the verified YouTube identity and the current destination."""
    destination = TubeHausAccount.objects.select_for_update().filter(user=user).first()
    if destination is None:
        msg = "Connect TubeHaus first."
        raise helpers.MediaImportError(msg)
    if not enabled:
        TubeHausWatchLaterSync.objects.filter(destination=destination).update(
            enabled=False, last_error_message="", retry_after=None, failure_count=0,
        )
        return
    source = YouTubeAccount.objects.select_for_update().filter(user=user).first()
    if not destination.is_connected or source is None or not source.is_connected:
        msg = "Connect YouTube and TubeHaus first."
        raise helpers.MediaImportError(msg)
    if not source.account_key:
        msg = "Sync YouTube history to verify its account first."
        raise helpers.MediaImportError(msg)
    states = TubeHausWatchLaterSync.objects.filter(destination=destination)
    states.exclude(source=source, account_key=source.account_key).delete()
    TubeHausWatchLaterSync.objects.update_or_create(
        destination=destination, source=source, account_key=source.account_key,
        defaults={"enabled": True, "last_error_message": "", "retry_after": None, "failure_count": 0},
    )


def sync(user_id):
    """Run under the shared YouTube session lock, using the current credentials."""
    state = (
        TubeHausWatchLaterSync.objects.filter(
            enabled=True, destination__user_id=user_id, destination__user__is_active=True,
            source__user_id=user_id,
        )
        .select_related("source", "destination")
        .first()
    )
    if state is None:
        return "Watch Later sync is off."
    source, destination = state.source, state.destination
    now = timezone.now()
    if not source.is_connected or not destination.is_connected:
        return "Reconnect YouTube and TubeHaus to sync Watch Later."
    if any(deadline and deadline > now for deadline in (state.retry_after, source.retry_after)):
        return "Waiting before retrying Watch Later sync."

    current = TubeHausWatchLaterSync.objects.filter(
        pk=state.pk, enabled=True, source__cookies=source.cookies, source__connection_broken=False,
        destination__base_url=destination.base_url, destination__username=destination.username,
        destination__password=destination.password, destination__connection_broken=False,
        destination__user__is_active=True,
    )
    youtube_client = None
    reading_youtube = True
    try:
        youtube_client = youtube_history.client_for(json.loads(helpers.decrypt_or_raise(source.cookies)))
        videos = youtube_client.watch_later(state.account_key)
        reading_youtube = False
        return _reconcile(state, current, videos)
    except youtube_history_api.YouTubeAccountChangedError as error:
        youtube_client = None
        current.update(enabled=False, last_error_message=str(error))
        return str(error)
    except helpers.MediaImportError as error:
        base = youtube_history.FIRST_RETRY.get(type(error), timedelta(minutes=15))
        retry = min(base * 2 ** min(state.failure_count, 10), youtube_history.MAX_RETRY)
        current.update(
            last_error_message=str(error)[:connection_health.MAX_ERROR_LENGTH],
            failure_count=state.failure_count + 1, retry_after=now + retry,
        )
        if reading_youtube:
            saved_source = YouTubeAccount.objects.filter(pk=source.pk, cookies=source.cookies)
            if isinstance(error, youtube_history_api.YouTubeRateLimitError):
                shared_retry = now + youtube_history.FIRST_RETRY[type(error)]
                saved_source.filter(retry_after__isnull=True).update(retry_after=shared_retry)
                saved_source.filter(retry_after__lt=shared_retry).update(retry_after=shared_retry)
            elif isinstance(error, helpers.ConnectionAuthError):
                with transaction.atomic():
                    latest = saved_source.select_for_update().first()
                    if latest is not None:
                        connection_health.record_failure(latest, error, auth=True)
        logger.warning("TubeHaus Watch Later sync failed for user %s: %s", user_id, error)
        return str(error)
    finally:
        if youtube_client is not None:
            youtube_history.keep_renewed_cookies(source, source.cookies, youtube_client)


def _reconcile(state, current, videos):
    client = tubehaus.client_for(state.destination)
    existing = client.watch_later()
    present = set(existing)
    managed = set(state.managed)
    # A missing managed video was removed in TubeHaus. A matching independent
    # save also belongs to TubeHaus. Forget either decision once it leaves YouTube.
    ignored = (set(state.ignored) | (present - managed) | (managed - present)) & videos.keys()
    managed &= present
    if not current.update(managed=sorted(managed), ignored=sorted(ignored)):
        return "Watch Later sync settings changed."

    removed = added = 0
    for video_id in sorted(managed - videos.keys()):
        if not current.exists():
            return "Watch Later sync settings changed."
        client.set_watch_later({"id": video_id}, on=False)
        managed.remove(video_id)
        current.update(managed=sorted(managed))
        removed += 1

    missing = [video_id for video_id in videos if video_id not in present and video_id not in ignored]
    available = max(0, WATCH_LATER_LIMIT - len(existing) + removed)
    # TubeHaus prepends additions. Reverse this batch so it arrives in YouTube's
    # order without moving existing entries by position during concurrent edits.
    for video_id in reversed(missing[:available]):
        if not current.exists():
            return "Watch Later sync settings changed."
        client.set_watch_later(videos[video_id], on=True)
        managed.add(video_id)
        current.update(managed=sorted(managed))
        added += 1

    remaining = len(missing) - added
    current.update(
        last_sync_at=timezone.now(), retry_after=None, failure_count=0,
        last_error_message="TubeHaus Watch Later is full." if remaining else "",
    )
    return f"Watch Later: added {added}, removed {removed}."
