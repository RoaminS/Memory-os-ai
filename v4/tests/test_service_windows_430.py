"""4.3.0, W4: service and stop on Windows (contract 4.3.0 §3 W4; E5, E6, E7, D11, D12; open question Q3).

Three groups, as in ``test_store_windows_430.py``:

- ``test_windows_*``: measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml`` (step "W4 service"):
  ``memory-os-admin serve`` in the foreground runs the server as one child of a new process group; a Ctrl+Break sent
  to ``serve`` alone, a console Ctrl+C and a console Ctrl+Break all stop the server through the forwarded
  ``CTRL_BREAK_EVENT``, with the documented exit code (D11), alone and with a reader holding the WAL pair (E5);
  the code of the server itself on Ctrl+C and Ctrl+Break (Q3); uvicorn's code 3 read as a stop on a signal (E5);
  the forwarding handler runs within one wait step, and a blocking wait would not (E6 witness, discriminant);
  pywin32 under ``-I -S`` with the injected paths, refused when one is missing (E7); ``doctor`` and ``health``
  against the foreground server. Every console event is sent inside a console of its own (``CREATE_NEW_CONSOLE``: a
  control event reaches only the processes of the sender's console). Every measure is printed on a line starting
  ``W4-MEASURE``. None may be skipped; ``tools/w1/winfs_report.py --tests v4/tests/test_service_windows_430.py``
  checks the exact inventory.
- ``test_posix_*``: ``serve`` still replaces the process (``os.execve``); the server handles SIGINT and SIGTERM only.
- ``test_decision_*`` and ``test_guard_*``: the pure parts and the static guards, on every system.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from types import SimpleNamespace

import pytest

from memory_os_v4 import _winfs
from memory_os_v4.ops import isolated, serve

WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
ROOT = HERE.parents[1]


def measure(name, **values):
    print("W4-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True), flush=True)


# --------------------------------------------------------------------------------------------- decisions (pure)
def test_decision_d11_documented_codes_and_bounds():
    """D11/E5/E6: the documented product code of a stop on a signal (0, as SIGINT/SIGTERM on POSIX), uvicorn's 3, the
    wait step (at most 0.5 s), and the WAL wait bound equal to the busy timeout of the store connection."""
    assert serve.SIGNAL_STOP_EXIT == 0 and serve.UVICORN_SIGNAL_EXIT == 3
    assert 0 < serve.WAIT_STEP <= 0.5
    assert serve.CREATE_NEW_PROCESS_GROUP == 0x200
    if WINDOWS:
        assert serve.CREATE_NEW_PROCESS_GROUP == subprocess.CREATE_NEW_PROCESS_GROUP
    tree = ast.parse((SRC / "memory_os_v4/sqlite_store.py").read_text(encoding="utf-8"))
    pragmas = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
               and isinstance(node.value, str) and node.value.startswith("PRAGMA busy_timeout=")}
    assert pragmas == {"PRAGMA busy_timeout=5000"}
    assert serve.WAL_WAIT_SECONDS == 5000 / 1000 and serve.STOP_MARGIN_SECONDS == 3.0


def test_decision_d11_exit_code_of_the_foreground_child():
    """After a forwarded stop, 0 and uvicorn's 3 are the documented 0; any other code is the child's, signed 32-bit."""
    assert serve.exit_code_windows(3, stop_requested=True) == 0
    assert serve.exit_code_windows(0, stop_requested=True) == 0
    assert serve.exit_code_windows(3, stop_requested=False) == 3
    assert serve.exit_code_windows(1, stop_requested=True) == 1
    assert serve.exit_code_windows(0xC000013A, stop_requested=True) == 0xC000013A - (1 << 32)
    assert serve.exit_code_windows(0xC000013A, stop_requested=False) & 0xFFFF_FFFF == 0xC000013A


class _Signals:
    """A fake ``signal`` module: the handlers ``run_foreground_windows`` installs, and what it restores."""
    SIGINT, SIGBREAK, CTRL_BREAK_EVENT = 2, 21, 1

    def __init__(self):
        self.handlers = {self.SIGINT: "default-int", self.SIGBREAK: "default-break"}
        self.calls = []

    def signal(self, signum, handler):
        self.calls.append((signum, handler))
        previous, self.handlers[signum] = self.handlers[signum], handler
        return previous


class _Child:
    def __init__(self, script, signals):
        self.pid, self.script, self.signals, self.waits, self.returncode = 4242, list(script), signals, [], None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waits.append(timeout)
        action = self.script.pop(0)
        if callable(action):
            action()
            action = "timeout"
        if action == "timeout":
            raise subprocess.TimeoutExpired("server", timeout)
        self.returncode = action
        return action


def _foreground(script, *, during_popen=None, kill=None):
    signals = _Signals()
    sent, created = [], []

    def popen(argv, **kwargs):
        if during_popen is not None:
            during_popen(signals)
        created.append((argv, kwargs))
        return child

    child = _Child(script, signals)
    code = serve.run_foreground_windows(["python", "-m", "memory_os_v4.server"], {"A": "1"}, popen=popen,
                                        signals=signals, kill=kill or (lambda pid, event: sent.append((pid, event))))
    return code, signals, child, sent, created


def test_decision_e6_foreground_forwards_each_stop_as_ctrl_break_and_waits_in_short_steps():
    """Ctrl+C and Ctrl+Break both reach the child as CTRL_BREAK_EVENT, sent to its group (its pid); the child is
    created in a new process group with the plan's argv and environment; every wait is ``timeout=WAIT_STEP``; the
    handlers are restored; uvicorn's 3 after the stop is the documented 0."""
    holder = {}

    def press(signum):
        return lambda: holder["signals"].handlers[signum](signum, None)

    signals_seen = []

    def popen_hook(signals):
        holder["signals"] = signals
        signals_seen.append(dict(signals.handlers))

    code, signals, child, sent, created = _foreground(
        ["timeout", lambda: press(_Signals.SIGINT)(), "timeout", lambda: press(_Signals.SIGBREAK)(), 3],
        during_popen=popen_hook)
    assert code == serve.SIGNAL_STOP_EXIT == 0
    assert created == [(["python", "-m", "memory_os_v4.server"], {"env": {"A": "1"}, "creationflags": 0x200})]
    assert sent == [(4242, _Signals.CTRL_BREAK_EVENT), (4242, _Signals.CTRL_BREAK_EVENT)]
    assert child.waits and set(child.waits) == {serve.WAIT_STEP}
    assert signals_seen and all(callable(h) for h in signals_seen[0].values())    # installed BEFORE the child
    # Kept after the child's exit (run 46610754512): a late console delivery is a no-op, never the default action.
    assert all(callable(h) for h in signals.handlers.values())
    sent.clear()
    signals.handlers[_Signals.SIGBREAK](_Signals.SIGBREAK, None)
    assert sent == []                                                  # the child has exited: nothing forwarded


def test_decision_e6_the_handlers_are_restored_when_the_child_cannot_start():
    signals = _Signals()

    def popen(argv, **kwargs):
        raise OSError(2, "not found")
    with pytest.raises(OSError):
        serve.run_foreground_windows(["missing"], {}, popen=popen, signals=signals, kill=lambda *a: None)
    assert signals.handlers == {_Signals.SIGINT: "default-int", _Signals.SIGBREAK: "default-break"}


def test_decision_e6_a_stop_requested_while_the_child_starts_is_forwarded_once_it_exists():
    def during_popen(signals):
        signals.handlers[_Signals.SIGINT](_Signals.SIGINT, None)      # before the child exists: recorded only
    code, _, _, sent, _ = _foreground([0], during_popen=during_popen)
    assert sent == [(4242, _Signals.CTRL_BREAK_EVENT)] and code == 0


def test_decision_d11_without_a_stop_the_child_code_is_returned_unchanged():
    assert _foreground(["timeout", 3])[0] == 3
    assert _foreground([7])[0] == 7
    assert _foreground([0xC000013A])[0] & 0xFFFF_FFFF == 0xC000013A


def test_decision_e5_a_forwarding_that_fails_is_reported_and_the_child_is_never_killed(capsys):
    holder = {}

    def kill(pid, event):
        raise OSError(6, "The handle is invalid")

    def popen_hook(signals):
        holder["signals"] = signals
    code, _, child, _, _ = _foreground(
        ["timeout", lambda: holder["signals"].handlers[_Signals.SIGBREAK](_Signals.SIGBREAK, None), 0],
        during_popen=popen_hook, kill=kill)
    assert code == 0 and child.waits == [serve.WAIT_STEP] * 3
    assert json.loads(capsys.readouterr().err)["code"] == "serve_stop_not_forwarded"


def test_decision_e6_the_wait_step_cannot_exceed_half_a_second():
    with pytest.raises(ValueError):
        serve.run_foreground_windows([], {}, step=0.6, popen=lambda *a, **k: None, signals=_Signals())


def test_decision_e5_the_server_turns_ctrl_break_into_a_clean_exit_on_windows_only(monkeypatch):
    """``server._exit_cleanly_on_stop_signals``: SIGTERM and SIGINT everywhere, plus SIGBREAK on Windows only (the stop
    ``serve`` forwards there; uvicorn re-raises it after its graceful shutdown)."""
    from memory_os_v4 import server
    installed = {}
    monkeypatch.setattr(signal, "signal", lambda signum, handler: installed.setdefault(signum, handler))
    server._exit_cleanly_on_stop_signals()
    expected = {signal.SIGTERM, signal.SIGINT} | ({signal.SIGBREAK} if WINDOWS else set())
    assert set(installed) == expected
    with pytest.raises(SystemExit) as stopped:
        installed[signal.SIGINT](signal.SIGINT, None)
    assert stopped.value.code == 0
    monkeypatch.setattr(_winfs, "WINDOWS", True)
    monkeypatch.setattr(signal, "SIGBREAK", 21, raising=False)
    installed.clear()
    server._exit_cleanly_on_stop_signals()
    assert 21 in installed


