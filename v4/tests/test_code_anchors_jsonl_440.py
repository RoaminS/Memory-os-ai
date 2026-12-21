"""4.4.0, Lot 4 (``code_anchors``, K2, K3): the anchors on the JSONL backend (the default store outside the lexical
profile), through the server's dispatch.

Semantic profile with the hash encoder (faiss): like ``test_secret_guard_jsonl_440``, this module belongs to the
semantic suites and is declared in the lexical ``ignore`` list of qualkit (the lexical cells prove the anchors with
``test_code_anchors_440``, which also pins the JSONL ``Store`` without an engine). Every line of ``items.jsonl``
written for an anchored item carries its anchors (forget, supersession, access flush), they survive a restart, and
``memory_list_items`` / ``memory_search`` render them; the request journal replays or refuses by the canonical
payload; a secret in an anchor leaves no pending receipt. Times carry an offset (the TZ gate).

Lot 4 correction (review compat-donnees): the S4 historical recovery (``sqlite_recovery.prepare_recovery``, SQLite
with the hash encoder, as ``s4/test_recovery``) keeps the anchors of every version of the restored copy.
"""
import copy
import json

import pytest

from memory_os_v4 import Config, MemoryV4, server

GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"
ANCHORS = [{"path": "src/billing/service.py", "symbol": "Billing.run", "line": 42, "commit": "0123abcd"},
           {"path": "docs/BILLING.md"}]
OTHER = [{"path": "src/billing/other.py"}]


@pytest.fixture
def served(tmp_path, monkeypatch):
    opened = []

    def open_engine():
        engine = MemoryV4(config=Config(data_dir=str(tmp_path / "store"), embed_model="hash", hash_dim=16,
                                        store_backend="jsonl"))
        opened.append(engine)
        monkeypatch.setattr(server, "_engine", engine)
        monkeypatch.setattr(server, "get_engine", lambda **kwargs: engine)
        return engine

    for name in ("MEMORY_V4_PROJECT", "MEMORY_V4_PROJECT_REGISTRY"):
        monkeypatch.delenv(name, raising=False)
    yield open_engine
    for engine in opened:
        engine.close()


def ok(name, **arguments):
    result = server.local_call(name, arguments)
    assert result.get("ok") is not False, result
    return result


def fact(text, item_id, when="2026-01-10T08:00:00Z", **extra):
    return {"text": text, "item_id": item_id, "event_time": when, **extra}


def lines(engine, item_id=None):
    records = [json.loads(line) for line in (engine.data_dir / "items.jsonl").read_text(encoding="utf-8").splitlines()]
    return [record for record in records if item_id is None or record["id"] == item_id]


def test_every_jsonl_rewrite_keeps_the_anchors_and_a_restart_reads_them(served):
    engine = served()
    ok("memory_add_facts", project="P", facts=[
        fact("Billing runs nightly on the blue cluster.", "a1", code_anchors=ANCHORS),
        fact("Billing office is in Lyon.", "a-old", code_anchors=OTHER),
        fact("Billing reports go to finance.", "p1")])
    ok("memory_chat_save", project_label="P", event_time="2026-01-11T08:00:00Z",
       messages=[{"role": "user", "content": "Where is billing?"}],
       facts=[fact("Billing alerts page the on-call engineer.", "a2", "2026-01-11T08:00:00Z", code_anchors=OTHER)])
    hits = {hit["id"]: hit for hit in ok("memory_search", query="billing cluster office alerts", project="P")["hits"]}
    assert hits["a1"]["code_anchors"] == ANCHORS and "code_anchors" not in hits["p1"]
    ok("memory_forget", project="P", item_id="a2", reason="cleanup")
    ok("memory_add_facts", project="P", facts=[fact("Billing office moved to Nice.", "a-new", "2026-02-10T08:00:00Z",
                                                    replaces=["a-old"])])
    assert all(record["code_anchors"] == ANCHORS for record in lines(engine, "a1"))
    for item_id, anchors in (("a-old", OTHER), ("a2", OTHER)):
        history = lines(engine, item_id)
        assert len(history) >= 2 and all(record["code_anchors"] == anchors for record in history), item_id
    assert lines(engine, "a-old")[-1]["invalidated_by"] == "a-new" and lines(engine, "a2")[-1]["deleted"] is True
    assert all("code_anchors" not in record for record in lines(engine) if record["id"] not in {"a1", "a-old", "a2"})
    assert engine.store.check_integrity()
    engine.close()
    engine = served()
    assert [engine.store.get(i).code_anchors for i in ("a1", "a-old", "a2", "p1")] == [ANCHORS, OTHER, OTHER, []]
    listed = {item["id"]: item.get("code_anchors") for item in ok("memory_list_items", project="P")["items"]}
    assert listed == {"a1": ANCHORS, "a-old": OTHER, "a-new": None, "p1": None}
    assert engine.store.check_integrity()


