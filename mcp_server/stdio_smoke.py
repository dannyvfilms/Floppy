"""Smoke-test the installed MCP server entry points over stdio.

Used by the built-image CI gate. Exits non-zero, printing the server's stderr,
when any documented entry point fails to initialize, list or shut down.
"""

import json
import subprocess
import sys

COMMANDS = (
    ["floppy-mcp"],
    [sys.executable, "-m", "floppy_mcp.server"],
    [sys.executable, "-m", "floppy_mcp"],
)


def _call(process, request_id, method, params=None):
    """Send one JSON-RPC request and return its matching reply."""
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    process.stdin.write(json.dumps(message) + "\n")
    process.stdin.flush()
    while True:
        line = process.stdout.readline()
        if not line:
            msg = f"{process.args} exited: {process.stderr.read()}"
            raise RuntimeError(msg)
        reply = json.loads(line)
        if reply.get("id") == request_id:
            return reply


def _handshake(command):
    """Initialize, list tools and resources, and close one entry point."""
    process = subprocess.Popen(  # noqa: S603 - fixed commands, no user input
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    initialize = _call(
        process,
        1,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "image-smoke", "version": "1"},
        },
    )
    if initialize["result"]["serverInfo"]["name"] != "floppy":
        msg = f"{command}: unexpected server identity {initialize}"
        raise RuntimeError(msg)
    process.stdin.write(
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
    )
    process.stdin.flush()
    tools = _call(process, 2, "tools/list")["result"]["tools"]
    if not any(tool["name"] == "track_media" for tool in tools):
        msg = f"{command}: track_media is not advertised"
        raise RuntimeError(msg)
    resources = _call(process, 3, "resources/list")["result"]["resources"]
    if not any(entry["uri"] == "floppy://domain-context" for entry in resources):
        msg = f"{command}: domain-context resource is missing"
        raise RuntimeError(msg)
    process.stdin.close()
    if process.wait(timeout=15) != 0:
        msg = f"{command}: exited {process.returncode}: {process.stderr.read()}"
        raise RuntimeError(msg)
    process.stdout.close()
    process.stderr.close()


def main():
    """Run the handshake against every documented entry point."""
    for command in COMMANDS:
        _handshake(command)
    sys.stdout.write(
        "MCP stdio handshake OK for console, module and package entry points\n"
    )


if __name__ == "__main__":
    main()
