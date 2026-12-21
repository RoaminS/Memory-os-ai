"""4.5.0, Lot 2 (D4: P5 repealed for transient failures only): the stdio relay outlives an absent, starting or restarted
server, PURE.

The REAL ``relay.serve`` (its owner, ``Relay``, ``DurableRelay``, ``SessionView``) between the official ``ClientSession``
(memory streams) and the fake upstream of ``test_relay_hardening_440`` behind ``relay._open``: no network, no store, no
model, no process. The pauses between background attempts are the test's: ``relay._next_within`` hands back the hand at
once when the test says so, after the delay was recorded; nothing here waits for a real duration.

Over real HTTP and real processes: ``test_startup_450.py`` and ``bench/resilience_450.py``."""
from __future__ import annotations

import json
import random
from contextlib import asynccontextmanager, contextmanager

import anyio
import httpx
import mcp.types as types
import pytest
from mcp import ClientSession
from mcp.shared.exceptions import McpError
from mcp.shared.message import SessionMessage

from memory_os_v4 import __version__, http_security, server
from memory_os_v4.ops import durable_relay, relay
from memory_os_v4.ops.auth import SecretFileError
import test_relay_hardening_440 as hardening
from test_relay_hardening_440 import (DRAW, NAME, STORE_A, STORE_B, VERSION, FakeSession, attestation, fails, result, run,
                                      sdk_timeout)

world = hardening.world             # the fixture: the fake upstream behind ``relay._open``
REFUSED = ConnectionError("connection refused")
MUTATION = "memory_block_set"


@pytest.fixture(autouse=True)
def receipts(monkeypatch):
    """The fake server reads a receipt by its request_id (the double of 4.4.0 took that read for a preflight)."""
    real = FakeSession.call_tool

    async def call_tool(self, name, arguments=None):
        if name == "memory_request_status" and "request_id" in (arguments or {}):
            self.upstream.calls.append((self.number, name, dict(arguments)))
            store = self.upstream.active
            receipt = self.upstream.receipts.get((store, arguments["request_id"]), {"status": "not_found"})
            return result(attestation(store, request_id=arguments["request_id"], **receipt))
        return await real(self, name, arguments)
    monkeypatch.setattr(FakeSession, "call_tool", call_tool)


def down(upstream, first=0, last=10_000):
    upstream.opens.update({n: REFUSED for n in range(first, last)})


def status_error(status, *, method="tools/call", name=MUTATION, request_id="m"):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {"name": name, "arguments": {"request_id": request_id}}}
    request = httpx.Request("POST", "http://127.0.0.1:9/mcp/", json=body)
    return ExceptionGroup("transport", [httpx.HTTPStatusError(str(status), request=request,
                                                              response=httpx.Response(status, request=request))])


class Background:
    """``relay._next_within`` driven by the test: each pause is recorded, then held until :meth:`tick`."""

    def __init__(self, monkeypatch):
        self.delays, self.waiting = [], 0
        self._ticks, self._allowed = anyio.create_memory_object_stream(10_000)
        real = relay._next_or_none

        async def next_within(requests, delay):
            self.delays.append(delay)
            self.waiting += 1
            box = {}
            try:
                async with anyio.create_task_group() as group:
                    async def asked():
                        box["request"] = await real(requests)
                        group.cancel_scope.cancel()

                    async def ticked():
                        await self._allowed.receive()
                        group.cancel_scope.cancel()
                    group.start_soon(asked)
                    group.start_soon(ticked)
            finally:
                self.waiting -= 1
            return ("request" in box), box.get("request")
        monkeypatch.setattr(relay, "_next_within", next_within)
        self.filtered = 0               # the attempts that asked for the guard before they sent the token

        async def require_memory_server(settings, **_):
            self.filtered += 1
        monkeypatch.setattr(relay, "_require_memory_server", require_memory_server, raising=False)

    async def tick(self, count=1):
        for _ in range(count):
            await until(lambda: self.waiting)
            before = len(self.delays)
            self._ticks.send_nowait(None)
            await until(lambda: not self.waiting or len(self.delays) > before)


async def until(condition, what="the expected state"):
    with anyio.fail_after(20):
        while not condition():
            await anyio.sleep(0)
    return True


