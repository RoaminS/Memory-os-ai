"""4.5.0, Lot 0 (decision D2): a push of a trial branch ``essai/4.5.0-rN`` deposits NO artifact, never qualifies, and its
jobs still receive what they need (``tools/qualify413/trial_ci.py``); on every other branch nothing changes.

The workflows are read line by line (stdlib, no YAML parser) and their conditions EVALUATED for a given ref, by a
reader that refuses any expression it does not know: a new step written another way fails here, never passes unseen.
"""
import ast
import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import warnings

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
ARTIFACT_WORKFLOWS = ("linux-cells.yml", "windows-cell.yml", "windows-dev.yml", "windows-task.yml")
TRIAL, FEATURE, QUALIFY = ("refs/heads/essai/4.5.0-r1", "refs/heads/feature/4.5.0", "refs/heads/qualify/4.5.0")


def load(name):
    spec = importlib.util.spec_from_file_location(f"trial450_{name}", ROOT / f"tools/qualify413/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


trial_ci = load("trial_ci")


def evaluate(expression: str, ref: str, event: str = "push"):
    """The value of a GitHub condition made of ``&&``, ``||``, ``!``, ``==``, ``!=``, strings, the status functions, the
    ref, the event and the identity of the repository; anything else is an error."""
    names = {"github.ref": ref, "github.event_name": event, "github.repository": "RoaminS/Memory-os-ai",
             "github.repository_id": "952458446", "github.repository_owner_id": "197639244", "inputs.qualify_x86_64": False}
    python, rest = [], expression.strip()
    while rest:
        match = re.match(r"\s+|'[^']*'|&&|\|\||==|!=|[!(),]|[A-Za-z_][\w.]*", rest)
        assert match, f"not understood: {rest!r} in {expression!r}"
        token, rest = match.group(0), rest[match.end():]
        if token.isspace():
            continue
        if token.startswith("'") or token in ("==", "!=", "(", ")", ","):
            python.append(token)
        else:
            python.append({"&&": "and", "||": "or", "!": "not", "always": "always", "cancelled": "cancelled",
                           "startsWith": "starts"}.get(token) or repr(names[token]))
    return eval(" ".join(python), {"__builtins__": {}}, {  # noqa: S307 - the tokens above only
        "always": lambda: True, "cancelled": lambda: False, "starts": lambda text, prefix: text.startswith(prefix)})


def condition(lines, indent):
    """The ``if:`` of a job or step (a key at ``indent``), without its ``${{ }}`` and its comment; None when absent."""
    found = [line for line in lines if re.match(rf" {{{indent}}}if:|{' ' * (indent - 2)}- if:", line)]
    assert len(found) <= 1, found
    if not found:
        return None
    text = re.sub(r"\s+#.*$", "", found[0].split("if:", 1)[1]).strip()
    return re.sub(r"^\$\{\{(.*)\}\}$", r"\1", text).strip()


def jobs(name):
    """{job: (condition of the job, [(condition, text) of each step])} of a workflow."""
    text = (WORKFLOWS / name).read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    out = {}
    for block in re.split(r"\n(?=  [\w-]+:\n)", "\n" + text):
        lines = [line for line in block.split("\n") if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            continue
        head, _, body = "\n".join(lines).partition("\n    steps:\n")
        steps = ["      - " + step for step in re.split(r"(?:^|\n)      - ", body) if step]
        out[lines[0].strip(" :")] = (condition(head.split("\n"), 4), [(condition(s.split("\n"), 8), s) for s in steps])
    return out


def runs(expression, ref, event="push"):
    return True if expression is None else bool(evaluate(expression, ref, event))


def active(name, ref, event="push"):
    """{job: the steps that run for ``ref`` (nothing failed, nothing cancelled)}; a job that does not run is absent."""
    return {job: [text for when, text in steps if runs(when, ref, event)]
            for job, (guard, steps) in jobs(name).items() if runs(guard, ref, event)}


def test_the_reader_sees_every_artifact_step_and_refuses_an_unknown_expression():
    for name in ARTIFACT_WORKFLOWS:
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        steps = [step for _, found in jobs(name).values() for _, step in found]
        for action in ("actions/upload-artifact@", "actions/download-artifact@"):
            assert sum(action in step for step in steps) == text.count("uses: " + action) > 0, (name, action)
    for path in WORKFLOWS.iterdir():                          # a workflow that starts to use artifacts must be listed above
        if path.suffix in (".yml", ".yaml") and path.name not in ARTIFACT_WORKFLOWS:
            assert "artifact@" not in path.read_text(encoding="utf-8"), path.name
    for unknown in ("hashFiles('x')", "github.actor == 'a'", "1 < 2", "contains(github.ref, 'essai')"):
        with pytest.raises((AssertionError, KeyError)):
            evaluate(unknown, TRIAL)


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
@pytest.mark.parametrize("name", ARTIFACT_WORKFLOWS)
def test_a_trial_branch_deposits_and_reads_no_artifact(name, event):
    for job, steps in active(name, TRIAL, event).items():
        assert [step for step in steps if "artifact@" in step or "actions/cache" in step] == [], job
    for job, (guard, steps) in jobs(name).items():                  # whatever the status functions say
        for when, step in steps:
            if "artifact@" in step:
                assert when and "!startsWith(github.ref, 'refs/heads/essai/')" in when and "||" not in when, (job, step)


@pytest.mark.parametrize("name, refs", [("linux-cells.yml", [FEATURE]), ("windows-cell.yml", [FEATURE, QUALIFY]),
                                        ("windows-dev.yml", [FEATURE]), ("windows-task.yml", [FEATURE])])
def test_the_other_branches_keep_every_artifact_step_and_run_nothing_of_a_trial(name, refs):
    for ref in refs:
        steps = [step for found in active(name, ref, "workflow_dispatch" if name == "linux-cells.yml" else "push").values()
                 for step in found]
        every = [step for job, (_, found) in jobs(name).items() for _, step in found
                 if "artifact@" in step and job != "qualify-x86_64"]               # on request only (an input, false here)
        assert [step for step in steps if "artifact@" in step] == every and every, ref
        assert not [step for step in steps if "trial_ci.py" in step or "Trial branch" in step], ref


def test_a_job_whose_download_is_skipped_builds_or_receives_the_same_directory_first():
    seen = 0
    for name in ARTIFACT_WORKFLOWS:
        for job, (guard, steps) in jobs(name).items():
            if not runs(guard, TRIAL) and job != "qualify-x86_64":
                assert (name, job) == ("linux-cells.yml", "tz-aggregate")     # the only job a trial skips, declared
                continue
            for index, (when, step) in enumerate(steps):
                if "actions/download-artifact@" not in step:
                    continue
                path = re.search(r"\n          path: (.+)", step)[1].replace("${{ runner.temp }}/", "$env:RUNNER_TEMP\\")
                made = [i for i, (cond, other) in enumerate(steps) if "trial_ci.py" in other and runs(cond, TRIAL)
                        and re.search(r'--output "?' + re.escape(path) + r'"?(\s|$)', other)]
                used = [i for i, (_, other) in enumerate(steps) if i not in made and "artifact@" not in other
                        and ("windows_cell.py" in other or "linux_cell.py" in other or "docker build" in other
                             or "w3-dist" in other or "l7-dist" in other)]
                assert len(made) == 1 and used and made[0] < min(used), (name, job, path)
                seen += 1
    assert seen == 10       # 5 Linux jobs, w7-dist twice and the P8-B-W store, w3-dist, l7-dist


REPORTS = {("linux-cells.yml", "qualify-arm64"): "report", ("linux-cells.yml", "qualify-x86_64"): "report",
           ("linux-cells.yml", "tz-matrix"): "tz-report", ("linux-cells.yml", "container-arm64"): "container-report",
           ("linux-cells.yml", "container-x86_64"): "container-report", ("windows-cell.yml", "windows-gates"): "report",
           ("windows-cell.yml", "windows-p1"): "report", ("windows-dev.yml", "windows-dev"): '"$env:RUNNER_TEMP\\w1-out"',
           ("windows-dev.yml", "w3-lock"): '"$env:RUNNER_TEMP\\w3-out"'}


def test_every_report_a_trial_cannot_keep_is_printed_even_after_a_failure():
    found = {}
    for name in ARTIFACT_WORKFLOWS:
        for job, (guard, steps) in jobs(name).items():
            for when, step in steps:
                if "trial_ci.py show" in step and runs(when, TRIAL):
                    assert when.startswith(("always() && ", "!cancelled() && ")) and (name, job) not in found
                    found[(name, job)] = re.search(r"trial_ci\.py show --input (\S+)$", step, re.M)[1]
    assert found == REPORTS


def test_a_trial_never_qualifies():
    text = (WORKFLOWS / "windows-cell.yml").read_text(encoding="utf-8")
    mode = re.search(r"\n  W7_MODE: \$\{\{ (.+) \}\}\n", text)[1]
    assert [evaluate(mode, ref) for ref in (TRIAL, FEATURE, QUALIFY)] == ["trial", "trial", "qualifying"]
    assert evaluate(mode, QUALIFY, "workflow_dispatch") == "trial"
    tool = (ROOT / "tools/qualify413/windows_cell.py").read_text(encoding="utf-8")
    assert 'rebuilt = self.dist / "TRIAL-BUILD.json"' in tool and trial_ci.MARKER == "TRIAL-BUILD.json"
    assert re.search(r'if rebuilt\.exists\(\):\n +if self\.mode != "trial":\n +raise Refused\(', tool)
    # the check never claims a Linux build for a distribution rebuilt in the Windows job
    assert re.search(r'REBUILT in this Windows job[^"]*"\n +if rebuilt\.exists\(\) else "one wheel and one sdist of the Linux', tool)


# ---------------------------------------------------------------- the tool
@pytest.mark.parametrize("ref", [None, "", FEATURE, QUALIFY, "refs/heads/main", "refs/tags/essai/4.5.0-r1", "essai/4.5.0-r1",
                                 "refs/heads/Essai/4.5.0-r1"])
def test_every_command_is_refused_outside_a_trial_branch(ref, tmp_path, capsys):
    environ = {"GITHUB_OUTPUT": str(tmp_path / "out"), **({} if ref is None else {"GITHUB_REF": ref})}
    for argv in (["dist", "--cpython", "3.11.18", "--output", str(tmp_path / "d")], ["pack", "--input", str(tmp_path)],
                 ["unpack", "--output", str(tmp_path / "u")], ["show", "--input", str(tmp_path)]):
        assert trial_ci.main(argv, environ) == 2
    assert list(tmp_path.iterdir()) == [] and "refused" in capsys.readouterr().err


def test_the_store_crosses_as_one_line_and_arrives_identical(tmp_path):
    store = tmp_path / "made"
    (store / "store").mkdir(parents=True)
    (store / "SHA256SUMS").write_text("x  store/store.sqlite3\n")
    (store / "store" / "store.sqlite3").write_bytes(os.urandom(4096))
    (store / "store" / "writer.lock").write_bytes(b"")
    output = tmp_path / "github-output"
    environ = {"GITHUB_REF": TRIAL, "GITHUB_OUTPUT": str(output)}
    assert trial_ci.main(["pack", "--input", str(store)], environ) == 0
    [line] = output.read_text().splitlines()
    name, _, value = line.partition("=")
    assert name == "store" and len(value) < trial_ci.OUTPUT_LIMIT < 32767
    assert trial_ci.main(["unpack", "--output", str(tmp_path / "got")], {**environ, "TRIAL_STORE": value}) == 0
    files = {p.relative_to(store): p.read_bytes() for p in store.rglob("*") if p.is_file()}
    assert {p.relative_to(tmp_path / "got"): p.read_bytes() for p in (tmp_path / "got").rglob("*") if p.is_file()} == files
    with pytest.raises(SystemExit):
        trial_ci.unpack(value, tmp_path / "got")                    # never over an existing directory
    (store / "big").write_bytes(os.urandom(40000))
    with pytest.raises(SystemExit, match="more than the"):
        trial_ci.pack(store)


@pytest.mark.parametrize("name", ["../out", "/abs", "a\\b", "C:x", "link", "a\rb", "a\nb", "a\x1bb", "a\x7fb"])
def test_an_unexpected_member_is_refused(name, tmp_path):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:xz") as tar:
        info = tarfile.TarInfo(name)
        if name == "link":
            info.type, info.linkname = tarfile.SYMTYPE, "/etc"
        tar.addfile(info, io.BytesIO(b""))
    with pytest.raises(SystemExit, match="unexpected member"):
        trial_ci.unpack(base64.b64encode(raw.getvalue()).decode(), tmp_path / "got")


def test_show_prints_failures_and_never_lets_a_line_act_as_a_command(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "a.log").write_text("::set-output name=x::y\nlast line\n")
    (tmp_path / "junit.xml").write_text('<testsuites><testsuite><testcase classname="c" name="ok"/><testcase classname="c" '
                                        'name="bad"><failure message="assert 1 == 2">trace</failure></testcase>'
                                        '</testsuite></testsuites>')
    lines = []
    assert trial_ci.show(tmp_path, lines.append) == 0
    text = "\n".join(lines)
    assert "2 cases: 2 played, 0 skipped, 1 failures or errors" in text and "FAILURE c::bad: assert 1 == 2\ntrace" in text
    text = text[text.index("::group::logs/a.log"):]
    token = re.search(r"^::stop-commands::([0-9a-f]{32})$", text, re.M)[1]
    assert text.index(f"::stop-commands::{token}") < text.index("::set-output") < text.index(f"\n::{token}::")
    assert trial_ci.show(tmp_path / "absent", lines.append) == 1


def as_read(data: str) -> str:
    """The data of a command, as GitHub decodes it."""
    return data.replace("%0D", "\r").replace("%0A", "\n").replace("%25", "%")


def commands(output: str) -> list:
    """The workflow commands the log of a job reads in ``output``, as its runner does: a line ends at CR or LF; ``::name
    properties::data`` at the start of a line (spaces before allowed), the legacy ``##[name]data`` anywhere in it; nothing
    between ``::stop-commands::TOKEN`` and ``::TOKEN::``. [(name, data unescaped)]."""
    found, stopped = [], None
    for line in re.split(r"\r\n|\r|\n", output):
        if stopped is not None:
            stopped = None if line.strip() == f"::{stopped}::" else stopped
            continue
        if line.lstrip().startswith("::") and "::" in line.lstrip()[2:]:
            head, _, data = line.lstrip()[2:].partition("::")
            data = as_read(data)
            found.append((head.split(" ")[0], data))
            stopped = data if head == "stop-commands" else None
        elif "##[" in line:
            found.append(("legacy", line))
    return found


HOSTILE = ["cr\r::add-mask::x.log", "lf\n::add-mask::x.log", "crlf\r\n::stop-commands::x.log", "pct%0A::add-mask::x.log",
           "::add-mask::x.log", "legacy##[add-mask]x.log", "pct%25.log", "vt\v::add-mask::x.log", "ff\f::add-mask::x.log",
           "nel\x85::add-mask::x.log", "ls\u2028::add-mask::x.log", "ps\u2029::add-mask::x.log", "esc\x1b[2K::add-mask::x.log"]


def test_a_value_is_logged_on_one_line_that_no_command_can_be_read_in():
    for value in HOSTILE + ["%0D%0A", "\r\n", "a#b"]:
        logged = trial_ci.logged(value)
        assert commands(f"x {logged}") == [] and logged.isprintable() and "#" not in logged and len(logged.splitlines()) == 1
        assert urllib.parse.unquote(logged) == value                 # nothing is lost: every escape is ``%XX`` of UTF-8


@pytest.mark.skipif(os.name == "nt", reason="a file name with CR, LF or ':' cannot be made on Windows")
def test_show_never_lets_a_file_name_act_as_a_command(tmp_path):
    """The review of v3 (Codex): a name was printed in ``::group::`` BEFORE ``stop-commands``: a LF then ``::add-mask::``
    made a command of it. Every name is shown, exactly, as the data of its group; the names of the final list too."""
    for name in HOSTILE:
        (tmp_path / name).write_text("::add-mask::inside\n")
    junit(tmp_path / "gate\n::add-mask::y.xml")                               # no case played: named at the end
    lines = []
    assert trial_ci.show(tmp_path, lines.append) == 1
    found = commands("\n".join(lines))
    groups = sorted(data for name, data in found if name == "group")
    assert {name for name, _ in found} == {"group", "endgroup", "stop-commands"}
    assert groups == sorted(as_read(trial_ci.logged(name)) + f" ({(tmp_path / name).stat().st_size} bytes)"
                            for name in [*HOSTILE, "gate\n::add-mask::y.xml"])
    assert "NO CASE PLAYED: gate%0A::add-mask::y.xml" in lines
    lines.clear()
    assert trial_ci.show(tmp_path / "absent\n::add-mask::z", lines.append) == 1
    assert commands("\n".join(lines)) == [] and lines == ["nothing to show in " + trial_ci.logged(tmp_path / "absent\n::add-mask::z")]
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "link\n::add-mask::w").symlink_to(tmp_path / "store")
    with pytest.raises(SystemExit) as caught:
        trial_ci.pack(tmp_path / "store")
    assert str(caught.value).startswith("refused: not a regular file") and commands(str(caught.value)) == []


def test_the_other_outputs_of_the_tool_carry_no_command(tmp_path, capsys):
    """What the programs of ``dist`` print (``git`` prints names of the repository), every refusal, every JSON line."""
    script = "import sys; print('::add-mask::a'); print('##[add-mask]b'); sys.stdout.write('c\\r::add-mask::c')"
    trial_ci._run([sys.executable, "-c", script, "lf\n::add-mask::d"])
    out = capsys.readouterr().out
    assert commands(out) == [("stop-commands", commands(out)[0][1])] and "::add-mask::a" in out and "%0A::add-mask::d" in out
    with pytest.raises(subprocess.CalledProcessError):
        trial_ci._run([sys.executable, "-c", "raise SystemExit(3)"])
    assert [name for name, _ in commands(capsys.readouterr().out)] == ["stop-commands"]
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:xz") as tar:
        tar.addfile(tarfile.TarInfo("m\n::add-mask::e"), io.BytesIO(b""))
    with pytest.raises(SystemExit) as caught:
        trial_ci.unpack(base64.b64encode(raw.getvalue()).decode(), tmp_path / "got")
    with pytest.raises(SystemExit) as fresh:
        trial_ci.unpack("", tmp_path)
    for message in (str(caught.value), str(fresh.value)):
        assert message.startswith("refused:") and commands(message) == []
    assert trial_ci.main(["show", "--input", str(tmp_path)], {"GITHUB_REF": "refs/heads/x\n::add-mask::f"}) == 2
    assert trial_ci.main(["unpack", "--output", str(tmp_path / "u")], {"GITHUB_REF": TRIAL, "TRIAL_STORE": base64.b64encode(
        tarball({"a##[add-mask]g": b""})).decode()}) == 0
    printed = capsys.readouterr()
    assert commands(printed.out + printed.err) == [] and "refused:" in printed.err


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="a file made unreadable by its mode: POSIX, not root")
def test_an_unreadable_file_is_shown_as_data_and_never_raises(tmp_path, capsys):
    """Internal review of v4: an unreadable ``x##[add-mask]secret.log`` made ``show`` raise; the traceback, path included,
    went to stderr unescaped. It is now said in the group of the file, between ``stop-commands``."""
    for name in ("x##[add-mask]secret.log", "x##[add-mask]secret.xml"):
        (tmp_path / name).write_text("<testsuites/>")
        (tmp_path / name).chmod(0)
    try:
        assert trial_ci.main(["show", "--input", str(tmp_path)], {"GITHUB_REF": TRIAL}) == 1      # the JUnit played nothing
    finally:
        for path in tmp_path.iterdir():
            path.chmod(0o600)
    printed = capsys.readouterr()
    assert [name for name, _ in commands(printed.out + "\n" + printed.err)] == ["group", "stop-commands", "endgroup"] * 2 + [
        "stop-commands"]
    assert printed.out.count("not readable") == 2 and printed.err == ""


