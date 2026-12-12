"""Protocol-level stdio tests against the real subprocess entry point.

Unit tests call the Python tool functions directly, which cannot prove a
client can interoperate. These tests spawn ``python -m floppy_mcp.server``
and speak JSON-RPC over its stdin/stdout: one hand-written 2025-era client and
one current v2 client from the installed SDK.
"""

import json
import os
import subprocess
import sys
import threading
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeFloppyAPI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body):
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/api/context.jsonld":
            self._send(200, {"@context": {"@version": 1.1}})
        elif self.path == "/api/v1/media/movie/tmdb/1":
            self._send(200, {"id": 5, "tracked": True, "consumptions": []})
        else:
            self._send(404, {"detail": "not found"})

    def do_PATCH(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._send(200, {"status": 3})


@pytest.fixture
def fake_api():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeFloppyAPI)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def _server_env(url):
    return {
        "FLOPPY_URL": url,
        "FLOPPY_TOKEN": "test-token",
    }


class _StdioProcess:
    def __init__(self, url):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "floppy_mcp.server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=REPO_ROOT,
            env={**os.environ, **_server_env(url)},
        )

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def request(self, request_id, method, params=None):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        while True:
            line = self.process.stdout.readline()
            if not line:
                msg = (
                    f"server exited before response {request_id}: "
                    f"{self.process.stderr.read()}"
                )
                raise AssertionError(msg)
            reply = json.loads(line)
            if reply.get("id") == request_id:
                return reply

    def close(self):
        self.process.stdin.close()
        stdout = self.process.stdout.read()
        stderr = self.process.stderr.read()
        returncode = self.process.wait(timeout=10)
        self.process.stdout.close()
        self.process.stderr.close()
        return returncode, stdout, stderr


def test_2025_era_client_discovers_lists_and_reads(fake_api):
    session = _StdioProcess(fake_api)
    try:
        initialize = session.request(
            1,
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "2025-era-client", "version": "1"},
            },
        )
        assert initialize["result"]["serverInfo"]["name"] == "floppy"
        session.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        tools = session.request(2, "tools/list")["result"]["tools"]
        tool_names = {tool["name"] for tool in tools}
        assert "track_media" in tool_names
        assert all(tool["inputSchema"] for tool in tools)

        resources = session.request(3, "resources/list")["result"]["resources"]
        uris = {r["uri"] for r in resources}
        assert "floppy://domain-context" in uris
        assert "skill://floppy-history/SKILL.md" in uris

        read = session.request(4, "resources/read", {"uri": "floppy://domain-context"})[
            "result"
        ]
        assert json.loads(read["contents"][0]["text"])["@context"]["@version"] == 1.1

        skill = session.request(
            5, "resources/read", {"uri": "skill://floppy-history/SKILL.md"}
        )["result"]
        assert skill["contents"][0]["text"].startswith("---\nname: floppy-history\n")
    finally:
        returncode, stdout, stderr = session.close()

    assert returncode == 0, stderr
    leftover = [line for line in stdout.splitlines() if line.strip()]
    assert all(json.loads(line) for line in leftover)


async def test_current_v2_client_reads_resource_and_writes(fake_api):
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "floppy_mcp.server"],
        env=_server_env(fake_api),
        cwd=REPO_ROOT,
    )

    async with Client(parameters) as client:
        tools = await client.list_tools()
        assert "track_media" in {tool.name for tool in tools.tools}

        read = await client.read_resource("floppy://domain-context")
        context = json.loads(read.contents[0].text)
        assert context["@context"]["@version"] == 1.1

        result = await client.call_tool(
            "track_media",
            {
                "media_type": "movie",
                "source": "tmdb",
                "media_id": "1",
                "status": "Completed",
            },
        )
        assert not result.is_error
        assert "updated" in result.model_dump_json()


async def test_skill_extension_lists_gets_and_serves_matching_bytes(fake_api):
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    from mcp.shared.exceptions import MCPError
    from mcp_types.jsonrpc import INVALID_PARAMS

    from floppy_mcp.skill import (
        EXTENSION_ID,
        SKILL_URI,
        GetSkillParams,
        GetSkillRequest,
        GetSkillResult,
        ListSkillsRequest,
        ListSkillsResult,
    )

    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "floppy_mcp.server"],
        env=_server_env(fake_api),
        cwd=REPO_ROOT,
    )

    async with Client(parameters) as client:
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
            GetSkillRequest(params=GetSkillParams(uri=SKILL_URI)), GetSkillResult
        )
        assert fetched.skill.uri == SKILL_URI

        read = await client.read_resource(SKILL_URI)
        raw = read.contents[0].text.encode("utf-8")
        assert len(raw) == resource.size
        assert f"sha256:{sha256(raw).hexdigest()}" == resource.digest

        tools = await client.list_tools()
        tool_names = {tool.name for tool in tools.tools}
        assert {"resolve_game", "get_media_state", "track_media"} <= tool_names

        resources = await client.list_resources()
        uris = {item.uri for item in resources.resources}
        assert SKILL_URI in uris
        assert "floppy://domain-context" in uris

        with pytest.raises(MCPError) as unknown:
            await client.session.send_request(
                GetSkillRequest(params=GetSkillParams(uri="skill://other/SKILL.md")),
                GetSkillResult,
            )
        assert unknown.value.code == INVALID_PARAMS
