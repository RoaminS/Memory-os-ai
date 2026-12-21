# Benchmarks — Memory OS ai

> **Not a leaderboard.** This page reports **retrieval** measurements only, each tied to a commit, a frozen
> protocol and SHA-256 values. It says nothing about the quality of generated answers or about agent task
> success, which are **not evaluated**. No number below is transferable to another version without a new run.

| | |
|---|---|
| Release | 4.5.0 |
| Measured on 4.5.0 | **nothing** — no replay is planned for 4.5.0 without a separate GO |
| Measured on 4.4.1 | **nothing** — no replay was run for 4.4.1 |
| Measured on 4.4.0 | **nothing** — no replay was run for 4.4.0 |
| Measured on 4.3.1 | **nothing** — no replay was run for 4.3.1 |
| Measured on 4.3.0 | **nothing** — no replay was run for 4.3.0 |
| Latest attested measurement | R1: H2 replayed, unchanged, on **4.2.0** (commit `ec19331`), lexical vs semantic on BEAM 100K (§6) |
| Public summary of that measurement | [`v4/bench/results/beam_h2_420_r1_summary.json`](v4/bench/results/beam_h2_420_r1_summary.json), SHA-256 `dfd17c145ea256d6d4e2da522f013af12fbef1d526fcf05b4553da54c6680a5b` |
| Previous measurement | H2 on **4.1.0** (commit `60700d2`, §5): [`v4/bench/results/beam_h2_410_summary.json`](v4/bench/results/beam_h2_410_summary.json), SHA-256 `43410e41e782a60e20eaca29d7008c1ddb628f87d71df63c6b3749ebf9f7fa15` |

## 1. What is measured, what is not

- **Measured:** whether the memory engine retrieves the annotated evidence of a question within a fixed context
  budget (Recall@10 of the annotated turns after packing), with a paired, pre-registered comparison between two
  configurations of the same engine.
- **Not measured:** answer accuracy, LLM-judged quality, agent success, latency claims, cost, comparison with other
  products. No LLM is called by the measurements below (0 LLM calls, no judge).
- **Not a benchmark:** the synthetic gates P-A and P-B of the release qualification (G12/G13). They check
  integrity and the compact brief on synthetic stores; they are not reported here.

## 2. Datasets

| Dataset | Source and revision | Licence | Used here | Files held in Git |
|---|---|---|---|---|
| BEAM, 100K split | `https://huggingface.co/datasets/Mohammadta/BEAM`, revision `3205395e897e7318c7b094ef4e6047b9b82dbb03` | CC BY-SA 4.0 | H2 (§4), historical C4 run (§7) | none (aggregate results and SHA-256 values only) |
| LongMemEval-S | `https://huggingface.co/datasets/xiaowu0162/longmemeval` | MIT | historical run only (§7) | LLM-extracted facets (paraphrases), no verbatim turn |
| LoCoMo | `https://github.com/snap-research/locomo` | CC BY-NC 4.0 | **excluded** (§8) | none since 4.2.0 |

BEAM 100K as used by H2: the JSONL conversion `beam_100k.jsonl`, SHA-256
`613b85b9e5eca98b88de25bedb7490f1dbf61ae4c361d544452feea19bfa18a3`. It holds 20 conversations, 5,732 messages and
400 questions; 355 of the questions have annotated evidence and are scored. Nothing is excluded after the freeze.
**No dataset is redistributed** by this repository or by the packages. Attributions: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## 3. Systems compared (H2)

Both arms run the same engine at the same commit, with a fresh SQLite store per arm and per conversation and recency
disabled. The configurations differ in exactly two fields, `retrieval_profile` and `use_dense`. **The complete resolved
configuration of each arm** is published in the summary, under `plan_public.arms`. These are the 61 fields of the frozen
plan: fusion `cc`, weights dense 1.0 / BM25 1.5 / entity 0.5, 100 candidates, BM25 profile `scoped_literal`, lexical
guard 3, stemming, no rerank, recency off, store `sqlite_s1`, and so on. The tool checks that the arms differ in
exactly those two fields.

