"""4.5.0, Lot 8: ``formal/`` (Lean models) against the real code.

- Without Lean: no hole in the ``.lean`` files, the modelled Python functions are unchanged ("model to review"
  otherwise), every public theorem has its witness and its line in the README, and the sealed traces, whose answers were
  written by the models, give the same answers in the Python code.
- With Lean (``LEAN``, ``formal/.lean-path`` or ``PATH``): proofs, axioms, hidden declarations, a few hundred fresh traces,
  some mutants. Skipped when Lean is absent; the long run is made by hand (``formal/conformance/run.py``).
- The branch "full Lean" (``import Lean``) is played by a stand-in wherever the Lean at hand cannot do it.
- The job ``formal`` of ci.yml runs the checks, this file and the bench with the pinned Lean. ``MEMORY_OS_FORMAL_FULL=1``
  there turns a skip, or a Lean that cannot ``import Lean``, into a failure. Every other job skips the cases with Lean.
- None of it enters the wheel or the sdist. In an unpacked sdist every check proves that exclusion instead.
``lean`` is the only subprocess; no port, no model, stores in throwaway directories.
"""
from __future__ import annotations

import importlib
import json
import logging
import re
import shutil
import sys
from pathlib import Path
from os import environ

import pytest

ROOT = Path(__file__).resolve().parents[2]
FORMAL = ROOT / "formal"
SEED = ROOT / "_memory_os_build_source.json"
FULL = environ.get("MEMORY_OS_FORMAL_FULL") == "1"      # the job that has the whole Lean: nothing may be skipped


def present() -> bool:
    if FORMAL.is_dir():
        return True
    assert SEED.is_file(), "formal/ is missing outside an unpacked sdist"
    return False


@pytest.fixture
def load(monkeypatch):
    """Imports a script of ``formal/``; the modules leave ``sys.modules`` and ``sys.path`` after the test."""
    for folder in (FORMAL, FORMAL / "conformance"):
        monkeypatch.syspath_prepend(str(folder))
    names = ("leantool", "olean", "check_formal", "bench", "mutants", "run")
    kept = {name: sys.modules.pop(name) for name in names if name in sys.modules}
    yield importlib.import_module
    for name in names:
        sys.modules.pop(name, None)
    sys.modules.update(kept)


@pytest.fixture
def lean(load, tmp_path):
    """The compiled models, or a skip that says why; None in an unpacked sdist."""
    if not present():
        return None
    tool = load("leantool")
    try:
        binary = tool.find_lean()
    except tool.LeanUnavailable as exc:
        if FULL:
            pytest.fail(f"MEMORY_OS_FORMAL_FULL=1, and no Lean: {exc}")
        pytest.skip(f"Lean checks not run: {exc}")
    assert load("check_formal").static_problems()[0] == []     # compiling runs what a source asks for
    tool.compile_all(binary, tmp_path)
    return binary, tmp_path


# ---------------------------------------------------------------------------------------------------- without Lean
def test_the_models_have_no_hole_and_the_python_code_they_describe_has_not_changed(load):
    if not present():
        return
    check = load("check_formal")
    problems, names = check.static_problems()
    assert problems == []
    assert check.source_problems(json.loads((FORMAL / "model.json").read_text(encoding="utf-8"))) == []
    assert len(names) > 80


