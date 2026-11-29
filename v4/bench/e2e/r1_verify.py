"""4.2.0, replay R1: the INDEPENDENT check of the dedicated runtime, run BEFORE the candidate interpreter is ever
executed (Codex, R1 tooling round 1: a runtime must not judge itself).

``scripts/run_beam_h2.sh`` runs this module under the system interpreter ``/usr/bin/python3`` (``-I -S -B``), never
under ``MEMORY_EVAL_PYTHON``. Standard library only, Python >= 3.9. It admits ``<runtime>/bin/python`` only if:

- the runtime directory, the interpreter path and the real base interpreter it points to are outside production
  (``r1_guard``, every prefix resolved, no ``..``);
- ``<runtime>/R1_RUNTIME.json`` is the receipt of the frozen semantic lock (format, lock SHA-256, 65 packages,
  71 wheels; duplicate JSON keys refused);
- the receipt is BOUND to this runtime: the SHA-256 of the real base interpreter, and a digest of the WHOLE runtime
  tree (every regular file's content, every link's target, every directory; anything else refused), both computed by
  ``r1_runtime.build`` after the install. One changed, added or removed file refuses.

The builder imports the same ``tree_digest``, so builder and verifier cannot disagree on what is hashed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import sys

try:                                                     # in the package (builder, tests)
    from .r1_guard import ConfinementRefused, refuse_production
except ImportError:                                      # standalone under /usr/bin/python3 (launcher)
    import importlib.util
    _spec = importlib.util.spec_from_file_location("r1_guard", Path(__file__).with_name("r1_guard.py"))
    _guard = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_guard)
    ConfinementRefused, refuse_production = _guard.ConfinementRefused, _guard.refuse_production

PYLOCK_SHA256 = "4549a711fc3fe04e4e45fc67390a8277dba9d89de529451b41fb265313ae67d3"
PACKAGES, WHEELS = 65, 71
RECEIPT = "R1_RUNTIME.json"
RECEIPT_FORMAT = "memory-os-r1-runtime-v2"


class RuntimeRefused(ValueError):
    """The runtime is not the dedicated R1 runtime: it is never executed."""


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_digest(root) -> str:
    """SHA-256 over every entry of ``root`` except the receipt, walked WITHOUT following links, in a fixed order."""
    root = Path(root)
    entries = []
    for directory, directories, files in os.walk(root, followlinks=False):
        directories.sort()
        for name in sorted(directories + files):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if relative == RECEIPT:
                continue
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                entries.append(["link", relative, os.readlink(path)])
            elif stat.S_ISDIR(mode):
                entries.append(["dir", relative])
            elif stat.S_ISREG(mode):
                entries.append(["file", relative, file_sha256(path), bool(mode & stat.S_IXUSR)])
            else:
                raise RuntimeRefused(f"{relative}: special file in the runtime")
    return hashlib.sha256(json.dumps(sorted(entries), separators=(",", ":")).encode()).hexdigest()


def base_interpreter(python: Path) -> Path:
    return Path(os.path.realpath(python))


def _unique(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise RuntimeRefused(f"{RECEIPT}: duplicate key")
    return dict(pairs)


def verify(runtime_dir, python, *, home=None) -> dict:
    runtime_dir = refuse_production(runtime_dir, what="R1 runtime", home=home)
    python = refuse_production(python, what="R1 interpreter", home=home)
    if python != runtime_dir / "bin" / "python":
        raise RuntimeRefused("the interpreter must be bin/python of the R1 runtime")
    if not os.path.isfile(python):
        raise RuntimeRefused(f"{python}: no interpreter there")
    base = refuse_production(base_interpreter(python), what="R1 base interpreter", home=home)
    receipt_path = runtime_dir / RECEIPT
    if os.path.islink(receipt_path) or not os.path.isfile(receipt_path):
        raise RuntimeRefused(f"no {RECEIPT}: not a runtime built by scripts/build_r1_runtime.py")
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except ValueError as error:
        raise RuntimeRefused(f"{RECEIPT} is not readable JSON: {error}") from error
    expected = {"format", "pylock_sha256", "packages", "wheels", "wheel_bytes", "python", "base_python",
                "tree_sha256", "romain_build_go", "network"}
    if not isinstance(receipt, dict) or set(receipt) != expected or receipt["format"] != RECEIPT_FORMAT \
            or receipt["pylock_sha256"] != PYLOCK_SHA256 or (receipt["packages"], receipt["wheels"]) != (PACKAGES, WHEELS):
        raise RuntimeRefused(f"{RECEIPT} is not the receipt of the frozen semantic lock")
    if receipt["base_python"] != {"path": str(base), "sha256": file_sha256(base)}:
        raise RuntimeRefused("the base interpreter is not the one the runtime was built with")
    if receipt["tree_sha256"] != tree_digest(runtime_dir):
        raise RuntimeRefused("the runtime tree differs from the one built (a file was changed, added or removed)")
    return receipt


def main(argv) -> int:
    if len(argv) != 2:
        print("usage: r1_verify.py <runtime dir> <runtime dir>/bin/python", file=sys.stderr)
        return 2
    try:
        verify(argv[0], argv[1])
    except (ValueError, OSError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
