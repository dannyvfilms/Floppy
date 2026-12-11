"""Hosted MCP request authentication and per-caller isolation."""

import asyncio

import httpx
from starlette.responses import JSONResponse

import floppy_mcp.client as client_module
from floppy_mcp.hosted import HostedAuthMiddleware, bearer_token


async def _echo_token(scope, receive, send):
    token = client_module.current_request_token()
    await JSONResponse({"token": token})(scope, receive, send)


async def _always_valid(_token):
    return True


def _client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://floppy.test",
    )


def test_bearer_token_requires_exactly_one_bearer_credential():
    def scope(value):
        return {"type": "http", "headers": [(b"authorization", value)]}

    assert bearer_token(scope(b"Bearer x")) == "x"
    assert bearer_token(scope(b"Token x")) is None
    assert bearer_token(scope(b"Bearer a b")) is None
    assert bearer_token(scope(b"")) is None


async def test_missing_token_is_rejected_before_the_tool_layer():
    app = HostedAuthMiddleware(_echo_token, validator=_always_valid)
    async with _client(app) as client:
        response = await client.post("/mcp")

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")
    assert response.json()["detail"].startswith("Missing")


async def test_invalid_token_is_rejected_before_the_tool_layer():
    async def invalid(_token):
        return False

    app = HostedAuthMiddleware(_echo_token, validator=invalid)
    async with _client(app) as client:
        response = await client.post("/mcp", headers={"Authorization": "Bearer nope"})

    assert response.status_code == 401
    assert "expired or revoked" in response.json()["detail"]


async def test_valid_token_is_bound_to_the_request():
    app = HostedAuthMiddleware(_echo_token, validator=_always_valid)
    async with _client(app) as client:
        response = await client.post("/mcp", headers={"Authorization": "Bearer alice"})

    assert response.status_code == 200
    assert response.json() == {"token": "alice"}


async def test_validation_failure_is_a_retryable_backend_error():
    async def unreachable(_token):
        message = "down"
        raise httpx.ConnectError(message)

    app = HostedAuthMiddleware(_echo_token, validator=unreachable)
    async with _client(app) as client:
        response = await client.post("/mcp", headers={"Authorization": "Bearer alice"})

    assert response.status_code == 503
    assert response.headers["www-authenticate"].startswith("Bearer")


async def test_concurrent_requests_do_not_share_a_caller_token():
    async def slow_validator(token):
        await asyncio.sleep(0.01)
        return token in {"alice", "bob"}

    async def echo_after_a_turn(scope, receive, send):
        await asyncio.sleep(0.01)
        await _echo_token(scope, receive, send)

    app = HostedAuthMiddleware(echo_after_a_turn, validator=slow_validator)
    async with _client(app) as client:
        alice, bob = await asyncio.gather(
            client.post("/mcp", headers={"Authorization": "Bearer alice"}),
            client.post("/mcp", headers={"Authorization": "Bearer bob"}),
        )

    assert alice.json() == {"token": "alice"}
    assert bob.json() == {"token": "bob"}


async def test_token_context_is_cleared_after_the_request():
    app = HostedAuthMiddleware(_echo_token, validator=_always_valid)
    async with _client(app) as client:
        await client.post("/mcp", headers={"Authorization": "Bearer alice"})

    assert client_module.current_request_token() is None
