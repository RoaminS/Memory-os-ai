"""4.5.0, Lot 3: every path that leads to a ranking, played on one store, for 4.4.1 and for the tree. Not a test module.

``access_reference_450`` replays CALLS, so 4.5.0 gives its own creation times to what it writes. Here the STORE is the one
that 4.4.1 leaves: the records, written in one order, with the creation times that it gave them (one for a whole
document, one for a whole conversation). That is what an upgrade meets.

- ``PATHS``: the closed list of the ways to a ranking (options that are off by default included). The raw scores of every
  channel are pairwise different over the WHOLE store, chunks included (``apart``). ``played`` gives the ids and the final scores of six queries, the same after a restart.
- ``CASES``, ``twins``, ``stopped``: small stores, vectors chosen by the text (``Marked``). The two first ones are the
  neighbours of a document (Codex r2); in the others 4.5.0 ranks otherwise although the raw scores that compete differ.

``fixtures/pure_reads/paths_441_v1.json`` was written by this module from ``f34b852`` (4.4.1) and is never rewritten::

    PYTHONPATH=<f34b852>/v4/src python -B v4/tests/ranking_paths_450.py write <scratch dir> <out.json>
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path
import random
import re
import shutil
import sys

import numpy as np

import access_reference_450 as golden
from memory_os_v4 import MemoryV4, brief, memory, server
from memory_os_v4.embed import HashEmbedder
from memory_os_v4.store import MemoryItem

T0, DAY = golden.T0, golden.DAY
QUERIES = 6


# ------------------------------------------------------------------------------------------------------- encoders
class Distinct(HashEmbedder):
    """The hash encoder plus a small vector drawn from the text: no two texts have the same score."""

    def encode(self, texts):
        noise = np.asarray([np.random.RandomState(int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)).normal(size=self.dim)
                            for text in texts], dtype=np.float32).reshape(len(texts), self.dim)
        vectors = super().encode(texts) + 0.12 * noise
        return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype(np.float32)


class Marked(HashEmbedder):
    """A text holds its score against any query: ``s90x1`` is 0.90, on a side axis 1. With several (a text of several
    chunks), the ``r10x1`` of the whole text counts."""

    def encode(self, texts):
        vectors = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in zip(vectors, texts):
            marks = re.findall(r"\bs(\d+)x(\d+)\b", text)
            if len(marks) > 1:
                marks = re.findall(r"\br(\d+)x(\d+)\b", text)
            if not marks:                                               # a query
                row[0] = 1.0
                continue
            score = int(marks[0][0]) / 100
            row[0], row[int(marks[0][1])] = score, np.sqrt(1 - score ** 2)
        return vectors


@contextmanager
def encoder(kind):
    before = memory._make_embedder
    memory._make_embedder = lambda config: kind(dim=16)
    try:
        yield
    finally:
        memory._make_embedder = before


@contextmanager
def opened(directory, backend, options=None):
    config = golden.config(directory, backend)
    for name, value in {**({"hash_dim": 16} if backend != "lexical" else {}), **(options or {})}.items():
        setattr(config, name, value)
    engine, previous = MemoryV4(config=config), server._engine
    server._engine = engine
    try:
        yield engine
    finally:
        server._engine = previous
        engine.close()


def write(directory, backend, items, options=None):
    """Records and index in the order of the writes, as every write path of the engine does (``_index_items``)."""
    with opened(directory, backend, options) as engine:
        engine._index_items(items)


# ------------------------------------------------------------------------------------- the store of the closed list
def corpus(dated: bool = True) -> list[MemoryItem]:
    """64 items of 64 lengths, ids in no order: 3 documents of 6 chunks, 4 conversations of 5 messages, 14 facts, 4
    procedures, 8 items of another project. ``dated=False``: one date for a whole document, as ``memory_ingest`` gives."""
    draw, items = random.Random(golden.SEED + 2), []
    named = [golden.NAMES[n:n + 3][:size] for n in range(0, 24, 3) for size in (1, 2, 3)] + [[]] * 40
    lengths, named = draw.sample(range(20, 130), 64), draw.sample(named, 64)

    def item(kind, project, created, event, **fields):
        n = len(items)
        said = " ".join(draw.choice(golden.WORDS) for _ in range(lengths[n]))
        people = named[n]
        items.append(MemoryItem(id=f"{draw.randrange(16**4):04x}", kind=kind, project=project, created_at=created,
                                event_time=event, valid_from=event, importance=0.3 + n / 100,
                                text=f"about {said}" + (f" met {' with '.join(people)}" if people else ""),
                                entities=[name.lower() for name in people], hash=str(n), **fields))
        return items[-1]
    for document in range(3):
        for chunk in range(6):
            item("doc", "p", T0 + document, T0 + document * DAY + (chunk * 60.0 if dated else 0.0),
                 doc_ref=f"book{document}", tags=[f"book{document}"], role="doc")
    for talk in range(4):
        for message in range(5):
            item("episode", "p", T0 + 10 + talk, T0 + (4 + talk) * DAY)
    facts = [item("fact", "p", T0 + 20 + n, T0 + (8 + n / 7) * DAY, keywords=["audit"] if n % 3 else [], facets=[
        {"subject": "Orion", "subject_key": "orion", "predicate": "residence", "object": "x"}] if n % 4 == 0 else [])
        for n in range(14)]
    facts[2].valid_until, facts[2].invalidated_by = T0 + 12 * DAY, facts[5].id
    facts[3].valid_until = T0 + 11 * DAY
    for n in range(4):
        item("procedure", "p", T0 + 40 + n, T0 + 12 * DAY + n)
    for n in range(8):
        item("episode", "other", T0 + 50, T0 + 13 * DAY)
    return items


def queries() -> list[str]:
    draw = random.Random(golden.SEED + 3)
    groups = [golden.NAMES[n:n + 3] for n in range(0, 24, 3)]
    return [" ".join(word + "s" * (k % 2) for k, word in enumerate(draw.sample(golden.WORDS, 6))) + " met " + " with ".join(draw.choice(groups)) +
            (" last month" if n % 2 else "") for n in range(60)]


def apart(engine, query) -> bool:
    """The raw scores of each channel are pairwise different over the whole store (every vector, chunks included)."""
    from memory_os_v4.entities import extract_entities
    from memory_os_v4.text import lexical_tokens
    everything, tokens = 10_000, lexical_tokens(query, engine.config)
    lists = [engine.bm25.search(tokens, everything), engine.retriever.lexical_index(None, "p").search(tokens, everything),
             engine.entities.search(extract_entities(query), everything)]
    if not engine._lexical:
        lists.append(engine.vector_index.search(engine.embedder.encode([query])[0], everything))
    scores = [sorted(score for _, score in hits) for hits in lists]
    return all(high - low >= golden.APART for ranked in scores for low, high in zip(ranked, ranked[1:]))


# ------------------------------------------------------------------------------------------------ the closed list
def hits(engine, query, **arguments):
    found = engine.search(query, **{"top_k": 10, "project": "p", **arguments})
    return [[hit.item.id for hit in found], [round(final(hit), 9) for hit in found]]


def final(hit) -> float:
    """The score that ranked it: with sub-queries, the one of their fusion; else the one before the lexical anchors."""
    return hit.score if "multi_query" in hit.signals else hit.signals.get("pre_guard_score", hit.score)


def ask(name, **arguments):
    result = getattr(server, "local_call", server.dispatch)(name, {"project": "p", **arguments})
    assert result.get("ok") is not False and "error" not in result, (name, result)
    return result


def compact(engine, query):
    before, brief.counter = brief.counter, lambda: lambda text: len(text) // 4          # no tokenizer
    try:
        shown = brief.build(engine, "p", query, budget_tokens=700)["references"]
        return [[row["id"] for row in shown], [row["rendering"] for row in shown]]
    finally:
        brief.counter = before


def reranked(engine, query):
    class Reranker:
        def available(self):
            return True

        def score(self, asked, texts):
            return [int(hashlib.sha256((asked + text).encode()).hexdigest()[:6], 16) / 16**6 for text in texts]
    engine.retriever._get_reranker = Reranker
    return hits(engine, query, rerank=True)


def consolidated(engine, query):
    """The importance that ``consolidate`` draws from the accesses, then the ranking it weighs in."""
    hits(engine, query)
    ask("memory_consolidate", dry_run=False)
    return hits(engine, query)


def context(engine, query, **more):
    """The diversity (MMR) and the cut by the budget of tokens."""
    said = ask("memory_get_context", query=query, max_tokens=600, **more)
    return [[row["id"] for row in said["references"]], [said["n_items"], hashlib.sha256(said["context"].encode()).hexdigest()[:16]]]


def ids_of(rows):
    return [[row["id"] for row in rows], []]


OPEN = {"lexical_guard_k": 0}                                           # the final scores, not 1/rank after the anchors
HALF_LIVES = [f"half_life_{kind}_days" for kind in ("episode", "fact", "doc", "default")]      # shorter than the store's span
FACETS = [{"subject": "Orion", "predicate": "residence"}]
SUB = {"queries": ["relay latency", "tenant quota"], "hypotheses": ["the canary rollout of the kernel"]}
# name: (options, call, is it allowed in the lexical profile)
PATHS = {
    "default": ({}, hits, True),
    "every project": ({}, lambda e, q: hits(e, q, project=None), True),
    "kinds": ({}, lambda e, q: hits(e, q, kinds=["fact", "episode"]), True),
    "at a time": ({}, lambda e, q: hits(e, q, at_time=T0 + 11.5 * DAY), True),
    "sub-queries": ({}, lambda e, q: hits(e, q, **SUB), True),
    "context": ({}, context, True),
    "context of sub-queries": ({}, lambda e, q: context(e, q, **SUB), True),
    "timeline": ({}, lambda e, q: ids_of(ask("memory_timeline", query=q, limit=8)["items"]), True),
    "focus of the detailed brief": ({}, lambda e, q: ids_of(ask("memory_session_brief", mode="detailed", focus_query=q)["focus"]), True),
    "compact brief": ({}, compact, True),
    "after a consolidation": ({}, consolidated, True),
    "no guard": (OPEN, hits, False),
    "dbsf": ({**OPEN, "fusion": "dbsf"}, hits, False),
    "rrf": ({**OPEN, "fusion": "rrf"}, hits, False),
    "7 candidates": ({**OPEN, "candidates": 7}, lambda e, q: hits(e, q, top_k=5), False),
    "7 candidates, rrf, sub-queries": ({**OPEN, "candidates": 7, "fusion": "rrf"}, lambda e, q: hits(e, q, top_k=5, **SUB), False),
    "every candidate scored": ({**OPEN, "candidates": 7, "full_candidate_scoring": True}, lambda e, q: hits(e, q, top_k=5), False),
    "every candidate scored, rrf": ({**OPEN, "full_candidate_scoring": True, "fusion": "rrf"}, hits, False),
    "fixed dense norm": ({**OPEN, "dense_norm": "fixed"}, hits, False),
    "lexical first": ({**OPEN, "lexical_first": True}, hits, False),
    "BM25 of the whole store": ({**OPEN, "bm25_profile": "legacy"}, hits, False),
    "no stemming": ({**OPEN, "bm25_profile": "legacy", "use_stemming": False}, hits, False),
    "no keywords": ({**OPEN, "index_keywords": False}, hits, False),
    "no recency": ({**OPEN, "use_recency": False}, hits, False),
    "recency at a time only": ({**OPEN, "recency_only_with_at_time": True, **dict.fromkeys(HALF_LIVES, 1.0)}, lambda e, q: hits(e, q, at_time=T0 + 11.5 * DAY), False),
    "temporal queries": ({**OPEN, "temporal_query_mode": "auto"}, hits, False),
    "BM25 alone": ({**OPEN, "use_dense": False, "use_entities": False, "use_recency": False}, hits, False),
    "dense alone": ({**OPEN, "use_bm25": False, "use_entities": False}, hits, False),
    "entity hop": ({**OPEN, "entity_expansion": True, "candidates": 7}, lambda e, q: hits(e, q, top_k=7), False),
    "neighbours of different dates": ({**OPEN, "neighbor_expansion": True, "candidates": 7}, lambda e, q: hits(e, q, top_k=7), False),
    "neighbours, wider": ({**OPEN, "neighbor_expansion": True, "neighbor_window": 3, "neighbor_seed": 7, "neighbor_decay": 0.95,
                           "candidates": 7}, lambda e, q: hits(e, q, top_k=7), False),
    "neighbours of one date": ({**OPEN, "neighbor_expansion": True, "neighbor_window": 3, "neighbor_seed": 7, "neighbor_decay": 0.95,
                                "candidates": 7}, lambda e, q: hits(e, q, top_k=7), False),
    "facets, share": ({**OPEN, "facet_channel": True}, lambda e, q: hits(e, q, facets=FACETS), False),
    "facets, weight": ({**OPEN, "facet_channel": True, "facet_share": None}, lambda e, q: hits(e, q, facets=FACETS, **SUB), False),
    "reranker": ({**OPEN, "rerank_model": "synthetic"}, reranked, False),
    "chunk vectors": ({**OPEN, "multi_vector": True}, hits, False),
    "chunk vectors, cut": ({**OPEN, "multi_vector": True, "multi_vector_candidate_mult": 1, "candidates": 7, "fusion": "rrf"},
                           lambda e, q: hits(e, q, top_k=5), False),
    "everything on": ({"neighbor_expansion": True, "entity_expansion": True, "facet_channel": True, "multi_vector": True,
                       "temporal_query_mode": "auto", "full_candidate_scoring": True, "rerank_model": "synthetic"},
                      reranked, False),
}
# On documents of one date. Asked once: a read and a restart changed the neighbours in the SQLite stores of 4.4.1.
ONE_DATE = {"neighbours of one date"}


def played(scratch, backend, name, base) -> list:
    """The answers of the path ``name`` on a copy of the store ``base``, the same after its reads and a restart (checked
    here): the first six queries, of 60, for which no two raw scores are equal (``[rank of the query, ids, scores]``)."""
    options, call, lexical = PATHS[name]
    directory = Path(scratch) / f"path-{len(list(Path(scratch).glob('path-*')))}"
    shutil.copytree(base, directory)
    answers = []
    for turn in range(1 if name in {"after a consolidation", *ONE_DATE} else 2):    # the first changes the importances
        with opened(directory, backend, options) as engine:
            asked = [(n, query) for n, query in enumerate(queries()) if apart(engine, query)][:QUERIES]
            assert len(asked) == QUERIES, (name, asked)
            answers.append([[n, *call(engine, query)] for n, query in asked])
    assert answers[0] == answers[-1], name
    return answers[0]


def paths(scratch, backend) -> dict:
    base, chunks, one_date = (Path(scratch) / name for name in ("base", "base-chunks", "base-one-date"))
    with golden.Clock(), encoder(Distinct):
        write(base, backend, corpus())
        if backend != "lexical":
            write(chunks, backend, corpus(), {"multi_vector": True})    # the chunk vectors are made by the write
            write(one_date, backend, corpus(dated=False))
        return {name: played(scratch, backend, name,
                             chunks if options.get("multi_vector") else one_date if name in ONE_DATE else base)
                for name, (options, _, lexical) in PATHS.items() if lexical or backend != "lexical"}


# -------------------------------------------------------------------------------- the neighbours, and the exceptions
def marked(item_id, words, *, created=T0, event=T0, project="p", **fields) -> MemoryItem:
    return MemoryItem(id=item_id, kind=fields.pop("kind", "episode"), text=words, project=project, created_at=created,
                      event_time=event, valid_from=event, hash=item_id, **fields)


def chunked(whole, first, second) -> str:
    """One sentence of 96 words, two chunks of 48: the marks of the whole text and of each chunk."""
    words = [f"word{n}" for n in range(96)]
    words[0], words[5], words[60] = whole, first, second
    return " ".join(words)


DENSE = {"use_bm25": False, "use_entities": False, "use_recency": False, "lexical_guard_k": 0, "candidates": 2}
NEIGHBOURS = {**DENSE, "neighbor_expansion": True, "neighbor_seed": 1, "neighbor_window": 1}
# name: (options, records in the order 4.4.1 wrote them)
CASES = {
    # Codex r2: a, c, b of one document, one creation and one event time (what memory_ingest writes), then d.
    "neighbours of one date": (NEIGHBOURS, lambda: [
        marked("a", "s90x1", doc_ref="book"), marked("c", "s10x2", doc_ref="book"), marked("b", "s20x3", doc_ref="book"),
        marked("d", "s80x4", created=T0 + 1)]),
    # The same without equal creations: the clock of the machine went back between two writes.
    "neighbours after a clock set back": (NEIGHBOURS, lambda: [
        marked("a", "s90x1", created=T0 + 1, doc_ref="book"), marked("c", "s10x2", created=T0 + 9, doc_ref="book"),
        marked("b", "s20x3", created=T0 + 2, doc_ref="book"), marked("d", "s80x4", created=T0 + 3)]),
    # Two chunks of two items at the raw cut: "m" is found already by its other chunk, "z" only by this one.
    "equal chunks at the cut": ({**DENSE, "multi_vector": True, "multi_vector_candidate_mult": 1}, lambda: [
        marked("z", chunked("r05x5", "s50x1", "s02x6")), marked("m", chunked("r04x7", "s90x3", "s50x2"))]),
    # An item of the project and one of another, equal at the cut: the scores of the project's own items all differ.
    "equal to an item out of the scope, at the cut": (DENSE, lambda: [
        marked("a", "s50x1", project="other"), marked("z", "s50x2"), marked("m", "s90x3")]),
}


def case(scratch, backend, name) -> dict:
    """``{"written": ids, "read": ids}``: the answer of the store as written, then of another one that was first read four
    times (its best item alone: with more, 4.4.1 wrote them back in the order of a set) and closed."""
    options, records = CASES[name]
    found = {}
    with golden.Clock(), encoder(Marked):
        for moment in ("written", "read"):
            directory = Path(scratch) / f"case-{list(CASES).index(name)}-{moment}"
            write(directory, backend, records(), {"multi_vector": options.get("multi_vector", False)})
            if moment == "read":
                with opened(directory, backend, options):
                    for _ in range(4):
                        ask("memory_search", query="which", top_k=1)
            with opened(directory, backend, options) as engine:
                found[moment] = [hit.item.id for hit in engine.search("which", top_k=2, project="p")]
    return found


def twins(scratch, backend) -> dict:
    """Two duplicates of one creation time and of different importance: ``consolidate`` keeps one, which is ranked then."""
    directory = Path(scratch) / "twins"
    with golden.Clock(), encoder(Marked):
        write(directory, backend, [
            marked("b", "The relay is open s90x1.", kind="fact", importance=0.9),
            marked("a", "The relay is open s90x1.", kind="fact", importance=0.1),
            marked("d", "Another fact s80x2.", kind="fact", created=T0 + 1)])
        with opened(directory, backend) as engine:
            pairs = ask("memory_consolidate", dry_run=False)["deduped_pairs"]
            found = engine.search("relay open", top_k=3, project="p")
            return {"kept, removed": [list(pair) for pair in pairs], "found": [hit.item.id for hit in found],
                    "scores": [round(final(hit), 6) for hit in found]}


def stopped(scratch, backend) -> dict:
    """Six reads, then a sudden stop (the files as they are, the engine still open): 4.4.1 had stored the accesses of a
    SQLite store with each read. ``consolidate`` draws the importance from them, and the importance weighs in a ranking."""
    directory, killed = Path(scratch) / "stopped", Path(scratch) / "stopped-copy"
    with golden.Clock(), encoder(Marked):
        write(directory, backend, [marked("a", "The relay is open s90x1.", kind="fact"),
                                   marked("b", "The backup is open s89x2.", kind="fact"),
                                   marked("c", "The parser is open s10x3.", kind="fact")])
        with opened(directory, backend) as engine:
            for _ in range(6):
                ask("memory_search", query="backup", top_k=1)
            shutil.copytree(directory, killed)
        with opened(killed, backend, {**DENSE, "dense_norm": "fixed"}) as engine:
            ask("memory_consolidate", dry_run=False)
            found = engine.search("which", top_k=2, project="p")
            return {"importance": {item.id: round(item.importance, 6) for item in engine.store.all()},
                    "found": [hit.item.id for hit in found], "scores": [round(final(hit), 6) for hit in found]}


def document(scratch) -> dict:
    """The answers of JSONL are those of SQLite, sealed once, but where it is said (``jsonl_hash``: the others)."""
    ways = {backend: paths(Path(scratch) / backend, backend) for backend in golden.BACKENDS}
    ways["jsonl_hash"] = {name: said for name, said in ways["jsonl_hash"].items() if said != ways["sqlite_hash"][name]}
    semantic = [backend for backend in golden.BACKENDS if backend != "lexical"]
    return {"base": golden.BASE, "paths": ways,
            "cases": {name: {backend: case(Path(scratch) / backend, backend, name) for backend in semantic} for name in CASES},
            "twins": {backend: twins(Path(scratch) / backend, backend) for backend in semantic},
            "stopped": {backend: stopped(Path(scratch) / backend, backend) for backend in semantic}}


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "write":
        sys.exit("usage: ranking_paths_450.py write <scratch dir> <out.json>")
    written = golden.fixture_bytes(document(Path(sys.argv[2])), None)
    Path(sys.argv[3]).write_bytes(written)
    print(hashlib.sha256(written).hexdigest())
