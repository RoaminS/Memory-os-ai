"""4.4.0 (chantier 3, D10, arbitrages S2, S5): the write guard in the selfcheck and on the JSONL backend.

- ``--selfcheck`` stays green: it ingests ``v4/docs/ARCHITECTURE.md`` through the two-pass ingestion, migrates the
  default v3 log of HOME, and shows the guard refusing a synthetic credential (row ``secret_guard``). A v3 log of HOME
  that holds a credential is the guard at work (``ok (secret_detected)``), any other failure is still a failure;
- on the JSONL backend (the default store), ``RequestJournal.execute`` appends a ``pending`` receipt BEFORE the
  action: a refused ``memory_ingest`` or ``memory_migrate_v3`` (their files scanned before ``execute_request``)
  leaves no pending receipt, and its ``request_id`` stays usable.
Semantic profile with the hash encoder (faiss), as ``test_server_handlers``' selfcheck and ``test_request_status_l3``:
this module belongs to the semantic suites and is declared in the lexical ``ignore`` list of qualkit (the lexical
cells, Windows included, prove the same guard with ``test_secret_guard_ingest_440``).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

import pytest

from memory_os_v4 import Config, MemoryV4, server
from memory_os_v4.idempotency import raw_args_sha256

GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"


def selfcheck(capsys, monkeypatch):
    monkeypatch.setattr(server, "_engine", None)
    rc = server._selfcheck()
    out = capsys.readouterr().out
    rows = dict(re.findall(r"^  (memory_\w+|secret_guard)\s+(.+)$", out, flags=re.M))
    return rc, out, rows


def v3_log(home: Path, text: str) -> Path:
    log = home / ".memory-os-ai" / "_conversation_log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(text, encoding="utf-8")
    return log


def test_the_selfcheck_passes_ingests_its_architecture_doc_and_shows_the_guard(capsys, monkeypatch):
    rc, out, rows = selfcheck(capsys, monkeypatch)
    assert rc == 0 and "RESULT: PASS" in out, out
    assert rows["memory_ingest"] == "ok" and rows["memory_migrate_v3"] == "ok", rows
    assert rows["secret_guard"] == "ok (secret_detected)", rows
    assert GH[:8] not in out


def test_a_v3_log_of_home_with_a_credential_is_the_guard_at_work_not_a_failure(capsys, monkeypatch):
    home = Path(os.environ["HOME"])
    record = {"timestamp": "2026-01-01T00:00:00+00:00", "project": "p", "summary": "S.",
              "messages": [{"role": "user", "content": "Token " + GH}]}
    v3_log(home, json.dumps(record) + "\n")
    rc, out, rows = selfcheck(capsys, monkeypatch)
    assert rc == 0 and rows["memory_migrate_v3"] == "ok (secret_detected)", out
    for i in range(len(GH) - 7):
        assert GH[i:i + 8] not in out
    # Any other refusal of the same tool is still a failure of the selfcheck.
    log = home / ".memory-os-ai" / "_conversation_log.jsonl"
    log.unlink()
    log.mkdir()
    rc, out, rows = selfcheck(capsys, monkeypatch)
    assert rc == 1 and rows["memory_migrate_v3"].startswith("error: ") and "RESULT: FAIL" in out, out


@pytest.fixture
def engine(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(server.Path, "home", classmethod(lambda cls: home))
    e = MemoryV4(config=Config(data_dir=str(tmp_path / "store"), embed_model="hash", hash_dim=16, store_backend="jsonl"))
    monkeypatch.setattr(server, "_engine", e)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: e)
    yield e, home
    e.close()


def snapshot(engine):
    files = {p.relative_to(engine.data_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(engine.data_dir.rglob("*")) if p.is_file()}
    return files, [item.to_dict() for item in engine.store.all(include_deleted=True)], dict(engine.requests.records)


def ingest_case(home):
    docs = home / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("Clean alpha document.\n", encoding="utf-8")
    (docs / "b.txt").write_text("Line one.\nDeploy with " + GH + "\n", encoding="utf-8")
    finding = {"field": "files.1", "pattern": "github_token", "file": "b.txt", "line": 2}
    return ("memory_ingest", {"path": str(docs), "project": "p", "request_id": "j-ingest"}, finding,
            lambda: (docs / "b.txt").write_text("Line one.\nDeploy with <TOKEN>\n", encoding="utf-8"))


def migrate_case(home):
    log = home / "old" / "_conversation_log.jsonl"
    log.parent.mkdir()

    def lines(content):
        return json.dumps({"timestamp": "2026-01-01T00:00:00+00:00", "project": "p", "summary": "S.",
                           "messages": [{"role": "user", "content": content}]}) + "\n"
    log.write_text(lines("Clean.") + lines("Deploy with " + GH), encoding="utf-8")
    finding = {"field": "files.0", "pattern": "github_token", "file": "_conversation_log.jsonl", "line": 2}
    return ("memory_migrate_v3", {"log_path": str(log), "request_id": "j-migrate"}, finding,
            lambda: log.write_text(lines("Clean.") + lines("Deploy with <TOKEN>"), encoding="utf-8"))


@pytest.mark.parametrize("case", [ingest_case, migrate_case], ids=["ingest", "migrate_v3"])
def test_on_jsonl_a_refused_read_leaves_no_pending_receipt_and_the_request_id_stays_usable(engine, case):
    engine, home = engine
    seed = server.dispatch("memory_add_facts", {"facts": [{"text": "Seed fact."}], "project": "p", "request_id": "s"})
    assert seed["added"]
    tool, args, finding, clean = case(home)
    before = snapshot(engine)
    result = server.dispatch(tool, args)
    assert result["code"] == "secret_detected" and result["findings"] == [finding]
    assert server.dispatch("memory_request_status", {"operation": tool, "arguments": args}) == result
    assert snapshot(engine) == before
    records = [json.loads(line) for line in (engine.data_dir / "requests.jsonl").read_text().splitlines()]
    assert records and args["request_id"] not in {record["request_id"] for record in records}
    clean()
    attested = server.dispatch("memory_request_status", {"operation": tool, "arguments": args})
    query = {"request_id": args["request_id"], "scope": attested["scope"], "operation": tool,
             "store_instance_id": attested["store_instance_id"], "raw_args_sha256": raw_args_sha256(args)}
    assert server.dispatch("memory_request_status", query)["status"] == "not_found"
    done = server.dispatch(tool, args)                                      # the same request_id, cleaned files
    assert done.get("ok") is not False, done
    assert server.dispatch("memory_request_status", query)["status"] == "completed"
