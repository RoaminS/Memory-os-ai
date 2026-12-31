"""4.3.0, W7-FIX4: the fourth Windows defect of the product, e5 (contract 4.3.0 §8): a console Ctrl+Break sent to
``memory-os-admin serve`` sometimes ended it with 0xC000013A (STATUS_CONTROL_C_EXIT) instead of the documented 0 (D11).

Cause. A console Ctrl+Break reaches the server TWICE: the console's own event and the one ``serve`` forwards to the
server's group up to one wait step later. The first stops the server (uvicorn, then ``server._exit_cleanly_on_stop_signals``
turns the re-raised ``SIGBREAK`` into ``SystemExit(0)``). The server's handler is a Python function: CPython's
finalization (``_PySignal_Fini``, in ``Py_FinalizeEx``) puts ``SIG_DFL`` back for every signal whose handler is a
callable, so a second Ctrl+Break arriving from then until the process ends finds the C runtime's console handler
declining it, and Windows' default handler ends the process with 0xC000013A, which ``serve`` returns unchanged
(``exit_code_windows`` never translates it: decision of Romain, 2026-12-04). Before the finalization the same second
event raised ``SystemExit`` again wherever the main thread was, including inside the engine close of ``run``'s
``finally``.

Fix (``server.py``, Windows only): as soon as a clean stop has begun (in the stop handler, and in ``run``'s ``finally``
before the engine is closed) ``SIGBREAK`` and ``SIGINT`` are set to ``SIG_IGN``. ``_PySignal_Fini`` leaves an ignored
signal as it is and the C runtime then answers the console event itself (handled, nothing done) until the process
exits. POSIX: unchanged (the handler still only raises ``SystemExit(0)``; nothing is ignored).

Groups, as in the other 4.3.0 Windows modules:

- ``test_decision_*`` and ``test_guard_*`` (every system): the stop handler and ``run``'s ``finally`` with Windows
  simulated (a fake ``signal.signal``), a stop already pending while the action changes, POSIX untouched; the premise
  (CPython keeps ``SIG_IGN`` through its finalization and restores the default of a Python handler), measured in a
  child process on the system that runs the test; ``exit_code_windows`` unchanged.
- ``test_windows_*`` (Windows only, collected by the P1 gate of ``windows-cell``, no step variable): the REAL server
  (``python -m memory_os_v4.server`` with the environment ``serve`` plans), each in a process group of its own inside
  a console of the test's own (``CREATE_NEW_CONSOLE``: a console event reaches only the processes of the sender's
  console), stopped by ``CTRL_BREAK_EVENT``; a second ``CTRL_BREAK_EVENT`` is sent while a TEST-SIDE wait point holds
  the process (the product carries no instrumentation: the wait points are installed by the test's launcher around
  ``MemoryV4.close``, ``server._serve_http`` (4.5.0) and a module torn down by ``Py_FinalizeEx``) during the engine
  close of the lifespan, during the engine close of ``run``'s ``finally`` (first stop during the warm-up), during
  ``Py_FinalizeEx`` (after ``_PySignal_Fini``), and as a flood until the process has ended (the rest of the
  finalization and the exit of the C runtime). Each prints its measures on a line starting ``W7FIX4-MEASURE``.

The same host runs the measure of the windows-dev step "W7-FIX4" (``python <this file> --measure``, at least 200
iterations per window, plus the uninstrumented chain of e5: the server stopped by an event sent to it and one sent to
``serve``, which forwards it; and two events sent back to back), never a gate. Nothing secret is involved: the token
file of the test installation is read by the host only to put it in an ``Authorization`` header, never printed.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import pytest

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
if __name__ == "__main__":                       # the measure of the windows-dev step: the source tree, not a wheel
    sys.path.insert(0, str(SRC))

from memory_os_v4 import _winfs, server  # noqa: E402
from memory_os_v4.ops import serve  # noqa: E402
import secret_guard_430 as _w7_guard  # noqa: E402  (W7-P1b r6: the report guard's prelude and factory)

WINDOWS = os.name == "nt"
STATUS_CONTROL_C_EXIT = 0xC000013A
SIGBREAK = getattr(signal, "SIGBREAK", 21)
# The windows of the second event (see the module docstring). "relay" (the chain of e5: serve forwards) and
# "back_to_back" (two events sent at once) run the product UNINSTRUMENTED; the others through the test's launcher.
INSTRUMENTED = ("close_lifespan", "close_finally", "finalize", "tail", "finally_entry")
WINDOWS_OF_THE_MEASURE = ("relay", *INSTRUMENTED, "back_to_back")


def measure(name, **values):
    print("W7FIX4-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True, default=str), flush=True)


# --------------------------------------------------------------------------------------------- decisions (pure)
class _Signals:
    """A fake ``signal.signal``: the current action of each signal, the calls in order, and the stops still PENDING
    (CPython's ``signal.signal`` first runs the Python handlers of the signals already received: one of ours raises
    ``SystemExit(0)`` there)."""

    def __init__(self, pending=()):
        self.actions, self.calls, self.pending = {}, [], list(pending)

    def signal(self, signum, handler):
        while self.pending:
            tripped = self.pending.pop(0)
            current = self.actions.get(tripped)
            if callable(current):
                current(tripped, None)
        self.calls.append((signum, handler))
        previous, self.actions[signum] = self.actions.get(signum), handler
        return previous


def _simulate(monkeypatch, *, windows, pending=()):
    fake = _Signals(pending)
    monkeypatch.setattr(_winfs, "WINDOWS", windows)
    monkeypatch.setattr(signal, "SIGBREAK", SIGBREAK, raising=False)
    monkeypatch.setattr(signal, "signal", fake.signal)
    return fake


def test_decision_w7fix4_on_windows_the_stop_handler_ignores_every_further_stop_before_the_clean_exit(monkeypatch):
    """Windows: the stop handler sets ``SIGBREAK`` and ``SIGINT`` to ``SIG_IGN`` BEFORE ``SystemExit(0)``, for each
    of the stops it handles (the Ctrl+Break that uvicorn re-raises, a Ctrl+C, SIGTERM): a second console event can no
    longer interrupt the stop, and ``_PySignal_Fini`` will leave the ignored actions in place until the exit."""
    for first in (SIGBREAK, signal.SIGINT, signal.SIGTERM):
        fake = _simulate(monkeypatch, windows=True)
        server._exit_cleanly_on_stop_signals()
        stop = fake.actions[SIGBREAK]
        assert set(fake.actions) == {signal.SIGTERM, signal.SIGINT, SIGBREAK}
        assert fake.actions[signal.SIGINT] is stop and fake.actions[signal.SIGTERM] is stop
        fake.calls.clear()
        with pytest.raises(SystemExit) as stopped:
            stop(first, None)
        assert stopped.value.code == 0
        assert sorted(fake.calls) == sorted([(SIGBREAK, signal.SIG_IGN), (signal.SIGINT, signal.SIG_IGN)]), fake.calls
        assert fake.actions[SIGBREAK] == fake.actions[signal.SIGINT] == signal.SIG_IGN
        assert fake.actions[signal.SIGTERM] is stop                       # not a console event: never ignored


def test_decision_w7fix4_on_posix_the_stop_handler_still_only_exits_cleanly(monkeypatch):
    """POSIX (unchanged): SIGTERM and SIGINT only, and the handler only raises ``SystemExit(0)``: no action is
    changed by a stop (uvicorn's second SIGINT still forces its exit there, as before)."""
    fake = _simulate(monkeypatch, windows=False)
    server._exit_cleanly_on_stop_signals()
    assert set(fake.actions) == {signal.SIGTERM, signal.SIGINT}
    fake.calls.clear()
    for first in (signal.SIGTERM, signal.SIGINT):
        with pytest.raises(SystemExit) as stopped:
            fake.actions[first](first, None)
        assert stopped.value.code == 0
    assert fake.calls == []


def test_decision_w7fix4_a_stop_already_pending_runs_first_and_every_further_stop_is_still_ignored(monkeypatch):
    """A second Ctrl+Break already received when the stop handler changes the actions: CPython runs its handler first
    (``signal.signal`` checks the pending signals), which raises ``SystemExit(0)`` inside the first one. The stop
    still ends with ``SystemExit(0)`` and both console signals end ignored."""
    fake = _simulate(monkeypatch, windows=True)
    server._exit_cleanly_on_stop_signals()
    stop = fake.actions[SIGBREAK]
    fake.pending.append(SIGBREAK)
    with pytest.raises(SystemExit) as stopped:
        stop(SIGBREAK, None)
    assert stopped.value.code == 0 and fake.pending == []
    assert fake.actions[SIGBREAK] == fake.actions[signal.SIGINT] == signal.SIG_IGN, fake.calls


def _run_server(monkeypatch, fake, outcome, *, arm=None):
    """``server.run()`` over HTTP whose ``_run_http`` ends with ``outcome`` (an exception instance, or None for a
    normal return), ``arm()`` called just before; the order of the action changes and of the engine close."""
    events = []
    monkeypatch.setattr(sys, "argv", ["memory_os_v4.server", "--transport", "http", "--port", "9"])
    monkeypatch.delenv("MEMORY_V4_WRITE_MODE", raising=False)

    def run_http(host, port, *, warm=False):
        if arm is not None:
            arm()
        if outcome is not None:
            raise outcome
    monkeypatch.setattr(server, "_run_http", run_http)
    monkeypatch.setattr(server, "set_engine", lambda engine: events.append(("close", engine)))
    real = fake.signal
    monkeypatch.setattr(signal, "signal", lambda signum, handler: (events.append(("signal", signum, handler)),
                                                                    real(signum, handler))[1])
    if outcome is None:
        server.run()
    else:
        with pytest.raises(type(outcome)):
            server.run()
    return events


@pytest.mark.parametrize("outcome", [SystemExit(0), OSError("bind failed"), None], ids=["stop", "error", "return"])
def test_decision_w7fix4_on_windows_run_ignores_every_further_stop_before_it_closes_the_engine(monkeypatch, outcome):
    """Windows: ``run``'s ``finally`` sets ``SIGBREAK`` and ``SIGINT`` to ``SIG_IGN`` BEFORE closing the engine,
    whatever ended the transport (a stop, an error, a normal return): a stop arriving during the close no longer
    raises inside it; the exception that ended the transport still propagates."""
    fake = _simulate(monkeypatch, windows=True)
    events = _run_server(monkeypatch, fake, outcome)
    assert events == [("signal", SIGBREAK, signal.SIG_IGN), ("signal", signal.SIGINT, signal.SIG_IGN),
                      ("close", None)], events


def test_decision_w7fix4_on_posix_run_closes_the_engine_without_changing_any_action(monkeypatch):
    """POSIX (unchanged): ``run``'s ``finally`` only closes the engine."""
    fake = _simulate(monkeypatch, windows=False)
    assert _run_server(monkeypatch, fake, SystemExit(0)) == [("close", None)]


def test_decision_w7fix4_in_run_a_stop_pending_during_the_change_never_skips_the_engine_close(monkeypatch):
    """Windows: a stop received just before ``run``'s ``finally`` (its handler raises ``SystemExit(0)`` from inside
    ``signal.signal``) never skips the engine close, and both console signals still end ignored."""
    fake = _simulate(monkeypatch, windows=True)
    server._exit_cleanly_on_stop_signals()
    fake.pending.append(SIGBREAK)
    events = _run_server(monkeypatch, fake, SystemExit(0))
    assert events[-1] == ("close", None) and fake.pending == []
    assert fake.actions[SIGBREAK] == fake.actions[signal.SIGINT] == signal.SIG_IGN, events


def _interrupt_the_preparation(monkeypatch, raising):
    """Codex W7-FIX4 r1: an interruption handled BEFORE the first ``signal.signal`` of ``run``'s ``finally``, while it
    prepares (``threading.current_thread``, i.e. any Python bytecode where CPython runs a pending handler). Each item
    of ``raising`` is used once, in order, by the next calls of the preparation: a signal number runs the CURRENT
    action of that signal (our stop handler: it sets SIG_IGN, then raises ``SystemExit(0)``), an exception instance
    is raised as such (``KeyboardInterrupt``: CPython's default handler of SIGINT, before ours exist)."""
    import threading
    real, armed = threading.current_thread, []

    def current_thread():
        if armed and raising:
            item = raising.pop(0)
            if isinstance(item, BaseException):
                raise item
            armed[0].actions[item](item, None)          # the current (fake) action of the signal: our stop handler
        return real()
    monkeypatch.setattr(threading, "current_thread", current_thread)
    return armed


@pytest.mark.parametrize("outcome", [OSError("bind failed"), None], ids=["error", "return"])
def test_decision_w7fix4_a_stop_handled_before_the_first_change_of_the_finally_never_skips_the_engine_close(
        monkeypatch, outcome):
    """Codex W7-FIX4 r1 (blocking): ``run``'s ``finally`` entered after an error or a normal return, and a Ctrl+Break
    handled while it prepares, before its first ``signal.signal``: our stop handler sets SIG_IGN and raises
    ``SystemExit(0)`` there. The engine is still closed, both console signals end ignored, and what ended the
    transport is kept (the error propagates; a normal return stays one: a stop at the exit is a clean stop)."""
    fake = _simulate(monkeypatch, windows=True)
    server._exit_cleanly_on_stop_signals()
    armed = _interrupt_the_preparation(monkeypatch, [SIGBREAK])
    events = _run_server(monkeypatch, fake, outcome, arm=lambda: armed.append(fake))
    assert events.count(("close", None)) >= 1 and events[-1] == ("close", None), events
    assert ("signal", SIGBREAK, signal.SIG_IGN) in events and ("signal", signal.SIGINT, signal.SIG_IGN) in events
    assert fake.actions[SIGBREAK] == fake.actions[signal.SIGINT] == signal.SIG_IGN, events


def test_decision_w7fix4_a_ctrl_c_before_our_handlers_and_another_one_still_close_the_engine(monkeypatch):
    """Windows, before our handlers exist (CPython's default SIGINT handler: ``KeyboardInterrupt``, which ignores
    nothing): one ``KeyboardInterrupt`` while the ``finally`` prepares is absorbed and the actions set; a second one
    during the second preparation still never skips the engine close (it is closed, then the interruption
    propagates)."""
    fake = _simulate(monkeypatch, windows=True)
    armed = _interrupt_the_preparation(monkeypatch, [KeyboardInterrupt(), KeyboardInterrupt()])
    events = []
    monkeypatch.setattr(sys, "argv", ["memory_os_v4.server", "--transport", "http", "--port", "9"])
    monkeypatch.setattr(server, "_run_http", lambda *a, **k: armed.append(fake))
    monkeypatch.setattr(server, "set_engine", lambda engine: events.append(("close", engine)))
    with pytest.raises(KeyboardInterrupt):
        server.run()
    assert events and events[0] == ("close", None), events


PREMISE = r"""
import signal, sys, types
SIG = signal.SIGBREAK if sys.platform == "win32" else signal.SIGINT
if sys.argv[1] == "ignored":
    signal.signal(SIG, signal.SIG_IGN)
else:
    signal.signal(SIG, lambda signum, frame: None)

class Late:
    # Torn down by Py_FinalizeEx (finalize_modules), i.e. after _PySignal_Fini: raise() then reaches the C action
    # that _PySignal_Fini left (SIG_IGN kept, a Python handler put back to SIG_DFL).
    def __init__(self, raise_signal, signum, out):
        self.raise_signal, self.signum, self.out = raise_signal, signum, out
    def __del__(self):
        self.out.write("late\n")
        self.out.flush()
        self.raise_signal(self.signum)
        self.out.write("survived\n")
        self.out.flush()

module = types.ModuleType("w7fix4_premise")
module.late = Late(signal.raise_signal, SIG, sys.stdout)
sys.modules["w7fix4_premise"] = module
"""


def test_decision_w7fix4_premise_cpython_keeps_an_ignored_signal_through_its_finalization_only():
    """The premise of the fix, measured with the interpreter running the tests (``Py_FinalizeEx``, ``_PySignal_Fini``,
    C runtime's ``raise``): a signal raised AFTER ``_PySignal_Fini`` is ignored when its Python action was
    ``SIG_IGN``, and takes the default action (Windows: the C runtime ends the process with code 3; POSIX: the
    process dies of SIGINT) when it was a Python handler (put back to ``SIG_DFL``). The console event of Windows goes
    through the same table of the C runtime (``ctrlevent_capture``), measured by the ``test_windows_*`` tests."""
    codes = {}
    for mode in ("ignored", "handler"):
        done = subprocess.run([sys.executable, "-I", "-B", "-c", PREMISE, mode], capture_output=True, text=True,
                              timeout=60)
        codes[mode] = (done.returncode, done.stdout.split())
    measure("w7fix4_premise", platform=sys.platform, codes=codes)
    assert codes["ignored"] == (0, ["late", "survived"]), codes
    default_code = 3 if WINDOWS else -signal.SIGINT
    assert codes["handler"] == (default_code, ["late"]), codes


def test_guard_w7fix4_exit_code_windows_never_masks_0xc000013a():
    """Decision of Romain (2026-12-04): a brutal exit is never translated into a clean stop. ``exit_code_windows``
    returns 0xC000013A as the same 32 bits, after a forwarded stop or not."""
    assert serve.exit_code_windows(STATUS_CONTROL_C_EXIT, stop_requested=True) == STATUS_CONTROL_C_EXIT - (1 << 32)
    assert serve.exit_code_windows(STATUS_CONTROL_C_EXIT, stop_requested=False) & 0xFFFF_FFFF == STATUS_CONTROL_C_EXIT
    assert serve.exit_code_windows(0, stop_requested=True) == serve.exit_code_windows(3, stop_requested=True) == 0


def test_guard_w7fix4_the_further_stops_are_ignored_on_windows_only_and_by_the_two_console_signals_only():
    """Static: in ``server.py`` every statement that ignores a further stop is inside an ``if _winfs.WINDOWS:``
    branch (the stop handler and ``run``'s ``finally``), and what is ignored is ``SIGBREAK`` and ``SIGINT`` only."""
    tree = ast.parse((SRC / "memory_os_v4/server.py").read_text(encoding="utf-8"))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def under_windows(node):
        while node in parents:
            parent = parents[node]
            if isinstance(parent, ast.If) and node in parent.body and ast.unparse(parent.test) == "_winfs.WINDOWS":
                return True
            node = parent
        return False
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
             and node.func.id == "_ignore_further_stops_windows"]
    owners = sorted({fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
                     for node in calls if node in set(ast.walk(fn)) and fn.name in ("stop", "run")})
    assert owners == ["run", "stop"] and all(under_windows(node) for node in calls), [ast.unparse(c) for c in calls]
    ignoring = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "SIG_IGN"]
    helper = next(fn for fn in tree.body if isinstance(fn, ast.FunctionDef)
                  and fn.name == "_ignore_further_stops_windows")
    assert ignoring and all(node in set(ast.walk(helper)) for node in ignoring)
    assert "(signal.SIGBREAK, signal.SIGINT)" in ast.unparse(helper)


