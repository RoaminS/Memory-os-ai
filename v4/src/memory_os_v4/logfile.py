"""4.4.0, I9 (D16; Lot 2 arbitrages R1-R6): the log of the server, written safely, and the shared HTTP server's own
log file, rotated by size INSIDE the process.

Everywhere (stdio, http, selfcheck; arbitrage R3): ``configure`` gives the root logger ONE handler on standard error
with ``SafeFormatter`` and ``LevelGate``. The records of ``memory_os_v4*`` keep their message (already reduced to
declared fields, types and frames by :mod:`memory_os_v4.logsafe`, D7) and pass at ``MEMORY_V4_LOG_LEVEL`` (default
``WARNING``); every other logger needs ``WARNING`` at least, and its message is replaced by ``(message withheld)``
without ever being formatted (``mcp`` logs the whole JSON-RPC payload in DEBUG, ``lowlevel/server.py:682``), except
``uvicorn.error`` (bind and ASGI errors). An exception is rendered as its type chain and frames only
(``logsafe.exception_summary``). Under pytest, or wherever the root logger already has handlers that are not ours,
``configure`` changes NOTHING (``logging.basicConfig``'s rule: no handler, no level), so a test never leaves a level or
a handler behind.

HTTP only, and only once the port is bound (``LogSetup.after_bind``, called by the server right after uvicorn's bind;
arbitrage R2): the records go to ``<MEMORY_V4_OPS_DIR>/logs/server.log`` (or ``MEMORY_V4_LOG_FILE``, ``-`` for standard
error), rotated by size into ``server.log.1`` .. ``server.log.N`` (``MEMORY_V4_LOG_MAX_BYTES``, default 10 MiB, and
``MEMORY_V4_LOG_BACKUPS``, default 5; R1). Before the bind everything stays on standard error: a server that cannot
bind creates no file and its error reaches the service's ``server.err``. Standard error then keeps one JSON line
(``{"log": "file", ...}`` or ``{"log": "stderr", "code": ...}``), the rare notices of this module, and what Python
prints itself (uncaught exceptions, warnings); a mirror of WARNING and above stays there only on a terminal.

- The directory must be a real directory (no link, no reparse point) of this user that nobody else may write (R5:
  POSIX owner and mode, Windows owner and existing DACL); it is created private when absent.
- The file and its lock are private (``0600``, ``fchmod`` at creation against any umask; Windows: the private DACL of
  ``_winfs.open``), regular, one link, opened without following a link; an existing file is never ``chmod``-ed.
- ONE writer: an exclusive lock on ``server.log.lock`` (``_winfs.lock``); a second server on the same file keeps its
  log on standard error (``log_file_in_use``) and never rotates the other's file. The file is never the one standard
  error already is (``log_file_is_stderr``: a file a service manager holds is never rotated).
- Rotation: ``_winfs.replace`` only (D8: never delete-then-rename; on Windows bounded retries, then ``file_busy``),
  our handle closed first; the live file moves first (to ``server.log.0``), the archives only after it. A rotation
  that fails is DEFERRED (one notice per episode) with no archive moved, tried again after
  ``max(max_bytes // 8, 64 KiB)`` more bytes of records; beyond ``2 x max_bytes`` the records are dropped and counted,
  and the count is written once a rotation succeeds, or at ``close``: the disk stays bounded.
- A log problem never stops the server (fallback to standard error with a code); an invalid ``MEMORY_V4_LOG_*`` value
  refuses the start (as an invalid ``MEMORY_V4_LOG_LEVEL`` always did), and the sizes are validated in file mode only.
- 4.5.0 (Lot 4): ``MEMORY_V4_LOG_FORMAT=json`` (default ``text``, unchanged) writes each record as ONE line of JSON
  (``JsonFormatter``), under exactly the same rules: same gate, same withheld messages, same file, lock and rotation.
  It adds what ``telemetry`` knows of the call: the request identifier made by the server, the tool, the declared client.
- The old, never rotated, ``server.err`` (or ``<MEMORY_V4_DIR>/server.log`` of ``setup``) is never touched (R4).
"""
from __future__ import annotations

