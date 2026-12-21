"""4.4.0, Lot 5 (SSH bridge V1 hardened; contract Chantier 4, D13, D14; arbitrages P9, P10, P11): the deterministic TCP
fault proxy of the relay's network tests, and the witnesses that go with it. A helper, NOT a test module (no ``test_``
prefix: never collected); imported by ``test_relay_tunnel_faults_440`` (and reusable by the bridge tests).

``FaultProxy`` plays the LOCAL END OF ``ssh -L`` on the loopback, in its own thread (asyncio, stdlib only):

- it listens on ``127.0.0.1`` on an EPHEMERAL port (bind 0, never 8765 nor 8766) and keeps listening for its whole life
  (no rebind); each accepted connection opens its own upstream connection at once, to the CURRENT target (a label of
  ``upstreams``), and stays bound to it, as an ssh channel does; a FIN on either side is passed to the other;
- it never modifies a byte: requests and responses are forwarded as read. It understands just enough HTTP/1.1 to
  delimit them (a request: line, headers, a ``Content-Length`` body; a response: ``Content-Length``, chunked or up
  to the end of the connection) and decodes their JSON-RPC bodies (a JSON body or the ``data:`` lines of server-sent
  events). Any other request framing (chunked, a POST without ``Content-Length``, an oversized head) is a proxy
  error: the connection is cut and nothing is forwarded (fail-closed: a test that sees ``errors`` fails);
- RULES are matched on the decoded REQUEST (kind, tool, request_id, upstream label), never on time; each fires
  ``times`` times (once by default) and ``fired(name)`` counts it (a test of a fault requires ``fired(rule) == 1``:
  a rule that silently stopped matching fails the test instead of letting it pass on nothing).

Kinds of a request: ``initialize``, ``notification``, ``list``, ``probe`` (``memory_request_status {}``, the relay's
store probe), ``preflight`` (``memory_request_status`` with ``operation`` and ``arguments``), ``status``
(``memory_request_status`` with ``request_id``), ``call`` (any other ``tools/call``), ``read`` (``resources/read``),
``other``; and ``connect`` for a rule matched at accept, before any request.

Actions (the faults of the contract's qualification line, l. 217-219):

- ``cut_after`` (cut after N bytes): the first ``nbytes`` bytes of the request are forwarded, then FIN on both sides
  (``nbytes=0``: nothing forwarded); with ``fraction`` instead: the complete head and that fraction of the body (a
  request cut WHILE its body is being sent);
- ``delay``: the request is held, not forwarded, until ``release(name)``; with ``late=True`` it is delivered even if the
  client has given up meanwhile (on a fresh upstream connection, its answer then only reaches the witness log): an
  "uncertain" request may still be executed after the relay stopped waiting;
- ``freeze``: ``scope="response"`` (default): the request is forwarded and executed, its complete response is held
  until ``release(name)`` (dropped if the client closes first); ``scope="tunnel"``: from the trigger on, nothing is
  relayed any more (the triggering request and every later one are held, ``held`` counts them), as with a stopped
  remote server behind a live ssh: the listener still accepts;
- ``refuse``: the triggering connection is reset (RST, nothing forwarded) and the next ``limit`` connections are reset
  at accept (``limit=None``: every one, until ``clear``); ``refused`` counts them;
- ``reset``: the client connection is reset (RST) at the matched request, nothing forwarded;
- ``cut_response``: the request is forwarded and executed, the whole response is read and dropped, then FIN to the
  client (the answer is lost after the effect);
- ``cut_in_response``: the response head (status line and headers: for server-sent events, the stream is open) is
  forwarded, the body with the result is dropped, then FIN to the client;
- ``switch``: the response is forwarded, then the target becomes ``target`` and EVERY connection is closed (FIN):
  the next connection reaches another server behind the same port (ssh reconnected elsewhere, a server restarted on
  another store);
- ``witness``: forwarded unchanged; the HTTP status and the decoded messages of the response are kept in
  ``rule.seen`` (proof that a server-side behaviour really crossed the proxy, e.g. a 421 or a probe answer).

The witness log (``events``) is ordered: ``open``, ``request``, ``rule``, ``forward`` (a COMPLETE request written
upstream), ``response``, ``held``, ``refused``, ``switch``, ``close``... ``forwarded(...)`` counts complete requests
forwarded; ``wait(predicate, timeout)`` blocks on a condition variable (no polling, no sleep) until the log satisfies
the predicate.

Also here: ``AUTHORITY_LAUNCHER`` and ``start_server`` (a REAL server of this tree in a child process whose Host
authority is the proxy's port while it is bound to another ephemeral port: D13 emulated on one host, two stores
"behind the same port"), ``store_counts`` (the store read through ``sqlite_store.open_readonly``, the protocol of the
product's own diagnostics), ``journal_states`` (the relay journal lines, in order) and ``RelayProcess`` (an
interactive JSON-RPC client on the pipes of a packaged relay). Every child gets the throwaway environment of
``ui_client_440.child_env`` (an ephemeral ``MEMORY_V4_URL``).

THE port guard of the bench (correction of the review: 8766 was not excluded everywhere): ``FORBIDDEN_PORTS`` (8765,
the production service; 8766, the documented other number of the ssh bridge, D13/P11) and ONE function,
``guard_port``, called BEFORE the network call it protects, for every listener the bench binds
(``ephemeral_socket``: the proxy, the child servers through ``AUTHORITY_LAUNCHER``, the fake upstreams of the tests),
every target it reaches (the upstreams of the proxy, at registration AND at each connection; ``connect``: a client of
the bench) and every URL or authority given to a child or to the in-process relay (``guard_env``, ``start_server``).
Port 0 (ephemeral) stays the rule: a forbidden port drawn by the OS is refused and drawn again, a bounded number of
times (see ``ephemeral_socket``). A refusal is ``ForbiddenPort`` (an ``AssertionError``: the test fails), raised
explicitly (never an ``assert``, which ``-O`` would remove).
"""
from __future__ import annotations

