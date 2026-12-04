"""4.3.0, W7-FIX3: two Windows defects of the product, measured by W7-P1b r3 and fixed (contract 4.3.0 §8, #227, port).

- #227 (F1, ``ops/quickstart.py``, ``_apply_foreground``): on Windows the store and ``<ops_dir>/logs`` were created by
  ``Path.mkdir(mode=0o700)``, which sets no DACL there: the directory of the raw server log was not private
  (``_winfs.is_private``), and an existing directory whose DACL was widened was written into silently. Now both are
  created by ``_winfs.makedirs_private`` (private DACL set at creation, read back), and an EXISTING one may be used
  only with that private protected DACL (strict rule, Romain 2026-12-04: no exception for a DACL inherited from the
  profile), a path that passes the anchor rule of the backup key path, and no right, effective or inheritable, to
  anyone else; otherwise (an ACE for another account, another owner, a link or a reparse point, an inherited DACL,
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
# Strict rule (Romain, 2026-12-04): an existing store or logs directory is used ONLY with the private protected DACL of
# _winfs (and the anchor rule); a DACL inherited from the profile, or an owner that is only TokenOwner, is refused.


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
    tables = []
    monkeypatch.setattr(managers._winfs, "tcp_listeners", lambda port: tables.append(port) or [], raising=False)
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
    assert tables == [43219]                       # the tables are read only after a successful exclusive bind
    assert qs._port_state(43219) == "unknown"      # the reader of quickstart is the same reading (last answer: EACCES)
    for bind in (OSError(errno.EADDRNOTAVAIL, "x"), OSError(10049, "x"), OverflowError("x"), ValueError("x")):
        _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=bind)
        assert managers.port_state(43219) == "unknown", bind
    for connect, state in ((0, "listening"), (errno.ETIMEDOUT, "unknown"), (errno.EACCES, "unknown")):
        book = _fake(monkeypatch, connect=connect, bind=None)
        assert managers.port_state(43219) == state and len(book) == 1, connect
    # Codex r1: a successful bind is not enough; a LISTENER covering the loopback in the system's tables -> listening
    v4, v6 = (lambda a: socket.inet_aton(a)), (lambda a: socket.inet_pton(socket.AF_INET6, a))
    for listeners, state in (([v4("0.0.0.0")], "listening"), ([v6("::")], "listening"), ([v6("::1")], "listening"),
                             ([v4("127.0.0.1")], "listening"), ([v6("::ffff:127.0.0.1")], "listening"),
                             ([v4("192.0.2.7")], "free"), ([v6("2001:db8::1")], "free"), ([], "free"),
                             (None, "unknown"), ([b"bad"], "listening")):
        monkeypatch.setattr(managers._winfs, "tcp_listeners", lambda port, answer=listeners: answer, raising=False)
        _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=None)
        assert managers.port_state(43219) == state, (listeners, state)
    monkeypatch.delattr(managers.socket, "SO_EXCLUSIVEADDRUSE", raising=False)
    book = _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=None)
    assert managers.port_state(43219) == "unknown" and not any(c[0] == "bind" for p in book for c in p.calls)
    # POSIX: the reading of 4.1.1 exactly (one socket, a connection, no bind)
    monkeypatch.setattr(managers._winfs, "WINDOWS", False)
    book = _fake(monkeypatch, connect=errno.ECONNREFUSED, bind=OSError(WSAEADDRINUSE, "in use"))
    assert managers.port_state(43219) == "free" and len(book) == 1
    assert [c[0] for c in book[0].calls] == ["settimeout", "connect_ex", "close"]


def test_decision_w7fix3_the_tcp_listener_tables_are_parsed_exactly():
    """``_winfs.parse_tcp_listeners`` on built MIB_TCPTABLE_OWNER_PID / MIB_TCP6TABLE_OWNER_PID buffers: LISTEN rows only
    (state 2), the port read in network byte order, the address bytes as they are; a truncated table raises
    (``tcp_listeners`` then answers None: ``unknown``, never "no listener"). Off Windows ``tcp_listeners`` is None."""
    import struct

    def port_dword(port):
        return struct.unpack("<I", struct.pack(">H", port) + b"\0\0")[0]
    v4_rows = [(2, socket.inet_aton("0.0.0.0"), 50123), (5, socket.inet_aton("127.0.0.1"), 50123),
               (2, socket.inet_aton("127.0.0.1"), 8)]
    data = struct.pack("<I", len(v4_rows)) + b"".join(
        struct.pack("<IIIIII", state, struct.unpack("<I", address)[0], port_dword(port), 0, 0, 4)
        for state, address, port in v4_rows)
    assert _winfs.parse_tcp_listeners(data, ipv6=False) == [(socket.inet_aton("0.0.0.0"), 50123),
                                                            (socket.inet_aton("127.0.0.1"), 8)]
    any6, one6 = socket.inet_pton(socket.AF_INET6, "::"), socket.inet_pton(socket.AF_INET6, "::1")
    rows6 = [(any6, 50123, 2), (one6, 50124, 2), (one6, 50123, 11)]
    data6 = struct.pack("<I", len(rows6)) + b"".join(
        address + struct.pack("<II", 0, port_dword(port)) + bytes(16) + struct.pack("<IIII", 0, 0, state, 9)
        for address, port, state in rows6)
    assert _winfs.parse_tcp_listeners(data6, ipv6=True) == [(any6, 50123), (one6, 50124)]
    for broken, ipv6 in ((b"", False), (data[:-1], False), (data6[:-3], True), (struct.pack("<I", 1), True)):
        try:
            _winfs.parse_tcp_listeners(broken, ipv6=ipv6)
        except ValueError:
            continue
        raise AssertionError(("not refused", len(broken), ipv6))
    if not WINDOWS:
        assert _winfs.tcp_listeners(50123) is None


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


def _unreadable(path: Path) -> Path:
    """Its listing denied: POSIX mode 000; Windows a DENY of ``list folder`` (RD) to Everyone."""
    if WINDOWS:
        _icacls(path, "/deny", "*S-1-1-0:(RD)")
    else:
        path.chmod(0)
    return path


def _readable(path: Path) -> None:
    if WINDOWS:
        _icacls(path, "/remove:d", "*S-1-1-0")
    else:
        path.chmod(0o700)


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
    (inherited DACL: this user, SYSTEM, Administrators) -> refused (strict rule); widened (POSIX 0755, Windows an ACE for Everyone,
    read only), a link (junction), not a directory (a file, as ``logs`` or as the store), an unreadable store (its
    listing denied) -> ``private_directory_unsafe`` naming the path, never an exception (Codex r1: the path is
    qualified before any listing); a non-empty store is left to ``store_not_empty`` (one refusal per directory).""" 
    cases = {}
    names = ["absent", "private", "logs-widened", "store-widened", "store-full-widened", "logs-link", "logs-file",
             "store-file", "store-link", "store-unreadable", "logs-unreadable"]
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
        elif name == "store-file":
            settings.store_dir.write_bytes(b"")
        elif name == "store-link":
            _link_dir(settings.store_dir, _private_dir(base / "elsewhere"))
        elif name == "store-unreadable":
            _unreadable(_private_dir(settings.store_dir))
        elif name == "logs-unreadable":
            _unreadable(_private_dir(logs))
        try:
            cases[name] = _preflight(settings)
        finally:
            if name == "store-unreadable":
                _readable(settings.store_dir)
            elif name == "logs-unreadable":
                _readable(logs)
    measure("w7fix3_preflight_directories", cases={k: [c for c, _ in v] for k, v in cases.items()})
    assert cases["absent"] == [] and cases["private"] == []
    # Windows, strict rule (Romain 2026-12-04): a directory made before under the profile (inherited DACL: this user,
    # SYSTEM, Administrators) is REFUSED like any directory without the private protected DACL of _winfs. (Historical,
    # 852f66a .. 76ebb48 only: it was accepted then; no exception exists since ace5822.)
    for name in ("logs-inherited", "store-inherited"):
        if name in cases:
            assert [c for c, _ in cases[name]] == [CODE], (name, cases[name])
    assert [code for code, _ in cases["store-full-widened"]] == ["store_not_empty"], cases["store-full-widened"]
    for name, path in (("logs-widened", "ops/logs"), ("store-widened", "store"), ("logs-link", "ops/logs"),
                       ("logs-file", "ops/logs"), ("store-file", "store"), ("store-link", "store"),
                       ("store-unreadable", "store"), ("logs-unreadable", "ops/logs")):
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
    refused = {}
    for name in ("logs-widened", "store-widened", "logs-link") + (("logs-inherited",) if WINDOWS else ()):
        base = tmp_path / name
        base.mkdir()
        if name == "logs-widened":
            target = _widened(base / "ops" / "logs")
        elif name == "store-widened":
            target = _widened(base / "store")
        elif name == "logs-inherited":
            target = _inherited(base / "ops" / "logs")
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


