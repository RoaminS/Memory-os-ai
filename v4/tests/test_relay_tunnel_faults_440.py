"""4.4.0, Lot 5 (SSH bridge V1 hardened; contract Chantier 4 l. 202-219, D13, D14; arbitrages P1-P5, P9, P10, P11):
the hardened relay qualified END TO END through a deterministic TCP fault proxy, on the loopback only.

THE network module of the Lot 5 (P9): real servers of this tree in child processes (two throwaway stores A and B, a
server older than ``l3-v2``, a server restarted on the same store), the REAL relay (``relay.start_upstream``: ``owner``,
``Relay``, ``DurableRelay``, ``_open`` over HTTP) in this process and the PACKAGED relay (``python -m
memory_os_v4.ops.relay``) on its pipes, and between them ``tcp_fault_proxy_440.FaultProxy``, which plays the local end
of ``ssh -L``. D13 is emulated on one host by ``tcp_fault_proxy_440.AUTHORITY_LAUNCHER``: every server answers the Host
``127.0.0.1:<proxy port>`` (its ``--port``) while it is bound to another ephemeral port, so that two stores sit "behind
the same port" and the Host check of the server stays untouched; a second proxy on another port violates D13 (421).

Scenarios (absorbing the relay and identity cases of the specs ``pannes_tcp`` F0-F10, E1-E4 and ``relais`` R1-R5 as
the arbitrages decided them):

- nominal: a mutation and a read cross the tunnel, written once (receipt, item, journal ``prepared, sending,
  completed``);
- a cut during a READ (reset before it is sent, answer lost after the effect, stream cut inside the server-sent
  events): replayed ONCE, the read succeeds, nothing journaled;
- a cut during a MUTATION: "outcome uncertain", NEVER replayed: not executed (reset, body cut while sending: status
  ``not_found``, the same request_id refused ``unresolved_request`` without being sent) or executed (answer lost,
  stream cut: status ``completed``, the same request_id answered from the receipt, one receipt);
- frozen answers: ``call_timeout`` within ``MEMORY_V4_RELAY_CALL_TIMEOUT_S`` (a mutation uncertain, a read replayed
  once), a control read ``control_timeout`` that frees the owner; a request delivered AFTER the relay gave up: status
  ``not_found`` first, then ``completed`` (``not_found`` is not non-execution);
- another store behind the same port (after a read, after a mutation): ``identity_changed``, locked, NOTHING but the
  probe (or the read-only preflight) reaches the other store; a server restarted on the same store: accepted;
- an upstream without ``l3-v2``: ``identity_unverified``, fail-closed at start after the bounded sequence;
- two different ports at both ends (421): ``host_rejected`` after ONE attempt (definitive), with the D13 hint;
- refused connections (``ssh`` dead): ``upstream_unavailable`` after the bounded sequence, nothing sent; a frozen
  tunnel at connection (remote stopped, the listener still accepts): ``connect_timeout`` after the bounded sequence;
- a refused preflight: nothing sent, retryable; the same request_id then succeeds after a progressive, bounded
  backoff; a lost probe: nothing sent, never replayed implicitly; a resource read cut: replayed once, never journaled;
- the packaged relay: the same through its pipes, its deadline read from the environment (the six variables, P3), a
  swapped store refused, and its fail-closed start (exit 1) for 421 and for an upstream without ``l3-v2``;
- the bridge on the same bench (P9: one bench; the interface the review found missing): ``ssh_bridge.verify`` through
  the proxy reads and pins A's store, then refuses B behind the same port (``store_identity_mismatch``), and a second
  proxy on another port (D13 violated) is ``host_rejected`` before the token is sent;
- cr2 (pre-review r2, owner-annulation-1), against a scripted upstream (``PingUpstream``, on a port of the guard): a
  server ``ping`` slipped into an answer, the POST of the client's answer held, holds the transport; the next request
  (a read after its probe, a journaled mutation, the request served after the probe of its connection, the mutation
  of ``memory-os-admin ui``) is answered within the documented bound of its request (the hand-over, then the answer:
  2 x ``CALL_TIMEOUT_S``; a read replayed once), a mutation never replayed ("not sent" when its preflight was not
  handed over, "uncertain" otherwise);
- cr2-complement (adversarial review of cr2-fix), on the same scripted upstream: ONE tool call chains several upstream
  requests, each answered below its bound (a read: its probe, the call, the catalog read by which the SDK validates
  its result; a refused compare-and-set mutation: six requests), so it lasts more than 2 x ``CALL_TIMEOUT_S`` and
  stays within the documented bound of its kind (5, 12 x ``CALL_TIMEOUT_S``); a mutation whose preflight was handed
  over and then failed (its answer held or coded, its catalog read held) was NOT sent, one whose mutation was handed
  over and then failed is uncertain. These witnesses delay the upstream's answers by a fraction of the bound (a wait
  bounded by the client going away): the elapsed time is what they measure;
- cr3 (counter-verification of cr2-complement, C2), on the same scripted upstream: a refused compare-and-set mutation
  whose answer carries a ``ping`` (the POST of the client's answer held): the read of its receipt is not handed over
  and ``DurableRelay`` absorbs that 408; the owner leaves the connection all the same (``_Connection.stuck``), so the
  next read is served after a reconnection, the mutation never replayed (C4: see the determinism below).

Every fault test requires ``fired(rule) == 1`` (a rule that stopped matching fails instead of passing on nothing) and
``proxy.errors == []`` (an unexpected framing fails). Witnesses of "never twice": the requests the proxy forwarded,
the store read through ``sqlite_store.open_readonly`` (receipts of the request_id, items of the test's project), the
relay journal lines in order, and ``memory_request_status`` through the relay.

Determinism: the faults are triggered by DECODED messages, never by time; the only waits are bounded conditions
(``anyio.fail_after``, the proxy's condition variable, a child's bound-port event, ``process.wait``); no sleep. The
relay's timing comes from the six variables (``RelayTiming.from_env``: the same validation as the product): long
deadlines (60 s) where time must not matter, short ones (``CALL``/``CONTROL`` 5 s, ``CONNECT`` 0.5 s) in the scenarios
where the proxy holds a message for good. A short deadline bounds EVERY request of its scenario while it is set (the
module constants are read at each use: the held message, but also the probes, a reconnection and the other requests),
each of them in its own window (a real server on the loopback answers them in milliseconds), so a scenario that serves
again after the hold restores the long ones first; the OUTCOME of the held message does not depend on time, only the
duration does (tests-porte-2). The one request that would share the window of the held message, the probe before a
frozen control read (``Relay.control`` bounds the probe and the read as a whole), is answered in this process
(cr3, C4), and that short window is set only once the first connection is verified (cr3-complement: the real probe of
that connection runs under the long bound). The backoff pauses
of the in-process relay are recorded and instantaneous (``relay._backoff_wait``), the jitter fixed (``relay._jitter``).

POSIX only (P10, D14 read literally: the bridge and its network bench are macOS and Linux in 4.4.0): every test is a
``test_posix_*``, removed at the end of the module on Windows (never skipped, as in ``test_export_md_440``); the
extension of this bench to Windows is a Point B item. Isolation (P11, A20): every child and the in-process relay use
an EPHEMERAL ``MEMORY_V4_URL`` (``ui_client_440.child_env``), a throwaway HOME, ops directory, store, journal and token;
parameter ids never contain a port (the TZ gate compares node ids); no date is asserted. THE port guard of the bench
(``tcp_fault_proxy_440.guard_port``: 8765 and 8766) covers every listener (``ephemeral_socket``), every target
(``connect``, the proxy's upstreams) and every URL (``guard_env``); its own test proves both ports refused as a
listener and as a target (at registration, at each connection, at the reopening after a delay, at a late delivery)
BEFORE any network call, under an audit-hook tripwire that never lets such a call through; a second test runs
``AUTHORITY_LAUNCHER`` in real children, under their own tripwire, to prove the guard of a child server's authority and
drawn port; a third proves that ``start_server`` refuses and stops a child that announces a forbidden port.
"""
from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import anyio
import mcp.types as types
import pytest
from pydantic import AnyUrl

import tcp_fault_proxy_440 as tfp
import ui_client_440 as ui
from memory_os_v4 import mcp_app
from memory_os_v4.ops import relay
from memory_os_v4.ops.auth import read_token
from memory_os_v4.ops.durable_relay import PreflightRefusal
from memory_os_v4.ops.settings import RELAY_TIMING_ENV, OpsSettings, RelayTiming

WINDOWS = os.name == "nt"
BOUND_S = 60                    # every scenario, every proxy wait
LONG = "60"                     # deadlines that must never fire
SHORT = "5"                     # CALL / CONTROL deadline where the proxy holds a message for good
SHORT_CONNECT = "0.5"
ATTEMPTS = "3"
BASE, CAP = "0.05", "0.1"
DRAW = 0.5                      # the fixed jitter draw
LABEL = "faults440"             # the in-process relay's journal label (MEMORY_V4_CLIENT_ID of the packaged one)
FACT = "Synthetic tunnel fault witness {}."
VARIABLES = {attribute: name for name, attribute, *_ in RELAY_TIMING_ENV}
CONSTANTS = {"connect_timeout_s": "CONNECT_TIMEOUT_S", "control_timeout_s": "CONTROL_TIMEOUT_S",
             "call_timeout_s": "CALL_TIMEOUT_S", "reconnect_attempts": "RECONNECT_ATTEMPTS",
             "backoff_base_s": "BACKOFF_BASE_S", "backoff_max_s": "BACKOFF_MAX_S"}


# ------------------------------------------------------------------------------------------------- the bench
@dataclass
class Bench:
    root: Path
    proxy: tfp.FaultProxy
    servers: dict

    @property
    def token(self) -> Path:
        return self.root / "token"

    def store_id(self, label: str) -> str:
        return tfp.store_counts(self.servers[label].store)["store_instance_id"]


@pytest.fixture(scope="module")
def bench(tmp_path_factory):
    """The module's tunnel: one proxy on an ephemeral port P (never rebound) and two servers A and B whose Host
    authority is P, each on its own throwaway store, sharing one throwaway token."""
    root = tmp_path_factory.mktemp("faults440")
    proxy = tfp.FaultProxy().start()
    servers: dict = {}
    try:
        for label in ("A", "B"):
            servers[label] = tfp.start_server(root, label.lower(), proxy.port)
            proxy.add_upstream(label, servers[label].port)
        yield Bench(root, proxy, servers)
    finally:
        proxy.close()
        for server in servers.values():
            server.stop()


@pytest.fixture(scope="module")
def legacy(bench):
    """Server C: an upstream older than ``l3-v2`` (its store probe attests neither contract nor store), behind P."""
    server = tfp.start_server(bench.root, "c", bench.proxy.port, mode="no-identity")
    bench.proxy.add_upstream("C", server.port)
    bench.servers["C"] = server
    yield server
    server.stop()


@dataclass
class Case:
    bench: Bench
    proxy: tfp.FaultProxy
    settings: OpsSettings
    base: Path
    journal: Path
    project: str
    monkeypatch: pytest.MonkeyPatch
    waits: list = field(default_factory=list)
    timing: RelayTiming | None = None

    def rid(self, number: int) -> str:
        return f"{self.project}-{number}"

    def configure(self, **values) -> RelayTiming:
        """The relay's bounds from the six variables (validated by ``RelayTiming.from_env``), set on the module
        constants for this test only."""
        env = {VARIABLES["connect_timeout_s"]: LONG, VARIABLES["control_timeout_s"]: LONG,
               VARIABLES["call_timeout_s"]: LONG, VARIABLES["reconnect_attempts"]: ATTEMPTS,
               VARIABLES["backoff_base_s"]: BASE, VARIABLES["backoff_max_s"]: CAP}
        env.update({VARIABLES[key]: value for key, value in values.items()})
        self.timing = RelayTiming.from_env(env)
        for attribute, constant in CONSTANTS.items():
            self.monkeypatch.setattr(relay, constant, getattr(self.timing, attribute))
        return self.timing

    def expected_waits(self, pauses: int | None = None) -> list:
        attempts = self.timing.reconnect_attempts
        delays = relay.backoff_delays(attempts, self.timing.backoff_base_s, self.timing.backoff_max_s,
                                      [DRAW] * (attempts - 1))
        return list(delays if pauses is None else delays[:pauses])

    def counts(self, label: str, request_id: str | None = None) -> dict:
        return tfp.store_counts(self.bench.servers[label].store, project=self.project, request_id=request_id)

    def states(self, request_id: str) -> list:
        return tfp.journal_states(self.journal, request_id)


