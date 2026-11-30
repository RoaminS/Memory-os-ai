"""Verify installed payload coherence; hashes are not a publisher signature."""
from __future__ import annotations

from functools import lru_cache

import errno
import hashlib
import os
import json
from pathlib import Path
import re
import stat

NAME = "_build_identity.json"

# 4.3.0 (W1, Codex r2): on Windows a junction is a directory for ``is_symlink()`` and ``rglob()`` enters it (Python
# 3.11). This module is loaded by path (``scripts/qualify_distribution_d1a.py``), so it cannot import ``_winfs``: the
# two helpers below are its standard-library equivalents. POSIX: the very calls made before 4.3.0.
_WINDOWS = os.name == "nt"
_REPARSE_POINT = 0x400                       # FILE_ATTRIBUTE_REPARSE_POINT
_IGNORED_ERRNOS = (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP)
_IGNORED_WINERRORS = (21, 123, 1921)        # as pathlib's is_symlink ignores them


def _is_reparse(info) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _is_link(path: Path) -> bool:
    """``path.is_symlink()`` (POSIX: the same call). Windows: any reparse point, junctions included (``os.lstat``
    never follows a name-surrogate reparse point since Python 3.8), errors ignored as ``is_symlink`` ignores them."""
    if not _WINDOWS:
        return path.is_symlink()
    try:
        return _is_reparse(os.lstat(path))
    except OSError as exc:
        if exc.errno in _IGNORED_ERRNOS or getattr(exc, "winerror", None) in _IGNORED_WINERRORS:
            return False
        raise
    except ValueError:
        return False


def _winfs():
    """Windows only: the product's ``_winfs`` (standard library and ctypes only), imported as usual, or loaded by
    path from beside this file when this module was itself loaded by path (``__package__`` empty)."""
    if __package__:
        from . import _winfs as module
        return module
    import importlib.util
    import sys

    name = "_memory_os_build_descriptor_winfs"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("_winfs.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module
    return sys.modules[name]


def _package_root(root: Path):
    """Windows (Codex 4.3.0 W1 r3-r4): THE root of a verification, ``root/memory_os_v4`` opened once by a handle
    that does not follow a reparse point and is held without ``FILE_SHARE_DELETE`` (``_winfs.ConfinedRoot``), whose
    final path must lie in the site's real path (the perimeter): validated BEFORE any walk and any read, then handed
    down unchanged; every file of the payload is read by ``_winfs.read_confined`` against its frozen final path. A
    reparse point, a non-directory or a final path outside the site raises ``OSError``. POSIX: None, nothing changes."""
    if not _WINDOWS:
        return None
    winfs = _winfs()
    return winfs.confined_root(root / "memory_os_v4", within=[winfs.directory_final_path(root)])


def _entries(directory: Path):
    """``directory.rglob('*')`` (POSIX: the same call, same entries and order). Windows: the same entries, but a
    reparse point is listed and never entered (no content reached through a junction, a cycle ends)."""
    if not _WINDOWS:
        return directory.rglob('*')
    found, pending = [], [directory]
    while pending:
        current = pending.pop()
        with os.scandir(current) as listing:
            for entry in listing:
                item = current / entry.name
                found.append(item)
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode) and not _is_reparse(info):
                    pending.append(item)
    return found


@lru_cache(maxsize=4)
def _audit(root, version):
    from .read_audit import ReadAudit
    return ReadAudit()


def _stamp(root):
    from .read_audit import file_stamp
    # Include directory entries, permissions and symlinks: additions/removals
    # or replacements must invalidate without waiting for the TTL.
    payload = tuple((str(p.relative_to(root)), file_stamp(p))
                    for p in (root/'memory_os_v4', *sorted(_entries(root/'memory_os_v4')))
                    if '__pycache__' not in p.parts and p.suffix not in {'.pyc', '.pyo'})
    # 4.1.3: a memory_os_ai leftover is stamped on EXACTLY the entries _importable_legacy inspects (every entry,
    # __pycache__ included, and the link itself), so v3 code appearing after a pass does not wait for the TTL.
    legacy = root/'memory_os_ai'
    if not os.path.lexists(legacy):
        return payload
    if _is_link(legacy) or not legacy.is_dir():
        return payload + (('memory_os_ai', file_stamp(legacy)),)
    return payload + tuple((str(p.relative_to(root)), file_stamp(p))
                           for p in (legacy, *sorted(_entries(legacy))))


