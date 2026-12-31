"""4.5.0, Lot 7: what the Windows logon task runs: the supervisor of ONE server, without a console.

    pythonw.exe -I -m memory_os_v4.ops.logon_run <ops_dir>/logon-task.json --sha256 <digest>

(``ops/service_windows.py`` writes that command; nobody types it.) It reads the private definition, refuses it unless its
bytes have the digest of the task, then:

- holds ``logon-task.lock`` for its whole life (one supervisor per installation; the proof that it runs);
- starts the recorded server as ``serve`` does, in a process group and a Job Object of its own (``_winfs.JobChild``): when
  this process ends, however it ends, Windows closes the job and nothing of the server is left; its console is created
  without a window (``CREATE_NO_WINDOW``), its standard error goes to the private ``logs/server.err``;
- starts it again when it ends by itself, after 10 s, doubled up to 5 min while it does not live a minute;
- on the stop event, sends the server the Ctrl+Break that ``serve`` sends, again every ``RESEND`` seconds while it lives (the
  venv's launcher ignores an event received before its interpreter exists; the server ignores the repetitions once its
  stop has begun), waits ``STOP_GRACE`` at most, and confirms by an empty job. Past that bound the job is ended (declared
  last resort, code 5);
- leaves ``logon-task.last.json``: its own exit code, the server's, and whether a Ctrl+Break was sent.

Exit codes: 0 clean stop; 2 refused before any start; 3 an error of this supervisor (the server ends with it); 4 the server
ended with another code than a clean stop (its own code is in the file above), or by itself before anything was sent; 5
ended by force after the bound.

Not covered (declared): a sign-out or a shutdown is not announced to a process without a window: the server then ends
without its clean stop and SQLite recovers its WAL at the next opening.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

from .. import _winfs
from . import wintask
from .serve import CREATE_NEW_PROCESS_GROUP, exit_code_windows
from .service_windows import (DEFINITION, LAST_RUN, LOCK, MAX_DEFINITION, RUN_RECORD, STEP, STOP_GRACE, _read_private,
                              parse_definition)

CREATE_NO_WINDOW = 0x0800_0000
RESTART_FIRST, RESTART_MAX, HEALTHY_SECONDS = 10.0, 300.0, 60.0
RESEND = 5.0
LOCK_ATTEMPTS = 20
LOG_LIMIT = 5 * 1024 * 1024               # logs/server.err is put aside (one file kept) before a start, beyond this
EXIT_CLEAN, EXIT_REFUSED, EXIT_FAILED, EXIT_ABRUPT, EXIT_FORCED = 0, 2, 3, 4, 5


def supervise(spawn, stop, interrupt, say, *, clock=time.monotonic, step: float = STEP, grace: float = STOP_GRACE) -> int:
    """Keep one child alive until ``stop.wait`` says so. ``spawn()`` gives a ``JobChild``; ``interrupt(pid)`` raises
    ``OSError`` when nothing could be sent; ``say(event, **facts)`` logs. No wait is longer than ``step``."""
    delay = RESTART_FIRST
    while True:
        started, child = clock(), None
        try:
            child = spawn()
        except OSError as exc:
            from .diagnostics import os_error_label
            say("server_not_started", error=os_error_label(exc))
        if child is not None:
            try:
                say("server_started", pid=child.pid)
                while child.poll() is None:
                    if stop.wait(step):
                        return _stop(child, interrupt, say, clock=clock, step=step, grace=grace)
                say("server_exited", code=child.returncode)
            finally:
                child.close()                    # the job dies with its handle: nothing of it is left behind
        delay = RESTART_FIRST if clock() - started >= HEALTHY_SECONDS else delay
        deadline = clock() + delay
        say("restart_scheduled", seconds=delay)
        while clock() < deadline:
            if stop.wait(min(step, max(0.0, deadline - clock()))):
                say("stopped", code=EXIT_CLEAN, server_code=None, sent=0)
                return EXIT_CLEAN
        delay = min(delay * 2, RESTART_MAX)


def _stop(child, interrupt, say, *, clock, step, grace) -> int:
    deadline, again, sent, code = clock() + grace, clock(), 0, None
    while clock() < deadline:
        if child.poll() is None and clock() >= again:
            try:
                interrupt(child.pid)
                sent, again = sent + 1, clock() + RESEND
            except OSError:
                pass                             # its console does not exist yet: tried again at the next step
        try:
            code = child.wait(timeout=step)
        except subprocess.TimeoutExpired:
            continue
        if child.active_processes() == 0:
            break
        time.sleep(0.02)                         # the launcher ended first: the interpreter it started is ending
    else:
        say("stop_forced", code=EXIT_FORCED, after_seconds=grace, server_code=code, sent=sent)
        child.terminate_job(1)
        return EXIT_FORCED
    # ``sent``: a server that ended by itself with 3 (uvicorn could not start) is never called a clean stop.
    result = EXIT_CLEAN if exit_code_windows(code, stop_requested=sent > 0) == 0 else EXIT_ABRUPT
    say("stopped", code=result, server_code=code, sent=sent)
    return result


def server_environment(definition: dict, environ) -> dict:
    """The user's environment without ``MEMORY_V4_*`` (as ``serve``) nor ``PYTHON*`` (a variable of some other tool must
    not choose the code the memory server runs), then the recorded one. ``PYTHONSAFEPATH``: the working directory is not on
    the import path."""
    kept = {name: value for name, value in environ.items() if not name.upper().startswith(("MEMORY_V4_", "PYTHON"))}
    return {**kept, **definition["env"], "PYTHONSAFEPATH": "1"}


def open_log(path: Path) -> int:
    """``logs/server.err`` appended, a private regular file of this user with one link, checked on this very handle."""
    fd = _winfs.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | _winfs.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not _winfs.is_private(info, mode=0o600, fd=fd):
        os.close(fd)
        raise PermissionError("the log is not a private file of this user")
    return fd


class Log:
    """``logs/server.err`` for the supervisor and, by its handle, for the server it starts."""

    def __init__(self, path: Path):
        self.path, self.fd = path, open_log(path)

    def say(self, name, **facts) -> None:
        line = {"logon_task": name, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **facts}
        os.write(self.fd, (json.dumps(line, sort_keys=True) + "\n").encode("utf-8"))

    def turn(self) -> None:
        """Between two servers only (nobody else holds the file): beyond ``LOG_LIMIT`` it replaces ``server.err.1``."""
        if os.fstat(self.fd).st_size <= LOG_LIMIT:
            return
        os.close(self.fd)
        try:
            _winfs.replace(self.path, self.path.with_name(self.path.name + ".1"))
        except OSError:
            pass                                 # held by a reader: tried again before the next start
        finally:
            self.fd = open_log(self.path)

    def close(self) -> None:
        os.close(self.fd)


def take_lock(path: Path, *, sleep=time.sleep) -> int:
    """The exclusive lock of the supervisor. ``status`` and ``start`` read it with a shared lock held for an instant: a
    refusal is tried again for 2 s before it means another supervisor (``BlockingIOError``)."""
    fd = _winfs.open(path, os.O_RDWR | os.O_CREAT | _winfs.O_NOFOLLOW, 0o600)
    for attempt in range(LOCK_ATTEMPTS):
        try:
            _winfs.lock(fd)
            return fd
        except BlockingIOError:
            if attempt == LOCK_ATTEMPTS - 1:
                os.close(fd)
                raise
            sleep(0.1)
        except BaseException:
            os.close(fd)
            raise


def write_record(path: Path, document: dict) -> None:
    from .auth import write_secret_file
    temporary = path.with_name(path.name + "." + os.urandom(6).hex())
    write_secret_file(temporary, json.dumps(document, sort_keys=True).encode("utf-8"))
    try:
        _winfs.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def load(path: Path, digest: str) -> dict:
    """The definition the task names, its bytes being those the task was registered with; ``ValueError`` otherwise."""
    data = _read_private(path, MAX_DEFINITION)
    if data is None or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("the definition is missing or is not the one of the task")
    definition = parse_definition(data)
    if Path(definition["ops_dir"]) / DEFINITION != path:
        raise ValueError("the definition belongs to another directory")
    return definition


def run(path: Path, digest: str, *, event=wintask.StopEvent, spawn=None, interrupt=wintask.send_ctrl_break,
        process=_winfs.ProcessHandle, environ=None, **bounds) -> int:
    """The whole life of the supervisor. Every refusal is one JSON line of ``logs/server.err``."""
    ops_dir, last = path.parent, {}
    log = Log(ops_dir / "logs" / "server.err")

    def say(name, **facts):
        log.say(name, **facts)
        last.update(facts if name in ("stopped", "stop_forced") else {})
    lock = stop = record = None
    try:
        try:
            definition = load(path, digest)
            lock = take_lock(ops_dir / LOCK)
        except BlockingIOError:
            say("refused", code="logon_task_running")
            return EXIT_REFUSED
        except (OSError, ValueError) as exc:
            from .diagnostics import os_error_label
            say("refused", code="logon_task_definition_refused", error=os_error_label(exc))
            return EXIT_REFUSED
        stop = event(wintask.new_event_name())
        me = process(os.getpid())
        record = {"pid": me.pid, "created": me.created, "event": stop.name, "server_pid": None}
        me.close()
        write_record(ops_dir / RUN_RECORD, record)       # from here a stop can be asked, even before any server runs
        env = server_environment(definition, os.environ if environ is None else environ)

        def start():
            log.turn()
            child = (spawn or _winfs.JobChild)(definition["argv"], env, stderr_fd=log.fd, cwd=str(ops_dir),
                                               creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW)
            try:
                write_record(ops_dir / RUN_RECORD, {**record, "server_pid": child.pid})
            except BaseException:
                child.close()
                raise
            return child
        code = supervise(start, stop, interrupt, say, **bounds)
        write_record(ops_dir / LAST_RUN, {"pid": record["pid"], "created": record["created"], "code": code,
                                          "server_code": last.get("server_code"), "sent": last.get("sent")})
        return code
    except Exception as exc:          # noqa: BLE001 - there is no console to show it: a listed class name in the log
        from .diagnostics import os_error_label
        say("failed", error=os_error_label(exc))
        return EXIT_FAILED
    finally:
        if stop is not None:
            stop.close()
            try:
                os.unlink(ops_dir / RUN_RECORD)
            except OSError:
                pass
        if lock is not None:
            os.close(lock)
        log.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="memory_os_v4.ops.logon_run")
    parser.add_argument("definition", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args(argv)
    if not _winfs.WINDOWS:
        print(json.dumps({"ok": False, "code": "logon_task_windows_only"}), file=sys.stderr)
        return EXIT_REFUSED
    return run(args.definition, args.sha256)


if __name__ == "__main__":
    sys.exit(main())