@pytest.fixture
def case(bench, monkeypatch, tmp_path, request):
    """A plain tunnel towards A, a throwaway relay environment (ephemeral URL: the proxy; token, ops, journal), long
    deadlines, instantaneous recorded backoff pauses and a fixed jitter; a project unique to the test."""
    bench.proxy.clear("A")
    journal = tmp_path / "journal"
    env = {"MEMORY_V4_URL": bench.proxy.url, "MEMORY_V4_TOKEN_FILE": str(bench.token),
           "MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), "MEMORY_V4_RELAY_JOURNAL_DIR": str(journal),
           "MEMORY_V4_CLIENT_ID": LABEL}
    tfp.guard_env(env, "in-process relay")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    settings = OpsSettings(url=bench.proxy.url, token_file=bench.token, store_dir=tmp_path / "store",
                           backup_dir=tmp_path / "backup", backup_key=tmp_path / "backup.key",
                           ops_dir=tmp_path / "ops", service_label=None)
    project = "faults440-" + hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:12]
    current = Case(bench, bench.proxy, settings, tmp_path, journal, project, monkeypatch)
    current.configure()
    monkeypatch.setattr(relay, "_jitter", lambda: DRAW)

    async def instant(delay, abandoned):
        current.waits.append(delay)
        await anyio.lowlevel.checkpoint()

    monkeypatch.setattr(relay, "_backoff_wait", instant)
    yield current
    assert bench.proxy.errors == []


# ------------------------------------------------------------------------------------------- relay helpers
def run(scenario, *args):
    """One scenario in a fresh event loop, bounded as a whole."""
    async def bounded():
        with anyio.fail_after(BOUND_S):
            return await scenario(*args)
    return anyio.run(bounded)


@dataclass
class Upstream:
    relay: relay.Relay | None
    durable: object
    state: relay.UpstreamState
    init: object


@contextlib.asynccontextmanager
async def connected(case: Case, *, url: str | None = None):
    """The product's wiring (``start_upstream``: one state, the owner, the first verified connection) through the
    tunnel; closed as ``serve`` closes it."""
    settings = case.settings if url is None else replace(case.settings, url=url)
    async with anyio.create_task_group() as group:
        relay_, durable, state, init = await relay.start_upstream(settings, group, client_label=LABEL)
        try:
            yield Upstream(relay_, durable, state, init)
        finally:
            if durable is not None:
                durable.close()
            if relay_ is not None:
                await relay_.aclose()
            group.cancel_scope.cancel()


def payload(result) -> dict:
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads("".join(c.text for c in result.content if isinstance(c, types.TextContent)))


def add_args(case: Case, request_id: str, tag: str) -> dict:
    return {"project": case.project, "request_id": request_id, "facts": [{"text": FACT.format(tag)}]}


def search_args(case: Case, tag: str) -> dict:
    return {"project": case.project, "query": FACT.format(tag)}


def found(result, tag: str) -> bool:
    return any(hit.get("text") == FACT.format(tag) for hit in payload(result).get("hits", []))


async def status(up: Upstream, request_id: str) -> dict:
    return payload(await up.durable.call("memory_request_status", {"request_id": request_id}))


def logged(event: str, **criteria):
    """A predicate for ``FaultProxy.wait``: the log holds such an event."""
    return lambda events: any(item["event"] == event and all(item.get(k) == v for k, v in criteria.items())
                              for item in events)


async def until(proxy: tfp.FaultProxy, predicate) -> None:
    """``proxy.wait`` from a scenario: in a worker thread, so that the relay's own tasks (closing a connection the
    awaited event depends on) keep running in the event loop."""
    await anyio.to_thread.run_sync(proxy.wait, predicate, BOUND_S)


# ------------------------------------------------------------------------------------- the proxy on its own
class FakeUpstream:
    """A raw HTTP/1.1 upstream on the loopback (port 0): records each request as received ("complete" or "partial"
    bytes) and answers the next canned response. Independent of the product: proves the proxy itself."""

    def __init__(self, responses: list) -> None:
        self.responses = list(responses)
        self.requests: list = []
        self.cond = threading.Condition()
        self.sock = tfp.ephemeral_socket("fake upstream")
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _record(self, kind: str, raw: bytes) -> None:
        with self.cond:
            self.requests.append((kind, raw))
            self.cond.notify_all()

    def _handle(self, conn: socket.socket) -> None:
        buffer = b""
        with conn:
            while True:
                while b"\r\n\r\n" not in buffer:
                    data = conn.recv(65536)
                    if not data:
                        if buffer:
                            self._record("partial", buffer)
                        return
                    buffer += data
                head, _, rest = buffer.partition(b"\r\n\r\n")
                length = next((int(line.split(b":", 1)[1]) for line in head.split(b"\r\n")
                               if line.lower().startswith(b"content-length:")), 0)
                while len(rest) < length:
                    data = conn.recv(65536)
                    if not data:
                        self._record("partial", head + b"\r\n\r\n" + rest)
                        return
                    rest += data
                self._record("complete", head + b"\r\n\r\n" + rest[:length])
                buffer = rest[length:]
                with self.cond:
                    answer = self.responses.pop(0) if self.responses else JSON_ANSWER
                conn.sendall(answer)

    def wait(self, count: int) -> list:
        with self.cond:
            assert self.cond.wait_for(lambda: len(self.requests) >= count, BOUND_S), self.requests
            return list(self.requests)

    def close(self) -> None:
        self.sock.close()


def http_post(message: dict, *, chunked: bool = False) -> bytes:
    body = json.dumps(message).encode()
    if chunked:
        return (b"POST /mcp/ HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n" + b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n")
    return (b"POST /mcp/ HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"Content-Length: %d\r\n\r\n" % len(body) + body)


def _answer(message: dict) -> bytes:
    body = json.dumps(message).encode()
    return b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n" % len(body) + body


def _sse_answer(message: dict) -> bytes:
    event = b"event: message\r\ndata: " + json.dumps(message).encode() + b"\r\n\r\n"
    return (b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
            + b"%x\r\n" % len(event) + event + b"\r\n0\r\n\r\n")


JSON_ANSWER = _answer({"jsonrpc": "2.0", "id": 1, "result": {"content": [], "isError": False}})
SSE_ANSWER = _sse_answer({"jsonrpc": "2.0", "id": 2, "result": {"content": [], "isError": False}})
SEARCH = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
          "params": {"name": "memory_search", "arguments": {"query": "x"}}}
PROBE = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "memory_request_status",
                                                                       "arguments": {}}}


def receive(sock: socket.socket, size: int) -> bytes:
    """Up to ``size`` bytes, or fewer if the proxy closes (FIN or reset)."""
    data = b""
    sock.settimeout(BOUND_S)
    while len(data) < size:
        try:
            chunk = sock.recv(size - len(data))
        except ConnectionResetError:
            break
        if not chunk:
            break
        data += chunk
    return data


def test_posix_proxy_forwards_bytes_unchanged_and_decodes_each_json_rpc_exchange():
    upstream = FakeUpstream([JSON_ANSWER, SSE_ANSWER])
    try:
        with tfp.FaultProxy({"U": upstream.port}, "U") as proxy, \
                tfp.connect(proxy.port) as client:
            client.sendall(http_post(SEARCH))
            assert receive(client, len(JSON_ANSWER)) == JSON_ANSWER
            client.sendall(http_post(PROBE))
            assert receive(client, len(SSE_ANSWER)) == SSE_ANSWER
            assert upstream.wait(2) == [("complete", http_post(SEARCH)), ("complete", http_post(PROBE))]
            requests = proxy.select("request")
            assert [(r["kind"], r["tool"], r["id"]) for r in requests] == [
                ("call", "memory_search", 1), ("probe", "memory_request_status", 2)]
            responses = proxy.select("response")
            assert [(r["status"], [m["id"] for m in r["messages"]]) for r in responses] == [(200, [1]), (200, [2])]
            assert proxy.forwarded(kind="call", tool="memory_search") == 1 and proxy.forwarded(kind="probe") == 1
            assert {event["conn"] for event in proxy.events if event["conn"] is not None} == {1}
            assert proxy.errors == []
    finally:
        upstream.close()


def test_posix_proxy_rules_fire_as_declared_and_unexpected_framing_is_refused():
    upstream = FakeUpstream([])
    try:
        with tfp.FaultProxy({"U": upstream.port}, "U") as proxy:
            cut = proxy.add(tfp.Rule("cut", "cut_after", kind="probe", nbytes=20))
            witness = proxy.add(tfp.Rule("witness", "witness", kind="call"))
            with tfp.connect(proxy.port) as client:                                 # cut after 20 bytes, FIN
                client.sendall(http_post(PROBE))
                assert receive(client, 1) == b""
            assert upstream.wait(1) == [("partial", http_post(PROBE)[:20])]
            for message in (PROBE, SEARCH):                                         # one-shot: both pass now
                with tfp.connect(proxy.port) as client:
                    client.sendall(http_post(message))
                    assert receive(client, len(JSON_ANSWER)) == JSON_ANSWER
            assert (proxy.fired("cut"), proxy.fired("witness")) == (1, 1) and cut.fired == 1
            assert witness.seen == [{"status": 200, "messages": [json.loads(JSON_ANSWER.split(b"\r\n\r\n")[1])]}]
            proxy.add(tfp.Rule("refuse", "refuse", kind="connect", limit=1))        # trigger + one more refused
            for _ in range(2):
                with tfp.connect(proxy.port) as client:
                    assert receive(client, 1) == b""
            with tfp.connect(proxy.port) as client:                                 # listening again
                client.sendall(http_post(SEARCH))
                assert receive(client, len(JSON_ANSWER)) == JSON_ANSWER
            assert proxy.fired("refuse") == 1 and proxy.counter("refused") == 1
            assert len(upstream.wait(4)) == 4
            with tfp.connect(proxy.port) as client:                                 # fail-closed framing
                client.sendall(http_post(SEARCH, chunked=True))
                assert receive(client, 1) == b""
            proxy.wait(logged("proxy_error"), BOUND_S)
            assert proxy.errors == ["request framing other than Content-Length"]
            assert len(upstream.requests) == 4 and proxy.forwarded() == 3
    finally:
        upstream.close()


# ------------------------------------------------------------------------------------ the bench's port guard
# The oracle: LITERAL ports, independent of ``tfp.FORBIDDEN_PORTS`` (a guard that loses one of them fails here). The
# parameter ids never contain a port.
PRODUCTION_PORTS = {"production": 8765, "bridge-alternate": 8766}
_TRIPWIRE: dict = {"installed": False, "armed": False, "calls": []}


def _tripwire_hook(event: str, args: tuple) -> None:
    """An audit hook (installed once, inert unless armed). Armed: a ``socket.connect`` or ``socket.bind`` towards 8765
    or 8766, from any thread and any library, is recorded and refused BEFORE the system call (never let through, even
    if the guard under test is broken), and so is any child process (out of reach of this process's hooks)."""
    if not _TRIPWIRE["armed"]:
        return
    if event in ("socket.connect", "socket.bind"):
        address = args[1] if len(args) > 1 else None
        port = address[1] if isinstance(address, tuple) and len(address) >= 2 else None
        if port in PRODUCTION_PORTS.values():
            _TRIPWIRE["calls"].append((event, port))
            raise ConnectionRefusedError(errno.ECONNREFUSED, f"tripwire: {event} towards port {port}")
    elif event == "subprocess.Popen":
        _TRIPWIRE["calls"].append((event, None))
        raise PermissionError("tripwire: no child process while the port guard is under test")


@pytest.fixture
def tripwire():
    """The calls the armed tripwire caught (it must catch none: the guard refuses before any network call)."""
    if not _TRIPWIRE["installed"]:
        sys.addaudithook(_tripwire_hook)
        _TRIPWIRE["installed"] = True
    calls: list = []
    _TRIPWIRE.update(armed=True, calls=calls)
    try:
        yield calls
    finally:
        _TRIPWIRE["armed"] = False


