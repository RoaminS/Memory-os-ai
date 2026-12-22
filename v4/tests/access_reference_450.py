"""4.5.0, Lot 3: what ``consolidate`` and the ranking gave in 4.4.1 for ONE sequence of calls. Not a test module.

A read no longer writes its access counts; ``consolidate`` derives the importance from them, and the importance weighs in
the ranking. ``reference(scratch, backend)`` plays a fixed sequence (seeded) through public entry points that exist in both
versions, under a clock that only the sequence moves: episodes, facts, replacements, searches, contexts, timelines,
detailed briefs, a mutation that fails halfway, restarts, maintenance previews and applications, over 14 months. It
records, after every step, what the call answered (ids, scores, importances, maintenance results) and, per item, the
access count, the last access and the importance.

The sealed fixture ``fixtures/pure_reads/reference_441_v1.json`` was written by this module from ``f34b852`` (4.4.1) and
is never rewritten; ``test_pure_reads_450`` plays the sequence on the tree under test and requires the same document::

    PYTHONPATH=<f34b852>/v4/src python -B v4/tests/access_reference_450.py write <scratch dir> <out.json>

``portable``, from ``f34b852`` too, seals the same sequence under :class:`DecimalMath`
(``fixtures/pure_reads/reference_441_portable_v1.json``): the importance and the ranking go through ``exp``, ``log`` and
``log1p``, whose last bit belongs to the C library (trial r1: the first maintenance differs on Linux). Computed in decimal
and rounded once, they are the same everywhere: the document is required to the last bit on every system, without any
tolerance. The first document, under the C library of macOS, where it was sealed, is required there as well.

``rankings`` (decision of Romain of 2026-12-21) is the ranking of 4.4.1 under the three fusions, for queries whose raw
scores all differ in every channel, and the example of Codex, where they are equal. Sealed the same way, never rewritten
either (``rankings`` instead of ``write``): ``fixtures/pure_reads/ranking_441_v1.json``.
"""
from __future__ import annotations

import decimal
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import time

BASE = "f34b852"
T0, DAY = 1.70e9, 86400.0
SEED, STEPS = 20261217, 160
BACKENDS = ("lexical", "sqlite_hash", "jsonl_hash")
SUBJECTS = ["billing", "cluster", "migration", "dashboard", "relay", "backup", "invoice", "parser"]
VERBS = ["moved to", "depends on", "was replaced by", "broke", "now feeds"]


class Clock:
    """``time.time`` for the whole process: the sequence moves it, a call never does."""

    def __init__(self):
        self.now, self.real = T0 + 30 * DAY, time.time

    def __enter__(self):
        time.time = lambda: self.now
        return self

    def __exit__(self, *_):
        time.time = self.real


class DecimalMath:
    """``math.exp``, ``log`` and ``log1p`` without the C library: 60 decimal digits, then the nearest float. What they refuse
    is left to the real ones, with their errors; any other function of ``math`` is exact or not used by what is sealed."""
    NAMES = ("exp", "log", "log1p")

    def __init__(self):
        self.real, context = {name: getattr(math, name) for name in self.NAMES}, decimal.Context(prec=60)
        self.calls = dict.fromkeys(self.NAMES, 0)
        self.made = {"exp": lambda x: context.exp(decimal.Decimal(x)), "log": lambda x: context.ln(decimal.Decimal(x)),
                     "log1p": lambda x: context.ln(context.add(1, decimal.Decimal(x)))}

    def __enter__(self):
        for name in self.NAMES:
            setattr(math, name, self._function(name))
        return self

    def __exit__(self, *_):
        for name, real in self.real.items():
            setattr(math, name, real)

    def _function(self, name):
        @lru_cache(maxsize=None)
        def exact(x):
            return float(self.made[name](x))

        def call(x, *base):
            self.calls[name] += 1
            if base or not math.isfinite(x) or x <= {"exp": -math.inf, "log": 0, "log1p": -1}[name]:
                return self.real[name](x, *base)
            return exact(float(x))
        return call