import asyncio
import json
import queue
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import ui_client_440 as ui

# 8765: the production service (ui_client_440, B8); 8766: the documented other number of the ssh bridge (D13, P11).
FORBIDDEN_PORTS = frozenset({ui.PRODUCTION_PORT, 8766})
HERE = Path(__file__).resolve().parent      # this helper's directory (imported by the child servers' launcher)
LOOPBACK = "127.0.0.1"
MAX_HEAD = 64 * 1024
MAX_BODY = 16 * 1024 * 1024
CONTROL_TIMEOUT_S = 30          # a control executed in the proxy's loop (listen, reset, close)
STARTUP_TIMEOUT_S = 120         # a child server announces its bound port within this bound
ACTIONS = frozenset({"cut_after", "delay", "freeze", "refuse", "reset", "cut_response", "cut_in_response", "switch",
                     "witness"})
KINDS = frozenset({"connect", "initialize", "notification", "list", "probe", "preflight", "status", "call", "read",
                   "other"})
BOUND_PREFIX = "FAULTS440_BOUND "


class ProxyError(Exception):
    """A framing the proxy refuses to interpret (fail-closed)."""


# ------------------------------------------------------------------------------------------------- the port guard
class ForbiddenPort(AssertionError):
    """A port (or a URL) refused by the bench's guard, before the network call it would have led to."""


def guard_port(port, role: str) -> int:
    """THE guard (module docstring): ``port`` unchanged if it is an int in 1..65535 outside ``FORBIDDEN_PORTS``;
    ``ForbiddenPort`` otherwise. ``role`` names the listener or the target in the message."""
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port <= 65535:
        raise ForbiddenPort(f"{role}: not a TCP port: {port!r}")
    if port in FORBIDDEN_PORTS:
        raise ForbiddenPort(f"{role}: port {port} is a production port, refused by the bench")
    return port


def guard_url(url, role: str) -> str:
    """A URL of the bench: ``http://127.0.0.1:<port>/...`` with an explicit port that passes ``guard_port``."""
    parts = urllib.parse.urlsplit(url if isinstance(url, str) else "")
    try:
        port = parts.port
    except ValueError:
        port = None
    if parts.scheme != "http" or parts.hostname != LOOPBACK or port is None:
        raise ForbiddenPort(f"{role}: not an http://{LOOPBACK}:<port> URL: {url!r}")
    guard_port(port, role)
    return url


def guard_env(env: dict, role: str) -> dict:
    """The environment of a child or of the in-process relay: its ``MEMORY_V4_URL`` (required) and, if set, its
    ``MEMORY_V4_PORT`` pass the guard. Returns ``env`` unchanged."""
    guard_url(env.get("MEMORY_V4_URL"), f"{role} MEMORY_V4_URL")
    if "MEMORY_V4_PORT" in env:
        value = str(env["MEMORY_V4_PORT"])
        guard_port(int(value) if value.isdigit() else value, f"{role} MEMORY_V4_PORT")
    return env


def _drawn_port(sock: socket.socket) -> int:
    """The port the OS drew for ``sock`` (bound on port 0); the seam of the guard's own test (a draw of 8765 or 8766
    is simulated there, never provoked)."""
    return sock.getsockname()[1]


def ephemeral_socket(role: str, *, exclude: frozenset = frozenset()) -> socket.socket:
    """A TCP socket bound on ``127.0.0.1`` port 0 (ephemeral), NOT listening yet, whose port passed ``guard_port``
    (and is not in ``exclude``): the listeners of the bench. A refused port drawn by the OS is never listened on: its
    socket stays bound (so the OS cannot draw it again) while another port is drawn, and is closed at the end. Hence
    at most ``len(FORBIDDEN_PORTS | exclude) + 1`` draws, then ``ForbiddenPort``: no loop without a bound."""
    refused = FORBIDDEN_PORTS | frozenset(exclude)
    held: list = []
    last = None
    try:
        for _ in range(len(refused) + 1):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            held.append(sock)
            sock.bind((LOOPBACK, 0))
            port = _drawn_port(sock)
            try:
                if port in exclude:
                    raise ForbiddenPort(f"{role}: port {port} is excluded")
                guard_port(port, role)
            except ForbiddenPort as exc:
                last = exc
                continue
            held.remove(sock)
            return sock
        raise ForbiddenPort(f"no allowed ephemeral port in {len(held)} draws; last refusal: {last}")
    finally:
        for sock in held:
            sock.close()


