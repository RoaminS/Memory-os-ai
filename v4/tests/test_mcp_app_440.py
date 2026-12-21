"""4.4.0, Lot 3 (chantier 2, SEP-1865; arbitrages A1-A4, A9, A23, A32): the contract module ``mcp_app`` and the gate
of the server, in process and through REAL stdio servers.

- The contract: pure, one copy (A1), the wire literals of the shared UI client (``ui_client_440``), the tools an app may
  call (A4, D8), the registries (no new mutation, the ``secret_guard`` partition intact).
- The gate (D24, A2): a client without the EXACT ``io.modelcontextprotocol/ui`` announcement keeps the 4.3.1 catalog
  (sealed fixture ``fixtures/mcp_app/plain_catalog_v1.json``, written from HEAD ``c2c5d9e`` before any change of
  Lot 3 by ``ui_client_440.py write-plain-catalog``, never resealed), the only differences being the optional
  ``expected_revision`` of ``memory_forget`` (A5, ``FORGET_DELTA`` below) and, from Lot 4 (K5, the A2 promise amended),
  the optional ``code_anchors`` of a fact in ``memory_add_facts`` and ``memory_chat_save`` (``ANCHORS_DELTA`` and its
  definition ``CODE_ANCHOR_DEFINITION``); ``resources/list`` empty; ``resources/read`` and ``tools/call`` served to
  everyone.
- The packaged HTML (A9): exactly the pinned bytes, read by ``importlib.resources``; anything else is never served.
  The policy of the HTML itself (CSP, forbidden APIs, size budget) belongs to ``test_ui_build_440`` (A11): here only
  sha256, MIME, size and the round trip.

Lexical: no engine of the semantic profile anywhere (the stdio children run the lexical profile); no native test.
"""
from __future__ import annotations

import ast
import copy
import hashlib
import json
import logging
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ClientCapabilities, ReadResourceRequestParams, Resource, TextResourceContents, Tool

import ui_client_440 as ui
from memory_os_v4 import branding, changes, maintenance, mcp_app, models, secret_guard, server
from memory_os_v4.ops import durable_relay
from local_owner_450 import server_as_owner

ROOT = Path(__file__).resolve().parents[2]
UI_DIR = ROOT / "v4" / "src" / "memory_os_v4" / "resources" / "ui"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mcp_app" / "plain_catalog_v1.json"
# sha256 of the fixture's bytes, as written from c2c5d9e (4.3.1 + Lot 2) before any change of Lot 3.
PLAIN_CATALOG_SHA256 = "88262e12c8243afcc14cebee7bcb68d48da798dcf5fff917ad4681fe81385964"
# The ONLY difference a client without the UI capability sees (A5): one optional property of memory_forget.
FORGET_DELTA = {
    "anyOf": [{"pattern": "^[0-9a-f]{64}$", "type": "string"}, {"type": "null"}],
    "default": None,
    "description": "Compare-and-set: the item's revision as last read; requires item_id and request_id, no query. "
                   "A different current revision forgets nothing (revision_conflict). Omit for the unconditional "
                   "soft-delete.",
    "title": "Expected Revision",
}
# 4.4.0, Lot 4 (K1, K5): the optional anchors of a fact, in the fact definition of each fact-writing tool, and their
# one definition in that tool's $defs. Closed: exactly these two tools, exactly these two values.
ANCHORS_DELTA = {
    "anyOf": [{"items": {"$ref": "#/$defs/CodeAnchorIn"}, "maxItems": 8, "type": "array"}, {"type": "null"}],
    "default": None,
    "description": "Optional, max 8: code this statement points to (path relative to the repository root, POSIX, "
                   "no ..; optional symbol, line, commit hex). Shown, never used for ranking.",
    "title": "Code Anchors",
}
CODE_ANCHOR_DEFINITION = {
    "additionalProperties": False,
    "description": "Pointer to code; metadata, never opened.",
    "properties": {
        "path": {"description": "e.g. src/app.py", "maxLength": 256, "minLength": 1, "title": "Path",
                 "type": "string"},
        "symbol": {"anyOf": [{"maxLength": 200, "minLength": 1, "type": "string"}, {"type": "null"}],
                   "default": None, "title": "Symbol"},
        "line": {"anyOf": [{"maximum": 10000000, "minimum": 1, "type": "integer"}, {"type": "null"}],
                 "default": None, "title": "Line"},
        "commit": {"anyOf": [{"pattern": "^[0-9a-f]{7,64}$", "type": "string"}, {"type": "null"}],
                   "default": None, "title": "Commit"},
    },
    "required": ["path"],
    "title": "CodeAnchorIn",
    "type": "object",
}
# 4.5.0, Lot 3: the project a caller of memory_request_status works in.
STATUS_PROJECT_DELTA = {
    "anyOf": [{"maxLength": 512, "minLength": 1, "type": "string"}, {"type": "null"}],
    "default": None,
    "description": "The project you work in (its id or an alias): a receipt of another project is then answered as "
                   "if it did not exist.",
    "title": "Project",
}
ANCHORED_FACTS = {"memory_add_facts": "FactAddIn", "memory_chat_save": "FactIn"}
MUTATIONS_431 = {"memory_chat_save", "memory_add_facts", "memory_block_set", "memory_forget", "memory_ingest",
                 "memory_migrate_v3", "memory_consolidate", "memory_compact", "memory_task_create",
                 "memory_task_update", "memory_block_compare_and_set"}