def test_the_checks_of_the_models_can_fail(load, tmp_path):
    if not present():
        return
    check = load("check_formal")
    # The sources are searched as plain text: nothing is parsed, so nothing hides a word, wherever it stands.
    assert check.forbidden_words("A.lean", "/- a plain comment -/\ndef s := \"a plain string\"\n") == []
    interpolation = "def a : String := s!\"{'\"'}\"\n"
    for trap in ("theorem a : 1 = 2 := by sorry", "axiom a : False", "private axiom a : False", "theorem a : p := by native_decide",
                 "theorem a : p := by decide +native", "unsafe def f := 1", "partial def f := f", "opaque f : Nat",
                 "set_option debug.skipKernelTC true", "attribute [implemented_by oversizedImpl] oversized",
                 "@[extern \"f\"] def g := 1", "macro \"zz\" : command => `(end)", "#eval 1", "import Lean", "prelude",
                 "def n := 0b1axiom a : False"):
        for before, after in (("", ""), ("def a : Char := '\"'\n", "\ndef b : Char := '\"'"), (interpolation, "\n" + interpolation),
                              ("/- /- -/ ", " -/"), ("def s := \"", "\""), ("def r := r#\"", "\"#")):
            assert check.forbidden_words("MemoryOS/Temporal.lean", before + trap + after), (trap, before)
    assert check.axiom_problems(["A.b", "A.c", "A.d"], "'A.b' depends on axioms: [propext,\n Lean.ofReduceBool]\n"
                                                       "'A.c' does not depend on any axioms\n") == [
        "A.d: #print axioms gave no answer", "A.b: axioms not allowed: ['Lean.ofReduceBool']"]
    with pytest.raises(ValueError, match="plain, named"):
        check.theorems("private theorem hidden : True := trivial\n")
    assert check.forbidden_words("Replay.lean", "import MemoryOS\n") == check.forbidden_words("Replay.lean", "import MemoryOS\r\n") == []
    assert check.forbidden_words("MemoryOS/Temporal.lean", "import MemoryOS\n") and check.forbidden_words("Replay.lean", "module\n")
    # The names of the theorems: literals, names with a prime and nested interpolations do not lose the reader, which
    # refuses what it cannot decide.
    odd = ("def a : Char := '\"'\ntheorem one (h' : p) : p := h'\ndef b := '\\''\ndef c := r#\"x \"y\"\ntheorem no : p\n\"#\n"
           "/- /- -/\ntheorem no : p\n-/\ndef d := s!\"{f \"}\" '}'} {'\"'}\\\"\ntheorem no : p\n{g { x := \"theorem\" }}\"\ntheorem two : p := h\n")
    assert check.theorems(odd) == ["one", "two"]
    for text in ('def a := "{"\n', 'def a := m!"{x}"\n', 'def a := s!"{x"\n', 'def a := "x\n', "/- /- -/\n"):
        with pytest.raises(ValueError):
            check.theorems(text)
    # A changed, renamed or removed function asks for a review; a change next to it does not; nor do Windows line ends.
    source = tmp_path / "code.py"
    before = "LIMIT = 3\n\n\n@staticmethod\ndef f(x):\n    return x < 1\n\n\ndef g():\n    return 2\n"
    model = {"sources": {"code.py": {"f": check.fingerprint(before, "f"), "LIMIT": check.fingerprint(before, "LIMIT")}}}
    for text, problems in ((before, 0), (before.replace("return 2", "return 3"), 0), (before.replace("\n", "\r\n"), 0),
                           (before.replace("x < 1", "x <= 1"), 1), (before.replace("@staticmethod\n", ""), 1),
                           (before.replace("def f", "def h"), 1), (before.replace("LIMIT = 3", "LIMIT = 4"), 1)):
        source.write_bytes(text.encode())
        found = check.source_problems(model, tmp_path)
        assert len(found) == problems and all(line.startswith("model to review: code.py") for line in found), text
    source.unlink()
    assert check.source_problems(model, tmp_path) == ["model to review: code.py no longer exists"]


