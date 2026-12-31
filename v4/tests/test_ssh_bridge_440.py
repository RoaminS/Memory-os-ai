"""4.4.0, Lot 5 (contract Chantier 4; D13, D14; arbitrages P4, P6, P8, P10, P11): ``ops/ssh_bridge.py``, the module of
``memory-os-admin bridge prepare|verify`` (the CLI wiring is ``test_cli_bridge_440.py``).

What is proven here:

- ``prepare``: THE ssh command of the contract, exactly (``-N``, ``ExitOnForwardFailure=yes``, ``ServerAliveInterval``
  and ``ServerAliveCountMax``, one ``-L`` or ``-R`` between loopback addresses, the SAME port on both ends (D13), the
  destination last, nothing after it: no remote command, no token); a strict destination (never an option, a URL, a
  port, a path); the port range; ``-R`` on 8765 from macOS refused before anything is read (P11); a busy local port
  (``local_port_in_use``, the both-ends hint, the holder), a reverse tunnel without a local memory server; the default
  port read from ``MEMORY_V4_URL`` without touching it; the variables to set and the steps;
- ``verify``: fail-closed IN ORDER (each failing step stops every later one: the token file before any connection,
  the token never sent when the listener is public or another user's, or when the unauthenticated probe is not the
  memory server's guard); the mapping of the probe (``tunnel_down``, ``host_rejected``, ``tunnel_no_upstream``,
  ``tunnel_timeout``, ``foreign_service``) and of ``/health``; the identity rules (``upstream_not_memory_os``, the
  relay's codes, ``store_identity_mismatch``, the pin, the notices); the opaque expectation (``relay.valid_store_id``);
  the ``/proc/net/tcp`` parser and the listener verdicts (simulated texts), macOS not inspected (declared limit);
- no output holds the token or a finding of ``secret_guard``; ``relay_env`` and ``client_env`` within
  ``quickstart.RELAY_ENV``; Windows refused first (D14); settings and relay timing refused before anything (P3);
  a foreign exception reduced to its listed label (#234); the module runs no process, writes nothing, opens only
  ``/proc/net`` read-only (AST guard, E2);
- for real, on the loopback, with EPHEMERAL ports only (never 8765, never 8766): a real HTTP server of this tree
  (``server._build_http_app``, lexical engine, uvicorn on an already bound socket) behind a same-port forwarder that
  emulates ``ssh -L`` (``bridge_verified``, the identity of the engine, the pin, the store unchanged, no journal, the
  token nowhere in the outputs or logs), then the D13 refusal (421: no Authorization relayed), a tunnel without
  upstream, a bound port nobody listens on, a foreign HTTP service and a silent listener (the token never received),
  a wrong token, unsafe token files (zero connection), another store, the listener inspection of the platform, and
  ``prepare`` against a real local server;
- ONE deadline a ``/health`` probe (correction of the Codex review): a status line and headers, or a body (plain or
  chunked), dripped byte by byte below the per-operation bound, a connection accepted and mute, a port bound without
  listening: ``timeout`` within ``PROBE_TOTAL_BOUNDS`` bounds for both probes (each run in a thread joined with that
  bound plus a margin: without the deadline a test fails, never hangs); a ``verify`` against a dripping tunnel within
  its bound; the worst case the docs state is the sum of the bounds of the code;
- complement (adversarial review of cr1): the identity term of that worst case against a hostile memory server (its
  store probe and the ``DELETE`` of its session never end: the identity read ends at the wait of
  ``relay.start_upstream`` plus ``OWNER_CLOSE_S``, failed or verified; without that deadline a test fails); a chunk
  extension, a trailer field and endless ``100 Continue`` answers (whole or dripped) end ``timeout`` at the ONE
  deadline of a probe;
- cr2 (pre-review r2): a coded answer (``deflate, deflate``, ``BOMB_DECODED`` bytes decoded at most) is never read nor
  decoded, by the authenticated probe (``unrecognized``) or by the identity read (``upstream_unavailable``), within
  their bounds and with a traced memory far below the decoded size; a received value that carries the token back is
  refused and never printed (report, ``next``); no log record is emitted while the command runs;
- cr2-complement (adversarial review of cr2-fix): a received value that holds 16 consecutive characters of the token,
  case ignored (a copy cut by one character, prefixed, cut in two halves, upper-cased, a run inside other text), is
  refused as the whole copy is, and never printed; the declared limit (pieces of 15 characters) is pinned; the
  authenticated probe reads more than 64 KiB of a plain body and at most 64 KiB plus one read (128 KiB);
- cr3 (counter-verification of cr2-complement, C1): the run is 24 characters of the token IN ORDER, case ignored,
  whatever lies between them (a subsequence): a copy cut into pieces of 15 separated by a dot, a letter of the token's
  own alphabet, a space or a hyphen, or with a character inserted after each one, sent back as the store id (pinned or
  not), the server's version or the version of ``/health``, is refused before anything is printed, or never printed
  (``shown``: ``unknown``); the token can never be read back from any one received value of the report nor from
  ``next``; a store id the server
  creates (uuid4 hex) is never refused; the declared limit is now a copy reordered or encoded otherwise (pinned on a
  fixed fake token);
- cr3-complement (adversarial review of cr3-fix): the rest of the declared limit, pinned on the same fixed fake token:
  each received value is checked alone (two halves of 22 and 21 characters, sent back as the store id and the
  server's version, are ``bridge_verified`` and read across the printed values), and a copy deprived of one character
  at a position that every window of 24 holds (19 to 23 for 43 characters) is not recognized.

D14 / P10 (MA11): every test of the bridge is POSIX (``test_posix_*``); the native refusal on Windows is
``test_cli_bridge_440.py::test_windows_bridge_is_refused_natively``. The tests of the other system are removed at the
end of the module (never skipped), so this module collects nothing on Windows. LEXICAL module (``Config.lexical``), no
marker, no skip, no sleep: every wait is bounded by an event or a timeout. Every test runs with HOME, the store, ops
and backup directories, the token file and an ephemeral ``MEMORY_V4_URL`` below its ``tmp_path`` (autouse
``isolated``); the relay timing of the process is restored after each test. Independent of the time zone (no instant
in any output).
"""
from __future__ import annotations

import argparse
import ast
import asyncio
import contextlib
from dataclasses import replace
import inspect
import itertools
import json
import logging
import os
from pathlib import Path
import re
import shlex
import socket
import sqlite3
import sys
import threading
import time
import tracemalloc
import uuid
import zlib

import pytest

import tcp_fault_proxy_440 as tfp
import ui_client_440 as ui
from memory_os_v4 import Config, MemoryV4, __version__, _winfs, secret_guard, server
from memory_os_v4.ops import auth, quickstart, relay, service
from memory_os_v4.ops import client_fragments as cf
from memory_os_v4.ops import ssh_bridge as sb
from memory_os_v4.ops.auth import SecretFileError
from memory_os_v4.ops.settings import URL_RULE, OpsSettings, RelayTiming

WINDOWS = os.name == "nt"
SOURCE = Path(sb.__file__)
BRIDGE_DOC = Path(__file__).resolve().parents[1] / "docs" / "SSH_BRIDGE_v1.md"
OPERATIONS = Path(__file__).resolve().parents[1] / "docs" / "OPERATIONS.md"
STORE = "0f" * 16                                   # an opaque store id of the seams (uuid4 hex form)
FORWARD = ["ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15", "-o",
           "ServerAliveCountMax=3"]
MARK = "BRIDGE440-" + "witness-" + "c0de"             # planted in values that must never be echoed


