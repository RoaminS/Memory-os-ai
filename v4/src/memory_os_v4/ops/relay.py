"""stdio → streamable-HTTP relay to the shared memory-os-v4 server (``memory-os-relay``).

For stdio-only MCP clients (Claude Desktop) and for clients that would otherwise need the bearer token in a
plain-text config (Claude Code ``.mcp.json``, Codex): the relay reads the token file on every (re)connection.

Lifecycle: ONE owner task opens, uses and closes the upstream connection (AnyIO task groups and cancel scopes
must be exited by the task that entered them). Handlers send requests to the owner through a channel; requests
are serialized. On a transport failure the owner closes the connection in its own task and reconnects for the next
request.

Mutations are never replayed: if the connection drops during a tool call, the server may already have applied it,
so the relay reports an *uncertain result* instead of risking a duplicate write. Tool listing (read-only) is
retried once after reconnecting.

4.4.0 (Lot 3, MCP App SEP-1865; D9, D24, arbitrages A2, A3, A17):

- The relay applies the gate of ``memory_os_v4.mcp_app`` for ITS downstream client, whose stdio session knows the
  capability (the stateless HTTP upstream never does and lists everything, A3): ``tools/list`` is
  ``mcp_app.present_tools(upstream catalog, ui)``, ``resources/list`` is empty for a client without the exact
  ``io.modelcontextprotocol/ui`` announcement (``mcp_app.present_resources(False)``), the very function of the stdio
  server. ``tools/call`` and ``resources/read`` are served to every client (the gate is a presentation).
- Resources are READS: ``resources/list``, ``resources/templates/list`` and ``resources/read`` are relayed through
  ``Relay.control`` (bounded, replayed once after a lost connection), never through ``DurableRelay.call``: no
  journal, no preflight, never an "uncertain" outcome. An error ANSWERED by the server (``McpError``) is final: passed
  through (an absent method as a definitive refusal), never retried, never a reconnection. They are relayed only when
  the upstream declares ``resources`` (a 4.3.x server does not: the methods do not exist here either).
- The relay declares ``resources`` and the UI extension downstream only if the upstream does; it never announces the
  extension upstream (the stateless upstream would forget it at the next request, and the relay connects before its
  client exists). Other extensions and ``experimental`` are never copied. The ``_meta`` of tool RESULTS is not relayed
  in 4.4.0 (no producer; deferred, A17).
"""

from __future__ import annotations

import copy
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import anyio
import mcp.types as types
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import McpError

from .. import mcp_app
from .auth import SecretFileError, http_client, read_token
from .durable_relay import DurableRelay, PreflightRefusal, MUTATIONS
from .settings import OpsSettings

UNCERTAIN = (
    "memory-os relay: uncertain result, the connection was lost during the call. Do not repeat the "
    "mutation until its status is resolved: an empty search does not prove it was not applied."
)
UNAVAILABLE = "memory-os relay: the memory server is unreachable; nothing was sent."
# 4.4.0 (A17): the two answers of a relayed resource method that did not succeed. Fixed texts: a code, never content.
RESOURCE_METHOD_ABSENT = (
    "memory-os relay: the memory server does not offer {method}; this is definitive: nothing was changed and "
    "retrying will not help (server older than 4.4.0 or without MCP App resources).")
RESOURCE_READ_FAILED = (
    "memory-os relay: {code}: {method} was not answered; resource reads change nothing, so reading again later is "
    "safe.")
# The JSON-RPC errors that the CLIENT side of ``mcp`` 1.30.0 synthesizes for a lost transport, as opposed to an
# answer of the server: the stream closed (shared/session.py, CONNECTION_CLOSED), a read timeout (shared/session.py,
# 408), an HTTP 404 "Session terminated" (client/streamable_http.py, 32600). To review at any upgrade of ``mcp``.
TRANSPORT_ERROR_CODES = frozenset({types.CONNECTION_CLOSED, 408, 32600})

