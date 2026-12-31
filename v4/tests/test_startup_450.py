"""4.5.0, Lot 2: the shared HTTP server binds its port first, then opens its store, then loads its model.

The REAL ``server._run_http`` (uvicorn, the guard, the MCP transport, the engine) on an ephemeral loopback port, in a
thread of this process; the encoder is a fake that the test holds and releases (an event, never a duration). What is
proved is the ORDER of the events and what each state answers; the durations are measured by
``bench/resilience_450.py``. The stop signals, at each phase, need a process of their own (POSIX)."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

import ui_client_440 as ui
from memory_os_v4 import Config, MemoryV4, http_security, memory, server, startup
from memory_os_v4.embed import HashEmbedder
from memory_os_v4.ops import auth, backup
from memory_os_v4.ops.settings import OpsSettings

WAIT_S = 30             # a bound, never an expected duration


class HeldEncoder(HashEmbedder):
    """A hash encoder under another name (so that SQLite defers it), whose load waits for ``release``."""
    model_name = "held-synthetic"
    _model = "loaded"           # what ``/ready`` looks at for an encoder that is not ``hash``


@pytest.fixture
def held(monkeypatch):
    """``entered``: the encoder is being loaded; ``release``: let it finish; ``fail``: an exception to raise then."""
    box = SimpleNamespace(entered=threading.Event(), release=threading.Event(), fail=None, loads=0)

    def make(config):
        if config.embed_model == "hash":
            return HashEmbedder(dim=config.hash_dim)
        box.loads += 1
        box.entered.set()
        assert box.release.wait(WAIT_S)
        if box.fail is not None:
            raise box.fail
        return HeldEncoder(dim=16)
    monkeypatch.setattr(memory, "_make_embedder", make)
    yield box
    box.release.set()


@pytest.fixture
def environment(tmp_path, monkeypatch):
    env = ui.child_env(tmp_path)
    for name in list(os.environ):
        if name.startswith("MEMORY_V4_"):
            monkeypatch.delenv(name)
    for name, value in env.items():
        if name.startswith("MEMORY_V4_"):
            monkeypatch.setenv(name, value)
    monkeypatch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "semantic")
    monkeypatch.setenv("MEMORY_V4_EMBED_MODEL", "held-synthetic")
    monkeypatch.setenv("MEMORY_V4_WORK_STATE", "1")
    monkeypatch.setattr(server, "_own_the_model", lambda: None)
    return tmp_path


def lexical(monkeypatch):
    """The profile of the Linux and Windows cells (no ML package): for every test here that needs no encoder."""
    monkeypatch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
    monkeypatch.delenv("MEMORY_V4_EMBED_MODEL")


class Running:
    def __init__(self, url, token):
        self.url = url
        self.client = httpx.Client(base_url=url, timeout=WAIT_S, trust_env=False,
                                   headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"})
        self.error = None

    def get(self, path):
        response = self.client.get(path)
        return response.status_code, response.json()

    def rpc(self, method, params=None, headers=None):
        response = self.client.post("/mcp/", headers=headers,
                                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        if response.status_code != 200:
            return response
        body = response.text
        data = next((line[5:] for line in body.splitlines() if line.startswith("data:")), body)
        return json.loads(data)["result"]

    def call(self, name, arguments=None, headers=None):
        made = self.rpc("tools/call", {"name": name, "arguments": arguments or {}}, headers)
        return made if isinstance(made, httpx.Response) else json.loads(made["content"][0]["text"])

    def until(self, reason, *, status=503):
        deadline = time.monotonic() + WAIT_S
        while time.monotonic() < deadline:
            code, body = self.get("/ready")
            if code == status and body["reason"] == reason:
                return body
            time.sleep(0.005)
        raise AssertionError(f"/ready never said {reason}: {code} {body}")


@contextmanager
def serving(*, warm=True, wait=True):
    port = ui.free_port()
    token = auth.read_token(OpsSettings.from_env().token_file)
    running = Running(f"http://127.0.0.1:{port}", token)

    def run():
        try:
            server._run_http("127.0.0.1", port, warm=warm)
        except BaseException as exc:  # noqa: BLE001 - read by the test
            running.error = exc
    thread = threading.Thread(target=run, daemon=True)
    running.thread, running.port = thread, port
    thread.start()
    try:
        deadline = time.monotonic() + WAIT_S
        while wait:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1) as probe:
                    probe.settimeout(WAIT_S)
                    probe.shutdown(socket.SHUT_WR)
                    assert probe.recv(1) == b""         # closed by the server too: a late loop no longer counts it
                    break
            except OSError:
                assert thread.is_alive() and time.monotonic() < deadline, running.error
                time.sleep(0.002)
        yield running
    finally:
        running.client.close()
        server._end_http_server()
        thread.join(WAIT_S)
        failure = sys.exc_info()[1]
        if failure is not None and running.error is not None:         # what ended the server, not only what its client saw
            failure.add_note(f"the server ended with {type(running.error).__name__}: {running.error}")
        assert not thread.is_alive()
        server.set_engine(None)
        server._startup = None          # the fake load may still be held: released by its fixture


# =============================================================================================== the order
def test_the_port_accepts_before_the_store_is_opened_and_the_store_before_the_model(environment, held, monkeypatch):
    order, opened = [], server._open_engine

    def open_engine(aborted):
        with socket.create_connection(("127.0.0.1", running_port[0]), timeout=5):
            order.append("port accepted")
        assert not (environment / "store").exists()             # nothing of the store touched yet
        order.append("store opening")
        try:
            return opened(aborted)
        finally:
            order.append("store open")
    running_port = []
    real = server._serve_http

    def serve(app, host, port, on_bound):
        running_port.append(port)
        return real(app, host, port, on_bound)
    monkeypatch.setattr(server, "_serve_http", serve)
    monkeypatch.setattr(server, "_open_engine", open_engine)
    monkeypatch.setattr(server, "_own_the_model", lambda: order.append("model copied"))
    with serving() as running:
        assert held.entered.wait(WAIT_S)
        order.append("model loading")
        running.until("retrieval_loading")
        held.release.set()
        assert running.until("ready", status=200)["engine_state"] == "ready"
    assert order == ["port accepted", "store opening", "store open", "model copied", "model loading"]


def test_a_second_server_fails_on_the_port_before_it_touches_the_store(environment, monkeypatch):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        monkeypatch.setattr(server, "_open_engine", lambda aborted: pytest.fail("the store is never opened"))
        with pytest.raises(SystemExit) as stopped:
            server._run_http("127.0.0.1", taken.getsockname()[1], warm=True)
    assert stopped.value.code == 3 and server._startup is None and not (environment / "store").exists()


@pytest.mark.parametrize("backend", ["sqlite_s1", "jsonl"])
def test_the_lexical_profile_and_jsonl_go_from_the_store_to_ready(environment, monkeypatch, backend):
    if backend == "sqlite_s1":
        lexical(monkeypatch)
    else:                                   # JSONL: the semantic profile, its encoder loaded while the store opens
        monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", backend)
        monkeypatch.setenv("MEMORY_V4_EMBED_MODEL", "hash")
        monkeypatch.setenv("MEMORY_V4_WORK_STATE", "0")
    with serving() as running:
        body = running.until("ready", status=200)
        assert body["engine_state"] == "ready" and "hits" in running.call("memory_search", {"query": "q"})


# ============================================================================== what each state answers
def test_everything_without_a_model_is_served_while_the_encoder_is_held(environment, held):
    """The acceptance criterion as an order: the encoder is held, so every answer below came before its end."""
    with serving() as running:
        assert held.entered.wait(WAIT_S)
        code, health = running.get("/health")
        assert code == 200 and health["ok"] is True and health["engine_loaded"] is True
        assert health["engine_state"] == "retrieval_loading"
        assert {"server", "transport", "pid", "writes", "version", "commit"} <= set(health)       # the 4.4.1 fields
        code, ready = running.get("/ready")
        assert (code, ready["ok"], ready["ready"], ready["reason"]) == (503, False, False, "retrieval_loading")
        assert len(running.rpc("tools/list")["tools"]) == len(server.TOOL_MODELS)
        for name, arguments in (("memory_search", {"query": "q"}), ("memory_get_context", {"query": "q"}),
                                ("memory_chat_save", {"messages": [{"role": "user", "content": "hello"}]}),
                                ("memory_add_facts", {"facts": [{"text": "A fact."}], "request_id": "r-1"})):
            assert running.call(name, arguments) == startup.refusal("engine_initializing") == {
                "ok": False, "code": "engine_initializing", "outcome": "not_started", "retryable": True,
                "error": "The memory engine is starting; nothing was executed. Try again in a few seconds."}, name
        created = running.call("memory_task_create", {"project": "p", "title": "Served", "request_id": "t-1"})
        assert created["ok"] is True and running.call("memory_task_list", {"project": "p"})["count"] == 1
        assert running.call("memory_status")["retrieval_ready"] is False
        assert not held.release.is_set()
        held.release.set()
        running.until("ready", status=200)
        assert running.call("memory_add_facts", {"facts": [{"text": "A fact."}], "request_id": "r-1"})["added"]
        assert held.loads == 1


def test_a_mutation_refused_while_loading_leaves_no_receipt_and_its_preflight_is_refused_too(environment, held):
    arguments = {"facts": [{"text": "A fact."}], "request_id": "r-2", "project": "p"}
    with serving() as running:
        assert held.entered.wait(WAIT_S)
        store = server._engine.store
        before = store._connection.total_changes
        assert running.call("memory_add_facts", arguments)["code"] == "engine_initializing"
        preflight = running.call("memory_request_status", {"operation": "memory_add_facts", "arguments": arguments})
        assert preflight == startup.refusal("engine_initializing")
        assert store._connection.total_changes == before
        assert store._connection.execute("SELECT count(*) FROM request_receipts WHERE request_id='r-2'").fetchone() == (0,)
        served = running.call("memory_request_status", {"operation": "memory_task_create", "arguments": {
            "project": "p", "title": "t", "request_id": "t-2"}})
        assert served["contract"] == "l3-v2"


@pytest.mark.parametrize("profile", ["semantic", "lexical"])
def test_before_the_store_is_open_every_call_is_refused_and_nothing_waits(environment, held, monkeypatch, profile):
    if profile == "lexical":
        lexical(monkeypatch)
    opening, go = threading.Event(), threading.Event()
    opened = server._open_engine

    def slow(aborted):
        opening.set()
        assert go.wait(WAIT_S)
        return opened(aborted)
    monkeypatch.setattr(server, "_open_engine", slow)
    with serving() as running:
        assert opening.wait(WAIT_S)
        assert running.get("/health")[1]["engine_state"] == "starting" and running.get("/health")[1]["engine_loaded"] is False
        assert running.get("/ready")[1]["reason"] == "starting"
        assert auth.health_ok(settings_of(running)) is False and auth.ready_ok(settings_of(running)) is False
        unknown = running.call("memory_task_create", {"project": "p", "title": "t", "request_id": "r"})
        assert (unknown["code"], unknown["outcome"], unknown["retryable"]) == ("engine_initializing", "unknown", True)
        assert "SAME request_id" in unknown["error"] and "executed." not in unknown["error"]
        for name, arguments in (("memory_task_list", {"project": "p"}), ("memory_request_status", {}),
                                ("memory_search", {"query": "q"}), ("memory_status", {})):
            assert running.call(name, arguments)["code"] == "engine_initializing", name
        assert running.call("memory_search", {"unknown": 1})["ok"] is False                # still validated first
        go.set()
        held.release.set()
        running.until("ready", status=200)
        assert auth.ready_ok(settings_of(running)) is True


def test_sixty_calls_while_loading_never_starve_ready(environment, held):
    with serving() as running:
        assert held.entered.wait(WAIT_S)
        with ThreadPoolExecutor(60) as pool:
            calls = [pool.submit(running.call, "memory_search", {"query": str(n)}) for n in range(60)]
            assert running.get("/ready")[1]["reason"] == "retrieval_loading"
            assert {call.result(WAIT_S)["code"] for call in calls} == {"engine_initializing"}
        assert not held.release.is_set()


@pytest.mark.parametrize("profile", ["semantic", "lexical"])
def test_ready_has_its_own_threads_when_every_worker_is_held(environment, held, monkeypatch, profile):
    """Tool calls may hold every worker thread of the process (here for real): ``/ready`` still answers."""
    if profile == "lexical":
        lexical(monkeypatch)
    held.release.set()
    entered, go = threading.Semaphore(0), threading.Event()

    def blocked(name, arguments):
        entered.release()
        assert go.wait(WAIT_S)
        return {"ok": True}
    with serving() as running:
        running.until("ready", status=200)
        monkeypatch.setattr(server, "dispatch", blocked)
        with ThreadPoolExecutor(60) as pool:
            calls = [pool.submit(running.call, "memory_search", {"query": "q"}) for _ in range(45)]
            for _ in range(40):                                # the default capacity of anyio's worker threads
                assert entered.acquire(timeout=WAIT_S)
            assert running.get("/ready")[0] == 200
            go.set()
            assert all(call.result(WAIT_S)["ok"] for call in calls)


# ================================================================================================ failures
def test_a_model_that_cannot_be_loaded_leaves_the_tasks_usable_and_is_tried_again_later(environment, held, monkeypatch):
    clock = [0.0]
    real = startup.EngineStartup
    monkeypatch.setattr(startup, "EngineStartup", lambda *a, **k: real(*a, **k, clock=lambda: clock[0]))
    held.fail = RuntimeError("synthetic failure, never shown")
    held.release.set()
    with serving() as running:
        body = running.until("retrieval_unavailable")
        assert body["engine_state"] == "failed" and running.get("/health")[0] == 200
        refused = running.call("memory_search", {"query": "q"})
        assert refused["code"] == "retrieval_unavailable" and refused["outcome"] == "not_started"
        assert "synthetic" not in json.dumps(refused)
        assert running.call("memory_task_create", {"project": "p", "title": "t", "request_id": "t"})["ok"] is True
        preflight = running.call("memory_request_status", {"operation": "memory_add_facts", "arguments": {
            "facts": [{"text": "x"}], "request_id": "r"}})
        assert preflight["code"] == "retrieval_unavailable" and held.loads == 1
        held.fail, clock[0] = None, startup.RETRY_S
        assert running.call("memory_search", {"query": "q"})["code"] == "retrieval_unavailable"      # starts the retry
        running.until("ready", status=200)
        assert "hits" in running.call("memory_search", {"query": "q"}) and held.loads == 2


@pytest.mark.parametrize("model", ["loading", "unavailable"])
def test_v5_a_defect_of_the_store_is_never_said_to_be_the_model_nor_a_backup_warning(environment, held, model):
    """Finding 4 of the review of v4: while the encoder loads, or after it failed, ``/ready`` proves the store at each
    answer (``store_checked``); a store that becomes defective meanwhile is said with its own reason, and the backup
    no longer downgrades it to a warning. v4 answered the state of the model without looking at the store."""
    import contextlib
    import sqlite3
    if model == "unavailable":
        held.fail = RuntimeError("synthetic failure, never shown")
        held.release.set()
    with serving() as running:
        if model == "loading":
            assert held.entered.wait(WAIT_S)
        state = "retrieval_loading" if model == "loading" else "retrieval_unavailable"
        body = running.until(state)
        assert body["store_checked"] is True
        settings = settings_of(running)
        assert backup._back_but_not_ready(settings) == state                 # the store proved: a warning
        with contextlib.closing(sqlite3.connect(environment / "store" / "store.sqlite3")) as db, db:
            db.execute("INSERT INTO store_metadata(key, value_json) VALUES('tampered', '[]')")
        body = running.until("store_integrity")
        assert body["store_checked"] is False and body["engine_state"] == ("retrieval_loading" if model == "loading"
                                                                          else "failed")
        assert backup._back_but_not_ready(settings) is None                  # a failure of the backup
        assert auth.ready_state(settings) == (503, "store_integrity", False)


def test_a_store_that_cannot_be_opened_ends_the_process_with_its_own_error(environment, monkeypatch):
    (environment / "store").mkdir()
    (environment / "store" / "store.sqlite3").write_bytes(b"not a database, not even close" * 100)
    with serving(wait=False) as running:
        running.thread.join(WAIT_S)
        assert not running.thread.is_alive()
    assert running.error is not None and not isinstance(running.error, SystemExit)
    with pytest.raises(type(running.error)):
        MemoryV4(config=Config.from_env())


# ================================================================================== the engine, without a server
def test_the_tools_said_to_need_no_model_really_need_none_and_the_others_do(environment, monkeypatch):
    monkeypatch.setattr(memory, "_make_embedder", lambda config: pytest.fail("no encoder may be built"))
    assert server.MODEL_FREE < set(server.TOOL_MODELS)
    arguments = {
        "memory_block_set": {"name": "n", "text": "t"}, "memory_search_occurrences": {"keyword": "k"},
        "memory_task_create": {"project": "p", "title": "t", "request_id": "1"}, "memory_task_list": {"project": "p"},
        "memory_task_get": {"project": "p", "task_id": "x"}, "memory_task_preview": {"project": "p"},
        "memory_task_update": {"project": "p", "task_id": "x", "expected_etag": "e", "patch": {}, "reason": "r",
                               "request_id": "2"},
        "memory_block_compare_and_set": {"project": "p", "scope": "project", "name": "project_state",
                                         "expected_etag": None, "text": "t", "reason": "r", "request_id": "3"},
        "memory_session_brief": {"mode": "detailed"}}
    engine = MemoryV4(config=Config.from_env(), defer_retrieval=True)
    server.set_engine(engine)
    try:
        for name in sorted(server.MODEL_FREE):
            answer = server.local_call(name, arguments.get(name, {}))
            assert answer.get("code") != "retrieval_unavailable" and "encoder" not in str(answer.get("error")), (name, answer)
        assert not engine._retrieval_ready
        engine._retrieval_loading = True
        needing = {"memory_search": {"query": "q"}, "memory_get_context": {"query": "q"}, "memory_timeline": {"query": "q"},
                   "memory_chat_save": {"messages": [{"role": "user", "content": "c"}]},
                   "memory_add_facts": {"facts": [{"text": "f"}]}, "memory_forget": {"item_id": "x", "reason": "r"}}
        for name, given in needing.items():
            assert server._needs_model(name, server.TOOL_MODELS[name](**given))
        assert {"memory_search", "memory_get_context", "memory_chat_save", "memory_add_facts"} <= {
            name for name, given in needing.items() if server.local_call(name, given).get("code") == "engine_initializing"}
        engine._retrieval_loading = False
    finally:
        server.set_engine(None)
    for name, given, expected in (("memory_add_facts", {"mode": "preview"}, False), ("memory_add_facts", {}, True),
                                  ("memory_timeline", {"view": "changes"}, False), ("memory_timeline", {}, True),
                                  ("memory_session_brief", {"mode": "detailed", "focus_query": "q"}, True),
                                  ("memory_session_brief", {}, False), ("memory_request_status", {}, False),
                                  ("memory_consolidate", {}, True), ("unknown", {}, True)):
        assert server._needs_model(name, given) is expected, (name, given)


class WatchedEncoder(HashEmbedder):
    """Proves, while it encodes, that another thread can take the engine lock."""
    model_name = "held-synthetic"
    engine, groups, free = None, [], []

    def encode(self, texts):
        type(self).groups.append(list(texts))
        if self.engine is not None and len(texts) > 1:
            def probe():
                taken = self.engine._lock.acquire(timeout=5)
                self.free.append(taken)
                if taken:
                    self.engine._lock.release()
            thread = threading.Thread(target=probe)
            thread.start()
            thread.join()
        return super().encode(texts)


@pytest.mark.parametrize("multi_vector", [False, True])
def test_the_background_load_gives_the_vectors_of_the_synchronous_one_without_holding_the_lock(tmp_path, monkeypatch,
                                                                                               multi_vector):
    monkeypatch.setattr(memory, "_make_embedder", lambda config: WatchedEncoder(dim=32))
    made = {}
    for way in ("ensure_retrieval", "load_retrieval"):
        config = Config(data_dir=str(tmp_path / way), store_backend="sqlite_s1", work_state=True,
                        embed_model="held-synthetic", multi_vector=multi_vector, chunk_tokens=8, chunk_overlap=2)
        with MemoryV4(config=config) as engine:
            for n in range(6):
                engine.add_episode(f"Synthetic sentence number {n} " + "with many different words " * n, project="p",
                                   item_id=f"i{n}", event_time=1000.0 + n)
            with engine.store.transaction():
                engine.store.write("embedding_cache", "DELETE FROM embedding_cache", ())
        WatchedEncoder.groups, WatchedEncoder.free = [], []
        with MemoryV4(config=config) as engine:
            WatchedEncoder.engine = engine if way == "load_retrieval" else None
            getattr(engine, way)()
            WatchedEncoder.engine = None
            assert engine._retrieval_ready and engine._prefetched == {} and not engine._retrieval_loading
            groups = list(WatchedEncoder.groups)
            hits = [(hit.item.id, hit.score) for hit in engine.search("number 4 words", project="p", top_k=5)]
            rows = engine.store._connection.execute(
                "SELECT cache_key, vector FROM embedding_cache ORDER BY cache_key").fetchall()
            ids, vectors = engine.vector_index.export()
            made[way] = (groups, hits, len(rows), dict(zip(ids, [vector.tobytes() for vector in np.asarray(vectors)])))
    assert made["ensure_retrieval"] == made["load_retrieval"]
    assert WatchedEncoder.free and all(WatchedEncoder.free)


def test_an_opening_that_is_aborted_releases_the_lease_and_leaves_no_side_file(tmp_path):
    config = Config.lexical(data_dir=str(tmp_path / "s"))
    with MemoryV4(config=config) as engine:
        for n in range(5):
            engine.add_episode(f"Synthetic episode {n}", project="p")
    seen = []
    with pytest.raises(startup.OpeningAborted):
        MemoryV4(config=config, aborted=lambda: seen.append(1) or len(seen) > 3)
    assert len(seen) == 4 and not [path.name for path in (tmp_path / "s").iterdir() if path.name.endswith(("-wal", "-shm"))]
    with MemoryV4(config=config) as engine:
        assert len(list(engine.store.all(False))) == 5


# ======================================================================================= the expected store (C)
def test_a_request_meant_for_another_store_is_refused_before_any_execution(environment, monkeypatch):
    lexical(monkeypatch)
    header = http_security.EXPECTED_STORE_HEADER
    tool, arguments = "memory_task_create", {"title": "t", "project": "p", "request_id": "b-1"}
    with serving() as running:
        running.until("ready", status=200)
        identity = server._engine.store.meta["store_instance_id"]
        before = server._engine.store._connection.total_changes
        other = running.call(tool, arguments, {header: http_security.store_digest("another store")})
        assert other.status_code == 412 and other.json() == {"error": "store_mismatch", "outcome": "not_started"}
        assert identity not in other.text
        for value in ("", identity, "A" * 64, "0" * 63):
            assert running.call(tool, arguments, {header: value}).status_code == 400
        twice = running.client.post("/mcp/", json={}, headers=[(header, http_security.store_digest(identity))] * 2)
        assert twice.status_code == 400
        assert server._engine.store._connection.total_changes == before
        said = http_security.EXPECTED_STORE_CONTRACT_HEADER
        assert other.headers[said] == twice.headers[said] == running.client.get("/health").headers[said] == "sha256-v1"
        assert said not in httpx.get(running.url + "/health", trust_env=False).headers              # no token: nothing
        right = {header: http_security.store_digest(identity)}
        assert running.call(tool, arguments, right)["ok"] is True
        assert running.call(tool, {**arguments, "request_id": "b-2"})["ok"] is True      # absent: unchanged


@pytest.mark.parametrize("backend", ["sqlite_s1", "jsonl"])
def test_a_correction_refused_by_the_engine_after_the_send_is_closed_by_the_relay(environment, monkeypatch, backend):
    """Asked by Lot 1 (``empty_validity_window`` has the same form): the REAL relay and server, a refusal decided after
    the preflight (``not_started``). It stayed ``blocked``: 4.4.1, and here JSONL when its reservation is already
    written, where a part may have been applied."""
    import anyio
    from memory_os_v4.ops import relay
    if backend == "sqlite_s1":
        lexical(monkeypatch)
    else:
        monkeypatch.setenv("MEMORY_V4_EMBED_MODEL", "hash")
    monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", backend)
    monkeypatch.setenv("MEMORY_V4_WORK_STATE", "1" if backend == "sqlite_s1" else "0")
    # SQLite: an unknown revision, rolled back; JSONL: a legacy replacement without a reason, after the reservation.
    refused = ({"facts": [{"text": "A fact."}], "mode": "apply", "expected_revisions": {"missing": "a" * 64}}
               if backend == "sqlite_s1" else
               {"facts": [{"text": "A fact.", "replaces": ["missing"]}]})

    async def scenario(settings):
        async with anyio.create_task_group() as group:
            rel, durable, state, init = await relay.start_upstream(settings, group)
            try:
                with anyio.fail_after(WAIT_S):
                    call = {"project": "p", "request_id": "c-1", **refused}
                    answer = json.loads((await durable.call("memory_add_facts", call)).content[0].text)
                    local = (await durable.call("memory_request_status", {})).structuredContent
                    follow = json.loads((await durable.call("memory_add_facts", {
                        "project": "p", "request_id": "c-2", "facts": [{"text": "Another."}]})).content[0].text)
                    return answer, local["unresolved_count"], local["connection"]["expected_store"], follow
            finally:
                durable.close()
                await rel.aclose()
    with serving() as running:
        running.until("ready", status=200)
        answer, unresolved, guarantee, follow = anyio.run(scenario, settings_of(running))
    assert answer["ok"] is False and guarantee == "enforced" and len(follow["added"]) == 1
    if backend == "sqlite_s1":
        assert answer["outcome"] == "not_started" and unresolved == 0
    else:
        assert unresolved == 1


def test_the_store_is_compared_again_by_the_engine_that_executes(environment, monkeypatch):
    """The transport could not compare (the store was not open yet): the dispatch does, before any execution."""
    lexical(monkeypatch)
    token = server._expected_store.set(http_security.store_digest("another store"))
    try:
        answer = server.local_call("memory_block_set", {"name": "n", "text": "t", "project": "p"})
        assert answer["code"] == "store_mismatch" and answer["outcome"] == "not_started"
        assert not any(server._engine.blocks.all(project="p").values())
    finally:
        server._expected_store.reset(token)
        server.set_engine(None)


# =================================================================================== who waits for the server
def settings_of(running):
    import dataclasses
    return dataclasses.replace(OpsSettings.from_env(), url=running.url + "/mcp/")


@pytest.mark.parametrize("ready,health,expected", [
    ((200, {"reason": "ready"}), None, True),
    ((200, {"reason": "ready_work_only"}), None, True),
    ((503, {"reason": "build_unqualified"}), None, True),
    ((404, None), (200, {"ok": True}), True),                                    # older than /ready
    ((404, None), (-1, None), False),
    ((503, {"reason": "engine_not_loaded"}), (200, {"ok": True}), True),         # started without --warm
    ((503, {"reason": "engine_not_loaded"}), (500, None), False),
    ((503, {"reason": "starting"}), (200, {"ok": True}), False),
    ((503, {"reason": "retrieval_loading"}), (200, {"ok": True}), False),
    ((503, {"reason": "retrieval_unavailable"}), (200, {"ok": True}), False),
    ((503, {"reason": "store_integrity"}), (200, {"ok": True}), False),
    ((503, None), (200, {"ok": True}), False),
    ((-1, None), (200, {"ok": True}), False),
])
def test_ready_ok_judges_every_version_of_the_server(environment, monkeypatch, ready, health, expected):
    settings = OpsSettings.from_env()

    def http_get(url, given, timeout=3.0):
        status, body = ready if url.endswith("/ready") else health or pytest.fail("/health not needed")
        return status, b"" if body is None else json.dumps(body).encode()
    monkeypatch.setattr(auth, "http_get", http_get)
    assert auth.ready_ok(settings) is expected


def test_health_ok_and_the_backup_wait_follow_the_store_and_the_engine(environment, monkeypatch):
    answers = {"/health": (200, b'{"ok": true, "engine_state": "starting"}'), "/ready": (503, b'{"reason": "starting"}')}
    monkeypatch.setattr(auth, "http_get", lambda url, *a, **k: answers["/" + url.rsplit("/", 1)[1]])
    settings = OpsSettings.from_env()
    assert auth.health_ok(settings) is False
    answers["/health"] = (200, b'{"ok": true}')                                   # a 4.4.1 server
    assert auth.health_ok(settings) is True
    waits = []

    def pause(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            answers["/ready"] = (200, b'{"reason": "ready"}')
    monkeypatch.setattr(backup.time, "sleep", pause)
    assert backup._wait_healthy(settings, timeout=60) is True and len(waits) == 3
    monkeypatch.setattr(backup.time, "time", iter([0.0, 0.0, 61.0]).__next__)
    answers["/ready"] = (503, b'{"reason": "retrieval_loading"}')
    assert backup._wait_healthy(settings, timeout=60) is False


# ======================================================================================= stopped at each phase
CHILD = r"""
import os, sys, threading, time
from memory_os_v4 import memory, server
phase = sys.argv.pop(1)
def say(word):
    print(word, flush=True)