EXACT = {"extensions": {ui.UI_EXTENSION: {"mimeTypes": [ui.UI_MIME]}}}


def fixture_tools() -> list:
    return json.loads(FIXTURE.read_bytes())


def without_440_deltas(tools: list) -> list:
    """``tools`` (wire JSON) minus the expected differences, which must be exactly ``FORGET_DELTA`` (Lot 3, A5) and,
    in the two fact-writing tools, ``ANCHORS_DELTA`` with ``CODE_ANCHOR_DEFINITION`` (Lot 4, K5)."""
    tools = copy.deepcopy(tools)
    icons = wire(branding.tool_icons())                                  # 4.5.0: the logo, on every tool
    assert all(tool.pop("icons") == icons for tool in tools)
    # 4.5.0 (Lot 3): the annotations of every tool (their values: test_tool_annotations_450), the project of a status.
    assert all(tool.pop("annotations")["openWorldHint"] is False for tool in tools)
    status = next(tool for tool in tools if tool["name"] == "memory_request_status")
    assert status["inputSchema"]["properties"].pop("project") == STATUS_PROJECT_DELTA
    forget = next(tool for tool in tools if tool["name"] == "memory_forget")
    assert forget["inputSchema"]["properties"].pop("expected_revision") == FORGET_DELTA
    for name, fact in ANCHORED_FACTS.items():
        definitions = next(tool for tool in tools if tool["name"] == name)["inputSchema"]["$defs"]
        assert definitions[fact]["properties"].pop("code_anchors") == ANCHORS_DELTA
        assert definitions.pop("CodeAnchorIn") == CODE_ANCHOR_DEFINITION
    assert "CodeAnchorIn" not in json.dumps(tools) and "code_anchors" not in json.dumps(tools)
    return tools


def catalog(ui_capable: bool) -> list:
    return mcp_app.present_tools([server._tool(name, cls) for name, cls in server.TOOL_MODELS.items()], ui_capable)


def wire(tools) -> list:
    return [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]


