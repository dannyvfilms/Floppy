import base64
import json
import logging
import uuid
from datetime import timedelta
from io import BytesIO
from itertools import batched
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from allauth.account.views import SignupView
from allauth.core import ratelimit
from allauth.socialaccount.adapter import get_adapter as get_socialaccount_adapter
from allauth.socialaccount.views import SignupView as SocialSignupView
from celery import states
from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout, update_session_auth_hash
from django.contrib.auth.decorators import login_not_required, login_required
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import filesizeformat, pluralize
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.formats import date_format
from django.utils.timesince import timesince
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_celery_beat.models import PeriodicTask
from django_celery_results.models import TaskResult

from api import scopes as api_scopes
from app import (
    backup_status,
    cache_utils,
    history_cache,
    image_cache,
    local_archive,
    signals,
    statistics_cache,
)
from app import helpers as app_helpers
from app.credit_ages import age_label
from app.discover.feeds import get_external_row_definitions
from app.discover.registry import DISCOVER_MEDIA_TYPES
from app.helpers import wants_json as _wants_json
from app.icon_specs import icon_spec
from app.log_safety import exception_summary
from app.models import (
    Album,
    AlbumTracker,
    Artist,
    ArtistTracker,
    Item,
    MediaTypes,
    Music,
    MusicReleasePreference,
    Status,
    Tag,
)
from app.providers import credentials, tmdb
from app.signals import bulk_media_delete
from app.templatetags import app_tags
from config import run_state
from integrations import (
    exports,
    mal_sync,
    pending_auth,
    plex,
    seerr_api,
    stremio_catalog,
    tasks,
)
from integrations.imports import plex as plex_import
from integrations.imports import psn as psn_import
from integrations.imports import trakt as trakt_imports
from integrations.imports.helpers import periodic_task_user_kwargs
from integrations.models import (
    DEFAULT_INTEGRATION_SCOPES,
    CatalogGrant,
    ExternalReference,
    ExternalReferenceReviewStatus,
    ImportRun,
    IntegrationToken,
    LastFMAccount,
    PlexAccount,
    PlexWebhookShare,
)
from integrations.plex_watchlist import WATCHLIST_TASK_NAME
from users import appearance as appearance_config
from users import cache_management, helpers, rating_scales, release_notes
from users.advanced_props import about_props as build_about_props
from users.advanced_props import advanced_props as build_advanced_props
from users.advanced_props import server_port_props as build_server_port_props
from users.forms import (
    AuthenticatorSetupForm,
    NotificationSettingsForm,
    PasswordChangeForm,
    PasswordRecoveryForm,
    RegenerateRecoveryCodesForm,
    UserUpdateForm,
)
from users.home_screen import (
    HomeScreenValidationError,
    build_home_page_groups,
    get_home_configurable_media_types,
    save_home_screen_configuration,
    search_home_screen_lists,
    serialize_settings_editor,
    serialize_settings_filter_fields,
    settings_editor_labels,
    toggle_home_row_direction,
)
from users.media_type_chips import (
    HOME_MEDIA_TYPE_CHIP_STYLES,
    HOME_MEDIA_TYPE_CHIP_TYPES,
    default_media_type_chip_color,
    normalize_media_type_chip_colors,
)
from users.models import (
    HISTORY_VIEW_TYPE,
    DateFormatChoices,
    DurationFormatChoices,
    GameLoggingStyleChoices,
    ImportFrequencyChoices,
    ImportModeChoices,
    LogoStyleChoices,
    MediaStatusChoices,
    MobileGridLayoutChoices,
    PlannedHomeDisplayChoices,
    RatingScaleChoices,
    SavedView,
    SessionDurationChoices,
    ThemeChoices,
    TimeFormatChoices,
    TitleDisplayPreferenceChoices,
    TopTalentSortChoices,
    UiLanguageChoices,
    User,
    WeekStartDayChoices,
)

logger = logging.getLogger(__name__)

# Carries a freshly minted token secret across the create redirect, so a refresh
# cannot mint a second token. The session backend is ``cached_db``, so the secret
# does sit in the cache and session table for that one request cycle; it is
# popped on the next render and the database only ever holds the digest.
NEW_TOKEN_SESSION_KEY = "new_integration_token"  # noqa: S105 - session key, not a secret
MAX_TOKEN_NAME_LENGTH = 255


class CustomSignupView(SignupView):
    """Local signup view that re-renders the form on a save-time username conflict."""

    def form_valid(self, form):
        """Catch a race-condition ValidationError instead of letting it 500."""
        try:
            response = super().form_valid(form)
        except ValidationError as exc:
            form.add_error("username", exc)
            return self.form_invalid(form)
        if _wants_native_json(self.request):
            if not getattr(self, "user", None):
                return JsonResponse(
                    {
                        "ok": False,
                        "message": "Could not create the account.",
                        "errors": {},
                    },
                    status=400,
                )
            return JsonResponse(
                {"ok": True, "user": {"username": self.user.username}}
            )
        return response

    def form_invalid(self, form):
        """Return field errors as JSON for the native client, HTML otherwise."""
        if _wants_native_json(self.request):
            errors = _form_error_payload(form)
            return JsonResponse(
                {
                    "ok": False,
                    "message": _first_error_message(
                        errors, "Check the details and try again."
                    ),
                    "errors": errors,
                },
                status=400,
            )
        return super().form_invalid(form)

    def get_success_url(self):
        """Send a newly created account into guided setup instead of Home."""
        return reverse("onboarding_media_types")


class CustomSocialSignupView(SocialSignupView):
    """OIDC/social signup view with the same save-time conflict handling."""

    def form_valid(self, form):
        """Catch a race-condition ValidationError instead of letting it 500."""
        try:
            return super().form_valid(form)
        except ValidationError as exc:
            form.add_error("username", exc)
            return self.form_invalid(form)

    def get_success_url(self):
        """Send a newly created account into guided setup instead of Home."""
        return reverse("onboarding_media_types")


DEFAULT_AUTO_PAUSE_WEEKS = 16
AUTO_PAUSE_MEDIA_TYPES = [
    MediaTypes.GAME.value,
    MediaTypes.BOARDGAME.value,
    MediaTypes.MOVIE.value,
    MediaTypes.SEASON.value,
    MediaTypes.ANIME.value,
    MediaTypes.MANGA.value,
    MediaTypes.BOOK.value,
    MediaTypes.COMIC.value,
    MediaTypes.COMIC_ISSUE.value,
]
SIDEBAR_MEDIA_TYPES = [
    mt.value
    for mt in MediaTypes
    if mt.value not in (MediaTypes.EPISODE.value, MediaTypes.COMIC_ISSUE.value)
]
DELETABLE_MEDIA_TYPES = tuple(
    mt.value for mt in MediaTypes if mt.value != MediaTypes.EPISODE.value
)


def _normalize_auto_pause_rules(
    raw_rules: str, allowed_libraries: list[str]
) -> list[dict]:
    """Validate and normalize submitted auto-pause rules."""
    try:
        parsed_rules = json.loads(raw_rules or "[]")
    except (TypeError, ValueError):
        parsed_rules = []

    if not isinstance(parsed_rules, list):
        return []

    normalized_rules: list[dict] = []
    allowed_set = set(allowed_libraries)
    allowed_set.add("all")

    for entry in parsed_rules:
        if not isinstance(entry, dict):
            continue

        library = entry.get("library")
        if library not in allowed_set:
            continue

        weeks = entry.get("weeks", DEFAULT_AUTO_PAUSE_WEEKS)
        try:
            weeks_val = int(weeks)
        except (TypeError, ValueError):
            weeks_val = DEFAULT_AUTO_PAUSE_WEEKS

        weeks_val = max(1, weeks_val)

        normalized_entry = {
            "library": library,
            "weeks": weeks_val,
        }

        existing_index = next(
            (
                index
                for index, rule in enumerate(normalized_rules)
                if rule["library"] == library
            ),
            None,
        )

        if existing_index is not None:
            normalized_rules[existing_index] = normalized_entry
        else:
            normalized_rules.append(normalized_entry)

    return normalized_rules


def _should_refresh_plex_sections(account: PlexAccount) -> bool:
    """Return True if cached Plex sections should be refreshed."""
    if not account.sections_refreshed_at:
        return True

    expiry = account.sections_refreshed_at + timezone.timedelta(
        hours=settings.PLEX_SECTIONS_TTL_HOURS,
    )
    return timezone.now() >= expiry


def _get_stored_plex_account(user):
    """Return the user's stored Plex account when it has a token."""
    plex_account = getattr(user, "plex_account", None)
    if plex_account and not plex_account.plex_token:
        return None
    return plex_account


def _get_import_data_user(user):
    """Load the Import Data page's account relations in a single query."""
    return (
        user._meta.model.objects.select_related(
            "plex_account",
            "audiobookshelf_account",
            "kavita_account",
            "komga_account",
            "pocketcasts_account",
            "lastfm_account",
            "koito_account",
            "tautulli_account",
            "youtube_account",
            "mal_account",
        )
        .prefetch_related(
            "radarr_instances",
            "sonarr_instances",
            "mylar_instances",
            "kapowarr_instances",
        )
        .get(pk=user.pk)
    )


def _refresh_cached_plex_sections(
    account: PlexAccount,
) -> tuple[list[dict], str | None]:
    """Refresh and persist Plex library sections when the cache is stale."""
    cached_sections = account.sections or []
    needs_refresh = _should_refresh_plex_sections(account) or not cached_sections

    if not needs_refresh:
        return cached_sections, None

    try:
        account.store_sections(plex.list_sections(account.plex_token))
    except plex.PlexAuthError:
        return cached_sections, "Plex token expired or revoked. Please reconnect."
    except Exception as exc:
        logger.warning("Plex section refresh failed: %s", exception_summary(exc))
        return cached_sections, "Could not refresh Plex libraries."

    return account.sections or [], None


def _build_qr_data_uri(provisioning_uri: str) -> str:
    """Return a base64 PNG data URI for an authenticator provisioning URI."""
    if not provisioning_uri:
        return ""

    # Imported here, not at module scope: qrcode pulls in Pillow, so importing
    # it at module scope keeps a C extension resident in every web process for
    # the sake of one authenticator screen.
    try:
        import qrcode
    except ModuleNotFoundError:  # pragma: no cover - optional dependency guard
        logger.warning(
            "qrcode package is unavailable; skipping authenticator QR rendering"
        )
        return ""

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(provisioning_uri)
    qr.make(fit=True)

    qr_image = qr.make_image(fill_color="black", back_color="white")
    output = BytesIO()
    qr_image.save(output, format="PNG")
    encoded_png = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded_png}"


def _wants_native_json(request):
    """Return True for the authenticated native client's explicit JSON contract."""
    return request.headers.get("X-Floppy-Client") == "native"


def _form_error_payload(form):
    """Serialize Django form errors without exposing submitted values."""
    return {
        ("non_field_errors" if field == "__all__" else field): [
            str(message) for message in messages
        ]
        for field, messages in form.errors.items()
    }


def _first_error_message(errors, default):
    for field_messages in errors.values():
        if field_messages:
            return str(field_messages[0])
    return default


def _social_providers(request):
    """Return the configured social providers and their server-owned login URLs."""
    try:
        providers = get_socialaccount_adapter().list_providers(request)
    except Exception:
        logger.exception("Could not list social providers for the native client")
        return []
    result = []
    for provider in providers:
        try:
            login_url = provider.get_login_url(request, process="login")
        except Exception:
            login_url = ""
        result.append(
            {
                "id": provider.id,
                "name": provider.name,
                "loginUrl": login_url,
            }
        )
    return result


def _native_account_payload(
    request, context, *, ok=True, message="", tone="info", errors=None
):
    """Build the account-security state the native client renders.

    The payload never includes a submitted password. The TOTP secret and QR
    are only present while setup is pending, because the account screen has to
    show them exactly once; callers must keep them in memory.
    """
    user = request.user
    return {
        "ok": ok,
        "message": message,
        "tone": tone,
        "errors": errors or {},
        "user": {
            "username": user.username,
            "isDemo": user.is_demo,
            "isLastSuperuser": context["is_last_superuser"],
            "hasUsablePassword": user.has_usable_password(),
            "isSuperuser": user.is_superuser,
        },
        "authenticator": {
            "configured": user.has_authenticator_configured,
            "setup": context["show_authenticator_setup"],
            "secret": context["authenticator_secret"],
            "provisioningUri": context["authenticator_uri"],
            "qrDataUri": context["authenticator_qr_data_uri"],
            "unusedRecoveryCodes": context["unused_recovery_code_count"],
        },
        "freshRecoveryCodes": context["fresh_recovery_codes"] or [],
        "providers": _social_providers(request),
        "connectionsUrl": request.build_absolute_uri(
            reverse("socialaccount_connections")
        ),
        "deviceUrl": request.build_absolute_uri(reverse("oauth_device")),
    }


@login_not_required
@require_GET
def auth_config(request):
    """Public auth capabilities and redirect intents for the native client."""
    return JsonResponse(
        {
            "registrationEnabled": bool(settings.REGISTRATION),
            "socialOnly": bool(settings.SOCIALACCOUNT_ONLY),
            "firstRun": helpers.is_first_run(),
            "providers": _social_providers(request),
            "connectionsUrl": request.build_absolute_uri(
                reverse("socialaccount_connections")
            ),
            "deviceUrl": request.build_absolute_uri(reverse("oauth_device")),
        }
    )


def _last_active_superuser(user):
    """Return True when ``user`` is the only active superuser left."""
    return (
        user.is_superuser
        and not User.objects.filter(is_superuser=True, is_active=True)
        .exclude(pk=user.pk)
        .exists()
    )


def _delete_own_account(request, native=False):
    """Permanently delete the signed-in user after re-checking their identity."""
    user = request.user

    def refuse(message, *, status=400):
        if native:
            return JsonResponse(
                {"ok": False, "message": message, "tone": "error", "errors": {}},
                status=status,
            )
        messages.error(request, message)
        return redirect("account")

    if user.is_demo:
        return refuse("This section is view-only for demo accounts.")
    limited = ratelimit.consume_or_429(request, action="reauthenticate")
    if limited is not None:
        if native:
            return JsonResponse(
                {
                    "ok": False,
                    "message": "Too many attempts. Wait a moment and try again.",
                    "tone": "error",
                    "errors": {},
                },
                status=limited.status_code,
            )
        return limited
    if _last_active_superuser(user):
        return refuse(
            "You are the only superuser. Promote another account before deleting this one."
        )
    if request.POST.get("confirm_delete") != "on":
        return refuse("Tick the box to confirm.")

    # Accounts without a usable password (third-party sign-in) confirm by
    # typing their username instead.
    if user.has_usable_password():
        confirmed = user.check_password(request.POST.get("current_password", ""))
        error = "That password is not correct."
    else:
        confirmed = request.POST.get("confirm_username", "") == user.username
        error = "Type your username exactly to confirm."
    if not confirmed:
        logger.warning("Failed account deletion confirmation for user: %s", user.pk)
        return refuse(error)

    user_id = user.pk
    username = user.username
    # Scheduled syncs and imports hold only the user's id, so the cascade
    # delete would leave them behind to fail on every run.
    with transaction.atomic(), signals.deleting_account():
        PeriodicTask.objects.filter(**periodic_task_user_kwargs(user_id)).delete()
        user.delete()
    logout(request)
    logger.info("Account deleted by its owner: %s (id %s)", username, user_id)
    message = "Your account and all its data have been deleted."
    if native:
        return JsonResponse(
            {"ok": True, "deleted": True, "message": message, "tone": "success"}
        )
    messages.success(request, message)
    return redirect("account_login")


@require_http_methods(["GET", "POST"])
def account(request):
    """Update the user's account and account security settings."""
    native = _wants_native_json(request)
    user_form = UserUpdateForm(instance=request.user)
    password_form = PasswordChangeForm(user=request.user)
    authenticator_form = AuthenticatorSetupForm(user=request.user)
    recovery_codes_form = RegenerateRecoveryCodesForm(user=request.user)
    fresh_recovery_codes = None
    show_authenticator_setup = not request.user.has_authenticator_configured

    def account_context():
        authenticator_secret = ""
        authenticator_uri = ""
        authenticator_qr_data_uri = ""
        if show_authenticator_setup and getattr(request, "account_credentials_allowed", True):
            authenticator_secret = request.user.get_or_create_authenticator_secret()
            authenticator_uri = request.user.build_totp_uri()
            authenticator_qr_data_uri = _build_qr_data_uri(authenticator_uri)
        return {
            "user_form": user_form,
            "password_form": password_form,
            "authenticator_form": authenticator_form,
            "recovery_codes_form": recovery_codes_form,
            "authenticator_secret": authenticator_secret,
            "authenticator_uri": authenticator_uri,
            "authenticator_qr_data_uri": authenticator_qr_data_uri,
            "show_authenticator_setup": show_authenticator_setup,
            "unused_recovery_code_count": request.user.recovery_codes.filter(
                used_at__isnull=True
            ).count(),
            "fresh_recovery_codes": fresh_recovery_codes,
            "is_last_superuser": _last_active_superuser(request.user),
        }

    def native_response(
        *, ok=True, message="", tone="info", errors=None, status=200
    ):
        return JsonResponse(
            _native_account_payload(
                request,
                account_context(),
                ok=ok,
                message=message,
                tone=tone,
                errors=errors,
            ),
            status=status,
        )

    def native_refusal(message, errors=None):
        return native_response(
            ok=False, message=message, tone="error", errors=errors, status=400
        )

    if request.method == "POST":
        action = request.POST.get("action", "")

        if action in {
            "enable_authenticator",
            "start_authenticator_setup",
            "disable_authenticator",
            "regenerate_recovery_codes",
        }:
            # The demo password is public: an authenticator attached to it
            # would let one visitor reset the password for everyone else.
            if request.user.is_demo:
                message = "This section is view-only for demo accounts."
                if native:
                    return native_refusal(message)
                messages.error(request, message)
                return redirect("account")
            limited = ratelimit.consume_or_429(request, action="reauthenticate")
            if limited is not None:
                if native:
                    return native_refusal(
                        "Too many attempts. Wait a moment and try again."
                    )
                return limited
            if action != "regenerate_recovery_codes":
                confirmation = RegenerateRecoveryCodesForm(
                    request.POST, user=request.user
                )
                if not confirmation.is_valid():
                    message = (
                        "Enter your current password to change authenticator recovery."
                    )
                    if native:
                        return native_refusal(
                            message, _form_error_payload(confirmation)
                        )
                    messages.error(request, message)
                    return redirect("account")

        if action == "delete_account":
            return _delete_own_account(request, native=native)

        if "username" in request.POST:
            user_form = UserUpdateForm(request.POST, instance=request.user)

            if user_form.is_valid():
                user_form.save()
                message = "Your username has been updated!"
                logger.info(
                    "Successful username change for user: %s", request.user.username
                )
                if native:
                    return native_response(message=message, tone="success")
                messages.success(request, message)
                return redirect("account")

            logger.warning(
                "Failed username change for user: %s - %s",
                request.user.username,
                list(user_form.errors.keys()),
            )

        elif any(
            key in request.POST
            for key in ["old_password", "new_password1", "new_password2"]
        ):
            password_form = PasswordChangeForm(user=request.user, data=request.POST)

            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                message = "Your password has been updated!"
                logger.info(
                    "Successful password change for user: %s", request.user.username
                )
                if native:
                    return native_response(message=message, tone="success")
                messages.success(request, message)
                return redirect("account")

            logger.warning(
                "Failed password change for user: %s - %s",
                request.user.username,
                list(password_form.errors.keys()),
            )

        elif action == "enable_authenticator":
            show_authenticator_setup = True
            authenticator_form = AuthenticatorSetupForm(request.POST, user=request.user)
            if authenticator_form.is_valid():
                request.user.authenticator_enabled = True
                request.user.authenticator_confirmed_at = timezone.now()
                request.user.save(
                    update_fields=[
                        "authenticator_enabled",
                        "authenticator_confirmed_at",
                    ]
                )
                fresh_recovery_codes = request.user.generate_recovery_codes()
                show_authenticator_setup = False
                message = (
                    "Authenticator app enabled. Save your recovery codes now. "
                    "If you lose both, you cannot self-recover."
                )
                if native:
                    return native_response(message=message, tone="success")
                messages.success(request, message)
            elif native:
                return native_refusal(
                    "Check the authenticator code and try again.",
                    _form_error_payload(authenticator_form),
                )

        elif action == "start_authenticator_setup":
            request.user.authenticator_enabled = False
            request.user.authenticator_secret = ""
            request.user.authenticator_confirmed_at = None
            request.user.save(
                update_fields=[
                    "authenticator_enabled",
                    "authenticator_secret",
                    "authenticator_confirmed_at",
                ],
            )
            show_authenticator_setup = True
            message = (
                "Scan and verify a code from your new authenticator app to finish setup."
            )
            if native:
                return native_response(message=message, tone="info")
            messages.info(request, message)

        elif action == "disable_authenticator":
            request.user.authenticator_enabled = False
            request.user.authenticator_secret = ""
            request.user.authenticator_confirmed_at = None
            request.user.save(
                update_fields=[
                    "authenticator_enabled",
                    "authenticator_secret",
                    "authenticator_confirmed_at",
                ],
            )
            show_authenticator_setup = True
            message = "Authenticator app deactivated."
            if native:
                return native_response(message=message, tone="warning")
            messages.warning(request, message)

        elif action == "regenerate_recovery_codes":
            recovery_codes_form = RegenerateRecoveryCodesForm(
                request.POST, user=request.user
            )
            if recovery_codes_form.is_valid():
                fresh_recovery_codes = request.user.generate_recovery_codes()
                message = "Recovery codes regenerated. Store them securely now."
                if native:
                    return native_response(message=message, tone="success")
                messages.success(request, message)
            elif native:
                return native_refusal(
                    "Current password is incorrect.",
                    _form_error_payload(recovery_codes_form),
                )

    context = account_context()
    if native:
        errors = {}
        for form in (
            user_form,
            password_form,
            authenticator_form,
            recovery_codes_form,
        ):
            if form.is_bound and form.errors:
                errors.update(_form_error_payload(form))
        message = (
            _first_error_message(errors, "Check the details and try again.")
            if errors
            else ""
        )
        return native_response(
            ok=not errors,
            message=message,
            tone="error" if errors else "info",
            errors=errors,
            status=400 if errors else 200,
        )
    return render(request, "users/account.html", context)


