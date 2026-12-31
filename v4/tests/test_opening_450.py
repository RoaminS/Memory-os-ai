"""4.5.0, Lot 2 (v7): the opening of a store stops wherever it is (``memory_os_v4.opening``).

A sweep, not examples: the opening of a store that holds enough of everything (items, versions, deletions, chunks, facets,
entities, receipts, blocks, tasks, changes, access counts, vectors, a registry of purges when this version has one) is run
once to list the lines of the package it executes, then once more for the first and the last time each line runs, the
stop being asked exactly there. What is measured is how many times the same line still runs: a loop over the store that would
not see the stop runs as often as the store has rows. Each time: ``OpeningAborted``, the connections closed before the lease, the lease
free, no side file, the store unchanged. The same for the indexes installed by the background load of the encoder.

v8: the sweep only sees the loops its stores exercise (v7 had no cache of an older release, and missed one). So the source is
read too (``opening_loops_450``): a loop of the modules that an opening runs looks at the stop, or is written in ``DECLARED``
with its reason. That reading is a help against a loop forgotten, not exhaustive: the proof is the sweep, which stops real
openings; and each store that a loop of the cache needs is here: vectors of 4.0.5, none at all, some to check again.

Pure: one process, no port, a fake encoder. ``embed.py`` is left out: the encoder is a native call, declared."""
from __future__ import annotations

import contextlib
import dataclasses
import faulthandler
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import memory_os_v4
import opening_loops_450 as loops
from memory_os_v4 import Config, MemoryV4, memory, opening, writer_lock
from memory_os_v4.embed import HashEmbedder
from memory_os_v4.engine_errors import OpeningAborted
from memory_os_v4.writer_lock import WriterLock

PACKAGE = str(Path(memory_os_v4.__file__).parent)
NOT_COUNTED = {os.path.join(PACKAGE, name) for name in ("embed.py", "opening.py")}
ITEMS, ROWS = 90, 80
# How many times ONE line of the package may still run after the stop: a loop over the store that does not look at it runs
# its own ROWS or ITEMS times. The way out runs each of its lines a few times, and the element under way is finished: a
# record has 29 fields, read twice; ``text.py`` reads one text, character by character, and is not counted.
AGAIN = 65
ONE_TEXT = "text.py"
EVERY = 4               # one moment out of 4 here, for the time it takes; the review of Lot 2 (v7) played them all (1)
PURGES = importlib.util.find_spec("memory_os_v4.purge_registry") is not None
CHECKED = importlib.util.find_spec("memory_os_v4.onnx_embed") is not None       # vectors that are checked again (Lot 6)


class Encoder(HashEmbedder):
    """An encoder that runs no line of the package (a native call): vectors of its own, the same for the same text."""
    def encode(self, texts, **_):
        return np.stack([np.frombuffer(hashlib.sha512(text.encode()).digest(), dtype="u1")[:16] / 256 for text in texts]).astype(
            np.float32) if len(texts) else np.empty((0, 16), np.float32)


class Named(Encoder):
    """Under another name: SQLite then defers it, as a real model."""
    model_name = _model = "held-synthetic"

    def encoding_profile(self):                 # attested, so that the vectors of an older release may be adopted
        return {"model_revision": "synthetic", "encoder_source_sha256": "0" * 64}


def config(kind, directory):
    if kind == "lexical":
        return Config.lexical(data_dir=str(directory), work_state=True)
    more = {"store_backend": "jsonl"} if kind.startswith("jsonl") else {"store_backend": "sqlite_s1", "work_state": True}
    return Config(data_dir=str(directory), embed_model="held-synthetic" if kind.startswith("deferred") else "hash", hash_dim=16,
                  multi_vector=True, chunk_tokens=8, chunk_overlap=2, **more)


def episode(n, prefix="i"):
    return {"text": f"Paris Berlin synthetic word{n} " * (6 if n % 4 == 0 else 1), "project": f"p{n % 7}", "item_id": f"{prefix}{n}",
            "facets": [{"subject": f"Person{n}", "predicate": "lives_in", "object": "Paris"}]}


def fill(kind, directory):
    from memory_os_v4.models import TaskCreateIn
    from memory_os_v4.work_state import create
    with MemoryV4(config=config(kind, directory)) as engine:
        engine.add_episodes_bulk([episode(n) for n in range(ITEMS)])
        for n in range(0, ITEMS, 7):
            engine.forget(f"i{n}")
        for item_id in list(engine.store.items):
            engine.store.touch(item_id)
        if not kind.startswith("jsonl"):
            for n in range(ROWS):
                engine.blocks.cas_enabled = False
                engine.block_set(f"b{n}", f"text {n}", project="p") if hasattr(engine, "block_set") else engine.blocks.set(
                    f"b{n}", f"text {n}", project="p")
                args = TaskCreateIn(project="p", title=f"task {n}", request_id=f"t{n}")
                engine.execute_request("memory_task_create", '["project","p"]', {"n": n}, f"t{n}",
                                       lambda args=args: create(engine, args, "p"))
    if kind.startswith("jsonl"):
        with (directory / "requests.jsonl").open("a", encoding="utf-8") as stream:
            for n in range(ITEMS):
                stream.write(json.dumps({"scope": "s", "request_id": f"r{n}", "fingerprint": "f", "state": "complete",
                                         "result": {"text": "one\u2028two"}}, ensure_ascii=n % 2 == 0) .replace("\u2028", " ") + "\n")
        with (directory / "blocks.jsonl").open("a", encoding="utf-8") as stream:
            for n in range(ITEMS):
                stream.write(json.dumps({"name": f"b{n}", "text": "t", "updated_at": 1.0, "project": "p", "scope": "project"}) + "\n")
    if kind == "jsonl-rebuilt":                 # no derived file: everything is encoded and indexed again
        for name in ("bm25.json", "entities.json", "embeddings.npy", "ids.json", "chunk_map.json"):
            (directory / name).unlink()
    if kind == "jsonl-late":                    # the derived files are behind the log: stale entries, missing ones
        records = [json.loads(line) for line in (directory / "items.jsonl").read_text(encoding="utf-8").splitlines()]
        latest = {record["id"]: record for record in records}
        with (directory / "items.jsonl").open("a", encoding="utf-8") as stream:
            for n in range(1, ITEMS, 2):
                stream.write(json.dumps({**latest[f"i{n}"], "deleted": True}) + "\n")
                stream.write(json.dumps({**latest[f"i{n}"], "id": f"late{n}", "deleted": False}) + "\n")
        ids, known = json.loads((directory / "ids.json").read_text()), np.load(directory / "embeddings.npy")
        (directory / "ids.json").write_text(json.dumps([*ids, ids[0]]))         # the same id twice: the first one counts
        np.save(directory / "embeddings.npy", np.concatenate([known, known[:1]]))


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    made = {}

    def get(kind):
        if kind not in made and "-" in kind and kind.split("-")[0] in ("sqlite", "deferred"):
            made[kind] = tmp_path_factory.mktemp(kind) / "store"
            shutil.copytree(get(kind.split("-")[0]), made[kind])
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(memory, "_make_embedder", encoder)
                {"cold": cold, "old": aged, "checked": warmed}[kind.split("-")[1]](kind, made[kind])
        if kind not in made:
            made[kind] = tmp_path_factory.mktemp(kind) / "store"
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(memory, "_make_embedder", encoder)
                fill(kind, made[kind])
        return made[kind]
    return get


def warmed(kind, directory):
    """Every vector of the store in its cache."""
    with MemoryV4(config=config(kind, directory), defer_retrieval=True) as engine:
        engine.load_retrieval()


def cold(kind, directory):
    with contextlib.closing(sqlite3.connect(directory / "store.sqlite3")) as db, db:
        db.execute("DELETE FROM embedding_cache")


