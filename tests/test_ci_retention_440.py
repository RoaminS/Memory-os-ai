"""4.4.0, Lot 6 (G6; MA4, K7): every ``actions/upload-artifact`` step of ``.github/workflows`` keeps its artifact
7 days, by ``retention-days: 7`` written EXACTLY ONCE in the ``with:`` of that step (its place in ``with:`` is free),
and nowhere else; the actions of the workflows
stay pinned as at 6383fe1 (the 4.3.1 pins): same actions, same commit SHA, same comment, same order, file by file.
4.4.1: trufflehog (``ci.yml`` only, no part in the qualification of an artifact) follows its Dependabot pull requests:
its pin must be a full commit SHA with its dated comment, whatever the SHA (``TRUFFLEHOG``).
4.5.0 (Lot 7): two more files, ``windows-task.yml`` (the same pins) and ``container-image.yml`` (prepared, not executed; its own
actions, keys X L B I S A below; it deposits no artifact).
4.5.0 (Lot 4): ``ci.yml`` gains four jobs and one action, ``actions/setup-node`` (N); it still deposits nothing.

Why 7 days: GitHub keeps an artifact 90 days by default and every byte counts against the storage quota; the evidence
of a release is downloaded and sealed locally the day of its runs (P9). B-6 of ``tools/qualify413/windows_cell.py``
keeps refusing an expired ``windows-dev`` artifact: a push of the qualify branch must follow the ``windows-dev`` run of
its commit within these 7 days.

Static, stdlib only, read line by line without a YAML parser (comment lines dropped); in ``tests/``, outside the P1
suites of the cells (``v4/tests``), as the other workflow checks (``test_qualify413_tools.py``, ``test_w1_tools.py``).
"""
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

# The pins of 6383fe1 (= the release 4.3.1), and per file the actions of its steps in order (one group per job):
# C checkout, P setup-python, U upload-artifact, D download-artifact, N setup-node (4.5.0), T trufflehog.
PINS = {
    "C": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
    "P": "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0",
    "U": "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2",
    "D": "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2",
    # 4.5.0 (Lot 7), container-image.yml only: the commit of each release tag, read from the GitHub API on 2026-12-17.
    "X": "docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069 # v4.4.1",
    "L": "docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550 # v4.8.0",
    "B": "docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc # v7.4.0",
    "I": "sigstore/cosign-installer@881c63bd87e38389154debd8331404ce7ca8a3ab # v4.1.4",
    "S": "anchore/sbom-action@dfcb83b97731532d72be422cbc51ee64adb6fd56 # v0.24.4",
    "A": "actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6 # v4.2.2",
    "N": "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0",
}
TRUFFLEHOG = re.compile(r"trufflesecurity/trufflehog@[0-9a-f]{40} # main as of \d{4}-\d{2}-\d{2}")       # key T
STEPS_6383FE1 = {
    "ci.yml": "CP CT CP CN CPN CP",      # lint, secrets-scan, then 4.5.0: dependencies, ui, ui-browser, formal
    "linux-cells.yml": "CPU CPU CDPU CDPU CDPU CDPU CDU CDU",
    "windows-cell.yml": "CPU CPU CPDDU CPDU",
    "windows-dev.yml": "CPDUU CPUU CPU",
    "windows-task.yml": "CPU CPD",                                 # 4.5.0 (Lot 7)
    "container-image.yml": "CXLBSAA XLIA",
}
UPLOADS = {"ci.yml": 0, "linux-cells.yml": 8, "windows-cell.yml": 4, "windows-dev.yml": 5,   # 17 steps
           "windows-task.yml": 1, "container-image.yml": 0}
UPLOAD = re.compile(r"(?:- )?uses:\s*actions/upload-artifact@")
RETENTION = re.compile(r"(?:- )?retention-days\s*:")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def code_lines(text: str) -> list:
    """(number, line) of every line that is neither blank nor a comment."""
    return [(n, line) for n, line in enumerate(text.splitlines(), 1) if line.strip() and not line.lstrip().startswith("#")]


