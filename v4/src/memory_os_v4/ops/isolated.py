"""4.3.0, W4 (contract 4.3.0 E7, D12): the product's Python launched isolated (``-I -S``) on Windows, pywin32 included.

W0 (D19 of 4.2.0) measured ``pywin32`` 312 in a venv of the cell: ``-I`` imports it, ``-I -S`` does not (``site`` is not
imported, so neither ``site-packages`` nor the ``pywin32.pth`` that adds ``win32``, ``win32\\lib``, ``Pythonwin`` and
the DLL directory ``pywin32_system32`` is read), and ``-I -S`` with those paths given explicitly plus
``os.add_dll_directory(pywin32_system32)`` imports it. D12 keeps ``-I -S`` (isolation parity with macOS and Linux):

- ``windows_paths(venv)``: the paths, computed from the venv (Windows layout ``<venv>\\Lib\\site-packages``), never from
  the environment nor from the running interpreter; ``check_paths`` refuses (``IsolatedLaunchRefused``, code
  ``pywin32_path_missing``, the path named) when one of them is not a directory, or is a reparse point (a link is
  never followed to find a path the venv does not hold);
- ``windows_argv(venv, module=... | code=..., args=...)``: ``<venv>\\Scripts\\python.exe -I -S -B -c BOOT <paths> -m
  <module> <args>`` (or ``-c <code>``). ``BOOT``, standard library only, runs FIRST in the isolated child: it checks
  every path again (same refusal, on stderr as one JSON line, exit code 2: nothing of the product is imported),
  appends the four ``sys.path`` entries, calls ``os.add_dll_directory`` on ``pywin32_system32`` (the handle is kept
  for the life of the process), then runs the module as ``__main__`` (``runpy``) or the code.

Scope (declared): the product's launchers with ``-I -S`` today are the two SQLite probes (``sqlite_runtime.
probe_target`` and the bootstrap's ``PROBE_SCRIPT``): standard library only, they run ANY interpreter (a bare CPython
before its venv exists, the python.org one refused by E1), never import pywin32, and keep their command unchanged.
Every launcher of the product's code with ``-I -S`` on Windows goes through ``windows_argv``
(``test_service_windows_430.py`` guards the list); the qualification launchers of W7 (P4, P7) are its users.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .. import _winfs

PYWIN32_SYS_PATH = ("win32", os.path.join("win32", "lib"), "Pythonwin")
PYWIN32_DLL_DIRECTORY = "pywin32_system32"
ISOLATION_FLAGS = ("-I", "-S", "-B")
REFUSAL_EXIT = 2

BOOT = r'''import json, os, stat, sys
paths = json.loads(sys.argv[1])
for path in (*paths["sys_path"], paths["dll_directory"]):
    try:
        info = os.stat(path, follow_symlinks=False)
        fit = stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400
    except OSError:
        fit = False
    if not fit:
        print(json.dumps({"ok": False, "code": "pywin32_path_missing", "path": path}), file=sys.stderr)
        sys.exit(2)
sys.path.extend(paths["sys_path"])
_memory_os_dll_directory = os.add_dll_directory(paths["dll_directory"])
if sys.argv[2] == "-m":
    import runpy
    sys.argv = [sys.argv[3], *sys.argv[4:]]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
else:
    code, sys.argv = sys.argv[3], ["-c", *sys.argv[4:]]
    exec(compile(code, "<memory-os-isolated>", "exec"), {"__name__": "__main__"})
'''


class IsolatedLaunchRefused(RuntimeError):
    def __init__(self, code: str, message: str, path: str | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.path = path


def windows_paths(venv) -> dict:
    """The interpreter, the four ``sys.path`` entries and the DLL directory of pywin32, computed from ``venv``."""
    venv = Path(venv).absolute()
    site = venv / "Lib" / "site-packages"
    return {"python": str(venv / "Scripts" / "python.exe"),
            "sys_path": [str(site), *(str(site / sub) for sub in PYWIN32_SYS_PATH)],
            "dll_directory": str(site / PYWIN32_DLL_DIRECTORY)}


def check_paths(paths: dict) -> None:
    """Refuse (``pywin32_path_missing``) unless every path is a directory that is no reparse point."""
    for path in (*paths["sys_path"], paths["dll_directory"]):
        target = Path(path)
        if _winfs.is_link(target) or not target.is_dir():
            raise IsolatedLaunchRefused("pywin32_path_missing", f"{path} is not a directory of the venv (-I -S "
                                        "needs site-packages, win32, win32\\lib, Pythonwin and pywin32_system32)",
                                        path)


def windows_argv(venv, *, module: str | None = None, code: str | None = None, args=()) -> list:
    """The isolated command (``-I -S -B``) of the venv, pywin32 importable; refused when a path is missing."""
    if (module is None) == (code is None):
        raise ValueError("exactly one of module and code")
    paths = windows_paths(venv)
    check_paths(paths)
    payload = json.dumps({"sys_path": paths["sys_path"], "dll_directory": paths["dll_directory"]})
    return [paths["python"], *ISOLATION_FLAGS, "-c", BOOT, payload,
            *(("-m", module) if module is not None else ("-c", code)), *map(str, args)]
