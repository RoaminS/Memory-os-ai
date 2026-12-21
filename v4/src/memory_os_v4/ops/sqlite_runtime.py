"""SQLite library loaded by THIS interpreter, verified before any install (SETUP_4_1_0.md §3).

No side effect at import, no ML import. ``inspect`` opens an in-memory database only and writes
nothing. ``wal_probe`` is the functional proof used at apply time: it creates one throwaway
database inside the private directory it is given and removes it with its ``-wal``/``-shm``.

Two attestations exist and are never confused: this module speaks for the interpreter of the
running command; the running server publishes its own ``capabilities.store.sqlite_version``.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import sysconfig

from .. import _winfs
from ..sqlite_store import MIN_SQLITE

MIN_VERSION = MIN_SQLITE  # the engine floor itself, never a second constant
PROBE_NAME = ".sqlite-wal-probe.sqlite3"
WAL_PROOF = "WAL obtained on the volume of the probe directory only"

# ---- 4.1.1 (contract §3): two routes to a conformant SQLite, never a second journal mode ----
# (a) any durable interpreter whose LOADED SQLite meets the floor, whatever its provider;
# (i) a standalone CPython obtained through uv: a named, consented download, never implicit.
# Only the value read back counts: a provider name or a declared version proves nothing.
UV_MINIMUM = (0, 13, 9)  # older uv releases only offer CPython builds carrying SQLite 3.50.4
STANDALONE_BUILD = "20261110"
STANDALONE_SOURCE = "python-build-standalone " + STANDALONE_BUILD + " (github.com/astral-sh/python-build-standalone), via uv"
STANDALONE_SQLITE_DECLARED = "3.53.1"  # declared by the build, to be read back after installation
# One named acquisition per cell that has a route (i). The reference cell uses route (a) only.
# ``request`` is the complete uv key (implementation, exact version, system, architecture, libc):
# never a bare minor that a later uv could resolve to another interpreter. uv has no request
# syntax for the build itself (uv 0.13.9 help): the build is pinned by naming it here and by
# CHECKING it after installation (``standalone_check``), never by trusting what uv picked.
# ``megabytes`` is the size of the ``install_only.tar.gz`` asset of that build and architecture on the
# GitHub release ``20261110``, in decimal MB rounded to 0.1 (x86_64: 49,244,720 bytes). Windows x86_64 (4.3.0 W3 r1):
# the asset uv really downloads there, ``cpython-3.11.18+20261110-x86_64-pc-windows-msvc-install_only_stripped.tar.gz``,
# 25,470,122 bytes (``uv python install`` log of windows-dev: 24.3 MiB; its install_only twin is 49,079,288 bytes).
STANDALONE_CPYTHON = {
    "macos-arm64-py312": {"python": "3.12.16", "megabytes": 25.4, "request": "cpython-3.12.16-macos-aarch64-none"},
    "macos-arm64-py313": {"python": "3.13.18", "megabytes": 25.6, "request": "cpython-3.13.18-macos-aarch64-none"},
    "ubuntu2404-arm64-py311": {"python": "3.11.18", "megabytes": 49.5,
                               "request": "cpython-3.11.18-linux-aarch64-gnu"},
    "ubuntu2404-x86_64-py311": {"python": "3.11.18", "megabytes": 49.2,
                                "request": "cpython-3.11.18-linux-x86_64-gnu"},
    "windows-x86_64-py311": {"python": "3.11.18", "megabytes": 25.5,
                             "request": "cpython-3.11.18-windows-x86_64-none"},
}
# E1 (4.3.0, W3): the cells where route (i) is the ONLY route. Route (a) (any durable interpreter whose SQLite
# meets the floor) does not exist there: the interpreter must be the standalone CPython named for the cell, proven
# by EXECUTING it (``probe_target`` then ``standalone_check``: exact Python version, SQLite read back >= the floor,
# python-build-standalone, build ``STANDALONE_BUILD``). The python.org CPython of Windows (3.11.9, SQLite 3.45.1 for
# the 3.11 line, W0) is refused by construction, and so would be any other build, whatever its SQLite.
STANDALONE_ONLY_CELLS = ("windows-x86_64-py311",)
# E1 (4.3.0, W3 r1, Codex W3 r1 B1): what IDENTIFIES the named build on a standalone-only cell. A ``BUILD`` file can be
# planted next to any CPython 3.11.18; the bytes of the build's own binaries cannot be imitated. SHA-256 of the files
# of the named build that the interpreter executes or loads to read its SQLite (the venv launcher that uv copies as
# ``Scripts\python.exe``, ``python.exe``, ``python311.dll`` and its C runtime, ``_sqlite3.pyd``, ``sqlite3.dll``),
# relative to the root of the installation. Provenance (2026-12-01, ``dev430/pbs-w3-v1/``): the official asset
# ``archive`` of the GitHub release 20261110 of astral-sh/python-build-standalone,
# ``cpython-3.11.18+20261110-x86_64-pc-windows-msvc-install_only_stripped.tar.gz`` (25,470,122 bytes), its SHA-256
# ``archive_sha256`` equal to the line of the release's published ``SHA256SUMS`` and to the digest GitHub reports for
# the asset, extracted, the files hashed. The STRIPPED asset, because it is the one uv downloads and installs on
# Windows: the binaries of the ``install_only`` asset differ (same sizes, other bytes; windows-dev run 46539012241,
# ``pbs-w3-v1/compare-uv-77b4ca2-v1.json``). Compared on windows-2025 with the installation that ``uv python install``
# makes (same run, job w3-lock, ``uv-install-files.json``): the 7 pinned files byte for byte identical
# (``pbs-w3-v1/compare-uv-stripped-v1.json``). They are hashed by THIS process (``standalone_installation``), never by the probed child, under
# the ``home`` of the venv's ``pyvenv.cfg``, which must be the ``base_prefix`` the interpreter reports.
STANDALONE_BINARIES = {
    "windows-x86_64-py311": {
        "distribution": "cpython-3.11.18+20261110-x86_64-pc-windows-msvc",
        "archive": "cpython-3.11.18+20261110-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
        "archive_sha256": "f31751f4a8483f5ac7cd77ad83f8dfb80d9f2a7245bff1585e27516c777fb46f",
        "launcher": "Lib/venv/scripts/nt/python.exe",
        "files": {
            "DLLs/_sqlite3.pyd": "e89edfb4aa7f35af43233a75709528594552323ff3302205e97312d18009ad76",
            "DLLs/sqlite3.dll": "58784ea24420e100a6a7079f096d598979cd97053dd88c38f3ffb10db82ec25c",
            "Lib/venv/scripts/nt/python.exe": "5f30bb77bd52857b933c7140f5ecc853491626a8710e7ce52ced8575073e5697",
            "python.exe": "b9320a58fbdfcd88365dee9648aeee290fa5654919c7f7717578be3e479af809",
            "python311.dll": "e96245f1ad6b7d33b297844280165c617f4399215b7d30ac7af78c5833df8196",
            "vcruntime140.dll": "d5e4d9a3e835fa679450145d6a7d94e36573a509317111904d9b3712c30d9066",
            "vcruntime140_1.dll": "1f2d41c4aa5db0bc33ebf7b66d72943a817d7ce6cbe880502a9403823633093f",
        },
    },
}
STANDALONE_BINARY_MAX_BYTES = 64 * 1024 * 1024      # python311.dll is 5.8 MB: anything far larger is not the build
VENV_CONFIG = "pyvenv.cfg"
DEFAULT_VENV = "~/.memory-os/venv"
# "/cache/uv/" alone (4.1.0) missed the real uv cache, ~/.cache/uv: its two default spellings are named.
EPHEMERAL_MARKERS = ("/cache/uv/", "/.cache/uv/", "/Caches/uv/", "pip-build-env", "uvx")
READBACK = 'import sqlite3; print(sqlite3.sqlite_version)'
# Run BY the target interpreter (``probe_target``): the same checks as ``inspect`` plus what
# identifies the interpreter. Standard library only, in-memory database only, one JSON line.
PROBE_SCRIPT = r"""
import json, os, platform, sys, sysconfig
out = {"executable": sys.executable, "base_prefix": sys.base_prefix, "python": list(sys.version_info[:3]),
       "implementation": platform.python_implementation().lower(), "sys_version": sys.version,
       "standalone": bool(sysconfig.get_config_var("PYTHON_BUILD_STANDALONE")), "build": None,
       "sqlite": None, "json1": False, "wal_compiled": False, "fts5": False, "loaded": False}