@login_not_required
@require_http_methods(["GET", "POST"])
def password_recover(request):
    """Recover password using recovery code and optional authenticator app code."""
    native = _wants_native_json(request)
    form = PasswordRecoveryForm()

    if request.method == "POST":
        # This custom flow does not pass through allauth's reset view. Apply
        # its per-IP and per-account limits before checking short TOTP codes.
        limited = ratelimit.consume_or_429(
            request,
            action="reset_password",
            key=request.POST.get("username", "").strip().casefold(),
        )
        if limited is not None:
            if native:
                return JsonResponse(
                    {
                        "ok": False,
                        "message": "Too many attempts. Wait a moment and try again.",
                        "errors": {},
                    },
                    status=limited.status_code,
                )
            return limited
        form = PasswordRecoveryForm(request.POST)
        if form.is_valid():
            user = form.save()
            logger.info(
                "Successful self-service password recovery for user: %s", user.username
            )
            if native:
                return JsonResponse({"ok": True})
            messages.success(
                request, "Password updated. Sign in with your new password."
            )
            return redirect("account_login")

        logger.warning("Failed self-service password recovery attempt")
        if native:
            errors = _form_error_payload(form)
            return JsonResponse(
                {
                    "ok": False,
                    "message": _first_error_message(
                        errors, "Unable to verify recovery details."
                    ),
                    "errors": errors,
                },
                status=400,
            )

    return render(request, "users/password_recover.html", {"form": form})


@require_http_methods(["GET", "POST"])
def notifications(request):
    """Render the notifications settings page."""
    if request.method == "POST":
        form = NotificationSettingsForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Notification settings updated successfully!")
        else:
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, f"{error}")

        return redirect("notifications")

    form = NotificationSettingsForm(instance=request.user)

    return render(
        request,
        "users/notifications.html",
        {
            "form": form,
        },
    )


@require_GET
def rss_settings(request):
    """Render the RSS settings page for external-metadata Discover row feeds."""
    media_types = [
        {
            "value": media_type,
            "label": gettext(MediaTypes(media_type).label),
            "rows": [
                {"key": row.key, "title": gettext(row.title)}
                for row in get_external_row_definitions(media_type)
            ],
        }
        for media_type in DISCOVER_MEDIA_TYPES
    ]

    # Build the feed URL with reverse() (so it stays correct if the route ever
    # changes), then swap the real values for placeholders the template's JS fills in.
    placeholder_media_type = DISCOVER_MEDIA_TYPES[0]
    placeholder_row_key = "trending_right_now"
    feed_url_template = request.build_absolute_uri(
        reverse(
            "discover_row_feed",
            kwargs={
                "token": request.user.token,
                "media_type": placeholder_media_type,
                "row_key": placeholder_row_key,
            },
        ),
    )
    feed_url_template = feed_url_template.replace(
        f"/{placeholder_media_type}/",
        "/MEDIA_TYPE_PLACEHOLDER/",
    ).replace(f"{placeholder_row_key}.xml", "ROW_KEY_PLACEHOLDER.xml")

    return render(
        request,
        "users/rss.html",
        {
            "media_types": media_types,
            "feed_url_template": feed_url_template,
        },
    )


@require_GET
def search_items(request):
    """Search for items to exclude from notifications."""
    query = request.GET.get("q", "").strip()

    if not query or len(query) <= 1:
        return render(
            request,
            "users/components/search_results.html",
        )

    # Search for items that match the query
    items = (
        Item.objects.filter(
            Q(title__folded__contains=query),
        )
        .exclude(
            id__in=request.user.notification_excluded_items.values_list(
                "id",
                flat=True,
            ),
        )
        .distinct()[:10]
    )

    return render(
        request,
        "users/components/search_results.html",
        {"items": items, "query": query},
    )


@require_POST
def exclude_item(request):
    """Exclude an item from notifications."""
    item_id = request.POST["item_id"]
    item = get_object_or_404(Item, id=item_id)
    request.user.notification_excluded_items.add(item)

    # Return the updated excluded items list
    excluded_items = request.user.notification_excluded_items.all()

    return render(
        request,
        "users/components/excluded_items.html",
        {"excluded_items": excluded_items},
    )


@require_POST
def include_item(request):
    """Remove an item from the exclusion list."""
    item_id = request.POST["item_id"]
    item = get_object_or_404(Item, id=item_id)
    request.user.notification_excluded_items.remove(item)

    # Return the updated excluded items list
    excluded_items = request.user.notification_excluded_items.all()

    return render(
        request,
        "users/components/excluded_items.html",
        {"excluded_items": excluded_items},
    )


@require_GET
def test_notification(request):
    """Send a test notification to the user."""
    # Imported here, not at module scope: apprise loads its whole notification
    # plugin registry on import, and that cost lands in every long-lived
    # process that merely imports this module.
    import apprise

    try:
        # Create Apprise instance
        apobj = apprise.Apprise()

        # Add all notification URLs
        notification_urls = [
            url.strip()
            for url in request.user.notification_urls.splitlines()
            if url.strip()
        ]
        if not notification_urls:
            messages.error(request, "No notification URLs configured.")
            return redirect("notifications")

        for url in notification_urls:
            apobj.add(url)

        # Send test notification
        result = apobj.notify(
            title="Floppy Test Notification",
            body=(
                "<p>This is a test notification from Floppy.</p>"
                "<p>If you're seeing this, "
                "your notifications are working correctly!</p>"
            ),
            body_format=apprise.NotifyFormat.HTML,
        )

        if result:
            messages.success(request, "Test notification sent successfully!")
        else:
            messages.error(request, "Failed to send test notification.")
    except Exception:
        logger.exception("Error sending notification")

    return redirect("notifications")


def apply_media_type_preferences(
    user, selected_media_types, submitted_order, media_types=None
):
    """Apply media-type enabled/order preferences onto ``user``.

    Shared by the Sidebar settings page and the setup wizard's "choose what
    to track" step so both persist through the exact same rules. Mutates
    ``user`` in place and returns the list of changed field names, ready to
    pass to ``user.save(update_fields=...)``.

    ``media_types`` defaults to every sidebar-eligible type; pass a smaller
    list (e.g. the wizard omitting TV Seasons) to leave types outside it
    untouched rather than treating their absence from ``selected_media_types``
    as "turn this off".
    """
    media_types = media_types if media_types is not None else SIDEBAR_MEDIA_TYPES
    fields_to_update = []

    for media_type in media_types:
        enabled_field = f"{media_type}_enabled"
        is_enabled = media_type in selected_media_types
        current_value = getattr(user, enabled_field, False)
        if current_value != is_enabled:
            setattr(user, enabled_field, is_enabled)
            fields_to_update.append(enabled_field)

    sidebar_media_type_order = list(
        dict.fromkeys(
            media_type for media_type in submitted_order if media_type in media_types
        ),
    )
    sidebar_media_type_order += [
        media_type
        for media_type in media_types
        if media_type not in sidebar_media_type_order
    ]
    if user.sidebar_media_type_order != sidebar_media_type_order:
        user.sidebar_media_type_order = sidebar_media_type_order
        fields_to_update.append("sidebar_media_type_order")

    return fields_to_update


@require_http_methods(["GET", "POST"])
def sidebar(request):
    """Render the sidebar settings page (media type visibility and order)."""
    media_types = SIDEBAR_MEDIA_TYPES

    if request.method == "POST":
        # Prevent demo users from updating preferences
        if request.user.is_demo:
            messages.error(request, "This section is view-only for demo accounts.")
            return redirect("sidebar")

        fields_to_update = []

        show_discover = request.POST.get("show_discover") == "on"
        if request.user.show_discover != show_discover:
            request.user.show_discover = show_discover
            fields_to_update.append("show_discover")

        # Handle media types checkboxes + order
        fields_to_update += apply_media_type_preferences(
            request.user,
            request.POST.getlist("media_types_checkboxes"),
            request.POST.get("sidebar_media_type_order", "").split(","),
        )

        if fields_to_update:
            request.user.save(update_fields=fields_to_update)
            # Mixed Home rows depend on which media types are enabled.
            cache_utils.clear_library_view_caches(request.user.id, cache_utils.HOME_SETTING)
            messages.success(request, "Settings updated successfully.")
        else:
            messages.info(request, "No changes to save.")

        return redirect("sidebar")

    preferred_order = request.user.sidebar_media_type_order or []
    ordered_media_types = [
        media_type for media_type in preferred_order if media_type in media_types
    ]
    context = {
        "media_types": ordered_media_types
        + [
            media_type
            for media_type in media_types
            if media_type not in ordered_media_types
        ],
    }
    return render(request, "users/sidebar.html", context)


@require_http_methods(["GET", "POST"])
def home_screen(request):
    """Render and persist Home screen row settings."""
    if request.method == "POST":
        if request.user.is_demo:
            messages.error(request, "This section is view-only for demo accounts.")
            return redirect("home_screen")

        try:
            save_home_screen_configuration(
                request.user,
                request.POST.get("home_screen_sections", "[]"),
            )
        except HomeScreenValidationError as exc:
            messages.error(request, str(exc))
        else:
            fields_to_update = []
            show_media_type_headers = request.POST.get("show_media_type_headers") == "1"
            if request.user.home_show_media_type_headers != show_media_type_headers:
                request.user.home_show_media_type_headers = show_media_type_headers
                fields_to_update.append("home_show_media_type_headers")

            if request.POST.get("home_media_type_chips_present") is not None:
                chips_enabled = request.POST.get("home_media_type_chips_enabled") == "1"
                chip_style = request.POST.get("home_media_type_chip_style")
                submitted_colors = {
                    media_type: request.POST.get(
                        f"home_media_type_chip_color_{media_type}"
                    )
                    for media_type in HOME_MEDIA_TYPE_CHIP_TYPES
                    if f"home_media_type_chip_color_{media_type}" in request.POST
                }
                chip_colors = normalize_media_type_chip_colors(
                    request.user.home_media_type_chip_colors
                )
                chip_colors.update(normalize_media_type_chip_colors(submitted_colors))

                if request.user.home_media_type_chips_enabled != chips_enabled:
                    request.user.home_media_type_chips_enabled = chips_enabled
                    fields_to_update.append("home_media_type_chips_enabled")
                if (
                    chip_style in HOME_MEDIA_TYPE_CHIP_STYLES
                    and request.user.home_media_type_chip_style != chip_style
                ):
                    request.user.home_media_type_chip_style = chip_style
                    fields_to_update.append("home_media_type_chip_style")
                if request.user.home_media_type_chip_colors != chip_colors:
                    request.user.home_media_type_chip_colors = chip_colors
                    fields_to_update.append("home_media_type_chip_colors")

            if fields_to_update:
                request.user.save(update_fields=fields_to_update)
            messages.success(request, "Home screen updated successfully.")
        return redirect("home_screen")

    editor = serialize_settings_editor(request.user)
    saved_chip_colors = normalize_media_type_chip_colors(
        request.user.home_media_type_chip_colors
    )
    for media_type_entry in editor["media_types"]:
        media_type = media_type_entry["media_type"]
        media_type_entry["media_type_chip_color"] = (
            saved_chip_colors.get(
                media_type,
                default_media_type_chip_color(media_type),
            )
            if media_type in HOME_MEDIA_TYPE_CHIP_TYPES
            else None
        )

    # Resolve lazy translations while the viewer's language is active.
    editor = json.loads(json.dumps(editor, cls=DjangoJSONEncoder))
    # The browser draws the media-type icons from parsed specs, as the API sends them.
    for media_type_entry in editor["media_types"]:
        media_type_entry["icon"] = icon_spec(media_type_entry.pop("icon_svg"))

    context = {
        "home_screen_props": {
            "rows": editor["rows"],
            "mediaTypes": editor["media_types"],
            "showMediaTypeHeaders": request.user.home_show_media_type_headers,
            "mediaTypeChipsEnabled": request.user.home_media_type_chips_enabled,
            "mediaTypeChipStyle": request.user.home_media_type_chip_style,
            "mediaTypeChipStyles": [
                {"value": value, "label": label}
                for value, label in (
                    ("solid", "Solid"),
                    ("soft", "Soft"),
                    ("outline", "Outline"),
                )
            ],
            "listSearchUrl": reverse("home_screen_list_search"),
            "filterFieldsUrl": reverse("home_screen_filter_fields"),
            "labels": settings_editor_labels(),
        },
    }

    return render(request, "users/home_screen.html", context)


@require_GET
def home_screen_list_search(request):
    """Return accessible list suggestions for the Home screen settings page."""
    return JsonResponse(
        {
            "results": search_home_screen_lists(
                request.user,
                request.GET.get("q", ""),
                request.GET.get("media_type", ""),
            ),
        },
    )


@require_GET
def home_screen_filter_fields(request):
    """Return filter field options for one Home Screen settings section.

    Computed on demand rather than eagerly for every section: a full
    smart-rule facet scan per media type is too expensive to run for every
    section on every page load when the UI only shows one section's filters
    at a time.
    """
    media_type = request.GET.get("media_type", "")
    allowed_media_types = get_home_configurable_media_types(request.user)
    if media_type not in allowed_media_types:
        raise Http404
    return JsonResponse(
        {"filter_fields": serialize_settings_filter_fields(request.user, media_type)},
    )


@login_required
@require_POST
def toggle_home_screen_row_direction(request, row_id: int):
    """Flip a Home screen row direction.

    HTMX requests get the row re-rendered in place; plain form posts (no JS)
    fall back to a full redirect back to Home.
    """
    is_htmx = bool(request.headers.get("HX-Request"))

    if request.user.is_demo:
        message = "This section is view-only for demo accounts."
        if is_htmx:
            return _htmx_toast_response(message, status=403)
        messages.error(request, message)
        return redirect("home")

    try:
        toggle_home_row_direction(request.user, row_id)
    except HomeScreenValidationError as exc:
        if is_htmx:
            return _htmx_toast_response(str(exc), status=422)
        messages.error(request, str(exc))
        return redirect("home")

    if not is_htmx:
        return redirect("home")

    home_groups = build_home_page_groups(
        request.user,
        items_limit=14,
        only_row_id=row_id,
        refresh_row_cache=True,
    )
    row = next(
        (
            section_row
            for group in home_groups
            for section_row in group["rows"]
            if section_row["row_id"] == row_id
        ),
        None,
    )
    if row is None:
        return HttpResponse("")
    return render(
        request,
        "app/components/_scrollable_row.html",
        {
            "row": row,
            "user": request.user,
            "MediaTypes": MediaTypes,
            "IMG_NONE": settings.IMG_NONE,
            "rails_mount": True,
        },
    )


def _htmx_toast_response(message: str, *, status: int) -> HttpResponse:
    """Return an empty HTMX response that only triggers an error toast."""
    response = HttpResponse(status=status)
    response["HX-Trigger"] = json.dumps(
        {"showToast": {"message": message, "type": "error"}},
    )
    return response


@login_required
@require_POST
def toggle_obfuscate_episodes(request):
    """Flip the user's obfuscate_episodes setting and return to the referrer."""
    if request.user.is_demo:
        messages.error(request, "This section is view-only for demo accounts.")
    else:
        user = request.user
        user.obfuscate_episodes = not user.obfuscate_episodes
        user.save(update_fields=["obfuscate_episodes"])
    return redirect(
        app_helpers.safe_return_url(
            request,
            request.POST.get("next") or request.META.get("HTTP_REFERER"),
            reverse("home"),
        )
    )


@require_GET
def ui_preferences(request):
    """Redirect the legacy UI settings URL to Appearance."""
    return redirect("appearance")


@require_http_methods(["GET", "POST"])
def appearance(request):
    """Configure application colors and detail page composition."""
    if request.method == "POST":
        if request.user.is_demo:
            messages.error(request, "This section is view-only for demo accounts.")
            return redirect("appearance")

        theme = request.POST.get("theme")
        if theme not in ThemeChoices.values:
            messages.error(request, "Unsupported theme.")
            return redirect("appearance")
        try:
            custom_theme = appearance_config.parse_custom_theme(
                request.POST.get("custom_theme")
            )
            detail_layouts = appearance_config.parse_detail_layouts(
                request.POST.get("detail_layouts")
            )
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            return redirect("appearance")

        request.user.theme = theme
        request.user.custom_theme = custom_theme
        request.user.detail_page_layouts = detail_layouts
        request.user.save(
            update_fields=[
                "theme",
                "custom_theme",
                "detail_page_layouts",
            ]
        )
        messages.success(request, "Appearance updated")
        return redirect("appearance")

    saved_palette = (
        request.user.custom_theme if isinstance(request.user.custom_theme, dict) else {}
    )
    palette = {
        key: saved_palette.get(key, definition["default"])
        for key, definition in appearance_config.CUSTOM_THEME_COLORS.items()
    }
    palette.update(
        {
            key: saved_palette.get(key, definition["default"])
            for key, definition in appearance_config.CUSTOM_THEME_EFFECTS.items()
        }
    )
    context = {
        "theme_presets": appearance_config.THEME_PRESETS,
        "custom_theme_colors": appearance_config.CUSTOM_THEME_COLORS,
        "custom_theme_effects": appearance_config.CUSTOM_THEME_EFFECTS,
        "appearance_theme": request.user.theme,
        "custom_theme_json": palette,
        "detail_layout_families_json": appearance_config.DETAIL_LAYOUT_FAMILIES,
        "detail_layouts_json": appearance_config.resolved_detail_layouts(
            request.user.detail_page_layouts
        ),
    }
    return render(request, "users/appearance.html", context)


def _cards_redirect(media_type):
    """Return the settings URL for one card type, or the first type."""
    from users.card_metadata import PROFILE_TYPES

    if media_type not in PROFILE_TYPES:
        media_type = PROFILE_TYPES[0]
    return redirect("cards_type", media_type=media_type)


def _cards_catalog():
    """Return the editor catalog with a child route for each type."""
    from django.urls import reverse

    from users.card_metadata import editor_catalog

    catalog = editor_catalog()
    for entry in catalog:
        entry["href"] = reverse("cards_type", kwargs={"media_type": entry["id"]})
    return catalog


