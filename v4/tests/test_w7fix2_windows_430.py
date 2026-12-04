"""4.3.0, W7-FIX2: two Windows defects of the product, measured by W7-P1b and fixed (contract 4.3.0 §8, #234, #154).

- #234 (F1, ``ops/quickstart.py``): on Windows the relay probe runs in an auxiliary process (``RELAY_AUX_SCRIPT``)
  whose answer gave the RAW class name of a foreign exception, which the parent (``_foreground_aux``) put into its own
  message, journaled as ours. The POSIX invariant
  (``test_setup_secrets_410_setup::test_install_journal_reduces_an_unknown_foreign_exception_to_the_constant``) is an
  exception reduced by ``diagnostics.exception_label``: a listed class name or the constant ``other``. Now the
  auxiliary reduces it, and the parent accepts an error WITHOUT our code only when it is a listed name or ``other``.
- #154 (F6, ``scripts/memory_os_bootstrap.py``): ``write_new`` → ``windows_create_private`` created its file with
  ``os.open(O_CREAT | O_EXCL)``, which on Windows FOLLOWS a dangling symbolic link standing at the name and creates
  its target outside the private directory. Now any existing name (``lstat``) is refused before the creation, and the
  created file must be the regular file at the name (``fstat`` = ``lstat``, no reparse point) before anything is done
  by name and before its first byte.

Groups, as in the other 4.3.0 Windows modules:

- ``test_decision_*`` (every system): the auxiliary script of the product run with a replaced probe; the parent fed
  answers by a fake job; ``windows_create_private`` with the creation of Windows simulated (it follows a link).
- ``test_windows_*`` (Windows only, collected by the P1 gate of ``windows-cell``, no step variable): real links,
  a junction, the window between the check and the creation simulated on the real file system, and the real
  auxiliary process in its Job Object read by ``_foreground_aux`` (not ``apply_install``: W7-P1b's native F1,
  ``608637f``, covers the final output and ``install.json``). Each prints its measures on a line starting ``W7FIX2-MEASURE``.

Nothing secret is planted: the planted text is a marker, still never echoed in an assertion. The tests of the OTHER
system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import types

from memory_os_v4.ops import quickstart as qs
import secret_guard_430 as _w7_guard

WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BOOTSTRAP = ROOT / "scripts" / "memory_os_bootstrap.py"
SRC = Path(qs.__file__).resolve().parents[2]          # the v4/src of the tree under test (never an installed copy)
SENTINEL = "W7fix2Leak9a1bSentinelError"
PLANTED = "planted-marker-w7fix2-4c1d"
# W7-P1b r5 (after W7-FIX2 was accepted; no assertion changed): both planted values registered with the report guard
# (secret_guard_430, the one registry): nothing this module gives out through pytest may hold one, or the test fails.
_w7_guard.plant(SENTINEL, PLANTED)


def measure(name, **values):
    print("W7FIX2-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True, default=str), flush=True)


def _load_bootstrap():
    spec = importlib.util.spec_from_file_location("w7fix2_bootstrap", BOOTSTRAP)
    module = importlib.util.module_from_spec(spec)
    sys.modules["w7fix2_bootstrap"] = module
    spec.loader.exec_module(module)
    return module


bs = _load_bootstrap()


# ---- #234: the auxiliary script and its parent

# The product's auxiliary script, its probe replaced (as test_service_windows_430 does it); the first line proves the
# child imports the tree under test.
AUX_PREFIX = '''
import os
import anyio
from memory_os_v4.ops import quickstart
assert os.path.normcase(os.path.realpath(quickstart.__file__)) == {expected!r}, "not the tree under test"
class {sentinel}(Exception):
    pass
_SHADOW = type("RuntimeError", (Exception,), {{}})
async def probe(*args, **kwargs):
    kind = {kind!r}
    if kind == "foreign":
        raise {sentinel}("upstream body " + {planted!r})
    if kind == "shadow":
        raise _SHADOW("upstream body " + {planted!r})
    if kind == "listed":
        raise RuntimeError("upstream body " + {planted!r})
    if kind == "timeout":
        with anyio.fail_after(0.05):
            await anyio.sleep(5)
    if kind == "ours":
        raise quickstart.QuickstartError("The relay check refused (ours)", code="relay_probe_failed")
quickstart._relay_probe = probe
'''
PAYLOAD = json.dumps({"python": sys.executable, "env": {}, "demo": False, "expected": {}})


def _aux_argv(kind):
    prefix = AUX_PREFIX.format(expected=os.path.normcase(os.path.realpath(qs.__file__)), sentinel=SENTINEL, kind=kind,
                                planted=PLANTED)
    return [sys.executable, "-B", "-c", prefix + qs.RELAY_AUX_SCRIPT, PAYLOAD]


def _child_env():
    """The interpreter of this run, with the tree under test first on its path (``-I`` would load an installed copy)."""
    rest = os.environ.get("PYTHONPATH")
    return {**os.environ, "PYTHONPATH": os.pathsep.join([str(SRC)] + ([rest] if rest else []))}


EXPECTED_AUX = {"foreign": {"ok": False, "code": None, "error": "other"},
                "shadow": {"ok": False, "code": None, "error": "other"},
                "listed": {"ok": False, "code": None, "error": "RuntimeError"},
                "timeout": {"ok": False, "code": None, "error": "TimeoutError"},
                "ours": {"ok": False, "code": "relay_probe_failed", "error": "The relay check refused (ours)"}}


def test_decision_w7fix2_the_relay_aux_script_reduces_a_foreign_exception_to_the_constant():
    """#234, the child: the product's ``RELAY_AUX_SCRIPT`` with a probe that raises a foreign class (and a foreign
    class that merely shares a listed name) answers ``other``; a listed class keeps its name (``TimeoutError`` of
    ``anyio.fail_after``: the W4 ``relay_timeout_error`` case); our own refusal keeps its code and message. Exit 1,
    one valid line (``_aux_answer``), the planted text nowhere in what the child printed. Codex W7-FIX2 r1: nothing
    raw of the child (its line, its answer, its output) is ever measured, compared in an assertion message or
    printed: only booleans and a fingerprint of the answer, computed before the assertions."""
    seen = {}
    for kind, expected in EXPECTED_AUX.items():
        done = subprocess.run(_aux_argv(kind), env=_child_env(), capture_output=True, timeout=180)
        answer, reason = qs._aux_answer("relay", done.stdout)
        seen[kind] = {"exit_1": done.returncode == 1, "one_valid_line": reason is None,
                      "expected_answer": answer == expected,
                      "answer_sha256_12": hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()[:12],
                      "leaked": PLANTED.encode() in done.stdout + done.stderr or SENTINEL.encode() in done.stdout}
        del done, answer, reason
    measure("w7fix2_aux_script", **seen)
    assert all(value["exit_1"] and value["one_valid_line"] for value in seen.values()), seen
    assert all(value["expected_answer"] for value in seen.values()), seen
    assert not any(value["leaked"] for value in seen.values()), seen


class _FakeAux:
    """A fake auxiliary job that has exited with ``code`` once its line is written (its job then empty)."""

    def __init__(self, code=1):
        self.code, self.returncode, self.closed = code, None, False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = self.code
        return self.code

    def active_processes(self):
        return 0

    def terminate_job(self, code=1):
        self.returncode = code

    def close(self):
        self.closed = True


def _parent(monkeypatch, tmp_path, line: dict):
    """``_foreground_aux`` reading ``line`` from a fake auxiliary: ``(QuickstartError or None, aux record)``."""
    def spawn(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
        os.write(stdout_fd, (json.dumps(line) + "\n").encode("ascii"))
        return _FakeAux()
    monkeypatch.setattr(qs, "_foreground_aux_spawn", spawn)
    foreground, work = {}, tmp_path / f"case-{len(list(tmp_path.iterdir()))}"
    work.mkdir()
    try:
        qs._foreground_aux(foreground, "relay", ["aux"], workdir=work, sleep=lambda s: None)
    except qs.QuickstartError as exc:
        return exc, foreground["aux"]["relay"]
    return None, foreground["aux"]["relay"]


def test_decision_w7fix2_the_parent_reduces_an_unlisted_error_without_our_code_to_the_constant(monkeypatch, tmp_path):
    """#234, the parent (defence in depth): an answer WITHOUT our code is accepted only as a listed class name or
    ``other`` (anything else, a raw class name or free text, becomes ``other`` in the message and in the record);
    our own refusal (with its code) is kept as written; the code is ``relay_probe_failed`` either way."""
    cases = {"unlisted name": ({"ok": False, "code": None, "error": SENTINEL}, "other"),
             "free text": ({"ok": False, "code": None, "error": "upstream body " + PLANTED}, "other"),
             "listed name": ({"ok": False, "code": None, "error": "TimeoutError"}, "TimeoutError"),
             "constant": ({"ok": False, "code": None, "error": "other"}, "other"),
             "ours": ({"ok": False, "code": "relay_probe_failed", "error": "The relay check refused (ours)"},
                      "The relay check refused (ours)")}
    seen = {}
    for name, (line, expected) in cases.items():
        error, record = _parent(monkeypatch, tmp_path, line)
        text = str(error) if error is not None else ""
        seen[name] = {"raised": error is not None, "code": getattr(error, "code", None),
                      "named": f"({expected})" in text, "record": record.get("error") == expected,
                      "leaked": SENTINEL in text + json.dumps(record) or PLANTED in text + json.dumps(record)}
    assert all(value["raised"] and value["code"] == "relay_probe_failed" for value in seen.values()), seen
    assert all(value["named"] and value["record"] for value in seen.values()), seen
    assert not any(value["leaked"] for value in seen.values()), seen


# ---- #154: write_new / windows_create_private

class _FakeSecurity:
    """``_WindowsSecurity`` for the simulation: a fixed SID, every DACL private, ``set_private_file`` recorded."""
    calls: list = []

    def user_sid(self):
        return "S-1-5-21-0-0-0-1001"

    def problem(self, sid, *, handle=None, path=None, directory=False):
        return None

    def set_private_file(self, path, sid):
        _FakeSecurity.calls.append(("set_private_file", os.fspath(path)))


def _simulated_windows(monkeypatch, *, before_open=None):
    """The creation of Windows on this system: ``os.open`` with ``O_CREAT`` FOLLOWS a link standing at the name and
    creates its target (POSIX would refuse a link with ``O_EXCL``); ``msvcrt``, the anchor rule and the security
    functions simulated. Returns the record of the creations asked: ``[(path, descriptor)]``."""
    real_open, opened = os.open, []
    _FakeSecurity.calls = []

    def windows_open(path, flags, mode=0o777, **kwargs):
        if flags & os.O_CREAT and before_open is not None:
            before_open(path)
        target = os.path.realpath(path) if flags & os.O_CREAT and os.path.islink(path) else path
        descriptor = real_open(target, flags, mode, **kwargs)
        opened.append((os.fspath(path), descriptor))
        return descriptor
    monkeypatch.setitem(sys.modules, "msvcrt", types.SimpleNamespace(get_osfhandle=lambda fd: fd))
    monkeypatch.setattr(bs, "_WindowsSecurity", _FakeSecurity)
    monkeypatch.setattr(bs, "windows_anchor_problem", lambda path: None)
    monkeypatch.setattr(os, "O_BINARY", getattr(os, "O_BINARY", 0), raising=False)
    monkeypatch.setattr(os, "O_NOINHERIT", getattr(os, "O_NOINHERIT", 0), raising=False)
    return windows_open, opened


def _create(monkeypatch, windows_open, path):
    """``windows_create_private(path)`` with the simulated creation, the real one restored right after."""
    with monkeypatch.context() as patch:
        patch.setattr(os, "open", windows_open)
        try:
            descriptor = bs.windows_create_private(str(path))
        except OSError as exc:
            return exc
    os.close(descriptor)
    return None


def test_decision_w7fix2_write_new_refuses_an_existing_name_before_creating(monkeypatch, tmp_path):
    """#154, first barrier: a dangling link, a link to a file and a link to a directory standing at the name are
    refused BEFORE any creation (``FileExistsError``, named; the creation is never asked, nothing created behind
    them, nothing done by name); a new name is created, then made private."""
    work, outside = tmp_path / "work", tmp_path / "outside"
    work.mkdir()
    outside.mkdir()
    kept = outside / "kept.txt"
    kept.write_bytes(b"kept")
    (work / "dangling.txt").symlink_to(tmp_path / "nowhere")
    (work / "symlink.txt").symlink_to(kept)
    (work / "directory-link").symlink_to(outside, target_is_directory=True)
    windows_open, opened = _simulated_windows(monkeypatch)
    refused = {}
    for name in ("dangling.txt", "symlink.txt", "directory-link"):
        error = _create(monkeypatch, windows_open, work / name)
        refused[name] = (type(error).__name__, error is not None and "the name exists" in str(error))
    asked = [path for path, _ in opened]
    created = _create(monkeypatch, windows_open, work / "new.txt")
    assert refused == {name: ("FileExistsError", True) for name in refused}, refused
    assert asked == [] and not (tmp_path / "nowhere").exists() and kept.read_bytes() == b"kept"
    assert sorted(os.listdir(outside)) == ["kept.txt"]
    assert created is None and stat.S_ISREG(os.lstat(work / "new.txt").st_mode)
    assert _FakeSecurity.calls == [("set_private_file", str(work / "new.txt"))]


def test_decision_w7fix2_write_new_refuses_a_created_file_that_is_not_the_one_at_the_name(monkeypatch, tmp_path):
    """#154, second barrier (the window between the check and the creation, simulated): a dangling link planted at
    the name just before the creation → the created file (its target, outside) is not the regular file at the name:
    refused (``PermissionError``, named), its descriptor closed, nothing written, nothing done by name; a regular
    file seen as a reparse point at the name → refused the same way. The empty target created in the window stays
    (the bootstrap never deletes): the declared residual."""
    work = tmp_path / "work"
    work.mkdir()
    late = tmp_path / "late-target"
    windows_open, opened = _simulated_windows(
        monkeypatch, before_open=lambda path: os.symlink(late, path) if os.fspath(path).endswith("raced.txt") else None)
    raced = _create(monkeypatch, windows_open, work / "raced.txt")
    raced_closed = _closed(opened[-1][1]) if opened else None
    calls_after_race = list(_FakeSecurity.calls)
    real_lstat = os.lstat
    reparse = str(work / "reparse.txt")

    def lstat(path, *args, **kwargs):
        status = real_lstat(path, *args, **kwargs)
        if os.fspath(path) != reparse:
            return status
        return types.SimpleNamespace(st_mode=status.st_mode, st_dev=status.st_dev, st_ino=status.st_ino,
                                     st_nlink=status.st_nlink, st_file_attributes=0x400)
    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", lstat)
        flagged = _create(monkeypatch, windows_open, work / "reparse.txt")
    flagged_closed = _closed(opened[-1][1]) if opened else None
    named = "is not the regular file at the name"
    assert type(raced).__name__ == "PermissionError" and named in str(raced), type(raced).__name__
    assert type(flagged).__name__ == "PermissionError" and named in str(flagged), type(flagged).__name__
    assert raced_closed and flagged_closed
    assert late.exists() and late.stat().st_size == 0 and (work / "reparse.txt").stat().st_size == 0
    assert calls_after_race == [] and _FakeSecurity.calls == []


def _closed(descriptor) -> bool:
    try:
        os.fstat(descriptor)
    except OSError:
        return True
    return False


# ---- Windows natives (P1 gate of windows-cell, no step variable)

def junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def _inventory(root: Path) -> dict:
    found = {}
    for path in sorted(root.rglob("*")):
        status = os.lstat(path)
        found[path.relative_to(root).as_posix()] = (stat.S_IFMT(status.st_mode), status.st_size)
    return found


def _private_work(tmp_path):
    anchored = tmp_path / "anchored"
    anchored.mkdir()
    work = anchored / "work"
    bs.windows_mkdir_private(work)
    return work


def test_windows_w7fix2_write_new_refuses_every_existing_name_before_creating(tmp_path):
    """#154 on the real file system: in the private work directory of the bootstrap (``windows_mkdir_private`` under
    a safe anchor), ``write_new`` on a dangling file link, a link to a file, a dangling directory link, a junction and
    a dangling junction: each refused by name (``FileExistsError``), nothing created anywhere (the dangling targets
    stay absent), nothing changed outside, nothing but the links in the work directory."""
    work = _private_work(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    kept = outside / "kept.txt"
    kept.write_bytes(b"kept")
    (outside / "folder").mkdir()
    gone = tmp_path / "gone-folder"
    gone.mkdir()
    absent = [tmp_path / "nowhere", tmp_path / "nowhere-folder", gone]
    makers = {"dangling.txt": lambda link: link.symlink_to(tmp_path / "nowhere"),
              "symlink.txt": lambda link: link.symlink_to(kept),
              "dangling-directory-link": lambda link: link.symlink_to(tmp_path / "nowhere-folder",
                                                                      target_is_directory=True),
              "junction": lambda link: junction(link, outside / "folder"),
              "dangling-junction": lambda link: junction(link, gone)}
    for name, make in makers.items():
        make(work / name)
    gone.rmdir()                                 # the last junction now points nowhere
    before = _inventory(outside)
    refused = {}
    for name in makers:
        try:
            bs.write_new(str(work / name), "redirected")
            refused[name] = None
        except OSError as exc:
            refused[name] = (type(exc).__name__, "the name exists" in str(exc))
    created = {path.name: path.exists() for path in absent}
    changed = before != _inventory(outside)
    listing = sorted(os.listdir(work))
    measure("w7fix2_write_new_existing_names", refused=refused, created=created, changed_outside=changed,
            work=listing)
    assert refused == {name: ("FileExistsError", True) for name in makers}, refused
    assert not any(created.values()), created
    assert not changed and kept.read_bytes() == b"kept" and os.listdir(outside / "folder") == []
    assert listing == sorted(makers)


def test_windows_w7fix2_write_new_refuses_a_file_created_through_a_link_in_the_window(tmp_path, monkeypatch):
    """#154, second barrier on the real file system: the check before the creation is made to miss (the window
    between ``lstat`` and the creation, simulated) and a dangling link stands at the name; Windows then follows it and
    creates its target outside. ``write_new`` refuses (``PermissionError``, named) before anything is done by name:
    the target stays empty and does NOT receive the private DACL (``SetFileSecurityW`` by name would have followed
    the link). The empty target is the declared residual of the window."""
    from memory_os_v4 import _winfs
    work = _private_work(tmp_path)
    late = tmp_path / "late-target"
    (work / "raced.txt").symlink_to(late)
    real_lexists, raced = os.path.lexists, os.path.normcase(str(work / "raced.txt"))
    with monkeypatch.context() as patch:        # the check misses THIS name only
        patch.setattr(bs.os.path, "lexists", lambda path: False if os.path.normcase(os.fspath(path)) == raced
                      else real_lexists(path))
        try:
            bs.write_new(str(work / "raced.txt"), "redirected")
            refusal = None
        except OSError as exc:
            refusal = (type(exc).__name__, "is not the regular file at the name" in str(exc))
    size = late.stat().st_size if late.exists() else None
    acl = _winfs.owner_fields(os.lstat(late), path=late)["acl"] if late.exists() else None
    measure("w7fix2_write_new_window", refusal=refusal, target_size=size, target_acl=acl,
            work=sorted(os.listdir(work)))
    assert refusal == ("PermissionError", True), refusal
    assert size == 0 and acl == "other"
    assert sorted(os.listdir(work)) == ["raced.txt"]


def test_windows_w7fix2_the_relay_aux_reduces_a_foreign_exception_end_to_end(tmp_path, monkeypatch):
    """#234 on Windows at the level of ``_foreground_aux`` (NOT ``apply_install``: the final output and
    ``install.json`` are proven by W7-P1b's native F1 of ``test_service_windows_430.py``, commit ``608637f``): the
    product's ``_foreground_aux`` starts the product's auxiliary script (probe replaced) in its real Job Object
    (``_winfs.JobChild``) and reads its line. A foreign exception → ``QuickstartError`` ``relay_probe_failed`` whose
    message and record say ``other``; a listed one → its name; neither the foreign class name nor the planted text in
    the message or the record (the auxiliary's raw stdout/stderr files are not judged here)."""
    monkeypatch.setenv("PYTHONPATH", _child_env()["PYTHONPATH"])
    seen = {}
    for kind, expected in (("foreign", "other"), ("shadow", "other"), ("listed", "RuntimeError")):
        foreground, work = {}, tmp_path / kind
        work.mkdir()
        try:
            qs._foreground_aux(foreground, "relay", _aux_argv(kind), workdir=work)
            error = None
        except qs.QuickstartError as exc:
            error = exc
        record = foreground.get("aux", {}).get("relay", {})
        text = (str(error) if error is not None else "") + json.dumps(record, default=str)
        seen[kind] = {"code": getattr(error, "code", None), "named": f"({expected})" in str(error),
                      "record": record.get("error") == expected, "confirmed": record.get("confirmed"),
                      "leaked": SENTINEL in text or PLANTED in text}
    measure("w7fix2_relay_aux_end_to_end", **seen)
    assert all(value["code"] == "relay_probe_failed" and value["confirmed"] is True for value in seen.values()), seen
    assert all(value["named"] and value["record"] for value in seen.values()), seen
    assert not any(value["leaked"] for value in seen.values()), seen


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
