# Memory OS ai, engine v4

Local-first long-term memory engine for LLM agents. Clean rewrite under `v4/src/memory_os_v4`;
does not import the legacy `memory_os_ai` package. See `docs/ARCHITECTURE.md` for the binding
interface contract and `docs/RESEARCH_NOTES.md` for the rationale behind each mechanism.

## Install / run

Install the combined package from the repository root:

```bash
python -m pip install -e ".[dev]"
python -m pytest v4/tests -m "not slow" -q
memory-os-ai --selfcheck
```

```python
from memory_os_v4 import MemoryV4, Config

m = MemoryV4(config=Config(data_dir="~/.memory-os-v4"))  # defaults to IBM Granite multilingual r2
m.add_episode("We picked FAISS FlatL2 for the vector index.", project="prometheus")
m.add_facts([{"text": "Romain lives in Paris."}], project="prometheus")
hits = m.search("vector index choice", top_k=5)
brief = m.session_brief(focus_query="prometheus")
m.flush()
```

For fast, ML-free tests or scripting, select the hashing embedder: `Config(embed_model="hash")`.

## Package layout

| module | responsibility |
|---|---|
| `config.py` | `Config` dataclass, `MEMORY_V4_*` env overrides |
| `store.py` | `MemoryItem`, append-only `items.jsonl` log, embedding cache I/O |
| `text.py` | tokenize, sentence split, sentence-aware chunking, contextual header |
| `bm25.py` | Okapi BM25 (k1=1.2, b=0.75), incremental, JSON-persisted |
| `embed.py` | `Embedder` (sentence-transformers, MPS/CPU auto) + `HashEmbedder` (no ML) |
| `vector_index.py` | FAISS `IndexFlatIP`/`IndexIDMap2` wrapper (lazy faiss import — see below) |
| `entities.py` | heuristic entity extraction + inverted-index `EntityIndex` |
| `temporal.py` | EN/FR absolute + relative date parsing, validity/recency helpers |
| `rerank.py` | optional lazy `CrossEncoderReranker` |
| `retrieval.py` | `HybridRetriever` (dense+BM25+entity fusion), `mmr()`, `SearchHit` |
| `extract.py` | client-fact validation, heuristic fact extraction |
| `llm.py` | minimal OpenAI-compatible client (urllib), off unless configured |
| `blocks.py` | Letta-style core memory blocks |
| `consolidate.py` | dedup / supersession sweeps, decay, summary-cluster proposals |
| `memory.py` | `MemoryV4` façade tying everything together |
| `migrate.py` | v3 `_conversation_log.jsonl` reader (idempotent) |
| `models.py` | pydantic input models for the MCP tool surface |
| `server.py` | MCP stdio server (`python -m memory_os_v4.server`) — see "MCP server" below |
| `instructions.py` | `MEMORY_INSTRUCTIONS` injected into every MCP session |

## MCP server

`server.py` exposes the engine over MCP (stdio transport) so any MCP-compatible client (Claude
Code, Claude Desktop, Codex CLI, etc.) can use it as a memory tool. Install-free: it reuses the
parent repo's venv, no new packages.

### Setup

Copy `v4/mcp.example.json`'s `memory-os-v4` entry into your client's MCP config (e.g.
`~/.claude.json` or `claude_desktop_config.json`), or run directly:

```bash
PYTHONPATH=/Users/romain/Memory-os-ai/v4/src MEMORY_V4_DIR=~/.memory-os-v4 \
  HF_HUB_OFFLINE=1 /Users/romain/Memory-os-ai/.venv/bin/python -m memory_os_v4.server
```

Env vars: `MEMORY_V4_DIR` (data dir, default `~/.memory-os-v4`), `MEMORY_V4_EMBED_MODEL` (default
`ibm-granite/granite-embedding-97m-multilingual-r2`; use `hash` for ML-free runs), `MEMORY_V4_PROJECT` (default project label substituted for
any tool call that omits `project`/`project_label`, default `"default"`), `MEMORY_V4_DEVICE`,
`MEMORY_V4_RERANK_MODEL`, `MEMORY_V4_LLM_URL`/`MEMORY_V4_LLM_MODEL`, `MEMORY_WORKSPACE` (extra
allowed root for `memory_ingest`/`memory_migrate_v3`, alongside `$HOME`).

