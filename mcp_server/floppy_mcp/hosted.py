"""Hosted Streamable HTTP transport for the Floppy MCP server.

Every request must carry ``Authorization: Bearer <token>``. The token is
validated against the same Floppy API the tools call, then bound to that one
request so the shared connection pool never carries one caller's credential
into another caller's work. A missing or invalid credential is rejected before
any MCP discovery or tool request runs.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import httpx
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Mount

from . import client as client_module
from .client import FloppyAPIError, FloppyConfigError, validate_token
from .server import _transport_security, mcp

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

TokenValidator = Callable[[str], Awaitable[bool]]
WWW_AUTHENTICATE = 'Bearer realm="floppy-mcp"'
_BEARER_PARTS = 2


def bearer_token(scope: Scope) -> str | None:
    """Return the bearer credential from an HTTP request, if well formed."""
    header = Headers(scope=scope).get("authorization", "")
    parts = header.split()
    if len(parts) != _BEARER_PARTS or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


async def _reject(
    scope: Scope, receive: Receive, send: Send, *, status: int, detail: str
) -> None:
    response = JSONResponse(
        {"detail": detail},
        status_code=status,
        headers={"WWW-Authenticate": WWW_AUTHENTICATE},
    )
    await response(scope, receive, send)


class HostedAuthMiddleware:
    """Authenticate one caller per request and scope tool calls to its token."""

    def __init__(self, app: ASGIApp, validator: TokenValidator = validate_token):
        """Wrap the MCP ASGI app with credential validation."""
        self.app = app
        self.validator = validator

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Validate the bearer token, then run the MCP transport."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        token = bearer_token(scope)
        if token is None:
            await _reject(
                scope,
                receive,
                send,
                status=401,
                detail="Missing or malformed bearer token.",
            )
            return

        try:
            valid = await self.validator(token)
        except (FloppyAPIError, FloppyConfigError, httpx.RequestError):
            logger.warning("MCP credential validation could not reach Floppy")
            await _reject(
                scope,
                receive,
                send,
                status=503,
                detail="Credential validation is unavailable.",
            )
            return
        if not valid:
            await _reject(
                scope,
                receive,
                send,
                status=401,
                detail="Invalid, expired or revoked bearer token.",
            )
            return

        reset = client_module.set_request_token(token)
        try:
            await self.app(scope, receive, send)
        finally:
            client_module.reset_request_token(reset)


def create_app(validator: TokenValidator = validate_token) -> Starlette:
    """Build the authenticated Streamable HTTP ASGI application."""
    transport = mcp.streamable_http_app(
        stateless_http=True,
        transport_security=_transport_security(),
    )

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with mcp.session_manager.run():
            try:
                yield
            finally:
                await client_module.close_client()

    return Starlette(
        routes=[Mount("/", app=transport)],
        middleware=[Middleware(HostedAuthMiddleware, validator=validator)],
        lifespan=lifespan,
    )


app = create_app()
