"""4.5.0, Lot 3: a read writes nothing, and what it counts is not lost.

- Every tool whose annotation says ``readOnlyHint`` is called 100 times on a real store: ``total_changes``, the rows of
  every table and the logical digest of the database do not move, nor do the bytes of the JSONL files.
- The accesses wait in memory and are stored by the next mutation, apart from the versions: no version, no receipt, and
  the same counts after a restart, after a mutation that fails, and over a store whose counts 4.4.1 put in the versions.
- ``consolidate`` and the ranking are those of 4.4.1 for the same calls (``access_reference_450``, sealed from f34b852).
- Two orders of ties, and no third one unnoticed: by id in what a score ranks, by ``store.item_order`` in what follows the
  store. Each surface is played, and an undeclared sort, reader of the store or tool fails. When the raw scores of every
  channel differ, the ranking is that of 4.4.1 (``ranking_441_v1.json``, sealed from f34b852), by every option and cut
  (``ranking_paths_450``, ``paths_441_v1.json``) but the exceptions that ``test_pure_reads_jsonl_450`` plays. A third
  order, the first write, is for the neighbours of a document alone.
- 60 reads during a mutation see the store before or after it, never in between, and take no write lock.

Lexical SQLite here; ``test_pure_reads_jsonl_450`` runs this module on JSONL and on the hash encoder (faiss). Threads, no
child process, no port.
"""
from __future__ import annotations

import ast
from collections import Counter
import contextlib
import dataclasses
import hashlib
import json
from pathlib import Path
import random
import re
import shutil
import sqlite3
import sys
import threading
import time

import pytest

import access_reference_450 as golden
import ranking_paths_450 as ways
from memory_os_v4 import MemoryV4, server
from memory_os_v4.maintenance import READ_OPERATIONS
from memory_os_v4.ops.storecheck import check_files
from memory_os_v4.store import MemoryItem, item_order
from memory_os_v4.tool_annotations import TOOL_ANNOTATIONS

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pure_reads" / "reference_441_v1.json"
FIXTURE_SHA256 = "3fdca4e13c64d2781c2b3ce1efcd67c051184ecfe1249bd7a959db7dd8e34b1d"
PORTABLE = FIXTURE.with_name("reference_441_portable_v1.json")
PORTABLE_SHA256 = "1d336c2e55fbad2ce99f8325f7420e1686464dfd68f4804fd97dc0482cde8dbc"
PATHS_441 = FIXTURE.with_name("paths_441_v1.json")
PATHS_441_SHA256 = "d58f865c48dca0d8eb53f2d45dd2ebadb74ede697de2cd8ba9106655fd0f9563"
RANKING = FIXTURE.with_name("ranking_441_v1.json")
RANKING_SHA256 = "b85fc67d889e04ed36d0f7ddfcb0cd80bd4dee804fde27c7d66dc7a2497a2264"
READ_ONLY = sorted(name for name, hints in TOOL_ANNOTATIONS.items() if hints["readOnlyHint"])
COUNTING = {"memory_search", "memory_get_context", "memory_timeline", "memory_session_brief"}    # they count accesses


@pytest.fixture
def backend():
    return "lexical"


@pytest.fixture
def opened(tmp_path, monkeypatch, backend):
    """``opened(**options)``: an engine on the store of the test (again: the same store), closed at the end."""
    engines = []

    def build(directory=None, **options):
        options.setdefault("maintenance_mode", "apply")
        base = golden.config(directory or tmp_path / "store", backend)
        for key, value in options.items():
            setattr(base, key, value)
        engine = MemoryV4(config=base)
        engines.append(engine)
        monkeypatch.setattr(server, "_engine", engine)
        return engine

    yield build
    for engine in engines:
        engine.close()


def call(name, /, **arguments):
    return server.local_call(name, arguments)      # also from the threads of a test, which name no caller of their own


def ok(name, /, **arguments):
    result = call(name, **arguments)
    assert result.get("ok") is not False and "error" not in result, (name, result)
    return result


def seed():
    ok("memory_add_facts", project="p", facts=[
        {"text": f"The billing cluster case {i} is open.", "item_id": f"f{i}", "event_time": f"2026-01-0{i}T00:00:00Z"}
        for i in range(1, 6)])
    ok("memory_block_set", project="p", name="project_state", text="State of p.")


def stored(engine) -> dict:
    """What is on disk: the rows of every table, in order, and the SQLite counters; or the bytes of every file."""
    if engine.config.store_backend == "jsonl":
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(engine.data_dir.iterdir())}
    with sqlite3.connect(f"file:{engine.store.db_path}?mode=ro", uri=True) as db:      # another connection: committed only
        tables = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        rows = {table: db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall() for table in tables}
    db.close()
    return {"counts": {table: len(values) for table, values in rows.items()}, "total_changes":
            engine.store._connection.total_changes, "in_transaction": engine.store._connection.in_transaction,
            "digest": hashlib.sha256(repr(sorted(rows.items())).encode()).hexdigest()}


def access(engine) -> dict:
    return {item.id: (item.access_count, item.last_accessed) for item in engine.store.all() if item.access_count}


def versions(engine, item_id="f1") -> int:
    if engine.config.store_backend == "jsonl":
        lines = (engine.data_dir / "items.jsonl").read_text(encoding="utf-8").splitlines()
        return sum(json.loads(line)["id"] == item_id for line in lines)
    return len(engine.store.history(item_id))


def killed(engine, target: Path) -> Path:
    """The store as a process that dies NOW leaves it: the files as they are, no close, no flush. (The -shm is only an
    index of the WAL, which SQLite rebuilds: left empty, its locked bytes cannot be copied on Windows.)"""
    target.mkdir()
    for path in engine.data_dir.iterdir():
        if path.name.endswith("-shm"):
            (target / path.name).touch()
        elif path.name != "writer.lock":
            shutil.copyfile(path, target / path.name)
    return target


def reading_calls(engine) -> dict:
    """Every read-only tool, in each of its forms (``READ_ONLY`` must be covered), and calls that are refused."""
    calls = {
        "memory_search": [{"query": "billing cluster", "project": "p"},
                          {"query": "billing", "project": "*", "queries": ["open case"], "at_time": "2026-01-03"}],
        "memory_get_context": [{"query": "billing cluster", "project": "p"}],
        "memory_timeline": [{"query": "billing", "project": "p"}],
        "memory_session_brief": [{"project": "p"}, {"project": "p", "mode": "detailed", "focus_query": "billing"}],
        "memory_block_get": [{"project": "p"}, {"project": "p", "name": "project_state"}, {"scope": "global"}],
        "memory_list_documents": [{"project": "p"}],
        "memory_search_occurrences": [{"project": "p", "keyword": "billing"}],
        "memory_status": [{}, {"project": "p"}],
        "memory_open_dashboard": [{"project": "p"}],
        "memory_list_items": [{"project": "p"}, {"project": "p", "ids": ["f1"]}],
        "memory_request_status": [{}, {"operation": "memory_block_set", "arguments": {
            "project": "p", "name": "project_state", "text": "x", "request_id": "r"}}, {
                "request_id": "r", "scope": '["project", "p"]', "operation": "memory_block_set",
                "raw_args_sha256": "0" * 64, "store_instance_id": engine.store.meta["store_instance_id"]}],
        "memory_task_get": [{"project": "p", "task_id": "00000000-0000-4000-8000-000000000000"}],
        "memory_task_list": [{"project": "p"}],
        "memory_task_preview": [{"project": "p"}],
    }
    if engine.config.store_backend != "jsonl":
        created = ok("memory_task_create", project="p", request_id="task-1", title="A task.",
                     task_id="11111111-1111-4111-8111-111111111111")
        assert created["task_id"].startswith("1111")
        calls["memory_task_get"].append({"project": "p", "task_id": created["task_id"]})
        calls["memory_timeline"].append({"project": "p", "view": "changes"})
    return calls


# ---------------------------------------------------------------------------------------- nothing is written
def test_100_calls_of_each_read_only_tool_write_nothing(opened, backend):
    engine = opened(work_state=backend != "jsonl_hash")
    seed()
    calls = reading_calls(engine)
    assert sorted(calls) == READ_ONLY and READ_OPERATIONS == set(READ_ONLY)
    before = stored(engine)
    for name in READ_ONLY:
        counted = sum(count for count, _ in access(engine).values())
        for turn in range(100):
            result = call(name, **calls[name][turn % len(calls[name])])
            assert isinstance(result, dict)
        assert stored(engine) == before, name
        # The proof is not empty: the reads that count accesses did count them, the others did not.
        assert (sum(count for count, _ in access(engine).values()) > counted) == (name in COUNTING), name
    receipts = len(engine.requests.records)
    for bad in ({"query": ""}, {"query": "billing", "unknown": 1}, {"query": "billing", "request_id": "r"}):
        assert "error" in call("memory_search", **bad)                  # a read has no request_id: refused, as before
    assert stored(engine) == before and len(engine.requests.records) == receipts