def test_decision_serve_on_windows_runs_the_foreground_child_and_never_execve(monkeypatch, capsys):
    """``serve.main`` on Windows: the plan's argv and environment go to ``run_foreground_windows``, whose code is the
    command's; ``os.execve`` is never called there."""
    calls = []
    monkeypatch.setattr(serve, "plan", lambda *a, **k: {"ok": True, "argv": ["py", "-m", "memory_os_v4.server"],
                                                          "env": {"E": "1"}, "notices": []})
    monkeypatch.setattr(serve, "run_foreground_windows", lambda argv, env: calls.append((argv, env)) or 0)
    monkeypatch.setattr(serve.os, "execve", lambda *a: calls.append(("execve", a)))
    monkeypatch.setattr(serve._winfs, "WINDOWS", True)
    args = SimpleNamespace(profile="lexical", allow_unqualified_platform=True, container_listen_all=False,
                           dry_run=False)
    assert serve.main(args, None) == 0
    assert calls == [(["py", "-m", "memory_os_v4.server"], {"E": "1"})]


def test_decision_doctor_service_check_on_windows_is_the_foreground_server(monkeypatch, tmp_path):
    """``doctor`` on Windows (W4, D11): without a service manager (``host_manager()`` None, as on Windows) nothing is
    asked of launchd; PASS while /ready answers ready, WARN otherwise (nothing to repair); the hint of an unreachable
    server names ``serve``."""
    from memory_os_v4.ops import doctor, service as managers
    from memory_os_v4.ops.settings import OpsSettings
    monkeypatch.setattr(doctor._winfs, "WINDOWS", True)
    monkeypatch.setattr(managers, "host_manager", lambda: None)            # what cell.detect gives on Windows
    monkeypatch.setattr(managers.Launchd, "status_detail", lambda *a, **k: pytest.fail("no launchd on Windows"))
    settings = OpsSettings.from_env()
    up, down = doctor._service(settings, True), doctor._service(settings, False)
    assert (up.status, down.status) == ("PASS", "WARN") and "foreground" in up.detail
    assert "memory-os-admin serve" in down.hint
    monkeypatch.setattr(doctor, "http_get", lambda url, settings: (-1, b""))
    monkeypatch.setattr(doctor, "_get_without_token", lambda url: -1)
    assert doctor._server(settings)[0].hint == "start it in the foreground (memory-os-admin serve)"


def test_decision_cli_output_never_fails_on_a_windows_code_page(monkeypatch, capsys):
    """Run 46602778941: ``uninstall`` printed its plan (holding "\u2192") to a cp1252 pipe and failed. On Windows the
    JSON is ASCII-escaped (the same data once parsed); elsewhere unchanged."""
    from memory_os_v4.ops import cli
    data = {"hint": "Settings \u2192 Extensions", "path": "C:\\x"}
    monkeypatch.setattr(cli, "_winfs", _WindowsView())
    cli._print_json(data)
    out = capsys.readouterr().out
    assert out.isascii() and "\\u2192" in out and json.loads(out) == data
    monkeypatch.setattr(cli, "_winfs", _PosixView())
    cli._print_json(data)
    out = capsys.readouterr().out
    assert "\u2192" in out and json.loads(out) == data


def test_guard_e6_every_wait_of_serve_is_short_and_never_blocking():
    """E6, static: in ``serve.py`` no ``time.sleep``, no ``signal.pause``, no ``communicate``/``join``/``input``, and
    every ``wait`` call has exactly one argument, ``timeout=step``, where ``step`` defaults to ``WAIT_STEP``."""
    tree = ast.parse((SRC / "memory_os_v4/ops/serve.py").read_text(encoding="utf-8"))
    waits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Constant):
                continue                                             # str.join and the like
            assert name not in {"sleep", "pause", "communicate", "join", "input", "select"}, ast.unparse(node)
            if name == "wait":
                waits.append(ast.unparse(node))
                assert not node.args and [(k.arg, ast.unparse(k.value)) for k in node.keywords] == [
                    ("timeout", "step")], ast.unparse(node)
    assert waits == ["child.wait(timeout=step)"]
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == "run_foreground_windows")
    defaults = dict(zip([a.arg for a in function.args.kwonlyargs], function.args.kw_defaults))
    assert ast.unparse(defaults["step"]) == "WAIT_STEP"


# ------------------------------------------------------------------------------------------------- E7 (portable)
def _venv_tree(root: Path, *, missing=None) -> Path:
    paths = isolated.windows_paths(root)
    for path in (*paths["sys_path"], paths["dll_directory"]):
        if missing is None or (Path(path) != Path(missing) and Path(missing) not in Path(path).parents):
            Path(path).mkdir(parents=True, exist_ok=True)
    return root


def test_decision_e7_the_paths_are_computed_from_the_venv(tmp_path):
    venv = tmp_path / "venv"
    paths = isolated.windows_paths(venv)
    site = venv.absolute() / "Lib" / "site-packages"
    assert paths == {"python": str(venv.absolute() / "Scripts" / "python.exe"),
                     "sys_path": [str(site), str(site / "win32"), str(site / "win32" / "lib"),
                                  str(site / "Pythonwin")],
                     "dll_directory": str(site / "pywin32_system32")}
    _venv_tree(venv)
    argv = isolated.windows_argv(venv, module="memory_os_v4.ops.relay", args=["--x", 1])
    assert argv[:5] == [paths["python"], "-I", "-S", "-B", "-c"] and argv[5] == isolated.BOOT
    assert json.loads(argv[6]) == {"sys_path": paths["sys_path"], "dll_directory": paths["dll_directory"]}
    assert argv[7:] == ["-m", "memory_os_v4.ops.relay", "--x", "1"]
    assert isolated.windows_argv(venv, code="print(1)")[7:] == ["-c", "print(1)"]
    with pytest.raises(ValueError):
        isolated.windows_argv(venv)


def test_decision_e7_each_missing_path_is_refused_by_the_launcher_and_by_the_isolated_child(tmp_path):
    """D12: refusal when one of site-packages, win32, win32\\lib, Pythonwin, pywin32_system32 is missing: in the
    parent (``IsolatedLaunchRefused``, the path named) and again in the isolated child (BOOT, standard library only:
    exit code 2, one JSON line, before anything of the product or of pywin32 is imported)."""
    names = isolated.windows_paths(tmp_path / "v")
    required = [*names["sys_path"][1:], names["dll_directory"]]
    for index, missing_name in enumerate(required):
        venv = tmp_path / f"v{index}"
        missing = isolated.windows_paths(venv)["sys_path"][1:] + [isolated.windows_paths(venv)["dll_directory"]]
        _venv_tree(venv, missing=missing[index])
        with pytest.raises(isolated.IsolatedLaunchRefused) as refused:
            isolated.windows_argv(venv, code="print(1)")
        assert refused.value.code == "pywin32_path_missing" and refused.value.path == missing[index]
        paths = isolated.windows_paths(venv)
        payload = json.dumps({"sys_path": paths["sys_path"], "dll_directory": paths["dll_directory"]})
        done = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", isolated.BOOT, payload, "-c",
                               "raise SystemExit(9)"], capture_output=True, text=True, timeout=60)
        assert done.returncode == isolated.REFUSAL_EXIT == 2, done.stderr
        assert json.loads(done.stderr.strip()) == {"ok": False, "code": "pywin32_path_missing",
                                                   "path": missing[index]}
        assert missing_name.endswith(os.path.basename(missing[index]))
    with pytest.raises(isolated.IsolatedLaunchRefused):          # no venv at all: site-packages itself is missing
        isolated.windows_argv(tmp_path / "none", code="print(1)")


def test_guard_e7_every_isolated_launcher_of_the_product_is_declared():
    """E7 (scope): every command of the product holding both ``-I`` and ``-S`` is one of the two SQLite probes
    (standard library only: they import no pywin32 module) or ``isolated.windows_argv``."""
    stdlib = set(sys.stdlib_module_names)
    sites = []
    files = sorted(p for p in (SRC / "memory_os_v4").rglob("*.py")) + [ROOT / "scripts/memory_os_bootstrap.py"]
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.List, ast.Tuple)):
                words = {e.value for e in node.elts if isinstance(e, ast.Constant)}
                if {"-I", "-S"} <= words:
                    sites.append((path.relative_to(ROOT).as_posix(), ast.unparse(node)[:60]))
        for assign in tree.body:
            if isinstance(assign, ast.Assign) and getattr(assign.targets[0], "id", None) == "PROBE_SCRIPT":
                probe = ast.parse(assign.value.value)
                imported = {alias.name.split(".")[0] for n in ast.walk(probe) if isinstance(n, ast.Import)
                            for alias in n.names}
                imported |= {n.module.split(".")[0] for n in ast.walk(probe) if isinstance(n, ast.ImportFrom)}
                assert imported and imported <= stdlib, (path, imported - stdlib)
    assert sorted(sites) == sorted([
        ("scripts/memory_os_bootstrap.py", "[python, '-I', '-S', '-B', '-c', PROBE_SCRIPT]"),
        ("v4/src/memory_os_v4/ops/isolated.py", "('-I', '-S', '-B')"),
        ("v4/src/memory_os_v4/ops/sqlite_runtime.py", "[str(python), '-I', '-S', '-B', '-c', PROBE_SCRIPT]"),
    ]), sites
    boot = ast.parse(isolated.BOOT)
    imported = {alias.name for n in ast.walk(boot) if isinstance(n, ast.Import) for alias in n.names}
    assert imported == {"json", "os", "stat", "sys", "runpy"}


