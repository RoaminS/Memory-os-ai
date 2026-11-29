"""4.2.0 (Lot 3, D22): the PUBLIC summary of an H2 retrieval run (`beam_h2.py retrieve`).

    python -I -B scripts/beam_h2_public_summary.py <result.json> <plan.json> <summary.json>

The raw `result.json` and `plan.json` stay private: they hold local paths (engine file, sys.path, loaded modules,
model cache, attested files). This tool publishes only what a CLOSED, TYPED schema names:
- from the result: identity, hashes, counts, protocol, recall, paired delta (exact fractions), decision, and per
  arm the resolved encoder and usage;
- from the plan: the protocol fields and the full resolved configuration of each arm (the 61 fields of H2).

Every mapping must have exactly the keys of its schema: an extra or a missing key refuses. There is NO heuristic
path filter. The reviewed values are DATA: one approval record per run in v4/bench/results/approvals/<run>.json.
First, the two private input files must be the pair a record names (their SHA-256), so every number, hash, commit
id and fraction comes from reviewed bytes. Then every published string, structured or prose, must be exactly one of
the values that record reviewed for ITS field; any other value refuses by policy. A new run (R1) publishes only
after its own reviewed record is added. The plan must be the one the result names (SHA-256). The output records
the SHA-256 of both private files, and is deterministic: sorted keys, LF line ends, a final newline.
"""
from __future__ import annotations

import hashlib
import json
import contextvars
import math
from pathlib import Path
import re
import sys

FORMAT = "memory-os-beam-h2-public-summary-v2"
ARMS = ("lexical", "semantic")
# How nothing private can be published (Codex Lot 3 r1 to r9). Syntax never establishes confidentiality, so the
# guarantee is a chain of reviewed values, not a filter, and the reviewed values are DATA, not code (Romain,
# 2026-11-29): one approval record per run in v4/bench/results/approvals/<run>.json, reviewed like code. Each record:
# 1. names the reviewed pair of private INPUT FILES (SHA-256 of result.json and plan.json); a single changed byte,
#    including in a number or a hash, changes the digest and finds no record;
# 2. lists, for each text-valued field, the values reviewed for that field (``values``);
# 3. lists the reviewed prose texts (``reviewed_text``), each also approved for its own field.
# The types (identifiers, versions, Hub model ids, hashes, fractions, finite numbers) check the syntax only.
# Publishing the replay R1 = adding its reviewed record; this file does not change.
APPROVALS_DIR = Path(__file__).resolve().parents[1] / "v4" / "bench" / "results" / "approvals"
APPROVAL_FORMAT = "memory-os-beam-h2-approval-v1"
_CURRENT = contextvars.ContextVar("beam_h2_approval")
FREE_TYPES = ("sha256", "hex40", "frac")


def _approved(value: str, where: str) -> str:
    field = re.sub(r"\[\d+\]", "[]", where)
    _CURRENT.get()["consulted"].add(field)
    if value not in _CURRENT.get()["values"].get(field, ()):
        raise ValueError(f"{field}: not an approved value for this field (a reviewed approval record is required)")
    return value


def _unique_keys(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError(f"duplicate JSON key in an approval record: {sorted(k for k in keys if keys.count(k) > 1)[:3]}")
    return dict(pairs)


def load_approvals(directory: Path = APPROVALS_DIR) -> dict:
    """{(result_sha256, plan_sha256): record} from the reviewed approval records; any malformed record refuses."""
    records = {}
    for path in sorted(Path(directory).glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
        if not isinstance(record, dict) or set(record) != {"format", "run", "reviewed_by", "inputs", "values",
                                                            "reviewed_text"}:
            raise ValueError(f"{path.name}: not an approval record (closed keys)")
        if record["format"] != APPROVAL_FORMAT or record["run"] != path.stem or not IDENT.fullmatch(record["run"]) \
                or not isinstance(record["reviewed_by"], str) or not record["reviewed_by"].strip():
            raise ValueError(f"{path.name}: wrong format, run name or reviewer")
        inputs, values, texts = record["inputs"], record["values"], record["reviewed_text"]
        if not isinstance(inputs, dict) or set(inputs) != {"result_sha256", "plan_sha256"} \
                or not all(isinstance(v, str) and SHA256.fullmatch(v) for v in inputs.values()):
            raise ValueError(f"{path.name}: inputs must be the two SHA-256 of the reviewed files")
        if not isinstance(values, dict) or not values or not all(
                isinstance(k, str) and k.startswith(("$result.", "$plan.")) and isinstance(v, list) and v
                and all(isinstance(x, str) for x in v) and len(set(v)) == len(v) for k, v in values.items()):
            raise ValueError(f"{path.name}: values must map each field to a non-empty list of distinct strings")
        allowed = frozenset(x for v in values.values() for x in v)
        if not isinstance(texts, list) or len(set(texts)) != len(texts) or not set(texts) <= allowed:
            raise ValueError(f"{path.name}: every reviewed text must also be an approved value of its field")
        pair = (inputs["result_sha256"], inputs["plan_sha256"])
        if pair in records:
            raise ValueError(f"{path.name}: the input pair is approved twice")
        records[pair] = {"run": record["run"], "values": {k: frozenset(v) for k, v in values.items()},
                         "reviewed_text": frozenset(texts)}
    return records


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
INT, FLOAT, BOOL, NONE = "int", "float", "bool", "none"          # no generic string type: see the approvals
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
              "text": lambda v: type(v) is str and v in _CURRENT.get()["reviewed_text"],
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


def summarize(result: dict, plan: dict, result_sha256: str, plan_sha256: str, approvals=None) -> dict:
    """``approvals`` is a parameter only so that the tests can exercise the schema on synthetic inputs; the command
    line always loads the reviewed records of APPROVALS_DIR."""
    approvals = load_approvals() if approvals is None else approvals
    record = approvals.get((result_sha256, plan_sha256))
    if record is None:
        raise ValueError("the input files are not a reviewed pair (no approval record): numbers, hashes and fractions "
                         "are published only from reviewed files; nothing written")
    state = {**record, "consulted": set()}
    token = _CURRENT.set(state)
    try:
        summary = _summarize(result, plan, result_sha256, plan_sha256)
    finally:
        _CURRENT.reset(token)
    unknown = sorted(set(record["values"]) - state["consulted"])
    if unknown:          # a reviewed field that the schema never publishes is a mistake in the record, not data
        raise ValueError(f"the approval record names fields that are not published: {unknown[:5]}; nothing written")
    return summary


def _summarize(result: dict, plan: dict, result_sha256: str, plan_sha256: str) -> dict:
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