def _cards_labels():
    """Return the editor's copy in the viewer's language."""
    return {
        "mediaType": gettext("Media type"),
        "copyFrom": gettext("Copy from"),
        "choose": gettext("Choose"),
        "preview": gettext("Preview"),
        "lines": gettext("Lines"),
        "previewFailed": gettext("Preview unavailable"),
        "lineHelp": gettext("Tap the line to edit it."),
        "linesHelp": gettext("Tap a line to edit it. Drag to reorder."),
        "allLinesShow": gettext("Show lines"),
        "mixed": gettext("Custom"),
        "noLines": gettext("No lines"),
        "show": gettext("Show"),
        "always": gettext("Always"),
        "onHover": gettext("On hover"),
        "addLine": gettext("Add line"),
        "addProperty": gettext("Add property"),
        "remove": gettext("Remove"),
        "unmatched": gettext("Not on this type"),
        "title": gettext("Media Cards"),
        "titleGroup": gettext("Title"),
        "overflow": gettext("Overflow"),
        "ellipsis": gettext("Shorten"),
        "wrap": gettext("Wrap"),
        "clip": gettext("Clip"),
        "length": gettext("Length"),
        "oneLine": gettext("1 line"),
        "twoLines": gettext("2 lines"),
        "threeLines": gettext("3 lines"),
        "allLines": gettext("All lines"),
        "hover": gettext("On hover"),
        "expandTitle": gettext("Expand"),
        "keepTitle": gettext("Stay the same"),
        "hoverLength": gettext("Hover length"),
        "rating": gettext("Rating"),
        "showRating": gettext("Show rating"),
        "showZeros": gettext("Show zero ratings"),
        "reset": gettext("Reset"),
        "useDefaults": gettext("Use defaults"),
        "removeLines": gettext("Remove all lines"),
        "everyType": gettext("All media types"),
        "touchActions": gettext("Actions on touch"),
        "touchActionsHelp": gettext("Desktop keeps them on hover."),
        "preferences": gettext("Title language and progress"),
        "save": gettext("Save"),
        "saving": gettext("Saving…"),
        "savedTitle": gettext("All changes saved"),
        "savedCopy": gettext("Your card layouts are up to date."),
        "dirtyTitle": gettext("Unsaved changes"),
        "dirtyCopy": gettext("Save your card layouts to keep your changes."),
        "savingTitle": gettext("Saving card layouts"),
        "savingCopy": gettext("Applying your card layouts…"),
        "errorTitle": gettext("Could not save card layouts"),
        "saveError": gettext("Check your settings and try again."),
        "validationError": gettext("Some card settings need attention."),
        "lineError": gettext("Each line needs one to three properties."),
        "progressError": gettext("Progress must be on its own line."),
    }


@require_http_methods(["GET", "POST"])
def cards(request, media_type=None):
    """Edit per-media-type subtitle fields."""
    from users.card_metadata import (
        PROFILE_TYPES,
        parse_card_metadata,
        resolve_profile,
    )

    if media_type not in PROFILE_TYPES:
        media_type = None
    if request.method == "POST":
        if request.user.is_demo:
            messages.error(request, "This section is view-only for demo accounts.")
            return _cards_redirect(media_type)
        request.user.card_metadata = parse_card_metadata(
            request.POST.get("card_metadata")
        )
        fields = ["card_metadata"]
        if "clickable_media_cards" in request.POST:
            request.user.clickable_media_cards = (
                request.POST.get("clickable_media_cards") == "on"
            )
            fields.append("clickable_media_cards")
        request.user.save(update_fields=fields)
        messages.success(request, "Media cards updated")
        return _cards_redirect(media_type)
    if media_type is None:
        return _cards_redirect(None)

    saved = {
        entry_type: resolve_profile(request.user, entry_type)
        for entry_type in PROFILE_TYPES
    }
    return render(
        request,
        "users/cards.html",
        {
            "cards_props": {
                "catalog": _cards_catalog(),
                "saved": saved,
                "touchActions": request.user.clickable_media_cards,
                "active": media_type,
                "previewUrl": reverse("api_settings_user_card_preview"),
                "preferencesUrl": reverse("preferences") + "#display-layout",
                "labels": _cards_labels(),
            },
        },
    )


def _card_preview_stand_in(media_type):
    """Return a card-shaped sample when this account has no row of the type."""
    from types import SimpleNamespace

    from django.utils import timezone

    titles = {
        "tv": "Sample Show",
        "season": "Sample Season",
        "episode": "Sample Episode",
        "movie": "Sample Movie",
        "anime": "Sample Anime",
        "manga": "Sample Manga",
        "game": "Sample Game",
        "book": "Sample Book",
        "comic": "Sample Comic",
        "comicissue": "Sample Issue",
        "boardgame": "Sample Board Game",
        "music": "Sample Album",
        "podcast": "Sample Podcast",
        "person": "Sample Person",
    }
    item = {
        "title": titles.get(media_type, "Sample"),
        "media_type": "movie" if media_type == "person" else media_type,
        "source": "manual",
        "media_id": "card-preview",
        "year": 2024,
        "genres": ["Drama", "Thriller"],
        "platforms": ["PC"],
        "runtime": "42 min",
        "synopsis": "A short sample line so this field has something to show.",
        "season_number": 1,
        "episode_number": 3,
        "role": "Lead",
        "character": "Lead",
        "artist_name": "Sample Artist",
        "author": "Sample Author",
        "series_position": 2,
        "show_title": "Sample Show",
        "image": "",
    }
    if media_type == "person":
        item["age_label"] = gettext("Age %(age)s") % {"age": 29}
    media = SimpleNamespace(
        id=0,
        status="In progress",
        progress=4,
        max_progress=10,
        score=8,
        repeats=2,
        formatted_progress="4 / 10",
        aggregated_status="In progress",
        last_played_at=timezone.now(),
        is_statusless=False,
        created_at=timezone.now() - timedelta(days=30),
        start_date=timezone.now() - timedelta(days=14),
        end_date=timezone.now() - timedelta(days=2),
        aggregated_end_date=None,
        next_event=None,
        card_tile_url="",
        album=None,
        artist=None,
    )
    return item, media


def _person_preview_sample(user):
    """Return a cast card for the newest credit on this account."""
    from types import SimpleNamespace

    movie_model = apps.get_model("app", "Movie")
    credit_model = apps.get_model("app", "ItemPersonCredit")
    item_ids = movie_model.objects.filter(user=user).values("item_id")
    credit = (
        credit_model.objects.filter(item_id__in=item_ids)
        .select_related("person", "item")
        # A person whose birth date is known shows a true age in the preview.
        .order_by(F("person__birth_date").asc(nulls_last=True), "-id")
        .first()
    )
    if credit is None:
        return None
    person = credit.person
    item = credit.item
    return {
        "id": person.id,
        "title": person.name,
        "media_type": "movie",
        "source": item.source,
        "media_id": item.media_id,
        "image": person.image or item.image or "",
        "role": credit.role or person.known_for_department,
        "character": credit.role,
        "department": credit.department,
        # Stored dates only: a preview must not wait on a provider.
        "age_label": age_label(
            person.birth_date, person.death_date, item.release_datetime
        )
        or gettext("Age at release"),
    }, SimpleNamespace(
        id=0,
        status="",
        score=None,
        progress=0,
        is_statusless=True,
        card_tile_url="",
        album=None,
        artist=None,
        end_date=None,
        progressed_at=None,
    )


def _music_preview_item(album):
    """Return a card item for an album.

    Album rows are not ``Item`` records, and the shared card looks up
    ``media_type`` on whatever it is given.
    """
    artist = getattr(album, "artist", None)
    release_date = getattr(album, "release_date", None)
    release_id = (
        album.musicbrainz_release_group_id or album.musicbrainz_release_id or album.id
    )
    return {
        "id": album.id,
        "title": album.title,
        "media_type": "music",
        "source": "musicbrainz",
        "media_id": release_id,
        "image": album.image or "",
        "genres": album.genres or [],
        "release_date": release_date,
        "year": release_date.year if release_date else None,
        "artist_name": getattr(artist, "name", None) or "",
    }


def _card_preview_sample(user, media_type):
    """Return ``(item, media)`` for the user's newest row of this type."""
    model_names = {
        "movie": "Movie",
        "tv": "TV",
        "season": "Season",
        "episode": "Episode",
        "anime": "Anime",
        "manga": "Manga",
        "game": "Game",
        "book": "Book",
        "comic": "Comic",
        "comicissue": "ComicIssue",
        "boardgame": "BoardGame",
        "podcast": "Podcast",
    }
    if media_type == "music":
        music_model = apps.get_model("app", "Music")
        music = (
            music_model.objects.filter(user=user)
            .select_related("item", "album", "album__artist", "artist", "track")
            .order_by("-id")
            .first()
        )
        if music is not None:
            return music.item, music
        tracker_model = apps.get_model("app", "AlbumTracker")
        tracker = (
            tracker_model.objects.filter(user=user)
            .select_related("album", "album__artist")
            .order_by("-id")
            .first()
        )
        if tracker is None or tracker.album_id is None:
            return None
        return _music_preview_item(tracker.album), tracker
    if media_type == "person":
        return _person_preview_sample(user)
    model_name = model_names.get(media_type)
    if model_name is None:
        return None
    try:
        model = apps.get_model("app", model_name)
    except LookupError:
        return None
    if not hasattr(model, "item"):
        return None
    sample = model.objects.select_related("item")
    if media_type == "episode":
        sample = sample.filter(related_season__user=user)
    else:
        sample = sample.filter(user=user)
    media = sample.order_by("-id").first()
    if media is None:
        return None
    return media.item, media


@require_http_methods(["GET", "POST"])
def preferences(request):
    """Render the preferences settings page."""
    media_types = [
        mt.value for mt in MediaTypes if mt.value != MediaTypes.EPISODE.value
    ]
    active_libraries = [
        library
        for library in request.user.get_active_media_types()
        if library in AUTO_PAUSE_MEDIA_TYPES
    ]
    library_labels = {"all": gettext("All Libraries")}
    for library in active_libraries:
        library_labels[library] = app_tags.media_type_readable_plural(library)
    try:
        watch_provider_regions = tmdb.watch_provider_regions()
    except Exception as exc:  # pragma: no cover - defensive provider fallback
        logger.warning("Could not load TMDB watch provider regions: %s", exc)
        watch_provider_regions = [("UNSET", "Not set")]
    try:
        metadata_language_choices = tmdb.metadata_languages()
    except Exception as exc:  # pragma: no cover - defensive provider fallback
        logger.warning("Could not load TMDB metadata languages: %s", exc)
        metadata_language_choices = [
            ("", f"Server Default ({settings.TMDB_LANG})"),
        ]
    # Provider results are cached across users; localize UI options only here.
    region_option_labels = {
        "UNSET": gettext("Not set"),
        "": gettext("Disabled"),
    }
    watch_provider_regions = [
        (code, gettext(region_option_labels.get(code, label)))
        for code, label in watch_provider_regions
    ]
    metadata_language_choices = [
        (
            code,
            gettext("Server Default (%(language)s)") % {"language": settings.TMDB_LANG}
            if not code
            else label,
        )
        for code, label in metadata_language_choices
    ]
    if request.method == "POST":
        # Prevent demo users from updating preferences
        if request.user.is_demo:
            messages.error(request, "This section is view-only for demo accounts.")
            return redirect("preferences")

        # Process form submission for user preferences
        selected_media_types = request.POST.getlist("media_types_checkboxes")
        date_format = request.POST.get("date_format")
        theme = request.POST.get("theme")
        ui_language = request.POST.get("ui_language")
        logo_style = request.POST.get("logo_style")
        time_format = request.POST.get("time_format")
        game_logging_style = request.POST.get("game_logging_style")
        mobile_grid_layout = request.POST.get("mobile_grid_layout")
        title_display_preference = request.POST.get("title_display_preference")
        top_talent_sort_by = request.POST.get("top_talent_sort_by")
        rating_scale = request.POST.get("rating_scale")
        hide_completed_recommendations_raw = request.POST.get(
            "hide_completed_recommendations"
        )
        show_recommendations_raw = request.POST.get("show_recommendations")
        # Read these as None-when-absent. The header theme toggle posts only
        # `theme` to this endpoint, so defaulting an absent field to its
        # "off" value silently reset preferences the user never touched.
        _qsu_raw = request.POST.get("quick_season_update_mobile")
        from users.models import QuickSeasonUpdateChoices

        quick_season_update_mobile = (
            None
            if _qsu_raw is None
            else (
                _qsu_raw
                if _qsu_raw in QuickSeasonUpdateChoices.values
                else QuickSeasonUpdateChoices.NONE
            )
        )
        book_comic_manga_progress_percentage_raw = request.POST.get(
            "book_comic_manga_progress_percentage"
        )

        duration_format = request.POST.get("duration_format")
        fields_to_update = []
        rating_scale_changed = False
        top_talent_sort_changed = False
        week_start_day_changed = False
        duration_format_changed = False

        # Backwards-compatible handling for older clients/tests that still submit
        # media library checkboxes to the preferences endpoint.
        if "media_types_checkboxes" in request.POST:
            for media_type in media_types:
                enabled_field = f"{media_type}_enabled"
                is_enabled = media_type in selected_media_types
                current_value = getattr(request.user, enabled_field, False)
                if current_value != is_enabled:
                    setattr(request.user, enabled_field, is_enabled)
                    fields_to_update.append(enabled_field)

        if (
            date_format
            and date_format in [choice[0] for choice in DateFormatChoices.choices]
            and request.user.date_format != date_format
        ):
            request.user.date_format = date_format
            fields_to_update.append("date_format")

        if theme and theme in ThemeChoices.values and request.user.theme != theme:
            request.user.theme = theme
            fields_to_update.append("theme")

        if (
            logo_style
            and logo_style in LogoStyleChoices.values
            and request.user.logo_style != logo_style
        ):
            request.user.logo_style = logo_style
            fields_to_update.append("logo_style")

        if (
            ui_language
            and ui_language in UiLanguageChoices.values
            and request.user.ui_language != ui_language
        ):
            request.user.ui_language = ui_language
            fields_to_update.append("ui_language")

        if (
            time_format
            and time_format in [choice[0] for choice in TimeFormatChoices.choices]
            and request.user.time_format != time_format
        ):
            request.user.time_format = time_format
            fields_to_update.append("time_format")

        currency = request.POST.get("currency")
        if (
            currency
            and currency
            in [choice[0] for choice in User._meta.get_field("currency").choices]
            and request.user.currency != currency
        ):
            request.user.currency = currency
            fields_to_update.append("currency")

        week_start_day = request.POST.get("week_start_day")
        if (
            week_start_day and week_start_day in WeekStartDayChoices.values
        ) and request.user.week_start_day != week_start_day:
            request.user.week_start_day = week_start_day
            fields_to_update.append("week_start_day")
            week_start_day_changed = True

        if (
            duration_format and duration_format in DurationFormatChoices.values
        ) and request.user.duration_format != duration_format:
            request.user.duration_format = duration_format
            fields_to_update.append("duration_format")
            duration_format_changed = True

        if (
            game_logging_style
            and game_logging_style
            in [choice[0] for choice in GameLoggingStyleChoices.choices]
            and request.user.game_logging_style != game_logging_style
        ):
            request.user.game_logging_style = game_logging_style
            fields_to_update.append("game_logging_style")
            history_cache.invalidate_history_cache(request.user.id)
            history_cache.schedule_history_refresh(
                request.user.id, game_logging_style, debounce_seconds=0
            )

        if (
            mobile_grid_layout
            and mobile_grid_layout
            in [choice[0] for choice in MobileGridLayoutChoices.choices]
            and request.user.mobile_grid_layout != mobile_grid_layout
        ):
            request.user.mobile_grid_layout = mobile_grid_layout
            fields_to_update.append("mobile_grid_layout")

        if (
            title_display_preference
            and title_display_preference
            in [choice[0] for choice in TitleDisplayPreferenceChoices.choices]
            and request.user.title_display_preference != title_display_preference
        ):
            request.user.title_display_preference = title_display_preference
            fields_to_update.append("title_display_preference")

        if (
            top_talent_sort_by
            and top_talent_sort_by
            in [choice[0] for choice in TopTalentSortChoices.choices]
            and request.user.top_talent_sort_by != top_talent_sort_by
        ):
            request.user.top_talent_sort_by = top_talent_sort_by
            fields_to_update.append("top_talent_sort_by")
            top_talent_sort_changed = True

        if rating_scale and rating_scale.startswith("custom:"):
            # A user-created scale: "custom:<id>" keeps the built-in value untouched.
            custom = rating_scales.user_scales_by_id(
                request.user,
                rating_scale.removeprefix("custom:"),
            )
            if custom is not None and request.user.custom_rating_scale_id != custom.id:
                request.user.custom_rating_scale = custom
                fields_to_update.append("custom_rating_scale")
                rating_scale_changed = True
        elif (
            rating_scale
            and rating_scale in [choice[0] for choice in RatingScaleChoices.choices]
            and (
                request.user.rating_scale != rating_scale
                or request.user.custom_rating_scale_id
            )
        ):
            request.user.rating_scale = rating_scale
            request.user.custom_rating_scale = None
            fields_to_update.extend(["rating_scale", "custom_rating_scale"])
            rating_scale_changed = True

        if hide_completed_recommendations_raw is not None:
            hide_completed_recommendations = hide_completed_recommendations_raw == "1"
            if (
                request.user.hide_completed_recommendations
                != hide_completed_recommendations
            ):
                request.user.hide_completed_recommendations = (
                    hide_completed_recommendations
                )
                fields_to_update.append("hide_completed_recommendations")

        if show_recommendations_raw is not None:
            show_recommendations = show_recommendations_raw == "1"
            if request.user.show_recommendations != show_recommendations:
                request.user.show_recommendations = show_recommendations
                fields_to_update.append("show_recommendations")

        show_library_progress_controls_raw = request.POST.get(
            "show_library_progress_controls"
        )
        if show_library_progress_controls_raw is not None:
            show_library_progress_controls = show_library_progress_controls_raw == "1"
            if (
                request.user.show_library_progress_controls
                != show_library_progress_controls
            ):
                request.user.show_library_progress_controls = (
                    show_library_progress_controls
                )
                fields_to_update.append("show_library_progress_controls")

        if (
            quick_season_update_mobile is not None
            and request.user.quick_season_update_mobile != quick_season_update_mobile
        ):
            request.user.quick_season_update_mobile = quick_season_update_mobile
            fields_to_update.append("quick_season_update_mobile")

        show_planned_on_home = request.POST.get("show_planned_on_home")

        if (
            show_planned_on_home
            in [choice[0] for choice in PlannedHomeDisplayChoices.choices]
            and request.user.show_planned_on_home != show_planned_on_home
        ):
            request.user.show_planned_on_home = show_planned_on_home
            fields_to_update.append("show_planned_on_home")

        auto_pause_enabled = request.POST.get("auto_pause_enabled") == "1"
        raw_rules = request.POST.get("auto_pause_rules", "[]")
        normalized_rules = _normalize_auto_pause_rules(raw_rules, active_libraries)

        if request.user.auto_pause_in_progress_enabled != auto_pause_enabled:
            request.user.auto_pause_in_progress_enabled = auto_pause_enabled
            fields_to_update.append("auto_pause_in_progress_enabled")

        if request.user.auto_pause_rules != normalized_rules:
            request.user.auto_pause_rules = normalized_rules
            fields_to_update.append("auto_pause_rules")

        if book_comic_manga_progress_percentage_raw is not None:
            book_comic_manga_progress_percentage = (
                book_comic_manga_progress_percentage_raw == "1"
            )
            if (
                request.user.book_comic_manga_progress_percentage
                != book_comic_manga_progress_percentage
            ):
                request.user.book_comic_manga_progress_percentage = (
                    book_comic_manga_progress_percentage
                )
                fields_to_update.append("book_comic_manga_progress_percentage")

        provider_region = request.POST.get("watch_provider_region")
        if provider_region is not None:
            if provider_region not in {region[0] for region in watch_provider_regions}:
                provider_region = "UNSET"
            if request.user.watch_provider_region != provider_region:
                request.user.watch_provider_region = provider_region
                fields_to_update.append("watch_provider_region")

        metadata_language = request.POST.get("metadata_language")
        if metadata_language is not None:
            if metadata_language not in {
                choice[0] for choice in metadata_language_choices
            }:
                metadata_language = ""
            if request.user.metadata_language != metadata_language:
                request.user.metadata_language = metadata_language
                fields_to_update.append("metadata_language")

        session_duration = request.POST.get("session_duration")
        if session_duration is not None:
            try:
                session_duration_int = int(session_duration)
            except (ValueError, TypeError):
                session_duration_int = None
            if (
                session_duration_int in SessionDurationChoices.values
                and request.user.session_duration != session_duration_int
            ):
                request.user.session_duration = session_duration_int
                fields_to_update.append("session_duration")

        if fields_to_update:
            request.user.save(update_fields=fields_to_update)
            request.user.refresh_from_db()
            if "metadata_language" in fields_to_update:
                from app.tasks_metadata_language import reset_metadata_language_repair

                reset_metadata_language_repair(request.user.pk)
            if rating_scale_changed:
                history_cache.invalidate_history_cache(
                    request.user.id,
                    force=True,
                    logging_styles=("sessions", "repeats"),
                )
            if (
                rating_scale_changed
                or top_talent_sort_changed
                or week_start_day_changed
                or duration_format_changed
            ):
                statistics_cache.invalidate_statistics_cache(request.user.id)
                statistics_cache.schedule_all_ranges_refresh(
                    request.user.id,
                    debounce_seconds=0,
                )
        success_message = (
            gettext("Settings updated successfully.")
            if "media_types_checkboxes" in request.POST
            else gettext("Preferences updated successfully.")
        )
        messages.success(request, success_message)
        return redirect("preferences")

    context = {
        "media_types": media_types,
        "active_libraries": active_libraries,
        "auto_pause_enabled": request.user.auto_pause_in_progress_enabled,
        "auto_pause_rules_json": json.dumps(request.user.auto_pause_rules or []),
        "library_labels_json": json.dumps(library_labels),
        "watch_provider_choices": watch_provider_regions,
        "metadata_language_choices": metadata_language_choices,
        "ui_language_choices": UiLanguageChoices.choices,
        "session_duration_choices": SessionDurationChoices.choices,
        "week_start_day_choices": WeekStartDayChoices.choices,
        "currency_choices": User._meta.get_field("currency").choices,
        "rating_scales": [
            rating_scales.scale_payload(scale)
            for scale in rating_scales.user_scales(request.user)
        ],
        "rating_scale_editor_props": {
            "labels": {
                "newTitle": gettext("Create Rating Scale"),
                "editTitle": gettext("Edit Rating Scale"),
                "subtitle": gettext(
                    "Each criterion has its own range. Higher weights count more.",
                ),
                "name": gettext("Name"),
                "namePlaceholder": gettext("Anime, Movies, Games"),
                "criterionName": gettext("Criterion name"),
                "range": gettext("Range"),
                "to": gettext("to"),
                "weight": gettext("Weight"),
                "addCriterion": gettext("Add Criterion"),
                "addTier": gettext("Add Weight Tier"),
                "save": gettext("Save"),
                "saving": gettext("Saving"),
                "cancel": gettext("Cancel"),
                "close": gettext("Close"),
                "delete": gettext("Delete Rating Scale"),
                "deleteHint": gettext(
                    "Ratings already saved with this scale keep their scores.",
                ),
            },
        },
        "rating_scale_selected": (
            f"custom:{request.user.custom_rating_scale_id}"
            if request.user.custom_rating_scale_id
            else request.user.rating_scale
        ),
    }

    return render(request, "users/preferences.html", context)