import errno
import json
import logging
import logging.handlers
import os
from pathlib import Path
import re
import stat
import sys
import time

from . import _winfs, telemetry
from .logsafe import exception_summary
from .ops.diagnostics import OTHER, exception_label

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_BACKUPS = 5
MAX_BYTES_BOUNDS = (64 * 1024, 1024 * 1024 * 1024)
BACKUPS_BOUNDS = (1, 20)
HARD_CAP_FACTOR = 2                      # beyond this many max_bytes while the rotation is blocked: records dropped
RETRY_MIN_BYTES = 64 * 1024              # a deferred rotation is tried again after max(max_bytes // 8, this) bytes
LOG_NAME = "server.log"
LOCK_SUFFIX = ".lock"                    # server.log.lock
STAGING_SUFFIX = ".0"                    # server.log.0: the live file, renamed first by a rotation
OWN_PREFIX = "memory_os_v4"
MESSAGE_KEPT = frozenset({"uvicorn.error"})
THIRD_PARTY_FLOOR = logging.WARNING
WITHHELD = "(message withheld)"
FORMAT = "%(asctime)s %(levelname)s %(name)s pid=%(process)d: %(message)s"

LEVEL_ENV = "MEMORY_V4_LOG_LEVEL"
FILE_ENV = "MEMORY_V4_LOG_FILE"
MAX_BYTES_ENV = "MEMORY_V4_LOG_MAX_BYTES"
BACKUPS_ENV = "MEMORY_V4_LOG_BACKUPS"
FORMAT_ENV = "MEMORY_V4_LOG_FORMAT"
FORMATS = ("text", "json")
STDERR_VALUE = "-"
# The variables ``memory-os-admin serve`` hands to the server (arbitrage R5: a declared exception to its rule that
# drops every inherited MEMORY_V4_* variable). None of them is secret.
ENV_NAMES = (LEVEL_ENV, FILE_ENV, MAX_BYTES_ENV, BACKUPS_ENV, FORMAT_ENV)
_MARK = "_memory_os"                     # our handlers: replaced by a new ``configure``, never a foreign one
_DIGITS = re.compile(r"[0-9]{1,12}")


class LogFileUnavailable(OSError):
    """The log file cannot be used safely; ``code``: ``log_dir_unsafe``, ``log_file_unsafe``, ``log_file_in_use``,
    ``log_file_is_stderr`` or ``log_file_unavailable``; ``error``: the listed class name of the cause, if any. The
    message is the code alone: never a path nor a value."""

    def __init__(self, code: str, cause: BaseException | None = None):
        super().__init__(code)
        self.code = code
        self.error = exception_label(cause) if cause is not None else None


# ------------------------------------------------------------------------------------------------ resolution (R1)
def parse_level(value) -> int:
    """``MEMORY_V4_LOG_LEVEL``: a level NAME of ``logging`` (case as written, as ``basicConfig`` accepted it); anything
    else is a ValueError naming the variable, never the value."""
    levels = logging.getLevelNamesMapping()
    if not isinstance(value, str) or value not in levels:
        raise ValueError(f"{LEVEL_ENV} must be a logging level name (CRITICAL, ERROR, WARNING, INFO, DEBUG or NOTSET)")
    return levels[value]


def parse_format(value) -> str:
    if value not in FORMATS:
        raise ValueError(f"{FORMAT_ENV} must be one of {', '.join(FORMATS)}")
    return value


def _bounded(environ, name: str, default: int, bounds: tuple) -> int:
    raw = environ.get(name)
    if raw is None:
        return default
    low, high = bounds
    if not isinstance(raw, str) or not _DIGITS.fullmatch(raw) or not low <= int(raw) <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return int(raw)


