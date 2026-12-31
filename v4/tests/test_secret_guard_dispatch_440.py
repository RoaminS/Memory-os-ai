"""4.4.0 (chantier 3, D10, arbitrages S2, S3, S5, S6): THE secret guard call of ``server._dispatch``.

Every guarded write tool (and ``memory_migrate_v3``, S5) is refused with ``secret_detected`` before any write: no
item, block, task, receipt (pending or complete) or change event; the relay's preflight of the same call gets the same
verdict; reads and the unguarded mutations are untouched. Lexical engines (``Config.lexical``, SQLite, no encoder) so
that the lexical cells, Windows included, prove the guard (arbitrage T1); the cold-server cases open no store at all.
Every credential-shaped value is built by concatenation at run time.
"""
import inspect
import json
import logging
from pathlib import Path

import pytest

from memory_os_v4 import Config, MemoryV4, __version__, models, secret_guard, server
from memory_os_v4.idempotency import raw_args_sha256

GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"          # 36 characters: fits task_id (<= 36)
AWS_ID = "AK" + "IA" + "SYNTH3TIC" + "TEST0NL"
URL = "https://synthetic:" + "Synth3tic" + "@example.invalid/x"
GENERIC = "password: " + "Synth3tic!"
PEM = ("-----BEGIN PRIV" + "ATE KEY-----\n" + "MIIEvQIBADANBgkqhkiG" + "9w0BAQEFAASCBKcwggSj\n"
       + "-----END PRIVATE KEY-----")
ETAG = "w1:store:" + "a" * 64
TABLES = ("items", "item_versions", "block_versions", "task_versions", "request_receipts", "change_events")


@pytest.fixture
def engine(tmp_path, monkeypatch):
    e = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store"), work_state=True))
    monkeypatch.setattr(server, "_engine", e)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: e)
    yield e
    e.close()


def state(engine):
    counts = {table: engine.store._connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
              for table in TABLES}
    return counts, sorted(item.id for item in engine.store.all(include_deleted=True)), dict(engine.requests.records)


def files(root: Path):
    # Size and modification time (no byte read of an open SQLite file: portable to Windows).
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


def refused(findings, truncated=False):
    return {"ok": False, "code": "secret_detected", "outcome": "not_started", "retryable": False,
            "catalog": "secret-guard-v2", "findings": findings, "findings_truncated": truncated,
            "error": secret_guard._MESSAGES["secret_detected"]}


def preflight(operation, arguments):
    return server.local_call("memory_request_status", {"operation": operation, "arguments": arguments})


BASE = {
    "memory_chat_save": {"messages": [{"role": "user", "content": "Clean message."}], "project_label": "p"},
    "memory_add_facts": {"facts": [{"text": "Clean fact."}], "project": "p"},
    "memory_block_set": {"name": "project_state", "text": "Clean.", "project": "p"},
    "memory_block_compare_and_set": {"project": "p", "scope": "project", "name": "project_state",
                                     "expected_etag": None, "text": "Clean.", "reason": "Init."},
    "memory_task_create": {"project": "p", "title": "Clean task."},
    "memory_task_update": {"project": "p", "task_id": "t1", "expected_etag": ETAG, "patch": {"title": "Clean."},
                           "reason": "Because."},
    "memory_ingest": {"path": "docs", "project": "p"},
    "memory_migrate_v3": {"log_path": "old/_conversation_log.jsonl"},
}

