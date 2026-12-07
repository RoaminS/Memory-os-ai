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
  W3 r1 (Codex W3 r1): B1, the installation is hashed BY THE PRODUCT under the home of the venv's ``pyvenv.cfg``
  (= the reported ``base_prefix``) and must be byte for byte the named build (``STANDALONE_BINARIES``), a ``BUILD``
  planted on a copy of python.org refused; B2, the architecture is native (``IsWow64Process2``) with
  ``PROCESSOR_ARCHITECTURE`` removed or forged; the displayed route (i) commands run in Windows PowerShell 5.1.
- ``test_posix_*``: a POSIX host is never the Windows cell.
- ``test_decision_*``: the pure parts, on every system (the cell facts, the lock of 37 packages, the wheel tags, the
  E1 rule, the P4 check on the Windows lock).

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import hashlib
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
WINDOWS_ONLY = {"pywin32"}  # 4.3.1: colorama is gone (click >= 8.5.0 no longer requires it)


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


# 4.3.0 W3 r1 (B2): the Windows architecture facts (IsWow64Process2: process and native machines; sysconfig platform;
# pointer width), injected. The first is the runner; the others are what an ARM64 Windows, WOW64 or a 32-bit build say.
WIN_X64 = {"process": 0x0000, "native": 0x8664, "platform": "win-amd64", "pointer_bits": 64, "error": None}
WIN_ARM64 = {"process": 0x0000, "native": 0xAA64, "platform": "win-arm64", "pointer_bits": 64, "error": None}
X64_EMULATED_ON_ARM64 = {"process": 0x0000, "native": 0xAA64, "platform": "win-amd64", "pointer_bits": 64,
                         "error": None}                     # IsWow64Process2 says UNKNOWN for an emulated x64 process
WOW64_X86_ON_X64 = {"process": 0x014C, "native": 0x8664, "platform": "win32", "pointer_bits": 32, "error": None}
WOW64_X86_ON_ARM64 = {"process": 0x014C, "native": 0xAA64, "platform": "win32", "pointer_bits": 32, "error": None}
X86_BUILD_NOT_WOW64 = {"process": 0x0000, "native": 0x8664, "platform": "win32", "pointer_bits": 32, "error": None}
X64_PLATFORM_32_BIT = {"process": 0x0000, "native": 0x8664, "platform": "win-amd64", "pointer_bits": 32, "error": None}
UNREADABLE = {"process": None, "native": None, "platform": "win-amd64", "pointer_bits": 64,
              "error": "OSError: [Errno 38] IsWow64Process2 is not exported by kernel32"}


def _windows(**overrides):
    facts = {"sys_platform": "win32", "windows_facts": WIN_X64, "python_version": (3, 11, 18),
             "implementation": "cpython", "sqlite_version": "3.53.1", "environ": {}, "which": lambda name: None,
             "exists": lambda path: False}
    facts.update(overrides)
    return cell.detect(**facts)


def _probed(*, python, sqlite, standalone, build, executable="C:\\x\\Scripts\\python.exe", base_prefix="C:\\x"):
    """A ``probe_target`` report of an interpreter that was EXECUTED (``probed`` set), with what it said of itself."""
    ok = tuple(sqlite) >= tuple(MIN_SQLITE)
    return {"ok": ok, "code": None if ok else "sqlite_runtime_too_old", "version": ".".join(map(str, sqlite)),
            "minimum": ".".join(map(str, MIN_SQLITE)), "fts5": True, "writes": "none", "probed": str(executable),
            "checks": {"loaded": True, "version": ok, "json1": True, "wal_compiled": True},
            "target": {"executable": str(executable), "base_prefix": str(base_prefix), "python": python,
                       "implementation": "cpython", "standalone": standalone, "build": build, "sys_version": python}}


# ------------------------------------------------------------------------------------------------- decisions
def test_decision_windows_x86_64_cpython_311_is_the_sixth_retained_cell():
    """No parametrization in this module: ``winfs_report.py --tests`` compares the JUnit names with the functions.
    B2: on Windows ``machine`` (what ``platform.machine()`` would say) is not read: whatever it holds, the native
    facts decide."""
    for machine in ("AMD64", "amd64", "x86_64", "ARM64", "x86", ""):
        _retained_on(machine)


def _retained_on(machine):
    report = _windows(machine=machine)
    assert report["cell_id"] == report["label"] == CELL and report["retained"] is True and report["refusal"] is None
    assert report["os"] == "windows" and report["arch"] == "x86_64" and report["sqlite_ok"] is True
    assert report["machine"] == "AMD64" and report["windows_architecture"]["native"] == "AMD64"
    assert report["windows_architecture"]["process"] == "native" and report["windows_architecture"]["code"] is None
    assert report["service_manager"] == {"kind": None, "available": False, "evidence": {},
                                         "attestation": "presence only"}                     # D11: no manager
    assert cell.RETAINED_CELLS[-1] == CELL and CELL not in cell.SEMANTIC_CELLS
    assert constraints.detect_cell_id(sys_platform="win32", machine=machine, python_version=(3, 11),
                                      implementation="cpython", windows_facts=WIN_X64) == CELL
    bootstrap = _bootstrap()
    host = bootstrap.detect_host(sys_platform="win32", machine=machine, environ={}, which=lambda n: None,
                                 exists=lambda p: False, windows_facts=WIN_X64)
    assert host["os"] == "windows" and bootstrap.match_cell(host, (3, 11, 18))["cell_id"] == CELL
    assert bootstrap.CELLS[CELL] == cell._CELL_FACTS[CELL] == constraints._CELL_FACTS[CELL]


REFUSED_ON_WINDOWS = (
    ("windows-arm64-py311", {"windows_facts": WIN_ARM64}, "is not one of the retained cells"),   # ARM64 (§3)
    ("windows-x86_64-py312", {"python_version": (3, 12, 16)}, "is not one of the retained cells"),
    ("windows-x86_64-py313", {"python_version": (3, 13, 18)}, "is not one of the retained cells"),
    ("windows-x86_64-py310", {"python_version": (3, 10, 11)}, "is not one of the retained cells"),
    ("windows-inconsistent-py311", {"windows_facts": X64_EMULATED_ON_ARM64}, "windows_architecture_mismatch"),
    ("windows-inconsistent-py311", {"windows_facts": WOW64_X86_ON_X64}, "windows_architecture_mismatch"),
    ("windows-inconsistent-py311", {"windows_facts": WOW64_X86_ON_ARM64}, "windows_architecture_mismatch"),
    ("windows-inconsistent-py311", {"windows_facts": X86_BUILD_NOT_WOW64}, "windows_architecture_mismatch"),
    ("windows-inconsistent-py311", {"windows_facts": X64_PLATFORM_32_BIT}, "windows_architecture_mismatch"),
    ("windows-unattested-py311", {"windows_facts": UNREADABLE}, "windows_architecture_unattested"),
)


