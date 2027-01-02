import hashlib
import json
import logging
import re
import threading
import time
from http import HTTPStatus
from urllib.parse import urlparse

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.sessions.exceptions import SessionInterrupted
from django.db import DatabaseError, connection
from django.db.utils import OperationalError
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.middleware.csrf import _unmask_cipher_token
from django.shortcuts import redirect, resolve_url
from django.urls import reverse
from django.utils import translation
from django.utils.cache import get_conditional_response

from app import db_diagnostics, helpers, request_timing, stall_watchdog
from app.db_retry import (
    is_contention_error,
    is_retryable_error,
    read_request,
    run_after_response,
)
from app.discover import tab_cache as discover_tab_cache
from app.error_views import format_exception_traceback, render_error_page
from app.interactive_requests import (
    marks_api_request,
    marks_page_request,
    refresh_interactive_mark,
    should_mark_interactive_request,
)
from app.models import Sources
from app.providers import services
from app.services.sync_lock import is_stale_switch_address

logger = logging.getLogger(__name__)


class AutoLoginMiddleware:
    """Middleware to auto-login with a specific user."""

    def __init__(self, get_response):
        """Initialize the middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Handle authorization request."""
        auto_login_username = settings.FLOPPY_AUTO_LOGIN_USERNAME
        if auto_login_username and not request.user.is_authenticated:
            user_model = get_user_model()
            try:
                user = user_model.objects.get(username=auto_login_username)
                if user.is_active:
                    login(
                        request,
                        user,
                        backend="django.contrib.auth.backends.ModelBackend",
                    )
            except user_model.DoesNotExist:
                pass

        return self.get_response(request)


class UserLanguageMiddleware:
    """Activate the authenticated user's preferred UI language, if set."""

    def __init__(self, get_response):
        """Initialize the middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Activate translation for the request's language."""
        user_language = getattr(request.user, "ui_language", "auto")
        if request.user.is_authenticated and user_language != "auto":
            language = user_language
        else:
            language = translation.get_language_from_request(request)

        translation.activate(language)
        request.LANGUAGE_CODE = translation.get_language()
        try:
            response = self.get_response(request)
        finally:
            translation.deactivate()
        return response


# React mount points: Django writes a random ID into the page twice, once on the
# JSON props and once on the element that reads them.
_PROPS_ID = re.compile(
    rb'data-props-id="[\w-]*?-([0-9a-f]{32}|[0-9a-f]{8})"'
    # A card sent as data only (Home's shelves) names its random ending itself.
    rb'|"cardUid": "([0-9a-f]{8})"',
)
# Where a mount ID can be used: 8 or 32 hex characters after `-` or `"` and
# before a closing `"`. page_etag only blanks the ones _PROPS_ID found.
_UID_USE = re.compile(rb'(?<=[-"])(?:[0-9a-f]{32}|[0-9a-f]{8})(?=")')
_CSRF_TOKEN = re.compile(rb"(?<![A-Za-z0-9])[A-Za-z0-9]{64}(?![A-Za-z0-9])")
# These pages can show a secret, so the browser keeps no copy: API tokens (settings,
# accounts), the account token in feed and webhook URLs (calendar, setup), device codes.
_NO_STORE_PATHS = (
    "/settings/",
    "/accounts/",
    "/calendar",
    "/setup/",
    "/import/trakt/device",
    "/lists/import/trakt/device",
    "/oauth/device",
)


def never_stored_path(path: str) -> bool:
    """Return whether the browser must keep no copy of the page at this path.

    The one reading of ``_NO_STORE_PATHS``: the middleware uses it to choose
    the cache rule, and ``_back_reload.html`` to leave these pages alone.
    """
    return path.startswith(_NO_STORE_PATHS)