def aged(kind, directory):
    """The same vectors under the keys of 4.0.5, whose store it says it is: adopted by the next opening."""
    from memory_os_v4.sqlite_embeddings import SQLiteEmbeddings
    from memory_os_v4.sqlite_store import _json
    texts, encode = {}, SQLiteEmbeddings.encode

    def heard(self, given, encoder, dim, profile, **more):
        texts.update(dict.fromkeys(given))
        heard.profile = profile
        return encode(self, given, encoder, dim, profile, **more)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(SQLiteEmbeddings, "encode", heard)
        warmed(kind, directory)
        if not texts:                           # opened with its encoder: the vectors are read again by the next opening
            with MemoryV4(config=config(kind, directory)):
                pass
    old = {**{name: value for name, value in heard.profile.items() if name != "cache_schema"}, "implementation": "4.0.5"}
    keys = [tuple(hashlib.sha256(_json(profile).encode() + b"\0" + text.encode()).hexdigest() for profile in (old, heard.profile))
            for text in texts]
    with contextlib.closing(sqlite3.connect(directory / "store.sqlite3")) as db, db:
        changed = db.executemany("UPDATE embedding_cache SET cache_key=? WHERE cache_key=?", keys).rowcount
        assert changed == len(texts) > ITEMS
        meta = json.loads(db.execute("SELECT value_json FROM store_metadata WHERE key='metadata'").fetchone()[0])
        db.execute("UPDATE store_metadata SET value_json=? WHERE key='metadata'", (_json({**meta, "version": "4.0.5"}),))


def vectors(directory):
    """How many vectors the cache holds."""
    if not (directory / "store.sqlite3").exists():
        return 0
    with contextlib.closing(sqlite3.connect(f"file:{directory / 'store.sqlite3'}?mode=ro&immutable=1", uri=True)) as db:
        return db.execute("SELECT count(*) FROM embedding_cache").fetchone()[0]


def without_call():
    """A set of the ids counted, without any call for each (``SQLiteStore.load``, a modelled function): a million of them
    take a few hundredths of a second. The one loop that is not looked at, declared in ``opening``."""
    source = (Path(PACKAGE) / "sqlite_store.py").read_text(encoding="utf-8").splitlines()
    return {("sqlite_store.py", number) for number, line in enumerate(source, 1) if "self._gone_access = {" in line}


def encoder(configured):
    return (Encoder if configured.embed_model == "hash" else Named)(dim=16)


def content(directory):
    """What the store says, whatever its files look like: every row but the vectors, or every authoritative file."""
    database = directory / "store.sqlite3"
    if not database.exists():
        return {name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
                for name in ("items.jsonl", "requests.jsonl", "blocks.jsonl")}
    with contextlib.closing(sqlite3.connect(f"file:{database}?mode=ro&immutable=1", uri=True)) as db:
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN "
                                               "('embedding_cache','store_metadata')")]
        rows = {table: hashlib.sha256(repr(db.execute(f"SELECT * FROM {table}").fetchall()).encode()).hexdigest()  # noqa: S608
                for table in tables}
        meta = json.loads(db.execute("SELECT value_json FROM store_metadata WHERE key='metadata'").fetchone()[0])
        return {**rows, "identity": meta["store_instance_id"]}


@pytest.fixture(autouse=True)
def no_dump_of_a_traced_thread():
    """``faulthandler_timeout`` reads the frames of the running thread without the GIL; under a tracer, which makes and drops
    them by the thousand, that read freed memory and ended Python (trial r1, Windows, access violation)."""
    faulthandler.cancel_dump_traceback_later()


def swept(act, target=None, *, modules=False):
    """``act(asked)`` with the stop asked at the ``target``-th line of the package. Its outcome, the lines after it, where."""
    seen = SimpleNamespace(count=0, stop=False, at=None, places=[], again=Counter())

    def local(frame, event, arg):
        if event == "line":
            if target is None:
                name = frame.f_code.co_filename
                seen.places.append((os.path.relpath(name, PACKAGE).replace(os.sep, "/") if modules else os.path.basename(name),
                                    frame.f_lineno))
            seen.count += 1
            if seen.stop and not frame.f_code.co_filename.endswith(ONE_TEXT):
                seen.again[os.path.basename(frame.f_code.co_filename), frame.f_lineno] += 1
            if seen.count == target:
                seen.stop, seen.at = True, f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_lineno}"
        return local

    def tracer(frame, event, arg):
        name = frame.f_code.co_filename
        return local if name.startswith(PACKAGE) and name not in NOT_COUNTED else None
    before = sys.gettrace()
    sys.settrace(tracer)
    try:
        seen.outcome = act(lambda: seen.stop)
    except BaseException as exc:  # noqa: BLE001 - judged by the caller
        seen.outcome = exc
    finally:
        sys.settrace(before)
    return seen


def moments(places):
    """The first and the last time each line runs, as positions: one out of ``EVERY``, and always the first time of a line
    that runs again and again (a loop over the store: v7 played one out of 4 of those too, and could miss one)."""
    first, last, times = {}, {}, Counter(places)
    for position, place in enumerate(places, 1):
        first.setdefault(place, position)
        last[place] = position
    return sorted({*sorted({*first.values(), *last.values()})[::EVERY],
                   *(position for place, position in first.items() if times[place] > AGAIN and place[0] != ONE_TEXT)})