def test_decision_every_other_windows_combination_is_named_and_refused():
    for label, overrides, words in REFUSED_ON_WINDOWS:
        _refused_on(label, overrides, words)


def _refused_on(label, overrides, words):
    report = _windows(**overrides)
    assert report["label"] == label and report["cell_id"] is None and report["retained"] is False
    assert label in report["refusal"] and words in report["refusal"], report["refusal"]
    facts, python = overrides.get("windows_facts", WIN_X64), overrides.get("python_version", (3, 11, 18))
    assert constraints.detect_cell_id(sys_platform="win32", machine="AMD64", python_version=python[:2],
                                      implementation="cpython", windows_facts=facts) is None
    bootstrap = _bootstrap()
    host = bootstrap.detect_host(sys_platform="win32", machine="AMD64", environ={}, which=lambda n: None,
                                 exists=lambda p: False, windows_facts=facts)
    found = bootstrap.match_cell(host, python)
    assert (found["cell_id"], found["label"], found["refusal"]) == (None, label, report["refusal"])


def test_decision_b2_an_inconsistent_windows_architecture_is_refused_naming_both_machines():
    """Codex W3 r1 B2: native ARM64 with an emulated x64 interpreter, a WOW64 32-bit interpreter, a 32-bit build:
    refused by name, the native machine and the interpreter's both named; never the x86_64 cell."""
    for facts, native, interpreter in ((X64_EMULATED_ON_ARM64, "native machine ARM64", "win-amd64"),
                                       (WOW64_X86_ON_X64, "native machine AMD64", "WOW64 I386 process"),
                                       (WOW64_X86_ON_ARM64, "native machine ARM64", "WOW64 I386 process"),
                                       (X86_BUILD_NOT_WOW64, "native machine AMD64", "win32 (I386, 32-bit"),
                                       (X64_PLATFORM_32_BIT, "native machine AMD64", "32-bit pointers")):
        decided = cell.windows_architecture(facts)
        assert decided["arch"] is None and decided["code"] == "windows_architecture_mismatch"
        assert native in decided["refusal"] and interpreter in decided["refusal"], decided["refusal"]
        assert _windows(windows_facts=facts)["refusal"].endswith(decided["refusal"])
    unreadable = cell.windows_architecture(UNREADABLE)
    assert (unreadable["arch"], unreadable["code"]) == (None, "windows_architecture_unattested")
    assert "IsWow64Process2" in unreadable["refusal"] and "PROCESSOR_ARCHITECTURE" in unreadable["refusal"]
    arm64 = cell.windows_architecture(WIN_ARM64)
    assert (arm64["arch"], arm64["code"], arm64["machine"]) == ("arm64", None, "ARM64")    # consistent, not retained


def test_decision_b2_unreadable_facts_refuse_in_the_three_copies(monkeypatch):
    """``IsWow64Process2`` absent or failing: ``windows_architecture_unattested`` in the product, the constraints
    locator and the bootstrap (their readers fail closed); never a fallback on ``platform.machine()``."""
    import ctypes
    import types

    def absent(*args, **kwargs):
        raise OSError(38, "IsWow64Process2 is not exported by kernel32")
    monkeypatch.setattr(cell._winfs, "process_machines", absent)
    monkeypatch.setattr(constraints, "_winfs", lambda: types.SimpleNamespace(process_machines=absent))
    monkeypatch.setattr(ctypes, "WinDLL", absent, raising=False)
    monkeypatch.setattr("platform.machine", lambda: pytest.fail("platform.machine() read on Windows"))
    bootstrap = _bootstrap()
    for facts in (cell.windows_machine_facts(), constraints._windows_machine_facts(), bootstrap.windows_machine_facts()):
        assert facts["process"] is None and facts["native"] is None and "OSError" in facts["error"]
    report = _windows(windows_facts=cell._READ)
    assert report["cell_id"] is None and "windows_architecture_unattested" in report["refusal"]
    assert constraints.detect_cell_id(sys_platform="win32", python_version=(3, 11), implementation="cpython") is None
    host = bootstrap.detect_host(sys_platform="win32", environ={}, which=lambda n: None, exists=lambda p: False)
    assert host["windows_architecture"]["code"] == "windows_architecture_unattested"
    assert bootstrap.match_cell(host, (3, 11, 18))["cell_id"] is None


def test_decision_b2_platform_machine_and_processor_architecture_are_never_read_on_windows(monkeypatch):
    """With the native facts measured (``_winfs.process_machines``, here simulated as the runner answers), the cell is
    found while ``platform.machine()`` would fail and ``PROCESSOR_ARCHITECTURE`` says ARM64."""
    monkeypatch.setattr("platform.machine", lambda: pytest.fail("platform.machine() read on Windows"))
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "ARM64")
    monkeypatch.setattr(cell._winfs, "process_machines", lambda: (0x0000, 0x8664))
    monkeypatch.setattr(cell.sysconfig, "get_platform", lambda: "win-amd64")
    report = _windows(windows_facts=cell._READ)
    assert report["cell_id"] == CELL and report["machine"] == "AMD64", report["refusal"]
    assert report["windows_architecture"]["platform"] == "win-amd64"