# ------------------------------------------------------------------------------------------------------ fixtures
@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Throwaway HOME, store, ops and backup directories, a token file (0600, created by the product) and an
    ephemeral URL (never 8765); the relay timing of this process restored after the test (``main`` configures it)."""
    home = tmp_path / "home"
    home.mkdir()
    for name in [name for name in os.environ if name.startswith("MEMORY_V4_")]:
        monkeypatch.delenv(name)
    token = tmp_path / "cfg" / "http.token"
    auth.create_token(token)
    values = {"HOME": home, "USERPROFILE": home, "MEMORY_V4_DIR": tmp_path / "store",
              "MEMORY_V4_OPS_DIR": tmp_path / "ops", "MEMORY_V4_BACKUP_DIR": tmp_path / "backups",
              "MEMORY_V4_BACKUP_KEY": tmp_path / "cfg" / "backup.key", "MEMORY_V4_TOKEN_FILE": token,
              "MEMORY_V4_URL": f"http://127.0.0.1:{ui.free_port()}/mcp/"}
    for name, value in values.items():
        monkeypatch.setenv(name, str(value))
    ui.assert_not_production(dict(os.environ))
    saved = relay.current_timing()
    settings = OpsSettings.from_env()
    for directory in (settings.store_dir, settings.ops_dir, settings.token_file, Path.home()):
        assert Path(directory).is_relative_to(tmp_path), directory
    yield settings
    relay.configure(saved)


@pytest.fixture
def no_network(monkeypatch):
    """Any outgoing connection fails the test (the seams answer instead)."""
    def refuse(*args, **kwargs):
        raise AssertionError("a connection was attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def verify_args(expected=None) -> argparse.Namespace:
    return argparse.Namespace(cmd="bridge", bridge_cmd="verify", expect_store_instance_id=expected)


def prepare_args(dest="vps", server_on="remote", port=None) -> argparse.Namespace:
    return argparse.Namespace(cmd="bridge", bridge_cmd="prepare", ssh=dest, server_on=server_on, port=port)


def recorder(calls: list, name: str, value):
    def seam(*args, **kwargs):
        calls.append(name)
        if isinstance(value, BaseException):
            raise value
        return value
    return seam


def verify_seams(calls: list, *, token="t" * 43, state="listening", listener=None, probe="guard", health=None,
                 identity=None) -> dict:
    """Every step of ``verify`` as a recorded fake (``calls``: the steps reached, in order)."""
    listener = {"inspected": True, "verdict": "ok", "listeners": []} if listener is None else listener
    health = {"outcome": "ok", "version": __version__, "engine_loaded": True} if health is None else health
    identity = ("ok", relay.UpstreamIdentity("memory-os-v4", __version__, STORE)) if identity is None else identity
    return {"token_reader": recorder(calls, "token", token), "port_state": recorder(calls, "port_state", state),
            "listeners": recorder(calls, "listeners", listener), "probe": recorder(calls, "probe", probe),
            "health": recorder(calls, "health", health), "identity": recorder(calls, "identity", identity)}


def tree(root: Path) -> dict:
    """Every entry below ``root`` (a directory as None, a file as its bytes); {} when it does not exist."""
    if not root.exists():
        return {}
    return {path.relative_to(root).as_posix(): (None if path.is_dir() else path.read_bytes())
            for path in sorted(root.rglob("*"))}


def codes(report: dict) -> list:
    return [notice["code"] for notice in report.get("notices", [])]


# ---------------------------------------------------------------------------- real loopback servers (POSIX tests)
def bound(*, listen=True) -> tuple[socket.socket, int]:
    """A socket bound on an EPHEMERAL loopback port, listening or not: THE guard of the bench
    (``tcp_fault_proxy_440.ephemeral_socket``: never a port of ``FORBIDDEN_PORTS``, a bounded number of draws)."""
    sock = tfp.ephemeral_socket("bridge test")
    if listen:
        sock.listen(16)
    return sock, sock.getsockname()[1]


class Servers:
    """One asyncio event loop in a daemon thread: the test's servers (uvicorn, TCP helpers), stopped by ``close``."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="bridge-servers-440", daemon=True)
        self.thread.start()
        self.servers = []

    def call(self, coroutine, timeout=60):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def submit(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def tcp(self, sock: socket.socket, handler) -> None:
        async def start():
            self.servers.append(await asyncio.start_server(handler, sock=sock))
        self.call(start())

    def close(self) -> None:
        async def stop():
            for item in self.servers:
                item.close()
            tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            self.call(stop())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(60)
            if not self.thread.is_alive():
                self.loop.close()


async def _read_request(reader) -> bytes:
    """The bytes of one HTTP request head (or whatever came before EOF)."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = await reader.read(65536)
        if not chunk:
            break
        data += chunk
    return data


def closing(record: list):
    """Accepts, reads the request, closes without an answer (a tunnel whose other end has no server)."""
    async def handler(reader, writer):
        record.append(await _read_request(reader))
        writer.close()
    return handler


def silent(record: list):
    """Accepts and never answers (until the client gives up)."""
    async def handler(reader, writer):
        record.append(await _read_request(reader))
        while await reader.read(65536):
            pass
        writer.close()
    return handler


def foreign_http(record: list):
    """Another HTTP service: answers 200 to anything (its received headers recorded)."""
    async def handler(reader, writer):
        record.append(await _read_request(reader))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n"
                     b"Connection: close\r\n\r\n{}")
        with contextlib.suppress(ConnectionError):
            await writer.drain()
        writer.close()
    return handler


def dripping(head: bytes, total: int, every: float, record: list):
    """Answers ``head`` at once, then drips its body one byte every ``every`` seconds (``total`` bytes), until the client
    goes away (an EOF ends the wait at once); records the request head, then the number of body bytes sent."""
    async def handler(reader, writer):
        record.append(await _read_request(reader))
        sent = 0
        try:
            writer.write(head)
            await writer.drain()
            while sent < total:
                try:
                    if not await asyncio.wait_for(reader.read(1), every):
                        break                                  # the client closed its connection
                except asyncio.TimeoutError:
                    writer.write(b"x")
                    await writer.drain()
                    sent += 1
        except ConnectionError:
            pass
        finally:
            record.append(sent)
            writer.close()
    return handler


GUARD_HEAD = b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Bearer\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
GUARD_DRIP = b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Bearer\r\nX-Drip: "     # then "a" for ever
HEALTH_DRIP = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Drip: "
CHUNKED_HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"


def trickle(at_once: bytes, prefix: bytes, pattern: bytes, every: float, record: list, *, guard_first=False,
            whole=False):
    """Answers ``at_once``, then drips ``prefix`` and ``pattern`` repeated for ever, ONE byte every ``every`` seconds
    (each byte within any per-operation bound): from the status line on (``at_once`` empty, an endless header line:
    h11 refuses a head only past 100 KiB, hours away) or a chunked body. Until the client goes away (an EOF ends the
    wait at once). Records the request line and whether the request carried an Authorization header (never its
    value). ``guard_first``: a request WITHOUT Authorization is answered the guard's 401 at once (only the
    authenticated ``/health`` drips). ``whole``: ``prefix`` then each ``pattern`` sent WHOLE every ``every`` seconds
    (an informational answer repeated), not byte by byte."""
    async def handler(reader, writer):
        head = await _read_request(reader)
        authorized = b"\r\nauthorization:" in head.lower()
        record.append((head.split(b"\r\n", 1)[0], authorized))
        try:
            if guard_first and not authorized:
                writer.write(GUARD_HEAD)
                await writer.drain()
                return
            writer.write(at_once)
            await writer.drain()
            units = (itertools.chain([prefix] if prefix else [], itertools.repeat(pattern)) if whole
                     else (bytes([byte]) for byte in itertools.chain(prefix, itertools.cycle(pattern))))
            for unit in units:
                try:
                    if not await asyncio.wait_for(reader.read(1), every):
                        return                                 # the client closed its connection
                except asyncio.TimeoutError:
                    writer.write(unit)
                    await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()
    return handler


# 4.5.0 (Lot 0): a blocking bound, never a measure (2 s before: the pace of the machine could decide). A probe without its
# overall deadline drips for hours, so a wide margin still tells the two apart; the lower bounds stay exact.
MARGIN_S = 30.0
WIDE_T = 10.0        # 4.5.0 (Lot 0): the per-operation bound of a probe that must be ANSWERED (``PROBE_T``: one that is not)


def within(limit: float, function, *args, what="the overall deadline of the probe"):
    """``function(*args)`` in a daemon thread: ``(its result, its duration)``. The test FAILS, and never hangs, when it
    is still running after ``limit`` seconds (the join is the bound: no sleep); ``what``: the bound named then."""
    box = {}

    def run():
        started = time.monotonic()
        try:
            box["value"] = function(*args)
        except BaseException as exc:  # noqa: BLE001 - raised again in the test's thread
            box["error"] = exc
        box["elapsed"] = time.monotonic() - started

    thread = threading.Thread(target=run, name="bridge-deadline-440", daemon=True)
    thread.start()
    thread.join(limit)
    assert not thread.is_alive(), f"still running after {limit} s: {what} does not hold"
    if "error" in box:
        raise box["error"]
    return box["value"], box["elapsed"]


def all_within(limit: float, calls: dict) -> dict:
    """Every ``name: (function, *args)`` of ``calls`` at once, each in a daemon thread: ``{name: (its result, its
    duration)}``. The test FAILS, and never hangs, when one of them is still running ``limit`` seconds after they all
    started (the joins share that one bound: no sleep)."""
    boxes, threads = {}, {}
    for name, (function, *args) in calls.items():
        box = boxes[name] = {}

        def run(box=box, function=function, args=args):
            started = time.monotonic()
            try:
                box["value"] = function(*args)
            except BaseException as exc:  # noqa: BLE001 - raised again in the test's thread
                box["error"] = exc
            box["elapsed"] = time.monotonic() - started
        threads[name] = threading.Thread(target=run, name=f"bridge-deadline-440-{name}", daemon=True)
    end = time.monotonic() + limit
    for thread in threads.values():
        thread.start()
    for thread in threads.values():
        thread.join(max(0.0, end - time.monotonic()))
    late = sorted(name for name, thread in threads.items() if thread.is_alive())
    assert not late, f"still running after {limit} s: {late}: the overall deadline of the probe does not hold"
    for box in boxes.values():
        if "error" in box:
            raise box["error"]
    return {name: (box["value"], box["elapsed"]) for name, box in boxes.items()}


def bounds_s(timing: RelayTiming) -> dict:
    """The worst case of each network wait of ``prepare`` and ``verify``, in seconds, from the code's own constants:
    the port state (ONE connection attempt, the default bound of ``service.port_state``), a ``/health`` probe (ONE
    deadline: ``PROBE_TOTAL_BOUNDS`` times the control bound), the identity read (the wait of ``start_upstream``: the
    relay's startup bound plus ``STARTUP_MARGIN_S``; then ``OWNER_CLOSE_S`` for the owner to leave its connection).
    The token file and ``/proc/net`` are local reads."""
    port = inspect.signature(service.port_state).parameters["timeout"].default
    probe = sb.PROBE_TOTAL_BOUNDS * timing.control_timeout_s
    identity = timing.startup_bound_s() + relay.STARTUP_MARGIN_S + sb.OWNER_CLOSE_S
    return {"port_state": port, "probe": probe, "identity": identity, "prepare": port + probe,
            "verify": port + 2 * probe + identity}


def forwarder(target: int, record: list):
    """Emulates ``ssh -L 127.0.0.1:P:127.0.0.1:P``: each connection piped to 127.0.0.1:target (the client's bytes
    recorded)."""
    async def pipe(reader, writer, sink):
        try:
            while data := await reader.read(65536):
                if sink is not None:
                    sink.append(data)
                writer.write(data)
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()

    async def handler(reader, writer):
        try:
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", target)
        except OSError:
            writer.close()
            return
        await asyncio.gather(pipe(reader, up_writer, record), pipe(up_reader, writer, None))
    return handler


async def _serve_app(app, sock: socket.socket, started: threading.Event, holder: dict) -> None:
    import uvicorn

    class StartedServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            started.set()

    inner = app.app
    async with inner.router.lifespan_context(inner):
        holder["server"] = StartedServer(uvicorn.Config(app, lifespan="off", log_level="warning", access_log=False,
                                                         timeout_graceful_shutdown=2))
        await holder["server"].serve(sockets=[sock])


@contextlib.contextmanager
def memory_server(servers: Servers, monkeypatch, store_dir: Path, *, host_port: int, sock: socket.socket,
                  token_file: Path):
    """A real HTTP server of this tree for the authority ``127.0.0.1:host_port`` (its Host check), served on ``sock``
    (the same port, or another one behind a forwarder), lexical engine on ``store_dir``, token ``token_file``."""
    engine = MemoryV4(config=Config.lexical(data_dir=str(store_dir)))
    monkeypatch.setattr(server, "_engine", engine)
    try:
        with monkeypatch.context() as patch:   # read once by the application; the client keeps its own settings
            patch.setenv("MEMORY_V4_TOKEN_FILE", str(token_file))
            patch.setenv("MEMORY_V4_PROJECT", "bridge-440")
            patch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
            patch.setenv("MEMORY_V4_BUILD_COMMIT", "a" * 40)
            app = server._build_http_app("127.0.0.1", host_port)
        started, holder = threading.Event(), {}
        future = servers.submit(_serve_app(app, sock, started, holder))
        if not started.wait(60):
            future.result(5)
            raise AssertionError("the server did not start")
        try:
            yield engine
        finally:
            holder["server"].should_exit = True
            future.result(60)
    finally:
        engine.close()


def store_rows(store_dir: Path) -> dict:
    """Every row of every table of the SQLite store, read-only (the store unchanged by a verify)."""
    connection = sqlite3.connect(f"file:{store_dir / 'store.sqlite3'}?mode=ro", uri=True)
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {table: connection.execute(f'SELECT * FROM "{table}"').fetchall() for table in tables}
    finally:
        connection.close()


@pytest.fixture
def servers():
    owned = Servers()
    yield owned
    owned.close()


def point_at(monkeypatch, port: int) -> None:
    assert port not in ui.FORBIDDEN_PORTS and port not in tfp.FORBIDDEN_PORTS
    monkeypatch.setenv("MEMORY_V4_URL", f"http://127.0.0.1:{port}/mcp/")
    ui.assert_not_production(dict(os.environ))


# ------------------------------------------------------------------------------------------- prepare: the command
def test_posix_ssh_argv_forward_is_exact():
    argv = sb.ssh_argv("remote", 8765, "vps")
    assert argv == [*FORWARD, "-L", "127.0.0.1:8765:127.0.0.1:8765", "vps"]
    assert shlex.split(shlex.join(argv)) == argv and "'" not in shlex.join(argv)


def test_posix_ssh_argv_reverse_is_exact():
    argv = sb.ssh_argv("local", 8766, "romain@vps.example.org")
    assert argv == [*FORWARD, "-R", "127.0.0.1:8766:127.0.0.1:8766", "romain@vps.example.org"]


@pytest.mark.parametrize("port", [1024, 8765, 8766, 47123, 65535])
@pytest.mark.parametrize("server_on", ["remote", "local"])
def test_posix_same_port_at_both_ends_d13_and_nothing_else(server_on, port):
    """D13: the two numbers of the forwarding are equal; loopback on both ends; ``-N``; the destination is the LAST
    element (no remote command); 11 elements, no other option."""
    argv = sb.ssh_argv(server_on, port, "host-1")
    assert len(argv) == 11 and argv[:8] == FORWARD and argv[8] == {"remote": "-L", "local": "-R"}[server_on]
    listen_host, listen_port, target_host, target_port = argv[9].split(":")
    assert (listen_host, target_host) == ("127.0.0.1", "127.0.0.1") and listen_port == target_port == str(port)
    assert argv[-1] == "host-1" and argv.count("-N") == 1 and "-o" not in argv[8:]


@pytest.mark.parametrize("dest", ["vps", "romain@vps.example.org", "host-1", "10.0.0.5", "a" * 253,
                                  "u_1@h.example"])
def test_posix_destination_accepted(dest, isolated, no_network):
    calls = []
    code, report = sb.prepare(isolated, server_on="remote", destination=dest, port=47123,
                              port_state=recorder(calls, "port_state", "free"), probe=recorder(calls, "probe", "guard"))
    assert (code, report["code"], report["ssh_argv"][-1], calls) == (0, "bridge_prepared", dest, ["port_state"])


@pytest.mark.parametrize("dest", ["-oProxyCommand=x", "--", "-", "user@-x", "ssh://vps", "vps:22", "[::1]", "::1",
                                  "a b", "vps;id", "$(id)", "", "x" * 300, "user@", "@vps", "véps", "vps\n",
                                  "vps\nid", "vps/x", "u@@h", "\x00", "vps\t"])
def test_posix_destination_is_strict(dest, isolated, no_network):
    calls = []
    try:
        sb.prepare(isolated, server_on="remote", destination=dest, port=47123,
                   port_state=recorder(calls, "port_state", "free"))
    except sb.BridgeRefused as refused:
        code, report = refused.result()
    else:
        raise AssertionError(f"accepted: {dest!r}")
    assert (code, report["code"], calls) == (2, "invalid_destination", [])
    with pytest.raises(sb.BridgeRefused) as reference:
        sb.check_destination("vps:22")
    assert report["error"] == reference.value.message            # one fixed message: the value is never echoed


@pytest.mark.parametrize("port", [0, 80, 1023, 65536, -1, True, "8766", 8766.0])
def test_posix_port_range(port, isolated, no_network):
    calls = []
    with pytest.raises(sb.BridgeRefused) as caught:
        sb.prepare(isolated, server_on="remote", destination="vps", port=port,
                   port_state=recorder(calls, "port_state", "free"))
    assert caught.value.result()[0] == 2 and caught.value.code == "invalid_port" and calls == []
    for good in (1024, 8766, 65535):
        assert sb.prepare(isolated, server_on="remote", destination="vps", port=good,
                          port_state=lambda p: "free")[1]["port"] == good


def test_posix_reverse_on_8765_from_macos_is_refused_before_anything(isolated, monkeypatch, no_network):
    """P11: ``-R`` on 8765 from macOS would hand this machine's default (production) service to DEST: refused before
    the port is read or probed, whether the port comes from ``--port`` or from ``MEMORY_V4_URL``'s default."""
    calls = []
    seams = {"port_state": recorder(calls, "port_state", "listening"), "probe": recorder(calls, "probe", "guard")}
    with pytest.raises(sb.BridgeRefused) as caught:
        sb.prepare(isolated, server_on="local", destination="vps", port=8765, platform="darwin", **seams)
    code, report = caught.value.result()
    assert (code, report["code"], calls) == (2, "reverse_default_port_refused", [])
    assert "--port 8766" in report["error"] and "BOTH ends" in report["error"]
    monkeypatch.delenv("MEMORY_V4_URL")                        # the default URL: port 8765, never contacted
    code, report = sb.main(prepare_args(server_on="local"), platform="darwin", **seams)
    assert (code, report["code"], calls) == (2, "reverse_default_port_refused", [])
    # Not refused: macOS on another port, macOS in the forward direction on 8765, and the other systems.
    assert sb.prepare(isolated, server_on="local", destination="vps", port=8766, platform="darwin",
                      **seams)[1]["ssh_argv"][8:10] == ["-R", "127.0.0.1:8766:127.0.0.1:8766"]
    calls.clear()
    code, report = sb.prepare(isolated, server_on="remote", destination="vps", port=8765, platform="darwin",
                              port_state=recorder(calls, "port_state", "free"))
    assert (code, report["ssh_argv"][8], calls) == (0, "-L", ["port_state"])
    code, report = sb.prepare(isolated, server_on="local", destination="vps", port=8765, platform="linux", **seams)
    assert (code, report["direction"], report["ssh_argv"][8]) == (0, "reverse", "-R")


def test_posix_prepare_forward_refuses_a_busy_port_with_the_both_ends_hint(isolated, no_network):
    for answer, holder in (("guard", "memory_os"), ("other", "foreign"), ("host_refused", "foreign"),
                           ("timeout", "unknown"), ("closed", "unknown")):
        calls = []
        with pytest.raises(sb.BridgeRefused) as caught:
            sb.prepare(isolated, server_on="remote", destination="vps", port=8765,
                       port_state=recorder(calls, "port_state", "listening"), probe=recorder(calls, "probe", answer))
        code, report = caught.value.result()
        assert (code, report["code"], report["holder"], calls) == (1, "local_port_in_use", holder,
                                                                    ["port_state", "probe"])
        assert "--port 8766" in report["hint"] and "BOTH ends" in report["hint"] and "verify" in report["error"]
    with pytest.raises(sb.BridgeRefused) as caught:
        sb.prepare(isolated, server_on="remote", destination="vps", port=47123, port_state=lambda p: "listening",
                   probe=lambda p, t: "guard")
    assert "--port N" in caught.value.details["hint"] and "8766" not in caught.value.details["hint"]
    with pytest.raises(sb.BridgeRefused) as caught:
        sb.prepare(isolated, server_on="remote", destination="vps", port=47123, port_state=lambda p: "unknown")
    assert (caught.value.code, caught.value.rc) == ("port_state_unknown", 1)


def test_posix_prepare_reverse_requires_the_local_server(isolated, no_network):
    for state, answer, expected, reached in (("free", "guard", "local_server_absent", ["port_state"]),
                                             ("unknown", "guard", "port_state_unknown", ["port_state"]),
                                             ("listening", "other", "local_server_unrecognized",
                                              ["port_state", "probe"]),
                                             ("listening", "host_refused", "local_server_unrecognized",
                                              ["port_state", "probe"])):
        calls = []
        with pytest.raises(sb.BridgeRefused) as caught:
            sb.prepare(isolated, server_on="local", destination="vps", port=47123, platform="linux",
                       port_state=recorder(calls, "port_state", state), probe=recorder(calls, "probe", answer))
        assert (caught.value.code, caught.value.rc, calls) == (expected, 1, reached)
    code, report = sb.prepare(isolated, server_on="local", destination="vps", port=47123, platform="linux",
                              port_state=lambda p: "listening", probe=lambda p, t: "guard")
    assert (code, report["code"], report["direction"], report["ssh_argv"][8]) == (0, "bridge_prepared", "reverse",
                                                                                 "-R")
    assert report["tunnel_listens_on"] == {"machine": "vps", "address": "127.0.0.1:47123"}
    assert report["server_listens_on"] == {"machine": "this machine", "address": "127.0.0.1:47123"}
    assert report["client_machine"] == "vps"
    assert any("GatewayPorts no" in step and "AllowTcpForwarding" in step for step in report["steps"])


def test_posix_prepare_default_port_is_read_without_touching_it(isolated, monkeypatch, no_network):
    monkeypatch.delenv("MEMORY_V4_URL")
    seen = []
    code, report = sb.main(prepare_args(), port_state=lambda port: seen.append(port) or "free")
    assert (code, report["code"], report["port"], seen) == (0, "bridge_prepared", 8765, [8765])
    assert codes(report) == ["url_not_set"] and "BEFORE prepare" in report["notices"][0]["message"]


def test_posix_prepare_lists_the_variables_and_the_steps(isolated, monkeypatch, no_network):
    code, report = sb.main(prepare_args(dest="romain@vps.example.org", port=47124), port_state=lambda p: "free")
    assert code == 0 and report["client_env"] == {"MEMORY_V4_URL": "http://127.0.0.1:47124/mcp/"}
    assert set(report["client_env"]) <= quickstart.RELAY_ENV
    assert report["ssh_command"] == " ".join(report["ssh_argv"])
    assert codes(report) == ["url_differs"] and "MEMORY_V4_URL=http://127.0.0.1:47124/mcp/" in json.dumps(report)
    copy, server_step, start, client = report["steps"]
    assert "out of band" in copy and "0600" in copy and "prepare never reads the token" in copy
    assert ("sends it only to 127.0.0.1 on the port of MEMORY_V4_URL, once that port answered the unauthenticated "
            "probe as the guard does (whatever listens there; on macOS the listener is not inspected)") in copy
    assert ("it never prints it, except as received from a listener that sends it back in a form not recognized "
            "(SSH_BRIDGE_v1.md, section 2)") in copy
    assert "never reads, sends or prints the token" not in copy and "listener of the tunnel" not in copy
    assert "before any setup or token create" in copy and "file of its own" in copy
    assert "127.0.0.1:47124" in server_step and "same port number on both ends" in server_step
    assert report["ssh_command"] in start and "starts nothing" in start
    assert "MEMORY_V4_URL=http://127.0.0.1:47124/mcp/" in client and "MEMORY_V4_TOKEN_FILE" in client
    assert "bridge verify" in client and "snippet" in client and "never quickstart" in client
    monkeypatch.setenv("MEMORY_V4_URL", "http://127.0.0.1:47124/mcp/")
    assert codes(sb.main(prepare_args(dest="vps"), port_state=lambda p: "free")[1]) == []


def test_posix_outputs_hold_no_secret(isolated, no_network):
    token = auth.read_token(isolated.token_file)
    assert token and len(token) >= 43
    outputs = [sb.main(prepare_args(port=47125), port_state=lambda p: "free")[1],
               sb.main(prepare_args(server_on="local", port=47125), platform="linux",
                       port_state=lambda p: "listening", probe=lambda p, t: "guard")[1]]
    calls = []
    seams = {key: value for key, value in verify_seams(calls).items() if key != "token_reader"}
    received = []
    seams["health"] = lambda port, value, timeout: received.append(value) or {"outcome": "ok", "version": __version__,
                                                                              "engine_loaded": True}
    code, report = sb.main(verify_args(), fragment_keys=cf.KEYS, **seams)
    assert (code, report["code"], received) == (0, "bridge_verified", [token])   # the token went to /health only
    outputs.append(report)
    for output in outputs:
        text = json.dumps(output)
        assert token not in text and token[:16] not in text and "Bearer" not in text
        assert secret_guard.DEFAULT.scan_text(text) == [], output["code"]
    assert set(report["relay_env"]) <= quickstart.RELAY_ENV
    assert report["relay_env"] == {"MEMORY_V4_URL": isolated.url, "MEMORY_V4_TOKEN_FILE": str(isolated.token_file)}
    assert report["token_file"] == {"path": str(isolated.token_file), "checked": "regular, this user, 0600, one link"}


# ------------------------------------------------------------------------------------------------ verify: order
FAIL_CLOSED = [
    # (change of one seam, expected code, the steps reached)
    ({"token": None}, "token_missing", ["token"]),
    ({"token": SecretFileError("unsafe")}, "token_invalid", ["token"]),
    ({"state": "free"}, "tunnel_down", ["token", "port_state"]),
    ({"state": "unknown"}, "port_state_unknown", ["token", "port_state"]),
    ({"listener": {"inspected": True, "verdict": "public"}}, "listener_public", ["token", "port_state", "listeners"]),
    ({"listener": {"inspected": True, "verdict": "foreign_owner"}}, "listener_foreign_owner",
     ["token", "port_state", "listeners"]),
    ({"listener": {"inspected": True, "verdict": "unknown"}}, "listener_unknown", ["token", "port_state", "listeners"]),
    ({"listener": {"inspected": True, "verdict": "MARK"}}, "listener_unknown", ["token", "port_state", "listeners"]),
    ({"probe": "refused"}, "tunnel_down", ["token", "port_state", "listeners", "probe"]),
    ({"probe": "host_refused"}, "host_rejected", ["token", "port_state", "listeners", "probe"]),
    ({"probe": "closed"}, "tunnel_no_upstream", ["token", "port_state", "listeners", "probe"]),
    ({"probe": "timeout"}, "tunnel_timeout", ["token", "port_state", "listeners", "probe"]),
    ({"probe": "other"}, "foreign_service", ["token", "port_state", "listeners", "probe"]),
    ({"probe": "MARK"}, "foreign_service", ["token", "port_state", "listeners", "probe"]),
    ({"health": {"outcome": "rejected"}}, "authentication_rejected",
     ["token", "port_state", "listeners", "probe", "health"]),
    ({"health": {"outcome": "unrecognized"}}, "health_unrecognized",
     ["token", "port_state", "listeners", "probe", "health"]),
    ({"health": {"outcome": "other"}}, "health_unrecognized", ["token", "port_state", "listeners", "probe", "health"]),
    ({"health": {"outcome": "closed"}}, "tunnel_no_upstream", ["token", "port_state", "listeners", "probe", "health"]),
    ({"health": {"outcome": "timeout"}}, "tunnel_timeout", ["token", "port_state", "listeners", "probe", "health"]),
    ({"health": {"outcome": "host_refused"}}, "host_rejected",
     ["token", "port_state", "listeners", "probe", "health"]),
    ({"identity": ("failed", "identity_unverified")}, "identity_unverified",
     ["token", "port_state", "listeners", "probe", "health", "identity"]),
    ({"identity": ("failed", "connect_timeout")}, "connect_timeout",
     ["token", "port_state", "listeners", "probe", "health", "identity"]),
    ({"identity": ("failed", "authentication_rejected")}, "authentication_rejected",
     ["token", "port_state", "listeners", "probe", "health", "identity"]),
    ({"identity": ("failed", "MARK")}, "upstream_unavailable",
     ["token", "port_state", "listeners", "probe", "health", "identity"]),
    ({"identity": ("ok", relay.UpstreamIdentity("other-mcp", "1", STORE))}, "upstream_not_memory_os",
     ["token", "port_state", "listeners", "probe", "health", "identity"]),
    ({"identity": ("ok", None)}, "upstream_not_memory_os",
     ["token", "port_state", "listeners", "probe", "health", "identity"]),
    ({"identity": ("ok", relay.UpstreamIdentity("memory-os-v4", __version__, None))}, "identity_unverified",
     ["token", "port_state", "listeners", "probe", "health", "identity"]),
]


@pytest.mark.parametrize("change,expected,reached", FAIL_CLOSED, ids=[case[1] + f"-{i}" for i, case in
                                                                    enumerate(FAIL_CLOSED)])
def test_posix_verify_is_fail_closed_in_order(change, expected, reached, isolated, no_network):
    calls = []
    code, report = sb.main(verify_args(), fragment_keys=cf.KEYS, **verify_seams(calls, **change))
    assert (code, report["ok"], report["code"], calls) == (1, False, expected, reached)
    assert expected in sb.CODES and report["error"] and "MARK" not in json.dumps(report)
    if "health" not in reached:                                 # the token was never sent: said so
        assert "health" not in calls and "identity" not in calls
    if reached[-1] in ("listeners", "probe"):
        assert "the token was not sent" in report["error"]
    if expected == "host_rejected":
        assert "SAME port number on both ends" in report["hint"] and "--port 8766" in report["hint"]


def test_posix_verify_arguments_and_url_come_before_the_token(isolated, monkeypatch, no_network):
    for value in ("", "x" * 201, "a\x00b", "a b", "a\x7fb", "a​b"):
        calls = []
        code, report = sb.main(verify_args(value), **verify_seams(calls))
        assert (code, report["code"], calls) == (2, "invalid_expected_identity", []), repr(value)
        assert value == "" or value not in json.dumps(report)
    for url in ("http://localhost:47126/mcp/", "http://[::1]:47126/mcp/"):
        monkeypatch.setenv("MEMORY_V4_URL", url)
        calls = []
        code, report = sb.main(verify_args(), **verify_seams(calls))
        assert (code, report["code"], calls) == (2, "url_host_unsupported", [])


def test_posix_expected_identity_is_opaque(isolated, no_network):
    """The one validator (``relay.valid_store_id``, X9): opaque, 1 to 200 characters, no control or separator."""
    for value in (uuid.uuid4().hex, str(uuid.uuid4()), "x" * 200, STORE, "store: lineage 2"):
        calls = []
        code, report = sb.main(verify_args(value), **verify_seams(calls, identity=("ok", relay.UpstreamIdentity(
            "memory-os-v4", __version__, value))))
        assert (code, report["code"], report["identity"]["pinned"]) == (0, "bridge_verified", True), value
        assert report["identity"]["store_instance_id"] == value and "identity_not_pinned" not in codes(report)


def test_posix_verify_identity_rules(isolated, no_network):
    calls = []
    code, report = sb.main(verify_args("e" * 32), **verify_seams(calls))
    assert (code, report["code"], report["identity"]) == (1, "store_identity_mismatch",
                                                          {"store_instance_id": STORE, "expected": "e" * 32})
    code, report = sb.main(verify_args(STORE), **verify_seams([]))
    assert (code, report["code"], report["identity"]["pinned"], codes(report)) == (0, "bridge_verified", True, [])
    code, report = sb.main(verify_args(), **verify_seams([]))
    assert (code, report["identity"]["pinned"], codes(report)) == (0, False, ["identity_not_pinned"])
    assert report["identity"] == {"server_name": "memory-os-v4", "server_version": __version__, "contract": "l3-v2",
                                  "store_instance_id": STORE, "pinned": False}
    assert report["guard"] == {"unauthenticated": 401, "host_accepted": True} and report["local_version"] == __version__
    version = "4.0.7" if __version__ != "4.0.7" else "4.3.1"
    older = ("ok", relay.UpstreamIdentity("memory-os-v4", version, STORE))
    code, report = sb.main(verify_args(STORE), **verify_seams([], identity=older))
    assert (code, report["ok"], codes(report), report["identity"]["server_version"]) == (0, True, ["version_differs"],
                                                                                          version)
    odd = ("ok", relay.UpstreamIdentity("memory-os-v4", "4.4.0\n" + MARK, STORE))
    code, report = sb.main(verify_args(STORE), **verify_seams([], identity=odd))
    assert report["identity"]["server_version"] == "unknown" and MARK not in json.dumps(report)
    cold = {"outcome": "ok", "version": __version__, "engine_loaded": False}
    code, report = sb.main(verify_args(STORE), **verify_seams([], health=cold))
    assert (code, codes(report)) == (0, ["engine_cold"])
    code, report = sb.main(verify_args(STORE), **verify_seams([], health=cold,
                                                               identity=("failed", "identity_unverified")))
    assert (code, report["code"]) == (1, "identity_unverified") and "--warm" in report["hint"]
    code, report = sb.main(verify_args(STORE), **verify_seams([], identity=("failed", "host_rejected")))
    assert report["code"] == "host_rejected" and "SAME port number" in report["hint"]
    not_inspected = {"inspected": False, "verdict": "not_inspected", "platform": "darwin", "limit": "declared"}
    code, report = sb.main(verify_args(STORE), **verify_seams([], listener=not_inspected))
    assert (code, codes(report), report["listener"]) == (0, ["listener_not_inspected"], not_inspected)


def test_posix_next_steps_point_to_client_fragments(isolated, no_network):
    code, report = sb.main(verify_args(), fragment_keys=cf.KEYS, **verify_seams([]))
    assert code == 0 and "hermes" in cf.KEYS
    assert report["next"] == [*(f"memory-os-admin snippet {key}" for key in cf.KEYS), "memory-os-admin setup",
                              f"memory-os-admin bridge verify --expect-store-instance-id {STORE}"]
    pinned = sb.main(verify_args(STORE), fragment_keys=cf.KEYS, **verify_seams([]))[1]
    assert pinned["next"][-1] == "memory-os-admin setup"


def test_posix_foreign_exception_is_reduced_to_a_listed_label(isolated, no_network):
    for step in ("port_state", "probe", "health", "identity", "listeners"):
        seams = verify_seams([])
        seams[step] = recorder([], step, RuntimeError(MARK + " /private/secret/path"))
        code, report = sb.main(verify_args(), **seams)
        assert (code, report) == (1, {"ok": False, "code": "bridge_failed", "step": "internal",
                                      "error": "RuntimeError"}), step
    seams = verify_seams([])
    seams["identity"] = recorder([], "identity", type("Foreign", (Exception,), {})(MARK))
    assert sb.main(verify_args(), **seams)[1]["error"] == "other"


# ------------------------------------------------------------------------------------------------ HTTP parsing
@pytest.mark.parametrize("answer,expected", [
    (("answered", 401, ("Bearer",), b'{"error":"Unauthorized"}'), "guard"),
    (("answered", 401, ('bearer realm="x"',), b""), "guard"),
    (("answered", 401, (), b""), "other"),
    (("answered", 401, ("Basic",), b""), "other"),
    (("answered", 421, (), b"Invalid Host header"), "host_refused"),
    (("answered", 200, (), b"{}"), "other"),
    (("answered", 404, (), b""), "other"),
    (("timeout", None, (), None), "timeout"), (("refused", None, (), None), "refused"),
    (("closed", None, (), None), "closed"), (("other", None, (), None), "other"),
])
def test_posix_probe_mapping(answer, expected, monkeypatch):
    sent = []
    monkeypatch.setattr(sb, "_get", lambda port, timeout, token, **_: sent.append(token) or answer)
    assert sb.probe_unauthenticated(47127, 0.5) == expected and sent == [None]


def test_posix_health_parsing(monkeypatch):
    def health(status, body):
        monkeypatch.setattr(sb, "_get", lambda port, timeout, token: ("answered", status, (), body))
        return sb.probe_health(47128, "t" * 43, 0.5)

    good = {"ok": True, "server": "memory-os-v4", "transport": "http", "version": __version__, "engine_loaded": True,
            "pid": 12, "writes": {}, "commit": "a" * 40}
    assert health(200, json.dumps(good).encode()) == {"outcome": "ok", "version": __version__, "engine_loaded": True}
    assert health(200, json.dumps({**good, "version": MARK + " x", "engine_loaded": "yes"}).encode()) == {
        "outcome": "ok", "version": "unknown", "engine_loaded": None}
    for body in (json.dumps({**good, "ok": False}), json.dumps({**good, "server": "other"}),
                 json.dumps({**good, "transport": "stdio"}), "[1]", "not json", json.dumps(good) + " " * 65536):
        assert health(200, body.encode()) == {"outcome": "unrecognized"}
    assert health(401, b"") == {"outcome": "rejected"} and health(403, b"") == {"outcome": "rejected"}
    assert health(421, b"") == {"outcome": "host_refused"} and health(500, b"") == {"outcome": "unrecognized"}
    monkeypatch.setattr(sb, "_get", lambda port, timeout, token: ("closed", None, (), None))
    assert sb.probe_health(47128, "t" * 43, 0.5) == {"outcome": "closed"}


# ---------------------------------------------------------------------------------------- listeners (/proc/net)
HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
HEADER6 = ("  sl  local_address                         remote_address                        st tx_queue rx_queue tr "
           "tm->when retrnsmt   uid  timeout inode\n")


def tcp_line(n, address, port, state="0A", uid=1000):
    return (f"   {n}: {address}:{port:04X} 00000000:0000 {state} 00000000:00000000 00:00000000 00000000 {uid:>5} "
            f"       0 {31373 + n} 1 0000000000000000 100 0 0 10 0\n")


def tcp6_line(n, address, port, state="0A", uid=1000):
    return (f"   {n}: {address}:{port:04X} 00000000000000000000000000000000:0000 {state} 00000000:00000000 "
            f"00:00000000 00000000 {uid:>5}        0 {41373 + n} 1 0000000000000000 100 0 0 10 0\n")


LOOP4 = "0100007F"                                      # 127.0.0.1, little-endian words as the kernel prints them
ANY4 = "00000000"
LOOP6 = "00000000000000000000000001000000"              # ::1
MAPPED6 = "0000000000000000FFFF00000100007F"            # ::ffff:127.0.0.1
ANY6 = "0" * 32                                         # ::


def test_posix_proc_net_parser():
    text = HEADER + tcp_line(0, LOOP4, 47129) + tcp_line(1, ANY4, 47130) + tcp_line(2, LOOP4, 47129, "01", 0) + \
        tcp_line(3, "0A00000A", 47131)
    assert sb.parse_proc_net(text, 47129, v6=False, byteorder="little") == [
        {"address": "127.0.0.1", "loopback": True, "uid": 1000}]
    assert sb.parse_proc_net(text, 47130, v6=False, byteorder="little") == [
        {"address": "0.0.0.0", "loopback": False, "uid": 1000}]
    assert sb.parse_proc_net(text, 47131, v6=False, byteorder="little") == [
        {"address": "10.0.0.10", "loopback": False, "uid": 1000}]
    assert sb.parse_proc_net(text, 47132, v6=False, byteorder="little") == []
    assert sb.parse_proc_net(HEADER + tcp_line(0, "7F000001", 47129), 47129, v6=False, byteorder="big")[0][
        "address"] == "127.0.0.1"
    text6 = HEADER6 + tcp6_line(0, LOOP6, 47129, uid=0) + tcp6_line(1, MAPPED6, 47129) + tcp6_line(2, ANY6, 47129)
    assert sb.parse_proc_net(text6, 47129, v6=True, byteorder="little") == [
        {"address": "::1", "loopback": True, "uid": 0},
        {"address": "::ffff:127.0.0.1", "loopback": True, "uid": 1000},
        {"address": "::", "loopback": False, "uid": 1000}]
    good = tcp_line(0, LOOP4, 47129)
    assert ":B819 " in good
    for broken in ("", "garbage\n", HEADER + "   0: 0100007F:B819 00000000:0000 0A\n",
                   HEADER + tcp_line(0, "0100007G", 47129), HEADER + tcp_line(0, LOOP4, 47129, uid=-1),
                   HEADER + good.replace(":B819 ", ":0B819 "), HEADER + good.replace(":B819 ", ":B81 "),
                   HEADER + tcp_line(0, "0100007", 47129), HEADER + tcp_line(0, LOOP4, 47129, state="0A0"),
                   HEADER + good.replace(" 1000 ", " 1x00 ")):
        assert sb.parse_proc_net(broken, 47129, v6=False, byteorder="little") is None, broken
    assert sb.parse_proc_net(HEADER + tcp_line(0, LOOP4, 47129), 47129, v6=True, byteorder="little") is None


def test_posix_listener_verdicts_from_simulated_tables():
    port = 47133

    def inspect(tcp, tcp6=None, *, uid=1000):
        tables = {"tcp": tcp, "tcp6": tcp6}

        def read(name):
            value = tables[name]
            if isinstance(value, BaseException):
                raise value
            return value
        return sb.inspect_listeners(port, platform="linux", read=read, uid=uid)

    own = HEADER + tcp_line(0, LOOP4, port)
    assert inspect(own)["verdict"] == "ok"                                   # tcp6 absent: tolerated
    assert inspect(own)["listeners"] == [{"address": "127.0.0.1", "loopback": True, "uid": 1000, "own": True}]
    assert inspect(own, HEADER6)["verdict"] == "ok"
    assert inspect(own, HEADER6 + tcp6_line(0, LOOP6, port))["verdict"] == "ok"
    assert inspect(HEADER + tcp_line(0, ANY4, port))["verdict"] == "public"
    assert inspect(own, HEADER6 + tcp6_line(0, ANY6, port))["verdict"] == "public"
    assert inspect(HEADER + tcp_line(0, ANY4, port, uid=0))["verdict"] == "public"          # public first
    assert inspect(HEADER + tcp_line(0, LOOP4, port, uid=0))["verdict"] == "foreign_owner"
    assert inspect(own, HEADER6 + tcp6_line(0, LOOP6, port, uid=1001))["verdict"] == "foreign_owner"
    for unknown in ((None,), (HEADER,), (HEADER + tcp_line(0, LOOP4, port + 1),), (own, "broken\n"),
                    (PermissionError(13, "denied"),), (own, PermissionError(13, "denied")), ("garbage",)):
        assert inspect(*unknown) == {"inspected": True, "verdict": "unknown", "listeners": []}, unknown

    def never(*args):
        raise AssertionError("/proc read on a system where it is not inspected")
    darwin = sb.inspect_listeners(port, platform="darwin", read=never)
    assert darwin["inspected"] is False and darwin["verdict"] == "not_inspected" and darwin["platform"] == "darwin"
    assert "not inspected" in darwin["limit"]


# ----------------------------------------------------------------------------------- refusals before anything
def test_posix_settings_and_relay_timing_refusals(isolated, monkeypatch, no_network):
    monkeypatch.setenv("MEMORY_V4_URL", f"https://127.0.0.1:47134/mcp/?{MARK}")
    for args in (verify_args(), prepare_args()):
        code, report = sb.main(args, **verify_seams([]))
        assert (code, report["code"], report["error"]) == (2, "settings_invalid", f"{URL_RULE}; nothing was contacted.")
        assert MARK not in json.dumps(report)
    monkeypatch.setenv("MEMORY_V4_URL", "http://127.0.0.1:47134/mcp/")
    monkeypatch.setenv("MEMORY_V4_RELAY_CALL_TIMEOUT_S", "9e9")
    monkeypatch.setenv("MEMORY_V4_RELAY_CONNECT_TIMEOUT_S", MARK)
    before = relay.current_timing()
    for args in (verify_args(), prepare_args()):
        calls = []
        code, report = sb.main(args, **verify_seams(calls))
        assert (code, report["code"], calls) == (2, "relay_settings_invalid", [])
        assert report["names"] == ["MEMORY_V4_RELAY_CONNECT_TIMEOUT_S", "MEMORY_V4_RELAY_CALL_TIMEOUT_S"]
        assert MARK not in json.dumps(report) and "9e9" not in json.dumps(report)
        assert "nothing was contacted" in report["error"]
    assert relay.current_timing() == before


def test_posix_relay_timing_is_configured_for_the_probes(isolated, monkeypatch, no_network):
    monkeypatch.setenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "0.75")
    seen = []
    seams = verify_seams([])
    seams["probe"] = lambda port, timeout: seen.append(timeout) or "guard"
    code, report = sb.main(verify_args(STORE), **seams)
    assert (code, seen, report["control_timeout_s"], relay.CONTROL_TIMEOUT_S) == (0, [0.75], 0.75, 0.75)