# ------------------------------------------------------------------------------------------- Windows (real runs)
SERVE_LAUNCHER = """
import sys
from memory_os_v4 import readiness
readiness.build_identity = lambda: {"identity_source": "embedded_descriptor", "commit": "a" * 40, "source_dirty": False}
from memory_os_v4.ops import cell, cli
cell.detect = lambda: {"cell_id": None, "retained": False, "label": "windows-test-unretained",
                       "refusal": "a test stub", "sqlite_ok": True, "sqlite_version": "3.53.1",
                       "implementation": "cpython"}
from memory_os_v4.ops import serve
real_plan = serve.plan
def plan(*args, **kwargs):
    # source checkout only: the declarative build identity an installed wheel carries in its descriptor
    result = real_plan(*args, **kwargs)
    result["env"]["MEMORY_V4_BUILD_COMMIT"] = "a" * 40
    if len(sys.argv) > 1:
        import json
        with open(sys.argv[1], "w", encoding="utf-8") as handle:
            json.dump({"argv": result["argv"], "env": result["env"]}, handle)
        sys.exit(0)
    return result
serve.plan = plan
sys.exit(cli.main(["serve", "--profile", "lexical", "--allow-unqualified-platform"]))
"""

# The test's launcher of the server: the wait points of the windows, then the product's own ``server.run()`` with the
# planned arguments. A mark file is written when a wait point is reached; the point waits for the host's release
# file (polled every 5 ms, so a Python handler can run between two polls, as anywhere in the product).
PROBE = r"""
import ctypes, os, sys, time, types
window, marks = sys.argv[1], sys.argv[2]
sys.argv = [sys.argv[0]] + sys.argv[3:]

def put(name, text="", _open=os.open, _write=os.write, _close=os.close, _join=os.path.join, _marks=marks,
        _flags=os.O_CREAT | os.O_WRONLY | os.O_TRUNC | getattr(os, "O_BINARY", 0)):
    fd = _open(_join(_marks, name), _flags)
    try:
        _write(fd, text.encode("ascii"))
    finally:
        _close(fd)

def wait(name, bound, _stat=os.stat, _sleep=time.sleep, _clock=time.monotonic, _join=os.path.join, _marks=marks):
    path, deadline = _join(_marks, name), _clock() + bound
    while _clock() < deadline:
        try:
            _stat(path)
            return True
        except OSError:
            _sleep(0.005)
    return False

try:                                  # the C runtime's own action of a signal (read, then put back at once)
    _crt_signal = ctypes.CDLL("ucrtbase").signal
    _crt_signal.restype, _crt_signal.argtypes = ctypes.c_void_p, [ctypes.c_int, ctypes.c_void_p]
except Exception:
    _crt_signal = None

def actions(_signal=_crt_signal):
    if _signal is None:
        return "unread"
    words = []
    for name, signum in (("SIGINT", 2), ("SIGBREAK", 21)):
        previous = _signal(signum, 1)
        _signal(signum, previous)
        words.append(name + "=" + ("dfl" if not previous else "ign" if previous == 1 else "handler"))
    return " ".join(words)

from memory_os_v4 import memory, server
real_close, seen = memory.MemoryV4.close, []

def close(self):
    first = not seen
    seen.append(1)
    try:
        if first:
            put("close.actions", actions())
            put("close.enter")
            if window in ("close_lifespan", "close_finally"):
                wait("close.release", 30)
        real_close(self)
    except BaseException as exc:
        if first:
            put("close.raised", type(exc).__name__)
        raise
    if first:
        put("close.done")
memory.MemoryV4.close = close

# 4.5.0 (Lot 2): the port is bound before the engine opens, so the lifespan of uvicorn always closes the engine first. The
# two windows of ``run``'s ``finally`` still guard it (the engine left open by whatever ended the transport): the engine
# is opened here in the main thread, in the place of uvicorn, as the start of 4.3.0 did.
def opened_then(action):
    def serve_http(app, host, port, on_bound):
        server._open_engine(lambda: False)
        action()
    server._serve_http = serve_http

if window == "close_finally":
    def warming():
        put("warm.enter")
        wait("warm.release", 30)
    opened_then(warming)

if window == "finally_entry":
    # Codex W7-FIX4 r1: an error after the engine opened (run's finally then closes it), and a wait point at the
    # entry of the call that run's finally makes (before its first signal.signal), where the Ctrl+Break is handled.
    def failing_warm():
        raise RuntimeError("w7fix4 probe: a startup error after the engine opened")
    opened_then(failing_warm)
    real_ignore, seen_from_run = getattr(server, "_ignore_further_stops_windows", None), []
    if real_ignore is not None:
        def ignore_further_stops(_frame=sys._getframe):
            if _frame(1).f_code.co_name == "run" and not seen_from_run:
                seen_from_run.append(1)
                put("prep.enter")
                wait("prep.release", 30)
            return real_ignore()
        server._ignore_further_stops_windows = ignore_further_stops

class Late:
    # Torn down at the start of finalize_modules (its only reference is sys.modules), after _PySignal_Fini.
    def __init__(self, put, wait, actions):
        self.put, self.wait, self.actions = put, wait, actions
    def __del__(self):
        try:
            self.put("final.actions", self.actions())
        except BaseException:
            pass
        self.put("final.enter")
        self.wait("final.release", 30)
        self.put("final.done")

if window in ("finalize", "tail"):
    module = types.ModuleType("w7fix4_late")
    module.late = Late(put, wait, actions)
    sys.modules["w7fix4_late"] = module
server.run()
"""