ME, WORLD, USERS = "S-1-5-21-7-7-7-1001", "S-1-1-0", "S-1-5-32-545"
OI, CI, IO = 0x1, 0x2, 0x8
GENERIC_READ, FULL = 0x8000_0000, 0x001F_01FF


INHERITANCE_CASES = {     # name: (ACEs of the directory, gives a right outside this user, SYSTEM, Administrators?)
    "own-only": ([(0, OI | CI, FULL, ME)], False),
    "system-admins-ownerrights-creatorowner": ([(0, OI | CI, FULL, ME), (0, OI | CI, FULL, "S-1-5-18"),
                                                (0, OI | CI, FULL, "S-1-5-32-544"), (0, OI | CI | IO, FULL, "S-1-3-0"),
                                                (0, 0, FULL, "S-1-3-4")], False),
    "deny-world": ([(0, OI | CI, FULL, ME), (1, OI | CI, FULL, WORLD)], False),
    "oiio-gr-world": ([(0, OI | CI, FULL, ME), (0, OI | IO, GENERIC_READ, WORLD)], True),
    "ciio-gr-world": ([(0, OI | CI, FULL, ME), (0, CI | IO, GENERIC_READ, WORLD)], True),
    "oici-gr-users": ([(0, OI | CI, FULL, ME), (0, OI | CI, GENERIC_READ, USERS)], True),
    "creator-group": ([(0, OI | CI, FULL, ME), (0, OI | CI | IO, GENERIC_READ, "S-1-3-1")], True),
    "uninterpreted": ([(0, OI | CI, FULL, ME), (7, 0, None, None)], True),
    "null-dacl": (None, True),
}


