"""4.4.0, Lot 5 (SSH bridge V1 hardened; contract Chantier 4, D13; arbitrages P1-P7): the relay's bounds, bounded
reconnection, store identity and wiring, PURE.

The REAL ``owner``, ``Relay``, ``DurableRelay``, ``start_upstream``, ``probe_store_identity`` and ``serve`` of
``memory_os_v4.ops.relay`` run against a fake upstream behind ``relay._open`` (one fake session per connection, the
"server behind the port" switchable between two stores, as a silent TCP reconnection through a tunnel would be). The
pauses of the bounded sequence (``relay._backoff_wait``) are recorded and instantaneous, the jitter (``relay._jitter``)
is fixed, the TCP liveness watch (``relay._port_alive``) answers True: no network, no store, no model, no process, no
real sleep used to synchronise. Portable (Windows included), independent of the time zone (no date anywhere).

Absorbs the store cases B1-B9 of the Lot 5 critique as the arbitrages decided them: B4 fail-closed (P5), B6 through
the probe before every request (X7), B8 A17 unchanged (P7), B9 equality over every field of ``UpstreamIdentity`` (P2).

cr1b (adversarial review): ``serve`` bounds the exit of its owner task (``relay.OWNER_CLOSE_S``, a deadline on its task
group, the statement of ``bridge verify`` and ``memory-os-admin ui``) after a failed start AND after its stdio session,
against an upstream whose connection is never closed (the close held as a dripped ``DELETE`` would hold it); a mutation
answered before the end stays journaled ``completed``; ``OPERATIONS.md`` states the worst cases from the constants. The
waits there are the code's own bounds, shortened (each run under ``anyio.fail_after``: without the deadline a test
fails, never hangs). The same, over real HTTP against a dripping server: ``test_ssh_bridge_440.py``.

cr2 (pre-review r2): the hand-over of a message to the transport is bounded (``relay._BoundedWrite``: a 408
``call_timeout`` for a message of the owner, an answer of the session's receive loop dropped, both at ``CALL_TIMEOUT_S``)
and wired into ``relay._open``; the clients of the server ask for ``Accept-Encoding: identity`` and refuse a coded
answer at its headers (``auth.http_client``). Over real HTTP: ``test_relay_tunnel_faults_440.py``.
"""
from __future__ import annotations

import ast
import functools
import inspect
import json
import random
import re
from contextlib import asynccontextmanager
from dataclasses import FrozenInstanceError, dataclass
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import anyio
import httpx
import mcp.types as types
import pytest
from mcp import ClientSession
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import McpError
from mcp.shared.message import SessionMessage

import ui_client_440 as ui
from virtual_clock_450 import VirtualClock
from memory_os_v4.idempotency import raw_args_sha256
from memory_os_v4.ops import admin_ui, durable_relay, relay, request_journal, settings as ops_settings
from memory_os_v4.ops.auth import SecretFileError
from memory_os_v4.ops.durable_relay import MUTATIONS, READS, DurableRelay, PreflightRefusal
from memory_os_v4.ops.settings import RELAY_TIMING_ENV, OpsSettings, RelayTiming, RelayTimingError

# 4.5.0 (Lot 0): everything here runs in this process on in-memory streams, so every duration is read on a VIRTUAL clock
# (``virtual_clock_450``): the pace of the machine never decides, and a bound of the product is checked to 0.05 s.
CLOCK = VirtualClock()

NAME, VERSION = "memory-os-v4", "4.4.0-test"
STORE_A, STORE_B = "a" * 32, "b" * 32
DRAW = 0.5
CATALOG = ("memory_search", "memory_add_facts", "memory_request_status")


def result(data=None, *, error=False, text=None):
    if text is not None:
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], isError=error)
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(data))],
                                structuredContent=data, isError=error)


def attestation(store, **extra):
    return {"ok": True, "contract": "l3-v2", "store_instance_id": store, "replay_permitted": False,
            "status": "unknown", "local_journals": False, **extra}


def sdk_timeout():
    """An McpError 408 shaped as the SDK raises it from its own read timeout (raised while handling TimeoutError)."""
    try:
        try:
            raise TimeoutError
        except TimeoutError:
            raise McpError(types.ErrorData(code=408, message="Timed out while waiting for response"))
    except McpError as exc:
        return exc


# ----------------------------------------------------------------------------------------------- the fake upstream
class Upstream:
    """What listens behind the relay's URL, connection after connection. ``active``: the store answering NOW (a
    switch between two requests is a silent TCP reconnection to another server); ``opens``: per connection number,
    an exception raised by ``_open`` or the (name, version) announced; ``probes``: per probe number, a replacement
    answer (a CallToolResult, an exception, "hang", or ``("slow", seconds)``: a busy server that attests after that
    delay); ``faults``: per (tool, request_id or None), the steps of a scripted failure ("before": raise before the
    effect, "after": raise after it, "timeout": the SDK's 408). ``tools/list`` answers ``CATALOG`` (no store)."""

    def __init__(self, store=STORE_A):
        self.active = store
        self.opens: dict = {}
        self.probes: dict = {}
        self.faults: dict = {}
        self.connections = 0
        self.calls: list = []          # (connection, tool, arguments)
        self.served_on: list = []      # (tool, store) of every call that is not the status tool
        self.effects: dict = {}        # (store, request_id) -> executions of the mutation
        self.receipts: dict = {}       # (store, request_id) -> receipt
        self.opened, self.closed = [], []
        self.probe_count = 0
        self.dying = anyio.Event()     # step "die": the transport of the connection dies under the call
        # 4.5.0 (Lot 2, v5): the filter of the stdio relay before each attempt (``relay._require_memory_server``): per
        # connection number about to be opened, an exception it raises (nothing sent); ``filtered``: its calls.
        self.guards: dict = {}
        self.filtered: list = []

    async def guard(self, settings, *, known=True):
        self.filtered.append((self.connections, known))
        failure = self.guards.get(self.connections)
        if failure is not None:
            raise failure

    def count(self, tool, store=None):
        return sum(1 for _, name, _ in self.calls if name == tool)

    def executions(self, request_id):
        return sum(count for (store, rid), count in self.effects.items() if rid == request_id)

    async def open(self, stack, settings):
        if relay.read_token(settings.token_file) is None:
            raise SecretFileError("token_missing: nothing sent")
        number = self.connections
        self.connections += 1
        behaviour = self.opens.get(number)
        if callable(behaviour) and not isinstance(behaviour, type):
            behaviour = behaviour()
        if isinstance(behaviour, BaseException):
            raise behaviour
        name, version = behaviour if isinstance(behaviour, tuple) else (NAME, VERSION)

        @asynccontextmanager
        async def lifetime():
            self.opened.append(number)
            try:
                yield
            finally:
                self.closed.append(number)

        await stack.enter_async_context(lifetime())
        init = SimpleNamespace(serverInfo=SimpleNamespace(name=name, version=version), instructions=None,
                               capabilities=types.ServerCapabilities())
        return FakeSession(self, number), init


class FakeSession:
    def __init__(self, upstream: Upstream, number: int):
        self.upstream, self.number = upstream, number

    async def call_tool(self, name, arguments=None):
        upstream, args = self.upstream, dict(arguments or {})
        upstream.calls.append((self.number, name, args))
        store = upstream.active
        if name == "memory_request_status" and not args:
            number = upstream.probe_count
            upstream.probe_count += 1
            answer = upstream.probes.get(number)
            if answer == "hang":
                await anyio.sleep_forever()
            if isinstance(answer, tuple) and answer[0] == "slow":   # the engine lock held by another client
                with anyio.move_on_after(answer[1]):
                    await anyio.Event().wait()
                return result(attestation(store))
            if isinstance(answer, BaseException):
                raise answer
            if answer is not None:
                return answer
            return result(attestation(store))
        if name == "memory_request_status" and "operation" in args:
            operation = "memory_consolidate" if args["operation"] == "memory_compact" else args["operation"]
            return result(attestation(store, scope='["project", "p"]', operation=operation,
                                      raw_args_sha256=raw_args_sha256(args["arguments"])))
        if name == "memory_request_status":
            receipt = upstream.receipts.get((store, args.get("request_id")), {"status": "not_found"})
            return result(attestation(store, request_id=args.get("request_id"), **receipt))
        upstream.served_on.append((name, store))
        steps = upstream.faults.get((name, args.get("request_id")))
        step = steps.pop(0) if steps else None
        if step == "before":
            raise ConnectionError("cut before the server applied it")
        if step == "timeout":
            raise sdk_timeout()
        if name in MUTATIONS:
            key = (store, args.get("request_id"))
            upstream.effects[key] = upstream.effects.get(key, 0) + 1
            upstream.receipts[key] = {"status": "completed", "result": {"ok": True, "effect": upstream.effects[key]}}
            if step == "after":
                raise ConnectionError("cut after the server applied it")
            if step == "die":
                upstream.dying.set()
                await anyio.sleep_forever()
            return result({"ok": True, "effect": upstream.effects[key]})
        if step == "after":
            raise ConnectionError("cut after the server answered")
        return result({"ok": True, "tool": name, "store": store})

    async def list_tools(self):
        self.upstream.calls.append((self.number, "tools/list", {}))
        return types.ListToolsResult(tools=[types.Tool(name=name, inputSchema={"type": "object"}) for name in CATALOG])


@dataclass
class World:
    upstream: Upstream
    settings: OpsSettings
    pauses: list
    tokens: list


@pytest.fixture
def world(tmp_path, monkeypatch):
    port = ui.free_port()                 # never listened to: the fake upstream has no port
    assert port != ui.PRODUCTION_PORT
    monkeypatch.setenv("MEMORY_V4_URL", f"http://127.0.0.1:{port}/mcp/")
    monkeypatch.setenv("MEMORY_V4_RELAY_JOURNAL_DIR", str(tmp_path / "ops" / "relay"))
    for name, *_ in RELAY_TIMING_ENV:
        monkeypatch.delenv(name, raising=False)
    settings = OpsSettings(url=f"http://127.0.0.1:{port}/mcp/", token_file=tmp_path / "token",
                           store_dir=tmp_path / "store", backup_dir=tmp_path / "backup", backup_key=tmp_path / "key",
                           ops_dir=tmp_path / "ops", service_label=None)
    upstream, pauses, tokens = Upstream(), [], ["token-1"]

    async def pause(delay, abandoned):
        pauses.append(delay)

    async def alive(_settings):
        return True

    monkeypatch.setattr(relay, "_open", upstream.open)
    monkeypatch.setattr(relay, "_require_memory_server", upstream.guard)     # 4.5.0: the guard of this fake upstream
    monkeypatch.setattr(relay, "_backoff_wait", pause)
    monkeypatch.setattr(relay, "_jitter", lambda: DRAW)
    monkeypatch.setattr(relay, "_port_alive", alive)
    monkeypatch.setattr(relay, "read_token", lambda path: tokens[-1])
    for name in ("CONNECT_TIMEOUT_S", "CONTROL_TIMEOUT_S", "CALL_TIMEOUT_S", "RECONNECT_ATTEMPTS", "BACKOFF_BASE_S",
                 "BACKOFF_MAX_S"):
        monkeypatch.setattr(relay, name, getattr(relay, name))       # restored after each test
    return World(upstream, settings, pauses, tokens)


def run(world, scenario, *, journal=True):
    """``scenario(relay, durable, state, init)`` behind ``relay.start_upstream`` (the real wiring)."""
    async def main():
        async with anyio.create_task_group() as group:
            made = await relay.start_upstream(world.settings, group, journal=journal)
            rel, durable = made[0], made[1]
            try:
                with anyio.fail_after(60):
                    return await scenario(*made)
            finally:
                if durable is not None:
                    durable.close()
                if rel is not None:
                    await rel.aclose()
    return CLOCK.run(main)


def read(name="memory_search"):
    return lambda session: session.call_tool(name, {"query": "q"})


async def fails(awaitable, match):
    with pytest.raises(Exception) as caught:
        await awaitable
    assert match in str(caught.value), str(caught.value)
    return caught.value


def no_contact_open(*_a, **_k):
    raise AssertionError("nothing may be contacted")