def steps_of(text: str) -> list:
    """Every item of every ``steps:`` list: [(number, line), ...], the item's own lines only."""
    lines, steps, i = code_lines(text), [], 0
    while i < len(lines):
        if not re.fullmatch(r" *steps:\s*", lines[i][1]):
            i += 1
            continue
        i += 1
        item = _indent(lines[i][1]) if i < len(lines) else -1
        while i < len(lines) and _indent(lines[i][1]) >= item:
            line = lines[i][1]
            if _indent(line) == item:
                assert line.lstrip().startswith("- "), f"line {lines[i][0]}: not an item of steps"
                steps.append([])
            steps[-1].append(lines[i])
            i += 1
    return steps


def uses_of(text: str) -> list:
    return [re.sub(r"^(?:- )?uses:\s*", "", line.strip()) for _, line in code_lines(text)
            if re.match(r"(?:- )?uses:", line.strip())]


def retention_problems(text: str) -> list:
    """Why the text breaks the rule ([]: it keeps it). Upload step: ``retention-days`` once, value ``7``, a key of its
    ``with:``. Any other step, or any line outside a step: no ``retention-days`` at all."""
    problems, in_steps = [], set()
    for step in steps_of(text):
        first = step[0][0]
        in_steps |= {n for n, _ in step}
        found = [(n, line) for n, line in step if RETENTION.match(line.strip())]
        if not any(UPLOAD.match(line.strip()) for _, line in step):
            problems += [f"line {n}: retention-days outside an upload-artifact step" for n, _ in found]
            continue
        if len(found) != 1:
            problems.append(f"step of line {first}: {len(found)} retention-days, exactly 1 expected")
            continue
        n, line = found[0]
        if line.strip() != "retention-days: 7":
            problems.append(f"line {n}: {line.strip()!r}, not 'retention-days: 7'")
        withs = [(m, ln) for m, ln in step if ln.strip() == "with:"]
        block = []                                          # the lines of the mapping under the step's only with:
        for m, ln in step:
            if len(withs) == 1 and m > withs[0][0]:
                if _indent(ln) <= _indent(withs[0][1]):
                    break
                block.append((m, ln))
        if not block or (n, line) not in block or _indent(line) != _indent(block[0][1]):
            problems.append(f"line {n}: retention-days is not a key of the with: of its step")
    problems += [f"line {n}: retention-days outside any step" for n, line in code_lines(text)
                 if RETENTION.match(line.strip()) and n not in in_steps]
    return problems


def pinned(uses: list, keys: str) -> bool:
    """The actions are those of ``keys``, in order: the exact pin of ``PINS``, or the form ``TRUFFLEHOG`` for T."""
    return len(uses) == len(keys) and all(
        TRUFFLEHOG.fullmatch(use) is not None if key == "T" else use == PINS[key] for use, key in zip(uses, keys))