try:
    with open(os.path.join(sys.base_prefix, "BUILD"), encoding="utf-8") as handle:
        out["build"] = handle.read(64).strip() or None
except OSError:
    pass
try:
    import sqlite3
    connection = sqlite3.connect(":memory:")
    out["loaded"] = True
    out["sqlite"] = list(sqlite3.sqlite_version_info[:3])
    try:
        out["json1"] = connection.execute("SELECT json_extract(?, '$.a')", ('{"a": 7}',)).fetchone()[0] == 7
    except Exception:
        pass
    try:
        options = {str(row[0]).upper() for row in connection.execute("PRAGMA compile_options")}
        out["wal_compiled"] = "OMIT_WAL" not in options
        out["fts5"] = "ENABLE_FTS5" in options
    except Exception:
        pass
    connection.close()
except Exception:
    pass
print(json.dumps(out))
"""
PROBE_TIMEOUT = 30


def _dotted(version) -> str:
    return ".".join(str(part) for part in version)


def inspect(*, module=None) -> dict:
    """Report on the loaded library; the first failing check sets ``code``."""
    checks = {"loaded": False, "version": False, "json1": False, "wal_compiled": False}
    report = {"ok": False, "code": None, "version": None, "minimum": _dotted(MIN_VERSION),
              "checks": checks, "fts5": False, "writes": "none"}

    def refuse(code: str) -> dict:
        if report["code"] is None:
            report["code"] = code
        return report

    try:
        if module is None:
            import sqlite3 as module
        connection = module.connect(":memory:")
    except Exception:  # unloadable library or unusable build: a refusal, never a crash
        return refuse("sqlite_runtime_unavailable")
    try:
        checks["loaded"] = True
        try:
            version = tuple(int(part) for part in module.sqlite_version_info[:3])
            report["version"] = _dotted(version)
            checks["version"] = version >= tuple(MIN_VERSION)
        except (TypeError, ValueError, AttributeError):
            checks["version"] = False
        if not checks["version"]:
            refuse("sqlite_runtime_too_old")
        try:
            row = connection.execute("SELECT json_extract('{\"a\": 7}', '$.a')").fetchone()
            checks["json1"] = bool(row) and row[0] == 7
        except Exception:
            checks["json1"] = False
        if not checks["json1"]:
            refuse("sqlite_json_missing")
        try:
            options = {str(row[0]).upper() for row in connection.execute("PRAGMA compile_options")}
            checks["wal_compiled"] = "OMIT_WAL" not in options
            report["fts5"] = "ENABLE_FTS5" in options  # informational: the store uses no FTS table
        except Exception:
            checks["wal_compiled"] = False
        if not checks["wal_compiled"]:
            refuse("sqlite_wal_unavailable")
    finally:
        try:
            connection.close()
        except Exception:  # noqa: S110 - closing only
            pass
    report["ok"] = report["code"] is None
    return report


def wal_probe(directory, *, module=None) -> dict:
    """Functional WAL proof inside ``directory`` (apply time only); the probe database is removed.

    Declared limit: it proves WAL on the volume of ``directory`` only. WAL on the volume of the
    store is proven by the engine when it opens the store, then by the readiness check.
    """
    directory = Path(directory)
    target = directory / PROBE_NAME
    report = {"ok": False, "code": "sqlite_wal_unavailable", "journal_mode": None, "proves": WAL_PROOF}
    connection = None
    try:
        if module is None:
            import sqlite3 as module
        connection = module.connect(str(target))
        row = connection.execute("PRAGMA journal_mode=WAL").fetchone()
        mode = str(row[0]).lower() if row else None
        report["journal_mode"] = mode
        if mode == "wal":
            report.update(ok=True, code=None)
    except Exception:  # noqa: S110 - said by the report (ok: False)
        pass
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: S110 - closing only
                pass
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                Path(str(target) + suffix).unlink()
            except OSError:
                pass
    return report


def is_ephemeral(python) -> bool:
    """A throwaway interpreter (uvx, uv cache, pip build environment): never installed from."""
    return any(marker in str(python) for marker in EPHEMERAL_MARKERS)


def triplet(value):
    """``(major, minor, patch)`` of an exact ``x.y.z`` text, else None."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        return None
    return tuple(int(part) for part in value.split("."))


