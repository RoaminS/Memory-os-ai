"""4.4.0 (chantier 3, D10, arbitrages S2, S4, S6): the durable relay facing the server's write guard.

At the preflight, ``secret_detected`` / ``secret_scan_failed`` is a DEFINITIVE refusal of the content: the server's
answer is kept (code, findings, catalog, ``outcome: not_started``, ``retryable: false``), the attempt is stated as
``not_sent``, the mutation is never sent, the relay journal gets no line, nothing is uncertain and it is not a
readiness failure. Offline doubles of ``test_relay_journal_l3`` / ``test_relay_preflight_405``, plus the real
``server.dispatch`` on a lexical engine behind the relay (no network, no process).
"""
import json

import anyio
import mcp.types as types
import pytest

from memory_os_v4 import Config, MemoryV4, server
from memory_os_v4.idempotency import raw_args_sha256
from memory_os_v4.ops.durable_relay import SECRET_REFUSALS, DurableRelay, response
from memory_os_v4.ops.request_journal import NOT_EXECUTED
from memory_os_v4.ops.settings import OpsSettings
from memory_os_v4.qualification import result_text

GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_V4_RELAY_JOURNAL_DIR", str(tmp_path / "ops" / "relay"))
    return OpsSettings(url="http://127.0.0.1:9/mcp/", token_file=tmp_path / "http.token", store_dir=tmp_path / "store",
                       backup_dir=tmp_path / "backup", backup_key=tmp_path / "key", ops_dir=tmp_path / "ops",
                       service_label=None)


class Transport:
    def __init__(self, session):
        self.session = session

    async def submit(self, op, *, replay):
        return await op(self.session)


class Refusing:
    """A server whose preflight refuses the content, as ``secret_guard`` does."""

    def __init__(self, answer):
        self.answer, self.effects, self.preflights = answer, 0, 0

    async def call_tool(self, name, args):
        if name == "memory_request_status" and "arguments" in args:
            self.preflights += 1
            return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(self.answer))])
        self.effects += 1
        return response({"effect": self.effects})


class Direct:
    """The real ``server.dispatch`` behind the relay, answering like the MCP server (text content only)."""

    def __init__(self):
        self.calls = []

    async def call_tool(self, name, args):
        self.calls.append(name)
        return types.CallToolResult(content=[types.TextContent(type="text", text=result_text(server.local_call(name, args)))])


def call(relay, name, args):
    return anyio.run(relay.call, name, args)


def answer(code):
    findings = [{"field": "messages.0.content", "pattern": "github_token"}] if code == "secret_detected" else []
    return {"ok": False, "code": code, "outcome": "not_started", "retryable": False, "catalog": "secret-guard-v2",
            "findings": findings, "findings_truncated": False, "error": code + ": fixed text"}


@pytest.mark.parametrize("code", sorted(SECRET_REFUSALS))
@pytest.mark.parametrize("request_id", [None, "logical-1"])
def test_a_preflight_secret_refusal_is_definitive_not_sent_and_never_journaled(settings, code, request_id):
    session = Refusing(answer(code))
    relay = DurableRelay(Transport(session), settings)
    try:
        args = {"messages": [{"role": "user", "content": GH}]}
        if request_id:
            args["request_id"] = request_id
        result = call(relay, "memory_chat_save", args)
        assert not result.isError  # relay.py forwards it as a tool result, never raises nor marks an error
        data = result.structuredContent
        sent_id = data["request_id"]
        assert request_id in (None, sent_id) and isinstance(sent_id, str) and sent_id
        assert data == {**answer(code), "request_id": sent_id, "attempt_outcome": "not_sent", "mutation_sent": False,
                        "automatic_retry": False, "logical_status_required": False}
        assert json.loads(result.content[0].text) == data
        assert session.preflights == 1 and session.effects == 0
        assert relay.journal.path.read_bytes() == b"" and relay.journal.records == {}
        assert relay.journal.status()["unresolved_count"] == 0 and relay.preflight_failure is None
        local = call(relay, "memory_request_status", {}).structuredContent
        assert local["unresolved_count"] == 0 and local["connection"]["preflight_failure"] is None
        assert call(relay, "memory_request_status", {"request_id": sent_id}).structuredContent == {
            "status": "unknown", "reason": "local_identity_missing_or_ambiguous", "replay_permitted": False}
    finally:
        relay.close()