def page_etag(content: bytes, csrf_secret: str) -> str:
    """Return an ETag that is the same for two renders of an unchanged page.

    The ETag is a hash of the finished HTML, so anything a view or template
    prints counts without the view having to declare it. Two things are still
    new on every render of the same page, and are cut out before hashing:

    1. React mount IDs. Each component tag in ``app_tags`` makes one with
       ``uuid4`` (``media-card-90d42f5b``) and prints it on the JSON props and
       on the element that reads them. A card's pop-up targets end in the same
       ID (``#track-movie-1-90d42f5b``). They stay random because a fragment
       swapped into an open page must not repeat an ID already on it.
    2. This browser's CSRF token. Django hides the cookie's secret behind a
       fresh random mask on every render, so the 64 characters always differ.

    Left in, either one would change the hash every time and no page would
    ever get a 304. The IDs are read from the page itself (``_PROPS_ID``), so
    a new component needs no change here.

    A per-render value this does not know about is safe: that page is simply
    downloaded in full each time. Nothing can make a changed page look
    unchanged, because only these two values are removed.
    """
    # Step 1: collect this render's mount IDs. The page names them itself, on
    # every `data-props-id` and `cardUid`.
    uids = {match[1] or match[2] for match in _PROPS_ID.finditer(content)}

    # Step 2: one pass over the page. _UID_USE stops at every 8 or 32 hex
    # characters that end a quoted value, and the ID is blanked only if step 1
    # collected it, so a title's own hex ID still counts. That covers
    # `media-card-<id>"` on the props and mount point, `#track-movie-1-<id>"`
    # on a card's pop-up targets, and `"<id>"` on its own (`cardUid`).
    # One pass, not one replace per ID: a page of 600 cards took over a second.
    def drop_mount_id(match):
        return b"" if match[0] in uids else match[0]

    if uids:
        content = _UID_USE.sub(drop_mount_id, content)

    # Step 3: the same for this browser's CSRF tokens.
    def drop_own_token(match):
        try:
            own = _unmask_cipher_token(match[0].decode()) == csrf_secret
        except ValueError:
            own = False
        return b"" if own else match[0]

    # Any 64-character value could be a token, so each is unmasked and dropped
    # only if it holds this cookie's secret. Other 64-character values count.
    if csrf_secret:
        content = _CSRF_TOKEN.sub(drop_own_token, content)
    digest = hashlib.blake2b(content, digest_size=16)
    # Step 4: hash what is left. The tokens were cut out, so the secret goes
    # in instead: a saved page's
    # tokens only work with the cookie it was built with, and a new cookie
    # (a new login) must get a fresh page.
    digest.update(csrf_secret.encode())
    return f'"{digest.hexdigest()}"'


class PageEtagMiddleware:
    """Let browsers keep a full page, but make them ask before reusing it.

    Django sends no Cache-Control on ordinary HTML responses, which leaves the
    document heuristically cacheable. iOS Safari (and the installed PWA, which
    shares Safari's HTTP cache) takes that as licence to keep serving markup it
    fetched days ago (#442). So every page gets an explicit rule.

    A full page gets ``private, no-cache`` and an ETag of its content: the
    browser asks every time, the page is rendered as usual, and an unchanged
    page is answered with a bodiless 304. Everything else rendered as HTML
    (fragments, errors, non-GET, pages that may show secrets) stays ``no-store``.

    Static assets are excluded: they are cache-busted by mtime.
    See docs/architecture/page-cache.md.
    """

    def __init__(self, get_response):
        """Store the next middleware in the chain."""
        self.get_response = get_response

    def __call__(self, request):
        """Set the cache rule on HTML responses and answer 304 when unchanged."""
        response = self.get_response(request)

        if request.path_info.startswith(("/static/", "/media/")):
            return response

        match = getattr(request, "resolver_match", None)
        if request.method == "POST" and match and match.url_name == "account_logout":
            # Saved pages must not outlive the session on a shared browser.
            response.headers["Clear-Site-Data"] = '"cache"'

        if response.has_header("Cache-Control"):
            return response

        content_type = response.headers.get("Content-Type", "")
        if not content_type.startswith("text/html"):
            return response

        if (
            request.method != "GET"
            or response.status_code != HTTPStatus.OK
            or response.streaming
            or helpers.is_htmx_fragment(request)
            or never_stored_path(request.path_info)
            # A 304 would replay the saved copy's HX-Trigger and similar headers.
            or any(name.lower().startswith("hx-") for name in response.headers)
        ):
            response.headers["Cache-Control"] = "no-store, must-revalidate"
            return response

        etag = page_etag(response.content, request.META.get("CSRF_COOKIE") or "")
        response.headers["ETag"] = etag
        response.headers["Cache-Control"] = "private, no-cache"
        return get_conditional_response(request, etag=etag, response=response)


