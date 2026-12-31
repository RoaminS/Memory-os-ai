"""Synthetic catalogue model and Hugging Face caches for the owned model cache tests (no ML stack, no network)."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path

from memory_os_v4.ops import provision

REAL = json.loads(provision.CATALOG.read_text(encoding="utf-8"))
REAL_PLAN, REAL_APPLY = provision.plan, provision.apply
GRANITE, PINNED = REAL["model_id"], REAL["revision"]
NEW_MAIN = "d0638e6c" + "0" * 32                 # another commit published by the model's author
FILES = {item["path"]: f"synthetic {item['path']}\n".encode() for item in REAL["files"]}
FOLDER = "models--" + GRANITE.replace("/", "--")
CACHE_VARIABLES = ("HF_HOME", "HF_HUB_CACHE", "MEMORY_V4_MODEL_CACHE", "MEMORY_V4_CL100K_PATH")


def use_synthetic_model(monkeypatch, root: Path) -> dict:
    """The real catalogue (model, revision, 10 paths, real tokenizer table) with synthetic file contents."""
    record = {**REAL, "files": [{**item, "bytes": len(FILES[item["path"]]),
                                 "sha256": hashlib.sha256(FILES[item["path"]]).hexdigest(),
                                 "upstream_blob": git_blob(FILES[item["path"]])} for item in REAL["files"]]}
    catalogue = root / "catalogue.json"
    catalogue.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(provision, "CATALOG", catalogue)
    monkeypatch.setattr(provision, "guard", lambda *a: None)
    monkeypatch.setattr(provision, "resource_gate", lambda *a: None)
    return record


def git_blob(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def use_home(monkeypatch, home: Path) -> None:
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    for name in CACHE_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def shared_hub(home: Path) -> Path:
    return home / ".cache/huggingface/hub"


def fill(hub: Path, *, ref: str = PINNED, revision: str = PINNED, skip=()) -> Path:
    """The model as huggingface_hub writes it: blobs, relative links, refs/main. Returns the model folder."""
    model = hub / FOLDER
    for name, data in FILES.items():
        if name in skip:
            continue
        blob = model / "blobs" / hashlib.sha256(data).hexdigest()
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(data)
        link = model / "snapshots" / revision / name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(os.path.relpath(blob, link.parent))
    (model / "refs").mkdir(parents=True, exist_ok=True)
    (model / "refs/main").write_bytes(ref.encode("ascii"))
    return model


def inventory(root: Path) -> dict:
    """Every entry below ``root``: kind, bytes or link target, mode and modification time."""
    found = {}
    for path in sorted(root.rglob("*")) if root.exists() else []:
        info = path.lstat()
        content = os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None
        found[path.relative_to(root).as_posix()] = (content, info.st_mode, info.st_mtime_ns)
    return found


class Upstream:
    """The only network of the tests: huggingface.co, answering for the synthetic catalogue."""

    def __init__(self, record):
        self.record, self.calls = record, []

    def open(self, url, timeout):
        self.calls.append(url)
        if "/api/models/" in url:
            data = json.dumps({"sha": self.record["revision"], "cardData": {"license": "apache-2.0"}, "siblings": [
                {"rfilename": item["path"], "size": item["bytes"], "blobId": item["upstream_blob"]}
                for item in self.record["files"]]}).encode()
        else:
            data = FILES[url.split(f"/resolve/{self.record['revision']}/", 1)[1]]
        answer = io.BytesIO(data)
        answer.headers = {"Content-Length": str(len(data))}
        answer.geturl = lambda: url
        return answer
