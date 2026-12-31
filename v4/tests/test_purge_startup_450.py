"""4.5.0: the purge (Lot 5) meets the start of the server and the relay (Lot 2). Real HTTP servers of this process, on
ephemeral loopback ports; no ML package (the purge while a model loads: ``test_purge_vectors_450``)."""
import json
import logging
import shutil
import time

import pytest

import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4, server, startup
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4.engine_errors import STORE_FAILURES, STORE_REFUSALS, StoreRefused, store_remedy
from memory_os_v4.ops import backup
from memory_os_v4.ops.auth import write_secret_file
from memory_os_v4.ops.durable_relay import DurableRelay, response
from memory_os_v4.ops.settings import OpsSettings
from memory_os_v4.config import Config
from test_relay_journal_l3 import Session, Transport, call, settings as relay_settings  # noqa: F401 - a fixture
from test_startup_450 import WAIT_S, environment, lexical, serving  # noqa: F401 - a fixture

TARGET, OTHER = fx.TARGET, fx.OTHER
REFUSED = "purge_registry_not_applied"


def engine():
    return MemoryV4(config=Config.from_env())


@pytest.fixture
def forbidden(environment, monkeypatch):  # noqa: F811
    """An older copy put back at the place of a purged store, the lexical profile, everything set as a service has it."""
    lexical(monkeypatch)
    fx.no_machine_guard(monkeypatch)
    settings = OpsSettings.from_env()
    if not settings.backup_key.exists():
        write_secret_file(settings.backup_key, b"k" * 32)
    with engine() as made:
        made.add_episode("purged text", project=TARGET, item_id="a")
        made.add_episode("kept text", project=OTHER, item_id="k")
    old = environment / "old"
    shutil.copytree(settings.store_dir, old)
    assert fx.apply(settings, project=TARGET)["ok"]
    shutil.rmtree(settings.store_dir)
    shutil.copytree(old, settings.store_dir)
    registry_mod._noticed.clear()
    monkeypatch.setattr(server, "_store_refusal", None)
    return settings


def served(running):
    """Whatever ``/ready`` says of the identity of this code (a test tree): the engine serves everything."""
    deadline = time.monotonic() + WAIT_S
    while running.get("/health")[1]["engine_state"] != "ready":
        assert time.monotonic() < deadline
        time.sleep(0.005)


MUTATION = {"facts": [{"text": "a fact"}], "project": OTHER, "request_id": "r-1"}


def opening_count(monkeypatch):
    """How many times the purge gate ran, that is how many openings of the store reached it."""
    gate, seen = registry_mod.gate, []

    def counted(store):
        seen.append(store)
        return gate(store)
    monkeypatch.setattr(registry_mod, "gate", counted)
    return seen


@pytest.mark.parametrize("warm", [True, False])
def test_a_forbidden_store_leaves_a_server_that_says_so_everywhere_and_never_ends(forbidden, caplog, monkeypatch, warm):
    """Codex 4.5.0 Lot 5 r1: without --warm, every call opened the store again and ``engine_state`` stayed null."""
    opened = opening_count(monkeypatch)
    with serving(warm=warm) as running:
        body = running.until(REFUSED)
        assert body["engine_state"] == "failed" and "notices" not in body
        code, health = running.get("/health")
        assert code == 200 and health["engine_loaded"] is False and health["engine_state"] == "failed"
        for _ in range(3):
            read = running.call("memory_search", {"query": "purged text", "project": "*"})
            assert (read["ok"], read["code"], read["outcome"], read["retryable"]) == (False, REFUSED, "not_started", False)
            assert "ERASE" in read["error"] and "only with --apply --confirm" in read["error"]
        # Lot 2's rule holds: with a request_id, an earlier attempt may have been executed, and nobody can read it now.
        for name, arguments in (("memory_add_facts", MUTATION),
                                ("memory_request_status", {"operation": "memory_add_facts", "arguments": MUTATION})):
            asked = running.call(name, arguments)
            assert (asked["code"], asked["outcome"], asked["same_request_id"]) == (REFUSED, "unknown", True), name
        plain = {k: v for k, v in MUTATION.items() if k != "request_id"}
        assert running.call("memory_add_facts", plain)["outcome"] == "not_started"
        assert not backup._wait_healthy(forbidden, timeout=0.5) and backup._back_but_not_ready(forbidden) is None
        assert running.thread.is_alive() and running.get("/ready")[1]["reason"] == REFUSED
        said = [r for r in caplog.records if r.levelno == logging.ERROR and REFUSED in r.getMessage()]
        assert len(said) == 1 and "purged text" not in caplog.text
        # Refused at the bind without --warm (read only), by the start with it: never opened again by a call.
        assert len(opened) == (1 if warm else 0)
        # The server holds nothing of the store: the purge can be finished next to it.
        assert fx.apply(forbidden, resume=True)["ok"]
        # Not before a restart: the process keeps its refusal, and does not open the store again.
        again = running.call("memory_search", {"query": "kept text", "project": "*"})
        assert again["code"] == REFUSED and running.get("/health")[1]["engine_state"] == "failed"
        assert len(opened) == (1 if warm else 0)
    assert running.error is None or isinstance(running.error, SystemExit) and not running.error.code, running.error
    with serving(warm=warm) as running:
        if warm:
            served(running)
        assert running.call("memory_status", {"project": "*"})["total"] == 1
        assert running.call("memory_add_facts", MUTATION)["added"]


