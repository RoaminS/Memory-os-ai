"""Durable request receipts, serialized by MemoryV4's lifetime lease and RLock.

Pending reservations deliberately survive exceptions and crashes. JSONL has no
transaction spanning all mutations: an interrupted request may have partly
applied. Refuse its retry explicitly instead of silently applying it twice.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Callable

from . import _winfs
from .opening import each
from .projects import matches


class RequestConflictError(ValueError):
    pass


class RequestIncompleteError(RuntimeError):
    pass


class RequestPurgedError(RequestConflictError):
    """4.5.0 (Lot 5): the request was applied once and its content was then physically purged. Refused for good: there
    is no result to replay, and applying it again would bring the purged content back."""
    code = "request_purged"

    def __init__(self):
        super().__init__("request_purged: this request_id was already applied, then its content was physically purged; "
                         "nothing is replayed and nothing is written")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def raw_args_sha256(arguments: dict) -> str:
    """Transport arguments, no defaults/scope resolution and no logical request ID."""
    return hashlib.sha256(_json({k: v for k, v in arguments.items() if k != "request_id"}).encode()).hexdigest()


def receipt_of_project(scope: str | None, project: str | None) -> bool:
    """4.5.0 (Lot 3): may a caller working in ``project`` (None: all projects; a ``ProjectScope`` reads its aliases too)
    read a receipt of ``scope`` (``server._request_scope``)? Its own project, or the global blocks, which every project
    reads. A receipt of ALL projects (``"*"``, the label of none: a migration, a global maintenance) names the items of
    the others: no."""
    if project is None:
        return True
    try:
        kind, target = json.loads(scope)
    except (ValueError, TypeError):
        return False
    return kind == "global" or (kind == "project" and matches(target, project))


def lines(path: Path):
    """4.5.0 (Lot 2, v7): the lines of ``path.read_text().splitlines()``, the very same, read one after the other."""
    with path.open(encoding="utf-8") as stream:
        for part in each(stream):
            yield from part.splitlines()


class RequestJournal:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "requests.jsonl"
        self.records: dict[tuple[str, str], dict] = {}
        self._poisoned = False
        if self.path.exists():
            for line in lines(self.path):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    key = (record["scope"], record["request_id"])
                    if record["state"] not in {"pending", "complete"}:
                        raise ValueError("unknown request state")
                    if not isinstance(record["fingerprint"], str):
                        raise ValueError("invalid fingerprint")
                    if record["state"] == "complete" and "result" not in record:
                        raise ValueError("missing result")
                    self.records[key] = record
                except (ValueError, KeyError, TypeError) as exc:
                    raise RuntimeError(
                        "Request journal is damaged; restore or inspect requests.jsonl before retrying writes."
                    ) from exc

    def _append(self, record: dict) -> None:
        line = _json(record) + "\n"
        if record["state"] == "pending":
            # Even a failed fsync has an uncertain durable outcome; never rerun
            # that request automatically in this process.
            self.records[(record["scope"], record["request_id"])] = record
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
            self._sync_directory()
        except BaseException:
            # A partial append must not be followed by more journal records.
            self._poisoned = True
            raise
        self.records[(record["scope"], record["request_id"])] = json.loads(line)

    def _sync_directory(self) -> None:
        _winfs.sync_dir(self.path.parent)               # no effect on Windows (D23), as before

    def execute(self, scope: str, request_id: str, operation: str, payload: dict,
                action: Callable[[], dict], sync: Callable[[], None], *, attestation: dict | None = None,
                validate: Callable[[], None] | None = None) -> dict:
        if self._poisoned:
            raise RuntimeError("Request journal write failed; inspect requests.jsonl and restart before retrying writes")
        fingerprint = hashlib.sha256(_json({"operation": operation, "payload": payload}).encode()).hexdigest()
        key = (scope, request_id)
        previous = self.records.get(key)
        if previous is not None:
            if "purged" in previous:
                raise RequestPurgedError()
            if previous["fingerprint"] != fingerprint:
                raise RequestConflictError("request_id already used with a different operation or payload in this scope")
            if previous["state"] != "complete":
                raise RequestIncompleteError(
                    "request_id has an incomplete outcome; inspect the store before issuing a new request. "
                    "The previous attempt may have partially applied and will not be replayed automatically."
                )
            # A fresh copy keeps callers from modifying the durable response in memory.
            return json.loads(_json(previous["result"]))
        if validate is not None:
            validate()                                  # 4.5.0: a refusal here leaves no pending reservation
        record = {"scope": scope, "request_id": request_id, "fingerprint": fingerprint, "state": "pending",
                  "operation": operation, **(attestation or {})}
        self._append(record)
        result = action()
        sync()
        self._append({**record, "state": "complete", "result": result})
        return result


def sync_sources(data_dir: Path) -> None:
    """Make authoritative mutations durable before a completed receipt is written.

    Embedding/BM25/entity files are disposable caches reconciled on startup.
    """
    for name in ("items.jsonl", "blocks.jsonl", "meta.json", "access.json"):
        path = data_dir / name
        if path.exists():
            _winfs.fsync_file(path)                     # POSIX: open("rb") + fsync, as before (4.3.0, W2)
    _winfs.sync_dir(data_dir)                           # no effect on Windows (D23), as before