Operation = Callable[[ClientSession], Awaitable[Any]]
CATALOG_PREFETCH_TIMEOUT_S = 5.0
CONTROL_TIMEOUT_S = 4  # bound of a control read (Relay.control): status, local inventory, resources


@dataclass
class _Request:
    op: Operation
    reply: MemoryObjectSendStream = field(repr=False)
    rotations: int = 0
    abandoned: anyio.Event = field(default_factory=anyio.Event, repr=False)


class _Failed:
    def __init__(self, exc: BaseException, sent: bool) -> None:
        self.exc, self.sent = exc, sent


async def _port_alive(settings: OpsSettings) -> bool:
    """TCP-level liveness: a busy server still completes the handshake; a dead one refuses it."""
    try:
        with anyio.fail_after(2):
            stream = await anyio.connect_tcp("127.0.0.1" if "::1" not in settings.url else "::1", settings.port)
        await stream.aclose()
        return True
    except (OSError, TimeoutError):
        return False


async def _guarded(op: Operation, session: ClientSession, settings: OpsSettings,
                   abandoned: anyio.Event | None = None) -> Any:
    """Run ``op``; abort it if the server stops accepting connections (the MCP client would otherwise wait
    forever for a response that will never come). Two consecutive refusals, 1 s apart, mean the server is gone."""
    box: dict[str, Any] = {}

    async def run(scope: anyio.CancelScope) -> None:
        box["value"] = await op(session)
        scope.cancel()

    async def watch() -> None:
        refusals = 0
        while True:
            await anyio.sleep(1.0)
            refusals = 0 if await _port_alive(settings) else refusals + 1
            if refusals >= 2:
                raise ConnectionError("memory server stopped accepting connections")

    async def cancelled() -> None:
        if abandoned is None:
            await anyio.sleep_forever()
        else:
            await abandoned.wait()
            raise TimeoutError("caller abandoned operation; outcome may be uncertain")

    async with anyio.create_task_group() as tg:
        tg.start_soon(run, tg.cancel_scope)
        tg.start_soon(watch)
        tg.start_soon(cancelled)
    return box["value"]


async def _open(stack: AsyncExitStack, settings: OpsSettings) -> tuple[ClientSession, types.InitializeResult]:
    if read_token(settings.token_file) is None:
        raise SecretFileError("token_missing: nothing sent")
    client = await stack.enter_async_context(http_client(settings))
    read, write, _ = await stack.enter_async_context(streamable_http_client(settings.url, http_client=client))
    session = await stack.enter_async_context(ClientSession(read, write))
    with anyio.fail_after(3):
        init = await session.initialize()
    return session, init


async def owner(
    settings: OpsSettings,
    requests: MemoryObjectReceiveStream,
    ready: Callable[[types.InitializeResult | BaseException], None],
) -> None:
    """Single owner of the upstream connection. ``ready`` is called once with the first initialize result (or the
    first connection error). After a failure, the next request triggers one reconnection attempt before it is
    served; if that attempt fails the request is answered "unavailable" (nothing was sent)."""
    first = True
    initial_identity = None
    identity_blocked = False
    carry: _Request | None = None  # received, not yet sent upstream
    inflight: _Request | None = None  # sent upstream, no answer yet
    async with requests:
        while True:
            try:
                async with AsyncExitStack() as stack:  # entered AND exited in this task only
                    if identity_blocked:
                        raise RuntimeError("identity_changed: client restart required")
                    token = read_token(settings.token_file)
                    session, init = await _open(stack, settings)
                    identity = (init.serverInfo.name, getattr(init.serverInfo, "version", None))
                    if initial_identity is not None and identity != initial_identity:
                        identity_blocked = True
                        raise RuntimeError("identity_changed: server handshake changed; restart client after review")
                    initial_identity = identity
                    if first:
                        first = False
                        ready(init)
                    while True:
                        req, carry = (carry, None) if carry is not None else (await _next_or_none(requests), None)
                        if req is None:
                            return  # channel closed: relay shutting down
                        if req.abandoned.is_set():
                            await req.reply.aclose()
                            continue
                        carry = req  # not sent; preserve across token validation failure.
                        if read_token(settings.token_file) != token:
                            if req.rotations >= 1:
                                raise ValueError("Token changed repeatedly; nothing sent")
                            req.rotations += 1
                            break  # atomic token rotation: reconnect before the next request, never replay.
                        carry = None
                        inflight = req
                        try:
                            result = await _guarded(req.op, session, settings, req.abandoned)
                        except Exception as exc:  # transport failure while the request was in flight
                            inflight = None
                            await _reply(req, _Failed(exc, sent=True))
                            break  # leave the stack here (same task); reconnect on the next request
                        inflight = None
                        await _reply(req, result)
            except Exception as exc:  # connection lost (transport task group failed), or could not (re)connect
                if first:
                    ready(exc)
                    return
                if inflight is not None:  # the transport died under an in-flight request: outcome uncertain
                    await _reply(inflight, _Failed(exc, sent=True))
                    inflight = None
                if carry is not None:
                    await _reply(carry, _Failed(exc, sent=False))
                    carry = None
            if carry is None:
                carry = await _next_or_none(requests)
            if carry is None:
                return


