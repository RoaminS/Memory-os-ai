"""4.5.0, Lot 2, after the adversarial review of its first version: the two blocking findings (B1: a reconnection loop
without any pause; B2: a mutation already recorded said "not executed") and the other corrections. Most of these tests
fail on that first version; the others keep a limit that the corrections must not cross (what stays a failure, what
stays uncertain), each proved by the mutant that removes its guard.

Relay: the REAL ``relay.serve`` on the fake upstream of ``test_relay_hardening_440``, on a clock that the test owns (the
pauses advance it and cost nothing): what is counted is connections per virtual second. Server: the REAL server of
``test_startup_450``, its encoder held by the test."""
from __future__ import annotations

import dataclasses
import http.client
import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anyio
import httpx
import mcp.types
import pytest

import test_owned_model_cache as cache
import test_ops
import test_relay_resilience_450 as resilience
import test_startup_450 as started
from memory_os_v4 import server, startup
from memory_os_v4.ops import auth, backup, provision, relay
from memory_os_v4.ops.settings import OpsSettings
from test_relay_hardening_440 import FakeSession, STORE_A, fails, result
from test_relay_resilience_450 import REFUSED, refusal, session, until

world, receipts = resilience.world, resilience.receipts
held, environment = started.held, started.environment
m, settings = cache.m, test_ops.settings

RUNAWAY = 150                   # connections past which a loop is declared endless (the first version made 85 per second)
FILTER = relay._require_memory_server       # the real one: the fixture ``world`` replaces it by the fake upstream's


def http_error(status, retry_after=None):
    request = httpx.Request("POST", "http://127.0.0.1:9/mcp/", json={"method": "tools/list"})
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return ExceptionGroup("transport", [httpx.HTTPStatusError(str(status), request=request,
                                                              response=httpx.Response(status, headers=headers,
                                                                                      request=request))])


class Clock:
    """The time of the relay's pauses. ``horizon``: past it the background waits for ever; ``opened``: when each
    connection was made."""

    def __init__(self, monkeypatch, upstream, horizon):
        self.now, self.horizon, self.opened, self.filtered = 100.0, 100.0 + horizon, [], 0
        real_next, real_open = relay._next_or_none, relay._open

        async def next_within(requests, delay):
            assert delay > 0
            if self.now + delay > self.horizon:
                return True, await real_next(requests)
            for _ in range(3):
                await anyio.sleep(0)
            try:
                return True, requests.receive_nowait()
            except anyio.WouldBlock:
                self.now += delay
                return False, None
            except (anyio.EndOfStream, anyio.ClosedResourceError):
                return True, None

        async def backoff_wait(delay, abandoned):
            self.now += delay

        async def opened(stack, given):
            self.opened.append(self.now)
            if len(self.opened) > RUNAWAY:
                await anyio.sleep_forever()             # the loop is proved: do not burn the machine
            return await real_open(stack, given)

        async def require_memory_server(given, **_):
            self.filtered += 1
        monkeypatch.setattr(relay, "_now", lambda: self.now, raising=False)
        monkeypatch.setattr(relay, "_next_within", next_within)
        monkeypatch.setattr(relay, "_backoff_wait", backoff_wait)
        monkeypatch.setattr(relay, "_open", opened)
        monkeypatch.setattr(relay, "_require_memory_server", require_memory_server, raising=False)
        monkeypatch.setattr(relay, "START_GRACE_S", 0.1)        # of real time, for the first version only

    async def quiet(self):
        """Until the background has nothing more to do before the horizon."""
        with anyio.move_on_after(5):
            seen, calm = -1, 0
            while calm < 200 and len(self.opened) <= RUNAWAY:
                calm = calm + 1 if seen == (len(self.opened), self.now) else 0
                seen = (len(self.opened), self.now)
                await anyio.sleep(0)


def failing_catalog(monkeypatch, failure):
    async def list_tools(self):
        self.upstream.calls.append((self.number, "tools/list", {}))
        raise failure
    monkeypatch.setattr(FakeSession, "list_tools", list_tools)


# =============================================================================== B1: every failure has its pause
@pytest.mark.parametrize("failure", [REFUSED, http_error(429), http_error(500), http_error(404)],
                         ids=["lost", "429", "500", "404"])
def test_b1_a_catalog_that_always_fails_costs_growing_pauses_and_never_the_session(world, monkeypatch, failure):
    """The store is verified, then ``tools/list`` fails, for ever, from the very first connection."""
    failing_catalog(monkeypatch, failure)
    clock = Clock(monkeypatch, world.upstream, 600)

    async def scenario(client, told, init):
        await clock.quiet()
        assert len(clock.opened) <= RUNAWAY, "endless loop"
        # Ten minutes: at most one connection per capped pause (7.5 to 15 s), after the short ones of the beginning.
        assert len(clock.opened) <= 600 / (relay.BACKGROUND_MAX_S / 2) + 12, len(clock.opened)
        gaps = [after - before for before, after in zip(clock.opened[2:], clock.opened[3:])]
        if relay.transient(failure):
            assert min(gaps) > 0 and min(gaps[-5:]) >= relay.BACKGROUND_MAX_S / 2
        else:
            assert gaps == []           # a definitive answer: nothing more until the next call
        answer = await client.call_tool("memory_search", {"query": "q"})             # 4.4.1 served it too
        assert not answer.isError and answer.structuredContent["store"] == STORE_A
        assert len((await client.list_tools()).tools) == len(server.TOOL_MODELS) - 2      # this installation's catalog
        assert len(told) <= 2
    session(world, monkeypatch, scenario)


def test_b1_a_catalog_that_comes_back_is_shown_without_a_new_connection(world, monkeypatch):
    real = FakeSession.list_tools
    failing_catalog(monkeypatch, http_error(503))
    clock = Clock(monkeypatch, world.upstream, 0.0)                 # no background reading before the test says so

    async def scenario(client, told, init):
        await client.call_tool("memory_search", {"query": "q"})
        before = len(clock.opened)
        monkeypatch.setattr(FakeSession, "list_tools", real)
        clock.horizon += 60
        await client.call_tool("memory_search", {"query": "q"})
        await clock.quiet()
        await until(lambda: told and told[-1] == "notifications/tools/list_changed")
        assert {tool.name for tool in (await client.list_tools()).tools} == {
            "memory_search", "memory_add_facts", "memory_request_status"}
        assert len(clock.opened) == before
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("failures", [[http_error(500)], [http_error(429)], [http_error(500), REFUSED, http_error(429)]],
                         ids=["500", "429", "alternating"])
def test_b1_a_lasting_server_error_never_ends_the_relay_and_the_pauses_grow(world, monkeypatch, failures):
    world.upstream.opens = {n: failures[n % len(failures)] for n in range(10_000)}
    clock = Clock(monkeypatch, world.upstream, 900)

    async def scenario(client, told, init):
        await clock.quiet()
        assert len(clock.opened) <= 900 / (relay.BACKGROUND_MAX_S / 2) + 12, len(clock.opened)
        assert refusal(await client.call_tool("memory_search", {"query": "q"}))["retryable"] is True
        world.upstream.opens = {}
        served = await client.call_tool("memory_search", {"query": "q"})
        assert not served.isError, served
        assert told == [] or told == ["notifications/tools/list_changed"]
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("asked,respected", [("7", 7.0), ("45", 45.0), ("86400", 60.0), ("soon", 0.0), ("-5", 0.0)])
def test_retry_after_is_respected_within_its_bound(world, monkeypatch, asked, respected):
    world.upstream.opens = {n: http_error(429, asked) for n in range(10_000)}
    clock = Clock(monkeypatch, world.upstream, 600)

    async def scenario(client, told, init):
        await clock.quiet()
        gaps = [after - before for before, after in zip(clock.opened, clock.opened[1:])]
        assert min(gaps) >= max(respected, 0.1), gaps[:6]
        assert max(gaps) <= max(respected, relay.BACKGROUND_MAX_S)
        if respected > relay.BACKOFF_MAX_S:                         # a call does not go around it: refused at once
            before = len(clock.opened)
            answer = refusal(await client.call_tool("memory_search", {"query": "q"}))
            assert answer["code"] == "rate_limited" and "asks its clients to wait" in answer["message"]
            assert len(clock.opened) == before
    session(world, monkeypatch, scenario)


# ======================================================================= the token is not handed to any listener
def test_every_attempt_is_filtered_before_the_token_is_sent(world, monkeypatch):
    """v5 (finding 3 of the review): the first attempt and those a call asks for too, not only the background ones."""
    resilience.down(world.upstream)
    background = resilience.Background(monkeypatch)

    async def scenario(client, told, init):
        await until(lambda: background.waiting)
        first = background.filtered
        assert first == relay.RECONNECT_ATTEMPTS == world.upstream.connections      # each attempt of the first sequence
        await client.call_tool("memory_search", {"query": "q"})
        assert background.filtered == world.upstream.connections > first           # the sequence of the call
        await background.tick(2)
        assert background.filtered == world.upstream.connections
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("status,headers,expected", [
    (401, {"WWW-Authenticate": "Bearer"}, None), (401, {}, "identity_unverified"),
    (401, {"WWW-Authenticate": "Basic realm=x"}, "identity_unverified"), (200, {}, "identity_unverified"),
    (404, {}, "identity_unverified"), (421, {}, "host_rejected"), (503, {}, "upstream_unavailable"),
])
@pytest.mark.parametrize("known", [True, False], ids=["after-a-verified-server", "before-any"])
def test_the_filter_sends_no_token_and_accepts_only_the_answer_of_the_guard(world, status, headers, expected, known):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", "0")
            self.end_headers()
    listener = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=listener.serve_forever, daemon=True).start()
    import dataclasses
    given = dataclasses.replace(world.settings, url=f"http://127.0.0.1:{listener.server_address[1]}/mcp/")
    try:
        async def filtered():
            return await FILTER(given, known=known)
        if expected is None:
            anyio.run(filtered)
        else:
            with pytest.raises(Exception) as caught:
                anyio.run(filtered)
            assert relay.error_code(caught.value) == expected
            # Looked at again later; another service before any verified server is closed (P5, v5).
            again = expected == "upstream_unavailable" or (expected == "identity_unverified" and known)
            assert relay.transient(caught.value) is again
    finally:
        listener.shutdown()
        listener.server_close()
    assert seen == [("/health", None)]


# ============================================================================== B2: the receipt before the refusal
FACT = {"facts": [{"text": "A recorded fact."}], "project": "p", "request_id": "same"}