def resolve(transport: str, environ) -> dict:
    """Where the log of a server of ``transport`` goes: ``{"target", "reason", "max_bytes", "backups"}``.

    ``target`` is None (standard error) for stdio and selfcheck (one process per client: no single writer; the file
    variables are then ignored, never validated), for ``MEMORY_V4_LOG_FILE=-`` and for an HTTP server without
    ``MEMORY_V4_OPS_DIR`` (no path is guessed under HOME). An explicit ``MEMORY_V4_LOG_FILE`` must be absolute and free
    of control characters. The sizes are validated only when there is a file (a drill server started with ``-``
    never fails on an inherited value). Invalid: ValueError naming the variable and its bounds, never the value."""
    defaults = {"max_bytes": DEFAULT_MAX_BYTES, "backups": DEFAULT_BACKUPS}
    if transport != "http":
        return {"target": None, "reason": "transport", **defaults}
    value = environ.get(FILE_ENV)
    if value == STDERR_VALUE:
        return {"target": None, "reason": "stderr_requested", **defaults}
    if value is not None:
        if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value) \
                or not Path(value).is_absolute():
            raise ValueError(f"{FILE_ENV} must be an absolute path without control characters, or '-' for "
                             "standard error")
        target = Path(value)
    else:
        ops_dir = environ.get("MEMORY_V4_OPS_DIR")
        if not ops_dir:
            return {"target": None, "reason": "no_ops_dir", **defaults}
        target = Path(os.path.expanduser(ops_dir)) / "logs" / LOG_NAME
        if not target.is_absolute():
            return {"target": None, "reason": "ops_dir_not_absolute", **defaults}
    return {"target": target, "reason": None,
            "max_bytes": _bounded(environ, MAX_BYTES_ENV, DEFAULT_MAX_BYTES, MAX_BYTES_BOUNDS),
            "backups": _bounded(environ, BACKUPS_ENV, DEFAULT_BACKUPS, BACKUPS_BOUNDS)}


# ----------------------------------------------------------------------------------------- formatter and gate (R3)
def own(name: str) -> bool:
    return name == OWN_PREFIX or name.startswith(OWN_PREFIX + ".")


class SafeFormatter(logging.Formatter):
    """``<UTC time>Z LEVEL logger pid=N: message``. The message of a record of ``memory_os_v4*`` or of
    ``MESSAGE_KEPT`` is kept; any other is ``(message withheld)`` and its ``getMessage`` is never called. An exception
    is its type chain and frames (``logsafe.exception_summary``), never its message; the record is never changed
    (another handler's cached ``exc_text`` is ignored)."""

    converter = time.gmtime

    def __init__(self):
        super().__init__(FORMAT)

    def formatTime(self, record, datefmt=None):  # noqa: N802 - logging's own name
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z"

    def formatException(self, ei):  # noqa: N802 - logging's own name
        return exception_summary(ei[1]).rstrip("\n")

    def format(self, record):
        message = record.getMessage() if own(record.name) or record.name in MESSAGE_KEPT else WITHHELD
        text = (f"{self.formatTime(record)} {record.levelname} {record.name} pid={record.process}: {message}")
        if record.exc_info and record.exc_info[1] is not None:
            text += "\n" + self.formatException(record.exc_info)
        if record.stack_info:
            text += "\n" + self.formatStack(record.stack_info)
        return text


class JsonFormatter(SafeFormatter):
    """4.5.0 (Lot 4): ``SafeFormatter``'s record as one JSON object on one line (ASCII: a line break or a separator in a
    message is escaped). ``message`` follows the same rule; ``exception`` is the list of its type and frame lines; the
    other keys come from ``telemetry.current`` (closed lists, and an identifier made by the server) and from the
    ``memory_os`` fields that this package alone gives to its own records (``server.dispatch``)."""

    def format(self, record):
        kept = own(record.name) or record.name in MESSAGE_KEPT
        entry = {"time": self.formatTime(record), "level": record.levelname, "logger": record.name,
                 "pid": record.process, "message": record.getMessage() if kept else WITHHELD, **telemetry.current()}
        if own(record.name):
            entry.update(getattr(record, "memory_os", None) or {})
        if record.exc_info and record.exc_info[1] is not None:
            entry["exception"] = self.formatException(record.exc_info).split("\n")
        if record.stack_info:
            entry["stack"] = self.formatStack(record.stack_info).split("\n")
        return json.dumps(entry)


