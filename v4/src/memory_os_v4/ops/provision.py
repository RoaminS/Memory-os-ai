"""Explicit pinned resources for installed wheels. Preview has no side effects.

No Hugging Face/model import, inference, user credential or client config access.
Missing resources need BOTH apply and download approval. Failed staging is kept.

The model cache is OWNED by Memory OS AI by default (``private_cache``), never the Hugging Face cache shared with the
other projects of the machine: another project, or a cleaner of ``~/.cache``, may empty that one or move its
``refs/main`` at any time (two incidents on 2026-11-04 and 2026-12-16). ``model_cache_setting`` is the one priority
rule of where the model GOES. ``HF_HUB_CACHE`` and the Hugging Face defaults are only ever READ: source of a verified
copy (``shared_copy``), and what the installations of 4.1 to 4.4.1 load from until the server has copied the model into
the owned cache (``own_local_model``).
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import errno
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import time
import urllib.parse
import urllib.request
import uuid

from .. import _winfs
from . import cell, storage

CATALOG = Path(__file__).resolve().parents[1] / "resources/provision_v1.json"
CAP = 300_000_000


class ProvisionError(RuntimeError):
    pass


def min_free_bytes() -> int:
    """Conservative default; an explicit operator override cannot go below 3 GB."""
    raw = os.environ.get("MEMORY_V4_MIN_FREE_BYTES")
    if raw is None:
        return 5_000_000_000
    message = "MEMORY_V4_MIN_FREE_BYTES must be integer bytes >= 3000000000 (3 GB)"
    if not re.fullmatch(r"[0-9]+", raw):
        raise ProvisionError(message)
    try:
        minimum = int(raw)
    except ValueError as exc:
        raise ProvisionError(message) from exc
    if minimum < 3_000_000_000:
        raise ProvisionError(message)
    return minimum


# 4.5.0 (Lot 2): the copy made by a starting server runs in a background thread, where no stop signal arrives: the stop is
# READ at each block of the copy and of the hashes, and ends them as the signal did in the main thread (``SystemExit``:
# the same cleaning). Nothing is asked outside :func:`interrupted_by` (an operator's command: unchanged).
_stopped: ContextVar = ContextVar("memory_os_v4_provision_stopped", default=lambda: False)


@contextmanager
def interrupted_by(stopped):
    token = _stopped.set(stopped)
    try:
        yield
    finally:
        _stopped.reset(token)


def _give_up_if_stopped() -> None:
    if _stopped.get()():
        raise SystemExit(0)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1_048_576), b""):
            _give_up_if_stopped()
            digest.update(chunk)
    return digest.hexdigest()


def catalog() -> dict:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def matches(path: Path, record: dict) -> bool:
    return path.is_file() and path.stat().st_size == record["bytes"] and sha256(path) == record["sha256"]


_FRESH = " (memory-os-admin doctor shows how)"


def checked_ref(path: Path, revision: str) -> bool:
    """HF reads refs verbatim. Never normalize or repair another cache's ref."""
    if not path.exists() and not _winfs.is_link(path):
        return False
    if _winfs.is_link(path) or not path.is_file():
        raise ProvisionError("Existing Granite refs/main is not a regular ref; preserve it and use a fresh owned cache"
                             + _FRESH)
    try:
        exact = path.read_bytes() == revision.encode('ascii')
    except OSError as exc:
        raise ProvisionError("Existing Granite refs/main unreadable; preserve it and investigate") from exc
    if not exact:
        raise ProvisionError("Existing Granite refs/main bytes differ from the pinned revision; "
                             "no silent profile change or repair; use a fresh owned cache" + _FRESH)
    return True


MODEL_CACHE_ENV = "MEMORY_V4_MODEL_CACHE"
# Below the HOME on every system, like ``.local/share/memory-os/store``. Neither XDG_DATA_HOME nor LOCALAPPDATA moves
# it: launchd and systemd do not inherit the shell, so the install and the service would disagree.
PRIVATE_CACHE_SUBPATH = ".local/share/memory-os/models/hf-cache"
PROVISION_COMMAND = "memory-os-admin provision --resources granite --apply"


def private_cache(home=None) -> Path:
    """The model cache owned by Memory OS AI (catalogue model only), in the Hugging Face layout."""
    return Path(home or Path.home()) / PRIVATE_CACHE_SUBPATH