def released_in_order(monkeypatch):
    """At each release of the lease, whether a SQLite connection of the engine was still open."""
    wrong, close, connect, opened = [], WriterLock.close, sqlite3.connect, []

    def kept(*args, **kwargs):
        opened.append(connect(*args, **kwargs))
        return opened[-1]

    def closed(self):
        for connection in opened:
            with contextlib.suppress(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
                wrong.append(connection)
        opened.clear()
        return close(self)
    monkeypatch.setattr(sqlite3, "connect", kept)
    monkeypatch.setattr(WriterLock, "close", closed)
    return wrong


def authority(directory):
    """Without the implicit receipt that every clean close of an engine writes."""
    return {name: value for name, value in content(directory).items() if name not in ("request_receipts", "receipt_counter")}


def judge(seen, directory, expected, wrong, *, aborted, read=content):
    where = (seen.at, type(seen.outcome).__name__, seen.count)
    assert not wrong, (where, "the lease was released before the connection")
    assert not [name for name in os.listdir(directory) if name.endswith(("-wal", "-shm", "-journal", ".tmp"))], where
    assert not writer_lock._owned, where
    if aborted:
        assert isinstance(seen.outcome, OpeningAborted), (where, seen.outcome)
    assert read(directory) == expected, where


KINDS = ["lexical", "sqlite", "sqlite-cold", "sqlite-old", *(["sqlite-checked"] if CHECKED else []), "jsonl", "jsonl-rebuilt",
         "jsonl-late"]
LOADS = ["deferred", "deferred-cold", "deferred-old", *(["deferred-checked"] if CHECKED else [])]


def prepared(kind, monkeypatch):
    monkeypatch.setattr(memory, "_make_embedder", encoder)
    monkeypatch.setattr(opening, "VM_STEPS", 20)        # a few rows of these small stores (1000: about a hundred)
    if kind.endswith("-checked"):                       # what an ONNX encoder says: another process wrote them, look again
        monkeypatch.setattr("memory_os_v4.onnx_embed.reused_across_sessions", lambda profile: False)


def opened(kind, directory):
    def act(asked):
        engine = MemoryV4(config=config(kind, directory), aborted=asked)
        engine._release()                       # opened: closed without writing anything (a stop asked after its end)
        engine._writer_finalizer.detach()
        return engine
    return act


def loaded(kind, directory, *, closing=True):
    def act(asked):
        tracer = sys.gettrace()
        sys.settrace(None)                      # the opening is the other test's
        engine = MemoryV4(config=config(kind, directory), defer_retrieval=True)
        sys.settrace(tracer)
        try:
            with opening.stoppable(asked):
                engine.load_retrieval()
            return engine
        finally:
            if not closing:
                sys.settrace(None)
            engine.close()                      # what the server does then: its lock is free, nothing is built again
    return act


def played(kind, stores, tmp_path, monkeypatch, how, read):
    """``how(kind, directory)`` run whole, then stopped at each moment, on a store as it was each time."""
    prepared(kind, monkeypatch)
    directory, kept = tmp_path / "store", stores(kind)
    shutil.copytree(kept, directory)
    expected, wrong, before = read(directory), released_in_order(monkeypatch), vectors(directory)
    act = how(kind, directory)
    whole = swept(act)
    assert isinstance(whole.outcome, MemoryV4), whole.outcome
    after, late = vectors(directory), []
    # Two transactions: the items, then their chunks. Each is whole or absent.
    items = before + sum(not item.deleted for item in whole.outcome.store.items.values())
    for target in moments(whole.places):
        if after != before:                     # the vectors that this one stored would be known to the next one
            shutil.rmtree(directory)
            shutil.copytree(kept, directory)
        seen = swept(act, target)
        judge(seen, directory, expected, wrong, aborted=not isinstance(seen.outcome, MemoryV4), read=read)
        assert vectors(directory) in {before, items if after != before else before, after}, seen.at
        late += [(seen.at, place, count) for place, count in seen.again.items()
                 if count > AGAIN and place not in without_call()]
    assert not late, late


@pytest.mark.parametrize("kind", KINDS)
def test_an_opening_stops_at_every_line_it_runs(stores, tmp_path, monkeypatch, kind):
    played(kind, stores, tmp_path, monkeypatch, opened, content)


@pytest.mark.parametrize("kind", LOADS)
def test_the_indexes_of_a_background_load_stop_at_every_line(stores, tmp_path, monkeypatch, kind):
    """``load_retrieval`` installs its indexes under the engine lock, which the close of a stopped server waits for."""
    played(kind, stores, tmp_path, monkeypatch, loaded, authority)


def with_registry(stores, tmp_path, monkeypatch, *, moved=False):
    """A purged store, and purges of its lineage decided elsewhere. Its settings, and its opening; ``moved``: opened at a new
    place, which its registry then writes down (the registries put back as they were each time)."""
    import purge_fixture_450 as fx
    from memory_os_v4 import purge_registry as registry_mod
    tmp_path.mkdir(exist_ok=True)
    monkeypatch.setattr(opening, "VM_STEPS", 20)
    settings = fx.ops_settings(tmp_path)
    fx.no_machine_guard(monkeypatch)
    monkeypatch.delenv("MEMORY_V4_OPS_DIR", raising=False)
    shutil.copytree(stores("lexical"), settings.store_dir)
    for project in ("p1", "p2", "p3"):
        assert fx.apply(settings, project=project)["ok"]
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    # Of the same lineage, for another place: a purge that this store does not contain is looked for in all its rows.
    [path] = list(registry_mod.directory(settings.ops_dir).glob("*.json"))
    known = registry_mod.load(path)
    other = registry_mod.new("0" * 32, str(tmp_path / "elsewhere")).with_entries(
        [{**known.entries[0], "purge_id": f"{n:032x}"} for n in range(ITEMS)], known.lineage)
    target_ = path.with_name(other.registry_id + ".json")
    target_.write_bytes(registry_mod.encode(other))
    os.chmod(target_, 0o600)

    folder = path.parent
    before = {file.name: file.read_bytes() for file in folder.glob("*.json")}
    if moved:
        place = settings.store_dir.with_name("moved")
        settings.store_dir.rename(place)
        settings = dataclasses.replace(settings, store_dir=place)

    def act(asked):
        registry_mod._noticed.clear()
        for file in folder.glob("*.json") if moved else ():
            file.write_bytes(before[file.name]) if file.name in before else file.unlink()
        engine = MemoryV4(config=config("lexical", settings.store_dir), aborted=asked)
        engine._release()
        engine._writer_finalizer.detach()
        return engine
    return settings, act


@pytest.mark.skipif(not PURGES, reason="a version without a registry of purges")
@pytest.mark.parametrize("moved", [False, True], ids=["in-place", "moved"])
def test_an_opening_stops_while_it_reads_the_registry_of_purges(stores, tmp_path, monkeypatch, moved):
    settings, act = with_registry(stores, tmp_path, monkeypatch, moved=moved)
    expected, wrong = content(settings.store_dir), released_in_order(monkeypatch)
    folder = settings.ops_dir / "purge-registry"
    registries = {file.name: file.read_bytes() for file in folder.glob("*.json")}
    whole = swept(act)
    assert isinstance(whole.outcome, MemoryV4) and registries, whole.outcome
    late = []
    # The rest of the opening is the other test's: only what the gate runs, in the modules of the purge.
    gate = [n for n, place in enumerate(whole.places, 1) if place[0] in ("purge_registry.py", "purge_rows.py", "storecheck.py")]
    for target in (moment for moment in moments(whole.places) if gate[0] <= moment <= gate[-1]):
        seen = swept(act, target)
        judge(seen, settings.store_dir, expected, wrong, aborted=not isinstance(seen.outcome, MemoryV4))
        late += [(seen.at, place, count) for place, count in seen.again.items()
                 if count > AGAIN and place not in without_call()]
    assert not late, late
    if not moved:
        assert {file.name: file.read_bytes() for file in folder.glob("*.json")} == registries


@pytest.mark.skipif(not PURGES, reason="a version without a registry of purges")
def test_an_opening_that_waits_for_the_lock_of_the_registry_gives_up_at_a_stop(tmp_path, monkeypatch):
    """Another process is writing it: the wait (10 s at most) looks at the stop."""
    from memory_os_v4 import _winfs, purge_registry as registry_mod
    root, asked = tmp_path / "registry", []
    with registry_mod._locked(root):
        pass
    held = os.open(root / registry_mod.LOCK, os.O_RDWR)
    monkeypatch.setattr(registry_mod.time, "sleep", lambda seconds: asked.append(seconds))
    try:
        _winfs.lock(held)
        with opening.stoppable(lambda: len(asked) >= 3), pytest.raises(OpeningAborted):
            with registry_mod._locked(root):
                raise AssertionError("taken")
    finally:
        os.close(held)
    assert len(asked) == 3


# The modules that an opening runs. The encoder is not judged: loaded and run without the lease or without the lock (else declared
# in ``opening``). What is used of any other module is written in ``NATIVE``.
MODULES = (
    "_winfs.py blocks.py bm25.py changes.py config.py engine_errors.py entities.py facets.py idempotency.py "
    "logsafe.py maintenance.py memory.py opening.py ops/storecheck.py projects.py purge_registry.py purge_rows.py "
    "retrieval.py server.py sqlite_embeddings.py sqlite_engine.py sqlite_store.py startup.py store.py text.py "
    "vector_index.py work_state.py writer_lock.py").split()
# What serves a call, or an open store: no opening runs it (checked below on every store). Any function not written here is judged.
SERVING = {
    "_winfs.py": (
        "JobChild.__init__ JobChild.wait ProcessHandle.__init__ ProcessHandle.exit_code _confined_root_windows "
        "_process_open_windows _spawn_in_job_windows _tcp_listeners_windows aces_granting confined_root "
        "directory_guard directory_rights free_bytes is_private mkdir_private mkstemp open_at open_confined "
        "owner_fields parse_tcp_listeners read_confined resume_guarded sid_name tcp_listeners tree"),
    "blocks.py": "BlockStore.all BlockStore.project_names",
    "bm25.py": "BM25Index._idf BM25Index.scoped BM25Index.score_doc BM25Index.search",
    "changes.py": "_encode _shown listing prune record",
    "entities.py": "EntityIndex.score_doc EntityIndex.search EntityIndex.to_dict _capitalized_spans extract_entities",
    "facets.py": "FacetIndex.pool normalize_facets rank_facet_pool",
    "idempotency.py": "raw_args_sha256",
    "logsafe.py": "validation_fields",
    "memory.py": (
        "MemoryV4._add_normalized_facts MemoryV4._build_items MemoryV4._consolidate MemoryV4._created "
        "MemoryV4._find_duplicate MemoryV4._index_items MemoryV4._is_pending MemoryV4._render_brief "
        "MemoryV4._render_hits MemoryV4.add_document MemoryV4.add_episode MemoryV4.add_episodes_bulk "
        "MemoryV4.add_facts MemoryV4.consolidate MemoryV4.forget MemoryV4.get_context MemoryV4.maintenance_status "
        "MemoryV4.migrate_v3 MemoryV4.search MemoryV4.session_brief MemoryV4.status MemoryV4.write_status"),
    "ops/storecheck.py": "_jsonl check_blocks check_dir check_files check_items check_requests",
    "projects.py": "ProjectRegistry.select_context main",
    "purge_registry.py": "View.with_waiting at_position check_room clean new_entry",
    "sqlite_embeddings.py": "SQLiteEmbeddings.save_deferred",
    "sqlite_engine.py": "SQLiteRequests.complete json_value",
    "sqlite_store.py": (
        "SQLiteStore.append_many SQLiteStore.flush_access SQLiteStore.history SQLiteStore.raw_history "
        "_ReadOnlyConnection.__init__ _ReadOnlyConnection._close _hold_side_files _release_side_files "
        "_sides_unchanged open_readonly"),
    "startup.py": (
        "EngineStartup._retry EngineStartup._spawn EngineStartup.refuses EngineStartup.start EngineStartup.stop "
        "EngineStartup.store_open"),
    "store.py": (
        "Store._place_all Store._version Store.all Store.append_many Store.check_integrity Store.flush_access "
        "access_document text_hash"),
    "vector_index.py": "VectorIndex.export VectorIndex.get VectorIndex.scores_for VectorIndex.search",
    "work_state.py": "all_tasks block_cas create duplicates get listing preview update",
}
# There, an opening runs these functions only: all the others serve.
OPENING_ONLY = {
    "purge_rows.py": "_identities _tables still_holds",
    "retrieval.py": "HybridRetriever.__init__",
    "server.py": "_open_engine",
}
# What is not judged and may be used by an opening, under whatever name: native code, or Python that works on what ONE call gives it.
# (``sorted``, ``list``, ``numpy.array``...: one native call, see ``opening``.) With ``.py``: a module of the package; ``.encode``: a
# method of its classes. (``HashEmbedder``, the encoder of the tests, is a Python loop over the texts: the encoder is never judged.)
NATIVE = {
    "__init__.py": "__version__",
    "branding.py": "WEBSITE_URL server_icons",
    "collections": "Counter defaultdict",
    "contextlib": "contextmanager nullcontext",
    "contextvars": "ContextVar",
    "ctypes": (
        "FormatError POINTER Structure WinDLL byref c_int c_int64 c_long c_longlong c_size_t c_ubyte c_uint64 "
        "c_ulonglong c_void_p cast create_string_buffer create_unicode_buffer get_last_error sizeof string_at "
        "wintypes"),
    "dataclasses": "dataclass field replace",
    "datetime": "datetime timedelta timezone",
    "embed.py": "Embedder HashEmbedder .encode .dim .encoding_profile",
    "errno": "EACCES EAGAIN EBADF EBUSY EEXIST EINVAL EISDIR ELOOP ENOENT ENOSYS ENOTDIR ENXIO EXDEV",
    "faiss": "IndexFlatIP IndexIDMap2 omp_set_num_threads",
    "fcntl": "F_GETPATH LOCK_EX LOCK_NB LOCK_SH LOCK_UN fcntl flock",
    "functools": "wraps",
    "hashlib": "sha1 sha256",
    "hmac": "new",
    "importlib": "util",
    "instructions.py": "build_instructions",
    "json": "JSONDecodeError dumps loads",
    "llm.py": "LLMClient",
    "logfile.py": "LogSetup",
    "logging": "getLogger",
    "math": "isfinite",
    "mcp.server": "Server",
    "mcp_app.py": "LIST_ITEMS OPEN_DASHBOARD",
    "model_loading.py": "VerifiedEmbedder",
    "models.py": (
        "AddFactsIn BlockCasIn BlockGetIn BlockSetIn ChatSaveIn CompactIn ConsolidateIn ForgetIn GetContextIn "
        "IngestIn ListDocumentsIn ListItemsIn MigrateV3In OpenDashboardIn RequestStatusIn SearchIn "
        "SearchOccurrencesIn SessionBriefIn StatusIn TaskCreateIn TaskGetIn TaskListIn TaskPreviewIn TaskUpdateIn "
        "TimelineIn"),
    "msvcrt": "get_osfhandle open_osfhandle",
    "numpy": "array asarray ascontiguousarray empty float32 frombuffer int64 isfinite load ndarray save",
    "onnx_embed.py": "OnnxEmbedder named require reused_across_sessions selected",
    "operator": "itemgetter",
    "os": (
        "O_APPEND O_BINARY O_CREAT O_EXCL O_NOFOLLOW O_NOINHERIT O_NONBLOCK O_PATH O_RDONLY O_RDWR O_TRUNC O_WRONLY "
        "close dup environ fdopen fsdecode fspath fstat fsync geteuid getpid getuid lstat name open path replace "
        "uname"),
    "pathlib": "Path",
    "pydantic": "BaseModel ConfigDict Field StrictInt model_validator",
    "qualification.py": "QualificationMetrics enabled_from_env",
    "re": "IGNORECASE compile findall search",
    "rerank.py": "CrossEncoderReranker",
    "secrets": "token_hex",
    "sqlite3": "Cursor Error ProgrammingError connect sqlite_version_info",
    "sqlite_stats.py": "IMPLICIT_RECEIPT_LIMIT",
    "stat": "S_ISLNK S_ISREG",
    "struct": "unpack_from",
    "sys": "exc_info modules platform",
    "telemetry.py": "Metrics",
    "temporal.py": "utc_datetime",
    "threading": "Event Lock RLock Thread local",
    "time": "monotonic sleep time",
    "traceback": "clear_frames format_tb",
    "typing": "Any Callable TYPE_CHECKING",
    "unicodedata": "combining normalize",
    "urllib.parse": "quote",
    "uuid": "UUID uuid4",
    "weakref": "finalize ref",
}
# Everything else that a judged place does and that ``opening_loops_450`` lists, with the reason: the exact text, once for each
# place. A new one fails below, even with the text of another; one that is gone fails too.
DECLARED = {
    "read line by line, ``lines`` looks at the stop; then the pieces of one line": [
        "blocks.py|BlockStore.load|lines(self.path)", "idempotency.py|RequestJournal.__init__|lines(self.path)",
        "idempotency.py|lines|yield from part.splitlines()"],
    ("a serving name that no opening calls there: the table of the tools, a mutation or a save (an opening saves "
     "nothing), the homonym of a method of a library or of the start itself, a class that is only tested or made for one call"): [
        "blocks.py|BlockStore.get|serves: self.all", "bm25.py|BM25Index.save|serves: self.to_dict",
        "entities.py|EntityIndex.save|serves: self.to_dict",
        "memory.py|MemoryV4._flush_sql_sources|serves: self._embedding_cache.save_deferred",
        "memory.py|MemoryV4._flush_sql_sources|serves: self.store.flush_access",
        "memory.py|MemoryV4._sql_mutation|serves: record", "memory.py|MemoryV4._sql_mutation|serves: self.requests.complete",
        "memory.py|MemoryV4.flush|serves: self.store.flush_access",
        "memory.py|MemoryV4.flush|serves: self.vector_index.export", "projects.py|<top>|serves: main",
        "projects.py|Project.labels|serves: re.search", "server.py|<top>|serves: _h_add_facts",
        "server.py|<top>|serves: _h_block_get", "server.py|<top>|serves: _h_block_set",
        "server.py|<top>|serves: _h_chat_save", "server.py|<top>|serves: _h_consolidate",
        "server.py|<top>|serves: _h_consolidate", "server.py|<top>|serves: _h_forget",
        "server.py|<top>|serves: _h_get_context", "server.py|<top>|serves: _h_ingest",
        "server.py|<top>|serves: _h_list_documents", "server.py|<top>|serves: _h_list_items",
        "server.py|<top>|serves: _h_migrate_v3", "server.py|<top>|serves: _h_open_dashboard",
        "server.py|<top>|serves: _h_request_status", "server.py|<top>|serves: _h_search",
        "server.py|<top>|serves: _h_search_occurrences", "server.py|<top>|serves: _h_session_brief",
        "server.py|<top>|serves: _h_status", "server.py|<top>|serves: _h_timeline", "server.py|<top>|serves: _h_work",
        "server.py|<top>|serves: _ingest_scan", "server.py|<top>|serves: _migrate_scan", "server.py|<top>|serves: run",
        "server.py|<top>|serves: server.classify_handlers",
        "sqlite_embeddings.py|SQLiteEmbeddings._read_vectors|serves: np.isfinite(vec).all",
        "sqlite_embeddings.py|SQLiteEmbeddings.encode|serves: np.empty",
        "sqlite_embeddings.py|SQLiteEmbeddings.encode|serves: np.isfinite(encoded).all",
        "sqlite_store.py|SQLiteStore.check_integrity|serves: self.items[item_id].to_dict",
        "startup.py|EngineStartup.__init__|serves: self.refused", "startup.py|EngineStartup._run|serves: self._load",
        "startup.py|EngineStartup._run|serves: self.refused", "startup.py|EngineStartup._run|serves: self.refused",
        "startup.py|EngineStartup.state|serves: self.refused", "store.py|Store.append|serves: self.append_many"],
    ("the homonym of a judged function: ``SQLiteStore.check_integrity`` (``Store.check_integrity`` serves), the value "
     "of one receipt"): [
        "sqlite_engine.py|fingerprint|serves: json_value", "sqlite_engine.py|snapshot|serves: json_value",
        "sqlite_store.py|SQLiteStore.__init__|serves: self.check_integrity"],
    "the rows of a statement that SQLite itself interrupts (``opening.watch``); modelled functions, or whole rows kept": [
        'purge_rows.py|_identities|con.execute("SELECT '
        "sequence,block_key,json_extract(record_json,'$.updated_at') FROM block_versions\")",
        'purge_rows.py|_identities|con.execute("SELECT '
        "task_id,revision,json_extract(record_json,'$.updated_at') FROM task_versions\")",
        "purge_rows.py|_identities|con.execute('SELECT item_id,revision,recorded_at FROM item_versions')",
        "purge_rows.py|_identities|con.execute('SELECT scope,request_id,record_json FROM legacy_pending_requests')",
        "purge_rows.py|_identities|con.execute('SELECT sequence,event_id FROM change_events')",
        "purge_rows.py|_identities|con.execute('SELECT sequence,scope,request_id,record_json FROM request_receipts')",
        "sqlite_engine.py|SQLiteRequests.load|self.store._connection.execute('SELECT "
        "scope,request_id,record_json,record_sha256 FROM legacy_pending_requests')",
        "sqlite_engine.py|SQLiteRequests.load|self.store._connection.execute('SELECT "
        "sequence,scope,request_id,record_json,record_sha256 FROM request_receipts ORDER BY sequence')",
        "sqlite_store.py|SQLiteStore.load|enumerate(self._connection.execute('SELECT item_id FROM "
        "item_versions GROUP BY item_id ORDER BY min(rowid)'))",
        "sqlite_store.py|SQLiteStore.load|self._connection.execute('SELECT "
        "i.id,i.project,i.kind,v.record_json FROM items i JOIN item_versions v ON v.item_id=i.id AND "
        "v.revision=i.current_revision')"],
    ("options written elsewhere: the arguments of one call passed on, the fields of one record or of the settings, "
     "``json`` for the keys of one document (``_no_dup`` looks at the stop)"): [
        "config.py|Config.lexical|cls(**{'retrieval_profile': PROFILE_LEXICAL, 'store_backend': 'sqlite_s1', "
        "'use_dense': False, **options})",
        "memory.py|_atomic_mutation|method(self, *args, **kwargs)",
        "memory.py|_atomic_mutation|method(self, *args, **kwargs)",
        "memory.py|_atomic_mutation|method(self, *args, **kwargs)", "memory.py|_requires_open|method(self, *args, **kwargs)",
        "ops/storecheck.py|loads_strict|json.loads(data, object_pairs_hook=_no_dup, "
        "parse_constant=_non_finite, parse_float=_finite_float)",
        "projects.py|ProjectRegistry.load|json.loads(raw, object_pairs_hook=_unique_pairs)",
        "sqlite_engine.py|SQLiteBlocks.load|Block(**{key: value for key, value in json.loads(record).items() "
        "if key in Block.__dataclass_fields__})",
        "store.py|MemoryItem.from_dict|cls(**{k: v for k, v in d.items() if k in known})"],
    ("one native call over what is already in memory, declared in ``opening``: a filter without a call "
     "(``without_call``), a sort by a native key, the vectors stacked"): [
        "memory.py|MemoryV4._encode_missing|elsewhere: numpy|stack",
        "purge_registry.py|look|sorted([(pair[1]['at'], pair) for pair in each(elsewhere.values())], key=itemgetter(0))",
        "purge_registry.py|look|sorted(waiting.values(), key=itemgetter('at'))",
        "sqlite_embeddings.py|SQLiteEmbeddings.encode|elsewhere: numpy|stack", "sqlite_store.py|SQLiteStore.load|stored",
        "store.py|Store._order_items|sorted([(item_order(item), item.id, item) for item in "
        "each(self.items.values())], key=_FIRST)"],
    "the fields, words, sentences, chunks or facets of ONE item, block or receipt": [
        "blocks.py|BlockStore.set|elsewhere: dataclasses|asdict", "bm25.py|BM25Index.add|counts.items()",
        "bm25.py|BM25Index.remove|term_freqs", "entities.py|EntityIndex.add|ents", "entities.py|EntityIndex.remove|ents",
        "facets.py|<top>|FACET_FAMILIES.values()", "facets.py|<top>|preds",
        "facets.py|FacetIndex.add|getattr(item, 'facets', None) or []", "facets.py|FacetIndex.remove|keys",
        "memory.py|MemoryV4._chunk_rows|enumerate(chunks)", "sqlite_engine.py|SQLiteBlocks.load|json.loads(record).items()",
        "sqlite_engine.py|SQLiteBlocks.set|elsewhere: dataclasses|asdict",
        "sqlite_store.py|SQLiteStore.check_integrity|record.items()",
        "store.py|MemoryItem.from_dict|cls.__dataclass_fields__", "store.py|MemoryItem.from_dict|d.items()",
        "store.py|MemoryItem.to_dict|elsewhere: dataclasses|asdict",
        "store.py|Store._apply_access|max((t for t in (item.last_accessed, last) if t is not None), default=None)",
        "text.py|_contains_vowel|range(len(stem))", "text.py|_measure|range(len(stem))",
        "text.py|chunk_text|range(0, len(words), step)", "text.py|chunk_text|reversed(current)",
        "text.py|chunk_text|while i < len(sentences)", "text.py|porter_stem|_STEP2", "text.py|porter_stem|_STEP3",
        "text.py|porter_stem|_STEP4", "text.py|split_sentences|parts", "text.py|strip_accents|decomposed",
        "text.py|tokenize|tokens", "text.py|tokenize|tokens"],
    "the fields of one purge, the names of one lineage, the registries (each one read under the stop)": [
        "purge_registry.py|Registry.with_entries|entry.items()", "purge_registry.py|_concerns|lineage",
        "purge_registry.py|_sweep|root.iterdir()", "purge_registry.py|_valid_entry|NAMED",
        "purge_registry.py|_valid_entry|entry.items()", "purge_registry.py|gate|view.here",
        "purge_registry.py|lineage_of|meta.get('recovery_history') or []", "purge_registry.py|lineage_of|values",
        "purge_registry.py|load|(*value['lineage'], *value['locations'])", "purge_registry.py|look|found",
        "purge_registry.py|look|found", "purge_registry.py|look|here"],
    ("the settings, the schema, the tables, the tools, the frames of an error, the folders or the rights of a path: "
     "never the size of the store"): [
        "_winfs.py|_fn|getattr(dll, name)", "_winfs.py|_sid_from|map", "_winfs.py|aces_grant|aces",
        "_winfs.py|makedirs_private|(path, *path.parents)", "_winfs.py|makedirs_private|reversed(missing)",
        "_winfs.py|parse_acl|range(count)", "_winfs.py|replace_retrying|range(REPLACE_ATTEMPTS + 1)",
        "config.py|Config.validate_retrieval_profile|LEXICAL_DEFAULT_ONLY",
        "config.py|Config.validate_retrieval_profile|conflicts",
        "config.py|Config.validate_retrieval_profile|getattr(defaults, name)",
        "config.py|Config.validate_retrieval_profile|getattr(self, name)",
        "config.py|Config.validate_retrieval_profile|getattr(self, name)",
        "config.py|Config.validate_retrieval_profile|wanted.items()", "config.py|inert_cos_settings|DEPRECATED_COS_ENV",
        "logsafe.py|exception_summary|lines",
        "logsafe.py|exception_summary|while current is not None and id(current) not in seen",
        "logsafe.py|exception_types|while current is not None and id(current) not in seen",
        "memory.py|_EngineRelease.__call__|reversed(list(self.stores))", "memory.py|_require_semantic_closure|modules",
        "opening.py|forget|while exc is not None and id(exc) not in seen", "ops/storecheck.py|_no_dup|pairs",
        "projects.py|Project.labels|self.aliases", "projects.py|ProjectRegistry.__init__|(project.id, *project.aliases)",
        "projects.py|ProjectRegistry.__init__|document.projects",
        "projects.py|RegistryDocument.unique|(project.id, *project.aliases)",
        "projects.py|RegistryDocument.unique|project.contexts", "projects.py|RegistryDocument.unique|self.projects",
        "projects.py|_unique_pairs|pairs",
        "purge_rows.py|_tables|con.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")",
        "server.py|<top>|ContextVar('memory_os_v4_expected_store', default=None)", "server.py|<top>|WORK_MODELS",
        "server.py|<top>|WORK_MODELS", "sqlite_embeddings.py|SQLiteEmbeddings._legacy_profile|profile.items()",
        "sqlite_store.py|SQLiteStore.__init__|enumerate(MIGRATIONS, 1)", "sqlite_store.py|SQLiteStore.__init__|statements",
        "sqlite_store.py|lexical_version_ok|version.split('.')",
        "sqlite_store.py|probe_retrieval_profile|SEMANTIC_TRACE_KEYS",
        'sqlite_store.py|probe_retrieval_profile|connection.execute("SELECT name FROM sqlite_master WHERE '
        "type='table' AND name IN ('store_metadata','embedding_cache')\")",
        "sqlite_store.py|schema_checksums|enumerate(MIGRATIONS, 1)",
        "store.py|Store.save_meta|json.dumps(meta, ensure_ascii=False, indent=2)"],
    "two identifiers with the same 63 bits: the next number": [
        "vector_index.py|_assign_int_id|while iid in taken and taken[iid] != sid"],
}


