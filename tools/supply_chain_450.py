"""4.5.0, Lot 4: the locked dependencies, audited and inventoried in CI (job ``dependencies`` of ``ci.yml``). Stdlib only;
``pip-audit`` and ``cyclonedx-py`` are the tools of the job, never dependencies of the product.

    python tools/supply_chain_450.py audit [--pip-audit PATH]
    python tools/supply_chain_450.py sbom --output DIR [--cyclonedx PATH]

``audit``: every lock of ``v4/src/memory_os_v4/resources`` through ``pip-audit`` (it asks PyPI: a signal of today, not a proof).
Refused: an advisory that ``tools/pip_audit_exceptions.json`` does not name for THIS package and THIS version, an exception
past its date, a package the tool did not look at, an answer that is not the lock. Only said: an exception that no advisory
uses any more.

``sbom``: one CycloneDX 1.6 file per lock, then compared with the lock: exactly its packages and versions, each with its
PyPI identifier. The files are reproducible (no date, no serial number): their SHA-256 is printed, and a release can make them
again from its own source."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / "v4/src/memory_os_v4/resources"
EXCEPTIONS = ROOT / "tools/pip_audit_exceptions.json"
FORMAT = "memory-os-pip-audit-exceptions-v1"
VERDICTS = ("not-reached", "mitigated")
PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9][A-Za-z0-9.+!_-]*)")


class Refused(Exception):
    """The job fails; the message says why."""


def normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locks() -> list[Path]:
    found = sorted(RESOURCES.glob("qualified_runtime_constraints*.txt"))
    if not found:
        raise Refused("no lock found")
    return found


def pins(lock: Path) -> dict[str, str]:
    """{normalized name: version}; every line is a comment or one exact pin."""
    out: dict[str, str] = {}
    for line in lock.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        match = PIN.fullmatch(line.strip())
        if match is None or normal(match[1]) in out:
            raise Refused(f"{lock.name}: not one exact pin: {line!r}")
        out[normal(match[1])] = match[2]
    return out


def load_exceptions(path: Path = EXCEPTIONS) -> dict[tuple[str, str, str], date]:
    """{(package, version, advisory): last day}."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise Refused(f"{path.name}: unknown format")
    out = {}
    for entry in data["exceptions"]:
        if set(entry) != {"package", "version", "advisories", "verdict", "reason", "decided", "expires"}:
            raise Refused(f"{path.name}: unexpected keys for {entry.get('package')}")
        if entry["verdict"] not in VERDICTS or len(entry["reason"]) < 40 or not entry["advisories"]:
            raise Refused(f"{path.name}: {entry['package']}: a verdict, a written reason and advisories are needed")
        decided, expires = date.fromisoformat(entry["decided"]), date.fromisoformat(entry["expires"])
        if not 0 < (expires - decided).days <= 120:
            raise Refused(f"{path.name}: {entry['package']}: an exception lasts at most 120 days")
        for advisory in entry["advisories"]:
            key = (normal(entry["package"]), entry["version"], advisory)
            if key in out:
                raise Refused(f"{path.name}: named twice: {key}")
            out[key] = expires
    return out


def judge(lock: Path, answer: dict, exceptions: dict, today: date) -> tuple[list[str], set]:
    """(the problems, the exceptions used) of what ``pip-audit`` answered for ``lock``."""
    expected = pins(lock)
    problems, used, seen = [], set(), {}
    for package in answer["dependencies"]:
        name = normal(package["name"])
        if "version" not in package:
            problems.append(f"{lock.name}: {name} was not audited ({package.get('skip_reason', 'no reason given')})")
            continue
        seen[name] = package["version"]
        for advisory in package["vulns"]:
            names = {advisory["id"], *advisory.get("aliases", ())}
            known = [(name, package["version"], each) for each in names if (name, package["version"], each) in exceptions]
            if not known:
                problems.append(f"{lock.name}: {name} {package['version']}: {sorted(names)} (fixed in {advisory['fix_versions'] or 'no version'})")
            elif max(exceptions[key] for key in known) < today:
                problems.append(f"{lock.name}: {name} {package['version']}: the exception of {sorted(names)} ended on {exceptions[known[0]]}")
            used.update(known)
    if seen != expected:
        problems.append(f"{lock.name}: the answer is not the lock: {sorted(set(seen.items()) ^ set(expected.items()))}")
    return problems, used


def audit(tool: str, today: date) -> None:
    exceptions = load_exceptions()
    problems, used = [], set()
    for lock in locks():
        done = subprocess.run([tool, "-r", str(lock), "--no-deps", "--disable-pip", "--progress-spinner", "off", "-f", "json"],
                              capture_output=True, text=True, timeout=600)
        try:
            answer = json.loads(done.stdout)
        except ValueError:
            raise Refused(f"{lock.name}: pip-audit gave no answer (code {done.returncode}): {done.stderr[-800:]}") from None
        found, names = judge(lock, answer, exceptions, today)
        problems += found
        used |= names
        print(f"{lock.name}: {len(pins(lock))} packages, {len(names)} accepted advisories, {len(found)} problems")
    for key in sorted(set(exceptions) - used):
        print("no longer reported, the exception can go:", *key)
    if problems:
        raise Refused("\n".join(problems))


def compare(lock: Path, bom: dict) -> None:
    if bom.get("bomFormat") != "CycloneDX" or bom.get("specVersion") != "1.6":
        raise Refused(f"{lock.name}: not a CycloneDX 1.6 file")
    expected, found = pins(lock), []
    for component in bom.get("components", ()):
        name, version = normal(component["name"]), component["version"]
        if component.get("purl", "").split("?")[0].lower() != f"pkg:pypi/{name}@{version}".lower():
            raise Refused(f"{lock.name}: {name}: unexpected identifier {component.get('purl')!r}")
        found.append((name, version))
    if sorted(found) != sorted(expected.items()):
        raise Refused(f"{lock.name}: the SBOM is not the lock: {sorted(set(found) ^ set(expected.items())) or 'a package twice'}")


def sbom(tool: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    for lock in locks():
        target = output / f"{lock.stem}.cdx.json"
        done = subprocess.run([tool, "requirements", "--output-reproducible", "--sv", "1.6", "--of", "JSON", "-o", str(target),
                               str(lock)], capture_output=True, text=True, timeout=300)
        if done.returncode:
            raise Refused(f"{lock.name}: cyclonedx-py failed ({done.returncode}): {done.stderr[-800:]}")
        compare(lock, json.loads(target.read_text(encoding="utf-8")))
        print(f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {target.name}  {len(pins(lock))} packages, as locked")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("audit")
    one.add_argument("--pip-audit", default="pip-audit")
    two = commands.add_parser("sbom")
    two.add_argument("--cyclonedx", default="cyclonedx-py")
    two.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "audit":
            audit(args.pip_audit, datetime.now(timezone.utc).date())
        else:
            sbom(args.cyclonedx, args.output)
    except Refused as exc:
        print(f"REFUSED\n{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
