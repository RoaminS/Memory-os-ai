#!/usr/bin/env python3
"""4.5.0, Lot 0 (decision D2): the trial branch ``essai/4.5.0-rN`` runs the workflows WITHOUT depositing any artifact.

What the jobs of ``linux-cells.yml``, ``windows-cell.yml`` and ``windows-dev.yml`` hand over or keep as an artifact is
replaced, on that branch only, by this tool (stdlib only; every command is refused outside ``refs/heads/essai/``, so
that nothing it makes can ever enter a qualification):

* ``dist``    builds the wheel and the sdist of the commit IN the job that needs them, with the recipe of the job
              ``build`` (CPython from uv, ``tools/build-requirements.txt`` with its hashes, ``SOURCE_DATE_EPOCH`` = commit
              date, umask 022), from a fresh clone of the checkout, so that the checkout itself stays as it was; writes
              ``SHA256SUMS`` and ``TRIAL-BUILD.json`` (``windows_cell.py`` refuses a qualifying run that finds it);
* ``pack``    the P8-B-W store (about 15 KiB) as ONE line of ``GITHUB_OUTPUT``: a job output, not an artifact;
* ``unpack``  the same store in the Windows job, from the environment variable ``TRIAL_STORE``;
* ``show``    prints a report directory in the log of the job: without an artifact, the log is the only evidence left.

The log of a job reads workflow commands (``::add-mask::``, ``::stop-commands::``...) in what a step prints, on stdout as on
stderr. Every value this tool prints that it did not write itself (a file name, a path, a ref) goes through ``logged``: escaped as
the data of a command (``%``, CR, LF, the rules of GitHub), so that it never ends its line, every other control character and line
separator too, and ``#``, so that no legacy ``##[command]`` can form in it; and no line begins with such a value. The text of a
file, and what the programs this tool runs print (``git``, ``uv``, the build), are printed between ``stop-commands``. What others
word (``argparse``: usage, help, errors; a refusal, an exception and its traceback, a warning) goes through ``said``: cut into its
lines, each one escaped and begun by ``| ``. ``main`` lets nothing out: no exception, ``SystemExit`` included, reaches the
interpreter, which would print it as it is.

What a trial does not cover: the bytes of the Linux wheel installed on Windows (it is rebuilt there), the single verdict
of the five time zones (``tz-aggregate`` reads the five reports: skipped), the transport and the expiry of artifacts, and
every qualifying path (B-6 reads the artifacts of ``windows-dev``).
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import subprocess
import sys
import tarfile
import traceback
import unicodedata
import warnings
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
TRIAL_PREFIX = "refs/heads/essai/"
MARKER = "TRIAL-BUILD.json"
STORE_VARIABLE = "TRIAL_STORE"
OUTPUT_LIMIT = 32000                # one Windows environment variable holds 32 767 characters at most
FILE_LIMIT, TOTAL_LIMIT = 256 * 1024, 8 * 1024 * 1024        # what ``show`` prints: the end of a file, then in all
MEASURES = ("suite", "suite-private")         # windows-dev: ``w1_suite.py``, one report per test file, never a gate
TEXT = (".json", ".jsonl", ".log", ".txt", ".csv", ".in", ".toml")


def logged(value) -> str:
    """``value`` as it may enter a line of the log of a job: one line, that no command can be read in (see the docstring)."""
    return "".join("".join(f"%{byte:02X}" for byte in char.encode("utf-8", "surrogatepass")) if char in "%#" or unicodedata.category(
        char) in ("Cc", "Zl", "Zp") else char for char in str(value))


def said(text, stream=None) -> None:
    """A text worded by others, on ``stream`` (stderr): its lines, whatever ends them, each one escaped and begun by ``| ``."""
    with contextlib.suppress(OSError, ValueError):               # a closed pipe: there is nobody left to tell
        for line in str(text).splitlines():
            print("| " + logged(line), file=stream or sys.stderr, flush=True)


class _Parser(argparse.ArgumentParser):
    """``argparse``, whose usage, help and errors quote the arguments as they are: all of it through ``said``."""

    def print_usage(self, file=None):
        said(self.format_usage(), file or sys.stdout)

    def print_help(self, file=None):
        said(self.format_help(), file or sys.stdout)

    def exit(self, status=0, message=None):
        said(message or "")
        raise SystemExit(status)

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f"refused: {message}")


def refusal(environ) -> str | None:
    ref = environ.get("GITHUB_REF") or ""
    return None if ref.startswith(TRIAL_PREFIX) else f"a trial command runs on {TRIAL_PREFIX}* only (ref {ref!r})"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(argv, **kwargs):
    """``argv``, its output printed as data (``git``, ``uv`` and the build print names of the repository)."""
    print("+", " ".join(logged(a) for a in argv), flush=True)
    done = subprocess.run([str(a) for a in argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          **kwargs)
    token = secrets.token_hex(16)
    print(f"::stop-commands::{token}", flush=True)
    sys.stdout.buffer.write(done.stdout if done.stdout.endswith(b"\n") or not done.stdout else done.stdout + b"\n")
    sys.stdout.buffer.flush()
    print(f"::{token}::", flush=True)
    done.check_returncode()


def build(output: Path, *, cpython: str, uv: str, work: Path, python: Path | None = None, root: Path = ROOT) -> dict:
    """The distribution of HEAD of ``root`` in ``output`` (fresh). ``python``: an interpreter that already holds the
    build requirements (the local replay); by default uv makes one, as the job ``build`` does."""
    if output.exists() or work.exists():
        raise SystemExit(f"refused: fresh output and work directories required ({logged(output)}, {logged(work)})")
    work.mkdir(parents=True)
    try:
        env = {**os.environ, "UV_NO_CONFIG": "1", "UV_PYTHON_INSTALL_DIR": str(work / "uv-python"),
               "UV_PYTHON_BIN_DIR": str(work / "uv-bin"), "PYTHONUTF8": "1"}
        if python is None:
            _run([uv, "python", "install", "--no-bin", cpython], env=env)
            _run([uv, "venv", "--managed-python", "--python", cpython, work / "env"], env=env)
            python = work / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            _run([uv, "pip", "install", "--python", python, "--no-deps", "--require-hashes", "-r",
                  root / "tools/build-requirements.txt"], env=env)
        source = work / "source"
        _run(["git", "clone", "--quiet", "--no-hardlinks", root, source])
        git = ["git", "-C", str(source)]
        commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        expected = os.environ.get("GITHUB_SHA")
        if expected and commit != expected:
            raise SystemExit(f"refused: the clone is at {logged(commit)}, not at GITHUB_SHA {logged(expected)}")
        epoch = subprocess.run([*git, "log", "-1", "--format=%ct", "HEAD"], check=True, capture_output=True,
                               text=True).stdout.strip()
        output.mkdir(parents=True)
        mask = os.umask(0o022)
        try:
            _run([python, "-B", "-m", "build", "--no-isolation", "--outdir", output.resolve()], cwd=source,
                 env={**env, "SOURCE_DATE_EPOCH": epoch, "MEMORY_OS_BUILD_SOURCE_COMMIT": commit})
        finally:
            os.umask(mask)
        files = {path.name: sha256(path) for path in sorted(output.iterdir())}
        (output / "SHA256SUMS").write_bytes("".join(f"{d}  {n}\n" for n, d in files.items()).encode())
        record = {"trial": True, "commit": commit, "platform": sys.platform, "files": files,
                  "note": "built in the job that uses it (trial branch, no artifact): never a candidate of a release"}
        (output / MARKER).write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return record
    finally:
        shutil.rmtree(work, ignore_errors=True)


def pack(directory: Path) -> str:
    """The regular files of ``directory`` as one base64 line (tar, xz); refused when a job could not receive it."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:xz", preset=9) as tar:
        for path in sorted(directory.rglob("*")):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise SystemExit(f"refused: not a regular file: {logged(path)}")
            if path.is_file():
                info = tarfile.TarInfo(path.relative_to(directory).as_posix())
                info.size, info.mode = path.stat().st_size, 0o644
                with path.open("rb") as stream:
                    tar.addfile(info, stream)
    text = base64.b64encode(raw.getvalue()).decode("ascii")
    if len(text) > OUTPUT_LIMIT:
        raise SystemExit(f"refused: {len(text)} characters, more than the {OUTPUT_LIMIT} a job output may carry here")
    return text


