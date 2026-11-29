"""4.2.0, replay R1 (contract §3 Lot 3 point 4): the two downloads of R1, each pinned and verified BY CONSTRUCTION.

- BEAM 100K: the frozen revision; the remote parquet is chosen by its SHA-256 (``beam.PARQUET_SHA``), never by a
  name; its bytes, then the JSONL converted from them (pyarrow 23.0.0, the version of the original conversion), must
  have exactly the frozen digests (``beam.PARQUET_SHA``, ``beam.DATA_SHA`` = 613b85b9…).
- Granite: the frozen revision; each file of the snapshot must have exactly the SHA-256 recorded in the H2 freeze v3
  (``r1_granite_snapshot_v1.json``), the total size too.

Everything is written into a fresh STAGING directory next to the destination, and moved to the destination by one
rename only after every check passed. On any refusal the destination is never created; the staging directory is
renamed ``.rejected-…`` and kept as evidence. Destinations must be absent and outside production (``r1_guard``); the
resource thresholds (5 GB free, 8.5 GB swap) are checked before any network access and during the download.
Nothing here is run without Romain's dated download GO, passed explicitly; the network functions are injectable so
that the tests never download anything.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import urllib.request

from . import beam
from .r1_guard import check_resources, refuse_production

DATASET = "Mohammadta/BEAM"
PYARROW_VERSION = "23.0.0"
PARQUET_CAP = 100_000_000
CONVERSATIONS = 20
GRANITE_RECORD = Path(__file__).with_name("r1_granite_snapshot_v1.json")
CHUNK = 1 << 20


class AcquisitionRefused(ValueError):
    """A check failed: nothing was written at the destination."""


def _fetch_json(url: str, limit: int = 2_000_000):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read(limit + 1)[:limit])


def _open(url: str):
    return urllib.request.urlopen(url, timeout=120)


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _destination(path, what: str, home=None) -> Path:
    destination = refuse_production(path, what=what, home=home)
    if os.path.lexists(destination):
        raise AcquisitionRefused(f"{what}: {destination} already exists; a prior acquisition is never overwritten")
    if not destination.parent.is_dir():
        raise AcquisitionRefused(f"{what}: the parent {destination.parent} must be an existing directory")
    return destination


def _staging(destination: Path) -> Path:
    staging = destination.parent / f".{destination.name}.staging-{os.getpid()}"
    staging.mkdir(mode=0o700)
    return staging


def _reject(staging: Path) -> Path:
    rejected = staging.with_name(staging.name.replace(".staging-", ".rejected-"))
    os.rename(staging, rejected)
    return rejected


def _publish(staging: Path, destination: Path, resources) -> None:
    resources(destination.parent)                           # last check before publication
    if os.path.lexists(destination):
        raise AcquisitionRefused(f"{destination} appeared during the acquisition; nothing is published")
    os.rename(staging, destination)


def verify_granite(model_dir, *, record=None, home=None) -> dict:
    """The dedicated model cache must be EXACTLY the reviewed snapshot: confined (no link, no special file),
    ``refs/main`` = the frozen revision, ``snapshots/<revision>`` = exactly the reviewed files with their SHA-256 and
    total size; only HF's offline markers (``.no_exist/``, empty files) may be added. Run at ``prepare`` and at every
    later check (``beam_h2.encoder_record``), so a cache changed before or after the freeze refuses."""
    from .r1_guard import confined_tree
    record = record or granite_record()
    root = confined_tree(model_dir, what="Granite model cache", home=home)
    # The engine resolves ``<hub>/models--org--name`` from the model id: the verified directory must BE that one
    # (Codex, R1 tooling round 2, point 4); a renamed copy would leave the canonical neighbour unverified.
    if root.name != "models--" + record["model"].replace("/", "--"):
        raise AcquisitionRefused(f"the model cache must be named models--{record['model'].replace('/', '--')}")
    revision = record["revision"]
    snapshot = root / "snapshots" / revision
    found, extra, total = {}, [], 0
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            continue
        if relative.startswith(f"snapshots/{revision}/"):
            found[path.relative_to(snapshot).as_posix()] = _sha(path)
            total += path.stat().st_size
        elif relative == "refs/main" or (relative.startswith(".no_exist/") and path.stat().st_size == 0):
            continue
        else:
            extra.append(relative)
    if not (root / "refs" / "main").is_file() or (root / "refs" / "main").read_text().strip() != revision:
        raise AcquisitionRefused("the cached Granite reference is not the frozen revision")
    if extra or found != record["files"] or total != record["bytes"]:
        raise AcquisitionRefused(f"the Granite cache is not the reviewed snapshot (extra {extra[:3]}, "
                                 f"{len(found)} files, {total} bytes)")
    return {"files": len(found), "bytes": total, "files_sha256": record["files_sha256"]}


def _download(url: str, target: Path, *, size_cap: int, guard_path: Path, opener, resources) -> tuple[int, str]:
    digest, total = hashlib.sha256(), 0
    resources(guard_path)                                   # before EVERY network open
    with opener(url) as response, target.open("xb") as handle:
        while block := response.read(CHUNK):
            total += len(block)
            if total > size_cap:
                raise AcquisitionRefused(f"{target.name}: more than {size_cap} bytes; refused")
            resources(guard_path)
            digest.update(block)
            handle.write(block)
    return total, digest.hexdigest()


def convert_with_pyarrow(parquet: Path, jsonl: Path, tick=lambda: None) -> int:
    """The converter of the BEAM acquisitions (``acquire_beam_500k.py``): one row per line, ``json.dumps(row,
    ensure_ascii=False, default=str)``; returns the number of rows. ``tick`` (the resource check) runs before every
    row, so a threshold breach DURING the conversion stops it at once."""
    import pyarrow.parquet as pq
    count = 0
    with jsonl.open("x", encoding="utf-8") as target:
        for batch in pq.ParquetFile(parquet).iter_batches(batch_size=1):
            for row in batch.to_pylist():
                tick()
                target.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                count += 1
    return count


def pyarrow_version() -> str | None:
    try:
        import pyarrow
    except ImportError:
        return None
    return pyarrow.__version__


def plan_beam(destination) -> dict:
    return {"dataset": DATASET, "revision": beam.REVISION, "parquet_sha256": beam.PARQUET_SHA,
            "jsonl_sha256": beam.DATA_SHA, "destination": str(destination), "pyarrow_required": PYARROW_VERSION,
            "network": f"https://huggingface.co/api/datasets/{DATASET}/tree/{beam.REVISION}/data, then the one file "
                       "whose LFS SHA-256 is the frozen parquet digest", "writes": "staging, then one rename"}


def acquire_beam(destination, download_go: str, *, fetch_json=_fetch_json, opener=_open,
                 converter=convert_with_pyarrow, arrow_version=pyarrow_version, resources=check_resources,
                 parquet_sha=beam.PARQUET_SHA, data_sha=beam.DATA_SHA, conversations=CONVERSATIONS, home=None) -> dict:
    if not isinstance(download_go, str) or not download_go.strip():
        raise AcquisitionRefused("a dated download GO from Romain is required (--romain-download-go)")
    destination = _destination(destination, "BEAM 100K destination", home)
    if converter is convert_with_pyarrow and arrow_version() != PYARROW_VERSION:
        raise AcquisitionRefused(f"pyarrow {PYARROW_VERSION} is required (the original conversion); found "
                                 f"{arrow_version()}; nothing downloaded")
    resources(destination.parent)
    listing = fetch_json(f"https://huggingface.co/api/datasets/{DATASET}/tree/{beam.REVISION}/data")
    matches = [entry for entry in listing if isinstance(entry, dict)
               and (entry.get("lfs") or {}).get("oid") == parquet_sha]
    if len(matches) != 1 or not isinstance(matches[0].get("path"), str) or not matches[0]["path"].endswith(".parquet"):
        raise AcquisitionRefused("the frozen revision does not list exactly one parquet with the frozen SHA-256")
    remote, size = matches[0]["path"], matches[0].get("size")
    if type(size) is not int or not 0 < size <= PARQUET_CAP:
        raise AcquisitionRefused("the listed parquet size is missing or beyond the cap")
    staging = _staging(destination)
    try:
        url = f"https://huggingface.co/datasets/{DATASET}/resolve/{beam.REVISION}/{remote}"
        parquet = staging / "beam_100k.parquet"
        total, digest = _download(url, parquet, size_cap=size, guard_path=destination.parent, opener=opener,
                                  resources=resources)
        if total != size or digest != parquet_sha:
            raise AcquisitionRefused("the downloaded parquet is not the frozen file (size or SHA-256)")
        jsonl = staging / "beam_100k.jsonl"
        rows = converter(parquet, jsonl, lambda: resources(destination.parent))   # watched row by row
        resources(destination.parent)                       # and after it
        if rows != conversations or _sha(jsonl) != data_sha:
            raise AcquisitionRefused(f"the converted JSONL is not the frozen corpus ({rows} rows, SHA-256 "
                                     f"{_sha(jsonl)[:12]}… instead of {data_sha[:12]}…)")
        provenance = {"dataset": DATASET, "revision": beam.REVISION, "license": "cc-by-sa-4.0", "file": remote,
                      "sha256": parquet_sha, "bytes": total,
                      "derived_jsonl": {"file": "beam_100k.jsonl", "sha256": data_sha, "rows": rows},
                      "converter": "pyarrow.iter_batches(1).to_pylist; json.dumps(ensure_ascii=False, default=str)",
                      "pyarrow": arrow_version() if converter is convert_with_pyarrow else "injected (tests)",
                      "romain_download_go": download_go, "inference_calls": 0,
                      "tool_sha256": _sha(Path(__file__))}
        with (staging / "PROVENANCE.json").open("x") as handle:
            handle.write(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
        _publish(staging, destination, resources)
    except BaseException:
        _reject(staging)
        raise
    return {"destination": str(destination), **provenance}


def granite_record() -> dict:
    record = json.loads(GRANITE_RECORD.read_text(encoding="utf-8"))
    if hashlib.sha256(json.dumps(record["files"], sort_keys=True).encode()).hexdigest() != record["files_sha256"]:
        raise AcquisitionRefused("the reviewed Granite record is inconsistent (files_sha256)")
    return record


def plan_granite(cache_root) -> dict:
    record = granite_record()
    return {"model": record["model"], "revision": record["revision"], "files": len(record["files"]),
            "bytes": record["bytes"], "files_sha256": record["files_sha256"],
            "destination": str(Path(cache_root) / ("models--" + record["model"].replace("/", "--"))),
            "network": f"https://huggingface.co/{record['model']}/resolve/{record['revision']}/<file>, each file once"}


def acquire_granite(cache_root, download_go: str, *, opener=_open, resources=check_resources, record=None,
                    home=None) -> dict:
    """``cache_root`` is a DEDICATED Hugging Face hub cache (never the shared one); the model directory inside it
    (``models--org--name``) must be absent. The result is the hub layout that ``beam_h2.encoder_record`` reads:
    ``snapshots/<revision>/<files>`` and ``refs/main``."""
    if not isinstance(download_go, str) or not download_go.strip():
        raise AcquisitionRefused("a dated download GO from Romain is required (--romain-download-go)")
    record = record or granite_record()
    root = refuse_production(cache_root, what="Granite cache root", home=home)
    if not root.is_dir():
        raise AcquisitionRefused(f"the dedicated cache root {root} must be an existing directory")
    destination = _destination(root / ("models--" + record["model"].replace("/", "--")), "Granite model cache", home)
    resources(root)
    staging = _staging(destination)
    try:
        snapshot = staging / "snapshots" / record["revision"]
        total = 0
        for name in sorted(record["files"]):
            if name.startswith(("/", "..")) or "/../" in name or "\\" in name:
                raise AcquisitionRefused(f"unsafe file name in the reviewed record: {name!r}")
            target = snapshot / name
            target.parent.mkdir(parents=True, exist_ok=True)
            url = f"https://huggingface.co/{record['model']}/resolve/{record['revision']}/{name}"
            size, digest = _download(url, target, size_cap=record["bytes"], guard_path=root, opener=opener,
                                     resources=resources)
            if digest != record["files"][name]:
                raise AcquisitionRefused(f"{name}: SHA-256 differs from the reviewed snapshot")
            total += size
        if total != record["bytes"]:
            raise AcquisitionRefused(f"snapshot size {total} differs from the reviewed {record['bytes']}")
        (staging / "refs").mkdir()
        with (staging / "refs" / "main").open("x") as handle:
            handle.write(record["revision"])
        _publish(staging, destination, resources)
    except BaseException:
        _reject(staging)
        raise
    return {"destination": str(destination), "files": len(record["files"]), "bytes": total,
            "files_sha256": record["files_sha256"], "romain_download_go": download_go}