def session(world, monkeypatch, scenario, *, stdin_only=False):
    """``scenario(client, told)`` against the real ``relay.serve``; ``told``: the notifications received. Returns what
    the scenario returned, once ``serve`` returned too."""
    told = []

    async def main():
        to_relay, relay_in = anyio.create_memory_object_stream[SessionMessage | Exception](32)
        relay_out, from_relay = anyio.create_memory_object_stream[SessionMessage](32)

        @asynccontextmanager
        async def stdio():
            async with relay_in, relay_out:
                yield relay_in, relay_out

        async def heard(message):
            if isinstance(message, types.ServerNotification):
                told.append(message.root.method)

        monkeypatch.setattr(relay, "stdio_server", stdio)
        box = {}
        with anyio.fail_after(60):
            async with anyio.create_task_group() as group:
                group.start_soon(relay.serve, world.settings)
                async with to_relay, from_relay:
                    async with ClientSession(from_relay, to_relay, message_handler=heard) as client:
                        box["init"] = await client.initialize()
                        box["value"] = await scenario(client, told, box["init"])
        return box["value"]
    return anyio.run(main)


def refusal(answer):
    assert answer.isError and "nothing was sent" in answer.content[0].text, answer
    return answer.structuredContent


# ============================================================================ the start without any upstream
def test_initialize_and_tools_are_served_without_an_upstream_and_a_call_says_that_nothing_was_sent(world, monkeypatch):
    background = Background(monkeypatch)
    down(world.upstream)

    async def scenario(client, told, init):
        assert init.serverInfo.name == NAME and init.serverInfo.version == __version__
        assert init.instructions == server.server.instructions
        assert init.capabilities.tools.listChanged is True and init.capabilities.resources is not None
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert tools == set(server.TOOL_MODELS) - {"memory_open_dashboard", "memory_list_items"}     # no UI client
        for name, arguments in (("memory_search", {"query": "q"}), (MUTATION, {"name": "n", "text": "t"})):
            assert refusal(await client.call_tool(name, arguments)) == {
                "ok": False, "code": "upstream_unavailable", "outcome": "not_started", "sent": False,
                "retryable": True, "message": f"upstream_unavailable: {relay.UNAVAILABLE}"}
        brief = await client.call_tool("memory_session_brief", {})
        assert json.loads(brief.content[0].text)["code"] == "upstream_unavailable"
        local = (await client.call_tool("memory_request_status", {})).structuredContent
        assert local["unresolved_count"] == 0 and local["connection"]["upstream"]["state"] == "unavailable"
        await background.tick(3)
        assert told == []
        return local

    session(world, monkeypatch, scenario)
    assert world.upstream.calls == [] and world.upstream.opened == []


def test_an_upstream_that_accepts_and_says_nothing_never_holds_initialize(world, monkeypatch):
    monkeypatch.setattr(relay, "START_GRACE_S", 0.05)
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", 0.2)
    monkeypatch.setattr(relay, "OWNER_CLOSE_S", 0.2)

    async def hang(stack, settings):
        await anyio.sleep_forever()
    monkeypatch.setattr(relay, "_open", hang)

    async def scenario(client, told, init):
        assert init.serverInfo.version == __version__
        assert refusal(await client.call_tool("memory_search", {"query": "q"}))["code"] == "control_timeout"
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("failure,code", [
    (SecretFileError("token_missing: nothing sent"), "token_missing"),
    (SecretFileError("unsafe"), "token_invalid"),
    (status_error(401), "authentication_rejected"),
    (status_error(421), "host_rejected"),
    (status_error(404), "upstream_unavailable"),          # another HTTP service on the port
    (McpError(types.ErrorData(code=32600, message="Session terminated")), "upstream_unavailable"),
    (httpx.DecodingError("coded answer"), "upstream_unavailable"),
])
def test_a_closed_failure_at_the_start_still_ends_the_relay(world, capsys, failure, code):
    world.upstream.opens = {n: failure for n in range(4)}
    with pytest.raises(SystemExit) as caught:
        anyio.run(relay.serve, world.settings)
    assert caught.value.code == 1
    assert capsys.readouterr().err.startswith(f"memory-os relay: cannot reach {world.settings.url}: {code}\n")


