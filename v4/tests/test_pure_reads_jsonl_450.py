"""4.5.0, Lot 3: ``test_pure_reads_450`` on JSONL and on SQLite with the hash encoder.

Semantic profile (faiss), no model: like ``test_empty_validity_window_jsonl_450``, this module belongs to the semantic
suites and to the lexical ``ignore`` lists (the lexical cells run the lexical module).
"""
from contextlib import closing
import json
import sqlite3

import pytest

import access_reference_450 as golden
import ranking_paths_450 as ways
from memory_os_v4 import MemoryV4, server
from test_pure_reads_450 import PATHS_441, RANKING, access, ok, seed
from test_pure_reads_450 import *  # noqa: F401,F403 - the tests, collected here with the backends below


@pytest.fixture(params=["jsonl_hash", "sqlite_hash"])
def backend(request):
    return request.param


def test_the_access_counts_follow_a_migration_to_sqlite_and_an_export_back(tmp_path, monkeypatch):
    """Neither conversion may lose them: the archive of the source is not what the engine reads."""
    from memory_os_v4.sqlite_migrate import export, migrate

    def use(directory, kind, queries=()):
        engine = MemoryV4(config=golden.config(directory, kind))
        monkeypatch.setattr(server, "_engine", engine)
        try:
            if not engine.store.all():
                seed()
            for query in queries:
                ok("memory_search", query=query, project="p", top_k=3)
            return access(engine)
        finally:
            engine.close()

    source, target, back = tmp_path / "jsonl", tmp_path / "sqlite", tmp_path / "back"
    counted = use(source, "jsonl_hash", ["billing cluster", "case 2"])
    assert counted and (source / "access.json").is_file()
    document = json.loads((source / "access.json").read_text())
    (source / "access.json").write_text(json.dumps({**document, "gone": {"count": 4, "last": 1.0}}))    # no such item
    report = migrate(source, target, apply=True)
    assert report["comparison"] and migrate(source, target)["already_migrated"] is True
    with closing(sqlite3.connect(target / "store.sqlite3")) as db:           # the count of no item is not imported
        assert db.execute("SELECT count(*) FROM store_metadata WHERE key='access:gone'").fetchone()[0] == 0
    assert use(target, "sqlite_hash") == counted
    more = use(target, "sqlite_hash", ["open case 4"])
    assert sum(count for count, _ in more.values()) > sum(count for count, _ in counted.values())
    export(target, back)
    assert use(back, "jsonl_hash") == more


def test_a_migration_whose_counts_differ_from_the_source_is_refused(tmp_path, monkeypatch):
    """The exhaustive comparison covers the counts: one lost on the way refuses the whole migration."""
    from memory_os_v4 import sqlite_migrate
    source = tmp_path / "jsonl"
    engine = MemoryV4(config=golden.config(source, "jsonl_hash"))
    monkeypatch.setattr(server, "_engine", engine)
    try:
        seed()
        ok("memory_search", query="billing cluster", project="p", top_k=3)
    finally:
        engine.close()
    original = sqlite_migrate.access_document
    monkeypatch.setattr(sqlite_migrate, "access_document", lambda counts: dict(list(original(counts).items())[1:]))
    with pytest.raises(ValueError, match="Exhaustive migration comparison failed"):
        sqlite_migrate.migrate(source, tmp_path / "sqlite", apply=True)
    assert not (tmp_path / "sqlite").exists()


def test_equal_dense_scores_are_ranked_by_id_not_by_the_order_of_the_index():
    """Three identical vectors added in no id order: the dense candidates come in id order (4.5.0, Lot 3)."""
    from types import SimpleNamespace
    import numpy as np
    from memory_os_v4.retrieval import HybridRetriever
    from memory_os_v4.vector_index import VectorIndex
    index = VectorIndex(4)
    vector = np.asarray([[0.5, 0.5, 0.5, 0.5]], dtype=np.float32)
    for item_id in ("m", "z", "a", "q"):
        index.add([item_id], vector)
    retriever = SimpleNamespace(config=SimpleNamespace(multi_vector=False), vector_index=index)
    found = HybridRetriever._dense_candidates(retriever, vector[0], 4)
    assert [item_id for item_id, _ in found] == ["a", "m", "q", "z"] and len({score for _, score in found}) == 1