def test_the_journal_replays_the_same_anchors_and_refuses_other_ones(served):
    engine = served()
    arguments = {"project": "P", "request_id": "r1", "facts": [fact("Replayed statement.", "r1", code_anchors=ANCHORS)]}
    first = ok("memory_add_facts", **copy.deepcopy(arguments))
    assert server.local_call("memory_add_facts", copy.deepcopy(arguments)) == first
    changed = copy.deepcopy(arguments)
    changed["facts"][0]["code_anchors"] = OTHER
    assert "different operation or payload" in server.local_call("memory_add_facts", changed)["error"]
    plain = {"project_label": "P", "request_id": "r2", "messages": [{"role": "user", "content": "Plain."}],
             "facts": [fact("Plain replayed statement.", "r2")]}
    done = ok("memory_chat_save", **copy.deepcopy(plain))
    empty = copy.deepcopy(plain)
    empty["facts"][0]["code_anchors"] = []
    assert server.local_call("memory_chat_save", empty) == done                      # [] is absent
    assert engine.store.get("r1").code_anchors == ANCHORS and engine.store.get("r2").code_anchors == []
    assert len(lines(engine, "r1")) == 1


def test_a_secret_in_an_anchor_leaves_no_pending_receipt(served):
    engine = served()
    ok("memory_add_facts", project="P", request_id="seed", facts=[fact("Seed.", "seed")])
    before = ((engine.data_dir / "items.jsonl").read_bytes(), (engine.data_dir / "requests.jsonl").read_bytes())
    arguments = {"project": "P", "request_id": "s1",
                 "facts": [fact("Clean statement.", "s1", code_anchors=[{"path": "src/" + GH + ".py"}])]}
    result = server.local_call("memory_add_facts", arguments)
    assert result["code"] == "secret_detected" and result["outcome"] == "not_started"
    assert result["findings"] == [{"field": "facts.0.code_anchors.0.path", "pattern": "github_token"}]
    assert ((engine.data_dir / "items.jsonl").read_bytes(), (engine.data_dir / "requests.jsonl").read_bytes()) == before
    assert GH not in json.dumps(result)


def test_the_s4_historical_recovery_keeps_the_anchors_of_every_version(tmp_path):
    from memory_os_v4.ops import sqlite_backup as s4
    from memory_os_v4.ops import sqlite_recovery as recovery

    kept = [{"path": "src/keep.py", "line": 3}]
    erased = [{"path": "src/erase.py", "symbol": "Erase.run", "commit": "abcdef0"}]
    config = {"store_backend": "sqlite_s1", "embed_model": "hash", "hash_dim": 16}
    source = MemoryV4(config=Config(data_dir=str(tmp_path / "source"), **config))
    try:
        source.add_facts([{"text": "Synthetic kept fact.", "item_id": "keep", "code_anchors": kept},
                          {"text": "Synthetic erased fact.", "item_id": "erase", "code_anchors": erased},
                          {"text": "Synthetic plain fact.", "item_id": "plain"}], project="p")
        target = tmp_path / "restored"
        target.mkdir()
        manifest = {"logical_inventory": s4.snapshot(source.store.db_path, target / s4.DB)}
        source.forget("erase", project="p")                       # after the snapshot: replayed on the copy
        result = recovery.prepare_recovery(target / s4.DB, source.store.db_path, manifest)
        assert [(entry["item_id"], entry["outcome"]) for entry in result["forgets_replayed"]] == [("erase", "deleted")]
    finally:
        source.close()
    with MemoryV4(config=Config(data_dir=str(target), write_mode="read_only", **config)) as engine:
        def stored(item_id):
            return [json.loads(row[0]).get("code_anchors", "<absent>") for row in engine.store._connection.execute(
                "SELECT record_json FROM item_versions WHERE item_id=? ORDER BY revision", (item_id,))]

        assert stored("keep") == [kept] and stored("erase") == [erased, erased] and stored("plain") == ["<absent>"]
        assert engine.store.get("erase").deleted and engine.store.get("keep").code_anchors == kept
        assert engine.store.check_integrity()
