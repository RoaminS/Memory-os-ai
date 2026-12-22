"""4.1.3 Lot 3: static checks of the Linux-cell and container qualification tooling (it runs on CI runners only)."""
import importlib.util
import json
import os
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/linux-cells.yml").read_text()
DOCKERFILE = (ROOT / "Dockerfile").read_text()


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools/qualify413" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_action_is_pinned_by_commit_sha_and_nothing_is_published():
    uses = re.findall(r"uses:\s*(\S+)", WORKFLOW)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use) for use in uses), uses
    assert "permissions:\n  contents: read" in WORKFLOW
    for forbidden in ("docker push", "docker login", "twine", "pypi-publish", "gh release", "packages: write"):
        assert forbidden not in WORKFLOW


def test_the_workflow_runs_the_tools_that_exist_on_the_retained_runners():
    for path in ("tools/qualify413/linux_cell.py", "tools/qualify413/container_smoke.py",
                 "tools/locks/411/entree_lexical.txt"):
        assert path in WORKFLOW and (ROOT / path).is_file(), path
    assert "runs-on: ubuntu-24.04-arm" in WORKFLOW and "runs-on: ubuntu-24.04\n" in WORKFLOW
    assert 'UV_VERSION: "0.13.9"' in WORKFLOW and "--exclude-newer 2026-12-07T00:00:00Z" in WORKFLOW
    assert "x86_64-manylinux_2_28" in WORKFLOW
    # x86_64 is qualified only on request, once its lock is embedded
    assert "if: github.event_name == 'workflow_dispatch' && inputs.qualify_x86_64" in WORKFLOW


def test_the_dockerfile_contract():
    assert "USER 10001:10001" in DOCKERFILE and "useradd --uid 10001" in DOCKERFILE
    # D8: never by default; the opt-in is appended at docker run (Codex Lot 3 r1 item 2)
    assert 'ENTRYPOINT ["/opt/memory-os/venv/bin/memory-os-admin", "serve", "--profile", "lexical"]' in DOCKERFILE
    assert "--container-listen-all\n" in DOCKERFILE and "ENTRYPOINT" not in DOCKERFILE.split("--container-listen-all")[-1].split("\n")[0]
    assert "http_get(s.ready_url" in DOCKERFILE and "urlopen" not in DOCKERFILE   # no proxy, no redirect (item 1)
    assert "MEMORY_V4_TOKEN_FILE=/run/memory-os/http.token" in DOCKERFILE
    assert not re.search(r"(?m)^\s*ENV[^\n]*MEMORY_V4_TOKEN=", DOCKERFILE)       # never a token in the environment
    assert "HEALTHCHECK" in DOCKERFILE and "s.ready_url" in DOCKERFILE
    assert "127.0.0.1:8765:8765" in DOCKERFILE                                    # documented loopback publication
    assert "uv python install" in DOCKERFILE and "(3,51,3)" in DOCKERFILE        # standalone CPython, SQLite read back
    assert (ROOT / ".dockerignore").read_text().splitlines()[-2:] == ["*", "!dist/*.whl"]
    # 4.4.0 (I9): the server log goes to standard error, so `docker logs` holds the bind line that container_smoke.py
    # reads (http://127.0.0.1:8765/mcp/); without it the HTTP server writes /data/ops/logs/server.log (CI 49096979877).
    runtime_env = re.search(r"(?m)^USER 10001:10001\nENV ((?:[^\n]*\\\n)*[^\n]*)$", DOCKERFILE)
    assert runtime_env and re.search(r"(?m)^\s*MEMORY_V4_LOG_FILE=-\s*(\\)?$", runtime_env.group(1))


def test_linux_cell_helpers(tmp_path):
    tool = load("linux_cell")
    text = "notice line\n{\"a\": 1}\nmore\n[{\"status\": \"PASS\"}]\n"
    assert tool.Run.last_json(text) == [{"status": "PASS"}]
    with pytest.raises(tool.Refused):
        tool.Run.last_json("no json at all")
    (tmp_path / "x").write_text("1")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "y").write_text("2")
    before = tool.inventory(tmp_path, exclude=("logs",))
    (tmp_path / "logs" / "y").write_text("3")
    assert tool.inventory(tmp_path, exclude=("logs",)) == before
    (tmp_path / "x").write_text("changed")
    assert tool.inventory(tmp_path, exclude=("logs",)) != before
    assert set(tool.ALL_GATES) == {"P1", "P3", "P4", "P5", "P6", "P7"}


