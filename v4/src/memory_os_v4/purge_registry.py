"""4.5.0 (Lot 5): the purge registry, kept OUTSIDE the store, the startup gate that reads it, the purge epoch.

``memory-os-admin purge`` (``ops/purge.py``) erases rows physically. An older copy of the store still holds them: the
registry says what must never come back. Private JSON files, ``<ops_dir>/purge-registry/<store>-<id>.json``, always
replaced atomically. An entry NAMES rows one by one, by HMAC-SHA256 digests keyed by a random salt of that entry: every
version of an item, a task or a block (identifier, revision, time of writing), change events, receipts; project labels
and receipt scopes too. It holds no text. The salt is in the file: it prevents precomputation, not guessing by somebody
who holds the registry; an identifier that was itself computed from a text (``v3ep-``/``v3sum-``, the v3 migration) can
be guessed that way.

**One writer at a time.** Stores that share a file have their own writer leases: every write goes through ``update``,
under one kernel lock, on the file read again.

**Identity and place.** A copy of a store has the identity of its original: a purge of a trial copy must not condemn the
original, and an older copy put back at the same place must be refused. A registry therefore also lists the LOCATIONS
(real directories) where a store that contains its purges was purged or opened. The gate only requires the purges of the
registries that list its own location. A registry only grows while it lists a single location; a purge anywhere else
starts another file, with the same past.

The entries form a SHA-256 chain, written BEFORE the purged database is published and never dropped afterwards. The store
records the registry, how many entries it contains and the digest of the last one (``store_metadata`` key
``purge_registry``, which every later archive carries). A registry that is missing, damaged or shorter than what the store
records is refused, never guessed. The chain is not a signature: a registry AND a store put back together to an earlier
state are not detected, nor is a forgery of both.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from contextlib import contextmanager
import datetime as dt
import errno
import hashlib
import hmac
import json
import logging
from operator import itemgetter
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time
import uuid

from . import _winfs
from .engine_errors import StoreRefused
from .opening import checkpoint, each

logger = logging.getLogger("memory_os_v4")

FORMAT = "memory-os-purge-registry/1"
DIRECTORY = "purge-registry"
METADATA_KEY = "purge_registry"
MODES = ("item", "project")
MAX_BYTES = 256 * 1024 ** 2
_ID = re.compile(r"[0-9a-f]{32}")
_REGISTRY_ID = re.compile(r"[0-9a-f]{32}-[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
# What an entry names, and the kind each digest is bound to.
NAMED = {"items": "item version", "tasks": "task version", "blocks": "block version", "events": "event", "events_redacted": "event_redacted",
         "receipts": "receipt", "pending": "pending", "projects": "project", "scopes": "scope"}
_TEMPORARY = re.compile(r"\.[0-9a-f]{32}\.tmp")
LOCK = "registry.lock"
LOCK_WAIT_S = 10.0


class PurgeRegistryError(StoreRefused):
    """The registry cannot be trusted, or the store is older than it. ``code`` is stable."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(value) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def key_digest(salt: str, kind: str, identifier) -> str:
    """The only fingerprint the registry holds: a salted HMAC of what identifies a row (a string or a list)."""
    return hmac.new(bytes.fromhex(salt), f"{kind}\0{_json(identifier)}".encode("utf-8", "surrogatepass"),
                    hashlib.sha256).hexdigest()


def new_entry(*, purge_id: str, mode: str, store_instance_id: str, named: dict, legacy_removed: bool, counts: dict,
              confirm: str, request, state: str, backup_sha256: str = "0" * 64) -> dict:
    """An entry without its place in the chain (``Registry.with_entry`` adds it). ``named``: the rows of each list of
    ``NAMED``. ``confirm``: the digest of the preview the operator confirmed (a digest of store digests); ``request``:
    the operator's exact request. Both let the same command, run twice, be recognized, and no other one. ``state``: the
    digest of the store's digests when the purge was decided, and ``backup_sha256`` the archive made just then: a purge
    that was cut is finished without a second backup only if both still hold."""
    salt = secrets.token_hex(32)
    return {"purge_id": purge_id, "at": dt.datetime.now(dt.timezone.utc).isoformat(), "mode": mode,
            "store_instance_id": store_instance_id, "salt": salt,
            **{name: sorted(key_digest(salt, kind, value) for value in named.get(name, ()))
               for name, kind in NAMED.items()},
            "legacy_removed": bool(legacy_removed), "counts": dict(counts), "confirm": confirm,
            "request": key_digest(salt, "request", request), "state": state, "backup_sha256": backup_sha256}


