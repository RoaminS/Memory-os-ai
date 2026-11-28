"""4.2.0, Lot 2, W0: static checks of the Windows exploration workflow, and local checks of its parsers, of the local
HTTPS fixture of D21 and of the suite runner. The probes themselves run on windows-2025 only; here each Windows-only
probe answers ``not_windows``."""
import http.client
import importlib.util
import json
from pathlib import Path
import re
import socket
import ssl
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/w0-windows.yml").read_text()


def load(name="w0_probe"):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"tools/w0/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- workflow
def test_w0_runs_only_on_its_own_branch_pinned_and_read_only():
    assert re.search(r"^on:\n  push:\n    branches: \[\"w0/windows-explore\"\]\n\n", WORKFLOW, re.M)
    assert "workflow_dispatch" not in WORKFLOW and "pull_request" not in WORKFLOW
    uses = re.findall(r"uses:\s*(\S+)", WORKFLOW)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use) for use in uses), uses
    assert "permissions:\n  contents: read" in WORKFLOW and "secrets." not in WORKFLOW
    assert "persist-credentials: false" in WORKFLOW and "runs-on: windows-2025" in WORKFLOW
    assert [line for line in WORKFLOW.splitlines() if "8765" in line and not line.lstrip().startswith("#")] == []


def test_w0_confines_tool_writes_and_records_every_native_exit_code():
    for variable in ("UV_CACHE_DIR=$t\\uv-cache", "UV_PYTHON_INSTALL_DIR=$t\\uv-python", "PIP_CACHE_DIR=$t\\pip-cache"):
        assert variable in WORKFLOW, variable
    assert 'python -m venv "$t\\uvtool"' in WORKFLOW and "pip install \"uv==" not in WORKFLOW.replace(
        '-m pip install "uv==$env:UV_VERSION"', "")
    labels = re.findall(r'Native "([\w-]+)"', WORKFLOW)
    for label in ("uv-tool-install", "uv-python-install", "w0-venv", "gen-requirements", "w0-install", "w0-freeze"):
        assert label in labels, label
    # A step's log is w0-out/<label>.txt: no file the steps write may share that name (run 46190543838).
    written = set(re.findall(r"w0-out/([\w.-]+)", WORKFLOW))
    assert not {f"{label}.txt" for label in labels} & written, written
    assert "UV_PYTHON_BIN_DIR=$t\\uv-bin" in WORKFLOW
    assert "w0-probe rc=$LASTEXITCODE" in WORKFLOW and "w0-suite rc=$LASTEXITCODE" in WORKFLOW


def test_w0_never_gates_and_always_keeps_its_evidence():
    steps = WORKFLOW.split("      - ")
    for title in ("name: W0 probes", "name: Portable suite on Windows"):
        step = next(s for s in steps if s.startswith(title))
        assert "continue-on-error: true" in step and "timeout-minutes:" in step, title
    upload = next(s for s in steps if "upload-artifact" in s)
    assert "if: always()" in upload and "name: w0-windows" in upload
    for pin in ('"uvicorn==0.41.0"', '"pywin32==312"', 'CPYTHON: "3.11.18"', 'UV_VERSION: "0.13.9"'):
        assert pin in WORKFLOW, pin


# ---------------------------------------------------------------- probe report and parsers
def test_probe_report_shape_on_this_host(tmp_path):
    probe = load()
    out = tmp_path / "w0.json"
    # Only the portable probes (Codex W0 r2): never the network, the console or the task scheduler from a test.
    assert probe.main(["--output", str(out), *(a for name in sorted(probe.PORTABLE) for a in ("--probe", name))]) == 0
    report = json.loads(out.read_text())
    assert report["format"] == "memory-os-w0-probe-v2" and report["gate_value"] is None
    assert set(report["probes"]) == set(probe.PORTABLE)
    for name, result in report["probes"].items():
        expected = {"measured", "probe_failed"} if (probe.WINDOWS or name in probe.PORTABLE) else {"not_windows"}
        assert result["status"] in expected, (name, result)
    o_binary = report["probes"]["o_binary"]
    assert o_binary["status"] == "measured"
    assert o_binary["archive_without_o_binary"]["written"] == len(probe.ARCHIVE_BYTES)
    product = o_binary["product"]
    assert product["import_package"]["ok"] is True                         # all dependencies here: real package
    assert product["secret_write"]["ok"] and product["secret_read"]["identical"] and product["secret_on_disk_identical"]
    assert product["archive_publish"]["ok"] and product["archive_on_disk_identical"]
    assert product["archive_leftovers"] == ["w0.mosb"]
    assert list(tmp_path.iterdir()) == [out]


