"""4.3.0, W7-FIX3: two Windows defects of the product, measured by W7-P1b r3 and fixed (contract 4.3.0 §8, #227, port).

- #227 (F1, ``ops/quickstart.py``, ``_apply_foreground``): on Windows the store and ``<ops_dir>/logs`` were created by
  ``Path.mkdir(mode=0o700)``, which sets no DACL there: the directory of the raw server log was not private
  (``_winfs.is_private``), and an existing directory whose DACL was widened was written into silently. Now both are
  created by ``_winfs.makedirs_private`` (private DACL set at creation, read back), and an EXISTING one may be used
  only when it is private, or (Windows, a directory made before, e.g. inheriting the DACL of the profile) owned by
  this user with NO right at all to anyone but this user, SYSTEM and Administrators (H1) on a path that passes the
  anchor rule of the backup key path; otherwise (an ACE for another account, another owner, a link or a reparse point,
  not a directory) it is refused, named, before anything is written: by the preview's preflight (``private_directory_unsafe``), again by the
  revalidation of the apply (``preflight_changed``, before the journal), and once more right before the creation
  (``preflight_changed``). POSIX: ``Path.mkdir(mode=0o700)`` unchanged (``_apply_foreground`` and the preflight of a
  foreground install are reached on Windows only).
- Busy port (``ops/service.py``, ``port_state``): on Windows a listener whose accept queue is full (it never accepts)
  refuses the next connection, so ``ECONNREFUSED`` alone read "free" and the apply wrote the token, the key and the
  store before ``service_startup_failed``. Now, on Windows only, a refused connection is ``free`` only when an
  EXCLUSIVE bind of ``127.0.0.1:<port>`` (``SO_EXCLUSIVEADDRUSE``, never ``listen``, closed at once) succeeds:
  ``WSAEADDRINUSE`` -> ``listening`` (the port is held), ``WSAEACCES`` or any other failure -> ``unknown``. POSIX: the
  reading is unchanged (no bind).

Groups, as in the other 4.3.0 Windows modules:

- ``test_decision_*`` (every system): the port reading with Windows simulated (fake sockets); the preflight of the
  directories and ``_apply_foreground`` on the real file system (POSIX: mode bits; Windows: DACLs).
- ``test_windows_*`` (Windows only, collected by the P1 gate of ``windows-cell``, no step variable): a listener whose
  queue is full, on ``127.0.0.1``, ``0.0.0.0`` and ``::1``, an excluded port range when the runner has one, a really
  free port; a real uvicorn server (the library and the bind of ``serve``) stopped after connections it closed itself
  (TIME_WAIT on its port): the port is free at the first probe; widened, foreign-owned and junction directories.
  Each prints its measures on a line starting ``W7FIX3-MEASURE``.

Nothing secret is involved. The tests of the OTHER system are not collected at all (removed at the end of this module),
never skipped.
"""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time

from memory_os_v4 import _winfs
from memory_os_v4.ops import quickstart as qs
from memory_os_v4.ops import service as managers

WINDOWS = os.name == "nt"
WSAEACCES, WSAEADDRINUSE = 10013, 10048
SYSTEM32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
CODE = "private_directory_unsafe"