def test_decision_w7fix3_an_inheritable_right_to_another_account_is_seen_by_the_predicate():
    """Codex r1 point 3 / r2 point 3 — THE PREDICATE, independent of the acceptance policy:
    ``_foreground_grants_outside`` sees a right to Everyone or Users given ONLY by inheritance (``(A;OIIO;GR;;;WD)``,
    ``(A;CIIO;GR;;;WD)``, ``(A;OICI;GR;;;BU)``), CREATOR GROUP, an uninterpreted ACE and a NULL DACL; not this user,
    SYSTEM, Administrators, CREATOR OWNER, OWNER RIGHTS, nor a deny ACE. ``_winfs.aces_grant`` (rights on the object
    itself) keeps its contract: it does not see the inherit-only ACEs."""
    seen = {name: qs._foreground_grants_outside({"owner": ME, "aces": aces}, frozenset({ME}))
            for name, (aces, _) in INHERITANCE_CASES.items()}
    assert seen == {name: outside for name, (_, outside) in INHERITANCE_CASES.items()}, seen
    trusted = {ME, "S-1-5-18", "S-1-5-32-544"}
    assert not _winfs.aces_grant(INHERITANCE_CASES["oiio-gr-world"][0], 0xFFFF_FFFF, trusted=trusted)
    assert not _winfs.aces_grant(INHERITANCE_CASES["ciio-gr-world"][0], 0xFFFF_FFFF, trusted=trusted)


def test_decision_w7fix3_the_acceptance_policy_of_an_existing_directory(monkeypatch, tmp_path):
    """THE POLICY, strict rule (Romain, 2026-12-04; Windows simulated: security descriptor built, anchor rule passed):
    (a) a directory with the private protected DACL (``_private`` true) and no right outside is usable; (b) one
    WITHOUT it is never usable, whatever its DACL (inherited from the profile included); (c) every negative witness
    (a right outside, effective or inheritable; another owner) is refused, whatever ``_private`` says."""
    from memory_os_v4.ops import backup
    directory = tmp_path / "store"
    directory.mkdir()
    monkeypatch.setattr(qs._winfs, "WINDOWS", True)
    monkeypatch.setattr(qs._winfs, "owner_sids", lambda: frozenset({ME}))
    monkeypatch.setattr(backup, "_check_key_directories_windows", lambda path: None)
    assert not hasattr(qs, "_foreground_inherited_directory_accepted")     # no exception left to switch on
    seen = {}
    for private in (True, False):
        monkeypatch.setattr(qs, "_private", lambda *args, private=private, **kwargs: private)
        for name, (aces, outside) in INHERITANCE_CASES.items():
            monkeypatch.setattr(qs._winfs, "security_of", lambda path, aces=aces: {"owner": ME, "protected": True,
                                                                                   "aces": aces})
            seen[(private, name)] = qs._foreground_directory_safe(directory)
            assert seen[(private, name)] is (private and not outside), (private, name, seen[(private, name)])
        if not private:     # (the real ``_private`` reads the owner: "private and another owner" cannot happen)
            monkeypatch.setattr(qs._winfs, "security_of", lambda path: {"owner": USERS, "protected": True,
                                                                        "aces": INHERITANCE_CASES["own-only"][0]})
            assert qs._foreground_directory_safe(directory) is False       # another owner: never
    measure("w7fix3_policy", usable=sorted(f"{p}:{n}" for (p, n), v in seen.items() if v))


def test_decision_w7fix3_a_store_replaced_between_the_preview_and_the_apply_is_refused_by_name(monkeypatch, tmp_path):
    """Codex r1, point 2: accepted at the preview (absent), then the store becomes a FILE, or an unreadable directory,
    or the ``logs`` directory becomes a file, before ``_apply_foreground``: ``preflight_changed`` named, never a raw
    exception (``NotADirectoryError`` from a listing), nothing started, no log."""
    outcomes = {}
    for name in ("store-file", "store-unreadable", "logs-file"):
        base = tmp_path / name
        base.mkdir()
        settings = _settings(base)
        assert _preflight(settings) == []
        if name == "store-file":
            settings.store_dir.write_bytes(b"")
        elif name == "store-unreadable":
            _unreadable(_private_dir(settings.store_dir))
        else:
            _private_dir(settings.ops_dir)
            (settings.ops_dir / "logs").write_bytes(b"")
        try:
            box, progress, foreground, _, _ = _apply(monkeypatch, base)
        finally:
            if name == "store-unreadable":
                _readable(settings.store_dir)
        error = box.get("error")
        outcomes[name] = getattr(error, "code", type(error).__name__ if error else None)
        assert isinstance(error, qs.QuickstartError) and error.code == "preflight_changed", (name, repr(error))
        assert "child" not in foreground and "service" not in progress["steps"], name
        assert not (settings.ops_dir / "logs" / "server.err").exists(), name
    measure("w7fix3_changed_before_apply", outcomes=outcomes)


