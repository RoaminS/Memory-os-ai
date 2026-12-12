"""4.4.0, Lot 3 (chantier 2, D9, D24; arbitrages A2, A3, A12, A17, A20/B8): a REAL relay process in front of a REAL
shared HTTP server of this tree (lexical profile), over real OS pipes and the loopback.

Both are child processes (``python -m memory_os_v4.server --transport http`` and ``python -m memory_os_v4.ops.relay``)
with a throwaway environment (``ui_client_440.child_env``: an EPHEMERAL port, never 8765, a throwaway token, store,
ops directory, relay journal directory and HOME). The downstream client is raw JSON-RPC on the relay's stdio, with or
without the exact UI announcement.

What is proved: the stateless HTTP upstream lists everything (A3) and the relay applies the gate for its client, so
that a client without the UI capability sees through the relay exactly what a direct stdio server shows it (D24, A2);
the dashboard crosses HTTP, the relay and the pipes byte for byte (the pinned ``mcp_app.UI_FILES``); resource reads
leave the store and the relay journal untouched. A new lexical module (A12), portable (no OS-specific assertion).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import ui_client_440 as ui
from memory_os_v4 import mcp_app
from memory_os_v4.ops.auth import read_token

RELAY_COMMAND = (sys.executable, "-B", "-m", "memory_os_v4.ops.relay")
NOT_UI_ANNOUNCEMENTS = {"none": False, "under-experimental": {"experimental": {mcp_app.UI_EXTENSION: {
    "mimeTypes": [mcp_app.UI_MIME]}}}}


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
        yield env, token, tmp_path
    finally:
        process.terminate()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def direct(env, token, method, params=None):
    """One request straight to the HTTP server (stateless: no capability is ever known there)."""
    status, answer = ui.http_rpc(env["MEMORY_V4_URL"], token, ui.request(1, method, params))
    assert status == 200, (method, status)
    return answer["result"]


def through_relay(env, token, announcement, requests):
    """A real relay process, one downstream client announcing ``announcement``: (initialize result, answers)."""
    initialized, answers, errors = ui.stdio_session(env, announcement, requests, command=RELAY_COMMAND,
                                                    name="relay-client-440")
    assert token not in errors                                    # the bearer token never leaves the relay
    return initialized, answers


def tree(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()} \
        if root.exists() else {}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_ui_client_through_a_real_relay_gets_the_delegated_catalog_and_the_pinned_dashboard(http_server):
    env, token, _ = http_server
    full = {tool["name"]: tool for tool in direct(env, token, "tools/list")["tools"]}
    assert mcp_app.APP_TOOLS <= set(full) and len(full) == 25                 # A3: the HTTP upstream lists everything
    initialized, answers = through_relay(env, token, True, [
        ui.request(0, "tools/list"), ui.request(0, "resources/list"), ui.request(0, "resources/templates/list"),
        ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
        ui.request(0, "resources/read", {"uri": "ui://memory-os/MARKER-unknown.html"}),
        ui.call(0, mcp_app.OPEN_DASHBOARD, {"project": "relay-ui"})])
    listed, resources, templates, read, unknown, opened = answers
    assert initialized["capabilities"]["extensions"] == {mcp_app.UI_EXTENSION: {}}          # as the server declares
    assert initialized["capabilities"]["resources"] == {"subscribe": False, "listChanged": False}
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert set(tools) == set(full)
    for name in set(full) - {"memory_request_status"}:                         # the relay owns its status descriptor
        assert tools[name] == full[name], name
    for name in mcp_app.UI_TOOLS:
        assert tools[name]["_meta"] == mcp_app.TOOL_META[name]
    assert resources["result"] == direct(env, token, "resources/list")
    assert [r["uri"] for r in resources["result"]["resources"]] == [mcp_app.DASHBOARD_URI]
    assert templates["result"] == {"resourceTemplates": []}
    [content] = read["result"]["contents"]
    assert (content["uri"], content["mimeType"]) == (mcp_app.DASHBOARD_URI, "text/html;profile=mcp-app")
    assert sha256_text(content["text"]) == mcp_app.UI_FILES["dashboard.html"] == sha256_text(mcp_app.dashboard_html())
    assert read["result"] == direct(env, token, "resources/read", {"uri": mcp_app.DASHBOARD_URI})
    assert unknown["error"]["code"] == mcp_app.RESOURCE_NOT_FOUND and "MARKER" not in json.dumps(unknown)
    bootstrap = opened["result"]["structuredContent"]
    assert bootstrap["schema"] == mcp_app.DASHBOARD_SCHEMA and bootstrap["project"] == "relay-ui"
    assert opened["result"]["content"] == [{"type": "text", "text": bootstrap["text"]}]
    assert "_meta" not in opened["result"]                                     # A17: result _meta deferred (none made)


@pytest.mark.parametrize("announcement", sorted(NOT_UI_ANNOUNCEMENTS))
def test_non_ui_client_through_a_real_relay_sees_what_a_direct_stdio_server_shows_it(
        http_server, tmp_path, announcement):
    env, token, _ = http_server
    announced = NOT_UI_ANNOUNCEMENTS[announcement]
    stdio = {tool["name"]: tool for tool in ui.plain_catalog(ui.child_env(tmp_path / "stdio"))}
    full = direct(env, token, "tools/list")["tools"]
    initialized, answers = through_relay(env, token, announced, [
        ui.request(0, "tools/list"), ui.request(0, "resources/list"),
        ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
        ui.call(0, mcp_app.LIST_ITEMS, {"project": "relay-plain"})])
    listed, resources, read, items = answers
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert set(tools) == set(stdio) and not set(tools) & mcp_app.UI_TOOLS and len(tools) == 23
    shared_gate = {tool["name"]: tool for tool in mcp_app.present_tools(full, False)}
    for name in set(stdio) - {"memory_request_status"}:                      # the relay owns its status descriptor
        assert tools[name] == stdio[name] == shared_gate[name], name
    assert not any(set(tool.get("_meta") or {}) & {"ui", mcp_app.ANTIGRAVITY_UI} for tool in tools.values())
    assert initialized["capabilities"]["extensions"] == {mcp_app.UI_EXTENSION: {}}     # static declaration
    assert resources["result"] == {"resources": []}                                    # A2
    [content] = read["result"]["contents"]                                             # still served
    assert sha256_text(content["text"]) == mcp_app.UI_FILES["dashboard.html"]
    assert json.loads(items["result"]["content"][0]["text"])["items"] == []            # hidden, still callable


def test_relay_resource_reads_never_open_the_store_nor_write_the_relay_journal(http_server):
    """Stronger than a snapshot, and portable (SQLite's byte-range locks forbid reading its files from another process
    on Windows): the relay's resource traffic never makes the server open its store, nor the relay its journal."""
    env, token, base = http_server
    store, journal = base / "store", base / "relay"
    _, answers = through_relay(env, token, True, [
        ui.request(0, "resources/list"), ui.request(0, "resources/templates/list"),
        ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
        ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
        ui.request(0, "resources/read", {"uri": "ui://memory-os/unknown.html"})])
    assert [("error" in answer) for answer in answers] == [False, False, False, False, True]
    assert not store.exists() and tree(journal) == {}               # reads are never journaled (no tools/call here)
    status, listed = ui.http_rpc(env["MEMORY_V4_URL"], token, ui.call(1, mcp_app.LIST_ITEMS, {"project": "p"}))
    assert status == 200 and "error" not in listed and store.exists()     # the right store: a tool call opens it