def same_request(entry: dict, confirm: str, request) -> bool:
    return entry["confirm"] == confirm and entry["request"] == key_digest(entry["salt"], "request", request)


@dataclass(frozen=True)
class Registry:
    registry_id: str
    lineage: tuple = ()
    locations: tuple = ()
    entries: tuple = ()

    def position(self, count: int) -> dict:
        """What a store that contains the first ``count`` entries records (``record`` adds its epoch)."""
        return {"registry_id": self.registry_id, "entries": count, "head": self.entries[count - 1]["sha256"]}

    def with_entries(self, entries, lineage=()) -> "Registry":
        """The same registry, longer. An entry taken from another registry is chained again, its content unchanged."""
        kept = list(self.entries)
        for entry in each(entries):
            body = {**{k: v for k, v in entry.items() if k != "sha256"}, "sequence": len(kept) + 1,
                    "previous_sha256": kept[-1]["sha256"] if kept else None}
            kept.append({**body, "sha256": _sha(body)})
        return replace(self, lineage=tuple(dict.fromkeys([*self.lineage, *lineage])), entries=tuple(kept))


def purge_ids(entries) -> set:
    return {e["purge_id"] for e in each(entries)}


def record(position: dict) -> dict:
    """The store's own record. ``epoch`` is drawn at each publication: it enters the ETags and the task cursors issued
    from then on (``epoch``), so that none issued before, or by another copy of the store, is ever accepted."""
    return {**position, "epoch": uuid.uuid4().hex}


def at_position(commitment: dict | None, position: dict) -> bool:
    return commitment is not None and {k: commitment[k] for k in position} == position


def new(store_instance_id: str, location: str) -> Registry:
    """The file is named after the store when its identity allows it: a damaged file still says whose it is."""
    owner = store_instance_id if _ID.fullmatch(store_instance_id) else "0" * 32
    return Registry(f"{owner}-{uuid.uuid4().hex}", locations=(location,))


def location_of(directory) -> str:
    """The real directory, however it is spelled: links resolved, and the case of the volume (macOS, Windows)."""
    path = os.path.realpath(directory)
    if _winfs.WINDOWS:
        return _winfs.directory_final_path(path)
    if sys.platform == "darwin":
        import fcntl
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW)       # already resolved: a link now is a refusal
        try:
            return os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).rstrip(b"\0"))
        finally:
            os.close(fd)
    return path


def directory(ops_dir) -> Path:
    return Path(ops_dir) / DIRECTORY


def lineage_of(meta: dict) -> tuple:
    """The store's identity and every identity it was restored from (``sqlite_recovery``)."""
    history = [e.get("restored_from_instance_id") for e in meta.get("recovery_history") or [] if isinstance(e, dict)]
    values = [meta.get("store_instance_id"), meta.get("restored_from_instance_id"), *history]
    return tuple(dict.fromkeys(v for v in values if isinstance(v, str) and v))


def commitment_of(connection) -> dict | None:
    """What the store (or an archive) says of its registry; None: it was never purged. Malformed: refused."""
    row = connection.execute("SELECT value_json FROM store_metadata WHERE key=?", (METADATA_KEY,)).fetchone()
    if row is None:
        return None
    try:
        value = json.loads(row[0])
        if (set(value) == {"registry_id", "entries", "head", "epoch"} and _REGISTRY_ID.fullmatch(value["registry_id"])
                and _ID.fullmatch(value["epoch"])
                and type(value["entries"]) is int and value["entries"] > 0 and _DIGEST.fullmatch(value["head"])):
            return value
    except (ValueError, TypeError):
        pass
    raise PurgeRegistryError("purge_registry_altered", "the store's own record of its purge registry is malformed")


def epoch(store) -> str | None:
    """None for a store that was never purged: its ETags and cursors are, byte for byte, those of schema 8 before."""
    commitment = commitment_of(store._connection)
    return commitment["epoch"] if commitment else None


def _altered(path, why) -> PurgeRegistryError:
    return PurgeRegistryError("purge_registry_altered", f"{path.name}: {why}; nothing is reopened from it")


