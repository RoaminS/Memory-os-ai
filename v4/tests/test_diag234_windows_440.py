"""4.4.0, #234 (Lot 2, chantier 6): the last raw diagnostics of the Windows foreground path, aligned on the closed list
of ``diagnostics`` (SETUP_4_1_0.md §8): a listed class name or ``other`` (``exception_label``), plus the Windows error
NUMBER where there is one (``os_error_label``), never a foreign message, a localized text or a path; a refusal
of ours keeps its own short ASCII message, and a refusal of ``serve`` may name a file (an unsafe token file
with the error's own text), a limit declared in README.md (4.4.0, Point B PB-36 (a)).

Sites (``ops/quickstart.py`` unless named; the contract's numbers are those of 46f7901):

- the end of an auxiliary job and the stop of the temporary server (``_foreground_end_job``, ``_foreground_stop``:
  ``terminate_error``, ``event_error``), the ``finally`` of the apply (``_foreground_finish``: ``foreground_stop``,
  ``foreground_stop_retry``) and the forwarding of ``serve`` (``ops/serve.py``: ``serve_stop_not_forwarded``);
- the three W7-FIX3 refusals of the same pattern (``_foreground_path_checks``, ``_apply_foreground``);
- "trust in any code": an answer of the auxiliary is ours only with a code of ``AUX_REFUSAL_CODES`` AND a printable
  ASCII message of at most ``AUX_ERROR_MAX`` characters (``_aux_failure``); the child reduces a refusal of ours that
  carries another code the same way (``RELAY_AUX_SCRIPT``);
- the raw ``{phase}-aux.out``/``.err`` of the auxiliary: reduced to facts (``stderr``: ``bytes``, ``exception_types``)
  and removed from the journal once its job was SEEN EMPTY (``raw_removed``, ``raw_error``); kept, unread, otherwise.

Groups, as in the other native Windows modules (``test_w7fix2_windows_430.py``):

- ``test_decision_*`` (every system): the product's functions with fake jobs and fake spawns, the product's auxiliary
  script run with a replaced probe, and a static guard of the two modules;
- ``test_windows_*`` (Windows only, collected by the P1 gate of ``windows-cell``, no step variable, no venv: the tree
  under test on ``PYTHONPATH``): real Windows errors (``_winfs``), a file held open, and the real auxiliary in its Job
  Object read by ``_foreground_aux``;
- ``test_posix_*`` (POSIX only): real POSIX errors carry no ``winerror``; an unlisted subclass is ``other``.

Each prints its measures on a line starting ``DIAG234-MEASURE``: booleans, labels of the closed list, sizes and
fingerprints only. Nothing secret is planted: the planted text is a marker registered with the report guard
(``secret_guard_430``, whose NATIVE rule covers the ``_440`` modules), still never echoed in an assertion. The tests of
the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace

from memory_os_v4 import _winfs
from memory_os_v4.ops import quickstart as qs
from memory_os_v4.ops import serve
from memory_os_v4.ops.diagnostics import exception_label, os_error_label
import secret_guard_430 as _guard

WINDOWS = os.name == "nt"
SRC = Path(qs.__file__).resolve().parents[2]          # the v4/src of the tree under test (never an installed copy)
SENTINEL = "Diag234Leak7c3eSentinelError"
PLANTED = "planted-marker-diag234-5b8e"
# Both registered with the report guard: nothing this module gives out through pytest may hold one.
_guard.plant(SENTINEL, PLANTED)
LABEL = re.compile(r"^[A-Za-z][A-Za-z0-9_.]* \(winerror (?:None|[0-9]+)\)$")
RELAY_OK = {"connected": True, "tool_count": 9, "real_client_usage": "unmeasured"}


def measure(name, **values):
    print("DIAG234-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True, default=str), flush=True)


def _foreign(winerror=None, *, raises=False, base=OSError):
    """A class of NO listed name (its name is SENTINEL) whose ``winerror`` property gives ``winerror`` (or raises)."""
    def number(self):
        if raises:
            raise RuntimeError("winerror unreadable " + PLANTED)
        return winerror
    return type(SENTINEL, (base,), {"winerror": property(number)} if base is OSError else {})


def _listed(winerror=None):
    """A real ``PermissionError`` (a listed class) whose message names the planted text, with ``winerror``."""
    error = PermissionError(13, "denied " + PLANTED)
    error.winerror = winerror
    return error


def _clock():
    ticks = iter(range(100_000))
    return lambda: next(ticks) * 0.5


class _Job:
    """A fake Job Object: ``terminate_job`` raises ``error`` (or empties the job); ``active`` processes until then."""

    def __init__(self, error=None, active=1):
        self.error, self.active, self.pid, self.returncode, self.terminated, self.closed = error, active, 4321, None, 0, False

    def terminate_job(self, code=1):
        self.terminated += 1
        if self.error is not None:
            raise self.error
        self.active, self.returncode = 0, code

    def active_processes(self):
        return self.active

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired("job", timeout)

    def close(self):
        self.closed = True


class _FakeAux:
    """A fake auxiliary job: exits with ``code`` (None: never) once waited for; ``stubborn``: never seen empty."""

    def __init__(self, code=1, stubborn=False):
        self.code, self.stubborn, self.returncode, self.terminated, self.closed = code, stubborn, None, 0, False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.code is None:
            raise subprocess.TimeoutExpired("aux", timeout)
        self.returncode = self.code
        return self.code

    def active_processes(self):
        return 1 if self.stubborn or self.returncode is None else 0

    def terminate_job(self, code=1):
        self.terminated += 1
        if self.returncode is None:
            self.returncode = code

    def close(self):
        self.closed = True


def _line(answer: dict) -> bytes:
    return (json.dumps(answer) + "\n").encode("ascii")


def _run_aux(monkeypatch, work, *, stdout=b"", stderr=b"", job=None, **options):
    """``_foreground_aux`` reading a fake auxiliary that wrote ``stdout`` and ``stderr`` into the product's files:
    ``(QuickstartError or None, the aux record, the fake job)``."""
    job = job or _FakeAux()

    def spawn(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
        os.write(stdout_fd, stdout)
        os.write(stderr_fd, stderr)
        return job
    monkeypatch.setattr(qs, "_foreground_aux_spawn", spawn)
    work.mkdir()
    foreground = {}
    try:
        qs._foreground_aux(foreground, "relay", ["aux"], workdir=work, sleep=lambda s: None, **options)
        error = None
    except qs.QuickstartError as exc:
        error = exc
    return error, foreground["aux"]["relay"], job


def _leaks(*texts) -> bool:
    joined = "".join(texts)
    return SENTINEL in joined or PLANTED in joined


# ---- diagnostics.os_error_label

def test_decision_234_os_error_label_keeps_a_listed_name_and_an_integer_winerror_only():
    """``os_error_label`` = ``exception_label`` + `` (winerror N)``: a listed class keeps its name, any other class is
    ``other`` (one that merely shares a listed name too); N is kept only when it is exactly an ``int`` (not a bool,
    not an int subclass that could format itself as any text, not a property that raises); the message is never
    read."""

    class _Text(int):
        def __format__(self, spec):
            return PLANTED

        def __str__(self):
            return PLANTED
    cases = {
        "listed, no winerror": (OSError(5, "io " + PLANTED), "OSError (winerror None)"),
        "listed, winerror 5": (_listed(5), "PermissionError (winerror 5)"),
        "listed, winerror text": (_listed(PLANTED), "PermissionError (winerror None)"),
        "foreign, winerror text": (_foreign(PLANTED)("x " + PLANTED), "other (winerror None)"),
        "foreign, winerror 7": (_foreign(7)("x " + PLANTED), "other (winerror 7)"),
        "foreign, winerror True": (_foreign(True)("x"), "other (winerror None)"),
        "foreign, int subclass": (_foreign(_Text(9))("x"), "other (winerror None)"),
        "foreign, winerror raises": (_foreign(raises=True)("x"), "other (winerror None)"),
        "shadow of a listed name": (type("PermissionError", (OSError,), {})("x " + PLANTED), "other (winerror None)"),
        "not an OSError": (RuntimeError("x " + PLANTED), "RuntimeError (winerror None)"),
    }
    labels = {name: os_error_label(error) for name, (error, _) in cases.items()}
    measure("diag234_os_error_label", labels=labels)
    assert labels == {name: expected for name, (_, expected) in cases.items()}, labels
    assert all(LABEL.match(label) for label in labels.values()) and not _leaks(*labels.values())
    assert exception_label(_listed(5)) == "PermissionError"           # the name part IS exception_label


# ---- sites 1, 3, 4, 5, 6 (and serve.py:251)

def test_decision_234_the_end_of_an_auxiliary_job_records_a_listed_name_and_a_number():
    """Site 1 (``_foreground_end_job``): a ``terminate_job`` that raises a foreign class gives ``other (winerror N)``,
    a listed one its name and number; never the class name, the message or the path."""
    seen = {}
    for name, error in (("foreign", _foreign()("cannot end " + PLANTED)), ("foreign, winerror 5", _foreign(5)("x")),
                        ("listed", _listed()), ("listed, winerror 5", _listed(5))):
        out = qs._foreground_end_job(_Job(error=error), clock=_clock(), sleep=lambda s: None)
        seen[name] = {"terminate_error": out.get("terminate_error"), "outcome": out["outcome"]}
    measure("diag234_end_job", seen=seen)
    assert {name: value["terminate_error"] for name, value in seen.items()} == {
        "foreign": "other (winerror None)", "foreign, winerror 5": "other (winerror 5)",
        "listed": "PermissionError (winerror None)", "listed, winerror 5": "PermissionError (winerror 5)"}, seen
    assert all(value["outcome"] == "unconfirmed" for value in seen.values()), seen
    assert not _leaks(json.dumps(seen))


def test_decision_234_the_stop_records_listed_names_for_the_event_and_the_termination():
    """Sites 3 and 4 (``_foreground_stop``): the event that cannot be sent and the job that cannot be terminated are
    recorded by listed name and number; the outcome stays ``unconfirmed`` and ``stopped`` is never set."""
    seen = {}
    for name, error in (("foreign", _foreign()("no event " + PLANTED)), ("listed", _listed(6))):
        def kill(pid, event, error=error):
            raise error
        foreground = {"child": _Job(error=error)}
        out = qs._foreground_stop(foreground, kill=kill, clock=_clock(), sleep=lambda s: None)
        seen[name] = {**{key: out.get(key) for key in ("event_error", "terminate_error", "outcome")},
                      "stopped": "stopped" in foreground, "leaked": _leaks(json.dumps(out, default=str))}
    measure("diag234_stop", seen=seen)
    assert seen == {"foreign": {"event_error": "other (winerror None)", "terminate_error": "other (winerror None)",
                                "outcome": "unconfirmed", "stopped": False, "leaked": False},
                    "listed": {"event_error": "PermissionError (winerror 6)",
                               "terminate_error": "PermissionError (winerror 6)", "outcome": "unconfirmed",
                               "stopped": False, "leaked": False}}, seen


def test_decision_234_the_finally_records_a_listed_name_when_the_stop_raises(monkeypatch):
    """Sites 5 and 6 (``_foreground_finish``): a stop that raises is recorded by listed name or ``other`` (a foreign
    class, or one that merely shares a listed name); the closes still run."""
    raised = iter([_foreign(base=Exception)("stop " + PLANTED), RuntimeError("stop " + PLANTED),
                   type("RuntimeError", (Exception,), {})("shadow " + PLANTED), KeyError(PLANTED)])

    def stop(foreground, **kwargs):
        raise next(raised)
    monkeypatch.setattr(qs, "_foreground_stop", stop)
    seen = {}
    for name in ("first", "second"):
        child = _Job()
        progress = {}
        qs._foreground_finish({"child": child}, progress)
        seen[name] = {"stop": progress.get("foreground_stop"), "retry": progress.get("foreground_stop_retry"),
                      "closed": child.closed and progress.get("foreground_job_closed") is True,
                      "leaked": _leaks(json.dumps(progress, default=str))}
    measure("diag234_finish", seen=seen)
    unconfirmed = {"outcome": "unconfirmed"}
    assert seen == {"first": {"stop": {**unconfirmed, "error": "other"}, "retry": {**unconfirmed, "error": "RuntimeError"},
                              "closed": True, "leaked": False},
                    "second": {"stop": {**unconfirmed, "error": "other"}, "retry": {**unconfirmed, "error": "KeyError"},
                               "closed": True, "leaked": False}}, seen


class _Signals:
    """A fake ``signal`` module for ``serve.run_foreground_windows``."""
    SIGINT, SIGBREAK, CTRL_BREAK_EVENT = 2, 21, 1

    def __init__(self):
        self.handlers = {self.SIGINT: "default-int", self.SIGBREAK: "default-break"}

    def signal(self, signum, handler):
        previous, self.handlers[signum] = self.handlers[signum], handler
        return previous


def test_decision_234_serve_reports_a_failed_forwarding_by_class_and_number(capsys):
    """``ops/serve.py`` (Windows ``serve``): a Ctrl+Break that cannot be forwarded to the child is reported in
    ``serve_stop_not_forwarded`` by listed name and number only (``os_error_label``), the child never killed."""
    seen = {}
    for name, error in (("foreign", _foreign()("no group " + PLANTED)), ("listed", _listed(87))):
        signals = _Signals()

        class Child:
            pid, returncode, pressed = 4242, None, False

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                if not self.pressed:
                    self.pressed = True
                    signals.handlers[signals.SIGBREAK](signals.SIGBREAK, None)
                    raise subprocess.TimeoutExpired("server", timeout)
                self.returncode = 0
                return 0

        def kill(pid, event, error=error):
            raise error
        child = Child()
        code = serve.run_foreground_windows(["python"], {}, popen=lambda argv, **kwargs: child, signals=signals,
                                            kill=kill)
        err = capsys.readouterr().err
        report = json.loads(err)
        seen[name] = {"code": code, "report_code": report.get("code"), "errors": report.get("errors"),
                      "leaked": _leaks(err)}
    measure("diag234_serve_forwarding", seen=seen)
    assert seen == {"foreign": {"code": 0, "report_code": "serve_stop_not_forwarded",
                                "errors": ["other (winerror None)"], "leaked": False},
                    "listed": {"code": 0, "report_code": "serve_stop_not_forwarded",
                               "errors": ["PermissionError (winerror 87)"], "leaked": False}}, seen


# ---- site 7: trust in any code

def test_decision_234_a_code_outside_our_refusals_is_never_trusted(monkeypatch, tmp_path):
    """Site 7 (``_foreground_aux`` → ``_aux_failure``): a failed answer is ours only with a code of the closed list
    ``AUX_REFUSAL_CODES`` AND a printable ASCII message of 1 to ``AUX_ERROR_MAX`` characters; then it is kept with its
    code. Anything else is a foreign exception: a listed class name or ``other``, code ``relay_probe_failed``; an
    unknown code is never echoed (an empty error: the exit code). The record says what the message says."""
    assert qs.AUX_REFUSAL_CODES == frozenset({"quickstart_refused", "relay_probe_failed"})
    assert qs.AUX_ERROR_MAX == 512 and qs._aux_failure(None) == (None, "relay_probe_failed")
    longest = "A" * qs.AUX_ERROR_MAX
    refused = "Relay handshake version differs"
    ours = {"ok": False, "code": "quickstart_refused"}
    unknown = {"ok": False, "code": "leak_" + hashlib.sha256(b"diag234").hexdigest()[:8]}
    cases = {
        "unknown code, free text": ({**unknown, "error": "upstream " + PLANTED}, "other", "relay_probe_failed"),
        "unknown code, raw class": ({**unknown, "error": SENTINEL}, "other", "relay_probe_failed"),
        "unknown code, listed name": ({**unknown, "error": "TimeoutError"}, "TimeoutError", "relay_probe_failed"),
        "unknown code, empty": ({**unknown, "error": ""}, "exit code 1", "relay_probe_failed"),
        "no code, unlisted (W7-FIX2)": ({"ok": False, "code": None, "error": SENTINEL}, "other", "relay_probe_failed"),
        "ours": ({**ours, "error": refused}, refused, "quickstart_refused"),
        "ours, the step's code": ({"ok": False, "code": "relay_probe_failed", "error": "The relay check refused (ours)"},
                                  "The relay check refused (ours)", "relay_probe_failed"),
        "ours, longest": ({**ours, "error": longest}, longest, "quickstart_refused"),
        "ours, too long": ({**ours, "error": longest + "A"}, "other", "relay_probe_failed"),
        "ours, two lines": ({**ours, "error": refused + "\n" + PLANTED}, "other", "relay_probe_failed"),
        "ours, not ASCII": ({**ours, "error": refused + " é " + PLANTED}, "other", "relay_probe_failed"),
        "ours, control": ({**ours, "error": refused + " \x1b[31m" + PLANTED}, "other", "relay_probe_failed"),
        "ours, empty": ({**ours, "error": ""}, "exit code 1", "relay_probe_failed"),
    }
    seen = {}
    for index, (name, (line, expected, code)) in enumerate(cases.items()):
        error, record, job = _run_aux(monkeypatch, tmp_path / f"case-{index}", stdout=_line(line))
        text = str(error) if error is not None else ""
        seen[name] = {"raised": error is not None, "code": getattr(error, "code", None) == code,
                      "named": f"({expected})" in text, "record": record.get("error") == expected,
                      "closed": job.closed, "leaked": _leaks(text, json.dumps(record))}
    measure("diag234_trust_in_any_code", seen=seen)
    assert all(value == {"raised": True, "code": True, "named": True, "record": True, "closed": True, "leaked": False}
               for value in seen.values()), seen


# ---- site 2: the raw files of the auxiliary

def test_decision_234_the_raw_output_of_the_auxiliary_is_reduced_to_listed_facts_and_removed(monkeypatch, tmp_path):
    """Site 2 (``_foreground_aux``): once the auxiliary's job was SEEN EMPTY (exited, or expired and ended), its raw
    ``relay-aux.out``/``.err`` leave the journal: the record keeps ``stderr`` = its size and the class names of the
    closed list found in its last ``AUX_STDERR_TAIL`` bytes (a partial first line is not judged), ``raw_removed``;
    a removal that fails is recorded by listed name and number, never fatal. A job NOT seen empty leaves both files
    untouched and unread. An empty standard error is not read at all (one ``os.read``: the answer)."""
    traceback = ("Traceback (most recent call last):\n  File \"<string>\", line 4, in <module>\n"
                 "ModuleNotFoundError: x\n" + SENTINEL + ": " + PLANTED + "\n").encode("ascii")
    failed = _line({"ok": False, "code": None, "error": "ModuleNotFoundError"})
    seen = {}

    def files(work):
        return {path.name: PLANTED.encode() in path.read_bytes() for path in sorted(work.iterdir())}
    # 1. A failed check: reduced to facts, both files removed.
    error, record, _ = _run_aux(monkeypatch, tmp_path / "failed", stdout=failed, stderr=traceback)
    seen["failed"] = {"code": getattr(error, "code", None), "stderr": record.get("stderr"),
                      "raw_removed": record.get("raw_removed"), "raw_error": record.get("raw_error"),
                      "files": files(tmp_path / "failed"), "leaked": _leaks(str(error), json.dumps(record))}
    # 2. A success: removed too.
    error, record, _ = _run_aux(monkeypatch, tmp_path / "success", stdout=_line({"ok": True, "result": RELAY_OK}),
                                job=_FakeAux(code=0))
    seen["success"] = {"error": error is not None, "stderr": record.get("stderr"),
                       "raw_removed": record.get("raw_removed"), "files": files(tmp_path / "success")}
    # 3. Expired, its job terminated and seen empty: removed, the expiration unchanged.
    error, record, _ = _run_aux(monkeypatch, tmp_path / "expired", stderr=traceback, job=_FakeAux(code=None),
                                deadline=3.0, clock=_clock())
    seen["expired"] = {"code": getattr(error, "code", None), "confirmed": record.get("confirmed"),
                       "stderr": record.get("stderr"), "raw_removed": record.get("raw_removed"),
                       "files": files(tmp_path / "expired")}
    # 4. A job never seen empty: both files kept, neither read nor judged.
    error, record, _ = _run_aux(monkeypatch, tmp_path / "stubborn", stdout=_line({"ok": True, "result": RELAY_OK}),
                                stderr=traceback, job=_FakeAux(code=0, stubborn=True), clock=_clock())
    seen["stubborn"] = {"code": getattr(error, "code", None), "error": record.get("error"),
                        "judged": sorted({"stderr", "raw_removed", "raw_error"} & set(record)),
                        "files": sorted(files(tmp_path / "stubborn"))}
    # 5. The removal of one file fails: named by class and number, the other removed, the check unchanged.
    real_unlink = os.unlink

    def unlink(path, *args, **kwargs):
        if str(path).endswith("relay-aux.err"):
            refusal = PermissionError(13, "held by another program " + PLANTED, str(path))
            refusal.winerror = 32
            raise refusal
        return real_unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(qs.os, "unlink", unlink)
        error, record, _ = _run_aux(monkeypatch, tmp_path / "held", stdout=failed, stderr=b"KeyError: k\n")
    seen["held"] = {"code": getattr(error, "code", None), "stderr": record.get("stderr"),
                    "raw_removed": record.get("raw_removed"), "raw_error": record.get("raw_error"),
                    "files": sorted(files(tmp_path / "held")), "leaked": _leaks(json.dumps(record))}
    # 6. The reads: an empty standard error is never read; a non-empty one once, bounded.
    reads = {}
    real_read = os.read
    for name, stderr in (("quiet", b""), ("noisy", b"KeyError: k\n")):
        asked = []
        with monkeypatch.context() as patch:
            patch.setattr(qs.os, "read", lambda fd, n, asked=asked: (asked.append(n), real_read(fd, n))[1])
            _run_aux(monkeypatch, tmp_path / name, stdout=failed, stderr=stderr)
        reads[name] = asked
    # 7. Only the tail is judged, its partial first line dropped (a foreign "ShadowValueError" cut into "ValueError").
    after_cut = b"ValueError: cut here\n"
    filler = b"z" * (qs.AUX_STDERR_TAIL - len(after_cut) - len(b"KeyError: tail\n") - 1) + b"\n"
    tail = after_cut + filler + b"KeyError: tail\n"
    big = b"OSError: head\n" + b"Shadow" + tail
    _, record, _ = _run_aux(monkeypatch, tmp_path / "big", stdout=failed, stderr=big)
    seen["big"] = {"tail_is_exact": len(tail) == qs.AUX_STDERR_TAIL, "stderr": record.get("stderr")}
    measure("diag234_raw_files", seen=seen, reads=reads)
    facts = {"bytes": len(traceback), "exception_types": ["ModuleNotFoundError", "other"]}
    assert seen["failed"] == {"code": "relay_probe_failed", "stderr": facts, "raw_removed": True, "raw_error": None,
                              "files": {}, "leaked": False}, seen["failed"]
    assert seen["success"] == {"error": False, "stderr": {"bytes": 0, "exception_types": []}, "raw_removed": True,
                               "files": {}}, seen["success"]
    assert seen["expired"] == {"code": "relay_probe_expired", "confirmed": True, "stderr": facts, "raw_removed": True,
                               "files": {}}, seen["expired"]
    assert seen["stubborn"] == {"code": "relay_probe_failed", "error": "aux_unconfirmed", "judged": [],
                                "files": ["relay-aux.err", "relay-aux.out"]}, seen["stubborn"]
    assert seen["held"] == {"code": "relay_probe_failed", "stderr": {"bytes": 12, "exception_types": ["KeyError"]},
                            "raw_removed": False, "raw_error": "PermissionError (winerror 32)",
                            "files": ["relay-aux.err"], "leaked": False}, seen["held"]
    assert reads == {"quiet": [qs.AUX_OUTPUT_MAX + 1], "noisy": [qs.AUX_OUTPUT_MAX + 1, qs.AUX_STDERR_TAIL]}, reads
    assert seen["big"] == {"tail_is_exact": True, "stderr": {"bytes": len(big), "exception_types": ["KeyError"]}}, (
        seen["big"])


# ---- the child (RELAY_AUX_SCRIPT) and the parent, with the product's script

# The product's auxiliary script, its probe replaced (as test_w7fix2_windows_430 does it); the first line proves the
# child imports the tree under test. ``noisy``: the probe first writes a traceback of the closed list and a foreign
# class line with the planted text on its standard error. ``forged``: the probe writes itself an answer with an unknown
# code and free text, then exits 1 (a child that does not reduce, seen by the parent).
AUX_PREFIX = '''
import json, os, sys
from memory_os_v4.ops import quickstart
assert os.path.normcase(os.path.realpath(quickstart.__file__)) == {expected!r}, "not the tree under test"
async def probe(*args, **kwargs):
    kind = {kind!r}
    if {noisy!r}:
        sys.stderr.write("Traceback (most recent call last):\\n  File \\"<probe>\\", line 1, in <module>\\n"
                         "ModuleNotFoundError: x\\n" + {sentinel!r} + ": " + {planted!r} + "\\n")
        sys.stderr.flush()
    if kind == "unknown_code":
        raise quickstart.QuickstartError("upstream " + {planted!r}, code="leak_x")
    if kind == "forged":
        line = {{"ok": False, "code": "leak_x", "error": "upstream " + {planted!r}}}
        sys.stdout.buffer.write((json.dumps(line) + "\\n").encode("ascii"))
        sys.stdout.buffer.flush()
        os._exit(1)
    raise quickstart.QuickstartError("Relay handshake version differs")
quickstart._relay_probe = probe
'''
PAYLOAD = json.dumps({"python": sys.executable, "env": {}, "demo": False, "expected": {}})
EXPECTED_PARENT = {"unknown_code": ("QuickstartError", "relay_probe_failed"),
                   "forged": ("other", "relay_probe_failed"),
                   "ours": ("Relay handshake version differs", "quickstart_refused")}


def _aux_argv(kind, *, noisy):
    prefix = AUX_PREFIX.format(expected=os.path.normcase(os.path.realpath(qs.__file__)), kind=kind, noisy=noisy,
                               sentinel=SENTINEL, planted=PLANTED)
    return [sys.executable, "-B", "-c", prefix + qs.RELAY_AUX_SCRIPT, PAYLOAD]


def _child_env():
    """The interpreter of this run, with the tree under test first on its path (``-I`` would load an installed copy)."""
    rest = os.environ.get("PYTHONPATH")
    return {**os.environ, "PYTHONPATH": os.pathsep.join([str(SRC)] + ([rest] if rest else []))}


def test_decision_234_the_child_script_reduces_a_refusal_with_another_code_and_the_parent_an_unknown_code():
    """The product's ``RELAY_AUX_SCRIPT`` with a replaced probe: a ``QuickstartError`` of ours with a code outside
    ``AUX_REFUSAL_CODES`` is answered as its listed class name, code ``None`` (the child reduces it); our refusal keeps
    its code and message; a child that answers an unknown code with free text (``forged``) is reduced by the parent
    (``_aux_failure``) to ``other``. Exit 1, one valid line each. Codex W7-FIX2 r1: nothing raw of the child is
    measured or compared in an assertion message: booleans and a fingerprint only."""
    expected_child = {"unknown_code": {"ok": False, "code": None, "error": "QuickstartError"},
                      "ours": {"ok": False, "code": "quickstart_refused", "error": "Relay handshake version differs"}}
    seen = {}
    for kind, parent in EXPECTED_PARENT.items():
        done = subprocess.run(_aux_argv(kind, noisy=False), env=_child_env(), capture_output=True, timeout=180)
        answer, reason = qs._aux_answer("relay", done.stdout)
        seen[kind] = {"exit_1": done.returncode == 1, "one_valid_line": reason is None,
                      "child_reduced": answer == expected_child[kind] if kind in expected_child else None,
                      "parent": qs._aux_failure(answer) == parent,
                      "answer_sha256_12": hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()[:12],
                      "planted_in_line": PLANTED.encode() in done.stdout, "planted_in_stderr": PLANTED.encode()
                      in done.stderr}
        del done, answer, reason
    measure("diag234_aux_script", **seen)
    assert all(value["exit_1"] and value["one_valid_line"] and value["parent"] for value in seen.values()), seen
    assert seen["unknown_code"]["child_reduced"] is True and seen["ours"]["child_reduced"] is True, seen
    # only the forged child (which does not reduce) wrote the planted text, the parent reduced it
    assert {kind: value["planted_in_line"] for kind, value in seen.items()} == {
        "unknown_code": False, "forged": True, "ours": False}, seen
    assert not any(value["planted_in_stderr"] for value in seen.values()), seen


# ---- the three W7-FIX3 sites

def test_decision_234_private_directory_refusals_name_a_listed_class_only(monkeypatch, tmp_path):
    """W7-FIX3 sites (``_foreground_path_checks``: the store that cannot be read, a log path that may not be used;
    ``_apply_foreground``: a directory that cannot be created private): the refusal names a listed class or
    ``other``, never a raw class name nor its message; a listed class keeps its name (messages unchanged)."""
    from memory_os_v4 import sqlite_store
    home = tmp_path / "home"
    settings = SimpleNamespace(store_dir=home / "store", ops_dir=home / "ops", token_file=home / "http.token",
                               backup_key=home / "backup.key", port=41999)
    seen = {}
    for name, kind, label in (("foreign", _foreign(), "other"), ("listed", PermissionError, "PermissionError")):
        def refuse(path, *args, kind=kind):
            raise kind(13, "cannot read " + PLANTED)

        def safe_path(path, home_arg, kind=kind):
            if settings.ops_dir in Path(path).parents:          # the log paths (guarded), never the token or key
                raise kind(13, "a link " + PLANTED)
        with monkeypatch.context() as patch:
            patch.setattr(sqlite_store, "validate_sqlite_target", refuse)
            patch.setattr(qs, "_safe_path", safe_path)
            blocked = []
            qs._foreground_path_checks(lambda code, message: blocked.append((code, message)), settings, home,
                                       "sqlite", [])
            patch.setattr(qs, "_port_state", lambda port, **kwargs: "free")
            patch.setattr(qs, "_foreground_directory_state", lambda store: "absent")
            patch.setattr(qs, "_foreground_unsafe_directories", lambda current: [])

            def makedirs_private(directory, **kwargs):
                raise kind(13, "no private ACL " + PLANTED)
            patch.setattr(qs._winfs, "makedirs_private", makedirs_private)
            try:
                qs._apply_foreground({}, {}, settings, {}, home=home, timeout=1, clock=lambda: 0.0, progress={},
                                     record=lambda: None, leave=lambda *a: None, enter=lambda *a: 0.0, started=0.0)
                applied = None
            except qs.QuickstartError as exc:
                applied = exc
        messages = [message for _, message in blocked]
        seen[name] = {"codes": sorted({code for code, _ in blocked}), "count": len(blocked),
                      "store_named": any(f"cannot be read ({label});" in message for message in messages),
                      "log_named": any(f"({label}: a link on its path" in message for message in messages),
                      "apply_code": getattr(applied, "code", None),
                      "apply_named": f"could not be created private ({label});" in str(applied),
                      "leaked": _leaks(str(applied), *messages)}
    measure("diag234_w7fix3_sites", seen=seen)
    for value in seen.values():
        assert value["codes"] == ["private_directory_unsafe"] and value["count"] >= 2, seen
        assert value["store_named"] and value["log_named"], seen
        assert value["apply_code"] == "preflight_changed" and value["apply_named"] and not value["leaked"], seen


# ---- static guard

def _class_of(node) -> bool:
    """``type(...)`` or ``<anything>.__class__``: the class of a value."""
    return ((isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "type")
            or (isinstance(node, ast.Attribute) and node.attr == "__class__"))


def _raw_text_of_exceptions(tree) -> list:
    """(line, kind) of every raw TEXT of a caught exception in the functions of the #234 path (``_foreground*``,
    ``_aux_*``): ``str(e)``, ``repr(e)``, ``format(e)``, an f-string ``{e}`` or ``e.args``/``e.strerror``/``e.filename``
    of a name bound by ``except ... as e`` in that function (review of Lot 2: the guard saw only class names)."""
    found = []
    for function in ast.walk(tree):
        if not (isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
                and function.name.startswith(("_foreground", "_aux_"))):
            continue
        caught = {node.name for node in ast.walk(function) if isinstance(node, ast.ExceptHandler) and node.name}
        for node in ast.walk(function):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in {"str", "repr", "format"} and node.args
                    and isinstance(node.args[0], ast.Name) and node.args[0].id in caught):
                found.append((node.lineno, f"{node.func.id}(exception)"))
            elif (isinstance(node, ast.FormattedValue) and isinstance(node.value, ast.Name)
                  and node.value.id in caught):
                found.append((node.lineno, "f-string exception"))
            elif (isinstance(node, ast.Attribute) and node.attr in {"args", "strerror", "filename", "filename2"}
                  and isinstance(node.value, ast.Name) and node.value.id in caught):
                found.append((node.lineno, f"exception.{node.attr}"))
    return found


def _raw_sites(tree, *, names=True) -> list:
    """(line, kind) of every raw class name (``type(...).__name__``/``__qualname__``, ``x.__class__.__name__``/
    ``__qualname__``), every read of ``winerror`` and, with ``names``, every raw text of a caught exception in the
    functions of the #234 path."""
    found = []
    for node in ast.walk(tree):
        if (names and isinstance(node, ast.Attribute) and node.attr in {"__name__", "__qualname__"}
                and _class_of(node.value)):
            found.append((node.lineno, f"class.{node.attr}"))
        elif isinstance(node, ast.Attribute) and node.attr == "winerror":
            found.append((node.lineno, ".winerror"))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
              and any(isinstance(arg, ast.Constant) and arg.value == "winerror" for arg in node.args)):
            found.append((node.lineno, "getattr winerror"))
    return found + (_raw_text_of_exceptions(tree) if names else [])


