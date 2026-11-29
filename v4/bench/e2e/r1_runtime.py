"""4.2.0, replay R1 (contract §3 Lot 3 point 4): the DEDICATED runtime of R1, built OFFLINE from the hashed semantic
lock of the qualified cell (macOS arm64, CPython 3.11) and its local wheelhouse, never from a production runtime.

- The pylock must be the frozen one (``PYLOCK_SHA256``: ``pylock.semantic-macos-arm64-py311.toml`` of 2026-11-24,
  65 packages, 71 wheels, "unchanged since 4.1.0").
- Every wheel it names must sit in the wheelhouse with exactly its size and SHA-256 BEFORE anything is installed.
- ``uv pip install --offline --no-index --require-hashes --no-deps``: nothing is downloaded, nothing outside the
  lock can enter.
- After the install, the distributions of the venv must be exactly the locked ones (names and versions).
- Built in a staging directory next to the destination and renamed at the end; the destination must be absent and
  outside production (``r1_guard``); the resource thresholds are checked first. A failure keeps the staging
  directory as ``.rejected-…`` and never creates the destination.
Nothing here runs without Romain's dated build GO.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tomllib

from .r1_guard import check_resources, refuse_production

PYLOCK_SHA256 = "4549a711fc3fe04e4e45fc67390a8277dba9d89de529451b41fb265313ae67d3"
PACKAGES, WHEELS = 65, 71


class RuntimeRefused(ValueError):
    """A check failed: the destination was not created."""


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def locked(pylock: Path, *, expected_sha256: str = PYLOCK_SHA256) -> list[dict]:
    """The locked packages: name, version and their wheels (file name, size, SHA-256)."""
    raw = Path(pylock).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise RuntimeRefused("the pylock is not the frozen semantic lock (SHA-256)")
    packages = []
    for package in tomllib.loads(raw.decode("utf-8"))["packages"]:
        wheels = [{"file": wheel["url"].rsplit("/", 1)[-1], "size": wheel["size"],
                   "sha256": wheel["hashes"]["sha256"]} for wheel in package.get("wheels", ())]
        if not wheels or "sdist" in package:
            raise RuntimeRefused(f"{package['name']}: wheels only (no sdist) are admitted")
        packages.append({"name": package["name"], "version": package["version"], "wheels": wheels})
    return packages


def verify_wheelhouse(packages: list[dict], wheelhouse: Path) -> int:
    total = 0
    for package in packages:
        for wheel in package["wheels"]:
            path = Path(wheelhouse) / wheel["file"]
            if not path.is_file() or path.is_symlink() or path.stat().st_size != wheel["size"] \
                    or _sha(path) != wheel["sha256"]:
                raise RuntimeRefused(f"{wheel['file']}: missing from the wheelhouse or not the locked file")
            total += wheel["size"]
    return total


def requirements(packages: list[dict]) -> str:
    return "".join(f"{p['name']}=={p['version']} " + " ".join(f"--hash=sha256:{w['sha256']}" for w in p["wheels"])
                   + "\n" for p in packages)


RECEIPT = "R1_RUNTIME.json"
RECEIPT_FORMAT = "memory-os-r1-runtime-v1"


def verify_receipt(runtime_dir, python, *, home=None) -> dict:
    """The launcher's check of ``MEMORY_EVAL_PYTHON``, by construction: the interpreter must be ``bin/python`` of a
    runtime that ``build`` wrote (its receipt, for the frozen lock) and lie outside production. ``build`` refuses
    production destinations, so only a runtime built by it (and left where it was built) passes."""
    runtime_dir = refuse_production(runtime_dir, what="R1 runtime", home=home)
    python = refuse_production(python, what="R1 interpreter", home=home)
    if python != runtime_dir / "bin" / "python":
        raise RuntimeRefused("the interpreter must be bin/python of the R1 runtime")
    try:
        receipt = json.loads((runtime_dir / RECEIPT).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeRefused(f"no readable {RECEIPT}: not a runtime built by scripts/build_r1_runtime.py") from error
    if not isinstance(receipt, dict) or receipt.get("format") != RECEIPT_FORMAT \
            or receipt.get("pylock_sha256") != PYLOCK_SHA256 \
            or (receipt.get("packages"), receipt.get("wheels")) != (PACKAGES, WHEELS):
        raise RuntimeRefused(f"{RECEIPT} is not the receipt of the frozen semantic lock")
    return receipt


def plan(destination, pylock, wheelhouse, python) -> dict:
    return {"destination": str(destination), "pylock": str(pylock), "pylock_sha256": PYLOCK_SHA256,
            "wheelhouse": str(wheelhouse), "python": str(python), "network": "none (--offline --no-index)",
            "writes": "staging next to the destination, then one rename"}


def build(destination, pylock, wheelhouse, python, uv, build_go: str, *, run=subprocess.run,
          resources=check_resources, expected_sha256: str = PYLOCK_SHA256, counts=(PACKAGES, WHEELS),
          home=None) -> dict:
    if not isinstance(build_go, str) or not build_go.strip():
        raise RuntimeRefused("a dated build GO from Romain is required (--romain-build-go)")
    destination = refuse_production(destination, what="R1 runtime", home=home)
    for path, what in ((pylock, "pylock"), (wheelhouse, "wheelhouse"), (python, "base interpreter"), (uv, "uv")):
        refuse_production(path, what=what, home=home)
    if os.path.lexists(destination) or not destination.parent.is_dir():
        raise RuntimeRefused("the destination must be absent, in an existing directory")
    packages = locked(Path(pylock), expected_sha256=expected_sha256)
    if (len(packages), sum(len(p["wheels"]) for p in packages)) != tuple(counts):
        raise RuntimeRefused("the lock does not have the frozen number of packages and wheels")
    wheel_bytes = verify_wheelhouse(packages, Path(wheelhouse))
    resources(destination.parent)
    staging = destination.parent / f".{destination.name}.staging-{os.getpid()}"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(destination.parent), "UV_NO_CONFIG": "1",
           "UV_PYTHON_DOWNLOADS": "never", "UV_NO_CACHE": "1", "UV_OFFLINE": "1"}   # no second copy of the wheels
    try:
        def step(argv):
            done = run([str(a) for a in argv], env=env, capture_output=True, text=True, timeout=1800)
            if done.returncode:
                raise RuntimeRefused(f"{Path(str(argv[0])).name} {argv[1]} failed (rc {done.returncode}): "
                                     f"{(done.stderr or '')[-400:]}")
            return done
        step([uv, "venv", "--python", python, "--no-project", staging])
        venv_python = staging / "bin" / "python"
        reqs = staging.with_name(staging.name + "-requirements.txt")
        reqs.write_text(requirements(packages))
        step([uv, "pip", "install", "--python", venv_python, "--offline", "--no-index", "--find-links", wheelhouse,
              "--require-hashes", "--no-deps", "-r", reqs])
        probe = step([venv_python, "-I", "-c",
                      "import importlib.metadata as m, json, sys; print(json.dumps({'python': sys.version, "
                      "'dists': sorted((d.metadata['Name'].lower().replace('_', '-'), d.version) "
                      "for d in m.distributions())}))"])
        facts = json.loads(probe.stdout.strip().splitlines()[-1])
        wanted = sorted((p["name"].lower().replace("_", "-"), p["version"]) for p in packages)
        installed = [tuple(item) for item in facts["dists"]]
        if installed != wanted:
            raise RuntimeRefused(f"the venv does not hold exactly the locked distributions "
                                 f"(extra {sorted(set(installed) - set(wanted))[:5]}, missing "
                                 f"{sorted(set(wanted) - set(installed))[:5]})")
        receipt = {"format": RECEIPT_FORMAT, "pylock_sha256": expected_sha256,
                   "packages": len(packages), "wheels": sum(len(p["wheels"]) for p in packages),
                   "wheel_bytes": wheel_bytes, "python": facts["python"], "romain_build_go": build_go,
                   "network": "none"}
        (staging / RECEIPT).write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
        os.rename(staging, destination)
    except BaseException:
        if staging.exists():
            os.rename(staging, staging.with_name(staging.name.replace(".staging-", ".rejected-")))
        raise
    return {"destination": str(destination), **receipt}