def test_a_request_id_given_to_the_engine_for_a_read_is_not_recorded(opened):
    """Only a Python caller can: the read runs again, no receipt, hence no conflict (4.4.1 recorded one in read_write)."""
    engine = opened()
    seed()
    before, seen = stored(engine), []
    for payload in ({"query": "a"}, {"query": "a"}, {"query": "b"}):
        engine.execute_request("memory_search", "s", payload, "same-id", lambda: seen.append(1) or {"n": len(seen)})
    assert len(seen) == 3 and stored(engine) == before


def test_a_read_only_window_serves_the_reads_and_its_close_writes_nothing(opened, tmp_path):
    engine = opened()
    seed()
    engine.close()
    engine = opened(write_mode="read_only")
    before = stored(engine)
    first = ok("memory_search", query="billing", project="p")["hits"]
    assert first and ok("memory_search", query="billing", project="p")["hits"] == first
    assert call("memory_block_set", project="p", name="x", text="y")["code"] == "maintenance_window"
    assert access(engine) and stored(engine) == before
    engine.close()
    engine = opened()
    assert access(engine) == {}                                         # declared: a frozen window keeps no count


# --------------------------------------------------------------------------------- the accesses, and their storage
def test_reads_then_a_mutation_store_the_counts_and_no_version(opened):
    engine = opened()
    seed()
    for _ in range(3):
        ok("memory_search", query="billing cluster", project="p", top_k=5)
    counted = access(engine)
    assert {count for count, _ in counted.values()} == {3} and len(counted) == 5
    ok("memory_block_set", project="p", name="project_state", text="Another mutation.")
    assert [versions(engine, f"f{i}") for i in range(1, 6)] == [1] * 5          # 4.4.1: one more version per item read
    if engine.config.store_backend != "jsonl":
        rows = dict(engine.store._connection.execute("SELECT key,value_json FROM store_metadata WHERE key LIKE 'access:%'"))
        assert {key: tuple(json.loads(value).values()) for key, value in rows.items()} == {
            "access:" + item_id: value for item_id, value in counted.items()}
        before = engine.store._connection.total_changes
        ok("memory_block_set", project="p", name="project_state", text="No read in between.")
        writes = engine.store._connection.total_changes - before
        ok("memory_search", query="billing cluster", project="p", top_k=1)
        before = engine.store._connection.total_changes
        ok("memory_block_set", project="p", name="project_state", text="One item read in between.")
        assert engine.store._connection.total_changes - before == writes + 1            # one small row, not the rest
    counted = access(engine)
    engine.close()
    assert access(opened()) == counted


def test_a_new_version_of_an_item_keeps_the_count_of_its_previous_version(opened):
    """The versions never repeat a count stored apart: no write has to change both (JSONL has no transaction)."""
    engine = opened()
    seed()
    ok("memory_search", query="billing cluster", project="p")
    ok("memory_forget", project="p", item_id="f1", reason="Obsolete.")
    ok("memory_search", query="billing cluster", project="p")
    expected = access(engine)
    assert expected["f1"][0] == 1 and expected["f2"][0] == 2
    record = (engine.store.raw_history("f1") if engine.config.store_backend != "jsonl" else [
        row for row in map(json.loads, (engine.data_dir / "items.jsonl").read_text().splitlines()) if row["id"] == "f1"])[-1]
    assert record["deleted"] is True and (record["access_count"], record["last_accessed"]) == (0, None)
    engine.close()
    assert access(opened()) == expected


def test_a_clean_close_after_reads_only_keeps_the_counts(opened):
    engine = opened()
    seed()
    engine.close()
    engine = opened()
    ok("memory_search", query="billing cluster", project="p")
    counted, version = access(engine), versions(engine)
    assert counted
    engine.close()
    engine = opened()
    assert access(engine) == counted and versions(engine) == version


def test_a_sudden_stop_loses_the_accesses_not_stored_yet_and_nothing_else(opened, tmp_path):
    engine = opened()
    seed()
    ok("memory_search", query="billing cluster", project="p")
    ok("memory_block_set", project="p", name="project_state", text="Stores the first search.")
    kept = access(engine)
    for _ in range(4):
        ok("memory_search", query="billing cluster", project="p")
    assert all(access(engine)[item_id][0] == count + 4 for item_id, (count, _) in kept.items())
    everything = {item.id: item.text for item in engine.store.all()}
    engine = opened(killed(engine, tmp_path / "killed"))
    assert access(engine) == kept and {item.id: item.text for item in engine.store.all()} == everything
    assert engine.blocks.get("project_state", project="p") == "Stores the first search."


def test_a_mutation_that_fails_keeps_the_accesses_of_the_reads_before_it(opened, backend, monkeypatch):
    """4.4.1 had stored them with each read; the accesses counted INSIDE the failed mutation go with it."""
    engine = opened()
    seed()
    ok("memory_search", query="billing cluster", project="p")
    ok("memory_block_set", project="p", name="project_state", text="Stored.")
    ok("memory_search", query="billing cluster", project="p")
    counted = access(engine)

    def refuse(*_, **__):
        raise OSError("injected")
    with monkeypatch.context() as patch:
        patch.setattr(engine, "forget", refuse)                         # after the search by which the tool picks its item
        assert "injected" in call("memory_forget", project="p", query="billing cluster", confirm=True,
                                  reason="Obsolete.")["error"]
    if backend != "jsonl_hash":                                         # JSONL has no rollback: the count stays (4.4.1)
        assert access(engine) == counted
        for point in ("before_begin", "after_begin", "before_access", "after_access", "before_commit"):
            def fault(label, point=point):
                if label == point:
                    raise OSError("injected at " + point)
            engine.store.fault_hook = fault
            assert "injected" in call("memory_block_set", project="p", name="project_state", text="Never.")["error"]
            engine.store.fault_hook = None
            assert access(engine) == counted, point
    counted = access(engine)
    ok("memory_block_set", project="p", name="project_state", text="Written at last.")
    engine.close()
    assert access(opened()) == counted