def test_decision_234_the_static_guard_sees_every_raw_form():
    """Positive control of the static guard (review of Lot 2): each raw form, planted in a function of the #234 path,
    is seen; the same text outside that path, or of a name that is not a caught exception, is not."""
    planted = '''
def _foreground_planted(path):
    try:
        pass
    except OSError as exc:
        a = type(exc).__name__
        b = exc.__class__.__name__
        c = type(exc).__qualname__
        d = str(exc)
        e = f"{path}: {exc}"
        f = repr(exc)
        g = exc.strerror
        h = getattr(exc, "winerror", None)
        i = exc.winerror

def _other(path):
    try:
        pass
    except OSError as exc:
        return str(exc), f"{path}"
'''
    kinds = sorted(kind for _, kind in _raw_sites(ast.parse(planted)))
    assert kinds == sorted(["class.__name__", "class.__name__", "class.__qualname__", "str(exception)",
                            "f-string exception", "repr(exception)", "exception.strerror", "getattr winerror",
                            ".winerror"]), kinds


def test_decision_234_no_raw_class_name_or_winerror_remains_in_quickstart():
    """Static guard: ``ops/quickstart.py`` (and its auxiliary script) holds no ``type(...).__name__`` and reads no
    ``winerror``; ``ops/serve.py`` reads no ``winerror``: ``diagnostics`` is the one reader (positive control: the
    guard sees its read there)."""
    ops = SRC / "memory_os_v4" / "ops"
    quickstart = ast.parse((ops / "quickstart.py").read_text(encoding="utf-8"))
    found = {"quickstart.py": _raw_sites(quickstart), "RELAY_AUX_SCRIPT": _raw_sites(ast.parse(qs.RELAY_AUX_SCRIPT)),
             "serve.py": _raw_sites(ast.parse((ops / "serve.py").read_text(encoding="utf-8")), names=False)}
    control = _raw_sites(ast.parse((ops / "diagnostics.py").read_text(encoding="utf-8")))
    measure("diag234_static_guard", found=found, control=len(control))
    assert found == {"quickstart.py": [], "RELAY_AUX_SCRIPT": [], "serve.py": []}, found
    assert [kind for _, kind in control] == [".winerror"], control