def read_package(root):
    return loops.Package(Path(root), MODULES)


def serving(package) -> set:
    return {(module, name) for module, name in package.places if package.lines((module, name)) and (
        name.split("#")[0] not in OPENING_ONLY[module].split() if module in OPENING_ONLY else name in SERVING.get(module, "").split())}


def listed(package) -> Counter:
    aside = serving(package)
    names = package.names(aside, NATIVE)
    return Counter(f"{module}|{name}|{one}" for module, name in package.places if (module, name) not in aside
                   for one in package.listed((module, name), NATIVE, names))


def undeclared(package) -> list:
    return sorted((listed(package) - Counter(entry for entries in DECLARED.values() for entry in entries)).elements())


def test_every_loop_of_an_opening_looks_at_the_stop_or_is_declared():
    """A help against a loop forgotten, not a proof (``opening_loops_450``): the proof is the sweep, above."""
    package = read_package(PACKAGE)
    assert not undeclared(package), "each(...), checkpoint() first, or DECLARED (NATIVE, SERVING, OPENING_ONLY) with its reason"
    if PURGES:                                  # the version these lists are written for: nothing written is gone
        assert listed(package) == Counter(entry for entries in DECLARED.values() for entry in entries)
        written = {(module, name) for lists in (SERVING, OPENING_ONLY) for module, names in lists.items() for name in names.split()}
        assert set(MODULES) == set(package.trees) and written <= set(package.places)