def test_b2_a_recorded_mutation_is_replayed_while_the_model_loads_and_when_it_failed(environment, held):
    held.release.set()
    with started.serving() as running:
        running.until("ready", status=200)
        first = running.call("memory_add_facts", FACT)
        assert len(first["added"]) == 1
    held.release.clear()
    held.entered.clear()
    held.fail = RuntimeError("synthetic")
    with started.serving() as running:
        assert held.entered.wait(started.WAIT_S)
        for reason in ("retrieval_loading", "retrieval_unavailable"):
            running.until(reason)
            before = server._engine.store._connection.total_changes
            assert running.call("memory_add_facts", FACT) == first, reason
            preflight = running.call("memory_request_status", {"operation": "memory_add_facts", "arguments": FACT})
            assert preflight["contract"] == "l3-v2" and preflight["status"] == "unknown", reason     # goes on
            other = running.call("memory_add_facts", {**FACT, "facts": [{"text": "Another."}]})
            assert other["ok"] is False and "already used" in other["error"]
            new = running.call("memory_add_facts", {**FACT, "request_id": "new"})
            assert (new["code"], new["outcome"]) == (
                "engine_initializing" if reason == "retrieval_loading" else "retrieval_unavailable", "not_started")
            assert server._engine.store._connection.total_changes == before
            held.release.set()
        assert len([item for item in server._engine.store.all(False) if item.kind == "fact"]) == 1


def test_b2_before_the_store_is_open_the_state_of_a_request_id_is_not_known(environment):
    asked = server.TOOL_MODELS["memory_add_facts"](**FACT)
    server._startup = startup.EngineStartup(lambda stopped: None)               # never started: ``starting``
    try:
        answer = server.local_call("memory_add_facts", FACT)
        assert (answer["code"], answer["outcome"], answer["same_request_id"]) == ("engine_initializing", "unknown", True)
        assert "nothing was executed" not in answer["error"] and "SAME request_id" in answer["error"]
        assert server._receipt_first("memory_add_facts", asked, "engine_initializing") == answer
        without = server.local_call("memory_add_facts", {k: v for k, v in FACT.items() if k != "request_id"})
        assert without["outcome"] == "not_started"                              # this call, and no earlier one to speak of
    finally:
        server._startup = None


def test_b2_the_relay_gives_the_receipt_of_an_attempt_it_could_not_see(world, monkeypatch):
    """The mutation was executed for another relay (its journal is invisible here); the server then answers this one as
    the first version did, "not started", while its receipt says otherwise: the receipt wins."""
    up = world.upstream
    up.receipts[(STORE_A, "m")] = {"status": "completed", "result": {"ok": True, "effect": 1}}
    resilience.answering(monkeypatch, result(resilience.INITIALIZING))

    async def scenario(rel, durable, state, init):
        answer = await durable.call(resilience.MUTATION, {"name": "n", "text": "t", "request_id": "m"})
        assert answer.structuredContent == {"ok": True, "effect": 1}
        [row] = (await durable.call("memory_request_status", {})).structuredContent["recent_completed"]
        assert "outcome" not in row
    resilience.run(world, scenario)


def test_b2_an_attempt_refused_before_the_store_was_open_is_closed_by_the_first_reading(world, monkeypatch):
    """Nothing can be proved at once: ``blocked``; the caller asks again with the same request_id, as it was told."""
    starting = result({"ok": False, "code": "engine_initializing"})
    restore = resilience.answering(monkeypatch, result(resilience.UNKNOWN), after=starting)

    async def scenario(rel, durable, state, init):
        call = {"name": "n", "text": "t", "request_id": "m"}
        await durable.call(resilience.MUTATION, call)
        assert (await durable.call("memory_request_status", {})).structuredContent["unresolved_count"] == 1
        restore()
        world.tokens.append("token-2")
        assert (await durable.call(resilience.MUTATION, call)).structuredContent["effect"] == 1
        assert (await durable.call("memory_request_status", {})).structuredContent["unresolved_count"] == 0
    resilience.run(world, scenario)
    assert resilience.journal_states(world, "m") == ["prepared", "sending", "blocked", "not_executed", "prepared",
                                                     "sending", "completed"]
    assert world.upstream.executions("m") == 1


def test_an_uncertain_attempt_is_never_closed_by_the_same_reading(world):
    """A lost answer (no refusal at all) and no receipt yet: the attempt may still be running; it stays in the way."""
    world.upstream.faults = {(resilience.MUTATION, "m"): ["before"]}

    async def scenario(rel, durable, state, init):
        call = {"name": "n", "text": "t", "request_id": "m"}
        await fails(durable.call(resilience.MUTATION, call), "outcome uncertain")
        await fails(durable.call(resilience.MUTATION, call), "unresolved_request")
    resilience.run(world, scenario)
    assert world.upstream.executions("m") == 0


# ============================================================================================ the start-up thread
class NativePanic(BaseException):
    """The shape of a panic of a native library: not an ``Exception``."""


def test_a_native_panic_of_the_model_is_a_failure_like_another_and_can_be_tried_again(environment, held):
    held.fail = NativePanic("synthetic")
    held.release.set()
    with started.serving() as running:
        assert running.until("retrieval_unavailable")["engine_state"] == "failed"
        assert running.call("memory_task_list", {"project": "p"})["count"] == 0
        assert server._engine._retrieval_loading is False


@pytest.mark.parametrize("state,reason", [("retrieval_loading", "retrieval_unavailable"), ("store_ready", "retrieval_unavailable"),
                                          ("starting", "store_failed")])
def test_a_thread_that_died_without_a_word_is_a_failure(state, reason):
    fatal = []
    given = startup.EngineStartup(lambda stopped: None, on_fatal=lambda: fatal.append(1))
    given.state = state
    given._spawn(lambda: None)
    given._thread.join(10)
    assert given.state == "failed" and given.reason == given.not_ready() == reason
    assert len(fatal) == (state == "starting") and (given.error is not None) is (state == "starting")


def test_a_stop_between_the_copy_and_the_model_never_loads_it():
    loaded = []
    given = startup.EngineStartup(lambda stopped: None, prepare_model=lambda: given._stopped.set())
    given._engine = type("Engine", (), {"load_retrieval": lambda self: loaded.append(1)})()
    given._load()
    assert loaded == [] and given.state == "retrieval_loading"


def test_every_stop_together_waits_one_bound_below_ten_seconds(monkeypatch):
    """The lifespan, then ``run``: the first version waited twice 15 s (launchd kills at 20 s)."""
    now, release = [0.0], threading.Event()
    given = startup.EngineStartup(lambda stopped: release.wait(60))
    given.start()
    real = threading.Thread.join
    monkeypatch.setattr(startup, "monotonic", lambda: now[0])

    def join(self, timeout=None):
        if self is given._thread and timeout is not None:
            now[0] += timeout
            return None
        return real(self, timeout)
    monkeypatch.setattr(threading.Thread, "join", join)
    given.stop()
    given.stop()
    release.set()
    real(given._thread, 10)
    assert now[0] <= startup.STOP_WAIT_S + 0.1 < 10


# ================================================================================================ the model copy
def test_a_stop_is_read_by_the_copy_itself_and_leaves_nothing(m, monkeypatch):
    cache.fill(m.shared)
    stop, real = [], provision._staged_copy

    def copying(item, partial):
        stop.append(1)                          # asked for while the first file is being copied
        real(item, partial)
    monkeypatch.setattr(provision, "_staged_copy", copying)
    with provision.interrupted_by(lambda: bool(stop)), pytest.raises(SystemExit):
        provision.own_local_model()
    assert len(stop) == 1 and not any(m.owned.iterdir())
    monkeypatch.setattr(provision, "_staged_copy", real)
    assert provision.own_local_model() == "copied"


@pytest.mark.parametrize("alive", [False, True])
def test_what_a_killed_copy_left_is_removed_by_the_next_start_only_if_its_server_is_dead(m, alive):
    from memory_os_v4 import _winfs
    cache.fill(m.shared)
    m.owned.mkdir(parents=True)
    lock, left = m.owned / provision.LOCK_NAME, m.owned / (provision.STARTUP_STAGE + "left")
    fd = _winfs.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, provision.STARTUP_LOCK)
    left.mkdir()
    (left / "00.part").write_bytes(b"half a model")
    if alive:
        _winfs.lock(fd)
        with pytest.raises(provision.ProvisionError, match="lock exists"):
            provision.own_local_model(wait_s=0.01)
        assert lock.exists() and (left / "00.part").exists()
        os.close(fd)
        return
    os.close(fd)
    assert provision.own_local_model() == "copied"
    assert not lock.exists() and not left.exists()


# ==================================================================================================== the backup
WARNED = ("indexes_not_ready", "retrieval_unavailable", "retrieval_loading", "model_not_loaded", "store_ready")


@pytest.mark.posix_only("launchd-sim")
@pytest.mark.parametrize("ready,health,reason", [
    *(((503, warned, True), 200, warned) for warned in WARNED),
    # v5 (finding 4 of the review): a reason of the list proves nothing alone; the answer must say it proved the store.
    *(((503, warned, checked), 200, None) for warned in WARNED for checked in (False, None, "true", 1)),
    *(((503, refusal_, True), 200, None) for refusal_ in (
        "store_failed", "store_integrity", "blocks_integrity", "requests_integrity", "integrity_check_failed",
        "writer_lease_missing", "store_transaction_active", "starting", "engine_busy", "a_reason_of_a_later_version")),
    ((503, "purge_registry_not_applied", True), 200, None), ((503, "purge_registry_altered", True), 200, None),
    ((503, "retrieval_loading", True), -1, None), ((-1, None, None), -1, None), ((500, None, None), 200, None),
    ((503, None, True), 200, None),
])
def test_a_backup_whose_service_came_back_without_being_ready_succeeds_with_a_warning(settings, monkeypatch, ready, health,
                                                                                      reason):
    backup.create_backup_key(settings.backup_key)
    test_ops._no_service(monkeypatch, loaded=True)

    def http_get(url, given, timeout=3.0):
        if url.endswith("/ready"):
            body = {"ok": False, "reason": ready[1], **({} if ready[2] is None else {"store_checked": ready[2]})}
            return ready[0], b"" if ready[1] is None else json.dumps(body).encode()
        return health, b'{"ok": true, "engine_state": "failed"}' if health == 200 else b""
    monkeypatch.setattr(auth, "http_get", http_get)
    monkeypatch.setattr(backup, "_wait_healthy", lambda *a, **k: False)             # 90 s of it, never 200
    record = backup.backup(settings)
    assert record["archive_ok"] is True and record["ok"] is (reason is not None), record
    if reason is None:
        assert "warnings" not in record and record["service_restored"] is False and record["restart_manual"]
    else:
        [warning] = record["warnings"]
        assert warning.startswith("service_not_ready: ") and f"({reason})" in warning
        assert record["service_ready_reason"] == reason and record["service_restored"] is True