def provider() -> str:
    """Informational only (never a decision): how THIS interpreter was built."""
    return "python-build-standalone" if sysconfig.get_config_var("PYTHON_BUILD_STANDALONE") else "other"


def uv_version(text) -> dict:
    """Parse the output of ``uv --version`` (given by the caller; nothing is executed here)."""
    match = re.match(r"\s*uv\s+([0-9]+)\.([0-9]+)\.([0-9]+)(?![0-9.]*[a-zA-Z-])", text or "")
    version = tuple(int(part) for part in match.groups()) if match else None
    report = {"version": _dotted(version) if version else None, "minimum": _dotted(UV_MINIMUM),
              "ok": version is not None and version >= UV_MINIMUM, "code": None}
    if not report["ok"]:
        report["code"] = "uv_unreadable" if version is None else "uv_too_old"
    return report


_POWERSHELL_PLAIN = re.compile(r"[A-Za-z0-9_.:/\\+=-]+")
_POWERSHELL_QUOTES = "'\u2018\u2019\u201a\u201b"     # PowerShell reads all five as a single quote


def powershell_line(command) -> str:
    """One command for Windows PowerShell 5.1 (4.3.0 W3 r1): the call operator ``&`` then the executable, always in
    single quotes (a quoted path alone would be a string, not a command); every other argument as is when it holds
    only plain characters, else in single quotes (literal: no ``$`` expansion), every single-quote character doubled."""
    def quoted(value, force=False):
        text = str(value)
        if not force and _POWERSHELL_PLAIN.fullmatch(text):
            return text
        return "'" + "".join(char * 2 if char in _POWERSHELL_QUOTES else char for char in text) + "'"
    return " ".join(["&", quoted(command[0], force=True), *(quoted(part) for part in command[1:])])


