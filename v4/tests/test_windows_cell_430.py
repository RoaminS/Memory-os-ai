"""4.3.0, W7: portable tests of the Windows cell tooling (``tools/qualify413/windows_cell.py`` and its helpers), as
``test_qualify_tooling_410.py`` tests the Linux one. They run on every system: the gates themselves need the
``windows-2025`` runner, but the refusal of a qualifying report, the P1 list and marker inventory, the firewall log
reader, the store digest, the uninstall judgement and the workflow's frozen form are decided here."""
import ast
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sqlite3
import types
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools/qualify413"
LIST = TOOLS / "p1_deselection_windows-x86_64-py311.json"
WORKFLOW = ROOT / ".github/workflows/windows-cell.yml"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"w7_test_{name}", TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wc = _load("windows_cell")
SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "fedcba9876543210fedcba9876543210fedcba98"
REPO = "RoaminS/Memory-os-ai"
# B-4 r1: the authorized repository's numeric identity, read by `gh api repos/RoaminS/Memory-os-ai` on 2026-12-03
# (written here as literals: the tests do not take them from the tool they judge)
REPO_ID, OWNER_ID = "952458446", "197639244"
REPO_URL = "https://github.com/RoaminS/Memory-os-ai.git"
QUALIFYING = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/qualify/4.5.0",
              "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": SHA, "GITHUB_REPOSITORY": REPO, "GITHUB_RUN_ID": "7",
              "GITHUB_REPOSITORY_ID": REPO_ID, "GITHUB_REPOSITORY_OWNER_ID": OWNER_ID}
DEV_WORKFLOW = ROOT / ".github/workflows/windows-dev.yml"
ARGV = ["--cell", wc.CELL, "--dist", "dist", "--cpython", "3.11.18", "--gates", "P3"]


# ---------------------------------------------------------------- trial / qualifying (B-4 option (b))
def test_a_trial_is_always_allowed_and_says_so():
    assert wc.qualifying_refusal("trial", {}) is None
    assert wc.qualifying_refusal("trial", {**QUALIFYING, "GITHUB_EVENT_NAME": "workflow_dispatch"}) is None
    assert wc.report_header("trial") == {"mode": "trial", "qualifying": False, "trial": True}
    assert wc.report_header("qualifying") == {"mode": "qualifying", "qualifying": True, "trial": False}


REFUSED_ENVIRONMENTS = [
    # event
    *[{"GITHUB_EVENT_NAME": e} for e in ("workflow_dispatch", "pull_request", "pull_request_target", "schedule",
                                         "workflow_run", "repository_dispatch", "create", "", None)],
    # ref
    *[{"GITHUB_REF": r} for r in ("refs/heads/feature/4.5.0", "refs/heads/main", "refs/tags/qualify/4.5.0",
                                  "refs/heads/qualify/4.5.0-x", "refs/heads/Qualify/4.5.0", "refs/heads/qualify/4.4.1",
                                  "refs/heads/essai/4.5.0-r1", "refs/heads/essai/4.5.0-r2",
                                  "refs/pull/1/merge", "qualify/4.5.0", "", None)],
    # re-run
    *[{"GITHUB_RUN_ATTEMPT": a} for a in ("2", "3", "0", "01", "", None)],
    # commit
    *[{"GITHUB_SHA": s} for s in (SHA[:7], SHA.upper(), SHA + "0", "", None)],
    {"GITHUB_ACTIONS": None}, {"GITHUB_ACTIONS": "false"}, {"GITHUB_REPOSITORY": None},
    # B-4 r1: a fork (another name, another repository id or owner id, even under the same name) or a missing identity
    *[{"GITHUB_REPOSITORY": r} for r in ("evil/Memory-os-ai", "RoaminS/Memory-os-ai-fork", "roamins/memory-os-ai", "")],
    *[{"GITHUB_REPOSITORY_ID": i} for i in ("1", "952458447", " 952458446", "", None)],
    *[{"GITHUB_REPOSITORY_OWNER_ID": i} for i in ("2", "197639245", "", None)],
    # the former path (workflow_dispatch + explicit input) is gone: refused
    {"GITHUB_EVENT_NAME": "workflow_dispatch", "MEMORY_OS_W7_QUALIFYING_INPUT": "true"},
]


def _env(change):
    env = {**QUALIFYING, **change}
    return {k: v for k, v in env.items() if v is not None}


def test_b4_a_qualifying_run_is_a_push_of_qualify_431_at_its_first_attempt_only():
    assert wc.qualifying_refusal("qualifying", QUALIFYING) is None
    assert wc.QUALIFY_REF == "refs/heads/qualify/4.5.0" and wc.FEATURE_BRANCH == "feature/4.5.0"
    assert not hasattr(wc, "QUALIFYING_INPUT")                 # the dispatch path is removed, not kept aside


@pytest.mark.parametrize("change", REFUSED_ENVIRONMENTS, ids=lambda c: json.dumps(c))
def test_b4_every_other_event_ref_attempt_or_commit_is_refused(change):
    assert wc.qualifying_refusal("qualifying", _env(change))
    assert wc.qualifying_refusal("trial", _env(change)) is None


class Sentinel:
    def __init__(self, *args, **kwargs):
        raise AssertionError("Run reached: the refusal must come before any action")


ACTIONS = []        # every git or API action a sentinel saw (the tool may catch the sentinel's exception: counted here)


def _never(*args, **kwargs):
    ACTIONS.append(args)
    raise AssertionError("an action (git, API) was taken before the refusal")


class NeverApi:
    get_json = get_bytes = staticmethod(_never)


@pytest.mark.parametrize("change", REFUSED_ENVIRONMENTS, ids=lambda c: json.dumps(c))
def test_the_tool_refuses_a_qualifying_run_before_doing_anything(tmp_path, capsys, monkeypatch, change):
    """Refused from the environment alone: no Run, no output, no git, no API, on any system."""
    output = tmp_path / "report"
    monkeypatch.setattr(wc, "Run", Sentinel)
    monkeypatch.setattr(wc, "on_windows", lambda: True)
    environ = {**_env(change), wc.TOKEN_VARIABLE: "tok-sentinel"}
    ACTIONS.clear()
    rc = wc.main([*ARGV, "--output", str(output), "--mode", "qualifying"], environ=environ, git=_never,
                 api=NeverApi())
    assert ACTIONS == [] and rc == 2 and not output.exists()
    err = capsys.readouterr().err
    refusal = json.loads(err)
    assert refusal["ok"] is False and refusal["mode"] == "qualifying" and refusal["refused"]
    assert wc.TOKEN_VARIABLE not in environ and "tok-sentinel" not in err     # removed at once, never printed


class Git:
    """A simulated git: HEAD, the explicit fetch of feature/4.5.0 and its head."""

    def __init__(self, head=SHA, feature=SHA, fetch_rc=0):
        self.head, self.feature, self.fetch_rc, self.calls = head, feature, fetch_rc, []

    def __call__(self, *argv):
        self.calls.append(argv)
        out = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[:1] == ("fetch",):
            out.returncode = self.fetch_rc
        elif argv[:3] == ("rev-parse", "--verify", "HEAD^{commit}"):
            out.stdout, out.returncode = (self.head or "") + "\n", 0 if self.head else 128
        elif argv[:2] == ("rev-parse", "--verify") and argv[2].startswith(wc.FEATURE_FETCHED):
            out.stdout, out.returncode = (self.feature or "") + "\n", 0 if self.feature else 128
        else:
            raise AssertionError(argv)
        return out


def test_b4_the_feature_head_is_fetched_explicitly_and_compared_by_equality():
    git = Git()
    got = wc.git_candidate(git)
    assert got["head"] == got["feature_head"] == SHA
    fetch = next(c for c in git.calls if c[0] == "fetch")
    # B-4 r1: from the URL of the authorized repository, never origin (a fork's checkout points at the fork)
    assert REPO_URL in fetch and "origin" not in fetch and f"+refs/heads/feature/4.5.0:{wc.FEATURE_FETCHED}" in fetch
    assert wc.candidate_problems(QUALIFYING, SHA, SHA) == []


@pytest.mark.parametrize("git, expected", [
    (Git(head=OTHER_SHA), "is not GITHUB_SHA"),
    (Git(feature=OTHER_SHA), "is not the head of feature/4.5.0"),         # an older commit of the branch: refused
    (Git(fetch_rc=128), "head of feature/4.5.0 unreadable"),
    (Git(head=None), "HEAD of the checkout unreadable"),
    (Git(feature=None), "head of feature/4.5.0 unreadable"),
])
def test_b4_a_commit_that_is_not_the_head_of_feature_is_refused_before_any_gate(tmp_path, capsys, monkeypatch, git,
                                                                                 expected):
    output = tmp_path / "report"
    monkeypatch.setattr(wc, "Run", Sentinel)
    monkeypatch.setattr(wc, "on_windows", lambda: True)
    rc = wc.main([*ARGV, "--output", str(output), "--mode", "qualifying"],
                 environ={**QUALIFYING, wc.TOKEN_VARIABLE: "t"}, git=git, api=NeverApi())
    assert rc == 2 and not output.exists()
    assert expected in json.loads(capsys.readouterr().err)["refused"]


# ---------------------------------------------------------------- B-6: windows-dev on the same commit (API simulated)
MODULES = {"W4": "test_service_windows_430.py", "W5": "test_clients_windows_430.py",
           "W6": "test_bootstrap_windows_430.py"}
W_NODES = {"W4": "test_windows_req5_a", "W5": "test_windows_claude_b", "W6": "test_windows_install_c"}


def _listed(extra=()):
    deselect = [{"noeud": f"tests/{MODULES[k]}::{name}", "categorie": "w"} for k, name in W_NODES.items()]
    deselect += [{"noeud": "tests/test_other.py::test_x", "categorie": "g"}, *extra]
    return {"par_cellule": {wc.CELL: {"deselect": deselect}},
            "comptes": {"deselect_cellule_par_categorie": {"w": sum(e["categorie"] == "w" for e in deselect)}}}


def _tests_root(base):
    root = base / "tests"
    root.mkdir(parents=True, exist_ok=True)
    for key, module in MODULES.items():
        (root / module).write_text(f"def {W_NODES[key]}():\n    pass\n\n\ndef test_decision_{key.lower()}():\n    pass\n\n\n"
                                   "def test_posix_only_there():\n    pass\n\n\ndef helper():\n    pass\n",
                                   encoding="utf-8")
    return root


def _junit(module, cases):
    body = "".join(f'<testcase classname="v4.tests.{module[:-3]}" name="{name}" time="0.1">{inner}</testcase>'
                   for name, inner in cases)
    return (f'<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">{body}</testsuite>'
            "</testsuites>").encode()


def _verdict(n, skips="none accepted", **change):
    return json.dumps({"format": "memory-os-w1-winfs-v2", "verdict": "ok", "pytest_rc": 0, "expected": n, "cases": n,
                       "passed": n, "declared_skips": [], "missing": [], "unexpected": [], "problems": [],
                       "skips": skips, **change}).encode()


