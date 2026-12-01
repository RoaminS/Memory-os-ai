"""Windows processes and the ``claude`` command line (4.3.0, W5; contract 4.3.0 §3 W5, D14; 4.2.0 Lot 2 W5).

Two things that POSIX does with ``pgrep`` and ``PATH``, done the Windows way, with the same discipline:

- **Processes: ``tasklist``** (``%SystemRoot%\\System32\\tasklist.exe`` by its absolute path, never through PATH),
  ``/FO CSV /NH``, the WHOLE list. ``tasklist`` has no documented exit codes beyond 0 for success; only 0 is a
  reading. It is deliberately run without ``/FI``: a filter that matches nothing prints a localized ``INFO:`` line on
  standard output with return code 0, which cannot be told apart from an unreadable answer. The whole list is read
  instead, and it must contain THIS process (``own_pid``): that is the proof that the answer is complete and was
  parsed. Every non-empty line must be exactly 5 CSV fields with a decimal process number; the bytes are decoded as
  UTF-8, else in the console OEM code page (cp850, cp437…), else the ANSI one (cp1252…), strictly; a NUL byte
  (UTF-16) is refused. Any other outcome (no ``tasklist.exe``, a failure to start it, a return code other than 0, a
  timeout, an undecodable or malformed answer, our own process missing) is None: indeterminate, NEVER "no process".
  The wait is a sequence of steps of at most ``WAIT_STEP`` (0.5 s, E6), so Ctrl+C is served between two steps.
- **The ``claude`` command line** (``resolve_cli``): the rule of ``shutil.which`` with ``PATHEXT`` (each directory of
  ``PATH`` in order, each extension of ``PATHEXT`` in order), except that only ABSOLUTE directories are searched:
  Python 3.11's ``shutil.which`` puts the current directory first on Windows, and a command of the current directory
  is never run (same rule as the bootstrap). ``.exe``/``.com``: run directly. ``.cmd``/``.bat`` (npm's
  ``claude.cmd``): run by ``cmd.exe /d /s /c`` (``/d``: no AutoRun), and only when every argument holds letters,
  digits and the punctuation ``BATCH_SAFE`` (no ``" % ! ^ & | < > ( )``, no control character): ``cmd.exe`` would
  otherwise interpret them (BatBadBut); else ``client_cli_unsafe_arguments`` and nothing is run. A ``claude.ps1``
  alone (no ``.exe``/``.cmd`` before it): ``client_cli_powershell_only``, nothing run (PowerShell's execution policy
  and quoting are not ours to drive). Never ``shell=True``. The command runs inside a Job Object of its own
  (``_winfs.JobChild``, KILL_ON_JOB_CLOSE): at the deadline or on Ctrl+C the whole tree (``cmd.exe``, ``node``) is
  terminated, never left writing ``.claude.json`` behind a reported failure.
"""
from __future__ import annotations

import csv
import ntpath
import os
import re
import subprocess
import time

from .. import _winfs

WAIT_STEP = 0.5                 # E6: every wait of this module is cut in steps of at most 0.5 s
TASKLIST_TIMEOUT = 10.0
TASKLIST_ARGS = ("/FO", "CSV", "/NH")
TASKLIST_FIELDS = 5             # "Image Name","PID","Session Name","Session#","Mem Usage"
# Images that may be a writer of the store: the server is run by a Python interpreter (``python -m
# memory_os_v4.server``, ``serve``'s child) or by the console scripts of the server. ``tasklist`` shows no command
# line: every such image counts, except this process and its venv launcher (its parent, when that is a Python image).
WRITER_IMAGES = frozenset({"python.exe", "pythonw.exe", "memory-os-ai.exe", "memory-os-v4.exe"})
LAUNCHER_IMAGES = frozenset({"python.exe", "pythonw.exe"})
# Claude Desktop's process (classic and MSIX installs). The native Claude Code command line has the same image name:
# a running one is counted too (conservative: "quit Claude Desktop" is asked, never assumed).
CLAUDE_IMAGE = "claude.exe"
DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC"
EXE_EXTENSIONS = frozenset({".exe", ".com"})
BATCH_EXTENSIONS = frozenset({".cmd", ".bat"})
BATCH_SAFE = frozenset(" _-.:\\/=+@~,#$'[]{}")
CLI_TIMEOUT = 30.0
_DIGITS = re.compile(r"[0-9]+")
_EXTENSION = re.compile(r"\.[A-Za-z0-9]+")
_HOST = object()


