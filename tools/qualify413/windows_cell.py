#!/usr/bin/env python3
"""4.3.0, W7 (contract 4.3.0 §3 W7, D6, D10, D12, D13, D17, D18): gates of the Windows lexical cell
``windows-x86_64-py311`` on a disposable GitHub-hosted ``windows-2025`` runner, transposed from ``linux_cell.py``.

* P1   portable lexical suite ``v4/tests`` from the SOURCES, in a venv of the CPython of uv holding the exact hashed
       cell lock and the test pins; the versioned list ``p1_deselection_windows-x86_64-py311.json`` (ignores and
       deselects, each motivated) AND the platform markers (``posix_only`` deselected by ``-m``, each carrying a family
       code motivated in the list, exact inventory per family and file); 0 failure, 0 error, only listed skips.
* P3   bootstrap: a copy of the template OUTSIDE the checkout receives a TEST pin (wheel of this run, lock of the cell);
       previews and expected refusals only, under a DECLARED outbound firewall rule (Windows Firewall, rules on the
       CPython and uv executables of the gate, dropped packets logged): the log of the previews holds no outbound
       attempt, and a connection attempt under the same rules is refused AND logged (positive control); inventory of
       the whole P3 root identical before/after.
* P4   real install outside the checkout (the README's manual route): package under ``Lib\\site-packages``, no
       PYTHONPATH, no ML, versions = lock, the extra-package control through ``_winfs`` (E8, D13), inventory of the
       38 packages of the lock (``colorama``, ``pywin32`` 312), pywin32 importable under ``-I -S`` through the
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
* P8BW a lexical store made on Linux by the PUBLISHED 4.2.0 wheel (``p8bw_create.py``, digest checked), handed over by
       its ``SHA256SUMS``, opened, backed up and restored by the candidate here (D18).

Trial or qualifying: before Romain's Point B every run is a TRIAL (``"trial": true, "qualifying": false``). A
qualifying report needs ``--mode qualifying`` AND a ``workflow_dispatch`` whose explicit input ``qualifying`` is true
(``MEMORY_OS_W7_QUALIFYING_INPUT``): otherwise the tool refuses before doing anything (exit code 2, no report).

The runner is disposable: the firewall rules of P3 are removed by the gate itself; everything else lives under the
private root ``MEMORY_OS_W7_ROOT`` (``C:\\mos-w7``, made by the workflow with a profile-like DACL) because the product
rightly refuses ``RUNNER_TEMP`` (``D:\\``, owned by NETWORK SERVICE, possibly ReFS). Output: ``<output>/report.json``.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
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
QUALIFYING_INPUT = "MEMORY_OS_W7_QUALIFYING_INPUT"
IMAGE_OS = "win25"                 # D6: the label windows-2025 (never windows-latest); the image version is recorded
# (run 46916707868: ImageOS "win25-vs2026", ImageVersion 20261123.321.1: the image family is the part before "-")
UV_VERSION = "0.13.9"
MIN_SQLITE = (3, 51, 3)            # E1
LOCK_PACKAGES = 38                 # E8/D13 (D19 of 4.2.0)
FORBIDDEN_PORTS = (8765, 8799)
P5W_CLIENTS = ("claude-desktop", "vscode", "gemini-cli")
P5W_CLIENT_FILES = {"claude-desktop": "AppData/Roaming/Claude/claude_desktop_config.json",
                    "vscode": ".copilot/mcp-config.json", "gemini-cli": ".gemini/settings.json"}
FIREWALL_GROUP = "memory-os-w7-p3"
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
P8BW_WHEEL_420 = {"filename": "memory_os_ai-4.2.0-py3-none-any.whl", "version": "4.2.0",
                  "sha256": "2782308691d7968bbe4e115ab05efe56114886ba00d4dbc74597f4b6af49a2af"}
# Windows variables a child needs (W6: without SYSTEMROOT a Python child fails, WinError 10106); never inherited
# otherwise: every environment of the gates is rebuilt from these, the gate's own, and nothing else.
WINDOWS_KEEP = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE", "PROGRAMDATA", "PROGRAMFILES",
                "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "USERNAME", "USERDOMAIN", "COMPUTERNAME",
                "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS")


# ---------------------------------------------------------------- mode (pure, tested on every system)
def qualifying_refusal(mode: str, environ) -> str | None:
    """Why a run in ``mode`` is refused before anything (None: allowed). A trial is always allowed; a qualifying run
    only in a GitHub Actions ``workflow_dispatch`` whose explicit input ``qualifying`` is true."""
    if mode not in MODES:
        return f"unknown mode {mode!r}"
    if mode == "trial":
        return None
    if environ.get("GITHUB_ACTIONS") != "true":
        return "a qualifying report is produced on a GitHub-hosted runner only"
    if environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
        return "a qualifying report needs a workflow_dispatch (never a push)"
    if environ.get(QUALIFYING_INPUT) != "true":
        return f"a qualifying report needs the explicit input qualifying: true ({QUALIFYING_INPUT})"
    return None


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


# ---------------------------------------------------------------- firewall log (pure part, tested)
def firewall_drops(text: str) -> list:
    """The outbound dropped packets of a Windows Firewall log (``pfirewall.log`` W3C lines: date time action protocol
    src-ip dst-ip src-port dst-port ... path [pid])."""
    drops = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 8 and not line.startswith("#") and fields[2] == "DROP" and "SEND" in fields[8:]:
            drops.append({"protocol": fields[3], "src": fields[4], "dst": fields[5], "dport": fields[7],
                          "line": line[:200]})
    return drops


def store_digest(store: Path) -> dict:
    """Identity and logical content of a SQLite store, read from a COPY (the copy may be recovered, never the store):
    every row of every ordinary table, in rowid order (the definition of ``store_logical`` of 4.1.0, stdlib only)."""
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
            return {"store_instance_id": identity, "logical_sha256": digest.hexdigest(), "tables": tables,
                    "table_sha256": own}
        finally:
            connection.close()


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


Refused = lc.Refused
sha256 = lc.sha256
inventory = lc.inventory


# ---------------------------------------------------------------- the run (Windows only)
class Run:
    def __init__(self, output: Path, dist: Path, cpython: str, gates, mode: str, p8bw_store: Path | None = None):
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
                       "event": os.environ.get("GITHUB_EVENT_NAME"), "gates_requested": list(gates),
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

    # ------------------------------------------------------------ plumbing
    def check(self, name, ok, detail=None):
        entry = {"check": name, "ok": bool(ok), **({"detail": detail} if detail is not None else {})}
        self.report["gates"][self.current]["checks"].append(entry)
        print(("PASS " if ok else "FAIL ") + f"[{self.current}] {name}", flush=True)
        if not ok:
            raise Refused(f"{self.current}: {name}: {json.dumps(detail, default=str)[:2000]}")

    def note(self, key, value):
        self.report["gates"][self.current][key] = value

    def step(self, name, argv, *, env=None, cwd=None, timeout=600, expect=(0,), creationflags=0):
        log = self.output / "logs" / f"{self.current}-{name}.log"
        argv = [str(part) for part in argv]
        with open(log, "wb") as stream:
            completed = subprocess.run(argv, env=env, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, timeout=timeout, creationflags=creationflags)
        text = log.read_text(encoding="utf-8", errors="replace")
        self.report["gates"][self.current].setdefault("steps", {})[name] = {"rc": completed.returncode,
                                                                            "log_sha256": sha256(log)}
        if completed.returncode not in expect:
            raise Refused(f"{self.current}: step {name} exited {completed.returncode} (expected {expect}); "
                          f"see {log.name}: {text[-1500:]}")
        return completed.returncode, text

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
        self.check("one wheel and one sdist of the Linux build job (never rebuilt on Windows)",
                   len(wheels) == 1 and len(sdists) == 1, [p.name for p in self.dist.iterdir()])
        self.wheel, self.sdist = wheels[0], sdists[0]
        for artifact in (self.wheel, self.sdist):
            self.report["artifacts"][artifact.name] = sha256(artifact)
        self.check("artifacts match SHA256SUMS of the build job",
                   all(declared.get(name) == digest for name, digest in self.report["artifacts"].items()),
                   {"declared": declared, "measured": self.report["artifacts"]})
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
        self.check(f"D13: the lock of the cell holds {LOCK_PACKAGES} packages, colorama and pywin32 312",
                   len(locked) == LOCK_PACKAGES and "colorama" in locked and locked.get("pywin32") == "312",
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
                  "no:cacheprovider", "-p", "p1_marker_plugin", "-o", "faulthandler_timeout=60",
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
        """The DECLARED outbound rule of P3: Windows Firewall enabled on every profile, dropped packets logged, one
        outbound block rule per program (group ``memory-os-w7-p3``, removed by ``firewall_off``)."""
        log = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32/LogFiles/Firewall/pfirewall.log"
        rc, out = self.powershell("firewall-before", "Get-NetFirewallProfile | Select-Object Name, Enabled, "
                                  "DefaultOutboundAction, LogBlocked, LogFileName | ConvertTo-Json -Compress")
        self.note("firewall_before", self.last_json(out))
        rules = "; ".join(f"New-NetFirewallRule -DisplayName '{FIREWALL_GROUP}-{i}' -Group '{FIREWALL_GROUP}' "
                          f"-Direction Outbound -Action Block -Profile Any -Program '{program}' | Out-Null"
                          for i, program in enumerate(programs))
        self.powershell("firewall-on", f"Set-NetFirewallProfile -All -Enabled True -LogBlocked True "
                        f"-LogFileName '{log}' -LogMaxSizeKilobytes 16384; {rules}")
        rc, out = self.powershell("firewall-rules", f"Get-NetFirewallRule -Group '{FIREWALL_GROUP}' | "
                                  "Get-NetFirewallApplicationFilter | Select-Object Program | ConvertTo-Json -Compress")
        found = self.last_json(out)
        found = [found] if isinstance(found, dict) else found
        self.note("firewall_rules", {"group": FIREWALL_GROUP, "programs": [str(p) for p in programs],
                                     "applied": [r.get("Program") for r in found], "log": str(log)})
        self.check("declared outbound block rule on the gate's executables (Windows Firewall enabled, drops logged)",
                   sorted(str(p).lower() for p in programs) == sorted(str(r.get("Program")).lower() for r in found),
                   found)
        return log

    def firewall_off(self):
        self.powershell("firewall-off", f"Remove-NetFirewallRule -Group '{FIREWALL_GROUP}' -ErrorAction "
                        "SilentlyContinue; if (Get-NetFirewallRule -Group '" + FIREWALL_GROUP + "' -ErrorAction "
                        "SilentlyContinue) { exit 1 }")

    @staticmethod
    def log_size(path: Path) -> int:
        return path.stat().st_size if path.exists() else 0

    @staticmethod
    def read_log(path: Path, offset: int) -> str:
        if not path.exists():
            return ""
        with open(path, "rb") as stream:
            stream.seek(offset)
            return stream.read().decode("ascii", errors="replace")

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
        programs = [self.python, Path(self.uv)]
        log = self.firewall(programs)
        try:
            offset = self.log_size(log)
            before = inventory(self.R, exclude=("uv-cache",))

            def preview(name, script, *options, expect):
                rc, out = self.step(name, [self.python, "-I", "-B", script, "--uv", self.uv, "--venv",
                                           home / ".memory-os/venv", "--work-dir", home / ".memory-os/work", "--json",
                                           *options], env=env, expect=expect)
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
            after = inventory(self.R, exclude=("uv-cache",))
            changed = sorted(set(before) ^ set(after) | {k for k in before if k in after and before[k] != after[k]})
            self.check("no write: inventory of the whole disposable root (HOME and TEMP included) identical",
                       before == after, changed[:50])
            time.sleep(5)
            during = firewall_drops(self.read_log(log, offset))
            middle = self.log_size(log)
            probe = ("import socket\ntry:\n    socket.create_connection(('%s', %d), timeout=5)\n    print('CONNECTED')\n"
                     "except OSError as exc:\n    print('REFUSED', type(exc).__name__, getattr(exc, 'winerror', None))\n"
                     % NET_PROBE_TARGET)
            rc, out = self.step("netless-probe", [self.python, "-I", "-c", probe], env=env)
            self.check("under the same rule a connection attempt fails", "REFUSED" in out and "CONNECTED" not in out,
                       out.strip())
            began, control = time.monotonic(), []
            while time.monotonic() - began < 90 and not control:
                control = [drop for drop in firewall_drops(self.read_log(log, middle))
                           if drop["dst"] == NET_PROBE_TARGET[0] and drop["dport"] == str(NET_PROBE_TARGET[1])]
                if not control:
                    time.sleep(2)
            during_all = firewall_drops(self.read_log(log, offset)[: middle - offset])
            self.note("firewall_log", {"drops_during_previews": during_all[:20], "control": control[:3],
                                       "control_seconds": round(time.monotonic() - began, 1)})
            self.check("positive control: the refused attempt is in the firewall log (the log sees attempts)",
                       bool(control), control)
            self.check("no outbound connection attempted during the previews and refusals (no dropped SEND logged)",
                       not during and not during_all, during_all[:20])
        finally:
            self.firewall_off()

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
        self.check(f"D13: the installed set is exactly the {LOCK_PACKAGES} packages of the lock (colorama, pywin32 312) "
                   "plus memory-os-ai, pip, setuptools", set(installed) == set(locked) | {"memory-os-ai", "pip",
                                                                                         "setuptools"}
                   and all(installed[name] == version for name, version in locked.items())
                   and installed.get("pywin32") == "312" and "colorama" in installed,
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
        self.check("D12 control: the same interpreter under -I -S WITHOUT the launcher cannot import pywin32",
                   d12facts["bare"]["rc"] != 0, d12facts["bare"])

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
        steps = result.get("steps") or {}
        stopped = result.get("foreground_stop") or {}
        self.note("apply", {k: result.get(k) for k in ("ok", "code", "error", "stage", "stamp", "responder",
                                                         "foreground_stop", "next_step", "relay", "elapsed_s")})
        self.check("quickstart --apply without a service manager (Windows plan, foreground)", rc == 0
                   and result.get("ok") is True and isinstance(result.get("stamp"), str)
                   and (steps.get("service") or {}).get("created") is False
                   and (steps.get("service") or {}).get("mode") == "foreground",
                   {k: result.get(k) for k in ("code", "error", "stage")})
        self.check("the temporary foreground child answered /ready itself, the relay connected, then it stopped on "
                   "CTRL_BREAK_EVENT with code 0 within the bound, port free",
                   (result.get("responder") or {}).get("same_process") is True
                   and (result.get("relay") or {}).get("connected") is True and stopped.get("outcome") == "stopped"
                   and stopped.get("exit_code") == 0 and stopped.get("port") == "free"
                   and isinstance(stopped.get("seconds"), (int, float)) and stopped["seconds"] <= settings["bound"],
                   {"responder": result.get("responder"), "relay": result.get("relay"), "stop": stopped})
        self.check("the next step tells the user to start serve", (result.get("next_step") or {}).get("command")
                   == "memory-os-admin serve --profile lexical", result.get("next_step"))
        failing = [c for c in result.get("doctor") or [] if isinstance(c, dict) and c.get("status") == "FAIL"]
        self.check("doctor inside the apply: 0 FAIL", not failing, failing)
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
        self.check("serve in the background in a console of its own: /ready AUTHENTICATED, this version, lexical",
                   host.get("console_window") is True and host.get("ready") is True
                   and (host.get("ready_payload") or {}).get("version") == self.version
                   and host.get("ready_profile") == "lexical", {k: host.get(k) for k in
                                                                ("console_window", "ready", "ready_payload",
                                                                 "ready_profile", "ready_seconds")})
        self.check("unauthenticated /health refused (401)", host.get("health_unauthenticated") == 401,
                   host.get("health_unauthenticated"))
        serving = host.get("uninstall_while_serving") or {}
        self.note("uninstall_while_serving", {"rc": serving.get("rc"),
                                              "blocker_codes": (serving.get("out") or {}).get("blocker_codes")})
        self.check("uninstall refused while serve holds the writer lease (uninstall_serve_running)",
                   serving.get("rc") == 1 and (serving.get("out") or {}).get("blocker_codes") == ["uninstall_serve_running"],
                   serving)
        self.check("CTRL_BREAK_EVENT (never terminate()): documented code 0 (D11) within WAL_WAIT_SECONDS + "
                   "STOP_MARGIN_SECONDS, port free, nothing killed",
                   host.get("exit_code") == settings["signal_stop_exit"] == 0 and host.get("stop_seconds") is not None
                   and host["stop_seconds"] <= settings["bound"] and host.get("port_listening_after_stop") is False
                   and not host.get("killed_at_the_end"),
                   {k: host.get(k) for k in ("exit_code", "stop_seconds", "port_listening_after_stop",
                                             "killed_at_the_end")})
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
        holder = ("import sys, time\nfrom pathlib import Path\nfrom memory_os_v4 import Config, MemoryV4\n"
                  "with MemoryV4(config=Config.lexical(data_dir=sys.argv[1])) as engine:\n"
                  "    engine.search('ferry', top_k=1, project='qualify-410-lexical', rerank=False)\n"
                  "    Path(sys.argv[2]).write_text('open')\n"
                  "    deadline = time.monotonic() + 120\n"
                  "    while not Path(sys.argv[3]).exists() and time.monotonic() < deadline:\n"
                  "        time.sleep(0.2)\n")
        python = venv / "Scripts/python.exe"

        def run_probe(mode):
            rc, out = self.step(f"readonly-{mode}", [python, "-I", "-B", "-c", probe, store / "store.sqlite3", mode],
                                env=env, cwd=d, timeout=300)
            return self.last_json(out)

        listing = sorted(p.name for p in store.iterdir())
        digest = store_digest(store)
        product = run_probe("product")
        offline = run_probe("ported-offline")
        self.note("readonly", {"product": product, "offline": offline, "listing": listing})
        self.check("D10: with the product as it is, open_readonly is REFUSED on Windows "
                   "(readonly_open_unqualified_platform): the bail is in place",
                   "readonly_open_unqualified_platform" in json.dumps(product) and "read" not in product, product)
        self.check("ported open_readonly (enabled in the probe process only), offline: the closed store is read, "
                   "scan_sqlite passes, no byte and no file of the store changed",
                   "read" in offline and "scan" in offline and not offline.get("error")
                   and sorted(p.name for p in store.iterdir()) == listing and store_digest(store) == digest, offline)
        opened, stop = d / "holder-open", d / "holder-stop"
        log = open(self.output / "logs" / "P6W-holder.log", "wb")
        engine = subprocess.Popen([str(python), "-I", "-B", "-c", holder, str(store), str(opened), str(stop)],
                                  env=env, cwd=d, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            began = time.monotonic()
            while not opened.exists() and engine.poll() is None and time.monotonic() - began < 120:
                time.sleep(0.2)
            live = run_probe("ported-live") if opened.exists() else {"holder": "never opened", "rc": engine.poll()}
        finally:
            stop.write_text("stop")
            try:
                code = engine.wait(timeout=120)
            except subprocess.TimeoutExpired:
                engine.kill()          # the holder is a test engine of this gate, never a served process
                code = None
            log.close()
        self.note("readonly_live", {**live, "holder_exit": code})
        self.check("ported open_readonly while another process runs the engine: a live read, or a refusal by a named "
                   "code (store_busy_retry...), never an unexplained error; the engine closes normally",
                   code == 0 and ("read" in live or (live.get("refused") and not live.get("error"))), live)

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
        self.check("made by the PUBLISHED 4.2.0 wheel (SHA-256 of the 4.2.0 qualification)",
                   made.get("ok") is True and made.get("downloaded") == {P8BW_WHEEL_420["filename"]: P8BW_WHEEL_420["sha256"]}
                   and created.get("version") == "4.2.0" and created.get("ok") is True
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
        self.check("the candidate opens the 4.2.0 store: same rankings, facts and identity",
                   check.get("version") == self.version and all((check.get("same") or {}).get("opened", {"x": 0}).values()),
                   {"error": check.get("error"), "same": check.get("same")})
        self.check("backup, restore drill and verified archive by the candidate; the restored store is the same",
                   check.get("ok") is True and (check.get("backup") or {}).get("ok") is True
                   and (check.get("restore") or {}).get("ok") is True
                   and all((check.get("same") or {}).get("restored", {"x": 0}).values()),
                   {"error": check.get("error"), "same": check.get("same")})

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
        print(json.dumps({k: self.report.get(k) for k in ("cell", "commit", "mode", "qualifying", "trial", "ok",
                                                           "error")}, indent=1))
        print(json.dumps({g: self.report["gates"].get(g, {}).get("ok") for g in ["setup", *requested]}))
        return 0 if self.report["ok"] else 1


def main(argv=None, environ=None) -> int:
    environ = os.environ if environ is None else environ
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
        print(json.dumps({"ok": False, "refused": refusal, "mode": args.mode}), file=sys.stderr)
        return 2
    if sys.platform != "win32":
        print("refused: a Windows runner is required", file=sys.stderr)
        return 2
    gates = tuple(g.strip().upper() for g in args.gates.split(",") if g.strip())
    if not gates or set(gates) - set(ALL_GATES):
        parser.error("unknown gate")
    return Run(args.output, args.dist, args.cpython, gates, args.mode, args.p8bw_store).run()


if __name__ == "__main__":
    raise SystemExit(main())
