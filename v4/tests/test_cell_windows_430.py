"""4.3.0, W3: the cell ``windows-x86_64-py311`` and its lock (contract 4.3.0 §3 W3; E1, E8; D13).

Three groups, as in ``test_winfs_430.py`` and ``test_store_windows_430.py``:

- ``test_windows_*``: measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml`` (step "W3 cell, E1 and
  E8"), the running interpreter being the CPython of uv: the runner IS the cell (``ops/cell.py``,
  ``memory_os_constraints.py``, the bootstrap); the embedded lock is attested through ``_winfs`` (the
  ``AttributeError`` of ``O_NOFOLLOW`` seen by W0 at ``qualified_runtime.py:143``); E1 by EXECUTION: the CPython of
  uv is admitted, the python.org CPython of the runner (``MEMORY_OS_W3_PYTHON_ORG``) refused; E8: the P4 check
  ``check_no_extra_packages`` passes in a venv holding exactly the lock of the cell and the wheel of this commit
  (``MEMORY_OS_W3_P4_EXACT``), and refuses the same venv with one package more (``MEMORY_OS_W3_P4_EXTRA``). Every
  measure is printed on a line starting ``W3-MEASURE``. None may be skipped there:
  ``tools/w1/winfs_report.py --tests v4/tests/test_cell_windows_430.py`` checks the exact inventory (a test whose
  input is missing outside that step, in the portable suites, is skipped with a reason that the verdict refuses).
- ``test_posix_*``: a POSIX host is never the Windows cell.
- ``test_decision_*``: the pure parts, on every system (the cell facts, the lock of 38 packages, the wheel tags, the
  E1 rule, the P4 check on the Windows lock).

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import memory_os_constraints as constraints
from memory_os_v4.ops import cell, qualified_runtime, sqlite_runtime
from memory_os_v4.sqlite_store import MIN_SQLITE

WINDOWS = os.name == "nt"
CELL = "windows-x86_64-py311"
ROOT = Path(__file__).resolve().parents[2]
UV_CPYTHON = "3.11.18"
# The closure of the cell: the 36 pins of tools/locks/411/entree_lexical.txt, plus the two Windows-only dependencies.
WINDOWS_ONLY = {"colorama", "pywin32"}


def measure(name, **values):
    print("W3-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True), flush=True)


def _bootstrap():
    spec = importlib.util.spec_from_file_location("memory_os_bootstrap_w3", ROOT / "scripts/memory_os_bootstrap.py")
    module = importlib.util.module_from_spec(spec)
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


def _lock_versions(cell_id):
    record = qualified_runtime.catalog(profile="lexical", cell_id=cell_id)
    return {**record["versions"], **record["extra_versions"]["brief"], **record["extra_versions"]["ops"]}


def _manifest(cell_id):
    return json.loads(qualified_runtime.CELL_LOCKS[("lexical", cell_id)][2].read_text(encoding="utf-8"))


def _windows(**overrides):
    facts = {"sys_platform": "win32", "machine": "AMD64", "python_version": (3, 11, 18), "implementation": "cpython",
             "sqlite_version": "3.53.1", "environ": {}, "which": lambda name: None, "exists": lambda path: False}
    facts.update(overrides)
    return cell.detect(**facts)


def _probed(*, python, sqlite, standalone, build, executable="C:\\x\\Scripts\\python.exe"):
    """A ``probe_target`` report of an interpreter that was EXECUTED (``probed`` set), with what it said of itself."""
    ok = tuple(sqlite) >= tuple(MIN_SQLITE)
    return {"ok": ok, "code": None if ok else "sqlite_runtime_too_old", "version": ".".join(map(str, sqlite)),
            "minimum": ".".join(map(str, MIN_SQLITE)), "fts5": True, "writes": "none", "probed": executable,
            "checks": {"loaded": True, "version": ok, "json1": True, "wal_compiled": True},
            "target": {"executable": executable, "base_prefix": "C:\\x", "python": python,
                       "implementation": "cpython", "standalone": standalone, "build": build, "sys_version": python}}


# ------------------------------------------------------------------------------------------------- decisions
def test_decision_windows_x86_64_cpython_311_is_the_sixth_retained_cell():
    """No parametrization in this module: ``winfs_report.py --tests`` compares the JUnit names with the functions."""
    for machine in ("AMD64", "amd64", "x86_64", "X86_64"):
        _retained_on(machine)


def _retained_on(machine):
    report = _windows(machine=machine)
    assert report["cell_id"] == report["label"] == CELL and report["retained"] is True and report["refusal"] is None
    assert report["os"] == "windows" and report["arch"] == "x86_64" and report["sqlite_ok"] is True
    assert report["service_manager"] == {"kind": None, "available": False, "evidence": {},
                                         "attestation": "presence only"}                     # D11: no manager
    assert cell.RETAINED_CELLS[-1] == CELL and CELL not in cell.SEMANTIC_CELLS
    assert constraints.detect_cell_id(sys_platform="win32", machine=machine, python_version=(3, 11),
                                      implementation="cpython") == CELL
    bootstrap = _bootstrap()
    host = bootstrap.detect_host(sys_platform="win32", machine=machine, environ={}, which=lambda n: None,
                                 exists=lambda p: False)
    assert host["os"] == "windows" and bootstrap.match_cell(host, (3, 11, 18))["cell_id"] == CELL
    assert bootstrap.CELLS[CELL] == cell._CELL_FACTS[CELL] == constraints._CELL_FACTS[CELL]


REFUSED_ON_WINDOWS = (
    ("windows-arm64-py311", {"machine": "ARM64"}),                       # Windows ARM64: refused (limit, §3)
    ("windows-x86_64-py312", {"python_version": (3, 12, 16)}),            # Python 3.12 / 3.13 on Windows: refused
    ("windows-x86_64-py313", {"python_version": (3, 13, 18)}),
    ("windows-x86_64-py310", {"python_version": (3, 10, 11)}),
    ("windows-x86-py311", {"machine": "x86"}),                           # 32-bit
    ("windows-unknown-py311", {"machine": ""}),
)


def test_decision_every_other_windows_combination_is_named_and_refused():
    for label, overrides in REFUSED_ON_WINDOWS:
        _refused_on(label, overrides)


def _refused_on(label, overrides):
    report = _windows(**overrides)
    assert report["label"] == label and report["cell_id"] is None and report["retained"] is False
    assert label in report["refusal"]
    machine, python = overrides.get("machine", "AMD64"), overrides.get("python_version", (3, 11, 18))
    assert constraints.detect_cell_id(sys_platform="win32", machine=machine, python_version=python[:2],
                                      implementation="cpython") is None
    bootstrap = _bootstrap()
    host = bootstrap.detect_host(sys_platform="win32", machine=machine, environ={}, which=lambda n: None,
                                 exists=lambda p: False)
    assert bootstrap.match_cell(host, python)["cell_id"] is None


def test_decision_another_implementation_or_cygwin_is_not_the_cell():
    assert _windows(implementation="pypy")["cell_id"] is None
    assert "not CPython" in _windows(implementation="pypy")["refusal"]
    assert _windows(sys_platform="cygwin")["cell_id"] is None                  # only sys.platform == "win32"
    assert constraints.detect_cell_id(sys_platform="cygwin", machine="AMD64", python_version=(3, 11),
                                      implementation="cpython") is None


def test_decision_a_linux_simulated_without_getuid_has_no_runtime_directory(monkeypatch):
    """``cell.py:103`` (the ``getuid`` cases of the Windows suite): a Linux simulated on a host without
    ``os.getuid`` reports no user manager directory instead of raising ``AttributeError``."""
    monkeypatch.setattr(cell._winfs, "WINDOWS", True)
    monkeypatch.delattr(os, "getuid", raising=False)
    report = cell.detect(sys_platform="linux", machine="x86_64", python_version=(3, 11, 18), sqlite_version="3.53.1",
                         os_release="ID=ubuntu\nVERSION_ID=24.04\n", kernel_release="6.8.0", environ={},
                         which=lambda name: "/usr/bin/" + name, exists=lambda path: True)
    assert report["cell_id"] == "ubuntu2404-x86_64-py311"
    assert report["service_manager"]["evidence"]["user_manager_dir"] is False
    assert report["service_manager"]["available"] is False
    host = _bootstrap().detect_host(sys_platform="linux", machine="x86_64", os_release="ID=ubuntu\nVERSION_ID=24.04\n",
                                    kernel_release="6.8.0", environ={}, which=lambda n: "/usr/bin/" + n,
                                    exists=lambda p: True)
    assert host["service_manager"]["available"] is False


def test_decision_the_windows_lock_is_the_38_packages_closure():
    """D13 / D19 of 4.2.0: 38 packages, not 36: the 36 exact pins of the input file (same versions as every other
    cell) plus colorama (via click) and pywin32 312 (via mcp); no ML package; attested like every lock."""
    assert qualified_runtime.cell_lock(CELL, profile="lexical") is not None
    windows, linux = _lock_versions(CELL), _lock_versions("ubuntu2404-x86_64-py311")
    assert len(windows) == 38 and len(linux) == 36          # the 36 exact pins of tools/locks/411/entree_lexical.txt
    assert set(windows) - set(linux) == WINDOWS_ONLY and set(linux) <= set(windows)
    assert {name: windows[name] for name in linux} == linux
    assert windows["pywin32"] == "312"
    assert not set(windows) & qualified_runtime.ml_closure(extras=("ops", "brief"))
    manifest = _manifest(CELL)
    assert manifest["exclude_newer"] == "2026-11-24T00:00:00Z" and manifest["lock_state"] == "frozen"
    # The artifact lock-windows-x86_64-py311 of windows-dev run 46504533387 (its SHA256SUMS), resolved 2026-11-30.
    assert manifest["pylock_sha256"] == "a2a9183c3e531e48a65bfdf5deb3d4ebc9d8bb0d3fe06f82859fc106f3c8fe7c"
    assert manifest["resolved_at"] == "2026-11-30" and sum(len(item["wheels"]) for item in manifest["artifacts"]) == 40
    assert "x86_64-pc-windows-msvc" in manifest["source"] and "uv 0.13.9" in manifest["source"]
    assert {item["name"]: item["version"] for item in manifest["artifacts"]} == windows
    assert constraints.CELL_FILES[("lexical", CELL)] == qualified_runtime.CELL_LOCKS[("lexical", CELL)][1].name
    measure("windows_lock", packages=len(windows), windows_only=sorted(WINDOWS_ONLY),
            versions=dict(sorted(windows.items())))


def test_decision_every_binary_package_of_the_lock_has_its_cp311_win_amd64_wheel():
    """Every wheel admitted for the cell is ``win_amd64`` or pure; every package with a binary wheel has one for
    CPython 3.11 on ``win_amd64`` (``cp311-cp311`` or the stable ABI ``cp311-abi3``)."""
    from packaging.utils import parse_wheel_filename

    binary = {}
    for item in _manifest(CELL)["artifacts"]:
        tags = set().union(*(parse_wheel_filename(w["filename"])[3] for w in item["wheels"]))
        assert all(qualified_runtime.wheel_compatible_with_cell(w["filename"], CELL) for w in item["wheels"])
        platforms = {tag.platform for tag in tags}
        assert platforms <= {"win_amd64", "any"}, (item["name"], platforms)
        if "win_amd64" in platforms:
            assert any(tag.platform == "win_amd64" and tag.interpreter == "cp311" for tag in tags), item["name"]
            binary[item["name"]] = sorted(w["filename"] for w in item["wheels"])
    assert "pywin32" in binary and "numpy" in binary and "tiktoken" in binary
    measure("windows_binary_wheels", count=len(binary), packages=binary)


WHEELS = (
    ("pkg-1.0-cp311-cp311-win_amd64.whl", True),
    ("pkg-1.0-cp311-abi3-win_amd64.whl", True),
    ("pkg-1.0-cp37-abi3-win_amd64.whl", True),
    ("pkg-1.0-py3-none-any.whl", True),
    ("pkg-1.0-py3-none-win_amd64.whl", True),
    ("pkg-1.0-cp311-cp311-win32.whl", False),                 # 32-bit
    ("pkg-1.0-cp311-cp311-win_arm64.whl", False),             # Windows ARM64
    ("pkg-1.0-cp312-cp312-win_amd64.whl", False),             # another CPython minor
    ("pkg-1.0-cp311-cp311-manylinux_2_17_x86_64.whl", False),
    ("pkg-1.0-cp311-cp311-macosx_11_0_arm64.whl", False),
)


def test_decision_the_windows_cell_admits_win_amd64_cp311_wheels_only():
    for filename, admitted in WHEELS:
        assert qualified_runtime.wheel_compatible_with_cell(filename, CELL) is admitted, filename
    assert qualified_runtime.wheel_compatible_with_cell("pkg-1.0-cp311-cp311-win_amd64.whl",
                                                        "ubuntu2404-x86_64-py311") is False


def test_decision_the_generator_admits_a_pylock_marker_only_when_true_for_the_windows_cell():
    """PEP 751 keeps ``sys_platform == 'win32'`` on colorama and pywin32 in the Windows pylock: admitted (and dropped)
    for the Windows cell when TRUE there; refused without the environment of a cell, or when false."""
    spec = importlib.util.spec_from_file_location("generate_cell_locks_w3", ROOT / "scripts/generate_cell_locks_411.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    url = "https://files.pythonhosted.org/packages/ab/cd/colorama-0.4.6-py2.py3-none-any.whl"

    def pylock(marker):
        return ('lock-version = "1.0"\ncreated-by = "uv"\nrequires-python = ">=3.11"\n\n[[packages]]\n'
                f'name = "colorama"\nversion = "0.4.6"\nmarker = "{marker}"\nwheels = [{{ url = "{url}", '
                f'upload-time = 2022-10-25T02:36:20Z, size = 25335, hashes = {{ sha256 = "{"a" * 64}" }} }}]\n')
    environment = gen.CELL_MARKER_ENVIRONMENTS[CELL]
    assert set(gen.CELL_MARKER_ENVIRONMENTS) == {CELL} and environment["sys_platform"] == "win32"
    parsed = gen.parse_pylock(pylock("sys_platform == 'win32'"), marker_environment=environment)
    assert parsed == [{"name": "colorama", "version": "0.4.6", "wheels": [
        {"filename": url.rsplit("/", 1)[1], "sha256": "a" * 64, "size": 25335, "url": url}]}]
    with pytest.raises(ValueError, match="unsupported pylock package keys for colorama: marker"):
        gen.parse_pylock(pylock("sys_platform == 'win32'"))
    for false in ("sys_platform == 'linux'", "platform_machine == 'ARM64'", "python_version >= '3.12'", "not a marker"):
        with pytest.raises(ValueError, match="not true for the cell"):
            gen.parse_pylock(pylock(false), marker_environment=environment)


def test_decision_e1_only_the_named_standalone_cpython_proven_by_execution_is_admitted():
    """E1: ``MIN_SQLITE`` unchanged; on the Windows cell, route (a) does not exist: the python.org CPython is refused
    (its SQLite 3.45.1 is too old), and so is ANY interpreter that is not the standalone CPython 3.11.18 build
    20261110, whatever its SQLite; a report not obtained by executing the interpreter proves nothing."""
    assert tuple(MIN_SQLITE) == (3, 51, 3) and sqlite_runtime.MIN_VERSION == MIN_SQLITE
    assert sqlite_runtime.STANDALONE_ONLY_CELLS == (CELL,) == tuple(_bootstrap().STANDALONE_ONLY_CELLS)
    assert sqlite_runtime.STANDALONE_CPYTHON[CELL] == _bootstrap().STANDALONE[CELL] == {
        "python": UV_CPYTHON, "megabytes": 49.1, "request": "cpython-3.11.18-windows-x86_64-none"}
    python = "C:\\Users\\u\\.memory-os\\venv\\Scripts\\python.exe"

    def route(report):
        return sqlite_runtime.attestation(report, python=python, cell_id=CELL)

    uv = route(_probed(python=UV_CPYTHON, sqlite=(3, 53, 1), standalone=True, build="20261110"))
    assert (uv["ok"], uv["route"], uv["code"], uv["standalone"]["ok"]) == (True, "i", None, True)
    # What the CPython of uv really says of itself on Windows (run 46502423867): no PYTHON_BUILD_STANDALONE in a
    # Windows sysconfig, the BUILD file 20261110 at the root of the managed installation.
    measured = route(_probed(python=UV_CPYTHON, sqlite=(3, 53, 1), standalone=False, build="20261110"))
    assert (measured["ok"], measured["route"], measured["provider"]) == (True, "i", "python-build-standalone")
    org = route(_probed(python="3.11.9", sqlite=(3, 45, 1), standalone=False, build=None))
    assert (org["ok"], org["route"], org["code"]) == (False, "none", "sqlite_runtime_too_old")
    assert "Route (a) does not exist on this cell" in org["message"] and "cpython-3.11.18-windows-x86_64-none" in org["message"]
    for refused in (_probed(python="3.11.9", sqlite=(3, 53, 1), standalone=False, build=None),    # a fit SQLite
                    _probed(python=UV_CPYTHON, sqlite=(3, 53, 1), standalone=False, build=None),
                    _probed(python=UV_CPYTHON, sqlite=(3, 53, 1), standalone=True, build="20250101"),
                    _probed(python=UV_CPYTHON, sqlite=(3, 53, 1), standalone=True, build=None),
                    _probed(python="3.11.17", sqlite=(3, 53, 1), standalone=True, build="20261110")):
        result = route(refused)
        assert (result["ok"], result["route"], result["code"]) == (False, "none", "standalone_required"), refused
        assert result["message"].startswith("standalone_required: cell windows-x86_64-py311 admits only")
    in_process = {**_probed(python=UV_CPYTHON, sqlite=(3, 53, 1), standalone=True, build="20261110"), "probed": None}
    assert route(in_process)["code"] == "standalone_required"                 # not read back by executing it
    # Every other cell keeps route (a) exactly as before.
    other = sqlite_runtime.attestation(_probed(python="3.11.9", sqlite=(3, 53, 1), standalone=False, build=None),
                                       python="/usr/bin/python3", cell_id="ubuntu2404-x86_64-py311")
    assert (other["route"], other["ok"], other["standalone_only"], other["standalone"]) == ("a", True, False, None)


def test_decision_the_route_i_plan_of_the_windows_cell_names_its_venv_layout():
    plan = sqlite_runtime.standalone_plan(CELL, venv="C:\\Users\\u\\.memory-os\\venv", uv="uv.exe")
    assert plan["request"] == "cpython-3.11.18-windows-x86_64-none" and plan["build"] == "20261110"
    assert plan["python"] == "C:\\Users\\u\\.memory-os\\venv\\Scripts\\python.exe"
    assert plan["acquisitions"][0]["megabytes"] == 49.1
    assert plan["command_lines"][0] == "uv.exe python install cpython-3.11.18-windows-x86_64-none"
    assert plan["command_lines"][2] == ('C:\\Users\\u\\.memory-os\\venv\\Scripts\\python.exe -c "import sqlite3; '
                                        'print(sqlite3.sqlite_version)"')


def test_decision_the_p4_check_passes_on_the_windows_lock_and_refuses_one_package_more():
    """E8 (pure part): ``check_no_extra_packages`` on the Windows cell admits exactly its 38 packages and the product;
    one package more is named; the Linux closure is no substitute (colorama and pywin32 are extra there)."""
    lock = _lock_versions(CELL)
    exact = qualified_runtime.check_no_extra_packages({**lock, "memory-os-ai": "4.3.0"}, profile="lexical",
                                                      extras=("ops", "brief"), cell_id=CELL)
    assert exact["ok"] is True and exact["unexpected"] == {} and exact["installed_count"] == 39
    extra = qualified_runtime.check_no_extra_packages({**lock, "iniconfig": "2.3.0"}, profile="lexical",
                                                      extras=("ops", "brief"), cell_id=CELL)
    assert extra["ok"] is False and extra["unexpected"] == {"iniconfig": "2.3.0"}
    linux = qualified_runtime.check_no_extra_packages(lock, profile="lexical", extras=("ops", "brief"),
                                                      cell_id="ubuntu2404-x86_64-py311")
    assert linux["ok"] is False and set(linux["unexpected"]) == WINDOWS_ONLY


# ---------------------------------------------------------------------------------------------------- POSIX
def test_posix_this_host_is_never_the_windows_cell():
    assert cell.detect()["cell_id"] != CELL and constraints.detect_cell_id() != CELL
    assert cell.detect()["os"] in ("darwin", "linux")


# -------------------------------------------------------------------------------------------------- Windows
def _required_env(name):
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"input {name} absent: only the W3 step of windows-dev.yml provides it (a skip it refuses)")
    return value


def test_windows_the_runner_is_the_windows_cell():
    report = cell.detect()
    measure("runner_cell", cell_id=report["cell_id"], label=report["label"], machine=report["machine"],
            python=report["python_full"], sqlite=report["sqlite_version"], refusal=report["refusal"])
    assert report["cell_id"] == CELL and report["retained"] is True and report["sqlite_ok"] is True
    assert constraints.detect_cell_id() == CELL
    bootstrap = _bootstrap()
    assert bootstrap.match_cell(bootstrap.detect_host(), sys.version_info[:3])["cell_id"] == CELL
    accepted = cell.acceptance(report, profile="lexical")
    assert accepted["ok"] is True and accepted["lock"]["cell_id"] == CELL
    assert cell.acceptance(report, profile="semantic")["reason"] == "profile_not_qualified_on_cell"


def test_windows_the_lock_is_attested_through_winfs():
    """E8 / W0: ``_read_plain_file`` (``qualified_runtime.py:143``, ``O_NOFOLLOW``) now goes through ``_winfs``: the
    embedded lock of the cell is read and attested on Windows, and the constraints locator serves its file."""
    catalog_path, constraints_path, manifest_path = qualified_runtime.CELL_LOCKS[("lexical", CELL)]
    data = qualified_runtime._read_plain_file(manifest_path)
    assert data is not None and data == manifest_path.read_bytes() and b"\r\n" not in data
    attested = qualified_runtime.cell_lock(CELL, profile="lexical")
    assert attested is not None and attested["manifest_sha256"] == qualified_runtime.CELL_LOCK_DIGESTS[("lexical", CELL)][2]
    assert len(qualified_runtime.expected_versions(profile="lexical", extras=("ops", "brief"))) == 38
    served = Path(constraints.path("lexical"))
    assert served == constraints_path and constraints._verify_constraints_file(served, "lexical", CELL)
    measure("lock_through_winfs", manifest=manifest_path.name, sha256=attested["manifest_sha256"])


def test_windows_e1_the_cpython_of_uv_is_admitted_by_execution():
    report = sqlite_runtime.probe_target(sys.executable)
    check = sqlite_runtime.standalone_check(report, CELL)
    result = sqlite_runtime.attestation(report, python=sys.executable, cell_id=CELL)
    measure("e1_uv_cpython", executable=sys.executable, target=report.get("target"), sqlite=report.get("version"),
            standalone_check=check, route=result["route"], code=result["code"])
    assert report["ok"] is True and tuple(map(int, report["version"].split("."))) >= tuple(MIN_SQLITE)
    assert check["ok"] is True and report["target"]["python"] == UV_CPYTHON
    assert (result["ok"], result["route"]) == (True, "i")


def test_windows_e1_the_python_org_cpython_is_refused_by_construction():
    python = _required_env("MEMORY_OS_W3_PYTHON_ORG")
    report = sqlite_runtime.probe_target(python)
    check = sqlite_runtime.standalone_check(report, CELL)
    result = sqlite_runtime.attestation(report, python=python, cell_id=CELL)
    measure("e1_python_org", executable=python, target=report.get("target"), sqlite=report.get("version"),
            code=report.get("code"), standalone_check=check, route=result["route"], attestation_code=result["code"])
    assert report["target"] is not None and report["target"]["python"] != UV_CPYTHON   # it was executed
    assert check["ok"] is False and result["ok"] is False and result["route"] == "none"
    assert result["code"] in ("sqlite_runtime_too_old", "standalone_required")


def _p4(venv):
    python = Path(venv) / "Scripts" / "python.exe"
    probe = ("import importlib.metadata as md, json, os, sys, memory_os_v4\n"
             "from memory_os_v4.ops import qualified_runtime as q\n"
             "cell = 'windows-x86_64-py311'\n"
             "links = {p.name: os.stat(p).st_nlink for p in q.CELL_LOCKS[('lexical', cell)]}\n"
             "print(json.dumps({'package': memory_os_v4.__file__, 'pythonpath': os.environ.get('PYTHONPATH'),\n"
             " 'links': links,\n"
             " 'runtime': q.inspect_current(profile='lexical', extras=('ops', 'brief'), cell_id=cell),\n"
             " 'extra': q.inspect_no_extra_packages(profile='lexical', extras=('ops', 'brief'), cell_id=cell)}))\n")
    # The environment of the runner without any PYTHON* variable (``platform.machine()`` of CPython 3.11 on Windows
    # reads PROCESSOR_ARCHITECTURE; the home directory, USERPROFILE): the product must come from the venv itself.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
    done = subprocess.run([str(python), "-I", "-B", "-c", probe], capture_output=True, text=True, timeout=120,
                          env=env, cwd=str(Path(venv)))
    assert done.returncode == 0, done.stderr
    located = subprocess.run([str(Path(venv) / "Scripts" / "memory-os-constraints.exe"), "lexical"],
                             capture_output=True, text=True, timeout=60, env=env)
    return python, json.loads(done.stdout.strip().splitlines()[-1]), located


def test_windows_e8_the_p4_check_passes_on_the_cell_and_refuses_one_package_more():
    exact_venv = _required_env("MEMORY_OS_W3_P4_EXACT")
    extra_venv = _required_env("MEMORY_OS_W3_P4_EXTRA")
    python, exact, located = _p4(exact_venv)
    # One link per lock file: a hard-linked installation (uv's default on Windows) is refused by the product.
    assert set(exact["links"].values()) == {1}, exact["links"]
    measure("e8_exact", venv=exact_venv, package=exact["package"], runtime_ok=exact["runtime"].get("ok"),
            mismatches=exact["runtime"].get("mismatches"), extra=exact["extra"], constraints=located.stdout.strip())
    assert Path(exact["package"]).is_relative_to(Path(exact_venv)) and "site-packages" in exact["package"]
    assert not exact["pythonpath"]
    assert exact["runtime"]["ok"] is True and exact["runtime"]["cell_id"] == CELL
    assert exact["extra"]["ok"] is True and exact["extra"]["unexpected"] == {} and not exact["extra"]["duplicates"]
    assert exact["extra"]["installed_count"] == 39 and not exact["extra"]["malformed"]      # 38 + memory-os-ai
    assert located.returncode == 0 and Path(located.stdout.strip()).name == (
        "qualified_runtime_constraints_lexical_windows-x86_64-py311_v1.txt")
    _, extra, _ = _p4(extra_venv)
    measure("e8_extra", venv=extra_venv, extra=extra["extra"])
    assert extra["runtime"]["ok"] is True
    assert extra["extra"]["ok"] is False and extra["extra"]["unexpected"] == {"iniconfig": "2.3.0"}
    assert extra["extra"]["installed_count"] == 40


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
