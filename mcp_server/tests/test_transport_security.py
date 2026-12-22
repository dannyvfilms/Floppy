"""Streamable HTTP transport host and origin validation."""

from starlette.testclient import TestClient

from floppy_mcp import server

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "transport-security-test", "version": "1"},
    },
}

STREAMABLE_HEADERS = {"accept": "application/json, text/event-stream"}


def _initialize(app, base_url, headers=None):
    with TestClient(app, base_url=base_url) as client:
        return client.post(
            "/mcp", json=INITIALIZE, headers=headers or STREAMABLE_HEADERS
        )


def test_configured_allowed_host_accepts_requests(monkeypatch):
    monkeypatch.setenv("FLOPPY_MCP_ALLOWED_HOSTS", "allowed.test")
    response = _initialize(server.create_app(), "http://allowed.test")
    assert response.status_code == 200


def test_configured_host_list_rejects_other_authorities(monkeypatch):
    monkeypatch.setenv("FLOPPY_MCP_ALLOWED_HOSTS", "allowed.test")
    response = _initialize(server.create_app(), "http://evil.test")
    assert response.status_code == 421


def test_disallowed_origin_is_rejected(monkeypatch):
    monkeypatch.setenv("FLOPPY_MCP_ALLOWED_HOSTS", "allowed.test")
    response = _initialize(
        server.create_app(),
        "http://allowed.test",
        headers={**STREAMABLE_HEADERS, "origin": "http://evil.test"},
    )
    assert response.status_code == 403


def test_loopback_is_allowed_by_default(monkeypatch):
    monkeypatch.delenv("FLOPPY_MCP_ALLOWED_HOSTS", raising=False)
    response = _initialize(server.create_app(), "http://127.0.0.1:8765")
    assert response.status_code == 200


def test_non_loopback_is_rejected_by_default(monkeypatch):
    monkeypatch.delenv("FLOPPY_MCP_ALLOWED_HOSTS", raising=False)
    response = _initialize(server.create_app(), "http://evil.test")
    assert response.status_code == 421