def test_decision_b2_the_three_copies_apply_the_same_rule():
    """The product (``ops/cell.py``), the constraints locator and the bootstrap: same constants, and the same answer
    for every combination of the four facts (machines known and unknown, platforms, widths, unreadable)."""
    bootstrap = _bootstrap()
    assert cell.WINDOWS_MACHINE_NAMES == constraints._WINDOWS_MACHINE_NAMES == bootstrap.WINDOWS_MACHINE_NAMES
    assert cell.WINDOWS_NATIVE_ARCH == constraints._WINDOWS_NATIVE_ARCH == bootstrap.WINDOWS_NATIVE_ARCH
    assert cell.WINDOWS_INTERPRETER_MACHINES == constraints._WINDOWS_INTERPRETER_MACHINES \
        == bootstrap.WINDOWS_INTERPRETER_MACHINES
    machines = (None, 0x0000, 0x014C, 0x01C4, 0x8664, 0xAA64, 0x1234)
    platforms = ("win-amd64", "win-arm64", "win32", "win-arm32", "linux-x86_64", None)
    compared = 0
    for process in machines:
        for native in machines:
            for interpreter in platforms:
                for bits in (32, 64):
                    facts = {"process": process, "native": native, "platform": interpreter, "pointer_bits": bits,
                             "error": None if process is not None and native is not None else "OSError: x"}
                    product = cell.windows_architecture(facts)
                    assert constraints._windows_architecture(facts) == product == bootstrap.windows_architecture(facts)
                    compared += 1
                    retained = product["arch"] == "x86_64"
                    assert retained is (process == 0 and native == 0x8664 and interpreter == "win-amd64"
                                        and bits == 64), facts
    assert compared == 7 * 7 * 6 * 2
    measured = (cell.windows_machine_facts(), constraints._windows_machine_facts(), bootstrap.windows_machine_facts())
    assert all(set(facts) == {"process", "native", "platform", "pointer_bits", "error"} for facts in measured)
    assert len({(f["process"], f["native"], f["platform"], f["pointer_bits"]) for f in measured}) == 1, measured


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


