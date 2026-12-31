"""4.5.0, Lot 4: the jobs added to ``ci.yml``, the audit and the inventory of the locks (``tools/supply_chain_450.py``). Lot 10:
every job is played whole at every run. Static or with fake tools: no network. That PyPI knows no new advisory is said by the job
``dependencies`` itself, never here."""
import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path
import re
import stat
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")


def load(name):
    spec = importlib.util.spec_from_file_location(f"lot4_{name}", ROOT / f"tools/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


chain = load("supply_chain_450")


# ------------------------------------------------------------------------------------------------ ci.yml
def jobs() -> dict:
    text = CI.split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([a-z][a-z-]*):\n", text)
    return dict(zip(parts[1::2], parts[2::2]))


def test_the_jobs_are_read_by_their_key_and_deposit_nothing():
    found = jobs()
    assert list(found) == ["lint", "secrets-scan", "dependencies", "ui", "ui-browser", "formal"]
    for name, body in found.items():
        assert not re.search(r"(?m)^    (name|strategy|if|needs|continue-on-error):", body), name
        assert re.search(r"(?m)^    timeout-minutes: \d+$", body) and "    runs-on: ubuntu-24.04" in body, name
    code = "\n".join(line for line in CI.splitlines() if not line.lstrip().startswith("#"))
    for refused in ("artifact@", "actions/cache", "secrets.", "matrix", "continue-on-error", "write", "pull_request_target", "|| true"):
        assert refused not in code, refused
    assert "permissions:\n  contents: read\n" in code
    uses = re.findall(r"uses: (\S+)", code)
    assert len(uses) == 13 and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", use) for use in uses)


def test_the_lint_job_plays_the_security_rules_on_the_product():
    assert "      - run: ruff check v4/src --select S --output-format=github\n" in jobs()["lint"]
    config = (ROOT / "v4/pyproject.toml").read_text(encoding="utf-8")
    assert re.findall(r'(?m)^"(.+)" = \[(.+)\]$', config) == [("src/memory_os_v4/embed.py", '"S324"')]     # frozen to the byte
    for path in (ROOT / "v4/src").rglob("*.py"):            # no blanket exception, and each one of ours says why
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"# ruff: *noqa|# noqa(?!:)|per-file", text), path
        for codes, reason in re.findall(r"# noqa: ([A-Z0-9, ]*\bS\d{3}[A-Z0-9, ]*)(.*)", text):
            assert len(reason.strip(" -;")) >= 10, (path.name, codes)


def steps(job):
    return jobs()[job].split("\n    steps:\n", 1)[1].split("\n      - ")


def test_every_step_of_every_job_is_played_at_every_run():
    """Codex 4.5.0, Lot 8, rounds 3 and 4: a list of the files that matter to a long job always missed one. There is none left:
    no condition on a job nor on a step, no filter on a push, no step that reads the decision of another."""
    code = "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in CI.splitlines())
    assert not re.search(r"(?m)^\s*(?:- )?(if|needs):", code) and "outputs" not in code and "GITHUB_OUTPUT" not in code
    assert re.search(r"(?m)^on:\n  push:\n  pull_request:\n  workflow_dispatch:\n  schedule:\n", code)
    assert not re.search(r"(?m)^\s*(paths|paths-ignore|branches|branches-ignore):", code)
    assert not (ROOT / "tools/ci_changes.py").exists()
    assert len(steps("ui-browser")) == 6 and len(steps("formal")) == 8           # a step taken away is seen too


def test_the_models_are_compared_with_the_code_at_every_run_and_a_tree_without_them_fails():
    step = steps("formal")[2]
    assert step.startswith("name: Models and code still match\n") and " if:" not in step
    assert 'test -f formal/model.json || {' in step and "exit 1" in step and 'test "$rc" = 3 || test "$rc" = 0' in step


