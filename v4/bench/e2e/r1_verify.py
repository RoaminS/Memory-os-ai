"""4.2.0, replay R1: the INDEPENDENT check of the dedicated runtime, run BEFORE the candidate interpreter is ever
executed. ``scripts/run_beam_h2.sh`` runs this module under the system interpreter ``/usr/bin/python3 -I -S -B``,
never under ``MEMORY_EVAL_PYTHON``. Standard library only, Python >= 3.9; macOS only (the R1 cell is macOS arm64).

Anchor (Codex, R1 tooling round 2, point 1): nothing the candidate carries is trusted. The verifier COMPUTES the
closure of everything the runtime can load, and admits it only if that closure is EXACTLY one of the REVIEWED
records committed in the repository (``v4/bench/e2e/r1_runtimes/*.json``, data, like the summary approvals). A
receipt planted next to a foreign interpreter is therefore irrelevant: without a reviewed record, nothing runs.

The closure (Codex round 2, point 2), every part computed without following anything unverified:
- ``runtime``: the whole runtime tree (each regular file's content and executable bit, each directory, each link's
  text). A link must resolve INSIDE the runtime, except ``bin/python*``, which must resolve to the base executable.
  ``pyvenv.cfg`` must say ``include-system-site-packages = false`` and ``home/pythonX.Y`` must resolve to the base
  executable.
- ``base``: the whole installation prefix of the base interpreter (stdlib, ``lib-dynload``, framework library,
  headers, ...), except ``lib/pythonX.Y/site-packages``, which a venv without system site packages never imports.
  Every link must resolve inside the prefix.
- ``libraries``: every Mach-O dependency outside the two trees that is not the operating system's (``/usr/lib/``,
  ``/System/``), followed recursively, by real path and SHA-256.
- Dependency locations that could be PLANTED later refuse: a missing absolute or ``@loader_path`` /
  ``@executable_path`` dependency (dyld would then search fallback directories), and an ``@rpath`` dependency for
  which an EARLIER candidate of the search order lies outside the two trees.
- ``__pycache__`` directories are not part of the closure: the launcher sets a fresh, empty ``PYTHONPYCACHEPREFIX``,
  so CPython never reads them (and the supervisor proves it).
Paths are refused under production (``r1_guard``: every prefix resolved, no ``..``, roots under the REAL home).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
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
RECEIPT_FORMAT = "memory-os-r1-runtime-v3"
CLOSURE_FORMAT = "memory-os-r1-runtime-closure-v1"
RECORD_FORMAT = "memory-os-r1-runtime-record-v1"
RECORDS_DIR = Path(__file__).with_name("r1_runtimes")
OTOOL = "/usr/bin/otool"
# Only the SIP-protected system locations (``/System/Volumes/Data`` is the user data volume, never exempt).
OS_PREFIXES = ("/usr/lib/", "/System/Library/")
MACHO_MAGIC = {b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe",
               b"\xbe\xba\xfe\xca"}


class RuntimeRefused(ValueError):
    """The runtime is not a reviewed R1 runtime: it is never executed."""


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def excluded(relative: str, skip=()) -> bool:
    """THE one rule of what a tree digest leaves out, used both to hash and to decide what is covered (Codex, R1
    tooling round 4, point 1): the receipt at the root, every ``__pycache__``, and the ``skip`` parts."""
    parts = Path(relative).parts
    return relative == RECEIPT or "__pycache__" in parts \
        or any(relative == part or relative.startswith(part + "/") for part in skip)


def covered(path, trees) -> bool:
    """True when the REAL path is content that a tree digest covers: inside one of ``trees`` (``(root, skip)``
    pairs) and not ``excluded``. Being a descendant is not enough: an excluded part is never treated as verified."""
    real = Path(os.path.realpath(path))
    for root, skip in trees:
        root = Path(os.path.realpath(root))
        if real == root:
            return True
        if _inside(real, root):
            return not excluded(real.relative_to(root).as_posix(), skip)
    return False


def is_system(path: str) -> bool:
    """An operating-system library: an absolute path without ``.``/``..`` components, under a SIP-protected
    location, whose real path (when it exists on disk; most live only in the dyld shared cache) stays there."""
    if not path.startswith("/") or any(part in (".", "..") for part in path.split("/")[1:]) or "//" in path:
        return False
    if not path.startswith(OS_PREFIXES):
        return False
    return not os.path.lexists(path) or os.path.realpath(path).startswith(OS_PREFIXES)


def tree_entries(root, *, skip=(), allow_link=None) -> tuple[str, list[Path]]:
    """(digest, regular files) of ``root``, walked WITHOUT following links, ``__pycache__`` and ``skip`` (relative
    POSIX paths) left out. A link must resolve inside ``root`` unless ``allow_link(relative, real)`` admits it."""
    root = Path(root)
    entries, files = [], []
    for directory, directories, names in os.walk(root, followlinks=False):
        directories[:] = sorted(d for d in directories
                                if not excluded((Path(directory) / d).relative_to(root).as_posix(), skip))
        for name in sorted(directories + names):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if excluded(relative, skip):
                if relative in skip:
                    entries.append(["skipped", relative])
                continue
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                real = Path(os.path.realpath(path))
                if not covered(path, [(root, skip)]) and not (allow_link and allow_link(relative, real)):
                    raise RuntimeRefused(f"{path}: a link to content its tree digest does not cover ({real})")
                entries.append(["link", relative, os.readlink(path)])
            elif stat.S_ISDIR(mode):
                entries.append(["dir", relative])
            elif stat.S_ISREG(mode):
                entries.append(["file", relative, file_sha256(path), bool(mode & stat.S_IXUSR)])
                files.append(path)
            else:
                raise RuntimeRefused(f"{relative}: special file")
    digest = hashlib.sha256(json.dumps(sorted(entries), separators=(",", ":")).encode()).hexdigest()
    return digest, files


def tree_digest(root, **kwargs) -> str:
    return tree_entries(root, **kwargs)[0]


def is_macho(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(4) in MACHO_MAGIC
    except OSError:
        return False


def otool_load_commands(path: Path) -> tuple[list[str], list[str]]:
    """(dependencies, rpaths) of a Mach-O file, read by the system ``otool -l`` (the id of a dylib excluded)."""
    done = subprocess.run([OTOOL, "-l", str(path)], capture_output=True, text=True, timeout=120,
                          env={"PATH": "/usr/bin:/bin"})
    if done.returncode:
        raise RuntimeRefused(f"{path}: otool failed ({done.stderr.strip()[-200:]})")
    deps, rpaths, command = [], [], None
    for line in done.stdout.splitlines():
        line = line.strip()
        if line.startswith("cmd "):
            command = line.split()[1]
        elif command in ("LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB", "LC_LAZY_LOAD_DYLIB",
                         "LC_LOAD_UPWARD_DYLIB") and line.startswith("name "):
            deps.append(re.sub(r" \(offset \d+\)$", "", line[5:]))
        elif command == "LC_RPATH" and line.startswith("path "):
            rpaths.append(re.sub(r" \(offset \d+\)$", "", line[5:]))
    return deps, rpaths


def _expand(text: str, loader: Path, executable: Path) -> Path:
    if text.startswith("@loader_path"):
        return Path(os.path.normpath(str(loader.parent) + text[len("@loader_path"):]))
    if text.startswith("@executable_path"):
        return Path(os.path.normpath(str(executable.parent) + text[len("@executable_path"):]))
    return Path(os.path.normpath(text))


MAX_IMAGES = 200_000


def _ordered_unique(paths) -> tuple:
    """The search order with repeats removed, the FIRST occurrence kept: dyld's result is unchanged (the first
    match wins), and a cycle A -> B -> A now yields an order already seen, so the traversal terminates."""
    seen, order = set(), []
    for path in paths:
        if path not in seen:
            seen.add(path)
            order.append(path)
    return tuple(order)


def library_closure(roots, trees, executable: Path, *, inspect=otool_load_commands, chain_rpaths=()) -> dict:
    """{real path: SHA-256} of every non-OS Mach-O dependency not covered by ``trees`` (``(root, skip)`` pairs, or
    bare roots), recursively, from ``roots`` (the Mach-O files of the trees); refuses any dependency location that
    could be planted later. Bounded: cycles terminate, and more than MAX_IMAGES visits refuses."""
    trees = [t if isinstance(t, tuple) else (t, ()) for t in trees]
    verified = lambda p: covered(p, trees)  # noqa: E731
    libraries, seen, visits = {}, set(), 0
    pending = [(Path(r), _ordered_unique(chain_rpaths)) for r in roots]
    while pending:
        image, inherited = pending.pop()
        key = (str(image), inherited)
        if key in seen:
            continue
        seen.add(key)
        visits += 1
        if visits > MAX_IMAGES:
            raise RuntimeRefused(f"more than {MAX_IMAGES} Mach-O visits: the closure is refused, not truncated")
        deps, rpaths = inspect(image)
        search = _ordered_unique([_expand(r, image, executable) for r in rpaths] + list(inherited))  # own, then chain
        for dep in deps:
            if is_system(dep):                  # checked BEFORE any exemption (Codex, R1 tooling round 4, point 2)
                continue
            if dep.startswith("@rpath/"):
                candidates = [rp / dep[len("@rpath/"):] for rp in search]
                found = next((c for c in candidates if os.path.exists(c)), None)
                before = candidates[:candidates.index(found)] if found is not None else candidates
                if found is None:
                    raise RuntimeRefused(f"{image}: {dep} resolves nowhere (a later plant would be loaded)")
                for missing in before:
                    if not verified(missing.parent):
                        raise RuntimeRefused(f"{image}: {dep} is searched first in {missing.parent}, outside the "
                                             "verified trees (a later plant would win)")
                target = found
            else:
                target = _expand(dep, image, executable)
                if not os.path.exists(target):
                    raise RuntimeRefused(f"{image}: {dep} is missing (dyld would search fallback directories)")
            real = Path(os.path.realpath(target))
            if is_system(real.as_posix()):
                continue
            if not verified(real):
                refuse_production(real, what="runtime library")
                libraries[str(real)] = file_sha256(real)
            pending.append((real, search))
    return dict(sorted(libraries.items()))


def _pyvenv(runtime: Path) -> dict:
    values = {}
    for line in (runtime / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def closure(runtime_dir, python, *, home=None, inspect=otool_load_commands) -> dict:
    """What the runtime can load, computed from the files alone (the candidate is never executed)."""
    if sys.platform != "darwin" and inspect is otool_load_commands:
        raise RuntimeRefused("the R1 runtime is verified on macOS only (the R1 cell)")
    runtime = refuse_production(runtime_dir, what="R1 runtime", home=home)
    python = refuse_production(python, what="R1 interpreter", home=home)
    if python != runtime / "bin" / "python" or not os.path.islink(python):
        raise RuntimeRefused("the interpreter must be bin/python of the R1 runtime (a link to its base)")
    executable = refuse_production(Path(os.path.realpath(python)), what="R1 base interpreter", home=home)
    if not os.path.isfile(executable):
        raise RuntimeRefused(f"{python}: no base interpreter behind it")
    # The runtime tree is walked FIRST (nothing followed, every link checked): only then is any file in it opened,
    # so pyvenv.cfg cannot be a link into production (Codex, R1 tooling round 3, point 2).
    runtime_digest, runtime_files = tree_entries(
        runtime, allow_link=lambda rel, real: rel.startswith("bin/python") and real == executable)
    cfg = runtime / "pyvenv.cfg"
    if not stat.S_ISREG(os.lstat(cfg).st_mode):
        raise RuntimeRefused("pyvenv.cfg must be a regular file of the runtime")
    config = _pyvenv(runtime)
    version = ".".join(config.get("version", config.get("version_info", "")).split(".")[:2])
    if config.get("include-system-site-packages") != "false" or not re.fullmatch(r"3\.\d+", version):
        raise RuntimeRefused("pyvenv.cfg must exclude system site packages and name a CPython 3 version")
    named = refuse_production(Path(config.get("home", "/nonexistent")) / f"python{version}",
                              what="pyvenv.cfg home", home=home)
    if Path(os.path.realpath(named)) != executable:
        raise RuntimeRefused("pyvenv.cfg home/pythonX.Y must be the base interpreter")
    prefix = executable.parent.parent
    refuse_production(prefix, what="R1 base prefix", home=home)
    if not (prefix / "lib" / f"python{version}" / "os.py").is_file():
        raise RuntimeRefused("the base prefix has no standard library for the venv's version")
    skip = (f"lib/python{version}/site-packages",)
    base_digest, base_files = tree_entries(prefix, skip=skip)
    roots = [p for p in (*runtime_files, *base_files) if is_macho(p)]
    libraries = library_closure(roots, ((runtime, ()), (prefix, skip)), executable, inspect=inspect)
    return {"format": CLOSURE_FORMAT, "python_version": version,
            "runtime": {"path": str(runtime), "tree_sha256": runtime_digest},
            "base": {"executable": str(executable), "prefix": str(prefix), "tree_sha256": base_digest},
            "libraries": libraries}


def _unique(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise RuntimeRefused("duplicate JSON key in a runtime record")
    return dict(pairs)


def load_records(directory=RECORDS_DIR) -> list[dict]:
    """The reviewed runtime records (closed keys, duplicate keys refused); an empty or absent directory admits
    nothing."""
    records = []
    directory = Path(directory)
    if not directory.is_dir():
        return records
    for path in sorted(directory.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        if not isinstance(record, dict) or set(record) != {"format", "name", "reviewed_by", "pylock_sha256",
                                                           "closure"} \
                or record["format"] != RECORD_FORMAT or record["name"] != path.stem \
                or not isinstance(record["reviewed_by"], str) or not record["reviewed_by"].strip() \
                or record["pylock_sha256"] != PYLOCK_SHA256 or not isinstance(record["closure"], dict) \
                or record["closure"].get("format") != CLOSURE_FORMAT:
            raise RuntimeRefused(f"{path.name}: not a reviewed R1 runtime record")
        records.append(record)
    return records


def verify(runtime_dir, python, *, home=None, records_dir=RECORDS_DIR, inspect=otool_load_commands) -> dict:
    computed = closure(runtime_dir, python, home=home, inspect=inspect)
    for record in load_records(records_dir):
        if record["closure"] == computed:
            return record
    raise RuntimeRefused("this runtime's closure is not a reviewed R1 runtime record (v4/bench/e2e/r1_runtimes/): "
                         "a runtime is admitted only after its record is reviewed and committed")


def main(argv) -> int:
    if len(argv) != 2:
        print("usage: r1_verify.py <runtime dir> <runtime dir>/bin/python", file=sys.stderr)
        return 2
    try:
        verify(argv[0], argv[1])
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
