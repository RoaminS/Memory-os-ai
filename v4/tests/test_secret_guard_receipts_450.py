"""4.5.0, Lot 1: the receipts of 4.4.x after ``secret-guard-v2``.

A request completed by 4.4.x replays as before (same fingerprint, same answer, nothing written), with ONE declared
exception: a call whose arguments the new catalog refuses. It is refused, not replayed; its receipt stays readable by
``memory_request_status``. ``secret-guard-v1`` stands for the server of 4.4.x: the fingerprints did not change.
SQLite here; the same tests on JSONL are in ``test_empty_validity_window_jsonl_450``.
"""
import json

import pytest

from memory_os_v4 import Config, MemoryV4, secret_guard, server
from memory_os_v4.idempotency import raw_args_sha256

VALUE = "Synth3tic" + "Value0nly"
BYPASSES = {"nested": "The callback is secret=/cb?token=" + VALUE, "url": "See https://h.invalid/?next=%2Fcb%3Ftoken%3D" + VALUE}


@pytest.fixture
def backend():
    return "sqlite_s1"


@pytest.fixture
def engine(backend, tmp_path, monkeypatch):
    root = str(tmp_path / "store")
    e = MemoryV4(config=Config.lexical(data_dir=root) if backend == "sqlite_s1" else
                 Config(data_dir=root, embed_model="hash", hash_dim=16, store_backend="jsonl"))
    monkeypatch.setattr(server, "_engine", e)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: e)
    yield e
    e.close()


def accepted_by_4_4(monkeypatch, tool, args):
    """The rules of v1 on the text as it is (the views of 4.4.x, for texts without NULs)."""
    with monkeypatch.context() as old:
        old.setattr(secret_guard, "_views", lambda text: iter([(text, ())]))
        old.setattr(secret_guard, "DEFAULT", secret_guard.Guard(secret_guard.RULES_V1, catalog=secret_guard.CATALOG_V1_ID))
        result = server.local_call(tool, args)
    assert result.get("ok") is not False, result
    return result


def test_a_clean_request_of_4_4_replays_unchanged(engine, monkeypatch):
    calls = [("memory_add_facts", {"facts": [{"text": "The token=<TOKEN> template is documented.",
                                              "event_time": "2026-03-01", "valid_until": "2026-04-01"}],
                                   "project": "p", "request_id": "f"}),
             ("memory_chat_save", {"messages": [{"role": "user", "content": "max_tokens=3000 and 100%25"}],
                                   "summary": "Set max_tokens.", "project_label": "p", "request_id": "c"}),
             ("memory_block_set", {"name": "project_state", "text": "secret=/run/secrets/t1", "project": "p",
                                   "request_id": "b"})]
    first = [accepted_by_4_4(monkeypatch, tool, args) for tool, args in calls]
    before = [item.to_dict() for item in engine.store.all(True)], len(engine.requests.records)
    assert [server.local_call(tool, args) for tool, args in calls] == first
    assert ([item.to_dict() for item in engine.store.all(True)], len(engine.requests.records)) == before


@pytest.mark.parametrize("name", sorted(BYPASSES))
def test_the_declared_exception_a_request_that_v2_refuses_is_not_replayed(engine, monkeypatch, name):
    args = {"facts": [{"text": BYPASSES[name]}], "project": "p", "request_id": "old"}
    first = accepted_by_4_4(monkeypatch, "memory_add_facts", args)
    before = [item.to_dict() for item in engine.store.all(True)], len(engine.requests.records)
    refused = server.local_call("memory_add_facts", args)
    assert (refused["code"], refused["catalog"], refused["outcome"]) == ("secret_detected", "secret-guard-v2", "not_started")
    assert refused["findings"] == [{"field": "facts.0.text", "pattern": "credential_assignment"}]
    assert VALUE not in json.dumps(refused)
    assert ([item.to_dict() for item in engine.store.all(True)], len(engine.requests.records)) == before
    clean = server.local_call("memory_request_status", {"operation": "memory_add_facts",
                                                      "arguments": {**args, "facts": [{"text": "Clean."}]}})
    status = server.local_call("memory_request_status", {
        "request_id": "old", "operation": "memory_add_facts", "scope": clean["scope"],
        "store_instance_id": clean["store_instance_id"], "raw_args_sha256": raw_args_sha256(args)})
    assert status["status"] == "completed" and status["result"] == first
