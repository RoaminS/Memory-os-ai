"""4.4.0 (chantier 3, D10, critique 1.i): ``compensation.secret_like`` = the sealed b4 heuristic OR the catalog.

The catalog only ADDS verdicts: the sealed b4 controls keep theirs, no negative of the catalog gains one, real
identifiers of stored items (hash, revision, audit id, identity) stay clean through ``secret_record``'s ``k=v`` view.
Visible consequences, pinned: a forget ``reason`` holding a catalog secret is redacted in the change journal; the
restoration of a source with a catalog secret in its metadata is ``source_not_restorable``, and with one in its text
the restoring call itself is now ``secret_detected``. Lexical engines (portable, arbitrage T1).
"""
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from memory_os_v4 import Config, MemoryV4, server
from memory_os_v4.compensation import _b4_secret_like, secret_like, secret_record
from memory_os_v4.corrections import revision

FIXTURES = Path(__file__).resolve().parent / "fixtures"
GOOGLE = "AI" + "za" + "Synth3ticTestValue0nly" + "AbCdEfGhIjKlM"   # caught by the catalog, not by the b4 heuristic


def text_of(case):
    return "".join(case["parts"]) if "parts" in case else case["text"]


def iso(seconds_ago):
    return datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc).isoformat()


def test_the_sealed_b4_controls_keep_their_verdicts():
    path = FIXTURES / "integrity_v5" / "secret_like_b4_v1.json"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == path.with_suffix(".sha256").read_text().split()[0]
    for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        assert secret_like(case["text"]) == case["secret_like"] == _b4_secret_like(case["text"]), case["id"]


def test_the_catalog_only_adds_verdicts():
    assert not _b4_secret_like(GOOGLE) and secret_like(GOOGLE)
    for case in json.loads((FIXTURES / "secret_guard" / "catalog_v1.json").read_text(encoding="utf-8"))["cases"]:
        text = text_of(case)
        if case["expect"]:
            assert secret_like(text), case["id"]
        else:
            # No new false positive: on every negative, the verdict is the b4 heuristic's alone.
            assert secret_like(text) == _b4_secret_like(text), case["id"]
        assert secret_like(text) >= _b4_secret_like(text), case["id"]


def test_secret_record_stays_clean_on_real_items_and_corrections(tmp_path, monkeypatch):
    with MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store"))) as m:
        monkeypatch.setattr(server, "_engine", m)
        seeded = server.local_call("memory_add_facts", {"project": "P", "request_id": "seed", "facts": [
            {"item_id": "old", "text": "Service uses port 8000.", "keywords": ["port", "service"],
             "identity": {"subject_id": "service:a", "predicate": "listens_on_port", "cardinality": "single"},
             "event_time": iso(120)}]})
        assert seeded["added"] == ["old"]
        rev = revision(m.store.get("old"), m.store)
        fixed = server.local_call("memory_add_facts", {"project": "P", "request_id": "fix", "reason": "Mistake.",
                                                     "expected_revisions": {"old": rev}, "facts": [
            {"item_id": "new", "text": "Service uses port 9000.", "event_time": iso(60), "replaces": ["old"]}]})
        assert fixed["audits"]
        records = []
        for item in m.store.all(include_deleted=True):
            records.append(item.to_dict())
            records.extend(m.store.raw_history(item.id))
        assert records and not [r for r in records if secret_record(r)]
    assert not secret_record({"hash": "a" * 64, "revision": rev, "audit_id": fixed["audits"][0]["audit_id"],
                              "request_id": "286dfcb0-1111-2222-3333-abcdefabcdef", "etag": "w1:s:" + "b" * 64,
                              "identity": {"subject_id": "service:a", "predicate": "listens_on_port",
                                           "cardinality": "single"}, "token_file": "~/.memory-os-v4/http.token"})


def test_a_forget_reason_with_a_catalog_secret_is_redacted_in_the_change_journal(tmp_path, monkeypatch):
    with MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store"))) as m:
        monkeypatch.setattr(server, "_engine", m)
        item_id = server.local_call("memory_add_facts", {"facts": [{"text": "Synthetic fact."}], "project": "P"})["added"][0]
        forgotten = server.local_call("memory_forget", {"item_id": item_id, "reason": "Leaked " + GOOGLE, "project": "P"})
        assert forgotten["forgotten"] == [item_id]  # memory_forget stays outside the guard (S5)
        events = [json.loads(row[0]) for row in
                  m.store._connection.execute("SELECT record_json FROM change_events ORDER BY sequence")]
        assert events[-1]["operation"] == "memory_forget" and events[-1]["reason"] == "[redacted]"
        assert all(GOOGLE[i:i + 8] not in json.dumps(events) for i in range(len(GOOGLE) - 7))


def _corrected_store(m, old_fact):
    m.add_facts([{"item_id": "old", "event_time": time.time() - 120, **old_fact}], project="P")  # planted by the engine
    rev = revision(m.store.get("old"), m.store)
    fixed = server.local_call("memory_add_facts", {"project": "P", "request_id": "first", "reason": "Mistake.",
                                                 "expected_revisions": {"old": rev}, "facts": [
        {"item_id": "new", "text": "Service uses port 9000.", "event_time": iso(60), "replaces": ["old"]}]})
    return {"audit_id": fixed["audits"][0]["audit_id"], "restore_id": "old", "restore_revision": rev}


def test_restoring_a_source_with_a_catalog_secret_is_refused(tmp_path, monkeypatch):
    with MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "control"))) as m:
        monkeypatch.setattr(server, "_engine", m)
        mark = _corrected_store(m, {"text": "Service uses port 8000.", "keywords": ["deploy"]})
        control = server.local_call("memory_add_facts", {"project": "P", "mode": "preview", "reason": "Restore.",
                                                       "facts": [{"text": "Service uses port 8000.", "compensates": mark,
                                                                  "replaces": ["new"]}]})
        assert control["ok"] is True, control  # the same restoration of a clean source is possible
    with MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "a"))) as m:
        monkeypatch.setattr(server, "_engine", m)
        mark = _corrected_store(m, {"text": "Service uses port 8000.", "keywords": ["deploy " + GOOGLE]})
        assert not _b4_secret_like("deploy " + GOOGLE)  # the b4 heuristic alone would have restored it
        before = m.store._connection.execute("SELECT count(*) FROM item_versions").fetchone()[0]
        result = server.local_call("memory_add_facts", {"project": "P", "mode": "preview", "reason": "Restore.", "facts": [
            {"text": "Service uses port 8000.", "compensates": mark, "replaces": ["new"]}]})
        assert result["ok"] is False and result["code"] == "source_not_restorable"
        assert m.store._connection.execute("SELECT count(*) FROM item_versions").fetchone()[0] == before
    with MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "b"))) as m:
        monkeypatch.setattr(server, "_engine", m)
        text = "Service key " + GOOGLE + "."
        mark = _corrected_store(m, {"text": text})
        # The restoring call must repeat the source text: the guard refuses it before compensation is consulted
        # (critique 1.i: secret_detected where 4.3.1 answered source_not_restorable).
        result = server.local_call("memory_add_facts", {"project": "P", "mode": "preview", "reason": "Restore.", "facts": [
            {"text": text, "compensates": mark, "replaces": ["new"]}]})
        assert result["code"] == "secret_detected"
        assert result["findings"] == [{"field": "facts.0.text", "pattern": "google_api_key"}]
