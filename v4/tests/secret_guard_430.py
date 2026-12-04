"""4.3.0, W7-P1b r5: the secrets of the native Windows guarantee tests never leave a test through pytest, BY
CONSTRUCTION (Codex W7-P1b r1 point 4 and r2 point 1, refused twice as assertion-by-assertion fixes; Romain's rule 4).

Not a test module: a pytest plugin, registered by ``v4/tests/conftest.py`` (``pytest_configure``), and the ONE registry
of the values to protect.

Registry (the single API): ``plant(*values)``. A text is registered as is (at least ``SHORTEST`` characters, else
``ValueError``: a shorter value could not be told from ordinary text); bytes (a backup key) are registered in every
textual form a report could show (hexadecimal in both cases, base64, base64url, the latin-1 text, the escaped body of
``repr`` and, when it is text, the stripped text). What a native test plants at import (planted stand-ins) and what it
reads at run time (the token and key files of its installation) go through ``plant``. On top of that the plugin FINDS,
before it judges a report, every ``http.token`` and ``backup.key`` file (at most 4 KiB) below the test's ``tmp_path``
and below every directory of the session's base temporary directory created while the test ran (module fixtures
included), and the files named by ``MEMORY_V4_TOKEN_FILE`` and ``MEMORY_V4_BACKUP_KEY``, and plants their content: a
native test protects the secrets of its installation even when it registers nothing itself. Nothing registered is
ever printed: only counts and the names of the places.

Matching: a registered form is found whole and by every window of ``GRAM`` consecutive characters (a value cut by a
diff, a ``...`` of the assertion rewriting or a tail is found too); each run of covered characters becomes
``[secret]``.

What the plugin does for every NATIVE test (a module named ``test_*windows_430.py`` in any directory: P1 natives
``test_guarantees_*``, W4 ``test_service``, W5 ``test_clients``, W6 ``test_bootstrap``, the W7-FIX modules):

- each report of each phase (setup, call, teardown), right after it is made and BEFORE any other plugin reads it
  (outermost ``pytest_runtest_makereport`` wrapper: after the xfail handling, before the terminal, JUnit and the
  report log): ``longrepr`` (its full text, assertion rewriting, ``--showlocals`` and chained exceptions included, or
  the reason of a skip), every captured section (stdout, stderr, log: "Captured ... setup/call/teardown"),
  ``user_properties`` (JUnit properties of ``record_property``), the reason of an xfail;
- with ``-s`` (``--capture=no``, the W4/W5/W6 steps of ``windows-dev.yml``), what the test process writes through
  ``sys.stdout``/``sys.stderr`` (``print``, the measures ``W*-MEASURE``, logging handlers that look ``sys.stderr``
  up, the product in process) is held for the whole test and emitted, cleaned, after each phase;
- what a helper hands to ``note`` (``windows_guarantees_430.Install.process_streams``: the bytes the product wrote on
  the test process's own streams);
- the collection report of the module (a value printed at import);
- warnings (the session fails: a warning is reported after its test);
- ``--capture=tee-sys`` (which prints before any cleaning) is refused when a native test is collected.

If a registered value had to be removed, the report becomes a FAILURE (an xfail or a skip included: never hidden),
whose text names the places and counts, then shows the cleaned original report. A node id holding a registered value
stops the session at collection.

Limits (declared): with ``-s`` a child process that inherits the test's descriptors writes to the console without
going through ``sys.stdout`` (the native tests capture their children: ``capture_output``, pipes, ``DEVNULL``), and so
does code that kept a reference to the original streams; ``record_xml_attribute`` and
``record_testsuite_property`` are not cleaned (no native test uses them); a piece shorter than ``GRAM`` characters of a
registered value is not recognised; values in other encodings than those listed are not recognised.
"""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import re
import sys

import pytest

GRAM = 16                  # a window of this many consecutive characters of a registered form is recognised
SHORTEST = 12              # a planted text shorter than this is refused (ordinary text would match it)
PLACEHOLDER = "[secret]"
HEADER = "SECRET GUARD (W7-P1b r5)"
NATIVE = re.compile(r"test_[A-Za-z0-9_]*windows_430\.py")
SECRET_FILES = ("http.token", "backup.key")
SECRET_VARIABLES = ("MEMORY_V4_TOKEN_FILE", "MEMORY_V4_BACKUP_KEY")
# Folders that never hold the token or the key of an installation (interpreters, venvs, caches): not walked when the
# plugin LOOKS FOR secret files (a leak sweep of a test never uses this list).
NOT_WALKED = frozenset({"site-packages", "__pycache__", "uv-cache", "Lib", "lib", "Scripts", "Include", "include",
                        "wheelhouse", ".git", "node_modules"})

