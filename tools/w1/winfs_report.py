"""4.3.0, W1: verdict of the ``_winfs`` tests (``v4/tests/test_winfs_430.py``) from their JUnit file.

    python -I -B tools/w1/winfs_report.py --junit <file.xml> --output <report.json> [--platform windows|posix]

On Windows every ``test_windows_*`` and ``test_guard_*`` case must pass; a ``test_windows_*`` case may be skipped only
with a reason that starts with ``declared:`` (a reparse point that the runner cannot create), and it is listed. No
failure, no error, at least one Windows case passed. On POSIX the same holds for ``test_posix_*`` and ``test_guard_*``.
Exit code 0 when the verdict is ``ok``, 1 otherwise (the workflow shows it; it is still no gate of the release).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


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


def verdict(found: list[dict], platform: str) -> dict:
    own = "test_windows_" if platform == "windows" else "test_posix_"
    mine = [c for c in found if c["name"].startswith((own, "test_guard_"))]
    problems = [f"{c['name']}: {c['outcome']}" for c in found if c["outcome"] in ("failure", "error")]
    declared = []
    for case in mine:
        if case["outcome"] == "skipped":
            reason = case["reason"].split("Skipped: ", 1)[-1]
            if case["name"].startswith(own) and reason.startswith("declared:"):
                declared.append({"name": case["name"], "reason": reason})
            else:
                problems.append(f"{case['name']}: skipped without a declared reason ({reason})")
    passed = [c["name"] for c in mine if c["outcome"] == "passed"]
    if not any(name.startswith(own) for name in passed):
        problems.append(f"no {own}* case passed")
    return {"format": "memory-os-w1-winfs-v1", "platform": platform, "cases": len(found), "passed": len(passed),
            "declared_skips": declared, "problems": problems, "verdict": "ok" if not problems else "refused"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--platform", choices=("windows", "posix"), default="windows")
    args = parser.parse_args(argv)
    report = verdict(cases(args.junit), args.platform)
    args.output.write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0 if report["verdict"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