def _valid_entry(entry, position: int, previous) -> bool:
    if not isinstance(entry, dict):
        return False
    body = {k: v for k, v in entry.items() if k != "sha256"}
    return (entry.get("sha256") == _sha(body) and entry.get("sequence") == position
            and entry.get("previous_sha256") == previous and entry.get("mode") in MODES
            and isinstance(entry.get("purge_id"), str) and _ID.fullmatch(entry["purge_id"]) is not None
            and isinstance(entry.get("salt"), str) and _DIGEST.fullmatch(entry["salt"]) is not None
            and all(isinstance(entry.get(k), str) and _DIGEST.fullmatch(entry[k]) for k in ("confirm", "request", "state", "backup_sha256"))
            and type(entry.get("legacy_removed")) is bool
            and all(isinstance(entry.get(name), list)
                    and all(isinstance(d, str) and _DIGEST.fullmatch(d) for d in each(entry[name]))
                    for name in NAMED))


def load(path: Path) -> Registry:
    """One registry file, fully checked: private regular file, strict JSON, own digest, chain of every entry."""
    from .ops.storecheck import loads_strict

    path = Path(path)
    if _winfs.is_link(path):
        raise _altered(path, "a link, not a regular file")
    try:
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW)
    except FileNotFoundError:
        raise PurgeRegistryError("purge_registry_missing", f"{path.name} is not in {path.parent.name}/; put back the "
                                 "registry of this store, nothing is reopened without it") from None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        # No link left: another process has just replaced the file. What was opened is its previous state, whole; a writer
        # reads it again under the lock anyway.
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 or _winfs.writable_by_others(info, fd=stream.fileno()):
            raise _altered(path, "not a private regular file")
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise _altered(path, "too large")
    try:
        value = loads_strict(raw)
        own = value.pop("sha256")
        entries = value["entries"]
        if (own != _sha(value) or set(value) != {"format", "registry_id", "lineage", "locations", "entries"}
                or value["format"] != FORMAT or path.name != value["registry_id"] + ".json"
                or not _REGISTRY_ID.fullmatch(value["registry_id"]) or not entries or not value["locations"]
                or not all(isinstance(i, str) and i for i in (*value["lineage"], *value["locations"]))):
            raise ValueError("fields")
        previous = None
        for position, entry in enumerate(each(entries), 1):
            if not _valid_entry(entry, position, previous):
                raise ValueError("chain")
            previous = entry["sha256"]
    except (ValueError, TypeError, KeyError, AttributeError):
        raise _altered(path, "damaged or modified") from None
    return Registry(value["registry_id"], tuple(value["lineage"]), tuple(value["locations"]), tuple(entries))