def _importable_legacy(path: Path) -> bool:
    """True when ``path`` (a ``memory_os_ai`` beside the payload) holds anything Python could import or run:
    a link, a regular file, or any file other than ``__pycache__/*.pyc`` caches."""
    if not os.path.lexists(path):
        return False
    if _is_link(path) or not path.is_dir():
        return True
    for item in _entries(path):
        if _is_link(item):
            return True
        if item.is_file() and not (item.parent.name == "__pycache__" and item.suffix == ".pyc"):
            return True
    return False


def verify(root: Path, version: str, *, max_age=0.0) -> dict:
    if not _WINDOWS:
        return _verified(root, version, max_age, None)
    try:                                        # Windows: THE package root, before the stamp's walk and any read
        package = _package_root(root)
    except OSError as exc:
        return {'ok': False, 'code': 'build_unqualified', 'error': f'package root refused ({exc})'}
    with package:                               # held (not renamable) and handed down, never recomputed
        return _verified(root, version, max_age, package)


def _verified(root: Path, version: str, max_age, package) -> dict:
    if not max_age:
        return _verify(root, version, package)
    try:
        return _audit(root, version).run(lambda: _stamp(root), lambda: _verify(root, version, package),
                                         lambda result: result.get('ok') is True, max_age=max_age)
    except (OSError, ValueError):
        return {'ok': False, 'code': 'build_unqualified', 'error': 'Payload changed during verification'}


def _verify(root: Path, version: str, package=None) -> dict:
    if _WINDOWS and package is None:            # a direct call: its own root, held for the whole check
        try:
            package = _package_root(root)
        except OSError as exc:
            return {"ok": False, "code": "build_unqualified", "error": f"package root refused ({exc})"}
        with package:
            return _verify(root, version, package)
    path = root / "memory_os_v4" / NAME
    try:
        confined = package                      # Windows: the root validated in verify(); POSIX: None
        if confined is None:
            if _is_link(path) or path.stat().st_size > 1_000_000:
                raise ValueError("unsafe descriptor")
            record = json.loads(path.read_text(encoding="utf-8"))
        else:
            raw = _winfs().read_confined(path, confined, max_bytes=1_000_000)
            if len(raw) > 1_000_000:
                raise ValueError("unsafe descriptor")
            record = json.loads(raw.decode("utf-8"))
        if record.get("schema_version") != 1 or record.get("version") != version:
            raise ValueError("descriptor version mismatch")
        if not re.fullmatch(r"[0-9a-f]{40}", str(record.get("source_commit", ""))):
            raise ValueError("invalid source commit")
        if not re.fullmatch(r"[0-9a-f]{64}", str(record.get("source_inventory_sha256", ""))):
            raise ValueError("invalid source inventory")
        files = record.get("files")
        if not isinstance(files, dict) or not files or any(
            not isinstance(name, str) or Path(name).is_absolute() or ".." in Path(name).parts
            or name.split("/")[0] != "memory_os_v4"
            or not re.fullmatch(r"[0-9a-f]{64}", str(value)) for name, value in files.items()
        ):
            raise ValueError("invalid payload inventory")
        canonical = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
        if hashlib.sha256(canonical).hexdigest() != record.get("payload_sha256"):
            raise ValueError("invalid payload root")
        if _importable_legacy(root / "memory_os_ai"):
            # 4.1.3: the legacy v3 package is no longer shipped; v3 CODE found beside memory_os_v4 is stale or
            # foreign code importable by the same interpreter. An empty leftover directory or orphan bytecode
            # caches (never imported without their sources, PEP 3147) are tolerated.
            raise ValueError("legacy v3 package beside the installed payload")
        actual = {}
        for package in ("memory_os_v4",):  # 4.1.3: no legacy v3 package
            directory = root / package
            if _is_link(directory):
                raise ValueError("symlinked package")
            for item in _entries(directory):
                if "__pycache__" in item.parts or item.suffix in {".pyc", ".pyo"} or item == path:
                    continue
                if _is_link(item):
                    raise ValueError("symlinked payload")
                if item.is_file():
                    # as_posix: the inventory's names are POSIX ("memory_os_v4/x.py"); str() is the same on POSIX.
                    data = item.read_bytes() if confined is None else _winfs().read_confined(item, confined)
                    actual[item.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
        if actual != files:
            raise ValueError("payload missing, modified or added")
        return {"ok": True, "commit": record["source_commit"],
                "descriptor_sha256": hashlib.sha256(path.read_bytes() if confined is None else raw).hexdigest(),
                "payload_sha256": record["payload_sha256"]}
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        return {"ok": False, "code": "build_unqualified", "error": str(exc)}
