"""Connect a personal TMDb account and approve rating-only outbound sync."""

import secrets
from http import HTTPStatus
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from integrations import pending_auth, rating_views
from integrations.imports.helpers import encrypt
from integrations.models import (
    SyncClientKind,
    TMDbAccount,
)
from integrations.state.adapters.base import AdapterError
from integrations.state.identity import (
    get_or_create_binding,
)
from integrations.tmdb_api import TMDbClient


def rating_sync_status(user):
    """Return TMDb's connection and delivery results for the settings card."""
    return rating_views.status(user, "tmdb")


@login_required
@require_POST
def tmdb_connect(request):
    """Start TMDb's approved-token flow from the authenticated user's session."""
    try:
        data = TMDbClient(request.user).request("GET", "authentication/token/new")
        token = data.get("request_token")
        raw_expiry = data.get("expires_at")
        try:
            expires = (
                parse_datetime(raw_expiry.replace(" UTC", "+00:00"))
                if isinstance(raw_expiry, str)
                else None
            )
        except ValueError:
            expires = None
        if not isinstance(token, str) or not token or expires is None:
            messages.error(request, gettext("TMDb returned an invalid authorization token."))
            return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=connection")
        if timezone.is_naive(expires):
            expires = timezone.make_aware(
                expires, timezone=timezone.get_fixed_timezone(0)
            )
        if expires <= timezone.now():
            messages.error(
                request, gettext("TMDb returned an expired authorization token. Try again.")
            )
            return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=connection")
        pending_auth.put("tmdb_auth", request.user.pk, {
            "request_token": token,
            "expires_at": expires.timestamp(),
            "user_id": request.user.pk,
            "return_to": request.POST.get("next"),
        })
    except AdapterError as error:
        messages.error(request, str(error))
        return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=connection")
    callback = request.build_absolute_uri(reverse("tmdb_callback"))
    return redirect(
        f"https://www.themoviedb.org/authenticate/{token}?{urlencode({'redirect_to': callback})}"
    )


def _back(expected):
    """Finish the callback: the native app when it started the flow, else the card."""
    target = (expected or {}).get("return_to")
    if pending_auth.is_native_return(target):
        return HttpResponse(status=HTTPStatus.FOUND, headers={"Location": target})
    return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=connection")


@login_required
@require_GET
def tmdb_callback(request):
    """Exchange only the token issued for this authenticated browser session."""
    expected = pending_auth.take("tmdb_auth", request.user.pk)
    token = request.GET.get("request_token", "")
    if (
        not expected
        or expected.get("user_id") != request.user.pk
        or expected.get("expires_at", 0) <= timezone.now().timestamp()
        or not secrets.compare_digest(
            token.encode(),
            expected.get("request_token", "").encode(),
        )
        or request.GET.get("approved") != "true"
    ):
        messages.error(
            request,
            gettext("TMDb authorization was denied, expired or did not match this session."),
        )
        return _back(expected)
    client = TMDbClient(request.user)
    try:
        result = client.request(
            "POST", "authentication/session/new", json={"request_token": token}
        )
        session_id = result.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            messages.error(request, gettext("TMDb returned an invalid session."))
            return _back(expected)
        client.session_id = session_id
        account = client.request("GET", "account")
        if not isinstance(account.get("id"), int) or account["id"] <= 0:
            messages.error(request, gettext("TMDb could not verify the account identity."))
            return _back(expected)
    except AdapterError as error:
        messages.error(request, str(error))
        return _back(expected)
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        rating_views.stop_bindings(request.user, "tmdb")
        TMDbAccount.objects.update_or_create(
            user=request.user,
            defaults={
                "account_id": str(account["id"]),
                "username": account.get("username", ""),
                "session_id": encrypt(session_id),
                "connection_broken": False,
                "last_error_message": "",
                "failure_count": 0,
                "last_failed_at": None,
            },
        )
        binding, _ = get_or_create_binding(
            request.user,
            SyncClientKind.TMDB.value,
            instance_key="themoviedb.org",
            profile_key=str(account["id"]),
            label="TMDb ratings",
        )
        binding.kill_switch = False
        binding.last_reconciled_at = None
        binding.rating_report = {}
        binding.save(
            update_fields=[
                "kill_switch",
                "last_reconciled_at",
                "rating_report",
                "updated_at",
            ]
        )
        binding.rating_baselines.all().delete()
    messages.success(
        request, gettext("TMDb connected. Enable rating sync to send future rating edits.")
    )
    return _back(expected)


@login_required
@require_POST
def tmdb_disconnect(request):
    """Stop locally before attempting remote session revocation."""
    from cryptography.fernet import InvalidToken

    from integrations.imports.helpers import decrypt

    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        rating_views.stop_bindings(request.user, "tmdb")
        account = TMDbAccount.objects.filter(user=request.user).first()
        session_id = account.session_id if account else ""
        TMDbAccount.objects.filter(user=request.user).delete()
        pending_auth.clear("tmdb_auth", request.user.pk)
    if session_id:
        try:
            TMDbClient(request.user).request(
                "DELETE",
                "authentication/session",
                json={"session_id": decrypt(session_id)},
            )
        except (AdapterError, InvalidToken):
            messages.warning(
                request,
                gettext("Disconnected locally. TMDb session revocation could not be confirmed."),
            )
    messages.success(request, gettext("TMDb disconnected."))
    return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=connection")