def test_posix_windows_refusal_comes_first(isolated, tmp_path, monkeypatch, no_network, capsys):
    """D14, simulated on POSIX (the native refusal: ``test_cli_bridge_440``): before the settings, the relay timing,
    the token file or any socket; nothing is created."""
    from memory_os_v4.ops import cli

    monkeypatch.setenv("MEMORY_V4_URL", "not a url")
    monkeypatch.setattr(OpsSettings, "from_env", classmethod(lambda cls: pytest.fail("the settings were read")))
    monkeypatch.setattr(relay, "configure_from_env", lambda environ=None: pytest.fail("the timing was read"))
    monkeypatch.setattr(_winfs, "WINDOWS", True)
    before = (tree(tmp_path / "home"), tree(tmp_path / "ops"), tree(tmp_path / "cfg"))
    for args in (verify_args(), prepare_args()):
        calls = []
        code, report = sb.main(args, **verify_seams(calls))
        assert (code, report["code"], report["step"], calls) == (2, "bridge_unsupported_platform", "platform", [])
        assert "macOS and Linux only" in report["error"] and "D14" in report["error"]
    for argv in (["bridge", "verify"], ["bridge", "prepare", "--ssh", "vps", "--server-on", "remote"]):
        assert cli.main(argv) == 2
        assert json.loads(capsys.readouterr().out)["code"] == "bridge_unsupported_platform"
    assert (tree(tmp_path / "home"), tree(tmp_path / "ops"), tree(tmp_path / "cfg")) == before


# ------------------------------------------------------------------------------------------- module discipline
def test_posix_module_runs_no_process_and_writes_nothing():
    """AST guard of ``ops/ssh_bridge.py``: no process, no write, one read-only ``open`` of ``/proc/net``, no text of
    an exception (#234), no ``os.open``/``O_NOFOLLOW`` (E2), no print and no logging (one JSON report, by the CLI)."""
    text = SOURCE.read_text(encoding="utf-8")
    tree_ = ast.parse(text)
    imported = set()
    for node in ast.walk(tree_):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)
    for name in imported:
        assert name.split(".")[0] not in ("subprocess", "pty", "multiprocessing", "logging", "socket", "shutil",
                                          "tempfile"), name
        assert "asyncio.subprocess" not in name and not name.endswith(".subprocess"), name
    forbidden_calls = {"system", "popen", "fork", "forkpty", "posix_spawn", "posix_spawnp", "execv", "execve",
                       "execl", "execvp", "execlp", "spawnv", "spawnl", "spawnve", "create_subprocess_exec",
                       "create_subprocess_shell", "write_text", "write_bytes", "mkdir", "makedirs", "touch", "unlink",
                       "remove", "rename", "replace", "rmdir", "chmod", "symlink_to", "addaudithook", "print",
                       "write"}
    handlers = {node.name for node in ast.walk(tree_) if isinstance(node, ast.ExceptHandler) and node.name}
    opens = []
    for node in ast.walk(tree_):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            assert name not in forbidden_calls, (name, node.lineno)
            assert not (name or "").startswith(("exec", "spawn")), (name, node.lineno)
            if name == "open":
                opens.append(node)
            if name in ("str", "repr", "format") and any(isinstance(arg, ast.Name) and arg.id in handlers
                                                         for arg in node.args):
                raise AssertionError(f"text of an exception at line {node.lineno}")
        if isinstance(node, ast.FormattedValue) and isinstance(node.value, ast.Name):
            assert node.value.id not in handlers, f"f-string of an exception at line {node.lineno}"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
            assert node.attr in ("environ", "getuid"), (node.attr, node.lineno)
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("O_NOFOLLOW", "O_WRONLY", "O_CREAT", "O_RDWR", "args"), (node.attr, node.lineno)
    assert len(opens) == 1
    [call] = opens
    assert isinstance(call.func, ast.Name) and len(call.args) == 1
    assert ast.unparse(call.args[0]) == "PROC_NET + name" and [k.arg for k in call.keywords] == ["encoding"]
    function = [node for node in ast.walk(tree_) if isinstance(node, ast.FunctionDef)
                and any(child is call for child in ast.walk(node))]
    assert [node.name for node in function] == ["_read_proc_net"] and sb.PROC_NET == "/proc/net/"
    assert not re.search(r"agents[-_]md|AGENTS\.md", text, re.I)          # only the CLI names that snippet
    assert "client_fragments" not in imported and not any(n.endswith("client_fragments") for n in imported)