| Arm | Configuration | Resolved encoder | Time for 400 questions |
|---|---|---|---|
| `lexical` | `Config.lexical` (profile `lex-4.1.0-v1`), no embedding model, no ML module loaded | — | 16.1 s |
| `semantic` | default profile (C4) | `ibm-granite/granite-embedding-97m-multilingual-r2`, revision `835ad14087e140460703cf0fae09f97d469d65c2`, MPS, `torch.bfloat16`, batch 32, max sequence 512, normalised; torch 2.10.0, sentence-transformers 5.2.3, transformers 5.2.0 | 722.5 s (16,075 encoder calls) |

Runtime: CPython 3.11.14 on macOS arm64, the same verified runtime for both arms (`runtime.json` SHA-256
`e2db10e7cec6868bdd0110b9677a73c00f4e978f084850ec8c0f680afa05abfa`), offline (`HF_HUB_OFFLINE=1`), one thread.

## 4. Protocol (H2, frozen before any run)

- **Metric:** Recall@10 of the annotated turns after packing. The top 10 results go into a 12,000-byte context,
  with citations of 1,024 characters.
- **Statistic:** paired delta, lexical − semantic, with a bootstrap by whole conversation (20 clusters): 2,000
  replicates, seed `20261010`, 95% percentile interval.
- **Threshold, pre-registered:** lexical Recall@10 ≥ semantic − 2 points **and** lower bound of the 95% CI ≥ −3
  points, in exact arithmetic; a missing interval never passes.
- **Exposure:** BEAM 100K had been looked at before (in-sample, observed three times before H2). H2 is a
  **retrospective parity check**, with no tuning on this run and no claim of statistical independence.
- **Execution:** one attempt only, by the frozen launcher, after an independent review of the freeze. Manifest
  `60a957124df08838551f282b95cb8306d26944905dcd929c59111d5b139d331e`, plan
  `d86b1d59eb3bcb3d72682f3fb8115e944e02a727a5d431899382a9b03d6c70bf`. Protocol and guarantees:
  [`v4/docs/H2_RUN_v3.md`](v4/docs/H2_RUN_v3.md), freeze record: [`v4/docs/H2_FREEZE_v3.md`](v4/docs/H2_FREEZE_v3.md).

## 5. Results on 4.1.0 (H2, 22 November 2026)

| | Lexical | Semantic | Paired delta (lexical − semantic) |
|---|---:|---:|---:|
| Recall@10 (355 scored questions, 20 conversations) | **0.44089** (8677261/19681200) | **0.45764** (4503461/9840600) | **−1.675 points**, 95% CI **[−3.747, +0.404]** |

- 400 of 400 questions were executed in each arm, with 0 failures.
- The point criterion is met (−1.675 ≥ −2). The CI criterion is **not** met (−3.747 < −3). **The joint threshold is
  not met.**
- **Decision:** the semantic profile stays the recommended one; the lexical profile is offered as the light profile,
  with this gap published.
- These numbers belong to **4.1.0**. Between `60700d2` and 4.2.0 the ranking algorithms are unchanged
  (`rerank.py` changed only in log lines, for D7), but `extract.py`, `temporal.py` and `sqlite_store.py` changed.
  **H2 was therefore not transferred to 4.2.0**: 4.2.0 was measured by its own replay, R1 (§6).

## 6. Results on 4.2.0 (R1, 29 November 2026)

R1 re-ran H2, **unchanged** (same protocol, threshold, dataset and configurations as §3–§4), on the frozen 4.2.0
commit `ec1933147c4ee2e71e084efdedc32727b15561e2`: BEAM 100K, no LLM judge, one attempt, by the frozen launcher.

| | Lexical | Semantic | Paired delta (lexical − semantic) |
|---|---:|---:|---:|
| Recall@10 (355 scored questions, 20 conversations) | **0.44089** (8677261/19681200) | **0.45764** (4503461/9840600) | **−1.675 points**, 95% CI **[−3.747, +0.404]** |