CASES = [
    # chat_save
    ("memory_chat_save", "messages.0.content", "github_token", {"messages": [{"role": "user", "content": GH}]}),
    ("memory_chat_save", "messages.0.keywords.0", "github_token",
     {"messages": [{"role": "user", "content": "Clean.", "keywords": [GH]}]}),
    ("memory_chat_save", "messages.0.facets.0.object", "aws_access_key_id",
     {"messages": [{"role": "user", "content": "Clean.", "facets": [{"subject": "s", "predicate": "other",
                                                                     "object": AWS_ID}]}]}),
    ("memory_chat_save", "summary", "credential_assignment", {"summary": "Saved. " + GENERIC}),
    ("memory_chat_save", "project_label", "github_token", {"project_label": GH}),
    ("memory_chat_save", "facts.0.text", "pem_private_key", {"facts": [{"text": PEM}]}),
    ("memory_chat_save", "facts.0.entities.0", "github_token", {"facts": [{"text": "Clean.", "entities": [GH]}]}),
    ("memory_chat_save", "facts.0.keywords.0", "github_token", {"facts": [{"text": "Clean.", "keywords": [GH]}]}),
    ("memory_chat_save", "facts.0.tags.0", "github_token", {"facts": [{"text": "Clean.", "tags": [GH]}]}),
    ("memory_chat_save", "facts.0.item_id", "github_token", {"facts": [{"text": "Clean.", "item_id": GH}]}),
    ("memory_chat_save", "facts.0.identity.subject_id", "github_token",
     {"facts": [{"text": "Clean.", "identity": {"subject_id": GH, "predicate": "lives_in",
                                                "cardinality": "multi"}}]}),
    ("memory_chat_save", "facts.1.facets.0.object", "url_credentials",
     {"facts": [{"text": "Clean."}, {"text": "Clean.", "facets": [{"subject": "s", "predicate": "other",
                                                                   "object": URL}]}]}),
    ("memory_chat_save", "facts.0.replaces.0", "github_token", {"facts": [{"text": "Clean.", "replaces": [GH]}]}),
    ("memory_chat_save", "reason", "credential_assignment", {"reason": GENERIC}),
    ("memory_chat_save", "expected_revisions.<key>", "github_token", {"expected_revisions": {GH: "b" * 64}}),
    ("memory_chat_save", "confirmed_impacts.0", "github_token", {"confirmed_impacts": [GH]}),
    ("memory_chat_save", "client_provenance.client_id", "github_token", {"client_provenance": {"client_id": GH}}),
    ("memory_chat_save", "client_provenance.client_version", "aws_access_key_id",
     {"client_provenance": {"client_id": "codex", "client_version": AWS_ID}}),
    ("memory_chat_save", "request_id", "github_token", {"request_id": GH}),
    # add_facts
    ("memory_add_facts", "facts.0.text", "url_credentials", {"facts": [{"text": "See " + URL}]}),
    ("memory_add_facts", "facts.0.compensates.restore_id", "github_token",
     {"facts": [{"text": "Clean.", "compensates": {"audit_id": "c" * 64, "restore_id": GH,
                                                   "restore_revision": "d" * 64}}]}),
    ("memory_add_facts", "parent_ids.0", "github_token", {"parent_ids": [GH]}),
    ("memory_add_facts", "project", "github_token", {"project": GH}),
    # block_set
    ("memory_block_set", "text", "pem_private_key", {"text": PEM}),
    ("memory_block_set", "name", "github_token", {"name": GH}),
    ("memory_block_set", "project", "aws_access_key_id", {"project": AWS_ID}),
    # block compare-and-set
    ("memory_block_compare_and_set", "text", "credential_assignment", {"text": GENERIC}),
    ("memory_block_compare_and_set", "reason", "github_token", {"reason": "Rotated " + GH}),
    ("memory_block_compare_and_set", "name", "github_token", {"name": GH}),
    ("memory_block_compare_and_set", "expected_etag", "github_token", {"expected_etag": GH}),
    ("memory_block_compare_and_set", "evidence.0.ref", "url_credentials",
     {"evidence": [{"type": "artifact", "ref": URL}]}),
    ("memory_block_compare_and_set", "evidence.0.note", "github_token",
     {"evidence": [{"type": "decision", "ref": "d1", "note": GH}]}),
    ("memory_block_compare_and_set", "client_provenance.actor_label", "github_token",
     {"client_provenance": {"actor_label": GH}}),
    # task_create
    ("memory_task_create", "title", "github_token", {"title": "Rotate " + GH}),
    ("memory_task_create", "next_action", "credential_assignment", {"next_action": "Use " + GENERIC}),
    ("memory_task_create", "task_id", "github_token", {"task_id": GH}),
    ("memory_task_create", "owner.actor_label", "github_token", {"owner": {"actor_label": GH}}),
    ("memory_task_create", "context_id", "aws_access_key_id", {"context_id": AWS_ID}),
    ("memory_task_create", "evidence.0.ref", "url_credentials", {"evidence": [{"type": "artifact", "ref": URL}]}),
    ("memory_task_create", "evidence.0.note", "github_token",
     {"evidence": [{"type": "item", "ref": "i1", "note": GH}]}),
    ("memory_task_create", "client_provenance.actor_label", "github_token",
     {"client_provenance": {"client_id": "codex", "actor_label": GH}}),
    # task_update
    ("memory_task_update", "patch.title", "github_token", {"patch": {"title": GH}}),
    ("memory_task_update", "patch.next_action", "credential_assignment", {"patch": {"next_action": GENERIC}}),
    ("memory_task_update", "patch.blocked_reason", "github_token",
     {"patch": {"status": "blocked", "blocked_reason": "Needs " + GH}}),
    ("memory_task_update", "patch.resolution", "url_credentials", {"patch": {"status": "done", "resolution": URL}}),
    ("memory_task_update", "patch.owner.actor_label", "github_token", {"patch": {"owner": {"actor_label": GH}}}),
    ("memory_task_update", "reason", "github_token", {"reason": "Because " + GH}),
    ("memory_task_update", "evidence.0.ref", "url_credentials", {"evidence": [{"type": "artifact", "ref": URL}]}),
    ("memory_task_update", "expected_etag", "github_token", {"expected_etag": GH}),
    # ingest (its arguments; the content of the files is scanned by the two-pass ingestion)
    ("memory_ingest", "path", "github_token", {"path": "notes/" + GH}),
    ("memory_ingest", "extensions.0", "github_token", {"extensions": ["." + GH]}),
    ("memory_ingest", "project", "github_token", {"project": GH}),
    # migrate_v3 (S5: guarded; its arguments here)
    ("memory_migrate_v3", "log_path", "github_token", {"log_path": "old/" + GH + ".jsonl"}),
    ("memory_migrate_v3", "client_provenance.client_id", "github_token", {"client_provenance": {"client_id": GH}}),
]