def test_a_store_that_is_not_attested_is_closed_and_one_that_is_opening_is_transient(world, monkeypatch, capsys):
    world.upstream.probes = {n: result({"ok": True, "contract": "l3-v1"}) for n in range(4)}
    with pytest.raises(SystemExit):
        anyio.run(relay.serve, world.settings)
    assert "identity_unverified" in capsys.readouterr().err
    background = Background(monkeypatch)
    probes = world.upstream.probe_count
    starting = result({"ok": False, "code": "engine_initializing", "outcome": "not_started", "retryable": True})
    world.upstream.probes = {probes + n: starting for n in range(10)}

    async def scenario(client, told, init):
        answer = refusal(await client.call_tool("memory_search", {"query": "q"}))
        assert answer["code"] == "upstream_not_ready" and answer["retryable"] is True
        world.upstream.probes = {}                                              # the store is open
        await background.tick()
        await until(lambda: told == ["notifications/tools/list_changed"])
        assert not (await client.call_tool("memory_search", {"query": "q"})).isError
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("failure,expected", [
    (REFUSED, True), (httpx.ConnectError("x"), True), (httpx.ReadTimeout("x"), True), (TimeoutError(), True),
    (sdk_timeout(), True), (McpError(types.ErrorData(code=types.CONNECTION_CLOSED, message="x")), True),
    (status_error(429), True), (status_error(503), True), (status_error(500), True), (status_error(599), True), (relay.RelayConnectError("connect_timeout"), True),
    (relay.RelayConnectError("upstream_not_ready"), True), (relay.RelayConnectError("identity_unverified"), False),
    (relay.RelayConnectError("host_rejected"), False), (relay.IdentityChanged(), False), (status_error(412), False),
    (status_error(413), False), (status_error(403), False), (SecretFileError("token_missing: x"), False),
    (McpError(types.ErrorData(code=-32602, message="x")), False), (ValueError("x"), False),
    (ExceptionGroup("g", [REFUSED, SecretFileError("token_missing: x")]), False),
])
def test_what_is_transient(failure, expected):
    assert relay.transient(failure) is expected
    assert relay.transient(ExceptionGroup("outer", [failure])) is expected


# ============================================================================== the return of the server
def test_the_server_started_later_serves_the_next_call_without_a_new_client(world, monkeypatch):
    background = Background(monkeypatch)
    up = world.upstream
    down(up)

    async def scenario(client, told, init):
        await background.tick(5)
        up.opens = {}                                                           # the server is started now
        answer = await client.call_tool("memory_search", {"query": "q"})         # no tick: the call itself reconnects
        assert answer.structuredContent == {"ok": True, "tool": "memory_search", "store": STORE_A}
        await until(lambda: told == ["notifications/tools/list_changed"])
        assert {tool.name for tool in (await client.list_tools()).tools} == {
            "memory_search", "memory_add_facts", "memory_request_status"}        # the upstream's own catalog
    session(world, monkeypatch, scenario)


def test_background_attempts_are_single_growing_capped_and_announce_the_return_once(world, monkeypatch):
    background = Background(monkeypatch)
    up = world.upstream
    down(up)

    async def scenario(client, told, init):
        await background.tick(8)
        await until(lambda: background.waiting)
        assert background.delays == [0.375, 0.75, 1.5, 3.0, 6.0, 11.25, 11.25, 11.25, 11.25]
        assert up.connections == 4 + 8                        # the first sequence, then one attempt per pause
        up.opens = {}
        await background.tick()
        await until(lambda: told == ["notifications/tools/list_changed"])
        for _ in range(50):
            await anyio.sleep(0)
        assert told == ["notifications/tools/list_changed"] and not background.waiting       # connected: no more pause
    session(world, monkeypatch, scenario)


def test_the_pauses_are_pure_and_start_again_once_for_a_server_that_is_opening_its_store(monkeypatch):
    monkeypatch.setattr(relay, "_jitter", lambda: DRAW)
    pauses = relay._Pauses()
    assert [pauses.after(REFUSED) for _ in range(3)] == [0.375, 0.75, 1.5]
    assert pauses.after(TimeoutError()) == 3.0                     # another kind of failure: still growing
    starting = relay.RelayConnectError("upstream_not_ready")
    assert [pauses.after(starting), pauses.after(REFUSED), pauses.after(starting)] == [0.375, 0.75, 1.5]       # once
    for draw, share in ((0.0, 0.5), (1.0, 1.0), (7.0, 1.0)):
        monkeypatch.setattr(relay, "_jitter", lambda draw=draw: draw)
        pauses = relay._Pauses()
        assert [pauses.after(REFUSED) for _ in range(40)][-1] == share * relay.BACKGROUND_MAX_S


