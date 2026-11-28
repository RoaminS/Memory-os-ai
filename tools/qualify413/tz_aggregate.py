"""4.2.0 (D3): verdict of the CI matrix of the 5 time zones, from the reports of the five TZ jobs.

    python -B tools/qualify413/tz_aggregate.py --reports <dir> --output <dir>

``<dir>`` holds one sub-directory per zone job (``report.json`` and ``tz-junit.xml`` of ``linux_cell.py --gates TZ``).
PASS requires: exactly the five zones, once each, all for the same commit and cell; every job report ok, with the TZ
gate ok; each JUnit identical to its recorded SHA-256; the SAME set of test nodes in the five zones, more than zero,
with no failure and no error; the offsets recorded by pytest equal to zoneinfo for that zone at the run date.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

ZONES = ("UTC", "Europe/Paris", "America/New_York", "America/Los_Angeles", "Asia/Tokyo")


def nodes(junit: Path) -> tuple[set, int, int]:
    cases = list(ET.parse(junit).getroot().iter("testcase"))
    names = {f"{c.get('classname')}::{c.get('name')}" for c in cases}
    failures = sum(1 for c in cases if c.find("failure") is not None)
    errors = sum(1 for c in cases if c.find("error") is not None)
    return names, failures, errors


def judge(reports: Path) -> dict:
    problems, zones, node_sets, identity = [], {}, {}, set()
    for folder in sorted(p for p in reports.iterdir() if p.is_dir()):
        try:
            report = json.loads((folder / "report.json").read_text())
        except (OSError, ValueError) as exc:
            problems.append(f"{folder.name}: unreadable report ({type(exc).__name__})")
            continue
        gate = report.get("gates", {}).get("TZ", {})
        zone = gate.get("zone")
        if zone in zones:
            problems.append(f"{folder.name}: zone {zone} reported twice")
        zones[zone] = folder.name
        identity.add((report.get("commit"), report.get("cell")))
        if report.get("ok") is not True or gate.get("ok") is not True:
            problems.append(f"{folder.name}: job report not ok ({report.get('error')})")
        junit = folder / "tz-junit.xml"
        if not junit.is_file() or hashlib.sha256(junit.read_bytes()).hexdigest() != \
                report.get("artifacts", {}).get("tz-junit.xml"):
            problems.append(f"{folder.name}: tz-junit.xml missing or not the one of the report")
            continue
        names, failures, errors = nodes(junit)
        node_sets[zone] = names
        if not names or failures or errors:
            problems.append(f"{zone}: {len(names)} tests, {failures} failures, {errors} errors")
        measured = gate.get("junit") or {}
        props, stamp = measured.get("properties") or {}, measured.get("timestamp")
        try:
            at = datetime.fromisoformat(stamp).replace(tzinfo=None) if stamp else None
            wanted = str(int(ZoneInfo(zone).utcoffset(at).total_seconds() // 60)) if at else None
        except Exception:      # an unknown zone or an absent timestamp is a refusal, never a pass
            wanted = None
        if wanted is None or props.get("tz_env") != zone or props.get("tz_gmtoff_start_min") != wanted \
                or props.get("tz_gmtoff_end_min") != wanted:
            problems.append(f"{zone}: offsets recorded by pytest {props} differ from zoneinfo ({wanted})")
    if sorted(z for z in zones if z is not None) != sorted(ZONES) or None in zones:
        problems.append(f"zones {sorted(map(str, zones))} are not exactly {list(ZONES)}")
    if len(identity) != 1:
        problems.append(f"the jobs are not for one commit and one cell: {sorted(map(str, identity))}")
    sets = list(node_sets.values())
    if sets and any(s != sets[0] for s in sets[1:]):
        problems.append("the five zones did not run the same test nodes")
    return {"ok": not problems, "problems": problems, "zones": {z: zones.get(z) for z in ZONES},
            "tests_per_zone": {z: len(node_sets.get(z, ())) for z in ZONES},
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
