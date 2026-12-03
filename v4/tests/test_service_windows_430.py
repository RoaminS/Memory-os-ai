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
    import threading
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
    threading.Timer(0.3, lambda: foreground.setdefault("interrupted", []).append(2)).start()
    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        quickstart._foreground_aux(foreground, "relay", ["aux"], workdir=tmp_path / "run", step=0.1)
    assert time.monotonic() - began <= 0.3 + 0.1 + 0.4 and job.terminated == 1 and job.closed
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
    (tmp_path / "refusal").mkdir()
    box, _, _ = _aux(monkeypatch, tmp_path / "refusal", _Aux(code=1, lines=[json.dumps(
        {"ok": False, "code": "relay_version", "error": "Relay handshake version differs"})]))
    assert box["error"].code == "relay_version" and "handshake" in str(box["error"])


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


def test_decision_req5_a_read_only_call_is_abandoned_within_one_step_of_ctrl_c():
    """``_foreground_call`` (readiness, doctor: read only): a recorded Ctrl+C is raised within one step."""
    import threading
    from memory_os_v4.ops import quickstart
    foreground = {}
    threading.Timer(0.3, lambda: foreground.setdefault("interrupted", []).append(2)).start()
    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        quickstart._foreground_call(foreground, time.sleep, 10)
    assert time.monotonic() - began <= 0.3 + quickstart.FOREGROUND_STEP + 0.3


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
QS_SCRIPT = r"""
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
    assert free_seconds < managers.WINDOWS_PORT_PROBE_SECONDS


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
    assert 0 <= product_delay <= 0.75 and product["handler_at"] < product["ended"] - 0.5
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


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