# =========================================================================== T1, T2: the six variables (P3)
def test_timing_defaults_and_bounds_are_accepted():
    assert RelayTiming.from_env({}) == RelayTiming() == RelayTiming(3.0, 4.0, 300.0, 4, 0.25, 2.0)
    assert [name for name, *_ in RELAY_TIMING_ENV] == [
        "MEMORY_V4_RELAY_CONNECT_TIMEOUT_S", "MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "MEMORY_V4_RELAY_CALL_TIMEOUT_S",
        "MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "MEMORY_V4_RELAY_BACKOFF_BASE_S", "MEMORY_V4_RELAY_BACKOFF_MAX_S"]
    low = {name: (str(minimum) if kind == "count" else f"{minimum:g}") for name, _, kind, _, minimum, _ in RELAY_TIMING_ENV}
    high = {name: (str(maximum) if kind == "count" else f"{maximum:g}") for name, _, kind, _, _, maximum in RELAY_TIMING_ENV}
    assert RelayTiming.from_env(low) == RelayTiming(0.5, 0.5, 1.0, 1, 0.05, 0.05)
    assert RelayTiming.from_env(high) == RelayTiming(120.0, 120.0, 3600.0, 10, 10.0, 60.0)
    assert RelayTiming.from_env({"MEMORY_V4_RELAY_CALL_TIMEOUT_S": "3600", "MEMORY_V4_RELAY_BACKOFF_BASE_S": "0.125",
                                 "MEMORY_V4_RELAY_RECONNECT_ATTEMPTS": "07"}).call_timeout_s == 3600.0
    assert RelayTiming().startup_bound_s() == pytest.approx(4 * (3 + 4) + 0.25 + 0.5 + 1.0)


@pytest.mark.parametrize("value", ["", "-1", "+3", "1e3", "nan", "inf", "Infinity", " 3", "3 ", "3s", "0", "0.0",
                                   "3.", ".5", "1_0", "0x10", "3,5", "٣", "99999", "1.2345", "121"])
def test_every_invalid_seconds_value_is_refused_by_name_only(value):
    with pytest.raises(RelayTimingError) as caught:
        RelayTiming.from_env({"MEMORY_V4_RELAY_CONNECT_TIMEOUT_S": value})
    assert caught.value.names == ("MEMORY_V4_RELAY_CONNECT_TIMEOUT_S",)
    assert str(caught.value) == "relay_settings_invalid: MEMORY_V4_RELAY_CONNECT_TIMEOUT_S"


def test_refusal_is_in_bulk_names_only_and_never_a_value():
    marker = "VALUE-MARKER-9"
    env = {"MEMORY_V4_RELAY_CALL_TIMEOUT_S": "3601", "MEMORY_V4_RELAY_RECONNECT_ATTEMPTS": "2.5",
           "MEMORY_V4_RELAY_CONTROL_TIMEOUT_S": marker, "MEMORY_V4_RELAY_CONNECT_TIMEOUT_S": "3"}
    with pytest.raises(RelayTimingError) as caught:
        RelayTiming.from_env(env)
    assert caught.value.names == ("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "MEMORY_V4_RELAY_CALL_TIMEOUT_S",
                                  "MEMORY_V4_RELAY_RECONNECT_ATTEMPTS")
    assert marker not in str(caught.value) and "3601" not in str(caught.value)
    for count in ("0", "11", "-1", "1.0", "100"):
        with pytest.raises(RelayTimingError):
            RelayTiming.from_env({"MEMORY_V4_RELAY_RECONNECT_ATTEMPTS": count})
    with pytest.raises(RelayTimingError) as caught:        # base above the maximum: both named
        RelayTiming.from_env({"MEMORY_V4_RELAY_BACKOFF_BASE_S": "3", "MEMORY_V4_RELAY_BACKOFF_MAX_S": "2"})
    assert caught.value.names == ("MEMORY_V4_RELAY_BACKOFF_BASE_S", "MEMORY_V4_RELAY_BACKOFF_MAX_S")
    assert ops_settings.relay_timing_refusal(("A", "B")) == "relay_settings_invalid: A, B; nothing was contacted"


def test_timing_variables_stay_out_of_relay_env():
    from memory_os_v4.ops import quickstart

    names = {name for name, *_ in RELAY_TIMING_ENV}
    assert len(names) == 6 and all(name.startswith("MEMORY_V4_RELAY_") for name in names)
    assert not names & set(quickstart.RELAY_ENV) and len(quickstart.RELAY_ENV) == 4       # C4 of Lot 4


def test_relay_main_refuses_invalid_timing_before_anything(world, monkeypatch, capsys):
    called = []
    monkeypatch.setattr(relay, "_open", lambda *a: called.append("_open"))
    monkeypatch.setattr(relay, "read_token", lambda *a: called.append("read_token"))
    monkeypatch.setattr(relay.OpsSettings, "from_env", classmethod(lambda cls: called.append("settings")))
    monkeypatch.setattr(relay.anyio, "run", lambda *a, **k: called.append("run"))
    monkeypatch.setenv("MEMORY_V4_RELAY_CALL_TIMEOUT_S", "0")
    monkeypatch.setenv("MEMORY_V4_RELAY_BACKOFF_MAX_S", "SECRET-LIKE-VALUE")
    with pytest.raises(SystemExit) as caught:
        relay.main()
    assert caught.value.code == 2 and called == []
    err = capsys.readouterr().err
    assert err == ("memory-os relay: refused: relay_settings_invalid: MEMORY_V4_RELAY_CALL_TIMEOUT_S, "
                   "MEMORY_V4_RELAY_BACKOFF_MAX_S; nothing was contacted\n")
    monkeypatch.delenv("MEMORY_V4_RELAY_CALL_TIMEOUT_S")
    monkeypatch.setenv("MEMORY_V4_RELAY_BACKOFF_MAX_S", "1.5")
    monkeypatch.setenv("MEMORY_V4_RELAY_CALL_TIMEOUT_S", "12")
    relay.main()                                    # valid: configured, then settings, then the (stubbed) loop
    assert called == ["settings", "run"]
    assert (relay.CALL_TIMEOUT_S, relay.BACKOFF_MAX_S, relay.CONTROL_TIMEOUT_S) == (12.0, 1.5, 4.0)


def test_admin_ui_refuses_invalid_timing_the_same_way(world, monkeypatch):
    called = []
    monkeypatch.setattr(admin_ui, "owner", lambda *a, **k: called.append("owner"))
    monkeypatch.setattr(admin_ui.anyio, "run", lambda *a, **k: called.append("run"))
    monkeypatch.setenv("MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "0")
    with pytest.raises(admin_ui.UiRefused) as caught:
        admin_ui.main(SimpleNamespace(no_open=True, project=None), world.settings)
    assert caught.value.code == "relay_settings_invalid" and called == []
    assert caught.value.message == ("relay_settings_invalid: MEMORY_V4_RELAY_RECONNECT_ATTEMPTS; nothing was "
                                    "contacted.")


# ============================================================================== T3: the progressive pauses
def test_backoff_delays_are_exact_bounded_and_pure():
    assert relay.backoff_delays(4, 0.25, 2.0, [0, 0.5, 0.999]) == pytest.approx((0.125, 0.375, 0.9995))
    assert relay.backoff_delays(1, 0.25, 2.0, []) == ()
    assert relay.backoff_delays(6, 0.25, 2.0, [1, 1, 1, 1, 1]) == pytest.approx((0.25, 0.5, 1.0, 2.0, 2.0))
    rng = random.Random(440)
    for attempts in range(1, 11):
        draws = [rng.random() for _ in range(attempts - 1)]
        caps = [min(2.0, 0.25 * 2 ** k) for k in range(attempts - 1)]
        delays = relay.backoff_delays(attempts, 0.25, 2.0, draws)
        assert len(delays) == attempts - 1
        assert all(cap / 2 <= delay < cap for delay, cap in zip(delays, caps))
        assert sum(delays) < sum(caps) or attempts == 1
    assert sum(min(2.0, 0.25 * 2 ** k) for k in range(3)) == 1.75 < relay.CONTROL_TIMEOUT_S


def test_backoff_wait_ends_on_abandonment_or_its_delay():
    async def main():
        abandoned = anyio.Event()
        abandoned.set()
        with anyio.fail_after(5):
            await relay._backoff_wait(3600, abandoned)            # cut short at once
            await relay._backoff_wait(0, None)
    CLOCK.run(main)


# ===================================================================== T4-T8: the bounded reconnection sequence
def test_sequence_is_bounded_then_idle_then_bounded_again(world):
    up = world.upstream
    up.opens = {n: ConnectionError("down") for n in range(1, 40)}

    async def scenario(rel, durable, state, init):
        rel_state = rel.state
        assert rel_state is state and state.identity.store_instance_id == STORE_A
        world.tokens.append("token-2")                            # a rotation forces a reconnection, nothing sent
        await fails(rel.submit(read(), replay=True), "upstream_unavailable: memory-os relay: the memory server is "
                                                     "unreachable; nothing was sent.")
        assert up.connections == 1 + 4                            # N attempts, never more
        assert world.pauses == list(relay.backoff_delays(4, 0.25, 2.0, [DRAW] * 3)) == [0.1875, 0.375, 0.75]
        assert state.last_sequence == {"attempts": 4, "code": "upstream_unavailable", "delays_s": world.pauses}
        assert rel.last_error == {"code": "upstream_unavailable", "sent": False, "stage": "connecting",
                                  "replay_permitted": False}
        for _ in range(100):
            await anyio.sleep(0)
        assert up.connections == 5                                # idle: no background loop
        await fails(rel.submit(read(), replay=False), "nothing was sent")
        assert up.connections == 9 and up.count("memory_search") == 0

    run(world, scenario)


def test_two_failures_then_success_serves_once(world):
    up = world.upstream
    up.opens = {1: ConnectionError("down"), 2: httpx.ConnectError("refused")}

    async def scenario(rel, durable, state, init):
        world.tokens.append("token-2")
        answer = await rel.submit(read(), replay=False)
        assert answer.structuredContent["store"] == STORE_A and up.count("memory_search") == 1
        assert state.last_sequence["attempts"] == 3 and len(world.pauses) == 2
        assert up.count("memory_request_status") == 2            # one probe per verified connection, none twice

    run(world, scenario)


@pytest.mark.parametrize("error,code", [
    (SecretFileError("token_missing: nothing sent"), "token_missing"),
    (SecretFileError("unsafe token file"), "token_invalid"),
    (httpx.HTTPStatusError("401", request=httpx.Request("POST", "http://127.0.0.1:9/mcp/"),
                           response=httpx.Response(401)), "authentication_rejected"),
    (httpx.HTTPStatusError("403", request=httpx.Request("POST", "http://127.0.0.1:9/mcp/"),
                           response=httpx.Response(403)), "authentication_rejected"),
    (ExceptionGroup("transport", [httpx.HTTPStatusError("421", request=httpx.Request("POST", "http://127.0.0.1:9/mcp/"),
                                                        response=httpx.Response(421))]), "host_rejected"),
])
def test_definitive_codes_stop_the_sequence_at_once(world, error, code):
    up = world.upstream
    up.opens = {1: error}

    async def scenario(rel, durable, state, init):
        world.tokens.append("token-2")
        caught = await fails(rel.submit(read(), replay=True), f"{code}: ")
        if code == "host_rejected":
            assert str(caught) == f"host_rejected: {relay.HOST_REJECTED}"
            assert "SAME port number on both ends" in str(caught) and "--port 8766" in str(caught)
        assert up.connections == 2 and world.pauses == [] and state.last_sequence["attempts"] == 1
        assert caught.relay_error["code"] == code

    run(world, scenario)


def test_definitive_code_at_start_is_fail_closed_after_one_attempt(world):
    world.upstream.opens = {0: SecretFileError("token_missing: nothing sent")}

    async def scenario(rel, durable, state, init):
        assert rel is None and durable is None and relay.error_code(init) == "token_missing"
        assert world.upstream.connections == 1 and world.pauses == [] and state.identity is None

    run(world, scenario)


def test_abandoned_request_stops_the_sequence_between_attempts(world, monkeypatch):
    up = world.upstream
    up.opens = {n: ConnectionError("down") for n in range(1, 40)}
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 0.2)

    async def pause(delay, abandoned):                       # the real pause would be cut by the abandonment too
        world.pauses.append(delay)
        await abandoned.wait()

    monkeypatch.setattr(relay, "_backoff_wait", pause)

    async def scenario(rel, durable, state, init):
        world.tokens.append("token-2")
        await fails(rel.control(read("memory_status")), "control_timeout")
        assert rel.last_error == {"code": "control_timeout", "sent": False, "stage": "connecting",
                                  "replay_permitted": False}
        assert up.connections == 2 and len(world.pauses) == 1       # stopped between attempts 1 and 2
        assert up.count("memory_status") == 0

    run(world, scenario)


def test_requests_queued_during_a_losing_sequence_share_its_outcome(world, monkeypatch):
    up = world.upstream
    up.opens = {n: ConnectionError("down") for n in range(1, 40)}
    queued = anyio.Event()

    async def pause(delay, abandoned):
        world.pauses.append(delay)
        await queued.wait()

    monkeypatch.setattr(relay, "_backoff_wait", pause)

    async def scenario(rel, durable, state, init):
        world.tokens.append("token-2")
        answers, send = {}, rel._send

        async def ask(name):
            try:
                answers[name] = await rel.submit(read(), replay=True)
            except Exception as exc:  # noqa: BLE001
                answers[name] = str(exc)

        async with anyio.create_task_group() as group:
            group.start_soon(ask, "first")
            with anyio.fail_after(5):
                while not world.pauses:
                    await anyio.sleep(0)
            group.start_soon(ask, "second")
            group.start_soon(ask, "third")
            fourth = anyio.CancelScope()

            async def abandoned_one():
                with fourth:
                    await rel.submit(read(), replay=True)
            group.start_soon(abandoned_one)
            with anyio.fail_after(5):
                while send.statistics().current_buffer_used < 3:
                    await anyio.sleep(0)
            fourth.cancel()
            queued.set()
        assert set(answers) == {"first", "second", "third"}
        assert all("nothing was sent" in answer for answer in answers.values()), answers
        assert up.connections == 1 + 4 and up.count("memory_search") == 0          # N attempts, not 3N

    run(world, scenario)


# ============================================================ T9-T12, B1-B9: the store identity (P1, P2, P5)
def test_identity_is_pinned_at_start_and_a_same_store_reconnection_is_served(world):
    """B1."""
    async def scenario(rel, durable, state, init):
        assert state.identity == relay.UpstreamIdentity(NAME, VERSION, STORE_A)
        assert world.upstream.calls[0] == (0, "memory_request_status", {})    # the probe, before ready
        world.tokens.append("token-2")
        assert (await rel.submit(read(), replay=True)).structuredContent["store"] == STORE_A
        assert world.upstream.connections == 2 and not state.locked

    run(world, scenario)


def test_another_server_info_locks_without_any_request_to_it(world):
    """B5, and T9: nothing more is sent to an unexpected server."""
    world.upstream.opens = {1: (NAME, "9.9.9")}

    async def scenario(rel, durable, state, init):
        world.tokens.append("token-2")
        await fails(rel.submit(read(), replay=True), "identity_changed")
        assert [call for call in world.upstream.calls if call[0] == 1] == []
        assert state.locked and state.observed == relay.UpstreamIdentity(NAME, "9.9.9", None)
        for _ in range(2):                                  # latched: no connection, no network
            await fails(rel.control(read("memory_status")), "identity_changed")
        assert world.upstream.connections == 2 and rel.last_error["code"] == "identity_changed"

    run(world, scenario)


def test_another_store_at_reconnection_is_refused_and_latched(world):
    """B2 and T9: the carried request is never executed; later requests are refused without connecting."""
    up = world.upstream

    async def scenario(rel, durable, state, init):
        before = up.count("memory_search")
        up.active = STORE_B                                  # the tunnel now reaches another store
        world.tokens.append("token-2")
        await fails(rel.submit(read(), replay=True), "identity_changed")
        assert up.count("memory_search") == before and state.locked
        assert state.observed == relay.UpstreamIdentity(NAME, VERSION, STORE_B)
        await fails(durable.call("memory_search", {"query": "q"}), "identity_changed")
        report = (await durable.call("memory_request_status", {})).structuredContent
        connection = report["connection"]
        assert connection["last_error"]["code"] == "identity_changed" and connection["live_probe"] is False
        assert connection["upstream"]["state"] == "identity_changed"
        assert connection["upstream"]["identity"] == {"server_name": NAME, "server_version": VERSION,
                                                      "store_instance_id": STORE_A}
        assert connection["upstream"]["observed_identity"]["store_instance_id"] == STORE_B
        assert up.connections == 2 and durable.journal.records == {}

    run(world, scenario)


def test_a_silent_switch_between_two_reads_is_caught_by_the_probe_before_the_read(world):
    """T12 (P1): no reconnection of the owner at all; the TCP pool would reach the other store silently."""
    up = world.upstream

    async def scenario(rel, durable, state, init):
        assert (await rel.submit(read(), replay=True)).structuredContent["store"] == STORE_A
        up.active = STORE_B
        await fails(rel.submit(read(), replay=True), "identity_changed")
        assert [c[1] for c in up.calls] == ["memory_request_status", "memory_request_status", "memory_search",
                                            "memory_request_status"]
        assert state.locked and up.connections == 1
        await fails(durable.call("memory_status", {}), "identity_changed")           # B6: through the probe too
        assert up.count("memory_status") == 0

    run(world, scenario)


@pytest.mark.parametrize("control", [False, True])
def test_a_failed_probe_before_a_request_sends_nothing_and_the_next_one_reconnects(world, monkeypatch, control):
    """B3 and T12: "nothing was sent" (identity_unverified), nothing pinned anew, the connection is left."""
    up = world.upstream
    up.probes = {1: result(attestation(STORE_A), error=True)}
    if control:
        up.probes = {1: "hang"}
        monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 0.2)

    async def scenario(rel, durable, state, init):
        call = rel.control(read()) if control else rel.submit(read(), replay=True)
        caught = await fails(call, "control_timeout" if control else "identity_unverified: memory-os relay")
        if not control:
            assert "nothing was sent" in str(caught)
            assert rel.last_error == {"code": "identity_unverified", "sent": False, "stage": "probe",
                                      "replay_permitted": False}
        else:
            assert rel.last_error["sent"] is False and rel.last_error["stage"] == "probe"
        assert up.count("memory_search") == 0 and state.identity.store_instance_id == STORE_A
        with anyio.fail_after(5):
            while up.closed != [0]:
                await anyio.sleep(0)
        assert (await rel.submit(read(), replay=True)).structuredContent["store"] == STORE_A
        assert up.connections == 2 and up.count("memory_search") == 1

    run(world, scenario)