def test_posix_codes_are_closed_and_messages_carry_no_version():
    assert sb.CODES == sb.PREPARE_CODES | sb.VERIFY_CODES | sb.COMMON_CODES
    assert sb.RELAY_CODES <= sb.VERIFY_CODES and sb.RELAY_CODES <= relay.DEFINITIVE_CODES | relay.CONNECT_CODES | {
        "token_missing", "token_invalid", "control_timeout", "call_timeout", "upstream_unavailable"}
    assert {code for code in sb.CODES if code.startswith(("tunnel_", "listener_"))} == {
        "tunnel_down", "tunnel_no_upstream", "tunnel_timeout", "listener_public", "listener_foreign_owner",
        "listener_unknown"}
    assert {"foreign_service", "store_identity_mismatch", "host_rejected", "identity_unverified"} <= sb.CODES
    assert "host_port_mismatch" not in sb.CODES and "identity_unavailable" not in sb.CODES      # B4 / MA4 names
    module = ast.parse(SOURCE.read_text(encoding="utf-8"))
    docstrings = {id(node.body[0].value) for node in ast.walk(module)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    strings = [node.value for node in ast.walk(module) if isinstance(node, ast.Constant) and id(node) not in docstrings
               and isinstance(node.value, str) and len(node.value) > 40]
    version = re.compile(r"(?<![0-9.])[0-9]+\.[0-9]+\.[0-9]+(?![0-9.])")       # not 127.0.0.1
    assert len(strings) > 20 and not [s for s in strings if version.search(s)]


# --------------------------------------------------------------------------- real loopback servers (end to end)
def test_posix_verify_on_the_store_machine_then_through_a_same_port_forwarder(isolated, tmp_path, monkeypatch,
                                                                              servers, capsys, caplog):
    """The pinning procedure for real: verify on the machine of the store (the server on P), then through a forwarder
    that emulates ``ssh -L`` with the same port on both ends (the application of the authority P2 served on Q, the
    forwarder on P2): the same identity, the engine's own; pinned; the store unchanged; no journal; no token shown."""
    caplog.set_level(logging.DEBUG)
    store = tmp_path / "server-store"
    token = auth.read_token(isolated.token_file)
    starts, original = [], relay.start_upstream

    async def spy(settings, group, **options):                 # THE wiring of the relay (P6), without DurableRelay
        starts.append((sorted(options), options.get("pinned_token") == token))     # cr6: the token read once
        upstream = await original(settings, group, **options)
        starts.append(upstream[1])
        return upstream
    monkeypatch.setattr(relay, "start_upstream", spy)
    p_sock, p = bound()
    with memory_server(servers, monkeypatch, store, host_port=p, sock=p_sock, token_file=isolated.token_file) as engine:
        point_at(monkeypatch, p)
        identity = engine.store.meta["store_instance_id"]
        before = store_rows(store)
        code, direct = sb.main(verify_args(), fragment_keys=cf.KEYS)
        assert (code, direct["code"]) == (0, "bridge_verified"), direct
        assert store_rows(store) == before
    assert direct["identity"] == {"server_name": "memory-os-v4", "server_version": __version__, "contract": "l3-v2",
                                  "store_instance_id": identity, "pinned": False}
    assert direct["health"] == {"server": "memory-os-v4", "version": __version__, "engine_loaded": True}
    assert direct["port"] == p and "identity_not_pinned" in codes(direct)
    p2_sock, p2 = bound()
    q_sock, q = bound()
    relayed = []
    servers.tcp(p2_sock, forwarder(q, relayed))
    with memory_server(servers, monkeypatch, store, host_port=p2, sock=q_sock, token_file=isolated.token_file) as eng:
        point_at(monkeypatch, p2)
        assert eng.store.meta["store_instance_id"] == identity
        before = store_rows(store)
        code, tunneled = sb.main(verify_args(identity), fragment_keys=cf.KEYS)
        assert (code, tunneled["code"]) == (0, "bridge_verified"), tunneled
        assert store_rows(store) == before
    assert tunneled["identity"]["store_instance_id"] == identity and tunneled["identity"]["pinned"] is True
    assert tunneled["port"] == p2 and "identity_not_pinned" not in codes(tunneled)
    assert tunneled["listener"]["inspected"] is sys.platform.startswith("linux")
    assert b"Authorization: Bearer" in b"".join(relayed) or b"authorization: Bearer" in b"".join(relayed)
    assert tree(isolated.ops_dir) == {}                                             # no relay journal, nothing
    assert starts == [(["journal", "pinned_token"], True), None, (["journal", "pinned_token"], True), None]
    out, err = capsys.readouterr()
    for text in (json.dumps(direct), json.dumps(tunneled), out, err, caplog.text):
        assert token not in text


def test_posix_host_rejected_d13_and_no_authorization_relayed(isolated, tmp_path, monkeypatch, servers):
    """D13: a tunnel with two port numbers (the forwarder on P, the server's authority Q): HTTP 421 on the
    unauthenticated probe; not one byte of Authorization ever crosses it."""
    p_sock, p = bound()
    q_sock, q = bound()
    relayed = []
    servers.tcp(p_sock, forwarder(q, relayed))
    with memory_server(servers, monkeypatch, tmp_path / "s", host_port=q, sock=q_sock, token_file=isolated.token_file):
        point_at(monkeypatch, p)
        code, report = sb.main(verify_args())
    assert (code, report["code"], report["step"]) == (1, "host_rejected", "probe")
    assert "SAME port number on both ends" in report["hint"] and "the token was not sent" in report["error"]
    assert relayed and b"authorization" not in b"".join(relayed).lower()


def test_posix_tunnel_without_upstream(isolated, monkeypatch, servers):
    sock, port = bound()
    received = []
    servers.tcp(sock, closing(received))
    point_at(monkeypatch, port)
    code, report = sb.main(verify_args())
    assert (code, report["code"]) == (1, "tunnel_no_upstream")
    assert received and b"authorization" not in b"".join(received).lower()


def test_posix_tunnel_down_on_a_free_port(isolated, monkeypatch):
    """Nothing listens: ``tunnel_down`` with the port state ``free`` (only a refused connection proves it). A port freed
    just before: measured on macOS, a SYN to a socket that is bound but does not listen is dropped (the connection
    times out: ``unknown``), not refused as on Linux."""
    sock, port = bound(listen=False)
    sock.close()
    point_at(monkeypatch, port)
    code, report = sb.main(verify_args())
    assert (code, report["code"], report["port_state"], report["port"]) == (1, "tunnel_down", "free", port)
    assert "the token was not sent" in report["hint"]


def test_posix_foreign_service_never_receives_the_token(isolated, monkeypatch, servers):
    sock, port = bound()
    received = []
    servers.tcp(sock, foreign_http(received))
    point_at(monkeypatch, port)
    code, report = sb.main(verify_args())
    assert (code, report["code"]) == (1, "foreign_service")
    assert received and all(b"authorization" not in head.lower() for head in received)
    assert any(head.startswith(b"GET /health HTTP/1.1") for head in received)


def test_posix_silent_listener_times_out(isolated, monkeypatch, servers):
    sock, port = bound()
    received = []
    servers.tcp(sock, silent(received))
    point_at(monkeypatch, port)
    monkeypatch.setenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "0.5")
    code, report = sb.main(verify_args())
    assert (code, report["code"]) == (1, "tunnel_timeout")
    assert all(b"authorization" not in head.lower() for head in received)


def test_posix_wrong_token_is_rejected(isolated, tmp_path, monkeypatch, servers):
    other = tmp_path / "server-cfg" / "http.token"
    auth.create_token(other)
    tokens = (auth.read_token(other), auth.read_token(isolated.token_file))
    assert tokens[0] != tokens[1]
    sock, port = bound()
    with memory_server(servers, monkeypatch, tmp_path / "s", host_port=port, sock=sock, token_file=other):
        point_at(monkeypatch, port)
        code, report = sb.main(verify_args())
    assert (code, report["code"], report["step"]) == (1, "authentication_rejected", "health")
    assert not any(token in json.dumps(report) for token in tokens)


def test_posix_unsafe_token_file_is_refused_before_any_connection(isolated, tmp_path, monkeypatch, servers):
    sock, port = bound()
    connections = []
    servers.tcp(sock, foreign_http(connections))
    point_at(monkeypatch, port)
    loose = tmp_path / "loose.token"
    loose.write_bytes(isolated.token_file.read_bytes())
    loose.chmod(0o644)
    link = tmp_path / "link.token"
    link.symlink_to(isolated.token_file)
    for path, expected in ((loose, "token_invalid"), (link, "token_invalid"), (tmp_path / "absent.token",
                                                                                "token_missing")):
        monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(path))
        code, report = sb.main(verify_args())
        assert (code, report["code"], report["step"], report["token_file"]) == (1, expected, "token",
                                                                                {"path": str(path)})
    assert connections == []


def test_posix_other_store_is_refused(isolated, tmp_path, monkeypatch, servers):
    sock, port = bound()
    with memory_server(servers, monkeypatch, tmp_path / "s", host_port=port, sock=sock,
                       token_file=isolated.token_file) as engine:
        point_at(monkeypatch, port)
        other = uuid.uuid4().hex
        assert other != engine.store.meta["store_instance_id"]
        code, report = sb.main(verify_args(other))
    assert (code, report["code"], report["identity"]["expected"]) == (1, "store_identity_mismatch", other)
    assert report["identity"]["store_instance_id"] == engine.store.meta["store_instance_id"]


def test_posix_listener_inspection_matches_the_platform(servers):
    sock, port = bound()
    servers.tcp(sock, closing([]))
    seen = sb.inspect_listeners(port)
    if sys.platform.startswith("linux"):
        assert seen["inspected"] is True and seen["verdict"] == "ok", seen
        assert {"address": "127.0.0.1", "loopback": True, "uid": os.getuid(), "own": True} in seen["listeners"]
    else:
        assert seen["inspected"] is False and seen["verdict"] == "not_inspected"


def test_posix_prepare_against_a_real_local_server(isolated, tmp_path, monkeypatch, servers):
    sock, port = bound()
    with memory_server(servers, monkeypatch, tmp_path / "s", host_port=port, sock=sock,
                       token_file=isolated.token_file):
        point_at(monkeypatch, port)
        reverse = sb.main(prepare_args(server_on="local"))
        forward = sb.main(prepare_args(server_on="remote"))
    assert reverse[0] == 0 and reverse[1]["code"] == "bridge_prepared" and reverse[1]["ssh_argv"][8] == "-R"
    assert reverse[1]["ssh_argv"][9] == f"127.0.0.1:{port}:127.0.0.1:{port}" and codes(reverse[1]) == []
    assert forward[0] == 1 and forward[1]["code"] == "local_port_in_use" and forward[1]["holder"] == "memory_os"


# --------------------------------------------- correction of the adversarial review of the Lot 5 (correction5)
def test_posix_a_dripping_listener_cannot_hold_the_health_probes(servers):
    """S5/NB2 (review): httpx bounds each operation only, so a listener that answers a head then drips its body byte by
    byte held a probe for ever (64 KiB times the bound). Now the unauthenticated probe reads no body (the status and
    the headers decide: ``guard`` at once) and the authenticated one ends ``timeout`` at its ONE deadline, three
    bounds (the head dripped too: ``test_posix_a_head_dripped_byte_by_byte_cannot_hold_either_probe``). Each drip here
    would last 500 s; outcomes, not durations, decide the test."""
    timeout, every, total = 0.5, 0.05, 10000
    heads = {"guard": b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Bearer\r\nContent-Length: 65536\r\n\r\n",
             "health": b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 65536\r\n\r\n"}
    ports, records = {}, {}
    for name, head in heads.items():
        sock, ports[name] = bound()
        records[name] = []
        servers.tcp(sock, dripping(head, total, every, records[name]))
    started = time.monotonic()
    assert sb.probe_unauthenticated(ports["guard"], WIDE_T) == "guard"       # decided by the head, sent at once
    assert time.monotonic() - started < 2 * MARGIN_S
    started = time.monotonic()
    assert sb.probe_health(ports["health"], "t" * 43, timeout) == {"outcome": "timeout"}
    assert time.monotonic() - started < 2 * MARGIN_S
    assert sb.PROBE_TOTAL_BOUNDS == 3
    assert all(record[0].startswith(b"GET /health HTTP/1.1") for record in records.values())


# ------------------------------------------- correction of the Codex review of the Lot 5 (cr1: ONE deadline a probe)
PROBE_T = 0.5       # the per-operation bound of the probes below; every drip is ten times faster than it


def test_posix_a_head_dripped_byte_by_byte_cannot_hold_either_probe(servers):
    """Codex (blocking): the deadline was checked only while the BODY was read, so a listener that drips its status
    line and headers byte by byte, each gap below the per-operation bound, held ``client.stream()`` (and the
    unauthenticated probe, which reads no body) for hours. Now ONE deadline covers the connection, the request, the
    status line, the headers and the body: ``timeout`` for both probes within ``PROBE_TOTAL_BOUNDS`` times the bound.
    Each probe runs in a thread joined with that bound plus a margin: without the deadline the test fails, never
    hangs."""
    total = sb.PROBE_TOTAL_BOUNDS * PROBE_T
    for name, prefix in (("guard", GUARD_DRIP), ("health", HEALTH_DRIP)):
        sock, port = bound()
        record = []
        servers.tcp(sock, trickle(b"", prefix, b"a", PROBE_T / 10, record))
        if name == "guard":
            outcome, elapsed = within(total + MARGIN_S, sb.probe_unauthenticated, port, PROBE_T)
        else:
            found, elapsed = within(total + MARGIN_S, sb.probe_health, port, "t" * 43, PROBE_T)
            outcome = found["outcome"]
        assert (outcome, elapsed < total + MARGIN_S) == ("timeout", True), (name, elapsed)
        assert record == [(b"GET /health HTTP/1.1", name == "health")], name


def test_posix_every_phase_of_a_probe_is_under_its_one_deadline(servers):
    """The same deadline whatever the pace of the listener: a connection the kernel accepts and nobody reads (the
    request unanswered), a listener that reads and stays mute, a chunked body dripped byte by byte (the authenticated
    probe; the unauthenticated one reads no body: its status decides at once), a port bound without listening (macOS
    drops the SYN: the connection times out; Linux refuses it)."""
    total = sb.PROBE_TOTAL_BOUNDS * PROBE_T
    unaccepted, port_unaccepted = bound()                       # listening, never accept()ed: the kernel accepts
    mute_sock, port_mute = bound()
    servers.tcp(mute_sock, silent([]))
    chunked_sock, port_chunked = bound()
    chunked = []
    servers.tcp(chunked_sock, trickle(CHUNKED_HEAD, b"", b"1\r\nx\r\n", PROBE_T / 10, chunked))
    closed, port_closed = bound(listen=False)
    try:
        for port, expected in ((port_unaccepted, {"timeout"}), (port_mute, {"timeout"}),
                               (port_closed, {"timeout", "refused"})):
            outcome, elapsed = within(total + MARGIN_S, sb.probe_unauthenticated, port, PROBE_T)
            assert outcome in expected and elapsed < total + MARGIN_S, (port, outcome, elapsed)
            found, elapsed = within(total + MARGIN_S, sb.probe_health, port, "t" * 43, PROBE_T)
            assert found["outcome"] in expected and elapsed < total + MARGIN_S, (port, found, elapsed)
        found, elapsed = within(total + MARGIN_S, sb.probe_health, port_chunked, "t" * 43, PROBE_T)
        assert (found, elapsed < total + MARGIN_S) == ({"outcome": "timeout"}, True), elapsed
        assert within(total + MARGIN_S, sb.probe_unauthenticated, port_chunked, WIDE_T)[0] == "other"
        assert [line for line, _authorized in chunked] == [b"GET /health HTTP/1.1"] * 2
    finally:
        unaccepted.close()
        closed.close()


def test_posix_a_verify_against_a_dripping_tunnel_ends_within_its_documented_bound(isolated, monkeypatch, servers):
    """The guarantee of ``SSH_BRIDGE_v1.md`` (section 9), measured: the listener answers the guard's 401 at once, then
    drips the head of the authenticated ``/health``; with ``MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`` 1, ``verify`` ends
    ``tunnel_timeout`` at the step ``health``, within the bounds of the steps it waited on (the port state and both
    probes), below the documented worst case of a whole ``verify`` (``bounds_s``) with that timing."""
    sock, port = bound()
    record = []
    servers.tcp(sock, trickle(b"", HEALTH_DRIP, b"a", 0.05, record, guard_first=True))
    point_at(monkeypatch, port)
    monkeypatch.setenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "1")
    bounds = bounds_s(replace(RelayTiming(), control_timeout_s=1.0))
    waited = bounds["port_state"] + 2 * bounds["probe"]
    (code, report), elapsed = within(waited + MARGIN_S, sb.main, verify_args())
    assert (code, report["code"], report["step"]) == (1, "tunnel_timeout", "health"), report
    assert waited < bounds["verify"] and elapsed < min(waited + MARGIN_S, bounds["verify"]), (elapsed, bounds)
    assert [authorized for line, authorized in record if line.startswith(b"GET ")] == [False, True]


def test_posix_the_documented_durations_are_the_sum_of_the_bounds():
    """``SSH_BRIDGE_v1.md`` (section 9) and ``OPERATIONS.md`` (section 5) state the worst case of ``verify`` and
    ``prepare`` with the default relay timing as the sum of the bounds of the code (``bounds_s``), each wait listed;
    the code waits as counted: ``port_state`` with its default bound, ``start_upstream`` with its default wait (its
    startup bound plus ``STARTUP_MARGIN_S``), then ``OWNER_CLOSE_S`` on the task group of ``read_identity`` (in its
    ``finally``), ONE deadline a probe (``PROBE_TOTAL_BOUNDS`` times the bound); the former approximations are gone."""
    timing = RelayTiming()
    bounds = bounds_s(timing)
    assert bounds == {"port_state": 0.5, "probe": 12.0, "identity": 39.75, "prepare": 12.5, "verify": 64.25}
    pauses = timing.startup_bound_s() - timing.reconnect_attempts * (timing.connect_timeout_s
                                                                      + timing.control_timeout_s)
    doc = " ".join(BRIDGE_DOC.read_text(encoding="utf-8").split())
    duration = doc[doc.index("- Duration, the worst case"):]
    duration = duration[:duration.index(" - Windows: refused")]
    for phrase in ("each `/health` probe is bounded as a whole by ONE deadline over the connection, the request, the "
                   "status line, the headers and the body",
                   f"{sb.PROBE_TOTAL_BOUNDS} times `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`, {bounds['probe']:g} s",
                   f"the port state, one connection attempt, {bounds['port_state']:g} s",
                   f"the unauthenticated probe, {bounds['probe']:g} s; the authenticated probe, {bounds['probe']:g} s",
                   f"the identity read, {bounds['identity']:g} s (the relay's startup bound, "
                   f"{timing.startup_bound_s():g} s: {timing.reconnect_attempts} attempts of an initialize, "
                   f"{timing.connect_timeout_s:g} s, and a store probe, {timing.control_timeout_s:g} s, plus the "
                   f"pauses, {pauses:g} s; then its margin, {relay.STARTUP_MARGIN_S:g} s; then "
                   f"{sb.OWNER_CLOSE_S:g} s for the owner to leave its connection)",
                   f"at most {bounds['verify']:g} s in all",
                   f"at most one unauthenticated probe, {bounds['probe']:g} s: at most {bounds['prepare']:g} s"):
        assert phrase in duration, phrase
    for former in ("about 4 times", "16 s with the defaults", "about 70 s", "about 35 s", "one more read"):
        assert former not in doc, former
    assert sb.PROBE_TOTAL_BOUNDS == 3 and "three times it for the whole request" in sb._PROBE_REFUSALS["timeout"][1]
    assert "`MEMORY_V4_RELAY_CONTROL_TIMEOUT_S` an operation, 3 times it in all" in doc
    operations = " ".join(OPERATIONS.read_text(encoding="utf-8").split())
    bridge = operations[operations.index("## 5. SSH bridge"):operations.index("## Candidate 4.0.2")]
    assert (f"`verify` ends within {bounds['verify']:g} s with the default relay timing (`prepare`: "
            f"{bounds['prepare']:g} s) however slowly the listener answers or holds its answers") in bridge
    module = ast.parse(SOURCE.read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(module) if isinstance(node, ast.Call)]
    named = [node for node in calls if isinstance(node.func, ast.Name)]
    port_calls = [node for node in named if node.func.id == "port_state"]
    assert len(port_calls) == 2 and all(len(node.args) == 1 and not node.keywords for node in port_calls)
    [start] = [node for node in named if node.func.id == "start"]
    assert [ast.unparse(keyword) for keyword in start.keywords] == ["journal=False", "pinned_token=token"]   # cr6
    [deadline] = [node for node in calls if isinstance(node.func, ast.Attribute) and node.func.attr == "fail_after"]
    assert ast.unparse(deadline) == "anyio.fail_after(PROBE_TOTAL_BOUNDS * timeout)"
    [read] = [node for node in module.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "read_identity"]
    [held] = [node for node in ast.walk(read) if isinstance(node, ast.Try) and node.finalbody]
    assert ast.unparse(held.finalbody[-1]) == ("group.cancel_scope.deadline = min(group.cancel_scope.deadline, "
                                               "anyio.current_time() + OWNER_CLOSE_S)")
    wait = ast.parse(inspect.getsource(relay.start_upstream))
    assert [ast.unparse(item.context_expr) for node in ast.walk(wait) if isinstance(node, (ast.With, ast.AsyncWith))
            for item in node.items] == ["anyio.move_on_after(bound)"]
    assert [ast.unparse(node) for node in ast.walk(wait) if isinstance(node, ast.Assign)
            and ast.unparse(node.targets[0]) == "bound"] == [
        "bound = current_timing().startup_bound_s() + STARTUP_MARGIN_S if ready_timeout_s is None else ready_timeout_s"]


# ------------------------------- complement of cr1 (adversarial review): the identity term, the bodies and 1xx answers
INTERIM = b"HTTP/1.1 100 Continue\r\n\r\n"           # an informational answer: httpx waits for the final one
HEALTH_BODY = json.dumps({"ok": True, "server": "memory-os-v4", "transport": "http", "version": __version__,
                          "engine_loaded": True}).encode()


async def _drip_head(reader, writer, every: float) -> None:
    """The head of an answer that never ends: one byte every ``every`` seconds (an endless header line), until the
    client goes away (an EOF ends the wait at once)."""
    for byte in itertools.chain(b"HTTP/1.1 200 OK\r\nX-Drip: ", itertools.repeat(ord("a"))):
        try:
            if not await asyncio.wait_for(reader.read(1), every):
                return
        except asyncio.TimeoutError:
            writer.write(bytes([byte]))
            await writer.drain()