LOG_BYTES = b"earlier server output, kept as is\n"


def _server_log(logs: Path, *, widened: bool) -> Path:
    """An EXISTING ``server.err`` in a private ``logs``: a private file of this user (``_winfs.open``, 0600), or the
    same file widened (POSIX 0644; Windows an explicit ACE Everyone:read)."""
    log = logs / "server.err"
    fd = _winfs.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, LOG_BYTES)
    finally:
        os.close(fd)
    if widened:
        if WINDOWS:
            _icacls(log, "/grant", "*S-1-1-0:(R)")
        else:
            log.chmod(0o644)
    assert qs._private(log, 0o600) is (not widened)
    return log


def _security_or_mode(path: Path):
    return _winfs.security_of(path=path) if WINDOWS else stat.S_IMODE(path.stat().st_mode)


def test_decision_w7fix3_an_existing_server_log_that_is_not_private_is_refused_and_never_written(monkeypatch,
                                                                                                 tmp_path):
    """Codex r2, point 2: an existing ``server.err`` (regular, this user's, one link) that is NOT private, in a private
    ``logs``: refused by the preview (``private_directory_unsafe`` naming it) and by the apply (``preflight_changed``),
    and ALSO when the earlier checks are bypassed (the security read on the HANDLE opened, before the child gets it):
    no child, its bytes and its ACL/mode unchanged. Control: an existing private ``server.err`` is used (appended to,
    never truncated)."""
    outcomes = {}
    for name in ("widened", "widened-handle-only", "private"):
        base = tmp_path / name
        base.mkdir()
        settings = _settings(base)
        logs = _private_dir(settings.ops_dir / "logs")
        log = _server_log(logs, widened=name != "private")
        before = _security_or_mode(log)
        blocked = _preflight(settings)
        with monkeypatch.context() as patch:
            if name == "widened-handle-only":
                patch.setattr(qs, "_foreground_unsafe_directories", lambda settings: [])
            box, progress, foreground, _, _ = _apply(monkeypatch, base)
        error = box.get("error")
        outcomes[name] = {"preview": [c for c, _ in blocked], "apply": getattr(error, "code", repr(error) if error
                                                                               else None)}
        assert log.read_bytes() == LOG_BYTES and _security_or_mode(log) == before, name
        if name == "private":
            assert blocked == [] and error is None and "child" in foreground, (name, outcomes[name])
            continue
        if name == "widened":
            assert [c for c, _ in blocked] == [CODE] and str(log) in blocked[0][1], (name, blocked)
        assert isinstance(error, qs.QuickstartError) and error.code == "preflight_changed", (name, repr(error))
        assert "child" not in foreground and "service" not in progress["steps"], name
    measure("w7fix3_server_log", outcomes=outcomes)