@pytest.mark.parametrize("answer", [
    pytest.param(result(attestation(STORE_A), error=True), id="is_error"),
    pytest.param(result({**attestation(STORE_A), "ok": False}), id="ok_false"),
    pytest.param(result({**attestation(STORE_A), "ok": "true"}), id="ok_not_bool"),
    pytest.param(result({**attestation(STORE_A), "contract": "l3-v1"}), id="contract_l3_v1"),
    pytest.param(result({k: v for k, v in attestation(STORE_A).items() if k != "contract"}), id="no_contract"),
    pytest.param(result({**attestation(STORE_A), "replay_permitted": True}), id="replay_permitted"),
    pytest.param(result({k: v for k, v in attestation(STORE_A).items() if k != "store_instance_id"}), id="no_id"),
    pytest.param(result(attestation("")), id="empty_id"),
    pytest.param(result(attestation("x" * 201)), id="id_201"),
    pytest.param(result(attestation(12)), id="id_not_str"),
    pytest.param(result(attestation("a\nb")), id="id_control"),
    pytest.param(result(attestation("a‮b")), id="id_bidi"),
    pytest.param(result(text="{not json"), id="malformed"),
    pytest.param(result(text=json.dumps(attestation(STORE_A, pad="x" * 70000))), id="text_over_64k"),
    pytest.param(result(text="[1, 2]"), id="not_object"),
    pytest.param(McpError(types.ErrorData(code=-32602, message="Unknown tool")), id="answered_error"),
    pytest.param("hang", id="hanging"),
])
def test_an_unattested_upstream_never_starts_the_relay(world, monkeypatch, answer):
    """T10, B4 and P5: fail-closed after the bounded sequence (an upstream without l3-v2 included)."""
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 0.05)
    world.upstream.probes = {n: answer for n in range(4)}

    async def scenario(rel, durable, state, init):
        assert rel is None and isinstance(init, relay.RelayConnectError)
        assert relay.error_code(init) == "identity_unverified" and state.identity is None
        assert world.upstream.connections == 4 and len(world.pauses) == 3
        assert world.upstream.closed == [0, 1, 2, 3]

    run(world, scenario)


def test_a_valid_attestation_with_unknown_keys_is_accepted():
    session = SimpleNamespace(call_tool=None)
    calls = []

    async def call_tool(name, arguments):
        calls.append((name, arguments))
        return result(attestation(STORE_A, future_key={"x": 1}, notice="text"))

    session.call_tool = call_tool
    assert CLOCK.run(relay.probe_store_identity, session) == STORE_A
    assert calls == [("memory_request_status", {})]                            # T11: no id, no arguments
    text_only = SimpleNamespace(call_tool=lambda name, arguments: _as_text(attestation(STORE_B)))
    assert CLOCK.run(relay.probe_store_identity, text_only) == STORE_B


async def _as_text(data):
    return result(text=json.dumps(data))


def test_the_probe_is_a_read_and_the_store_id_validator_is_the_only_one():
    """T11, X9."""
    assert relay.PROBE_TOOL == "memory_request_status" and relay.PROBE_TOOL in READS
    assert relay.PROBE_TOOL not in MUTATIONS
    good = ["a", "x" * 200, STORE_A, "store", "synthetic", "Ünïcødé-id:1.2"]
    bad = ["", "x" * 201, None, 12, b"bytes", "a\x00", "a\x7f", "a\x85", "a​", "a ", "a\ud800", ""]
    assert all(relay.valid_store_id(value) for value in good)
    assert not any(relay.valid_store_id(value) for value in bad)


def test_upstream_identity_is_frozen_and_compares_every_field():
    """B9 (P2): equality over every field; a field added in 4.5.0 enters the comparison."""
    identity = relay.UpstreamIdentity(NAME, VERSION, STORE_A)
    assert [f for f in identity.as_dict()] == ["server_name", "server_version", "store_instance_id"]
    assert identity == relay.UpstreamIdentity(NAME, VERSION, STORE_A)
    assert identity != relay.UpstreamIdentity(NAME, VERSION, STORE_B)
    assert identity != relay.UpstreamIdentity(NAME, "other", STORE_A)
    with pytest.raises(FrozenInstanceError):
        identity.store_instance_id = STORE_B

    @dataclass(frozen=True)
    class Extended(relay.UpstreamIdentity):
        principal: str | None = None

    assert Extended(NAME, VERSION, STORE_A, "p1") != Extended(NAME, VERSION, STORE_A, "p2")
    assert Extended(NAME, VERSION, STORE_A, "p1").as_dict()["principal"] == "p1"


def test_first_mutation_preflight_is_compared_to_the_verified_store(world):
    """B7 (P1): the first mutation of the session is attested too (before 4.4.0 only from the second one)."""
    up = world.upstream

    async def scenario(rel, durable, state, init):
        assert durable.identity is None                                  # no mutation yet in this session
        up.active = STORE_B                       # another store since the last probe; no probe before a mutation
        with pytest.raises(PreflightRefusal) as caught:
            await durable.call("memory_block_set", {"name": "n", "text": "t", "request_id": "m-1"})
        details = caught.value.details
        assert details["code"] == "identity_changed" and details["mutation_sent"] is False
        assert up.executions("m-1") == 0 and state.locked
        assert state.observed.store_instance_id == STORE_B
        assert durable.journal.records == {}
        await fails(durable.call("memory_search", {"query": "q"}), "identity_changed")

    run(world, scenario)


def test_a_journaled_mutation_is_not_probed_twice(world):
    """The mutation's own preflight attests the store (DurableRelay says verify=False); a read is probed first."""
    up = world.upstream

    async def scenario(rel, durable, state, init):
        await durable.call("memory_block_set", {"name": "n", "text": "t", "request_id": "m-2"})
        await durable.call("memory_search", {"query": "q"})
        tools = [(c[1], tuple(sorted(c[2]))) for c in up.calls[1:]]
        assert tools == [("memory_request_status", ("arguments", "operation")),
                         ("memory_block_set", ("name", "request_id", "text")),
                         ("memory_request_status", ()), ("memory_search", ("query",))]
        assert up.executions("m-2") == 1

    run(world, scenario)


def test_resources_after_a_reconnection_are_verified_and_never_uncertain(world):
    """T17, B8 and P7: A17 unchanged, RESOURCE_READ_FAILED carries identity_changed / identity_unverified."""
    up = world.upstream
    method = "resources/read"

    async def scenario(rel, durable, state, init):
        up.probes = {1: result(text="{}")}
        with pytest.raises(McpError) as caught:
            await relay.relay_read(rel, read("resource"), method=method)
        assert caught.value.error.message == relay.RESOURCE_READ_FAILED.format(code="identity_unverified",
                                                                              method=method)
        assert "uncertain" not in caught.value.error.message
        up.active = STORE_B
        world.tokens.append("token-2")
        with pytest.raises(McpError) as caught:
            await relay.relay_read(rel, read("resource"), method=method)
        assert caught.value.error.message == relay.RESOURCE_READ_FAILED.format(code="identity_changed", method=method)
        assert up.count("resource") == 0

    run(world, scenario)


def test_start_upstream_without_journal_for_the_bridge(world):
    """P6: ``journal=False`` gives no DurableRelay (no journal at all); the verified identity is in the state."""
    async def scenario(rel, durable, state, init):
        assert durable is None and rel.state is state and rel.handshake == {"name": NAME, "version": VERSION}
        assert state.identity.as_dict() == {"server_name": NAME, "server_version": VERSION,
                                           "store_instance_id": STORE_A}
        assert state.report()["state"] == "ready" and state.verifications == 1

    run(world, scenario, journal=False)
    assert not (world.settings.ops_dir / "relay").exists()


def test_start_upstream_gives_up_after_its_bound_with_connect_timeout(world):
    started = []

    async def silent_owner(settings, requests, ready, *, state):
        started.append(state)
        async with requests:
            async for _ in requests:
                pass

    async def main():
        async with anyio.create_task_group() as group:
            made = await relay.start_upstream(world.settings, group, owner_task=silent_owner, ready_timeout_s=0.05)
        return made

    rel, durable, state, init = CLOCK.run(main)
    assert (rel, durable) == (None, None) and relay.error_code(init) == "connect_timeout"
    assert started == [state]


def test_serve_is_fail_closed_and_names_the_code(world, capsys):
    """P5 through ``serve``: ``cannot reach <url>: <code>``, exit 1; 421 adds the D13 hint."""
    world.upstream.probes = {n: result(attestation(STORE_A, contract="l3-v1")) for n in range(4)}
    with pytest.raises(SystemExit) as caught:
        CLOCK.run(relay.serve, world.settings)
    assert caught.value.code == 1
    assert capsys.readouterr().err == f"memory-os relay: cannot reach {world.settings.url}: identity_unverified\n"
    rejected = httpx.HTTPStatusError("421", request=httpx.Request("POST", world.settings.url),
                                     response=httpx.Response(421))
    world.upstream.opens = {world.upstream.connections: ExceptionGroup("transport", [rejected])}
    before = world.upstream.connections
    with pytest.raises(SystemExit):
        CLOCK.run(relay.serve, world.settings)
    err = capsys.readouterr().err
    assert err == (f"memory-os relay: cannot reach {world.settings.url}: host_rejected\n"
                   f"memory-os relay: {relay.HOST_REJECTED_HINT}.\n")
    assert world.upstream.connections == before + 1


# ======================================================== P3: call_timeout from the SDK's own read timeout (408)
def test_error_codes_of_lot5():
    assert relay.error_code(sdk_timeout()) == "call_timeout"
    assert relay.error_code(ExceptionGroup("t", [sdk_timeout()])) == "call_timeout"
    assert relay.error_code(McpError(types.ErrorData(code=408, message="timed out"))) == "upstream_unavailable"
    assert relay.error_code(TimeoutError()) == "control_timeout"
    for code in relay.CONNECT_CODES:
        assert relay.error_code(relay.RelayConnectError(code)) == code
        assert str(relay.RelayConnectError(code)) == f"{code}: nothing was sent"
    assert relay.error_code(relay.IdentityChanged()) == "identity_changed"
    assert relay.DEFINITIVE_CODES == {"token_missing", "token_invalid", "authentication_rejected", "host_rejected",
                                      "identity_changed"}


def test_a_real_sdk_session_with_the_call_bound_raises_call_timeout(monkeypatch):
    """The SDK path itself (mcp 1.30.0): ``_open`` builds ``ClientSession(read_timeout_seconds=CALL_TIMEOUT_S)``;
    a server that never answers a call gives the SDK's 408, ``call_timeout``; one that never answers initialize,
    ``connect_timeout``. In-memory streams: no TCP."""
    server = Server(NAME, version=VERSION)
    release = anyio.Event()

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        await release.wait()
        return []

    @server.list_tools()
    async def list_tools():
        return []

    built = []

    class Recording(ClientSession):
        def __init__(self, *args, **kwargs):
            built.append(kwargs.get("read_timeout_seconds"))
            super().__init__(*args, **kwargs)

    def wiring(answer_initialize: bool):
        @asynccontextmanager
        async def fake_http_client(settings):
            yield None

        @asynccontextmanager
        async def fake_streamable(url, http_client=None):
            to_server, server_read = anyio.create_memory_object_stream[SessionMessage | Exception](16)
            server_write, from_server = anyio.create_memory_object_stream[SessionMessage](16)
            async with anyio.create_task_group() as group:
                if answer_initialize:
                    group.start_soon(server.run, server_read, server_write, server.create_initialization_options())
                yield from_server, to_server, None
                group.cancel_scope.cancel()
        return fake_http_client, fake_streamable

    async def main(answer_initialize):
        settings = SimpleNamespace(token_file=None, url="http://127.0.0.1:9/mcp/")
        client, streamable = wiring(answer_initialize)
        monkeypatch.setattr(relay, "http_client", client)
        monkeypatch.setattr(relay, "streamable_http_client", streamable)
        async with relay.AsyncExitStack() as stack:
            try:
                session, init = await relay._open(stack, settings)
            except relay.RelayConnectError as exc:
                return relay.error_code(exc)
            with pytest.raises(McpError) as caught:
                with anyio.fail_after(10):              # bounded: without the session's bound it would wait forever
                    await session.call_tool("memory_search", {"query": "q"})
            release.set()
            return relay.error_code(caught.value)

    monkeypatch.setattr(relay, "read_token", lambda path: "token")
    monkeypatch.setattr(relay, "ClientSession", Recording)
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", 0.2)
    monkeypatch.setattr(relay, "CONNECT_TIMEOUT_S", 0.2)
    assert CLOCK.run(main, True) == "call_timeout"
    assert built == [timedelta(seconds=0.2)]
    assert CLOCK.run(main, False) == "connect_timeout"


def test_call_timeout_is_uncertain_for_a_mutation_and_replayed_once_for_a_read(world):
    up = world.upstream
    up.faults = {("memory_block_set", "m-3"): ["timeout"], ("memory_search", None): ["timeout"]}

    async def scenario(rel, durable, state, init):
        with pytest.raises(RuntimeError) as caught:
            await durable.call("memory_block_set", {"name": "n", "text": "t", "request_id": "m-3"})
        assert "code=outcome_uncertain; outcome uncertain." in str(caught.value)
        assert rel.last_error["code"] == "call_timeout" and rel.last_error["sent"] is True
        assert [r["state"] for r in durable.journal.records.values()] == ["sending"]
        answer = await durable.call("memory_search", {"query": "q"})          # replayed once after reconnecting
        assert answer.structuredContent["tool"] == "memory_search" and up.count("memory_search") == 2
        assert up.executions("m-3") == 0 and up.count("memory_block_set") == 1          # never replayed

    run(world, scenario)


