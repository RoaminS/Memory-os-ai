"""4.3.0, W2: the store on Windows (contract 4.3.0 §3 W2; D8/E3, D9, D10; open question Q2).

Four groups, as in ``test_winfs_430.py``:

- ``test_windows_*``: measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml``: the writer lease is ONE
  ``LockFileEx`` byte (D9), the lease belongs to the open file (its duplicates included), the read-only open is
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
    except Exception as exc:                  # measured, never hidden
        reply = "ok " + type(exc).__name__ + ": " + str(exc)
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
        assert reply.startswith("ok"), reply
        return seconds

    def stop(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            self.process.wait(timeout=60)


def _stopped_store(data):
    """A real store written by the engine, then closed: store.sqlite3 and writer.lock remain."""
    from memory_os_v4 import Config, MemoryV4

    with MemoryV4(config=Config(data_dir=str(data), store_backend="sqlite_s1", embed_model="hash",
                                hash_dim=16)) as engine:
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
    """D9: the engine's lease is ``LockFileEx`` (exclusive, byte 0, never blocking) through ``_winfs.lock``. While it
    is held, a second lease of this process is refused (registry), another process can neither start a writer nor
    take a reader's shared lock; nothing is written into writer.lock; once released, both succeed."""
    lease = WriterLock(tmp_path)
    try:
        assert (tmp_path / "writer.lock").stat().st_size == 0                 # the msvcrt branch wrote a byte
        with pytest.raises(WriterConflictError):
            WriterLock(tmp_path)
        locks, read = _probe(tmp_path)
        measure("writer_lease_held", other_process=locks, read_of_the_locked_writer_lock=read)
        assert locks == "conflict busy"
    finally:
        lease.close()
    locks, read = _probe(tmp_path)
    measure("writer_lease_released", other_process=locks, read=read)
    assert locks == "acquired shared" and read == "read 0 bytes"
    assert (tmp_path / "writer.lock").stat().st_size == 0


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
    with MemoryV4(config=Config(data_dir=str(data), store_backend="sqlite_s1", embed_model="hash", hash_dim=16)):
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
    """``offline_lease`` is ``LockFileEx`` (exclusive, byte 0): refused while another process runs a writer; under
    it the snapshot reads writer.lock through the lease's own handle (a mandatory lock); the published store is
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


HOLDER = """
import sys, time
with open(sys.argv[1], "rb"):
    print("held", flush=True)
    time.sleep(float(sys.argv[2]))
"""


def test_windows_publication_is_no_replace_and_waits_for_a_file_held_elsewhere(tmp_path):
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
    for name, hold in (("brief", 0.2), ("long", 2.0)):
        directory = stage("stage-" + name)
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(directory / "store.sqlite3"), str(hold)],
                                  stdout=subprocess.PIPE, text=True, env=_env())
        assert holder.stdout.readline().strip() == "held"
        start = time.monotonic()
        try:
            _publish(directory, tmp_path / ("published-" + name))
            outcomes[name] = "published"
        except _winfs.FileBusyError as exc:
            outcomes[name] = exc.code
        outcomes[name + "_seconds"] = round(time.monotonic() - start, 3)
        holder.wait(timeout=60)
    measure("publication_with_a_held_file", **outcomes)
    assert outcomes["brief"] == "published" and (tmp_path / "published-brief" / "store.sqlite3").is_file()
    assert outcomes["long"] == "file_busy" and (tmp_path / "stage-long" / "store.sqlite3").read_bytes() == b"synthetic"
    assert not (tmp_path / "published-long").exists()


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


def test_posix_migration_snapshot_ignores_the_lease_descriptor(tmp_path):
    """POSIX keeps reading writer.lock by its path (``flock`` is advisory): the lease argument is not used there."""
    from memory_os_v4.sqlite_migrate import _files

    source = _migration_fixture()(tmp_path / "source")
    assert _files(source, lease=-1) == _files(source)


# --------------------------------------------------------------------------------------------- pure decisions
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