def test_linux_cell_refuses_outside_linux(monkeypatch, capsys):
    tool = load("linux_cell")
    monkeypatch.setattr(tool.sys, "platform", "darwin")
    assert tool.main(["--cell", "ubuntu2404-arm64-py311", "--dist", "d", "--cpython", "3.11.18", "--output", "o"]) == 2
    assert "Linux runner is required" in capsys.readouterr().err


def test_p6_worker_keeps_the_frozen_data_of_4_1_1():
    worker = load("p6_worker")
    assert worker.PLAN_FORMAT == "qualify413-linux-p6-v1"
    assert len(worker.LEXICAL_FACTS) >= 3 and len(worker.LEXICAL_QUERIES) >= 3
    assert len(worker.fixed_data_sha256()) == 64


def p1_list(cell):
    return json.loads((ROOT / f"tools/qualify413/p1_deselection_{cell}.json").read_text())


@pytest.mark.parametrize("cell", ["ubuntu2404-arm64-py311", "ubuntu2404-x86_64-py311"])
def test_p1_lists_are_motivated_and_name_what_exists_in_the_tree(cell):
    tool = load("linux_cell")
    listed = p1_list(cell)
    assert tool.p1_list_problems(listed, cell) == []
    assert listed["origine"]["format"] == "qual411-p1-deselection-v7" and len(listed["origine"]["sha256"]) == 64
    common, own = listed["lexicale"], listed["par_cellule"][cell]
    assert set(listed["par_cellule"]) == {cell} and common["ignore"] and common["deselect"] and own["deselect"]
    for entry in common["ignore"]:
        assert (ROOT / "v4/tests" / entry["fichier"]).is_file(), entry["fichier"]
    for entry in common["deselect"] + own["deselect"]:
        path, _, rest = entry["noeud"].partition("::")
        source = (ROOT / "v4" / path).read_text()
        # 4.5.0: a module may collect the tests of another one (``from test_x import *``, test_pure_reads_jsonl_450)
        source += "".join((ROOT / "v4/tests" / f"{name}.py").read_text() for name in re.findall(r"^from (test_\w+) import \*", source, re.M))
        assert f"def {rest.split('::')[-1].split('[')[0]}(" in source, entry["noeud"]
    for entry in listed["sauts_prevus"]:
        assert entry["raison"] in (ROOT / "v4/tests" / entry["fichier"]).read_text(), entry
    # ported 4.1.1 entries and new 4.1.3 / 4.4.0 ones are told apart; dropped v7 entries say why
    assert {e["origine"] for e in common["ignore"] + common["deselect"] + own["deselect"]
            if not e["origine"].startswith("4.5.0 (Lot")} <= {          # 4.5.0: judged in test_p1_lists_450.py
        "v7", "v7 (S1 reclassé b)", "4.1.3", "4.1.3 (run CI n° 2)", ORIGIN_440}
    assert all(d["pourquoi"] for d in listed["retirees"])
    assert listed["comptes"]["ignore"] == len(common["ignore"])


ORIGIN_440 = "4.4.0 (runs CI 49096979877 et 49096979876, 95148e8)"
IGNORED_440 = {"test_code_anchors_jsonl_440.py", "test_secret_guard_jsonl_440.py", "test_secret_guard_selfcheck_440.py",
               "test_store_identity_jsonl_440.py"}


def _builds_the_semantic_hash_engine(source: str) -> bool:
    """The module builds an engine of the SEMANTIC profile with the hash encoder (FAISS required, memory.py
    ``_require_semantic_closure``): ``embed_model="hash"`` passed to a call, or the server's own selfcheck (which does
    the same, server.py ``_selfcheck``); and never the lexical profile."""
    import ast
    tree = ast.parse(source)
    hashed = any(isinstance(node, ast.keyword) and node.arg == "embed_model" and isinstance(node.value, ast.Constant)
                 and node.value.value == "hash" for node in ast.walk(tree))
    selfcheck = any(isinstance(node, ast.Attribute) and node.attr == "_selfcheck" for node in ast.walk(tree))
    lexical = any((isinstance(node, ast.Attribute) and node.attr in ("lexical", "PROFILE_LEXICAL"))
                  or (isinstance(node, ast.keyword) and node.arg == "retrieval_profile") for node in ast.walk(tree))
    return (hashed or selfcheck) and not lexical