def test_a_transport_death_under_a_mutation_is_uncertain_and_never_rerun(world, monkeypatch):
    """The MCP transport surfaces a dead connection by failing its own task group, not the pending call (through a
    tunnel: the remote server died, ssh still accepts): the mutation in flight is answered "uncertain", never carried
    to the next connection, never sent again."""
    up = world.upstream
    plain = up.open

    async def open_dying(stack, settings):
        session, init = await plain(stack, settings)
        group = await stack.enter_async_context(anyio.create_task_group())

        async def killer():
            await up.dying.wait()
            raise ConnectionError("All connection attempts failed")
        if up.connections == 1:
            group.start_soon(killer)
        return session, init

    monkeypatch.setattr(relay, "_open", open_dying)
    up.faults = {("memory_block_set", "m-die"): ["die"]}

    async def scenario(rel, durable, state, init):
        with pytest.raises(RuntimeError) as caught:
            await durable.call(*_mutation("m-die"))
        assert "code=outcome_uncertain; outcome uncertain." in str(caught.value)
        assert rel.last_error["sent"] is True and rel.last_error["stage"] == "sent"
        answer = await durable.call("memory_search", {"query": "q"})            # a new connection serves reads
        assert answer.structuredContent["store"] == STORE_A and up.connections == 2
        assert up.executions("m-die") == 1 and up.count("memory_block_set") == 1
        assert [r["state"] for r in durable.journal.records.values()] == ["sending"]

    run(world, scenario)


def test_a_read_lost_twice_is_interrupted_never_uncertain(world):
    """T15."""
    up = world.upstream
    up.faults = {("memory_search", None): ["after", "after"]}

    async def scenario(rel, durable, state, init):
        caught = await fails(durable.call("memory_search", {"query": "q"}), relay.READ_INTERRUPTED)
        text = str(caught).lower()
        assert "uncertain" not in text and "mutation" not in text and up.count("memory_search") == 2

    run(world, scenario)


# ============================================================ T13, T14, T16, T18: mutations, report, journal
MUTATION = ("memory_block_set", {"name": "n", "text": "t"})


def _mutation(request_id):
    return MUTATION[0], {**MUTATION[1], "request_id": request_id}


@pytest.mark.parametrize("stage", ["E1_connect", "E2_identity", "E3_token", "E4_status", "E5_journal",
                                   "E6_before", "E6_after", "E6_timeout", "E7_completion"])
def test_mutation_failure_matrix_is_strict(world, stage):
    """T13: before the send, "not sent" (PreflightRefusal or "mutation not sent on this attempt"); from the send on,
    "outcome uncertain". Never more than one execution, never a resend after a reconnection."""
    up = world.upstream
    rid = "m-" + stage

    async def scenario(rel, durable, state, init):
        name, args = _mutation(rid)
        if stage == "E1_connect":
            up.opens = {n: ConnectionError("down") for n in range(1, 10)}
            world.tokens.append("token-2")
        elif stage == "E2_identity":
            up.active = STORE_B
            world.tokens.append("token-2")
        elif stage == "E3_token":
            world.tokens.extend(["token-2", "token-3"])
            tokens = iter(["token-3", "token-4"])
            relay.read_token = lambda path: next(tokens, "token-5")
        elif stage == "E4_status":
            up.faults = {(name, rid): ["before"]}
            with pytest.raises(RuntimeError, match="outcome uncertain"):
                await durable.call(name, args)
            original = FakeSession.call_tool

            async def broken_status(self, tool, arguments=None):
                if tool == "memory_request_status" and (arguments or {}).get("request_id"):
                    raise ConnectionError("lost during the status read")
                return await original(self, tool, arguments)
            FakeSession.call_tool = broken_status
        elif stage == "E5_journal":
            journal = durable.ledger()
            append = journal.append
            journal.append = lambda row, st: (_ for _ in ()).throw(OSError("fsync")) if st == "sending" \
                else append(row, st)
        elif stage in ("E6_before", "E6_after", "E6_timeout"):
            up.faults = {(name, rid): [stage.split("_")[1]]}
        elif stage == "E7_completion":
            journal = durable.ledger()
            append = journal.append
            journal.append = lambda row, st: (_ for _ in ()).throw(OSError("fsync")) if st == "completed" \
                else append(row, st)
        try:
            await durable.call(name, args)
            outcome = "completed"
        except PreflightRefusal as exc:
            assert exc.details["mutation_sent"] is False and exc.details["attempt_outcome"] == "not_sent"
            outcome = "refused:" + exc.details["code"]
        except RuntimeError as exc:
            text = str(exc)
            assert text.startswith(f"memory-os: request_id={rid}; code=")
            outcome = "not_sent" if "mutation not sent on this attempt." in text else (
                "uncertain" if "outcome uncertain." in text else "other:" + text)
        finally:
            FakeSession.call_tool = FakeSession._original
        return outcome

    expected = {"E1_connect": "refused:preflight_unavailable", "E2_identity": "refused:identity_changed",
                "E3_token": "refused:preflight_unavailable", "E4_status": "refused:preflight_unavailable",
                "E5_journal": "not_sent", "E6_before": "uncertain", "E6_after": "uncertain",
                "E6_timeout": "uncertain", "E7_completion": "uncertain"}
    assert run(world, scenario) == expected[stage]
    executed = up.executions(rid)
    assert executed == (1 if stage in ("E6_after", "E7_completion") else 0)
    assert up.count("memory_block_set") <= 1


FakeSession._original = FakeSession.call_tool


def test_no_mutation_is_ever_executed_twice_whatever_the_faults(world, monkeypatch, tmp_path):
    """T14: 200 FIXED seeds of fault schedules; for every seed, every request_id runs at most once and an attempt
    reported as not sent ran nothing."""
    faults = ("none", "none", "open", "probe", "before", "after", "timeout", "rotate", "switch")

    async def one(seed):
        rng = random.Random(seed)
        up = Upstream()
        monkeypatch.setattr(relay, "_open", up.open)
        settings = OpsSettings(url=world.settings.url, token_file=world.settings.token_file,
                               store_dir=world.settings.store_dir, backup_dir=world.settings.backup_dir,
                               backup_key=world.settings.backup_key, ops_dir=tmp_path / f"ops-{seed}",
                               service_label=None)
        monkeypatch.setenv("MEMORY_V4_RELAY_JOURNAL_DIR", str(tmp_path / f"journal-{seed}"))
        async with anyio.create_task_group() as group:
            rel, durable, state, init = await relay.start_upstream(settings, group)
            try:
                ids = []
                for step in range(5):
                    fault = rng.choice(faults)
                    mutation = rng.random() < 0.6
                    rid = rng.choice(ids) if ids and rng.random() < 0.3 else f"s{seed}-{step}"
                    if mutation and rid not in ids:
                        ids.append(rid)
                    tool = "memory_block_set" if mutation else "memory_search"
                    key = (tool, rid if mutation else None)
                    if fault == "open":
                        up.opens.update({up.connections + n: ConnectionError("down") for n in range(rng.randint(1, 5))})
                        world.tokens.append(f"t{seed}-{step}")
                    elif fault == "probe":
                        up.probes = {up.probe_count + n: result(text="{}") for n in range(rng.randint(1, 5))}
                    elif fault in ("before", "after", "timeout"):
                        up.faults[key] = [fault]
                    elif fault == "rotate":
                        world.tokens.append(f"t{seed}-{step}")
                    elif fault == "switch":
                        up.active = STORE_B
                    before = up.executions(rid)
                    try:
                        if mutation:
                            await durable.call(tool, {**MUTATION[1], "request_id": rid})
                        else:
                            await durable.call(tool, {"query": "q"})
                        verdict = "done"
                    except PreflightRefusal:
                        verdict = "not_sent"
                    except RuntimeError as exc:
                        text = str(exc)
                        verdict = "not_sent" if ("nothing was sent" in text or "not sent on this attempt" in text
                                                 or text.startswith("identity_changed")) else "uncertain"
                    if mutation and verdict == "not_sent":
                        assert up.executions(rid) == before, (seed, step, fault)
                    assert all(count <= 1 for count in up.effects.values()), (seed, up.effects)
                    assert all(store == STORE_A for _, store in up.served_on), (seed, up.served_on)
                return up
            finally:
                durable.close()
                await rel.aclose()

    async def main():
        with anyio.fail_after(120):
            for seed in range(200):
                await one(seed)

    # 200 sessions, their journals on disk: 0.5 s on a Mac, 6.6 s on the Windows of trial r3.
    VirtualClock(real_s=60).run(main)


def test_local_report_needs_no_upstream_request(world, monkeypatch):
    """T16: ``connection.control_deadline_s`` is the effective bound; ``connection.upstream`` (additive) carries the
    state, the identity, the last sequence and the timing; ``live_probe`` stays false; zero upstream request."""
    up = world.upstream
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 7.5)
    up.opens = {n: ConnectionError("down") for n in range(1, 10)}

    async def scenario(rel, durable, state, init):
        world.tokens.append("token-2")
        await fails(durable.call("memory_search", {"query": "q"}), "nothing was sent")
        calls = len(up.calls)
        report = (await durable.call("memory_request_status", {})).structuredContent["connection"]
        assert len(up.calls) == calls and up.connections == 5
        assert report["control_deadline_s"] == 7.5 and report["live_probe"] is False
        upstream = report["upstream"]
        assert set(upstream) == {"state", "identity", "observed_identity", "last_sequence", "verifications", "timing"}
        assert upstream["state"] == "unavailable" and upstream["identity"]["store_instance_id"] == STORE_A
        assert upstream["last_sequence"] == {"attempts": 4, "code": "upstream_unavailable",
                                             "delays_s": [0.1875, 0.375, 0.75]}
        assert upstream["timing"] == {"connect_timeout_s": 3.0, "control_timeout_s": 7.5, "call_timeout_s": 300.0,
                                      "reconnect_attempts": 4, "backoff_base_s": 0.25, "backoff_max_s": 2.0}
        assert report["last_error"] == {"code": "upstream_unavailable", "sent": False, "stage": "connecting",
                                        "replay_permitted": False}

    run(world, scenario)


def test_journal_states_are_unchanged_across_a_reconnection(world):
    """T18: same states, same keys; nothing about connections is journaled."""
    assert request_journal.STATES == {"prepared", "sending", "blocked", "completed"}

    async def scenario(rel, durable, state, init):
        world.tokens.append("token-2")
        await durable.call(*_mutation("m-journal"))
        assert world.upstream.connections == 2
        lines = [json.loads(line) for line in durable.journal.path.read_text().splitlines()]
        assert [line["state"] for line in lines] == ["prepared", "sending", "completed"]
        assert {key for line in lines for key in line} == {
            "request_id", "scope", "operation", "raw_args_sha256", "store_instance_id", "endpoint_sha256", "state",
            "at", "pid", "previous_sha256", "sha256", "result_sha256"}
        assert all(line["store_instance_id"] == STORE_A for line in lines)

    run(world, scenario)


def test_mutation_texts_say_not_sent_only_before_the_send():
    """E4/E5: the four codes raised before the send; every other one is uncertain."""
    assert durable_relay.NOT_SENT_CODES == {"journal_integrity_uncertain", "request_conflict", "unresolved_request",
                                            "journal_not_durable", "request_purged"}


def test_owner_signature_and_relay_signature_are_additive():
    """P2: ``owner(settings, requests, ready, *, state=None)``, ``Relay(send, *, state=None)``; a DurableRelay needs no
    new argument (``client_label`` of Lot 3 kept) and reads ``transport.state``."""
    import inspect

    params = inspect.signature(relay.owner).parameters
    assert list(params) == ["settings", "requests", "ready", "state", "pinned_token"]          # cr6: pinned_token
    assert params["state"].kind is inspect.Parameter.KEYWORD_ONLY and params["state"].default is None
    assert params["pinned_token"].kind is inspect.Parameter.KEYWORD_ONLY and params["pinned_token"].default is None
    params = inspect.signature(relay.Relay).parameters
    assert list(params) == ["send", "state"] and params["state"].default is None
    assert list(inspect.signature(DurableRelay).parameters) == ["transport", "settings", "client_label"]
    params = inspect.signature(relay.start_upstream).parameters
    assert list(params) == ["settings", "group", "journal", "client_label", "owner_task", "ready_timeout_s",
                            "pinned_token"]                                                   # cr6: pinned_token
    assert params["pinned_token"].kind is inspect.Parameter.KEYWORD_ONLY and params["pinned_token"].default is None
    assert relay.Relay(None).state is None and relay.Relay(None).upstream_report() is None
    assert functools.partial(relay.owner, state=None).keywords == {"state": None}


# ============================================== correction of the adversarial review of the Lot 5 (correction5)
def test_the_probe_of_a_reconnection_has_the_bound_of_the_request_that_triggered_it(world, monkeypatch):
    """B2 (review), P1: a reconnection triggered by a request other than a control read probes the store within
    ``CALL_TIMEOUT_S``, not ``CONTROL_TIMEOUT_S``: a busy server (its engine lock held by another client) holds that
    request as an established connection would, instead of refusing it "unreachable; nothing was sent" after the whole
    sequence. Served once, right after that probe, on the first attempt."""
    up = world.upstream
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", 30.0)

    async def scenario(rel, durable, state, init):
        assert (await rel.submit(read(), replay=True)).structuredContent["store"] == STORE_A
        up.probes = {number: ("slow", 0.4) for number in range(2, 12)}   # busy from now on: 8 x CONTROL_TIMEOUT_S
        world.tokens.append("token-2")                     # a token rotation: the next request reconnects
        assert (await rel.submit(read(), replay=True)).structuredContent["store"] == STORE_A
        assert up.connections == 2 and up.count("memory_search") == 2 and up.probe_count == 3
        assert state.last_sequence == {"attempts": 1, "code": None, "delays_s": []} and not state.locked
        world.tokens.append("token-3")                     # a control read keeps its own bound (CONTROL_TIMEOUT_S)
        await fails(rel.control(read("memory_status")), "control_timeout")
        assert up.count("memory_status") == 0

    run(world, scenario)


