#!/usr/bin/env python3
"""4.3.0, W7 (contract 4.3.0 §3 W7, D6, D10, D12, D13, D17, D18): gates of the Windows lexical cell
``windows-x86_64-py311`` on a disposable GitHub-hosted ``windows-2025`` runner, transposed from ``linux_cell.py``.

* P1   portable lexical suite ``v4/tests`` from the SOURCES, in a venv of the CPython of uv holding the exact hashed
       cell lock and the test pins; the versioned list ``p1_deselection_windows-x86_64-py311.json`` (ignores and
       deselects, each motivated) AND the platform markers (``posix_only`` deselected by ``-m``, each carrying a family
       code motivated in the list, exact inventory per family and file); 0 failure, 0 error, only listed skips.
* P3   bootstrap: a copy of the template OUTSIDE the checkout receives a TEST pin (wheel of this run, lock of the cell);
       previews and expected refusals only, under DECLARED outbound Block rules (Windows Firewall, on the CPython and
       uv executables of the gate, whose identity is attested), judged on the Security log: no 5157 of those programs
       in any reading, two witnesses at unique paths observed in order, the whole record range complete and free of
       any audit change or capture loss, the audit as posed before and after the witnesses, the previews' Job Object
       empty before the first witness; inventory of the whole P3 root identical before/after.
* P4   real install outside the checkout (the README's manual route): package under ``Lib\\site-packages``, no
       PYTHONPATH, no ML, versions = lock, the extra-package control through ``_winfs`` (E8, D13), inventory of the
       37 packages of the lock (``pywin32`` 312; ``colorama`` absent since 4.3.1), pywin32 importable under ``-I -S`` through the
       product's isolated launcher and not without it (E7, D12).
* P5W  ``quickstart --apply`` without a service manager (Windows plan: a temporary foreground child proves /ready),
       client files attested, ``serve`` in the background in a console of its own, ``/ready`` AUTHENTICATED,
       ``CTRL_BREAK_EVENT`` (never ``terminate()``), documented code and bound of the stop (D11), ``uninstall`` without a
       manager: refused while serving, then applied, data kept. Never the port 8765; the token is never printed nor an
       argument (scanned in every log of the gate).
* P6W  P6 on Windows (``p6_worker.py``, frozen data, S4 at the IDLE class); then D10 on ``open_readonly`` itself:
       REFUSED with the product as it is (the bail is in place); the ported path, enabled in a probe process only,
       reads the closed store without writing and reads it live while another process runs the engine.
* P7   installed relay (``windows_relay_case.py``) and MCP SDK under ``-I -S`` with pywin32 (D12), stops by
       ``CTRL_BREAK_EVENT``.
* P8BW a lexical store made on Linux by the PUBLISHED 4.4.1 wheel (``p8bw_create.py``, digest checked), handed over by
       its ``SHA256SUMS``, opened, backed up and restored by the candidate here (D18).

Trial or qualifying (4.3.0, B-4 option (b) and B-6 of Point B, D22 extended to ``qualify/4.3.0``): every run is a
TRIAL (``"trial": true, "qualifying": false``) except a PUSH of the dedicated branch ``qualify/4.5.0``. A qualifying
report needs ``--mode qualifying`` and the tool checks AGAIN, before doing anything (exit code 2, no output, no
report): a GitHub Actions ``push`` of ``refs/heads/qualify/4.5.0``, first attempt only (a re-run is not a new
decision), in the AUTHORIZED repository only (``RoaminS/Memory-os-ai``: its name, repository id and owner id, from the
environment, before any git or API action: a fork is refused), ``GITHUB_SHA`` = the HEAD checked out = the head of
``feature/4.5.0`` fetched explicitly from the URL of that repository (equality), and a ``windows-dev.yml`` run of that
repository COMPLETED WITH SUCCESS for exactly this ``head_sha`` (the latest attempt in time of all its runs and
attempts, none in progress nor failed after it; its W4/W5/W6 steps, their exact inventories without any skip read from
the artifacts of that attempt, digests required and checked, every ``w`` node of the P1 list passed there; everything
read again and identical just before the verdict). This is a guard of the workflow, NOT an authentication of Romain's
decision (Codex W7 r1); the workflow and this guard come from the triggering commit, and the head of feature/4.5.0 is
the one observed by the fetch (Codex B-4/B-6 r1, a limit kept). In a trial the same lookups are made and recorded as
information only, without any effect on the mode. 4.5.0 (Lot 0, D2): a push of ``essai/4.5.0-rN`` is a trial too, whose
distribution and P8BW store come from ``trial_ci.py`` instead of artifacts; a qualifying run refuses such a distribution.

The runner is disposable: the firewall rules of P3 are removed by the gate itself; everything else lives under the
private root ``MEMORY_OS_W7_ROOT`` (``C:\\mos-w7``, made by the workflow with a profile-like DACL) because the product
rightly refuses ``RUNNER_TEMP`` (``D:\\``, owned by NETWORK SERVICE, possibly ReFS). Output: ``<output>/report.json``.
"""
from __future__ import annotations

import argparse
import ast
import collections
import csv
import datetime
import hashlib
import importlib.util
import io
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lc = _load("qualify413_linux_cell", HERE / "linux_cell.py")
causes = _load("qualify430_w1_causes", ROOT / "tools/w1/causes.py")

CELL = "windows-x86_64-py311"
CELLS = (CELL,)
ALL_GATES = ("P1", "P3", "P4", "P5W", "P6W", "P7", "P8BW")
NEEDS_P4 = ("P5W", "P6W", "P7", "P8BW")
MODES = ("trial", "qualifying")
QUALIFY_REF = "refs/heads/qualify/4.5.0"      # B-4 (b): the ONLY qualifying trigger is a push of this branch
FEATURE_BRANCH = "feature/4.5.0"               # the candidate must be its head (equality, fetched explicitly)
FEATURE_FETCHED = "refs/remotes/qualify-check/feature-4.5.0"
# B-4 r1 (Codex r1: a fork could qualify): the qualification is anchored to THIS repository, by its name AND its numeric
# identity, checked from the environment before any git or API action; the fetch of feature/4.5.0 and every B-6 call
# name it explicitly (never ``origin``, never GITHUB_REPOSITORY). Source of the numbers: ``gh api
# repos/RoaminS/Memory-os-ai`` read on 2026-12-03 (``id`` 952458446, ``owner.login`` RoaminS, ``owner.id`` 197639244,
# ``fork`` false). A fork has another repository id, even under the same name, and another owner id.
AUTHORIZED_REPOSITORY = "RoaminS/Memory-os-ai"
AUTHORIZED_REPOSITORY_ID = "952458446"
AUTHORIZED_OWNER_ID = "197639244"
AUTHORIZED_REPOSITORY_URL = f"https://github.com/{AUTHORIZED_REPOSITORY}.git"
TOKEN_VARIABLE = "MEMORY_OS_W7_GITHUB_TOKEN"   # the GITHUB_TOKEN (actions: read), removed from the environment at once
GITHUB_API = "https://api.github.com"
DEV_WORKFLOW = "windows-dev.yml"
DEV_WORKFLOW_PATH = ".github/workflows/windows-dev.yml"
DEV_JOB = "windows-dev"
# B-6: the steps of windows-dev.yml the w category of the P1 list is sent to: step name prefix, artifact, JUnit file
# and verdict file (tools/w1/winfs_report.py) inside it, test module.
DEV_STEPS = {
    "W4": {"step": "W4 service and stop", "artifact": "windows-dev-w1", "junit": "service.xml",
           "report": "service-report.json", "module": "test_service_windows_430.py"},
    "W5": {"step": "W5 clients", "artifact": "windows-dev-w1", "junit": "clients.xml",
           "report": "clients-report.json", "module": "test_clients_windows_430.py"},
    "W6": {"step": "W6 bootstrap and install.ps1", "artifact": "windows-dev-w6", "junit": "w6.xml",
           "report": "w6-report.json", "module": "test_bootstrap_windows_430.py"},
}
IMAGE_OS = "win25"                 # D6: the label windows-2025 (never windows-latest); the image version is recorded
# (run 46916707868: ImageOS "win25-vs2026", ImageVersion 20261123.321.1: the image family is the part before "-")
UV_VERSION = "0.13.9"
MIN_SQLITE = (3, 51, 3)            # E1
LOCK_PACKAGES = 37                 # E8/D13 (D19 of 4.2.0); 4.3.1: 36 + pywin32 312, colorama gone (click >= 8.5)
FORBIDDEN_PORTS = (8765, 8799)
P5W_CLIENTS = ("claude-desktop", "vscode", "gemini-cli")
P5W_CLIENT_FILES = {"claude-desktop": "AppData/Roaming/Claude/claude_desktop_config.json",
                    "vscode": ".copilot/mcp-config.json", "gemini-cli": ".gemini/settings.json"}
FIREWALL_GROUP = "memory-os-w7-p3"
# P3-FIX (Codex P3 r4, Romain's specification of 2026-12-05): the removal of the rules of P3 is verifiable by
# construction. No error is silenced: every cmdlet runs under $ErrorActionPreference = 'Stop' and -ErrorAction Stop,
# so a non-terminating CIM error of the provider ends the try block, and the catch writes it and exits 1 under Windows
# PowerShell 5.1 (the powershell.exe the gate starts) as under PowerShell 7 (-ErrorAction Continue on Write-Error: the
# write itself never ends the catch before its exit 1). The rules are listed in the write store (PersistentStore) as an
# array (@(...): an empty array is a successful empty listing, an error is never "no rule"), removed there only if any,
# then BOTH stores are read again (ActiveStore, the effective policy, read only: never written) and one rule left in
# either fails. The same form guards the fallback step of windows-cell.yml.
FIREWALL_RULES_OF_P3 = (f"Where-Object {{ $_.Group -eq '{FIREWALL_GROUP}' -or "
                        f"$_.DisplayName -like '{FIREWALL_GROUP}-*' }}")
FIREWALL_OFF_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; try { "
    f"$local = @(Get-NetFirewallRule -PolicyStore PersistentStore -ErrorAction Stop | {FIREWALL_RULES_OF_P3}); "
    "if ($local.Count -gt 0) { Remove-NetFirewallRule -PolicyStore PersistentStore -Name $local.Name "
    "-ErrorAction Stop }; "
    f"$persistent = @(Get-NetFirewallRule -PolicyStore PersistentStore -ErrorAction Stop | {FIREWALL_RULES_OF_P3}); "
    f"$active = @(Get-NetFirewallRule -PolicyStore ActiveStore -ErrorAction Stop | {FIREWALL_RULES_OF_P3}); "
    "if ($persistent.Count -gt 0 -or $active.Count -gt 0) { "
    f"throw ('rules of {FIREWALL_GROUP} left after their removal: ' + $persistent.Count + ' in PersistentStore, ' + "
    "$active.Count + ' in ActiveStore') }; "
    "Write-Output ('firewall-off: ' + $local.Count + ' rule(s) removed from PersistentStore; none left in "
    "PersistentStore nor ActiveStore') "
    "} catch { Write-Error $_ -ErrorAction Continue; exit 1 }")
# S4 (backup, restore) runs only at the IDLE priority class on Windows, the reading of ``nice -n 15`` of the Linux P6
# (ops/storage.py: low_priority; run 46917490450: "SQLite S4 requires nice 15, concurrency 1" without it).
IDLE_PRIORITY_CLASS = 0x40
NET_PROBE_TARGET = ("1.1.1.1", 443)
P1_MARKERS = ("posix_only", "windows_only")
P1_MARK_EXPRESSION = "not slow and not posix_only"     # windows_only items run here
P1_FORMAT = "qualify430-p1-deselection-windows-v1"
P1_REQUIRED = {"ignore": ("fichier", "categorie", "motif", "couverture"),
               "deselect": ("noeud", "categorie", "motif", "preuve", "couverture"),
               "sauts_prevus": ("fichier", "raison", "motif"),
               "famille": ("motif", "preuve", "couverture", "decision")}
P8BW_WHEEL_441 = {"filename": "memory_os_ai-4.4.1-py3-none-any.whl", "version": "4.4.1",
                  "sha256": "40e8964ad5269287da735344ce4125277b3ef4fd307ec29ac2a872d9141e77bb"}
# Windows variables a child needs (W6: without SYSTEMROOT a Python child fails, WinError 10106); never inherited
# otherwise: every environment of the gates is rebuilt from these, the gate's own, and nothing else.
# PSMODULEANALYSISCACHEPATH (4.3.0, W7-P1b r4): the path the hosted image gives Windows PowerShell 5.1 for its module
# analysis cache (a machine-level cache of module discovery, built with the image; not a secret, no profile, TEMP,
# PATH or Python variable). Without it every start of powershell.exe that autoloads a module rebuilt the cache: ~17 s
# per call in the P1 gate (31-44 s the first; one call over the 120 s ceiling of a test, f3c3d06), 0.2 s with it.
# Identified by windows-dev 47349912786 (tools/w1/ps51_env_bisect.py, ddmin over the 128 variables the P1 environment
# lacks, confirmed both ways: P1 + it 0.218 s three times, the full environment without it 17.8-18.0 s twice).
# Absent from the runner's environment, nothing is added (as for every variable of this tuple).
WINDOWS_KEEP = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE", "PROGRAMDATA", "PROGRAMFILES",
                "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "USERNAME", "USERDOMAIN", "COMPUTERNAME",
                "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "PSMODULEANALYSISCACHEPATH")


# ---------------------------------------------------------------- mode (pure, tested on every system)
def qualifying_refusal(mode: str, environ) -> str | None:
    """Why a run in ``mode`` is refused before anything (None: allowed), from the environment alone. A trial is always
    allowed; a qualifying run only in GitHub Actions, for a ``push`` of ``refs/heads/qualify/4.5.0`` (B-4 (b)), at its
    first attempt (a re-run is not a new decision of Romain: refused, never downgraded), with a full commit SHA."""
    if mode not in MODES:
        return f"unknown mode {mode!r}"
    if mode == "trial":
        return None
    if environ.get("GITHUB_ACTIONS") != "true":
        return "a qualifying report is produced on a GitHub-hosted runner only"
    if environ.get("GITHUB_REPOSITORY") != AUTHORIZED_REPOSITORY:
        return (f"a qualifying report is produced in {AUTHORIZED_REPOSITORY} only "
                f"(repository {environ.get('GITHUB_REPOSITORY')!r})")
    if (environ.get("GITHUB_REPOSITORY_ID") != AUTHORIZED_REPOSITORY_ID
            or environ.get("GITHUB_REPOSITORY_OWNER_ID") != AUTHORIZED_OWNER_ID):
        return (f"a qualifying report is produced in {AUTHORIZED_REPOSITORY} only (repository id "
                f"{environ.get('GITHUB_REPOSITORY_ID')!r}, owner id {environ.get('GITHUB_REPOSITORY_OWNER_ID')!r}: "
                f"not {AUTHORIZED_REPOSITORY_ID} / {AUTHORIZED_OWNER_ID}, a fork)")
    if environ.get("GITHUB_EVENT_NAME") != "push":
        return f"a qualifying report needs a push of {QUALIFY_REF} (event {environ.get('GITHUB_EVENT_NAME')!r})"
    if environ.get("GITHUB_REF") != QUALIFY_REF:
        return f"a qualifying report needs a push of {QUALIFY_REF} (ref {environ.get('GITHUB_REF')!r})"
    if environ.get("GITHUB_RUN_ATTEMPT") != "1":
        return (f"a re-run (attempt {environ.get('GITHUB_RUN_ATTEMPT')!r}) is not a new decision: a qualifying report "
                "is produced by the first attempt only")
    if not re.fullmatch(r"[0-9a-f]{40}", environ.get("GITHUB_SHA") or ""):
        return f"GITHUB_SHA is not a full commit SHA ({environ.get('GITHUB_SHA')!r})"
    return None


def candidate_problems(environ, head, feature_head) -> list:
    """B-4: the commit of the run is the HEAD checked out, and it IS the head of ``feature/4.5.0`` fetched explicitly.
    Equality rather than ``merge-base --is-ancestor``: the qualified commit is then the candidate of the branch at the
    moment of the decision, never an older commit of it, nor one made on ``qualify/4.5.0`` alone."""
    sha = environ.get("GITHUB_SHA")
    problems = []
    if not (isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head)):
        problems.append(f"HEAD of the checkout unreadable ({head!r})")
    elif head != sha:
        problems.append(f"HEAD of the checkout {head} is not GITHUB_SHA {sha}")
    if not (isinstance(feature_head, str) and re.fullmatch(r"[0-9a-f]{40}", feature_head)):
        problems.append(f"head of {FEATURE_BRANCH} unreadable ({feature_head!r})")
    elif feature_head != sha:
        problems.append(f"GITHUB_SHA {sha} is not the head of {FEATURE_BRANCH} ({feature_head})")
    return problems


def git_candidate(git=None) -> dict:
    """HEAD of the checkout and the head of ``feature/4.5.0``, fetched explicitly from the URL of the AUTHORIZED
    repository (never ``origin``, which a fork's checkout points at its own copy; a public repository: no credential,
    ``persist-credentials: false``)."""
    git = git or (lambda *argv: subprocess.run(["git", *argv], cwd=ROOT, capture_output=True, text=True,
                                               stdin=subprocess.DEVNULL, timeout=180,
                                               env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}))
    out = {"feature_branch": FEATURE_BRANCH, "fetched_into": FEATURE_FETCHED}
    head = git("rev-parse", "--verify", "HEAD^{commit}")
    out["head"] = head.stdout.strip() if head.returncode == 0 else None
    out["fetched_from"] = AUTHORIZED_REPOSITORY_URL
    fetch = git("fetch", "--no-tags", "--no-recurse-submodules", "--depth=1", AUTHORIZED_REPOSITORY_URL,
                f"+refs/heads/{FEATURE_BRANCH}:{FEATURE_FETCHED}")
    out["fetch_rc"] = fetch.returncode
    feature = git("rev-parse", "--verify", f"{FEATURE_FETCHED}^{{commit}}") if fetch.returncode == 0 else None
    out["feature_head"] = feature.stdout.strip() if feature is not None and feature.returncode == 0 else None
    return out


class GitHubApi:
    """The few read calls of B-6, with the ``GITHUB_TOKEN`` of the run (``actions: read``). The token is only ever an
    Authorization header that is NOT carried over a redirect (the artifact zip is served by a storage URL)."""

    def __init__(self, token: str, base: str = GITHUB_API, timeout: float = 120.0):
        self._token, self.base, self.timeout = token, base.rstrip("/"), timeout

    def _open(self, path: str, accept: str):
        import urllib.request
        request = urllib.request.Request(self.base + path, headers={"Accept": accept,
                                                                    "X-GitHub-Api-Version": "2022-11-28",
                                                                    "User-Agent": "memory-os-qualify-windows-cell"})
        request.add_unredirected_header("Authorization", f"Bearer {self._token}")
        return urllib.request.urlopen(request, timeout=self.timeout)

    def get_json(self, path: str):
        with self._open(path, "application/vnd.github+json") as response:
            return json.loads(response.read().decode("utf-8"))

    def get_bytes(self, path: str) -> bytes:
        with self._open(path, "application/vnd.github+json") as response:
            return response.read()


def junit_cases(data: bytes) -> list:
    out = []
    for case in ET.fromstring(data).iter("testcase"):
        outcome, reason = "passed", ""
        for tag in ("failure", "error", "skipped"):
            element = case.find(tag)
            if element is not None:
                outcome, reason = tag, (element.get("message") or "")[:300]
                break
        out.append({"classname": case.get("classname") or "", "name": case.get("name") or "", "outcome": outcome,
                    **({"reason": reason} if reason else {})})
    return out


def module_inventory(module: Path) -> list:
    """The Windows inventory of a test module, as tools/w1/winfs_report.py reads it: its top-level ``test_*``
    functions minus ``test_posix_*``."""
    tree = ast.parse(module.read_text(encoding="utf-8"), filename=str(module))
    return sorted(node.name for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name.startswith("test_") and not node.name.startswith("test_posix_"))


def dev_step_problems(key: str, verdict: dict, cases: list, inventory: list) -> list:
    """One step of windows-dev: its verdict (winfs_report.py) ok, pytest 0, NO skip accepted (``--no-skip``), and its
    JUnit cases exactly the module's inventory, each run once and passed."""
    problems = []
    module = DEV_STEPS[key]["module"][:-3]
    if not (verdict.get("verdict") == "ok" and verdict.get("pytest_rc") == 0 and not verdict.get("problems")
            and not verdict.get("missing") and not verdict.get("unexpected") and not verdict.get("declared_skips")):
        problems.append(f"{key}: verdict not ok ({ {k: verdict.get(k) for k in ('verdict', 'pytest_rc')} })")
    if verdict.get("skips") != "none accepted":
        problems.append(f"{key}: the step accepts skips ({verdict.get('skips')!r}): --no-skip required")
    names = [c["name"] for c in cases]
    if sorted(names) != sorted(set(names)):
        problems.append(f"{key}: a case run more than once")
    if sorted(set(names)) != sorted(inventory):
        problems.append(f"{key}: cases are not the inventory of {DEV_STEPS[key]['module']} (missing "
                        f"{sorted(set(inventory) - set(names))[:10]}, unexpected {sorted(set(names) - set(inventory))[:10]})")
    other = sorted({c["classname"] for c in cases} - {f"v4.tests.{module}"})
    if other:
        problems.append(f"{key}: cases of another module {other[:5]}")
    bad = [f"{c['name']}: {c['outcome']}" for c in cases if c["outcome"] != "passed"]
    problems += [f"{key}: {b}" for b in bad]
    if not inventory or not (verdict.get("cases") == verdict.get("passed") == verdict.get("expected") == len(cases)
                             == len(inventory)):
        problems.append(f"{key}: counts differ (verdict {verdict.get('expected')}/{verdict.get('cases')}/"
                        f"{verdict.get('passed')}, JUnit {len(cases)}, inventory {len(inventory)})")
    return problems


