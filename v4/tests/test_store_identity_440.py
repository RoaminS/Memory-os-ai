"""4.4.0, Lot 5 (contract Chantier 4: identity = ``serverInfo`` + ``store_instance_id``; arbitrages P1, P13, MA15): the
``store_instance_id`` the relay pins and the bridge verifies, on the SERVER side, unchanged in 4.4.0 (no new key, no
new write, schema 8): stable for the lineage of a store, enrolled once, exposed without any path by the probe
``memory_request_status {}`` and by ``capabilities.store.instance_id``, absent from initialize.

Lexical profile, SQLite, in process: no network (the ASGI application is called with raw scopes; nothing listens on its
port, an ephemeral number that is never 8765), no model. Portable (Windows included), independent of the time zone.
Cases A2-A8 of the Lot 5 critique (A1 is ``test_lexical_store_guard.py:446-455``, not duplicated).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid

import anyio
from mcp.types import Implementation

import ui_client_440 as ui
from memory_os_v4 import Config, MemoryV4, __version__, capabilities, models, secret_guard, server
from memory_os_v4.ops.auth import create_token
from memory_os_v4.ops.relay import task_owner_arguments, valid_store_id
from local_owner_450 import server_as_owner

PROBE_KEYS = {"ok", "contract", "store_instance_id", "replay_permitted", "status", "local_journals", "notice"}


def lexical(path, **options):
    return Config.lexical(data_dir=str(path), **options)


def metadata(path) -> dict:
    connection = sqlite3.connect(f"file:{path / 'store.sqlite3'}?mode=ro", uri=True)
    try:
        return json.loads(connection.execute(
            "SELECT value_json FROM store_metadata WHERE key='metadata'").fetchone()[0])
    finally:
        connection.close()


def rows(path, table) -> list:
    connection = sqlite3.connect(f"file:{path / 'store.sqlite3'}?mode=ro", uri=True)
    try:
        return connection.execute(f"SELECT * FROM {table}").fetchall()     # noqa: S608 - fixed table names
    finally:
        connection.close()


def call(name, args):
    if name in {"memory_task_create", "memory_task_update", "memory_block_compare_and_set"}:
        args = task_owner_arguments(args, Implementation(name="identity-test", version="synthetic-v1"),
                                    creation=name == "memory_task_create")
    value = server.local_call(name, args)
    assert "error" not in value and value.get("ok") is not False, (name, value)
    return value


# --------------------------------------------------------------------------------------------- A2, A3: lifecycle
def test_identity_stable_across_reopen_and_every_mutation_family(tmp_path, monkeypatch):
    store = tmp_path / "store"
    with MemoryV4(config=lexical(store, work_state=True, maintenance_mode="preview")) as engine:
        monkeypatch.setattr(server, "_engine", engine)
        identity = engine.store.meta["store_instance_id"]
        assert valid_store_id(identity) and re.fullmatch(r"[0-9a-f]{32}", identity)
        added = call("memory_add_facts", {"facts": [{"text": "Alice Martin adopted a grey cat."}], "project": "id",
                                          "request_id": "facts-1"})
        call("memory_chat_save", {"messages": [{"role": "user", "content": "The budget review moved."}],
                                  "request_id": "chat-1"})
        call("memory_forget", {"item_id": added["added"][0], "project": "id", "reason": "test",
                               "request_id": "forget-1"})
        call("memory_block_compare_and_set", {"project": "id", "scope": "project", "name": "state", "text": "v1",
                                              "expected_etag": None, "reason": "init", "request_id": "cas-1"})
        task = call("memory_task_create", {"project": "id", "title": "Check the identity", "request_id": "task-1"})
        call("memory_task_update", {"project": "id", "task_id": task["task_id"], "expected_etag": task["etag"],
                                    "patch": {"next_action": "reopen"}, "reason": "step", "request_id": "task-2"})
        call("memory_consolidate", {"project": "id", "dry_run": True})
        assert engine.store.meta["store_instance_id"] == identity
        assert capabilities.deployed(engine, {})["store"]["instance_id"] == identity
    assert metadata(store)["store_instance_id"] == identity
    for _ in range(2):
        with MemoryV4(config=lexical(store, work_state=True)) as engine:
            assert engine.store.meta["store_instance_id"] == identity
            assert capabilities.deployed(engine, {})["store"]["instance_id"] == identity
    assert metadata(store)["store_instance_id"] == identity


def test_unenrolled_store_is_enrolled_once_then_never_again(tmp_path):
    store = tmp_path / "store"
    with MemoryV4(config=lexical(store)) as engine:
        engine.add_episodes_bulk([{"text": "Bruno Keller maintains the scripts.", "item_id": "e1", "project": "p"}])
        first = engine.store.meta["store_instance_id"]
    before = metadata(store)
    connection = sqlite3.connect(store / "store.sqlite3")
    try:
        with connection:
            stripped = {k: v for k, v in before.items() if k != "store_instance_id"}
            connection.execute("UPDATE store_metadata SET value_json=? WHERE key='metadata'",
                               (json.dumps(stripped),))
    finally:
        connection.close()
    with MemoryV4(config=lexical(store)) as engine:
        enrolled = engine.store.meta["store_instance_id"]
    after = metadata(store)
    assert enrolled != first and re.fullmatch(r"[0-9a-f]{32}", enrolled) and uuid.UUID(enrolled).version == 4
    assert {k: v for k, v in after.items() if k != "store_instance_id"} == stripped        # the rest, unchanged
    assert json.dumps({k: after[k] for k in sorted(stripped)}, sort_keys=True) == json.dumps(stripped, sort_keys=True)
    with MemoryV4(config=lexical(store)) as engine:
        assert engine.store.meta["store_instance_id"] == enrolled                          # never again
    assert metadata(store) == after


# ------------------------------------------------------------------------------------------ A4, A5: exposure
def test_identity_probe_has_no_path_and_writes_nothing(tmp_path, monkeypatch):
    store = tmp_path / "store"
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    with MemoryV4(config=lexical(store)) as engine:
        server.set_engine(engine)
        try:
            call("memory_add_facts", {"facts": [{"text": "A receipt before the probe."}], "project": "p",
                                      "request_id": "before-probe"})
            tables = ("request_receipts", "change_events", "store_metadata")
            before = {table: rows(store, table) for table in tables}
            for _ in range(3):
                probe = server.local_call("memory_request_status", {})
                assert set(probe) == PROBE_KEYS
                assert probe["store_instance_id"] == engine.store.meta["store_instance_id"]
                assert (probe["ok"], probe["contract"], probe["replay_permitted"]) == (True, "l3-v2", False)
                text = json.dumps(probe)
                assert str(tmp_path) not in text and str(home) not in text and os.sep + "store" not in text
            assert {table: rows(store, table) for table in tables} == before      # SQL reads: portable (no raw bytes)
        finally:
            server.set_engine(None)


def test_deployed_capabilities_carry_identity_without_path(tmp_path):
    with MemoryV4(config=lexical(tmp_path / "store")) as engine:
        text = json.dumps(capabilities.deployed(engine, {"commit": "a" * 40}))
        assert engine.store.meta["store_instance_id"] in text and str(tmp_path) not in text


# --------------------------------------------------------------------------------------------- A6: initialize
def test_initialize_carries_no_store_identity_and_opens_no_store(tmp_path, monkeypatch):
    cold = tmp_path / "cold-store"
    monkeypatch.setenv("MEMORY_V4_DIR", str(cold))
    monkeypatch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
    monkeypatch.setattr(server, "_engine", None)

    async def main():
        async with ui.memory_session(server_as_owner, ui=False) as (session, initialized):
            return initialized

    initialized = anyio.run(main)
    assert (initialized.serverInfo.name, initialized.serverInfo.version) == ("memory-os-v4", __version__)
    assert initialized.meta is None
    dumped = initialized.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert "store" not in dumped["capabilities"] and "store_instance_id" not in json.dumps(dumped)
    assert server._engine is None and not cold.exists()


# ------------------------------------------------------------------------------------------------ A7: /ready
async def asgi_get(app, path, port, token):
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": path, "raw_path": path.encode("ascii"), "query_string": b"", "root_path": "",
             "headers": [(b"host", f"127.0.0.1:{port}".encode("ascii")),
                         (b"authorization", b"Bearer " + token.encode("ascii"))],
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", port)}
    sent = {"status": None, "body": b""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            sent["status"] = message["status"]
        elif message["type"] == "http.response.body":
            sent["body"] += message.get("body", b"")

    await app(scope, receive, send)
    return sent["status"], json.loads(sent["body"])


def test_ready_reports_identity_only_when_ready(tmp_path, monkeypatch):
    port = ui.free_port()                      # the Host the guard admits; nothing listens on it
    assert port != ui.PRODUCTION_PORT
    token_file = tmp_path / "token"
    create_token(token_file)
    token = token_file.read_text(encoding="ascii").strip()
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("MEMORY_V4_BUILD_COMMIT", "a" * 40)
    monkeypatch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
    monkeypatch.setenv("MEMORY_V4_URL", f"http://127.0.0.1:{port}/mcp/")
    monkeypatch.setattr(server, "_engine", None)
    app = server._build_http_app("127.0.0.1", port)
    status, body = anyio.run(asgi_get, app, "/ready", port, token)
    assert status == 503 and body["capabilities"] is None and body["ok"] is False
    with MemoryV4(config=lexical(tmp_path / "store")) as engine:
        monkeypatch.setattr(server, "_engine", engine)
        status, body = anyio.run(asgi_get, app, "/ready", port, token)
        assert status == 200 and body["ok"] is True, body
        assert body["capabilities"]["store"]["instance_id"] == engine.store.meta["store_instance_id"]
        assert str(tmp_path) not in json.dumps(body["capabilities"])
        monkeypatch.setattr(server, "_engine", None)


# ------------------------------------------------------------------------------------------- A8: secret_guard
def test_store_identity_is_not_flagged_by_secret_guard():
    digest = secret_guard.catalog_digest()
    for identity in (uuid.uuid4().hex, "0" * 32, "f" * 32):
        text = f"store_instance_id: {identity}"
        assert not secret_guard.DEFAULT.matches(text)
        secret_guard.check("memory_block_set", models.BlockSetIn(name="identity", text=text))
        secret_guard.check("memory_add_facts", models.AddFactsIn(facts=[{"text": f"store_instance_id={identity}"}]))
    assert secret_guard.catalog_digest() == digest
