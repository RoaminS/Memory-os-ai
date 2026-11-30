"""4.3.0, W1: the portable file layer ``memory_os_v4._winfs`` (contract 4.3.0 §3, E2, E3, D7, D8, D23).

Three groups:

- ``test_posix_*``: the POSIX branch is the exact call the product made before 4.3.0 (macOS and Linux).
- ``test_windows_*``: the Windows branch, measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml``. On
  Windows, none of them may be skipped except with a reason starting ``declared:`` (a reparse point that the runner
  cannot create); ``tools/w1/winfs_report.py`` checks it from the JUnit file.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped: the P1 and
TZ gates of the cells block on any skip that their lists do not declare (run 46395083163).
- ``test_guard_*``: the E2 guard, on every system: no ``os.open`` of the product outside ``_winfs.py``, no
  ``O_NOFOLLOW``/``O_NONBLOCK`` taken from ``os``, no module-level ``import fcntl``.
"""
from __future__ import annotations

import ast
import errno
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
import time

import pytest

from memory_os_v4 import _winfs

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "v4/src"
WINDOWS = os.name == "nt"
posix = pytest.mark.skipif(WINDOWS, reason="POSIX branch (macOS, Linux)")
windows = pytest.mark.skipif(not WINDOWS, reason="Windows branch: measured on windows-2025 (windows-dev.yml)")

KEY = bytes([0x0A, 0x1A, 0x0D, 0x00, 0xFF]) + bytes(range(0x20, 0x20 + 27))      # 32 bytes, LF/EOF/CR inside
ARCHIVE = bytes(range(256)) * 256                                                   # 64 KiB, every byte value
assert len(KEY) == 32 and KEY.count(b"\x1a") and KEY.count(b"\n")


# ------------------------------------------------------------------------------------------------------ the guard
def _product_files():
    return sorted(p for p in SRC.rglob("*.py") if "egg-info" not in p.parts)


def _violations(tree: ast.AST, *, module_level_fcntl=True):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
            if node.attr in ("open", "O_NOFOLLOW", "O_NONBLOCK"):
                found.append((node.lineno, f"os.{node.attr}"))
        if isinstance(node, ast.ImportFrom) and node.module == "os":
            for alias in node.names:
                if alias.name in ("open", "O_NOFOLLOW", "O_NONBLOCK", "*"):
                    found.append((node.lineno, f"from os import {alias.name}"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" \
                and len(node.args) >= 2 and isinstance(node.args[0], ast.Name) and node.args[0].id == "os" \
                and isinstance(node.args[1], ast.Constant) and node.args[1].value in ("open", "O_NOFOLLOW",
                                                                                      "O_NONBLOCK"):
            found.append((node.lineno, f"getattr(os, {node.args[1].value!r})"))
    if module_level_fcntl:
        for node in tree.body:
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) else [])
            if "fcntl" in names:
                found.append((node.lineno, "module-level import fcntl"))
    return found


