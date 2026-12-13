"""Offline build identity, including wheel builds from a Git-free sdist.

No model imports. A declared SHA is checked against local Git contents rather
than accepted as an attestation. The sdist carries its checked source inventory.

4.2.0 (D1, D2): reproducible artifacts. The build date is the COMMIT date of the sealed source
(``source_date_epoch``, carried by the sdist seed, schema 2), never the wall clock: a
``SOURCE_DATE_EPOCH`` that contradicts it is refused, and an absent one is set to it for the wheel
(setuptools' vendored ``wheelfile`` reads it for every zip timestamp). setuptools ignores
``SOURCE_DATE_EPOCH`` for the sdist, so the sdist tarball is written here: members in the same
recursive sorted order as ``tarfile.add``, mtime = that date, owner 0/0 without names, gzip header
mtime = that date and no name.

Modes never come from the local file system (umask, checkout, chmod): in the sdist a file is 0755
only if the SEALED COMMIT records it executable (``executables`` of the seed, schema 2), 0644
otherwise, directories 0755; in the wheel every file is 0644 (no shipped file is executable: the
commands are entry points). The process umask is never changed.
"""
from __future__ import annotations

import hashlib
from fnmatch import fnmatch
import io
import json
import os
from pathlib import Path
import gzip
import re
import stat
import subprocess
import tarfile
import tomllib

from setuptools.command.bdist_wheel import bdist_wheel
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist

SEED = "_memory_os_build_source.json"
DESCRIPTOR = "_build_identity.json"
PACKAGES = ("memory_os_v4",)  # 4.1.3: the legacy v3 package is no longer shipped
MODULES = ("memory_os_constraints.py",)  # top-level py-modules of the wheel
INPUTS = ("pyproject.toml", "setup.py", "memory_os_build.py", "MANIFEST.in", "README.md",
          "LICENSE", "LICENSE.GPL-3.0")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(root: Path) -> dict[str, str]:
    # 4.4.0 (CI-J0, windows-p1): names are POSIX ("/") on every system, as in ``git archive``, the sdist seed and the
    # wheel descriptor; ``str()`` of a relative WindowsPath joins with "\\", so neither ``selected`` nor ``seal`` could
    # match a name inventoried on Windows. On POSIX ``as_posix()`` is ``str()``: Linux-built artifacts are unchanged.
    return {p.relative_to(root).as_posix(): digest(p) for package in PACKAGES
            for p in sorted((root / package).rglob("*")) if p.is_file()
            and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}
            and p.name != DESCRIPTOR}


def source_inventory(root: Path) -> dict[str, str]:
    result = {name: digest(root / name) for name in INPUTS}
    for directory in ("v4/src",):
        result.update({f"{directory}/{name}": value for name, value in inventory(root / directory).items()})
    for line in (root / "MANIFEST.in").read_text().splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "include":
            candidates = (p for pattern in words[1:] for p in root.glob(pattern))
        elif words[0] == "recursive-include":
            candidates = (p for pattern in words[2:] for p in (root / words[1]).rglob(pattern))
        else:
            continue
        for path in candidates:
            if path.is_file():
                result[path.relative_to(root).as_posix()] = digest(path)
    data = tomllib.loads((root / "pyproject.toml").read_text())
    for patterns in data.get("tool", {}).get("setuptools", {}).get("data-files", {}).values():
        for pattern in patterns:
            for path in root.glob(pattern):
                if path.is_file():
                    result[path.relative_to(root).as_posix()] = digest(path)
    return {name: value for name, value in sorted(result.items()) if selected(name, root)}


def selected(name: str, root: Path) -> bool:
    rules = [line.split() for line in (root / "MANIFEST.in").read_text().splitlines()]
    if any(words and words[0] == "exclude" and any(fnmatch(name, pattern) for pattern in words[1:]) for words in rules):
        return False
    if "__pycache__" in name.split("/") or name.endswith((".pyc", ".pyo")) or name.rsplit("/", 1)[-1] == DESCRIPTOR:
        return False
    if name in INPUTS or name.startswith("v4/src/memory_os_v4/"):
        return True
    for words in rules:
        if words and words[0] == "include" and any(fnmatch(name, p) for p in words[1:]):
            return True
        if words and words[0] == "recursive-include" and name.startswith(words[1].rstrip("/") + "/"):
            if any(fnmatch(name.rsplit("/", 1)[-1], p) for p in words[2:]):
                return True
    data = tomllib.loads((root / "pyproject.toml").read_text())
    return any(fnmatch(name, p) for patterns in data.get("tool", {}).get("setuptools", {}).get("data-files", {}).values()
               for p in patterns)


SEED_SCHEMAS = (1, 2)   # 1: 4.1.x sdists (no build date); 2: 4.2.0, with source_date_epoch


def _declared_epoch(epoch: int | None) -> int | None:
    """``SOURCE_DATE_EPOCH`` of the environment, which may only repeat the sealed commit date."""
    value = os.environ.get("SOURCE_DATE_EPOCH")
    if value is None or epoch is None:
        return epoch
    if not re.fullmatch(r"[0-9]+", value) or int(value) != epoch:
        raise RuntimeError("SOURCE_DATE_EPOCH contradicts the commit date of the sealed source")
    return epoch