# W7-P1b r6 (Codex r3 point 1; W7-FIX4 closed, no assertion changed): the host reads the token of the installation
# (``server_pid``): it runs the report guard's prelude first (sentinel and channel of the registry).
HOST = _w7_guard.child_prelude() + r"""
import ctypes, json, os, random, shutil, signal, socket, sqlite3, subprocess, sys, threading, time, traceback
import urllib.request
from concurrent.futures import ThreadPoolExecutor
spec = json.load(open(sys.argv[1], encoding="utf-8"))
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
signal.signal(signal.SIGINT, signal.SIG_IGN)        # the events target the groups of the servers, never this host
signal.signal(signal.SIGBREAK, signal.SIG_IGN)
GROUP = subprocess.CREATE_NEW_PROCESS_GROUP
CTRL_C_EXIT = 0xC000013A
HOLD = 0.2                                          # the second event is in flight while the wait point holds
lock, ports, children = threading.Lock(), set(), set()
stream = open(spec["stream"], "a", encoding="utf-8")
budget_end = time.monotonic() + spec["budget"]

def free_port():
    with lock:
        for _ in range(50):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            if port not in ports:
                ports.add(port)
                return port
    raise RuntimeError("no free port")

def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False

def wait_for(test, seconds, step=0.005):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = test()
        if value:
            return value
        time.sleep(step)
    return test()

def send(pid):
    try:
        os.kill(pid, signal.CTRL_BREAK_EVENT)
        return "ok"
    except OSError as exc:
        return f"{type(exc).__name__}: winerror {getattr(exc, 'winerror', None)}"

def alive(pid):
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = ctypes.c_ulong()
    k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    k32.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259

def server_pid(port):
    token = open(spec["token_file"], encoding="ascii").read().strip()
    request = urllib.request.Request(f"http://127.0.0.1:{port}/health", headers={"Authorization": "Bearer " + token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=1) as response:
            answer = json.load(response)
            # 4.5.0 (Lot 2): the port answers before the engine is open
            return answer.get("pid") if answer.get("engine_state") in (None, "ready") else None
    except Exception:
        return None

def lease_free(store):
    try:
        from pathlib import Path
        from memory_os_v4.writer_lock import WriterLock
        WriterLock(Path(store)).close()
        return True
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"[:300]

def store_check(store, scratch):
    db = os.path.join(store, "store.sqlite3")
    if not os.path.exists(db):
        return "no_sqlite_store"
    os.makedirs(scratch)
    for suffix in ("", "-wal"):
        if os.path.exists(db + suffix):
            shutil.copyfile(db + suffix, os.path.join(scratch, "copy.sqlite3" + suffix))
    connection = sqlite3.connect(os.path.join(scratch, "copy.sqlite3"))
    try:
        return connection.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        connection.close()

def iteration(task):
    try:
        return one_iteration(task)
    except Exception:
        r = {"window": task[0], "index": task[1], "status": "host_error", "error": traceback.format_exc()[-2000:]}
        with lock:
            stream.write(json.dumps(r) + "\n")
            stream.flush()
        return r

def one_iteration(task):
    window, index = task
    r = {"window": window, "index": index}
    if time.monotonic() > budget_end:
        r["status"] = "budget"
        return r
    d = os.path.join(spec["dir"], f"{window}-{index:04d}")
    marks, store = os.path.join(d, "marks"), os.path.join(d, "store")
    os.makedirs(marks)
    port = free_port()
    r["port"] = port
    env = dict(spec["env"])
    env.update(MEMORY_V4_DIR=store, MEMORY_V4_OPS_DIR=os.path.join(d, "ops"),
               MEMORY_V4_URL=f"http://127.0.0.1:{port}/mcp/")
    args = list(spec["server_args"])
    args[args.index("--port") + 1] = str(port)
    if window == "relay":
        argv = [spec["python"], "-B", "-c", spec["serve_launcher"]]
    elif window in spec["instrumented"]:
        argv = [spec["python"], "-B", "-c", spec["probe"], window, marks, *args]
    else:
        argv = [spec["python"], "-B", "-m", "memory_os_v4.server", *args]
    mark = lambda name: os.path.exists(os.path.join(marks, name))
    release = lambda name: open(os.path.join(marks, name), "w").close()
    log = open(os.path.join(d, "process.log"), "wb")
    started = time.monotonic()
    process = subprocess.Popen(argv, env=env, cwd=d, stdout=log, stderr=subprocess.STDOUT, creationflags=GROUP)
    log.close()
    with lock:
        children.add(process)
    r["pid"] = process.pid
    gone = lambda: process.poll() is not None
    try:
        if window == "close_finally":
            r["ready"] = bool(wait_for(lambda: mark("warm.enter") or gone(), 120)) and mark("warm.enter")
        elif window == "finally_entry":
            r["ready"] = bool(wait_for(lambda: mark("prep.enter") or gone(), 120)) and mark("prep.enter")
            r["reached"] = r["ready"]
            r["held_while_sent"] = r["ready"] and not mark("close.enter")
        elif window == "relay":
            pid = wait_for(lambda: server_pid(port) or gone(), 120, 0.05)
            r["ready"] = isinstance(pid, int) and not isinstance(pid, bool)
            r["server_pid"] = pid if r["ready"] else None
        else:
            r["ready"] = bool(wait_for(lambda: server_pid(port) or gone(), 120, 0.02)) and bool(server_pid(port))
        r["ready_seconds"] = round(time.monotonic() - started, 3)
        if not r["ready"]:
            r["status"] = "not_ready"
            return r
        t0 = time.monotonic()
        if window == "relay":
            # The console event of e5, group by group: the server's own delivery, then serve's (which forwards it).
            r["first"] = send(r["server_pid"])
            r["second"] = send(process.pid)
        else:
            r["first"] = send(process.pid)
        if window == "finally_entry":
            # ONE event, handled while run's finally prepares: there is no second one in this window.
            time.sleep(HOLD)
            release("prep.release")
            r["second"] = "none_in_this_window"
        elif window == "back_to_back":
            r["second"] = send(process.pid)
        elif window in ("close_lifespan", "close_finally"):
            reached = wait_for(lambda: mark("close.enter") or gone(), 60)
            r["reached"] = bool(reached) and mark("close.enter")
            r["reached_seconds"] = round(time.monotonic() - t0, 3)
            if r["reached"]:
                r["held_while_sent"] = not mark("close.done") and not mark("close.raised")
                r["second"] = send(process.pid)
                time.sleep(HOLD)
            release("close.release")
            release("warm.release")
        elif window in ("finalize", "tail"):
            reached = wait_for(lambda: mark("final.enter") or gone(), 60)
            r["reached"] = bool(reached) and mark("final.enter")
            r["reached_seconds"] = round(time.monotonic() - t0, 3)
            if r["reached"] and window == "finalize":
                r["held_while_sent"] = not mark("final.done")
                r["second"] = send(process.pid)
                time.sleep(HOLD)
                release("final.release")
            elif r["reached"]:
                # A flood, one event per millisecond or so, from the wait point until the process has ended: the
                # rest of Py_FinalizeEx and the exit of the C runtime.
                sent, after, errors, released = 0, 0, [], False
                r["held_while_sent"] = not mark("final.done")
                while process.poll() is None and time.monotonic() - t0 < 60:
                    outcome = send(process.pid)
                    if outcome == "ok":
                        sent += 1
                        after += released
                    elif len(errors) < 3:
                        errors.append(outcome)
                    if sent == 1 and not released:
                        time.sleep(0.05)
                        release("final.release")
                        released = True
                    time.sleep(0.001)
                if not released:
                    release("final.release")
                r.update(second="ok" if sent else (errors[0] if errors else "none"), flood_sent=sent,
                         flood_after_release=after, flood_errors=errors)
        try:
            r["exit_code"] = process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            r["status"] = "timeout"
            process.kill()
            process.wait(timeout=30)
            r["exit_code"] = process.returncode
        r["stop_seconds"] = round(time.monotonic() - t0, 3)
        if window == "relay" and isinstance(r.get("server_pid"), int):
            r["server_alive_after"] = alive(r["server_pid"])
        r["ctrl_c_exit"] = r["exit_code"] == CTRL_C_EXIT
        for name in ("close.actions", "close.raised", "final.actions"):
            if mark(name):
                r[name.replace(".", "_")] = open(os.path.join(marks, name), encoding="ascii").read()
        for name in ("close.enter", "close.done", "final.enter", "final.done"):
            r[name.replace(".", "_")] = mark(name)
        r["lease_free"] = lease_free(store)
        r["store_check"] = store_check(store, os.path.join(d, "check"))
        r["wal_left"] = os.path.exists(os.path.join(store, "store.sqlite3-wal"))
        r.setdefault("status", "done")
        return r
    except Exception:
        r["status"] = "host_error"
        r["error"] = traceback.format_exc()[-2000:]
        return r
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
        with lock:
            children.discard(process)
            ports.discard(port)
        bad = r.get("status") != "done" or r.get("exit_code") != 0
        if bad:
            try:
                r["log"] = open(os.path.join(d, "process.log"), encoding="utf-8", errors="replace").read()[-1500:]
            except OSError:
                pass
        if not bad or not spec.get("keep_failures"):
            shutil.rmtree(d, ignore_errors=True)
        with lock:
            stream.write(json.dumps(r) + "\n")
            stream.flush()

out = {"console_window": bool(k32.GetConsoleWindow()), "results": []}
try:
    tasks = [(window, index) for index in range(max(spec["windows"].values()))
             for window, count in spec["windows"].items() if index < count]
    with ThreadPoolExecutor(max_workers=spec["workers"]) as pool:
        out["results"] = list(pool.map(iteration, tasks))
except Exception:
    out["host_error"] = traceback.format_exc()[-3000:]
finally:
    for child in list(children):
        if child.poll() is None:
            child.kill()
    with open(spec["result"], "w", encoding="utf-8") as handle:
        json.dump(out, handle)
"""