def hostile_upstream(drip: frozenset, record: list, deleted: threading.Event, every: float, *,
                     coded: frozenset = frozenset(), bomb: bytes = b"", health: bytes = HEALTH_BODY,
                     version: str = __version__, store: str = STORE, initialize: bytes | None = None):
    """A memory server as ``bridge verify`` sees it, over HTTP/1.1 with keep-alive: ``/health`` (the guard's 401
    Bearer without Authorization, the memory server's answer with it) and MCP over streamable HTTP (``initialize``
    answered with a session id, a notification 202, the SSE ``GET`` 405, ``tools/list``, the store probe
    ``tools/call`` answered ``STORE``, the ``DELETE`` that ends the session 200). ``drip``: ``"probe"``, the head of
    the answer to the store probe dripped for ever (the probe fails at its bound); ``"delete"``, the head of the
    answer to that ``DELETE`` dripped for ever (sent by the owner as it leaves its connection: it never leaves by
    itself). Records each request (``(path, authorized)`` for ``/health``, ``(method, JSON-RPC method)`` otherwise);
    ``deleted`` is set when the ``DELETE`` came.

    cr2 variants (pre-review r2): ``coded``, ``"initialize"`` (its JSON answer) or ``"probe"`` (the store probe's
    answer as server-sent events), sent ``Content-Encoding: deflate, deflate`` with ``bomb`` as body; ``health``, the
    body of the authenticated ``/health``; ``version``, the ``serverInfo`` version; ``store``, the attested
    ``store_instance_id``; ``initialize``, a raw body for the answer to ``initialize`` (an invalid JSON-RPC message)."""
    async def answer(writer, status: bytes, body: bytes = b"", extra: bytes = b"") -> None:
        writer.write(b"HTTP/1.1 " + status + b"\r\n" + extra + b"Content-Length: %d\r\n\r\n" % len(body) + body)
        await writer.drain()

    async def handler(reader, writer):
        try:
            while True:
                head = await _read_request(reader)
                if b"\r\n\r\n" not in head:
                    return
                raw, _, body = head.partition(b"\r\n\r\n")
                lines = raw.split(b"\r\n")
                method, path = lines[0].split(b" ")[:2]
                fields = {name.strip().lower(): value.strip()
                          for name, _, value in (line.partition(b":") for line in lines[1:])}
                while len(body) < int(fields.get(b"content-length", b"0")):
                    more = await reader.read(65536)
                    if not more:
                        return
                    body += more
                if path == b"/health":
                    authorized = b"authorization" in fields
                    record.append((path, authorized))
                    if authorized:
                        await answer(writer, b"200 OK", health, b"Content-Type: application/json\r\n")
                    else:
                        await answer(writer, b"401 Unauthorized", extra=b"WWW-Authenticate: Bearer\r\n")
                    continue
                if method != b"POST":
                    record.append((method, None))
                    if method == b"DELETE":
                        deleted.set()
                        if "delete" in drip:
                            await _drip_head(reader, writer, every)
                            return
                    await answer(writer, b"200 OK" if method == b"DELETE" else b"405 Method Not Allowed")
                    continue
                message = json.loads(body)
                rpc = message.get("method")
                record.append((method, rpc))
                if "id" not in message:
                    await answer(writer, b"202 Accepted")
                    continue
                if rpc == "tools/call" and "probe" in drip:
                    await _drip_head(reader, writer, every)
                    return
                kind = {"initialize": "initialize", "tools/call": "probe"}.get(rpc)
                if kind in coded:
                    content = b"application/json" if kind == "initialize" else b"text/event-stream"
                    await answer(writer, b"200 OK", bomb, b"Content-Type: " + content + b"\r\nContent-Encoding: "
                                 b"deflate, deflate\r\nMcp-Session-Id: bridge-440\r\n")
                    continue
                if rpc == "initialize" and initialize is not None:
                    await answer(writer, b"200 OK", initialize,
                                 b"Content-Type: application/json\r\nMcp-Session-Id: bridge-440\r\n")
                    continue
                if rpc == "initialize":
                    result = {"protocolVersion": message["params"]["protocolVersion"],
                              "capabilities": {"tools": {}},
                              "serverInfo": {"name": "memory-os-v4", "version": version}}
                elif rpc == "tools/list":
                    result = {"tools": [{"name": relay.PROBE_TOOL, "inputSchema": {"type": "object"}}]}
                elif rpc == "tools/call":
                    data = {"ok": True, "contract": "l3-v2", "replay_permitted": False, "store_instance_id": store}
                    result = {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data,
                              "isError": False}
                else:
                    result = {}
                await answer(writer, b"200 OK", json.dumps({"jsonrpc": "2.0", "id": message["id"],
                                                            "result": result}).encode(),
                             b"Content-Type: application/json\r\nMcp-Session-Id: bridge-440\r\n")
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()
    return handler


@pytest.mark.parametrize("drip, rc, code, step", [(frozenset({"probe", "delete"}), 1, "connect_timeout", "identity"),
                                                  (frozenset({"delete"}), 0, "bridge_verified", None)],
                         ids=["identity-failed", "identity-verified"])
def test_posix_a_hostile_upstream_cannot_hold_the_identity_read_past_its_bound(drip, rc, code, step, isolated,
                                                                               monkeypatch, servers):
    """The identity term of the guarantee (``SSH_BRIDGE_v1.md`` section 9), witnessed (adversarial review of cr1): a
    memory server whose store probe never ends and whose ``DELETE`` (the end of the MCP session, sent by the owner as
    it leaves its connection, in its own task) never ends either holds the owner past the wait of
    ``relay.start_upstream`` (cr1c: the owner leaves within its own ``relay.OWNER_CLOSE_S``, left at its default here,
    above that wait: asserted below; with one consistent bound the failed identity reads ``identity_unverified``,
    ``test_posix_the_identity_read_against_a_failed_probe_and_a_held_delete_is_identity_unverified``). The identity read
    ends all the same at the wait of ``relay.start_upstream`` (the relay's startup bound plus ``STARTUP_MARGIN_S``)
    plus ``sb.OWNER_CLOSE_S`` (the deadline ``read_identity`` puts on its task group), whether the identity failed
    (``connect_timeout``: the wait of ``start_upstream`` expired, the owner still held) or was verified (the owner
    then held by the ``DELETE`` alone). Short relay timing, one attempt, ``STARTUP_MARGIN_S`` and ``sb.OWNER_CLOSE_S``
    lowered to 0.5 s (the defaults are counted by ``bounds_s``; the code waits as counted:
    ``test_posix_the_documented_durations_are_the_sum_of_the_bounds``); ``verify`` runs in a thread joined with its
    documented bound plus a margin: without either bound the test fails, never hangs."""
    monkeypatch.setenv("MEMORY_V4_RELAY_CONNECT_TIMEOUT_S", "2")       # the initialize is answered
    monkeypatch.setenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "1")
    monkeypatch.setenv("MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "1")
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 0.5)
    monkeypatch.setattr(sb, "OWNER_CLOSE_S", 0.5)
    bounds = bounds_s(RelayTiming(connect_timeout_s=2.0, control_timeout_s=1.0, reconnect_attempts=1))
    assert (bounds["identity"], bounds["verify"]) == (4.0, 10.5)
    assert relay.OWNER_CLOSE_S > bounds["identity"]       # cr1c: the owner's own bound stays above the wait
    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(drip, record, deleted, 0.05))
    point_at(monkeypatch, port)
    (exit_code, report), elapsed = within(bounds["verify"] + MARGIN_S, sb.main, verify_args(),
                                          what="the bound of the identity read (start_upstream, OWNER_CLOSE_S)")
    assert (exit_code, report["code"], report.get("step")) == (rc, code, step), report
    assert elapsed < bounds["identity"] + MARGIN_S, (elapsed, bounds)        # the probes answer at once
    assert deleted.wait(MARGIN_S)                         # the owner was held by the DELETE that ends its session
    assert record[:2] == [(b"/health", False), (b"/health", True)]
    assert (b"POST", "initialize") in record and (b"POST", "tools/call") in record


def test_posix_a_dripped_chunk_extension_trailer_or_endless_1xx_cannot_hold_a_probe(servers):
    """The variants that held the former probe (its deadline was checked only when a piece of the body came) and that
    no other test witnesses (adversarial review of cr1): a chunk extension and a trailer field dripped byte by byte (no
    byte of the body ever comes: the authenticated probe; the unauthenticated one reads no body, its status decides at
    once), informational answers ``100 Continue`` repeated, whole or dripped byte by byte (httpx waits for the final
    answer: both probes), each gap below the per-operation bound. ``timeout`` at the ONE deadline; every probe runs at
    once in its own thread, all joined within that deadline plus a margin: without it the test fails, never hangs."""
    total = sb.PROBE_TOTAL_BOUNDS * PROBE_T
    cases = {"extension": (CHUNKED_HEAD, b"1;", b"a", False),                     # a chunk header that never ends
             "trailer": (CHUNKED_HEAD + b"1\r\nx\r\n0\r\n", b"X-Trailer: ", b"a", False),
             "interim-whole": (b"", b"", INTERIM, True),
             "interim-dripped": (b"", b"", INTERIM, False)}
    records, calls = {}, {}
    for name, (at_once, prefix, pattern, whole) in cases.items():
        sock, port = bound()
        records[name] = []
        servers.tcp(sock, trickle(at_once, prefix, pattern, PROBE_T / 10, records[name], whole=whole))
        calls[f"{name} authenticated"] = (sb.probe_health, port, "t" * 43, PROBE_T)
        calls[f"{name} unauthenticated"] = (sb.probe_unauthenticated, port, WIDE_T if name in ("extension", "trailer")
                                            else PROBE_T)                  # those two: decided by the head, sent at once
    results = all_within(total + MARGIN_S, calls)
    expected = {"extension unauthenticated": "other", "trailer unauthenticated": "other"}       # a 200 head at once
    for call, (result, elapsed) in results.items():
        outcome = result["outcome"] if isinstance(result, dict) else result
        assert (outcome, elapsed < total + MARGIN_S) == (expected.get(call, "timeout"), True), (call, result, elapsed)
    for name, record in records.items():
        assert sorted(record) == [(b"GET /health HTTP/1.1", False), (b"GET /health HTTP/1.1", True)], name


def test_posix_the_expected_identity_rule_is_stated_as_the_validator_applies_it(isolated, no_network):
    """NB4 (review): ``relay.valid_store_id`` refuses control, format, line and paragraph separator characters and
    accepts spaces: the refusal of ``--expect-store-instance-id`` says so (never "no separator")."""
    assert relay.valid_store_id("store lineage 2") and not relay.valid_store_id("a\u2028b")
    calls = []
    code, report = sb.main(verify_args("a\u2028b"), **verify_seams(calls))
    assert (code, report["code"], calls) == (2, "invalid_expected_identity", [])
    assert "no control, line or paragraph separator character" in report["error"]


# ------------------------- complement of cr1b (adversarial review): ``memory-os-relay`` itself against the hostile server
# 4.5.0 (Lot 0): 2 s and 1 s (0.5 s before): these bounds also cover the answers that must come.
RELAY_SHORT = {"MEMORY_V4_RELAY_CONNECT_TIMEOUT_S": "2", "MEMORY_V4_RELAY_CONTROL_TIMEOUT_S": "1",
               "MEMORY_V4_RELAY_RECONNECT_ATTEMPTS": "1"}
EARLY_S = 0.01      # float rounding only: an anyio deadline never fires before its time


def short_relay(monkeypatch, port: int) -> float:
    """``memory-os-relay`` pointed at ``port`` with the short timing of the variables (one attempt of 2 s + 1 s),
    ``STARTUP_MARGIN_S`` and ``OWNER_CLOSE_S`` lowered to 0.5 s (``isolated`` restores the timing, monkeypatch the
    rest). Returns the wait of ``relay.start_upstream`` (its startup bound plus ``STARTUP_MARGIN_S``)."""
    for name, value in RELAY_SHORT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 0.5)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.5)
    point_at(monkeypatch, port)
    wait = RelayTiming.from_env(RELAY_SHORT).startup_bound_s() + relay.STARTUP_MARGIN_S
    assert wait == 3.5
    return wait


def test_posix_a_hostile_upstream_cannot_hold_a_failed_relay_start_past_its_bound(isolated, monkeypatch, servers,
                                                                                   capsys):
    """``memory-os-relay`` (``relay.main``) against the hostile memory server above, its store probe and the ``DELETE``
    of its session dripped for ever.

    4.5.0 (Lot 2, D4) repeals the exit 1 of this case (P5): a probe that never gets an answer is a transient
    unavailability, so the stdio session opens without any upstream. The fail-closed start of an upstream that ANSWERS
    without ``l3-v2`` is kept (``..._without_l3_v2_holding_its_delete_is_identity_unverified`` below). What this test
    still proves: nothing printed, nothing journaled, and once standard input ends the relay stops within
    ``OWNER_CLOSE_S``, whatever the server holds (in a thread joined with the bounds: it fails, never hangs)."""
    import anyio

    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(frozenset({"probe", "delete"}), record, deleted, 0.05))
    wait = short_relay(monkeypatch, port)
    opened = []

    @contextlib.asynccontextmanager
    async def ended_stdin():
        opened.append(time.monotonic())
        to_relay, relay_in = anyio.create_memory_object_stream(1)
        relay_out, from_relay = anyio.create_memory_object_stream(1)
        await to_relay.aclose()
        async with relay_in, relay_out, from_relay:
            yield relay_in, relay_out

    monkeypatch.setattr(relay, "stdio_server", ended_stdin)
    _, elapsed = within(wait + relay.OWNER_CLOSE_S + MARGIN_S, relay.main,
                        what="the bound of a relay start without upstream, then of its stop (OWNER_CLOSE_S)")
    assert len(opened) == 1 and capsys.readouterr() == ("", "")
    assert elapsed < wait + relay.OWNER_CLOSE_S + MARGIN_S, elapsed
    assert deleted.wait(MARGIN_S)                         # the owner was held by the DELETE that ends its session
    assert (b"POST", "initialize") in record and (b"POST", "tools/call") in record
    assert not (isolated.ops_dir / "relay").exists()


def test_posix_a_hostile_upstream_cannot_hold_the_relay_stop_past_owner_close_s(isolated, monkeypatch, servers, capsys):
    """The normal stop of ``memory-os-relay`` against the hostile memory server, verified (its store probe answered),
    the ``DELETE`` of its session dripped for ever: standard input at its end (an ended stream in place of
    ``relay.stdio_server``: the session ends at once, after the catalog prefetch), the relay closes its journal and its
    channel, then ``serve`` gives the owner ``relay.OWNER_CLOSE_S`` to leave the connection and returns: the stop takes
    that bound (the owner held by the ``DELETE`` until the deadline), never a margin more; nothing on standard output
    or error. The relay runs in a thread joined with its startup wait, that bound and a margin: without the deadline
    the test fails, never hangs."""
    import anyio

    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(frozenset({"delete"}), record, deleted, 0.05))
    wait = short_relay(monkeypatch, port)
    marks = {}

    @contextlib.asynccontextmanager
    async def ended_stdin():
        stdin_writer, stdin = anyio.create_memory_object_stream(1)
        stdout, stdout_reader = anyio.create_memory_object_stream(1)
        stdin_writer.close()                               # standard input at its end
        try:
            async with stdin, stdout, stdout_reader:
                yield stdin, stdout
        finally:
            marks["stdin_end"] = time.monotonic()          # the stdio session is over

    monkeypatch.setattr(relay, "stdio_server", ended_stdin)

    def stop() -> None:
        relay.main()
        marks["returned"] = time.monotonic()

    within(wait + relay.OWNER_CLOSE_S + MARGIN_S, stop, what="the bound of the relay's stop (OWNER_CLOSE_S)")
    held = marks["returned"] - marks["stdin_end"]
    assert relay.OWNER_CLOSE_S - EARLY_S <= held < relay.OWNER_CLOSE_S + MARGIN_S, held
    assert deleted.wait(MARGIN_S)
    assert capsys.readouterr() == ("", "")
    posts = [rpc for method, rpc in record if method == b"POST"]      # tools/list: the prefetch (and the SDK's own)
    assert posts[0] == "initialize" and posts.count("tools/call") == 1 and "tools/list" in posts, posts
    assert record.count((b"DELETE", None)) == 1


# --------------------- complement of cr1c (adversarial review): the owner leaves EVERY connection within OWNER_CLOSE_S
# 4.5.0 (Lot 0): a lower bound is read from a mark that PRECEDES the hold (the refused probe reached the server), never
# from the DELETE as the server sees it: its trip, 1 s at most before, could take longer on a loaded machine.


def scripted_upstream(refused: frozenset, record: list, deletes: list, every: float):
    """A memory server over streamable HTTP/1.1 with keep-alive, as ``hostile_upstream`` sees MCP (``initialize``
    answered with a session id, a notification 202, the SSE ``GET`` 405, ``tools/list``), whose store probes
    (``tools/call memory_request_status {}``, numbered from 0 over the whole run) in ``refused`` are answered at once
    WITHOUT ``l3-v2`` (``contract`` ``l3-v1``), every other probe attested ``STORE``, any other tool call answered at
    once; the head of the answer to EVERY ``DELETE`` (the end of a session, sent by the owner as it leaves a
    connection) dripped for ever (``_drip_head``): the owner never leaves by itself. ``record``: ``(time, method,
    JSON-RPC method or tool name)`` of each request; ``deletes``: the time each ``DELETE`` came."""
    probes = itertools.count()

    async def answer(writer, status: bytes, body: bytes = b"", extra: bytes = b"") -> None:
        writer.write(b"HTTP/1.1 " + status + b"\r\n" + extra + b"Content-Length: %d\r\n\r\n" % len(body) + body)
        await writer.drain()

    async def handler(reader, writer):
        try:
            while True:
                head = await _read_request(reader)
                if b"\r\n\r\n" not in head:
                    return
                raw, _, body = head.partition(b"\r\n\r\n")
                lines = raw.split(b"\r\n")
                method = lines[0].split(b" ")[0]
                fields = {name.strip().lower(): value.strip()
                          for name, _, value in (line.partition(b":") for line in lines[1:])}
                while len(body) < int(fields.get(b"content-length", b"0")):
                    more = await reader.read(65536)
                    if not more:
                        return
                    body += more
                if method != b"POST":
                    record.append((time.monotonic(), method, None))
                    if method == b"DELETE":
                        deletes.append(time.monotonic())
                        await _drip_head(reader, writer, every)
                        return
                    if lines[0].split(b" ")[1:2] == [b"/health"] and b"authorization" not in fields:
                        # 4.5.0 (Lot 2, v5): the guard of a memory server, which the relay asks before its token.
                        await answer(writer, b"401 Unauthorized", extra=b"WWW-Authenticate: Bearer\r\n")
                        continue
                    await answer(writer, b"405 Method Not Allowed")
                    continue
                message = json.loads(body)
                rpc = message.get("method")
                params = message.get("params") or {}
                name = params.get("name") if rpc == "tools/call" else rpc
                record.append((time.monotonic(), method, name))
                if "id" not in message:
                    await answer(writer, b"202 Accepted")
                    continue
                if rpc == "initialize":
                    result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                              "serverInfo": {"name": "memory-os-v4", "version": __version__}}
                elif rpc == "tools/list":
                    result = {"tools": [{"name": tool, "inputSchema": {"type": "object"}}
                                        for tool in ("memory_search", relay.PROBE_TOOL)]}
                elif rpc == "tools/call" and name == relay.PROBE_TOOL and not params.get("arguments"):
                    contract = "l3-v1" if next(probes) in refused else "l3-v2"
                    data = {"ok": True, "contract": contract, "replay_permitted": False, "store_instance_id": STORE}
                    result = {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data,
                              "isError": False}
                elif rpc == "tools/call":
                    data = {"ok": True, "tool": name}
                    result = {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data,
                              "isError": False}
                else:
                    result = {}
                await answer(writer, b"200 OK", json.dumps({"jsonrpc": "2.0", "id": message["id"],
                                                            "result": result}).encode(),
                             b"Content-Type: application/json\r\nMcp-Session-Id: bridge-440-cr1c\r\n")
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()
    return handler