def _zip(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def T(minute):
    """An instant of the API, ``minute`` minutes after 2026-12-02T10:00:00Z."""
    return f"2026-12-02T{10 + minute // 60:02d}:{minute % 60:02d}:00Z"


class DevApi:
    """A simulated GitHub API: windows-dev.yml runs of SHA, EVERY attempt of each (``/attempts/{n}`` and its jobs), the
    artifacts of a run; by default ONE green run 41 (attempt 1, 10:00 to 11:00, its windows-dev job 10:01 to 10:59,
    artifacts made at 10:30 and 10:50), to be degraded. It also answers the former ``jobs?filter=latest`` call (the
    jobs of the run's latest attempt), so that the same scenario can be played against an older tool."""

    def __init__(self, sha=SHA, *, runs=None, cases=None, verdicts=None, digest=True, drop=(), job_conclusion="success",
                 step_conclusion=None, total=None, members_drop=(), error=None, repo=REPO, artifacts_run=41,
                 artifact_minutes=(30, 50), after_downloads=None):
        self.calls, self.downloads = [], 0
        self.error, self.repo, self.sha, self.after_downloads = error, repo, sha, after_downloads
        self.job_conclusion, self.step_conclusion = job_conclusion, step_conclusion or {}
        cases = cases or {k: [(W_NODES[k], ""), (f"test_decision_{k.lower()}", "")] for k in MODULES}
        verdicts = verdicts or {k: _verdict(2) for k in MODULES}
        files = {"windows-dev-w1": {"service.xml": _junit(MODULES["W4"], cases["W4"]),
                                    "service-report.json": verdicts["W4"],
                                    "clients.xml": _junit(MODULES["W5"], cases["W5"]),
                                    "clients-report.json": verdicts["W5"]},
                 "windows-dev-w6": {"w6.xml": _junit(MODULES["W6"], cases["W6"]), "w6-report.json": verdicts["W6"]}}
        for name in members_drop:
            for members in files.values():
                members.pop(name, None)
        self.blobs = {100: _zip(files["windows-dev-w1"]), 101: _zip(files["windows-dev-w6"])}
        self.attempts = runs if runs is not None else [self.run(41, sha)]
        self.total = total
        self.artifacts = [{"id": aid, "name": name, "size_in_bytes": len(self.blobs[aid]), "expired": False,
                           "created_at": T(minute), "updated_at": T(minute),
                           "digest": ("sha256:" + hashlib.sha256(self.blobs[aid]).hexdigest()) if digest is True
                           else digest,
                           "workflow_run": {"id": artifacts_run, "head_sha": sha, "head_branch": "feature/4.5.0",
                                            "repository_id": int(REPO_ID), "head_repository_id": int(REPO_ID)}}
                          for (aid, name), minute in zip(((100, "windows-dev-w1"), (101, "windows-dev-w6")),
                                                         artifact_minutes) if name not in drop]

    @staticmethod
    def run(run_id, sha, status="completed", conclusion="success", event="push", branch="feature/4.5.0",
            path=".github/workflows/windows-dev.yml", attempt=1, start=0, end=60, repository_id=int(REPO_ID)):
        """ONE attempt of a run (a run is the list of its attempts; the listing shows its latest)."""
        return {"id": run_id, "head_sha": sha, "status": status, "conclusion": conclusion, "event": event,
                "head_branch": branch, "path": path, "run_attempt": attempt, "run_number": 5,
                "created_at": T(start), "run_started_at": T(start), "updated_at": T(end),
                "repository": {"id": repository_id}, "head_repository": {"id": repository_id}}

    def _latest(self):
        latest = {}
        for a in self.attempts:
            if a["id"] not in latest or a["run_attempt"] > latest[a["id"]]["run_attempt"]:
                latest[a["id"]] = a
        return latest

    def _jobs(self, run_id, n):
        a = next(x for x in self.attempts if x["id"] == run_id and x["run_attempt"] == n)
        start, end = (int(a[k][11:13]) * 60 + int(a[k][14:16]) - 600 if a[k] else 0
                      for k in ("run_started_at", "updated_at"))
        steps = [{"name": "Lexical environment", "conclusion": "success", "number": 3}]
        steps += [{"name": f"{wc.DEV_STEPS[k]['step']} (every Windows case passes; exact inventory, no skip)",
                   "conclusion": self.step_conclusion.get(k, "success"), "number": 12 + i}
                  for i, k in enumerate(MODULES)]
        conclusion = self.job_conclusion if a["conclusion"] == "success" else a["conclusion"]
        return [{"id": 9, "name": "w3-build", "conclusion": "success", "status": "completed", "head_sha": a["head_sha"],
                 "run_id": run_id, "run_attempt": n, "started_at": T(start), "completed_at": T(start + 1), "steps": []},
                {"id": 1000 * run_id + n, "name": "windows-dev", "conclusion": conclusion, "status": a["status"],
                 "head_sha": a["head_sha"], "run_id": run_id, "run_attempt": n, "started_at": T(start + 1),
                 "completed_at": T(end - 1), "steps": steps}]

    def get_json(self, path):
        self.calls.append(path)
        if self.error:
            raise self.error
        prefix = f"/repos/{self.repo}/actions/"
        assert path.startswith(prefix), path
        rest = path[len(prefix):]
        if rest == f"workflows/windows-dev.yml/runs?head_sha={self.sha}&per_page=100":
            runs = [json.loads(json.dumps(r)) for r in sorted(self._latest().values(), key=lambda r: -r["id"])]
            return {"total_count": self.total if self.total is not None else len(runs), "workflow_runs": runs}
        m = re.fullmatch(r"runs/(\d+)/attempts/(\d+)", rest)
        if m:
            return json.loads(json.dumps(next(a for a in self.attempts if a["id"] == int(m.group(1))
                                              and a["run_attempt"] == int(m.group(2)))))
        m = re.fullmatch(r"runs/(\d+)/attempts/(\d+)/jobs\?per_page=100", rest)
        if m:
            jobs = self._jobs(int(m.group(1)), int(m.group(2)))
            return {"total_count": len(jobs), "jobs": jobs}
        m = re.fullmatch(r"runs/(\d+)/jobs\?filter=latest&per_page=100", rest)
        if m:
            jobs = self._jobs(int(m.group(1)), self._latest()[int(m.group(1))]["run_attempt"])
            return {"total_count": len(jobs), "jobs": jobs}
        m = re.fullmatch(r"runs/(\d+)/artifacts\?per_page=100", rest)
        if m:
            mine = [json.loads(json.dumps(a)) for a in self.artifacts if a["workflow_run"]["id"] == int(m.group(1))]
            return {"total_count": len(mine), "artifacts": mine}
        raise AssertionError(path)

    def get_bytes(self, path):
        self.calls.append(path)
        aid = int(re.fullmatch(rf"/repos/{self.repo}/actions/artifacts/(\d+)/zip", path).group(1))
        self.downloads += 1
        if self.after_downloads and self.downloads == 2:      # between the first reading and the verdict
            self.after_downloads(self)
        return self.blobs[aid]


def _evidence(tmp_path, api, listed=None):
    return wc.windows_dev_evidence(api, REPO, SHA, listed or _listed(), _tests_root(tmp_path))


def test_b6_a_green_windows_dev_of_the_same_commit_is_recorded_node_by_node(tmp_path):
    record, files, problems = _evidence(tmp_path, DevApi())
    assert problems == [] and record["verdict"] == "ok"
    assert record["run"]["id"] == 41 and record["run"]["conclusion"] == "success" and record["run"]["run_attempt"] == 1
    assert record["job"]["id"] == 41001 and record["retained_attempt"] == "41/1"
    assert set(record["steps"]) == {"W4", "W5", "W6"}
    for key in MODULES:
        step = record["steps"][key]
        assert step["conclusion"] == "success" and step["skips"] == "none accepted" and step["inventory"] == 2
        assert sorted(step["cases"]) == sorted([f"{W_NODES[key]}: passed", f"test_decision_{key.lower()}: passed"])
    assert all(a["digest_verified"] is True for a in record["artifacts"].values())
    assert record["w_nodes"]["expected"] == record["w_nodes"]["listed"] == record["w_nodes"]["passed"] == 3
    assert {r["step"] for r in record["w_nodes"]["nodes"]} == {"W4", "W5", "W6"}
    assert sorted(files) == ["W4-service-report.json", "W4-service.xml", "W5-clients-report.json", "W5-clients.xml",
                             "W6-w6-report.json", "W6-w6.xml"]
    assert record["read_again"] == {"identical": True, "changed": []}


@pytest.mark.parametrize("runs, expected", [
    ([], "no windows-dev.yml run for"),                                                              # absent
    ([DevApi.run(41, SHA, status="in_progress", conclusion=None)], "not completed"),                 # in progress
    ([DevApi.run(41, SHA, status="queued", conclusion=None)], "not completed"),
    ([DevApi.run(41, SHA, conclusion="cancelled")], "concluded 'cancelled'"),                        # cancelled
    ([DevApi.run(41, SHA, conclusion="failure")], "concluded 'failure'"),                            # failed
    ([DevApi.run(41, SHA, conclusion="timed_out")], "concluded 'timed_out'"),
    ([DevApi.run(41, SHA, conclusion="skipped")], "concluded 'skipped'"),
    ([DevApi.run(41, OTHER_SHA)], "only other commits"),                                             # other SHA
    ([DevApi.run(41, SHA, path=".github/workflows/windows-cell.yml")], "no windows-dev.yml run"),    # other workflow
    ([DevApi.run(40, SHA), DevApi.run(41, SHA, conclusion="failure", start=100, end=160)],
     "concluded 'failure'"),                                                                       # latest fails
    ([DevApi.run(41, SHA), DevApi.run(42, SHA, status="in_progress", conclusion=None, start=100, end=110)],
     "not completed"),
    ([DevApi.run(41, SHA, event="workflow_dispatch")], "not a push of feature/4.5.0"),
    ([DevApi.run(41, SHA, branch="qualify/4.5.0")], "not a push of feature/4.5.0"),
], ids=["absent", "in_progress", "queued", "cancelled", "failure", "timed_out", "skipped", "other_sha",
        "other_workflow", "latest_failure", "latest_in_progress", "dispatch", "other_branch"])
def test_b6_every_state_but_a_completed_success_of_the_same_commit_is_refused(tmp_path, runs, expected):
    record, files, problems = _evidence(tmp_path, DevApi(runs=runs))
    assert record["verdict"] == "refused" and any(expected in p for p in problems), problems
    assert files == {}


# B-6 r1 (Codex r1): the chronology of EVERY attempt of EVERY run of the commit, the evidence bound to the attempt
# retained, and the whole state read again just before the verdict. Each scenario below was ACCEPTED by c7cc899.
def _later_failed_rerun(api):
    api.attempts.append(DevApi.run(41, SHA, conclusion="failure", attempt=2, start=200, end=230))


def _later_rerun_in_progress(api):
    api.attempts.append(DevApi.run(41, SHA, status="in_progress", conclusion=None, attempt=2, start=200, end=201))


def _artifact_replaced(api):
    api.artifacts[0] = {**api.artifacts[0], "id": 102}
    api.blobs[102] = api.blobs[100]


@pytest.mark.parametrize("api, expected", [
    # an OLDER run (lower id) re-run after the success of a newer one, and failed: the highest id hid it
    (lambda: DevApi(runs=[DevApi.run(41, SHA, attempt=1, start=0, end=60),
                          DevApi.run(41, SHA, conclusion="failure", attempt=2, start=200, end=260),
                          DevApi.run(42, SHA, start=100, end=160)], artifacts_run=42, artifact_minutes=(130, 150)),
     "the latest attempt 41/2 is 'completed', concluded 'failure'"),
    # the same older run re-run and still in progress
    (lambda: DevApi(runs=[DevApi.run(41, SHA, attempt=1, start=0, end=60),
                          DevApi.run(41, SHA, status="in_progress", conclusion=None, attempt=2, start=200, end=201),
                          DevApi.run(42, SHA, start=100, end=160)], artifacts_run=42, artifact_minutes=(130, 150)),
     "attempt(s) not completed: [('41/2', 'in_progress')]"),
    # an older run, still running, that fails AFTER the start of the newer success (overlap)
    (lambda: DevApi(runs=[DevApi.run(41, SHA, conclusion="failure", start=0, end=150),
                          DevApi.run(42, SHA, start=100, end=160)], artifacts_run=42, artifact_minutes=(130, 150)),
     "not successful that end at or after the start of 42/1"),
    # a failed re-run between the first reading and the verdict
    (lambda: DevApi(after_downloads=_later_failed_rerun), "changed between the first reading and the verdict"),
    # a re-run started between the first reading and the verdict
    (lambda: DevApi(after_downloads=_later_rerun_in_progress), "changed between the first reading and the verdict"),
    # an artifact replaced between the first reading and the verdict
    (lambda: DevApi(after_downloads=_artifact_replaced), "changed between the first reading and the verdict"),
    # the artifacts of ANOTHER attempt of the retained run (made during the failed attempt 1)
    (lambda: DevApi(runs=[DevApi.run(41, SHA, conclusion="failure", attempt=1, start=0, end=60),
                          DevApi.run(41, SHA, attempt=2, start=100, end=160)], artifact_minutes=(30, 130)),
     "artifact windows-dev-w1: created 2026-12-02T10:30:00Z, outside the job windows-dev of attempt 41/2"),
    # two attempts that start at the same second: no single latest attempt
    (lambda: DevApi(runs=[DevApi.run(41, SHA, conclusion="failure", start=0, end=60),
                          DevApi.run(42, SHA, start=0, end=60)], artifacts_run=42), "no single latest attempt in time"),
    # an unreadable date never orders an attempt
    (lambda: DevApi(runs=[{**DevApi.run(41, SHA), "run_started_at": None}]), "attempt dates"),
    # a run of another repository (a fork's run)
    (lambda: DevApi(runs=[DevApi.run(41, SHA, repository_id=1)]), "not 952458446"),
    # no digest given by GitHub: refused, closed by default (Codex r1, point 3)
    (lambda: DevApi(digest=None), "no digest given by GitHub"),
], ids=["older_run_rerun_failed_after_newer_success", "older_run_rerun_in_progress", "overlapping_failure",
        "failed_rerun_between_reading_and_verdict", "rerun_started_between_reading_and_verdict",
        "artifact_replaced_between_reading_and_verdict", "artifacts_of_another_attempt", "tie", "unreadable_date",
        "fork_run", "missing_digest"])
def test_b6_r1_the_chronology_of_every_attempt_decides_and_is_read_again_before_the_verdict(tmp_path, api, expected):
    record, files, problems = _evidence(tmp_path, api())
    assert record["verdict"] == "refused" and any(expected in p for p in problems), problems


def test_b6_r1_an_older_run_re_run_with_success_after_a_newer_one_is_the_one_retained(tmp_path):
    api = DevApi(runs=[DevApi.run(41, SHA, conclusion="failure", attempt=1, start=0, end=60),
                       DevApi.run(41, SHA, attempt=2, start=200, end=260),
                       DevApi.run(42, SHA, start=100, end=160)], artifacts_run=41, artifact_minutes=(230, 250))
    record, files, problems = _evidence(tmp_path, api)
    assert problems == [] and record["retained_attempt"] == "41/2" and record["run"]["run_attempt"] == 2
    assert record["job"] == {"id": 41002, "run_id": 41, "run_attempt": 2, "status": "completed",
                             "conclusion": "success", "head_sha": SHA, "started_at": T(201), "completed_at": T(259)}
    assert {a["inside_job_of_attempt"] for a in record["artifacts"].values()} == {"41/2"}
    assert sorted(record["attempts_seen"]) == ["41/1", "41/2", "42/1"]
    # the jobs of exactly that attempt, never filter=latest
    assert any(c.endswith("/runs/41/attempts/2/jobs?per_page=100") for c in api.calls)
    assert not any("filter=latest" in c for c in api.calls)


@pytest.mark.parametrize("api, expected", [
    (lambda: DevApi(job_conclusion="failure"), "job windows-dev of run 41"),
    (lambda: DevApi(step_conclusion={"W4": "skipped"}), "step W4"),
    (lambda: DevApi(drop=("windows-dev-w6",)), "artifact windows-dev-w6: 0"),
    (lambda: DevApi(digest="sha256:" + "0" * 64), "is not its digest"),
    (lambda: DevApi(members_drop=("service.xml",)), "service.xml"),
    (lambda: DevApi(verdicts={"W4": _verdict(2, skips="declared"), "W5": _verdict(2), "W6": _verdict(2)}),
     "--no-skip required"),
    (lambda: DevApi(verdicts={"W4": _verdict(2), "W5": _verdict(2, verdict="refused"), "W6": _verdict(2)}),
     "W5: verdict not ok"),
    (lambda: DevApi(cases={"W4": [(W_NODES["W4"], ""), ("test_decision_w4", "")], "W5": [(W_NODES["W5"], "")],
                           "W6": [(W_NODES["W6"], ""), ("test_decision_w6", "")]}), "W5: cases are not the inventory"),
    (lambda: DevApi(cases={"W4": [(W_NODES["W4"], '<skipped message="declared: x"/>'), ("test_decision_w4", "")],
                           "W5": [(W_NODES["W5"], ""), ("test_decision_w5", "")],
                           "W6": [(W_NODES["W6"], ""), ("test_decision_w6", "")]}), "test_windows_req5_a: skipped"),
    (lambda: DevApi(cases={"W4": [(W_NODES["W4"], ""), ("test_decision_w4", "")],
                           "W5": [(W_NODES["W5"], ""), ("test_decision_w5", "")],
                           "W6": [(W_NODES["W6"], '<failure message="x"/>'), ("test_decision_w6", "")]}),
     "tests/test_bootstrap_windows_430.py::test_windows_install_c: failure in step W6"),
    (lambda: DevApi(total=101), "not every run judged"),
    (lambda: DevApi(error=OSError("HTTP Error 403: Forbidden")), "OSError: HTTP Error 403"),
], ids=["job_failed", "step_skipped", "artifact_missing", "digest_mismatch", "member_missing", "w4_skips_accepted",
        "verdict_refused", "inventory_short", "w_node_skipped", "w_node_failed", "paginated", "api_error"])
def test_b6_the_steps_artifacts_and_w_nodes_are_judged_closed_by_default(tmp_path, api, expected):
    record, files, problems = _evidence(tmp_path, api())
    assert record["verdict"] == "refused" and any(expected in p for p in problems), problems


def test_b6_a_w_node_outside_w4_w6_or_a_count_that_differs_is_refused(tmp_path):
    listed = _listed([{"noeud": "tests/test_store_windows_430.py::test_windows_s", "categorie": "w"}])
    record, files, problems = _evidence(tmp_path, DevApi(), listed)
    assert any("not a node of a W4/W5/W6 module" in p for p in problems)
    listed = _listed()
    listed["comptes"]["deselect_cellule_par_categorie"]["w"] = 31
    record, files, problems = _evidence(tmp_path, DevApi(), listed)
    assert any("3 listed, comptes say 31" in p for p in problems)


def _main(tmp_path, monkeypatch, mode, environ, api, git=None):
    seen = {}

    class Recorder:
        def __init__(self, output, dist, cpython, gates, mode, p8bw_store=None, qualification=None,
                     qualification_files=None):
            seen.update(mode=mode, qualification=qualification, files=qualification_files, environ=dict(environ))

        def run(self):
            return 0

    monkeypatch.setattr(wc, "Run", Recorder)
    monkeypatch.setattr(wc, "on_windows", lambda: True)
    monkeypatch.setattr(wc, "ROOT", tmp_path)          # the modules of the inventories: tmp_path/v4/tests
    monkeypatch.setattr(wc, "HERE", tmp_path)          # the P1 list: tmp_path/p1_deselection_<cell>.json
    _tests_root(tmp_path / "v4")
    (tmp_path / f"p1_deselection_{wc.CELL}.json").write_text(json.dumps(_listed()), encoding="utf-8")
    rc = wc.main([*ARGV, "--output", str(tmp_path / "report"), "--mode", mode], environ=environ, git=git or Git(),
                 api=api)
    return rc, seen


@pytest.mark.parametrize("runs", [[], [DevApi.run(41, SHA, status="in_progress", conclusion=None)],
                                  [DevApi.run(41, SHA, conclusion="cancelled")],
                                  [DevApi.run(41, SHA, conclusion="failure")], [DevApi.run(41, OTHER_SHA)]],
                         ids=["absent", "in_progress", "cancelled", "failure", "other_sha"])
def test_b6_a_qualifying_run_without_a_green_windows_dev_is_refused_before_any_gate(tmp_path, capsys, monkeypatch,
                                                                                    runs):
    rc, seen = _main(tmp_path, monkeypatch, "qualifying", {**QUALIFYING, wc.TOKEN_VARIABLE: "tok-xyz"},
                     DevApi(runs=runs))
    assert rc == 2 and seen == {} and not (tmp_path / "report").exists()
    err = capsys.readouterr().err
    assert json.loads(err)["refused"].startswith("windows-dev: ") and "tok-xyz" not in err


def test_b6_a_qualifying_run_with_a_green_windows_dev_reaches_the_gates_with_its_record(tmp_path, capsys,
                                                                                         monkeypatch):
    environ = {**QUALIFYING, wc.TOKEN_VARIABLE: "tok-xyz"}
    rc, seen = _main(tmp_path, monkeypatch, "qualifying", environ, DevApi())
    assert rc == 0 and seen["mode"] == "qualifying"
    record = seen["qualification"]
    assert record["effect"] == "required (qualifying)" and "not an authentication" in record["guard"]
    assert record["observed"]["GITHUB_EVENT_NAME"] == "push" and record["observed"]["GITHUB_REF"] == wc.QUALIFY_REF
    assert record["candidate"]["head"] == record["candidate"]["feature_head"] == SHA
    assert record["windows_dev"]["verdict"] == "ok" and record["windows_dev"]["run"]["id"] == 41
    assert wc.TOKEN_VARIABLE not in seen["environ"] and "tok-xyz" not in json.dumps(record)
    assert "tok-xyz" not in capsys.readouterr().out
    assert record["observed"]["GITHUB_REPOSITORY_ID"] == REPO_ID and record["observed"]["GITHUB_REPOSITORY_OWNER_ID"] == OWNER_ID


# B-4 r1 (Codex r1): a fork with Actions enabled, both branches at the same commit and its OWN green windows-dev (the
# simulated API answers for the fork's repository) was accepted by c7cc899. Refused now before any git or API action.
@pytest.mark.parametrize("change, fork_repo", [
    ({"GITHUB_REPOSITORY": "evil/Memory-os-ai", "GITHUB_REPOSITORY_ID": "1", "GITHUB_REPOSITORY_OWNER_ID": "2"},
     "evil/Memory-os-ai"),
    ({"GITHUB_REPOSITORY": "evil/Memory-os-ai"}, "evil/Memory-os-ai"),            # another name, ids copied
    ({"GITHUB_REPOSITORY_ID": "1"}, REPO),                                        # same name, another repository id
    ({"GITHUB_REPOSITORY_OWNER_ID": "2"}, REPO),                                  # same name, another owner id
    ({"GITHUB_REPOSITORY_ID": None, "GITHUB_REPOSITORY_OWNER_ID": None}, REPO),   # identity not given
], ids=["fork", "fork_name", "fork_repository_id", "fork_owner_id", "identity_missing"])
def test_b4_r1_a_fork_is_refused_before_any_git_or_api_action(tmp_path, capsys, monkeypatch, change, fork_repo):
    git, api = Git(), DevApi(repo=fork_repo)
    rc, seen = _main(tmp_path, monkeypatch, "qualifying", {**_env(change), wc.TOKEN_VARIABLE: "tok-xyz"}, api, git=git)
    assert git.calls == [] and api.calls == []
    assert rc == 2 and seen == {} and not (tmp_path / "report").exists()
    refused = json.loads(capsys.readouterr().err)["refused"]
    assert "RoaminS/Memory-os-ai only" in refused


def test_b4_r1_git_and_api_name_the_authorized_repository_never_the_one_of_the_run(tmp_path, monkeypatch):
    """In a trial of a fork (or anywhere), the fetch targets the authorized URL and B-6 reads the authorized
    repository's runs: never origin, never GITHUB_REPOSITORY."""
    git, api = Git(), DevApi()
    environ = {**QUALIFYING, "GITHUB_REF": "refs/heads/feature/4.5.0", "GITHUB_REPOSITORY": "evil/Memory-os-ai",
               "GITHUB_REPOSITORY_ID": "1", wc.TOKEN_VARIABLE: "t"}
    rc, seen = _main(tmp_path, monkeypatch, "trial", environ, api, git=git)
    assert rc == 0 and api.calls and all(c.startswith(f"/repos/{REPO}/") for c in api.calls)
    fetch = [c for c in git.calls if c[0] == "fetch"]
    assert len(fetch) == 1 and REPO_URL in fetch[0] and "origin" not in fetch[0]
    assert seen["qualification"]["windows_dev"]["verdict"] == "ok"


def test_b4_r1_the_authorized_identity_is_the_one_read_from_github():
    assert (wc.AUTHORIZED_REPOSITORY, wc.AUTHORIZED_REPOSITORY_ID, wc.AUTHORIZED_OWNER_ID) == (REPO, REPO_ID, OWNER_ID)
    assert wc.AUTHORIZED_REPOSITORY_URL == REPO_URL


@pytest.mark.parametrize("environ, api", [
    ({**QUALIFYING, "GITHUB_REF": "refs/heads/feature/4.5.0"}, lambda: DevApi(runs=[DevApi.run(41, SHA, "in_progress", None)])),
    ({**QUALIFYING, "GITHUB_REF": "refs/heads/feature/4.5.0", "GITHUB_RUN_ATTEMPT": "2"}, lambda: DevApi()),
    ({**QUALIFYING, "GITHUB_REF": "refs/heads/feature/4.5.0"}, lambda: DevApi(error=OSError("unreachable"))),
], ids=["in_progress", "green_rerun", "api_error"])
def test_b6_in_a_trial_the_lookup_is_information_only(tmp_path, monkeypatch, environ, api):
    rc, seen = _main(tmp_path, monkeypatch, "trial", {**environ, wc.TOKEN_VARIABLE: "t"}, api(), git=Git(feature=OTHER_SHA))
    assert rc == 0 and seen["mode"] == "trial"
    record = seen["qualification"]
    assert record["effect"].startswith("information only") and record["candidate"]["problems"]
    assert "verdict" in record["windows_dev"]


def test_b6_the_token_is_an_authorization_header_never_carried_over_a_redirect(monkeypatch):
    import urllib.request
    captured = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout):
        captured["request"] = request
        return Response(b'{"ok": 1}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    api = wc.GitHubApi("tok-123")
    assert api.get_json("/repos/a/b/actions/runs/1/artifacts") == {"ok": 1}
    request = captured["request"]
    assert request.full_url == "https://api.github.com/repos/a/b/actions/runs/1/artifacts"
    assert request.get_header("Authorization") == "Bearer tok-123" and "Authorization" not in request.headers
    redirected = urllib.request.HTTPRedirectHandler().redirect_request(
        request, None, 302, "Found", {}, "https://storage.example/artifact.zip")
    assert redirected.get_header("Authorization") is None and "tok-123" not in repr(redirected.header_items())


def test_b6_the_api_host_is_github_only(tmp_path, monkeypatch):
    rc, seen = _main(tmp_path, monkeypatch, "qualifying",
                     {**QUALIFYING, wc.TOKEN_VARIABLE: "t", "GITHUB_API_URL": "https://evil.example"}, NeverApi())
    assert rc == 2 and seen == {}



def test_the_gate_environment_keeps_the_powershell_module_analysis_cache_and_nothing_else_inherited(tmp_path,
                                                                                                    monkeypatch):
    """W7-P1b r4 (windows-dev 47349912786): the module analysis cache path of Windows PowerShell 5.1 is kept (each start
    cost ~17 s in P1 without it); the environment stays rebuilt from WINDOWS_KEEP only: the profile, TEMP and PATH are
    the gate's, and any other variable of the runner (PSModulePath, Python, uv, a token) is not inherited."""
    assert wc.WINDOWS_KEEP[-1] == "PSMODULEANALYSISCACHEPATH" and len(set(wc.WINDOWS_KEEP)) == 16
    runner = {"SYSTEMROOT": r"C:\Windows", "PSMODULEANALYSISCACHEPATH": r"C:\PSModuleAnalysisCachePath\x",
              "PSMODULEPATH": r"C:\m", "PYTHONPATH": "p", "UV_CACHE_DIR": "u", "GITHUB_TOKEN": "t", "PUBLIC": "q",
              "USERPROFILE": r"C:\Users\runneradmin", "TEMP": r"C:\t", "PATH": r"C:\all"}
    for key in list(wc.os.environ):
        monkeypatch.delenv(key, raising=False)
    for key, value in runner.items():
        monkeypatch.setenv(key, value)
    env = wc.Run.environment(None, tmp_path / "home", tmp_path / "tmp", [tmp_path / "bin"], EXTRA="1")
    assert env["PSMODULEANALYSISCACHEPATH"] == runner["PSMODULEANALYSISCACHEPATH"]
    assert not {"PSMODULEPATH", "PYTHONPATH", "UV_CACHE_DIR", "GITHUB_TOKEN", "PUBLIC"} & set(env)
    assert env["USERPROFILE"] == env["HOME"] == str(tmp_path / "home") and env["TEMP"] == str(tmp_path / "tmp")
    assert env["PATH"].split(";")[0] == str(tmp_path / "bin") and r"C:\all" not in env["PATH"] and env["EXTRA"] == "1"
    monkeypatch.delenv("PSMODULEANALYSISCACHEPATH")
    assert "PSMODULEANALYSISCACHEPATH" not in wc.Run.environment(None, tmp_path / "h2", tmp_path / "t2")

def test_b6_the_real_list_sends_its_47_w_nodes_to_the_w4_w5_w6_modules():
    # W7-P1b r4: 46 -> 47 (the W4 native of the busy port held by a program that never accepts, list v5)
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    nodes = wc.w_nodes(listed)
    assert len(nodes) == listed["comptes"]["deselect_cellule_par_categorie"]["w"] == 47
    modules = {spec["module"] for spec in wc.DEV_STEPS.values()}
    assert all(n.startswith("tests/") and n.split("::")[0].rsplit("/", 1)[-1] in modules for n in nodes)


def test_b6_the_inventory_is_the_one_of_the_verdict_tool():
    spec = importlib.util.spec_from_file_location("w7_test_winfs_report", ROOT / "tools/w1/winfs_report.py")
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)
    for spec_ in wc.DEV_STEPS.values():
        module = ROOT / "v4/tests" / spec_["module"]
        assert wc.module_inventory(module) == report.inventory(module, "windows") != []


