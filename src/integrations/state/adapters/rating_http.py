"""What every web-service rating adapter shares: transport, errors and rounding."""

from decimal import ROUND_HALF_UP, Decimal

import requests

from app.providers import services
from integrations import connection_health
from integrations.models import CAPABILITY_RATING_PULL, CAPABILITY_RATING_PUSH
from integrations.state import rating_logins
from integrations.state.adapters.base import (
    TerminalAdapterError,
    TransientAdapterError,
)

USER_AGENT = "Floppy/1.0 (https://github.com/dannyvfilms/Floppy)"
# Bounds one listing however many pages a service claims to have.
MAX_PAGES = 500
TIMEOUT = 20


class NotFound(TerminalAdapterError):  # noqa: N818 - reads as the answer it is
    """The service has no such title, or nothing stored for it."""


class HttpRatingAdapter:
    """Base class. Scores are always on Floppy's 0-10 scale in and out."""

    CAPABILITIES = frozenset({CAPABILITY_RATING_PUSH, CAPABILITY_RATING_PULL})
    media_types = ()
    label = ""
    step = Decimal(1)
    low = Decimal(1)
    high = Decimal(10)

    def __init__(self, user, login):
        """Use one user's login."""
        self.user = user
        self.login = login

    def normalize_rating(self, score):
        """Round half up to what the service can hold; None stays a clear."""
        if score is None:
            return None
        steps = (Decimal(str(score)) / self.step).quantize(
            Decimal(1), rounding=ROUND_HALF_UP
        )
        return max(self.low, min(self.high, steps * self.step)).quantize(Decimal("0.1"))

    def headers(self):
        """Return the headers that identify the user."""
        return {}

    def send(self, method, url, **kwargs):
        """Make one request and translate failures for the delivery engine."""
        headers = {
            "User-Agent": USER_AGENT,
            **self.headers(),
            **kwargs.pop("headers", {}),
        }
        try:
            response = services.session.request(
                method, url, headers=headers, timeout=TIMEOUT, **kwargs
            )
        except requests.RequestException as error:
            message = f"{self.label} could not be reached."
            raise TransientAdapterError(message) from error
        status = response.status_code
        if status == requests.codes.not_found:
            message = f"{self.label} does not have this title."
            raise NotFound(message)
        if status in (requests.codes.unauthorized, requests.codes.forbidden):
            message = f"{self.label} rejected the login. Connect it again."
            self.record(message, auth=True)
            raise TerminalAdapterError(message)
        server_error = status >= requests.codes.internal_server_error
        if status == requests.codes.too_many_requests or server_error:
            wait = response.headers.get("Retry-After", "")
            message = f"{self.label} is busy. Floppy will try again."
            raise TransientAdapterError(
                message,
                retry_after=int(wait) if wait.isdigit() else None,
            )
        if status >= requests.codes.bad_request:
            message = f"{self.label} refused the request ({status})."
            raise TerminalAdapterError(message)
        self.record()
        return response

    def json(self, method, url, **kwargs):
        """Return the decoded body, or None when there is none."""
        response = self.send(method, url, **kwargs)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as error:
            message = f"{self.label} sent a reply Floppy could not read."
            raise TransientAdapterError(message) from error

    def record(self, error="", *, auth=False):
        """Note on the account whether its login still works."""
        account = self.login.record
        if account is None:
            return
        if error:
            connection_health.record_failure(account, error, auth=auth)
        elif account.connection_broken or account.last_error_message:
            connection_health.record_success(account)

    def unreadable(self):
        """Return the error for a list that cannot be trusted to be whole."""
        return TransientAdapterError(f"{self.label} returned an incomplete list.")


def build(adapter_class, binding, slug):
    """Return an adapter only for the exact login this binding approved."""
    login = rating_logins.account_for(binding.user, slug)
    if login is None or login.profile_key != binding.profile_key:
        return None
    return adapter_class(binding.user, login)