def unpack(text: str, output: Path) -> list:
    if output.exists():
        raise SystemExit(f"refused: fresh output directory required ({logged(output)})")
    names = []
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(text, validate=True)), mode="r:xz") as tar:
        for member in tar:
            name = PurePosixPath(member.name)
            if not member.isfile() or name.is_absolute() or ".." in name.parts or "\\" in member.name or ":" in member.name \
                    or any(ord(char) < 32 or ord(char) == 127 for char in member.name):          # a control character: CR, LF...
                raise SystemExit(f"refused: unexpected member {logged(repr(member.name))}")
            target = output.joinpath(*name.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(member).read())
            names.append(member.name)
    return sorted(names)


def junit_text(path: Path) -> tuple:
    """(the text, the number of cases really PLAYED) of a JUnit report: every skip with its reason, every failure and error
    with the end of its text, then the counts LAST (``show`` keeps the end of a text that is too long)."""
    cases, skipped, bad = 0, [], []
    for case in ET.parse(path).getroot().iter("testcase"):
        cases += 1
        name = f"{case.get('classname')}::{case.get('name')}"
        skip = case.find("skipped")
        if skip is not None:
            skipped.append(f"SKIPPED {name}: {(skip.get('message') or '')[:300]}")
        for kind in ("failure", "error"):
            for element in case.findall(kind):
                bad.append(f"{kind.upper()} {name}: {element.get('message')}\n{(element.text or '')[-4000:]}")
    played = cases - len(skipped)
    counts = f"{cases} cases: {played} played, {len(skipped)} skipped, {len(bad)} failures or errors"
    return "\n".join([*skipped, *bad, *([] if played else ["NOTHING WAS PLAYED: this report proves nothing"]), counts]), played