def test_the_workflow_qualifies_only_on_a_push_of_qualify_431():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.findall(r"runs-on: (\S+)", text) and all(
        label in ("windows-2025", "ubuntu-24.04") for label in re.findall(r"runs-on: (\S+)", text))
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "windows-latest" not in code and "ubuntu-latest" not in code
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use) for use in uses), uses
    # B-4 (b): the only triggers; the only place where the mode can become "qualifying"
    assert re.search(r'\non:\n  push:\n    branches: \["feature/4\.5\.0", "qualify/4\.5\.0", "essai/4\.5\.0-r\*"\]\n\n', code)
    assert "workflow_dispatch" not in code and "inputs." not in code and "QUALIFYING_INPUT" not in code
    assert "--mode qualifying" not in text
    condition = "(github.event_name == 'push' && github.ref == 'refs/heads/qualify/4.5.0')"
    assert f"W7_MODE: ${{{{ {condition} && 'qualifying' || 'trial' }}}}" in code
    assert code.count(condition) == 2
    # one qualifying run at a time, never cancelled in progress; trials in a group of their own
    assert re.search(r"\nconcurrency:\n  group: \$\{\{ " + re.escape(condition)
                     + r" && 'windows-cell-qualify-4\.5\.0' \|\| format\('windows-cell-trial-\{0\}', github\.run_id\) "
                     r"\}\}\n  cancel-in-progress: false\n", code)
    # actions: read on the two Windows jobs only; the token only in the environment of the tool's two steps
    assert re.search(r"\npermissions:\n  contents: read\n\n", code)
    jobs = re.split(r"\n  (?=[\w-]+:\n)", code.split("\njobs:\n", 1)[1])
    by_name = {job.split(":", 1)[0].strip(): job for job in jobs}
    assert sorted(by_name) == ["build", "p8bw-store", "windows-gates", "windows-p1"]
    # B-4 r1: the two jobs that can qualify run for a push of qualify/4.5.0 in the authorized repository only
    fork_guard = ("    if: github.ref != 'refs/heads/qualify/4.5.0' || (github.repository == 'RoaminS/Memory-os-ai' && "
                  "github.repository_id == '952458446' && github.repository_owner_id == '197639244')\n")
    for name, job in by_name.items():
        assert (fork_guard in job) == (name in ("windows-gates", "windows-p1")), name
    assert code.count(fork_guard) == 2
    for name, job in by_name.items():
        assert ("actions: read" in job) == (name in ("windows-gates", "windows-p1")), name
    assert code.count("actions: read") == 2 and "write" not in code.split("\njobs:\n")[0]
    assert "secrets." not in code and code.count("${{ github.token }}") == 2
    assert code.count("MEMORY_OS_W7_GITHUB_TOKEN: ${{ github.token }}") == 2
    for name in ("windows-gates", "windows-p1"):
        steps = re.split(r"\n      - ", by_name[name])
        with_token = [s for s in steps if "github.token" in s]
        assert len(with_token) == 1 and "windows_cell.py" in with_token[0] and "--mode \"$env:W7_MODE\"" in with_token[0]
    assert "MEMORY_OS_W7_GITHUB_TOKEN" not in code.replace("MEMORY_OS_W7_GITHUB_TOKEN: ${{ github.token }}", "")