PLANTED: set = set()       # every registered textual form (never printed)
_GRAMS: set = set()
_SHORT: set = set()        # registered forms shorter than GRAM, found whole only
_WARNINGS: list = []       # node ids of warnings that had to be cleaned
_CURRENT: dict = {"item": None}


# ----------------------------------------------------------------------------------------------- the registry
def forms(value) -> list:
    """The textual forms of a value: a text as is; bytes in every form a report could show."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        found = [data.hex(), data.hex().upper(), base64.b64encode(data).decode("ascii"),
                 base64.urlsafe_b64encode(data).decode("ascii"), data.decode("latin-1"), repr(data)[2:-1]]
        try:
            found.append(data.decode("utf-8").strip())
        except UnicodeDecodeError:
            pass
        return [form for form in dict.fromkeys(found) if len(form) >= SHORTEST]
    return [str(value)]


def plant(*values) -> None:
    """Register values to protect (texts, or bytes in all their forms); empty values are ignored."""
    for value in values:
        if value is None or len(value) == 0:
            continue
        for form in forms(value):
            if len(form) < SHORTEST:
                raise ValueError(f"a registered secret needs at least {SHORTEST} characters (got {len(form)})")
            if form in PLANTED:
                continue
            PLANTED.add(form)
            if len(form) >= GRAM:
                _GRAMS.update(form[start:start + GRAM] for start in range(len(form) - GRAM + 1))
            else:
                _SHORT.add(form)


def spans(text: str) -> list:
    """The merged (start, end) runs of ``text`` covered by a registered form or one of its windows."""
    if not PLANTED or not text:
        return []
    hits = []
    for form in _SHORT:
        start = text.find(form)
        while start != -1:
            hits.append((start, start + len(form)))
            start = text.find(form, start + 1)
    if len(text) >= GRAM:
        grams = _GRAMS
        hits += [(start, start + GRAM) for start in range(len(text) - GRAM + 1) if text[start:start + GRAM] in grams]
    merged = []
    for start, end in sorted(hits):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [tuple(run) for run in merged]


def clean_text(text: str) -> tuple:
    """(``text`` with every registered value replaced by ``[secret]``, the number of runs replaced)."""
    runs = spans(text)
    if not runs:
        return text, 0
    pieces, last = [], 0
    for start, end in runs:
        pieces += [text[last:start], PLACEHOLDER]
        last = end
    pieces.append(text[last:])
    return "".join(pieces), len(runs)


def found_in(text: str) -> int:
    return len(spans(text))


def clean_value(value):
    """A JSON-like document as a test may show it: every text (keys included) cleaned; tuples become lists, other
    objects their ``str`` (what ``json.dumps(default=str)`` would give), cleaned."""
    if isinstance(value, dict):
        return {clean_text(str(key))[0]: clean_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_value(item) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return clean_text(value if isinstance(value, str) else str(value))[0]


def note(where: str, text) -> int:
    """A helper hands what it captured from the product (``where`` names it, never its content): every registered
    value found there, when the report of the current phase is judged (after the discovery of the installation's
    secret files), makes the current native test fail. Returns the number of runs found now."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "replace")
    item = _CURRENT["item"]
    if item is not None and text:
        item.stash.setdefault(_NOTES, []).append((where, text))
    return found_in(text or "")


# ----------------------------------------------------------------------------------------------- discovery
def _read_secret_file(path) -> None:
    try:
        with open(path, "rb") as handle:
            data = handle.read(4097)
    except OSError:
        return
    if not data or len(data) > 4096:
        return
    if len(data) == 32:
        plant(data)
        return
    text = data.decode("utf-8", "replace").strip()
    if len(text) >= SHORTEST and "�" not in text:
        plant(text)


def _walk_for_secret_files(root: Path) -> None:
    for directory, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name not in NOT_WALKED and not name.startswith("venv")]
        for name in files:
            if name in SECRET_FILES:
                _read_secret_file(os.path.join(directory, name))