@pytest.mark.parametrize("port", list(PRODUCTION_PORTS.values()), ids=list(PRODUCTION_PORTS))
def test_posix_the_port_guard_refuses_the_production_ports_as_listener_and_target_before_any_network_call(
        port, tripwire, monkeypatch, tmp_path):
    """THE guard of the bench (``tcp_fault_proxy_440.guard_port``) refuses 8765 and 8766 for every listener (port 0
    stays the rule: a draw of such a port by the OS, SIMULATED through the seam ``_drawn_port``, is refused and drawn
    again, a bounded number of times) and every target (the proxy's upstreams at registration, at each connection, at
    the reopening after a delay and at a late delivery, a client of the bench, the URL and authority of a child or of
    the in-process relay), BEFORE any network call: the tripwire catches no connect, no bind and no child process."""
    def refused(call, *args) -> str:
        with pytest.raises(tfp.ForbiddenPort) as caught:
            call(*args)
        assert f"port {port} is a production port, refused by the bench" in str(caught.value)
        return str(caught.value)

    def closed(sockets: list) -> bool:
        return bool(sockets) and all(sock.fileno() == -1 for sock in sockets)

    # as a LISTENER: the OS draws the forbidden port every time -> refused, bounded (|{8765, 8766}| + 1 draws), every
    # drawn socket closed without ever listening; the proxy and the fake upstream use that very function
    drawn: list = []

    def always(sock) -> int:
        drawn.append(sock)
        return port

    def once(sock) -> int:
        drawn.append(sock)
        return port if len(drawn) == 1 else sock.getsockname()[1]

    with monkeypatch.context() as seam:
        seam.setattr(tfp, "_drawn_port", always)
        refused(tfp.ephemeral_socket, "listener")
        assert len(drawn) == 3 and closed(drawn)
        drawn.clear()
        proxy = tfp.FaultProxy()
        try:
            refused(proxy.start)
            assert proxy.port is None and closed(drawn)
        finally:
            proxy.close()
        drawn.clear()
        refused(FakeUpstream, [])
        assert closed(drawn)
        # drawn once, then an allowed port: the forbidden one is refused, the next draw is used
        drawn.clear()
        seam.setattr(tfp, "_drawn_port", once)
        with tfp.ephemeral_socket("listener") as sock:
            assert len(drawn) == 2 and closed(drawn[:1]) and drawn[1] is sock
            assert sock.getsockname()[1] not in PRODUCTION_PORTS.values()
    # as a TARGET of the proxy, at registration: before the proxy exists, or listens
    refused(tfp.FaultProxy, {"U": port}, "U")
    proxy = tfp.FaultProxy()
    try:
        refused(proxy.add_upstream, "U", port)
        assert proxy.upstreams == {}
    finally:
        proxy.close()
    # ... and at each connection (``upstreams`` is a public dict): a proxy error, nothing opened upstream
    with tfp.FaultProxy() as proxy:
        proxy.upstreams["U"] = port
        proxy.retarget("U")
        with tfp.connect(proxy.port) as client:
            assert receive(client, 1) == b""
        proxy.wait(logged("close"), BOUND_S)
        [error] = proxy.errors
        assert error.startswith("ForbiddenPort: upstream U: ") and f"port {port} is a production port" in error
        assert proxy.select("open") == [] and proxy.select("upstream_refused") == []
    # ... and at a LATE delivery (``delay`` with ``late``: the client gave up, the held request goes out on a fresh
    # connection at ``release``) whose target changed meanwhile: a proxy error, nothing forwarded, nothing refused
    upstream = FakeUpstream([])
    try:
        with tfp.FaultProxy({"U": upstream.port}, "U") as proxy:
            proxy.add(tfp.Rule("late", "delay", kind="call", late=True))
            with tfp.connect(proxy.port) as client:
                client.sendall(http_post(SEARCH))
                proxy.wait(logged("held", rule="late"), BOUND_S)
            proxy.wait(logged("close"), BOUND_S)        # the client gave up: the late delivery is scheduled
            proxy.upstreams["U"] = port
            proxy.release("late")
            proxy.wait(lambda events: any(item["event"] in ("proxy_error", "upstream_refused", "forward")
                                          for item in events), BOUND_S)
            [error] = proxy.errors
            assert error.startswith("ForbiddenPort: upstream U: ") and f"port {port} is a production port" in error
            assert proxy.fired("late") == 1
            assert proxy.select("forward") == [] and proxy.select("upstream_refused") == []
        assert upstream.requests == []
    finally:
        upstream.close()
    # ... and at the reopening after a ``delay`` released while the client waits (the held time may outlive the
    # server's keep-alive): the same refusal, the client cut, nothing forwarded
    upstream = FakeUpstream([])
    try:
        with tfp.FaultProxy({"U": upstream.port}, "U") as proxy:
            proxy.add(tfp.Rule("held", "delay", kind="call"))
            with tfp.connect(proxy.port) as client:
                client.sendall(http_post(SEARCH))
                proxy.wait(logged("held", rule="held"), BOUND_S)
                proxy.upstreams["U"] = port
                proxy.release("held")
                assert receive(client, 1) == b""
            proxy.wait(logged("close"), BOUND_S)
            [error] = proxy.errors
            assert error.startswith("ForbiddenPort: upstream U: ") and f"port {port} is a production port" in error
            assert proxy.fired("held") == 1
            assert proxy.select("forward") == [] and proxy.select("upstream_refused") == []
        assert upstream.requests == []
    finally:
        upstream.close()
    # a client of the bench; the URL, the port and the authority of a child or of the in-process relay
    refused(tfp.connect, port)
    refused(tfp.guard_env, {"MEMORY_V4_URL": f"http://{tfp.LOOPBACK}:{port}/mcp/"}, "relay")
    refused(tfp.RelayProcess, {"MEMORY_V4_URL": f"http://{tfp.LOOPBACK}:{port}/mcp/"})
    allowed = f"http://{tfp.LOOPBACK}:{tfp.ephemeral_port('url')}/mcp/"
    refused(tfp.RelayProcess, {"MEMORY_V4_URL": allowed, "MEMORY_V4_PORT": str(port)})
    refused(tfp.start_server, tmp_path, "s", port)
    assert list(tmp_path.iterdir()) == []      # the authority is guarded first: no token, no directory, no process
    # ... and the child's environment, whatever ``child_env`` builds (its own ``free_port`` excludes 8765 only): a URL
    # other than the (allowed) authority's is refused before the child's directories and process
    real_child_env = ui.child_env
    monkeypatch.setattr(tfp.ui, "child_env", lambda base, **extra: {
        **real_child_env(base, **extra), "MEMORY_V4_URL": f"http://{tfp.LOOPBACK}:{port}/mcp/"})
    refused(tfp.start_server, tmp_path / "env", "s", tfp.ephemeral_port("authority"))
    assert not (tmp_path / "env" / "s").exists()
    assert tripwire == []                      # refused BEFORE any connect, bind or child towards these ports


# The guard INSIDE a child server: ``start_server`` refuses a forbidden authority before the child exists, so the
# launcher's own guards (its authority, its drawn port) are reached only by running ``AUTHORITY_LAUNCHER`` directly, as
# ``start_server`` runs it, behind a prelude: the CHILD's tripwire (an audit hook: a bind or a connect towards 8765 or
# 8766 is reported on standard error and refused BEFORE the system call; every bind is reported, to count the draws)
# and, for the draws, the seam ``_drawn_port`` (a forbidden draw SIMULATED, never provoked). Literal ports here too.
CHILD_PRELUDE = r"""
import sys
def tripwire(event, args):
    if event in ("socket.bind", "socket.connect"):
        address = args[1] if len(args) > 1 else None
        port = address[1] if isinstance(address, tuple) and len(address) >= 2 else None
        if event == "socket.bind":
            print("CHILD440_BIND %r" % (port,), file=sys.stderr, flush=True)
        if port in (8765, 8766):
            print("CHILD440_TRIPWIRE %s %r" % (event, port), file=sys.stderr, flush=True)
            raise ConnectionRefusedError(61, "child tripwire")
sys.addaudithook(tripwire)
draw, forbidden = sys.argv[1], int(sys.argv[2])
sys.argv = sys.argv[:1] + sys.argv[3:]          # the launcher's own arguments: authority, mode, this directory
sys.path.append(sys.argv[3])
import tcp_fault_proxy_440 as tfp
drawn = []
def seam(sock):
    drawn.append(sock)
    return forbidden if draw == "always" or (draw == "once" and len(drawn) == 1) else sock.getsockname()[1]
if draw != "none":
    tfp._drawn_port = seam
exec(compile(tfp.AUTHORITY_LAUNCHER, "<AUTHORITY_LAUNCHER>", "exec"), {"__name__": "__main__"})
"""
# launch -> the simulated draws (``none``: the authority itself is the forbidden port)
CHILD_LAUNCHES = {"forbidden-authority": "none", "every-draw-forbidden": "always", "first-draw-forbidden": "once"}


@pytest.mark.parametrize("launch", sorted(CHILD_LAUNCHES))
@pytest.mark.parametrize("port", list(PRODUCTION_PORTS.values()), ids=list(PRODUCTION_PORTS))
def test_posix_the_child_launcher_guards_its_authority_and_its_drawn_port(port, launch, tmp_path):
    """``AUTHORITY_LAUNCHER`` in a real child: a forbidden authority ends it before any bind (exit 1); draws always
    forbidden end it after |{8765, 8766, authority}| + 1 = 4 draws, nothing announced (exit 1); a draw forbidden once
    is refused and the next one is the port uvicorn binds and the child announces. The child's tripwire catches
    nothing."""
    draw = CHILD_LAUNCHES[launch]
    allowed = tfp.ephemeral_port("child authority")
    authority = port if launch == "forbidden-authority" else allowed
    env = tfp.guard_env(ui.child_env(tmp_path, port=allowed), "child launcher")
    process = subprocess.Popen([sys.executable, "-B", "-c", CHILD_PRELUDE, draw, str(port), str(authority), "normal",
                                str(tfp.HERE)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE)
    child = tfp.ChildServer(process, tmp_path / "store")
    try:
        assert child.bound.wait(tfp.STARTUP_TIMEOUT_S), child.tail()      # announced, or ended
    finally:
        child.stop()
    binds = [line.split(" ", 1)[1] for line in child.lines if line.startswith("CHILD440_BIND ")]
    assert [line for line in child.lines if line.startswith("CHILD440_TRIPWIRE")] == []
    if launch == "first-draw-forbidden":
        assert child.port is not None and child.port not in PRODUCTION_PORTS.values() and child.port != authority
        assert binds[:2] == ["0", "0"] and str(child.port) in binds[2:], binds
        return
    assert (child.port, process.returncode) == (None, 1), child.tail()
    if launch == "forbidden-authority":
        assert binds == [] and f"ForbiddenPort: authority: port {port} is a production port" in child.tail()
    else:
        assert binds == ["0"] * 4, binds
        assert "ForbiddenPort: no allowed ephemeral port in 4 draws" in child.tail()
        assert f"child listener: port {port} is a production port" in child.tail()


@pytest.mark.parametrize("port", list(PRODUCTION_PORTS.values()), ids=list(PRODUCTION_PORTS))
def test_posix_start_server_refuses_and_stops_a_child_that_announces_a_production_port(port, monkeypatch, tmp_path):
    """The parent's own check of the port a child announces (``start_server``, behind the child's guard): a launcher
    that LIES (announces 8765 or 8766, binds nothing, waits for its signal) is refused and stopped, never returned."""
    children: list = []

    class Recorded(tfp.ChildServer):
        def __init__(self, process, store) -> None:
            super().__init__(process, store)
            children.append(self)

    monkeypatch.setattr(tfp, "ChildServer", Recorded)
    monkeypatch.setattr(tfp, "AUTHORITY_LAUNCHER", "import signal, sys\n"
                        f"print('{tfp.BOUND_PREFIX}{port}', file=sys.stderr, flush=True)\nsignal.pause()\n")
    try:
        with pytest.raises(tfp.ForbiddenPort) as caught:
            tfp.start_server(tmp_path, "liar", tfp.ephemeral_port("authority"))
        assert f"server liar bound: port {port} is a production port, refused by the bench" in str(caught.value)
        [child] = children
        assert child.port == port and child.process.returncode is not None      # stopped, not returned
    finally:
        for child in children:                  # a returned child (a broken guard) is never left behind
            child.stop()


# --------------------------------------------------------------------------------- the relay, in process
def test_posix_nominal_mutation_and_read_cross_the_tunnel_written_once(case):
    rid = case.rid(1)
    case.proxy.add(tfp.Rule("mutation", "witness", kind="call", tool="memory_add_facts", request_id=rid))

    async def scenario():
        async with connected(case) as up:
            assert up.state.identity.store_instance_id == case.bench.store_id("A")
            added = payload(await up.durable.call("memory_add_facts", add_args(case, rid, "nominal")))
            assert len(added["added"]) == 1
            assert found(await up.durable.call("memory_search", search_args(case, "nominal")), "nominal")
            done = await status(up, rid)
            assert (done["status"], done["replay_permitted"]) == ("completed", False)
            assert up.state.report()["state"] == "ready" and up.relay.last_error is None

    run(scenario)
    assert case.proxy.fired("mutation") == 1 and case.proxy.rule("mutation").seen[0]["status"] == 200
    assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=rid) == 1
    assert {event["upstream"] for event in case.proxy.select("forward")} == {"A"}
    # 4.5.0 (Lot 3): the status read of a call already journaled completed, with the same result, writes no line.
    assert case.states(rid) == ["prepared", "sending", "completed"]
    assert (case.counts("A", rid)["receipts"], case.counts("A", rid)["items"]) == (1, 1)
    assert (case.counts("B", rid)["receipts"], case.counts("B", rid)["items"]) == (0, 0)