def checked_cache_path(value, what: str, *, windows: bool | None = None, declared: bool = False) -> Path:
    """A cache folder given by the operator: absolute (``~`` expanded), without ``..`` nor control characters; on
    Windows on a drive (no UNC, no device namespace, no second ``:``). The value is never repeated in a refusal.

    ``declared``: a value that a service or a shell of an earlier release may hold (``HF_HUB_CACHE``, a cache already in
    use). It worked with ``..`` or a UNC path: only what never worked is refused. Every caller applies the same policy,
    through ``model_cache_setting``."""
    text = os.fspath(value)
    if not text.strip():
        raise ProvisionError(f"{what} is set but empty: unset it or name an absolute folder")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ProvisionError(f"{what} contains control characters")
    path = Path(text).expanduser()
    pure = PureWindowsPath(os.fspath(path)) if (_winfs.WINDOWS if windows is None else windows) else path
    if not pure.is_absolute():
        raise ProvisionError(f"{what} must be an absolute path: a model cache is never resolved against the current "
                             "directory")
    if declared:
        return path
    if ".." in pure.parts:
        raise ProvisionError(f"{what} contains a parent traversal ('..')")
    if isinstance(pure, PureWindowsPath) and (
            not re.fullmatch(r"[A-Za-z]:", pure.drive) or any(":" in part for part in pure.parts[1:])):
        raise ProvisionError(f"{what} must be a folder of a local drive (no UNC or device path)")
    return path


def model_cache_setting(cache_dir=None, *, environ=None) -> tuple[Path, str]:
    """``(cache, source)``: where the catalogue model is WRITTEN and kept, one rule for provision, quickstart, setup,
    serve, doctor and the loader:

    explicit argument > ``MEMORY_V4_MODEL_CACHE`` > ``private_cache``.

    ``HF_HUB_CACHE`` and ``HF_HOME`` never choose it: they belong to every Hugging Face project of the machine, and
    nothing tells a dedicated folder from a shared one. ``environ``: another environment than this process's (the one a
    service definition declares)."""
    environ = os.environ if environ is None else environ
    if cache_dir is not None:
        return checked_cache_path(cache_dir, "The model cache (--cache-dir)"), "argument"
    if MODEL_CACHE_ENV in environ:
        return checked_cache_path(environ[MODEL_CACHE_ENV], MODEL_CACHE_ENV), MODEL_CACHE_ENV
    return private_cache(), "private"


def declared_hub(environ=None) -> Path | None:
    """``HF_HUB_CACHE``, read-only: what the services of 4.1 to 4.4.1 declare. Empty = absent; a relative one is refused
    by every caller (nothing is resolved against the current directory)."""
    value = (os.environ if environ is None else environ).get("HF_HUB_CACHE")
    return checked_cache_path(value, "HF_HUB_CACHE", declared=True) if value else None


def _hf_home_hub(environ=None) -> Path:
    environ = os.environ if environ is None else environ
    return Path(environ.get("HF_HOME") or Path.home() / ".cache/huggingface").expanduser() / "hub"


def hub_cache_setting() -> Path:
    """The Hugging Face cache of every OTHER model (an ``org/name`` chosen by the operator), as configured, NOT made
    absolute: the loader refuses a relative value. The cache of the catalogue model holds that model alone, so a service
    declaring it in ``HF_HUB_CACHE`` still finds the others where Hugging Face puts them."""
    declared = os.environ.get("HF_HUB_CACHE")
    own = [private_cache(), Path(os.environ.get(MODEL_CACHE_ENV) or private_cache()).expanduser()]
    if declared and not any(same_path(Path(declared).expanduser(), cache) for cache in own):
        return Path(declared).expanduser()
    return _hf_home_hub()


def same_path(a, b) -> bool:
    """Same folder as written (case-folded on Windows); nothing is opened or resolved."""
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def shared_caches(environ=None) -> list[Path]:
    """Where a release before the owned cache may have put the model: ``HF_HUB_CACHE``, ``$HF_HOME/hub``, the
    Hugging Face default. Absolute folders only, without duplicates, never the owned cache."""
    environ = os.environ if environ is None else environ
    found = []
    for path in (Path(environ.get("HF_HUB_CACHE") or _hf_home_hub(environ)).expanduser(), _hf_home_hub(environ),
                 Path.home() / ".cache/huggingface/hub"):
        if path.is_absolute() and not any(same_path(path, other) for other in (private_cache(), *found)):
            found.append(path)
    return found


def known_caches() -> list[Path]:
    """The closed list of the caches one of our service definitions may declare (``quickstart.adopt_model_cache``)."""
    declared = [Path(os.environ[MODEL_CACHE_ENV]).expanduser()] if os.environ.get(MODEL_CACHE_ENV) else []
    return [private_cache(), *declared, *shared_caches()]