# --------------------------------------------------------------------------------------------- the contract
def test_the_contract_is_the_wire_literals_of_the_shared_ui_client():
    assert (mcp_app.UI_EXTENSION, mcp_app.UI_MIME) == (ui.UI_EXTENSION, ui.UI_MIME)
    assert mcp_app.UI_EXTENSION == "io.modelcontextprotocol/ui" and mcp_app.UI_MIME == "text/html;profile=mcp-app"
    assert mcp_app.DASHBOARD_URI == "ui://memory-os/dashboard.html"
    assert mcp_app.DASHBOARD_SCHEMA == "memory_os.dashboard/1" and mcp_app.RESOURCE_NOT_FOUND == -32002
    assert (mcp_app.MAX_BYTES, mcp_app.BUDGET_BYTES) == (256 * 1024, 128 * 1024)
    assert mcp_app.UI_TOOLS == {"memory_open_dashboard", "memory_list_items"}
    assert mcp_app.APP_TOOLS == {"memory_open_dashboard", "memory_list_items", "memory_task_list", "memory_task_get",
                                 "memory_task_update", "memory_timeline", "memory_search", "memory_forget"}
    assert mcp_app.APP_MUTATIONS == {"memory_task_update", "memory_forget"}
    assert mcp_app.APP_PATCH_KEYS == {"status", "reopen", "blocked_reason", "next_action", "resolution", "evidence"}
    # A4 corrected (open_dashboard: model + app, contract l. 152-155; list_items: app-only), A23 (no flat "ui/resourceUri" key; Antigravity entrypoints carry their type only).
    assert mcp_app.TOOL_META == {
        "memory_open_dashboard": {"ui": {"resourceUri": "ui://memory-os/dashboard.html"},
                                  "com.google.antigravity/ui": {"entrypoints": [{"type": "aux_pane"},
                                                                                {"type": "global"}]}},
        "memory_list_items": {"ui": {"visibility": ["app"]}}}
    assert mcp_app.tool_meta("memory_open_dashboard") == mcp_app.TOOL_META["memory_open_dashboard"]
    assert mcp_app.tool_meta("memory_open_dashboard") is not mcp_app.TOOL_META["memory_open_dashboard"]
    assert set(mcp_app.UI_FILES) == {"dashboard.html", "admin_host.html"}
    assert all(len(value) == 64 and int(value, 16) >= 0 for value in mcp_app.UI_FILES.values())
    assert mcp_app.APPS_PROTOCOL_VERSION == "2026-01-26"
    bridge = mcp_app.BRIDGE_REQUESTS + mcp_app.BRIDGE_VIEW_NOTIFICATIONS + mcp_app.BRIDGE_HOST_NOTIFICATIONS
    assert len(set(bridge)) == len(bridge) and "ui/initialize" in mcp_app.BRIDGE_REQUESTS


def test_the_contract_is_one_module_without_io_at_import():
    """A1: at module level only imports, constants (no call but ``frozenset`` and ``logging.getLogger``), classes and
    functions (decorators evaluated at import: ``lru_cache`` only)."""
    tree = ast.parse(Path(mcp_app.__file__).read_text(encoding="utf-8"))
    for node in tree.body:
        assert isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.FunctionDef, ast.ClassDef, ast.Expr)), node
        if isinstance(node, (ast.Assign, ast.Expr)):
            calls = {ast.unparse(call.func) for call in ast.walk(node.value) if isinstance(call, ast.Call)}
            assert calls <= {"frozenset", "logging.getLogger"}, calls
        if isinstance(node, ast.FunctionDef):
            assert {ast.unparse(decorator) for decorator in node.decorator_list} <= {"lru_cache(maxsize=None)"}
    src = ROOT / "v4" / "src" / "memory_os_v4"
    assert not (src / "app_ui.py").exists() and not (src / "ui_contract.py").exists()


def test_app_tools_are_bounded_by_d8_and_add_no_mutation():
    assert mcp_app.APP_TOOLS <= set(server.TOOL_MODELS) and mcp_app.UI_TOOLS <= mcp_app.APP_TOOLS
    mutations = {name for name, cls in server.TOOL_MODELS.items() if issubclass(cls, models.MutationIn)}
    assert mutations == MUTATIONS_431 == durable_relay.MUTATIONS           # no new mutation in Lot 3
    assert mcp_app.APP_TOOLS & mutations == mcp_app.APP_MUTATIONS
    assert not mcp_app.UI_TOOLS & mutations
    for excluded in ("memory_status", "memory_request_status", "memory_task_create", "memory_add_facts",
                     "memory_chat_save", "memory_block_set", "memory_block_compare_and_set", "memory_ingest",
                     "memory_migrate_v3", "memory_consolidate", "memory_compact"):
        assert excluded not in mcp_app.APP_TOOLS
    assert not any(name.startswith("memory_dashboard_") for name in server.TOOL_MODELS)
    # The secret_guard partition is unchanged (memory_forget stays unguarded: it stores no caller text, S5).
    assert secret_guard.GUARDED_OPERATIONS | secret_guard.UNGUARDED_MUTATIONS == mutations
    assert secret_guard.UNGUARDED_MUTATIONS == {"memory_forget", "memory_consolidate", "memory_compact"}
    # The two new tools are reads everywhere: replayable by the relay, served in a read-only window, never journaled.
    assert set(server.TOOL_MODELS) - mutations == durable_relay.READS
    assert mcp_app.UI_TOOLS <= maintenance.READ_OPERATIONS and mcp_app.UI_TOOLS <= changes.READS
    assert list(server.TOOL_MODELS)[-2:] == ["memory_open_dashboard", "memory_list_items"]


