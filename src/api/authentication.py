"""Authentication classes for API requests."""

import hashlib
from datetime import timedelta

from django.db import OperationalError
from django.db.models import Q
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, SessionAuthentication
from rest_framework.exceptions import AuthenticationFailed, NotFound
from rest_framework.permissions import BasePermission

from api.scopes import ANY_SCOPE, NEVER, SESSION_ONLY, resolve_required_scope
from app.db_retry import brief_writer_wait, is_lock_error
from app.providers import credentials
from integrations.models import IntegrationToken
from integrations.oauth_scope_info import has_full_account_access
from users.models import User

# Bound how often a request writes ``last_used_at``. Every authenticated request
# would otherwise write a row, which is the hot path for a scrobbling client.
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)


def _touch_last_used(token: IntegrationToken) -> None:
    """Record token use, at most once per :data:`LAST_USED_WRITE_INTERVAL`.

    The UPDATE is conditional on the *stored* timestamp, not the (possibly
    stale) request object's copy, and counts affected rows: two requests
    holding separately-loaded expired snapshots collapse into at most one
    stored advance per interval instead of both writing.
    """
    now = timezone.now()
    if token.last_used_at and now - token.last_used_at < LAST_USED_WRITE_INTERVAL:
        return
    cutoff = now - LAST_USED_WRITE_INTERVAL
    # The timestamp is advisory, so it never holds a request behind SQLite's
    # writer: if the writer is busy the touch is skipped and the next request
    # tries again.
    try:
        with brief_writer_wait():
            updated = (
                IntegrationToken.objects.filter(pk=token.pk)
                .filter(Q(last_used_at__isnull=True) | Q(last_used_at__lte=cutoff))
                .update(last_used_at=now)
            )
    except OperationalError as error:
        if not is_lock_error(error):
            raise
        return
    if updated:
        token.last_used_at = now


def authenticate_token(raw_token: str):
    """Authenticate raw token against IntegrationToken or fallback to User.token."""
    if not raw_token:
        msg = "Invalid token"
        raise AuthenticationFailed(msg)

    token_digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    try:
        integration_token = IntegrationToken.objects.select_related("user").get(
            token_digest=token_digest
        )
    except IntegrationToken.DoesNotExist:
        pass
    else:
        if not integration_token.is_valid() or not integration_token.user.is_active:
            msg = "Invalid token"
            raise AuthenticationFailed(msg)
        _touch_last_used(integration_token)
        # Token auth runs after ProviderCredentialUserMiddleware saw an
        # anonymous request, so publish the user for their personal keys.
        credentials.publish_user(integration_token.user)
        return (integration_token.user, integration_token)

    try:
        user = User.objects.get(token=raw_token, is_active=True)
    except User.DoesNotExist:
        msg = "Invalid token"
        raise AuthenticationFailed(msg) from None
    credentials.publish_user(user)
    return (user, None)


class BearerAuthentication(BaseAuthentication):
    """Bearer or Token Authorization header authentication."""

    keywords = ("bearer", "token")

    def authenticate(self, request):
        """Authenticate the user with Bearer or Token header."""
        auth = request.headers.get("Authorization")
        if not auth:
            return None
        parts = auth.split()
        if len(parts) != 2 or parts[0].lower() not in self.keywords:  # noqa: PLR2004
            return None
        token = parts[1]
        return authenticate_token(token)


class ListenBrainzTokenAuthentication(BaseAuthentication):
    """ListenBrainz-style `Authorization: Token <token>` authentication.

    Exists so ListenBrainz-compatible scrobble clients (Multi-Scrobbler,
    Navidrome, Pano Scrobbler, ...) can authenticate against the ingest
    endpoints. Supports both IntegrationToken and legacy User.token.
    """

    keyword = "Token"

    def authenticate_header(self, request):
        """Return the WWW-Authenticate value so DRF answers 401, not 403.

        The ListenBrainz protocol specifies 401 for a missing or invalid token,
        and clients branch on it.
        """
        return self.keyword

    def authenticate(self, request):
        """Authenticate the user with a ListenBrainz-style token."""
        auth = request.headers.get("Authorization")
        if not auth:
            return None
        parts = auth.split()
        if len(parts) != 2 or parts[0].lower() != self.keyword.lower():  # noqa: PLR2004
            return None
        token = parts[1]
        return authenticate_token(token)