def test_a_reconnection_without_outage_nor_new_tools_is_silent(world, monkeypatch):
    async def scenario(client, told, init):
        world.tokens.append("token-2")                                          # a rotation: the owner reconnects
        assert not (await client.call_tool("memory_search", {"query": "q"})).isError
        assert world.upstream.connections == 2
        for _ in range(100):
            await anyio.sleep(0)
        assert told == []
    session(world, monkeypatch, scenario)


def test_a_request_queued_behind_a_background_attempt_has_its_own_sequence(world, monkeypatch):
    background = Background(monkeypatch)
    up = world.upstream
    down(up)
    held, release = anyio.Event(), anyio.Event()

    async def scenario(client, told, init):
        await until(lambda: background.waiting)
        original = relay._open

        async def slow(stack, settings):
            held.set()
            await release.wait()
            monkeypatch.setattr(relay, "_open", original)
            up.opens = {}                                      # the server comes up as this attempt fails
            raise REFUSED
        monkeypatch.setattr(relay, "_open", slow)
        box = {}

        async def ask():
            box["answer"] = await client.call_tool("memory_search", {"query": "q"})
        async with anyio.create_task_group() as group:
            group.start_soon(background.tick)
            await held.wait()
            group.start_soon(ask)
            for _ in range(50):
                await anyio.sleep(0)
            release.set()
        assert not box["answer"].isError
    session(world, monkeypatch, scenario)


# =================================================================================== identity (menace 4, D4)
def test_another_version_on_the_same_store_is_verified_again_then_served(world, monkeypatch):
    up = world.upstream
    up.opens = {1: (NAME, "9.9.9")}

    async def scenario(client, told, init):
        assert init.serverInfo.version == VERSION
        world.tokens.append("token-2")
        assert not (await client.call_tool("memory_search", {"query": "q"})).isError
        assert [call[1] for call in up.calls if call[0] == 1] == ["memory_request_status", "tools/list", "memory_search"]
        report = (await client.call_tool("memory_request_status", {})).structuredContent["connection"]["upstream"]
        assert report["state"] == "ready" and report["identity"] == {
            "server_name": NAME, "server_version": "9.9.9", "store_instance_id": STORE_A}
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("announced,store", [((NAME, VERSION), STORE_B), ((NAME, "9.9.9"), STORE_B),
                                             (("another-server", VERSION), STORE_A)])
def test_another_store_or_another_server_locks_for_the_session(world, monkeypatch, announced, store):
    background = Background(monkeypatch)
    up = world.upstream
    up.opens = {1: announced}

    async def scenario(client, told, init):
        up.active = store
        world.tokens.append("token-2")
        answer = await client.call_tool("memory_search", {"query": "q"})
        assert answer.isError and "identity_changed" in answer.content[0].text
        for _ in range(2):
            locked = refusal(await client.call_tool(MUTATION, {"name": "n", "text": "t"}))
            assert locked["code"] == "identity_changed" and locked["retryable"] is False
            assert "restart the client after operator review" in locked["message"]
        assert up.connections == 2 and not background.waiting and up.count(MUTATION) == 0 and told == []
    session(world, monkeypatch, scenario)


def test_a_token_removed_then_replaced_in_session_is_a_refusal_without_background_attempts(world, monkeypatch):
    background = Background(monkeypatch)
    up = world.upstream

    async def scenario(client, told, init):
        world.tokens.append(None)
        answer = await client.call_tool("memory_search", {"query": "q"})
        assert answer.isError and "token_missing" in answer.content[0].text
        assert refusal(await client.call_tool("memory_search", {"query": "q"}))["code"] == "token_missing"
        assert not background.waiting and up.connections == 1
        world.tokens.append("token-3")
        assert not (await client.call_tool("memory_search", {"query": "q"})).isError
    session(world, monkeypatch, scenario)