### Selfcheck

Exercises every tool once against a throwaway hash-embedder engine in a temp dir and exits
non-zero on any error:

```bash
PYTHONPATH=/Users/romain/Memory-os-ai/v4/src /Users/romain/Memory-os-ai/.venv/bin/python \
  -m memory_os_v4.server --selfcheck
```

### Tools

Compat names (same names/required params as the v3 MCP server, richer output): `memory_status`,
`memory_session_brief`, `memory_chat_save`, `memory_search`, `memory_get_context`,
`memory_ingest`, `memory_list_documents`, `memory_search_occurrences`, `memory_compact` (alias of
`memory_consolidate`). New in v4: `memory_add_facts`, `memory_timeline`, `memory_block_get`,
`memory_block_set`, `memory_consolidate`, `memory_forget`, `memory_migrate_v3`. Every tool
validates its input against a pydantic model in `models.py` (`extra="forbid"`, so a typo'd
argument is rejected rather than silently ignored) and returns a JSON-serializable dict; on error
it returns `{"ok": false, "error": "<message>"}` instead of raising — never a traceback to the
client. Timestamps in output are ISO-8601 strings; floats are rounded to 4 decimals. See
`docs/ARCHITECTURE.md`'s "MCP server v4 — tool surface" table for the full per-tool input/output
contract.

### How fact extraction works

