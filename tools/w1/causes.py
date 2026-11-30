"""4.3.0, W1: the failing cases of a Windows suite run (``w1_suite.py`` / ``w0_suite.py`` output), classified by cause
and compared file by file with W0 (Point A, D22). Read-only on its inputs; no value of gate.

    python -I -B tools/w1/causes.py --w0 <W0 suite dir> --w1 <W1 suite dir> --output <comparison.json>

A suite directory holds ``suite.json`` and ``junit/*.xml``. A failing case is a ``testcase`` with a ``failure`` or an
``error`` (the collection error of a file is one case, as in W0). Its cause is the FIRST rule of ``RULES`` whose
pattern matches the message and the text of that element; ``other`` otherwise. The rules reproduce the W0
classification (``dev420/ci-d6a576d/w0-causes.txt``) where its classes are explicit; the same rules are applied to
both runs, so the comparison never mixes two classifiers (the W0 recount is printed next to the W0 figures).
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

# (cause, lot of the 4.3.0 contract, pattern), first match wins.
RULES = (
    ("env_semantic", "environment (semantic profile without faiss, deselected in P1)",
     r"semantic retrieval profile needs|No module named '(faiss|sentence_transformers|torch|transformers)'"),
    ("env_tooling", "environment (setuptools, pwd: qualification tooling)", r"No module named '(setuptools|pwd)'"),
    ("w1_getuid", "W1", r"has no attribute '(getuid|geteuid)'"),
    ("w1_nofollow", "W1", r"has no attribute 'O_(NOFOLLOW|NONBLOCK)'"),
    ("w1_fcntl", "W1", r"No module named 'fcntl'"),
    ("w1_posix_other", "W1", r"has no attribute '(statvfs|mkfifo|openpty|killpg|getpgid|SIGKILL)'"),
    ("w1_descriptors", "W1/W2", r"Bad file descriptor|PermissionError|WinError (5|32)\b"),
    ("w1_file_busy", "W1/W2 (E3)", r"file_busy"),
    ("w1_volume", "W1 (D11)", r"unsupported_volume"),
    ("tz_tzset", "W7 (D17, tests)", r"has no attribute 'tzset'"),
    ("w4_quickstart_journal", "W4", r"Unguarded write refused"),
    ("w4w5_service_definition", "W4/W5", r"service definition cannot be written|holds whitespace or a quoting"),
    ("w3_cell", "W3", r"No retained platform cell|qualified_runtime_manifest|cell_not_retained|cell_lock_missing"),
    ("w5_clients", "W5", r"no established user-level config path"),
    ("re_sub_paths", "W7 (tests and code)", r"bad escape"),
    ("guard_readonly_windows", "voluntary guard (W2, D10)",
     r"not qualified on Windows|readonly_open_unqualified_platform"),
)


def classify(text: str) -> str:
    return next((cause for cause, _, pattern in RULES if re.search(pattern, text)), "other")


def failing_cases(suite: Path):
    """(file, test name, cause) of every failing case of a suite directory."""
    for junit in sorted((suite / "junit").glob("*.xml")):
        name = junit.stem.replace("__", "/") + ".py"
        for case in ET.parse(junit).getroot().iter("testcase"):
            for tag in ("failure", "error"):
                element = case.find(tag)
                if element is not None:
                    text = (element.get("message") or "") + "\n" + (element.text or "")
                    yield name, case.get("name") or "", classify(text)
                    break


def summarize(suite: Path) -> dict:
    report = json.loads((suite / "suite.json").read_text(encoding="utf-8"))
    by_cause, files_by_cause = collections.Counter(), collections.defaultdict(set)
    per_file = {name: {key: data.get(key) for key in ("class", "tests", "failures", "errors", "collection_errors",
                                                      "skipped", "junit")}
                for name, data in report["files"].items()}
    for name, _, cause in failing_cases(suite):
        by_cause[cause] += 1
        files_by_cause[cause].add(name)
        per_file.setdefault(name, {}).setdefault("causes", collections.Counter())[cause] += 1
    for data in per_file.values():
        data["causes"] = dict(data.get("causes") or {})
    return {"summary": report["summary"], "failing_cases": sum(by_cause.values()),
            "by_cause": {cause: {"cases": count, "files": len(files_by_cause[cause])}
                         for cause, count in by_cause.most_common()},
            "files": per_file}


def compare(w0: Path, w1: Path) -> dict:
    before, after = summarize(w0), summarize(w1)
    lots = {cause: lot for cause, lot, _ in RULES} | {"other": "to sort in W1-W7 (assertions, miscellaneous)"}
    causes = sorted(set(before["by_cause"]) | set(after["by_cause"]),
                    key=lambda c: -(before["by_cause"].get(c, {}).get("cases", 0)))
    table = [{"cause": c, "lot": lots[c], "w0": before["by_cause"].get(c, {}).get("cases", 0),
              "w1": after["by_cause"].get(c, {}).get("cases", 0)} for c in causes]
    files = sorted(set(before["files"]) | set(after["files"]))
    return {"format": "memory-os-w1-causes-v1", "w0": {k: before[k] for k in ("summary", "failing_cases")},
            "w1": {k: after[k] for k in ("summary", "failing_cases")}, "causes": table,
            "files": {name: {"w0": before["files"].get(name), "w1": after["files"].get(name)} for name in files}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--w0", type=Path, required=True)
    parser.add_argument("--w1", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = compare(args.w0, args.w1)
    args.output.write_text(json.dumps(result, indent=1, sort_keys=True), encoding="utf-8")
    for row in result["causes"]:
        print(f"{row['w0']:6d} {row['w1']:6d}  {row['cause']}  ({row['lot']})")
    print(f"{result['w0']['failing_cases']:6d} {result['w1']['failing_cases']:6d}  total")
    return 0


if __name__ == "__main__":
    sys.exit(main())
