"""4.4.0, Lot 4 (``code_anchors``, arbitrage K2, spec step 0): the references of what must NOT change, to the byte, for a
call that gives no anchor. Not a test module.

``reference(scratch)`` computes them through the public code paths of the server (``server.dispatch`` on a LEXICAL
SQLite engine, no model): the canonical payload and the fingerprint of a ``memory_add_facts`` request (two facts, one
with an identity, ``compensates`` left to None) and of a ``memory_chat_save`` request with facts (the payload that
``execute_request`` receives: request scope resolved, ``request_id`` excluded; fingerprint by the formula of
``idempotency.RequestJournal.execute`` and of ``sqlite_engine.fingerprint``); the wire text (``result_text``) of
their answers and of a ``memory_search``; the keys of every stored head record; the order-preserving digests of the
input schemas of the two writes and of the search; the keys of ``MemoryItem.to_dict()`` and the
``corrections.revision`` of a frozen item.

Volatile values are normalized, never dropped: the ``event_id`` of a change event and the id of an episode (uuid4),
each ``revision`` of a hit (checked equal to ``corrections.revision`` of the stored item first: it digests
``created_at``), and ISO times (rewritten in UTC: ``server._iso`` follows the local zone, the TZ gate runs several).
The search runs under the fixed clock of the lexical policy (``retrieval.time``, as
``lexical_fixture_410.freeze_clock``).

The sealed fixture ``fixtures/code_anchors/compat_v1.json`` was written by this module from ``07c2725`` (Lot 3
committed) BEFORE any change of Lot 4, and checked identical from ``c2c5d9e`` (Lot 2)::

    PYTHONPATH=v4/src python -B v4/tests/code_anchors_compat_440.py write-compat <scratch dir> <out.json>

``test_code_anchors_440`` recomputes ``reference`` on the tree under test and requires the same document.

The keys of the stored records are not their values: ``fixtures/code_anchors/records_v1.json`` (Lot 4 correction,
review compat-donnees) seals the VALUES of the same head records, written by the same calls, volatile fields
normalized (:data:`VOLATILE_RECORD_KEYS`: the creation and access times and counters, the episode references of
``memory_chat_save``, which are uuid4), from a tree rebuilt from ``07c2725`` by ``git show`` (Lot 3 committed, before
any change of Lot 4)::

    PYTHONPATH=<07c2725>/v4/src python -B v4/tests/code_anchors_compat_440.py write-records <scratch dir> <out.json>
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BASE = "07c2725"
NOW = 1.70e9 + 400 * 86400.0          # the fixed query clock of lexical_fixture_410 (policy lex-4.1.0-v1)
TIME_KEYS = ("event_time", "valid_from", "valid_until", "created_at", "last_accessed")
ISOLATING = ("MEMORY_V4_PROJECT", "MEMORY_V4_PROJECT_REGISTRY", "MEMORY_V4_QUALIFICATION")
VOLATILE_RECORD_KEYS = ("created_at", "last_accessed", "access_count", "parent_ids")

ADD_FACTS = {
    "project": "compat",
    "request_id": "compat-add-1",
    "facts": [
        {"text": "The compat billing service runs on the blue cluster.", "item_id": "compat-f1",
         "event_time": "2026-06-01T08:00:00Z", "tags": ["infra"], "keywords": ["billing", "cluster"]},
        {"text": "The compat office is in Lyon.", "item_id": "compat-f2", "event_time": "2026-06-02T09:30:00+02:00",
         "identity": {"subject_id": "compat-office", "predicate": "office_city", "cardinality": "single"},
         "importance": 0.7},
    ],
}
CHAT_SAVE = {
    "project_label": "compat",
    "request_id": "compat-chat-1",
    "event_time": "2026-06-03T10:00:00Z",
    "messages": [{"role": "user", "content": "Where does the compat billing service run?",
                  "keywords": ["billing", "cluster"]}],
    "facts": [{"text": "The compat billing service moved to the green cluster.", "item_id": "compat-f3",
               "event_time": "2026-06-03T10:00:00Z", "entities": ["compat billing service"]}],
}
SEARCH = {"query": "compat billing service cluster", "project": "compat", "top_k": 5}


def canonical(value) -> str:
    """The canonical JSON of the request receipts (``idempotency._json``, ``sqlite_store._json``)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(operation: str, payload: dict) -> str:
    """The formula of ``RequestJournal.execute`` (JSONL) and of ``sqlite_engine.fingerprint`` (SQLite)."""
    return hashlib.sha256(canonical({"operation": operation, "payload": payload}).encode()).hexdigest()