class CliRefused(Exception):
    """The ``claude`` command line cannot be run safely; nothing was run. ``code`` is the stable refusal code."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------------------------- console bytes
def system_directory() -> str | None:
    """``GetSystemDirectoryW`` (``C:\\Windows\\System32``), or None off Windows or when it fails."""
    if not _winfs.WINDOWS:
        return None
    import ctypes
    buffer = ctypes.create_unicode_buffer(260)
    length = ctypes.WinDLL("kernel32", use_last_error=True).GetSystemDirectoryW(buffer, 260)
    return buffer.value if 0 < length < 260 else None


def console_codepages() -> tuple[str, ...]:
    """The OEM then ANSI code pages of this Windows (``cp850``, ``cp1252``…); empty off Windows."""
    if not _winfs.WINDOWS:
        return ()
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32")
    return tuple(f"cp{page}" for page in (kernel32.GetOEMCP(), kernel32.GetACP()) if page)


def decode_console(data: bytes, codepages) -> tuple[str, str] | None:
    """(text, codec) of console output: UTF-8, else each code page in order, all strict; None when none decodes it
    or when it holds a NUL byte (UTF-16 or garbage)."""
    if not isinstance(data, (bytes, bytearray)) or b"\x00" in data:
        return None
    for codec in ("utf-8", *codepages):
        try:
            return bytes(data).decode(codec), codec
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def parse_tasklist(data: bytes, *, own_pid: int, codepages=()) -> list[tuple[str, int]] | None:
    """[(image, pid)] of a ``tasklist /FO CSV /NH`` answer, or None when it is not a complete, readable list.

    Every non-empty line must be exactly ``TASKLIST_FIELDS`` CSV fields, a non-empty image name and a decimal
    process number; ``own_pid`` must be listed (an answer without the process that reads it is not the list)."""
    decoded = decode_console(data, codepages)
    if decoded is None:
        return None
    rows = []
    for line in decoded[0].splitlines():
        if not line.strip():
            continue
        try:
            fields = next(csv.reader([line], strict=True))
        except (csv.Error, StopIteration):
            return None
        if len(fields) != TASKLIST_FIELDS or not fields[0] or not _DIGITS.fullmatch(fields[1]):
            return None
        rows.append((fields[0], int(fields[1])))
    if not rows or own_pid not in {pid for _, pid in rows}:
        return None
    return rows


# ---------------------------------------------------------------------------------------------- stepped commands
def run_stepped(argv, *, timeout: float, step: float = WAIT_STEP, popen=subprocess.Popen) -> tuple[int, bytes] | None:
    """(return code, standard output bytes) of a short command, waited in steps of at most ``step`` seconds (E6);
    None at the deadline (the process is killed). Standard input is the null device, standard error is discarded."""
    process = popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + max(0.0, float(timeout))
    try:
        while True:
            remaining = deadline - time.monotonic()
            try:
                out, _ = process.communicate(timeout=max(0.01, min(step, remaining)))
                return process.returncode, out or b""
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    return None
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.communicate(timeout=step)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass


def tasklist(*, run=None, timeout: float = TASKLIST_TIMEOUT, system_dir=_HOST, own_pid: int | None = None,
             codepages=None) -> list[tuple[str, int]] | None:
    """[(image, pid)] of every process, read by ``tasklist.exe /FO CSV /NH``; None when that observation failed.

    ``run`` (tests): a ``subprocess.run``-like callable, called with ``capture_output=True`` and ``timeout``; by
    default the command is waited by steps (``run_stepped``)."""
    directory = system_directory() if system_dir is _HOST else system_dir
    if not directory:
        return None
    exe = os.path.join(directory, "tasklist.exe")
    if not os.path.isfile(exe):
        return None
    argv = [exe, *TASKLIST_ARGS]
    try:
        if run is None:
            answer = run_stepped(argv, timeout=timeout)
            if answer is None:
                return None
            code, out = answer
        else:
            result = run(argv, capture_output=True, timeout=timeout)
            code, out = result.returncode, result.stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if code != 0:
        return None
    return parse_tasklist(out, own_pid=os.getpid() if own_pid is None else own_pid,
                          codepages=console_codepages() if codepages is None else tuple(codepages))


def writers_in(rows, *, own_pid: int, parent_pid: int | None) -> list[str]:
    """The lines (``"<pid> <image>"``) of the possible writers in a ``tasklist`` reading: every ``WRITER_IMAGES``
    process except this one and its parent when the parent is a Python image (the venv launcher)."""
    images = {pid: image.casefold() for image, pid in rows}
    excluded = {own_pid}
    if parent_pid is not None and images.get(parent_pid) in LAUNCHER_IMAGES:
        excluded.add(parent_pid)
    return [f"{pid} {image}" for image, pid in rows if image.casefold() in WRITER_IMAGES and pid not in excluded]


def writer_processes(*, timeout: float = TASKLIST_TIMEOUT, run=None, system_dir=_HOST) -> list[str] | None:
    """Windows ``backup._writer_processes``: the possible writers; ``[]`` only on a complete reading without any;
    None when the reading failed (never "no writer")."""
    own = os.getpid()
    rows = tasklist(run=run, timeout=timeout, system_dir=system_dir, own_pid=own)
    if rows is None:
        return None
    return writers_in(rows, own_pid=own, parent_pid=os.getppid())


def image_running(image: str, *, run=None, timeout: float = 5.0, system_dir=_HOST) -> bool | None:
    """Whether a process of this image name runs (compared case-folded); None when the reading failed."""
    rows = tasklist(run=run, timeout=timeout, system_dir=system_dir)
    if rows is None:
        return None
    return any(name.casefold() == image.casefold() for name, _ in rows)


def claude_app_code(*, run=None, system_dir=_HOST) -> int:
    """The ``pgrep -x Claude`` return code the callers read: 1 only when a complete reading shows no ``claude.exe``;
    0 when one runs; None (indeterminate, never "not running") when the reading failed."""
    running = image_running(CLAUDE_IMAGE, run=run, system_dir=system_dir)
    return None if running is None else (0 if running else 1)


# ---------------------------------------------------------------------------------------------- claude command line
def _path_dirs(environ) -> list[str]:
    out = []
    for entry in (environ.get("PATH") or "").split(";"):
        entry = entry.strip().strip('"')
        if entry and ntpath.isabs(entry) and entry not in out:
            out.append(entry)
    return out


def resolve_cli(name: str, *, environ=None, isfile=os.path.isfile) -> dict:
    """``{"kind", "path"}`` for the command ``name``: kind ``exe``, ``batch``, ``other`` (another extension of
    PATHEXT came first: ``.js``, ``.vbs``…), ``powershell-only`` (only ``name.ps1`` exists in PATH), ``absent``."""
    env = os.environ if environ is None else environ
    extensions = [ext for ext in (env.get("PATHEXT") or DEFAULT_PATHEXT).split(";") if _EXTENSION.fullmatch(ext)]
    directories = _path_dirs(env)
    for directory in directories:
        for ext in extensions:
            candidate = ntpath.join(directory, name + ext)
            if isfile(candidate):
                lowered = ext.lower()
                kind = "exe" if lowered in EXE_EXTENSIONS else "batch" if lowered in BATCH_EXTENSIONS else "other"
                return {"kind": kind, "path": candidate}
    for directory in directories:
        candidate = ntpath.join(directory, name + ".ps1")
        if isfile(candidate):
            return {"kind": "powershell-only", "path": candidate}
    return {"kind": "absent", "path": None}


def batch_problem(arguments) -> str | None:
    """Why these arguments cannot be given to a ``.cmd`` through ``cmd.exe`` safely, or None."""
    for argument in arguments:
        text = str(argument)
        if not text:
            return "an empty argument"
        for ch in text:
            if ord(ch) < 32 or ord(ch) == 127 or not (ch.isalnum() or ch in BATCH_SAFE):
                return f"the character {ch!r} (U+{ord(ch):04X})"
    return None


def cli_refusal(resolution: dict, arguments, *, paste: str) -> CliRefused | None:
    """The refusal to run the resolved command with ``arguments`` (``paste``: the command to run by hand), or None."""
    kind = resolution.get("kind")
    if kind == "absent":
        return CliRefused("client_cli_missing: the claude CLI is not on PATH; Claude Code is configured only through "
                          "claude mcp add --scope user", "client_cli_missing")
    if kind == "powershell-only":
        return CliRefused(f"client_cli_powershell_only: only {resolution['path']} was found (no claude.exe nor "
                          "claude.cmd before it); a PowerShell script is not run by Memory OS, nothing written: run "
                          f"this in PowerShell: {paste}", "client_cli_powershell_only")
    if kind == "other":
        return CliRefused(f"client_cli_unsupported: {resolution['path']} is not an .exe nor a .cmd; nothing run, "
                          f"nothing written: run this yourself: {paste}", "client_cli_unsupported")
    if kind == "batch":
        problem = batch_problem([resolution["path"], *arguments])
        if problem:
            return CliRefused(f"client_cli_unsafe_arguments: {resolution['path']} is a batch file run by cmd.exe and "
                              f"its command line would hold {problem}, which cmd.exe interprets; nothing run, nothing "
                              f"written: run this yourself: {paste}", "client_cli_unsafe_arguments")
    return None


def command_line(resolution: dict, arguments, *, cmd_exe: str) -> str:
    """The exact Windows command line: ``claude.exe args`` (MSVC quoting), or ``"cmd.exe" /d /s /c "<line>"`` for a
    batch file (``/s``: the outer quotes are removed and the rest runs verbatim; arguments checked first)."""
    inner = subprocess.list2cmdline([resolution["path"], *[str(a) for a in arguments]])
    if resolution["kind"] == "exe":
        return inner
    if resolution["kind"] != "batch" or batch_problem([resolution["path"], *arguments]):
        raise CliRefused("client_cli_unsafe_arguments: refused", "client_cli_unsafe_arguments")
    return f'"{cmd_exe}" /d /s /c "{inner}"'


def run_cli(resolution: dict, arguments, *, env: dict, timeout: float = CLI_TIMEOUT, step: float = WAIT_STEP,
            paste: str = "") -> int | None:
    """Return code of the resolved command, run in a Job Object of its own, waited by steps; None at the deadline
    (the whole job is terminated). ``CliRefused`` before anything runs when it cannot be run safely."""
    refusal = cli_refusal(resolution, arguments, paste=paste)
    if refusal is not None:
        raise refusal
    directory = system_directory()
    if not directory:
        raise CliRefused("client_cli_unsupported: the system directory of Windows is unknown", "client_cli_unsupported")
    line = command_line(resolution, arguments, cmd_exe=ntpath.join(directory, "cmd.exe"))
    with open(os.devnull, "wb") as null:
        child = _winfs.JobChild(None, env, stderr_fd=null.fileno(), stdout_fd=null.fileno(), command_line=line)
        try:
            deadline = time.monotonic() + max(0.0, float(timeout))
            while True:
                try:
                    return child.wait(timeout=max(0.01, min(step, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        child.terminate_job(1)
                        return None
        finally:
            child.close()       # KILL_ON_JOB_CLOSE: nothing of the command outlives this (Ctrl+C included)