def w_nodes(listed, cell=CELL) -> list:
    return [entry["noeud"] for entry in (listed.get("par_cellule", {}).get(cell, {}).get("deselect") or [])
            if entry.get("categorie") == "w"]


def w_node_evidence(listed, step_cases: dict) -> tuple:
    """Every ``w`` node of the P1 list (sent to a windows-dev step) run exactly once and passed in that step."""
    nodes = w_nodes(listed)
    expected = (listed.get("comptes", {}).get("deselect_cellule_par_categorie") or {}).get("w")
    problems = [] if nodes and len(nodes) == expected else [f"w nodes: {len(nodes)} listed, comptes say {expected!r}"]
    by_module = {spec["module"]: key for key, spec in DEV_STEPS.items()}
    rows = []
    for node in nodes:
        path, _, name = node.partition("::")
        key = by_module.get(path.rsplit("/", 1)[-1]) if path.startswith("tests/") else None
        if key is None:
            problems.append(f"{node}: not a node of a W4/W5/W6 module")
            rows.append({"node": node, "step": None, "outcome": None})
            continue
        found = [c for c in step_cases.get(key, []) if c["name"] == name]
        outcome = found[0]["outcome"] if len(found) == 1 else ("absent" if not found else "run more than once")
        if outcome != "passed":
            problems.append(f"{node}: {outcome} in step {key}")
        rows.append({"node": node, "step": key, "outcome": outcome})
    return {"expected": expected, "listed": len(nodes), "passed": sum(r["outcome"] == "passed" for r in rows),
            "nodes": rows}, problems


RUN_FIELDS = ("id", "run_attempt", "run_number", "status", "conclusion", "event", "head_branch", "head_sha", "path",
              "created_at", "run_started_at", "updated_at")


def api_instant(value):
    """An instant of the GitHub API (``2026-12-02T21:38:27Z``, UTC, to the second), comparable; anything else raises:
    an unreadable date never orders an attempt."""
    if not (isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value)):
        raise ValueError(f"not an instant of the API: {value!r}")
    return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def _attempt_view(run) -> dict:
    view = {k: run.get(k) for k in RUN_FIELDS}
    view["repository_id"] = (run.get("repository") or {}).get("id")
    view["head_repository_id"] = (run.get("head_repository") or {}).get("id")
    return view


def dev_runs_state(api, repository: str, sha: str) -> tuple:
    """Every ``windows-dev.yml`` run of ``sha`` and EVERY attempt of each (``/runs/{id}/attempts/{n}``, n = 1..its
    ``run_attempt``), as read now. Returns (state, problems); the state is what the verdict compares again."""
    problems = []
    listing = api.get_json(f"/repos/{repository}/actions/workflows/{DEV_WORKFLOW}/runs?head_sha={sha}&per_page=100")
    runs = listing.get("workflow_runs") or []
    if (listing.get("total_count") or 0) != len(runs):
        problems.append(f"{listing.get('total_count')} runs for this commit, {len(runs)} read: not every run judged")
    state = {"runs": sorted((_attempt_view(r) for r in runs), key=lambda r: str(r.get("id"))), "attempts": {},
             "ignored_other_sha_or_workflow": sorted(str(r.get("id")) for r in runs if r.get("head_sha") != sha
                                                     or r.get("path") != DEV_WORKFLOW_PATH)}
    for run in state["runs"]:
        if run.get("head_sha") != sha or run.get("path") != DEV_WORKFLOW_PATH:
            continue
        count = run.get("run_attempt")
        if not (isinstance(count, int) and 1 <= count <= 50):
            problems.append(f"run {run.get('id')}: attempt count {count!r} unreadable")
            continue
        for n in range(1, count + 1):
            attempt = _attempt_view(api.get_json(f"/repos/{repository}/actions/runs/{run['id']}/attempts/{n}"))
            state["attempts"][f"{run['id']}/{n}"] = attempt
            if attempt.get("id") != run["id"] or attempt.get("run_attempt") != n or attempt.get("head_sha") != sha:
                problems.append(f"attempt {run['id']}/{n}: answered as {attempt.get('id')}/{attempt.get('run_attempt')} "
                                f"of {attempt.get('head_sha')}")
        last = state["attempts"].get(f"{run['id']}/{count}") or {}
        if any(last.get(k) != run.get(k) for k in ("status", "conclusion", "run_started_at")):
            problems.append(f"run {run['id']}: its listing and its attempt {count} differ (changed while read)")
    if not state["attempts"] and not problems:
        problems.append(f"no {DEV_WORKFLOW} run for {sha}" + (f" (only other commits or workflows: "
                                                              f"{state['ignored_other_sha_or_workflow']})"
                                                              if state["ignored_other_sha_or_workflow"] else ""))
    return state, problems


def dev_chronology(attempts: dict) -> tuple:
    """B-6 r1 (Codex r1): the attempt retained is the LATEST IN TIME of all the attempts of all the runs of the commit
    (never the highest run id, never ``filter=latest``): the single latest by start (``run_started_at``) that is also
    the single latest by end (``updated_at``); every attempt completed (none in progress or queued anywhere); the
    retained one a success; and no attempt that is not a success ended at or after its start. Any unreadable date or
    tie refuses. Returns (key of the retained attempt or None, problems)."""
    problems = []
    if not attempts:
        return None, ["no attempt"]
    try:
        times = {key: (api_instant(a.get("run_started_at")), api_instant(a.get("updated_at")))
                 for key, a in attempts.items()}
    except ValueError as exc:
        return None, [f"attempt dates: {exc}"]
    running = sorted(key for key, a in attempts.items() if a.get("status") != "completed")
    if running:
        problems.append(f"attempt(s) not completed: {[(k, attempts[k].get('status')) for k in running]}")
    latest_start = max(start for start, _ in times.values())
    latest_end = max(end for _, end in times.values())
    by_start = sorted(k for k, (start, _) in times.items() if start == latest_start)
    by_end = sorted(k for k, (_, end) in times.items() if end == latest_end)
    if len(by_start) != 1 or by_start != by_end:
        return None, problems + [f"no single latest attempt in time (latest start {by_start}, latest end {by_end})"]
    key = by_start[0]
    retained = attempts[key]
    if retained.get("status") != "completed" or retained.get("conclusion") != "success":
        problems.append(f"the latest attempt {key} is {retained.get('status')!r}, concluded "
                        f"{retained.get('conclusion')!r}, not a completed success")
    later = sorted(k for k, a in attempts.items() if k != key and a.get("conclusion") != "success"
                   and times[k][1] >= times[key][0])
    if later:
        problems.append(f"attempt(s) not successful that end at or after the start of {key}: "
                        f"{[(k, attempts[k].get('conclusion')) for k in later]}")
    return key, problems