class LevelGate(logging.Filter):
    """``memory_os_v4*`` at the root's level; any other logger at ``WARNING`` at least, whatever
    ``MEMORY_V4_LOG_LEVEL`` says (a third-party DEBUG record never reaches a handler)."""

    def filter(self, record):
        return own(record.name) or record.levelno >= THIRD_PARTY_FLOOR


def _current_label() -> str:
    """The listed class name of the exception being handled (``diagnostics.exception_label``), else ``other``."""
    exc = sys.exc_info()[1]
    return exception_label(exc) if exc is not None else OTHER


def _notice(stream, payload: dict) -> None:
    """One JSON line on standard error (``stream``, or ``sys.stderr`` at the time of the call); never raises."""
    try:
        print(json.dumps(payload, sort_keys=True), file=stream if stream is not None else sys.stderr, flush=True)
    except Exception:  # noqa: BLE001, S110 - a closed or broken standard error: nothing else to tell
        pass


class _ConsoleHandler(logging.StreamHandler):
    """The standard error handler: on a failure, one fixed JSON line per episode, never ``record.msg`` nor
    ``record.args`` (the standard ``handleError`` prints both)."""

    def __init__(self, stream, formatter=None):
        super().__init__(stream)
        self._failing = False
        setattr(self, _MARK, True)
        self.setFormatter(formatter or SafeFormatter())
        self.addFilter(LevelGate())

    def emit(self, record):
        try:
            self.stream.write(self.format(record) + self.terminator)
            self.flush()
            self._failing = False
        except RecursionError:
            raise
        except Exception:  # noqa: BLE001 - logging's contract: a log failure never reaches the caller
            self.handleError(record)

    def handleError(self, record):  # noqa: N802 - logging's own name
        if not self._failing:
            self._failing = True
            _notice(self.stream, {"log": "write_failed", "code": _current_label()})


# ------------------------------------------------------------------------------------------ files and lock (R1, R5)
def check_directory(directory) -> None:
    """The directory of the log: created private when absent (``_winfs.makedirs_private``); then refused
    (``log_dir_unsafe``) when it is a link or a reparse point, not a directory, not owned by this user, or writable by
    someone else (POSIX: group/other write bits; Windows: an ACE of the existing DACL). An error reading or creating
    it: ``log_file_unavailable`` (``UnsupportedVolumeError`` is raised as is)."""
    directory = Path(directory)
    try:
        if not os.path.lexists(directory):
            _winfs.makedirs_private(directory)
        info = os.lstat(directory)
    except _winfs.UnsupportedVolumeError:
        raise
    except OSError as exc:
        raise LogFileUnavailable("log_file_unavailable", exc) from None
    if _winfs.is_reparse(info) or not stat.S_ISDIR(info.st_mode) \
            or not _winfs.is_owned(info, path=directory, effective=False) \
            or _winfs.writable_by_others(info, path=directory):
        raise LogFileUnavailable("log_dir_unsafe")


def _open_private(path, flags: int) -> int:
    """A descriptor of the private regular file ``path`` (created ``0600`` when absent, ``O_EXCL``; POSIX ``fchmod``
    against the umask; Windows: the private DACL at creation), never following a link, checked ON THE DESCRIPTOR:
    regular, one link, private to this user; else ``log_file_unsafe`` and nothing changed (an existing file is never
    ``chmod``-ed)."""
    path = os.fspath(path)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        info = None
    except OSError as exc:
        raise LogFileUnavailable("log_file_unavailable", exc) from None
    if info is not None and (_winfs.is_reparse(info) or not stat.S_ISREG(info.st_mode)):
        raise LogFileUnavailable("log_file_unsafe")
    created = False
    try:
        if info is None:
            try:
                fd = _winfs.open(path, flags | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
                created = True
            except FileExistsError:
                pass
        if not created:
            fd = _winfs.open(path, flags | _winfs.O_NOFOLLOW)
    except _winfs.UnsupportedVolumeError:
        raise
    except OSError as exc:
        code = "log_file_unsafe" if exc.errno == errno.ELOOP else "log_file_unavailable"
        raise LogFileUnavailable(code, exc) from None
    try:
        if created and not _winfs.WINDOWS:
            os.fchmod(fd, 0o600)
        info = os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and _winfs.is_private(info, mode=0o600, fd=fd, effective=False)):
            raise LogFileUnavailable("log_file_unsafe")
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_private_append(path) -> int:
    """``_open_private`` for appending (``O_WRONLY | O_APPEND``); the descriptor is not inherited (PEP 446, and
    ``O_NOINHERIT`` of ``_winfs.open`` on Windows)."""
    return _open_private(path, os.O_WRONLY | os.O_APPEND)


