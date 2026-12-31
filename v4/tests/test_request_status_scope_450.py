"""4.5.0, Lot 3: ``memory_request_status`` and the receipts of other projects; the implicit receipt without a result.

- Server: a caller that names its ``project`` gets, for a receipt of another project in any state, the very answer given
  when there is none. Without ``project`` (every 4.4.x relay) the answer is the one of 4.4.1: the ``scope`` it must give
  names the project.
- Relay: its journals are those of every client and project. Another ``project`` than the one of the call: the answer of an
  unknown identifier, for the calls of the session too. An identifier alone, from another session: what became of the
  call, never its result.

Lexical SQLite, in process; no port, no child process. Synthetic ids only.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from memory_os_v4 import Config, MemoryV4, server
from memory_os_v4.idempotency import raw_args_sha256, receipt_of_project
from memory_os_v4.projects import ProjectScope
from memory_os_v4.ops.durable_relay import DurableRelay, response
from memory_os_v4.ops.settings import OpsSettings
from test_relay_journal_l3 import Session, Transport, call as relay_call

SCHEMA = json.loads((Path(__file__).parents[1] / "docs/contracts/l3-l4-v2.schema.json").read_text(encoding="utf-8"))
VALID = Draft202012Validator({**SCHEMA, "$ref": "#/$defs/server_status_output"}).validate


@pytest.fixture
def engine(tmp_path, monkeypatch):
    for name in ("MEMORY_V4_PROJECT", "MEMORY_V4_PROJECT_REGISTRY"):
        monkeypatch.delenv(name, raising=False)
    value = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store")))
    monkeypatch.setattr(server, "_engine", value)
    yield value
    value.close()


def write(engine, request_id, tool="memory_block_set", **arguments):
    """One mutation; the complete identity of its receipt, as the relay gives it."""
    arguments = {"request_id": request_id, **arguments}
    if tool == "memory_block_set":
        arguments = {"name": "n", "text": "secret of the project", **arguments}
    before = server.local_call("memory_request_status", {"operation": tool, "arguments": arguments})
    result = server.local_call(tool, arguments)
    assert "error" not in result, result
    return {"request_id": request_id, **{key: before[key] for key in (
        "scope", "operation", "raw_args_sha256", "store_instance_id")}}, result


def status(query, **changes):
    value = server.local_call("memory_request_status", {**query, **changes})
    VALID(value)
    return value


# ------------------------------------------------------------------------------------------------------ server
def test_a_receipt_of_another_project_is_answered_as_an_absent_one_in_every_state(engine):
    query, result = write(engine, "mine", project="p")
    assert status(query)["result"] == status(query, project="p")["result"] == result
    absent = status(query, request_id="never-used", project="q")
    assert absent["status"] == "not_found" and "result" not in absent
    engine.execute_request("old", query["scope"], {}, "unattested", lambda: {"old": True})      # a receipt of 4.0.4
    engine.requests.records[(query["scope"], "uncertain")] = {                                  # an uncertain legacy one
        **engine.requests.records[(query["scope"], "mine")], "state": "pending"}
    states = {"mine": {}, "unattested": {}, "uncertain": {}, "conflict": {"raw_args_sha256": "f" * 64}}
    seen = {}
    for name, changes in states.items():
        identity = {**changes, "request_id": "mine" if name == "conflict" else name}
        seen[name] = status(query, **identity, project="p")["status"]
        hidden = status(query, **identity, project="q")
        assert {**hidden, "request_id": "never-used"} == absent, name
    assert seen == {"mine": "completed", "unattested": "unknown", "uncertain": "pending", "conflict": "conflict"}


def test_the_global_blocks_are_read_from_every_project_and_the_whole_store_receipts_from_none(engine):
    shared, result = write(engine, "g", scope="global")
    assert status(shared, project="p")["result"] == status(shared)["result"] == result
    write(engine, "f", tool="memory_add_facts", project="p", facts=[{"text": "The item of p.", "item_id": "i"}])
    everything, result = write(engine, "w", tool="memory_forget", project="*", item_id="i", reason="Obsolete.")
    assert json.loads(everything["scope"]) == ["project", "*"] and result["forgotten"] == ["i"]
    assert status(everything, project="q")["status"] == status(everything, project="p")["status"] == "not_found"
    assert status(everything, project="*")["result"] == status(everything)["result"] == result


def test_the_rule_itself_with_aliases_and_damaged_scopes():
    p = json.dumps(["project", "prj_p"])
    assert receipt_of_project(p, None) and receipt_of_project(p, "prj_p")
    assert receipt_of_project(json.dumps(["project", "old name"]), ProjectScope("prj_p", ("prj_p", "old name")))
    assert not receipt_of_project(p, "old name")
    for scope in (None, "", "p", "[]", '["project"]', '["project","prj_p","x"]', '["operator","prj_p"]', "3", "null",
                  '{"project":"prj_p","b":1}'):
        assert not receipt_of_project(scope, "prj_p"), scope


def test_an_alias_names_its_project_and_an_unknown_project_is_refused(tmp_path, monkeypatch):
    registry = tmp_path / "projects.json"
    registry.write_text(json.dumps({"schema_version": 1, "projects": [
        {"id": "prj_p", "aliases": ["P label"]}, {"id": "prj_q"}]}), encoding="utf-8")
    registry.chmod(0o600)
    monkeypatch.setenv("MEMORY_V4_PROJECT_REGISTRY", str(registry))
    value = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store"), project_registry=str(registry)))
    monkeypatch.setattr(server, "_engine", value)
    try:
        query, result = write(value, "r", project="P label")
        assert status(query, project="P label")["result"] == status(query, project="prj_p")["result"] == result
        assert status(query, project="prj_q")["status"] == "not_found"
        refused = server.local_call("memory_request_status", {**query, "project": "unknown"})
        assert refused["code"] == "project_unknown" and "result" not in refused
    finally:
        value.close()


def test_a_matching_implicit_receipt_is_said_without_a_result(engine):
    """Found by Lot 8: ``KeyError``, answered ``{"ok": false, "error": "'result'"}``."""
    arguments = {"project": "p", "name": "n", "text": "x"}
    before = server.local_call("memory_request_status", {"operation": "memory_block_set", "arguments": arguments})
    server.local_call("memory_block_set", arguments)                      # no request_id: an implicit receipt
    [(scope, drawn)] = engine.requests.records
    query = {"request_id": drawn, **{key: before[key] for key in (
        "scope", "operation", "raw_args_sha256", "store_instance_id")}}
    assert scope == before["scope"]
    value = status(query)
    assert (value["status"], value["reason"]) == ("unknown", "implicit_receipt_without_result")
    assert status(query, raw_args_sha256="f" * 64)["status"] == "conflict"
    assert status(query, project="q")["status"] == "not_found"


def test_the_probe_and_the_preflight_of_a_441_relay_are_unchanged(engine):
    probe = server.local_call("memory_request_status", {})
    VALID(probe)
    assert probe["ok"] is True and probe["contract"] == "l3-v2" and probe["replay_permitted"] is False
    assert set(probe) == {"ok", "contract", "store_instance_id", "replay_permitted", "status", "local_journals", "notice"}
    arguments = {"project": "p", "name": "n", "text": "x", "request_id": "r"}
    preflight = server.local_call("memory_request_status", {"operation": "memory_block_set", "arguments": arguments})
    assert preflight == {"ok": True, "contract": "l3-v2", "store_instance_id": probe["store_instance_id"],
                         "replay_permitted": False, "status": "unknown", "scope": '["project", "p"]',
                         "operation": "memory_block_set", "raw_args_sha256": raw_args_sha256(arguments)}
    assert engine.requests.records == {}


class AliasServer(Session):
    """A server whose registry names ``prj_p`` « Mon Projet »: its preflight gives the scope of the id."""
    unknown = {"inconnu"}

    async def call_tool(self, name, args):
        if name == "memory_request_status" and "arguments" in args:
            project = args["arguments"].get("project", "p")
            if project in self.unknown:
                return response({"ok": False, "code": "project_unknown", "outcome": "not_started"})
            canonical = "prj_p" if project in ("Mon Projet", "prj_p") else project
            return response({"ok": True, "contract": "l3-v2", "store_instance_id": self.identity,
                             "replay_permitted": False, "scope": json.dumps(["project", canonical]),
                             "operation": args["operation"], "raw_args_sha256": raw_args_sha256(args["arguments"])})
        return await super().call_tool(name, args)


# ------------------------------------------------------------------------------------------------------- relay
@pytest.fixture
def relays(tmp_path):
    """``relays(session)``: the relay of a new client session, over the same journals."""
    settings = OpsSettings(url="http://127.0.0.1:9/mcp/", token_file=tmp_path / "http.token", store_dir=tmp_path / "store",
                           backup_dir=tmp_path / "backup", backup_key=tmp_path / "key", ops_dir=tmp_path / "ops",
                           service_label=None)
    opened = []

    def build(session):
        opened.append(DurableRelay(Transport(session), settings))
        return opened[-1]
    yield build
    for relay in opened:
        relay.close()


def asked(relay, **arguments):
    return relay_call(relay, "memory_request_status", arguments).structuredContent


def test_the_relay_gives_a_result_only_to_who_names_the_project(relays):
    session = AliasServer()
    first = relays(session)
    relay_call(first)                                                   # project p, request_id "id", effect 1
    assert asked(first, request_id="id")["result"] == {"effect": 1}     # the session's own call: no need to name it
    mine = asked(first, request_id="never-used")
    assert asked(first, request_id="id", project="q") == mine            # Codex r1 B1: another project, even its own
    assert asked(first, request_id="id", scope='["project", "q"]') == mine
    first.close()
    other = relays(session)
    unknown = asked(other, request_id="never-used")
    assert unknown["status"] == "unknown" and asked(other, request_id="id", project="q") == unknown
    for _ in range(2):                                                  # the first reading journals the resolution
        alone = asked(other, request_id="id")
        assert (alone["status"], alone["reason"]) == ("completed", "project_required_for_result")
        assert "result" not in alone and "effect" not in json.dumps(alone)
    assert asked(other, request_id="id", project="q") == unknown
    for named in ({"project": "p"}, {"project": "*"}, {"scope": '["project", "p"]'}):
        assert asked(other, request_id="id", **named)["result"] == {"effect": 1}, named
    assert asked(other, request_id="id", scope='["project", "q"]') == unknown
    assert relay_call(other).structuredContent == {"effect": 1} and session.effects == 1        # same call: its receipt
    assert asked(other, request_id="id")["result"] == {"effect": 1}     # and it is this session's from now on


def test_the_relay_never_sends_the_project_to_a_server_that_would_refuse_it(relays):
    class Server441(Session):
        async def call_tool(self, name, args):
            assert "project" not in args or name != "memory_request_status", args
            return await super().call_tool(name, args)
    session = Server441()
    relay = relays(session)
    relay_call(relay)
    assert asked(relay, request_id="id", project="p")["status"] == "completed"


def test_an_uncertain_call_of_another_session_is_still_resolved_by_its_identifier(relays):
    session = AliasServer("after")                                      # applied, then the answer was lost
    first = relays(session)
    with pytest.raises(RuntimeError, match="request_id=id"):
        relay_call(first)
    first.close()
    second = relays(session)
    assert asked(second)["unresolved_count"] == 1
    assert asked(second, request_id="id", project="q")["status"] == "unknown"
    assert asked(second)["unresolved_count"] == 1                       # the refusal resolved nothing
    assert asked(second, request_id="id")["status"] == "completed"
    assert asked(second)["unresolved_count"] == 0 and session.effects == 1


def test_an_alias_is_resolved_as_the_server_does_for_the_calls_of_the_session_too(relays):
    session = AliasServer()
    first = relays(session)
    written = relay_call(first, args={"name": "n", "text": "x", "request_id": "id", "project": "Mon Projet"})
    assert written.structuredContent == {"effect": 1}
    for project in ("Mon Projet", "prj_p", None):                       # its own call, by its project or by no project
        assert asked(first, request_id="id", **({"project": project} if project else {}))["result"] == {"effect": 1}
    # Codex r1 B1: 4.5.0 v4 gave this result to a call of the session that named another project.
    assert asked(first, request_id="id", project="autre") == asked(first, request_id="never-used", project="autre")
    assert "result" not in asked(first, request_id="id", project="autre")
    first.close()
    other = relays(session)
    assert asked(other, request_id="id", project="Mon Projet")["result"] == {"effect": 1}      # resolved: prj_p
    unknown = asked(other, request_id="never-used", project="Mon Projet")
    assert unknown["status"] == "unknown" and asked(other, request_id="id", project="autre") == unknown
    refused = asked(other, request_id="id", project="inconnu")
    assert (refused["status"], refused["reason"], refused["code"]) == ("unknown", "project_unresolved", "project_unknown")
    assert "result" not in refused and asked(other, request_id="never-used", project="inconnu") == refused   # no oracle


def test_without_a_server_an_alias_is_refused_clearly(relays):
    class Away(AliasServer):
        async def call_tool(self, name, args):
            if name == "memory_request_status" and "arguments" in args and args["operation"] == "memory_forget":
                raise ConnectionError("server away")
            return await super().call_tool(name, args)
    session = Away()
    relay_call(relays(session), args={"name": "n", "text": "x", "request_id": "id", "project": "Mon Projet"})
    other = relays(session)
    refused = asked(other, request_id="id", project="Mon Projet")
    assert (refused["reason"], refused["code"]) == ("project_unresolved", "upstream_unavailable")


def test_a_status_read_again_is_journaled_once(relays):
    session = Session("after")
    first = relays(session)
    with pytest.raises(RuntimeError, match="request_id=id"):
        relay_call(first)
    first.close()
    other = relays(session)
    for _ in range(20):
        assert asked(other, request_id="id")["status"] == "completed"
    lines = other.journal.path.read_bytes().splitlines()
    assert len(lines) == 1 and b'"completed"' in lines[0]


def test_a_purged_status_read_again_is_journaled_once(relays):
    """Codex r1 (non-blocking): ``purged`` closes the entry once; reading it again writes nothing to the journal."""
    session = Session("after")
    first = relays(session)
    with pytest.raises(RuntimeError, match="request_id=id"):
        relay_call(first)
    first.close()
    session.receipts["id"] = {"status": "purged", "reason": "applied_then_content_purged"}
    other = relays(session)
    for _ in range(20):
        report = asked(other, request_id="id")
        assert report["status"] == "purged" and "result" not in report
    lines = other.journal.path.read_bytes().splitlines()
    assert len(lines) == 1 and b'"completed"' in lines[0]
    assert asked(other)["unresolved_count"] == 0
