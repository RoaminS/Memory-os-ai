"""4.3.0, W1: verdict of the ``_winfs`` tests (``v4/tests/test_winfs_430.py``) from their JUnit file.

    python -I -B tools/w1/winfs_report.py --junit <file.xml> --output <report.json> --pytest-rc <rc>
        [--platform windows|posix] [--tests v4/tests/test_winfs_430.py | --case <JUnit name> ...]

The verdict is ``ok`` only when ALL of these hold (Codex 4.3.0 W1 r1, non-blocking point 1):

- pytest returned 0 (``--pytest-rc``; a missing or non-integer value is a refusal);
- the JUnit cases are EXACTLY the expected inventory, read from the test module itself (its top-level ``test_*``
  functions, minus those of the other system, which the module removes): none missing, none unexpected, none twice;
- no failure, no error; a skip only for a case of this system (``test_windows_*`` on Windows) whose reason starts
  with ``declared:`` (listed in the report); every other case passed.

``--no-skip`` (4.3.0, W5 r2, Codex W5 r1): no skip at all is accepted, not even a declared one (the W5 step).

``--case`` (4.3.0, W2, Codex r1): the expected inventory is instead EXACTLY the JUnit names given (repeated option;
parametrized names included, ``test_x[param]``), for a selection of a portable module run by node ids; then no skip
at all is accepted, and every named case must have passed.

Exit code 0 when the verdict is ``ok``, 1 otherwise (the workflow shows it; it is still no gate of the release).
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

TESTS = Path(__file__).resolve().parents[2] / "v4/tests/test_winfs_430.py"


def cases(junit: Path) -> list[dict]:
    out = []
    for case in ET.parse(junit).getroot().iter("testcase"):
        name = case.get("name") or ""
        outcome, reason = "passed", ""
        for tag in ("failure", "error", "skipped"):
            element = case.find(tag)
            if element is not None:
                outcome, reason = tag, element.get("message") or ""
                break
        out.append({"name": name, "outcome": outcome, "reason": reason})
    return out


def inventory(tests: Path, platform: str) -> list[str]:
    """The top-level ``test_*`` functions of the module that run on ``platform``."""
    other = "test_posix_" if platform == "windows" else "test_windows_"
    tree = ast.parse(tests.read_text(encoding="utf-8"), filename=str(tests))
    return sorted(node.name for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name.startswith("test_") and not node.name.startswith(other))


def verdict(found: list[dict], platform: str, expected: list[str], pytest_rc, *, named: bool = False,
            no_skip: bool = False) -> dict:
    own = "test_windows_" if platform == "windows" else "test_posix_"
    problems = []
    if pytest_rc != 0:
        problems.append(f"pytest returned {pytest_rc!r}, not 0")
    names = [c["name"] for c in found]
    missing = sorted(set(expected) - set(names))
    unexpected = sorted(set(names) - set(expected))
    twice = sorted({n for n in names if names.count(n) > 1})
    problems += [f"{n}: expected, not run" for n in missing]
    problems += [f"{n}: run, not in the inventory" for n in unexpected]
    problems += [f"{n}: run more than once" for n in twice]
    declared = []
    for case in found:
        if case["outcome"] in ("failure", "error"):
            problems.append(f"{case['name']}: {case['outcome']}")
        elif case["outcome"] == "skipped":
            reason = case["reason"].split("Skipped: ", 1)[-1]
            if not named and not no_skip and case["name"].startswith(own) and reason.startswith("declared:"):
                declared.append({"name": case["name"], "reason": reason})
            else:
                problems.append(f"{case['name']}: skipped without a declared reason ({reason})")
    passed = [c["name"] for c in found if c["outcome"] == "passed"]
    if named:
        if not expected or sorted(passed) != sorted(expected):
            problems.append("not every named case passed")
    elif not any(name.startswith(own) for name in passed):
        problems.append(f"no {own}* case passed")
    return {"format": "memory-os-w1-winfs-v2", "platform": platform, "pytest_rc": pytest_rc,
            "expected": len(expected), "cases": len(found), "passed": len(passed), "declared_skips": declared,
            "missing": missing, "unexpected": unexpected, "problems": problems,
            "inventory": "named cases" if named else "module", "skips": "none accepted" if (named or no_skip) else "declared",
            "verdict": "ok" if not problems else "refused"}


def _rc(text: str):
    try:
        return int(text)
    except (TypeError, ValueError):
        return text


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pytest-rc", required=True)
    parser.add_argument("--platform", choices=("windows", "posix"), default="windows")
    parser.add_argument("--no-skip", action="store_true", help="refuse every skip, even a declared one")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--tests", type=Path, default=TESTS)
    selection.add_argument("--case", action="append", dest="cases", help="an exact expected JUnit case name (repeat)")
    args = parser.parse_args(argv)
    expected = sorted(args.cases) if args.cases else inventory(args.tests, args.platform)
    report = verdict(cases(args.junit), args.platform, expected, _rc(args.pytest_rc), named=bool(args.cases),
                     no_skip=args.no_skip)
    args.output.write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0 if report["verdict"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