def install_commands(remedy) -> str:
    """The two route (i) commands, the second run only if the first succeeded: ``a && b`` for a POSIX shell; for
    PowerShell 5.1, which has no ``&&``, ``a; if ($LASTEXITCODE -eq 0) { b }`` (4.3.0 W3 r1)."""
    first, second = remedy["command_lines"][:2]
    if remedy.get("shell") == "powershell":
        return f"{first}; if ($LASTEXITCODE -eq 0) {{ {second} }}"
    return f"{first} && {second}"


def standalone_plan(cell_id, *, venv=DEFAULT_VENV, uv="uv"):
    """Route (i) for ``cell_id``: what would be acquired and the exact commands. Runs nothing.

    None when the cell has no named standalone CPython. The first command is the only download and
    is launched by the user; the venv creation forbids any further interpreter download.
    ``commands`` are argument lists: no shell reads them, so ``~`` is expanded here (``venv`` and
    ``uv`` keep the spelling of the caller for display); ``command_lines`` are the same commands
    quoted for a POSIX shell, so a path with spaces can be pasted as is; on a Windows cell (4.3.0 W3 r1) they are
    Windows PowerShell 5.1 commands (``powershell_line``) and ``shell`` says ``powershell``.
    """
    record = STANDALONE_CPYTHON.get(cell_id)
    if record is None:
        return None
    version, request = record["python"], record["request"]
    venv_path, uv_path = os.path.expanduser(str(venv)), os.path.expanduser(str(uv))
    windows = cell_id.startswith("windows-")  # 4.3.0 (W3): the venv layout and the shell of the CELL, not the host
    python = venv_path + ("\\Scripts\\python.exe" if windows else "/bin/python")
    commands = [[uv_path, "python", "install", request],
                [uv_path, "venv", "--python", request, "--managed-python", "--no-python-downloads", venv_path],
                [python, "-c", READBACK]]
    quote = powershell_line if windows else shlex.join
    return {"route": "i", "cell_id": cell_id, "download": True, "implicit_download": False,
            "shell": "powershell" if windows else "posix",
            "uv_minimum": _dotted(UV_MINIMUM), "venv": venv, "venv_path": venv_path, "python": python,
            "request": request, "build": STANDALONE_BUILD, "commands": commands,
            "command_lines": [quote(command) for command in commands], "minimum": _dotted(MIN_VERSION),
            "sqlite_declared": STANDALONE_SQLITE_DECLARED, "sqlite_attested": None,
            "acquisitions": [{"object": "CPython " + version, "source": STANDALONE_SOURCE, "version": version,
                              "megabytes": record["megabytes"], "destination": "uv managed Python directory"}],
            "limits": "declared SQLite version only: the cell stays untested until the venv reads back "
                      f">= {_dotted(MIN_VERSION)}; the build {STANDALONE_BUILD} is named, then checked after "
                      "installation (standalone_check), because uv has no request syntax for a build; "
                      f"uv flags checked against the help of uv {_dotted(UV_MINIMUM)}, never executed here"}


