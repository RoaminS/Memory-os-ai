"""4.3.0, W1: the portable test suite on Windows, one file at a time (Point A of the 4.3.0 contract, D22). No value
of gate.

    python -I -B tools/w1/w1_suite.py --python <venv python> --output <dir> [--budget 2700] [--per-file 240]

The method of W0 (``git show d6a576d:tools/w0/w0_suite.py``), unchanged so that its counts compare with the 2576
failing cases of W0 (run 46193813121): one pytest per ``v4/tests/**/test_*.py`` file (recursive: ``s4/`` included),
as the sources of the checkout (PYTHONPATH, as P1), ``-m "not slow"``, each bounded by ``--per-file`` seconds with
its own JUnit. After each file the aggregate is rewritten, so an interrupted job keeps every finished count.

Each file is classified ``passed``, ``failures``, ``collection_error``, ``timeout``, ``no_report``, ``no_tests`` or
``not_run`` (``not_run`` once the global ``--budget`` is spent). Collection errors, failures, errors, skips and
executed tests are counted separately. Never a gate: the exit code is 0 unless the tool itself cannot run.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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
    if counts.get("junit") is not True:          # pytest wrote no report (missing, unreadable): nothing is known
        return "no_report"
    if counts.get("collection_errors") or rc in (2, 3, 4) and not counts.get("tests"):
        return "collection_error"
    if rc == 5 or counts.get("tests") == 0:
        return "no_tests"
    if counts.get("failures") or counts.get("errors") or rc not in (0, None):
        return "failures"
    return "passed"


def summarize(files: dict) -> dict:
    """Totals over the files whose counts are KNOWN (a JUnit was read); the others are listed apart, never counted
    as zero (Codex W0 r2, point 6). ``executed`` excludes skips, collection errors and setup errors."""
    totals = {key: 0 for key in ("tests", "failures", "errors", "collection_errors", "skipped")}
    by_class, unknown = {}, []
    for name, result in files.items():
        by_class[result["class"]] = by_class.get(result["class"], 0) + 1
        if result.get("junit") is not True:
            if result["class"] != "not_run":
                unknown.append(name)
            continue
        for key in totals:
            totals[key] += result.get(key) or 0
    executed = totals["tests"] - totals["skipped"] - totals["collection_errors"] - totals["errors"]
    return {"files": len(files), "by_class": by_class, "counts_known_files": len(files) - len(unknown)
            - by_class.get("not_run", 0), "counts_unknown_files": sorted(unknown), **totals, "executed": executed}


def kill_tree(process) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=30)
    with contextlib.suppress(OSError):
        process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=10)


def write_atomically(path: Path, report: dict) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(part, path)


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
    report = {"format": "memory-os-w1-suite-v1", "gate_value": None, "python": args.python, "files": files,
              "summary": summarize(files)}
    write_atomically(args.output / "suite.json", report)
    for test in sorted(args.tests.rglob("test_*.py")):
        name = test.relative_to(args.tests).as_posix()
        remaining = args.budget - (time.monotonic() - started)
        if remaining <= 0:
            files[name] = {"class": "not_run"}
            continue
        junit = junits / (name.replace("/", "__")[:-3] + ".xml")
        argv_ = [args.python, "-B", "-m", "pytest", "-c", str(ROOT / "pyproject.toml"), "-q", "-p", "no:cacheprovider",
                 "-m", "not slow", f"--junitxml={junit}", str(test)]
        begun, limit = time.monotonic(), min(args.per_file, remaining)
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            # Outputs to FILES (never pipes a descendant could hold); on a timeout the whole tree is killed.
            process = subprocess.Popen(argv_, cwd=ROOT, env=env, stdout=out, stderr=err)
            try:
                rc, timed_out = process.wait(timeout=limit), False
            except subprocess.TimeoutExpired:
                kill_tree(process)
                rc, timed_out = None, True
            out.seek(0)
            err.seek(0)
            tail, err_tail = out.read().decode("utf-8", "replace")[-800:], err.read().decode("utf-8", "replace")[-800:]
        counts = junit_counts(junit)
        files[name] = {"class": classify(rc, timed_out, counts), "rc": rc, **counts, "timeout_seconds": round(limit, 1),
                       "seconds": round(time.monotonic() - begun, 2), "tail": tail, "stderr_tail": err_tail}
        if timed_out:
            files[name]["partial"] = "pytest killed at the timeout: its counts are unknown"
        report["summary"] = summarize(files)
        write_atomically(args.output / "suite.json", report)
    report["summary"] = summarize(files)
    report["elapsed_seconds"] = round(time.monotonic() - started, 1)
    write_atomically(args.output / "suite.json", report)
    print(json.dumps(report["summary"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
