#!/usr/bin/env python3
"""4.5.0, Lot 7: the Homebrew formula of ONE release, from the template, the qualified wheel and the lexical lock.

    python3 scripts/render_homebrew_formula_450.py --wheel dist/memory_os_ai-X.Y.Z-py3-none-any.whl --output memory-os-ai.rb

Standard library only, offline, run at the Release, once the wheel is the published one. The version is the wheel's (its
name and its metadata must agree, and be the version of this checkout); the URL is the asset of the GitHub Release
``vX.Y.Z``; the SHA-256 is the one of the file given. The 36 resources come from the frozen manifest of the cell
macos-arm64-py311 (``qualified_runtime_manifest_lexical_macos-arm64-py311_v1.json``): for each package, the wheel ``pip``
would choose on that cell, with its URL, SHA-256 and the version of the constraints file. The output is created, never
overwritten. No tap is created and nothing is published here: ``docs/INSTALLERS.md``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "distribution/homebrew/memory-os-ai.rb.in"
RESOURCES = ROOT / "v4/src/memory_os_v4/resources"
MANIFEST = RESOURCES / "qualified_runtime_manifest_lexical_macos-arm64-py311_v1.json"
CONSTRAINTS = RESOURCES / "qualified_runtime_constraints_lexical_v1.txt"
CELL = "macos-arm64-py311"
RELEASE_URL = "https://github.com/RoaminS/Memory-os-ai/releases/download/v{version}/{name}"
WHEEL = re.compile(r"memory_os_ai-([0-9]+\.[0-9]+\.[0-9]+)-py3-none-any\.whl")


class Refused(Exception):
    pass


def rank(filename: str):
    """The preference of ``pip`` on CPython 3.11, macOS arm64 (smaller first); None: not for this cell."""
    python, abi, platform = filename.removesuffix(".whl").rsplit("-", 3)[1:]
    mac = re.fullmatch(r"macosx_([0-9]+)_[0-9]+_(arm64|universal2)", platform)
    if not (mac or platform == "any"):
        return None
    place = 2 if not mac else int(mac[2] == "universal2")
    pythons = python.split(".")
    if "cp311" in pythons and abi == "cp311":
        return (0, 0, place)
    stable = [int(tag[3:]) for tag in pythons if re.fullmatch(r"cp3[0-9]+", tag) and int(tag[3:]) <= 11]
    if abi == "abi3" and stable:
        return (1, -max(stable), place)
    return (2, 0, place) if "py3" in pythons and abi == "none" else None


def resources(manifest: dict, constraints: str) -> list:
    """[(name, url, sha256)] in the order of the lock; every package of the constraints exactly once."""
    if (manifest.get("cell_id"), manifest.get("profile"), manifest.get("lock_state")) != (CELL, "lexical", "frozen"):
        raise Refused("not the frozen lexical manifest of " + CELL)
    if manifest.get("constraints_sha256") != hashlib.sha256(constraints.encode()).hexdigest():
        raise Refused("the manifest does not describe these constraints")
    pinned = dict(line.split("==") for line in constraints.splitlines() if line and not line.startswith("#"))
    out = []
    for artifact in manifest["artifacts"]:
        if pinned.pop(artifact["name"], None) != artifact["version"]:
            raise Refused(f"{artifact['name']}: not at the version of the constraints")
        ranked = sorted((rank(w["filename"]), w["url"], w["sha256"]) for w in artifact["wheels"]
                        if rank(w["filename"]) is not None)
        if not ranked:
            raise Refused(f"{artifact['name']}: no wheel for {CELL}")
        _, url, digest = ranked[0]
        if not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[0-9a-f/]+/[A-Za-z0-9_.+-]+\.whl", url) \
                or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise Refused(f"{artifact['name']}: unexpected URL or digest")
        out.append((artifact["name"], url, digest))
    if pinned:
        raise Refused("no artifact for: " + ", ".join(sorted(pinned)))
    return out


def wheel_version(wheel: Path) -> str:
    match = WHEEL.fullmatch(wheel.name)
    if not match:
        raise Refused("expected memory_os_ai-X.Y.Z-py3-none-any.whl")
    with zipfile.ZipFile(wheel) as archive:
        metadata = archive.read(f"memory_os_ai-{match[1]}.dist-info/METADATA").decode("utf-8")
    if f"\nVersion: {match[1]}\n" not in metadata:
        raise Refused("the wheel's metadata names another version than its file")
    return match[1]


def render(template: str, *, version: str, digest: str, pinned: list) -> str:
    blocks = "".join(f'  resource "{name}" do\n    url "{url}", using: :nounzip\n    sha256 "{sha}"\n  end\n\n'
                     for name, url, sha in pinned)
    name = f"memory_os_ai-{version}-py3-none-any.whl"
    values = {"@URL@": RELEASE_URL.format(version=version, name=name), "@VERSION@": version, "@SHA256@": digest,
              "@RESOURCES@\n": blocks}
    for mark, value in values.items():
        if template.count(mark) != 1:
            raise Refused(f"the template must hold {mark.strip()} once")
        template = template.replace(mark, value)
    if re.search(r"@[A-Z0-9]+@", template):
        raise Refused("a mark of the template was not filled")
    return template


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        version = wheel_version(args.wheel)
        checkout = re.search(r'(?m)^version = "([^"]+)"$', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        if checkout is None or checkout[1] != version:
            raise Refused(f"the wheel is {version}, this checkout is {checkout and checkout[1]}: its lock may differ")
        pinned = resources(json.loads(MANIFEST.read_text(encoding="utf-8")), CONSTRAINTS.read_text(encoding="utf-8"))
        text = render(TEMPLATE.read_text(encoding="utf-8"), version=version,
                      digest=hashlib.sha256(args.wheel.read_bytes()).hexdigest(), pinned=pinned)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(text)
    except (Refused, OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "version": version, "resources": len(pinned), "output": str(args.output)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