def test_a_refusal_found_by_the_first_opening_is_kept_and_the_store_is_not_opened_again(forbidden, monkeypatch):
    """Without --warm and without the reading at the bind (a stdio server, or a -wal/-shm pair that only the lease can
    judge): the first call opens the store and is refused; the next ones get the same refusal without any opening."""
    opened = opening_count(monkeypatch)
    try:
        answers = [server.local_call("memory_status", {"project": "*"}) for _ in range(3)]
        assert [a["code"] for a in answers] == [REFUSED] * 3 and len({a["error"] for a in answers}) == 1
        assert all(a["retryable"] is False and a["outcome"] == "not_started" for a in answers)
        assert "ERASE" in answers[0]["error"] and len(opened) == 1 and server._store_refusal.code == REFUSED
        assert fx.apply(forbidden, resume=True)["ok"]
        assert server.local_call("memory_status", {"project": "*"})["code"] == REFUSED and len(opened) == 1
        server.set_engine(None)                     # what a restart of the process gives
        assert server.local_call("memory_status", {"project": "*"})["total"] == 1 and len(opened) == 2
    finally:
        server.set_engine(None)


def test_the_notice_of_another_copy_never_stops_ready(environment, forbidden, monkeypatch):  # noqa: F811
    assert fx.apply(forbidden, resume=True)["ok"]
    monkeypatch.setenv("MEMORY_V4_DIR", str(environment / "old"))
    from memory_os_v4 import readiness
    real = readiness.build_identity
    monkeypatch.setattr(readiness, "build_identity", lambda **more: {**real(**more), "commit": "a" * 40, "source_dirty": False})
    with serving() as running:
        body = running.until("ready", status=200)
        assert body["ready"] is True and body["engine_state"] == "ready"
        assert body["notices"] == [registry_mod.ELSEWHERE]


def test_every_refusal_of_a_store_is_a_failure_without_an_end():
    ended = []
    for code in sorted(STORE_REFUSALS):
        def refuse(aborted, code=code):
            raise registry_mod.PurgeRegistryError(code, "fixed text")
        start = startup.EngineStartup(refuse, on_fatal=lambda: ended.append(code))
        start.start()
        start._thread.join(WAIT_S)
        assert (start.state, start.reason, start.error) == ("failed", code, None) and isinstance(start.refused, StoreRefused)
        assert start.refuses(False) == start.refuses(True) == start.not_ready() == code and not start.store_open()
    assert ended == []


# --------------------------------------------------------------------------------------------------- the relay
class Answers(Session):
    """A server whose next mutation is answered by ``refusal``; its receipts are those of the test double."""
    refusal, preflight, sent, closed = None, None, 0, False

    async def call_tool(self, name, args):
        if name == "memory_block_set":
            self.sent += 1
            if self.refusal is not None:
                return response(dict(self.refusal))
        if name == "memory_request_status" and "arguments" in args and self.preflight is not None:
            return response(dict(self.preflight))
        if name == "memory_request_status" and self.closed:
            return response(dict(self.refusal))                      # no receipt can be read either
        answer = await super().call_tool(name, args)
        if name == "memory_request_status" and "arguments" in args and self.refusal is not None:
            self.closed = self.refusal["outcome"] == "unknown"       # between the preflight and the mutation
        return answer


def refused_store(code=REFUSED):
    return startup.store_refusal(registry_mod.PurgeRegistryError(code, "fixed text"), unread_receipt=True)


@pytest.mark.parametrize("receipt,closed", [({"status": "purged", "reason": "applied_then_content_purged"}, "purged"),
                                            ({"status": "not_found"}, "not executed")])
def test_request_purged_is_judged_before_not_started(relay_settings, receipt, closed):  # noqa: F811
    session = Answers()
    session.refusal = {"ok": False, "code": "request_purged", "outcome": "not_started", "error": "x"}
    session.receipts["id"] = receipt
    relay = DurableRelay(Transport(session), relay_settings)
    try:
        assert call(relay).structuredContent["code"] == "request_purged"
        status = relay.journal.status()
        (row,) = status["recent_completed"]
        assert status["unresolved_count"] == 0 and session.sent == 1
        from memory_os_v4.ops.request_journal import not_executed
        assert not_executed(row) is (closed == "not executed")       # a purged request WAS executed: never said otherwise
        if closed == "purged":
            with pytest.raises(RuntimeError, match="code=request_purged; mutation not sent on this attempt"):
                call(relay)
            assert session.sent == 1
    finally:
        relay.close()


