"""4.5.0, Lot 7: static checks of what is prepared and not executed (container image, Homebrew formula, native workflow of
the Windows logon task), and the renderer of the formula. In ``tests/``, outside the P1 suites of the cells.

The workflows are read line by line (stdlib, no YAML parser), as the other workflow checks.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
IMAGE = (WORKFLOWS / "container-image.yml").read_text(encoding="utf-8")
TASK = (WORKFLOWS / "windows-task.yml").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
TEMPLATE = (ROOT / "distribution/homebrew/memory-os-ai.rb.in").read_text(encoding="utf-8")


def load(path):
    spec = importlib.util.spec_from_file_location(Path(path).stem, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


formula = load("scripts/render_homebrew_formula_450.py")
task_report = load("tools/w1/task_report.py")


def code(text):
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def jobs(text):
    """{job: its text}, comments removed."""
    body = code(text).split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([\w-]+):\n", "\n" + body)
    return dict(zip(parts[1::2], parts[2::2]))


# ------------------------------------------------------------------------------------------------ the image workflow
def test_no_branch_nor_pull_request_can_publish_the_image():
    head = code(IMAGE).split("\njobs:\n")[0]
    assert re.search(r"(?m)^on:\n  release:\n    types: \[published\]\n  workflow_dispatch:\n\n", head)
    assert "push:" not in head and "pull_request" not in IMAGE.replace("no push nor pull_request trigger", "")
    assert "\npermissions: {}\n" in head
    guards = {name: re.search(r"(?m)^    if: (.+)$", text)[1] for name, text in jobs(IMAGE).items()}
    assert set(guards) == {"build", "publish"} and guards["build"] == guards["publish"]
    terms = guards["build"].split(" && ")
    assert "||" not in guards["build"] and set(terms) == {
        "github.ref_type == 'tag'", "startsWith(github.ref, 'refs/tags/v')", "vars.MEMORY_OS_IMAGE_PUBLISH == github.ref_name",
        "github.repository == 'RoaminS/Memory-os-ai'", "github.repository_id == '952458446'",
        "github.repository_owner_id == '197639244'"}


def test_the_image_job_permissions_are_minimal_and_no_secret_is_used():
    assert "secrets." not in IMAGE and "pull_request" not in code(IMAGE) and "latest" not in code(IMAGE)
    granted = {name: set(re.findall(r"(?m)^      ([\w-]+): (?:read|write)\b", text.split("    steps:\n")[0]))
               for name, text in jobs(IMAGE).items()}
    assert granted == {"build": {"contents", "packages", "id-token", "attestations"},
                       "publish": {"packages", "id-token", "attestations"}}
    assert "contents: write" not in code(IMAGE)


@pytest.mark.parametrize("text", [IMAGE, TASK], ids=["container-image", "windows-task"])
def test_actions_are_pinned_by_commit_and_the_shape_suits_the_qualification_tools(text):
    uses = re.findall(r"(?m)^\s*(?:- )?uses: (.+)$", text)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", use) for use in uses), uses
    for job in jobs(text).values():
        assert not re.search(r"(?m)^    name:", job)                       # the job is named by its key
        matrix = re.search(r"(?m)^      matrix:\n((?:        .+\n)+)", job)
        assert matrix is None or len(matrix[1].splitlines()) == 1          # one dimension
    uploads = text.count("uses: actions/upload-artifact@")
    assert uploads == len(re.findall(r"(?m)^          retention-days: 7$", text))
    assert "${{ github.event" not in text and "${{ inputs." not in text    # nothing of an event reaches a shell


def test_every_expression_reaches_a_shell_through_the_environment():
    for text in (IMAGE, TASK):
        for run in re.findall(r"(?m)^        run: \|\n((?:          .*\n|\n)+)", text) + re.findall(r"run: (?!\|)(.+)", text):
            assert "${{" not in run, run


def test_the_image_is_tried_signed_and_verified_before_it_gets_its_version_tag():
    build, publish = jobs(IMAGE)["build"], jobs(IMAGE)["publish"]
    order = ["SHA256SUMS", "push-by-digest=true", "container_smoke.py --image \"${IMAGE}@${DIGEST}\"", "sbom-path:",
             "Provenance of this architecture"]
    assert [build.index(step) for step in order] == sorted(build.index(step) for step in order)
    assert "--tag" not in build and "tags:" not in build                   # by digest only
    assert 'echo "${IMAGE}:${VERSION} already exists' in publish
    order = ["already exists", "--tag \"${IMAGE}:${STAGING}\"", "Provenance of the index", "cosign sign --yes --recursive",
             "cosign verify --certificate-identity", "gh attestation verify", "--tag \"${IMAGE}:${VERSION}\""]
    assert [publish.index(step) for step in order] == sorted(publish.index(step) for step in order)
    assert "upload-artifact: false" in build and "upload-release-assets: false" in build and "artifact@" not in IMAGE
    assert (ROOT / "tools/qualify413/container_smoke.py").is_file()


def test_the_wheel_check_of_the_image_accepts_only_the_wheel_of_the_release_and_of_the_tag(tmp_path):
    script = re.search(r"<<'PY'\n(.*?)\n +PY\n", IMAGE, re.S)[1]
    script = "\n".join(line.removeprefix(" " * 10) for line in script.splitlines())
    wheel = tmp_path / "memory_os_ai-4.5.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("memory_os_v4/_build_identity.json", json.dumps({"source_commit": "a" * 40}))
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()

    def check(sums, commit):
        (tmp_path / "SHA256SUMS").write_text(sums)
        return subprocess.run([sys.executable, "-I", "-B", "-", str(wheel), commit], input=script, text=True,
                              capture_output=True).returncode
    good = f"{digest}  {wheel.name}\n"
    assert check(good, "a" * 40) == 0
    for sums, commit in ((good, "b" * 40), (good.replace(digest, "0" * 64), "a" * 40), ("", "a" * 40), (good * 2, "a" * 40)):
        assert check(sums, commit) != 0


def test_the_base_images_are_pinned_by_digest_and_the_image_keeps_its_rules():
    froms = re.findall(r"(?m)^FROM (\S+)", DOCKERFILE)
    assert len(froms) == 2 and all(re.search(r"@sha256:[0-9a-f]{64}$", image) for image in froms)
    uv = re.search(r"(?m)^ARG UV_VERSION=(\S+)$", DOCKERFILE)[1]
    assert f'UV_VERSION: "{uv}"' in IMAGE and froms[0].startswith("ghcr.io/astral-sh/uv:${UV_VERSION}@")
    assert "USER 10001:10001" in DOCKERFILE and "MEMORY_V4_TOKEN_FILE=/run/memory-os/http.token" in DOCKERFILE
    assert "org.opencontainers.image.source=\"https://github.com/RoaminS/Memory-os-ai\"" in DOCKERFILE


# ------------------------------------------------------------------------------------------------ the Windows workflow
def test_the_windows_task_workflow_plays_the_exact_inventory_and_deposits_nothing_on_a_trial():
    assert 'branches: ["feature/4.5.0", "essai/4.5.0-r*"]' in TASK and "workflow_dispatch" not in TASK
    assert "permissions:\n  contents: read\n" in TASK and "secrets." not in TASK and "windows-latest" not in TASK
    assert "tools/w1/task_report.py" in TASK and "v4/tests/test_logon_task_windows_450.py" in TASK
    assert "exit 3" in TASK and "continue-on-error" not in TASK.split("- name: Logon task tests")[1].split("      - name:")[0]
    steps = re.split(r"(?m)^      - ", code(TASK))
    artifact = [step for step in steps if "artifact@" in step]
    assert len(artifact) == 2
    assert all("if: ${{ !startsWith(github.ref, 'refs/heads/essai/') }}" in step for step in artifact)
    trial = [step for step in steps if "trial_ci.py" in step]
    assert len(trial) == 1 and "if: startsWith(github.ref, 'refs/heads/essai/')" in trial[0]
    for name in re.findall(r"MEMORY_OS_TASK_\w+", (ROOT / "v4/tests/test_logon_task_windows_450.py").read_text("utf-8")):
        assert name == "MEMORY_OS_TASK_" or f"$env:{name} = " in TASK, name
    assert "::add-mask::$password" in TASK and "if: always()" in TASK
    # a run that stops half-way names the test in progress; the standard account's child says its exit code and its error
    assert "-m pytest -c pyproject.toml -v " in TASK and " -q " not in code(TASK)
    native = (ROOT / "v4/tests/test_logon_task_windows_450.py").read_text("utf-8")
    assert "-RedirectStandardError" in native and "exit code: $($p.ExitCode)" in native
    assert native.index('measure("standard_account_process"') < native.index("assert done.returncode == 0, (done.stdout[-4000:]")
    assert not re.search(r"-Local(User|Group)", TASK) and '.Delete("User", "l7std")' in TASK     # as windows-dev.yml


def test_the_diagnostic_comes_first_and_never_hides_a_failure():
    steps = re.split(r"(?m)^      - ", code(TASK.split("\n  windows-task:\n")[1]))[1:]
    assert "actions/checkout@" in steps[0] and "./tools/w1/task_diagnostic.ps1" in steps[1]
    assert "continue-on-error: true" in steps[1] and "\n    if: ${{ !cancelled() }}" in TASK.split("\n  windows-task:\n")[1]
    free = [step.split("\n")[0] for step in steps if "continue-on-error: true" in step]
    assert len(free) == 3 and all(name.startswith(("name: Diagnostic", "name: The published 4.4.1", "name: What the Task"))
                                  for name in free), free
    script = (ROOT / "tools/w1/task_diagnostic.ps1").read_text(encoding="ascii")
    for measure in ("session_of_this_process", "query_session", "logon_sessions", "whoami.exe\" /all", "Get-Service Schedule",
                    "'Interactive', 'S4U'", "LastTaskResult", "HResult", "Operational"):
        assert measure in script, measure
    assert "Password" not in script and "memory-os-admin" not in script


MODULE = "def test_windows_a():\n    pass\n\n\ndef test_windows_b():\n    pass\n\n\ndef test_posix_c():\n    pass\n"


@pytest.mark.parametrize("cases, rc, code_, verdict", [
    ({"a": "", "b": ""}, 0, 0, "ok"),
    ({"a": "", "b": '<skipped message="Skipped: NOT PLAYED: no session: measured"/>'}, 0, 3, "incomplete"),
    ({"a": "", "b": '<skipped message="NOT PLAYED: "/>'}, 0, 1, "refused"),              # no reason given
    ({"a": "", "b": '<skipped message="another reason"/>'}, 0, 1, "refused"),
    ({"a": "", "b": '<failure message="x"/>'}, 1, 1, "refused"),
    ({"a": '<skipped message="NOT PLAYED: x"/>', "b": '<error message="x"/>'}, 1, 1, "refused"),
    ({"a": '<skipped message="NOT PLAYED: x"/>', "b": '<skipped message="NOT PLAYED: x"/>'}, 0, 1, "refused"),
    ({"a": ""}, 0, 1, "refused"), ({"a": "", "b": "", "d": ""}, 0, 1, "refused"), ({"a": "", "b": ""}, 2, 1, "refused")])
def test_what_was_not_played_is_counted_apart_and_never_green(tmp_path, capsys, cases, rc, code_, verdict):
    (tmp_path / "test_x.py").write_text(MODULE)
    (tmp_path / "x.xml").write_text("<testsuites><testsuite>" + "".join(
        f'<testcase name="test_windows_{name}">{inner}</testcase>' for name, inner in cases.items()) + "</testsuite></testsuites>")
    out = tmp_path / "x.json"
    assert task_report.main(["--junit", str(tmp_path / "x.xml"), "--output", str(out), "--pytest-rc", str(rc),
                             "--tests", str(tmp_path / "test_x.py")]) == code_
    report = json.loads(out.read_text())
    assert report["verdict"] == verdict and f"{len(report['not_played'])} NOT PLAYED" in capsys.readouterr().out
    if verdict == "incomplete":
        assert report["not_played"] == {"test_windows_b": "no session: measured"} and report["passed"] == ["test_windows_a"]


def test_the_native_tests_that_need_a_session_have_a_twin_that_does_not():
    import ast
    tree = ast.parse((ROOT / "v4/tests/test_logon_task_windows_450.py").read_text(encoding="utf-8"))
    tests = {node.name: ast.unparse(node) for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name.startswith("test_windows_")}
    session = {name for name, text in tests.items() if "needs_a_session()" in text}
    s4u = {name for name, text in tests.items() if "under_s4u()" in text}
    assert len(tests) == 13 and len(session) == 3 and len(s4u) == 4 and not session & s4u
    assert {name for name, text in tests.items() if "'start', '--apply'" in text} <= session       # the product's own task


def test_the_other_workflows_still_publish_nothing():
    for path in WORKFLOWS.glob("*.yml"):
        if path.name != "container-image.yml":
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"packages: write|id-token: write|docker login|login-action|build-push-action|cosign", text)


# ------------------------------------------------------------------------------------------------ the formula
def wheel(directory, version, *, metadata=None):
    path = directory / f"memory_os_ai-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"memory_os_ai-{version}.dist-info/METADATA",
                         f"Metadata-Version: 2.4\nName: memory-os-ai\nVersion: {metadata or version}\n")
    return path


def test_the_formula_holds_the_release_wheel_and_every_package_of_the_lexical_lock(tmp_path, capsys):
    version = re.search(r'(?m)^version = "([^"]+)"$', (ROOT / "pyproject.toml").read_text())[1]
    path, output = wheel(tmp_path, version), tmp_path / "memory-os-ai.rb"
    assert formula.main(["--wheel", str(path), "--output", str(output)]) == 0
    text = output.read_text(encoding="utf-8")
    lock = dict(line.split("==") for line in formula.CONSTRAINTS.read_text().splitlines() if not line.startswith("#"))
    blocks = re.findall(r'  resource "([^"]+)" do\n    url "([^"]+)", using: :nounzip\n    sha256 "([0-9a-f]{64})"\n  end\n', text)
    assert len(blocks) == len(lock) == 36 and {name for name, _, _ in blocks} == set(lock)
    manifest = {a["name"]: a for a in json.loads(formula.MANIFEST.read_text())["artifacts"]}
    for name, url, digest in blocks:
        chosen = [w for w in manifest[name]["wheels"] if w["url"] == url and w["sha256"] == digest]
        assert len(chosen) == 1 and f"-{lock[name]}-" in url.rsplit("/", 1)[1]
        assert re.search(r"-(py3|py2\.py3)-none-any\.whl$|macosx_\d+_\d+_(arm64|universal2)\.whl$", url), url
    assert f'version "{version}"' in text and hashlib.sha256(path.read_bytes()).hexdigest() in text
    assert f"/releases/download/v{version}/memory_os_ai-{version}-py3-none-any.whl" in text
    assert "@VERSION@" not in text and "test do" in text and "http.token" not in text
    capsys.readouterr()
    assert formula.main(["--wheel", str(path), "--output", str(output)]) == 1          # never overwritten
    assert output.read_text(encoding="utf-8") == text


def test_the_formula_keeps_the_names_of_the_compiled_modules():
    """B4: Homebrew renames every library after the installation; rpds-py 0.30.0 and tiktoken 0.12.0 have no room for the
    absolute name (measured with install_name_tool on 2026-12-17, not with brew)."""
    body = [line for line in TEMPLATE.splitlines() if not line.lstrip().startswith("#")]
    assert body.count("  preserve_rpath") == 1 and body.index("  preserve_rpath") < body.index("  def install")


def test_the_formula_says_the_preview_then_the_removal_before_brew_uninstall():
    """Codex 450 Lot 7, r1: ``uninstall`` without ``--apply`` removes nothing; both commands come before ``brew uninstall``."""
    caveats = TEMPLATE[TEMPLATE.index("  def caveats"):TEMPLATE.index("  test do")]
    lines = [line.strip() for line in caveats.splitlines()]
    preview, removal = lines.index("memory-os-admin uninstall"), lines.index("memory-os-admin uninstall --apply")
    assert preview < removal and "Before `brew uninstall memory-os-ai`" in " ".join(lines[:preview])
    assert "never removed by Homebrew" in caveats


def test_the_renderer_refuses_another_wheel_or_lock(tmp_path, capsys):
    out = ["--output", str(tmp_path / "x.rb")]
    version = re.search(r'(?m)^version = "([^"]+)"$', (ROOT / "pyproject.toml").read_text())[1]
    bad = tmp_path / "bad"
    bad.mkdir()
    for path in (wheel(tmp_path, "9.9.9"), wheel(bad, version, metadata="0.0.1"), tmp_path / "other.whl",
                 tmp_path / f"memory_os_ai-{version}-py3-none-any.whl"):
        assert formula.main(["--wheel", str(path), *out]) == 1, path
    assert not (tmp_path / "x.rb").exists() and "refused" in capsys.readouterr().err
    manifest, constraints = json.loads(formula.MANIFEST.read_text()), formula.CONSTRAINTS.read_text()
    for change in ({"cell_id": "macos-arm64-py312"}, {"lock_state": "draft"}, {"artifacts": manifest["artifacts"][1:]},
                   {"artifacts": [{**manifest["artifacts"][0], "version": "0"}, *manifest["artifacts"][1:]]},
                   {"artifacts": [{**manifest["artifacts"][0], "wheels": []}, *manifest["artifacts"][1:]]}):
        with pytest.raises(formula.Refused):
            formula.resources({**manifest, **change}, constraints)
    with pytest.raises(formula.Refused):
        formula.resources(manifest, constraints + "evil==1\n")


def test_the_preferred_wheel_is_the_one_pip_takes_on_the_cell():
    names = ["x-1-cp311-cp311-macosx_11_0_arm64.whl", "x-1-cp311-cp311-macosx_10_9_universal2.whl",
             "x-1-cp311-abi3-macosx_11_0_arm64.whl", "x-1-cp39-abi3-macosx_11_0_arm64.whl", "x-1-py3-none-any.whl"]
    assert sorted(reversed(names), key=formula.rank) == names
    for other in ("x-1-cp312-cp312-macosx_11_0_arm64.whl", "x-1-cp312-abi3-macosx_11_0_arm64.whl",
                  "x-1-cp311-cp311-macosx_11_0_x86_64.whl", "x-1-cp311-cp311-manylinux_2_28_aarch64.whl"):
        assert formula.rank(other) is None


def test_the_exchange_of_brew_test_lists_the_tools(tmp_path):
    """The stdio exchange of the formula's ``test do``, with the same three settings, against this tree."""
    assert all(f'ENV["{name}"]' in TEMPLATE for name in ("MEMORY_V4_DIR", "MEMORY_V4_RETRIEVAL_PROFILE", "MEMORY_V4_STORE_BACKEND"))
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "brew", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    env = {key: value for key, value in os.environ.items() if not key.startswith("MEMORY_V4_")}
    env.update(HOME=str(tmp_path), PYTHONPATH=str(ROOT / "v4/src"), MEMORY_V4_DIR=str(tmp_path / "store"),
               MEMORY_V4_RETRIEVAL_PROFILE="lexical", MEMORY_V4_STORE_BACKEND="sqlite_s1")
    done = subprocess.run([sys.executable, "-B", "-m", "memory_os_v4.server"], env=env, text=True, capture_output=True,
                          input="".join(json.dumps(request) + "\n" for request in requests), timeout=120)
    assert done.returncode == 0 and "memory_search" in done.stdout, done.stderr[-2000:]


def test_the_documents_claim_no_installer_and_no_qualification():
    installers = (ROOT / "docs/INSTALLERS.md").read_text(encoding="utf-8")
    task = (ROOT / "docs/WINDOWS_LOGON_TASK.md").read_text(encoding="utf-8")
    assert "**No graphical or system installer of Memory OS ai exists**" in installers and "**never executed**" in installers
    assert task.count("not qualified") >= 2 and "ends the server by force" in task
    for text in (installers, task, (ROOT / "README.md").read_text(encoding="utf-8")):
        assert "brew install memory-os-ai" not in text and "docker pull ghcr.io/roamins" not in text