def test_windows_dev_runs_w4_w5_w6_without_any_skip_and_only_on_feature():
    text = DEV_WORKFLOW.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert re.search(r'\non:\n  push:\n    branches: \["feature/4\.5\.0", "essai/4\.5\.0-r\*"\]\n\n', code)
    steps = re.split(r"\n      - ", code)
    for key, spec in wc.DEV_STEPS.items():
        found = [s for s in steps if s.startswith(f"name: {spec['step']}")]
        assert len(found) == 1, key
        verdict = [line for line in found[0].splitlines() if "winfs_report.py" in line]
        assert len(verdict) == 1 and verdict[0].rstrip().endswith("--no-skip"), key
        assert spec["junit"] in verdict[0] and spec["report"] in verdict[0] and spec["module"] in verdict[0], key
    uploads = {m.group(1): m.group(2) for m in re.finditer(r"name: (windows-dev-w[16])\n\s+path: (.+)", code)}
    assert uploads == {"windows-dev-w1": "${{ runner.temp }}/w1-out/", "windows-dev-w6": "${{ runner.temp }}/w1-out/w6/"}


def test_the_d6_image_family_is_the_label_windows_2025_whatever_its_tool_set():
    assert wc.image_family("win25-vs2026") == wc.IMAGE_OS == wc.image_family("win25")
    assert wc.image_family("win22") != wc.IMAGE_OS and wc.image_family(None) is None and wc.image_family("") is None


# ---------------------------------------------------------------- the P1 list and the markers
def test_the_windows_p1_list_is_usable_and_every_entry_and_family_is_motivated():
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    assert wc.p1_list_problems(listed) == []
    assert listed["familles_marqueurs"]["posix_only"] and set(listed["marqueurs_attendus"]) <= set(wc.P1_MARKERS)
    selection = wc.p1_selection(listed)
    assert len([a for a in selection if a.startswith("--ignore=")]) == listed["comptes"]["ignore"]
    assert len([a for a in selection if a.startswith("--deselect=")]) == (listed["comptes"]["deselect_commun"]
                                                                          + listed["comptes"]["deselect_cellule"])


@pytest.mark.parametrize("mutate, expected", [
    (lambda d: d["familles_marqueurs"]["posix_only"]["host-sim"].update(motif=" "), "family not motivated"),
    (lambda d: d["familles_marqueurs"]["posix_only"]["host-sim"].pop("decision"), "family not motivated"),
    (lambda d: d["marqueurs_attendus"]["posix_only"].update({"ghost": {"tests/test_x.py": 1}}), "unknown family"),
    (lambda d: d["marqueurs_attendus"]["posix_only"].update({"host-sim": {"tests/test_x.py": 0}}), "counts per"),
    (lambda d: d["familles_marqueurs"].pop("windows_only"), "familles_marqueurs: exactly"),
    (lambda d: d["par_cellule"]["windows-x86_64-py311"]["deselect"][0].pop("preuve"), "entry not motivated"),
    (lambda d: d.update(cellule="ubuntu2404-x86_64-py311"), "list of cell"),
    (lambda d: d.update(format="qualify413-p1-deselection-v1"), "format is not"),
])
def test_an_unmotivated_family_or_entry_makes_the_list_unusable(mutate, expected):
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    mutate(listed)
    assert any(expected in problem for problem in wc.p1_list_problems(listed)), wc.p1_list_problems(listed)


def _collected(marks):
    return {"collected": 10, "markers": {"posix_only": marks, "windows_only": {}}, "deselected": []}


def test_the_marker_inventory_is_judged_exactly():
    listed = {"familles_marqueurs": {"posix_only": {"a": {}}, "windows_only": {}},
              "marqueurs_attendus": {"posix_only": {"a": {"tests/test_x.py": 2}}}}
    one = [{"args": ["a"], "kwargs": []}]
    ok = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": one})
    assert wc.marker_problems(ok, listed) == ([], {"posix_only": {"a": {"tests/test_x.py": 2}}, "windows_only": {}})
    assert wc.marker_problems(_collected({"tests/test_x.py::f[1]": one}), listed)[0]          # one missing
    three = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": one, "tests/test_x.py::g": one})
    assert wc.marker_problems(three, listed)[0]                                                # one more
    unknown = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": [{"args": ["b"], "kwargs": []}]})
    assert any("unknown family" in p for p in wc.marker_problems(unknown, listed)[0])
    loose = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": [{"args": [], "kwargs": ["family"]}]})
    assert any("exactly one mark" in p for p in wc.marker_problems(loose, listed)[0])
    both = {"collected": 2, "markers": {"posix_only": {"tests/test_x.py::f": one},
                                        "windows_only": {"tests/test_x.py::f": one}}}
    assert any("both markers" in p for p in wc.marker_problems(both, listed)[0])