def measure(name, **values):
    print("W7FIX3-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True, default=str), flush=True)


# ------------------------------------------------------------------------------------------------ the port (decisions)
class _Probe:
    """``socket.socket`` of ``ops/service.py`` replaced: the first socket answers the connection (``connect``), the
    next ones the exclusive bind (``bind``). Every call is recorded per socket."""

    def __init__(self, book, connect, bind):
        self.book, self.connect, self.bind_answer, self.calls = book, connect, bind, []
        book.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append(("close",))
        return False

    def settimeout(self, seconds):
        self.calls.append(("settimeout",))

    def setblocking(self, flag):
        self.calls.append(("setblocking", flag))

    def fileno(self):
        return -1

    def getsockopt(self, level, option):
        return self.connect

    def connect_ex(self, address):
        self.calls.append(("connect_ex", address))
        return self.connect

    def setsockopt(self, level, option, value):
        self.calls.append(("setsockopt", level, option, value))

    def bind(self, address):
        self.calls.append(("bind", address))
        if isinstance(self.bind_answer, BaseException):
            raise self.bind_answer


def _fake(monkeypatch, *, connect, bind=None):
    book = []
    monkeypatch.setattr(managers.socket, "socket", lambda *args: _Probe(book, connect, bind))
    return book


def test_decision_w7fix3_on_windows_a_refused_connection_is_free_only_when_an_exclusive_bind_succeeds(monkeypatch):
    """Windows simulated: ECONNREFUSED then the exclusive bind of 127.0.0.1 (option set before the bind, no listen, the
    socket closed at once): success -> free; WSAEADDRINUSE -> listening (held); WSAEACCES, another error, an exception
    or no SO_EXCLUSIVEADDRUSE -> unknown, never free. A connection that is not refused opens no second socket. POSIX
    (the real value of WINDOWS there): the reading is the connection alone, never a bind."""
    exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", -5)
    monkeypatch.setattr(managers.socket, "SO_EXCLUSIVEADDRUSE", exclusive, raising=False)
    monkeypatch.setattr(managers._winfs, "WINDOWS", True)
    answers = {"free": None, "listening": OSError(WSAEADDRINUSE, "in use"),
               "unknown": OSError(WSAEACCES, "access denied")}
    seen = {}
    for expected, bind in answers.items():
        book = _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=bind)
        seen[expected] = managers.port_state(43219)
        assert len(book) == 2, (expected, [p.calls for p in book])
        assert book[1].calls == [("setsockopt", socket.SOL_SOCKET, exclusive, 1), ("bind", ("127.0.0.1", 43219)),
                                 ("close",)], book[1].calls
        assert ("close",) in book[0].calls and book[0].calls.index(("close",)) == len(book[0].calls) - 1
    assert seen == {"free": "free", "listening": "listening", "unknown": "unknown"}, seen
    assert qs._port_state(43219) == "unknown"      # the reader of quickstart is the same reading (last answer: EACCES)
    for bind in (OSError(errno.EADDRNOTAVAIL, "x"), OSError(10049, "x"), OverflowError("x"), ValueError("x")):
        _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=bind)
        assert managers.port_state(43219) == "unknown", bind
    for connect, state in ((0, "listening"), (errno.ETIMEDOUT, "unknown"), (errno.EACCES, "unknown")):
        book = _fake(monkeypatch, connect=connect, bind=None)
        assert managers.port_state(43219) == state and len(book) == 1, connect
    monkeypatch.delattr(managers.socket, "SO_EXCLUSIVEADDRUSE", raising=False)
    book = _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=None)
    assert managers.port_state(43219) == "unknown" and not any(c[0] == "bind" for p in book for c in p.calls)
    # POSIX: the reading of 4.1.1 exactly (one socket, a connection, no bind)
    monkeypatch.setattr(managers._winfs, "WINDOWS", False)
    book = _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=OSError(WSAEADDRINUSE, "in use"))
    assert managers.port_state(43219) == "free" and len(book) == 1
    assert [c[0] for c in book[0].calls] == ["settimeout", "connect_ex", "close"]


# ------------------------------------------------------------------------------------------------- #227 (decisions)
def _widened(path: Path) -> Path:
    """A directory that may NOT be used: POSIX mode 0755; Windows a plain ``os.mkdir`` given an ACE that lets Everyone
    READ it (a right, even read only, to an account outside this user, SYSTEM and Administrators)."""
    path.mkdir(parents=True)
    if WINDOWS:
        _icacls(path, "/grant", "*S-1-1-0:(OI)(CI)(RX)")
    else:
        path.chmod(0o755)
    assert not qs._private(path, 0o700, directory=True)
    return path


def _inherited(path: Path) -> Path:
    """Windows only: a plain ``os.mkdir`` under a directory of this user: its DACL is inherited (not the private one),
    and gives rights to this user, SYSTEM and Administrators only (the DACL of a profile)."""
    path.mkdir(parents=True)
    assert not qs._private(path, 0o700, directory=True)
    return path


def _icacls(*args):
    result = subprocess.run([str(SYSTEM32 / "icacls.exe"), *[str(a) for a in args]], capture_output=True, text=True,
                            timeout=60)
    assert result.returncode == 0, (args[1:], result.returncode)


def _private_dir(path: Path) -> Path:
    _winfs.makedirs_private(path)
    assert qs._private(path, 0o700, directory=True)
    return path