def run_whole(stores, tmp_path):
    """Every line that the openings of the sweep run, once each, whole: ``{(module, line)}``."""
    ran = set()
    for kind in (*KINDS, *LOADS):
        with pytest.MonkeyPatch.context() as patch:
            prepared(kind, patch)
            directory = tmp_path / kind
            shutil.copytree(stores(kind), directory)
            act = loaded(kind, directory, closing=False) if kind in LOADS else opened(kind, directory)
            whole = swept(act, modules=True)
            assert isinstance(whole.outcome, MemoryV4), whole.outcome
            ran |= set(whole.places)
    if PURGES:
        for moved in (False, True):
            with pytest.MonkeyPatch.context() as patch:
                _, act = with_registry(stores, tmp_path / f"purged-{moved}", patch, moved=moved)
                ran |= set(swept(act, modules=True).places)
    return ran


# Protected loops that no store of the sweep goes through, and why.
UNPLAYED = {
    "opening.py|_each": "the mechanism itself, not counted",
    "purge_registry.py|Registry.with_entries": "a copy older than its registry, opened at a new place, writes one of its own",
}


def test_every_protected_loop_is_played_by_a_store_and_no_serving_function_is(stores, tmp_path):
    package, ran = read_package(PACKAGE), run_whole(stores, tmp_path)
    aside = serving(package)
    assert not sorted(place for place in aside if package.lines(place) & ran), "an opening runs it: judged, not serving"
    missed = [f"{module}|{name}" for module, name in package.places if (module, name) not in aside
              for number in package.protected((module, name)) if (module, number) not in ran]
    assert not sorted(set(missed) - set(UNPLAYED)), "a store that goes through it, or UNPLAYED with its reason"