def test_a_source_that_is_not_compiled_is_refused_wherever_it_is(load, tmp_path):
    if not present():
        return
    check = load("check_formal")
    assert check.source_files()[1] == []
    copy = tmp_path / "formal"
    shutil.copytree(FORMAL, copy, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("MemoryOS/Extra.lean", "Extra.LEAN", ".hidden/Extra.lean", ".lake/packages/Extra.lean", "conformance/.lean"):
        path = copy / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("axiom cheat : False\n", encoding="utf-8")
        assert check.source_files(copy)[1] == [f"{name}: not compiled by leantool.py"]
        assert any(name in problem for problem in check.static_problems(copy)[0]), name
        path.unlink()
    guard = copy / "MemoryOS" / "Guard.lean"
    guard.rename(tmp_path / "Guard.lean")
    assert check.source_files(copy)[1] == ["MemoryOS/Guard.lean: missing"]
    try:
        guard.symlink_to(tmp_path / "Guard.lean")
    except OSError:                     # Windows without the right to make links
        return
    assert "MemoryOS/Guard.lean: a link" in check.source_files(copy)[1]


def test_zero_is_for_a_complete_check_only(load, monkeypatch):
    # The four codes, whatever Lean is here: ``lean_problems`` is replaced by what it would answer.
    if not present():
        return
    check = load("check_formal")

    def answers(problems, left=(), error=None):
        def stand_in(names, build, formal):
            if error:
                raise error
            stand_in.counts = (1, 1, 1)
            return list(problems), list(left)
        monkeypatch.setattr(check, "lean_problems", stand_in)
        return check.check()

    assert answers([])[0] == 0
    code, problems, report = answers([], ["Lean itself did not read"])
    assert (code, problems, report[-1]) == (4, [], "INCOMPLETE: Lean itself did not read")
    code, problems, report = answers([], error=check.leantool.LeanUnavailable("no lean"))
    assert (code, problems, report[-1]) == (3, [], "NOT CHECKED (proofs and axioms): no lean")
    assert answers(["a problem"], ["and something left"])[:2] == (1, ["a problem"])
    for error in (RuntimeError("leanexport failed"), check.olean.Unreadable("unknown"), OSError("no such program")):
        assert answers([], error=error)[:2] == (1, [str(error)])


def test_nothing_is_compiled_while_a_source_is_refused(load, tmp_path, monkeypatch, capsys):
    """Compiling runs what a source asks for (``#eval``): the texts are judged first, by the check and by the bench."""
    if not present():
        return
    check, run = load("check_formal"), load("run")
    copy = tmp_path / "formal"
    shutil.copytree(FORMAL, copy, ignore=shutil.ignore_patterns("__pycache__", ".lean-path"))
    written = tmp_path / "written"
    with (copy / "MemoryOS" / "Temporal.lean").open("a", encoding="utf-8") as source:
        source.write(f'\n#eval IO.FS.writeFile "{written.as_posix()}" "ran"\n')

    def never(*args, **kwargs):
        raise AssertionError("a refused source was compiled")
    for name in ("find_lean", "compile_all", "run"):
        monkeypatch.setattr(check.leantool, name, never)
    monkeypatch.setattr(check, "source_problems", lambda *args, **kwargs: [])
    code, problems, report = check.check(copy)
    assert (code, report) == (1, []) and any(p.startswith("MemoryOS/Temporal.lean") and "`#e`" in p for p in problems)
    assert not written.exists()
    # A fingerprint that differs stops it as well, and so does a refusal before the bench.
    monkeypatch.setattr(check, "static_problems", lambda formal=FORMAL: ([], []))
    monkeypatch.setattr(check, "source_problems", lambda *args, **kwargs: ["model to review"])
    assert check.check() == (1, ["model to review"], [])
    monkeypatch.setattr(run.leantool, "find_lean", lambda: "lean")
    monkeypatch.setattr(run.check_formal, "static_problems", lambda formal=FORMAL: (["#eval in a source"], []))
    assert run.main(["--traces", "1"]) == 1 and "FAILED: #eval in a source" in capsys.readouterr().err


def test_the_sealed_answers_of_the_models_are_those_of_the_python_code(load):
    if not present():
        return
    bench = load("bench")
    sealed = json.loads((FORMAL / "conformance" / "vectors_v1.json").read_text(encoding="utf-8"))
    families = [t["family"] for t in sealed["traces"]]
    assert {family: families.count(family) for family in bench.FAMILIES} == dict.fromkeys(bench.FAMILIES, 25)
    shared = bench.Engine()
    try:
        for t in sealed["traces"]:
            played = bench.trace(t["family"], sealed["seed"], t["number"], shared)
            # The commands too: a trace drawn otherwise would compare nothing with the sealed answers.
            assert (played.lean, played.python) == (t["commands"], t["answers"]), (t["family"], t["number"])
    finally:
        shared.close()


def test_an_engine_gives_back_the_level_of_the_log_it_silenced(load):
    """Silent while it lives, as before once closed: a level left above CRITICAL on ``memory_os_v4`` hid every later
    record of the process from the tests that read the log."""
    if not present():
        return
    bench = load("bench")
    quiet = logging.getLogger("memory_os_v4")
    before = quiet.level
    shared = bench.Engine()
    try:
        assert quiet.level > logging.CRITICAL
    finally:
        shared.close()
    assert quiet.level == before


def test_a_mutant_is_installed_in_memory_then_removed(load):
    if not present():
        return
    bench, mutants = load("bench"), load("mutants")
    assert len({m.name for m in mutants.MUTANTS}) == len(mutants.MUTANTS) >= 8
    for mutant in mutants.MUTANTS:      # every replacement still applies to the current source
        places = (mutant.owner, *mutant.also)
        originals = [getattr(place, mutant.function) for place in places]
        with mutants.installed(mutant):
            assert all(getattr(place, mutant.function) is not o for place, o in zip(places, originals)), mutant.name
        assert all(getattr(place, mutant.function) is o for place, o in zip(places, originals)), mutant.name
    # Detected without Lean too: the sealed answers no longer match.
    sealed = json.loads((FORMAL / "conformance" / "vectors_v1.json").read_text(encoding="utf-8"))
    inclusive = next(m for m in mutants.MUTANTS if m.name == "start_exclusive")
    shared = bench.Engine()
    try:
        with mutants.installed(inclusive):
            assert any(bench.trace("facts", sealed["seed"], t["number"], shared).python != t["answers"]
                       for t in sealed["traces"] if t["family"] == "facts")
    finally:
        shared.close()


def test_a_line_of_a_trace_says_everything_that_the_arguments_say(load, monkeypatch):
    # ``memory_request_status`` compares raw arguments: two calls written by one line must have the same ones. Met by the
    # long run of the v4 (seed 20261221, trace 24634): ``reopen: false`` and no ``reopen`` gave the same line.
    if not present():
        return
    bench = load("bench")
    seen, call = {}, bench.Work.call

    def noted(self, request):
        name, arguments = call(self, request)
        tag = request["op"].get("tag")
        if not request["op"].get("auto") and (tag is None or tag[0] in "tb" and tag[1:3] == (bench.STORE, 0) and tag[4] < 50):
            line = (request["variant"], request["sent_project"], self.lean_op(request["op"]))
            text = bench.canonical_json([name, arguments])          # ``send`` then adds the request id to ``arguments``
            assert seen.setdefault(line, text) == text, line
        return name, arguments
    monkeypatch.setattr(bench.Work, "call", noted)
    shared = bench.Engine()
    try:
        for number in range(300):
            played = bench.trace("work", 450, number, shared)
            assert not played.python[-1].startswith("EXCEPTION"), played.python[-1]
        assert bench.trace("work", 20261221, 24634, shared).python[7].startswith("completed task same")
    finally:
        shared.close()
    assert len(seen) > 500


def test_an_answer_replayed_after_the_purge_of_another_project_is_the_first_one(load):
    # Create in one project, purge another one, send the creation again: the first answer, the epoch of its ETag included.
    # Before the v4 of this lot the bench accepted an ETag of any past epoch and showed none.
    if not present():
        return
    bench, mutants = load("bench"), load("mutants")
    faults = {m.name: m for m in mutants.MUTANTS if m.name in ("replay_rewrites_the_epoch", "replay_adds_a_field", "status_rewrites_the_answer")}
    shared = bench.Engine()
    try:
        played = bench.trace("purges", 450, 0, shared)
        first, purge = played.lean.index(next(line for line in played.lean if " create 1 " in line)), \
            next(i for i, line in enumerate(played.lean) if line.startswith("P "))
        again = next(i for i, line in enumerate(played.lean) if i > purge and line[1:] == played.lean[first][1:])
        assert played.python[again] == played.python[first] and played.python[first].startswith("done task new")
        assert not any("REPLAY" in line for line in played.python)
        assert len(faults) == 3
        for name, fault in faults.items():
            with mutants.installed(fault):
                lines = [line for n in range(4) for line in bench.trace("purges", 450, n, shared).python]
            assert any(line.endswith("REPLAY DIFFERS FROM THE FIRST ANSWER") for line in lines), name
    finally:
        shared.close()


def test_nothing_enters_the_wheel_or_the_sdist(monkeypatch):
    if not present():
        return
    monkeypatch.syspath_prepend(str(ROOT))
    import memory_os_build
    files = [p.relative_to(ROOT).as_posix() for p in FORMAL.rglob("*") if p.is_file()]
    assert len(files) > 10
    assert [name for name in files if memory_os_build.selected(name, ROOT)] == []
    assert not any(name.startswith("formal") for name in memory_os_build.source_inventory(ROOT))


def test_the_ci_job_proves_these_models_with_the_pinned_lean(load):
    # 4.5.0 (Lot 4 wrote the job ``formal`` of ci.yml): the Lean of lean-toolchain, its archive checked before use, the
    # checks of this folder, this file (its cases with Lean run nowhere else), then the long comparison with the mutants;
    # no artifact, no secret.
    if not present():
        return
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = text[text.index("\n  formal:\n") + 1:]
    following = re.search(r"\n  [a-z][a-z0-9_-]*:\n", job)
    job = job[:following.start()] if following else job
    assert f'LEAN_VERSION: "{load("leantool").pinned_version()}"' in job
    for needed in ("sha256sum --check --strict", "python formal/check_formal.py",
                   "formal/conformance/run.py --traces 100000", "--mutants", 'test "$rc" = 3 || test "$rc" = 0'):
        assert needed in job, needed
    # This file is played after Lean is there, before the long run, whole (no -k, -m nor --deselect), and cannot skip.
    steps = job.split("\n      - ")
    played = [n for n, step in enumerate(steps) if "test_formal_450.py" in re.sub(r"(?m)^ *#.*$", "", step)]
    installed = next(n for n, step in enumerate(steps) if 'echo "LEAN=' in step)
    long_run = next(n for n, step in enumerate(steps) if "run.py --traces 100000" in step)
    assert len(played) == 1 and installed < played[0] < long_run
    step = steps[played[0]]
    assert "-m pytest -q -p no:cacheprovider -rs v4/tests/test_formal_450.py\n" in step + "\n"
    assert 'MEMORY_OS_FORMAL_FULL: "1"' in step and "continue-on-error" not in job and "|| true" not in job
    assert not re.search(r"(?m)^ *(?:- )?if:", job)                                       # every step, at every run (Lot 10)
    assert "-r scripts/qualify_410_pytest_pins.txt" in "".join(steps[installed:played[0]])
    assert "upload-artifact" not in job and "secrets." not in job
    assert not (FORMAL / "ci").exists()


# ------------------------------------------------------------------------------------------------------- with Lean
def test_no_declaration_escapes_the_reading_of_the_compiled_files(load, lean, tmp_path):
    # ``lean_problems`` alone, without the search in the sources: whatever a text hides, private and unused included, the
    # .olean shows. The v3 of this lot let the private, unsafe, implemented_by, extern and csimp ones pass on this Lean.
    if lean is None:
        return
    check = load("check_formal")
    copy = tmp_path / "formal"
    shutil.copytree(FORMAL, copy, ignore=shutil.ignore_patterns(".lean-path", "__pycache__", ".build", ".lake"))
    hidden = "def trap{0}A : String := s!\"{{'\"'}}\"\n{1}\ndef trap{0}B : String := s!\"{{'\"'}}\"\n"
    with (copy / "MemoryOS" / "Temporal.lean").open("a", encoding="utf-8") as fh:
        fh.write(hidden.format(1, """private axiom cheat : False
theorem uses : 1 = 2 := cheat.elim
private theorem quiet : 1 = 2 := sorry
private theorem native : 10 = 10 := by native_decide
private opaque sealed : Nat
private unsafe def raw : Nat := 1
unsafe def shadow._unsafe_rec (n : Nat) : Nat := n + 1
def shadow (n : Nat) : Nat := n
private def fast (n : Nat) : Nat := n
@[implemented_by fast] private def slow (n : Nat) : Nat := n + 0
@[extern "lean_trap"] private def outside (n : Nat) : Nat := n
@[csimp] private theorem swap : @slow = @fast := rfl
macro "made" n:ident : command => `(private axiom $n : False)
made byMacro
def number : Nat := 0b1axiom glued : False
theorem «odd name».«0» : 1 = 2 := glued.elim"""))
    with (copy / "Replay.lean").open("a", encoding="utf-8") as fh:
        fh.write(hidden.format(2, "partial def spin (n : Nat) : Nat := spin n"))
    problems, _ = check.lean_problems(["MemoryOS.exact_replay"], tmp_path / "build", copy)
    text = "\n".join(problems)
    here = "MemoryOS/Temporal: _private.MemoryOS.Temporal.0."
    for expected in (f"{here}cheat: an axiom", "uses: axioms not allowed: ['cheat",
                     "declaration uses `sorry`", "sorryAx: an axiom that a declaration depends on", "native_decide.ax",
                     f"{here}sealed: an opaque", f"{here}raw: unsafe", "shadow._unsafe_rec: unsafe", f"{here}slow: implemented_by",
                     f"{here}outside: extern", "Temporal: stores entries of an unknown kind: Lean.Compiler.CSimp.ext",
                     f"{here}byMacro", "Temporal: glued: an axiom", "Replay: spin: an opaque constant",
                     "uses: a theorem that was not seen in the sources"):
        assert expected in text, (expected, text[:4000])


def test_a_compiled_file_is_read_completely_or_refused(load, lean, tmp_path):
    if lean is None:
        return
    check, (binary, build) = load("check_formal"), lean
    olean, tool = check.olean, check.leantool
    version, good = tool.pinned_version(), (build / "MemoryOS" / "Requests.olean").read_bytes()
    assert len(olean.read(build / "MemoryOS" / "Requests.olean", version).constants) > 200
    broken = tmp_path / "Broken.olean"
    for start, data in ((0, b"OLEAN"), (5, b"\x03"), (6, b"\x00"), (7, b"4.36.0"), (0x51, b"\x01"), (0x58, bytes(8)),
                        (0x60, b"\x01"), (0x67, b"\xfa"), (0x67, b"\xff"), (0x68, b"\x09"), (len(good) - 7, b"\x01"), (len(good) - 8, b"\x02")):
        broken.write_bytes(good[:start] + data + good[start + len(data):])
        with pytest.raises(olean.Unreadable):
            olean.read(broken, version)
    for data in (b"", good[:0x60], good[:-8], good[:-1], good + bytes(8), good + good[0x60:0x80], good[:0x60] + good[0x70:]):
        broken.write_bytes(data)
        with pytest.raises(olean.Unreadable):
            olean.read(broken, version)
    with pytest.raises(olean.Unreadable, match="not written by Lean"):
        olean.read(build / "MemoryOS" / "Requests.olean", "4.34.0")
    # A module of the module system keeps its private declarations in another file; an import is read by Lean, not here.
    for text, expected in (("module\ndef a := 1\n", "a `module` header"), ("import Std.Data.HashMap.Basic\n", "imports ['Init', 'Std")):
        (tmp_path / "Head.lean").write_text(text, encoding="utf-8")
        tool.compile_module(binary, tmp_path, "Head", tmp_path)
        problems = check.module_problems(olean.read(tmp_path / "Head.olean", version), set())
        assert any(problem.startswith(expected) for problem in problems), problems


def test_the_compiled_file_that_is_read_comes_from_the_source_that_is_checked(load, lean, tmp_path):
    if lean is None:
        return
    check, (binary, _) = load("check_formal"), lean
    tool, sources, build = check.leantool, tmp_path / "sources", tmp_path / "other"
    sources.mkdir()
    (sources / "One.lean").write_text("theorem fine : 1 = 1 := rfl\n", encoding="utf-8")
    _, digests = tool.compile_module(binary, build, "One", sources)
    clean = (build / "One.olean").read_bytes()
    assert tool.altered(build, sources, {"One": digests}) == []
    (sources / "One.lean").write_text("private axiom cheat : False\n", encoding="utf-8")
    assert tool.altered(build, sources, {"One": digests}) == ["One: its source or its .olean changed during the check"]
    _, digests = tool.compile_module(binary, build, "One", sources)     # the .olean that was there is not kept
    assert (build / "One.olean").read_bytes() != clean and tool.altered(build, sources, {"One": digests}) == []
    (build / "One.olean").write_bytes(clean)
    assert tool.altered(build, sources, {"One": digests}) == ["One: its source or its .olean changed during the check"]
    _, digests = tool.compile_module(binary, build, "One", sources)
    (build / "Init.olean").write_bytes(clean)                           # would be found before the library of Lean
    assert tool.altered(build, sources, {"One": digests}) == ["Init.olean: a compiled file that comes from no source of formal/"]


def test_both_branches_of_the_reading_by_lean_itself(load, lean, monkeypatch):
    # The branch of the Lean at hand is real; the other one is played by a stand-in that answers as a full Lean would,
    # refusing, like it, a build without Replay.olean (which the v3 of this fixture did not compile).
    if lean is None:
        return
    check, (binary, build) = load("check_formal"), lean
    from subprocess import CompletedProcess
    total = sum(len(module.constants) for module in check.compiled(build).values())
    problems, why = check.attribute_problems(binary, build, expected=total)
    assert problems == [] and (why is None or not FULL and "cannot import Lean" in why)
    real = check.leantool.run

    def full(answer, code=0):
        def run(lean, where, *arguments, **options):
            if not any(str(a).endswith("Attributes.lean") for a in arguments):
                return real(lean, where, *arguments, **options)
            if not (where / "Replay.olean").is_file():
                return CompletedProcess(arguments, 1, "error: unknown module prefix 'Replay'\n", "")
            return CompletedProcess(arguments, code, answer, "")
        monkeypatch.setattr(check.leantool, "run", run)
        return check.attribute_problems(binary, build, expected=total)

    read = f"compiler attributes read on {total} declarations\n"
    assert full(read) == ([], None)
    assert full("compiler attribute: extern on MemoryOS.apply\n" + read) == (["compiler attribute: extern on MemoryOS.apply"], None)
    for answer, code in (("compiler attributes read on 0 declarations\n", 0), ("", 0), (read, 1), ("compiler attributes read on 3 declarations\n", 0)):
        problems, why = full(answer, code)
        assert why is None and len(problems) == 1 and "could not read" in problems[0], (answer, code)
    (build / "Replay.olean").unlink()
    assert full(read)[0]
    # A light Lean: something is left, which ``check`` turns into 4.
    check.leantool.compile_module(binary, build, "Replay")
    problems, why = full("object file '/x/lib/lean/Lean/Elab.olean' of module Lean.Elab does not exist\n", 1)
    assert problems == [] and "cannot import Lean" in why


def test_the_proofs_compile_and_use_no_other_axiom(load, lean, tmp_path, monkeypatch):
    if lean is None:
        return
    check, (binary, _) = load("check_formal"), lean
    monkeypatch.delenv("MEMORY_OS_FORMAL_FULL", raising=False)
    code, problems, report = check.check()
    assert problems == [] and code == (4 if report[-1].startswith("INCOMPLETE") else 0), report
    assert code == 0 or not FULL, report
    # The same, with the full check asked for: what is left becomes a problem.
    if code == 4:
        left = report[-1].removeprefix("INCOMPLETE: ")
        monkeypatch.setenv("MEMORY_OS_FORMAL_FULL", "1")
        assert check.lean_problems([], tmp_path / "again")[0] == [left]
    # The check itself: a canary that Lean no longer shows as expected stops everything.
    monkeypatch.setattr(check, "CANARY", check.CANARY.replace("private axiom hidden : False\n", ""))
    assert len(check.canary_problems(binary)) == 1 and "hidden: an axiom" in check.canary_problems(binary)[0]


def test_fresh_traces_agree_and_mutants_are_detected(load, lean):
    if lean is None:
        return
    run, mutants, (binary, build) = load("run"), load("mutants"), lean
    for family, count in (("work", 120), ("facts", 60), ("sweeps", 60), ("guard", 60), ("purges", 40)):
        result = run.compare(binary, build, family, 4500, count)
        assert result["differences"] == [] and result["traces"] == count
    chosen = {"cas_ignored", "receipt_not_checked", "end_moved_later", "only_first_label_tried"}
    for mutant in mutants.MUTANTS:
        if mutant.name in chosen:
            assert run.detect(binary, build, mutant, 450, 400)["detected"] is not None, mutant.name
