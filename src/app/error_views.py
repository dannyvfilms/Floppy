import traceback
from http import HTTPStatus
from urllib.parse import urlparse

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import redirect_to_login
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST


def format_exception_traceback(exception: BaseException | None) -> str:
    """Return a formatted traceback for an exception."""
    if exception is None:
        return "Traceback unavailable."

    exception_traceback = getattr(exception, "__traceback__", None)
    if exception_traceback is None:
        return f"{exception.__class__.__name__}: {exception}"

    return "".join(
        traceback.format_exception(
            type(exception),
            exception,
            exception_traceback,
        ),
    ).strip()


def _display_value(value: object, default: str = "-") -> str:
    """Return a safe, printable string for diagnostics."""
    if value is None:
        return default
    if isinstance(value, str) and not value:
        return default
    return str(value)


def _safe_request_value(
    request: HttpRequest,
    attr_name: str,
    default: str = "-",
) -> str:
    """Read a request attribute or bound method without raising."""
    try:
        value = getattr(request, attr_name)
        if callable(value):
            value = value()
    except Exception:
        return default
    return _display_value(value, default=default)


def build_error_report(
    request: HttpRequest,
    status_code: int,
    title: str,
    *,
    error_message: str | None = None,
    exception: BaseException | None = None,
    traceback_text: str | None = None,
    extra_lines: list[str] | None = None,
) -> str:
    """Build a copyable diagnostic report for an error page."""
    user = getattr(request, "user", None)
    is_authenticated = bool(getattr(user, "is_authenticated", False))
    session = getattr(request, "session", None)
    session_key = getattr(session, "session_key", None)
    meta = getattr(request, "META", {})

    report_lines = [f"Error: {status_code} {title}"]

    if error_message:
        report_lines.append(f"Message: {error_message}")

    if extra_lines:
        report_lines.extend(line for line in extra_lines if line)

    report_lines.extend(
        [
            f"Time (server): {timezone.now().isoformat()}",
            f"Method: {_display_value(getattr(request, 'method', None))}",
            f"Path: {_display_value(getattr(request, 'path', None))}",
            f"Full path: {_safe_request_value(request, 'get_full_path')}",
            f"URL: {_safe_request_value(request, 'build_absolute_uri')}",
            f"Host: {_safe_request_value(request, 'get_host')}",
            f"Scheme: {_display_value(getattr(request, 'scheme', None))}",
            (
                f"User: {_display_value(getattr(user, 'username', None), 'anonymous')}"
                if is_authenticated
                else "User: anonymous"
            ),
            f"Authenticated: {'yes' if is_authenticated else 'no'}",
            f"Session key present: {'yes' if session_key else 'no'}",
            f"Origin: {_display_value(meta.get('HTTP_ORIGIN'))}",
            f"Referer: {_display_value(meta.get('HTTP_REFERER'))}",
            f"User-Agent: {_display_value(meta.get('HTTP_USER_AGENT'))}",
            f"Remote-Addr: {_display_value(meta.get('REMOTE_ADDR'))}",
            f"X-Forwarded-For: {_display_value(meta.get('HTTP_X_FORWARDED_FOR'))}",
            f"X-Forwarded-Proto: {_display_value(meta.get('HTTP_X_FORWARDED_PROTO'))}",
            "",
            "Traceback:",
            traceback_text or format_exception_traceback(exception),
        ],
    )

    return "\n".join(report_lines)