# ---- Windows natives (P1 gate of windows-cell, no step variable)

def test_windows_234_real_windows_errors_are_labelled_by_class_and_number_only(tmp_path):
    """Real Windows errors (``_winfs._error``: ``OSError(0, FormatError(code), path, code)``, the subclass chosen by
    CPython from the number) are labelled by listed class and number only: neither the localized text nor the path;
    183 (``FileExistsError``, unlisted) is ``other`` with its number. The end of a job that raises one records the
    same. A file held open by another handle cannot be removed: ``raw_removed`` false, ``raw_error`` its label; once
    released it is removed."""
    planted_path = tmp_path / ("held-" + PLANTED)
    labels = {code: os_error_label(_winfs._error(code, planted_path)) for code in (5, 6, 32, 183)}
    end = qs._foreground_end_job(_Job(error=_winfs._error(5, planted_path)), clock=_clock(), sleep=lambda s: None)
    held = tmp_path / "relay-aux.err"
    held.write_bytes(b"KeyError: k\n")
    record, released = {}, {}
    with open(held, "rb"):
        qs._aux_remove_raw(record, held)
    kept = held.exists()
    qs._aux_remove_raw(released, held)
    measure("diag234_windows_labels", labels=labels, end=end, held=record, kept=kept, released=released,
            gone=not held.exists())
    assert labels == {5: "PermissionError (winerror 5)", 6: "OSError (winerror 6)",
                      32: "PermissionError (winerror 32)", 183: "other (winerror 183)"}, labels
    assert end["terminate_error"] == "PermissionError (winerror 5)", end
    assert record["raw_removed"] is False and re.fullmatch(r"PermissionError \(winerror (5|32)\)", record["raw_error"])
    assert kept and released == {"raw_removed": True} and not held.exists()
    assert not _leaks(json.dumps(labels), json.dumps(end), json.dumps(record))