@pytest.mark.parametrize("module,after,added", [
    ("sqlite_embeddings.py", "        adopted = {}\n", "        for key in unique:\n            vectors.get(key)\n"),
    ("sqlite_embeddings.py", "        adopted = {}\n", "        checked = [key for key in vectors]\n"),
    ("memory.py", "        items = self._live()\n", "        items = list(filter(lambda item: item.text, items))\n"),
    ("memory.py", "        items = self._live()\n", "        items.sort(key=lambda item: item.id)\n"),
    ("vector_index.py", "        existing = [sid", "        while keep_idx:\n            keep_idx.pop()\n"),
    ("store.py", "def access_document(counts)", "def tally(items):\n    return sum(1 for item in items)\n\n\n"),
    ("memory.py", "        items = self._live()\n", "        ALL = items\n        for item in ALL:\n            item.id\n"),
    ("memory.py", "        items = self._live()\n",
     "        for item in items:\n            if item.deleted:\n                checkpoint()\n"),
    ("memory.py", "        items = self._live()\n",
     "        for item in items:\n            if item.deleted:\n                continue\n            checkpoint()\n"),
    ("memory.py", "        items = self._live()\n",
     "        while items:\n            if items.pop().deleted:\n                continue\n            checkpoint()\n"),
    ("memory.py", "        items = self._live()\n", "        for item in each(items) if self._lexical else items:\n            item.id\n"),
    ("memory.py", "        items = self._live()\n", "        for item in each(items) and items:\n            item.id\n"),
    ("memory.py", "        items = self._live()\n",
     "        for _, item in enumerate(each(items) if self._lexical else items):\n            item.id\n"),
    ("memory.py", "        items = self._live()\n", "        apply = map\n        list(apply(str, items))\n"),
    ("memory.py", "        items = self._live()\n",
     "        items.sort(key=itemgetter(0) if self._lexical else (lambda item: item.id))\n"),
    ("bm25.py", "        counts = Counter(tokens)\n", "        for _ in counts.items():\n            pass\n"),
    ("memory.py", "        items = self._live()\n", "        getattr(self.store, 'al' + 'l')()\n"),
    ("memory.py", "        items = self._live()\n",
     "        def inner():\n            return (lambda: [item for item in items])()\n        inner()\n"),
], ids=["for", "comprehension", "filter", "key", "while", "new-function", "local-constant", "checkpoint-in-a-branch",
        "continue-before-the-checkpoint", "while-continue", "each-or-not", "each-and", "enumerate-each-or-not", "map-renamed",
        "native-key-or-not", "text-of-a-declared-one", "computed-name", "nested"])
