"""4.2.0, replay R1 (contract §3 Lot 3 point 4): the bench tooling never reads nor writes a production path, and stops
on the operator's resource thresholds before any download or heavy write.

Production, for this machine (Romain, 2026-11-29): the 4.0.7 store and service (``~/.memory-os-v4``, its clone
``~/Memory-os-ai``, its runtimes ``~/.memory-os-runtime``, its configuration and state, its launchd agents) and the
shared Hugging Face cache that the production runtime reads (``~/.cache/huggingface``). Comparisons ignore case, as
the default APFS volume does, and are made on the path as given AND on the real path of its deepest existing
ancestor (a link cannot lead into production).
"""
from __future__ import annotations

import os
from pathlib import Path

from .guard import Limits, sample

PRODUCTION_ROOTS = (".memory-os-v4", "Memory-os-ai", ".memory-os-runtime", ".config/memory-os",
                    ".local/state/memory-os", "Library/LaunchAgents", ".cache/huggingface")


def production_roots(home: Path | None = None) -> tuple[Path, ...]:
    home = Path(home) if home is not None else Path.home()
    return tuple(home / root for root in PRODUCTION_ROOTS)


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
    """The absolute path, or ValueError when it is, or leads (through a link), inside a production root."""
    absolute = Path(os.path.abspath(path))
    # Every existing prefix is resolved on its own: a link anywhere on the way (not only the deepest one) cannot
    # hide a production directory, e.g. ``~/innocent -> ~/.memory-os-runtime`` then ``venv/bin/python -> /opt/...``.
    candidates = [absolute] + [Path(os.path.realpath(prefix)) / absolute.relative_to(prefix)
                               for prefix in (absolute, *absolute.parents) if os.path.lexists(prefix)]
    roots = production_roots(home or None)                     # an empty HOME never makes the roots relative
    real_roots = tuple(Path(os.path.realpath(deepest_existing(root))) / root.relative_to(deepest_existing(root))
                       for root in roots)
    for candidate in candidates:
        for root in (*roots, *real_roots):
            if _under(candidate, root):
                raise ValueError(f"{what}: {absolute} is a production path (under {root}); refused")
    return absolute


def check_resources(path, limits: Limits = Limits()) -> dict:
    """Swap and free disk of the volume that will receive the files (its deepest existing directory)."""
    return sample(deepest_existing(Path(path)), limits)