# ------------------------------------- requirement 5 (decision, contract §8): quickstart and uninstall (portable)
class _WindowsView:
    """``_winfs`` as a module sees it on Windows (``WINDOWS`` true), every function the real one of this system: given
    to ONE module under test, the others (journals, locks) keep the real layer."""
    WINDOWS = True

    def __getattr__(self, name):
        return getattr(_winfs, name)


class _PosixView(_WindowsView):
    WINDOWS = False


class _FakeChild:
    """A temporary foreground child: ``exit_after`` waits before it ends with ``code`` (None: never by itself)."""

    def __init__(self, pid=4242, code=0, exit_after=0, alive=True):
        self.pid, self.code, self.exit_after, self.returncode = pid, code, exit_after, None if alive else code
        self.waits, self.killed = [], False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.returncode is not None:
            return self.returncode
        if self.killed or (self.code is not None and len(self.waits) > self.exit_after):
            self.returncode = 1 if self.killed else self.code
            return self.returncode
        raise subprocess.TimeoutExpired("server", timeout)

    def kill(self):
        self.killed = True


def test_decision_req5_the_windows_plan_without_a_manager_is_foreground_and_in_the_digest(monkeypatch, tmp_path):
    """Without a service manager the plan is ``state: foreground``, ``manager: None`` on Windows (``unsupported``
    elsewhere, unchanged); the digest covers it through ``PLAN_DIGEST_SERVICE_KEYS`` (state, manager, loaded_state)."""
    from memory_os_v4.ops import quickstart
    from memory_os_v4.ops.settings import OpsSettings
    monkeypatch.setenv("MEMORY_V4_URL", "http://127.0.0.1:41999/mcp/")
    settings = OpsSettings.from_env()
    monkeypatch.setattr(quickstart, "_selected_backend", lambda *a, **k: "sqlite")
    monkeypatch.setattr(quickstart, "_winfs", _PosixView())
    posix_plan = quickstart._service_plan(settings, tmp_path, "py", {}, profile="lexical", manager=None)
    monkeypatch.setattr(quickstart, "_winfs", _WindowsView())
    plan = quickstart._service_plan(settings, tmp_path, "py", {}, profile="lexical", manager=None)
    assert (posix_plan["state"], plan["state"]) == ("unsupported", "foreground")
    assert plan["manager"] is None and plan["path"] is None and plan["sha256"] is None
    assert plan["argv"][1:4] == ["-m", "memory_os_v4.server", "--transport"]
    assert {"state", "manager", "loaded_state", "argv", "env"} <= set(quickstart.PLAN_DIGEST_SERVICE_KEYS)
    base = {"service": {**plan, "loaded_state": "foreground"}}
    assert quickstart.plan_digest(base) != quickstart.plan_digest({"service": {**posix_plan, "loaded_state": "unsupported"}})
    assert quickstart.plan_digest(base) == quickstart.plan_digest({"service": dict(base["service"])})


def test_decision_req5_the_foreground_preflight_needs_a_free_port_and_an_empty_store(tmp_path):
    from memory_os_v4.ops import quickstart
    blocked = []
    settings = SimpleNamespace(port=41999, store_dir=tmp_path / "store")
    quickstart._foreground_preflight(lambda code, message: blocked.append(code), settings, {"port_state": "free"})
    assert blocked == []
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "x").write_text("x")
    for state in ("listening", "unknown"):
        blocked.clear()
        quickstart._foreground_preflight(lambda code, message: blocked.append(code), settings, {"port_state": state})
        assert blocked == ["port_or_label_occupied", "store_not_empty"]


def test_decision_req5_ready_is_attested_only_from_the_child_or_the_interpreter_its_launcher_started():
    from memory_os_v4.ops import quickstart
    child = _FakeChild(pid=100)
    facts = {100: (1, 5000), 101: (100, 5001), 102: (100, 4999), 103: (101, 6000), 104: (7, 6000)}.get
    assert quickstart._foreground_attested(child, 100, facts=facts)                 # the child itself
    assert quickstart._foreground_attested(child, 101, facts=facts)                 # its launcher's interpreter
    assert not quickstart._foreground_attested(child, 102, facts=facts)             # stale parent PID (older)
    assert not quickstart._foreground_attested(child, 103, facts=facts)             # a deeper descendant
    assert not quickstart._foreground_attested(child, 104, facts=facts)             # another process
    assert not quickstart._foreground_attested(child, 105, facts=facts)             # unknown
    assert not quickstart._foreground_attested(child, None, facts=facts)
    assert not quickstart._foreground_attested(child, True, facts=facts)
    assert not quickstart._foreground_attested(_FakeChild(pid=100, alive=False), 100, facts=facts)


def test_decision_req5_the_temporary_child_stops_on_ctrl_break_with_the_documented_code(monkeypatch):
    """CTRL_BREAK_EVENT to the child's group, waits of WAIT_STEP within the bound; 0 and uvicorn's 3 are code 0; never
    stopped in time, or the event not sent: terminated (never left serving), outcome ``terminated``."""
    from memory_os_v4.ops import quickstart
    sent = []
    for code, expected in ((0, 0), (3, 0), (1, 1)):
        child = _FakeChild(code=code, exit_after=2)
        out = quickstart._foreground_stop({"child": child}, kill=lambda pid, event: sent.append((pid, event)))
        assert (out["outcome"], out["exit_code"], out["child_code"]) == ("stopped", expected, code)
        assert set(child.waits) == {serve.WAIT_STEP} and out["bound_seconds"] == 8.0
    assert sent and all(pid == 4242 for pid, _ in sent)
    terminated = []
    monkeypatch.setattr(quickstart, "_foreground_terminate", lambda child: terminated.append(child.pid) or [child.pid])
    ticks = iter(range(0, 1000, 3))
    out = quickstart._foreground_stop({"child": _FakeChild(code=None)}, kill=lambda pid, event: None,
                                      clock=lambda: next(ticks))
    assert out["outcome"] == "terminated" and out["exit_code"] is None and terminated == [4242]

    def refused(pid, event):
        raise OSError(6, "The handle is invalid")
    out = quickstart._foreground_stop({"child": _FakeChild(code=0)}, kill=refused)
    assert out["outcome"] == "terminated" and "event_error" in out and terminated == [4242, 4242]
    out = quickstart._foreground_stop({"child": _FakeChild(code=7, alive=False)}, kill=refused)
    assert out["outcome"] == "exited-before-stop" and out["exit_code"] == 7


def _apply_foreground(monkeypatch, tmp_path, *, responder, child=None, ready_after=0):
    """``_apply_foreground`` with a fake child and a fake /ready, from a worker thread (no handler installed)."""
    import threading
    from memory_os_v4.ops import auth, provision, quickstart
    child = child or _FakeChild(pid=100)
    calls = {"ready": 0}

    def ready(*a, **k):
        calls["ready"] += 1
        if calls["ready"] <= ready_after:
            return None
        return {"ok": True, "server": auth.SERVER_NAME, "pid": responder, "capabilities": {}}
    monkeypatch.setattr(quickstart, "_port_state", lambda port: "free")
    monkeypatch.setattr(quickstart, "_foreground_popen", lambda argv, env, stderr: child)
    monkeypatch.setattr(quickstart, "_ready", ready)
    monkeypatch.setattr(provision, "guard", lambda home: None)
    monkeypatch.setattr(quickstart._winfs, "process_facts", {100: (1, 5000), 101: (100, 5001), 300: (2, 9000)}.get)
    settings = SimpleNamespace(port=41999, store_dir=tmp_path / "store", ops_dir=tmp_path / "ops")
    progress = {"service": {}, "steps": {}}
    stages = []
    foreground = {}
    box = {}

    def run():
        try:
            box["ready"] = quickstart._apply_foreground(
                foreground, {"identity": {}, "backend": "jsonl", "profile": "lexical"}, settings,
                {"argv": ["py"], "env": {"MEMORY_V4_DIR": "x"}}, home=tmp_path, timeout=5, clock=time_clock(),
                progress=progress, record=lambda: stages.append("record"),
                leave=lambda step, started: stages.append("leave " + step),
                enter=lambda step: stages.append("enter " + step) or 0, started=0, sleep=lambda s: None)
        except Exception as exc:      # noqa: BLE001 - the refusal is examined by the test
            box["error"] = exc
    worker = threading.Thread(target=run)
    worker.start()
    worker.join(30)
    return box, progress, foreground, stages


def time_clock():
    ticks = iter(range(0, 10_000))
    return lambda: next(ticks) * 0.01


def test_decision_req5_apply_foreground_starts_one_child_and_requires_its_own_ready(monkeypatch, tmp_path):
    box, progress, foreground, stages = _apply_foreground(monkeypatch, tmp_path, responder=101, ready_after=2)
    assert "error" not in box and box["ready"]["pid"] == 101
    assert progress["steps"]["service"] == {"created": False, "mode": "foreground", "pid": 100}
    assert progress["responder"]["same_process"] is True and progress["service"]["mode"] == "foreground"
    assert foreground["child"].pid == 100 and "leave service_ready" in stages
    assert (tmp_path / "ops" / "logs" / "server.err").is_file()