@login_required
@require_POST
def convert_anime_library(request):
    """Convert this user's existing anime into their preferred shape."""
    from app.tasks_anime_library_repair import convert_anime_library_shape_task

    convert_anime_library_shape_task.delay(request.user.id)
    messages.success(
        request,
        "Converting your existing anime. This runs in the background; titles "
        "that cannot be converted safely are left as they are.",
    )
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("metadata_settings")
        )
    )


@login_required
@require_POST
def convert_tv_library(request):
    """Move this user's tracked TV shows to their default TV provider."""
    from app.tasks_tv_provider_migration import move_user_tv_library_task

    move_user_tv_library_task.delay(request.user.id)
    messages.success(
        request,
        "Moving your tracked TV shows. This runs in the background; shows that "
        "cannot be moved safely are left as they are.",
    )
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("metadata_settings")
        )
    )


@login_required
@require_POST
def repair_duplicate_anime_libraries(request):
    """Fold this user's duplicate Anime/TV tracking rows back together."""
    from app.tasks_anime_library_repair import repair_duplicated_anime_libraries_task

    repair_duplicated_anime_libraries_task.delay(user_id=request.user.id)
    messages.success(
        request,
        "Repairing duplicated anime libraries. This runs in the background; "
        "shows that cannot be merged safely are left untouched.",
    )
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("metadata_settings")
        )
    )


@require_GET
def integrations(request):
    """Render the integrations settings page."""
    return render(
        request,
        "users/integrations.html",
        integrations_context(request, include_tokens=True),
    )


def integrations_context(
    request, slug=None, *, include_tokens=False, refresh_plex=True
):
    """Build existing integration controls, scoped to a provider when requested."""
    from integrations.state import settings_view
    from integrations.webhooks.jellyfin import jellyfin_template_outdated

    user = request.user
    last_received = user.plex_webhook_last_received_at
    rotated_at = user.plex_webhook_token_rotated_at
    plex_webhook_needs_update = False
    if rotated_at:
        plex_webhook_needs_update = not last_received or last_received < rotated_at

    plex_account = getattr(user, "plex_account", None)
    plex_library_options: list[dict] = []
    selected_plex_webhook_libraries: list[str] = []

    if (slug is None or slug == "plex") and plex_account and plex_account.plex_token:
        if refresh_plex and _should_refresh_plex_sections(plex_account):
            tasks.refresh_plex_sections.delay(user.id)

        sections = plex_account.sections or []
        for section in sections:
            machine_identifier = section.get("machine_identifier")
            section_id = section.get("id")
            if not machine_identifier or not section_id:
                continue
            library_value = f"{machine_identifier}::{section_id}"
            plex_library_options.append(
                {
                    "value": library_value,
                    "label": section.get("title") or f"Library {section_id}",
                    "server_name": section.get("server_name") or "",
                },
            )

        selected_plex_webhook_libraries = user.plex_webhook_libraries or [
            option["value"] for option in plex_library_options
        ]

    jellyfin_accounts = list(user.jellyfin_accounts.order_by("id"))
    jellyfin_playback_reporting_import = (
        ImportRun.objects.filter(
            user=user,
            source="jellyfin_playback_reporting",
        )
        .order_by("-started_at")
        .first()
    )
    plex_webhook_shares = list(
        PlexWebhookShare.objects.filter(owner=user)
        .select_related("recipient")
        .order_by("recipient__username")
    )
    received_plex_webhook_shares = list(
        PlexWebhookShare.objects.filter(recipient=user)
        .select_related("owner")
        .order_by("owner__username")
    )
    match_review_references = list(
        ExternalReference.objects.filter(
            user=user,
            **({"integration": slug} if slug else {}),
            review_status=ExternalReferenceReviewStatus.NEEDS_REVIEW.value,
        )
        .select_related("matched_item", "corrected_item")
        .order_by("-updated_at")[:100]
    )
    match_saved_references = list(
        ExternalReference.objects.filter(
            user=user,
            **({"integration": slug} if slug else {}),
            review_status__in=(
                ExternalReferenceReviewStatus.CORRECTED.value,
                ExternalReferenceReviewStatus.IGNORED.value,
            ),
        )
        .select_related("matched_item", "corrected_item")
        .order_by("-updated_at")[:100]
    )
    all_plex_library_values = [option["value"] for option in plex_library_options]
    for share in plex_webhook_shares:
        share.selected_libraries_json = json.dumps(
            share.allowed_libraries
            if share.allowed_libraries is not None
            else all_plex_library_values,
        )
    plex_share_recipients = list(
        User.objects.filter(is_active=True, is_demo=False, is_test_account=False)
        .exclude(pk=user.pk)
        .order_by("username")
    )

    context = {
        "user": user,
        "sync_bindings": settings_view.binding_rows(user),
        "sync_conflicts": settings_view.open_conflicts(user),
        "plex_webhook_needs_update": plex_webhook_needs_update,
        "jellyfin_template_outdated": jellyfin_template_outdated(user.id),
        "plex_library_options_json": json.dumps(plex_library_options),
        "plex_library_options": plex_library_options,
        "selected_plex_webhook_libraries_json": json.dumps(
            selected_plex_webhook_libraries
        ),
        "plex_webhook_shares": plex_webhook_shares,
        "received_plex_webhook_shares": received_plex_webhook_shares,
        "match_review_references": match_review_references,
        "match_saved_references": match_saved_references,
        "plex_share_recipients": plex_share_recipients,
        "plex_connected": bool(plex_account and plex_account.plex_token),
        "jellyfin_accounts": jellyfin_accounts,
        "tautulli_account": getattr(user, "tautulli_account", None),
        "youtube_account": getattr(user, "youtube_account", None),
        "jellyfin_any_connected": any(row.is_connected for row in jellyfin_accounts),
        "jellyfin_playback_reporting_import": jellyfin_playback_reporting_import,
        "jellyfin_pull_interval_minutes": tasks.JELLYFIN_PULL_INTERVAL_MINUTES,
        "seerr_global_webhook_enabled": bool(settings.SEERR_GLOBAL_WEBHOOK_SECRET),
        # Popped, not read: the secret is shown once and never again.
        "new_integration_token": request.session.pop(NEW_TOKEN_SESSION_KEY, None)
        if include_tokens
        else None,
        **(integration_token_context(user) if include_tokens else {}),
    }
    if slug == "stremio" and not include_tokens:
        context["catalog_grants"] = list(
            CatalogGrant.objects.filter(
                user=user,
                revoked_at__isnull=True,
            ).order_by("-created_at"),
        )
    if slug:
        context["sync_bindings"] = [
            row for row in context["sync_bindings"] if row["client_kind"] == slug
        ]
        context["sync_conflicts"] = [
            conflict
            for conflict in context["sync_conflicts"]
            if conflict.binding.client_kind == slug
        ]
        context["match_review_references"] = [
            reference
            for reference in match_review_references
            if reference.integration == slug
        ]
        context["match_saved_references"] = [
            reference
            for reference in match_saved_references
            if reference.integration == slug
        ]
    return context


STREMIO_CATALOG_STATUS_CACHE_SECONDS = 120


@require_GET
def stremio_catalog_status(request):
    """Render the Stremio "Catalog Status" block for the integrations page.

    Counting publishable titles reads every entry the catalogs cover, which
    dominated the page's load time (about 5 s on a large library). The page
    loads this block after first paint, and a short cache keeps a settings
    visit from repeating the scan.
    """
    cache_key = f"stremio_catalog_status_{request.user.id}"
    readiness = cache.get(cache_key)
    if readiness is None:
        readiness = stremio_catalog.catalog_readiness(request.user)
        cache.set(cache_key, readiness, STREMIO_CATALOG_STATUS_CACHE_SECONDS)
    return render(
        request,
        "users/components/stremio_catalog_status.html",
        {
            "stremio_catalog_readiness": [
                {
                    **catalog,
                    "noun": gettext(catalog["noun"]),
                    "list_name": gettext(catalog["list_name"]),
                }
                for catalog in readiness
            ],
        },
    )


def _decorate_plex_sections(sections, plex_account):
    """Annotate Plex sections with their audiobook hint and configured kind.

    The import form needs both: `content_kind` is what the user chose (or
    "auto"), `audiobook_hint` is what the library looks like, so an obvious
    audiobook library can pre-select the right option.
    """
    from integrations.imports.plex_audiobooks import (
        is_music_section,
        section_audiobook_hint,
    )

    decorated = []
    for section in sections or []:
        entry = dict(section)
        entry["is_music"] = is_music_section(section)
        entry["audiobook_hint"] = entry["is_music"] and section_audiobook_hint(
            section,
        )
        entry["content_kind"] = (
            plex_account.content_kind(
                section.get("machine_identifier"),
                section.get("id"),
            )
            if plex_account
            else "auto"
        )
        decorated.append(entry)
    return decorated


def import_data_context(request):
    """Build the existing import controls without running an import."""
    user = _get_import_data_user(request.user)
    plex_account = _get_stored_plex_account(user)
    plex_sections = _decorate_plex_sections(
        plex_account.sections if plex_account else [],
        plex_account,
    )

    # Get Audiobookshelf account
    audiobookshelf_account = getattr(user, "audiobookshelf_account", None)

    bookorbit_account = getattr(user, "bookorbit_account", None)
    komga_account = getattr(user, "komga_account", None)
    kavita_account = getattr(user, "kavita_account", None)

    # Get Storyteller account and any in-progress device login
    storyteller_account = getattr(user, "storyteller_account", None)
    storyteller_pending = pending_auth.get("storyteller_pending_auth", request.user.pk)
    koreader_account = getattr(user, "koreader_account", None)
    koreader_link_count = 0
    if koreader_account:
        from integrations.models import KoreaderDocumentLink

        koreader_link_count = KoreaderDocumentLink.objects.filter(user=user).count()

    # Get Pocket Casts account
    pocketcasts_account = getattr(user, "pocketcasts_account", None)
    gpodder_account = getattr(user, "gpodder_account", None)

    # Get Last.fm account
    lastfm_account = getattr(user, "lastfm_account", None)

    # Get MyAnimeList sync account
    mal_account = getattr(user, "mal_account", None)

    tautulli_account = getattr(user, "tautulli_account", None)

    # Get Koito account
    koito_account = getattr(user, "koito_account", None)
    koito_history_status_label = "Not started"
    koito_history_can_start = False
    koito_history_button_label = "Import full history"
    if koito_account:
        if koito_account.history_import_status != "idle":
            koito_history_status_label = (
                koito_account.get_history_import_status_display()
            )
        koito_history_can_start = koito_account.history_import_can_start
        if koito_account.history_import_status in {"completed", "failed"}:
            koito_history_button_label = "Reimport full history"
    radarr_instances = list(user.radarr_instances.order_by("created_at"))
    sonarr_instances = list(user.sonarr_instances.order_by("created_at"))
    mylar_instances = list(user.mylar_instances.order_by("created_at"))
    kapowarr_instances = list(user.kapowarr_instances.order_by("created_at"))
    stremio_account = getattr(user, "stremio_account", None)
    xbox_account = getattr(user, "xbox_account", None)
    mangabaka_account = getattr(user, "mangabaka_account", None)
    psn_account = getattr(user, "psn_account", None)

    audiobookshelf_poll_interval = getattr(
        settings, "AUDIOBOOKSHELF_POLL_INTERVAL_MINUTES", 15
    )
    if audiobookshelf_account:
        from django_celery_beat.models import PeriodicTask

        audiobookshelf_periodic_task = PeriodicTask.objects.filter(
            task="Import from Audiobookshelf (Recurring)",
            **periodic_task_user_kwargs(user.id),
            enabled=True,
        ).first()
        if audiobookshelf_periodic_task and audiobookshelf_periodic_task.interval:
            audiobookshelf_poll_interval = audiobookshelf_periodic_task.interval.every

    # Get Last.fm periodic task status
    lastfm_periodic_task = None
    lastfm_poll_interval = getattr(settings, "LASTFM_POLL_INTERVAL_MINUTES", 15)
    lastfm_history_status_label = "Not started"
    lastfm_history_current_page = None
    lastfm_history_total_pages = None
    lastfm_history_can_start = False
    lastfm_history_button_label = "Import full history"
    if lastfm_account:
        from django_celery_beat.models import PeriodicTask

        lastfm_periodic_task = PeriodicTask.objects.filter(
            task="Poll Last.fm for all users",
            enabled=True,
        ).first()
        # Get actual interval from task if it exists
        if lastfm_periodic_task and lastfm_periodic_task.interval:
            lastfm_poll_interval = lastfm_periodic_task.interval.every
        if lastfm_account.history_import_status != "idle":
            lastfm_history_status_label = (
                lastfm_account.get_history_import_status_display()
            )
        lastfm_history_total_pages = lastfm_account.history_import_total_pages
        if lastfm_history_total_pages:
            if lastfm_account.history_import_status == "completed":
                lastfm_history_current_page = lastfm_history_total_pages
            elif lastfm_account.history_import_next_page:
                lastfm_history_current_page = min(
                    lastfm_account.history_import_next_page,
                    lastfm_history_total_pages,
                )
        lastfm_history_can_start = lastfm_account.history_import_can_start
        if lastfm_account.history_import_status in {"completed", "failed"}:
            lastfm_history_button_label = "Reimport full history"

    # Trakt refuses non-HTTPS redirect URIs, so the setup instructions differ
    # depending on whether this instance can use the browser flow at all (#681).
    trakt_redirect_uri = app_helpers.build_absolute_app_url(
        request,
        reverse("import_trakt_private"),
    )
    trakt_redirect_capable = app_helpers.supports_oauth_redirect(trakt_redirect_uri)
    if not trakt_redirect_capable:
        trakt_redirect_uri = trakt_imports.TRAKT_OOB_REDIRECT_URI

    return {
        "user": user,
        "plex_account": plex_account,
        "plex_sections": plex_sections,
        "plex_sections_json": json.dumps(plex_sections),
        "steam_import_tooltip": {
            "label": gettext("Steam ID help"),
            "text": gettext(
                "Find your Steam ID on your account details page. Your profile must be public if the API key is not linked to that Steam ID."
            ),
        },
        "audiobookshelf_account": audiobookshelf_account,
        "bookorbit_account": bookorbit_account,
        "komga_account": komga_account,
        "kavita_account": kavita_account,
        "audiobookshelf_poll_interval": audiobookshelf_poll_interval,
        "storyteller_account": storyteller_account,
        "storyteller_pending": storyteller_pending,
        "koreader_account": koreader_account,
        "koreader_link_count": koreader_link_count,
        "pocketcasts_account": pocketcasts_account,
        "gpodder_account": gpodder_account,
        "lastfm_account": lastfm_account,
        "mal_account": mal_account,
        "mal_sync_configured": mal_sync.is_sync_configured(user),
        "koito_account": koito_account,
        "tautulli_account": tautulli_account,
        "youtube_account": getattr(request.user, "youtube_account", None),
        "radarr_instances": radarr_instances,
        "sonarr_instances": sonarr_instances,
        "mylar_instances": mylar_instances,
        "radarr_connected": any(i.is_connected() for i in radarr_instances),
        "sonarr_connected": any(i.is_connected() for i in sonarr_instances),
        "mylar_connected": any(i.is_connected() for i in mylar_instances),
        "kapowarr_instances": kapowarr_instances,
        "kapowarr_connected": any(i.is_connected() for i in kapowarr_instances),
        "stremio_account": stremio_account,
        "xbox_account": xbox_account,
        "mangabaka_account": mangabaka_account,
        "psn_account": psn_account,
        "psn_sync_hours": psn_import.SYNC_EVERY_HOURS,
        "lastfm_periodic_task": lastfm_periodic_task,
        "lastfm_poll_interval": lastfm_poll_interval,
        "lastfm_history_status_label": lastfm_history_status_label,
        "lastfm_history_current_page": lastfm_history_current_page,
        "lastfm_history_total_pages": lastfm_history_total_pages,
        "lastfm_history_can_start": lastfm_history_can_start,
        "lastfm_history_button_label": lastfm_history_button_label,
        "koito_history_status_label": koito_history_status_label,
        "koito_history_can_start": koito_history_can_start,
        "koito_history_button_label": koito_history_button_label,
        "hardcover_personal_key": credentials.has_user_value("hardcover", user),
        "trakt_configured": bool(credentials.get("trakt", "client_id")),
        "trakt_redirect_uri": trakt_redirect_uri,
        "trakt_redirect_capable": trakt_redirect_capable,
        "simkl_configured": credentials.is_configured("simkl", user),
        "simkl_redirect_uri": app_helpers.build_absolute_app_url(
            request,
            reverse("import_simkl_private"),
        ),
    }


@require_GET
def import_data(request):
    """Render the import data settings page."""
    return render(request, "users/import_data.html", import_data_context(request))


@login_required
@require_POST
def save_import_settings(request):
    """Persist Import Settings panel preferences (frequency, time, mode)."""
    if request.user.is_demo:
        return HttpResponse(status=204)

    frequency = request.POST.get("import_frequency", "")
    time_val = request.POST.get("import_time", "")
    mode = request.POST.get("import_mode", "")
    watchlist_status = request.POST.get("watchlist_status")
    watchlist_tag = request.POST.get("watchlist_tag")
    clz_status = request.POST.get("clz_wishlist_status")
    clz_tag = request.POST.get("clz_wishlist_tag")
    if clz_status is not None and clz_status and clz_status not in Status.values:
        return HttpResponse(status=400)
    if (
        clz_tag is not None
        and len(clz_tag.strip())
        > request.user._meta.get_field("clz_wishlist_tag").max_length
    ):
        return HttpResponse(status=400)
    if watchlist_status is not None and watchlist_status not in Status.values:
        return HttpResponse(status=400)
    if watchlist_tag and (
        not watchlist_tag.isdecimal()
        or not Tag.objects.filter(user=request.user, pk=watchlist_tag).exists()
    ):
        return HttpResponse(status=400)

    fields = []
    if frequency in ImportFrequencyChoices.values:
        request.user.import_frequency = frequency
        fields.append("import_frequency")
    if time_val:
        request.user.import_time = time_val
        fields.append("import_time")
    if mode in ImportModeChoices.values:
        request.user.import_mode = mode
        fields.append("import_mode")
    if watchlist_status is not None:
        request.user.watchlist_import_status = watchlist_status
        fields.append("watchlist_import_status")
    if watchlist_tag is not None:
        request.user.watchlist_import_tag_id = (
            int(watchlist_tag) if watchlist_tag else None
        )
        fields.append("watchlist_import_tag")

    if clz_status is not None:
        request.user.clz_wishlist_status = clz_status
        fields.append("clz_wishlist_status")
    if clz_tag is not None:
        request.user.clz_wishlist_tag = " ".join(clz_tag.split())
        fields.append("clz_wishlist_tag")

    if fields:
        request.user.save(update_fields=fields)

    return HttpResponse(status=204)