def test_every_reason_of_ready_is_classified_for_the_backup():
    """A reason added to ``/ready`` is a failure of the backup until somebody decides otherwise, here and there."""
    import inspect
    import re
    from memory_os_v4 import readiness
    given = set(re.findall(r"return False, ['\"]([a-z_]+)['\"]", inspect.getsource(readiness)))
    given |= set(startup.STATES) - {"ready", "failed"} | {"store_failed", "retrieval_unavailable"}
    ready_for_the_wait = {"engine_not_loaded"}                              # judged by ``auth.ready_ok``
    failures = {"store_failed", "store_integrity", "blocks_integrity", "requests_integrity", "integrity_check_failed",
                "writer_lease_missing", "store_transaction_active", "starting", "engine_busy"}
    assert given == backup.READY_WARNINGS | failures | ready_for_the_wait
    assert not backup.READY_WARNINGS & failures
    # Lot 5: a store that a purge forbids is a failure too, whatever the code (``/ready`` gives it as it is).
    from memory_os_v4 import engine_errors, purge_registry
    raised = set(re.findall(r'PurgeRegistryError\(\s*"([a-z_]+)"', inspect.getsource(purge_registry)))
    assert raised == engine_errors.STORE_REFUSALS and not backup.READY_WARNINGS & engine_errors.STORE_REFUSALS


@pytest.mark.posix_only("launchd-sim")
def test_a_backup_never_takes_another_process_for_the_service_put_back(settings, monkeypatch):
    backup.create_backup_key(settings.backup_key)
    test_ops._no_service(monkeypatch, loaded=True)
    monkeypatch.setattr(backup, "_wait_healthy", lambda *a, **k: False)
    monkeypatch.setattr(backup, "_back_but_not_ready", lambda given: "engine_busy")
    monkeypatch.setattr(backup, "_responder_pid", lambda given: 1)                  # not the process of the job
    record = backup.backup(settings)
    assert record["archive_ok"] is True and record["ok"] is False and record["restart_manual"]


# ============================================================================================ the cost of the start
def test_the_local_handshake_is_the_one_of_the_server_of_this_installation():
    import mcp.types as types
    options = server.server.create_initialization_options()
    made = relay.local_initialize()
    assert made.capabilities.model_dump() == options.capabilities.model_dump()
    assert (made.serverInfo.name, made.serverInfo.version, made.instructions) == (
        options.server_name, options.server_version, options.instructions)
    assert made.protocolVersion == types.LATEST_PROTOCOL_VERSION


def test_the_relay_never_imports_the_engine_before_the_handshake():
    import subprocess
    import sys
    code = ("import sys, memory_os_v4.ops.relay as relay; relay.local_initialize(); "
            "print([n for n in ('numpy', 'faiss', 'memory_os_v4.memory', 'memory_os_v4.server') if n in sys.modules]); "
            "from memory_os_v4 import MemoryV4, MemoryItem, SearchHit; print(MemoryV4.__module__)")
    made = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert made.stdout.split("\n")[:2] == ["[]", "memory_os_v4.memory"], made.stderr


def test_a_stdio_server_has_its_engine_before_it_reads_standard_input():
    """Trial r1: imported by the thread of the first call, numpy never came back on Windows while another thread waited on
    standard input. Nothing here can hang on macOS or Linux: the order is what is checked."""
    import subprocess
    import sys
    code = ("import asyncio, sys; from memory_os_v4 import server\n"
            "before = 'numpy' in sys.modules\n"
            "def run(coroutine):\n"
            "    coroutine.close(); print([before, *(n in sys.modules for n in ('numpy', 'memory_os_v4.memory'))])\n"
            "asyncio.run = run; sys.argv = ['server']; server.run()")
    made = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert made.stdout.split("\n")[0] == "[False, True, True]", made.stderr


def test_the_server_module_is_imported_without_the_engine():
    import subprocess
    import sys
    code = ("import sys, memory_os_v4.server as server; "
            "print([n for n in ('numpy', 'faiss', 'torch', 'memory_os_v4.memory') if n in sys.modules])")
    made = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert made.stdout.strip() == "[]", made.stderr


def test_the_http_client_of_the_relay_trusts_no_certificate_authority(settings, monkeypatch):
    import ssl
    auth.create_token(settings.token_file)
    seen = []
    monkeypatch.setattr(httpx, "AsyncClient", lambda **given: seen.append(given["verify"]))
    auth.http_client(settings)
    [context] = seen
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname and context.get_ca_certs() == []


# ============================================================================ the second review: what had no test
class Through:
    """The REAL relay (``start_upstream``, a real HTTP client) against the REAL server of ``test_startup_450``."""

    def __init__(self, running):
        self.running = running

    def run(self, scenario):
        async def main():
            async with anyio.create_task_group() as group:
                rel, durable, state, init = await relay.start_upstream(started.settings_of(self.running), group)
                try:
                    with anyio.fail_after(started.WAIT_S):
                        return await scenario(durable)
                finally:
                    durable.close()
                    await rel.aclose()
        return anyio.run(main)


def test_the_guarantee_is_never_claimed_of_a_server_that_does_not_announce_it(environment, monkeypatch):
    """A server older than 4.5.0 on the wire: the same one, its announcement removed from every answer. Judged again at
    each mutation, on the answer to ITS preflight."""
    from memory_os_v4 import http_security
    started.lexical(monkeypatch)
    real, silent = server._build_http_app, []
    name = http_security.EXPECTED_STORE_CONTRACT_HEADER.lower().encode()

    def build(host, port):
        app = real(host, port)

        async def older(scope, receive, send):
            async def without(message):
                if silent and message["type"] == "http.response.start":
                    message = {**message, "headers": [pair for pair in message["headers"] if pair[0].lower() != name]}
                await send(message)
            await app(scope, receive, without)
        return older
    monkeypatch.setattr(server, "_build_http_app", build)

    async def scenario(durable):
        seen = []
        for index, quiet in enumerate((True, False, True)):
            silent[:] = [1] if quiet else []
            await durable.call("memory_task_create", {"project": "p", "title": "t", "request_id": f"t-{index}"})
            local = (await durable.call("memory_request_status", {})).structuredContent
            seen.append(local["connection"]["expected_store"])
        return seen
    with started.serving() as running:
        running.until("ready", status=200)
        assert Through(running).run(scenario) == ["not_offered_upstream", "enforced", "not_offered_upstream"]


@pytest.mark.parametrize("failure,status", [(http_error(500), 500), (http_error(503), 503), (http_error(502), 502)])
def test_a_server_that_answers_an_error_is_not_called_unreachable(world, monkeypatch, failure, status):
    world.upstream.opens = {n: failure for n in range(10_000)}
    Clock(monkeypatch, world.upstream, 0.0)

    async def scenario(client, told, init):
        answer = refusal(await client.call_tool("memory_search", {"query": "q"}))
        assert answer["code"] == "upstream_unavailable" and answer["http_status"] == status and answer["retryable"] is True
        assert f"answers with an error (HTTP {status})" in answer["message"] and "unreachable" not in answer["message"]
        local = (await client.call_tool("memory_request_status", {})).structuredContent
        assert local["connection"]["last_error"]["http_status"] == status
        world.upstream.opens = {n: REFUSED for n in range(10_000)}                      # now nobody answers
        answer = refusal(await client.call_tool("memory_search", {"query": "q"}))
        assert "unreachable" in answer["message"] and "http_status" not in answer
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("given", [None, "mine"])
@pytest.mark.parametrize("after", [None, result({"ok": False, "code": "engine_initializing"})], ids=["closed", "blocked"])
def test_the_request_id_to_send_again_is_always_said(world, monkeypatch, given, after):
    restore = resilience.answering(monkeypatch, result(resilience.UNKNOWN), after=after)

    async def scenario(rel, durable, state, init):
        call = {"name": "n", "text": "t", **({} if given is None else {"request_id": given})}
        answer = (await durable.call(resilience.MUTATION, call)).structuredContent
        assert answer["outcome"] == "unknown" and (answer["request_id"] == given if given else len(answer["request_id"]) == 32)
        restore()
        world.tokens.append("token-2")
        again = await durable.call(resilience.MUTATION, {**call, "request_id": answer["request_id"]})
        assert again.structuredContent["effect"] == 1
        assert (await durable.call("memory_request_status", {})).structuredContent["unresolved_count"] == 0
        assert sum(world.upstream.effects.values()) == 1
    resilience.run(world, scenario)


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "localhost"])
def test_the_filter_accepts_a_real_server_on_each_loopback_host(environment, monkeypatch, host):
    """``validate_url`` admits the three. A real server bound on that address."""
    import dataclasses
    started.lexical(monkeypatch)
    bound = host.strip("[]")
    real = server._run_http
    monkeypatch.setattr(server, "_run_http", lambda _, port, **given: real(bound, port, **given))
    with started.serving(wait=False) as running:
        given = dataclasses.replace(started.settings_of(running), url=f"http://{host}:{running.port}/mcp/")

        async def until_accepted():
            with anyio.fail_after(started.WAIT_S):
                while True:
                    try:
                        return await FILTER(given)
                    except ConnectionError as exc:              # not bound yet; any other refusal is the failure
                        assert relay.error_code(exc) == "upstream_unavailable" and running.thread.is_alive(), exc
                        await anyio.sleep(0.01)
        anyio.run(until_accepted)


def test_a_retry_after_ends_the_sequence_of_a_call_at_once(world, monkeypatch):
    async def scenario(client, told, init):
        first = world.upstream.connections
        world.upstream.opens = {n: http_error(429, "45") for n in range(first, first + 100)}
        world.tokens.append("token-2")                                  # the next call has to connect again
        before = clock.now
        answer = await client.call_tool("memory_search", {"query": "q"})
        assert answer.isError and "rate_limited" in answer.content[0].text
        assert world.upstream.connections == first + 1 and clock.now == before         # one attempt, no pause of 45 s
    clock = Clock(monkeypatch, world.upstream, 0.0)
    session(world, monkeypatch, scenario)