def ephemeral_port(role: str, *, exclude: frozenset = frozenset()) -> int:
    """The port of an :func:`ephemeral_socket`, released at once: for a child that binds it itself (a race lost
    meanwhile is the caller's retry, as in :func:`start_server`)."""
    with ephemeral_socket(role, exclude=exclude) as sock:
        return sock.getsockname()[1]


def connect(port: int, *, timeout: float | None = None) -> socket.socket:
    """A client connection of the bench to ``127.0.0.1:port`` (a listener of the bench), after the guard."""
    return socket.create_connection((LOOPBACK, guard_port(port, "client target")), timeout=timeout)


# ------------------------------------------------------------------------------------------------- decoding
def classify(message) -> dict:
    """The decoded JSON-RPC request: ``kind``, ``rpc`` (method), ``id``, ``tool`` and ``request_id``."""
    info = {"kind": "other", "rpc": None, "id": None, "tool": None, "request_id": None}
    if not isinstance(message, dict):
        return info
    method = message.get("method")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    info.update(rpc=method, id=message.get("id"))
    if not isinstance(method, str):
        return info
    if "id" not in message:
        info["kind"] = "notification"
    elif method == "initialize":
        info["kind"] = "initialize"
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        info["tool"] = name
        if name == "memory_request_status":
            if arguments == {}:
                info["kind"] = "probe"
            elif "request_id" in arguments:
                info.update(kind="status", request_id=arguments.get("request_id"))
            elif "arguments" in arguments:
                inner = arguments.get("arguments") if isinstance(arguments.get("arguments"), dict) else {}
                info.update(kind="preflight", request_id=inner.get("request_id"))
        else:
            info.update(kind="call", request_id=arguments.get("request_id"))
    elif method == "resources/read":
        info["kind"] = "read"
    elif method.endswith("/list"):
        info["kind"] = "list"
    return info


def _headers(block: bytes) -> tuple[str, dict]:
    lines = block.decode("latin-1").split("\r\n")
    fields: dict = {}
    for line in lines[1:]:
        if not line:
            continue
        name, separator, value = line.partition(":")
        if not separator:
            raise ProxyError("malformed header line")
        fields.setdefault(name.strip().lower(), []).append(value.strip())
    return lines[0], fields


def _json_messages(payload: bytes, content_type: str) -> list:
    """The JSON-RPC messages of a body: a JSON document, or the ``data:`` lines of server-sent events."""
    text = payload.decode("utf-8", errors="replace")
    try:
        if content_type.startswith("application/json"):
            return [json.loads(text)] if text.strip() else []
        if content_type.startswith("text/event-stream"):
            return [json.loads(line[5:].strip()) for line in text.splitlines()
                    if line.startswith("data:") and line[5:].strip()]
    except ValueError:
        return []
    return []


@dataclass
class _Message:
    raw: bytes                  # exactly the bytes read, forwarded unchanged
    head: bytes                 # start line and headers, with the empty line
    start: str
    fields: dict
    payload: bytes              # the body, de-chunked
    close: bool = False         # the connection ends after this message (no framing, or Connection: close)

    def header(self, name: str) -> str:
        return ",".join(self.fields.get(name, []))


async def _read_head(reader: asyncio.StreamReader) -> bytes | None:
    try:
        return await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError as exc:
        if exc.partial:
            raise ProxyError("connection closed inside a message head") from None
        return None
    except asyncio.LimitOverrunError:
        raise ProxyError("oversized message head") from None


async def _read_request(reader: asyncio.StreamReader) -> _Message | None:
    head = await _read_head(reader)
    if head is None:
        return None
    start, fields = _headers(head[:-4])
    if "transfer-encoding" in fields:
        raise ProxyError("request framing other than Content-Length")
    lengths = fields.get("content-length", [])
    method = start.split(" ", 1)[0]
    if len(lengths) > 1 or (method == "POST" and not lengths):
        raise ProxyError("POST without a single Content-Length")
    size = int(lengths[0]) if lengths else 0
    if not 0 <= size <= MAX_BODY:
        raise ProxyError("request body out of bounds")
    try:
        body = await reader.readexactly(size)
    except asyncio.IncompleteReadError:
        raise ProxyError("connection closed inside a request body") from None
    return _Message(head + body, head, start, fields, body)


async def _read_response(reader: asyncio.StreamReader, method: str) -> _Message | None:
    head = await _read_head(reader)
    if head is None:
        return None
    start, fields = _headers(head[:-4])
    parts = start.split(" ")
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    raw, payload, close = bytearray(head), bytearray(), False
    try:
        if method == "HEAD" or status in (204, 304) or 100 <= status < 200:
            pass
        elif "chunked" in ",".join(fields.get("transfer-encoding", [])).lower():
            while True:
                line = await reader.readuntil(b"\r\n")
                raw += line
                size = int(line.split(b";", 1)[0].strip(), 16)
                if size == 0:
                    while True:
                        trailer = await reader.readuntil(b"\r\n")
                        raw += trailer
                        if trailer == b"\r\n":
                            break
                    break
                chunk = await reader.readexactly(size + 2)
                raw += chunk
                payload += chunk[:-2]
        elif fields.get("content-length"):
            size = int(fields["content-length"][0])
            body = await reader.readexactly(size)
            raw += body
            payload += body
        else:
            body = await reader.read()  # up to the end of the connection
            raw += body
            payload += body
            close = True
    except (asyncio.IncompleteReadError, ValueError):
        raise ProxyError("response cut or malformed upstream") from None
    if "close" in ",".join(fields.get("connection", [])).lower():
        close = True
    return _Message(bytes(raw), head, start, fields, bytes(payload), close)