# --------------------------------------------------------------------------------------------- natives (Windows only)
def _connect_until_refused(port, holders, host="127.0.0.1", attempts=24):
    """Connections kept open until Windows refuses the next one (the accept queue is full); True once refused."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    for _ in range(attempts):
        client = socket.socket(family, socket.SOCK_STREAM)
        client.settimeout(4.0)
        try:
            client.connect((host, port))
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


LISTENERS = (  # name, family, address, IPV6_V6ONLY (None: not set), the address the queue is filled through
    ("127.0.0.1", socket.AF_INET, "127.0.0.1", None, "127.0.0.1"),
    ("0.0.0.0", socket.AF_INET, "0.0.0.0", None, "127.0.0.1"),
    (":: v6only=0", socket.AF_INET6, "::", 0, "127.0.0.1"),
    (":: v6only=1", socket.AF_INET6, "::", 1, "::1"),
    ("::1", socket.AF_INET6, "::1", None, "::1"),
)


def test_windows_w7fix3_a_listener_whose_queue_is_full_is_never_free_and_a_free_port_stays_free():
    """The busy port of run 47116207067, natively, and Codex W7-FIX3 r1 (point 1): a listener that never accepts
    (backlog 1), its queue filled until Windows REFUSES the next connection, on 127.0.0.1, 0.0.0.0, ``::`` with
    IPV6_V6ONLY=0 (dual stack) and =1, and ``::1``: ``port_state`` is ``listening``, never free (precondition on
    127.0.0.1 and 0.0.0.0: the connection alone reads "free"; the exclusive bind of 127.0.0.1 SUCCEEDS beside the
    wildcard listeners, which only the TCP tables see). A port of an excluded range (when the runner has one) is
    never free. Control: a really free port is ``free`` and ``serve``'s bind succeeds right after the probe."""
    results = {}
    with socket.socket() as finder:
        finder.bind(("127.0.0.1", 0))
        port = finder.getsockname()[1]
    started = time.monotonic()
    results["free"] = managers.port_state(port)
    results["free_seconds"] = round(time.monotonic() - started, 3)
    results["free_then_serve_bind"] = _serve_bind_succeeds(port)
    tables = getattr(_winfs, "tcp_listeners", lambda port: None)     # (absent before W7-FIX3 r1)
    results["free_tables"] = tables(port)
    for name, family, address, v6only, through in LISTENERS:
        holders = []
        listener = socket.socket(family, socket.SOCK_STREAM)
        try:
            if v6only is not None:
                listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, v6only)
            listener.bind((address, port))
            listener.listen(1)
            refused = _connect_until_refused(port, holders, host=through)
            results[name] = {"held_connections": len(holders), "refused": refused,
                             "connection_alone": managers.port_state_stepped(port, timeout=4.0),
                             "state": managers.port_state(port), "binds": _raw_binds(port),
                             "tables": len(tables(port) or [])}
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
    for name in ("127.0.0.1", "0.0.0.0"):
        assert results[name]["refused"] and results[name]["connection_alone"] == "free", (name, results[name])
    assert results["0.0.0.0"]["binds"]["exclusive"] == "ok", results["0.0.0.0"]   # the bind alone would say free
    for name, *_ in LISTENERS:
        assert results[name]["state"] == "listening" and results[name]["tables"] >= 1, (name, results[name])
    assert excluded is None or excluded["state"] == "unknown", excluded
    assert results["free"] == "free" and results["free_then_serve_bind"] and results["free_tables"] == [], results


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
    one owned by BUILTIN\\Users, a junction, an inherited directory given ONLY an inheritable read right
    (``(A;OIIO;GR;;;WD)``, ``(A;CIIO;GR;;;WD)``, ``(A;OICI;GR;;;BU)``: Codex r1, point 3), an unreadable one (listing
    denied) and a file (Codex r1, point 2): the preflight names each (``private_directory_unsafe``) and
    ``_apply_foreground`` refuses each (``preflight_changed``) before starting anything, writing nothing; no DACL is
    ever changed. Fresh, both are created with the private DACL (``_winfs.is_private``)."""
    measured = {}
    for where in ("logs", "store"):
        for kind in ("everyone", "users-owner", "junction", "oiio-gr-wd", "ciio-gr-wd", "oici-gr-bu", "unreadable",
                     "file", "inherited"):
            base = tmp_path / f"{where}-{kind}"
            base.mkdir()
            settings = _settings(base)
            target = settings.ops_dir / "logs" if where == "logs" else settings.store_dir
            if kind == "inherited":
                _inherited(target)
            elif kind in INHERITABLE:                  # Codex r1, point 3: a right that only the files inherit
                _icacls(_inherited(target), "/grant", INHERITABLE[kind])
            elif kind == "unreadable":
                _unreadable(_private_dir(target))
            elif kind == "file":
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"")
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
            before = _winfs.security_of(path=target) if kind not in ("junction", "file") else None
            try:
                blocked = _preflight(settings)
                box, progress, foreground, _, _ = _apply(monkeypatch, base)
            finally:
                if kind == "unreadable":
                    _readable(target)
            error = box.get("error")
            measured[f"{where}-{kind}"] = {"preflight": [c for c, _ in blocked], "apply": getattr(error, "code", None),
                                           "owner_of_target": (before or {}).get("owner")}
            assert [c for c, _ in blocked] == [CODE] and str(target) in blocked[0][1], (where, kind, blocked)
            assert isinstance(error, qs.QuickstartError) and error.code == "preflight_changed", (where, kind, error)
            assert "child" not in foreground and "service" not in progress["steps"], (where, kind)
            assert not (base / "ops" / "logs" / "server.err").exists(), (where, kind)
            assert not (base / "elsewhere" / "server.err").exists(), (where, kind)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    box, _, _, _, _ = _apply(monkeypatch, fresh)
    for path in (fresh / "store", fresh / "ops" / "logs"):
        info = path.lstat()
        assert stat.S_ISDIR(info.st_mode) and _winfs.is_private(info, mode=0o700, path=path), path
    measured["fresh"] = "error" not in box
    measure("w7fix3_directories_native", **measured)
    assert "error" not in box, box.get("error")


INHERITABLE = {"oiio-gr-wd": "*S-1-1-0:(OI)(IO)(GR)", "ciio-gr-wd": "*S-1-1-0:(CI)(IO)(GR)",
               "oici-gr-bu": "*S-1-5-32-545:(OI)(CI)(GR)"}


def _sqlite_files(directory: Path) -> dict:
    """What any library creating files there gets: a WAL database (main file, ``-wal``, ``-shm``) made by SQLite, plus
    the product's own private file (``_winfs.open``); the security of each, read while the connection is open."""
    import sqlite3
    database = directory / "store.sqlite3"
    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE t (x)")
        connection.execute("INSERT INTO t VALUES (1)")
        connection.commit()
        names = [database, directory / "store.sqlite3-wal", directory / "store.sqlite3-shm"]
        out = {path.name: _winfs.security_of(path=path) for path in names if path.exists()}
    finally:
        connection.close()
    fd = _winfs.open(directory / "server.err", os.O_WRONLY | os.O_CREAT | _winfs.O_NOFOLLOW, 0o600)
    os.close(fd)
    out["server.err"] = _winfs.security_of(path=directory / "server.err")
    return out