def probe_target(python, *, run=subprocess.run, timeout=PROBE_TIMEOUT) -> dict:
    """``inspect`` for ANOTHER interpreter: ``python`` is executed and reads back its own SQLite.

    The report has the shape of ``inspect`` plus ``target`` (what the interpreter says of itself).
    An interpreter that cannot be run or answers anything else is ``sqlite_runtime_unattested``:
    never assumed conformant, never described with the library of the running command. The child
    runs isolated (``-I -S``: no PYTHON* variable, no user site, ``site`` not imported, hence no
    ``.pth`` file and no sitecustomize of the target), writes no bytecode and opens an in-memory
    database only.
    """
    report = {"ok": False, "code": "sqlite_runtime_unattested", "version": None, "minimum": _dotted(MIN_VERSION),
              "checks": {"loaded": False, "version": False, "json1": False, "wal_compiled": False}, "fts5": False,
              "writes": "none", "probed": str(python), "target": None}
    try:
        result = run([str(python), "-I", "-S", "-B", "-c", PROBE_SCRIPT], capture_output=True, text=True, timeout=timeout,
                     env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if result.returncode != 0:
            return report
        target = json.loads((result.stdout or "").strip().splitlines()[-1])
        version = None if target["sqlite"] is None else tuple(int(part) for part in target["sqlite"])
        python_version = tuple(int(part) for part in target["python"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError):
        return report
    if not isinstance(target, dict) or len(python_version) != 3 or (version is not None and len(version) != 3):
        return report
    checks = report["checks"]
    checks.update(loaded=target.get("loaded") is True, version=version is not None and version >= tuple(MIN_VERSION),
                  json1=target.get("json1") is True, wal_compiled=target.get("wal_compiled") is True)
    report.update(version=_dotted(version) if version else None, fts5=target.get("fts5") is True,
                  target={"executable": target.get("executable"), "base_prefix": target.get("base_prefix"),
                          "python": _dotted(python_version), "implementation": target.get("implementation"),
                          "standalone": target.get("standalone") is True, "build": target.get("build"),
                          "sys_version": target.get("sys_version")})
    report["code"] = next((code for name, code in (("loaded", "sqlite_runtime_unavailable"),
                                                   ("version", "sqlite_runtime_too_old"),
                                                   ("json1", "sqlite_json_missing"),
                                                   ("wal_compiled", "sqlite_wal_unavailable")) if not checks[name]), None)
    report["ok"] = report["code"] is None
    return report


def _read_unfollowed(path, *, max_bytes=STANDALONE_BINARY_MAX_BYTES) -> bytes | None:
    """The bytes of the regular file ``path``, opened by ``_winfs`` without following a link (a reparse point on
    Windows); ``None`` when it is absent, a link, not a regular file, larger than ``max_bytes`` or unreadable."""
    try:
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    except OSError:
        return None
    try:
        handle = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    try:
        with handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            data = handle.read(max_bytes + 1)
    except OSError:
        return None
    return data if len(data) <= max_bytes else None


def plain_final_path(path):
    """One spelling per final path (4.3.0 W3 r2): ``\\\\?\\UNC\\server\\share\\…`` becomes ``\\\\server\\share\\…`` and
    ``\\\\?\\C:\\…`` becomes ``C:\\…`` (the forms ``GetFinalPathNameByHandleW`` and ``realpath`` may give for the same
    directory); anything else is unchanged. Comparisons then go through ``os.path.normcase``."""
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _final_directory(path) -> str | None:
    """The final path of the directory ``path`` (links resolved: Windows ``GetFinalPathNameByHandleW``
    through ``_winfs``, POSIX ``realpath``), in its plain spelling, or ``None`` when it is not a readable directory."""
    try:
        if _winfs.WINDOWS:
            return plain_final_path(_winfs.directory_final_path(path))
        final = os.path.realpath(path)
        return final if os.path.isdir(final) else None
    except (OSError, ValueError):
        return None


class _HeldRoot:
    """The root of the installation, identified ONCE and held for the whole check (4.3.0 W3 r2, Codex W3 r2 B1).

    Windows: ONE ``_winfs.confined_root`` handle on ``home`` (no reparse point; shared for reading and writing but not
    for deletion, so the root cannot be renamed, replaced or deleted while it is held, nor, NTFS refusing it, any of its
    ancestors); ``final`` is the final path read on THAT handle, and every file is read by ``_winfs.read_confined``
    against that held root (the file's own handle, no reparse point, its final path strictly below the root's final
    path re-read on the held handle). Nothing is reopened by path to identify the root again. POSIX (only simulated:
    the rule applies to the Windows cell): ``realpath`` of ``home``, then no link from the root down to the file and
    ``_read_unfollowed``; declared limit there: the root is not held."""

    def __init__(self, home):
        self._confined = None
        if _winfs.WINDOWS:
            self._confined = _winfs.confined_root(home)
            self.final = plain_final_path(self._confined.final)
        else:
            final = os.path.realpath(home)
            if not os.path.isdir(final):
                raise NotADirectoryError(f"{home} is not a directory")
            self.final = final

    def read(self, relative: str, *, max_bytes=STANDALONE_BINARY_MAX_BYTES) -> bytes | None:
        """``relative`` (``/``-separated) below the held root, read without following any link; else ``None``."""
        parts = relative.split("/")
        if not all(parts) or ".." in parts or "." in parts:
            return None
        if self._confined is not None:
            try:
                data = _winfs.read_confined(os.path.join(self._confined.final, *parts), self._confined,
                                            max_bytes=max_bytes)
            except OSError:
                return None
            return data if len(data) <= max_bytes else None
        current = self.final
        for part in parts:
            current = os.path.join(current, part)
            try:
                if _winfs.is_link(current):
                    return None
            except OSError:
                return None
        return _read_unfollowed(current, max_bytes=max_bytes)

    def close(self) -> None:
        if self._confined is not None:
            self._confined.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def venv_home(python) -> dict:
    """The ``home`` of the venv of the interpreter ``python``, read by THIS process in its ``pyvenv.cfg`` (no link
    followed). As CPython looks for it: next to the executable, else one directory up (``Scripts`` on Windows, ``bin``
    elsewhere). ``home`` is the first ``home = ...`` line, as CPython reads it; a second one is refused."""
    executable = Path(str(python))
    for directory in (executable.parent, executable.parent.parent):
        config = directory / VENV_CONFIG
        if not os.path.lexists(config):
            continue
        data = _read_unfollowed(config, max_bytes=65536)
        try:
            text = data.decode("utf-8") if data is not None else None
        except UnicodeDecodeError:
            text = None
        homes = [] if text is None else [value.strip() for key, equal, value in
                                         (line.partition("=") for line in text.splitlines())
                                         if equal and key.strip().lower() == "home"]
        if len(homes) != 1 or not homes[0]:
            return {"config": str(config), "home": None, "problem": "unreadable, a link, or not exactly one home line"}
        return {"config": str(config), "home": homes[0], "problem": None}
    return {"config": None, "home": None, "problem": f"no {VENV_CONFIG} next to {executable} or one directory up"}


def standalone_installation(python, base_prefix, cell_id, *, checkpoint=None) -> dict:
    """E1 (4.3.0 W3 r1, B1): is the installation that ``python`` runs the named build, byte for byte?

    Everything is read by THIS process, never by the probed child: the ``home`` of the venv's ``pyvenv.cfg``
    (``venv_home``) must be, as final normalized paths, the ``base_prefix`` that the executed interpreter reported
    (else ``standalone_home_unattested`` / ``standalone_home_mismatch``); below that root every file of
    ``STANDALONE_BINARIES[cell_id]["files"]`` is hashed, opened without following a link, and the venv's own
    executable ``python`` must be the build's venv launcher (else ``standalone_binaries_unattested`` when a file cannot
    be read, ``standalone_binaries_mismatch`` when its bytes differ). ``build`` is the ``BUILD`` file that uv writes at
    that root, read here too (an additional check, never a proof on its own).

    By construction (4.3.0 W3 r2): the root is opened ONCE (``_HeldRoot``) and held for the whole check; its final
    path is read on that handle and compared with the reported ``base_prefix``; ``BUILD`` and every pinned file are
    read against that held root, never by reopening a path to identify it again. ``checkpoint`` (tests only) is
    called once the root is identified and held, before anything is hashed.

    Declared limit: ``base_prefix`` is what the executed interpreter says of itself. An interpreter deliberately
    modified to lie about it is outside the threat model: executing it is already executing arbitrary code.
    """
    pinned = STANDALONE_BINARIES.get(cell_id)
    result = {"ok": False, "code": None, "cell_id": cell_id, "distribution": (pinned or {}).get("distribution"),
              "python": str(python), "config": None, "home": None, "base_prefix": base_prefix, "root": None,
              "build": None, "files": {}, "mismatches": [], "unreadable": []}
    if pinned is None:
        result["code"] = "standalone_not_named"
        return result
    home = venv_home(python)
    result.update(config=home["config"], home=home["home"])
    if home["home"] is None or not base_prefix:
        result.update(code="standalone_home_unattested", problem=home["problem"] or "no base_prefix reported")
        return result
    try:
        held = _HeldRoot(home["home"])
    except (OSError, ValueError):
        result.update(code="standalone_home_unattested", problem="home is not a directory that can be held (a link, "
                      "a reparse point, absent or unreadable)")
        return result
    with held:
        reported = _final_directory(base_prefix)
        if reported is None:
            result.update(code="standalone_home_unattested", problem="base_prefix is not a readable directory")
            return result
        if os.path.normcase(held.final) != os.path.normcase(reported):
            result.update(code="standalone_home_mismatch", root=held.final, base_prefix_final=reported,
                          problem=f"home {home['home']} is not the base_prefix {base_prefix} of the executed interpreter")
            return result
        result["root"] = held.final
        if checkpoint is not None:
            checkpoint(result)
        build = held.read("BUILD", max_bytes=64)
        try:
            result["build"] = build.decode("utf-8").strip() or None if build is not None else None
        except UnicodeDecodeError:
            result["build"] = None
        entries = [(relative, held.read(relative), expected) for relative, expected in pinned["files"].items()]
    entries.append(("<venv launcher> " + str(python), _read_unfollowed(python), pinned["files"][pinned["launcher"]]))
    for name, data, expected in entries:
        found = None if data is None else hashlib.sha256(data).hexdigest()
        result["files"][name] = {"expected": expected, "found": found}
        if found is None:
            result["unreadable"].append(name)
        elif found != expected:
            result["mismatches"].append(name)
    result["code"] = ("standalone_binaries_mismatch" if result["mismatches"] else
                      "standalone_binaries_unattested" if result["unreadable"] else None)
    result["ok"] = result["code"] is None
    return result


def standalone_check(report, cell_id) -> dict:
    """After installation: is the probed interpreter the standalone CPython named for ``cell_id``?

    ``report`` comes from ``probe_target``. The Python version must be the named one exactly and
    the SQLite read back must meet the floor. The build: uv writes the python-build-standalone
    release into ``BUILD`` at the root of a managed installation; when that file is readable it
    must say ``STANDALONE_BUILD``. Anything else REFUSES, an unreadable file included
    (``standalone_build_unattested``): an exact Python version does not identify a build, and an
    unproven build is never accepted as the named one.

    On a cell of ``STANDALONE_BINARIES`` (4.3.0 W3 r1, B1: ``windows-x86_64-py311``) a ``BUILD`` file proves nothing
    by itself (it can be planted next to any CPython): the installation must moreover BE the named build, byte for
    byte, as ``standalone_installation`` reads it in THIS process (``home`` of ``pyvenv.cfg`` = reported
    ``base_prefix``, pinned binaries, venv launcher); ``BUILD`` is then read by this process too, under that root, as an
    additional check. A report that was not obtained by executing the interpreter (no ``probed``) proves nothing.
    Declared limit: an interpreter deliberately modified to lie about its ``base_prefix`` is outside the threat
    model (executing it is already executing arbitrary code).
    """
    record, target = STANDALONE_CPYTHON.get(cell_id), (report or {}).get("target") or {}
    if record is None:
        return {"ok": False, "code": "standalone_not_named", "cell_id": cell_id, "python": None, "sqlite": None,
                "build": None, "build_state": "unattested", "expected": None}
    pinned, installation = STANDALONE_BINARIES.get(cell_id), None
    if pinned is not None:
        probed = (report or {}).get("probed")
        installation = (standalone_installation(probed, target.get("base_prefix"), cell_id) if probed else
                        {"ok": False, "code": "standalone_home_unattested", "build": None,
                         "problem": "not read back by executing the interpreter"})
    build = installation["build"] if installation is not None else target.get("build")
    state = "unattested" if not build else "attested" if build == STANDALONE_BUILD else "mismatch"
    # Windows (4.3.0, W3; windows-dev run 46502423867): the sysconfig of a Windows CPython exposes its install scheme
    # only, never ``PYTHON_BUILD_STANDALONE`` (the CPython of uv as the python.org one). There the
    # python-build-standalone fact is the installation itself, identical to the named build (W3 r1); every other
    # cell is unchanged.
    standalone = target.get("standalone") is True or (installation is not None and installation["ok"])
    facts = {"python": target.get("python") == record["python"], "sqlite": bool((report or {}).get("ok")),
             "standalone": standalone, "build": state == "attested"}
    if installation is not None:
        facts.update(home=not str(installation["code"] or "").startswith("standalone_home_"),
                     binaries=installation["ok"])
    code = None if all(facts.values()) else ("standalone_python_mismatch" if not facts["python"] else
                                             (report or {}).get("code") or "sqlite_runtime_unattested"
                                             if not facts["sqlite"] else installation["code"]
                                             if installation is not None and installation["code"] else
                                             "standalone_build_" + state
                                             if not facts["build"] else "standalone_not_python_build_standalone")
    expected = {"python": record["python"], "build": STANDALONE_BUILD, "sqlite_minimum": _dotted(MIN_VERSION)}
    if pinned is not None:
        expected["distribution"] = pinned["distribution"]
    checked = {"ok": code is None, "code": code, "cell_id": cell_id, "python": target.get("python"),
               "sqlite": (report or {}).get("version"), "build": build, "build_state": state, "checks": facts,
               "expected": expected}
    if installation is not None:
        checked["installation"] = installation
    return checked


def server_attestation(value, *, running=True) -> dict:
    """The value published by the running server (``capabilities.store.sqlite_version``)."""
    if not running:
        return {"version": None, "ok": None, "state": "not_running", "code": None}
    version = triplet(value)
    if version is None:
        return {"version": None, "ok": False, "state": "unattested", "code": "sqlite_runtime_unattested"}
    ok = version >= tuple(MIN_VERSION)
    return {"version": value, "ok": ok, "state": "attested" if ok else "too_old",
            "code": None if ok else "sqlite_runtime_too_old"}


def attestation(report, *, python, cell_id=None, server=None, built_by=None, executable=None) -> dict:
    """Both read-back values and the route, from an ``inspect`` report. Pure: nothing is executed.

    ``interpreter`` is the library read back by the interpreter that ``report`` describes: the one
    running this command (``inspect``), or the target itself when it is another one
    (``probe_target``, whose report says so in ``probed``; the provider and the executable are
    then the target's, never those of the running command). ``server`` is the value published by
    the service once it runs. Route ``a``: durable interpreter, conformant library; ``i``: the
    same on a standalone CPython; ``none``: refused, with ``message``.
    """
    target = report.get("target") if report.get("probed") else None
    if report.get("probed"):
        executable = executable or (target or {}).get("executable") or report["probed"]
        if built_by is None:
            built_by = "unknown" if target is None else "python-build-standalone" if target["standalone"] else "other"
    built_by = provider() if built_by is None else built_by
    durable = not is_ephemeral(python)
    conformant = bool(report.get("ok"))
    route = "none" if not (durable and conformant) else "i" if built_by == "python-build-standalone" else "a"
    code = report.get("code") if not conformant else None if durable else "runtime_unqualified"
    remedy = standalone_plan(cell_id) if not conformant else None
    # E1: on a standalone-only cell, a conformant library is not enough: the interpreter must be proven, by executing
    # it, to be the standalone CPython named for the cell. An in-process report (``inspect``) proves nothing there.
    standalone = None
    if cell_id in STANDALONE_ONLY_CELLS:
        standalone = standalone_check(report if report.get("probed") else None, cell_id)
        if route != "none" and standalone["ok"]:
            route, built_by = "i", "python-build-standalone"     # proven by the check, not by the sysconfig flag
        elif route != "none":
            route, code, remedy = "none", "standalone_required", standalone_plan(cell_id)
    result = {"minimum": _dotted(MIN_VERSION), "route": route, "ok": route != "none", "code": code,
              "durable": durable, "provider": built_by, "standalone_only": standalone is not None,
              "standalone": standalone,
              "interpreter": {"version": report.get("version"), "ok": conformant, "code": report.get("code"),
                              "executable": executable or sys.executable, "target_python": str(python),
                              "read_by": "target" if report.get("probed") else "command",
                              "python": (target or {}).get("python") if report.get("probed")
                              else _dotted(sys.version_info[:3])},
              "server": server or server_attestation(None, running=False),
              "remedy": remedy, "message": None, "journal_modes": "WAL only (no DELETE fallback)"}
    if not conformant:
        result["message"] = refusal_message(report, cell_id=cell_id, remedy=remedy)
    elif code == "standalone_required":
        result["message"] = standalone_required_message(report, standalone, cell_id=cell_id, remedy=remedy)
    return result


def standalone_required_message(report, standalone, *, cell_id, remedy) -> str:
    """E1 refusal on a standalone-only cell: the interpreter is not proven to be the named standalone CPython."""
    subject = f"the target interpreter {report['probed']}" if report.get("probed") else "this interpreter"
    found = ("it was not read back by executing it" if not report.get("probed") else
             f"found Python {standalone.get('python')}, build {standalone.get('build')}, "
             f"{standalone.get('code')}")
    item = remedy["acquisitions"][0]
    return (f"standalone_required: cell {cell_id} admits only the standalone CPython {item['version']} build "
            f"{STANDALONE_BUILD} obtained through uv, proven by executing it; {subject} is not ({found}); route (a) "
            f"does not exist on this cell, whatever the SQLite of the interpreter; nothing written. Route (i), a "
            f"DOWNLOAD you launch yourself ({item['object']}, {item['source']}, about {item['megabytes']} MB; needs "
            f"uv >= {remedy['uv_minimum']}): " + install_commands(remedy)
            + f"; then read it back ({remedy['command_lines'][2]}): it must print >= {remedy['minimum']}, install "
            "memory-os-ai in that venv under the constraints of the cell and re-preview from it")


def refusal_message(report, *, cell_id=None, remedy=None) -> str:
    """Actionable refusal of an unfit library; names every download, launches none."""
    code = report.get("code") or "sqlite_runtime_unavailable"
    # A probed report speaks for the target interpreter, named by its path; never for this command.
    subject = f"the target interpreter {report['probed']}" if report.get("probed") else "this interpreter"
    unfit = ("could not be read back by executing it" if code == "sqlite_runtime_unattested" else
             f"is unfit (version {report.get('version')}, minimum {report.get('minimum')})")
    route_a = ("Route (a) does not exist on this cell (E1): only the standalone CPython named for it is admitted"
               if cell_id in STANDALONE_ONLY_CELLS else
               "Route (a): run quickstart from any durable Python of this cell whose loaded SQLite "
               f"meets the minimum (check: python -c \"{READBACK}\")")
    message = (f"{code}: SQLite loaded by {subject} {unfit}; nothing written; no other journal mode and no implicit "
               "download. " + route_a)
    if remedy is None:
        return message + ("; no standalone CPython is named for this cell" if cell_id else "") + ", then re-preview"
    item = remedy["acquisitions"][0]
    return (message + f". Route (i), a DOWNLOAD you launch yourself ({item['object']}, {item['source']}, about "
            f"{item['megabytes']} MB; needs uv >= {remedy['uv_minimum']}): "
            + install_commands(remedy) + f"; then read it back ({remedy['command_lines'][2]}): "
            f"it must print >= {remedy['minimum']} (declared {remedy['sqlite_declared']}, not yet attested), "
            f"install memory-os-ai in that venv under the constraints of the cell and re-preview from it")