def test_the_4_4_0_ignored_modules_are_semantic_faiss_modules_only():
    """CI-J0 4.4.0 (runs 49096979877 arm64, 49096979876 Windows): exactly the four modules whose every case failed
    with ``ProfileError ... (faiss)`` are ignored with the 4.4.0 origin, in the three lists (same lexical section), and
    each one builds the semantic hash engine and never the lexical profile: no lexical module is hidden this way."""
    windows = p1_list("windows-x86_64-py311")
    for cell in ("ubuntu2404-arm64-py311", "ubuntu2404-x86_64-py311"):
        ignored = {e["fichier"] for e in p1_list(cell)["lexicale"]["ignore"] if e["origine"] == ORIGIN_440}
        assert ignored == IGNORED_440, cell
    assert {e["fichier"] for e in windows["lexicale"]["ignore"] if e["origine"] == ORIGIN_440} == IGNORED_440
    assert windows["comptes"]["ignore"] == len(windows["lexicale"]["ignore"]) + len(
        windows["par_cellule"]["windows-x86_64-py311"].get("ignore", []))
    for name in sorted(IGNORED_440):
        assert _builds_the_semantic_hash_engine((ROOT / "v4/tests" / name).read_text(encoding="utf-8")), name


def test_p1_lists_of_the_two_cells_differ_only_by_the_cell():
    arm, x86 = p1_list("ubuntu2404-arm64-py311"), p1_list("ubuntu2404-x86_64-py311")
    x86.pop("note_cellule")
    for doc, cell in ((arm, "ubuntu2404-arm64-py311"), (x86, "ubuntu2404-x86_64-py311")):
        doc["par_cellule"] = doc["par_cellule"][cell]
        doc.pop("cellule")
    assert arm == x86


def test_p1_list_check_refuses_unmotivated_or_foreign_entries():
    tool = load("linux_cell")
    good = p1_list("ubuntu2404-arm64-py311")
    assert tool.p1_list_problems(good, "ubuntu2404-x86_64-py311")  # another cell's list
    assert tool.p1_list_problems({"format": "qualify413-p1-v1", "tests": []}, "ubuntu2404-arm64-py311")
    for mutate in (lambda d: d["lexicale"]["deselect"][0].pop("preuve"),
                   lambda d: d["lexicale"]["deselect"][0].update(couverture=" "),
                   lambda d: d["lexicale"]["ignore"][0].update(categorie="zz"),
                   lambda d: d["lexicale"]["deselect"].append(dict(d["lexicale"]["deselect"][0])),
                   lambda d: d["lexicale"]["deselect"][0].update(noeud="../tests/x.py::t"),
                   lambda d: d["sauts_prevus"][0].pop("motif"),
                   lambda d: d["par_cellule"].update({"windows-x86_64-py311": {}})):
        bad = json.loads(json.dumps(good))
        mutate(bad)
        assert tool.p1_list_problems(bad, "ubuntu2404-arm64-py311"), mutate


def test_the_p1_gates_dump_a_stack_after_the_same_900_seconds():
    """Trial r4: at 60 s, Python ended in the middle of P1 while the stack of a slow test was read."""
    assert load("linux_cell").P1_STACK_DUMP_S == 900
    for name in ("linux_cell.py", "windows_cell.py"):
        text = (ROOT / "tools/qualify413" / name).read_text(encoding="utf-8")
        assert re.findall(r"faulthandler_timeout=(\{?[\w.]+)", text) == [
            "{P1_STACK_DUMP_S" if name == "linux_cell.py" else "{lc.P1_STACK_DUMP_S"]
    for path in sorted((ROOT / "tools/qualify413").glob("p1_deselection_*.json")):
        assert "faulthandler_timeout=900" in json.loads(path.read_text(encoding="utf-8"))["mode"]