def test_the_real_server_behind_the_relay_refuses_stores_nothing_and_keeps_the_id_usable(settings, tmp_path,
                                                                                          monkeypatch):
    engine = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "data")))
    monkeypatch.setattr(server, "_engine", engine)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: engine)
    session = Direct()
    relay = DurableRelay(Transport(session), settings)
    try:
        refused_args = {"messages": [{"role": "user", "content": "Token " + GH}], "project_label": "p",
                        "request_id": "chat-1"}
        result = call(relay, "memory_chat_save", refused_args)
        data = result.structuredContent
        assert data["code"] == "secret_detected" and data["attempt_outcome"] == "not_sent"
        assert data["findings"] == [{"field": "messages.0.content", "pattern": "github_token"}]
        assert session.calls == ["memory_request_status"]  # the mutation itself was never sent
        assert relay.journal.path.read_bytes() == b"" and engine.store.all(include_deleted=True) == []
        assert GH not in json.dumps(data)
        corrected = {**refused_args, "messages": [{"role": "user", "content": "Token rotated, see the vault."}]}
        attested = server.local_call("memory_request_status", {"operation": "memory_chat_save", "arguments": corrected})
        query = {"request_id": "chat-1", "scope": attested["scope"], "operation": "memory_chat_save",
                 "store_instance_id": attested["store_instance_id"]}
        status = server.local_call("memory_request_status", {**query, "raw_args_sha256": raw_args_sha256(refused_args)})
        assert status["status"] == "not_found" and status["replay_permitted"] is False
        done = call(relay, "memory_chat_save", corrected)
        assert json.loads(done.content[0].text)["episodes"] == 1
        assert relay.journal.status()["unresolved_count"] == 0
        assert [r["state"] for r in relay.journal.records.values()] == ["completed"]
        assert server.local_call("memory_request_status", {**query, "raw_args_sha256": raw_args_sha256(corrected)})[
            "status"] == "completed"
    finally:
        relay.close()
        engine.close()


class Server43:
    """A server without the guard (4.3.x): it attests the preflight and stores; ``drop``: the answer to the mutation
    is lost after the send (the relay journal stays ``sending``)."""

    def __init__(self, drop):
        self.drop, self.effects = drop, 0

    async def call_tool(self, name, args):
        if name == "memory_request_status" and "arguments" in args:
            return response({"ok": True, "contract": "l3-v2", "store_instance_id": "store", "replay_permitted": False,
                             "scope": '["project", "p"]', "operation": args["operation"],
                             "raw_args_sha256": raw_args_sha256(args["arguments"])})
        self.effects += 1
        if self.drop:
            raise ConnectionError("the answer was lost after the send")
        return response({"episodes": 1})


@pytest.mark.parametrize("earlier", ["sending", "completed"])
def test_a_preflight_secret_refusal_of_an_id_with_an_earlier_attempt_requires_its_logical_status(settings, earlier):
    """Review of Lot 2: the same request_id was sent before (by this relay to a 4.3.x server, or by a 4.3.x relay):
    stored, its answer lost (``sending``) or completed. After the upgrade, the preflight refuses the content: the
    refusal concerns THIS attempt only, so the relay says ``logical_status_required: true`` (as for its other
    preflight refusals) instead of letting "this call stored nothing" read as the history of the request."""
    args = {"messages": [{"role": "user", "content": "token " + GH}], "project_label": "p", "request_id": "R1"}
    first = DurableRelay(Transport(Server43(drop=earlier == "sending")), settings)
    try:
        if earlier == "sending":
            with pytest.raises(RuntimeError, match="outcome uncertain"):
                call(first, "memory_chat_save", dict(args))
        else:
            call(first, "memory_chat_save", dict(args))
        assert [r["state"] for r in first.journal.records.values()] == [earlier]
    finally:
        first.close()
    session = Refusing(answer("secret_detected"))
    relay = DurableRelay(Transport(session), settings)
    try:
        data = call(relay, "memory_chat_save", dict(args)).structuredContent
        assert data["code"] == "secret_detected" and data["attempt_outcome"] == "not_sent"
        assert data["mutation_sent"] is False and data["logical_status_required"] is True
        assert "memory_request_status" in data["message"] and "earlier attempt" in data["message"]
        assert session.preflights == 1 and session.effects == 0
        other = call(relay, "memory_chat_save", {**args, "request_id": "R2"}).structuredContent
        assert other["logical_status_required"] is False and "message" not in other
    finally:
        relay.close()


def test_a_preflight_secret_refusal_with_an_uncertain_journal_requires_the_logical_status(settings):
    session = Refusing(answer("secret_detected"))
    relay = DurableRelay(Transport(session), settings)
    try:
        relay.ledger().poisoned = True                 # an fsync of unknown outcome, earlier
        data = call(relay, "memory_chat_save", {"messages": [{"role": "user", "content": GH}],
                                                "request_id": "R3"}).structuredContent
        assert data["logical_status_required"] is True and session.effects == 0
    finally:
        relay.journal.poisoned = False
        relay.close()


class Racing:
    """A server that accepts the preflight, then refuses the mutation itself. ``receipt``: what it answers when its
    receipt is read by ID. Mutations and control reads are counted apart: an effect is a MUTATION."""

    def __init__(self, refused, receipt, *, store="store"):
        self.refused, self.receipt, self.store = refused, receipt, store
        self.mutations, self.reads = [], []

    async def call_tool(self, name, args):
        if name != "memory_request_status":
            self.mutations.append((name, args))
            return types.CallToolResult(content=[types.TextContent(type="text", text=self.refused)])
        attested = {"ok": True, "contract": "l3-v2", "store_instance_id": "store", "replay_permitted": False}
        if "arguments" in args:
            return response({**attested, "scope": '["project", "p"]', "operation": args["operation"],
                             "raw_args_sha256": raw_args_sha256(args["arguments"])})
        self.reads.append(args)
        if not isinstance(self.receipt, dict):
            return types.CallToolResult(content=[types.TextContent(type="text", text=self.receipt)])
        return response({**attested, "store_instance_id": self.store, "request_id": args["request_id"], **self.receipt})