class APIKeyAuthentication(BaseAuthentication):
    """API Key Authentication via X-API-Key header."""

    def authenticate(self, request):
        """Authenticate the user with API Key."""
        auth = request.headers.get("X-API-Key")
        if not auth:
            return None
        return authenticate_token(auth.strip())


class HasScope(BasePermission):
    """Enforce the scope map against the credential the request authenticated with.

    Session logins and legacy ``User.token`` credentials carry no token object
    (``request.auth is None``) and keep ordinary access, as does the built-in Floppy
    app's device-flow token when it holds the full-account marker (see
    ``integrations.oauth_scope_info.has_full_account_access``). A scoped ``IntegrationToken``
    must hold the scope ``api.scopes`` maps to this view and method; an unmapped
    endpoint is denied, so a new route cannot silently become reachable.
    Credential disclosure and issuance require SessionAuthentication before
    either legacy or first-party token bypasses are considered.
    """

    required_scope = None

    def __init__(self, required_scope=None):
        """Initialize permission class with an optional required scope."""
        if required_scope is not None:
            self.required_scope = required_scope

    def has_permission(self, request, view):
        """Return True if the request user and token scopes satisfy requirements."""
        if not request.user or not request.user.is_authenticated:
            return False

        scope = self.required_scope or resolve_required_scope(view, request.method)
        if scope == SESSION_ONLY:
            self.message = "Sign in with your username and password to manage this."
            return isinstance(request.successful_authenticator, SessionAuthentication)

        token = request.auth
        if token is None or not hasattr(token, "has_scope"):
            return True
        if has_full_account_access(token):
            return True

        if scope == ANY_SCOPE:
            return True
        if scope is None or scope == NEVER:
            return False
        return token.has_scope(scope)


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class CanWriteBoundList(BasePermission):
    """Restrict a scoped token's list writes to the lists it is bound to.

    Installed globally rather than per view: there are thirteen list-writing
    endpoints across two modules, and a per-view opt-in is a control that gets
    forgotten the fourteenth time.

    Two rules:

    - a token with a populated ``writable_list_ids`` may write only those lists
    - no external token may write a smart list, whatever it is bound to, because
      a computed list's contents come from its rules and an external write would
      be silently recomputed away
    """

    def has_permission(self, request, view):
        """Return whether this request may write the list it names."""
        token = request.auth
        if token is None or not hasattr(token, "may_write_list"):
            return True
        # The first-party app with full access writes lists like a session.
        if has_full_account_access(token):
            return True
        if request.method in SAFE_METHODS:
            return True

        list_id = (getattr(view, "kwargs", None) or {}).get("list_id")
        if list_id is None:
            return True

        if not token.may_write_list(list_id):
            return False

        from lists.models import CustomList

        return not CustomList.objects.filter(pk=list_id, is_smart=True).exists()


class CanOpenManualTitle(BasePermission):
    """Answer 404 when a URL addresses someone else's manual title.

    Installed globally for the same reason as ``CanWriteBoundList``. It raises
    instead of returning ``False`` because a 403 would confirm the title exists.
    """

    def has_permission(self, request, view):
        """Return True unless the URL names a manual title the viewer may not open."""
        from app.services.manual_access import address_is_hidden

        if address_is_hidden(request.user, getattr(view, "kwargs", None) or {}):
            raise NotFound({"detail": "Media not found.", "code": "MEDIA_NOT_FOUND"})
        return True