def test_an_unexpected_error_is_refused_with_its_traceback_escaped(monkeypatch, capsys, tmp_path):
    def broken(directory, write=print):
        raise PermissionError(f"{directory}\n::add-mask::a\r##[add-mask]b")
    monkeypatch.setattr(trial_ci, "show", broken)
    assert trial_ci.main(["show", "--input", str(tmp_path / "x##[add-mask]c")], {"GITHUB_REF": TRIAL}) == 3
    printed = capsys.readouterr()
    assert commands(printed.out + printed.err) == [] and "refused: unexpected error" in printed.err
    assert all(line.startswith("| ") for line in printed.err.splitlines())


ENDS = {"LF": "\n", "CR": "\r", "CRLF": "\r\n", "VT": "\v", "FF": "\f", "NEL": "\x85", "U+2028": "\u2028", "nothing": ""}
TOOL = ROOT / "tools/qualify413/trial_ci.py"


def quiet(printed) -> None:
    """Nothing of ``printed`` is a command, and every line of stderr is one of ``said``."""
    assert commands(printed.out + "\n" + printed.err) == [] and "##[" not in printed.out + printed.err
    assert all(line.startswith("| ") for line in printed.err.splitlines()), printed.err


@pytest.mark.parametrize("end", sorted(ENDS))
def test_no_diagnostic_of_the_arguments_carries_a_command(end, capsys):
    """The review of v6 (Codex): ``main(["show", "--input", "rapport", "\\n::add-mask::preuve"])`` printed the argument as it is."""
    hostile = f"{ENDS[end]}::add-mask::preuve##[add-mask]b"
    for argv in (["show", "--input", "rapport", hostile], [hostile], ["show", f"--{hostile}"], ["show", f"--{hostile}=1"], ["show"],
                 ["dist", "--cpython", "x", "--outpu", hostile, hostile], ["show", "--input"], [], ["show", "--in" + hostile, "x"]):
        assert trial_ci.main(argv, {"GITHUB_REF": TRIAL}) == 2, argv
        printed = capsys.readouterr()
        quiet(printed)
        assert "refused:" in printed.err and "usage:" in printed.err and printed.out == ""
    assert trial_ci.main(["show", "--input", hostile], {"GITHUB_REF": TRIAL}) == 1                    # an accepted argument, shown
    quiet(capsys.readouterr())
    assert trial_ci.main(["show", "--input", "x"], {"GITHUB_REF": hostile}) == 2                      # the ref
    quiet(capsys.readouterr())
    for argv in (["--help"], ["show", "--help"]):
        assert trial_ci.main(argv, {}) == 0
        printed = capsys.readouterr()
        assert "usage: trial_ci.py" in printed.out and all(line.startswith("| ") for line in printed.out.splitlines())