def test_p1_command_is_that_of_the_4_1_1_gate(tmp_path):
    tool = load("linux_cell")
    cell = "ubuntu2404-arm64-py311"
    listed = p1_list(cell)
    argv = tool.p1_pytest_argv(Path("py"), listed, cell, tmp_path / "bt", tmp_path / "j.xml")
    assert "v4/tests" in argv and "tests" not in argv and "-rs" in argv
    assert argv[argv.index("-o") + 1] == f"faulthandler_timeout={tool.P1_STACK_DUMP_S}" and argv[argv.index("not slow") - 1] == "-m"
    selection = tool.p1_selection(listed, cell)
    n_common = len(listed["lexicale"]["ignore"]) + len(listed["lexicale"]["deselect"])
    assert len(selection) == n_common + len(listed["par_cellule"][cell]["deselect"])
    assert all(s.startswith(("--ignore=v4/tests/", "--deselect=v4/tests/")) for s in selection)
    assert len(tool.p1_selection(listed, "ubuntu2404-x86_64-py311")) == n_common  # no section of another cell
    env = tool.p1_environment(tmp_path / "venv", tmp_path / "home")
    assert env["PYTHONPATH"] == f"{ROOT / 'v4/src'}:{ROOT / 'v4'}" and "MEMORY_V4_BUILD_COMMIT" not in env
    assert env["MEMORY_TEST_HASH_V3"] == "1" and env["MEMORY_V4_EMBED_MODEL"] == "hash"
    probe = {"package": str(ROOT / "v4/src/memory_os_v4/__init__.py"), "distribution_installed": False,
             "pythonpath": env["PYTHONPATH"], "build_commit": None}
    assert tool.p1_probe_ok(probe, env)
    for key, value in (("distribution_installed", True), ("build_commit", "abc"),
                       ("package", "/site-packages/memory_os_v4/__init__.py")):
        assert not tool.p1_probe_ok({**probe, key: value}, env)


def test_p1_junit_judgement(tmp_path):
    tool = load("linux_cell")
    junit = tmp_path / "j.xml"
    junit.write_text('<testsuites><testsuite>'
                     '<testcase classname="v4.tests.test_a" name="t1"/>'
                     '<testcase classname="v4.tests.test_ops_e2e" name="t2"><skipped message="loopback bind forbidden '
                     'in this sandbox"/></testcase>'
                     '</testsuite></testsuites>')
    skips = [{"fichier": "test_ops_e2e.py", "raison": "loopback bind forbidden in this sandbox", "motif": "m"}]
    assert tool.judge_p1_junit(junit, skips)["ok"]
    verdict = tool.judge_p1_junit(junit, [])
    assert not verdict["ok"] and verdict["n_blocking_skips"] == 1
    junit.write_text(junit.read_text().replace('name="t1"/>', 'name="t1"><failure message="x"/></testcase>'))
    assert tool.judge_p1_junit(junit, skips)["n_failures"] == 1 and not tool.judge_p1_junit(junit, skips)["ok"]


def test_p1_junit_judgement_reads_the_file_of_a_module_skipped_at_collection(tmp_path):
    """4.3.0 W7-P1b, windows-cell 47134794677: pytest writes a module skipped at collection with an empty classname
    and the dotted module as its name; the listed skip (same file, same reason) admits it, any other file or reason
    still blocks, and a failure or an error is never admitted."""
    tool = load("linux_cell")
    junit = tmp_path / "j.xml"
    case = ('<testcase classname="" name="v4.tests.test_readonly_open_413" time="0.000"><skipped message="collection '
            'skipped">(\'D:\\a\\v4\\tests\\test_readonly_open_413.py\', 19, \'Skipped: POSIX read-only open '
            '(fcntl)\')</skipped></testcase>')
    junit.write_text('<testsuites><testsuite><testcase classname="v4.tests.test_a" name="t1"/>' + case
                     + '</testsuite></testsuites>')
    listed = [{"fichier": "test_readonly_open_413.py", "raison": "POSIX read-only open (fcntl)", "motif": "m"}]
    verdict = tool.judge_p1_junit(junit, listed)
    assert verdict["ok"] and verdict["n_blocking_skips"] == 0 and verdict["expected_skips"][0]["matched"] == [0]
    for other in ([{**listed[0], "fichier": "test_other.py"}], [{**listed[0], "raison": "another reason"}], []):
        assert tool.judge_p1_junit(junit, other)["n_blocking_skips"] == 1
    junit.write_text(junit.read_text().replace('<skipped message="collection skipped">', '<error message="x">')
                     .replace("</skipped>", "</error>"))
    assert tool.judge_p1_junit(junit, listed)["n_errors"] == 1 and not tool.judge_p1_junit(junit, listed)["ok"]