@pytest.mark.parametrize("seed", range(6))
def test_more_equal_dense_scores_than_candidates_are_cut_in_id_order(seed):
    """Codex r1 B4: 40 identical vectors, 8 wanted. The 8 candidates are the 8 smallest ids whatever the order of the
    index (FAISS keeps an arbitrary 8 of the 40 at its own cut), and a better vector still comes first."""
    import random
    from types import SimpleNamespace
    import numpy as np
    from memory_os_v4.retrieval import HybridRetriever
    from memory_os_v4.vector_index import VectorIndex
    ids = [f"t{n:02d}" for n in range(40)]
    random.Random(seed).shuffle(ids)
    vector = np.asarray([[0.5, 0.5, 0.5, 0.5]], dtype=np.float32)
    best = np.asarray([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32)
    index = VectorIndex(4)
    for item_id in ids[:20]:
        index.add([item_id], vector)
    index.add(["zz-best"], (vector + best) / np.linalg.norm(vector + best))
    index.add(ids[20:], np.repeat(vector, 20, axis=0))
    expected = sorted(ids)[:8]
    query = best[0]                                                     # 0.866 for "zz-best", 0.5 for the 40 others
    assert [item_id for item_id, _ in index.search(query, 9)] == ["zz-best", *expected]
    assert [item_id for item_id, _ in index.search(query, 41)] == ["zz-best", *sorted(ids)]
    assert [item_id for item_id, _ in index.search(query, 1)] == ["zz-best"]
    retriever = SimpleNamespace(config=SimpleNamespace(multi_vector=False), vector_index=index)
    assert [item_id for item_id, _ in HybridRetriever._dense_candidates(retriever, query, 9)] == ["zz-best", *expected]


@pytest.mark.parametrize("seed", range(6))
def test_multi_vector_candidates_cut_equal_chunk_scores_by_their_item(seed):
    """Codex r1 B4, multi-vector: 30 items of 2 identical chunk vectors each, 4 items wanted, 2 chunks fetched per item
    wanted (8 of the 60). The raw cut is made in the order of the owners: the 4 smallest items, whatever the order of the
    index, and not the chunk ids in text order (``"ab::0"`` sorts after ``"ab0"``)."""
    import random
    from types import SimpleNamespace
    import numpy as np
    from memory_os_v4.retrieval import HybridRetriever
    from memory_os_v4.vector_index import VectorIndex
    items = [f"ab{n}" if n < 10 else f"ab{n:02d}x" for n in range(30)] + ["ab"]
    chunks = [(f"{item}::{c}", item) for item in items for c in range(2)]
    random.Random(seed).shuffle(chunks)
    vector = np.asarray([[0.5, 0.5, 0.5, 0.5]], dtype=np.float32)
    index = VectorIndex(4)
    for chunk_id, _ in chunks:
        index.add([chunk_id], vector)
    retriever = SimpleNamespace(config=SimpleNamespace(multi_vector=True, multi_vector_candidate_mult=2),
                                vector_index=index, store=SimpleNamespace(chunk_owner=dict(chunks)))
    found = HybridRetriever._dense_candidates(retriever, vector[0], 4)
    assert [item_id for item_id, _ in found] == sorted(items)[:4]


@pytest.mark.parametrize("fusion", ["cc", "dbsf", "rrf"])
def test_two_equal_dense_scores_are_fused_in_id_order_whatever_was_written_first(tmp_path, monkeypatch, backend, fusion):
    """The example of Codex (r1, B3), decision of Romain of 2026-12-21: the fixed order comes BEFORE the fusion, which reads
    ranks here, so two equal raw scores get different final ones, always the higher for the smaller id: 1 and 0 (``cc``
    and ``dbsf``, a whole channel tied) or 1/61 and 1/62 (``rrf``). Written "z" then "a" or "a" then "z", after 50 reads,
    a mutation that stores their accesses, and restarts. 4.4.1 (sealed) put the last one written first."""
    declared = [["a", 1 / 61], ["z", 1 / 62]] if fusion == "rrf" else [["a", 1.0], ["z", 0.0]]
    sealed = json.loads(RANKING.read_bytes())["tied"][backend][fusion]
    assert sealed == {"za": declared, "az": [["z", declared[0][1]], ["a", declared[1][1]]]}

    def reads(engine):
        monkeypatch.setattr(server, "_engine", engine)
        for turn in range(50):                                          # one of the two, then both: 4.4.1 rewrote them
            ok("memory_search", project="p", query="shared ledger entry", top_k=1 + turn % 2)
        return engine

    def restart(engine):
        engine.close()
        return MemoryV4(config=engine.config)

    def stored(engine):
        reads(engine)
        ok("memory_block_set", project="p", name="n", text="Stores the accesses.")
        return restart(engine)
    for name, between in (("nothing", lambda engine: engine), ("reads", reads), ("restart", restart), ("stored", stored),
                          ("reads after a restart", lambda engine: reads(restart(engine)))):
        for written in (("z", "a"), ("a", "z")):
            found = golden.tied(tmp_path / name, backend, fusion, written, between)
            assert [item_id for item_id, _ in found] == ["a", "z"], (name, written)
            assert [score for _, score in found] == pytest.approx([score for _, score in declared]), (name, written)


# ------------------------------------------------------------------- the neighbours of a document: their first write
@pytest.mark.parametrize("name", ["neighbours of one date", "neighbours after a clock set back"])
def test_the_neighbours_of_a_document_of_441_are_those_that_441_added(tmp_path, backend, name):
    """The counter-example of Codex (r2): "a", "c", "b" written by one ``memory_ingest`` of 4.4.1, one date and one creation
    time. The neighbour of "a" is "c", the next one written, not "b", the next id. The remaining difference is a SQLite store
    that 4.4.1 had read: it had written "a" again, last, so its neighbour became "b" at the restart. It is "c" again."""
    sealed = json.loads(PATHS_441.read_bytes())["cases"][name][backend]
    assert ways.case(tmp_path, backend, name) == {"written": ["a", "c"], "read": ["a", "c"]}
    assert sealed == {"written": ["a", "c"], "read": ["a", "c"] if backend == "jsonl_hash" else ["a", "b"]}


BOOK = ["m4", "m1", "m6", "m0", "m5", "m2", "m3"]                       # the order of the book, as 4.4.1 wrote its chunks


def write_book(settings):
    """Records of 4.4.1: one creation time and one date for the whole book, other items before, between and after."""
    # A diary too, its last day written first: the date comes before the rank.
    diary = [ways.marked(f"day{n}", f"Day {n} of the diary.", kind="doc", doc_ref="diary", event=ways.T0 + n) for n in (2, 0, 1)]
    others = [ways.marked(f"o{n}", f"Another note {n}.", project="other", created=ways.T0 + n) for n in range(4)]
    book = [ways.marked(chunk, f"Chunk {n} of the book on the relay.", kind="doc", doc_ref="book", importance=0.9)
            for n, chunk in enumerate(BOOK)]
    with MemoryV4(config=settings) as engine:
        for items in ([*others[:2], *book[:3], others[2]], diary, [*book[3:], others[3]]):
            engine._index_items(items)


def order(engine):
    engine.retriever._nbr_cache = None                                  # what a search would find, not what one has found
    found = engine.retriever._doc_ref_order()
    assert found.get("diary", ["day0", "day1", "day2"]) == ["day0", "day1", "day2"]
    return found["book"]


def test_the_order_of_a_document_does_not_follow_what_writes_its_chunks_again(tmp_path, monkeypatch, backend):
    """Reads, a mutation that fails (SQLite reloads), a consolidation that writes every chunk again, a chunk forgotten: the
    order stays the one of the first writes, in the engine and after each restart (Romain, 2026-12-18)."""
    settings = golden.config(tmp_path / "store", backend)
    write_book(settings)

    def reads(engine):
        for turn in range(30):
            ok("memory_search", project="p", query="relay book", top_k=1 + turn % 5)

    def fails(engine):
        with pytest.raises(ValueError):
            engine.add_facts([{"text": "A new fact.", "item_id": "new"}, {"text": "Its id is taken.", "item_id": "m1"}], project="p")

    def consolidated(engine):
        before = {chunk: engine.store.get(chunk).importance for chunk in BOOK}
        ok("memory_consolidate", project="p", dry_run=False)
        assert all(engine.store.get(chunk).importance != before[chunk] for chunk in BOOK)

    def forgotten(engine):
        assert engine.forget("m6", project="p")
    expected = list(BOOK)
    for step in (lambda engine: None, reads, fails, consolidated, forgotten, reads):
        with golden.Clock(), MemoryV4(config=settings) as engine:
            monkeypatch.setattr(server, "_engine", engine)
            assert order(engine) == expected
            step(engine)
            expected = [chunk for chunk in BOOK if not engine.store.get(chunk).deleted]
            assert order(engine) == expected
    assert expected == [chunk for chunk in BOOK if chunk != "m6"]


def test_the_order_of_a_document_goes_through_a_migration_and_an_export(tmp_path):
    from memory_os_v4.sqlite_migrate import export, migrate
    write_book(golden.config(tmp_path / "jsonl", "jsonl_hash"))
    with golden.Clock(), MemoryV4(config=golden.config(tmp_path / "jsonl", "jsonl_hash")) as engine:
        engine.forget("m0", project="p")                                # a second line for a chunk
    assert migrate(tmp_path / "jsonl", tmp_path / "sqlite", apply=True)["comparison"]
    export(tmp_path / "sqlite", tmp_path / "back")
    for name, kind in (("jsonl", "jsonl_hash"), ("sqlite", "sqlite_hash"), ("back", "jsonl_hash")):
        with MemoryV4(config=golden.config(tmp_path / name, kind)) as engine:
            assert order(engine) == [chunk for chunk in BOOK if chunk != "m0"], name


def test_the_order_of_a_document_goes_through_a_purge_and_vacuum(tmp_path, monkeypatch):
    """What removes and renumbers the rows of ``item_versions``. SQLite promises that a new row goes after the others,
    not that ``VACUUM`` keeps their order: it does here, with holes in the numbers; a version that would not fails here."""
    import purge_fixture_450 as fx
    settings, store = golden.config(tmp_path / "store", "sqlite_hash"), tmp_path / "store" / "store.sqlite3"
    write_book(settings)
    with closing(sqlite3.connect(store)) as db:
        assert [(name, kind, key) for _, name, kind, _, _, key in db.execute("PRAGMA table_info(item_versions)") if key] == [
            ("item_id", "TEXT", 1), ("revision", "INTEGER", 2)]         # no INTEGER PRIMARY KEY: VACUUM may renumber
    fx.no_machine_guard(monkeypatch)
    assert fx.apply(fx.ops_settings(tmp_path), item="o1")["ok"]          # holes, then the VACUUM of a purge
    assert fx.apply(fx.ops_settings(tmp_path), item="m6")["ok"]          # a chunk goes for good...
    left = [chunk for chunk in BOOK if chunk != "m6"]
    with golden.Clock(), MemoryV4(config=settings) as engine:
        assert order(engine) == left
        engine._index_items([ways.marked("m6", "Chunk written again.", kind="doc", doc_ref="book")])
        assert order(engine) == [*left, "m6"]                           # ... and, created again, is the last one written
    with closing(sqlite3.connect(store, isolation_level=None)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("VACUUM")
    with golden.Clock(), MemoryV4(config=settings) as engine:
        assert order(engine) == [*left, "m6"]


def test_the_order_of_a_document_goes_through_a_snapshot_and_its_recovery(tmp_path):
    """The recovery works in the copy of the file: it adds rows (the chunk forgotten since), it writes none again."""
    from memory_os_v4.ops import sqlite_backup, sqlite_recovery
    settings, copy = golden.config(tmp_path / "store", "sqlite_hash"), tmp_path / "recovered"
    write_book(settings)
    copy.mkdir()
    with golden.Clock(), MemoryV4(config=settings) as engine:
        manifest = {"logical_inventory": sqlite_backup.snapshot(engine.store.db_path, copy / engine.store.db_path.name)}
        engine.forget("m5", project="p")
        sqlite_recovery.prepare_recovery(copy / engine.store.db_path.name, engine.store.db_path, manifest)
    for directory in (tmp_path / "store", copy):
        with golden.Clock(), MemoryV4(config=golden.config(directory, "sqlite_hash")) as engine:
            assert order(engine) == [chunk for chunk in BOOK if chunk != "m5"], directory


def test_a_document_with_a_chunk_of_unknown_rank_follows_the_order_of_the_store(tmp_path, backend):
    """Never a mix: the whole document takes creation time, event time, id, one creation and one date here, so the id."""
    settings = golden.config(tmp_path / "store", backend)
    write_book(settings)
    with golden.Clock(), MemoryV4(config=settings) as engine:
        del engine.store.written["m1"]
        assert order(engine) == sorted(BOOK)


def test_a_document_written_by_450_keeps_its_neighbours(tmp_path, monkeypatch, backend):
    """The chunks of a new document have increasing creation times: both orders agree, here after a restart too."""
    settings = golden.config(tmp_path / "store", backend)
    text = " ".join(f"Sentence {n} of the book speaks of the relay and of its journal once more." for n in range(120))
    with golden.Clock():
        with MemoryV4(config=settings) as engine:
            written = engine.add_document("book", text, project="p")["chunk_ids"]
            assert len(written) >= 5 and written != sorted(written)
            assert order(engine) == written
        with MemoryV4(config=settings) as engine:
            assert order(engine) == written == [item.id for item in engine.store.all()]


# --------------------------------------- the exceptions: another ranking than 4.4.1, the competing raw scores all different
@pytest.mark.parametrize("name", ["equal chunks at the cut", "equal to an item out of the scope, at the cut"])
def test_a_raw_score_equal_to_one_that_is_not_shown_ranks_otherwise_than_441(tmp_path, backend, name):
    """The tie is with another chunk, or with an item of another project: 4.4.1 kept "z" with "m", 4.5.0 cuts by id."""
    assert set(ways.CASES) == {"neighbours of one date", "neighbours after a clock set back", "equal chunks at the cut",
                               "equal to an item out of the scope, at the cut"}
    sealed = json.loads(PATHS_441.read_bytes())["cases"][name][backend]
    assert sealed["written"] == ["m", "z"] and ways.case(tmp_path, backend, name) == {"written": ["m"], "read": ["m"]}


def test_the_duplicate_that_a_consolidation_keeps_is_ranked_with_its_own_importance(tmp_path, backend):
    """Two duplicates of one creation time: 4.4.1 kept the first written ("b", importance 0.9), 4.5.0 the first id."""
    sealed = json.loads(PATHS_441.read_bytes())["twins"][backend]
    assert (sealed["kept, removed"], sealed["found"]) == ([["b", "a"]], ["b", "d"])
    found = ways.twins(tmp_path, backend)
    assert (found["kept, removed"], found["found"]) == ([["a", "b"]], ["a", "d"])
    assert found["scores"][0] < sealed["scores"][0]


def test_a_sudden_stop_can_change_a_later_ranking(tmp_path, backend):
    """4.4.1 stored the accesses of a SQLite store with each read; 4.5.0 loses those since the last mutation, as 4.4.1 did
    in JSONL. The importance drawn by ``consolidate`` is then lower, and here "b" goes behind "a"."""
    sealed = json.loads(PATHS_441.read_bytes())["stopped"]
    found = ways.stopped(tmp_path, backend)
    assert (found["found"], found["importance"]) == (["a", "b"], sealed["jsonl_hash"]["importance"])
    assert sealed["jsonl_hash"]["found"] == ["a", "b"] and sealed["sqlite_hash"]["found"] == ["b", "a"]


def test_the_first_search_of_an_engine_with_a_deferred_encoder_and_an_incomplete_cache_writes_nothing(tmp_path,
                                                                                                    monkeypatch):
    """Codex r1 B6: the encoder of an open engine is loaded by its first search, and 3 of the 5 corpus vectors are no
    longer in the SQLite cache. The search encodes them and serves them, but writes nothing (``total_changes``, rows,
    digest): the next mutation stores them, in its own transaction; after a restart nothing of the corpus is encoded."""
    from memory_os_v4 import Config, memory
    from memory_os_v4.embed import HashEmbedder
    from test_pure_reads_450 import stored
    encoded = []

    class Encoder(HashEmbedder):                                        # a model that is not "hash": loaded on demand
        def __init__(self, config):
            super().__init__(dim=16)

        def encode(self, texts):
            encoded.extend(texts)
            return super().encode(texts)
    monkeypatch.setattr(memory, "_make_embedder", Encoder)

    def config():
        return Config(data_dir=str(tmp_path / "store"), store_backend="sqlite_s1", embed_model="deferred-test-encoder",
                      maintenance_mode="apply")
    with MemoryV4(config=config()) as engine:
        engine.add_facts([{"text": f"The billing cluster case {n} is open.", "item_id": f"f{n}"} for n in range(5)],
                         project="p")
        rows = engine.store._connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0]
    assert rows == 5
    with closing(sqlite3.connect(tmp_path / "store" / "store.sqlite3")) as db:
        db.execute("DELETE FROM embedding_cache WHERE rowid IN (SELECT rowid FROM embedding_cache ORDER BY rowid LIMIT 3)")
        db.commit()
    engine = MemoryV4(config=config(), defer_retrieval=True)
    try:
        monkeypatch.setattr(server, "_engine", engine)
        assert not engine._retrieval_ready
        before = stored(engine)
        encoded.clear()
        for _ in range(3):
            assert ok("memory_search", project="p", query="billing cluster")["hits"]
        assert engine._retrieval_ready and stored(engine) == before
        corpus = {memory.index_text(item, engine.config) for item in engine.store.all()}
        assert len(corpus & set(encoded)) == 3                           # encoded once, served from memory afterwards
        complete = engine.requests.complete

        def refused(*args, **kwargs):
            raise RuntimeError("the receipt cannot be written")
        monkeypatch.setattr(engine.requests, "complete", refused)       # a mutation that fails after its sources
        with pytest.raises(RuntimeError, match="receipt"):
            engine.add_episode("A mutation that fails.", project="p")
        monkeypatch.setattr(engine.requests, "complete", complete)
        assert stored(engine)["counts"]["embedding_cache"] == 2          # rolled back with it, and still waiting
        ok("memory_block_set", project="p", name="n", text="A mutation.")
        assert engine.store._connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 5
    finally:
        engine.close()
    encoded.clear()
    with MemoryV4(config=config()):
        assert not corpus & set(encoded)