@require_GET
def import_data_activity(request):
    """Render import schedules and history after the page loads."""
    user = _get_import_data_user(request.user)
    from users.provider_catalog import activity_sources, catalog

    source = request.GET.get("source", "")
    if source and source not in {item["slug"] for item in catalog()}:
        return HttpResponse(status=404)
    sources = activity_sources(source) if source else None
    import_tasks = user.get_import_tasks()
    runs = ImportRun.objects.filter(user=user)
    if sources:
        import_tasks = {
            key: entries
            if key == "schedule_frequencies"
            else [entry for entry in entries if entry["source"] in sources]
            for key, entries in import_tasks.items()
        }
        runs = runs.filter(source__in=sources)
    import_runs = list(runs.order_by("-started_at")[:10])
    is_active = any(
        result["status"] in {states.PENDING, states.STARTED}
        for result in import_tasks["results"]
    ) or any(run.status == "running" for run in import_runs)
    # The per-media-type counts scan the tables an active import is writing to,
    # so while one runs the poll reuses the last summary instead of recounting.
    cache_key = f"import_source_media:{user.pk}"
    source_media = cache.get(cache_key) if is_active else None
    if source_media is None:
        source_media = _import_source_media_summary(user)
        cache.set(cache_key, source_media, timeout=3600)
    if sources:
        source_media = [entry for entry in source_media if entry["source"] in sources]
    context = {
        "user": user,
        "import_tasks": import_tasks,
        "import_runs": import_runs,
        "import_source_media": source_media,
        "provider_navigation": bool(sources),
        # Delete all / Undo return here, not to the all-providers page.
        "return_url": (
            reverse("provider_detail", args=[source]) + "?tab=activity"
            if sources
            else ""
        ),
    }
    response = render(request, "users/components/import_activity.html", context)
    if not is_active:
        # htmx stops polling on 286 (still swaps); starting an import reloads the page.
        response.status_code = 286
    return response


@require_GET
def import_data_plex_status(request):
    """Verify the stored Plex account without blocking the initial page render."""
    plex_account = _get_stored_plex_account(request.user)
    if not plex_account:
        return JsonResponse(
            {
                "state": "disconnected",
                "error": "",
            },
        )

    try:
        account_data = plex.fetch_account(plex_account.plex_token)
    except plex.PlexAuthError:
        return JsonResponse(
            {
                "state": "error",
                "error": "Plex token expired or revoked. Please reconnect.",
            },
        )
    except Exception as exc:
        logger.warning("Plex account check failed: %s", exception_summary(exc))
        return JsonResponse(
            {
                "state": "error",
                "error": "Could not verify the Plex account.",
            },
        )

    username = account_data.get("username")
    if username and username != plex_account.plex_username:
        plex_account.plex_username = username
        plex_account.save(update_fields=["plex_username"])

    return JsonResponse(
        {
            "state": "connected",
            "error": "",
        },
    )


@require_GET
def import_data_plex_sections(request):
    """Refresh cached Plex library sections for the import page in the background."""
    plex_account = _get_stored_plex_account(request.user)
    if not plex_account:
        return JsonResponse(
            {
                "sections": [],
                "error": "",
            },
        )

    sections, error = _refresh_cached_plex_sections(plex_account)
    return JsonResponse(
        {
            "sections": _decorate_plex_sections(sections, plex_account),
            "error": error or "",
        },
    )


def _backup_dir_status(user):
    """Return the user's backup directory, its file count, and host reachability.

    Matches the path integrations.exports.write_backup() actually writes to.
    Creates the directory if missing so it's browsable even before any export
    has run.
    """
    backup_dir = exports.backup_directory(user)
    file_count = sum(1 for entry in backup_dir.iterdir() if entry.is_file())
    return {
        "path": str(backup_dir),
        "file_count": file_count,
        "host_reachable": _mount_is_host_reachable(backup_dir),
        "destination": backup_status.destination_check(backup_dir),
        "freshness": backup_status.freshness(backup_status.CSV_EXPORT),
    }


def _mount_is_host_reachable(directory):
    """Whether a directory under a container mount actually reaches the host.

    os.path.ismount(directory) only catches the directory being the mount
    point itself; a custom BACKUP_DIR nested under a mounted parent (e.g.
    under FLOPPY_DATA_DIR) would wrongly read as ephemeral. Comparing st_dev
    against the container root instead catches a mount anywhere in the
    directory's ancestry, not just at that exact path.
    """
    in_container = Path("/.dockerenv").exists()
    return (not in_container) or (directory.stat().st_dev != Path("/").stat().st_dev)


def _db_snapshot_status():
    """Return the raw database snapshot directory, its file count, and status.

    Mirrors _backup_dir_status() for the #1053 disaster-recovery snapshots
    written by app.tasks_db_backup.write_database_snapshot, so the same page
    that explains CSV export can show whether a real database backup exists.
    """
    if not settings.USING_SQLITE_DATABASE:
        # PostgreSQL backups are operator-managed; Floppy cannot vouch for them.
        return {"supported": False}
    snapshot_dir = Path(settings.BACKUP_DIR) / "database"
    snapshot_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    file_count = sum(
        1
        for entry in snapshot_dir.glob("*.sqlite3")
        if entry.is_file() and not entry.is_symlink() and not entry.name.startswith(".")
    )
    return {
        "supported": True,
        "path": str(snapshot_dir),
        "file_count": file_count,
        "host_reachable": _mount_is_host_reachable(snapshot_dir),
        "enabled": settings.DB_SNAPSHOT_ENABLED,
        "destination": backup_status.destination_check(snapshot_dir),
        "freshness": backup_status.freshness(backup_status.SNAPSHOT),
    }


def _age_text(seconds):
    return (
        timesince(timezone.now() - timedelta(seconds=seconds))
        if seconds is not None
        else ""
    )


def _freshness_lines(freshness, destination):
    """Server-translated freshness lines; liveness is never reported as freshness."""
    lines = []
    if freshness["last_success_age_seconds"] is not None:
        lines.append(
            {
                "tone": "muted",
                "text": gettext("Last successful backup: %(name)s, %(age)s ago.")
                % {
                    "name": freshness["last_success_name"] or "",
                    "age": _age_text(freshness["last_success_age_seconds"]),
                },
            },
        )
    else:
        lines.append(
            {"tone": "warning", "text": gettext("No successful backup recorded yet.")}
        )
    if freshness["last_failure_age_seconds"] is not None:
        lines.append(
            {
                "tone": "warning" if freshness["failing"] else "muted",
                "text": gettext("Last failure: %(age)s ago. %(error)s")
                % {
                    "age": _age_text(freshness["last_failure_age_seconds"]),
                    "error": freshness["last_failure"] or "",
                },
            },
        )
    if not destination["writable"]:
        lines.append(
            {"tone": "warning", "text": gettext("The backup folder is not writable.")}
        )
    elif destination["free_bytes"] is not None:
        lines.append(
            {
                "tone": "muted",
                "text": gettext("%(free)s free in the backup folder.")
                % {"free": filesizeformat(destination["free_bytes"])},
            },
        )
    return lines


def backup_panel_props(backup, snapshot):
    """Sections for the shared BackupStatus component."""
    sections = [
        {
            "id": "csv",
            "intro": gettext("Scheduled exports save to:"),
            "path": backup["path"],
            "lines": _freshness_lines(backup["freshness"], backup["destination"]),
        },
    ]
    if not snapshot["supported"]:
        sections.append(
            {
                "id": "snapshot",
                "intro": gettext(
                    "PostgreSQL database backups are not managed by Floppy. "
                    "Configure and test pg_dump/pg_restore separately.",
                ),
                "path": "",
                "lines": [],
            },
        )
    else:
        lines = (
            _freshness_lines(snapshot["freshness"], snapshot["destination"])
            if snapshot["enabled"]
            else [
                {
                    "tone": "warning",
                    "text": gettext(
                        "Disabled: set DB_SNAPSHOT_ENABLED=true to enable."
                    ),
                }
            ]
        )
        sections.append(
            {
                "id": "snapshot",
                "intro": gettext(
                    "Database snapshot (same-host recovery point) saved to:"
                ),
                "path": snapshot["path"],
                "lines": lines,
            },
        )
    return sections


def export_data_context(request):
    """Return the existing file export and backup controls."""
    media_types = [
        mt.value
        for mt in MediaTypes
        if mt.value not in (MediaTypes.EPISODE.value, MediaTypes.SEASON.value)
    ]
    export_tasks = request.user.get_export_tasks()
    backup = _backup_dir_status(request.user)
    db_snapshot_status = _db_snapshot_status()
    return {
        "user": request.user,
        "media_types": media_types,
        "export_tasks": export_tasks,
        "backup_status": backup,
        "db_snapshot_status": db_snapshot_status,
        "backup_panel": backup_panel_props(backup, db_snapshot_status),
    }


@require_GET
def export_data(request):
    """Render the export data settings page."""
    return render(request, "users/export_data.html", export_data_context(request))


def _outbound_state(account):
    """Badge state for an outbound service account: off, waiting, attention or connected."""
    if account is None:
        return "off"
    if getattr(account, "is_pending", False):
        return "waiting"
    if not getattr(account, "is_connected", True) and not account.connection_broken:
        return "off"
    if account.connection_broken or account.last_error_message:
        return "attention"
    return "connected"


def mal_export_context(request, slug=None):
    """Return existing outbound settings, scoped to a provider when requested."""
    from integrations.simkl_views import simkl_status
    from integrations.tmdb_views import rating_sync_status
    from integrations.wetrakr_views import wetrakr_status

    user = request.user
    context = {"user": user, "outbound_services": []}
    if slug in (None, "mal", "myanimelist"):
        mal_account = getattr(user, "mal_account", None)
        schedule = None
        periodic_task = (
            PeriodicTask.objects.filter(
                Q(kwargs__contains=f'"user_id": {user.id},')
                | Q(kwargs__contains=f'"user_id": {user.id}' + "}"),
                task=tasks.MAL_FULL_SYNC_TASK_NAME,
            )
            .select_related("crontab")
            .first()
        )
        if periodic_task:
            schedule_info = helpers.get_export_next_run_info(periodic_task)
            if schedule_info:
                schedule = {
                    "task": periodic_task,
                    "last_run": periodic_task.last_run_at,
                    "next_run": schedule_info["next_run"],
                    "frequency": schedule_info["frequency"],
                }
        context.update(
            {
                "mal_account": mal_account,
                "mal_sync_configured": mal_sync.is_sync_configured(user),
                "mal_export_schedule": schedule,
                "mal_sync_initial": mal_sync.full_sync_report(mal_account)
                if mal_account
                else None,
                "mal_ignored_mappings": mal_sync.ignored_mappings(user)
                if mal_account
                else [],
                "mal_manual_mappings": mal_sync.manual_episode_mappings(user)
                if mal_account
                else [],
            }
        )
    if slug in (None, "tmdb"):
        tmdb_sync = rating_sync_status(user)
        context["tmdb_rating_sync"] = tmdb_sync
        context["outbound_services"].append(
            {
                "slug": "tmdb",
                "description": gettext("Ratings"),
                "state": _outbound_state(tmdb_sync["account"]),
                "body": "users/components/tmdb_rating_sync.html",
            }
        )
    if slug in (None, "wetrakr"):
        wetrakr_sync = wetrakr_status(user)
        context["wetrakr_sync"] = wetrakr_sync
        context["outbound_services"].append(
            {
                "slug": "wetrakr",
                "description": gettext("Plays, statuses and ratings"),
                "state": _outbound_state(wetrakr_sync["account"]),
                "body": "users/components/wetrakr_sync.html",
            }
        )
    if slug in (None, "simkl"):
        simkl_sync = simkl_status(user)
        context["simkl_sync"] = simkl_sync
        context["outbound_services"].append(
            {
                "slug": "simkl",
                "description": gettext("Plays"),
                "state": _outbound_state(simkl_sync["account"]),
                "body": "users/components/simkl_sync.html",
            }
        )
    return context


@require_GET
def mal_export(request):
    """Render the Sync to Trackers page: MyAnimeList, TMDb, WeTrakr and SIMKL."""
    return render(request, "users/mal_export.html", mal_export_context(request))


def _managed_user_payload(member, current_user):
    """Serialize one account for the React user-management page."""
    last_login = member.last_login
    return {
        "id": member.pk,
        "username": member.username,
        "email": member.email or "",
        "dateJoined": date_format(
            timezone.localtime(member.date_joined), "DATETIME_FORMAT"
        ),
        "lastLogin": (
            date_format(timezone.localtime(last_login), "DATETIME_FORMAT")
            if last_login
            else ""
        ),
        "isActive": member.is_active,
        "isSuperuser": member.is_superuser,
        "isDemo": member.is_demo,
        "isSelf": member.pk == current_user.pk,
        "canDelete": member.pk != current_user.pk
        and not _last_active_superuser(member),
    }


def _managed_users_labels():
    """Return translated copy rendered by the shared component."""
    return {
        "accounts": gettext("Accounts"),
        "overviewTitle": gettext("User accounts"),
        "overviewCopy": gettext(
            "Manage the accounts on this Floppy instance. Only superusers can see "
            "this page."
        ),
        "search": gettext("Search users"),
        "statusFilter": gettext("Status"),
        "statusAll": gettext("All statuses"),
        "statusActive": gettext("Active"),
        "statusInactive": gettext("Inactive"),
        "roleFilter": gettext("Role"),
        "roleAll": gettext("All roles"),
        "roleSuperuser": gettext("Superuser"),
        "roleUser": gettext("User"),
        "createTitle": gettext("Add a user"),
        "createCopy": gettext(
            "Create an account for someone else on this instance. Leave the "
            "password blank to create the account without one."
        ),
        "username": gettext("Username"),
        "email": gettext("Email"),
        "password": gettext("Password"),
        "passwordHelp": gettext(
            "Optional. The person can set their own password later."
        ),
        "createAction": gettext("Create user"),
        "createdStatus": gettext("User created."),
        "empty": gettext("No users match these filters."),
        "noUsers": gettext("No users have been created yet."),
        "never": gettext("Never"),
        "joined": gettext("Joined"),
        "lastLogin": gettext("Last login"),
        "active": gettext("Active"),
        "inactive": gettext("Inactive"),
        "superuser": gettext("Superuser"),
        "thisIsYou": gettext("This is you"),
        "activate": gettext("Activate"),
        "deactivate": gettext("Deactivate"),
        "makeSuperuser": gettext("Make superuser"),
        "removeSuperuser": gettext("Remove superuser"),
        "resetPassword": gettext("Set password"),
        "deleteUser": gettext("Delete"),
        "deleteTitle": gettext("Delete user?"),
        "deleteCopy": gettext(
            "This permanently deletes {username} and all of their tracked media, "
            "history, ratings, lists and settings. This cannot be undone."
        ),
        "cancel": gettext("Cancel"),
        "confirmDelete": gettext("Delete user"),
        "deleteStatus": gettext("User deleted."),
        "passwordTitle": gettext("Set a new password"),
        "passwordCopy": gettext(
            "Set a new password for {username}. Share it with them securely; they "
            "should change it after signing in."
        ),
        "newPassword": gettext("New password"),
        "savePassword": gettext("Save password"),
        "passwordStatus": gettext("Password updated."),
        "error": gettext("Something went wrong. Try again."),
        "close": gettext("Close"),
    }


def _managed_users_query():
    """Return real accounts for the superuser user-management page.

    Test, QA and automation accounts carry ``is_test_account`` and stay out of
    normal pickers; the management page follows the same exclusion.
    """
    return User.objects.filter(is_test_account=False).order_by(
        "-is_superuser", "username"
    )


def _managed_users_props(request):
    """Presentation props with no credentials or transport details."""
    members = _managed_users_query()
    return {
        "users": [_managed_user_payload(member, request.user) for member in members],
        "currentUserId": request.user.pk,
        "csrfToken": get_token(request),
        "labels": _managed_users_labels(),
        "urls": {
            "create": reverse("create_managed_user"),
            "update": reverse("update_managed_user", args=[0]).replace("/0/", "/{id}/"),
            "delete": reverse("delete_managed_user", args=[0]).replace("/0/", "/{id}/"),
            "password": reverse("set_managed_user_password", args=[0]).replace(
                "/0/", "/{id}/"
            ),
        },
    }


@require_GET
def manage_users(request):
    """Render the superuser-only user management settings page."""
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    return render(
        request,
        "users/manage_users.html",
        {
            "users_management": _managed_users_props(request),
            "managed_users": _managed_users_query(),
        },
    )


def _managed_users_json_error(message, status=400):
    """Return a JSON error the React page can display without a redirect."""
    return JsonResponse({"error": message}, status=status)


def _managed_users_json_body(request):
    """Decode a JSON request body, or return None when it is malformed."""
    try:
        return json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return None


def _managed_users_json_guard(request):
    """Require a superuser for every account-management write."""
    if not request.user.is_superuser:
        return _managed_users_json_error(
            gettext("Only superusers can manage users."), status=403
        )
    return None


@require_POST
def create_managed_user(request):
    """Create an account on behalf of a superuser."""
    denied = _managed_users_json_guard(request)
    if denied is not None:
        return denied
    payload = _managed_users_json_body(request)
    if payload is None:
        return _managed_users_json_error(gettext("Invalid request."))

    username = str(payload.get("username") or "").strip()
    email = str(payload.get("email") or "").strip()
    password = str(payload.get("password") or "")

    if not username:
        return _managed_users_json_error(gettext("Enter a username."))
    if len(username) > User._meta.get_field("username").max_length:
        return _managed_users_json_error(gettext("That username is too long."))
    try:
        UnicodeUsernameValidator()(username)
    except ValidationError:
        return _managed_users_json_error(
            gettext(
                "Usernames can only contain letters, numbers and @/./+/-/_ "
                "characters."
            )
        )
    if User.objects.filter(username__iexact=username).exists():
        return _managed_users_json_error(
            gettext("An account with that username already exists.")
        )
    if email:
        try:
            validate_email(email)
        except ValidationError:
            return _managed_users_json_error(gettext("Enter a valid email address."))
    if password:
        try:
            validate_password(password)
        except ValidationError as error:
            return _managed_users_json_error(" ".join(error.messages))

    member = User.objects.create_user(
        username=username, email=email, password=password or None
    )
    logger.info(
        "User account created by superuser %s: %s (id %s)",
        request.user.pk,
        member.username,
        member.pk,
    )
    return JsonResponse({"user": _managed_user_payload(member, request.user)})


@require_POST
def update_managed_user(request, user_id):
    """Change active or superuser status for one account."""
    denied = _managed_users_json_guard(request)
    if denied is not None:
        return denied
    member = get_object_or_404(User, pk=user_id, is_test_account=False)
    payload = _managed_users_json_body(request)
    if payload is None:
        return _managed_users_json_error(gettext("Invalid request."))

    field_map = {
        "isActive": "is_active",
        "isSuperuser": "is_superuser",
    }
    updates = {
        field_map[key]: bool(payload[key])
        for key in field_map
        if key in payload
    }
    if not updates:
        return _managed_users_json_error(gettext("Nothing to update."))

    if member.pk == request.user.pk:
        if updates.get("is_active") is False:
            return _managed_users_json_error(
                gettext("You cannot deactivate your own account.")
            )
        if updates.get("is_superuser") is False:
            return _managed_users_json_error(
                gettext("You cannot remove your own superuser access.")
            )
    if (
        member.is_superuser
        and member.is_active
        and (
            updates.get("is_superuser") is False
            or updates.get("is_active") is False
        )
        and _last_active_superuser(member)
    ):
        return _managed_users_json_error(
            gettext("Promote another account before changing the last superuser.")
        )

    if "is_superuser" in updates:
        updates["is_staff"] = updates["is_superuser"]

    for field, value in updates.items():
        setattr(member, field, value)
    member.save(update_fields=list(updates))
    logger.info(
        "User account updated by superuser %s: %s (id %s) fields %s",
        request.user.pk,
        member.username,
        member.pk,
        sorted(updates),
    )
    return JsonResponse({"user": _managed_user_payload(member, request.user)})