def test_a_reconnection_probe_that_spends_the_call_bound_ends_the_sequence(world, monkeypatch):
    """B2 (review), the other side of the same bound: when the probe of a reconnection triggered by a request spends
    that request's whole ``CALL_TIMEOUT_S`` (a server that accepts, initializes and never answers the probe), the
    request is answered "nothing was sent" after ONE attempt, never after ``RECONNECT_ATTEMPTS`` times its bound."""
    up = world.upstream
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", 0.2)

    async def scenario(rel, durable, state, init):
        up.probes = {number: "hang" for number in range(1, 12)}
        world.tokens.append("token-2")                     # the request reconnects; its connection probe hangs
        caught = await fails(rel.submit(read(), replay=True), "identity_unverified: memory-os relay")
        assert "nothing was sent" in str(caught) and up.count("memory_search") == 0
        assert state.last_sequence == {"attempts": 1, "code": "identity_unverified", "delays_s": []}
        assert up.connections == 2 and world.pauses == []

    run(world, scenario)


def test_the_catalog_prefetch_is_not_held_by_the_store_probe(world, monkeypatch):
    """B3 (review): ``tools/list`` reads no store, so the probe (which takes the server's engine lock) no longer
    precedes the session's catalog prefetch: a server busy right after the start cannot leave a session with the local
    status tool alone. Every tool call is still probed."""
    up = world.upstream
    monkeypatch.setattr(relay, "CATALOG_PREFETCH_TIMEOUT_S", 0.3)
    up.probes = {1: "hang"}                                 # any probe after the connection's would hang

    async def scenario(rel, durable, state, init):
        catalog = relay.SessionToolCatalog()
        await catalog.prefetch(rel)
        assert catalog.names() == set(CATALOG)
        assert [call[1] for call in up.calls] == ["memory_request_status", "tools/list"]
        up.probes = {}
        assert (await rel.submit(read(), replay=True)).structuredContent["store"] == STORE_A
        assert [call[1] for call in up.calls][2:] == ["memory_request_status", "memory_search"]

    run(world, scenario)


def test_an_unanswered_initialize_is_connect_timeout_even_below_the_call_bound(monkeypatch):
    """N1 (review), P4: ``CALL_TIMEOUT_S`` may be shorter than ``CONNECT_TIMEOUT_S`` (1 and 3 s are valid, P3); the
    session's own 408 then ends an unanswered initialize first: still ``connect_timeout``, never ``call_timeout``."""
    @asynccontextmanager
    async def fake_http_client(settings):
        yield None

    @asynccontextmanager
    async def frozen(url, http_client=None):                # accepts, never answers (a frozen tunnel)
        to_server, server_read = anyio.create_memory_object_stream[SessionMessage | Exception](16)
        server_write, from_server = anyio.create_memory_object_stream[SessionMessage](16)
        async with server_read, server_write:
            yield from_server, to_server, None

    async def main():
        async with relay.AsyncExitStack() as stack:
            try:              # bounded by the session (0.1 s) or by _open's own CONNECT_TIMEOUT_S, never more
                await relay._open(stack, SimpleNamespace(token_file=None, url="http://127.0.0.1:9/mcp/"))
            except relay.RelayConnectError as exc:
                return relay.error_code(exc)
            return "answered"

    monkeypatch.setattr(relay, "read_token", lambda path: "token")
    monkeypatch.setattr(relay, "http_client", fake_http_client)
    monkeypatch.setattr(relay, "streamable_http_client", frozen)
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", 0.1)
    monkeypatch.setattr(relay, "CONNECT_TIMEOUT_S", 5.0)
    assert CLOCK.run(main) == "connect_timeout"


def test_a_port_lost_during_the_probe_keeps_its_own_code(world, monkeypatch):
    """N2 (review): the probe before a request runs under ``_guarded`` (a task group: every failure comes wrapped in an
    ExceptionGroup); a port that stops accepting connections during the probe keeps the code of a lost port,
    ``upstream_unavailable``, instead of being rewritten ``identity_unverified``. Nothing was sent either way."""
    up = world.upstream
    refusals = []

    async def dead(_settings):
        refusals.append(1)
        return False

    async def scenario(rel, durable, state, init):
        up.probes = {1: "hang"}
        monkeypatch.setattr(relay, "LIVENESS_INTERVAL_S", 0.01)
        monkeypatch.setattr(relay, "_port_alive", dead)
        caught = await fails(rel.submit(read(), replay=True), "upstream_unavailable: memory-os relay")
        assert "nothing was sent" in str(caught)
        assert rel.last_error == {"code": "upstream_unavailable", "sent": False, "stage": "probe",
                                  "replay_permitted": False}
        assert up.count("memory_search") == 0 and len(refusals) >= relay.LIVENESS_REFUSALS

    run(world, scenario)


def test_the_host_rejected_hint_names_a_command_the_cli_accepts(monkeypatch):
    """S6 (review), D13: the hint of a 421 (stderr of a relay that does not start, and the answer of a refused call)
    names the bridge command as the CLI parses it, the same as the bridge's own hint."""
    from memory_os_v4.ops import cli, ssh_bridge

    command = re.search(r"memory-os-admin (bridge [a-z -]*--port 8766)", relay.HOST_REJECTED_HINT).group(1)
    assert f"memory-os-admin {command}" in ssh_bridge.HOST_HINT and relay.HOST_REJECTED_HINT in relay.HOST_REJECTED
    seen = []
    monkeypatch.setattr(cli, "cmd_bridge", lambda args, keys: seen.append(args) or 0)
    assert cli.main([*command.split(), "--ssh", "user@vps", "--server-on", "remote"]) == 0
    assert (seen[0].cmd, seen[0].bridge_cmd, seen[0].port) == ("bridge", "prepare", 8766)