def test_guard_no_direct_os_open_in_the_product_outside_winfs():
    """E2: every ``os.open`` of the product goes through ``_winfs.open`` (``O_BINARY | O_NOINHERIT`` on Windows)."""
    files = _product_files()
    assert SRC / "memory_os_v4/_winfs.py" in files and len(files) > 50
    report = {}
    for path in files:
        if path.name == "_winfs.py" and path.parent.name == "memory_os_v4":
            continue
        found = _violations(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if found:
            report[str(path.relative_to(SRC))] = found
    assert report == {}


def test_guard_detects_every_spelling_it_refuses():
    sources = {
        "os.open(p, os.O_RDONLY)": {"os.open"},
        "fd = os.open": {"os.open"},
        "flags = os.O_RDONLY | os.O_NOFOLLOW": {"os.O_NOFOLLOW"},
        "x = os.O_NONBLOCK": {"os.O_NONBLOCK"},
        "from os import open": {"from os import open"},
        "from os import *": {"from os import *"},
        "f = getattr(os, 'O_NOFOLLOW', 0)": {"getattr(os, 'O_NOFOLLOW')"},
        "import fcntl": {"module-level import fcntl"},
        "def f():\n    import fcntl\n": set(),                       # lazy and behind a platform test: allowed
        "_winfs.open(p, os.O_RDONLY | _winfs.O_NOFOLLOW)": set(),
        "open(p, 'rb')": set(),
    }
    for source, expected in sources.items():
        assert {what for _, what in _violations(ast.parse(source))} == expected, source


def test_guard_winfs_is_standard_library_only_and_imports_nothing_of_the_package():
    tree = ast.parse((SRC / "memory_os_v4/_winfs.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no relative import: memory_os_constraints loads this file by path"
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "errno", "os", "stat", "time", "pathlib", "tempfile", "fcntl", "ctypes",
                        "msvcrt"}, imported


def test_guard_the_constraints_locator_loads_winfs_by_path_without_the_package():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import memory_os_constraints as m; "
            "w = m._winfs(); assert w.open is not None and w.WINDOWS == (__import__('os').name == 'nt'); "
            "assert 'memory_os_v4' not in sys.modules and not any(n.startswith('memory_os_v4') for n in sys.modules)")
    done = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code, str(SRC)], capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]


def test_guard_the_relay_journal_imports_no_fcntl_at_load():
    """W0: ``import fcntl`` at the top of ``request_journal`` made the relay unimportable on Windows."""
    for name in ("ops/request_journal.py", "ops/relay.py", "ops/durable_relay.py"):
        path = SRC / "memory_os_v4" / name
        if path.exists():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            assert not [n for n in tree.body if isinstance(n, ast.Import) and any(a.name == "fcntl" for a in n.names)]


# --------------------------------------------------------------------------------------------------- POSIX branch
@posix
def test_posix_open_is_os_open_with_the_same_arguments(monkeypatch, tmp_path):
    calls = []
    real = os.open
    monkeypatch.setattr(os, "open", lambda *a: calls.append(a) or real(*a))
    target = tmp_path / "f"
    fd = _winfs.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    os.close(fd)
    assert calls == [(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)]
    assert _winfs.O_NOFOLLOW == os.O_NOFOLLOW and _winfs.O_NONBLOCK == os.O_NONBLOCK
    assert _winfs.O_BINARY == 0 and _winfs.O_NOINHERIT == 0


