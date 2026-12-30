"""User-facing management for OAuth connected applications."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from integrations.oauth_models import OAuthClient
from integrations.oauth_revocation import revoke_user_client_tokens

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


@login_required
@require_GET
def oauth_applications(request: HttpRequest) -> HttpResponse:
    """Render the Connected applications page; its list comes from the API."""
    return render(request, "integrations/oauth_applications.html")


@login_required
@require_POST
def oauth_revoke_application(request: HttpRequest, client_id: str) -> HttpResponse:
    """Revoke every OAuth credential issued to one application for this user."""
    client = get_object_or_404(OAuthClient, client_id=client_id)
    revoke_user_client_tokens(user=request.user, client=client)
    messages.success(request, gettext("Access for '%(value_1)s' revoked.") % {"value_1": client.name})
    return redirect("oauth_applications")