class HtmxAuthRedirectMiddleware:
    """Turn login redirects into HX-Redirect for htmx requests.

    ``LoginRequiredMiddleware`` answers a lost session with a plain 302 to the
    login page. htmx follows that redirect transparently, gets a 200 carrying
    the whole login document, and swaps it into whatever fragment slot made the
    request - so a poller paints a login form partway down the page (#386).
    Answering with 204 + HX-Redirect makes htmx navigate instead.
    """

    def __init__(self, get_response):
        """Initialize the middleware with the get_response callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Rewrite login redirects on htmx requests into HX-Redirect."""
        response = self.get_response(request)

        if not request.headers.get("HX-Request"):
            return response
        if response.status_code not in {301, 302}:
            return response

        location = response.headers.get("Location", "")
        if urlparse(location).path != urlparse(resolve_url(settings.LOGIN_URL)).path:
            return response

        redirect_response = HttpResponse(status=204)
        redirect_response.headers["HX-Redirect"] = location
        return redirect_response


class RequestPerformanceLoggingMiddleware:
    """Log slow or query-heavy requests so regressions are visible in production.

    Query counting uses connection.execute_wrapper so it works without DEBUG.
    Beyond wall time it records where the time went, so a slow request can be
    told apart as computing (cpu_ms close to duration_ms), waiting on the
    database (db_ms) or waiting on a provider (provider_ms). inflight is how
    many requests this process was serving when the request finished, which
    shows a worker running out of threads. The same figures go to signed-in
    users in a Server-Timing header, readable in the browser as
    performance.getEntriesByType("navigation")[0].serverTiming.
    """

    _inflight = 0
    _inflight_lock = threading.Lock()

    def __init__(self, get_response):
        """Initialize the middleware with the get_response callable."""
        self.get_response = get_response
        if settings.PERF_LOG_ENABLED:
            request_timing.install_boundaries()

    def __call__(self, request):
        """Time the request and count its queries, logging when over thresholds."""
        if not settings.PERF_LOG_ENABLED:
            return self.get_response(request)

        query_count = {"total": 0, "seconds": 0.0}

        def count_query(execute, sql, params, many, context):
            query_count["total"] += 1
            query_started = time.perf_counter()
            try:
                with request_timing.boundary("db"):
                    return db_diagnostics.track_query(
                        execute, sql, params, many, context
                    )
            finally:
                elapsed = time.perf_counter() - query_started
                query_count["seconds"] += elapsed
                request_timing.record_sql(sql, elapsed)

        provider_tally, tally_token = request_timing.begin()
        with self._inflight_lock:
            type(self)._inflight += 1
        start = time.perf_counter()
        cpu_start = time.thread_time()
        stall_token = (
            stall_watchdog.enter(request.method, request.path)
            if settings.PERF_STALL_WARN_MS > 0
            else None
        )
        stalled = False
        try:
            with connection.execute_wrapper(count_query):
                response = self.get_response(request)
        finally:
            if stall_token is not None:
                stalled = stall_watchdog.leave(stall_token)
            request_timing.end(tally_token)
            with self._inflight_lock:
                inflight = type(self)._inflight
                type(self)._inflight -= 1
        duration_ms = (time.perf_counter() - start) * 1000
        cpu_ms = (time.thread_time() - cpu_start) * 1000
        db_ms = query_count["seconds"] * 1000
        provider_ms = provider_tally["seconds"] * 1000
        boundaries = provider_tally["boundaries"]
        breakdown = {
            f"{name}_ms": boundaries.get(name, 0.0) * 1000
            for name in (
                "cache",
                "broker",
                "db_connect",
                "render",
                *sorted(
                    set(boundaries)
                    - {"cache", "broker", "db_connect", "render", "db", "provider"},
                ),
            )
        }
        # Exclusive wall spans partition elapsed time. CPU is an overlapping
        # diagnostic, not another duration to subtract from this remainder.
        breakdown["unclassified_ms"] = max(
            0.0, duration_ms - sum(boundaries.values()) * 1000
        )
        boundary_fields = " ".join(
            f"{name}={value:.1f}" for name, value in breakdown.items()
        )

        if getattr(getattr(request, "user", None), "is_authenticated", False):
            response["Server-Timing"] = (
                f"total;dur={duration_ms:.0f}, cpu;dur={cpu_ms:.1f}, "
                f"db;dur={db_ms:.1f}, provider;dur={provider_ms:.1f}"
                + "".join(
                    f", {name.removesuffix('_ms')};dur={value:.1f}"
                    for name, value in breakdown.items()
                )
                + f', queries;desc="{query_count["total"]}"'
            )

        if (
            stalled
            or duration_ms >= settings.PERF_LOG_SLOW_REQUEST_MS
            or query_count["total"] >= settings.PERF_LOG_QUERY_COUNT_THRESHOLD
        ):
            logger.info(
                "slow_request method=%s path=%s status=%s duration_ms=%.0f queries=%s "
                "cpu_ms=%.1f db_ms=%.1f provider_ms=%.1f provider_calls=%s inflight=%s %s rid=%s",
                request.method,
                request.path,
                response.status_code,
                duration_ms,
                query_count["total"],
                cpu_ms,
                db_ms,
                provider_ms,
                provider_tally["calls"],
                inflight,
                boundary_fields,
                _nginx_request_id(request),
            )
        return response


