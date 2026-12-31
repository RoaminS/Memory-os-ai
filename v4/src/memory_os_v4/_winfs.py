"""One portable file layer for the product (4.3.0, W1; contract 4.3.0 §3, E2/E3, D7, D8, D23).

Standard library and ``ctypes`` only (no new dependency, no ``icacls``), and nothing from ``memory_os_v4`` is
imported: ``memory_os_constraints`` loads this file by path before any dependency exists.

POSIX (macOS, Linux): every function is the exact call the product made before 4.3.0 (``os.open``, ``fcntl.flock``,
``os.fsync`` of a directory, mode bits and ``st_uid``), looked up at call time so that a test that patches ``os``
still sees its patch. Windows (the branch below ``if WINDOWS``):

- ``open``: ``CreateFileW``, then ``msvcrt.open_osfhandle`` with ``O_BINARY | O_NOINHERIT`` always (E2: without
  ``O_BINARY`` a 32-byte key is 40 bytes on disk and reads back as 1). ``O_NOFOLLOW`` is
  ``FILE_FLAG_OPEN_REPARSE_POINT`` plus a refusal of any reparse point (``ELOOP``, as POSIX). Only disk files are
  opened (never a pipe, a console or a device). A file is CREATED with a protected DACL holding one ACE, full access
  for the current user, owned by that user (``O:<SID>D:P(A;;FA;;;<SID>)``, no ``SYSTEM``), in the very
  ``CreateFileW`` call: no window with an inherited DACL. Creation is refused outside a local NTFS volume (D11 of
  4.2.0: FAT, exFAT, ReFS and network shares are refused for secrets and the store; ``volume_refusal``). The
  disposition never destroys anything before the handle is checked (``CREATE_NEW``, ``OPEN_ALWAYS`` or
  ``OPEN_EXISTING``, never ``CREATE_ALWAYS``/``TRUNCATE_EXISTING``): ``O_TRUNC`` empties the very object opened, by
  its handle (``FileEndOfFileInfo``), only once it is known to be a disk file that is no reparse point (with
  ``O_NOFOLLOW``) and no directory, and (``O_CREAT`` or ``O_TRUNC``) whose own volume, read on the handle, is local
  NTFS. A refusal closes the handle; a file that THIS call created (``CREATE_NEW``, or ``OPEN_ALWAYS`` that did not
  answer ``ERROR_ALREADY_EXISTS``) is then deleted by handle, checked to be that very file (Codex 4.3.0 W1 r5: a file
  refused for its volume is never left behind, since its DACL is not what was checked); a file that existed before the
  call is left as it was, never truncated.
- ``mkdir_private``: ``CreateDirectoryW`` with the private DACL, then the created directory is opened by handle
  without following a reparse point and refused unless it is a directory, on local NTFS, with the private DACL
  owned by this user.
- ``is_private``: the equivalent of ``mode == 0o600/0o700 and st_uid == geteuid()``, read through the descriptor
  (``GetSecurityInfo``): owner = current user, DACL protected, exactly one ACE that allows full access to the current
  user (directories: inherited by files and sub-directories, ``OICI``), on local NTFS.
- ``is_owned``: the equivalent of ``st_uid == geteuid()``: the owner is the current user or the default owner of the
  objects this process creates (``TokenOwner``: ``Administrators`` for an elevated administrator).
- ``writable_by_others``: the equivalent of ``mode & 0o022``: an ACE allows a write to a principal other than the
  current user, ``SYSTEM`` or ``Administrators`` (the Windows ``root``; declared limit: administrators keep the
  ownership take-over). The ACL is parsed here (``parse_acl``): the allow ACEs (plain, object, callback, callback
  object) are read with their SID and mask whatever their object type or condition (a condition may hold: it is
  never assumed false); deny ACEs never reduce what an allow ACE grants; an ACE of any other type cannot be
  interpreted and counts as a write by someone else (``aces_grant``).
- ``directory_guard``: the Windows reading of a directory on the path of the backup key (``backup.py``), with
  ``replaceable``: someone else may replace or modify an entry of this directory (``REPLACE_RIGHTS``).
- ``lock``/``unlock``: ``LockFileEx`` on the reserved byte ``WINDOWS_LOCK_OFFSET``, outside the content of any
  file (D9-B), never blocking (exclusive or shared), ``UnlockFileEx`` on the same byte; the locked file stays
  readable and writable by any other handle while the lock is held.
- ``replace``: ``os.replace``; a target held open by another process (winerror 5 or 32, E3) is retried 10 times at
  50 ms, then ``FileBusyError`` (``file_busy``) naming the path. Never delete-then-rename (D8). ``before`` (the
  caller's last look at the target) runs before EVERY attempt, so a target changed during a wait is never replaced.
- ``tree``: the entries below a directory; a reparse point is listed and never entered (``rglob`` enters a junction
  before Python 3.12).
- ``confined_root``/``read_confined``: a read confined BY CONSTRUCTION to a validated root (Codex 4.3.0 W1 r3): the
  file is opened without following a reparse point, the handle is checked (disk file, no reparse point, final path
  strictly below the root's real path) and read; a substitution after an inventory is refused, whatever the race.
- ``sync_dir``: no effect (a directory cannot be flushed on Windows; declared limit D23).
- ``process_machines`` (4.3.0, W3 r1): ``IsWow64Process2`` of this process (its WOW64 machine and the native machine of
  the system), the architecture fact of ``ops/cell.py`` and ``memory_os_constraints.py`` on Windows.
- ``fsync_file`` (4.3.0, W2): ``FlushFileBuffers`` needs write access (an ``fsync`` of a read-only descriptor is
  ``EBADF`` there), so the existing file is opened for writing (``open``: never created nor truncated, no reparse
  point followed) and flushed through that handle.

Identity: ``os.fstat`` of a descriptor (``st_dev`` = volume serial, ``st_ino`` = file index, ``st_nlink``) on both
systems. The identity dictionaries of the product keep their POSIX keys ``mode``/``uid``; on Windows
``owner_fields`` gives ``acl`` (``"private"`` or ``"other"``) and ``owner`` (the owner's SID) instead.
"""
from __future__ import annotations

import errno
import os
import stat
import struct
import time

WINDOWS = os.name == "nt"

O_BINARY = getattr(os, "O_BINARY", 0)
O_NOINHERIT = getattr(os, "O_NOINHERIT", 0)
if WINDOWS:
    # Private bits, interpreted by ``open`` below (never passed to the C runtime).
    O_NOFOLLOW = 0x1000_0000
    O_NONBLOCK = 0x2000_0000
else:
    O_NOFOLLOW = os.O_NOFOLLOW
    O_NONBLOCK = os.O_NONBLOCK
# A directory opened only to go through it (``open_confined``): no read permission needed on it (``/home`` may be 0711).
# ``O_PATH`` on Linux; ``O_SEARCH`` (``O_EXEC | O_DIRECTORY``) on macOS, which Python does not name.
O_SEARCH = 0 if WINDOWS else getattr(os, "O_PATH", 0x4000_0000 if os.uname().sysname == "Darwin" else os.O_RDONLY)

# Windows principals that play root's part: SYSTEM, Administrators, TrustedInstaller (owner of system directories).
SYSTEM_OWNER_SIDS = frozenset({"S-1-5-18", "S-1-5-32-544",
                               "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"})

# D9-B (contract 4.3.0, D9 amended by Romain, option B): on Windows the ONE lock byte of every acquirer and releaser
# (``lock``/``unlock``, hence the writer lease, the readers' shared lock, the offline migration lease, the backup's
# writer check, the S4 lease and the relay journals). On the model of SQLite's ``PENDING_BYTE`` (a byte that SQLite
# locks but never stores data in), it lies far beyond any size a file of the product can reach (2**62 bytes = 4 EiB;
# an NTFS file is capped near 2**53 bytes, 8 PiB): a ``LockFileEx`` byte-range lock is mandatory on Windows (a read or
# write of a locked range by another handle fails with ERROR_LOCK_VIOLATION), so locking byte 0 made writer.lock
# unreadable while held (W2 measure ``writer_lease_held``); this byte is never read nor written. Locking beyond the
# end of file is allowed and changes no size. POSIX keeps ``flock`` on the whole file, unchanged. Measured on
# windows-2025 by ``test_winfs_430.py`` and ``test_store_windows_430.py``.
WINDOWS_LOCK_OFFSET = 1 << 62
WINDOWS_LOCK_LENGTH = 1


def lock_overlapped_offsets(offset: int = WINDOWS_LOCK_OFFSET) -> tuple[int, int]:
    """``(Offset, OffsetHigh)`` of the ``OVERLAPPED`` structure of ``LockFileEx``/``UnlockFileEx`` for ``offset``."""
    return offset & 0xFFFF_FFFF, offset >> 32


REPLACE_ATTEMPTS = 10                # D8: 10 more attempts, 50 ms apart, then file_busy
REPLACE_DELAY = 0.05
_BUSY_WINERRORS = (5, 32)            # ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION


class FileBusyError(OSError):
    """``file_busy``: the target is held open by another process (E3, D8); nothing was replaced."""

    code = "file_busy"

    def __init__(self, path):
        super().__init__(errno.EBUSY, f"file_busy: {path} is held open by another process; nothing replaced",
                         str(path))


class UnsupportedVolumeError(OSError):
    """``unsupported_volume``: a private file on anything but a local NTFS volume (D11 of 4.2.0)."""

    code = "unsupported_volume"

    def __init__(self, path, found):
        super().__init__(errno.EXDEV, f"unsupported_volume: {path} is on {found}; local NTFS required", str(path))


# ---------------------------------------------------------------------------------------------------- POSIX branch
def open(path, flags, mode=0o777):  # noqa: A001 - the product's single os.open
    """``os.open`` (POSIX). Windows: see the module documentation."""
    if WINDOWS:
        return _open_windows(path, flags, mode)
    return os.open(path, flags, mode)