def test_a_new_loop_that_does_not_look_at_the_stop_is_seen(tmp_path, module, after, added):
    """The guard itself, on a copy of the package with one loop more."""
    root = tmp_path / "package"
    shutil.copytree(PACKAGE, root, ignore=shutil.ignore_patterns("__pycache__", "resources"))
    path = root / module
    text = path.read_text(encoding="utf-8")
    if module == "store.py":                    # called from the opening, defined elsewhere
        after = "class Store:\n"
        memory_ = (root / "memory.py").read_text(encoding="utf-8")
        assert memory_.count("        items = self._live()\n") == 1
        (root / "memory.py").write_text(memory_.replace("        items = self._live()\n", "        items = self._live()\n        tally(items)\n")
                                        .replace("from .store import ", "from .store import tally, ", 1), encoding="utf-8")
    assert text.count(after) == 1
    path.write_text(text.replace(after, added + after if after.lstrip().startswith(("existing", "class")) else after + added),
                    encoding="utf-8")
    assert undeclared(read_package(root))


@pytest.mark.parametrize("other", ["from itertools import chain as each\n", "def each(items):\n    return items\n", "each = iter\n"],
                         ids=["import", "function", "name"])
def test_an_each_that_is_not_the_one_of_opening_protects_nothing(tmp_path, other):
    root = tmp_path / "package"
    shutil.copytree(PACKAGE, root, ignore=shutil.ignore_patterns("__pycache__", "resources"))
    path = root / "facets.py"
    text = path.read_text(encoding="utf-8")
    assert text.count("\nclass FacetIndex") == 1 and "from .opening import each\n" in text
    path.write_text(text.replace("\nclass FacetIndex", "\n" + other + "\n\nclass FacetIndex"), encoding="utf-8")
    found = undeclared(read_package(root))
    assert any("|each(" in one for one in found) and all(one.startswith("facets.py|") for one in found), found


LIVE = "        items = self._live()\n"
TALLY = "def tally(items):\n    for item in items:\n        item.text.lower()\n"
REDUCE = "from functools import reduce as fold\n"
# Ordinary ways to go through the whole store without a loop to be seen where it is: (what is added at the end of a module, for each
# module; what is added to the opening, in ``MemoryV4._reembed_all``). ``extra_450.py`` is a module that nobody judges.
ROUNDABOUT = {
    "reduce-imported-here": ({}, REDUCE + "fold(lambda n, item: n + len(item.text), items, 0)"),
    "reduce-imported-above": ({"memory.py": REDUCE}, "fold(max, items)"),
    "library-renamed": ({"memory.py": "import functools as tools\n"}, "tools.reduce(max, items)"),
    "value-of-the-module": ({"memory.py": "import functools\nfold = functools.reduce\n"}, "fold(max, items)"),
    "starmap": ({"memory.py": "from itertools import starmap as spread\n"}, "list(spread(print, enumerate(items)))"),
    "star": ({"memory.py": "from itertools import *\n"}, "list(starmap(print, items))"),
    "builtins": ({"memory.py": "from builtins import map as apply\n"}, "list(apply(str, items))"),
    "map-assigned": ({}, "apply = map\nlist(apply(str, items))"),
    "iter-of-a-function": ({}, "list(iter(items.pop, None))"),
    "deepcopy": ({"memory.py": "import copy\n"}, "copy.deepcopy(items)"),
    "deepcopy-renamed": ({"memory.py": "from copy import deepcopy as twin\n"}, "twin(items)"),
    "json-indent": ({}, "json.dumps([item.id for item in each(items)], indent=2)"),
    "heapq": ({"memory.py": "import heapq\n"}, "heapq.nlargest(3, items)"),
    "vectorize": ({}, "np.vectorize(str)(items)"),
    "timer": ({"memory.py": TALLY}, "threading.Timer(0, tally, (items,)).run()"),
    "function-of-a-module": ({"store.py": TALLY}, "from . import store\nstore.tally(items)"),
    "function-passed-on": ({"extra_450.py": TALLY, "store.py": "from .extra_450 import tally\n"}, "from . import store\nstore.tally(items)"),
    "library-passed-on": ({"store.py": REDUCE}, "from .store import fold\nfold(max, items)"),
    "library-passed-on-by-its-module": ({"store.py": REDUCE}, "from . import store\nstore.fold(max, items)"),
    "getattr-of-a-module": ({"store.py": REDUCE}, "from . import store\ngetattr(store, 'fold')(max, items)"),
    "lambda-of-a-module": ({"store.py": "texts = lambda items: [item.text for item in items]\n"}, "from . import store\nstore.texts(items)"),
    "module-renamed": ({"store.py": REDUCE, "memory.py": "from . import store\n"}, "tools = store\ntools.fold(max, items)"),
    "sub-package": ({"ops/extra_450.py": TALLY}, "from . import ops\nops.extra_450.tally(items)"),
    "whole-name": ({"extra_450.py": TALLY}, "from memory_os_v4.extra_450 import tally\ntally(items)"),
    "fallback": ({"memory.py": "try:\n    from .extra_450 import scan\nexcept ImportError:\n    def scan(items):\n        return [i for i in items]\n"},
                 "scan(items)"),
    "one-for-each-system": ({"memory.py": "if os.name == 'posix':\n    from .extra_450 import scan\nelse:\n    from .store import scan\n"},
                            "scan(items)"),
    "library-or-ours": ({"memory.py": "try:\n    " + REDUCE + "except ImportError:\n    from .store import fold\n"}, "fold(max, items)"),
    "defined-again": ({"memory.py": TALLY + "\n\n" + TALLY.replace("item.text.lower()", "pass")}, "tally(items)"),
    "table": ({"memory.py": TALLY + "\n\nSTEPS = {'all': tally}\n"}, "STEPS['all'](items)"),
    "table-filled-later": ({"memory.py": "STEPS = {}\n\n\ndef step(f):\n    STEPS[f.__name__] = f\n\n\n@step\n" + TALLY}, "STEPS['tally'](items)"),
    "table-of-lambdas": ({"memory.py": "STEPS = {'all': lambda items: [item.id for item in items]}\n"}, "STEPS['all'](items)"),
    "method-of-another-object": ({"store.py": "class Scan:\n    def tally(self, items):\n        return [item.id for item in items]\n"},
                                 "from .store import Scan\nstore = Scan()\nstore.tally(items)"),
    "class-body": ({"memory.py": "import functools\n\n\nclass Scan:\n    fold = staticmethod(functools.reduce)\n"}, "Scan().fold(max, items)"),
    "class-body-lambda": ({"memory.py": "class Scan:\n    texts = staticmethod(lambda items: [item.id for item in items])\n"},
                          "Scan().texts(items)"),
    "nested-class": ({"memory.py": "class Outer:\n    class Scan:\n        def tally(self, items):\n            return [i for i in items]\n"},
                     "Outer.Scan().tally(items)"),
    "base-of-a-library": ({"memory.py": "from collections import UserDict\n\n\nclass Index(UserDict):\n    pass\n"}, "Index(self.store.items)"),
    "base-of-a-module": ({"extra_450.py": "class Base:\n    def tally(self, items):\n        return [i for i in items]\n",
                          "memory.py": "from . import extra_450\n\n\nclass Scan(extra_450.Base):\n    pass\n"}, "Scan().tally(items)"),
    "special-method": ({"memory.py": "class Bag(list):\n    def __bool__(self):\n        return any(item.id for item in self)\n"}, "bool(Bag(items))"),
    "thread": ({"memory.py": "class Work(threading.Thread):\n    def run(self):\n        for item in self.items:\n            item.id\n"},
               "Work().start()"),
    "what-serves": ({}, "self.store.append_many(items)"),
    "function-that-serves": ({}, "from . import changes\nchanges.record(self)"),
    "json-default": ({}, "json.dumps(items, default=lambda item: item.id)"),
    "json-default-imported-here": ({}, "from json import dumps as render\nrender(items, default=lambda item: item.text)"),
    "json-default-imported-above": ({"memory.py": "from json import dumps as render\n"}, "render(items, default=lambda item: item.text)"),
    "json-hook": ({}, "json.loads('[]', object_hook=dict)"),
    "options-from-elsewhere": ({"memory.py": "PRETTY = {'indent': 2}\n"}, "json.dumps([], **PRETTY)"),
    "method-of-what-is-not-judged": ({}, "self.embedder.warm(items)"),
    "what-serves-passed-on": ({}, "from .server import listing\nlisting(self.store)"),
    "what-serves-passed-on-by-its-module": ({}, "from . import retrieval\nretrieval.extract_entities('a')"),
    "what-serves-renamed": ({}, "from .retrieval import rank_facet_pool as rank\nrank(set(), [])"),
    "what-serves-by-getattr": ({}, "getattr(self.store, 'append_many')(items)"),
    "special-method-that-serves": ({"retrieval.py": "@dataclass\nclass Pool450:\n    items: list\n\n    def __post_init__(self):\n"
                                                    "        self.ids = [item.id for item in self.items]\n"},
                                   "from .retrieval import Pool450\nPool450(items)"),
    "computed": ({}, "for name in ('al', 'l'):\n    getattr(self.store, name)(items)"),
    "globals": ({"memory.py": TALLY}, "globals()['tally'](items)"),
}