@pytest.mark.parametrize("announcement", [
    None, {}, [], "extensions", {"extensions": None}, {"extensions": "io.modelcontextprotocol/ui"},
    {"extensions": []}, {"extensions": {}}, {"extensions": {ui.UI_EXTENSION: None}},
    {"extensions": {ui.UI_EXTENSION: {}}}, {"extensions": {ui.UI_EXTENSION: {"mimeTypes": ui.UI_MIME}}},
    {"extensions": {ui.UI_EXTENSION: {"mimeTypes": []}}},
    {"extensions": {ui.UI_EXTENSION: {"mimeTypes": ["text/html"]}}},
    {"extensions": {ui.UI_EXTENSION: {"mimeTypes": [ui.UI_MIME, 3]}}},
    {"extensions": {ui.UI_EXTENSION: {"mimeTypes": [ui.UI_MIME.upper()]}}},
    {"extensions": {ui.UI_EXTENSION: {"mimetypes": [ui.UI_MIME]}}},
    {"extensions": {"io.modelcontextprotocol/UI": {"mimeTypes": [ui.UI_MIME]}}},
    {"experimental": {ui.UI_EXTENSION: {"mimeTypes": [ui.UI_MIME]}}},
])
def test_client_supports_ui_refuses_everything_but_the_exact_announcement(announcement):
    assert mcp_app.client_supports_ui(announcement) is False
    if isinstance(announcement, dict) and "experimental" in announcement:
        assert mcp_app.client_supports_ui(ClientCapabilities(**announcement)) is False


def test_client_supports_ui_accepts_the_exact_announcement_as_a_dict_or_the_sdk_object():
    assert mcp_app.client_supports_ui(EXACT) is True
    assert mcp_app.client_supports_ui(ClientCapabilities(**EXACT)) is True
    other = {"extensions": {ui.UI_EXTENSION: {"mimeTypes": ["text/html", ui.UI_MIME]}, "x.example/other": {}},
             "roots": {"listChanged": True}}
    assert mcp_app.client_supports_ui(ClientCapabilities(**other)) is True
    assert mcp_app.client_supports_ui(ClientCapabilities()) is False


def test_session_ui_follows_the_session_and_delegates_the_stateless_http_transport():
    class Outside:
        @property
        def request_context(self):
            raise LookupError

    def inside(params, request):
        return SimpleNamespace(request_context=SimpleNamespace(session=SimpleNamespace(client_params=params),
                                                               request=request))

    with_ui = SimpleNamespace(capabilities=ClientCapabilities(**EXACT))
    plain = SimpleNamespace(capabilities=ClientCapabilities())
    assert mcp_app.session_ui(Outside()) is False
    assert mcp_app.session_ui(inside(with_ui, None)) is True
    assert mcp_app.session_ui(inside(plain, None)) is False
    assert mcp_app.session_ui(inside(plain, object())) is False     # a known client decides, even over HTTP
    assert mcp_app.session_ui(inside(None, object())) is True       # stateless HTTP: delegated (A3)
    assert mcp_app.session_ui(inside(None, None)) is False          # unknown state: closed