def seal(root: Path, version: str) -> dict:
    files = source_inventory(root)
    for name in ("v4/src/memory_os_v4/__init__.py",):
        match = re.search(r'__version__\s*=\s*[\'"]([^\'"]+)', (root / name).read_text())
        if not match or match[1] != version:
            raise RuntimeError("Package source version differs from build metadata")
    seed = root / SEED
    if seed.exists():
        record = json.loads(seed.read_text())
        if record.get("schema_version") not in SEED_SCHEMAS or record.get("version") != version \
                or record.get("source_files") != files:
            raise RuntimeError("Modified or incompatible sdist source inventory")
        if record["schema_version"] == 2:
            epoch = record.get("source_date_epoch")
            if type(epoch) is not int or epoch <= 0:
                raise RuntimeError("Invalid sdist source date")
            executables = record.get("executables")
            if not isinstance(executables, list) or executables != sorted(set(executables)) \
                    or not set(executables) <= set(files):
                raise RuntimeError("Invalid sdist executable list")
            _declared_epoch(epoch)
        if not re.fullmatch(r"[0-9a-f]{40}", str(record.get("source_commit", ""))):
            raise RuntimeError("Invalid sdist source commit")
        if os.environ.get("MEMORY_OS_BUILD_SOURCE_COMMIT", record["source_commit"]) != record["source_commit"]:
            raise RuntimeError("Declared build commit contradicts attested sdist")
        return record
    declared = os.environ.get("MEMORY_OS_BUILD_SOURCE_COMMIT")
    if declared and not re.fullmatch(r"[0-9a-f]{40}", declared):
        raise RuntimeError("MEMORY_OS_BUILD_SOURCE_COMMIT must be a complete lowercase Git SHA")
    candidates = [["git", "-C", str(root)]]
    for name in ("lexical-dev-git", "git-state"):
        git_dir = root / ".local-qualification" / name
        if git_dir.is_dir():
            candidates.append(["git", "--git-dir", str(git_dir), "--work-tree", str(root)])
    external = os.environ.get("MEMORY_OS_BUILD_GIT_DIR")
    if external:
        candidates.append(["git", "--git-dir", str(Path(external).resolve()), "--work-tree", str(root)])
    for git in candidates:
        rev = subprocess.run([*git, "rev-parse", declared or "HEAD"], cwd=root,
                             capture_output=True, text=True, timeout=10)
        commit = rev.stdout.strip()
        if rev.returncode or not re.fullmatch(r"[0-9a-f]{40}", commit):
            continue
        archive = subprocess.run([*git, "archive", commit],
                                 cwd=root, capture_output=True, timeout=10)
        if archive.returncode:
            continue
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as stream:
            members = [m for m in stream if m.isfile() and selected(m.name, root)]
            expected = {m.name: hashlib.sha256(stream.extractfile(m).read()).hexdigest() for m in members}
        if files == expected:
            # Codex 4.2.0 r2 (point 4): the executable bits come from the commit's tree objects, never from the
            # archive (its modes follow tar.umask and other Git configuration) nor from the disk.
            tree = subprocess.run([*git, "ls-tree", "-r", "-z", "--full-tree", commit], cwd=root,
                                  capture_output=True, timeout=10)
            if tree.returncode:
                continue
            modes = {}
            for entry in tree.stdout.split(b"\0"):
                if entry:
                    meta, _, name = entry.partition(b"\t")
                    modes[name.decode("utf-8", "surrogateescape")] = meta.split(b" ", 1)[0]
            if not set(expected) <= set(modes) or any(modes[n] not in (b"100644", b"100755") for n in expected):
                continue
            executables = sorted(n for n in expected if modes[n] == b"100755")
            date = subprocess.run([*git, "show", "-s", "--format=%ct", commit], cwd=root,
                                  capture_output=True, text=True, timeout=10)
            if date.returncode or not re.fullmatch(r"[0-9]+", date.stdout.strip()):
                continue
            epoch = _declared_epoch(int(date.stdout.strip()))
            return {"schema_version": 2, "version": version, "source_commit": commit, "source_files": files,
                    "source_date_epoch": epoch, "executables": executables}
    raise RuntimeError("Build refused: source does not match an available sealed Git commit; "
                       "use a clean export with Git metadata or an unmodified attested sdist")