def _status(message: _Message) -> int:
    parts = message.start.split(" ")
    return int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0


# ------------------------------------------------------------------------------------------------- rules
@dataclass
class Rule:
    """A fault matched on the decoded request. ``None`` criteria match anything; ``upstream`` is the label the
    connection is bound to. See the module docstring for the actions."""
    name: str
    action: str
    kind: str | None = None
    tool: str | None = None
    request_id: str | None = None
    upstream: str | None = None
    times: int = 1
    nbytes: int | None = None        # cut_after: bytes forwarded
    fraction: float | None = None    # cut_after: the head, then this fraction of the body
    target: str | None = None        # switch
    scope: str = "response"          # freeze: "response" or "tunnel"
    limit: int | None = None         # refuse: further connections refused (None: until clear)
    late: bool = False               # delay: deliver even after the client gave up
    fired: int = 0
    seen: list = field(default_factory=list)

    def __post_init__(self) -> None:
        assert self.action in ACTIONS, self.action
        assert self.kind is None or self.kind in KINDS, self.kind
        assert self.times >= 1
        assert self.action != "cut_after" or ((self.nbytes is None) != (self.fraction is None)
                                              and (self.nbytes or 0) >= 0 and 0 <= (self.fraction or 0) < 1)
        assert self.action != "switch" or self.target is not None
        assert self.scope in ("response", "tunnel")
        assert self.kind != "connect" or self.action in ("refuse", "reset")

    def matches(self, info: dict) -> bool:
        return (self.fired < self.times
                and all(expected is None or info.get(key) == expected
                        for key, expected in (("kind", self.kind), ("tool", self.tool),
                                              ("request_id", self.request_id), ("upstream", self.upstream))))


class _Connection:
    def __init__(self, number: int, client: asyncio.StreamWriter, label: str | None) -> None:
        self.number, self.client, self.label = number, client, label
        self.upstream: asyncio.StreamWriter | None = None
        self.upstream_reader: asyncio.StreamReader | None = None
        self.done = asyncio.Event()

    def close(self) -> None:
        for writer in (self.client, self.upstream):
            if writer is not None and not writer.is_closing():
                writer.close()


def _abort(writer: asyncio.StreamWriter) -> None:
    """Close with a TCP reset (SO_LINGER 0), as a refused or reset connection."""
    sock = writer.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except OSError:
            pass
    writer.transport.abort()