def _installation(root: Path, port: int):
    """A fresh installation of the lexical profile (token created by the product), and the environment of its
    processes: inherited variables minus MEMORY_V4_*, the installation's, the source tree on PYTHONPATH."""
    from memory_os_v4.ops.auth import create_token
    home = root / "home"
    home.mkdir(parents=True)
    _w7_guard.made(create_token, home / "token")      # W7-P1b r6: declared and registered as soon as it exists
    env = {key: value for key, value in os.environ.items() if not key.startswith("MEMORY_V4_")}
    rest = os.environ.get("PYTHONPATH")
    env.update(PYTHONPATH=os.pathsep.join([str(SRC)] + ([rest] if rest else [])), HOME=str(home),
               USERPROFILE=str(home), MEMORY_V4_URL=f"http://127.0.0.1:{port}/mcp/",
               MEMORY_V4_TOKEN_FILE=str(home / "token"), MEMORY_V4_DIR=str(home / "store"),
               MEMORY_V4_OPS_DIR=str(home / "ops"), MEMORY_V4_SERVICE_LABEL="local.memory-os-w7fix4-test",
               PYTHONUNBUFFERED="1")
    return home, env


def run_host(root: Path, windows: dict, *, workers: int, budget: float, keep_failures=False, timeout=None):
    """Plan the server once as ``serve`` does (argv and environment), then run ``windows`` ({window: iterations})
    in a host process with a console of its own; its results."""
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    home, env = _installation(root, port)
    work = root / "work"
    work.mkdir()
    plan_file = work / "plan.json"
    done = subprocess.run([sys.executable, "-B", "-c", SERVE_LAUNCHER, str(plan_file)], env=env, cwd=work,
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0 and plan_file.exists(), (done.returncode, done.stderr[-3000:])
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    argv = plan["argv"]
    assert argv[1:3] == ["-m", "memory_os_v4.server"] and "--port" in argv and "--warm" in argv, argv
    spec = {"dir": str(work), "python": argv[0], "server_args": argv[3:], "env": plan["env"],
            "serve_launcher": SERVE_LAUNCHER, "probe": PROBE, "instrumented": list(INSTRUMENTED),
            "token_file": str(home / "token"), "windows": windows, "workers": workers, "budget": budget,
            "keep_failures": keep_failures, "stream": str(root / "results.jsonl"), "result": str(work / "host.json")}
    # The serve of "relay" plans for itself, with the per-iteration store and port: it needs the launcher's env.
    spec["env"] = {**plan["env"], **{k: v for k, v in env.items() if k in ("HOME", "USERPROFILE")}}
    (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    host = subprocess.Popen([sys.executable, "-B", "-c", HOST, str(work / "spec.json")], cwd=work, env=env,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        host.wait(timeout=timeout or budget + 600)
    finally:
        if host.poll() is None:
            host.kill()
            host.wait(timeout=30)
    result = json.loads((work / "host.json").read_text(encoding="utf-8"))
    assert "host_error" not in result, result["host_error"]
    assert result["console_window"] is True, "the host has no console: no console event can be sent"
    return result["results"]


def judge(r: dict) -> dict:
    """One iteration: ``valid`` (the server was ready, both events were sent, and for an instrumented window the
    second one while the wait point held the process) and the defects seen (empty for a clean stop)."""
    window = r["window"]
    valid = (r.get("status") in ("done", "timeout") and r.get("ready") is True and r.get("first") == "ok"
             and r.get("second") == ("none_in_this_window" if window == "finally_entry" else "ok"))
    if window in INSTRUMENTED:
        valid = valid and r.get("reached") is True and r.get("held_while_sent") is True
    defects = []
    if valid:
        if r.get("status") == "timeout":
            defects.append("timeout")
        expected = 1 if window == "finally_entry" else 0    # the startup error of the probe (traceback, code 1)
        if r.get("ctrl_c_exit"):
            defects.append("0xC000013A")
        elif r.get("exit_code") != expected:
            defects.append(f"exit_{r.get('exit_code')}")
        if window in INSTRUMENTED and not (r.get("close_done") is True and "close_raised" not in r):
            defects.append("close_interrupted")
        if r.get("lease_free") is not True:
            defects.append("lease_held")
        if r.get("store_check") != "ok":
            defects.append("store_" + str(r.get("store_check")))
        if window == "relay" and r.get("server_alive_after") is not False:
            defects.append("server_alive")
    return {"valid": valid, "defects": defects}


def summarize(results: list) -> dict:
    summary = {}
    for r in results:
        verdict = judge(r)
        s = summary.setdefault(r["window"], {"iterations": 0, "valid": 0, "clean": 0, "defects": {}, "invalid": {},
                                             "exit_codes": {}, "actions_at_final": {}, "actions_at_close": {}})
        s["iterations"] += 1
        if not verdict["valid"]:
            reason = r.get("status") if r.get("status") != "done" else (
                "not_reached" if r.get("reached") is False else "not_held" if r.get("held_while_sent") is False
                else "send_failed")
            s["invalid"][reason] = s["invalid"].get(reason, 0) + 1
            continue
        s["valid"] += 1
        s["clean"] += not verdict["defects"]
        for defect in verdict["defects"]:
            s["defects"][defect] = s["defects"].get(defect, 0) + 1
        code = str(r.get("exit_code"))
        s["exit_codes"][code] = s["exit_codes"].get(code, 0) + 1
        for key, field in (("actions_at_final", "final_actions"), ("actions_at_close", "close_actions")):
            if field in r:
                s[key][r[field]] = s[key].get(r[field], 0) + 1
        if "flood_sent" in r:
            s.setdefault("flood_after_release", []).append(r["flood_after_release"])
        if r.get("stop_seconds") is not None:
            s.setdefault("stop_seconds", []).append(r["stop_seconds"])
    for s in summary.values():
        for key in ("flood_after_release", "stop_seconds"):
            values = sorted(s.pop(key, []))
            if values:
                s[key] = {"min": values[0], "median": values[len(values) // 2], "max": values[-1],
                          **({"zero": values.count(0)} if key == "flood_after_release" else {})}
    return summary


def _native(tmp_path, window, count):
    results = run_host(tmp_path, {window: count}, workers=2, budget=480)
    summary = summarize(results)[window]
    measure(f"w7fix4_{window}", summary=summary,
            iterations=[{k: v for k, v in r.items() if k != "log"} for r in results])
    failing = [r for r in results if not judge(r)["valid"] or judge(r)["defects"]]
    assert summary["valid"] == count and summary["clean"] == count, (summary, failing[:2])
    return results


def test_windows_w7fix4_a_second_ctrl_break_during_the_finalization_never_ends_the_server_with_0xc000013a(tmp_path):
    """The window of e5: the second Ctrl+Break arrives during ``Py_FinalizeEx``, after ``_PySignal_Fini`` (a wait
    point in the destructor of a module torn down there). Base: the action of SIGBREAK is back to ``SIG_DFL`` and
    Windows ends the server with 0xC000013A. Fixed: ``SIG_IGN`` kept by the C runtime, the event is ignored, the
    process exits with 0, the engine closed (close completed, writer lease released, store intact)."""
    _native(tmp_path, "finalize", 4)


def test_windows_w7fix4_a_flood_of_ctrl_break_until_the_end_of_the_process_never_ends_it_with_0xc000013a(tmp_path):
    """From the same wait point of ``Py_FinalizeEx`` until the process has ended, a ``CTRL_BREAK_EVENT`` about every
    millisecond: the rest of the finalization and the exit of the C runtime ignore them all: code 0."""
    _native(tmp_path, "tail", 3)


def test_windows_w7fix4_a_second_ctrl_break_during_the_engine_close_of_the_finally_never_interrupts_it(tmp_path):
    """The first Ctrl+Break during the warm-up (before uvicorn: ``SystemExit(0)`` from the stop handler), the second
    while ``run``'s ``finally`` closes the engine. Base: the stop handler raises ``SystemExit`` inside the close, which
    is interrupted. Fixed: ignored; the close completes, code 0, lease released, store intact."""
    _native(tmp_path, "close_finally", 4)


def test_windows_w7fix4_a_ctrl_break_handled_while_the_finally_begins_never_skips_the_engine_close(tmp_path):
    """Codex W7-FIX4 r1 (blocking): a startup error after the engine opened, and a Ctrl+Break handled while ``run``'s
    ``finally`` begins (a wait point at the entry of its call, before the first ``signal.signal``). On ``3cac725`` the
    stop's ``SystemExit(0)`` left the ``finally``: the engine close was skipped and the error's code 1 became 0.
    Fixed: the close completes (lease released, store intact) and the code stays the error's, 1."""
    _native(tmp_path, "finally_entry", 4)


def test_windows_w7fix4_a_second_ctrl_break_during_the_engine_close_of_the_lifespan_is_harmless(tmp_path):
    """Guard (green on the base too): during the close of the lifespan uvicorn's own handlers are installed; the
    second Ctrl+Break is captured by uvicorn and re-raised after its shutdown, into the stop handler: code 0, the close
    completes, lease released, store intact."""
    _native(tmp_path, "close_lifespan", 3)


# ---------------------------------------------------------------------------------------- measure (windows-dev)
def _runtime_modules() -> list:
    """The C runtime (and Python) DLLs loaded by this interpreter: the table of signal actions read by the wait points
    (``ucrtbase.signal``) is the one of the process only if CPython uses the shared UCRT."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.K32EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    modules, needed = (wintypes.HMODULE * 1024)(), wintypes.DWORD()
    if not kernel32.K32EnumProcessModules(kernel32.GetCurrentProcess(), modules, ctypes.sizeof(modules),
                                          ctypes.byref(needed)):
        return [f"EnumProcessModules failed: {ctypes.get_last_error()}"]
    names, buffer = [], ctypes.create_unicode_buffer(1024)
    for index in range(min(needed.value // ctypes.sizeof(wintypes.HMODULE), 1024)):
        if kernel32.GetModuleFileNameW(modules[index], buffer, 1024):
            names.append(buffer.value)
    return sorted(n for n in names if any(t in n.lower() for t in ("crt", "vcruntime", "python3", "ucrt")))


def main(argv=None) -> int:
    """The measure of the windows-dev step "W7-FIX4": every window at least ``--iterations`` VALID times (topped up
    while the budget allows), on the product of the checked-out commit; one JSON summary and the iterations."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--measure", action="store_true", required=True)
    parser.add_argument("--iterations", type=int, default=200)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--budget", type=float, default=2400.0)
    parser.add_argument("--output", required=True)
    parser.add_argument("--windows", nargs="*", default=list(WINDOWS_OF_THE_MEASURE))
    args = parser.parse_args(argv)
    if not WINDOWS:
        print("the measure runs on Windows only", file=sys.stderr)
        return 2
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    started, results, rounds = time.monotonic(), [], 0
    wanted = {window: args.iterations for window in args.windows}
    while wanted and rounds < 3:
        left = args.budget - (time.monotonic() - started)
        if left < 120:
            break
        root = Path(tempfile.mkdtemp(prefix=f"w7fix4-{rounds}-"))
        try:
            results += run_host(root, wanted, workers=args.workers, budget=left - 60, keep_failures=False,
                                timeout=left)
        finally:
            for name in ("results.jsonl",):
                if (root / name).exists():
                    (output / f"round{rounds}-{name}").write_bytes((root / name).read_bytes())
        rounds += 1
        summary = summarize(results)
        wanted = {w: args.iterations - summary.get(w, {}).get("valid", 0) for w in args.windows
                  if summary.get(w, {}).get("valid", 0) < args.iterations}
    summary = summarize(results)
    final = {"commit_tree": str(SRC), "python": sys.version, "runtime_modules": _runtime_modules(),
             "iterations_wanted": args.iterations, "rounds": rounds,
             "seconds": round(time.monotonic() - started, 1), "windows": summary,
             "every_window_reached": all(summary.get(w, {}).get("valid", 0) >= args.iterations for w in args.windows)}
    (output / "w7fix4-summary.json").write_text(json.dumps(final, indent=1, sort_keys=True), encoding="utf-8")
    with open(output / "w7fix4-iterations.jsonl", "w", encoding="utf-8") as handle:
        for r in results:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    for window, s in summary.items():
        measure("w7fix4_window", window=window, **s)
    measure("w7fix4_summary", **{k: v for k, v in final.items() if k != "windows"})
    return 0


# The tests of the other system are not collected at all (as in the other 4.3.0 Windows modules): no skip.
if not WINDOWS:
    for _name in [name for name in globals() if name.startswith("test_windows_")]:
        globals().pop(_name)
    globals().pop("_name", None)

if __name__ == "__main__":
    sys.exit(main())
