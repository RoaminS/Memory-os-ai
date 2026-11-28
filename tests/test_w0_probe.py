"""4.2.0, Lot 2, W0: static checks of the Windows exploration workflow and the shape of its probe report (the probes
themselves run on windows-2025 only; here each non-portable probe answers ``not_windows``)."""
import importlib.util
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/w0-windows.yml").read_text()


def load():
    spec = importlib.util.spec_from_file_location("w0_probe", ROOT / "tools/w0/w0_probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_w0_runs_only_on_its_own_branch_pinned_and_read_only():
    assert re.search(r"^on:\n  push:\n    branches: \[\"w0/windows-explore\"\]\n\n", WORKFLOW, re.M)
    assert "workflow_dispatch" not in WORKFLOW and "pull_request" not in WORKFLOW
    assert "feature/4.2.0\"]" not in WORKFLOW and "branches: [\"main\"]" not in WORKFLOW
    uses = re.findall(r"uses:\s*(\S+)", WORKFLOW)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use) for use in uses), uses
    assert "permissions:\n  contents: read" in WORKFLOW and "secrets." not in WORKFLOW
    assert "runs-on: windows-2025" in WORKFLOW
    assert [line for line in WORKFLOW.splitlines() if "8765" in line and not line.lstrip().startswith("#")] == []


def test_w0_never_gates_and_always_keeps_its_evidence():
    steps = WORKFLOW.split("      - ")
    probes = next(s for s in steps if s.startswith("name: W0 probes"))
    suite = next(s for s in steps if s.startswith("name: Portable suite on Windows"))
    assert "continue-on-error: true" in probes and "continue-on-error: true" in suite
    upload = next(s for s in steps if "upload-artifact" in s)
    assert "if: always()" in upload and "name: w0-windows" in upload
    for pin in ('"uvicorn==0.41.0"', '"pywin32==312"', 'CPYTHON: "3.11.18"', 'UV_VERSION: "0.13.9"'):
        assert pin in WORKFLOW, pin


def test_probe_report_shape_on_this_host(tmp_path):
    probe = load()
    out = tmp_path / "w0.json"
    assert probe.main(["--output", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["format"] == "memory-os-w0-probe-v1" and report["gate_value"] is None
    assert set(report["probes"]) == set(probe.PROBES)
    for name, result in report["probes"].items():
        expected = {"measured", "probe_failed"} if (probe.WINDOWS or name in probe.PORTABLE) else {"not_windows"}
        assert result["status"] in expected, (name, result)
    o_binary = report["probes"]["o_binary"]
    assert o_binary["status"] == "measured" and o_binary["without_o_binary"]["written"] == 32
    assert list(tmp_path.iterdir()) == [out]


def test_probe_errors_record_types_never_messages_and_never_port_8765(monkeypatch):
    probe = load()
    recorded = probe.error_of(PermissionError(13, "SECRET-W0 path"))
    assert recorded == {"error_type": "builtins.PermissionError", "errno": 13, "winerror": None}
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
    code_lines = [line for line in source.split('"""', 2)[2].splitlines() if "8765" in line]   # after the docstring
    assert code_lines == ["FORBIDDEN_PORT = 8765"]
    assert "net user" not in source.lower() and "-credential" not in source.lower()
