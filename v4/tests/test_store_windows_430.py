"""4.3.0, W2: the store on Windows (contract 4.3.0 §3 W2; D8/E3, D9, D10; open question Q2).

Four groups, as in ``test_winfs_430.py``:

- ``test_windows_*``: measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml``: the writer lease is ONE
  ``LockFileEx`` byte, the reserved ``_winfs.WINDOWS_LOCK_OFFSET`` outside the content (D9-B): writer and readers
  exclude each other across processes while writer.lock stays readable by any process; the lease belongs to the open file (its duplicates included), the read-only open is
  ported but still refused until P6-W (D10), the "recreation window" of a live read (Q2), the offline migration lease
  and its no-replace publication (E3, D8), the S4 machine guard (priority class, page files) and ``fsync_file``.
  Every measure is printed on a line starting ``W2-MEASURE`` (the run keeps the log). None may be skipped;
  ``tools/w1/winfs_report.py --tests v4/tests/test_store_windows_430.py`` checks the exact inventory.
- ``test_posix_*``: the POSIX branch makes the very calls it made before 4.3.0.
- ``test_decision_*``: the pure parts, on every system.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import errno
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from memory_os_v4 import _winfs, sqlite_store
from memory_os_v4.ops import storage
from memory_os_v4.sqlite_store import MIN_SQLITE, ReadOnlyStoreError, open_readonly
from memory_os_v4.writer_lock import WriterConflictError, WriterLock

WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
pytestmark = pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old")


def measure(name, **values):
    print("W2-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True), flush=True)


def _env():
    return dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))


def _run(code, *args, **kwargs):
    """A separate process (a lock or a sharing mode held here is another holder for it); its stdout, stripped."""
    done = subprocess.run([sys.executable, "-c", code, *map(str, args)], capture_output=True, text=True,
                          env=_env(), timeout=60, **kwargs)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


PROBE = """
import os, sys
from pathlib import Path
from memory_os_v4 import _winfs
from memory_os_v4.writer_lock import WriterConflictError, WriterLock
data = Path(sys.argv[1])
try:
    WriterLock(data).close()
    writer = "acquired"
except WriterConflictError:
    writer = "conflict"
fd = _winfs.open(data / "writer.lock", os.O_RDONLY | _winfs.O_NOFOLLOW)
try:
    _winfs.lock(fd, shared=True)
    shared = "shared"
except BlockingIOError:
    shared = "busy"
finally:
    os.close(fd)
try:
    read = "read %d bytes" % len((data / "writer.lock").read_bytes())
except OSError as exc:
    read = "refused " + type(exc).__name__ + " winerror=" + str(getattr(exc, "winerror", None))
print(writer, shared, "|", read)
"""


def _probe(data):
    """From another process: can a writer start, can a reader take its shared lock, can writer.lock be read?"""
    out = _run(PROBE, data)
    locks, _, read = out.partition(" | ")
    return locks, read


WRITER = """
import sqlite3, sys
from pathlib import Path
from memory_os_v4.writer_lock import WriterLock
data = Path(sys.argv[1])
lease = WriterLock(data)
live = sqlite3.connect(data / "store.sqlite3")
live.execute("PRAGMA journal_mode=WAL")
live.execute("SELECT count(*) FROM items").fetchone()
print("ready", flush=True)
for line in sys.stdin:
    command, reply = line.strip(), "ok"
    try:
        if command == "close-sqlite":
            live.close()
        elif command == "release":
            lease.close()
        else:
            reply = "error unknown command " + repr(command)
    except Exception as exc:                  # measured, never hidden, never a success
        reply = "error " + type(exc).__name__ + ": " + str(exc)
    print(reply, flush=True)
"""


class ExternalWriter:
    """The service: a live writer (lease + WAL connection) in another process."""

    def __init__(self, data):
        self.process = subprocess.Popen([sys.executable, "-c", WRITER, str(data)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, env=_env())
        assert self.process.stdout.readline().strip() == "ready"

    def send(self, command) -> float:
        start = time.monotonic()
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()
        reply = self.process.stdout.readline().strip()
        seconds = time.monotonic() - start
        measure("writer_" + command, reply=reply, seconds=round(seconds, 3))
        assert reply == "ok", reply                # an exact success (Codex W2 r1): a failed close is "error ..."
        return seconds

    def stop(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            self.process.wait(timeout=60)


def _stopped_store(data):
    """A real store written by the engine, then closed: store.sqlite3 and writer.lock remain."""
    from memory_os_v4 import Config, MemoryV4

    with MemoryV4(config=Config.lexical(data_dir=str(data))) as engine:
        engine.add_facts([{"text": "Synthetic Windows read-only fact."}], project="P")
    return data


def _listing(directory):
    return sorted((p.name, p.stat().st_size) for p in directory.iterdir())


def _identity(path):
    info = os.stat(path)
    return info.st_dev, info.st_ino


def _side_files(data):
    return sorted(p.name for p in data.iterdir() if p.name.endswith(("-wal", "-shm")))


def _migration_fixture():
    spec = importlib.util.spec_from_file_location("w2_migration_fixture", HERE / "test_sqlite_migration.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.source_fixture


# ------------------------------------------------------------------------------------------------ the writer lease
def test_windows_writer_lease_is_one_lockfileex_byte_that_excludes_every_other_holder(tmp_path):
    """D9-B: the engine's lease is ``LockFileEx`` (exclusive, on the reserved byte ``_winfs.WINDOWS_LOCK_OFFSET``,
    never blocking) through ``_winfs.lock``. While it is held, a second lease of this process is refused (registry),
    another process can neither start a writer nor take a reader's shared lock, but READS writer.lock (byte 0 refused
    that read, W2 measure ``writer_lease_held``); nothing is written into writer.lock; once released, both succeed."""
    lease = WriterLock(tmp_path)
    try:
        assert (tmp_path / "writer.lock").stat().st_size == 0                 # the msvcrt branch wrote a byte
        with pytest.raises(WriterConflictError):
            WriterLock(tmp_path)
        locks, read = _probe(tmp_path)
        measure("writer_lease_held", other_process=locks, read_of_the_locked_writer_lock=read)
        assert locks == "conflict busy" and read == "read 0 bytes"                # D9-B: the read is ACCEPTED
    finally:
        lease.close()
    locks, read = _probe(tmp_path)
    measure("writer_lease_released", other_process=locks, read=read)
    assert locks == "acquired shared" and read == "read 0 bytes"
    assert (tmp_path / "writer.lock").stat().st_size == 0


HOLDER_D9B = """
import os, sys
from pathlib import Path
from memory_os_v4 import _winfs
from memory_os_v4.writer_lock import WriterLock
data, held = Path(sys.argv[1]), None
for line in sys.stdin:
    command = line.strip()
    if command == "writer":
        held = WriterLock(data)
        reply = "writer held"
    elif command == "reader":
        held = _winfs.open(data / "writer.lock", os.O_RDONLY | _winfs.O_NOFOLLOW)
        _winfs.lock(held, shared=True)
        reply = "reader held"
    elif command == "release":
        held.close() if isinstance(held, WriterLock) else os.close(held)
        held, reply = None, "released"
    else:
        reply = "error unknown command " + repr(command)
    print(reply, flush=True)