_NGINX_REQUEST_ID = re.compile(r"[0-9a-f]{32}")


def _nginx_request_id(request) -> str:
    """Return the request id Nginx stamped on this request, to join its access log.

    Only Nginx's own 32-hex form is kept, so a client-supplied header cannot
    put arbitrary text in the log.
    """
    value = request.META.get("HTTP_X_REQUEST_ID", "")
    return value if _NGINX_REQUEST_ID.fullmatch(value) else "-"


class DatabaseRetryMiddleware:
    """Retry requests when database operations fail with retryable errors."""

    def __init__(self, get_response):
        """Initialize the middleware with the get_response callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Process the request with retry logic for database errors."""
        with db_diagnostics.bind_request(request):
            if request.method in {"GET", "HEAD"}:
                with read_request() as state:
                    response = self._run(request)
                if state.after_response:
                    # Saves the page did not need (remembered sort or layout)
                    # run once the response has gone out.
                    response._resource_closers.append(
                        lambda: run_after_response(state.after_response)
                    )
                return response
            return self._run(request)

    def _run(self, request):
        # There is no retry loop here: Django turns an exception from a view
        # or deeper middleware into a response before it reaches this frame,
        # so a lock error is handled once, in process_exception. Retrying the
        # whole view would also wait out SQLite's busy timeout again.
        return self.get_response(request)

    def _contention_response(self, request, exception):
        if (
            request.method == "GET"
            and isinstance(exception, DatabaseError)
            and is_contention_error(exception)
            and should_mark_interactive_request(request)
        ):
            logger.warning(
                "Database contention on GET %s: %s",
                request.path,
                exception,
            )
            if request.headers.get("HX-Request") == "true":
                response = HttpResponse(status=503)
            else:
                response = HttpResponse(
                    """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="6"><title>Loading</title></head>
<body style="font-family:system-ui;margin:3rem auto;max-width:36rem">
<p role="status">Waiting for the database. This page will load automatically.</p>
<script>
const key = "floppy-db-retry:" + location.href;
let attempt = 5;
try {
  attempt = Number(sessionStorage.getItem(key) || 0);
  sessionStorage.setItem(key, String(attempt + 1));
} catch (error) { /* storage disabled */ }
setTimeout(() => location.replace(location.href), Math.min(5000, 250 * 2 ** Math.min(attempt, 5)));
</script></body></html>""",
                    status=503,
                )
            response["X-Floppy-Transient-DB"] = "contention"
            response["Retry-After"] = "1"
            response["Cache-Control"] = "no-store"
            return response
        return None

    def process_exception(self, request, exception):
        """Handle exceptions that weren't caught in __call__."""
        from integrations.import_scope import ImportOverwriteConflictError

        if is_stale_switch_address(exception):
            return JsonResponse(
                {"detail": "This show changed provider. Reload it and retry your edit.",
                 "code": "PROVIDER_SWITCH_STALE_ADDRESS"},
                status=HTTPStatus.CONFLICT,
            )

        if isinstance(exception, ImportOverwriteConflictError):
            response = JsonResponse({"detail": str(exception)}, status=409)
            response["Retry-After"] = "1"
            return response
        response = self._contention_response(request, exception)
        if response is not None:
            return response
        if isinstance(exception, OperationalError) and is_retryable_error(exception):
            error_type = "disk I/O" if "i/o" in str(exception).lower() else "lock"
            logger.error(
                "Database %s error on %s %s: %s",
                error_type,
                request.method,
                request.path,
                exception,
            )
            return render_error_page(
                request,
                "500.html",
                status_code=503,
                page_title="Service Unavailable",
                heading="Service Unavailable",
                error_message=(
                    f"Database {error_type} error. Please try again in a moment."
                ),
                exception=exception,
            )
        return None


class SessionInterruptedMiddleware:
    """Recover from a session row deleted mid-request.

    A stale tab's OAuth callback can race session cycling from another login
    tab; recover instead of surfacing Django's default 400 page (#622).
    """

    def __init__(self, get_response):
        """Initialize the middleware with the get_response callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Process the request, catching a mid-flight session interruption."""
        try:
            return self.get_response(request)
        except SessionInterrupted:
            logger.warning(
                "Session interrupted for %s %s (likely a stale tab racing "
                "a session cycle elsewhere)",
                request.method,
                request.path,
            )
            return redirect(settings.LOGIN_REDIRECT_URL)