def _link_dir(link: Path, target: Path) -> Path:
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    assert _winfs.is_link(link)
    return link


def _settings(tmp_path):
    from types import SimpleNamespace
    return SimpleNamespace(port=41999, store_dir=tmp_path / "store", ops_dir=tmp_path / "ops")


def _preflight(settings):
    """The preflight of a foreground install as ``prepare`` runs it on Windows (port free): ``_foreground_preflight``
    then, since W7-FIX3, ``_foreground_private_directories`` (absent before: nothing more is checked)."""
    blocked = []

    def block(code, message):
        blocked.append((code, message))
    qs._foreground_preflight(block, settings, {"port_state": "free"})
    getattr(qs, "_foreground_private_directories", lambda block, settings: None)(block, settings)
    return blocked


def test_decision_w7fix3_the_preview_refuses_an_existing_store_or_logs_directory_that_is_not_private(tmp_path):
    """#227, preflight of a foreground install: absent or private -> nothing; Windows: made before under the profile
    (inherited DACL: this user, SYSTEM, Administrators) -> nothing; widened (POSIX 0755, Windows an ACE for Everyone,
    read only), a link (junction), or not a directory -> ``private_directory_unsafe`` naming the path; a non-empty
    store is left to ``store_not_empty`` (one refusal per directory)."""
    cases = {}
    names = ["absent", "private", "logs-widened", "store-widened", "store-full-widened", "logs-link", "logs-file"]
    if WINDOWS:
        names += ["logs-inherited", "store-inherited"]
    for name in names:
        base = tmp_path / name
        base.mkdir()
        settings = _settings(base)
        logs = settings.ops_dir / "logs"
        if name == "private":
            _private_dir(settings.store_dir)
            _private_dir(logs)
        elif name == "logs-widened":
            _widened(logs)
        elif name == "store-widened":
            _widened(settings.store_dir)
        elif name == "store-full-widened":
            (_widened(settings.store_dir) / "kept.bin").write_bytes(b"x")
        elif name == "logs-link":
            _private_dir(settings.ops_dir)
            _link_dir(logs, _private_dir(base / "elsewhere"))
        elif name == "logs-file":
            settings.ops_dir.mkdir()
            logs.write_bytes(b"")
        elif name == "logs-inherited":
            _inherited(logs)
        elif name == "store-inherited":
            _inherited(settings.store_dir)
        cases[name] = _preflight(settings)
    measure("w7fix3_preflight_directories", cases={k: [c for c, _ in v] for k, v in cases.items()})
    assert cases["absent"] == [] and cases["private"] == []
    # Windows: a directory made before under the profile (inherited DACL: this user, SYSTEM, Administrators) is usable
    assert cases.get("logs-inherited", []) == [] and cases.get("store-inherited", []) == [], cases
    assert [code for code, _ in cases["store-full-widened"]] == ["store_not_empty"], cases["store-full-widened"]
    for name, path in (("logs-widened", "ops/logs"), ("store-widened", "store"), ("logs-link", "ops/logs"),
                       ("logs-file", "ops/logs")):
        assert [code for code, _ in cases[name]] == [CODE], (name, cases[name])
        assert str(tmp_path / name / Path(path)) in cases[name][0][1], name


def _apply(monkeypatch, tmp_path):
    from test_service_windows_430 import _apply_foreground
    return _apply_foreground(monkeypatch, tmp_path, responder=101)