def encode(registry: Registry) -> bytes:
    """The file. Refused when ``load`` would refuse it: a registry that cannot be read again would lock its store."""
    value = {"format": FORMAT, "registry_id": registry.registry_id, "lineage": list(registry.lineage),
             "locations": list(registry.locations), "entries": list(registry.entries)}
    # The lineage comes first on disk: a truncated file still says whose it is (``_concerns``).
    data = json.dumps({**value, "sha256": _sha(value)}, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > MAX_BYTES:
        raise PurgeRegistryError("purge_registry_full", f"the registry would take {len(data)} bytes, more than the "
                                 f"{MAX_BYTES} it may hold; nothing was changed")
    return data


def check_room(view, rows: int) -> None:
    """A preview's estimate of ``encode``'s limit: one digest per row, and the past of this place."""
    size = sum(len(_json(entry)) for entry in view.contained) + 68 * rows + 4096
    if size > MAX_BYTES:
        raise PurgeRegistryError("purge_registry_full", f"the registry would take about {size} bytes, more than the "
                                 f"{MAX_BYTES} it may hold; nothing was changed")


@contextmanager
def _locked(root: Path):
    """Exclusive between processes: the kernel lock of the project (``_winfs.lock``, as ``writer.lock``), on a file that
    stays in place. It ends with its holder, killed or not. Held for one write only: the wait is bounded."""
    _winfs.makedirs_private(root)
    fd = _winfs.open(root / LOCK, os.O_RDWR | os.O_CREAT | _winfs.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise _altered(root / LOCK, "not a regular file")
        wait = LOCK_WAIT_S
        deadline = time.monotonic() + wait
        while True:
            checkpoint()                # 4.5.0 (Lot 2): an opening that waits for another process gives up at a stop
            try:
                _winfs.lock(fd)
                break
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN}:
                    raise
                if time.monotonic() >= deadline:
                    raise PurgeRegistryError("purge_registry_busy", "another process has been writing the purge registry "
                                             f"for more than {wait:g} s; nothing was changed, run this again") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            _winfs.unlock(fd)
    finally:
        os.close(fd)


def _sweep(root: Path) -> None:
    """Under the lock: a temporary file is the rest of a write that was cut (no content in it). Our exact names only."""
    for path in root.iterdir():
        if _TEMPORARY.fullmatch(path.name) and not _winfs.is_link(path) and path.is_file():
            path.unlink()


def clean(root: Path) -> None:
    root = Path(root)
    if root.is_dir() and any(_TEMPORARY.fullmatch(p.name) for p in root.iterdir()):
        with _locked(root):
            _sweep(root)


def update(root: Path, registry_id: str, change, fault=lambda point: None) -> tuple:
    """THE write of a registry: every writer (the server at startup, a purge, a withdrawal) comes here.

    Under the lock, the file is read again and ``change(current or None)`` returns what it must become (None: no file);
    it raises to refuse. What another process wrote meanwhile is thus merged or refused, never overwritten. The
    replacement is atomic (0600); the file, its directory and the operations directory are synced, so that a power cut
    cannot keep the purged store and lose the registry it requires. Returns (before, after)."""
    root = Path(root)
    with _locked(root):
        _sweep(root)
        path = root / f"{registry_id}.json"
        before = load(path) if os.path.lexists(path) else None
        after = change(before)
        if after == before:
            return before, after
        if after is None:
            path.unlink()
        else:
            data = encode(after)
            temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
            fd = _winfs.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                fault("before_registry_replace")
                _winfs.replace(temporary, path)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            for directory_ in (root, root.parent):
                _winfs.sync_dir(directory_)
        except OSError as exc:
            raise PurgeRegistryError("purge_registry_unsynced", "the purge registry was written, but its directory could not "
                                     f"be synced ({exc.strerror or type(exc).__name__})") from exc
        return before, after


def decide(root: Path, wanted: Registry, location: str, fault=lambda point: None) -> Registry | None:
    """Record the purge(s) of ``wanted``, just before the publication; returns the file as it was. Nothing recorded by
    another process is lost: entries only follow those of the file, and a file that another place has joined meanwhile
    does not grow (``purge_registry_shared``: the caller starts another one)."""
    def change(current):
        if current is None:
            return wanted
        if current.locations != (location,):
            raise PurgeRegistryError("purge_registry_shared", "another place has joined this registry; nothing was changed")
        if wanted.entries[:len(current.entries)] != current.entries:
            raise PurgeRegistryError("purge_registry_conflict", "another purge was recorded while this one was prepared; "
                                     "nothing was changed, preview again")
        return replace(wanted, lineage=tuple(dict.fromkeys([*current.lineage, *wanted.lineage])))
    return update(root, wanted.registry_id, change, fault)[0]


def withdraw(root: Path, written: Registry, before: Registry | None) -> None:
    """Take back the entries of a purge that failed before its publication: those alone, and only while they are last."""
    def change(current):
        if current is None or current.entries != written.entries:
            return current                      # never written, or no longer ours alone: nothing is removed
        return replace(current, entries=before.entries) if before else None
    update(root, written.registry_id, change)


def _concerns(path: Path, lineage) -> bool:
    """Is a file that cannot be read in full this store's own? Its name or its first bytes say so; an unreadable one
    may be."""
    if path.stem.split("-")[0] in lineage:
        return True
    try:
        raw = path.read_bytes()
    except OSError:
        return True
    return any(identity.encode() in raw for identity in lineage)


@dataclass(frozen=True)
class View:
    """What the registries of one directory say of one store: its identity, its place and its content."""
    commitment: dict | None
    committed: Registry | None       # the registry the store records
    contained: tuple                 # the entries the store contains
    here: tuple                      # registries that list this place
    waiting: tuple                   # entries decided at this place that the store does not contain: it is refused
    elsewhere: tuple                 # (location, entry) decided on other copies of this store only: they bind nobody here

    def with_waiting(self, location: str, store_instance_id: str, lineage, waiting) -> Registry:
        """The registry this store will record once it contains ``waiting``: the same file when only this place uses it and
        it holds exactly that past, otherwise a new file with it."""
        wanted = [e["purge_id"] for e in (*self.contained, *waiting)]
        for registry in (*self.here, *((self.committed,) if self.committed else ())):
            if registry.locations != (location,):
                continue
            count = len(registry.entries)
            if [e["purge_id"] for e in registry.entries] == wanted[:count] and count >= len(self.contained):
                return registry.with_entries(waiting[count - len(self.contained):], lineage)
        return new(store_instance_id, location).with_entries((*self.contained, *waiting), lineage)


def look(root: Path, commitment: dict | None, lineage, location: str) -> View:
    """Every registry of this lineage, checked. Raises when the one the store records is missing or does not contain what
    the store records, and when a damaged one concerns this store."""
    root, committed, contained, found = Path(root), None, (), []
    if commitment is not None:
        committed = load(root / f"{commitment['registry_id']}.json")
        count = commitment["entries"]
        if count > len(committed.entries) or committed.entries[count - 1]["sha256"] != commitment["head"]:
            raise _altered(root / f"{committed.registry_id}.json", "it does not contain what the store records")
        contained = committed.entries[:count]
    for path in each(sorted(root.glob("*.json")) if root.is_dir() else ()):
        try:
            registry = load(path)
        except PurgeRegistryError:
            if _concerns(path, lineage):
                raise
            continue                            # damaged, and of another store
        if set(registry.lineage) & set(lineage):
            found.append(registry)
    known = purge_ids(contained)
    here = tuple(r for r in found if location in r.locations)
    waiting, elsewhere = {}, {}
    for registry in here:
        for entry in each(registry.entries):
            if entry["purge_id"] not in known:
                waiting.setdefault(entry["purge_id"], entry)
    for registry in found:
        for entry in each(registry.entries):
            if registry not in here and entry["purge_id"] not in known and entry["purge_id"] not in waiting:
                elsewhere.setdefault(entry["purge_id"], (registry.locations[0], entry))
    return View(commitment, committed, contained, here, tuple(sorted(waiting.values(), key=itemgetter("at"))),
                tuple(pair for _, pair in each(sorted([(pair[1]["at"], pair) for pair in each(elsewhere.values())],
                                                      key=itemgetter(0)))))


NOT_APPLIED = (
    "a purge was decided for the store of this directory and this store does not contain it: an older copy was put back, "
    "or the purge was cut just before its end. The store is intact and was not opened, so that nothing purged is served. "
    "'memory-os-admin purge --resume' is a preview: it lists the rows that purge would ERASE here, and those written or "
    "changed since, which it keeps; it erases only with --apply --confirm. To keep this copy as it is, put it in another "
    "directory")


def refuse_waiting(view: View) -> None:
    if view.waiting:
        raise PurgeRegistryError("purge_registry_not_applied", NOT_APPLIED)


def _gate_directory() -> Path | None:
    ops_dir = os.environ.get("MEMORY_V4_OPS_DIR")
    root = directory(Path(ops_dir).expanduser()) if ops_dir else None
    return root if root is not None and root.is_dir() else None


def _check(root, connection, store_directory) -> View | None:
    row = connection.execute("SELECT value_json FROM store_metadata WHERE key='metadata'").fetchone()
    try:
        view = look(root, commitment_of(connection), lineage_of(json.loads(row[0]) if row else {}),
                    location_of(store_directory))
    except PurgeRegistryError as exc:
        if exc.code == "purge_registry_missing":
            return None
        raise
    refuse_waiting(view)
    return view


def refuse_backup(ops_dir, store_directory) -> None:
    """The rule of ``gate``, for a backup: a store that would not be opened is not archived either, or a new archive would
    hold what was purged, for weeks. Read-only, server running or not; ``PurgeRegistryError`` to refuse. What cannot be
    read here is left to the backup's own checks."""
    root = directory(ops_dir)
    if root.is_dir():
        with _reading(Path(store_directory)) as connection:
            if connection is not None:
                _check(root, connection, store_directory)


@contextmanager
def _reading(store_directory: Path, *, live: bool = True):
    """The database read-only, creating no file: immutable without side files; through the -wal/-shm pair if ``live``;
    None when it cannot be opened so."""
    import sqlite3
    from urllib.parse import quote

    database = store_directory.expanduser() / "store.sqlite3"
    sides = [os.path.lexists(str(database) + suffix) for suffix in ("-wal", "-shm")]
    if not database.is_file() or sides[0] != sides[1] or (sides[0] and not live):
        yield None
        return
    uri = "file:" + quote(str(database.resolve())) + ("?mode=ro" if sides[0] else "?mode=ro&immutable=1")
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        connection.execute("PRAGMA query_only=ON")
        yield connection
    finally:
        connection.close()


ELSEWHERE = "purge_decided_on_another_copy"
_noticed: set = set()


def notice(view: View | None, connection) -> str | None:
    """A purge decided for another copy of this store names something this one still holds: nothing says whether this is
    the original of a purged trial copy (nothing to do) or an older copy opened elsewhere (the purged content is served).
    Said, in the log once per process and in ``/ready``; never a refusal. Nothing left of it here: nothing to say."""
    from .purge_rows import still_holds

    purges = frozenset(entry["purge_id"] for _, entry in each(view.elsewhere) if still_holds(connection, entry)) if view else None
    if not purges:
        return None
    if purges not in _noticed:
        _noticed.add(purges)
        logger.warning("%s: another copy of this store was purged of something this store still holds. If this store is the "
                       "ORIGINAL of a trial copy: nothing to do. If it is an OLDER copy of the purged store: what was purged "
                       "is served again; 'memory-os-admin purge --resume' is a preview that lists it, and erases only with "
                       "--apply --confirm", ELSEWHERE)
    return ELSEWHERE


def gate(store) -> None:
    """Startup of the engine: a store that does not contain every purge decided AT ITS PLACE is refused, whether it is an
    older copy put back or the store of a purge that was cut just before its publication: the two cannot be told apart.

    Active when ``MEMORY_V4_OPS_DIR`` names the operations directory (every installed service sets it; no path is
    guessed under HOME). A registry that this directory does not hold is not an error here (a private verification
    server has its own directory): the purge and the recovery are the ones that refuse. A purged store opened at a new
    place (moved, or a trial copy that was promoted) makes that place known to its registry, so that an older copy put
    there later is refused too."""
    root = _gate_directory()
    if root is None:
        return
    view = _check(root, store._connection, store.db_path.parent)
    store.purge_notice = notice(view, store._connection)
    if view is None or view.committed is None:
        return
    location, contained = location_of(store.db_path.parent), purge_ids(view.contained)
    if not any(contained <= purge_ids(registry.entries) for registry in view.here):
        def join(current):
            if current is None or current.entries[:len(view.contained)] != view.contained:
                raise _altered(root / f"{view.committed.registry_id}.json", "it changed while the store was opening")
            # One that holds a purge this store does not contain would refuse it at its next start: not that one.
            return current if len(current.entries) > len(view.contained) or location in current.locations else replace(
                current, locations=(*current.locations, location))
        try:
            if location not in update(root, view.committed.registry_id, join)[1].locations:
                own = new(str(store.meta.get("store_instance_id")), location).with_entries(
                    view.contained, lineage_of(store.meta))
                update(root, own.registry_id, lambda current: own)
        except (OSError, PurgeRegistryError) as exc:
            if getattr(exc, "code", "purge_registry_busy") not in {"purge_registry_busy", "purge_registry_full",
                                                                      "purge_registry_unsynced"}:
                raise
            logger.warning("the place of this purged store could not be recorded (%s): until it is, at a next start, an older "
                           "copy put here would not be refused", getattr(exc, "code", type(exc).__name__))


def preflight(store_directory) -> tuple[PurgeRegistryError | None, str | None]:
    """(refusal, notice) that ``gate`` would give, read without opening an engine or creating a file; None when there is
    none, or when that cannot be told without the writer lease (a -wal/-shm pair is present). The refusal is the very
    exception that ``gate`` would raise: the server answers with it, without opening the store."""
    import sqlite3

    root, place = _gate_directory(), Path(store_directory).expanduser()
    if root is None:
        return None, None
    try:
        with _reading(place, live=False) as con:
            return (None, None) if con is None else (None, notice(_check(root, con, place), con))
    except PurgeRegistryError as exc:
        return exc, None
    except (OSError, ValueError, sqlite3.Error):
        return None, None                       # the opening itself will say why