class ProviderAPIErrorMiddleware:
    """Middleware to handle ProviderAPIError exceptions."""

    def __init__(self, get_response):
        """Initialize the middleware with the get_response callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Process the request and handle exceptions."""
        return self.get_response(request)

    def process_exception(self, request, exception):
        """Handle exceptions raised during request processing."""
        if isinstance(exception, services.ProviderNotConfiguredError):
            return render_error_page(
                request,
                "500.html",
                status_code=503,
                page_title="Provider Not Configured",
                heading="Provider Not Configured",
                error_message=str(exception),
                exception=exception,
                extra_lines=[f"Provider: {exception.provider_label}"],
                extra_context={},
            )
        if isinstance(exception, services.ProviderAPIError):
            is_provider_unreachable = exception.status_code is None
            extra_context = {}
            extra_lines = [
                f"Provider: {exception.provider_label}",
                (
                    f"Provider status: {exception.status_code}"
                    if exception.status_code is not None
                    else "Provider status: unavailable"
                ),
            ]

            if (
                exception.provider == Sources.HARDCOVER.value
                and exception.status_code == HTTPStatus.UNAUTHORIZED
            ):
                extra_context = {
                    "error_support_title": "Hardcover token expired",
                    "error_support_text": (
                        "Hardcover API keys expire after one year. The bundled "
                        "key in src/config/settings.py needs to be refreshed by a "
                        "maintainer."
                    ),
                    "error_support_url": (
                        "https://docs.hardcover.app/api/getting-started/"
                    ),
                    "error_support_link_label": "Open Hardcover API docs",
                }
                extra_lines.append(
                    "Hardcover API keys expire after one year; the bundled key "
                    "in src/config/settings.py needs to be refreshed by a "
                    "maintainer."
                )
            return render_error_page(
                request,
                "500.html",
                status_code=503 if is_provider_unreachable else 500,
                page_title="Service Unavailable"
                if is_provider_unreachable
                else "Server Error",
                heading="Service Unavailable"
                if is_provider_unreachable
                else "Something Went Wrong",
                error_message=str(exception),
                exception=exception,
                extra_lines=extra_lines,
                extra_context=extra_context,
            )
        return None


class ErrorCaptureMiddleware:
    """Capture exception details so the 500 handler can render tracebacks."""

    def __init__(self, get_response):
        """Initialize the middleware with the get_response callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Pass the request through the middleware chain."""
        return self.get_response(request)

    def process_exception(self, request, exception):
        """Persist traceback details for the custom error handler."""
        request._floppy_captured_exception = exception
        request._floppy_captured_traceback = format_exception_traceback(exception)


class DiscoverWarmupMiddleware:
    """Schedule Discover warmup in the background for active users."""

    def __init__(self, get_response):
        """Initialize the middleware with the get_response callable."""
        self.get_response = get_response

    def __call__(self, request):
        """Queue Discover warmup when eligible, and mark first-party API reads."""
        if self._should_warm_discover(request):
            try:
                discover_tab_cache.maybe_schedule_user_warmup(request.user)
            except Exception as error:
                logger.debug(
                    "Skipping Discover warmup for %s due to error: %s",
                    request.path,
                    error,
                )
        response = self.get_response(request)
        # The credential is only known once DRF has authenticated the view.
        if marks_api_request(request):
            self._mark(request)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        """Mark a person's page load before its view runs (URL known, polls excluded)."""
        if marks_page_request(request):
            self._mark(request)

    @staticmethod
    def _mark(request: HttpRequest) -> None:
        try:
            refresh_interactive_mark()
        except Exception as error:
            logger.debug(
                "Skipping interactive-request marker for %s due to error: %s",
                request.path,
                error,
            )

    def _should_warm_discover(self, request: HttpRequest) -> bool:
        if (
            request.method not in {"GET", "HEAD"}
            or request.headers.get("HX-Request") == "true"
        ):
            return False

        user = getattr(request, "user", None)
        if not getattr(user, "is_authenticated", False) or not getattr(
            user,
            "id",
            None,
        ):
            return False

        path = request.path_info or ""
        if path == "/serviceworker.js" or path.startswith(
            ("/api/", "/admin/", "/static/", "/media/", "/_debug/"),
        ):
            return False
        normalized_path = path.rstrip("/") or "/"
        discover_path = reverse("discover").rstrip("/") or "/"
        if normalized_path != discover_path:
            return False
        if request.GET.get("discover_debug") in {"1", "true", "True"}:
            return False

        accept = request.headers.get("Accept", "")
        return not accept or "text/html" in accept or "*/*" in accept


