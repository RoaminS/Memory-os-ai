"""4.3.0, W1: static checks of the Windows measure workflow (``windows-dev.yml``, no gate) and local checks of its
tools (``tools/w1``): the suite runner (W0 method), the ``_winfs`` verdict and the cause classifier of Point A."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/windows-dev.yml").read_text(encoding="utf-8")
LINUX = (ROOT / ".github/workflows/linux-cells.yml").read_text(encoding="utf-8")


W3_JOB = "\n  w3-lock:\n"


def load(name):
    spec = importlib.util.spec_from_file_location(f"w1_{name}", ROOT / f"tools/w1/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- workflow
def test_windows_dev_runs_on_feature_431_pinned_like_linux_cells_and_read_only():
    assert re.search(r"^on:\n  push:\n    branches: \[\"feature/4.5.0\", \"essai/4.5.0-r\*\"\]\n\n", WORKFLOW, re.M)
    for forbidden in ("workflow_dispatch", "pull_request", "secrets.", "windows-latest", "main"):
        assert forbidden not in WORKFLOW.split("\non:")[1], forbidden
    uses = re.findall(r"uses:\s*(\S+)", WORKFLOW)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use) for use in uses), uses
    pins = set(re.findall(r"uses:\s*(\S+)", LINUX))
    assert set(uses) <= pins, set(uses) - pins                        # the very pins of linux-cells.yml
    assert {u.split("@")[0] for u in uses} == {"actions/checkout", "actions/setup-python", "actions/upload-artifact",
                                               "actions/download-artifact"}       # 4.3.0 W3: the wheel of w3-build
    assert "permissions:\n  contents: read" in WORKFLOW and "persist-credentials: false" in WORKFLOW
    assert "runs-on: windows-2025" in WORKFLOW
    assert [line for line in WORKFLOW.splitlines() if "8765" in line and not line.lstrip().startswith("#")] == []


def test_windows_dev_confines_writes_and_pins_its_tools():
    for variable in ("UV_CACHE_DIR=$t\\uv-cache", "UV_PYTHON_INSTALL_DIR=$t\\uv-python", "UV_PYTHON_BIN_DIR=$t\\uv-bin",
                     "PIP_CACHE_DIR=$t\\pip-cache", "TEMP=$t\\w1tmp", "TMP=$t\\w1tmp", "W1OUT=$t\\w1-out"):
        assert variable in WORKFLOW, variable
    for pin in ('UV_VERSION: "0.13.9"', 'CPYTHON: "3.11.18"', '"uvicorn==0.55.0"', '"pywin32==312"',
                '"pytest-asyncio==1.3.0"', "scripts/qualify_410_pytest_pins.txt", 'UV_EXCLUDE_NEWER: "2026-12-07'):
        assert pin in WORKFLOW, pin
    assert "path: ${{ runner.temp }}/w1-out/" in WORKFLOW
    # E1: the SQLite version is read by running the venv's interpreter, and below 3.51.3 the step fails.
    assert "w1env\\Scripts\\python.exe" in WORKFLOW and "sqlite3.sqlite_version" in WORKFLOW and '"3.51.3"' in WORKFLOW


def test_windows_dev_steps_measure_winfs_then_the_suite_and_keep_the_evidence():
    steps = WORKFLOW.split(W3_JOB)[0].split("      - ")                # the job windows-dev (w3-lock follows it)
    winfs = next(s for s in steps if s.startswith("name: _winfs tests"))
    assert "continue-on-error" not in winfs and "tools/w1/winfs_report.py" in winfs and "--platform windows" in winfs
    # pytest's return code is kept, handed to the verdict and required to be 0 (Codex 4.3.0 W1 r1, non-blocking).
    assert "$pytestRc = $LASTEXITCODE" in winfs and '--pytest-rc "$pytestRc"' in winfs
    assert 'if ($pytestRc -ne 0) { throw' in winfs
    assert "v4/tests/test_winfs_430.py" in winfs and "--junitxml" in winfs
    suite = next(s for s in steps if s.startswith("name: Portable suite on Windows"))
    assert "continue-on-error: true" in suite and "!cancelled()" in suite and "timeout-minutes:" in suite
    assert "tools/w1/w1_suite.py" in suite and "--budget 2700 --per-file 240" in suite   # the W0 bounds
    private = next(s for s in steps if s.startswith("name: Portable suite B"))
    assert "continue-on-error: true" in private and "--budget 5400 --per-file 240" in private    # 4.5.0: the whole of it
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\tmp"' in private
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\winfs"' in winfs
    # 4.3.0, W2: the store tests, the same verdict (exact inventory of THEIR module, pytest 0), before the suites.
    store = next(s for s in steps if s.startswith("name: W2 store tests"))
    assert "continue-on-error" not in store and "--tests v4/tests/test_store_windows_430.py" in store
    assert "$pytestRc = $LASTEXITCODE" in store and '--pytest-rc "$pytestRc"' in store and "--platform windows" in store
    assert 'if ($pytestRc -ne 0) { throw' in store and "--junitxml" in store
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\store"' in store
    assert steps.index(winfs) < steps.index(store) < steps.index(suite)
    # 4.3.0, W2 (Codex r1): the portable migration cases (faults, native interruption) by node ids, the verdict on
    # EXACTLY their five JUnit names (--case), pytest 0; before the suites, never continue-on-error.
    migration = next(s for s in steps if s.startswith("name: W2 migration faults"))
    assert "continue-on-error" not in migration and "v4/tests/test_sqlite_migration.py" in migration
    assert '"${module}::$_"' in migration and '"--case=$_"' in migration and "--tests" not in migration
    for case in ("test_failure_at_every_import_write_boundary_preserves_source", "$kill[before_commit]",
                 "$kill[after_commit]", "$kill[before_publish]", "$kill[after_publish]"):
        assert f'"{case}"' in migration, case
    assert '$kill = "test_sigkill_staging_is_not_published_and_fresh_retry_has_no_duplicates"' in migration
    assert "$pytestRc = $LASTEXITCODE" in migration and '--pytest-rc "$pytestRc"' in migration
    assert 'if ($pytestRc -ne 0) { throw' in migration and "--junitxml" in migration
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\migration"' in migration
    assert steps.index(store) < steps.index(migration) < steps.index(suite)
    # 4.3.0, W3: the cell tests (E1 by execution, E8 in two venvs of the lock), the same verdict on THEIR module.
    w3 = next(s for s in steps if s.startswith("name: W3 cell, E1 and E8"))
    assert "continue-on-error" not in w3 and "--tests v4/tests/test_cell_windows_430.py" in w3
    assert "$pytestRc = $LASTEXITCODE" in w3 and '--pytest-rc "$pytestRc"' in w3 and "--platform windows" in w3
    assert 'if ($pytestRc -ne 0) { throw' in w3 and "--junitxml" in w3
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\cell"' in w3
    assert '$env:MEMORY_OS_W3_PYTHON_ORG = "$env:pythonLocation\\python.exe"' in w3
    assert '"$t\\e8-exact"' in w3 and '"$t\\e8-extra"' in w3 and '"iniconfig==2.3.0"' in w3
    assert "--link-mode copy --no-deps --require-hashes --only-binary \":all:\" -r \"$out\\lock-hashed.txt\"" in w3
    assert w3.count("--link-mode copy") == 4             # the comment, lock, wheel, extra package: never hard links
    assert "w3-wheel-sha256" in w3 and "w3-dist" in w3 and "worktree" not in w3
    # The wheel comes from the job w3-build, the build of linux-cells.yml (an artifact, never rebuilt on Windows but on a trial branch).
    build = WORKFLOW.split("\n  w3-build:\n")[1]
    assert "runs-on: ubuntu-24.04" in build and "-r tools/build-requirements.txt" in build and "--require-hashes" in build
    assert 'SOURCE_DATE_EPOCH="$(git log -1 --format=%ct HEAD)"' in build and "umask 022" in build
    assert "name: w3-dist" in build and "needs: w3-build" in WORKFLOW.split(W3_JOB)[0]
    download = next(s for s in steps if "download-artifact" in s)
    assert "name: w3-dist" in download and steps.index(download) == steps.index(w3) - 1
    assert steps.index(migration) < steps.index(w3) < steps.index(suite)
    # 4.3.0, W4: the service tests (E5, E6, E7, Q3, doctor/health), the same verdict on THEIR module, never
    # continue-on-error, after the W3 step (a failure here must not skip it: run 46577708225) and before the suites.
    w4 = next(s for s in steps if s.startswith("name: W4 service and stop"))
    assert "continue-on-error" not in w4 and "--tests v4/tests/test_service_windows_430.py" in w4
    assert "$pytestRc = $LASTEXITCODE" in w4 and '--pytest-rc "$pytestRc"' in w4 and "--platform windows" in w4
    assert 'if ($pytestRc -ne 0) { throw' in w4 and "--junitxml" in w4 and "service-pytest.log" in w4
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\service"' in w4
    assert steps.index(w3) < steps.index(w4) < steps.index(suite)
    service = load("winfs_report").inventory(ROOT / "v4/tests/test_service_windows_430.py", "windows")
    assert all(name.startswith(("test_windows_", "test_decision_", "test_guard_")) for name in service)
    # 4.3.0, W7-P1b: +4 native guarantee tests (F1, F5, F6 through a real install, 222e550) and the 117th critical
    # one (F1 #234, a foreign exception of the relay check): the W4 step inventories them with its module.
    # W7-P1b r3: +1 (F6, the backup key lost or replaced between the preview, the revalidation and its step).
    # W7-P1b r4: +1 (F5, a port held by a program that never accepts: the reproducer of r3 promoted to W4 after W7-FIX3).
    assert sum(name.startswith("test_windows_") for name in service) == 25
    # Decision on requirement 5: the quickstart apply runs in the venv of the cell lock with the wheel of this commit.
    assert '$env:MEMORY_OS_W3_P4_EXACT = "$env:RUNNER_TEMP\\e8-exact"' in w4
    # 4.3.0, W5: the client tests, the same verdict on THEIR module, never continue-on-error, after the W4 step and
    # before the suites; the fake claude.exe is built from the distlib launcher of setup-python's pip.
    w5 = next(s for s in steps if s.startswith("name: W5 clients"))
    assert "continue-on-error" not in w5 and "--tests v4/tests/test_clients_windows_430.py" in w5
    assert "$pytestRc = $LASTEXITCODE" in w5 and '--pytest-rc "$pytestRc"' in w5 and "--platform windows" in w5
    assert 'if ($pytestRc -ne 0) { throw' in w5 and "--junitxml" in w5 and "clients-pytest.log" in w5
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\clients"' in w5
    assert "$env:MEMORY_OS_W5_LAUNCHER" in w5 and "t64.exe" in w5
    assert "--tests v4/tests/test_clients_windows_430.py --no-skip" in w5              # W5 r2: zero skip
    assert steps.index(w4) < steps.index(w5) < steps.index(suite)
    clients = load("winfs_report").inventory(ROOT / "v4/tests/test_clients_windows_430.py", "windows")
    assert all(name.startswith(("test_windows_", "test_decision_", "test_guard_")) for name in clients)
    assert sum(name.startswith("test_windows_") for name in clients) == 20
    cells = load("winfs_report").inventory(ROOT / "v4/tests/test_cell_windows_430.py", "windows")
    assert any(name.startswith("test_windows_e8_") for name in cells) and any(n.startswith("test_windows_e1_") for n in cells)
    inventory = load("winfs_report").inventory(ROOT / "v4/tests/test_store_windows_430.py", "windows")
    assert inventory and all(name.startswith(("test_windows_", "test_decision_")) for name in inventory)
    assert any(name.startswith("test_windows_") for name in inventory)
    acl = next(s for s in steps if s.startswith("name: Private TEMP root"))
    assert "SetAccessRuleProtection($true, $false)" in acl and '"S-1-5-18"' in acl and '"S-1-5-32-544"' in acl
    assert "icacls" not in WORKFLOW                                   # PowerShell's own ACL objects, nothing else
    cleanup = next(s for s in steps if s.startswith("name: Remove C:\\mos-w1"))
    assert "if: always()" in cleanup and 'Remove-Item -Recurse -Force "C:\\mos-w1"' in cleanup
    assert steps.index(cleanup) == len(steps) - 1
    upload = next(s for s in steps if "upload-artifact" in s and "name: windows-dev-w1" in s)
    assert "!cancelled()" in upload and "name: windows-dev-w1" in upload
    # 4.3.0, W6: the bootstrap and install.ps1 tests, the same verdict on THEIR module with no skip, never
    # continue-on-error, after the W5 step and before the suites; their outputs uploaded right after them.
    w6 = next(s for s in steps if s.startswith("name: W6 bootstrap and install.ps1"))
    assert "continue-on-error" not in w6 and "--tests v4/tests/test_bootstrap_windows_430.py --no-skip" in w6
    assert "$pytestRc = $LASTEXITCODE" in w6 and 'if ($pytestRc -ne 0) { throw' in w6 and "w6-pytest.log" in w6
    assert '$env:TEMP = $env:TMP = $env:TMPDIR = "C:\\mos-w1\\w6"' in w6
    assert steps.index(w5) < steps.index(w6) < steps.index(suite)
    w6_upload = steps[steps.index(w6) + 1]
    assert "upload-artifact" in w6_upload and "name: windows-dev-w6" in w6_upload and "!cancelled()" in w6_upload
    w6_cases = load("winfs_report").inventory(ROOT / "v4/tests/test_bootstrap_windows_430.py", "windows")
    assert all(name.startswith(("test_windows_", "test_decision_", "test_guard_")) for name in w6_cases)
    # W7-FIX: +3 natives (23), r1: +2; W7-P1b: +7 native guarantee tests (F7, F5 #137/#146, F6, F1 #181, 4b275a5)
    assert sum(name.startswith("test_windows_") for name in w6_cases) == 35


def test_w3_lock_job_resolves_the_windows_lock_with_the_frozen_recipe_and_reads_e1_by_execution():
    """4.3.0, W3: the job after windows-dev resolves the win_amd64 lock with the recipe of linux-cells.yml (same uv,
    same input file, same --exclude-newer, binary wheels only), keeps it as an artifact, and reads the E1 facts by
    EXECUTING each interpreter (sqlite_runtime.probe_target), the uv CPython and the python.org one."""
    assert WORKFLOW.count(W3_JOB) == 1
    job = WORKFLOW.split(W3_JOB)[1]
    assert "runs-on: windows-2025" in job and "persist-credentials: false" in job
    linux = re.search(r'resolve-lock-x86_64:.*?common="([^"]+)"', LINUX, re.S)[1].split()
    windows = re.findall(r'"([^"]+)"', re.search(r"\$common = @\((.*?)\)", job, re.S)[1])
    # The same recipe token for token, the platform excepted.
    assert [t for t in linux if t != "x86_64-manylinux_2_28"] == [t for t in windows if t != "x86_64-pc-windows-msvc"]
    assert "x86_64-manylinux_2_28" in linux and "x86_64-pc-windows-msvc" in windows
    assert {"tools/locks/411/entree_lexical.txt", "--no-header", ":all:", "2026-12-07T00:00:00Z"} <= set(windows)
    assert "--generate-hashes -o lock/windows-x86_64-py311.txt" in job
    assert "--format pylock.toml -o lock/pylock.windows-x86_64-py311.toml" in job
    assert "name: lock-windows-x86_64-py311" in job and "path: lock/" in job and "lock/SHA256SUMS" in job
    assert "UV_PYTHON_DOWNLOADS: never" in job
    # The probe of ops/sqlite_runtime.py itself (PROBE_SCRIPT, read by ast), run BY each interpreter as probe_target
    # runs it; the lock is kept as an artifact before the facts are read (run 46502423867 lost it).
    assert "'PROBE_SCRIPT'" in job and "& $py -I -S -B -c $probe" in job and '"$t\\e1-uv\\Scripts\\python.exe"' in job
    assert job.index("name: lock-windows-x86_64-py311") < job.index("name: E1 facts")
    assert '"$t\\e1-org\\Scripts\\python.exe"' in job and "cpython-3.11.18-windows-x86_64-none" in job


def test_the_suite_runner_is_the_w0_method():
    w0 = subprocess.run(["git", "show", "d6a576d:tools/w0/w0_suite.py"], cwd=ROOT, capture_output=True, text=True)
    if w0.returncode:                                                 # a source tree without the W0 history
        return
    current = (ROOT / "tools/w1/w1_suite.py").read_text(encoding="utf-8")
    body = lambda text: text.split("from __future__ import annotations", 1)[1]          # noqa: E731
    assert body(current) == body(w0.stdout).replace('"memory-os-w0-suite-v2"', '"memory-os-w1-suite-v1"')


# ---------------------------------------------------------------- suite runner
JUNIT = """<testsuites><testsuite>
<testcase classname="" name="v4.tests.test_broken"><error message="collection failure">x</error></testcase>
<testcase classname="t" name="a"/><testcase classname="t" name="b"><failure message="f"/></testcase>
<testcase classname="t" name="c"><skipped message="s"/></testcase>
<testcase classname="t" name="d"><error message="fixture boom"/></testcase>
</testsuite></testsuites>"""


def test_suite_counts_and_classes(tmp_path):
    suite = load("w1_suite")
    junit = tmp_path / "j.xml"
    junit.write_text(JUNIT)
    counts = suite.junit_counts(junit)
    assert counts == {"junit": True, "tests": 5, "failures": 1, "errors": 1, "collection_errors": 1, "skipped": 1}
    assert suite.classify(2, False, counts) == "collection_error"
    assert suite.classify(None, True, {}) == "timeout"
    assert suite.classify(0, False, {"junit": True, "tests": 3}) == "passed"
    assert suite.classify(1, False, {"junit": False}) == "no_report"


def test_suite_runner_keeps_counts_per_file_and_honours_the_bound(tmp_path, monkeypatch):
    suite = load("w1_suite")
    tests = tmp_path / "tests"
    (tests / "s4").mkdir(parents=True)
    (tests / "test_ok.py").write_text("def test_one():\n    assert True\n")
    (tests / "test_broken.py").write_text("import module_that_does_not_exist_w1\n")
    (tests / "s4" / "test_ok.py").write_text("def test_two():\n    assert True\n")
    (tests / "test_slow.py").write_text("import time\ndef test_slow():\n    time.sleep(3600)\n")
    out = tmp_path / "out"
    waits = []

    class Recorded(subprocess.Popen):                # 4.5.0 (Lot 0): the bound each child is GIVEN, not the time it took
        def wait(self, timeout=None):
            waits.append(timeout)
            return super().wait(timeout)
    monkeypatch.setattr(suite.subprocess, "Popen", Recorded)
    assert suite.main(["--python", sys.executable, "--output", str(out), "--tests", str(tests),
                       "--per-file", "20"]) == 0      # the slow file sleeps an hour: it was cut
    assert [w for w in waits if w != 10] == [20.0] * 4                # 10: ``kill_tree``, after the cut
    report = json.loads((out / "suite.json").read_text())
    assert report["format"] == "memory-os-w1-suite-v1" and report["gate_value"] is None
    assert report["files"]["test_ok.py"]["class"] == report["files"]["s4/test_ok.py"]["class"] == "passed"
    assert report["files"]["test_broken.py"]["class"] == "collection_error"
    assert report["files"]["test_slow.py"]["class"] == "timeout"


# ---------------------------------------------------------------- _winfs verdict
def _junit(tmp_path, cases):
    body = "".join(f'<testcase classname="t" name="{name}">{inner}</testcase>' for name, inner in cases)
    path = tmp_path / "winfs.xml"
    path.write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>")
    return path


def test_winfs_verdict_requires_every_windows_case_and_declared_skips_only(tmp_path):
    report = load("winfs_report")
    expected = ["test_guard_x", "test_windows_a", "test_windows_link"]
    ok = report.verdict(report.cases(_junit(tmp_path, [
        ("test_guard_x", ""), ("test_windows_a", ""),
        ("test_windows_link", '<skipped message="declared: no symbolic link on this runner (1314)"/>')])),
        "windows", expected, 0)
    assert ok["verdict"] == "ok" and [d["name"] for d in ok["declared_skips"]] == ["test_windows_link"]
    # 4.3.0, W5 r2 (Codex W5 r1): --no-skip refuses even a declared skip (the W5 step).
    strict = report.verdict(report.cases(_junit(tmp_path, [
        ("test_guard_x", ""), ("test_windows_a", ""),
        ("test_windows_link", '<skipped message="declared: no symbolic link on this runner (1314)"/>')])),
        "windows", expected, 0, no_skip=True)
    assert strict["verdict"] == "refused" and strict["skips"] == "none accepted" and not strict["declared_skips"]
    for bad in ([("test_guard_x", ""), ("test_windows_a", '<skipped message="Windows branch"/>'),
                 ("test_windows_link", "")],
                [("test_guard_x", ""), ("test_windows_a", '<failure message="boom"/>'), ("test_windows_link", "")],
                [("test_guard_x", '<error message="boom"/>'), ("test_windows_a", ""), ("test_windows_link", "")],
                [("test_guard_x", '<skipped message="declared: guards never skip"/>'), ("test_windows_a", ""),
                 ("test_windows_link", "")]):
        assert report.verdict(report.cases(_junit(tmp_path, bad)), "windows", expected, 0)["verdict"] == "refused", bad
    posix = report.verdict(report.cases(_junit(tmp_path, [("test_guard_x", ""), ("test_posix_a", "")])), "posix",
                           ["test_guard_x", "test_posix_a"], 0)
    assert posix["verdict"] == "ok"


def test_winfs_verdict_requires_pytest_rc_zero_and_the_exact_inventory(tmp_path):
    """Codex 4.3.0 W1 r1 (non-blocking): one passed case was enough, and the return code of pytest was ignored."""
    report = load("winfs_report")
    expected = ["test_decision_x", "test_guard_x", "test_windows_a"]
    every = [("test_decision_x", ""), ("test_guard_x", ""), ("test_windows_a", "")]
    assert report.verdict(report.cases(_junit(tmp_path, every)), "windows", expected, 0)["verdict"] == "ok"
    for rc in (1, 2, 5, None, "", "x"):
        refused = report.verdict(report.cases(_junit(tmp_path, every)), "windows", expected, rc)
        assert refused["verdict"] == "refused" and "pytest returned" in refused["problems"][0], rc
    missing = report.verdict(report.cases(_junit(tmp_path, every[1:])), "windows", expected, 0)
    assert missing["verdict"] == "refused" and missing["missing"] == ["test_decision_x"]
    extra = report.verdict(report.cases(_junit(tmp_path, [*every, ("test_windows_new", "")])), "windows", expected, 0)
    assert extra["verdict"] == "refused" and extra["unexpected"] == ["test_windows_new"]
    twice = report.verdict(report.cases(_junit(tmp_path, [*every, ("test_windows_a", "")])), "windows", expected, 0)
    assert twice["verdict"] == "refused" and "test_windows_a: run more than once" in twice["problems"]
    # The inventory is the module itself: every top-level test of this system, the other system's removed.
    module = tmp_path / "test_m.py"
    module.write_text("def test_guard_a():\n    pass\ndef test_windows_b():\n    pass\ndef test_posix_c():\n"
                      "    pass\ndef test_decision_d():\n    pass\ndef helper():\n    pass\n")
    assert report.inventory(module, "windows") == ["test_decision_d", "test_guard_a", "test_windows_b"]
    assert report.inventory(module, "posix") == ["test_decision_d", "test_guard_a", "test_posix_c"]
    real = report.inventory(report.TESTS, "windows")
    assert len(real) >= 35 and not [n for n in real if n.startswith("test_posix_")]
    junit = _junit(tmp_path, every)
    out = tmp_path / "r.json"
    assert report.main(["--junit", str(junit), "--output", str(out), "--pytest-rc", "1", "--tests", str(module)]) == 1
    assert json.loads(out.read_text())["pytest_rc"] == 1


def test_winfs_verdict_by_named_cases_is_exact_and_accepts_no_skip(tmp_path):
    """``--case`` (4.3.0, W2, Codex r1): the inventory is exactly the JUnit names given, parametrized ones included;
    none missing, none unexpected, every one passed, no skip (not even a declared one), pytest 0."""
    report = load("winfs_report")
    named = ["test_boundaries", "test_kill[after_commit]", "test_kill[before_commit]"]
    every = [(name, "") for name in named]
    assert report.verdict(report.cases(_junit(tmp_path, every)), "windows", named, 0, named=True)["verdict"] == "ok"
    for bad in (every[1:], [*every, ("test_kill[after_publish]", "")],
                [every[0], every[1], ("test_kill[before_commit]", '<skipped message="declared: a reason"/>')],
                [every[0], every[1], ("test_kill[before_commit]", '<failure message="boom"/>')]):
        assert report.verdict(report.cases(_junit(tmp_path, bad)), "windows", named, 0, named=True)["verdict"] \
            == "refused", bad
    assert report.verdict(report.cases(_junit(tmp_path, every)), "windows", named, 1, named=True)["verdict"] \
        == "refused"
    assert report.verdict(report.cases(_junit(tmp_path, [])), "windows", [], 0, named=True)["verdict"] == "refused"
    junit, out = _junit(tmp_path, every), tmp_path / "r.json"
    argv = ["--junit", str(junit), "--output", str(out), "--pytest-rc", "0"]
    assert report.main([*argv, *[f"--case={name}" for name in named]]) == 0
    assert json.loads(out.read_text())["inventory"] == "named cases"
    assert report.main([*argv, *[f"--case={name}" for name in named[:2]]]) == 1


# ---------------------------------------------------------------- causes
def test_causes_first_rule_wins_and_every_run_uses_the_same_rules(tmp_path):
    causes = load("causes")
    assert causes.classify("AttributeError: module 'os' has no attribute 'getuid'") == "w1_getuid"
    assert causes.classify("failed on setup with \"AttributeError: module 'os' has no attribute 'O_NOFOLLOW'\"") \
        == "w1_nofollow"
    assert causes.classify("ModuleNotFoundError: No module named 'fcntl'") == "w1_fcntl"
    assert causes.classify("OSError: file_busy: C:\\x is held open") == "w1_file_busy"
    assert causes.classify("The semantic retrieval profile needs packages that are not installed (faiss)") \
        == "env_semantic"
    assert causes.classify("assert 1 == 0") == "other"
    for name in ("w0", "w1"):
        (tmp_path / name / "junit").mkdir(parents=True)
        (tmp_path / name / "junit" / "s4__test_a.xml").write_text(
            "<testsuites><testsuite><testcase name='t1'><failure message=\"AttributeError: module 'os' has no "
            "attribute 'getuid'\"/></testcase><testcase name='t2'/></testsuite></testsuites>" if name == "w0" else
            "<testsuites><testsuite><testcase name='t1'/><testcase name='t2'/></testsuite></testsuites>")
        (tmp_path / name / "suite.json").write_text(json.dumps({"summary": {"tests": 2}, "files": {
            "s4/test_a.py": {"class": "failures" if name == "w0" else "passed", "tests": 2, "junit": True}}}))
    result = causes.compare(tmp_path / "w0", tmp_path / "w1")
    assert result["causes"] == [{"cause": "w1_getuid", "lot": "W1", "w0": 1, "w1": 0}]
    assert result["files"]["s4/test_a.py"]["w0"]["causes"] == {"w1_getuid": 1}
    assert result["files"]["s4/test_a.py"]["w1"]["causes"] == {}
