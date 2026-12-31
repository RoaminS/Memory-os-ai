"""4.5.0, Lot 8: compares the Python code with the Lean models on random traces, and checks that mutants are caught.

    python formal/conformance/run.py --traces 100000 --mutants          # the long run, by hand
    python formal/conformance/run.py --seal                             # rewrites vectors_v1.json (answers of Lean)

Needs ``lean`` (see ``leantool.py``) and ``memory_os_v4`` importable, lexical profile. Exit code 0 only if every trace
agrees and every mutant is detected.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import bench  # noqa: E402
import check_formal  # noqa: E402
import leantool  # noqa: E402
import mutants  # noqa: E402

VECTORS = HERE / "vectors_v1.json"
# Share of each family in a run: the engine families carry most of the weight.
SHARES = {"work": 0.40, "facts": 0.25, "sweeps": 0.15, "guard": 0.15, "purges": 0.05}
NEEDS_ENGINE = frozenset({"work", "facts", "purges"})


def lean_answers(lean: Path, build: Path, traces) -> list[list[str]]:
    """The answers of the models, cut back per trace. Any error of the replay raises."""
    done = leantool.run(lean, build, "--run", "Replay.lean", stdin="\n".join(line for t in traces for line in t.lean) + "\n")
    lines = done.stdout.splitlines()
    if done.returncode or len(lines) != sum(len(t.lean) for t in traces):
        raise RuntimeError(f"the Lean replay failed: {done.stderr.strip()[:2000]}")
    answers, position = [], 0
    for t in traces:
        answers.append(lines[position:position + len(t.lean)])
        position += len(t.lean)
    return answers


def difference(trace, answers) -> dict | None:
    for step, (command, expected, got) in enumerate(zip(trace.lean, answers, trace.python)):
        if expected != got:
            return {"family": trace.family, "trace": trace.number, "step": step, "command": command, "lean": expected,
                    "python": got}
    return None


def outcome(command: str, answer: str) -> str:
    """The kind of an answer, for the coverage count: the command letter and the words before any content."""
    words = []
    for word in answer.split(" "):
        if not word or not word.replace("_", "").isalpha() or len(words) == 3 or word == "x":
            break
        words.append(word)
    return f"{command[0]} {' '.join(words) or ('empty' if answer == '[]' else 'some')}"


# Every one of these must have been met by a run of 2000 traces or more: a bench that never sees a branch proves nothing
# about it.
EXPECTED = frozenset({
    "Q done task new", "Q done task same", "Q done block new", "Q done block same", "Q done legacy true",
    "Q done legacy false", "Q done refused revision_conflict", "Q done refused identity_changed",
    "Q done refused not_found", "Q done refused invalid_transition", "Q done refused reopen_required",
    "Q done refused block_too_large", "Q request_conflict", "Q implicit_no_replay", "Q failed",
    "S not_found", "S conflict", "S completed task new", "O reopened",
    "Q request_purged", "S purged", "S unknown", "P purged", "R read", "Y done task new",
    "Y failed",
    "A added", "A deduped", "A refused duplicate_id", "A refused empty_window", "A refused bad_target",
    "A refused not_later", "A refused target_ended", "A refused too_many_impacts", "F forgotten true",
    "F forgotten false", "V empty", "V some", "Z empty", "Z some",
    "K clean", "K secret_detected false", "K secret_detected true", "K secret_scan_failed"})


def compare(lean: Path, build: Path, family: str, seed: int, count: int, *, chunk: int = 2000, stop: int = 1) -> dict:
    """Plays ``count`` traces of ``family``; stops after ``stop`` differences."""
    shared = bench.Engine() if family in NEEDS_ENGINE else None
    played, commands, found, seen = 0, 0, [], collections.Counter()
    try:
        while played < count and len(found) < stop:
            traces = [bench.trace(family, seed, n, shared) for n in range(played, min(count, played + chunk))]
            for t, answers in zip(traces, lean_answers(lean, build, traces)):
                commands += len(t.lean)
                seen.update(map(outcome, t.lean, answers))
                if (d := difference(t, answers)) is not None:
                    found.append(d)
            played += len(traces)
    finally:
        if shared is not None:
            shared.close()
    return {"family": family, "traces": played, "commands": commands, "differences": found[:stop],
            "coverage": dict(sorted(seen.items()))}


def detect(lean: Path, build: Path, mutant, seed: int, count: int) -> dict:
    """First trace of ``mutant.family`` that differs under the mutant, or None after ``count`` traces."""
    shared = None
    try:
        for size in (40, 200, 1000, count):
            with mutants.installed(mutant):
                shared = bench.Engine() if mutant.family in NEEDS_ENGINE else None
                traces = []
                for n in range(min(size, count)):
                    try:
                        traces.append(bench.trace(mutant.family, seed, n, shared))
                    except Exception as exc:  # noqa: BLE001 - the engine itself gave up: detected
                        return {"mutant": mutant.name, "detected": n, "how": f"engine: {type(exc).__name__}"}
                    if traces[-1].python[-1].startswith("EXCEPTION"):
                        break
            for t, answers in zip(traces, lean_answers(lean, build, traces)):
                if (d := difference(t, answers)) is not None:
                    return {"mutant": mutant.name, "detected": t.number, "how": d}
            if shared is not None:
                shared, closing = None, shared
                closing.close()
        return {"mutant": mutant.name, "detected": None, "how": None}
    finally:
        if shared is not None:
            try:
                shared.close()
            except Exception:  # noqa: BLE001 - the store of a mutant may be broken; it is thrown away
                pass


def seal(lean: Path, build: Path, seed: int = 450, each: int = 25) -> dict:
    """A small fixed set of traces with the answers of LEAN, replayed by the test suite without Lean."""
    sealed = []
    for family in SHARES:
        shared = bench.Engine() if family in NEEDS_ENGINE else None
        try:
            traces = [bench.trace(family, seed, n, shared) for n in range(each)]
        finally:
            if shared is not None:
                shared.close()
        for t, answers in zip(traces, lean_answers(lean, build, traces)):
            if difference(t, answers) is not None:
                raise RuntimeError("a trace to seal differs")
            sealed.append({"family": family, "number": t.number, "commands": t.lean, "answers": answers})
    return {"schema": 1, "lean": leantool.pinned_version(), "seed": seed, "traces": sealed}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--traces", type=int, default=2000, help="total over the families")
    parser.add_argument("--seed", type=int, default=450)
    parser.add_argument("--families", nargs="+", choices=list(SHARES), default=list(SHARES))
    parser.add_argument("--mutants", action="store_true", help="also check that every mutant is detected")
    parser.add_argument("--mutant-traces", type=int, default=4000)
    parser.add_argument("--seal", action="store_true", help="rewrite vectors_v1.json")
    parser.add_argument("--report", type=Path, help="write the result as JSON")
    args = parser.parse_args(argv)
    try:
        lean = leantool.find_lean()
    except leantool.LeanUnavailable as exc:
        print(f"SKIPPED: {exc}", file=sys.stderr)
        return 3
    refused = check_formal.static_problems()[0]
    if refused:                                 # compiling runs what a source asks for: the texts are read first
        print("\n".join(f"FAILED: {problem}" for problem in refused), file=sys.stderr)
        return 1
    started, ok = time.time(), True
    report = {"schema": 1, "lean": leantool.pinned_version(), "seed": args.seed, "families": [], "mutants": []}
    with tempfile.TemporaryDirectory(prefix="memory-os-formal-build-") as name:
        build = Path(name)
        leantool.compile_all(lean, build)
        if args.seal:
            VECTORS.write_text(json.dumps(seal(lean, build), indent=1, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")
            print(f"sealed: {VECTORS}")
            return 0
        weight = sum(SHARES[f] for f in args.families)
        for family in args.families:
            result = compare(lean, build, family, args.seed, round(args.traces * SHARES[family] / weight))
            report["families"].append(result)
            ok &= not result["differences"]
            print(f"{family}: {result['traces']} traces, {result['commands']} commands, "
                  f"{len(result['differences'])} difference(s), {time.time() - started:.0f} s", flush=True)
            for d in result["differences"]:
                print(json.dumps(d, indent=1), flush=True)
        missing = sorted(EXPECTED - {kind for result in report["families"] for kind in result["coverage"]})
        if ok and args.traces >= 2000 and set(args.families) == set(SHARES):
            report["never_met"] = missing
            ok = not missing
            print(f"answers never met: {missing or 'none'}", flush=True)
        for mutant in mutants.MUTANTS if args.mutants else ():
            result = detect(lean, build, mutant, args.seed, args.mutant_traces)
            report["mutants"].append(result)
            ok &= result["detected"] is not None
            print(f"mutant {mutant.name}: " + ("NOT DETECTED" if result["detected"] is None
                                               else f"detected at trace {result['detected']}"), flush=True)
    report.update(ok=bool(ok), seconds=round(time.time() - started), traces=sum(f["traces"] for f in report["families"]))
    if args.report:
        args.report.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print("OK" if ok else "FAILED", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