def test_decision_w7fix3_apply_foreground_creates_private_directories_and_refuses_a_widened_one(monkeypatch,
                                                                                               tmp_path):
    """#227 at the apply (``_apply_foreground``): fresh -> the store and ``logs`` are private directories, the log a
    private file; an existing widened ``logs`` or store, or a link -> ``preflight_changed`` BEFORE anything: no child
    started, no log, the store not created, the widened directory left as it was (empty)."""
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    box, progress, foreground, _, _ = _apply(monkeypatch, fresh)
    assert "error" not in box, box.get("error")
    assert qs._private(fresh / "store", 0o700, directory=True)
    assert qs._private(fresh / "ops" / "logs", 0o700, directory=True)
    assert qs._private(fresh / "ops" / "logs" / "server.err", 0o600)
    if WINDOWS:
        kept = tmp_path / "inherited"
        kept.mkdir()
        logs = _inherited(kept / "ops" / "logs")
        before = _winfs.security_of(path=logs)
        box, _, foreground, _, _ = _apply(monkeypatch, kept)
        assert "error" not in box and "child" in foreground, box.get("error")
        assert (logs / "server.err").is_file() and qs._private(logs / "server.err", 0o600)
        assert _winfs.security_of(path=logs) == before          # an ACL is never changed by the product
    refused = {}
    for name in ("logs-widened", "store-widened", "logs-link"):
        base = tmp_path / name
        base.mkdir()
        if name == "logs-widened":
            target = _widened(base / "ops" / "logs")
        elif name == "store-widened":
            target = _widened(base / "store")
        else:
            target = _link_dir(_private_dir(base / "ops") / "logs", _private_dir(base / "elsewhere"))
        box, progress, foreground, _, _ = _apply(monkeypatch, base)
        error = box.get("error")
        refused[name] = getattr(error, "code", type(error).__name__ if error else None)
        assert isinstance(error, qs.QuickstartError) and error.code == "preflight_changed", (name, error)
        assert "child" not in foreground and "service" not in progress["steps"], name
        assert not (base / "ops" / "logs" / "server.err").exists() and not (base / "elsewhere" / "server.err").exists()
        assert sorted(p.name for p in target.iterdir()) == [], name
        if name != "store-widened":
            assert not (base / "store").exists(), name
    measure("w7fix3_apply_directories", refused=refused)


# --------------------------------------------------------------------------------------------- natives (Windows only)
def _connect_until_refused(port, holders, attempts=24):
    """Connections kept open until Windows refuses the next one (the accept queue is full); True once refused."""
    for _ in range(attempts):
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.settimeout(4.0)
        try:
            client.connect(("127.0.0.1", port))
        except ConnectionRefusedError:
            client.close()
            return True
        except OSError:
            client.close()
            return False
        holders.append(client)
    return False


def _serve_bind_succeeds(port) -> bool:
    """What ``serve`` does (uvicorn through asyncio on Windows: a default bind of 127.0.0.1, no option, then listen)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(("127.0.0.1", port))
            server.listen(16)
        return True
    except OSError:
        return False


def _raw_binds(port) -> dict:
    out = {}
    for name, option in (("exclusive", getattr(socket, "SO_EXCLUSIVEADDRUSE", None)), ("default", None)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                if option is not None:
                    probe.setsockopt(socket.SOL_SOCKET, option, 1)
                probe.bind(("127.0.0.1", port))
            out[name] = "ok"
        except OSError as exc:
            out[name] = getattr(exc, "winerror", None) or exc.errno
    return out


def _excluded_ranges() -> list:
    """``netsh int ipv4 show excludedportrange protocol=tcp``: (start, end) pairs, or [] when there is none."""
    try:
        out = subprocess.run([str(SYSTEM32 / "netsh.exe"), "int", "ipv4", "show", "excludedportrange",
                              "protocol=tcp"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    ranges = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            ranges.append((int(parts[0]), int(parts[1])))
    return ranges


def test_windows_w7fix3_a_listener_whose_queue_is_full_is_never_free_and_a_free_port_stays_free():
    """The busy port of run 47116207067, natively: a listener that never accepts (backlog 1) on 127.0.0.1, its queue
    filled until Windows REFUSES the next connection (the connection alone reads "free", precondition): ``port_state``
    is ``listening``, never free. Controls: a really free port is ``free`` and ``serve``'s bind succeeds right after
    the probe; the same full queue on 0.0.0.0 and on ::1: whenever the reading is ``free``, ``serve``'s own bind of
    127.0.0.1 succeeds (``free`` never announces a failing start); a port of an excluded range (when the runner has
    one) is never free."""
    results = {}
    with socket.socket() as finder:
        finder.bind(("127.0.0.1", 0))
        port = finder.getsockname()[1]
    started = time.monotonic()
    results["free"] = managers.port_state(port)
    results["free_seconds"] = round(time.monotonic() - started, 3)
    results["free_then_serve_bind"] = _serve_bind_succeeds(port)
    assert results["free"] == "free" and results["free_then_serve_bind"], results
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::1")):
        holders = []
        listener = socket.socket(family, socket.SOCK_STREAM)
        try:
            try:
                listener.bind((address, port))
                listener.listen(1)
            except OSError as exc:                     # e.g. no IPv6 on the runner: measured, not assumed
                results[address] = {"listener_error": getattr(exc, "winerror", None) or exc.errno}
                continue
            refused = _connect_until_refused(port, holders) if address != "::1" else None
            connection_alone = managers.port_state_stepped(port, timeout=4.0)
            state = managers.port_state(port)
            results[address] = {"held_connections": len(holders), "refused": refused,
                                "connection_alone": connection_alone, "state": state, "binds": _raw_binds(port),
                                # while the holder is still there: would serve's own bind succeed?
                                "serve_bind_while_held": _serve_bind_succeeds(port) if state == "free" else None}
        finally:
            for client in holders:
                client.close()
            listener.close()
    ranges = _excluded_ranges()
    excluded, probes = None, 0
    for start, end in ranges:
        for candidate in range(start, min(end, start + 2) + 1):
            probes += 1
            if probes <= 5 and candidate != 8765 and managers.port_state_stepped(candidate, timeout=4.0) == "free":
                excluded = {"port": candidate, "state": managers.port_state(candidate),
                            "binds": _raw_binds(candidate)}
                break
        if excluded or probes > 5:
            break
    results["excluded_ranges"] = len(ranges)
    results["excluded"] = excluded
    measure("w7fix3_busy_port", **results)
    loopback = results["127.0.0.1"]
    assert loopback["refused"] and loopback["connection_alone"] == "free", loopback      # the defect's precondition
    assert loopback["state"] == "listening", loopback
    for address in ("0.0.0.0", "::1"):
        held = results[address]
        assert "listener_error" in held or held["state"] != "free" or held["serve_bind_while_held"], (address, held)
    assert excluded is None or excluded["state"] != "free", excluded


UVICORN_SERVER = r'''
import sys
import uvicorn

port = int(sys.argv[1])
server = None


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] != "http":
        return
    if scope["path"] == "/stop":
        server.should_exit = True
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"text/plain"), (b"content-length", b"2"), (b"connection", b"close")]})
    await send({"type": "http.response.body", "body": b"ok"})


server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
server.run()
'''


def _request(port, path="/"):
    """One HTTP request; the client waits for the SERVER to close first (its side then holds TIME_WAIT)."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii"))
        data = b""
        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            data += chunk
    return data.startswith(b"HTTP/1.1 200")