def config(directory: Path, backend: str):
    from memory_os_v4 import Config
    if backend == "lexical":
        return Config.lexical(data_dir=str(directory), maintenance_mode="apply")
    return Config(data_dir=str(directory), embed_model="hash", hash_dim=32, maintenance_mode="apply",
                  store_backend="sqlite_s1" if backend == "sqlite_hash" else "jsonl")


def state(engine) -> dict:
    return {item.id: [item.access_count, item.last_accessed, item.importance, item.deleted]
            for item in sorted(engine.store.all(), key=lambda item: item.id)}


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()[:20]


def reference(scratch: Path, backend: str, *, seed: int = SEED, steps: int = STEPS, ties: bool = False) -> dict:
    """``ties`` (4.5.0, decision of 2026-12-18; never in the sealed fixture): batches written at one instant and a few
    event times shared by many items, so that strictly equal scores and equal sort keys are frequent."""
    from memory_os_v4 import MemoryV4, server

    draw, trace, serial = random.Random(seed), [], 0
    answers = {"applied": [], "failed": 0, "restarts": 0}
    previous = server._engine

    def ask(name, **arguments):
        result = getattr(server, "local_call", server.dispatch)(name, arguments)
        assert result.get("ok") is not False and "error" not in result, (name, result)
        return result

    def words():
        return " ".join(draw.sample(SUBJECTS, 2))

    with Clock() as clock:
        engine = server._engine = MemoryV4(config=config(Path(scratch) / backend, backend))
        try:
            for step in range(steps):
                clock.now += draw.choice([60.0, 3600.0, DAY, 5 * DAY])
                kind = draw.choices(["search", "context", "timeline", "brief", "episode", "fact", "replace", "forget",
                                     "fail", "restart", "preview", "apply"],
                                    [30, 10, 8, 8, 12, 14, 6, 2, 4, 5, 3, 8])[0] if step > 12 else \
                    ("episode" if step % 2 else "fact")
                live = sorted(item.id for item in engine.store.all(include_deleted=False)
                              if item.kind == "fact" and item.valid_until is None)
                said = None
                if kind == "search":
                    hits = ask("memory_search", query=words(), project="p", top_k=draw.choice([2, 5, 10]),
                               **({"queries": [words()]} if draw.random() < 0.3 else {}))["hits"]
                    said = [[hit["id"], hit["score"]] for hit in hits]
                elif kind == "context":
                    said = ask("memory_get_context", query=words(), project="p", max_tokens=200)["context"]
                elif kind == "timeline":
                    said = [item["id"] for item in ask("memory_timeline", query=words(), project="p", limit=6)["items"]]
                elif kind == "brief":
                    brief = ask("memory_session_brief", project="p", mode="detailed", focus_query=words())
                    said = {key: [[item["id"], item["access_count"], item["importance"]] for item in brief[key]]
                            for key in ("recent_episodes", "key_facts", "procedures", "focus", "pending")}
                elif kind in ("episode", "fact", "replace", "fail"):
                    serial += 1
                    text = f"The {draw.choice(SUBJECTS)} {draw.choice(VERBS)} the {draw.choice(SUBJECTS)} in case {serial}."
                    spec = {"text": text, "item_id": f"{kind}-{serial:03d}", "event_time": clock.now - draw.choice(
                        [0.0, 10 * DAY, 130 * DAY])}
                    if ties:
                        spec["event_time"] = T0 + draw.choice([0, 1, 2]) * DAY
                        spec["item_id"] = f"{kind}-{draw.randrange(16**6):06x}-{serial:03d}"      # ids not in write order
                    if kind == "episode":
                        batch = [{**spec, "item_id": f"{spec['item_id']}-{n}", "text": f"{text} Part {n}."}
                                 for n in range(3 if ties else 1)] if ties else [spec]
                        engine.add_episodes_bulk([{**one, "project": "p"} for one in batch])
                    elif kind == "fail":
                        # The second fact of the batch is refused: SQLite rolls the whole call back, JSONL keeps the
                        # first one. The accesses of the read just before must survive (4.4.1 had stored them).
                        ask("memory_search", query=words(), project="p", top_k=2)
                        try:
                            engine.add_facts([spec, {**spec, "item_id": live[0] if live else spec["item_id"],
                                                     "text": text + " Again."}], project="p")
                        except ValueError:
                            answers["failed"] += 1
                    else:
                        replaced = {"replaces": [live[0]], "event_time": clock.now} if kind == "replace" and live else {}
                        batch = [{**spec, **replaced}] + ([{**spec, "item_id": spec["item_id"] + "-b",
                                                            "text": text.replace(" in case", " also in case")}]
                                                          if ties and not replaced else [])
                        said = engine.add_facts(batch, project="p")["superseded"]
                elif kind == "forget" and live:
                    said = engine.forget(live[-1], project="p")
                elif kind == "restart":
                    engine.close()
                    engine = server._engine = MemoryV4(config=config(Path(scratch) / backend, backend))
                    answers["restarts"] += 1
                elif kind in ("preview", "apply"):
                    said = ask("memory_consolidate", project="p", dry_run=kind == "preview")
                    said.pop("change_event", None)                              # drawn identifiers
                    if kind == "apply":
                        answers["applied"].append(said["decayed"])
                trace.append([kind, digest(json.loads(json.dumps(said))), digest(state(engine))])
            answers["final"] = state(engine)
            answers["accesses"] = sum(value[0] for value in answers["final"].values())
        finally:
            engine.close()
            server._engine = previous
    return {**answers, "trace": trace}