def acquire_lock(path) -> int:
    """The single-writer lock: ``path`` (``server.log.lock``, empty, private like the log) opened and locked without
    waiting (``_winfs.lock``: POSIX lock of the whole file, Windows ``LockFileEx`` on the reserved byte). Held
    elsewhere: ``log_file_in_use``. Released by ``release_lock`` or by the end of the process."""
    fd = _open_private(path, os.O_RDWR)
    try:
        _winfs.lock(fd)
    except BlockingIOError as exc:
        os.close(fd)
        raise LogFileUnavailable("log_file_in_use", exc) from None
    except BaseException:
        os.close(fd)
        raise
    return fd


def release_lock(fd) -> None:
    if fd is None:
        return
    try:
        _winfs.unlock(fd)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def _refuse_standard_error(target: Path, stderr) -> None:
    """``log_file_is_stderr`` when ``target`` already is the regular file of the process's standard error (same
    ``st_dev`` and ``st_ino``): a file a service manager holds open is never rotated by us. Both identities are read
    on a descriptor (``fstat``: the same reading on every system and Python version); anything that is not a regular
    file is left to the checks of ``_open_private``."""
    try:
        held = os.fstat((stderr if stderr is not None else sys.stderr).fileno())
        if not stat.S_ISREG(held.st_mode) or not stat.S_ISREG(os.lstat(target).st_mode):
            return
        fd = _winfs.open(target, os.O_RDONLY | _winfs.O_NOFOLLOW)
    except (AttributeError, OSError, ValueError):
        return
    try:
        current = os.fstat(fd)
    finally:
        os.close(fd)
    if (held.st_dev, held.st_ino) == (current.st_dev, current.st_ino):
        raise LogFileUnavailable("log_file_is_stderr")