def test_what_each_job_must_keep():
    found = {name: "\n".join(steps(name)) for name in jobs()}
    assert "run: python tools/supply_chain_450.py audit\n" in found["dependencies"] + "\n"
    assert 'run: python tools/supply_chain_450.py sbom --output "$RUNNER_TEMP/sbom"' in found["dependencies"]
    assert "pip install --no-deps -r tools/audit-requirements.txt" in found["dependencies"]
    assert re.findall(r'(?m)^    - cron: "(.+)"$', CI.split("\njobs:\n")[0]) == ["23 5 * * 1"]
    assert "playwright install --with-deps chromium firefox webkit" in found["ui-browser"]
    assert 'PYTHON="${RUNNER_TEMP}/lexical/bin/python" node ui/browser/playwright.mjs\n' in found["ui-browser"]
    runner = (ROOT / "ui/browser/playwright.mjs").read_text(encoding="ascii") if (ROOT / "ui").exists() else '["chromium", "firefox", "webkit"]'
    assert 'process.argv.length > 2 ? process.argv.slice(2) : ["chromium", "firefox", "webkit"]' in runner
    assert '"${RUNNER_TEMP}/lexical/bin/python" formal/conformance/run.py --traces 100000' in found["formal"]
    assert all("persist-credentials: false" in found[name] for name in ("dependencies", "ui", "ui-browser", "formal"))
    pins = (ROOT / "tools/audit-requirements.txt").read_text(encoding="utf-8")
    assert {"pip-audit==2.10.1", "cyclonedx-bom==9.0.2"} <= set(pins.split()) and all(
        re.fullmatch(r"[A-Za-z0-9_.-]+==[\w.]+", line) for line in pins.splitlines() if not line.startswith("#"))


# ------------------------------------------------------------------------------------------------ the audit
TODAY = date(2027, 1, 15)


def answer(lock, **vulnerable):
    return {"dependencies": [{"name": name, "version": version, "vulns": vulnerable.get(name.replace("-", "_"), [])}
                             for name, version in chain.pins(lock).items()]}


def advisory(name, *aliases, fixed=("9.9",)):
    return {"id": name, "aliases": list(aliases), "fix_versions": list(fixed), "description": "x"}


def exceptions(tmp_path, **changed):
    entry = {"package": "Anyio", "version": "4.16.0", "advisories": ["CVE-2027-1"], "verdict": "not-reached",
             "reason": "A synthetic reason, long enough to be one.", "decided": "2026-12-17", "expires": "2027-03-31", **changed}
    path = tmp_path / "exceptions.json"
    path.write_text(json.dumps({"format": chain.FORMAT, "exceptions": [entry]}))
    return chain.load_exceptions(path)


def test_an_advisory_named_twice_lasts_as_long_as_its_longest_exception(tmp_path):
    lock = next(lock for lock in chain.locks() if "ubuntu2404-x86_64" in lock.name)
    known = exceptions(tmp_path)
    known[("anyio", "4.16.0", "GHSA-x")] = date(2027, 6, 1)
    found = answer(lock, anyio=[advisory("GHSA-x", "CVE-2027-1")])
    assert chain.judge(lock, found, known, date(2027, 5, 1))[0] == []


def test_there_are_seven_locks_of_exact_pins():
    assert len(chain.locks()) == 7 and {len(chain.pins(lock)) for lock in chain.locks()} == {36, 37, 65}


def test_an_advisory_is_accepted_only_for_its_package_its_version_and_until_its_date(tmp_path):
    lock = next(lock for lock in chain.locks() if "ubuntu2404-x86_64" in lock.name)
    known = exceptions(tmp_path)
    found = answer(lock, anyio=[advisory("GHSA-x", "CVE-2027-1")])
    assert chain.judge(lock, answer(lock), known, TODAY) == ([], set())
    assert chain.judge(lock, found, known, TODAY) == ([], set(known))
    assert chain.judge(lock, found, known, date(2027, 3, 31))[0] == []
    [late] = chain.judge(lock, found, known, date(2027, 4, 1))[0]
    assert "ended on 2027-03-31" in late
    for other in ({}, exceptions(tmp_path, version="4.15.0"), exceptions(tmp_path, package="h11"),
                  exceptions(tmp_path, advisories=["CVE-2027-2"])):
        [problem] = chain.judge(lock, found, other, TODAY)[0]
        assert "anyio 4.16.0" in problem and "CVE-2027-1" in problem
    two = answer(lock, anyio=[advisory("CVE-2027-1"), advisory("CVE-2027-9", fixed=())])
    [problem] = chain.judge(lock, two, known, TODAY)[0]
    assert "CVE-2027-9" in problem and "no version" in problem


def test_an_answer_that_is_not_the_lock_is_refused(tmp_path):
    lock = chain.locks()[0]
    missing, other, skipped = answer(lock), answer(lock), answer(lock)
    missing["dependencies"].pop()
    other["dependencies"][0]["version"] = "0"
    skipped["dependencies"][0] = {"name": skipped["dependencies"][0]["name"], "skip_reason": "not found on PyPI"}
    for broken in (missing, other, skipped, {"dependencies": []}):
        assert chain.judge(lock, broken, {}, TODAY)[0]


