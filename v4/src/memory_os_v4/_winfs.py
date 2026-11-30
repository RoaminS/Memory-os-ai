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
  4.2.0: FAT, exFAT, ReFS and network shares are refused for secrets and the store).
- ``is_private``: the equivalent of ``mode == 0o600/0o700 and st_uid == geteuid()``, read through the descriptor
  (``GetSecurityInfo``): owner = current user, DACL protected, exactly one ACE that allows full access to the current
  user (directories: inherited by files and sub-directories, ``OICI``), on local NTFS.
- ``is_owned``: the equivalent of ``st_uid == geteuid()``: the owner is the current user or the default owner of the
  objects this process creates (``TokenOwner``: ``Administrators`` for an elevated administrator).
- ``writable_by_others``: the equivalent of ``mode & 0o022``: an ACE allows a write to a principal other than the
  current user, ``SYSTEM`` or ``Administrators`` (the Windows ``root``; declared limit: administrators keep the
  ownership take-over).
- ``lock``/``unlock``: ``LockFileEx`` on byte 0, never blocking (exclusive or shared), ``UnlockFileEx``.
- ``replace``: ``os.replace``; a target held open by another process (winerror 5 or 32, E3) is retried 10 times at
  50 ms, then ``FileBusyError`` (``file_busy``) naming the path. Never delete-then-rename (D8).
- ``sync_dir``: no effect (a directory cannot be flushed on Windows; declared limit D23).