def test_decision_req5_apply_foreground_refuses_ready_from_another_process(monkeypatch, tmp_path):
    from memory_os_v4.ops import quickstart
    box, progress, foreground, _ = _apply_foreground(monkeypatch, tmp_path, responder=300)
    assert isinstance(box["error"], quickstart.QuickstartError) and box["error"].code == "service_startup_failed"
    assert progress["responder"] == {"identified": True, "same_process": False, "foreground_child": 100,
                                     "responder": 300}
    assert foreground["child"].pid == 100            # still running: apply_install's finally stops it


def test_decision_req5_apply_foreground_refuses_a_child_that_exits_before_ready(monkeypatch, tmp_path):
    box, progress, _, _ = _apply_foreground(monkeypatch, tmp_path, responder=101, ready_after=10,
                                            child=_FakeChild(pid=100, code=2, alive=False))
    assert box["error"].code == "service_startup_failed" and progress["startup_failure"]["foreground_exit_code"] == 2


def test_decision_req5_stop_stage_requires_code_0_in_the_bound_and_tells_the_user_to_serve(monkeypatch, tmp_path):
    from memory_os_v4.ops import quickstart
    monkeypatch.setattr(quickstart, "_port_state", lambda port: "free")
    settings = SimpleNamespace(port=41999, store_dir=tmp_path / "store")
    noop = {"enter": lambda step: 0, "leave": lambda step, started: None}
    for stopped, ok in (({"outcome": "stopped", "exit_code": 0, "seconds": 0.4, "bound_seconds": 8.0}, True),
                        ({"outcome": "stopped", "exit_code": 1, "seconds": 0.4, "bound_seconds": 8.0}, False),
                        ({"outcome": "stopped", "exit_code": 0, "seconds": 8.5, "bound_seconds": 8.0}, False),
                        ({"outcome": "terminated", "exit_code": None, "seconds": 8.5, "bound_seconds": 8.0}, False)):
        monkeypatch.setattr(quickstart, "_foreground_stop", lambda foreground, s=stopped: dict(s))
        progress = {"profile": "lexical"}
        if ok:
            quickstart._stop_foreground({}, settings, progress=progress, **noop)
            assert progress["next_step"]["command"] == "memory-os-admin serve --profile lexical"
            assert progress["foreground_stop"]["writer_lease"] == "absent"
        else:
            with pytest.raises(quickstart.QuickstartError) as refused:
                quickstart._stop_foreground({}, settings, progress=progress, **noop)
            assert refused.value.code == "foreground_stop_failed" and "next_step" not in progress


def test_decision_req5_the_provision_guard_reads_the_windows_cell_disk_and_page_files(monkeypatch, tmp_path):
    """``provision.guard`` on Windows (run 46596178206: it refused every Windows apply): the retained cell with its
    lock, the disk, and the swap in use read from the page files (W2); unread or above 8.5 GB: refused."""
    from memory_os_v4.ops import provision, storage
    gates = []
    monkeypatch.setattr(provision, "_winfs", _WindowsView())
    monkeypatch.setattr(provision, "sys_platform", lambda: "win32")
    monkeypatch.setattr(provision, "resource_gate", lambda resources: gates.append(resources))
    monkeypatch.setattr(provision, "min_free_bytes", lambda: 1)
    monkeypatch.setattr(storage, "windows_pagefile_used_bytes", lambda: 1 << 30)
    provision.guard(tmp_path)
    assert gates == [("cl100k",)]
    monkeypatch.setattr(storage, "windows_pagefile_used_bytes", lambda: storage.SWAP_LIMIT_BYTES + 1)
    with pytest.raises(provision.ProvisionError, match="Swap guard"):
        provision.guard(tmp_path)

    def unread():
        raise RuntimeError("Swap cannot be attested; operation refused")
    monkeypatch.setattr(storage, "windows_pagefile_used_bytes", unread)
    with pytest.raises(provision.ProvisionError, match="Swap measurement unavailable"):
        provision.guard(tmp_path)


def test_decision_req5_writer_lease_state_sees_a_running_server_by_construction(tmp_path):
    """``serve.writer_lease_state``: absent without writer.lock; held while a writer lease is held (another open file,
    as another process); free once released; a reader's shared lock is not a server; a link is unknown."""
    from memory_os_v4.writer_lock import WriterLock
    store = tmp_path / "store"
    store.mkdir()
    assert serve.writer_lease_state(store) == "absent"
    lease = WriterLock(store)
    try:
        assert serve.writer_lease_state(store) == "held"
    finally:
        lease.close()
    assert serve.writer_lease_state(store) == "free"
    fd = _winfs.open(store / "writer.lock", os.O_RDONLY | _winfs.O_NOFOLLOW)
    try:
        _winfs.lock(fd, shared=True)
        assert serve.writer_lease_state(store) == "free"           # a reader is no server
    finally:
        os.close(fd)
    if not WINDOWS:
        other = tmp_path / "other"
        other.mkdir()
        (other / "writer.lock").symlink_to(store / "writer.lock")
        assert serve.writer_lease_state(other) == "unknown"


def test_decision_req5_uninstall_refuses_while_a_server_holds_the_lease_then_plans_without_manager(monkeypatch,
                                                                                                    tmp_path):
    """Windows without a manager: the service is ``foreground``; a held lease refuses the plan (fail-closed, nothing
    changed); released, the plan has nothing to stop and its revalidation confirms the absence."""
    from memory_os_v4.ops import quickstart, service as managers, uninstall
    from memory_os_v4.ops.settings import OpsSettings
    from memory_os_v4.writer_lock import WriterLock
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("MEMORY_V4_URL", "http://127.0.0.1:41998/mcp/")
    monkeypatch.setenv("MEMORY_V4_DIR", str(home / "store"))
    monkeypatch.setattr(managers, "host_manager", lambda: None)
    monkeypatch.setattr(uninstall, "_winfs", _WindowsView())
    monkeypatch.setattr(quickstart, "_port_state", lambda port: "free")
    monkeypatch.setattr(uninstall, "clients_for_platform", lambda: ())
    settings = OpsSettings.from_env()
    (home / "store").mkdir()
    lease = WriterLock(home / "store")
    try:
        held = uninstall.plan(settings, home=home, python=sys.executable, run=None)
        assert held["ok"] is False and held["blocker_codes"] == ["uninstall_serve_running"]
        assert held["service"]["state"] == "foreground" and held["service"]["loaded_state"] == "lease-held"
        with pytest.raises(uninstall.UninstallError):
            uninstall.apply(held, settings, home=home, run=None)
        assert not (home / uninstall.JOURNAL_SUBDIR).exists()              # nothing written
    finally:
        lease.close()
    free = uninstall.plan(settings, home=home, python=sys.executable, run=None)
    assert free["ok"] is True and free["service"]["action"] == "none-foreground"
    assert free["service"]["loaded_state"] == "lease-free" and free["service"]["port_state"] == "free"
    done = uninstall.apply(free, settings, home=home, run=None)
    assert done["ok"] is True and done["service"]["outcome"] == "foreground-not-running"
    assert (home / "store").is_dir()                                         # data never touched
    monkeypatch.setattr(quickstart, "_port_state", lambda port: "listening")
    assert uninstall.plan(settings, home=home, python=sys.executable, run=None)["blocker_codes"] == [
        "service_stop_unconfirmed"]