def schema_digest(schema: dict) -> str:
    """Order-preserving: the inputSchema as the catalog serializes it (keys in pydantic's order)."""
    return hashlib.sha256(json.dumps(schema, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def frozen_item():
    """A ``MemoryItem`` with every field set to a fixed value, and no anchor."""
    from memory_os_v4.store import MemoryItem
    return MemoryItem(
        id="frozen-1", kind="fact", text="The frozen compat fact.", role="system", project="compat",
        source="client", doc_ref=None, parent_ids=["ep-1"], created_at=1.7e9, event_time=1.7e9 + 60.0,
        valid_from=1.7e9 + 60.0, valid_until=None, invalidated_by=None, entities=["compat"], tags=["infra"],
        keywords=["frozen", "compat"], facets=[], identity={"subject_id": "s", "predicate": "p", "cardinality": "multi"},
        replaces=[], correction=None, importance=0.5, confidence=1.0, access_count=3, last_accessed=1.7e9 + 120.0,
        hash="0" * 40, deleted=False)


def _utc(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat() if isinstance(value, str) else value


def _normalized(result: dict, store) -> dict:
    from memory_os_v4.corrections import revision
    out = copy.deepcopy(result)
    for holder in (out, out.get("facts") if isinstance(out.get("facts"), dict) else {}):
        if isinstance(holder.get("change_event"), dict):
            holder["change_event"]["event_id"] = "<event_id>"
    for hit in out.get("hits", []):
        if hit["kind"] == "episode":
            hit["id"] = "<episode_id>"          # uuid4: chat_save gives its episodes no caller id
        for key in TIME_KEYS:
            if key in hit:
                hit[key] = _utc(hit[key])
        if "revision" in hit:
            assert hit["revision"] == revision(store.get(hit["id"]), store)
            hit["revision"] = "<revision>"
    return out


def record_values(record: dict) -> dict:
    """A head record with its volatile values replaced by ``"<volatile>"`` (never dropped: the keys stay sealed)."""
    return {key: "<volatile>" if key in VOLATILE_RECORD_KEYS else value for key, value in record.items()}


def reference(scratch, *, with_values: bool = False) -> dict:
    """The references, computed on the tree under test in ``scratch`` (an empty directory); module state restored.
    ``with_values`` adds ``record_values`` (the normalized values of the head records, see ``records_v1.json``)."""
    from memory_os_v4 import Config, MemoryV4, models, retrieval, server
    from memory_os_v4.corrections import revision
    from memory_os_v4.qualification import result_text

    scratch = Path(scratch)
    saved_env = {name: os.environ.pop(name) for name in ISOLATING if name in os.environ}
    saved = (server._engine, server.get_engine, retrieval.time)
    engine = MemoryV4(config=Config.lexical(data_dir=str(scratch / "store")))
    received = []
    execute = engine.execute_request

    def capture(operation, scope, payload, request_id, action, **options):
        received.append({"operation": operation, "scope": scope, "payload": copy.deepcopy(payload)})
        return execute(operation, scope, payload, request_id, action, **options)

    try:
        engine.execute_request = capture
        server._engine, server.get_engine = engine, (lambda **kwargs: engine)
        retrieval.time = SimpleNamespace(time=lambda: NOW)
        outputs = {}
        for name, arguments in (("memory_add_facts", ADD_FACTS), ("memory_chat_save", CHAT_SAVE),
                                ("memory_search", SEARCH)):
            result = getattr(server, "local_call", server.dispatch)(name, copy.deepcopy(arguments))
            assert result.get("ok") is not False, result
            outputs[name] = result_text(_normalized(result, engine.store))
        fingerprints = {}
        for entry in received:
            if entry["operation"] in {"memory_add_facts", "memory_chat_save"}:
                fingerprints[entry["operation"]] = {**entry,
                                                    "fingerprint": fingerprint(entry["operation"], entry["payload"])}
        receipts = dict(engine.store._connection.execute(
            "SELECT request_id, json_extract(record_json, '$.fingerprint') FROM request_receipts"))
        for name, arguments in (("memory_add_facts", ADD_FACTS), ("memory_chat_save", CHAT_SAVE)):
            assert receipts[arguments["request_id"]] == fingerprints[name]["fingerprint"], name
        heads = {item_id: json.loads(record) for item_id, record in engine.store._connection.execute(
            "SELECT i.id, v.record_json FROM items i JOIN item_versions v "
            "ON v.item_id=i.id AND v.revision=i.current_revision ORDER BY i.id") if item_id.startswith("compat-")}
        records = {item_id: sorted(record) for item_id, record in heads.items()}
        item = frozen_item()
        values = {"record_values": {item_id: record_values(record) for item_id, record in heads.items()}}
        return {**(values if with_values else {}),
            "base": BASE,
            "fingerprints": fingerprints,
            "outputs": outputs,
            "records": records,
            "schemas": {name: schema_digest(getattr(models, name).model_json_schema())
                        for name in ("AddFactsIn", "ChatSaveIn", "SearchIn")},
            "item": {"to_dict_keys": list(item.to_dict()), "revision": revision(item)},
        }
    finally:
        server._engine, server.get_engine, retrieval.time = saved
        engine.close()
        os.environ.update(saved_env)


def fixture_bytes(document: dict) -> bytes:
    return (json.dumps(document, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8")


def records_document(scratch) -> dict:
    return {"base": BASE, "records": reference(scratch, with_values=True)["record_values"]}


def main(argv) -> int:
    if len(argv) != 3 or argv[0] not in ("write-compat", "write-records"):
        print("usage: code_anchors_compat_440.py write-compat|write-records <scratch dir> <out.json>", file=sys.stderr)
        return 2
    scratch, out = Path(argv[1]), Path(argv[2])
    scratch.mkdir(parents=True, exist_ok=False)
    data = fixture_bytes(reference(scratch) if argv[0] == "write-compat" else records_document(scratch))
    with open(out, "xb") as stream:
        stream.write(data)
    print(hashlib.sha256(data).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
