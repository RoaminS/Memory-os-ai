"""4.5.0, Lot 0: the VALUE of the bounds of the product, each read without a wall clock.

The tests of a real process or socket only tell "ended" from "never ends": their limit is wide, so that the pace of the machine
never decides. What a bound is worth is checked here (and in ``test_relay_hardening_440``), on a virtual clock
(``virtual_clock_450``), an injected one, or from the very argument the code passes: a bound too long or too short fails.
"""
import ast
import contextlib
import errno
import functools
import inspect
import select
import threading
import time
from types import SimpleNamespace

import anyio
import httpx
import pytest

from memory_os_v4 import _winfs, readiness
from memory_os_v4.ops import admin_ui, relay, service, ssh_bridge, winproc
from virtual_clock_450 import VirtualClock

CLOCK = VirtualClock()


def exactly(seconds):
    return pytest.approx(seconds, abs=1e-3)


# ---------------------------------------------------------------- the clock itself
def test_the_virtual_clock_measures_exactly_and_refuses_an_endless_wait():
    async def bounded(limit, wait):
        with anyio.move_on_after(limit):
            await anyio.sleep(wait)
    CLOCK.run(bounded, 3600, 7200)
    assert CLOCK.elapsed == exactly(3600)
    CLOCK.run(bounded, 3600, 1.25)
    assert CLOCK.elapsed == exactly(1.25)
    with pytest.raises(RuntimeError, match="waits for ever"):
        CLOCK.run(anyio.sleep_forever)


def test_a_call_that_blocks_the_loop_is_refused_even_when_it_is_swallowed():
    real = time.sleep

    async def blocking(swallow):
        try:
            time.sleep(2.5)
        except AssertionError:
            if not swallow:
                raise
    for swallow in (False, True):
        with pytest.raises(AssertionError, match="blocks the event loop"):
            CLOCK.run(blocking, swallow)
        assert time.sleep is real                      # given back, whatever happened


@pytest.mark.parametrize("how", ["one turn", "in all", "raising"])
def test_any_other_call_that_blocks_the_loop_is_caught_by_the_real_clock(how, monkeypatch):
    """The review of v3 (Codex): ``threading.Event().wait(5)`` took 5 real seconds and no virtual one. The limits are
    lowered here (0.2 s a turn, 0.5 s in all) so that the test itself stays short; a run within them passes. The refusal
    replaces what the run raised (``serve`` exits with ``SystemExit``)."""
    clock = VirtualClock(stall_s=0.2, real_s=0.5)

    async def blocking(turns, seconds):
        for _ in range(turns):
            await anyio.sleep(1)                       # a turn ends at each wait
            threading.Event().wait(seconds)
        if how == "raising" and seconds > 0.1:
            raise SystemExit(1)
        return "done"
    assert clock.run(blocking, 3, 0.05) == "done" and clock.elapsed == exactly(3) and clock.real < 0.5
    monkeypatch.setattr(time, "perf_counter", lambda: 0.0)          # the guard reads its own clock
    with pytest.raises(AssertionError, match="blocked the event loop"):
        clock.run(blocking, *({"one turn": (1, 0.3), "in all": (4, 0.15), "raising": (1, 0.3)}[how]))
    assert clock.elapsed == exactly(4 if how == "in all" else 1)
    assert (VirtualClock().stall_s, VirtualClock().real_s, CLOCK.stall_s, CLOCK.real_s) == (2.0, 5.0, 2.0, 5.0)


def test_a_block_split_into_turns_is_caught_at_the_default_limits():
    """Internal review of v4: ``move_on_after(0.3)``, then waits of 1.5 s between checkpoints: 4.5 real seconds for 0.3
    virtual ones, green under ``REAL_S`` = 20 s. Each turn here stays under ``STALL_S`` (1.8 s), their sum passes ``REAL_S``."""
    async def split():
        with anyio.move_on_after(0.3):
            for _ in range(3):
                threading.Event().wait(1.8)
                await anyio.sleep(0)                   # a checkpoint: the turn ends
    with pytest.raises(AssertionError, match=r"in one turn \(limit 2.0 s\), 5\.[0-9]+ in all \(limit 5.0 s\)"):
        CLOCK.run(split)