if phase == "store":
    real = memory.lexical_index_tokens
    def slow(item, config):
        if threading.current_thread().name == "memory-os-startup":
            say("IN store")
            time.sleep(0.02)                    # the store is being read: the stop is seen at the next item
        return real(item, config)
    memory.lexical_index_tokens = slow
if phase == "probe":                            # v5: the integrity checks of the opening, as long as a huge store's
    from memory_os_v4 import sqlite_store
    checked = sqlite_store.SQLiteStore.check_integrity
    def endless(self):
        if threading.current_thread().name == "memory-os-startup":
            say("IN probe")
            self._connection.execute("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) "
                                     "SELECT count(*) FROM n").fetchone()
        return checked(self)
    sqlite_store.SQLiteStore.check_integrity = endless
def own():
    if phase == "copy":
        say("IN copy")
        time.sleep(0.3)                         # finished, never interrupted: its staging folder is its own to clean
        say("copied")
server._own_the_model = own
if phase == "reading":                          # v6: the items of a JSONL store, as long as a huge log's
    from memory_os_v4 import store
    built = store.MemoryItem.from_dict.__func__
    def item(cls, record):
        say("IN reading")
        time.sleep(0.1)
        return built(cls, record)
    store.MemoryItem.from_dict = classmethod(item)