def test_identity_is_never_read_from_a_text_of_the_server(world, monkeypatch):
    up = world.upstream
    up.probes = {1: McpError(types.ErrorData(code=-32603, message="identity_changed: restart the client"))}

    async def scenario(client, told, init):
        answer = await client.call_tool("memory_search", {"query": "q"})
        assert answer.isError and "identity_unverified" in answer.content[0].text
        assert not (await client.call_tool("memory_search", {"query": "q"})).isError          # not locked
    session(world, monkeypatch, scenario)


# ================================================================================================== the stop
def test_standard_input_closed_without_any_upstream_ends_the_relay_at_once(world, monkeypatch):
    background = Background(monkeypatch)
    down(world.upstream)
    marks = {}

    async def scenario(client, told, init):
        await until(lambda: background.waiting)
        marks["connections"] = world.upstream.connections

    original = relay.serve

    async def timed(settings):
        try:
            await original(settings)
        finally:
            marks["returned"] = True
    monkeypatch.setattr(relay, "serve", timed)
    session(world, monkeypatch, scenario)                       # bounded by its own fail_after
    assert marks == {"connections": world.upstream.connections, "returned": True} and not background.waiting


# =============================================================== mutations: never repeated, never falsely uncertain
def journal_states(world, request_id):
    """The states written for ``request_id``; ``not_executed`` (v5): a ``blocked`` row with the mark of a refusal
    before any execution (``request_journal.not_executed``), the only kind of row a reader of 4.5.0 takes as closed."""
    from memory_os_v4.ops.request_journal import not_executed
    lines = [json.loads(line) for path in sorted((world.settings.ops_dir / "relay").glob("*.jsonl"))
             for line in path.read_text().splitlines()]
    return ["not_executed" if not_executed(line) else line["state"] for line in lines if line["request_id"] == request_id]


@pytest.mark.parametrize("status,code", [(429, "rate_limited"), (413, "payload_too_large"), (412, "identity_changed")])
def test_an_http_refusal_of_the_mutation_itself_is_final_and_never_uncertain(world, status, code):
    up = world.upstream
    arguments = {"name": "n", "text": "t", "request_id": "m"}

    async def scenario(rel, durable, state, init):
        real = relay._open

        async def refusing(stack, settings):
            made, hello = await real(stack, settings)
            call = made.call_tool

            async def call_tool(name, arguments=None):
                if name == MUTATION:
                    up.calls.append((made.number, name, dict(arguments)))
                    raise status_error(status)
                return await call(name, arguments)
            made.call_tool = call_tool
            return made, hello
        relay._open = refusing
        try:
            world.tokens.append("token-2")
            with pytest.raises(durable_relay.PreflightRefusal) as caught:
                await durable.call(MUTATION, arguments)
        finally:
            relay._open = real
        details = caught.value.details
        assert (details["code"], details["outcome"], details["attempt_outcome"]) == (
            code, "not_started", "refused_before_execution")
        assert details["retryable"] is (status == 429) and "uncertain" not in str(caught.value)
        assert "this attempt was not executed" in details["message"] and "SAME request_id" in details["message"]
        assert up.count(MUTATION) == 1 and up.executions("m") == 0
        local = (await durable.call("memory_request_status", {})).structuredContent
        assert local["unresolved_count"] == 0 and [row["outcome"] for row in local["recent_completed"]] == ["not_started"]
        if status != 412:
            world.tokens.append("token-3")
            assert (await durable.call(MUTATION, arguments)).structuredContent["effect"] == 1     # the caller's choice
        else:
            assert state.locked

    run(world, scenario)
    assert journal_states(world, "m")[:3] == ["prepared", "sending", "not_executed"]


def test_only_the_refusal_of_the_call_itself_proves_that_it_was_not_executed():
    assert relay.refused_call(status_error(429), MUTATION, "m") == "rate_limited"
    for other in (status_error(429, method="tools/list"), status_error(429, name="memory_request_status"),
                  status_error(429, request_id="another"), status_error(401), status_error(500), REFUSED):
        assert relay.refused_call(other, MUTATION, "m") is None


def test_a_refused_read_is_final_and_not_repeated(world):
    up = world.upstream

    async def scenario(rel, durable, state, init):
        async def refused(session):
            up.calls.append((0, "refused", {}))
            raise status_error(429, name="memory_search")
        caught = await fails(rel.submit(refused, replay=True), f"rate_limited: {relay.REFUSED}")
        assert caught.relay_error["code"] == "rate_limited" and up.count("refused") == 1
    run(world, scenario)


