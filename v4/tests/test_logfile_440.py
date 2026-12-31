"""4.4.0, I9 (D16; Lot 2 arbitrages R1-R6): ``memory_os_v4.logfile``, the server's log written safely everywhere and
the shared HTTP server's own log file, rotated by size inside the process.

- R1: ``RotatingFileHandler`` (stdlib) with our own behaviour-bearing methods; 10 MiB x 5 by default, bounds
  64 KiB-1 GiB and 1-20; ``MEMORY_V4_LOG_FILE`` (``-``: standard error), ``MEMORY_V4_LOG_MAX_BYTES``,
  ``MEMORY_V4_LOG_BACKUPS`` validated in file mode only; an invalid value refuses the start; one writer
  (``server.log.lock``).
- R2: the file is attached only once the port is bound: a server that cannot bind creates no file and its error stays
  on standard error.
- R3: third-party messages withheld (``uvicorn.error`` kept) and third-party records at WARNING at least, on standard
  error too (stdio), never touching the root logger of a test (pytest's handlers: nothing changes).
- R4: the old ``server.err`` is never touched (the file of standard error is never taken: ``log_file_is_stderr``).
- R5: ``serve`` hands the variables over (``test_serve_413.py``); the directory: owner = this user, nobody else may
  write (not exactly 0700).
- R6: every server started here has its OWN ``MEMORY_V4_OPS_DIR`` (or ``MEMORY_V4_LOG_FILE``).

Groups, as in the other modules with natives (``test_winfs_430.py``):

- every system: resolution, formatter and gate, ``configure`` on a PRIVATE root logger, files and refusals, rotation
  (an injected ``replace``), the lock (in process and across processes), the server's wiring, and real HTTP and stdio
  servers in subprocesses, cold (no engine, no faiss: the lexical cells run them as they are);
- ``test_posix_*`` (POSIX only): modes, umask, symbolic links, group/other write bits;
- ``test_windows_*`` (Windows only): the private DACLs, a real second handle that blocks the rotation.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped. The marker
below is planted in messages and arguments; it must never reach a log file nor standard error.
"""
from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timezone
import io
import json
import logging
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import time
from types import SimpleNamespace
import urllib.request

import pytest

from memory_os_v4 import _winfs, logfile
from memory_os_v4.ops.auth import create_token, read_token

WINDOWS = os.name == "nt"
SRC = Path(logfile.__file__).resolve().parents[1]          # the v4/src of the tree under test
MARKER = "SECRET-MARKER-" + "logfile440-" + "c0ffee"
FILE_ENV, MAX_ENV, BACKUPS_ENV, LEVEL_ENV = ("MEMORY_V4_LOG_FILE", "MEMORY_V4_LOG_MAX_BYTES",
                                             "MEMORY_V4_LOG_BACKUPS", "MEMORY_V4_LOG_LEVEL")
LINE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z (?P<level>[A-Z]+) (?P<name>\S+) pid=\d+: ")


def record(name, level, msg, *args, exc_info=None):
    return logging.LogRecord(name, level, __file__, 1, msg, args or None, exc_info)


def private(path, mode=0o600) -> bool:
    return _winfs.is_private(os.lstat(path), mode=mode, path=path)


def handler(tmp_path, max_bytes=1000, backups=3, **kwargs):
    logs = tmp_path / "logs"
    logfile.check_directory(logs)
    return logfile.PrivateRotatingFileHandler(logs / "server.log", max_bytes, backups, **kwargs)


def emit(target, name, text, level=logging.WARNING):
    target.handle(record(name, level, "%s", text))


def json_lines(text: str) -> list:
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


# ------------------------------------------------------------------------------------------------- resolution
def test_resolution_defaults_overrides_and_inclusive_bounds(tmp_path):
    ops = tmp_path / "ops"
    assert logfile.resolve("http", {"MEMORY_V4_OPS_DIR": str(ops)}) == {
        "target": ops / "logs" / "server.log", "reason": None, "max_bytes": 10_485_760, "backups": 5}
    assert (logfile.DEFAULT_MAX_BYTES, logfile.DEFAULT_BACKUPS) == (10 * 1024 * 1024, 5)
    explicit = tmp_path / "elsewhere" / "my.log"
    for size, backups in (("65536", "1"), (str(1024 ** 3), "20"), ("1048576", "7")):
        plan = logfile.resolve("http", {"MEMORY_V4_OPS_DIR": str(ops), FILE_ENV: str(explicit), MAX_ENV: size,
                                        BACKUPS_ENV: backups})
        assert plan == {"target": explicit, "reason": None, "max_bytes": int(size), "backups": int(backups)}


