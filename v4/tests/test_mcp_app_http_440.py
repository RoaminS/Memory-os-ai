"""4.4.0, Lot 3 (chantier 2; arbitrages A2, A3, A12, A20/B8): the MCP App over a REAL shared HTTP server (a child
process, lexical profile), on an EPHEMERAL port with a throwaway token, store, ops directory and HOME (never 8765).

The stateless streamable HTTP transport never knows the client's capability (each POST is its own session): it lists
the WHOLE catalog, UI ``_meta`` included, and the dashboard resource; the gate is delegated to its only supported
clients, the relay and ``memory-os-admin ui`` (A3, ``capabilities.deployed()["mcp_app"]["http"] == "delegated"``). The
token and the Host/Origin guard are unchanged: nothing is listed, read or called without the token.

A new module (A12: real HTTP tests never go to ``test_server_http_e2e.py``, whose fixture is semantic).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
import urllib.request

import pytest

import ui_client_440 as ui
from memory_os_v4 import mcp_app
from memory_os_v4.ops.auth import read_token


@pytest.fixture
def http_server(tmp_path):
    env = ui.child_env(tmp_path)
    port = int(env["MEMORY_V4_URL"].rsplit(":", 1)[1].split("/", 1)[0])
    assert port != ui.PRODUCTION_PORT
    errors = tmp_path / "server.stderr"
    with open(errors, "wb") as stream:
        process = subprocess.Popen([sys.executable, "-B", "-m", "memory_os_v4.server", "--transport", "http",
                                    "--host", "127.0.0.1", "--port", str(port)], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=stream)
    token = read_token(tmp_path / "token")
    try:
        deadline = time.monotonic() + 120
        while True:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/health",
                                             headers={"Authorization": "Bearer " + token})
            try:
                with urllib.request.urlopen(request, timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:  # noqa: BLE001 - not listening yet
                pass
            assert process.poll() is None, errors.read_text(encoding="utf-8", errors="replace")[-3000:]
            assert time.monotonic() < deadline, errors.read_text(encoding="utf-8", errors="replace")[-3000:]
            time.sleep(0.1)
        yield env["MEMORY_V4_URL"], token, tmp_path
    finally:
        process.terminate()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def rpc(url, token, method, params=None, request_id=1):
    return ui.http_rpc(url, token, ui.request(request_id, method, params))


def test_a_real_http_server_lists_the_whole_catalog_and_serves_the_resource(http_server):
    url, token, _ = http_server
    status, initialized = ui.http_rpc(url, token, ui.initialize(False))           # a client WITHOUT the capability
    assert status == 200
    caps = initialized["result"]["capabilities"]
    assert caps["extensions"] == {"io.modelcontextprotocol/ui": {}}
    assert caps["resources"] == {"subscribe": False, "listChanged": False} and "tools" in caps
    status, listed = rpc(url, token, "tools/list")
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert status == 200 and len(tools) == 25                                      # delegated: everything
    for name in mcp_app.UI_TOOLS:
        assert tools[name]["_meta"] == mcp_app.TOOL_META[name] and tools[name]["annotations"]["readOnlyHint"] is True
    assert "expected_revision" in tools["memory_forget"]["inputSchema"]["properties"]
    _, resources = rpc(url, token, "resources/list")
    assert [(r["uri"], r["mimeType"]) for r in resources["result"]["resources"]] == [
        ("ui://memory-os/dashboard.html", "text/html;profile=mcp-app")]
    _, templates = rpc(url, token, "resources/templates/list")
    assert templates["result"] == {"resourceTemplates": []}
    _, read = rpc(url, token, "resources/read", {"uri": mcp_app.DASHBOARD_URI})
    [content] = read["result"]["contents"]
    assert content["uri"] == mcp_app.DASHBOARD_URI and content["mimeType"] == mcp_app.UI_MIME
    assert hashlib.sha256(content["text"].encode("utf-8")).hexdigest() == mcp_app.UI_FILES["dashboard.html"]
    _, unknown = rpc(url, token, "resources/read", {"uri": "ui://memory-os/MARKER-unknown.html"})
    assert unknown["error"]["code"] == -32002 and "MARKER" not in json.dumps(unknown)
    _, opened = ui.http_rpc(url, token, ui.call(1, "memory_open_dashboard", {"project": "http-ui"}))
    bootstrap = opened["result"]["structuredContent"]
    assert bootstrap["schema"] == "memory_os.dashboard/1" and bootstrap["project"] == "http-ui"
    assert opened["result"]["content"] == [{"type": "text", "text": bootstrap["text"]}]
    _, items = ui.http_rpc(url, token, ui.call(1, "memory_list_items", {"project": "http-ui"}))
    assert json.loads(items["result"]["content"][0]["text"])["items"] == []
    _, status_call = ui.http_rpc(url, token, ui.call(1, "memory_status", {}))
    assert json.loads(status_call["result"]["content"][0]["text"])["capabilities"]["mcp_app"] == mcp_app.deployed()


def test_the_catalog_the_resource_and_the_tools_still_require_the_token(http_server):
    url, token, base = http_server
    for bearer in (None, "wrong-" + token):
        for method, params in (("tools/list", None), ("resources/list", None),
                               ("resources/read", {"uri": mcp_app.DASHBOARD_URI})):
            status, answer = rpc(url, bearer, method, params)
            assert (status, answer) == (401, None), (method, status)
        status, answer = ui.http_rpc(url, bearer, ui.call(1, "memory_list_items", {"project": "p"}))
        assert (status, answer) == (401, None)
    assert not (base / "store").exists()                                         # nothing was opened
