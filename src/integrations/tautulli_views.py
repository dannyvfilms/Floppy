"""Connect Tautulli, choose the Plex user, run imports and receive its webhook.

The webhook carries nothing into the library: it only asks for a catch-up sync,
because the finished history row has the exact times. See
docs/integrations/tautulli.md.
"""

import json
import logging
import secrets
from http import HTTPStatus
from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from integrations import tasks
from integrations.imports import helpers, media_types
from integrations.models import TautulliAccount
from integrations.tautulli_api import (
    TautulliAuthError,
    TautulliClient,
    TautulliError,
)
from integrations.view_helpers import (
    _integration_redirect,
    _queue_task_or_message,
    _run_with_lock_retry,
)

logger = logging.getLogger(__name__)

MAX_WEBHOOK_BYTES = 64 * 1024
# Tautulli writes the history row when a session ends, a moment after the
# notification. Several events in a burst share one delayed sync; the debounce
# is shorter than the delay so every event is followed by a sync.
WEBHOOK_SYNC_DELAY = 60
WEBHOOK_DEBOUNCE = 45


def _connection_page():
    return reverse("provider_detail", args=["tautulli"]) + "?tab=connection"


def _redirect(request, **kwargs):
    kwargs.setdefault(
        "next_url",
        request.POST.get("next") or _connection_page(),
    )
    return _integration_redirect(request, **kwargs)


def _account(request):
    return TautulliAccount.objects.filter(user=request.user).first()


@require_POST
def tautulli_connect(request):
    """Test the server and API key, then remember them."""
    base_url = request.POST.get("base_url", "").strip().rstrip("/")
    api_key = request.POST.get("api_key", "").strip()
    parts = urlsplit(base_url)
    if parts.scheme not in {"http", "https"} or not parts.netloc or not api_key:
        messages.error(request, gettext("A Tautulli URL (http or https) and API key are required."))
        return _redirect(request)

    client = TautulliClient(base_url, api_key)
    try:
        server_id, server_name = client.server_info()
        version = client.version()
        users = client.users()
    except TautulliAuthError as error:
        messages.error(request, str(error))
        return _redirect(request)
    except TautulliError as error:
        messages.error(
            request,
            gettext("%(value_1)s If Floppy runs in Docker, localhost is the Floppy container: use the Tautulli service name or your server's network address.") % {"value_1": error},
        )
        return _redirect(request)

    def _connect():
        account = _account(request)
        if account and account.server_id != server_id:
            # Another Plex server: its user ids and session ids mean nothing here.
            account.delete()
            account = None
        if account is None:
            account = TautulliAccount(
                user=request.user,
                server_id=server_id,
                webhook_token=secrets.token_urlsafe(32),
            )
        account.base_url = base_url
        account.api_key = helpers.encrypt(api_key)
        account.server_name = server_name[:255]
        account.version = version[:50]
        account.users = users
        if account.tautulli_user_id not in {user["id"] for user in users}:
            account.tautulli_user_id = ""
            account.tautulli_username = ""
            account.history_synced_at = None
        account.connection_broken = False
        account.last_error_message = ""
        account.save()
        return account

    account = _run_with_lock_retry("connect Tautulli", _connect)
    if account.tautulli_user_id:
        tasks.ensure_tautulli_schedule(request.user)
        messages.success(request, gettext("Connected Tautulli."))
    else:
        messages.success(
            request,
            gettext("Connected Tautulli. Now choose which Tautulli user is you."),
        )
    return _redirect(request, connected_slug="tautulli")


@require_POST
def tautulli_user(request):
    """Map this Floppy account to one Plex user and import their history."""
    account = _account(request)
    user_id = request.POST.get("tautulli_user_id", "")
    chosen = next(
        (row for row in (account.users if account else []) if row["id"] == user_id),
        None,
    )
    if chosen is None:
        messages.error(request, gettext("Choose a Tautulli user from the list."))
        return _redirect(request)
    if account.tautulli_user_id == user_id:
        messages.info(request, gettext("That user is already selected."))
        return _redirect(request)

    account.tautulli_user_id = user_id
    account.tautulli_username = chosen["name"][:255]
    account.history_synced_at = None
    _run_with_lock_retry(
        "choose Tautulli user",
        lambda: account.save(
            update_fields=[
                "tautulli_user_id",
                "tautulli_username",
                "history_synced_at",
                "updated_at",
            ],
        ),
    )
    tasks.ensure_tautulli_schedule(request.user)
    if (
        _queue_task_or_message(request, tasks.import_tautulli, user_id=request.user.id)
        is not False
    ):
        messages.success(
            request,
            gettext("Importing the Tautulli history of %(value_1)s.") % {"value_1": account.tautulli_username},
        )
    return _redirect(request)