@require_POST
def set_managed_user_password(request, user_id):
    """Replace another account's password without ever disclosing the old one."""
    denied = _managed_users_json_guard(request)
    if denied is not None:
        return denied
    member = get_object_or_404(User, pk=user_id, is_test_account=False)
    payload = _managed_users_json_body(request)
    if payload is None:
        return _managed_users_json_error(gettext("Invalid request."))

    password = str(payload.get("password") or "")
    if not password:
        return _managed_users_json_error(gettext("Enter a new password."))
    try:
        validate_password(password, user=member)
    except ValidationError as error:
        return _managed_users_json_error(" ".join(error.messages))

    member.set_password(password)
    member.save(update_fields=["password"])
    logger.info(
        "Password reset by superuser %s for account %s (id %s)",
        request.user.pk,
        member.username,
        member.pk,
    )
    return JsonResponse({"message": gettext("Password updated.")})


@require_POST
def delete_managed_user(request, user_id):
    """Permanently delete another account and its scheduled work."""
    denied = _managed_users_json_guard(request)
    if denied is not None:
        return denied
    member = get_object_or_404(User, pk=user_id, is_test_account=False)
    if member.pk == request.user.pk:
        return _managed_users_json_error(
            gettext("You cannot delete your own account.")
        )
    if _last_active_superuser(member):
        return _managed_users_json_error(
            gettext("Promote another account before deleting the last superuser.")
        )

    member_id = member.pk
    username = member.username
    with transaction.atomic(), signals.deleting_account():
        PeriodicTask.objects.filter(**periodic_task_user_kwargs(member_id)).delete()
        member.delete()
    logger.info(
        "User account deleted by superuser %s: %s (id %s)",
        request.user.pk,
        username,
        member_id,
    )
    return JsonResponse({"deleted": member_id})


@require_GET
def advanced(request):
    """Render the advanced settings page."""
    image_stats = image_cache.cache_stats()
    archive_stats = local_archive.status()
    log_files = _log_files(Path(settings.LOG_FILE).name)
    bug_report_body = (
        f"**Floppy version:** {settings.VERSION}\n\n"
        "**Describe the issue:**\n\n\n"
        "**Steps to reproduce:**\n\n\n"
        "**Logs:** attach the file downloaded from Settings > Advanced > "
        "Download Sanitized Logs (administrators) or Download Diagnostic "
        "Report (everyone else)"
    )
    context = {
        "tmdb_proxy_configured": bool(request.user.tmdb_proxy_url),
        "image_caching_enabled": image_cache.is_enabled(),
        "image_caching_configured": image_cache.configured_enabled(),
        "image_cache_stats": image_stats,
        "image_cache_size": image_cache.format_bytes(image_stats["bytes"]),
        "archive_enabled": local_archive.is_enabled(),
        "archive_stats": archive_stats,
        "archive_size": image_cache.format_bytes(archive_stats["bytes"]),
        "bug_report_title": "[BUG] ",
        "bug_report_body": bug_report_body,
        "media_types": DELETABLE_MEDIA_TYPES,
        "logs_since": _first_log_time(log_files[0]) if log_files else "",
        "last_unclean_exit": parse_datetime(
            (run_state.read_state() or {}).get("last_unclean_at") or "",
        ),
    }
    context["advanced_props"] = build_advanced_props(request, context)
    context["server_port_props"] = build_server_port_props(request)
    return render(request, "users/advanced.html", context)


@require_POST
def update_image_cache(request):
    """Update the instance-wide image cache toggle for superusers."""
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    enabled = request.POST.get("image_caching_enabled") == "1"
    image_cache.set_enabled(enabled)
    message = f"External image caching {'enabled' if enabled else 'disabled'}."
    messages.success(request, message)
    if _wants_json(request):
        return JsonResponse({"message": message, "imageEnabled": enabled})
    return redirect("advanced")


@require_POST
def reconcile_local_archive(request):
    """Queue a bounded archive reconciliation for superusers."""
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    if not local_archive.is_enabled():
        message = "Local archive is off. Set LOCAL_ARCHIVE=true and restart Floppy."
        messages.error(request, message)
        if _wants_json(request):
            return JsonResponse({"message": message}, status=400)
        return redirect("advanced")
    queued = local_archive.request_reconcile(retry=True)
    message = (
        "Archive reconciliation queued."
        if queued
        else "Archive reconciliation is already queued; retry points were reset."
    )
    messages.success(request, message)
    if _wants_json(request):
        return JsonResponse({
            "message": message,
            "archive": _archive_json(local_archive.status()),
        })
    return redirect("advanced")


def _archive_json(summary):
    """Serialize archive status dates for the settings JSON clients."""
    payload = dict(summary)
    for key in ("last_scan_at", "last_reconcile_at"):
        value = payload.get(key)
        payload[key] = value.isoformat() if value else ""
    payload["size"] = image_cache.format_bytes(payload.get("bytes", 0))
    return payload


@require_POST
def clear_image_cache(request):
    """Clear all derived provider images for superusers."""
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    summary = image_cache.clear_cache()
    message = (
        f"Cleared {summary['removed_count']} cached image"
        f"{' ' if summary['removed_count'] == 1 else 's '}"
        f"({summary['removed_bytes']} bytes)."
    )
    messages.success(request, message)
    if _wants_json(request):
        stats = image_cache.cache_stats()
        return JsonResponse({
            "message": message,
            "imageCount": stats["count"],
            "imageSize": image_cache.format_bytes(stats["bytes"]),
        })
    return redirect("advanced")


def _log_files(name):
    """Return a log file in the log directory and its rotated backups, oldest first."""
    log_path = Path(settings.LOG_FILE).parent / name
    backups = sorted(
        (p for p in log_path.parent.glob(f"{name}.*") if p.suffix[1:].isdigit()),
        key=lambda p: int(p.suffix[1:]),
        reverse=True,
    )
    return [p for p in [*backups, log_path] if p.exists()]


def _first_log_time(path):
    """Return the timestamp on a log file's first line, e.g. 2026-10-02 13:39:14."""
    try:
        with path.open(errors="replace") as log:
            return log.readline()[1:20]
    except OSError:
        return ""


@require_GET
def export_logs(request):
    """Return recent application logs, with secrets redacted, as a text file.

    Streamed one line at a time: the logs can be tens of megabytes and the
    container this runs in may already be short of memory. After floppy.log come
    the process manager's log and any crash tracebacks (see config.run_state).
    """
    if not request.user.is_superuser:
        return HttpResponse(status=403)

    from app.log_safety import redact_secrets

    log_name = Path(settings.LOG_FILE).name
    sections = [(log_name, _log_files(log_name))]
    sections += [
        (n, _log_files(n))
        for n in ("restart-history.log", "supervisord.log", "faulthandler.log")
    ]

    def lines():
        for title, found in sections:
            paths = [path for path in found if path.stat().st_size]
            if not paths:
                continue
            if title != log_name:
                yield f"\n===== {title} =====\n"
            for path in paths:
                with path.open(encoding="utf-8", errors="replace") as log:
                    for line in log:
                        yield redact_secrets(line)

    filename = f"floppy-logs-{timezone.localtime():%Y%m%d-%H%M%S}.txt"
    response = StreamingHttpResponse(lines(), content_type="text/plain")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@require_GET
def export_diagnostics(request):
    """Return a sanitized diagnostic report any signed-in user may download.

    The full log stays superuser-only; see ``users.diagnostics``.
    """
    from users import diagnostics

    log_files = _log_files(Path(settings.LOG_FILE).name)
    report = diagnostics.build_report(
        logs_since=_first_log_time(log_files[0]) if log_files else "",
        last_unclean_exit=parse_datetime(
            (run_state.read_state() or {}).get("last_unclean_at") or "",
        ),
    )
    filename = f"floppy-diagnostics-{timezone.localtime():%Y%m%d-%H%M%S}.txt"
    response = HttpResponse(report, content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@require_GET
def whats_new(request):
    """Render the release notes fragment the About page loads in the background."""
    installed = release_notes.release_tag(settings.VERSION)
    releases = release_notes.get_releases()
    for release in releases or []:
        release["installed"] = release["tag"] == installed
        release["newer"] = release_notes.tag_sort_key(
            release["tag"],
        ) > release_notes.tag_sort_key(installed)
    if request.GET.get("format") == "json":
        return JsonResponse({"releases": releases or []})
    return render(
        request,
        "users/components/whats_new.html",
        {
            "releases": releases,
            "installed": installed,
            "releases_url": release_notes.RELEASES_PAGE_URL,
        },
    )


@require_GET
def about(request):
    """Render the about page."""
    return render(
        request,
        "users/about.html",
        {
            "user": request.user,
            "version": settings.VERSION,
            "commit": settings.COMMIT_SHA_SHORT,
            "about_props": build_about_props(request),
        },
    )


def _import_source_media_summary(user, sources=None):
    """Return media type/source/count rows the user has importer-tagged data for."""
    summary = []
    for media_type in MediaTypes.values:
        if media_type == MediaTypes.EPISODE.value:
            continue
        model = apps.get_model(app_label="app", model_name=media_type)
        scope = {"import_run__source__in": sources} if sources is not None else {}
        rows = (
            model.objects.filter(user=user, import_run__isnull=False, **scope)
            .values("import_run__source")
            .annotate(count=Count("id"))
            .order_by("import_run__source")
        )
        summary.extend(
            {
                "media_type": media_type,
                "source": row["import_run__source"],
                "count": row["count"],
            }
            for row in rows
        )
    return summary


@require_POST
def bulk_delete_by_import_source(request, media_type, source):
    """Permanently delete all of the user's media of one type from one import source.

    Unlike rollback_import_run (undo one run), this is a standing cleanup
    action across every run from that source -- e.g. "delete all Music
    imported from Last.fm" before re-importing from Koito. Irreversible.
    """
    if media_type == MediaTypes.EPISODE.value or media_type not in MediaTypes.values:
        messages.error(request, "Unknown media type.")
        return redirect(
            app_helpers.safe_return_url(
                request, request.POST.get("next"), reverse("import_data")
            )
        )

    if not ImportRun.objects.filter(user=request.user, source=source).exists():
        messages.error(request, "Unknown import source.")
        return redirect(
            app_helpers.safe_return_url(
                request, request.POST.get("next"), reverse("import_data")
            )
        )

    # A running import writes Music rows and re-creates trackers as it goes, so
    # deleting underneath it leaves rows the sweep has already walked past.
    # rollback_import_run refuses for the same reason.
    if ImportRun.objects.filter(
        user=request.user,
        source=source,
        status=ImportRun.Status.RUNNING,
    ).exists():
        messages.error(
            request,
            "Cancel the running import from this source before deleting it.",
        )
        return redirect(
            app_helpers.safe_return_url(
                request, request.POST.get("next"), reverse("import_data")
            )
        )

    model = apps.get_model(app_label="app", model_name=media_type)
    doomed = model.objects.filter(user=request.user, import_run__source=source)
    # Capture before the delete: the trackers are reached through these FKs.
    music_catalog_ids = (
        _music_catalog_ids_referenced_by(doomed)
        if media_type == MediaTypes.MUSIC.value
        else None
    )

    item_ids = list(doomed.values_list("item_id", flat=True))
    with bulk_media_delete(request.user, media_type, item_ids):
        deleted_count, _ = doomed.delete()

    if music_catalog_ids is not None:
        deleted_count += _sweep_untracked_music_containers(
            request.user,
            *music_catalog_ids,
        )

    # A finished run with no rows left has nothing to undo; do not offer it.
    if not _import_source_media_summary(request.user, sources={source}):
        ImportRun.objects.filter(user=request.user, source=source).exclude(
            status=ImportRun.Status.RUNNING,
        ).delete()
    cache.delete(f"import_source_media:{request.user.pk}")

    if deleted_count:
        messages.success(request, f"Permanently deleted {deleted_count} item(s).")
    else:
        messages.info(request, "Nothing to delete.")
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("import_data")
        )
    )


# Cap on ids per `__in` lookup. A >100k-scrobble library can reference more
# distinct artists/albums than SQLite allows query parameters in one statement.
_ID_LOOKUP_CHUNK = 500


# Music.artist is a nullable convenience FK ("can be derived via album"), so an
# artist can be reached either directly or only through the row's album.
_MUSIC_ARTIST_SOURCES = ("artist_id", "album__artist_id")


def _music_catalog_ids_referenced_by(music_queryset):
    """Return the (artist_ids, album_ids) a set of Music rows points at.

    Must be called before the rows are deleted.
    """
    artist_ids = set()
    for source_field in _MUSIC_ARTIST_SOURCES:
        artist_ids |= set(
            music_queryset.values_list(source_field, flat=True).distinct(),
        )
    album_ids = set(
        music_queryset.values_list("album_id", flat=True).distinct(),
    )
    return artist_ids - {None}, album_ids - {None}


def _sweep_untracked_music_containers(user, artist_ids, album_ids):
    """Delete the user's artist/album library rows left with no music behind them.

    ArtistTracker/AlbumTracker carry no import_run of their own, so they cannot
    be deleted by provenance the way Music rows can. Instead, of the artists and
    albums the deleted rows referenced, drop the trackers for those the user has
    no Music row for any more. Scoping to the referenced ids means an artist the
    user follows by hand, with no imported tracks, is never touched. An artist
    the user followed by hand *and* had imported tracks for does lose its
    tracker -- that is what "delete all my Last.fm music" asks for.
    """
    return _delete_untracked_trackers(
        ArtistTracker,
        "artist_id",
        user,
        artist_ids,
        source_fields=_MUSIC_ARTIST_SOURCES,
    ) + _delete_untracked_trackers(AlbumTracker, "album_id", user, album_ids)


def _delete_untracked_trackers(
    tracker_model,
    field,
    user,
    candidate_ids,
    *,
    source_fields=None,
):
    """Delete the user's tracker rows for candidate_ids with no Music row left.

    `source_fields` are the Music lookups that can still reach the tracked
    object. An artist keeps its tracker if any remaining row reaches it either
    way, so all of them have to be checked before deleting.
    """
    source_fields = source_fields or (field,)
    deleted = 0
    for chunk in batched(sorted(candidate_ids), _ID_LOOKUP_CHUNK):
        chunk_ids = set(chunk)
        still_tracked = set()
        for source_field in source_fields:
            still_tracked |= set(
                Music.objects.filter(
                    user=user,
                    **{f"{source_field}__in": chunk_ids},
                ).values_list(source_field, flat=True),
            )
        count, _ = tracker_model.objects.filter(
            user=user,
            **{f"{field}__in": chunk_ids - still_tracked},
        ).delete()
        deleted += count
    return deleted


@require_POST
def bulk_delete_by_media_type(request):
    """Permanently delete all of the requesting user's media of one type."""
    media_type = request.POST.get("media_type", "").strip().lower()
    if media_type not in DELETABLE_MEDIA_TYPES:
        messages.error(request, "Unknown media type.")
        return redirect("advanced")

    delete_metadata = request.POST.get("delete_metadata") == "true"

    media_querysets = _media_querysets_for_bulk_delete(request.user, media_type)
    companions = _companion_querysets_for_bulk_delete(request.user, media_type)
    media_count = sum(queryset.count() for queryset in media_querysets)
    companion_counts = [(noun, queryset.count()) for noun, queryset in companions]
    item_count = media_count + sum(count for _, count in companion_counts)

    # Companion querysets are not Item-backed, so they never contribute
    # candidate Item ids -- only the Media rows do.
    candidate_item_ids = (
        _candidate_item_ids_for_metadata_cleanup(media_querysets, media_type)
        if delete_metadata
        else set()
    )
    for queryset in media_querysets:
        queryset.delete()
    # Delete companions before orphan cleanup: _delete_orphaned_music_catalog
    # only drops Artist/Album rows that no tracker points at any more.
    for _, queryset in companions:
        queryset.delete()
    if media_type == MediaTypes.MUSIC.value:
        # Per-user music settings, not library rows -- cleared, but not counted
        # as deleted items.
        MusicReleasePreference.objects.filter(user=request.user).delete()

    metadata_count = 0
    if delete_metadata:
        # Not guarded on candidate_item_ids: a music library can be all
        # trackers and no Music rows, which yields no candidate Items but does
        # leave orphaned Artist/Album rows the checkbox promised to remove.
        metadata_count = _delete_orphaned_metadata(media_type, candidate_item_ids)

    if item_count:
        # Model post-delete signals invalidate runtime caches and schedule
        # refreshes. These payload clears ensure a just-deleted item cannot
        # remain visible in the user's cached History/Statistics/Discover UI.
        cache_management.clear_history_cache_for_user(request.user.id)
        cache_management.clear_statistics_cache_for_user(request.user.id)
        cache_management.clear_discover_cache_for_user(request.user.id)
        label = MediaTypes(media_type).label
        message = f"Permanently deleted {item_count} {label} item(s) from your library."
        breakdown = _bulk_delete_breakdown(media_type, media_count, companion_counts)
        if breakdown:
            message += f" ({breakdown})"
        if delete_metadata:
            message += f" Also removed {metadata_count} metadata entr{'y' if metadata_count == 1 else 'ies'}."
        messages.success(request, message)
        logger.info(
            "Permanently deleted %s %s items (metadata=%s, metadata_count=%s) for user %s",
            item_count,
            media_type,
            delete_metadata,
            metadata_count,
            request.user.id,
        )
    else:
        messages.info(request, "Nothing to delete for that media type.")

    return redirect("advanced")


def _media_querysets_for_bulk_delete(user, media_type):
    """Return the user-owned rows represented by a library media type."""
    if media_type == MediaTypes.ANIME.value:
        anime_model = apps.get_model(app_label="app", model_name="anime")
        tv_model = apps.get_model(app_label="app", model_name="tv")
        return [
            anime_model.all_objects.filter(user=user),
            tv_model.objects.filter(
                user=user,
                item__library_media_type=MediaTypes.ANIME.value,
            ),
        ]

    model = apps.get_model(app_label="app", model_name=media_type)
    queryset = model.objects.filter(user=user)
    if media_type == MediaTypes.TV.value:
        queryset = queryset.exclude(
            item__library_media_type=MediaTypes.ANIME.value,
        )
    return [queryset]


def _companion_querysets_for_bulk_delete(user, media_type):
    """Return (noun, queryset) pairs of a media type's non-Media per-user rows.

    Music is the only such type. Its library page does not list the Media rows:
    /medialist/music renders ArtistTracker (the default "artists" subview) and
    AlbumTracker ("albums"), and only the "tracks" subview shows Music itself.
    Those tracker models are not Media subclasses, so the
    apps.get_model(app_label="app", model_name=media_type) lookup in
    _media_querysets_for_bulk_delete cannot see them and a music wipe used to
    leave the whole visible library behind.
    """
    if media_type != MediaTypes.MUSIC.value:
        return []

    return [
        ("album", AlbumTracker.objects.filter(user=user)),
        ("artist", ArtistTracker.objects.filter(user=user)),
    ]


def _bulk_delete_breakdown(media_type, media_count, companion_counts):
    """Return a human-readable per-model breakdown, or "" when there is nothing to add.

    Only media types with companion rows get one -- for everything else the
    single total in the success message already says it all.
    """
    if not companion_counts:
        return ""

    media_noun = "track" if media_type == MediaTypes.MUSIC.value else "item"
    parts = [
        f"{count} {noun}{pluralize(count)}"
        for noun, count in [(media_noun, media_count), *companion_counts]
        if count
    ]
    return ", ".join(parts)


def _candidate_item_ids_for_metadata_cleanup(media_querysets, media_type):
    """Return Item ids that may become orphaned once media_querysets are deleted.

    Must be called before the querysets are deleted. TV/anime rows cascade-delete
    their Season and Episode rows, so those Items are candidates too even though
    they aren't directly represented by media_querysets.
    """
    item_ids = set()
    for queryset in media_querysets:
        item_ids.update(queryset.values_list("item_id", flat=True))

    if media_type in (MediaTypes.TV.value, MediaTypes.ANIME.value):
        season_model = apps.get_model(app_label="app", model_name="season")
        episode_model = apps.get_model(app_label="app", model_name="episode")
        for tv_queryset in media_querysets:
            seasons = season_model.objects.filter(related_tv__in=tv_queryset)
            item_ids.update(seasons.values_list("item_id", flat=True))
            item_ids.update(
                episode_model.objects.filter(
                    related_season__related_tv__in=tv_queryset,
                ).values_list("item_id", flat=True),
            )

    return item_ids