def render_error_page(
    request: HttpRequest,
    template_name: str,
    *,
    status_code: int,
    page_title: str,
    heading: str,
    error_message: str,
    exception: BaseException | None = None,
    traceback_text: str | None = None,
    error_report_id: str | None = None,
    extra_lines: list[str] | None = None,
    extra_context: dict[str, object] | None = None,
    checks: list[str] | None = None,
    support: dict[str, str] | None = None,
    actions: dict[str, str] | None = None,
) -> HttpResponse:
    """Render a custom error page with a copyable traceback panel."""
    context = {
        "error_status_code": status_code,
        "error_page_title": page_title,
        "error_heading": heading,
        "error_message": error_message,
        "error_report_id": error_report_id or f"error-report-{status_code}",
        "error_report_title": "Traceback",
        "error_report_note": (
            "Copy this block when opening a ticket so the traceback and request "
            "details are preserved."
        ),
        "error_report": build_error_report(
            request,
            status_code,
            page_title,
            error_message=error_message,
            exception=exception,
            traceback_text=traceback_text,
            extra_lines=extra_lines,
        ),
    }

    if extra_context:
        context.update(extra_context)

    if support is None and context.get("error_support_text"):
        support = {
            "title": context.get("error_support_title", "Provider note"),
            "body": context["error_support_text"],
            "linkLabel": context.get("error_support_link_label", "Open documentation"),
            "href": context.get("error_support_url", ""),
        }

    if actions is None:
        actions = {"homeHref": reverse("home")}
        if status_code == HTTPStatus.FORBIDDEN:
            actions["loginHref"] = reverse("account_login")
        if status_code in (
            HTTPStatus.INTERNAL_SERVER_ERROR,
            HTTPStatus.SERVICE_UNAVAILABLE,
        ):
            actions["retryHref"] = request.get_full_path()
    actions.setdefault(
        "reportIssueHref",
        "https://github.com/dannyvfilms/Floppy/issues",
    )

    context["error_recovery_props"] = {
        "status": status_code,
        "heading": heading,
        "message": error_message,
        "checks": checks or [],
        "support": support,
        "report": context["error_report"],
        "reportTitle": context["error_report_title"],
        "reportNote": context["error_report_note"],
        "labels": {
            "copy": _("Copy"),
            "copied": _("Copied"),
            "reportIssue": _("Report the issue"),
            "home": _("Back to Home"),
            "login": _("Log In"),
            "retry": _("Try Again"),
            "checks": _("Quick checks"),
            "traceback": _("Traceback"),
        },
        "actions": actions,
    }

    return render(request, template_name, context, status=status_code)


def bad_request(request: HttpRequest, exception: BaseException) -> HttpResponse:
    """Render the custom 400 page."""
    return render_error_page(
        request,
        "400.html",
        status_code=400,
        page_title="Bad Request",
        heading="Bad Request",
        error_message=(
            "The server could not understand the request due to invalid syntax or "
            "missing parameters."
        ),
        exception=exception,
    )


def permission_denied(request: HttpRequest, exception: BaseException) -> HttpResponse:
    """Render the custom 403 page."""
    return render_error_page(
        request,
        "403.html",
        status_code=403,
        page_title="Forbidden",
        heading="Access Forbidden",
        error_message=(
            "You don't have permission to access this resource. Please log in or "
            "contact an administrator."
        ),
        exception=exception,
        checks=[
            _("Confirm you're logged in and your session hasn't expired."),
            _("Reload the page and try again."),
            _(
                "If you're using a PWA, open the site in Safari once to refresh "
                "cookies."
            ),
        ],
    )


def page_not_found(request: HttpRequest, exception: BaseException) -> HttpResponse:
    """Render the custom 404 page."""
    return render_error_page(
        request,
        "404.html",
        status_code=404,
        page_title="Page Not Found",
        heading="Page Not Found",
        error_message="The page you are looking for doesn't exist or has been moved.",
        exception=exception,
    )


def server_error(request: HttpRequest) -> HttpResponse:
    """Render the custom 500 page."""
    exception = getattr(request, "_floppy_captured_exception", None)
    traceback_text = getattr(request, "_floppy_captured_traceback", None)
    return render_error_page(
        request,
        "500.html",
        status_code=500,
        page_title="Server Error",
        heading="Something Went Wrong",
        error_message="We're sorry, but there was an error processing your request.",
        exception=exception,
        traceback_text=traceback_text,
    )


