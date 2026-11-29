"""4.2.0, replay R1 (contract §3 Lot 3 point 4): the DEDICATED runtime of R1, built OFFLINE from the hashed semantic
lock of the qualified cell (macOS arm64, CPython 3.11) and its local wheelhouse, never from a production runtime.

- The pylock must be the frozen one (``PYLOCK_SHA256``: ``pylock.semantic-macos-arm64-py311.toml`` of 2026-11-24,
  65 packages, 71 wheels, "unchanged since 4.1.0").
- Every wheel it names must sit in the wheelhouse with exactly its size and SHA-256 BEFORE anything is installed.
- The venv itself is made by the base interpreter's standard ``venv`` (``-I -B -m venv --without-pip``: ``-B`` so
  that no bytecode is ever written into the base installation; Codex 4.2.0 r10), never by
  ``uv venv``: its ``pyvenv.cfg`` is the one the independent verifier checks (``version``, ``home``,
  ``include-system-site-packages``); uv 0.13.9 writes ``version_info`` instead, which ``r1_verify`` refuses (R1
  build of 2026-11-29). No pip, no setuptools: the venv must then hold exactly the locked distributions.
- ``uv pip install --offline --no-index --require-hashes --no-deps``: nothing is downloaded, nothing outside the
  lock can enter.
- After the install, the distributions of the venv must be exactly the locked ones (names and versions).
- Built in a staging directory created EXCLUSIVELY next to the destination (every auxiliary file inside it) and
  renamed at the end; the destination must be absent and outside production (``r1_guard``); the resource thresholds
  are checked before, during (every ``interval`` s, the step is killed on a breach) and after each step, and before
  the rename. A failure keeps the staging directory as ``.rejected-…`` and never creates the destination.
- The receipt ``R1_RUNTIME.json`` carries the closure of the runtime (``r1_verify.closure``: runtime tree, base
  installation, non-OS libraries). It is informational: the launcher admits the runtime only once that closure is
  REVIEWED and committed as ``v4/bench/e2e/r1_runtimes/<name>.json`` (``record_to_review``).
Nothing here runs without Romain's dated build GO.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import tomllib

from .r1_guard import check_resources, refuse_production
from .r1_verify import (PACKAGES, PYLOCK_SHA256, RECEIPT, RECEIPT_FORMAT, RECORD_FORMAT, WHEELS, RuntimeRefused,
                        closure, otool_load_commands)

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


def plan(destination, pylock, wheelhouse, python) -> dict:
    return {"destination": str(destination), "pylock": str(pylock), "pylock_sha256": PYLOCK_SHA256,
            "wheelhouse": str(wheelhouse), "python": str(python), "network": "none (--offline --no-index)",
            "writes": "staging next to the destination, then one rename"}


def venv_argv(python, staging) -> list:
    """The standard venv of the base interpreter: isolated (``-I``) and writing NO bytecode (``-B``): ``-I`` alone
    would let ``venv``'s own imports drop ``__pycache__`` into the base installation (Codex 4.2.0 r10)."""
    return [python, "-I", "-B", "-m", "venv", "--without-pip", staging]


class _Monitored:
    """One subprocess step, its output in files of the private work directory, the resource thresholds checked
    before it starts, every ``interval`` seconds while it runs (the process is killed on a breach) and after it."""

    def __init__(self, env, work: Path, *, popen, resources, guard_path: Path, interval: float, timeout: float,
                 clock=time.monotonic, sleep=time.sleep):
        self.env, self.work, self.popen, self.resources = env, work, popen, resources
        self.guard_path, self.interval, self.timeout, self.clock, self.sleep = guard_path, interval, timeout, clock, sleep
        self.steps = 0

    def __call__(self, argv) -> str:
        self.steps += 1
        argv = [str(a) for a in argv]
        self.resources(self.guard_path)
        out_path, err_path = (self.work / f"step-{self.steps}.{kind}" for kind in ("out", "err"))
        with out_path.open("xb") as out, err_path.open("xb") as err:
            process = self.popen(argv, env=self.env, stdout=out, stderr=err, stdin=subprocess.DEVNULL)
            start = self.clock()
            try:
                while process.poll() is None:
                    if self.clock() - start > self.timeout:
                        raise RuntimeRefused(f"{Path(argv[0]).name} {argv[1]}: more than {self.timeout} s")
                    self.resources(self.guard_path)
                    self.sleep(self.interval)
            except BaseException:
                process.kill()
                process.wait()
                raise
        if process.returncode:
            raise RuntimeRefused(f"{Path(argv[0]).name} {argv[1]} failed (rc {process.returncode}): "
                                 f"{err_path.read_text(errors='replace')[-400:]}")
        self.resources(self.guard_path)
        return out_path.read_text()