def is_shared(cache, environ=None) -> bool:
    """A Hugging Face cache that the other projects of the machine use too, as written or through links."""
    return any(same_path(cache, path) or same_path(os.path.realpath(cache), os.path.realpath(path))
               for path in (_hf_home_hub(environ), Path.home() / ".cache/huggingface/hub"))


def _pinned_ref(cache: Path, record: dict) -> bool:
    try:
        return checked_ref(model_dir(cache, record["model_id"]) / "refs/main", record["revision"])
    except (OSError, ProvisionError):
        return False


def in_place(cache: Path, record: dict) -> bool:
    """The model was installed in ``cache``: its ``refs/main``, always written last, is there (whatever it says)."""
    return os.path.lexists(model_dir(cache, record["model_id"]) / "refs/main")


def legacy_cache(record: dict | None = None, *, environ=None) -> Path | None:
    """The Hugging Face cache an installation still loads from while the owned one is not in place (no ``refs/main``):
    the copy of ``own_local_model`` was not possible. None as soon as a cache is chosen (``MEMORY_V4_MODEL_CACHE``) or
    the owned one is in place: a damaged owned cache is refused, never bypassed. The caller verifies the files."""
    record = record or catalog()
    cache, source = model_cache_setting(environ=environ)
    if source != "private" or in_place(cache, record):
        return None
    pinned = [path for path in shared_caches(environ) if _pinned_ref(path, record)]
    return next((path for path in pinned if cache_state(path, record) == "ready"), pinned[0] if pinned else None)


def cache_state(cache: Path, record: dict | None = None) -> str:
    """What the loader will meet in ``cache``, with its own checks: ``ready``; ``missing``, nothing or an incomplete model
    whose files are right (``provision`` completes it); ``other-revision`` or ``damaged``, to be moved aside. Read only."""
    from ..model_loading import ModelPathRefused, _contained_snapshot
    record = record or catalog()
    model = model_dir(cache, record["model_id"])
    ref = model / "refs/main"
    snapshot = model / "snapshots" / record["revision"]
    try:
        try:
            pinned = checked_ref(ref, record["revision"])
        except ProvisionError:
            return "damaged" if _winfs.is_link(ref) or not ref.is_file() else "other-revision"
        if os.path.lexists(snapshot):
            _contained_snapshot(model, record["revision"], record["model_id"])
        present = [item for item in record["files"] if os.path.lexists(snapshot / item["path"])]
        if not all(matches(snapshot / item["path"], item) for item in present):
            return "damaged"                                # also when others are missing: provision replaces nothing
        return "ready" if pinned and len(present) == len(record["files"]) else "missing"
    except (OSError, RuntimeError, ModelPathRefused):
        return "damaged"


def shared_copy(target: Path, record: dict) -> dict | None:
    """``{"cache", "files": {path: real file}}``: a COMPLETE copy of the catalogue model in a shared cache, at the
    pinned revision, every link inside the model folder, the size and SHA-256 of every file verified. Read only.
    Anything less (absent, partial, altered, linked out, another revision) is ignored: None."""
    from ..model_loading import ModelPathRefused, _contained_snapshot
    for cache in shared_caches():
        if same_path(cache, target) or not _pinned_ref(cache, record):
            continue
        try:
            snapshot = _contained_snapshot(model_dir(cache, record["model_id"]), record["revision"], record["model_id"])
            if _pinned_ref(cache, record) and all(matches(snapshot / item["path"], item) for item in record["files"]):
                return {"cache": cache, "files": {item["path"]: (snapshot / item["path"]).resolve(strict=True)
                                                  for item in record["files"]}}
        except (OSError, RuntimeError, ModelPathRefused):
            continue
    return None


def model_dir(cache: Path, model_id: str) -> Path:
    """Hugging Face hub cache layout: ``models--<org>--<name>``."""
    return cache / ("models--" + model_id.replace("/", "--"))