def _basetemp(config):
    factory = getattr(config, "_tmp_path_factory", None)
    base = getattr(factory, "_basetemp", None)
    return Path(base) if base is not None else None


def _listing(config) -> set:
    base = _basetemp(config)
    try:
        return {str(base / name) for name in os.listdir(base)} if base is not None else set()
    except OSError:
        return set()


def _discover(item) -> None:
    roots = set(item.stash.get(_ROOTS, set()))
    roots |= _listing(item.config) - item.stash.get(_BEFORE, set())
    funcargs = getattr(item, "funcargs", None) or {}
    if funcargs.get("tmp_path") is not None:
        roots.add(str(funcargs["tmp_path"]))
    item.stash[_ROOTS] = roots
    for root in sorted(roots):
        if os.path.isdir(root):
            _walk_for_secret_files(Path(root))
    for variable in SECRET_VARIABLES:
        if os.environ.get(variable):
            _read_secret_file(os.environ[variable])


# ----------------------------------------------------------------------------------------------- -s: held streams
class _HeldBinary(io.RawIOBase):
    def __init__(self, owner):
        super().__init__()
        self._owner = owner

    def writable(self):
        return True

    def write(self, data):
        self._owner._parts.append(bytes(data).decode(self._owner.encoding, "replace"))
        return len(data)

    def fileno(self):
        return self._owner.fileno()


class _Held(io.TextIOBase):
    """``sys.stdout``/``sys.stderr`` of a native test run with ``-s``: what is written is held, never emitted, until
    the plugin cleans it after the phase."""

    def __init__(self, real):
        super().__init__()
        self._real, self._parts = real, []
        self.buffer = _HeldBinary(self)

    @property
    def encoding(self):
        return getattr(self._real, "encoding", None) or "utf-8"

    @property
    def errors(self):
        return getattr(self._real, "errors", None) or "strict"

    def writable(self):
        return True

    def write(self, text):
        if not isinstance(text, str):
            raise TypeError(f"write() argument must be str, not {type(text).__name__}")
        self._parts.append(text)
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False

    def fileno(self):
        return self._real.fileno()

    def take(self) -> str:
        text = "".join(self._parts)
        self._parts.clear()
        return text


def _held_mode(item) -> bool:
    return item.config.getoption("capture", default="fd") == "no"


def _hold(item) -> None:
    held = (_Held(sys.stdout), _Held(sys.stderr))
    item.stash[_HELD] = (sys.stdout, sys.stderr, *held)
    sys.stdout, sys.stderr = held


def _release(item) -> None:
    saved = item.stash.get(_HELD, None)
    if saved:
        sys.stdout, sys.stderr = saved[0], saved[1]


def _emit_held(item) -> list:
    """Clean what the test wrote since the last phase and emit it on the real streams; returns the places found."""
    saved = item.stash.get(_HELD, None)
    if not saved:
        return []
    found = []
    for name, real, held in (("stdout", saved[0], saved[2]), ("stderr", saved[1], saved[3])):
        text = held.take()
        if not text:
            continue
        cleaned, count = clean_text(text)
        if count:
            found.append((f"{name} (held, -s)", count))
        try:
            real.write(cleaned)
            real.flush()
        except (OSError, ValueError):
            pass
    return found


