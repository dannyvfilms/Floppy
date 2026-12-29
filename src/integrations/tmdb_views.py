"""Connect a personal TMDb account and approve rating-only outbound sync."""

import secrets
from http import HTTPStatus
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from integrations import pending_auth
from integrations.imports.helpers import encrypt
from integrations.models import (
    CAPABILITY_RATING_PULL,
    CAPABILITY_RATING_PUSH,
    OutboundDeliveryStatus,
    SyncBinding,
    SyncClientKind,
    SyncDirection,
    TMDbAccount,
)
from integrations.state import rating_pull
from integrations.state.adapters.base import AdapterError
from integrations.state.identity import (
    activate_binding,
    deactivate_binding,
    get_or_create_binding,
)
from integrations.tmdb_api import TMDbClient

# The settings form lists this many conflicts at once; the rest follow.
CONFLICTS_SHOWN = 20


def _tab(tab):
    return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab={tab}")


def _binding(user):
    account = TMDbAccount.objects.filter(user=user).first()
    if account is None:
        return None
    return SyncBinding.objects.filter(
        user=user,
        client_kind=SyncClientKind.TMDB.value,
        profile_key=account.account_id,
    ).first()


def rating_sync_status(user):
    """Return bounded connection and delivery results for the settings card."""
    account = TMDbAccount.objects.filter(user=user).first()
    binding = SyncBinding.objects.filter(
        user=user,
        client_kind=SyncClientKind.TMDB.value,
        profile_key=account.account_id if account else "",
    ).first()
    conflicts = (
        binding.rating_baselines.filter(conflict=True) if binding else None
    )
    return {
        "account": account,
        "binding": binding,
        "import_enabled": bool(binding and rating_pull.can_pull(binding)),
        "report": binding.rating_report if binding else {},
        "conflict_count": conflicts.count() if binding else 0,
        "conflicts": [
            (row, rating_pull.latest_rating(user, row.item)[1])
            for row in conflicts.select_related("item").order_by("pk")[:CONFLICTS_SHOWN]
        ]
        if binding
        else [],
        "enabled": bool(
            binding
            and binding.allows(SyncDirection.OUTBOUND.value, CAPABILITY_RATING_PUSH)
        ),
        "counts": dict(
            binding.deliveries.values_list("status").annotate(total=Count("pk"))
        )
        if binding
        else {},
        "recent": binding.deliveries.select_related("item").order_by("-created_at")[:10]
        if binding
        else [],
    }


def _stop_bindings(user):
    """Withdraw approval and retire pending writes before changing accounts."""
    bindings = SyncBinding.objects.filter(
        user=user, client_kind=SyncClientKind.TMDB.value
    )
    for binding in bindings:
        deactivate_binding(binding)
        binding.deliveries.filter(status=OutboundDeliveryStatus.PENDING.value).update(
            status=OutboundDeliveryStatus.SKIPPED.value,
        )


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
        _stop_bindings(request.user)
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
def tmdb_settings(request):
    """Explicitly enable or disable future rating edits, without a backfill."""
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        account = TMDbAccount.objects.filter(user=request.user).first()
        if account is None:
            messages.error(request, gettext("Connect your TMDb account first."))
            return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=sync")
        binding = SyncBinding.objects.select_for_update().get(
            user=request.user,
            client_kind=SyncClientKind.TMDB.value,
            instance_key="themoviedb.org",
            profile_key=account.account_id,
        )
        send = request.POST.get("enabled") == "on"
        receive = request.POST.get("import_enabled") == "on"
        capabilities, directions = [], []
        if send:
            capabilities.append(CAPABILITY_RATING_PUSH)
            directions.append(SyncDirection.OUTBOUND.value)
        if receive:
            capabilities.append(CAPABILITY_RATING_PULL)
            directions.append(SyncDirection.INBOUND.value)
        if not send:
            binding.deliveries.filter(
                status=OutboundDeliveryStatus.PENDING.value
            ).update(status=OutboundDeliveryStatus.SKIPPED.value)
        if not receive:
            # Turning import back on asks for a first import again.
            binding.last_reconciled_at = None
            binding.save(update_fields=["last_reconciled_at", "updated_at"])
        if directions:
            activate_binding(
                binding, capabilities=capabilities, directions=directions
            )
        else:
            _stop_bindings(request.user)
    messages.success(request, gettext("Updated TMDb rating sync."))
    return _tab("sync")


@login_required
@require_POST
def tmdb_sync_ratings(request):
    """Queue the comparison or first import the user chose."""
    from integrations.tasks import sync_incoming_ratings

    binding = _binding(request.user)
    mode = request.POST.get("mode", "")
    pull, push = (
        (rating_pull.can_pull(binding), rating_pull.can_push(binding))
        if binding
        else (False, False)
    )
    allowed = {
        rating_pull.COMPARE: pull or push,
        rating_pull.IMPORT: pull,
        rating_pull.EXPORT: push,
        rating_pull.MERGE: pull and push,
    }
    if not allowed.get(mode):
        messages.error(request, gettext("Turn on the matching TMDb rating direction first."))
        return _tab("sync")
    SyncBinding.objects.filter(pk=binding.pk).update(
        rating_report={"mode": mode, "running": True}
    )
    sync_incoming_ratings.delay(binding.pk, mode)
    messages.success(request, gettext("Started. Reload this page to see the result."))
    return _tab("sync")


@login_required
@require_POST
def tmdb_resolve_conflicts(request):
    """Apply the side the user picked for each listed conflict."""
    binding = _binding(request.user)
    settled = 0
    failed = 0
    for name, keep in request.POST.items():
        baseline_id = name.removeprefix("conflict_")
        if baseline_id == name or not baseline_id.isdigit() or not keep:
            continue
        if binding and rating_pull.resolve_conflict(binding, int(baseline_id), keep):
            settled += 1
        else:
            failed += 1
    if failed:
        messages.error(
            request,
            gettext("%(count)s could not be resolved. Check the switches and retry.")
            % {"count": failed},
        )
    if settled:
        messages.success(request, gettext("Resolved %(count)s rating conflicts.") % {"count": settled})
    return _tab("sync")


@login_required
@require_POST
def tmdb_display_ratings(request):
    """Show or hide TMDb's community score; needs no TMDb account."""
    from app.services.metadata_fields import update_metadata_preferences

    update_metadata_preferences(
        request.user,
        {"rating_visibility": {"tmdb": request.POST.get("display") == "on"}},
    )
    messages.success(request, gettext("Updated TMDb ratings display."))
    return _tab("connection")


@login_required
@require_POST
def tmdb_disconnect(request):
    """Stop locally before attempting remote session revocation."""
    from cryptography.fernet import InvalidToken

    from integrations.imports.helpers import decrypt

    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        _stop_bindings(request.user)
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


@login_required
@require_POST
def tmdb_export_ratings(request):
    """Request an explicit export through the same approved delivery engine."""
    from integrations.tasks import export_tmdb_ratings

    binding = _binding(request.user)
    if binding is None or not rating_pull.can_push(binding):
        messages.error(request, gettext("Enable TMDb rating sync before exporting."))
        return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=sync")
    export_tmdb_ratings.delay(request.user.pk)
    messages.success(
        request, gettext("Export queued. Delivery results will appear in TMDb ratings.")
    )
    return redirect(f"{reverse('provider_detail', args=['tmdb'])}?tab=sync")