def test_a_connection_that_ends_as_soon_as_it_is_made_keeps_the_pauses_growing(world, monkeypatch):
    """Verified, its catalog read, then lost while nobody asks for anything, every time."""
    real = relay._open

    async def short(stack, given):
        group = await stack.enter_async_context(anyio.create_task_group())
        stack.callback(group.cancel_scope.cancel)
        made = await real(stack, given)

        async def die():
            while world.upstream.count("tools/list") < world.upstream.connections:
                await anyio.sleep(0)
            for _ in range(5):
                await anyio.sleep(0)
            raise REFUSED
        group.start_soon(die)
        return made
    monkeypatch.setattr(relay, "_open", short)
    clock = Clock(monkeypatch, world.upstream, 600)

    async def scenario(client, told, init):
        await clock.quiet()
        assert 10 < len(clock.opened) <= 600 / (relay.BACKGROUND_MAX_S / 2) + 12, len(clock.opened)
    session(world, monkeypatch, scenario)


def test_a_call_after_a_known_loss_is_prepared_for_the_server_that_receives_it(world, monkeypatch):
    """The last connection was lost under a request (no attempt has failed since); the server that comes back is another
    version, whose ``memory_block_set`` does not know ``client_provenance``."""
    import mcp.types as types
    up = world.upstream
    clock = Clock(monkeypatch, up, 0.0)             # nothing in the background: the call finds the loss
    known = [True]

    async def list_tools(self):
        up.calls.append((self.number, "tools/list", {}))
        fields = {"name": {}, "text": {}, **({"client_provenance": {}} if known[0] else {})}
        return types.ListToolsResult(tools=[types.Tool(name=resilience.MUTATION, inputSchema={
            "type": "object", "properties": fields})])
    monkeypatch.setattr(FakeSession, "list_tools", list_tools)

    async def scenario(client, told, init):
        await client.call_tool(resilience.MUTATION, {"name": "n", "text": "t", "request_id": "one"})
        up.faults = {("memory_forget", "lost"): ["before"]}
        await client.call_tool("memory_forget", {"item_id": "x", "reason": "r", "request_id": "lost"})
        known[0] = False
        up.opens = {up.connections: (resilience.NAME, "4.4.0")}
        await client.call_tool(resilience.MUTATION, {"name": "n", "text": "t", "request_id": "two"})
        sent = {call[2]["request_id"]: call[2] for call in up.calls if call[1] == resilience.MUTATION}
        assert "client_provenance" in sent["one"] and "client_provenance" not in sent["two"]
        assert len(clock.opened) == 2
    session(world, monkeypatch, scenario)


def test_a_read_only_window_comes_before_the_receipts_as_always(environment, held, monkeypatch):
    monkeypatch.setenv("MEMORY_V4_WRITE_MODE", "read_only")
    with started.serving() as running:
        assert held.entered.wait(started.WAIT_S)
        monkeypatch.setattr(type(server._engine.requests), "lookup", lambda *a: pytest.fail("no receipt is looked for"))
        assert running.call("memory_add_facts", FACT)["code"] == "maintenance_window"


def test_a_panic_never_reaches_the_hook_of_the_thread(environment, held, monkeypatch):
    """Caught where it is raised: the hook would print its message, which may quote anything, on standard error."""
    seen = []
    monkeypatch.setattr(threading, "excepthook", lambda given: seen.append(given.exc_type))
    held.fail = NativePanic("synthetic")
    held.release.set()
    with started.serving() as running:
        running.until("retrieval_unavailable")
        server._startup._thread.join(10)
    assert seen == []


@pytest.mark.parametrize("content", [b"", b"an operator is provisioning\n"])
def test_a_lock_that_no_starting_server_wrote_is_never_taken_over(m, content):
    """Nobody holds it by the system, and leftovers of a copy lie next to it: it is still somebody's decision."""
    cache.fill(m.shared)
    m.owned.mkdir(parents=True)
    lock, left = m.owned / provision.LOCK_NAME, m.owned / (provision.STARTUP_STAGE + "left")
    lock.write_bytes(content)
    left.mkdir()
    assert provision._take_over(lock) is None
    with pytest.raises(provision.ProvisionError, match="lock exists"):
        provision.own_local_model(wait_s=0.01)
    assert lock.read_bytes() == content and left.exists()


def test_the_doctor_never_takes_a_refusal_for_the_resolution_of_another_attempt(settings):
    """As the relay's own report: the same request, refused for one relay and cut for another, is uncertain."""
    from memory_os_v4.ops import doctor
    from memory_os_v4.ops.request_journal import NOT_EXECUTED, RelayJournal, directory
    row = {"request_id": "m", "scope": "s", "operation": "memory_ingest", "raw_args_sha256": "a" * 64,
           "store_instance_id": "i"}

    def seen():
        [check] = [check for check in doctor.run(settings) if check.area == "relay-journals"]
        return check.status, check.detail.split(" orphan")[0]
    for client, state, digest, expected in (("one", "blocked", NOT_EXECUTED, ("PASS", "0")),
                                            ("two", "sending", None, ("WARN", "1")),
                                            ("three", "completed", "b" * 64, ("PASS", "0"))):
        journal = RelayJournal(directory(settings), settings.url, client)
        journal.append({**row, **({} if digest is None else {"result_sha256": digest})}, state)
        journal.close()
        assert seen() == expected, client


# =============================================================== v5: the findings of the review of v4 (round 1 of 2)
MUTATION = resilience.MUTATION


def _read_as_441(entries, endpoint, request_id, scope):
    """The three readings of the relay journals by 4.4.1, rule for rule (``v4.4.1``: ``RelayJournal.status``; ``doctor``
    has the same two lines; the preflight of ``DurableRelay.call``): what is resolved, what is uncertain, what is shown
    as completed, and whether an attempt with ``request_id`` is in the way of a new one. ``scan`` and the format of the
    records are those of 4.4.1, unchanged."""
    from memory_os_v4.ops.request_journal import RESOLVED, key
    resolved = {key(r) for r in entries if r["state"] in RESOLVED}
    unresolved = {key(r) for r in entries if key(r) not in resolved and r["endpoint_sha256"] == endpoint}
    completed = {key(r) for r in entries if r["state"] in RESOLVED and r["endpoint_sha256"] == endpoint}
    prior = [r for r in entries if r["endpoint_sha256"] == endpoint and r["request_id"] == request_id
             and r["scope"] == scope]
    return unresolved, completed, prior


@pytest.mark.parametrize("other", [None, "sending", "blocked", "completed"])
def test_v5_a_refusal_is_never_taken_for_an_operation_done_by_a_reader_of_441(world, monkeypatch, other):
    """Finding 1: the refusal of 4.5.0 (``not_started`` proved by the same store, no receipt) next to the journal of
    another relay, of 4.4.1, that holds an attempt of the SAME request (same key). v4 journaled the refusal
    ``completed``, which 4.4.1 took for the resolution of that other attempt, and hid it."""
    from memory_os_v4.ops import doctor
    from memory_os_v4.ops.request_journal import NOT_EXECUTED, STATES, RelayJournal, directory, key, scan
    resilience.answering(monkeypatch, result(resilience.NOT_STARTED))

    async def scenario(rel, durable, state, init):
        await durable.call(MUTATION, {"name": "n", "text": "t", "request_id": "m"})
    resilience.run(world, scenario)
    where = directory(world.settings)
    [refused] = scan(where)["entries"]
    assert (refused["state"], refused["result_sha256"]) == ("blocked", NOT_EXECUTED)       # the state of 4.4.0
    assert refused["state"] in STATES and set(refused) - {"journal"} == {
        "request_id", "scope", "operation", "raw_args_sha256", "store_instance_id", "endpoint_sha256", "state", "at",
        "pid", "result_sha256"}                                                         # the fields 4.4.1 writes
    if other is not None:                                       # the other relay, of 4.4.1 (its journal: same format)
        older = RelayJournal(where, world.settings.url, "older")
        row = {name: refused[name] for name in ("request_id", "scope", "operation", "raw_args_sha256",
                                                "store_instance_id")}
        older.append({**row, **({"result_sha256": "b" * 64} if other == "completed" else {})}, other)
        older.close()
    entries = scan(where)["entries"]
    unresolved, completed, prior = _read_as_441(entries, refused["endpoint_sha256"], "m", refused["scope"])
    # 4.4.1: uncertain, as after any refusal until 4.4.1, never shown as completed, and its request_id is in the way
    # (a status read, then ``unresolved_request``); only a real completion of the other relay resolves it.
    assert unresolved == (set() if other == "completed" else {key(refused)})
    assert completed == ({key(refused)} if other == "completed" else set())
    assert prior
    # 4.5.0: the refusal closes its own attempt only; the other relay's attempt stays uncertain until it completes.
    reader = RelayJournal(where, world.settings.url, "reader")
    try:
        assert reader.status()["unresolved_count"] == (1 if other in ("sending", "blocked") else 0)
    finally:
        reader.close()
    [check] = [check for check in doctor.run(world.settings) if check.area == "relay-journals"]
    assert check.status == ("WARN" if other in ("sending", "blocked") else "PASS"), check


def test_v5_a_mutation_that_finds_no_upstream_says_that_its_earlier_attempt_must_be_read_first(world, monkeypatch):
    """Finding 2: applied by the server, its answer lost; the server then away. The same request_id again: this attempt
    is not sent, but the logical operation is unknown: ``logical_status_required``, never ``retryable``."""
    background = resilience.Background(monkeypatch)
    up = world.upstream
    up.faults = {(MUTATION, "m"): ["after"]}

    async def scenario(client, told, init):
        lost = await client.call_tool(MUTATION, {"name": "n", "text": "t", "request_id": "m"})
        assert lost.isError and "outcome uncertain" in lost.content[0].text
        resilience.down(up, first=up.connections)
        again = refusal(await client.call_tool(MUTATION, {"name": "n", "text": "t", "request_id": "m"}))
        assert (again["code"], again["outcome"], again["sent"], again["attempt_outcome"]) == (
            "upstream_unavailable", "not_started", False, "not_sent")
        assert again["logical_status_required"] is True and again["retryable"] is False and again["request_id"] == "m"
        assert relay.EARLIER_ATTEMPT.strip() in again["message"]
        fresh = refusal(await client.call_tool(MUTATION, {"name": "n", "text": "t", "request_id": "fresh"}))
        assert fresh["retryable"] is True and "logical_status_required" not in fresh       # nothing journaled for it
        search = refusal(await client.call_tool("memory_search", {"query": "q", "request_id": "m"}))
        assert "logical_status_required" not in search                                      # not a mutation
        await background.tick()
    session(world, monkeypatch, scenario)
    assert up.executions("m") == 1 and up.count(MUTATION) == 1