def _time_wait_on(port) -> int:
    """TIME_WAIT connections whose LOCAL address is 127.0.0.1:<port> (the server's side), from ``netstat -an``."""
    out = subprocess.run([str(SYSTEM32 / "NETSTAT.EXE"), "-an", "-p", "TCP"], capture_output=True, text=True,
                         timeout=30).stdout
    return sum(1 for line in out.splitlines()
               if len(line.split()) >= 4 and line.split()[1] == f"127.0.0.1:{port}" and line.split()[3] == "TIME_WAIT")


def test_windows_w7fix3_the_port_of_a_stopped_server_is_free_at_the_first_probe_despite_time_wait(tmp_path):
    """TIME_WAIT after a stop (``_stop_foreground`` probes the port once, right after the stop): a real uvicorn server
    (``serve``'s library and bind: asyncio, a default bind of 127.0.0.1) answers requests it closes ITSELF (server-side
    TIME_WAIT on its port, counted by netstat: precondition), stops gracefully (``should_exit``, as on its stop
    signal); the FIRST ``port_state`` after its exit is ``free``, and so is every probe of the next 3 s. This test is
    the guard of the fix's own risk (a false "occupied"): the base read "free" already."""
    with socket.socket() as finder:
        finder.bind(("127.0.0.1", 0))
        port = finder.getsockname()[1]
    script = tmp_path / "w7fix3_uvicorn.py"
    script.write_text(UVICORN_SERVER, encoding="ascii")
    log = open(tmp_path / "server.log", "wb")
    process = subprocess.Popen([sys.executable, "-I", "-B", str(script), str(port)], stdout=log,
                               stderr=subprocess.STDOUT)
    log.close()
    out = {}
    try:
        deadline = time.monotonic() + 60
        while managers.port_state_stepped(port, timeout=1.0) != "listening":
            assert process.poll() is None and time.monotonic() < deadline, "the server did not start"
            time.sleep(0.2)
        out["answers"] = [_request(port) for _ in range(5)]
        out["time_wait_before_stop"] = _time_wait_on(port)
        try:
            _request(port, "/stop")
        except OSError:
            pass                                       # the stop itself is judged by the exit code below
        out["exit_code"] = process.wait(timeout=30)
        started = time.monotonic()
        out["first"] = managers.port_state(port)
        out["first_seconds"] = round(time.monotonic() - started, 3)
        out["time_wait_at_probe"] = _time_wait_on(port)
        out["binds"] = _raw_binds(port)
        series, until = [], time.monotonic() + 3.0
        while time.monotonic() < until:
            series.append(managers.port_state(port))
        out["next"] = sorted(set(series))
        out["next_count"] = len(series)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=30)
    measure("w7fix3_time_wait", **out)
    assert out["answers"] == [True] * 5 and out["exit_code"] == 0, out
    assert out["time_wait_before_stop"] >= 1 and out["time_wait_at_probe"] >= 1, out          # the precondition
    assert out["first"] == "free" and out["next"] == ["free"], out