def test_posix_a_relay_start_against_an_upstream_without_l3_v2_holding_its_delete_is_identity_unverified(
        isolated, monkeypatch, servers, capsys):
    """(i) P5 over real HTTP (cr1c): ``memory-os-relay`` (``relay.main``) against a memory server that answers its
    store probe at once WITHOUT ``l3-v2`` and drips the answer to the ``DELETE`` of the session for ever: the owner
    leaves that connection within ``OWNER_CLOSE_S`` and reports, so the relay refuses to start
    ``identity_unverified`` as the amendment says (never ``connect_timeout``: the wait of ``start_upstream``, widened
    here, never expires), exit 1, the same single line on standard error, nothing journaled; the ``DELETE`` was held
    to that bound. The relay runs in a thread joined with its bound plus a margin: without the owner's own bound the
    wait expires (``connect_timeout``) and the test fails, never hangs."""
    sock, port = bound()
    record, deletes = [], []
    servers.tcp(sock, scripted_upstream(frozenset({0}), record, deletes, 0.05))
    short_relay(monkeypatch, port)
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 30.0)       # the wait widened: it is never what ends the start
    wait = RelayTiming.from_env(RELAY_SHORT).startup_bound_s() + relay.STARTUP_MARGIN_S
    url = OpsSettings.from_env().url

    def start() -> object:
        try:
            relay.main()
        except SystemExit as exc:
            return exc.code
        return "returned"

    code, elapsed = within(wait + relay.OWNER_CLOSE_S + MARGIN_S, start,
                           what="the bound of a refused relay start (OWNER_CLOSE_S on the owner's exit)")
    assert code == 1
    assert capsys.readouterr().err == f"memory-os relay: cannot reach {url}: identity_unverified\n"
    assert relay.OWNER_CLOSE_S - EARLY_S <= elapsed < wait + MARGIN_S, (elapsed, wait)
    assert len(deletes) == 1 and [entry[1:] for entry in record].count((b"DELETE", None)) == 1
    calls = [name for _, method, name in record if method == b"POST"]
    assert calls[0] == "initialize" and calls.count(relay.PROBE_TOOL) == 1 and "memory_search" not in calls
    assert not (isolated.ops_dir / "relay").exists()


def test_posix_a_held_delete_delays_the_next_call_by_owner_close_s_at_most(isolated, monkeypatch, servers):
    """(ii) In a session, over real HTTP (cr1c): ``memory-os-relay`` (``relay.serve``, a client session on its standard
    streams) against a memory server that refuses the probe before the first call (answered at once without
    ``l3-v2``) and drips the answer to every ``DELETE`` for ever. The first call is answered "nothing was sent"
    (``identity_unverified``) at once; the owner leaves the connection, its ``DELETE`` held, within ``OWNER_CLOSE_S``;
    the next call is SERVED after the reconnection (a new ``initialize``, its probe attested), in less than
    ``OWNER_CLOSE_S`` plus the sequence's bound plus a margin; the new ``initialize`` came at that bound after the
    refused probe, the ``DELETE`` between them (it was held to it). Then standard input ends and the relay stops within that bound. Everything runs in
    a thread joined with the sum of the bounds plus a margin: without the owner's own bound the next call never gets
    an answer and the test fails, never hangs."""
    import anyio
    from mcp import ClientSession

    sock, port = bound()
    record, deletes = [], []
    servers.tcp(sock, scripted_upstream(frozenset({1}), record, deletes, 0.05))
    wait = short_relay(monkeypatch, port)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 2.0)
    relay.configure_from_env()
    settings = OpsSettings.from_env()
    sequence = relay.current_timing().startup_bound_s()
    streams, marks = {}, {}

    @contextlib.asynccontextmanager
    async def stdio():
        async with streams["relay_in"], streams["relay_out"]:
            yield streams["relay_in"], streams["relay_out"]

    monkeypatch.setattr(relay, "stdio_server", stdio)

    async def session() -> None:
        to_relay, streams["relay_in"] = anyio.create_memory_object_stream(16)
        streams["relay_out"], from_relay = anyio.create_memory_object_stream(16)
        async with anyio.create_task_group() as group:
            group.start_soon(relay.serve, settings)
            async with to_relay, from_relay:                       # standard input ends at the exit
                async with ClientSession(from_relay, to_relay) as client:
                    await client.initialize()
                    marks["refused"] = await client.call_tool("memory_search", {"query": "q"})
                    marks["refused_at"] = time.monotonic()
                    marks["served"] = await client.call_tool("memory_search", {"query": "q"})
                    marks["served_at"] = time.monotonic()
            marks["stdin_end"] = time.monotonic()
        marks["returned"] = time.monotonic()

    def run() -> None:
        anyio.run(session)

    within(wait + 2 * relay.OWNER_CLOSE_S + sequence + MARGIN_S, run,
           what="the bound of the next call after a held DELETE (OWNER_CLOSE_S, then the sequence)")
    refused, served = marks["refused"], marks["served"]
    assert refused.isError and [item.text for item in refused.content] == [
        f"identity_unverified: {relay.UNVERIFIED}"]                # 4.5.0 (v5): no longer "unreachable"
    assert not served.isError and served.structuredContent == {"ok": True, "tool": "memory_search"}
    assert marks["served_at"] - marks["refused_at"] < relay.OWNER_CLOSE_S + sequence + MARGIN_S
    initializes = [at for at, method, name in record if name == "initialize"]
    assert len(initializes) == 2 and len(deletes) == 2
    refused_probe = [at for at, method, name in record if name == relay.PROBE_TOOL][1]
    assert refused_probe <= deletes[0] <= initializes[1], (record, deletes)
    assert initializes[1] - refused_probe >= relay.OWNER_CLOSE_S - EARLY_S, (initializes, refused_probe)
    assert marks["returned"] - marks["stdin_end"] < relay.OWNER_CLOSE_S + MARGIN_S
    posts = [name for _, method, name in record if method == b"POST"]
    assert posts.count("memory_search") == 1 and posts.count(relay.PROBE_TOOL) == 3, posts


# ----------- complement of cr1c (adversarial review, second pass): the identity read of ``bridge verify``, ONE bound
def test_posix_the_identity_read_against_a_failed_probe_and_a_held_delete_is_identity_unverified(isolated, monkeypatch,
                                                                                                  servers):
    """The ``identity-failed`` case of ``test_posix_a_hostile_upstream_cannot_hold_the_identity_read_past_its_bound``
    with the owner's own bound lowered too (``relay.OWNER_CLOSE_S`` and the bridge's name of it, one constant, both
    0.5 s; that test lowers the bridge's name only, so the owner's 5 s exit outlasts its wait there): the store probe
    dripped for ever (it fails at the control bound) and the ``DELETE`` dripped for ever (held to the owner's bound,
    then cut): the owner reports, so the identity read ends ``identity_unverified`` (P5), never ``connect_timeout``
    (the wait of ``start_upstream``, widened here, never ends it), exit 1, after the probe's bound and the owner's,
    the ``DELETE`` sent once. ``verify`` runs in a thread joined with its bound plus a margin: without the owner's own
    bound the wait expires (``connect_timeout``) and the test fails, never hangs."""
    monkeypatch.setenv("MEMORY_V4_RELAY_CONNECT_TIMEOUT_S", "2")       # the initialize is answered
    monkeypatch.setenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "1")
    monkeypatch.setenv("MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "1")
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 30.0)       # the wait widened: it never ends the identity read
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.5)
    monkeypatch.setattr(sb, "OWNER_CLOSE_S", 0.5)
    timing = RelayTiming(connect_timeout_s=2.0, control_timeout_s=1.0, reconnect_attempts=1)
    bounds = bounds_s(timing)
    wait = timing.startup_bound_s() + relay.STARTUP_MARGIN_S
    assert (wait, bounds["identity"]) == (33.0, 33.5)
    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(frozenset({"probe", "delete"}), record, deleted, 0.05))
    point_at(monkeypatch, port)
    (exit_code, report), elapsed = within(bounds["verify"] + MARGIN_S, sb.main, verify_args(),
                                          what="the bound of the identity read (the owner's own OWNER_CLOSE_S)")
    assert (exit_code, report["code"], report.get("step")) == (1, "identity_unverified", "identity"), report
    assert timing.control_timeout_s + relay.OWNER_CLOSE_S - EARLY_S <= elapsed < wait + MARGIN_S, (elapsed, wait)
    assert deleted.wait(MARGIN_S) and record.count((b"DELETE", None)) == 1
    assert record[:2] == [(b"/health", False), (b"/health", True)]
    assert (b"POST", "initialize") in record and (b"POST", "tools/call") in record



# ================ cr2 (pre-review r2): a coded answer is never decoded; the token is never printed back; no log record
BOMB_DECODED = 32 * 1024 * 1024     # the decoded size of the test bombs (never more than 64 MiB: the rule of the bench)
PEAK_LIMIT = 8 * 1024 * 1024        # the traced peak of a refused bomb (decoding it would trace BOMB_DECODED at least)
# CI J0 4.4.0: on Linux, ``verify`` inspects the listener first (``inspect_listeners``): each read of
# ``/proc/net/tcp`` and ``tcp6`` is ``read(PROC_LIMIT + 1)``, for which CPython allocates (and traces) a buffer of that
# size before the read shrinks it, one read at a time. That buffer, bounded by the bridge itself and independent of
# any answer, is the only allowance added to the peak of a whole ``verify``; it is 0 where the listener is not
# inspected (macOS, Windows). Measured on the CI runners: 8 401 577 to 8 667 509 bytes, i.e. this buffer plus less
# than 0.3 MiB; reproduced on macOS by pointing the bridge at a fake ``/proc/net``.
PROC_READ_BUFFER = sb.PROC_LIMIT + 1
VERIFY_PEAK_LIMIT = PEAK_LIMIT + (PROC_READ_BUFFER if sys.platform.startswith("linux") else 0)
assert VERIFY_PEAK_LIMIT < BOMB_DECODED  # a decoded bomb (BOMB_DECODED traced at least) still lands above it


def deflate_twice(size: int) -> bytes:
    """``size`` bytes of spaces (at most 64 MiB) deflated twice: the body of a ``Content-Encoding: deflate, deflate``,
    a few KiB on the wire."""
    assert 0 < size <= 64 * 1024 * 1024
    once = zlib.compressobj(9)
    block = b" " * (1024 * 1024)
    first = b"".join(once.compress(block) for _ in range(size // len(block))) + once.flush()
    return zlib.compress(first, 9)


@contextlib.contextmanager
def traced_peak():
    """The peak of the memory ``tracemalloc`` traces (every thread) above its level at entry, while the block runs:
    ``box[0]`` after the block, in bytes."""
    started = not tracemalloc.is_tracing()
    if started:
        tracemalloc.start()
    tracemalloc.reset_peak()
    base = tracemalloc.get_traced_memory()[0]
    box: list = []
    try:
        yield box
    finally:
        box.append(tracemalloc.get_traced_memory()[1] - base)
        if started:
            tracemalloc.stop()


def coded_health(answer: bytes, record: list):
    """The guard's 401 to a ``GET /health`` without Authorization; ``answer`` (a head and a coded body) to one with
    it; then the connection closed. Records ``(request line, authorized, the Accept-Encoding asked)``."""
    async def handler(reader, writer):
        head = await _read_request(reader)
        lines = head.split(b"\r\n\r\n", 1)[0].split(b"\r\n")
        fields = {name.strip().lower(): value.strip()
                  for name, _, value in (line.partition(b":") for line in lines[1:])}
        authorized = b"authorization" in fields
        record.append((lines[0], authorized, fields.get(b"accept-encoding")))
        try:
            writer.write(answer if authorized else GUARD_HEAD)
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()
    return handler


def short_identity(monkeypatch, connect: float = 10.0) -> dict:
    """The timing of an identity read that is ANSWERED (one attempt of ``connect`` + 10 s, ``STARTUP_MARGIN_S`` and both names
    of ``OWNER_CLOSE_S`` at 0.5 s): ``bounds_s`` of it. 4.5.0 (Lot 0): 10 s, 0.5 s before: nothing is held here,
    but for the one test whose ``initialize`` is never answered (``connect``)."""
    monkeypatch.setenv("MEMORY_V4_RELAY_CONNECT_TIMEOUT_S", f"{connect:g}")
    monkeypatch.setenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "10")
    monkeypatch.setenv("MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "1")
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 0.5)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.5)
    monkeypatch.setattr(sb, "OWNER_CLOSE_S", 0.5)
    return bounds_s(RelayTiming(connect_timeout_s=connect, control_timeout_s=10.0, reconnect_attempts=1))


def test_posix_a_coded_authenticated_health_is_unrecognized_without_being_decoded(servers):
    """r1-borne-get-1 (blocking): the authenticated ``/health`` answered ``Content-Encoding: deflate, deflate`` (a few
    KiB that httpx would decode at once into ``BOMB_DECODED`` bytes, synchronously, out of the deadline's reach:
    gigabytes for a listener that wants it). The probe asks for ``identity``, sees the coding at the headers and
    never reads the body: ``unrecognized`` within its ONE deadline, the memory traced while it runs far below what
    the decoding alone allocates. The unauthenticated probe reads no body: the guard's 401 decides."""
    bomb = deflate_twice(BOMB_DECODED)
    assert len(bomb) < 64 * 1024
    head = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Encoding: deflate, deflate\r\n"
            b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(bomb))
    sock, port = bound()
    record = []
    servers.tcp(sock, coded_health(head + bomb, record))
    total = sb.PROBE_TOTAL_BOUNDS * WIDE_T
    with traced_peak() as peak:
        found, elapsed = within(total + MARGIN_S, sb.probe_health, port, "t" * 43, WIDE_T)
    assert (found, elapsed < total + MARGIN_S) == ({"outcome": "unrecognized"}, True), (found, elapsed)
    assert peak[0] < PEAK_LIMIT < BOMB_DECODED, peak
    assert record == [(b"GET /health HTTP/1.1", True, b"identity")]
    assert within(total + MARGIN_S, sb.probe_unauthenticated, port, WIDE_T)[0] == "guard"


@pytest.mark.parametrize("coded", ["initialize", "probe"])
def test_posix_a_coded_mcp_answer_ends_the_identity_read_at_once_without_being_decoded(coded, isolated, monkeypatch,
                                                                                         servers):
    """r1-borne-get-2 (blocking): the identity read (the relay's client ``auth.http_client`` and the mcp SDK, which
    reads an answer whole, decoded, without a cap) against a memory server whose answer to ``initialize`` (JSON), or
    to the store probe (server-sent events), is ``deflate, deflate``: refused at its headers
    (``auth.refuse_coded_answer``), never read nor decoded. The attempt ends at once as a lost transport,
    ``upstream_unavailable`` at the identity step, within the bound of the identity read; the memory traced while
    ``verify`` runs stays far below the decoded size. One attempt, short timing (``short_identity``); ``verify`` runs
    in a thread joined with its bound plus a margin."""
    bounds = short_identity(monkeypatch)
    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(frozenset(), record, deleted, 0.05, coded=frozenset({coded}),
                                       bomb=deflate_twice(BOMB_DECODED)))
    point_at(monkeypatch, port)
    with traced_peak() as peak:
        (exit_code, report), elapsed = within(bounds["verify"] + MARGIN_S, sb.main, verify_args(),
                                              what="the bound of the identity read")
    assert (exit_code, report["code"], report.get("step")) == (1, "upstream_unavailable", "identity"), report
    assert elapsed < bounds["identity"] + MARGIN_S, (elapsed, bounds)
    assert peak[0] < VERIFY_PEAK_LIMIT, peak  # PEAK_LIMIT, plus the Linux listener read only (VERIFY_PEAK_LIMIT)
    assert record[:2] == [(b"/health", False), (b"/health", True)] and (b"POST", "initialize") in record
    assert ((b"POST", "tools/call") in record) is (coded == "probe")


ECHOES = {"health-version": ("health", "health_unrecognized"), "server-version": ("version", "identity_unverified"),
          "store": ("store", "identity_unverified"), "store-pinned": ("store", "identity_unverified")}


@pytest.mark.parametrize("echo", sorted(ECHOES))
def test_posix_a_received_value_that_carries_the_token_is_refused_and_never_printed(echo, isolated, tmp_path,
                                                                                    monkeypatch, servers):
    """r1-borne-get-3: a listener that received the token (the threat model admits it) sends it back as the version of
    the authenticated ``/health``, as the server's version, or as the store id (pinned or not). ``verify`` refuses
    (``health_unrecognized``, ``identity_unverified``) with a fixed message BEFORE the comparison with
    ``--expect-store-instance-id`` and before ``next`` (a pinned command: an argv): the token is nowhere in the
    report. The token here has no ``_``: ``shown`` and ``valid_store_id`` would print it as received (the worst case,
    about half the tokens)."""
    token = "Tk" + uuid.uuid4().hex + uuid.uuid4().hex[:10]
    assert sb.shown(token) == token and relay.valid_store_id(token)
    path = tmp_path / "echo.token"
    auth.write_secret_file(path, (token + "\n").encode("ascii"))
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(path))
    field, code = ECHOES[echo]
    health = json.dumps({"ok": True, "server": "memory-os-v4", "transport": "http", "engine_loaded": True,
                         "version": token if field == "health" else __version__}).encode()
    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(frozenset(), record, deleted, 0.05, health=health,
                                       version=token if field == "version" else __version__,
                                       store=token if field == "store" else STORE))
    point_at(monkeypatch, port)
    expected = STORE if echo == "store-pinned" else None
    (exit_code, report), _ = within(bounds_s(RelayTiming())["verify"] + MARGIN_S, sb.main, verify_args(expected))
    assert (exit_code, report["code"], report["step"]) == (1, code, "health" if field == "health" else "identity")
    assert token not in json.dumps(report) and "next" not in report and "identity" not in report, report
    assert "carries the token back (the value is never printed)" in report["error"]


def test_posix_the_bridge_emits_no_log_record_while_it_runs_and_logging_comes_back_after(isolated, monkeypatch,
                                                                                         servers, caplog):
    """r1-borne-get-3: the answer to ``initialize`` is not JSON (it carries ``MARK``): the mcp SDK logs "Error parsing
    JSON response" with a traceback that holds the received bytes, httpx logs each request; with nothing configured
    (the CLI configures nothing) ``logging.lastResort`` prints them on standard error. While the command runs, no
    record is emitted at all (``relay.silenced_logging``, process-wide): ``connect_timeout`` at the identity step,
    no record captured, ``MARK`` nowhere; logging is back after the command. Over a real child process (standard
    error itself): ``test_cli_bridge_440``."""
    import logging

    bounds = short_identity(monkeypatch, connect=1.0)     # the SDK drops that answer: this bound ends it
    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(frozenset(), record, deleted, 0.05, initialize=b"not json " + MARK.encode()))
    point_at(monkeypatch, port)
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    (exit_code, report), _ = within(bounds["verify"] + MARGIN_S, sb.main, verify_args())
    assert (exit_code, report["code"], report["step"]) == (1, "connect_timeout", "identity"), report
    assert caplog.records == [] and MARK not in caplog.text and MARK not in json.dumps(report)
    assert (b"POST", "initialize") in record
    logging.getLogger("mcp.cr2-witness").warning("after the command")
    assert [item.getMessage() for item in caplog.records] == ["after the command"]


# ------------------------------------------------------------------- cr2-complement (adversarial review of cr2-fix)
ECHO_RUN = 24           # the documented run (SSH_BRIDGE_v1.md, section 2); ``sb.TOKEN_ECHO_RUN`` is pinned to it
PRINTED_RUN = 16        # a report is checked stricter: no 16 consecutive characters of the token anywhere in it


def echo_token() -> str:
    """A token-shaped FAKE (43 characters, no ``_``): ``shown`` and ``valid_store_id`` print it, and any run of it, as
    received (the worst case)."""
    token = "Tk" + uuid.uuid4().hex + uuid.uuid4().hex[:9]
    assert len(token) == 43 and sb.shown(token) == token and relay.valid_store_id(token)
    return token


def echoes(token: str) -> dict:
    """What a listener that holds ``token`` may send back: the whole copy (refused before cr2-complement too), then the
    trivial changes that a literal test let through (r1-borne-get-3 bypass): one character cut at the end or at the
    start, a prefix, two halves around a dot, upper case, a run of ``ECHO_RUN`` characters inside other text."""
    run = ECHO_RUN
    return {"whole": token, "minus-last": token[:-1], "minus-first": token[1:], "prefixed": "x" + token[:-1],
            "halves": token[:22] + "." + token[22:], "upper": token.upper(), "run": "v4-" + token[9:9 + run] + "-x"}


def holds_a_run(token: str, text: str) -> bool:
    """``text`` holds ``PRINTED_RUN`` consecutive characters of the token, case ignored (what a report may never)."""
    folded, secret, run = text.casefold(), token.casefold(), PRINTED_RUN
    return any(secret[start:start + run] in folded for start in range(len(secret) - run + 1))