def dev_attempt_state(api, repository: str, run_id, attempt: int) -> dict:
    """The jobs of exactly that attempt (``/attempts/{n}/jobs``) and the artifacts of its run, as read now."""
    jobs = api.get_json(f"/repos/{repository}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    artifacts = api.get_json(f"/repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100")
    return {"jobs_total": jobs.get("total_count"),
            "jobs": [{**{k: j.get(k) for k in ("id", "name", "run_id", "run_attempt", "status", "conclusion",
                                                 "head_sha", "started_at", "completed_at")},
                      "steps": [{k: s.get(k) for k in ("name", "number", "status", "conclusion")}
                                for s in j.get("steps") or []]} for j in jobs.get("jobs") or []],
            "artifacts_total": artifacts.get("total_count"),
            "artifacts": sorted(({**{k: a.get(k) for k in ("id", "name", "size_in_bytes", "digest", "expired",
                                                             "created_at", "updated_at", "expires_at")},
                                  "workflow_run": {k: (a.get("workflow_run") or {}).get(k)
                                                   for k in ("id", "head_sha", "head_branch", "repository_id",
                                                             "head_repository_id")}}
                                 for a in artifacts.get("artifacts") or []), key=lambda a: str(a.get("id")))}


def windows_dev_evidence(api, repository: str, sha: str, listed, tests_root: Path | None = None) -> tuple:
    """B-6 (r1): the windows-dev.yml run of exactly ``sha``, judged on the chronology of ALL its attempts. Every run of
    this ``head_sha`` and every attempt of each is read; the attempt retained is the latest in time (``dev_chronology``)
    and must be a completed success, a push of feature/4.5.0 in the authorized repository; its ``windows-dev`` job is
    the one of THAT attempt (``/attempts/{n}/jobs``) with W4/W5/W6 success; the artifacts windows-dev-w1 and
    windows-dev-w6 of its run, each once, unexpired, created INSIDE that job's time span (an artifact of another attempt
    is refused), with a digest given by GitHub (absent: refused, closed by default) equal to the SHA-256 of the zip read
    by id; the verdict and JUnit of each step judged (exact inventory, no skip); every ``w`` node of the P1 list
    passed. Then, just before the verdict, the runs, their attempts, the jobs and the artifacts are READ AGAIN and must
    be identical to the first reading (attempt numbers, dates, conclusions, artifact ids and digests): a re-run started
    or ended meanwhile refuses. Closed by default. Returns (record, files {name: bytes}, problems)."""
    tests_root = tests_root or ROOT / "v4/tests"
    record = {"workflow": DEV_WORKFLOW_PATH, "repository": repository, "head_sha": sha,
              "selection": "the latest attempt in time (start and end) of all the attempts of all the runs of this "
                           "head_sha; none in progress, none unsuccessful ending after its start; read again before "
                           "the verdict"}
    files, problems = {}, []

    def fail(message):
        problems.append(message) if isinstance(message, str) else problems.extend(message)
        record["problems"], record["verdict"] = problems, "refused"
        return record, files, problems

    try:
        state, state_problems = dev_runs_state(api, repository, sha)
        record["runs_seen"] = state["runs"]
        record["attempts_seen"] = {k: {f: a.get(f) for f in ("status", "conclusion", "run_started_at", "updated_at")}
                                   for k, a in state["attempts"].items()}
        if state["ignored_other_sha_or_workflow"]:
            record["ignored_other_sha_or_workflow"] = state["ignored_other_sha_or_workflow"]
        if state_problems:
            return fail(state_problems)
        key, chronology_problems = dev_chronology(state["attempts"])
        record["retained_attempt"] = key
        if chronology_problems:
            return fail(chronology_problems)
        run = state["attempts"][key]
        record["run"] = {k: run.get(k) for k in (*RUN_FIELDS, "repository_id", "head_repository_id")}
        if run.get("event") != "push" or run.get("head_branch") != FEATURE_BRANCH:
            return fail(f"attempt {key}: {run.get('event')!r} of {run.get('head_branch')!r}, not a push of "
                        f"{FEATURE_BRANCH}")
        if str(run.get("repository_id")) != AUTHORIZED_REPOSITORY_ID or \
                str(run.get("head_repository_id")) != AUTHORIZED_REPOSITORY_ID:
            return fail(f"attempt {key}: repository {run.get('repository_id')} / head repository "
                        f"{run.get('head_repository_id')}, not {AUTHORIZED_REPOSITORY_ID}")
        run_id, attempt = run["id"], run["run_attempt"]
        detail = dev_attempt_state(api, repository, run_id, attempt)
        if (detail["jobs_total"] or 0) != len(detail["jobs"]):
            return fail(f"not every job of attempt {key} listed")
        dev_jobs = [j for j in detail["jobs"] if j.get("name") == DEV_JOB]
        if len(dev_jobs) != 1:
            return fail(f"{len(dev_jobs)} job(s) {DEV_JOB} in attempt {key}")
        job = dev_jobs[0]
        record["job"] = {k: job.get(k) for k in ("id", "run_id", "run_attempt", "status", "conclusion", "head_sha",
                                                 "started_at", "completed_at")}
        if (job.get("run_id") != run_id or job.get("run_attempt") != attempt or job.get("status") != "completed"
                or job.get("conclusion") != "success" or job.get("head_sha") != sha):
            return fail(f"job {DEV_JOB} of run {run_id} attempt {attempt}: answered as run {job.get('run_id')} "
                        f"attempt {job.get('run_attempt')}, {job.get('status')!r} / {job.get('conclusion')!r} on "
                        f"{job.get('head_sha')}")
        job_start, job_end = api_instant(job.get("started_at")), api_instant(job.get("completed_at"))
        steps = {}
        for step_key, spec in DEV_STEPS.items():
            found = [s for s in job["steps"] if (s.get("name") or "").startswith(spec["step"])]
            if len(found) != 1 or found[0].get("conclusion") != "success":
                return fail(f"step {step_key} ({spec['step']}): {[(s.get('name'), s.get('conclusion')) for s in found]}")
            steps[step_key] = {"name": found[0]["name"], "number": found[0].get("number"),
                               "conclusion": found[0]["conclusion"]}
        if (detail["artifacts_total"] or 0) != len(detail["artifacts"]):
            return fail("not every artifact of the run listed")
        record["artifacts"] = {}
        archives = {}
        for name in sorted({spec["artifact"] for spec in DEV_STEPS.values()}):
            found = [a for a in detail["artifacts"] if a.get("name") == name]
            if len(found) != 1:
                return fail(f"artifact {name}: {len(found)} in run {run_id}")
            artifact = found[0]
            origin = artifact["workflow_run"]
            if artifact.get("expired") or origin.get("id") != run_id or origin.get("head_sha") != sha or \
                    str(origin.get("repository_id")) != AUTHORIZED_REPOSITORY_ID or \
                    str(origin.get("head_repository_id")) != AUTHORIZED_REPOSITORY_ID:
                return fail(f"artifact {name}: expired or not of run {run_id} / {sha} / {AUTHORIZED_REPOSITORY} "
                            f"({origin})")
            created = api_instant(artifact.get("created_at"))
            if not job_start <= created <= job_end:
                return fail(f"artifact {name}: created {artifact.get('created_at')}, outside the job {DEV_JOB} of "
                            f"attempt {key} ({job.get('started_at')} .. {job.get('completed_at')}): another attempt")
            digest = artifact.get("digest")
            if not (isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
                return fail(f"artifact {name}: no digest given by GitHub ({digest!r}): closed by default")
            data = api.get_bytes(f"/repos/{repository}/actions/artifacts/{artifact['id']}/zip")
            measured = "sha256:" + hashlib.sha256(data).hexdigest()
            record["artifacts"][name] = {"id": artifact["id"], "size_in_bytes": artifact.get("size_in_bytes"),
                                         "created_at": artifact.get("created_at"), "digest": digest,
                                         "measured": measured, "digest_verified": digest == measured,
                                         "inside_job_of_attempt": key}
            if digest != measured:
                return fail(f"artifact {name}: SHA-256 {measured} is not its digest {digest}")
            archives[name] = zipfile.ZipFile(io.BytesIO(data))
        step_cases = {}
        for step_key, spec in DEV_STEPS.items():
            archive = archives[spec["artifact"]]
            try:
                junit = archive.read(spec["junit"])
                verdict_bytes = archive.read(spec["report"])
            except KeyError as exc:
                return fail(f"{step_key}: {exc} missing from {spec['artifact']}")
            files[f"{step_key}-{spec['junit']}"], files[f"{step_key}-{spec['report']}"] = junit, verdict_bytes
            verdict = json.loads(verdict_bytes.decode("utf-8"))
            cases = junit_cases(junit)
            inventory = module_inventory(tests_root / spec["module"])
            step_problems = dev_step_problems(step_key, verdict, cases, inventory)
            problems += step_problems
            step_cases[step_key] = cases
            steps[step_key].update(artifact=spec["artifact"], junit=spec["junit"], verdict=verdict.get("verdict"),
                                   skips=verdict.get("skips"), pytest_rc=verdict.get("pytest_rc"),
                                   inventory=len(inventory), cases=[f"{c['name']}: {c['outcome']}" for c in cases],
                                   problems=step_problems)
        record["steps"] = steps
        record["w_nodes"], w_problems = w_node_evidence(listed, step_cases)
        problems += w_problems
        # just before the verdict: everything read again, identical to the first reading or refused
        again, again_problems = dev_runs_state(api, repository, sha)
        detail_again = dev_attempt_state(api, repository, run_id, attempt)
        changed = [part for part, first, second in (("runs", state["runs"], again["runs"]),
                                                    ("attempts", state["attempts"], again["attempts"]),
                                                    ("jobs", detail["jobs"], detail_again["jobs"]),
                                                    ("artifacts", detail["artifacts"], detail_again["artifacts"]))
                   if first != second] + (["reading"] if again_problems else [])
        record["read_again"] = {"identical": not changed, "changed": changed,
                                **({"attempts": {k: {f: a.get(f) for f in ("status", "conclusion", "run_started_at",
                                                                           "updated_at")}
                                                 for k, a in again["attempts"].items()}} if changed else {})}
        if changed:
            problems.append(f"the windows-dev runs changed between the first reading and the verdict ({changed}): "
                            "a re-run or a change of its attempts or artifacts")
    except Exception as exc:  # closed by default: an unreadable answer is a refusal, never a pass
        return fail(f"{type(exc).__name__}: {str(exc)[:500]}")
    record["problems"], record["verdict"] = problems, ("ok" if not problems else "refused")
    return record, files, problems


def qualification_preflight(mode: str, environ, token, *, git=None, api=None, listed=None,
                            tests_root: Path | None = None) -> tuple:
    """B-4 and B-6, before any gate. Qualifying: every problem refuses the run (exit 2, nothing written). Trial: the
    same lookups, recorded as information only. Returns (record, files, refusal or None)."""
    record = {"effect": "required (qualifying)" if mode == "qualifying" else "information only (trial): no effect",
              "guard": "a guard of the workflow, not an authentication of Romain's decision",
              "observed": {k: environ.get(k) for k in ("GITHUB_EVENT_NAME", "GITHUB_REF", "GITHUB_SHA",
                                                       "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_REPOSITORY",
                                                       "GITHUB_REPOSITORY_ID", "GITHUB_REPOSITORY_OWNER_ID")},
              "authorized_repository": {"name": AUTHORIZED_REPOSITORY, "id": AUTHORIZED_REPOSITORY_ID,
                                        "owner_id": AUTHORIZED_OWNER_ID, "url": AUTHORIZED_REPOSITORY_URL},
              "qualify_ref": QUALIFY_REF}
    refusal = qualifying_refusal(mode, environ)         # main() checked it already; again here, before git and API
    if refusal:
        return record, {}, refusal
    files = {}
    try:
        candidate = git_candidate(git)
    except Exception as exc:
        candidate = {"error": f"{type(exc).__name__}: {str(exc)[:300]}", "head": None, "feature_head": None}
    candidate["problems"] = candidate_problems(environ, candidate.get("head"), candidate.get("feature_head"))
    record["candidate"] = candidate
    if mode == "qualifying" and candidate["problems"]:
        return record, files, "; ".join(candidate["problems"])
    sha = environ.get("GITHUB_SHA") or candidate.get("head")
    base = environ.get("GITHUB_API_URL") or GITHUB_API
    if listed is None:
        listed = json.loads((HERE / f"p1_deselection_{CELL}.json").read_text(encoding="utf-8"))
    if base != GITHUB_API:
        dev = {"problems": [f"GITHUB_API_URL {base!r} is not {GITHUB_API}"], "verdict": "refused"}
    elif not token:
        dev = {"problems": [f"no token ({TOKEN_VARIABLE}): windows-dev not looked up"], "verdict": "refused"}
    elif not sha:
        dev = {"problems": ["the commit is unknown"], "verdict": "refused"}
    else:       # the AUTHORIZED repository, named explicitly (never GITHUB_REPOSITORY: a fork would read its own runs)
        dev, files, _ = windows_dev_evidence(api or GitHubApi(token, base), AUTHORIZED_REPOSITORY, sha, listed,
                                             tests_root)
    record["windows_dev"] = dev
    if mode == "qualifying" and dev.get("problems"):
        return record, files, "windows-dev: " + "; ".join(dev["problems"])[:3000]
    return record, files, None


def report_header(mode: str) -> dict:
    return {"mode": mode, "qualifying": mode == "qualifying", "trial": mode != "qualifying"}


def image_family(image_os) -> str | None:
    """``ImageOS`` of a hosted runner without its tool-set suffix (``win25-vs2026`` -> ``win25``)."""
    return image_os.split("-", 1)[0] if isinstance(image_os, str) and image_os else None


# ---------------------------------------------------------------- P1 list and markers (pure, tested)
def p1_list_problems(listed, cell=CELL) -> list:
    """Why a Windows P1 list cannot be used (empty: usable): the entries of ``linux_cell.p1_list_problems`` (every
    ignore / deselect / skip motivated, known category, v4/tests paths, nothing twice) plus the marker families: each
    family code of a platform marker has a written motive, proof, coverage and decision; the expected inventory names
    known families only, with positive counts per ``tests/...`` file."""
    problems = []
    if not isinstance(listed, dict) or listed.get("format") != P1_FORMAT:
        return [f"format is not {P1_FORMAT}"]
    if listed.get("cellule") != cell:
        problems.append(f"list of cell {listed.get('cellule')!r}, not {cell}")
    categories = listed.get("categories")
    if not isinstance(categories, dict) or not categories or not all(isinstance(v, str) and v.strip()
                                                                       for v in categories.values()):
        return problems + ["categories: a non-empty description per code is required"]
    cells = listed.get("par_cellule", {})
    if not isinstance(cells, dict) or set(cells) - set(CELLS):
        problems.append("par_cellule: unknown cell")
        cells = {}
    seen = set()
    for where, section in [("lexicale", listed.get("lexicale", {}))] + [(f"par_cellule.{c}", s) for c, s in cells.items()]:
        if not isinstance(section, dict) or set(section) - {"ignore", "deselect"}:
            problems.append(f"{where}: only 'ignore' and 'deselect' are admitted")
            continue
        for kind in ("ignore", "deselect"):
            for entry in section.get(kind, []):
                key = entry.get("fichier" if kind == "ignore" else "noeud") if isinstance(entry, dict) else None
                if not (isinstance(entry, dict) and all(isinstance(entry.get(k), str) and entry[k].strip()
                                                        for k in P1_REQUIRED[kind])):
                    problems.append(f"{where}.{kind}: entry not motivated: {entry!r}"[:300])
                elif entry["categorie"] not in categories:
                    problems.append(f"{where}.{kind}: unknown category {entry['categorie']!r} for {key}")
                elif (kind == "ignore" and (".." in key or not key.endswith(".py"))) or \
                        (kind == "deselect" and (not key.startswith("tests/") or ".." in key or "::" not in key)):
                    problems.append(f"{where}.{kind}: not a v4/tests path: {key}")
                elif key in seen:
                    problems.append(f"{where}.{kind}: listed twice: {key}")
                seen.add(key)
    for entry in listed.get("sauts_prevus", []):
        if not (isinstance(entry, dict) and all(isinstance(entry.get(k), str) and entry[k].strip()
                                                for k in P1_REQUIRED["sauts_prevus"])):
            problems.append(f"sauts_prevus: entry not motivated: {entry!r}"[:300])
    families = listed.get("familles_marqueurs")
    if not isinstance(families, dict) or set(families) != set(P1_MARKERS):
        return problems + [f"familles_marqueurs: exactly {list(P1_MARKERS)} are required"]
    for marker, codes in families.items():
        if not isinstance(codes, dict):
            problems.append(f"familles_marqueurs.{marker}: a mapping of family codes is required")
            continue
        for code, entry in codes.items():
            if not (isinstance(code, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", code) and isinstance(entry, dict)
                    and all(isinstance(entry.get(k), str) and entry[k].strip() for k in P1_REQUIRED["famille"])):
                problems.append(f"familles_marqueurs.{marker}.{code}: family not motivated"[:300])
    expected = listed.get("marqueurs_attendus")
    if not isinstance(expected, dict) or set(expected) - set(P1_MARKERS):
        return problems + ["marqueurs_attendus: one mapping per marker is required"]
    for marker, by_family in expected.items():
        for code, by_file in (by_family or {}).items():
            if code not in (families.get(marker) or {}):
                problems.append(f"marqueurs_attendus.{marker}: unknown family {code!r}")
            elif not (isinstance(by_file, dict) and by_file and all(
                    isinstance(f, str) and f.startswith("tests/") and f.endswith(".py") and isinstance(n, int) and n > 0
                    for f, n in by_file.items())):
                problems.append(f"marqueurs_attendus.{marker}.{code}: counts per tests/ file required")
    return problems


def p1_selection(listed, cell=CELL) -> list:
    common = listed.get("lexicale", {})
    own = listed.get("par_cellule", {}).get(cell, {})
    return ([f"--ignore=v4/tests/{e['fichier']}" for e in common.get("ignore", []) + own.get("ignore", [])]
            + [f"--deselect=v4/{e['noeud']}" for e in common.get("deselect", []) + own.get("deselect", [])])


def marker_problems(collected: dict, listed) -> tuple:
    """Judge the marker inventory written by ``p1_marker_plugin`` (before any deselection): every marked item carries
    ONE mark of its marker with ONE positional argument, a family code of the list, no keyword; no item carries both
    markers; the counts per family and file are EXACTLY ``marqueurs_attendus``. Returns (problems, counts)."""
    problems, counts = [], {marker: {} for marker in P1_MARKERS}
    families = listed.get("familles_marqueurs") or {}
    markers = collected.get("markers") or {}
    both = set(markers.get("posix_only") or {}) & set(markers.get("windows_only") or {})
    if both:
        problems.append(f"items carrying both markers: {sorted(both)[:10]}")
    for marker in P1_MARKERS:
        for node, marks in sorted((markers.get(marker) or {}).items()):
            if len(marks) != 1 or len(marks[0].get("args") or []) != 1 or marks[0].get("kwargs"):
                problems.append(f"{marker} on {node}: exactly one mark with one family code, no keyword")
                continue
            code = marks[0]["args"][0]
            if code not in (families.get(marker) or {}):
                problems.append(f"{marker} on {node}: unknown family {code!r}")
                continue
            by_file = counts[marker].setdefault(code, {})
            module = node.split("::", 1)[0]
            by_file[module] = by_file.get(module, 0) + 1
    expected = {marker: listed.get("marqueurs_attendus", {}).get(marker) or {} for marker in P1_MARKERS}
    if counts != expected:
        problems.append("marker inventory differs from marqueurs_attendus: "
                        + json.dumps({"measured": counts, "expected": expected}, sort_keys=True)[:1500])
    return problems, counts


def deselection_explained(node: str, marked, listed_nodes) -> bool:
    """A deselected item is explained by its marker (``posix_only``, or ``slow`` as on every P1 gate) or by a node of
    the list, which pytest's ``--deselect`` matches as a PREFIX of the node id (so does this check)."""
    return node in marked or any(node.startswith(entry) for entry in listed_nodes)


def collection_errors(junit: Path) -> int:
    """Cases of a JUnit report that are a module's collection error (no item behind them)."""
    return sum(1 for case in ET.parse(junit).getroot().iter("testcase")
               if not case.get("classname") and (case.find("error") is not None or case.find("failure") is not None))


def residual_by_cause(junit: Path) -> dict:
    """The failing cases of a P1 JUnit, by file and by cause of the W1 classifier (``tools/w1/causes.py``)."""
    out = collections.defaultdict(collections.Counter)
    for case in ET.parse(junit).getroot().iter("testcase"):
        for tag in ("failure", "error"):
            element = case.find(tag)
            if element is not None:
                module = next((p for p in (case.get("classname") or "").split(".") if p.startswith("test_")), "?")
                out[module + ".py"][causes.classify((element.get("message") or "") + "\n" + (element.text or ""))] += 1
                break
    return {name: dict(counter) for name, counter in sorted(out.items(), key=lambda item: -sum(item[1].values()))}


# ---------------------------------------------------------------- stores (pure part, tested)
def physical_inventory(root: Path) -> dict:
    """Every entry under ``root``, by its BYTES: relative path -> kind, size and SHA-256 (a link is named as such)."""
    out = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            out[rel] = {"kind": "link"}
        elif path.is_file():
            out[rel] = {"kind": "file", "size": path.stat().st_size, "sha256": sha256(path)}
        elif path.is_dir():
            out[rel] = {"kind": "dir"}
        else:
            out[rel] = {"kind": "other"}
    return out


def store_digest(store: Path) -> dict:
    """Identity and logical content of a SQLite store, read from a COPY (the copy may be recovered, never the store):
    every row of every ordinary table, in rowid order (the definition of ``store_logical`` of 4.1.0, stdlib only),
    plus the schema facts an independent reader sees (tables of ``sqlite_master``, ``user_version``)."""
    with tempfile.TemporaryDirectory(prefix="w7-store-digest-") as scratch:
        for name in ("store.sqlite3", "store.sqlite3-wal", "store.sqlite3-shm"):
            if (store / name).is_file():
                shutil.copyfile(store / name, Path(scratch) / name)
        connection = sqlite3.connect(str(Path(scratch) / "store.sqlite3"))
        try:
            digest, tables, own = hashlib.sha256(), {}, {}
            names = [row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND sql NOT LIKE 'CREATE VIRTUAL%' ORDER BY name")]
            for table in names:
                digest.update(table.encode())
                one = hashlib.sha256()
                tables[table] = 0
                for row in connection.execute('SELECT * FROM "%s" ORDER BY rowid' % table.replace('"', '""')):
                    raw = repr(row).encode()
                    digest.update(raw)
                    one.update(raw)
                    tables[table] += 1
                own[table] = one.hexdigest()
            identity = None
            for row in connection.execute("SELECT * FROM store_metadata"):
                if row and row[0] == "metadata":
                    identity = json.loads(row[1]).get("store_instance_id")
            master = connection.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            return {"store_instance_id": identity, "logical_sha256": digest.hexdigest(), "tables": tables,
                    "table_sha256": own, "master_tables": master, "user_version": version}
        finally:
            connection.close()


SCAN_KEYS = ("backend", "facts_valid", "forgotten_24h", "live_total", "malformed_lines", "truncated_tail")


def offline_readonly_problems(before: dict, after: dict, product: dict, offline: dict, expected: dict) -> list:
    """D10 offline: the bail refuses with the product as it is; the ported open reads the closed store with the
    schema and data an independent reader sees (``expected``: master_tables, user_version, facts), scan_sqlite agrees,
    and the store is PHYSICALLY unchanged (every file, by bytes; nothing more, nothing less)."""
    problems = []
    if not before or any(entry["kind"] != "file" for entry in before.values()):
        problems.append(f"store inventory empty or not made of plain files: {before}")
    if before != after:
        changed = sorted(set(before) ^ set(after) | {k for k in before if k in after and before[k] != after[k]})
        problems.append(f"store changed physically: {changed}")
    if not (product.get("code") == "readonly_open_unqualified_platform" and "read" not in product
            and not product.get("error")):
        problems.append(f"the bail did not refuse: {product}")
    want = {"tables": expected.get("master_tables"), "user_version": expected.get("user_version")}
    if offline.get("error") or offline.get("refused") or offline.get("read") != want \
            or not (isinstance(want["tables"], int) and want["tables"] > 0) \
            or not (isinstance(want["user_version"], int) and want["user_version"] > 0):
        problems.append(f"offline read {offline.get('read')} / error {offline.get('error') or offline.get('refused')}, "
                        f"expected {want}")
    scan = offline.get("scan") or {}
    if set(scan) != set(SCAN_KEYS) or scan.get("backend") != "sqlite" or scan.get("facts_valid") != expected["facts"] \
            or scan.get("live_total") != expected["facts"] or scan.get("malformed_lines") != 0 \
            or scan.get("truncated_tail") is not False or not isinstance(scan.get("forgotten_24h"), int):
        problems.append(f"scan_sqlite {scan}, expected {expected['facts']} valid facts")
    return problems


# ---------------------------------------------------------------- P3 barrier by construction (pure part, tested)
# Codex W7 r2 (B1, rule 4): "no outbound attempt" is proven on the Security log, whose EventRecordID is a monotonic
# sequence: the WFP audit event 5157 ("The Windows Filtering Platform has blocked a connection", subcategory Filtering
# Platform Connection, failures audited by auditpol for the gate, restored after) carries the APPLICATION path. The
# witnesses are copies of curl.exe at UNIQUE paths made for them, each with its own Block rule: an event is the
# witness's by its executable path, never by a pid. Every event between the start of the sequence and the SECOND
# witness (launched only once the first is observed, itself launched only once every preview process has ended) is
# judged; the reading is cumulative and irreversible (an anomaly seen once stays).
AUDIT_SUBCATEGORY = "{0CCE9226-69AE-11D9-BED3-505054503030}"      # Filtering Platform Connection
WFP_BLOCKED = 5157
WFP_DIRECTIONS = {"%%14592": "inbound", "%%14593": "outbound"}
EVENT_NS = "{http://schemas.microsoft.com/win/2004/08/events/event}"


# Codex W7 r3 (B1): every event of the judged range counts, not only the 5157. An event that reports a change of the
# audit policy or a loss of capture fails P3 (Microsoft "Security auditing" event reference, learn.microsoft.com/
# previous-versions/windows/it-pro/windows-10/security/threat-protection/auditing/event-<id>, and the Eventlog
# provider events 1100-1108 of the Security log). Kept: the events of the subcategories Audit Policy Change and
# System Integrity that alter or lose capture, the Eventlog service's own reports, and the stop of the firewall that
# enforces the Block rules. The subcategories whose events are judged are posed by the gate (AUDIT_POSED) and read
# again before the first witness and after the last one.
CAPTURE_ALTERATIONS = {
    1100: "the event logging service has shut down (Eventlog, event-1100)",
    1101: "audit events have been dropped by the transport (Eventlog, event-1101)",
    1102: "the audit log was cleared (Eventlog, event-1102)",
    1104: "the security log is now full (Eventlog, event-1104)",
    1105: "event log automatic backup (Eventlog, event-1105)",
    1108: "the event logging service encountered an error (Eventlog, event-1108)",
    4612: "internal resources for the queuing of audit messages exhausted, some audits lost (System Integrity, event-4612)",
    4715: "the audit policy (SACL) on an object was changed (Audit Policy Change, event-4715)",
    4719: "system audit policy was changed (Audit Policy Change, event-4719)",
    4817: "auditing settings on object were changed (Audit Policy Change, event-4817)",
    4902: "the per-user audit policy table was created (Audit Policy Change, event-4902)",
    4904: "an attempt was made to register a security event source (Audit Policy Change, event-4904)",
    4905: "an attempt was made to unregister a security event source (Audit Policy Change, event-4905)",
    4906: "the CrashOnAuditFail value has changed (Audit Policy Change, event-4906)",
    4907: "auditing settings on object were changed (Audit Policy Change, event-4907)",
    4912: "per user audit policy was changed (Audit Policy Change, event-4912)",
    5025: "the Windows Firewall service has been stopped (Other System Events, event-5025)",
    5034: "the Windows Firewall driver was stopped (Other System Events, event-5034)",
}
AUDIT_POLICY_CHANGE = "{0CCE922F-69AE-11D9-BED3-505054503030}"   # 4715, 4719, 4817, 4902-4907, 4912
SYSTEM_INTEGRITY = "{0CCE9212-69AE-11D9-BED3-505054503030}"      # 4612
# What the gate poses for its window (each kept if already set, added otherwise, restored after).
AUDIT_POSED = {AUDIT_SUBCATEGORY: ("Failure",), AUDIT_POLICY_CHANGE: ("Success",), SYSTEM_INTEGRITY: ("Success", "Failure")}
AUDIT_SHORT = {AUDIT_SUBCATEGORY: "wfp-connection", AUDIT_POLICY_CHANGE: "audit-policy-change",
               SYSTEM_INTEGRITY: "system-integrity"}
AUDIT_SETTINGS = {"No Auditing": (False, False), "Success": (True, False), "Failure": (False, True),
                  "Success and Failure": (True, True)}


def _wfp_event(element) -> dict:
    """One 5157 element, strictly (raises on anything else)."""
    system = element.find(f"{EVENT_NS}System")
    data = {d.get("Name"): (d.text or "") for d in element.iter(f"{EVENT_NS}Data")}
    record = int(system.find(f"{EVENT_NS}EventRecordID").text)
    event_id = int(system.find(f"{EVENT_NS}EventID").text)
    event = {"id": record, "pid": int(data["ProcessID"]), "app": data["Application"].lower(),
             "direction": WFP_DIRECTIONS[data["Direction"]], "dst": data["DestAddress"],
             "dport": int(data["DestPort"]), "protocol": int(data["Protocol"])}
    ipaddress.ip_address(data["DestAddress"])
    ipaddress.ip_address(data["SourceAddress"])
    int(data["SourcePort"])
    if event_id != WFP_BLOCKED or not event["app"].startswith("\\device\\") or record <= 0:
        raise ValueError("not a 5157 event of an application")
    return event


def _events_root(xml_text: str):
    return ET.fromstring("<Events>" + xml_text + "</Events>")


def parse_wfp_events(xml_text: str) -> tuple:
    """The 5157 events of a ``wevtutil qe ... /f:xml`` output, STRICTLY: each with an integer record id, the event id
    5157, an integer process id, an application in NT device form, a known direction, IPv4/IPv6 addresses, integer
    ports and protocol. Returns (events, malformed): nothing is silently skipped."""
    events, malformed = [], []
    try:
        root = _events_root(xml_text)
    except ET.ParseError as exc:
        return [], [f"unparsable event XML: {exc}"]
    for element in root.findall(f"{EVENT_NS}Event"):
        try:
            events.append(_wfp_event(element))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            malformed.append(f"{type(exc).__name__}: {ET.tostring(element, encoding='unicode')[:300]}")
    return events, malformed


def parse_security_events(xml_text: str) -> tuple:
    """EVERY event of a range of the Security log (Codex W7 r3): (records, wfp, malformed) where each record is
    {id, event_id, provider}, the 5157 among them are also parsed strictly into ``wfp``, and an event without an
    integer record id and event id, or a 5157 that is not strictly one, is malformed."""
    records, wfp, malformed = [], [], []
    try:
        root = _events_root(xml_text)
    except ET.ParseError as exc:
        return [], [], [f"unparsable event XML: {exc}"]
    for element in root.findall(f"{EVENT_NS}Event"):
        try:
            system = element.find(f"{EVENT_NS}System")
            provider = system.find(f"{EVENT_NS}Provider")
            record = {"id": int(system.find(f"{EVENT_NS}EventRecordID").text),
                      "event_id": int(system.find(f"{EVENT_NS}EventID").text),
                      "provider": provider.get("Name") if provider is not None else None}
            if record["event_id"] == WFP_BLOCKED:
                wfp.append(_wfp_event(element))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            malformed.append(f"{type(exc).__name__}: {ET.tostring(element, encoding='unicode')[:300]}")
            continue
        records.append(record)
    return records, wfp, malformed


def console_text(data: bytes) -> str:
    """The output of a Windows system tool: UTF-16 (with a byte order mark or NUL high bytes) or UTF-8."""
    if data[:2] == b"\xff\xfe" or (len(data) > 1 and data[1:2] == b"\x00"):
        return data.decode("utf-16-le", errors="replace").lstrip("\ufeff")
    return data.decode("utf-8", errors="replace")


def device_path(path, devices: dict) -> str:
    """``C:\\x\\y.exe`` in the NT device form of the audit (``\\device\\harddiskvolume3\\x\\y.exe``), lower case;
    ``devices`` maps a drive (``C:``) to its device (QueryDosDevice). This is only the EXPECTED form: that it is the
    file's real path is attested separately (``identity_problems``)."""
    text = str(path)
    drive, rest = text[:2].upper(), text[2:]
    if drive not in devices or not rest.startswith("\\"):
        raise ValueError(f"no device for {text}")
    return (devices[drive] + rest).lower()


def file_name(app: str) -> str:
    return str(app).replace("/", "\\").rsplit("\\", 1)[-1].lower()


class AuditLedger:
    """The cumulative, irreversible reading of the 5157 events after ``start`` (a record id taken BEFORE the
    previews): every snapshot is merged; an event seen once is kept; an event that disappears or changes, a
    malformed event, or a log whose oldest record is past ``start`` (wrapped or cleared) is an anomaly that stays."""

    def __init__(self, start: int):
        self.start, self.events, self.anomalies, self.reads = start, {}, [], 0

    def feed(self, events, malformed=(), *, oldest=None):
        self.reads += 1
        self.anomalies += [f"read {self.reads}: {m}" for m in malformed]
        if oldest is None or oldest > self.start + 1:
            self.anomalies.append(f"read {self.reads}: oldest record {oldest} past the start {self.start} "
                                  "(log cleared or wrapped)")
        seen = {}
        for event in events:
            if event["id"] <= self.start:
                continue
            if event["id"] in seen and seen[event["id"]] != event:
                self.anomalies.append(f"read {self.reads}: record {event['id']} twice, differing")
            seen[event["id"]] = event
        for record, event in self.events.items():
            if record not in seen:
                self.anomalies.append(f"read {self.reads}: record {record} seen before is gone")
            elif seen[record] != event:
                self.anomalies.append(f"read {self.reads}: record {record} changed")
        for record, event in seen.items():
            self.events.setdefault(record, event)

    def first(self, app: str):
        ids = sorted(r for r, e in self.events.items() if e["app"] == app)
        return ids[0] if ids else None

    def verdict(self, *, blocked: dict, witnesses: list, target=NET_PROBE_TARGET, complete=None) -> dict:
        """Codex W7 r3: EVERY event of a blocked program of the gate after ``start``, in ANY reading, is an attempt
        (no upper bound: an attempt read after the second witness still fails); an event whose application is no
        known path but whose file name is the one of a watched executable (``python.exe``, ``uv.exe``, ``curl.exe``)
        is an anomaly, never ``unrelated``; each witness must be one outbound TCP drop to the target from its unique
        path, the second after the first; ``complete`` is the proof that no record of the judged range is missing."""
        problems = list(self.anomalies)
        known = set(blocked) | set(witnesses)
        watched = {file_name(app) for app in known}
        attempts = [{**e, "program": blocked[e["app"]]} for r, e in sorted(self.events.items()) if e["app"] in blocked]
        strangers = [e for r, e in sorted(self.events.items()) if e["app"] not in known and file_name(e["app"]) in watched]
        problems += [f"record {e['id']}: application {e['app']} is no known path but has the name of a watched "
                     f"executable" for e in strangers]
        unrelated = sum(1 for e in self.events.values() if e["app"] not in known and file_name(e["app"]) not in watched)
        ids = [self.first(app) for app in witnesses]
        if None in ids or not ids[0] < ids[1]:
            problems.append(f"witnesses not observed in order: {dict(zip(witnesses, ids))}")
            return {"problems": problems, "attempts": attempts, "witness_ids": ids, "unrelated": unrelated,
                    "strangers": strangers}
        for app, record in zip(witnesses, ids):
            event = self.events[record]
            if not (event["direction"] == "outbound" and event["protocol"] == 6 and event["dst"] == target[0]
                    and event["dport"] == target[1]):
                problems.append(f"witness {app}: {event}")
        if complete is not True:
            problems.append(f"the record range from {self.start} is not proven complete: {complete}")
        return {"problems": problems, "attempts": attempts, "witness_ids": ids, "unrelated": unrelated,
                "strangers": strangers}


def range_complete(start: int, end: int, ids) -> bool:
    """Every record id of (start, end] is present exactly once."""
    ids = list(ids)
    return sorted(ids) == list(range(start + 1, end + 1))


def capture_problems(records, malformed, *, start: int, end: int) -> tuple:
    """Codex W7 r3 (B1): the whole range (start, end] of the Security log, every event id: complete (each record
    once), no malformed event, and no event of CAPTURE_ALTERATIONS. Returns (problems, summary)."""
    problems = [f"range: {m}" for m in malformed]
    ids = [r["id"] for r in records]
    complete = range_complete(start, end, ids)
    if not complete:
        missing = sorted(set(range(start + 1, end + 1)) - set(ids))
        problems.append(f"the record range ({start}, {end}] is not complete: {len(ids)} records, missing "
                        f"{missing[:20]}, twice {sorted(i for i in set(ids) if ids.count(i) > 1)[:20]}")
    alterations = [{**r, "meaning": CAPTURE_ALTERATIONS[r["event_id"]]} for r in records
                   if r["event_id"] in CAPTURE_ALTERATIONS]
    problems += [f"record {a['id']}: event {a['event_id']} ({a['meaning']})" for a in alterations]
    by_id = collections.Counter(r["event_id"] for r in records)
    return problems, {"start": start, "end": end, "records": len(records), "complete": complete,
                      "event_ids": dict(sorted(by_id.items())), "alterations": alterations,
                      "judged_ids": sorted(CAPTURE_ALTERATIONS)}


def observe_witness(ledger: AuditLedger, read, app: str, *, max_reads: int, pause) -> int | None:
    """Read (``read()`` -> (events, malformed, oldest)) until the event of ``app`` is in the ledger, at most
    ``max_reads`` times; the barrier is the event itself, never the time spent."""
    for _ in range(max_reads):
        events, malformed, oldest = read()
        ledger.feed(events, malformed, oldest=oldest)
        if ledger.first(app) is not None:
            return ledger.first(app)
        pause()
    return None


def firewall_rule_problems(active, local, programs) -> list:
    """The rules in the EFFECTIVE policy (``-PolicyStore ActiveStore``): exactly one per program, enabled, outbound,
    block, every profile, on exactly that program; a rule present locally but absent from the active policy fails."""
    active = [active] if isinstance(active, dict) else list(active or [])
    local = [local] if isinstance(local, dict) else list(local or [])
    problems = []
    if len(active) != len(programs):
        problems.append(f"{len(active)} active rules for {len(programs)} programs (local: {len(local)})")
    for program in programs:
        rules = [r for r in active if isinstance(r, dict) and str(r.get("Program", "")).lower() == str(program).lower()]
        if len(rules) != 1:
            problems.append(f"{program}: {len(rules)} rules in the active policy")
            continue
        for key, wanted in (("Enabled", "True"), ("Direction", "Outbound"), ("Action", "Block"), ("Profile", "Any")):
            if str(rules[0].get(key)) != wanted:
                problems.append(f"{program}: {key} is {rules[0].get(key)!r}, not {wanted}")
    return problems


def firewall_profile_problems(profiles) -> list:
    """Every profile of the effective policy enabled (so the rules apply)."""
    profiles = [profiles] if isinstance(profiles, dict) else list(profiles or [])
    problems = [] if len(profiles) == 3 else [f"{len(profiles)} firewall profiles, 3 expected"]
    return problems + [f"profile {p.get('Name')} not enabled: {p}" for p in profiles if str(p.get("Enabled")) != "True"]


def audit_setting(csv_text: str, subcategory: str = AUDIT_SUBCATEGORY) -> str | None:
    """The inclusion setting of the subcategory in ``auditpol /get /subcategory:<guid> /r`` (CSV)."""
    rows = [row for row in csv.DictReader(io.StringIO(csv_text.strip())) if row.get("Subcategory GUID")]
    matching = [row for row in rows if row["Subcategory GUID"].upper() == subcategory.upper()]
    return matching[0].get("Inclusion Setting", "").strip() if len(matching) == 1 else None


def audit_posed(previous: dict) -> dict:
    """The settings the gate poses: each previous setting with the flags of AUDIT_POSED added (none removed)."""
    posed = {}
    for guid, required in AUDIT_POSED.items():
        if previous.get(guid) not in AUDIT_SETTINGS:
            raise ValueError(f"unknown audit setting of {guid}: {previous.get(guid)!r}")
        success, failure = AUDIT_SETTINGS[previous[guid]]
        success, failure = success or "Success" in required, failure or "Failure" in required
        posed[guid] = next(text for text, flags in AUDIT_SETTINGS.items() if flags == (success, failure))
    return posed


def audit_state_problems(posed: dict, observed: dict, moment: str) -> list:
    """The audit settings read at ``moment`` must be exactly the ones the gate posed."""
    return [f"{moment}: {AUDIT_SHORT.get(guid, guid)} is {observed.get(guid)!r}, the gate posed {setting!r}"
            for guid, setting in posed.items() if observed.get(guid) != setting]


def closure_problems(job: dict, processes, *, blocked: dict, launched: int) -> list:
    """Codex W7 r3 (B1, effective closure), before the first witness: the Job Object that held every preview (and
    every descendant: no breakaway allowed) has no active process left and held at least the ``launched`` previews;
    and no process of the whole system runs the image of a blocked program (its native image path), nor carries,
    unopenable, the file name of one."""
    problems = []
    if job.get("active") != 0 or job.get("pids"):
        problems.append(f"job: {job.get('active')} active processes {job.get('pids')}")
    if not isinstance(job.get("total"), int) or job["total"] < launched:
        problems.append(f"job: {job.get('total')} processes in all, at least {launched} previews launched in it")
    names = {file_name(app) for app in blocked}
    for proc in processes or ():
        image = (proc.get("image") or "").lower()
        if image in blocked:
            problems.append(f"process {proc.get('pid')} still runs {image}")
        elif not image and file_name(proc.get("exe") or "") in names:
            problems.append(f"process {proc.get('pid')} ({proc.get('exe')}) unopenable, with a watched name")
    if not processes:
        problems.append("no process inventory")
    return problems


def identity_problems(identities: dict, devices: dict) -> list:
    """Codex W7 r3 (B3): for each watched executable (the gate's CPython, uv.exe, the two witnesses), the path given
    to its rule must be its real path: final path by handle (GetFinalPathNameByHandleW, NT form) equal to the audited
    form, the long path equal to the given one (no 8.3 alias), no reparse point (junction, link) on its components,
    a drive known to QueryDosDevice; and the image of a process launched from it (QueryFullProcessImageNameW, native
    form) is that path with the same file identifier (volume + file id)."""
    problems = []
    for given, seen in identities.items():
        try:
            expected = device_path(given, devices)
        except ValueError as exc:
            problems.append(f"{given}: {exc}")
            continue
        found, process = seen.get("file") or {}, seen.get("process") or {}
        if (found.get("final") or "").lower() != expected:
            problems.append(f"{given}: final path {found.get('final')!r} is not the audited {expected!r}")
        if (found.get("long") or "").lower() != str(given).lower():
            problems.append(f"{given}: long path {found.get('long')!r} (8.3 alias or another form)")
        if found.get("reparse"):
            problems.append(f"{given}: reparse points (junction or link) on {found['reparse']}")
        if not found.get("file_id"):
            problems.append(f"{given}: no file identifier")
        if (process.get("image") or "").lower() != expected:
            problems.append(f"{given}: launched image {process.get('image')!r} is not {expected!r}")
        if process.get("file_id") != found.get("file_id"):
            problems.append(f"{given}: launched image file id {process.get('file_id')} != {found.get('file_id')}")
    return problems


# ---------------------------------------------------------------- P6W live read by construction (pure part, tested)
# Codex W7 r2 (B2, rule 4): a refusal is never a success. The closed-list refusals (the writer starting, an incomplete
# pair: refused BEFORE any SQLite open) are only reasons to try again, within a declared bound; the verdict is true only
# if at least one open_readonly returned data equal to the independent reference WHILE the writer was alive, before
# and after that very read.
LIVE_READONLY_REFUSALS = ("store_busy_retry", "store_side_files_incomplete")
LIVE_READONLY_ATTEMPTS = 20
LIVE_READONLY_SECONDS = 60.0
LIVE_PROBE_SECONDS = 300.0         # the bound of one probe, never beyond what remains of LIVE_READONLY_SECONDS


def live_retryable(result: dict) -> bool:
    return "read" not in result and not result.get("error") and result.get("code") in LIVE_READONLY_REFUSALS


def live_attempts(probe, writer_alive, *, clock, pause, max_attempts=LIVE_READONLY_ATTEMPTS,
                  max_seconds=LIVE_READONLY_SECONDS, probe_seconds=LIVE_PROBE_SECONDS) -> list:
    """Probe while the writer runs: each attempt records the writer alive just before and just after it, its duration
    and whether it ENDED within the deadline (Codex W7 r3: ``probe(timeout)`` receives min(what remains, its bound),
    and the deadline is checked after the probe: a read that ends late never counts); a closed-list refusal is retried
    (bounded by ``max_attempts`` and ``max_seconds``); any other outcome, or a late end, stops."""
    attempts, began = [], clock()
    while len(attempts) < max_attempts:
        remaining = max_seconds - (clock() - began)
        if remaining <= 0:
            break
        before = writer_alive()
        opened = clock()
        result = probe(min(remaining, probe_seconds))
        ended = clock()
        attempts.append({"before": before, "result": result, "after": writer_alive(),
                         "seconds": round(ended - opened, 3), "within": ended - began <= max_seconds})
        if not live_retryable(result) or not attempts[-1]["within"]:
            break
        pause()
    return attempts


def live_readonly_problems(attempts, expected: dict, *, writer: dict) -> list:
    """True only with a conforming read during the writer's life, ended within the deadline; refusals alone, up to the
    bound, fail."""
    problems = []
    if not {"store.sqlite3-wal", "store.sqlite3-shm"} <= set(writer.get("files_during") or ()):
        problems.append(f"no WAL pair while the writer ran: {writer.get('files_during')}")
    if not ((writer.get("opened") or {}).get("facts") == (writer.get("closed") or {}).get("facts") == expected["facts"]
            and writer.get("exit") == 0):
        problems.append(f"the writer's own account is not the expected one: {writer}")
    want = {"tables": expected.get("master_tables"), "user_version": expected.get("user_version")}
    attempts = list(attempts or [])
    if not 0 < len(attempts) <= LIVE_READONLY_ATTEMPTS:
        problems.append(f"{len(attempts)} live attempts (bound {LIVE_READONLY_ATTEMPTS})")
    conforming = [a for a in attempts if a.get("before") is True and a.get("after") is True and a.get("within") is True
                  and not a["result"].get("error") and a["result"].get("read") == want]
    for index, attempt in enumerate(attempts):
        if attempt not in conforming and not live_retryable(attempt["result"]):
            problems.append(f"attempt {index}: {attempt}")
    if not conforming:
        problems.append(f"no live read equal to {want} while the writer was alive "
                        f"({[a['result'].get('code') or 'read' for a in attempts]})")
    return problems

# ---------------------------------------------------------------- P5W (pure part, tested)
# The inventory doctor gives inside the Windows apply (run 46925970216): the areas, never a FAIL among them.
P5W_DOCTOR_AREAS = frozenset({
    "token", "backup-key", "local-runtime", "sqlite-runtime", "server", "security", "ready", "capabilities",
    "relay-artifact", "server-runtime", "encoder-runtime", "store-profile", "server-sqlite-runtime", "brief-tokenizer",
    "mutation-policy", "service", "store", "backup", "storage", "backup_capacity", "relay-journals", "journal_size",
    *(f"client:{key}" for key in P5W_CLIENTS),
    *(f"connection:{key}" for key in ("claude-code", "claude-desktop", "codex", "vscode", "cursor", "antigravity",
                                      "gemini-cli", "grok", "zed", "devin", "windsurf"))})


def p5w_apply_problems(result: dict, *, bound: float) -> list:
    """The Windows apply without a manager: its plan, its temporary foreground child (its own /ready, the relay,
    the stop by CTRL_BREAK_EVENT with code 0 within the bound, lease free, no process left, port free), the next step,
    and doctor's whole expected inventory with 0 FAIL (absent or empty is a failure)."""
    problems = []
    steps, stop = result.get("steps") or {}, result.get("foreground_stop") or {}
    if not (result.get("ok") is True and isinstance(result.get("stamp"), str)
            and (steps.get("service") or {}).get("created") is False
            and (steps.get("service") or {}).get("mode") == "foreground"):
        problems.append(f"apply: {({k: result.get(k) for k in ('ok', 'code', 'error', 'stage')})}")
    responder = result.get("responder") or {}
    if not (responder.get("same_process") is True and responder.get("identified") is True):
        problems.append(f"responder: {responder}")
    if (result.get("relay") or {}).get("connected") is not True:
        problems.append(f"relay: {result.get('relay')}")
    wanted = {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
              "active_processes": 0, "port": "free", "writer_lease": "free"}
    if {k: stop.get(k) for k in wanted} != wanted or not isinstance(stop.get("seconds"), (int, float)) \
            or isinstance(stop.get("seconds"), bool) or not 0 <= stop["seconds"] <= bound:
        problems.append(f"temporary stop: {stop}")
    if (result.get("next_step") or {}).get("command") != "memory-os-admin serve --profile lexical":
        problems.append(f"next step: {result.get('next_step')}")
    doctor = result.get("doctor")
    if not isinstance(doctor, list) or not doctor or not all(isinstance(c, dict) for c in doctor):
        problems.append(f"doctor absent or empty: {doctor!r}"[:300])
    else:
        areas = [c.get("area") for c in doctor]
        if sorted(areas) != sorted(P5W_DOCTOR_AREAS):
            problems.append(f"doctor inventory: missing {sorted(P5W_DOCTOR_AREAS - set(areas))}, extra "
                            f"{sorted(set(areas) - P5W_DOCTOR_AREAS)}, twice {sorted(a for a in set(areas) if areas.count(a) > 1)}")
        bad = [c for c in doctor if c.get("status") not in ("PASS", "WARN")]
        if bad:
            problems.append(f"doctor not PASS/WARN: {bad}"[:600])
    return problems


def p5w_serve_problems(host: dict, *, commit, version: str, bound: float, signal_stop_exit: int = 0) -> list:
    """serve in the background: /ready AUTHENTICATED with this version, this run's commit and the lexical profile;
    /ready and /health WITHOUT the token refused (401); uninstall refused while it serves; CTRL_BREAK_EVENT ends it
    with the documented code 0 within the bound, port free, nothing killed."""
    problems = []
    payload = host.get("ready_payload") or {}
    if not (host.get("console_window") is True and host.get("ready") is True and payload.get("ready") is True
            and payload.get("version") == version and bool(commit) and payload.get("commit") == commit
            and host.get("ready_profile") == "lexical"):
        problems.append(f"ready: {({k: host.get(k) for k in ('console_window', 'ready', 'ready_payload', 'ready_profile')})}"
                        f", expected version {version} and commit {commit}")
    for key in ("ready_unauthenticated", "health_unauthenticated"):
        if host.get(key) != 401:
            problems.append(f"{key} = {host.get(key)!r}, not 401")
    serving = host.get("uninstall_while_serving") or {}
    if not (serving.get("rc") == 1 and (serving.get("out") or {}).get("blocker_codes") == ["uninstall_serve_running"]):
        problems.append(f"uninstall while serving: {serving}"[:400])
    seconds = host.get("stop_seconds")
    if not (host.get("exit_code") == signal_stop_exit == 0 and isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
            and 0 <= seconds <= bound and host.get("port_listening_after_stop") is False
            and not host.get("killed_at_the_end")):
        problems.append(f"stop: {({k: host.get(k) for k in ('exit_code', 'stop_seconds', 'port_listening_after_stop', 'killed_at_the_end')})}")
    return problems


# ---------------------------------------------------------------- P4, P8BW readers (pure part, tested)
def d12_control_problems(bare: dict) -> list:
    """The D12 control: without the launcher, -I -S fails on EXACTLY the expected import, nothing else."""
    if bare.get("rc") == 1 and "ModuleNotFoundError: No module named 'win32api'" in (bare.get("err") or ""):
        return []
    return [f"the control did not fail on the pywin32 import: {bare}"]


P8BW_SAME_KEYS = ("rankings", "facts", "facts_sha256", "store_instance_id", "marker")


def p8bw_same_problems(same) -> list:
    """Both moments (opened, restored), each with exactly the five comparisons, every one true."""
    if not isinstance(same, dict) or set(same) != {"opened", "restored"}:
        return [f"comparisons missing: {same!r}"[:300]]
    return [f"{moment}: {values}" for moment, values in sorted(same.items())
            if not isinstance(values, dict) or set(values) != set(P8BW_SAME_KEYS)
            or not all(values[k] is True for k in P8BW_SAME_KEYS)]


def revocation_only(old: bytes, new: bytes) -> bool:
    """The ONLY quickstart journal rewrite admitted (4.1.1 ``revocation_seule``, as ``linux_cell.py``): records go from
    not revoked to ``revoked: true`` with an author; nothing else is added, removed or changed."""
    try:
        a, b = json.loads(old), json.loads(new)
    except (TypeError, ValueError):
        return False
    if not (isinstance(a, dict) and isinstance(b, dict) and isinstance(a.get("records"), list)
            and isinstance(b.get("records"), list) and len(a["records"]) == len(b["records"])):
        return False
    if {k: v for k, v in a.items() if k != "records"} != {k: v for k, v in b.items() if k != "records"}:
        return False
    revoked = 0
    for old_record, new_record in zip(a["records"], b["records"]):
        if old_record == new_record:
            continue
        rest = lambda d: {k: v for k, v in d.items() if k not in ("revoked", "revoked_by")}  # noqa: E731
        if not (isinstance(old_record, dict) and isinstance(new_record, dict) and not old_record.get("revoked")
                and new_record.get("revoked") is True and new_record.get("revoked_by")
                and rest(old_record) == rest(new_record)):
            return False
        revoked += 1
    return revoked > 0


def uninstall_unexpected(before: dict, after: dict, *, created: set, logs_prefix: dict, journals_ok) -> list:
    """Paths of HOME the uninstall changed outside its protocol: only the client files the install created (and their
    emptied folders), the uninstall journal, logs appended or new, and quickstart journals revoked field by field."""
    unexpected = []
    for rel in sorted(set(before) | set(after)):
        old, new = before.get(rel), after.get(rel)
        if old == new:
            continue
        if new is None and (rel in created or any(c.startswith(rel + "/") for c in created)):
            continue
        if old is None and rel.startswith(".local/state/memory-os/uninstall"):
            continue
        if rel in logs_prefix and new is not None and logs_prefix[rel](rel):
            continue
        if old is None and "/logs/" in rel and rel.startswith(".local/state/memory-os/"):
            continue
        if new is not None and journals_ok(rel):
            continue
        unexpected.append({"path": rel, "before": old, "after": new})
    return unexpected


def free_port() -> int:
    while True:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port not in FORBIDDEN_PORTS:
            return port


# ---------------------------------------------------------------- Windows primitives of P3 (ctypes, the runner only)
# Codex W7 r3: the identity of the watched executables (B3) and the effective closure of the previews (B1). Only the
# Run methods that wrap them call them; the portable tests replace those methods (they never reach ctypes).
CREATE_SUSPENDED = 0x00000004
CLOSURE_READS = 40                 # readings of the previews' Job Object, 0.5 s apart, until it has no active process


class Win32:
    FILE_READ_ATTRIBUTES, FILE_SHARE_ALL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS = 0x80, 0x7, 3, 0x02000000
    VOLUME_NAME_NT, FILE_ID_INFO_CLASS, INVALID_FILE_ATTRIBUTES, FILE_ATTRIBUTE_REPARSE_POINT = 0x2, 18, 0xFFFFFFFF, 0x400
    PROCESS_TERMINATE, PROCESS_SET_QUOTA, PROCESS_QUERY_LIMITED_INFORMATION = 0x0001, 0x0100, 0x1000
    THREAD_SUSPEND_RESUME, TH32CS_SNAPPROCESS, TH32CS_SNAPTHREAD, PROCESS_NAME_NATIVE = 0x0002, 0x2, 0x4, 0x1
    JOB_BASIC_ACCOUNTING, JOB_BASIC_PROCESS_ID_LIST = 1, 3

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self.ctypes, self.w = ctypes, w
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        H, D, B = w.HANDLE, w.DWORD, w.BOOL

        class FileIdInfo(ctypes.Structure):
            _fields_ = [("VolumeSerialNumber", ctypes.c_ulonglong), ("FileId", ctypes.c_ubyte * 16)]

        class ThreadEntry(ctypes.Structure):
            _fields_ = [("dwSize", D), ("cntUsage", D), ("th32ThreadID", D), ("th32OwnerProcessID", D),
                        ("tpBasePri", w.LONG), ("tpDeltaPri", w.LONG), ("dwFlags", D)]

        class ProcessEntry(ctypes.Structure):
            _fields_ = [("dwSize", D), ("cntUsage", D), ("th32ProcessID", D), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", D), ("cntThreads", D), ("th32ParentProcessID", D), ("pcPriClassBase", w.LONG),
                        ("dwFlags", D), ("szExeFile", w.WCHAR * 260)]

        class JobAccounting(ctypes.Structure):
            _fields_ = [("TotalUserTime", w.LARGE_INTEGER), ("TotalKernelTime", w.LARGE_INTEGER),
                        ("ThisPeriodTotalUserTime", w.LARGE_INTEGER), ("ThisPeriodTotalKernelTime", w.LARGE_INTEGER),
                        ("TotalPageFaultCount", D), ("TotalProcesses", D), ("ActiveProcesses", D),
                        ("TotalTerminatedProcesses", D)]

        class JobPids(ctypes.Structure):
            _fields_ = [("NumberOfAssignedProcesses", D), ("NumberOfProcessIdsInList", D),
                        ("ProcessIdList", ctypes.c_size_t * 512)]

        self.FileIdInfo, self.ThreadEntry, self.ProcessEntry = FileIdInfo, ThreadEntry, ProcessEntry
        self.JobAccounting, self.JobPids = JobAccounting, JobPids
        for name, args, res in (
                ("CreateFileW", [w.LPCWSTR, D, D, w.LPVOID, D, D, H], H),
                ("GetFinalPathNameByHandleW", [H, w.LPWSTR, D, D], D),
                ("GetFileInformationByHandleEx", [H, ctypes.c_int, w.LPVOID, D], B),
                ("GetLongPathNameW", [w.LPCWSTR, w.LPWSTR, D], D),
                ("GetFileAttributesW", [w.LPCWSTR], D),
                ("CloseHandle", [H], B),
                ("OpenProcess", [D, B, D], H),
                ("QueryFullProcessImageNameW", [H, D, w.LPWSTR, ctypes.POINTER(D)], B),
                ("CreateToolhelp32Snapshot", [D, D], H),
                ("Thread32First", [H, ctypes.POINTER(ThreadEntry)], B),
                ("Thread32Next", [H, ctypes.POINTER(ThreadEntry)], B),
                ("Process32FirstW", [H, ctypes.POINTER(ProcessEntry)], B),
                ("Process32NextW", [H, ctypes.POINTER(ProcessEntry)], B),
                ("OpenThread", [D, B, D], H),
                ("ResumeThread", [H], D),
                ("CreateJobObjectW", [w.LPVOID, w.LPCWSTR], H),
                ("AssignProcessToJobObject", [H, H], B),
                ("QueryInformationJobObject", [H, ctypes.c_int, w.LPVOID, D, ctypes.POINTER(D)], B)):
            function = getattr(k, name)
            function.argtypes, function.restype = args, res
        self.invalid = ctypes.c_void_p(-1).value

    def _error(self, what):
        return OSError(f"{what}: {self.ctypes.WinError(self.ctypes.get_last_error())}")

    def _handle(self, value, what):
        if value in (None, 0, self.invalid):
            raise self._error(what)
        return value

    def _open_file(self, path):
        return self._handle(self.k.CreateFileW(str(path), self.FILE_READ_ATTRIBUTES, self.FILE_SHARE_ALL, None,
                                               self.OPEN_EXISTING, self.FILE_FLAG_BACKUP_SEMANTICS, None),
                            f"CreateFileW({path})")

    def _file_id(self, handle) -> str:
        info = self.FileIdInfo()
        if not self.k.GetFileInformationByHandleEx(handle, self.FILE_ID_INFO_CLASS, self.ctypes.byref(info),
                                                   self.ctypes.sizeof(info)):
            raise self._error("GetFileInformationByHandleEx(FileIdInfo)")
        return f"{info.VolumeSerialNumber:016x}:{bytes(info.FileId).hex()}"

    def file_id(self, path) -> str:
        handle = self._open_file(path)
        try:
            return self._file_id(handle)
        finally:
            self.k.CloseHandle(handle)

    def file_identity(self, path) -> dict:
        """The final path by handle (NT form), the file id, the long path, and every component that is a reparse
        point (junction, symbolic link, mount point)."""
        text = str(path)
        handle = self._open_file(text)
        try:
            buffer = self.ctypes.create_unicode_buffer(32768)
            size = self.k.GetFinalPathNameByHandleW(handle, buffer, 32768, self.VOLUME_NAME_NT)
            if not 0 < size < 32768:
                raise self._error(f"GetFinalPathNameByHandleW({text})")
            final, file_id = buffer.value, self._file_id(handle)
        finally:
            self.k.CloseHandle(handle)
        buffer = self.ctypes.create_unicode_buffer(32768)
        size = self.k.GetLongPathNameW(text, buffer, 32768)
        if not 0 < size < 32768:
            raise self._error(f"GetLongPathNameW({text})")
        reparse, parts = [], text.split("\\")
        for index in range(2, len(parts) + 1):                 # C:\a, C:\a\b, ... the file itself
            component = "\\".join(parts[:index])
            attributes = self.k.GetFileAttributesW(component)
            if attributes == self.INVALID_FILE_ATTRIBUTES:
                raise self._error(f"GetFileAttributesW({component})")
            if attributes & self.FILE_ATTRIBUTE_REPARSE_POINT:
                reparse.append(component)
        return {"final": final, "file_id": file_id, "long": buffer.value, "reparse": reparse}

    def process_image(self, pid: int) -> str | None:
        """The native image path (``\\Device\\HarddiskVolumeN\\...``) of a process, None if it cannot be opened."""
        handle = self.k.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle in (None, 0, self.invalid):
            return None
        try:
            buffer, size = self.ctypes.create_unicode_buffer(32768), self.w.DWORD(32768)
            if not self.k.QueryFullProcessImageNameW(handle, self.PROCESS_NAME_NATIVE, buffer, self.ctypes.byref(size)):
                return None
            return buffer.value
        finally:
            self.k.CloseHandle(handle)

    def resume(self, pid: int) -> int:
        """Resume every thread of a process started suspended (a new process has one): their number."""
        snapshot = self._handle(self.k.CreateToolhelp32Snapshot(self.TH32CS_SNAPTHREAD, 0), "CreateToolhelp32Snapshot")
        resumed = 0
        try:
            entry = self.ThreadEntry()
            entry.dwSize = self.ctypes.sizeof(entry)
            more = self.k.Thread32First(snapshot, self.ctypes.byref(entry))
            while more:
                if entry.th32OwnerProcessID == pid:
                    thread = self._handle(self.k.OpenThread(self.THREAD_SUSPEND_RESUME, False, entry.th32ThreadID),
                                          "OpenThread")
                    try:
                        if self.k.ResumeThread(thread) == 0xFFFFFFFF:
                            raise self._error("ResumeThread")
                        resumed += 1
                    finally:
                        self.k.CloseHandle(thread)
                more = self.k.Thread32Next(snapshot, self.ctypes.byref(entry))
        finally:
            self.k.CloseHandle(snapshot)
        if not resumed:
            raise OSError(f"no thread of process {pid} to resume")
        return resumed

    def create_job(self):
        """A Job Object without any limit: no breakaway allowed, so every descendant of a process assigned to it
        stays in it; nothing is killed when it closes."""
        return self._handle(self.k.CreateJobObjectW(None, None), "CreateJobObjectW")

    def assign(self, job, pid: int):
        handle = self._handle(self.k.OpenProcess(self.PROCESS_SET_QUOTA | self.PROCESS_TERMINATE
                                                 | self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid), "OpenProcess")
        try:
            if not self.k.AssignProcessToJobObject(job, handle):
                raise self._error("AssignProcessToJobObject")
        finally:
            self.k.CloseHandle(handle)

    def job_state(self, job) -> dict:
        accounting, pids = self.JobAccounting(), self.JobPids()
        for klass, value in ((self.JOB_BASIC_ACCOUNTING, accounting), (self.JOB_BASIC_PROCESS_ID_LIST, pids)):
            if not self.k.QueryInformationJobObject(job, klass, self.ctypes.byref(value), self.ctypes.sizeof(value),
                                                    None):
                raise self._error(f"QueryInformationJobObject({klass})")
        return {"active": accounting.ActiveProcesses, "total": accounting.TotalProcesses,
                "terminated": accounting.TotalTerminatedProcesses,
                "pids": [int(pids.ProcessIdList[i]) for i in range(min(pids.NumberOfProcessIdsInList, 512))]}

    def process_images(self) -> list:
        """Every process of the system: pid, file name (Toolhelp) and native image path (None if unopenable)."""
        snapshot = self._handle(self.k.CreateToolhelp32Snapshot(self.TH32CS_SNAPPROCESS, 0), "CreateToolhelp32Snapshot")
        out = []
        try:
            entry = self.ProcessEntry()
            entry.dwSize = self.ctypes.sizeof(entry)
            more = self.k.Process32FirstW(snapshot, self.ctypes.byref(entry))
            while more:
                image = self.process_image(entry.th32ProcessID)
                out.append({"pid": entry.th32ProcessID, "exe": entry.szExeFile,
                            "image": image.lower() if image else None})
                more = self.k.Process32NextW(snapshot, self.ctypes.byref(entry))
        finally:
            self.k.CloseHandle(snapshot)
        return out

    def spawn(self, argv, *, job=None, **popen):
        """Start ``argv`` SUSPENDED, assign it to ``job`` (if any) before it runs a single instruction, then resume
        it: no descendant can escape the job."""
        process = subprocess.Popen(argv, creationflags=popen.pop("creationflags", 0) | CREATE_SUSPENDED, **popen)
        try:
            if job is not None:
                self.assign(job, process.pid)
            return process
        except BaseException:
            process.kill()               # never started: a suspended child of this gate
            process.wait()
            raise

    def launch_identity(self, argv, timeout=120) -> dict:
        """Launch ``argv`` suspended, read the native image path of the process and the file id of that image, then
        resume it and wait for it."""
        process = self.spawn([str(a) for a in argv], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        try:
            image = self.process_image(process.pid)
            file_id = self.file_id("\\\\?\\GLOBALROOT" + image) if image else None
            resumed = self.resume(process.pid)
        except BaseException:
            process.kill()
            process.wait()
            raise
        return {"image": image.lower() if image else None, "file_id": file_id, "resumed_threads": resumed,
                "rc": process.wait(timeout=timeout)}


_WIN32 = []


def win32() -> Win32:
    if not _WIN32:
        _WIN32.append(Win32())
    return _WIN32[0]


Refused = lc.Refused
sha256 = lc.sha256
inventory = lc.inventory


# ---------------------------------------------------------------- the run (Windows only)
class Run:
    def __init__(self, output: Path, dist: Path, cpython: str, gates, mode: str, p8bw_store: Path | None = None,
                 qualification: dict | None = None, qualification_files: dict | None = None):
        self.output = output.resolve()
        self.cpython, self.gates, self.mode = cpython, gates, mode
        base = Path(os.environ.get("MEMORY_OS_W7_ROOT") or r"C:\mos-w7").resolve()
        self.R = base / ("qual-" + "-".join(g.lower() for g in gates))
        if self.R.exists() or self.output.exists():
            raise Refused("fresh run root and output required; previous evidence is never overwritten")
        self.R.mkdir(parents=True)
        (self.output / "logs").mkdir(parents=True)
        self.report = {"schema_version": 1, "tool": "tools/qualify413/windows_cell.py", "cell": CELL,
                       **report_header(mode), "commit": os.environ.get("GITHUB_SHA"),
                       "run_id": os.environ.get("GITHUB_RUN_ID"), "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
                       "event": os.environ.get("GITHUB_EVENT_NAME"), "ref": os.environ.get("GITHUB_REF"),
                       "gates_requested": list(gates), "qualification": qualification,
                       "runner": {"os": os.environ.get("RUNNER_OS"), "arch": os.environ.get("RUNNER_ARCH"),
                                  "environment": os.environ.get("RUNNER_ENVIRONMENT"),
                                  "image_os": os.environ.get("ImageOS") or os.environ.get("IMAGEOS"),
                                  "image_version": os.environ.get("ImageVersion") or os.environ.get("IMAGEVERSION"),
                                  "windows": platform.version(), "platform": platform.platform()},
                       "gates": {}, "artifacts": {}, "ok": False}
        self.dist = dist.resolve()
        self.p8bw_store = p8bw_store.resolve() if p8bw_store else None
        self.current = None
        self.secrets = []          # values never to be found in any log of the run (the P5W token)
        if qualification_files:    # B-6: the windows-dev verdicts and JUnit files judged, kept with their SHA-256
            evidence = self.output / "windows-dev"
            evidence.mkdir()
            for name, data in sorted(qualification_files.items()):
                (evidence / name).write_bytes(data)
            qualification["windows_dev"]["files"] = {name: hashlib.sha256(data).hexdigest()
                                                     for name, data in sorted(qualification_files.items())}

    # ------------------------------------------------------------ plumbing
    def check(self, name, ok, detail=None):
        entry = {"check": name, "ok": bool(ok), **({"detail": detail} if detail is not None else {})}
        self.report["gates"][self.current]["checks"].append(entry)
        print(("PASS " if ok else "FAIL ") + f"[{self.current}] {name}", flush=True)
        if not ok:
            raise Refused(f"{self.current}: {name}: {json.dumps(detail, default=str)[:2000]}")

    def note(self, key, value):
        self.report["gates"][self.current][key] = value

    def step(self, name, argv, *, env=None, cwd=None, timeout=600, expect=(0,), creationflags=0, job=None):
        """Run one command to its end; with ``job`` (P3), it is started suspended inside that Job Object."""
        log = self.output / "logs" / f"{self.current}-{name}.log"
        argv = [str(part) for part in argv]
        with open(log, "wb") as stream:
            if job is None:
                returncode = subprocess.run(argv, env=env, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                                            stdin=subprocess.DEVNULL, timeout=timeout,
                                            creationflags=creationflags).returncode
            else:
                process = win32().spawn(argv, job=job, env=env, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, creationflags=creationflags)
                try:
                    win32().resume(process.pid)
                    returncode = process.wait(timeout=timeout)
                except BaseException:
                    process.kill()       # as subprocess.run does on a timeout: a preview of this gate
                    process.wait()
                    raise
        text = log.read_text(encoding="utf-8", errors="replace")
        self.report["gates"][self.current].setdefault("steps", {})[name] = {"rc": returncode,
                                                                            "log_sha256": sha256(log)}
        if returncode not in expect:
            raise Refused(f"{self.current}: step {name} exited {returncode} (expected {expect}); "
                          f"see {log.name}: {text[-1500:]}")
        return returncode, text

    last_json = staticmethod(lc.Run.last_json)

    def environment(self, home: Path, tmp: Path, path_dirs=(), **extra) -> dict:
        """An environment rebuilt from nothing: the Windows variables a child needs, a fresh profile (HOME,
        USERPROFILE, APPDATA, LOCALAPPDATA under ``home``), TEMP/TMP, UTF-8 mode, a minimal PATH, then ``extra``."""
        for path in (home / "AppData/Roaming", home / "AppData/Local", tmp):
            path.mkdir(parents=True, exist_ok=True)
        env = {key: os.environ[key] for key in WINDOWS_KEEP if key in os.environ}
        system = env.get("SYSTEMROOT", r"C:\Windows")
        env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData/Roaming"),
                   LOCALAPPDATA=str(home / "AppData/Local"), TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp),
                   PYTHONUTF8="1", PATH=";".join([*map(str, path_dirs), system + r"\System32", system,
                                                  system + r"\System32\WindowsPowerShell\v1.0"]))
        env.update({key: str(value) for key, value in extra.items()})
        return env

    def powershell(self, name, script, *, expect=(0,), timeout=300):
        exe = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        return self.step(name, [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                                script], expect=expect, timeout=timeout)

    # ------------------------------------------------------------ setup
    def setup(self):
        self.current = "setup"
        self.report["gates"]["setup"] = {"checks": []}
        runner = self.report["runner"]
        build = sys.getwindowsversion().build
        runner["build"] = build
        self.check("D6: hosted windows-2025 image (ImageOS win25, Windows Server 2025 build 26100); its version recorded",
                   image_family(runner["image_os"]) == IMAGE_OS and 26100 <= build < 26200
                   and bool(runner["image_version"]), runner)
        sums = (self.dist / "SHA256SUMS").read_text(encoding="utf-8").split("\n")
        declared = {line.split()[1]: line.split()[0] for line in sums if line.strip()}
        wheels = sorted(self.dist.glob("memory_os_ai-*-py3-none-any.whl"))
        sdists = sorted(self.dist.glob("memory_os_ai-*.tar.gz"))
        rebuilt = self.dist / "TRIAL-BUILD.json"      # 4.5.0 (Lot 0): trial_ci.py, trial branch, no artifact
        self.check("one wheel and one sdist REBUILT in this Windows job (trial branch, never a candidate)"
                   if rebuilt.exists() else "one wheel and one sdist of the Linux build job (never rebuilt on Windows)",
                   len(wheels) == 1 and len(sdists) == 1, [p.name for p in self.dist.iterdir()])
        self.wheel, self.sdist = wheels[0], sdists[0]
        for artifact in (self.wheel, self.sdist):
            self.report["artifacts"][artifact.name] = sha256(artifact)
        self.check("artifacts match SHA256SUMS of " + ("this rebuild" if rebuilt.exists() else "the build job"),
                   all(declared.get(name) == digest for name, digest in self.report["artifacts"].items()),
                   {"declared": declared, "measured": self.report["artifacts"]})
        if rebuilt.exists():
            if self.mode != "trial":
                raise Refused("a distribution rebuilt in the job (trial_ci.py) is never qualified")
            self.report["rebuilt_in_this_job"] = json.loads(rebuilt.read_text(encoding="utf-8"))
        self.version = self.wheel.name.split("-")[1]
        self.uv = shutil.which("uv")
        self.uv_env = {**os.environ, "UV_NO_CONFIG": "1", "UV_PYTHON_INSTALL_DIR": str(self.R / "uv-python"),
                       "UV_CACHE_DIR": str(self.R / "uv-cache"), "UV_PYTHON_BIN_DIR": str(self.R / "uv-bin")}
        rc, out = self.step("uv-version", [self.uv, "--version"])
        self.check(f"uv {UV_VERSION} (the resolver of the frozen locks)", out.split()[1] == UV_VERSION, out.strip())
        self.step("cpython-install", [self.uv, "python", "install", "--no-bin", self.cpython], env=self.uv_env,
                  timeout=900)
        rc, out = self.step("cpython-find", [self.uv, "python", "find", self.cpython], env=self.uv_env)
        self.python = Path(out.strip().splitlines()[-1])
        rc, out = self.step("cpython-sqlite", [self.python, "-I", "-c",
                                               "import json,platform,sqlite3,sys; print(json.dumps({'python': "
                                               "platform.python_version(), 'impl': platform.python_implementation(), "
                                               "'sqlite': sqlite3.sqlite_version, 'machine': platform.machine()}))"])
        facts = self.last_json(out)
        loaded = tuple(int(x) for x in facts["sqlite"].split("."))
        self.check(f"E1: CPython {self.cpython} of uv, SQLite >= 3.51.3 read by executing it",
                   facts["python"] == self.cpython and facts["impl"] == "CPython" and loaded >= MIN_SQLITE
                   and self.python.is_relative_to(self.R / "uv-python"), {**facts, "path": str(self.python)})
        self.report["interpreter"] = {**facts, "path": str(self.python)}
        with zipfile.ZipFile(self.wheel) as archive:
            manifest_name = f"memory_os_v4/resources/qualified_runtime_manifest_lexical_{CELL}_v1.json"
            constraints_name = f"memory_os_v4/resources/qualified_runtime_constraints_lexical_{CELL}_v1.txt"
            names = set(archive.namelist())
            self.check(f"the wheel embeds the lock of {CELL}", {manifest_name, constraints_name} <= names,
                       sorted(n for n in names if CELL in n))
            self.manifest = json.loads(archive.read(manifest_name))
            self.constraints_text = archive.read(constraints_name).decode()
        locked = {a["name"]: a["version"] for a in self.manifest["artifacts"]}
        self.report["lock"] = {"packages": len(locked), "colorama": locked.get("colorama"),
                               "pywin32": locked.get("pywin32")}
        self.check(f"D13: the lock of the cell holds {LOCK_PACKAGES} packages, pywin32 312 and no colorama",
                   len(locked) == LOCK_PACKAGES and "colorama" not in locked and locked.get("pywin32") == "312",
                   self.report["lock"])

    def venv(self, name) -> Path:
        """``python -m venv`` of the gate's CPython (as P4): its ``home`` is that installation itself. ``uv venv``
        records uv's minor-version link instead (run 46919811471: base_prefix ``cpython-3.11-…``, a reparse point
        the product rightly refuses to attest)."""
        path = self.R / name
        self.step(f"venv-{name}", [self.python, "-I", "-m", "venv", "--without-pip", path])
        return path

    def uv_install(self, venv: Path, name, *requirements, hashes=False, extra=()):
        argv = [self.uv, "pip", "install", "--python", venv / "Scripts/python.exe", "--only-binary", ":all:",
                "--link-mode", "copy", *extra, *(["--require-hashes"] if hashes else [])]
        self.step(f"install-{name}", [*argv, *requirements], timeout=900,
                  env={**self.uv_env, "UV_PYTHON_DOWNLOADS": "never"})

    def hashed_lock(self) -> Path:
        path = self.R / "cell-lock-hashed.txt"
        if not path.exists():
            path.write_text("".join(f"{a['name']}=={a['version']} "
                                    + " ".join(f"--hash=sha256:{w['sha256']}" for w in a["wheels"]) + "\n"
                                    for a in self.manifest["artifacts"]), encoding="utf-8")
        return path

    # ------------------------------------------------------------ P1
    def p1(self):
        venv = self.venv("p1-lexical")
        self.uv_install(venv, "lock", "-r", self.hashed_lock(), hashes=True)
        self.uv_install(venv, "test-pins", "-r", ROOT / "scripts/qualify_410_pytest_pins.txt", "pytest-asyncio==1.3.0",
                        "ruff==0.17.6", "setuptools==84.2.1", "wheel==0.48.0")
        path = HERE / f"p1_deselection_{CELL}.json"
        if not path.is_file():
            raise Refused(f"P1: no selection list {path.name}")
        listed = json.loads(path.read_text(encoding="utf-8"))
        problems = p1_list_problems(listed)
        own = listed.get("par_cellule", {}).get(CELL, {})
        self.note("selection", {
            "file": path.name, "sha256": sha256(path),
            "ignored_files": len(listed.get("lexicale", {}).get("ignore", [])) + len(own.get("ignore", [])),
            "deselected_nodes": len(listed.get("lexicale", {}).get("deselect", [])) + len(own.get("deselect", [])),
            "of_the_cell": len(own.get("deselect", [])), "expected_skips": len(listed.get("sauts_prevus", [])),
            "marker_expression": P1_MARK_EXPRESSION})
        self.report["artifacts"][path.name] = sha256(path)
        self.check(f"selection list {P1_FORMAT}: this cell, known categories, every entry and family motivated",
                   not problems, problems[:20])
        work = self.R / "p1"
        home, tmp = work / "home", work / "tmp"
        # The system tools of the image, as /usr/bin on the Linux cells: git (Git's cmd directory only, never its
        # bash) and PowerShell 7 (5.1 is in System32); run 46919811471: git and pwsh missing.
        programs = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        tools = [d for d in (programs / "Git/cmd", programs / "PowerShell/7") if d.is_dir()]
        self.note("system_tools", [str(d) for d in tools])
        env = self.environment(home, tmp, [venv / "Scripts", *tools], **lc.P1_VARIABLES,
                               PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in ("v4/src", "v4", "tools/qualify413")))
        for name, argv in (("lint-correctness", ["tests", "v4/src", "v4/tests", "v4/bench", "scripts", "--select", "E9,F"]),
                           ("lint-default", ["tests", "scripts"])):
            self.step(name, [venv / "Scripts/ruff.exe", "check", "--no-cache", *argv], env=env, cwd=ROOT)
        rc, out = self.step("probe", [venv / "Scripts/python.exe", "-B", "-c", lc.P1_PROBE], env=env, cwd=ROOT)
        probe = self.last_json(out)
        self.check("the package imported is that of the SOURCES of the checkout; the distribution is not installed; "
                   "no MEMORY_V4_BUILD_COMMIT", lc.p1_probe_ok(probe, env), probe)
        common = [venv / "Scripts/python.exe", "-B", "-m", "pytest", "-c", "pyproject.toml", "-q", "-p",
                  "no:cacheprovider", "-p", "p1_marker_plugin", "-o", f"faulthandler_timeout={lc.P1_STACK_DUMP_S}",
                  # A collection error is still ONE error case of the JUnit report (the gate requires 0 error); without
                  # this option pytest stops the whole run at collection (run 46917490450: 3 Windows collection errors),
                  # and nothing else is measured.
                  "--continue-on-collection-errors"]
        ignores = [arg for arg in p1_selection(listed) if arg.startswith("--ignore=")]
        collected_json = work / "markers-collected.json"
        self.step("collect-markers", [*common, "--collect-only", f"--basetemp={work / 'collect-basetemp'}", "v4/tests",
                                      "-m", "not slow", *ignores],
                  env={**env, "MEMORY_OS_P1_MARKERS_OUT": str(collected_json)}, cwd=ROOT, timeout=900, expect=(0, 1, 2))
        collected = json.loads(collected_json.read_text(encoding="utf-8"))
        shutil.copyfile(collected_json, self.output / "p1-markers.json")
        self.report["artifacts"]["p1-markers.json"] = sha256(self.output / "p1-markers.json")
        problems, counts = marker_problems(collected, listed)
        self.note("markers", {"collected_not_slow": collected["collected"], "counts": counts,
                              "posix_only": sum(n for f in counts["posix_only"].values() for n in f.values()),
                              "windows_only": sum(n for f in counts["windows_only"].values() for n in f.values())})
        self.check("platform markers: one family code each, motivated in the list; exact inventory per family and file",
                   not problems, problems[:20])
        # The selection goes through an argument file (pytest's @file, one argument per line): as arguments, the
        # 297 node ids exceed the Windows command line (run 46918516281: WinError 206).
        selection_file = work / "p1-selection.args"
        selection_file.write_text("\n".join(p1_selection(listed)) + "\n", encoding="utf-8")
        self.report["artifacts"]["p1-selection.args"] = sha256(selection_file)
        junit_written = work / "p1-junit.xml"
        run_json = work / "p1-run.json"
        rc, _ = self.step("suite", [*common, f"--basetemp={work / 'basetemp'}", f"--junitxml={junit_written}", "-rs",
                                    "v4/tests", "-m", P1_MARK_EXPRESSION, f"@{selection_file}"],
                          env={**env, "MEMORY_OS_P1_MARKERS_OUT": str(run_json)}, cwd=ROOT, timeout=7200, expect=(0, 1))
        if not junit_written.is_file():
            raise Refused(f"P1: pytest wrote no JUnit report (rc={rc}); see logs/P1-suite.log")
        junit = self.output / "p1-junit.xml"
        shutil.copyfile(junit_written, junit)
        self.report["artifacts"]["p1-junit.xml"] = sha256(junit)
        ran = json.loads(run_json.read_text(encoding="utf-8"))
        verdict = lc.judge_p1_junit(junit, listed.get("sauts_prevus", []))
        posix_marked = set((ran.get("markers") or {}).get("posix_only") or {})
        slow = set(ran.get("slow") or [])
        broken = collection_errors(junit)
        listed_nodes = {e["noeud"] for e in listed.get("lexicale", {}).get("deselect", []) + own.get("deselect", [])}
        deselected = set(ran.get("deselected") or [])
        self.note("inventory", {"collected": ran.get("collected"), "deselected": len(deselected),
                                "deselected_by_marker": len(deselected & posix_marked),
                                "deselected_slow": len(deselected & slow - posix_marked),
                                "deselected_by_list_only": len(deselected - posix_marked - slow),
                                "items_run": len(set(ran.get("ran") or [])), "junit_cases": verdict["tests"],
                                "collection_errors": broken})
        self.note("tests", verdict["tests"])
        self.note("expected_skips", verdict["expected_skips"])
        self.note("residual_by_file_and_cause", residual_by_cause(junit))
        stray = sorted(node for node in deselected if not deselection_explained(node, posix_marked | slow, listed_nodes))
        executed = set(ran.get("ran") or [])
        # Items, not JUnit cases: pytest writes a second case for an item whose teardown also errs (run 46923303108).
        self.check("exact inventory: collected items = items run + items deselected, disjoint; every deselection is a "
                   "posix_only or slow item or a node of the list",
                   ran.get("collected") == len(executed) + len(deselected) and not executed & deselected and not stray,
                   {"collected": ran.get("collected"), "run": len(executed), "deselected": len(deselected),
                    "both": sorted(executed & deselected)[:10], "stray": stray[:20]})
        self.check("portable lexical suite from the sources on Windows: pytest exit 0, 0 failure, 0 error",
                   rc == 0 and verdict["tests"] and not verdict["n_failures"] and not verdict["n_errors"],
                   {"rc": rc, **{k: verdict[k] for k in ("tests", "n_failures", "n_errors", "failures", "errors")}})
        self.check("every skip is listed with its reason (an unexpected skip blocks)", not verdict["n_blocking_skips"],
                   verdict["blocking_skips"])

    # ------------------------------------------------------------ P3
    def firewall(self, programs):
        """The DECLARED outbound rules of P3: one Block rule per program (group ``memory-os-w7-p3``, removed by
        ``firewall_off``), every profile enabled; judged in the EFFECTIVE policy (``-PolicyStore ActiveStore``)."""
        rules = "; ".join(f"New-NetFirewallRule -DisplayName '{FIREWALL_GROUP}-{i}' -Group '{FIREWALL_GROUP}' "
                          f"-Direction Outbound -Action Block -Profile Any -Program '{program}' | Out-Null"
                          for i, program in enumerate(programs))
        self.powershell("firewall-on", f"Set-NetFirewallProfile -All -Enabled True; {rules}")
        shape = ("ForEach-Object { $f = $_ | Get-NetFirewallApplicationFilter; [pscustomobject]@{Name = $_.DisplayName; "
                 "Enabled = [string]$_.Enabled; Direction = [string]$_.Direction; Action = [string]$_.Action; "
                 "Profile = [string]$_.Profile; Program = $f.Program} }")
        rc, out = self.powershell("firewall-active-rules", "@(Get-NetFirewallRule -PolicyStore ActiveStore | "
                                  f"Where-Object {{ $_.DisplayName -like '{FIREWALL_GROUP}-*' }} | {shape}) | "
                                  "ConvertTo-Json -Compress")
        active = self.last_json(out)
        rc, out = self.powershell("firewall-local-rules", "@(Get-NetFirewallRule -PolicyStore PersistentStore | "
                                  f"Where-Object {{ $_.DisplayName -like '{FIREWALL_GROUP}-*' }} | {shape}) | "
                                  "ConvertTo-Json -Compress")
        local = self.last_json(out)
        rc, out = self.powershell("firewall-active-profiles", "@(Get-NetFirewallProfile -PolicyStore ActiveStore | "
                                  "ForEach-Object { [pscustomobject]@{Name = $_.Name; Enabled = [string]$_.Enabled} }) "
                                  "| ConvertTo-Json -Compress")
        profiles = self.last_json(out)
        self.note("firewall_rules", {"group": FIREWALL_GROUP, "programs": [str(p) for p in programs],
                                     "active": active, "local": local, "profiles": profiles})
        problems = firewall_rule_problems(active, local, programs) + firewall_profile_problems(profiles)
        self.check("declared outbound Block rules in the EFFECTIVE policy (ActiveStore): one per program (the gate's "
                   "CPython and uv.exe, declared limit, plus the two witnesses), enabled, outbound, every profile; "
                   "every profile enabled", not problems, problems)

    def firewall_off(self):
        """P3-FIX: removes the rules of P3 and proves it (``FIREWALL_OFF_SCRIPT``); any error of PowerShell or of the
        CIM provider, or one rule left in PersistentStore or ActiveStore, exits 1 and ``step`` raises (expect 0)."""
        self.powershell("firewall-off", FIREWALL_OFF_SCRIPT, expect=(0,))

    def capture(self, name, argv, *, timeout=300) -> str:
        """Run a read-only system tool; its output kept under the run root (it may be large), its digest recorded."""
        log = self.R / "p3-logs" / f"{name}.txt"
        log.parent.mkdir(exist_ok=True)
        done = subprocess.run([str(a) for a in argv], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        log.write_bytes(done.stdout + done.stderr)
        self.report["gates"][self.current].setdefault("steps", {})[name] = {"rc": done.returncode,
                                                                            "log_sha256": sha256(log)}
        if done.returncode != 0:
            raise Refused(f"{self.current}: {name} exited {done.returncode}: {log.read_text(errors='replace')[-800:]}")
        return console_text(done.stdout)

    def system(self, *parts) -> Path:
        return Path(os.environ.get("SYSTEMROOT", r"C:\Windows")).joinpath("System32", *parts)

    def audit_get(self, name, subcategory=AUDIT_SUBCATEGORY) -> str | None:
        return audit_setting(self.capture(name, [self.system("auditpol.exe"), "/get", f"/subcategory:{subcategory}",
                                                 "/r"]), subcategory)

    def audit_set(self, name, setting: str, subcategory=AUDIT_SUBCATEGORY):
        success, failure = AUDIT_SETTINGS[setting]
        self.capture(name, [self.system("auditpol.exe"), "/set", f"/subcategory:{subcategory}",
                            "/success:" + ("enable" if success else "disable"),
                            "/failure:" + ("enable" if failure else "disable")])

    def audit_states(self, moment) -> dict:
        """The settings of every subcategory the gate poses (AUDIT_POSED), read now."""
        return {guid: self.audit_get(f"auditpol-{moment}-{AUDIT_SHORT[guid]}", guid) for guid in AUDIT_POSED}

    def latest_record(self, name="security-latest") -> int:
        text = self.capture(name, [self.system("wevtutil.exe"), "qe", "Security", "/c:1", "/rd:true", "/f:xml"])
        found = re.findall(r"<EventRecordID>(\d+)</EventRecordID>", text)
        if len(found) != 1:
            raise Refused(f"P3: no latest record in the Security log: {text[:300]}")
        return int(found[0])

    def security_oldest(self, name) -> int | None:
        info = self.capture(name, [self.system("wevtutil.exe"), "gli", "Security"])
        oldest = re.search(r"oldestRecordNumber:\s*(\d+)", info)
        return int(oldest.group(1)) if oldest else None

    def audit_read(self, start: int):
        """One reading: the 5157 events after ``start`` (strictly parsed) and the oldest record of the log."""
        self.audit_reads = getattr(self, "audit_reads", 0) + 1
        text = self.capture(f"security-5157-{self.audit_reads}", [
            self.system("wevtutil.exe"), "qe", "Security", "/f:xml",
            f"/q:*[System[(EventID={WFP_BLOCKED}) and (EventRecordID>{start})]]"])
        events, malformed = parse_wfp_events(text)
        return events, malformed, self.security_oldest(f"security-info-{self.audit_reads}")

    def audit_range(self, start: int, end: int) -> tuple:
        """EVERY event of (start, end]: (records, 5157 events, malformed) (Codex W7 r3)."""
        return parse_security_events(self.capture("security-range", [
            self.system("wevtutil.exe"), "qe", "Security", "/f:xml",
            f"/q:*[System[(EventRecordID>{start}) and (EventRecordID<={end})]]"]))

    @staticmethod
    def dos_devices(paths) -> dict:
        import ctypes
        out = {}
        for drive in sorted({str(p)[:2].upper() for p in paths}):
            buffer = ctypes.create_unicode_buffer(1024)
            if not ctypes.windll.kernel32.QueryDosDeviceW(drive, buffer, 1024):
                raise Refused(f"P3: QueryDosDevice({drive}) failed")
            out[drive] = buffer.value
        return out

    # The Windows primitives of P3, one method each (the portable tests replace these methods, never ctypes).
    def file_identity(self, path) -> dict:
        return win32().file_identity(path)

    def launch_identity(self, argv) -> dict:
        return win32().launch_identity(argv)

    def job_create(self):
        return win32().create_job()

    def job_state(self, job) -> dict:
        return win32().job_state(job)

    def process_images(self) -> list:
        return win32().process_images()

    def witness_attempt(self, name, curl: Path, env) -> dict:
        log = self.output / "logs" / f"P3-{name}.log"
        with open(log, "wb") as stream:
            done = subprocess.run([str(curl), "-s", "-o", "NUL", "-w", "%{http_code}", "--connect-timeout", "5",
                                   f"https://{NET_PROBE_TARGET[0]}:{NET_PROBE_TARGET[1]}/"], env=env, stdout=stream,
                                  stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=120)
        out = log.read_text(encoding="utf-8", errors="replace").strip()
        self.report["gates"][self.current].setdefault("steps", {})[name] = {"rc": done.returncode, "out": out}
        return {"rc": done.returncode, "out": out}

    def p3_cleanup(self, previous: dict) -> list:
        """Codex W7 r3 (B2): the two restorations are INDEPENDENT (nested finally clauses): the audit settings are
        restored and read back even if removing the firewall rules raised or timed out, each subcategory even if
        another one failed; every error is kept and returned."""
        errors = []
        try:
            try:
                self.firewall_off()
            except Exception as exc:
                errors.append(f"firewall_off: {type(exc).__name__}: {exc}"[:1500])
        finally:
            for guid, setting in previous.items():
                try:
                    self.audit_set(f"auditpol-restore-{AUDIT_SHORT[guid]}", setting, guid)
                except Exception as exc:
                    errors.append(f"audit restore {AUDIT_SHORT[guid]}: {type(exc).__name__}: {exc}"[:1500])
            try:
                restored = self.audit_states("after")
                self.note("audit_restored", restored)
                errors += [f"audit not restored: {AUDIT_SHORT[guid]} is {restored.get(guid)!r} instead of {setting!r}"
                           for guid, setting in previous.items() if restored.get(guid) != setting]
            except Exception as exc:
                errors.append(f"audit read after restore: {type(exc).__name__}: {exc}"[:1500])
        return errors

    def p3(self):
        d = self.R / "p3"
        for sub in ("template", "pinned", "home", "tmp"):
            (d / sub).mkdir(parents=True)
        template, pinned, home = d / "template/memory_os_bootstrap.py", d / "pinned/memory_os_bootstrap.py", d / "home"
        shutil.copyfile(ROOT / "scripts/memory_os_bootstrap.py", template)
        lock = {"constraints": sorted(f"{a['name']}=={a['version']}" for a in self.manifest["artifacts"]),
                "artifacts": [{"name": a["name"], "version": a["version"], "filename": w["filename"], "url": w["url"],
                               "sha256": w["sha256"], "size": w["size"]}
                              for a in self.manifest["artifacts"] for w in a["wheels"]]}
        partial = {"schema_version": 1, "state": "test", "package": "memory-os-ai", "version": self.version,
                   "wheel": {"filename": self.wheel.name, "sha256": self.report["artifacts"][self.wheel.name],
                             "size": self.wheel.stat().st_size, "content_sha256": "0" * 64,
                             "source": "artifact of this CI run (qualification, test state)"},
                   "cells": {CELL: {"lexical": lock}}}
        (d / "partial-pin.json").write_text(json.dumps(partial), encoding="utf-8")
        fill = ("import importlib.util, json, sys\n"
                "template, partial, wheel, out = sys.argv[1:5]\n"
                "spec = importlib.util.spec_from_file_location('bootstrap_template', template)\n"
                "b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)\n"
                "pin = json.loads(open(partial, encoding='utf-8').read())\n"
                "pin['wheel']['content_sha256'] = b.wheel_content_fingerprint(wheel)\n"
                "for cell, profiles in pin['cells'].items():\n"
                "    for profile, lock in profiles.items():\n"
                "        lock['lock_sha256'] = b.lock_fingerprint(cell, profile, lock)\n"
                "text = b.fill_pin(open(template, encoding='utf-8', newline='').read(), pin)\n"
                "open(out, 'xb').write(text.encode('utf-8'))\n"
                "print(json.dumps({'state': pin['state'], 'wheel_sha256': pin['wheel']['sha256']}))\n")
        env = self.environment(home, d / "tmp")
        rc, out = self.step("fill-pin", [self.python, "-I", "-B", "-c", fill, template, d / "partial-pin.json",
                                         self.wheel, pinned], env=env)
        filled = self.last_json(out)
        self.check("TEST pin set by fill_pin of the template copy (wheel of this run)", filled["state"] == "test"
                   and filled["wheel_sha256"] == self.report["artifacts"][self.wheel.name]
                   and sha256(template) == sha256(ROOT / "scripts/memory_os_bootstrap.py"), filled)
        # Codex W7 r2 (B1, rule 4) and r3: the barrier is the Security log's sequence (see AuditLedger), the witnesses
        # are copies of curl.exe at paths made for them only; nothing depends on a delay, a pid or a non-cumulated read.
        witnesses = []
        for index in (1, 2):
            folder = d / f"witness-{index}-{os.urandom(8).hex()}"
            folder.mkdir()
            shutil.copyfile(self.system("curl.exe"), folder / "curl.exe")
            witnesses.append(folder / "curl.exe")
        programs = [self.python, Path(self.uv)]
        devices = self.dos_devices([*programs, *witnesses])
        blocked = {device_path(p, devices): str(p) for p in programs}
        witness_apps = [device_path(w, devices) for w in witnesses]
        # B3 (Codex W7 r3): the path of each rule is the executable's real path, and the image of a process launched
        # from it is that very file (no junction, link or 8.3 alias; same file id).
        launches = {str(programs[0]): [self.python, "-I", "-B", "-c", "pass"], str(programs[1]): [self.uv, "--version"],
                    **{str(w): [w, "--version"] for w in witnesses}}
        identities = {given: {"file": self.file_identity(given), "process": self.launch_identity(argv)}
                      for given, argv in launches.items()}
        self.note("identity", identities)
        problems = identity_problems(identities, devices)
        self.check("identity of the watched executables (the gate's CPython, uv.exe, both witnesses): final path by "
                   "handle = the audited path, long path = the given path (no 8.3 alias), no reparse point (junction, "
                   "link) on any component, drive known to QueryDosDevice; the image of a process launched from each "
                   "is that path with the same file id", not problems, problems)
        previous = self.audit_states("before")
        self.note("audit", {"subcategories": dict(AUDIT_SHORT), "before": previous, "devices": devices,
                            "blocked": blocked, "witnesses": witness_apps})
        if any(setting not in AUDIT_SETTINGS for setting in previous.values()):
            raise Refused(f"P3: the audit settings cannot be read: {previous}")
        posed = audit_posed(previous)
        primary = None
        try:
            for guid, setting in posed.items():
                if setting != previous[guid]:
                    self.audit_set(f"auditpol-enable-{AUDIT_SHORT[guid]}", setting, guid)
            now = self.audit_states("enabled")
            self.check("audit posed for the gate (Filtering Platform Connection failures: the 5157; Audit Policy Change "
                       "success: 4719 and its kin; System Integrity: 4612), read back, restored after the gate",
                       not audit_state_problems(posed, now, "posed"), {"posed": posed, "read": now})
            self.firewall([*programs, *witnesses])
            start = self.latest_record()
            ledger = AuditLedger(start)
            before = inventory(self.R, exclude=("uv-cache", "p3-logs"))
            # B1 (Codex W7 r3, effective closure): every preview starts SUSPENDED inside one Job Object that allows no
            # breakaway, so every descendant stays in it; the witnesses wait until it has no active process.
            job, launched = self.job_create(), []

            def preview(name, script, *options, expect):
                launched.append(name)
                rc, out = self.step(name, [self.python, "-I", "-B", script, "--uv", self.uv, "--venv",
                                           home / ".memory-os/venv", "--work-dir", home / ".memory-os/work", "--json",
                                           *options], env=env, expect=expect, job=job)
                return self.last_json(out)

            # E1 (W3): windows-x86_64-py311 admits only the standalone CPython of uv (route i, --cpython): route (a)
            # (--python) is refused whatever its SQLite (standalone_required, run 46917490450), checked below.
            seen = preview("preview-lexical", pinned, "--profile", "lexical", "--cpython", "3.11", expect=(0,))
            self.check(f"lexical preview accepted, cell {CELL} detected, test pin, wheel of this run",
                       seen.get("ok") is True and seen.get("stage") == "preview" and not seen.get("blocker_codes")
                       and (seen.get("cell") or {}).get("cell_id") == CELL
                       and (seen.get("release") or {}).get("state") == "test"
                       and ((seen.get("release") or {}).get("wheel") or {}).get("sha256")
                       == self.report["artifacts"][self.wheel.name]
                       and (seen.get("lock") or {}).get("profile") == "lexical"
                       and (seen.get("no_write_check") or {}).get("identical") is True,
                       {"blocker_codes": seen.get("blocker_codes"), "cell": seen.get("cell"), "error": seen.get("error")})
            seen = preview("refusal-route-a", pinned, "--profile", "lexical", "--python", self.python, expect=(1,))
            self.check("expected refusal: route (a) on this cell, even the CPython of uv itself (E1, standalone_required)",
                       seen.get("ok") is False and "standalone_required" in (seen.get("blocker_codes") or []),
                       seen.get("blocker_codes"))
            seen = preview("refusal-semantic", pinned, "--profile", "semantic", "--cpython", "3.11", expect=(1,))
            self.check("expected refusal: semantic profile on this cell (profile_not_qualified_on_cell)",
                       seen.get("ok") is False and "profile_not_qualified_on_cell" in (seen.get("blocker_codes") or []),
                       seen.get("blocker_codes"))
            seen = preview("refusal-template-preview", template, "--profile", "lexical", "--cpython", "3.11",
                           expect=(1,))
            self.check("expected refusal: unfilled template (release_pin_unfilled)",
                       seen.get("ok") is False and "release_pin_unfilled" in (seen.get("blocker_codes") or []),
                       seen.get("blocker_codes"))
            seen = preview("refusal-template-apply", template, "--profile", "lexical", "--cpython", "3.11",
                           "--apply", expect=(1,))
            self.check("expected refusal: unfilled template, --apply refused before any write",
                       seen.get("ok") is False and seen.get("code") == "preflight_refused"
                       and str(seen.get("writes") or "").startswith("none by the bootstrap"),
                       {"code": seen.get("code"), "writes": seen.get("writes")})
            after = inventory(self.R, exclude=("uv-cache", "p3-logs"))
            changed = sorted(set(before) ^ set(after) | {k for k in before if k in after and before[k] != after[k]})
            self.check("no write: inventory of the whole disposable root (HOME and TEMP included) identical",
                       before == after, changed[:50])
            job_reads = []
            for _ in range(CLOSURE_READS):
                job_reads.append(self.job_state(job))
                if job_reads[-1].get("active") == 0:
                    break
                time.sleep(0.5)            # a pace between readings of the job, never a verdict
            processes = self.process_images()
            closure = closure_problems(job_reads[-1], processes, blocked=blocked, launched=len(launched))
            names = {file_name(app) for app in blocked}
            self.note("closure", {"job": job_reads[-1], "job_reads": len(job_reads), "launched": launched,
                                  "system_processes": len(processes),
                                  "same_file_names": [p for p in processes if (p.get("image") or "") in blocked
                                                      or file_name(p.get("exe") or "") in names],
                                  "problems": closure})
            # The audit as posed just before the first witness; first witness, observed in the sequence; only then
            # the second; the audit read again after it; then the whole range, every event id, to its end.
            states_before = self.audit_states("before-witness-1")
            read = lambda: self.audit_read(start)          # noqa: E731
            pause = lambda: time.sleep(3)                  # noqa: E731  (a pace between readings, never a verdict)
            attempts = {}
            attempts["witness-1"] = self.witness_attempt("witness-1", witnesses[0], env)
            first = observe_witness(ledger, read, witness_apps[0], max_reads=60, pause=pause)
            if first is not None:
                attempts["witness-2"] = self.witness_attempt("witness-2", witnesses[1], env)
                observe_witness(ledger, read, witness_apps[1], max_reads=60, pause=pause)
            states_after = self.audit_states("after-witnesses")
            events, malformed, oldest = read()                 # a last cumulative reading of the 5157
            ledger.feed(events, malformed, oldest=oldest)
            end = self.latest_record("security-latest-end")
            records, wfp, range_malformed = self.audit_range(start, end)
            ledger.feed(wfp, oldest=self.security_oldest("security-info-range"))
            capture, summary = capture_problems(records, range_malformed, start=start, end=end)
            capture += audit_state_problems(posed, states_before, "before the first witness")
            capture += audit_state_problems(posed, states_after, "after the last witness")
            verdict = ledger.verdict(blocked=blocked, witnesses=witness_apps, complete=summary["complete"])
            self.note("capture", {**summary, "posed": posed, "before_witness_1": states_before,
                                  "after_witnesses": states_after, "problems": capture[:20]})
            self.note("barrier", {"start": start, "end": end, "witness_ids": verdict["witness_ids"],
                                  "reads": ledger.reads, "events": len(ledger.events), "range_records": len(records),
                                  "complete": summary["complete"], "unrelated_events": verdict["unrelated"],
                                  "witness_runs": attempts, "problems": verdict["problems"][:20],
                                  "attempts": verdict["attempts"][:20]})
            self.check("the witnesses' own connections are refused (curl copies at unique paths)",
                       all(a["rc"] != 0 and a["out"].endswith("000") for a in attempts.values()) and len(attempts) == 2,
                       attempts)
            self.check("effective closure before the first witness: the previews' Job Object (no breakaway) has no "
                       "active process and held every preview; no process of the system runs the gate's CPython or "
                       "uv.exe", not closure, closure)
            self.check("capture intact from the start to the end of the range: every record present once, no event of "
                       f"audit change or capture loss ({', '.join(map(str, sorted(CAPTURE_ALTERATIONS)))}); the audit "
                       "as posed by the gate before the first witness and after the last one", not capture, capture[:20])
            self.check("the barrier holds: both witnesses observed in order in the Security log by their unique "
                       "paths, outbound TCP to the target; no 5157 under an unknown path with a watched file name; no "
                       "anomaly in any cumulative reading", not verdict["problems"], verdict["problems"][:20])
            self.check("no outbound attempt of the gate's CPython or uv.exe in ANY reading, whatever its record id",
                       not verdict["attempts"], verdict["attempts"][:20])
        except BaseException as exc:
            primary = exc
            raise
        finally:
            errors = self.p3_cleanup(previous)
            if errors:
                self.note("cleanup_errors", errors)
                first = f"{type(primary).__name__}: {primary}; then " if primary is not None else ""
                raise Refused(f"P3: {first}cleanup failed: " + " | ".join(errors)) from primary

    # ------------------------------------------------------------ P4 + D12
    def install(self):
        venv = self.R / "venv"
        self.step("venv-venv", [self.python, "-I", "-m", "venv", venv])
        python = venv / "Scripts/python.exe"
        pip = [python, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--only-binary",
               ":all:"]
        pip_env = {**os.environ, "PIP_CONFIG_FILE": os.devnull, "PIP_NO_CACHE_DIR": "1"}
        self.step("install-wheel-no-deps", [*pip, "--no-deps", self.wheel], env=pip_env, timeout=900)
        rc, out = self.step("constraints-path", [venv / "Scripts/memory-os-constraints.exe", "lexical"])
        located = Path(out.strip().splitlines()[-1])
        self.check("memory-os-constraints names the lock of this cell from the installed package",
                   located.name == f"qualified_runtime_constraints_lexical_{CELL}_v1.txt"
                   and venv in located.parents and located.read_text(encoding="utf-8") == self.constraints_text,
                   str(located))
        self.step("install-closure", [*pip, "-c", located, f"{self.wheel}[ops,brief]"], env=pip_env, timeout=900)
        self.step("pip-check", [python, "-I", "-m", "pip", "check"], env=pip_env)
        return venv

    def p4(self):
        self.venv_path = venv = self.install()
        python = venv / "Scripts/python.exe"
        probe = ("import importlib.metadata as md, importlib.util, json, os, sys, memory_os_v4\n"
                 "from memory_os_v4.ops import qualified_runtime as q\n"
                 "installed = {d.metadata['Name']: d.version for d in md.distributions()}\n"
                 f"cell = {CELL!r}\n"
                 "print(json.dumps({'package': memory_os_v4.__file__, 'prefix': sys.prefix, 'installed': installed,\n"
                 " 'pythonpath': os.environ.get('PYTHONPATH'),\n"
                 f" 'find_spec': {{m: importlib.util.find_spec(m) is not None for m in {lc.ML_MODULES!r}}},\n"
                 " 'runtime': q.inspect_current(profile='lexical', extras=('ops', 'brief'), cell_id=cell),\n"
                 " 'extra': q.check_no_extra_packages(installed, profile='lexical', extras=('ops', 'brief'), cell_id=cell),\n"
                 " 'extra_admitted': q.check_no_extra_packages(installed, profile='lexical', extras=('ops', 'brief'),\n"
                 "     cell_id=cell, allowed_extra=('memory-os-ai', 'pip', 'setuptools'))}, default=str))\n")
        env = self.environment(self.R / "p4-home", self.R / "p4-tmp")
        rc, out = self.step("probe", [python, "-I", "-B", "-c", probe], cwd=self.R, env=env)
        facts = self.last_json(out)
        self.check("module under the venv's Lib\\site-packages, without PYTHONPATH",
                   Path(facts["package"]).is_relative_to(venv) and "site-packages" in Path(facts["package"]).parts
                   and not facts["pythonpath"], facts["package"])
        self.check("find_spec of the ML = None", not any(facts["find_spec"].values()), facts["find_spec"])
        self.check("versions = lock of the cell", facts["runtime"].get("ok") is True, facts["runtime"].get("mismatches"))
        strict, admitted = facts["extra"], facts["extra_admitted"]
        self.check("E8: no extra package through the _winfs control (venv seeding pip and setuptools declared)",
                   admitted.get("ok") is True and set(strict.get("unexpected") or {}) <= {"pip", "setuptools"}
                   and not strict.get("duplicates") and not strict.get("malformed"),
                   {"unexpected": strict.get("unexpected"), "duplicates": strict.get("duplicates")})
        norm = lambda name: re.sub(r"[-_.]+", "-", name).lower()  # noqa: E731
        installed = {norm(k): v for k, v in facts["installed"].items()}
        locked = {norm(a["name"]): a["version"] for a in self.manifest["artifacts"]}
        self.note("installed", {"count": len(installed), "lock": len(locked),
                                "outside_lock": sorted(set(installed) - set(locked))})
        self.check(f"D13: the installed set is exactly the {LOCK_PACKAGES} packages of the lock (pywin32 312, no colorama) "
                   "plus memory-os-ai, pip, setuptools", set(installed) == set(locked) | {"memory-os-ai", "pip",
                                                                                         "setuptools"}
                   and all(installed[name] == version for name, version in locked.items())
                   and installed.get("pywin32") == "312" and "colorama" not in installed,
                   {"missing": sorted(set(locked) - set(installed)),
                    "extra": sorted(set(installed) - set(locked) - {"memory-os-ai", "pip", "setuptools"})})
        d12 = ("import json, subprocess, sys\nfrom pathlib import Path\nfrom memory_os_v4.ops import isolated\n"
               "venv = Path(sys.executable).parent.parent\n"
               "code = ('import json, sys, pywintypes, win32api, win32job; print(json.dumps({\"flags\": '\n"
               "        '[sys.flags.isolated, sys.flags.no_site], \"pywintypes\": pywintypes.__file__}))')\n"
               "argv = isolated.windows_argv(venv, code=code)\n"
               "ok = subprocess.run(argv, capture_output=True, text=True, timeout=120)\n"
               "bare = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', 'import win32api'], capture_output=True,"
               " text=True, timeout=120)\n"
               "print(json.dumps({'flags': argv[1:4], 'isolated': {'rc': ok.returncode, 'out': ok.stdout.strip()[-400:],"
               " 'err': ok.stderr[-400:]}, 'bare': {'rc': bare.returncode, 'err': bare.stderr.strip()[-200:]}}))\n")
        rc, out = self.step("d12-pywin32", [python, "-I", "-B", "-c", d12], cwd=self.R, env=env)
        d12facts = self.last_json(out)
        self.note("d12", d12facts)
        inner = {}
        try:
            inner = json.loads(d12facts["isolated"]["out"].splitlines()[-1])
        except (ValueError, IndexError, KeyError):
            pass
        self.check("D12/E7: pywin32 imported under -I -S through the product's isolated launcher (paths of this venv)",
                   d12facts["flags"] == ["-I", "-S", "-B"] and d12facts["isolated"]["rc"] == 0
                   and inner.get("flags") == [1, 1] and Path(inner.get("pywintypes", "C:/")).is_relative_to(venv),
                   d12facts["isolated"])
        self.check("D12 control: the same interpreter under -I -S WITHOUT the launcher fails on the pywin32 import",
                   not d12_control_problems(d12facts["bare"]), d12facts["bare"])

    # ------------------------------------------------------------ P5W
    def p5w(self):
        venv = self.venv_path
        d = self.R / "p5w"
        d.mkdir()
        # The store under the fresh HOME, judged apart (quickstart refuses a path outside the selected HOME: run
        # 46917490450; on Linux the store under RUNNER_TEMP is inside the runner's HOME).
        home = d / "home"
        store = home / "p5w-store"
        port = free_port()
        admin = venv / "Scripts/memory-os-admin.exe"
        env = self.environment(home, d / "tmp", [venv / "Scripts"], MEMORY_V4_URL=f"http://127.0.0.1:{port}/mcp/",
                               MEMORY_V4_DIR=store, PYTHONUNBUFFERED="1")
        self.note("port", port)
        self.check("never the production port", port not in FORBIDDEN_PORTS, port)
        settings_code = ("import json; from memory_os_v4.ops import quickstart, serve; "
                         "from memory_os_v4.ops.settings import OpsSettings; "
                         "s, _ = quickstart.settings_for_install(OpsSettings.from_env()); "
                         "print(json.dumps({'token_file': str(s.token_file), 'store': str(s.store_dir), 'port': s.port, "
                         "'backup_key': str(s.backup_key), 'backup_dir': str(s.backup_dir), "
                         "'bound': serve.WAL_WAIT_SECONDS + serve.STOP_MARGIN_SECONDS, "
                         "'signal_stop_exit': serve.SIGNAL_STOP_EXIT}))")
        rc, out = self.step("settings", [venv / "Scripts/python.exe", "-I", "-B", "-c", settings_code], env=env, cwd=d)
        settings = self.last_json(out)
        self.note("settings", {k: v for k, v in settings.items()})
        self.check("the installation targets this test port and the explicit disposable store",
                   settings["port"] == port and Path(settings["store"]) == store, settings)
        token = Path(settings["token_file"])
        clients = ",".join(P5W_CLIENTS)
        created = {rel for key, rel in P5W_CLIENT_FILES.items() if not (home / rel).exists()}
        before_preview = inventory(home, exclude=("p5w-store",))
        rc, out = self.step("quickstart-preview", [admin, "quickstart", "--profile", "lexical", "--clients", clients,
                                                   "--report"], env=env, cwd=d)
        preview = self.last_json(out)
        self.check("quickstart preview accepted (no download)", preview.get("ok") is True
                   and preview.get("writes") == "none" and preview.get("downloads_required_bytes") == 0,
                   {k: preview.get(k) for k in ("blocker_codes", "blockers", "downloads_required_bytes")})
        self.check("the preview wrote nothing (fresh profile inventoried before/after, no store, no token)",
                   inventory(home, exclude=("p5w-store",)) == before_preview and not store.exists()
                   and not token.exists())
        rc, out = self.step("quickstart-apply", [admin, "quickstart", "--profile", "lexical", "--clients", clients,
                                                 "--apply"], env=env, cwd=d, timeout=900, expect=(0, 1))
        result = self.last_json(out)
        self.note("apply", {k: result.get(k) for k in ("ok", "code", "error", "stage", "stamp", "responder",
                                                         "foreground_stop", "next_step", "relay", "elapsed_s")})
        # Codex W7 r1 (B3): every field of the temporary stop and doctor's whole expected inventory are judged.
        problems = p5w_apply_problems(result, bound=settings["bound"]) + ([] if rc == 0 else [f"rc {rc}"])
        self.note("doctor", [[c.get("area"), c.get("status")] for c in result.get("doctor") or [] if isinstance(c, dict)])
        self.check("quickstart --apply without a manager: foreground plan; the temporary child answered /ready itself, "
                   "the relay connected, CTRL_BREAK_EVENT stopped it with code 0 within the bound, lease free, no "
                   "process left, port free; next step serve; doctor's expected inventory, 0 FAIL", not problems,
                   problems)
        code = ("import json, sys; from pathlib import Path; "
                "from memory_os_v4.ops.clients import classify, platform_clients, read_entry; "
                "home, keys = Path(sys.argv[1]), sys.argv[2].split(','); attested = {}\n"
                "for client in platform_clients('win32'):\n"
                "    if client.key in keys:\n"
                "        state, entry = read_entry(client, home, platform='win32')\n"
                "        attested[client.key] = {'state': state, 'class': classify(entry)}\n"
                "print(json.dumps(attested))")
        rc, out = self.step("clients-attested", [venv / "Scripts/python.exe", "-I", "-B", "-c", code, home, clients],
                            env=env, cwd=d)
        attested = self.last_json(out)
        self.check("client configurations attested (relay entries) for the three Windows clients",
                   set(attested) == set(P5W_CLIENTS)
                   and all(v == {"state": "ok", "class": "relay"} for v in attested.values()), attested)
        self.check("the client files the install created exist", all((home / rel).is_file() for rel in created),
                   sorted(created))
        self.secrets.append(token.read_text(encoding="ascii").strip())
        # serve in the background, in a console of its own (the console host), /ready authenticated, CTRL_BREAK_EVENT
        host_dir = d / "host"
        host_dir.mkdir()
        spec = {"scenario": "p5w-serve", "admin": str(admin), "env": env, "port": port, "dir": str(host_dir),
                "token_file": str(token), "result": str(host_dir / "result.json")}
        (host_dir / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        self.step("serve-host", [venv / "Scripts/python.exe", "-I", "-B", HERE / "windows_console_host.py",
                                 host_dir / "spec.json"], env=env, cwd=host_dir, timeout=600,
                  creationflags=subprocess.CREATE_NEW_CONSOLE)
        host = json.loads((host_dir / "result.json").read_text(encoding="utf-8"))
        shutil.copyfile(host_dir / "serve.log", self.output / "logs" / "P5W-serve-child.log")
        self.note("serve", {k: v for k, v in host.items() if k != "uninstall_while_serving"})
        serving = host.get("uninstall_while_serving") or {}
        self.note("uninstall_while_serving", {"rc": serving.get("rc"),
                                              "blocker_codes": (serving.get("out") or {}).get("blocker_codes")})
        # Codex W7 r1 (B3): /ready and /health WITHOUT the token are judged (401), the announced commit is this run's.
        problems = p5w_serve_problems(host, commit=self.report["commit"], version=self.version,
                                      bound=settings["bound"], signal_stop_exit=settings["signal_stop_exit"])
        self.check("serve in the background in a console of its own: /ready AUTHENTICATED (this version, this run's "
                   "commit, lexical), /ready and /health without the token 401, uninstall refused while it serves, "
                   "CTRL_BREAK_EVENT (never terminate()) code 0 within the bound, port free, nothing killed",
                   not problems, problems)
        # uninstall without a manager: preview writes nothing, apply removes only its own
        logical_before = store_digest(store)
        before = inventory(home, exclude=("p5w-store",))
        logs = {rel: (home / rel).read_bytes() for rel in before if rel.startswith(".local/state/memory-os/")
                and "/logs/" in rel and (home / rel).is_file()}
        journals = {rel: (home / rel).read_bytes() for rel in before
                    if rel.startswith(".local/state/memory-os/quickstart/") and rel.endswith(".json")}
        rc, out = self.step("uninstall-preview", [admin, "uninstall"], env=env, cwd=d, expect=(0, 1))
        self.check("uninstall preview wrote nothing (profile, store content)",
                   inventory(home, exclude=("p5w-store",)) == before and store_digest(store) == logical_before)
        rc, out = self.step("uninstall-apply", [admin, "uninstall", "--apply"], env=env, cwd=d, timeout=600,
                            expect=(0, 1))
        result = self.last_json(out)
        self.note("uninstall", {k: result.get(k) for k in ("ok", "code", "error", "service")})
        self.check("uninstall --apply without a manager (foreground-not-running)", rc == 0 and result.get("ok") is True
                   and (result.get("service") or {}).get("outcome") == "foreground-not-running",
                   {k: result.get(k) for k in ("code", "error", "service")})
        after = inventory(home, exclude=("p5w-store",))
        unexpected = uninstall_unexpected(
            before, after, created=created,
            logs_prefix={rel: (lambda r: (home / r).read_bytes()[:len(logs[r])] == logs[r]) for rel in logs},
            journals_ok=lambda r: r in journals and revocation_only(journals[r], (home / r).read_bytes()))
        self.check("uninstall changed only what its protocol allows (client files it created, journals, logs)",
                   not unexpected, unexpected[:30])
        self.check("client files created by the install removed", all(not (home / rel).exists() for rel in created),
                   sorted(created))
        self.check("data kept: token, store (same instance, identical content), journals never removed",
                   token.is_file() and store_digest(store) == logical_before and all(rel in after for rel in journals)
                   and bool(journals), {"journals": sorted(journals)})
        leaked = self.secret_leaks()
        self.check("the token never appears in an argument nor in any log of the gate", not leaked, leaked)

    def secret_leaks(self) -> list:
        found = []
        for path in sorted(self.output.rglob("*")) + sorted((self.R / "p5w").rglob("*.log")):
            if path.is_file():
                data = path.read_bytes()
                found += [path.name for secret in self.secrets if secret and secret.encode() in data]
        argvs = json.dumps(self.report, default=str)
        found += ["report" for secret in self.secrets if secret and secret in argvs]
        return found

    # ------------------------------------------------------------ P6W
    def p6w(self):
        """P6 on Windows: the worker of the Linux cells (frozen data, write, search, reopen, backup, restore; the S4
        steps at the IDLE class, the reading of nice 15), then D10 on the very function of the bail,
        ``sqlite_store.open_readonly`` (doctor, health, scan_sqlite): with the product as it is it must REFUSE
        (``readonly_open_unqualified_platform``); with the ported path enabled IN THE PROBE PROCESS ONLY it must read
        the closed store without writing a byte (offline, ``immutable``) and read it live while another process runs
        the engine, or refuse by a named code. Run 46918516281 showed that the engine's ``write_mode="read_only"``
        is a write POLICY of the writer, not this open: the bail is judged on ``open_readonly`` itself."""
        venv = self.venv_path
        worker = HERE / "p6_worker.py"
        module = _load("qualify413_p6_worker", worker)
        d = self.R / "p6w"
        d.mkdir()
        (d / "plan.json").write_text(json.dumps({"format": module.PLAN_FORMAT, "source_commit": self.report["commit"],
                                                 "version": self.version,
                                                 "lexical": {"fixed_data_sha256": module.fixed_data_sha256()}}),
                                     encoding="utf-8")
        (d / "copy-owner.json").write_text(json.dumps({"owner": module.PLAN_FORMAT}) + "\n", encoding="utf-8")
        env = self.environment(d / "home", d / "tmp", PYTHONOPTIMIZE="0", MEMORY_V4_DIR=d / "lexical-store",
                               MEMORY_V4_OPS_DIR=d / "ops", MEMORY_V4_BACKUP_DIR=d / "backups",
                               MEMORY_V4_BACKUP_KEY=d / "backup.key", MEMORY_V4_TOKEN_FILE=d / "never-a-real.token")
        self.step("worker", [venv / "Scripts/python.exe", "-I", "-B", worker, "--plan", d / "plan.json", "--kind",
                             "lexical-store"], env=env, cwd=d, timeout=900, creationflags=IDLE_PRIORITY_CLASS)
        line = json.loads((d / "lexical-store.json").read_text(encoding="utf-8"))
        shutil.copyfile(d / "lexical-store.json", self.output / "p6w-lexical-store.json")
        self.report["artifacts"]["p6w-lexical-store.json"] = sha256(self.output / "p6w-lexical-store.json")
        moments = line.get("rankings", {})
        self.check("write, search, reopen, backup, restore (S4 at the IDLE class)", line.get("ok") is True
                   and (line.get("backup") or {}).get("ok") is True and (line.get("restore") or {}).get("ok") is True
                   and (line.get("restore") or {}).get("archive_sha256") == (line.get("backup") or {}).get("archive_sha256"))
        self.check("identical rankings at the three moments on the frozen queries and facts",
                   set(moments) == {"after_write", "after_reopen", "after_restore"}
                   and moments["after_write"] == moments["after_reopen"] == moments["after_restore"]
                   and list(moments["after_write"]) == list(module.LEXICAL_QUERIES)
                   and line.get("added") == len(module.LEXICAL_FACTS))
        self.check("every ranking is non-empty, without duplicate, and made of the frozen facts only",
                   all(isinstance(hits, list) and hits and len(set(hits)) == len(hits)
                       and set(hits) <= set(module.LEXICAL_FACTS) for hits in moments["after_write"].values()))
        self.check("PRAGMA read back on the store", line.get("pragmas") == lc.PRAGMAS, line.get("pragmas"))
        self.check("lexical marker on the store and its restoration",
                   (line.get("marker") or {}).get("name") == "lexical" and line.get("marker") == line.get("restored_marker"),
                   line.get("marker"))
        self.check("store written by the installed wheel, without ML",
                   Path(line.get("package_path", "C:/")).is_relative_to(venv)
                   and not any((line.get("find_spec") or {"x": 1}).values()), line.get("package_path"))
        # D10: open_readonly itself, offline then live
        store = d / "lexical-store"
        probe = ("import json, sys\nfrom pathlib import Path\nimport memory_os_v4.sqlite_store as s\n"
                 "from memory_os_v4.sqlite_stats import scan_sqlite\n"
                 "db, mode = Path(sys.argv[1]), sys.argv[2]\nout = {'mode': mode}\n"
                 "def read():\n"
                 "    with s.open_readonly(db) as c:\n"
                 "        return {'tables': c.execute(\"SELECT count(*) FROM sqlite_master WHERE type='table'\").fetchone()[0],\n"
                 "                'user_version': c.execute('PRAGMA user_version').fetchone()[0]}\n"
                 "if mode != 'product':\n"
                 "    s._readonly_qualified = lambda: True      # the ported path, in THIS process only (D10)\n"
                 "try:\n"
                 "    out['read'] = read()\n"
                 "    if mode == 'ported-offline':\n"
                 "        out['scan'] = {k: v for k, v in scan_sqlite(db).items() if isinstance(v, (int, str, bool))}\n"
                 "except s.ReadOnlyStoreError as exc:\n"
                 "    out['refused'] = exc.args[0] if exc.args else repr(exc)\n"
                 "    out['code'] = getattr(exc, 'code', None)\n"
                 "except Exception as exc:\n"
                 "    out['error'] = f'{type(exc).__name__}: {exc}'\n"
                 "print(json.dumps(out, default=str))\n")
        holder = ("import json, os, sys, time\nfrom pathlib import Path\nfrom memory_os_v4 import Config, MemoryV4\n"
                  "def facts(engine):\n"
                  "    return sum(1 for i in engine.store.items.values() if i.kind == 'fact' and not i.deleted)\n"
                  "with MemoryV4(config=Config.lexical(data_dir=sys.argv[1])) as engine:\n"
                  "    engine.search('ferry', top_k=1, project='qualify-410-lexical', rerank=False)\n"
                  "    Path(sys.argv[2]).write_text(json.dumps({'pid': os.getpid(), 'facts': facts(engine)}))\n"
                  "    deadline = time.monotonic() + 120\n"
                  "    while not Path(sys.argv[3]).exists() and time.monotonic() < deadline:\n"
                  "        time.sleep(0.2)\n"
                  "    Path(sys.argv[4]).write_text(json.dumps({'facts': facts(engine)}))\n")
        python = venv / "Scripts/python.exe"

        def run_probe(mode, name=None, timeout=LIVE_PROBE_SECONDS):
            rc, out = self.step(name or f"readonly-{mode}", [python, "-I", "-B", "-c", probe, store / "store.sqlite3",
                                                             mode], env=env, cwd=d, timeout=timeout)
            return self.last_json(out)

        def live_probe(timeout):
            """One live read, bounded by what remains of the deadline (Codex W7 r3); a probe cut by it is an error."""
            try:
                return run_probe("ported-live", f"readonly-ported-live-{next(counter)}", timeout=timeout)
            except subprocess.TimeoutExpired:
                return {"error": f"TimeoutExpired: the probe did not end within {timeout:.1f} s (the deadline)"}

        # Codex W7 r1 (B2): the store judged by its BYTES (every file, nothing more or less), the reads against what an
        # independent reader (stdlib, on a copy) sees, scan_sqlite against the 12 frozen facts.
        expected = {**{k: v for k, v in store_digest(store).items() if k in ("master_tables", "user_version")},
                    "facts": len(module.LEXICAL_FACTS)}
        before = physical_inventory(store)
        product = run_probe("product")
        offline = run_probe("ported-offline")
        after = physical_inventory(store)
        self.note("readonly", {"product": product, "offline": offline, "expected": expected, "files": before})
        self.check("D10 offline: open_readonly REFUSED with the product as it is (the bail); the ported open (in the "
                   "probe process only) reads the closed store with the expected schema, scan_sqlite counts the 12 "
                   "facts, and no file of the store changed by a byte",
                   not offline_readonly_problems(before, after, product, offline, expected),
                   offline_readonly_problems(before, after, product, offline, expected))
        opened, stop, closed = d / "holder-open.json", d / "holder-stop", d / "holder-closed.json"
        log = open(self.output / "logs" / "P6W-holder.log", "wb")
        engine = subprocess.Popen([str(python), "-I", "-B", "-c", holder, str(store), str(opened), str(stop),
                                   str(closed)], env=env, cwd=d, stdout=log, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL)
        writer = {}
        try:
            began = time.monotonic()
            while not opened.exists() and engine.poll() is None and time.monotonic() - began < 120:
                time.sleep(0.2)
            time.sleep(0.5)                                  # the open marker is written in full before it is read
            writer["opened"] = json.loads(opened.read_text(encoding="utf-8")) if opened.exists() else None
            writer["files_during"] = sorted(p.name for p in store.iterdir())
            # Codex W7 r2 (B2, rule 4): a refusal is only a reason to try again, within the declared bound; the
            # writer's life is recorded just before and just after EACH read.
            counter = iter(range(1, LIVE_READONLY_ATTEMPTS + 1))
            attempts = live_attempts(live_probe, lambda: engine.poll() is None, clock=time.monotonic,
                                     pause=lambda: time.sleep(1)) if writer["opened"] else []
        finally:
            stop.write_text("stop")
            try:
                writer["exit"] = engine.wait(timeout=120)
            except subprocess.TimeoutExpired:
                engine.kill()          # the holder is a test engine of this gate, never a served process
                writer["exit"] = None
            log.close()
        writer["closed"] = json.loads(closed.read_text(encoding="utf-8")) if closed.exists() else None
        problems = live_readonly_problems(attempts, expected, writer=writer)
        self.note("readonly_live", {"attempts": attempts, "writer": writer,
                                    "retried_refusals": list(LIVE_READONLY_REFUSALS),
                                    "bound": {"attempts": LIVE_READONLY_ATTEMPTS, "seconds": LIVE_READONLY_SECONDS,
                                              "probe_seconds": LIVE_PROBE_SECONDS, "checked": "after each probe"}})
        self.check("D10 live: at least one open_readonly returned the expected schema WHILE another process ran the "
                   "engine (alive just before and after that read; ended within the deadline, checked after the probe; "
                   "WAL pair; its own 12 facts at open and close; exit 0); closed-list refusals only retried within the "
                   "bound, never a success", not problems, problems)

    # ------------------------------------------------------------ P7
    def p7(self):
        venv = self.venv_path
        out = self.output / "p7.json"
        d = self.R / "p7"
        env = self.environment(d / "home", d / "tmp", [venv / "Scripts"], PYTHONOPTIMIZE="0")
        code = (HERE / "windows_relay_case.py").read_text(encoding="utf-8")
        launcher = ("import json, subprocess, sys\nfrom pathlib import Path\nfrom memory_os_v4.ops import isolated\n"
                    "venv = Path(sys.executable).parent.parent\n"
                    "argv = isolated.windows_argv(venv, code=open(sys.argv[1], encoding='utf-8').read(), "
                    "args=sys.argv[2:])\n"
                    "with open(sys.argv[2 + sys.argv[2:].index('--output') + 1] + '.log', 'wb') as log:\n"
                    "    sys.exit(subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,\n"
                    "                            creationflags=subprocess.CREATE_NEW_CONSOLE).returncode)\n")
        case_file = d / "windows_relay_case.py"
        case_file.write_text(code, encoding="utf-8")
        self.step("installed-relay-case", [venv / "Scripts/python.exe", "-I", "-B", "-c", launcher, case_file,
                                           "--sha256", self.report["artifacts"][self.wheel.name], "--source-commit",
                                           self.report["commit"], "--version", self.version, "--output", out],
                  env=env, cwd=d, timeout=900, expect=(0, 1))
        if Path(str(out) + ".log").is_file():
            shutil.move(str(out) + ".log", self.output / "logs" / "P7-case-console.log")
        if not out.is_file():
            raise Refused("P7: the case wrote no report; see logs/P7-case-console.log")
        case = json.loads(out.read_text(encoding="utf-8"))
        self.report["artifacts"]["p7.json"] = sha256(out)
        self.note("case", {k: case.get(k) for k in ("flags", "relay_argv_flags", "pywin32_loaded", "stops",
                                                      "console_window", "error")})
        self.check("relay and MCP SDK under -I -S through the isolated launcher (D12), pywin32 loaded",
                   case.get("flags", {}).get("isolated") == 1 and case.get("flags", {}).get("no_site") == 1
                   and case.get("relay_argv_flags") == ["-I", "-S", "-B"] and "pywintypes" in (case.get("pywin32_loaded") or []),
                   {k: case.get(k) for k in ("flags", "relay_argv_flags", "pywin32_loaded", "error")})
        self.check("installed lexical relay: connection, outage, no replay, reconnection",
                   case.get("ok") is True and all(case.get(key) is True for key in lc.RELAY_KEYS),
                   {key: case.get(key) for key in (*lc.RELAY_KEYS, "error")})
        self.check("both server stops by CTRL_BREAK_EVENT, documented code 0",
                   len(case.get("stops") or []) == 2 and all(s.get("exit_code") == 0 for s in case["stops"]),
                   case.get("stops"))

    # ------------------------------------------------------------ P8BW
    def p8bw(self):
        venv = self.venv_path
        art = self.p8bw_store
        if art is None or not (art / "SHA256SUMS").is_file():
            raise Refused("P8BW: the store artifact of the Linux job (--p8bw-store) is required")
        declared = {}
        for line in (art / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            if line.strip():
                digest, name = line.split(None, 1)
                declared[name.strip()] = digest
        present = sorted(p.relative_to(art).as_posix() for p in art.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
        self.report["artifacts"]["p8bw-SHA256SUMS"] = sha256(art / "SHA256SUMS")
        self.check("the store artifact is exactly what the Linux job hashed (SHA256SUMS, no file more or less)",
                   sorted(declared) == present and all(sha256(art / name) == digest for name, digest in declared.items()),
                   {"declared": sorted(declared), "present": present})
        made = json.loads((art / "report.json").read_text(encoding="utf-8"))
        created = json.loads((art / "create.json").read_text(encoding="utf-8"))
        self.note("made_by", {k: made.get(k) for k in ("commit", "run_id", "downloaded", "interpreter", "ok")})
        self.check("made by the PUBLISHED 4.4.1 wheel (SHA-256 of the 4.4.1 qualification)",
                   made.get("ok") is True and made.get("downloaded") == {P8BW_WHEEL_441["filename"]: P8BW_WHEEL_441["sha256"]}
                   and created.get("version") == "4.4.1" and created.get("ok") is True
                   and made.get("commit") == self.report["commit"], {k: made.get(k) for k in ("downloaded", "commit")})
        d = self.R / "p8bw"
        d.mkdir()
        shutil.copytree(art / "store", d / "store")
        env = self.environment(d / "home", d / "tmp", PYTHONOPTIMIZE="0", MEMORY_V4_DIR=d / "store",
                               MEMORY_V4_OPS_DIR=d / "ops", MEMORY_V4_BACKUP_DIR=d / "backups",
                               MEMORY_V4_BACKUP_KEY=d / "backup.key", MEMORY_V4_TOKEN_FILE=d / "never-a-real.token")
        out = self.output / "p8bw-check.json"
        self.step("worker-check", [venv / "Scripts/python.exe", "-I", "-B", HERE / "p8bw_worker.py", "check", "--store",
                                   d / "store", "--created", art / "create.json", "--output", out],
                  env=env, cwd=d, timeout=900, expect=(0, 1), creationflags=IDLE_PRIORITY_CLASS)
        check = json.loads(out.read_text(encoding="utf-8"))
        self.report["artifacts"]["p8bw-check.json"] = sha256(out)
        self.note("same", check.get("same"))
        problems = p8bw_same_problems(check.get("same"))
        self.check("the candidate opens the 4.4.1 store and its restoration: the five comparisons (rankings, facts, "
                   "facts digest, identity, marker) true at both moments", check.get("version") == self.version
                   and not problems, {"error": check.get("error"), "problems": problems})
        self.check("backup, restore drill and verified archive by the candidate",
                   check.get("ok") is True and (check.get("backup") or {}).get("ok") is True
                   and (check.get("restore") or {}).get("ok") is True, {"error": check.get("error")})

    # ------------------------------------------------------------ driver
    def run(self) -> int:
        try:
            self.setup()
            self.report["gates"]["setup"]["ok"] = True
        except Exception as exc:
            self.report["error"] = f"setup: {type(exc).__name__}: {exc}"
            self.report["gates"]["setup"]["ok"] = False
            return self.finish()
        for gate in ALL_GATES:
            if gate not in self.gates:
                continue
            self.current = gate
            self.report["gates"][gate] = {"checks": []}
            if gate in NEEDS_P4 and not hasattr(self, "venv_path"):
                self.report["gates"][gate].update(ok=False, error="not run: needs the P4 installation")
                continue
            try:
                getattr(self, gate.lower())()
                self.report["gates"][gate]["ok"] = True
            except Exception as exc:  # recorded per gate; the independent gates still run (a trial gathers evidence)
                self.report["gates"][gate].update(ok=False, error=f"{type(exc).__name__}: {exc}"[:4000])
        return self.finish()

    def finish(self) -> int:
        requested = [g for g in ALL_GATES if g in self.gates]
        self.report["ok"] = bool(self.report["gates"].get("setup", {}).get("ok")) and all(
            self.report["gates"].get(g, {}).get("ok") is True for g in requested)
        self.report["logs"] = {p.name: sha256(p) for p in sorted((self.output / "logs").iterdir())}
        (self.output / "report.json").write_text(json.dumps(self.report, indent=1, sort_keys=True, default=str) + "\n",
                                                 encoding="utf-8")
        print(in_log({k: self.report.get(k) for k in ("cell", "commit", "mode", "qualifying", "trial", "ok", "error")}, indent=1))
        print(json.dumps({g: self.report["gates"].get(g, {}).get("ok") for g in ["setup", *requested]}))
        return 0 if self.report["ok"] else 1


def in_log(value, **options) -> str:
    """``value`` as JSON for the log of a job: ``#`` written as an escape of JSON, so that no ``##[command]`` can form in it."""
    return json.dumps(value, default=str, **options).replace("#", "\\u0023")


def on_windows() -> bool:
    return sys.platform == "win32"


def main(argv=None, environ=None, *, git=None, api=None) -> int:
    environ = os.environ if environ is None else environ
    token = environ.pop(TOKEN_VARIABLE, None)     # B-6: never inherited by any child of the gates, never printed
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cell", required=True, choices=CELLS)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--cpython", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gates", default=",".join(ALL_GATES))
    parser.add_argument("--p8bw-store", type=Path, help="the artifact of p8bw_create.py (gate P8BW)")
    parser.add_argument("--mode", choices=MODES, default="trial")
    args = parser.parse_args(argv)
    refusal = qualifying_refusal(args.mode, environ)
    if refusal:
        print(in_log({"ok": False, "refused": refusal, "mode": args.mode}), file=sys.stderr)
        return 2
    if not on_windows():
        print("refused: a Windows runner is required", file=sys.stderr)
        return 2
    gates = tuple(g.strip().upper() for g in args.gates.split(",") if g.strip())
    if not gates or set(gates) - set(ALL_GATES):
        parser.error("unknown gate")
    record, files, refusal = qualification_preflight(args.mode, environ, token, git=git, api=api)
    del token
    if refusal:
        print(in_log({"ok": False, "refused": refusal, "mode": args.mode}), file=sys.stderr)
        return 2
    print(in_log({"qualification": {"mode": args.mode, "effect": record["effect"],
                                    "candidate_problems": record["candidate"]["problems"],
                                    "windows_dev": {k: record["windows_dev"].get(k) for k in ("run", "verdict", "problems")}}},
                 indent=1))
    return Run(args.output, args.dist, args.cpython, gates, args.mode, args.p8bw_store, record, files).run()


if __name__ == "__main__":
    raise SystemExit(main())