@pytest.mark.parametrize("changed", [{"reason": "because"}, {"verdict": "ignored"}, {"advisories": []}, {"expires": "2027-12-31"},
                                     {"expires": "2026-12-17"}, {"advisories": ["A", "A"]}, {"extra": 1}])
def test_an_exception_needs_a_verdict_a_reason_and_a_near_end(tmp_path, changed):
    with pytest.raises(chain.Refused):
        exceptions(tmp_path, **changed)


def test_the_written_exceptions_are_those_of_the_semantic_lock_only():
    written = chain.load_exceptions()
    semantic = chain.pins(ROOT / json.loads(chain.EXCEPTIONS.read_text(encoding="utf-8"))["lock"])
    lexical = {name for lock in chain.locks() if "lexical" in lock.name for name in chain.pins(lock)}
    for package, version, _ in written:                  # a new version of the lock leaves no exception behind
        assert semantic[package] == version and package not in lexical, package


def tool(tmp_path, name, code):
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{code}")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


FAKE_AUDIT = '''
import json, re, sys
lock = sys.argv[sys.argv.index("-r") + 1]
assert {"--no-deps", "--disable-pip"} <= set(sys.argv)
pins = re.findall(r"(?m)^([\\w.-]+)==(\\S+)$", open(lock).read())
print(json.dumps({"dependencies": [{"name": n, "version": v, "vulns": VULNS if n == "h11" else []} for n, v in pins]}))
sys.exit(bool(VULNS))
'''
FAKE_BOM = '''
import json, re, sys
pins = re.findall(r"(?m)^([\\w.-]+)==(\\S+)$", open(sys.argv[-1]).read())
bom = {"bomFormat": "CycloneDX", "specVersion": "1.6", "components": [
    {"name": n, "version": v, "purl": f"pkg:pypi/{n}@{v}"} for n, v in pins]}
CHANGE
json.dump(bom, open(sys.argv[sys.argv.index("-o") + 1], "w"))
'''
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake tools are scripts with a shebang")


@posix_only
def test_the_command_fails_on_a_vulnerable_dependency_and_on_a_tool_without_an_answer(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(chain, "EXCEPTIONS", tmp_path / "none.json")
    monkeypatch.setattr(chain, "load_exceptions", lambda: {("gone", "1", "CVE-1"): date.max - timedelta(1)})
    assert chain.main(["audit", "--pip-audit", tool(tmp_path, "good", "VULNS = []" + FAKE_AUDIT)]) == 0
    assert "the exception can go: gone 1 CVE-1" in capsys.readouterr().out
    vulnerable = "VULNS = [{'id': 'CVE-2027-7', 'aliases': [], 'fix_versions': ['1']}]" + FAKE_AUDIT
    assert chain.main(["audit", "--pip-audit", tool(tmp_path, "bad", vulnerable)]) == 1
    assert capsys.readouterr().err.count("h11 0.16.0: ['CVE-2027-7'] (fixed in ['1'])") == 7
    for silent in ("import sys; sys.exit(0)", "import sys; print('network error'); sys.exit(3)"):
        assert chain.main(["audit", "--pip-audit", tool(tmp_path, "silent", silent)]) == 1
        assert "gave no answer" in capsys.readouterr().err


@posix_only
@pytest.mark.parametrize("change, accepted", [
    ("", True), ("bom['components'].pop()", False), ("bom['components'].append(bom['components'][0])", False),
    ("bom['components'][0]['version'] = '0'", False), ("bom['components'][0]['purl'] = 'pkg:npm/x@1'", False),
    ("bom['components'].append({'name': 'evil', 'version': '1', 'purl': 'pkg:pypi/evil@1'})", False),
    ("bom['bomFormat'] = 'SPDX'", False), ("sys.exit(4)", False)])
def test_the_inventory_is_exactly_the_lock(tmp_path, change, accepted):
    fake = tool(tmp_path, "cyclonedx", FAKE_BOM.replace("CHANGE", change))
    assert chain.main(["sbom", "--cyclonedx", fake, "--output", str(tmp_path / "out")]) == (0 if accepted else 1)
    if accepted:
        assert len(list((tmp_path / "out").iterdir())) == 7