def sync_dir(path, *, nofollow=False) -> None:
    """``fsync`` of a directory (POSIX, ``O_NOFOLLOW`` when asked). Windows: no effect (D23)."""
    if WINDOWS:
        return
    fd = os.open(path, os.O_RDONLY | (os.O_NOFOLLOW if nofollow else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_file(path) -> None:
    """``fsync`` of an existing file. POSIX: ``Path(path).open("rb")`` then ``os.fsync``, the calls the product made
    before 4.3.0. Windows: through a write handle of that file (``O_WRONLY | O_NOFOLLOW``, no creation, no truncation)."""
    if WINDOWS:
        fd = _open_windows(path, os.O_WRONLY | O_NOFOLLOW, 0)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return
    from pathlib import Path

    with Path(path).open("rb") as fh:
        os.fsync(fh.fileno())


def mkdir_private(path) -> None:
    """``os.mkdir(path, 0o700)`` (POSIX). Windows: ``CreateDirectoryW`` with ``O:<SID>D:P(A;OICI;FA;;;<SID>)``."""
    if WINDOWS:
        _mkdir_windows(path)
        return
    os.mkdir(path, 0o700)


def makedirs_private(path, *, exist_ok=True) -> None:
    """``Path(path).mkdir(parents=True, exist_ok=..., mode=0o700)`` (POSIX, unchanged: intermediate directories get
    the umask's mode there, as before). Windows: every missing directory is created private (``mkdir_private``)."""
    from pathlib import Path

    path = Path(path)
    if not WINDOWS:
        path.mkdir(parents=True, exist_ok=exist_ok, mode=0o700)
        return
    missing = []
    for item in (path, *path.parents):
        if os.path.lexists(item):
            break
        missing.append(item)
    if not missing and not exist_ok:
        raise FileExistsError(errno.EEXIST, "File exists", str(path))
    for item in reversed(missing):
        try:
            _mkdir_windows(item)
        except FileExistsError:
            if item == path and not exist_ok:
                raise
    if not path.is_dir():
        raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(path))


def replace(source, target, *, before=None) -> None:
    """``before()`` (when given: the caller's last look at the target, which raises to stop), then ``os.replace``
    (POSIX). Windows: bounded retries while another process holds a file, then ``file_busy``; ``before`` runs again
    before every attempt (a target changed while the holder had it is never replaced)."""
    if not WINDOWS:
        if before is not None:
            before()
        os.replace(source, target)
        return
    replace_retrying(source, target, before=before, rename=os.replace, sleep=time.sleep)


def replace_retrying(source, target, *, before, rename, sleep) -> None:
    """The Windows loop of ``replace`` (E3, D8), with its rename and its wait as parameters so that the loop itself
    is tested on every system: ``before()``, ``rename``; a sharing refusal (winerror 5 or 32, not a directory) waits
    ``REPLACE_DELAY`` and starts again, at most ``REPLACE_ATTEMPTS`` more times, then ``FileBusyError``."""
    for attempt in range(REPLACE_ATTEMPTS + 1):
        if before is not None:
            before()
        try:
            rename(source, target)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in _BUSY_WINERRORS or os.path.isdir(target):
                raise
            if attempt == REPLACE_ATTEMPTS:
                raise FileBusyError(target) from exc
            sleep(REPLACE_DELAY)


def tree(root):
    """The entries below ``root``. POSIX: ``Path(root).rglob("*")``, the same call (same entries, same order).
    Windows: the same entries, but a reparse point (symbolic link, junction) is listed and never entered (``rglob``
    enters a junction before Python 3.12), and a directory that cannot be listed raises."""
    from pathlib import Path

    root = Path(root)
    if not WINDOWS:
        return root.rglob("*")
    found, pending = [], [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                path = directory / entry.name
                found.append(path)
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode) and not is_reparse(info):
                    pending.append(path)
    return found


def mkstemp(*, dir, prefix):  # noqa: A002 - tempfile's own keyword
    """``tempfile.mkstemp(dir=dir, prefix=prefix)`` (POSIX). Windows: a private file (``open``) under a random name,
    created exclusively without following a reparse point; ``(fd, absolute path)`` as ``mkstemp``."""
    import tempfile

    if not WINDOWS:
        return tempfile.mkstemp(dir=dir, prefix=prefix)
    names = tempfile._get_candidate_names()                 # the generator mkstemp itself uses
    for _ in range(tempfile.TMP_MAX):
        candidate = os.path.join(os.path.abspath(os.fspath(dir)), prefix + next(names))
        try:
            return open(candidate, os.O_RDWR | os.O_CREAT | os.O_EXCL | O_NOFOLLOW, 0o600), candidate
        except FileExistsError:
            continue
    raise FileExistsError(errno.EEXIST, "No usable temporary file name found", os.fspath(dir))


def lock(fd, *, shared=False) -> None:
    """Non-blocking lock of the whole file (POSIX ``flock``) or of the reserved byte ``WINDOWS_LOCK_OFFSET`` (Windows
    ``LockFileEx``, D9-B: outside the content, which stays readable by other handles). A lock held elsewhere raises
    ``BlockingIOError`` on both systems."""
    if WINDOWS:
        _lock_windows(fd, shared)
        return
    import fcntl

    fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)


def unlock(fd) -> None:
    if WINDOWS:
        _unlock_windows(fd)
        return
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_UN)


def free_bytes(path) -> int:
    """Bytes available to this user on the volume of ``path`` (``statvfs``; Windows ``GetDiskFreeSpaceExW``)."""
    if WINDOWS:
        return _free_bytes_windows(path)
    usage = os.statvfs(path)
    return usage.f_bavail * usage.f_frsize


def _uid(effective):
    return os.geteuid() if effective else os.getuid()


def is_private(info, *, mode, fd=None, path=None, effective=True) -> bool:
    """POSIX: ``S_IMODE(st_mode) == mode and st_uid == geteuid()`` (``getuid()`` when ``effective`` is false).
    Windows: the private DACL, read through ``fd`` or, without one, through ``path`` opened without following a
    reparse point (``info`` gives the kind)."""
    if not WINDOWS:
        return stat.S_IMODE(info.st_mode) == mode and info.st_uid == _uid(effective)
    try:
        security = _security(fd=fd, path=path)
    except OSError:
        return False
    return security.private(directory=stat.S_ISDIR(info.st_mode))


def is_owned(info, *, fd=None, path=None, effective=True) -> bool:
    """POSIX: ``st_uid == geteuid()`` (``getuid()``). Windows: owner = current user or ``TokenOwner``."""
    if not WINDOWS:
        return info.st_uid == _uid(effective)
    try:
        return _security(fd=fd, path=path).owner in owner_sids()
    except OSError:
        return False


def writable_by_others(info, *, fd=None, path=None) -> bool:
    """POSIX: ``st_mode & 0o022``. Windows: an ACE allows a write to anyone but this user, SYSTEM or Administrators
    (an unreadable security descriptor counts as writable)."""
    if not WINDOWS:
        return bool(info.st_mode & 0o022)
    try:
        return _security(fd=fd, path=path).writable_by_others()
    except OSError:
        return True