def test_every_platform_marker_of_the_suite_names_a_family_of_the_list():
    """Static mirror of the gate's inventory: each ``pytest.mark.posix_only`` / ``windows_only`` decorator in
    ``v4/tests`` carries ONE string family code of the list, and the files that carry markers are exactly the files of
    ``marqueurs_attendus`` (the gate counts the collected items on the runner)."""
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    files = {marker: set() for marker in wc.P1_MARKERS}
    for path in sorted((ROOT / "v4/tests").rglob("test_*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in wc.P1_MARKERS:
                code = [a.value for a in node.args if isinstance(a, ast.Constant)]
                assert len(node.args) == 1 and len(code) == 1 and not node.keywords, (path.name, node.lineno)
                assert code[0] in listed["familles_marqueurs"][node.func.attr], (path.name, code)
                files[node.func.attr].add(path.relative_to(ROOT / "v4").as_posix())
    expected = {marker: {f for by_file in listed["marqueurs_attendus"].get(marker, {}).values() for f in by_file}
                for marker in wc.P1_MARKERS}
    assert files == expected and files["posix_only"]


def test_a_deselection_is_explained_by_its_marker_or_by_a_list_prefix_as_pytest_matches_it():
    listed = {"tests/test_a.py::test_f", "tests/test_b.py::Class"}
    assert wc.deselection_explained("tests/test_a.py::test_f[x]", set(), listed)
    assert wc.deselection_explained("tests/test_b.py::Class::test_g", set(), listed)
    assert wc.deselection_explained("tests/test_c.py::test_h", {"tests/test_c.py::test_h"}, listed)
    assert not wc.deselection_explained("tests/test_c.py::test_h", set(), listed)


def test_a_collection_error_is_a_case_without_item(tmp_path):
    junit = tmp_path / "j.xml"
    junit.write_text('<testsuites><testsuite><testcase classname="" name="v4.tests.test_x"><error message="collection '
                     'failure"/></testcase><testcase classname="v4.tests.test_y" name="test_a"><failure/></testcase>'
                     '<testcase classname="v4.tests.test_y" name="test_b"/></testsuite></testsuites>')
    assert wc.collection_errors(junit) == 1


# ---------------------------------------------------------------- P3 firewall log, P5W judgement, store digest
START = 100
WIT = [r"\device\harddiskvolume3\mos-w7\p3\witness-1-ab\curl.exe", r"\device\harddiskvolume3\mos-w7\p3\witness-2-cd\curl.exe"]
PY = r"\device\harddiskvolume3\mos-w7\uv-python\python.exe"
UV = r"\device\harddiskvolume2\a\_temp\uvtool\scripts\uv.exe"
BLOCKED = {PY: r"C:\mos-w7\uv-python\python.exe", UV: r"D:\a\_temp\uvtool\Scripts\uv.EXE"}


def _event(record, app, pid=500, dst="1.1.1.1", port=443, direction="%%14593", protocol=6, event_id=5157):
    return (f'<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><EventID>{event_id}</EventID>'
            f'<EventRecordID>{record}</EventRecordID></System><EventData><Data Name="ProcessID">{pid}</Data>'
            f'<Data Name="Application">{app}</Data><Data Name="Direction">{direction}</Data>'
            f'<Data Name="SourceAddress">10.1.0.4</Data><Data Name="SourcePort">49752</Data>'
            f'<Data Name="DestAddress">{dst}</Data><Data Name="DestPort">{port}</Data>'
            f'<Data Name="Protocol">{protocol}</Data></EventData></Event>')


def _events(*xml):
    events, malformed = wc.parse_wfp_events("".join(xml))
    assert malformed == []
    return events


def test_b1_the_audit_events_are_parsed_strictly():
    good = _event(101, WIT[0])
    assert wc.parse_wfp_events(good)[0][0] == {"id": 101, "pid": 500, "app": WIT[0], "direction": "outbound",
                                               "dst": "1.1.1.1", "dport": 443, "protocol": 6}
    for bad in (good.replace("<Data Name=\"DestPort\">443</Data>", "<Data Name=\"DestPort\">https</Data>"),
                good.replace(">1.1.1.1<", ">1.1.1<"), good.replace("%%14593", "%%99"),
                good.replace("<EventID>5157</EventID>", "<EventID>5156</EventID>"),
                good.replace(WIT[0], "curl.exe"), good.replace('<Data Name="ProcessID">500</Data>', ""),
                good.replace("<EventRecordID>101</EventRecordID>", "<EventRecordID>x</EventRecordID>"), "<Event"):
        events, malformed = wc.parse_wfp_events(bad)
        assert events == [] and malformed, bad


def _orchestrate(reads, *, complete=True):
    """Successive readings of the Security log, as P3 does them: until witness 1, then until witness 2, then a
    last reading; each element of ``reads`` is one snapshot (events, oldest)."""
    ledger, snapshots = wc.AuditLedger(START), iter(reads)

    def read():
        events, oldest = next(snapshots)
        return events, [], oldest

    first = wc.observe_witness(ledger, read, WIT[0], max_reads=5, pause=lambda: None)
    if first is not None:
        wc.observe_witness(ledger, read, WIT[1], max_reads=5, pause=lambda: None)
    events, malformed, oldest = read()
    ledger.feed(events, malformed, oldest=oldest)
    return ledger.verdict(blocked=BLOCKED, witnesses=WIT, complete=complete)


def test_b1_a_clean_sequence_passes():
    w1, w2 = _events(_event(110, WIT[0])), _events(_event(110, WIT[0]), _event(120, WIT[1], pid=501))
    verdict = _orchestrate([([], 1), (w1, 1), (w2, 1), (w2, 1)])
    assert verdict["problems"] == [] and verdict["attempts"] == [] and verdict["witness_ids"] == [110, 120]


def test_b1_an_attempt_written_between_two_readings_after_the_first_witness_is_seen():
    """Codex W7 r2: the old reader stopped at the control; an attempt written between two readings AFTER it (but
    before the second witness in the sequence) is now judged."""
    w1 = _events(_event(110, WIT[0]))
    late = _events(_event(110, WIT[0]), _event(115, UV, pid=777), _event(120, WIT[1]))
    verdict = _orchestrate([(w1, 1), (late, 1), (late, 1)])
    assert [a["program"] for a in verdict["attempts"]] == [BLOCKED[UV]]


def test_b1_a_reused_pid_never_makes_an_attempt_a_witness():
    """The preview's attempt with the very pid of the witness stays an attempt: identity is the unique path."""
    seq = _events(_event(105, PY, pid=500), _event(110, WIT[0], pid=500), _event(120, WIT[1], pid=500))
    verdict = _orchestrate([(seq, 1), (seq, 1), (seq, 1)])
    assert [a["id"] for a in verdict["attempts"]] == [105] and verdict["witness_ids"] == [110, 120]


def test_b1_a_region_rewritten_with_the_same_prefix_is_an_anomaly_that_stays():
    """An event seen once that later disappears or changes is an anomaly, kept even if the log comes back."""
    with_attempt = _events(_event(105, PY), _event(110, WIT[0]))
    rewritten = _events(_event(110, WIT[0]), _event(120, WIT[1]))
    full = _events(_event(105, PY), _event(110, WIT[0]), _event(120, WIT[1]))
    verdict = _orchestrate([(with_attempt, 1), (rewritten, 1), (full, 1)])
    assert any("105 seen before is gone" in p for p in verdict["problems"]) and verdict["attempts"]
    changed = _events(_event(105, PY, port=80), _event(110, WIT[0]), _event(120, WIT[1]))
    verdict = _orchestrate([(with_attempt, 1), (changed, 1), (changed, 1)])
    assert any("105 changed" in p for p in verdict["problems"])


@pytest.mark.parametrize("reads, complete, expected", [
    ([([], 1)] * 11, True, "witnesses not observed"),                                         # no witness at all
    ([(_events(_event(120, WIT[1]), _event(130, WIT[0])), 1)] * 3, True, "witnesses not observed"),   # wrong order
    ([(_events(_event(110, WIT[0]), _event(120, WIT[1])), 150)] * 3, True, "cleared or wrapped"),
    ([(_events(_event(110, WIT[0]), _event(120, WIT[1])), None)] * 3, True, "cleared or wrapped"),
    ([(_events(_event(110, WIT[0]), _event(120, WIT[1])), 1)] * 3, False, "not proven complete"),
    ([(_events(_event(110, WIT[0], port=80), _event(120, WIT[1])), 1)] * 3, True, "witness"),
])
def test_b1_no_barrier_no_pass(reads, complete, expected):
    verdict = _orchestrate(reads, complete=complete)
    assert any(expected in p for p in verdict["problems"]), verdict


def test_b1_the_range_must_be_complete_and_the_device_form_exact():
    assert wc.range_complete(100, 103, [101, 102, 103]) and not wc.range_complete(100, 103, [101, 103])
    assert not wc.range_complete(100, 103, [101, 102, 102, 103])
    devices = {"C:": r"\Device\HarddiskVolume3", "D:": r"\Device\HarddiskVolume2"}
    assert wc.device_path(r"C:\mos-w7\uv-python\python.exe", devices) == PY
    assert wc.device_path(r"D:\a\_temp\uvtool\Scripts\uv.EXE", devices) == UV
    with pytest.raises(ValueError):
        wc.device_path(r"E:\x.exe", devices)


def test_b1_system_tool_output_in_utf16_or_utf8():
    assert wc.console_text("<EventRecordID>7</EventRecordID>".encode("utf-16-le")) == "<EventRecordID>7</EventRecordID>"
    assert wc.console_text(b"\xff\xfe" + "ok".encode("utf-16-le")) == "ok"
    assert wc.console_text("ok é".encode()) == "ok é"


def test_b1_the_audit_setting_is_read_from_auditpol_csv():
    csv_text = ("Machine Name,Policy Target,Subcategory,Subcategory GUID,Inclusion Setting,Exclusion Setting\n"
                "RUNNER,System,Filtering Platform Connection,{0CCE9226-69AE-11D9-BED3-505054503030},No Auditing,\n")
    assert wc.audit_setting(csv_text) == "No Auditing"
    assert wc.audit_setting(csv_text.replace("No Auditing", "Failure")) == "Failure"
    assert wc.audit_setting(csv_text.replace("0CCE9226", "0CCE9225")) is None


def _rule(program, **kw):
    return {"Name": "r", "Enabled": "True", "Direction": "Outbound", "Action": "Block", "Profile": "Any",
            "Program": program, **kw}


def test_b1_the_rules_are_judged_in_the_active_policy():
    programs = [r"C:\mos-w7\py\python.exe", r"D:\a\uv.EXE"]
    good = [_rule(programs[0]), _rule(programs[1].lower())]
    assert wc.firewall_rule_problems(good, good, programs) == []
    assert wc.firewall_rule_problems([good[0]], good, programs)            # present locally, absent from ActiveStore
    for bad in ({"Enabled": "False"}, {"Direction": "Inbound"}, {"Action": "Allow"}, {"Profile": "Public"}):
        assert wc.firewall_rule_problems([_rule(programs[0], **bad), good[1]], good, programs), bad
    assert wc.firewall_rule_problems([*good, _rule(r"C:\other.exe")], good, programs)
    profiles = [{"Name": n, "Enabled": "True"} for n in ("Domain", "Private", "Public")]
    assert wc.firewall_profile_problems(profiles) == []
    assert wc.firewall_profile_problems([{**profiles[0], "Enabled": "False"}, *profiles[1:]])
    assert wc.firewall_profile_problems(profiles[:2])


# ---------------------------------------------------------------- P3 r3 (Codex W7 r3): Run.p3 itself, system calls injected
# The GUIDs are literal here (not read from the tool) so that this file still loads against an older tool (the proof of
# failure on bfc0caa, W7_mesures.md §10).
FPC, APC, SI = ("{0CCE9226-69AE-11D9-BED3-505054503030}", "{0CCE922F-69AE-11D9-BED3-505054503030}",
                "{0CCE9212-69AE-11D9-BED3-505054503030}")
FAKE_PY, FAKE_UV = r"C:\mos-w7\qual-p3\uv-python\python.exe", r"D:\a\_temp\uvtool\Scripts\uv.EXE"
FAKE_DEVICES = {"C:": r"\Device\HarddiskVolume3", "D:": r"\Device\HarddiskVolume5"}
_REAL_DEVICE_PATH = wc.device_path


def _fake_device_path(path, devices):
    """The witnesses live under the test's POSIX tmp_path: mapped to a volume as QueryDosDevice would; every Windows
    path goes through the tool's own function."""
    text = str(path)
    if text.startswith("/"):
        return ("\\device\\harddiskvolume3" + text.replace("/", "\\")).lower()
    return _REAL_DEVICE_PATH(text, devices)


def _plain_event(record, event_id, provider="Microsoft-Windows-Security-Auditing"):
    return (f'<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><Provider Name="{provider}"/>'
            f'<EventID>{event_id}</EventID><EventRecordID>{record}</EventRecordID></System></Event>')


class FakeWindows:
    """The system calls of ``Run.p3``, simulated: auditpol (each subcategory), the Security log (record ids, every
    event id, the queries of wevtutil), the firewall rules (PowerShell), the previews and fill-pin (their JSON), the
    witnesses (curl), and the r3 primitives (file identities, launched images, the previews' Job Object, the process
    inventory). ``hooks[name]`` runs right after the step, capture or witness ``name``; ``fail`` names what raises.
    P3-FIX: with ``firewall`` (a ``FirewallPowerShell``), the script of ``firewall-off`` is run by that simulated
    PowerShell on the rules ``firewall-on`` declared, and its exit code is judged against ``expect`` as ``step`` does."""

    def __init__(self, run, *, hooks=None, fail=(), real=None, long=None, reparse=None, job=None, processes=None,
                 firewall=None):
        self.run, self.hooks, self.fail = run, hooks or {}, dict.fromkeys(fail)
        self.firewall = firewall
        self.audit = {FPC: "No Auditing", APC: "Success", SI: "Success and Failure"}
        self.initial = dict(self.audit)
        self.records, self.next_id, self.rules, self.launched, self.calls = [], 500, [], 0, []
        self.real, self.long, self.reparse = real or {}, long or {}, reparse or {}
        self.job, self.processes, self.firewall_off_called = job, processes, False
        self.append(4624)

    # the Security log
    def append(self, event_id, app=None, **kw):
        record = self.next_id
        self.next_id += 1
        self.records.append(_event(record, app, **kw) if event_id == 5157 else _plain_event(record, event_id))
        return record

    def skip(self):
        self.next_id += 1

    def _id(self, xml):
        return int(re.search(r"<EventRecordID>(\d+)<", xml).group(1))

    def _query(self, query):
        wanted = re.search(r"EventID=(\d+)", query)
        low = int(re.search(r"EventRecordID>(\d+)", query).group(1))
        high = re.search(r"EventRecordID<=(\d+)", query)
        return "".join(x for x in self.records if self._id(x) > low and (not high or self._id(x) <= int(high.group(1)))
                       and (not wanted or f"<EventID>{wanted.group(1)}</EventID>" in x))

    def _hook(self, name):
        if name in self.hooks:
            self.hooks[name](self)

    # Run.capture (auditpol, wevtutil)
    def capture(self, name, argv, *, timeout=300):
        self.calls.append(name)
        argv = [str(a) for a in argv]
        tool = argv[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if name in self.fail or ("audit-set-after-firewall-off" in self.fail and self.firewall_off_called
                                 and tool == "auditpol.exe" and "/set" in argv):
            raise wc.Refused(f"P3: {name} exited 1 (injected)")
        if tool == "auditpol.exe":
            guid = next(a for a in argv if a.startswith("/subcategory:")).split(":", 1)[1]
            if "/set" in argv:
                success, failure = "/success:enable" in argv, "/failure:enable" in argv
                self.audit[guid] = {(False, False): "No Auditing", (True, False): "Success", (False, True): "Failure",
                                    (True, True): "Success and Failure"}[(success, failure)]
                out = "The command was successfully executed.\n"
            else:
                out = ("Machine Name,Policy Target,Subcategory,Subcategory GUID,Inclusion Setting,Exclusion Setting\n"
                       f"RUNNER,System,X,{guid},{self.audit[guid]},\n")
        elif tool == "wevtutil.exe" and argv[1] == "gli":
            out = "creationTime: x\nnumberOfLogRecords: 9\noldestRecordNumber: 1\n"
        elif tool == "wevtutil.exe" and "/c:1" in argv:
            out = self.records[-1]
        elif tool == "wevtutil.exe":
            out = self._query(next(a for a in argv if a.startswith("/q:")))
        else:
            raise AssertionError(f"unexpected system tool {argv}")
        self._hook(name)
        return out

    # Run.step (fill-pin, PowerShell, previews)
    def step(self, name, argv, *, env=None, cwd=None, timeout=600, expect=(0,), creationflags=0, job=None):
        self.calls.append(name)
        if name == "firewall-off":
            self.firewall_off_called = True
        if name in self.fail:
            raise wc.Refused(f"P3: step {name} exited 1 (injected)")
        if job is not None:
            self.launched += 1
        script = str(argv[-1])
        digest = self.run.report["artifacts"][self.run.wheel.name]
        rule = {"Enabled": "True", "Direction": "Outbound", "Action": "Block", "Profile": "Any"}
        answers = {
            "fill-pin": {"state": "test", "wheel_sha256": digest},
            "firewall-active-rules": [{**rule, "Name": "r", "Program": p} for p in self.rules],
            "firewall-local-rules": [{**rule, "Name": "r", "Program": p} for p in self.rules],
            "firewall-active-profiles": [{"Name": n, "Enabled": "True"} for n in ("Domain", "Private", "Public")],
            "preview-lexical": {"ok": True, "stage": "preview", "blocker_codes": [], "cell": {"cell_id": wc.CELL},
                                "release": {"state": "test", "wheel": {"sha256": digest}}, "lock": {"profile": "lexical"},
                                "no_write_check": {"identical": True}},
            "refusal-route-a": {"ok": False, "blocker_codes": ["standalone_required"]},
            "refusal-semantic": {"ok": False, "blocker_codes": ["profile_not_qualified_on_cell"]},
            "refusal-template-preview": {"ok": False, "blocker_codes": ["release_pin_unfilled"]},
            "refusal-template-apply": {"ok": False, "code": "preflight_refused",
                                       "writes": "none by the bootstrap (refused before any write)"}}
        if name == "firewall-on":
            self.rules = re.findall(r"-Program '([^']+)'", script)
        elif name == "firewall-off" and self.firewall is not None:
            self.firewall.persistent += [_p3_rule(i) for i in range(len(self.rules))]
            rc = self.firewall.run(script)
            self.rules = [rule["Program"] for rule in self.firewall.persistent if "Program" in rule]
            if rc not in expect:
                raise wc.Refused(f"P3: step firewall-off exited {rc} (expected {expect}): {self.firewall.errors}")
        elif name == "firewall-off":
            self.rules = []
        out = json.dumps(answers[name]) if name in answers else ""
        self._hook(name)
        return expect[0], out

    # Run.witness_attempt
    def witness(self, name, curl, env):
        self.calls.append(name)
        self.append(5157, _fake_device_path(curl, FAKE_DEVICES), pid=900)
        self._hook(name)
        return {"rc": 7, "out": "000"}

    # the r3 primitives
    def _real(self, given):
        return self.real.get(str(given), _fake_device_path(given, FAKE_DEVICES))

    def file_identity(self, path):
        real = self._real(path)
        return {"final": real, "file_id": f"fid:{real}", "long": self.long.get(str(path), str(path)),
                "reparse": self.reparse.get(str(path), [])}

    def launch_identity(self, argv):
        real = self._real(argv[0])
        return {"image": real, "file_id": f"fid:{real}", "resumed_threads": 1, "rc": 0}

    def job_state(self, job):
        if self.job is not None:
            return self.job
        return {"active": 0, "total": self.launched, "terminated": self.launched, "pids": []}

    def process_images(self):
        if self.processes is not None:
            return self.processes
        return [{"pid": 4, "exe": "System", "image": None},
                {"pid": 300, "exe": "python.exe", "image": r"\device\harddiskvolume3\hostedtoolcache\python.exe"}]


def _p3(tmp_path, monkeypatch, *, python=FAKE_PY, **fake):
    """Run.p3 itself on a fake Windows: returns (run, fake, error or None)."""
    system = tmp_path / "Windows"
    (system / "System32").mkdir(parents=True)
    (system / "System32/curl.exe").write_bytes(b"curl")
    monkeypatch.setenv("SYSTEMROOT", str(system))
    monkeypatch.setenv("MEMORY_OS_W7_ROOT", str(tmp_path / "root"))
    monkeypatch.setattr(wc, "device_path", _fake_device_path)
    monkeypatch.setattr(wc.time, "sleep", lambda seconds: None)
    run = wc.Run(tmp_path / "out", tmp_path / "dist", "3.11.18", ("P3",), "trial")
    run.current = "P3"
    run.report["gates"]["P3"] = {"checks": []}
    run.wheel = tmp_path / "memory_os_ai-4.3.0-py3-none-any.whl"
    run.wheel.write_bytes(b"wheel")
    run.report["artifacts"][run.wheel.name] = "ab" * 32
    run.manifest, run.version, run.python, run.uv = {"artifacts": []}, "4.3.0", Path(python), FAKE_UV
    windows = FakeWindows(run, **fake)
    run.step, run.capture, run.witness_attempt = windows.step, windows.capture, windows.witness
    run.dos_devices = lambda paths: dict(FAKE_DEVICES)
    run.file_identity, run.launch_identity = windows.file_identity, windows.launch_identity
    run.job_create, run.job_state, run.process_images = (lambda: "job"), windows.job_state, windows.process_images
    try:
        run.p3()
        error = None
    except wc.Refused as exc:
        error = str(exc)
    return run, windows, error


def _restored(run, windows):
    """The firewall rules removed and every audit subcategory back to its initial setting."""
    return windows.rules == [] and windows.audit == windows.initial and windows.firewall_off_called


PY_DEVICE = _REAL_DEVICE_PATH(FAKE_PY, FAKE_DEVICES)


def test_r3_p3_clean_run_passes_and_reports_every_new_control(tmp_path, monkeypatch):
    run, windows, error = _p3(tmp_path, monkeypatch)
    gate = run.report["gates"]["P3"]
    assert error is None and all(c["ok"] for c in gate["checks"]), (error, gate["checks"])
    assert _restored(run, windows)
    assert gate["capture"]["alterations"] == [] and gate["capture"]["complete"] is True
    assert gate["capture"]["before_witness_1"] == gate["capture"]["after_witnesses"] == gate["capture"]["posed"]
    assert gate["capture"]["posed"][FPC] == "Failure" and gate["audit_restored"] == windows.initial
    assert gate["closure"]["job"]["active"] == 0 and len(gate["closure"]["launched"]) == 5 == windows.launched
    assert set(gate["identity"]) == {FAKE_PY, FAKE_UV, *map(str, sorted((run.R / "p3").glob("witness-*/curl.exe")))}
    assert gate["barrier"]["attempts"] == [] and gate["barrier"]["end"] >= gate["barrier"]["witness_ids"][1]


# P3-FIX (Codex P3 r4, minor point): the 13 identifiers of r3 and the five that were not injected (written as literals
# here, not read from the tool they judge; their exact match with CAPTURE_ALTERATIONS is checked below).
P3_ALTERATION_IDS = [4719, 1101, 1102, 1100, 1104, 1105, 4715, 4817, 4902, 4906, 4907, 4912, 4612,
                     1108, 4904, 4905, 5025, 5034]


@pytest.mark.parametrize("event_id", P3_ALTERATION_IDS)
def test_r3_p3_an_audit_change_or_a_capture_loss_in_the_range_fails(tmp_path, monkeypatch, event_id):
    """Codex W7 r3 (1): audit switched off and on again, the log cleared, events dropped by the transport: the record
    sequence stays continuous, so only the event itself can tell; any of them in the range fails P3. P3-FIX (Codex P3
    r4, minor point): every identifier of CAPTURE_ALTERATIONS is injected, the five last ones included (the Eventlog
    error 1108, the registration and unregistration of a security event source 4904/4905, the stop of the firewall
    service 5025 and of its driver 5034)."""
    run, windows, error = _p3(tmp_path, monkeypatch, hooks={"refusal-semantic": lambda w: w.append(event_id)})
    assert error and "capture intact" in error and f"event {event_id}" in error, error
    assert _restored(run, windows)


def test_r3_p3_an_attempt_read_after_the_second_witness_fails(tmp_path, monkeypatch):
    """Codex W7 r3 (1): an attempt whose record id is past the second witness, already present in a reading, is an
    attempt (no exclusion by record id)."""
    run, windows, error = _p3(tmp_path, monkeypatch, hooks={"witness-2": lambda w: w.append(5157, PY_DEVICE, pid=77)})
    assert error and "no outbound attempt" in error and FAKE_PY.replace("\\", "\\\\") in error, error
    assert run.report["gates"]["P3"]["barrier"]["attempts"][0]["id"] > run.report["gates"]["P3"]["barrier"]["witness_ids"][1]


@pytest.mark.parametrize("hook", ["witness-2", "refusal-semantic"])
def test_r3_p3_an_incomplete_range_fails_wherever_the_gap(tmp_path, monkeypatch, hook):
    """complete is false: a missing record after the second witness (beyond the old range) or before it."""
    def gap(w):
        w.skip()
        w.append(4624)
    run, windows, error = _p3(tmp_path, monkeypatch, hooks={hook: gap})
    assert error and "not complete" in error, error
    assert run.report["gates"]["P3"]["capture"]["complete"] is False


@pytest.mark.parametrize("moment, setting", [("refusal-template-apply", "Success and Failure"),
                                             ("witness-2", "No Auditing")])
def test_r3_p3_the_audit_changed_between_two_readings_fails(tmp_path, monkeypatch, moment, setting):
    """The audit read again before the first witness and after the last one must be the one the gate posed, even
    without any event telling of the change."""
    def change(w):
        w.audit[FPC] = setting
    run, windows, error = _p3(tmp_path, monkeypatch, hooks={moment: change})
    assert error and "capture intact" in error and "the gate posed 'Failure'" in error, error
    assert _restored(run, windows)


def test_r3_p3_an_unknown_path_with_a_watched_name_is_an_anomaly(tmp_path, monkeypatch):
    other = r"\device\harddiskvolume3\elsewhere\python.exe"
    run, windows, error = _p3(tmp_path, monkeypatch, hooks={"refusal-semantic": lambda w: w.append(5157, other)})
    assert error and "has the name of a watched executable" in error, error


@pytest.mark.parametrize("given, real, long, reparse", [
    (r"C:\mos-w7\QUAL-P~1\uv-python\python.exe", PY_DEVICE, FAKE_PY, []),                         # 8.3 alias
    (r"C:\mos-w7\link\uv-python\python.exe", PY_DEVICE, r"C:\mos-w7\link\uv-python\python.exe",
     [r"C:\mos-w7\link"]),                                                                           # junction
])
def test_r3_p3_an_executable_under_an_alias_is_refused(tmp_path, monkeypatch, given, real, long, reparse):
    """Codex W7 r3 (3): the rule on an 8.3 alias or through a junction would not match the audited application path;
    an attempt logged under the real path must not pass as unrelated: the gate refuses the form itself."""
    run, windows, error = _p3(tmp_path, monkeypatch, python=given, real={given: real}, long={given: long},
                              reparse={given: reparse},
                              hooks={"refusal-semantic": lambda w: w.append(5157, real, pid=78)})
    assert error and "identity of the watched executables" in error, error
    assert windows.audit == windows.initial


@pytest.mark.parametrize("job, processes", [
    ({"active": 1, "total": 6, "terminated": 5, "pids": [4242]}, None),                 # a preview's child still alive
    (None, [{"pid": 4242, "exe": "uv.exe", "image": _REAL_DEVICE_PATH(FAKE_UV, FAKE_DEVICES)}]),   # out of the job
    (None, [{"pid": 4243, "exe": "python.exe", "image": None}]),                       # unopenable, watched name
])
def test_r3_p3_the_closure_must_be_effective_before_the_first_witness(tmp_path, monkeypatch, job, processes):
    run, windows, error = _p3(tmp_path, monkeypatch, job=job, processes=processes)
    assert error and "effective closure" in error, error
    assert _restored(run, windows)


@pytest.mark.parametrize("fail, expected", [
    (["firewall-off"], ["firewall_off"]),
    (["firewall-off", "audit-set-after-firewall-off"], ["firewall_off", "audit restore"]),
    (["firewall-off", "refusal-semantic"], ["refusal-semantic", "firewall_off"]),
])
def test_r3_p3_the_audit_is_restored_even_if_removing_the_rules_fails(tmp_path, monkeypatch, fail, expected):
    """Codex W7 r3 (2): firewall_off raising no longer short-circuits the restoration of the audit (restored and read
    back), and every error is reported (the gate's own, the rules', the audit's)."""
    run, windows, error = _p3(tmp_path, monkeypatch, fail=fail)
    assert windows.firewall_off_called and error
    restores = [c for c in windows.calls if c.startswith("auditpol-restore")]
    assert restores, "the audit restoration was never attempted"
    if "audit-set-after-firewall-off" not in fail:
        assert windows.audit == windows.initial and run.report["gates"]["P3"]["audit_restored"] == windows.initial
    assert all(e in error for e in expected), error


def test_p3fix_every_judged_alteration_is_injected():
    """P3-FIX (Codex P3 r4): the injections of P3 cover every identifier the capture judges, none more, none less."""
    assert sorted(P3_ALTERATION_IDS) == sorted(wc.CAPTURE_ALTERATIONS) and len(set(P3_ALTERATION_IDS)) == 18


# ---------------------------------------------------------------- P3-FIX (Codex P3 r4): removal of the firewall rules
# Neither PowerShell nor the NetSecurity module exist here: ``FirewallPowerShell`` executes the SUBSET of PowerShell the
# removal scripts use (statements on ; and new lines, try/catch/finally, if, assignments, @(...), pipelines with
# Where-Object, -eq/-like/-gt/-or, throw, exit) with the error semantics that decide the verdict: a non-terminating
# error (the CIM provider's) only stops under the Stop action (-ErrorAction, else $ErrorActionPreference), a terminating
# one goes to the nearest catch, finally always runs, an uncaught terminating error exits 1, the end of the script exits
# 0. Get-NetFirewallRule -Group answers "no object found" as an error when none matches, as the real cmdlet does. Any
# other construct is refused (AssertionError): the simulation never guesses. The real cmdlets run in the windows-cell
# trial (P3 of the gate under powershell.exe 5.1, the fallback step under pwsh 7).
P3_GROUP = "memory-os-w7-p3"
P3_WORKFLOW_STEP = "Remove C:\\mos-w7 and the P3 firewall rules"
P3_ROOT = "C:\\mos-w7"


def _p3_rule(i, group=P3_GROUP):
    return {"Name": f"{{p3-{i}}}", "DisplayName": f"{group}-{i}", "Group": group}


class _Terminating(Exception):
    pass


class _Exit(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _split_top(text, separators):
    """``text`` cut on ``separators`` outside quotes, parentheses and braces."""
    parts, current, depth, quote = [], [], 0, None
    for ch in text:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
        elif depth == 0 and ch in separators:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    assert depth == 0 and quote is None, f"unbalanced PowerShell: {text!r}"
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _group_at(text, start):
    """The inside of the group (parenthesis or brace) opening at ``text[start]``, and the index after it."""
    opening = text[start]
    closing = {"(": ")", "{": "}"}[opening]
    depth, quote = 0, None
    for i in range(start, len(text)):
        ch = text[i]
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
            if depth == 0:
                assert ch == closing, text
                return text[start + 1:i], i + 1
    raise AssertionError(f"unclosed group: {text!r}")


class FirewallPowerShell:
    """The firewall of a Windows host and the PowerShell subset of the removal scripts (see above).

    ``rules``: the rules of PersistentStore (the write store); ``active_only``: rules seen in ActiveStore only (the
    effective policy, e.g. from another store); ``faults``: ``(cmdlet, store, phase)`` triples, each call of ``cmdlet``
    on ``store`` in ``phase`` ("before" or "after" the first Remove-NetFirewallRule, or "any") emits a NON-terminating
    CIM error and returns nothing (a failed removal removes nothing); ``paths``: what Test-Path finds."""

    SWITCHES = {"-Recurse", "-Force"}

    def __init__(self, rules=(), active_only=(), faults=(), paths=(), preference="Continue"):
        self.persistent = [dict(r) for r in rules]
        self.active_only = [dict(r) for r in active_only]
        self.faults, self.paths = set(faults), set(paths)
        self.vars = {"ErrorActionPreference": preference}
        self.calls, self.errors, self.silenced, self.active_writes, self.removed = [], [], [], [], False

    def run(self, script):
        try:
            self.block("\n".join(line for line in script.splitlines() if not line.strip().startswith("#")))
        except _Exit as exc:
            return exc.code
        except _Terminating as exc:
            self.errors.append(f"uncaught: {exc}")
            return 1
        return 0

    # errors
    def error(self, action, message):
        if str(action).lower() == "stop":
            raise _Terminating(message)
        (self.silenced if str(action).lower() == "silentlycontinue" else self.errors).append(message)

    # statements
    def block(self, text):
        for statement in _split_top(text, ";\n"):
            self.statement(statement)

    def statement(self, text):
        if re.match(r"try\s*\{", text):
            body, end = _group_at(text, text.index("{"))
            catch = final = None
            rest = text[end:].strip()
            if rest.startswith("catch"):
                catch, used = _group_at(rest, rest.index("{"))
                rest = rest[used:].strip()
            if rest.startswith("finally"):
                final, used = _group_at(rest, rest.index("{"))
                rest = rest[used:].strip()
            assert not rest and (catch is not None or final is not None), f"unsupported try: {text!r}"
            try:
                try:
                    self.block(body)
                except _Terminating as exc:
                    if catch is None:
                        raise
                    self.vars["_"] = str(exc)
                    self.block(catch)
            finally:
                if final is not None:
                    self.block(final)
        elif re.match(r"if\s*\(", text):
            condition, end = _group_at(text, text.index("("))
            rest = text[end:].strip()
            body, used = _group_at(rest, rest.index("{"))
            assert rest.startswith("{") and not rest[used:].strip(), f"unsupported if: {text!r}"
            if self.condition(condition):
                self.block(body)
        elif match := re.fullmatch(r"\$(\w+)\s*=\s*(.+)", text, re.S):
            self.vars[match.group(1)] = self.expression(match.group(2).strip())
        elif match := re.fullmatch(r"exit\s+(\d+)", text):
            raise _Exit(int(match.group(1)))
        elif text.startswith("throw"):
            raise _Terminating(text[len("throw"):].strip())
        else:
            self.pipeline(text)

    # expressions
    def expression(self, text):
        if text.startswith("@(") and _group_at(text, 1)[1] == len(text):
            return list(self.pipeline(_group_at(text, 1)[0]))
        if text[0] in "'\"" or re.fullmatch(r"\d+", text):
            return self.value(text)
        return self.pipeline(text)

    def value(self, token):
        if token[0] in "'\"":
            assert token[-1] == token[0], token
            return token[1:-1]
        if re.fullmatch(r"\d+", token):
            return int(token)
        if match := re.fullmatch(r"\$(\w+)\.(\w+)", token):
            held = self.vars[match.group(1)]
            if match.group(2) == "Count":
                return len(held)
            items = [item[match.group(2)] for item in held]
            return items[0] if len(items) == 1 else items
        if match := re.fullmatch(r"\$(\w+)", token):
            return self.vars[match.group(1)]
        assert re.fullmatch(r"[\w.-]+", token), f"unsupported value: {token!r}"
        return token

    def condition(self, text):
        alternatives, current = [], []
        for token in _split_top(text, " \t\n"):
            if token.lower() == "-or":
                alternatives.append(current)
                current = []
            else:
                current.append(token)
        alternatives.append(current)
        return any(self.comparison(tokens) for tokens in alternatives)

    def comparison(self, tokens):
        if len(tokens) == 3 and tokens[1].lower() in ("-gt", "-eq", "-ne"):
            left, right = self.value(tokens[0]), self.value(tokens[2])
            return {"-gt": left > right, "-eq": left == right, "-ne": left != right}[tokens[1].lower()]
        if len(tokens) == 1 and tokens[0].startswith("("):
            return bool(self.pipeline(_group_at(tokens[0], 0)[0]))
        return bool(self.pipeline(" ".join(tokens)))

    def predicate(self, text, rule):
        def one(tokens):
            assert len(tokens) == 3 and tokens[0].startswith("$_."), f"unsupported predicate: {text!r}"
            left, operator, right = str(rule.get(tokens[0][3:], "")), tokens[1].lower(), self.value(tokens[2])
            if operator == "-eq":
                return left.lower() == right.lower()
            assert operator == "-like", f"unsupported predicate: {text!r}"
            return re.fullmatch(re.escape(right.lower()).replace(r"\*", ".*"), left.lower()) is not None
        alternatives, current = [], []
        for token in _split_top(text, " \t\n"):
            if token.lower() == "-or":
                alternatives.append(current)
                current = []
            else:
                current.append(token)
        alternatives.append(current)
        return any(one(tokens) for tokens in alternatives)

    def pipeline(self, text):
        segments = _split_top(text, "|")
        out = self.command(segments[0])
        for segment in segments[1:]:
            match = re.fullmatch(r"Where-Object\s*\{(.*)\}", segment, re.S)
            assert match, f"unsupported pipeline segment: {segment!r}"
            out = [rule for rule in out if self.predicate(match.group(1), rule)]
        return out

    # the cmdlets
    def command(self, text):
        tokens = _split_top(text, " \t\n")
        name, params, positional, i = tokens[0], {}, [], 1
        while i < len(tokens):
            token = tokens[i]
            if token in self.SWITCHES:
                params[token[1:]] = True
                i += 1
            elif re.fullmatch(r"-[A-Za-z]+", token):
                params[token[1:]] = self.value(tokens[i + 1])
                i += 2
            else:
                positional.append(token)
                i += 1
        action = params.get("ErrorAction", self.vars["ErrorActionPreference"])
        store = params.get("PolicyStore", "PersistentStore")
        phase = "after" if self.removed else "before"
        faulty = any((name, store, p) in self.faults for p in (phase, "any"))
        if name == "Get-NetFirewallRule":
            self.calls.append((name, store, phase))
            if faulty:
                self.error(action, f"Get-NetFirewallRule: CIM error on {store} (non-terminating, injected)")
                return []
            rules = [dict(r) for r in (self.persistent if store == "PersistentStore"
                                       else self.persistent + self.active_only)]
            if "Group" in params:
                rules = [r for r in rules if r["Group"] == params["Group"]]
                if not rules:
                    self.error(action, f"No MSFT_NetFirewallRule objects found with property 'Group' equal to "
                                       f"'{params['Group']}'")
            return rules
        if name == "Remove-NetFirewallRule":
            self.calls.append((name, store, phase))
            self.removed = True
            if store != "PersistentStore":
                self.active_writes.append(text)
                self.error(action, f"Remove-NetFirewallRule on {store}: not the write store")
                return []
            if faulty:
                self.error(action, "Remove-NetFirewallRule: CIM error (non-terminating, injected)")
                return []
            names = params.get("Name")
            names = {names} if isinstance(names, str) else set(names or ())
            targets = [r for r in self.persistent if r["Name"] in names or r["Group"] == params.get("Group")]
            if not targets:
                self.error(action, "No MSFT_NetFirewallRule objects found")
            self.persistent = [r for r in self.persistent if r not in targets]
            return []
        if name == "Test-Path":
            return [self.value(positional[0]) in self.paths]
        if name == "Remove-Item":
            self.calls.append((name, self.value(positional[-1]), phase))
            self.paths.discard(self.value(positional[-1]))
            return []
        if name == "Write-Error":
            self.error(action, f"Write-Error: {self.vars.get('_')}")
            return []
        if name in ("Write-Output", "Write-Host"):
            return []
        raise AssertionError(f"unsupported command: {text!r}")


def _gate_firewall_off_script():
    """The script ``Run.firewall_off`` hands to PowerShell, and the exit codes it accepts."""
    seen = []
    wc.Run.firewall_off(types.SimpleNamespace(powershell=lambda name, script, **kw: seen.append((name, script, kw))
                                              or (0, "")))
    assert len(seen) == 1 and seen[0][0] == "firewall-off", seen
    return seen[0][1], seen[0][2].get("expect", (0,))


def _workflow_fallback_script():
    """The run block of the fallback step of windows-cell.yml, as GitHub runs it under ``shell: pwsh`` (the script
    is preceded by ``$ErrorActionPreference = 'stop'``)."""
    lines = WORKFLOW.read_text(encoding="utf-8").split("\n")
    start = lines.index(f"      - name: {P3_WORKFLOW_STEP}")
    run = next(i for i in range(start + 1, len(lines)) if lines[i] == "        run: |")
    assert all(not lines[i].startswith("      - ") for i in range(start + 1, run)), "run of another step"
    body = []
    for line in lines[run + 1:]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "$ErrorActionPreference = 'stop'\n" + "\n".join(body)


P3_FAULTS = {
    # a non-terminating CIM error on the removal AND on the reading of the write store (the case of Codex P3 r4)
    "remove-and-reread": {("Remove-NetFirewallRule", "PersistentStore", "any"),
                          ("Get-NetFirewallRule", "PersistentStore", "after")},
    "reread-persistent": {("Get-NetFirewallRule", "PersistentStore", "after")},
    "reread-active": {("Get-NetFirewallRule", "ActiveStore", "any")},
    "listing": {("Get-NetFirewallRule", "PersistentStore", "before")},
}


def _p3_scripts():
    return {"gate": _gate_firewall_off_script()[0], "workflow": _workflow_fallback_script()}


@pytest.mark.parametrize("where", ["gate", "workflow"])
@pytest.mark.parametrize("fault", sorted(P3_FAULTS))
def test_p3fix_a_non_terminating_cim_error_fails_the_removal(where, fault):
    """Codex P3 r4 (blocking): a non-terminating error of the CIM provider while listing, removing or reading again
    is a failure (exit 1), never "no rule left"; ActiveStore is never written; the fallback step still removes the
    root C:\\mos-w7."""
    shell = FirewallPowerShell(rules=[_p3_rule(0), _p3_rule(1)], faults=P3_FAULTS[fault], paths={P3_ROOT})
    rc = shell.run(_p3_scripts()[where])
    assert rc == 1, (rc, shell.calls, shell.errors, shell.silenced)
    assert any("CIM error" in e for e in shell.errors), shell.errors
    assert not shell.active_writes and not shell.silenced, (shell.active_writes, shell.silenced)
    if where == "workflow":
        assert P3_ROOT not in shell.paths, shell.calls


@pytest.mark.parametrize("where", ["gate", "workflow"])
@pytest.mark.parametrize("left", ["active-only", "persistent-survives"])
def test_p3fix_a_rule_left_in_either_store_fails(where, left):
    """A rule of the group still in the EFFECTIVE policy (ActiveStore) only, or still in the write store after a
    removal that reported nothing, fails: both stores are read again, ActiveStore read only."""
    if left == "active-only":
        shell = FirewallPowerShell(active_only=[_p3_rule(9)], paths={P3_ROOT})
    else:   # Remove-NetFirewallRule reports no error, yet the rule is still in the write store
        shell = FirewallPowerShell(rules=[_p3_rule(0)], paths={P3_ROOT})
        command = shell.command

        def sticky(text):
            kept = list(shell.persistent)
            out = command(text)
            if text.startswith("Remove-NetFirewallRule"):
                shell.persistent = kept
            return out
        shell.command = sticky
    rc = shell.run(_p3_scripts()[where])
    assert rc == 1 and any("left after their removal" in e for e in shell.errors), (rc, shell.errors, shell.calls)
    assert ("Get-NetFirewallRule", "ActiveStore", "after" if left != "active-only" else "before") in shell.calls
    assert not shell.active_writes and not shell.silenced
    if where == "workflow":
        assert P3_ROOT not in shell.paths


@pytest.mark.parametrize("where", ["gate", "workflow"])
def test_p3fix_an_empty_listing_is_a_success_and_the_rules_are_removed(where):
    """A successful empty listing is a legitimate "no rule" (exit 0, nothing removed, both stores read again); with
    rules, they are removed from PersistentStore only, then both stores read again are empty (exit 0)."""
    shell = FirewallPowerShell(paths={P3_ROOT})
    assert shell.run(_p3_scripts()[where]) == 0, (shell.errors, shell.calls)
    assert [c[0] for c in shell.calls if c[0] != "Remove-Item"] == ["Get-NetFirewallRule"] * 3, shell.calls
    assert {c[1] for c in shell.calls if c[0] == "Get-NetFirewallRule"} == {"PersistentStore", "ActiveStore"}
    assert not shell.errors and not shell.silenced and not shell.active_writes
    other = {"Name": "{other}", "DisplayName": "Core Networking", "Group": "@FirewallAPI.dll,-25000"}
    shell = FirewallPowerShell(rules=[_p3_rule(0), _p3_rule(1), other, {**_p3_rule(2), "Group": ""}],
                               paths={P3_ROOT})
    assert shell.run(_p3_scripts()[where]) == 0, (shell.errors, shell.calls)
    assert shell.persistent == [other] and not shell.errors and not shell.silenced and not shell.active_writes
    assert [c[:2] for c in shell.calls if c[0] != "Remove-Item"] == [
        ("Get-NetFirewallRule", "PersistentStore"), ("Remove-NetFirewallRule", "PersistentStore"),
        ("Get-NetFirewallRule", "PersistentStore"), ("Get-NetFirewallRule", "ActiveStore")], shell.calls
    if where == "workflow":
        assert P3_ROOT not in shell.paths


def test_p3fix_the_scripts_have_the_specified_form():
    """Romain's specification (2026-12-05): no SilentlyContinue anywhere in the tool nor in the workflow; the removal
    runs under $ErrorActionPreference = 'Stop' in a try whose catch writes the error and exits 1; every firewall cmdlet
    has -ErrorAction Stop; the listing is an array; Remove-NetFirewallRule only on PersistentStore; ActiveStore read."""
    assert "SilentlyContinue" not in (TOOLS / "windows_cell.py").read_text(encoding="utf-8")
    assert "SilentlyContinue" not in WORKFLOW.read_text(encoding="utf-8")
    script, expect = _gate_firewall_off_script()
    assert expect == (0,)
    for where, text in _p3_scripts().items():
        body = text.split("\n", 1)[1] if where == "workflow" else text
        assert body.lstrip().startswith("$ErrorActionPreference = 'Stop'"), (where, body[:80])
        assert re.search(r"\}\s*catch\s*\{\s*Write-Error \$_ -ErrorAction Continue;\s*exit 1\s*\}\s*$", body), where
        calls = re.findall(r"(?:Get|Remove)-NetFirewallRule[^|;)}\n]*", body)
        assert len(calls) == 4 and all("-ErrorAction Stop" in c for c in calls), (where, calls)
        assert all("-PolicyStore PersistentStore" in c for c in calls if c.startswith("Remove")), (where, calls)
        assert "@(Get-NetFirewallRule -PolicyStore PersistentStore -ErrorAction Stop |" in body
        assert "@(Get-NetFirewallRule -PolicyStore ActiveStore -ErrorAction Stop |" in body
        assert "if ($local.Count -gt 0) { Remove-NetFirewallRule" in body


@pytest.mark.parametrize("fault", sorted(P3_FAULTS))
def test_p3fix_p3_fails_and_restores_the_audit_when_the_removal_errs(tmp_path, monkeypatch, fault):
    """Run.p3 itself: the non-terminating CIM error makes firewall-off exit 1, its step raises (expect 0), P3 fails
    with the error named, and the audit is still restored and read back (both errors kept, failed overall)."""
    shell = FirewallPowerShell(faults=P3_FAULTS[fault])
    run, windows, error = _p3(tmp_path, monkeypatch, firewall=shell)
    assert windows.firewall_off_called and error and "firewall_off" in error and "exited 1" in error, error
    assert [c for c in windows.calls if c.startswith("auditpol-restore")], windows.calls
    assert windows.audit == windows.initial and run.report["gates"]["P3"]["audit_restored"] == windows.initial
    assert run.report["gates"]["P3"]["cleanup_errors"] and not shell.active_writes


def test_p3fix_p3_passes_when_the_rules_are_removed_and_read_back(tmp_path, monkeypatch):
    """The same simulated removal without fault: the declared rules are removed, both stores read back, P3 passes."""
    shell = FirewallPowerShell()
    run, windows, error = _p3(tmp_path, monkeypatch, firewall=shell)
    gate = run.report["gates"]["P3"]
    assert error is None and all(c["ok"] for c in gate["checks"]), (error, shell.errors)
    assert shell.persistent == [] and ("Remove-NetFirewallRule", "PersistentStore", "before") in shell.calls
    assert ("Get-NetFirewallRule", "ActiveStore", "after") in shell.calls and _restored(run, windows)


def test_r3_the_capture_judgement_and_the_audit_settings():
    records, wfp, malformed = wc.parse_security_events(_plain_event(101, 4624) + _event(102, WIT[0])
                                                       + _plain_event(103, 1102, provider="Microsoft-Windows-Eventlog"))
    assert [r["event_id"] for r in records] == [4624, 5157, 1102] and len(wfp) == 1 and not malformed
    problems, summary = wc.capture_problems(records, malformed, start=100, end=103)
    assert summary["complete"] and [a["id"] for a in summary["alterations"]] == [103] and len(problems) == 1
    assert wc.capture_problems(records, [], start=100, end=104)[1]["complete"] is False
    assert wc.parse_security_events(_event(104, "curl.exe"))[2]                        # a 5157 not strictly one
    assert {1100, 1101, 1102, 1104, 1105, 4612, 4715, 4719, 4817, 4902, 4904, 4905, 4906, 4907,
            4912} <= set(wc.CAPTURE_ALTERATIONS)
    assert wc.audit_posed({FPC: "No Auditing", APC: "No Auditing", SI: "Success"}) == {
        FPC: "Failure", APC: "Success", SI: "Success and Failure"}
    assert wc.audit_posed({FPC: "Success", APC: "Success and Failure", SI: "Failure"}) == {
        FPC: "Success and Failure", APC: "Success and Failure", SI: "Success and Failure"}
    with pytest.raises(ValueError):
        wc.audit_posed({FPC: None, APC: "Success", SI: "Success"})


def test_r3_identity_and_closure_judgements_refuse_every_uncovered_form():
    given = r"C:\mos-w7\uv-python\python.exe"
    ok = {"file": {"final": r"\Device\HarddiskVolume3\mos-w7\uv-python\python.exe", "file_id": "1:2", "long": given,
                   "reparse": []}, "process": {"image": PY, "file_id": "1:2"}}
    devices = {"C:": r"\Device\HarddiskVolume3"}
    assert wc.identity_problems({given: ok}, devices) == []
    for bad in ({"file": {**ok["file"], "final": r"\Device\HarddiskVolume3\other\python.exe"}},
                {"file": {**ok["file"], "long": r"C:\MOS-W7~1\uv-python\python.exe"}},
                {"file": {**ok["file"], "reparse": [r"C:\mos-w7"]}},
                {"process": {**ok["process"], "file_id": "1:3"}},
                {"process": {**ok["process"], "image": r"\device\harddiskvolume3\x\python.exe"}}):
        assert wc.identity_problems({given: {**ok, **bad}}, devices), bad
    assert wc.identity_problems({r"E:\python.exe": ok}, devices)                       # drive unknown to QueryDosDevice
    job = {"active": 0, "total": 5, "pids": []}
    assert wc.closure_problems(job, [{"pid": 1, "exe": "x.exe", "image": None}], blocked={PY: "p"}, launched=5) == []
    assert wc.closure_problems({**job, "total": 4}, [{"pid": 1}], blocked={PY: "p"}, launched=5)
    assert wc.closure_problems(job, [], blocked={PY: "p"}, launched=5)                 # no inventory: no proof


def test_the_workflow_restores_the_audit_policy_whatever_happens():
    """Codex W7 r3 (2): saved before the gates, restored and verified in an always() step before the root is removed."""
    text = WORKFLOW.read_text(encoding="utf-8")
    gates = text.split("\n  windows-gates:\n", 1)[1].split("\n  windows-p1:\n", 1)[0]
    steps = re.split(r"\n      - ", gates)
    where = {key: next(i for i, step in enumerate(steps) if marker in step) for key, marker in (
        ("backup", "/backup /file:C:\\mos-w7\\"), ("gates", "windows_cell.py"),
        ("restore", "/restore /file:C:\\mos-w7\\"), ("remove", 'Remove-Item -Recurse -Force "C:\\mos-w7"'))}
    assert where["backup"] < where["gates"] < where["restore"] < where["remove"], where
    restore = steps[where["restore"]]
    assert "if: always()" in restore and "Compare-Object" in restore and 'throw "audit policy not restored"' in restore


def test_the_store_digest_reads_a_copy_and_names_the_identity(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    con = sqlite3.connect(store / "store.sqlite3")
    con.execute("CREATE TABLE store_metadata (key TEXT, value TEXT)")
    con.execute("INSERT INTO store_metadata VALUES ('metadata', ?)", (json.dumps({"store_instance_id": "s-1"}),))
    con.execute("CREATE TABLE items (id TEXT)")
    con.execute("INSERT INTO items VALUES ('a')")
    con.commit()
    con.close()
    raw = (store / "store.sqlite3").read_bytes()
    first = wc.store_digest(store)
    assert first["store_instance_id"] == "s-1" and first["tables"] == {"items": 1, "store_metadata": 1}
    assert (store / "store.sqlite3").read_bytes() == raw and sorted(p.name for p in store.iterdir()) == ["store.sqlite3"]
    con = sqlite3.connect(store / "store.sqlite3")
    con.execute("INSERT INTO items VALUES ('b')")
    con.commit()
    con.close()
    assert wc.store_digest(store)["logical_sha256"] != first["logical_sha256"]


def test_the_uninstall_judgement_admits_only_its_protocol():
    record = {"client": "vscode", "revoked": False}
    old = json.dumps({"stamp": "s", "records": [record]}).encode()
    revoked = json.dumps({"stamp": "s", "records": [{**record, "revoked": True, "revoked_by": "uninstall"}]}).encode()
    assert wc.revocation_only(old, revoked) and not wc.revocation_only(old, old)
    assert not wc.revocation_only(old, json.dumps({"stamp": "t", "records": [record]}).encode())
    before = {".copilot/mcp-config.json": "file:a", ".copilot": "dir", ".local/state/memory-os/quickstart/j.json": "file:j",
              "AppData/Roaming/x": "file:x"}
    after = {".local/state/memory-os/quickstart/j.json": "file:k", ".local/state/memory-os/uninstall/u.json": "file:u",
             "AppData/Roaming/x": "file:x"}
    unexpected = wc.uninstall_unexpected(before, after, created={".copilot/mcp-config.json"}, logs_prefix={},
                                         journals_ok=lambda rel: rel.endswith("j.json"))
    assert unexpected == []
    assert wc.uninstall_unexpected(before, {**after, "AppData/Roaming/x": "file:y"},
                                   created={".copilot/mcp-config.json"}, logs_prefix={},
                                   journals_ok=lambda rel: False)


def _small_store(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    con = sqlite3.connect(store / "store.sqlite3")
    con.execute("CREATE TABLE store_metadata (key TEXT, value TEXT)")
    con.execute("INSERT INTO store_metadata VALUES ('metadata', ?)", (json.dumps({"store_instance_id": "s-1"}),))
    con.execute("PRAGMA user_version = 8")
    con.commit()
    con.close()
    (store / "writer.lock").write_bytes(b"")
    return store


SCAN = {"backend": "sqlite", "facts_valid": 12, "forgotten_24h": 0, "live_total": 12, "malformed_lines": 0,
        "truncated_tail": False}
PRODUCT = {"mode": "product", "code": "readonly_open_unqualified_platform",
           "refused": "readonly_open_unqualified_platform: no lock-protected read-only open on Windows"}


def test_b2_offline_d10_judges_the_bytes_of_every_file_not_only_the_rows(tmp_path):
    """Codex W7 r1 (B2): a byte of writer.lock changed is a change, although every table row is the same."""
    store = _small_store(tmp_path)
    digest = wc.store_digest(store)
    expected = {"master_tables": digest["master_tables"], "user_version": digest["user_version"], "facts": 12}
    assert expected == {"master_tables": 1, "user_version": 8, "facts": 12}
    offline = {"mode": "ported-offline", "read": {"tables": 1, "user_version": 8}, "scan": dict(SCAN)}
    before = wc.physical_inventory(store)
    assert wc.offline_readonly_problems(before, wc.physical_inventory(store), PRODUCT, offline, expected) == []
    (store / "writer.lock").write_bytes(b"\x00")
    assert wc.store_digest(store)["logical_sha256"] == digest["logical_sha256"]          # rows unchanged...
    after = wc.physical_inventory(store)
    assert any("changed physically" in p for p in wc.offline_readonly_problems(before, after, PRODUCT, offline,
                                                                                 expected))  # ...bytes changed
    (store / "store.sqlite3-shm").write_bytes(b"")                                          # a file more
    assert any("writer.lock" in p and "shm" in p
               for p in wc.offline_readonly_problems(before, wc.physical_inventory(store), PRODUCT, offline, expected))


@pytest.mark.parametrize("product, offline, expected_problem", [
    ({**PRODUCT, "code": "writer_lock_missing"}, None, "the bail did not refuse"),
    ({"mode": "product", "read": {"tables": 1, "user_version": 8}}, None, "the bail did not refuse"),
    (PRODUCT, {"read": {"tables": 1, "user_version": 8}, "scan": {}}, "scan_sqlite"),
    (PRODUCT, {"read": {"tables": 1, "user_version": 8}, "scan": {**SCAN, "facts_valid": 11}}, "scan_sqlite"),
    (PRODUCT, {"read": {"tables": 2, "user_version": 8}, "scan": SCAN}, "offline read"),
    (PRODUCT, {"read": {}, "scan": SCAN}, "offline read"),
    (PRODUCT, {"error": "OSError", "scan": SCAN}, "offline read"),
])
def test_b2_offline_d10_needs_the_bail_and_the_expected_schema_and_data(tmp_path, product, offline,
                                                                        expected_problem):
    inventory = {"store.sqlite3": {"kind": "file", "size": 1, "sha256": "a"}}
    offline = offline or {"read": {"tables": 1, "user_version": 8}, "scan": SCAN}
    problems = wc.offline_readonly_problems(inventory, inventory, product, offline,
                                            {"master_tables": 1, "user_version": 8, "facts": 12})
    assert any(expected_problem in p for p in problems), problems


WRITER = {"exit": 0, "opened": {"pid": 7, "facts": 12}, "closed": {"facts": 12},
          "files_during": ["store.sqlite3", "store.sqlite3-shm", "store.sqlite3-wal", "writer.lock"]}
EXPECTED = {"master_tables": 15, "user_version": 8, "facts": 12}
READ = {"read": {"tables": 15, "user_version": 8}}
BUSY = {"refused": "store_busy_retry: …", "code": "store_busy_retry"}


def _attempt(result, before=True, after=True, within=True):
    return {"before": before, "result": result, "after": after, "seconds": 1.0, "within": within}


@pytest.mark.parametrize("attempts, writer, ok", [
    ([_attempt(READ)], WRITER, True),
    ([_attempt(BUSY), _attempt(BUSY), _attempt(READ)], WRITER, True),
    ([_attempt(BUSY)], WRITER, False),                                                  # a refusal alone never passes
    ([_attempt(BUSY)] * 20, WRITER, False),                                             # refusals up to the bound
    ([_attempt({"refused": "x", "code": "store_side_files_incomplete"})], WRITER, False),
    ([_attempt({"refused": "x", "code": "writer_lock_missing"})], WRITER, False),
    ([_attempt({"refused": "x", "code": "readonly_open_in_writer_process"})], WRITER, False),
    ([_attempt({"error": "OSError: …"})], WRITER, False),
    ([_attempt({})], WRITER, False),
    ([_attempt({"read": {"tables": 14, "user_version": 8}})], WRITER, False),
    ([_attempt(READ, after=False)], WRITER, False),                                     # writer gone during the read
    ([_attempt(READ, before=False)], WRITER, False),
    ([], WRITER, False),
    ([_attempt(READ)], {**WRITER, "files_during": ["store.sqlite3", "writer.lock"]}, False),
    ([_attempt(READ)], {**WRITER, "closed": None}, False),
    ([_attempt(READ)], {**WRITER, "exit": 1}, False),
    ([_attempt(BUSY)] * 21 + [_attempt(READ)], WRITER, False),                          # beyond the bound
    ([_attempt(READ, within=False)], WRITER, False),                                    # ended past the deadline
    ([_attempt(BUSY), _attempt(READ, within=False)], WRITER, False),
])
def test_b2_live_d10_passes_only_with_a_conforming_read_while_the_writer_lives(attempts, writer, ok):
    assert (wc.live_readonly_problems(attempts, EXPECTED, writer=writer) == []) is ok


def test_b2_the_live_attempts_retry_only_the_closed_refusals_within_the_bound():
    clock = iter(range(1000))
    calls = []

    def probe_of(results):
        results = iter(results)

        def probe(timeout):
            calls.append(timeout)
            return next(results)
        return probe

    attempts = wc.live_attempts(probe_of([BUSY] * 100), lambda: True, clock=lambda: next(clock), pause=lambda: None,
                                max_seconds=10_000)
    assert len(attempts) == wc.LIVE_READONLY_ATTEMPTS and all(a["result"] == BUSY for a in attempts)
    assert wc.live_readonly_problems(attempts, EXPECTED, writer=WRITER)                  # refusals only: failure
    attempts = wc.live_attempts(probe_of([BUSY, READ, BUSY]), lambda: True, clock=lambda: 0, pause=lambda: None)
    assert [a["result"] for a in attempts] == [BUSY, READ]                              # stops at the first read
    attempts = wc.live_attempts(probe_of([{"code": "writer_lock_missing", "refused": "x"}, READ]), lambda: True,
                                clock=lambda: 0, pause=lambda: None)
    assert len(attempts) == 1                                                           # never retried


def test_b2_the_live_deadline_is_given_to_the_probe_and_checked_after_it():
    """Codex W7 r3 (4): the probe receives min(what remains, its bound); a read that ENDS past the deadline does not
    count; the duration of every attempt is recorded."""
    def run(results, times):
        timeouts, results, times = [], iter(results), iter(times)

        def probe(timeout):
            timeouts.append(timeout)
            return next(results)
        attempts = wc.live_attempts(probe, lambda: True, clock=lambda: next(times), pause=lambda: None)
        return attempts, timeouts

    # began 0; remaining at 0 -> 60; the read opens at 0 and ends at 70: late, it never counts
    attempts, timeouts = run([READ], [0, 0, 0, 70])
    assert timeouts == [60.0] and attempts[0]["within"] is False and attempts[0]["seconds"] == 70
    assert wc.live_readonly_problems(attempts, EXPECTED, writer=WRITER)
    # a refusal ended at 10, then 45 s remain at 15: the probe is given 45, the read ends at 20, within
    attempts, timeouts = run([BUSY, READ], [0, 0, 0, 10, 15, 15, 20])
    assert timeouts == [60.0, 45.0] and [a["within"] for a in attempts] == [True, True]
    assert wc.live_readonly_problems(attempts, EXPECTED, writer=WRITER) == []
    # nothing remains after the first refusal: no second probe
    attempts, timeouts = run([BUSY, READ], [0, 0, 0, 59, 61])
    assert timeouts == [60.0] and len(attempts) == 1
    given = []
    wc.live_attempts(lambda timeout: given.append(timeout) or READ, lambda: True, clock=lambda: 0, pause=lambda: None,
                     probe_seconds=5)
    assert given == [5]                                                                 # never beyond its own bound


def _apply(**changes):
    result = {"ok": True, "stamp": "20261202", "steps": {"service": {"created": False, "mode": "foreground"}},
              "responder": {"same_process": True, "identified": True}, "relay": {"connected": True},
              "foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                                  "active_processes": 0, "port": "free", "writer_lease": "free", "seconds": 0.2},
              "next_step": {"command": "memory-os-admin serve --profile lexical"},
              "doctor": [{"area": area, "status": "WARN" if area.startswith("connection:") else "PASS"}
                         for area in sorted(wc.P5W_DOCTOR_AREAS)]}
    result.update(changes)
    return result


@pytest.mark.parametrize("change", [
    {"doctor": None}, {"doctor": []}, {"doctor": "not a list"},
    {"doctor": [{"area": a, "status": "PASS"} for a in sorted(wc.P5W_DOCTOR_AREAS) if a != "token"]},
    {"doctor": [{"area": a, "status": "FAIL" if a == "token" else "PASS"} for a in sorted(wc.P5W_DOCTOR_AREAS)]},
    {"foreground_stop": {"event": "CTRL_C_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 0, "port": "free", "writer_lease": "free", "seconds": 0.2}},
    {"foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 1, "port": "free", "writer_lease": "free", "seconds": 0.2}},
    {"foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 0, "port": "free", "writer_lease": "held", "seconds": 0.2}},
    {"foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 0, "port": "free", "writer_lease": "free", "seconds": 9.0}},
    {"responder": {"same_process": True}}, {"relay": {}},
])
def test_b3_the_apply_needs_doctor_inventory_and_every_field_of_the_temporary_stop(change):
    assert wc.p5w_apply_problems(_apply(), bound=8.0) == []
    assert wc.p5w_apply_problems(_apply(**change), bound=8.0), change


HOST = {"console_window": True, "ready": True, "ready_payload": {"ready": True, "pid": 1, "version": "4.2.0",
                                                                 "commit": "c" * 40},
        "ready_profile": "lexical", "ready_unauthenticated": 401, "health_unauthenticated": 401,
        "uninstall_while_serving": {"rc": 1, "out": {"blocker_codes": ["uninstall_serve_running"]}},
        "exit_code": 0, "stop_seconds": 0.7, "port_listening_after_stop": False}


@pytest.mark.parametrize("change", [
    {"ready_unauthenticated": 200}, {"ready_unauthenticated": None}, {"health_unauthenticated": 200},
    {"ready_payload": {**HOST["ready_payload"], "commit": "d" * 40}},
    {"ready_payload": {**HOST["ready_payload"], "version": "4.3.0"}},
    {"exit_code": 3}, {"killed_at_the_end": True}, {"port_listening_after_stop": True},
    {"uninstall_while_serving": {"rc": 0, "out": {"blocker_codes": []}}},
])
def test_b3_serve_needs_a_private_ready_and_the_commit_of_the_run(change):
    assert wc.p5w_serve_problems(HOST, commit="c" * 40, version="4.2.0", bound=8.0) == []
    assert wc.p5w_serve_problems({**HOST, **change}, commit="c" * 40, version="4.2.0", bound=8.0), change
    assert wc.p5w_serve_problems(HOST, commit=None, version="4.2.0", bound=8.0)          # no commit to compare
    assert wc.p5w_serve_problems(HOST, commit="c" * 40, version="4.2.0", bound=8.0, signal_stop_exit=3)


def test_the_d12_control_must_fail_on_the_pywin32_import_itself():
    good = {"rc": 1, "err": "Traceback ...\nModuleNotFoundError: No module named 'win32api'"}
    assert wc.d12_control_problems(good) == []
    assert wc.d12_control_problems({"rc": 1, "err": "SyntaxError"})
    assert wc.d12_control_problems({"rc": 2, "err": good["err"]})


def test_p8bw_readers_need_both_moments_and_the_five_comparisons():
    full = {key: True for key in wc.P8BW_SAME_KEYS}
    assert wc.p8bw_same_problems({"opened": full, "restored": full}) == []
    for bad in ({}, None, {"opened": full}, {"opened": {}, "restored": full},
                {"opened": {**full, "marker": False}, "restored": full},
                {"opened": {k: v for k, v in full.items() if k != "facts"}, "restored": full}):
        assert wc.p8bw_same_problems(bad), bad


def test_free_ports_are_never_the_production_ones():
    assert all(wc.free_port() not in wc.FORBIDDEN_PORTS for _ in range(20))


# ---------------------------------------------------------------- helpers run on Windows: their form
@pytest.mark.parametrize("name", ["windows_console_host", "windows_relay_case", "windows_cell", "p8bw_worker",
                                  "p8bw_create", "p1_marker_plugin"])
def test_no_helper_ever_stops_a_process_with_terminate(name):
    """D11/P5W/P7: a stop is CTRL_BREAK_EVENT; ``terminate()`` (TerminateProcess on Windows) is never called."""
    tree = ast.parse((TOOLS / f"{name}.py").read_text(encoding="utf-8"))
    calls = [node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute)]
    assert "terminate" not in calls


def test_the_token_is_only_ever_an_authorization_header():
    """P5W/P7: the token is read from the product's file and only put in the Authorization header: no print, no
    argument, no write of it anywhere."""
    for name in ("windows_console_host", "windows_relay_case"):
        text = (TOOLS / f"{name}.py").read_text(encoding="utf-8")
        assert "Bearer " in text
        tree = ast.parse(text)
        printed = [ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Call)
                   and isinstance(node.func, ast.Name) and node.func.id == "print"]
        assert all("token" not in call for call in printed), printed
    assert "token" not in json.dumps(wc.P5W_CLIENT_FILES)


def test_p8bw_admits_only_the_published_430_wheel():    # 4.5.0: base 4.4.1; node name kept (P1 identifier)
    create = _load("p8bw_create")
    assert create.P8BW_WHEEL_441 == wc.P8BW_WHEEL_441
    assert wc.P8BW_WHEEL_441 == {"filename": "memory_os_ai-4.4.1-py3-none-any.whl", "version": "4.4.1",
                                 "sha256": "40e8964ad5269287da735344ce4125277b3ef4fd307ec29ac2a872d9141e77bb"}


def test_p8bw_sums_cover_every_file_but_themselves(tmp_path):
    create = _load("p8bw_create")
    (tmp_path / "store").mkdir()
    (tmp_path / "store/store.sqlite3").write_bytes(b"x")
    (tmp_path / "report.json").write_text("{}")
    (tmp_path / "SHA256SUMS").write_text("old")
    lines = create.sums_text(tmp_path).splitlines()
    assert [line.split("  ", 1)[1] for line in lines] == ["report.json", "store/store.sqlite3"]
    assert all(re.fullmatch(r"[0-9a-f]{64}  \S+", line) for line in lines)