def test_memory_os_admin_ui_exits_2_on_an_invalid_timing_variable(world, tmp_path, monkeypatch, capsys):
    """B4/S7 (review), P3: ``memory-os-admin ui`` refuses an invalid relay timing variable with exit 2, as the relay
    and the bridge do, before anything is contacted; its other refusals before service keep exit 1."""
    from memory_os_v4.ops import cli

    for name, value in (("MEMORY_V4_TOKEN_FILE", "token"), ("MEMORY_V4_DIR", "store"), ("MEMORY_V4_OPS_DIR", "ops"),
                        ("MEMORY_V4_BACKUP_DIR", "backup"), ("MEMORY_V4_BACKUP_KEY", "backup.key")):
        monkeypatch.setenv(name, str(tmp_path / value))
    called = []
    monkeypatch.setattr(admin_ui, "owner", lambda *a, **k: called.append("owner"))
    monkeypatch.setattr(admin_ui.anyio, "run", lambda *a, **k: called.append("run"))
    monkeypatch.setenv("MEMORY_V4_RELAY_CALL_TIMEOUT_S", "0")
    assert cli.main(["ui", "--no-open"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert (report["ok"], report["code"], called) == (False, "relay_settings_invalid", [])
    assert report["error"] == "relay_settings_invalid: MEMORY_V4_RELAY_CALL_TIMEOUT_S; nothing was contacted."

    def refused(*_a, **_k):
        raise admin_ui.UiRefused("ui_in_container", "a refusal before service.")

    monkeypatch.setattr(admin_ui, "main", refused)
    assert cli.main(["ui", "--no-open"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "ui_in_container" and called == []


def test_the_dashboard_reports_the_code_of_its_own_call():
    """N4/NB5 (review): ``memory-os-admin ui`` reads the relay's error of THE failed call (``relay_error``, along the
    cause chain) before ``last_error``, which the concurrent requests of the page share."""
    gateway = admin_ui.Gateway(SimpleNamespace(last_error={"code": "upstream_unavailable", "sent": False}), None, None)
    own = relay._tagged(RuntimeError("identity_unverified: nothing was sent"),
                        {"code": "identity_unverified", "sent": False, "stage": "probe", "replay_permitted": False})
    try:
        raise RuntimeError("a wrapper") from own
    except RuntimeError as exc:
        wrapped = exc
    for exc in (own, wrapped):
        data = gateway.failure(exc, False, {}).data
        assert (data["code"], data["uncertain"]) == ("identity_unverified", False)
    assert gateway.failure(RuntimeError("untagged"), False, {}).data["code"] == "upstream_unavailable"


def test_every_relayed_resource_read_is_preceded_by_one_store_probe(world):
    """N6 (review), for the Point B (P1 against P7, the Lot 3 assertion ``not store.exists()``): with the REAL probe,
    each resource read relayed through ``Relay.control`` is preceded by ONE ``memory_request_status {}`` on the same
    session (it makes the server open its store); the read itself is relayed once and never journaled."""
    up = world.upstream

    async def scenario(rel, durable, state, init):
        for _ in range(3):
            await relay.relay_read(rel, read("resource"), method="resources/read")
        assert [call[1] for call in up.calls] == ["memory_request_status"] + ["memory_request_status", "resource"] * 3
        assert all(args == {} for _, name, args in up.calls if name == "memory_request_status")
        assert durable.journal is None and state.verifications == 4

    run(world, scenario)


# =================================== cr1b (adversarial review): ``serve`` bounds its owner's exit (P5, the normal stop)
OPERATIONS = Path(__file__).resolve().parents[1] / "docs" / "OPERATIONS.md"
MARGIN_S = 0.05     # 4.5.0 (Lot 0): on the virtual clock the processing takes no time (2 s before)
EARLY_S = 0.01      # float rounding only: an anyio deadline never fires before its time


def held_close(monkeypatch, held: list) -> None:
    """Every connection of the fake upstream is held at its close, as an upstream that drips the answer to the
    ``DELETE`` ending the MCP session holds it (``streamable_http_client`` sends it as the owner leaves its connection,
    before the HTTP client closes): ``held`` records each close reached; the fake's own exit (``Upstream.closed``)
    still runs once the hold is cancelled."""
    opened = relay._open

    async def hold() -> None:
        held.append(anyio.current_time())
        await anyio.sleep_forever()

    async def open_held(stack, settings):
        made = await opened(stack, settings)
        stack.push_async_callback(hold)               # exited first (LIFO), as the DELETE
        return made

    monkeypatch.setattr(relay, "_open", open_held)


def test_serve_bounds_the_owner_after_a_failed_start_against_a_held_close(world, monkeypatch, capsys):
    """P5 against an upstream that never lets the owner leave by itself: its probe answered without ``l3-v2``, the close
    of the connection held. cr1c: the owner leaves that connection within ``OWNER_CLOSE_S`` (its own bound) and reports
    ``identity_unverified`` before the wait of ``start_upstream``, as P5 says (before cr1c: ``connect_timeout`` at the
    wait, then ``OWNER_CLOSE_S``); ``serve`` exits 1 as before: the same single line on standard error (no traceback),
    never before that bound (the close was held until it) nor later than the former sum. One attempt, the shortest
    valid timing; nothing journaled (no ``DurableRelay`` without a start)."""
    relay.configure(RelayTiming(0.5, 0.5, 1.0, 1, 0.05, 0.05))
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 0.2)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    wait = relay.current_timing().startup_bound_s() + relay.STARTUP_MARGIN_S
    up, held = world.upstream, []
    held_close(monkeypatch, held)
    up.probes = {0: result(attestation(STORE_A, contract="l3-v1"))}

    async def main():
        with anyio.fail_after(wait + relay.OWNER_CLOSE_S + MARGIN_S):
            await relay.serve(world.settings)

    with pytest.raises(SystemExit) as caught:
        CLOCK.run(main)
    elapsed = CLOCK.elapsed
    assert caught.value.code == 1
    assert capsys.readouterr().err == f"memory-os relay: cannot reach {world.settings.url}: identity_unverified\n"
    assert relay.OWNER_CLOSE_S - EARLY_S <= elapsed < relay.OWNER_CLOSE_S + MARGIN_S < wait, (elapsed, wait)
    assert len(held) == 1 and up.opened == up.closed == [0] and up.connections == 1
    assert not (world.settings.ops_dir / "relay").exists()


def test_serve_bounds_the_owner_after_its_session_and_cuts_nothing_journaled(world, monkeypatch):
    """The normal stop against an upstream whose connection close is held: a client makes a journaled mutation, then
    closes standard input; the relay closes its journal and its channel, then ``serve`` gives the owner
    ``OWNER_CLOSE_S`` and returns: the stop takes that bound (the close held until the deadline), never a margin more.
    Nothing journaled is cut: the mutation, answered before the end, is journaled prepared, sending, completed and
    executed once; the fake's own exit runs after the cancelled hold."""
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    up, held, marks = world.upstream, [], {}
    held_close(monkeypatch, held)
    name, args = _mutation("m-stop")

    async def main():
        to_relay, relay_in = anyio.create_memory_object_stream[SessionMessage | Exception](16)
        relay_out, from_relay = anyio.create_memory_object_stream[SessionMessage](16)
        done = anyio.Event()

        @asynccontextmanager
        async def stdio():
            try:
                async with relay_in, relay_out:
                    yield relay_in, relay_out
            finally:
                marks["stdin_end"] = anyio.current_time()      # the stdio session is over

        async def serve():
            await relay.serve(world.settings)
            marks["returned"] = anyio.current_time()
            done.set()

        monkeypatch.setattr(relay, "stdio_server", stdio)
        async with anyio.create_task_group() as group:
            group.start_soon(serve)
            with anyio.fail_after(60):
                async with to_relay, from_relay:               # standard input ends at the exit
                    async with ClientSession(from_relay, to_relay) as client:
                        await client.initialize()
                        marks["answer"] = await client.call_tool(name, args)
            with anyio.fail_after(relay.OWNER_CLOSE_S + MARGIN_S):
                await done.wait()

    CLOCK.run(main)
    answer = marks["answer"]
    assert not answer.isError and answer.structuredContent == {"ok": True, "effect": 1}
    [journal] = sorted((world.settings.ops_dir / "relay").glob("*.jsonl"))
    lines = [json.loads(line) for line in journal.read_text().splitlines()]
    assert [(line["request_id"], line["state"]) for line in lines] == [
        ("m-stop", "prepared"), ("m-stop", "sending"), ("m-stop", "completed")]
    assert up.executions("m-stop") == 1 and up.count(name) == 1
    stop = marks["returned"] - marks["stdin_end"]
    assert relay.OWNER_CLOSE_S - EARLY_S <= stop < relay.OWNER_CLOSE_S + MARGIN_S, stop
    assert len(held) == 1 and held[0] >= marks["stdin_end"] and up.opened == up.closed == [0]


def test_serve_bounds_its_owner_as_the_bridge_and_the_dashboard_do_and_the_docs_say_so():
    """One way of bounding the owner's exit: the ``finally`` of ``serve`` around BOTH ``start_upstream`` and
    ``_serve_stdio`` is the very statement of ``ssh_bridge.read_identity`` and ``admin_ui.run`` (their group named
    ``group``), with the same 5 s, and the exit 1 stays outside the task group. ``OPERATIONS.md`` and the module's
    docstring state the worst case of a fail-closed start (the wait of ``start_upstream`` plus ``OWNER_CLOSE_S``:
    39.75 s with the defaults) and the bound of the stop, from the constants (the "about 30 s" of the sequence kept)."""
    from memory_os_v4.ops import ssh_bridge

    statement = "{g}.cancel_scope.deadline = min({g}.cancel_scope.deadline, anyio.current_time() + OWNER_CLOSE_S)"
    [serve] = ast.parse(inspect.getsource(relay.serve)).body
    group, after = serve.body
    assert isinstance(group, ast.AsyncWith) and ast.unparse(group.items[0]) == "anyio.create_task_group() as tg"
    [guarded] = group.body
    assert isinstance(guarded, ast.Try) and not guarded.handlers and not guarded.orelse
    assert [ast.unparse(node) for node in guarded.finalbody] == [statement.format(g="tg")]
    called = {ast.unparse(node.func) for item in guarded.body for node in ast.walk(item) if isinstance(node, ast.Call)}
    assert {"start_upstream", "_serve_stdio"} <= called
    assert isinstance(after, ast.If) and "raise SystemExit(1)" in ast.unparse(after)
    same = re.escape(statement.format(g="group")).replace("OWNER_CLOSE_S", "(?:relay\\.)?OWNER_CLOSE_S")
    for module, function in ((ssh_bridge, ssh_bridge.read_identity), (admin_ui, admin_ui.run)):
        assert re.search(same, ast.unparse(ast.parse(inspect.getsource(function)))), function.__qualname__
        assert getattr(module, "OWNER_CLOSE_S", relay.OWNER_CLOSE_S) == relay.OWNER_CLOSE_S == 5
    timing = RelayTiming()
    bound = timing.startup_bound_s()
    worst = bound + relay.STARTUP_MARGIN_S + relay.OWNER_CLOSE_S
    assert (bound, worst) == (29.75, 39.75)
    raw = OPERATIONS.read_text(encoding="utf-8")
    text = " ".join(raw[raw.index("### Relay reconnection, identity and timing (4.4.0)"):
                        raw.index("### Text to paste")].split())
    for phrase in (f"its sequence gives up after about 30 s at most ({timing.reconnect_attempts} x "
                   f"({timing.connect_timeout_s:g} + {timing.control_timeout_s:g}) s plus the pauses, {bound:g} s;",
                   f"the relay exits within {worst:g} s at most however slowly the server answers or holds its "
                   f"answers (the wait for a first verified connection, that bound plus a margin of "
                   f"{relay.STARTUP_MARGIN_S:g} s, then {relay.OWNER_CLOSE_S:g} s for its owner task to leave the "
                   "connection;",
                   f"the relay closes its journal, then gives its owner task {relay.OWNER_CLOSE_S:g} s to leave the "
                   "connection", "The bound cuts the network only, never a journal write."):
        assert phrase in text, phrase
    docstring = " ".join(relay.__doc__.split())
    assert ("the wait of ``start_upstream`` (the sequence's bound plus ``STARTUP_MARGIN_S``) plus ``OWNER_CLOSE_S``"
            in docstring)


# ============================= cr1c (adversarial review): the owner leaves EVERY connection within OWNER_CLOSE_S
SHORT = RelayTiming(0.5, 0.5, 1.0, 4, 0.05, 0.05)     # the shortest valid bounds, the default four attempts
# 4.5.0 (Lot 2, v5): the text of 4.4.0 said "unreachable", although a server may have answered.
UNVERIFIED = f"identity_unverified: {relay.UNVERIFIED}"
UNAVAILABLE = "upstream_unavailable: memory-os relay: the memory server is unreachable; nothing was sent."


def without_l3_v2():
    """A probe answered at once by an upstream that does not attest ``l3-v2`` (P5)."""
    return result(attestation(STORE_A, contract="l3-v1"))


def bounded(world, scenario, limit, *, journal=True):
    """``run`` under ONE deadline over everything, the owner's own exit included (``run`` bounds the scenario only):
    an owner held at the close of a connection for ever fails the test (TimeoutError), never hangs it."""
    async def main():
        with anyio.fail_after(limit):
            async with anyio.create_task_group() as group:
                made = await relay.start_upstream(world.settings, group, journal=journal)
                rel, durable = made[0], made[1]
                try:
                    return await scenario(*made)
                finally:
                    if durable is not None:
                        durable.close()
                    if rel is not None:
                        await rel.aclose()
    return CLOCK.run(main)


def test_a_first_connection_without_l3_v2_is_refused_identity_unverified_despite_a_held_close(world, monkeypatch,
                                                                                               capsys):
    """(i) P5 as the amendment says it: an upstream without ``l3-v2`` that holds the close of each connection (as a
    dripped ``DELETE`` holds it) is refused ``identity_unverified``, never ``connect_timeout``: the owner leaves each
    failed attempt within ``OWNER_CLOSE_S`` (each close held to that bound, then cut), so its four attempts end long
    before the wait of ``start_upstream``; ``serve`` exits 1 with the same single line, nothing journaled. Without the
    bound the owner never reports: the wait expires (``connect_timeout``) and the test fails, never hangs."""
    relay.configure(SHORT)
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 2.0)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    wait = relay.current_timing().startup_bound_s() + relay.STARTUP_MARGIN_S
    attempts = relay.RECONNECT_ATTEMPTS
    up, held = world.upstream, []
    held_close(monkeypatch, held)
    up.probes = {n: without_l3_v2() for n in range(1000)}

    async def main():
        with anyio.fail_after(wait + relay.OWNER_CLOSE_S + MARGIN_S):
            await relay.serve(world.settings)

    with pytest.raises(SystemExit) as caught:
        CLOCK.run(main)
    elapsed = CLOCK.elapsed
    assert caught.value.code == 1
    assert capsys.readouterr().err == f"memory-os relay: cannot reach {world.settings.url}: identity_unverified\n"
    assert attempts * relay.OWNER_CLOSE_S - EARLY_S <= elapsed < attempts * relay.OWNER_CLOSE_S + MARGIN_S < wait, elapsed
    assert len(held) == attempts and up.opened == up.closed == list(range(attempts)) == list(range(up.connections))
    assert len(world.pauses) == attempts - 1 and up.count("memory_search") == 0
    assert not (world.settings.ops_dir / "relay").exists()


@pytest.mark.parametrize("trigger", ["refused_probe", "lost_transport", "rotation"])
def test_a_held_close_delays_the_next_request_by_owner_close_s_at_most(world, monkeypatch, trigger):
    """(ii) In a session, whatever makes the owner leave its connection (the probe before a request refused, the
    transport lost under a read, a token rotation), a close held for ever (a dripped ``DELETE``) delays the request
    that comes next by ``OWNER_CLOSE_S`` at most: it is served after the reconnection, exactly as without the hold
    (the refused request answered "nothing was sent" at once, before the close; a lost read replayed once; a rotation
    never sends twice). Measured from the start of the hold: at that bound (the hold cut, never before), never a margin
    after it. Without the bound the next request is never answered: the test fails, never hangs."""
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    up, held = world.upstream, []
    held_close(monkeypatch, held)
    if trigger == "refused_probe":
        up.probes = {1: without_l3_v2()}            # 0: the connection's own probe; 1: before the first request
    elif trigger == "lost_transport":
        up.faults = {("memory_search", None): ["after"]}

    async def scenario(rel, durable, state, init):
        if trigger == "refused_probe":
            await fails(rel.submit(read(), replay=True), UNVERIFIED)
            assert rel.last_error == {"code": "identity_unverified", "sent": False, "stage": "probe",
                                      "replay_permitted": False}
            assert up.count("memory_search") == 0
        elif trigger == "rotation":
            world.tokens.append("token-2")
        with anyio.fail_after(relay.OWNER_CLOSE_S + MARGIN_S):
            answer = await rel.submit(read(), replay=True)
        answered = anyio.current_time()
        assert answer.structuredContent == {"ok": True, "tool": "memory_search", "store": STORE_A}
        assert rel.last_error is None and not state.locked and state.identity.store_instance_id == STORE_A
        assert up.opened == [0, 1] and up.closed == [0] and len(held) == 1
        assert relay.OWNER_CLOSE_S - EARLY_S <= answered - held[0] < relay.OWNER_CLOSE_S + MARGIN_S
        assert up.count("memory_search") == (2 if trigger == "lost_transport" else 1)

    bounded(world, scenario, 2 * relay.OWNER_CLOSE_S + 2 * MARGIN_S)
    assert len(held) == 2 and up.closed == [0, 1]                  # the end: the second close held, then cut


def test_after_a_held_close_a_failed_reconnection_answers_nothing_was_sent_within_its_bound(world, monkeypatch):
    """(ii) The same, when the reconnection fails: the next request is answered "nothing was sent" after the held
    close (``OWNER_CLOSE_S``) and its bounded sequence (four attempts, the pauses recorded), never later; nothing
    is sent."""
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    up, held = world.upstream, []
    held_close(monkeypatch, held)
    up.probes = {1: without_l3_v2()}
    up.opens = {n: ConnectionError("down") for n in range(1, 40)}

    async def scenario(rel, durable, state, init):
        await fails(rel.submit(read(), replay=True), UNVERIFIED)
        with anyio.fail_after(relay.OWNER_CLOSE_S + MARGIN_S):
            await fails(rel.submit(read(), replay=True), UNAVAILABLE)
        answered = anyio.current_time()
        assert rel.last_error == {"code": "upstream_unavailable", "sent": False, "stage": "connecting",
                                  "replay_permitted": False}
        assert up.connections == 1 + relay.RECONNECT_ATTEMPTS and up.count("memory_search") == 0
        assert world.pauses == list(relay.backoff_delays(4, 0.25, 2.0, [DRAW] * 3))
        assert len(held) == 1 and relay.OWNER_CLOSE_S - EARLY_S <= answered - held[0] < relay.OWNER_CLOSE_S + MARGIN_S

    bounded(world, scenario, relay.OWNER_CLOSE_S + 2 * MARGIN_S)


def test_a_mutation_in_flight_at_the_end_of_stdin_stays_sending_never_replayed_and_the_stop_is_bounded(world,
                                                                                                       monkeypatch):
    """(iii) A journaled mutation in flight when standard input ends (applied upstream, its answer never comes), the
    close of the connection held for ever: the SDK cancels the handler, the owner abandons the call and leaves its
    connection within ``OWNER_CLOSE_S``; the mutation stays journaled ``sending`` (uncertain, as before: the last
    durable record), executed once and never sent again; ``serve`` returns within that bound after the end of the
    stdio session."""
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    up, held, marks = world.upstream, [], {}
    held_close(monkeypatch, held)
    name, args = _mutation("m-flight")
    up.faults = {(name, "m-flight"): ["die"]}           # applied upstream, then the call never answers

    async def main():
        to_relay, relay_in = anyio.create_memory_object_stream[SessionMessage | Exception](16)
        relay_out, from_relay = anyio.create_memory_object_stream[SessionMessage](16)
        done = anyio.Event()

        @asynccontextmanager
        async def stdio():
            try:
                async with relay_in, relay_out:
                    yield relay_in, relay_out
            finally:
                marks["stdin_end"] = anyio.current_time()      # the stdio session is over

        async def serve():
            await relay.serve(world.settings)
            marks["returned"] = anyio.current_time()
            done.set()

        monkeypatch.setattr(relay, "stdio_server", stdio)
        with anyio.fail_after(60):
            async with anyio.create_task_group() as group:
                group.start_soon(serve)
                async with to_relay, from_relay:               # standard input ends at the exit
                    async with ClientSession(from_relay, to_relay) as client:
                        await client.initialize()
                        async with anyio.create_task_group() as calls:
                            calls.start_soon(client.call_tool, name, args)
                            await up.dying.wait()              # the mutation is applied upstream, unanswered
                            calls.cancel_scope.cancel()        # the client gives up (nothing is sent for it)
                with anyio.fail_after(relay.OWNER_CLOSE_S + MARGIN_S):
                    await done.wait()

    CLOCK.run(main)
    [journal] = sorted((world.settings.ops_dir / "relay").glob("*.jsonl"))
    lines = [json.loads(line) for line in journal.read_text().splitlines()]
    assert [(line["request_id"], line["state"]) for line in lines] == [("m-flight", "prepared"),
                                                                       ("m-flight", "sending")]
    assert up.executions("m-flight") == 1 and up.count(name) == 1 and up.connections == 1
    assert marks["returned"] - marks["stdin_end"] < relay.OWNER_CLOSE_S + MARGIN_S
    assert len(held) == 1 and up.opened == up.closed == [0]


@pytest.mark.parametrize("held", [False, True], ids=["close_free", "close_held"])
@pytest.mark.parametrize("case", ["first_connection_refused", "reconnection_refused", "rotation_twice"])
def test_an_exit_cut_at_its_bound_keeps_the_exception_of_the_connection(world, monkeypatch, case, held):
    """(iv) Cutting the exit of a connection never replaces nor swallows what its body raised: the same outcome (code,
    ``sent``, stage, attempts, nothing sent) whether every close is free (the path of 4.3.1, no deadline reached) or
    held for ever and cut at ``OWNER_CLOSE_S`` (each close then lasts that bound: the cut is exercised). The body
    raises: ``identity_unverified`` at the first connection (P5); ``identity_unverified`` at each attempt of the
    reconnection a request triggered (that request answered "nothing was sent" after the sequence, never served); a
    second token rotation (``ValueError``, the request answered "nothing was sent", never served on a third
    connection). Swallowed, the first two would never answer and the third would serve the request."""
    relay.configure(SHORT)
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 2.0)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    attempts = relay.RECONNECT_ATTEMPTS
    up, holds = world.upstream, []
    if held:
        held_close(monkeypatch, holds)
    if case == "first_connection_refused":
        up.probes = {n: without_l3_v2() for n in range(1000)}
    elif case == "reconnection_refused":
        up.probes = {n: without_l3_v2() for n in range(1, 1000)}
    else:
        verify = relay._verify_connection

        async def verify_then_rotate(*args, **kwargs):
            await verify(*args, **kwargs)
            if up.connections == 2:                 # rotated again while the reconnection was verified
                world.tokens.append("token-3")

        monkeypatch.setattr(relay, "_verify_connection", verify_then_rotate)

    async def scenario(rel, durable, state, init):
        if case == "first_connection_refused":
            assert rel is None and isinstance(init, relay.RelayConnectError)
            assert relay.error_code(init) == "identity_unverified" and state.identity is None
            assert up.connections == attempts and up.closed == list(range(attempts))
            return attempts
        if case == "reconnection_refused":
            await fails(rel.submit(read(), replay=True), UNVERIFIED)        # the probe before it
            await fails(rel.submit(read(), replay=True), UNVERIFIED)        # every attempt of its reconnection
            assert rel.last_error == {"code": "identity_unverified", "sent": False, "stage": "connecting",
                                      "replay_permitted": False}
            assert up.connections == 1 + attempts and up.closed == list(range(1 + attempts))
            closes = 1 + attempts
        else:
            world.tokens.append("token-2")
            await fails(rel.submit(read(), replay=True), UNAVAILABLE)
            assert rel.last_error == {"code": "upstream_unavailable", "sent": False, "stage": "connecting",
                                      "replay_permitted": False}
            assert up.connections == 2 and up.closed == [0, 1]
            closes = 2
        assert up.count("memory_search") == 0 and not state.locked and state.identity.store_instance_id == STORE_A
        return closes

    wait = relay.current_timing().startup_bound_s() + relay.STARTUP_MARGIN_S
    closes = bounded(world, scenario, wait + (2 + attempts) * relay.OWNER_CLOSE_S + MARGIN_S)
    elapsed = CLOCK.elapsed
    if held:
        assert len(holds) >= closes and elapsed >= closes * relay.OWNER_CLOSE_S - EARLY_S, (elapsed, closes)


@pytest.mark.parametrize("own", [5.0, 0.3], ids=["outside_first", "both_at_once"])
def test_a_cancellation_from_outside_still_ends_the_owner_during_a_held_close(world, monkeypatch, own):
    """(e) The owner's own bound never shields it: a cancellation from outside (the deadline of ``serve``, the
    dashboard's or ``bridge verify``'s task group) that comes while the owner is in a held close ends the owner, never
    a reconnection nor an invented answer: before its own bound (5 s here), or at the same instant as that bound (the
    outer deadline set to it: whichever fires first, the owner ends at its next checkpoint). The fake's own exit ran;
    one connection only."""
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", own)
    up, held, marks = world.upstream, [], {}
    held_close(monkeypatch, held)
    up.probes = {1: without_l3_v2()}

    async def main():
        with anyio.fail_after(MARGIN_S + 1.0):                 # far below 5 s: a shielded owner fails the test
            async with anyio.create_task_group() as group:
                rel, durable, state, init = await relay.start_upstream(world.settings, group, journal=False)
                await fails(rel.submit(read(), replay=True), UNVERIFIED)
                while not held:                                  # the owner is now in its held close
                    await anyio.sleep(0)
                marks["cancel"] = anyio.current_time()
                if own == 5.0:
                    group.cancel_scope.cancel()
                else:
                    group.cancel_scope.deadline = held[0] + own  # the owner's own deadline, or a hair after it
            marks["ended"] = anyio.current_time()

    CLOCK.run(main)
    assert marks["ended"] - marks["cancel"] < (0 if own == 5.0 else own) + MARGIN_S
    assert up.connections == 1 and up.opened == up.closed == [0] and len(held) == 1
    assert up.count("memory_search") == 0


def test_owner_close_s_is_one_constant_of_the_relay_that_the_dashboard_and_the_bridge_import():
    """Requirement 2 of cr1c: ONE ``OWNER_CLOSE_S``, assigned once in ``relay`` (5 s); ``admin_ui`` and
    ``ssh_bridge`` import it from ``.relay`` and never bind the name otherwise (a local redefinition, even of the same
    value, fails here): their attribute IS the relay's object (what the tests monkeypatch stays exposed)."""
    from memory_os_v4.ops import ssh_bridge

    def bindings(tree):
        found = []
        for node in ast.walk(tree):
            targets = (node.targets if isinstance(node, ast.Assign) else [node.target]
                       if isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.For, ast.NamedExpr)) else [])
            found += [node for target in targets for name in ast.walk(target)
                      if isinstance(name, ast.Name) and name.id == "OWNER_CLOSE_S"]
            if isinstance(node, (ast.Global, ast.Nonlocal)) and "OWNER_CLOSE_S" in node.names:
                found.append(node)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                found += [node for alias in node.names if (alias.asname or alias.name) == "OWNER_CLOSE_S"]
        return found

    source = ast.parse(Path(relay.__file__).read_text(encoding="utf-8"))
    assert [ast.unparse(node) for node in bindings(source)] == ["OWNER_CLOSE_S = 5.0"] and relay.OWNER_CLOSE_S == 5
    for module in (admin_ui, ssh_bridge):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        [imported] = bindings(tree)
        assert isinstance(imported, ast.ImportFrom) and (imported.level, imported.module) == (1, "relay"), \
            module.__name__
        assert imported in tree.body and module.OWNER_CLOSE_S is relay.OWNER_CLOSE_S, module.__name__