def owner_fields(info, *, fd=None, path=None) -> dict:
    """The owner part of an identity dictionary: POSIX ``{"mode", "uid"}`` (unchanged); Windows ``{"acl", "owner"}``
    (``acl`` is ``"private"`` for the private DACL of ``is_private``, else ``"other"``; ``owner`` the owner's SID, or
    None when it cannot be read)."""
    if not WINDOWS:
        return {"mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid}
    try:
        security = _security(fd=fd, path=path)
    except OSError:
        return {"acl": None, "owner": None}
    return {"acl": "private" if security.private(directory=stat.S_ISDIR(info.st_mode)) else "other",
            "owner": security.owner}


def owner_fields_private(identity: dict, *, mode, effective=True) -> bool:
    """An identity built with ``owner_fields`` describes a private object of this user (POSIX: exact ``mode`` and
    ``uid``; Windows: private DACL owned by the current user)."""
    if not WINDOWS:
        return identity.get("mode") == mode and identity.get("uid") == _uid(effective)
    return identity.get("acl") == "private" and identity.get("owner") == current_sid()


def describe_owner(identity: dict) -> str:
    """Short, secret-free description of ``owner_fields`` for refusal messages (POSIX: the octal mode, as before)."""
    if not WINDOWS:
        return oct(identity.get("mode") or 0)
    return f"acl={identity.get('acl')}"


_IGNORED_ERRNOS = (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP)
_IGNORED_WINERRORS = (21, 123, 1921)        # not ready, invalid name, cannot be resolved (as pathlib ignores them)


def is_link(path) -> bool:
    """``Path.is_symlink()`` (POSIX, the same call). Windows: any reparse point, junctions included (``is_symlink``
    does not see a junction before Python 3.12), with the errors that ``Path.is_symlink`` ignores ignored too."""
    if not WINDOWS:
        from pathlib import Path

        return (path if hasattr(path, "is_symlink") else Path(path)).is_symlink()
    try:
        info = os.lstat(path)
    except OSError as exc:
        if exc.errno in _IGNORED_ERRNOS or getattr(exc, "winerror", None) in _IGNORED_WINERRORS:
            return False
        raise
    except ValueError:
        return False
    return is_reparse(info)


def is_reparse(info) -> bool:
    """``lstat`` result of a symbolic link, or on Windows of any reparse point (junctions included)."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return WINDOWS and bool(getattr(info, "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


# ------------------------------------------- 4.3.0 W7-FIX3: the listening TCP sockets of the system (pure part here)
# ``GetExtendedTcpTable`` (iphlpapi) with ``TCP_TABLE_OWNER_PID_LISTENER``: MIB_TCPTABLE_OWNER_PID (AF_INET, rows of 6
# DWORDs: state, local address, local port, remote address, remote port, pid) and MIB_TCP6TABLE_OWNER_PID (AF_INET6,
# rows of 56 bytes: local address[16], scope, local port, remote address[16], scope, remote port, state, pid). A port
# is in network byte order in the low 16 bits of its DWORD; an IPv4 address in network byte order.
TCP_TABLE_OWNER_PID_LISTENER = 3
MIB_TCP_STATE_LISTEN = 2
_TCP_AF_INET = 2
_TCP_AF_INET6 = 23


def parse_tcp_listeners(data: bytes, *, ipv6: bool) -> list:
    """``(local address bytes, local port)`` of every LISTEN row of a table buffer; a malformed one raises
    ``ValueError`` (never a partial answer)."""
    if len(data) < 4:
        raise ValueError("truncated TCP table")
    (count,) = struct.unpack_from("<I", data, 0)
    size = 56 if ipv6 else 24
    if 4 + count * size > len(data):
        raise ValueError("truncated TCP table rows")
    rows = []
    for index in range(count):
        at = 4 + index * size
        if ipv6:
            address = bytes(data[at:at + 16])
            (port,) = struct.unpack_from("<I", data, at + 20)
            (state,) = struct.unpack_from("<I", data, at + 48)
        else:
            state, raw, port = struct.unpack_from("<III", data, at)
            address = struct.pack("<I", raw)
        if state == MIB_TCP_STATE_LISTEN:
            rows.append((address, ((port & 0xFF) << 8) | ((port >> 8) & 0xFF)))
    return rows


def tcp_listeners(port) -> list | None:
    """Windows only (4.3.0, W7-FIX3): the local addresses (4 or 16 bytes) of the sockets LISTENING on TCP ``port``,
    IPv4 and IPv6, from the system's tables; None when a table cannot be read (or off Windows): never "none"."""
    if not WINDOWS:
        return None
    try:
        rows = _tcp_listeners_windows(ipv6=False) + _tcp_listeners_windows(ipv6=True)
    except (OSError, ValueError):
        return None
    return [address for address, local in rows if local == port]


# --------------------------------------------------------------- ACL and volume decisions (pure: tested everywhere)
# ACE types (winnt.h). Allow: plain, object, callback, callback object. Deny: the same four.
ACCESS_ALLOWED_ACE_TYPE, ACCESS_DENIED_ACE_TYPE = 0, 1
ACCESS_ALLOWED_OBJECT_ACE_TYPE, ACCESS_DENIED_OBJECT_ACE_TYPE = 5, 6
ACCESS_ALLOWED_CALLBACK_ACE_TYPE, ACCESS_DENIED_CALLBACK_ACE_TYPE = 9, 10
ACCESS_ALLOWED_CALLBACK_OBJECT_ACE_TYPE, ACCESS_DENIED_CALLBACK_OBJECT_ACE_TYPE = 11, 12
ALLOW_ACE_TYPES = frozenset({0, 5, 9, 11})
DENY_ACE_TYPES = frozenset({1, 6, 10, 12})
_OBJECT_ACE_TYPES = frozenset({5, 6, 11, 12})
ACE_OBJECT_TYPE_PRESENT, ACE_INHERITED_OBJECT_TYPE_PRESENT = 0x1, 0x2
OBJECT_INHERIT_ACE, CONTAINER_INHERIT_ACE, INHERIT_ONLY_ACE = 0x1, 0x2, 0x8
FILE_ALL_ACCESS = 0x001F_01FF

FILE_ADD_FILE, FILE_ADD_SUBDIRECTORY, FILE_WRITE_EA, FILE_DELETE_CHILD = 0x2, 0x4, 0x10, 0x40
FILE_WRITE_ATTRIBUTES, DELETE, WRITE_DAC, WRITE_OWNER = 0x100, 0x0001_0000, 0x0004_0000, 0x0008_0000
MAXIMUM_ALLOWED, GENERIC_ALL, GENERIC_WRITE = 0x0200_0000, 0x1000_0000, 0x4000_0000
# Rights that change a file, its attributes, its ACL or its owner (generic ones included): ``mode & 0o022``.
WRITE_RIGHTS = (FILE_ADD_FILE | FILE_ADD_SUBDIRECTORY | FILE_WRITE_EA | FILE_DELETE_CHILD | FILE_WRITE_ATTRIBUTES
                | DELETE | WRITE_DAC | WRITE_OWNER | GENERIC_WRITE | GENERIC_ALL)
# Rights on a directory that let someone replace or modify an EXISTING entry of it, or the directory itself: delete
# or rename it (DELETE), delete or rename any entry (FILE_DELETE_CHILD), take or grant any right (WRITE_DAC,
# WRITE_OWNER, GENERIC_ALL, MAXIMUM_ALLOWED), and, conservatively, GENERIC_WRITE and the attribute writes. Creating
# a NEW entry (FILE_ADD_FILE, FILE_ADD_SUBDIRECTORY) is not among them: like the sticky bit of /tmp, it never lets
# anyone remove or replace an entry of someone else (Windows: removing an entry needs DELETE on it or
# FILE_DELETE_CHILD on its directory). It counts only when the entry does not exist yet (``directory_rights``).
REPLACE_RIGHTS = (DELETE | FILE_DELETE_CHILD | WRITE_DAC | WRITE_OWNER | GENERIC_ALL | MAXIMUM_ALLOWED | GENERIC_WRITE
                  | FILE_WRITE_ATTRIBUTES | FILE_WRITE_EA)
CREATE_RIGHTS = FILE_ADD_FILE | FILE_ADD_SUBDIRECTORY

SYSTEM_SID, ADMINISTRATORS_SID, OWNER_RIGHTS_SID = "S-1-5-18", "S-1-5-32-544", "S-1-3-4"


def _sid_from(data: bytes, offset: int, end: int) -> str:
    """The string form of the binary SID at ``offset`` (as ``ConvertSidToStringSidW`` writes it)."""
    if offset + 8 > end:
        raise ValueError("truncated SID")
    revision, count = data[offset], data[offset + 1]
    if revision != 1 or count > 15 or offset + 8 + 4 * count > end:
        raise ValueError("invalid SID")
    authority = int.from_bytes(data[offset + 2:offset + 8], "big")
    subs = struct.unpack_from(f"<{count}I", data, offset + 8)
    text = str(authority) if authority < 1 << 32 else f"0x{authority:012X}"
    return "-".join(["S", "1", text, *map(str, subs)])


def parse_acl(data: bytes) -> list:
    """The ACEs of a binary ACL, in order, as ``(type, flags, mask, sid)``. Allow and deny ACEs, plain, object,
    callback and callback object, give their mask and SID (an object ACE's GUIDs and a callback ACE's condition are
    skipped: neither ever narrows what this module counts). Any other type gives ``(type, flags, None, None)``: not
    interpreted, it counts as a write by someone else (``aces_grant``). A malformed ACL raises ``ValueError``."""
    if len(data) < 8:
        raise ValueError("truncated ACL")
    _revision, _sbz1, size, count, _sbz2 = struct.unpack_from("<BBHHH", data, 0)
    if size < 8 or size > len(data):
        raise ValueError("invalid ACL size")
    aces, offset = [], 8
    for _ in range(count):
        if offset + 4 > size:
            raise ValueError("truncated ACE")
        kind, flags, ace_size = struct.unpack_from("<BBH", data, offset)
        end = offset + ace_size
        if ace_size < 8 or end > size:
            raise ValueError("invalid ACE size")
        if kind in ALLOW_ACE_TYPES or kind in DENY_ACE_TYPES:
            (mask,) = struct.unpack_from("<I", data, offset + 4)
            at = offset + 8
            if kind in _OBJECT_ACE_TYPES:
                if at + 4 > end:
                    raise ValueError("truncated object ACE")
                (present,) = struct.unpack_from("<I", data, at)
                at += 4 + 16 * bool(present & ACE_OBJECT_TYPE_PRESENT) \
                    + 16 * bool(present & ACE_INHERITED_OBJECT_TYPE_PRESENT)
            aces.append((kind, flags, mask, _sid_from(data, at, end)))
        else:
            aces.append((kind, flags, None, None))
        offset = end
    return aces


def aces_grant(aces, rights: int, *, trusted) -> bool:
    """True when the DACL ``aces`` (``parse_acl``; None: a NULL DACL, every right to everyone) may give one of
    ``rights`` on the object itself to a SID outside ``trusted``: an allow ACE of any of the four forms that is not
    inherit-only (its condition, if any, is taken as true), or an ACE that is not interpreted. Deny ACEs are
    ignored: they never narrow the answer (conservative, whatever their order)."""
    if aces is None:
        return True
    for kind, flags, mask, sid in aces:
        if kind in DENY_ACE_TYPES:
            continue
        if kind not in ALLOW_ACE_TYPES or mask is None:
            return True
        if not flags & INHERIT_ONLY_ACE and mask & rights and sid not in trusted:
            return True
    return False


def aces_granting(aces, rights: int, *, trusted) -> list:
    """WHO ``aces_grant`` finds (4.3.0, W4 r1, point 6: the refusal names them): the SIDs outside ``trusted`` that an
    allow ACE gives one of ``rights`` on the object itself, plus ``"<NULL DACL: everyone>"`` or ``"<uninterpreted ACE
    ...>"`` for what cannot be attributed. Empty exactly when ``aces_grant`` is false."""
    if aces is None:
        return ["<NULL DACL: everyone>"]
    found = []
    for kind, flags, mask, sid in aces:
        if kind in DENY_ACE_TYPES:
            continue
        if kind not in ALLOW_ACE_TYPES or mask is None:
            found.append(f"<uninterpreted ACE of type {kind}>")
        elif not flags & INHERIT_ONLY_ACE and mask & rights and sid not in trusted:
            found.append(sid)
    return sorted(set(found))


def directory_rights(owner, aces, *, mine, next_exists=True) -> dict:
    """The reading of one directory on the path of the backup key (``backup._check_key_directories_windows``), from
    its owner SID and its DACL: ``mine`` (owner is this user: ``owner_sids``), ``root`` (owner is SYSTEM,
    Administrators or TrustedInstaller), ``shared`` (``writable_by_others``: any write right to anyone but this user,
    SYSTEM or Administrators) and ``replaceable`` (someone but this user and root may replace or modify an entry:
    ``REPLACE_RIGHTS``, plus ``CREATE_RIGHTS`` when the next entry does not exist yet). OWNER RIGHTS (S-1-3-4) is
    the owner itself: trusted when the owner is."""
    mine = frozenset(mine)
    root_owned = owner in SYSTEM_OWNER_SIDS
    trusted = {*mine, SYSTEM_SID, ADMINISTRATORS_SID}
    if owner in mine:
        trusted.add(OWNER_RIGHTS_SID)
    rooted = {*trusted, *SYSTEM_OWNER_SIDS}
    if owner in mine or root_owned:
        rooted.add(OWNER_RIGHTS_SID)
    rights = REPLACE_RIGHTS | (0 if next_exists else CREATE_RIGHTS)
    return {"owner": owner, "mine": owner in mine, "root": root_owned,
            "shared": aces_grant(aces, WRITE_RIGHTS, trusted=trusted),
            "replaceable": aces_grant(aces, rights, trusted=rooted),
            "writers": aces_granting(aces, WRITE_RIGHTS, trusted=trusted),
            "replacers": aces_granting(aces, rights, trusted=rooted)}


def volume_refusal(volume: dict):
    """None for a local NTFS volume (``volume_of``), else what it is (D11 of 4.2.0: FAT, exFAT, ReFS, any other file
    system, or a network share, are refused)."""
    if volume.get("remote") is not False:
        return "a network share"
    if volume.get("filesystem") != "NTFS":
        return volume.get("filesystem") or "?"
    return None


def classify_volume(filesystem, *, remote_protocol: bool, final_path: str) -> dict:
    """``volume_of`` from its three readings: the file system name, whether ``FileRemoteProtocolInfo`` answered (a
    redirector, i.e. a network file system), and the final path (``\\\\?\\UNC\\…``: a share)."""
    unc = (final_path or "").upper().startswith("\\\\?\\UNC\\")
    return {"filesystem": filesystem, "remote": bool(remote_protocol) or unc}


# -------------------------------------------------------------------------------------------------- Windows branch
if WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)

    GENERIC_READ, GENERIC_WRITE = 0x8000_0000, 0x4000_0000
    READ_CONTROL, FILE_READ_ATTRIBUTES, FILE_LIST_DIRECTORY = 0x0002_0000, 0x0080, 0x0001
    FILE_SHARE_READ, FILE_SHARE_WRITE, FILE_SHARE_DELETE = 1, 2, 4
    CREATE_NEW, CREATE_ALWAYS, OPEN_EXISTING, OPEN_ALWAYS, TRUNCATE_EXISTING = 1, 2, 3, 4, 5
    FILE_ATTRIBUTE_DIRECTORY, FILE_ATTRIBUTE_NORMAL, FILE_ATTRIBUTE_REPARSE_POINT = 0x10, 0x80, 0x400
    FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT = 0x0200_0000, 0x0020_0000
    FILE_TYPE_DISK = 1
    ERROR_ALREADY_EXISTS, ERROR_LOCK_VIOLATION = 183, 33
    LOCKFILE_FAIL_IMMEDIATELY, LOCKFILE_EXCLUSIVE_LOCK = 1, 2
    SE_FILE_OBJECT = 1
    OWNER_SECURITY_INFORMATION, DACL_SECURITY_INFORMATION = 1, 4
    SE_DACL_PROTECTED = 0x1000
    TOKEN_QUERY, TOKEN_USER_CLASS, TOKEN_OWNER_CLASS = 0x8, 1, 4
    FILE_DISPOSITION_INFO_CLASS, FILE_END_OF_FILE_INFO_CLASS, FILE_REMOTE_PROTOCOL_INFO_CLASS = 4, 6, 13
    SDDL_REVISION_1 = 1
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", wintypes.FILETIME),
                    ("ftLastAccessTime", wintypes.FILETIME), ("ftLastWriteTime", wintypes.FILETIME),
                    ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
                    ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD),
                    ("nFileIndexHigh", wintypes.DWORD), ("nFileIndexLow", wintypes.DWORD)]

    class OVERLAPPED(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    class ACL(ctypes.Structure):
        _fields_ = [("AclRevision", ctypes.c_ubyte), ("Sbz1", ctypes.c_ubyte), ("AclSize", wintypes.WORD),
                    ("AceCount", wintypes.WORD), ("Sbz2", wintypes.WORD)]

    def _fn(dll, name, restype, *argtypes):
        function = getattr(dll, name)
        function.restype, function.argtypes = restype, list(argtypes)
        return function

    _CreateFileW = _fn(_k32, "CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _CreateDirectoryW = _fn(_k32, "CreateDirectoryW", wintypes.BOOL, wintypes.LPCWSTR, ctypes.c_void_p)
    _CloseHandle = _fn(_k32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    _GetFileType = _fn(_k32, "GetFileType", wintypes.DWORD, wintypes.HANDLE)
    _GetFileInformationByHandle = _fn(_k32, "GetFileInformationByHandle", wintypes.BOOL, wintypes.HANDLE,
                                      ctypes.POINTER(BY_HANDLE_FILE_INFORMATION))
    _GetFileInformationByHandleEx = _fn(_k32, "GetFileInformationByHandleEx", wintypes.BOOL, wintypes.HANDLE,
                                        ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _SetFileInformationByHandle = _fn(_k32, "SetFileInformationByHandle", wintypes.BOOL, wintypes.HANDLE,
                                      ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _GetVolumeInformationByHandleW = _fn(_k32, "GetVolumeInformationByHandleW", wintypes.BOOL, wintypes.HANDLE,
                                         wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                         ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                         wintypes.LPWSTR, wintypes.DWORD)
    _GetFinalPathNameByHandleW = _fn(_k32, "GetFinalPathNameByHandleW", wintypes.DWORD, wintypes.HANDLE,
                                     wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    _LockFileEx = _fn(_k32, "LockFileEx", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                      wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(OVERLAPPED))
    _UnlockFileEx = _fn(_k32, "UnlockFileEx", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                        wintypes.DWORD, ctypes.POINTER(OVERLAPPED))
    _GetDiskFreeSpaceExW = _fn(_k32, "GetDiskFreeSpaceExW", wintypes.BOOL, wintypes.LPCWSTR,
                               ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong),
                               ctypes.POINTER(ctypes.c_ulonglong))
    _GetCurrentProcess = _fn(_k32, "GetCurrentProcess", wintypes.HANDLE)
    _LocalFree = _fn(_k32, "LocalFree", ctypes.c_void_p, ctypes.c_void_p)
    _OpenProcessToken = _fn(_adv, "OpenProcessToken", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD,
                            ctypes.POINTER(wintypes.HANDLE))
    _GetTokenInformation = _fn(_adv, "GetTokenInformation", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
                               ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    _ConvertSidToStringSidW = _fn(_adv, "ConvertSidToStringSidW", wintypes.BOOL, ctypes.c_void_p,
                                  ctypes.POINTER(wintypes.LPWSTR))
    _ConvertSddl = _fn(_adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW", wintypes.BOOL,
                       wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                       ctypes.POINTER(wintypes.ULONG))
    _GetSecurityInfo = _fn(_adv, "GetSecurityInfo", wintypes.DWORD, wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                           ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                           ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                           ctypes.POINTER(ctypes.c_void_p))
    _GetSecurityDescriptorControl = _fn(_adv, "GetSecurityDescriptorControl", wintypes.BOOL, ctypes.c_void_p,
                                        ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD))

    _OpenProcess = _fn(_k32, "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _GetProcessTimes = _fn(_k32, "GetProcessTimes", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                           ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
                           ctypes.POINTER(wintypes.FILETIME))
    _GetProcessId = _fn(_k32, "GetProcessId", wintypes.DWORD, wintypes.HANDLE)
    _ConvertStringSidToSidW = _fn(_adv, "ConvertStringSidToSidW", wintypes.BOOL, wintypes.LPCWSTR,
                                  ctypes.POINTER(ctypes.c_void_p))
    _LookupAccountSidW = _fn(_adv, "LookupAccountSidW", wintypes.BOOL, wintypes.LPCWSTR, ctypes.c_void_p,
                             wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
                             ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_int))
    _WaitForSingleObject = _fn(_k32, "WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    _TerminateProcess = _fn(_k32, "TerminateProcess", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
    _GetExitCodeProcess = _fn(_k32, "GetExitCodeProcess", wintypes.BOOL, wintypes.HANDLE,
                              ctypes.POINTER(wintypes.DWORD))

    class PROCESS_BASIC_INFORMATION(ctypes.Structure):
        _fields_ = [("ExitStatus", ctypes.c_long), ("PebBaseAddress", ctypes.c_void_p),
                    ("AffinityMask", ctypes.c_size_t), ("BasePriority", ctypes.c_long),
                    ("UniqueProcessId", ctypes.c_size_t), ("InheritedFromUniqueProcessId", ctypes.c_size_t)]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in ("ReadOperationCount", "WriteOperationCount",
                                                         "OtherOperationCount", "ReadTransferCount",
                                                         "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

    _CreateJobObjectW = _fn(_k32, "CreateJobObjectW", wintypes.HANDLE, ctypes.c_void_p, wintypes.LPCWSTR)
    _SetInformationJobObject = _fn(_k32, "SetInformationJobObject", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
                                   ctypes.c_void_p, wintypes.DWORD)
    _QueryInformationJobObject = _fn(_k32, "QueryInformationJobObject", wintypes.BOOL, wintypes.HANDLE,
                                     ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    _AssignProcessToJobObject = _fn(_k32, "AssignProcessToJobObject", wintypes.BOOL, wintypes.HANDLE,
                                    wintypes.HANDLE)
    _TerminateJobObject = _fn(_k32, "TerminateJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
    _IsProcessInJob = _fn(_k32, "IsProcessInJob", wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE,
                          ctypes.POINTER(wintypes.BOOL))
    _ResumeThread = _fn(_k32, "ResumeThread", wintypes.DWORD, wintypes.HANDLE)

    _ntdll = ctypes.WinDLL("ntdll")
    _NtQueryInformationProcess = _fn(_ntdll, "NtQueryInformationProcess", ctypes.c_long, wintypes.HANDLE, ctypes.c_int,
                                     ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG))

    _iphlpapi = ctypes.WinDLL("iphlpapi")
    _GetExtendedTcpTable = _fn(_iphlpapi, "GetExtendedTcpTable", wintypes.DWORD, ctypes.c_void_p,
                               ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG, ctypes.c_int,
                               wintypes.ULONG)

    def _tcp_listeners_windows(*, ipv6):
        """The LISTEN rows of one table (4.3.0, W7-FIX3); ERROR_INSUFFICIENT_BUFFER (the table grew) retried a few
        times, any other code raised."""
        size = wintypes.DWORD(0)
        for _ in range(8):
            buffer = ctypes.create_string_buffer(max(int(size.value), 4))
            size = wintypes.DWORD(len(buffer))
            code = _GetExtendedTcpTable(buffer, ctypes.byref(size), False, _TCP_AF_INET6 if ipv6 else _TCP_AF_INET,
                                        TCP_TABLE_OWNER_PID_LISTENER, 0)
            if code == 0:
                return parse_tcp_listeners(buffer.raw, ipv6=ipv6)
            if code != 122:                        # ERROR_INSUFFICIENT_BUFFER: size now holds the size needed
                raise _error(code)
        raise _error(122)

    def _error(code, path=None):
        return OSError(0, ctypes.FormatError(code).strip(), None if path is None else str(path), code)

    def _check(ok, path=None):
        if not ok:
            raise _error(ctypes.get_last_error(), path)

    def _sid_string(pointer) -> str:
        text = wintypes.LPWSTR()
        _check(_ConvertSidToStringSidW(pointer, ctypes.byref(text)))
        try:
            return text.value
        finally:
            _LocalFree(ctypes.cast(text, ctypes.c_void_p))

    _SIDS: dict = {}

    def _token_sid(klass) -> str:
        if klass not in _SIDS:
            token = wintypes.HANDLE()
            _check(_OpenProcessToken(_GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)))
            try:
                size = wintypes.DWORD()
                _GetTokenInformation(token, klass, None, 0, ctypes.byref(size))
                buffer = ctypes.create_string_buffer(size.value)
                _check(_GetTokenInformation(token, klass, buffer, size, ctypes.byref(size)))
                # TOKEN_USER {SID_AND_ATTRIBUTES User} and TOKEN_OWNER {PSID Owner}: the SID pointer comes first.
                _SIDS[klass] = _sid_string(ctypes.c_void_p.from_buffer(buffer).value)
            finally:
                _CloseHandle(token)
        return _SIDS[klass]

    def _sddl(sid: str, directory: bool) -> str:
        return f"O:{sid}D:P(A;{'OICI' if directory else ''};FA;;;{sid})"

    class _Descriptor:
        """A self-relative security descriptor built from SDDL, freed by ``close``."""

        def __init__(self, sddl: str):
            self.pointer = ctypes.c_void_p()
            _check(_ConvertSddl(sddl, SDDL_REVISION_1, ctypes.byref(self.pointer), None))
            self.attributes = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), self.pointer.value, False)

        def close(self):
            if self.pointer:
                _LocalFree(self.pointer)
                self.pointer = ctypes.c_void_p()

    class _Security:
        def __init__(self, owner, protected, aces):
            self.owner, self.protected, self.aces = owner, protected, aces

        def private(self, *, directory: bool) -> bool:
            me = current_sid()
            flags = OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE if directory else 0
            return (self.owner == me and self.protected and self.aces is not None
                    and self.aces == [(ACCESS_ALLOWED_ACE_TYPE, flags, FILE_ALL_ACCESS, me)])

        def trusted(self) -> set:
            trusted = {*owner_sids(), SYSTEM_SID, ADMINISTRATORS_SID}
            # OWNER RIGHTS (S-1-3-4) grants its rights to the object's OWNER: when that owner is this user (or its
            # TokenOwner), it is not another user. CPython 3.11.10+ puts it in the DACL that os.mkdir(path, 0o700)
            # creates on Windows (CVE-2024-4030), e.g. pytest's pytest-of-<user> and everything below it inherit it.
            if self.owner in owner_sids():
                trusted.add(OWNER_RIGHTS_SID)
            return trusted

        def writable_by_others(self) -> bool:
            return aces_grant(self.aces, WRITE_RIGHTS, trusted=self.trusted())

    def _read_security(handle) -> _Security:
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        code = _GetSecurityInfo(handle, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                                ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if code:
            raise _error(code)
        try:
            control, revision = wintypes.WORD(), wintypes.DWORD()
            _check(_GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)))
            aces = None                                     # NULL DACL: everyone has every right
            if dacl.value:
                try:
                    aces = parse_acl(ctypes.string_at(dacl.value, ACL.from_address(dacl.value).AclSize))
                except ValueError as exc:
                    raise OSError(errno.EINVAL, f"unreadable DACL ({exc})") from None
            owner_sid = _sid_string(owner) if owner.value else None
            return _Security(owner_sid, bool(control.value & SE_DACL_PROTECTED), aces)
        finally:
            _LocalFree(descriptor)

    def _create_handle(path, access, share, disposition, flags, attributes=None):
        handle = _CreateFileW(os.fspath(path), access, share,
                              None if attributes is None else ctypes.byref(attributes), disposition, flags, None)
        if handle is None or handle == INVALID_HANDLE_VALUE:
            raise _error(ctypes.get_last_error(), path)
        return handle

    def _meta_handle(path):
        """A handle that reads attributes and the security descriptor, never following a reparse point."""
        return _create_handle(path, READ_CONTROL | FILE_READ_ATTRIBUTES,
                              FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, OPEN_EXISTING,
                              FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)

    def _handle_info(handle) -> BY_HANDLE_FILE_INFORMATION:
        info = BY_HANDLE_FILE_INFORMATION()
        _check(_GetFileInformationByHandle(handle, ctypes.byref(info)))
        return info

    def _security(*, fd=None, path=None) -> _Security:
        if fd is not None:
            handle = msvcrt.get_osfhandle(fd)
            require_local_ntfs(handle=handle, path=path)
            return _read_security(handle)
        if path is None:
            raise ValueError("a descriptor or a path is required")
        handle = _meta_handle(path)
        try:
            if _handle_info(handle).dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError(errno.ELOOP, "reparse point refused", str(path))
            require_local_ntfs(handle=handle, path=path)
            return _read_security(handle)
        finally:
            _CloseHandle(handle)

    def volume_of(handle) -> dict:
        """File system name and remoteness of the volume that holds ``handle``."""
        name = ctypes.create_unicode_buffer(64)
        _check(_GetVolumeInformationByHandleW(handle, None, 0, None, None, None, name, len(name)))
        remote_info = ctypes.create_string_buffer(256)
        remote = bool(_GetFileInformationByHandleEx(handle, FILE_REMOTE_PROTOCOL_INFO_CLASS, remote_info,
                                                    len(remote_info)))
        final = ctypes.create_unicode_buffer(1024)
        size = _GetFinalPathNameByHandleW(handle, final, len(final), 0)
        return classify_volume(name.value, remote_protocol=remote,
                               final_path=final.value if 0 < size < len(final) else "")

    def require_local_ntfs(*, handle, path=None) -> None:
        """``UnsupportedVolumeError`` unless ``handle`` is on local NTFS (``volume_refusal``)."""
        refusal = volume_refusal(volume_of(handle))
        if refusal is not None:
            raise UnsupportedVolumeError(path if path is not None else "<handle>", refusal)

    def _require_parent_ntfs(path):
        parent = os.path.dirname(os.path.abspath(os.fspath(path))) or "."
        handle = _create_handle(parent, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS)
        try:
            require_local_ntfs(handle=handle, path=path)
        finally:
            _CloseHandle(handle)

    _KNOWN_FLAGS = (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_EXCL | os.O_TRUNC | O_BINARY
                    | O_NOINHERIT | O_NOFOLLOW | O_NONBLOCK)

    def _open_windows(path, flags, mode):
        if flags & ~_KNOWN_FLAGS:
            raise ValueError(f"_winfs.open: unsupported flags {flags & ~_KNOWN_FLAGS:#x} on Windows")
        access_mode = flags & (os.O_WRONLY | os.O_RDWR)
        if access_mode == os.O_WRONLY | os.O_RDWR:
            raise OSError(errno.EINVAL, "Invalid argument", str(path))
        access = {0: GENERIC_READ, os.O_WRONLY: GENERIC_WRITE, os.O_RDWR: GENERIC_READ | GENERIC_WRITE}[access_mode]
        access |= READ_CONTROL | FILE_READ_ATTRIBUTES
        create, exclusive, truncate = flags & os.O_CREAT, flags & os.O_EXCL, flags & os.O_TRUNC
        if truncate and not access_mode:
            raise OSError(errno.EINVAL, "O_TRUNC needs write access", str(path))
        if create:
            if mode & 0o077:
                raise ValueError("_winfs.open: only private creation (mode 0600) exists on Windows")
            # Never CREATE_ALWAYS: it would empty (and, without O_NOFOLLOW, follow) before anything is checked.
            disposition = CREATE_NEW if exclusive else OPEN_ALWAYS
        else:
            disposition = OPEN_EXISTING                     # never TRUNCATE_EXISTING, for the same reason
        options = FILE_ATTRIBUTE_NORMAL | (FILE_FLAG_OPEN_REPARSE_POINT if flags & O_NOFOLLOW else 0)
        descriptor = None
        if create:
            _require_parent_ntfs(path)
            descriptor = _Descriptor(_sddl(current_sid(), False))
        try:
            handle = _create_handle(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE, disposition, options,
                                    None if descriptor is None else descriptor.attributes)
            created = bool(create) and (disposition == CREATE_NEW or ctypes.get_last_error() != ERROR_ALREADY_EXISTS)
        finally:
            if descriptor is not None:
                descriptor.close()
        try:
            if _GetFileType(handle) != FILE_TYPE_DISK:
                raise OSError(errno.ENXIO, "not a disk file", str(path))
            attributes = _handle_info(handle).dwFileAttributes
            if flags & O_NOFOLLOW and attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError(errno.ELOOP, "Too many levels of symbolic links (reparse point refused)", str(path))
            if attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise IsADirectoryError(errno.EISDIR, "Is a directory", str(path))
            if create or truncate:          # D7 (Codex r4): the volume of THIS handle, not only of the parent seen
                require_local_ntfs(handle=handle, path=path)        # before, before truncating or handing it out
            if created and not _read_security(handle).private(directory=False):
                raise PermissionError(errno.EACCES, "the private DACL was not applied at creation", str(path))
            if truncate and not created:                    # the very object checked above, by its handle
                end = ctypes.c_longlong(0)
                _check(_SetFileInformationByHandle(handle, FILE_END_OF_FILE_INFO_CLASS, ctypes.byref(end),
                                                   ctypes.sizeof(end)), path)
            return msvcrt.open_osfhandle(handle, O_BINARY | O_NOINHERIT | (flags & os.O_APPEND))
        except BaseException:
            identity = None
            if created:                     # created by this very call (CREATE_NEW, or OPEN_ALWAYS that found nothing)
                try:
                    info = _handle_info(handle)
                    identity = (info.dwVolumeSerialNumber, info.nFileIndexHigh, info.nFileIndexLow)
                except OSError:
                    pass
            _CloseHandle(handle)
            if identity is not None:
                _remove_created(path, identity)
            raise

    def _remove_created(path, identity) -> None:
        """Best effort, after a refusal: delete the file that THIS call created (``CREATE_NEW``, or ``OPEN_ALWAYS``
        whose ``CreateFileW`` did not answer ``ERROR_ALREADY_EXISTS``), through a handle that does not follow a reparse
        point, and only if it is still that very file (volume serial and file index). The handle that was refused is
        closed first (it does not share deletion). A file that existed before the call is never deleted: it is left as
        it was (never truncated).

        Codex 4.3.0 W1 r5: the volume is checked on the handle BEFORE the DACL, so a file created by ``OPEN_ALWAYS``
        and then refused for its volume (ReFS, FAT…) was left empty with a DACL nobody verified. It is now removed
        like a ``CREATE_NEW`` one: nothing created by a refused call is left behind, so no unverified "private" file
        exists. Verifying the DACL before the refusal instead was not chosen: on FAT/exFAT there is no DACL to read,
        and the file would still be left. Limit: the deletion is best effort (a third party holding the file open
        without sharing deletion keeps it; it is then empty, and the call has raised)."""
        try:
            handle = _create_handle(path, DELETE | FILE_READ_ATTRIBUTES,
                                    FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, OPEN_EXISTING,
                                    FILE_FLAG_OPEN_REPARSE_POINT)
        except OSError:
            return
        try:
            info = _handle_info(handle)
            if (info.dwVolumeSerialNumber, info.nFileIndexHigh, info.nFileIndexLow) == identity:
                delete = ctypes.c_ubyte(1)                  # FILE_DISPOSITION_INFO {BOOLEAN DeleteFile}
                _SetFileInformationByHandle(handle, FILE_DISPOSITION_INFO_CLASS, ctypes.byref(delete), 1)
        except OSError:
            pass
        finally:
            _CloseHandle(handle)

    def _mkdir_windows(path):
        _require_parent_ntfs(path)
        descriptor = _Descriptor(_sddl(current_sid(), True))
        try:
            _check(_CreateDirectoryW(os.fspath(path), ctypes.byref(descriptor.attributes)), path)
        finally:
            descriptor.close()
        _verify_created_directory(path)

    def _verify_created_directory(path):
        """D7: the directory just created, read by handle without following a reparse point, must be a directory
        on local NTFS with the private DACL owned by this user; otherwise refused (it is left in place: what is
        there now may not be ours to remove). The handle is closed on every path."""
        handle = _meta_handle(path)
        try:
            attributes = _handle_info(handle).dwFileAttributes
            if attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError(errno.ELOOP, "reparse point refused (the created directory was replaced)", str(path))
            if not attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise NotADirectoryError(errno.ENOTDIR, "the created directory was replaced", str(path))
            require_local_ntfs(handle=handle, path=path)
            if not _read_security(handle).private(directory=True):
                raise PermissionError(errno.EACCES, "the private DACL was not applied at creation", str(path))
        finally:
            _CloseHandle(handle)

    def _final_path(handle) -> str:
        """``GetFinalPathNameByHandleW`` (normalized, DOS volume name: ``\\\\?\\C:\\…``) of an open handle."""
        buffer = ctypes.create_unicode_buffer(32768)
        size = _GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not 0 < size < len(buffer):
            raise _error(ctypes.get_last_error())
        return buffer.value

    def _confined_root_windows(path, within):
        # Never follows a reparse point; shared for reading and writing but NOT for deletion: while this handle is
        # held, nobody can rename, replace or delete the root itself. FILE_LIST_DIRECTORY (a data right) is required
        # for that: a handle with only READ_CONTROL/FILE_READ_ATTRIBUTES takes no part in sharing checks (run
        # 46450309196: the root was renamed under such a handle; its ancestors were not, NTFS refusing to rename a
        # directory with an open handle below it).
        handle = _create_handle(path, FILE_LIST_DIRECTORY | READ_CONTROL | FILE_READ_ATTRIBUTES,
                                FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING,
                                FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
        try:
            attributes = _handle_info(handle).dwFileAttributes
            if attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError(errno.ELOOP, "reparse point refused (confined root)", str(path))
            if not attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise NotADirectoryError(errno.ENOTDIR, "Not a directory (confined root)", str(path))
            final = _final_path(handle)
            if within is not None and not any(final_path_within(final, allowed, strict=False) for allowed in within):
                raise PermissionError(errno.EACCES, f"outside the allowed perimeter (final path {final})", str(path))
            return ConfinedRoot(handle, final, path)
        except BaseException:
            _CloseHandle(handle)
            raise

    def _directory_final_path_windows(path) -> str:
        handle = _create_handle(path, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS)          # followed: its REAL path
        try:
            if not _handle_info(handle).dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY:
                raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(path))
            return _final_path(handle)
        finally:
            _CloseHandle(handle)

    def _open_confined_windows(path, root: str) -> int:
        handle = _create_handle(path, GENERIC_READ | READ_CONTROL | FILE_READ_ATTRIBUTES,
                                FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING,
                                FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT)
        try:
            if _GetFileType(handle) != FILE_TYPE_DISK:
                raise OSError(errno.ENXIO, "not a disk file", str(path))
            attributes = _handle_info(handle).dwFileAttributes
            if attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError(errno.ELOOP, "reparse point refused (confined read)", str(path))
            if attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise IsADirectoryError(errno.EISDIR, "Is a directory", str(path))
            final = _final_path(handle)
            if not final_path_within(final, root, strict=True):
                raise PermissionError(errno.EACCES, f"outside the confined root {root} (final path {final})",
                                      str(path))
            return msvcrt.open_osfhandle(handle, os.O_RDONLY | O_BINARY | O_NOINHERIT)
        except BaseException:
            _CloseHandle(handle)
            raise

    def _overlapped() -> OVERLAPPED:
        low, high = lock_overlapped_offsets(WINDOWS_LOCK_OFFSET)  # D9-B: the reserved byte, the only one locked
        return OVERLAPPED(0, 0, low, high, None)

    def _lock_windows(fd, shared):
        flags = LOCKFILE_FAIL_IMMEDIATELY | (0 if shared else LOCKFILE_EXCLUSIVE_LOCK)
        overlapped = _overlapped()
        if not _LockFileEx(msvcrt.get_osfhandle(fd), flags, 0, WINDOWS_LOCK_LENGTH, 0, ctypes.byref(overlapped)):
            code = ctypes.get_last_error()
            if code == ERROR_LOCK_VIOLATION:
                raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable (lock held elsewhere)")
            raise _error(code)

    def _unlock_windows(fd):
        overlapped = _overlapped()
        _check(_UnlockFileEx(msvcrt.get_osfhandle(fd), 0, WINDOWS_LOCK_LENGTH, 0, ctypes.byref(overlapped)))

    def _free_bytes_windows(path):
        available = ctypes.c_ulonglong()
        _check(_GetDiskFreeSpaceExW(os.fspath(path), ctypes.byref(available), None, None), path)
        return available.value

    def _process_open_windows(pid):
        # PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE
        handle = _OpenProcess(0x0000_1000 | 0x0000_0001 | 0x0010_0000, False, pid)
        if not handle:
            raise _error(ctypes.get_last_error())
        try:
            basic, returned = PROCESS_BASIC_INFORMATION(), wintypes.ULONG(0)
            status = _NtQueryInformationProcess(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic),
                                                ctypes.byref(returned))
            if status != 0:
                raise OSError(errno.EIO, f"NtQueryInformationProcess failed (NTSTATUS {status & 0xFFFF_FFFF:#x})")
            times = [wintypes.FILETIME() for _ in range(4)]
            _check(_GetProcessTimes(handle, *(ctypes.byref(item) for item in times)))
            return (handle, _GetProcessId(handle), int(basic.InheritedFromUniqueProcessId),
                    (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        except BaseException:
            _CloseHandle(handle)
            raise

    def _sid_name_windows(sid):
        pointer = ctypes.c_void_p()
        if not _ConvertStringSidToSidW(sid, ctypes.byref(pointer)):
            return None
        try:
            name, domain = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            size, domain_size, use = wintypes.DWORD(256), wintypes.DWORD(256), ctypes.c_int(0)
            if not _LookupAccountSidW(None, pointer, name, ctypes.byref(size), domain, ctypes.byref(domain_size),
                                      ctypes.byref(use)):
                return None
            return f"{domain.value}\\{name.value}" if domain.value else name.value
        finally:
            _LocalFree(pointer)

    def _process_wait_windows(handle, timeout):
        result = _WaitForSingleObject(handle, max(0, int(timeout * 1000)))
        if result == 0x0000_0000:          # WAIT_OBJECT_0: the process has exited
            return True
        if result == 0x0000_0102:          # WAIT_TIMEOUT
            return False
        raise _error(ctypes.get_last_error())

    def _process_exit_code_windows(handle):
        code = wintypes.DWORD(0)
        _check(_GetExitCodeProcess(handle, ctypes.byref(code)))
        return code.value

    def _process_terminate_windows(handle, code):
        _check(_TerminateProcess(handle, code))

    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x0000_2000
    CREATE_SUSPENDED = 0x0000_0004

    def _resume_or_raise(thread):
        """``ResumeThread``; on failure the error is read IN THE THREAD THAT MADE THE CALL (the last error is per
        thread; W4 r6: under ``resume_guarded`` that is the worker) and raised from there."""
        if _ResumeThread(thread) == 0xFFFF_FFFF:
            raise _error(ctypes.get_last_error())

    def _spawn_in_job_windows(argv, env, cwd, stderr_fd, creationflags, stdout_fd=None, may_resume=None,
                              resume_lock=None, command_line=None):
        """W4 r2 (rule 4, by construction): a new Job Object with KILL_ON_JOB_CLOSE is set up FIRST; the child is
        created SUSPENDED, assigned to the job, and only then its main thread is resumed: nothing of it, nor of any
        process it starts, ever runs outside the job. Any failure: the suspended child is terminated, the job
        closed, and the error raised (nothing was started)."""
        import _winapi
        import msvcrt
        import subprocess
        job = _CreateJobObjectW(None, None)
        if not job:
            raise _error(ctypes.get_last_error())
        duplicates, process = [], None
        try:
            limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            _check(_SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
            current = _winapi.GetCurrentProcess()
            import builtins
            with builtins.open(os.devnull, "r+b") as null:     # this module's own ``open`` is os.open's
                for source in (msvcrt.get_osfhandle(null.fileno()),
                               msvcrt.get_osfhandle(null.fileno() if stdout_fd is None else stdout_fd),
                               msvcrt.get_osfhandle(stderr_fd)):
                    duplicates.append(_winapi.DuplicateHandle(current, source, current, 0, True,
                                                              _winapi.DUPLICATE_SAME_ACCESS))
            startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES, hStdInput=duplicates[0],
                                             hStdOutput=duplicates[1], hStdError=duplicates[2],
                                             lpAttributeList={"handle_list": list(duplicates)})
            line = subprocess.list2cmdline([str(a) for a in argv]) if command_line is None else command_line
            process, thread, pid, _ = _winapi.CreateProcess(None, line,
                                                            None, None, True, creationflags | CREATE_SUSPENDED,
                                                            env, cwd, startup)
            try:
                _check(_AssignProcessToJobObject(job, process))
                # W4 r4/r5 (Codex): the LAST decision before anything of the child runs, INDIVISIBLE from the
                # resumption (``resume_guarded``); refused, the suspended child is terminated without ever running.
                if may_resume is None:
                    _resume_or_raise(thread)
                else:
                    resume_guarded(lambda: _resume_or_raise(thread), may_resume, resume_lock)
            finally:
                _CloseHandle(thread)
        except BaseException:
            if process is not None:
                _TerminateProcess(process, 1)
                _CloseHandle(process)
            _CloseHandle(job)
            raise
        finally:
            for handle in duplicates:
                _CloseHandle(handle)
        return job, process, pid

    def _job_active_windows(job):
        info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
        _check(_QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None))
        return int(info.ActiveProcesses)

    def _job_terminate_windows(job, code):
        _check(_TerminateJobObject(job, code))

    def _in_job_windows(process, job):
        result = wintypes.BOOL(0)
        _check(_IsProcessInJob(process, job, ctypes.byref(result)))
        return bool(result.value)

    def _process_machines_windows():
        try:        # looked up at call time: absent before Windows 10 1709 / Server 2016, never assumed
            function = _fn(_k32, "IsWow64Process2", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT),
                           ctypes.POINTER(wintypes.USHORT))
        except AttributeError:
            raise OSError(errno.ENOSYS, "IsWow64Process2 is not exported by kernel32") from None
        process, native = wintypes.USHORT(0xFFFF), wintypes.USHORT(0xFFFF)
        if not function(_GetCurrentProcess(), ctypes.byref(process), ctypes.byref(native)):
            raise _error(ctypes.get_last_error())
        return process.value, native.value


# W4 r2 (Codex r2, non-blocking): only WELL-KNOWN SIDs are named, those the local security authority knows by itself
# (no domain is ever asked); an account of a machine or a domain (S-1-5-21-...) is left as its SID, or said to be
# this user. The lookup runs in a thread and is given at most SID_NAME_SECONDS.
WELL_KNOWN_SID_PREFIXES = ("S-1-1-", "S-1-2-", "S-1-3-", "S-1-5-32-", "S-1-5-80-", "S-1-15-2-")
WELL_KNOWN_SIDS = frozenset({"S-1-5-1", "S-1-5-2", "S-1-5-3", "S-1-5-4", "S-1-5-6", "S-1-5-7", "S-1-5-9",
                             "S-1-5-10", "S-1-5-11", "S-1-5-12", "S-1-5-13", "S-1-5-14", "S-1-5-15", "S-1-5-18",
                             "S-1-5-19", "S-1-5-20"})
SID_NAME_SECONDS = 1.0


def sid_name(sid: str, *, timeout: float = SID_NAME_SECONDS):
    """Windows only (4.3.0, W4 r1, point 6; bounded and local in r2): the readable name of a WELL-KNOWN SID
    (``LookupAccountSidW`` on this machine, in the language of the system), ``"this user"`` for the SID of the current
    user, else None (the refusal names the SID alone). Never an error; never longer than ``timeout``."""
    if not WINDOWS or not isinstance(sid, str) or not sid.startswith("S-"):
        return None
    try:
        if sid == current_sid():
            return "this user"
    except OSError:
        pass
    if sid not in WELL_KNOWN_SIDS and not sid.startswith(WELL_KNOWN_SID_PREFIXES):
        return None
    import threading
    box = {}

    def lookup():
        try:
            box["name"] = _sid_name_windows(sid)
        except OSError:
            box["name"] = None
    worker = threading.Thread(target=lookup, daemon=True)
    worker.start()
    deadline = time.monotonic() + timeout
    while worker.is_alive() and time.monotonic() < deadline:
        worker.join(min(0.25, max(0.0, deadline - time.monotonic())))
    return box.get("name")


def current_sid() -> str:
    """SID of the current user (``TokenUser``); Windows only."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "SIDs exist only on Windows")
    return _token_sid(TOKEN_USER_CLASS)


def owner_sids() -> frozenset:
    """The owners that mean "this user" (``TokenUser`` and ``TokenOwner``); Windows only."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "SIDs exist only on Windows")
    return frozenset({_token_sid(TOKEN_USER_CLASS), _token_sid(TOKEN_OWNER_CLASS)})


class ConfinedRoot:
    """Windows (Codex 4.3.0 W1 r3-r4): THE root of an operation, opened once, before any inventory, by a handle that
    does not follow a reparse point and is held open without ``FILE_SHARE_DELETE`` (the root cannot be renamed,
    replaced or deleted while held), with its final path frozen in ``final``. It is handed down to every
    ``read_confined`` and never recomputed. A context manager; ``close`` releases the handle."""

    def __init__(self, handle, final: str, path):
        self._handle, self.final, self.path = handle, final, path

    def close(self) -> None:
        if self._handle is not None:
            handle, self._handle = self._handle, None
            _CloseHandle(handle)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def final_path_within(final: str, root: str, *, strict: bool) -> bool:
    """Is the final path ``final`` the root's own path (``strict`` false only) or below it at a component boundary?
    Pure. Both sides come from ``GetFinalPathNameByHandleW`` of handles (same normalization, same stored case, same
    ``\\\\?\\`` or ``\\\\?\\UNC\\`` prefix), so the comparison is exact: another case or another prefix is another
    spelling, refused. A volume root keeps its separator (``\\\\?\\C:\\``)."""
    if not final or not root:
        return False
    base = root if root.endswith("\\") else root + "\\"
    if final.rstrip("\\") == root.rstrip("\\"):
        return not strict
    return final.startswith(base)


def confined_root(path, *, within=None) -> ConfinedRoot:
    """Windows only: open and validate THE root (``ConfinedRoot``) of a walk and its reads, before any inventory: no
    reparse point, a directory, and with ``within`` (final paths of the allowed perimeter, ``directory_final_path``),
    a final path that is one of them or below one; otherwise ``OSError`` and the handle is closed."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "confined reads exist only on Windows")
    return _confined_root_windows(path, within)


def directory_final_path(path) -> str:
    """Windows only: the real final path of the directory ``path`` (followed: a perimeter such as HOME may itself be
    reached through a link), for the ``within`` of ``confined_root``."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "final paths exist only on Windows")
    return _directory_final_path_windows(path)


def read_confined(path, root, *, max_bytes=None) -> bytes:
    """Windows only (Codex 4.3.0 W1 r3), the read of a file by construction confined to ``root`` (``confined_root``):
    the file is opened without following a reparse point, and THAT handle must be a disk file, no reparse point, no
    directory, whose final path is strictly below ``root`` (a ``ConfinedRoot``, or its frozen final path); the bytes are then read from that very handle, never
    by reopening the path. An intermediate directory replaced by a junction, or the file by a link, after an
    inventory makes the final path leave ``root`` (or the handle a reparse point): ``OSError``, nothing read,
    whatever the race. With a ``ConfinedRoot``, the root's final path is read again on its held handle (4.3.0 W3 r2)
    and must be the one frozen at opening. ``max_bytes``: at most ``max_bytes + 1`` bytes are read (the caller sees the
    excess)."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "confined reads exist only on Windows")
    if isinstance(root, ConfinedRoot):
        # 4.3.0 W3 r2: the root's final path is read again on ITS held handle, never taken from the path; a root
        # that is closed, or whose final path changed since it was opened, refuses (nothing read).
        if root._handle is None:
            raise OSError(errno.EBADF, "the confined root is closed", str(path))
        current = _final_path(root._handle)
        if current != root.final:
            raise OSError(errno.EXDEV, f"the confined root moved ({root.final} -> {current})", str(path))
        root = current
    fd = _open_confined_windows(path, root)
    try:
        blocks, size = [], 0
        while max_bytes is None or size <= max_bytes:
            block = os.read(fd, 1 << 16 if max_bytes is None else min(1 << 16, max_bytes + 1 - size))
            if not block:
                break
            blocks.append(block)
            size += len(block)
        return b"".join(blocks)
    finally:
        os.close(fd)


def final_path(fd) -> str:
    """Windows only, for tests and diagnostics: the final path of an open descriptor."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "final paths exist only on Windows")
    return _final_path(msvcrt.get_osfhandle(fd))


def directory_guard(*, path, next_exists=True) -> dict:
    """Windows only: ``directory_rights`` of the directory ``path``, read by handle without following a reparse
    point (an unreadable descriptor raises ``OSError``)."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "security descriptors exist only on Windows")
    security = _security(path=path)
    return directory_rights(security.owner, security.aces, mine=owner_sids(), next_exists=next_exists)


def security_of(*, fd=None, path=None) -> dict:
    """Windows only, for tests and diagnostics: owner, protection and ACEs ``(type, flags, mask, sid)``."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "security descriptors exist only on Windows")
    security = _security(fd=fd, path=path)
    return {"owner": security.owner, "protected": security.protected, "aces": security.aces}


# ------------------------------------------------------- 4.3.0 W3 r1 (B2): the machines of Windows, read natively
# IMAGE_FILE_MACHINE_* (winnt.h). ``IsWow64Process2`` gives the machine of THIS process when it runs under WOW64
# (``IMAGE_FILE_MACHINE_UNKNOWN`` otherwise, an x64 process emulated on ARM64 included) and the NATIVE machine of the
# system. Neither depends on the environment (``platform.machine()`` of CPython 3.11 on Windows reads
# ``PROCESSOR_ARCHITECTURE``: absent, it answers nothing; forged, it answers the forgery).
IMAGE_FILE_MACHINE_UNKNOWN, IMAGE_FILE_MACHINE_I386 = 0x0000, 0x014C
IMAGE_FILE_MACHINE_AMD64, IMAGE_FILE_MACHINE_ARM64 = 0x8664, 0xAA64


class ResumeRefused(Exception):
    """``JobChild``: ``may_resume`` said no just before ``ResumeThread``; the suspended child was terminated without
    ever running, its job closed (W4 r4)."""


RESUME_WAIT_STEP = 0.5          # E6: the caller's wait for the resumption section, signals served at this pace
_resume_section_hook = None     # TEST SEAM ONLY (None in the product): called inside the section, after a positive
                                # predicate and before the native resumption


def resume_guarded(resume, may_resume, lock=None, *, step=RESUME_WAIT_STEP):
    """W4 r5 (Codex): ``may_resume()`` and ``resume()`` (the native ``ResumeThread``) as ONE indivisible section with
    respect to an interruption recorded under the same ``lock``.

    Python runs signal handlers in the MAIN thread only, between bytecodes: run in the main thread, a handler could
    record Ctrl+C between a positive predicate and the native call. So the section runs in a short auxiliary thread,
    holding ``lock``; the main thread waits for it by ``join(step)`` (at most 0.5 s), where its handler can run. The
    handler records the interruption holding the same ``lock`` (``quickstart._foreground_defer_interrupts``): either it
    records BEFORE the section (predicate false: never resumed, ``ResumeRefused``), or it is ordered AFTER the
    resumption (the caller's normal path: job terminated, end confirmed). Bound: the section holds nothing but a
    predicate (a dictionary read) and ONE non-blocking native call; no I/O and no wait, so a handler waiting for the
    lock waits only for that. Returns ``resume()``'s value; re-raises its exception (raised in the worker, with the
    error read there).

    W4 r6: the lock is an ``RLock``. A second signal handled while the first handler holds it runs in the SAME main
    thread and re-enters (a plain ``Lock`` would wait for its own suspended holder: a permanent deadlock). That is
    enough: besides the main thread's nested handlers, the only other holder is this worker, whose section is
    bounded as above."""
    import threading
    lock = lock if lock is not None else threading.RLock()
    box = {}

    def section():
        try:
            with lock:
                if not may_resume():
                    box['refused'] = True
                    return
                hook = _resume_section_hook
                if hook is not None:
                    hook()
                box['value'] = resume()
        except BaseException as exc:          # noqa: BLE001 - handed to the caller
            box['error'] = exc
    worker = threading.Thread(target=section, name='memory-os-resume', daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(step)
    finally:
        while worker.is_alive():              # an exception of the wait never closes the handles under the section
            worker.join(step)
    if 'error' in box:
        raise box['error']
    if box.get('refused'):
        raise ResumeRefused("the child was not resumed: refused just before its first instruction")
    return box['value']


class JobChild:
    """Windows only (4.3.0, W4 r2; rule 4, decision of Claude): ONE child started inside a Job Object of its own, by
    construction (``_spawn_in_job_windows``: job with KILL_ON_JOB_CLOSE, child created suspended, assigned, then
    resumed). Every process the child starts (a venv launcher's interpreter, the server) is in the job: the stop is
    read on the job (``active_processes``, ``QueryInformationJobObject``), never by enumerating processes; the job
    can be terminated as a whole (``terminate_job``); ``close`` closes the job handle, which kills whatever is left.
    ``pid``, ``poll``, ``wait(timeout)`` (``subprocess.TimeoutExpired``) and ``returncode`` are those of the child."""

    def __init__(self, argv, env, *, stderr_fd, creationflags=0, cwd=None, stdout_fd=None, may_resume=None,
                 resume_lock=None, command_line=None):
        if not WINDOWS:
            raise OSError(errno.ENOSYS, "Job Objects exist only on Windows")
        # W5: ``command_line`` (a str) is the exact Windows command line, given instead of ``argv``: a batch file is
        # run by ``"cmd.exe" /d /s /c "<line>"``, which ``list2cmdline`` cannot express (ops/winproc.py).
        self._job, self._process, self.pid = _spawn_in_job_windows(argv, env, cwd, stderr_fd, creationflags,
                                                                   stdout_fd, may_resume, resume_lock, command_line)
        self.returncode = None

    def poll(self):
        if self.returncode is None and self._process is not None and _process_wait_windows(self._process, 0):
            self.returncode = _process_exit_code_windows(self._process)
        return self.returncode

    def wait(self, timeout=None):
        if self.poll() is None:
            if timeout is None or not _process_wait_windows(self._process, timeout):
                import subprocess
                raise subprocess.TimeoutExpired("job child", timeout)
        return self.poll()

    def active_processes(self) -> int:
        return _job_active_windows(self._job)

    def terminate_job(self, code: int = 1) -> None:
        _job_terminate_windows(self._job, code)

    def contains(self, process: "ProcessHandle") -> bool:
        return _in_job_windows(process._handle, self._job)

    def close(self) -> None:
        """Both handles are closed whatever happens (Codex W4 r3: a failing ``poll`` never skips a close)."""
        try:
            if self._process is not None:
                try:
                    self.poll()
                finally:
                    process, self._process = self._process, None
                    _CloseHandle(process)
        finally:
            if self._job is not None:
                job, self._job = self._job, None
                _CloseHandle(job)          # KILL_ON_JOB_CLOSE: nothing of the job outlives this handle


def process_in_any_job() -> bool:
    """Windows only (W4 r2, measured): whether THIS process already belongs to a Job Object (nested jobs are allowed
    since Windows 8; a refusal to nest is then said by the failed assignment)."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "Job Objects exist only on Windows")
    return _in_job_windows(_GetCurrentProcess(), None)


class ProcessHandle:
    """Windows only (4.3.0, W4; Codex W4 r1, point 3): ONE process held by its handle (``OpenProcess``), for the life
    of this object. Everything is read ON the handle when it is opened: ``pid`` (``GetProcessId``), ``parent``
    (``NtQueryInformationProcess``, ``InheritedFromUniqueProcessId``) and ``created`` (``GetProcessTimes``, 100 ns
    FILETIME units). While the handle is open the PID cannot be given to another process, so the facts never mix two
    processes, and ``terminate`` (``TerminateProcess``) and ``wait`` act on that very process, never on a PID that may
    have been reused. ``OSError`` when the process cannot be opened or queried."""

    def __init__(self, pid: int):
        if not WINDOWS:
            raise OSError(errno.ENOSYS, "processes are held by handle on Windows only")
        self._handle, self.pid, self.parent, self.created = _process_open_windows(int(pid))

    def wait(self, timeout: float = 0.0) -> bool:
        """True once the process has exited (``WaitForSingleObject`` on the handle, at most ``timeout`` seconds)."""
        return _process_wait_windows(self._handle, timeout)

    def exit_code(self):
        """The exit code once the process has exited, else None (the wait decides, never STILL_ACTIVE)."""
        return _process_exit_code_windows(self._handle) if self.wait(0) else None

    def terminate(self, code: int = 1) -> None:
        _process_terminate_windows(self._handle, code)

    def close(self) -> None:
        if self._handle is not None:
            _CloseHandle(self._handle)
            self._handle = None


def process_machines() -> tuple:
    """Windows only: ``(process_machine, native_machine)`` of ``IsWow64Process2(GetCurrentProcess())``. ``OSError``
    when the function is not exported or fails: the caller refuses (``windows_architecture_unattested``)."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "IsWow64Process2 exists only on Windows")
    return _process_machines_windows()


# ------------------------------------------- 4.4.0 (Lot 4, correction codex-r1, R2 (b)): a file of an opened directory
def open_at(directory_fd, name, flags, mode=0o777):
    """POSIX: ``os.open(name, flags, mode, dir_fd=directory_fd)``, the entry ``name`` of the directory opened as
    ``directory_fd``, never reached through a path that another account could swap (``export_md`` creates its
    temporary file and opens the previous export so). Windows: ``OSError(ENOTSUP)``, ``dir_fd`` does not exist there
    (the callers keep their path-based branch)."""
    if WINDOWS:
        raise OSError(errno.ENOTSUP, "open relative to a directory descriptor exists only on POSIX")
    return os.open(name, flags, mode, dir_fd=directory_fd)


def open_confined(path) -> int:
    """Open the regular file ``path`` for reading, refusing a link at ANY level, whatever the race: POSIX opens each
    folder by the descriptor of the one above it (``O_NOFOLLOW``), so a folder replaced by a link after it was verified
    is never entered; Windows opens the file without following a reparse point and the final path of THAT handle must be
    ``path``. ``path`` is a real path (``realpath``). Never blocks on a pipe. ``OSError`` otherwise."""
    path = os.fspath(path)
    if WINDOWS:
        fd = open(path, os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        final = final_path(fd)
        for prefix, plain in (("\\\\?\\UNC\\", "\\\\"), ("\\\\?\\", "")):
            if final.startswith(prefix):
                final = plain + final[len(prefix):]
                break
        if final != path:
            os.close(fd)
            raise OSError(errno.EXDEV, "the file is no longer where it was verified", path)
        return fd
    if not os.path.isabs(path) or os.path.normpath(path) != path:
        raise OSError(errno.EINVAL, "a real, absolute path is required", path)
    *folders, name = path.strip("/").split("/")
    inner = O_SEARCH | os.O_DIRECTORY | O_NOFOLLOW | os.O_CLOEXEC
    folder = os.open("/", O_SEARCH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in folders:
            below = open_at(folder, part, inner)
            os.close(folder)
            folder = below
        return open_at(folder, name, os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK | os.O_CLOEXEC)
    finally:
        os.close(folder)