def test_windows_w7fix3_widened_foreign_and_junction_directories_are_refused_before_anything_is_written(
        monkeypatch, tmp_path):
    """#227 natively, on real DACLs, as ``logs`` and as the store: a private directory then given an ACE for Everyone,
    one owned by BUILTIN\\Users, a junction: the preflight names each (``private_directory_unsafe``) and
    ``_apply_foreground`` refuses each (``preflight_changed``) before starting anything, writing nothing. A directory
    made before under the profile (plain ``mkdir``: DACL inherited, this user, SYSTEM, Administrators) is used as it
    is, its DACL never changed. Fresh, both are created with the private DACL (``_winfs.is_private``)."""
    measured = {}
    for where in ("logs", "store"):
        for kind in ("everyone", "users-owner", "junction", "inherited"):
            base = tmp_path / f"{where}-{kind}"
            base.mkdir()
            settings = _settings(base)
            target = settings.ops_dir / "logs" if where == "logs" else settings.store_dir
            if kind == "inherited":
                _inherited(target)
            elif kind == "junction":
                if not target.parent.exists():
                    _private_dir(target.parent)
                _link_dir(target, _private_dir(base / "elsewhere"))
            else:
                _private_dir(target)
                if kind == "everyone":
                    _icacls(target, "/grant", "*S-1-1-0:(OI)(CI)(M)")
                else:
                    _icacls(target, "/setowner", "*S-1-5-32-545")
            assert not qs._private(target, 0o700, directory=True), (where, kind)
            before = _winfs.security_of(path=target) if kind != "junction" else None
            blocked = _preflight(settings)
            box, progress, foreground, _, _ = _apply(monkeypatch, base)
            error = box.get("error")
            measured[f"{where}-{kind}"] = {"preflight": [c for c, _ in blocked], "apply": getattr(error, "code", None),
                                           "owner_of_target": (before or {}).get("owner")}
            if kind == "inherited":
                assert blocked == [] and error is None and "child" in foreground, (where, kind, blocked, error)
                assert (base / "ops" / "logs" / "server.err").is_file()
                assert _winfs.security_of(path=target) == before, (where, kind)
                continue
            assert [c for c, _ in blocked] == [CODE] and str(target) in blocked[0][1], (where, kind, blocked)
            assert isinstance(error, qs.QuickstartError) and error.code == "preflight_changed", (where, kind, error)
            assert "child" not in foreground and "service" not in progress["steps"], (where, kind)
            assert not any(p.name == "server.err" for p in base.rglob("*")), (where, kind)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    box, _, _, _, _ = _apply(monkeypatch, fresh)
    for path in (fresh / "store", fresh / "ops" / "logs"):
        info = path.lstat()
        assert stat.S_ISDIR(info.st_mode) and _winfs.is_private(info, mode=0o700, path=path), path
    measured["fresh"] = "error" not in box
    measure("w7fix3_directories_native", **measured)
    assert "error" not in box, box.get("error")


# The tests of the other system are not collected at all (as in the other 4.3.0 Windows modules): no skip.
if not WINDOWS:
    for _name in [name for name in globals() if name.startswith("test_windows_")]:
        globals().pop(_name)
    globals().pop("_name", None)
