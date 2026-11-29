"""4.2.0 (Lot 3, D22): the PUBLIC summary of an H2 retrieval run (`beam_h2.py retrieve`).

    python -I -B scripts/beam_h2_public_summary.py <result.json> <plan.json> <summary.json>

The raw `result.json` and `plan.json` stay private: they hold local paths (engine file, sys.path, loaded modules,
model cache, attested files). This tool publishes only what a CLOSED, TYPED schema names:
- from the result: identity, hashes, counts, protocol, recall, paired delta (exact fractions), decision, and per
  arm the resolved encoder and usage;
- from the plan: the protocol fields and the full resolved configuration of each arm (the 61 fields of H2).

Every mapping must have exactly the keys of its schema: an extra or a missing key refuses. There is NO heuristic
path filter. First, the two private input files must be the reviewed pair (APPROVED_INPUTS: their SHA-256), so
every number, hash, commit id and fraction comes from reviewed bytes. Then every published string, structured or
prose, must be exactly one of the values reviewed for ITS field (APPROVED, pinned from the H2 freeze v3); any other
value refuses by policy. A new run publishes only after a reviewed change of both APPROVED_INPUTS and APPROVED. The plan must be the one the result names (SHA-256). The output
records the SHA-256 of both private files, and is deterministic: sorted keys, LF line ends, a final newline.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import sys

FORMAT = "memory-os-beam-h2-public-summary-v2"
ARMS = ("lexical", "semantic")
# How nothing private can be published (Codex Lot 3 r1 to r8). Syntax never establishes confidentiality, so the
# guarantee is a chain of reviewed values, not a filter:
# 1. the two private INPUT FILES must be the reviewed pair (APPROVED_INPUTS: SHA-256 of result.json and plan.json);
#    a single changed byte, including in a number or a hash, changes the digest and refuses;
# 2. every published string must be one of the values reviewed for its field (APPROVED below);
# 3. the prose values are the reviewed texts below (REVIEWED_TEXT);
# 4. the types (identifiers, versions, Hub model ids, hashes, fractions, finite numbers) check the syntax only.
REVIEWED_TEXT = frozenset((
    "lexical Recall@10 >= semantic Recall@10 - 2/100 AND lower bound of the paired CI95 >= -3/100; a missing interval never passes",
    "whole conversation; question-weighted within sampled conversations",
    "lexical minus semantic",
    "retrospective parity check on BEAM 100K only; no claim of superior recall, no statistical independence, nothing about generated answers or agent tasks",
    "Recall@10 of annotated turns after packing to the shared context budget",
    "paired delta lexical minus semantic over scored questions",
    "memory_chat_save of observable chat content/role/session/id and explicit time_anchor only; lossless 1,024-character quotes; no metadata or gold enrichment",
    "by the supervisor, after BOTH arms completed AND every final gate passed (freeze, runtime, resources, time, worker attestations); workers never read annotations into their output; any error leaves an explicit invalid result and no score",
    "questions without annotated evidence are executed in both arms and excluded from the recall denominator only",
    "BEAM 100K was already observed before the H2 threshold was set: C4 Recall@10 0.462 versus same-arm BM25 0.445 (v4/docs/BEAM_RESULT_V2.md, plan beam-c4-retrieval-v2).",
    "The arms move from private JSONL stores behind MCP stdio (v2 campaign) to fresh sqlite_s1 stores driven in process; the measure holds on this frozen corpus only and is not an independent test.",
    "A rerun of the same C4 arm on MPS over BEAM 100K was observed as well (mps-beam-reuse-v1, Recall@10 0.4625, v4/bench/results/mps_beam_reuse_v1_summary.json).",
    "threshold met with every question executed in both arms and 0 failure: the lexical profile may become the recommended default",
    "semantic stays recommended, lexical is offered as the light profile and the gap is published",
    "no claim of superior recall",
))
# Every published string, structured or prose, must be exactly one of the values reviewed FOR ITS FIELD, pinned
# below from the H2 freeze v3 (plan d86b1d59, result f56292f3). Numbers, hashes, commit ids and exact fractions are
# NOT judged here: they are bound by APPROVED_INPUTS (the digests of the reviewed input files). A new run (the
# replay R1) publishes only after a reviewed change of APPROVED_INPUTS and of this table.
APPROVED = {
    "$plan.arm_order[]": frozenset(("lexical", "semantic",)),
    "$plan.arms.lexical.bm25_profile": frozenset(("scoped_literal",)),
    "$plan.arms.lexical.data_dir": frozenset(("<fresh private sqlite_s1 store per arm and per conversation>",)),
    "$plan.arms.lexical.dense_norm": frozenset(("minmax",)),
    "$plan.arms.lexical.device": frozenset(("auto",)),
    "$plan.arms.lexical.embed_dtype": frozenset(("native",)),
    "$plan.arms.lexical.embed_model": frozenset(("ibm-granite/granite-embedding-97m-multilingual-r2",)),
    "$plan.arms.lexical.fusion": frozenset(("cc",)),
    "$plan.arms.lexical.maintenance_mode": frozenset(("disabled",)),
    "$plan.arms.lexical.rerank_device": frozenset(("auto",)),
    "$plan.arms.lexical.retrieval_profile": frozenset(("lexical",)),
    "$plan.arms.lexical.sqlite_embedding_namespace": frozenset(("v1",)),
    "$plan.arms.lexical.store_backend": frozenset(("sqlite_s1",)),
    "$plan.arms.lexical.temporal_query_mode": frozenset(("off",)),
    "$plan.arms.lexical.write_mode": frozenset(("read_write",)),
    "$plan.arms.semantic.bm25_profile": frozenset(("scoped_literal",)),
    "$plan.arms.semantic.data_dir": frozenset(("<fresh private sqlite_s1 store per arm and per conversation>",)),
    "$plan.arms.semantic.dense_norm": frozenset(("minmax",)),
    "$plan.arms.semantic.device": frozenset(("auto",)),
    "$plan.arms.semantic.embed_dtype": frozenset(("native",)),
    "$plan.arms.semantic.embed_model": frozenset(("ibm-granite/granite-embedding-97m-multilingual-r2",)),
    "$plan.arms.semantic.fusion": frozenset(("cc",)),
    "$plan.arms.semantic.maintenance_mode": frozenset(("disabled",)),
    "$plan.arms.semantic.rerank_device": frozenset(("auto",)),
    "$plan.arms.semantic.retrieval_profile": frozenset(("semantic",)),
    "$plan.arms.semantic.sqlite_embedding_namespace": frozenset(("v1",)),
    "$plan.arms.semantic.store_backend": frozenset(("sqlite_s1",)),
    "$plan.arms.semantic.temporal_query_mode": frozenset(("off",)),
    "$plan.arms.semantic.write_mode": frozenset(("read_write",)),
    "$plan.capture": frozenset(("memory_chat_save of observable chat content/role/session/id and explicit time_anchor only; lossless 1,024-character quotes; no metadata or gold enrichment",)),
    "$plan.decision.always": frozenset(("no claim of superior recall",)),
    "$plan.decision.met": frozenset(("threshold met with every question executed in both arms and 0 failure: the lexical profile may become the recommended default",)),
    "$plan.decision.not_met": frozenset(("semantic stays recommended, lexical is offered as the light profile and the gap is published",)),
    "$plan.metric": frozenset(("Recall@10 of annotated turns after packing to the shared context budget",)),
    "$plan.missing_evidence": frozenset(("questions without annotated evidence are executed in both arms and excluded from the recall denominator only",)),
    "$plan.model.expected.device": frozenset(("mps",)),
    "$plan.model.expected.parameter_devices[]": frozenset(("mps",)),
    "$plan.model.expected.parameter_dtypes[]": frozenset(("torch.bfloat16",)),
    "$plan.model.id": frozenset(("ibm-granite/granite-embedding-97m-multilingual-r2",)),
    "$plan.retrospective.prior_exposure[]": frozenset(("A rerun of the same C4 arm on MPS over BEAM 100K was observed as well (mps-beam-reuse-v1, Recall@10 0.4625, v4/bench/results/mps_beam_reuse_v1_summary.json).", "BEAM 100K was already observed before the H2 threshold was set: C4 Recall@10 0.462 versus same-arm BM25 0.445 (v4/docs/BEAM_RESULT_V2.md, plan beam-c4-retrieval-v2).", "The arms move from private JSONL stores behind MCP stdio (v2 campaign) to fresh sqlite_s1 stores driven in process; the measure holds on this frozen corpus only and is not an independent test.",)),
    "$plan.run_id": frozenset(("h2-lexical-parity-v1",)),
    "$plan.scoring": frozenset(("by the supervisor, after BOTH arms completed AND every final gate passed (freeze, runtime, resources, time, worker attestations); workers never read annotations into their output; any error leaves an explicit invalid result and no score",)),
    "$plan.search.kinds[]": frozenset(("fact",)),
    "$plan.search.tool": frozenset(("memory_search",)),
    "$plan.statistic": frozenset(("paired delta lexical minus semantic over scored questions",)),
    "$plan.version": frozenset(("beam-h2-lexical-parity-v3",)),
    "$result.arms.lexical.arm": frozenset(("lexical",)),
    "$result.arms.lexical.engine": frozenset(("memory_os_v4",)),
    "$result.arms.lexical.engine_version": frozenset(("4.1.0",)),
    "$result.arms.lexical.python": frozenset(("3.11.14 (main, Oct  9 2025, 16:16:55) [Clang 17.0.0 (clang-1700.4.4.1)]",)),
    "$result.arms.semantic.arm": frozenset(("semantic",)),
    "$result.arms.semantic.encoder.device": frozenset(("mps",)),
    "$result.arms.semantic.encoder.model": frozenset(("ibm-granite/granite-embedding-97m-multilingual-r2",)),
    "$result.arms.semantic.encoder.output_dtype": frozenset(("float32",)),
    "$result.arms.semantic.encoder.parameter_dtypes[]": frozenset(("torch.bfloat16",)),
    "$result.arms.semantic.encoder.runtime.numpy": frozenset(("2.4.2",)),
    "$result.arms.semantic.encoder.runtime.sentence-transformers": frozenset(("5.2.3",)),
    "$result.arms.semantic.encoder.runtime.torch": frozenset(("2.10.0",)),
    "$result.arms.semantic.encoder.runtime.transformers": frozenset(("5.2.0",)),
    "$result.arms.semantic.engine": frozenset(("memory_os_v4",)),
    "$result.arms.semantic.engine_version": frozenset(("4.1.0",)),
    "$result.arms.semantic.python": frozenset(("3.11.14 (main, Oct  9 2025, 16:16:55) [Clang 17.0.0 (clang-1700.4.4.1)]",)),
    "$result.arms.semantic.usage.model_device": frozenset(("mps",)),
    "$result.arms.semantic.usage.model_dtype": frozenset(("torch.bfloat16",)),
    "$result.bootstrap.method": frozenset(("percentile",)),
    "$result.bootstrap.unit": frozenset(("whole conversation; question-weighted within sampled conversations",)),
    "$result.claim": frozenset(("retrospective parity check on BEAM 100K only; no claim of superior recall, no statistical independence, nothing about generated answers or agent tasks",)),
    "$result.decision": frozenset(("semantic_stays_recommended_lexical_light_profile_gap_published",)),
    "$result.paired_delta.definition": frozenset(("lexical minus semantic",)),
    "$result.run_id": frozenset(("h2-lexical-parity-v1",)),
    "$result.threshold.rule": frozenset(("lexical Recall@10 >= semantic Recall@10 - 2/100 AND lower bound of the paired CI95 >= -3/100; a missing interval never passes",)),
    "$result.version": frozenset(("beam-h2-lexical-parity-v3",)),
}
FREE_TYPES = ("sha256", "hex40", "frac")
assert REVIEWED_TEXT <= frozenset().union(*APPROVED.values())     # every reviewed prose text is approved per field


def _approved(value: str, where: str) -> str:
    field = re.sub(r"\[\d+\]", "[]", where)
    if value not in APPROVED.get(field, ()):
        raise ValueError(f"{field}: not an approved value for this field (a reviewed change of APPROVED is required)")
    return value


SHA256, HEX40 = re.compile(r"[0-9a-f]{64}"), re.compile(r"[0-9a-f]{40}")
FRACTION = re.compile(r"-?\d+(?:/[1-9]\d*)?")              # never a zero denominator
IDENT = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
MODEL_ID = re.compile(r"[A-Za-z0-9][\w.-]{0,95}/[A-Za-z0-9][\w.-]{0,95}")
PLACEHOLDER = re.compile(r"<[a-z0-9 _-]{1,120}>")
PYVERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+ \([A-Za-z0-9 ,:]{1,80}\) \[[A-Za-z0-9 .()-]{1,80}\]")
VERSION = re.compile(r"[0-9][0-9A-Za-z.+-]*")

# Type tokens: int, float (finite; int accepted), bool, none, sha256, hex40, frac, version, ident, model_id,
# placeholder, pyversion, text (a reviewed prose string); ("list", t); ("or", t...);
# a dict = a mapping with EXACTLY these keys; ("select", dict) = only these keys are KEPT (the others are not
# published), each then checked exactly. Selection is used only where the private file holds fields that are
# deliberately withheld (paths, environment, supervisor traces); every nested block below is exact.
INT, FLOAT, BOOL, NONE = "int", "float", "bool", "none"          # no generic string type: see REVIEWED_TEXT
ENCODER = {"model": "model_id", "model_revision": "hex40", "device": "ident", "parameter_dtypes": ("list", "ident"),
           "output_dtype": "ident", "normalized": BOOL, "batch_size": INT, "max_seq_length": INT,
           "runtime": {"torch": "version", "sentence-transformers": "version", "transformers": "version",
                       "numpy": "version"},
           "encoder_source_sha256": "sha256"}
USAGE = {"encoder_calls": INT, "encoder_texts": INT, "encoder_input_tokens": INT, "padded_input_tokens": INT,
         "reranker_calls": INT, "model_dtype": "ident", "model_device": "ident"}
ARM = ("select", {"arm": "ident", "engine": "ident", "engine_version": "version", "python": "pyversion", "runtime_sha256": "sha256",
       "runtime_verified": BOOL, "question_ids_sha256": "sha256", "questions": INT, "seconds": FLOAT,
       "rankings_sha256": "sha256", "ml_free": BOOL, "config_patch": {},
       "encoder": ("or", NONE, ("select", ENCODER)), "usage": ("or", NONE, ("select", USAGE))})
RECALL = {"value": FLOAT, "exact": "frac"}
RESULT = {"run_id": "ident", "version": "ident", "synthetic": BOOL, "source_commit": "hex40", "manifest_sha256": "sha256",
          "plan_sha256": "sha256", "dataset_sha256": "sha256", "questions_sha256": "sha256", "expected": INT,
          "executed": INT, "failed": INT, "scored": INT, "clusters": INT, "minimum_clusters": INT,
          "threshold": {"point_margin": "frac", "ci_lower_margin": "frac", "rule": "text"},
          "bootstrap": {"replicates": INT, "unit": "text", "confidence": FLOAT, "ci_indexes": ("list", INT),
                        "method": "ident", "seed": INT},
          "recall_at_10": {"lexical": RECALL, "semantic": RECALL},
          "paired_delta": {"definition": "text", "mean": FLOAT, "exact": "frac", "ci95": ("list", FLOAT),
                           "ci95_exact": ("list", "frac")},
          "rankings_sha256": {"lexical": "sha256", "semantic": "sha256"}, "complete": BOOL,
          "point_criterion_met": BOOL, "ci_criterion_met": BOOL, "threshold_met": BOOL, "decision": "ident", "claim": "text",
          "arms": {"lexical": ARM, "semantic": ARM}}
RESULT_SCHEMA = ("select", RESULT)
# The 61 resolved fields of an H2 arm, each with its own type (Codex Lot 3 r2, point 2): booleans, integers and
# finite numbers as frozen; categorical strings as identifiers or enumerations; the data directory only as the
# plan's placeholder; models as hub identifiers.
CONFIG = {
    "project_registry": NONE,
    "data_dir": "placeholder",
    "embed_model": "model_id",
    "device": "ident",
    "hash_dim": INT,
    "embed_max_seq_length": INT,
    "embed_batch_size": INT,
    "embed_dtype": ("enum", "native", "float32"),
    "batch_facts": BOOL,
    "fusion": "ident",
    "w_dense": FLOAT,
    "w_bm25": FLOAT,
    "w_entity": FLOAT,
    "candidates": INT,
    "rerank_model": ("or", NONE, "model_id"),
    "rerank_top_n": INT,
    "rerank_weight": FLOAT,
    "rerank_device": "ident",
    "dedup_cos": FLOAT,
    "supersede_cos": FLOAT,
    "half_life_episode_days": FLOAT,
    "half_life_fact_days": FLOAT,
    "half_life_doc_days": FLOAT,
    "half_life_default_days": FLOAT,
    "use_recency": BOOL,
    "use_entities": BOOL,
    "use_bm25": BOOL,
    "use_dense": BOOL,
    "block_char_limit": INT,
    "episode_ttl_days": INT,
    "maintenance_mode": "ident",
    "write_mode": "ident",
    "multi_vector": BOOL,
    "chunk_tokens": INT,
    "chunk_overlap": INT,
    "multi_vector_candidate_mult": INT,
    "use_stemming": BOOL,
    "bm25_profile": ("enum", "legacy", "scoped_literal"),
    "lexical_first": BOOL,
    "lexical_guard_k": INT,
    "neighbor_expansion": BOOL,
    "neighbor_seed": INT,
    "neighbor_decay": FLOAT,
    "neighbor_window": INT,
    "recency_only_with_at_time": BOOL,
    "temporal_query_mode": "ident",
    "temporal_bm25_boost": FLOAT,
    "full_candidate_scoring": BOOL,
    "entity_expansion": BOOL,
    "expansion_seed": INT,
    "expansion_decay": FLOAT,
    "dense_norm": "ident",
    "index_keywords": BOOL,
    "multi_query_rrf_k": INT,
    "facet_channel": BOOL,
    "facet_weight": FLOAT,
    "facet_share": FLOAT,
    "store_backend": "ident",
    "work_state": BOOL,
    "sqlite_embedding_namespace": "ident",
    "retrieval_profile": ("enum", "lexical", "semantic"),
}
CONFIG_KEYS = tuple(CONFIG)
PLAN = {"run_id": "ident", "version": "ident", "arm_order": ("list", "ident"), "seed": INT, "metric": "text",
        "statistic": "text",
        "top_k": INT, "context_bytes": INT, "chunk_chars": INT, "ingest_bytes": INT, "query_bytes": INT,
        "search": {"tool": "ident", "kinds": ("list", "ident"), "queries": NONE, "rerank": BOOL, "at_time": NONE},
        "capture": "text", "scoring": "text", "missing_evidence": "text",
        "model": {"id": "model_id", "revision": "hex40",
                  "expected": {"device": "ident", "parameter_devices": ("list", "ident"),
                               "parameter_dtypes": ("list", "ident")}},
        "budgets": {"retrieval_seconds": INT, "conversation_seconds": INT, "swap_bytes": INT, "free_bytes": INT,
                    "nice": INT, "concurrency": INT, "downloads": INT, "llm_calls": INT, "encoder_calls": INT},
        "retrospective": {"independence_claim": BOOL, "tuning_allowed": BOOL, "prior_exposure": ("list", "text")},
        "decision": {"met": "text", "not_met": "text", "always": "text"},
        "spec": {"dataset_sha256": "sha256", "revision": "hex40", "conversations": INT, "messages": INT,
                 "questions": INT, "scored": INT, "minimum_clusters": INT, "synthetic": BOOL},
        "arms": {"lexical": CONFIG, "semantic": CONFIG}}
PLAN_SCHEMA = ("select", PLAN)
WITHHELD = (("spec", "model_cache"),)        # plan fields removed by name (a local path), recorded as withheld


_MISSING = object()


def _admits_none(schema) -> bool:
    return schema == NONE or (isinstance(schema, tuple) and schema[0] == "or" and NONE in schema[1:])


def project(value, schema, where="$"):
    """The value restricted to ``schema``; refuses any mismatch (extra, missing or mistyped)."""
    if isinstance(schema, dict):
        if not isinstance(value, dict):
            raise ValueError(f"{where}: a mapping is required")
        if set(value) != set(schema) or any(item is _MISSING for item in value.values()):
            raise ValueError(f"{where}: keys differ from the closed schema (extra {sorted(set(value) - set(schema))}, "
                             f"missing {sorted(k for k in schema if value.get(k, _MISSING) is _MISSING)})")
        return {key: project(value[key], schema[key], f"{where}.{key}") for key in schema}
    if isinstance(schema, tuple) and schema[0] == "select":
        if not isinstance(value, dict):
            raise ValueError(f"{where}: a mapping is required")
        # A key absent from the private file is kept as null only when its schema admits none (the lexical arm has
        # no ``usage``); any other absence refuses.
        return project({key: value.get(key, None if _admits_none(sub) else _MISSING) for key, sub in schema[1].items()},
                       schema[1], where)
    if value is _MISSING:
        raise ValueError(f"{where}: missing")
    if isinstance(schema, tuple) and schema[0] == "list":
        if not isinstance(value, list):
            raise ValueError(f"{where}: a list is required")
        return [project(item, schema[1], f"{where}[{index}]") for index, item in enumerate(value)]
    if isinstance(schema, tuple) and schema[0] == "or":
        errors = []
        for option in schema[1:]:
            try:
                return project(value, option, where)
            except ValueError as exc:
                mapping = isinstance(option, dict) or (isinstance(option, tuple) and option[0] == "select")
                errors.append((mapping and isinstance(value, dict), exc))
        specific = [exc for matched, exc in errors if matched]
        raise specific[0] if specific else ValueError(f"{where}: no allowed type")
    checks = {NONE: lambda v: v is None, BOOL: lambda v: type(v) is bool, INT: lambda v: type(v) is int,
              FLOAT: lambda v: type(v) in (int, float) and math.isfinite(v),
              "ident": lambda v: type(v) is str and IDENT.fullmatch(v),
              "model_id": lambda v: type(v) is str and MODEL_ID.fullmatch(v),
              "placeholder": lambda v: type(v) is str and PLACEHOLDER.fullmatch(v),
              "pyversion": lambda v: type(v) is str and PYVERSION.fullmatch(v),
              "text": lambda v: type(v) is str and v in REVIEWED_TEXT,
              "sha256": lambda v: type(v) is str and SHA256.fullmatch(v),
              "hex40": lambda v: type(v) is str and HEX40.fullmatch(v),
              "frac": lambda v: type(v) is str and FRACTION.fullmatch(v),
              "version": lambda v: type(v) is str and VERSION.fullmatch(v)}
    if isinstance(schema, tuple) and schema[0] == "enum":
        if type(value) is not str or value not in schema[1:]:
            raise ValueError(f"{where}: not one of {list(schema[1:])}")
        return _approved(value, where)
    if not checks[schema](value):
        raise ValueError(f"{where}: not a {schema}")
    if isinstance(value, str) and schema not in FREE_TYPES:
        return _approved(value, where)
    return value


# The reviewed pair of private input files (H2 freeze v3, retrieval of 22 November 2026): (result.json, plan.json).
APPROVED_INPUTS = frozenset({
    ("f56292f32b239e4da9f2c8dc58db33632595b789b0325ebc41e5c8f3f9d2235e",
     "d86b1d59eb3bcb3d72682f3fb8115e944e02a727a5d431899382a9b03d6c70bf"),
})


def summarize(result: dict, plan: dict, result_sha256: str, plan_sha256: str,
              approved_inputs=APPROVED_INPUTS) -> dict:
    """``approved_inputs`` is a parameter only so that the tests can exercise the schema on synthetic inputs; the
    command line always uses APPROVED_INPUTS."""
    if (result_sha256, plan_sha256) not in approved_inputs:
        raise ValueError("the input files are not the reviewed pair (APPROVED_INPUTS): numbers, hashes and fractions "
                         "are published only from reviewed files; nothing written")
    if not isinstance(result, dict) or "run_id" not in result or "arms" not in result:
        raise ValueError("not an H2 result")
    if result.get("synthetic") is not False or result.get("complete") is not True:
        raise ValueError("only a complete, non-synthetic H2 result is summarized")
    if result.get("plan_sha256") != plan_sha256:
        raise ValueError("the plan is not the one this result names (SHA-256)")
    plan = json.loads(json.dumps(plan))                  # a private copy: the withheld fields are removed by name
    withheld = []
    for block, key in WITHHELD:
        if isinstance(plan.get(block), dict) and key in plan[block]:
            del plan[block][key]
            withheld.append(f"{block}.{key}")
    public_plan = project(plan, PLAN_SCHEMA, "$plan")
    arms = result.get("arms")
    if public_plan["arm_order"] != list(ARMS) or not isinstance(arms, dict) or list(arms) != list(ARMS) \
            or [arm.get("arm") if isinstance(arm, dict) else None for arm in arms.values()] != list(ARMS):
        raise ValueError("the arms are not exactly lexical then semantic")
    configs = public_plan["arms"]
    differing = {key for key in CONFIG_KEYS if configs["lexical"][key] != configs["semantic"][key]}
    if differing != {"use_dense", "retrieval_profile"}:
        raise ValueError(f"the arms must differ in exactly retrieval_profile and use_dense, not {sorted(differing)}")
    public = project(result, RESULT_SCHEMA, "$result")
    public.update(format=FORMAT, private_result_sha256=result_sha256, private_plan_sha256=plan_sha256,
                  plan_public=public_plan, plan_withheld=withheld)
    return public


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print(__doc__.split("\n\n")[1].strip(), file=sys.stderr)
        return 2
    result_raw, plan_raw = Path(argv[0]).read_bytes(), Path(argv[1]).read_bytes()
    summary = summarize(json.loads(result_raw), json.loads(plan_raw), hashlib.sha256(result_raw).hexdigest(),
                        hashlib.sha256(plan_raw).hexdigest())
    target = Path(argv[2])
    target.write_bytes((json.dumps(summary, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
    print(hashlib.sha256(target.read_bytes()).hexdigest(), target.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