# --------------------------------------------------------------------------------------------------- POSIX branch
def test_posix_serve_replaces_the_process_with_execve(monkeypatch):
    calls = []
    monkeypatch.setattr(serve, "plan", lambda *a, **k: {"ok": True, "argv": ["py", "-m", "memory_os_v4.server"],
                                                          "env": {"E": "1"}, "notices": []})
    monkeypatch.setattr(serve, "run_foreground_windows", lambda *a: calls.append("foreground"))
    monkeypatch.setattr(serve.os, "execve", lambda *a: calls.append(a) or 5)
    args = SimpleNamespace(profile="lexical", allow_unqualified_platform=True, container_listen_all=False,
                           dry_run=False)
    assert serve.main(args, None) == 1                         # execve never returns; the fake does
    assert calls == [("py", ["py", "-m", "memory_os_v4.server"], {"E": "1"})]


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
FOREGROUND = """
import json, subprocess, sys
from memory_os_v4.ops import serve
spec = json.load(open(sys.argv[1], encoding="utf-8"))
children = []
def popen(*args, **kwargs):
    children.append(subprocess.Popen(*args, **kwargs))
    return children[-1]
code = serve.run_foreground_windows(spec["argv"], spec["env"], popen=popen)
with open(spec["out"], "w", encoding="utf-8") as handle:
    json.dump({"serve_code": code, "child_code": children[0].returncode, "child_pid": children[0].pid}, handle)
sys.exit(code)
"""
NAIVE = """
import json, os, signal, subprocess, sys, time
spec = json.load(open(sys.argv[1], encoding="utf-8"))
child = subprocess.Popen(spec["argv"], env=spec["env"], creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
def handler(signum, frame):
    with open(spec["handler_mark"], "w", encoding="utf-8") as handle:
        json.dump({"at": time.time()}, handle)
    if child.poll() is None:
        os.kill(child.pid, signal.CTRL_BREAK_EVENT)
signal.signal(signal.SIGBREAK, handler)
code = child.wait()              # blocking, without a timeout: what E6 forbids
sys.exit(code)
"""
WITNESS = """
import json, signal, sys, time
mark, limit = sys.argv[1], float(sys.argv[2])
got = []
signal.signal(signal.SIGBREAK, lambda signum, frame: got.append(time.time()))
open(mark + ".ready", "w").close()
deadline = time.monotonic() + limit
while not got and time.monotonic() < deadline:
    time.sleep(0.05)             # short waits: this witness reacts within 0.05 s of a delivered event
with open(mark, "w", encoding="utf-8") as handle:
    json.dump({"received_at": got[0] if got else None, "ended_at": time.time()}, handle)
sys.exit(0 if got else 9)
"""
SELF_BREAK = """
import signal
signal.raise_signal(signal.SIGBREAK)   # default action: the C runtime ends the process with code 3
"""
UVICORN_APP = """
async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    else:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
"""
READER = """
import os, sqlite3, sys, time
store, marks = sys.argv[1], sys.argv[2]
c = sqlite3.connect(os.path.join(store, "store.sqlite3"), isolation_level=None, timeout=0)
c.execute("BEGIN")
c.execute("SELECT count(*) FROM sqlite_master").fetchone()
open(os.path.join(marks, "reader-holding"), "w").close()
deadline = time.monotonic() + 120
while not os.path.exists(os.path.join(marks, "release-reader")) and time.monotonic() < deadline:
    time.sleep(0.05)
c.execute("COMMIT")
c.close()
"""
SLEEPER = """
import signal, sys, time
got = []
signal.signal(signal.SIGBREAK, lambda signum, frame: got.append(signum))
deadline = time.monotonic() + 300
while not got and time.monotonic() < deadline:
    time.sleep(0.05)
sys.exit(0 if got else 9)
"""
QS_SCRIPT = r"""
import json, os, signal, subprocess, sys, time
spec = json.load(open(sys.argv[1], encoding="utf-8"))
mode = sys.argv[2]
from memory_os_v4.ops import quickstart
from memory_os_v4.ops.settings import OpsSettings
out = {}
settings, backend = quickstart.settings_for_install(OpsSettings.from_env())
plan = quickstart.prepare(settings, clients=(), backend=backend, profile="lexical")
service = plan.get("service") or {}
out["preview"] = {"ok": plan["ok"], "blockers": plan.get("blockers"), "blocker_codes": plan.get("blocker_codes"),
                  "state": service.get("state"), "manager": service.get("manager"),
                  "loaded_state": service.get("loaded_state"), "path": service.get("path"),
                  "digest": quickstart.plan_digest(plan), "store": str(settings.store_dir),
                  "token_file": str(settings.token_file), "port": settings.port,
                  "notices": [n for n in plan.get("notices") or [] if "foreground" in n],
                  "cell": (plan.get("cell") or {}).get("cell_id"), "store_exists_after_preview":
                  settings.store_dir.exists(), "token_exists_after_preview": settings.token_file.exists()}
holder = {}
if mode == "foreign":
    def popen(argv, env, stderr):
        holder["foreign"] = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        holder["sleeper"] = subprocess.Popen([sys.executable, "-I", "-B", "-c", spec["sleeper"]],
                                             creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        return holder["sleeper"]
    quickstart._foreground_popen = popen
if plan["ok"]:
    started = time.monotonic()
    try:
        result = quickstart.apply_install(plan, settings)
    except Exception as exc:
        result = {"ok": False, "code": getattr(exc, "code", None), "error": f"{type(exc).__name__}: {exc}"}
    out["apply_seconds"] = round(time.monotonic() - started, 3)
    out["apply"] = {k: result.get(k) for k in ("ok", "code", "error", "stage", "responder", "foreground_stop",
                                                 "next_step", "relay", "doctor", "service", "stamp")}
    out["apply"]["steps"] = {k: {kk: vv for kk, vv in v.items() if kk != "elapsed_ms"}
                             for k, v in (result.get("steps") or {}).items()}
if "foreign" in holder:
    foreign = holder["foreign"]
    out["foreign_pid"] = foreign.pid
    out["sleeper_exit"] = holder["sleeper"].poll()
    os.kill(foreign.pid, signal.CTRL_BREAK_EVENT)
    try:
        out["foreign_exit"] = foreign.wait(timeout=60)
    except subprocess.TimeoutExpired:
        foreign.kill()
        out["foreign_exit"] = None
with open(spec["out"], "w", encoding="utf-8") as handle:
    json.dump(out, handle)
"""
HOST = r"""
import ctypes, json, os, signal, socket, subprocess, sys, time, urllib.request
spec = json.load(open(sys.argv[1], encoding="utf-8"))
d, py, env = spec["dir"], spec["python"], spec["env"]
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenProcess.restype = ctypes.c_void_p
out = {"console_window": bool(k32.GetConsoleWindow()), "scenarios": {}}
k32.SetConsoleCtrlHandler(None, False)      # Ctrl+C enabled here, inherited by the children created below
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGBREAK, signal.SIG_IGN)
GROUP = subprocess.CREATE_NEW_PROCESS_GROUP
children = []

def path(name): return os.path.join(d, name)
def exists(name): return os.path.exists(path(name))
def wait(test, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = test()
        if value: return value
        time.sleep(0.05)
    return test()
def alive(pid):
    handle = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle: return False
    code = ctypes.c_ulong()
    k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    k32.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259                               # STILL_ACTIVE
def start(argv, label, group):
    log = open(path(label + ".log"), "wb")
    process = subprocess.Popen(argv, env=env, cwd=d, stdout=log, stderr=subprocess.STDOUT,
                               creationflags=GROUP if group else 0)
    log.close()
    children.append(process)
    return process
def ready_payload(port=None, token_file=None):
    try:
        token = open(token_file or spec["token_file"], encoding="ascii").read().strip()
    except OSError:
        return None
    request = urllib.request.Request(f"http://127.0.0.1:{port or spec['port']}/ready",
                                     headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            payload = json.load(response)
            return payload if payload.get("ready") is True else None
    except Exception:
        return None
def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5): return True
    except OSError: return False
def sizes():
    store = spec.get("store")
    return {n: (os.path.getsize(os.path.join(store, n)) if os.path.exists(os.path.join(store, n)) else None)
            for n in ("store.sqlite3-wal", "store.sqlite3-shm")} if store else {}
def stop(process, target, event):
    started = time.monotonic()
    os.kill(target, event)
    try:
        code = process.wait(timeout=90)
        return {"exit_code": code, "stop_seconds": round(time.monotonic() - started, 3)}
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "timeout": True}
def tail(label):
    try:
        return open(path(label + ".log"), encoding="utf-8", errors="replace").read()[-1500:]
    except OSError:
        return None

def serve_case(label, *, group, target, event, reader=False, tools=()):
    serve = start([py, "-B", "-c", spec["serve_launcher"]], label, group)
    payload = wait(ready_payload, 120)
    result = {"ready": bool(payload), "serve_pid": serve.pid}
    if not payload:
        serve.kill(); serve.wait(timeout=20)
        result.update(status="server_not_ready", log=tail(label))
        return result
    result["server_pid"] = payload.get("pid")
    result["server_is_another_process"] = payload.get("pid") != serve.pid
    for name in ("reader-holding", "release-reader"):
        if exists(name): os.remove(path(name))
    holder = None
    if reader:
        holder = start([py, "-I", "-B", "-c", spec["reader"], spec["store"], d], label + "-reader", False)
        result["reader_holding"] = bool(wait(lambda: exists("reader-holding"), 30))
    for tool in tools:
        done = subprocess.run([py, "-B", "-m", "memory_os_v4.ops.cli", *tool], env=env, cwd=d,
                              capture_output=True, text=True, timeout=180)
        result.setdefault("tools", {})[tool[0]] = {"rc": done.returncode, "stdout": done.stdout[-20000:],
                                                   "stderr": done.stderr[-3000:]}
    result["before_stop"] = sizes()
    result.update(stop(serve, 0 if target == "console" else serve.pid, event))
    result["server_alive_after_stop"] = alive(payload.get("pid"))
    result["after_stop"] = sizes()
    if holder is not None:
        open(path("release-reader"), "w").close()
        try:
            result["reader_exit"] = holder.wait(timeout=30)
        except subprocess.TimeoutExpired:
            result["reader_exit"] = None
        result["after_reader_release"] = sizes()
    result["log"] = tail(label)
    return result

def direct_server(label, *, event):
    # Q3: the server itself, started by the host (no serve parent), receives the event.
    plan_file = path(label + "-plan.json")
    done = subprocess.run([py, "-B", "-c", spec["serve_launcher"], plan_file], env=env, cwd=d, capture_output=True,
                          text=True, timeout=180)
    if done.returncode != 0:
        return {"status": "plan_failed", "stderr": done.stderr[-2000:]}
    plan = json.load(open(plan_file, encoding="utf-8"))
    log = open(path(label + ".log"), "wb")
    server = subprocess.Popen(plan["argv"], env=plan["env"], cwd=d, stdout=log, stderr=subprocess.STDOUT,
                              creationflags=0 if event == "ctrl_c" else GROUP)
    log.close()
    children.append(server)
    payload = wait(ready_payload, 120)
    result = {"ready": bool(payload), "server_pid": server.pid}
    if not payload:
        server.kill(); server.wait(timeout=20)
        result.update(status="server_not_ready", log=tail(label))
        return result
    if event == "ctrl_c":
        result.update(stop(server, 0, signal.CTRL_C_EVENT))
    else:
        result.update(stop(server, server.pid, signal.CTRL_BREAK_EVENT))
    result["log"] = tail(label)
    return result

def foreground_case(label, argv, *, send=True, wait_for=None):
    spec_file = path(label + "-spec.json")
    out_file = path(label + "-out.json")
    json.dump({"argv": argv, "env": env, "out": out_file}, open(spec_file, "w", encoding="utf-8"))
    launcher = start([py, "-B", "-c", spec["foreground"], spec_file], label, True)
    result = {}
    if wait_for is not None:
        result["child_ready"] = bool(wait(wait_for, 60))
    if send:
        result["sent_at"] = time.time()
        result.update(stop(launcher, launcher.pid, signal.CTRL_BREAK_EVENT))
    else:
        try:
            result["exit_code"] = launcher.wait(timeout=60)
        except subprocess.TimeoutExpired:
            result["exit_code"] = None
    result["inner"] = json.load(open(out_file, encoding="utf-8")) if os.path.exists(out_file) else None
    result["log"] = tail(label)
    return result

def quickstart_run(label, mode):
    qspec = path(label + "-qs.json")
    json.dump({"out": path(label + "-qs-out.json"), "sleeper": spec["sleeper"]}, open(qspec, "w", encoding="utf-8"))
    with open(path(label + ".log"), "wb") as log:
        done = subprocess.run([spec["exact_python"], "-I", "-B", "-c", spec["qs_script"], qspec, mode], env=env, cwd=d,
                              stdout=log, stderr=subprocess.STDOUT, timeout=900)
    result = json.load(open(path(label + "-qs-out.json"), encoding="utf-8")) if exists(label + "-qs-out.json") else {}
    result.update(rc=done.returncode, log=tail(label))
    return result

def cli(*args):
    done = subprocess.run([spec["exact_python"], "-I", "-B", "-m", "memory_os_v4.ops.cli", *args], env=env, cwd=d,
                          capture_output=True, text=True, timeout=300)
    try:
        payload = json.loads(done.stdout)
    except ValueError:
        payload = {"unparsed": done.stdout[-2000:]}
    return {"rc": done.returncode, "out": payload, "stderr": done.stderr[-2000:]}

def journals(home):
    root = os.path.join(home, ".local", "state", "memory-os", "uninstall")
    return sorted(os.listdir(root)) if os.path.isdir(root) else []

def quickstart_uninstall_case():
    r = {"quickstart": quickstart_run("qs-apply", "apply")}
    preview = r["quickstart"].get("preview") or {}
    if not (r["quickstart"].get("apply") or {}).get("ok"):
        return r
    port, token = preview["port"], preview["token_file"]
    r["port_after_apply_free"] = not listening(port)
    responder = ((r["quickstart"]["apply"].get("responder") or {}).get("responder"))
    r["responder_alive_after_apply"] = alive(responder) if isinstance(responder, int) else None
    serve = start([spec["exact_python"], "-I", "-B", "-m", "memory_os_v4.ops.cli", "serve", "--profile", "lexical"],
                  "real-serve", True)
    payload = wait(lambda: ready_payload(port, token), 120)
    r["serve_ready"] = bool(payload)
    if not payload:
        serve.kill(); serve.wait(timeout=20)
        r["serve_log"] = tail("real-serve")
        return r
    home = spec["home"]
    r["while_serving"] = {"preview": cli("uninstall"), "journals_before": journals(home)}
    r["while_serving"]["apply"] = cli("uninstall", "--apply")
    r["while_serving"]["journals_after"] = journals(home)
    r["serve_stop"] = stop(serve, serve.pid, signal.CTRL_BREAK_EVENT)
    r["after_stop"] = {"preview": cli("uninstall"), "apply": cli("uninstall", "--apply"), "journals": journals(home),
                       "store_kept": os.path.isdir(preview["store"]), "token_kept": os.path.isfile(token)}
    return r

try:
    for name in spec["scenarios"]:
        if name == "targeted_break_alone":
            r = serve_case(name, group=True, target="serve", event=signal.CTRL_BREAK_EVENT)
        elif name == "targeted_break_wal_reader":
            r = serve_case(name, group=True, target="serve", event=signal.CTRL_BREAK_EVENT, reader=True)
        elif name == "console_ctrl_c":
            r = serve_case(name, group=False, target="console", event=signal.CTRL_C_EVENT)
        elif name == "console_ctrl_break":
            r = serve_case(name, group=False, target="console", event=signal.CTRL_BREAK_EVENT)
        elif name == "doctor_health":
            r = serve_case(name, group=True, target="serve", event=signal.CTRL_BREAK_EVENT,
                           tools=(["doctor", "--json"], ["health"]))
        elif name == "qs_apply_uninstall":
            r = quickstart_uninstall_case()
        elif name == "qs_foreign_ready":
            r = quickstart_run("qs-foreign", "foreign")
        elif name == "q3_server_ctrl_c":
            r = direct_server(name, event="ctrl_c")
        elif name == "q3_server_ctrl_break":
            r = direct_server(name, event="ctrl_break")
        elif name == "uvicorn_code_3":
            port = spec["port"]
            r = foreground_case(name, [py, "-B", "-m", "uvicorn", "w4app:app", "--host", "127.0.0.1", "--port",
                                       str(port), "--lifespan", "on"], wait_for=lambda: listening(port))
        elif name == "self_break_without_stop":
            r = foreground_case(name, [py, "-I", "-B", "-c", spec["self_break"]], send=False)
        elif name == "e6_witness":
            mark = path("witness.json")
            r = foreground_case(name, [py, "-I", "-B", "-c", spec["witness"], mark, "30"],
                                wait_for=lambda: os.path.exists(mark + ".ready"))
            r["witness"] = json.load(open(mark, encoding="utf-8")) if os.path.exists(mark) else None
        elif name == "e6_naive_control":
            mark = path("naive-witness.json")
            spec_file, handler_mark = path("naive-spec.json"), path("naive-handler.json")
            json.dump({"argv": [py, "-I", "-B", "-c", spec["witness"], mark, "6"], "env": env,
                       "handler_mark": handler_mark}, open(spec_file, "w", encoding="utf-8"))
            launcher = start([py, "-B", "-c", spec["naive"], spec_file], name, True)
            r = {"child_ready": bool(wait(lambda: os.path.exists(mark + ".ready"), 60)), "sent_at": time.time()}
            r.update(stop(launcher, launcher.pid, signal.CTRL_BREAK_EVENT))
            r["witness"] = json.load(open(mark, encoding="utf-8")) if os.path.exists(mark) else None
            r["handler"] = json.load(open(handler_mark, encoding="utf-8")) if os.path.exists(handler_mark) else None
        else:
            r = {"status": "unknown_scenario"}
        out["scenarios"][name] = r
except Exception as exc:
    import traceback
    out["host_error"] = traceback.format_exc()[-3000:]
finally:
    for child in children:
        if child.poll() is None:
            child.kill()
            try: child.wait(timeout=20)
            except subprocess.TimeoutExpired: pass
    with open(spec["result"], "w", encoding="utf-8") as handle:
        json.dump(out, handle)
"""


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _installation(tmp_path):
    """A fresh installation of the lexical profile (token created by the product, private ACL) and the environment
    of its processes: inherited variables minus MEMORY_V4_*, the installation's, the source tree on PYTHONPATH."""
    from memory_os_v4.ops.auth import create_token
    home = tmp_path / "home"
    home.mkdir()
    port = _free_port()
    create_token(home / "token")
    env = {key: value for key, value in os.environ.items() if not key.startswith("MEMORY_V4_")}
    env.update(PYTHONPATH=os.pathsep.join([str(SRC), str(HERE.parent)]), HOME=str(home), USERPROFILE=str(home),
               MEMORY_V4_URL=f"http://127.0.0.1:{port}/mcp/", MEMORY_V4_TOKEN_FILE=str(home / "token"),
               MEMORY_V4_DIR=str(home / "store"), MEMORY_V4_OPS_DIR=str(home / "ops"),
               MEMORY_V4_SERVICE_LABEL="local.memory-os-w4-test", PYTHONUNBUFFERED="1")
    return SimpleNamespace(home=home, port=port, env=env, store=home / "store", token=home / "token")