`instructions.py` (`MEMORY_INSTRUCTIONS`, injected as the server's `Server(instructions=...)`)
teaches the calling model to: recall via `memory_session_brief` at session start; save via
`memory_chat_save` regularly, passing atomic, self-contained, **ADD-only** facts (one sentence,
explicit subject, no pronouns, specific entities — "Nisha's dad" not "dad") with absolute dates;
a changed fact is added anew with `replaces: [old_id]`, or with a caller-declared
`identity: {subject_id, predicate, cardinality: "single"}`. Those explicit declarations
close the old validity window at the new `valid_from` (default: `event_time`); cosine
similarity and shared entity names never imply contradiction. Multi-valued identities
(`cardinality: "multi"`) and facts without update metadata coexist; tag tasks `["todo"]`; record lessons from both successes and failures as
`kind="procedure"`; and record its own actions as facts too ("Claude created ~/x/y.py on
2026-09-12"). `memory_forget` is a deliberate escape hatch for the rare true deletion request
(soft-delete only, by `item_id` or by `query` + `confirm=true`) — it is never used for updates.

### Keywords and multi-query search (production port of the bench gains, 2026-09-14)

Two LoCoMo-validated bench mechanisms (`bench/retrievers.py`'s `V4EnrichedRetriever`
"facts+keywords" mode and `V4PlannedRetriever` RRF query planning) are now in the production
engine, both backward-compatible: default behaviour is unchanged for every existing caller that
doesn't pass the new optional fields.

- **Keywords**: `memory_chat_save` messages and facts (`FactIn`, via `memory_add_facts` or
  `memory_chat_save(facts=...)`) accept an optional `keywords` list (3-8 lowercase topical words —
  concrete nouns, activities, places, names). They are appended to the DENSE/BM25 indexed text
  (`memory.index_text()`, one helper used everywhere that text is built; gated by
  `Config.index_keywords`, default on) — never to the stored/displayed `text`, and never to
  `tags`/`entities`. `instructions.py` now asks the calling model to add them at save time.
- **Multi-query search (RRF fusion)**: `memory_search` and `memory_get_context` accept optional
  `queries` (2-4 short sub-questions) and `hypotheses` (1-2 HyDE-style sentences that would answer
  the question). When either is given, the engine searches the original query and every extra
  string independently (cross-encoder rerank disabled per sub-search, `top_k * 4` candidates
  each), fuses the ranked hit lists via Reciprocal Rank Fusion (`Config.multi_query_rrf_k`,
  default 20; weights: original query 1.0, `queries` 1.0, `hypotheses` 0.7 —
  `HybridRetriever.search_multi`), then applies the usual optional cross-encoder rerank on the
  fused top `rerank_top_n`. `instructions.py` asks the calling model to decompose
  comparison/counting/multi-part questions into `queries` and propose `hypotheses`. Guard: at
  most 8 extra strings combined (`queries` first, then `hypotheses`), 300 characters each,
  silently clipped rather than rejected.

### Facet channel (production port of the bench gain, 2026-09-19, OFF by default)

A third LoCoMo-validated bench mechanism (`bench/retrievers.py`'s `V4PlannedRetriever` facet
branch, `build_facet_index`/`rank_facet_pool`) is now in the production engine, gated behind
`Config.facet_channel` (env `MEMORY_V4_FACET_CHANNEL`, default **off**) since it was only measured
on LoCoMo so far (R@10 0.721 → 0.757 with `facet_weight=2.0`, no reranker — see `facets.py` and
`config.py`). Facts/messages (`FactIn`/`MessageIn`, via `memory_add_facts`/`memory_chat_save`)
accept an optional `facets` list of `{subject, predicate, object}` triples, `predicate` drawn from
a closed 43-item vocabulary (`memory_os_v4.facets.PREDICATES`, mirrored from
`bench/data/enrich/PREDICATES.md`; anything else normalizes to `"other"`, which is stored but
never indexed). They are normalized (`facets.normalize_facet`) and indexed by an in-memory
`facets.FacetIndex` (`(subject, predicate) -> {item_id}`, derived state rebuilt from `items.jsonl`
at load, never its own on-disk file) **regardless of the flag**, so storing costs nothing and
turning the channel on later needs no re-index. `memory_search`/`memory_get_context` accept an
optional `facets` list of `{subject, predicate}` query patterns (no `object`); when the flag is on
and the resulting pool is non-empty, `HybridRetriever.search_multi` fuses the pool — ranked by
each member's best rank across the query/sub-query/hypothesis hit lists (`facets.rank_facet_pool`)
— as one more weighted party in the RRF combination, even when no `queries`/`hypotheses` were
given. With the flag off, or no `facets` given, or an empty pool, behaviour is byte-identical to
today. `instructions.py` only mentions the facet channel (predicates included) when the flag is on.

### Migrating from v3

```bash
PYTHONPATH=/Users/romain/Memory-os-ai/v4/src /Users/romain/Memory-os-ai/.venv/bin/python -c "
from memory_os_v4 import MemoryV4, Config
m = MemoryV4(config=Config(data_dir='~/.memory-os-v4'))
print(m.migrate_v3('~/.memory-os-ai/_conversation_log.jsonl'))
m.flush()
"
```

Or, once the server is running, call the `memory_migrate_v3` tool (defaults to that same path,
read-only on it, idempotent — safe to re-run).

## Design clarifications (not deviations from ARCHITECTURE.md, but worth stating explicitly)

- **`valid_from` defaults to `event_time`** when a caller doesn't supply one (for episodes, facts,
  and docs alike). This is what makes bi-temporal `at_time` queries behave correctly: without it,
  a fact would appear "always valid" even before it was recorded, and the supersession example in
  the spec (a later fact excluding an earlier one from `at_time` queries before it existed) would
  not work. `MemoryItem`'s own default (`valid_from=None`, i.e. open) is unchanged for callers who
  construct items directly.
- **Single-sentence entity extraction keeps the sentence-start subject.** The literal spec rule
  ("capitalized spans not at sentence start, unless also seen elsewhere") is applied only for
  multi-sentence text. A one-sentence atomic fact ("Romain lives in Paris.") has no "elsewhere" to
  corroborate against, so dropping its subject would break entity-overlap supersession for the most
  common case (atomic facts). Multi-sentence documents/episodes still use the full start/mid rule.
- **`faiss` is imported lazily**, inside `VectorIndex.__init__`, not at module load time (see next
  section). `memory_os_v4/__init__.py` also pins `OMP_NUM_THREADS`/`MKL_NUM_THREADS`/
  `VECLIB_MAXIMUM_THREADS`/`OPENBLAS_NUM_THREADS`/`KMP_DUPLICATE_LIB_OK` to avoid it.

## Known limitation: faiss + torch segfault on this machine

On this Apple Silicon build (faiss-cpu 1.13.2 + torch 2.10 MPS build), importing `faiss` before
sentence-transformers has run at least one real forward pass **reliably segfaults the process**
the first time both a torch computation and a faiss search happen in the same process (two
independent multi-threaded BLAS/OpenMP runtimes racing). Reproduced deterministically outside this
package too. Mitigation implemented here:

1. `faiss` is imported lazily (`VectorIndex.__init__`), so merely importing `memory_os_v4` doesn't
   pull it in ahead of the embedder.
2. `Embedder._ensure_model()` runs a one-token warm-up `encode()` right after loading the model,
   before any `VectorIndex` (and therefore `faiss`) is constructed.
3. Both libraries are pinned to a single BLAS thread (`torch.set_num_threads(1)`,
   `faiss.omp_set_num_threads(1)`, plus the process-wide env vars in `__init__.py`).

With all three in place the real-MiniLM integration test (`test_core_slow_integration.py`) runs
clean. This is an environment workaround, not a library bug fix — if faiss or torch wheels change,
re-verify with a two-line repro (`import faiss; SentenceTransformer(...).encode(...)`) before
relaxing any of the three mitigations. Single-threaded BLAS is a acceptable trade for a memory
store at this scale (< 100k vectors, FlatIP is brute-force regardless of thread count).

## Other known limitations

- `add_facts` duplicate probes scan live items; explicit identity timeline updates sort the
  affected property timeline; untyped additions skip replacement scans. Consolidation
  duplicate sweeps remain quadratic in active fact-like items.
- `HashEmbedder` is a hashing bag-of-words embedder for fast, ML-free tests; it has no semantic
  generalization. Temporal replacement uses explicit metadata with every embedder.
- Core blocks default to the resolved project. Set `scope="global"` to share a block explicitly;
  a project block overrides its global counterpart. Legacy unscoped blocks load under
  `default` and are never silently shared. `project="*"` reads across projects; block writes
  with `"*"` use the existing concrete default-project policy. Status, forgetting, and
  consolidation honor the same resolved read scope; direct engine callers may pass
  `project=None` for all-project operations.
- `llm.py`/`extract.llm_facts` are inert unless `MEMORY_V4_LLM_URL` is set to a reachable
  OpenAI-compatible server; never required by tests.

## Benchmarks

Retrieval measurements, their exact sources and their limits are in [`BENCHMARKS.md`](../BENCHMARKS.md). The table
that used to stand here (LoCoMo and LongMemEval-oracle Recall@10 of September 2026, and a comparison with A-Mem) was
**exploratory and not attested**: no frozen commit or manifest, part of it on LoCoMo, which had been used for tuning,
and several rows dependent on an offline LLM. It was removed in 4.2.0. The exploratory ledger stays in
[`RESULTS.md`](RESULTS.md) and [`docs/ABLATIONS.md`](docs/ABLATIONS.md) as a history of development, not as a
measurement.

## Switching a client from v3 to v4

The v3 server, its `.mcp.json` and data (`~/.memory-os-ai`) are untouched. To try v4 in Claude Code,
add the `memory-os-v4` entry from `v4/mcp.example.json` to your MCP config (keep or drop the v3
entry), then import the v3 history once:

```bash
cd /Users/romain/Memory-os-ai/v4 && PYTHONPATH=src HF_HUB_OFFLINE=1 MEMORY_V4_DIR=~/.memory-os-v4 /Users/romain/Memory-os-ai/.venv/bin/python -c "from memory_os_v4 import MemoryV4; m=MemoryV4(); print(m.migrate_v3('~/.memory-os-ai/_conversation_log.jsonl')); m.flush()"
```

Self-check of every MCP tool (temp dir, no model download):

```bash
cd /Users/romain/Memory-os-ai/v4 && PYTHONPATH=src HF_HUB_OFFLINE=1 /Users/romain/Memory-os-ai/.venv/bin/python -m memory_os_v4.server --selfcheck
```