def build(destination, pylock, wheelhouse, python, uv, build_go: str, *, popen=subprocess.Popen,
          resources=check_resources, expected_sha256: str = PYLOCK_SHA256, counts=(PACKAGES, WHEELS),
          home=None, interval: float = 2.0, timeout: float = 1800, inspect=otool_load_commands) -> dict:
    if not isinstance(build_go, str) or not build_go.strip():
        raise RuntimeRefused("a dated build GO from Romain is required (--romain-build-go)")
    destination = refuse_production(destination, what="R1 runtime", home=home)
    pylock, wheelhouse, python, uv = (refuse_production(path, what=what, home=home) for path, what in (
        (pylock, "pylock"), (wheelhouse, "wheelhouse"), (python, "base interpreter"), (uv, "uv")))
    if os.path.lexists(destination) or not destination.parent.is_dir():
        raise RuntimeRefused("the destination must be absent, in an existing directory")
    packages = locked(pylock, expected_sha256=expected_sha256)
    if (len(packages), sum(len(p["wheels"]) for p in packages)) != tuple(counts):
        raise RuntimeRefused("the lock does not have the frozen number of packages and wheels")
    wheel_bytes = verify_wheelhouse(packages, wheelhouse)
    resources(destination.parent)
    # Created EXCLUSIVELY (an existing name or link refuses), private; every auxiliary file lives inside it, so no
    # file outside the staging directory is ever written or followed.
    staging = destination.parent / f".{destination.name}.staging-{os.getpid()}"
    staging.mkdir(mode=0o700)
    try:
        work = staging / ".r1-build"
        work.mkdir(mode=0o700)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "UV_NO_CONFIG": "1", "UV_PYTHON_DOWNLOADS": "never",
               "UV_NO_CACHE": "1", "UV_OFFLINE": "1"}                      # no second copy of the wheels
        step = _Monitored(env, work, popen=popen, resources=resources, guard_path=destination.parent,
                          interval=interval, timeout=timeout)
        # The standard venv of the base interpreter, in the existing private staging directory (never cleared).
        step(venv_argv(python, staging))
        venv_python = staging / "bin" / "python"
        reqs = work / "requirements.txt"
        with reqs.open("x") as handle:
            handle.write(requirements(packages))
        step([uv, "pip", "install", "--python", venv_python, "--offline", "--no-index", "--find-links", wheelhouse,
              "--require-hashes", "--no-deps", "-r", reqs])
        probe = step([venv_python, "-I", "-B", "-c",
                      "import importlib.metadata as m, json, sys; print(json.dumps({'python': sys.version, "
                      "'dists': sorted((d.metadata['Name'].lower().replace('_', '-'), d.version) "
                      "for d in m.distributions())}))"])
        facts = json.loads(probe.strip().splitlines()[-1])
        wanted = sorted((p["name"].lower().replace("_", "-"), p["version"]) for p in packages)
        installed = [tuple(item) for item in facts["dists"]]
        if installed != wanted:
            raise RuntimeRefused(f"the venv does not hold exactly the locked distributions "
                                 f"(extra {sorted(set(installed) - set(wanted))[:5]}, missing "
                                 f"{sorted(set(wanted) - set(installed))[:5]})")
        # The closure the independent verifier will recompute (r1_verify), under the final path: the rename changes
        # no content. It is NOT trusted from the receipt: it must be reviewed and committed as a record.
        computed = closure(staging, venv_python, home=home, inspect=inspect)
        computed["runtime"]["path"] = str(destination)
        receipt = {"format": RECEIPT_FORMAT, "pylock_sha256": expected_sha256,
                   "packages": len(packages), "wheels": sum(len(p["wheels"]) for p in packages),
                   "wheel_bytes": wheel_bytes, "python": facts["python"], "romain_build_go": build_go,
                   "network": "none", "closure": computed}
        with (staging / RECEIPT).open("x") as handle:
            handle.write(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
        resources(destination.parent)                                     # last check before publication
        if os.path.lexists(destination):
            raise RuntimeRefused("the destination appeared during the build; nothing is published")
        os.rename(staging, destination)
    except BaseException:
        os.rename(staging, staging.with_name(staging.name.replace(".staging-", ".rejected-")))
        raise
    return {"destination": str(destination), **receipt,
            "record_to_review": {"format": RECORD_FORMAT, "name": destination.name, "reviewed_by": "",
                                 "pylock_sha256": expected_sha256, "closure": computed}}