def args_of(tool, extra, index):
    args = {**BASE[tool], **extra}
    if "request_id" not in extra:
        args["request_id"] = f"secret-{index}"
    return args


@pytest.mark.parametrize("tool,field,pattern,extra", CASES, ids=[f"{c[0]}:{c[1]}" for c in CASES])
def test_each_guarded_field_is_refused_before_any_write_and_the_preflight_agrees(engine, tool, field, pattern, extra):
    args = args_of(tool, extra, CASES.index((tool, field, pattern, extra)))
    server.TOOL_MODELS[tool](**args)  # the arguments are VALID: only the guard refuses them
    before, disk = state(engine), files(engine.data_dir)
    result = server.local_call(tool, args)
    assert result == refused([{"field": field, "pattern": pattern}])
    assert files(engine.data_dir) == disk
    checked = preflight(tool, args)
    assert checked == result
    assert files(engine.data_dir) == disk and state(engine) == before


def test_guarded_operations_and_unguarded_mutations_partition_every_mutation():
    from memory_os_v4.ops.durable_relay import MUTATIONS
    mutations = {name for name, cls in server.TOOL_MODELS.items() if issubclass(cls, models.MutationIn)}
    assert not secret_guard.GUARDED_OPERATIONS & secret_guard.UNGUARDED_MUTATIONS
    assert secret_guard.GUARDED_OPERATIONS | secret_guard.UNGUARDED_MUTATIONS == mutations == MUTATIONS
    assert set(BASE) == secret_guard.GUARDED_OPERATIONS
    assert secret_guard.UNGUARDED_MUTATIONS == {"memory_forget", "memory_consolidate", "memory_compact"}


def test_the_guard_is_called_once_in_dispatch_before_the_engine_the_handlers_and_execute_request():
    source = Path(server.__file__).read_text(encoding="utf-8")
    assert source.count("secret_guard.check(") == 1
    dispatch = inspect.getsource(server._dispatch)
    at = dispatch.index("secret_guard.check(")
    for later in ("get_engine(", "handler(engine, parsed)", "engine.execute_request(", "parsed.mode == 'preview'",
                  'if name == "memory_request_status":'):
        assert at < dispatch.index(later), later
    for earlier in ("WritePolicy(", "MaintenancePolicy(", "'backend_unsupported'"):
        assert dispatch.index(earlier) < at, earlier