def readable(token: str, text) -> bool:
    """The WHOLE token can be read back from ``text`` by deleting characters (case ignored): a leak."""
    if not isinstance(text, str):
        return False
    rest = iter(text.casefold())
    return all(character in rest for character in token.casefold())


def interleaved(token: str) -> dict:
    """cr3 (C1): the token sent back cut into pieces of 15 separated by a dot, a letter of its own alphabet, a space or
    a hyphen, or with a dot after each of its characters (every other character): no 16 consecutive characters of it,
    the whole of it in order. A literal run (cr2-complement) let each of them through. The letter is a hex letter of
    ``echo_token`` other than its neighbours at both cuts (so that no run of 16 forms across a cut)."""
    pieces = [token[start:start + 15] for start in range(0, len(token), 15)]
    letter = next(c for c in "abcdef" if c not in {token[14], token[15], token[29], token[30]})
    return {"pieces15-dot": ".".join(pieces), "pieces15-alphabet": letter.join(pieces),
            "pieces15-space": " ".join(pieces), "pieces15-dash": "-".join(pieces), "every-other": ".".join(token)}


# A FIXED fake token (43 characters, no "_"): the declared limit is pinned on it, never on a random draw.
LIMIT_TOKEN = "Tk" + "3f9a1c7e5b2d8046" + "c1e7a9f3b5d20864" + "9a3c1e7f5"


def test_posix_carries_recognizes_a_run_of_the_token_case_ignored_and_states_its_limit():
    """r1-borne-get-3, cr2-complement, cr3: ``_carries`` is true for a value that holds ``TOKEN_ECHO_RUN`` (24)
    consecutive characters of the token in order, case ignored, whatever lies between them: the whole copy, every
    trivial change of ``echoes`` and every interleaved copy (``interleaved``: pieces of 15, a character inserted after
    each one); false for 23 (the boundary, between two characters outside the token's alphabet), for a copy reordered
    or encoded otherwise (the declared limit, ``SSH_BRIDGE_v1.md``: reversed, pieces in reverse order, base64, hex, on
    the fixed ``LIMIT_TOKEN``), for each half of it (cr3-complement: a copy spread over two values, each checked alone)
    and for it deprived of one character at a position that every window of ``TOKEN_ECHO_RUN`` holds (cr3-complement:
    only there, 19 to 23), for the store ids the server creates (uuid4 hex) and for anything that is not a
    string."""
    import base64

    token = echo_token()
    assert sb.TOKEN_ECHO_RUN == ECHO_RUN
    for name, value in {**echoes(token), **interleaved(token)}.items():
        assert sb._carries(token, value) is True, name
    assert sb._carries(token, "x" + token[5:5 + 24] + "z") is True
    assert sb._carries(token, "x" + token[5:5 + 23] + "z") is False
    assert sb._carries(token, token[:15] + "." + token[15:30] + "." + token[30:]) is True     # cr3: no longer a limit
    limit = LIMIT_TOKEN
    assert len(limit) == 43 and sb._carries(limit, limit) is True
    for value in (limit[::-1], ".".join(reversed([limit[start:start + 12] for start in range(0, 43, 12)])),
                  base64.b64encode(limit.encode()).decode(), limit.encode().hex()):
        assert sb._carries(limit, value) is False, value                                    # the declared limit
    halves = (limit[:22], limit[22:])                                   # cr3-complement: the rest of the limit
    assert max(map(len, halves)) < ECHO_RUN and not any(sb._carries(limit, half) for half in halves)
    assert sb._carries(limit, "".join(halves)) is True
    deprived = [cut for cut in range(len(limit)) if not sb._carries(limit, limit[:cut] + limit[cut + 1:])]
    assert deprived and set(deprived) <= set(range(len(limit) - ECHO_RUN, ECHO_RUN)), deprived
    for _ in range(1000):
        assert sb._carries(token, uuid.uuid4().hex) is False and sb._carries(token, str(uuid.uuid4())) is False
    assert sb._carries(token, None) is False and sb._carries(token, 42) is False


def test_posix_the_declared_limit_each_received_value_is_checked_alone(isolated, no_network):
    """cr3-complement (declared limit, ``SSH_BRIDGE_v1.md`` section 2, Point B): each received value is checked
    alone, so the fixed ``LIMIT_TOKEN`` sent back in two halves (22 and 21 characters, each below ``TOKEN_ECHO_RUN``)
    as the store id and the server's version is ``bridge_verified`` and reads across the printed values. Pinned so that
    a change of the check changes the documentation with it. Through the seams: no network."""
    limit = LIMIT_TOKEN
    identity = ("ok", relay.UpstreamIdentity("memory-os-v4", limit[22:], limit[:22]))
    exit_code, report = sb.main(verify_args(), **verify_seams([], token=limit, identity=identity))
    assert (exit_code, report["code"]) == (0, "bridge_verified"), report
    assert report["identity"]["store_instance_id"] + report["identity"]["server_version"] == limit


@pytest.mark.parametrize("field", ["store", "store-pinned", "server-version", "health-version"])
@pytest.mark.parametrize("echo", ["pieces15-dot", "pieces15-alphabet", "pieces15-space", "pieces15-dash",
                                  "every-other"])
def test_posix_an_interleaved_copy_of_the_token_is_refused_or_never_printed(field, echo, isolated, no_network):
    """cr3 (C1, counter-verification of cr2-complement): a listener that holds the token sends it back interleaved
    (``interleaved``) as the store id (pinned or not), the server's version or the version of ``/health``. Before cr3
    (a literal run of 16) ``verify`` answered ``bridge_verified`` (or ``store_identity_mismatch``) and printed the
    WHOLE token, readable by deleting the separators, in the report and in the pinned command of ``next`` (an argv).
    Now: a value printed as received (the store id; a version that ``shown`` keeps) is refused with the fixed message
    (``identity_unverified``, ``health_unrecognized``) before the comparison and ``next``; a version ``shown`` does
    not keep (a space, more than 64 characters) is printed ``unknown``. Either way the token cannot be read back from
    any received value of the report nor from ``next``, and no 16 consecutive characters of it are in the report.
    Through the seams: no network."""
    token = echo_token()
    value = interleaved(token)[echo]
    assert readable(token, value) and not holds_a_run(token, value) and relay.valid_store_id(value)
    calls: list = []
    health = {"outcome": "ok", "engine_loaded": True,
              "version": sb.shown(value) if field == "health-version" else __version__}
    identity = ("ok", relay.UpstreamIdentity("memory-os-v4", value if field == "server-version" else __version__,
                                             value if field.startswith("store") else STORE))
    exit_code, report = sb.main(verify_args(STORE if field == "store-pinned" else None),
                                **verify_seams(calls, token=token, health=health, identity=identity))
    printed_as_received = field.startswith("store") or sb.shown(value) == value
    if printed_as_received:
        code = "health_unrecognized" if field == "health-version" else "identity_unverified"
        assert (exit_code, report["code"], report["step"]) == (1, code, "health" if field == "health-version"
                                                               else "identity"), report
        assert "carries the token back (the value is never printed)" in report["error"]
        assert "next" not in report and "identity" not in report, report
        assert calls[-1] == ("health" if field == "health-version" else "identity"), calls
    else:
        assert field.endswith("version") and echo in ("pieces15-space", "every-other"), (field, echo)
        assert (exit_code, report["code"]) == (0, "bridge_verified"), report
        assert (report["health"]["version"] if field == "health-version"
                else report["identity"]["server_version"]) == "unknown"
    received = [report.get("identity", {}).get("store_instance_id"), report.get("identity", {}).get("server_version"),
                report.get("health", {}).get("version"), " ".join(report.get("next", []))]
    assert not any(readable(token, text) for text in received), report
    assert not holds_a_run(token, json.dumps(report)), report


def test_posix_a_store_id_the_server_creates_is_never_taken_for_the_token(isolated, no_network):
    """cr3 (C1): the subsequence check refuses nothing ordinary: 200 store ids as the server creates them (uuid4 hex),
    pinned or not, each with a fresh fake token, are ``bridge_verified`` and printed as received."""
    for _ in range(200):
        token, store = echo_token(), uuid.uuid4().hex
        for expected in (None, store):
            exit_code, report = sb.main(verify_args(expected), **verify_seams(
                [], token=token, identity=("ok", relay.UpstreamIdentity("memory-os-v4", __version__, store))))
            assert (exit_code, report["code"], report["identity"]["store_instance_id"]) == (0, "bridge_verified",
                                                                                           store), report


@pytest.mark.parametrize("field", ["store", "store-pinned", "server-version", "health-version"])
@pytest.mark.parametrize("echo", ["minus-last", "minus-first", "prefixed", "halves", "upper", "run"])
def test_posix_a_received_value_with_a_run_of_the_token_is_refused_before_anything_is_printed(field, echo, isolated,
                                                                                              no_network):
    """r1-borne-get-3 bypass (adversarial review of cr2-fix): a listener that holds the token sends back a trivially
    changed copy (``echoes``) as the store id (pinned or not), the server's version or the version of ``/health``.
    Before cr2-complement ``verify`` answered ``bridge_verified`` (or ``store_identity_mismatch``) and printed 42 of
    the 43 characters in the report and in the pinned command of ``next`` (an argv). Now: refused with the fixed
    message, ``health_unrecognized`` or ``identity_unverified``, before the comparison and ``next``; no run of 16
    characters of the token anywhere in the report. Through the seams: no network."""
    token = echo_token()
    value = echoes(token)[echo]
    calls: list = []
    health = {"outcome": "ok", "engine_loaded": True,
              "version": sb.shown(value) if field == "health-version" else __version__}
    identity = ("ok", relay.UpstreamIdentity("memory-os-v4", value if field == "server-version" else __version__,
                                             value if field.startswith("store") else STORE))
    exit_code, report = sb.main(verify_args("0e" * 16 if field == "store-pinned" else None),
                                **verify_seams(calls, token=token, health=health, identity=identity))
    code = "health_unrecognized" if field == "health-version" else "identity_unverified"
    assert (exit_code, report["code"], report["step"]) == (1, code, "health" if field == "health-version"
                                                           else "identity"), report
    assert "carries the token back (the value is never printed)" in report["error"]
    assert not holds_a_run(token, json.dumps(report)) and "next" not in report and "identity" not in report, report
    assert calls[-1] == ("health" if field == "health-version" else "identity"), calls


ECHOES_TRUNCATED = {"health-version": ("health", "health_unrecognized"),
                    "server-version": ("version", "identity_unverified"),
                    "store": ("store", "identity_unverified"), "store-pinned": ("store", "identity_unverified")}


@pytest.mark.parametrize("echo", sorted(ECHOES_TRUNCATED))
def test_posix_a_listener_that_sends_back_the_token_cut_by_one_character_is_refused(echo, isolated, tmp_path,
                                                                                   monkeypatch, servers):
    """r1-borne-get-3 bypass, end to end (``sb.main``, a memory server of the bench on an EPHEMERAL port): the token
    cut by its last character, sent back as the version of ``/health``, the server's version or the store id
    (pinned or not). Refused (``health_unrecognized``, ``identity_unverified``) with the fixed message; no run of 16
    characters of the token in the report; no ``next``."""
    token = echo_token()
    path = tmp_path / "echo.token"
    auth.write_secret_file(path, (token + "\n").encode("ascii"))
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(path))
    field, code = ECHOES_TRUNCATED[echo]
    cut = token[:-1]
    health = json.dumps({"ok": True, "server": "memory-os-v4", "transport": "http", "engine_loaded": True,
                         "version": cut if field == "health" else __version__}).encode()
    sock, port = bound()
    record, deleted = [], threading.Event()
    servers.tcp(sock, hostile_upstream(frozenset(), record, deleted, 0.05, health=health,
                                       version=cut if field == "version" else __version__,
                                       store=cut if field == "store" else STORE))
    point_at(monkeypatch, port)
    expected = STORE if echo == "store-pinned" else None
    (exit_code, report), _ = within(bounds_s(RelayTiming())["verify"] + MARGIN_S, sb.main, verify_args(expected))
    assert (exit_code, report["code"], report["step"]) == (1, code, "health" if field == "health" else "identity")
    assert not holds_a_run(token, json.dumps(report)) and "next" not in report and "identity" not in report, report
    assert "carries the token back (the value is never printed)" in report["error"]


@pytest.mark.parametrize("framing", ["length", "chunked"])
def test_posix_the_authenticated_health_reads_at_most_64_kib_plus_one_read_raw(framing, servers):
    """docs-exactes (adversarial review of cr2-fix): what the authenticated probe reads of a plain body of 1 MiB (with
    ``Content-Length``, or chunked): more than ``BODY_LIMIT`` (64 KiB: it stops past it), at most ``BODY_LIMIT`` plus
    one read of httpcore (``READ_NUM_BYTES``, 64 KiB): 128 KiB, the figure ``SSH_BRIDGE_v1.md`` states; then
    ``unrecognized`` (the body is past the limit), within the probe's ONE deadline."""
    from httpcore._async.http11 import AsyncHTTP11Connection

    one_read = AsyncHTTP11Connection.READ_NUM_BYTES
    assert (sb.BODY_LIMIT, one_read) == (64 * 1024, 64 * 1024)
    body = b"{" + b" " * (1024 * 1024) + b"}"
    if framing == "chunked":
        payload = b"".join(b"%x\r\n" % len(body[i:i + 4096]) + body[i:i + 4096] + b"\r\n"
                           for i in range(0, len(body), 4096)) + b"0\r\n\r\n"
        head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n" \
               b"Connection: close\r\n\r\n"
    else:
        payload = body
        head = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                % len(body))
    total = sb.PROBE_TOTAL_BOUNDS * WIDE_T
    sock, port = bound()
    record = []
    servers.tcp(sock, coded_health(head + payload, record))
    (outcome, status, _authenticate, raw), _ = within(total + MARGIN_S, sb._get, port, WIDE_T, "t" * 43)
    assert (outcome, status) == ("answered", 200)
    assert sb.BODY_LIMIT < len(raw) <= sb.BODY_LIMIT + one_read, len(raw)
    found, elapsed = within(total + MARGIN_S, sb.probe_health, port, "t" * 43, WIDE_T)
    assert (found, elapsed < total + MARGIN_S) == ({"outcome": "unrecognized"}, True)


# ================== cr6 (verdict Codex 4.4.0 Lot 5 r2): ONE token, read once, for every request of ``verify``
# The blocking finding: ``verify`` filtered the received values against the token it read (T0), while the identity
# read re-read the token FILE at each (re)connection (``relay.owner``, ``relay._open``, ``auth.http_client``): a
# rotation T0 -> T1 during ``verify`` made it send T1, and a listener that sent T1 back had it printed whole
# (``identity``, ``next``, the report of ``store_identity_mismatch``). Now ``verify`` reads the file ONCE and that
# token is sent by every request (``relay.start_upstream(..., pinned_token=)``): the file is never read again.
def write_token(path: Path, token: str) -> None:
    """``token`` into ``path`` as an ATOMIC rotation does: a new 0600 file (``auth.write_secret_file``), renamed over."""
    fresh = path.with_name(path.name + "." + uuid.uuid4().hex[:8])
    auth.write_secret_file(fresh, (token + "\n").encode("ascii"))
    os.replace(fresh, path)


def link_to(link: Path, target: Path) -> None:
    """``link`` (a symbolic link to a DIRECTORY, a parent of the token file) pointed at ``target``, atomically."""
    fresh = link.with_name(link.name + "." + uuid.uuid4().hex[:8])
    os.symlink(target, fresh)
    os.replace(fresh, link)


@pytest.fixture
def token_reads(monkeypatch):
    """Every read of a token file (``auth.read_token`` and the relay's own name of it): a list, one entry a read
    (never what was read)."""
    reads: list = []
    real = auth.read_token

    def counted(path):
        reads.append(1)
        return real(path)
    monkeypatch.setattr(auth, "read_token", counted)
    monkeypatch.setattr(relay, "read_token", counted)
    return reads


def pinned_upstream(labels: dict, record: list, *, events: dict | None = None, accept: set | None = None,
                    echo: str | None = None, cut_first_probe: bool = False):
    """A memory server as ``bridge verify`` sees it (``hostile_upstream``'s protocol: ``/health``, then MCP over
    streamable HTTP/1.1 with keep-alive) that records, for each request, ``(what, label)``: ``what`` the path of
    ``/health``, the JSON-RPC method or the HTTP method, ``label`` the name in ``labels`` of the ``Authorization``
    value it carried (``"other"`` for any other value, None without one): never the value itself.

    ``events``: ``name -> action`` run in the servers' thread BEFORE the answer (a rotation, a permutation): ``health``
    (the authenticated ``/health``, once its token is checked), ``initialize1``, ``initialize2``..., ``probe1``,
    ``probe2``... (the store probes).
    ``accept``: the labels accepted (a mutable set: an action may change it), HTTP 401 Bearer for any other; None:
    any. ``echo``: ``"store"`` or ``"version"``, the token the request carried sent back as the ``store_instance_id``
    (of the probe) or as the ``serverInfo`` version (of ``initialize``): a hostile listener echoes what it received.
    ``cut_first_probe``: the first store probe answered WITHOUT ``l3-v2`` and its connection cut (the identity read
    then reconnects: a second attempt of the relay's sequence)."""
    events = {} if events is None else events
    counts = {"initialize": 0, "probe": 0}
    bearer = b"Bearer "
    guard = b"WWW-Authenticate: Bearer\r\n"

    async def answer(writer, status: bytes, body: bytes = b"", extra: bytes = b"") -> None:
        writer.write(b"HTTP/1.1 " + status + b"\r\n" + extra + b"Content-Length: %d\r\n\r\n" % len(body) + body)
        await writer.drain()

    def fire(name: str) -> None:
        action = events.get(name)
        if action is not None:
            action()

    def rpc_answer(message: dict, result: dict) -> bytes:
        return json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()

    async def handler(reader, writer):
        try:
            while True:
                head = await _read_request(reader)
                if b"\r\n\r\n" not in head:
                    return
                raw, _, body = head.partition(b"\r\n\r\n")
                lines = raw.split(b"\r\n")
                method, path = lines[0].split(b" ")[:2]
                fields = {name.strip().lower(): value.strip()
                          for name, _, value in (line.partition(b":") for line in lines[1:])}
                while len(body) < int(fields.get(b"content-length", b"0")):
                    more = await reader.read(65536)
                    if not more:
                        return
                    body += more
                authorization = fields.get(b"authorization")
                label = None if authorization is None else labels.get(authorization, "other")
                received = (authorization[len(bearer):].decode("ascii", "replace")
                            if authorization is not None and authorization.startswith(bearer) else "")
                if path == b"/health":
                    record.append(("/health", label))
                    if authorization is None:
                        await answer(writer, b"401 Unauthorized", extra=guard)
                        continue
                    refused = accept is not None and label not in accept       # checked, THEN the event
                    fire("health")
                    if refused:
                        await answer(writer, b"401 Unauthorized", extra=guard)
                        continue
                    await answer(writer, b"200 OK", HEALTH_BODY, b"Content-Type: application/json\r\n")
                    continue
                if method != b"POST":
                    record.append((method.decode("ascii"), label))
                    if accept is not None and label not in accept:
                        await answer(writer, b"401 Unauthorized", extra=guard)
                        continue
                    await answer(writer, b"200 OK" if method == b"DELETE" else b"405 Method Not Allowed")
                    continue
                message = json.loads(body)
                rpc = message.get("method")
                record.append((rpc, label))
                if rpc == "initialize":
                    counts["initialize"] += 1
                    fire(f"initialize{counts['initialize']}")
                elif rpc == "tools/call":
                    counts["probe"] += 1
                    fire(f"probe{counts['probe']}")
                if accept is not None and label not in accept:
                    await answer(writer, b"401 Unauthorized", extra=guard)
                    continue
                if "id" not in message:
                    await answer(writer, b"202 Accepted")
                    continue
                session = b"Content-Type: application/json\r\nMcp-Session-Id: bridge-440-cr6\r\n"
                if rpc == "initialize":
                    result = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {"tools": {}},
                              "serverInfo": {"name": "memory-os-v4",
                                             "version": received if echo == "version" else __version__}}
                elif rpc == "tools/list":
                    result = {"tools": [{"name": relay.PROBE_TOOL, "inputSchema": {"type": "object"}}]}
                elif rpc == "tools/call":
                    cut = cut_first_probe and counts["probe"] == 1
                    data = {"ok": True, "contract": "l3-v1" if cut else "l3-v2", "replay_permitted": False,
                            "store_instance_id": received if echo == "store" else STORE}
                    result = {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data,
                              "isError": False}
                    if cut:
                        await answer(writer, b"200 OK", rpc_answer(message, result), session)
                        return                         # the first connection cut after its refused probe
                else:
                    result = {}
                await answer(writer, b"200 OK", rpc_answer(message, result), session)
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()
    return handler


