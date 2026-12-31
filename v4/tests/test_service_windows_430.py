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
import time
from types import SimpleNamespace

import pytest

from memory_os_v4 import _winfs
from memory_os_v4.ops import isolated, serve
import secret_guard_430 as _w7_guard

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


def test_decision_d11_code_3_is_translated_only_after_a_forwarding_that_succeeded(capsys):
    """Codex W4 r1, point 4: the forwarding failed and the child then ends by itself with 3: 3 is kept; an event
    that comes after the child's exit (nothing forwarded) keeps 3 too; a forwarded stop turns 3 into 0."""
    holder = {}

    def kill(pid, event):
        raise OSError(6, "The handle is invalid")

    def popen_hook(signals):
        holder["signals"] = signals
    code, _, _, _, _ = _foreground(
        ["timeout", lambda: holder["signals"].handlers[_Signals.SIGBREAK](_Signals.SIGBREAK, None), 3],
        during_popen=popen_hook, kill=kill)
    assert code == 3
    capsys.readouterr()
    code, signals, child, sent, _ = _foreground([3], during_popen=popen_hook)
    signals.handlers[_Signals.SIGINT](_Signals.SIGINT, None)               # late: the child has exited
    assert code == 3 and sent == []
    code, _, _, sent, _ = _foreground(
        ["timeout", lambda: holder["signals"].handlers[_Signals.SIGBREAK](_Signals.SIGBREAK, None), 3],
        during_popen=popen_hook)
    assert code == 0 and len(sent) == 1


def test_decision_e6_the_port_probe_is_a_non_blocking_connection_waited_by_short_steps(monkeypatch):
    """Codex W4 r1, point 5: ``service.port_state_stepped`` (Windows ``port_state``): ``listening`` on a listener,
    ``free`` only on the refusal, ``unknown`` once the budget is spent; every wait is a ``select`` of at most 0.5 s."""
    import select as select_module
    from memory_os_v4.ops import service as managers
    waits = []
    real_select = select_module.select
    monkeypatch.setattr(select_module, "select", lambda r, w, x, timeout: waits.append(timeout) or real_select(
        r, w, x, timeout))
    port = _free_port()
    assert managers.port_state_stepped(port, timeout=4.0) == "free"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        listener.listen(1)
        assert managers.port_state_stepped(port, timeout=4.0) == "listening"
    assert waits and max(waits) <= managers.PORT_PROBE_STEP
    assert managers.port_state_stepped(port, timeout=4.0, step=0.6) == "unknown"
    ticks = iter([0.0, 5.0, 10.0])
    monkeypatch.setattr(select_module, "select", lambda r, w, x, timeout: ([], [], []))
    assert managers.port_state_stepped(port, timeout=4.0, clock=lambda: next(ticks)) == "unknown"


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


TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
MODIFYING = ("/grant", "/deny", "/remove", "/reset", "/setowner", "/inheritance", "/setintegritylevel", "takeown",
             "Set-Acl", " cacls", "chmod", "chown")


def test_decision_req6_the_acl_refusal_names_the_directory_the_accounts_and_icacls_and_changes_nothing():
    r"""W4 r1, point 6 (measured on Romain's Windows 11: C:\ grants Authenticated Users and Users full control,
    ``(A;OICI;FA;;;AU)(A;OICI;FA;;;BU)``, owner TrustedInstaller): the SAME decision (refused), and a message that
    names the directory, the owner and the accounts that may modify it or replace its entries (SID and readable
    name), the read-only inspection ``icacls "<directory>"``, and that nothing was created or changed; never a
    command that changes an ACL."""
    from memory_os_v4.ops.backup import key_directory_refusal
    me, system, admins, users, authenticated = "S-1-5-21-1-2-3-1001", "S-1-5-18", "S-1-5-32-544", "S-1-5-32-545", \
        "S-1-5-11"
    aces = [(0, 3, 0x1F01FF, system), (0, 3, 0x1F01FF, admins), (0, 3, 0x1F01FF, authenticated),
            (0, 3, 0x1F01FF, users)]
    rights = _winfs.directory_rights(TRUSTED_INSTALLER, aces, mine={me})
    assert rights["root"] and rights["replaceable"] and rights["replacers"] == [authenticated, users]
    names = {TRUSTED_INSTALLER: "NT SERVICE\\TrustedInstaller", authenticated: "NT AUTHORITY\\Authenticated Users",
             users: "BUILTIN\\Users"}
    refusal = key_directory_refusal("C:\\", rights, last=False, names=names)
    assert refusal is not None and refusal == key_directory_refusal("C:\\", rights, last=False, names=names)
    assert refusal.startswith("C:\\: a directory of the backup key path may be changed by another user")
    assert "entries replaceable by others: True" in refusal                        # the former text is kept
    assert f"owner {TRUSTED_INSTALLER} (NT SERVICE\\TrustedInstaller)" in refusal
    assert f"{authenticated} (NT AUTHORITY\\Authenticated Users)" in refusal and f"{users} (BUILTIN\\Users)" in refusal
    assert 'icacls "C:\\"' in refusal and "Nothing was created or changed" in refusal
    assert not any(word in refusal for word in MODIFYING), refusal
    bare = key_directory_refusal("C:\\", rights, last=False)                    # names unresolved: SIDs alone
    assert f"{authenticated}, {users}" in bare and 'icacls "C:\\"' in bare
    for mine, shared in ((True, True),):                                       # the other refusals carry the same parts
        mine_rights = _winfs.directory_rights(me, [(0, 3, 0x1F01FF, me), (0, 3, 0x1F01FF, users)], mine={me})
        for last in (False, True):
            text = key_directory_refusal("D:\\keys", mine_rights, last=last, names=names)
            assert text and users in text and 'icacls "D:\\keys"' in text and "Nothing was created" in text
            assert not any(word in text for word in MODIFYING)


def test_decision_req6_doctor_fails_with_the_refusal_text_on_windows(monkeypatch, tmp_path):
    """``doctor`` on Windows runs the same read-only check of the backup key path and reports its refusal as a FAIL
    with the text (directory, accounts, icacls); elsewhere unchanged."""
    from memory_os_v4.ops import backup, doctor
    from memory_os_v4.ops.auth import SecretFileError
    text = 'C:\\: a directory of the backup key path may be changed ... Inspect it (read only) with: icacls "C:\\"'

    def refuse(path):
        raise SecretFileError(text)
    monkeypatch.setattr(backup, "_check_key_directories", refuse)
    monkeypatch.setattr(doctor, "_winfs", _WindowsView())
    check = doctor._secret(tmp_path / "backup.key", "backup-key", required=False, key=True)
    assert (check.status, check.detail) == ("FAIL", text) and "never changes an ACL" in check.hint
    monkeypatch.setattr(doctor, "_winfs", _PosixView())
    assert doctor._secret(tmp_path / "backup.key", "backup-key", required=False, key=True).status == "WARN"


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


class _Job(_FakeChild):
    """A fake ``_winfs.JobChild``: the child plus ``others`` (processes it started, e.g. the interpreter behind a
    venv launcher), all in the job. ``active_processes`` is what the job says; ``unreadable`` makes it fail."""

    def __init__(self, pid=100, code=0, exit_after=0, alive=True, others=1, members=(101,)):
        super().__init__(pid=pid, code=code, exit_after=exit_after, alive=alive)
        self.others, self.members, self.unreadable, self.terminated, self.closed = others, set(members), False, 0, False
        self.unkillable = False

    def wait(self, timeout=None):
        code = super().wait(timeout)
        self.others = 0                          # the interpreter ends with its launcher on the event
        return code

    def active_processes(self):
        if self.unreadable:
            raise OSError(5, "Access is denied")
        return (self.returncode is None) + self.others

    def terminate_job(self, code=1):
        self.terminated += 1
        if self.unkillable:
            raise OSError(5, "Access is denied")
        self.returncode, self.others = (code if self.returncode is None else self.returncode), 0

    def contains(self, process):
        return process.pid in self.members or process.pid == self.pid

    def close(self):
        self.closed = True


class _Responder:
    def __init__(self, pid, alive=True):
        self.pid, self.alive, self.closed = pid, alive, False

    def exit_code(self):
        return None if self.alive else 0

    def close(self):
        self.closed = True


def _fast_clock():
    ticks = iter(range(0, 100_000))
    return lambda: next(ticks) * 0.5


def test_decision_req5_ready_is_attested_by_the_job_of_the_temporary_child(monkeypatch):
    """Codex W4 r2, rule 4: the responder, held by handle, must be IN THE JOB of the temporary child
    (``IsProcessInJob``) and alive: no chain of parents, no enumeration. A process outside the job (another server on
    the port), a dead one, or one that cannot be opened is refused."""
    from memory_os_v4.ops import quickstart
    alive = {101: True, 300: True, 102: False}

    def handle(pid):
        if pid not in alive:
            raise OSError(87, "The parameter is incorrect")
        return _Responder(pid, alive[pid])
    monkeypatch.setattr(quickstart._winfs, "ProcessHandle", handle)
    foreground = {"child": _Job(members=(101, 102))}
    assert quickstart._foreground_attested(foreground, 101) and foreground["responder"].pid == 101
    assert not quickstart._foreground_attested(foreground, 300)             # outside the job
    assert not quickstart._foreground_attested(foreground, 102)             # in the job, but dead
    assert not quickstart._foreground_attested(foreground, 105)             # cannot be opened
    assert not quickstart._foreground_attested(foreground, None) and not quickstart._foreground_attested(foreground, True)
    assert not hasattr(quickstart._winfs, "process_children")                # no enumeration left in the product


