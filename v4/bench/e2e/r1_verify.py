"""4.2.0, replay R1: the INDEPENDENT check of the dedicated runtime, run BEFORE the candidate interpreter is ever
executed. ``scripts/run_beam_h2.sh`` runs this module under the system interpreter ``/usr/bin/python3 -I -S -B``,
never under ``MEMORY_EVAL_PYTHON``. Standard library only, Python >= 3.9; macOS only (the R1 cell is macOS arm64).

Anchor (Codex, R1 tooling round 2, point 1): nothing the candidate carries is trusted. The verifier COMPUTES the
closure of everything the runtime can load, and admits it only if that closure is EXACTLY one of the REVIEWED
records committed in the repository (``v4/bench/e2e/r1_runtimes/*.json``, data, like the summary approvals). A
receipt planted next to a foreign interpreter is therefore irrelevant: without a reviewed record, nothing runs.

The closure, every part computed without following anything unverified:
- ``runtime``: the whole runtime tree (each regular file's content and executable bit, each directory, each link's
  text). ``pyvenv.cfg`` must say ``include-system-site-packages = false``, name the base version, and
  ``home/pythonX.Y`` must resolve to the base executable; it is opened only after every link was checked.
- ``base``: the whole installation prefix of the base interpreter (stdlib, ``lib-dynload``, framework library,
  headers, ...), except ``lib/pythonX.Y/site-packages``, which a venv without system site packages never imports.
- Coverage is decided BY IDENTITY, from what was actually hashed (``TreeIndex``; Codex rounds 3 to 5): a link of
  either tree must designate a hashed regular file, or a walked directory with nothing excluded below it, by
  (device, inode) - so no spelling (case, ``..``, firmlink) can reach excluded or foreign content.
- ``libraries``: every Mach-O dependency that the trees did not hash and that is not the operating system's
  (``/usr/lib/``, ``/System/Library/``, strictly: ``is_system``), followed recursively, by real path and SHA-256.
  Paths are resolved component by component as the kernel does (``resolve``: links before ``..``).
- Every resolved image must have an arm64 slice (read from its header): a file dyld would SKIP is never taken for
  the one it loads; and every OTHER existing ``@rpath`` candidate enters the closure too, so whichever one dyld
  loads was verified. Load commands are read for the arm64 slice (``otool -arch arm64 -l``).
- Dependency locations that could be PLANTED later refuse, by construction: a missing absolute or ``@loader_path`` /
  ``@executable_path`` dependency (dyld would then search fallback directories), a dangling link, a path that does
  not resolve (``ENOTDIR``), and ANY ``@rpath`` candidate that is absent but searched before the one that resolves.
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
import struct
import subprocess
import sys

try:                                                     # in the package (builder, tests)
    from .r1_guard import ConfinementRefused, refuse_production, refuse_tree_containing_production
except ImportError:                                      # standalone under /usr/bin/python3 (launcher)
    import importlib.util
    _spec = importlib.util.spec_from_file_location("r1_guard", Path(__file__).with_name("r1_guard.py"))
    _guard = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_guard)
    ConfinementRefused, refuse_production = _guard.ConfinementRefused, _guard.refuse_production
    refuse_tree_containing_production = _guard.refuse_tree_containing_production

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
# THE one table of Mach-O formats: recognition (``is_macho``) and slice reading (``macho_slices``) both use it, so no
# format can be read by one and missed by the other (Codex, R1 tooling round 8, point 1).
MACHO_FORMATS = {b"\xcf\xfa\xed\xfe": ("thin", "<"), b"\xce\xfa\xed\xfe": ("thin", "<"),
                 b"\xfe\xed\xfa\xcf": ("thin", ">"), b"\xfe\xed\xfa\xce": ("thin", ">"),
                 b"\xca\xfe\xba\xbe": ("fat", 20), b"\xca\xfe\xba\xbf": ("fat", 32)}
MACHO_MAGIC = frozenset(MACHO_FORMATS)


class RuntimeRefused(ValueError):
    """The runtime is not a reviewed R1 runtime: it is never executed."""


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _identity(path) -> tuple:
    """(device, inode) of what ``path`` designates, links followed: the file system's own notion of "the same file",
    whatever the spelling (case, links, firmlinks)."""
    info = os.stat(path)
    return info.st_dev, info.st_ino


def excluded(relative: str, skip=()) -> bool:
    """What a tree digest leaves out: the receipt at the root, every ``__pycache__``, the ``skip`` parts (exact
    names, CPython's own). Coverage never uses this rule: it is decided by identity (``TreeIndex``)."""
    parts = relative.split("/")
    return relative == RECEIPT or "__pycache__" in parts \
        or any(relative == part or relative.startswith(part + "/") for part in skip)


class TreeIndex:
    """What the tree digests ACTUALLY hashed, by identity (Codex, R1 tooling rounds 3 to 5: coverage decided by path
    rules was refused three times; it is now derived from the hashing itself, by construction).

    - ``files``: (device, inode) of every hashed regular file;
    - ``walked``: (device, inode) of every walked directory -> (relative path, skip parts);
    - ``partial``: walked directories with an excluded entry somewhere below them."""

    def __init__(self):
        self.files, self.walked, self.partial, self.links = set(), {}, set(), []

    def file_covered(self, path) -> bool:
        return os.path.isfile(path) and _identity(path) in self.files

    def directory_covered(self, path) -> bool:
        if not os.path.isdir(path):
            return False
        identity = _identity(path)
        return identity in self.walked and identity not in self.partial


def resolve(raw: str) -> tuple:
    """(real existing prefix, remaining components) of an absolute path, resolved component by component as the
    kernel does: each existing component's links are followed BEFORE a following ``..`` applies (no lexical
    normalization, Codex round 5, point 2). A dangling link refuses: its target could be planted."""
    if not raw.startswith("/"):
        raise RuntimeRefused(f"{raw}: not an absolute path (dyld would search fallback directories)")
    parts = raw.split("/")[1:]
    current = "/"
    for index, part in enumerate(parts):
        if part == "":
            continue
        if not os.path.isdir(current):          # as the kernel: ENOTDIR before '.', '..' or any name
            raise RuntimeRefused(f"{raw}: {current} is not a directory (the path does not resolve)")
        if part == ".":
            continue
        if part == "..":
            current = os.path.dirname(current) or "/"
            continue
        candidate = os.path.join(current, part)
        if not os.path.lexists(candidate):
            return current, [p for p in parts[index:] if p != ""]
        if os.path.islink(candidate) and not os.path.exists(candidate):
            raise RuntimeRefused(f"{candidate}: a dangling link (its target could be planted)")
        current = os.path.realpath(candidate)
    return current, []


def is_system(path: str) -> bool:
    """An operating-system library: an absolute path without ``.``/``..`` components, under a SIP-protected
    location, whose real path (when it exists on disk; most live only in the dyld shared cache) stays there."""
    if not path.startswith("/") or any(part in (".", "..") for part in path.split("/")[1:]) or "//" in path:
        return False
    if not path.startswith(OS_PREFIXES):
        return False
    return not os.path.lexists(path) or os.path.realpath(path).startswith(OS_PREFIXES)


def tree_entries(root, *, skip=(), index=None) -> tuple:
    """(digest, regular files, index) of ``root``, walked WITHOUT following links, the ``excluded`` parts left out.
    Links are recorded (their text is hashed) and CHECKED LATER by ``check_links``, once every tree is indexed."""
    root = Path(root)
    index = index if index is not None else TreeIndex()
    entries, files, walked_relative = [], [], {"": _identity(root)}
    index.walked[_identity(root)] = ("", tuple(skip))

    def mark_partial(relative: str) -> None:
        parts = relative.split("/")
        for depth in range(len(parts)):
            ancestor = "/".join(parts[:depth])
            if ancestor in walked_relative:
                index.partial.add(walked_relative[ancestor])

    for directory, directories, names in os.walk(root, followlinks=False):
        kept = []
        for name in sorted(directories + names):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if excluded(relative, skip):
                mark_partial(relative)
                if relative in skip:
                    entries.append(["skipped", relative])
                continue
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                index.links.append((root, relative, path))
                entries.append(["link", relative, os.readlink(path)])
            elif stat.S_ISDIR(mode):
                entries.append(["dir", relative])
                walked_relative[relative] = _identity(path)
                index.walked[_identity(path)] = (relative, tuple(skip))
                kept.append(name)
            elif stat.S_ISREG(mode):
                entries.append(["file", relative, file_sha256(path), bool(mode & stat.S_IXUSR)])
                index.files.add(_identity(path))
                files.append(path)
            else:
                raise RuntimeRefused(f"{relative}: special file")
        directories[:] = [d for d in sorted(directories) if d in kept]
    digest = hashlib.sha256(json.dumps(sorted(entries), separators=(",", ":")).encode()).hexdigest()
    return digest, files, index


def check_links(index: TreeIndex, allow_link=None) -> None:
    """Every link of the indexed trees must designate hashed content: a hashed regular file, or a walked directory
    with nothing excluded below it, by identity; ``allow_link(root, relative, real)`` admits ``bin/python*``."""
    for root, relative, path in index.links:
        if not os.path.exists(path):
            raise RuntimeRefused(f"{path}: a dangling link (its target could be planted)")
        real = Path(os.path.realpath(path))
        if allow_link and allow_link(root, relative, real):
            continue
        if not (index.file_covered(path) or index.directory_covered(path)):
            raise RuntimeRefused(f"{path}: a link to content its tree digest does not cover ({real})")


def tree_digest(root, *, skip=()) -> str:
    digest, _, index = tree_entries(root, skip=skip)
    check_links(index)
    return digest


def is_macho(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(4) in MACHO_MAGIC
    except OSError:
        return False


CPU_TYPE_ARM64 = 0x0100000C
LOADABLE_SUBTYPES = (0, 1)          # CPU_SUBTYPE_ARM64_ALL, _V8: what an arm64 (not arm64e) process loads
HOST_ARCH = "arm64"                 # the R1 cell: Apple silicon, CPython arm64


def macho_slices(path) -> set:
    """{(cputype, cpusubtype without capability bits)} of a Mach-O file, read from its header (``MACHO_FORMATS``)."""
    with open(path, "rb") as handle:
        head = handle.read(8)
        if len(head) < 8 or head[:4] not in MACHO_FORMATS:
            return set()
        kind, detail = MACHO_FORMATS[head[:4]]
        if kind == "thin":
            rest = handle.read(4)
            if len(rest) < 4:
                return set()
            cputype, subtype = struct.unpack(detail + "iI", head[4:8] + rest)
            return {(cputype & 0xFFFFFFFF, subtype & 0x00FFFFFF)}
        count = struct.unpack(">I", head[4:8])[0]
        if count > 64:
            return set()
        slices = set()
        for _ in range(count):
            entry = handle.read(detail)
            if len(entry) < detail:
                return set()
            cputype, subtype = struct.unpack(">iI", entry[:8])
            slices.add((cputype & 0xFFFFFFFF, subtype & 0x00FFFFFF))
        return slices


def loadable(path) -> bool:
    """True when the Mach-O file has a slice an arm64 process loads: a candidate dyld would SKIP is never taken
    for the one it loads (Codex, R1 tooling round 7)."""
    return any(cputype == CPU_TYPE_ARM64 and subtype in LOADABLE_SUBTYPES for cputype, subtype in macho_slices(path))


def otool_load_commands(path: Path) -> tuple[list[str], list[str]]:
    """(dependencies, rpaths) of the arm64 slice of a Mach-O file, read by the system ``otool -arch arm64 -l`` (the
    id of a dylib excluded)."""
    done = subprocess.run([OTOOL, "-arch", HOST_ARCH, "-l", str(path)], capture_output=True, text=True, timeout=120,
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


def _expand(text: str, loader: Path, executable: Path) -> str:
    """dyld's substitution, as a RAW string: no lexical normalization (``resolve`` applies ``..`` after links)."""
    if text.startswith("@loader_path"):
        return str(loader.parent) + text[len("@loader_path"):]
    if text.startswith("@executable_path"):
        return str(executable.parent) + text[len("@executable_path"):]
    return text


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


def index_of(trees) -> TreeIndex:
    """The index of ``trees`` (roots or ``(root, skip)`` pairs), their links checked."""
    index = TreeIndex()
    for tree in trees:
        root, skip = tree if isinstance(tree, tuple) else (tree, ())
        tree_entries(root, skip=skip, index=index)
    check_links(index)
    return index


def library_closure(roots, trees, executable: Path, *, inspect=otool_load_commands, chain_rpaths=(),
                    home=None) -> dict:
    """{real path: SHA-256} of every non-OS Mach-O dependency that the trees did not hash (by identity),
    recursively, from ``roots`` (the Mach-O files of the trees). ``trees`` is a ``TreeIndex`` or a list of roots /
    ``(root, skip)`` pairs. Refuses any dependency location that could be planted later. Bounded: cycles terminate,
    and more than MAX_IMAGES visits refuses."""
    index = trees if isinstance(trees, TreeIndex) else index_of(trees)
    libraries, seen, visits = {}, set(), 0
    # A root without an arm64 slice can never be loaded by the interpreter: it brings no dependency.
    pending = [(Path(r), _ordered_unique(chain_rpaths)) for r in roots if loadable(r)]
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
                candidates = [rp.rstrip("/") + "/" + dep[len("@rpath/"):] for rp in search]
                existing, remaining = resolve(candidates[0]) if candidates else ("", ["?"])
                if remaining:
                    # By construction (rule 4; Codex rounds 5 and 6): the FIRST candidate must exist; an absent
                    # one searched before the resolving one refuses, whatever tree it would fall in.
                    raise RuntimeRefused(f"{image}: {dep} is searched first at "
                                         f"{candidates[0] if candidates else '(no rpath)'}, which does not exist "
                                         "(a later plant there would win)")
                # Every OTHER existing candidate enters the closure too: whichever one dyld ends up loading, it was
                # verified (Codex round 7: a skipped first candidate must not hide the second).
                targets = [existing] + [r for r, rest in (resolve(c) for c in candidates[1:]) if not rest]
            else:
                existing, remaining = resolve(_expand(dep, image, executable))
                if remaining:
                    raise RuntimeRefused(f"{image}: {dep} is missing (dyld would search fallback directories)")
                targets = [existing]
            if is_system(targets[0]):
                continue
            # Every target passes the production guard BEFORE it is opened, inspected or exempted as covered
            # (Codex, R1 tooling round 8, point 2): a production library is refused, never read.
            targets = [real for real in targets if not is_system(real)]
            for real in targets:
                refuse_production(real, what="runtime library", home=home)
            if not loadable(targets[0]):
                raise RuntimeRefused(f"{image}: {dep} resolves to {targets[0]}, which has no arm64 slice (dyld would "
                                     "skip it and load another file)")
            for real in targets:
                if not index.file_covered(real):    # not hashed by a tree: hashed here, never trusted
                    libraries[real] = file_sha256(real)
                pending.append((Path(real), search))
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
    if inspect is otool_load_commands and (sys.platform != "darwin" or os.uname().machine != HOST_ARCH):
        raise RuntimeRefused("the R1 runtime is verified on macOS arm64 only (the R1 cell)")
    runtime = refuse_tree_containing_production(runtime_dir, what="R1 runtime", home=home)   # walked below
    python = refuse_production(python, what="R1 interpreter", home=home)
    if python != runtime / "bin" / "python" or not os.path.islink(python):
        raise RuntimeRefused("the interpreter must be bin/python of the R1 runtime (a link to its base)")
    executable = refuse_production(Path(os.path.realpath(python)), what="R1 base interpreter", home=home)
    named_version = re.fullmatch(r"python(3\.\d+)", executable.name)
    if not os.path.isfile(executable) or not named_version:
        raise RuntimeRefused(f"{python}: no CPython 3 base interpreter (pythonX.Y) behind it")
    if inspect is otool_load_commands and not loadable(executable):
        raise RuntimeRefused(f"{executable}: the base interpreter has no arm64 slice")
    version, prefix = named_version.group(1), executable.parent.parent
    refuse_tree_containing_production(prefix, what="R1 base prefix", home=home)   # before it is walked
    skip = (f"lib/python{version}/site-packages",)
    # Both trees are walked and indexed (nothing followed), then EVERY link is checked against what was actually
    # hashed; only then is any file opened by name (pyvenv.cfg): a link into production is refused, never read.
    index = TreeIndex()
    runtime_digest, runtime_files, _ = tree_entries(runtime, index=index)
    base_digest, base_files, _ = tree_entries(prefix, skip=skip, index=index)
    check_links(index)
    cfg = runtime / "pyvenv.cfg"
    if not stat.S_ISREG(os.lstat(cfg).st_mode):
        raise RuntimeRefused("pyvenv.cfg must be a regular file of the runtime")
    config = _pyvenv(runtime)
    if config.get("include-system-site-packages") != "false" \
            or ".".join(config.get("version", "").split(".")[:2]) != version:
        raise RuntimeRefused("pyvenv.cfg must exclude system site packages and name the base interpreter's version")
    named = refuse_production(Path(config.get("home", "/nonexistent")) / f"python{version}",
                              what="pyvenv.cfg home", home=home)
    if Path(os.path.realpath(named)) != executable:
        raise RuntimeRefused("pyvenv.cfg home/pythonX.Y must be the base interpreter")
    if not index.file_covered(prefix / "lib" / f"python{version}" / "os.py"):
        raise RuntimeRefused("the base prefix has no hashed standard library for the venv's version")
    roots = [p for p in (*runtime_files, *base_files) if is_macho(p)]
    libraries = library_closure(roots, index, executable, inspect=inspect, home=home)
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