def _workflow(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def test_every_upload_step_keeps_its_artifact_exactly_7_days():
    # The workflows are the .yml/.yaml files (what GitHub runs); a stray .DS_Store is not one. Exactly these 6.
    assert sorted(p.name for p in WORKFLOWS.iterdir() if p.suffix.lower() in (".yml", ".yaml")) == sorted(UPLOADS)
    for name, count in UPLOADS.items():
        text = _workflow(name)
        uploads = [s for s in steps_of(text) if any(UPLOAD.match(line.strip()) for _, line in s)]
        assert len(uploads) == count == text.count("uses: actions/upload-artifact@"), name
        assert retention_problems(text) == [], name
        assert len([1 for _, line in code_lines(text) if line.strip() == "retention-days: 7"]) == count, name


def test_the_actions_are_pinned_as_at_6383fe1():
    for name, groups in STEPS_6383FE1.items():
        assert pinned(uses_of(_workflow(name)), groups.replace(" ", "")), name


def test_trufflehog_may_move_to_another_commit_but_never_to_a_tag_or_a_branch():
    text, keys = _workflow("ci.yml"), STEPS_6383FE1["ci.yml"].replace(" ", "")
    pins = [use for use in uses_of(text) if use.startswith("trufflesecurity/")]
    assert len(pins) == 1 and text.count(pins[0]) == 1 and pinned(uses_of(text), keys)
    at = "trufflesecurity/trufflehog@"
    assert pinned(uses_of(text.replace(pins[0], at + "0" * 40 + " # main as of 2027-01-04")), keys)
    for refused in (at + "main", at + "v3.90.0", at + "0" * 39 + " # main as of 2027-01-04", at + "0" * 40,
                    at + "0" * 40 + " # main", "another/trufflehog@" + "0" * 40 + " # main as of 2027-01-04"):
        assert not pinned(uses_of(text.replace(pins[0], refused)), keys), refused
    other = text.replace(PINS["C"], PINS["C"].replace(PINS["C"].split("@")[1][:40], "0" * 40), 1)
    assert other != text and not pinned(uses_of(other), keys)         # the other pins stay exact


@pytest.mark.parametrize("change, expected", [
    (lambda t: t, None),                                                              # the rule as written
    (lambda t: t.replace("          if-no-files-found: error\n          retention-days: 7\n",
                         "          retention-days: 7\n          if-no-files-found: error\n"), None),   # any place in with:
    (lambda t: t.replace("          retention-days: 7\n", "", 1), "0 retention-days"),
    (lambda t: t.replace("          retention-days: 7\n", "          retention-days: 7\n" * 2, 1), "2 retention-days"),
    (lambda t: t.replace("          retention-days: 7\n", "          retention-days: 30\n", 1), "not 'retention-days: 7'"),
    (lambda t: t.replace("          retention-days: 7\n", "          retention-days: 7 # 7\n", 1), "not 'retention-days: 7'"),
    (lambda t: t.replace("          retention-days: 7\n", "          # retention-days: 7\n", 1), "0 retention-days"),
    (lambda t: t.replace("          retention-days: 7\n", "        retention-days: 7\n", 1), "not a key of the with:"),
    (lambda t: t.replace("          name: dist\n", "          name: dist\n          retention-days: 7\n", 1),
     "2 retention-days"),
    (lambda t: t.replace("      - uses: actions/download-artifact@x\n",
                         "      - uses: actions/download-artifact@x\n        with:\n          retention-days: 7\n", 1),
     "outside an upload-artifact step"),
    (lambda t: t.replace("jobs:\n", "env:\n  retention-days: 7\njobs:\n", 1), "outside any step"),
])
def test_the_rule_allows_any_place_in_with_and_refuses_every_other_form(change, expected):
    sample = ("name: sample\non:\n  push:\njobs:\n  build:\n    runs-on: ubuntu-24.04\n    steps:\n"
              "      - uses: actions/download-artifact@x\n"
              "      - name: Build\n        run: |\n          echo retention-days: 7 is in a script, not a step key\n"
              "      - uses: actions/upload-artifact@x\n        with:\n          name: dist\n          path: dist/\n"
              "          if-no-files-found: error\n          retention-days: 7\n"
              "      - if: always()\n        uses: actions/upload-artifact@x\n        with:\n          name: report\n"
              "          path: report/\n          if-no-files-found: error\n          retention-days: 7\n")
    problems = retention_problems(change(sample))
    assert (problems == []) if expected is None else any(expected in p for p in problems), problems


@pytest.mark.parametrize("name", sorted(n for n, c in UPLOADS.items() if c))
def test_the_rule_bites_on_each_real_workflow(name):
    text = _workflow(name)
    line = "          retention-days: 7\n"
    assert text.count(line) == UPLOADS[name]                       # never vacuous
    for k in range(text.count(line)):                              # each upload step, its line removed then doubled
        at = [m.start() for m in re.finditer(re.escape(line), text)][k]
        assert retention_problems(text[:at] + text[at + len(line):]), (name, k)
        assert retention_problems(text[:at] + line + text[at:]), (name, k)
    # The pin guard (test_the_actions_are_pinned_as_at_6383fe1) bites on each SHA of the file: one hex digit changed
    # in ONE pin makes exactly that step differ, nothing else.
    keys = STEPS_6383FE1[name].replace(" ", "")
    want = [PINS[key] for key in keys]
    for key in sorted(set(keys)):
        sha = PINS[key].split("@")[1][:40]
        starts = [m.start() for m in re.finditer(sha, text)]
        positions = [i for i, k in enumerate(keys) if k == key]
        assert len(starts) == len(positions), (name, key)          # one per step of that action, nowhere else
        for at, position in zip(starts, positions):
            altered = text[:at + 39] + ("1" if text[at + 39] == "0" else "0") + text[at + 40:]
            got = uses_of(altered)
            assert len(got) == len(want) and [i for i, (g, w) in enumerate(zip(got, want)) if g != w] == [position], \
                (name, key, position)
