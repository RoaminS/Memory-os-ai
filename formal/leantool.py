"""4.5.0, Lot 8: finds the pinned ``lean`` and compiles ``formal/`` without Lake (standard library only).

``lean`` is looked for in ``$LEAN``, then in the local untracked file ``formal/.lean-path`` (one line, the path of the
binary), then in ``PATH``. Nothing is ever downloaded. Another version than ``lean-toolchain`` is refused.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

FORMAL = Path(__file__).resolve().parent
# Every file of formal/, in dependency order: what is compiled is what is checked, ``Replay`` included.
MODULES = ("MemoryOS/Requests", "MemoryOS/WorkState", "MemoryOS/Temporal", "MemoryOS/Guard", "MemoryOS", "Replay")


class LeanUnavailable(RuntimeError):
    """No usable ``lean`` binary here: the Lean part of the checks cannot run."""


def pinned_version() -> str:
    return (FORMAL / "lean-toolchain").read_text(encoding="utf-8").strip().rsplit(":v", 1)[1]


def find_lean() -> Path:
    pointer = FORMAL / ".lean-path"
    named = os.environ.get("LEAN") or (pointer.read_text(encoding="utf-8").strip() if pointer.is_file() else None)
    found = named or shutil.which("lean")
    if not found or not Path(found).is_file():
        raise LeanUnavailable("no lean binary: set LEAN, write formal/.lean-path or put lean in PATH")
    version = subprocess.run([found, "--version"], capture_output=True, text=True, timeout=120).stdout
    if f"version {pinned_version()}," not in version:
        raise LeanUnavailable(f"lean {pinned_version()} is required, found: {version.strip() or 'unreadable version'}")
    return Path(found)


def environment(lean: Path, build: Path) -> dict:
    """The modules of ``build`` in ``LEAN_PATH``; the folder of ``lean`` first in ``PATH`` (``leanexport`` calls it). No
    other ``LEAN*`` variable is passed on: one of them could name another library."""
    kept = {key: value for key, value in os.environ.items() if not key.upper().startswith("LEAN")}
    return {**kept, "LEAN_PATH": str(build), "PATH": os.pathsep.join([str(lean.parent), os.environ.get("PATH", "")])}


def run(lean: Path, build: Path, *arguments: str, stdin: str | None = None, timeout: float = 1800,
        formal: Path = FORMAL, tool: str = "lean"):
    """One process of ``lean``, or of a ``tool`` beside it, with the compiled modules in its path; strict on UTF-8, no
    shell."""
    program = lean if tool == "lean" else lean.with_name(tool + lean.suffix)
    if not program.is_file():
        raise RuntimeError(f"{program.name} is missing beside {lean}")
    return subprocess.run([str(program), *arguments], cwd=formal, env=environment(lean, build),
                          input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=timeout)


def digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def compile_module(lean: Path, build: Path, module: str, formal: Path = FORMAL) -> tuple[str, tuple]:
    """Compiles one file; ``(what Lean said, (SHA-256 of the source, SHA-256 of its .olean))``. An ``.olean`` that was
    already there is removed first: the one that is read afterwards comes from this source. An error raises."""
    source, target = formal / f"{module}.lean", build / f"{module}.olean"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    before = digest(source)
    done = run(lean, build, "-o", str(target), f"{module}.lean", formal=formal)
    output = (done.stdout + done.stderr).strip()
    if done.returncode:
        raise RuntimeError(f"{module}.lean does not compile:\n{output}")
    if before is None or digest(source) != before or not target.is_file():
        raise RuntimeError(f"{module}.lean changed during its compilation, or gave no .olean")
    return output, (before, digest(target))


def compile_all(lean: Path, build: Path, formal: Path = FORMAL) -> tuple[list[str], dict[str, tuple]]:
    """Compiles every module in dependency order into ``build``: the warnings, and the digests of each module."""
    done = {module: compile_module(lean, build, module, formal) for module in MODULES}
    return [output for output, _ in done.values() if output], {module: digests for module, (_, digests) in done.items()}


def altered(build: Path, formal: Path, digests: dict[str, tuple]) -> list[str]:
    """What no longer is what ``compile_all`` read and wrote, and any other compiled file that Lean would find."""
    problems = [f"{module}: its source or its .olean changed during the check" for module, known in digests.items()
                if (digest(formal / f"{module}.lean"), digest(build / f"{module}.olean")) != known]
    wanted = {f"{module}.olean" for module in digests}
    found = {p.relative_to(build).as_posix() for pattern in ("*.olean*", "*.ir*") for p in build.rglob(pattern)}
    return problems + [f"{name}: a compiled file that comes from no source of formal/" for name in sorted(found - wanted)]
