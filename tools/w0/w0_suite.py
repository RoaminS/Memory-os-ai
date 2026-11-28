"""4.2.0, W0: costing of the portable test suite on Windows (D10). No value of gate.

    python -I -B tools/w0/w0_suite.py --python <venv python> --output <dir> [--budget 2700] [--per-file 240]

One pytest per ``v4/tests/test_*.py`` file, as the sources of the checkout (PYTHONPATH, as P1), each bounded by
``--per-file`` seconds with its own JUnit. After each file the aggregate is rewritten, so an interrupted job keeps
every finished count.

Each file is classified ``passed``, ``failures``, ``collection_error``, ``timeout``, ``no_tests`` or ``not_run``
(``not_run`` once the global ``--budget`` is spent). Collection errors, failures, errors, skips and executed tests
are counted separately. Never a gate: the exit code is 0 unless the tool itself cannot run.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
VARIABLES = {"MEMORY_TEST_HASH_V3": "1", "MEMORY_V4_EMBED_MODEL": "hash", "OMP_NUM_THREADS": "1",
             "PYTHONDONTWRITEBYTECODE": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONUTF8": "1"}


def junit_counts(path: Path) -> dict:
    """tests / failures / errors / skipped, and collection errors (a ``testcase`` without a test name, or an
    ``error`` whose message says collection) from one JUnit file."""
    if not path.is_file():
        return {"junit": False}
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return {"junit": "unreadable"}
    cases = list(root.iter("testcase"))
    collection = sum(1 for c in cases if c.find("error") is not None
                     and "collect" in ((c.find("error").get("message") or "") + (c.get("name") or "")).lower())
    errors = sum(1 for c in cases if c.find("error") is not None)
    return {"junit": True, "tests": len(cases), "failures": sum(1 for c in cases if c.find("failure") is not None),
            "errors": errors - collection, "collection_errors": collection,
            "skipped": sum(1 for c in cases if c.find("skipped") is not None)}


def classify(rc, timed_out: bool, counts: dict) -> str:
    if timed_out:
        return "timeout"
    if counts.get("collection_errors") or rc in (2, 3, 4) and not counts.get("tests"):
        return "collection_error"
    if rc == 5 or counts.get("tests") == 0:
        return "no_tests"
    if counts.get("failures") or counts.get("errors") or rc not in (0, None):
        return "failures"
    return "passed"


def summarize(files: dict) -> dict:
    totals = {key: 0 for key in ("tests", "failures", "errors", "collection_errors", "skipped")}
    by_class = {}
    for result in files.values():
        by_class[result["class"]] = by_class.get(result["class"], 0) + 1
        for key in totals:
            totals[key] += result.get(key) or 0
    executed = totals["tests"] - totals["skipped"] - totals["collection_errors"]
    return {"files": len(files), "by_class": by_class, **totals, "executed": executed}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--python", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget", type=float, default=2700.0)
    parser.add_argument("--per-file", type=float, default=240.0)
    parser.add_argument("--tests", type=Path, default=ROOT / "v4/tests")
    args = parser.parse_args(argv)
    junits = args.output / "junit"
    junits.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **VARIABLES,
           "PYTHONPATH": os.pathsep.join(str(ROOT / p) for p in ("v4/src", "v4"))}
    files, started = {}, time.monotonic()
    report = {"format": "memory-os-w0-suite-v1", "gate_value": None, "python": args.python, "files": files}
    for test in sorted(args.tests.glob("test_*.py")):
        name = test.name
        if time.monotonic() - started > args.budget:
            files[name] = {"class": "not_run"}
            continue
        junit = junits / f"{test.stem}.xml"
        argv_ = [args.python, "-B", "-m", "pytest", "-c", str(ROOT / "pyproject.toml"), "-q", "-p", "no:cacheprovider",
                 "-m", "not slow", f"--junitxml={junit}", str(test)]
        begun = time.monotonic()
        try:
            done = subprocess.run(argv_, cwd=ROOT, env=env, capture_output=True, timeout=args.per_file)
            rc, timed_out, tail = done.returncode, False, done.stdout.decode("utf-8", "replace")[-800:]
        except subprocess.TimeoutExpired as exc:
            rc, timed_out = None, True
            tail = (exc.stdout or b"").decode("utf-8", "replace")[-800:]
        counts = junit_counts(junit)
        files[name] = {"class": classify(rc, timed_out, counts), "rc": rc, **counts,
                       "seconds": round(time.monotonic() - begun, 2), "tail": tail}
        report["summary"] = summarize(files)
        (args.output / "suite.json").write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    report["summary"] = summarize(files)
    report["elapsed_seconds"] = round(time.monotonic() - started, 1)
    (args.output / "suite.json").write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps(report["summary"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