# ----------------------------------------------------------------------------------------------- reports
def _clean_report(report, extra=(), seen=None) -> list:
    """Clean every text of a report in place; returns [(place, count)] of what had to be removed. ``seen``: the
    sections and properties already counted for this test (pytest repeats them in the reports of the later phases:
    cleaned again, counted once)."""
    found = list(extra)
    seen = set() if seen is None else seen
    original = report.outcome
    longrepr_text = None
    if report.longrepr is not None:
        if isinstance(report.longrepr, tuple) and len(report.longrepr) == 3:
            path, line, reason = report.longrepr
            path_clean, a = clean_text(str(path))
            reason_clean, b = clean_text(str(reason))
            if a or b:
                found.append(("skip reason", a + b))
                report.longrepr = (path_clean, line, reason_clean)
            longrepr_text = f"{path_clean}:{line}: {reason_clean}"
        else:
            text = report.longreprtext if hasattr(report, "longreprtext") else str(report.longrepr)
            longrepr_text, count = clean_text(text)
            if count:
                found.append(("longrepr", count))
                report.longrepr = longrepr_text
    sections = []
    for title, content in report.sections:
        title_clean, a = clean_text(title)
        content_clean, b = clean_text(content)
        if (a or b) and ("section", title) not in seen:
            seen.add(("section", title))
            found.append((title_clean, a + b))
        sections.append((title_clean, content_clean))
    report.sections = sections
    properties = []
    for index, (name, value) in enumerate(getattr(report, "user_properties", ())):
        name_clean, a = clean_text(str(name))
        value_clean, b = clean_text(str(value))
        if a or b:
            if ("property", index) not in seen:
                seen.add(("property", index))
                found.append((f"property {name_clean}", a + b))
            properties.append((name_clean, value_clean))
        else:
            properties.append((name, value))
    if hasattr(report, "user_properties"):
        report.user_properties = properties
    if hasattr(report, "wasxfail"):
        reason_clean, count = clean_text(str(report.wasxfail))
        if count:
            found.append(("xfail reason", count))
        if found:
            del report.wasxfail
    if found:
        places = ", ".join(f"{place}: {count}" for place, count in found)
        message = (f"{HEADER}: {sum(count for _, count in found)} occurrence(s) of registered secret values removed "
                   f"from what this test gives out ({places}); the test FAILS whatever its own outcome was "
                   f"({original}). Nothing registered is shown.")
        report.outcome = "failed"
        report.longrepr = message + ("\n\n" + longrepr_text if longrepr_text else "")
    return found


def _native_path(path) -> bool:
    return bool(NATIVE.fullmatch(Path(str(path)).name))


def _native(item) -> bool:
    return _native_path(getattr(item, "path", "") or "")


_NOTES = pytest.StashKey[list]()
_ROOTS = pytest.StashKey[set]()
_BEFORE = pytest.StashKey[set]()
_HELD = pytest.StashKey[tuple]()
_SEEN = pytest.StashKey[set]()


# ----------------------------------------------------------------------------------------------- the hooks
@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(session, config, items):
    if config.getoption("capture", default="fd") == "tee-sys" and any(_native(item) for item in items):
        raise pytest.UsageError(f"{HEADER}: --capture=tee-sys would print what a native test writes before it is "
                                "cleaned; use the default capture or -s")
    held = [item for item in items if _native(item) and found_in(item.nodeid)]
    if held:
        raise pytest.UsageError(f"{HEADER}: {len(held)} native test id(s) hold a registered secret value: "
                                + ", ".join(clean_text(item.nodeid)[0] for item in held))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_make_collect_report(collector):
    report = yield
    if _native_path(getattr(collector, "path", "") or "") and isinstance(collector, pytest.Module):
        if _clean_report(report):
            report.result = []
    return report


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    if _native(item):
        _CURRENT["item"] = item
        item.stash[_BEFORE] = _listing(item.config)
        if _held_mode(item):
            _hold(item)
    return (yield)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item, nextitem):
    try:
        return (yield)
    finally:
        if _native(item):
            _release(item)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if _native(item):
        _discover(item)
        found = _emit_held(item)
        for where, text in item.stash.get(_NOTES, []):
            count = found_in(text)
            if count:
                found.append((where, count))
        item.stash[_NOTES] = []
        _clean_report(report, found, item.stash.setdefault(_SEEN, set()))
        if call.when == "teardown":
            item.stash[_HELD] = ()
            _CURRENT["item"] = None
    return report


@pytest.hookimpl(tryfirst=True)
def pytest_warning_recorded(warning_message, when, nodeid, location):
    text, count = clean_text(str(warning_message.message))
    line, more = clean_text(str(warning_message.line or ""))
    if count or more:
        try:
            warning_message.message = warning_message.category(text)
        except Exception:
            warning_message.message = UserWarning(text)
        warning_message.line = line if warning_message.line is not None else None
        _WARNINGS.append(clean_text(nodeid or when)[0])


def pytest_sessionfinish(session, exitstatus):
    for name in ("stdout", "stderr"):                   # a test interrupted before its teardown: real streams back
        stream = getattr(sys, name)
        if isinstance(stream, _Held):
            text, count = clean_text(stream.take())
            setattr(sys, name, stream._real)
            stream._real.write(text)
            if count:
                _WARNINGS.append(f"{name} held when the session ended")
    if _WARNINGS:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(f"{HEADER}: registered secret values removed from {len(_WARNINGS)} place(s) "
                                f"reported after their test ({', '.join(_WARNINGS)}): the session fails.", red=True)