def descriptor(build_root: Path, record: dict) -> dict:
    # 4.1.3: the build directory may hold ONLY the shipped payload. A stale tree from an older build
    # (e.g. build/lib/memory_os_ai/ of 4.1.2) would otherwise be outside the inventory yet packed by
    # setuptools into the wheel.
    def generated_cache(entry: Path) -> bool:
        # build_py --compile may write __pycache__/memory_os_constraints.*.pyc next to the shipped module
        return (entry.name == "__pycache__" and entry.is_dir() and not entry.is_symlink()
                and all(child.is_file() and not child.is_symlink() and child.suffix == ".pyc"
                        and child.name.split(".")[0] in {m.removesuffix(".py") for m in MODULES}
                        for child in entry.iterdir()))
    stray = sorted(p.name for p in build_root.iterdir()
                   if p.name not in {*PACKAGES, *MODULES} and not generated_cache(p))
    if stray:
        raise RuntimeError(f"Build directory holds content outside the shipped payload (stale build?): {stray}")
    files = inventory(build_root)
    expected = {name.removeprefix("v4/src/"): value
                for name, value in record["source_files"].items()
                if name.startswith("v4/src/memory_os_v4/")}
    if files != expected:
        raise RuntimeError("Installed payload differs from sealed source (or stale build directory)")
    def canonical(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return {"schema_version": 1, "version": record["version"], "source_commit": record["source_commit"],
            "source_inventory_sha256": hashlib.sha256(canonical(record["source_files"])).hexdigest(),
            "payload_sha256": hashlib.sha256(canonical(files)).hexdigest(), "files": files}


def reproducible_tar_gz(base_dir: str, target: str, epoch: int, executables=()) -> str:
    """The sdist tarball, byte-identical for the same release tree, date and sealed executable list (see the module
    docstring): ``executables`` are paths relative to the release tree (``base_dir``)."""
    executables = set(executables)

    def entry(path: Path, arcname: str) -> tarfile.TarInfo:
        st = path.lstat()
        info = tarfile.TarInfo(arcname)
        info.mtime, info.uid, info.gid, info.uname, info.gname = epoch, 0, 0, "", ""
        if stat.S_ISDIR(st.st_mode):
            info.type, info.mode = tarfile.DIRTYPE, 0o755
        elif stat.S_ISREG(st.st_mode):
            info.type, info.size = tarfile.REGTYPE, st.st_size
            relative = arcname.split("/", 1)[1] if "/" in arcname else ""
            info.mode = 0o755 if relative in executables else 0o644
        else:
            raise RuntimeError(f"Release tree holds a link or special file: {arcname}")
        return info

    def add(tar: tarfile.TarFile, path: Path, arcname: str) -> None:
        info = entry(path, arcname)
        if info.isdir():
            tar.addfile(info)
            for name in sorted(os.listdir(path)):
                add(tar, path / name, f"{arcname}/{name}")
        else:
            with path.open("rb") as stream:
                tar.addfile(info, stream)

    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)   # as distutils' make_tarball does
    with open(target, "wb") as raw, \
            gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=epoch) as compressed, \
            tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as tar:
        add(tar, Path(base_dir), base_dir)
    return target


class AttestedBuildPy(build_py):
    def run(self):
        if getattr(self, "editable_mode", False):
            return super().run()  # development checkout, no installed-release descriptor claim
        record = seal(Path.cwd(), self.distribution.get_version())
        if record.get("source_date_epoch") is not None:   # wheel zip timestamps = the sealed commit date
            os.environ["SOURCE_DATE_EPOCH"] = str(record["source_date_epoch"])
        super().run()
        root = Path(self.build_lib)
        target = root / "memory_os_v4" / DESCRIPTOR
        target.write_text(json.dumps(descriptor(root, record), sort_keys=True, indent=2) + "\n", encoding="utf-8")
        normalise_wheel_tree(root)

    def get_outputs(self, include_bytecode=1):
        if getattr(self, "editable_mode", False):
            return super().get_outputs(include_bytecode)
        return [*super().get_outputs(include_bytecode), str(Path(self.build_lib) / "memory_os_v4" / DESCRIPTOR)]


def normalise_wheel_tree(root: Path) -> None:
    """4.2.0 (D2): every file of a wheel tree 0644, every directory 0755, whatever the umask or the checkout."""
    for path in sorted(Path(root).rglob("*")):
        if path.is_symlink():
            raise RuntimeError(f"Wheel tree holds a link: {path}")
        path.chmod(0o755 if path.is_dir() else 0o644)


class AttestedBdistWheel(bdist_wheel):
    """Normalises the modes of the WHOLE wheel tree (package, data files, dist-info, WHEEL) right before zipping:
    ``write_wheelfile`` runs after the install and ``egg2dist``, and the zip is written just after it."""

    def write_wheelfile(self, wheelfile_base, *args, **kwargs):
        super().write_wheelfile(wheelfile_base, *args, **kwargs)
        normalise_wheel_tree(Path(self.bdist_dir))


class AttestedSdist(sdist):
    def make_release_tree(self, base_dir, files):
        record = seal(Path.cwd(), self.distribution.get_version())
        self._source_date_epoch = record.get("source_date_epoch")
        self._executables = record.get("executables", [])
        super().make_release_tree(base_dir, files)
        (Path(base_dir) / SEED).write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    def make_archive(self, base_name, format, root_dir=None, base_dir=None, owner=None, group=None):
        epoch = getattr(self, "_source_date_epoch", None)
        if format != "gztar" or epoch is None or root_dir is not None or base_dir is None:
            raise RuntimeError("Build refused: only the reproducible gztar sdist of a sealed source is produced")
        return reproducible_tar_gz(base_dir, base_name + ".tar.gz", epoch, self._executables)
