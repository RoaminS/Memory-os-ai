"""Lifetime writer lease for the local JSONL store.

The lock file stays in place: unlinking it would allow a new inode to be locked
while an older process still owns the original. Kernel locks release on exit.

4.3.0 (W2, contract D9): ONE mechanism, ``_winfs.lock``/``_winfs.unlock``, for the
writer and for the readers. POSIX: ``flock(LOCK_EX | LOCK_NB)`` and ``flock(LOCK_UN)``,
the very calls made before 4.3.0. Windows: ``LockFileEx`` on the reserved byte
``_winfs.WINDOWS_LOCK_OFFSET`` (D9-B: outside the content, so writer.lock stays readable
by any other process while the lease is held), never blocking, and ``UnlockFileEx`` on the
same byte (the ``msvcrt.locking`` branch, never tested, is gone; nothing is written into
writer.lock). As with ``flock``, a Windows lock belongs to the open file
(the handle and its duplicates, ``os.dup``), not to a descriptor number: the reserved
duplicate keeps the lease when the original is closed, and the lock ends with
``UnlockFileEx``, with the last handle, or with the process.
"""
from __future__ import annotations

import errno
import os
from pathlib import Path
from threading import RLock

from . import _winfs

# Reentrant (4.5.0): the garbage collector may run ANYWHERE in a thread, so also between the lines below. An engine that nobody
# closed is then released by its finalizer (``memory._EngineRelease``), which closes its own lease here, in the same thread: with a
# plain lock it waited for ever for the frame it had interrupted. That release only takes out what its own engine put in.
_registry_lock = RLock()
_owned: set[Path] = set()
# 4.1.3: writer.lock paths of the stores a diagnostic reader of THIS process has open (sqlite_store.open_readonly),
# with their count. An engine never starts under such a reader: the reader's held side-file descriptors would
# otherwise be closed under the engine's SQLite connection, dropping its fcntl locks.
# Keys are PHYSICAL identities (st_dev, st_ino) of writer.lock, never path spellings: on a case-insensitive
# volume ``store`` and ``STORE`` are one file. ``_owned_ids`` holds the identities of the leases of this process.
_active_readers: dict[tuple[int, int], int] = {}
_owned_ids: set[tuple[int, int]] = set()


def file_identity(fd: int) -> tuple[int, int]:
    st = os.fstat(fd)
    return (st.st_dev, st.st_ino)
# Raw duplicates of the lease descriptors reserved right after acquisition (``WriterLock.reserve``).
# Plain integers: no Python object owns them, so neither garbage collection nor interpreter
# shutdown can close them; only ``WriterLock.close`` does. (Inventory only: the kernel keeps a
# descriptor open whether or not this set still exists.)
_reserved_fds: set[int] = set()


class WriterConflictError(RuntimeError):
    pass


class WriterLock:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir.resolve() / "writer.lock"
        self._file = None
        self._reserved_fd = None
        self._pinned = False
        self._pid = os.getpid()
        with _registry_lock:
            if self.path in _owned:
                raise self._conflict()
            fh = self.path.open("a+b")
            identity = file_identity(fh.fileno())
            if _active_readers.get(identity):
                fh.close()
                raise WriterConflictError(
                    f"A read-only diagnostic of {self.path.parent} is open in this process; "
                    "close it before starting the engine. Do not delete writer.lock."
                )
            try:
                _winfs.lock(fh.fileno())  # POSIX flock(LOCK_EX | LOCK_NB); Windows LockFileEx, reserved byte (D9-B)
            except OSError as exc:
                fh.close()
                if exc.errno in {errno.EACCES, errno.EAGAIN}:
                    raise self._conflict() from exc
                raise RuntimeError(f"Cannot acquire writer lease for {self.path.parent}: {exc}") from exc
            self._file = fh
            self._identity = identity
            _owned.add(self.path)
            _owned_ids.add(identity)

    def _conflict(self) -> WriterConflictError:
        return WriterConflictError(
            f"Memory store {self.path.parent} already has an active writer. "
            "Use one shared HTTP server (memory-os-v4 --transport http) for multiple clients, "
            "or close the existing engine before opening another. Do not delete writer.lock."
        )

    def assert_owner(self) -> None:
        if os.getpid() != self._pid:
            raise RuntimeError("An inherited memory engine cannot be used after fork; connect to the shared HTTP server")

    def reserve(self) -> None:
        """Duplicate the lock descriptor into a raw integer, NOW: the memory engine calls this
        right after taking the lease and before it opens anything under it.

        The kernel lock belongs to the open file description, not to a descriptor: it lasts until
        an explicit unlock or until EVERY descriptor on it is closed. With the raw duplicate, the
        destruction of this object or of its file object (garbage collection, interpreter
        shutdown, in any order) only closes the original descriptor: the lease then ends only
        with ``close()`` or with the process itself. Reserving up front means that keeping the
        lease after a failed release needs no late allocation that could itself fail
        (descriptor exhaustion). If the reservation fails, the lease is released and the error
        raised: the caller has opened nothing yet and must not. A reserved lock MUST be closed
        explicitly to release the lease (the engine's release state does). Idempotent.
        """
        with _registry_lock:
            if self._file is None or self._reserved_fd is not None or os.getpid() != self._pid:
                return
            try:
                self._reserved_fd = os.dup(self._file.fileno())
                _reserved_fds.add(self._reserved_fd)
                return
            except BaseException as exc:
                failure = exc
        self.close()  # no guarantee: give the lease back (and any duplicate) and refuse
        if isinstance(failure, OSError):
            raise RuntimeError(f"Cannot reserve the writer lease descriptor for {self.path.parent}: "
                               f"{failure}; the store was not opened") from failure
        raise failure

    def pin(self) -> None:
        """Record that a failed release keeps this lease. Allocates nothing, calls nothing, cannot
        fail: the raw descriptor that makes the lease outlive this object was reserved at
        acquisition (``reserve()``); without a reservation this is only a mark."""
        self._pinned = True

    def close(self) -> None:
        with _registry_lock:
            if self._file is None:
                return
            fh, self._file = self._file, None
            reserved, self._reserved_fd = self._reserved_fd, None
            try:
                if os.getpid() != self._pid:
                    # A fork inherits the open file description. Explicitly
                    # unlocking it would also release the parent's lease.
                    return
                _winfs.unlock(fh.fileno())  # POSIX flock(LOCK_UN); Windows UnlockFileEx, reserved byte (D9-B)
            finally:
                try:
                    fh.close()
                finally:
                    _owned.discard(self.path)
                    _owned_ids.discard(self._identity)
                    self._pinned = False
                    if reserved is not None:  # after the explicit unlock above: the lease is released
                        _reserved_fds.discard(reserved)
                        os.close(reserved)