def _delete_orphaned_metadata(media_type, item_ids):
    """Delete Item rows (and music catalog rows) no longer tracked by anyone."""
    tracking_models = [apps.get_model(app_label="app", model_name=media_type)]
    if media_type in (MediaTypes.TV.value, MediaTypes.ANIME.value):
        tracking_models = [
            apps.get_model(app_label="app", model_name="tv"),
            apps.get_model(app_label="app", model_name="anime"),
            apps.get_model(app_label="app", model_name="season"),
            apps.get_model(app_label="app", model_name="episode"),
        ]

    orphaned_ids = set(item_ids)
    for model in tracking_models:
        manager = getattr(model, "all_objects", model.objects)
        orphaned_ids -= set(
            manager.filter(item_id__in=item_ids).values_list("item_id", flat=True),
        )

    # Count the Items themselves, not the cascade total: anything hanging off
    # an Item (canonical watch state, tags, credits) would otherwise inflate
    # the "metadata entries" the user is told about.
    _total, deleted_per_model = Item.objects.filter(id__in=orphaned_ids).delete()
    item_count = deleted_per_model.get(Item._meta.label, 0)

    if media_type == MediaTypes.MUSIC.value:
        item_count += _delete_orphaned_music_catalog()

    return item_count


def _delete_orphaned_music_catalog():
    """Delete Artist/Album catalog rows no longer referenced by anyone.

    Track has no independent lifecycle -- it cascades when its Album is deleted.
    """
    album_count, _ = Album.objects.filter(
        music_entries__isnull=True,
        trackers__isnull=True,
    ).delete()
    artist_count, _ = Artist.objects.filter(
        music_entries__isnull=True,
        trackers__isnull=True,
        albums__isnull=True,
        album_credits__isnull=True,
        members__isnull=True,
        bands__isnull=True,
    ).delete()
    return album_count + artist_count


@require_POST
def cancel_import_run(request, run_id):
    """Cancel a running import.

    Only covers importers that run as a single Celery task invocation
    (revoke(terminate=True) stops it outright, deployed worker pool is
    prefork so SIGTERM reaches the running task). Last.fm/Koito history
    backfills self-reschedule across many task invocations with no single
    task id to revoke against -- those are cancelled cooperatively instead
    (see cancel_requested on ImportRun).
    """
    from config.celery import app as celery_app

    run = get_object_or_404(ImportRun, id=run_id, user=request.user)

    if run.status != ImportRun.Status.RUNNING:
        messages.error(request, "This import is not running.")
        return redirect(
            app_helpers.safe_return_url(
                request, request.POST.get("next"), reverse("import_data")
            )
        )

    if run.task_id:
        celery_app.control.revoke(run.task_id, terminate=True)

    ImportRun.objects.filter(id=run.id).update(
        status=ImportRun.Status.CANCELLED,
        cancel_requested=True,
        finished_at=timezone.now(),
    )
    _reset_history_import_status(request.user, run.source)
    messages.success(request, "Import cancelled.")
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("import_data")
        )
    )


def _reset_history_import_status(user, source):
    """Leave a cancelled Last.fm/Koito backfill in a state the user can restart.

    Both keep their own queued/running status on the account, which a revoked
    task never clears, so the "Import full history" button would stay disabled.
    """
    from integrations.models import LastFMHistoryImportStatus

    if source not in {"lastfm", "koito"}:
        return

    # A queued continuation chunk belongs to a run that is still RUNNING; close
    # it so Recent Import Runs does not keep a stale entry.
    ImportRun.objects.filter(
        user=user,
        source=source,
        status=ImportRun.Status.RUNNING,
    ).update(
        status=ImportRun.Status.CANCELLED,
        cancel_requested=True,
        finished_at=timezone.now(),
    )

    if source == "lastfm":
        account = getattr(user, "lastfm_account", None)
    else:
        account = getattr(user, "koito_account", None)
    if account is None or not account.history_import_is_active:
        return

    account.history_import_status = LastFMHistoryImportStatus.FAILED
    account.history_import_last_error_message = "Cancelled by user."
    account.save(
        update_fields=["history_import_status", "history_import_last_error_message"],
    )
    if source == "koito":
        # A terminated worker never releases the lock, which would otherwise
        # block a restart until it goes stale.
        from integrations import koito_sync

        cache.delete(koito_sync.get_koito_history_import_lock_key(user.id))


@require_POST
def cancel_pending_import(request, task_id):
    """Cancel an import that is queued but has not started running.

    The row is claimed as REVOKED first, so a worker that starts afterwards
    sees it and stops (``FloppyTask.__call__``). A worker that started between
    the page load and the claim already reported STARTED, and is terminated
    like a running import.
    """
    from celery.result import AsyncResult

    from config.celery import app as celery_app

    pending = next(
        (
            result
            for result in request.user.get_import_tasks()["results"]
            if result.get("task_id") == task_id and result["status"] == states.PENDING
        ),
        None,
    )
    claimed = pending is not None and TaskResult.objects.filter(
        task_id=task_id,
        status=states.PENDING,
    ).update(status=states.REVOKED, date_done=timezone.now())
    if not claimed:
        messages.error(
            request,
            "This import is no longer queued. A running import can be cancelled "
            "from Recent Import Runs.",
        )
        return redirect(
            app_helpers.safe_return_url(
                request, request.POST.get("next"), reverse("import_data")
            )
        )

    already_started = AsyncResult(task_id).status == states.STARTED
    celery_app.control.revoke(task_id, terminate=already_started)
    if already_started:
        ImportRun.objects.filter(
            user=request.user,
            task_id=task_id,
            status=ImportRun.Status.RUNNING,
        ).update(
            status=ImportRun.Status.CANCELLED,
            cancel_requested=True,
            finished_at=timezone.now(),
        )
    _reset_history_import_status(request.user, pending["source"])
    messages.success(request, "Import cancelled.")
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("import_data")
        )
    )


@require_POST
def rollback_import_run(request, run_id):
    """Undo the media rows created or touched by one import run.

    Most media types are insert-only for a given run, so those rows are
    just deleted. Music is different: rows are mutated in place (progress
    incremented per scrobble), so a plain delete-by-run could destroy
    plays from other runs or manual entries sharing the same row -- it
    gets a history-based revert instead (see revert_music_import_run).
    """
    from app.services.music_scrobble import revert_music_import_run

    run = get_object_or_404(ImportRun, id=run_id, user=request.user)

    if run.status == ImportRun.Status.RUNNING:
        messages.error(request, "Cancel the import before rolling it back.")
        return redirect(
            app_helpers.safe_return_url(
                request, request.POST.get("next"), reverse("import_data")
            )
        )

    rollback_media_types = [
        media_type
        for media_type in MediaTypes.values
        if media_type not in (MediaTypes.EPISODE.value, MediaTypes.MUSIC.value)
    ]

    total_deleted = 0
    for media_type in rollback_media_types:
        model = apps.get_model(app_label="app", model_name=media_type)
        deleted_count, _ = model.objects.filter(
            user=request.user, import_run=run
        ).delete()
        total_deleted += deleted_count

    music_result = revert_music_import_run(run, request.user)
    total_deleted += music_result["deleted"]
    total_reverted = music_result["reverted"]

    # Netflix records episode plays (Episode is not a Media row) and parks
    # unresolved rows; undo both for this run. The run's TV/Season/Movie rows
    # were already deleted above, cascading through the shows it created, so
    # only plays under pre-existing shows are left.
    episode_count = 0
    pending_count = 0
    if run.source == "netflix":
        from app.models import Episode
        from integrations.models import NetflixPendingRow

        episodes = Episode.objects.filter(
            related_season__user=request.user, import_run=run
        )
        item_ids = list(episodes.values_list("item_id", flat=True))
        with bulk_media_delete(request.user, "episode", item_ids):
            episode_count, _ = episodes.delete()
        pending_count, _ = NetflixPendingRow.objects.filter(
            user=request.user, import_run=run
        ).delete()

    if (
        total_deleted
        or total_reverted
        or episode_count
        or pending_count
    ):
        parts = []
        if total_deleted:
            parts.append(f"removed {total_deleted} item(s)")
        if total_reverted:
            parts.append(f"reverted {total_reverted} play(s)")
        if episode_count:
            parts.append(f"removed {episode_count} episode play(s)")
        if pending_count:
            parts.append(f"removed {pending_count} pending row(s)")
        messages.success(request, f"Undo complete: {' and '.join(parts)}.")
    else:
        messages.info(request, "Nothing to remove for this import.")
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("import_data")
        )
    )


def _task_belongs_to_user(task, user):
    """Verify the parsed owner, including legacy Python-repr task kwargs."""
    return helpers.task_kwargs_belong_to_user(task.kwargs, user.pk)


def _schedule_form_redirect(request):
    """Return to the page that hosted the schedule form.

    The activity cards render inside an htmx fragment, so the posted ``next``
    or request path can point at the fragment itself. The Referer holds the
    containing page; fall back to ``next`` and then the import settings page.
    """
    return redirect(
        app_helpers.safe_return_url(
            request,
            request.headers.get("referer") or request.POST.get("next"),
            reverse("import_data"),
        )
    )


@require_POST
def delete_import_schedule(request):
    """Delete an import schedule."""
    task_name = request.POST.get("task_name")
    try:
        task = PeriodicTask.objects.get(name=task_name)
    except PeriodicTask.DoesNotExist:
        messages.error(request, "Import schedule not found.")
        return _schedule_form_redirect(request)

    # Last.fm polling is a single shared task covering every connected
    # user (it has no per-user kwargs), so it can never match the
    # kwargs__contains ownership check below. "Deleting" it for one user
    # can only mean disconnecting that user's account.
    if task.task == "Poll Last.fm for all users":
        LastFMAccount.objects.filter(user=request.user).delete()
        messages.info(request, "Disconnected Last.fm.")
        return _schedule_form_redirect(request)

    if not _task_belongs_to_user(task, request.user):
        messages.error(request, "Import schedule not found.")
        return _schedule_form_redirect(request)

    if task.task == WATCHLIST_TASK_NAME:
        PlexAccount.objects.filter(user=request.user).update(
            watchlist_sync_enabled=False,
        )
    if task.task == plex_import.MARK_WATCHED_TASK_NAME:
        PlexAccount.objects.filter(user=request.user).update(
            mark_watched_sync_enabled=False,
        )
    task.delete()
    messages.success(request, "Import schedule deleted.")
    return _schedule_form_redirect(request)


@require_POST
def edit_import_schedule(request):
    """Change the cadence of an existing periodic import schedule."""
    import datetime as dt

    from django_celery_beat.models import CrontabSchedule, IntervalSchedule

    task_name = request.POST.get("task_name")
    try:
        task = PeriodicTask.objects.select_related("crontab", "interval").get(
            name=task_name
        )
    except PeriodicTask.DoesNotExist:
        messages.error(request, "Import schedule not found.")
        return _schedule_form_redirect(request)

    # The shared Last.fm poll covers every connected user; one user cannot
    # retime it for everyone else.
    if task.task == "Poll Last.fm for all users" or not _task_belongs_to_user(
        task, request.user
    ):
        messages.error(request, "Import schedule not found.")
        return _schedule_form_redirect(request)

    frequency = request.POST.get("frequency", "")
    minutes = helpers.schedule_frequency_minutes(frequency)
    if minutes is None and frequency not in helpers.SCHEDULE_DAY_OF_WEEK:
        messages.error(request, "Invalid import frequency.")
        return _schedule_form_redirect(request)

    task.interval = None
    task.crontab = None
    task.clocked = None
    task.solar = None
    task.one_off = False
    if minutes is not None:
        task.interval, _ = IntervalSchedule.objects.get_or_create(
            every=minutes,
            period=IntervalSchedule.MINUTES,
        )
        # Reseed the interval anchor so the new cadence starts cleanly.
        task.last_run_at = None
        task.start_time = timezone.now()
    else:
        try:
            parsed_time = dt.datetime.strptime(  # noqa: DTZ007  # date-only value; no timezone applies
                request.POST.get("time") or "00:00", "%H:%M"
            ).time()
        except ValueError:
            messages.error(request, "Invalid import time.")
            return _schedule_form_redirect(request)
        task.crontab, _ = CrontabSchedule.objects.get_or_create(
            hour=parsed_time.hour,
            minute=parsed_time.minute,
            day_of_week=helpers.SCHEDULE_DAY_OF_WEEK[frequency],
            timezone=timezone.get_default_timezone(),
        )
    # The task name keeps its original cadence text; identity lookups and the
    # displayed schedule read the task/schedule objects, not the name.
    task.save()
    messages.success(request, "Import schedule updated.")
    return _schedule_form_redirect(request)


@require_POST
def create_export_schedule(request):
    """Create a one-time export or a recurring scheduled export."""
    import datetime as dt

    from django_celery_beat.models import CrontabSchedule

    if request.user.is_demo:
        messages.error(request, "This section is view-only for demo accounts.")
        return redirect("export_data")

    frequency = request.POST.get("frequency", "once")
    export_time = request.POST.get("time", "03:00")
    selected_media_types = request.POST.getlist("media_types") or request.POST.getlist(
        "media_types_checkboxes"
    )
    include_lists = request.POST.get("include_lists") == "on"
    include_collection = request.POST.get("include_collection") == "on"

    if not selected_media_types and not (include_lists or include_collection):
        messages.error(
            request,
            "Select at least one media type, Custom Lists, or Collection to export.",
        )
        return redirect("export_data")

    media_types = selected_media_types or []

    def build_export_response():
        now = timezone.localtime()
        return StreamingHttpResponse(
            streaming_content=exports.generate_rows(
                request.user,
                media_types=media_types,
                include_lists=include_lists,
                include_collection=include_collection,
            ),
            content_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="floppy_{now}.csv"'},
        )

    if frequency == "once":
        logger.info("User %s started one-time CSV export", request.user.username)
        return build_export_response()

    try:
        parsed_time = dt.datetime.strptime(export_time, "%H:%M").time()  # noqa: DTZ007  # date-only value; no timezone applies
    except ValueError:
        messages.error(request, "Invalid export time.")
        return redirect("export_data")

    if frequency == "daily":
        day_of_week = "*"
    elif frequency == "2days":
        day_of_week = "*/2"
    elif frequency == "weekly":
        day_of_week = "0"  # Sunday
    else:
        messages.error(request, "Invalid export frequency.")
        return redirect("export_data")

    crontab, _ = CrontabSchedule.objects.get_or_create(
        hour=parsed_time.hour,
        minute=parsed_time.minute,
        day_of_week=day_of_week,
        timezone=timezone.get_default_timezone(),
    )

    task_kwargs = {
        "user_id": request.user.id,
        "media_types": media_types,
        "include_lists": include_lists,
        "include_collection": include_collection,
    }

    # A user can have several schedules at once (e.g. daily watch history,
    # weekly lists, monthly collection); only reject an exact duplicate -
    # same content and same cadence - rather than any second schedule.
    existing_schedules = PeriodicTask.objects.filter(
        task="Scheduled backup export",
        **periodic_task_user_kwargs(request.user.id),
        enabled=True,
        crontab=crontab,
    )
    for schedule in existing_schedules:
        existing_kwargs = json.loads(schedule.kwargs)
        if (
            sorted(existing_kwargs.get("media_types") or []) == sorted(media_types)
            and existing_kwargs.get("include_lists") == include_lists
            and existing_kwargs.get("include_collection") == include_collection
        ):
            messages.error(
                request,
                "An identical backup schedule already exists.",
            )
            return redirect("export_data")

    task_name = (
        f"Backup export for {request.user.username} at {parsed_time} {frequency} "
        f"({uuid.uuid4().hex[:8]})"
    )
    PeriodicTask.objects.create(
        name=task_name,
        task="Scheduled backup export",
        crontab=crontab,
        kwargs=json.dumps(task_kwargs),
        start_time=timezone.now(),
        enabled=True,
    )

    logger.info(
        "User %s created recurring export schedule (%s) and started CSV export",
        request.user.username,
        frequency,
    )
    return build_export_response()


@require_POST
def delete_export_schedule(request):
    """Delete a scheduled backup export."""
    task_name = request.POST.get("task_name")
    try:
        task = PeriodicTask.objects.get(
            name=task_name,
            **periodic_task_user_kwargs(request.user.id),
        )
        task.delete()
        messages.success(request, "Backup schedule deleted.")
    except PeriodicTask.DoesNotExist:
        messages.error(request, "Backup schedule not found.")
    return redirect("export_data")


def integration_token_context(user):
    """Return the named-token context for the integrations page."""
    return {
        "integration_tokens": list(
            IntegrationToken.objects.filter(
                user=user, client_identifier="", revoked_at__isnull=True
            ).order_by("-created_at"),
        ),
        "integration_scope_choices": [
            {
                "value": scope,
                "description": description,
                "default": scope in DEFAULT_INTEGRATION_SCOPES,
            }
            for scope, description in sorted(api_scopes.SCOPE_DESCRIPTIONS.items())
        ],
        "integration_tracking_preset_json": json.dumps(
            list(DEFAULT_INTEGRATION_SCOPES),
        ),
        "catalog_grants": list(
            CatalogGrant.objects.filter(
                user=user,
                revoked_at__isnull=True,
            ).order_by("-created_at"),
        ),
    }


@require_POST
def create_catalog_grant(request):
    """Mint a revocable add-on install credential."""
    name = (request.POST.get("name") or "").strip()[:MAX_TOKEN_NAME_LENGTH]
    if not name:
        messages.error(request, "Give the install a name so you can recognise it.")
        return redirect(
            reverse("provider_detail", args=["stremio"]) + "?tab=connection"
        )

    allow_playback_start = request.POST.get("allow_playback_start") == "on"
    grant, _token = CatalogGrant.generate(
        user=request.user,
        name=name,
        allow_playback_start=allow_playback_start,
    )
    messages.success(request, f"Created add-on install '{grant.name}'.")
    return redirect(reverse("provider_detail", args=["stremio"]) + "?tab=connection")


@require_POST
def revoke_catalog_grant(request, grant_id):
    """Revoke one add-on install credential."""
    grant = get_object_or_404(
        CatalogGrant,
        pk=grant_id,
        user=request.user,
        revoked_at__isnull=True,
    )
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    messages.success(request, f"Revoked add-on install '{grant.name}'.")
    return redirect(reverse("provider_detail", args=["stremio"]) + "?tab=connection")


@require_POST
def create_integration_token(request):
    """Mint a named, scoped API token and show its secret once."""
    name = (request.POST.get("name") or "").strip()[:MAX_TOKEN_NAME_LENGTH]
    if not name:
        messages.error(request, "Give the token a name so you can recognise it later.")
        return redirect("access_tokens")

    requested = request.POST.getlist("scopes")
    scopes = [scope for scope in requested if scope in api_scopes.ALL_SCOPES]
    if not scopes:
        messages.error(request, "Select at least one permission for the token.")
        return redirect("access_tokens")

    expires_at = None
    raw_expiry = (request.POST.get("expires_in_days") or "").strip()
    if raw_expiry:
        try:
            days = int(raw_expiry)
        except ValueError:
            messages.error(request, "Expiry must be a number of days.")
            return redirect("access_tokens")
        if days < 1:
            messages.error(request, "Expiry must be at least one day.")
            return redirect("access_tokens")
        expires_at = timezone.now() + timedelta(days=days)

    token, raw_token = IntegrationToken.generate(
        user=request.user,
        name=name,
        scopes=scopes,
        expires_at=expires_at,
    )
    # Never logged and never stored: the session is the one delivery channel.
    request.session[NEW_TOKEN_SESSION_KEY] = {
        "name": token.name,
        "secret": raw_token,
    }
    messages.success(request, f"Created token '{token.name}'.")
    return redirect("access_tokens")


@require_POST
def revoke_integration_token(request, token_id):
    """Revoke one of the user's named tokens."""
    token = get_object_or_404(
        IntegrationToken,
        pk=token_id,
        user=request.user,
        revoked_at__isnull=True,
    )
    token.revoked_at = timezone.now()
    token.save(update_fields=["revoked_at"])
    messages.success(request, f"Revoked token '{token.name}'.")
    return redirect("access_tokens")


@require_POST
def regenerate_token(request):
    """Regenerate the token for the user."""
    while True:
        try:
            request.user.regenerate_token()
            messages.success(request, "Token regenerated successfully.")
            break
        except IntegrityError:
            continue
    return redirect("access_tokens")