@pytest.mark.parametrize("raised, code", [(SystemExit("x\n::add-mask::a"), 1), (SystemExit(("x\n::add-mask::a",)), 1), (SystemExit(4), 4),
                                          (SystemExit(), 0), (KeyboardInterrupt("\n::add-mask::a"), 130), (BrokenPipeError(32, "\n::add-mask::a"), 3),
                                          (GeneratorExit("\n::add-mask::a"), 3), (UnicodeEncodeError("a", "\n::add-mask::a", 0, 1, "b"), 3)])
def test_whatever_is_raised_ends_in_main_escaped(raised, code, monkeypatch, capsys):
    def broken(directory, write=print):
        warnings.simplefilter("always")
        warnings.warn("w\n::add-mask::w##[add-mask]")
        raise raised
    monkeypatch.setattr(trial_ci, "show", broken)
    assert trial_ci.main(["show", "--input", "x"], {"GITHUB_REF": TRIAL}) == code
    printed = capsys.readouterr()
    quiet(printed)
    assert "UserWarning: w" in printed.err


@pytest.mark.skipif(os.name == "nt", reason="a file name with a line end cannot be made on Windows")
@pytest.mark.parametrize("end", sorted(ENDS))
def test_the_real_process_prints_no_command_whatever_its_own_name_and_its_children(end, tmp_path):
    """The program run as the workflows do: its name in the usage and in a traceback, the stderr of a child, a closed pipe."""
    folder = tmp_path / "a/b"
    folder.mkdir(parents=True)
    tool = folder / f"x{ENDS[end]}::add-mask::p.py"
    shutil.copy(TOOL, tool)
    environ = {**os.environ, "GITHUB_REF": TRIAL, "RUNNER_TEMP": str(tmp_path / "t"), "PYTHONWARNINGS": "always"}
    child = tmp_path / "uv"
    child.write_text("#!/bin/sh\nprintf '\\n::add-mask::c\\n##[add-mask]d\\n' >&2; exit 7\n")
    child.chmod(0o700)
    environ.pop("GITHUB_OUTPUT", None)
    for argv, code in ((["show"], 2), (["pack", "--input", str(tmp_path / "absent")], 3),
                       (["dist", "--cpython", "x", "--uv", str(child), "--output", str(tmp_path / "o")], 3),
                       (["dist", "--cpython", "x", "--uv", str(tmp_path / "no\n::add-mask::uv"), "--output", str(tmp_path / "o")], 3)):
        done = subprocess.run([sys.executable, "-B", str(tool), *argv], env=environ, capture_output=True, cwd=tmp_path, timeout=120)
        out, err = done.stdout.decode(), done.stderr.decode()
        assert done.returncode == code, err
        assert {name for name, _ in commands(out)} <= {"stop-commands"} and commands(err) == [], out + err
        assert all(line.startswith("| ") for line in err.splitlines()), err
    (tmp_path / "big").mkdir()
    (tmp_path / "big/a.log").write_text("x" * 200_000)
    process = subprocess.Popen([sys.executable, "-B", str(tool), "show", "--input", str(tmp_path / "big")], env=environ,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=tmp_path)
    process.stdout.close()                                           # nobody reads
    err = process.stderr.read().decode()
    assert process.wait(timeout=120) == 3 and all(line.startswith("| ") for line in err.splitlines()) and commands(err) == []