async def _next_or_none(requests: MemoryObjectReceiveStream) -> _Request | None:
    try:
        return await requests.receive()
    except (anyio.EndOfStream, anyio.ClosedResourceError):
        return None


async def _reply(req: _Request, value: Any) -> None:
    try:
        async with req.reply:
            await req.reply.send(value)
    except (anyio.BrokenResourceError, anyio.ClosedResourceError):
        pass


def _identity_changed(exc):
    return "identity_changed" in str(exc) or any(_identity_changed(e) for e in getattr(exc, "exceptions", ()))


def error_code(exc):
    """Stable redacted diagnostics, including nested transport exception groups."""
    import httpx
    if _identity_changed(exc):
        return "identity_changed"
    if isinstance(exc, SecretFileError):
        return "token_missing" if str(exc).startswith("token_missing:") else "token_invalid"
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
        return "authentication_rejected"
    if isinstance(exc, TimeoutError):
        return "control_timeout"
    for child in getattr(exc, "exceptions", ()):
        code = error_code(child)
        if code != "upstream_unavailable":
            return code
    return "upstream_unavailable"


class Relay:
    """Handler-side facade: submit an operation to the owner and wait for its result."""

    def __init__(self, send: MemoryObjectSendStream) -> None:
        self._send = send
        self.last_error = None
        self.handshake = None

    async def control(self, op: Operation) -> Any:
        """Bound only control reads, not slow searches or mutations. Cancellation
        wakes the owner even if a silent upstream still accepts TCP connections."""
        try:
            with anyio.fail_after(CONTROL_TIMEOUT_S):
                return await self.submit(op, replay=True)
        except TimeoutError:
            self.last_error = {"code": "control_timeout", "sent": None, "replay_permitted": False}
            raise RuntimeError("control_timeout: no mutation replay; inspect local request status") from None

    async def submit(self, op: Operation, *, replay: bool) -> Any:
        for attempt in (0, 1):
            reply_send, reply_recv = anyio.create_memory_object_stream(1)
            request = _Request(op, reply_send)
            try:
                await self._send.send(request)
                async with reply_recv:
                    value = await reply_recv.receive()
            finally:
                request.abandoned.set()
            if not isinstance(value, _Failed):
                self.last_error = None
                return value
            code = error_code(value.exc)
            self.last_error = {"code": code, "sent": value.sent,
                               "replay_permitted": False}
            if not value.sent:
                if _identity_changed(value.exc):
                    raise RuntimeError("identity_changed: restart the client after operator review") from value.exc
                raise RuntimeError(f"{code}: {UNAVAILABLE}") from value.exc
            if not replay or attempt == 1:
                raise RuntimeError(UNCERTAIN) from value.exc
        raise AssertionError("unreachable")