class PlainService:
    """A plain HTTP service, nothing of a memory server: 404 to everything (``status``), every request recorded with
    whether it carried an Authorization header (never its value)."""

    def __init__(self, port=0, status=404):
        seen = self.seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                seen.append((self.command, self.path, "Authorization" in self.headers))
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_GET = do_POST = do_DELETE = answer
        self.listener = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.listener.server_address[1]
        threading.Thread(target=self.listener.serve_forever, daemon=True).start()

    def close(self):
        self.listener.shutdown()
        self.listener.server_close()


def test_v5_a_plain_service_on_the_port_never_receives_the_token_at_the_start(environment, monkeypatch, capsys):
    """Finding 3, the first connection: the REAL relay (its real HTTP client and token) on the port of a plain HTTP
    service: P5, exit 1, and the service saw nothing but ``GET /health`` without any Authorization."""
    import dataclasses
    from memory_os_v4.ops.settings import OpsSettings
    monkeypatch.setattr(relay, "BACKOFF_BASE_S", 0.01)
    monkeypatch.setattr(relay, "BACKOFF_MAX_S", 0.02)
    plain = PlainService()
    try:
        given = dataclasses.replace(OpsSettings.from_env(), url=f"http://127.0.0.1:{plain.port}/mcp/")
        assert auth.read_token(given.token_file)
        with pytest.raises(SystemExit) as caught:
            anyio.run(relay.serve, given)
    finally:
        plain.close()
    assert caught.value.code == 1
    assert capsys.readouterr().err == f"memory-os relay: cannot reach {given.url}: identity_unverified\n"
    assert plain.seen and set(plain.seen) == {("GET", "/health", False)}


def test_v5_a_server_replaced_by_a_plain_service_never_receives_the_token(environment, monkeypatch):
    """Finding 3, the reconnections: the REAL relay verifies a REAL server, which stops; a plain HTTP service takes its
    port. Neither the call that asks for a connection nor the attempts in the background send the token to it."""
    started.lexical(monkeypatch)
    background = resilience.Background(monkeypatch)
    monkeypatch.setattr(relay, "_require_memory_server", FILTER)          # the real filter, counted by nobody
    plain = []
    with started.serving() as running:
        running.until("ready", status=200)
        world_ = type("World", (), {"settings": started.settings_of(running)})

        async def scenario(client, told, init):
            assert not (await client.call_tool("memory_status", {})).isError          # the real server, verified
            await anyio.to_thread.run_sync(stop, running)
            plain.append(PlainService(running.port))
            for _ in range(2):
                answer = await client.call_tool("memory_status", {})
                assert answer.isError and "nothing was sent" in answer.content[0].text, answer
            assert refusal(await client.call_tool(MUTATION, {"name": "n", "text": "t"}))["sent"] is False
            await background.tick(3)
        try:
            session(world_, monkeypatch, scenario)
        finally:
            for service in plain:
                service.close()
    [service] = plain
    # v4: the first call after the replacement sent its probe, and the token, on a TCP connection the pool reopened.
    assert len(service.seen) >= 3 and set(service.seen) == {("GET", "/health", False)}


def stop(running):
    server._end_http_server()
    running.thread.join(started.WAIT_S)
    assert not running.thread.is_alive()


def _leaves(exc):
    if isinstance(exc, BaseExceptionGroup):
        for child in exc.exceptions:
            yield from _leaves(child)
    else:
        yield exc


@pytest.mark.parametrize("late,code", [
    (resilience.status_error(401), "authentication_rejected"),
    ("unattested", "identity_unverified"),
    (httpx.RemoteProtocolError("illegal status line: bytearray(b'HELLO')"), "upstream_unavailable"),
    (resilience.status_error(404), "upstream_unavailable"),                         # another HTTP service behind it
], ids=["401", "unattested", "malformed", "404"])
def test_v5_a_closed_failure_before_any_verified_server_ends_a_session_started_without_one(world, monkeypatch, capsys,
                                                                                            late, code):
    """Finding 5: started without any upstream (P5 repealed for that transient failure), then, before any verified
    connection, a CLOSED failure: the session ends, exit 1, the line of a refused start. v4 kept it open for ever."""
    background = resilience.Background(monkeypatch)
    up = world.upstream
    resilience.down(up)

    async def scenario(client, told, init):
        await until(lambda: background.waiting)
        if late == "unattested":
            up.opens = {}
            up.probes = {up.probe_count + n: result({"ok": True, "contract": "l3-v1"}) for n in range(20)}
        else:
            up.opens = {n: late for n in range(up.connections, up.connections + 20)}
        await background.tick()
        await anyio.sleep_forever()
    with pytest.raises(BaseException) as caught:
        session(world, monkeypatch, scenario)
    assert [leaf.code for leaf in _leaves(caught.value) if isinstance(leaf, SystemExit)] == [1], caught.value
    assert capsys.readouterr().err.endswith(f"memory-os relay: cannot reach {world.settings.url}: {code}\n")
    assert up.count(MUTATION) == 0


def test_v5_after_a_verified_server_a_closed_failure_is_a_refusal_and_the_session_stays(world, monkeypatch):
    """The limit of finding 5: once a server was verified in the session, as in 4.4.x, a refusal per call."""
    resilience.Background(monkeypatch)
    up = world.upstream

    async def scenario(client, told, init):
        assert not (await client.call_tool("memory_search", {"query": "q"})).isError
        up.opens = {n: resilience.status_error(401) for n in range(up.connections, up.connections + 20)}
        world.tokens.append("token-2")                                  # the next call connects again
        answer = await client.call_tool("memory_search", {"query": "q"})
        assert answer.isError and "authentication_rejected" in answer.content[0].text
        up.opens = {}
        world.tokens.append("token-3")
        assert not (await client.call_tool("memory_search", {"query": "q"})).isError      # the same session
    session(world, monkeypatch, scenario)