def test_windows_234_the_relay_aux_with_a_foreign_code_and_stderr_is_reduced_end_to_end(tmp_path, monkeypatch):
    """#234 on Windows at the level of ``_foreground_aux``: the product's auxiliary script (probe replaced) in its real
    Job Object (``_winfs.JobChild``) writes a traceback with a foreign class line and the planted text on its
    standard error, then answers: a refusal of ours with an unknown code (reduced by the child to
    ``QuickstartError``), a forged line with an unknown code and free text (reduced by the parent to ``other``), or our
    refusal (kept with its code). Each: the job seen empty, ``stderr`` = size + ``['ModuleNotFoundError', 'other']``,
    the raw files removed (or ``raw_error`` labelled), neither the class name nor the planted text in the message, the
    record or any file left in the journal directory."""
    monkeypatch.setenv("PYTHONPATH", _child_env()["PYTHONPATH"])
    seen = {}
    for kind, (name, code) in EXPECTED_PARENT.items():
        foreground, work = {}, tmp_path / kind
        work.mkdir()
        try:
            qs._foreground_aux(foreground, "relay", _aux_argv(kind, noisy=True), workdir=work)
            error = None
        except qs.QuickstartError as exc:
            error = exc
        record = foreground.get("aux", {}).get("relay", {})
        stderr = record.get("stderr") or {}
        seen[kind] = {"code": getattr(error, "code", None) == code, "named": f"({name})" in str(error),
                      "record": record.get("error") == name, "confirmed": record.get("confirmed"),
                      "stderr_types": stderr.get("exception_types"), "stderr_bytes": stderr.get("bytes"),
                      "raw_removed": record.get("raw_removed"), "raw_error": record.get("raw_error"),
                      "files": {path.name: PLANTED.encode() in path.read_bytes() for path in work.iterdir()},
                      "leaked": _leaks(str(error), json.dumps(record, default=str))}
    measure("diag234_relay_aux_end_to_end", **seen)
    assert all(value["code"] and value["named"] and value["record"] and value["confirmed"] is True
               for value in seen.values()), seen
    assert all(value["stderr_types"] == ["ModuleNotFoundError", "other"] and value["stderr_bytes"]
               for value in seen.values()), seen
    for value in seen.values():
        if value["raw_removed"] is True:
            assert value["files"] == {} and value["raw_error"] is None, seen
        else:            # a handle left by another program (an antivirus): named, never fatal
            assert value["raw_removed"] is False and LABEL.match(value["raw_error"] or ""), seen
    assert not any(value["leaked"] for value in seen.values()), seen