def test_decision_the_windows_lock_is_the_37_packages_closure():
    """D13 / D19 of 4.2.0: 37 packages since 4.3.1 (38 in 4.3.0), not 36: the 36 exact pins of the input file (same
    versions as every other cell) plus pywin32 312 (via mcp); colorama is absent (click >= 8.5.0 no longer requires
    it); no ML package; attested like every lock."""
    assert qualified_runtime.cell_lock(CELL, profile="lexical") is not None
    windows, linux = _lock_versions(CELL), _lock_versions("ubuntu2404-x86_64-py311")
    assert len(windows) == 37 and len(linux) == 36          # the 36 exact pins of tools/locks/411/entree_lexical.txt
    assert set(windows) - set(linux) == WINDOWS_ONLY and set(linux) <= set(windows)
    assert {name: windows[name] for name in linux} == linux
    assert windows["pywin32"] == "312" and "colorama" not in windows
    assert not set(windows) & qualified_runtime.ml_closure(extras=("ops", "brief"))
    manifest = _manifest(CELL)
    assert manifest["exclude_newer"] == "2026-12-07T00:00:00Z" and manifest["lock_state"] == "frozen"
    # 4.3.1: pylock.windows-x86_64-py311.toml of tools/411/locks-figes-20261207 (resolved locally, 2026-12-07).
    assert manifest["pylock_sha256"] == "c58f312f05598c63351e2fc9ca6c0fc67d0a113070e901acb0f22c581a3164ca"
    assert manifest["resolved_at"] == "2026-12-07" and sum(len(item["wheels"]) for item in manifest["artifacts"]) == 40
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
    """PEP 751 keeps ``sys_platform == 'win32'`` on colorama and pywin32 in the Windows pylock of 4.3.0 (on pywin32
    only since 4.3.1; colorama stays a synthetic example here): admitted (and dropped)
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
    for false in ("sys_platform == 'linux'", "platform_machine == 'ARM64'", "python_version >= '3.12'"):
        with pytest.raises(ValueError, match="not true for the cell"):
            gen.parse_pylock(pylock(false), marker_environment=environment)
    # Codex W3 r1 (non-blocking): a marker that reads a fact unknown for the cell (its placeholder value would decide)
    # or any variable that is not a known fact is refused, whatever it evaluates to; the shipped marker still passes.
    for unknown in ("sys_platform == 'win32' and platform_release == ''", "platform_version != '10.0.26100'",
                    "platform_release == '' or sys_platform == 'win32'", "os.name == 'nt'", "extras == ''",
                    "'win32' in sys_platform and dependency_groups == ''", "not a marker"):
        with pytest.raises(ValueError, match="depends on facts unknown for the cell"):
            gen.parse_pylock(pylock(unknown), marker_environment=environment)
    assert gen.marker_variables("sys_platform == 'win32' and 'and platform_release' in os_name") == {"sys_platform",
                                                                                                   "os_name"}
    assert gen.CELL_MARKER_UNKNOWN_FACTS == {"platform_release", "platform_version"}


PINNED = sqlite_runtime.STANDALONE_BINARIES[CELL]


def _installation(root, *, contents=None, build="20261110", launcher=None, home=None, config=True):
    """A managed installation and its venv ON DISK. ``contents``: the bytes of the pinned files (default: bytes that
    are NOT those of the named build); the venv launcher is the installation's own unless ``launcher`` is given."""
    base = root / "uv-python" / "cpython-3.11.18-windows-x86_64-none"
    contents = dict(contents or {relative: f"not the build: {relative}\n".encode() for relative in PINNED["files"]})
    base.mkdir(parents=True)
    for relative, data in contents.items():
        target = base.joinpath(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    if build is not None:
        (base / "BUILD").write_text(build + "\n", encoding="utf-8")
    venv = root / "venv"
    (venv / "Scripts").mkdir(parents=True)
    python = venv / "Scripts" / "python.exe"
    python.write_bytes(contents[PINNED["launcher"]] if launcher is None else launcher)
    if config:
        (venv / "pyvenv.cfg").write_text(f"home = {base if home is None else home}\ninclude-system-site-packages = "
                                         "false\nversion = 3.11.18\n", encoding="utf-8")
    return base, python


def _named_contents():
    return {relative: f"the named build: {relative}\n".encode() for relative in PINNED["files"]}


def _as_named(monkeypatch, contents):
    """The bytes of ``contents`` play the named build (its pinned digests become theirs); the rule is unchanged."""
    monkeypatch.setitem(sqlite_runtime.STANDALONE_BINARIES, CELL, {
        **PINNED, "files": {relative: hashlib.sha256(data).hexdigest() for relative, data in contents.items()}})


def _uv_report(base, python, *, version=UV_CPYTHON, sqlite=(3, 53, 1), standalone=False, build="20261110"):
    return _probed(python=version, sqlite=sqlite, standalone=standalone, build=build, executable=python,
                   base_prefix=base)


def _route(report):
    return sqlite_runtime.attestation(report, python=report["probed"], cell_id=CELL)


def test_decision_e1_the_pinned_binaries_and_their_provenance():
    """B1: MIN_SQLITE unchanged; the named build is identified by the SHA-256 of its binaries (the four that read
    SQLite, the C runtime, the venv launcher), from the official install_only_stripped asset of release 20261110 (the
    one uv installs); same
    constant in the bootstrap."""
    assert tuple(MIN_SQLITE) == (3, 51, 3) and sqlite_runtime.MIN_VERSION == MIN_SQLITE
    bootstrap = _bootstrap()
    assert sqlite_runtime.STANDALONE_ONLY_CELLS == (CELL,) == tuple(bootstrap.STANDALONE_ONLY_CELLS)
    assert sqlite_runtime.STANDALONE_CPYTHON[CELL] == bootstrap.STANDALONE[CELL] == {
        "python": UV_CPYTHON, "megabytes": 25.5, "request": "cpython-3.11.18-windows-x86_64-none"}
    assert sqlite_runtime.STANDALONE_BINARIES == bootstrap.STANDALONE_BINARIES
    assert set(sqlite_runtime.STANDALONE_BINARIES) == {CELL}
    assert PINNED["distribution"] == "cpython-3.11.18+20261110-x86_64-pc-windows-msvc"
    assert PINNED["archive"] == PINNED["distribution"] + "-install_only_stripped.tar.gz"
    assert PINNED["archive_sha256"] == "f31751f4a8483f5ac7cd77ad83f8dfb80d9f2a7245bff1585e27516c777fb46f"
    assert {"python.exe", "python311.dll", "DLLs/sqlite3.dll", "DLLs/_sqlite3.pyd"} <= set(PINNED["files"])
    assert PINNED["launcher"] == "Lib/venv/scripts/nt/python.exe" and PINNED["launcher"] in PINNED["files"]
    assert all(len(digest) == 64 and int(digest, 16) >= 0 for digest in PINNED["files"].values())
    assert len(set(PINNED["files"].values())) == len(PINNED["files"])


def test_decision_e1_the_named_build_proven_by_its_own_binaries_is_admitted(tmp_path, monkeypatch):
    contents = _named_contents()
    _as_named(monkeypatch, contents)
    base, python = _installation(tmp_path, contents=contents)
    for standalone in (True, False):         # False: what the CPython of uv says on Windows (no sysconfig flag)
        report = _uv_report(base, python, standalone=standalone)
        check = sqlite_runtime.standalone_check(report, CELL)
        assert check["ok"] is True and check["code"] is None and check["build_state"] == "attested", check
        installation = check["installation"]
        assert installation["ok"] is True and installation["build"] == "20261110" and installation["home"] == str(base)
        assert not installation["mismatches"] and not installation["unreadable"]
        assert len(installation["files"]) == len(PINNED["files"]) + 1                        # + the venv launcher
        result = _route(report)
        assert (result["ok"], result["route"], result["code"], result["provider"]) == (
            True, "i", None, "python-build-standalone")


def test_decision_e1_a_build_file_planted_on_another_cpython_is_refused(tmp_path):
    """Codex W3 r1 B1, the counter-example: a CPython 3.11.18 that is not the named build, a fit SQLite, and a BUILD
    file saying 20261110 next to it. The BUILD fact holds; the binaries do not: refused."""
    base, python = _installation(tmp_path)                                  # real pins, other bytes, BUILD planted
    report = _uv_report(base, python, standalone=True)
    check = sqlite_runtime.standalone_check(report, CELL)
    assert (check["ok"], check["code"], check["build_state"]) == (False, "standalone_binaries_mismatch", "attested")
    assert check["checks"]["build"] is True and check["checks"]["binaries"] is False and check["checks"]["home"] is True
    assert set(check["installation"]["mismatches"]) == set(PINNED["files"]) | {"<venv launcher> " + str(python)}
    result = _route(report)
    assert (result["ok"], result["route"], result["code"]) == (False, "none", "standalone_required")
    assert "standalone_binaries_mismatch" in result["message"] and "admits only the standalone CPython" in result["message"]


def test_decision_e1_one_altered_binary_or_launcher_is_refused_by_name(tmp_path, monkeypatch):
    contents = _named_contents()
    _as_named(monkeypatch, contents)
    base, python = _installation(tmp_path / "dll", contents=contents)
    (base / "DLLs" / "sqlite3.dll").write_bytes(contents["DLLs/sqlite3.dll"] + b"\0")
    check = sqlite_runtime.standalone_check(_uv_report(base, python), CELL)
    assert (check["code"], check["installation"]["mismatches"]) == ("standalone_binaries_mismatch", ["DLLs/sqlite3.dll"])
    base, python = _installation(tmp_path / "launcher", contents=contents, launcher=b"another python.exe\n")
    check = sqlite_runtime.standalone_check(_uv_report(base, python), CELL)
    assert check["code"] == "standalone_binaries_mismatch"
    assert check["installation"]["mismatches"] == ["<venv launcher> " + str(python)]
    base, python = _installation(tmp_path / "missing", contents=contents)
    (base / "python311.dll").unlink()
    check = sqlite_runtime.standalone_check(_uv_report(base, python), CELL)
    assert (check["code"], check["installation"]["unreadable"]) == ("standalone_binaries_unattested", ["python311.dll"])


def test_decision_e1_the_home_of_pyvenv_cfg_must_be_the_reported_base_prefix(tmp_path, monkeypatch):
    """``home`` (read by the product) and ``base_prefix`` (said by the executed interpreter) are the same final
    directory, else refused: the binaries are never hashed elsewhere than where the interpreter runs from."""
    contents = _named_contents()
    _as_named(monkeypatch, contents)
    other, _ = _installation(tmp_path / "other", contents=contents)            # a conformant copy elsewhere
    base, python = _installation(tmp_path / "home", contents=contents, home=other)
    check = sqlite_runtime.standalone_check(_uv_report(base, python), CELL)
    assert (check["ok"], check["code"], check["checks"]["home"]) == (False, "standalone_home_mismatch", False)
    assert check["installation"]["files"] == {}                                  # nothing hashed under the wrong root
    assert _route(_uv_report(base, python))["code"] == "standalone_required"
    assert sqlite_runtime.standalone_check(_uv_report(other, python), CELL)["ok"] is True    # the very same root
    _, python = _installation(tmp_path / "right", contents=contents)            # home: its own installation
    check = sqlite_runtime.standalone_check(_uv_report(other, python), CELL)     # base_prefix said: another one
    assert check["code"] == "standalone_home_mismatch"
    base, python = _installation(tmp_path / "noconfig", contents=contents, config=False)
    assert sqlite_runtime.standalone_check(_uv_report(base, python), CELL)["code"] == "standalone_home_unattested"
    base, python = _installation(tmp_path / "twohomes", contents=contents)
    config = python.parent.parent / "pyvenv.cfg"
    config.write_text(config.read_text(encoding="utf-8") + f"home = {other}\n", encoding="utf-8")
    assert sqlite_runtime.standalone_check(_uv_report(base, python), CELL)["code"] == "standalone_home_unattested"
    base, python = _installation(tmp_path / "absent", contents=contents, home=tmp_path / "nowhere")
    assert sqlite_runtime.standalone_check(_uv_report(base, python), CELL)["code"] == "standalone_home_unattested"


def test_decision_e1_a_pinned_binary_reached_through_a_link_is_never_read(tmp_path, monkeypatch):
    """The product opens every pinned file without following a link (``_winfs``): a file or a directory replaced
    by a link to conformant bytes is unattested, never hashed through the link."""
    contents = _named_contents()
    _as_named(monkeypatch, contents)
    elsewhere, _ = _installation(tmp_path / "elsewhere", contents=contents)
    base, python = _installation(tmp_path / "file", contents=contents)
    (base / "python311.dll").unlink()
    os.symlink(elsewhere / "python311.dll", base / "python311.dll")
    check = sqlite_runtime.standalone_check(_uv_report(base, python), CELL)
    assert (check["code"], check["installation"]["unreadable"]) == ("standalone_binaries_unattested", ["python311.dll"])
    base, python = _installation(tmp_path / "directory", contents=contents)
    for item in (base / "DLLs").iterdir():
        item.unlink()
    (base / "DLLs").rmdir()
    os.symlink(elsewhere / "DLLs", base / "DLLs", target_is_directory=True)
    check = sqlite_runtime.standalone_check(_uv_report(base, python), CELL)
    assert check["code"] == "standalone_binaries_unattested"
    assert sorted(check["installation"]["unreadable"]) == ["DLLs/_sqlite3.pyd", "DLLs/sqlite3.dll"]


def test_decision_e1_the_root_is_identified_once_then_hashed_under_it(tmp_path, monkeypatch):
    """Codex W3 r2 B1: ``standalone_installation`` identifies the root (home of ``pyvenv.cfg`` = reported
    ``base_prefix``) once, holds it, and only then hashes; ``checkpoint`` (the injection point of the Windows tests)
    runs exactly once, after the identification and before any file is read."""
    contents = _named_contents()
    _as_named(monkeypatch, contents)
    base, python = _installation(tmp_path, contents=contents)
    seen = []
    checked = sqlite_runtime.standalone_installation(python, base, CELL, checkpoint=lambda result: seen.append(
        (result["root"], dict(result["files"]), result["build"])))
    assert checked["ok"] is True and len(seen) == 1
    root, files, build = seen[0]
    assert files == {} and build is None and os.path.normcase(root) == os.path.normcase(
        sqlite_runtime.plain_final_path(os.path.realpath(base)))
    assert sqlite_runtime.standalone_installation(python, tmp_path, CELL, checkpoint=pytest.fail)["code"] == \
        "standalone_home_mismatch"                                  # refused before the checkpoint: nothing hashed


def test_decision_e1_every_other_fact_is_still_required(tmp_path, monkeypatch):
    """BUILD stays an additional check (read by the product under the home); the exact Python, a fit SQLite read
    back, a report obtained by EXECUTING the interpreter; python.org refused; every other cell keeps route (a)."""
    contents = _named_contents()
    _as_named(monkeypatch, contents)
    base, python = _installation(tmp_path / "nobuild", contents=contents, build=None)
    assert sqlite_runtime.standalone_check(_uv_report(base, python), CELL)["code"] == "standalone_build_unattested"
    base, python = _installation(tmp_path / "otherbuild", contents=contents, build="20250101")
    assert sqlite_runtime.standalone_check(_uv_report(base, python), CELL)["code"] == "standalone_build_mismatch"
    base, python = _installation(tmp_path / "named", contents=contents)
    # The child's word on BUILD is not used: the product reads the file itself.
    assert sqlite_runtime.standalone_check(_uv_report(base, python, build=None), CELL)["ok"] is True
    assert sqlite_runtime.standalone_check(_uv_report(base, python, version="3.11.17"), CELL)["code"] == \
        "standalone_python_mismatch"
    org = _route(_uv_report(base, python, version="3.11.9", sqlite=(3, 45, 1)))
    assert (org["ok"], org["route"], org["code"]) == (False, "none", "sqlite_runtime_too_old")
    assert "Route (a) does not exist on this cell" in org["message"] and "cpython-3.11.18-windows-x86_64-none" in org["message"]
    for refused in (_uv_report(base, python, version="3.11.9"), _uv_report(base, python, version="3.11.17")):
        result = _route(refused)
        assert (result["ok"], result["route"], result["code"]) == (False, "none", "standalone_required"), refused
        assert result["message"].startswith("standalone_required: cell windows-x86_64-py311 admits only")
    in_process = {**_uv_report(base, python), "probed": None}
    assert sqlite_runtime.attestation(in_process, python=str(python), cell_id=CELL)["code"] == "standalone_required"
    other = sqlite_runtime.attestation(_probed(python="3.11.9", sqlite=(3, 53, 1), standalone=False, build=None),
                                       python="/usr/bin/python3", cell_id="ubuntu2404-x86_64-py311")
    assert (other["route"], other["ok"], other["standalone_only"], other["standalone"]) == ("a", True, False, None)


def test_decision_the_route_i_plan_of_the_windows_cell_names_its_venv_layout_in_powershell():
    """The commands shown on the Windows cell are Windows PowerShell 5.1 commands (Codex W3 r1): the call operator,
    single quotes (literal, quote doubled), no ``&&`` (a ``$LASTEXITCODE`` check instead). POSIX is unchanged."""
    plan = sqlite_runtime.standalone_plan(CELL, venv="C:\\Users\\o'k u\\.memory-os\\venv", uv="uv.exe")
    assert plan["request"] == "cpython-3.11.18-windows-x86_64-none" and plan["build"] == "20261110"
    assert plan["python"] == "C:\\Users\\o'k u\\.memory-os\\venv\\Scripts\\python.exe" and plan["shell"] == "powershell"
    assert plan["acquisitions"][0]["megabytes"] == 25.5
    assert plan["command_lines"] == [
        "& 'uv.exe' python install cpython-3.11.18-windows-x86_64-none",
        "& 'uv.exe' venv --python cpython-3.11.18-windows-x86_64-none --managed-python --no-python-downloads "
        "'C:\\Users\\o''k u\\.memory-os\\venv'",
        "& 'C:\\Users\\o''k u\\.memory-os\\venv\\Scripts\\python.exe' -c 'import sqlite3; print(sqlite3.sqlite_version)'"]
    chained = sqlite_runtime.install_commands(plan)
    assert chained == plan["command_lines"][0] + "; if ($LASTEXITCODE -eq 0) { " + plan["command_lines"][1] + " }"
    assert "&&" not in chained and "&&" not in sqlite_runtime.refusal_message(
        {"code": "sqlite_runtime_too_old", "version": "3.45.1", "minimum": "3.51.3"}, cell_id=CELL, remedy=plan)
    assert sqlite_runtime.powershell_line(["a b", "$x", "it\u2019s", "x,y", "-c"]) == "& 'a b' '$x' 'it\u2019\u2019s' 'x,y' -c"
    posix = sqlite_runtime.standalone_plan("ubuntu2404-x86_64-py311", venv="/home/u/my venv", uv="/opt/uv")
    assert posix["shell"] == "posix" and posix["command_lines"][1].endswith("--no-python-downloads '/home/u/my venv'")
    assert sqlite_runtime.install_commands(posix) == " && ".join(posix["command_lines"][:2])


def test_decision_the_p4_check_passes_on_the_windows_lock_and_refuses_one_package_more():
    """E8 (pure part): ``check_no_extra_packages`` on the Windows cell admits exactly its 37 packages and the product;
    one package more is named; the Linux closure is no substitute (pywin32 is extra there)."""
    lock = _lock_versions(CELL)
    exact = qualified_runtime.check_no_extra_packages({**lock, "memory-os-ai": "4.3.0"}, profile="lexical",
                                                      extras=("ops", "brief"), cell_id=CELL)
    assert exact["ok"] is True and exact["unexpected"] == {} and exact["installed_count"] == 38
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
    assert len(qualified_runtime.expected_versions(profile="lexical", extras=("ops", "brief"))) == 37
    served = Path(constraints.path("lexical"))
    assert served == constraints_path and constraints._verify_constraints_file(served, "lexical", CELL)
    measure("lock_through_winfs", manifest=manifest_path.name, sha256=attested["manifest_sha256"])


def test_windows_e1_the_cpython_of_uv_is_admitted_by_execution():
    """B1 on the runner: the venv of the CPython installed by ``uv python install`` (the interpreter running this
    step) is executed, then its installation is hashed BY THIS PROCESS under the home of its ``pyvenv.cfg``: every
    pinned binary, taken from the official archive, is byte for byte the one uv installed."""
    report = sqlite_runtime.probe_target(sys.executable)
    check = sqlite_runtime.standalone_check(report, CELL)
    result = sqlite_runtime.attestation(report, python=sys.executable, cell_id=CELL)
    installation = check.get("installation") or {}
    measure("e1_uv_cpython", executable=sys.executable, target=report.get("target"), sqlite=report.get("version"),
            standalone_check={key: value for key, value in check.items() if key != "installation"},
            installation={key: installation.get(key) for key in ("code", "config", "home", "base_prefix", "root",
                                                                  "build", "files", "mismatches", "unreadable")},
            route=result["route"], code=result["code"])
    assert report["ok"] is True and tuple(map(int, report["version"].split("."))) >= tuple(MIN_SQLITE)
    assert installation["ok"] is True, installation
    assert installation["build"] == "20261110" and not installation["mismatches"] and not installation["unreadable"]
    assert all(entry["found"] == entry["expected"] for entry in installation["files"].values())
    assert check["ok"] is True and report["target"]["python"] == UV_CPYTHON
    assert (result["ok"], result["route"]) == (True, "i")


def test_windows_e1_the_python_org_cpython_is_refused_by_construction():
    python = _required_env("MEMORY_OS_W3_PYTHON_ORG")
    report = sqlite_runtime.probe_target(python)
    check = sqlite_runtime.standalone_check(report, CELL)
    result = sqlite_runtime.attestation(report, python=python, cell_id=CELL)
    installation = check.get("installation") or {}
    measure("e1_python_org", executable=python, target=report.get("target"), sqlite=report.get("version"),
            code=report.get("code"), standalone_check={key: value for key, value in check.items() if key != "installation"},
            installation_code=installation.get("code"), route=result["route"], attestation_code=result["code"])
    assert report["target"] is not None and report["target"]["python"] != UV_CPYTHON   # it was executed
    assert check["ok"] is False and result["ok"] is False and result["route"] == "none"
    assert result["code"] in ("sqlite_runtime_too_old", "standalone_required")
    assert installation.get("ok") is False


def test_windows_e1_a_build_file_planted_on_the_python_org_cpython_is_refused(tmp_path):
    """B1 on the runner (Codex W3 r1): a copy of the python.org installation with a planted ``BUILD`` = 20261110 and a
    venv of it. The product reads the planted BUILD itself (the fact holds) and hashes the binaries: refused."""
    import shutil

    origin = Path(_required_env("MEMORY_OS_W3_PYTHON_ORG")).parent
    base = tmp_path / "cpython-3.11.18-windows-x86_64-none"
    shutil.copytree(origin, base, ignore=shutil.ignore_patterns("site-packages", "test", "tests", "idlelib", "tcl",
                                                                  "Doc", "__pycache__"))
    (base / "BUILD").write_text("20261110\n", encoding="utf-8")
    venv = tmp_path / "venv"
    made = subprocess.run([str(base / "python.exe"), "-I", "-m", "venv", "--without-pip", str(venv)],
                          capture_output=True, text=True, timeout=180)
    assert made.returncode == 0, made.stderr
    python = venv / "Scripts" / "python.exe"
    report = sqlite_runtime.probe_target(python)
    check = sqlite_runtime.standalone_check(report, CELL)
    installation = check.get("installation") or {}
    measure("e1_planted_build", origin=str(origin), base_prefix=(report.get("target") or {}).get("base_prefix"),
            code=check["code"], installation={key: installation.get(key) for key in (
                "code", "home", "root", "build", "mismatches", "unreadable")})
    assert report["target"] is not None and report["target"]["build"] == "20261110"    # the planted fact, executed
    assert installation["build"] == "20261110" and check["checks"]["build"] is True
    assert installation["code"] == "standalone_binaries_mismatch" and check["checks"]["binaries"] is False
    assert {"python.exe", "python311.dll", "DLLs/sqlite3.dll", "DLLs/_sqlite3.pyd"} <= set(installation["mismatches"])
    assert check["ok"] is False and sqlite_runtime.attestation(report, python=str(python), cell_id=CELL)["ok"] is False


def test_windows_e1_the_root_stays_held_while_the_installation_is_hashed(tmp_path, monkeypatch):
    """Codex W3 r2 B1 on the runner: once the root is identified and held (``checkpoint``), renaming the root, then
    (separately) its parent, to put an authentic installation in its place is attempted. Expected: the rename is
    refused while the root is held, or the check refuses; never an admission on redirected content.

    D9B-0 (Codex W3 r3, discriminant): the venv launcher of the identified installation IS authentic (the named
    launcher's bytes), so only the files under the held root can refuse. A redirection that the check followed would
    therefore admit (the authentic copy holds every named byte); the refusal must name exactly the pinned files under
    the identified root, never the launcher."""
    named = _named_contents()
    _as_named(monkeypatch, named)
    attempts, checks = {}, {}
    for name in ("root", "parent"):
        authentic, _ = _installation(tmp_path / (name + "-authentic"), contents=named)   # the named bytes, elsewhere
        base, python = _installation(tmp_path / (name + "-identified"),                  # identified: other bytes...
                                     launcher=named[PINNED["launcher"]])                # ...but an authentic launcher
        target = base if name == "root" else base.parent

        def attack(result, name=name, target=target, base=base, authentic=authentic):
            moved = target.with_name(target.name + "-moved")
            try:
                os.rename(target, moved)
            except OSError as exc:
                attempts[name] = {"renamed": False, "winerror": getattr(exc, "winerror", None), "errno": exc.errno}
                return
            base.parent.mkdir(exist_ok=True)
            os.rename(authentic, base)                                          # the authentic copy put in place
            attempts[name] = {"renamed": True, "redirected": (base / "python311.dll").read_bytes() == named[
                "python311.dll"]}
        check = sqlite_runtime.standalone_installation(python, base, CELL, checkpoint=attack)
        checks[name] = check
        measure("e1_held_root_rename_" + name, attempt=attempts.get(name), code=check["code"], root=check["root"],
                mismatches=check["mismatches"], unreadable=check["unreadable"])
        identified_root = sqlite_runtime.plain_final_path(os.path.realpath(base))
        assert check["ok"] is False and check["code"] == "standalone_binaries_mismatch", (name, check)
        assert os.path.normcase(check["root"]) == os.path.normcase(identified_root)       # the root identified
        assert sorted(check["mismatches"]) == sorted(PINNED["files"]), (name, check["mismatches"])
        assert not check["unreadable"]
        launcher = check["files"]["<venv launcher> " + str(python)]
        assert launcher["found"] == launcher["expected"]                         # the launcher never refuses here
    measure("e1_held_root_rename", attempts=attempts)
    assert attempts["root"]["renamed"] is False                     # held without FILE_SHARE_DELETE


def test_windows_e1_a_junction_on_dlls_during_the_check_is_never_admitted(tmp_path, monkeypatch):
    """Codex W3 r2 B1 on the runner: once the root is identified and held, ``DLLs`` (whose two files are not the
    build's) is replaced by a junction to an authentic ``DLLs`` elsewhere. Every other file is authentic, so an
    admission could only come from the redirected content: the check must refuse."""
    import _winapi

    named = _named_contents()
    _as_named(monkeypatch, named)
    authentic, _ = _installation(tmp_path / "authentic", contents=named)
    contents = {**named, "DLLs/sqlite3.dll": b"not the build: sqlite3.dll\n", "DLLs/_sqlite3.pyd": b"not: pyd\n"}
    base, python = _installation(tmp_path / "identified", contents=contents)
    attempt = {}

    def attack(result):
        try:
            os.rename(base / "DLLs", base / "DLLs-old")
        except OSError as exc:
            attempt.update(renamed=False, winerror=getattr(exc, "winerror", None))
            return
        _winapi.CreateJunction(str(authentic / "DLLs"), str(base / "DLLs"))
        attempt.update(renamed=True, junction=True,
                       redirected=(base / "DLLs" / "sqlite3.dll").read_bytes() == named["DLLs/sqlite3.dll"])
    check = sqlite_runtime.standalone_installation(python, base, CELL, checkpoint=attack)
    measure("e1_held_root_junction", attempt=attempt, code=check["code"], mismatches=check["mismatches"],
            unreadable=check["unreadable"])
    assert check["ok"] is False
    if attempt.get("junction"):
        assert attempt["redirected"] is True                                   # the path did lead to the genuine bytes
        assert check["code"] == "standalone_binaries_unattested"
        assert sorted(check["unreadable"]) == ["DLLs/_sqlite3.pyd", "DLLs/sqlite3.dll"]
    else:
        assert check["code"] == "standalone_binaries_mismatch"


_B2_PROBE = r"""
import importlib.util, json, os, platform, sys
from memory_os_v4.ops import cell
import memory_os_constraints as constraints
spec = importlib.util.spec_from_file_location("memory_os_bootstrap_b2", sys.argv[1])
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)
report = cell.detect()
host = bootstrap.detect_host()
print(json.dumps({"platform_machine": platform.machine(), "environ": os.environ.get("PROCESSOR_ARCHITECTURE"),
                  "cell": report["cell_id"], "refusal": report["refusal"], "facts": cell.windows_machine_facts(),
                  "constraints": constraints.detect_cell_id(),
                  "bootstrap": bootstrap.match_cell(host, sys.version_info[:3])["cell_id"]}))
"""


def test_windows_b2_the_native_architecture_ignores_processor_architecture():
    """Codex W3 r1 B2, on the runner: ``PROCESSOR_ARCHITECTURE`` removed, then forged to ARM64 and to x86; the product,
    the constraints locator and the bootstrap still read ``windows-x86_64-py311`` (IsWow64Process2: native AMD64, not
    WOW64; ``win-amd64``; 64-bit), while ``platform.machine()`` follows the forgery."""
    facts = cell.windows_machine_facts()
    measure("b2_native", facts=facts, decision=cell.windows_architecture(facts))
    assert (facts["process"], facts["native"], facts["platform"], facts["pointer_bits"]) == (0, 0x8664, "win-amd64", 64)
    seen = {}
    for variant in ("removed", "ARM64", "x86", "AMD64"):
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in ("PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432")}
        if variant != "removed":
            env["PROCESSOR_ARCHITECTURE"] = variant
        done = subprocess.run([sys.executable, "-B", "-c", _B2_PROBE, str(ROOT / "scripts/memory_os_bootstrap.py")],
                              capture_output=True, text=True, timeout=120, env=env)
        assert done.returncode == 0, done.stderr
        seen[variant] = json.loads(done.stdout.strip().splitlines()[-1])
    measure("b2_processor_architecture", seen=seen)
    for variant, answer in seen.items():
        assert (answer["cell"], answer["constraints"], answer["bootstrap"]) == (CELL, CELL, CELL), (variant, answer)
        assert (answer["facts"]["process"], answer["facts"]["native"]) == (0, 0x8664)
    assert seen["removed"]["platform_machine"] == "" and seen["ARM64"]["platform_machine"] == "ARM64"
    assert seen["x86"]["platform_machine"] == "x86"                         # the forgery reached platform.machine()