class ProviderCredentialUserMiddleware:
    """Publish the request's user so their personal provider keys apply.

    Provider modules read credentials deep inside call chains that have no user
    argument. Rather than thread one through ~150 signatures, the user is
    published for the life of the request; Celery runs no middleware, so
    background jobs keep resolving the instance key.
    """

    def __init__(self, get_response):
        """Initialize the middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Scope the request's user to provider credential lookups."""
        from app.providers import credentials

        with credentials.current_user_scope(getattr(request, "user", None)):
            return self.get_response(request)


class DemoAccountGuardMiddleware:
    """Refuse account, credential and library-wide changes from the demo user.

    The demo login is public, so whatever it can change every visitor can. The
    preference pages and the account page guard themselves; this list covers
    the routes where one visitor could lock the rest out (tokens),
    attach credentials or external logins, or wipe the shared library. Reads
    are untouched.
    """

    MESSAGE = "This section is view-only for demo accounts."
    BLOCKED_ROUTES = frozenset(
        {
            "regenerate_token",
            "create_catalog_grant",
            "revoke_catalog_grant",
            "oauth_revoke_application",
            "save_provider_credential",
            "save_personal_credential",
            "clear_provider_credential",
            "socialaccount_connections",
            "notifications",
            "update_tmdb_proxy",
            "tmdb_sync_ratings",
            "tmdb_resolve_conflicts",
            "rating_settings",
            "rating_sync",
            "rating_resolve",
            "rating_export",
            "rating_login",
            "rating_disconnect",
            "plex_connect",
            "plex_push_send",
            "jellyfin_connect",
            "jellyfin_settings",
            "update_jellyseerr_settings",
            "update_plex_usernames",
            "bulk_delete",
            "api_library_bulk_delete",
            "bulk_delete_by_import_source",
            "bulk_delete_by_media_type",
            "rollback_import_run",
            "convert_anime_library",
            "convert_tv_library",
            "repair_duplicate_anime_libraries",
        },
    )

    def __init__(self, get_response):
        """Initialize the middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Pass the request through; refusals happen in process_view."""
        return self.get_response(request)

    def process_view(self, request, _view_func, _view_args, _view_kwargs):
        """Refuse a blocked route's writes for the demo user."""
        if request.method in {"GET", "HEAD", "OPTIONS"}:
            return None
        if not getattr(getattr(request, "user", None), "is_demo", False):
            return None
        match = request.resolver_match
        if match is None or match.url_name not in self.BLOCKED_ROUTES:
            return None
        if request.headers.get("HX-Request"):
            response = HttpResponse(status=HTTPStatus.FORBIDDEN)
            response["HX-Trigger"] = json.dumps(
                {"showToast": {"message": self.MESSAGE, "type": "error"}},
            )
            return response
        messages.error(request, self.MESSAGE)
        return redirect(request.path)


class ManualTitleAccessMiddleware:
    """Answer 404 when a page or form addresses someone else's manual title.

    Every route that names a title in its URL, or posts one as a source and an
    id, is covered here, so a new route is private without opting in. Ids inside
    other request bodies are checked where they are read
    (``app.services.manual_access``). API requests are only authenticated inside
    the view, so ``api.authentication.CanOpenManualTitle`` asks there.
    """

    def __init__(self, get_response):
        """Initialize the middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Pass the request through; the check needs the resolved route."""
        return self.get_response(request)

    def process_view(self, request, view_func, _view_args, view_kwargs):
        """Raise the same 404 for a private title and an unknown one."""
        # Webhooks and the API read their own raw body and credentials.
        if getattr(view_func, "csrf_exempt", False):
            return
        from app.services.manual_access import address_is_hidden

        user = getattr(request, "user", None)
        if address_is_hidden(user, view_kwargs) or (
            request.method == "POST"
            and request.POST.get("source") == Sources.MANUAL.value
            and address_is_hidden(
                user,
                {
                    name: request.POST.get(name)
                    for name in (
                        "source", "media_type", "media_id", "season_number", "episode_number",
                    )
                },
            )
        ):
            msg = "Title not found."
            raise Http404(msg)