def _outside(security, mine) -> bool:
    """The test's OWN reading (not the product's): an allow ACE (any form, any flags) giving any right to a SID
    outside this user, SYSTEM, Administrators, CREATOR OWNER and OWNER RIGHTS; a NULL DACL or an ACE not interpreted
    counts."""
    aces = security.get("aces")
    if aces is None:
        return True
    trusted = {*mine, "S-1-5-18", "S-1-5-32-544", "S-1-3-0", "S-1-3-4"}
    return any(kind not in _winfs.DENY_ACE_TYPES and (mask is None or (mask and sid not in trusted))
               for kind, _flags, mask, sid in aces)


def test_windows_w7fix3_files_created_in_an_accepted_directory_give_no_right_to_another_account(tmp_path):
    """Codex r1, point 3: the DACL of the files EFFECTIVELY created in a directory — SQLite's main file, ``-wal`` and
    ``-shm`` (created by SQLite itself, inheriting) and a private file of the product — gives no right to an account
    outside this user, SYSTEM and Administrators, in the ACCEPTED directory (fresh, private) and in a directory made
    before under the profile, which the strict rule (Romain 2026-12-04, ace5822) REFUSES (asserted below: ``usable``
    False; it was accepted only from 852f66a to 76ebb48, historical). Witness of the rule: in a directory with
    ``(A;OIIO;GR;;;WD)`` (refused by the preflight), the same ``-wal`` and ``-shm`` DO receive Everyone's read: the
    inheritable ACE reaches the files, which is why it is refused."""
    mine = _winfs.owner_sids()
    measured = {}
    for kind in ("fresh-private", "inherited", "witness-oiio-gr-wd"):
        directory = tmp_path / kind
        if kind == "fresh-private":
            _private_dir(directory)
        else:
            _inherited(directory)
            if kind.startswith("witness"):
                _icacls(directory, "/grant", INHERITABLE["oiio-gr-wd"])
        usable = qs._foreground_directory_safe(directory)
        files = _sqlite_files(directory)
        outside = {name: _outside(security, mine) for name, security in files.items()}
        world = {name: any(sid == "S-1-1-0" for _, _, _, sid in (security.get("aces") or []))
                 for name, security in files.items()}
        measured[kind] = {"usable": usable, "files": sorted(files), "outside": outside, "everyone": world}
    measure("w7fix3_created_files", **measured)
    assert measured["inherited"]["usable"] is False, measured["inherited"]      # strict rule: refused
    assert measured["fresh-private"]["usable"] is True, measured["fresh-private"]
    for kind in ("fresh-private", "inherited"):
        assert not any(measured[kind]["outside"].values()), measured[kind]
        assert {"store.sqlite3", "store.sqlite3-wal", "store.sqlite3-shm"} <= set(measured[kind]["files"]), kind
    witness = measured["witness-oiio-gr-wd"]
    assert witness["usable"] is False and witness["everyone"]["store.sqlite3-wal"], witness
    assert witness["everyone"]["store.sqlite3-shm"] and not witness["everyone"]["server.err"], witness