# ------------------------------------------------------------------------------------------------------ rotation
class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """``RotatingFileHandler`` (stdlib) whose behaviour-bearing methods are our own, so that it does not depend on the
    minor version of Python (3.11 to 3.13):

    - ``_open``: ``open_private_append``, UTF-8 with ``backslashreplace``, ``\\n`` line ends on every system;
    - ``shouldRollover``: sizes in BYTES on the descriptor (``fstat``), never on an empty file (a record larger than
      ``max_bytes`` is written alone); while a rotation is deferred, tried again only after ``retry_step`` bytes of
      records;
    - ``doRollover``: ``replace`` (``_winfs.replace``) of the file to ``.0`` FIRST, then of ``.k-1`` .. ``.1`` (``k``
      the first free slot, else ``N``) and of ``.0`` to ``.1``, our handle closed first, never a delete (D8: the
      oldest archive of a full set is replaced); the file is reopened in every case. A failure (``FileBusyError``,
      ``PermissionError``…) defers the rotation: one ``{"log": "rotation_deferred", "code"}`` notice on standard error
      per episode; when the file itself could not move, no archive has moved either (a retried rotation never
      shifts the archives again);
    - ``emit``: while deferred, a record that would take the file beyond ``HARD_CAP_FACTOR x max_bytes`` is dropped
      and counted; the count is written first after the next successful rotation, or by ``close``;
    - ``handleError``: one fixed ``{"log": "write_failed", "code": <listed class name>}`` line per episode, the record
      dropped, never its ``msg`` nor its ``args``;
    - ``close``: writes the count of records still dropped (to the file, else ``{"log": "records_dropped", "count",
      "code"}`` on standard error), then releases the single-writer lock (``lock_fd``).

    The rotation runs under the handler's lock (``Handler.handle``): safe with the worker threads of anyio. On
    Windows, ``_winfs.replace`` retries a file held open by another program for about 0.5 s (10 x 50 ms) while that
    lock is held, then defers."""

    def __init__(self, path, max_bytes: int, backups: int, *, replace=None, stderr=None, lock_fd=None, formatter=None):
        self._replace = replace or _winfs.replace
        self._stderr = stderr
        self._lock_fd = lock_fd
        self._blocked = None            # the code of the deferred rotation, or None
        self._offered = 0               # bytes of records since the last deferred attempt
        self._dropped = 0
        self._failing = False
        self._shut = False
        self._pos = self._size = 0
        self._text = None               # (record, formatted line) of the last shouldRollover
        self.retry_step = max(max_bytes // 8, RETRY_MIN_BYTES)
        super().__init__(os.fspath(path), mode="a", maxBytes=max_bytes, backupCount=backups, encoding="utf-8",
                         delay=False, errors="backslashreplace")
        setattr(self, _MARK, True)
        self.setFormatter(formatter or SafeFormatter())
        self.addFilter(LevelGate())

    def _open(self):
        fd = open_private_append(self.baseFilename)
        try:
            return os.fdopen(fd, "a", encoding="utf-8", errors="backslashreplace", newline="")
        except BaseException:
            os.close(fd)
            raise

    def _line(self, record) -> str:
        if self._text is not None and self._text[0] is record:
            return self._text[1]
        line = self.format(record) + self.terminator
        self._text = (record, line)
        return line

    def shouldRollover(self, record):  # noqa: N802 - logging's own name
        if self.stream is None:
            self.stream = self._open()
        self.stream.flush()
        pos = os.fstat(self.stream.fileno()).st_size
        size = len(self._line(record).encode("utf-8", "backslashreplace"))
        self._pos, self._size = pos, size
        if self.maxBytes <= 0 or self.backupCount <= 0 or pos == 0 or pos + size <= self.maxBytes:
            return False
        if self._blocked is None:
            return True
        self._offered += size
        return self._offered >= self.retry_step

    def doRollover(self):  # noqa: N802 - logging's own name
        """The live file is renamed FIRST, to ``server.log.0`` (``STAGING_SUFFIX``): the one step a program holding
        it open can block (Windows, no FILE_SHARE_DELETE). Only once it has moved are the archives shifted and
        ``.0`` renamed to ``.1``; a failure of that first step defers the rotation with NO archive moved, so a
        rotation retried while blocked never shifts (and never overwrites) the archives again. A ``.0`` left by a
        failure after that step (or a crash) is finished first by the next rotation. The shift fills the first free
        archive slot and stops there: only a full set loses its oldest archive."""
        if self.stream:
            self.stream.close()
            self.stream = None
        base, failure = self.baseFilename, None
        staging = base + STAGING_SUFFIX
        try:
            if os.path.lexists(staging):
                self._shift(staging)
            if os.path.lexists(base):
                self._replace(base, staging)
                self._shift(staging)
        except OSError as exc:
            failure = exc
        finally:
            self.stream = self._open()
        if failure is None:
            self._rotated()
        else:
            self._deferred(failure)

    def _shift(self, staging: str) -> None:
        """``staging`` becomes ``.1``: ``.k-1`` .. ``.1`` move up one, ``k`` the first free slot (else ``backupCount``,
        whose archive is then replaced, D8: never a delete)."""
        base = self.baseFilename
        free = self.backupCount
        for index in range(1, self.backupCount):
            if not os.path.lexists(f"{base}.{index}"):
                free = index
                break
        for index in range(free - 1, 0, -1):
            self._replace(f"{base}.{index}", f"{base}.{index + 1}")
        self._replace(staging, f"{base}.1")

    def _deferred(self, exc: OSError) -> None:
        code = getattr(exc, "code", None)
        code = code if isinstance(code, str) and code else exception_label(exc)
        if self._blocked is None:
            self._blocked = code
            _notice(self._stderr, {"log": "rotation_deferred", "code": code})
        self._offered = 0

    def _rotated(self) -> None:
        dropped, code = self._dropped, self._blocked
        self._blocked, self._dropped, self._offered = None, 0, 0
        if dropped:
            self._write(self._dropped_record(dropped, code))

    @staticmethod
    def _dropped_record(dropped: int, code) -> logging.LogRecord:
        return logging.LogRecord("memory_os_v4.logfile", logging.WARNING, __file__, 0,
                                 "%d log records dropped while the rotation was blocked (%s)", (dropped, code), None)

    def _flush_dropped(self) -> None:
        """At ``close`` while the rotation is still blocked: the count of the dropped records is written to the file
        (one line, beyond the cap if need be), or, if that fails, as one JSON line on standard error; never lost."""
        dropped, code = self._dropped, self._blocked
        if not dropped:
            return
        self._dropped = 0
        try:
            self._write(self._dropped_record(dropped, code))
        except Exception:  # noqa: BLE001 - the file is not writable: standard error gets the count
            _notice(self._stderr, {"log": "records_dropped", "count": dropped, "code": code})
        finally:
            self._text = None

    def _write(self, record) -> None:
        if self.stream is None:
            self.stream = self._open()
        self.stream.write(self._line(record))
        self.stream.flush()

    def emit(self, record):
        if self._shut:
            return
        try:
            if self.shouldRollover(record):
                self.doRollover()
            if self._blocked is not None and self._pos + self._size > HARD_CAP_FACTOR * self.maxBytes:
                self._dropped += 1
                return
            self._write(record)
            self._failing = False
        except RecursionError:
            raise
        except Exception:  # noqa: BLE001 - logging's contract: a log failure never reaches the caller
            self.handleError(record)
        finally:
            self._text = None

    def handleError(self, record):  # noqa: N802 - logging's own name
        if not self._failing:
            self._failing = True
            _notice(self._stderr, {"log": "write_failed", "code": _current_label()})

    def close(self):
        self.acquire()
        try:
            if not self._shut:
                self._flush_dropped()
            self._shut = True
            super().close()
        finally:
            fd, self._lock_fd = self._lock_fd, None
            release_lock(fd)
            self.release()


def open_handler(target, max_bytes: int, backups: int, *, stderr=None, replace=None,
                 formatter=None) -> PrivateRotatingFileHandler:
    """The rotated handler of ``target``: its directory checked (``check_directory``), never standard error's own file,
    the single-writer lock taken (``<target>.lock``), the file opened private. Raises ``LogFileUnavailable``,
    ``UnsupportedVolumeError`` or ``OSError``; the lock is released on any failure."""
    target = Path(target)
    check_directory(target.parent)
    _refuse_standard_error(target, stderr)
    lock_fd = acquire_lock(target.with_name(target.name + LOCK_SUFFIX))
    try:
        return PrivateRotatingFileHandler(target, max_bytes, backups, replace=replace, stderr=stderr,
                                          lock_fd=lock_fd, formatter=formatter)
    except BaseException:
        release_lock(lock_fd)
        raise


def failure_code(exc: BaseException) -> tuple:
    """``(code, error)`` of a log file that could not be used: our code, ``unsupported_volume`` (``_winfs``), or
    ``log_file_unavailable``; ``error`` is a listed class name (``diagnostics.exception_label``) or None."""
    if isinstance(exc, LogFileUnavailable):
        return exc.code, exc.error
    if isinstance(exc, _winfs.UnsupportedVolumeError):
        return exc.code, exception_label(exc)
    return "log_file_unavailable", exception_label(exc)


def _isatty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:  # noqa: BLE001 - a closed or foreign stream is no terminal
        return False


# ------------------------------------------------------------------------------------------------------ configure
class LogSetup:
    """What ``configure`` did (``mode``: ``preconfigured``, ``stderr``, then ``file`` after a successful
    ``after_bind``), and the file step still to come for an HTTP server."""

    def __init__(self, transport: str, plan: dict, *, root, stderr, format="text"):
        self.format = format
        self.transport, self.plan, self.root, self.stderr = transport, plan, root, stderr
        self.mode, self.code, self.console, self.file, self.mirror, self._bound = None, None, None, None, False, False

    def formatter(self) -> SafeFormatter:
        return JsonFormatter() if self.format == "json" else SafeFormatter()

    def summary(self) -> dict:
        target = self.plan.get("target")
        return {"mode": self.mode, "path": str(target) if self.mode == "file" else None, "code": self.code,
                "max_bytes": self.plan["max_bytes"], "backups": self.plan["backups"], "mirror": self.mirror}

    def after_bind(self) -> dict:
        """HTTP only, once: the rotated file attached (R2: called by the server once uvicorn has bound the port).
        Success: ``{"log": "file", "path", "max_bytes", "backups"}`` on standard error, which keeps a WARNING mirror
        only on a terminal. Otherwise standard error stays the log: ``{"log": "stderr", "code"[, "error"]}``. Never
        raises; no effect when ``configure`` found the logging already configured (tests) or for another transport."""
        if self.mode != "stderr" or self.transport != "http" or self._bound:
            return self.summary()
        self._bound = True
        target = self.plan["target"]
        if target is None:
            self.code = self.plan["reason"]
            _notice(self.stderr, {"log": "stderr", "code": self.code})
            return self.summary()
        try:
            handler = open_handler(target, self.plan["max_bytes"], self.plan["backups"], stderr=self.stderr,
                                   formatter=self.formatter())
        except Exception as exc:  # noqa: BLE001 - the log never stops the server: standard error stays the log
            self.code, error = failure_code(exc)
            _notice(self.stderr, {"log": "stderr", "code": self.code, "error": error})
            return self.summary()
        self.root.addHandler(handler)
        self.file, self.mode, self.mirror = handler, "file", _isatty(self.stderr)
        if self.mirror:
            self.console.setLevel(logging.WARNING)
        else:
            self.root.removeHandler(self.console)
            self.console.close()
        _notice(self.stderr, {"log": "file", "path": str(target), "max_bytes": self.plan["max_bytes"],
                              "backups": self.plan["backups"]})
        return self.summary()


def configure(transport: str, *, environ=None, root=None, stderr=None) -> LogSetup:
    """The logging of a server process of ``transport`` (``stdio``, ``http`` or ``selfcheck``); replaces
    ``logging.basicConfig(level=MEMORY_V4_LOG_LEVEL)``.

    ``MEMORY_V4_LOG_LEVEL``, ``MEMORY_V4_LOG_FORMAT`` and, for HTTP, the file variables are validated first (ValueError: the server refuses to
    start). If the root logger has a handler that is not ours (pytest, an embedding application), NOTHING changes:
    ``mode`` ``preconfigured``. Otherwise our previous handlers are closed and replaced (idempotent), the root level
    set, and ONE standard error handler installed with ``SafeFormatter`` and ``LevelGate``; an HTTP server then calls
    ``after_bind`` once its port is bound. ``environ``, ``root`` and ``stderr`` are injected by the tests."""
    environ = os.environ if environ is None else environ
    root = logging.getLogger() if root is None else root
    stderr = sys.stderr if stderr is None else stderr
    level = parse_level(environ.get(LEVEL_ENV, "WARNING"))
    setup = LogSetup(transport, resolve(transport, environ), root=root, stderr=stderr,
                     format=parse_format(environ.get(FORMAT_ENV, "text")))
    if any(not getattr(handler, _MARK, False) for handler in root.handlers):
        setup.mode = "preconfigured"
        return setup
    for handler in [handler for handler in root.handlers if getattr(handler, _MARK, False)]:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)
    setup.console = _ConsoleHandler(stderr, setup.formatter())
    root.addHandler(setup.console)
    setup.mode = "stderr"
    return setup

