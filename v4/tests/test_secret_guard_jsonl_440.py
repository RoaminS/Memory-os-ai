"""4.4.0 (chantier 3, D10): the write guard on the JSONL backend (the default store, constat 2 of the spec).

``RequestJournal.execute`` appends a ``pending`` receipt BEFORE the action: the guard must refuse before
``execute_request`` or a refused call would leave a pending (uncertain) request. Semantic profile with the hash encoder
(faiss): like ``test_request_status_l3``, this module belongs to the semantic suites and is declared in the lexical
``ignore`` list of qualkit (the lexical cells prove the guard with ``test_secret_guard_dispatch_440``).
"""
import hashlib
import json

import pytest

from memory_os_v4 import Config, MemoryV4, secret_guard, server
from memory_os_v4.idempotency import raw_args_sha256

GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    e = MemoryV4(config=Config(data_dir=str(tmp_path / "store"), embed_model="hash", hash_dim=16, store_backend="jsonl"))
    monkeypatch.setattr(server, "_engine", e)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: e)
    yield e
    e.close()


def snapshot(engine):
    files = {p.relative_to(engine.data_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(engine.data_dir.rglob("*")) if p.is_file()}
    return files, [item.to_dict() for item in engine.store.all(include_deleted=True)], dict(engine.requests.records)


@pytest.mark.parametrize("tool,refused_args,corrected,field", [
    ("memory_chat_save", {"messages": [{"role": "user", "content": "Token " + GH}], "summary": "Saved.",
                          "project_label": "p", "request_id": "j1"},
     {"messages": [{"role": "user", "content": "Token rotated."}]}, "messages.0.content"),
    ("memory_block_set", {"name": "project_state", "text": "Deploy with " + GH, "project": "p", "request_id": "j2"},
     {"text": "Deploy with the vault token."}, "text"),
])
def test_a_refusal_leaves_no_pending_receipt_and_the_request_id_stays_usable(engine, tool, refused_args, corrected,
                                                                              field):
    seed = server.local_call("memory_add_facts", {"facts": [{"text": "Seed fact."}], "project": "p", "request_id": "s"})
    assert seed["added"]
    before = snapshot(engine)
    result = server.local_call(tool, refused_args)
    assert result["code"] == "secret_detected" and result["outcome"] == "not_started"
    assert result["findings"] == [{"field": field, "pattern": "github_token"}]
    assert server.local_call("memory_request_status", {"operation": tool, "arguments": refused_args}) == result
    assert snapshot(engine) == before
    # requests.jsonl is byte-identical (above): no pending nor complete record of the refused request_id.
    records = [json.loads(line) for line in (engine.data_dir / "requests.jsonl").read_text().splitlines()]
    assert records and refused_args["request_id"] not in {record["request_id"] for record in records}
    good = {**refused_args, **corrected}
    attested = server.local_call("memory_request_status", {"operation": tool, "arguments": good})
    query = {"request_id": refused_args["request_id"], "scope": attested["scope"], "operation": tool,
             "store_instance_id": attested["store_instance_id"]}
    status = server.local_call("memory_request_status", {**query, "raw_args_sha256": raw_args_sha256(refused_args)})
    assert status["status"] == "not_found"
    done = server.local_call(tool, good)
    assert done.get("ok") is not False
    assert server.local_call("memory_request_status", {**query, "raw_args_sha256": raw_args_sha256(good)})[
        "status"] == "completed"
    assert secret_guard.CATALOG_ID == result["catalog"]