class SessionToolCatalog:
    """Session-bound descriptors, not a claim that the upstream is reachable.

    MCP clients (and the server SDK) can list tools while validating a LOCAL
    status result. That path must never queue an upstream request, even when a
    mutation is in flight. New upstream capabilities require a new client session.
    """

    def __init__(self) -> None:
        self._tools: list[types.Tool] = []

    async def prefetch(self, relay: Relay) -> None:
        try:
            with anyio.move_on_after(CATALOG_PREFETCH_TIMEOUT_S):
                result = await relay.submit(lambda session: session.list_tools(), replay=True)
                self._tools = [tool.model_copy(deep=True) for tool in result.tools
                               if tool.name != "memory_request_status"]
        except Exception:
            # Preserve a previous valid snapshot if a refresh ever fails. Never
            # catch cancellation or advertise invented upstream capabilities.
            pass

    def tools(self, ui: bool = False) -> list[types.Tool]:
        """The catalog as THIS downstream client may see it (4.4.0, A2): ``mcp_app.present_tools`` of the snapshot,
        the very gate of the stdio server; closed by default (no UI tool, no UI ``_meta``)."""
        from ..models import RequestStatusIn
        # Always own this descriptor: an upstream outputSchema could reject the
        # relay-local unresolved inventory, which has a different response shape.
        local = types.Tool(name="memory_request_status",
                           description="Local unresolved calls; no automatic replay. Available during upstream outages.",
                           inputSchema=RequestStatusIn.model_json_schema())
        return mcp_app.present_tools([tool.model_copy(deep=True) for tool in self._tools], ui) + [local]

    def names(self) -> frozenset[str]:
        """The UNFILTERED names of the session catalog (upstream snapshot and the local status tool), whatever a client
        is shown: for compatibility checks (``memory-os-admin ui``: ``mcp_app.APP_TOOLS`` must be offered upstream)."""
        return frozenset(tool.name for tool in self._tools) | {"memory_request_status"}

    def brief_contract(self):
        for tool in self._tools:
            if tool.name == "memory_session_brief" and tool.outputSchema is None:
                props = tool.inputSchema.get("properties", {})
                formats = props.get("wire_format", {}).get("enum", [])
                return {"legacy", *(["compact_v2"] if "compact_v2" in formats else [])}, "budget_tokens" in props
        return {"legacy"}, False

    def mutation_client_supported(self, name):
        return any(tool.name == name and 'client_provenance' in tool.inputSchema.get('properties', {}) for tool in self._tools)

    # Compatibility for existing callers of the 4.0.7 catalog API.
    fact_client_supported = mutation_client_supported

    def brief_client_supported(self):
        return any(tool.name == 'memory_session_brief' and 'client_id' in tool.inputSchema.get('properties', {})
                   for tool in self._tools)


# ------------------------------------------------------------------ 4.4.0 (Lot 3, A17): resources, relayed as reads
@dataclass(frozen=True)
class _UpstreamError:
    """An error ANSWERED by the server to a read: the connection is sound, the answer is final (no reconnection, no
    replay, ``last_error`` untouched)."""
    error: types.ErrorData


def _server_answer(call: Operation) -> Operation:
    """``call`` as an owner operation whose server-answered ``McpError`` is a VALUE (:class:`_UpstreamError`); a lost
    transport (``TRANSPORT_ERROR_CODES``, any other exception) still raises: the owner's reconnection path."""
    async def operation(session: ClientSession) -> Any:
        try:
            return await call(session)
        except McpError as exc:
            if exc.error.code in TRANSPORT_ERROR_CODES:
                raise
            return _UpstreamError(exc.error)
    return operation


async def relay_read(relay: Relay, call: Operation, *, method: str) -> Any:
    """One READ relayed upstream through ``Relay.control`` (bounded, replayed once after a lost connection), never
    journaled. Returns the server's result. Raises ``McpError`` only: the server's own error (an absent method as the
    definitive :data:`RESOURCE_METHOD_ABSENT`), or -32603 :data:`RESOURCE_READ_FAILED` with the relay's stable code
    when nothing was answered; never the "uncertain" text of mutations. Cancellation is never caught."""
    try:
        value = await relay.control(_server_answer(call))
    except Exception:
        code = (relay.last_error or {}).get("code") or "upstream_unavailable"
        raise McpError(types.ErrorData(code=types.INTERNAL_ERROR,
                                       message=RESOURCE_READ_FAILED.format(code=code, method=method))) from None
    if isinstance(value, _UpstreamError):
        if value.error.code == types.METHOD_NOT_FOUND:
            raise McpError(types.ErrorData(code=types.METHOD_NOT_FOUND,
                                           message=RESOURCE_METHOD_ABSENT.format(method=method)))
        raise McpError(value.error)
    return value