def _entry_points(monkeypatch, tmp_path, name):
    """The REAL entry points on a test profile (``windows_guarantees_430.Install``: USERPROFILE, APPDATA, a free port):
    ``quickstart.prepare`` and ``quickstart.apply_install`` in process, the resources, the runtime lock attestation
    (``qualified_runtime.inspect_current``) and the build identity replaced by the fakes of ``setup_fixture_410`` (as
    every apply test does), nothing else. W7-P1b r4 (Codex W7-FIX3 r3, non-blocking): the SQLite and standalone
    attestation is NOT replaced any more: ``probe_target`` EXECUTES the interpreter of the suite (the CPython of uv,
    admitted on this cell, route (i): ``test_bootstrap_411::test_the_product_e1_script_runs_the_product_check_...``),
    so that the plan of an unchanged profile is REALLY accepted (``standalone_required`` before, base log of
    c98c984 l.840) and a refusal is explained by the change alone. ``_foreground_popen`` is replaced by a refusal:
    whatever happens, no server is ever started by these tests (an apply that went past its revalidation fails
    loudly instead)."""
    from memory_os_v4 import readiness
    from memory_os_v4.ops import provision, qualified_runtime
    from setup_fixture_410 import resource_plan
    from windows_guarantees_430 import Install
    install = Install(tmp_path / name, monkeypatch)
    monkeypatch.setattr(readiness, "build_identity", lambda: {"version": "4.3.0", "commit": "a" * 40,
                                                              "source_dirty": False,
                                                              "identity_source": "embedded_descriptor"})
    monkeypatch.setattr(provision, "plan", lambda **kwargs: resource_plan(install.home, ("cl100k",)))
    monkeypatch.setattr(provision, "apply", lambda preview, **kwargs: dict(preview))
    monkeypatch.setattr(provision, "guard", lambda *args: None)
    monkeypatch.setattr(qualified_runtime, "inspect_current", lambda **kwargs: {
        "ok": True, "state": "qualified", "mismatches": {}, "profile_id": "synthetic"})
    monkeypatch.setattr(qs, "_port_state", lambda port, **kw: "free")

    def never_started(*args, **kwargs):
        raise AssertionError("the apply went past its revalidation: a server would have been started")
    monkeypatch.setattr(qs, "_foreground_popen", never_started)

    def prepare():
        return qs.prepare(install.settings, home=install.home, python=sys.executable, clients=("vscode",),
                          profile="lexical")
    return install, prepare


# The fields ``apply_install`` compares between the accepted plan and its revalidation (besides ``ok``): equal, the
# refusal ``preflight_changed`` can only come from the blockers of the revalidation.
COMPARED = ("identity", "service", "client_env", "backup_key")


def _really_accepted(prepare):
    """The plan of the unchanged profile, ACCEPTED as the product gives it (never forced), and stable: a second
    preview of the same profile is accepted too, with the same compared fields."""
    clean, again = prepare(), prepare()
    for plan in (clean, again):
        assert plan["ok"] is True and plan["blocker_codes"] == [], ("not accepted", plan["blocker_codes"])
    unstable = [key for key in COMPARED if clean.get(key) != again.get(key)]
    assert unstable == [], unstable
    return clean


def _only_the_change(clean, plan, name):
    """After the change: the preview's ONLY blocker is the named refusal, every compared field is that of the accepted
    plan; hence the refusal of the apply comes from the change alone."""
    assert plan.get("blocker_codes") == [CODE], (name, plan.get("raised") or plan.get("blocker_codes"))
    differing = [key for key in COMPARED if plan.get(key) != clean.get(key)]
    key_target = [(p.get("write_targets") or {}).get("backup_key") for p in (plan, clean)]
    targets = key_target[0] == key_target[1]
    assert differing == [] and targets, (name, differing, targets)