@pytest.mark.parametrize("answer,transient", [
    (b"HELLO WORLD\r\n\r\n", False),                                    # not HTTP: an invalid answer, closed
    (b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\nxx", False),       # malformed headers
    (b"", True),                                                        # closed before any answer: a cut
    (b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nshort", True),      # cut in the middle of its body
], ids=["not-http", "two-lengths", "closed", "cut-body"])
def test_v5_a_malformed_answer_is_closed_and_a_cut_connection_is_transient(answer, transient):
    """Finding 5: real httpx (the client of the relay) against a raw socket. Every case is an
    ``httpx.RemoteProtocolError``: only the cuts are transient (``relay.DISCONNECTED``)."""
    import socket
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        connection, _ = listener.accept()
        with connection:
            connection.recv(65536)
            if answer:
                connection.sendall(answer)
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    async def get():
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            response = await client.get(f"http://127.0.0.1:{listener.getsockname()[1]}/mcp/")
            await response.aread()
    try:
        with pytest.raises(httpx.RemoteProtocolError) as caught:
            anyio.run(get)
    finally:
        thread.join(10)
        listener.close()
    assert relay.transient(caught.value) is transient, caught.value
    assert relay.transient(ExceptionGroup("transport", [caught.value])) is transient


def test_v5_the_guard_of_new_connections_is_installed_or_the_client_is_refused(world):
    """The pool of httpx (0.28-0.29) and httpcore (1.0) as the relay reads it: a later version that moves it refuses
    the connection (``identity_unverified``), never sends a token without its guard. Nothing is opened here."""
    client = auth.http_client(world.settings)
    try:
        relay._guard_connections(client, world.settings, lambda: True)
        assert isinstance(client._transport._pool._network_backend, relay._GuardedBackend)
    finally:
        anyio.run(client.aclose)
    with pytest.raises(relay.RelayConnectError) as caught:
        relay._guard_connections(type("Elsewhere", (), {"_transport": None})(), world.settings, lambda: True)
    assert relay.error_code(caught.value) == "identity_unverified" and not relay.transient(caught.value)


# =============================================== v6: the attacks of the second internal review, over real connections
class Front:
    """A loopback listener in front of a REAL server (``behind``: its port; None: nobody). ``instead(kind)``: the bytes to
    answer in place of the real answer, AFTER the real server ran the request, the connection then closed; None: the real
    answer. ``before(kind)`` is called at each request. ``seen``: every request, with whether it carried a token."""

    def __init__(self, behind=None, instead=lambda kind: None, *, port=0, family=socket.AF_INET, before=lambda kind: None):
        front = self
        self.seen, self.links, self.behind, self.instead, self.before = [], [], behind, instead, before

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def setup(self):
                super().setup()
                front.links.append(self.connection)

            def answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                kind = f"{self.command} {self.path}"
                if body:
                    message = json.loads(body)
                    kind = message.get("method", "answer")              # the client's, to a ping
                    if kind == "tools/call":
                        kind, given = message["params"]["name"], message["params"]["arguments"]
                        if kind == "memory_request_status":
                            kind = "preflight" if "arguments" in given else "status" if "request_id" in given else "probe"
                front.seen.append((kind, "Authorization" in self.headers))
                front.before(kind)
                real = front.forward(self, body) if front.behind is not None else (404, [], b"")
                raw = front.instead(kind)
                raw = raw(real) if callable(raw) else raw                   # v8: made from the real answer
                if raw is not None:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    self.close_connection = True
                    return
                status, headers, data = real
                self.send_response(status)
                for key, value in headers:
                    if key.lower() not in ("content-length", "transfer-encoding", "connection", "date", "server"):
                        self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_DELETE = answer

        class Listener(ThreadingHTTPServer):
            address_family, daemon_threads = family, True

            def handle_error(self, *args):          # the client left: nothing to say
                pass
        self.listener = Listener(("127.0.0.1" if family == socket.AF_INET else "::1", port), Handler)
        self.port = self.listener.server_address[1]
        threading.Thread(target=self.listener.serve_forever, daemon=True).start()

    def forward(self, handler, body):
        link = http.client.HTTPConnection("127.0.0.1", self.behind, timeout=started.WAIT_S)
        try:
            link.request(handler.command, handler.path, body or None, {
                **{key: value for key, value in handler.headers.items()
                   if key.lower() not in ("host", "connection", "content-length")}, "Host": f"127.0.0.1:{self.behind}"})
            answer = link.getresponse()
            return answer.status, answer.getheaders(), answer.read()
        finally:
            link.close()

    def cut(self):
        """Every connection closed by the server's side: the pool of the client opens new ones."""
        for link in self.links:
            try:
                link.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def count(self, kind):
        return sum(1 for seen, _ in self.seen if seen == kind)

    def world(self, host="127.0.0.1"):
        return type("World", (), {"settings": dataclasses.replace(OpsSettings.from_env(),
                                                                  url=f"http://{host}:{self.port}/mcp/")})

    def close(self):
        self.listener.shutdown()
        self.listener.server_close()


def raw(status, body=b"", *headers):
    return b"\r\n".join([b"HTTP/1.1 " + status, *headers, b"Content-Length: %d" % len(body), b"", body])


JSON, SSE = b"Content-Type: application/json", b"Content-Type: text/event-stream"


@pytest.fixture
def quick(monkeypatch):
    """The bounds of the relay for real connections: short, none of them is what a test measures."""
    for name, value in (("CONNECT_TIMEOUT_S", 1.0), ("CONTROL_TIMEOUT_S", 1.0), ("CALL_TIMEOUT_S", 2.0), ("START_GRACE_S", 0.1),
                        ("BACKOFF_BASE_S", 0.01), ("BACKOFF_MAX_S", 0.02), ("RECONNECT_ATTEMPTS", 2),
                        ("BACKGROUND_BASE_S", 0.02), ("BACKGROUND_MAX_S", 0.05)):
        monkeypatch.setattr(relay, name, value)


@pytest.mark.parametrize("kind,answer", [
    ("GET /health", b"HELLO WORLD\r\n\r\n"),                                               # a service that is not HTTP
    ("GET /health", b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\nxx"),
    ("initialize", raw(b"200 OK", b"not json", JSON)),
    ("initialize", raw(b"200 OK", b'{"jsonrpc":"2.0","id":987654,"result":{}}', JSON)),     # not the answer to it
    ("initialize", raw(b"200 OK", b"<html></html>", b"Content-Type: text/html")),
    ("initialize", raw(b"307 Temporary Redirect", b"", b"Location: /mcp/")),
    ("probe", raw(b"200 OK", b'{"jsonrpc":"2.0","id":1,"result":{"cont', JSON)),               # a document cut short
    ("probe", raw(b"200 OK", b"event: message\ndata: not json\n\n", SSE)),
], ids=["not-http", "two-lengths", "not-json", "another-id", "html", "redirect", "cut-json", "not-json-event"])
def test_v6_an_answer_that_cannot_be_read_is_closed_at_the_start(environment, monkeypatch, capsys, quick, kind, answer):
    """P5: an invalid answer is a closed failure, never a silence. v5 took the filter's for a cut, and those of the SDK
    (which hands what it cannot read to the message handler, and lets the request wait) for a server that does not
    answer: the session stayed for ever."""
    started.lexical(monkeypatch)
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda seen: answer if seen == kind else None)

        async def scenario(client, told, init):
            await anyio.sleep(started.WAIT_S)
            raise AssertionError(f"still there: {front.seen}")
        try:
            with pytest.raises(BaseException) as caught:
                session(front.world(), monkeypatch, scenario)
        finally:
            front.close()
    assert [leaf.code for leaf in _leaves(caught.value) if isinstance(leaf, SystemExit)] == [1], caught.value
    assert "cannot reach" in capsys.readouterr().err
    if kind == "GET /health":
        assert set(front.seen) == {("GET /health", False)}


@pytest.mark.parametrize("answer", [
    raw(b"307 Temporary Redirect", b"", b"Location: /mcp/"), raw(b"308 Permanent Redirect", b"", b"Location: /mcp/"),
    raw(b"302 Found", b"", b"Location: /mcp/"), raw(b"500 No"), raw(b"503 No", b"", b"Retry-After: 0"), raw(b"404 No"),
    raw(b"401 No", b"", b"WWW-Authenticate: Bearer"), raw(b"421 No"), raw(b"202 Accepted"), b"", b"HELLO WORLD\r\n\r\n",
    b"HTTP/1.1 200 OK\r\n" + JSON + b"\r\nContent-Length: 1000\r\n\r\n{", raw(b"200 OK", b"not json", JSON),
    b"HTTP/1.1 200 OK\r\n" + SSE + b"\r\n\r\nid: 7\nretry: 1\ndata:\n\n",             # the SDK resumes this stream (GET)
], ids=["307", "308", "302", "500", "503", "404", "401", "421", "202", "closed", "not-http", "cut-body", "not-json", "event-cut"])
def test_v6_an_executed_mutation_is_posted_once_whatever_its_answer(environment, monkeypatch, quick, answer):
    """Counted by the listener: the real server ran the mutation, its answer is replaced. v5: ``mcp`` 1.30 follows a 307 or
    a 308 of the same origin by itself, whatever the client says: 21 posts of the same mutation."""
    started.lexical(monkeypatch)
    arguments = {"name": "project_state", "text": "t", "project": "p", "request_id": "m"}
    broken = [True]
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda kind: answer if kind == MUTATION and broken[0] else None)

        async def scenario(client, told, init):
            made = await client.call_tool(MUTATION, arguments)
            assert made.isError and "outcome uncertain" in made.content[0].text, made
            broken[0] = False
            assert not (await client.call_tool("memory_status", {})).isError                        # connected again
            local = (await client.call_tool("memory_request_status", {})).structuredContent
            assert local["unresolved_count"] == 1
            assert not (await client.call_tool(MUTATION, arguments)).isError              # its receipt, read
            return (await client.call_tool("memory_request_status", {"request_id": "m", "scope": local["unresolved"][0][
                "scope"]})).structuredContent
        try:
            assert session(front.world(), monkeypatch, scenario)["status"] == "completed"
        finally:
            front.close()
    assert front.count(MUTATION) == 1, front.seen


def test_v6_the_token_goes_to_the_address_that_passed_the_filter(environment, monkeypatch, quick):
    """``localhost`` is two addresses, a listener each: the real server on 127.0.0.1, and a plain service that appears on
    [::1], the same port, once the filter was answered. v5 resolved the name again and sent it the token."""
    try:
        socket.create_server(("::1", 0), family=socket.AF_INET6).close()
    except OSError:
        pytest.skip("no IPv6 loopback")
    started.lexical(monkeypatch)
    other = []
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, before=lambda kind: other or other.append(
            Front(port=front.port, family=socket.AF_INET6)))

        async def scenario(client, told, init):
            await client.call_tool("memory_status", {})
        try:
            session(front.world("localhost"), monkeypatch, scenario)
        except (BaseExceptionGroup, SystemExit) as caught:      # refused on [::1] later: closed, exit 1
            assert [leaf.code for leaf in _leaves(caught) if isinstance(leaf, SystemExit)] == [1], caught
        finally:
            for listener in (front, *other):
                listener.close()
    assert other and not any(token for _, token in other[0].seen), other[0].seen


def test_v6_the_port_taken_between_the_preflight_and_the_mutation(environment, monkeypatch, quick):
    """The connection closed after the preflight and another service on the port: the mutation never leaves."""
    from memory_os_v4.ops.request_journal import RelayJournal
    started.lexical(monkeypatch)
    taken, append = [False], RelayJournal.append
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda kind: raw(b"404 No") if taken[0] else None)

        def journaled(self, record, state):
            if state == "sending":
                taken[0] = True
                front.cut()
            return append(self, record, state)
        monkeypatch.setattr(RelayJournal, "append", journaled)

        async def scenario(client, told, init):
            assert not (await client.call_tool("memory_status", {})).isError
            made = await client.call_tool(MUTATION, {"name": "project_state", "text": "t", "project": "p",
                                                     "request_id": "m"})
            assert made.isError and "outcome uncertain" in made.content[0].text
        try:
            session(front.world(), monkeypatch, scenario)
        finally:
            front.close()
    after = front.seen[len(front.seen) - front.seen[::-1].index(("preflight", True)):]
    assert after and set(after) == {("GET /health", False)}, after


def test_v6_a_service_that_took_the_port_for_a_while_is_asked_again_in_the_first_connection_too(environment, monkeypatch,
                                                                                                quick):
    """``known`` is read at each use: v5 froze it before the first verification, so that a service met on the first
    connection was a closed failure, without any attempt in the background, and the return was never announced."""
    started.lexical(monkeypatch)
    away = [False]
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda kind: raw(b"404 No") if away[0] else None)

        async def scenario(client, told, init):
            assert not (await client.call_tool("memory_status", {})).isError
            away[0] = True
            front.cut()
            assert (await client.call_tool("memory_status", {})).isError
            before = len(front.seen)
            with anyio.fail_after(started.WAIT_S):
                while len(front.seen) < before + 2:                     # nobody asks: the background does
                    await anyio.sleep(0.01)
                away[0] = False
                while "notifications/tools/list_changed" not in told:
                    await anyio.sleep(0.01)
        try:
            session(front.world(), monkeypatch, scenario)
        finally:
            front.close()


@pytest.mark.parametrize("state", ["sending", "blocked", "refused"])
def test_v6_the_attempt_of_another_relay_still_running_is_read_too(world, monkeypatch, state):
    """Two relays of one endpoint, no upstream: the first sent ``m`` and is still RUNNING (its journal is locked, ``scan``
    only counts it). v5 told the second that ``m`` could be tried again."""
    from memory_os_v4.ops.request_journal import NOT_EXECUTED, RelayJournal, directory, scan
    resilience.Background(monkeypatch)
    resilience.down(world.upstream)
    first = RelayJournal(directory(world.settings), world.settings.url, "first")
    row = {"request_id": "m", "scope": "s", "operation": MUTATION, "raw_args_sha256": "a" * 64, "store_instance_id": "i"}
    first.append({**row, **({"result_sha256": NOT_EXECUTED} if state == "refused" else {})},
                 "blocked" if state == "refused" else state)

    async def scenario(client, told, init):
        return [refusal(await client.call_tool(MUTATION, {"name": "n", "text": "t", "request_id": name}))
                for name in ("m", "fresh")]
    try:
        assert scan(directory(world.settings))["active_journals"] == 1
        [again, fresh] = session(world, monkeypatch, scenario)
    finally:
        first.close()
    assert (again.get("logical_status_required"), again["retryable"]) == ((None, True) if state == "refused" else (True, False))
    assert fresh["retryable"] is True and "logical_status_required" not in fresh