def test_present_tools_hides_the_ui_tools_as_a_block_and_meta_keeps_its_alias():
    plain, full = catalog(False), catalog(True)
    assert [tool.name for tool in plain] == [tool["name"] for tool in fixture_tools()]
    assert len(plain) == 23 and len(full) == 25
    assert all(tool.meta is None for tool in plain)
    dumped = json.dumps(wire(full))
    assert '"_meta"' in dumped and '"meta"' not in dumped                     # Tool(meta=...) would leak "meta"
    with_meta = {tool.name: tool for tool in full if tool.meta is not None}
    assert set(with_meta) == mcp_app.UI_TOOLS
    for name, tool in with_meta.items():
        assert wire([tool])[0]["_meta"] == mcp_app.TOOL_META[name]
        assert tool.annotations.model_dump(exclude_none=True) == mcp_app.UI_ANNOTATIONS
    # As a block: any other tool carrying a UI key is withheld too; JSON dicts are handled alike.
    foreign = [Tool(name="x_tool", inputSchema={"type": "object"}, **{"_meta": {"ui": {"visibility": ["model"]}}}),
               Tool(name="y_tool", inputSchema={"type": "object"}, **{"_meta": {"ui/resourceUri": "ui://x/y"}}),
               Tool(name="z_tool", inputSchema={"type": "object"}, **{"_meta": {mcp_app.ANTIGRAVITY_UI: {}}}),
               Tool(name="kept", inputSchema={"type": "object"}, **{"_meta": {"other": 1}})]
    assert [tool.name for tool in mcp_app.present_tools(foreign, False)] == ["kept"]
    assert [tool["name"] for tool in mcp_app.present_tools(wire(full), False)] == [tool.name for tool in plain]
    assert mcp_app.present_tools(wire(full), True) == wire(full)


def test_present_resources_lists_the_dashboard_to_a_ui_client_only():
    assert mcp_app.present_resources(False) == []
    [resource] = mcp_app.present_resources(True)
    assert isinstance(resource, Resource) and str(resource.uri) == mcp_app.DASHBOARD_URI
    assert resource.mimeType == mcp_app.UI_MIME and resource.meta is None and resource.size is None
    listed = resource.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert listed["uri"] == "ui://memory-os/dashboard.html" and "_meta" not in listed


def test_the_ui_uri_round_trips_unchanged_through_the_sdk_types():
    for value in (Resource(uri=mcp_app.DASHBOARD_URI, name="n").uri,
                  ReadResourceRequestParams(uri=mcp_app.DASHBOARD_URI).uri,
                  TextResourceContents(uri=mcp_app.DASHBOARD_URI, text="t").uri):
        assert str(value) == "ui://memory-os/dashboard.html"


def test_initialize_declares_the_extension_resources_and_tools():
    first = server.server.create_initialization_options().capabilities
    caps = first.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert caps["extensions"] == {"io.modelcontextprotocol/ui": {}}
    assert caps["resources"] == {"subscribe": False, "listChanged": False} and "tools" in caps
    second = server.server.create_initialization_options().capabilities
    assert first.model_extra["extensions"] is not second.model_extra["extensions"]      # a fresh dict every time


# ---------------------------------------------------------------------------------------- the packaged files
def test_the_packaged_ui_files_are_exactly_the_pinned_bytes():
    import importlib.resources
    assert sorted(path.name for path in UI_DIR.iterdir()) == sorted(mcp_app.UI_FILES)
    for name, pinned in mcp_app.UI_FILES.items():
        data = (UI_DIR / name).read_bytes()
        packaged = (importlib.resources.files("memory_os_v4") / "resources" / "ui" / name).read_bytes()
        assert data == packaged == mcp_app.ui_bytes(name)
        assert hashlib.sha256(data).hexdigest() == pinned
        assert len(data) <= mcp_app.MAX_BYTES and b"\r" not in data
        data.decode("utf-8")
    assert mcp_app.dashboard_html() == (UI_DIR / "dashboard.html").read_bytes().decode("utf-8")
    assert mcp_app.deployed()["sha256"] == mcp_app.UI_FILES["dashboard.html"]