def _make(kind, target: Path, base: Path):
    """The state of ``target`` (the store or ``logs``): a junction, a symbolic link, a file, an unreadable directory
    (listing denied), a plain directory (inherited DACL). W7-P1b r4 (Codex W7-FIX3 r3): a symbolic link that this
    account may not create FAILS the test by name (the sub-case is never omitted silently; the P1 account creates
    them: test_guarantees_writes_windows_430 creates symbolic links without any fallback)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if kind == "junction":
        _link_dir(target, _private_dir(base / "elsewhere"))
    elif kind == "symlink":
        elsewhere = _private_dir(base / "elsewhere-symlink")
        try:
            os.symlink(elsewhere, target, target_is_directory=True)
        except OSError as exc:
            raise AssertionError(f"symbolic link not creatable by this account ({type(exc).__name__}, winerror "
                                 f"{getattr(exc, 'winerror', None)}): the symlink sub-case would be omitted") from None
        assert target.is_symlink(), "symbolic link not created"
    elif kind == "file":
        target.write_bytes(b"")
    elif kind == "unreadable":
        _unreadable(_private_dir(target))
    elif kind == "inherited":          # strict rule (Romain 2026-12-04): made before, DACL inherited from the profile
        _inherited(target)
    return target


def test_windows_w7fix3_the_real_preview_and_apply_refuse_by_name_and_write_nothing(monkeypatch, tmp_path):
    """Codex r2, point 1, through the REAL entry points: for the store and ``logs`` made a junction, a symbolic link,
    a file, an unreadable directory, or (strict rule, Romain 2026-12-04: the native witness) a directory made before
    under the profile with its INHERITED DACL (this user, SYSTEM, Administrators), ``quickstart.prepare`` RETURNS (no exception, never ``quickstart_refused``)
    with ``private_directory_unsafe`` among its codes; ``apply_install`` of the plan accepted before the change
    refuses at its revalidation with ``preflight_changed``, before the journal, the token and the key (nothing
    written). Also the command itself (``memory-os-admin quickstart``, from the sources) for the junctions: a refused
    preview carrying the code, never the generic refusal."""
    measured = {}
    for where in ("store", "logs"):
        for kind in ("junction", "symlink", "file", "unreadable", "inherited"):
            name = f"{where}-{kind}"
            install, prepare = _entry_points(monkeypatch, tmp_path, name)
            accepted = _really_accepted(prepare)           # W7-P1b r4: never forced (Codex W7-FIX3 r3)
            target = install.settings.store_dir if where == "store" else install.settings.ops_dir / "logs"
            _make(kind, target, tmp_path / name)
            try:
                try:
                    plan = prepare()
                except Exception as exc:          # noqa: BLE001 - the defect: an exception instead of the code
                    plan = {"raised": type(exc).__name__, "code": getattr(exc, "code", None), "blocker_codes": []}
                try:
                    qs.apply_install(accepted, install.settings, home=install.home)
                    applied = None
                except Exception as exc:          # noqa: BLE001 - the refusal is examined below
                    applied = {"raised": type(exc).__name__, "code": getattr(exc, "code", None),
                               "message": str(exc)}
                cli = install.cli("quickstart", "--profile", "lexical", "--clients", "vscode") \
                    if kind == "junction" else None
            finally:
                if kind == "unreadable":
                    _readable(target)
            written = sorted(str(p.relative_to(install.home)) for p in (install.settings.token_file,
                                                                         install.settings.backup_key,
                                                                         install.journal_root) if p.exists())
            measured[name] = {"preview": plan.get("raised") or plan.get("blocker_codes"), "apply": applied,
                              "written": written,
                              "cli": None if cli is None else {"rc": cli.rc, "code": (cli.out or {}).get("code"),
                                                               "codes": (cli.out or {}).get("blocker_codes")}}
            assert "raised" not in plan and CODE in plan["blocker_codes"], (name, measured[name])
            _only_the_change(accepted, plan, name)
            assert applied == {"raised": "QuickstartError", "code": "preflight_changed",
                               "message": "Preflight changed; re-preview, nothing activated"}, (name, measured[name])
            assert written == [], (name, written)
            if cli is not None:
                assert cli.rc == 1 and CODE in ((cli.out or {}).get("blocker_codes") or []), (name, measured[name])
                assert (cli.out or {}).get("code") != "quickstart_refused", (name, measured[name])
    measure("w7fix3_real_entry_points", **measured)


def test_windows_w7fix3_an_existing_server_log_readable_by_everyone_is_refused_and_untouched(monkeypatch, tmp_path):
    """Codex r2, point 2, the native witness through the real entry points: ``logs`` private, ``server.err`` existing,
    this user's, one link, with an explicit ACE Everyone:read: the preview refuses (``private_directory_unsafe``
    naming it), the apply refuses (``preflight_changed``) before anything is written; its bytes and its DACL are
    unchanged. ``_apply_foreground`` with the earlier checks bypassed refuses it on the handle as well."""
    install, prepare = _entry_points(monkeypatch, tmp_path, "server-log")
    accepted = _really_accepted(prepare)                   # W7-P1b r4: never forced (Codex W7-FIX3 r3)
    logs = _private_dir(install.settings.ops_dir / "logs")
    log = _server_log(logs, widened=True)
    before = _winfs.security_of(path=log)
    assert any(sid == WORLD for _, _, _, sid in before["aces"] or [])
    plan = prepare()
    try:
        qs.apply_install(accepted, install.settings, home=install.home)
        applied = None
    except Exception as exc:          # noqa: BLE001 - examined below
        applied = {"raised": type(exc).__name__, "code": getattr(exc, "code", None), "message": str(exc)}
    base = tmp_path / "server-log-handle"
    base.mkdir()
    handle_logs = _private_dir(base / "ops" / "logs")
    handle_log = _server_log(handle_logs, widened=True)
    with monkeypatch.context() as patch:
        patch.setattr(qs, "_foreground_unsafe_directories", lambda settings: [])
        box, _, foreground, _, _ = _apply(patch, base)
    measure("w7fix3_server_log_native", preview=plan.get("blocker_codes"), apply=applied,
            handle=getattr(box.get("error"), "code", None))
    assert CODE in plan["blocker_codes"] and any(str(log) in b for b in plan["blockers"]), plan["blocker_codes"]
    _only_the_change(accepted, plan, "server-log")
    assert applied == {"raised": "QuickstartError", "code": "preflight_changed",
                       "message": "Preflight changed; re-preview, nothing activated"}, applied
    assert getattr(box.get("error"), "code", None) == "preflight_changed" and "child" not in foreground
    for path, security in ((log, before), (handle_log, None)):
        assert path.read_bytes() == LOG_BYTES, path
    assert _winfs.security_of(path=log) == before
    assert not install.settings.token_file.exists() and not install.journal_root.exists()


# The tests of the other system are not collected at all (as in the other 4.3.0 Windows modules): no skip.
if not WINDOWS:
    for _name in [name for name in globals() if name.startswith("test_windows_")]:
        globals().pop(_name)
    globals().pop("_name", None)