# ---------------------------------------------------------------- the relay
OTHER = {"MEMORY_V4_RELAY_CONNECT_TIMEOUT_S": "7", "MEMORY_V4_RELAY_CONTROL_TIMEOUT_S": "11",
         "MEMORY_V4_RELAY_CALL_TIMEOUT_S": "23", "MEMORY_V4_RELAY_RECONNECT_ATTEMPTS": "3",
         "MEMORY_V4_RELAY_BACKOFF_BASE_S": "0.5", "MEMORY_V4_RELAY_BACKOFF_MAX_S": "0.75"}
FIXED = {"CATALOG_PREFETCH_TIMEOUT_S": 6.5, "PORT_PROBE_TIMEOUT_S": 3.5, "LIVENESS_INTERVAL_S": 1.5, "LIVENESS_REFUSALS": 3,
         "STARTUP_MARGIN_S": 2.5}


@pytest.fixture(params=["default", "other"])
def sources(request, monkeypatch):
    """Every bound below is read twice: with the defaults, then with ANOTHER value at its source (the six variables of the relay,
    through the product's own reader, and its constants). A value written in place of its source fails the second time."""
    for name in (*(constant for constant in ("CONNECT_TIMEOUT_S", "CONTROL_TIMEOUT_S", "CALL_TIMEOUT_S", "RECONNECT_ATTEMPTS",
                                              "BACKOFF_BASE_S", "BACKOFF_MAX_S")), *FIXED):
        monkeypatch.setattr(relay, name, getattr(relay, name))                 # given back after the test
    for module in (relay, ssh_bridge, admin_ui):
        monkeypatch.setattr(module, "OWNER_CLOSE_S", 5.0 if request.param == "default" else 8.5)
    if request.param == "other":
        relay.configure_from_env(OTHER)
        for name, value in FIXED.items():
            monkeypatch.setattr(relay, name, value)
        assert (relay.CONNECT_TIMEOUT_S, relay.CONTROL_TIMEOUT_S, relay.CALL_TIMEOUT_S) == (7.0, 11.0, 23.0)
    return request.param


def test_the_documented_values():
    """The constants the bounds below are made of (``OPERATIONS.md``, ``SSH_BRIDGE_v1.md``)."""
    assert (relay.CATALOG_PREFETCH_TIMEOUT_S, relay.PORT_PROBE_TIMEOUT_S, relay.LIVENESS_INTERVAL_S,
            relay.LIVENESS_REFUSALS, relay.STARTUP_MARGIN_S, relay.OWNER_CLOSE_S) == (5.0, 2, 1.0, 2, 5.0, 5.0)
    assert (relay.CONNECT_TIMEOUT_S, relay.CONTROL_TIMEOUT_S, relay.CALL_TIMEOUT_S, relay.RECONNECT_ATTEMPTS,
            relay.BACKOFF_BASE_S, relay.BACKOFF_MAX_S) == (3.0, 4.0, 300.0, 4, 0.25, 2.0)
    assert ssh_bridge.PROBE_TOTAL_BOUNDS == 3
    assert (_winfs.REPLACE_ATTEMPTS, _winfs.REPLACE_DELAY) == (10, 0.05)
    assert (winproc.WAIT_STEP, winproc.TASKLIST_TIMEOUT, winproc.CLI_TIMEOUT) == (0.5, 10.0, 30.0)


def test_the_catalog_prefetch_and_the_pause_take_their_bound(sources):
    class Silent:
        async def submit(self, *args, **kwargs):
            await anyio.sleep_forever()
    CLOCK.run(relay.SessionToolCatalog().prefetch, Silent())
    assert CLOCK.elapsed == exactly(relay.CATALOG_PREFETCH_TIMEOUT_S)
    CLOCK.run(relay._backoff_wait, 1.75, None)
    assert CLOCK.elapsed == exactly(1.75)