# ---- POSIX natives

def test_posix_234_a_real_posix_error_has_no_winerror_and_an_unlisted_subclass_is_other(tmp_path):
    """POSIX: a real ``OSError`` has no ``winerror`` (``(winerror None)``); its subclass comes from ``errno``: a listed
    one keeps its name, an unlisted one (``FileExistsError``, ``NotADirectoryError``) is ``other``. A file held open is
    removed all the same (``raw_removed`` true): the Windows refusal does not exist here."""
    present = tmp_path / "present"
    present.write_bytes(b"x")

    def label(path, flags):
        try:
            fd = _winfs.open(path, flags, 0o600)
        except OSError as exc:
            return os_error_label(exc)
        os.close(fd)
        return None
    labels = {"absent": label(tmp_path / "absent", os.O_RDONLY),
              "exists": label(present, os.O_WRONLY | os.O_CREAT | os.O_EXCL),
              "not a directory": label(present / "child", os.O_RDONLY)}
    record = {}
    with open(present, "rb"):
        qs._aux_remove_raw(record, present)
    measure("diag234_posix_labels", labels=labels, held=record)
    assert labels == {"absent": "FileNotFoundError (winerror None)", "exists": "other (winerror None)",
                      "not a directory": "other (winerror None)"}, labels
    assert record == {"raw_removed": True} and not present.exists()


# The branch of the other system is not collected (a skip would block P1 on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