FUSIONS = {"lexical": ("cc",), "sqlite_hash": ("cc", "dbsf", "rrf"), "jsonl_hash": ("cc", "dbsf", "rrf")}  # lexical: frozen
WORDS = SUBJECTS + ("ledger audit schema router quota tenant bucket cursor digest window export import replica shard token "
                    "socket kernel packet thread mutex canary rollout incident pager latency budget").split()
NAMES = ("Orion Vega Altair Deneb Rigel Mizar Castor Pollux Sirius Antares Capella Procyon Spica Regulus Bellatrix Alnilam "
         "Alnitak Saiph Hadar Acrux Mimosa Shaula Adhara Dubhe").split()
APART = 1e-6            # two raw scores nearer than this are not taken as different (another BLAS, another order)


def rankings(scratch: Path, backend: str, fusion: str) -> list:
    """``[[query, [ids], [10 best final scores], [ids of the top 10 of 12 candidates per channel]], ...]``: the queries, among 20
    drawn on 36 items of 36 different lengths, for which the raw scores of every channel are pairwise different (checked
    on all the items). The ids are in no order of writing; reads, a mutation and a restart come between the queries."""
    from memory_os_v4 import MemoryV4
    draw, kept = random.Random(SEED + 1), []
    settings = config(Path(scratch) / f"rank-{backend}-{fusion}", backend)
    settings.fusion = fusion
    if backend != "lexical":
        settings.hash_dim = 16                                  # few dimensions, long texts: no cosine is exactly 0
    with Clock() as clock:
        engine = MemoryV4(config=settings)
        try:
            groups = [NAMES[n:n + 3] for n in range(0, 24, 3)]          # one item names 3 of them, one 2, one 1: no equal
            people = [group[:n] for group in groups for n in (1, 2, 3)] + [[]] * 12             # score for the entities
            for length, named in zip(draw.sample(range(20, 100), 36), draw.sample(people, 36)):
                said = " ".join(draw.choice(WORDS) for _ in range(length))
                engine.add_episode(f"about {said}" + (f" met {' with '.join(named)}" if named else ""), project="p",
                                   item_id=f"{draw.randrange(16**6):06x}", event_time=T0 + draw.randrange(30) * DAY)
            for turn in range(20):
                clock.now += 60.0
                if turn == 10:
                    engine.add_episode("one more case about the parser", project="p", item_id="later", event_time=T0)
                    engine.close()
                    engine = MemoryV4(config=settings)
                query = " ".join(draw.sample(WORDS, 8)) + " met " + " with ".join(draw.choice(groups))
                hits = engine.search(query, top_k=100, project="p")
                raw = {name: sorted(hit.signals[name]["score"] for hit in hits if hit.signals[name]["score"] is not None)
                       for name in ("dense", "bm25", "entity")}
                if any(high - low < APART for scores in raw.values() for low, high in zip(scores, scores[1:])):
                    continue
                every, engine.config.candidates = engine.config.candidates, 12
                short = engine.search(query, top_k=10, project="p")
                engine.config.candidates = every
                kept.append([query, [hit.item.id for hit in hits],
                             [round(hit.signals.get("pre_guard_score", hit.score), 9) for hit in hits[:10]],
                             [hit.item.id for hit in short]])
        finally:
            engine.close()
    return kept