@require_POST
def import_tautulli(request):
    """Sync new history now, or rescan all of it."""
    account = _account(request)
    if not account or not account.tautulli_user_id:
        messages.error(request, gettext("Connect Tautulli and choose a user first."))
        return _redirect(request)
    media_types.remember(request.user, "tautulli", request.POST.getlist("media_types"))
    full = request.POST.get("full") == "on"
    if (
        _queue_task_or_message(
            request,
            tasks.import_tautulli,
            user_id=request.user.id,
            full=full,
        )
        is not False
    ):
        messages.info(request, gettext("Tautulli import queued."))
    return _redirect(
        request,
        next_url=request.POST.get("next")
        or reverse("provider_detail", args=["tautulli"]) + "?tab=import",
    )


@require_POST
def tautulli_webhook_reset(request):
    """Replace the webhook address, revoking the old one."""
    account = _account(request)
    if account:
        account.webhook_token = secrets.token_urlsafe(32)
        account.webhook_received_at = None
        account.save(
            update_fields=["webhook_token", "webhook_received_at", "updated_at"],
        )
        messages.success(
            request,
            gettext("New webhook URL created. Update it in Tautulli; the old one no longer works."),
        )
    return _redirect(request)


@require_POST
def tautulli_disconnect(request):
    """Forget the server. Imported history stays."""

    def _disconnect():
        tasks.remove_tautulli_schedule(request.user)
        TautulliAccount.objects.filter(user=request.user).delete()

    _run_with_lock_retry("disconnect Tautulli", _disconnect)
    messages.info(request, gettext("Disconnected Tautulli."))
    return _redirect(request)


def _sent_value(payload, key):
    """Return a template value, treating an unfilled ``{placeholder}`` as absent."""
    value = str(payload.get(key) or "").strip()
    return "" if value.startswith("{") else value


@login_not_required
@csrf_exempt
@require_POST
def tautulli_webhook(request, token):
    """Queue a catch-up sync when Tautulli reports playback for this user."""
    account = TautulliAccount.objects.filter(
        webhook_token=token,
        user__is_active=True,
    ).first()
    if account is None:
        logger.warning("Could not process Tautulli webhook: Invalid token")
        return HttpResponse(status=HTTPStatus.UNAUTHORIZED)
    if len(request.body) > MAX_WEBHOOK_BYTES:
        return HttpResponse(status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return HttpResponse("Invalid JSON", status=HTTPStatus.BAD_REQUEST)
    if not isinstance(payload, dict):
        return HttpResponse("Invalid payload", status=HTTPStatus.BAD_REQUEST)

    TautulliAccount.objects.filter(pk=account.pk).update(
        webhook_received_at=timezone.now(),
    )
    server_id = _sent_value(payload, "server_id")
    user_id = _sent_value(payload, "user_id")
    if (server_id and server_id != account.server_id) or (
        user_id and user_id != account.tautulli_user_id
    ):
        logger.debug("Ignoring Tautulli webhook for another server or user")
        return HttpResponse(status=HTTPStatus.OK)
    if not account.tautulli_user_id:
        return HttpResponse(status=HTTPStatus.OK)

    debounce = f"tautulli-webhook:{account.pk}"
    if cache.add(debounce, 1, WEBHOOK_DEBOUNCE):
        try:
            tasks.import_tautulli_recurring.apply_async(
                kwargs={"user_id": account.user_id},
                countdown=WEBHOOK_SYNC_DELAY,
            )
        except Exception:
            logger.exception("Could not queue Tautulli sync")
            cache.delete(debounce)
            return HttpResponse(status=HTTPStatus.SERVICE_UNAVAILABLE)
    return HttpResponse(status=HTTPStatus.OK)
