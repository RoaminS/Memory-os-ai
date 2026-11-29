"""4.2.0 (Lot 3, D22): the PUBLIC summary of an H2 retrieval run (`beam_h2.py retrieve`).

    python -I -B scripts/beam_h2_public_summary.py <result.json> <plan.json> <summary.json>

The raw `result.json` and `plan.json` stay private: they hold local paths (engine file, sys.path, loaded modules,
model cache, attested files). This tool publishes only what a CLOSED, TYPED schema names:
- from the result: identity, hashes, counts, protocol, recall, paired delta (exact fractions), decision, and per
  arm the resolved encoder and usage;
- from the plan: the protocol fields and the full resolved configuration of each arm (the 61 fields of H2).

Every mapping must have exactly the keys of its schema: an extra or a missing key refuses. Every string, and every
key name, is checked against path forms (POSIX absolute, home `~`/`~user`, relative `./` `../`, Windows drive
`C:\\` or `C:/`, UNC `\\\\host`). The plan must be the one the result names (SHA-256). The output records the SHA-256
of both private files, and is deterministic: sorted keys, LF line ends, a final newline.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys

FORMAT = "memory-os-beam-h2-public-summary-v2"
ARMS = ("lexical", "semantic")
PATH_LIKE = re.compile(r"(?:^|[\s\"'(=,;:<\[{])(?:~[\w.-]*[/\\]|\.\.?[/\\]|/[\w.@+-]+|[A-Za-z]:[\\/]|\\\\[\w.$-]+)"
                       r"|file:/", re.I)
SHA256, HEX40 = re.compile(r"[0-9a-f]{64}"), re.compile(r"[0-9a-f]{40}")
FRACTION = re.compile(r"-?\d+(?:/\d+)?")
VERSION = re.compile(r"[0-9][0-9A-Za-z.+-]*")

# Type tokens: str, int, float (int accepted), bool, none, sha256, hex40, frac, version; ("list", t); ("or", t...);
# a dict = a mapping with EXACTLY these keys; ("select", dict) = only these keys are KEPT (the others are not
# published), each then checked exactly. Selection is used only where the private file holds fields that are
# deliberately withheld (paths, environment, supervisor traces); every nested block below is exact.
STR, INT, FLOAT, BOOL, NONE = "str", "int", "float", "bool", "none"
ENCODER = {"model": STR, "model_revision": "hex40", "device": STR, "parameter_dtypes": ("list", STR),
           "output_dtype": STR, "normalized": BOOL, "batch_size": INT, "max_seq_length": INT,
           "runtime": {"torch": "version", "sentence-transformers": "version", "transformers": "version",
                       "numpy": "version"},
           "encoder_source_sha256": "sha256"}
USAGE = {"encoder_calls": INT, "encoder_texts": INT, "encoder_input_tokens": INT, "padded_input_tokens": INT,
         "reranker_calls": INT, "model_dtype": STR, "model_device": STR}
ARM = ("select", {"arm": STR, "engine": STR, "engine_version": "version", "python": STR, "runtime_sha256": "sha256",
       "runtime_verified": BOOL, "question_ids_sha256": "sha256", "questions": INT, "seconds": FLOAT,
       "rankings_sha256": "sha256", "ml_free": BOOL, "config_patch": {},
       "encoder": ("or", NONE, ("select", ENCODER)), "usage": ("or", NONE, ("select", USAGE))})
RECALL = {"value": FLOAT, "exact": "frac"}
RESULT = {"run_id": STR, "version": STR, "synthetic": BOOL, "source_commit": "hex40", "manifest_sha256": "sha256",
          "plan_sha256": "sha256", "dataset_sha256": "sha256", "questions_sha256": "sha256", "expected": INT,
          "executed": INT, "failed": INT, "scored": INT, "clusters": INT, "minimum_clusters": INT,
          "threshold": {"point_margin": "frac", "ci_lower_margin": "frac", "rule": STR},
          "bootstrap": {"replicates": INT, "unit": STR, "confidence": FLOAT, "ci_indexes": ("list", INT),
                        "method": STR, "seed": INT},
          "recall_at_10": {"lexical": RECALL, "semantic": RECALL},
          "paired_delta": {"definition": STR, "mean": FLOAT, "exact": "frac", "ci95": ("list", FLOAT),
                           "ci95_exact": ("list", "frac")},
          "rankings_sha256": {"lexical": "sha256", "semantic": "sha256"}, "complete": BOOL,
          "point_criterion_met": BOOL, "ci_criterion_met": BOOL, "threshold_met": BOOL, "decision": STR, "claim": STR,
          "arms": {"lexical": ARM, "semantic": ARM}}
RESULT_SCHEMA = ("select", RESULT)
SCALAR = ("or", NONE, BOOL, INT, FLOAT, STR)
CONFIG_KEYS = (
    "project_registry", "data_dir", "embed_model", "device", "hash_dim", "embed_max_seq_length", "embed_batch_size",
    "embed_dtype", "batch_facts", "fusion", "w_dense", "w_bm25", "w_entity", "candidates", "rerank_model",
    "rerank_top_n", "rerank_weight", "rerank_device", "dedup_cos", "supersede_cos", "half_life_episode_days",
    "half_life_fact_days", "half_life_doc_days", "half_life_default_days", "use_recency", "use_entities", "use_bm25",
    "use_dense", "block_char_limit", "episode_ttl_days", "maintenance_mode", "write_mode", "multi_vector",
    "chunk_tokens", "chunk_overlap", "multi_vector_candidate_mult", "use_stemming", "bm25_profile", "lexical_first",
    "lexical_guard_k", "neighbor_expansion", "neighbor_seed", "neighbor_decay", "neighbor_window",
    "recency_only_with_at_time", "temporal_query_mode", "temporal_bm25_boost", "full_candidate_scoring",
    "entity_expansion", "expansion_seed", "expansion_decay", "dense_norm", "index_keywords", "multi_query_rrf_k",
    "facet_channel", "facet_weight", "facet_share", "store_backend", "work_state", "sqlite_embedding_namespace",
    "retrieval_profile")
CONFIG = {key: SCALAR for key in CONFIG_KEYS}
PLAN = {"run_id": STR, "version": STR, "arm_order": ("list", STR), "seed": INT, "metric": STR, "statistic": STR,
        "top_k": INT, "context_bytes": INT, "chunk_chars": INT, "ingest_bytes": INT, "query_bytes": INT,
        "search": {"tool": STR, "kinds": ("list", STR), "queries": NONE, "rerank": BOOL, "at_time": NONE},
        "capture": STR, "scoring": STR, "missing_evidence": STR,
        "model": {"id": STR, "revision": "hex40",
                  "expected": {"device": STR, "parameter_devices": ("list", STR), "parameter_dtypes": ("list", STR)}},
        "budgets": {"retrieval_seconds": INT, "conversation_seconds": INT, "swap_bytes": INT, "free_bytes": INT,
                    "nice": INT, "concurrency": INT, "downloads": INT, "llm_calls": INT, "encoder_calls": INT},
        "retrospective": {"independence_claim": BOOL, "tuning_allowed": BOOL, "prior_exposure": ("list", STR)},
        "decision": {"met": STR, "not_met": STR, "always": STR},
        "spec": {"dataset_sha256": "sha256", "revision": "hex40", "conversations": INT, "messages": INT,
                 "questions": INT, "scored": INT, "minimum_clusters": INT, "synthetic": BOOL},
        "arms": {"lexical": CONFIG, "semantic": CONFIG}}
PLAN_SCHEMA = ("select", PLAN)
WITHHELD = (("spec", "model_cache"),)        # plan fields removed by name (a local path), recorded as withheld


_MISSING = object()


def _admits_none(schema) -> bool:
    return schema == NONE or (isinstance(schema, tuple) and schema[0] == "or" and NONE in schema[1:])


def _string_ok(value: str, where: str) -> str:
    if PATH_LIKE.search(value):
        raise ValueError(f"{where}: a path-like string would be published; nothing written")
    return value


def project(value, schema, where="$"):
    """The value restricted to ``schema``; refuses any mismatch (extra, missing or mistyped)."""
    if isinstance(schema, dict):
        if not isinstance(value, dict):
            raise ValueError(f"{where}: a mapping is required")
        if set(value) != set(schema) or any(item is _MISSING for item in value.values()):
            raise ValueError(f"{where}: keys differ from the closed schema (extra {sorted(set(value) - set(schema))}, "
                             f"missing {sorted(k for k in schema if value.get(k, _MISSING) is _MISSING)})")
        return {_string_ok(key, f"{where} key"): project(value[key], schema[key], f"{where}.{key}") for key in schema}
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
              FLOAT: lambda v: type(v) in (int, float), STR: lambda v: type(v) is str,
              "sha256": lambda v: type(v) is str and SHA256.fullmatch(v),
              "hex40": lambda v: type(v) is str and HEX40.fullmatch(v),
              "frac": lambda v: type(v) is str and FRACTION.fullmatch(v),
              "version": lambda v: type(v) is str and VERSION.fullmatch(v)}
    if not checks[schema](value):
        raise ValueError(f"{where}: not a {schema}")
    return _string_ok(value, where) if isinstance(value, str) else value


def summarize(result: dict, plan: dict, result_sha256: str, plan_sha256: str) -> dict:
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