def answering(monkeypatch, answer, *, enforced=True, after=None):
    """The server's answer to the mutation is ``answer``; ``enforced``: it offers the expected-store header; ``after``:
    what it answers to the receipt read that may follow."""
    real = relay._open

    async def opened(stack, settings):
        made, hello = await real(stack, settings)
        call, sent = made.call_tool, []

        async def call_tool(name, arguments=None):
            if name == MUTATION:
                sent.append(name)
                made.upstream.calls.append((made.number, name, dict(arguments)))
                return answer
            if sent and "request_id" in (arguments or {}) and after is not None:
                return after
            return await call(name, arguments)
        made.call_tool, made.expected_store_offered = call_tool, lambda: enforced
        return made, hello
    monkeypatch.setattr(relay, "_open", opened)
    return lambda: monkeypatch.setattr(relay, "_open", real)


NOT_STARTED = {"ok": False, "code": "empty_validity_window", "outcome": "not_started", "error": "fixed text"}
INITIALIZING = {"ok": False, "code": "engine_initializing", "outcome": "not_started", "retryable": True}
UNKNOWN = {"ok": False, "code": "engine_initializing", "outcome": "unknown", "retryable": True}


@pytest.mark.parametrize("answer,enforced", [(NOT_STARTED, True), (NOT_STARTED, False), (INITIALIZING, True),
                                             (UNKNOWN, True), (UNKNOWN, False)])
def test_a_mutation_that_its_store_says_not_started_is_closed_and_never_in_the_way(world, monkeypatch, answer, enforced):
    """Until 4.4.1 every such refusal stayed ``blocked``: reported as uncertain for ever, its request_id unusable."""
    up = world.upstream
    restore = answering(monkeypatch, result(answer), enforced=enforced)

    async def scenario(rel, durable, state, init):
        refused = await durable.call(MUTATION, {"name": "n", "text": "wrong", "request_id": "m"})
        # The server's own answer; "unknown" asks for the same request_id, so it is said.
        assert refused.structuredContent == ({**answer, "request_id": "m"} if answer is UNKNOWN else answer)
        local = (await durable.call("memory_request_status", {})).structuredContent
        assert local["unresolved_count"] == 0 and local["recent_completed"][0]["outcome"] == "not_started"
        restore()
        world.tokens.append("token-2")
        corrected = await durable.call(MUTATION, {"name": "n", "text": "right", "request_id": "m"})
        assert corrected.structuredContent["effect"] == 1
    run(world, scenario)
    assert journal_states(world, "m") == ["prepared", "sending", "not_executed", "prepared", "sending", "completed"]
    assert up.executions("m") == 1


@pytest.mark.parametrize("answer,enforced,after", [
    (result({"ok": False, "error": "no outcome"}), True, None),
    (result({"ok": False, "code": "x", "outcome": "partially_applied"}), True, None),
    (result({"ok": False, "outcome": "not_started"}), True, None),
    (result(text="{not json"), True, None), (result(NOT_STARTED, error=True), True, None),
    (result(NOT_STARTED), False, result({"ok": False, "code": "engine_initializing"})),             # no proof of the store
    (result(NOT_STARTED), False, result(attestation(STORE_B, request_id="m", status="not_found"))),        # another store
    (result(NOT_STARTED), False, result(attestation(STORE_A, request_id="m", status="pending"))),
    (result(NOT_STARTED), True, result(attestation(STORE_A, request_id="m", status="pending"))),     # JSONL, reserved
    (result(INITIALIZING), False, result({"ok": False, "code": "engine_initializing"})),
    (result({**NOT_STARTED, "code": "store_mismatch"}), False, result({"ok": False, "code": "engine_initializing"})),
])
def test_an_answer_that_proves_nothing_stays_blocked(world, monkeypatch, answer, enforced, after):
    answering(monkeypatch, answer, enforced=enforced, after=after)

    async def scenario(rel, durable, state, init):
        await durable.call(MUTATION, {"name": "n", "text": "t", "request_id": "m"})
        assert (await durable.call("memory_request_status", {})).structuredContent["unresolved_count"] == 1
        await fails(durable.call(MUTATION, {"name": "n", "text": "t", "request_id": "m"}), "sent")
        assert world.upstream.count(MUTATION) == 1
    run(world, scenario)
    assert journal_states(world, "m") == ["prepared", "sending", "blocked"]


