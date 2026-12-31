"""4.2.0, replay R1 (contract §3 Lot 3 point 4): the bench tooling never reads nor writes a production path, and stops
on the operator's resource thresholds before any download or heavy write.

Production, for this machine (Romain, 2026-11-29): the 4.0.7 store and service (``~/.memory-os-v4``, its clone
``~/Memory-os-ai``, its runtimes ``~/.memory-os-runtime``, its configuration and state, its launchd agents) and the
shared Hugging Face cache that the production runtime reads (``~/.cache/huggingface``). Since the owned model cache:
the data folder of every installation (``~/.local/share/memory-os``: its store, its models). Comparisons ignore case, as
the default APFS volume does, and are made on the path as given AND on the real path of EVERY existing prefix of it
(a link at any level cannot lead into production). A path with a ``..`` component is refused outright: once a link
precedes it, its lexical and real meanings differ, so it is never "validated" under one meaning and opened under the
other. Callers use the path this module returns, never the one they were given.

Files and trees read by R1 (data, provenance, model cache, plan directory) are CONFINED: no symbolic link anywhere,
regular files and directories only, so what was checked is what is read.

Standard library only and loadable on its own (Python >= 3.9): the independent runtime verifier (``r1_verify``)
imports it under the system interpreter, before the candidate runtime is ever executed.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat

try:
    import pwd
except ImportError:         # Windows: no password database; the profile folder is the home
    pwd = None

PRODUCTION_ROOTS = (".memory-os-v4", "Memory-os-ai", ".memory-os-runtime", ".config/memory-os",
                    ".local/state/memory-os", ".local/share/memory-os", "Library/LaunchAgents", ".cache/huggingface")


class ConfinementRefused(ValueError):
    """A path is, or leads into, production; or a confined file or tree holds a link or a special file."""


def operator_home() -> Path:
    """The REAL home of the running user (password database), whatever HOME says."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir) if pwd else Path(os.path.expanduser("~"))


def production_roots(home: Path | None = None) -> tuple[Path, ...]:
    """The production roots under the operator's real home AND under ``home`` (or HOME) when it differs: a private
    or empty HOME can add roots, never remove the real ones (Codex, R1 tooling round 2)."""
    homes = [operator_home()]
    extra = Path(home) if home else (Path(os.environ["HOME"]) if os.environ.get("HOME") else None)
    if extra is not None and extra.is_absolute() and extra not in homes:
        homes.append(extra)
    return tuple(base / root for base in homes for root in PRODUCTION_ROOTS)


def _folded(path: Path) -> tuple[str, ...]:
    return tuple(part.casefold() for part in path.parts)


def _under(path: Path, root: Path) -> bool:
    candidate, base = _folded(path), _folded(root)
    return candidate[:len(base)] == base


def deepest_existing(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    while not os.path.lexists(path):
        path = path.parent
    return path


def refuse_production(path, *, what: str, home: Path | None = None) -> Path:
    """The absolute path to use, or ConfinementRefused when it has a ``..`` component or is, or leads (through a
    link at any level), inside a production root."""
    if ".." in Path(path).parts:
        raise ConfinementRefused(f"{what}: {path} has a '..' component; refused (ambiguous behind a link)")
    absolute = Path(os.path.abspath(path))              # without '..', abspath only drops '.' and extra slashes
    candidates = [absolute] + [Path(os.path.realpath(prefix)) / absolute.relative_to(prefix)
                               for prefix in (absolute, *absolute.parents) if os.path.lexists(prefix)]
    roots = production_roots(home)
    real_roots = tuple(Path(os.path.realpath(deepest_existing(root))) / root.relative_to(deepest_existing(root))
                       for root in roots)
    for candidate in candidates:
        for root in (*roots, *real_roots):
            if _under(candidate, root):
                raise ConfinementRefused(f"{what}: {absolute} is a production path (under {root}); refused")
    return absolute


def refuse_tree_containing_production(path, *, what: str, home: Path | None = None) -> Path:
    """A tree that will be WALKED must neither lie in production (``refuse_production``) nor CONTAIN a production
    root (e.g. a base prefix computed as ``~``): checked before the walk, so nothing of production is ever listed
    or opened (Codex, R1 tooling round 8, point 3)."""
    tree = refuse_production(path, what=what, home=home)
    real = Path(os.path.realpath(tree))
    roots = production_roots(home)
    real_roots = tuple(Path(os.path.realpath(deepest_existing(root))) / root.relative_to(deepest_existing(root))
                       for root in roots)
    for candidate in (tree, real):
        for root in (*roots, *real_roots):
            if _under(root, candidate):
                raise ConfinementRefused(f"{what}: {tree} contains the production path {root}; refused")
    return tree


def _no_link_on_the_way(path: Path, what: str) -> None:
    for prefix in (path, *path.parents):
        if os.path.islink(prefix):
            raise ConfinementRefused(f"{what}: {prefix} is a symbolic link; confined paths never hold one")


def confined_file(path, *, what: str, home: Path | None = None) -> Path:
    """An existing REGULAR file, outside production, with no link anywhere on its path."""
    path = refuse_production(path, what=what, home=home)
    _no_link_on_the_way(path, what)
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ConfinementRefused(f"{what}: {path} is not a regular file")
    return path


def confined_tree(path, *, what: str, home: Path | None = None) -> Path:
    """An existing directory, outside production, with no link on its path and, inside it, only regular files and
    directories (no symbolic link, no special file), checked without following anything."""
    path = refuse_tree_containing_production(path, what=what, home=home)
    _no_link_on_the_way(path, what)
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise ConfinementRefused(f"{what}: {path} is not a directory")
    for root, directories, files in os.walk(path, followlinks=False):
        for name in (*directories, *files):
            mode = os.lstat(os.path.join(root, name)).st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise ConfinementRefused(f"{what}: {os.path.join(root, name)} is a link or a special file")
    return path


def check_resources(path, limits=None) -> dict:
    """Swap and free disk of the volume that will receive the files (its deepest existing directory)."""
    from .guard import Limits, sample
    return sample(deepest_existing(Path(path)), limits or Limits())