# ================================================ v7: the findings of the second round (P5, one classification; the token)
UNREADABLE = {
    "not-json": raw(b"200 OK", b"not json", JSON), "empty": raw(b"200 OK", b"", JSON),
    "cut-json": raw(b"200 OK", b'{"jsonrpc":"2.0","id":1,"result":{"cont', JSON),
    "another-id": raw(b"200 OK", b'{"jsonrpc":"2.0","id":987654,"result":{}}', JSON),
    "no-result": raw(b"200 OK", b'{"jsonrpc":"2.0","id":%d,"result":{}}', JSON),
    "html": raw(b"200 OK", b"<html></html>", b"Content-Type: text/html"),
    "not-json-event": raw(b"200 OK", b"event: message\ndata: not json\n\n", SSE),
    "accepted": raw(b"202 Accepted"), "no-content": b"HTTP/1.1 204 No Content\r\n\r\n",
    # The SDK's own codes for a lost connection, but ANSWERED: an error of the peer.
    "closed-code": raw(b"200 OK", b'{"jsonrpc":"2.0","id":%d,"error":{"code":-32000,"message":"Connection closed"}}', JSON),
    "timeout-code": raw(b"200 OK", b'{"jsonrpc":"2.0","id":%d,"error":{"code":408,"message":"x"}}', JSON),
}


@pytest.mark.parametrize("order", ["sdk-first", "together", "relay-first"])
@pytest.mark.parametrize("kind,rank", [("initialize", 0), ("probe", 1)])
@pytest.mark.parametrize("answer", list(UNREADABLE))
def test_v7_an_unreadable_answer_is_closed_whichever_bound_ends_it(environment, monkeypatch, capsys, quick, answer, kind,
                                                                   rank, order):
    """The three orders of the bounds the settings accept: the session's own (``CALL_TIMEOUT_S``, the SDK's 408) before,
    with or after the relay's (``CONNECT_TIMEOUT_S`` of initialize, ``CONTROL_TIMEOUT_S`` of the probe). v6 knew the last
    one only: with ``CALL_TIMEOUT_S`` below, the session stayed for ever."""
    started.lexical(monkeypatch)
    bounds(monkeypatch, order)
    given = UNREADABLE[answer].replace(b"%d", b"%d" % rank)
    if b"%d" in UNREADABLE[answer]:
        given = given.replace(b"Content-Length: %d" % len(UNREADABLE[answer].split(b"\r\n\r\n", 1)[1]),
                              b"Content-Length: %d" % len(given.split(b"\r\n\r\n", 1)[1]))
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda seen: given if seen == kind else None)

        async def scenario(client, told, init):
            await anyio.sleep(started.WAIT_S)
            raise AssertionError(f"still there: {front.seen}")
        try:
            with pytest.raises(BaseException) as caught:
                session(front.world(), monkeypatch, scenario)
        finally:
            front.close()
    assert [leaf.code for leaf in _leaves(caught.value) if isinstance(leaf, SystemExit)] == [1], caught.value
    assert "cannot reach" in capsys.readouterr().err and front.count(kind)


@pytest.mark.parametrize("wrapped", ["bare", "group", "groups", "cause"])
@pytest.mark.parametrize("failure", ["sdk-408", "bound", "abandoned", "cut", "port", "wrapped-code"])
def test_v7_one_function_judges_every_failure(world, failure, wrapped):
    """:func:`relay.judged`, pure: a peer that answered something else closes every form of silence, wrapped or not; the
    same failure without such an answer stays transient; what was closed stays itself, with its code."""
    exc = {"sdk-408": resilience.sdk_timeout(), "bound": TimeoutError(), "abandoned": TimeoutError("caller abandoned"),
           "cut": httpx.ReadError("x"), "port": REFUSED,
           "wrapped-code": relay.RelayConnectError("connect_timeout")}[failure]
    if wrapped == "group":
        exc = ExceptionGroup("g", [exc])
    elif wrapped == "groups":
        exc = ExceptionGroup("g", [ExceptionGroup("h", [exc]), TimeoutError()])
    elif wrapped == "cause":
        outer = relay.RelayConnectError("identity_unverified", transient=True)
        outer.__cause__ = exc
        exc = outer
    connection = relay._Connection()
    connection.guarded, connection.answers = (lambda: False), relay._Answers(None, set(), strict=True)
    assert relay.judged(exc, connection) is exc and relay.transient(exc)
    connection.answers.note(ValueError("unreadable"))
    closed = relay.judged(exc, connection)
    assert not relay.transient(closed) and relay.error_code(closed) == "identity_unverified" and closed.__cause__ is exc
    for final in (auth.SecretFileError("token_missing: x"), relay.IdentityChanged(), http_error(401)):
        assert relay.judged(final, connection) is final
    connection.guarded = None                   # memory-os-admin ui, bridge verify: as in 4.4.0
    assert relay.judged(exc, connection) is exc


def test_v7_the_owner_keeps_no_failure_that_was_not_judged():
    """Source: in ``relay.owner``, what a failure leads to (``failure``, ``lost``: the pause, the end of the session, the
    next attempt) only ever comes from ``judged``, and ``transient`` is asked of nothing else. A new path that
    classifies by itself fails here."""
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(relay.owner))
    kept = {"failure", "lost", "verdict"}
    sources = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                pairs = (zip(target.elts, node.value.elts) if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple)
                         else [(target, node.value)])
                sources |= {ast.unparse(value) for name, value in pairs if isinstance(name, ast.Name) and name.id in kept}
    assert {text for text in sources if "judged(" in text} == {"judged(exc, connection)", "judged(refused.exc, connection)"}
    assert {text for text in sources if "judged(" not in text} <= {
        "None", "verdict", "lost", "failure if failure is not None else lost",
        "lost if lost is not None and transient(lost) else None"}, sources
    asked = [ast.unparse(node.args[0]) for node in ast.walk(tree)
             if isinstance(node, ast.Call) and ast.unparse(node.func) == "transient"]
    assert set(asked) <= {"failure", "lost"} and all(len(handler.name or "") for handler in ast.walk(tree)
                                                    if isinstance(handler, ast.ExceptHandler))
    # Elsewhere in the module: the two probes (their failure goes back to the owner) and what an answer proves.
    module = ast.parse(inspect.getsource(relay))
    callers = {function.name for function in ast.walk(module) if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
               for node in ast.walk(function) if isinstance(node, ast.Call) and ast.unparse(node.func) == "transient"}
    assert callers == {"owner", "judged", "_verify_connection", "_verify_request", "note"}


def spoil(path, how):
    """The token file as ``how`` says; what the relay must say of it."""
    kept = path.read_bytes()
    if how == "absent":
        path.unlink()
    elif how == "open-to-others":
        os.chmod(path, 0o644)
    elif how == "a-directory":
        path.unlink()
        path.mkdir()
    else:
        path.write_bytes({"empty": b"", "malformed": b"short\n", "not-ascii": "é".encode() * 40, "two-lines": kept + b"x\n",
                          "too-long": b"a" * 300}[how])

    def restore():
        if path.is_dir():
            path.rmdir()
        path.unlink(missing_ok=True)
        auth.write_secret_file(path, kept)
    return ("token_missing" if how == "absent" else "token_invalid"), kept.strip().decode(), restore


SPOILED = ["absent", "empty", "malformed", "not-ascii", "two-lines", "too-long", "a-directory",
           *(["open-to-others"] if os.name != "nt" else [])]        # a mode; Windows has access lists


@pytest.mark.parametrize("listening", [False, True], ids=["nobody", "plain-service"])
@pytest.mark.parametrize("how", SPOILED)
def test_v7_a_token_that_cannot_be_used_is_refused_at_once_whoever_listens(environment, monkeypatch, capsys, quick, how,
                                                                           listening):
    """P5: the token is judged locally, before any network. v6 asked the port first: nobody there, the relay stayed."""
    plain = Front()
    settings_ = plain.world().settings
    if not listening:
        plain.close()
    code, secret, _ = spoil(settings_.token_file, how)

    async def scenario(client, told, init):
        raise AssertionError("the client was answered")
    with pytest.raises(BaseException) as caught:
        session(type("World", (), {"settings": settings_}), monkeypatch, scenario)
    said = capsys.readouterr()
    assert [leaf.code for leaf in _leaves(caught.value) if isinstance(leaf, SystemExit)] == [1], caught.value
    assert said.err == f"memory-os relay: cannot reach {settings_.url}: {code}\n"
    assert secret not in said.err + said.out and plain.seen == []
    if listening:
        plain.close()


@pytest.mark.parametrize("how", ["absent", "malformed"])
def test_v7_a_token_spoiled_while_nobody_listens_ends_the_session_that_never_had_a_server(environment, monkeypatch, capsys,
                                                                                          quick, how):
    # Windows takes about 2 s to refuse a connection to a closed port: the short bounds of ``quick`` would end first (trial r3).
    for name in ("CONNECT_TIMEOUT_S", "CONTROL_TIMEOUT_S"):
        monkeypatch.setattr(relay, name, started.WAIT_S)
    port = started.ui.free_port()
    settings_ = dataclasses.replace(OpsSettings.from_env(), url=f"http://127.0.0.1:{port}/mcp/")

    async def scenario(client, told, init):
        assert refusal(await client.call_tool("memory_status", {}))["code"] == "upstream_unavailable"
        spoil(settings_.token_file, how)
        await anyio.sleep(started.WAIT_S)
        raise AssertionError("still there")
    with pytest.raises(BaseException) as caught:
        session(type("World", (), {"settings": settings_}), monkeypatch, scenario)
    assert [leaf.code for leaf in _leaves(caught.value) if isinstance(leaf, SystemExit)] == [1], caught.value
    assert ("token_missing" if how == "absent" else "token_invalid") in capsys.readouterr().err


@pytest.mark.parametrize("how", ["absent", "malformed"])
def test_v7_a_token_spoiled_after_a_verified_server_is_a_refusal_until_it_is_back(environment, monkeypatch, quick, how):
    """The session stays, as in 4.4.x: the refusal says the token, not the absence of the server, nothing is sent and
    nothing is tried in the background; the file put back, the next call is served."""
    started.lexical(monkeypatch)
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port)

        async def scenario(client, told, init):
            assert not (await client.call_tool("memory_status", {})).isError
            code, _, restore = spoil(front.world().settings.token_file, how)
            front.cut()
            before = len(front.seen)
            for _ in range(2):
                answer = await client.call_tool("memory_status", {})
                assert answer.isError and code in answer.content[0].text and "nothing was sent" in answer.content[0].text
            await anyio.sleep(0.3)
            assert len(front.seen) == before, front.seen[before:]
            restore()
            assert not (await client.call_tool("memory_status", {})).isError
        try:
            session(front.world(), monkeypatch, scenario)
        finally:
            front.close()


