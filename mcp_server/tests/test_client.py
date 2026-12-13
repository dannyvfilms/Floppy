import pytest
import respx
from httpx import Response

import floppy_mcp.client as client_module
from floppy_mcp.client import (
    FloppyAPIError,
    FloppyConfigError,
    get_client,
    validate_token,
)


async def test_missing_url_raises(monkeypatch, tmp_path):
    monkeypatch.delenv("FLOPPY_URL", raising=False)
    monkeypatch.delenv("YAMTRACK_URL", raising=False)
    monkeypatch.setattr(
        client_module,
        "CONTAINER_RUNTIME_PORT_FILE",
        tmp_path / "missing-server-port",
    )
    with pytest.raises(FloppyConfigError):
        await get_client().request("get", "media")


async def test_container_runtime_port_is_local_url_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("FLOPPY_URL", raising=False)
    monkeypatch.delenv("YAMTRACK_URL", raising=False)
    runtime_port = tmp_path / "server-port"
    runtime_port.write_text("9123\n", encoding="ascii")
    monkeypatch.setattr(
        client_module,
        "CONTAINER_RUNTIME_PORT_FILE",
        runtime_port,
    )

    with respx.mock:
        route = respx.get("http://127.0.0.1:9123/api/v1/media").mock(
            return_value=Response(200, json={"results": []}),
        )
        result = await get_client().request("get", "media")

    assert result == {"results": []}
    assert route.called


async def test_invalid_container_runtime_port_does_not_become_a_url(
    monkeypatch,
    tmp_path,
):
    monkeypatch.delenv("FLOPPY_URL", raising=False)
    monkeypatch.delenv("YAMTRACK_URL", raising=False)
    runtime_port = tmp_path / "server-port"
    runtime_port.write_text("8000; invalid\n", encoding="ascii")
    monkeypatch.setattr(
        client_module,
        "CONTAINER_RUNTIME_PORT_FILE",
        runtime_port,
    )

    with pytest.raises(FloppyConfigError):
        await get_client().request("get", "media")


@pytest.mark.parametrize(
    "url",
    [
        "/floppy",
        "ftp://floppy.test",
        "https:///floppy",
        "https://floppy.test?x=1",
        "https://floppy.test?",
        "https://floppy.test#frag",
        "https://floppy.test#",
        "https://user@floppy.test",
        "https://user:password@floppy.test",
        "https://user%40example.test:password%3Avalue@floppy.test",
    ],
)
async def test_invalid_url_raises(monkeypatch, url):
    monkeypatch.setenv("FLOPPY_URL", url)
    with pytest.raises(FloppyConfigError, match=r"https://floppy\.example\.com"):
        await get_client().request("get", "media")


async def test_missing_token_raises(monkeypatch):
    monkeypatch.delenv("FLOPPY_TOKEN", raising=False)
    with pytest.raises(FloppyConfigError):
        await get_client().request("get", "media")


async def test_sends_api_key_header(api_base_url):
    with respx.mock:
        route = respx.get(f"{api_base_url}/media").mock(
            return_value=Response(200, json={"results": []}),
        )
        result = await get_client().request("get", "media")
        assert result == {"results": []}
        assert route.calls.last.request.headers["x-api-key"] == "test-token"


async def test_204_returns_none(api_base_url):
    with respx.mock:
        respx.delete(f"{api_base_url}/tags/1").mock(return_value=Response(204))
        result = await get_client().request("delete", "tags/1")
        assert result is None


async def test_error_response_raises_with_detail(api_base_url):
    with respx.mock:
        respx.get(f"{api_base_url}/media/movie/tmdb/999").mock(
            return_value=Response(404, json={"detail": "Item not found."}),
        )
        with pytest.raises(FloppyAPIError) as exc_info:
            await get_client().request("get", "media/movie/tmdb/999")
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == {"detail": "Item not found."}


async def test_none_params_are_dropped(api_base_url):
    with respx.mock:
        route = respx.get(f"{api_base_url}/media").mock(
            return_value=Response(200, json={"results": []}),
        )
        await get_client().request(
            "get",
            "media",
            params={"media_type": None, "status": "Completed"},
        )
        request_url = route.calls.last.request.url
        assert "media_type" not in request_url.params
        assert request_url.params["status"] == "Completed"


def test_server_lifespan_closes_and_recreates_the_shared_client():
    """A server shutdown closes the pool; the next start gets a fresh one."""
    from starlette.testclient import TestClient

    import floppy_mcp.client as client_module
    from floppy_mcp import server

    client = client_module.get_client()
    first = client._ensure_client()

    with TestClient(server.create_app()):
        assert not first.is_closed

    assert client._client is None
    assert first.is_closed

    second = client._ensure_client()
    assert second is not first
    assert not second.is_closed


async def test_hosted_mode_uses_the_request_bearer_token(api_base_url, monkeypatch):
    monkeypatch.setenv("FLOPPY_MCP_HOSTED", "true")
    reset = client_module.set_request_token("caller-token")
    try:
        with respx.mock:
            route = respx.get(f"{api_base_url}/media").mock(
                return_value=Response(200, json={"results": []}),
            )
            await get_client().request("get", "media")
    finally:
        client_module.reset_request_token(reset)

    headers = route.calls.last.request.headers
    assert headers["authorization"] == "Bearer caller-token"
    assert "x-api-key" not in headers


async def test_hosted_mode_does_not_fall_back_to_the_environment_token(monkeypatch):
    monkeypatch.setenv("FLOPPY_MCP_HOSTED", "true")
    monkeypatch.setenv("FLOPPY_TOKEN", "process-token")
    with pytest.raises(FloppyConfigError, match="authenticated bearer token"):
        await get_client().request("get", "media")


async def test_concurrent_hosted_calls_keep_their_own_tokens(api_base_url, monkeypatch):
    import asyncio

    monkeypatch.setenv("FLOPPY_MCP_HOSTED", "true")

    async def call(token):
        reset = client_module.set_request_token(token)
        try:
            await asyncio.sleep(0)
            await get_client().request("get", "media")
        finally:
            client_module.reset_request_token(reset)

    with respx.mock:
        route = respx.get(f"{api_base_url}/media").mock(
            return_value=Response(200, json={"results": []}),
        )
        await asyncio.gather(call("alice"), call("bob"))

    headers = [request.request.headers["authorization"] for request in route.calls]
    assert headers == ["Bearer alice", "Bearer bob"]


async def test_validate_token_uses_the_internal_any_scope_check():
    with respx.mock:
        route = respx.get(
            "https://floppy.test/apis/listenbrainz/1/validate-token/"
        ).mock(return_value=Response(200, json={"valid": True}))
        assert await validate_token("caller-token") is True

    assert route.calls.last.request.headers["authorization"] == "Token caller-token"


async def test_validate_token_rejects_a_revoked_credential():
    with respx.mock:
        respx.get("https://floppy.test/apis/listenbrainz/1/validate-token/").mock(
            return_value=Response(401, json={"detail": "Invalid token"}),
        )
        assert await validate_token("revoked-token") is False


async def test_validate_token_surfaces_a_backend_failure():
    with respx.mock:
        respx.get("https://floppy.test/apis/listenbrainz/1/validate-token/").mock(
            return_value=Response(503, text="unavailable"),
        )
        with pytest.raises(FloppyAPIError):
            await validate_token("caller-token")