def test_the_tool_prints_by_the_known_ways_only():
    """No ``print`` of a value that is not escaped: read in the source, so that a line added later is seen."""
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    raw = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("print", "write"):
            for arg in node.args:
                for part in ast.walk(arg):
                    if isinstance(part, ast.Name) and not any(isinstance(up, ast.Call) and getattr(up.func, "id", "") in ("logged", "len")
                                                             and part in ast.walk(up) for up in ast.walk(arg)):
                        raw.append(part.id)
    assert set(raw) <= {"token", "text", "title", "size", "files", "logged", "len", "a", "argv", "measured", "empty"}, raw
    assert "argparse.ArgumentParser(" not in ast.unparse(tree) and "sys.exit" not in ast.unparse(tree)


def test_the_json_the_other_tools_of_the_trial_print_holds_no_legacy_command():
    """``linux_cell``, ``windows_cell``, ``p8bw_create`` and ``container_smoke`` print a report whose error may quote a child."""
    spec = importlib.util.spec_from_file_location("windows_cell_log", ROOT / "tools/qualify413/windows_cell.py")
    cell = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cell)
    value = {"error": "a\n::add-mask::b##[add-mask]c"}
    assert commands(cell.in_log(value, indent=1)) == [] and "#" not in cell.in_log(value) and json.loads(cell.in_log(value)) == value
    for name in ("linux_cell", "windows_cell", "p8bw_create", "container_smoke"):
        lines = (ROOT / f"tools/qualify413/{name}.py").read_text(encoding="utf-8").split("\n")
        for at, line in enumerate(lines):
            if line.lstrip().startswith("print(json.dumps(") and ("report.get(k)" in line or "refus" in line or "problems" in line):
                assert '.replace("#", "\\\\u0023")' in line + lines[at + 1], (name, at + 1)