- 400 of 400 questions were executed in each arm, with 0 failures. Time for 400 questions: 18.0 s (lexical) and
  951.9 s (semantic, 16,075 encoder calls), in the dedicated runtime verified before the run (SHA-256
  `d98247cfa80067505dbfa32592910849f679282169b540935c6e1f3ce02bc164`).
- The point criterion is met (−1.675 ≥ −2). The CI criterion is **not** met (−3.747 < −3). **The joint threshold is
  not met.**
- **Decision (unchanged):** the semantic profile stays the recommended one; the lexical profile is offered as the
  light profile, with this gap published.
- The exact Recall@10 fractions are those of the 4.1.0 run (§5). This is a retrospective parity check on BEAM 100K
  only: no claim of superior recall, no statistical independence, nothing about generated answers or agent tasks.
- Reviewed record: [`v4/bench/results/approvals/beam_h2_420_r1_v1.json`](v4/bench/results/approvals/beam_h2_420_r1_v1.json)
  (SHA-256 `e6e069f96d8c75ddd8db36f2ec63f08f646e09ebf658791f2a664cd31d9f4bde`); the summary and the record are also
  assets of the GitHub Release `v4.2.0`, with the same bytes.
- These numbers belong to **4.2.0**. **Nothing is claimed for 4.3.0** without a new run.
- **Nothing is claimed for 4.3.1** either: no replay was run for it.
- **Nothing is claimed for 4.4.0** either: no replay was run for it.
- **Nothing is claimed for 4.4.1** either: no replay was run for it.
- **Nothing is claimed for 4.5.0** either: no replay is planned for it.

How R1 was run (separate GOs for the dataset download and for the run). The bench tooling exists since 4.2.0; each
piece is checked by construction and refuses otherwise:
- `scripts/build_r1_runtime.py`: a dedicated runtime, made by the base interpreter's standard `venv` (without pip)
  and filled offline (`uv pip install --offline --no-index --require-hashes`) from the qualified semantic lock
  (`pylock.semantic-macos-arm64-py311.toml`, SHA-256
  `4549a711…`, 65 packages, 71 wheels); it must then hold exactly the locked distributions. The launcher starts a
  runtime only if the system interpreter (`/usr/bin/python3`, [`v4/bench/e2e/r1_verify.py`](v4/bench/e2e/r1_verify.py))
  finds its closure (runtime tree, base installation, non-system libraries) to be exactly a reviewed record
  committed in `v4/bench/e2e/r1_runtimes/`; one is committed, `runtime-r1.json` (built offline on 2026-11-29, closure
  reviewed by Codex), and no other runtime runs;
- `scripts/acquire_granite_r1.py`: the Granite snapshot of the 4.1.0 run (`835ad140…`, 10 files, 220,227,876 bytes)
  into a dedicated cache, each file checked against [`v4/bench/e2e/r1_granite_snapshot_v1.json`](v4/bench/e2e/r1_granite_snapshot_v1.json);
  `prepare` and `selfcheck` take that cache with `--model-cache`, never a default, and every later check compares it
  again with that record;
- `scripts/acquire_beam_100k.py`: the frozen revision, the parquet chosen by its SHA-256 and the JSONL converted with
  pyarrow 23.0.0, kept only if it is exactly `613b85b9…`;
- data, cache and runtime are refused under any production path, and the resource thresholds are checked first.

## 7. Historical measurements (other versions, kept with their limits)