@posix
def test_posix_nofollow_refuses_a_symlink_with_eloop(tmp_path):
    (tmp_path / "real").write_bytes(b"x")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(OSError) as caught:
        _winfs.open(tmp_path / "link", os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    assert caught.value.errno == errno.ELOOP


@posix
def test_posix_private_owned_and_shared_are_the_mode_and_uid_rules(tmp_path, monkeypatch):
    path = tmp_path / "secret"
    path.write_bytes(KEY)
    os.chmod(path, 0o600)
    info = os.stat(path)
    assert _winfs.is_private(info, mode=0o600) and not _winfs.is_private(info, mode=0o700)
    assert _winfs.is_owned(info) and _winfs.is_owned(info, effective=False)
    assert not _winfs.writable_by_others(info)
    assert _winfs.owner_fields(info) == {"mode": 0o600, "uid": os.getuid()}
    assert _winfs.owner_fields_private({"mode": 0o600, "uid": os.getuid()}, mode=0o600)
    assert _winfs.describe_owner({"mode": 0o644}) == "0o644"
    os.chmod(path, 0o620)
    assert _winfs.writable_by_others(os.stat(path)) and not _winfs.is_private(os.stat(path), mode=0o600)
    monkeypatch.setattr(os, "geteuid", lambda: info.st_uid + 1)
    assert not _winfs.is_private(info, mode=0o600) and not _winfs.is_owned(info)
    assert _winfs.is_owned(info, effective=False)                     # getuid() is untouched
    monkeypatch.setattr(os, "getuid", lambda: info.st_uid + 1)
    assert not _winfs.is_private(info, mode=0o600, effective=False)


@posix
def test_posix_directories_files_and_locks(tmp_path):
    private = tmp_path / "private"
    _winfs.mkdir_private(private)
    assert stat.S_IMODE(os.stat(private).st_mode) == 0o700
    with pytest.raises(FileExistsError):
        _winfs.mkdir_private(private)
    deep = tmp_path / "a" / "b" / "c"
    _winfs.makedirs_private(deep)
    _winfs.makedirs_private(deep)                                     # exist_ok
    assert stat.S_IMODE(os.stat(deep).st_mode) == 0o700
    _winfs.sync_dir(deep)
    _winfs.sync_dir(deep, nofollow=True)
    (tmp_path / "dirlink").symlink_to(deep)
    with pytest.raises(OSError):
        _winfs.sync_dir(tmp_path / "dirlink", nofollow=True)
    lock = tmp_path / "x.lock"
    first = _winfs.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    second = _winfs.open(lock, os.O_RDONLY)
    try:
        _winfs.lock(first)
        with pytest.raises(BlockingIOError):
            _winfs.lock(second)
        _winfs.unlock(first)
        _winfs.lock(second, shared=True)
        _winfs.lock(first, shared=True)
    finally:
        os.close(first)
        os.close(second)
    fd, name = _winfs.mkstemp(dir=tmp_path, prefix=".x.")
    os.close(fd)
    assert Path(name).parent == tmp_path and Path(name).name.startswith(".x.")
    (tmp_path / "src").write_bytes(b"new")
    _winfs.replace(tmp_path / "src", tmp_path / "x.lock")
    assert (tmp_path / "x.lock").read_bytes() == b"new"
    assert _winfs.free_bytes(tmp_path) > 0
    with pytest.raises(OSError):
        _winfs.current_sid()


@posix
def test_posix_secret_round_trip_is_byte_exact(tmp_path):
    from memory_os_v4.ops.auth import read_secret_file, write_secret_file

    write_secret_file(tmp_path / "keys" / "k", KEY)
    assert (tmp_path / "keys" / "k").stat().st_size == 32
    assert read_secret_file(tmp_path / "keys" / "k", max_bytes=32, exact=32) == KEY


# ------------------------------------------------------------------------------------------------- Windows branch
def _win_child(code: str, *args: str) -> subprocess.Popen:
    """A child process that runs ``code``, prints READY, then waits for a line on stdin before exiting."""
    return subprocess.Popen([sys.executable, "-I", "-c", code, *args], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)


def _ready(child: subprocess.Popen) -> None:
    assert child.stdout.readline().strip() == "READY"


def _release(child: subprocess.Popen) -> None:
    child.stdin.write("\n")
    child.stdin.flush()
    assert child.wait(timeout=30) == 0


@windows
def test_windows_volume_is_local_ntfs(tmp_path):
    """D11: the runner's temporary directory must be on local NTFS, otherwise nothing private can be created."""
    fd = _winfs.open(tmp_path / "probe", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        import msvcrt

        volume = _winfs.volume_of(msvcrt.get_osfhandle(fd))
    finally:
        os.close(fd)
    print("volume", tmp_path.anchor, volume)
    assert volume == {"filesystem": "NTFS", "remote": False}


@windows
def test_windows_e2_secret_key_round_trip_is_byte_exact(tmp_path):
    """E2 (W0: 32 bytes became 40 on disk and read back as 1): binary on write and on read."""
    from memory_os_v4.ops.auth import read_secret_file, write_secret_file

    path = tmp_path / "keys" / "backup.key"
    write_secret_file(path, KEY)
    assert os.path.getsize(path) == 32
    assert read_secret_file(path, max_bytes=32, exact=32) == KEY
    with path.open("rb") as raw:
        assert raw.read() == KEY


@windows
def test_windows_e2_descriptors_are_binary_and_not_inherited(tmp_path):
    fd = _winfs.open(tmp_path / "b", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        assert os.get_inheritable(fd) is False
        assert os.write(fd, b"\n\x1a\r\n") == 4
        os.lseek(fd, 0, os.SEEK_SET)
        assert os.read(fd, 16) == b"\n\x1a\r\n"
    finally:
        os.close(fd)
    assert os.path.getsize(tmp_path / "b") == 4
    fd = _winfs.open(tmp_path / "b", os.O_WRONLY | os.O_APPEND)
    try:
        os.write(fd, b"\n")
    finally:
        os.close(fd)
    assert (tmp_path / "b").read_bytes() == b"\n\x1a\r\n\n"


@windows
def test_windows_e2_encrypted_archive_round_trip_is_byte_exact(tmp_path):
    """E2 (W0: a 64 KiB archive read back as 26 bytes): the SQLite archive written and read by the product."""
    from memory_os_v4.ops import sqlite_archive
    from memory_os_v4.ops.sqlite_limits import Limits

    database = tmp_path / "store.sqlite3"
    database.write_bytes(ARCHIVE)
    limits, key = Limits(64 * 1024**2), os.urandom(32)
    archive = tmp_path / "out.mosb"
    sqlite_archive.build(database, {"format": "w1"}, archive, key, limits, lambda: None)
    with archive.open("rb") as raw:
        assert raw.read(5) == sqlite_archive.MAGIC
    target = tmp_path / "unpacked"
    with sqlite_archive.unpacked(archive, key, limits, lambda: None, tmp_path) as clear:
        sqlite_archive.extract(clear, target, limits, lambda: None)
    assert (target / "store.sqlite3").read_bytes() == ARCHIVE
    from memory_os_v4.ops.backup import _publish

    published = _publish(tmp_path / "published", "blob.bin", ARCHIVE)
    assert published.read_bytes() == ARCHIVE and os.path.getsize(published) == len(ARCHIVE)


@windows
def test_windows_private_file_acl_is_set_at_creation(tmp_path):
    """D7/D13, Q1: protected DACL, one ACE (full access, current user, no inheritance), owner = current user, read
    through the SAME descriptor right after CreateFileW: no inherited window."""
    sid = _winfs.current_sid()
    fd = _winfs.open(tmp_path / "secret", os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    try:
        security = _winfs.security_of(fd=fd)
        info = os.fstat(fd)
        assert _winfs.is_private(info, mode=0o600, fd=fd)
        assert _winfs.owner_fields(info, fd=fd) == {"acl": "private", "owner": sid}
    finally:
        os.close(fd)
    print("sid", sid, "owner sids", sorted(_winfs.owner_sids()), "security", security)
    assert security == {"owner": sid, "protected": True, "aces": [(0, 0, 0x1F01FF, sid)]}
    assert "S-1-5-18" not in str(security)                            # no SYSTEM (D13 of 4.2.0)
    assert _winfs.is_private(os.stat(tmp_path / "secret"), mode=0o600, path=tmp_path / "secret")


@windows
def test_windows_private_directory_acl_and_refusals(tmp_path):
    sid = _winfs.current_sid()
    private = tmp_path / "private"
    _winfs.mkdir_private(private)
    assert _winfs.security_of(path=private) == {"owner": sid, "protected": True, "aces": [(0, 3, 0x1F01FF, sid)]}
    assert _winfs.is_private(os.stat(private), mode=0o700, path=private)
    with pytest.raises(FileExistsError):
        _winfs.mkdir_private(private)
    _winfs.makedirs_private(tmp_path / "a" / "b")
    assert _winfs.is_private(os.stat(tmp_path / "a" / "b"), mode=0o700, path=tmp_path / "a" / "b")
    # A file created by ordinary means inherits: not private, even inside a private directory.
    inherited = private / "inherited"
    inherited.write_bytes(b"x")
    security = _winfs.security_of(path=inherited)
    assert security["protected"] is False and not _winfs.is_private(os.stat(inherited), mode=0o600, path=inherited)
    assert _winfs.is_owned(os.stat(inherited), path=inherited)
    outside = tmp_path / "plain"
    outside.write_bytes(b"x")
    assert not _winfs.is_private(os.stat(outside), mode=0o600, path=outside)
    with pytest.raises(ValueError):
        _winfs.open(tmp_path / "open-to-all", os.O_WRONLY | os.O_CREAT, 0o644)
    fd, name = _winfs.mkstemp(dir=private, prefix=".tmp.")
    try:
        assert _winfs.is_private(os.fstat(fd), mode=0o600, fd=fd)
    finally:
        os.close(fd)


@windows
def test_windows_mkdir_0o700_owner_rights_ace_is_not_another_user(tmp_path):
    """Run 46404879336: CPython 3.11.18 creates ``os.mkdir(path, 0o700)`` with a protected DACL that holds an OWNER
    RIGHTS (S-1-3-4) ACE (CVE-2024-4030); pytest's ``pytest-of-<user>`` and every temporary file below it inherit it.
    OWNER RIGHTS grants its rights to the object's owner: for an object owned by this user it is not another user."""
    directory = tmp_path / "m700"
    os.mkdir(directory, 0o700)
    inside = directory / "x.json"
    inside.write_text("{}")
    print("mkdir 0o700", _winfs.security_of(path=directory), _winfs.security_of(path=inside))
    for path in (directory, inside):
        info = os.stat(path)
        assert _winfs.is_owned(info, path=path), path
        assert not _winfs.writable_by_others(info, path=path), path


@windows
def test_windows_a_write_ace_for_users_is_writable_by_others(tmp_path):
    """The positive case, never exercised before: an ACE granting a write right to BUILTIN\\Users counts."""
    target = tmp_path / "shared.txt"
    target.write_text("x")
    subprocess.run(["icacls", str(target), "/grant", "*S-1-5-32-545:(W)"], check=True, capture_output=True)
    assert _winfs.writable_by_others(os.stat(target), path=target)


@windows
def test_windows_ordinary_file_in_a_private_directory_is_owned_and_not_shared(tmp_path):
    """Run 46399016363 (suite B, TEMP under a profile-like DACL): every registry written by ``Path.write_text`` was
    refused (``projects.py:107``). An ordinary file of this process, under a private directory, is owned by this
    user (owner = TokenUser or TokenOwner) and writable by nobody else, read through a path AND a descriptor."""
    from memory_os_v4.projects import ProjectRegistry

    private = tmp_path / "private"
    _winfs.mkdir_private(private)
    registry = private / "projects.json"
    registry.write_text(json.dumps({"schema_version": 1, "projects": [{"id": "prj_w1", "aliases": ["w1"],
                        "contexts": [{"id": "main", "root": str(tmp_path / "work")}]}]}))
    info = os.stat(registry)
    facts = {"owner_sids": sorted(_winfs.owner_sids()), "current": _winfs.current_sid()}
    try:
        facts["by_path"] = _winfs.security_of(path=registry)
    except OSError as exc:
        facts["by_path"] = repr(exc)
    fd = _winfs.open(registry, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    try:
        try:
            facts["by_fd"] = _winfs.security_of(fd=fd)
        except OSError as exc:
            facts["by_fd"] = repr(exc)
        import msvcrt

        facts["volume"] = _winfs.volume_of(msvcrt.get_osfhandle(fd))
        facts["fd"] = {"owned": _winfs.is_owned(info, fd=fd), "shared": _winfs.writable_by_others(info, fd=fd),
                       "fields": _winfs.owner_fields(info, fd=fd)}
    finally:
        os.close(fd)
    facts["path"] = {"owned": _winfs.is_owned(info, path=registry),
                     "shared": _winfs.writable_by_others(info, path=registry),
                     "fields": _winfs.owner_fields(info, path=registry)}
    print("ordinary file", facts)
    assert facts["fd"]["owned"] and facts["path"]["owned"], facts
    assert not facts["fd"]["shared"] and not facts["path"]["shared"], facts
    assert facts["fd"]["fields"]["acl"] == "other" and facts["fd"]["fields"]["owner"] in facts["owner_sids"], facts
    assert ProjectRegistry.load(str(registry)).resolve("w1") == "prj_w1"


@windows
def test_windows_identity_by_descriptor(tmp_path):
    import ctypes
    import msvcrt

    fd = _winfs.open(tmp_path / "id", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        info = os.fstat(fd)
        raw = _winfs.BY_HANDLE_FILE_INFORMATION()
        assert _winfs._GetFileInformationByHandle(msvcrt.get_osfhandle(fd), ctypes.byref(raw))
        assert info.st_ino == (raw.nFileIndexHigh << 32) | raw.nFileIndexLow and info.st_ino != 0
        assert info.st_dev == raw.dwVolumeSerialNumber and info.st_nlink == raw.nNumberOfLinks == 1
        os.link(tmp_path / "id", tmp_path / "id2")
        assert os.fstat(fd).st_nlink == 2
        assert (os.lstat(tmp_path / "id").st_dev, os.lstat(tmp_path / "id").st_ino) == (info.st_dev, info.st_ino)
    finally:
        os.close(fd)


@windows
def test_windows_nofollow_refuses_a_symbolic_link(tmp_path):
    target = tmp_path / "real"
    target.write_bytes(b"x")
    link = tmp_path / "link"
    try:
        os.symlink(target, link)
    except OSError as exc:
        pytest.skip(f"declared: no symbolic link on this runner ({exc.winerror})")
    with pytest.raises(OSError) as caught:
        _winfs.open(link, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    assert caught.value.errno == errno.ELOOP
    fd = _winfs.open(link, os.O_RDONLY)                               # without O_NOFOLLOW: followed, as POSIX
    os.close(fd)
    assert _winfs.is_reparse(os.lstat(link))
    assert not _winfs.is_private(os.lstat(link), mode=0o600, path=link)


@windows
def test_windows_reparse_point_junction_is_refused(tmp_path):
    import _winapi

    real = tmp_path / "real-dir"
    _winfs.mkdir_private(real)
    junction = tmp_path / "junction"
    try:
        _winapi.CreateJunction(str(real), str(junction))
    except OSError as exc:
        pytest.skip(f"declared: no junction on this runner ({exc.winerror})")
    info = os.lstat(junction)
    assert _winfs.is_reparse(info)
    assert not _winfs.is_private(info, mode=0o700, path=junction)
    with pytest.raises(OSError):
        _winfs.security_of(path=junction)
    from memory_os_v4.ops import request_journal

    with pytest.raises(ValueError):
        request_journal._parent(junction)


@windows
def test_windows_backup_key_path_walk(tmp_path):
    """The Windows walk of the backup key's directories (``backup._check_key_directories_windows``) under the
    profile-like root of the workflow (C:\\mos-w1): created when every ancestor is owned by this user or by a system
    principal; a junction on the path is refused. The rule is never relaxed for the runner's D:\\ (NETWORK SERVICE)."""
    import _winapi
    from memory_os_v4.ops import backup
    from memory_os_v4.ops.auth import SecretFileError

    chain = [Path(tmp_path.anchor), *reversed(tmp_path.parents[:-1]), tmp_path]
    print("key path walk", [(str(p), _winfs.security_of(path=p)["owner"]) for p in chain])
    key = tmp_path / "keys" / "backup.key"
    assert len(backup.new_backup_key(key)) == 16
    assert os.path.getsize(key) == 32 and _winfs.is_private(os.stat(key), mode=0o600, path=key)
    assert _winfs.is_private(os.stat(key.parent), mode=0o700, path=key.parent)
    real = tmp_path / "real"
    _winfs.mkdir_private(real)
    _winapi.CreateJunction(str(real), str(tmp_path / "junction"))
    assert _winfs.is_link(tmp_path / "junction") and not (tmp_path / "junction").is_symlink()
    assert not _winfs.is_link(real) and not _winfs.is_link(tmp_path / "missing")
    with pytest.raises(SecretFileError, match="junction"):
        backup.new_backup_key(tmp_path / "junction" / "k" / "backup.key")


@windows
def test_windows_client_backup_is_a_private_copy(tmp_path):
    from memory_os_v4.ops import quickstart

    source = tmp_path / "config.json"
    source.write_bytes(b'{"a": 1}\r\n\x1a')
    journal = tmp_path / "journal"
    _winfs.mkdir_private(journal)
    digest = quickstart.backup_client_file(source, journal / "config.json.bak")
    copy = journal / "config.json.bak"
    assert copy.read_bytes() == source.read_bytes() and len(digest) == 64
    assert _winfs.is_private(os.stat(copy), mode=0o600, path=copy)
    assert os.stat(copy).st_mtime_ns == os.stat(source).st_mtime_ns
    with pytest.raises(FileExistsError):
        quickstart.backup_client_file(source, copy)


@windows
def test_windows_only_disk_files_are_opened():
    with pytest.raises(OSError) as caught:
        _winfs.open("NUL", os.O_RDONLY | _winfs.O_NONBLOCK)
    print("NUL refused with", caught.value)
    assert caught.value.errno in (errno.ENXIO, errno.EACCES)          # not a disk file, or no READ_CONTROL on it


@windows
def test_windows_e3_replace_of_a_held_target_is_file_busy(tmp_path):
    """E3/D8: another process holds the target open: 10 more attempts at 50 ms, then file_busy with the path; the
    source and the target are left as they were (never delete-then-rename)."""
    target, source = tmp_path / "target", tmp_path / "source"
    target.write_bytes(b"old")
    source.write_bytes(b"new")
    child = _win_child("import sys; f = open(sys.argv[1], 'rb'); print('READY', flush=True); sys.stdin.readline()",
                       str(target))
    try:
        _ready(child)
        started = time.monotonic()
        with pytest.raises(_winfs.FileBusyError) as caught:
            _winfs.replace(source, target)
        elapsed = time.monotonic() - started
    finally:
        _release(child)
    assert caught.value.code == "file_busy" and str(target) in str(caught.value)
    assert caught.value.errno == errno.EBUSY and caught.value.__cause__.winerror in (5, 32)
    assert elapsed >= _winfs.REPLACE_ATTEMPTS * _winfs.REPLACE_DELAY * 0.9, elapsed
    assert target.read_bytes() == b"old" and source.read_bytes() == b"new"
    _winfs.replace(source, target)                                    # released: replaced
    assert target.read_bytes() == b"new" and not source.exists()


@windows
def test_windows_e3_replace_succeeds_when_the_holder_lets_go_during_the_retries(tmp_path):
    target, source = tmp_path / "target", tmp_path / "source"
    target.write_bytes(b"old")
    source.write_bytes(b"new")
    held = open(target, "rb")                                         # noqa: SIM115 - closed by the timer
    timer = threading.Timer(0.12, held.close)
    timer.start()
    try:
        _winfs.replace(source, target)
    finally:
        timer.join()
        held.close()
    assert target.read_bytes() == b"new"


@windows
def test_windows_locks_are_lockfileex_on_byte_zero(tmp_path):
    lock = tmp_path / "w.lock"
    first = _winfs.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    second = _winfs.open(lock, os.O_RDONLY)
    try:
        _winfs.lock(first)
        with pytest.raises(BlockingIOError):
            _winfs.lock(second)
        with pytest.raises(BlockingIOError):
            _winfs.lock(second, shared=True)
        _winfs.unlock(first)
        _winfs.lock(first, shared=True)
        _winfs.lock(second, shared=True)
        with pytest.raises(BlockingIOError):
            _winfs.lock(first)                                       # exclusive refused while shared is held
    finally:
        os.close(first)
        os.close(second)
    code = ("import os, sys; sys.path.insert(0, sys.argv[2]); from memory_os_v4 import _winfs; "
            "fd = _winfs.open(sys.argv[1], os.O_RDONLY); _winfs.lock(fd); print('READY', flush=True); "
            "sys.stdin.readline()")
    child = subprocess.Popen([sys.executable, "-c", code, str(lock), str(SRC)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    try:
        _ready(child)
        fd = _winfs.open(lock, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                _winfs.lock(fd)
        finally:
            os.close(fd)
    finally:
        _release(child)
    fd = _winfs.open(lock, os.O_RDONLY)                               # the child exited: its lock is gone
    try:
        _winfs.lock(fd)
    finally:
        os.close(fd)


@windows
def test_windows_free_bytes_and_sync_dir(tmp_path):
    from memory_os_v4.ops import storage

    assert _winfs.free_bytes(tmp_path) > 0 and storage.statvfs_free_bytes(tmp_path) > 0
    assert _winfs.sync_dir(tmp_path) is None and _winfs.sync_dir(tmp_path / "missing") is None   # no effect, D23


@windows
def test_windows_relay_journal_is_importable_and_private(tmp_path):
    """W0: the relay could not be imported (``import fcntl``); its journal now runs on Windows."""
    from memory_os_v4.ops import relay  # noqa: F401 - the import itself is the proof
    from memory_os_v4.ops import request_journal

    directory = tmp_path / "relay"
    journal = request_journal.RelayJournal(directory, "http://127.0.0.1:1/mcp/", "w1")
    try:
        record = {"request_id": "r1", "scope": "s", "operation": "op", "raw_args_sha256": "0" * 64,
                  "store_instance_id": "i"}
        journal.append(record, "prepared")
        journal.append({**record, "result_sha256": "1" * 64}, "completed")
        status = journal.status()
        assert status["active_journals"] == 0 and status["errors"] == [] and status["unresolved_count"] == 0
        assert _winfs.is_private(os.stat(directory), mode=0o700, path=directory)
        other = request_journal.scan(directory)                       # the live journal is busy: not adopted
        assert other["active_journals"] == 1 and other["entries"] == []
    finally:
        journal.close()
    assert len(request_journal.scan(directory)["entries"]) == 1


@windows
def test_windows_token_and_secret_checks(tmp_path):
    from memory_os_v4.http_security import load_http_token
    from memory_os_v4.ops import auth

    token = tmp_path / "cfg" / "token"
    assert auth.create_token(token) is True and auth.create_token(token) is False
    assert len(load_http_token(token)) >= 43 and auth.read_token(token)
    plain = tmp_path / "plain-token"
    plain.write_bytes(b"A" * 43)                                     # inherited ACL: refused like a 0644 file
    with pytest.raises(auth.SecretFileError):
        auth.read_token(plain)
    with pytest.raises(ValueError):
        load_http_token(plain)


@windows
def test_windows_p4_plain_file_read_no_longer_raises(tmp_path):
    """E8 (W0: ``check_no_extra_packages`` raised AttributeError at ``qualified_runtime.py:143``, ``O_NOFOLLOW``)."""
    from memory_os_v4.ops import qualified_runtime
    import memory_os_constraints

    plain = tmp_path / "plain.txt"
    plain.write_bytes(b"line\r\n\x1a tail")
    assert qualified_runtime._read_plain_file(plain) == b"line\r\n\x1a tail"
    assert memory_os_constraints._read_plain_regular_file(plain) == b"line\r\n\x1a tail"


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