def test_p1_workdir_exists_in_a_fresh_checkout(tmp_path):
    tool = load("linux_cell")
    basetemp, junit = tool.p1_workdir(tmp_path, "p1-cell")
    assert basetemp.parent == junit.parent == tmp_path / ".local-qualification" and basetemp.parent.is_dir()
    assert not basetemp.exists() and junit.name == "p1-cell-junit.xml"


def test_the_write_guard_judges_every_absolute_path_and_only_those(tmp_path, monkeypatch):
    """CI run 2: on Linux /proc/self/fd/N names a pipe 'pipe:[N]' (no path); the guard joined it to the current
    directory and refused a write under the real HOME. Non-filesystem descriptors are skipped, paths still judged."""
    spec = importlib.util.spec_from_file_location("guard_under_test", ROOT / "scripts/test_home_guard.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    home, allowed = tmp_path / "home", tmp_path / "home/allowed"
    allowed.mkdir(parents=True)
    guard = module.HomeWriteGuard(home, (allowed,))
    monkeypatch.chdir(home)                                    # where the old code joined 'pipe:[N]'
    names = {}
    monkeypatch.setattr(guard, "fd_path", lambda fd: names[fd])
    for fd, name in enumerate(("pipe:[33329]", "socket:[4242]", "anon_inode:[eventfd]", "anon_inode:inotify")):
        names[fd] = name
        guard.check(fd)                                       # not a filesystem entry: nothing to judge
    names[10] = str(home / "file")
    with pytest.raises(PermissionError):
        guard.check(10)                                       # an absolute path under HOME is still refused
    names[11] = str(allowed / "file")
    guard.check(11)
    names[12] = str(tmp_path / "outside")
    guard.check(12)
    with pytest.raises(PermissionError):
        guard.check(str(home / "x"))
    with pytest.raises(PermissionError):
        guard.check("relative", dir_fd=10)                     # relative to a directory descriptor under HOME
    assert len(guard.violations) == 3
    monkeypatch.undo()
    read, write = os.pipe()                                    # a real pipe of this platform
    try:
        module.HomeWriteGuard(home).check(write)
    finally:
        os.close(read)
        os.close(write)


# ---------------------------------------------------------------- 4.2.0 Lot 1: reproducible build and TZ matrix
def test_the_build_job_is_reproducible_and_uses_the_hashed_build_requirements():
    build = WORKFLOW.split("\n  build:\n", 1)[1].split("\n  resolve-lock-x86_64:\n", 1)[0]
    assert 'uv python install "${CPYTHON}"' in build and "--require-hashes" in build
    assert "-r tools/build-requirements.txt" in build and "--no-deps" in build
    assert 'export SOURCE_DATE_EPOCH="$(git log -1 --format=%ct HEAD)"' in build and "umask 022" in build
    assert "--no-isolation" in build and 'pip install "build==' not in build and '"wheel"' not in build
    text = (ROOT / "tools/build-requirements.txt").read_text()
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    pins = {line.split("==")[0]: line for line in lines}
    assert set(pins) == {"build", "packaging", "pyproject-hooks", "setuptools"}
    assert all(re.fullmatch(r"[a-z-]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}", line) for line in lines), lines
    assert pins["setuptools"].startswith("setuptools==84.2.1 ")
    import tomllib
    assert tomllib.loads((ROOT / "pyproject.toml").read_text())["build-system"]["requires"] == ["setuptools>=77"]


def test_the_tz_matrix_jobs():
    matrix = WORKFLOW.split("\n  tz-matrix:\n", 1)[1].split("\n  tz-aggregate:\n", 1)[0]
    tool = load("linux_cell")
    for zone in tool.TZ_ZONES:
        assert f'"{zone}"' in matrix
    assert "fail-fast: false" in matrix and "--gates TZ --tz" in matrix and "runs-on: ubuntu-24.04\n" in matrix
    aggregate = WORKFLOW.split("\n  tz-aggregate:\n", 1)[1].split("\n  container-arm64:\n", 1)[0]
    assert "needs: tz-matrix" in aggregate and "tools/qualify413/tz_aggregate.py" in aggregate
    assert "pattern: tz-report-*" in aggregate and (ROOT / "tools/qualify413/tz_aggregate.py").is_file()
    assert "\n  container-x86_64:\n" in WORKFLOW and 'branches: ["feature/4.5.0", "essai/4.5.0-r*"]' in WORKFLOW


def test_tz_selection_readmits_only_the_time_policy_nodes():
    tool = load("linux_cell")
    cell = "ubuntu2404-x86_64-py311"
    listed = p1_list(cell)
    p1, tz = tool.p1_selection(listed, cell), tool.tz_selection(listed, cell)
    readmitted = [s for s in p1 if s not in tz]
    assert readmitted and set(tz) <= set(p1)
    assert all(s.split("=", 1)[1].split("::")[0].removeprefix("v4/") in tool.TZ_READMITTED for s in readmitted)
    assert not any(any(name in s for name in tool.TZ_READMITTED) for s in tz)
    broken = json.loads(json.dumps(listed))
    broken["lexicale"]["ignore"].append({"fichier": "test_time_policy_413.py", "categorie": "b", "motif": "m",
                                        "couverture": "c"})
    with pytest.raises(ValueError, match="time-policy file is ignored"):
        tool.tz_selection(broken, cell)


def test_tz_expected_offsets_and_argument_rules(monkeypatch):
    tool = load("linux_cell")
    assert tool.expected_offsets("UTC") == {"1": 0, "7": 0}
    assert tool.expected_offsets("Europe/Paris") == {"1": 60, "7": 120}
    assert tool.expected_offsets("America/Los_Angeles") == {"1": -480, "7": -420}
    assert tool.expected_offsets("Asia/Tokyo") == {"1": 540, "7": 540}
    monkeypatch.setattr(tool.sys, "platform", "linux")
    base = ["--cell", "ubuntu2404-x86_64-py311", "--dist", "d", "--cpython", "3.11.18", "--output", "o"]
    for extra in (["--gates", "TZ"], ["--gates", "P1", "--tz", "UTC"]):
        with pytest.raises(SystemExit):
            tool.main(base + extra)
    with pytest.raises(SystemExit):
        tool.main(base + ["--gates", "TZ", "--tz", "Mars/Olympus"])
    argv = tool.p1_pytest_argv(Path("py"), {}, "c", Path("bt"), Path("j.xml"), selection=["--deselect=x"],
                               plugins=("tz_probe_plugin",))
    assert argv[argv.index("tz_probe_plugin") - 1] == "-p" and argv[-1] == "--deselect=x"


def _tz_reports(tmp_path, zones, *, tests=("t1", "t2"), offsets=None, failure=None, mutate=None):
    import hashlib
    tool, aggregate = load("linux_cell"), load("tz_aggregate")
    root = tmp_path / "reports"
    for index, zone in enumerate(zones):
        folder = root / f"tz-report-{index}"
        folder.mkdir(parents=True)
        stamp = "2026-11-28T10:00:00"
        from datetime import datetime
        from zoneinfo import ZoneInfo
        wanted = int(ZoneInfo(zone).utcoffset(datetime.fromisoformat(stamp)).total_seconds() // 60)
        got = (offsets or {}).get(zone, wanted)
        cases = "".join(f'<testcase classname="v4.tests.test_x" name="{t}">'
                        + ('<failure message="x"/>' if (failure == (zone, t)) else "") + "</testcase>"
                        for t in (tests[zone] if isinstance(tests, dict) else tests))
        props = (f'<properties><property name="tz_env" value="{zone}"/><property name="tz_gmtoff_start_min" '
                 f'value="{got}"/><property name="tz_gmtoff_end_min" value="{got}"/></properties>')
        junit = folder / "tz-junit.xml"
        junit.write_text(f'<testsuites><testsuite timestamp="{stamp}">{props}{cases}</testsuite></testsuites>')
        report = {"ok": True, "commit": "c" * 40, "cell": "ubuntu2404-x86_64-py311",
                  "artifacts": {"tz-junit.xml": hashlib.sha256(junit.read_bytes()).hexdigest()},
                  "gates": {"TZ": {"ok": True, "zone": zone, "junit": tool.junit_tz_properties(junit),
                                   "selection_sha256": "d" * 64,
                                   "probe": {"tz": zone, "now": got, **aggregate.expected_offsets(zone)}}}}
        if mutate:
            mutate(zone, report, junit)
        (folder / "report.json").write_text(json.dumps(report))
    return root


def _rehash(report, junit):
    import hashlib
    report["artifacts"]["tz-junit.xml"] = hashlib.sha256(junit.read_bytes()).hexdigest()


def test_tz_aggregate_passes_only_the_exact_five_zones_with_the_same_nodes(tmp_path):
    aggregate = load("tz_aggregate")
    zones = list(aggregate.ZONES)
    assert aggregate.judge(_tz_reports(tmp_path / "ok", zones))["ok"]

    def strip_properties(zone, report, junit):      # Codex r1: an XML without properties, JSON copy kept, hash updated
        if zone == "UTC":
            junit.write_text(junit.read_text().split("<properties>")[0] + junit.read_text().split("</properties>")[1])
            _rehash(report, junit)

    def no_identity(zone, report, junit):
        report["commit"], report["cell"] = None, None

    def duplicated(zone, report, junit):
        junit.write_text(junit.read_text().replace("</testsuite>", '<testcase classname="v4.tests.test_x" '
                                                   'name="t1"></testcase></testsuite>'))
        _rehash(report, junit)

    def skipped_here(zone, report, junit):
        if zone == "Asia/Tokyo":
            junit.write_text(junit.read_text().replace('name="t2">', 'name="t2"><skipped message="s"/>'))
            _rehash(report, junit)

    def bad_probe(zone, report, junit):
        if zone == "Europe/Paris":
            report["gates"]["TZ"]["probe"]["7"] = 60

    def other_selection(zone, report, junit):
        if zone == "America/New_York":
            report["gates"]["TZ"]["selection_sha256"] = "e" * 64

    def no_selection(zone, report, junit):
        report["gates"]["TZ"].pop("selection_sha256")

    def anonymous(zone, report, junit):                 # Codex r2 (point 7): <testcase/> in every zone
        junit.write_text(junit.read_text().replace("</testsuite>", "<testcase/></testsuite>"))
        _rehash(report, junit)

    def blank(zone, report, junit):
        junit.write_text(junit.read_text().replace("</testsuite>", '<testcase classname=" " name="t9"/></testsuite>'))
        _rehash(report, junit)

    cases = [
        ("anonymous", _tz_reports(tmp_path / "n", zones, mutate=anonymous), "without a classname or a name"),
        ("blank", _tz_reports(tmp_path / "o", zones, mutate=blank), "without a classname or a name"),
        ("missing", _tz_reports(tmp_path / "a", zones[:4]), "not exactly"),
        ("twice", _tz_reports(tmp_path / "b", zones + ["UTC"]), "reported twice"),
        ("offset", _tz_reports(tmp_path / "c", zones, offsets={"Asia/Tokyo": 0}), "differ from zoneinfo"),
        ("nodes", _tz_reports(tmp_path / "d", zones, tests={**{z: ("t1", "t2") for z in zones},
                                                             "UTC": ("t1",)}), "same test nodes"),
        ("failure", _tz_reports(tmp_path / "e", zones, failure=("Europe/Paris", "t2")), "1 failures"),
        ("properties", _tz_reports(tmp_path / "g", zones, mutate=strip_properties), "differ from zoneinfo"),
        ("identity", _tz_reports(tmp_path / "h", zones, mutate=no_identity), "invalid identity"),
        ("duplicate", _tz_reports(tmp_path / "i", zones, mutate=duplicated), "duplicated"),
        ("skips", _tz_reports(tmp_path / "j", zones, mutate=skipped_here), "same test nodes"),
        ("probe", _tz_reports(tmp_path / "k", zones, mutate=bad_probe), "does not prove the zone"),
        ("selection", _tz_reports(tmp_path / "l", zones, mutate=other_selection), "one attested selection"),
        ("no selection", _tz_reports(tmp_path / "m", zones, mutate=no_selection), "no attested selection"),
    ]
    for label, root, expected in cases:
        verdict = aggregate.judge(root)
        assert not verdict["ok"] and any(expected in p for p in verdict["problems"]), (label, verdict["problems"])
    tampered = _tz_reports(tmp_path / "f", zones)
    junit = tampered / "tz-report-0" / "tz-junit.xml"
    junit.write_text(junit.read_text().replace('name="t2"', 'name="t3"'))
    assert any("not the one of the report" in p for p in aggregate.judge(tampered)["problems"])


def test_the_tz_gate_runs_through_the_driver(tmp_path, monkeypatch):
    """Codex 4.2.0 r1 (point 1): the zone attribute no longer shadows the gate method; the driver reaches tz()."""
    tool = load("linux_cell")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path / "runner"))
    run = tool.Run(tmp_path / "out", "ubuntu2404-x86_64-py311", tmp_path / "dist", "3.11.18", ("TZ",),
                   tz="Asia/Tokyo")
    assert callable(run.tz) and run.zone == "Asia/Tokyo"
    calls = []
    monkeypatch.setattr(tool.Run, "setup", lambda self: calls.append("setup"))
    monkeypatch.setattr(tool.Run, "tz", lambda self: calls.append(("tz", self.zone)))
    assert run.run() == 0 and calls == ["setup", ("tz", "Asia/Tokyo")]
    report = json.loads((tmp_path / "out" / "report.json").read_text())
    assert report["ok"] is True and report["gates"]["TZ"]["ok"] is True


