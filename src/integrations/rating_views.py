"""The rating-sync actions every service shares."""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from integrations.messages import translate_integration_message
from integrations.models import (
    CAPABILITY_RATING_PULL,
    CAPABILITY_RATING_PUSH,
    OutboundDeliveryStatus,
    RatingAccount,
    SyncBinding,
    SyncDirection,
)
from integrations.rating_login_flows import FLOWS
from integrations.rating_services import SERVICES
from integrations.state import rating_logins, rating_pull
from integrations.state.adapters.base import AdapterError
from integrations.state.identity import (
    activate_binding,
    deactivate_binding,
    get_or_create_binding,
)

# The settings form lists this many conflicts at once; the rest follow.
CONFLICTS_SHOWN = 20
INSTANCE_KEYS = {"tmdb": "themoviedb.org"}


def _tab(slug, tab):
    return redirect(f"{reverse('provider_detail', args=[slug])}?tab={tab}")


def _service(slug):
    if slug not in SERVICES:
        raise Http404
    return SERVICES[slug]


def current_binding(user, slug, login=None):
    """Return the binding for the user's current login, or None."""
    login = login or rating_logins.account_for(user, slug)
    if login is None:
        return None
    return SyncBinding.objects.filter(
        user=user, client_kind=slug, profile_key=login.profile_key
    ).first()


def status(user, slug):
    """Return bounded connection and delivery results for one service."""
    login = rating_logins.account_for(user, slug)
    binding = current_binding(user, slug, login) if login else None
    conflicts = binding.rating_baselines.filter(conflict=True) if binding else None
    return {
        "slug": slug,
        "connected": bool(login),
        "username": login.username if login else "",
        "account": login.record if login else None,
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


def stop_bindings(user, slug):
    """Withdraw approval and retire pending writes before changing accounts."""
    for binding in SyncBinding.objects.filter(user=user, client_kind=slug):
        deactivate_binding(binding)
        binding.deliveries.filter(status=OutboundDeliveryStatus.PENDING.value).update(
            status=OutboundDeliveryStatus.SKIPPED.value,
        )


@login_required
@require_POST
def settings(request, slug):
    """Choose each direction for future rating edits; never backfills."""
    service = _service(slug)
    send = service.sends and request.POST.get("enabled") == "on"
    receive = request.POST.get("import_enabled") == "on"
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        login = rating_logins.account_for(request.user, slug)
        if login is None:
            messages.error(request, _("Connect your account first."))
            return _tab(slug, "sync")
        # A login that changed leaves its old profile switched off.
        for other in SyncBinding.objects.filter(
            user=request.user, client_kind=slug
        ).exclude(profile_key=login.profile_key):
            deactivate_binding(other)
        binding, _created = get_or_create_binding(
            request.user,
            slug,
            instance_key=INSTANCE_KEYS.get(slug, slug),
            profile_key=login.profile_key,
            label=f"{service.label} ratings",
        )
        binding.kill_switch = False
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
        binding.save(
            update_fields=["kill_switch", "last_reconciled_at", "updated_at"]
        )
        if directions:
            activate_binding(binding, capabilities=capabilities, directions=directions)
        else:
            stop_bindings(request.user, slug)
    messages.success(
        request, _("Updated %(name)s rating sync.") % {"name": service.label}
    )
    return _tab(slug, "sync")


@login_required
@require_POST
def sync(request, slug):
    """Queue the comparison or first import the user chose."""
    from integrations.tasks import sync_incoming_ratings

    service = _service(slug)
    binding = current_binding(request.user, slug)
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
        messages.error(
            request,
            _("Turn on the matching %(name)s rating direction first.")
            % {"name": service.label},
        )
        return _tab(slug, "sync")
    SyncBinding.objects.filter(pk=binding.pk).update(
        rating_report={"mode": mode, "running": True}
    )
    sync_incoming_ratings.delay(binding.pk, mode)
    messages.success(request, _("Started. Reload this page to see the result."))
    return _tab(slug, "sync")


@login_required
@require_POST
def resolve_conflicts(request, slug):
    """Apply the side the user picked for each listed conflict."""
    _service(slug)
    binding = current_binding(request.user, slug)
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
            _("%(count)d could not be resolved. Check the switches and retry.")
            % {"count": failed},
        )
    if settled:
        messages.success(
            request,
            ngettext(
                "Resolved %(count)d rating conflict.",
                "Resolved %(count)d rating conflicts.",
                settled,
            ) % {"count": settled},
        )
    return _tab(slug, "sync")


@login_required
@require_POST
def display_ratings(request, slug):
    """Show or hide a service's community score; needs no account."""
    from app.services.metadata_fields import update_metadata_preferences

    service = _service(slug)
    update_metadata_preferences(
        request.user,
        {"rating_visibility": {slug: request.POST.get("display") == "on"}},
    )
    messages.success(
        request, _("Updated %(name)s ratings display.") % {"name": service.label}
    )
    return _tab(slug, "connection")


@login_required
@require_POST
def export(request, slug):
    """Request an explicit export through the same approved delivery engine."""
    from integrations.tasks import export_ratings

    service = _service(slug)
    binding = current_binding(request.user, slug)
    if binding is None or not rating_pull.can_push(binding):
        messages.error(
            request,
            _("Enable %(name)s rating sync before exporting.") % {"name": service.label},
        )
        return _tab(slug, "sync")
    export_ratings.delay(request.user.pk, slug)
    messages.success(request, _("Export queued. Results appear under Activity."))
    return _tab(slug, "sync")


@login_required
@require_POST
def login(request, slug):
    """Run one step of a rating-only sign-in."""
    service = _service(slug)
    flow = FLOWS.get(slug)
    if flow is None:
        raise Http404
    account = RatingAccount.objects.filter(user=request.user, provider=slug).first()
    pending = (
        rating_logins.read_secret(account) if account and account.pending else {}
    )
    try:
        result = flow.submit(request.user, request.POST, pending)
    except AdapterError as error:
        messages.error(request, translate_integration_message(str(error)))
        return _tab(slug, "connection")
    except (KeyError, TypeError):
        messages.error(
            request,
            _("%(name)s sent a reply Floppy could not read.") % {"name": service.label},
        )
        return _tab(slug, "connection")
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        account, _created = RatingAccount.objects.update_or_create(
            user=request.user,
            provider=slug,
            defaults={
                "account_id": result.get("account_id", ""),
                "username": result.get("username", ""),
                "pending": result.get("pending", False),
                "connection_broken": False,
                "last_error_message": "",
                "failure_count": 0,
                "last_failed_at": None,
            },
        )
        rating_logins.write_secret(account, result["secret"])
    if not account.pending:
        messages.success(
            request, _("%(name)s connected.") % {"name": service.label}
        )
    return _tab(slug, "connection")


@login_required
@require_POST
def disconnect(request, slug):
    """Stop syncing, then forget a rating-only login."""
    service = _service(slug)
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        stop_bindings(request.user, slug)
        RatingAccount.objects.filter(user=request.user, provider=slug).delete()
    messages.success(
        request, _("%(name)s disconnected.") % {"name": service.label}
    )
    return _tab(slug, "connection")