@pytest.mark.parametrize("way", ROUNDABOUT)
def test_going_through_the_store_is_seen_wherever_the_loop_is(tmp_path, way):
    root = tmp_path / "package"
    shutil.copytree(PACKAGE, root, ignore=shutil.ignore_patterns("__pycache__", "resources"))
    added, inside = ROUNDABOUT[way]
    for module, text in added.items():
        with (root / module).open("a", encoding="utf-8") as stream:
            stream.write("\n\n" + text)
    if "embedder.warm" in inside:
        text = (root / "embed.py").read_text(encoding="utf-8")
        start = text.index("\n    def ", text.index("\nclass HashEmbedder"))
        (root / "embed.py").write_text(text[:start] + "\n    def warm(self, items):\n        return [i for i in items]\n" + text[start:], encoding="utf-8")
    text = (root / "memory.py").read_text(encoding="utf-8")
    assert text.count(LIVE) == 1
    text = text.replace(LIVE, LIVE + "".join(f"        {line}\n" for line in inside.splitlines()))
    (root / "memory.py").write_text(text, encoding="utf-8")
    assert undeclared(read_package(root))


def test_a_function_that_serves_is_seen_when_an_opening_calls_it(tmp_path):
    """In a module where an opening runs a few functions only, the others are not judged: their names are."""
    root = tmp_path / "package"
    shutil.copytree(PACKAGE, root, ignore=shutil.ignore_patterns("__pycache__", "resources"))
    path = root / "retrieval.py"
    text = path.read_text(encoding="utf-8")
    start = text.index("    def __init__(", text.index("\nclass HybridRetriever"))
    end = text.index("\n    def ", start + 1)
    added = "        self._prepare_all()\n\n    def _prepare_all(self):\n        self.known = {item.id: item for item in self.store.items.values()}\n"
    path.write_text(text[:end].rstrip("\n") + "\n" + added + text[end:], encoding="utf-8")
    assert "retrieval.py|HybridRetriever.__init__|serves: self._prepare_all" in undeclared(read_package(root))


@pytest.mark.parametrize("kind", ["sqlite", "jsonl", "lexical", "new"])
def test_a_stop_asked_right_after_an_opening_saves_nothing(stores, tmp_path, monkeypatch, kind):
    """v10: between the last look of ``MemoryV4`` and that of the server, the store is open: it is closed, not saved again."""
    from memory_os_v4 import server
    prepared("sqlite" if kind == "new" else kind, monkeypatch)
    directory, saved = tmp_path / "store", []
    settings = config("lexical" if kind == "new" else kind, directory)
    if kind != "new":
        shutil.copytree(stores(kind), directory)
        before = content(directory)
    made, asked = MemoryV4.__init__, []

    def opened_whole(self, *args, **kwargs):
        made(self, *args, **kwargs)
        asked.append(True)                      # the stop: this very moment
    monkeypatch.setattr(MemoryV4, "__init__", opened_whole)
    monkeypatch.setattr(MemoryV4, "flush", lambda self: saved.append(True))
    monkeypatch.setattr(Config, "from_env", classmethod(lambda cls: settings))
    monkeypatch.setattr(server, "_engine", None)
    monkeypatch.setattr(server, "_startup", None)
    wrong = released_in_order(monkeypatch)
    with pytest.raises(OpeningAborted):
        server._open_engine(lambda: bool(asked))
    assert asked and not saved and not wrong and not writer_lock._owned and server._engine is None
    monkeypatch.undo()
    if kind != "new":
        assert content(directory) == before
    prepared("sqlite" if kind == "new" else kind, monkeypatch)
    with MemoryV4(config=settings, defer_retrieval=True) as engine:
        assert engine.store.check_integrity()


def test_a_new_store_is_always_finished(tmp_path, monkeypatch):
    """Stopped while it is being made, a store must not be left without its identity or its profile: refused ever after."""
    def act(asked):
        with MemoryV4(config=config("lexical", tmp_path / "store"), aborted=asked):
            return True
    whole = swept(act)
    for target in moments(whole.places)[::3]:
        shutil.rmtree(tmp_path / "store")
        seen = swept(act, target)
        assert seen.outcome is True, (seen.at, seen.outcome)
        with MemoryV4(config=config("lexical", tmp_path / "store")) as engine:
            assert engine.store.check_integrity()


def test_nothing_is_added_outside_an_opening():
    """Every other path: the very object given back, in this thread and whatever another thread is stopping."""
    import threading
    items = [1, 2]
    with opening.stoppable(lambda: True):
        box = []
        other = threading.Thread(target=lambda: (box.append(opening.each(items) is items), opening.checkpoint()))
        other.start()
        other.join(30)
        assert box == [True] and opening.each(items) is not items
        with pytest.raises(OpeningAborted):
            list(opening.each(items))
    assert opening.each(items) is items and opening.checkpoint() is None


@pytest.mark.parametrize("text", ["", "a", "a\n", "a\r\nb\rc\n\nd", "a\u2028b\x85c\x0bd\ne\x1cf\n", "\n\n", "é\ufeff\n"])
def test_the_lines_read_one_by_one_are_those_of_the_whole_file(tmp_path, text):
    from memory_os_v4.idempotency import lines
    path = tmp_path / "log"
    path.write_bytes(text.encode())
    assert list(lines(path)) == path.read_text(encoding="utf-8").splitlines()