# ------------------------------------------------------------------------------------------------- the proxy
class FaultProxy:
    """See the module docstring. ``upstreams``: label -> port of a server on the loopback; ``target``: the label the
    next connection reaches (None: the proxy accepts and closes at once, ``ssh`` with its remote end down)."""

    def __init__(self, upstreams: dict | None = None, target: str | None = None) -> None:
        self.upstreams = {label: guard_port(port, f"upstream {label}") for label, port in dict(upstreams or {}).items()}
        self._target = target
        self._rules: list[Rule] = []
        self._events: list[dict] = []
        self._errors: list[str] = []
        self._counters = {"refused": 0, "held": 0}
        self._refusing: int | None = 0      # connections still to refuse (None: all)
        self._frozen = False                # tunnel freeze
        self._cond = threading.Condition()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="fault-proxy-440", daemon=True)
        self._server: asyncio.base_events.Server | None = None
        self._connections: set = set()
        self._numbers = 0
        self._releases: dict = {}           # rule name -> asyncio.Event
        self._clear_event: asyncio.Event | None = None
        self.port: int | None = None

    # --------------------------------------------------------------------------- lifecycle (test thread)
    def start(self) -> "FaultProxy":
        self._thread.start()
        try:
            self._call(self._listen())
        except BaseException:               # e.g. ForbiddenPort: no thread left behind (``with`` never exits)
            self.close()
            raise
        return self

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK}:{self.port}/mcp/"

    def close(self) -> None:
        if self._thread.is_alive():
            self._call(self._shutdown())
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(CONTROL_TIMEOUT_S)
        if not self._loop.is_running():
            self._loop.close()

    def __enter__(self) -> "FaultProxy":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    def _call(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(CONTROL_TIMEOUT_S)

    # --------------------------------------------------------------------------- controls (test thread)
    def add(self, rule: Rule) -> Rule:
        with self._cond:
            assert all(existing.name != rule.name for existing in self._rules), rule.name
            self._rules.append(rule)
        return rule

    def add_upstream(self, label: str, port: int) -> None:
        port = guard_port(port, f"upstream {label}")
        with self._cond:
            self.upstreams[label] = port

    def retarget(self, label: str | None) -> None:
        with self._cond:
            assert label is None or label in self.upstreams, label
            self._target = label

    def release(self, name: str) -> None:
        """Release what the rule ``name`` holds (``delay``: the request goes on; ``freeze``: the response is
        delivered)."""
        self._call(self._release(name))

    def reset(self) -> None:
        """FIN on every connection (both sides); returns once they are all closed."""
        self._call(self._close_all())

    def clear(self, target: str | None) -> None:
        """Back to a plain tunnel towards ``target``: rules, modes, held messages, counters, connections and the
        witness log are cleared (between two tests of a module-scoped proxy)."""
        self._call(self._clear(target))

    # --------------------------------------------------------------------------- witnesses (test thread)
    @property
    def events(self) -> list:
        with self._cond:
            return [dict(event) for event in self._events]

    @property
    def errors(self) -> list:
        with self._cond:
            return list(self._errors)

    def counter(self, name: str) -> int:
        with self._cond:
            return self._counters[name]

    def fired(self, name: str) -> int:
        with self._cond:
            return next(rule.fired for rule in self._rules if rule.name == name)

    def rule(self, name: str) -> Rule:
        with self._cond:
            return next(rule for rule in self._rules if rule.name == name)

    def forwarded(self, **criteria) -> int:
        """Complete requests forwarded upstream whose decoded fields (and ``upstream`` label) match."""
        return len(self.select("forward", **criteria))

    def select(self, event: str, **criteria) -> list:
        with self._cond:
            return [dict(item) for item in self._events if item["event"] == event
                    and all(item.get(key) == value for key, value in criteria.items())]

    def wait(self, predicate, timeout: float) -> list:
        """Block until ``predicate(events)`` holds (condition variable, no polling); fails with the log otherwise."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while not predicate(self._events):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"proxy condition not met within {timeout} s: {self._events[-12:]}")
                self._cond.wait(remaining)
            return [dict(event) for event in self._events]

    # --------------------------------------------------------------------------- the loop
    def _record(self, event: str, conn: _Connection | None = None, **data) -> None:
        with self._cond:
            item = {"seq": len(self._events), "event": event, "conn": None if conn is None else conn.number,
                    "upstream": None if conn is None else conn.label, **data}
            self._events.append(item)
            self._cond.notify_all()

    def _error(self, text: str, conn: _Connection | None = None) -> None:
        with self._cond:
            self._errors.append(text)
        self._record("proxy_error", conn, error=text)

    async def _listen(self) -> None:
        self._clear_event = asyncio.Event()
        sock = ephemeral_socket("proxy listener")
        try:
            self._server = await asyncio.start_server(self._serve, sock=sock, limit=MAX_HEAD)
        except BaseException:
            sock.close()
            raise
        self.port = sock.getsockname()[1]

    async def _shutdown(self) -> None:
        if self._server is not None:
            self._server.close()
        if self._clear_event is not None:
            self._clear_event.set()
        await self._close_all()
        tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _release(self, name: str) -> None:
        self._releases.setdefault(name, asyncio.Event()).set()

    async def _close_all(self) -> None:
        connections = list(self._connections)
        for conn in connections:
            conn.close()
        for conn in connections:
            await asyncio.wait_for(conn.done.wait(), CONTROL_TIMEOUT_S)

    async def _clear(self, target: str | None) -> None:
        assert self._clear_event is not None
        self._clear_event.set()             # held messages are dropped
        await self._close_all()
        self._clear_event = asyncio.Event()
        with self._cond:
            assert target is None or target in self.upstreams, target
            self._target = target
            self._rules, self._events, self._errors = [], [], []
            self._counters = {"refused": 0, "held": 0}
            self._refusing, self._frozen = 0, False
        self._releases = {}

    def _match(self, info: dict) -> Rule | None:
        """The first rule matching ``info``; a ``connect`` rule only at accept, any other rule only on a request."""
        with self._cond:
            for rule in self._rules:
                if (rule.kind == "connect") == (info["kind"] == "connect") and rule.matches(info):
                    rule.fired += 1
                    return rule
        return None

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with self._cond:
            self._numbers += 1
            number, label = self._numbers, self._target
        conn = _Connection(number, writer, label)
        self._connections.add(conn)
        try:
            await self._connection(conn, reader, writer)
        except ProxyError as exc:
            self._error(str(exc), conn)
        except (ConnectionError, OSError, asyncio.IncompleteReadError):
            pass                            # a side went away: the other one is closed below
        except Exception as exc:  # noqa: BLE001 - anything unexpected fails the test (fail-closed)
            self._error(f"{type(exc).__name__}: {exc}", conn)
        finally:
            conn.close()
            self._record("close", conn)
            self._connections.discard(conn)
            conn.done.set()

    async def _connection(self, conn: _Connection, reader, writer) -> None:
        with self._cond:
            refusing = self._refusing is None or self._refusing > 0
            if refusing and self._refusing is not None:
                self._refusing -= 1
            if refusing:
                self._counters["refused"] += 1
        if refusing:
            self._record("refused", conn)
            _abort(writer)
            return
        rule = self._match({"kind": "connect", "upstream": conn.label})
        if rule is not None:
            self._record("rule", conn, rule=rule.name, action=rule.action, kind="connect")
            if rule.action == "refuse":
                with self._cond:
                    self._refusing = rule.limit
            _abort(writer)
            return
        if conn.label is None:
            self._record("upstream_down", conn)
            return
        if not await self._open_upstream(conn):
            return
        self._record("open", conn)
        while True:
            request = await self._next_request(conn, reader)
            if request is None:
                return
            if not await self._exchange(conn, request, reader):
                return

    async def _open_upstream(self, conn: _Connection) -> bool:
        """(Re)open the upstream connection of ``conn``, to the server it is bound to."""
        previous = conn.upstream
        try:
            conn.upstream_reader, conn.upstream = await self._connect_upstream(conn.label)
        except OSError:
            self._record("upstream_refused", conn)
            return False
        finally:
            if previous is not None:
                previous.close()
        return True

    async def _connect_upstream(self, label: str):
        """THE upstream connection of the proxy (a connection and a late delivery alike): the guard on the target's
        port at each connection (``upstreams`` is a public dict, it may be changed after registration), then the
        connection. A refusal (``ForbiddenPort``) is a proxy error: the test fails, nothing is sent."""
        with self._cond:
            port = self.upstreams[label]
        return await asyncio.open_connection(LOOPBACK, guard_port(port, f"upstream {label}"), limit=MAX_HEAD)

    async def _next_request(self, conn, reader) -> _Message | None:
        """The next request of the client; an upstream FIN while idle is passed to the client (ssh fidelity: the
        server's keep-alive timeout must close the client's pooled connection, not leave it half dead)."""
        request_task = asyncio.ensure_future(_read_request(reader))
        upstream_task = asyncio.ensure_future(conn.upstream_reader.read(1))
        done, _ = await asyncio.wait({request_task, upstream_task}, return_when=asyncio.FIRST_COMPLETED)
        if request_task in done:
            upstream_task.cancel()
            await asyncio.gather(upstream_task, return_exceptions=True)
            return request_task.result()
        request_task.cancel()
        await asyncio.gather(request_task, return_exceptions=True)
        if upstream_task.result():
            raise ProxyError("unsolicited upstream bytes on an idle connection")
        self._record("upstream_fin", conn)
        return None

    async def _until_released_or_gone(self, name: str, reader) -> bool:
        """Hold until ``release(name)`` (True) or until the client closes or the proxy is cleared (False)."""
        assert self._clear_event is not None
        release = asyncio.ensure_future(self._releases.setdefault(name, asyncio.Event()).wait())
        cleared = asyncio.ensure_future(self._clear_event.wait())
        gone = asyncio.ensure_future(reader.read(1))
        done, pending = await asyncio.wait({release, cleared, gone}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if gone in done and gone.result():
            raise ProxyError("client bytes while a message is held")
        return release in done and cleared not in done and gone not in done

    async def _exchange(self, conn, request: _Message, reader) -> bool:
        """One request and its response; False when the connection must end."""
        info = classify(next(iter(_json_messages(request.payload, request.header("content-type"))), None))
        # ``path`` and ``authorized`` (4.5.0, Lot 2): whether the token was there, never its value.
        info.update(upstream=conn.label, host=request.header("host"), method=request.start.split(" ", 1)[0],
                    path=request.start.split(" ")[1], authorized="authorization" in request.fields)
        self._record("request", conn, **info)
        if self._frozen:
            return await self._hold_forever(conn, reader, info)
        rule = self._match(info)
        action = "pass" if rule is None else rule.action
        if rule is not None:
            self._record("rule", conn, rule=rule.name, action=action, kind=info["kind"], tool=info["tool"],
                         request_id=info["request_id"])
        if action == "refuse":
            with self._cond:
                self._refusing = rule.limit
            _abort(conn.client)
            return False
        if action == "reset":
            _abort(conn.client)
            return False
        if action == "cut_after":
            count = (rule.nbytes if rule.fraction is None
                     else len(request.head) + int(len(request.payload) * rule.fraction))
            conn.upstream.write(request.raw[:count])
            await conn.upstream.drain()
            self._record("cut", conn, bytes=min(count, len(request.raw)), of=len(request.raw), head=len(request.head),
                         **info)
            return False
        if action == "freeze" and rule.scope == "tunnel":
            with self._cond:
                self._frozen = True
            return await self._hold_forever(conn, reader, info)
        if action == "delay":
            self._record("held", conn, rule=rule.name, what="request", **info)
            released = await self._until_released_or_gone(rule.name, reader)
            if not released:
                if rule.late and not self._clear_event.is_set():
                    self._loop.create_task(self._deliver_late(rule.name, conn.label, request, info))
                return False
            if not await self._open_upstream(conn):   # the held time may have outlived the server's keep-alive
                return False
        conn.upstream.write(request.raw)
        await conn.upstream.drain()
        self._record("forward", conn, **info)
        response = await _read_response(conn.upstream_reader, info["method"])
        if response is None:
            self._record("upstream_fin", conn)
            return False
        messages = _json_messages(response.payload, response.header("content-type"))
        self._record("response", conn, status=_status(response), messages=messages, closing=response.close, **info)
        if action == "cut_response":
            return False
        if action == "cut_in_response":
            conn.client.write(response.head)
            await conn.client.drain()
            return False
        if action == "freeze":
            self._record("held", conn, rule=rule.name, what="response", **info)
            if not await self._until_released_or_gone(rule.name, reader):
                self._record("dropped", conn, rule=rule.name, **info)
                return False
        if action == "witness":
            with self._cond:
                rule.seen.append({"status": _status(response), "messages": messages})
        victims = None
        if action == "switch":  # the target changes BEFORE the client can see the answer and connect again
            with self._cond:
                assert rule.target in self.upstreams, rule.target
                self._target = rule.target
            victims = list(self._connections)
        conn.client.write(response.raw)
        await conn.client.drain()
        self._record("delivered", conn, status=_status(response), **info)
        if victims is not None:
            self._loop.create_task(self._switch_close(rule.target, victims))
            return False
        return not response.close

    async def _switch_close(self, target: str, victims: list) -> None:
        """FIN on the connections that existed at the switch (a later one already reaches the new target)."""
        for conn in victims:
            conn.close()
        for conn in victims:
            await asyncio.wait_for(conn.done.wait(), CONTROL_TIMEOUT_S)
        self._record("switch", None, target=target)

    async def _hold_forever(self, conn, reader, info) -> bool:
        with self._cond:
            self._counters["held"] += 1
        self._record("held", conn, what="tunnel", **info)
        await self._until_released_or_gone("\0tunnel", reader)
        return False

    async def _deliver_late(self, name: str, label: str, request: _Message, info: dict) -> None:
        """``delay`` with ``late``: the request reaches the server after its client gave up (fresh connection)."""
        assert self._clear_event is not None
        release = asyncio.ensure_future(self._releases.setdefault(name, asyncio.Event()).wait())
        cleared = asyncio.ensure_future(self._clear_event.wait())
        done, pending = await asyncio.wait({release, cleared}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if release not in done:
            return
        try:
            upstream_reader, upstream = await self._connect_upstream(label)
        except ForbiddenPort as exc:
            self._error(f"ForbiddenPort: {exc}")
            return
        except OSError:
            self._record("upstream_refused", None, late=True, **info)
            return
        try:
            upstream.write(request.raw)
            await upstream.drain()
            self._record("forward", None, late=True, **{**info, "upstream": label})
            response = await _read_response(upstream_reader, info["method"])
            if response is not None:
                self._record("response", None, late=True, status=_status(response),
                             messages=_json_messages(response.payload, response.header("content-type")),
                             **{**info, "upstream": label})
        except ProxyError as exc:
            self._error(str(exc))
        finally:
            upstream.close()


# ------------------------------------------------------------------------------------------- child servers
# The REAL ``server.run()`` of this tree: ``--port <authority>`` (the Host the server accepts: the proxy's port, as
# the local end of the tunnel would carry it), while ``server._serve_http`` binds another ephemeral port, announced on
# standard error once bound. Only the bound port is substituted; the Host check is untouched (D13). ``no-identity``
# replaces the handler of ``memory_request_status`` by an answer without ``contract`` nor ``store_instance_id`` (a
# server older than ``l3-v2``). The port guard is THIS module's (its directory, ``argv[3]``, is appended LAST to
# ``sys.path``: it shadows nothing): the authority passes ``guard_port``, the bound port is an ``ephemeral_port``
# other than the authority.
AUTHORITY_LAUNCHER = r"""
import sys, threading, time
sys.path.append(sys.argv[3])
import tcp_fault_proxy_440 as tfp
from memory_os_v4 import server
authority, mode = tfp.guard_port(int(sys.argv[1]), "authority"), sys.argv[2]
assert callable(server._serve_http) and mode in ("normal", "no-identity")
if mode == "no-identity":
    server.TOOL_HANDLERS["memory_request_status"] = (
        lambda engine, args: {"ok": True, "status": "unknown", "replay_permitted": False})
original = server._serve_http
def serve(app, host, port, on_bound):
    assert port == authority
    bound = tfp.ephemeral_port("child listener", exclude=frozenset({authority}))
    def announce():
        on_bound()
        # 4.5.0 (Lot 2): the port is open before the store: announced once the engine is ready, as before.
        def once_ready(startup=server._startup):
            while startup.state in ("starting", "store_ready", "retrieval_loading"):
                time.sleep(0.005)
            print("FAULTS440_BOUND %d" % bound, file=sys.stderr, flush=True)
        threading.Thread(target=once_ready, daemon=True).start()
    original(app, host, bound, announce)
server._serve_http = serve
sys.argv = [sys.argv[0], "--transport", "http", "--host", "127.0.0.1", "--port", str(authority), "--warm"]
server.run()
"""


class ChildServer:
    """A child server started by :data:`AUTHORITY_LAUNCHER`; ``port`` is the bound port (not the authority)."""

    def __init__(self, process: subprocess.Popen, store: Path) -> None:
        self.process, self.store = process, store
        self.lines: list[str] = []
        self.bound = threading.Event()
        self.port: int | None = None
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        for raw in iter(self.process.stderr.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip("\n")
            self.lines.append(line)
            if line.startswith(BOUND_PREFIX) and self.port is None:
                self.port = int(line[len(BOUND_PREFIX):])
                self.bound.set()
        self.bound.set()                    # ended without announcing: the waiter sees port None

    def tail(self) -> str:
        return "\n".join(self.lines[-40:])

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=60)
        self._reader.join(timeout=30)


def start_server(root: Path, name: str, authority: int, *, mode: str = "normal", store: Path | None = None,
                 attempts: int = 3) -> ChildServer:
    """A REAL server child (lexical, ``sqlite_s1``, ``--warm``) answering the Host ``127.0.0.1:<authority>``, its
    store in ``store`` (default ``root/<name>/store``), the token ``root/token`` shared by every server of ``root``,
    a throwaway HOME and ops directory. Waits for the bound port (event, bounded); a lost race for the ephemeral
    port (uvicorn's exit 3 before the announcement) is retried, any other failure is reported. The authority is
    guarded FIRST (before any file, environment or process), the child's URL and its announced port as well."""
    guard_port(authority, f"server {name} authority")
    store = Path(store) if store is not None else root / name / "store"
    env = guard_env(ui.child_env(root, port=authority, MEMORY_V4_DIR=store, MEMORY_V4_OPS_DIR=root / name / "ops",
                                 HOME=root / name / "home", USERPROFILE=root / name / "home",
                                 MEMORY_V4_RELAY_JOURNAL_DIR=root / name / "relay"), f"server {name}")
    (root / name / "home").mkdir(parents=True, exist_ok=True)
    for _ in range(attempts):
        process = subprocess.Popen([sys.executable, "-B", "-c", AUTHORITY_LAUNCHER, str(authority), mode, str(HERE)],
                                   env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE)
        child = ChildServer(process, store)
        if not child.bound.wait(STARTUP_TIMEOUT_S):
            child.stop()
            raise AssertionError(f"server {name} did not announce its port: {child.tail()}")
        if child.port is not None:
            try:
                guard_port(child.port, f"server {name} bound")
                assert child.port != authority, child.port
            except AssertionError:
                child.stop()
                raise
            return child
        child.stop()
        if process.returncode != 3:
            break
    raise AssertionError(f"server {name} did not start: {child.tail()}")


# ------------------------------------------------------------------------------------------------ witnesses
def store_counts(store: Path, *, project: str | None = None, request_id: str | None = None) -> dict:
    """What a store holds for a test (read-only, through the product's own diagnostic open): receipts of
    ``request_id``, items and item versions of ``project``, and the store identity."""
    from memory_os_v4.sqlite_store import open_readonly

    with open_readonly(Path(store) / "store.sqlite3") as db:
        metadata = db.execute("SELECT value_json FROM store_metadata WHERE key='metadata'").fetchone()
        counts = {"store_instance_id": None if metadata is None else json.loads(metadata[0]).get("store_instance_id")}
        if request_id is not None:
            counts["receipts"] = db.execute("SELECT count(*) FROM request_receipts WHERE request_id=?",
                                            (request_id,)).fetchone()[0]
        if project is not None:
            counts["items"] = db.execute("SELECT count(*) FROM items WHERE project=?", (project,)).fetchone()[0]
            counts["versions"] = db.execute(
                "SELECT count(*) FROM item_versions v JOIN items i ON v.item_id = i.id WHERE i.project=?",
                (project,)).fetchone()[0]
    return counts


def journal_states(directory: Path, request_id: str) -> list:
    """The states of ``request_id`` in the relay journal files of ``directory``, in file order (raw lines)."""
    states = []
    for path in sorted(Path(directory).glob("*.jsonl")) if Path(directory).exists() else ():
        for line in path.read_bytes().splitlines():
            row = json.loads(line)
            if row.get("request_id") == request_id:
                states.append(row["state"])
    return states


class RelayProcess:
    """A packaged relay (``python -m memory_os_v4.ops.relay``) driven over its pipes, interactively: ``request``
    writes one JSON-RPC message and waits (bounded) for the answer with its id. Both pipes are drained by threads."""

    COMMAND = (sys.executable, "-B", "-m", "memory_os_v4.ops.relay")

    def __init__(self, env: dict) -> None:
        guard_env(env, "relay")
        self.process = subprocess.Popen(list(self.COMMAND), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE)
        self._lines: queue.Queue = queue.Queue()
        self._errors: list[bytes] = []
        self._readers = [
            threading.Thread(target=lambda: [self._lines.put(line) for line in iter(self.process.stdout.readline,
                                                                                    b"")], daemon=True),
            threading.Thread(target=lambda: self._errors.extend(iter(lambda: self.process.stderr.read(4096), b"")),
                             daemon=True)]
        for reader in self._readers:
            reader.start()
        self._next = 1

    @property
    def stderr(self) -> str:
        return b"".join(self._errors).decode("utf-8", errors="replace")

    def send(self, message: dict) -> None:
        self.process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        self.process.stdin.flush()

    def request(self, message: dict, *, timeout: float = 120) -> dict:
        message = {**message, "id": self._next}
        self._next += 1
        self.send(message)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            assert remaining > 0, f"no answer to {message.get('method')}: {self.stderr[-2000:]}"
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                continue
            answer = json.loads(line)
            if answer.get("id") == message["id"]:
                return answer

    def initialize(self, name: str = "faults440-client") -> dict:
        answer = self.request(ui.initialize(False, name=name))
        self.send(ui.INITIALIZED)
        return answer

    def finish(self, *, timeout: float = 60) -> int:
        """Close standard input and wait for the exit; kill on a timeout."""
        try:
            if not self.process.stdin.closed:
                self.process.stdin.close()
            return self.process.wait(timeout=timeout)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            for reader in self._readers:
                reader.join(timeout=30)