def test_an_altered_missing_oversized_or_undecodable_file_is_never_served(tmp_path, monkeypatch, caplog):
    marker = b"<!-- MARKER-mcp-app-440 -->"
    genuine = (UI_DIR / "dashboard.html").read_bytes()
    cases = {"altered": genuine + marker, "oversized": marker * (mcp_app.MAX_BYTES // len(marker) + 1)}
    for kind, data in cases.items():
        (tmp_path / kind).write_bytes(data)
    (tmp_path / "undecodable").write_bytes(marker + b"\xff\xfe")
    caplog.set_level(logging.ERROR, logger="memory_os_v4.mcp_app")
    try:
        for kind in ("altered", "oversized", "missing", "undecodable"):
            mcp_app.ui_bytes.cache_clear()
            monkeypatch.setattr(mcp_app, "_ui_source", lambda name, kind=kind: tmp_path / kind)
            if kind == "undecodable":       # integrity passes (pinned to these very bytes): the encoding refuses
                monkeypatch.setitem(mcp_app.UI_FILES, "dashboard.html",
                                    hashlib.sha256((tmp_path / kind).read_bytes()).hexdigest())
            with pytest.raises(mcp_app.DashboardUnavailable):
                mcp_app.dashboard_html()
            with pytest.raises(mcp_app.DashboardUnavailable):
                mcp_app.ui_bytes("dashboard.html")           # a failure is never cached
        with pytest.raises(mcp_app.DashboardUnavailable):
            mcp_app.ui_bytes("../server.py")                 # only the names of UI_FILES
    finally:
        monkeypatch.undo()
        mcp_app.ui_bytes.cache_clear()
    assert mcp_app.dashboard_html().encode("utf-8") == genuine
    messages = [record.getMessage() for record in caplog.records]
    assert messages == ["UI file dashboard.html unavailable: integrity"] * 4 + \
        ["UI file dashboard.html unavailable: missing"] * 2 + ["UI file dashboard.html unavailable: encoding"] * 2
    assert "MARKER" not in caplog.text


def test_read_resource_refuses_an_altered_file_with_a_fixed_error(tmp_path, monkeypatch):
    (tmp_path / "x.html").write_bytes((UI_DIR / "dashboard.html").read_bytes() + b"<!-- MARKER -->")
    mcp_app.ui_bytes.cache_clear()
    monkeypatch.setattr(mcp_app, "_ui_source", lambda name: tmp_path / "x.html")
    try:
        with pytest.raises(McpError) as refused:
            anyio.run(server.read_resource, mcp_app.DASHBOARD_URI)
        assert (refused.value.error.code, refused.value.error.message) == (-32603, "Dashboard resource unavailable")
        with pytest.raises(McpError) as unknown:
            anyio.run(server.read_resource, "ui://memory-os/MARKER.html")
        assert (unknown.value.error.code, unknown.value.error.message) == (-32002, "Resource not found")
    finally:
        monkeypatch.undo()
        mcp_app.ui_bytes.cache_clear()


def test_packaging_ships_the_ui_files_in_the_wheel_and_the_sdist(monkeypatch):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "resources/ui/*.html" in project["tool"]["setuptools"]["package-data"]["memory_os_v4"]
    lines = (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    assert "recursive-include v4/src/memory_os_v4/resources/ui *.html" in lines
    monkeypatch.syspath_prepend(str(ROOT))
    import memory_os_build
    inventory = memory_os_build.source_inventory(ROOT)
    for name in mcp_app.UI_FILES:
        assert f"v4/src/memory_os_v4/resources/ui/{name}" in inventory
    assert not list((ROOT / "v4" / "src" / "memory_os_v4").rglob("*.sha256"))          # A9: constants only


# ------------------------------------------------------------------------------------- the gate, in process
def test_in_process_ui_client_sees_the_whole_catalog_the_resource_and_the_bootstrap(monkeypatch):
    monkeypatch.setattr(server, "_engine", None)

    async def main():
        async with ui.memory_session(server_as_owner, ui=True) as (session, initialized):
            caps = initialized.capabilities.model_dump(mode="json", by_alias=True, exclude_none=True)
            assert caps["extensions"] == {mcp_app.UI_EXTENSION: {}}
            tools = (await session.list_tools()).tools
            resources = (await session.list_resources()).resources
            templates = (await session.list_resource_templates()).resourceTemplates
            read = await session.read_resource(mcp_app.DASHBOARD_URI)
            opened = await session.call_tool("memory_open_dashboard", {"view": "tasks", "project": "p-ui"})
            return tools, resources, templates, read, opened

    tools, resources, templates, read, opened = anyio.run(main)
    assert wire(tools) == wire(catalog(True))
    assert [(str(r.uri), r.mimeType) for r in resources] == [(mcp_app.DASHBOARD_URI, mcp_app.UI_MIME)]
    assert templates == []
    [content] = read.contents
    assert str(content.uri) == mcp_app.DASHBOARD_URI and content.mimeType == mcp_app.UI_MIME
    assert hashlib.sha256(content.text.encode("utf-8")).hexdigest() == mcp_app.UI_FILES["dashboard.html"]
    assert opened.isError is False and opened.structuredContent["schema"] == "memory_os.dashboard/1"
    assert opened.structuredContent["view"] == "tasks" and opened.structuredContent["project"] == "p-ui"
    assert [block.text for block in opened.content] == [opened.structuredContent["text"]]
    assert server._engine is None                                       # the bootstrap opened nothing


@pytest.mark.parametrize("announcement", [False, {"extensions": {ui.UI_EXTENSION: {"mimeTypes": ui.UI_MIME}}},
                                          {"experimental": {ui.UI_EXTENSION: {"mimeTypes": [ui.UI_MIME]}}}])
def test_in_process_client_without_the_exact_capability_keeps_the_431_catalog(monkeypatch, announcement):
    monkeypatch.setattr(server, "_engine", None)

    async def main():
        async with ui.memory_session(server_as_owner, ui=announcement) as (session, initialized):
            tools = (await session.list_tools()).tools
            resources = (await session.list_resources()).resources
            templates = (await session.list_resource_templates()).resourceTemplates
            read = await session.read_resource(mcp_app.DASHBOARD_URI)         # served to everyone (A2)
            try:
                await session.read_resource("ui://memory-os/MARKER-unknown.html")
                unknown = None
            except McpError as exc:
                unknown = exc.error
            hidden = await session.call_tool("memory_open_dashboard", {})     # callable, not listed
            return initialized, tools, resources, templates, read, unknown, hidden

    initialized, tools, resources, templates, read, unknown, hidden = anyio.run(main)
    assert initialized.capabilities.model_extra["extensions"] == {mcp_app.UI_EXTENSION: {}}   # declared statically
    assert without_440_deltas(wire(tools)) == fixture_tools()
    assert resources == [] and templates == []
    assert hashlib.sha256(read.contents[0].text.encode()).hexdigest() == mcp_app.UI_FILES["dashboard.html"]
    assert (unknown.code, unknown.message) == (-32002, "Resource not found") and "MARKER" not in str(unknown)
    assert hidden.structuredContent["ok"] is True


# --------------------------------------------------------------------------------- the sealed plain catalog
def test_the_plain_catalog_fixture_is_sealed_and_canonical():
    data = FIXTURE.read_bytes()
    assert hashlib.sha256(data).hexdigest() == PLAIN_CATALOG_SHA256
    tools = json.loads(data)
    assert ui.fixture_bytes(tools) == data and len(tools) == 23
    assert {key for tool in tools for key in tool} == {"name", "title", "description", "inputSchema"}
    assert not {"memory_open_dashboard", "memory_list_items"} & {tool["name"] for tool in tools}
    forget = next(tool for tool in tools if tool["name"] == "memory_forget")
    assert "expected_revision" not in forget["inputSchema"]["properties"]
    assert "code_anchors" not in data.decode() and "CodeAnchorIn" not in data.decode()     # 4.3.1, before Lot 4


def test_the_anchors_delta_is_the_schema_the_server_publishes():
    """K5: the closed delta above is what the models produce, for both tools and only them (the plain catalog test
    then proves everything else unchanged)."""
    tools = {tool["name"]: tool for tool in wire(catalog(False))}
    for name, fact in ANCHORED_FACTS.items():
        definitions = tools[name]["inputSchema"]["$defs"]
        assert definitions[fact]["properties"]["code_anchors"] == ANCHORS_DELTA
        assert definitions["CodeAnchorIn"] == CODE_ANCHOR_DEFINITION
    assert {name for name, tool in tools.items() if "CodeAnchorIn" in json.dumps(tool)} == set(ANCHORED_FACTS)


# ----------------------------------------------------------------------------------- the gate, real stdio
def test_a_real_stdio_ui_client_sees_the_extension_the_ui_tools_and_the_resource(tmp_path):
    env = ui.child_env(tmp_path)
    initialized, answers, _ = ui.stdio_session(env, True, [
        ui.request(0, "tools/list"), ui.request(0, "resources/list"), ui.request(0, "resources/templates/list"),
        ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
        ui.call(0, "memory_open_dashboard", {"project": "stdio-ui"}),
        ui.call(0, "memory_list_items", {"project": "stdio-ui"})])
    listed, resources, templates, read, opened, items = (answer["result"] for answer in answers)
    assert initialized["capabilities"]["extensions"] == {"io.modelcontextprotocol/ui": {}}
    assert initialized["capabilities"]["resources"] == {"subscribe": False, "listChanged": False}
    assert listed["tools"] == wire(catalog(True))
    assert resources == {"resources": [{"uri": mcp_app.DASHBOARD_URI, "name": "memory-os-dashboard",
                                        "title": "Memory OS ai dashboard", "mimeType": mcp_app.UI_MIME,
                                        "description": mcp_app.dashboard_resource().description}]}
    assert templates == {"resourceTemplates": []}
    [content] = read["contents"]
    assert content["uri"] == mcp_app.DASHBOARD_URI and content["mimeType"] == "text/html;profile=mcp-app"
    assert content["text"].encode("utf-8") == (UI_DIR / "dashboard.html").read_bytes()
    assert opened["structuredContent"]["store"] == {"backend": "sqlite_s1", "work_state": False}
    assert opened["content"] == [{"type": "text", "text": opened["structuredContent"]["text"]}]
    text = opened["content"][0]["text"]
    assert "memory-os-admin ui" in text and mcp_app.DASHBOARD_URI in text
    assert json.loads(items["content"][0]["text"])["items"] == []


def test_a_real_stdio_plain_client_keeps_the_sealed_431_catalog(tmp_path):
    """The official client of mcp 1.30.0 (no extension) and a raw client announcing nothing see, descriptor by
    descriptor, the catalog sealed before Lot 3, plus the one property of memory_forget."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    env = ui.child_env(tmp_path)
    raw = ui.plain_catalog(env)
    assert without_440_deltas(raw) == fixture_tools()

    async def official():
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "memory_os_v4.server"], env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                resources = (await session.list_resources()).resources
                templates = (await session.list_resource_templates()).resourceTemplates
                content = (await session.read_resource(mcp_app.DASHBOARD_URI)).contents[0]
                try:
                    await session.read_resource("ui://memory-os/MARKER-unknown.html")
                    unknown = None
                except McpError as exc:
                    unknown = exc.error
                return tools, resources, templates, content, unknown

    tools, resources, templates, content, unknown = anyio.run(official)
    assert wire(tools) == raw
    assert resources == [] and templates == []
    assert content.mimeType == mcp_app.UI_MIME and content.text.encode() == (UI_DIR / "dashboard.html").read_bytes()
    assert (unknown.code, unknown.message) == (-32002, "Resource not found") and "MARKER" not in str(unknown)


@pytest.mark.parametrize("announcement", [{"extensions": {ui.UI_EXTENSION: {"mimeTypes": ui.UI_MIME}}},
                                          {"experimental": {ui.UI_EXTENSION: {"mimeTypes": [ui.UI_MIME]}}}])
def test_a_real_stdio_client_with_a_malformed_announcement_gets_the_plain_catalog(tmp_path, announcement):
    _, answers, _ = ui.stdio_session(ui.child_env(tmp_path), announcement,
                                     [ui.request(0, "tools/list"), ui.request(0, "resources/list")])
    assert without_440_deltas(answers[0]["result"]["tools"]) == fixture_tools()
    assert answers[1]["result"] == {"resources": []}


def test_shipped_docs_quote_the_selfcheck_line_and_point_only_to_shipped_files():
    """Correction of the Lot 3 review (v4/docs is shipped in the wheel, share/doc): MCP_APP_v1.md quotes the
    selfcheck's own words for a missing or altered dashboard, and no shipped doc sends the reader to ``ui/README.md``
    (sources, never shipped) without saying that it is in the source repository."""
    import re
    source = (ROOT / "v4" / "src" / "memory_os_v4" / "server.py").read_text(encoding="utf-8")
    [line] = re.findall(r'rows\.append\(\("dashboard_resource", "(error: [^"]+)"\)\)', source)
    doc = " ".join((ROOT / "v4" / "docs" / "MCP_APP_v1.md").read_text(encoding="utf-8").split())
    assert f"`{line}`" in doc and "`RESULT: FAIL`" in doc
    assert 'print("RESULT:", "FAIL" if any_error else "PASS")' in source
    for path in sorted((ROOT / "v4" / "docs").glob("*.md")):
        text = " ".join(path.read_text(encoding="utf-8").split())
        for match in re.finditer(r"`ui/README\.md`", text):
            assert text[match.end():].startswith(" of the source repository"), path.name