@pytest.mark.parametrize("name, value", [
    (MAX_ENV, "65535"), (MAX_ENV, "1073741825"), (MAX_ENV, "10MiB-" + MARKER), (MAX_ENV, ""), (MAX_ENV, "\t65536"),
    (MAX_ENV, "+65536"), (MAX_ENV, "1_048_576"), (MAX_ENV, "\uff16\uff15\uff15\uff13\uff16"),
    (BACKUPS_ENV, "21"), (BACKUPS_ENV, "00"), (BACKUPS_ENV, "five-" + MARKER), (BACKUPS_ENV, "-1"),
    (FILE_ENV, "relative/" + MARKER + ".log"), (FILE_ENV, ""),
])
def test_an_invalid_value_refuses_the_start_naming_the_variable_and_its_bounds_never_the_value(tmp_path, name,
                                                                                                 value):
    environ = {"MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), name: value}
    with pytest.raises(ValueError) as caught:
        logfile.resolve("http", environ)
    message = str(caught.value)
    assert name in message and (not value.strip() or value not in message), message
    assert MARKER not in message and not (tmp_path / "ops").exists()


def test_a_log_file_with_a_control_character_is_refused(tmp_path):
    with pytest.raises(ValueError, match=FILE_ENV):
        logfile.resolve("http", {FILE_ENV: str(tmp_path / "a\x01b.log")})


def test_only_the_file_mode_reads_the_file_variables(tmp_path):
    """R1 + critique (``sqlite_probe`` inherits the environment): stdio, selfcheck, ``-`` and an HTTP server without
    ``MEMORY_V4_OPS_DIR`` have no file and never validate the sizes."""
    bad = {MAX_ENV: "bogus", BACKUPS_ENV: "99"}
    defaults = {"max_bytes": logfile.DEFAULT_MAX_BYTES, "backups": logfile.DEFAULT_BACKUPS}
    for transport in ("stdio", "selfcheck"):
        environ = {**bad, "MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), FILE_ENV: "relative"}
        assert logfile.resolve(transport, environ) == {"target": None, "reason": "transport", **defaults}
    assert logfile.resolve("http", {**bad, FILE_ENV: "-", "MEMORY_V4_OPS_DIR": str(tmp_path / "ops")}) == {
        "target": None, "reason": "stderr_requested", **defaults}
    assert logfile.resolve("http", bad) == {"target": None, "reason": "no_ops_dir", **defaults}
    assert logfile.resolve("http", {**bad, "MEMORY_V4_OPS_DIR": "relative-ops"}) == {
        "target": None, "reason": "ops_dir_not_absolute", **defaults}
    assert not (tmp_path / "ops").exists()


# ------------------------------------------------------------------------------------------- formatter and gate
class Exploding:
    def __str__(self):
        raise AssertionError("a withheld message was formatted")

    __repr__ = __str__


def test_the_formatter_keeps_our_messages_and_uvicorn_error_and_withholds_every_other():
    formatter = logfile.SafeFormatter()
    ours = formatter.format(record("memory_os_v4.server", logging.WARNING, "tool %s failed", "memory_search"))
    assert ours.endswith(f" WARNING memory_os_v4.server pid={os.getpid()}: tool memory_search failed"), ours
    assert LINE.match(ours)
    assert formatter.format(record("memory_os_v4", logging.INFO, "plain")).endswith(": plain")
    bind = formatter.format(record("uvicorn.error", logging.ERROR, "error while attempting to bind on address"))
    assert bind.endswith(": error while attempting to bind on address")
    for name in ("mcp.server.lowlevel.server", "root", "memory_os_v4x", "starlette", "uvicorn.access", "uvicorn"):
        assert formatter.format(record(name, logging.ERROR, Exploding())).endswith(": (message withheld)"), name
        assert MARKER not in formatter.format(record(name, logging.ERROR, "Received exception: %s", MARKER))


def test_an_exception_is_its_types_and_frames_never_its_message_nor_another_handlers_cache():
    formatter = logfile.SafeFormatter()
    try:
        try:
            raise KeyError(MARKER)
        except KeyError as inner:
            raise ValueError(MARKER) from inner
    except ValueError:
        exc_info = sys.exc_info()
    for name in ("starlette.applications", "memory_os_v4.server"):
        item = record(name, logging.ERROR, "failed: %s", "x", exc_info=exc_info)
        item.exc_text = "cached by another handler: " + MARKER
        text = formatter.format(item)
        assert MARKER not in text, name
        assert "builtins.ValueError (message withheld)" in text and "builtins.KeyError (message withheld)" in text
        assert 'File "' in text and item.exc_text.endswith(MARKER)          # the record itself is never changed


def test_the_time_is_utc_with_milliseconds_whatever_the_zone_of_the_process():
    created = 1765540800.25
    expected = datetime.fromtimestamp(created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + ".250Z"
    item = record("memory_os_v4", logging.WARNING, "x")
    item.created, item.msecs = created, 250.0
    assert logfile.SafeFormatter().formatTime(item) == expected
    code = ("import logging; from memory_os_v4.logfile import SafeFormatter; "
            "r = logging.LogRecord('memory_os_v4', 30, 'f', 1, 'm', None, None); r.created, r.msecs = "
            f"{created!r}, 250.0; print(SafeFormatter().formatTime(r))")
    seen = set()
    for zone in ("UTC", "Asia/Tokyo", "America/Los_Angeles"):
        done = subprocess.run([sys.executable, "-B", "-c", code], env={**os.environ, "TZ": zone,
                              "PYTHONPATH": str(SRC)}, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-2000:]
        seen.add(done.stdout.strip())
    assert seen == {expected}


def test_the_gate_floors_every_other_logger_at_warning():
    gate = logfile.LevelGate()
    for level in (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR):
        assert gate.filter(record("memory_os_v4.memory", level, "x"))
        assert gate.filter(record("mcp.server.lowlevel.server", level, "Received message: %s", MARKER)) is (
            level >= logging.WARNING)
        assert gate.filter(record("uvicorn.error", level, "x")) is (level >= logging.WARNING)


# ----------------------------------------------------------------------------------------------------- configure
def test_configure_gives_one_safe_standard_error_handler_and_is_idempotent():
    root, err = logging.Logger("private-root"), io.StringIO()
    setup = logfile.configure("stdio", environ={LEVEL_ENV: "DEBUG"}, root=root, stderr=err)
    assert setup.mode == "stderr" and root.level == logging.DEBUG and root.handlers == [setup.console]
    again = logfile.configure("stdio", environ={}, root=root, stderr=err)
    assert root.handlers == [again.console] and root.level == logging.WARNING
    root.setLevel(logging.DEBUG)
    root.handle(record("mcp.server.lowlevel.server", logging.DEBUG, "Received message: %s", MARKER))
    root.handle(record("asyncio", logging.INFO, "Using selector: %s", MARKER))
    root.handle(record("mcp.server.lowlevel.server", logging.WARNING, "%s", MARKER))
    root.handle(record("memory_os_v4.server", logging.DEBUG, "our own debug"))
    text = err.getvalue()
    assert MARKER not in text and "Received" not in text and "Using selector" not in text
    assert "our own debug" in text and ": (message withheld)" in text
    assert all(LINE.match(line) for line in text.splitlines())
    assert again.after_bind()["mode"] == "stderr" and json_lines(err.getvalue()) == []      # stdio: no file step


def test_configure_changes_nothing_where_the_logging_is_already_configured(tmp_path):
    """R3 (critique 3.a): ``basicConfig``'s rule: a root logger with a handler that is not ours keeps its handlers and
    its level, under pytest too; ``after_bind`` then does nothing."""
    root, err, foreign = logging.Logger("private-root"), io.StringIO(), logging.NullHandler()
    root.setLevel(logging.ERROR)
    root.addHandler(foreign)
    environ = {"MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), LEVEL_ENV: "DEBUG"}
    setup = logfile.configure("http", environ=environ, root=root, stderr=err)
    assert setup.mode == "preconfigured" and root.handlers == [foreign] and root.level == logging.ERROR
    assert setup.after_bind()["mode"] == "preconfigured" and err.getvalue() == ""
    real = logging.getLogger()
    before = (real.level, list(real.handlers))
    assert real.handlers                                              # pytest's own capture handlers
    assert logfile.configure("http", environ=environ).after_bind()["mode"] == "preconfigured"
    assert (real.level, list(real.handlers)) == before and not (tmp_path / "ops").exists()
    with pytest.raises(ValueError, match=LEVEL_ENV):
        logfile.configure("stdio", environ={LEVEL_ENV: "loud"}, root=root, stderr=err)
    with pytest.raises(ValueError, match=MAX_ENV):
        logfile.configure("http", environ={**environ, MAX_ENV: "bogus"}, root=root, stderr=err)


def test_after_the_bind_the_log_is_a_private_file_and_standard_error_keeps_one_line(tmp_path):
    ops, err_path = tmp_path / "ops", tmp_path / "server.err"
    root = logging.Logger("private-root")
    with open(err_path, "w+", encoding="utf-8") as err:
        setup = logfile.configure("http", environ={"MEMORY_V4_OPS_DIR": str(ops)}, root=root, stderr=err)
        root.handle(record("memory_os_v4.server", logging.WARNING, "before the bind"))
        assert not ops.exists()                                       # R2: nothing before the bind
        summary = setup.after_bind()
        try:
            root.handle(record("memory_os_v4.server", logging.WARNING, "after the bind"))
            root.handle(record("mcp.server.streamable_http", logging.ERROR, "%s", MARKER))
            assert setup.after_bind() == summary                      # once
        finally:
            setup.file.close()
    log = ops / "logs" / "server.log"
    assert summary == {"mode": "file", "path": str(log), "code": None, "max_bytes": logfile.DEFAULT_MAX_BYTES,
                       "backups": logfile.DEFAULT_BACKUPS, "mirror": False}
    assert root.handlers == [setup.file]                              # no mirror: standard error is a file
    errors = err_path.read_text(encoding="utf-8")
    assert json_lines(errors) == [{"log": "file", "path": str(log), "max_bytes": logfile.DEFAULT_MAX_BYTES,
                                   "backups": logfile.DEFAULT_BACKUPS}]
    assert "before the bind" in errors and "after the bind" not in errors
    text = log.read_text(encoding="utf-8")
    assert "after the bind" in text and ": (message withheld)" in text and MARKER not in text + errors
    assert "\r" not in log.read_bytes().decode("utf-8")
    lock = log.with_name("server.log.lock")
    assert private(log) and private(lock) and lock.stat().st_size == 0 and private(log.parent, 0o700)


def test_on_a_terminal_standard_error_keeps_a_warning_mirror(tmp_path):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    root, err = logging.Logger("private-root"), Terminal()
    setup = logfile.configure("http", environ={"MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), LEVEL_ENV: "INFO"},
                              root=root, stderr=err)
    try:
        assert setup.after_bind()["mirror"] is True and root.handlers == [setup.console, setup.file]
        root.handle(record("memory_os_v4.server", logging.INFO, "info in the file only"))
        root.handle(record("memory_os_v4.server", logging.WARNING, "warning in both"))
    finally:
        setup.file.close()
    text = (tmp_path / "ops" / "logs" / "server.log").read_text(encoding="utf-8")
    assert "info in the file only" in text and "warning in both" in text
    assert "warning in both" in err.getvalue() and "info in the file only" not in err.getvalue()


def test_without_a_file_standard_error_says_why(tmp_path):
    for environ, code in (({FILE_ENV: "-", "MEMORY_V4_OPS_DIR": str(tmp_path / "ops")}, "stderr_requested"),
                          ({}, "no_ops_dir")):
        root, err = logging.Logger("private-root"), io.StringIO()
        setup = logfile.configure("http", environ=environ, root=root, stderr=err)
        assert setup.after_bind()["code"] == code and root.handlers == [setup.console]
        assert json_lines(err.getvalue()) == [{"log": "stderr", "code": code}]
    assert not (tmp_path / "ops").exists()


# ------------------------------------------------------------------------------------- refusals: stderr fallback
def refused(tmp_path, environ=None, *, stderr=None):
    """``configure`` + ``after_bind`` on a private root logger: the summary, standard error's text, the root."""
    root, err = logging.Logger("private-root"), stderr if stderr is not None else io.StringIO()
    environ = environ if environ is not None else {"MEMORY_V4_OPS_DIR": str(tmp_path / "ops")}
    setup = logfile.configure("http", environ=environ, root=root, stderr=err)
    summary = setup.after_bind()
    assert summary["mode"] == "stderr" and root.handlers == [setup.console], summary
    if isinstance(err, io.StringIO):
        lines = json_lines(err.getvalue())
        assert len(lines) == 1 and lines[0]["log"] == "stderr" and lines[0]["code"] == summary["code"], lines
    return summary


def test_a_hard_link_is_refused_and_both_names_left_as_they_were(tmp_path):
    logs = tmp_path / "ops" / "logs"
    logfile.check_directory(logs)
    other = logs / "other.log"
    fd = logfile.open_private_append(other)
    os.write(fd, b"kept as it is\n")
    os.close(fd)
    os.link(other, logs / "server.log")
    assert refused(tmp_path)["code"] == "log_file_unsafe"
    assert other.read_bytes() == b"kept as it is\n" and os.lstat(other).st_nlink == 2


def test_a_directory_of_another_owner_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(logfile._winfs, "is_owned", lambda info, **kwargs: False)
    assert refused(tmp_path)["code"] == "log_dir_unsafe"
    assert os.listdir(tmp_path / "ops" / "logs") == []


def test_an_unsupported_volume_keeps_standard_error_with_its_code(tmp_path, monkeypatch):
    def unsupported(path, **kwargs):
        raise _winfs.UnsupportedVolumeError(path, "FAT32")
    monkeypatch.setattr(logfile._winfs, "makedirs_private", unsupported)
    assert refused(tmp_path)["code"] == "unsupported_volume"


def test_the_file_of_standard_error_is_never_taken(tmp_path):
    """R4: a log file that IS the process's standard error (a service manager holds it) is never rotated."""
    log = tmp_path / "ops" / "logs" / "server.log"
    logfile.check_directory(log.parent)
    os.close(logfile.open_private_append(log))
    with open(log, "a", encoding="utf-8") as err:
        summary = refused(tmp_path, stderr=err)
    assert summary["code"] == "log_file_is_stderr"
    assert json_lines(log.read_text(encoding="utf-8")) == [{"log": "stderr", "code": "log_file_is_stderr",
                                                            "error": None}]
    assert not log.with_name("server.log.lock").exists() and not log.with_name("server.log.1").exists()


def test_posix_a_symbolic_link_is_refused_and_its_target_never_written(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"untouched\n")
    logs = tmp_path / "ops" / "logs"
    logfile.check_directory(logs)
    os.symlink(victim, logs / "server.log")
    assert refused(tmp_path)["code"] == "log_file_unsafe"
    assert victim.read_bytes() == b"untouched\n" and os.path.islink(logs / "server.log")


def test_posix_an_existing_log_open_to_others_is_refused_bytes_and_mode_unchanged(tmp_path):
    logs = tmp_path / "ops" / "logs"
    logfile.check_directory(logs)
    log = logs / "server.log"
    log.write_bytes(b"old\n")
    os.chmod(log, 0o644)
    assert refused(tmp_path)["code"] == "log_file_unsafe"
    assert log.read_bytes() == b"old\n" and stat.S_IMODE(os.lstat(log).st_mode) == 0o644


def test_posix_a_log_directory_that_is_a_link_or_writable_by_others_is_refused(tmp_path):
    real = tmp_path / "real-logs"
    real.mkdir(mode=0o700)
    (tmp_path / "ops").mkdir()
    os.symlink(real, tmp_path / "ops" / "logs")
    assert refused(tmp_path)["code"] == "log_dir_unsafe" and os.listdir(real) == []
    os.unlink(tmp_path / "ops" / "logs")
    logs = tmp_path / "ops" / "logs"
    logs.mkdir()
    for mode in (0o777, 0o720, 0o702):
        os.chmod(logs, mode)
        assert refused(tmp_path)["code"] == "log_dir_unsafe" and os.listdir(logs) == [], oct(mode)
    os.chmod(logs, 0o755)                                 # R5: this user's, nobody else may write: not exactly 0700
    root = logging.Logger("private-root")
    setup = logfile.configure("http", environ={"MEMORY_V4_OPS_DIR": str(tmp_path / "ops")}, root=root,
                              stderr=io.StringIO())
    assert setup.after_bind()["mode"] == "file"
    setup.file.close()


def test_posix_a_umask_of_0o277_still_gives_a_0600_log_and_lock(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir(mode=0o700)
    previous = os.umask(0o277)
    try:
        opened = logfile.open_handler(logs / "server.log", 65536, 2, stderr=io.StringIO())
    finally:
        os.umask(previous)
    opened.close()
    for name in ("server.log", "server.log.lock"):
        assert stat.S_IMODE(os.lstat(logs / name).st_mode) == 0o600, name


def test_windows_the_directory_the_log_its_lock_and_its_archives_have_the_private_dacl(tmp_path):
    logs = tmp_path / "ops" / "logs"
    opened = logfile.open_handler(logs / "server.log", 1000, 2, stderr=io.StringIO())
    try:
        for index in range(40):
            emit(opened, "memory_os_v4.server", f"record {index:03d} " + "x" * 40)
    finally:
        opened.close()
    assert private(logs, 0o700)
    for name in ("server.log", "server.log.lock", "server.log.1", "server.log.2"):
        assert private(logs / name), name


# -------------------------------------------------------------------------------------------------------- rotation
def all_records(logs: Path, backups: int) -> list:
    names = [f"server.log.{index}" for index in range(backups, 0, -1)] + ["server.log"]
    found = []
    for name in names:
        if (logs / name).exists():
            found += re.findall(r"record (\d{3})", (logs / name).read_text(encoding="utf-8"))
    return [int(number) for number in found]


def test_the_rotation_keeps_every_record_in_order_within_its_bounds(tmp_path):
    err = io.StringIO()
    rotating = handler(tmp_path, max_bytes=1000, backups=3, stderr=err)
    try:
        for index in range(80):
            emit(rotating, "memory_os_v4.server", f"record {index:03d} " + "y" * 30)
    finally:
        rotating.close()
    logs = tmp_path / "logs"
    kept = all_records(logs, 3)
    assert kept == list(range(kept[0], 80)) and kept[0] > 0          # in order, nothing lost but the oldest
    assert not (logs / "server.log.4").exists() and err.getvalue() == ""
    for name in ("server.log", "server.log.1", "server.log.2", "server.log.3"):
        size = (logs / name).stat().st_size
        assert 0 < size <= 1000 and private(logs / name), (name, size)


def test_a_record_larger_than_max_is_written_alone_and_an_empty_file_is_never_rotated(tmp_path):
    rotating = handler(tmp_path, max_bytes=1000, backups=2)
    logs = tmp_path / "logs"
    try:
        emit(rotating, "memory_os_v4.server", "record 000 " + "z" * 3000)
        assert not (logs / "server.log.1").exists() and (logs / "server.log").stat().st_size > 3000
        emit(rotating, "memory_os_v4.server", "record 001 small")
    finally:
        rotating.close()
    assert all_records(logs, 2) == [0, 1]
    assert re.findall(r"record (\d{3})", (logs / "server.log.1").read_text(encoding="utf-8")) == ["000"]
    assert not (logs / "server.log.2").exists()


def test_a_log_already_above_the_threshold_rotates_at_the_first_record(tmp_path):
    logs = tmp_path / "logs"
    logfile.check_directory(logs)
    fd = logfile.open_private_append(logs / "server.log")
    os.write(fd, b"before the restart\n" * 100)
    os.close(fd)
    rotating = logfile.PrivateRotatingFileHandler(logs / "server.log", 1000, 2)
    try:
        emit(rotating, "memory_os_v4.server", "record 000 first after the restart")
    finally:
        rotating.close()
    assert (logs / "server.log.1").read_bytes() == b"before the restart\n" * 100
    assert all_records(logs, 2) == [0]


def test_a_blocked_rotation_is_deferred_then_drops_and_counts_then_resumes(tmp_path):
    attempts, state = [], {"blocked": True}

    def replace(source, target):
        attempts.append((Path(source).name, Path(target).name))
        if state["blocked"]:
            raise _winfs.FileBusyError(target)
        os.replace(source, target)

    large = handler(tmp_path / "large", max_bytes=8 << 20, backups=2)
    large.close()
    assert large.retry_step == (8 << 20) // 8                        # max_bytes // 8 ...
    err = io.StringIO()
    rotating = handler(tmp_path, max_bytes=1000, backups=2, replace=replace, stderr=err)
    assert rotating.retry_step == logfile.RETRY_MIN_BYTES == 64 * 1024  # ... and never less than 64 KiB
    rotating.retry_step = 300                                         # shortened for the test
    logs, emitted = tmp_path / "logs", 0

    def next_record(suffix="w" * 20):
        nonlocal emitted
        item = record("memory_os_v4.server", logging.WARNING, "record %03d %s %s", emitted, MARKER, suffix)
        emitted += 1
        return item, len((rotating.format(item) + "\n").encode("utf-8"))

    try:
        while not attempts:
            rotating.handle(next_record()[0])
        assert attempts == [("server.log", "server.log.0")]              # the live file moves first
        offered = 0
        for _ in range(60):
            before = len(attempts)
            item, size = next_record()
            rotating.handle(item)
            offered += size
            assert (logs / "server.log").stat().st_size <= logfile.HARD_CAP_FACTOR * 1000
            assert len(attempts) - before <= 1
        assert 3 <= len(attempts) <= 1 + offered // 300, (len(attempts), offered)   # retried, never per record
        assert json_lines(err.getvalue()) == [{"log": "rotation_deferred", "code": "file_busy"}]  # once
        assert rotating._dropped > 0 and not (logs / "server.log.1").exists()
        state["blocked"] = False
        while not (logs / "server.log.1").exists():
            rotating.handle(next_record()[0])
        rotating.handle(next_record("after")[0])
    finally:
        rotating.close()
    current = (logs / "server.log").read_text(encoding="utf-8").splitlines()
    found = re.search(r": (\d+) log records dropped while the rotation was blocked \(file_busy\)$", current[0])
    assert found and LINE.match(current[0]).group("name") == "memory_os_v4.logfile", current[0]
    kept = all_records(logs, 2)
    assert len(kept) + int(found.group(1)) == emitted and kept == sorted(set(kept))   # each record kept or counted
    assert len(json_lines(err.getvalue())) == 1 and MARKER not in err.getvalue()
    assert MARKER in (logs / "server.log.1").read_text(encoding="utf-8")             # ours: kept in the file


def archives(logs: Path, count: int) -> dict:
    return {index: ((logs / f"server.log.{index}").read_text(encoding="utf-8")
                    if (logs / f"server.log.{index}").exists() else None) for index in range(0, count + 2)}


def plant_archives(logs: Path, count: int) -> None:
    logfile.check_directory(logs)
    for index in range(1, count + 1):
        fd = logfile.open_private_append(logs / f"server.log.{index}")
        os.write(fd, f"ARCHIVE-{index}\n".encode())
        os.close(fd)


def test_a_rotation_blocked_on_the_live_file_moves_no_archive_and_loses_none(tmp_path):
    """Review of Lot 2: only the live file is held (Windows, a reader without FILE_SHARE_DELETE). Every retry used to
    shift the archives before failing on the live file: after a few retries the oldest archives were overwritten,
    uncounted, although no rotation had succeeded. The live file now moves FIRST: a blocked retry moves nothing."""
    logs = tmp_path / "logs"
    plant_archives(logs, 3)
    calls, state = [], {"held": True}

    def replace(source, target):
        calls.append((Path(source).name, Path(target).name))
        if state["held"] and Path(source).name == "server.log":
            raise _winfs.FileBusyError(target)
        os.replace(source, target)

    err = io.StringIO()
    rotating = logfile.PrivateRotatingFileHandler(logs / "server.log", 1000, 3, replace=replace, stderr=err)
    rotating.retry_step = 200
    index = 0
    try:
        while sum(1 for source, _ in calls if source == "server.log") < 5:
            emit(rotating, "memory_os_v4.server", f"record {index:03d} " + "q" * 40)
            index += 1
            assert index < 2000
        assert [call for call in calls if call[0] != "server.log"] == []         # no archive moved while blocked
        assert archives(logs, 3) == {0: None, 1: "ARCHIVE-1\n", 2: "ARCHIVE-2\n", 3: "ARCHIVE-3\n", 4: None}
        state["held"] = False
        while archives(logs, 3)[1] == "ARCHIVE-1\n":
            emit(rotating, "memory_os_v4.server", f"record {index:03d} " + "q" * 40)
            index += 1
    finally:
        rotating.close()
    after = archives(logs, 3)
    # ONE rotation: the oldest archive of the full set replaced, the others shifted once, the live file is .1.
    assert after[0] is None and after[4] is None and after[2] == "ARCHIVE-1\n" and after[3] == "ARCHIVE-2\n"
    assert "record 000" in after[1] and json_lines(err.getvalue()) == [{"log": "rotation_deferred",
                                                                        "code": "file_busy"}]


def test_a_rotation_blocked_on_an_archive_stages_the_live_file_once_and_stays_bounded(tmp_path):
    """Codex review of Lot 2 (round 1): the live file moved to ``server.log.0`` and then an ARCHIVE held open. The
    retries finish the staged ``.0`` first and, while that fails, never move the live file again (``.0`` is never
    overwritten); the live file then grows to ``HARD_CAP_FACTOR x max_bytes`` at most. The documented worst case is
    therefore the full set, the staged ``.0`` and twice the size (OPERATIONS.md: about 80 MiB by default)."""
    logs = tmp_path / "logs"
    plant_archives(logs, 3)
    calls = []

    def replace(source, target):
        calls.append((Path(source).name, Path(target).name))
        if Path(source).name not in {"server.log", "server.log.0"}:
            raise _winfs.FileBusyError(target)
        os.replace(source, target)

    err = io.StringIO()
    max_bytes, backups = 1000, 3
    rotating = logfile.PrivateRotatingFileHandler(logs / "server.log", max_bytes, backups, replace=replace, stderr=err)
    rotating.retry_step = 200
    record = "q" * 40
    try:
        for index in range(400):
            emit(rotating, "memory_os_v4.server", f"record {index:03d} " + record)
        staged = (logs / "server.log.0").read_text()
        sizes = {path.name: path.stat().st_size for path in logs.iterdir() if path.name.startswith("server.log")
                 and path.name != "server.log.lock"}
    finally:
        rotating.close()
    assert calls.count(("server.log", "server.log.0")) == 1                      # the live file staged ONCE
    assert sum(1 for source, _ in calls if source == "server.log.2") >= 2          # the archive shift was retried
    assert "record 000" in staged                                                 # .0 holds the first records
    assert {name: archives(logs, 3)[name] for name in (1, 2, 3)} == {1: "ARCHIVE-1\n", 2: "ARCHIVE-2\n",
                                                                    3: "ARCHIVE-3\n"}
    line = len(f"record 000 {record}") + 200                                      # one formatted record, generously
    assert sizes["server.log.0"] <= max_bytes + line
    assert sizes["server.log"] <= logfile.HARD_CAP_FACTOR * max_bytes + line
    assert sum(sizes.values()) <= (backups + 1) * max_bytes + logfile.HARD_CAP_FACTOR * max_bytes + 2 * line
    assert json_lines(err.getvalue())[0] == {"log": "rotation_deferred", "code": "file_busy"}


def test_a_live_file_staged_by_an_interrupted_rotation_is_rotated_first(tmp_path):
    """A rotation interrupted after its first step (the live file moved to ``server.log.0``: a crash, an archive held
    open) is finished by the next one: ``.0`` becomes ``.1`` before the live file moves; nothing is lost and the
    shift stops at the first free slot."""
    logs = tmp_path / "logs"
    plant_archives(logs, 1)
    fd = logfile.open_private_append(logs / "server.log.0")
    os.write(fd, b"STAGED\n")
    os.close(fd)
    rotating = logfile.PrivateRotatingFileHandler(logs / "server.log", 1000, 3)
    try:
        index = 0
        while (logs / "server.log.0").exists() or not (logs / "server.log.1").exists() \
                or "record" not in (logs / "server.log.1").read_text(encoding="utf-8"):
            emit(rotating, "memory_os_v4.server", f"record {index:03d} " + "s" * 40)
            index += 1
            assert index < 200
    finally:
        rotating.close()
    after = archives(logs, 3)
    assert after[0] is None and after[2] == "STAGED\n" and after[3] == "ARCHIVE-1\n" and after[4] is None
    assert "record 000" in after[1]


def test_records_dropped_while_the_rotation_is_still_blocked_are_counted_at_close(tmp_path, monkeypatch):
    """Review of Lot 2: the count of the records dropped beyond the cap was written only after a SUCCESSFUL
    rotation; a server stopped while still blocked lost it. ``close`` writes it (one line), else standard error."""
    def replace(source, target):
        raise _winfs.FileBusyError(target)

    for writable in (True, False):
        root = tmp_path / ("writable" if writable else "failing")
        err = io.StringIO()
        rotating = handler(root, max_bytes=1000, backups=2, replace=replace, stderr=err)
        rotating.retry_step = 200
        try:
            for index in range(120):
                emit(rotating, "memory_os_v4.server", f"record {index:03d} " + "d" * 40)
            dropped = rotating._dropped
            assert dropped > 0
            if not writable:
                monkeypatch.setattr(rotating, "_write", lambda record: (_ for _ in ()).throw(OSError(28, MARKER)))
        finally:
            rotating.close()
        lines = (root / "logs" / "server.log").read_text(encoding="utf-8").splitlines()
        notices = json_lines(err.getvalue())
        if writable:
            found = re.search(r": (\d+) log records dropped while the rotation was blocked \(file_busy\)$", lines[-1])
            assert found and int(found.group(1)) == dropped, lines[-1]
            assert notices == [{"log": "rotation_deferred", "code": "file_busy"}]
        else:
            assert not any("log records dropped" in line for line in lines)
            assert notices == [{"log": "rotation_deferred", "code": "file_busy"},
                               {"log": "records_dropped", "count": dropped, "code": "file_busy"}]
        assert MARKER not in err.getvalue()


def test_the_startup_diagnostics_classify_the_exceptions_of_this_log():
    """Review of Lot 2: ``SafeFormatter`` renders an exception as ``logsafe.exception_summary`` (``builtins.RuntimeError
    (message withheld)``); ``quickstart._startup_failure`` classifies the tail of ``server.err`` with
    ``diagnostics.exception_types``, which knew only the raw ``RuntimeError: ...`` lines: a lifespan failure logged by
    ``uvicorn.error`` reported ``exception_types: []``. Both forms are classified, by exact class, never echoed."""
    import sqlite3

    from memory_os_v4.ops.diagnostics import exception_types

    class Leak5c6dSentinelError(Exception):
        pass

    def formatted(exc):
        try:
            raise exc
        except BaseException:
            info = sys.exc_info()
        return logfile.SafeFormatter().format(record("uvicorn.error", logging.ERROR, "Traceback (startup)",
                                                     exc_info=info))

    try:
        try:
            raise sqlite3.OperationalError("locked " + MARKER)
        except sqlite3.OperationalError as inner:
            raise OSError("outer " + MARKER) from inner
    except OSError as chained:
        chain = chained
    texts = {"single": formatted(RuntimeError("boom " + MARKER)), "chain": formatted(chain),
             "foreign": formatted(Leak5c6dSentinelError(MARKER))}
    assert not any(MARKER in text for text in texts.values())
    assert exception_types(texts["single"]) == ["RuntimeError"]
    assert exception_types(texts["chain"]) == ["OSError", "sqlite3.OperationalError"]
    assert exception_types(texts["foreign"]) == ["other"]
    assert "Leak5c6d" not in json.dumps([exception_types(text) for text in texts.values()])
    # The raw form of 4.3.1 is still read, and a withheld message mid-line is not a class line.
    assert exception_types("RuntimeError: x\n2026 ERROR uvicorn.error pid=1: (message withheld)\n") == ["RuntimeError"]


def test_a_failing_write_gives_one_fixed_line_per_episode_and_the_server_goes_on(tmp_path, monkeypatch):
    err = io.StringIO()
    rotating = handler(tmp_path, stderr=err)
    real = rotating._write

    def failing(item):
        raise OSError(28, "No space left on device: " + MARKER)
    try:
        monkeypatch.setattr(rotating, "_write", failing)
        for _ in range(3):
            rotating.handle(record("memory_os_v4.server", logging.WARNING, "lost %s", MARKER))
        monkeypatch.setattr(rotating, "_write", real)
        emit(rotating, "memory_os_v4.server", "written again")
        monkeypatch.setattr(rotating, "_write", failing)
        rotating.handle(record("memory_os_v4.server", logging.WARNING, "lost %s", MARKER))
    finally:
        rotating.close()
    assert json_lines(err.getvalue()) == [{"log": "write_failed", "code": "OSError"}] * 2
    assert MARKER not in err.getvalue() and "lost" not in err.getvalue() and "Arguments" not in err.getvalue()
    assert "written again" in (tmp_path / "logs" / "server.log").read_text(encoding="utf-8")


def test_a_record_that_cannot_be_formatted_never_prints_its_message_or_arguments():
    root, err = logging.Logger("private-root"), io.StringIO()
    logfile.configure("stdio", environ={}, root=root, stderr=err)
    root.handle(record("memory_os_v4.server", logging.WARNING, "%d items", MARKER))
    root.handle(record("memory_os_v4.server", logging.WARNING, "%d items", MARKER))
    assert json_lines(err.getvalue()) == [{"log": "write_failed", "code": "TypeError"}]
    assert MARKER not in err.getvalue() and "items" not in err.getvalue()


def test_windows_a_second_handle_really_blocks_the_rotation_until_it_is_closed(tmp_path):
    """A reader without FILE_SHARE_DELETE (``_winfs.open`` itself) makes the real rename fail (winerror 32,
    ``FileBusyError`` after ``_winfs.replace``'s retries): the rotation is deferred, the writes go on; once the handle
    is closed the next attempt succeeds and the archive keeps the private DACL."""
    err = io.StringIO()
    rotating = handler(tmp_path, max_bytes=1000, backups=2, stderr=err)
    rotating.retry_step = 200
    logs = tmp_path / "logs"
    reader = None
    try:
        emit(rotating, "memory_os_v4.server", "record 000 " + "v" * 40)
        reader = _winfs.open(logs / "server.log", os.O_RDONLY)
        index = 1
        while not json_lines(err.getvalue()):
            emit(rotating, "memory_os_v4.server", f"record {index:03d} " + "v" * 40)
            index += 1
            assert index < 200
        assert json_lines(err.getvalue()) == [{"log": "rotation_deferred", "code": "file_busy"}]
        assert not (logs / "server.log.1").exists()
        os.close(reader)
        reader = None
        while not (logs / "server.log.1").exists():
            emit(rotating, "memory_os_v4.server", f"record {index:03d} " + "v" * 40)
            index += 1
            assert index < 400
    finally:
        if reader is not None:
            os.close(reader)
        rotating.close()
    assert private(logs / "server.log.1") and private(logs / "server.log")


# ------------------------------------------------------------------------------------------------------------ lock
def test_a_second_writer_of_the_same_file_stays_on_standard_error_and_the_lock_is_released_by_close(tmp_path):
    target = tmp_path / "ops" / "logs" / "server.log"
    first = logfile.open_handler(target, 1000, 2, stderr=io.StringIO())
    try:
        summary = refused(tmp_path, {FILE_ENV: str(target)})
        assert summary["code"] == "log_file_in_use"
        with pytest.raises(logfile.LogFileUnavailable) as caught:
            logfile.open_handler(target, 1000, 2)
        assert caught.value.code == "log_file_in_use" and str(caught.value) == "log_file_in_use"
        for index in range(30):
            emit(first, "memory_os_v4.server", f"record {index:03d} " + "u" * 40)
    finally:
        first.close()
    assert all_records(target.parent, 2)[-1] == 29
    again = logfile.open_handler(target, 1000, 2)
    again.close()


HOLDER = """
import sys
from memory_os_v4 import logfile
held = logfile.open_handler(sys.argv[1], 65536, 2)
print("READY", flush=True)
sys.stdin.read()
"""


def test_the_lock_is_taken_again_once_its_holder_process_is_gone(tmp_path):
    target = tmp_path / "logs" / "server.log"
    holder = subprocess.Popen([sys.executable, "-B", "-c", HOLDER, str(target)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={**os.environ, "PYTHONPATH": str(SRC)})
    try:
        assert holder.stdout.readline().strip() == b"READY", holder.stderr.read()[-2000:]
        with pytest.raises(logfile.LogFileUnavailable) as caught:
            logfile.open_handler(target, 65536, 2)
        assert caught.value.code == "log_file_in_use"
    finally:
        holder.kill()
        holder.wait(timeout=60)
        holder.stdin.close()
        holder.stdout.close()
        holder.stderr.close()
    taken = logfile.open_handler(target, 65536, 2)
    taken.close()


# ------------------------------------------------------------------------------------------------- server wiring
def test_run_sets_up_the_log_for_its_transport(monkeypatch):
    from memory_os_v4 import server
    seen = []
    monkeypatch.setattr(server.logfile, "configure", lambda transport: seen.append(transport) or "the setup")
    monkeypatch.setattr(server, "_run_http", lambda *args, **kwargs: None)
    monkeypatch.setattr(server, "_run_stdio", lambda: None)
    monkeypatch.setattr(server, "asyncio", SimpleNamespace(run=lambda coroutine: None))
    monkeypatch.setattr(server, "_selfcheck", lambda: 0)
    monkeypatch.setattr(server, "set_engine", lambda engine: None)
    monkeypatch.setattr(server, "_ignore_further_stops_windows", lambda: None)
    monkeypatch.setattr(server, "_log_setup", None)
    monkeypatch.delenv("MEMORY_V4_WRITE_MODE", raising=False)
    for argv in (["--transport", "http", "--port", "9"], [], ["--selfcheck"]):
        monkeypatch.setattr(sys, "argv", ["memory_os_v4.server", *argv])
        if argv == ["--selfcheck"]:
            with pytest.raises(SystemExit) as stopped:
                server.run()
            assert stopped.value.code == 0
        else:
            server.run()
    assert seen == ["http", "stdio", "selfcheck"] and server._log_setup == "the setup"


def test_the_http_transport_completes_the_log_after_the_bind(monkeypatch, caplog):
    from memory_os_v4 import server
    order = []
    monkeypatch.setattr(server, "_log_setup", SimpleNamespace(after_bind=lambda: order.append("after_bind")))
    monkeypatch.setattr(server, "_exit_cleanly_on_stop_signals", lambda: None)
    monkeypatch.setattr(server, "_build_http_app", lambda host, port: "app")
    monkeypatch.setattr(server, "_serve_http", lambda app, host, port, on_bound: (order.append(("bind", app, host,
                                                                                               port)), on_bound()))
    with caplog.at_level(logging.WARNING, logger="memory_os_v4.server"):
        server._run_http("127.0.0.1", 9)
    assert order == [("bind", "app", "127.0.0.1", 9), "after_bind"]
    assert "memory-os-v4 streamable HTTP on http://127.0.0.1:9/mcp/" in caplog.text


def test_uvicorn_runs_without_its_log_config_nor_access_log_and_on_bound_follows_a_successful_bind(monkeypatch):
    import uvicorn
    from memory_os_v4 import server
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        named = logging.getLogger(name)
        for attribute in ("level", "propagate", "handlers", "disabled"):
            monkeypatch.setattr(named, attribute, list(getattr(named, attribute)) if attribute == "handlers"
                                else getattr(named, attribute))
    seen, calls, outcome = {}, [], {"started": True}

    async def startup(self, sockets=None):
        config = self.config
        seen["config"] = (config.log_config, config.access_log, config.log_level, config.host, config.port)
        self.started = outcome["started"]

    monkeypatch.setattr(uvicorn.Server, "startup", startup)
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: asyncio.run(self.startup(sockets=sockets)))
    server._serve_http("app", "127.0.0.1", 9, lambda: calls.append("bound"))
    assert calls == ["bound"] and seen["config"] == (None, False, "warning", "127.0.0.1", 9)
    assert logging.getLogger("uvicorn.access").handlers == [] and not logging.getLogger("uvicorn.access").propagate
    outcome["started"] = False
    with pytest.raises(SystemExit) as stopped:
        server._serve_http("app", "127.0.0.1", 9, lambda: calls.append("bound"))
    assert stopped.value.code == 3 and calls == ["bound"]


def test_the_drill_servers_keep_their_whole_log_on_standard_error(tmp_path, monkeypatch):
    """``restore-drill`` (``backup._serve_and_count``) and the S4 private probe (``sqlite_probe.probe``) start a
    server with an inherited ``MEMORY_V4_OPS_DIR``: ``MEMORY_V4_LOG_FILE=-``, so it never writes nor locks the
    service's rotated log, and an inherited size variable is never validated."""
    from memory_os_v4.ops import backup
    from memory_os_v4.ops.settings import OpsSettings
    seen = {}

    class Exited:
        returncode = 1

        def poll(self):
            return 1

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 1

    def popen(argv, env=None, **kwargs):
        seen["env"] = env
        return Exited()
    root = tmp_path / "root"
    root.mkdir()
    (root / "items.jsonl").write_bytes(b"")
    monkeypatch.setenv(MAX_ENV, "bogus")
    dropped = ("MEMORY_V4_LOG_FORMAT", "MEMORY_V4_METRICS", "MEMORY_V4_OTLP_ENDPOINT")       # 4.5.0 (Lot 4)
    for name in dropped:
        monkeypatch.setenv(name, "bogus")
    monkeypatch.setattr(backup.subprocess, "Popen", popen)
    result = backup._serve_and_count(root, OpsSettings.from_env(), 9, 0)
    assert result == {"error": "temporary server exited (1)"}
    assert seen["env"][FILE_ENV] == "-" and seen["env"]["MEMORY_V4_DIR"] == str(root)
    assert not set(dropped) & set(seen["env"])
    probe = (SRC / "memory_os_v4" / "ops" / "sqlite_probe.py").read_text(encoding="utf-8")
    assert "    for name in PRIVATE_SERVER_DROPS:\n        env.pop(name, None)\n" in probe
    tree = ast.parse(probe)
    envs = [node for node in ast.walk(tree) if isinstance(node, ast.Dict)
            and {"MEMORY_V4_OPS_DIR", FILE_ENV} <= {key.value for key in node.keys if isinstance(key, ast.Constant)}]
    assert len(envs) == 1
    values = {key.value: value for key, value in zip(envs[0].keys, envs[0].values) if isinstance(key, ast.Constant)}
    assert isinstance(values[FILE_ENV], ast.Constant) and values[FILE_ENV].value == "-"


# -------------------------------------------------------------------------------------- real servers (R2, R3, R6)
def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def server_env(tmp_path, **extra) -> dict:
    token = tmp_path / "token"
    create_token(token)
    env = {key: value for key, value in os.environ.items() if not key.startswith("MEMORY_V4_LOG_")}
    env.update({"PYTHONPATH": str(SRC), "MEMORY_V4_DIR": str(tmp_path / "store"),
                "MEMORY_V4_OPS_DIR": str(tmp_path / "ops"), "MEMORY_V4_TOKEN_FILE": str(token),
                "MEMORY_V4_RELAY_JOURNAL_DIR": str(tmp_path / "relay"), "MEMORY_V4_BUILD_COMMIT": "a" * 40,
                "MEMORY_V4_EMBED_MODEL": "hash", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                "PYTHONDONTWRITEBYTECODE": "1", **extra})
    return env


def start(tmp_path, env, port, name="server"):
    err = tmp_path / f"{name}.stderr"
    with open(err, "wb") as stream:
        process = subprocess.Popen([sys.executable, "-B", "-m", "memory_os_v4.server", "--transport", "http",
                                    "--host", "127.0.0.1", "--port", str(port)], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=stream)
    return process, err


def wait_health(process, err, port, token):
    deadline = time.monotonic() + 120
    while True:
        request = urllib.request.Request(f"http://127.0.0.1:{port}/health",
                                         headers={"Authorization": "Bearer " + token})
        try:
            with urllib.request.urlopen(request, timeout=1) as response:
                if response.status == 200:
                    return
        except Exception:  # noqa: BLE001 - not listening yet
            pass
        assert process.poll() is None, err.read_text(encoding="utf-8", errors="replace")[-3000:]
        assert time.monotonic() < deadline, err.read_text(encoding="utf-8", errors="replace")[-3000:]
        time.sleep(0.1)


async def call_tool(url, token, name, arguments):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token}) as client:
        async with streamable_http_client(url, http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(name, arguments)
                return json.loads(result.content[0].text)


def test_a_real_http_server_writes_its_own_private_log_after_the_bind_and_never_a_third_party_message(tmp_path):
    """A cold server (no engine) with ``MEMORY_V4_LOG_LEVEL=DEBUG``: a tool call whose arguments hold the marker and
    fail validation. ``server.log`` (private) has the bind line and our validation line, never the marker nor a
    third-party DEBUG/INFO record (``mcp`` logs the whole payload in DEBUG); standard error (a file) has the JSON line
    and nothing after the bind; a stop ends with 0 (POSIX: SIGTERM)."""
    env = server_env(tmp_path, **{LEVEL_ENV: "DEBUG"})
    port = free_port()
    token = read_token(tmp_path / "token")
    process, err = start(tmp_path, env, port)
    try:
        wait_health(process, err, port, token)
        answer = asyncio.run(call_tool(f"http://127.0.0.1:{port}/mcp/", token, "memory_search",
                                       {"query": MARKER, "top_k": "many-" + MARKER}))
        assert answer["ok"] is False
    finally:
        process.terminate()
        code = process.wait(timeout=60)
    assert code == 0 or WINDOWS                     # Windows: terminate() is TerminateProcess, not a stop request
    log = tmp_path / "ops" / "logs" / "server.log"
    text = log.read_text(encoding="utf-8")
    errors = err.read_text(encoding="utf-8")
    assert f"memory-os-v4 streamable HTTP on http://127.0.0.1:{port}/mcp/" in text
    assert "validation error for tool memory_search" in text and "top_k" in text
    assert MARKER not in text + errors
    for line in (text + errors).splitlines():
        found = LINE.match(line)
        if found and not logfile.own(found.group("name")):
            assert found.group("level") in ("WARNING", "ERROR", "CRITICAL"), line
    assert json_lines(errors) == [{"log": "file", "path": str(log), "max_bytes": logfile.DEFAULT_MAX_BYTES,
                                   "backups": logfile.DEFAULT_BACKUPS}]
    assert "streamable HTTP" not in errors and "validation error" not in errors
    assert private(log) and private(log.with_name("server.log.lock")) and private(log.parent, 0o700)


def test_a_real_http_server_that_cannot_bind_creates_no_log_file_and_says_why_on_standard_error(tmp_path):
    env = server_env(tmp_path)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        process, err = start(tmp_path, env, busy.getsockname()[1])
        code = process.wait(timeout=120)
    errors = err.read_text(encoding="utf-8", errors="replace")
    assert code == 3, errors[-3000:]
    assert not (tmp_path / "ops" / "logs").exists()                  # R2: no file, no lock, no directory
    assert any((found := LINE.match(line)) and found.group("name") == "uvicorn.error"
               and found.group("level") == "ERROR" for line in errors.splitlines()), errors[-3000:]
    assert json_lines(errors) == [] and "streamable HTTP" not in errors


def test_a_real_http_server_with_an_invalid_log_variable_refuses_to_start_without_echoing_it(tmp_path):
    env = server_env(tmp_path, **{MAX_ENV: "bogus-" + MARKER})
    process, err = start(tmp_path, env, free_port())
    code = process.wait(timeout=120)
    errors = err.read_text(encoding="utf-8", errors="replace")
    assert code == 1 and "MEMORY_V4_LOG_MAX_BYTES must be an integer from 65536 to 1073741824" in errors, errors
    assert MARKER not in errors and not (tmp_path / "ops").exists()


def stdio_exchange(env, messages, timeout=120):
    """A REAL stdio server: each message of ``messages`` is written once the answer to the previous request has been
    read (by id); standard input is then closed. Returns (exit code, answers, standard error). Both pipes are drained
    by threads (portable: no ``select`` on a Windows pipe; a large standard error never blocks the server)."""
    import queue
    import threading

    process = subprocess.Popen([sys.executable, "-B", "-m", "memory_os_v4.server"], env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lines, chunks = queue.Queue(), []
    readers = [threading.Thread(target=lambda: [lines.put(line) for line in iter(process.stdout.readline, b"")],
                                daemon=True),
               threading.Thread(target=lambda: chunks.extend(iter(lambda: process.stderr.read(4096), b"")),
                                daemon=True)]
    for reader in readers:
        reader.start()
    answers = []
    try:
        for message in messages:
            process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            process.stdin.flush()
            while "id" in message:
                answer = json.loads(lines.get(timeout=timeout))
                if answer.get("id") == message["id"]:
                    answers.append(answer)
                    break
        process.stdin.close()
        code = process.wait(timeout=timeout)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for reader in readers:
            reader.join(timeout=30)
    return code, answers, b"".join(chunks).decode("utf-8", errors="replace")


def test_a_real_stdio_server_keeps_its_log_on_standard_error_and_creates_no_file(tmp_path):
    """stdio: one process per client, no single writer: the file variables are ignored, never validated. At DEBUG,
    a REAL exchange (review of Lot 2: a closed standard input proved nothing): ``initialize``, a tool call whose
    arguments hold the marker and fail validation, a request ``mcp`` itself cannot validate. ``mcp`` logs the whole
    JSON-RPC payload in DEBUG and the failed request with ``logging.warning`` on the root logger: standard error has
    neither the marker nor a third-party record below WARNING; ``mcp``'s warning is there, its message withheld."""
    env = server_env(tmp_path, **{FILE_ENV: str(tmp_path / "explicit.log"), MAX_ENV: "bogus", LEVEL_ENV: "DEBUG"})
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "test-logfile-440", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "memory_search", "arguments": {"query": MARKER, "top_k": "many-" + MARKER}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": 12345, "arguments": MARKER}},
    ]
    code, answers, errors = stdio_exchange(env, messages)
    assert code == 0, errors[-3000:]
    assert [answer["id"] for answer in answers] == [1, 2, 3] and "result" in answers[1] and "error" in answers[2]
    assert not (tmp_path / "ops").exists() and not (tmp_path / "explicit.log").exists()
    assert json_lines(errors) == []
    assert MARKER not in errors, errors[-3000:]
    found_lines = [(found, line) for line in errors.splitlines() if (found := LINE.match(line))]
    for found, line in found_lines:
        if not logfile.own(found.group("name")):
            assert found.group("level") in ("WARNING", "ERROR", "CRITICAL"), line
            assert line.endswith(": " + logfile.WITHHELD), line
    assert any(found.group("name") == "root" and found.group("level") == "WARNING" for found, _ in found_lines), errors
    assert any(found.group("name") == "memory_os_v4.server" and "validation error for tool memory_search" in line
               for found, line in found_lines), errors


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