@pytest.mark.parametrize("code", sorted(STORE_FAILURES))
def test_the_relay_says_why_the_store_is_not_served_and_goes_on_afterwards(relay_settings, code):  # noqa: F811
    session = Answers()
    relay = DurableRelay(Transport(session), relay_settings)
    try:
        session.preflight = refused_store(code)                      # known before the send: nothing is sent
        with pytest.raises(RuntimeError) as refused:
            call(relay)
        details = json.loads(str(refused.value))
        assert (details["code"], details["mutation_sent"], details["retryable"], session.sent) == (code, False, False, 0)
        assert store_remedy(code) in details["message"] and "SAME request_id" in details["message"]
        session.preflight, session.refusal = None, refused_store(code)        # found out by the mutation itself
        answer = call(relay).structuredContent
        assert (answer["outcome"], answer["request_id"]) == ("unknown", "id") and relay.journal.status()["unresolved_count"] == 1
        session.refusal, session.closed = None, False                # the purge is finished, the server started again
        assert call(relay).structuredContent == {"effect": 1} and relay.journal.status()["unresolved_count"] == 0
    finally:
        relay.close()


WIRES = ("legacy", "compact_v2")


def wire_body(result):
    """What a client reads in either compact format: the structured content (legacy), or the text alone (compact_v2)."""
    return result.structuredContent or json.loads(result.content[0].text)


@pytest.mark.parametrize("code", sorted(STORE_FAILURES))
def test_the_compact_brief_of_a_store_not_served_says_retryable_false_in_both_formats(relay_settings, code):  # noqa: F811
    """Codex 4.5.0 Lot 5 r1: the compact brief gave the cause and the remedy, without ``retryable``."""
    from memory_os_v4 import brief
    relay = DurableRelay(Transport(Answers()), relay_settings)
    try:
        for wire in WIRES:
            made = brief.compact_error({"ok": False, "code": code, "retryable": True}, wire_format=wire)
            assert (made["code"], made["retryable"]) == (code, False), wire
            assert json.loads(brief.envelope(made).content[0].text)["retryable"] is False, wire      # the text itself
            relayed = relay.brief_refusal({"wire_format": wire}, {"code": code})
            assert (relayed.structuredContent is None) is (wire == "compact_v2")
            assert (wire_body(relayed)["code"], wire_body(relayed)["retryable"]) == (code, False), wire
        assert "retryable" not in brief.compact_error({"code": "engine_initializing"})      # unchanged: it is transient
    finally:
        relay.close()


@pytest.mark.parametrize("wire", WIRES)
def test_the_brief_of_a_forbidden_store_says_retryable_false_from_the_server(forbidden, wire):
    try:
        answer = server.local_call("memory_session_brief", {"project": "*", "wire_format": wire})
        assert (answer["code"], answer["retryable"], answer["mode"]) == (REFUSED, False, "compact")
        assert answer["text"] == f"Brief unavailable: {store_remedy(REFUSED)}."
    finally:
        server.set_engine(None)


def test_the_probe_of_the_relay_waits_for_a_forbidden_store_and_never_locks_on_it():
    import anyio
    from memory_os_v4.ops import relay

    class Forbidden:
        async def call_tool(self, name, arguments):
            return response(refused_store())

    async def probe():
        with pytest.raises(relay.RelayConnectError) as refused:
            await relay.probe_store_identity(Forbidden())
        # Transient for the relay, which outlives it; never "try again" for the client.
        assert refused.value.code == REFUSED and refused.value.transient and relay.transient(refused.value)
        assert refused.value.code not in relay.RETRYABLE_CODES | relay.DEFINITIVE_CODES
    anyio.run(probe)