def test_the_docs_state_the_exact_bounds_of_leaving_a_connection():
    """Requirement 4 of cr1c, from the constants: ``OPERATIONS.md`` (the relay: the sequence's 29.75 s without the
    closing of each failed attempt, 5 s at most each; the start within 39.75 s; leaving a connection in a session
    delays the next request by 5 s at most; the dashboard: its wait, 34.75 s, then 5 s for the owner: 39.75 s, a later
    refusal after the catalog read, 44.75 s, and the exit after ``stopped``), ``SSH_BRIDGE_v1.md`` (the start, the
    former "about 30 s" gone there) and the P5 amendment (kept; the exit of a connection bounded by OWNER_CLOSE_S)."""
    timing = RelayTiming()
    close = relay.OWNER_CLOSE_S
    sequence = timing.startup_bound_s()
    wait = sequence + relay.STARTUP_MARGIN_S
    later = wait + relay.CATALOG_PREFETCH_TIMEOUT_S + close
    assert (sequence, wait, wait + close, later) == (29.75, 34.75, 39.75, 44.75)
    raw = OPERATIONS.read_text(encoding="utf-8")
    timing_text = " ".join(raw[raw.index("### Relay reconnection, identity and timing (4.4.0)"):
                               raw.index("### Text to paste")].split())
    for phrase in (f"its sequence gives up after about 30 s at most ({timing.reconnect_attempts} x "
                   f"({timing.connect_timeout_s:g} + {timing.control_timeout_s:g}) s plus the pauses, {sequence:g} s;",
                   f"not counting the closing of each failed attempt's connection ({close:g} s at most each, against "
                   "a server that holds it)", f"the relay exits within {wait + close:g} s at most",
                   "(then `connect_timeout`, exit 1 within the same 39.75 s)",
                   f"**Leaving a connection.** The same {close:g} s bound (`OWNER_CLOSE_S`) applies each time the "
                   "relay leaves a connection (a refused probe, a lost connection, a token rotation, a failed "
                   f"attempt): a server that never answers the closing `DELETE` delays the next request by {close:g} s "
                   "at most before its bounded sequence"):
        assert phrase in timing_text, phrase
    dashboard = " ".join(raw[raw.index("### Local dashboard (4.4.0): `memory-os-admin ui`"):
                             raw.index("### Markdown export (4.4.0)")].split())
    for phrase in (f"the first connection is awaited at most the bound of one sequence plus "
                   f"{relay.STARTUP_MARGIN_S:g} s, {wait:g} s with the defaults; a refusal then gives the relay's "
                   f"owner task {close:g} s to leave its connection",
                   f"a refusal of the connection or of its identity is printed within {wait + close:g} s at most, a "
                   f"later refusal (after the catalog read, {relay.CATALOG_PREFETCH_TIMEOUT_S:g} s at most more) "
                   f"within {later:g} s", f"After that line the process exits within {close:g} s"):
        assert phrase in dashboard, phrase
    bridge = " ".join((OPERATIONS.parent / "SSH_BRIDGE_v1.md").read_text(encoding="utf-8").split())
    start = bridge[bridge.index("- **Start.** A relay that cannot verify its server"):]
    start = start[:start.index("## 9. Limits")]
    assert (f"exit 1, within {wait + close:g} s at most with the defaults however slowly the server answers or holds "
            f"its answers (its bounded sequence, {sequence:g} s, plus a margin of {relay.STARTUP_MARGIN_S:g} s, then "
            f"{close:g} s for its owner task to leave the connection;") in start and "about 30 s" not in start
    assert f"gives the closing of the MCP session (its `DELETE`) {close:g} s at most" in bridge
    contract = " ".join((OPERATIONS.parent / "CONTRACTS_L3_L4_v2.md").read_text(encoding="utf-8").split())
    amendment = contract[contract.index("**Amendement 4.4.0 (Lot 5, P5) : fail-closed.**"):]
    amendment = amendment[:amendment.index("Identité amont")]
    assert ("il refuse de démarrer après sa séquence de reconnexion bornée (`identity_unverified`, sortie 1), lectures "
            "comprises.") in amendment
    assert f"est bornée par `OWNER_CLOSE_S` ({close:g} s), au démarrage comme en cours de session" in amendment


# ============ cr1c complement (adversarial review, second pass): the exit bound never cuts a body nor swallows its end
class BodyRaised(BaseException):
    """Raised by the body of a connection: a ``BaseException`` that is not an ``Exception`` (no realistic producer:
    asyncio hands KeyboardInterrupt and SystemExit to its loop); requirement (b) of cr1c names every exception."""


def test_the_exit_bound_never_cuts_an_idle_connection(world, monkeypatch):
    """The deadline of a connection's exit is set as its body ENDS, never before: a verified connection left idle for
    three times ``OWNER_CLOSE_S`` (the duration under test, not a synchronisation), then a read: served on the SAME
    connection, never closed nor reopened, its close (held for ever) not reached before the end. A deadline set when
    the scope is entered would close the idle connection at that bound (and reconnect for the read)."""
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    up, held = world.upstream, []
    held_close(monkeypatch, held)

    async def scenario(rel, durable, state, init):
        await anyio.sleep(3 * relay.OWNER_CLOSE_S)
        answer = await rel.submit(read(), replay=True)
        assert answer.structuredContent == {"ok": True, "tool": "memory_search", "store": STORE_A}
        assert up.connections == 1 and up.opened == [0] and up.closed == [] and held == []
        assert rel.last_error is None and up.count("memory_search") == 1

    bounded(world, scenario, 4 * relay.OWNER_CLOSE_S + MARGIN_S)
    assert len(held) == 1 and up.closed == [0]                     # the end: the close held, then cut


def test_the_exit_bound_never_cuts_a_request_longer_than_itself(world, monkeypatch):
    """The same for a request in flight: an operation that lasts three times ``OWNER_CLOSE_S`` (a slow upstream, the
    duration under test) is answered on the one connection, never cut by the exit bound (cut, it would never be
    answered, or be answered uncertain: never replayed here)."""
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    up, held = world.upstream, []
    held_close(monkeypatch, held)

    async def slow(session):
        await anyio.sleep(3 * relay.OWNER_CLOSE_S)
        return await session.call_tool("memory_search", {"query": "q"})

    async def scenario(rel, durable, state, init):
        answer = await rel.submit(slow, replay=False)
        assert answer.structuredContent == {"ok": True, "tool": "memory_search", "store": STORE_A}
        assert up.connections == 1 and up.closed == [] and held == [] and rel.last_error is None

    bounded(world, scenario, 4 * relay.OWNER_CLOSE_S + MARGIN_S)


@pytest.mark.parametrize("held", [False, True], ids=["close_free", "close_held"])
def test_an_exit_cut_at_its_bound_never_swallows_a_base_exception_of_the_body(world, monkeypatch, held):
    """Requirement (b) of cr1c for every exception: a ``BaseException`` that is not an ``Exception``, raised by the
    body of the first connection, ends the owner (and the task group of ``start_upstream``'s caller with it), whether
    the close is free (the path of 4.3.1) or held for ever and cut at ``OWNER_CLOSE_S``: one connection, no new attempt,
    no report. Swallowed by the cut, the owner would take it for a normal exit and run its sequence again and again
    (the start then ends ``connect_timeout``, the exception lost)."""
    relay.configure(SHORT)
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 2.0)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.3)
    up, holds = world.upstream, []
    if held:
        held_close(monkeypatch, holds)

    async def raising(*args, **kwargs):
        raise BodyRaised("raised by the body")

    monkeypatch.setattr(relay, "_verify_connection", raising)

    async def scenario(rel, durable, state, init):
        return relay.error_code(init) if isinstance(init, BaseException) else "started"

    wait = relay.current_timing().startup_bound_s() + relay.STARTUP_MARGIN_S
    outcome = {}
    try:
        outcome["returned"] = bounded(world, scenario, wait + relay.OWNER_CLOSE_S + MARGIN_S)
    except BaseException as exc:  # noqa: BLE001 - the task group's exception, inspected below
        outcome["raised"] = exc
    raised = outcome.get("raised")
    assert isinstance(raised, BaseExceptionGroup), outcome
    assert raised.split(BodyRaised)[0] is not None, outcome
    assert up.connections == 1 and up.opened == up.closed == [0] and len(holds) == (1 if held else 0)


def test_start_upstream_expires_in_the_middle_of_the_sequence_and_the_owner_is_bounded(world, monkeypatch):
    """An upstream whose store probe never answers (each attempt fails at the control bound) and whose close is held for
    ever, so that each attempt lasts that bound plus ``OWNER_CLOSE_S``: the four attempts outlast the wait of
    ``start_upstream`` (the P5 residual: ``connect_timeout``), which expires in the middle of the sequence.

    4.5.0 (Lot 2, D4) repeals the exit 1 of ``memory-os-relay`` in this very case (no answer is a transient
    unavailability: ``test_relay_resilience_450.py``). The wait itself, its code and the bound of the owner are kept for
    ``memory-os-admin ui`` and ``bridge verify``, which wire the same owner with the same ``finally``: the owner ends
    ``OWNER_CLOSE_S`` after the wait, the fourth attempt is never opened, nothing is journaled."""
    relay.configure(SHORT)
    monkeypatch.setattr(relay, "STARTUP_MARGIN_S", 0.2)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 2.0)
    timing = relay.current_timing()
    wait = timing.startup_bound_s() + relay.STARTUP_MARGIN_S
    attempts = timing.reconnect_attempts
    natural = attempts * (timing.control_timeout_s + relay.OWNER_CLOSE_S)      # the pauses are instantaneous here
    assert natural - (wait + relay.OWNER_CLOSE_S) > MARGIN_S                  # the two ends are told apart
    up, held = world.upstream, []
    held_close(monkeypatch, held)
    up.probes = {n: "hang" for n in range(1000)}

    async def main():
        with anyio.fail_after(wait + relay.OWNER_CLOSE_S + MARGIN_S):
            async with anyio.create_task_group() as group:
                made = await relay.start_upstream(world.settings, group)
                group.cancel_scope.deadline = min(group.cancel_scope.deadline,
                                                  anyio.current_time() + relay.OWNER_CLOSE_S)
            return made

    rel, durable, state, init = CLOCK.run(main)
    elapsed = CLOCK.elapsed
    assert (rel, durable, state.identity) == (None, None, None) and relay.error_code(init) == "connect_timeout"
    assert wait + relay.OWNER_CLOSE_S - EARLY_S <= elapsed < wait + relay.OWNER_CLOSE_S + MARGIN_S, elapsed
    assert 0 < len(held) <= up.connections < attempts, (len(held), up.connections)
    assert up.opened == up.closed == list(range(up.connections)) and up.count("memory_search") == 0
    assert not (world.settings.ops_dir / "relay").exists()