def test_a_refusal_never_hides_an_uncertain_attempt_of_another_relay(tmp_path):
    from memory_os_v4.ops.request_journal import NOT_EXECUTED, RelayJournal
    row = {"request_id": "m", "scope": "s", "operation": MUTATION, "raw_args_sha256": "a" * 64, "store_instance_id": "i"}
    url = "http://127.0.0.1:9/mcp/"
    first = RelayJournal(tmp_path / "relay", url, "first")
    first.append({**row, "result_sha256": NOT_EXECUTED}, "blocked")
    first.close()
    second = RelayJournal(tmp_path / "relay", url, "second")
    assert second.status()["unresolved_count"] == 0
    second.append(row, "sending")                               # sent again, and cut
    assert second.status()["unresolved_count"] == 1
    second.append({**row, "result_sha256": "b" * 64}, "completed")
    assert second.status()["unresolved_count"] == 0
    second.close()


@pytest.mark.parametrize("offered", [True, False])
def test_the_mutation_alone_names_the_expected_store_and_the_guarantee_is_claimed_only_when_offered(world, monkeypatch,
                                                                                                    offered):
    """An older server ignores the header: ``connection.expected_store`` then says so."""
    up, seen, client = world.upstream, [], httpx.AsyncClient()
    real = relay._open

    async def wired(stack, settings):
        made, hello = await real(stack, settings)
        call = made.call_tool

        @contextmanager
        def expecting(store):
            with relay._expecting_store(client, store):
                yield
        made.expecting_store = expecting

        async def call_tool(name, arguments=None):
            seen.append((name, client.headers.get(http_security.EXPECTED_STORE_HEADER)))
            return await call(name, arguments)
        made.call_tool = call_tool
        if offered:
            made.expected_store_offered = lambda: True
        return made, hello
    monkeypatch.setattr(relay, "_open", wired)

    async def scenario(rel, durable, state, init):
        await durable.call(MUTATION, {"name": "n", "text": "t", "request_id": "m"})
        await durable.call("memory_search", {"query": "q"})
        report = (await durable.call("memory_request_status", {})).structuredContent["connection"]
        assert report["expected_store"] == ("enforced" if offered else "not_offered_upstream")
    run(world, scenario)
    assert [name for name, header in seen if header is not None] == [MUTATION]
    assert dict(seen)[MUTATION] == http_security.store_digest(STORE_A)
    assert up.executions("m") == 1


def test_a_hundred_cuts_at_random_points_never_execute_a_mutation_twice(world, monkeypatch):
    """Cuts before and after the effect, SDK timeouts, refusals, restarts of the server (absent for a while, back in
    another version), and a caller that asks again with the SAME request_id: at most one execution each, exactly one
    when the caller was told so."""
    up, rng = world.upstream, random.Random(450)
    version = iter(range(1, 10_000))

    async def scenario(client, told, init):
        cuts = 0
        for index in range(100):
            rid = f"cut-{index}"
            kind = rng.choice(["before", "after", "timeout", "restart"])
            if kind == "restart":
                first = up.connections
                up.opens = {first + n: REFUSED for n in range(rng.randrange(1, 4))}
                up.opens.update({first + n: (NAME, f"4.5.{next(version)}") for n in range(4, 12)})
                world.tokens.append(f"token-{index}")               # the connection is lost before the request
            else:
                up.faults[(MUTATION, rid)] = [kind]
            cuts += 1
            first_answer = await client.call_tool(MUTATION, {"name": "n", "text": "t", "request_id": rid})
            again = await client.call_tool(MUTATION, {"name": "n", "text": "t", "request_id": rid})
            executed = up.executions(rid)
            assert executed <= 1 and up.count(MUTATION) <= index + 1
            assert executed == (kind in ("after", "restart")), (kind, first_answer, again)
            # "after": uncertain, then resolved by the receipt; "before"/"timeout": uncertain and never sent again.
            assert first_answer.isError is (kind != "restart")
            assert again.isError is (kind in ("before", "timeout"))
            assert not first_answer.isError or "uncertain" in first_answer.content[0].text
        return cuts

    assert session(world, monkeypatch, scenario) == 100
    assert max(up.effects.values()) == 1