def test_a_server_that_is_gone_is_noticed_after_two_refusals(sources, monkeypatch):
    """``_guarded``, then ``_port_alive`` on a listener that never completes the handshake."""
    async def dead(settings):
        return False
    with monkeypatch.context() as patch:
        patch.setattr(relay, "_port_alive", dead)
        with pytest.raises(ExceptionGroup) as caught:
            CLOCK.run(relay._guarded, lambda session: anyio.sleep_forever(), None, None)
    assert caught.group_contains(ConnectionError, match="stopped accepting connections")
    assert CLOCK.elapsed == exactly(relay.LIVENESS_INTERVAL_S * relay.LIVENESS_REFUSALS)

    async def never(host, port):
        await anyio.sleep_forever()
    monkeypatch.setattr(anyio, "connect_tcp", never)
    assert CLOCK.run(relay._port_alive, SimpleNamespace(url="http://127.0.0.1:9/mcp/", port=9)) is False
    assert CLOCK.elapsed == exactly(relay.PORT_PROBE_TIMEOUT_S)


@contextlib.asynccontextmanager
async def nothing_answers(url, http_client=None):
    """A transport that takes every message and never answers."""
    to_server, server_read = anyio.create_memory_object_stream(16)
    server_write, from_server = anyio.create_memory_object_stream(16)
    async with server_read, server_write:
        yield from_server, to_server, None


def test_an_unanswered_initialize_and_each_store_probe_take_their_own_bound(sources, monkeypatch):
    """``_open`` (``CONNECT_TIMEOUT_S``), then the store probe of a connection and the one before a request: the bound of a
    control read (``CONTROL_TIMEOUT_S``), that of any other request (``CALL_TIMEOUT_S``)."""
    settings = SimpleNamespace(token_file=None, url="http://127.0.0.1:9/mcp/")

    @contextlib.asynccontextmanager
    async def no_client(*args, **kwargs):
        yield None

    async def alive(settings):
        return True
    monkeypatch.setattr(relay, "read_token", lambda path: "token")
    monkeypatch.setattr(relay, "http_client", no_client)
    monkeypatch.setattr(relay, "streamable_http_client", nothing_answers)
    monkeypatch.setattr(relay, "_port_alive", alive)

    async def opened():
        async with relay._Connection() as stack:
            with pytest.raises(relay.RelayConnectError, match="connect_timeout"):
                await relay._open(stack, settings)
    CLOCK.run(opened)
    assert CLOCK.elapsed == exactly(relay.CONNECT_TIMEOUT_S) and relay.CONNECT_TIMEOUT_S < relay.CONTROL_TIMEOUT_S

    class Mute:
        async def call_tool(self, name, arguments):
            await anyio.sleep_forever()
    init = SimpleNamespace(serverInfo=SimpleNamespace(name="memory-os-v4", version="0"))

    async def verified(control):
        request = None if control is None else relay._Request(None, None, control=control)
        await relay._verify_connection(Mute(), init, relay.UpstreamState(), settings=settings, request=request)

    async def asked(control):
        return await relay._verify_request(Mute(), settings, relay.UpstreamState(), relay._Request(None, None, control=control))
    for control, bound in ((None, relay.CONTROL_TIMEOUT_S), (True, relay.CONTROL_TIMEOUT_S), (False, relay.CALL_TIMEOUT_S)):
        with pytest.raises(relay.RelayConnectError, match="identity_unverified"):
            CLOCK.run(verified, control)
        assert CLOCK.elapsed == exactly(bound), control
        if control is not None:
            failed = CLOCK.run(asked, control)
            assert failed.sent is False and failed.stage == "probe" and CLOCK.elapsed == exactly(bound), control


async def silent_owner(settings, requests, ready, **_):
    """An owner that never reports, and leaves only when it is cancelled."""
    await anyio.sleep_forever()