"""

PROBE_D9B = """
import hashlib, json, os, sys
from pathlib import Path
from memory_os_v4 import _winfs
from memory_os_v4.writer_lock import WriterConflictError, WriterLock
data = Path(sys.argv[1])
out = {"pid": os.getpid()}
try:
    WriterLock(data).close()
    out["writer"] = "acquired"
except WriterConflictError:
    out["writer"] = "conflict"
fd = _winfs.open(data / "writer.lock", os.O_RDONLY | _winfs.O_NOFOLLOW)
try:
    _winfs.lock(fd, shared=True)
    out["reader"] = "shared"
except BlockingIOError:
    out["reader"] = "busy"
finally:
    os.close(fd)
try:
    with open(data / "writer.lock", "rb") as handle:
        content = handle.read()
    out["read"] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
except OSError as exc:
    out["read"] = {"refused": type(exc).__name__, "winerror": getattr(exc, "winerror", None)}
print(json.dumps(out, sort_keys=True))
"""


def test_windows_d9b_writer_and_readers_exclude_each_other_across_processes_and_writer_lock_stays_readable(tmp_path):
    """D9-B, the proof required by Romain (contract 4.3.0 §8, D9 amended): between REAL processes on Windows, with
    writer.lock holding known bytes. Process A holds, process B probes (a fresh process each time):

    - A writer: B can start no writer (writer/writer) and take no shared lock (writer/reader), and B READS writer.lock:
      the bytes read are the bytes written;
    - A reader (shared): B can start no writer (reader/writer, the exclusive refused while a shared is held), B takes
      its own shared lock (reader/reader admitted), and B reads the same bytes;
    - A released: B starts a writer and takes a shared lock. writer.lock is never changed (size and bytes)."""
    import hashlib

    content = b"D9-B writer.lock content\r\n" + bytes(range(256)) + b"\x1a\x00 end\n"
    (tmp_path / "writer.lock").write_bytes(content)
    expected = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
    holder = subprocess.Popen([sys.executable, "-c", HOLDER_D9B, str(tmp_path)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True, env=_env())

    def hold(command):
        holder.stdin.write(command + "\n")
        holder.stdin.flush()
        return holder.stdout.readline().strip()

    def probe():
        answer = json.loads(_run(PROBE_D9B, tmp_path))
        assert answer["pid"] != holder.pid and answer["pid"] != os.getpid()      # a third, distinct process
        return answer

    seen = {}
    try:
        seen["holder_writer"] = hold("writer")
        seen["while_writer"] = probe()
        seen["holder_release_writer"] = hold("release")
        seen["holder_reader"] = hold("reader")
        seen["while_reader"] = probe()
        seen["holder_release_reader"] = hold("release")
    finally:
        holder.stdin.close()
        holder.wait(timeout=60)
    seen["released"] = probe()
    seen["final"] = {"bytes": len((tmp_path / "writer.lock").read_bytes()),
                     "equal": (tmp_path / "writer.lock").read_bytes() == content}
    measure("d9b_writer_lock_between_processes", offset=_winfs.WINDOWS_LOCK_OFFSET, expected=expected, **seen)
    assert (seen["holder_writer"], seen["holder_reader"]) == ("writer held", "reader held")
    assert seen["holder_release_writer"] == seen["holder_release_reader"] == "released"
    assert (seen["while_writer"]["writer"], seen["while_writer"]["reader"]) == ("conflict", "busy")
    assert seen["while_writer"]["read"] == expected                    # readable while the exclusive lock is held
    assert (seen["while_reader"]["writer"], seen["while_reader"]["reader"]) == ("conflict", "shared")
    assert seen["while_reader"]["read"] == expected
    assert (seen["released"]["writer"], seen["released"]["reader"]) == ("acquired", "shared")
    assert seen["released"]["read"] == expected and seen["final"] == {"bytes": len(content), "equal": True}


def test_windows_d9b_the_backup_snapshot_reads_writer_lock_under_its_own_exclusive_lock(tmp_path):
    """D9-B, caller review (``ops/backup.py``): the JSONL backup takes writer.lock exclusively (``_try_writer_lock``)
    then copies every file of the store, writer.lock included, by path (``snapshot``). With byte 0 that copy could not
    read the file the process itself held through another handle (the W4 conflict of D9); on the reserved byte it
    reads the exact bytes, while another process still sees the writer lease taken."""
    from memory_os_v4.ops import backup

    content = b"D9-B backup writer.lock\r\n\x00\x1a"
    (tmp_path / "writer.lock").write_bytes(content)
    (tmp_path / "items.jsonl").write_bytes(b"")
    lock = backup._try_writer_lock(tmp_path)
    assert lock not in (None, "busy")
    try:
        other = json.loads(_run(PROBE_D9B, tmp_path))
        files = backup.snapshot(tmp_path)
    finally:
        lock.close()
    measure("d9b_backup_snapshot_under_lock", other_process=other, writer_lock_bytes=len(files.get("writer.lock", b"")))
    assert (other["writer"], other["reader"]) == ("conflict", "busy") and other["read"]["bytes"] == len(content)
    assert files["writer.lock"] == content and files["items.jsonl"] == b""


def test_windows_the_lease_belongs_to_the_open_file_and_its_duplicates(tmp_path):
    """``WriterLock.reserve`` relies on it: a Windows lock is the open file's (the handle and ``os.dup``), as a
    ``flock`` is the open file description's. Closing the original keeps the lease while the duplicate lives; closing
    the last one releases it. And ``reserve`` then ``close`` releases a real lease."""
    path = tmp_path / "writer.lock"
    fd = _winfs.open(path, os.O_RDWR | os.O_CREAT | _winfs.O_NOFOLLOW, 0o600)
    _winfs.lock(fd)
    duplicate = os.dup(fd)
    os.close(fd)
    held, _ = _probe(tmp_path)
    os.close(duplicate)
    released = None
    for _ in range(40):                                  # the system releases a closed handle's lock at cleanup
        released, _ = _probe(tmp_path)
        if released == "acquired shared":
            break
        time.sleep(0.05)
    measure("lease_of_a_duplicate", original_closed=held, last_closed=released)
    assert held == "conflict busy" and released == "acquired shared"

    lease = WriterLock(tmp_path)
    lease.reserve()
    assert lease._reserved_fd is not None
    assert _probe(tmp_path)[0] == "conflict busy"
    lease.close()
    assert _probe(tmp_path)[0] == "acquired shared"


# ------------------------------------------------------------------------------------------- read-only open (D10)
def test_windows_readonly_open_stays_refused_until_p6w(tmp_path):
    """D10: ported in W2, but refused on Windows until P6-W is green (W7): nothing opened, nothing created."""
    data = _stopped_store(tmp_path / "store")
    before = _listing(data)
    with pytest.raises(ReadOnlyStoreError) as caught:
        with open_readonly(data / "store.sqlite3"):
            pass
    assert caught.value.code == "readonly_open_unqualified_platform" and _listing(data) == before


def test_windows_readonly_open_ported_offline_live_and_its_refusals(tmp_path, monkeypatch):
    """The ported protocol, through the D10 seam: offline (shared lock obtained) the stopped store is read with
    ``immutable=1`` and nothing is created; a live writer (another process) is read with ``mode=ro``; a writer that
    holds its lease without SQLite open is ``store_busy_retry``; writer.lock missing is ``writer_lock_missing``; an
    engine of this process is ``readonly_open_in_writer_process``; while a reader is open, no writer starts, in this
    process or another."""
    monkeypatch.setattr(sqlite_store, "_readonly_qualified", lambda: True)
    data = _stopped_store(tmp_path / "store")
    database = data / "store.sqlite3"
    before = _listing(data)
    with open_readonly(database) as connection:
        assert connection.execute("SELECT count(*) FROM items").fetchone()[0] >= 1
        with pytest.raises(WriterConflictError):
            WriterLock(data)                                              # this process: the reader registry
        assert _probe(data)[0] == "conflict shared"                       # another one: the shared lock
    assert _listing(data) == before                                       # offline: nothing created

    writer = ExternalWriter(data)
    try:
        assert _side_files(data) == ["store.sqlite3-shm", "store.sqlite3-wal"]
        with open_readonly(database) as connection:
            assert connection.execute("SELECT count(*) FROM items").fetchone()[0] >= 1
        writer.send("close-sqlite")
        if not _side_files(data):
            with pytest.raises(ReadOnlyStoreError) as caught:
                with open_readonly(database):
                    pass
            assert caught.value.code == "store_busy_retry"
        measure("writer_without_sqlite", side_files=_side_files(data))
        writer.send("release")
    finally:
        writer.stop()

    from memory_os_v4 import Config, MemoryV4
    with MemoryV4(config=Config.lexical(data_dir=str(data))):
        with pytest.raises(ReadOnlyStoreError) as caught:
            with open_readonly(database):
                pass
        assert caught.value.code == "readonly_open_in_writer_process"

    lockless = _stopped_store(tmp_path / "lockless")
    os.remove(lockless / "writer.lock")
    with pytest.raises(ReadOnlyStoreError) as caught:
        with open_readonly(lockless / "store.sqlite3"):
            pass
    assert caught.value.code == "writer_lock_missing"


def test_windows_recreation_window_the_pair_stays_while_a_reader_holds_it(tmp_path, monkeypatch):
    """Q2 (contract 4.3.0 §7), measured. A live read holds -wal/-shm open without ``FILE_SHARE_DELETE``: when the
    service closes SQLite during that read, SQLite cannot delete them, so they stay (same files: identities
    unchanged) and the read goes on; nothing is recreated under it. The baseline, without a reader, is measured too:
    what the service's close leaves, and what a raw ``mode=ro`` open (what 4.1.3 forbade) then creates."""
    monkeypatch.setattr(sqlite_store, "_readonly_qualified", lambda: True)
    data = _stopped_store(tmp_path / "store")
    database = data / "store.sqlite3"
    writer = ExternalWriter(data)
    try:
        with open_readonly(database) as connection:
            held = {name: _identity(data / name) for name in _side_files(data)}
            seconds = writer.send("close-sqlite")
            after_close = {name: _identity(data / name) for name in _side_files(data)}
            rows = connection.execute("SELECT count(*) FROM items").fetchone()[0]
        after_reader = _side_files(data)
        writer.send("release")
    finally:
        writer.stop()
    measure("recreation_window_held", writer_close_seconds=round(seconds, 3), pair_before=sorted(held),
            pair_after_writer_close=sorted(after_close), same_files=after_close == held,
            pair_after_reader_close=after_reader, rows=rows)
    assert len(held) == 2 and after_close == held and rows >= 1

    baseline = _stopped_store(tmp_path / "baseline")
    writer = ExternalWriter(baseline)
    try:
        seconds = writer.send("close-sqlite")
        left = _side_files(baseline)
        writer.send("release")
    finally:
        writer.stop()
    raw = sqlite3.connect(baseline.joinpath("store.sqlite3").as_uri() + "?mode=ro", uri=True)
    try:
        raw.execute("SELECT count(*) FROM items").fetchone()
        created = _side_files(baseline)
    finally:
        raw.close()
    measure("recreation_window_baseline", writer_close_seconds=round(seconds, 3), left_by_the_close=left,
            created_by_a_raw_mode_ro_open=created, left_after_raw_close=_side_files(baseline))