def plan(*, resources=("granite", "cl100k"), cache_dir=None, table_path=None, local_reuse=None,
         cache_source=None) -> dict:
    """Read-only plan used by quickstart. Environment returned contains paths, not secrets.

    ``local_reuse``: look for a verified copy of the missing model in the shared caches. By default only when the caller
    names no cache: one that names it (qualification tools) has nothing else read behind its back. ``cache_source``: where
    an ALREADY CHOSEN ``cache_dir`` comes from (a plan made again, the definition of an installed service)."""
    min_free_bytes()  # Invalid operator policies are refused even in a read-only preview.
    chosen = tuple(resources)
    if not chosen or len(set(chosen)) != len(chosen) or set(chosen) - {"granite", "cl100k"}:
        raise ProvisionError("Select granite and/or cl100k, without duplicate resources")
    record = catalog()
    if "granite" not in chosen:  # no model: the folder only stages the tokenizer table, and no cache setting is read
        cache, cache_source = (Path(cache_dir).expanduser().absolute() if cache_dir else private_cache()), "unused"
    elif cache_source is None or cache_dir is None:
        cache, cache_source = model_cache_setting(cache_dir)
        if cache_source == "private":
            declared_hub()
    else:
        cache = checked_cache_path(cache_dir, "The model cache", declared=True)
    reuse = cache_dir is None if local_reuse is None else bool(local_reuse)
    # 4.1.3 (D3): the attested table ships in the package. Without an explicit table (argument or
    # MEMORY_V4_CL100K_PATH), the embedded copy is used as is: nothing to download, no env key to write. A damaged
    # installation without it falls back to the explicit, consented download of 4.1.2.
    # An explicit table is an argument or a SET variable, even empty: an empty value is refused, never replaced.
    explicit_table = table_path if table_path is not None else os.environ.get("MEMORY_V4_CL100K_PATH")
    if explicit_table is not None and not str(explicit_table).strip():
        raise ProvisionError("MEMORY_V4_CL100K_PATH is set but empty: unset it or name the attested table")
    embedded = None
    if "cl100k" in chosen and explicit_table is None:
        from ..brief_tokens import embedded_table
        embedded = embedded_table()
        if embedded is not None and not matches(embedded, record["cl100k"]):
            # A damaged installation is reported as such; the download fallback is only for a missing copy.
            raise ProvisionError("The embedded cl100k table differs from the attested one: reinstall memory-os-ai; "
                                 "nothing downloaded, never replaced")
    table = embedded or Path(explicit_table if explicit_table is not None else
                             Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "memory-os/cl100k_base.tiktoken").expanduser().absolute()
    table_source = "embedded" if embedded else ("explicit" if explicit_table is not None else "download")
    model = model_dir(cache, record["model_id"])
    snapshot = model / "snapshots" / record["revision"]
    files = []
    ref_present = False
    if "granite" in chosen:
        try:
            ref_present = _inventory(cache, model, snapshot, record, files, reuse)
        except OSError as exc:
            raise ProvisionError("Existing Granite files cannot be read; preserve them and investigate ("
                                 + type(exc).__name__ + ")") from None
    copy = shared_copy(cache, record) if reuse and any(not item["present"] for item in files) else None
    for item in files:
        if copy and not item["present"]:
            item["local_copy"] = str(copy["files"][item["path"]])
    if "cl100k" in chosen:
        item = record["cl100k"]
        present = matches(table, item)
        if (table.exists() or _winfs.is_link(table)) and not present:
            raise ProvisionError("Existing cl100k table differs; never overwritten")
        files.append({**item, "path": "cl100k_base.tiktoken", "resource": "cl100k",
                      "target": str(table), "present": present, "table_source": table_source})
    copied = sum(item["bytes"] for item in files if item.get("local_copy"))
    missing = sum(item["bytes"] for item in files if not item["present"] and not item.get("local_copy"))
    if sum(item["bytes"] for item in files) > CAP:
        raise ProvisionError("Resource manifest exceeds 300 MB cap")
    ready = not missing and not copied and ("granite" not in chosen or ref_present)
    return {"schema_version": 1, "ok": True, "mode": "preview", "ready": ready, "table_source": table_source,
            "resources": list(chosen), "revision": record["revision"], "model_id": record["model_id"],
            "catalog_sha256": sha256(CATALOG), "cache_dir": str(cache), "cache_source": cache_source,
            "local_reuse": reuse, "local_copy_from": str(copy["cache"]) if copy else None, "copy_bytes": copied,
            "table_path": None if embedded else str(table),
            "files": files, "download_bytes": missing, "peak_additional_bytes_upper_bound": 2 * (missing + copied) + 1_000_000,
            "env": {**(_cache_env(cache, cache_source) if "granite" in chosen and cache_source != "definition" else {}),
                    **({"MEMORY_V4_CL100K_PATH": str(table)} if "cl100k" in chosen and not embedded else {}),
                    "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}}


def _inventory(cache: Path, model: Path, snapshot: Path, record: dict, files: list, reuse: bool) -> bool:
    """Fill ``files`` with the catalogue and what ``cache`` already holds; returns whether ``refs/main`` is the pinned
    revision. Whatever is there must be what the loader accepts: a cache it would refuse is never announced as ready."""
    from ..model_loading import ModelPathRefused, _contained_snapshot
    ref_present = checked_ref(model / "refs/main", record["revision"])
    if os.path.lexists(snapshot):
        try:
            _contained_snapshot(model, record["revision"], record["model_id"])
        except (ModelPathRefused, RuntimeError) as exc:
            raise ProvisionError(f"{exc}; move the model folder aside and provision it again") from None
    # A cache the operator NAMED may be a shared one, under any spelling; the owned one never is, not even as a link.
    owned = same_path(cache, private_cache())
    others = [path for path in shared_caches() if not same_path(path, cache)
              and (owned or os.path.realpath(path) != os.path.realpath(cache))] if reuse else []
    for item in record["files"]:
        target = snapshot / item["path"]
        present = matches(target, item)
        if (target.exists() or _winfs.is_link(target)) and not present:
            raise ProvisionError("Existing Granite file differs; preserve it and investigate: " + item["path"])
        if present and _same_file_as(target, item["path"], record, others):
            raise ProvisionError("Existing Granite file is a link to another cache; move the model folder aside and "
                                 "provision it again: " + item["path"])
        files.append({**item, "resource": "granite", "target": str(target),
                      "url": f'https://huggingface.co/{record["model_id"]}/resolve/{record["revision"]}/{item["path"]}',
                      "present": present})
    return ref_present


def _same_file_as(target: Path, name: str, record: dict, others) -> bool:
    """The very file of another cache (a hard link): what happens to that one would happen to ours."""
    for cache in others:
        try:
            if os.path.samefile(target, model_dir(cache, record["model_id"]) / "snapshots" / record["revision"] / name):
                return True
        except OSError:
            continue
    return False


def _cache_env(cache: Path, source: str) -> dict:
    """What a service declares: ``HF_HUB_CACHE`` (also read by the releases up to 4.4.1), and for a cache CHOSEN by the
    operator, be it the default folder, the variable that says so: a chosen cache has no fallback."""
    return {"HF_HUB_CACHE": str(cache),
            **({MODEL_CACHE_ENV: str(cache)} if source in ("argument", MODEL_CACHE_ENV) else {})}


def service_env() -> dict:
    """The resource variables of a semantic service, WITHOUT looking at the model files, and whatever this shell says:
    whether a definition is ours depends neither on the state of a cache nor on an invalid setting."""
    try:
        cache, source = model_cache_setting()
    except ProvisionError:
        cache, source = private_cache(), "private"
    return {**_cache_env(cache, source), **plan(resources=("cl100k",))["env"]}


def guard(path: Path) -> None:
    """Disk and swap guard. macOS: unchanged. Linux: retained cell with its lock, statvfs, /proc/meminfo."""
    minimum = min_free_bytes()
    existing = path
    while not existing.exists():
        existing = existing.parent
    platform_name = sys_platform()
    linux = platform_name.startswith("linux")
    free = storage.statvfs_free_bytes(existing) if linux else shutil.disk_usage(existing).free
    if free < minimum:
        raise ProvisionError(f"Disk guard: {free} bytes free < effective minimum {minimum} bytes")
    if platform_name == "darwin":
        try:
            result = subprocess.run(["/usr/sbin/sysctl", "vm.swapusage"], text=True, capture_output=True, timeout=3)
            match = re.search(r"used\s*=\s*([\d.]+)([KMGT])", result.stdout)
            if result.returncode or not match:
                raise ProvisionError("Swap measurement unavailable")
            used = float(match[1]) * 1024 ** ("KMGT".index(match[2]) + 1)
            if used > storage.SWAP_LIMIT_BYTES:
                raise ProvisionError("Swap guard: more than 8.5 GB")
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProvisionError("Swap measurement unavailable") from exc
    elif linux:
        resource_gate(("cl100k",))
        try:
            used = storage.linux_swap_used_bytes()
        except (OSError, RuntimeError) as exc:
            raise ProvisionError("Swap measurement unavailable") from exc
        if used > storage.SWAP_LIMIT_BYTES:
            raise ProvisionError("Swap guard: more than 8.5 GB")
    elif _winfs.WINDOWS and platform_name == "win32":
        # 4.3.0, W4 (run 46596178206): the Windows cell, as the Linux one: the retained cell with its lock, the disk
        # (shutil.disk_usage) and the swap in use, the page files read by NtQuerySystemInformation (W2, S4 guard).
        resource_gate(("cl100k",))
        try:
            used = storage.windows_pagefile_used_bytes()
        except (OSError, RuntimeError) as exc:
            raise ProvisionError("Swap measurement unavailable") from exc
        if used > storage.SWAP_LIMIT_BYTES:
            raise ProvisionError("Swap guard: more than 8.5 GB")
    else:
        raise ProvisionError("Resource acquisition qualified only for macOS and the retained Linux cell")


def resource_gate(resources) -> None:
    """Outside macOS (unchanged), resources are acquired only on a retained cell that embeds its lock.

    Granite belongs to the semantic profile, which stays limited to its own cell.
    """
    if sys_platform() == "darwin":
        return
    verdict = cell.acceptance(cell.detect(), profile="semantic" if "granite" in resources else "lexical")
    if not verdict["ok"]:
        raise ProvisionError(verdict["message"])


def sys_platform():
    import sys
    return sys.platform


def allowed_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and parsed.port in {None, 443} and not parsed.username and not parsed.password and (
        host in {"huggingface.co", "openaipublic.blob.core.windows.net"} or host.endswith(".hf.co")
        or host.endswith(".huggingface.co"))


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise ProvisionError("Resource redirected to an unapproved host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener():
    # Public files only. Never use Hugging Face auth helpers or credential files.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), SafeRedirect())


def upstream_check(source, record: dict) -> None:
    url = f'https://huggingface.co/api/models/{record["model_id"]}/revision/{record["revision"]}?blobs=true'
    with source.open(url, timeout=30) as response:
        data = response.read(1_000_001)
        if len(data) > 1_000_000:
            raise ProvisionError("Oversized upstream metadata")
    info = json.loads(data)
    if info.get("sha") != record["revision"] or info.get("cardData", {}).get("license") != "apache-2.0":
        raise ProvisionError("Upstream revision/licence differs from approved manifest")
    by_name = {item["rfilename"]: item for item in info["siblings"]}
    for item in record["files"]:
        upstream = by_name.get(item["path"], {})
        blob = upstream.get("lfs", {}).get("sha256") or upstream.get("blobId")
        if upstream.get("size") != item["bytes"] or blob != item["upstream_blob"]:
            raise ProvisionError("Upstream resource metadata differs: " + item["path"])


LOCK_NAME = ".memory-os-provision.lock"
ABANDONED_S = 900                # a provisioning is bounded to 600 s: an older lock survived a power cut or a kill


def lock_age(cache: Path) -> float | None:
    """Seconds since the provisioning lock of ``cache`` was taken; None without a lock. It is never removed here."""
    try:
        return max(0.0, time.time() - os.lstat(cache / LOCK_NAME).st_mtime)
    except OSError:
        return None


# 4.5.0 (Lot 2): what a starting server writes in its lock, which it also holds by the system (``_winfs.lock``) as long as
# it lives: such a lock that nobody holds any more was left by a server killed during its copy, and the next start takes
# it over. A lock without this content (an operator's command, an older version) is never adopted nor removed.
STARTUP_LOCK = b"memory-os startup copy v1\n"
STARTUP_STAGE = ".memory-os-provision-startup-"


def _take_over(path: Path) -> int | None:
    """The descriptor, locked, of a lock left by a dead starting server; None when it is anything else."""
    try:
        fd = _winfs.open(path, os.O_RDWR | _winfs.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if os.read(fd, 64) != STARTUP_LOCK:     # read first: never in the way of a lock being created
            raise OSError("another kind of lock")
        _winfs.lock(fd)
        here, there = os.fstat(fd), os.lstat(path)
        if (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino):
            return fd
    except OSError:                         # held: its server is alive; or gone meanwhile
        pass
    os.close(fd)
    return None


@contextmanager
def lock(cache: Path, *, startup: bool = False):
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / LOCK_NAME
    try:
        fd = _winfs.open(path, (os.O_RDWR if startup else os.O_WRONLY) | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        fd = _take_over(path) if startup else None
        if fd is None:
            raise ProvisionError("Provisioning lock exists; no automatic adoption/removal") from exc
    else:
        if startup:
            _winfs.lock(fd)
            os.write(fd, STARTUP_LOCK)
    try:
        if startup:
            for left in cache.glob(STARTUP_STAGE + "*"):     # ours alone, and nobody else copies under this lock
                shutil.rmtree(left, ignore_errors=True)
        else:
            os.close(fd)
            fd = None
        yield
    finally:
        if fd is not None and _winfs.WINDOWS:
            os.close(fd)                    # an open file cannot be removed there
            fd = None
        path.unlink()
        if fd is not None:
            os.close(fd)


def _safe_parent(target: Path):
    if any(_winfs.is_link(p) for p in (target, *target.parents)):
        raise ProvisionError("Refusing a symlinked write destination")
    target.parent.mkdir(parents=True, exist_ok=True)


def _sync_parent(path: Path):
    _winfs.sync_dir(path.parent)                # no effect on Windows (D23)


def _install(partial: Path, target: Path):
    _safe_parent(target)
    try:
        os.link(partial, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        # A user may place the tokenizer table on another filesystem.
        local = target.parent / (".memory-os-" + uuid.uuid4().hex + ".part")
        with partial.open("rb") as source, local.open("xb") as out:
            shutil.copyfileobj(source, out, 1_048_576)
            out.flush()
            os.fsync(out.fileno())
        os.link(local, target)
        local.unlink()  # success only; failures preserve the staging file
    _sync_parent(target)


def _table_argument(preview: dict):
    """The table argument that reproduces ``preview``: only an EXPLICIT table is passed again; the embedded copy and
    the download destination are derived again by ``plan`` (same provenance, same destination)."""
    return preview["table_path"] if preview.get("table_source") == "explicit" else None


def _staged_copy(item: dict, partial: Path) -> None:
    """Copy the verified local file into the staging area: bytes only, no link of any kind to the shared cache. What is
    READ NOW is judged: the file may have changed since the preview."""
    changed = ProvisionError("The local copy changed since the preview; nothing activated, create a new preview")
    try:
        fd = _winfs.open_confined(item["local_copy"])
    except OSError:
        raise changed from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size != item["bytes"]:
        os.close(fd)
        raise changed
    digest = hashlib.sha256()
    count = 0
    with os.fdopen(fd, "rb") as source, partial.open("xb") as out:
        while data := source.read(1_048_576):
            _give_up_if_stopped()
            count += len(data)
            if count > item["bytes"]:
                break
            digest.update(data)
            out.write(data)
        out.flush()
        os.fsync(out.fileno())
    if count != item["bytes"] or digest.hexdigest() != item["sha256"]:
        raise changed


def _room(cache: Path, needed: int) -> None:
    """Start of a server: only what the copy itself needs. The thresholds of ``guard`` are for an operator's command."""
    existing = cache
    while not existing.exists():
        existing = existing.parent
    if shutil.disk_usage(existing).free < needed + 500_000_000:
        raise ProvisionError("Not enough free disk to copy the model into its own cache")


def own_local_model(*, wait_s: float = 15.0) -> str:
    """Called by the server before it loads the model: give Memory OS AI its own copy, WITHOUT any network.

    ``configured`` (a cache was chosen: nothing to do), ``owned`` (already in place), ``copied``, or ``unavailable`` (no
    verified local copy: the pinned ``refs/main`` and the 10 files with their SHA-256). The shared cache is never
    written, and the copy holds no link to it. A failure raises ``ProvisionError``: no staging folder is left, and the
    cache is not in place (verified files already activated are used by the next attempt)."""
    record = catalog()
    cache, source = model_cache_setting()
    if source != "private":
        return "configured"
    deadline = time.monotonic() + wait_s
    while not in_place(cache, record):
        _give_up_if_stopped()
        try:
            preview = plan(resources=("granite",), local_reuse=True)
            if preview["download_bytes"]:
                return "unavailable"
            result = apply(preview, startup=True)
            if result["ok"]:
                return "copied"
            refusal = result.get("error") or "copy refused"
        except ProvisionError as exc:
            refusal = str(exc)
        age = lock_age(cache)            # read ONCE, and before the marker: the other server may finish at any time
        if in_place(cache, record):
            break
        if age is None or age > ABANDONED_S or time.monotonic() > deadline:
            raise ProvisionError(refusal)
        time.sleep(0.2)
    return "owned"


def apply(preview: dict, *, download_approved: bool = False, startup: bool = False) -> dict:
    """Revalidate, then provision sequentially. No service, token or client changes.

    ``startup``: the copy made by a starting server (``own_local_model``): never a download, its own disk check instead
    of the platform and machine guards of an operator's command, and no staging folder kept."""
    expected = plan(resources=preview["resources"], cache_dir=preview["cache_dir"], table_path=_table_argument(preview),
                    local_reuse=preview.get("local_reuse"), cache_source=preview.get("cache_source"))
    if preview != expected:
        raise ProvisionError("Resources changed since preview; create a new preview")
    if expected["ready"]:
        return {**expected, "mode": "apply", "downloaded_bytes": 0, "modified": False}
    if expected["cache_source"] == "definition":
        raise ProvisionError("The cache declared by an installed service is only read, never written")
    if startup and expected["download_bytes"]:
        raise ProvisionError("A starting server never downloads")
    if expected["download_bytes"] and not download_approved:
        raise ProvisionError("Missing resources: explicit --download-approved consent required")
    cache = Path(expected["cache_dir"])
    if startup:
        _room(cache, expected["copy_bytes"])
    else:
        resource_gate(expected["resources"])
        guard(cache)
        for item in expected["files"]:
            guard(Path(item["target"]).parent)
    started = time.monotonic()
    received = copied = 0
    stage = cache / ((STARTUP_STAGE if startup else ".memory-os-provision-") + uuid.uuid4().hex)
    report = {"ok": False, "mode": "apply",
              "staging_dir": str(stage), "downloaded_bytes": 0, "copied_bytes": 0}
    try:
        _safe_parent(cache / "placeholder")
        with lock(cache, startup=startup):
            stage.mkdir(mode=0o700)
            source = opener() if expected["download_bytes"] else None     # a local copy opens no network at all
            record = catalog()
            if any(x["resource"] == "granite" and not x["present"] and not x.get("local_copy")
                   for x in expected["files"]):
                upstream_check(source, record)
            staged = []
            for index, item in enumerate(expected["files"]):
                if item["present"]:
                    continue
                if not startup:
                    guard(cache)
                partial = stage / f"{index:02d}.part"
                if item.get("local_copy"):
                    _staged_copy(item, partial)
                    copied += item["bytes"]
                    staged.append((partial, item))
                    continue
                h = hashlib.sha256()
                count = 0
                with source.open(item["url"], timeout=30) as response, partial.open("xb") as out:
                    if not allowed_url(response.geturl()):
                        raise ProvisionError("Unapproved resource URL")
                    length = response.headers.get("Content-Length")
                    if length is None or int(length) != item["bytes"]:
                        raise ProvisionError("Resource declared length differs from pinned manifest")
                    while True:
                        if time.monotonic() - started > 600:
                            raise ProvisionError("Provisioning wall-time budget exceeded (600 s)")
                        guard(cache)
                        data = response.read(min(4_194_304, item["bytes"] - count + 1))
                        if not data:
                            break
                        out.write(data)
                        count += len(data)
                        received += len(data)
                        h.update(data)
                        if count > item["bytes"] or received > CAP:
                            raise ProvisionError("Resource download cap exceeded")
                    out.flush()
                    os.fsync(out.fileno())
                if count != item["bytes"] or h.hexdigest() != item["sha256"]:
                    raise ProvisionError("Resource size/SHA-256 mismatch; staging preserved")
                blob = item.get("upstream_blob", "")
                if len(blob) == 40:
                    git_hash = hashlib.sha1(f"blob {count}\0".encode() + partial.read_bytes(),
                                            usedforsecurity=False).hexdigest()
                    if git_hash != blob:
                        raise ProvisionError("Upstream Git blob mismatch")
                staged.append((partial, item))
            # Activation only after every staged resource is verified.
            for partial, item in staged:
                target = Path(item["target"])
                # Hard-link creation is exclusive; never overwrite another writer.
                _install(partial, target)
            if "granite" in expected["resources"]:
                ref = cache / ("models--" + record["model_id"].replace("/", "--")) / "refs/main"
                _safe_parent(ref)
                if not checked_ref(ref, record["revision"]):
                    ready_ref = stage / "main.ref"
                    with ready_ref.open("xb") as out:
                        out.write(record["revision"].encode('ascii'))
                        out.flush()
                        os.fsync(out.fileno())
                    _install(ready_ref, ref)
            final = plan(resources=expected["resources"], cache_dir=cache, table_path=_table_argument(expected),
                         local_reuse=expected["local_reuse"], cache_source=expected["cache_source"])
            if not final["ready"]:
                raise ProvisionError("Provisioned resources failed final inventory")
            report = {**final, "ok": True, "mode": "apply", "modified": True, "staging_dir": str(stage),
                      "local_copy_from": expected["local_copy_from"]}
    except (SystemExit, KeyboardInterrupt):
        if startup:                       # the server is stopped during its copy: no 220 MB left at each attempt
            shutil.rmtree(stage, ignore_errors=True)
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ProvisionError) as exc:
        # No signed CDN URLs, credentials, or model content in the error report.
        report["code"] = "provision_failed"
        report["error"] = str(exc) if isinstance(exc, ProvisionError) else type(exc).__name__
    report.update(downloaded_bytes=received, copied_bytes=copied, elapsed_ms=round(1000 * (time.monotonic() - started), 3))
    if startup:
        shutil.rmtree(stage, ignore_errors=True)       # ours alone (random name): a failing start never fills the disk
    elif stage.exists():
        try:
            (stage / "PROVENANCE.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        except OSError:                   # 4.5.0: a full disk, the very failure to report: the answer says it
            report["provenance_written"] = False
    return report