def test_windows_the_displayed_commands_run_in_windows_powershell_5_1(tmp_path):
    """The commands that the refusals show on the cell, run as shown by Windows PowerShell 5.1 (``powershell.exe``):
    the call operator and single quotes pass every argument intact, and the chain runs the second command only if
    the first succeeded."""
    import sqlite3

    shell = Path(os.environ.get("SystemRoot", "C:\\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"

    def run(line):
        done = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", line], capture_output=True,
                              text=True, timeout=120)
        return done.returncode, done.stdout.strip()
    version = run("$PSVersionTable.PSVersion.ToString()")[1]
    readback = run(sqlite_runtime.powershell_line([sys.executable, "-c", sqlite_runtime.READBACK]))
    odd = "a b'c $x ; & | (y) \u2019z"
    arguments = run(sqlite_runtime.powershell_line([sys.executable, "-c", "import sys; print(ascii(sys.argv[1:]))",
                                                    odd, "plain-arg"]))
    marker = tmp_path / "second.txt"
    second = sqlite_runtime.powershell_line([sys.executable, "-c", "import sys; open(sys.argv[1], 'w').close()",
                                             str(marker)])
    failed = run(sqlite_runtime.install_commands({"shell": "powershell", "command_lines": [
        sqlite_runtime.powershell_line([sys.executable, "-c", "import sys; sys.exit(3)"]), second]}))
    skipped = marker.exists()
    succeeded = run(sqlite_runtime.install_commands({"shell": "powershell", "command_lines": [
        sqlite_runtime.powershell_line([sys.executable, "-c", "pass"]), second]}))
    measure("powershell_commands", version=version, readback=readback, arguments=arguments, failed=failed,
            second_ran_after_failure=skipped, second_ran_after_success=marker.exists())
    assert version.startswith("5.1.")
    assert readback == (0, sqlite3.sqlite_version)
    assert arguments == (0, ascii([odd, "plain-arg"]))
    assert skipped is False and succeeded[0] == 0 and marker.exists()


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
    assert exact["extra"]["installed_count"] == 38 and not exact["extra"]["malformed"]      # 37 + memory-os-ai
    assert located.returncode == 0 and Path(located.stdout.strip()).name == (
        "qualified_runtime_constraints_lexical_windows-x86_64-py311_v1.txt")
    _, extra, _ = _p4(extra_venv)
    measure("e8_extra", venv=extra_venv, extra=extra["extra"])
    assert extra["runtime"]["ok"] is True
    assert extra["extra"]["ok"] is False and extra["extra"]["unexpected"] == {"iniconfig": "2.3.0"}
    # 37 packages of the lexical Windows lock (no colorama since the 4.3.1 lock) + memory-os-ai + iniconfig
    assert extra["extra"]["installed_count"] == 39


def test_windows_e1_the_bootstrap_product_script_admits_the_installed_wheel():
    """D9B-0 (Codex W3 r3, ``test_bootstrap_411.py:1071``): the bootstrap's ``PRODUCT_E1_SCRIPT`` run as the
    bootstrap runs it (``-I -B``, no PYTHON* variable, cwd the venv) by the interpreter of a venv of the CPython of uv
    in which the wheel of this commit is INSTALLED (``MEMORY_OS_W3_P4_EXACT``, never the source tree): exactly one
    line on stdout, one JSON object, and the admission required (ok, route (i), no code), on the root that this
    process identifies for the same CPython of uv."""
    venv = Path(_required_env("MEMORY_OS_W3_P4_EXACT"))
    python = venv / "Scripts" / "python.exe"
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
    done = subprocess.run([str(python), "-I", "-B", "-c", _bootstrap().PRODUCT_E1_SCRIPT, CELL], capture_output=True,
                          text=True, timeout=300, env=env, cwd=str(venv))
    lines = done.stdout.splitlines()
    here = (sqlite_runtime.standalone_check(sqlite_runtime.probe_target(sys.executable), CELL).get("installation")
            or {}).get("root")
    measure("e1_product_script_installed_wheel", venv=str(venv), returncode=done.returncode, lines=len(lines),
            stdout=done.stdout[-4000:], stderr=done.stderr[-2000:], root_here=here)
    assert done.returncode == 0, done.stderr
    assert len(lines) == 1, done.stdout
    verdict = json.loads(lines[0])
    assert isinstance(verdict, dict)
    assert (verdict["ok"], verdict["code"], verdict["route"], verdict["attestation_code"]) == (True, None, "i", None)
    assert verdict["python"] == UV_CPYTHON and verdict["build"] == "20261110"
    assert verdict["mismatches"] == [] and verdict["unreadable"] == []
    assert here and os.path.normcase(verdict["root"]) == os.path.normcase(here)


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