def test_a_start_that_never_reports_ends_at_the_bound_of_the_sequence_then_the_owner_is_given_its_own(sources, monkeypatch, tmp_path):
    """``start_upstream``, as ``bridge verify`` and ``memory-os-admin ui`` close it (``serve``: ``test_relay_hardening_440``)."""
    bound = relay.current_timing().startup_bound_s() + relay.STARTUP_MARGIN_S
    assert bound == (4 * (3.0 + 4.0) + 1.75 + 5.0 if sources == "default" else 3 * (7.0 + 11.0) + 0.5 + 0.75 + 2.5)
    start = functools.partial(relay.start_upstream, owner_task=silent_owner)
    result = CLOCK.run(functools.partial(ssh_bridge.read_identity, SimpleNamespace(), token="pinned", start=start))
    assert result == ("failed", "connect_timeout") and CLOCK.elapsed == exactly(bound + relay.OWNER_CLOSE_S)

    monkeypatch.setattr(admin_ui, "owner", silent_owner)
    settings = SimpleNamespace(url="http://127.0.0.1:9/mcp/", ops_dir=tmp_path)
    with pytest.raises(admin_ui.UiRefused) as refused:
        CLOCK.run(functools.partial(admin_ui.run, SimpleNamespace(no_open=True, project=None), settings, environ={},
                                    platform="linux"))
    assert refused.value.code == "connect_timeout" and CLOCK.elapsed == exactly(bound + relay.OWNER_CLOSE_S)


def test_a_health_probe_ends_at_three_bounds_and_gives_each_operation_one(monkeypatch):
    """``ssh_bridge._get_within``: the whole GET, then the bound httpx applies to each operation."""
    given = []

    class Held:
        def __init__(self, **options):
            given.append(options["timeout"])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return None

        def stream(self, *args, **kwargs):
            return self.Never()

        class Never:
            async def __aenter__(self):
                await anyio.sleep_forever()

            async def __aexit__(self, *exc_info):
                return None
    monkeypatch.setattr(httpx, "AsyncClient", Held)
    for bound in (0.5, 4.0):
        assert CLOCK.run(ssh_bridge._get_within, 9, bound, None, True) == ("timeout", None, (), None)
        assert CLOCK.elapsed == exactly(3 * bound) and given.pop() == httpx.Timeout(bound)


# ---------------------------------------------------------------- readiness, processes
def test_ready_never_waits_for_a_busy_engine():
    """``engine_readiness``: the lock is ASKED for, never waited for (the argument, not the duration)."""
    asked = []

    class Busy:
        def acquire(self, *args, **kwargs):
            asked.append((args, kwargs))
            return False
    assert readiness.engine_readiness(SimpleNamespace(_lock=Busy())) == (False, "engine_busy")
    [(args, kwargs)] = asked
    blocking = kwargs.get("blocking", args[0] if args else True)
    assert blocking is False or kwargs.get("timeout") == 0, asked


class Waited:
    """A child that never ends: each wait takes exactly the time it is given, on an injected clock."""

    def __init__(self, monkeypatch):
        self.now, self.waits, self.ended = 100.0, [], []
        monkeypatch.setattr(winproc, "time", SimpleNamespace(monotonic=lambda: self.now))

    def wait(self, timeout=None):
        if self.ended:
            return b"", b""
        self.waits.append(timeout)
        self.now += timeout
        raise winproc.subprocess.TimeoutExpired("child", timeout)

    def communicate(self, timeout=None):
        return self.wait(timeout)

    def poll(self):
        return -9 if self.ended else None

    def kill(self):
        self.ended.append("kill")

    def terminate_job(self, code=1):
        self.ended.append("job")

    def close(self):
        self.ended.append("close")