| Run | Version and commit | Result | Limits |
|---|---|---|---|
| BEAM 100K, C4 vs BM25 (`beam-c4-retrieval-v2`) | 4.0.2 cycle, `95276a8123838bfe9f7937f6325307d6be88ac39`, plan `5878e5b54d71a6d6437a42f6e637e6a79552f7fda8d99828ace427dbbb5e604e` | Recall@10 0.462 vs 0.445, Δ +0.017, CI95 [−0.004, +0.040]; MRR 0.444 vs 0.436, Δ +0.008 [+0.003, +0.015]. **Pre-registered criterion not met** (lower bound of the recall CI not > 0) | Older engine (4.0.2 cycle), Granite encoder (14,792 s of encoding for 16,075 calls, about 4.1 h in all); same in-sample corpus as H2. Summary: [`v4/bench/results/beam_c4_retrieval_v2_summary.json`](v4/bench/results/beam_c4_retrieval_v2_summary.json) (`9a15d4d6…66b0`), report [`v4/docs/BEAM_RESULT_V2.md`](v4/docs/BEAM_RESULT_V2.md) |
| LongMemEval-S, C4 vs BM25 | `df04fc6da31010c5839f577a02355cd464c6ebe4`, recorded with the 4.0.2 qualification; plan `38c1877e3cc234107740f0587bc83b50c1e2c5ae518f0f12a948faca87a3b905`, dataset `08d8dad4be43ee2049a22ff5674eb86725d0ce5ff434cde2627e5e8e7e117894` | 500 executed, 479 with evidence, 466 clusters: Recall 0.754 [0.721, 0.785] vs 0.712, Δ +0.042 [+0.022, +0.061]; MRR 0.626 vs 0.614, Δ +0.012 | **Not independent:** the questions had been seen through the oracle split; MiniLM encoder; fixed distractors; not an official answer accuracy. Record: [`releases/4.0.2/evaluation.json`](releases/4.0.2/evaluation.json) (`3b46bce3…b80c`) |

## 8. Excluded on purpose

The following are **not** measurements, and are kept only as a development history ([`v4/RESULTS.md`](v4/RESULTS.md),
[`v4/docs/ABLATIONS.md`](v4/docs/ABLATIONS.md)):
- the LoCoMo and LongMemEval-oracle Recall@10 table of September 2026 that `v4/README.md` showed until 4.1.3,
  together with its comparison with A-Mem. It has no frozen commit or manifest, an inaccurate `embed_model`,
  latencies at 0.0 in `--from-dump` mode, and LoCoMo was used for tuning;
- every number that depends on an LLM: offline enrichment, query planning, LLM reranking, answer pilots;
- LoCoMo itself, under a non-commercial licence; no LoCoMo-derived file is in this repository since 4.2.0;
- LongMemEval-S replays (not independent) and LongMemEval-M (not used).

## 9. Reproduce

The frozen H2 harness is `v4/bench/e2e/beam_h2.py`, run through `scripts/run_beam_h2.sh`. Its three steps:

```bash
bash scripts/run_beam_h2.sh prepare  --plan-dir <new plan dir> --data <beam_100k.jsonl> --source-commit <commit> \
    --model-cache <cache root>/models--ibm-granite--granite-embedding-97m-multilingual-r2
bash scripts/run_beam_h2.sh selfcheck --plan-dir <new dir> --source-commit <commit> --model-cache <same>  # invented data only
bash scripts/run_beam_h2.sh retrieve --plan-dir <plan dir> --manifest-sha256 <manifest SHA-256>
```

- `retrieve` returns 0 for a complete measurement, whether or not the threshold is met.
- The public summary is derived with
  `python -I -B scripts/beam_h2_public_summary.py <result.json> <plan.json> <summary.json>`.
  - It keeps a closed, typed schema: extra or missing keys refuse.
  - The plan must be the one the result names.
  - Nothing is filtered by guesswork. The tool publishes only from a reviewed pair of private files: their SHA-256
    must be the pair of an approval record in `v4/bench/results/approvals/` (for H2 on 4.1.0:
    [`beam_h2_410_v3.json`](v4/bench/results/approvals/beam_h2_410_v3.json); for R1 on 4.2.0:
    [`beam_h2_420_r1_v1.json`](v4/bench/results/approvals/beam_h2_420_r1_v1.json)), so a
    single changed byte refuses. Every published string must also be one of the values that record reviewed for its
    field, and the prose is the record's closed list of reviewed texts. Publishing another run (as R1 was) takes a
    new reviewed record, as data; the code does not change.
  - It records the SHA-256 of both private files, and lists the fields withheld by name (`spec.model_cache`, a local
    model cache path).
- Cost of a run: 0 LLM calls, no judge. Hardware: Apple silicon with MPS for the semantic arm.
- The lexical arm needs no ML module. The R1 launcher, however, verifies its runtime on macOS only (the R1 cell:
  `/usr/bin/python3` and `otool`), so R1 itself runs on Apple silicon.
