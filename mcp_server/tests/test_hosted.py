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


async def test_skills_extension_is_served_over_streamable_http():
    from hashlib import sha256

    import httpx2
    import uvicorn
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    from floppy_mcp.hosted import create_app
    from floppy_mcp.skill import (
        EXTENSION_ID,
        SKILL_URI,
        GetSkillParams,
        GetSkillRequest,
        GetSkillResult,
        ListSkillsRequest,
        ListSkillsResult,
    )

    server = uvicorn.Server(
        uvicorn.Config(
            create_app(validator=_always_valid),
            host="127.0.0.1",
            port=0,
            log_level="warning",
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:  # noqa: ASYNC110 - uvicorn has no readiness event.
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}/mcp"

        async with httpx2.AsyncClient(
            headers={"Authorization": "Bearer test"}
        ) as http:
            transport = streamable_http_client(url, http_client=http)
            async with Client(transport) as client:
                capabilities = client.server_capabilities
                assert capabilities.extensions is not None
                assert EXTENSION_ID in capabilities.extensions

                listing = await client.session.send_request(
                    ListSkillsRequest(), ListSkillsResult
                )
                [entry] = listing.skills
                assert entry.uri == SKILL_URI
                [resource] = entry.resources
                assert resource.uri == SKILL_URI

                fetched = await client.session.send_request(
                    GetSkillRequest(params=GetSkillParams(uri=SKILL_URI)),
                    GetSkillResult,
                )
                assert fetched.skill.uri == SKILL_URI

                read = await client.read_resource(SKILL_URI)
                raw = read.contents[0].text.encode("utf-8")
                assert len(raw) == resource.size
                assert f"sha256:{sha256(raw).hexdigest()}" == resource.digest
    finally:
        server.should_exit = True
        await task
