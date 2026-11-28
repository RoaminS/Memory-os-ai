"""4.2.0 (Lot 3, D22): the PUBLIC summary of an H2 retrieval result (`beam_h2.py retrieve` -> `result.json`).

    python -I -B scripts/beam_h2_public_summary.py <result.json> <summary.json>

The raw `result.json` stays private: it holds local paths (engine file, sys.path, loaded modules) and per-run
environment details. This tool keeps a CLOSED list of fields (identity, hashes, counts, protocol, recall, paired
delta with exact fractions, decision, and the resolved configuration of each arm without any path). It records
the SHA-256 of the private file it read, and refuses to write if any absolute path or home directory would remain.
The output is deterministic: sorted keys, LF line ends, a final newline.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys

TOP = ("run_id", "version", "synthetic", "source_commit", "manifest_sha256", "plan_sha256", "dataset_sha256",
       "questions_sha256", "expected", "executed", "failed", "scored", "clusters", "minimum_clusters", "threshold",
       "bootstrap", "recall_at_10", "paired_delta", "rankings_sha256", "complete", "point_criterion_met",
       "ci_criterion_met", "threshold_met", "decision", "claim")
ARM = ("arm", "engine", "engine_version", "python", "runtime_sha256", "runtime_verified", "question_ids_sha256",
       "questions", "seconds", "rankings_sha256", "ml_free", "config_patch")
ENCODER = ("model", "model_revision", "device", "parameter_dtypes", "output_dtype", "normalized", "batch_size",
           "max_seq_length", "runtime", "encoder_source_sha256")
USAGE = ("encoder_calls", "encoder_texts", "encoder_input_tokens", "padded_input_tokens", "reranker_calls",
         "model_dtype", "model_device")
FORBIDDEN = re.compile(r"(?:^|[\s\"'(=])(?:/(?:Users|home|private|var|tmp|opt|Volumes)/|[A-Za-z]:\\|~/)")


def summarize(result: dict, result_sha256: str) -> dict:
    missing = [key for key in TOP if key not in result]
    if missing:
        raise ValueError(f"not an H2 result: missing {missing}")
    if result["synthetic"] is not False or result["complete"] is not True:
        raise ValueError("only a complete, non-synthetic H2 result is summarized")
    out = {key: result[key] for key in TOP}
    out["format"] = "memory-os-beam-h2-public-summary-v1"
    out["private_result_sha256"] = result_sha256
    arms = {}
    for name, arm in result["arms"].items():
        public = {key: arm.get(key) for key in ARM}
        encoder = arm.get("encoder")
        public["encoder"] = None if encoder is None else {key: encoder.get(key) for key in ENCODER}
        usage = arm.get("usage")
        public["usage"] = None if usage is None else {key: usage.get(key) for key in USAGE}
        arms[name] = public
    out["arms"] = arms
    text = json.dumps(out, sort_keys=True)
    if FORBIDDEN.search(text):
        raise ValueError("a local path would remain in the public summary; nothing written")
    return out


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__.split("\n\n")[1].strip(), file=sys.stderr)
        return 2
    source, target = Path(argv[0]), Path(argv[1])
    raw = source.read_bytes()
    summary = summarize(json.loads(raw), hashlib.sha256(raw).hexdigest())
    target.write_bytes((json.dumps(summary, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
    print(hashlib.sha256(target.read_bytes()).hexdigest(), target.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