- From a clean clone: build the runtime, have its record (`record_to_review`, printed by the build) reviewed and
  committed in `v4/bench/e2e/r1_runtimes/`, acquire Granite and BEAM with the scripts of §6, then run
  `export MEMORY_EVAL_PYTHON=<runtime>/bin/python` before the three commands above.
  Without their GO flags the three scripts only print their plan and touch nothing.

## 10. Hashes

| Object | SHA-256 |
|---|---|
| H2 source commit | `60700d2881c51f377f5e707164b589e96220d417` (git) |
| H2 manifest | `60a957124df08838551f282b95cb8306d26944905dcd929c59111d5b139d331e` |
| H2 plan (private; its configurations are published in the summary) | `d86b1d59eb3bcb3d72682f3fb8115e944e02a727a5d431899382a9b03d6c70bf` |
| BEAM 100K JSONL | `613b85b9e5eca98b88de25bedb7490f1dbf61ae4c361d544452feea19bfa18a3` |
| H2 scored questions | `f9b3a54aabb92b4adbb7f45ddb3e1bef8f18399cb15c8e55b9fda2fba6d001e6` |
| H2 rankings, lexical / semantic | `a6021df03f50955371a8348a742469039a1169d405a158d90e200545b06806c6` / `a068eee42ae7644f1fb7be83e12ad3b3b936045a8c7cce05ba4d07b63c85cd26` |
| H2 private `result.json` (not published: it holds local paths) | `f56292f32b239e4da9f2c8dc58db33632595b789b0325ebc41e5c8f3f9d2235e` |
| H2 public summary | `43410e41e782a60e20eaca29d7008c1ddb628f87d71df63c6b3749ebf9f7fa15` |
| R1 source commit (4.2.0) | `ec1933147c4ee2e71e084efdedc32727b15561e2` (git) |
| R1 manifest | `d672894bd8c7b55eaa188a59f0a666a8def97ffcf052dbb87c0f2044372f6358` |
| R1 plan (private; its configurations are published in the summary) | `65918273d9ec5e91e54eda97d27f31329e36b5c240af00795211fd3d8ff3421a` |
| R1 scored questions | `f9b3a54aabb92b4adbb7f45ddb3e1bef8f18399cb15c8e55b9fda2fba6d001e6` (same as H2) |
| R1 rankings, lexical / semantic | `0907818eeca2026fe8e08d2a0c0f4ae71c1df5d55df9566fbf5864ebd43936f7` / `cda9b4855e90bca681cf6e764f044202330827d801b2a0e0fbbb27be3fef7797` |
| R1 private `result.json` (not published: it holds local paths) | `66032678679d6d9a56a0737c752ad649e1a2de2c21cd410fb0111919bb8336b9` |
| R1 public summary | `dfd17c145ea256d6d4e2da522f013af12fbef1d526fcf05b4553da54c6680a5b` |
| R1 reviewed record | `e6e069f96d8c75ddd8db36f2ec63f08f646e09ebf658791f2a664cd31d9f4bde` |

## 11. Limits

- **One dataset, in-sample.** BEAM 100K had been observed three times before H2.
- **Few clusters.** 20 conversations make wide intervals.
- **Annotations.** The evidence annotations are the dataset's, not reviewed here.
- **One cell.** macOS arm64; the semantic arm on MPS/bfloat16.
- **Not about answers.** A retrieval recall is not answer quality.
- **Not transferable.** Each number belongs to the version and the commit it names.

## 12. Attributions

- BEAM: Tavakoli et al., *Beyond a Million Tokens: Benchmarking and Enhancing Long-Term Memory in LLMs*
  (arXiv 2510.27246), CC BY-SA 4.0.
- LongMemEval: Copyright (c) 2024 Di Wu, MIT.
- LoCoMo: Maharana et al., *Evaluating Very Long-Term Conversational Memory of LLM Agents* (ACL 2024), CC BY-NC 4.0.
  It is cited, not used for any figure on this page.

Full notices: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
