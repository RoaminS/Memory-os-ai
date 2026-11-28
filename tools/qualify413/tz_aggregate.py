"""4.2.0 (D3): verdict of the CI matrix of the 5 time zones, from the reports of the five TZ jobs.

    python -B tools/qualify413/tz_aggregate.py --reports <dir> --output <dir>

``<dir>`` holds one sub-directory per zone job (``report.json`` and ``tz-junit.xml`` of ``linux_cell.py --gates TZ``).
PASS requires: exactly the five zones, once each, all for the same commit and cell; every job report ok, with the TZ
gate ok; each JUnit identical to its recorded SHA-256; the SAME set of test nodes, each with a classname and a name,
in the five zones, more than zero, with no failure and no error; the offsets recorded by pytest equal to zoneinfo for that zone at the run date.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

ZONES = ("UTC", "Europe/Paris", "America/New_York", "America/Los_Angeles", "Asia/Tokyo")


CELLS = ("ubuntu2404-arm64-py311", "ubuntu2404-x86_64-py311")
HEX40, HEX64 = re.compile(r"[0-9a-f]{40}"), re.compile(r"[0-9a-f]{64}")


def read_junit(junit: Path) -> dict:
    """Everything is read from the VERIFIED JUnit itself (never from the JSON copy): test nodes (duplicates
    counted), failures, errors, skipped nodes, the suite timestamp and the tz_* properties written by pytest."""
    root = ET.parse(junit).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    cases = [c for s in suites for c in s.iter("testcase")]
    names = [f"{c.get('classname')}::{c.get('name')}" for c in cases]
    # Codex 4.2.0 r2 (point 7): a node without a real identity (missing or blank classname/name) is never a test.
    anonymous = sum(1 for c in cases if not all(isinstance(c.get(k), str) and c.get(k).strip()
                                                for k in ("classname", "name")))
    props = {p.get("name"): p.get("value") for s in suites for p in s.iter("property")
             if (p.get("name") or "").startswith("tz_")}
    return {"names": names, "anonymous": anonymous, "failures": sum(1 for c in cases if c.find("failure") is not None),
            "errors": sum(1 for c in cases if c.find("error") is not None),
            "skipped": sorted(n for n, c in zip(names, cases, strict=True) if c.find("skipped") is not None),
            "timestamp": suites[0].get("timestamp") if len(suites) == 1 else None, "properties": props}


def expected_offsets(zone: str) -> dict:
    """January and July offsets (minutes) of ``zone`` from zoneinfo, as the TZ gate's probe must find them."""
    from datetime import timezone
    return {str(month): int(datetime(2026, month, 15, 12, tzinfo=timezone.utc).astimezone(ZoneInfo(zone))
                            .utcoffset().total_seconds() // 60) for month in (1, 7)}


def judge(reports: Path) -> dict:
    problems, zones, seen, identity, selections = [], {}, {}, set(), set()
    for folder in sorted(p for p in reports.iterdir() if p.is_dir()):
        try:
            report = json.loads((folder / "report.json").read_text())
        except (OSError, ValueError) as exc:
            problems.append(f"{folder.name}: unreadable report ({type(exc).__name__})")
            continue
        gate = report.get("gates", {}).get("TZ", {})
        zone = gate.get("zone")
        if zone not in ZONES:
            problems.append(f"{folder.name}: zone {zone!r} is not one of {list(ZONES)}")
            continue
        if zone in zones:
            problems.append(f"{folder.name}: zone {zone} reported twice")
            continue
        zones[zone] = folder.name
        commit, cell = report.get("commit"), report.get("cell")
        if not (isinstance(commit, str) and HEX40.fullmatch(commit)) or cell not in CELLS:
            problems.append(f"{zone}: invalid identity (commit {commit!r}, cell {cell!r})")
        identity.add((commit, cell))
        if report.get("ok") is not True or gate.get("ok") is not True:
            problems.append(f"{zone}: job report not ok ({report.get('error')})")
        selection = gate.get("selection_sha256")
        if not (isinstance(selection, str) and HEX64.fullmatch(selection)):
            problems.append(f"{zone}: no attested selection")
        selections.add(selection)
        junit = folder / "tz-junit.xml"
        try:
            raw = junit.read_bytes()
        except OSError:
            problems.append(f"{zone}: tz-junit.xml missing")
            continue
        if hashlib.sha256(raw).hexdigest() != report.get("artifacts", {}).get("tz-junit.xml"):
            problems.append(f"{zone}: tz-junit.xml is not the one of the report")
            continue
        try:
            measured = read_junit(junit)
        except ET.ParseError:
            problems.append(f"{zone}: tz-junit.xml unreadable")
            continue
        names = measured["names"]
        if not names or len(set(names)) != len(names) or measured["failures"] or measured["errors"]:
            problems.append(f"{zone}: {len(names)} tests ({len(names) - len(set(names))} duplicated), "
                            f"{measured['failures']} failures, {measured['errors']} errors")
        if measured["anonymous"]:
            problems.append(f"{zone}: {measured['anonymous']} test nodes without a classname or a name")
        seen[zone] = (frozenset(names), tuple(measured["skipped"]))
        props, stamp = measured["properties"], measured["timestamp"]
        try:
            at = datetime.fromisoformat(stamp).replace(tzinfo=None)
            wanted = str(int(ZoneInfo(zone).utcoffset(at).total_seconds() // 60))
        except (TypeError, ValueError):   # no or malformed timestamp: a refusal, never a pass
            wanted = None
        if wanted is None or props.get("tz_env") != zone or props.get("tz_gmtoff_start_min") != wanted \
                or props.get("tz_gmtoff_end_min") != wanted:
            problems.append(f"{zone}: offsets recorded by pytest {props} differ from zoneinfo ({wanted})")
        if (gate.get("junit") or {}).get("properties") != props or (gate.get("junit") or {}).get("timestamp") != stamp:
            problems.append(f"{zone}: the report's copy of the JUnit properties differs from the JUnit itself")
        probe = gate.get("probe") or {}
        if probe.get("tz") != zone or {k: probe.get(k) for k in ("1", "7")} != expected_offsets(zone) \
                or str(probe.get("now")) != props.get("tz_gmtoff_start_min"):
            problems.append(f"{zone}: probe {probe} does not prove the zone")
    if sorted(zones) != sorted(ZONES):
        problems.append(f"zones {sorted(zones)} are not exactly {list(ZONES)}")
    if len(identity) != 1:
        problems.append(f"the jobs are not for one commit and one cell: {sorted(map(str, identity))}")
    if len(selections) != 1:
        problems.append("the zones did not run one attested selection")
    runs = list(seen.values())
    if runs and any(r[0] != runs[0][0] for r in runs[1:]):
        problems.append("the five zones did not run the same test nodes")
    if runs and any(r[1] != runs[0][1] for r in runs[1:]):
        problems.append("the five zones did not skip the same test nodes")
    return {"ok": not problems, "problems": problems, "zones": {z: zones.get(z) for z in ZONES},
            "tests_per_zone": {z: len(seen[z][0]) if z in seen else 0 for z in ZONES},
            "commit_cell": sorted(map(list, identity))}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    verdict = judge(args.reports)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "tz-matrix.json").write_text(json.dumps(verdict, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: verdict[k] for k in ("ok", "tests_per_zone", "problems")}, indent=1))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