READ_CUTS = {"reset-before-send": ("reset", 1), "answer-lost": ("cut_response", 2),
             "inside-server-sent-events": ("cut_in_response", 2)}


@pytest.mark.parametrize("cut", sorted(READ_CUTS))
def test_posix_a_cut_during_a_read_is_replayed_once(case, cut):
    action, forwarded = READ_CUTS[cut]
    if action == "cut_in_response":
        case.configure(call_timeout_s=SHORT)      # the SDK waits for an event that never comes: CALL bounds it
    seed = case.rid(1)

    async def scenario():
        async with connected(case) as up:
            await up.durable.call("memory_add_facts", add_args(case, seed, "read"))
            case.proxy.add(tfp.Rule("read", action, kind="call", tool="memory_search"))
            started = time.monotonic()
            assert found(await up.durable.call("memory_search", search_args(case, "read")), "read")
            assert up.relay.last_error is None and not up.state.locked
            return time.monotonic() - started

    elapsed = run(scenario)
    assert case.proxy.fired("read") == 1
    assert case.proxy.forwarded(kind="call", tool="memory_search") == forwarded
    assert case.states(seed) == ["prepared", "sending", "completed"]       # the read itself is never journaled
    if action == "cut_in_response":
        assert case.timing.call_timeout_s <= elapsed < BOUND_S


MUTATION_CUTS = {
    "reset-before-send": (dict(action="reset"), False),
    "body-cut-while-sending": (dict(action="cut_after", fraction=0.5), False),
    "answer-lost": (dict(action="cut_response"), True),
    "inside-server-sent-events": (dict(action="cut_in_response"), True),
}


@pytest.mark.parametrize("cut", sorted(MUTATION_CUTS))
def test_posix_a_cut_during_a_mutation_is_uncertain_and_never_replayed(case, cut):
    rule, executed = MUTATION_CUTS[cut]
    if rule["action"] == "cut_in_response":
        case.configure(call_timeout_s=SHORT)
    rid = case.rid(1)
    case.proxy.add(tfp.Rule("mutation", kind="call", tool="memory_add_facts", request_id=rid, **rule))

    async def scenario():
        async with connected(case) as up:
            with pytest.raises(RuntimeError, match=f"request_id={rid}; code=outcome_uncertain; outcome uncertain"):
                await up.durable.call("memory_add_facts", add_args(case, rid, "mutation"))
            error = up.relay.last_error
            assert error["sent"] is True and error["replay_permitted"] is False
            assert error["code"] == ("call_timeout" if rule["action"] == "cut_in_response"
                                     else "upstream_unavailable")
            assert case.states(rid) == ["prepared", "sending"]
            first = await status(up, rid)
            assert first["replay_permitted"] is False
            if executed:
                assert first["status"] == "completed"
                again = payload(await up.durable.call("memory_add_facts", add_args(case, rid, "mutation")))
                assert again == first["result"]                       # the receipt answers, nothing is sent
                # 4.5.0 (Lot 3): a status read again, with the same result, writes no line.
                assert case.states(rid) == ["prepared", "sending", "completed"]
            else:
                assert (first["status"], first["reason"]) == ("not_found", "absence_is_not_nonexecution")
                with pytest.raises(RuntimeError, match="code=unresolved_request; mutation not sent on this attempt"):
                    await up.durable.call("memory_add_facts", add_args(case, rid, "mutation"))
                assert case.states(rid) == ["prepared", "sending"]

    run(scenario)
    assert case.proxy.fired("mutation") == 1
    if rule["action"] == "cut_after":       # the head and part of the body reached the server, not the whole body
        [cut] = case.proxy.select("cut")
        assert cut["head"] < cut["bytes"] < cut["of"]
    assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=rid) == (1 if executed else 0)
    counts = case.counts("A", rid)
    assert (counts["receipts"], counts["items"]) == ((1, 1) if executed else (0, 0))


@pytest.mark.parametrize("operation", ["mutation", "read"])
def test_posix_a_frozen_answer_is_a_call_timeout_within_the_deadline(case, operation):
    case.configure(call_timeout_s=SHORT)
    rid = case.rid(1)

    async def scenario():
        async with connected(case) as up:
            if operation == "read":
                await up.durable.call("memory_add_facts", add_args(case, rid, "frozen"))
                case.proxy.add(tfp.Rule("frozen", "freeze", kind="call", tool="memory_search"))
                started = time.monotonic()
                assert found(await up.durable.call("memory_search", search_args(case, "frozen")), "frozen")
                assert up.relay.last_error is None
                return time.monotonic() - started
            case.proxy.add(tfp.Rule("frozen", "freeze", kind="call", tool="memory_add_facts", request_id=rid))
            started = time.monotonic()
            with pytest.raises(RuntimeError, match="code=outcome_uncertain; outcome uncertain"):
                await up.durable.call("memory_add_facts", add_args(case, rid, "frozen"))
            elapsed = time.monotonic() - started
            assert up.relay.last_error["code"] == "call_timeout" and up.relay.last_error["sent"] is True
            await until(case.proxy, logged("dropped", rule="frozen"))    # the relay left; answer dropped
            assert (await status(up, rid))["status"] == "completed"               # executed before the freeze
            return elapsed

    elapsed = run(scenario)
    assert case.timing.call_timeout_s <= elapsed < BOUND_S
    assert case.proxy.fired("frozen") == 1
    if operation == "read":
        assert case.proxy.forwarded(kind="call", tool="memory_search") == 2       # replayed once
    else:
        assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=rid) == 1
        assert case.states(rid) == ["prepared", "sending", "completed"]
    assert case.counts("A", rid)["receipts"] == 1


def test_posix_a_request_delivered_after_the_relay_gave_up_is_not_found_then_completed(case):
    case.configure(call_timeout_s=SHORT)
    rid = case.rid(1)
    case.proxy.add(tfp.Rule("late", "delay", kind="call", tool="memory_add_facts", request_id=rid, late=True))

    async def scenario():
        async with connected(case) as up:
            with pytest.raises(RuntimeError, match="code=outcome_uncertain; outcome uncertain"):
                await up.durable.call("memory_add_facts", add_args(case, rid, "late"))
            assert up.relay.last_error["code"] == "call_timeout"
            first = await status(up, rid)
            assert (first["status"], first["reason"]) == ("not_found", "absence_is_not_nonexecution")
            with pytest.raises(RuntimeError, match="code=unresolved_request; mutation not sent on this attempt"):
                await up.durable.call("memory_add_facts", add_args(case, rid, "late"))
            assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=rid) == 0
            case.proxy.release("late")                     # the held request reaches the server only now
            await until(case.proxy, logged("response", late=True, request_id=rid))
            assert (await status(up, rid))["status"] == "completed"

    run(scenario)
    assert case.proxy.fired("late") == 1
    assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=rid) == 1
    assert case.states(rid) == ["prepared", "sending", "completed"]
    assert case.counts("A", rid)["receipts"] == 1


def test_posix_a_frozen_control_read_times_out_and_frees_the_owner(case):
    """A control read (``memory_status``) frozen by the proxy once it was sent ends ``control_timeout`` at
    ``CONTROL_TIMEOUT_S`` (``SHORT``) with ``sent`` True and stage ``sent``, and the owner serves again (a new
    connection). tests-porte-2 (cr3, C4): the store probe that precedes a control read shares its window, so with the
    real probe the recorded stage would depend on the pace of the server (a probe slower than the window ends
    ``control_timeout`` at stage ``probe``). Here the short bound is set only once the first connection is verified
    (``start_upstream``: its real probe runs under the long bound, cr3-complement), the probe of the frozen read is
    answered at once in this process (``relay.probe_store_identity`` replaced by the verified store id, no network),
    and the real probe and the long bound are restored before the next read (a reconnection, its real probe): the
    window of ``SHORT`` covers the frozen request only, so the outcome (code, ``sent``, stage) does not depend on time,
    nor on the pace of any real probe; only the duration does."""
    case.proxy.add(tfp.Rule("control", "freeze", kind="call", tool="memory_status"))
    real_probe = relay.probe_store_identity

    async def scenario():
        async with connected(case) as up:              # the first connection: its real probe, the long bound
            verified = up.state.store_instance_id
            assert verified == case.bench.store_id("A")
            assert case.proxy.forwarded(kind="probe") >= 1 and relay.CONTROL_TIMEOUT_S == float(LONG)
            case.configure(control_timeout_s=SHORT)     # tests-porte-2: from here on, for the frozen read only

            async def answered_at_once(session):
                return verified

            case.monkeypatch.setattr(relay, "probe_store_identity", answered_at_once)
            started = time.monotonic()
            with pytest.raises(RuntimeError, match="control_timeout"):
                await up.durable.call("memory_status", {})
            elapsed = time.monotonic() - started
            assert up.relay.last_error == {"code": "control_timeout", "sent": True, "stage": "sent",
                                           "replay_permitted": False}
            # tests-porte-2: the real probe and the long control bound again (``case.timing`` keeps the short one,
            # measured above): the read that follows (a new connection, its probe, a durable receipt) is not a race
            # against 5 s.
            case.monkeypatch.setattr(relay, "probe_store_identity", real_probe)
            case.monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", float(LONG))
            probes = case.proxy.forwarded(kind="probe")
            served = await up.durable.call("memory_status", {})                      # the owner serves again
            assert served.isError is False and "capabilities" in payload(served)
            assert case.proxy.forwarded(kind="probe") > probes                        # the real probe, upstream
            return elapsed

    elapsed = run(scenario)
    assert case.timing.control_timeout_s <= elapsed < BOUND_S
    assert case.proxy.fired("control") == 1 and case.proxy.forwarded(kind="call", tool="memory_status") == 2


# When another server (another store, same token) takes the port: the rule that switches the target, what reached
# B (only the probe, or the read-only preflight, plus the SDK's tool listing), and the items left in A.
SWAPS = {
    "after-a-read": (dict(kind="call", tool="memory_search"), ["probe"], 0),
    "after-a-mutation": (dict(kind="call", tool="memory_add_facts"), ["preflight"], 1),
    # the first operation of the session is a mutation: its preflight is compared to the store the connection
    # verified (P1: the "first mutation" gap of 4.3.1, where a mutation adopted whatever store answered)
    "at-the-connection": (dict(kind="probe"), ["list", "preflight"], 0),
}


@pytest.mark.parametrize("moment", sorted(SWAPS))
def test_posix_another_store_behind_the_tunnel_is_refused_and_nothing_is_sent_to_it(case, moment):
    trigger, reached_b, items_in_a = SWAPS[moment]
    first, second = case.rid(1), case.rid(2)
    case.proxy.add(tfp.Rule("swap", "switch", target="B", **trigger))

    async def scenario():
        async with connected(case) as up:
            if moment == "after-a-read":
                await up.durable.call("memory_search", search_args(case, "swap"))
            elif moment == "after-a-mutation":
                await up.durable.call("memory_add_facts", add_args(case, first, "swap"))
            await until(case.proxy, logged("switch", target="B"))
            if moment == "after-a-read":    # the probe before the read meets B: refused, the read is never sent
                with pytest.raises(RuntimeError, match="identity_changed"):
                    await up.durable.call("memory_search", search_args(case, "swap"))
                assert up.relay.last_error == {"code": "identity_changed", "sent": False, "stage": "probe",
                                               "replay_permitted": False}
            with pytest.raises(PreflightRefusal) as refusal:   # its preflight (a read) meets B, or already locked
                await up.durable.call("memory_add_facts", add_args(case, second, "swap"))
            details = refusal.value.details
            assert (details["code"], details["attempt_outcome"], details["mutation_sent"]) == (
                "identity_changed", "not_sent", False)
            assert up.state.locked and up.state.observed.store_instance_id == case.bench.store_id("B")
            assert up.state.identity.store_instance_id == case.bench.store_id("A")
            local = payload(await up.durable.call("memory_request_status", {}))["connection"]
            assert local["upstream"]["state"] == "identity_changed"
            assert local["last_error"]["code"] == "identity_changed"
            before = len(case.proxy.select("request"))
            case.proxy.retarget("A")                          # back to A: still refused, the client must restart
            with pytest.raises(RuntimeError, match="identity_changed"):
                await up.durable.call("memory_search", search_args(case, "swap"))
            assert len(case.proxy.select("request")) == before   # not even a connection attempt

    run(scenario)
    assert case.proxy.fired("swap") == 1
    assert [event["kind"] for event in case.proxy.select("forward", upstream="B")] == reached_b
    assert case.states(second) == []
    assert (case.counts("B", second)["receipts"], case.counts("B", second)["items"]) == (0, 0)
    assert case.counts("A", second)["receipts"] == 0
    assert case.counts("A")["items"] == items_in_a


