"""Thin async REST client for the Floppy API used by the MCP tools.

Configured entirely from environment variables so the server can be pointed
at any Floppy instance:

- FLOPPY_URL: base URL of the instance, e.g. https://floppy.example.com
- FLOPPY_TOKEN: the user's API token (Settings -> Integrations in the web UI),
  sent as an X-API-Key header.

Hosted Streamable HTTP mode uses the caller's own Authorization: Bearer token
instead. A context variable carries that token for one request, and tools never
fall back to FLOPPY_TOKEN in that mode (see hosted.py).
"""

from __future__ import annotations

import os
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any

import httpx

DEFAULT_TIMEOUT = 30.0
VALIDATION_TIMEOUT = 10.0
MAX_PORT = 65535
CONTAINER_RUNTIME_PORT_FILE = Path("/tmp/floppy-runtime/server-port")  # noqa: S108 - container-private runtime directory
_TRUTHY = {"1", "true", "yes", "on"}
_request_token: ContextVar[str | None] = ContextVar(
    "floppy_mcp_request_token",
    default=None,
)


def hosted_mode() -> bool:
    """Return whether this process serves authenticated HTTP requests."""
    return os.environ.get("FLOPPY_MCP_HOSTED", "").strip().lower() in _TRUTHY


def current_request_token() -> str | None:
    """Return the bearer token authenticated for the request in progress."""
    return _request_token.get()


def set_request_token(token: str) -> Token[str | None]:
    """Bind the authenticated caller's token to the current request."""
    return _request_token.set(token)


def reset_request_token(token: Token[str | None]) -> None:
    """Restore the token context that preceded the current request."""
    _request_token.reset(token)


class FloppyConfigError(RuntimeError):
    """Required environment variables are missing or invalid."""


class FloppyAPIError(RuntimeError):
    """The Floppy API returned an error response."""

    def __init__(self, status_code: int, detail: Any):
        """Store the failed response's status code and parsed body."""
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Floppy API error {status_code}: {detail}")


def _container_runtime_url() -> str | None:
    """Return the packaged-container URL when its launcher publishes a port."""
    try:
        text = CONTAINER_RUNTIME_PORT_FILE.read_text(encoding="ascii").strip()
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return None

    if not text.isascii() or not text.isdecimal():
        return None
    port = int(text, 10)
    if not 1 <= port <= MAX_PORT:
        return None
    return f"http://127.0.0.1:{port}"


def _base_url() -> str:
    # YAMTRACK_* names stay readable so pre-rename configs keep working.
    # FLOPPY_MCP_API_URL pins the hosted server's internal hop to a fixed local
    # Floppy address, even when the operator's FLOPPY_URL is a public origin.
    url = (
        os.environ.get("FLOPPY_MCP_API_URL")
        or os.environ.get("FLOPPY_URL")
        or os.environ.get("YAMTRACK_URL")
        or _container_runtime_url()
    )
    if not url:
        msg = "FLOPPY_URL environment variable is required."
        raise FloppyConfigError(msg)
    msg = (
        "Set FLOPPY_URL to an absolute HTTP or HTTPS URL with a host and no "
        "query or fragment. "
        "Example: https://floppy.example.com"
    )
    try:
        parsed_url = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise FloppyConfigError(msg) from exc
    if (
        not parsed_url.is_absolute_url
        or parsed_url.scheme not in {"http", "https"}
        or parsed_url.userinfo
        or "?" in url
        or "#" in url
    ):
        raise FloppyConfigError(msg)
    return url.rstrip("/")


def _token() -> str:
    token = _request_token.get()
    if token:
        return token
    if hosted_mode():
        # A hosted request that reached a tool without authentication must not
        # borrow the process environment's credential.
        msg = "Hosted MCP request has no authenticated bearer token."
        raise FloppyConfigError(msg)
    token = os.environ.get("FLOPPY_TOKEN") or os.environ.get("YAMTRACK_TOKEN")
    if not token:
        msg = "FLOPPY_TOKEN environment variable is required."
        raise FloppyConfigError(msg)
    return token


class FloppyClient:
    """Async client for /api/v1/ endpoints, reused across tool calls."""

    def __init__(self) -> None:
        """Create the client with no underlying connection yet (lazy)."""
        self._client: httpx.AsyncClient | None = None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=f"{_base_url()}/api/v1/",
                timeout=DEFAULT_TIMEOUT,
            )
        return self._client

    async def aclose(self) -> None:
        """Close the underlying HTTP connection, if one was opened."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """Issue a request and return the parsed JSON body (or None for 204)."""
        client = self._ensure_client()
        token = _token()
        # Credentials live on each request, not on the shared connection pool,
        # so concurrent callers in hosted mode never reuse another account.
        request_headers = dict(headers or {})
        if hosted_mode():
            request_headers.setdefault("Authorization", f"Bearer {token}")
        else:
            request_headers.setdefault("X-API-Key", token)
        # Drop None values so optional filters don't get sent as "None".
        clean_params = (
            {k: v for k, v in params.items() if v is not None} if params else None
        )
        response = await client.request(
            method,
            path.lstrip("/"),
            params=clean_params,
            json=json,
            files=files,
            headers=request_headers,
        )
        if response.status_code == httpx.codes.NO_CONTENT:
            return None
        try:
            body = response.json()
        except ValueError:
            body = response.text
        if response.is_error:
            raise FloppyAPIError(response.status_code, body)
        return body


async def fetch_public_contract(path: str) -> str:
    """Fetch a public contract artifact served outside ``/api/v1/``.

    Contract routes (``/api/context.jsonld``, ``/api/openapi.yaml``) are public
    and read-only, so no token is sent. Uses a one-off client because these are
    rare reads and the shared client's base URL is pinned to ``/api/v1/``.
    """
    url = f"{_base_url()}/{path.lstrip('/')}"
    # An instance behind a proxy commonly redirects http->https or
    # normalizes the path; without this the body would be redirect HTML.
    async with httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT, follow_redirects=True
    ) as client:
        response = await client.get(url)
        if response.is_error:
            raise FloppyAPIError(response.status_code, response.text)
        return response.text


async def validate_token(raw_token: str) -> bool:
    """Return whether Floppy accepts this credential right now.

    Uses the authenticated ListenBrainz token check because it is the one
    route every valid credential may read, whatever scopes it holds. The API
    re-checks the account, expiry and revocation on every call, so a revoked
    token stops working without restarting the MCP process.
    """
    url = f"{_base_url()}/apis/listenbrainz/1/validate-token/"
    async with httpx.AsyncClient(timeout=VALIDATION_TIMEOUT) as client:
        response = await client.get(
            url,
            headers={"Authorization": f"Token {raw_token}"},
        )
    if response.status_code == httpx.codes.OK:
        return True
    if response.status_code in {httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN}:
        return False
    raise FloppyAPIError(response.status_code, response.text)


_client: FloppyClient | None = None


def get_client() -> FloppyClient:
    """Return the process-wide client instance (created lazily)."""
    global _client  # noqa: PLW0603 — single lazy module-level singleton
    if _client is None:
        _client = FloppyClient()
    return _client


async def close_client() -> None:
    """Close the process-wide connection pool during service shutdown."""
    global _client  # noqa: PLW0603 — single lazy module-level singleton
    if _client is not None:
        await _client.aclose()
        _client = None
