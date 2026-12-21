"""Send watched to Plex: choose a Plex user, preview, then send.

Every reply is JSON for the shared provider Sync tab (web and native); a
refusal is ``{"error": ...}`` so both show it where the person is.

The Home user token lives for one request; the preview is built straight
from the plan and nothing about it is stored. Only the send writes, in a
background task the page polls.
"""

from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST
from kombu.exceptions import OperationalError as BrokerOperationalError

from integrations import plex as plex_api
from integrations import plex_watched_push
from integrations.models import PlexAccount
from integrations.safe_fetch import UnsafeUrlError

# Long enough to cover a request that hits the web worker's timeout.
PREVIEW_LOCK_SECONDS = 300


_SESSION_ERRORS = (
    plex_watched_push.PlexPushError,
    plex_api.PlexAuthError,
    plex_api.PlexClientError,
    UnsafeUrlError,
)


def _account(user):
    account = PlexAccount.objects.filter(user=user).first()
    return account if account and account.plex_token else None


def _error(message):
    return JsonResponse({"error": str(message)})


def _with_session(request, action):
    """Open a Plex session for the posted user and reply with ``action``'s result.

    One preview or send runs at a time per user, so a double click cannot
    send twice.
    """
    account = _account(request.user)
    if account is None:
        return _error(gettext("Connect Plex first."))

    lock = plex_watched_push.lock_key(request.user.pk)
    if not cache.add(lock, 1, timeout=PREVIEW_LOCK_SECONDS):
        error = gettext("A check or send is already running. Wait for it to finish.")
        return _error(error)
    try:
        session = plex_watched_push.open_session(
            account,
            request.POST.get("user_uuid", ""),
            request.POST.get("machine_identifier", ""),
            request.POST.get("pin") or None,
        )
        payload = action(account, session)
    except _SESSION_ERRORS as error:
        return _error(gettext(plex_watched_push.describe_error(error)))
    finally:
        cache.delete(lock)
    return JsonResponse(payload)


@login_required
@require_GET
def plex_push_targets(request):
    """Return the Plex users and servers that can be chosen."""
    account = _account(request.user)
    if account is None:
        return _error(gettext("Connect Plex first."))
    try:
        users, servers = plex_watched_push.list_targets(account)
    except plex_api.PlexAuthError:
        error = gettext("Plex rejected the saved token. Reconnect Plex.")
        return _error(error)
    except plex_api.PlexClientError:
        error = gettext("Plex could not be reached. Try again.")
        return _error(error)
    return JsonResponse(
        {
            "users": [
                {
                    "value": target.uuid,
                    "label": target.title,
                    "owner": target.is_owner,
                    "pinRequired": target.protected and not target.is_owner,
                }
                for target in users
            ],
            "servers": [
                {"value": server.machine_identifier, "label": server.name}
                for server in servers
            ],
        },
    )


@login_required
@require_POST
def plex_push_preview(request):
    """Return what a push would change for the chosen Plex user. Writes nothing."""
    return _with_session(
        request,
        lambda account, session: _plan_payload(
            session,
            plex_watched_push.build_plan(request.user, account, session),
        ),
    )


def _plan_payload(session, plan):
    return {
        "target": {"uuid": session.target.uuid, "title": session.target.title},
        "server": {
            "id": session.server.machine_identifier,
            "name": session.server.name,
        },
        "writes": [
            {
                "id": f"{write.rating_key}:{write.item_id}",
                "title": write.plex_title,
                "library": write.library,
                "warning": gettext(write.warning) if write.warning else "",
                "floppyTitle": write.floppy_title,
            }
            for write in plan.writes
        ],
        "alreadyWatched": plan.already_watched,
        "ignored": plan.ignored,
        "notMatched": [
            {"title": title, "reason": gettext(reason)}
            for title, reason in plan.not_matched
        ],
        "failedLibraries": plan.failed_libraries,
    }


@login_required
@require_POST
def plex_push_send(request):
    """Queue marking the ticked preview rows watched in Plex for the chosen user."""
    selected = set()
    for value in request.POST.get("writes", "").split(","):
        rating_key, _, item_id = value.rpartition(":")
        if rating_key and item_id.isdigit():
            selected.add((rating_key, int(item_id)))
    if not selected:
        return _error(gettext("Tick at least one item."))
    account = _account(request.user)
    if account is None:
        return _error(gettext("Connect Plex first."))

    user_id = request.user.pk
    lock = plex_watched_push.lock_key(user_id)
    # The task runs only while this token is still the lock, so a send that
    # waited out the lock in the queue cannot run beside a newer one.
    lock_token = uuid4().hex
    if not cache.add(lock, lock_token, timeout=plex_watched_push.LOCK_SECONDS):
        error = gettext("A check or send is already running. Wait for it to finish.")
        return _error(error)
    from integrations.tasks._plex_push import send_plex_watched_push

    pin = request.POST.get("pin") or None
    try:
        # Opened here only to refuse a wrong PIN or server before queueing.
        session = plex_watched_push.open_session(
            account,
            request.POST.get("user_uuid", ""),
            request.POST.get("machine_identifier", ""),
            pin,
        )
    except _SESSION_ERRORS as error:
        cache.delete(lock)
        return _error(gettext(plex_watched_push.describe_error(error)))

    cache.set(
        plex_watched_push.status_key(user_id),
        {"done": False, "current": 0, "total": len(selected), "lock_token": lock_token},
        plex_watched_push.STATUS_SECONDS,
    )
    if pin:
        cache.set(plex_watched_push.pin_key(user_id), pin, plex_watched_push.LOCK_SECONDS)
    queued = False
    try:
        send_plex_watched_push.delay(
            user_id,
            session.target.uuid,
            session.server.machine_identifier,
            sorted(selected),
            lock_token,
        )
        queued = True
    except BrokerOperationalError:
        pass
    finally:
        # Any failure to queue, not only a broker outage, must free the lock.
        if not queued:
            cache.delete_many(
                [lock, plex_watched_push.pin_key(user_id), plex_watched_push.status_key(user_id)],
            )
    if not queued:
        error = gettext("The send could not be started. Try again.")
        return _error(error)
    return _render_status(request)


@login_required
@require_GET
def plex_push_status(request):
    """Return the progress or the result of the user's latest send."""
    return _render_status(request)


def _render_status(request):
    user_id = request.user.pk
    status = cache.get(plex_watched_push.status_key(user_id))
    if status is None:
        return JsonResponse({"idle": True})
    lock = cache.get(plex_watched_push.lock_key(user_id))
    if not status.get("done") and lock != status.get("lock_token"):
        # A running send keeps its lock and writes its result before releasing
        # it; without it this send was killed or never left the queue.
        error = gettext(
            "The send stopped without finishing. Check again to see what is left."
        )
        return _error(error)
    payload = {key: value for key, value in status.items() if key != "lock_token"}
    # The worker caches English messages. Translate when the viewer reads them.
    if payload.get("error"):
        payload["error"] = gettext(payload["error"])
    if payload.get("result") is not None:
        payload["result"] = _result_payload(payload["result"])
    return JsonResponse(payload)


def _result_payload(result):
    return {
        "sent": result.sent,
        "skipped": [
            {"title": title, "reason": gettext(reason)}
            for title, reason in result.skipped
        ],
        "stale": result.stale,
        "stopped": gettext(result.stopped) if result.stopped else result.stopped,
        "failedLibraries": result.failed_libraries,
    }