def upstream_offers_resources(init: types.InitializeResult) -> bool:
    return init.capabilities.resources is not None


def upstream_ui_extension(init: types.InitializeResult) -> dict | None:
    """The upstream's declaration of the UI extension (a copy), only when it also offers resources; None otherwise.
    An allow-list of ONE extension: the relay cannot relay the methods of any other one."""
    if not upstream_offers_resources(init):
        return None
    extensions = init.capabilities.model_dump(by_alias=True).get("extensions")
    value = extensions.get(mcp_app.UI_EXTENSION) if isinstance(extensions, dict) else None
    return copy.deepcopy(value) if isinstance(value, dict) else None


def initialization_options(server: Server, init: types.InitializeResult) -> InitializationOptions:
    """What the relay declares downstream: the SDK's capabilities of the handlers registered (``resources`` only when
    relayed, ``subscribe``/``listChanged`` False: neither is relayed), plus the UI extension as the upstream declares
    it, if it does. ``experimental`` and other extensions are never copied."""
    options = server.create_initialization_options()
    extension = upstream_ui_extension(init)
    if extension is not None:
        options.capabilities = options.capabilities.model_copy(
            update={"extensions": {mcp_app.UI_EXTENSION: extension}})
    return options


def _downstream_ui(server: Server) -> bool:
    """The gate for the request being served: the exact UI announcement of the downstream client (stdio: one client
    per relay process). Closed when unknown: the relay is never a stateless transport, nothing is delegated here."""
    try:
        params = server.request_context.session.client_params
    except LookupError:
        return False
    return params is not None and mcp_app.client_supports_ui(params.capabilities)


def _page(request) -> types.PaginatedRequestParams | None:
    """The downstream cursor only: the request's ``_meta`` (progress token...) is never copied upstream."""
    cursor = request.params.cursor if request.params is not None else None
    return types.PaginatedRequestParams(cursor=cursor) if cursor is not None else None


def register_resources(server: Server, relay: Relay) -> None:
    """``resources/list`` (gated, A2), ``resources/templates/list`` and ``resources/read`` relayed as reads.

    Raw request handlers, results returned as the server sent them (``uri`` of each content, exact ``mimeType``,
    ``_meta``, any extra field, ``nextCursor``): the ``read_resource`` decorator of ``mcp`` 1.30.0 would rebuild each
    content with the requested uri and a default ``text/plain`` type, the templates decorator would drop the cursor."""

    async def list_resources(request: types.ListResourcesRequest) -> types.ServerResult:
        if not _downstream_ui(server):
            return types.ServerResult(types.ListResourcesResult(resources=mcp_app.present_resources(False)))
        params = _page(request)
        return types.ServerResult(await relay_read(relay, lambda session: session.list_resources(params=params),
                                                   method="resources/list"))

    async def list_resource_templates(request: types.ListResourceTemplatesRequest) -> types.ServerResult:
        params = _page(request)
        return types.ServerResult(await relay_read(
            relay, lambda session: session.list_resource_templates(params=params), method="resources/templates/list"))

    async def read_resource(request: types.ReadResourceRequest) -> types.ServerResult:
        uri = request.params.uri
        return types.ServerResult(await relay_read(relay, lambda session: session.read_resource(uri),
                                                   method="resources/read"))

    server.request_handlers[types.ListResourcesRequest] = list_resources
    server.request_handlers[types.ListResourceTemplatesRequest] = list_resource_templates
    server.request_handlers[types.ReadResourceRequest] = read_resource