Identity: ``os.fstat`` of a descriptor (``st_dev`` = volume serial, ``st_ino`` = file index, ``st_nlink``) on both
systems. The identity dictionaries of the product keep their POSIX keys ``mode``/``uid``; on Windows
``owner_fields`` gives ``acl`` (``"private"`` or ``"other"``) and ``owner`` (the owner's SID) instead.
"""
from __future__ import annotations

import errno
import os
import stat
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

# Windows principals that play root's part: SYSTEM, Administrators, TrustedInstaller (owner of system directories).
SYSTEM_OWNER_SIDS = frozenset({"S-1-5-18", "S-1-5-32-544",
                               "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"})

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


def replace(source, target) -> None:
    """``os.replace`` (POSIX). Windows: bounded retries while another process holds a file, then ``file_busy``."""
    if not WINDOWS:
        os.replace(source, target)
        return
    for attempt in range(REPLACE_ATTEMPTS + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in _BUSY_WINERRORS or os.path.isdir(target):
                raise
            if attempt == REPLACE_ATTEMPTS:
                raise FileBusyError(target) from exc
            time.sleep(REPLACE_DELAY)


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
    """Non-blocking lock of the whole file (POSIX ``flock``) or of byte 0 (Windows ``LockFileEx``). A lock held
    elsewhere raises ``BlockingIOError`` on both systems."""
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


# -------------------------------------------------------------------------------------------------- Windows branch
if WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)

    GENERIC_READ, GENERIC_WRITE = 0x8000_0000, 0x4000_0000
    READ_CONTROL, FILE_READ_ATTRIBUTES = 0x0002_0000, 0x0080
    FILE_SHARE_READ, FILE_SHARE_WRITE, FILE_SHARE_DELETE = 1, 2, 4
    CREATE_NEW, CREATE_ALWAYS, OPEN_EXISTING, OPEN_ALWAYS, TRUNCATE_EXISTING = 1, 2, 3, 4, 5
    FILE_ATTRIBUTE_DIRECTORY, FILE_ATTRIBUTE_NORMAL, FILE_ATTRIBUTE_REPARSE_POINT = 0x10, 0x80, 0x400
    FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT = 0x0200_0000, 0x0020_0000
    FILE_TYPE_DISK = 1
    ERROR_ALREADY_EXISTS, ERROR_LOCK_VIOLATION = 183, 33
    FILE_ALL_ACCESS = 0x001F_01FF
    LOCKFILE_FAIL_IMMEDIATELY, LOCKFILE_EXCLUSIVE_LOCK = 1, 2
    SE_FILE_OBJECT = 1
    OWNER_SECURITY_INFORMATION, DACL_SECURITY_INFORMATION = 1, 4
    SE_DACL_PROTECTED = 0x1000
    ACCESS_ALLOWED_ACE_TYPE = 0
    OBJECT_INHERIT_ACE, CONTAINER_INHERIT_ACE, INHERIT_ONLY_ACE = 0x1, 0x2, 0x8
    TOKEN_QUERY, TOKEN_USER_CLASS, TOKEN_OWNER_CLASS = 0x8, 1, 4
    FILE_REMOTE_PROTOCOL_INFO_CLASS = 13
    SDDL_REVISION_1 = 1
    # Rights that change a file, its attributes, its ACL or its owner (generic ones included).
    WRITE_RIGHTS = (0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x0001_0000 | 0x0004_0000 | 0x0008_0000
                    | 0x4000_0000 | 0x1000_0000)
    SYSTEM_SID, ADMINISTRATORS_SID = "S-1-5-18", "S-1-5-32-544"
    OWNER_RIGHTS_SID = "S-1-3-4"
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

    class ACE_HEADER(ctypes.Structure):
        _fields_ = [("AceType", ctypes.c_ubyte), ("AceFlags", ctypes.c_ubyte), ("AceSize", wintypes.WORD)]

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
    _GetAce = _fn(_adv, "GetAce", wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))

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

        def writable_by_others(self) -> bool:
            if self.aces is None:                               # NULL DACL: everyone has every right
                return True
            trusted = {*owner_sids(), SYSTEM_SID, ADMINISTRATORS_SID}
            # OWNER RIGHTS (S-1-3-4) grants its rights to the object's OWNER: when that owner is this user (or its
            # TokenOwner), it is not another user. CPython 3.11.10+ puts it in the DACL that os.mkdir(path, 0o700)
            # creates on Windows (CVE-2024-4030), e.g. pytest's pytest-of-<user> and everything below it inherit it.
            if self.owner in owner_sids():
                trusted.add(OWNER_RIGHTS_SID)
            return any(kind == ACCESS_ALLOWED_ACE_TYPE and not flags & INHERIT_ONLY_ACE and mask & WRITE_RIGHTS
                       and sid not in trusted for kind, flags, mask, sid in self.aces)

    def _read_security(handle) -> _Security:
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        code = _GetSecurityInfo(handle, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                                ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if code:
            raise _error(code)
        try:
            control, revision = wintypes.WORD(), wintypes.DWORD()
            _check(_GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)))
            aces = None
            if dacl.value:
                aces = []
                for index in range(ACL.from_address(dacl.value).AceCount):
                    ace = ctypes.c_void_p()
                    _check(_GetAce(dacl, index, ctypes.byref(ace)))
                    header = ACE_HEADER.from_address(ace.value)
                    if header.AceType == ACCESS_ALLOWED_ACE_TYPE or header.AceType == 1:   # allowed / denied
                        mask = wintypes.DWORD.from_address(ace.value + 4).value
                        aces.append((header.AceType, header.AceFlags, mask, _sid_string(ace.value + 8)))
                    else:                                   # object or callback ACE: never part of a private DACL
                        aces.append((header.AceType, header.AceFlags, 0, None))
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
        unc = 0 < size < len(final) and final.value.upper().startswith("\\\\?\\UNC\\")
        return {"filesystem": name.value, "remote": remote or unc}

    def require_local_ntfs(*, handle, path=None) -> None:
        volume = volume_of(handle)
        if volume["remote"] or volume["filesystem"] != "NTFS":
            raise UnsupportedVolumeError(path if path is not None else "<handle>",
                                         ("a network share" if volume["remote"] else volume["filesystem"] or "?"))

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
            disposition = CREATE_NEW if exclusive else CREATE_ALWAYS if truncate else OPEN_ALWAYS
        else:
            disposition = TRUNCATE_EXISTING if truncate else OPEN_EXISTING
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
            if created and not _read_security(handle).private(directory=False):
                raise PermissionError(errno.EACCES, "the private DACL was not applied at creation", str(path))
            return msvcrt.open_osfhandle(handle, O_BINARY | O_NOINHERIT | (flags & os.O_APPEND))
        except BaseException:
            _CloseHandle(handle)
            raise

    def _mkdir_windows(path):
        _require_parent_ntfs(path)
        descriptor = _Descriptor(_sddl(current_sid(), True))
        try:
            _check(_CreateDirectoryW(os.fspath(path), ctypes.byref(descriptor.attributes)), path)
        finally:
            descriptor.close()

    def _overlapped() -> OVERLAPPED:
        return OVERLAPPED(0, 0, 0, 0, None)                 # byte 0

    def _lock_windows(fd, shared):
        flags = LOCKFILE_FAIL_IMMEDIATELY | (0 if shared else LOCKFILE_EXCLUSIVE_LOCK)
        overlapped = _overlapped()
        if not _LockFileEx(msvcrt.get_osfhandle(fd), flags, 0, 1, 0, ctypes.byref(overlapped)):
            code = ctypes.get_last_error()
            if code == ERROR_LOCK_VIOLATION:
                raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable (lock held elsewhere)")
            raise _error(code)

    def _unlock_windows(fd):
        overlapped = _overlapped()
        _check(_UnlockFileEx(msvcrt.get_osfhandle(fd), 0, 1, 0, ctypes.byref(overlapped)))

    def _free_bytes_windows(path):
        available = ctypes.c_ulonglong()
        _check(_GetDiskFreeSpaceExW(os.fspath(path), ctypes.byref(available), None, None), path)
        return available.value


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


def security_of(*, fd=None, path=None) -> dict:
    """Windows only, for tests and diagnostics: owner, protection and ACEs ``(type, flags, mask, sid)``."""
    if not WINDOWS:
        raise OSError(errno.ENOSYS, "security descriptors exist only on Windows")
    security = _security(fd=fd, path=path)
    return {"owner": security.owner, "protected": security.protected, "aces": security.aces}
