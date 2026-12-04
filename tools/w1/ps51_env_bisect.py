"""4.3.0, W7-P1b r4: which variable of the runner, absent from the P1 environment, makes each start of Windows
PowerShell 5.1 cost ~17 s there? A measurement only, never a gate (exit code 0 unless the tool itself cannot run).

    python -I -B tools/w1/ps51_env_bisect.py --output <dir> --work <dir> [--budget 1500] [--timeout 150]

Measured before (W7P1b_mesures.md R2-10 b, JUnit property ``b1_call_seconds``): in the P1 gate of windows-cell each
``powershell.exe`` (5.1) start of ``test_windows_b1_the_private_directory_function_refuses_and_creates`` costs 31 s
then 17-18 s, PowerShell 7 0.4-0.6 s; the same test in the W6 step of windows-dev (the runner's whole environment):
0.4-0.6 s for both. One call once exceeded its 120 s ceiling (f3c3d06). The ceiling is NOT raised; this tool looks for
the cause.

The two environments, rebuilt exactly as the test sees them:

- ``P1``: what the P1 gate gives its suite (``windows_cell.Run.environment``: the variables of ``WINDOWS_KEEP``, the
  profile and TEMP moved, ``PYTHONUTF8``, ``P1_VARIABLES``, a minimal PATH), then what the test's ``_env`` makes of it
  (no PYTHON*, UV_*, MEMORY_V4_*, XDG_*, VIRTUAL_ENV, MEMORY_OS_W*, HOME, SSLKEYLOGFILE, PSModulePath; profile and TEMP
  of the test; PATH = Windows' directories and PowerShell 7's).
- ``FULL``: the test's ``_env`` applied to this step's own environment (the runner's, as in the W6 step).

``WINDOWS_KEEP`` and ``P1_VARIABLES`` are READ from ``tools/qualify413`` (``ast``, nothing imported). The candidates
are the variables of ``FULL`` that ``P1`` lacks; a name that looks secret (TOKEN, SECRET, PASSWORD, KEY, CREDENTIAL) is
never a candidate and is left out of both (counted). The payload is a bare start (``-Command exit``) and, if that one
is not slow, a start that loads the security module (``Get-Acl``), as the B1 script does.

Method (each configuration measured twice, the shorter kept, one warm-up call first): ``P1`` and ``FULL``; if ``P1`` is
slow and ``P1`` + all candidates fast, a reduction (ddmin): keep a part whose addition alone makes the start fast,
else drop a part whose absence keeps it fast, refining the parts; the result is a 1-minimal set of variables (one
variable, or several when they act only together: never guessed). It is confirmed both ways: ``P1`` + the set fast (3
times), ``FULL`` without it slow (2 times). Only variable NAMES are written,
never a value. Output: ``<output>/ps51-bisect.json`` and one ``PS51-MEASURE`` line per step on stdout.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
SECRET = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|(^|_)KEY($|_)", re.IGNORECASE)
DROPPED_PREFIXES = ("PYTHON", "UV_", "MEMORY_V4_", "XDG_", "VIRTUAL_ENV", "MEMORY_OS_W")
DROPPED = ("HOME", "SSLKEYLOGFILE", "PSMODULEPATH")
PAYLOADS = {"start": "exit 0",
            "get-acl": "$null = Get-Acl -LiteralPath $env:TEMP; exit 0"}


def literal(path: Path, name: str):
    """The value of the module-level assignment ``name`` of ``path`` (a literal), read without importing."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit(f"{name} not found in {path}")


def system_dirs() -> list:
    root = os.environ.get("SYSTEMROOT", "C:\\Windows")
    dirs = [os.path.join(root, "System32"), root, os.path.join(root, "System32", "Wbem"),
            os.path.join(root, "System32", "WindowsPowerShell", "v1.0")]
    pwsh = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "PowerShell" / "7"
    return dirs + ([str(pwsh)] if (pwsh / "pwsh.exe").is_file() else [])


def test_env(base: dict, profile: Path, temp: Path) -> dict:
    """``_env`` of test_bootstrap_windows_430.py applied to ``base``."""
    env = {k: v for k, v in base.items()
           if not k.upper().startswith(DROPPED_PREFIXES) and k.upper() not in DROPPED and not SECRET.search(k)}
    env.update(USERPROFILE=str(profile), APPDATA=str(profile / "AppData" / "Roaming"),
               LOCALAPPDATA=str(profile / "AppData" / "Local"), TEMP=str(temp), TMP=str(temp),
               PATH=";".join(system_dirs()))
    if base.get("UV_PYTHON_INSTALL_DIR"):
        env["UV_PYTHON_INSTALL_DIR"] = base["UV_PYTHON_INSTALL_DIR"]
    return env


def p1_env(keep, variables, work: Path, profile: Path, temp: Path) -> dict:
    """``windows_cell.Run.environment`` (P1) then ``_env``."""
    home, tmp = work / "p1-home", work / "p1-tmp"
    for path in (home / "AppData/Roaming", home / "AppData/Local", tmp):
        path.mkdir(parents=True, exist_ok=True)
    env = {key: os.environ[key] for key in keep if key in os.environ}
    system = env.get("SYSTEMROOT", r"C:\Windows")
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData/Roaming"),
               LOCALAPPDATA=str(home / "AppData/Local"), TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp),
               PYTHONUTF8="1", PATH=";".join([system + r"\System32", system, system + r"\System32\WindowsPowerShell\v1.0"]))
    env.update(variables)
    return test_env(env, profile, temp)