def test_errors_record_types_and_module_names_never_messages():
    probe = load()
    assert probe.error_of(PermissionError(13, "SECRET-W0 path")) == {
        "error_type": "builtins.PermissionError", "errno": 13, "winerror": None}
    missing = ModuleNotFoundError("SECRET-W0 message", name="numpy")
    assert probe.error_of(missing)["missing_module"] == "numpy" and "SECRET" not in json.dumps(probe.error_of(missing))


def test_conin_outcome_distinguishes_a_hung_read_from_a_refusal():
    probe = load()
    hung = {"rc": None, "timeout": True, "stdout": '{"opened": true, "open_seconds": 0.01}\n', "seconds": 10.0}
    assert probe.conin_outcome(hung)["verdict"] == "read_hung_until_timeout"
    refused = {"rc": 0, "stdout": '{"opened": false, "error_type": "OSError"}\n'}
    assert probe.conin_outcome(refused)["verdict"] == "open_refused"
    returned = {"rc": 0, "stdout": '{"opened": true}\nnoise\n{"read": true, "chars": 0}\n'}
    assert probe.conin_outcome(returned)["verdict"] == "read_returned"
    assert probe.conin_outcome({"rc": 1, "stdout": ""})["verdict"] == "no_marker"


def test_the_conin_child_marks_the_open_before_reading(tmp_path):
    probe = load()
    assert probe.CONIN_CHILD.index("'opened': True") < probe.CONIN_CHILD.index("f.readline()")
    assert "flush=True" in probe.CONIN_CHILD.split("f.readline()")[0]


def test_the_sigbreak_launcher_proves_delivery_and_bounds_everything():
    probe = load()
    body = (ROOT / "tools/w0/w0_probe.py").read_text().split("def probe_sigbreak")[1].split("\ndef ")[0]
    assert '"CREATE_NEW_CONSOLE"' in body and "launcher.wait(timeout=180)" in body and "reap(launcher)" in body
    assert "signal.signal(signal.SIGBREAK, handler)" in probe.CONTROL
    assert "server_not_ready" in probe.LAUNCHER and "finally:" in probe.LAUNCHER
    assert "wal_autocheckpoint=0" in probe.APP and "release-reader" in probe.READER
    assert "readline()" not in probe.LAUNCHER and ".read()" not in probe.LAUNCHER.split("log_tail")[0]


def test_free_port_never_returns_the_production_port(monkeypatch):
    probe = load()
    ports = iter([probe.FORBIDDEN_PORT, 40001])

    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def bind(self, address):
            self.port = next(ports)

        def getsockname(self):
            return ("127.0.0.1", self.port)
    monkeypatch.setattr(probe.socket, "socket", FakeSocket)
    assert probe.free_port() == 40001
    source = (ROOT / "tools/w0/w0_probe.py").read_text()
    assert [line for line in source.split('"""', 2)[2].splitlines() if "8765" in line] == ["FORBIDDEN_PORT = 8765"]
    assert "net user" not in source.lower() and "-credential" not in source.lower()


def test_powershell_scripts_stop_on_errors_and_report_explicit_codes():
    probe = load()
    assert probe.PS_PRELUDE.startswith("$ErrorActionPreference = 'Stop'")
    source = (ROOT / "tools/w0/w0_probe.py").read_text()
    assert "-SslProtocol Tls12,Tls13" in source and "exit 3" in source
    q5 = source.split("def probe_scheduled_task")[1].split("\ndef ")[0]
    assert "    finally:\n        out[\"cleanup\"]" in q5 and "task_presence(task) for task in names" in q5
    assert "W0Trust" in source and source.index('script = (PS_PRELUDE + "try { " + setup') > 0