def test_posix_a_server_restarted_on_the_same_store_keeps_the_identity(case):
    name = "d-" + case.project[-12:]
    server = tfp.start_server(case.bench.root, name, case.proxy.port)
    restarted = None
    case.proxy.add_upstream("D", server.port)
    case.proxy.retarget("D")
    rid = case.rid(1)
    try:
        async def scenario():
            nonlocal restarted
            async with connected(case) as up:
                identity = up.state.identity
                await up.durable.call("memory_add_facts", add_args(case, rid, "restart"))
                await anyio.to_thread.run_sync(server.stop)
                restarted = await anyio.to_thread.run_sync(functools.partial(
                    tfp.start_server, case.bench.root, name + "-2", case.proxy.port, store=server.store))
                case.proxy.add_upstream("D2", restarted.port)
                case.proxy.retarget("D2")
                case.proxy.add(tfp.Rule("restarted", "witness", kind="probe", upstream="D2"))
                assert found(await up.durable.call("memory_search", search_args(case, "restart")), "restart")
                again = payload(await up.durable.call("memory_add_facts", add_args(case, rid, "restart")))
                assert again["added"] and up.state.identity == identity and not up.state.locked
                return identity

        identity = run(scenario)
        seen = case.proxy.rule("restarted").seen
        assert case.proxy.fired("restarted") == 1 and seen[0]["status"] == 200
        attested = json.loads(seen[0]["messages"][0]["result"]["content"][0]["text"])
        assert attested["store_instance_id"] == identity.store_instance_id
        assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=rid) == 1
        assert tfp.store_counts(server.store, request_id=rid)["receipts"] == 1
    finally:
        server.stop()
        if restarted is not None:
            restarted.stop()


def test_posix_an_upstream_without_l3_v2_is_refused_fail_closed(case, legacy):
    case.proxy.retarget("C")
    case.proxy.add(tfp.Rule("legacy", "witness", kind="probe"))

    async def scenario():
        async with connected(case) as up:
            assert relay.error_code(up.init) == "identity_unverified"
            assert up.relay is None and up.durable is None and up.state.identity is None
            return up.state.last_sequence

    sequence = run(scenario)
    attempts = case.timing.reconnect_attempts
    assert sequence == {"attempts": attempts, "code": "identity_unverified", "delays_s": case.expected_waits()}
    assert case.waits == case.expected_waits()
    assert case.proxy.fired("legacy") == 1
    answer = json.loads(case.proxy.rule("legacy").seen[0]["messages"][0]["result"]["content"][0]["text"])
    assert "contract" not in answer and "store_instance_id" not in answer
    assert case.proxy.forwarded(kind="probe") == attempts and case.proxy.forwarded(kind="call") == 0
    assert not case.journal.exists()


def test_posix_different_ports_at_both_ends_are_host_rejected_after_one_attempt(case):
    with tfp.FaultProxy({"A": case.bench.servers["A"].port}, "A") as other:     # violates D13: P2 != authority P
        other.add(tfp.Rule("host", "witness", kind="initialize"))

        async def scenario():
            async with connected(case, url=other.url) as up:
                assert relay.error_code(up.init) == "host_rejected"
                return up.state.last_sequence

        sequence = run(scenario)
        assert sequence == {"attempts": 1, "code": "host_rejected", "delays_s": []} and case.waits == []
        assert other.fired("host") == 1 and other.rule("host").seen[0]["status"] == 421
        assert other.forwarded() == 1 and other.errors == []
    assert case.proxy.events == [] and not case.journal.exists()


def test_posix_refused_connections_are_upstream_unavailable_after_the_bounded_sequence(case):
    """``ssh`` dead: the connection is refused (reset at accept). A TCP refusal is ``upstream_unavailable`` (httpx
    ``ConnectError``/``ReadError``), never ``connect_timeout``, which needs an ACCEPTED connection that does not
    answer (next test)."""
    case.proxy.add(tfp.Rule("dead", "refuse", kind="connect"))

    async def scenario():
        async with connected(case) as up:
            assert relay.error_code(up.init) == "upstream_unavailable"
            return up.state.last_sequence

    sequence = run(scenario)
    attempts = case.timing.reconnect_attempts
    assert sequence == {"attempts": attempts, "code": "upstream_unavailable", "delays_s": case.expected_waits()}
    assert case.waits == case.expected_waits()
    assert case.proxy.fired("dead") == 1 and case.proxy.counter("refused") == attempts - 1
    assert case.proxy.forwarded() == 0 and not case.journal.exists()


def test_posix_a_frozen_tunnel_at_connection_is_connect_timeout_after_the_bounded_sequence(case):
    case.configure(connect_timeout_s=SHORT_CONNECT)
    case.proxy.add(tfp.Rule("stopped", "freeze", kind="initialize", scope="tunnel"))

    async def scenario():
        started = time.monotonic()
        async with connected(case) as up:
            assert relay.error_code(up.init) == "connect_timeout"
            return up.state.last_sequence, time.monotonic() - started

    sequence, elapsed = run(scenario)
    attempts = case.timing.reconnect_attempts
    assert sequence == {"attempts": attempts, "code": "connect_timeout", "delays_s": case.expected_waits()}
    assert attempts * case.timing.connect_timeout_s <= elapsed < BOUND_S
    assert case.proxy.fired("stopped") == 1 and case.proxy.counter("held") == attempts
    assert case.proxy.forwarded() == 0


def test_posix_a_refused_preflight_sends_nothing_then_the_same_request_id_succeeds_after_backoff(case):
    case.configure(reconnect_attempts="4")
    rid = case.rid(1)
    case.proxy.add(tfp.Rule("restarting", "refuse", kind="preflight", request_id=rid, limit=2))

    async def scenario():
        async with connected(case) as up:
            with pytest.raises(PreflightRefusal) as refusal:
                await up.durable.call("memory_add_facts", add_args(case, rid, "backoff"))
            details = refusal.value.details
            assert (details["code"], details["attempt_outcome"], details["mutation_sent"], details["retryable"]) == (
                "preflight_unavailable", "not_sent", False, True)
            assert case.states(rid) == [] and case.waits == []
            added = payload(await up.durable.call("memory_add_facts", add_args(case, rid, "backoff")))
            assert len(added["added"]) == 1
            return up.state.last_sequence

    sequence = run(scenario)
    pauses = case.expected_waits(2)
    assert sequence == {"attempts": 3, "code": None, "delays_s": pauses} and case.waits == pauses
    assert pauses == sorted(pauses) and max(pauses) <= case.timing.backoff_max_s      # progressive and bounded
    assert case.proxy.fired("restarting") == 1 and case.proxy.counter("refused") == 2
    assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=rid) == 1
    assert case.states(rid) == ["prepared", "sending", "completed"]
    assert case.counts("A", rid)["receipts"] == 1


def test_posix_a_lost_probe_sends_nothing_and_the_next_call_reconnects(case):
    async def scenario():
        async with connected(case) as up:
            case.proxy.add(tfp.Rule("probe", "reset", kind="probe"))   # after the connection's own probe
            with pytest.raises(RuntimeError, match="upstream_unavailable: .*nothing was sent"):
                await up.durable.call("memory_search", search_args(case, "probe"))
            assert up.relay.last_error == {"code": "upstream_unavailable", "sent": False, "stage": "probe",
                                           "replay_permitted": False}
            await up.durable.call("memory_search", search_args(case, "probe"))
            assert up.relay.last_error is None and not up.state.locked

    run(scenario)
    assert case.proxy.fired("probe") == 1
    assert case.proxy.forwarded(kind="call", tool="memory_search") == 1       # never replayed implicitly


def test_posix_a_cut_resource_read_is_replayed_once_and_never_journaled(case):
    case.proxy.add(tfp.Rule("resource", "cut_response", kind="read"))

    async def scenario():
        async with connected(case) as up:
            assert relay.upstream_offers_resources(up.init)
            result = await relay.relay_read(up.relay, lambda session: session.read_resource(
                AnyUrl(mcp_app.DASHBOARD_URI)), method="resources/read")
            [content] = result.contents
            return hashlib.sha256(content.text.encode("utf-8")).hexdigest()

    assert run(scenario) == mcp_app.UI_FILES["dashboard.html"]
    assert case.proxy.fired("resource") == 1 and case.proxy.forwarded(kind="read") == 2
    assert not case.journal.exists()


# ----------------------------------------------------------------------------------- the packaged relay
def relay_env(case: Case, url_port: int, **timing) -> dict:
    """The packaged relay's throwaway environment: the tunnel's ephemeral port, the bench token (never in argv),
    its own HOME, ops, store and journal, and the six timing variables."""
    values = {VARIABLES["connect_timeout_s"]: LONG, VARIABLES["control_timeout_s"]: LONG,
              VARIABLES["call_timeout_s"]: LONG, VARIABLES["reconnect_attempts"]: ATTEMPTS,
              VARIABLES["backoff_base_s"]: BASE, VARIABLES["backoff_max_s"]: CAP}
    values.update({VARIABLES[key]: value for key, value in timing.items()})
    home = case.base / "relay-home"
    home.mkdir(exist_ok=True)
    return ui.child_env(case.bench.root, port=url_port, HOME=home, USERPROFILE=home,
                        MEMORY_V4_OPS_DIR=case.base / "ops", MEMORY_V4_DIR=case.base / "store",
                        MEMORY_V4_RELAY_JOURNAL_DIR=case.journal, MEMORY_V4_CLIENT_ID=LABEL, **values)


def tool_text(answer: dict) -> str:
    return "".join(item.get("text", "") for item in answer["result"].get("content", []))


def is_filter(event: dict) -> bool:
    """4.5.0 (Lot 2, v5): the filter of the stdio relay before each new TCP connection, exactly: ``GET /health`` WITHOUT
    any Authorization header (``relay._require_memory_server``)."""
    return (event["kind"], event["method"], event["path"], event["authorized"]) == ("other", "GET", "/health", False)


def test_posix_packaged_relay_through_the_tunnel_deadline_from_the_environment_and_a_swapped_store(case):
    first, second = case.rid(1), case.rid(2)
    process = tfp.RelayProcess(relay_env(case, case.proxy.port, call_timeout_s=SHORT))
    try:
        initialized = process.initialize()
        assert initialized["result"]["serverInfo"]["name"] == "memory-os-v4"
        case.proxy.add(tfp.Rule("nominal", "witness", kind="call", tool="memory_add_facts", request_id=first))
        added = process.request(ui.call(0, "memory_add_facts", add_args(case, first, "packaged")))
        assert added["result"]["isError"] is False and json.loads(tool_text(added))["added"]
        searched = process.request(ui.call(0, "memory_search", search_args(case, "packaged")))
        assert FACT.format("packaged") in tool_text(searched)
        # the deadline read by main() from MEMORY_V4_RELAY_CALL_TIMEOUT_S bounds a frozen mutation
        case.proxy.add(tfp.Rule("frozen", "freeze", kind="call", tool="memory_add_facts", request_id=second))
        started = time.monotonic()
        uncertain = process.request(ui.call(0, "memory_add_facts", add_args(case, second, "packaged")))
        elapsed = time.monotonic() - started
        assert uncertain["result"]["isError"] is True
        assert f"request_id={second}; code=outcome_uncertain; outcome uncertain" in tool_text(uncertain)
        assert float(SHORT) <= elapsed < BOUND_S
        local = process.request(ui.call(0, "memory_request_status", {}))["result"]["structuredContent"]
        assert local["connection"]["last_error"]["code"] == "call_timeout"
        assert local["connection"]["upstream"]["timing"]["call_timeout_s"] == float(SHORT)
        # another store behind the same port: refused, nothing sent to it
        case.proxy.add(tfp.Rule("swap", "switch", kind="call", tool="memory_search", target="B"))
        process.request(ui.call(0, "memory_search", search_args(case, "packaged")))
        case.proxy.wait(logged("switch", target="B"), BOUND_S)
        refused = process.request(ui.call(0, "memory_search", search_args(case, "packaged")))
        assert refused["result"]["isError"] is True and "identity_changed" in tool_text(refused)
        local = process.request(ui.call(0, "memory_request_status", {}))["result"]["structuredContent"]
        assert local["connection"]["upstream"]["state"] == "identity_changed"
        assert process.finish() == 0
    finally:
        process.finish()
    assert read_token(case.bench.token) not in process.stderr
    assert [case.proxy.fired(name) for name in ("nominal", "frozen", "swap")] == [1, 1, 1]
    # the other store received the filter, without the token, then the probe that found it out, and nothing else
    filtered, probe = case.proxy.select("forward", upstream="B")
    assert is_filter(filtered) and probe["kind"] == "probe", (filtered, probe)
    assert all(is_filter(event) for event in case.proxy.select("forward", kind="other"))
    assert case.proxy.forwarded(kind="call", tool="memory_add_facts", request_id=second) == 1
    assert tfp.journal_states(case.journal, first) == ["prepared", "sending", "completed"]
    assert tfp.journal_states(case.journal, second) == ["prepared", "sending"]
    assert case.counts("A", second)["receipts"] == 1 and case.counts("B")["items"] == 0