class Bench:
    def __init__(self, timeout, budget, output):
        self.timeout, self.deadline, self.steps = timeout, time.monotonic() + budget, []
        self.exe = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        self.output = output

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def call(self, env, payload) -> float | None:
        began = time.monotonic()
        try:
            done = subprocess.run([str(self.exe), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-Command", PAYLOADS[payload]], env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            return None
        seconds = round(time.monotonic() - began, 3)
        return seconds if done.returncode == 0 else -seconds

    def measure(self, label, env, payload, *, times=2) -> float | None:
        """The shortest of ``times`` starts (None: every one timed out, or failed)."""
        values = [self.call(env, payload) for _ in range(times)]
        good = [v for v in values if v is not None and v >= 0]
        best = min(good) if good else None
        step = {"step": label, "payload": payload, "seconds": values, "best": best, "variables": len(env)}
        self.steps.append(step)
        print("PS51-MEASURE " + json.dumps(step, sort_keys=True), flush=True)
        return best


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--budget", type=float, default=1500)
    parser.add_argument("--timeout", type=float, default=150)
    options = parser.parse_args(argv)
    options.output.mkdir(parents=True, exist_ok=True)
    result = {"tool": "tools/w1/ps51_env_bisect.py", "conclusion": None}
    try:
        if os.name != "nt":
            result["conclusion"] = "not Windows: nothing measured"
            return 0
        keep = literal(ROOT / "tools/qualify413/windows_cell.py", "WINDOWS_KEEP")
        variables = literal(ROOT / "tools/qualify413/linux_cell.py", "P1_VARIABLES")
        profile, temp = options.work / "Jo Doe", options.work / "temp"
        for path in (profile / "AppData/Roaming", profile / "AppData/Local", temp):
            path.mkdir(parents=True, exist_ok=True)
        p1 = p1_env(keep, variables, options.work, profile, temp)
        full = test_env(dict(os.environ), profile, temp)
        upper_p1 = {k.upper() for k in p1}
        candidates = sorted(k for k in full if k.upper() not in upper_p1)
        result.update(windows_keep=list(keep), p1_variables=sorted(p1), candidates=candidates,
                      secret_like_left_out=sum(1 for k in os.environ if SECRET.search(k)))
        bench = Bench(options.timeout, options.budget, options.output)
        result["steps"] = bench.steps
        with_all = {**p1, **{k: full[k] for k in candidates}}
        bench.call(p1, "start")                                  # warm-up (first-call cost), not counted
        payload = None
        for name in PAYLOADS:
            slow_p1 = bench.measure("P1", p1, name)
            fast_full = bench.measure("FULL", full, name)
            fast_all = bench.measure("P1+all-candidates", with_all, name)
            result.setdefault("baseline", {})[name] = {"P1": slow_p1, "FULL": fast_full, "P1+all": fast_all}
            if slow_p1 is None or (fast_full is not None and slow_p1 > max(5.0, 5 * fast_full)):
                payload = name
                break
        if payload is None:
            result["conclusion"] = "not reproduced: the P1 environment rebuilt here starts PowerShell 5.1 as fast as the full one"
            return 0
        fast_ref = result["baseline"][payload]["FULL"] or 1.0
        threshold = max(5.0, 5 * fast_ref)
        result["threshold_seconds"] = threshold

        def fast(label, env):
            best = bench.measure(label, env, payload)
            return best is not None and best <= threshold

        if not fast("P1+all-candidates (bisection start)", with_all):
            result["conclusion"] = ("the candidates together do not make it fast: the cause is not a missing variable "
                                    "(profile, TEMP, PATH or the process itself)")
            return 0
        # ddmin (Zeller): a 1-minimal set of candidates whose addition alone makes the start fast; one variable
        # in two halves is found by the subsets, an interaction by the complements (never guessed).
        current, chunks = list(candidates), 2

        def env_with(names):
            return {**p1, **{k: full[k] for k in names}}
        while len(current) > 1:
            if bench.left() < 4 * options.timeout:
                result.update(conclusion="budget spent before the end", remaining=current)
                return 0
            size = -(-len(current) // chunks)
            parts = [current[i:i + size] for i in range(0, len(current), size)]
            reduced = False
            for part in parts:
                if fast(f"P1+{len(part)} of {len(current)}", env_with(part)):
                    current, chunks, reduced = part, 2, True
                    break
            if not reduced and len(parts) > 2:
                for part in parts:
                    rest = [k for k in current if k not in part]
                    if fast(f"P1+{len(rest)} of {len(current)} (complement)", env_with(rest)):
                        current, chunks, reduced = rest, max(chunks - 1, 2), True
                        break
            if not reduced:
                if chunks >= len(current):
                    break
                chunks = min(len(current), 2 * chunks)
        sufficient = all(fast(f"P1+{'+'.join(current)} (confirm {n})", env_with(current)) for n in (1, 2, 3))
        without = {k: v for k, v in full.items() if k not in current}
        necessary = all(not fast(f"FULL-{'-'.join(current)} (confirm {n})", without) for n in (1, 2))
        result.update(variables=current, variable=current[0] if len(current) == 1 else None, sufficient=sufficient,
                      necessary=necessary,
                      conclusion=("identified" if sufficient and necessary else "found but not confirmed both ways"))
        return 0
    finally:
        (options.output / "ps51-bisect.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n",
                                                         encoding="utf-8")
        print("PS51-RESULT " + json.dumps({k: result.get(k) for k in ("conclusion", "variable", "variables", "sufficient",
                                                                      "necessary", "threshold_seconds", "remaining")},
                                          sort_keys=True), flush=True)


if __name__ == "__main__":
    sys.exit(main())