def _host(tmp_path, scenarios, *, timeout=900, extra=None, env=None):
    """Run ``scenarios`` in a host process with a console of its own; its JSON result."""
    inst = _installation(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    (work / "w4app.py").write_text(UVICORN_APP, encoding="utf-8")
    spec = {"dir": str(work), "python": sys.executable, "env": env or inst.env, "port": inst.port,
            "token_file": str(inst.token), "store": str(inst.store), "scenarios": scenarios,
            "result": str(work / "host-result.json"), "serve_launcher": SERVE_LAUNCHER, "foreground": FOREGROUND,
            "naive": NAIVE, "witness": WITNESS, "self_break": SELF_BREAK, "reader": READER,
            "sleeper": SLEEPER, "qs_script": QS_SCRIPT, "home": str(inst.home), **(extra or {})}
    (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    host = subprocess.Popen([sys.executable, "-I", "-B", "-c", HOST, str(work / "spec.json")], cwd=work,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        host.wait(timeout=timeout)
    finally:
        if host.poll() is None:
            host.kill()
            host.wait(timeout=30)
    result = json.loads((work / "host-result.json").read_text(encoding="utf-8"))
    assert "host_error" not in result, result["host_error"]
    return inst, result


def _lease_released(store: Path) -> bool:
    from memory_os_v4.writer_lock import WriterLock
    lease = WriterLock(store)
    lease.close()
    return True


def _public(result: dict) -> dict:
    return {key: value for key, value in result.items() if key not in ("log", "tools")}


def test_windows_e5_serve_forwards_a_ctrl_break_sent_to_serve_alone_and_with_a_wal_reader(tmp_path):
    """E5/D11: Ctrl+Break sent to the group of ``serve`` only: the server (another process, in a group of its own)
    stops through the forwarded event; ``serve`` exits with the documented 0; the writer lease is released; alone the
    WAL pair is gone; with a reader holding a read transaction the stop still happens within ``WAL_WAIT_SECONDS +
    STOP_MARGIN_SECONDS`` and the pair is left to the reader."""
    inst, result = _host(tmp_path, ["targeted_break_alone", "targeted_break_wal_reader"])
    bound = serve.WAL_WAIT_SECONDS + serve.STOP_MARGIN_SECONDS
    alone, reader = result["scenarios"]["targeted_break_alone"], result["scenarios"]["targeted_break_wal_reader"]
    measure("e5_targeted_break_alone", console_window=result["console_window"], **_public(alone))
    measure("e5_targeted_break_wal_reader", bound_seconds=bound, **_public(reader))
    for case in (alone, reader):
        assert case["ready"] and case["server_is_another_process"], case.get("log")
        assert case["exit_code"] == serve.SIGNAL_STOP_EXIT == 0, case.get("log")
        assert case["stop_seconds"] <= bound and case["server_alive_after_stop"] is False, case
    assert alone["after_stop"] == {"store.sqlite3-wal": None, "store.sqlite3-shm": None}, alone
    assert reader["reader_holding"] is True and reader["reader_exit"] == 0, reader
    assert _lease_released(inst.store)


def test_windows_e5_a_console_ctrl_c_or_ctrl_break_stops_serve_through_the_forwarded_event(tmp_path):
    """A console Ctrl+C (``CTRL_C_EVENT`` to every process of the console) reaches ``serve`` only (the server's group
    ignores Ctrl+C): the server stops only because ``serve`` forwarded it; a console Ctrl+Break reaches both (the second
    delivery is harmless). Both: documented code 0, lease released."""
    inst, result = _host(tmp_path, ["console_ctrl_c", "console_ctrl_break"])
    for name in ("console_ctrl_c", "console_ctrl_break"):
        case = result["scenarios"][name]
        measure(f"e5_{name}", **_public(case))
        assert case["ready"] and case["server_is_another_process"], case.get("log")
        assert case["exit_code"] == 0 and case["server_alive_after_stop"] is False, case
        assert case["stop_seconds"] <= serve.WAL_WAIT_SECONDS + serve.STOP_MARGIN_SECONDS, case
    assert _lease_released(inst.store)


def test_windows_q3_exit_code_of_the_server_itself_on_ctrl_c_and_on_ctrl_break(tmp_path):
    """Q3, measured: the server process started directly (no ``serve``) and receiving Ctrl+C itself, or Ctrl+Break:
    both end through ``SystemExit(0)`` (``server._exit_cleanly_on_stop_signals``): code 0, never 3 nor 0xC000013A."""
    inst, result = _host(tmp_path, ["q3_server_ctrl_c", "q3_server_ctrl_break"])
    for name in ("q3_server_ctrl_c", "q3_server_ctrl_break"):
        case = result["scenarios"][name]
        measure(name, **_public(case))
        assert case["ready"], case.get("log") or case
        assert case["exit_code"] == 0, case
    assert _lease_released(inst.store)


def test_windows_e5_uvicorn_code_3_is_read_as_a_stop_on_a_signal(tmp_path):
    """E5/D11: a bare uvicorn application (no handler of ours) under ``run_foreground_windows``: after the forwarded
    Ctrl+Break the child's own code is 3 (uvicorn re-raised SIGBREAK, default action) and ``serve``'s is the documented
    0. Without any stop, a child ending with 3 on its own keeps 3 (never translated)."""
    _, result = _host(tmp_path, ["uvicorn_code_3", "self_break_without_stop"])
    uvicorn, alone = result["scenarios"]["uvicorn_code_3"], result["scenarios"]["self_break_without_stop"]
    measure("e5_uvicorn_code_3", **_public(uvicorn))
    measure("e5_self_break_without_stop", **_public(alone))
    assert uvicorn["child_ready"] is True, uvicorn.get("log")
    assert uvicorn["inner"]["child_code"] == serve.UVICORN_SIGNAL_EXIT == 3, uvicorn
    assert uvicorn["inner"]["serve_code"] == uvicorn["exit_code"] == 0, uvicorn
    assert alone["inner"] == {"serve_code": 3, "child_code": 3, "child_pid": alone["inner"]["child_pid"]}, alone
    assert alone["exit_code"] == 3


def test_windows_e6_the_forwarding_runs_within_one_wait_step_and_a_blocking_wait_would_not(tmp_path):
    """E6 witness (discriminant, as W0's ``time.sleep(20)``): the child is in a group of its own and only learns of the
    Ctrl+Break sent to its parent through the forwarding. With ``run_foreground_windows`` it receives it within one
    wait step (plus the witness's own 0.05 s); a parent blocked in ``wait()`` without a timeout runs its handler only
    once the child has ended by itself (6 s later): the event is never forwarded in time."""
    _, result = _host(tmp_path, ["e6_witness", "e6_naive_control"])
    product, naive = result["scenarios"]["e6_witness"], result["scenarios"]["e6_naive_control"]
    delay = product["witness"]["received_at"] - product["sent_at"]
    measure("e6_witness", delay_seconds=round(delay, 3), wait_step=serve.WAIT_STEP, **_public(product))
    assert product["child_ready"] and product["exit_code"] == 0, product
    assert 0 <= delay <= serve.WAIT_STEP + 0.25, product
    naive_delay = naive["handler"]["at"] - naive["sent_at"]
    measure("e6_naive_control", handler_delay_seconds=round(naive_delay, 3), **_public(naive))
    assert naive["child_ready"] and naive["witness"]["received_at"] is None and naive["exit_code"] == 9, naive
    assert naive_delay >= 4.0, naive


def test_windows_e7_pywin32_under_isolation_only_with_the_injected_paths(tmp_path):
    """E7/D12, in the venv of this run (pywin32 312): ``-I -S`` alone cannot import it (witness); the command of
    ``isolated.windows_argv`` imports ``pywintypes``, ``win32api`` and ``win32file`` from the venv's site-packages,
    both with ``-c`` and with ``-m``; a venv lacking one of the five paths is refused by the launcher, and the isolated
    child refuses a missing path itself (code 2) before importing anything."""
    venv = Path(sys.prefix)
    witness = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", "import win32api"], capture_output=True,
                             text=True, timeout=60)
    probe = ("import json, sys, pywintypes, win32api, win32file; print(json.dumps({'win32api': win32api.__file__, "
             "'pywintypes': pywintypes.__file__, 'flags': [sys.flags.isolated, sys.flags.no_site], "
             "'pid': win32api.GetCurrentProcessId()}))")
    argv = isolated.windows_argv(venv, code=probe)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    # -m: a module found only through an injected path (win32\lib), run as __main__ (run 46577708225: under -I the
    # current directory is never on sys.path, so a module of the cwd is rightly not found).
    module = subprocess.run(isolated.windows_argv(venv, module="win32con"), capture_output=True, text=True,
                            timeout=60, cwd=tmp_path)
    site = str(venv / "Lib" / "site-packages").lower()
    facts = json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 else None
    measure("e7_pywin32", witness_rc=witness.returncode, witness_error=witness.stderr.strip().splitlines()[-1:],
            injected_rc=done.returncode, injected=facts, injected_stderr=done.stderr[-1000:],
            module_rc=module.returncode, module_stderr=module.stderr[-1000:], python=argv[0])
    assert witness.returncode != 0 and "win32api" in witness.stderr
    assert done.returncode == 0, done.stderr
    assert facts["flags"] == [1, 1] and facts["win32api"].lower().startswith(site)
    assert facts["pywintypes"].lower().startswith(site)
    assert module.returncode == 0 and module.stderr == "", module.stderr
    refusals = {}
    for index in range(5):                    # each of site-packages, win32, win32\lib, Pythonwin, pywin32_system32
        fake = tmp_path / f"fake{index}"
        paths = isolated.windows_paths(fake)
        missing = [*paths["sys_path"], paths["dll_directory"]][index]
        _venv_tree(fake, missing=missing)
        with pytest.raises(isolated.IsolatedLaunchRefused) as refused:
            isolated.windows_argv(fake, code="print(1)")
        payload = json.dumps({"sys_path": paths["sys_path"], "dll_directory": paths["dll_directory"]})
        child = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", isolated.BOOT, payload, "-c", "print(1)"],
                               capture_output=True, text=True, timeout=60)
        refusals[os.path.relpath(missing, fake)] = [refused.value.code, refused.value.path == missing,
                                                    child.returncode, json.loads(child.stderr.strip())["code"]]
    measure("e7_refusals", refusals=refusals)
    assert len(refusals) == 5 and all(value == ["pywin32_path_missing", True, 2, "pywin32_path_missing"]
                                      for value in refusals.values()), refusals


def test_windows_doctor_and_health_run_against_the_foreground_server(tmp_path):
    """``doctor`` and ``health`` on Windows (ported in W4): they run to the end against the server that ``serve`` keeps
    in the foreground; doctor's service check says the foreground service (no service manager on Windows, D11) and
    passes while /ready answers; the server, security and ready checks pass."""
    inst, result = _host(tmp_path, ["doctor_health"])
    case = result["scenarios"]["doctor_health"]
    tools = case.get("tools") or {}
    doctor = tools.get("doctor") or {}
    health = tools.get("health") or {}
    checks = json.loads(doctor["stdout"]) if doctor.get("stdout", "").strip().startswith("[") else None
    by_area = {c["area"]: c for c in checks or []}
    measure("doctor_health", doctor_rc=doctor.get("rc"), health_rc=health.get("rc"),
            doctor={area: [c["status"], c["detail"][:160]] for area, c in by_area.items()},
            health_text=health.get("stdout", "")[-3000:], doctor_stderr=doctor.get("stderr", "")[-1500:],
            health_stderr=health.get("stderr", "")[-1500:], **_public(case))
    assert case["ready"] and case["exit_code"] == 0, case.get("log")
    assert checks is not None, doctor
    assert "Traceback" not in doctor.get("stderr", "") and "Traceback" not in health.get("stderr", ""), tools
    assert by_area["service"]["status"] == "PASS" and "foreground" in by_area["service"]["detail"], by_area["service"]
    assert by_area["server"]["status"] == "PASS" and by_area["security"]["status"] == "PASS", by_area
    assert by_area["token"]["status"] == "PASS", by_area["token"]
    assert health.get("rc") in (0, 1) and health.get("stdout"), health
    assert _lease_released(inst.store)


def _fresh_home(tmp_path, name):
    """A fresh user for quickstart: an empty HOME/USERPROFILE, a free loopback port (never 8765), nothing else of
    ours in the environment; the interpreter is the venv of the cell lock with the wheel of this commit (W3, E8)."""
    exact = os.environ.get("MEMORY_OS_W3_P4_EXACT")
    assert exact, "MEMORY_OS_W3_P4_EXACT (the venv of the cell lock and the wheel of this commit) is required"
    home = tmp_path / name
    home.mkdir()
    port = _free_port()
    env = {key: value for key, value in os.environ.items() if not key.startswith("MEMORY_V4_")}
    env.update(HOME=str(home), USERPROFILE=str(home), MEMORY_V4_URL=f"http://127.0.0.1:{port}/mcp/",
               PYTHONUNBUFFERED="1")
    return home, port, env, {"exact_python": str(Path(exact) / "Scripts" / "python.exe"), "home": str(home)}


def test_windows_req5_quickstart_apply_proves_with_a_temporary_child_and_uninstall_refuses_a_running_serve(
        tmp_path):
    """Decision on requirement 5 (contract §8), real run with the wheel of this commit in the venv of the cell lock:
    the preview writes nothing and plans ``state: foreground``, ``manager: None``; the apply starts ONE temporary
    foreground server, requires /ready from that very process (or the interpreter its venv launcher started), runs
    doctor and the relay connection, then stops it by CTRL_BREAK_EVENT with code 0 within the bound, leaves the port
    free and tells the user to start ``serve``. Then a real ``serve`` holds the writer lease: ``uninstall`` refuses
    (preview and apply, no journal written); after the stop (code 0), ``uninstall --apply`` succeeds, data kept."""
    home, port, env, extra = _fresh_home(tmp_path, "qs-home")
    _, result = _host(tmp_path, ["qs_apply_uninstall"], env=env, extra=extra)
    case = result["scenarios"]["qs_apply_uninstall"]
    qs = case["quickstart"]
    preview, apply = qs.get("preview") or {}, qs.get("apply") or {}
    measure("req5_quickstart_preview", **{k: preview.get(k) for k in (
        "ok", "blocker_codes", "blockers", "state", "manager", "loaded_state", "path", "digest", "cell", "notices",
        "store_exists_after_preview", "token_exists_after_preview")})
    measure("req5_quickstart_apply", rc=qs.get("rc"), apply_seconds=qs.get("apply_seconds"), log=qs.get("log"),
            **{k: apply.get(k) for k in ("ok", "code", "error", "stage", "responder", "foreground_stop", "next_step",
                                         "relay", "doctor", "steps")},
            port_after_apply_free=case.get("port_after_apply_free"),
            responder_alive_after_apply=case.get("responder_alive_after_apply"))
    assert preview["ok"] is True, preview
    assert (preview["state"], preview["manager"], preview["loaded_state"], preview["path"]) == (
        "foreground", None, "foreground", None)
    assert preview["store_exists_after_preview"] is False and preview["token_exists_after_preview"] is False
    assert preview["notices"] and preview["port"] == port
    assert apply.get("ok") is True, (apply, qs.get("log"))
    assert apply["steps"]["service"]["created"] is False and apply["steps"]["service"]["mode"] == "foreground"
    assert apply["responder"]["same_process"] is True
    assert apply["relay"]["connected"] is True
    stopped = apply["foreground_stop"]
    assert stopped["outcome"] == "stopped" and stopped["exit_code"] == 0 and stopped["port"] == "free"
    assert stopped["seconds"] <= serve.WAL_WAIT_SECONDS + serve.STOP_MARGIN_SECONDS
    assert stopped["writer_lease"] in ("free", "absent")
    assert apply["next_step"]["command"] == "memory-os-admin serve --profile lexical"
    assert not [c for c in apply["doctor"] if c["status"] == "FAIL"], apply["doctor"]
    assert case["port_after_apply_free"] is True and case["responder_alive_after_apply"] is False
    serving = case["while_serving"]
    after = case["after_stop"]
    measure("req5_uninstall_raw", while_serving_preview=serving["preview"], while_serving_apply=serving["apply"],
            after_preview=after["preview"], after_apply=after["apply"])
    measure("req5_uninstall", serve_ready=case.get("serve_ready"),
            while_serving={"preview_rc": serving["preview"]["rc"],
                           "preview_codes": serving["preview"]["out"].get("blocker_codes"),
                           "service": serving["preview"]["out"].get("service"),
                           "apply_rc": serving["apply"]["rc"], "apply_out": serving["apply"]["out"],
                           "journals_before": serving["journals_before"], "journals_after": serving["journals_after"]},
            serve_stop=case.get("serve_stop"),
            after_stop={"preview_codes": after["preview"]["out"].get("blocker_codes"),
                        "apply_rc": after["apply"]["rc"], "apply_ok": after["apply"]["out"].get("ok"),
                        "service": after["apply"]["out"].get("service"), "journals": after["journals"],
                        "store_kept": after["store_kept"], "token_kept": after["token_kept"]})
    assert case["serve_ready"] is True
    assert serving["preview"]["rc"] == 1 and serving["preview"]["out"]["blocker_codes"] == ["uninstall_serve_running"]
    assert serving["preview"]["out"]["service"]["loaded_state"] == "lease-held"
    assert serving["apply"]["rc"] == 1 and serving["apply"]["out"]["code"] == "preflight_refused"
    assert serving["journals_before"] == serving["journals_after"] == []
    assert case["serve_stop"]["exit_code"] == 0
    assert after["preview"]["out"]["blocker_codes"] == [] and after["apply"]["rc"] == 0
    assert after["apply"]["out"]["service"]["outcome"] == "foreground-not-running"
    assert after["store_kept"] and after["token_kept"] and len(after["journals"]) == 1


def test_windows_port_probe_reads_free_listening_and_never_free_on_a_timeout():
    """W4 (run 46590221285): on Windows a refused loopback connection arrives after the SYN retransmissions; the probe
    waits for it (``WINDOWS_PORT_PROBE_SECONDS``) and reads ``free`` only on the refusal; a listener is ``listening``."""
    import time as clock
    from memory_os_v4.ops import service as managers
    port = _free_port()
    began = clock.monotonic()
    free = managers.port_state(port)
    free_seconds = clock.monotonic() - began
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        listener.listen(1)
        began = clock.monotonic()
        listening = managers.port_state(port)
        listening_seconds = clock.monotonic() - began
    import errno
    measure("port_probe", free=free, free_seconds=round(free_seconds, 3), listening=listening,
            listening_seconds=round(listening_seconds, 3), econnrefused=errno.ECONNREFUSED,
            floor=managers.WINDOWS_PORT_PROBE_SECONDS)
    assert (free, listening) == ("free", "listening")
    assert free_seconds < managers.WINDOWS_PORT_PROBE_SECONDS


def test_windows_req5_quickstart_apply_refuses_ready_answered_by_another_process(tmp_path):
    """The temporary child is a sleeper and ANOTHER process (a real server started beside it, not by it) answers
    /ready on the port: the apply refuses (``service_startup_failed``, responder not attested), writes no client
    configuration, and its cleanup stops the child it started (CTRL_BREAK_EVENT, code 0)."""
    home, port, env, extra = _fresh_home(tmp_path, "foreign-home")
    _, result = _host(tmp_path, ["qs_foreign_ready"], env=env, extra=extra)
    case = result["scenarios"]["qs_foreign_ready"]
    apply = case.get("apply") or {}
    measure("req5_foreign_ready", rc=case.get("rc"), foreign_pid=case.get("foreign_pid"),
            foreign_exit=case.get("foreign_exit"), sleeper_exit=case.get("sleeper_exit"), log=case.get("log"),
            **{k: apply.get(k) for k in ("ok", "code", "error", "stage", "responder", "foreground_stop")})
    assert case["preview"]["ok"] is True, case["preview"]
    assert apply["ok"] is False and apply["code"] == "service_startup_failed", apply
    assert apply["responder"]["same_process"] is False and apply["responder"]["responder"] != apply["responder"][
        "foreground_child"]
    assert apply["foreground_stop"]["outcome"] == "stopped" and apply["foreground_stop"]["exit_code"] == 0
    assert case["sleeper_exit"] == 0 and "clients" not in (apply.get("steps") or {})


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