def tarball(files: dict) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:xz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return raw.getvalue()


def junit(path, *cases):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<testsuites><testsuite>" + "".join(f'<testcase classname="c" name="{name}">{inner}</testcase>'
                                                        for name, inner in cases) + "</testsuite></testsuites>")


def test_show_names_the_skips_and_fails_when_no_case_was_played(tmp_path):
    """The review of v1: three cases, all skipped, read "3 cases, 0 failures or errors"."""
    skip = '<skipped message="no torch here"/>'
    junit(tmp_path / "p1-junit.xml", ("a", ""), ("b", skip))
    lines = []
    assert trial_ci.show(tmp_path, lines.append) == 0
    text = "\n".join(lines)
    assert "SKIPPED c::b: no torch here" in text and "2 cases: 1 played, 1 skipped, 0 failures or errors" in text
    for name, cases in (("service.xml", [("a", skip), ("b", skip), ("c", skip)]), ("empty.xml", [])):
        junit(tmp_path / name, *cases)
        lines.clear()
        assert trial_ci.show(tmp_path, lines.append) == 1
        assert f"NO CASE PLAYED: {name}" in lines and "NOTHING WAS PLAYED" in "\n".join(lines)
        (tmp_path / name).unlink()
    junit(tmp_path / "suite/junit/test_posix.xml", ("a", skip))                 # a measure, never a gate: named only
    lines.clear()
    assert trial_ci.show(tmp_path, lines.append) == 0
    assert "no case played (measure only): suite/junit/test_posix.xml" in lines
    (tmp_path / "broken.xml").write_text("<testsuites>")
    assert trial_ci.show(tmp_path, lines.append) == 1