if phase in ("blocks", "facets", "indexes"):    # v7: the other parts of an opening, as long as a huge store's
    from memory_os_v4 import blocks, facets
    owner, name = {"blocks": (blocks, "Block"), "facets": (facets.FacetIndex, "add"),
                   "indexes": (memory, "lexical_index_tokens")}[phase]
    built_ = getattr(owner, name)
    def slowly(*args, **kwargs):
        if phase != "indexes" or server._startup.state == "retrieval_loading":
            say("IN " + phase)
            time.sleep(0.1)
        return built_(*args, **kwargs)
    setattr(owner, name, slowly)
if phase in ("model", "jsonl"):
    def make(config):
        say("IN " + phase)
        time.sleep(3600)                        # a native load: nothing can interrupt it
    memory._make_embedder = make
elif phase in ("copy", "ready", "indexes"):
    from memory_os_v4.embed import HashEmbedder
    memory._make_embedder = lambda config: HashEmbedder(dim=16)
if phase == "ready":
    run = server.startup.EngineStartup._run
    def announced(self):
        run(self)
        say("IN ready " + self.state)
    server.startup.EngineStartup._run = announced
server.run()
"""


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals; Windows: Ctrl+Break, test_w7fix4_windows_430.py (CI)")
@pytest.mark.parametrize("phase", ["store", "copy", "model", "ready", "probe", "jsonl", "reading", "blocks", "facets", "indexes"])
def test_a_stop_signal_at_each_phase_ends_cleanly_with_the_lease_released(environment, monkeypatch, phase):
    """v5 (finding 6 of the review of v4): ``probe``, the integrity checks of a SQLite store as it opens, and
    ``jsonl``, the native load of the encoder of a JSONL store, which v4 waited for without any bound (the engine lock
    held by the whole constructor): now within ``STOP_WAIT_S``, the lease released, nothing of the store left open.
    v6: ``reading``, the log of a JSONL store being read (20 s here), which v5 read to its end under the lease. v7: the
    blocks, the facets, and the indexes that the loaded encoder installs under the engine lock. ``test_opening_450``
    sweeps every line of an opening; here is what the whole process makes of it."""
    if phase in ("store", "ready", "probe", "facets"):
        lexical(monkeypatch)
        config = Config.from_env
    elif phase in ("jsonl", "reading", "blocks"):     # semantic, its encoder loaded as the store opens
        monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", "jsonl")
        monkeypatch.setenv("MEMORY_V4_EMBED_MODEL", "hash")
        monkeypatch.setenv("MEMORY_V4_WORK_STATE", "0")

        def config():
            return Config(data_dir=str(environment / "store"), store_backend="jsonl", embed_model="hash")
    else:                                   # "copy" and "model" exist in the semantic profile only
        def config():
            return Config(data_dir=str(environment / "store"), store_backend="sqlite_s1", work_state=True,
                          embed_model="hash")
    with MemoryV4(config=config()) as engine:
        for n in range(200):
            engine.add_episode(f"Synthetic episode {n}", project="p", item_id=f"i{n}")
    if phase == "blocks":
        with (environment / "store" / "blocks.jsonl").open("a", encoding="utf-8") as stream:
            stream.writelines(json.dumps({"name": f"b{n}", "text": "t", "updated_at": 1.0, "project": "p"}) + "\n"
                              for n in range(200))
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ui.SRC), os.environ.get("PYTHONPATH", "")])}
    port = ui.free_port()
    process = subprocess.Popen([sys.executable, "-B", "-c", CHILD, phase, "--transport", "http", "--port", str(port),
                                "--warm"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = process.stdout.readline()
        assert line.startswith("IN " + phase), line + process.stderr.read()
        process.send_signal(signal.SIGTERM)
        sent = time.monotonic()
        out, err = process.communicate(timeout=WAIT_S)          # bounded: the held model alone would last an hour
        elapsed = time.monotonic() - sent
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    assert process.returncode == 0, err
    assert "Traceback" not in err, err
    assert ("copied" in out) is (phase == "copy")
    assert phase not in ("probe", "jsonl", "reading", "blocks", "facets", "indexes") or elapsed < startup.STOP_WAIT_S, elapsed
    assert not [path.name for path in (environment / "store").iterdir() if path.name.endswith(("-wal", "-shm", "-journal"))]
    with MemoryV4(config=config()) as engine:             # the lease is free, the store intact
        assert len(list(engine.store.all(False))) == 200 and engine.store.check_integrity()