# ------------------------------------------------------------------------------- offline migration lease (W2, E3)
def test_windows_offline_migration_lease_snapshot_and_publication(tmp_path):
    """``offline_lease`` is ``LockFileEx`` (exclusive, on the reserved byte, D9-B): refused while another process runs
    a writer; under it the snapshot reads writer.lock like any other file, by its own handle checked to be the leased
    file (``_read_leased``); the published store is
    found again (``already_migrated``) and exported; the publication never replaces a destination."""
    from memory_os_v4.sqlite_migrate import export, migrate

    source = _migration_fixture()(tmp_path / "source")
    writer = subprocess.Popen([sys.executable, "-c", "import sys\nfrom pathlib import Path\n"
                               "from memory_os_v4.writer_lock import WriterLock\nlease = WriterLock(Path(sys.argv[1]))\n"
                               "print('ready', flush=True)\nsys.stdin.read()\n", str(source)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=_env())
    try:
        assert writer.stdout.readline().strip() == "ready"
        with pytest.raises(RuntimeError, match="active writer"):
            migrate(source, tmp_path / "target")
    finally:
        writer.stdin.close()
        writer.wait(timeout=60)
    plan = migrate(source, tmp_path / "target")
    assert plan["dry_run"] and plan["files"]["writer.lock"]["bytes"] == 0
    published = migrate(source, tmp_path / "target", apply=True)
    target = tmp_path / "target"
    assert (target / "store.sqlite3").is_file() and published["comparison"]["archived_files"] >= 1
    assert migrate(source, tmp_path / "target")["already_migrated"] is True
    exported = export(target, tmp_path / "exported")
    assert (tmp_path / "exported" / "items.jsonl").is_file() and exported["automatic_downgrade"] is False
    stages = [p.name for p in tmp_path.iterdir() if ".migrating-" in p.name or ".exporting-" in p.name]
    measure("migration", published=sorted(p.name for p in target.iterdir()), stages_left=stages)
    assert stages == []


def test_windows_publication_is_no_replace_and_waits_for_a_file_held_elsewhere(tmp_path, monkeypatch):
    """E3, D8: the stage is renamed by ``MoveFileExW`` without replacement. A file of the stage held open by another
    process blocks the rename: it is retried (10 times at 50 ms); a holder that lets go in time is waited for, one
    that keeps it makes ``file_busy``, the stage intact and no destination. An existing destination is refused."""
    from memory_os_v4.sqlite_migrate import _publish

    def stage(name):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "store.sqlite3").write_bytes(b"synthetic")
        return directory

    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(ValueError, match="Destination exists"):
        _publish(stage("stage-a"), existing)

    outcomes = {}
    real_sleep = time.sleep
    for name in ("brief", "long"):
        directory = stage("stage-" + name)
        holder = subprocess.Popen([sys.executable, "-c", HOLD, str(directory / "store.sqlite3")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=_env())
        assert holder.stdout.readline().strip() == "held"
        pauses = []

        def pause(seconds):          # 4.5.0 (Lot 0): the brief holder lets go at the third retry, not after 0.2 s
            pauses.append(seconds)
            if name == "brief" and len(pauses) == 3:
                holder.communicate(timeout=60)
            real_sleep(seconds)
        monkeypatch.setattr(time, "sleep", pause)
        start = time.monotonic()
        try:
            _publish(directory, tmp_path / ("published-" + name))
            outcomes[name] = "published"
        except _winfs.FileBusyError as exc:
            outcomes[name] = exc.code
        outcomes[name + "_seconds"] = round(time.monotonic() - start, 3)
        outcomes[name + "_pauses"] = len(pauses)
        assert set(pauses) == {0.05}                       # D8: 50 ms apart
        monkeypatch.setattr(time, "sleep", real_sleep)
        if holder.poll() is None:
            holder.communicate(timeout=60)
    measure("publication_with_a_held_file", **outcomes)
    assert outcomes["brief"] == "published" and (tmp_path / "published-brief" / "store.sqlite3").is_file()
    assert 3 <= outcomes["brief_pauses"] <= outcomes["long_pauses"] == _winfs.REPLACE_ATTEMPTS
    assert outcomes["long"] == "file_busy" and (tmp_path / "stage-long" / "store.sqlite3").read_bytes() == b"synthetic"
    assert not (tmp_path / "published-long").exists()


# ------------------------------------------------- a failed migration or export on Windows (Codex W2 r1, B1 and B2)
HOLD = """
import sys
with open(sys.argv[1], "rb"):
    print("held", flush=True)
    sys.stdin.read()
"""


class Holder:
    """Another process that keeps one file open (``open(..., "rb")``: no ``FILE_SHARE_DELETE``) until released."""

    def __init__(self, path):
        self.process = subprocess.Popen([sys.executable, "-c", HOLD, str(path)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, env=_env())
        assert self.process.stdout.readline().strip() == "held"

    def release(self):
        if self.process.poll() is None:
            self.process.stdin.close()
        assert self.process.wait(timeout=60) == 0


def _exclusive_open_error(path) -> int:
    """0 when ``path`` opens with NO sharing (``CreateFileW``, share mode 0): then no handle on it remains, in this
    process or another; otherwise the Windows error (32: a handle is still open somewhere)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)   # GENERIC_READ, OPEN_EXISTING
    if handle in (None, ctypes.c_void_p(-1).value):
        return ctypes.get_last_error()
    kernel32.CloseHandle(handle)
    return 0


def _tree_bytes(directory):
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


def _residue(parent, name):
    """What a failed operation on ``parent / name`` left beside it: a stage, or a discarded stage."""
    return sorted(p.name for p in parent.iterdir() if p.name.startswith("." + name + "."))


def _counted_fault(ordinal, message):
    seen = []

    def fail(point):
        seen.append(point)
        if len(seen) == ordinal + 1:
            raise OSError(message.format(point=point))
    return fail


def test_windows_migration_fault_raises_its_own_error_and_leaves_no_handle(tmp_path):
    """B1: the complete ``migrate``, a fault injected at EVERY boundary (``after_receipt_sequence``: the ``RETURNING``
    cursor of the CI failure, included). The error raised is the injected one, unchanged (type, message, no note);
    nothing is left beside the target (the stage was renamed and removed); the source is unchanged. The rename alone
    would not prove that no handle remained: a holder opened with ``FILE_SHARE_DELETE`` lets the rename succeed and
    may still hold files, the removal of the ``.discarding-*`` then being partial and reported only as a note. Here
    the proof is the absence of any note AND of any residue: every file of the stage was removed, so none was
    still open."""
    from memory_os_v4.sqlite_migrate import _files, migrate

    source = _migration_fixture()(tmp_path / "source")
    before = _files(source)
    boundaries = []
    migrate(source, tmp_path / "trace", apply=True, fault_hook=boundaries.append)
    assert {"after_receipt_retention", "after_receipt_sequence", "after_commit", "before_publish"} <= set(boundaries)
    failures = []
    for ordinal, point in enumerate(boundaries):
        target = tmp_path / f"t{ordinal}"
        with pytest.raises(OSError) as caught:
            migrate(source, target, apply=True, fault_hook=_counted_fault(ordinal, f"injected {ordinal}:{{point}}"))
        error, residue = caught.value, _residue(tmp_path, target.name)
        if (type(error) is not OSError or str(error) != f"injected {ordinal}:{point}"
                or getattr(error, "__notes__", None) or residue or target.exists() != (point == "after_publish")):
            failures.append({"point": point, "error": repr(error), "notes": getattr(error, "__notes__", None),
                             "residue": residue})
    measure("migration_faults", boundaries=len(boundaries), failures=failures)
    assert failures == []
    assert _files(source) == before


def test_windows_migration_stage_held_elsewhere_stays_intact_and_the_error_is_kept(tmp_path):
    """B1, a stage that another process holds. (1) Held from ``before_publish`` on: the publication waits (D8), then
    ``file_busy`` is what is raised (never a WinError 32 of the cleanup), with a note; the stage stays, byte for
    byte, under its name; every other file of it opens with no sharing (no handle of ours). (2) A fault injected at
    ``after_receipt_sequence`` (the store open, a ``RETURNING`` statement just run) while another process holds
    ``migration-intent.json``: the injected error, with a note; the stage stays; the store's files open with no
    sharing: its connection was really closed. Then, released: a new ``migrate`` reports both kept stages
    (``abandoned_stages``), and they can be renamed (no handle anywhere)."""
    from memory_os_v4.sqlite_migrate import migrate

    source = _migration_fixture()(tmp_path / "source")
    target = tmp_path / "target"
    holders, kept = [], {}

    def hold_before_publish(point):
        if point == "before_publish":
            stage = next(tmp_path.glob(".target.migrating-*"))
            kept["busy"] = (stage, _tree_bytes(stage))
            holders.append(Holder(stage / "migration.json"))

    def hold_then_fail(point):
        if point == "after_receipt_sequence":
            stage = next(p for p in tmp_path.glob(".target.migrating-*") if p != kept["busy"][0])
            kept["fault"] = (stage, (stage / "migration-intent.json").read_bytes())
            holders.append(Holder(stage / "migration-intent.json"))
            raise OSError("injected after_receipt_sequence")

    try:
        with pytest.raises(_winfs.FileBusyError) as busy:
            migrate(source, target, apply=True, fault_hook=hold_before_publish)
        stage, files = kept["busy"]
        busy_notes = getattr(busy.value, "__notes__", [])
        busy_open = {name: _exclusive_open_error(stage / name) for name in files if name != "migration.json"}
        busy_intact = _tree_bytes(stage) == files

        with pytest.raises(OSError) as fault:
            migrate(source, target, apply=True, fault_hook=hold_then_fail)
        fault_stage, intent = kept["fault"]
        fault_notes = getattr(fault.value, "__notes__", [])
        fault_open = {p.name: _exclusive_open_error(p) for p in fault_stage.iterdir()
                      if p.name != "migration-intent.json"}
        fault_intact = (fault_stage / "migration-intent.json").read_bytes() == intent
        residue = _residue(tmp_path, "target")
    finally:
        for holder in holders:
            holder.release()
    measure("migration_stage_held", busy_error=busy.value.code, busy_notes=busy_notes, busy_open=busy_open,
            fault_error=str(fault.value), fault_notes=fault_notes, fault_open=fault_open, residue=residue)
    assert busy.value.code == "file_busy" and len(busy_notes) == 1 and "stage kept intact" in busy_notes[0]
    assert busy_intact and busy_open and set(busy_open.values()) == {0}
    assert type(fault.value) is OSError and str(fault.value) == "injected after_receipt_sequence"
    assert len(fault_notes) == 1 and "stage kept intact" in fault_notes[0]
    assert fault_intact and "store.sqlite3" in fault_open and set(fault_open.values()) == {0}
    assert residue == sorted([stage.name, fault_stage.name]) and not target.exists()

    report = migrate(source, target, apply=True)
    assert report["abandoned_stages"] == sorted([stage.name, fault_stage.name])
    for ordinal, kept_stage in enumerate((stage, fault_stage)):
        os.rename(kept_stage, tmp_path / f"audit-{ordinal}")


def test_windows_export_fault_keeps_its_error_and_a_stage_held_elsewhere(tmp_path):
    """B1 for the complete ``export``: a fault injected while writing the stage raises the injected error unchanged and
    leaves nothing; a fault injected before the publication while another process holds a file of the stage raises
    the injected error with a note, the stage intact; released, it can be renamed, and an export succeeds."""
    from memory_os_v4.sqlite_migrate import export, migrate

    source = _migration_fixture()(tmp_path / "source")
    target = tmp_path / "target"
    migrate(source, target, apply=True)
    points = []
    export(target, tmp_path / "trace", fault_hook=points.append)
    ordinal = points.index("after_export_file:items.jsonl")
    with pytest.raises(OSError) as plain:
        export(target, tmp_path / "out-a", fault_hook=_counted_fault(ordinal, "injected {point}"))
    plain_residue = _residue(tmp_path, "out-a")

    holders, kept = [], {}

    def hold_then_fail(point):
        if point == "before_export_publish":
            stage = next(tmp_path.glob(".out-b.exporting-*"))
            kept["stage"] = (stage, _tree_bytes(stage))
            holders.append(Holder(stage / "items.jsonl"))
            raise OSError("injected before_export_publish")

    try:
        with pytest.raises(OSError) as held:
            export(target, tmp_path / "out-b", fault_hook=hold_then_fail)
        stage, files = kept["stage"]
        held_open = {name: _exclusive_open_error(stage / name) for name in files if name != "items.jsonl"}
        held_intact = _tree_bytes(stage) == files
    finally:
        for holder in holders:
            holder.release()
    notes = getattr(held.value, "__notes__", [])
    measure("export_faults", plain_error=str(plain.value), plain_notes=getattr(plain.value, "__notes__", None),
            plain_residue=plain_residue, held_error=str(held.value), held_notes=notes, held_open=held_open)
    assert type(plain.value) is OSError and str(plain.value) == "injected after_export_file:items.jsonl"
    assert getattr(plain.value, "__notes__", None) is None and plain_residue == [] and not (tmp_path / "out-a").exists()
    assert type(held.value) is OSError and str(held.value) == "injected before_export_publish"
    assert len(notes) == 1 and "stage kept intact" in notes[0]
    assert held_intact and held_open and set(held_open.values()) == {0} and not (tmp_path / "out-b").exists()
    os.rename(stage, tmp_path / "audit-export")
    assert export(target, tmp_path / "out-c")["automatic_downgrade"] is False


UTF8_CHILD = """
import json, locale, os, signal, sys
from pathlib import Path
from memory_os_v4.sqlite_migrate import export, migrate
from memory_os_v4.sqlite_store import SQLiteStore
step, source, target = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
info = {"utf8_mode": sys.flags.utf8_mode, "encoding": locale.getpreferredencoding(False)}
if step == "interrupted":
    print(json.dumps(info), flush=True)
    def kill(point):
        if point == "after_commit":
            os.kill(os.getpid(), signal.SIGTERM)          # TerminateProcess: the stage is abandoned as it is
    migrate(source, target, apply=True, fault_hook=kill)
else:
    report = migrate(source, target, apply=True)
    info["abandoned_stages"] = report["abandoned_stages"]
    info["already_migrated"] = migrate(source, target)["already_migrated"]       # migration.json read again
    info["export"] = sorted(export(target, Path(sys.argv[4]))["files"])
    info["original"] = sorted(export(target, Path(sys.argv[5]), original=True)["files"])   # and again
    store = SQLiteStore(target)
    try:
        info["item_versions"] = store._connection.execute("SELECT count(*) FROM item_versions").fetchone()[0]
    finally:
        store.close()
    print(json.dumps(info), flush=True)
"""


def test_windows_migration_manifests_are_utf8_without_the_utf8_mode(tmp_path):
    """B2: in child processes WITHOUT Python's UTF-8 mode (``PYTHONUTF8=0`` and ``-X utf8=0``; the workflow sets
    ``PYTHONUTF8=1``), under a path with accents and non-Western letters: a migration interrupted natively
    (``TerminateProcess``) leaves a stage whose ``migration-intent.json`` is UTF-8; the resumption reads it
    (``abandoned_stages``), publishes a ``migration.json`` in UTF-8 (the stage name is in it), which is read again
    (``already_migrated``, original export); the store reopens and exports."""
    from memory_os_v4.sqlite_migrate import offline_lease
    from memory_os_v4.sqlite_store import _json
    from memory_os_v4.ops.storecheck import loads_strict

    root = tmp_path / "données-日本語-Ω"
    root.mkdir()
    source = _migration_fixture()(root / "source")
    target = root / "cible-é-日本語"
    env = {**_env(), "PYTHONUTF8": "0"}

    def child(*args):
        return subprocess.run([sys.executable, "-X", "utf8=0", "-c", UTF8_CHILD, *map(str, args)], capture_output=True,
                              text=True, errors="replace", env=env, timeout=120)

    interrupted = child("interrupted", source, target)
    first = json.loads(interrupted.stdout.splitlines()[0]) if interrupted.stdout else {}
    assert interrupted.returncode == 15, (interrupted.returncode, interrupted.stdout, interrupted.stderr[-4000:])
    stages = sorted(root.glob("." + target.name + ".migrating-*"))
    assert len(stages) == 1 and not target.exists()
    intent = (stages[0] / "migration-intent.json").read_bytes()
    for _ in range(200):                     # the system releases a terminated process's lock at its cleanup
        try:
            with offline_lease(source.resolve()):
                break
        except RuntimeError:
            time.sleep(0.05)
    resumed = child("resume", source, target, root / "export-é", root / "original-Ω")
    assert resumed.returncode == 0, (resumed.stdout, resumed.stderr[-4000:])
    info = json.loads(resumed.stdout.splitlines()[-1])
    manifest = (target / "migration.json").read_bytes()
    measure("manifests_utf8", child_utf8_mode=[first.get("utf8_mode"), info["utf8_mode"]],
            child_encoding=info["encoding"], intent_bytes=len(intent), manifest_bytes=len(manifest),
            abandoned=info["abandoned_stages"], item_versions=info["item_versions"])
    assert first.get("utf8_mode") == 0 and info["utf8_mode"] == 0
    assert loads_strict(intent)["source"] == str(source.resolve())
    assert intent == (_json(loads_strict(intent)) + "\n").encode("utf-8") and "日本語".encode() in intent
    assert info["abandoned_stages"] == [stages[0].name] and info["already_migrated"] is True
    assert manifest == (_json(loads_strict(manifest)) + "\n").encode("utf-8")
    assert stages[0].name.encode("utf-8") in manifest
    assert "items.jsonl" in info["export"] and "items.jsonl" in info["original"] and info["item_versions"] == 4
    assert (root / "export-é" / "items.jsonl").is_file()


# ------------------------------------------------------------------------------------- S4 machine guard (storage)
def test_windows_machine_guard_reads_the_priority_class_and_the_page_files(tmp_path):
    """``nice 15`` is the IDLE priority class: this process (NORMAL) is refused before anything else, a child started
    in IDLE passes. The page files in use are read by ``NtQuerySystemInformation`` and compared with what
    ``Win32_PageFileUsage`` reports (MB, measured at another instant)."""
    assert storage.windows_priority_class() != storage.IDLE_PRIORITY_CLASS and storage.low_priority() is False
    settings = SimpleNamespace(store_dir=tmp_path / "store", backup_dir=tmp_path / "backups", ops_dir=tmp_path / "ops")
    real_margin = storage.margin
    storage.margin = lambda s: {"ok": True}             # the runner's free space is not what is measured here
    try:
        with pytest.raises(RuntimeError, match="requires nice 15"):
            storage.machine_guard(settings)
    finally:
        storage.margin = real_margin
    child = _run("from memory_os_v4.ops import storage\nprint(storage.low_priority(), storage.windows_priority_class())",
                 creationflags=subprocess.IDLE_PRIORITY_CLASS)
    used = storage.windows_pagefile_used_bytes()
    cim = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_PageFileUsage | Measure-Object CurrentUsage -Sum).Sum"],
                         capture_output=True, text=True, timeout=120)
    reported = cim.stdout.strip()
    measure("machine_guard", priority_class=hex(storage.windows_priority_class()), idle_child=child,
            pagefile_used_bytes=used, win32_pagefileusage_mb=reported or None)
    assert child == f"True {storage.IDLE_PRIORITY_CLASS}"
    assert isinstance(used, int) and used >= 0
    if reported.isdigit():
        assert abs(used - int(reported) * 2**20) <= max(256 * 2**20, int(reported) * 2**20 // 4), (used, reported)


def test_windows_fsync_file_flushes_through_a_write_handle(tmp_path):
    """The read-only ``fsync`` of the product (S4 registration and snapshot, JSONL sources) was ``EBADF`` on Windows:
    ``FlushFileBuffers`` needs write access. ``fsync_file`` flushes through a write handle, creating, truncating and
    following nothing."""
    path = tmp_path / "log.jsonl"
    path.write_bytes(b'{"ok": true}\n')
    with path.open("rb") as fh:
        with pytest.raises(OSError) as caught:
            os.fsync(fh.fileno())
    assert caught.value.errno == errno.EBADF
    _winfs.fsync_file(path)
    assert path.read_bytes() == b'{"ok": true}\n'
    with pytest.raises(FileNotFoundError):
        _winfs.fsync_file(tmp_path / "missing")
    assert not (tmp_path / "missing").exists()
    os.symlink(path, tmp_path / "link")
    with pytest.raises(OSError) as caught:
        _winfs.fsync_file(tmp_path / "link")
    assert caught.value.errno == errno.ELOOP


# ---------------------------------------------------------------------------------------- S4 leases and the flow
S4_LEASE = """
import sys
from pathlib import Path
from types import SimpleNamespace
from memory_os_v4.ops import sqlite_backup as s4
try:
    s4.lease(SimpleNamespace(ops_dir=Path(sys.argv[1])))
    print("acquired")
except BlockingIOError:
    print("busy")
"""


def test_windows_s4_lease_is_private_and_exclusive(tmp_path):
    """The S4 lease (one backup or drill per ops installation): a private file (``is_private`` on its handle) locked
    by ``LockFileEx``; another process is refused while it is held, and takes it once released."""
    from memory_os_v4.ops import sqlite_backup as s4

    ops = tmp_path / "ops"
    fd = s4.lease(SimpleNamespace(ops_dir=ops))
    try:
        assert _winfs.is_private(os.fstat(fd), mode=0o600, fd=fd, effective=False)
        held = _run(S4_LEASE, ops)
    finally:
        os.close(fd)
    released = _run(S4_LEASE, ops)
    measure("s4_lease", held=held, released=released)
    assert held == "busy" and released == "acquired"


S4_FLOW = """
import json, sys
from contextlib import closing
from pathlib import Path
from memory_os_v4 import Config, MemoryV4
from memory_os_v4.ops import sqlite_backup as s4, storage
from memory_os_v4.ops.backup import load_or_create_key
from memory_os_v4.ops.settings import OpsSettings
from memory_os_v4.sqlite_store import SQLiteStore
root = Path(sys.argv[1])
store = root / "lexical-store"
facts = ["The harbour ferry Mistral leaves the north quay at 07:40 on weekdays.",
         "Camille Rousseau repairs accordion bellows in the workshop on Rue des Tanneurs.",
         "Invoice QL-410-0007 covers twelve oak barrels delivered to the Verdier cellar.",
         "Backup tape LTO-0410 holds the cartography scans of the estuary dredging plan."]
queries = ["ferry Mistral north quay", "accordion bellows workshop", "oak barrels invoice", "backup tape estuary"]
def rankings(engine):
    return {q: [hit.item.text for hit in engine.search(q, top_k=4, project="w2", rerank=False)] for q in queries}
report = {"priority_class": storage.windows_priority_class(), "pagefile_used_bytes": storage.windows_pagefile_used_bytes()}
with MemoryV4(config=Config.lexical(data_dir=str(store))) as engine:
    engine.add_facts([{"text": text} for text in facts], project="w2", event_time=1795000000.0)
    report["after_write"] = rankings(engine)
settings = OpsSettings.from_env()
load_or_create_key(settings.backup_key)
with closing(SQLiteStore(store)):
    backup = s4.backup(settings, apply=True)
    drill = (s4.restore_drill(settings, archive=settings.backup_dir / backup["archive"], apply=True)
             if backup.get("ok") else None)
report["backup"], report["restore"] = backup, drill
if backup.get("ok") and drill and drill.get("ok"):
    restored = root / "restored"
    s4.verify_archive(settings.backup_dir / backup["archive"], s4.load_key(settings.backup_key), restored)
    with MemoryV4(config=Config.lexical(data_dir=str(restored), write_mode="read_only")) as engine:
        report["after_restore"] = rankings(engine)
print("W2-FLOW " + json.dumps(report, default=str, sort_keys=True))
"""


def test_windows_s4_online_backup_and_restore_drill_of_a_lexical_store(tmp_path):
    """A measure toward P6-W (D10), NOT P6-W itself (that is W7, after Point B): in a child process of IDLE priority
    (the S4 guard), a brand-new lexical store is written, backed up online by S4 (writer open), its archive drilled
    in quarantine and restored; the rankings after the restore equal those after the write."""
    home = tmp_path / "home"
    home.mkdir()
    env = {**_env(), "HOME": str(home), "USERPROFILE": str(home), "MEMORY_V4_DIR": str(tmp_path / "lexical-store"),
           "MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), "MEMORY_V4_BACKUP_DIR": str(tmp_path / "backups"),
           "MEMORY_V4_BACKUP_KEY": str(tmp_path / "backup.key"),
           "MEMORY_V4_TOKEN_FILE": str(tmp_path / "never-a-real.token"),
           "MEMORY_V4_SQLITE_STORAGE_POLICY": "adaptive_v1", "MEMORY_V4_URL": "http://127.0.0.1:9/mcp/"}
    done = subprocess.run([sys.executable, "-c", S4_FLOW, str(tmp_path)], capture_output=True, text=True, env=env,
                          timeout=600, creationflags=subprocess.IDLE_PRIORITY_CLASS)
    line = next((x for x in done.stdout.splitlines() if x.startswith("W2-FLOW ")), None)
    assert done.returncode == 0 and line, (done.returncode, done.stdout[-2000:], done.stderr[-4000:])
    report = json.loads(line[len("W2-FLOW "):])
    backup, drill = report["backup"] or {}, report["restore"] or {}
    measure("s4_flow", priority_class=hex(report["priority_class"]), pagefile_used_bytes=report["pagefile_used_bytes"],
            backup_ok=backup.get("ok"), backup_error=backup.get("error"), drill_ok=drill.get("ok"),
            drill_error=drill.get("error"), rankings_equal=report.get("after_restore") == report["after_write"])
    assert report["priority_class"] == storage.IDLE_PRIORITY_CLASS
    assert backup.get("ok") is True, backup
    assert drill.get("ok") is True, drill
    assert report["after_write"] and all(report["after_write"].values())
    assert report["after_restore"] == report["after_write"]


# ------------------------------------------------------------------------------------------------- POSIX branch
def test_posix_writer_lease_makes_the_same_flock_calls(tmp_path, monkeypatch):
    """D9 on POSIX: ``_winfs.lock``/``unlock`` are ``flock(LOCK_EX | LOCK_NB)`` and ``flock(LOCK_UN)``, the calls of
    4.2.0; writer.lock is left as it was."""
    import fcntl

    calls, real = [], fcntl.flock
    monkeypatch.setattr(fcntl, "flock", lambda fd, operation: calls.append(operation) or real(fd, operation))
    lease = WriterLock(tmp_path)
    lease.close()
    assert calls == [fcntl.LOCK_EX | fcntl.LOCK_NB, fcntl.LOCK_UN]
    assert (tmp_path / "writer.lock").read_bytes() == b""


def test_posix_low_priority_is_getpriority_15(monkeypatch, tmp_path):
    """The S4 guard on POSIX still reads ``os.getpriority(PRIO_PROCESS, 0) >= 15``."""
    seen = []
    monkeypatch.setattr(os, "getpriority", lambda *args: seen.append(args) or 14)
    assert storage.low_priority() is False
    settings = SimpleNamespace(store_dir=tmp_path, backup_dir=tmp_path / "b", ops_dir=tmp_path / "o")
    monkeypatch.setattr(storage, "margin", lambda s: {"ok": True})
    with pytest.raises(RuntimeError, match="requires nice 15"):
        storage.machine_guard(settings)
    monkeypatch.setattr(os, "getpriority", lambda *args: seen.append(args) or 15)
    assert storage.low_priority() is True
    assert set(seen) == {(os.PRIO_PROCESS, 0)}


def test_posix_fsync_file_is_open_rb_then_fsync(tmp_path, monkeypatch):
    path = tmp_path / "f"
    path.write_bytes(b"x")
    flushed = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: flushed.append(os.fstat(fd).st_ino) or real(fd))
    _winfs.fsync_file(path)
    assert flushed == [path.stat().st_ino] and path.read_bytes() == b"x"


def test_posix_migration_manifests_keep_their_text_write(tmp_path, monkeypatch):
    """B2 changes Windows only: on POSIX both manifests are still written by ``Path.open("w")`` (the locale's
    encoding: UTF-8 here, as in the harness), the bytes ``_json(...) + "\\n"`` encoded in UTF-8, a path with accents
    and non-Western letters included."""
    from memory_os_v4.ops.storecheck import loads_strict
    from memory_os_v4.sqlite_migrate import migrate
    from memory_os_v4.sqlite_store import _json

    modes, real = {}, Path.open
    monkeypatch.setattr(Path, "open", lambda self, mode="r", *a, **k: modes.setdefault(self.name, []).append(mode)
                        or real(self, mode, *a, **k))
    root = tmp_path / "données-日本語-Ω"
    root.mkdir()
    source = _migration_fixture()(root / "source")
    target = root / "cible-é-日本語"
    migrate(source, target, apply=True)
    assert modes["migration-intent.json"] == ["w"] and modes["migration.json"] == ["w"]
    intent, manifest = (target / "migration-intent.json").read_bytes(), (target / "migration.json").read_bytes()
    digest = loads_strict(manifest)["source_sha256"]
    assert intent == (_json({"source": str(source.resolve()), "source_sha256": digest}) + "\n").encode("utf-8")
    assert "日本語".encode() in intent and manifest == (_json(loads_strict(manifest)) + "\n").encode("utf-8")


def test_posix_failed_migration_closes_then_removes_the_stage(tmp_path, monkeypatch):
    """B1 changes Windows only: on POSIX a failure still closes the stage's store, then ``rmtree`` of the stage. Both
    calls are observed, and the close of the stage's store comes BEFORE the removal; no rename."""
    from memory_os_v4 import sqlite_migrate

    calls, real, real_close = [], sqlite_migrate.shutil.rmtree, sqlite_migrate.SQLiteStore.close

    def close(self):
        if Path(self.db_path).parent.name.startswith(".target.migrating-"):
            calls.append("close")
        return real_close(self)

    monkeypatch.setattr(sqlite_migrate.SQLiteStore, "close", close)
    monkeypatch.setattr(sqlite_migrate.shutil, "rmtree", lambda path: calls.append(Path(path).name) or real(path))
    monkeypatch.setattr(sqlite_migrate.os, "rename", lambda *a: calls.append("rename"))
    source = _migration_fixture()(tmp_path / "source")

    def fail(point):
        if point == "after_receipt_sequence":
            raise OSError("injected")

    with pytest.raises(OSError, match="^injected$"):
        sqlite_migrate.migrate(source, tmp_path / "target", apply=True, fault_hook=fail)
    assert len(calls) == 2 and calls[0] == "close", calls
    assert calls[1].startswith(".target.migrating-") and _residue(tmp_path, "target") == []


def test_posix_migration_snapshot_ignores_the_lease_descriptor(tmp_path):
    """POSIX keeps reading writer.lock by its path (``flock`` is advisory): the lease argument is not used there."""
    from memory_os_v4.sqlite_migrate import _files

    source = _migration_fixture()(tmp_path / "source")
    assert _files(source, lease=-1) == _files(source)


# --------------------------------------------------------------------------------------------- pure decisions
def test_decision_d9b_the_leased_writer_lock_is_read_ordinarily_and_only_if_it_is_the_leased_file(tmp_path):
    """D9-B (``sqlite_migrate._read_leased``, used on Windows): writer.lock is read like any other file (its own
    handle), and only if that handle is the leased file itself; another file under the path is refused."""
    from memory_os_v4.sqlite_migrate import _read_leased

    leased, other = tmp_path / "writer.lock", tmp_path / "other.lock"
    leased.write_bytes(b"leased bytes\r\n")
    other.write_bytes(b"other")
    lease = os.open(leased, os.O_RDONLY)
    try:
        assert _read_leased(leased, lease) == b"leased bytes\r\n"
        with pytest.raises(ValueError, match="changed under the offline lease"):
            _read_leased(other, lease)
    finally:
        os.close(lease)


def test_decision_pagefile_list_is_summed_and_a_malformed_list_refused():
    """``SYSTEM_PAGEFILE_INFORMATION``: ``TotalInUse`` summed along ``NextEntryOffset``; no page file is 0; a list
    that leaves the buffer, is truncated, or uses more than its size is refused (swap not attested)."""
    import struct

    def entry(following, size, in_use, peak=0):
        return struct.pack("<4I", following, size, in_use, peak) + bytes(16)        # + UNICODE_STRING (x64)

    assert storage.pagefile_in_use_pages(b"") == 0
    assert storage.pagefile_in_use_pages(entry(0, 1000, 10)) == 10
    assert storage.pagefile_in_use_pages(entry(32, 1000, 10) + entry(0, 500, 7)) == 17
    for bad in (entry(64, 1000, 10) + entry(0, 500, 7),            # beyond the buffer
                entry(32, 1000, 10) + entry(2**32 - 32, 500, 7),    # an offset that leaves it
                entry(0, 10, 11),                                   # more in use than its size
                b"\x00" * 8):                                       # truncated
        with pytest.raises(RuntimeError, match="Swap cannot be attested"):
            storage.pagefile_in_use_pages(bad)


def test_decision_stage_discard_never_replaces_the_error(tmp_path, monkeypatch):
    """The Windows branch of ``_discard_stage``, on every system: a renamable stage is renamed to
    ``.<destination>.discarding-<uuid>`` then removed, without a note; a stage that cannot be renamed (``file_busy``)
    stays intact and the error gets a note; a removal or a store close that fails after that is a note too. The
    error object is never replaced (the caller re-raises it)."""
    from memory_os_v4 import sqlite_migrate

    monkeypatch.setattr(sqlite_migrate._winfs, "WINDOWS", True)

    def stage(name):
        directory = tmp_path / (".target.migrating-" + name)
        directory.mkdir()
        (directory / "store.sqlite3").write_bytes(b"synthetic")
        return directory

    renamed = []
    real_rename = os.rename
    monkeypatch.setattr(sqlite_migrate.os, "rename", lambda a, b: renamed.append(Path(b).name) or real_rename(a, b))
    error = OSError("original")
    sqlite_migrate._discard_stage(error, stage("a"), tmp_path / "target")
    assert getattr(error, "__notes__", None) is None and _residue(tmp_path, "target") == []
    assert len(renamed) == 1 and renamed[0].startswith(".target.discarding-")

    real_retrying = sqlite_migrate._winfs.replace_retrying

    def busy(source, target, **kwargs):
        raise _winfs.FileBusyError(target)

    monkeypatch.setattr(sqlite_migrate._winfs, "replace_retrying", busy)
    held = stage("b")
    error = OSError("original")
    sqlite_migrate._discard_stage(error, held, tmp_path / "target")
    assert str(error) == "original" and len(error.__notes__) == 1 and "stage kept intact" in error.__notes__[0]
    assert (held / "store.sqlite3").read_bytes() == b"synthetic"

    monkeypatch.setattr(sqlite_migrate._winfs, "replace_retrying", real_retrying)

    def refused(path):
        raise PermissionError(13, "synthetic removal refusal", str(path))

    class FailingStore:
        def close(self):
            raise sqlite3.ProgrammingError("synthetic close failure")

    monkeypatch.setattr(sqlite_migrate.shutil, "rmtree", refused)
    error = KeyError("original")
    sqlite_migrate._discard_stage(error, stage("c"), tmp_path / "target", FailingStore())
    assert error.args == ("original",) and len(error.__notes__) == 2
    assert "closing the stage store failed" in error.__notes__[0] and "partly removed" in error.__notes__[1]
    assert not any(p.name == ".target.migrating-c" for p in tmp_path.iterdir())


def test_decision_readonly_open_is_qualified_off_windows_only(monkeypatch):
    """D10: ``_readonly_qualified`` is false on Windows until P6-W (the bail stays), true elsewhere."""
    monkeypatch.setattr(sqlite_store, "_windows", lambda: True)
    assert sqlite_store._readonly_qualified() is False
    monkeypatch.setattr(sqlite_store, "_windows", lambda: False)
    assert sqlite_store._readonly_qualified() is True


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