def test_a_control_read_after_a_held_close_may_end_control_timeout_nothing_sent(world, monkeypatch):
    """What the docs say of a status or resource read (``Relay.control``) right after a held close: bounded by
    ``CONTROL_TIMEOUT_S``, below ``OWNER_CLOSE_S`` with the defaults (4 s and 5 s), it may end ``control_timeout``
    while the owner is still leaving the connection: ``sent`` False, stage ``queued`` (nothing was sent; reading again
    is safe); the owner then drops it (abandoned) and the next request is served after the reconnection."""
    assert RelayTiming().control_timeout_s < relay.OWNER_CLOSE_S                # the defaults the docs state
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 1.0)
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 0.4)
    up, held = world.upstream, []
    held_close(monkeypatch, held)
    up.probes = {1: without_l3_v2()}

    async def scenario(rel, durable, state, init):
        await fails(rel.submit(read(), replay=True), UNVERIFIED)
        await fails(rel.control(read()), "control_timeout")
        assert rel.last_error == {"code": "control_timeout", "sent": False, "stage": "queued",
                                  "replay_permitted": False}
        answer = await rel.submit(read(), replay=True)
        assert answer.structuredContent == {"ok": True, "tool": "memory_search", "store": STORE_A}
        assert up.count("memory_search") == 1 and up.opened == [0, 1] and up.closed == [0] and len(held) == 1

    bounded(world, scenario, 3 * relay.OWNER_CLOSE_S + MARGIN_S)


def test_the_docs_state_what_the_next_request_gets_after_a_held_close():
    """The cr1c complement of the docs, from the constants: a held close never holds the next request; it delays it by
    ``OWNER_CLOSE_S`` at most before its sequence, each failed attempt of that sequence against the same server adding
    that bound at most; a status or resource read (``CONTROL_TIMEOUT_S``, 4 s, below the 5 s of the bound) may end
    ``control_timeout``; the bound never cuts an idle connection nor a long request; ``connect_timeout`` also names a
    start outlasted by dripped answers and held closes. Stated in ``OPERATIONS.md``, ``SSH_BRIDGE_v1.md`` (its section
    8 and its codes table), the P5 amendment and the relay's docstrings; the former claims (a delay of that bound at
    most, the request then served or answered "nothing was sent") are gone."""
    close, control = relay.OWNER_CLOSE_S, RelayTiming().control_timeout_s
    assert (control, close) == (4, 5) and control < close
    raw = OPERATIONS.read_text(encoding="utf-8")
    timing = " ".join(raw[raw.index("### Relay reconnection, identity and timing (4.4.0)"):
                          raw.index("### Text to paste")].split())
    for phrase in (f"each attempt of that sequence that fails against such a server adds its own closing, {close:g} s "
                   "at most. The request then goes on as without the hold (served after the reconnection, or answered "
                   "\"nothing was sent\" if the sequence fails), except a status or resource read (`memory_status`, "
                   "the status of a journaled request, the resources: bounded by "
                   f"`MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`, {control:g} s by default, below these {close:g} s), which "
                   "may end `control_timeout` meanwhile (a read: reading again is safe).",
                   "Only the closing is bounded: a connection kept idle, or a request that takes longer than "
                   f"{close:g} s, is never cut by it.",
                   "`connect_timeout` (no verified connection within the wait of the start: the port accepts and "
                   "the initialize is not answered, a frozen tunnel or server; or a server that drips its answers "
                   "and holds the closing of its sessions"):
        assert phrase in timing, phrase
    assert "(the request is then served, or answered \"nothing was sent\")" not in timing
    bridge = " ".join((OPERATIONS.parent / "SSH_BRIDGE_v1.md").read_text(encoding="utf-8").split())
    assert ("a frozen or hostile remote end never holds the next request; it delays it by that bound at most "
            "before its reconnection, plus that bound at most for each attempt of the reconnection that fails "
            "against it (a status or resource read, bounded by `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`, "
            f"{control:g} s by default, may then end `control_timeout`: a read, so reading again is safe).") in bridge
    assert "delays the next request by that bound, never holds it" not in bridge
    assert ("| `connect_timeout` | verify | 1 | Identity read: no verified connection within the relay's startup "
            "wait: the initialize was not answered in time (a frozen tunnel or server), or the server drips its "
            "answers and holds the closing of its sessions so that the attempts outlast that wait. |") in bridge
    contract = " ".join((OPERATIONS.parent / "CONTRACTS_L3_L4_v2.md").read_text(encoding="utf-8").split())
    amendment = contract[contract.index("**Amendement 4.4.0 (Lot 5, P5) : fail-closed.**"):]
    amendment = amendment[:amendment.index("Identité amont")]
    assert ("un amont qui le retient en cours de session ne bloque jamais la requête suivante : il la retarde "
            "d'au plus cette borne avant sa séquence de reconnexion bornée, plus au plus cette borne pour chaque "
            "tentative de cette séquence qui échoue face à lui ; une lecture de contrôle (`memory_status`, statut "
            "d'une requête journalisée, ressources), bornée par `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S` "
            f"({control:g} s par défaut, moins que ces {close:g} s), peut alors finir `control_timeout` (c'est une "
            "lecture : relire est sans risque).") in amendment
    assert "ne retarde la requête suivante que de cette borne" not in amendment
    docstring = " ".join(relay.__doc__.split())
    assert ("never holds the next request: it delays it by that bound at most before its bounded sequence, and each "
            "attempt of that sequence that fails against such an upstream adds that bound at most (its own exit)"
            ) in docstring
    assert "its deadline set as the body ends (never earlier: an idle connection or a long request is never cut" \
        in docstring
    assert "delays the next request by that bound at most, never holds it" not in docstring
    owner_doc = " ".join(relay.owner.__doc__.split())
    assert ("it delays it by that bound at most before its sequence, plus that bound at most for each attempt of the "
            "sequence that fails against it") in owner_doc


# ================== cr2 (pre-review r2): the hand-over of a message is bounded too; a coded answer is never decoded
def _message(root) -> SessionMessage:
    return SessionMessage(message=types.JSONRPCMessage(root))


HAND_OVERS = {   # what the session hands to the transport: the owner's messages, and its receive loop's answers
    "request": types.JSONRPCRequest(jsonrpc="2.0", id=7, method="tools/call", params={"name": "memory_search"}),
    "notification": types.JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized"),
    "answer": types.JSONRPCResponse(jsonrpc="2.0", id="srv-ping-440", result={}),
    "error": types.JSONRPCError(jsonrpc="2.0", id="srv-elicit-440",
                                error=types.ErrorData(code=types.INVALID_REQUEST, message="unsupported")),
}


@pytest.mark.parametrize("kind", sorted(HAND_OVERS))
def test_a_held_hand_over_is_bounded_by_call_timeout_s_a_408_for_the_owner_dropped_for_an_answer(kind, monkeypatch,
                                                                                                 caplog):
    """owner-annulation-1: ``relay._BoundedWrite`` (the write stream the owner's ``ClientSession`` gets) bounds each
    hand-over to the transport by ``CALL_TIMEOUT_S`` (read at its use), the transport here held for good (a rendezvous
    nobody receives from, as ``post_writer`` held by the POST of an earlier answer). A message of the owner (a
    request, a notification) raises the relay's own ``McpError`` 408 (``HAND_OVER_TIMEOUT``) while handling the
    ``TimeoutError``: ``call_timeout`` for ``error_code``, a lost transport for ``_server_answer``. An answer of the
    session's receive loop (to a ``ping``, or an error) is dropped at the same bound: nothing raised (the SDK's loop
    would log it and stop), nothing logged. Never before the bound, never after it plus a margin; the message is not
    left with the stream. Without the bound the hand-over waits for ever (the test's deadline fails it)."""
    import logging

    caplog.set_level(logging.WARNING)            # the level of the SDK's receive loop when a hand-over raises in it
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", 0.2)

    async def scenario():
        send, receive = anyio.create_memory_object_stream(0)
        bounded = relay._BoundedWrite(send)
        outcome = None
        started = anyio.current_time()
        with anyio.fail_after(relay.CALL_TIMEOUT_S + MARGIN_S):
            try:
                await bounded.send(_message(HAND_OVERS[kind]))
            except McpError as exc:
                outcome = exc
        elapsed = anyio.current_time() - started
        statistics = receive.statistics()
        await bounded.aclose()
        await receive.aclose()
        return outcome, elapsed, statistics

    outcome, elapsed, statistics = CLOCK.run(scenario)
    assert relay.CALL_TIMEOUT_S - EARLY_S <= elapsed < relay.CALL_TIMEOUT_S + MARGIN_S, elapsed
    assert statistics.current_buffer_used == 0 and statistics.tasks_waiting_send == 0     # not left with the stream
    if kind in ("answer", "error"):
        assert outcome is None
    else:
        assert outcome.error.code == 408 and outcome.error.message == relay.HAND_OVER_TIMEOUT
        assert isinstance(outcome.__context__, TimeoutError) and relay.error_code(outcome) == "call_timeout"
        assert outcome.error.code in relay.TRANSPORT_ERROR_CODES
    assert caplog.records == []                               # nothing logged (WARNING and above), whatever the logger


def test_a_free_hand_over_passes_unchanged_and_the_stream_is_closed_as_the_session_closes_it(monkeypatch):
    """The other side of ``_BoundedWrite``: a transport that takes the message gets it unchanged at once (the bound
    never fires); ``async with`` (the session's receive loop), ``aclose`` and ``close`` close the stream itself."""
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", 0.2)

    async def scenario():
        send, receive = anyio.create_memory_object_stream(0)
        bounded = relay._BoundedWrite(send)
        got = []
        async with anyio.create_task_group() as group:
            async def take():
                got.append(await receive.receive())
            group.start_soon(take)
            message = _message(HAND_OVERS["request"])
            async with bounded:
                await bounded.send(message)
        with pytest.raises(anyio.EndOfStream):
            await receive.receive()                       # closed by the context, as the receive loop closes it
        second, reader = anyio.create_memory_object_stream(0)
        relay._BoundedWrite(second).close()
        with pytest.raises(anyio.EndOfStream):
            await reader.receive()
        third, reader3 = anyio.create_memory_object_stream(0)
        await relay._BoundedWrite(third).aclose()
        with pytest.raises(anyio.EndOfStream):
            await reader3.receive()
        return got, message

    got, message = CLOCK.run(scenario)
    assert got == [message] and got[0] is message


def test_the_owner_session_hands_over_through_the_bound_so_a_held_initialize_ends_at_call_timeout_s(monkeypatch):
    """The wiring (``relay._open``): the owner's ``ClientSession`` writes through ``_BoundedWrite``. A transport that
    never takes the ``initialize`` (held, buffer 0) ends the attempt at ``CALL_TIMEOUT_S`` (0.2 s), ``connect_timeout``
    as P4 says for an unanswered initialize, long before ``CONNECT_TIMEOUT_S`` (5 s here); without the bound only
    ``CONNECT_TIMEOUT_S`` would end it."""
    @asynccontextmanager
    async def fake_http_client(settings):
        yield None

    @asynccontextmanager
    async def held(url, http_client=None):                    # the transport takes nothing (post_writer held)
        to_server, server_read = anyio.create_memory_object_stream[SessionMessage](0)
        server_write, from_server = anyio.create_memory_object_stream[SessionMessage | Exception](0)
        async with server_read, server_write:
            yield from_server, to_server, None

    async def main():
        started = anyio.current_time()
        async with relay.AsyncExitStack() as stack:
            try:
                await relay._open(stack, SimpleNamespace(token_file=None, url="http://127.0.0.1:9/mcp/"))
            except relay.RelayConnectError as exc:
                return relay.error_code(exc), anyio.current_time() - started
        return "answered", anyio.current_time() - started

    monkeypatch.setattr(relay, "read_token", lambda path: "token")
    monkeypatch.setattr(relay, "http_client", fake_http_client)
    monkeypatch.setattr(relay, "streamable_http_client", held)
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", 0.2)
    monkeypatch.setattr(relay, "CONNECT_TIMEOUT_S", 5.0)
    code, elapsed = CLOCK.run(main)
    assert code == "connect_timeout" and relay.CALL_TIMEOUT_S - EARLY_S <= elapsed < 2.0, elapsed


CODINGS = {"": False, "identity": False, "IDENTITY": False, " identity , identity ": False, "deflate": True,
           "gzip": True, "deflate, deflate": True, "identity, gzip": True, "br": True, "x-anything": True}


def test_the_clients_of_the_server_ask_for_identity_and_refuse_a_coded_answer_before_its_body(tmp_path):
    """r1-borne-get-2: ``auth.http_client`` (the relay's client: ``relay._open``, ``auth.call_tool``) sends
    ``Accept-Encoding: identity`` and runs ``auth.refuse_coded_answer`` on every answer, on its headers: any content
    coding but ``identity`` (``auth.content_coded``, every token of every field) raises ``httpx.DecodingError`` with a
    fixed text, before the body is read (a body that fails the test if it is ever iterated); an ``identity`` answer
    goes on untouched. The proxies of the environment and redirects stay ignored (``test_ops``)."""
    from memory_os_v4.ops import auth

    token = tmp_path / "token"
    auth.create_token(token)
    client = auth.http_client(SimpleNamespace(token_file=token))
    try:
        assert client.headers["accept-encoding"] == "identity"
        assert client.headers["authorization"].startswith("Bearer ")
        assert client.event_hooks["response"] == [auth.refuse_coded_answer]
        assert client.follow_redirects is False and client._trust_env is False
    finally:
        CLOCK.run(client.aclose)
    for value, coded in CODINGS.items():
        headers = httpx.Headers([("Content-Encoding", value)] if value else [])
        assert auth.content_coded(headers) is coded, value
    assert auth.content_coded(httpx.Headers([("Content-Encoding", "identity"), ("Content-Encoding", "gzip")]))

    class Unread(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("the body of a coded answer was read")
            yield b""                                         # pragma: no cover

    async def answers():
        request = httpx.Request("POST", "http://127.0.0.1:9/mcp/")
        coded = httpx.Response(200, headers={"Content-Encoding": "deflate, deflate"}, stream=Unread(), request=request)
        with pytest.raises(httpx.DecodingError) as refused:
            await auth.refuse_coded_answer(coded)
        plain = httpx.Response(200, headers={"Content-Encoding": "identity"}, stream=Unread(), request=request)
        await auth.refuse_coded_answer(plain)                 # no error, no read
        return str(refused.value)

    text = CLOCK.run(answers)
    assert text == "coded answer refused (a Content-Encoding other than identity); its body was not read"