@pytest.mark.parametrize("refusal", ["host-rejected", "no-l3-v2"])
def test_posix_packaged_relay_refuses_to_start_fail_closed(case, request, refusal):
    with contextlib.ExitStack() as stack:
        if refusal == "host-rejected":
            proxy = stack.enter_context(tfp.FaultProxy({"A": case.bench.servers["A"].port}, "A"))
            proxy.add(tfp.Rule("refusal", "witness", kind="initialize"))
        else:
            request.getfixturevalue("legacy")
            proxy = case.proxy
            proxy.retarget("C")
            proxy.add(tfp.Rule("refusal", "witness", kind="probe"))
        process = tfp.RelayProcess(relay_env(case, proxy.port))
        code = process.process.wait(timeout=BOUND_S)            # it exits by itself, before reading any request
        process.finish()
        errors = process.stderr
        assert code == 1 and read_token(case.bench.token) not in errors
        if refusal == "host-rejected":
            assert f"cannot reach {proxy.url}: host_rejected" in errors and relay.HOST_REJECTED_HINT in errors
            # 4.5.0 (Lot 2, v5): the relay first asks ``GET /health`` WITHOUT its token (``_require_memory_server``);
            # the server's own Host check refuses it (421): initialize, and so the token, never go through.
            [filtered] = proxy.select("forward")
            assert is_filter(filtered) and proxy.fired("refusal") == 0, filtered
        else:
            assert f"cannot reach {proxy.url}: identity_unverified" in errors
            assert proxy.forwarded(kind="probe") == int(ATTEMPTS) and proxy.forwarded(kind="call") == 0
            assert proxy.fired("refusal") == 1
        assert proxy.errors == []
    assert not case.journal.exists() or not any(case.journal.iterdir())


def test_posix_bridge_verify_through_the_tunnel_pins_the_store_and_refuses_another_one(case):
    """The bridge on THE bench of the relay (P9; correction of the review: ``store_identity_mismatch`` through the
    fault proxy). ``ssh_bridge.verify`` (real port state, listener inspection, both ``/health`` probes and the identity
    read of ``relay.start_upstream(journal=False)``) through the proxy reads A's store, accepts it pinned; ssh then
    reconnects elsewhere (rule ``switch`` on the store probe of the pinned verify) and the same pinned verify refuses
    B. Only reads crossed the tunnel (``/health``, initialize, the store probe): no tool call, no preflight, no journal,
    nothing written in either store. A second proxy on another port violates D13: ``host_rejected`` at the
    unauthenticated probe, the token never sent."""
    from memory_os_v4.ops import ssh_bridge

    def verify(settings, **kwargs):                       # the report of ``bridge verify`` (main's conversion)
        try:
            return ssh_bridge.verify(settings, **kwargs)
        except ssh_bridge.BridgeRefused as refused:
            return refused.result()

    store_a, store_b = case.bench.store_id("A"), case.bench.store_id("B")
    code, report = verify(case.settings)
    assert (code, report["code"], report["identity"]["store_instance_id"]) == (0, "bridge_verified", store_a)
    assert report["identity"]["pinned"] is False and report["guard"] == {"unauthenticated": 401, "host_accepted": True}
    case.proxy.add(tfp.Rule("elsewhere", "switch", kind="probe", target="B"))
    code, report = verify(case.settings, expected=store_a)
    assert (code, report["code"], report["identity"]["pinned"]) == (0, "bridge_verified", True)
    case.proxy.wait(logged("switch", target="B"), BOUND_S)
    code, report = verify(case.settings, expected=store_a)
    assert (code, report["code"], report["step"]) == (1, "store_identity_mismatch", "identity")
    assert report["identity"] == {"store_instance_id": store_b, "expected": store_a}
    assert case.proxy.fired("elsewhere") == 1
    assert case.proxy.forwarded(kind="call") == case.proxy.forwarded(kind="preflight") == 0
    assert [event["kind"] for event in case.proxy.select("forward", upstream="B") if event["kind"] == "probe"] == [
        "probe"]
    assert not case.journal.exists()
    assert (case.counts("A")["store_instance_id"], case.counts("B")["store_instance_id"]) == (store_a, store_b)
    with tfp.FaultProxy({"A": case.bench.servers["A"].port}, "A") as other:     # violates D13: P2 != authority P
        other.add(tfp.Rule("host", "witness", kind="other"))
        code, report = verify(replace(case.settings, url=other.url))
        assert (code, report["code"], report["step"]) == (1, "host_rejected", "probe")
        assert report["hint"] == ssh_bridge.HOST_HINT and report["error"].endswith(ssh_bridge.NOT_SENT)
        assert other.fired("host") == 1 and other.rule("host").seen[0]["status"] == 421
        assert other.forwarded() == 1 and other.errors == []



# ====== cr2 (pre-review r2, owner-annulation-1): a server request slipped into an answer, the POST of its answer held
# The relay's own ``ClientSession`` answers a server ``ping`` through the transport's ``post_writer``, which POSTs that
# answer INLINE: an upstream that slips a ``ping`` into an answer, then holds the POST of the client's answer, holds
# the hand-over of every later message (``mcp`` 1.30.0: outside the session's read timeout). The witnesses below run
# the REAL wiring (``relay.start_upstream``: owner, ``Relay``, ``DurableRelay``; ``admin_ui.Gateway`` for
# ``memory-os-admin ui``) over real HTTP against a scripted upstream, each bounded by the documented worst case of
# its request plus a margin (``anyio.fail_after``): without the bound of the hand-over a witness fails, never hangs.
PING_ID = "srv-ping-440"
PING_STORE = "0f" * 16
PING_TOOLS = ("memory_request_status", "memory_search", "memory_add_facts", "memory_status", "memory_list_items",
              "memory_forget")
# 4.5.0 (Lot 0): nothing is held at a connection (10 s, 0.5 s before); CALL 2 s (1 s before) also bounds the answers.
PING_TIMING = {"connect_timeout_s": "10", "control_timeout_s": "1", "call_timeout_s": "2", "reconnect_attempts": "2",
               "backoff_base_s": BASE, "backoff_max_s": CAP}
PING_OWNER_CLOSE_S = 1.0
# 4.5.0 (Lot 0): a blocking bound, never a measure (2 s before). What must not be repeated is COUNTED (the requests that
# reached the upstream); without the bound of the hand-over a wait lasts for ever.
PING_MARGIN_S = 30.0
EARLY_S = 0.01                  # float rounding only: an anyio deadline never fires before its time


class PingUpstream:
    """A memory server over streamable HTTP/1.1, scripted, in its own thread (asyncio), listening on an EPHEMERAL port
    of THE bench's guard (``tfp.ephemeral_socket``). Each answer closes its connection; no ``Mcp-Session-Id`` (so no
    ``GET`` stream and no closing ``DELETE``: leaving a connection is immediate). ``initialize`` (memory-os-v4),
    notifications 202, ``tools/list`` (``PING_TOOLS``), the store probe attested ``PING_STORE`` (``refused``: the
    numbers of the probes answered without ``l3-v2``), a preflight attested for the arguments it carries, any other
    tool answered at once ``{"ok": true, "tool": name}``. ``inject``: the ``(kind, number)`` of the messages whose
    answer comes as server-sent events, a ``ping`` (a server request) BEFORE the result; kinds ``probe``,
    ``preflight``, ``list`` or a tool name, numbered from 0 over the run. The POST of the client's answer to a ping
    (kind ``answer``) is held: its status line dripped one byte every ``every`` seconds, until the client goes away.
    ``record``: the kind of every POST, in order.

    cr2-complement (adversarial review of cr2-fix), all off by default: ``slow``, the ``(kind, number)`` answered only
    after ``delay`` seconds (a wait bounded by the client going away); ``catalog``, the tool names ``tools/list``
    answers (default ``PING_TOOLS``); ``hold``, the ``(kind, number)`` never answered (until the client goes away);
    ``coded``, the ``(kind, number)`` answered ``Content-Encoding: gzip``; ``refusals``, the tool names answered
    ``{"ok": false, "code": "revision_conflict"}``, a receipt read (kind ``status``) then answered ``blocked``."""

    def __init__(self, *, inject=(), refused=(), every=0.05, delay=0.0, slow=(), catalog=None, hold=(), coded=(),
                 refusals=()) -> None:
        import asyncio

        self.inject, self.refused, self.every = set(inject), set(refused), every
        self.delay, self.slow, self.hold, self.coded = delay, set(slow), set(hold), set(coded)
        self.catalog = PING_TOOLS if catalog is None else tuple(catalog)
        self.refusals = frozenset(refusals)
        self.record: list = []
        self.numbers: dict = {}
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="ping-upstream-440", daemon=True)
        sock = tfp.ephemeral_socket("ping upstream")
        self.port = sock.getsockname()[1]
        self.url = f"http://{tfp.LOOPBACK}:{self.port}/mcp/"
        self.thread.start()
        self.server = asyncio.run_coroutine_threadsafe(self._start(sock), self.loop).result(BOUND_S)

    async def _start(self, sock):
        import asyncio

        return await asyncio.start_server(self._handle, sock=sock)

    def kinds(self, kind: str) -> int:
        return self.record.count(kind)

    @staticmethod
    def _kind(message: dict) -> str:
        method = message.get("method")
        if method is None:
            return "answer"                                   # the client's answer to a server request
        if "id" not in message:
            return "notification"
        if method == "tools/call":
            params = message.get("params") or {}
            name, arguments = params.get("name"), params.get("arguments") or {}
            if name == relay.PROBE_TOOL:
                # cr2-complement: a receipt read (``DurableRelay._status``) names its operation too, without arguments
                if not arguments:
                    return "probe"
                return "preflight" if "operation" in arguments and "arguments" in arguments else "status"
            return name
        return {"initialize": "initialize", "tools/list": "list"}.get(method, method)

    def _result(self, message: dict, kind: str, number: int):
        from memory_os_v4 import __version__
        from memory_os_v4.idempotency import raw_args_sha256

        params = message.get("params") or {}
        if kind == "initialize":
            return {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                    "serverInfo": {"name": "memory-os-v4", "version": __version__}}
        if kind == "list":
            return {"tools": [{"name": name, "inputSchema": {"type": "object"}} for name in self.catalog]}
        if kind == "probe":
            data = {"ok": True, "contract": "l3-v1" if number in self.refused else "l3-v2", "replay_permitted": False,
                    "store_instance_id": PING_STORE}
        elif kind == "preflight":
            arguments = params["arguments"]
            data = {"ok": True, "contract": "l3-v2", "store_instance_id": PING_STORE, "replay_permitted": False,
                    "raw_args_sha256": raw_args_sha256(arguments["arguments"]), "scope": "project:ping",
                    "operation": arguments["operation"]}
        elif kind == "status" and self.refusals:
            arguments = params["arguments"]
            data = {"ok": True, "contract": "l3-v2", "store_instance_id": PING_STORE, "replay_permitted": False,
                    "request_id": arguments.get("request_id"), "status": "blocked"}
        elif kind in self.refusals:
            data = {"ok": False, "code": "revision_conflict"}
        else:
            data = {"ok": True, "tool": kind}
        return {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data, "isError": False}

    async def _handle(self, reader, writer):
        import asyncio

        try:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = await reader.read(65536)
                if not chunk:
                    return
                head += chunk
            raw, _, body = head.partition(b"\r\n\r\n")
            lines = raw.split(b"\r\n")
            fields = {name.strip().lower(): value.strip()
                      for name, _, value in (line.partition(b":") for line in lines[1:])}
            while len(body) < int(fields.get(b"content-length", b"0")):
                more = await reader.read(65536)
                if not more:
                    return
                body += more
            if lines[0].split(b" ")[0] != b"POST":
                writer.write(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            message = json.loads(body)
            kind = self._kind(message)
            number = self.numbers[kind] = self.numbers.get(kind, -1) + 1
            self.record.append(kind)
            if kind == "answer":                              # held: the status line dripped until the client leaves
                for byte in b"HTTP/1.1 202 Accepted\r\nX-Hold: " + b"a" * 100000:
                    try:
                        if not await asyncio.wait_for(reader.read(1), self.every):
                            return
                    except asyncio.TimeoutError:
                        writer.write(bytes([byte]))
                        await writer.drain()
                return
            if kind == "notification":
                writer.write(b"HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            if (kind, number) in self.hold:                   # never answered: until the client goes away
                while await reader.read(1):
                    pass
                return
            if (kind, number) in self.slow:                   # answered after ``delay``, unless the client leaves
                try:
                    if not await asyncio.wait_for(reader.read(1), self.delay):
                        return
                except asyncio.TimeoutError:
                    pass
            answer = {"jsonrpc": "2.0", "id": message["id"], "result": self._result(message, kind, number)}
            if (kind, number) in self.coded:
                import gzip

                data = gzip.compress(json.dumps(answer).encode())
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Encoding: gzip\r\n"
                             b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(data) + data)
            elif (kind, number) in self.inject:
                ping = {"jsonrpc": "2.0", "id": PING_ID, "method": "ping"}
                events = b"".join(b"event: message\r\ndata: " + json.dumps(item).encode() + b"\r\n\r\n"
                                  for item in (ping, answer))
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
                             + events)
            else:
                data = json.dumps(answer).encode()
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n"
                             b"Connection: close\r\n\r\n" % len(data) + data)
            await writer.drain()
        except (ConnectionError, ValueError, KeyError):
            pass
        finally:
            writer.close()

    def close(self) -> None:
        import asyncio

        async def stop():
            self.server.close()
            tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            asyncio.run_coroutine_threadsafe(stop(), self.loop).result(BOUND_S)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(BOUND_S)
            if not self.thread.is_alive():
                self.loop.close()