@require_POST
def update_plex_usernames(request):
    """Update the Plex usernames for the user."""
    usernames = request.POST.get("plex_usernames", "")
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["plex"]) + "?tab=tracking",
    )

    username_list = [u.strip() for u in usernames.split(",") if u.strip()]

    seen = set()
    deduplicated_usernames = [
        u for u in username_list if not (u in seen or seen.add(u))
    ]

    # Reconstruct with comma-space separation
    cleaned_usernames = ", ".join(deduplicated_usernames)

    if cleaned_usernames != request.user.plex_usernames:
        request.user.plex_usernames = cleaned_usernames
        request.user.save(update_fields=["plex_usernames"])
        messages.success(request, "Plex usernames updated successfully")

    return redirect(redirect_target)


@require_POST
def update_plex_mark_watched(request):
    """Turn the Plex manual watched-mark sync on or off for the user."""
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["plex"]) + "?tab=import",
    )
    account = getattr(request.user, "plex_account", None)
    if not account:
        messages.error(request, "Connect Plex before changing this setting.")
        return redirect(redirect_target)

    plex_import.set_mark_watched_sync(
        account,
        enabled="plex_mark_watched_enabled" in request.POST,
    )
    messages.success(request, "Plex watched settings updated successfully")
    return redirect(redirect_target)


@require_POST
def update_jellyfin_webhook_events(request):
    """Update optional Jellyfin webhook event handling for the user."""
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["jellyfin"]) + "?tab=tracking",
    )
    request.user.jellyfin_mark_played_enabled = (
        "jellyfin_mark_played_enabled" in request.POST
    )
    request.user.jellyfin_mark_unplayed_enabled = (
        "jellyfin_mark_unplayed_enabled" in request.POST
    )
    request.user.save(
        update_fields=[
            "jellyfin_mark_played_enabled",
            "jellyfin_mark_unplayed_enabled",
        ],
    )
    messages.success(request, "Jellyfin webhook settings updated successfully")

    return redirect(redirect_target)


@require_POST
def update_group_scrobbled_anime(request):
    """Toggle converting flat MAL anime to per-episode tracking on scrobble."""
    request.user.group_scrobbled_anime = request.POST.get("enabled") == "true"
    request.user.save(update_fields=["group_scrobbled_anime"])
    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("provider_activity")
        )
    )


def _plex_library_values(account):
    """Return the library keys currently available through a Plex account."""
    if not account or not account.plex_token:
        return set()

    return {
        f"{section.get('machine_identifier')}::{section.get('id')}"
        for section in (account.sections or [])
        if section.get("machine_identifier") and section.get("id")
    }


@require_POST
def update_plex_webhook_share(request):
    """Create or update one owner-managed Plex webhook share."""
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["plex"]) + "?tab=tracking",
    )
    user = request.user
    plex_account = getattr(user, "plex_account", None)
    if not plex_account or not plex_account.plex_token:
        messages.error(request, "Connect Plex before sharing its webhook.")
        return redirect(redirect_target)

    share_id = request.POST.get("plex_webhook_share_id")
    if share_id:
        share = get_object_or_404(
            PlexWebhookShare.objects.select_related("recipient"),
            pk=share_id,
            owner=user,
        )
        recipient = share.recipient
    else:
        recipient = get_object_or_404(
            User,
            pk=request.POST.get("plex_webhook_share_recipient"),
            is_active=True,
            is_demo=False,
            is_test_account=False,
        )
        if recipient == user:
            messages.error(request, "You cannot share a Plex webhook with yourself.")
            return redirect(redirect_target)
        share = PlexWebhookShare(owner=user, recipient=recipient)

    submitted_usernames = [
        username.strip()
        for username in request.POST.get("plex_webhook_share_username", "").split(",")
        if username.strip()
    ]
    plex_usernames = []
    seen_usernames = set()
    for username in submitted_usernames:
        normalized_username = username.casefold()
        if normalized_username not in seen_usernames:
            seen_usernames.add(normalized_username)
            plex_usernames.append(username)

    if not plex_usernames:
        messages.error(request, "Enter one or more Plex usernames for this share.")
        return redirect(redirect_target)

    duplicate_usernames = {username.casefold() for username in plex_usernames}
    existing_shares = (
        PlexWebhookShare.objects.filter(owner=user)
        .exclude(pk=share.pk or None)
        .values_list("plex_username", flat=True)
    )
    if any(
        duplicate_usernames
        & {
            username.strip().casefold()
            for username in existing_username.split(",")
            if username.strip()
        }
        for existing_username in existing_shares
    ):
        messages.error(
            request,
            "One or more Plex usernames are already assigned to another shared profile.",
        )
        return redirect(redirect_target)

    valid_library_values = _plex_library_values(plex_account)
    selected_libraries = []
    seen_libraries = set()
    for raw_library in request.POST.getlist("plex_webhook_share_libraries"):
        library = raw_library.strip()
        if library and library not in seen_libraries:
            seen_libraries.add(library)
            selected_libraries.append(library)

    invalid_libraries = set(selected_libraries) - valid_library_values
    if invalid_libraries:
        messages.error(request, "One or more selected Plex libraries are invalid.")
        return redirect(redirect_target)

    share.plex_username = ", ".join(plex_usernames)
    share.allowed_libraries = (
        None
        if "plex_webhook_share_all_libraries" in request.POST
        else selected_libraries
    )
    share.save()
    messages.success(
        request,
        f"Plex webhook shared with {recipient.username}. They must enable it from Integrations.",
    )
    return redirect(redirect_target)


@require_POST
def toggle_plex_webhook_share(request):
    """Enable or disable a received Plex webhook share."""
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["plex"]) + "?tab=tracking",
    )
    share = get_object_or_404(
        PlexWebhookShare.objects.select_related("owner"),
        pk=request.POST.get("plex_webhook_share_id"),
        recipient=request.user,
    )
    enabled = request.POST.get("enabled") == "1"
    if enabled:
        owner_account = getattr(share.owner, "plex_account", None)
        if not owner_account or not owner_account.plex_token:
            messages.error(request, "The Plex owner is not currently connected.")
            return redirect(redirect_target)

    share.recipient_enabled = enabled
    share.save(update_fields=["recipient_enabled", "updated_at"])
    messages.success(
        request,
        "Shared Plex webhook enabled." if enabled else "Shared Plex webhook disabled.",
    )
    return redirect(redirect_target)


@require_POST
def delete_plex_webhook_share(request):
    """Revoke one owner-managed Plex webhook share."""
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["plex"]) + "?tab=tracking",
    )
    share = get_object_or_404(
        PlexWebhookShare,
        pk=request.POST.get("plex_webhook_share_id"),
        owner=request.user,
    )
    recipient_name = share.recipient.username
    share.delete()
    messages.success(request, f"Plex webhook access revoked for {recipient_name}.")
    return redirect(redirect_target)


@require_POST
def update_plex_webhook_libraries(request):
    """Update selected Plex libraries allowed for webhook events."""
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["plex"]) + "?tab=tracking",
    )
    selected_libraries = request.POST.getlist("plex_webhook_libraries")

    deduplicated_libraries: list[str] = []
    seen: set[str] = set()
    for library in selected_libraries:
        value = (library or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        deduplicated_libraries.append(value)

    plex_account = getattr(request.user, "plex_account", None)
    valid_library_values: list[str] = []
    if plex_account and plex_account.plex_token:
        sections = plex_account.sections or []
        for section in sections:
            machine_identifier = section.get("machine_identifier")
            section_id = section.get("id")
            if machine_identifier and section_id:
                valid_library_values.append(f"{machine_identifier}::{section_id}")

    if valid_library_values:
        deduplicated_libraries = [
            value for value in deduplicated_libraries if value in valid_library_values
        ]

    request.user.plex_webhook_libraries = deduplicated_libraries
    request.user.save(update_fields=["plex_webhook_libraries"])
    messages.success(request, "Plex webhook libraries updated successfully")
    return redirect(redirect_target)


# kept: URL name, matches urls.py route (see plan)
@login_required
@require_POST
def update_jellyseerr_settings(request):
    """Update Seerr integration settings for the current user."""
    redirect_target = app_helpers.safe_return_url(
        request,
        request.POST.get("next"),
        reverse("provider_detail", args=["seerr"]) + "?tab=tracking",
    )
    user = request.user

    # kept: reads/writes the unrenamed jellyseerr_* model fields
    raw_enabled = request.POST.get("jellyseerr_enabled")
    if raw_enabled is None:
        enabled = False
    else:
        enabled = str(raw_enabled).strip().lower() in {
            "on",
            "1",
            "true",
            "yes",
            "enabled",
        }

    raw_trigger = (request.POST.get("jellyseerr_trigger_statuses") or "").strip()
    raw_allowed = (request.POST.get("jellyseerr_allowed_usernames") or "").strip()
    default_status = (request.POST.get("jellyseerr_default_added_status") or "").strip()

    # Validate + normalize default status
    valid_default_statuses = {Status.PLANNING.value, Status.IN_PROGRESS.value}
    if default_status not in valid_default_statuses:
        default_status = Status.PLANNING.value

    # Normalize trigger statuses: "pending, processing" -> "PENDING,PROCESSING"
    valid_seerr_statuses = {
        "UNKNOWN",
        "PENDING",
        "PROCESSING",
        "PARTIALLY_AVAILABLE",
        "AVAILABLE",
    }

    if raw_trigger:
        tokens = [t.strip().upper() for t in raw_trigger.split(",") if t.strip()]
        unknown = [t for t in tokens if t not in valid_seerr_statuses]
        if unknown:
            messages.error(
                request,
                "Seerr trigger statuses contain invalid values: "
                + ", ".join(unknown)
                + ". Valid: "
                + ", ".join(sorted(valid_seerr_statuses)),
            )
            return redirect(
                app_helpers.safe_return_url(
                    request,
                    request.POST.get("next") or request.META.get("HTTP_REFERER"),
                    reverse("provider_detail", args=["seerr"]) + "?tab=tracking",
                ),
            )
        trigger_statuses = ",".join(tokens)
    else:
        # Blank means "default behaviour" (processor skips UNKNOWN)
        trigger_statuses = ""

    # Normalize allowed usernames: " bob, alice " -> "bob,alice"
    if raw_allowed:
        allowed_tokens = [t.strip() for t in raw_allowed.split(",") if t.strip()]
        allowed_usernames = ",".join(allowed_tokens)
    else:
        allowed_usernames = ""

    # Requesting from Floppy: URL + API key + Seerr user (#772).
    from integrations.imports.helpers import (
        MediaImportError,
        decrypt_or_raise,
        encrypt,
    )

    seerr_url = (request.POST.get("seerr_url") or "").strip().rstrip("/")
    if seerr_url:
        # Not URLValidator: it refuses bare LAN/Docker hosts like http://seerr:5055.
        parsed = urlparse(seerr_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            messages.error(request, "Seerr URL must be an http(s) address.")
            return redirect(redirect_target)
    raw_api_key = (request.POST.get("seerr_api_key") or "").strip()
    seerr_username = (request.POST.get("seerr_username") or "").strip()
    seerr_user_id = None
    # Every request is attributed to a real Seerr user, so it gets that user's
    # permissions, quotas and approval flow instead of the API key owner's.
    # Resolving the name here also proves the URL and key work.
    unchanged = (
        seerr_url == user.seerr_url
        and seerr_username == user.seerr_username
        and not raw_api_key
        and user.seerr_user_id
    )
    if unchanged:
        # Saving the webhook half of this form must not depend on Seerr being up.
        seerr_user_id = user.seerr_user_id
    elif seerr_url:
        if not seerr_username:
            messages.error(
                request, "A Seerr username is required to request from Seerr."
            )
            return redirect(redirect_target)
        try:
            api_key = raw_api_key or decrypt_or_raise(user.seerr_api_key)
            seerr_user_id = seerr_api.SeerrClient(seerr_url, api_key).find_user_id(
                seerr_username
            )
        except (seerr_api.SeerrError, MediaImportError) as error:
            messages.error(request, f"Seerr settings not saved: {error}")
            return redirect(redirect_target)

    # Save
    user.jellyseerr_enabled = enabled
    user.jellyseerr_trigger_statuses = trigger_statuses
    user.jellyseerr_allowed_usernames = allowed_usernames
    user.jellyseerr_default_added_status = default_status
    user.seerr_url = seerr_url
    # A blank key keeps the stored one; clearing the URL disconnects.
    if not seerr_url:
        user.seerr_api_key = ""
    elif raw_api_key:
        user.seerr_api_key = encrypt(raw_api_key)
    user.seerr_username = seerr_username if seerr_url else ""
    user.seerr_user_id = seerr_user_id
    user.save(
        update_fields=[
            "jellyseerr_enabled",
            "jellyseerr_trigger_statuses",
            "jellyseerr_allowed_usernames",
            "jellyseerr_default_added_status",
            "seerr_url",
            "seerr_api_key",
            "seerr_username",
            "seerr_user_id",
        ],
    )

    messages.success(request, "Seerr settings saved.")
    return redirect(
        app_helpers.safe_return_url(
            request,
            request.POST.get("next") or request.META.get("HTTP_REFERER"),
            reverse("provider_detail", args=["seerr"]) + "?tab=tracking",
        ),
    )


@require_POST
def clear_search_cache(request):
    """Clear all cached search entries."""
    deleted = cache_management.clear_search_cache()

    message = (
        f"Successfully cleared {deleted} search entr{pluralize(deleted, 'y,ies')}"
    )
    messages.success(request, message)
    logger.info(
        "Successfully cleared %s search entries",
        deleted,
    )
    if _wants_json(request):
        return JsonResponse({"message": message})
    return redirect("advanced")


@require_POST
def clear_history_cache(request):
    """Clear the requesting user's cached History day/index payloads."""
    deleted = cache_management.clear_history_cache_for_user(request.user.id)

    message = (
        f"Successfully cleared {deleted} history cache "
        f"entr{pluralize(deleted, 'y,ies')}"
    )
    messages.success(request, message)
    logger.info(
        "Successfully cleared %s history cache entries for user %s",
        deleted,
        request.user.id,
    )
    if _wants_json(request):
        return JsonResponse({"message": message})
    return redirect("advanced")


@require_POST
def clear_statistics_cache(request):
    """Clear the requesting user's cached Statistics page/day payloads."""
    deleted = cache_management.clear_statistics_cache_for_user(request.user.id)

    message = (
        f"Successfully cleared {deleted} statistics cache "
        f"entr{pluralize(deleted, 'y,ies')}"
    )
    messages.success(request, message)
    logger.info(
        "Successfully cleared %s statistics cache entries for user %s",
        deleted,
        request.user.id,
    )
    if _wants_json(request):
        return JsonResponse({"message": message})
    return redirect("advanced")


@require_POST
def clear_discover_cache(request):
    """Clear the requesting user's cached Discover rows/taste profile."""
    deleted = cache_management.clear_discover_cache_for_user(request.user.id)

    message = (
        f"Successfully cleared {deleted} discover cache "
        f"entr{pluralize(deleted, 'y,ies')}"
    )
    messages.success(request, message)
    logger.info(
        "Successfully cleared %s discover cache entries for user %s",
        deleted,
        request.user.id,
    )
    if _wants_json(request):
        return JsonResponse({"message": message})
    return redirect("advanced")


@require_POST
def clear_all_caches(request):
    """Clear every clearable cache: search (instance-wide) plus this user's own."""
    deleted = cache_management.clear_search_cache()
    deleted += cache_management.clear_history_cache_for_user(request.user.id)
    deleted += cache_management.clear_statistics_cache_for_user(request.user.id)
    deleted += cache_management.clear_discover_cache_for_user(request.user.id)

    message = (
        f"Successfully cleared {deleted} cache entr{pluralize(deleted, 'y,ies')} "
        "across search, history, statistics, and discover"
    )
    messages.success(request, message)
    logger.info(
        "Successfully cleared %s total cache entries (all caches) for user %s",
        deleted,
        request.user.id,
    )
    if _wants_json(request):
        return JsonResponse({"message": message})
    return redirect("advanced")


@require_POST
def update_tmdb_proxy(request):
    """Update or clear the instance-wide TMDB outbound proxy URL for superusers."""
    if not request.user.is_superuser:
        return HttpResponse(status=403)
    from app.providers.services import TMDB_PROXY_CACHE_KEY
    from integrations.imports.helpers import encrypt

    proxy_url = request.POST.get("tmdb_proxy_url", "").strip()

    request.user.tmdb_proxy_url = encrypt(proxy_url) if proxy_url else ""
    request.user.save(update_fields=["tmdb_proxy_url"])
    cache.delete(TMDB_PROXY_CACHE_KEY)

    messages.success(
        request,
        "TMDB proxy updated successfully" if proxy_url else "TMDB proxy removed",
    )

    return redirect(
        app_helpers.safe_return_url(
            request, request.POST.get("next"), reverse("advanced")
        )
    )


# Form fields that describe the save request itself, not the media list view.
_SAVED_VIEW_SKIP_PARAMS = frozenset(
    {"csrfmiddlewaretoken", "edit_smart_rules", "media_type", "name", "page", "saved_view"},
)


# The History filter window controls these; everything else in the address
# (paging, one-off drill-downs such as an artist) is not part of a saved view.
_HISTORY_VIEW_PARAMS = (
    "start-date",
    "end-date",
    "media_type",
    "history_mode",
    "genre",
    "implied_genre",
    "genre_any",
)


def _saved_history_query(params) -> str:
    """Return the History query string a saved view should reopen.

    The History filters arrive as one `query` string because the form's own
    `media_type` field already names the kind of view being saved.
    """
    submitted = parse_qs(params.get("query", ""))
    return urlencode(
        [
            (key, submitted[key][0].strip())
            for key in _HISTORY_VIEW_PARAMS
            if submitted.get(key) and submitted[key][0].strip()
        ],
    )


def _saved_view_query(params) -> str:
    """Return the media list query string a saved view should reopen."""
    pairs = [
        (key, value.strip())
        for key in params
        if key not in _SAVED_VIEW_SKIP_PARAMS
        for value in params.getlist(key)
        if value.strip()
    ]
    # Without a status param the media list falls back to the last-used
    # status, so "all statuses" has to be spelled out.
    if not any(key == "status" for key, _ in pairs):
        pairs.append(("status", MediaStatusChoices.ALL.value))
    return urlencode(pairs)


@login_required
@require_POST
def saved_view_create(request):
    """Save the current media list filters as a named sidebar view."""
    if request.user.is_demo:
        return JsonResponse(
            {"error": "This section is view-only for demo accounts."},
            status=403,
        )

    media_type = request.POST.get("media_type", "")
    is_history = media_type == HISTORY_VIEW_TYPE
    if not is_history and media_type not in request.user.get_sidebar_media_types():
        return JsonResponse({"error": "Invalid media type."}, status=400)

    name = request.POST.get("name", "").strip()[:100]
    if not name:
        return JsonResponse({"error": "Give the view a name."}, status=400)

    last = (
        SavedView.objects.filter(user=request.user, media_type=media_type)
        .order_by("-position")
        .first()
    )
    saved_view = SavedView.objects.create(
        user=request.user,
        media_type=media_type,
        name=name,
        query=(
            _saved_history_query(request.POST)
            if is_history
            else _saved_view_query(request.POST)
        ),
        position=last.position + 1 if last else 0,
    )
    return JsonResponse({"url": saved_view.get_absolute_url()})


@login_required
@require_POST
def saved_view_delete(request, view_id: int):
    """Delete one of the user's saved views and return to the page it was on."""
    saved_view = get_object_or_404(SavedView, id=view_id, user=request.user)
    if not request.user.is_demo:
        saved_view.delete()

    return redirect(
        app_helpers.safe_return_url(
            request,
            request.POST.get("next", ""),
            saved_view.get_absolute_url().split("?")[0],
        ),
    )


@login_required
@require_POST
def saved_view_reorder(request):
    """Store a new order for one media type's saved views."""
    if request.user.is_demo:
        return HttpResponse(status=403)

    media_type = request.POST.get("media_type", "")
    views_by_id = {
        str(saved_view.id): saved_view
        for saved_view in SavedView.objects.filter(
            user=request.user,
            media_type=media_type,
        )
    }
    ordered_ids = [
        view_id for view_id in request.POST.getlist("ids") if view_id in views_by_id
    ]
    # Views missing from the request keep their relative order at the end.
    ordered_ids += [view_id for view_id in views_by_id if view_id not in ordered_ids]
    for position, view_id in enumerate(ordered_ids):
        views_by_id[view_id].position = position
    SavedView.objects.bulk_update(views_by_id.values(), ["position"])
    return HttpResponse(status=204)