ABSENT = {"status": "not_found", "reason": "absence_is_not_nonexecution"}


@pytest.mark.parametrize("code", sorted(SECRET_REFUSALS))
def test_a_refusal_after_sending_is_closed_once_the_same_store_confirms_that_it_has_no_receipt(settings, code):
    """Arbitrage S4: only a race (a file changed between the preflight and the send, or a server upgraded in between)
    can refuse AFTER sending. Revised in 4.5.0 (Lot 2): until 4.4.1 the entry stayed ``blocked`` for ever; the server's
    ``not_started`` AND the absence of a receipt in the same store now close it. Kept: the answer is transmitted as it
    is, the mutation is sent once, no new journal state (older relays still read the journal)."""
    session = Racing(json.dumps(answer(code)), ABSENT)
    relay = DurableRelay(Transport(session), settings)
    try:
        result = call(relay, "memory_ingest", {"path": "docs", "request_id": "race"})
        assert json.loads(result.content[0].text) == answer(code) and not result.isError
        assert [name for name, _ in session.mutations] == ["memory_ingest"] and len(session.reads) == 1
        assert session.reads[0]["request_id"] == "race" and "arguments" not in session.reads[0]
        status = relay.journal.status()
        assert status["unresolved_count"] == 0
        states = [(row["state"], row.get("result_sha256") == NOT_EXECUTED)
                  for row in map(json.loads, relay.journal.path.read_text().splitlines())]
        # v5: ``blocked`` with the mark: what a relay of 4.4.x reads as uncertain, never as done.
        assert states == [("prepared", False), ("sending", False), ("blocked", True)]
        [row] = call(relay, "memory_request_status", {}).structuredContent["recent_completed"]
        assert (row["request_id"], row["outcome"]) == ("race", "not_started")                 # never shown as a success
    finally:
        relay.close()


@pytest.mark.parametrize("refused,receipt,store", [
    pytest.param("{not json", ABSENT, "store", id="unreadable-answer"),
    pytest.param(json.dumps({k: v for k, v in answer("secret_detected").items() if k != "outcome"}), ABSENT, "store",
                 id="no-outcome"),
    pytest.param(json.dumps(answer("secret_detected")), "{not json", "store", id="unreadable-receipt"),
    pytest.param(json.dumps(answer("secret_detected")), ABSENT, "another-store", id="another-store"),
    pytest.param(json.dumps(answer("secret_detected")), {"status": "pending", "reason": "may_have_partially_applied"},
                 "store", id="pending-receipt"),
    pytest.param(json.dumps(answer("secret_detected")), {"status": "conflict"}, "store", id="receipt-of-other-content"),
])
def test_a_refusal_after_sending_stays_blocked_without_its_confirmation(settings, refused, receipt, store):
    """The rule of 4.4.0, where nothing proves the non-execution: ``blocked``, unresolved, the same ID never sent again;
    the answer is transmitted all the same."""
    session = Racing(refused, receipt, store=store)
    relay = DurableRelay(Transport(session), settings)
    args = {"path": "docs", "request_id": "race"}
    try:
        assert call(relay, "memory_ingest", args).content[0].text == refused
        assert [r["state"] for r in relay.journal.records.values()] == ["blocked"]
        assert relay.journal.status()["unresolved_count"] == 1
        with pytest.raises(RuntimeError):
            call(relay, "memory_ingest", args)
        assert len(session.mutations) == 1 and relay.journal.status()["unresolved_count"] == 1
    finally:
        relay.close()


def test_the_guard_doc_states_both_outcomes_of_a_refusal_after_sending():
    from pathlib import Path
    doc = " ".join((Path(__file__).resolve().parents[1] / "docs" / "SECRET_GUARD_v1.md").read_text("utf-8").split())
    for phrase in ("**No receipt, same store: the attempt is closed.**", "**Confirmation missing:** this entry stays "
                   "**`blocked`**", "A COMPLETED receipt wins over the refusal", "The mutation is sent once in every case"):
        assert phrase in doc, phrase
    assert "the relay cannot prove non-execution" not in doc


def test_a_completed_receipt_wins_over_a_refusal_after_sending(settings):
    """An earlier attempt with this ID, invisible to this relay, was executed: its result, never "not executed"."""
    session = Racing(json.dumps(answer("secret_detected")), {"status": "completed", "result": {"documents": 2}})
    relay = DurableRelay(Transport(session), settings)
    try:
        assert call(relay, "memory_ingest", {"path": "docs", "request_id": "race"}).structuredContent == {"documents": 2}
        assert len(session.mutations) == 1 and relay.journal.status()["unresolved_count"] == 0
        [row] = call(relay, "memory_request_status", {}).structuredContent["recent_completed"]
        assert "outcome" not in row
    finally:
        relay.close()