@dataclass
class PingWorld:
    timing: RelayTiming
    journal: Path
    start: object

    def set_call(self, monkeypatch, seconds: float) -> float:
        """``CALL_TIMEOUT_S`` of one test, in the relay and in the bounds below."""
        self.timing = replace(self.timing, call_timeout_s=seconds)
        monkeypatch.setattr(relay, "CALL_TIMEOUT_S", seconds)
        return seconds

    def request_bound(self) -> float:
        """The documented worst case of ONE request on a verified session: its hand-over, then its answer (2 x
        ``CALL_TIMEOUT_S``)."""
        return 2 * self.timing.call_timeout_s

    def read_bound(self, sequences: int = 1) -> float:
        """A read whose hand-over is held: the hand-over (``CALL_TIMEOUT_S``), the exit (``OWNER_CLOSE_S``), then the
        replay: ``sequences`` bounded sequences (each attempt: initialize, the connection probe under
        ``CALL_TIMEOUT_S``, its exit; the pauses at most their caps), then the replayed request (hand-over and
        answer)."""
        timing = self.timing
        attempt = timing.connect_timeout_s + timing.call_timeout_s + PING_OWNER_CLOSE_S
        pauses = sum(relay.backoff_delays(timing.reconnect_attempts, timing.backoff_base_s, timing.backoff_max_s,
                                          [1.0] * (timing.reconnect_attempts - 1)))
        sequence = timing.reconnect_attempts * attempt + pauses
        return timing.call_timeout_s + PING_OWNER_CLOSE_S + sequences * sequence + self.request_bound()


@pytest.fixture
def ping_world(tmp_path, monkeypatch):
    """A throwaway relay environment (token, ops directory, journal; the upstream's EPHEMERAL URL, through
    ``tfp.guard_env``) and the short timing of ``PING_TIMING`` from the six variables (``RelayTiming.from_env``),
    ``OWNER_CLOSE_S`` lowered to ``PING_OWNER_CLOSE_S``, the jitter fixed; ``start(**script)`` starts a
    ``PingUpstream`` and returns it with the settings that point to it. Every upstream is closed after the test."""
    from memory_os_v4.ops.auth import create_token

    token = tmp_path / "token"
    create_token(token)
    journal = tmp_path / "journal"
    timing = RelayTiming.from_env({VARIABLES[key]: value for key, value in PING_TIMING.items()})
    for attribute, constant in CONSTANTS.items():
        monkeypatch.setattr(relay, constant, getattr(timing, attribute))
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", PING_OWNER_CLOSE_S)
    monkeypatch.setattr(relay, "_jitter", lambda: DRAW)
    upstreams = []

    def start(**script):
        upstream = PingUpstream(**script)
        upstreams.append(upstream)
        env = {"MEMORY_V4_URL": upstream.url, "MEMORY_V4_TOKEN_FILE": str(token),
               "MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), "MEMORY_V4_RELAY_JOURNAL_DIR": str(journal),
               "MEMORY_V4_CLIENT_ID": LABEL}
        tfp.guard_env(env, "in-process relay")
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        settings = OpsSettings(url=upstream.url, token_file=token, store_dir=tmp_path / "store",
                               backup_dir=tmp_path / "backup", backup_key=tmp_path / "backup.key",
                               ops_dir=tmp_path / "ops", service_label=None)
        return upstream, settings

    yield PingWorld(timing, journal, start)
    for upstream in upstreams:
        upstream.close()


@contextlib.asynccontextmanager
async def ping_connected(settings: OpsSettings, **wiring):
    """``relay.start_upstream`` (the product's wiring), closed as ``serve`` closes it."""
    async with anyio.create_task_group() as group:
        relay_, durable, state, init = await relay.start_upstream(settings, group, **wiring)
        try:
            assert not isinstance(init, BaseException), init
            yield Upstream(relay_, durable, state, init)
        finally:
            if durable is not None:
                durable.close()
            if relay_ is not None:
                await relay_.aclose()
            group.cancel_scope.cancel()


def ping_run(limit: float, scenario, *args):
    """One scenario in a fresh event loop, bounded by ``limit`` plus ``PING_MARGIN_S``: past it the test fails."""
    async def bounded():
        with anyio.fail_after(limit + PING_MARGIN_S):
            return await scenario(*args)
    return anyio.run(bounded)


def test_posix_a_read_after_a_probe_whose_answer_carried_a_ping_is_answered_within_its_bound(ping_world):
    """(1) The probe before a read carries a ``ping`` in its answer and the POST of the client's answer is held: the
    read's hand-over ends at ``CALL_TIMEOUT_S`` (``call_timeout``: the session is lost, the owner leaves it), the
    read is replayed ONCE on a new connection and served there, within the documented bound (the hand-over, the exit,
    one bounded sequence, the replayed request); the read reached the upstream once (never on the held session)."""
    upstream, settings = ping_world.start(inject={("probe", 1)})      # probe 0: the connection; 1: before the read
    limit = ping_world.read_bound()

    async def scenario():
        async with ping_connected(settings, client_label=LABEL) as up:
            started = time.monotonic()
            answered = await up.relay.submit(lambda session: session.call_tool("memory_search", {"query": "q"}),
                                             replay=True)
            elapsed = time.monotonic() - started
            assert answered.structuredContent == {"ok": True, "tool": "memory_search"}
            assert up.relay.last_error is None and up.state.store_instance_id == PING_STORE
            return elapsed

    elapsed = ping_run(limit, scenario)
    assert ping_world.timing.call_timeout_s - EARLY_S <= elapsed < limit + PING_MARGIN_S, (elapsed, limit)
    assert upstream.kinds("answer") == 1 and upstream.kinds("memory_search") == 1, upstream.record
    assert upstream.kinds("initialize") == 2, upstream.record                       # the replay reconnected once


@pytest.mark.parametrize("where", ["after-a-read", "in-the-preflight"])
def test_posix_a_journaled_mutation_behind_a_held_ping_answer_is_answered_within_its_bound_never_replayed(
        ping_world, where):
    """(2) A journaled mutation (``DurableRelay.call``: no probe before it, ``verify=False``). ``after-a-read``: the
    ``ping`` came in the answer of a read, served; the mutation's PREFLIGHT is then not handed over within
    ``CALL_TIMEOUT_S``: "No mutation sent on this attempt" (``preflight_unavailable``, ``mutation_sent`` false),
    nothing journaled, neither the preflight nor the mutation reached the upstream. ``in-the-preflight``: the ``ping``
    came in the preflight's answer (attested), the mutation was journaled ``prepared, sending`` and is then not handed
    over: "outcome uncertain" (a cancelled hand-over proves nothing), ``call_timeout``. Either way within the bound of
    one request and NEVER replayed: a read served afterwards (a new connection) leaves the mutation unsent."""
    rid = f"ping440-{where}"
    inject = {("memory_search", 0)} if where == "after-a-read" else {("preflight", 0)}
    upstream, settings = ping_world.start(inject=inject)
    arguments = {"project": "ping", "request_id": rid, "facts": [{"text": "Synthetic ping witness."}]}

    async def scenario():
        async with ping_connected(settings, client_label=LABEL) as up:
            if where == "after-a-read":
                served = await up.durable.call("memory_search", {"project": "ping", "query": "q"})
                assert served.structuredContent == {"ok": True, "tool": "memory_search"}
            started = time.monotonic()
            if where == "after-a-read":
                with pytest.raises(PreflightRefusal) as refused:
                    await up.durable.call("memory_add_facts", arguments)
                details = refused.value.details
                assert (details["code"], details["attempt_outcome"], details["mutation_sent"]) == (
                    "preflight_unavailable", "not_sent", False)
            else:
                with pytest.raises(RuntimeError, match="code=outcome_uncertain; outcome uncertain"):
                    await up.durable.call("memory_add_facts", arguments)
            elapsed = time.monotonic() - started
            assert up.relay.last_error == {"code": "call_timeout", "sent": True, "stage": "sent",
                                           "replay_permitted": False}
            after = await up.durable.call("memory_search", {"project": "ping", "query": "q"})   # a new connection
            assert after.structuredContent == {"ok": True, "tool": "memory_search"}
            return elapsed

    elapsed = ping_run(ping_world.request_bound(), scenario)
    assert ping_world.timing.call_timeout_s - EARLY_S <= elapsed < ping_world.request_bound() + PING_MARGIN_S, elapsed
    assert upstream.kinds("answer") == 1 and upstream.kinds("memory_add_facts") == 0, upstream.record
    if where == "after-a-read":
        assert upstream.kinds("preflight") == 0 and tfp.journal_states(ping_world.journal, rid) == []
    else:
        assert upstream.kinds("preflight") == 1
        assert tfp.journal_states(ping_world.journal, rid) == ["prepared", "sending"]


def test_posix_the_request_served_after_the_connection_probe_behind_a_held_ping_answer_is_answered_within_its_bound(
        ping_world):
    """(3) The request served right after the probe of its own connection (no second probe): a first read is
    refused by its probe (answered without ``l3-v2``: "nothing was sent", the connection left), so the next read
    triggers a new connection whose probe passes but whose catalog read (the SDK's own ``tools/list``, which
    validates the probe's result) carries a ``ping`` whose answer is held; that read's hand-over then ends at
    ``CALL_TIMEOUT_S``, it is replayed ONCE on a third connection and served, within the documented bound (two
    bounded sequences: the reconnection, then the replay)."""
    upstream, settings = ping_world.start(refused={1}, inject={("list", 1)})
    limit = ping_world.read_bound(sequences=2)

    async def scenario():
        async with ping_connected(settings, client_label=LABEL) as up:
            read = lambda session: session.call_tool("memory_search", {"query": "q"})   # noqa: E731
            with pytest.raises(RuntimeError, match="^identity_unverified: .*nothing was sent"):
                await up.relay.submit(read, replay=True)
            started = time.monotonic()
            answered = await up.relay.submit(read, replay=True)
            elapsed = time.monotonic() - started
            assert answered.structuredContent == {"ok": True, "tool": "memory_search"}
            return elapsed

    elapsed = ping_run(limit, scenario)
    assert ping_world.timing.call_timeout_s - EARLY_S <= elapsed < limit + PING_MARGIN_S, (elapsed, limit)
    assert upstream.kinds("answer") == 1 and upstream.kinds("memory_search") == 1, upstream.record
    assert upstream.kinds("initialize") == 3, upstream.record