def tied(scratch: Path, backend: str, fusion: str, written, between=lambda engine: engine) -> list:
    """The example of Codex (r1, B3): two items with the same dense vector, dense channel only, written in the order
    ``written``. ``[[id, final score], ...]``; ``between(engine)`` may read, restart (it gives the engine to go on with)."""
    from memory_os_v4 import MemoryV4
    settings = tied_config(Path(scratch) / f"tied-{backend}-{fusion}-{''.join(written)}", backend, fusion)
    with Clock():
        engine = MemoryV4(config=settings)
        try:
            for item_id in written:
                engine.add_episode("The shared ledger entry is open.", project="p", item_id=item_id, event_time=T0)
            engine = between(engine)
            return [[hit.item.id, hit.score] for hit in engine.search("shared ledger entry", top_k=2, project="p")]
        finally:
            engine.close()


def tied_config(directory: Path, backend: str, fusion: str):
    settings = config(directory, backend)
    settings.use_bm25 = settings.use_entities = settings.use_recency = False
    settings.lexical_guard_k, settings.fusion = 0, fusion
    return settings


def ranking_document(scratch: Path) -> dict:
    """JSONL gave the same rankings as SQLite: they are sealed once."""
    different = {backend: {fusion: rankings(scratch, backend, fusion) for fusion in FUSIONS[backend]}
                 for backend in BACKENDS}
    assert different.pop("jsonl_hash") == different["sqlite_hash"]
    return {"base": BASE, "seed": SEED + 1,
            "different": different,
            "tied": {backend: {fusion: {"".join(written): tied(scratch, backend, fusion, written)
                                        for written in (("z", "a"), ("a", "z"))}
                              for fusion in FUSIONS[backend]}
                     for backend in BACKENDS if backend != "lexical"}}


def document(scratch: Path) -> dict:
    return {"base": BASE, "seed": SEED, "steps": STEPS,
            "backends": {backend: reference(scratch, backend) for backend in BACKENDS}}


def portable_document(scratch: Path) -> dict:
    with DecimalMath():
        return {**document(scratch), "math": "decimal"}


def fixture_bytes(value: dict, indent: int | None = 1) -> bytes:
    return (json.dumps(value, indent=indent, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("write", "portable", "rankings"):
        sys.exit("usage: access_reference_450.py write|portable|rankings <scratch dir> <out.json>")
    written = (fixture_bytes({"write": document, "portable": portable_document}[sys.argv[1]](Path(sys.argv[2])))
               if sys.argv[1] != "rankings" else
               fixture_bytes(ranking_document(Path(sys.argv[2])), None))
    Path(sys.argv[3]).write_bytes(written)
    print(hashlib.sha256(written).hexdigest())