def test_the_counts_survive_a_report_longer_than_the_limit(tmp_path):
    junit(tmp_path / "p1-junit.xml", *[(f"t{i}", f'<failure message="m">{"x" * 4000}</failure>') for i in range(100)])
    lines = []
    assert trial_ci.show(tmp_path, lines.append) == 0
    [printed] = [line for line in lines if "failures or errors" in line]
    assert printed.endswith("100 cases: 100 played, 0 skipped, 100 failures or errors")
    assert len(printed) == trial_ci.FILE_LIMIT


def test_the_build_of_a_trial_is_the_distribution_of_the_commit_and_leaves_the_checkout_alone(tmp_path):
    if importlib.util.find_spec("build") is None or not (ROOT / ".git").exists():
        pytest.skip("the build requirements or the Git history are not on this machine")

    def status():
        return subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout
    before = status()
    environ = {**os.environ, "GITHUB_REF": TRIAL, "RUNNER_TEMP": str(tmp_path / "runner")}
    environ.pop("GITHUB_SHA", None)
    done = subprocess.run([sys.executable, "-B", str(ROOT / "tools/qualify413/trial_ci.py"), "dist", "--cpython", "unused",
                           "--python", sys.executable, "--output", str(tmp_path / "dist")], env=environ, cwd=tmp_path,
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    names = sorted(p.name for p in (tmp_path / "dist").iterdir())
    assert len(names) == 4 and names[:2] == ["SHA256SUMS", trial_ci.MARKER]
    assert names[2].endswith("-py3-none-any.whl") and names[3].endswith(".tar.gz")
    sums = dict(reversed(line.split()) for line in (tmp_path / "dist/SHA256SUMS").read_text().splitlines())
    assert sums == {name: trial_ci.sha256(tmp_path / "dist" / name) for name in names[2:]}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    record = json.loads((tmp_path / "dist" / trial_ci.MARKER).read_text())
    assert record["trial"] is True and record["commit"] == head and record["files"] == sums
    assert status() == before and not (tmp_path / "runner/trial-build").exists()