def test_a_refused_request_id_has_no_receipt_and_stays_usable(engine):
    refused_args = {"name": "project_state", "text": PEM, "project": "p", "request_id": "r1"}
    corrected = {**refused_args, "text": "Rotated; the key lives in the vault."}
    assert server.local_call("memory_block_set", refused_args)["code"] == "secret_detected"
    attested = preflight("memory_block_set", corrected)
    query = {"request_id": "r1", "scope": attested["scope"], "operation": "memory_block_set",
             "store_instance_id": attested["store_instance_id"]}
    status = server.local_call("memory_request_status", {**query, "raw_args_sha256": raw_args_sha256(refused_args)})
    assert status["status"] == "not_found" and status["replay_permitted"] is False
    result = server.local_call("memory_block_set", corrected)
    assert result.get("ok") is not False and result["name"] == "project_state"
    done = server.local_call("memory_request_status", {**query, "raw_args_sha256": raw_args_sha256(corrected)})
    assert done["status"] == "completed" and done["result"] == result
    assert engine.blocks.get("project_state", project="p", scope="project") == corrected["text"]


def test_the_refusal_comes_before_execute_request_the_preview_and_the_engine(engine, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("execute_request must not be reached")

    monkeypatch.setattr(MemoryV4, "execute_request", boom)
    expected = refused([{"field": "messages.0.content", "pattern": "github_token"}])
    assert server.local_call("memory_chat_save", {"messages": [{"role": "user", "content": GH}]}) == expected
    for tool, args, field in (
            ("memory_chat_save", {"messages": [{"role": "user", "content": "Clean."}], "mode": "preview",
                                  "facts": [{"text": GH}]}, "facts.0.text"),
            ("memory_add_facts", {"facts": [{"text": GH}], "mode": "preview", "project": "p"}, "facts.0.text")):
        assert server.local_call(tool, args) == refused([{"field": field, "pattern": "github_token"}])


def test_a_cold_server_refuses_without_opening_any_store(tmp_path, monkeypatch):
    cold = tmp_path / "cold-store"
    monkeypatch.setenv("MEMORY_V4_DIR", str(cold))
    monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", "jsonl")
    monkeypatch.setattr(server, "_engine", None)

    def no_engine(**kwargs):
        raise AssertionError("no engine may be created for a refused call")

    monkeypatch.setattr(server, "get_engine", no_engine)
    args = {"messages": [{"role": "user", "content": GH}], "request_id": "cold-1"}
    expected = refused([{"field": "messages.0.content", "pattern": "github_token"}])
    assert server.local_call("memory_chat_save", args) == expected
    assert preflight("memory_chat_save", args) == expected
    assert server.local_call("memory_migrate_v3", {"log_path": GH}) == refused([{"field": "log_path",
                                                                               "pattern": "github_token"}])
    assert server._engine is None and not cold.exists()


def test_the_cheap_refusals_of_a_cold_server_come_first(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_V4_DIR", str(tmp_path / "cold-store"))
    monkeypatch.setattr(server, "_engine", None)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: (_ for _ in ()).throw(AssertionError("no engine")))
    monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", "jsonl")
    task = {"project": "p", "request_id": "t", "title": GH}
    assert server.local_call("memory_task_create", task)["code"] == "backend_unsupported"
    monkeypatch.setenv("MEMORY_V4_WRITE_MODE", "read_only")
    args = {"messages": [{"role": "user", "content": GH}]}
    assert server.local_call("memory_chat_save", args)["code"] == "maintenance_window"
    assert preflight("memory_chat_save", args)["code"] == "maintenance_window"
    assert not (tmp_path / "cold-store").exists()


def test_the_preflight_scans_only_what_the_direct_call_would_scan(engine):
    clean = {"name": "project_state", "text": "Clean.", "project": "p"}
    attested = preflight("memory_block_set", clean)
    assert attested["ok"] is True and attested["contract"] == "l3-v2"
    assert set(attested) == {"ok", "contract", "store_instance_id", "replay_permitted", "status", "scope",
                             "operation", "raw_args_sha256"}
    invalid = preflight("memory_block_set", {"text": GH, "unexpected": GH})
    assert invalid["code"] == "invalid_arguments" and GH not in json.dumps(invalid)
    status = server.local_call("memory_request_status", {"request_id": "x", "operation": "memory_block_set",
                                                       "arguments": {"name": "n", "text": GH}})
    assert status.get("code") != "secret_detected" and status["replay_permitted"] is False
    # An unguarded mutation announced to the preflight is not scanned either.
    forget = preflight("memory_forget", {"item_id": "missing", "reason": "Leaked " + GH})
    assert forget.get("code") != "secret_detected"


def test_reads_and_unguarded_mutations_are_not_scanned(engine):
    added = server.local_call("memory_add_facts", {"facts": [{"text": "Synthetic fact to forget."}], "project": "p"})
    item_id = added["added"][0]
    assert "hits" in server.local_call("memory_search", {"query": "fact " + GH, "project": "p"})
    context = server.local_call("memory_get_context", {"query": GH, "project": "p"})
    assert context.get("ok") is not False and "code" not in context
    assert server.local_call("memory_block_get", {"name": GH, "project": "p"})["blocks"] == {GH: ""}
    assert server.local_call("memory_search_occurrences", {"keyword": GH, "project": "p"})["count"] == 0
    forgotten = server.local_call("memory_forget", {"item_id": item_id, "reason": "Leaked " + GH, "project": "p"})
    assert forgotten["forgotten"] == [item_id]


def test_findings_are_truncated_at_the_limit(engine):
    args = {"messages": [{"role": "user", "content": GH} for _ in range(40)]}
    result = server.local_call("memory_chat_save", args)
    assert result["code"] == "secret_detected" and result["findings_truncated"] is True
    assert [f["field"] for f in result["findings"]] == [f"messages.{i}.content" for i in range(32)]


def test_the_log_names_fields_and_rules_never_a_value(engine, caplog):
    caplog.set_level(logging.DEBUG)
    server.local_call("memory_chat_save", {"messages": [{"role": "user", "content": "x " + GH}], "summary": URL})
    preflight("memory_task_create", {"project": "p", "request_id": "t", "title": GENERIC})
    lines = [r.getMessage() for r in caplog.records
             if r.name == "memory_os_v4.server" and r.getMessage().startswith("secret_guard")]
    assert lines == [
        "secret_guard refused tool memory_chat_save: secret_detected "
        "[messages.0.content:github_token, summary:url_credentials]",
        "secret_guard refused tool memory_request_status (preflight of memory_task_create): secret_detected "
        "[title:credential_assignment]",
    ]
    for value in (GH, "Synth3tic!", "Synth3tic@"):
        for i in range(len(value) - 7):
            assert value[i:i + 8] not in caplog.text


def test_a_receipt_completed_before_the_guard_is_refused_not_replayed(engine):
    args = {"name": "project_state", "text": "Old " + GH, "project": "p", "request_id": "legacy"}
    parsed = models.BlockSetIn(**args)
    payload = parsed.model_dump(mode="json", exclude={"request_id"})
    payload.pop("client_provenance", None)
    scope = server._request_scope("memory_block_set", payload)
    planted = engine.execute_request("memory_block_set", scope, payload, "legacy",
                                     lambda: server._h_block_set(engine, parsed), raw_args_sha256=raw_args_sha256(args))
    # Documented 4.4.0 behaviour: the same call is now refused (the guard runs before execute_request), never
    # replayed; the receipt itself stays readable by ID.
    assert server.local_call("memory_block_set", args)["code"] == "secret_detected"
    status = server.local_call("memory_request_status", {
        "request_id": "legacy", "scope": scope, "operation": "memory_block_set", "raw_args_sha256": raw_args_sha256(args),
        "store_instance_id": engine.store.meta["store_instance_id"]})
    assert status["status"] == "completed" and status["result"] == planted


def test_the_deployed_capabilities_name_the_write_guard(engine):
    from memory_os_v4.capabilities import deployed
    caps = deployed(engine, {"version": __version__, "commit": "a" * 40})
    assert caps["write_guards"] == {"secret_guard": "secret-guard-v2"}