def show(directory: Path, write=print) -> int:
    """Every readable file under ``directory``, one group each. What is printed is data: no line of it can be read as a
    workflow command (``stop-commands``). 1 when there is nothing to show, or when a JUnit report of a gate played no case
    at all (all skipped, or none): named at the end. The per-file reports of the suites of ``windows-dev`` (``MEASURES``,
    never a gate) are named too, without failing: a module for another system has no case there."""
    files = [path for path in directory.rglob("*") if path.is_file() and not path.is_symlink()] if directory.is_dir() else []
    files.sort(key=lambda path: (path.relative_to(directory).parts[0] in MEASURES, path))       # what decides comes first
    if not files:
        write(f"nothing to show in {logged(directory)}")
        return 1
    left, token, empty, measured = TOTAL_LIMIT, secrets.token_hex(16), [], []
    for path in files:
        name, size = path.relative_to(directory).as_posix(), path.stat().st_size
        if path.suffix == ".xml":
            try:
                text, played = junit_text(path)
            except (ET.ParseError, OSError) as exc:
                text, played = f"not readable as JUnit: {type(exc).__name__}: {exc}", 0
            if not played:
                (measured if path.relative_to(directory).parts[0] in MEASURES else empty).append(name)
        elif path.suffix in TEXT:
            try:
                with path.open("rb") as stream:
                    stream.seek(max(0, size - FILE_LIMIT))
                    text = stream.read().decode("utf-8", "replace")
            except OSError as exc:                       # its text, path included, is printed as data below
                text = f"not readable: {type(exc).__name__}: {exc}"
        else:
            text = "(not printed)"
        text = text[-min(FILE_LIMIT, left):] if left > 0 else "(total limit reached)"
        left -= len(text)
        write(f"::group::{logged(name)} ({size} bytes)")
        write(f"::stop-commands::{token}")
        write(text)
        write(f"::{token}::")
        write("::endgroup::")
    write(f"{len(files)} files; JUnit reports without any case played: {len(empty)} of a gate, {len(measured)} measures")
    write(f"::stop-commands::{token}")
    for title, names in (("NO CASE PLAYED", empty), ("no case played (measure only)", measured)):
        for name in names:
            write(f"{title}: {logged(name)}")
    write(f"::{token}::")
    return 1 if empty else 0


def main(argv=None, environ=None) -> int:
    """``run``; whatever it raises ends here, escaped (stderr is read for commands too): a refusal gives its text and 1, a refusal of
    the arguments 2, an interruption 130, any other error its traceback and 3."""
    with warnings.catch_warnings():
        warnings.showwarning = lambda message, category, *_, **__: said(f"{category.__name__}: {message}")
        try:
            code = run(argv, environ)
            sys.stdout.flush()                                   # a closed pipe is met here, not by the interpreter at its end
            return code
        except SystemExit as exc:
            if exc.code is None or isinstance(exc.code, int):
                return exc.code or 0
            said(exc.code)
            return 1
        except KeyboardInterrupt:
            said("refused: interrupted")
            return 130
        except BrokenPipeError:
            with contextlib.suppress(OSError, ValueError):       # nothing more can be written there: not at the exit either
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            said("refused: the reader of the output has gone")
            return 3
        except BaseException:
            said("refused: unexpected error; its traceback, escaped:\n" + traceback.format_exc())
            return 3


def run(argv=None, environ=None) -> int:
    environ = os.environ if environ is None else environ
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = _Parser(prog="trial_ci.py", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    dist = commands.add_parser("dist")
    dist.add_argument("--cpython", required=True)
    dist.add_argument("--uv", default="uv")
    dist.add_argument("--python", type=Path, help="local replay: an interpreter that holds the build requirements")
    for name in ("dist", "unpack"):
        (dist if name == "dist" else commands.add_parser(name)).add_argument("--output", type=Path, required=True)
    for name in ("pack", "show"):
        commands.add_parser(name).add_argument("--input", type=Path, required=True)
    args = parser.parse_args(argv)
    refused = refusal(environ)
    if refused:
        said(f"refused: {refused}")
        return 2
    if args.command == "dist":
        work = Path(environ.get("RUNNER_TEMP") or ".").resolve() / "trial-build"
        print(logged(json.dumps(build(args.output, cpython=args.cpython, uv=args.uv, work=work, python=args.python))))
        return 0
    if args.command == "pack":
        text = pack(args.input)
        with open(environ["GITHUB_OUTPUT"], "a", encoding="ascii", newline="\n") as stream:
            stream.write(f"store={text}\n")
        print(f"{len(text)} characters handed over as the job output 'store'")
        return 0
    if args.command == "unpack":
        print(logged(json.dumps(unpack(environ.get(STORE_VARIABLE) or "", args.output))))
        return 0
    return show(args.input)


if __name__ == "__main__":
    sys.unraisablehook = lambda raised: said(f"ignored: {raised.exc_type.__name__}: {raised.exc_value} in {raised.object!r}")
    raise SystemExit(main())