# ---------------------------------------------------------------- D21 fixture
@pytest.mark.filterwarnings("ignore:ssl.TLSVersion.TLSv1_1 is deprecated:DeprecationWarning")   # a deliberate old client
def test_the_https_fixture_truncates_redirects_and_logs_tls(tmp_path):
    pytest.importorskip("cryptography")
    probe = load()
    assert probe.FULL_SCRIPT[:probe.TRUNCATED_AT].endswith(b"\r\n")
    assert b"'started'" in probe.FULL_SCRIPT[:probe.TRUNCATED_AT]
    assert b"'completed'" not in probe.FULL_SCRIPT[:probe.TRUNCATED_AT]
    with probe.Fixture(tmp_path) as fx:
        context = ssl.create_default_context(cafile=str(fx.cert))
        port = fx.https.server_address[1]

        def get(path):
            connection = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=10)
            connection.request("GET", path)
            return connection.getresponse()
        assert get("/full.ps1").read() == probe.FULL_SCRIPT
        with pytest.raises(http.client.IncompleteRead) as cut:
            get("/truncated.ps1").read()
        assert cut.value.partial == probe.FULL_SCRIPT[:probe.TRUNCATED_AT]
        redirect = get("/redirect-http")
        assert redirect.status == 302 and redirect.getheader("Location").startswith("http://127.0.0.1:")
        assert fx.plain_hits == 0
        hits = len(fx.log)
        with pytest.raises((ssl.SSLError, OSError, ValueError)):          # a TLS 1.1-only client is refused
            old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            old.load_verify_locations(str(fx.cert))
            old.set_ciphers("DEFAULT:@SECLEVEL=0")
            old.minimum_version = old.maximum_version = ssl.TLSVersion.TLSv1_1
            connection = http.client.HTTPSConnection("127.0.0.1", port, context=old, timeout=10)
            connection.request("GET", "/full.ps1")
            connection.getresponse()
        assert len(fx.log) == hits                                          # nothing was served to it
        stalled = socket.create_connection(("127.0.0.1", port))           # Codex W0 r2 (point 7): no handshake
        try:
            assert get("/full.ps1").read() == probe.FULL_SCRIPT             # the accept loop is not blocked
        finally:
            begun = time.monotonic()
        stall_left_open = stalled
    assert time.monotonic() - begun < 5                                    # shutdown did not wait for it
    stall_left_open.close()
    assert {entry["tls"] for entry in fx.log if entry["server"] == "https"} <= {"TLSv1.2", "TLSv1.3"}


# ---------------------------------------------------------------- suite runner
JUNIT = """<testsuites><testsuite>
<testcase classname="" name="v4.tests.test_broken"><error message="collection failure">x</error></testcase>
<testcase classname="t" name="a"/><testcase classname="t" name="b"><failure message="f"/></testcase>
<testcase classname="t" name="c"><skipped message="s"/></testcase>
<testcase classname="t" name="d"><error message="fixture boom"/></testcase>
</testsuite></testsuites>"""


def test_suite_counts_and_classes(tmp_path):
    suite = load("w0_suite")
    junit = tmp_path / "j.xml"
    junit.write_text(JUNIT)
    counts = suite.junit_counts(junit)
    assert counts == {"junit": True, "tests": 5, "failures": 1, "errors": 1, "collection_errors": 1, "skipped": 1}
    assert suite.classify(2, False, counts) == "collection_error"
    assert suite.classify(None, True, {}) == "timeout"
    assert suite.classify(5, False, {"junit": True, "tests": 0}) == "no_tests"
    assert suite.classify(1, False, {"junit": True, "tests": 3, "failures": 1}) == "failures"
    assert suite.classify(0, False, {"junit": True, "tests": 3}) == "passed"
    assert suite.classify(1, False, {"junit": False}) == "no_report"      # run 46190543838: no pytest, no JUnit
    assert suite.junit_counts(tmp_path / "missing.xml") == {"junit": False}
    summary = suite.summarize({"x": {"class": "failures", **counts}, "y": {"class": "not_run"}})
    assert summary["by_class"] == {"failures": 1, "not_run": 1} and summary["executed"] == 2    # 5 - skip - coll - err
    assert summary["counts_known_files"] == 1 and summary["counts_unknown_files"] == []
    unknown = suite.summarize({"z": {"class": "collection_error", "junit": False}})
    assert unknown["counts_unknown_files"] == ["z"] and unknown["collection_errors"] == 0 and unknown["tests"] == 0