def test_the_counts_that_441_wrote_in_the_versions_are_taken_over(opened):
    engine = opened()
    engine.store.append(MemoryItem(id="old", kind="fact", text="The billing cluster of 4.4.1.", project="p",
                                   access_count=7, last_accessed=1.7e9))
    engine.close()
    engine = opened()
    assert access(engine) == {"old": (7, 1.7e9)}
    ok("memory_search", query="billing cluster", project="p")
    assert access(engine)["old"][0] == 8
    ok("memory_block_set", project="p", name="x", text="y")
    # 4.4.1 again (a rollback): it sees the 7 of the version, counts 2 more and writes them in a new version.
    record = MemoryItem.from_dict({**engine.store.get("old").to_dict(), "access_count": 9, "last_accessed": 4e9})
    engine.close()
    if engine.config.store_backend == "jsonl":
        with (engine.data_dir / "items.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record.to_dict()) + "\n")
    else:
        with sqlite3.connect(engine.store.db_path) as db:
            raw = json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            db.execute("INSERT INTO item_versions VALUES('old',2,?,?,0)", (raw, hashlib.sha256(raw.encode()).hexdigest()))
            db.execute("UPDATE items SET current_revision=2 WHERE id='old'")
        db.close()
    assert access(opened()) == {"old": (10, 4e9)}                       # 7 + 2 by 4.4.1 + 1 by 4.5.0: none lost


def test_a_damaged_access_count_never_passes_for_a_valid_one(opened, backend):
    engine = opened()
    seed()
    ok("memory_search", query="billing cluster", project="p")
    engine.close()
    for damaged in ('{"count":0,"last":null}', '{"count":true,"last":1}', '{"count":2,"last":"x"}', "[]", "{"):
        if backend == "jsonl_hash":                                     # rebuilt by use: the memories do not depend on it
            (engine.data_dir / "access.json").write_text('{"f1":' + damaged + "}")
            engine = opened()
            assert access(engine) == {} and len(engine.store.all()) == 5
            engine.close()
            continue
        with sqlite3.connect(engine.store.db_path) as db:
            db.execute("UPDATE store_metadata SET value_json=? WHERE key='access:f1'", (damaged,))
        db.close()
        with pytest.raises(ValueError):                                 # SQLite refuses a damaged document, as for others
            opened()


# ----------------------------------------------------------------------------------------- the results of 4.4.1
@pytest.mark.parametrize("maths", ["decimal", "c-library"] if sys.platform == "darwin" else ["decimal"])
def test_consolidate_and_the_ranking_are_those_of_441(tmp_path, backend, maths):
    """To the last bit, on every system, under functions of ``math`` that are the same everywhere; under those of the C
    library too on macOS, where the first document was sealed."""
    portable = maths == "decimal"
    data = (PORTABLE if portable else FIXTURE).read_bytes()
    assert hashlib.sha256(data).hexdigest() == (PORTABLE_SHA256 if portable else FIXTURE_SHA256)
    sealed = json.loads(data)
    assert sealed.get("math") == ("decimal" if portable else None)
    assert golden.fixture_bytes(sealed) == data
    assert (sealed["base"], sealed["seed"], sealed["steps"]) == ("f34b852", golden.SEED, golden.STEPS)
    expected = sealed["backends"][backend]
    # The sequence is worth something: the maintenance changed items, accesses counted, mutations failed, restarts.
    assert len(expected["applied"]) >= 8 and min(expected["applied"]) > 0 and expected["accesses"] > 500
    assert expected["failed"] >= 3 and expected["restarts"] >= 3
    with golden.DecimalMath() if portable else contextlib.nullcontext() as functions:
        actual = golden.reference(tmp_path, backend)
    assert not portable or min(functions.calls.values()) > 0, functions.calls      # they were really those of the engine
    for step, (found, wanted) in enumerate(zip(actual["trace"], expected["trace"], strict=True)):
        assert found == wanted, f"step {step}"
    assert json.loads(json.dumps(actual)) == expected


# --------------------------------------------------------------------------------------------- reads and a mutation
@pytest.mark.parametrize("outcome", ["committed", "rolled_back"])
def test_60_reads_during_a_mutation_see_a_committed_state_and_take_no_write_lock(opened, backend, outcome):
    if backend == "jsonl_hash" and outcome == "rolled_back":
        return                                                          # JSONL has no rollback
    engine = opened()
    seed()
    inside, release = threading.Event(), threading.Event()
    begun = getattr(engine.store, "_readiness_generation", 0)           # one more at each write transaction
    append = engine.store.append_many

    def slow(items):
        append(items)
        inside.set()                                                    # the two facts are written, nothing is committed
        assert release.wait(60)
        if outcome == "rolled_back":
            raise OSError("injected")
    engine.store.append_many = slow
    written, seen = [], []

    def read(index):
        name, arguments, value = (
            ("memory_search", {"query": "billing cluster", "top_k": 10}, lambda result: len(result["hits"])),
            ("memory_status", {}, lambda result: result["total"]),
            ("memory_search_occurrences", {"keyword": "billing"}, lambda result: result["count"]))[index % 3]
        seen.append(value(ok(name, project="p", **arguments)))

    writer = threading.Thread(daemon=True, target=lambda: written.append(call("memory_add_facts", project="p", facts=[
        {"text": f"The billing cluster case {i} is open.", "item_id": f"f{i}"} for i in (6, 7)])))
    writer.start()
    assert inside.wait(60)
    readers = [threading.Thread(daemon=True, target=read, args=(index,)) for index in range(60)]
    for reader in readers:
        reader.start()
    readers[0].join(0.5)
    waiting = all(reader.is_alive() for reader in readers[:3]) and not seen            # one of each kind
    release.set()
    for thread in (writer, *readers):
        thread.join(60)
        assert not thread.is_alive()
    assert waiting, seen                                                # nobody read what was not committed
    assert seen == [7 if outcome == "committed" else 5] * 60
    assert ("error" in written[0]) == (outcome == "rolled_back")
    if backend != "jsonl_hash":                                         # the mutation's own transaction, and no other
        assert engine.store._readiness_generation == begun + 1
    # 20 searches, each of which read every fact: none of the counts was lost between the threads.
    assert set(access(engine).values()) and {count for count, _ in access(engine).values()} == {20}


def test_a_read_runs_while_another_process_holds_the_write_lock(opened):
    """SQLite admits one writer: a read that opened a write transaction would wait for it, then fail."""
    engine = opened()
    if engine.config.store_backend == "jsonl":
        return                                                          # no lock to take
    seed()
    engine.store._connection.execute("PRAGMA busy_timeout=50")
    other = sqlite3.connect(engine.store.db_path, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        for name in sorted(COUNTING):
            ok(name, project="p", **({} if name == "memory_session_brief" else {"query": "billing"}))
        assert time.monotonic() - started < 30
        assert "locked" in call("memory_block_set", project="p", name="x", text="y")["error"]      # the lock is real
    finally:
        other.execute("ROLLBACK")
        other.close()


def test_the_jsonl_access_file_is_a_valid_file_of_the_store(opened, backend):
    """``access.json`` travels with the store: backed up, checked, migrated (``test_sqlite_migration``)."""
    if backend != "jsonl_hash":
        return
    engine = opened()
    seed()
    ok("memory_search", query="billing cluster", project="p")
    engine.close()
    files = {path.name: path.read_bytes() for path in engine.data_dir.iterdir() if path.name != "embeddings.npy"}
    assert json.loads(files["access.json"])["f1"]["count"] == 1 and "access.json.tmp" not in files
    assert check_files(files)["items"]


def test_an_interrupted_write_of_the_access_file_leaves_the_previous_one(opened, backend, monkeypatch):
    """JSONL has no transaction: the counts already stored must not depend on the write in progress."""
    if backend != "jsonl_hash":
        return
    from memory_os_v4 import _winfs
    engine = opened()
    seed()
    ok("memory_search", query="billing cluster", project="p")
    engine.flush()
    path = engine.data_dir / "access.json"
    stored_before = path.read_bytes()
    ok("memory_search", query="billing cluster", project="p")
    counted = access(engine)
    with monkeypatch.context() as patch:
        patch.setattr(_winfs, "replace", lambda *_, **__: (_ for _ in ()).throw(OSError("injected")))
        with pytest.raises(OSError, match="injected"):
            engine.flush()
    assert path.read_bytes() == stored_before and access(engine) == counted
    engine.close()
    assert access(opened()) == counted


# ---------------------------------------------------------------------------- ties: a fixed order
TIES = ["t3", "t1", "t4", "t0", "t2"]        # written in this order, in ONE call: one event time, ids in no order


def tied_orders(engine) -> dict:
    """Five facts with one date and one importance: what follows the order of the store, and two rankings by score."""
    brief = ok("memory_session_brief", project="ties", mode="detailed")
    return {
        "store": [item.id for item in engine.store.all() if item.project == "ties"],
        "brief": [item["id"] for item in brief["key_facts"]],
        "occurrences": [hit["id"] for hit in ok("memory_search_occurrences", project="ties", keyword="ledger")["snippets"]],
        "timeline": [item["id"] for item in ok("memory_timeline", project="ties", query="ledger shared")["items"]],
        "search": [[hit["id"], hit["score"]] for hit in ok("memory_search", project="ties", query="ledger shared")["hits"]],
    }


def test_equal_scores_keep_one_fixed_order_through_reads_restarts_vacuum_and_purge(opened, backend, tmp_path,
                                                                                   monkeypatch):
    """Decision of Romain (2026-12-18): a fixed order of ties, whatever the history of the store; here, for what follows
    the store, creation time, event time, id, and a search that does not move. 4.4.1 put an item read at the end after a restart (SQLite)."""
    with golden.Clock():                                                # one creation time and one event time for all
        engine = opened()
        ok("memory_add_facts", project="ties", facts=[
            {"text": f"The shared ledger entry {item_id[1]} is open.", "item_id": item_id,
             "event_time": "2023-01-05T00:00:00Z"} for item_id in TIES])
        ok("memory_add_facts", project="other", facts=[{"text": "Another project.", "item_id": "elsewhere"}])
        expected = tied_orders(engine)
        assert expected["store"] == expected["brief"] == expected["occurrences"] == TIES          # the order written
        assert sorted(expected["timeline"]) == sorted(id for id, _ in expected["search"]) == sorted(TIES)
        for turn in range(100):                                         # N reads, several kinds
            ok(("memory_search", "memory_get_context")[turn % 2], project="ties", query="ledger shared",
               **({"top_k": 1 + turn % 5} if turn % 2 == 0 else {}))
        assert tied_orders(engine) == expected
        ok("memory_block_set", project="ties", name="n", text="Stores the accesses.")
        assert tied_orders(engine) == expected
        engine.close()
        engine = opened()
        assert tied_orders(engine) == expected
        if backend == "jsonl_hash":
            ok("memory_forget", project="other", item_id="elsewhere", reason="Another item goes.")
            engine.close()
            assert tied_orders(opened()) == expected
            return
        engine.close()
        with sqlite3.connect(engine.store.db_path) as db:               # renumbers the rows
            db.execute("VACUUM")
        db.close()
        engine = opened()
        assert tied_orders(engine) == expected
        engine.close()
    import purge_fixture_450 as fx
    fx.no_machine_guard(monkeypatch)                                    # nice 15 and the disk margin of a real purge
    settings = fx.ops_settings(tmp_path)
    result = fx.apply(settings, item="elsewhere")
    assert result["ok"], json.dumps(result)[:1500]
    with golden.Clock():
        after = tied_orders(opened())
    # The purge changed the corpus, hence the entity weights of a search (df/n over the whole store): what follows the
    # order of the store is compared, and the search keeps the same items.
    assert {key: after[key] for key in ("store", "brief", "occurrences")} == {
        key: expected[key] for key in ("store", "brief", "occurrences")}
    assert sorted(id for id, _ in after["search"]) == sorted(TIES)


# ------------------------------------------------ the raw scores of every channel: different (4.4.1), equal (id order)
def test_the_ranking_is_that_of_441_when_the_raw_scores_of_every_channel_differ(tmp_path, backend):
    """Decision of Romain (2026-12-21), first half: nothing moves then, in the ranking or in the final scores, under any
    fusion that the profile accepts, with 100 candidates per channel or with a cut at 12."""
    data = RANKING.read_bytes()
    assert hashlib.sha256(data).hexdigest() == RANKING_SHA256
    sealed = json.loads(data)
    assert golden.fixture_bytes(sealed, None) == data and sealed["base"] == "f34b852"
    different = sealed["different"]["lexical" if backend == "lexical" else "sqlite_hash"]       # JSONL: the same in 4.4.1
    assert set(different) == set(golden.FUSIONS[backend])
    for fusion, expected in different.items():
        actual = golden.rankings(tmp_path, backend, fusion)
        assert len(expected) >= 15 and [row[0] for row in actual] == [row[0] for row in expected]
        for (query, ids, scores, short), (_, ids_441, scores_441, short_441) in zip(actual, expected):
            assert (ids, short) == (ids_441, short_441), (fusion, query)
            assert scores == pytest.approx(scores_441, abs=1e-6), (fusion, query)


def test_every_way_to_a_ranking_is_that_of_441_on_the_store_that_441_leaves(tmp_path, backend):
    """Codex r2: the option that nobody had compared. The closed list (``ranking_paths_450.PATHS``: each option, those off
    by default included, each cut, each stage that ranks again), on records written by 4.4.1, raw scores all different."""
    data = PATHS_441.read_bytes()
    assert hashlib.sha256(data).hexdigest() == PATHS_441_SHA256
    sealed = json.loads(data)
    assert golden.fixture_bytes(sealed, None) == data and sealed["base"] == "f34b852"
    expected = sealed["paths"]["lexical" if backend == "lexical" else "sqlite_hash"]
    if backend == "jsonl_hash":
        expected = {**expected, **sealed["paths"]["jsonl_hash"]}
    actual = ways.paths(tmp_path, backend)
    assert set(actual) == set(expected) == {name for name, way in ways.PATHS.items() if way[2] or backend != "lexical"}
    for name, answers in expected.items():
        assert [answer[:2] for answer in actual[name]] == [answer[:2] for answer in answers], name
        for (_, _, said), (_, _, said_441) in zip(actual[name], answers):
            assert said == (pytest.approx(said_441, abs=1e-6) if said and isinstance(said[0], float) else said_441), name


def test_the_access_file_is_made_durable_before_the_receipt(tmp_path, monkeypatch):
    from memory_os_v4 import _winfs, idempotency
    synced = []
    monkeypatch.setattr(_winfs, "fsync_file", lambda path: synced.append(Path(path).name))
    monkeypatch.setattr(_winfs, "sync_dir", lambda *_, **__: None)
    (tmp_path / "access.json").write_text("{}")
    idempotency.sync_sources(tmp_path)
    assert synced == ["access.json"]


def test_every_option_that_weighs_in_a_ranking_is_in_the_closed_list():
    """A new option of the configuration fails here until it is played (``PATHS``) or said to weigh in no ranking."""
    from memory_os_v4 import Config
    played = {name for options, _, _ in ways.PATHS.values() for name in options}
    # Same formula, another number; the encoder and its device: other vectors, hence other raw scores (never a tie rule).
    numbers = {"w_dense", "w_bm25", "w_entity", "rerank_top_n", "rerank_weight", "temporal_bm25_boost", "expansion_seed",
               "expansion_decay", "multi_query_rrf_k", "facet_weight", "chunk_tokens", "chunk_overlap", "hash_dim"}
    vectors = {"embed_model", "embed_max_seq_length", "embed_batch_size", "embed_dtype", "device", "rerank_device",
               "batch_facts", "sqlite_embedding_namespace"}
    none = {"data_dir", "project_registry", "block_char_limit", "episode_ttl_days", "maintenance_mode", "write_mode",
            "dedup_cos", "supersede_cos", "store_backend", "work_state", "retrieval_profile"}
    assert not played & (numbers | vectors | none)
    assert {field.name for field in dataclasses.fields(Config)} == played | numbers | vectors | none


@pytest.mark.parametrize("candidates", [100, 7])
def test_neither_the_order_of_the_writes_nor_the_reads_change_a_ranking_with_equal_raw_scores(tmp_path, backend,
                                                                                              monkeypatch, candidates):
    """Second half: 24 episodes of 6 texts (4 of each, equal raw scores in every channel), written in 4 orders. Ids and
    final scores are the same for all, before and after 60 reads, a mutation and a restart; 7 candidates cut the ties."""
    texts = [f"The {word} ledger of the relay is open{' again' * (n % 3)}." for n, word in enumerate(
        ("first", "second", "third", "first shared", "second shared", "shared"))]
    items = [(f"{random.Random(n).randrange(16**6):06x}", texts[n % 6]) for n in range(24)]
    asked = ["shared ledger", "first relay again", "second ledger open"]
    for fusion in golden.FUSIONS[backend]:
        seen = []
        for order in range(4):
            written = random.Random(order).sample(items, len(items)) if order else sorted(items)
            settings = golden.config(tmp_path / f"{fusion}-{order}", backend)
            settings.fusion, settings.candidates = fusion, 100      # the lexical profile freezes the option at opening
            with golden.Clock():
                engine = MemoryV4(config=settings)
                monkeypatch.setattr(server, "_engine", engine)

                def ranked():
                    engine.config.candidates = candidates
                    return [[[hit.item.id, hit.score, hit.signals["fused"], hit.signals.get("pre_guard_score")]
                             for hit in engine.search(query, top_k=min(candidates, 10), project="p", **more)]
                            for query in asked for more in ({}, {"queries": ["relay ledger"]})]
                try:
                    for item_id, text in written:
                        engine.add_episode(text, project="p", item_id=item_id, event_time=golden.T0)
                    seen.append(ranked())
                    for turn in range(60):
                        ok(("memory_search", "memory_get_context", "memory_timeline")[turn % 3], project="p",
                           query=asked[turn % 2])
                    seen.append(ranked())
                    ok("memory_block_set", project="p", name="n", text="Stores the accesses.")
                    engine.close()
                    settings.candidates = 100
                    engine = MemoryV4(config=settings)
                    monkeypatch.setattr(server, "_engine", engine)
                    seen.append(ranked())
                finally:
                    engine.close()
        assert all(seen[0]) and all(other == seen[0] for other in seen[1:]), fusion
        ties = 0
        for hits in seen[0][::2]:                                       # after the 3 lexical anchors, the final ranking
            for (one, *_, high), (other, *_, low) in zip(hits[3:], hits[4:]):
                assert high > low or high == low and one < other, (fusion, one, other)
                ties += high == low
        assert ties or fusion == "rrf" or candidates == 7               # equal final scores: by id


# ------------------------------------------------------------------------- two orders of ties, surface by surface
# Five items of each kind with the same text and the same event time, whose two orders differ everywhere.
CREATED = {"t3": 10.0, "t1": 20.0, "t4": 30.0, "t0": 30.0, "t2": 40.0}
BY_ID = ["t0", "t1", "t2", "t3", "t4"]                      # key 1: what a score ranks (its ties, before and after a fusion)
BY_STORE = ["t3", "t1", "t0", "t4", "t2"]                   # key 2: ``store.item_order``: creation, event, id
LATER = ["t3", "t1", "t4", "t0", "t2"]                      # the same for the procedures, whose "t0" happened a day later
SAID = "The Quarterly Ledger is open."
KINDS = ("fact", "episode", "procedure", "doc", "summary")


def tie_everything(engine):
    items = [MemoryItem(id=f"{kind}-{name}", kind=kind, text=SAID, project=kind, created_at=created,
                        event_time=golden.T0 + (golden.DAY if (kind, name) == ("procedure", "t0") else 0.0),
                        entities=["quarterly ledger"], hash=f"{kind}-{name}", doc_ref="book" if kind == "doc" else None,
                        tags={"procedure": ["todo"], "doc": [f"doc-{name}"]}.get(kind, []),
                        facets=[{"subject": "ledger", "subject_key": "ledger", "predicate": "residence", "object": "x"}])
             for kind in KINDS for name, created in CREATED.items()]
    # "quarterly ledger" must be rare for the entity hop (at most a twentieth of the store).
    items += [MemoryItem(id=f"other-{n:03d}", kind="episode", text=f"Note {n} on something else.", project="other",
                         created_at=1.0 + n / 1000, event_time=golden.T0) for n in range(500)]
    written = random.Random(7).sample(items, len(items))
    engine.store.append_many(written)
    return found(item.id for item in written if item.kind == "doc")


def found(rows) -> list[str]:
    return [(row if isinstance(row, str) else row["id"] if isinstance(row, dict) else row[0]).rpartition("-")[2]
            for row in rows]


def searched(engine, **options):
    """``memory_search`` under other options: every stage that ranks again (expansions, reranker, facets) included."""
    before = {name: getattr(engine.config, name) for name in options}
    try:
        for name, value in options.items():
            setattr(engine.config, name, value)
        return found(ok("memory_search", project="fact", query="quarterly ledger",
                        facets=[{"subject": "ledger", "predicate": "residence"}])["hits"])
    finally:
        for name, value in before.items():
            setattr(engine.config, name, value)


def detailed(project, part, **arguments):
    return found(ok("memory_session_brief", project=project, mode="detailed", **arguments)[part])


def channel(engine, name):
    index = {"bm25": engine.bm25, "scoped": engine.retriever.lexical_index(["fact"], "fact"), "entity": engine.entities}[name]
    rows = index.search(["quarterly ledger"] if name == "entity" else ["quarterly", "ledger"], 600)
    return found(row for row in rows if row[0].startswith("fact-"))


def compact_brief(engine, monkeypatch, **arguments):
    from memory_os_v4 import brief
    monkeypatch.setattr(brief, "counter", lambda: lambda text: len(text) // 4)         # no tokenizer in the lexical profile
    return found(brief.build(engine, "fact", **arguments)["references"])


def duplicate_kept(engine):
    from memory_os_v4.consolidate import dedup_sweep
    pairs = dedup_sweep(engine.store, engine.vector_index, engine.config, dry_run=True, project="fact")
    return found([pairs[0][0], *(removed for _, removed in pairs)])


def clusters(engine):
    from memory_os_v4.consolidate import summary_proposals
    return found(summary_proposals(engine.store, engine.vector_index, project="episode")[0]["member_ids"])


SCORE = {       # key 1
    "memory_search": lambda e, m: searched(e),
    "memory_search: sub-queries": lambda e, m: found(ok("memory_search", project="fact", query="quarterly",
                                                        queries=["ledger open"], hypotheses=["the ledger"])["hits"]),
    "memory_get_context": lambda e, m: found(ok("memory_get_context", project="fact", query="quarterly ledger")["references"]),
    "memory_timeline": lambda e, m: found(ok("memory_timeline", project="fact", query="quarterly ledger")["items"]),
    "memory_session_brief: detailed, focus": lambda e, m: detailed("fact", "focus", focus_query="quarterly ledger"),
    "memory_session_brief: compact": compact_brief,
    "memory_session_brief: compact, focus": lambda e, m: compact_brief(e, m, focus_query="quarterly ledger"),
    "channel: BM25": lambda e, m: channel(e, "bm25"),
    "channel: BM25 of the scope": lambda e, m: channel(e, "scoped"),
    "channel: entities": lambda e, m: channel(e, "entity"),
}
SEMANTIC_SCORE = {
    "channel: dense": lambda e, m: found(row for row in e.retriever._dense_candidates(
        e.embedder.encode([SAID])[0], 600) if row[0].startswith("fact-")),
    **{f"memory_search: {name}": lambda e, m, options=options: searched(e, **options) for name, options in {
        "rrf": {"fusion": "rrf"}, "dbsf": {"fusion": "dbsf"}, "no guard": {"lexical_guard_k": 0},
        "lexical first": {"lexical_guard_k": 0, "lexical_first": True},
        "every candidate scored": {"full_candidate_scoring": True, "fusion": "rrf", "lexical_guard_k": 0},
        "neighbours": {"neighbor_expansion": True, "lexical_guard_k": 0},
        "entity hop": {"entity_expansion": True, "lexical_guard_k": 0},
        "facets": {"facet_channel": True, "lexical_guard_k": 0}}.items()},
}
STORE = {       # key 2
    "Store.all": lambda e, m: found(item.id for item in e.store.all() if item.project == "fact"),
    "memory_session_brief: detailed, recent episodes": lambda e, m: detailed("episode", "recent_episodes"),
    "memory_session_brief: detailed, key facts": lambda e, m: detailed("fact", "key_facts"),
    "memory_search_occurrences": lambda e, m: found(ok("memory_search_occurrences", project="fact",
                                                       keyword="ledger")["snippets"]),
    "memory_consolidate: duplicates": lambda e, m: duplicate_kept(e),
}
SEMANTIC_STORE = {"memory_consolidate: proposed groups": lambda e, m: clusters(e)}
STORE_LATER = {  # key 2, with the time of the event
    "memory_session_brief: detailed, procedures": lambda e, m: detailed("procedure", "procedures"),
    "memory_session_brief: detailed, pending": lambda e, m: detailed("procedure", "pending"),
}
STORE_FIRST = {  # key 2, only the first one is seen
    "memory_list_documents: name": lambda e, m: found([ok("memory_list_documents", project="doc")["documents"][0]["name"]]),
    "memory_add_facts: the duplicate a new fact joins": lambda e, m: found([e._find_duplicate(MemoryItem(
        id="new", kind="fact", text=SAID, project="fact", entities=["quarterly ledger"]))]),
}
WRITTEN = {     # key 3, the first write, for this option alone: the order in which ``tie_everything`` hands the chunks over
    "neighbours in a document": lambda e, m: found(e.retriever._doc_ref_order()["book"]),
}
NEITHER = {     # neither key: the date, then the id, whatever the creation; or the id alone. Unchanged since 4.4.1.
    "memory_list_items": lambda e, m: found(ok("memory_list_items", project="fact")["items"]),
    "memory_session_brief: expand": lambda e, m: found(ok("memory_session_brief", project="fact", mode="detailed",
                                                          expand=[f"fact-{name}" for name in CREATED])["items"]),
}


def test_each_surface_breaks_its_ties_by_one_of_the_two_declared_keys(opened, backend, monkeypatch):
    """Codex r1 B5: there is no single order. What a score ranks breaks its ties by id, as in 4.4.1 (BM25, entities, final
    ranking) and now the dense channel; what follows the store is in ``item_order``. The same after another restart."""
    options = {"work_state": True} if backend == "sqlite_hash" else {}
    engine = opened(**options)
    written = tie_everything(engine)
    assert written not in (BY_ID, BY_STORE)
    engine.close()
    expected = {**dict.fromkeys(SCORE, BY_ID), **dict.fromkeys(STORE, BY_STORE), **dict.fromkeys(STORE_LATER, LATER),
                **dict.fromkeys(STORE_FIRST, BY_STORE[:1]), **dict.fromkeys(NEITHER, BY_ID),
                **dict.fromkeys(WRITTEN, written)}
    played = {**SCORE, **STORE, **STORE_LATER, **STORE_FIRST, **NEITHER, **WRITTEN}
    if backend != "lexical":
        played.update({**SEMANTIC_SCORE, **SEMANTIC_STORE})
        expected.update({**dict.fromkeys(SEMANTIC_SCORE, BY_ID), **dict.fromkeys(SEMANTIC_STORE, BY_STORE)})
    if backend == "sqlite_hash":
        played["memory_task_preview: todos"] = lambda e, m: found(
            row["source_item_id"] for row in ok("memory_task_preview", project="procedure", import_todos=True)["proposals"])
        expected["memory_task_preview: todos"] = LATER
    for _ in range(2):
        with golden.Clock():
            engine = opened(**options)                                  # the indexes are built from the store
            with monkeypatch.context() as patched:
                assert {name: play(engine, patched) for name, play in played.items()} == expected
            engine.close()


class Refused(dict):
    """A rank of the first writes that nobody may read (``setdefault``, the write, is let through)."""

    def refuse(self, *_):
        raise AssertionError("the rank of the first write serves the neighbours of a document alone")
    __getitem__ = __contains__ = __iter__ = get = items = keys = values = refuse


def test_the_rank_of_the_first_write_serves_the_neighbours_of_a_document_and_nothing_else(opened, backend, monkeypatch):
    """Decision of Romain (2026-12-21): the true neighbours, "en gardant l'ordre fixe déterministe partout ailleurs". Every
    surface gives its declared order while the rank refuses to be read, but the neighbours; and in the source, one function
    reads it, for one option."""
    engine = opened()
    tie_everything(engine)
    engine.close()
    surfaces = [(SCORE, BY_ID), (STORE, BY_STORE), (STORE_LATER, LATER), (STORE_FIRST, BY_STORE[:1]), (NEITHER, BY_ID)]
    if backend != "lexical":
        surfaces += [({name: play for name, play in SEMANTIC_SCORE.items() if name != "memory_search: neighbours"}, BY_ID),
                     (SEMANTIC_STORE, BY_STORE)]
    with golden.Clock():
        engine = opened()
        engine.store.written = Refused(engine.store.written)
        for played, expected in surfaces:
            for name, play in played.items():
                with monkeypatch.context() as patched:
                    assert play(engine, patched) == expected, name
        reading = [WRITTEN["neighbours in a document"]] + ([SEMANTIC_SCORE["memory_search: neighbours"]] if backend != "lexical" else [])
        for play in reading:
            with pytest.raises(AssertionError, match="neighbours of a document alone"):
                play(engine, monkeypatch)
    assert functions_that_name("written") == {"store.Store.__init__", "store.Store.load", "store.Store._place_all",
                                              "sqlite_store.SQLiteStore.load", "retrieval.HybridRetriever._doc_ref_order"}
    assert functions_that_name("_doc_ref_order") == {"retrieval.HybridRetriever._expand_neighbors"}
    assert functions_that_name("_expand_neighbors") == {"retrieval.HybridRetriever.search"}


def functions_that_name(attribute) -> set[str]:
    """The functions of the engine that name ``<something>.<attribute>``, or ask for it by its name (``getattr``)."""
    import memory_os_v4
    root, found = Path(memory_os_v4.__file__).parent, set()

    def visit(node, inside):
        for child in ast.iter_child_nodes(node):
            where = f"{inside}.{child.name}" if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else inside
            if (isinstance(child, ast.Attribute) and child.attr == attribute
                    or isinstance(child, ast.Call) and getattr(child.func, "id", getattr(child.func, "attr", "")) in (
                        "getattr", "attrgetter") and any(getattr(word, "value", None) == attribute for word in child.args)):
                found.add(where)
            visit(child, where)
    for path in sorted(root.rglob("*.py")):
        visit(ast.parse(path.read_text(encoding="utf-8")), ".".join(path.relative_to(root).with_suffix("").parts))
    return found


def test_the_stages_that_rank_again_break_their_ties_by_id_too(opened, monkeypatch):
    """The neighbours of a document, the entity hop, a reranker that scores everything equal, the facets, the full scoring."""
    from types import SimpleNamespace
    from memory_os_v4.facets import rank_facet_pool
    from memory_os_v4.retrieval import SearchHit, fuse_full
    written = tie_everything(opened())
    server._engine.close()
    engine = opened()
    retriever = engine.retriever
    monkeypatch.setattr(retriever, "_reranker", SimpleNamespace(available=lambda: True, score=lambda q, texts: [1.0] * len(texts)))
    monkeypatch.setattr(retriever, "_get_reranker", lambda: retriever._reranker)
    monkeypatch.setattr(engine.config, "rerank_model", "synthetic")

    def hits(kind, *names):
        return [SearchHit(item=engine.store.get(f"{kind}-{name}"), score=0.5) for name in names]

    def ids(ranked):
        return found(hit.item.id for hit in ranked)
    assert ids(retriever._rerank_hits("quarterly", hits("fact", *BY_ID), True)) == BY_ID       # the order it is given
    # The two seeds are the second and the fourth of the document: its first and third, then its fifth are added.
    first, second, third, fourth, fifth = written
    assert ids(retriever._expand_neighbors(hits("doc", second, fourth), None, "doc", None)) == [
        *sorted([second, fourth]), *sorted([first, third, fifth])] and [first, third, fifth] != sorted([first, third, fifth])
    assert ids(retriever._expand_entities(hits("fact", "t2"), None, "fact", None, 5)) == ["t2", "t0", "t1", "t3", "t4"]
    assert rank_facet_pool(set(CREATED), [["t4"]]) == ["t4", "t0", "t1", "t2", "t3"]
    fused = fuse_full(set(CREATED), {"dense": {name: 0.5 for name in BY_STORE}}, {}, "rrf")
    assert sorted(fused, key=fused.get, reverse=True) == BY_ID


# Where the package sorts, or reads the items of the store: ``function: (key, number of sorts)``. "score" and "store" are
# the two keys; "own" is another key, said here; "none" gives no order to anybody (a set, a count, an index, by id).
SITES = {
    "vector_index.VectorIndex.search": ("score", 1), "bm25.BM25Index.search": ("score", 1),
    "entities.EntityIndex.search": ("score", 1), "facets.rank_facet_pool": ("score", 1),
    "retrieval.fuse_full": ("score", 1), "retrieval.HybridRetriever._dense_candidates": ("score", 2),
    "retrieval.HybridRetriever._expand_neighbors": ("score", 1), "retrieval.HybridRetriever._rerank_hits": ("score", 1),
    "retrieval.HybridRetriever._expand_entities": ("score", 4), "retrieval.HybridRetriever.search": ("score", 4),
    "retrieval.HybridRetriever.search_multi": ("score", 1),
    "retrieval.HybridRetriever._dense_full_scores": ("score", 1),       # the ids in order: the ranks of an equal channel
    "retrieval.HybridRetriever._bm25_full_scores": ("score", 1), "retrieval.HybridRetriever._entity_full_scores": ("score", 1),
    "brief.build": ("score", 5),                                        # brief_value.memory_order, and tasks and blocks
    "server._h_timeline": ("score", 1),                                 # the date, then the rank in the search
    "store.Store._order_items": ("store", 1), "store.Store.all": ("store", 0), "store.Store._place_all": ("store", 0),
    "memory.MemoryV4.session_brief": ("store", 2), "memory.MemoryV4._find_duplicate": ("store", 0),
    "server._h_search_occurrences": ("store", 1), "server._h_list_documents": ("store", 1),     # documents by doc_ref
    "consolidate.dedup_sweep": ("store", 1), "consolidate.summary_proposals": ("store", 0),
    "consolidate._suggest_title": ("store", 1),                         # at equal counts, the first met in the cluster
    "retrieval.HybridRetriever._doc_ref_order": ("own", 1),             # date, then first write (``Store.written``)
    "work_state.preview": ("store", 0),
    "server._h_list_items": ("own", 1),                                 # newest event, then id
    "brief.expand_detailed": ("own", 1),                                # id
    "fact_updates.replacement_sweep": ("own", 1),                       # start of validity, creation, id
    "bm25.BM25Index.scoped": ("none", 1), "entities.EntityIndex.to_dict": ("none", 1), "brief_coverage.population": ("none", 1),
    "brief_selection.assemble": ("none", 1), "brief_selection.read_units": ("none", 1),         # units already in order
    "changes.record": ("none", 1), "corrections.guard": ("none", 2), "work_state.duplicates": ("none", 1),       # tasks: id
    "work_state.listing": ("none", 3), "consolidate.decay": ("none", 0),
    "compensation.check": ("none", 0), "corrections.Shadow.__init__": ("none", 0), "corrections.focus_impacts": ("none", 0),
    "corrections.prepare": ("none", 0), "memory.MemoryV4._build_items": ("none", 0), "memory.MemoryV4._created": ("none", 0),
    "memory.MemoryV4._live": ("none", 0), "memory.MemoryV4.migrate_v3": ("none", 0), "memory.MemoryV4.status": ("none", 0),
    "readiness.engine_readiness": ("none", 0), "retrieval.HybridRetriever._corpus_span_days": ("none", 0),
    "retrieval.HybridRetriever.lexical_index": ("none", 0), "server._ingest_files": ("none", 2),        # paths
    "sqlite_migrate._compare": ("none", 0), "sqlite_migrate._files": ("none", 1), "sqlite_migrate.export": ("none", 1),
    "sqlite_migrate.migrate": ("none", 1), "sqlite_stats._scan": ("none", 1), "sqlite_store.SQLiteStore.flush_access": ("none", 1),
}
# Modules that sort no memory for a client: paths, versions, spans of a text, metrics; ``ops`` is the operator's side, where
# ``export_md`` writes by date then id. A module that is not here and starts to sort must be declared.
NO_MEMORY = {"_winfs", "build_descriptor", "config", "embed", "http_protocol", "purge_registry", "purge_rows", "secret_guard",
             "telemetry", "temporal"}
SQL = {"changes", "corrections", "purge_rows", "sqlite_migrate", "sqlite_stats", "sqlite_store"}     # they read the items in SQL
SORTS = {"sorted", "sort", "nlargest", "nsmallest", "most_common", "argsort", "argpartition", "lexsort"}
TOOLS = {       # every tool: its surfaces above, or None if it lists no memory
    "memory_search": "score", "memory_get_context": "score", "memory_timeline": "score", "memory_session_brief": "both",
    "memory_search_occurrences": "store", "memory_list_documents": "store", "memory_consolidate": "store",
    "memory_task_preview": "store", "memory_add_facts": "store", "memory_chat_save": "store", "memory_list_items": "own",
    **dict.fromkeys(("memory_block_get", "memory_status", "memory_request_status", "memory_task_get", "memory_task_list",
                     "memory_open_dashboard", "memory_ingest", "memory_task_create", "memory_migrate_v3", "memory_block_set",
                     "memory_block_compare_and_set", "memory_task_update", "memory_forget", "memory_compact")),
}


def ordering_sites() -> tuple[dict, set]:
    """``({function: sorts}, {modules that read the items in SQL})`` of the engine, from its source. A function is there if
    it sorts, or reads ``store.all()`` / ``store.items``. Not seen: a store under another name, a sort made by a helper."""
    import memory_os_v4
    root, sites, sql = Path(memory_os_v4.__file__).parent, {}, set()

    def name_of(node):
        return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)

    def visit(node, module, inside):
        for child in ast.iter_child_nodes(node):
            where = f"{inside}.{child.name}" if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else inside
            if isinstance(child, ast.Call):
                called = name_of(child.func)
                if called in SORTS or called in ("min", "max") and any(word.arg == "key" for word in child.keywords):
                    sites[where] = sites.get(where, 0) + 1
                elif called == "all" and isinstance(child.func, ast.Attribute) and name_of(child.func.value) in ("store", "shadow"):
                    sites.setdefault(where, 0)
            elif isinstance(child, ast.Attribute) and child.attr == "items" and (
                    name_of(child.value) in ("store", "shadow") or module == "store" and where.split(".")[-1] in ("all", "_place_all")):
                sites.setdefault(where, 0)
            elif isinstance(child, ast.Constant) and isinstance(child.value, str) and re.search(
                    r"\b(FROM|JOIN) (items|item_versions)\b", child.value):
                sql.add(module)
            visit(child, module, where)
    for path in sorted(root.glob("*.py")):
        visit(ast.parse(path.read_text(encoding="utf-8")), path.stem, path.stem)
    return {where: sorts for where, sorts in sites.items() if where.split(".")[0] not in NO_MEMORY}, sql


def test_no_sort_reader_of_the_store_or_tool_is_left_out_of_the_two_keys():
    """A new surface, or one more sort in a known one, fails here until its key is declared (then played above)."""
    sites, sql = ordering_sites()
    assert sites == {where: sorts for where, (_, sorts) in SITES.items()}
    assert sql == SQL
    assert set(TOOLS) == set(TOOL_ANNOTATIONS)
    played = Counter()
    for key, surfaces in (("score", [*SCORE, *SEMANTIC_SCORE]), ("own", NEITHER), ("store", [
            *STORE, *SEMANTIC_STORE, *STORE_LATER, *STORE_FIRST, "memory_task_preview: todos"])):
        for surface in surfaces:
            played[surface.split(":")[0], key] += 1
    for tool, key in TOOLS.items():
        if key and tool != "memory_chat_save":                          # it saves its facts as memory_add_facts does
            assert all(played[tool, one] for one in (("score", "store") if key == "both" else (key,))), tool


def test_the_order_of_the_items_holds_for_items_written_later_out_of_order(opened):
    """A clock that went back, or an item rewritten: the order is restored at once, not at the next restart."""
    engine = opened()
    for item_id, created in (("b", 20.0), ("c", 30.0), ("a", 20.0), ("old", 5.0)):
        engine.store.append(MemoryItem(id=item_id, kind="fact", text=f"Fact {item_id}.", project="p", created_at=created,
                                       event_time=0.0))
    assert list(engine.store.items) == ["old", "a", "b", "c"]
    engine.store.append(MemoryItem.from_dict({**engine.store.get("c").to_dict(), "created_at": 1.0}))
    assert list(engine.store.items) == ["c", "old", "a", "b"]
    engine.close()
    assert list(opened().store.items) == ["c", "old", "a", "b"]



def test_items_of_one_instant_follow_the_time_of_their_event_then_their_id(opened):
    """A store written by 4.4.1 holds whole batches at one creation time: their fixed order is the time of the event
    (``consolidate`` keeps the earlier of two duplicates), then the id."""
    engine = opened()
    engine.store.append_many([MemoryItem(id=item_id, kind="fact", text=f"Fact {item_id}.", project="p", created_at=7.0,
                                         event_time=event) for item_id, event in (("a", 30.0), ("b", 10.0), ("c", 20.0),
                                                                                  ("d", 10.0))])
    assert list(engine.store.items) == ["b", "d", "c", "a"]
    engine.close()
    assert list(opened().store.items) == ["b", "d", "c", "a"]


def test_a_conversation_keeps_its_order_before_and_after_a_restart(opened):
    """Twenty messages of one ``memory_chat_save``: one event time, random ids. Their creation times keep the order of
    the conversation (``MemoryV4._created``), so the fixed order is that order."""
    with golden.Clock():
        engine = opened()
        said = [f"Message number {n:02d} of the talk about the ledger." for n in range(20)]
        ok("memory_chat_save", project_label="talk", event_time="2023-02-01T10:00:00Z",
           messages=[{"role": "user" if n % 2 else "assistant", "content": text} for n, text in enumerate(said)])

        def seen(engine):
            brief = ok("memory_session_brief", project="talk", mode="detailed")
            occurrences = ok("memory_search_occurrences", project="talk", keyword="ledger", limit=20)["snippets"]
            return ([item.text for item in engine.store.all() if item.project == "talk"],
                    [item["text"] for item in brief["recent_episodes"]], [hit["text"] for hit in occurrences])
        expected = (said, said[:8], said)
        assert seen(engine) == expected
        ok("memory_block_set", project="talk", name="n", text="A mutation.")
        engine.close()
        engine = opened()
        assert seen(engine) == expected


def test_a_clock_ahead_once_does_not_push_every_later_creation_date(opened, monkeypatch):
    """A fact written while the clock was a year ahead, then the clock is right again: the new items carry today's date,
    before and after a restart, and a conversation still keeps its order."""
    engine = opened()
    today = time.time()
    monkeypatch.setattr(time, "time", lambda: today + 365 * 86400.0)
    ok("memory_add_facts", project="clock", facts=[{"text": "Written a year ahead.", "item_id": "ahead"}])
    monkeypatch.setattr(time, "time", lambda: today)
    for turn in range(2):
        if turn:
            engine.close()
            engine = opened()
        said = [f"Message {n} of turn {turn}, the clock set right." for n in range(5)]
        ok("memory_chat_save", project_label="clock", messages=[{"role": "user", "content": text} for text in said])
        new = [item for item in engine.store.all() if item.text in said]
        assert [item.text for item in new] == said                       # the order of the conversation
        assert all(abs(item.created_at - today) < 1 for item in new)     # today, not a year ahead
        assert engine.store.get("ahead").created_at > today + 364 * 86400.0      # written ahead: keeps its date


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("ahead", [60.0 - 1e-3, 60.0, 60.0 + 1e-3])
def test_one_call_keeps_its_order_when_the_clock_goes_back_by_about_60_s(opened, monkeypatch, ahead, restart):
    """Codex r1 B2: the last creation date is ``ahead`` seconds after the clock (written by a clock then set back), on
    either side of ``FUTURE_CREATION_S``. Whether it is followed is decided once per call: the facts of one call (one
    ``_build_items`` each) and the messages of one conversation keep their order, with strictly increasing dates."""
    now = 1_800_000_000.0                                               # exact in binary, as now + 60
    monkeypatch.setattr(time, "time", lambda: now + ahead)
    engine = opened()
    ok("memory_add_facts", project="clock", facts=[{"text": "Written by the clock ahead.", "item_id": "ahead"}])
    if restart:
        engine.close()
        engine = opened()
    monkeypatch.setattr(time, "time", lambda: now)                      # a clock that does not move: the worst case
    ok("memory_add_facts", project="clock", facts=[
        {"text": f"Fact {n} of one call.", "item_id": f"fact{n}"} for n in range(4)])
    said = [f"Message {n} of one conversation." for n in range(4)]
    ok("memory_chat_save", project_label="clock", messages=[{"role": "user", "content": text} for text in said])
    facts = [engine.store.get(f"fact{n}").created_at for n in range(4)]
    talk = [item for item in engine.store.all() if item.text in said]
    assert [item.text for item in talk] == said
    for dates in (facts, [item.created_at for item in talk]):
        assert all(a < b for a, b in zip(dates, dates[1:])), dates
    assert [item.id for item in engine.store.all() if item.id.startswith("fact")] == ["fact0", "fact1", "fact2", "fact3"]
    followed = ahead <= 60.0
    assert (facts[0] > now + ahead) is followed                         # one decision, the same for the whole call
    engine.close()
    assert [item.id for item in opened().store.all() if item.id.startswith("fact")] == ["fact0", "fact1", "fact2", "fact3"]


@pytest.mark.parametrize("via", ["tool", "engine", "conversation"])
def test_a_call_across_the_60_s_threshold_keeps_its_order(opened, monkeypatch, via):
    """Codex r1 B2, the case of the review: the clock goes back DURING one call of four facts (each fact asks the clock),
    from 59.9 s before the last creation date to 60.3 s before it. 4.5.0 v4 followed the last date for the first fact,
    then started again from the clock: the later facts were dated before the first one."""
    now = 1_800_000_000.0
    clock = [now + 60.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    engine = opened()
    ok("memory_add_facts", project="clock", facts=[{"text": "Written by the clock ahead.", "item_id": "ahead"}])
    clock[0] = now + 0.1                                                # 59.9 s before the last date: followed
    built, made = type(engine)._build_items, []

    def build(self, specs, kind):
        try:
            made.extend(items := built(self, specs, kind))
            return items
        finally:
            clock[0] = now - 0.3                                        # then 60.3 s before it, within the same call
    monkeypatch.setattr(type(engine), "_build_items", build)
    facts = [{"text": f"Fact {n} of one call.", "item_id": f"fact{n}"} for n in range(4)]
    if via == "conversation":                                           # its messages, summary and facts: several writes
        ok("memory_chat_save", project_label="clock", messages=[{"role": "user", "content": "A message."}],
           summary="A summary of the conversation.", facts=facts)
        assert len(made) == 6
    elif via == "tool":
        ok("memory_add_facts", project="clock", facts=facts)
    else:                                                               # an in-process caller of the engine
        engine.add_facts(facts, project="clock")
    dates = [item.created_at for item in made]
    assert dates[0] > now + 60.0                                        # the decision taken before the first fact holds
    assert all(a < b for a, b in zip(dates, dates[1:])), dates
    assert [item.id for item in engine.store.all() if item.id.startswith("fact")] == ["fact0", "fact1", "fact2", "fact3"]


def test_a_batch_out_of_order_is_sorted_once_not_item_by_item(opened, monkeypatch):
    """The cost of keeping the order, counted in operations: linear in the size of a batch (16 000 episodes)."""
    from memory_os_v4 import store as store_mod
    engine = opened()
    keys, sorts = [0], [0]
    order, resort = store_mod.item_order, engine.store._order_items
    monkeypatch.setattr(store_mod, "item_order", lambda item: (keys.__setitem__(0, keys[0] + 1), order(item))[1])
    monkeypatch.setattr(engine.store, "_order_items", lambda: (sorts.__setitem__(0, sorts[0] + 1), resort())[1])
    counted = {}
    for size in (4000, 16000):
        keys[0] = sorts[0] = 0
        # As a store written by 4.4.1: four items per instant, ids in no order (hashed, like migrate_v3's).
        engine.store.append_many([MemoryItem(id=hashlib.sha256(f"{size}-{n}".encode()).hexdigest()[:24], kind="episode",
                                             text=f"Episode {n}.", project=f"cost-{size}", created_at=size + n // 4,
                                             event_time=0.0) for n in range(size)])
        counted[size] = (keys[0], sorts[0])
    assert counted[4000][1] == counted[16000][1] == 1
    assert counted[16000][0] < 5 * counted[4000][0]                     # quadratic: about 16 times
    keys[0] = sorts[0] = 0
    engine.add_episodes_bulk([{"text": f"New episode {n}.", "project": "cost"} for n in range(2000)])
    assert sorts[0] == 0                                                # new items always come last: no sort at all
    ordered = [item_order(item) for item in engine.store.all()]
    assert ordered == sorted(ordered)


# -------------------------------------------------------------------------- counts of items that are gone
def test_the_count_of_an_item_that_is_gone_is_dropped_and_never_inherited(opened, backend, tmp_path, monkeypatch):
    """After a purge (Lot 5), the id is in no row any more; an item created again under it starts from nothing."""
    if backend == "jsonl_hash":
        return                                                          # access.json holds the existing items only
    import purge_fixture_450 as fx
    fx.no_machine_guard(monkeypatch)
    engine = opened()
    ok("memory_add_facts", project="p", facts=[{"text": "The zebulon dossier is open.", "item_id": "dossier-zebulon"},
                                               {"text": "The kept dossier is open.", "item_id": "kept"}])
    for _ in range(3):
        ok("memory_search", project="p", query="dossier open")
    ok("memory_block_set", project="p", name="n", text="Stores the counts.")
    engine.close()
    settings = fx.ops_settings(tmp_path)
    preview = fx.preview(settings, item="dossier-zebulon")
    assert preview["counts"]["access_counts_deleted"] == 1
    result = fx.apply(settings, item="dossier-zebulon")
    assert result["ok"], json.dumps(result)[:1500]
    assert fx.holders(settings.store_dir, {b"dossier-zebulon"}) == []          # byte for byte, WAL included
    rows = dict(fx.query(settings.store_dir / "store.sqlite3", "SELECT key,value_json FROM store_metadata"))
    assert "access:kept" in rows and "access:dossier-zebulon" not in rows
    engine = opened()
    assert access(engine) == {"kept": (3, access(engine)["kept"][1])}
    ok("memory_add_facts", project="q", facts=[{"text": "A new dossier.", "item_id": "dossier-zebulon"}])
    engine.close()
    assert "dossier-zebulon" not in access(opened())


def test_a_count_left_by_an_item_that_is_gone_is_removed_by_the_next_mutation(opened, backend):
    """A purge older than this rule left the row: the engine never applies it and the next mutation deletes it. The
    same for an item read, then gone, before its count was stored."""
    if backend == "jsonl_hash":
        return
    engine = opened()
    seed()
    engine.close()
    with sqlite3.connect(engine.store.db_path) as db:
        db.execute("""INSERT INTO store_metadata VALUES('access:gone','{"count":4,"last":1.0}')""")
    db.close()
    engine = opened()
    assert "gone" not in access(engine) and engine.store.check_integrity()
    engine.store._dirty_access["vanished"] = (2, 2.0)                  # read, then gone: no count of it is kept
    ok("memory_block_set", project="p", name="n", text="A mutation.")
    keys = {key for (key,) in engine.store._connection.execute("SELECT key FROM store_metadata")}
    assert "access:gone" not in keys and "access:vanished" not in keys and engine.store._dirty_access == {}
    ok("memory_add_facts", project="p", facts=[{"text": "Created again.", "item_id": "gone"}])
    engine.close()
    assert "gone" not in access(opened())


def test_a_damaged_count_is_seen_by_the_integrity_check_and_the_backup(opened, backend):
    if backend == "jsonl_hash":
        return
    from memory_os_v4.ops import sqlite_backup as s4
    from memory_os_v4.ops.backup import BackupError
    engine = opened()
    seed()
    ok("memory_search", query="billing cluster", project="p")
    ok("memory_block_set", project="p", name="n", text="Stores the counts.")
    assert engine.store.check_integrity()
    s4.inventory(engine.store._connection)
    engine.store._connection.execute("""UPDATE store_metadata SET value_json='{"count":0,"last":null}'
                                        WHERE key='access:f1'""")
    assert engine.store.check_integrity() is False
    with pytest.raises(BackupError, match="Access count damaged"):
        s4.inventory(engine.store._connection)
