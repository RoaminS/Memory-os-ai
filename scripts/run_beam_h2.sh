#!/bin/bash
# H2 lexical/semantic parity on BEAM 100K (manifest h2-lexical-parity-v1); see v4/docs/H2_RUN_v3.md.
set -euo pipefail
task_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$task_root"
# 4.2.0 (R1): no default interpreter. The 4.1.0 freeze ran a runtime chained to production; the replay names its
# DEDICATED runtime (scripts/build_r1_runtime.py) explicitly, and it must be outside production (r1_guard).
if [ -z "${MEMORY_EVAL_PYTHON:-}" ]; then
  echo "STOP: MEMORY_EVAL_PYTHON must name the dedicated R1 runtime (scripts/build_r1_runtime.py)" >&2
  exit 2
fi
task_python="$MEMORY_EVAL_PYTHON"
runtime_dir="$(dirname "$(dirname "$task_python")")"
# By construction: the candidate never judges itself. The INDEPENDENT system interpreter runs r1_verify.py (standard
# library only) BEFORE the candidate is executed. It computes the closure of what the runtime can load (runtime tree,
# base installation, non-system libraries) and admits it only if it is exactly a REVIEWED record committed in
# v4/bench/e2e/r1_runtimes/; nothing the runtime carries (its receipt included) is trusted.
verifier=/usr/bin/python3
if [ ! -x "$verifier" ]; then
  echo "STOP: the independent verifier $verifier is missing; the runtime cannot be checked, nothing is run" >&2
  exit 2
fi
guard_home="${HOME:-}"
if [ -z "$guard_home" ]; then guard_home="$(cd ~ && pwd -P)"; fi
/usr/bin/env -i PATH=/usr/bin:/bin HOME="$guard_home" "$verifier" -I -S -B "$task_root/v4/bench/e2e/r1_verify.py" \
  "$runtime_dir" "$task_python" || { echo "STOP: not the dedicated R1 runtime; the interpreter was not started" >&2; exit 2; }
# Nothing inherited may redirect imports or libraries of the SUPERVISOR either.
for name in $(compgen -e); do
  case "$name" in PYTHON*|DYLD_*|LD_*) unset "$name" ;; esac
done
export PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export TOKENIZERS_PARALLELISM=false PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1 PYTHONOPTIMIZE=0
export PYTHONPATH="$task_root/v4/src:$task_root/v4"
# Before the first import: a fresh, private, EMPTY bytecode cache prefix. With it CPython never reads a
# __pycache__ next to a source file, and -B never writes: every module is compiled from its attested
# source. The supervisor verifies this isolation at start and before scoring, and refuses otherwise.
# 4.2.0 (R1): a fixed system location, never an inherited TMPDIR; mktemp -d creates it fresh, 0700, atomically.
pycache="$(mktemp -d /tmp/h2-pycache.XXXXXXXX)"
export PYTHONPYCACHEPREFIX="$pycache"
status=0
nice -n 15 "$task_python" -P -B -m bench.e2e.beam_h2 "$@" || status=$?
rmdir "$pycache" 2>/dev/null || true  # only succeeds when still empty
exit "$status"
