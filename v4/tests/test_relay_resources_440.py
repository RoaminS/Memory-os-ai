"""4.4.0, Lot 3 (chantier 2, D9, D24; arbitrages A2, A17, A20): the relay facing MCP App upstreams, in memory.

The REAL ``owner``, ``Relay``, ``DurableRelay`` and ``serve`` of ``memory_os_v4.ops.relay`` run with the REAL ``mcp``
SDK on both sides. Upstream, ``relay._open`` connects to a fake low-level ``Server`` run in this process, one per
connection the relay opens: a "4.4.0" server (the whole catalog with the UI ``_meta``, resources, the UI extension:
what the stateless HTTP transport serves, A3), a "4.3.1" server (tools only), or an inconsistent one. Downstream,
``relay.stdio_server`` is replaced by memory streams and the client is the official ``ClientSession`` or
``UiClientSession`` (``ui_client_440``), with or without the exact UI announcement. A lost transport is injected by
a session proxy that drops the ANSWER after the server handled the request. No TCP, no store, no model, no process.

What is proved: the gate is ``mcp_app.present_tools``/``present_resources`` for the downstream client; resources are
relayed losslessly as reads (never journaled, never "uncertain"); a server's answered error is final (no replay, no
reconnection) and an absent method is a definitive refusal; the non-replay rule of mutations is unchanged.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial

import anyio
import httpx
import mcp.types as types
import pytest
from mcp import ClientSession
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.models import InitializationOptions
from mcp.shared.exceptions import McpError
from mcp.shared.message import SessionMessage

import ui_client_440 as ui
from virtual_clock_450 import VirtualClock
from memory_os_v4 import mcp_app
from memory_os_v4.idempotency import raw_args_sha256
from memory_os_v4.ops import relay
from memory_os_v4.ops.auth import SecretFileError, create_token, read_token
from memory_os_v4.ops.durable_relay import MUTATIONS, READS, response
from memory_os_v4.ops.settings import OpsSettings

# 4.5.0 (Lot 0): in this process, on in-memory streams: the bounds are read on a VIRTUAL clock, never on the pace of the machine.
CLOCK = VirtualClock()

# ------------------------------------------------------------------------------------------- the upstream data
UI_EXTENSION, UI_MIME, DASHBOARD_URI = mcp_app.UI_EXTENSION, mcp_app.UI_MIME, mcp_app.DASHBOARD_URI
SCHEMA = {"type": "object", "properties": {"project": {"type": "string"}}}


def tool(name, meta=None, **fields):
    return types.Tool(**{"name": name, "inputSchema": copy.deepcopy(SCHEMA), **fields,
                         **({"_meta": copy.deepcopy(meta)} if meta is not None else {})})


# The 4.4.0 catalog as the stateless HTTP transport lists it (A3: everything), plus a tool with a UI key outside
# UI_TOOLS and a tool with a non-UI ``_meta``: the gate must treat them exactly as ``present_tools`` does.
APP_CATALOG = [
    tool("memory_search"),
    tool("memory_request_status"),
    tool(mcp_app.OPEN_DASHBOARD, mcp_app.TOOL_META[mcp_app.OPEN_DASHBOARD],
         annotations=types.ToolAnnotations(**mcp_app.UI_ANNOTATIONS), title="Open Dashboard"),
    tool(mcp_app.LIST_ITEMS, mcp_app.TOOL_META[mcp_app.LIST_ITEMS]),
    tool("memory_task_list", {"ui": {"visibility": ["model", "app"]}}),
    tool("memory_timeline", {"x.example/trace": {"kept": True}}),
    tool("memory_chat_save"),
]
PLAIN_CATALOG = [tool("memory_search"), tool("memory_request_status"), tool("memory_chat_save")]

# A non-ASCII document larger than the UI size limit: the relay neither bounds nor re-encodes what it carries.
BIG_HTML = "<!doctype html><title>t</title>" + "café € ☃ \U0001f600 <p>&amp;</p>\n" * 12000
DASHBOARD = types.Resource(**{"uri": DASHBOARD_URI, "name": "memory-os-dashboard", "mimeType": UI_MIME,
                              "_meta": {"ui": {"prefersBorder": False}}})
SECOND = types.Resource(uri="ui://memory-os/second.html", name="second", mimeType=UI_MIME, size=12)
PAGES = {None: types.ListResourcesResult(resources=[DASHBOARD], nextCursor="page-2"),
         "page-2": types.ListResourcesResult(**{"resources": [SECOND], "_meta": {"x.example/page": 2}})}
TEMPLATES = types.ListResourceTemplatesResult(**{
    "resourceTemplates": [types.ResourceTemplate(**{"name": "t", "uriTemplate": "ui://memory-os/{name}.html",
                                                    "_meta": {"x.example/t": 1}})], "nextCursor": "templates-2"})
ERRORS = {"ui://memory-os/e32002.html": (-32002, "Resource not found"),
          "ui://memory-os/e32602.html": (-32602, "Invalid params: fixed")}
BOOM = "ui://memory-os/boom.html"            # the handler raises: the SDK answers code 0 with the message


def read_result(uri):
    content = types.TextResourceContents(**{"uri": uri, "mimeType": UI_MIME, "text": BIG_HTML,
                                            "_meta": {"ui": {"csp": {"connectDomains": []}}}, "x-extra": "kept"})
    return types.ReadResourceResult(**{"contents": [content], "_meta": {"x.example/read": True}})


def dump(model):
    return model.model_dump(by_alias=True, mode="json", exclude_none=True)


def params_of(request):
    return None if request.params is None else request.params.model_dump(by_alias=True, mode="json",
                                                                          exclude_none=True)


# ----------------------------------------------------------------------------------------------- the upstream
KINDS = {
    # kind:            (catalog, resource handlers, declares resources, extensions declared)
    "4.4.0":           ("app", "all", True, {UI_EXTENSION: {}}),
    "no-extension":    ("app", "all", True, {}),
    "extension-only":  ("app", "none", False, {UI_EXTENSION: {}}),
    "inconsistent":    ("app", "list", True, {UI_EXTENSION: {}}),   # declares resources, cannot read them
    "4.3.1":           ("plain", "none", False, {}),
}


class Upstream:
    """The fake memory server behind every connection the relay opens, and what it received.

    ``sent``: every session method the relay called (connection, method[, tool]); ``handled``: every request the
    server handled; ``faults``: per method (or ("call_tool", name)), exceptions raised AFTER the server answered (the
    answer is lost on the way back); ``opens``: per connection number, an exception raised at connection or the
    version the server announces."""

    def __init__(self, kind="4.4.0", *, extensions=None, experimental=None):
        self.catalog, self.resources, self.declares, default = KINDS[kind]
        self.extensions = default if extensions is None else extensions
        self.experimental = experimental
        self.connections, self.opens, self.faults = 0, {}, {}
        self.sent, self.handled = [], []
        self.effects, self.receipts, self.slow = 0, {}, None

    def count(self, method):
        return sum(1 for entry in self.sent if entry[1] == method)

    async def open(self, stack: AsyncExitStack, settings):
        """``relay._open``: same token check as the real one, then a real ClientSession to a fresh fake server."""
        if read_token(settings.token_file) is None:
            raise SecretFileError("token_missing: nothing sent")
        number = self.connections
        self.connections += 1
        behaviour = self.opens.get(number)
        if isinstance(behaviour, BaseException):
            raise behaviour
        server, options = self.build(number, behaviour or "4.4.0")
        to_server, server_read = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        server_write, from_server = anyio.create_memory_object_stream[SessionMessage](32)
        for stream in (to_server, server_read, server_write, from_server):
            await stack.enter_async_context(stream)
        group = await stack.enter_async_context(anyio.create_task_group())
        stack.callback(group.cancel_scope.cancel)
        group.start_soon(server.run, server_read, server_write, options)
        session = await stack.enter_async_context(ClientSession(from_server, to_server))
        with anyio.fail_after(3):
            init = await session.initialize()
        return Faulty(session, self, number), init

    def build(self, number, version):
        name, _, version = version.rpartition("@")
        server, upstream = Server(name or "memory-os-v4", version=version), self

        @server.list_tools()
        async def list_tools() -> list[types.Tool]:
            upstream.handled.append((number, "tools/list"))
            return [item.model_copy(deep=True) for item in (APP_CATALOG if upstream.catalog == "app"
                                                            else PLAIN_CATALOG)]

        @server.call_tool(validate_input=False)
        async def call_tool(name: str, arguments: dict):
            upstream.handled.append((number, "tools/call", name))
            return await upstream.tool(name, arguments or {})

        async def list_resources(request):
            upstream.handled.append((number, "resources/list", params_of(request)))
            return types.ServerResult(PAGES[request.params.cursor if request.params else None])

        async def list_templates(request):
            upstream.handled.append((number, "resources/templates/list", params_of(request)))
            return types.ServerResult(TEMPLATES)

        async def read_resource(request):
            upstream.handled.append((number, "resources/read", params_of(request)))
            uri = str(request.params.uri)
            if uri in ERRORS:
                raise McpError(types.ErrorData(code=ERRORS[uri][0], message=ERRORS[uri][1]))
            if uri == BOOM:
                raise ValueError("boom: fixed")
            return types.ServerResult(read_result(uri))

        if self.resources in ("all", "list"):
            server.request_handlers[types.ListResourcesRequest] = list_resources
        if self.resources == "all":
            server.request_handlers[types.ListResourceTemplatesRequest] = list_templates
            server.request_handlers[types.ReadResourceRequest] = read_resource
        capabilities = dump(server.get_capabilities(NotificationOptions(), {}))
        capabilities.pop("resources", None)
        if self.declares:                      # the relay never copies subscribe/listChanged: it relays neither
            capabilities["resources"] = {"subscribe": True, "listChanged": True}
        if self.extensions:
            capabilities["extensions"] = copy.deepcopy(self.extensions)
        if self.experimental:
            capabilities["experimental"] = copy.deepcopy(self.experimental)
        return server, InitializationOptions(server_name=server.name, server_version=version,
                                             capabilities=types.ServerCapabilities.model_validate(capabilities))

    async def tool(self, name, args):
        base = {"ok": True, "contract": "l3-v2", "store_instance_id": "store", "replay_permitted": False}
        if name == "memory_request_status":          # the l3-v2 double of test_relay_journal_l3
            if "arguments" in args:
                return response({**base, "scope": '["project", "p"]', "operation": args["operation"],
                                 "raw_args_sha256": raw_args_sha256(args["arguments"])})
            return response({**base, "request_id": args["request_id"],
                             **self.receipts.get(args["request_id"], {"status": "not_found"})})
        if name == "memory_search":
            if self.slow is not None:
                await self.slow.wait()
            return response({"ok": True, "results": []})
        if name == "memory_chat_save":
            self.effects += 1
            self.receipts[args["request_id"]] = {"status": "completed", "result": {"effect": self.effects}}
            return response({"effect": self.effects})
        if name == mcp_app.OPEN_DASHBOARD:
            return types.CallToolResult(content=[types.TextContent(type="text", text="fallback text")],
                                        structuredContent={"ok": True, "schema": mcp_app.DASHBOARD_SCHEMA})
        return response({"ok": False, "error": "unknown tool"})


class Faulty:
    """The upstream session as the owner uses it. Records each call; a scripted fault is raised once the server has
    answered (the request was sent and handled, the answer is lost)."""

    def __init__(self, session, upstream, number):
        self._session, self._upstream, self._number = session, upstream, number

    def __getattr__(self, name):
        attribute = getattr(self._session, name)
        if name.startswith("_") or not callable(attribute):
            return attribute

        async def call(*args, **kwargs):
            key = (name, args[0]) if name == "call_tool" else name
            self._upstream.sent.append((self._number, name) + ((args[0],) if name == "call_tool" else ()))
            result = await attribute(*args, **kwargs)
            faults = self._upstream.faults.get(key)
            if faults:
                raise faults.pop(0)
            return result
        return call


# ------------------------------------------------------------------------------------------------ the harness
@pytest.fixture
def settings(tmp_path, monkeypatch):
    port = ui.free_port()
    assert port != ui.PRODUCTION_PORT
    monkeypatch.setenv("MEMORY_V4_RELAY_JOURNAL_DIR", str(tmp_path / "ops" / "relay"))
    create_token(tmp_path / "token")
    return OpsSettings(url=f"http://127.0.0.1:{port}/mcp/", token_file=tmp_path / "token",
                       store_dir=tmp_path / "store", backup_dir=tmp_path / "backup", backup_key=tmp_path / "key",
                       ops_dir=tmp_path / "ops", service_label=None)


def journal_files(settings):
    root = settings.ops_dir / "relay"
    return sorted(p.name for p in root.rglob("*") if p.is_file()) if root.exists() else []


def run(monkeypatch, settings, upstream, scenario, *, ui_caps=True):
    """``relay.serve`` (real) between ``upstream`` and one downstream client announcing ``ui_caps``
    (``ui_client_440.capabilities``; None: the official ``ClientSession``). ``scenario(client, init, made)`` runs
    with ``made`` = {"relay": Relay, "durable": DurableRelay}; returns ``made`` after a clean shutdown."""
    made = {}

    class RecordingRelay(relay.Relay):
        def __init__(self, send, **kw):  # 4.4.0 Lot 5: state=
            super().__init__(send, **kw)
            made["relay"] = self

    class RecordingDurable(relay.DurableRelay):
        def __init__(self, transport, ops_settings):
            super().__init__(transport, ops_settings)
            made["durable"] = self

    async def alive(_settings):
        return True                              # the fake upstream has no TCP port

    async def probe(session):
        return "store"                           # 4.4.0 (Lot 5): the store of Upstream.tool, attested without a call

    monkeypatch.setattr(relay, "Relay", RecordingRelay)
    monkeypatch.setattr(relay, "DurableRelay", RecordingDurable)
    monkeypatch.setattr(relay, "_open", upstream.open)
    monkeypatch.setattr(relay, "_port_alive", alive)
    monkeypatch.setattr(relay, "probe_store_identity", probe)

    async def guarded(_settings, **_):          # 4.5.0 (Lot 2, v5): the guard of this upstream, asked before the token
        return None
    monkeypatch.setattr(relay, "_require_memory_server", guarded)

    async def main():
        to_relay, relay_in = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        relay_out, from_relay = anyio.create_memory_object_stream[SessionMessage](32)

        @asynccontextmanager
        async def stdio():
            async with relay_in, relay_out:
                yield relay_in, relay_out

        monkeypatch.setattr(relay, "stdio_server", stdio)
        session = ClientSession if ui_caps is None else partial(ui.ui_client_session_class(), ui=ui_caps)
        with anyio.fail_after(60):
            async with anyio.create_task_group() as group:
                group.start_soon(relay.serve, settings)
                async with to_relay, from_relay:
                    async with session(from_relay, to_relay) as client:
                        init = await client.initialize()
                        await scenario(client, init, made)
        return made

    return CLOCK.run(main)


async def read_error(awaitable):
    with pytest.raises(McpError) as caught:
        await awaitable
    return caught.value.error


def local_status(result):
    assert not result.isError, result.content
    return result.structuredContent


# ------------------------------------------------------------------------------------------------- handshake
EXPECTED_HANDSHAKE = {
    "4.4.0": ({"subscribe": False, "listChanged": False}, {UI_EXTENSION: {}}),
    "no-extension": ({"subscribe": False, "listChanged": False}, None),
    "extension-only": (None, None),
    "4.3.1": (None, None),
}


@pytest.mark.parametrize("kind", sorted(EXPECTED_HANDSHAKE))
def test_handshake_declares_resources_and_ui_extension_only_as_the_upstream_does(monkeypatch, settings, kind):
    upstream = Upstream(kind)
    resources, extensions = EXPECTED_HANDSHAKE[kind]

    async def scenario(client, init, made):
        capabilities = dump(init.capabilities)
        assert capabilities.get("resources") == resources
        assert capabilities.get("extensions") == extensions
        assert "tools" in capabilities and capabilities.get("experimental") in (None, {})
        report = local_status(await client.call_tool("memory_request_status", {}))["connection"]
        assert report["resources"] == ("relayed" if resources else "not_offered_upstream")
        assert report["ui_extension"] is (extensions is not None)

    run(monkeypatch, settings, upstream, scenario)
    assert upstream.connections == 1


def test_unknown_extensions_and_experimental_are_never_forwarded(monkeypatch, settings):
    declared = {UI_EXTENSION: {"marker": [1, {"kept": "as declared"}]}, "x.example/other": {"x": 1}}
    upstream = Upstream("4.4.0", extensions=declared, experimental={"x.example/exp": {"on": True}})

    async def scenario(client, init, made):
        capabilities = dump(init.capabilities)
        assert capabilities["extensions"] == {UI_EXTENSION: declared[UI_EXTENSION]}     # a copy, allow-list of one
        assert "x.example/exp" not in (capabilities.get("experimental") or {})

    run(monkeypatch, settings, upstream, scenario)


# ------------------------------------------------------------------------------------------------- the gate
def upstream_tools(catalog=APP_CATALOG):
    return [item for item in catalog if item.name != "memory_request_status"]


def test_ui_client_receives_every_upstream_tool_meta_verbatim(monkeypatch, settings):
    upstream = Upstream("4.4.0")

    async def scenario(client, init, made):
        tools = (await client.list_tools()).tools
        assert [dump(item) for item in tools[:-1]] == [dump(item) for item in upstream_tools()]
        assert tools[-1].name == "memory_request_status" and tools[-1].meta is None         # the local descriptor
        assert tools[[t.name for t in tools].index(mcp_app.OPEN_DASHBOARD)].meta == mcp_app.TOOL_META[
            mcp_app.OPEN_DASHBOARD]
        listed = await client.list_resources()
        assert dump(listed) == dump(PAGES[None])

    run(monkeypatch, settings, upstream, scenario)


NOT_UI = {
    "official-client": None,
    "no-announcement": False,
    "extensions-absent": {"experimental": {}},
    "other-mime": {"extensions": {UI_EXTENSION: {"mimeTypes": ["text/html"]}}},
    "mime-with-space": {"extensions": {UI_EXTENSION: {"mimeTypes": ["text/html; profile=mcp-app"]}}},
    "mime-not-a-list": {"extensions": {UI_EXTENSION: {"mimeTypes": UI_MIME}}},
    "under-experimental": {"experimental": {UI_EXTENSION: {"mimeTypes": [UI_MIME]}}},
}


@pytest.mark.parametrize("announcement", sorted(NOT_UI))
def test_non_ui_client_receives_exactly_the_shared_stdio_gate(monkeypatch, settings, announcement):
    upstream = Upstream("4.4.0")

    async def scenario(client, init, made):
        tools = (await client.list_tools()).tools
        expected = mcp_app.present_tools([item.model_copy(deep=True) for item in upstream_tools()], False)
        assert [dump(item) for item in tools[:-1]] == [dump(item) for item in expected]
        assert [item.name for item in tools] == ["memory_search", "memory_timeline", "memory_chat_save",
                                                 "memory_request_status"]
        assert all(not (item.meta or {}).keys() & {"ui", mcp_app.ANTIGRAVITY_UI} for item in tools)
        sent = len(upstream.sent)
        assert (await client.list_resources()).resources == []                       # A2, nothing asked upstream
        assert len(upstream.sent) == sent
        read = await client.read_resource(DASHBOARD_URI)                              # served to everyone
        assert hashlib.sha256(read.contents[0].text.encode()).digest() == hashlib.sha256(BIG_HTML.encode()).digest()
        opened = await client.call_tool(mcp_app.OPEN_DASHBOARD, {})                   # hidden, still callable
        assert opened.structuredContent == {"ok": True, "schema": mcp_app.DASHBOARD_SCHEMA}

    run(monkeypatch, settings, upstream, scenario, ui_caps=NOT_UI[announcement])


def test_catalog_helpers_still_read_the_unfiltered_snapshot():
    catalog = relay.SessionToolCatalog()
    app_only = {"ui": {"visibility": ["app"]}}       # hidden from a client without the UI capability
    hidden_save = types.Tool(**{"name": "memory_chat_save", "_meta": app_only,
                                "inputSchema": {"type": "object", "properties": {"client_provenance": {}}}})
    hidden_brief = types.Tool(**{"name": "memory_session_brief", "_meta": app_only, "inputSchema": {
        "type": "object", "properties": {"wire_format": {"enum": ["legacy", "compact_v2"]}, "budget_tokens": {},
                                         "client_id": {}}}})

    class Transport:
        async def submit(self, op, *, replay):
            assert replay
            return types.ListToolsResult(tools=[*APP_CATALOG[2:4], hidden_save, hidden_brief])

    CLOCK.run(catalog.prefetch, Transport())
    assert [item.name for item in catalog.tools()] == ["memory_request_status"]            # closed by default
    assert [item.name for item in catalog.tools(True)] == [mcp_app.OPEN_DASHBOARD, mcp_app.LIST_ITEMS,
                                                           "memory_chat_save", "memory_session_brief",
                                                           "memory_request_status"]
    assert catalog.names() == {mcp_app.OPEN_DASHBOARD, mcp_app.LIST_ITEMS, "memory_chat_save",
                               "memory_session_brief", "memory_request_status"}
    assert catalog.brief_contract() == ({"legacy", "compact_v2"}, True)
    assert catalog.mutation_client_supported("memory_chat_save") and catalog.brief_client_supported()


# ------------------------------------------------------------------------------------------ resources: reads
def test_resources_list_and_read_are_relayed_losslessly(monkeypatch, settings):
    upstream = Upstream("4.4.0")

    async def scenario(client, init, made):
        first = await client.list_resources()
        assert dump(first) == dump(PAGES[None]) and first.nextCursor == "page-2"
        second = await client.list_resources(params=types.PaginatedRequestParams(cursor=first.nextCursor))
        assert dump(second) == dump(PAGES["page-2"])
        templates = await client.list_resource_templates()
        assert dump(templates) == dump(TEMPLATES)
        read = await client.read_resource(DASHBOARD_URI)
        assert dump(read) == dump(read_result(DASHBOARD_URI))                  # uri, exact MIME, _meta, extra field
        assert read.contents[0].mimeType == "text/html;profile=mcp-app" and str(read.contents[0].uri) == DASHBOARD_URI
        assert len(read.contents[0].text.encode("utf-8")) > mcp_app.MAX_BYTES
        assert hashlib.sha256(read.contents[0].text.encode("utf-8")).hexdigest() == hashlib.sha256(
            BIG_HTML.encode("utf-8")).hexdigest()
        # The downstream request's _meta (progress token) is never copied upstream.
        meta = {"progressToken": 7, "x.example/m": "downstream only"}
        request = types.ReadResourceRequest(params=types.ReadResourceRequestParams(**{"uri": DASHBOARD_URI,
                                                                                         "_meta": meta}))
        again = await client.send_request(types.ClientRequest(request), types.ReadResourceResult)
        assert dump(again) == dump(read)
        listing = types.ListResourcesRequest(params=types.PaginatedRequestParams(**{"_meta": meta}))
        assert dump(await client.send_request(types.ClientRequest(listing), types.ListResourcesResult)) == dump(first)

    run(monkeypatch, settings, upstream, scenario)
    assert [entry[1:] for entry in upstream.handled if entry[1].startswith("resources/")] == [
        ("resources/list", None), ("resources/list", {"cursor": "page-2"}), ("resources/templates/list", None),
        ("resources/read", {"uri": DASHBOARD_URI}), ("resources/read", {"uri": DASHBOARD_URI}),
        ("resources/list", None)]
    assert upstream.connections == 1


def test_resource_traffic_never_touches_journal_preflight_or_guard(monkeypatch, settings):
    upstream = Upstream("4.4.0")
    upstream.faults["read_resource"] = [ConnectionError("answer lost")]           # one lost answer, replayed once

    async def scenario(client, init, made):
        for _ in range(3):
            await client.read_resource(DASHBOARD_URI)
        await client.list_resources()
        await client.list_resource_templates()
        assert (await read_error(client.read_resource("ui://memory-os/e32002.html"))).code == -32002
        assert made["durable"].journal is None and journal_files(settings) == []
        status = local_status(await client.call_tool("memory_request_status", {}))
        assert status["unresolved_count"] == 0 and status["connection"]["resources"] == "relayed"
        assert status["connection"]["ui_extension"] is True

    run(monkeypatch, settings, upstream, scenario)
    assert [entry for entry in upstream.handled if entry[1] == "tools/call"] == []       # no preflight, nothing else
    assert all(entry[1] != "call_tool" for entry in upstream.sent)
    assert upstream.count("read_resource") == 5 and upstream.connections == 2


# ------------------------------------------------------------------------------- definitive refusals, errors
def test_431_upstream_resources_are_refused_definitively_by_the_relay(monkeypatch, settings):
    upstream = Upstream("4.3.1")

    async def scenario(client, init, made):
        for call in (client.list_resources, partial(client.read_resource, DASHBOARD_URI),
                     client.list_resource_templates):
            error = await read_error(call())
            assert error.code == types.METHOD_NOT_FOUND and "uncertain" not in error.message.lower()
        assert made["relay"].last_error is None
        assert not (await client.call_tool("memory_search", {})).isError
        report = local_status(await client.call_tool("memory_request_status", {}))["connection"]
        assert report["resources"] == "not_offered_upstream" and report["ui_extension"] is False

    run(monkeypatch, settings, upstream, scenario)
    assert not [entry for entry in upstream.sent if "resource" in entry[1]]
    assert upstream.connections == 1


def test_inconsistent_upstream_method_not_found_is_definitive_without_retry_or_reconnect(monkeypatch, settings):
    upstream = Upstream("inconsistent")

    async def scenario(client, init, made):
        error = await read_error(client.read_resource(DASHBOARD_URI))
        assert (error.code, error.message) == (
            types.METHOD_NOT_FOUND, relay.RESOURCE_METHOD_ABSENT.format(method="resources/read"))
        assert "definitive" in error.message and "uncertain" not in error.message
        assert made["relay"].last_error is None
        assert dump(await client.list_resources()) == dump(PAGES[None])                 # the connection is sound

    run(monkeypatch, settings, upstream, scenario)
    assert upstream.count("read_resource") == 1 and upstream.connections == 1


@pytest.mark.parametrize("uri,code,message", [
    ("ui://memory-os/e32002.html", -32002, "Resource not found"),
    ("ui://memory-os/e32602.html", -32602, "Invalid params: fixed"),
    (BOOM, 0, "boom: fixed"),
])
def test_upstream_resource_errors_pass_through_unchanged(monkeypatch, settings, uri, code, message):
    upstream = Upstream("4.4.0")

    async def scenario(client, init, made):
        error = await read_error(client.read_resource(uri))
        assert (error.code, error.message) == (code, message)
        assert made["relay"].last_error is None

    run(monkeypatch, settings, upstream, scenario)
    assert upstream.count("read_resource") == 1 and upstream.connections == 1


LOST = {"connection-closed": lambda: McpError(types.ErrorData(code=types.CONNECTION_CLOSED, message="closed")),
        "read-timeout": lambda: McpError(types.ErrorData(code=408, message="timed out")),
        "session-terminated": lambda: McpError(types.ErrorData(code=32600, message="Session terminated")),
        "connection-error": lambda: ConnectionError("reset")}


@pytest.mark.parametrize("lost", sorted(LOST))
@pytest.mark.parametrize("times", [1, 2])
def test_transport_loss_during_a_read_is_retried_once_then_a_read_failure_never_uncertain(
        monkeypatch, settings, lost, times):
    upstream = Upstream("4.4.0")
    upstream.faults["read_resource"] = [LOST[lost]() for _ in range(times)]

    async def scenario(client, init, made):
        if times == 1:
            assert dump(await client.read_resource(DASHBOARD_URI)) == dump(read_result(DASHBOARD_URI))
            return
        error = await read_error(client.read_resource(DASHBOARD_URI))
        assert (error.code, error.message) == (types.INTERNAL_ERROR, relay.RESOURCE_READ_FAILED.format(
            code="upstream_unavailable", method="resources/read"))
        assert "reading again later is safe" in error.message
        assert relay.UNCERTAIN not in error.message and "uncertain" not in error.message.lower()
        assert made["relay"].last_error["code"] == "upstream_unavailable"
        assert dump(await client.read_resource(DASHBOARD_URI)) == dump(read_result(DASHBOARD_URI))

    made = run(monkeypatch, settings, upstream, scenario)
    assert upstream.count("read_resource") == (2 if times == 1 else 3)
    assert upstream.connections == (2 if times == 1 else 3)
    assert made["durable"].journal is None and journal_files(settings) == []


@pytest.mark.parametrize("code", ["token_missing", "authentication_rejected", "identity_changed"])
def test_token_and_identity_errors_on_reads_are_read_failures(monkeypatch, settings, code):
    upstream = Upstream("4.4.0")
    if code == "authentication_rejected":
        upstream.opens[1] = httpx.HTTPStatusError("401", request=httpx.Request("POST", settings.url),
                                                  response=httpx.Response(401))
    if code == "identity_changed":
        # 4.5.0 (Lot 2, D4): another version on the same store is served again; another server name still locks.
        upstream.opens[1] = "another-server@4.4.0"

    async def scenario(client, init, made):
        os.remove(settings.token_file)                    # a missing or rotated token: reconnect, nothing sent
        if code != "token_missing":
            create_token(settings.token_file)
        before = upstream.count("read_resource")
        error = await read_error(client.read_resource(DASHBOARD_URI))
        assert (error.code, error.message) == (types.INTERNAL_ERROR, relay.RESOURCE_READ_FAILED.format(
            code=code, method="resources/read"))
        assert "uncertain" not in error.message.lower() and made["relay"].last_error["code"] == code
        assert upstream.count("read_resource") == before

    run(monkeypatch, settings, upstream, scenario)
    assert [entry for entry in upstream.handled if entry[0] == 1] == []    # beyond initialize, nothing at all
    assert upstream.connections == (1 if code == "token_missing" else 2)


def test_read_queued_behind_a_slow_call_times_out_without_being_sent(monkeypatch, settings):
    upstream = Upstream("4.4.0")
    upstream.slow = anyio.Event()
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 0.3)
    results = []

    async def scenario(client, init, made):
        async def slow_search():
            results.append(await client.call_tool("memory_search", {}))

        async with anyio.create_task_group() as group:
            group.start_soon(slow_search)
            while upstream.count("call_tool") == 0:
                await anyio.sleep(0.01)
            error = await read_error(client.read_resource(DASHBOARD_URI))
            assert (error.code, error.message) == (types.INTERNAL_ERROR, relay.RESOURCE_READ_FAILED.format(
                code="control_timeout", method="resources/read"))
            upstream.slow.set()
        assert len(results) == 1 and not results[0].isError
        assert upstream.count("read_resource") == 0                         # abandoned in the queue, never sent

    run(monkeypatch, settings, upstream, scenario)
    assert [entry[2] for entry in upstream.handled if entry[1] == "tools/call"] == ["memory_search"]


def test_subscribe_and_prompts_are_not_relayed(monkeypatch, settings):
    upstream = Upstream("4.4.0")

    async def scenario(client, init, made):
        assert (await read_error(client.subscribe_resource(DASHBOARD_URI))).code == types.METHOD_NOT_FOUND
        assert (await read_error(client.unsubscribe_resource(DASHBOARD_URI))).code == types.METHOD_NOT_FOUND
        assert (await read_error(client.list_prompts())).code == types.METHOD_NOT_FOUND

    run(monkeypatch, settings, upstream, scenario)
    assert [entry[1] for entry in upstream.sent] == ["list_tools"]                  # the prefetch only


# ------------------------------------------------------------------------------------- mutations: unchanged rule
MUTATIONS_431 = {"memory_chat_save", "memory_add_facts", "memory_block_set", "memory_forget", "memory_ingest",
                 "memory_migrate_v3", "memory_consolidate", "memory_compact", "memory_task_create",
                 "memory_task_update", "memory_block_compare_and_set"}


def test_mutation_non_replay_rule_is_unchanged(monkeypatch, settings):
    assert MUTATIONS == MUTATIONS_431 and not READS & MUTATIONS
    assert mcp_app.UI_TOOLS <= READS and mcp_app.APP_MUTATIONS <= MUTATIONS
    upstream = Upstream("4.4.0")
    upstream.faults[("call_tool", "memory_chat_save")] = [ConnectionError("cut after the server applied it")]

    async def scenario(client, init, made):
        saved = await client.call_tool("memory_chat_save", {"messages": [{"role": "user", "content": "x"}],
                                                            "request_id": "cut-1"})
        assert saved.isError and "outcome uncertain" in saved.content[0].text
        path = made["durable"].journal.path
        original = path.read_bytes()
        assert b"sending" in original and b"cut-1" in original
        read = await client.read_resource(DASHBOARD_URI)                       # reconnects, reads, journals nothing
        assert hashlib.sha256(read.contents[0].text.encode()).hexdigest() == hashlib.sha256(
            BIG_HTML.encode()).hexdigest()
        assert path.read_bytes() == original
        status = local_status(await client.call_tool("memory_request_status", {}))
        assert status["unresolved_count"] == 1 and status["unresolved"][0]["request_id"] == "cut-1"
        assert path.read_bytes() == original

    run(monkeypatch, settings, upstream, scenario)
    assert upstream.effects == 1                                                      # never replayed
    assert [entry[2] for entry in upstream.handled if entry[1] == "tools/call"] == [
        "memory_request_status", "memory_chat_save"]
    assert upstream.connections == 2


def test_result_of_a_tool_call_keeps_its_431_shape(monkeypatch, settings):
    """A17: the ``_meta`` of tool RESULTS is not relayed in 4.4.0 (no producer); content and structured content
    pass as before, the dashboard's bootstrap included."""
    upstream = Upstream("4.4.0")

    async def scenario(client, init, made):
        opened = await client.call_tool(mcp_app.OPEN_DASHBOARD, {"project": "p"})
        assert dump(opened) == {"content": [{"type": "text", "text": "fallback text"}],
                                "structuredContent": {"ok": True, "schema": mcp_app.DASHBOARD_SCHEMA},
                                "isError": False}
        searched = await client.call_tool("memory_search", {})
        assert json.loads(searched.content[0].text) == searched.structuredContent == {"ok": True, "results": []}

    run(monkeypatch, settings, upstream, scenario)