def test_posix_memory_os_admin_ui_behind_a_held_ping_answer_answers_within_its_bound_and_sends_no_mutation(
        ping_world):
    """(4) ``memory-os-admin ui``: its wiring (``start_upstream`` with its journal label and its ``owner``), its
    catalog prefetch and its ``Gateway`` (``DurableRelay.call``, mutations by compare-and-set). The dashboard's read
    (``memory_list_items``) carries a ``ping`` whose answer is held: served; the page's ``memory_forget`` that follows
    is answered within the bound of one request as "No mutation sent on this attempt" (``preflight_unavailable``,
    ``mutation_sent`` false; the gateway returns it as an error result, never an exception): neither its preflight nor
    the mutation reached the upstream."""
    from memory_os_v4.ops import admin_ui

    upstream, settings = ping_world.start(inject={("memory_list_items", 0)})
    rid = "ping440-ui"

    async def scenario():
        async with ping_connected(settings, client_label=admin_ui.JOURNAL_LABEL, owner_task=admin_ui.owner) as up:
            catalog = relay.SessionToolCatalog()
            await catalog.prefetch(up.relay)
            gateway = admin_ui.Gateway(up.relay, up.durable, catalog)
            listed = await gateway.call_tool("memory_list_items", {"project": "ping"})
            assert listed["structuredContent"] == {"ok": True, "tool": "memory_list_items"}
            started = time.monotonic()
            forgot = await gateway.call_tool("memory_forget", {"item_id": "item-1", "expected_revision": 1,
                                                               "request_id": rid})
            return forgot, time.monotonic() - started

    forgot, elapsed = ping_run(ping_world.request_bound(), scenario)
    assert ping_world.timing.call_timeout_s - EARLY_S <= elapsed < ping_world.request_bound() + PING_MARGIN_S, elapsed
    assert forgot["isError"] is True
    assert (forgot["structuredContent"]["code"], forgot["structuredContent"]["mutation_sent"]) == (
        "preflight_unavailable", False)
    assert upstream.kinds("answer") == 1, upstream.record
    assert upstream.kinds("preflight") == 0 and upstream.kinds("memory_forget") == 0, upstream.record
    assert tfp.journal_states(ping_world.journal, rid) == []


# The chain witnesses: CALL_TIMEOUT_S, and the part of it each slow answer takes. 4.5.0 (Lot 0): 1.5 s and 3 s are left to
# each answer (0.2 s before), and the sum still exceeds 2 x CALL_TIMEOUT_S (3 x 0.7, 6 x 0.4).
CHAIN_CALL_S, READ_DELAY, MUTATION_DELAY = 5.0, 0.7, 0.4


def test_posix_one_read_chains_its_probe_its_call_and_the_catalog_read_that_validates_its_result(ping_world, monkeypatch):
    """Faille 1 (adversarial review of cr2-fix): ONE read on an established connection sends three upstream requests,
    each answered below its bound (``READ_DELAY`` of ``CALL_TIMEOUT_S``): the probe, the call, then the catalog read
    by which the SDK validates its result (``memory_search`` is missing from the session's catalog). The read is
    answered after more than 2 x ``CALL_TIMEOUT_S`` (the former "at most 600 s for one request" does not hold for a
    tool call) and within the documented bound of such a call: 5 x ``CALL_TIMEOUT_S`` (the probe bounded as a whole,
    then the call and the catalog read, each a hand-over and an answer)."""
    call = ping_world.set_call(monkeypatch, CHAIN_CALL_S)
    delay = READ_DELAY * call
    upstream, settings = ping_world.start(catalog=(relay.PROBE_TOOL,), delay=delay,
                                          slow={("probe", 1), ("memory_search", 0), ("list", 1)})
    limit = 5 * call

    async def scenario():
        async with ping_connected(settings, client_label=LABEL) as up:
            before = len(upstream.record)
            started = time.monotonic()
            answered = await up.durable.call("memory_search", {"project": "ping", "query": "q"})
            elapsed = time.monotonic() - started
            assert answered.structuredContent == {"ok": True, "tool": "memory_search"}
            assert up.relay.last_error is None
            return elapsed, upstream.record[before:]

    elapsed, sent = ping_run(limit, scenario)
    assert sent == ["probe", "memory_search", "list"], sent
    assert ping_world.request_bound() < 3 * delay - EARLY_S <= elapsed < limit + PING_MARGIN_S, (elapsed, limit)


def test_posix_a_refused_compare_and_set_mutation_chains_six_upstream_requests_within_its_documented_bound(ping_world,
                                                                                                     monkeypatch):
    """Faille 1: a journaled ``memory_forget`` (compare-and-set) whose answer is a refusal (``ok`` false), against an
    upstream that lists no tool: its preflight and the catalog read that validates it, the mutation and its catalog
    read, then the read of its receipt (``DurableRelay._status``) and its catalog read: six upstream requests, each
    answered below its bound. Answered (the refusal, journaled ``blocked``) after more than 2 x ``CALL_TIMEOUT_S``,
    within the documented 12 x ``CALL_TIMEOUT_S`` of such a mutation; never replayed (one mutation upstream)."""
    call = ping_world.set_call(monkeypatch, CHAIN_CALL_S)
    delay = MUTATION_DELAY * call
    slow = {("preflight", 0), ("list", 1), ("memory_forget", 0), ("list", 2), ("status", 0), ("list", 3)}
    upstream, settings = ping_world.start(catalog=(), delay=delay, slow=slow, refusals={"memory_forget"})
    rid = "ping440-chain-cas"
    limit = 12 * call

    async def scenario():
        async with ping_connected(settings, client_label=LABEL) as up:
            before = len(upstream.record)
            started = time.monotonic()
            answered = await up.durable.call("memory_forget", {"project": "ping", "item_id": "item-1",
                                                                "expected_revision": 1, "request_id": rid})
            elapsed = time.monotonic() - started
            assert answered.structuredContent == {"ok": False, "code": "revision_conflict"}
            return elapsed, upstream.record[before:]

    elapsed, sent = ping_run(limit, scenario)
    assert sent == ["preflight", "list", "memory_forget", "list", "status", "list"], sent
    assert ping_world.request_bound() < 6 * delay - EARLY_S <= elapsed < limit + PING_MARGIN_S, (elapsed, limit)
    assert tfp.journal_states(ping_world.journal, rid) == ["prepared", "sending", "blocked"]


PREFLIGHT_FAILURES = {
    # failure: (script, the code of the relay, at the bound, mutation reached the upstream)
    "preflight-answer-held": ({"hold": {("preflight", 0)}}, "call_timeout", True, False),
    "preflight-coded": ({"coded": {("preflight", 0)}}, "upstream_unavailable", False, False),
    "preflight-catalog-read-held": ({"catalog": (), "hold": {("list", 1)}}, "call_timeout", True, False),
    "mutation-answer-held": ({"hold": {("memory_add_facts", 0)}}, "call_timeout", True, True),
    "mutation-coded": ({"coded": {("memory_add_facts", 0)}}, "upstream_unavailable", False, True),
}


@pytest.mark.parametrize("failure", list(PREFLIGHT_FAILURES))
def test_posix_a_mutation_whose_preflight_failed_after_its_hand_over_was_not_sent(ping_world, failure):
    """Faille 2 (adversarial review of cr2-fix): a journaled mutation whose preflight was HANDED OVER and then failed
    (its answer held: ``call_timeout`` at ``CALL_TIMEOUT_S``; a coded answer: refused unread at once; the catalog read
    that validates it held) was NOT sent: "No mutation sent on this attempt" (``preflight_unavailable``,
    ``attempt_outcome`` not_sent, ``mutation_sent`` false), nothing journaled, the mutation never reached the
    upstream. Once the mutation itself was handed over (its answer held, or coded), the outcome is uncertain (journal
    ``prepared, sending``). Within the bound of one upstream request either way, never replayed: a read served
    afterwards (a new connection) leaves the mutation where it was."""
    script, code, at_bound, mutated = PREFLIGHT_FAILURES[failure]
    upstream, settings = ping_world.start(**script)
    rid = f"ping440-{failure}"
    arguments = {"project": "ping", "request_id": rid, "facts": [{"text": "Synthetic preflight witness."}]}
    call = ping_world.timing.call_timeout_s

    async def scenario():
        async with ping_connected(settings, client_label=LABEL) as up:
            started = time.monotonic()
            if mutated:
                with pytest.raises(RuntimeError, match="code=outcome_uncertain; outcome uncertain"):
                    await up.durable.call("memory_add_facts", arguments)
            else:
                with pytest.raises(PreflightRefusal) as refused:
                    await up.durable.call("memory_add_facts", arguments)
                details = refused.value.details
                assert (details["code"], details["attempt_outcome"], details["mutation_sent"], details["message"]) \
                    == ("preflight_unavailable", "not_sent", False, "No mutation sent on this attempt. Retry manually "
                        "only after readiness and any prior logical status are resolved.")
            elapsed = time.monotonic() - started
            assert up.relay.last_error == {"code": code, "sent": True, "stage": "sent", "replay_permitted": False}
            after = await up.durable.call("memory_search", {"project": "ping", "query": "q"})   # a new connection
            assert after.structuredContent == {"ok": True, "tool": "memory_search"}
            return elapsed

    elapsed = ping_run(ping_world.request_bound(), scenario)
    # A coded answer is refused unread: its code says so (``upstream_unavailable``, never ``call_timeout``).
    assert (call - EARLY_S if at_bound else 0) <= elapsed < ping_world.request_bound() + PING_MARGIN_S, elapsed
    assert upstream.kinds("preflight") == 1 and upstream.kinds("memory_add_facts") == int(mutated), upstream.record
    assert tfp.journal_states(ping_world.journal, rid) == (["prepared", "sending"] if mutated else [])


def test_posix_a_held_hand_over_absorbed_by_a_refused_compare_and_set_mutation_ends_the_connection(ping_world):
    """cr3 (C2, counter-verification of cr2-complement): a journaled ``memory_forget`` (compare-and-set) refused
    (``revision_conflict``) whose answer carries a ``ping``, the POST of the client's answer held. The read of its
    receipt (``DurableRelay._status``) is then not handed over within ``CALL_TIMEOUT_S`` (``_BoundedWrite``: 408) and
    ``DurableRelay`` absorbs that failure (``except Exception: pass``): the refusal is answered, journaled ``prepared,
    sending, blocked``. The owner leaves that connection all the same (``_Connection.stuck``), so the read that follows
    reconnects and is SERVED (before cr3: it waited ``CALL_TIMEOUT_S`` on the held transport, then failed
    ``identity_unverified``, "nothing was sent"). The receipt read never reached the upstream, the mutation reached it
    once (never replayed), the read once, on the new connection."""
    rid = "ping440-cas-held"
    upstream, settings = ping_world.start(inject={("memory_forget", 0)}, refusals={"memory_forget"})
    call = ping_world.timing.call_timeout_s
    limit = 12 * call + ping_world.read_bound()

    async def scenario():
        async with ping_connected(settings, client_label=LABEL) as up:
            started = time.monotonic()
            refused = await up.durable.call("memory_forget", {"project": "ping", "item_id": "item-1",
                                                               "expected_revision": 1, "request_id": rid})
            forgot = time.monotonic() - started
            assert refused.structuredContent == {"ok": False, "code": "revision_conflict"}
            served = await up.durable.call("memory_search", {"project": "ping", "query": "q"})
            assert served.structuredContent == {"ok": True, "tool": "memory_search"}
            assert up.relay.last_error is None and up.state.store_instance_id == PING_STORE
            return forgot

    forgot = ping_run(limit, scenario)
    assert call - EARLY_S <= forgot < 12 * call, forgot                    # the receipt's hand-over waited its bound
    assert tfp.journal_states(ping_world.journal, rid) == ["prepared", "sending", "blocked"]
    assert upstream.kinds("memory_forget") == 1 and upstream.kinds("status") == 0, upstream.record
    assert upstream.kinds("answer") == 1 and upstream.kinds("memory_search") == 1, upstream.record
    assert upstream.kinds("initialize") == 2, upstream.record                  # the read reconnected once
    assert upstream.record.index("memory_search") > upstream.record.index("initialize", 1), upstream.record


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