def pinned_world(tmp_path, monkeypatch, *, symlinked: bool = False) -> dict:
    """Two FAKE tokens (``echo_token``: 43 characters, no ``_``, printed as received by ``shown`` and
    ``valid_store_id``, the worst case), T0 in the token file of ``MEMORY_V4_TOKEN_FILE``, T1 ready for a rotation;
    short relay timing (``short_identity``) with TWO attempts (a reconnection). ``symlinked``: the token file is
    ``S/http.token`` with ``S`` a symbolic link to the directory ``A`` (T0) or ``B`` (T1)."""
    t0, t1 = echo_token(), echo_token()
    assert t0 != t1
    root = tmp_path / "cr6"
    if symlinked:
        auth.write_secret_file(root / "A" / "http.token", (t0 + "\n").encode("ascii"))
        auth.write_secret_file(root / "B" / "http.token", (t1 + "\n").encode("ascii"))
        link_to(root / "S", root / "A")
        path = root / "S" / "http.token"
    else:
        path = root / "cfg" / "http.token"
        auth.write_secret_file(path, (t0 + "\n").encode("ascii"))
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(path))
    short_identity(monkeypatch)
    monkeypatch.setenv("MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "2")
    timing = RelayTiming(connect_timeout_s=10.0, control_timeout_s=10.0, reconnect_attempts=2)
    bounds = bounds_s(timing)
    assert auth.read_token(path) == t0
    return {"t0": t0, "t1": t1, "path": path, "root": root, "bounds": bounds,
            "labels": {b"Bearer " + t0.encode(): "T0", b"Bearer " + t1.encode(): "T1"}}


def pinned_verdict(world: dict, record: list, reads: list, exit_code: int, report: dict) -> dict:
    """What a run of ``verify`` sent and printed, without any token in it: the labels of the ``Authorization`` values
    (``/health`` without it excepted), the number of token reads during ``verify``, whether the report holds a run of
    T1 or of T0 (``holds_a_run``, 16 characters, case ignored) or the WHOLE of either readable in it, the code."""
    text = json.dumps(report)
    sent = sorted({label for what, label in record if label is not None})
    return {"code": (exit_code, report["code"], report.get("step")), "sent": sent, "reads": len(reads),
            "T1_printed": holds_a_run(world["t1"], text) or readable(world["t1"], text),
            "T0_printed": holds_a_run(world["t0"], text) or readable(world["t0"], text)}


def run_verify(world: dict, monkeypatch, servers, handler, reads: list, expected=None) -> tuple:
    sock, port = bound()
    servers.tcp(sock, handler)
    point_at(monkeypatch, port)
    reads.clear()
    (exit_code, report), _ = within(world["bounds"]["verify"] + MARGIN_S, sb.main, verify_args(expected),
                                    what="the bound of verify")
    return exit_code, report


CR6_ECHOES = {"store": ("store", None), "store-pinned": ("store", STORE), "version": ("version", None),
              "version-pinned": ("version", STORE)}
CARRIES = "carries the token back (the value is never printed)"


@pytest.mark.parametrize("echo", sorted(CR6_ECHOES))
def test_posix_cr6_a_rotation_after_health_is_not_sent_nor_its_echo_printed(echo, isolated, tmp_path, monkeypatch,
                                                                           servers, token_reads, capsys):
    """THE blocking finding, end to end: the token file rotated T0 -> T1 (atomically) as the authenticated ``/health``
    arrives; a hostile listener sends back the token each MCP request carries, as the store id or as the server's
    version, with and without ``--expect-store-instance-id``. Before cr6: the identity read re-read the file and sent
    T1 (``initialize`` and every later request), the echo of T1 was not recognized (``_carries`` compared it with T0)
    and T1 was printed whole (``identity``, the pinned command of ``next``, or the report of
    ``store_identity_mismatch``). Now: every request of ``verify`` carries T0 (seen by the listener, on the
    ``Authorization`` header), the token file is read once, the echo (T0) is refused with the fixed message,
    nothing of T1 nor of T0 is printed (report, standard output and error)."""
    world = pinned_world(tmp_path, monkeypatch)
    field, expected = CR6_ECHOES[echo]
    record: list = []
    handler = pinned_upstream(world["labels"], record, echo=field,
                              events={"health": lambda: write_token(world["path"], world["t1"])})
    exit_code, report = run_verify(world, monkeypatch, servers, handler, token_reads, expected)
    assert pinned_verdict(world, record, token_reads, exit_code, report) == {
        "code": (1, "identity_unverified", "identity"), "sent": ["T0"], "reads": 1, "T1_printed": False,
        "T0_printed": False}, record
    assert CARRIES in report["error"] and "next" not in report and "identity" not in report
    assert auth.read_token(world["path"]) == world["t1"]                       # the rotation did happen
    assert [what for what, label in record if label is None] == ["/health"]    # only the unauthenticated probe
    assert ("initialize", "T0") in record and ("tools/call", "T0") in record     # the identity read, with T0
    out, err = capsys.readouterr()
    assert not any(holds_a_run(token, out + err) for token in (world["t0"], world["t1"]))


@pytest.mark.parametrize("server, outcome", [("expects-T0", (0, "bridge_verified", None)),
                                             ("follows-the-file", (1, "authentication_rejected", "identity"))])
def test_posix_cr6_a_rotation_after_health_gives_a_deterministic_result(server, outcome, isolated, tmp_path,
                                                                        monkeypatch, servers, token_reads):
    """The same rotation after ``/health``, no echo, against a server that accepts T0 only (``expects-T0``) or the
    token of the file as it is now (``follows-the-file``: T1 from the rotation on). Before cr6: the first was refused
    (T1 sent) and the second verified (T1 sent and accepted). Now: T0 is sent by every request, so the first is
    ``bridge_verified`` and the second a fixed refusal of the identity step (its ``initialize`` answered 401:
    ``authentication_rejected``, definitive), deterministic; the token file read once; nothing of T1 printed. A
    rotation during ``verify`` is not seen: the next ``verify`` sees it (``SSH_BRIDGE_v1.md``, section 2)."""
    world = pinned_world(tmp_path, monkeypatch)
    accept = {"T0"}

    def rotate() -> None:
        write_token(world["path"], world["t1"])
        if server == "follows-the-file":
            accept.clear()
            accept.add("T1")
    record: list = []
    handler = pinned_upstream(world["labels"], record, accept=accept, events={"health": rotate})
    exit_code, report = run_verify(world, monkeypatch, servers, handler, token_reads)
    assert pinned_verdict(world, record, token_reads, exit_code, report) == {
        "code": outcome, "sent": ["T0"], "reads": 1, "T1_printed": False, "T0_printed": False}, record
    if outcome[0] == 0:
        assert report["identity"]["store_instance_id"] == STORE
    assert ("initialize", "T0") in record


@pytest.mark.parametrize("server", ["echo", "expects-T0"])
def test_posix_cr6_a_rotation_between_two_connections_of_the_identity_read_is_not_seen(server, isolated, tmp_path,
                                                                                       monkeypatch, servers,
                                                                                       token_reads):
    """A rotation DURING the identity read, between its two connections: the server rotates the file as the first
    store probe arrives, answers it without ``l3-v2`` and cuts that connection; the relay's sequence reconnects (its
    second attempt). Before cr6: the second ``initialize`` re-read the file and carried T1 (``echo``: T1 sent back as
    the store id and printed; ``expects-T0``: refused). Now: both connections carry T0 (``echo``: the echo refused,
    fixed message; ``expects-T0``: ``bridge_verified``); the token file read once; nothing of T1 printed."""
    world = pinned_world(tmp_path, monkeypatch)
    record: list = []
    handler = pinned_upstream(world["labels"], record, cut_first_probe=True,
                              echo="store" if server == "echo" else None,
                              accept={"T0"} if server == "expects-T0" else None,
                              events={"probe1": lambda: write_token(world["path"], world["t1"])})
    exit_code, report = run_verify(world, monkeypatch, servers, handler, token_reads)
    outcome = (1, "identity_unverified", "identity") if server == "echo" else (0, "bridge_verified", None)
    assert pinned_verdict(world, record, token_reads, exit_code, report) == {
        "code": outcome, "sent": ["T0"], "reads": 1, "T1_printed": False, "T0_printed": False}, record
    assert [label for what, label in record if what == "initialize"] == ["T0", "T0"]        # two connections
    if server == "echo":
        assert CARRIES in report["error"]


@pytest.mark.parametrize("server", ["echo", "expects-T0"])
def test_posix_cr6_a_parent_symlink_permuted_during_verify_changes_nothing(server, isolated, tmp_path, monkeypatch,
                                                                           servers, token_reads):
    """The token file ``S/http.token``, ``S`` a symbolic link to the DIRECTORY ``A`` (T0) or ``B`` (T1) (the final
    component is opened ``O_NOFOLLOW``, a parent is followed): ``S`` -> ``A`` at the read of ``verify``, ``S`` ->
    ``B`` as the authenticated ``/health`` arrives, ``S`` -> ``A`` again as the first ``initialize`` arrives. Before
    cr6: the identity read opened its connection while ``S`` -> ``B`` and sent T1 (``echo``: printed as the store
    id; ``expects-T0``: refused). Now: no read of the file after the first one (a TOCTOU is impossible by
    construction), every request carries T0, the result is deterministic."""
    world = pinned_world(tmp_path, monkeypatch, symlinked=True)
    root = world["root"]
    record: list = []
    handler = pinned_upstream(world["labels"], record, echo="store" if server == "echo" else None,
                              accept={"T0"} if server == "expects-T0" else None,
                              events={"health": lambda: link_to(root / "S", root / "B"),
                                      "initialize1": lambda: link_to(root / "S", root / "A")})
    exit_code, report = run_verify(world, monkeypatch, servers, handler, token_reads)
    outcome = (1, "identity_unverified", "identity") if server == "echo" else (0, "bridge_verified", None)
    assert pinned_verdict(world, record, token_reads, exit_code, report) == {
        "code": outcome, "sent": ["T0"], "reads": 1, "T1_printed": False, "T0_printed": False}, record
    assert os.readlink(root / "S") == str(root / "A")                          # S -> A, S -> B, S -> A


@pytest.mark.parametrize("pinned", [True, False], ids=["pinned", "default"])
def test_posix_cr6_the_owner_with_a_pinned_token_never_reads_the_file_and_sees_no_rotation(pinned, isolated, tmp_path,
                                                                                          monkeypatch, servers,
                                                                                          token_reads):
    """The owner's rotation check (``relay.owner``, before each request): with ``pinned_token`` (``bridge verify``) no
    read of the token file at all, so no rotation: after a rotation T0 -> T1, a request is served on the SAME
    connection, with T0. Default (``serve``, ``memory-os-admin ui``: no ``pinned_token``), unchanged: the file is read
    at the connection and before the request, the rotation is seen, the owner reconnects before the request (never a
    replay) and the new connection carries T1. Through ``relay.start_upstream`` (journal off) against the server of
    the bench."""
    import anyio

    world = pinned_world(tmp_path, monkeypatch)
    relay.configure_from_env()
    record: list = []
    sock, port = bound()
    servers.tcp(sock, pinned_upstream(world["labels"], record))
    point_at(monkeypatch, port)
    settings = OpsSettings.from_env()

    async def scenario() -> object:
        async with anyio.create_task_group() as group:
            options = {"pinned_token": world["t0"]} if pinned else {}
            try:
                upstream, _durable, _state, init = await relay.start_upstream(settings, group, journal=False,
                                                                              **options)
                assert not isinstance(init, BaseException), relay.error_code(init)
                write_token(world["path"], world["t1"])

                async def listed(session):
                    return await session.list_tools()
                tools = await upstream.control(listed)
                await upstream.aclose()
                return [tool.name for tool in tools.tools]
            finally:
                group.cancel_scope.deadline = min(group.cancel_scope.deadline,
                                                  anyio.current_time() + relay.OWNER_CLOSE_S)

    token_reads.clear()
    names, _ = within(world["bounds"]["verify"] + MARGIN_S, anyio.run, scenario, what="the relay's bounds")
    assert names == [relay.PROBE_TOOL]
    initializes = [label for what, label in record if what == "initialize"]
    if pinned:
        assert (initializes, len(token_reads)) == (["T0"], 0), record
        assert sorted({label for _, label in record if label is not None}) == ["T0"]
    else:
        assert initializes == ["T0", "T1"] and len(token_reads) >= 3, (record, len(token_reads))
        rotated = record.index(("initialize", "T1"))                       # the reconnection before the request
        assert {label for _, label in record[:rotated] if label is not None} == {"T0"}
        assert {label for _, label in record[rotated:]} == {"T1"} and ("tools/list", "T1") in record[rotated:]


def test_posix_cr6_the_pinned_token_is_held_by_no_object_whose_text_shows_it(isolated, tmp_path, monkeypatch):
    """Where the pinned token lives: the arguments of the calls, a closure (``start_upstream``'s owner task,
    ``_identity``), the header of the HTTP client; never an object whose ``repr`` or ``str`` shows it (a
    ``functools.partial`` would: refused), never a read of the file (``auth.read_token`` fails the test), nothing on
    standard output or error. ``auth.auth_headers`` and ``auth.http_client`` without ``pinned_token`` read the file as
    before."""
    import functools
    from types import SimpleNamespace

    import anyio

    token = echo_token()

    def never(path):
        raise AssertionError("a token file was read")
    monkeypatch.setattr(auth, "read_token", never)
    monkeypatch.setattr(relay, "read_token", never)
    settings = SimpleNamespace(token_file=tmp_path / "never-read.token")
    assert auth.auth_headers(settings, pinned_token=token) == {"Authorization": "Bearer " + token}
    client = auth.http_client(settings, pinned_token=token)
    try:
        assert client.headers["authorization"] == "Bearer " + token
        assert token not in repr(client.headers) and token not in str(client.headers)
    finally:
        anyio.run(client.aclose)
    spawned, called = [], []

    class Group:
        def start_soon(self, function, *args):
            spawned.append((function, args))

    async def owner_task(*args, **kwargs):
        called.append((args, sorted(kwargs), kwargs.get("pinned_token") == token))

    async def start() -> tuple:
        return await relay.start_upstream(settings, Group(), journal=False, owner_task=owner_task,
                                          ready_timeout_s=0.01, pinned_token=token)

    upstream, durable, state, init = anyio.run(start)
    assert (upstream, durable, relay.error_code(init)) == (None, None, "connect_timeout")
    [(function, args)] = spawned
    assert not isinstance(function, functools.partial) and args[0] is settings
    for text in (repr(function), str(function), repr(args), repr(state), repr(init), str(init)):
        assert token not in text, text
    anyio.run(function, *args)
    assert called == [(args, ["pinned_token", "state"], True)]


def cr6_exits(token: str) -> dict:
    """Every exit of ``verify`` that a listener can reach, each with the token (a FAKE) planted in every value the
    listener controls there (the answer of the unauthenticated probe, the outcome and the version of ``/health``, the
    code of a failed identity read, the server's name and version, the store id, the text of an exception), through
    the seams: ``name -> (seams overrides, expected (exit code, code, step), expected argument)``."""
    ok = ("ok", relay.UpstreamIdentity("memory-os-v4", __version__, STORE))
    planted = {"health": {"outcome": "ok", "version": token, "engine_loaded": True}}

    class Planted(Exception):
        def __str__(self):
            return "planted " + token
    return {
        "probe-answer": ({"probe": token}, (1, "foreign_service", "probe"), None),
        "health-outcome": ({"health": {"outcome": token}}, (1, "health_unrecognized", "health"), None),
        "health-version": (planted, (1, "health_unrecognized", "health"), None),
        "health-version-interleaved": ({"health": {"outcome": "ok", "version": ".".join(token), "engine_loaded": True}},
                                       (1, "health_unrecognized", "health"), None),
        "identity-failed-code": ({"identity": ("failed", token)}, (1, "upstream_unavailable", "identity"), None),
        "identity-raises": ({"identity": Planted()}, (1, "bridge_failed", "internal"), None),
        "identity-raises-group": ({"identity": ExceptionGroup("planted " + token, [Planted()])},
                                  (1, "bridge_failed", "internal"), None),
        "health-raises": ({"health": Planted()}, (1, "bridge_failed", "internal"), None),
        "server-name": ({"identity": ("ok", relay.UpstreamIdentity(token, __version__, STORE))},
                        (1, "upstream_not_memory_os", "identity"), None),
        "store-invalid": ({"identity": ("ok", relay.UpstreamIdentity("memory-os-v4", __version__, token + "\n"))},
                          (1, "identity_unverified", "identity"), None),
        "store": ({"identity": ("ok", relay.UpstreamIdentity("memory-os-v4", __version__, token))},
                  (1, "identity_unverified", "identity"), None),
        "store-pinned": ({"identity": ("ok", relay.UpstreamIdentity("memory-os-v4", __version__, token))},
                         (1, "identity_unverified", "identity"), STORE),
        "server-version": ({"identity": ("ok", relay.UpstreamIdentity("memory-os-v4", token, STORE))},
                           (1, "identity_unverified", "identity"), None),
        "server-version-pinned": ({"identity": ("ok", relay.UpstreamIdentity("memory-os-v4", token, STORE))},
                                  (1, "identity_unverified", "identity"), STORE),
        "verified": ({"identity": ok}, (0, "bridge_verified", None), None),
        "verified-pinned": ({"identity": ok}, (0, "bridge_verified", None), STORE),
        "mismatch": ({"identity": ok}, (1, "store_identity_mismatch", "identity"), "0e" * 16),
    }


@pytest.mark.parametrize("name", sorted(cr6_exits("t" * 43)))
def test_posix_cr6_no_exit_of_verify_prints_a_received_value_unfiltered(name, isolated, no_network):
    """Vérification 2 (cr6): each exit of ``verify`` a listener can reach (refusals, the identity's relay codes, a
    foreign exception and a group of them, ``bridge_verified`` pinned or not, ``store_identity_mismatch``), the token
    planted in every value the listener controls there: the report holds no 16 consecutive characters of the token
    (``holds_a_run``) and the token cannot be read back from it (``readable``); a received value is either refused
    before it is printed (``_carries`` against THE token sent), reduced (``shown``, a code of a closed list,
    ``diagnostics.exception_label``) or not printed. Through the seams: no network."""
    token = echo_token()
    overrides, outcome, expected = cr6_exits(token)[name]
    calls: list = []
    seams = verify_seams(calls, token=token)
    for seam, value in overrides.items():
        seams[seam] = recorder(calls, seam, value)
    exit_code, report = sb.main(verify_args(expected), **seams)
    text = json.dumps(report)
    assert ((exit_code, report["code"], report.get("step")), holds_a_run(token, text), readable(token, text)) == (
        outcome, False, False), name
    if report["code"] == "bridge_failed":
        assert report["error"] in ("other", "ExceptionGroup", "Exception"), report


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
def test_posix_cr6_an_empty_pinned_token_is_refused_before_anything_is_sent():
    """cr6-verif (point B 2): a pinned token is never empty. ``auth_headers`` and ``relay._open`` refuse ``""`` like an
    absent token file (``token_missing: nothing sent``), before any client or connection is created; ``None`` keeps
    the default wiring (the file is read)."""
    import anyio

    with pytest.raises(SecretFileError, match="token_missing: nothing sent"):
        auth.auth_headers(None, pinned_token="")

    async def open_empty():
        async with relay._Connection() as stack:
            await relay._open(stack, None, pinned_token="")

    with pytest.raises(SecretFileError, match="token_missing: nothing sent"):
        anyio.run(open_empty)


for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