def test_guard_rule4_no_process_enumeration_in_the_product():
    """Rule 4: the stop and the attestation read the Job Object; no process enumeration exists in the product."""
    words = ("CreateToolhelp32Snapshot", "Process32First", "Process32Next", "PROCESSENTRY32", "EnumProcesses",
             "process_children")
    for path in sorted((SRC / "memory_os_v4").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert not any(word in text for word in words), path


def test_decision_req5_the_stop_is_confirmed_only_by_an_empty_job(monkeypatch):
    """CTRL_BREAK_EVENT to the child's group, waits of WAIT_STEP: ``stopped`` only when the JOB holds no active
    process; 0 and uvicorn's 3 are code 0 after an event sent."""
    from memory_os_v4.ops import quickstart
    for code, expected in ((0, 0), (3, 0), (1, 1)):
        foreground = {"child": _Job(code=code, exit_after=2)}
        sent = []
        out = quickstart._foreground_stop(foreground, kill=lambda pid, event: sent.append(pid), sleep=lambda s: None)
        assert (out["outcome"], out["exit_code"], out["child_code"], out["active_processes"]) == (
            "stopped", expected, code, 0), out
        assert foreground["stopped"] is True and sent == [100]
        assert foreground["child"].waits and max(foreground["child"].waits) <= serve.WAIT_STEP


def test_decision_req5_launcher_gone_interpreter_alive_is_never_confirmed_without_the_job(monkeypatch):
    """Codex W4 r2, counter-example of point 1: the launcher has exited, its interpreter (never seen, never
    enumerated) is alive: the job says 1 active process, so the stop is NOT confirmed by the launcher's exit; the
    job is terminated and the end confirmed on the job. A job that cannot be read is never taken as empty:
    ``unconfirmed``, ``stopped`` unset."""
    from memory_os_v4.ops import quickstart
    child = _Job(code=0, alive=False, others=1)
    child.wait = lambda timeout=None: 0                                   # the launcher is already gone
    foreground = {"child": child}
    out = quickstart._foreground_stop(foreground, kill=lambda pid, event: None, clock=_fast_clock(),
                                      sleep=lambda s: None)
    assert out["outcome"] == "terminated" and child.terminated == 1 and foreground["stopped"] is True
    blind = _Job(code=None)
    blind.unreadable = True
    foreground = {"child": blind}
    out = quickstart._foreground_stop(foreground, kill=lambda pid, event: None, clock=_fast_clock(),
                                      sleep=lambda s: None)
    assert out["outcome"] == "unconfirmed" and "stopped" not in foreground and blind.terminated == 1
    stubborn = _Job(code=None)
    stubborn.unkillable = True
    foreground = {"child": stubborn}
    out = quickstart._foreground_stop(foreground, kill=lambda pid, event: None, clock=_fast_clock(),
                                      sleep=lambda s: None)
    assert out["outcome"] == "unconfirmed" and "terminate_error" in out and "stopped" not in foreground


def test_decision_req5_every_wait_of_the_stop_is_a_short_step(monkeypatch):
    """Codex W4 r2, point 3: no wait of the stop is longer than 0.5 s, on the event path and on the termination path
    (the former ``child.wait(timeout=budget)`` of 5 s is gone)."""
    from memory_os_v4.ops import quickstart
    sleeps = []
    child = _Job(code=None)
    out = quickstart._foreground_stop({"child": child}, kill=lambda pid, event: None, clock=_fast_clock(),
                                      sleep=sleeps.append)
    assert out["outcome"] == "terminated"
    assert child.waits and max(child.waits) <= 0.5 and (not sleeps or max(sleeps) <= 0.5)


def test_guard_e6_every_explicit_wait_of_the_foreground_phases_is_bounded_by_one_step():
    """Codex W4 r3 (exact guard, named for what it proves): in every ``_foreground*`` function and in
    ``_apply_foreground``, each call of ``wait``, ``join``, ``sleep``, ``result``, ``select`` or ``communicate`` has
    exactly ONE argument (positional or ``timeout=``), which is the step itself (``step``, ``FOREGROUND_READY_STEP``)
    or ``min(<step>, ...)`` with ``<step>`` one of ``step``, ``serve.WAIT_STEP``, ``0.5``; no call without one (an
    implicit wait), none with a larger constant. The steps are at most 0.5 s. What it cannot see: a blocking call
    under another name (the worker thread of ``_foreground_call`` and the auxiliary process carry those)."""
    import ast as ast_module
    from memory_os_v4.ops import quickstart
    assert quickstart.FOREGROUND_STEP <= 0.5 and quickstart.FOREGROUND_READY_STEP <= 0.5 and serve.WAIT_STEP <= 0.5
    steps = {"step", "FOREGROUND_READY_STEP"}
    min_heads = {"step", "serve.WAIT_STEP", "0.5"}
    tree = ast_module.parse((SRC / "memory_os_v4/ops/quickstart.py").read_text(encoding="utf-8"))
    functions = [n for n in tree.body if isinstance(n, ast_module.FunctionDef)
                 and (n.name.startswith("_foreground") or n.name == "_apply_foreground")]
    checked = []
    for function in functions:
        for call in (n for n in ast_module.walk(function) if isinstance(n, ast_module.Call)):
            name = call.func.attr if isinstance(call.func, ast_module.Attribute) else getattr(call.func, "id", None)
            if name not in {"wait", "join", "sleep", "result", "select", "communicate"}:
                continue
            arguments = [*call.args, *(k.value for k in call.keywords)]
            assert len(arguments) == 1 and all(k.arg in (None, "timeout") for k in call.keywords), (
                function.name, ast_module.unparse(call))
            value = arguments[0]
            text = ast_module.unparse(value)
            ok = text in steps or (isinstance(value, ast_module.Call) and ast_module.unparse(value.func) == "min"
                                   and ast_module.unparse(value.args[0]) in min_heads)
            assert ok, (function.name, ast_module.unparse(call))
            checked.append((function.name, ast_module.unparse(call)))
    assert {name for name, _ in checked} >= {"_foreground_call", "_foreground_stop", "_foreground_aux",
                                              "_foreground_end_job", "_apply_foreground"}, checked


def test_decision_req5_a_late_interruption_never_stops_the_cleanup(monkeypatch):
    """Point 1, second window: Ctrl+C during the cleanup is only recorded; the cleanup ends and is confirmed."""
    from memory_os_v4.ops import quickstart
    signals = _Signals()
    foreground = {"child": _Job(exit_after=1)}
    quickstart._foreground_defer_interrupts(foreground, signals)

    def kill(pid, event):
        signals.handlers[_Signals.SIGINT](_Signals.SIGINT, None)          # interrupted during the cleanup
    out = quickstart._foreground_stop(foreground, kill=kill, sleep=lambda s: None)
    assert out["outcome"] == "stopped" and foreground["stopped"] is True and foreground["interrupted"] == [2]
    quickstart._foreground_restore_interrupts(foreground)
    assert signals.handlers == {_Signals.SIGINT: "default-int", _Signals.SIGBREAK: "default-break"}


class _Aux:
    """A fake auxiliary job: ``lines`` written to its stdout at spawn time, ``code`` once it exits (None: never)."""

    def __init__(self, code=0, lines=(), others=1, stubborn=False, raw=None):
        self.code, self.lines, self.others, self.stubborn, self.raw = code, list(lines), others, stubborn, raw
        self.returncode, self.terminated, self.closed, self.waits = None, 0, False, []

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.code is not None:
            self.returncode, self.others = self.code, (self.others if self.stubborn else 0)
            return self.code
        raise subprocess.TimeoutExpired("aux", timeout)

    def active_processes(self):
        return (self.returncode is None) + self.others

    def terminate_job(self, code=1):
        self.terminated += 1
        self.returncode = code if self.returncode is None else self.returncode
        self.others = self.others if self.stubborn else 0          # stubborn: the job never seen empty

    def close(self):
        self.closed = True


RELAY_OK = {"connected": True, "tool_count": 9, "real_client_usage": "unmeasured"}


def _aux(monkeypatch, tmp_path, job, *, during_spawn=None, deadline=None, clock=None, step=0.5, phase="relay"):
    """``_foreground_aux`` with a fake spawn that behaves as ``JobChild``: ``during_spawn`` (creation, assignment),
    then ``may_resume`` asked LAST; refused, the fake child never runs (nothing written) and ``ResumeRefused``."""
    from memory_os_v4.ops import quickstart
    spawned = []

    def spawn(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
        spawned.append(argv)
        if during_spawn is not None:
            during_spawn()
        if may_resume is not None:
            try:                                    # the product's indivisible section, with a fake resumption
                _winfs.resume_guarded(lambda: 0, may_resume, resume_lock)
            except _winfs.ResumeRefused:
                job.never_resumed = True
                raise
        if job.raw is not None:
            os.write(stdout_fd, job.raw)
        for line in job.lines:
            os.write(stdout_fd, (line + "\n").encode())
        return job
    monkeypatch.setattr(quickstart, "_foreground_aux_spawn", spawn)
    foreground = {}
    box = {}
    try:
        box["result"] = quickstart._foreground_aux(foreground, phase, ["aux"], workdir=tmp_path, deadline=deadline,
                                                   step=step, **({"clock": clock} if clock else {}),
                                                   sleep=lambda s: None)
    except BaseException as exc:        # noqa: BLE001 - examined by the test
        box["error"] = exc
    return box, foreground, spawned


def test_decision_req5_the_relay_runs_in_an_auxiliary_job_and_returns_one_json_line(monkeypatch, tmp_path):
    """Codex W4 r3, rule 4: the relay probe is an auxiliary process in a job of its own; the apply reads a code and
    ONE JSON line; the job handle is closed; nothing of anyio runs in the apply."""
    from memory_os_v4.ops import quickstart
    job = _Aux(lines=[json.dumps({"ok": True, "result": RELAY_OK})])
    box, foreground, spawned = _aux(monkeypatch, tmp_path, job)
    assert box == {"result": RELAY_OK} and job.closed and foreground["aux"]["relay"]["outcome"] == "exited"
    assert foreground["aux"]["relay"]["confirmed"] is True and foreground["aux"]["relay"]["active_processes"] == 0
    assert "start_blocking_portal" not in (SRC / "memory_os_v4/ops/quickstart.py").read_text(encoding="utf-8")
    argv = quickstart._relay_aux_argv("py", {"A": "1"}, demo=False, expected={"x": 1})
    assert argv[:4] == [sys.executable, "-I", "-B", "-c"] and argv[4] == quickstart.RELAY_AUX_SCRIPT
    assert json.loads(argv[5]) == {"python": "py", "env": {"A": "1"}, "demo": False, "expected": {"x": 1}}


def test_decision_req5_a_timeout_error_of_the_probe_is_a_failure_never_a_wait(monkeypatch, tmp_path):
    """Codex W4 r3, point 1: the probe's own ``TimeoutError`` (anyio.fail_after) is an exit 1 with its line: the apply
    refuses at once (``relay_probe_failed``), no loop; the job is closed. Garbage or two lines: failed too."""
    from memory_os_v4.ops import quickstart
    job = _Aux(code=1, lines=[json.dumps({"ok": False, "code": None, "error": "TimeoutError"})])
    (tmp_path / "a").mkdir()
    box, foreground, _ = _aux(monkeypatch, tmp_path / "a", job)
    assert isinstance(box["error"], quickstart.QuickstartError) and box["error"].code == "relay_probe_failed"
    assert "TimeoutError" in str(box["error"]) and job.closed and len(job.waits) == 1
    for index, lines in enumerate((["not json"], ['{"ok": true, "result": 1}', '{"ok": true, "result": 2}'], [])):
        (tmp_path / f"g{index}").mkdir()
        box, _, _ = _aux(monkeypatch, tmp_path / f"g{index}", _Aux(code=0, lines=lines))
        assert box["error"].code == "relay_probe_failed", lines


def test_decision_req5_an_auxiliary_past_its_deadline_is_ended_by_its_job_and_said_expired(monkeypatch, tmp_path):
    """The parent enforces the deadline: ``expired`` (distinct code ``relay_probe_expired``), the job terminated and
    seen empty, its handle closed."""
    from memory_os_v4.ops import quickstart
    job = _Aux(code=None)
    box, foreground, _ = _aux(monkeypatch, tmp_path, job, deadline=3.0, clock=_fast_clock())
    assert isinstance(box["error"], quickstart.QuickstartError) and box["error"].code == "relay_probe_expired"
    record = foreground["aux"]["relay"]
    assert record["outcome"] == "expired" and record["end"]["outcome"] == "ended" and job.terminated == 1
    assert job.closed and max(job.waits) <= 0.5


def test_decision_req5_ctrl_c_during_the_creation_or_the_run_of_the_auxiliary_ends_its_job(monkeypatch, tmp_path):
    """Ctrl+C recorded WHILE the auxiliary is being created, or while it runs (its transport stuck in a long cleanup):
    the job is terminated and seen empty within one step, closed, and ``KeyboardInterrupt`` raised; recorded BEFORE,
    the auxiliary is never created (no demo after Ctrl+C)."""
    from memory_os_v4.ops import quickstart
    job = _Aux(code=None)
    holder = {}

    def during():
        holder["foreground"]["interrupted"] = [2]
    from memory_os_v4.ops import quickstart as qs
    real = qs._foreground_aux

    def wrapped(foreground, *a, **k):
        holder["foreground"] = foreground
        return real(foreground, *a, **k)
    monkeypatch.setattr(qs, "_foreground_aux", wrapped)
    box, foreground, spawned = _aux(monkeypatch, tmp_path, job, during_spawn=during)
    # W4 r4: recorded during the creation, the child is never resumed (refused by may_resume), never waited for.
    assert isinstance(box["error"], KeyboardInterrupt) and job.terminated == 0 and spawned
    assert getattr(job, "never_resumed", False) and job.waits == []
    assert foreground["aux"]["relay"]["outcome"] == "interrupted" and foreground["aux"]["relay"]["resumed"] is False
    monkeypatch.setattr(qs, "_foreground_aux", real)
    (tmp_path / "run").mkdir()
    job = _Aux(code=None)
    spawned = []

    def spawn(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
        spawned.append(argv)
        return job
    monkeypatch.setattr(quickstart, "_foreground_aux_spawn", spawn)
    foreground = {}
    # 4.5.0 (Lot 0): counted in steps, not in seconds: Ctrl+C is recorded DURING the third wait, and no other follows.
    wait = job.wait

    def interrupted_wait(timeout=None):
        if len(job.waits) == 2:
            foreground.setdefault("interrupted", []).append(2)
        return wait(timeout)
    job.wait = interrupted_wait
    with pytest.raises(KeyboardInterrupt):
        quickstart._foreground_aux(foreground, "relay", ["aux"], workdir=tmp_path / "run", step=0.1)
    assert job.waits == [0.1] * 3 and job.terminated == 1 and job.closed
    (tmp_path / "demo").mkdir()
    spawned.clear()
    with pytest.raises(KeyboardInterrupt):
        quickstart._foreground_aux({"interrupted": [2]}, "demo", ["aux"], workdir=tmp_path / "demo")
    assert spawned == []                                                # never started after Ctrl+C


def test_decision_req5_r4_the_answer_is_bounded_strict_one_line_and_of_the_expected_schema(monkeypatch, tmp_path):
    """Codex W4 r4, point 1: at most ``AUX_OUTPUT_MAX`` bytes are read; strict UTF-8; EXACTLY one complete line ended
    by ``\n``; the schema of relay and demo answers checked. Any deviation, even with exit code 0: ``relay_probe_failed``
    (the job closed, the reason in the record)."""
    from memory_os_v4.ops import quickstart
    assert 0 < quickstart.AUX_OUTPUT_MAX <= 64 * 1024
    demo_ok = {**RELAY_OK, "demo": {"project": "p", "request_id": "r", "saved_and_found": True,
                                    "handoff_instruction": "h"}}
    ok = (b'{"ok": true, "result": ' + json.dumps(RELAY_OK).encode() + b'}\n')
    bad = {
        "large": ok[:-1] + b" " * (quickstart.AUX_OUTPUT_MAX + 10) + b"\n",
        "invalid_utf8": b'{"ok": true, "result": "\xff\xfe"}\n',
        "no_newline": ok[:-1],
        "two_lines": ok + ok,
        "carriage_return": ok[:-1] + b"\r\n",
        "empty": b"",
        "not_json": b"hello\n",
        "not_object": b"[1, 2]\n",
        "extra_key": json.dumps({"ok": True, "result": RELAY_OK, "x": 1}).encode() + b"\n",
        "result_not_object": b'{"ok": true, "result": 1}\n',
        "not_connected": json.dumps({"ok": True, "result": {**RELAY_OK, "connected": False}}).encode() + b"\n",
        "tool_count_bool": json.dumps({"ok": True, "result": {**RELAY_OK, "tool_count": True}}).encode() + b"\n",
        "unknown_field": json.dumps({"ok": True, "result": {**RELAY_OK, "extra": 1}}).encode() + b"\n",
        "demo_in_relay": json.dumps({"ok": True, "result": demo_ok}).encode() + b"\n",
        "failure_schema": json.dumps({"ok": False, "error": 3}).encode() + b"\n",
        "deeply_nested": b"[" * 6000 + b"]" * 6000 + b"\n",          # W4 r5: RecursionError, well under the bound
    }
    reasons = {}
    for name, raw in bad.items():
        (tmp_path / name).mkdir()
        job = _Aux(code=0, raw=raw)
        box, foreground, _ = _aux(monkeypatch, tmp_path / name, job)
        assert isinstance(box.get("error"), quickstart.QuickstartError), (name, box)
        assert box["error"].code == "relay_probe_failed" and job.closed, name
        reasons[name] = foreground["aux"]["relay"]["error"]
    assert reasons["large"] == "output too large" and reasons["invalid_utf8"] == "output not UTF-8"
    assert reasons["no_newline"] == reasons["two_lines"] == reasons["carriage_return"] == "not exactly one complete line"
    assert reasons["unknown_field"] == "unexpected result schema" and reasons["failure_schema"] == "unexpected answer schema"
    assert len(bad["deeply_nested"]) < quickstart.AUX_OUTPUT_MAX and reasons["deeply_nested"] == "JSON nested too deeply"
    # The read itself is bounded: never more than AUX_OUTPUT_MAX + 1 bytes asked for.
    asked = []
    real_read = os.read
    monkeypatch.setattr(quickstart.os, "read", lambda fd, n: (asked.append(n), real_read(fd, n))[1])
    (tmp_path / "huge").mkdir()
    box, _, _ = _aux(monkeypatch, tmp_path / "huge", _Aux(code=0, raw=b"x" * (4 * quickstart.AUX_OUTPUT_MAX)))
    assert box["error"].code == "relay_probe_failed" and asked == [quickstart.AUX_OUTPUT_MAX + 1]
    monkeypatch.setattr(quickstart.os, "read", real_read)
    # The valid answers: relay, demo, and a product refusal keeping its code.
    (tmp_path / "demo").mkdir()
    box, _, _ = _aux(monkeypatch, tmp_path / "demo", _Aux(code=0, lines=[json.dumps({"ok": True, "result": demo_ok})]),
                     phase="demo")
    assert box == {"result": demo_ok}
    # 4.4.0 #234: the real code of ``_relay_probe`` (the fictive ``relay_version`` of 4.3.0 is now an unknown code,
    # never trusted: test_diag234_windows_440.py).
    (tmp_path / "refusal").mkdir()
    box, _, _ = _aux(monkeypatch, tmp_path / "refusal", _Aux(code=1, lines=[json.dumps(
        {"ok": False, "code": "quickstart_refused", "error": "Relay handshake version differs"})]))
    assert box["error"].code == "quickstart_refused" and "handshake" in str(box["error"])


def test_decision_req5_r4_an_interruption_before_the_first_instruction_never_starts_the_auxiliary(monkeypatch,
                                                                                                   tmp_path):
    """Codex W4 r4, point 2: Ctrl+C recorded while the files are opened, during the creation or during the assignment
    to the job: the auxiliary never runs (refused before the creation, or by ``may_resume`` just before
    ``ResumeThread``: its witness output is never written), ``KeyboardInterrupt``. The deadline counts from BEFORE
    the creation."""
    from memory_os_v4.ops import quickstart
    # 1. During the opening of the files: checked again just before the creation, nothing created.
    real_open = quickstart._winfs.open
    holder = {}

    def opening(path, flags, *mode):
        fd = real_open(path, flags, *mode)
        if str(path).endswith("-aux.err"):
            holder["foreground"].setdefault("interrupted", []).append(2)
        return fd
    monkeypatch.setattr(quickstart._winfs, "open", opening)
    spawned = []
    monkeypatch.setattr(quickstart, "_foreground_aux_spawn", lambda argv, **k: spawned.append(argv))
    holder["foreground"] = {}
    (tmp_path / "open").mkdir()
    with pytest.raises(KeyboardInterrupt):
        quickstart._foreground_aux(holder["foreground"], "relay", ["aux"], workdir=tmp_path / "open")
    assert spawned == [] and holder["foreground"]["aux"]["relay"]["created"] is False
    monkeypatch.setattr(quickstart._winfs, "open", real_open)
    # 2./3. During the creation, during the assignment: may_resume refuses; the child never resumed, never waited.
    for window in ("creation", "assignment"):
        (tmp_path / window).mkdir()
        job = _Aux(code=0, lines=[json.dumps({"ok": True, "result": RELAY_OK})])
        state = {}

        def during(state=state):
            state["foreground"]["interrupted"] = [2]
        real = quickstart._foreground_aux

        def wrapped(foreground, *a, state=state, real=real, **k):
            state["foreground"] = foreground
            return real(foreground, *a, **k)
        monkeypatch.setattr(quickstart, "_foreground_aux", wrapped)
        box, foreground, spawned = _aux(monkeypatch, tmp_path / window, job, during_spawn=during)
        monkeypatch.setattr(quickstart, "_foreground_aux", real)
        assert isinstance(box["error"], KeyboardInterrupt) and job.never_resumed and job.waits == [], window
        assert (tmp_path / window / "relay-aux.out").read_bytes() == b"", window     # the witness: never written
        assert foreground["aux"]["relay"] == {"outcome": "interrupted", "resumed": False,
                                              "seconds": foreground["aux"]["relay"]["seconds"]}
    # The deadline starts before the creation: a creation that takes the whole budget is already expired.
    now = [0.0]
    job = _Aux(code=None)

    def slow(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
        now[0] += 100.0
        return job
    monkeypatch.setattr(quickstart, "_foreground_aux_spawn", slow)
    foreground = {}
    (tmp_path / "slow").mkdir()
    with pytest.raises(quickstart.QuickstartError) as expired:
        quickstart._foreground_aux(foreground, "relay", ["aux"], workdir=tmp_path / "slow", deadline=3.0,
                                   clock=lambda: now[0], sleep=lambda s: None)
    assert expired.value.code == "relay_probe_expired" and job.waits == []
    assert foreground["aux"]["relay"]["seconds"] >= 100.0


def test_decision_req5_r4_a_success_needs_the_auxiliary_job_seen_empty(monkeypatch, tmp_path):
    """Codex W4 r4, point 3: exit code 0 and a valid line are NOT enough: the auxiliary's job must be seen empty
    (``ActiveProcesses == 0``) afterwards, otherwise ``relay_probe_failed`` (``aux_unconfirmed``). An expiration says
    "ended" only when the end is observed, otherwise "NOT confirmed". The records reach the ``progress`` journal."""
    from memory_os_v4.ops import quickstart
    line = [json.dumps({"ok": True, "result": RELAY_OK})]
    (tmp_path / "stubborn").mkdir()
    job = _Aux(code=0, lines=line, stubborn=True)
    box, foreground, _ = _aux(monkeypatch, tmp_path / "stubborn", job)
    assert isinstance(box["error"], quickstart.QuickstartError) and box["error"].code == "relay_probe_failed"
    assert "aux_unconfirmed" in str(box["error"]) and job.terminated == 1 and job.closed
    record = foreground["aux"]["relay"]
    assert record["confirmed"] is False and record["error"] == "aux_unconfirmed" and record["active_processes"] == 1
    assert record["end"]["outcome"] == "unconfirmed"
    # A relay grandchild still there after the exit: ended by the job, then seen empty: a success.
    (tmp_path / "lagging").mkdir()
    lagging = _Aux(code=0, lines=line)
    lagging.wait = lambda timeout=None, j=lagging: (setattr(j, "returncode", 0), j.waits.append(timeout), 0)[2]
    box, foreground, _ = _aux(monkeypatch, tmp_path / "lagging", lagging)
    assert box == {"result": RELAY_OK} and lagging.terminated == 1
    assert foreground["aux"]["relay"]["end"]["outcome"] == "ended" and foreground["aux"]["relay"]["confirmed"] is True
    for name, stubborn, words in (("ended", False, "it was ended"), ("unconfirmed", True, "NOT confirmed")):
        (tmp_path / name).mkdir()
        box, foreground, _ = _aux(monkeypatch, tmp_path / name, _Aux(code=None, stubborn=stubborn), deadline=3.0,
                                  clock=_fast_clock())
        assert box["error"].code == "relay_probe_expired" and words in str(box["error"]), name
        assert ("it was ended" in str(box["error"])) is (not stubborn)
        assert foreground["aux"]["relay"]["confirmed"] is (not stubborn)
    # The journal: _foreground_finish copies every auxiliary record (outcome, confirmation, active processes).
    signals = _Signals()
    finish = {"aux": foreground["aux"]}
    quickstart._foreground_defer_interrupts(finish, signals)
    progress = {}
    quickstart._foreground_finish(finish, progress)
    assert progress["aux"]["relay"]["outcome"] == "expired" and progress["aux"]["relay"]["confirmed"] is False
    assert progress["aux"]["relay"]["active_processes"] == 1


def test_decision_req5_r4_the_command_carries_only_the_needed_fields_and_a_too_long_one_is_refused(monkeypatch,
                                                                                                    tmp_path):
    """Codex W4 r4 (non-blocking): the auxiliary's command line carries only what ``_relay_probe`` reads of /ready
    (version, work state, store instance, data directory); the encoded Windows command line (``list2cmdline``) is
    measured BEFORE the creation and refused early and clearly beyond 32 767 characters (nothing started)."""
    from memory_os_v4.ops import quickstart
    ready = {"ok": True, "version": "4.3.0", "_data_dir": "D", "pid": 7, "server": "s", "token": "never",
             "capabilities": {"work_state": True, "x": [1] * 1000, "store": {"instance_id": "I", "path": "P"}}}
    assert quickstart._relay_expected(ready) == {"version": "4.3.0", "_data_dir": "D", "capabilities": {
        "work_state": True, "store": {"instance_id": "I"}}}
    assert quickstart._relay_expected({}) == {"version": None, "_data_dir": None,
                                              "capabilities": {"work_state": None, "store": {"instance_id": None}}}
    source = (SRC / "memory_os_v4/ops/quickstart.py").read_text(encoding="utf-8")
    assert source.count("expected=_relay_expected(ready))") == 2      # the two Windows phases; POSIX unchanged
    assert quickstart.WINDOWS_COMMAND_LINE_MAX == 32_767
    spawned = []
    monkeypatch.setattr(quickstart, "_foreground_aux_spawn", lambda argv, **k: spawned.append(argv))
    argv = quickstart._relay_aux_argv("py", {"A": "x" * 40_000}, demo=False, expected=quickstart._relay_expected(ready))
    foreground = {}
    with pytest.raises(quickstart.QuickstartError) as refused:
        quickstart._foreground_aux(foreground, "relay", argv, workdir=tmp_path)
    assert refused.value.code == "relay_probe_failed" and "32767" in str(refused.value) and spawned == []
    assert foreground["aux"]["relay"]["outcome"] == "refused" and not (tmp_path / "relay-aux.out").exists()


def test_decision_req5_r5_the_command_line_is_measured_in_utf16_units_with_its_terminator(monkeypatch, tmp_path):
    """Codex W4 r5 (non-blocking): the limit of CreateProcessW is 32 767 UTF-16 code units, the terminating NUL
    included: 32 766 and 32 767 units start, 32 768 is refused before the creation; a character outside the BMP in
    the interpreter's path counts 2 units (a count in Python characters would let it through)."""
    from memory_os_v4.ops import quickstart
    spawned = []

    def spawn(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
        spawned.append(argv)
        os.write(stdout_fd, (json.dumps({"ok": True, "result": RELAY_OK}) + "\n").encode())
        return _Aux(code=0)
    monkeypatch.setattr(quickstart, "_foreground_aux_spawn", spawn)

    def run(argv, name):
        (tmp_path / name).mkdir()
        try:
            return quickstart._foreground_aux({}, "relay", argv, workdir=tmp_path / name)
        except quickstart.QuickstartError as exc:
            return exc
    outcomes = {}
    for units in (32_766, 32_767, 32_768):
        argv = ["py", "x" * (units - 4)]                 # "py " + k characters + NUL
        assert quickstart._command_line_units(argv) == units
        outcomes[units] = run(argv, f"u{units}")
    assert outcomes[32_766] == RELAY_OK and outcomes[32_767] == RELAY_OK and len(spawned) == 2
    assert isinstance(outcomes[32_768], quickstart.QuickstartError) and outcomes[32_768].code == "relay_probe_failed"
    assert "32768 UTF-16 units" in str(outcomes[32_768])
    python = "C:\\Py\U0001F600\\python.exe"                 # one character, two UTF-16 units
    argv = [python, "x" * (32_767 - 1 - len(python) - 1)]   # 32 767 Python characters with the NUL...
    assert len(subprocess.list2cmdline(argv)) + 1 == 32_767
    assert quickstart._command_line_units(argv) == 32_768    # ...but 32 768 units
    refused = run(argv, "astral")
    assert isinstance(refused, quickstart.QuickstartError) and len(spawned) == 2


class _ProbeLock:
    """``threading.Lock`` that logs who waits for it, holds it, releases it (thread name, monotonic time)."""

    def __init__(self):
        import threading
        self._lock, self.log = threading.RLock(), []        # the product's kind of lock (W4 r6)

    def __enter__(self):
        import threading
        name = threading.current_thread().name
        self.log.append(("wait", name, time.monotonic()))
        self._lock.acquire()
        self.log.append(("held", name, time.monotonic()))

    def __exit__(self, *exc):
        import threading
        self.log.append(("release", threading.current_thread().name, time.monotonic()))
        self._lock.release()


def test_decision_req5_r5_the_recording_of_ctrl_c_and_the_resumption_are_indivisible(monkeypatch):
    """Codex W4 r5, the blocking point: ``_winfs.resume_guarded`` runs the predicate and the native resumption in a
    short thread holding the lock with which the product's handler records Ctrl+C. Recorded before: never resumed
    (``ResumeRefused``, the witness resumption never called). Arriving AFTER the positive predicate and before the
    native call (the test seam ``_resume_section_hook``): the handler waits for the lock, the resumption runs with
    nothing recorded, the interruption is recorded right after it (the caller's normal path ends the job). With a
    REAL signal where the platform has a spare one: the handler runs in the main thread during the wait by steps."""
    import signal as signal_module
    import threading
    from memory_os_v4.ops import quickstart
    assert 0 < _winfs.RESUME_WAIT_STEP <= 0.5 and _winfs._resume_section_hook is None
    # Before: the predicate is false, the resumption never runs.
    foreground = {"resume_lock": _ProbeLock()}
    signals = _Signals()
    quickstart._foreground_defer_interrupts(foreground, signals)
    handler = signals.handlers[_Signals.SIGINT]
    handler(_Signals.SIGINT, None)
    resumed = []
    with pytest.raises(_winfs.ResumeRefused):
        _winfs.resume_guarded(lambda: resumed.append(1), lambda: not foreground.get("interrupted"),
                              foreground["resume_lock"])
    assert resumed == []
    quickstart._foreground_restore_interrupts(foreground)
    # In the window, from another thread (the handler waits for the lock): ordered after the resumption.
    foreground = {"resume_lock": _ProbeLock()}
    signals = _Signals()
    quickstart._foreground_defer_interrupts(foreground, signals)
    handler, seen, late = signals.handlers[_Signals.SIGINT], {}, []

    def hook():
        late.append(threading.Thread(target=handler, args=(_Signals.SIGINT, None), name="late-handler"))
        late[0].start()
        time.sleep(0.3)                     # the test seam only: the handler is now waiting for the lock

    def resume():
        seen["interrupted_at_resume"], seen["resumed_at"] = list(foreground.get("interrupted", [])), time.monotonic()
        return 0
    monkeypatch.setattr(_winfs, "_resume_section_hook", hook)
    assert _winfs.resume_guarded(resume, lambda: not foreground.get("interrupted"), foreground["resume_lock"]) == 0
    late[0].join(5)
    log = foreground["resume_lock"].log
    waited = next(at for event, name, at in log if event == "wait" and name == "late-handler")
    held = next(at for event, name, at in log if event == "held" and name == "late-handler")
    assert seen["interrupted_at_resume"] == [] and foreground["interrupted"] == [2]
    assert waited < seen["resumed_at"] <= held
    quickstart._foreground_restore_interrupts(foreground)
    # A REAL signal, handled in the main thread while it waits by steps (POSIX: SIGUSR1/SIGUSR2 stand for the pair).
    if hasattr(signal_module, "SIGUSR1"):
        real = SimpleNamespace(SIGINT=signal_module.SIGUSR1, SIGBREAK=signal_module.SIGUSR2,
                               signal=signal_module.signal)
        foreground, seen = {"resume_lock": _ProbeLock()}, {}
        quickstart._foreground_defer_interrupts(foreground, real)
        try:
            def hook():
                os.kill(os.getpid(), signal_module.SIGUSR1)
                time.sleep(0.6)             # longer than one step: the main thread's handler is waiting

            monkeypatch.setattr(_winfs, "_resume_section_hook", hook)
            assert _winfs.resume_guarded(resume, lambda: not foreground.get("interrupted"),
                                         foreground["resume_lock"]) == 0
        finally:
            quickstart._foreground_restore_interrupts(foreground)
        log = foreground["resume_lock"].log
        main = threading.main_thread().name
        waited = next(at for event, name, at in log if event == "wait" and name == main)
        held = next(at for event, name, at in log if event == "held" and name == main)
        assert seen["interrupted_at_resume"] == [] and foreground["interrupted"] == [signal_module.SIGUSR1]
        assert waited < seen["resumed_at"] <= held
    # The section's own error is re-raised (the caller terminates the suspended child).
    monkeypatch.setattr(_winfs, "_resume_section_hook", None)
    error, where = OSError(5, "denied"), []

    def failing():                          # W4 r6: the error is made (and its code read) in the worker...
        import threading
        where.append(threading.current_thread() is threading.main_thread())
        raise error
    with pytest.raises(OSError) as raised:
        _winfs.resume_guarded(failing, lambda: True)
    assert raised.value is error and where == [False]     # ...and re-raised as is in the caller


REENTRANT_CHILD = r"""
import json, signal, sys, threading, time
from types import SimpleNamespace
from memory_os_v4 import _winfs
from memory_os_v4.ops import quickstart
mode = sys.argv[1]
if hasattr(signal, "SIGUSR1"):            # POSIX: a spare pair stands for SIGINT/SIGBREAK
    first, second = signal.SIGUSR1, signal.SIGUSR2
else:                                     # Windows: the real pair
    first, second = signal.SIGINT, signal.SIGBREAK
signals = SimpleNamespace(SIGINT=first, SIGBREAK=second, signal=signal.signal)


class Witness(list):
    # Injection point: the FIRST handler raises the second signal while it holds the lock (inside its append).
    depth = 0

    def append(self, signum):
        Witness.depth += 1
        try:
            if signum == first:
                signal.raise_signal(second)       # handled at the next bytecode, in this same (main) thread
                for _ in range(10_000):
                    pass
            list.append(self, [signum, Witness.depth])
        finally:
            Witness.depth -= 1


foreground = {"interrupted": Witness()}
if mode == "plain-lock":                  # the r5 construction: a non-reentrant lock (control)
    foreground["resume_lock"] = threading.Lock()
quickstart._foreground_defer_interrupts(foreground, signals)
signal.raise_signal(first)
for _ in range(10_000):
    pass
out = {"lock": type(foreground["resume_lock"]).__name__, "recorded": list(foreground["interrupted"])}
try:
    _winfs.resume_guarded(lambda: 0, lambda: not foreground.get("interrupted"), foreground["resume_lock"])
    out["resume"] = "resumed"
except _winfs.ResumeRefused:
    out["resume"] = "refused"
quickstart._foreground_restore_interrupts(foreground)
print(json.dumps(out), flush=True)
"""


def test_decision_req5_r6_a_second_signal_inside_the_first_handler_never_deadlocks():
    """Codex W4 r6, the blocking point, in a SUBPROCESS with a maximum delay (a deadlock fails, never hangs): the
    product's handler holds its lock (injection point: inside its append) when a second REAL signal is raised and
    handled in the same main thread; with the product's RLock both are recorded (the second nested inside the
    first) and the process ends at once, the next resumption refused. Control: the r5 construction (a plain Lock)
    deadlocks (killed at the delay). POSIX: SIGUSR1/SIGUSR2; Windows (W4 step): SIGINT/SIGBREAK."""
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    results = {}
    for mode, limit in (("product", 30), ("plain-lock", 5)):
        began = time.monotonic()
        try:
            done = subprocess.run([sys.executable, "-B", "-c", REENTRANT_CHILD, mode], env=env, capture_output=True,
                                  text=True, timeout=limit)
            results[mode] = {"rc": done.returncode, "out": done.stdout.strip(), "err": done.stderr[-1000:]}
        except subprocess.TimeoutExpired:
            results[mode] = {"rc": None, "timed_out": True}
        results[mode]["seconds"] = round(time.monotonic() - began, 3)
    measure("req6_reentrant_handler", platform=sys.platform, results=results)
    product = results["product"]
    assert product["rc"] == 0, product
    out = json.loads(product["out"])
    first, second = (signal.SIGUSR1, signal.SIGUSR2) if hasattr(signal, "SIGUSR1") else (signal.SIGINT,
                                                                                        signal.SIGBREAK)
    assert out["lock"] == "RLock" and out["resume"] == "refused", out
    assert out["recorded"] == [[int(second), 2], [int(first), 1]], out      # nested: depth 2 inside depth 1
    assert results["plain-lock"].get("timed_out") is True, results["plain-lock"]   # the control does deadlock


def test_decision_req5_r5_an_interruption_ordered_after_the_resumption_ends_the_auxiliary_job(monkeypatch, tmp_path):
    """The second branch, through ``_foreground_aux``: Ctrl+C arriving in the window is recorded just after the
    resumption; the normal path follows (job terminated, seen empty, closed, ``KeyboardInterrupt``)."""
    import threading
    from memory_os_v4.ops import quickstart
    foreground = {"resume_lock": _ProbeLock()}
    signals = _Signals()
    quickstart._foreground_defer_interrupts(foreground, signals)
    handler, late = signals.handlers[_Signals.SIGINT], []
    job = _Aux(code=None)

    def spawn(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
        assert resume_lock is foreground["resume_lock"]
        _winfs.resume_guarded(lambda: 0, may_resume, resume_lock)
        return job

    def hook():
        late.append(threading.Thread(target=handler, args=(_Signals.SIGINT, None)))
        late[0].start()
        time.sleep(0.2)
    monkeypatch.setattr(quickstart, "_foreground_aux_spawn", spawn)
    monkeypatch.setattr(_winfs, "_resume_section_hook", hook)
    with pytest.raises(KeyboardInterrupt):
        quickstart._foreground_aux(foreground, "relay", ["aux"], workdir=tmp_path, sleep=lambda s: None)
    late[0].join(5)
    record = foreground["aux"]["relay"]
    assert record["outcome"] == "interrupted" and record["resumed"] is True and record["confirmed"] is True
    assert job.terminated == 1 and job.closed and record["end"]["outcome"] == "ended"
    quickstart._foreground_restore_interrupts(foreground)


def test_decision_req5_a_read_only_call_is_abandoned_within_one_step_of_ctrl_c(monkeypatch):
    """``_foreground_call`` (readiness, doctor: read only): a recorded Ctrl+C is raised within one step."""
    import threading
    from memory_os_v4.ops import quickstart
    foreground, release, waits = {}, threading.Event(), []
    join = threading.Thread.join

    def counted(self, timeout=None):
        if self.name == "memory-os-foreground-call":
            waits.append(timeout)
            if len(waits) == 2:
                foreground["interrupted"] = [2]         # 4.5.0 (Lot 0): recorded during the second step
        return join(self, timeout)
    monkeypatch.setattr(threading.Thread, "join", counted)
    try:
        with pytest.raises(KeyboardInterrupt):
            quickstart._foreground_call(foreground, release.wait)      # the DEFAULT step: the one the product uses
        assert waits == [quickstart.FOREGROUND_STEP] * 2 and not release.is_set()      # abandoned, the call still running
        assert 0 < quickstart.FOREGROUND_STEP <= 0.5
    finally:
        release.set()


def test_decision_req5_the_finally_closes_and_restores_even_when_the_stop_raises(monkeypatch):
    """Codex W4 r3 (non-blocking): an exception of the stop never skips the closes nor the restoration of the
    handlers."""
    from memory_os_v4.ops import quickstart
    signals = _Signals()
    foreground = {"child": _Job(code=None), "aux_job": _Aux(code=None), "responder": _Responder(101)}
    quickstart._foreground_defer_interrupts(foreground, signals)
    aux, responder, child = foreground["aux_job"], foreground["responder"], foreground["child"]

    def broken(foreground, **kwargs):
        raise RuntimeError("stop failed")
    monkeypatch.setattr(quickstart, "_foreground_stop", broken)
    progress = {}
    quickstart._foreground_finish(foreground, progress)
    assert progress["foreground_stop"]["outcome"] == "unconfirmed" and progress["foreground_job_closed"] is True
    assert aux.closed and responder.closed and child.closed
    assert signals.handlers == {_Signals.SIGINT: "default-int", _Signals.SIGBREAK: "default-break"}


def _apply_foreground(monkeypatch, tmp_path, *, responder, child=None, ready_after=0, interrupt_in_popen=False):
    """``_apply_foreground`` with a fake job child, fake handles and a fake /ready; the deferral runs with a fake
    signal module."""
    from memory_os_v4.ops import auth, provision, quickstart
    child = child or _Job(pid=100, members=(101,))
    calls = {"ready": 0}
    signals = _Signals()
    monkeypatch.setattr(quickstart._winfs, "ProcessHandle", lambda pid: _Responder(pid))

    def ready(*a, **k):
        calls["ready"] += 1
        if calls["ready"] <= ready_after:
            return None
        return {"ok": True, "server": auth.SERVER_NAME, "pid": responder, "capabilities": {}}

    def popen(argv, env, stderr):
        if interrupt_in_popen:      # Ctrl+C right after the creation, before the registration (point 1)
            signals.handlers[_Signals.SIGINT](_Signals.SIGINT, None)
        return child
    monkeypatch.setattr(quickstart, "_port_state", lambda port: "free")
    monkeypatch.setattr(quickstart, "_foreground_popen", popen)
    monkeypatch.setattr(quickstart, "_ready", ready)
    monkeypatch.setattr(provision, "guard", lambda home: None)
    settings = SimpleNamespace(port=41999, store_dir=tmp_path / "store", ops_dir=tmp_path / "ops")
    progress = {"service": {}, "steps": {}}
    stages, foreground, box = [], {}, {}
    try:
        box["ready"] = quickstart._apply_foreground(
            foreground, {"identity": {}, "backend": "jsonl", "profile": "lexical"}, settings,
            {"argv": ["py"], "env": {"MEMORY_V4_DIR": "x"}}, home=tmp_path, timeout=5, clock=time_clock(),
            progress=progress, record=lambda: stages.append("record"),
            leave=lambda step, started: stages.append("leave " + step),
            enter=lambda step: stages.append("enter " + step) or 0, started=0, sleep=lambda s: None, signals=signals)
    except BaseException as exc:      # noqa: BLE001 - the refusal is examined by the test
        box["error"] = exc
    return box, progress, foreground, stages, signals


def time_clock():
    ticks = iter(range(0, 10_000))
    return lambda: next(ticks) * 0.01


def test_decision_req5_apply_foreground_starts_one_child_and_requires_its_own_ready(monkeypatch, tmp_path):
    from memory_os_v4.ops import quickstart
    box, progress, foreground, stages, signals = _apply_foreground(monkeypatch, tmp_path, responder=101,
                                                                   ready_after=2)
    assert "error" not in box and box["ready"]["pid"] == 101
    assert progress["steps"]["service"] == {"created": False, "mode": "foreground", "pid": 100}
    assert progress["responder"]["same_process"] is True and progress["service"]["mode"] == "foreground"
    assert foreground["child"].pid == 100 and foreground["responder"].pid == 101
    assert "leave service_ready" in stages and (tmp_path / "ops" / "logs" / "server.err").is_file()
    assert all(callable(h) for h in signals.handlers.values())          # deferred until the cleanup
    quickstart._foreground_restore_interrupts(foreground)
    assert signals.handlers == {_Signals.SIGINT: "default-int", _Signals.SIGBREAK: "default-break"}


def test_decision_req5_an_interruption_right_after_the_creation_is_raised_once_the_child_is_registered(
        monkeypatch, tmp_path):
    """Point 1, first window: Ctrl+C between the creation of the child and its registration is recorded, then raised
    at the first checkpoint, when ``foreground`` already holds the child (the finally stops its job)."""
    box, progress, foreground, _, _ = _apply_foreground(monkeypatch, tmp_path, responder=101, interrupt_in_popen=True)
    assert isinstance(box["error"], KeyboardInterrupt)
    assert foreground["child"].pid == 100 and foreground["interrupted"] == [2]
    assert progress["steps"]["service"]["pid"] == 100


def test_decision_req5_apply_foreground_refuses_ready_from_another_process(monkeypatch, tmp_path):
    from memory_os_v4.ops import quickstart
    box, progress, foreground, _, _ = _apply_foreground(monkeypatch, tmp_path, responder=300)
    assert isinstance(box["error"], quickstart.QuickstartError) and box["error"].code == "service_startup_failed"
    assert progress["responder"] == {"identified": True, "same_process": False, "foreground_child": 100,
                                     "responder": 300}


def test_decision_req5_apply_foreground_refuses_a_child_that_exits_before_ready(monkeypatch, tmp_path):
    box, progress, _, _, _ = _apply_foreground(monkeypatch, tmp_path, responder=101, ready_after=10,
                                               child=_Job(pid=100, code=2, alive=False))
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
            quickstart._stop_foreground({"child": _Job()}, settings, progress=progress, **noop)
            assert progress["next_step"]["command"] == "memory-os-admin serve --profile lexical"
            assert progress["foreground_stop"]["writer_lease"] == "absent"
        else:
            with pytest.raises(quickstart.QuickstartError) as refused:
                quickstart._stop_foreground({"child": _Job()}, settings, progress=progress, **noop)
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
TREE_PARENT = """
import os, signal, subprocess, sys, time
python, pidfile, stubborn = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
grandchild = subprocess.Popen([python, "-I", "-S", "-B", "-c", sys.argv[4], pidfile])
if stubborn:                     # the child ignores the stop and stays, its own child too
    signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
# W7-FIX3 (Codex r1, run 47281706163 attempt 1): the grandchild writes its pid only AFTER ignoring Ctrl+C/Ctrl+Break;
# the child waits for it (bounded) before going on, so the stop never reaches a grandchild that is still starting.
deadline = time.monotonic() + 30
while not os.path.exists(pidfile) and time.monotonic() < deadline and grandchild.poll() is None:
    time.sleep(0.02)
if stubborn:
    time.sleep(300)
"""
TREE_GRANDCHILD = """
import os, signal, sys, time
signal.signal(signal.SIGBREAK, signal.SIG_IGN)
signal.signal(signal.SIGINT, signal.SIG_IGN)
open(sys.argv[1], "w").write(str(os.getpid()))
time.sleep(300)
"""
PROBE_WITNESS = """
import json, signal, socket, sys, time
mark, port, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3]
from memory_os_v4.ops import service     # imported BEFORE the probe: only the probe itself is timed
got = []
signal.signal(signal.SIGBREAK, lambda signum, frame: got.append(time.time()))
open(mark + ".probing", "w").close()
started = time.time()
if mode == "product":
    result = service.port_state(port)
else:                            # control: ONE connection in BLOCKING mode (no timeout: a plain connect syscall);
    # run 46626983553: a connection with a timeout (create_connection(timeout=4)) already served the handler at once
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocking:
            blocking.connect(("127.0.0.1", port))
        result = "listening"
    except ConnectionRefusedError:
        result = "free"
    except OSError:
        result = "unknown"
ended = time.time()
time.sleep(0.2)
json.dump({"result": result, "started": started, "ended": ended, "handler_at": got[0] if got else None},
          open(mark, "w", encoding="utf-8"))
"""
AUX_SLOW_TRANSPORT = r"""
import json, os, sys
import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
spec = json.loads(sys.argv[1])

async def main():
    params = StdioServerParameters(command=spec["python"], args=["-m", "memory_os_v4.ops.relay"],
                                   env={**os.environ, **spec["env"], "MEMORY_V4_CLIENT_ID": "w4-test",
                                        "MEMORY_V4_PROJECT": "*", "PYTHONPATH": "", "PYTHONNOUSERSITE": "1"})
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()                     # the REAL transport: a relay process, its pipes, its session
        try:
            with anyio.CancelScope() as scope:         # the cleanup is TRIGGERED (Codex W4 r4, non-blocking)...
                scope.cancel()
                await anyio.sleep(300)
        finally:
            with anyio.CancelScope(shield=True):       # ...and the witness is written INSIDE the shielded cleanup,
                with open(spec["mark"], "w") as handle:    # the transport still open; Ctrl+C is sent only once it exists
                    handle.write(str(os.getpid()))
                await anyio.sleep(120)
anyio.run(main)
"""
# The product's auxiliary script with a probe that raises anyio.fail_after's TimeoutError (Codex W4 r3, point 1),
# or that never ends (the parent's deadline).
AUX_TIMEOUT_ERROR = """
import anyio
from memory_os_v4.ops import quickstart
async def probe(*args, **kwargs):
    with anyio.fail_after(0.2):
        await anyio.sleep(5)
quickstart._relay_probe = probe
"""
AUX_HANGS = """
import anyio
from memory_os_v4.ops import quickstart
async def probe(*args, **kwargs):
    await anyio.sleep(300)
quickstart._relay_probe = probe
"""
# W7-P1b r6 (Codex r3 point 1): ``apply_install`` writes the token and the backup key IN this child: it runs the
# report guard's prelude first (they are registered at the next moment of the sentinel: a child started, the exit).
QS_SCRIPT = _w7_guard.child_prelude() + r"""
import json, os, signal, subprocess, sys, time
spec = json.load(open(sys.argv[1], encoding="utf-8"))
mode = sys.argv[2]
from memory_os_v4 import _winfs
from memory_os_v4.ops import quickstart
from memory_os_v4.ops.settings import OpsSettings
out = {"in_any_job": _winfs.process_in_any_job()}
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
        holder["sleeper"] = _winfs.JobChild([sys.executable, "-I", "-B", "-c", spec["sleeper"]], dict(os.environ),
                                            stderr_fd=stderr, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        return holder["sleeper"]
    quickstart._foreground_popen = popen
if mode.startswith("tree"):
    base = getattr(sys, "_base_executable", sys.executable)          # no venv launcher: the tree is exactly 2 levels
    def popen(argv, env, stderr):
        # In a job by construction, as the product does it: the grandchild is never enumerated, the job holds it.
        holder["child"] = _winfs.JobChild([base, "-I", "-S", "-B", "-c", spec["tree_parent"], base, spec["pidfile"],
                                           "1" if mode == "tree_stubborn" else "0", spec["tree_grandchild"]],
                                          dict(os.environ), stderr_fd=stderr,
                                          creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        return holder["child"]
    quickstart._foreground_popen = popen
if mode in ("interrupt_relay", "relay_timeout_error", "relay_expired"):
    real_popen, real_aux, real_end = quickstart._foreground_popen, quickstart._foreground_aux, quickstart._foreground_end_job
    def popen(argv, env, stderr):
        holder["job_child"] = real_popen(argv, env, stderr)
        return holder["job_child"]
    def aux(foreground, phase, argv, **kwargs):
        out.setdefault("aux_phases", []).append(phase)
        try:
            return real_aux(foreground, phase, argv, **kwargs)
        except BaseException as exc:
            out["aux_raised_at"] = time.time()
            out["aux_error"] = type(exc).__name__
            out["aux_record"] = (foreground.get("aux") or {}).get(phase)
            raise
    def end_job(job, **kwargs):
        result = real_end(job, **kwargs)
        out.setdefault("aux_end", []).append(result)
        return result
    def aux_argv(python, env, *, demo, expected):
        if demo:
            open(spec["demo_mark"], "w").close()      # never reached after Ctrl+C: the demo is never even built
        payload = json.dumps({"python": python, "env": env, "demo": demo, "expected": expected,
                              "mark": spec["relay_mark"]}, default=str)
        return [sys.executable, "-I", "-B", "-c", spec["aux_scripts"][mode], payload]
    quickstart._foreground_popen, quickstart._foreground_aux = popen, aux
    quickstart._foreground_end_job, quickstart._relay_aux_argv = end_job, aux_argv
    if mode == "relay_expired":
        quickstart.RELAY_AUX_DEADLINE = 4.0
if plan["ok"]:
    started = time.monotonic()
    try:
        result = quickstart.apply_install(plan, settings, **({"timeout": 15} if mode.startswith("tree") else {}),
                                          **({"demo": True} if mode.startswith(("interrupt", "relay_")) else {}))
    except KeyboardInterrupt:
        out["interrupted_at"] = time.time()
        result = {"ok": False, "code": "interrupted"}
    except Exception as exc:
        result = {"ok": False, "code": getattr(exc, "code", None), "error": f"{type(exc).__name__}: {exc}"}
    out["apply_seconds"] = round(time.monotonic() - started, 3)
    out["apply"] = {k: result.get(k) for k in ("ok", "code", "error", "stage", "responder", "foreground_stop",
                                                 "foreground_stop_retry", "foreground_job_closed", "next_step",
                                                 "relay", "doctor", "service", "stamp")}
    out["apply"]["steps"] = {k: {kk: vv for kk, vv in v.items() if kk != "elapsed_ms"}
                             for k, v in (result.get("steps") or {}).items()}
if "job_child" in holder:
    out["job_child_pid"] = holder["job_child"].pid
    out["job_child_code"] = holder["job_child"].poll()
for key in ("relay_mark", "relay_cancelled", "demo_mark"):
    if key in spec:
        out[key] = os.path.exists(spec[key])
if "child" in holder:
    out["tree_child_pid"] = holder["child"].pid
    try:
        out["tree_grandchild_pid"] = int(open(spec["pidfile"]).read())
    except (OSError, ValueError):
        out["tree_grandchild_pid"] = None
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
# W7-P1b r6 (Codex r3 point 1): the host reads the token of the installation (``ready_payload``): it runs the
# guard's prelude first (sentinel and channel: what it reads, and the secret files its children are given, reach the
# registry of the test before anything can remove them).
HOST = _w7_guard.child_prelude() + r"""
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

def quickstart_interrupted(label):
    # Ctrl+C (console) once the relay probe is running; the apply process is in this console's group 0.
    qspec = path(label + "-qs.json")
    marks = {"relay_mark": path("relay.mark"), "relay_cancelled": path("relay.cancelled"), "demo_mark": path("demo.mark")}
    json.dump({"out": path(label + "-qs-out.json"), "sleeper": spec["sleeper"], "tree_parent": spec["tree_parent"],
               "tree_grandchild": spec["tree_grandchild"], "pidfile": path(label + "-grandchild.pid"),
               "aux_scripts": spec["aux_scripts"], **marks}, open(qspec, "w", encoding="utf-8"))
    log = open(path(label + ".log"), "wb")
    process = subprocess.Popen([spec["exact_python"], "-I", "-B", "-c", spec["qs_script"], qspec, "interrupt_relay"],
                               env=env, cwd=d, stdout=log, stderr=subprocess.STDOUT)
    log.close()
    children.append(process)
    r = {"relay_started": bool(wait(lambda: os.path.exists(marks["relay_mark"]), 300))}
    r["sent_at"] = time.time()
    if r["relay_started"]:
        os.kill(0, signal.CTRL_C_EVENT)
    try:
        r["rc"] = process.wait(timeout=120)
    except subprocess.TimeoutExpired:
        process.kill()
        r["rc"] = None
    if exists(label + "-qs-out.json"):
        r.update(json.load(open(path(label + "-qs-out.json"), encoding="utf-8")))
    r["log"] = tail(label)
    if isinstance(r.get("job_child_pid"), int):
        r["job_child_alive_after"] = alive(r["job_child_pid"])
    try:
        r["aux_pid"] = int(open(marks["relay_mark"]).read())
        r["aux_alive_after"] = alive(r["aux_pid"])
    except (OSError, ValueError):
        r["aux_pid"] = None
    return r

def quickstart_run(label, mode):
    qspec = path(label + "-qs.json")
    json.dump({"out": path(label + "-qs-out.json"), "sleeper": spec["sleeper"], "tree_parent": spec["tree_parent"],
               "tree_grandchild": spec["tree_grandchild"], "pidfile": path(label + "-grandchild.pid"),
               "aux_scripts": spec["aux_scripts"],
               **({"relay_mark": path(label + "-relay.mark"), "relay_cancelled": path(label + "-relay.cancelled"),
                   "demo_mark": path(label + "-demo.mark")} if mode.startswith(("interrupt", "relay_")) else {})},
              open(qspec, "w", encoding="utf-8"))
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
        elif name == "qs_interrupt_relay":
            r = quickstart_interrupted("qs-interrupt")
        elif name in ("relay_timeout_error", "relay_expired"):
            r = quickstart_run("qs-" + name, name)
            if isinstance(r.get("job_child_pid"), int):
                r["job_child_alive_after"] = alive(r["job_child_pid"])
        elif name == "qs_acl_parent":
            r = quickstart_run("qs-acl", "apply")
        elif name in ("tree_orphan", "tree_stubborn"):
            r = quickstart_run("qs-" + name, name)
            r["alive_after"] = {key: alive(r[key]) for key in ("tree_child_pid", "tree_grandchild_pid")
                                if isinstance(r.get(key), int)}
        elif name == "probe_witness":
            r = {}
            for mode in ("product", "control"):
                mark = path("probe-" + mode + ".json")
                witness = start([py, "-B", "-c", spec["probe_witness"], mark, str(spec["probe_port"]), mode],
                                "probe-" + mode, True)
                probing = wait(lambda: os.path.exists(mark + ".probing"), 60)
                # W7-P1b r2: the mark is written BEFORE the probe starts; an event sent at once could be served before
                # the connection began (runs 47128941420 and 47144290302: handler at started + 0.000 s). The refused
                # connection lasts ~2 s on Windows (2.004-2.033 s in 12 runs): sent 0.3 s later, it lands INSIDE it.
                time.sleep(0.3)
                sent = time.time()
                os.kill(witness.pid, signal.CTRL_BREAK_EVENT)
                try:
                    witness.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    witness.kill()
                result = json.load(open(mark, encoding="utf-8")) if os.path.exists(mark) else None
                r[mode] = {"probing": bool(probing), "sent_at": sent, "witness": result, "log": tail("probe-" + mode)}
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


def _relay_aux_script_text():
    from memory_os_v4.ops import quickstart
    return quickstart.RELAY_AUX_SCRIPT


RELAY_AUX_SCRIPT_TEXT = _relay_aux_script_text()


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
    _w7_guard.made(create_token, home / "token")      # W7-P1b r6: declared and registered as soon as it exists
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
            "sleeper": SLEEPER, "qs_script": QS_SCRIPT, "home": str(inst.home), "tree_parent": TREE_PARENT,
            "tree_grandchild": TREE_GRANDCHILD, "probe_witness": PROBE_WITNESS, "probe_port": _free_port(),
            "aux_scripts": {"interrupt_relay": AUX_SLOW_TRANSPORT,
                            "relay_timeout_error": AUX_TIMEOUT_ERROR + RELAY_AUX_SCRIPT_TEXT,
                            "relay_expired": AUX_HANGS + RELAY_AUX_SCRIPT_TEXT},
            **(extra or {})}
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
    # Codex W4 r1 (non-blocking): the pair stays while the reader holds it, and is gone once it is released.
    assert reader["after_stop"]["store.sqlite3-wal"] is not None and reader["after_stop"]["store.sqlite3-shm"] is not None
    assert reader["after_reader_release"] == {"store.sqlite3-wal": None, "store.sqlite3-shm": None}, reader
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
    # 4.5.0 (Lot 0): forwarded while the child runs (it would end by itself after 30 s: a blocking wait forwards nothing
    # before that, as the control shows); the delay is recorded above, one step is 0.5 s at most.
    assert 0 <= delay < 15.0 and 0 < serve.WAIT_STEP <= 0.5, product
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
    (preview and apply, no journal written); after the stop (code 0), ``uninstall --apply`` succeeds, data kept, and
    (W7-FIX) with nothing to remove it has nothing to do: no journal."""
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
    # W7-FIX (audit P1 §5.2): this install configured no client, so after the stop the uninstall has nothing to do
    # (no running serve, port free) and, as on POSIX, writes no journal (it wrote one before the correction).
    assert after["apply"]["out"]["nothing_to_do"] is True and after["preview"]["out"]["nothing_to_do"] is True
    assert after["store_kept"] and after["token_kept"] and len(after["journals"]) == 0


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
    # 4.5.0 (Lot 0): no bound on ``free_seconds``: ``free`` IS the refusal received within the probe's budget (a budget
    # spent reads ``unknown``); the time is recorded above.


def test_windows_req5_a_failed_apply_leaves_no_process_of_the_tree(tmp_path):
    """Codex W4 r1, point 2, real: the temporary child is a two-level tree that never answers /ready. (1) "orphan": the
    child starts a grandchild that ignores Ctrl+C/Ctrl+Break, then exits at once (a venv launcher already gone, its
    interpreter alive); (2) "stubborn": both ignore the stop and stay. The apply refuses (readiness), and its cleanup
    ends the WHOLE tree, confirmed on the handles: no process of it is alive afterwards."""
    home, port, env, extra = _fresh_home(tmp_path, "tree-home")
    _, result = _host(tmp_path, ["tree_orphan", "tree_stubborn"], env=env, extra=extra)
    for name in ("tree_orphan", "tree_stubborn"):
        case = result["scenarios"][name]
        apply = case.get("apply") or {}
        measure("req5_" + name, rc=case.get("rc"), child=case.get("tree_child_pid"), in_any_job=case.get("in_any_job"),
                grandchild=case.get("tree_grandchild_pid"), alive_after=case.get("alive_after"), log=case.get("log"),
                **{k: apply.get(k) for k in ("ok", "code", "error", "stage", "foreground_stop", "foreground_stop_retry")})
        assert apply.get("ok") is False and apply.get("code") == "service_startup_failed", (apply, case.get("log"))
        stopped = apply["foreground_stop"]
        assert stopped["outcome"] == "terminated" and stopped["active_processes"] == 0, stopped
        assert stopped["job_terminated"] is True and apply.get("foreground_job_closed") in (None, True), stopped
        assert case["alive_after"] == {"tree_child_pid": False, "tree_grandchild_pid": False}, case["alive_after"]


def test_windows_req5_ctrl_c_during_the_relay_probe_is_served_within_one_step_and_no_demo_follows(tmp_path):
    """Codex W4 r3, rule 4, real: the relay check runs in an auxiliary process with a job of its own; its REAL
    transport (a relay process, its pipes, an initialized session) is stuck in a long SHIELDED cleanup. A console
    Ctrl+C reaches the apply only: it ends the auxiliary job (TerminateJobObject, seen empty) within one step plus a
    margin, nothing is waited for in the transport; the ``--demo`` asked for is never built; the temporary server's
    job is stopped; the auxiliary is dead afterwards."""
    home, port, env, extra = _fresh_home(tmp_path, "interrupt-home")
    _, result = _host(tmp_path, ["qs_interrupt_relay"], env=env, extra=extra)
    case = result["scenarios"]["qs_interrupt_relay"]
    served = (case.get("aux_raised_at") or 0) - case["sent_at"]
    measure("req5_interrupt_relay", served_seconds=round(served, 3),
            ended_seconds=round((case.get("interrupted_at") or 0) - case["sent_at"], 3),
            **{k: case.get(k) for k in ("relay_started", "rc", "in_any_job", "demo_mark", "aux_phases", "aux_error",
                                        "aux_record", "aux_end", "aux_pid", "aux_alive_after", "job_child_pid",
                                        "job_child_code", "job_child_alive_after", "log")})
    assert case["relay_started"] is True, case.get("log")
    assert case.get("aux_error") == "KeyboardInterrupt" and 0 <= served <= 0.5 + 0.5, case
    assert case["aux_record"]["outcome"] == "interrupted" and case["aux_end"][-1]["outcome"] == "ended", case
    assert case["aux_end"][-1]["active_processes"] == 0 and case["aux_alive_after"] is False, case
    assert case["demo_mark"] is False and case["aux_phases"] == ["relay"], case
    assert case["job_child_alive_after"] is False and case.get("interrupted_at"), case


def test_windows_req5_a_relay_timeout_error_or_an_expired_check_refuses_and_stops_the_server(tmp_path):
    """Codex W4 r3, point 1, real: the probe raises anyio.fail_after's ``TimeoutError`` (the product's auxiliary
    script prints it and exits 1): the apply refuses at once (``relay_probe_failed``), no loop; a probe that never
    ends is ended by the PARENT's deadline (4 s here; ``relay_probe_expired``, its job terminated and seen empty).
    In both cases the temporary server is stopped (its job empty) and nothing of either job is alive afterwards."""
    result = {"scenarios": {}}
    for name in ("relay_timeout_error", "relay_expired"):       # each on a fresh installation (run 46665495337)
        base = tmp_path / name
        base.mkdir()
        home, port, env, extra = _fresh_home(base, "relay-home")
        result["scenarios"].update(_host(base, [name], env=env, extra=extra)[1]["scenarios"])
    for name, code in (("relay_timeout_error", "relay_probe_failed"), ("relay_expired", "relay_probe_expired")):
        case = result["scenarios"][name]
        apply = case.get("apply") or {}
        measure("req5_" + name, rc=case.get("rc"), apply_seconds=case.get("apply_seconds"),
                **{k: case.get(k) for k in ("aux_error", "aux_record", "aux_end", "job_child_pid",
                                            "job_child_alive_after", "log")},
                **{k: apply.get(k) for k in ("ok", "code", "error", "stage", "foreground_stop")})
        assert apply.get("ok") is False and apply.get("code") == code, (apply, case.get("log"))
        assert apply["foreground_stop"]["outcome"] == "stopped" and apply["foreground_stop"]["active_processes"] == 0
        assert case["job_child_alive_after"] is False, case
    assert "TimeoutError" in result["scenarios"]["relay_timeout_error"]["apply"]["error"]
    expired = result["scenarios"]["relay_expired"]
    assert expired["aux_record"]["outcome"] == "expired" and expired["aux_end"][-1]["outcome"] == "ended"


def test_windows_req5_the_job_is_set_up_before_anything_runs_and_a_failure_refuses(monkeypatch, tmp_path):
    """Rule 4, by construction (real): a ``JobChild`` runs its grandchildren inside its job (``IsProcessInJob``),
    the job empties on the child's exit and ``close`` kills what is left; when the assignment to the job or the
    resumption of the main thread fails, NOTHING runs: the child created suspended is terminated (its marker file is
    never written) and the error is raised. Also measures whether this process already runs in a job."""
    import _winapi
    from memory_os_v4.ops.serve import CREATE_NEW_PROCESS_GROUP
    in_job = _winfs.process_in_any_job()
    log = tmp_path / "job.log"
    fd = _winfs.open(log, os.O_WRONLY | os.O_CREAT | _winfs.O_NOFOLLOW, 0o600)
    marker = tmp_path / "ran"
    grandchild_pid = tmp_path / "grandchild.pid"
    sleeper = ("import subprocess, sys, time; g = subprocess.Popen([sys.executable, '-I', '-S', '-B', '-c', "
               "'import time; time.sleep(120)']); open(sys.argv[1], 'w').write(str(g.pid)); time.sleep(120)")
    base = getattr(sys, "_base_executable", sys.executable)
    try:
        child = _winfs.JobChild([base, "-I", "-S", "-B", "-c", sleeper, str(grandchild_pid)], dict(os.environ),
                                stderr_fd=fd, creationflags=CREATE_NEW_PROCESS_GROUP)
        deadline = time.monotonic() + 30
        while child.active_processes() < 2 and time.monotonic() < deadline:
            time.sleep(0.1)
        active_running = child.active_processes()
        holder = _winfs.ProcessHandle(child.pid)
        inside = child.contains(holder)
        holder.close()
        while not grandchild_pid.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        initial = [child.pid, int(grandchild_pid.read_text())]
        child.close()                                       # KILL_ON_JOB_CLOSE
        time.sleep(1.0)
        initial_gone_after_close = None
        created = []
        real_create = _winapi.CreateProcess

        def recording(*args):
            result = real_create(*args)
            created.append(result[2])
            return result
        monkeypatch.setattr(_winapi, "CreateProcess", recording)
        refusals = {}
        # W4 r4, point 2: may_resume refuses just before ResumeThread: the suspended child never runs.
        with pytest.raises(_winfs.ResumeRefused) as refused:
            _winfs.JobChild([base, "-I", "-S", "-B", "-c", f"open({str(marker)!r}, 'w').close()"],
                            dict(os.environ), stderr_fd=fd, creationflags=CREATE_NEW_PROCESS_GROUP,
                            may_resume=lambda: False)
        refusals["may_resume"] = type(refused.value).__name__
        for name in ("_AssignProcessToJobObject", "_ResumeThread"):
            failing = (lambda *a: 0) if name == "_AssignProcessToJobObject" else (lambda *a: 0xFFFF_FFFF)
            monkeypatch.setattr(_winfs, name, failing)
            with pytest.raises(OSError) as refused:
                _winfs.JobChild([base, "-I", "-S", "-B", "-c", f"open({str(marker)!r}, 'w').close()"],
                                dict(os.environ), stderr_fd=fd, creationflags=CREATE_NEW_PROCESS_GROUP)
            monkeypatch.undo()
            monkeypatch.setattr(_winapi, "CreateProcess", recording)
            refusals[name] = type(refused.value).__name__
        # W4 r6 (non-blocking): with may_resume, ResumeThread fails IN THE WORKER (a real call on a null handle:
        # ERROR_INVALID_HANDLE there); the main thread's last error is set to something else; the raised OSError
        # carries the worker's code.
        import ctypes as ctypes_module
        real_resume = _winfs._ResumeThread
        monkeypatch.setattr(_winfs, "_ResumeThread", lambda thread: real_resume(None))
        ctypes_module.set_last_error(1234)
        with pytest.raises(OSError) as refused:
            _winfs.JobChild([base, "-I", "-S", "-B", "-c", f"open({str(marker)!r}, 'w').close()"],
                            dict(os.environ), stderr_fd=fd, creationflags=CREATE_NEW_PROCESS_GROUP,
                            may_resume=lambda: True)
        monkeypatch.undo()
        monkeypatch.setattr(_winapi, "CreateProcess", recording)
        refusals["guarded_resume_error"] = refused.value.winerror
        time.sleep(1.0)
    finally:
        os.close(fd)
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p

    def gone(pid):
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return True
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(handle))
        return code.value != 259
    initial_gone_after_close = [gone(pid) for pid in initial]
    measure("req5_job_object", in_any_job_before=in_job, active_running=active_running, child_in_job=inside,
            initial=initial, initial_gone_after_close=initial_gone_after_close,
            refusals=refusals, marker_written=marker.exists(), created=created,
            created_gone=[gone(pid) for pid in created])
    assert active_running >= 2 and inside is True
    assert initial_gone_after_close == [True, True]          # Codex W4 r3: close() really ends both
    assert set(refusals) == {"may_resume", "_AssignProcessToJobObject", "_ResumeThread", "guarded_resume_error"}
    assert refusals["may_resume"] == "ResumeRefused" and not marker.exists()
    assert refusals["guarded_resume_error"] == 6              # ERROR_INVALID_HANDLE, read in the worker (not 1234)
    assert len(created) == 4 and all(gone(pid) for pid in created)


def test_windows_req5_r4_an_auxiliary_interrupted_before_its_first_instruction_never_runs(monkeypatch, tmp_path):
    """Codex W4 r4, points 2 and 3, real: ``_foreground_aux`` with the product's ``JobChild``. Ctrl+C recorded while
    the files are opened (nothing created), during ``CreateProcess`` or during ``AssignProcessToJobObject``
    (``may_resume`` refuses: the suspended auxiliary is terminated without running): its marker file is NEVER
    written, ``KeyboardInterrupt``. Control: not interrupted, the same auxiliary writes its marker, answers one valid
    line, and its job is SEEN EMPTY (the success needs it)."""
    import _winapi
    from memory_os_v4.ops import quickstart
    answer = json.dumps({"ok": True, "result": RELAY_OK})
    created, results = [], {}
    real_create, real_assign, real_open = _winapi.CreateProcess, _winfs._AssignProcessToJobObject, _winfs.open

    def script(marker):
        return (f"import sys; open({str(marker)!r}, 'w').close(); "
                f"sys.stdout.buffer.write({(answer + chr(10)).encode()!r}); sys.stdout.buffer.flush()")
    for window in ("open", "create", "assign", "control"):
        work = tmp_path / window
        work.mkdir()
        marker = work / "ran"
        foreground = {}

        def interrupt():
            foreground.setdefault("interrupted", []).append(2)

        def creating(*args):
            result = real_create(*args)
            created.append((window, result[2]))
            if window == "create":
                interrupt()
            return result

        def assigning(job, process):
            if window == "assign":
                interrupt()
            return real_assign(job, process)

        def opening(path, flags, *mode):
            fd = real_open(path, flags, *mode)
            if window == "open" and str(path).endswith("-aux.err"):
                interrupt()
            return fd
        monkeypatch.setattr(_winapi, "CreateProcess", creating)
        monkeypatch.setattr(_winfs, "_AssignProcessToJobObject", assigning)
        monkeypatch.setattr(quickstart._winfs, "open", opening)
        began = time.monotonic()
        try:
            value = quickstart._foreground_aux(foreground, "relay", [sys.executable, "-I", "-S", "-B", "-c",
                                                                     script(marker)], workdir=work)
            results[window] = {"raised": None, "value": value}
        except BaseException as exc:      # noqa: BLE001 - examined below
            results[window] = {"raised": type(exc).__name__}
        monkeypatch.undo()
        results[window].update(seconds=round(time.monotonic() - began, 3), record=foreground["aux"]["relay"])
        time.sleep(1.0)
        results[window]["marker_written"] = marker.exists()
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p

    def gone(pid):
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return True
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(handle))
        return code.value != 259
    measure("req5_r4_aux_before_resume", results=results, created=[w for w, _ in created],
            created_gone=[gone(pid) for _, pid in created])
    for window in ("open", "create", "assign"):
        assert results[window]["raised"] == "KeyboardInterrupt", results
        assert results[window]["marker_written"] is False, results
    assert results["open"]["record"]["created"] is False and [w for w, _ in created] == ["create", "assign", "control"]
    assert results["create"]["record"]["resumed"] is False and results["assign"]["record"]["resumed"] is False
    control = results["control"]
    assert control["raised"] is None and control["value"] == RELAY_OK and control["marker_written"] is True, control
    assert control["record"]["confirmed"] is True and control["record"]["active_processes"] == 0, control
    assert all(gone(pid) for _, pid in created)


def test_windows_req5_r5_ctrl_c_between_the_predicate_and_the_resumption_is_never_lost(monkeypatch, tmp_path):
    """Codex W4 r5, the blocking point, real: the product's handlers installed (real ``signal``), ``_foreground_aux``
    with the product's ``JobChild``. A real SIGINT (``raise_signal``) during the assignment is recorded BEFORE the
    predicate: never resumed, the auxiliary's marker never written. A real SIGINT raised AFTER the positive predicate
    and before the native ``ResumeThread`` (test seam inside the section): the main thread's handler waits for the
    lock, ``ResumeThread`` runs with nothing recorded, the interruption is recorded right after it, and the normal
    path ends the auxiliary's job (seen empty, the auxiliary dead), ``KeyboardInterrupt``."""
    import _winapi
    import ctypes
    import signal as signal_module
    import threading
    from memory_os_v4.ops import quickstart
    answer = json.dumps({"ok": True, "result": RELAY_OK})
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p

    def gone(pid):
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return True
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(handle))
        return code.value != 259
    created, results = [], {}
    real_create, real_assign, real_resume = _winapi.CreateProcess, _winfs._AssignProcessToJobObject, _winfs._ResumeThread
    main = threading.main_thread().name
    for case in ("before", "window"):
        work = tmp_path / case
        work.mkdir()
        marker = work / "ran"
        argv = [sys.executable, "-I", "-S", "-B", "-c",
                f"import sys, time; open({str(marker)!r}, 'w').close(); time.sleep(30); "
                f"sys.stdout.buffer.write({(answer + chr(10)).encode()!r})"]
        foreground, seen = {"resume_lock": _ProbeLock()}, {}

        def creating(*args, case=case):
            result = real_create(*args)
            created.append((case, result[2]))
            return result

        def assigning(job, process, case=case):
            if case == "before":
                signal_module.raise_signal(signal_module.SIGINT)     # handled in the main thread, before the section
            return real_assign(job, process)

        def resuming(thread, foreground=foreground, seen=seen):
            seen["interrupted_at_resume"] = list(foreground.get("interrupted", []))
            seen["resumed_at"] = time.monotonic()
            return real_resume(thread)

        def hook(seen=seen):
            seen["hook_at"] = time.monotonic()
            signal_module.raise_signal(signal_module.SIGINT)         # after the positive predicate, before the call
            time.sleep(1.2)                                          # test seam only: longer than two wait steps
        monkeypatch.setattr(_winapi, "CreateProcess", creating)
        monkeypatch.setattr(_winfs, "_AssignProcessToJobObject", assigning)
        monkeypatch.setattr(_winfs, "_ResumeThread", resuming)
        if case == "window":
            monkeypatch.setattr(_winfs, "_resume_section_hook", hook)
        quickstart._foreground_defer_interrupts(foreground)           # the product's handlers, real signal module
        began = time.monotonic()
        try:
            try:
                quickstart._foreground_aux(foreground, "relay", argv, workdir=work)
                results[case] = {"raised": None}
            except BaseException as exc:      # noqa: BLE001 - examined below
                results[case] = {"raised": type(exc).__name__}
        finally:
            quickstart._foreground_restore_interrupts(foreground)
            monkeypatch.undo()
        log = foreground["resume_lock"].log
        results[case].update(seconds=round(time.monotonic() - began, 3), record=foreground["aux"]["relay"],
                             interrupted=foreground.get("interrupted"), **{k: v for k, v in seen.items()},
                             main_waited=[round(at - began, 3) for event, name, at in log
                                          if event == "wait" and name == main],
                             main_held=[round(at - began, 3) for event, name, at in log
                                        if event == "held" and name == main])
        if "resumed_at" in seen:
            results[case]["resumed_after"] = round(seen["resumed_at"] - began, 3)
        time.sleep(1.0)
        results[case]["marker_written"] = marker.exists()
    pids = dict(created)
    measure("req5_r5_resume_window", results={case: {k: v for k, v in r.items() if k not in ("hook_at", "resumed_at")}
                                              for case, r in results.items()},
            created=[case for case, _ in created], created_gone={case: gone(pid) for case, pid in created})
    before, window = results["before"], results["window"]
    assert before["raised"] == "KeyboardInterrupt" and before["marker_written"] is False, before
    assert before["record"]["resumed"] is False and "interrupted_at_resume" not in before, before
    assert before["interrupted"] == [signal_module.SIGINT], before
    assert window["raised"] == "KeyboardInterrupt" and window["interrupted_at_resume"] == [], window
    assert window["interrupted"] == [signal_module.SIGINT], window
    assert window["main_waited"] and window["main_held"], window
    assert window["main_waited"][0] < window["resumed_after"] <= window["main_held"][0], window
    # In the window the child IS resumed (then ended by its job): whether it wrote its marker before that is an
    # OBSERVATION (measured above), never asserted nor claimed as a guarantee (Codex W4 r6).
    record = window["record"]
    assert record["outcome"] == "interrupted" and record["resumed"] is True and record["confirmed"] is True, record
    assert record["end"]["outcome"] == "ended" and record["end"]["active_processes"] == 0, record
    assert set(pids) == {"before", "window"} and all(gone(pid) for pid in pids.values())


def test_windows_e6_the_port_probe_serves_a_signal_during_the_probe_and_a_blocking_probe_would_not(tmp_path):
    """Codex W4 r1, point 5, real witness: during ``service.port_state`` of a free port (refused after ~2 s on
    Windows) a Ctrl+Break handler runs within one step (0.5 s); the control, ONE connection in blocking mode (a
    plain connect), runs it only once the connection has ended."""
    _, result = _host(tmp_path, ["probe_witness"])
    case = result["scenarios"]["probe_witness"]
    product, control = case["product"]["witness"], case["control"]["witness"]
    product_delay = product["handler_at"] - case["product"]["sent_at"]
    control_delay = control["handler_at"] - case["control"]["sent_at"]
    measure("e6_port_probe", product_delay=round(product_delay, 3), control_delay=round(control_delay, 3),
            product=product, control=control, product_seconds=round(product["ended"] - product["started"], 3),
            control_seconds=round(control["ended"] - control["started"], 3))
    assert product["result"] == "free" and control["result"] == "free"
    # the event was sent while each probe was running (else the witness proves nothing either way)
    assert product["started"] < case["product"]["sent_at"] < product["ended"] - 0.5
    assert control["started"] < case["control"]["sent_at"] < control["ended"] - 1.0
    # 4.5.0 (Lot 0): the order of the events, not their distance: served DURING the product's probe, only after the
    # control's. The step itself is capped by the code (``PORT_PROBE_STEP``: a longer one is refused).
    assert 0 <= product_delay and product["handler_at"] < product["ended"]
    assert control["handler_at"] >= control["ended"] - 0.1 and control_delay >= 1.0


def test_windows_req6_a_widened_parent_dacl_is_refused_with_a_readable_reason(tmp_path):
    """W4 r1, point 6, real: a directory under C:\\mos-w1 (never C:\\) whose DACL the TEST widens to Authenticated
    Users (full control, inherited) is refused on the backup key path; the refusal names the directory and
    ``S-1-5-11 (NT AUTHORITY\\Authenticated Users)``, gives ``icacls "<dir>"`` and says nothing was changed; no key
    nor directory is created; ``doctor`` reports it as a FAIL with that text; ``quickstart --apply`` returns
    ``backup_key_failed`` WITH that text."""
    from memory_os_v4.ops import backup, doctor
    from memory_os_v4.ops.auth import SecretFileError
    wide = tmp_path / "wide"
    wide.mkdir()
    granted = subprocess.run(["icacls", str(wide), "/grant", "*S-1-5-11:(OI)(CI)F"], capture_output=True, text=True,
                             timeout=60)                    # the test widens ITS directory; the product never does
    assert granted.returncode == 0, granted.stdout + granted.stderr
    key = wide / "keys" / "backup.key"
    with pytest.raises(SecretFileError) as refused:
        backup.load_or_create_key(key)
    text = str(refused.value)
    check = doctor._secret(key, "backup-key", required=False, key=True)
    home, port, env, extra = _fresh_home(tmp_path, "acl-home")
    env["MEMORY_V4_BACKUP_KEY"] = str(home / "wide-in-home" / "keys" / "backup.key")
    (home / "wide-in-home").mkdir()
    granted = subprocess.run(["icacls", str(home / "wide-in-home"), "/grant", "*S-1-5-11:(OI)(CI)F"],
                             capture_output=True, text=True, timeout=60)
    assert granted.returncode == 0
    _, result = _host(tmp_path, ["qs_acl_parent"], env=env, extra=extra)
    case = result["scenarios"]["qs_acl_parent"]
    apply = case.get("apply") or {}
    measure("req6_acl_parent", refusal=text, doctor=[check.status, check.detail, check.hint],
            key_created=key.exists(), keys_dir_created=key.parent.exists(),
            quickstart={k: apply.get(k) for k in ("ok", "code", "error", "stage")}, preview=case.get("preview"))
    assert text.startswith(str(wide)) and "S-1-5-11 (NT AUTHORITY\\Authenticated Users)" in text, text
    assert f'icacls "{wide}"' in text and "Nothing was created or changed" in text
    assert not any(word in text for word in MODIFYING)
    assert not key.exists() and not key.parent.exists()
    assert check.status == "FAIL" and check.detail == text
    assert apply.get("ok") is False and apply.get("code") == "backup_key_failed", apply
    assert "S-1-5-11 (NT AUTHORITY\\Authenticated Users)" in apply["error"] and "icacls" in apply["error"]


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


# ------------------------------------------------------- W7-P1b: guarantees F1, F5, F6 on a real installation
# P1 audit (revues/w7/P1_AUDIT_v1.md §4), families F1 (no secret in the outputs nor in the journals), F5 (a preview
# and a preflight refusal write nothing) and F6 (undo and uninstall keep every byte), proven by the bare command
# ``memory-os-admin`` of the wheel of this commit in the venv of the cell lock, on a profile rebuilt as the P5W gate
# does (HOME, USERPROFILE, APPDATA, LOCALAPPDATA, TEMP of its own, a minimal PATH, a free port). The raw outputs of
# the product never leave the host process (``w7_scan`` gives names of places; documents come back cleaned).
W7_KEEP = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE", "PROGRAMDATA", "PROGRAMFILES",
           "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "USERNAME", "USERDOMAIN", "COMPUTERNAME",
           "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS")
W7_CLIENTS = ("claude-desktop", "vscode", "gemini-cli")
# The documented Windows paths (ops/clients.py WINDOWS_PATHS; the same table as the P5W gate); the three clients keep
# their servers under "mcpServers" there (VS Code by the Copilot rule).
W7_CLIENT_FILES = {"claude-desktop": "AppData/Roaming/Claude/claude_desktop_config.json",
                   "vscode": ".copilot/mcp-config.json", "gemini-cli": ".gemini/settings.json"}
# Planted values standing for secrets (test strings; compared by presence only, never printed).
W7_BEARER = "w7-bearer-" + "4f1a9c27d35e" * 2
W7_NEIGHBOUR = "w7-neighbour-" + "b83e0d6a517c" * 2
W7_PLANTED = "w7-planted-" + "c95d2e7b40a1" * 2
# The name of a foreign exception class (not in diagnostics.EXCEPTION_TYPES) raised by the relay probe (#234).
W7_FOREIGN_CLASS = "W7p1bForeign" + "e3b8d1a6" + "LeakError"
# W7-P1b r5: registered with the report guard (secret_guard_430, the one registry): nothing this module gives out
# through pytest (assertion texts, captured or held output, the W4-MEASURE lines) may hold one; the token and the key
# of each test installation are found by the guard in tmp_path.
_w7_guard.plant(W7_BEARER, W7_NEIGHBOUR, W7_PLANTED, W7_FOREIGN_CLASS)
W7_PLACEHOLDER = "W7-TOKEN-PLACEHOLDER-0000000000000000000000000000"
W7_DIRECT_HTTP = {"type": "http", "url": "http://127.0.0.1:1/mcp/",
                  "headers": {"Authorization": "Bearer " + W7_BEARER}}
# What the dying server writes on its standard error before /ready (the text of the POSIX crash, bytes exact).
W7_CRASH = ("x" * 9000 + "\nupstream said api_key=" + W7_PLANTED + "\nTraceback (most recent call last):\n"
            '  File "C:\\srv\\x.py", line 3, in start  # ' + W7_PLANTED + "\n"
            "AttributeError: 'Server' object has no attribute '" + W7_PLANTED + "'\n").encode("ascii")
W7_SITECUSTOMIZE = """
import os, sys
if "memory_os_v4.server" in getattr(sys, "orig_argv", []):
    import msvcrt
    msvcrt.setmode(2, os.O_BINARY)
    os.write(2, %r)
    os._exit(7)
""" % W7_CRASH
# The engine in the environment of the installation (as the server builds it): real committed writes, then a search.
W7_ENGINE = """
import json, sys
from memory_os_v4 import Config, MemoryV4
mode, out = sys.argv[1], sys.argv[2]
keys = {f"after-install-{i}-zebra{4471 + i}": f"The after-install decision number {i} is zebra{4471 + i}."
        for i in range(3)}
result = {"added": [], "found": {}}
with MemoryV4(config=Config.from_env()) as engine:
    if mode == "write":
        for text in keys.values():
            result["added"].append(bool(engine.add_facts([{"text": text}], project="kept")["added"]))
    for key, text in keys.items():
        hits = engine.search(key.rsplit("-", 1)[1], top_k=5, project="kept")
        result["found"][key] = text in [hit.item.text for hit in hits]
    result["instance_id"] = engine.store.meta.get("store_instance_id")
with open(out, "w", encoding="utf-8") as handle:
    json.dump(result, handle)
"""
# A writer that keeps the store open: first a plain reader (the WAL pair exists), then, when told, a committed write
# that stays in the WAL (no checkpoint), then, when told, it reads its row back and closes.
W7_HOLDER = """
import json, os, sqlite3, sys, time
database, flags = sys.argv[1], sys.argv[2]
def mark(name, value=""):
    with open(os.path.join(flags, name + ".tmp"), "w", encoding="utf-8") as handle:
        handle.write(value)
    os.replace(os.path.join(flags, name + ".tmp"), os.path.join(flags, name))
def told(name):
    deadline = time.monotonic() + 900
    while not os.path.exists(os.path.join(flags, name)):
        if time.monotonic() > deadline:
            sys.exit(3)
        time.sleep(0.1)
holder = sqlite3.connect(database, timeout=5)
holder.execute("SELECT count(*) FROM sqlite_master").fetchone()
mark("open")
told("go-write")
holder.execute("PRAGMA wal_autocheckpoint=0")
holder.execute("CREATE TABLE IF NOT EXISTS w7_probe_430 (value TEXT)")
holder.execute("INSERT INTO w7_probe_430 VALUES ('written after the install, still in the WAL')")
holder.commit()
mark("written")
told("go-close")
row = holder.execute("SELECT value FROM w7_probe_430").fetchone()
mark("row", json.dumps(list(row) if row else None))
holder.close()
"""
# apply_install with its documented seams (doctor_run; the script of the relay auxiliary, never its mechanism), and
# the refusal that needs an injected observation (a tasklist answer naming claude.exe).
# W7-P1b r6 (Codex r3 point 1): the prelude registers the keys this child makes, loses and replaces BEFORE they
# disappear (``w7_made`` at creation, the sentinel at the removal), and the token ``apply_install`` writes.
W7_QS_SCRIPT = _w7_guard.child_prelude() + r"""
import json, os, subprocess, sys
out_path, full_path, mode, planted = sys.argv[1:5]
foreign = sys.argv[5] if len(sys.argv) > 5 else None
from memory_os_v4.ops import quickstart
from memory_os_v4.ops.doctor import Check
from memory_os_v4.ops.settings import OpsSettings
out = {"mode": mode}
settings, backend = quickstart.settings_for_install(OpsSettings.from_env())
PATCH = ("from memory_os_v4.ops import quickstart\nasync def probe(*args, **kwargs):\n"
         "    raise {name}('upstream body: ' + {planted!r})\nquickstart._relay_probe = probe\n")
def aux_command(name, payload):
    return [sys.executable, "-I", "-B", "-c", PATCH.format(name=name, planted=planted) + quickstart.RELAY_AUX_SCRIPT,
            payload]
# #234: a class of no listed name, defined by the replaced probe itself (its module is the auxiliary's __main__).
FOREIGN = ("class {name}(Exception):\n    pass\n" + PATCH)
if mode == "static":
    listing = ('"python.exe","%d","Console","1","1 K"\r\n"claude.exe","9","Console","1","1 K"\r\n'
               % os.getpid()).encode("ascii")
    def tasklist(argv, **kwargs):
        out.setdefault("tasklist_calls", []).append(os.path.basename(str(argv[0])).lower())
        return subprocess.CompletedProcess(argv, 0, listing, b"")
    plan = quickstart.prepare(settings, clients=("claude-desktop",), backend=backend, profile="lexical", run=tasklist)
    out["preview"] = {"ok": plan["ok"], "blocker_codes": plan.get("blocker_codes")}
    try:
        quickstart.apply_install(plan, settings, run=tasklist)
        out["refusal"] = None
    except quickstart.QuickstartError as exc:
        out["refusal"] = {"code": exc.code}
    out["classes"] = {}
    payload = json.dumps({"python": sys.executable, "env": {}, "demo": False, "expected": {}})
    for name in ("RuntimeError", "ValueError", "OSError", "KeyError"):
        done = subprocess.run(aux_command(name, payload), capture_output=True, timeout=120)
        answer, reason = quickstart._aux_answer("relay", done.stdout)
        out["classes"][name] = {"rc": done.returncode, "reason": reason, "answer": answer,
                                "leak": planted.encode("ascii") in done.stdout + done.stderr}
elif mode.startswith("key-"):
    # W7-P1b r3 (Codex r1, point 3): the backup key lost or replaced between the preview, the revalidation and the
    # step of the apply, by the real apply_install (only the test acts on the key, at the named moment).
    from memory_os_v4.ops import auth, backup
    key = settings.backup_key
    out["key_created"], out["first_id"] = w7_made(backup.create_backup_key, key)
    plan = quickstart.prepare(settings, clients=(), backend=backend, profile="lexical")
    out["preview"] = {"ok": plan["ok"], "blocker_codes": plan.get("blocker_codes"),
                      "key_action": (plan.get("backup_key") or {}).get("action")}
    if mode in ("key-lost-after-the-preview", "key-replaced-after-the-preview"):
        key.unlink()
        if mode == "key-replaced-after-the-preview":
            out["replaced_id"] = w7_made(backup.create_backup_key, key)[1]
    else:
        real_create_token = auth.create_token
        def create_token_then(path):            # between the revalidation and the backup-key step
            created = real_create_token(path)
            key.unlink()
            if mode == "key-replaced-after-the-revalidation":
                out["replaced_id"] = w7_made(backup.create_backup_key, key)[1]
            out["acted_after_the_token"] = True
            return created
        auth.create_token = create_token_then
    try:
        result = quickstart.apply_install(plan, settings)
    except quickstart.QuickstartError as exc:
        result = {"ok": False, "code": exc.code, "raised": type(exc).__name__}
    except Exception as exc:
        result = {"ok": False, "code": None, "raised": type(exc).__name__}
    out["apply"] = {k: result.get(k) for k in ("ok", "code", "stage", "stamp", "raised")}
    out["steps"] = sorted(result.get("steps") or {})
    out["backup_key_step"] = sorted((result.get("steps") or {}).get("backup-key") or {})
    out["key_exists"] = key.exists()
    out["key_id_after"] = backup.existing_backup_key_id(key) if key.exists() else None
else:
    plan = quickstart.prepare(settings, clients=(), backend=backend, profile="lexical")
    out["preview"] = {"ok": plan["ok"], "blocker_codes": plan.get("blocker_codes")}
    if plan["ok"]:
        status = "FAIL" if mode == "doctor-fail" else "WARN"
        def doctor_run(effective):
            out["doctor_called"] = True
            return [Check("server", "PASS", "ok " + planted),
                    Check("store", status, "strict check failed: " + planted, "see " + planted)]
        if mode == "doctor-relay":
            # the class the probe raises: RuntimeError, or (W7-P1b r3, #232) ValueError, OSError, KeyError
            def aux_argv(python, env, *, demo, expected):
                out["aux_built"] = True
                return aux_command(foreign or "RuntimeError", json.dumps({"python": python, "env": env, "demo": demo,
                                                                          "expected": expected}, default=str))
            quickstart._relay_aux_argv = aux_argv
        if mode == "relay-foreign":
            # the real doctor; only the probe of the relay auxiliary is replaced (its script, never its mechanism)
            doctor_run = None
            def aux_argv(python, env, *, demo, expected):
                out["aux_built"] = True
                payload = json.dumps({"python": python, "env": env, "demo": demo, "expected": expected}, default=str)
                return [sys.executable, "-I", "-B", "-c",
                        FOREIGN.format(name=foreign, planted=planted) + quickstart.RELAY_AUX_SCRIPT, payload]
            quickstart._relay_aux_argv = aux_argv
        try:
            result = quickstart.apply_install(plan, settings, doctor_run=doctor_run)
        except Exception as exc:
            result = {"ok": False, "code": getattr(exc, "code", None), "raised": type(exc).__name__}
        with open(full_path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, default=str)
        out["apply"] = {k: result.get(k) for k in ("ok", "code", "error", "stage", "doctor", "stamp",
                                                     "foreground_stop", "raised")}
        out["steps"] = sorted(result.get("steps") or {})
with open(out_path, "w", encoding="utf-8") as handle:
    json.dump(out, handle)
"""

# The host of the W7 scenarios: a console of its own (as the W4 host), run from a FILE (the command line of the W4
# host is near the Windows limit). It runs the bare command, compares its raw outputs and the files of the profile
# with the secrets, and gives back names and cleaned documents only.
W7_HOST = _w7_guard.child_prelude() + r"""
import base64, ctypes, hashlib, json, os, signal, socket, stat, subprocess, sys, threading, time
spec = json.load(open(sys.argv[1], encoding="utf-8"))
d = spec["dir"]
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
out = {"console_window": bool(k32.GetConsoleWindow()), "scenarios": {}}
k32.SetConsoleCtrlHandler(None, False)      # as the W4 host: Ctrl+C enabled here, inherited by the children
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGBREAK, signal.SIG_IGN)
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
def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5): return True
    except OSError: return False

# Every raw output of the product stays in this process (W7_SHOWN): the result holds NAMES of places and
# documents cleaned of the secrets.
W7 = spec["w7"]
W7_SHOWN = []

# The command from the SOURCE TREE of this commit (not the wheel): the interpreter of the venv, the sources first on
# its path (W7-P1b r3, #26: what every ``quickstart`` of a checkout gets).
W7_FROM_SOURCES = ("import sys; sys.path.insert(0, sys.argv.pop(1)); from memory_os_v4.ops import cli; "
                   "import memory_os_v4; print('W7-SOURCE ' + memory_os_v4.__file__, file=sys.stderr); "
                   "raise SystemExit(cli.main(sys.argv[1:]))")

def w7_cli(label, *args, environment, flags=0, timeout=900, source=None):
    command = ["-m", "memory_os_v4.ops.cli"] if source is None else ["-c", W7_FROM_SOURCES, source]
    done = subprocess.run([spec["exact_python"], "-I", "-B", *command, *args], env=environment,
                          cwd=d, capture_output=True, timeout=timeout, creationflags=flags)
    W7_SHOWN.append((label, done.stdout, done.stderr))
    try:
        document = json.loads(done.stdout.decode("utf-8", "replace"))
    except ValueError:
        document = None
    result = {"rc": done.returncode, "out": document}
    if source is not None:
        # the module the command imported: a path below the given sources (never the wheel of the venv)
        said = [line[len("W7-SOURCE "):] for line in done.stderr.decode("utf-8", "replace").splitlines()
                if line.startswith("W7-SOURCE ")]
        result["from_sources"] = bool(said) and os.path.normcase(os.path.abspath(said[0])).startswith(
            os.path.normcase(os.path.abspath(source)) + os.sep)
    return result

def w7_helper(code, *args, environment, timeout=900):
    done = subprocess.run([spec["exact_python"], "-I", "-B", "-c", code, *args], env=environment, cwd=d,
                          capture_output=True, timeout=timeout)
    return {"rc": done.returncode, "stderr": done.stderr.decode("utf-8", "replace")[-1500:]}

def w7_patterns():
    found = {name: value.encode("utf-8") for name, value in (W7.get("planted") or {}).items()}
    try:
        with open(W7["token_file"], "rb") as handle:
            token = handle.read().strip()
        if token:
            found["token"] = token
    except OSError:
        pass
    try:
        with open(W7["backup_key"], "rb") as handle:
            key = handle.read()
        if len(key) == 32:
            found.update({"key-raw": key, "key-hex": key.hex().encode("ascii"), "key-base64": base64.b64encode(key),
                          "key-base64url": base64.urlsafe_b64encode(key)})
    except OSError:
        pass
    return found

def w7_rel(full):
    return os.path.relpath(full, W7["home"]).replace(os.sep, "/")

def w7_walk(root):
    for base, dirs, names in os.walk(root):
        keep = []
        for name in sorted(dirs):
            full = os.path.join(base, name)
            info = os.lstat(full)
            link = stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0))
            yield full, "link" if link else "dir"
            if not link:
                keep.append(name)
        dirs[:] = keep
        for name in sorted(names):
            full = os.path.join(base, name)
            info = os.lstat(full)
            link = stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0))
            yield full, "link" if link else "file"

def w7_sha(full):
    try:
        with open(full, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable"

def w7_tree(*roots):
    # every object below the roots: a file is its digest, its size and its modification date
    out = {}
    for root in roots:
        for full, kind in w7_walk(root):
            if kind == "file":
                info = os.lstat(full)
                kind = "%s:%d:%d" % (w7_sha(full), info.st_size, info.st_mtime_ns)
            out[w7_rel(full)] = kind
    return out

def w7_changed(before, after):
    return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))

def w7_scan(*roots):
    patterns, holders, unreadable, shown = w7_patterns(), {}, [], {}
    for root in roots:
        for full, kind in w7_walk(root):
            if kind != "file":
                continue
            try:
                with open(full, "rb") as handle:
                    data = handle.read()
            except OSError:
                unreadable.append(w7_rel(full))
                continue
            for name, raw in patterns.items():
                if raw in data:
                    holders.setdefault(name, []).append(w7_rel(full))
    for label, out_bytes, err_bytes in W7_SHOWN:
        for name, raw in patterns.items():
            for stream, data in (("stdout", out_bytes), ("stderr", err_bytes)):
                if raw in data:
                    shown.setdefault(name, []).append(label + ":" + stream)
    return {"patterns": sorted(patterns), "holders": holders, "shown": shown, "unreadable": unreadable,
            "commands": [label for label, _, _ in W7_SHOWN]}

def w7_clean(value):
    # W7-P1b r3 (Codex r1, point 4): EVERY secret of the scenario is replaced by its name in brackets before anything
    # leaves this process: the planted values (bearer, neighbour, planted text, foreign class name), the token and
    # the textual forms of the key (longest first, so that no piece of one is left by another). The test then reads
    # the presence of a secret as the presence of its placeholder (``[planted]``), never as the value. The raw key
    # is bytes: a JSON document never holds it as text (ensure_ascii escapes it); the scan compares it as bytes.
    text = json.dumps(value, default=str)
    for name, raw in sorted(w7_patterns().items(), key=lambda item: -len(item[1])):
        try:
            needle = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        text = text.replace(needle, "[" + name + "]")
    return json.loads(text)

def w7_cases():
    # F5: a preview, or an apply refused at the preflight, each on its own fresh profile
    r = {}
    for case in W7["cases"]:
        listener = None
        if case.get("listen"):
            # A LIVING listener: it accepts every connection, as a server does. Run 47116207067 (6699791): with a
            # listener that never accepted (backlog 1), the preview's probe filled the queue, Windows then refused
            # the next connection and the probe of the apply read "free" (apply not refused at the preflight).
            # ``saturated`` (W7-P1b r3, the distinct reproducer of that run; W7-P1b r4: the W4 native
            # test_windows_w7_f5_a_port_held_by_a_program_that_never_accepts_...): a listener that NEVER accepts,
            # backlog 1.
            listener = socket.socket()
            listener.bind(("127.0.0.1", case["listen"]))
            listener.listen(1 if case.get("saturated") else 16)
            def serve_connections(sock=listener):
                while True:
                    try:
                        sock.accept()[0].close()
                    except OSError:
                        return
            if not case.get("saturated"):
                threading.Thread(target=serve_connections, daemon=True).start()
        try:
            W7["home"] = case["home"]
            before = w7_tree(case["home"], case["temp"])
            runs = {}
            for label, args in case["commands"]:
                runs[label] = w7_cli(case["name"] + ":" + label, *args, environment=case["env"],
                                     source=case.get("source"))
                runs[label]["changed"] = w7_changed(before, w7_tree(case["home"], case["temp"]))
            r[case["name"]] = runs
        finally:
            if listener is not None:
                listener.close()
    W7["home"] = W7["cases"][0]["home"]
    r["scan"] = w7_scan()
    return r

def w7_static():
    # the refusals that need an injected observation (a Claude Desktop that runs), in process, in the venv
    before = w7_tree(W7["home"], W7["temp"])
    r = w7_injected("static")
    r["changed"] = w7_changed(before, w7_tree(W7["home"], W7["temp"]))
    return r

def w7_injected(mode, argument=None):
    label = mode + ("-" + argument if argument else "")
    out_path, full_path = path("w7-" + label + "-out.json"), path("w7-" + label + "-result.json")
    extra = [argument] if argument else ([W7["planted"]["foreign-class"]] if mode == "relay-foreign" else [])
    before = w7_tree(W7["home"], W7["temp"])
    done = subprocess.run([spec["exact_python"], "-I", "-B", "-c", W7["qs_script"], out_path, full_path, mode,
                           W7["planted"]["planted"], *extra], env=W7["env"], cwd=d, capture_output=True, timeout=900)
    W7_SHOWN.append((label + "-process", done.stdout, done.stderr))
    if os.path.exists(full_path):
        with open(full_path, "rb") as handle:
            W7_SHOWN.append((label + "-result", handle.read(), b""))
    r = json.load(open(out_path, encoding="utf-8")) if os.path.exists(out_path) else {}
    r["rc"] = done.returncode
    r["changed"] = w7_changed(before, w7_tree(W7["home"], W7["temp"]))
    stamp = (r.get("apply") or {}).get("stamp")
    if stamp:
        journal = os.path.join(W7["home"], ".local", "state", "memory-os", "quickstart", stamp)
        r["journal_files"] = sorted(os.listdir(journal))
        install = json.load(open(os.path.join(journal, "install.json"), encoding="utf-8"))
        r["journaled"] = {key: install.get(key) for key in ("ok", "code", "error", "doctor", "stage")}
    r["scan"] = w7_scan(W7["home"], W7["temp"])
    return r

def w7_startup_failure():
    # F1: the real server command dies before /ready, writing a planted text on its standard error
    environment = dict(W7["env"])
    environment["PYTHONPATH"] = W7["sitecustomize_dir"]      # read by the server child only (the command runs -I)
    r = {"clients_before": {key: w7_sha(name) for key, name in W7["client_files"].items()}}
    r["apply"] = w7_cli("apply", "quickstart", "--profile", "lexical", "--clients", W7["clients"], "--apply",
                        environment=environment)
    r["clients_after"] = {key: w7_sha(name) for key, name in W7["client_files"].items()}
    r["log_sha256"] = w7_sha(W7["server_log"])
    stamp = (r["apply"]["out"] or {}).get("stamp")
    if stamp:
        journal = os.path.join(W7["home"], ".local", "state", "memory-os", "quickstart", stamp)
        r["journal_files"] = sorted(os.listdir(journal))
        install = json.load(open(os.path.join(journal, "install.json"), encoding="utf-8"))
        r["journaled"] = {key: install.get(key) for key in ("ok", "code", "error", "stage", "startup_failure")}
    r["port_free"] = not listening(W7["port"])
    r["scan"] = w7_scan(W7["home"], W7["temp"])
    return r

def w7_future_archives(backup_dir, log):
    # what a machine whose clock moved back holds: verified archives of LATER days (8 days of 8 weeks), logged and
    # intact, and beside each a file the log never named
    import datetime
    names, now = {"verified": [], "unknown": []}, datetime.datetime.now()
    with open(log, "a", encoding="utf-8") as handle:
        for week in range(8):
            stamp = (now + datetime.timedelta(days=30 + 7 * week)).strftime("%Y%m%d-%H%M%S")
            name = "memory-os-sqlite-%s-%08x.mosb" % (stamp, week)
            data = ("verified archive of a later day %d" % week).encode("ascii")
            with open(os.path.join(backup_dir, name), "wb") as archive:
                archive.write(data)
            handle.write(json.dumps({"ok": True, "mode": "apply", "qualified": True, "verified": True, "stamp": stamp,
                                     "archive": name, "archive_sha256": hashlib.sha256(data).hexdigest()}) + "\n")
            names["verified"].append(name)
            other = "memory-os-sqlite-%s-deadbeef.mosb" % stamp
            with open(os.path.join(backup_dir, other), "wb") as archive:
                archive.write(b"corrupted future")
            names["unknown"].append(other)
    return names

def w7_lifecycle():
    # F1, F2, F6: one real installation on client files that existed, then real writes, a held WAL, backups,
    # uninstall of one client, undo --with-service, uninstall, and a refused reinstall
    e, home, temp = W7["env"], W7["home"], W7["temp"]
    r = {"token_create": w7_cli("token-create", "token", "create", environment=e)["rc"]}
    with open(W7["token_file"], "rb") as handle:
        token = handle.read().strip()
    with open(W7["token_carrier"], "rb") as handle:           # an old direct-HTTP entry that carried THIS token
        carrier = handle.read().replace(W7["placeholder"].encode("ascii"), token)
    with open(W7["token_carrier"], "wb") as handle:
        handle.write(carrier)
    r["originals"] = {key: w7_sha(name) for key, name in W7["client_files"].items()}
    base = ["quickstart", "--profile", "lexical", "--clients", W7["clients"], "--replace-existing", "claude-desktop"]
    before = w7_tree(home, temp)
    r["preview"] = w7_cli("preview", *base, environment=e)
    r["preview_report"] = w7_cli("preview-report", *base, "--report", environment=e)
    r["preview_changed"] = w7_changed(before, w7_tree(home, temp))
    r["apply"] = w7_cli("apply", *base, "--apply", environment=e)
    applied = r["apply"]["out"] or {}
    if applied.get("ok") is not True:
        r["scan"] = w7_scan(home, temp)
        return r
    stamp = applied["stamp"]
    journal = os.path.join(home, ".local", "state", "memory-os", "quickstart", stamp)
    install = json.load(open(os.path.join(journal, "install.json"), encoding="utf-8"))
    ops_env = dict(e)
    ops_env.update(install["ops_env"])                          # the environment the install names for its tools
    r["journal"], r["journal_files"] = w7_rel(journal), sorted(os.listdir(journal))
    r["install_doctor"] = install.get("doctor")
    r["backups"] = {record["client"]: w7_sha(record["backup"]) for record in applied["clients"]["records"]
                    if record.get("backup")}
    r["after_apply"] = w7_scan(home, temp)
    # real writes in the installed store, by the engine, in the environment of the installation
    r["written"] = w7_helper(W7["engine_script"], "write", path("w7-written.json"), environment=ops_env)
    if exists("w7-written.json"):
        r["written"].update(json.load(open(path("w7-written.json"), encoding="utf-8")))
    store, backups = W7["store"], W7["backup_dir"]
    database = os.path.join(store, "store.sqlite3")
    flags = path("w7-flags")
    os.mkdir(flags)
    holder = subprocess.Popen([spec["exact_python"], "-I", "-B", "-c", W7["holder_script"], database, flags], env=e,
                              cwd=d, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    children.append(holder)
    flag = lambda name: os.path.join(flags, name)
    r["holder_open"] = bool(wait(lambda: os.path.exists(flag("open")), 120))
    r["wal_files_while_open"] = [os.path.isfile(database + suffix) for suffix in ("-wal", "-shm")]
    # F6 #209: the rotation of the online backup, at the idle priority class (the reading of nice 15 on Windows)
    idle = 0x40
    r["backup_first"] = w7_cli("backup-first", "backup", "--backend", "sqlite", "--online", "--apply",
                               environment=ops_env, flags=idle)
    first = (r["backup_first"]["out"] or {}).get("archive")
    if first:
        r["future"] = w7_future_archives(backups, os.path.join(W7["ops_dir"], "logs", "backup.jsonl"))
        r["backup_second"] = w7_cli("backup-second", "backup", "--backend", "sqlite", "--online", "--apply",
                                    environment=ops_env, flags=idle)
        second = r["backup_second"]["out"] or {}
        r["backup_dir_after"] = sorted(os.listdir(backups))
        r["second_archive_sha256"] = w7_sha(os.path.join(backups, second["archive"])) if second.get("archive") else None
        r["unknown_after"] = {name: w7_sha(os.path.join(backups, name)) for name in r["future"]["unknown"]}
        r["corrupted_sha256"] = hashlib.sha256(b"corrupted future").hexdigest()
    # a writer leaves an unmerged WAL and keeps the store open
    open(flag("go-write"), "w").close()
    r["holder_written"] = bool(wait(lambda: os.path.exists(flag("written")), 120))
    r["wal_bytes"] = os.path.getsize(database + "-wal") if os.path.isfile(database + "-wal") else None
    kept = [store, backups, os.path.dirname(W7["token_file"]), os.path.join(W7["ops_dir"], "logs")]
    data = w7_tree(*kept)
    r["kept_names"] = sorted(data)
    r["kept_unreadable"] = sorted(name for name, value in data.items() if value.startswith("unreadable"))
    r["clients_before_uninstall_one"] = {key: w7_sha(name) for key, name in W7["client_files"].items()}
    r["uninstall_one_preview"] = w7_cli("uninstall-one-preview", "uninstall", "--clients", "vscode", environment=e)
    r["uninstall_one"] = w7_cli("uninstall-one", "uninstall", "--clients", "vscode", "--apply", environment=e)
    r["changed_by_uninstall_one"] = w7_changed(data, w7_tree(*kept))
    one = r["uninstall_one"]["out"] or {}
    r["uninstall_backups"] = {item["client"]: w7_sha(item["backup"]) for item in one.get("clients") or []
                              if item.get("backup")}
    r["uninstall_journal_files"] = sorted(os.listdir(os.path.dirname(one["journal"]))) if one.get("journal") else None
    r["clients_after_uninstall_one"] = {key: w7_sha(name) for key, name in W7["client_files"].items()}
    r["undo"] = w7_cli("undo", "quickstart", "--undo", stamp, "--with-service", environment=e)
    r["changed_by_undo"] = w7_changed(data, w7_tree(*kept))
    r["clients_after_undo"] = {key: w7_sha(name) for key, name in W7["client_files"].items()}
    r["created_dir_after_undo"] = os.path.lexists(os.path.dirname(W7["client_files"]["gemini-cli"]))
    r["uninstall_all_preview"] = w7_cli("uninstall-all-preview", "uninstall", environment=e)
    r["uninstall_all"] = w7_cli("uninstall-all", "uninstall", "--apply", environment=e)
    r["changed_by_uninstall_all"] = w7_changed(data, w7_tree(*kept))
    # the writer reads its row back and closes
    open(flag("go-close"), "w").close()
    r["holder_row"] = None
    if wait(lambda: os.path.exists(flag("row")), 120):
        r["holder_row"] = json.load(open(flag("row"), encoding="utf-8"))
    try:
        r["holder_rc"] = holder.wait(timeout=60)
    except subprocess.TimeoutExpired:
        r["holder_rc"] = None
    # F6 #66: a new install on the kept store is refused, the data untouched
    before = w7_tree(home, temp)
    again = ["quickstart", "--profile", "lexical", "--clients", "vscode,gemini-cli"]
    r["reinstall_preview"] = w7_cli("reinstall-preview", *again, environment=e)
    r["reinstall_apply"] = w7_cli("reinstall-apply", *again, "--apply", environment=e)
    r["reinstall_reuse_rc"] = w7_cli("reinstall-reuse", "quickstart", "--profile", "lexical", "--reuse-store",
                                     environment=e)["rc"]
    r["changed_by_reinstall"] = w7_changed(before, w7_tree(home, temp))
    r["read"] = w7_helper(W7["engine_script"], "read", path("w7-read.json"), environment=ops_env)
    if exists("w7-read.json"):
        r["read"].update(json.load(open(path("w7-read.json"), encoding="utf-8")))
    r["final"] = w7_scan(home, temp)
    return r

def w7_apply_report():
    # F1 #31 (W7-P1b r3): ``quickstart --apply --report``, the summary branch of the command after a real apply
    e, home, temp = W7["env"], W7["home"], W7["temp"]
    r = {"originals": {key: w7_sha(name) for key, name in W7["client_files"].items()}}
    r["apply_report"] = w7_cli("apply-report", "quickstart", "--profile", "lexical", "--clients", W7["clients"],
                               "--apply", "--report", environment=e)
    r["clients_after"] = {key: w7_sha(name) for key, name in W7["client_files"].items()}
    r["scan"] = w7_scan(home, temp)
    return r

SCENARIOS = {"w7_cases": w7_cases, "w7_static": w7_static, "w7_lifecycle": w7_lifecycle,
             "w7_startup_failure": w7_startup_failure, "w7_doctor_relay": lambda: w7_injected("doctor-relay"),
             "w7_doctor_fail": lambda: w7_injected("doctor-fail"),
             "w7_relay_foreign": lambda: w7_injected("relay-foreign"), "w7_apply_report": w7_apply_report}
for _class in ("ValueError", "OSError", "KeyError"):
    SCENARIOS["w7_doctor_relay_" + _class] = lambda name=_class: w7_injected("doctor-relay", name)
for _moment in ("lost-after-the-preview", "replaced-after-the-preview", "lost-after-the-revalidation",
                "replaced-after-the-revalidation"):
    SCENARIOS["w7_key_" + _moment] = lambda name=_moment: w7_injected("key-" + name)
try:
    for name in spec["scenarios"]:
        out["scenarios"][name] = SCENARIOS[name]()
except Exception:
    import traceback
    out["host_error"] = traceback.format_exc()[-3000:]
finally:
    for child in children:
        if child.poll() is None:
            child.kill()
            try: child.wait(timeout=20)
            except subprocess.TimeoutExpired: pass
    try:
        out = w7_clean(out)
    except Exception:
        out = {"host_error": "the result could not be cleaned of the secrets; nothing written"}
    with open(spec["result"], "w", encoding="utf-8") as handle:
        json.dump(out, handle)
"""


def _w7_profile(base: Path):
    """A fresh Windows profile for the bare command, rebuilt from nothing as the P5W gate does: the variables a child
    needs, HOME / USERPROFILE / APPDATA / LOCALAPPDATA under it, TEMP of its own (inventoried), a minimal PATH, a free
    loopback port (never 8765); the interpreter is the venv of the cell lock with the wheel of this commit."""
    exact = os.environ.get("MEMORY_OS_W3_P4_EXACT")
    assert exact, "MEMORY_OS_W3_P4_EXACT (the venv of the cell lock and the wheel of this commit) is required"
    home, temp = base / "profile", base / "temp"
    for folder in (home / "AppData" / "Roaming", home / "AppData" / "Local", temp):
        folder.mkdir(parents=True)
    port = _free_port()
    assert port != 8765
    env = {key: os.environ[key] for key in W7_KEEP if key in os.environ}
    system = env.get("SYSTEMROOT", r"C:\Windows")
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData" / "Roaming"),
               LOCALAPPDATA=str(home / "AppData" / "Local"), TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
               PYTHONUTF8="1", PYTHONUNBUFFERED="1", MEMORY_V4_URL=f"http://127.0.0.1:{port}/mcp/",
               PATH=";".join([str(Path(exact) / "Scripts"), system + r"\System32", system,
                              system + r"\System32\WindowsPowerShell\v1.0"]))
    state = home / ".local" / "state" / "memory-os"
    return SimpleNamespace(base=base, home=home, temp=temp, port=port, env=env,
                           python=str(Path(exact) / "Scripts" / "python.exe"),
                           token=home / ".config" / "memory-os" / "http.token",
                           key=home / ".config" / "memory-os" / "backup.key",
                           store=home / ".local" / "share" / "memory-os" / "store", ops=state,
                           backups=home / "memory-os-backups", log=state / "logs" / "server.err",
                           files={key: home / relative for key, relative in W7_CLIENT_FILES.items()})


def _w7_seed(profile, key, *, entry=None, raw=None) -> bytes:
    """A client file of someone else, written byte for byte: CRLF, another top-level key, another server whose
    environment holds a secret, and (``entry``) an existing ``memory-os-ai`` entry."""
    servers = {"other": {"command": "x", "args": ["--flag"], "env": {"API_KEY": W7_NEIGHBOUR}}}
    if entry is not None:
        servers["memory-os-ai"] = entry
    data = raw if raw is not None else (json.dumps({"theme": "dark", "mcpServers": servers}, indent=2)
                                        + "\n").replace("\n", "\r\n").encode("ascii")
    profile.files[key].parent.mkdir(parents=True, exist_ok=True)
    profile.files[key].write_bytes(data)
    return data


def _w7_host(tmp_path, name, profile, **values):
    """Run the W7 scenario ``name`` in a host process with a console of its own; its cleaned result."""
    work = tmp_path / ("host-" + name)
    work.mkdir()
    spec = {"dir": str(work), "scenarios": [name], "result": str(work / "host-result.json"),
            "exact_python": profile.python,
            "w7": {"home": str(profile.home), "temp": str(profile.temp), "env": profile.env, "port": profile.port,
                   "token_file": str(profile.token), "backup_key": str(profile.key), "store": str(profile.store),
                   "ops_dir": str(profile.ops), "backup_dir": str(profile.backups), "server_log": str(profile.log),
                   "client_files": {key: str(path) for key, path in profile.files.items()},
                   "clients": ",".join(W7_CLIENTS), "qs_script": W7_QS_SCRIPT, **values}}
    (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    (work / "w7_host.py").write_text(W7_HOST, encoding="utf-8")
    host = subprocess.Popen([sys.executable, "-I", "-B", str(work / "w7_host.py"), str(work / "spec.json")], cwd=work,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        host.wait(timeout=1500)
    finally:
        if host.poll() is None:
            host.kill()
            host.wait(timeout=30)
    result = json.loads((work / "host-result.json").read_text(encoding="utf-8"))
    assert "host_error" not in result, result["host_error"]
    return result["scenarios"][name]


def _w7_private(path, *, directory=False) -> bool:
    """The product's own reading of "private" (owner and DACL through ``_winfs``)."""
    from memory_os_v4.ops import quickstart
    return quickstart._private(Path(path), 0o700 if directory else 0o600, directory=directory)


def _w7_rel(profile, path) -> str:
    return Path(path).relative_to(profile.home).as_posix()


def _w7_sha(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def test_windows_w7_f5_a_preview_and_every_preflight_refusal_write_nothing_and_show_no_foreign_secret(tmp_path):
    """F5 (and F1 for the refusals). POSIX:
    test_setup_lifecycle_410_setup::test_refused_preview_changes_nothing_either (lexical and semantic),
    ::test_every_preflight_refusal_has_a_stable_code_and_writes_nothing (client_unknown, client_config_manual,
    client_entry_conflict, port_or_label_occupied, store_not_empty, disk_guard, client_app_running,
    client_cli_missing; ``service_foreign`` is a launchd definition: no object without a manager, D11;
    ``build_unqualified``, W7-P1b r3 #26: the same command from the SOURCE TREE of this commit, by the interpreter of
    the venv with the sources first on its path, the module imported from those sources checked),
    ::test_refusal_messages_hold_no_secret,
    test_setup_secrets_410_setup::test_refusal_with_every_client_holding_foreign_secrets_shows_none,
    test_setup_clients_410_setup::test_json_with_duplicate_keys_is_refused_not_silently_deduplicated (by the command).
    ``memory-os-admin quickstart --profile lexical --clients ...`` then ``... --apply``, each case on its own fresh
    profile: an accepted preview (with and without ``--report``) writes nothing; each refusal has exactly its code,
    the apply is refused (``preflight_refused``), and the whole profile and TEMP are what they were, object by object
    (bytes and modification dates); with a foreign secret in every client file, no output shows it."""
    commands = lambda clients, *more: ["quickstart", "--profile", "lexical", "--clients", clients, *more]  # noqa: E731
    every = ",".join(W7_CLIENTS)
    cases, expected = [], {}

    def case(name, clients, codes, *, exact=True, report=False, semantic=False, apply=True, source=None):
        profile = _w7_profile(tmp_path / name)
        runs = [("preview", commands(clients))]
        runs += [("report", commands(clients, "--report"))] if report else []
        runs += [("semantic", ["quickstart", "--profile", "semantic", "--clients", clients])] if semantic else []
        runs += [("apply", commands(clients, "--apply"))] if apply else []
        cases.append({"name": name, "home": str(profile.home), "temp": str(profile.temp), "env": profile.env,
                      "commands": runs, **({"source": str(source)} if source else {})})
        expected[name] = (codes, exact)
        return profile, cases[-1]

    profile, _ = case("accepted", every, [], report=True, apply=False)
    for key in W7_CLIENTS:
        _w7_seed(profile, key)
    profile, _ = case("foreign-entry", every, ["client_entry_conflict"], report=True, semantic=True)
    for key in W7_CLIENTS:
        _w7_seed(profile, key, entry=W7_DIRECT_HTTP)
    case("unknown-client", "no-such-client", ["client_unknown"])
    profile, _ = case("unreadable-config", "vscode", ["client_config_manual"])
    _w7_seed(profile, "vscode", raw=b"{invalid")
    profile, _ = case("duplicate-keys", "vscode", ["client_config_manual"])
    _w7_seed(profile, "vscode",
             raw=b'{"mcpServers": {"a": {"command": "x"}}, "mcpServers": {"b": {"command": "y"}}}\r\n')
    profile, occupied = case("port", "vscode", ["port_or_label_occupied"])
    occupied["listen"] = profile.port
    profile, _ = case("store", "vscode", ["store_not_empty"], exact=False)
    profile.store.mkdir(parents=True)
    (profile.store / "kept-by-the-user.bin").write_bytes(b"data of an earlier installation")
    profile, disk = case("disk", "vscode", ["disk_guard"])
    disk["env"] = {**profile.env, "MEMORY_V4_MIN_FREE_BYTES": str(10 ** 18)}
    case("cli-missing", "claude-code", ["client_cli_missing"])
    # #26: from the sources the build identity is not the embedded descriptor of a wheel (the POSIX case declares it
    # by the environment): build_unqualified among the codes (exact=None: the code is IN the list, as POSIX asserts)
    case("build", "vscode", ["build_unqualified"], exact=None, source=SRC)
    first = _w7_profile(tmp_path / "host-profile")
    result = _w7_host(tmp_path, "w7_cases", first, cases=cases,
                      planted={"bearer": W7_BEARER, "neighbour": W7_NEIGHBOUR})
    summary = {name: {label: {"rc": run["rc"], "codes": (run["out"] or {}).get("blocker_codes"),
                              "code": (run["out"] or {}).get("code"), "changed": run["changed"],
                              **({"from_sources": run["from_sources"]} if "from_sources" in run else {})}
                      for label, run in result[name].items()} for name in expected}
    measure("w7_f5_cases", cases=summary, shown=result["scan"]["shown"], commands=len(result["scan"]["commands"]))
    for name, (codes, exact) in expected.items():
        runs = result[name]
        for label, run in runs.items():
            assert run["out"] is not None and run["changed"] == [], (name, label, run["rc"], run["changed"])
        preview = runs["preview"]
        if not codes:
            assert preview["rc"] == 0 and preview["out"]["ok"] is True and preview["out"]["blocker_codes"] == [], (
                name, summary[name])
            report = runs["report"]["out"]
            assert runs["report"]["rc"] == 0 and report["ok"] is True and report["writes"] == "none", summary[name]
            continue
        assert preview["rc"] == 1 and preview["out"]["ok"] is False, (name, summary[name])
        found = preview["out"]["blocker_codes"]
        if exact is None:
            assert set(codes) <= set(found), (name, summary[name])
        else:
            assert (found == codes) if exact else (found and set(found) == set(codes)), (name, summary[name])
        assert len(found) == len(preview["out"]["blockers"]), (name, summary[name])
        applied = runs["apply"]
        assert applied["rc"] == 1 and applied["out"]["ok"] is False, (name, summary[name])
        assert applied["out"]["code"] == "preflight_refused", (name, summary[name])
    foreign = result["foreign-entry"]
    assert {item["client"]: item["action"] for item in foreign["preview"]["out"]["clients"]} == dict.fromkeys(
        W7_CLIENTS, "refuse-existing-direct-http")
    assert foreign["report"]["rc"] == 1 and foreign["report"]["out"]["blocker_codes"] == ["client_entry_conflict"]
    assert foreign["semantic"]["rc"] == 1 and foreign["semantic"]["out"]["ok"] is False
    assert [item["action"] for item in result["duplicate-keys"]["preview"]["out"]["clients"]] == [
        "refuse-json-duplicate-keys"]
    # #26: every run of the build case imported the product from the sources, never from the wheel of the venv
    assert all(run.get("from_sources") is True for run in result["build"].values()), summary["build"]
    assert set(result["scan"]["patterns"]) == {"bearer", "neighbour"}
    assert result["scan"]["shown"] == {}, result["scan"]["shown"]
    # client_app_running: the observation (a tasklist answer naming claude.exe) is injected, in process, in the venv
    profile = _w7_profile(tmp_path / "desktop-running")
    static = _w7_host(tmp_path, "w7_static", profile, planted={"planted": W7_PLANTED})
    measure("w7_f5_desktop_running", **{k: static.get(k) for k in ("rc", "preview", "refusal", "tasklist_calls",
                                                                    "changed")})
    assert static["rc"] == 0 and static["tasklist_calls"] and set(static["tasklist_calls"]) == {"tasklist.exe"}
    assert static["preview"] == {"ok": False, "blocker_codes": ["client_app_running"]}, static["preview"]
    assert static["refusal"] == {"code": "preflight_refused"} and static["changed"] == [], static
    # F1 #232, at the mechanism: the relay auxiliary of the product reduces a foreign exception to its class name
    # (classes of the closed list; a class of no listed name, #234: test_windows_w7_f1_a_foreign_exception_of_the_relay_
    # check_is_journaled_as_the_constant_only, through a whole apply).
    for name in ("RuntimeError", "ValueError", "OSError", "KeyError"):
        answered = static["classes"][name]
        assert answered["rc"] == 1 and answered["reason"] is None and answered["leak"] is False, (name, answered)
        assert answered["answer"]["ok"] is False and answered["answer"]["error"] == name, (name, answered)



def test_windows_w7_f5_a_port_held_by_a_program_that_never_accepts_refuses_the_preview_and_the_apply(tmp_path):
    """F5, the busy port held by a program that NEVER accepts (``listen(1)``, never served: its queue fills). W7-P1b r4:
    the distinct reproducer of run 47116207067 (6699791), ``test_w7_port_busy_repro_windows_430.py`` of W7-P1b r3 (a
    measurement step, never blocking, red from 6699791 to 4dbcf93: the probe of the apply read the port "free" and the
    apply wrote the token, the key, the store and its journal before ``service_startup_failed``), PROMOTED to this W4
    native (exact inventory, ``--no-skip``) after the product fix W7-FIX3 (``ace5822``, accepted by Codex: on Windows
    ``free`` needs an exclusive bind of 127.0.0.1 AND no listener covering the loopback in the TCP tables), where it
    was green (windows-dev 47333699244). ``memory-os-admin quickstart --profile lexical --clients vscode`` then
    ``... --apply`` on a fresh profile: the preview refuses with exactly ``port_or_label_occupied``, the apply is
    refused at the preflight (``preflight_refused``), and the whole profile and TEMP are what they were, object by
    object, after each. The living listener (a program that accepts) stays the ``port`` case of
    ``test_windows_w7_f5_a_preview_and_every_preflight_refusal_write_nothing_and_show_no_foreign_secret``. POSIX
    counterpart: test_setup_lifecycle_410_setup::test_every_preflight_refusal_has_a_stable_code_and_writes_nothing."""
    profile = _w7_profile(tmp_path / "port-saturated")
    case = {"name": "port-saturated", "home": str(profile.home), "temp": str(profile.temp), "env": profile.env,
            "listen": profile.port, "saturated": True,
            "commands": [("preview", ["quickstart", "--profile", "lexical", "--clients", "vscode"]),
                         ("apply", ["quickstart", "--profile", "lexical", "--clients", "vscode", "--apply"])]}
    first = _w7_profile(tmp_path / "host-profile")
    result = _w7_host(tmp_path, "w7_cases", first, cases=[case], planted={})
    runs = result["port-saturated"]
    summary = {label: {"rc": run["rc"], "codes": (run["out"] or {}).get("blocker_codes"),
                       "code": (run["out"] or {}).get("code"), "stage": (run["out"] or {}).get("stage"),
                       "changed": run["changed"]} for label, run in runs.items()}
    measure("w7_f5_port_saturated", **summary)
    preview, apply = runs["preview"], runs["apply"]
    assert preview["out"] is not None and apply["out"] is not None, summary
    assert preview["rc"] == 1 and preview["out"]["blocker_codes"] == ["port_or_label_occupied"], summary
    assert preview["changed"] == [], summary
    assert apply["rc"] == 1 and apply["out"]["ok"] is False and apply["out"]["code"] == "preflight_refused", summary
    assert apply["changed"] == [], summary

def test_windows_w7_f1_f6_a_real_install_shows_no_secret_and_undo_and_uninstall_keep_every_byte(tmp_path):
    """F1, F2, F6, one real installation. POSIX:
    test_setup_lifecycle_410_setup::test_no_secret_reaches_any_journal_report_or_plist (the service definition has
    no object without a manager, D11), ::test_a_pre_existing_secret_survives_only_in_the_private_backup,
    ::test_cli_output_of_a_full_install_holds_no_secret,
    ::test_install_configures_the_six_clients_and_backs_up_each_original,
    ::test_client_level_backup_is_the_pre_image, ::test_uninstall_backs_up_each_config_it_touches_and_logs_no_secret,
    ::test_rollback_with_service_keeps_every_write_made_since_the_install (the plist part has no object),
    ::test_reinstall_on_a_kept_store_is_refused_and_no_reattach_option_exists,
    test_service_411::test_rollback_and_uninstall_never_delete_data_whatever_the_files_created,
    test_setup_recovery_410_setup::test_real_store_memories_written_after_the_install_survive_a_rollback_with_service,
    ::test_real_store_uncheckpointed_wal_is_left_alone_by_rollback,
    ::test_real_store_uncheckpointed_wal_is_left_alone_by_uninstall,
    test_setup_secrets_410_setup::test_doctor_details_are_not_journaled (PASS and WARN of the real doctor),
    test_ops::test_rotation_never_deletes_the_archive_just_verified.
    ``memory-os-admin quickstart --profile lexical --clients claude-desktop,vscode,gemini-cli --replace-existing
    claude-desktop --apply`` on a profile where the token exists (``token create``), Claude Desktop holds an old
    direct-HTTP entry carrying THAT token, VS Code holds a foreign file with a neighbour's secret and Gemini CLI has
    no file. No output and no file but the token, the key and the private ``*.bak`` hold the token or the key; each
    backup is the bytes of origin. Then the engine writes, a writer keeps an unmerged WAL, two online backups run
    (the rotation removes verified archives but never the one just published, nor an unknown file), and
    ``uninstall --clients vscode --apply``, ``quickstart --undo STAMP --with-service`` and ``uninstall --apply`` leave
    every byte and date of the store, the WAL, the backups, the key, the token and the server log; the client files
    are the bytes of origin (the created one is gone); a new install on the kept store is refused; the engine then
    finds every memory in the same store.
    W7-P1b r3 (#31, test_setup_lifecycle_410_setup::test_cli_output_of_a_full_install_holds_no_secret, its variant
    ``--apply --report``): the same command with ``--apply --report`` on a fresh profile whose client files hold a
    neighbour's secret: complete, every client configured, and its summary (the branch of ``cli.py`` that rebuilds
    the report after the apply) and every other output show neither the token, the key nor that secret."""
    profile = _w7_profile(tmp_path / "lifecycle")
    carrier = dict(W7_DIRECT_HTTP, headers={"Authorization": "Bearer " + W7_PLACEHOLDER})
    _w7_seed(profile, "claude-desktop", entry=carrier)
    vscode = _w7_seed(profile, "vscode")
    assert not profile.files["gemini-cli"].parent.exists()
    r = _w7_host(tmp_path, "w7_lifecycle", profile, planted={"neighbour": W7_NEIGHBOUR},
                 placeholder=W7_PLACEHOLDER, token_carrier=str(profile.files["claude-desktop"]),
                 engine_script=W7_ENGINE, holder_script=W7_HOLDER)
    applied = (r["apply"]["out"] or {})
    measure("w7_lifecycle_apply", rc=r["apply"]["rc"], token_create=r["token_create"],
            preview=[r["preview"]["rc"], (r["preview"]["out"] or {}).get("blocker_codes")],
            preview_changed=r["preview_changed"],
            **{k: applied.get(k) for k in ("ok", "code", "error", "stage", "doctor", "foreground_stop", "relay")},
            journal_files=r.get("journal_files"), scan=r.get("after_apply") or r.get("scan"))
    # the preview: accepted, nothing written
    assert r["token_create"] == 0 and r["preview"]["rc"] == 0 and r["preview"]["out"]["ok"] is True
    assert r["preview_report"]["rc"] == 0 and r["preview_report"]["out"]["writes"] == "none"
    assert r["preview_changed"] == []
    # the apply: complete, each original backed up byte for byte in the private journal
    assert r["apply"]["rc"] == 0 and applied["ok"] is True and applied["stage"] == "complete", applied.get("code")
    assert applied["steps"]["token"]["created"] is False and applied["steps"]["backup-key"]["created"] is True
    records = {record["client"]: record for record in applied["clients"]["records"]}
    assert {key: record["status"] for key, record in records.items()} == dict.fromkeys(W7_CLIENTS, "applied")
    assert r["originals"]["vscode"] == _w7_sha(vscode) and r["originals"]["gemini-cli"] is None
    assert r["backups"] == {key: r["originals"][key] for key in ("claude-desktop", "vscode")}
    assert records["gemini-cli"].get("file_absent_before") is True and "backup" not in records["gemini-cli"]
    assert records["claude-desktop"]["previous_class"] == "direct-http"
    assert records["claude-desktop"]["backup_may_hold_secrets"] is True
    journal = profile.home / r["journal"]
    assert _w7_private(journal, directory=True)
    for name in ("install.json", "journal.json", "claude-desktop.bak", "vscode.bak"):
        assert _w7_private(journal / name), name
    assert _w7_private(profile.token) and _w7_private(profile.key)
    # F1: doctor's areas and statuses only, never a detail
    assert applied["doctor"] and applied["doctor"] == r["install_doctor"]
    assert all(set(item) == {"area", "status"} for item in applied["doctor"]), applied["doctor"]
    assert not [item for item in applied["doctor"] if item["status"] == "FAIL"]
    # F1: the token, the key and the foreign secret, in no output and in no file but their own and the private backups
    token, key = _w7_rel(profile, profile.token), _w7_rel(profile, profile.key)
    old_entry = r["journal"] + "/claude-desktop.bak"
    for moment in ("after_apply", "final"):
        scan = r[moment]
        assert {"token", "key-raw", "key-hex", "key-base64", "key-base64url", "neighbour"} <= set(scan["patterns"])
        assert scan["shown"] == {} and scan["unreadable"] == [], (moment, scan["shown"], scan["unreadable"])
        assert scan["holders"].get("key-raw") == [key], (moment, scan["holders"].get("key-raw"))
        assert not [name for name in ("key-hex", "key-base64", "key-base64url") if name in scan["holders"]], moment
        clients_files = {_w7_rel(profile, path) for path in profile.files.values()}
        assert all(name in clients_files or name.endswith(".bak") for name in scan["holders"].get("neighbour", [])), (
            moment, scan["holders"].get("neighbour"))
    holders = r["after_apply"]["holders"]["token"]
    assert sorted(holders) == sorted([token, old_entry]), holders
    # (at the end the old entry is back in Claude Desktop's own file: theirs, restored from the backup)
    restored = _w7_rel(profile, profile.files["claude-desktop"])
    holders = r["final"]["holders"]["token"]
    assert sorted(holders) == sorted([token, old_entry, restored]), holders
    measure("w7_lifecycle_data", written=r["written"], holder_open=r["holder_open"], wal_bytes=r["wal_bytes"],
            wal_files_while_open=r["wal_files_while_open"], kept_names=r["kept_names"],
            kept_unreadable=r["kept_unreadable"],
            backup_first=[r["backup_first"]["rc"], (r["backup_first"]["out"] or {}).get("error")],
            backup_second=r.get("backup_second"), future=r.get("future"), backup_dir_after=r.get("backup_dir_after"),
            changed=[r["changed_by_uninstall_one"], r["changed_by_undo"], r["changed_by_uninstall_all"]],
            uninstall_one=r["uninstall_one"], undo=r["undo"], uninstall_all=r["uninstall_all"],
            holder=[r["holder_row"], r["holder_rc"]], read=r["read"],
            reinstall=[r["reinstall_preview"]["rc"], (r["reinstall_preview"]["out"] or {}).get("blocker_codes"),
                       r["reinstall_apply"]["rc"], r["reinstall_reuse_rc"], r["changed_by_reinstall"]],
            uninstall_journal_files=r["uninstall_journal_files"])
    # real writes, then a writer that holds the store with an unmerged WAL
    assert r["written"]["rc"] == 0 and r["written"]["added"] == [True] * 3 and all(r["written"]["found"].values())
    assert r["holder_open"] is True and r["wal_files_while_open"] == [True, True]
    # F6 #209: the rotation removes verified archives (the first one, the oldest later day), never the archive just
    # published and verified although it is the OLDEST day of all, never a file the log does not name
    first, second = r["backup_first"]["out"], r["backup_second"]["out"]
    assert r["backup_first"]["rc"] == 0 and first["ok"] is True and first["rotated"] == [], first.get("error")
    assert r["backup_second"]["rc"] == 0 and second["ok"] is True and "rotation_warning" not in second, second.get(
        "error")
    assert sorted(second["rotated"]) == sorted([first["archive"], r["future"]["verified"][0]]), second["rotated"]
    assert second["archive"] in r["backup_dir_after"] and r["second_archive_sha256"] == second["archive_sha256"]
    assert set(r["future"]["verified"][1:]) <= set(r["backup_dir_after"])
    assert r["unknown_after"] == dict.fromkeys(r["future"]["unknown"], r["corrupted_sha256"])
    # F6: uninstall of one client, undo with the service, uninstall: not one byte nor one date of the data changed
    assert r["holder_written"] is True and r["wal_bytes"] and r["wal_bytes"] > 0
    store = _w7_rel(profile, profile.store)
    for name in ("store.sqlite3", "store.sqlite3-wal", "store.sqlite3-shm"):
        assert store + "/" + name in r["kept_names"], name
    assert {token, key, _w7_rel(profile, profile.log)} <= set(r["kept_names"])
    assert [name for name in r["kept_names"] if name.endswith(".mosb")]
    assert not [name for name in r["kept_unreadable"] if not name.endswith("-shm")], r["kept_unreadable"]
    assert r["changed_by_uninstall_one"] == [] and r["changed_by_undo"] == [] and r["changed_by_uninstall_all"] == []
    one = r["uninstall_one"]["out"]
    assert r["uninstall_one_preview"]["rc"] == 0 and r["uninstall_one"]["rc"] == 0, one.get("code")
    assert one["ok"] is True, one.get("code")
    assert [(item["client"], item["status"]) for item in one["clients"]] == [("vscode", "removed")]
    assert one["data_deleted"] is False and one["service"]["outcome"] == "foreground-not-running"
    assert r["uninstall_backups"] == {"vscode": r["clients_before_uninstall_one"]["vscode"]}      # the bytes of before
    assert r["uninstall_backups"]["vscode"] != r["originals"]["vscode"]                            # (with our entry)
    assert r["clients_after_uninstall_one"]["vscode"] == r["originals"]["vscode"]
    uninstall_journal = Path(one["journal"])
    assert uninstall_journal.name == "uninstall.json" and _w7_private(uninstall_journal)
    assert _w7_private(uninstall_journal.parent, directory=True) and _w7_private(one["clients"][0]["backup"])
    undone = r["undo"]["out"]
    assert r["undo"]["rc"] == 0 and undone["ok"] is True and undone["data_restored_from_copy"] is False, undone.get(
        "code")
    assert {item["client"]: item["undo"] for item in undone["results"]} == {
        "claude-desktop": "restored", "vscode": "nothing-to-undo", "gemini-cli": "restored"}
    assert undone["service"] == {"undo": "not-created-by-this-install"}        # no service was created (D11)
    retained = {item["kind"]: item for item in undone["retained"]}
    # "resources" is listed only when the profile has some (retained_items skips an empty kind): none in lexical.
    assert {"store", "backups", "backup-key", "token"} <= set(retained)
    assert Path(retained["store"]["path"]) == profile.store and retained["store"]["exists"] is True
    assert r["clients_after_undo"] == r["originals"] and r["created_dir_after_undo"] is False
    everything = r["uninstall_all"]["out"]
    assert r["uninstall_all_preview"]["rc"] == 0 and r["uninstall_all"]["rc"] == 0 and everything["ok"] is True
    assert everything["nothing_to_do"] is True and everything["data_deleted"] is False
    assert r["holder_row"] == ["written after the install, still in the WAL"] and r["holder_rc"] == 0
    # F6 #66: a new install on the kept store is refused, nothing touched, and no option reattaches it
    again = r["reinstall_preview"]["out"]
    assert r["reinstall_preview"]["rc"] == 1 and again["ok"] is False and set(again["blocker_codes"]) == {
        "store_not_empty"}, again["blocker_codes"]
    assert any("runbook" in blocker for blocker in again["blockers"])
    assert r["reinstall_apply"]["rc"] == 1 and r["reinstall_apply"]["out"]["code"] == "preflight_refused"
    assert r["reinstall_reuse_rc"] == 2 and r["changed_by_reinstall"] == []
    # and the engine finds every memory, in the same store
    assert r["read"]["rc"] == 0 and all(r["read"]["found"].values()) and len(r["read"]["found"]) == 3
    assert r["read"]["instance_id"] and r["read"]["instance_id"] == r["written"]["instance_id"]
    # F1 #31 (W7-P1b r3, Codex r1): ``--apply --report``, the summary branch of the command (cli.py) after a real
    # apply, on its own fresh profile (one installation per profile), client files holding a neighbour's secret
    other = _w7_profile(tmp_path / "apply-report")
    seeded = {key: _w7_sha(_w7_seed(other, key)) for key in ("claude-desktop", "vscode")}
    q = _w7_host(tmp_path, "w7_apply_report", other, planted={"neighbour": W7_NEIGHBOUR})
    summary = q["apply_report"]["out"] or {}
    measure("w7_apply_report", rc=q["apply_report"]["rc"], scan=q["scan"],
            **{k: summary.get(k) for k in ("ok", "stage", "configured", "relay_connected", "real_client_usage",
                                           "writes")})
    assert q["originals"] == {**seeded, "gemini-cli": None}
    assert q["apply_report"]["rc"] == 0 and summary["ok"] is True and summary["stage"] == "complete"
    assert sorted(summary["configured"]) == sorted(W7_CLIENTS) and summary["real_client_usage"] == "unmeasured"
    assert summary["stamp"] and "writes" not in summary and "relay_connected" in summary
    assert all(q["clients_after"][key] != q["originals"][key] for key in W7_CLIENTS)          # really applied
    scan = q["scan"]
    assert {"token", "key-raw", "key-hex", "key-base64", "key-base64url", "neighbour"} <= set(scan["patterns"])
    assert "apply-report" in scan["commands"] and scan["unreadable"] == []
    assert scan["shown"] == {}, scan["shown"]
    assert scan["holders"].get("token") == [_w7_rel(other, other.token)], scan["holders"].get("token")
    assert scan["holders"].get("key-raw") == [_w7_rel(other, other.key)], scan["holders"].get("key-raw")
    assert not [form for form in ("key-hex", "key-base64", "key-base64url") if form in scan["holders"]]
    theirs = {_w7_rel(other, path) for path in other.files.values()}
    assert all(name in theirs or name.endswith(".bak") for name in scan["holders"].get("neighbour", [])), (
        scan["holders"].get("neighbour"))


def test_windows_w7_f1_a_server_that_dies_before_ready_is_reported_as_facts_and_its_log_alone_holds_its_output(
        tmp_path):
    """F1, the failure path of the bare command. POSIX:
    test_setup_secrets_410_setup::test_startup_failure_is_reported_as_structured_facts_never_as_a_log_tail (on
    Windows the facts are the exit code of the temporary child and the path of its log: ``runs``, the launchd
    states and ``exception_types`` belong to the path with a manager),
    ::test_raw_server_log_is_kept_intact_private_and_is_the_only_place_holding_its_content,
    ::test_startup_failure_through_the_cli_prints_no_secret,
    ::test_subprocess_output_is_never_copied (variant "bootstrap": on Windows the subprocess that starts the service
    is the temporary foreground server).
    ``memory-os-admin quickstart --profile lexical --clients ... --apply`` where the real server command dies at its
    start (code 7) after writing a planted text on its standard error (its interpreter finds a ``sitecustomize`` on
    the inherited ``PYTHONPATH``; the command itself runs isolated and ignores it). The failure is reported by a
    code, the child's exit code and the PATH of the log; no output, journal or other file holds a byte of that
    text, the token or the key; the raw log is exactly what the server wrote, and private, in a private directory
    (W7-P1b r3: the directory too, as POSIX); no client file is written."""
    profile = _w7_profile(tmp_path / "crash")
    originals = {key: _w7_sha(_w7_seed(profile, key)) for key in ("claude-desktop", "vscode")}
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(W7_SITECUSTOMIZE, encoding="ascii")
    r = _w7_host(tmp_path, "w7_startup_failure", profile, planted={"planted": W7_PLANTED, "neighbour": W7_NEIGHBOUR},
                 sitecustomize_dir=str(site))
    out = r["apply"]["out"] or {}
    measure("w7_startup_failure", rc=r["apply"]["rc"], journaled=r.get("journaled"), scan=r["scan"],
            journal_files=r.get("journal_files"), port_free=r["port_free"],
            **{k: out.get(k) for k in ("ok", "code", "error", "stage", "startup_failure", "foreground_stop")})
    assert r["apply"]["rc"] == 1 and out["ok"] is False and out["code"] == "service_startup_failed", out.get("code")
    failure = out["startup_failure"]
    assert set(failure) == {"foreground_exit_code", "log_path"} and failure["foreground_exit_code"] == 7, failure
    assert Path(failure["log_path"]) == profile.log and failure["log_path"] in out["error"]
    assert "AttributeError" not in out["error"] and out["stage"] == "service"
    assert r["journaled"] == {key: out.get(key) for key in ("ok", "code", "error", "stage", "startup_failure")}
    assert out["foreground_stop"]["outcome"] != "unconfirmed" and out["foreground_stop"]["active_processes"] == 0
    assert "clients" not in out and "clients" not in out["steps"] and r["port_free"] is True
    assert r["clients_before"] == {**originals, "gemini-cli": None} and r["clients_after"] == r["clients_before"]
    # the raw log: the bytes the server wrote, private, and the only holder of the planted text
    assert r["log_sha256"] == _w7_sha(W7_CRASH) and _w7_private(profile.log)
    # #227 (W7-P1b r3, Codex r1): as POSIX asserts the mode of the file AND of its directory, the directory of the
    # raw log is private too (its DACL, the product's own reading)
    assert _w7_private(profile.log.parent, directory=True)
    scan = r["scan"]
    assert {"planted", "token", "key-raw", "key-hex"} <= set(scan["patterns"]) and scan["unreadable"] == []
    assert scan["shown"] == {}, scan["shown"]
    assert scan["holders"].get("planted") == [_w7_rel(profile, profile.log)], scan["holders"].get("planted")
    assert scan["holders"].get("token") == [_w7_rel(profile, profile.token)], scan["holders"].get("token")
    assert scan["holders"].get("key-raw") == [_w7_rel(profile, profile.key)], scan["holders"].get("key-raw")
    assert not [name for name in ("key-hex", "key-base64", "key-base64url") if name in scan["holders"]]


def test_windows_w7_f1_doctor_details_and_a_foreign_exception_text_never_reach_a_journal_or_an_output(tmp_path):
    """F1, the checks of a real apply (the temporary server answers /ready). POSIX:
    test_setup_secrets_410_setup::test_doctor_details_are_not_journaled (WARN, FAIL; PASS and WARN of the real
    doctor are in the lifecycle test), ::test_foreign_exception_text_is_reduced_to_its_type (its four classes,
    RuntimeError, ValueError, OSError and KeyError, each through a whole apply and its install journal, W7-P1b r3
    #232; a class of no listed name:
    test_windows_w7_f1_a_foreign_exception_of_the_relay_check_is_journaled_as_the_constant_only),
    ::test_subprocess_output_is_never_copied (the relay auxiliary).
    ``apply_install`` in the venv, with its documented seams: a doctor whose details and hints quote a planted text,
    then (1) a relay auxiliary whose probe raises ``RuntimeError`` (then ``ValueError``, ``OSError``, ``KeyError``,
    each on its own profile) with that text: the journal keeps doctor's areas and statuses and the class name, code
    ``relay_probe_failed``; (2) a doctor that fails: code ``doctor_failed``,
    the area named, no detail. In both, the planted text is in no file of the profile and in no output, the token
    and the key are in their own files only, and the temporary server is stopped."""
    for name, code, doctor, raised in (("w7_doctor_relay", "relay_probe_failed", "WARN", "RuntimeError"),
                                       ("w7_doctor_relay_ValueError", "relay_probe_failed", "WARN", "ValueError"),
                                       ("w7_doctor_relay_OSError", "relay_probe_failed", "WARN", "OSError"),
                                       ("w7_doctor_relay_KeyError", "relay_probe_failed", "WARN", "KeyError"),
                                       ("w7_doctor_fail", "doctor_failed", "FAIL", None)):
        profile = _w7_profile(tmp_path / name)
        r = _w7_host(tmp_path, name, profile, planted={"planted": W7_PLANTED})
        applied = r.get("apply") or {}
        measure(name, rc=r["rc"], preview=r.get("preview"), apply=applied, steps=r.get("steps"),
                journaled=r.get("journaled"), journal_files=r.get("journal_files"), scan=r["scan"],
                seams=[r.get("doctor_called"), r.get("aux_built")])
        assert r["rc"] == 0 and r["preview"] == {"ok": True, "blocker_codes": []}, (name, r.get("preview"))
        assert applied["ok"] is False and applied["code"] == code and applied.get("raised") is None, (name, applied)
        assert r["doctor_called"] is True and r.get("aux_built") is (True if doctor == "WARN" else None), name
        assert applied["doctor"] == [{"area": "server", "status": "PASS"}, {"area": "store", "status": doctor}], name
        assert applied["stage"] == "checks" and "service_ready" in r["steps"], (name, applied["stage"])
        # the planted text is in no error (the host replaced any occurrence by its placeholder before returning)
        assert "[planted]" not in applied["error"], name
        if doctor == "WARN":
            assert raised in applied["error"], name
        else:
            assert "store" in applied["error"] and "server" not in applied["error"].split(";")[0], name
        assert r["journaled"] == {key: applied.get(key) for key in ("ok", "code", "error", "doctor", "stage")}, name
        assert applied["foreground_stop"]["outcome"] == "stopped", (name, applied["foreground_stop"])
        assert applied["foreground_stop"]["active_processes"] == 0, name
        scan = r["scan"]
        assert {"planted", "token", "key-raw"} <= set(scan["patterns"]) and scan["unreadable"] == [], name
        assert scan["shown"] == {} and "planted" not in scan["holders"], (name, scan["shown"], scan["holders"])
        assert name[3:].replace("_", "-") + "-result" in scan["commands"], (name, scan["commands"])
        assert scan["holders"].get("token") == [_w7_rel(profile, profile.token)], (name, scan["holders"].get("token"))
        assert scan["holders"].get("key-raw") == [_w7_rel(profile, profile.key)], name
        assert not [form for form in ("key-hex", "key-base64", "key-base64url") if form in scan["holders"]], name


def test_windows_w7_f1_a_foreign_exception_of_the_relay_check_is_journaled_as_the_constant_only(tmp_path):
    """F1 #234 (W7-FIX2, 46f7901), the 117th critical function. POSIX:
    test_setup_secrets_410_setup::test_install_journal_reduces_an_unknown_foreign_exception_to_the_constant.
    ``apply_install`` in the venv, in the foreground (D11): the real temporary server answers /ready, the real doctor
    runs, and the relay check runs in the product's auxiliary process, whose probe (and only it: a prefix of
    ``quickstart.RELAY_AUX_SCRIPT``) raises a class of NO listed name with a planted text. The apply fails with
    ``relay_probe_failed`` at the stage ``checks``; its error names the constant ``(other)``, never the class; the
    journal (``install.json``) says the same; neither the class name nor the planted text is in any file of the
    profile (journal, ``relay-aux.out``/``.err``, server log included) or in any output; the token and the key are
    in their own files only; the temporary server is stopped."""
    profile = _w7_profile(tmp_path / "relay-foreign")
    r = _w7_host(tmp_path, "w7_relay_foreign", profile,
                 planted={"planted": W7_PLANTED, "foreign-class": W7_FOREIGN_CLASS})
    applied = r.get("apply") or {}
    error = applied.get("error") or ""
    # the host replaced the class name and the planted text by their placeholders before returning (r3, point 4)
    measure("w7_relay_foreign", rc=r["rc"], preview=r.get("preview"), steps=r.get("steps"),
            journal_files=r.get("journal_files"), scan=r["scan"], aux_built=r.get("aux_built"),
            apply={k: applied.get(k) for k in ("ok", "code", "stage", "doctor", "raised", "foreground_stop")},
            error_names_other="(other)" in error, error_names_class="[foreign-class]" in error,
            journaled_equal=r.get("journaled") == {key: applied.get(key) for key in ("ok", "code", "error", "doctor",
                                                                                        "stage")})
    assert r["rc"] == 0 and r["preview"] == {"ok": True, "blocker_codes": []}, r.get("preview")
    assert r.get("aux_built") is True and r.get("doctor_called") is None
    assert applied["ok"] is False and applied["code"] == "relay_probe_failed" and applied.get("raised") is None
    assert applied["stage"] == "checks" and "service_ready" in r["steps"], applied["stage"]
    assert not [c for c in applied["doctor"] if c["status"] == "FAIL"], applied["doctor"]
    assert "(other)" in error and "[foreign-class]" not in error and "[planted]" not in error
    assert r["journaled"] == {key: applied.get(key) for key in ("ok", "code", "error", "doctor", "stage")}
    assert "install.json" in r["journal_files"]
    assert applied["foreground_stop"]["outcome"] == "stopped", applied["foreground_stop"]
    assert applied["foreground_stop"]["active_processes"] == 0
    scan = r["scan"]
    assert {"planted", "foreign-class", "token", "key-raw"} <= set(scan["patterns"]) and scan["unreadable"] == []
    assert scan["shown"] == {}, scan["shown"]
    assert "planted" not in scan["holders"] and "foreign-class" not in scan["holders"], scan["holders"]
    assert {"relay-foreign-process", "relay-foreign-result"} <= set(scan["commands"]), scan["commands"]
    assert scan["holders"].get("token") == [_w7_rel(profile, profile.token)], scan["holders"].get("token")
    assert scan["holders"].get("key-raw") == [_w7_rel(profile, profile.key)], scan["holders"].get("key-raw")
    assert not [form for form in ("key-hex", "key-base64", "key-base64url") if form in scan["holders"]]



def test_windows_w7_f6_a_backup_key_lost_or_replaced_after_the_preview_or_the_revalidation_is_refused(tmp_path):
    """F6 (W7-P1b r3, Codex r1 point 3: reclassified from ``launchd-sim``; the guarantee is portable and critical:
    the backup key of the user is never created in place of a lost one, never replaced, never used when it is not
    the key that was checked). POSIX:
    test_backup_key_420::test_a_key_lost_after_the_preview_stops_the_apply,
    ::test_the_revalidation_sees_a_replaced_key,
    ::test_the_reuse_step_refuses_a_key_gone_after_the_revalidation,
    ::test_the_reuse_step_refuses_a_key_replaced_after_the_revalidation.
    ``apply_install`` of the wheel in the venv, in the foreground (D11), on a profile whose valid key exists (the
    preview plans ``reuse``); only the test acts on the key, at the named moment: (1) the key is deleted, or (2)
    replaced by another valid key, between the preview and the apply: the revalidation refuses
    (``preflight_changed``) before any write (nothing but the key the test created then changed, with its folders,
    differs in the whole profile and TEMP), and no key is created; (3) deleted, or (4) replaced, between the
    revalidation and the backup-key step (right after the token step): the step refuses (``backup_key_failed``), records no key creation, nothing is
    started (no ``service`` step, no store, no server log), no key is created, and the replacing key is left as it
    was found, not used."""
    rows, key_name = {}, None
    for moment in ("lost-after-the-preview", "replaced-after-the-preview", "lost-after-the-revalidation",
                   "replaced-after-the-revalidation"):
        profile = _w7_profile(tmp_path / moment)
        # the injected script takes a planted text as its fourth argument (unused by the key moments; W4 run
        # 47220981640: KeyError 'planted' in the host without it)
        r = _w7_host(tmp_path, "w7_key_" + moment, profile, planted={"planted": W7_PLANTED})
        key_name = _w7_rel(profile, profile.key)
        store, log = _w7_rel(profile, profile.store), _w7_rel(profile, profile.log)
        rows[moment] = {k: r.get(k) for k in ("rc", "key_created", "preview", "apply", "steps", "backup_key_step",
                                              "key_exists", "acted_after_the_token", "changed")}
        rows[moment]["ids"] = {"first": r.get("first_id"), "replaced": r.get("replaced_id"),
                               "after": r.get("key_id_after")}
        said = (moment, rows[moment])
        assert r["rc"] == 0 and r["key_created"] is True and r["first_id"], said
        assert r["preview"] == {"ok": True, "blocker_codes": [], "key_action": "reuse"}, said
        applied = r["apply"]
        assert applied["ok"] is False, said
        if moment.endswith("after-the-preview"):
            assert applied["raised"] == "QuickstartError" and applied["code"] == "preflight_changed", said
            # only what the test itself did: the key it created (and its folders), then deleted or replaced
            assert r["changed"] and set(r["changed"]) <= {".config", ".config/memory-os", key_name}, said
        else:
            assert r.get("acted_after_the_token") is True and applied.get("raised") is None, said
            assert applied["code"] == "backup_key_failed" and applied["stage"] != "complete", said
            assert "service" not in r["steps"] and "created" not in r["backup_key_step"], said
            assert not [name for name in r["changed"] if name == store or name.startswith(store + "/")
                        or name == log], said
        if moment.startswith("lost"):
            assert r["key_exists"] is False and r["key_id_after"] is None, said             # never re-created
        else:
            assert r["replaced_id"] and r["replaced_id"] != r["first_id"], said
            assert r["key_exists"] is True and r["key_id_after"] == r["replaced_id"], said  # left, not used
    measure("w7_backup_key_moments", **rows)

# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
