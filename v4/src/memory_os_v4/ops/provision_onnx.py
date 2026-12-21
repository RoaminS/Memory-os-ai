"""Files of the EXPERIMENTAL ONNX encoder (``onnx_embed``): their own pinned set, in a folder of their own below the
model cache of Memory OS ai (``provision.model_cache_setting``: ``MEMORY_V4_MODEL_CACHE``, else the owned cache).

Separate from the PyTorch files on purpose: neither set is part of the other, completes it or damages it, going back to
PyTorch needs no file operation, and each set stays below ``provision.CAP``. The 25 MB tokenizer is therefore stored
twice when both are installed.

Preview by default; a download needs both ``--apply`` and ``--download-approved``, exactly as for the PyTorch set, with
the same guards, lock, hosts, upstream cross-check and exclusive activation. No shared Hugging Face cache is read: there is no
local copy, unlike the PyTorch set.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import time
import uuid

from ..model_loading import ModelPathRefused, _contained_snapshot
from ..onnx_embed import MODEL_NAME
from . import provision
from .provision import ProvisionError

CATALOG = provision.CATALOG.with_name("provision_onnx_v1.json")
RESOURCE = "granite-onnx"
SUBFOLDER = "onnx-quint8"
COMMAND = f"memory-os-admin provision --resources {RESOURCE} --apply"
WALL_TIME_S = 600


def catalog() -> dict:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def onnx_cache(cache_dir=None, *, environ=None) -> tuple[Path, str]:
    """``(folder, source)``: one setting, one folder next to the PyTorch snapshot, never inside it."""
    cache, source = provision.model_cache_setting(cache_dir, environ=environ)
    return cache / SUBFOLDER, source


def located(environ=None) -> Path:
    """The snapshot folder, after the structural checks of the PyTorch loader; ``ModelPathRefused`` otherwise."""
    record = catalog()
    try:
        cache, _ = onnx_cache(environ=environ)
        pinned = provision.checked_ref(provision.model_dir(cache, record["model_id"]) / "refs/main", record["revision"])
    except ProvisionError as exc:
        raise ModelPathRefused(f"ONNX encoder: {exc}") from None
    if not pinned:
        raise ModelPathRefused(f"ONNX encoder: its files are not installed in {cache}; offline, nothing is downloaded: "
                               f"run `{COMMAND}` (add --download-approved to allow the download)")
    return _contained_snapshot(provision.model_dir(cache, record["model_id"]), record["revision"], record["model_id"])


def verified_files(snapshot: Path, record: dict) -> dict[str, bytes]:
    """The content of every file of the set, read once: what is verified is what is loaded."""
    files = {}
    for item in record["files"]:
        try:
            with (snapshot / item["path"]).open("rb") as stream:
                data = stream.read(item["bytes"] + 1)
        except OSError:
            data = b""
        if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ModelPathRefused(f"ONNX encoder: {item['path']} missing or differs from the pinned manifest "
                                   "(size/sha256); preserve the cache and investigate")
        files[item["path"]] = data
    return files


def state(environ=None) -> tuple[Path, str]:
    """``(folder, state)`` for ``doctor``, with the words of ``provision.cache_state``; read only."""
    cache, _ = onnx_cache(environ=environ)
    return cache, provision.cache_state(cache, catalog())


def plan(*, cache_dir=None) -> dict:
    """Read-only plan; ``cache_dir`` is the model cache, as for the PyTorch set."""
    provision.min_free_bytes()
    record = catalog()
    cache, source = onnx_cache(cache_dir)
    model = provision.model_dir(cache, record["model_id"])
    files: list[dict] = []
    try:
        ref = provision._inventory(cache, model, model / "snapshots" / record["revision"], record, files, False)
    except OSError as exc:
        raise ProvisionError("Existing ONNX files cannot be read; preserve them and investigate ("
                             + type(exc).__name__ + ")") from None
    if sum(item["bytes"] for item in files) > provision.CAP:
        raise ProvisionError("Resource manifest exceeds 300 MB cap")
    missing = sum(item["bytes"] for item in files if not item["present"])
    chosen = {} if source == "private" else {provision.MODEL_CACHE_ENV: str(cache.parent)}
    return {"schema_version": 1, "ok": True, "mode": "preview", "ready": ref and not missing, "status": "experimental",
            "resources": [RESOURCE], "model_id": record["model_id"], "revision": record["revision"],
            "catalog_sha256": provision.sha256(CATALOG), "cache_dir": str(cache.parent), "onnx_dir": str(cache),
            "cache_source": source, "files": [{**item, "resource": RESOURCE} for item in files],
            "download_bytes": missing, "peak_additional_bytes_upper_bound": 2 * missing + 1_000_000,
            "env": {"MEMORY_V4_EMBED_MODEL": MODEL_NAME, **chosen, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}}


def _fetch(source, item: dict, partial: Path, deadline: float) -> None:
    """One file into the staging folder; its length, size and SHA-256 are those of the pinned manifest."""
    digest, count = hashlib.sha256(), 0
    with source.open(item["url"], timeout=30) as response, partial.open("xb") as out:
        if not provision.allowed_url(response.geturl()):
            raise ProvisionError("Unapproved resource URL")
        length = response.headers.get("Content-Length")
        if length is None or int(length) != item["bytes"]:
            raise ProvisionError("Resource declared length differs from pinned manifest")
        while data := response.read(min(4_194_304, item["bytes"] - count + 1)):
            if time.monotonic() > deadline:
                raise ProvisionError(f"Provisioning wall-time budget exceeded ({WALL_TIME_S} s)")
            provision.guard(partial.parent)
            count += len(data)
            if count > item["bytes"]:
                raise ProvisionError("Resource download cap exceeded")
            digest.update(data)
            out.write(data)
        out.flush()
        os.fsync(out.fileno())
    if count != item["bytes"] or digest.hexdigest() != item["sha256"]:
        raise ProvisionError("Resource size/SHA-256 mismatch; staging preserved")


def apply(preview: dict, *, download_approved: bool = False) -> dict:
    """Plan again, then download, verify everything, and only then activate; ``refs/main`` is written last."""
    cache_dir = None if preview["cache_source"] == "private" else preview["cache_dir"]
    expected = plan(cache_dir=cache_dir)
    if {**preview, "cache_source": None} != {**expected, "cache_source": None}:
        raise ProvisionError("Resources changed since preview; create a new preview")
    if expected["ready"]:
        return {**expected, "mode": "apply", "downloaded_bytes": 0, "modified": False}
    if expected["download_bytes"] and not download_approved:
        raise ProvisionError("Missing resources: explicit --download-approved consent required")
    provision.resource_gate(("granite",))                 # the cells of the semantic profile, no other claim
    cache, record, started = Path(expected["onnx_dir"]), catalog(), time.monotonic()
    provision.guard(cache)
    stage = cache / (".memory-os-provision-" + uuid.uuid4().hex)
    report = {"ok": False, "mode": "apply", "staging_dir": str(stage), "downloaded_bytes": 0}
    try:
        provision._safe_parent(cache / "placeholder")
        with provision.lock(cache):
            stage.mkdir(mode=0o700)
            staged = []
            if expected["download_bytes"]:
                source = provision.opener()
                provision.upstream_check(source, record)
                for index, item in enumerate(expected["files"]):
                    if not item["present"]:
                        partial = stage / f"{index:02d}.part"
                        _fetch(source, item, partial, started + WALL_TIME_S)
                        staged.append((partial, item))
            for partial, item in staged:
                provision._install(partial, Path(item["target"]))
            ref = provision.model_dir(cache, record["model_id"]) / "refs/main"
            if not provision.checked_ref(ref, record["revision"]):
                ready_ref = stage / "main.ref"
                with ready_ref.open("xb") as out:
                    out.write(record["revision"].encode("ascii"))
                    out.flush()
                    os.fsync(out.fileno())
                provision._install(ready_ref, ref)
            final = plan(cache_dir=cache_dir)
            if not final["ready"]:
                raise ProvisionError("Provisioned resources failed final inventory")
            report = {**final, "mode": "apply", "modified": True, "staging_dir": str(stage),
                      "downloaded_bytes": sum(item["bytes"] for _, item in staged)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ProvisionError) as exc:
        report["code"] = "provision_failed"              # no signed URL nor model content in the report
        report["error"] = str(exc) if isinstance(exc, ProvisionError) else type(exc).__name__
    report["elapsed_ms"] = round(1000 * (time.monotonic() - started), 3)
    if stage.exists():
        (stage / "PROVENANCE.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
