"""4.5.0, Lot 7: verdict of the native tests of the Windows logon task, from their JUnit file.

    python -I -B tools/w1/task_report.py --junit <file.xml> --output <report.json> --pytest-rc <rc> --tests <module.py>

Three counts, never mixed: ``passed``, ``failed`` and ``not_played`` (a test that needs an interactive session, on a machine
where a trivial task of that kind was MEASURED not to run; its reason starts with ``NOT PLAYED: ``). Any other skip, a case
missing, unexpected or run twice is a failure.

Exit code: 0 ``ok``, every case of the module passed; 1 ``refused``; 3 ``incomplete``, nothing failed but at least one case was
not played: the run is NOT green, and says which proof is missing.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

NOT_PLAYED = "NOT PLAYED: "
EXIT = {"ok": 0, "refused": 1, "incomplete": 3}


def _winfs_report():
    spec = importlib.util.spec_from_file_location("winfs_report", Path(__file__).with_name("winfs_report.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verdict(found: list, expected: list, pytest_rc) -> dict:
    """``found``: ``winfs_report.cases``; ``expected``: ``winfs_report.inventory``."""
    names = [case["name"] for case in found]
    report = {"format": "memory-os-l7-task-v1", "pytest_rc": pytest_rc, "expected": len(expected), "passed": [],
              "failed": [], "not_played": {}, "problems": []}
    for case in found:
        reason = case["reason"].split("Skipped: ", 1)[-1]
        if case["outcome"] == "passed":
            report["passed"].append(case["name"])
        elif case["outcome"] == "skipped" and reason.startswith(NOT_PLAYED) and len(reason) > len(NOT_PLAYED):
            report["not_played"][case["name"]] = reason[len(NOT_PLAYED):]
        else:
            report["failed"].append(case["name"])
    report["problems"] += [f"{name}: expected, not run" for name in sorted(set(expected) - set(names))]
    report["problems"] += [f"{name}: run, not in the module" for name in sorted(set(names) - set(expected))]
    report["problems"] += [f"{name}: run more than once" for name in sorted({n for n in names if names.count(n) > 1})]
    if pytest_rc != 0 and not report["failed"]:
        report["problems"].append(f"pytest returned {pytest_rc!r}, not 0")
    bad = report["failed"] or report["problems"] or not report["passed"]
    report["verdict"] = "refused" if bad else "incomplete" if report["not_played"] else "ok"
    return report


def summary(report: dict) -> str:
    lines = [f"Logon task: {report['verdict'].upper()}: {len(report['passed'])} passed, {len(report['failed'])} failed, "
             f"{len(report['not_played'])} NOT PLAYED, of {report['expected']}"]
    lines += [f"- failed: {name}" for name in report["failed"]]
    lines += [f"- not played: {name}: {reason}" for name, reason in report["not_played"].items()]
    lines += [f"- problem: {problem}" for problem in report["problems"]]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pytest-rc", type=int, required=True)
    parser.add_argument("--tests", type=Path, required=True)
    args = parser.parse_args(argv)
    tools = _winfs_report()
    found = tools.cases(args.junit) if args.junit.is_file() else []
    report = verdict(found, tools.inventory(args.tests, "windows"), args.pytest_rc)
    args.output.write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    text = summary(report)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