def test_suite_runner_keeps_counts_per_file_and_honours_the_budget(tmp_path):
    suite = load("w0_suite")
    tests = tmp_path / "tests"
    (tests / "s4").mkdir(parents=True)
    (tests / "test_ok.py").write_text("def test_one():\n    assert True\n")
    (tests / "test_broken.py").write_text("import module_that_does_not_exist_w0\n")
    (tests / "s4" / "test_ok.py").write_text("def test_two():\n    assert True\n")       # same name, sub-directory
    (tests / "test_slow.py").write_text("import time\ndef test_slow():\n    time.sleep(60)\n")
    out = tmp_path / "out"
    begun = time.monotonic()
    assert suite.main(["--python", sys.executable, "--output", str(out), "--tests", str(tests),
                       "--per-file", "8"]) == 0
    assert time.monotonic() - begun < 50                                  # the slow file was killed at 8 s
    report = json.loads((out / "suite.json").read_text())
    assert report["files"]["test_ok.py"]["class"] == "passed"
    assert report["files"]["s4/test_ok.py"]["class"] == "passed"         # Codex W0 r2 (point 2): recursive
    assert (out / "junit" / "s4__test_ok.xml").is_file() and (out / "junit" / "test_ok.xml").is_file()
    assert report["files"]["test_broken.py"]["class"] == "collection_error"
    slow = report["files"]["test_slow.py"]
    assert slow["class"] == "timeout" and "partial" in slow and slow["junit"] is False
    summary = report["summary"]
    assert "test_slow.py" in summary["counts_unknown_files"] and summary["tests"] >= 2   # unknown, never zero
    assert suite.main(["--python", sys.executable, "--output", str(tmp_path / "none"), "--tests", str(tests),
                       "--budget", "-1"]) == 0
    assert {f["class"] for f in json.loads((tmp_path / "none" / "suite.json").read_text())["files"].values()} == {
        "not_run"}


def test_bounded_run_keeps_partial_output_and_kills_the_child(tmp_path):
    probe = load()
    begun = time.monotonic()
    result = probe.run([sys.executable, "-c", "import time; print('marker', flush=True); time.sleep(60)"], timeout=3)
    assert result["timeout"] is True and "marker" in result["stdout"] and time.monotonic() - begun < 20


def test_task_presence_is_indeterminate_unless_the_list_was_read(monkeypatch):
    probe = load()
    monkeypatch.setattr(probe, "run", lambda *a, **k: {"rc": 3, "stdout": ""})
    assert probe.task_presence("x") == "indeterminate"
    monkeypatch.setattr(probe, "run", lambda *a, **k: {"rc": 0, "stdout": "noise\n"})
    assert probe.task_presence("x") == "indeterminate"
    monkeypatch.setattr(probe, "run", lambda *a, **k: {"rc": 0, "stdout": '{"count":0}\n'})
    assert probe.task_presence("x") == "absent"
    monkeypatch.setattr(probe, "run", lambda *a, **k: {"rc": 0, "stdout": '{"count":1}\n'})
    assert probe.task_presence("x") == "present"


def test_pywin32_paths_come_from_the_parent_with_site():
    probe = load()
    assert "site = sys.argv[1]" in probe.PYWIN32_EXPLICIT and "sysconfig.get_paths" not in probe.PYWIN32_EXPLICIT
    body = (ROOT / "tools/w0/w0_probe.py").read_text().split("def probe_pywin32")[1].split("\ndef ")[0]
    assert 'sysconfig.get_paths()["purelib"]' in body and "PYWIN32_EXPLICIT, purelib]" in body
