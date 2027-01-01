"""Connect a YouTube account for history sync, and run it.

See docs/integrations/youtube-history.md.
"""

import logging

from django.contrib import messages
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_POST

from integrations import tasks, youtube_history_api, youtube_history_export
from integrations.imports import helpers, youtube_history
from integrations.models import TubeHausWatchLaterSync, YouTubeAccount
from integrations.view_helpers import (
    _integration_redirect,
    _queue_task_or_message,
    _run_with_lock_retry,
)

logger = logging.getLogger(__name__)


def _redirect(request, tab="connection", **kwargs):
    kwargs.setdefault(
        "next_url",
        request.POST.get("next")
        or reverse("provider_detail", args=["youtube"]) + f"?tab={tab}",
    )
    return _integration_redirect(request, **kwargs)


@require_POST
@sensitive_post_parameters("cookie")
@sensitive_variables("cookies")
def youtube_connect(request):
    """Check the pasted cookie against YouTube, then keep it encrypted."""
    try:
        cookies = youtube_history_api.parse_cookie_header(request.POST.get("cookie"))
        client = youtube_history.client_for(cookies)
        client.history_page()
    except helpers.MediaImportError as error:
        # The messages are fixed text; none carries what was pasted.
        logger.warning(
            "YouTube connect refused for user %s: %s",
            request.user.pk,
            error,
        )
        messages.error(request, str(error))
        return _redirect(request)
    renewed = client.cookies()
    if youtube_history_api.is_signed_in_cookie_set(renewed):
        cookies = renewed

    def _connect():
        TubeHausWatchLaterSync.objects.filter(source__user=request.user).exclude(
            account_key=client.account_key,
        ).delete()
        YouTubeAccount.objects.update_or_create(
            user=request.user,
            # The sync's own bookkeeping stays, so reconnecting resumes it.
            defaults={
                "cookies": youtube_history.encrypt_cookies(cookies),
                "connection_broken": False,
                "last_error_message": "",
                "failure_count": 0,
                "retry_after": None,
            },
        )
        tasks.ensure_youtube_history_schedule(request.user)

    _run_with_lock_retry("connect YouTube", _connect)
    if (
        _queue_task_or_message(
            request,
            tasks.import_youtube_history,
            user_id=request.user.id,
        )
        is not False
    ):
        messages.success(request, "Connected YouTube. Syncing recent history.")
    return _redirect(request, connected_slug="youtube")


@require_POST
def import_youtube_history(request):
    """Sync now, or also bring in all older history."""
    if not YouTubeAccount.objects.filter(user=request.user).exists():
        messages.error(request, "Connect a YouTube account first.")
        return _redirect(request)
    full = request.POST.get("full") == "on"
    if (
        _queue_task_or_message(
            request,
            tasks.import_youtube_history,
            user_id=request.user.id,
            full=full,
        )
        is not False
    ):
        messages.info(
            request,
            "Importing older history in batches."
            if full
            else "YouTube sync queued.",
        )
    return _redirect(request, tab="import")


@require_POST
def youtube_send_history(request):
    """Turn sending TubeHaus viewing to YouTube on or off."""
    account = YouTubeAccount.objects.filter(user=request.user).first()
    if account is None:
        messages.error(request, "Connect a YouTube account first.")
        return _redirect(request)
    enabled = "tubehaus" in request.POST.getlist("platforms")
    youtube_history_export.set_enabled(account, enabled)
    messages.success(
        request,
        "Sending new TubeHaus watches." if enabled else "Sending is off.",
    )
    return _redirect(request, tab="sync")


@require_POST
def youtube_disconnect(request):
    """Delete the saved session and stop syncing. Imported plays stay."""

    def _disconnect():
        tasks.remove_youtube_history_schedule(request.user)
        YouTubeAccount.objects.filter(user=request.user).delete()

    _run_with_lock_retry("disconnect YouTube", _disconnect)
    messages.info(
        request,
        "Disconnected YouTube. To end the session itself, sign it out in your "
        "Google account's device list.",
    )
    return _redirect(request)