async def serve(settings: OpsSettings) -> None:
    send, recv = anyio.create_memory_object_stream(16)
    init_box: dict[str, Any] = {}
    init_event = anyio.Event()

    def ready(value) -> None:
        init_box["value"] = value
        init_event.set()

    async with anyio.create_task_group() as tg:
        tg.start_soon(owner, settings, recv, ready)
        await init_event.wait()
        init = init_box["value"]
        if isinstance(init, BaseException):
            print(f"memory-os relay: cannot reach {settings.url}: {error_code(init)}", file=sys.stderr)
            await send.aclose()
            raise SystemExit(1)
        relay = Relay(send)
        relay.handshake = {"name": init.serverInfo.name, "version": init.serverInfo.version}
        durable = DurableRelay(relay, settings)
        server = Server(init.serverInfo.name, version=init.serverInfo.version,
                        instructions=init.instructions)

        catalog = SessionToolCatalog()
        # 4.4.0 (A17): fixed for the session, like the identity (a new upstream capability needs a new client session).
        resources = upstream_offers_resources(init)
        durable.resources = "relayed" if resources else "not_offered_upstream"
        durable.ui_extension = upstream_ui_extension(init) is not None

        @server.list_tools()
        async def list_tools() -> list[types.Tool]:
            return catalog.tools(_downstream_ui(server))

        if resources:
            register_resources(server, relay)

        @server.call_tool(validate_input=False)
        async def call_tool(name: str, arguments: dict):
            if name == 'memory_session_brief' and durable.brief_client_supported:
                arguments = brief_client_arguments(arguments, server.request_context.session.client_params.clientInfo)
            if name in MUTATIONS:
                arguments = mutation_client_arguments(
                    name, arguments, server.request_context.session.client_params.clientInfo, catalog)
            try:
                res = await durable.call(name, arguments)
            except PreflightRefusal as exc:
                return types.CallToolResult(isError=True, structuredContent=exc.details,
                    content=[types.TextContent(type="text", text=str(exc))])
            if res.isError:
                text = "\n".join(c.text for c in res.content if isinstance(c, types.TextContent))
                raise RuntimeError(text or f"{name} failed")
            if res.structuredContent is not None:
                return res.content, res.structuredContent
            return res.content

        try:
            await catalog.prefetch(relay)
            durable.brief_wire_formats, durable.brief_budget_supported = catalog.brief_contract()
            durable.brief_client_supported = catalog.brief_client_supported()
            async with stdio_server() as (r, w):
                await server.run(r, w, initialization_options(server, init))
        finally:
            durable.close()
            await send.aclose()  # the owner exits its connection in its own task


def main() -> None:
    anyio.run(serve, OpsSettings.from_env())


def task_owner_arguments(arguments, client_info, *, creation=True):
    """Downstream initialize data, never a model override or authentication claim."""
    result = dict(arguments or {})
    client = {'client_id': client_info.name[:200], 'client_version': client_info.version[:80]}
    if creation:
        result['owner'] = {**(result.get('owner') or {}), **client}
    result['client_provenance'] = client
    return result


def mutation_client_arguments(name, arguments, client_info, catalog):
    """Only send provenance accepted by the upstream schema; overwrite claimed authors.

    clientInfo is a declaration made by the downstream application, not an
    authenticated identity. Keep task ownership separate from mutation authorship.
    """
    result = dict(arguments or {})
    if name == 'memory_task_create':
        result['owner'] = {**(result.get('owner') or {}),
                           'client_id': client_info.name[:200], 'client_version': client_info.version[:80]}
    if name in MUTATIONS and catalog.mutation_client_supported(name):
        result['client_provenance'] = {'client_id': client_info.name[:200],
                                       'client_version': client_info.version[:80]}
    else:
        # A stale/model-supplied field must not break a legacy server's schema.
        result.pop('client_provenance', None)
    return result


def brief_client_arguments(arguments, client_info):
    """Do not trust a model override; initialize clientInfo is still declarative."""
    return {**(arguments or {}), 'client_id': client_info.name[:200]}


if __name__ == "__main__":
    main()