def test_tz_probe_plugin_records_the_offsets_in_the_junit(tmp_path):
    import subprocess
    import sys
    (tmp_path / "test_one.py").write_text("def test_one():\n    assert True\n")
    junit = tmp_path / "j.xml"
    env = {**os.environ, "TZ": "Asia/Tokyo", "PYTHONPATH": str(ROOT / "tools/qualify413")}
    done = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p",
                           "tz_probe_plugin", f"--junitxml={junit}", "--rootdir", str(tmp_path), "-c", os.devnull,
                           str(tmp_path / "test_one.py")], capture_output=True, text=True, env=env, timeout=120,
                          cwd=tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    props = load("linux_cell").junit_tz_properties(junit)["properties"]
    assert props == {"tz_env": "Asia/Tokyo", "tz_gmtoff_start_min": "540", "tz_gmtoff_end_min": "540"}


def test_tz_gate_admits_exactly_the_linux_case_sensitivity_skips(tmp_path):
    """Codex 4.2.0 r2 (point 6): the 4 parametrised skips of test_readonly_open_413.py on a case-sensitive volume are
    declared for the TZ gate; any other skip still blocks."""
    tool = load("linux_cell")
    source = (ROOT / "v4/tests/test_readonly_open_413.py").read_text()
    reason = tool.TZ_EXPECTED_SKIPS[0]["raison"]
    assert source.count(f'pytest.skip("{reason}")') == 2
    assert all(all(isinstance(e[k], str) and e[k].strip() for k in tool.P1_REQUIRED["sauts_prevus"])
               for e in tool.TZ_EXPECTED_SKIPS)

    def junit(extra=""):
        cases = "".join(f'<testcase classname="tests.test_readonly_open_413" name="test_case_variants_{n}[{v}]">'
                        f'<skipped message="{reason}"/></testcase>'
                        for n in ("of_the_store_share_one_identity", "keep_the_reader_engine_exclusion") for v in ("file", "directory"))
        path = tmp_path / f"j{len(extra)}.xml"
        path.write_text(f'<testsuites><testsuite>{cases}{extra}<testcase classname="tests.test_time_policy_413" '
                        f'name="ok"/></testsuite></testsuites>')
        return path
    listed = json.loads((ROOT / "tools/qualify413/p1_deselection_ubuntu2404-x86_64-py311.json").read_text())
    assert tool.judge_p1_junit(junit(), listed.get("sauts_prevus", []))["n_blocking_skips"] == 4
    verdict = tool.judge_p1_junit(junit(), [*listed.get("sauts_prevus", []), *tool.TZ_EXPECTED_SKIPS])
    assert verdict["n_blocking_skips"] == 0 and verdict["ok"]
    other = ('<testcase classname="tests.test_readonly_open_413" name="x"><skipped message="something else"/>'
             '</testcase>')
    assert tool.judge_p1_junit(junit(other), [*listed.get("sauts_prevus", []),
                                              *tool.TZ_EXPECTED_SKIPS])["n_blocking_skips"] == 1
    allowed = [*listed.get("sauts_prevus", []), *tool.TZ_EXPECTED_SKIPS]
    assert tool.tz_skips_outside_their_nodes(verdict, allowed) == []
    for fifth_reason in (reason, "x" * 201 + reason):     # Codex r3, then r4: same file, same reason, past 200 chars
        fifth = (f'<testcase classname="tests.test_readonly_open_413" name="test_another_case">'
                 f'<skipped message="{fifth_reason}"/></testcase>')
        stray = tool.tz_skips_outside_their_nodes(tool.judge_p1_junit(junit(fifth), allowed), allowed)
        assert [s["test"] for s in stray] == ["tests.test_readonly_open_413::test_another_case"], fifth_reason[:20]
    for test in ("of_the_store_share_one_identity", "keep_the_reader_engine_exclusion"):
        assert f"def test_case_variants_{test}(" in source