@pytest.mark.parametrize("cause", ["purge", "store_failed"])
def test_a_client_behind_a_real_relay_is_told_the_cause_the_remedy_and_then_served(forbidden, monkeypatch, cause):
    """A real server and a real ``memory-os-relay`` (two sub-processes, one fixed loopback port), one client session."""
    import os
    import sys
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    code, port = (REFUSED if cause == "purge" else cause), fx.free_port()
    monkeypatch.setenv("MEMORY_V4_URL", f"http://127.0.0.1:{port}/mcp/")
    if cause == "purge":
        process, _ = fx.start_server(forbidden, forbidden.store_dir, "--warm", port=port)
    else:                           # such a server ends at once: the moment it still answers is held by a stand-in
        process = fx.start_stand_in(forbidden, port, startup.store_refusal(startup.StoreFailed()))

    async def scenario():
        nonlocal process
        command = StdioServerParameters(command=sys.executable, args=["-B", "-m", "memory_os_v4.ops.relay"], env=dict(os.environ))
        async with stdio_client(command) as (read, write), ClientSession(read, write) as client:
            await client.initialize()

            async def ask(name, arguments):
                answer = await client.call_tool(name, arguments)
                return answer.structuredContent or json.loads(answer.content[0].text)

            async def until(name, arguments, good):
                with anyio.fail_after(WAIT_S):
                    while not good(answer := await ask(name, arguments)):
                        await anyio.sleep(0.05)
                return answer
            read_ = await until("memory_search", {"query": "x", "project": "*"}, lambda a: a.get("code") == code)
            assert read_["retryable"] is False and store_remedy(code) in read_["message"] and "starting" not in read_["message"]
            mutation = await ask("memory_add_facts", MUTATION)
            assert (mutation["code"], mutation["retryable"], mutation["outcome"]) == (code, False, "not_started")
            assert "restart the memory service" in mutation["message"]
            brief = await ask("memory_session_brief", {"project": "*"})
            assert brief["code"] == code and brief["text"] == f"Brief unavailable: {store_remedy(code)}."
            assert brief["retryable"] is False
            assert "\n" not in brief["text"]
            local = await ask("memory_request_status", {})
            assert local["unresolved_count"] == 0
            # The operator does it; the same client session goes on, without a restart.
            fx.ask_to_stop(process)
            await anyio.to_thread.run_sync(lambda: process.communicate(timeout=WAIT_S))
            assert (await anyio.to_thread.run_sync(lambda: fx.apply(forbidden, resume=True)))["ok"]
            process, _ = fx.start_server(forbidden, forbidden.store_dir, "--warm", port=port)
            written = await until("memory_add_facts", MUTATION, lambda a: "added" in a)
            assert written["added"] and "kept text" in json.dumps(await ask("memory_session_brief", {"project": OTHER}))
    try:
        anyio.run(scenario)
    finally:
        process.kill()
        process.communicate()


def test_a_store_that_failed_to_open_is_never_called_starting(monkeypatch):
    def broken(aborted):
        raise RuntimeError("disk error with a private path")
    ended = []
    start = startup.EngineStartup(broken, on_fatal=lambda: ended.append(1))
    start.start()
    start._thread.join(WAIT_S)
    assert start.refuses(False) == start.refuses(True) == start.not_ready() == "store_failed" and not start.store_open()
    assert ended == [1] and isinstance(start.error, RuntimeError)            # the process still ends with its own error
    monkeypatch.setattr(server, "_startup", start)
    read, write = server.local_call("memory_status", {}), server.local_call("memory_add_facts", MUTATION)
    assert (read["code"], read["outcome"], read["retryable"]) == ("store_failed", "not_started", False)
    assert (write["code"], write["outcome"]) == ("store_failed", "unknown")
    assert "private path" not in str((read, write)) and "server log" in read["error"]


# --------------------------------------------------------------------------------------------------- the backup
@pytest.mark.parametrize("sides", [True, False], ids=["with_wal_and_shm", "without"])
def test_a_forbidden_store_is_not_backed_up(forbidden, capsys, sides):
    """An older copy put back with its side files, the server stopped: v1 made a fresh archive of the purged content."""
    import sqlite3
    from memory_os_v4.ops import cli, sqlite_backup
    holder = None
    if sides:
        holder = sqlite3.connect(forbidden.store_dir / "store.sqlite3")      # keeps the pair of a server that was cut
        holder.execute("SELECT count(*) FROM items").fetchone()
        assert (forbidden.store_dir / "store.sqlite3-wal").exists()
    archives = sorted(p.name for p in forbidden.backup_dir.iterdir())
    try:
        assert cli.main(["backup", "--backend", "sqlite", "--online", "--apply"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert (result["ok"], result["code"]) == (False, REFUSED) and "ERASE" in result["error"]
        assert sqlite_backup.backup(forbidden)["code"] == REFUSED            # nor does its simulation say yes
    finally:
        if holder is not None:
            holder.close()
    assert sorted(p.name for p in forbidden.backup_dir.iterdir()) == archives
    assert fx.holders(forbidden.backup_dir, [b"purged text"]) == fx.holders(forbidden.ops_dir, [b"purged text"]) == []
    # The purge itself still backs up the store it is about to purge, and the sound store is backed up as before.
    assert fx.apply(forbidden, resume=True)["ok"]
    with engine():
        assert sqlite_backup.backup(forbidden, apply=True)["ok"]