def _is_entrance_url(path: str) -> bool:
    """Return whether a path is a login/signup page.

    Redirecting a CSRF failure to one of these produces an infinite loop.
    """
    entrance_paths = set()
    for name in ("account_login", "account_signup"):
        try:
            entrance_paths.add(reverse(name))
        except NoReverseMatch:  # pragma: no cover - both names are always wired
            continue
    return path in entrance_paths


def _safe_return_url(request: HttpRequest) -> str:
    """Return a same-host URL to send the user back to, falling back to home."""
    referer = request.META.get("HTTP_REFERER")
    if referer and url_has_allowed_host_and_scheme(
        url=referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return referer
    return reverse("home")


@require_POST
@csrf_exempt
@login_not_required
def retry_startup_check(request: HttpRequest) -> HttpResponse:
    """Handle a stale SQLite recovery-page retry after Floppy has resumed.

    The recovery server owns this endpoint while Django is offline. If a
    browser submits its page after Django is serving again, no startup action
    remains to perform; return the user to the page that opened recovery
    instead of rendering a misleading 404.
    """
    messages.info(
        request,
        gettext("Floppy has already resumed; the startup check no longer needs a retry."),
    )
    return redirect(_safe_return_url(request))


def csrf_failure(
    request: HttpRequest,
    reason: str = "",
    template_name: str = "403_csrf.html",
) -> HttpResponse:
    """Handle CSRF failures by redirecting instead of showing a dead end.

    A CSRF failure doesn't necessarily mean the session is invalid - the CSRF
    cookie and session have independent lifetimes, so a stale/missing CSRF
    token can happen while the user is still logged in. Only send the user to
    the login page when they're genuinely unauthenticated; otherwise bounce
    them back to where they were with a fresh CSRF token on reload.
    """
    user = getattr(request, "user", None)
    if user is not None:
        return_url = _safe_return_url(request)
        if not user.is_authenticated:
            # Never bounce an unauthenticated user to a page that is itself an
            # entrance page: the login POST would fail CSRF again and land back
            # on the same form with no explanation, looping forever (#386).
            if not _is_entrance_url(request.path) and not _is_entrance_url(
                urlparse(return_url).path,
            ):
                return redirect_to_login(return_url)
        else:
            messages.info(
                request,
                gettext("That action needed a quick refresh - please try again."),
            )
            return redirect(return_url)

    return render_error_page(
        request,
        template_name,
        status_code=403,
        page_title="Forbidden",
        heading="Access Forbidden",
        error_message=(
            "CSRF verification failed for this request. This usually means the CSRF "
            "cookie was missing, expired, or didn't match the form token. If "
            "Floppy is behind an HTTPS reverse proxy, set the CSRF (or URLS) "
            "environment variable to the address you use to reach it, and set "
            "USE_X_FORWARDED=true."
        ),
        traceback_text=(
            "Traceback unavailable. Django rejected the request during CSRF "
            "validation before a view exception was raised."
        ),
        error_report_id="error-report-403-csrf",
        extra_lines=[
            "Type: CSRF verification failed",
            f"Reason: {reason or '(no reason provided)'}",
            (
                "CSRF cookie present: "
                f"{'yes' if getattr(request, 'COOKIES', {}).get('csrftoken') else 'no'}"
            ),
        ],
        extra_context={"reason": reason},
        checks=[
            *([_("CSRF reason: %(reason)s") % {"reason": reason}] if reason else []),
            _("Reload the page and try again."),
            _(
                "If you're using the iOS PWA, open the site in Safari once to "
                "refresh cookies."
            ),
            _(
                "Confirm cookies are allowed and you're not switching between "
                "http/https or domains."
            ),
            _(
                "Admins: verify CSRF_TRUSTED_ORIGINS and URLS match the domain "
                "you're using."
            ),
        ],
        support={
            "title": _("Using a Reverse Proxy?"),
            "body": _(
                "If you're accessing Floppy through a reverse proxy, you need to "
                "set the URLS environment variable to your application URL. For "
                "example, https://floppy.mydomain.com."
            ),
            "linkLabel": "",
            "href": "",
        },
    )