@pytest.mark.parametrize("timeout", [0.3, 1.25, 10.0])
def test_a_child_is_cut_at_its_deadline_waited_by_steps(monkeypatch, timeout):
    """``winproc.run_stepped`` (``tasklist``) and ``run_cli`` (``claude``): the deadline, then nothing more."""
    steps = [0.5] * int(timeout // 0.5) + ([exactly(timeout % 0.5)] if timeout % 0.5 else [])
    child = Waited(monkeypatch)
    assert winproc.run_stepped(["x"], timeout=timeout, popen=lambda *a, **k: child) is None
    assert child.now - 100.0 == exactly(timeout) and child.waits == steps and child.ended == ["kill"]

    child = Waited(monkeypatch)
    monkeypatch.setattr(winproc, "cli_refusal", lambda *a, **k: None)
    monkeypatch.setattr(winproc, "system_directory", lambda: "C:\\Windows\\System32")
    monkeypatch.setattr(winproc, "command_line", lambda *a, **k: "x")
    monkeypatch.setattr(_winfs, "JobChild", lambda *a, **k: child, raising=False)
    assert winproc.run_cli({}, [], env={}, timeout=timeout) is None
    assert child.now - 100.0 == exactly(timeout) and child.waits == steps and child.ended == ["job", "close"]


def test_the_port_probe_of_windows_spends_its_budget_by_steps_and_no_more(monkeypatch):
    """``service.port_state_stepped`` on an injected clock (a connection that never completes), then the budget
    ``port_state`` gives it on Windows whatever its caller asks."""
    now, waits = [100.0], []

    class Pending:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return None

        def setblocking(self, value):
            assert value is False

        def connect_ex(self, address):
            return errno.EINPROGRESS

    def wait(readers, writers, failed, timeout):
        waits.append(timeout)
        now[0] += timeout
        return [], [], []
    with monkeypatch.context() as patch:
        patch.setattr(service, "socket", SimpleNamespace(socket=Pending, AF_INET=0, SOCK_STREAM=0))
        patch.setattr(select, "select", wait)
        assert service.port_state_stepped(9, timeout=4.0, clock=lambda: now[0]) == "unknown"
    assert now[0] - 100.0 == exactly(4.0) and waits == [0.5] * 8
    assert (service.WINDOWS_PORT_PROBE_SECONDS, service.PORT_PROBE_STEP) == (4.0, 0.5)

    given = []
    monkeypatch.setattr(service, "_winfs", SimpleNamespace(WINDOWS=True))
    monkeypatch.setattr(service, "port_state_stepped", lambda port, *, timeout: given.append(timeout) or "unknown")
    assert [service.port_state(9), service.port_state(9, timeout=30.0)] == ["unknown"] * 2 and given == [4.0, 30.0]


def test_the_wait_of_tasklist_and_of_the_claude_command_follows_its_source(monkeypatch, tmp_path):
    """The limit each caller is given reaches the wait; without one, it is the named constant (the default says its NAME)."""
    given = []
    (tmp_path / "tasklist.exe").write_bytes(b"")
    monkeypatch.setattr(winproc, "run_stepped", lambda argv, *, timeout: given.append(timeout))
    for read in (winproc.tasklist, winproc.writer_processes):
        assert read(system_dir=str(tmp_path)) is None and read(system_dir=str(tmp_path), timeout=3.5) is None
    assert given == [winproc.TASKLIST_TIMEOUT, 3.5] * 2
    for function, constant in ((winproc.tasklist, "TASKLIST_TIMEOUT"), (winproc.writer_processes, "TASKLIST_TIMEOUT"),
                               (winproc.run_cli, "CLI_TIMEOUT")):
        [node] = ast.parse(inspect.getsource(function)).body
        defaults = {arg.arg: ast.unparse(value) for arg, value in zip(node.args.kwonlyargs, node.args.kw_defaults) if value}
        assert defaults["timeout"] == constant, function

    child = Waited(monkeypatch)
    for name, value in (("cli_refusal", None), ("system_directory", "C:\\Windows\\System32"), ("command_line", "x")):
        monkeypatch.setattr(winproc, name, lambda *a, value=value, **k: value)
    monkeypatch.setattr(_winfs, "JobChild", lambda *a, **k: child, raising=False)
    assert winproc.run_cli({}, [], env={}) is None and child.now - 100.0 == exactly(winproc.CLI_TIMEOUT)