# =========================================== v8: the finding of the third round (P5): the requests waiting for an answer
def events(*messages):
    body = b"".join(b"event: message\ndata: " + json.dumps(message).encode() + b"\n\n" for message in messages)
    return raw(b"200 OK", body, SSE)


def document(message):
    return raw(b"200 OK", json.dumps(message).encode(), JSON)


# What the peer answers instead of ``m``, the real answer (whose id is right): a list of messages.
MISTAKEN = {
    "already-answered": lambda m: [{**m, "id": m["id"] - 1}],           # initialize was 0; before it, never sent
    "never-sent": lambda m: [{**m, "id": m["id"] + 7}],
    "text": lambda m: [{**m, "id": str(m["id"])}], "decimal": lambda m: [{**m, "id": float(m["id"])}],
    "boolean": lambda m: [{**m, "id": bool(m["id"])}], "null": lambda m: [{**m, "id": None}],
    "no-id": lambda m: [{k: v for k, v in m.items() if k != "id"}],
    "batch": lambda m: [[m]], "result-and-error": lambda m: [{**m, "error": {"code": 1, "message": "x"}}],
    "only-a-request-like-ours": lambda m: [{"jsonrpc": "2.0", "id": m["id"], "method": "ping"}],
    "only-a-notification": lambda m: [{"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}],
    "another-then-the-answer": lambda m: [{**m, "id": m["id"] + 7}, m],
    "error-of-another": lambda m: [{"jsonrpc": "2.0", "id": m["id"] + 7, "error": {"code": -32603, "message": "x"}}],
    "nothing": lambda m: [],
}


def mistaken(form, as_events):
    def made(real):
        text = real[2].decode()
        message = json.loads(next((line[5:] for line in text.splitlines() if line.startswith("data:")), text))
        messages = MISTAKEN[form](message)
        return events(*messages) if as_events or len(messages) != 1 else document(messages[0])
    return made


ORDERS = ["sdk-first", "together", "relay-first"]


def bounds(monkeypatch, order, outer=0.4):
    monkeypatch.setattr(relay, "RECONNECT_ATTEMPTS", 1)         # each one waits for its bound
    monkeypatch.setattr(relay, "CONNECT_TIMEOUT_S", outer)
    monkeypatch.setattr(relay, "CONTROL_TIMEOUT_S", outer)
    monkeypatch.setattr(relay, "CALL_TIMEOUT_S", {"sdk-first": outer / 2, "together": outer, "relay-first": 2 * outer}[order])


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("kind", ["initialize", "probe"])
@pytest.mark.parametrize("form", list(MISTAKEN))
def test_v8_an_answer_to_no_request_that_waits_is_closed_before_any_verified_server(environment, monkeypatch, capsys, quick,
                                                                                     form, kind, order):
    """As events and as one document, by turns. v7 kept every id ever sent, as text: the answer 0 to the probe 1 was
    taken for one of ours, and ``"1"`` for 1 (the SDK gives it to the request: verified)."""
    started.lexical(monkeypatch)
    bounds(monkeypatch, order)
    as_events = (list(MISTAKEN).index(form) + ORDERS.index(order) + (kind == "probe")) % 2 == 0
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda seen: mistaken(form, as_events) if seen == kind else None)

        async def scenario(client, told, init):
            await anyio.sleep(started.WAIT_S)
            raise AssertionError(f"still there: {front.seen}")
        try:
            with pytest.raises(BaseException) as caught:
                session(front.world(), monkeypatch, scenario)
        finally:
            front.close()
    assert [leaf.code for leaf in _leaves(caught.value) if isinstance(leaf, SystemExit)] == [1], caught.value
    assert "cannot reach" in capsys.readouterr().err and front.count(kind)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("form", list(MISTAKEN))
def test_v8_after_a_verified_server_such_an_answer_is_never_taken_for_ours(environment, monkeypatch, quick, form, order):
    """The session stays; a read says it was interrupted, an executed mutation that its outcome is uncertain, sent once;
    nothing is tried in the background (a closed failure), and the next call is served.

    The bounds are short while the peer is mistaken: they are what orders the two clocks. A busy machine (trial r1) neither
    connects nor connects again within them, which is not what is tested: the first connection may take several calls, and the
    last one has bounds of its own. Nothing is ever played twice."""
    started.lexical(monkeypatch)
    bounds(monkeypatch, order, 0.8)
    as_events = (list(MISTAKEN).index(form) + ORDERS.index(order)) % 2 == 0
    arguments = {"name": "project_state", "text": "t", "project": "p", "request_id": "m"}
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port)

        async def scenario(client, told, init):
            with anyio.fail_after(started.WAIT_S):
                while (await client.call_tool("memory_status", {})).isError:
                    await anyio.sleep(0.05)
            front.instead = lambda seen: mistaken(form, as_events) if seen in (MUTATION, "memory_status") else None
            made = await client.call_tool(MUTATION, arguments)
            assert made.isError and "outcome uncertain" in made.content[0].text, made
            before = len(front.seen)
            await anyio.sleep(0.2)
            assert len(front.seen) == before, front.seen[before:]                       # no attempt nobody asked for
            read = await client.call_tool("memory_status", {})
            assert read.isError, read
            front.instead = lambda seen: None
            bounds(monkeypatch, order, 10.0)
            with anyio.fail_after(started.WAIT_S):      # J0: a connection begun within the short bounds keeps them, and may
                while (again := await client.call_tool("memory_status", {})).isError:       # still fail on a busy machine:
                    assert "nothing was sent" in again.content[0].text, again               # a refusal, then served
                    await anyio.sleep(0.05)
            assert not (await client.call_tool(MUTATION, arguments)).isError            # its receipt
        try:
            session(front.world(), monkeypatch, scenario)
        finally:
            front.close()
    assert front.count(MUTATION) == 1, front.seen


@pytest.mark.parametrize("answer", ["document", "after-a-ping-like-ours", "after-notifications", "twice"])
def test_v8_what_a_server_may_say_before_the_answer_is_no_fault(environment, monkeypatch, quick, answer):
    """Controls: a request of the server with the very id of ours, notifications, a plain JSON document; and what follows
    the answer, which nobody reads."""
    started.lexical(monkeypatch)

    def made(real):
        text = real[2].decode()
        message = json.loads(next((line[5:] for line in text.splitlines() if line.startswith("data:")), text))
        ping = {"jsonrpc": "2.0", "id": message["id"], "method": "ping"}
        note = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        return {"document": document(message), "after-a-ping-like-ours": events(ping, message),
                "after-notifications": events(note, note, message), "twice": events(message, message)}[answer]
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda seen: made if seen in ("initialize", "probe", "tools/list", "memory_status") else None)

        async def scenario(client, told, init):
            assert init.serverInfo.version == server.__version__
            for _ in range(2):
                assert not (await client.call_tool("memory_status", {})).isError
            local = (await client.call_tool("memory_request_status", {})).structuredContent
            assert local["connection"]["upstream"]["state"] == "ready"
        try:
            session(front.world(), monkeypatch, scenario)
        finally:
            front.close()


@pytest.mark.parametrize("answer", [document({"jsonrpc": "2.0", "id": 0, "result": {}}), raw(b"200 OK"),
                                    events({"jsonrpc": "2.0", "id": 0, "result": {}})], ids=["document", "empty", "events"])
def test_v8_a_notification_that_gets_an_answer_is_not_from_a_memory_server(environment, monkeypatch, capsys, quick, answer):
    started.lexical(monkeypatch)
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda seen: answer if seen == "notifications/initialized" else None)

        async def scenario(client, told, init):
            await anyio.sleep(started.WAIT_S)
        try:
            with pytest.raises(BaseException) as caught:
                session(front.world(), monkeypatch, scenario)
        finally:
            front.close()
    assert [leaf.code for leaf in _leaves(caught.value) if isinstance(leaf, SystemExit)] == [1], caught.value


@pytest.mark.parametrize("answer", [
    b"HTTP/1.1 200 OK\r\n" + SSE + b"\r\nTransfer-Encoding: chunked\r\n\r\n6\r\n: hi\n\n\r\n",
    b"HTTP/1.1 200 OK\r\n" + JSON + b"\r\nContent-Length: 500\r\n\r\n{"], ids=["events", "document"])
@pytest.mark.parametrize("kind", ["initialize", "probe"])
def test_v8_an_answer_cut_by_a_restart_stays_a_cut(environment, monkeypatch, quick, kind, answer):
    """Control: a server stopped in the middle of its answer is an unavailability; the session waits for its return."""
    started.lexical(monkeypatch)
    cut = [True]
    with started.serving() as running:
        running.until("ready", status=200)
        front = Front(running.port, lambda seen: answer if seen == kind and cut[0] else None)

        async def scenario(client, told, init):
            assert (await client.call_tool("memory_status", {})).isError
            with anyio.fail_after(started.WAIT_S):               # asked again; not always before the call above has ended
                while front.count(kind) < 2:
                    await anyio.sleep(0.02)
            cut[0] = False
            for name in ("CONNECT_TIMEOUT_S", "CONTROL_TIMEOUT_S"):      # the return itself: not under the bounds of ``quick``
                monkeypatch.setattr(relay, name, 5.0)
            with anyio.fail_after(started.WAIT_S):
                while (await client.call_tool("memory_status", {})).isError:
                    await anyio.sleep(0.05)
        try:
            session(front.world(), monkeypatch, scenario)
        finally:
            front.close()


def test_v8_a_late_answer_to_a_request_given_up_is_no_fault_and_only_once():
    """Pure: the relay gave up request 3 (its bound, a caller that left): the peer cannot know. Its answer, later, is that
    of a request that was sent: taken out, without a fault. A second one is."""
    from mcp.shared.message import SessionMessage

    def message(**fields):
        return SessionMessage(mcp.types.JSONRPCMessage.model_validate({"jsonrpc": "2.0", **fields}))
    pending = {3, 4}
    answers = relay._Answers(None, pending, strict=True)
    assert answers.note(message(id=3, method="ping")) and pending == {3, 4}                 # a request of the peer
    assert answers.note(message(id=3, result={})) and pending == {4} and not answers.invalid
    assert not answers.note(message(id=3, result={})) and answers.invalid
    loose = relay._Answers(None, {4}, strict=False)                     # memory-os-admin ui, bridge verify: as in 4.4.0
    assert loose.note(message(id="4", result={})) and loose.invalid
