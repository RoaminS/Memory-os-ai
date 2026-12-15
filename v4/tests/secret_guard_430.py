"""4.3.0, W7-P1b r5/r6: the secrets of the native Windows guarantee tests never leave a test through pytest, BY
CONSTRUCTION (Codex W7-P1b r1 point 4, r2 point 1, r3 points 1-3; Romain's rule 4).

Not a test module: a pytest plugin, registered by ``v4/tests/conftest.py`` (``pytest_configure``), and the ONE registry
of the values to protect.

Registry (r5): ``plant(*values)``. A text is registered as is (at least ``SHORTEST`` characters, else ``ValueError``:
a shorter value could not be told from ordinary text); bytes (a backup key) are registered in every textual form a
report could show (hexadecimal in both cases, base64, base64url, the latin-1 text, the escaped body of ``repr`` and,
when it is text, the stripped text). Nothing registered is ever printed: only counts and the names of the places.

Registration AT CREATION OR READ (r6, Codex r3 point 1), three channels and one rule:

- the FACTORY: every value a native test or its harness generates comes from ``secret_token``, ``secret_bytes`` or
  ``secret_text`` (registered before they return), or, for the witnesses of mechanisms that must work WITHOUT the
  registry, from ``witness_value`` (never registered, by its name); a product function that creates or reads a secret
  file is called through ``made(function, path, ...)`` (the file and the result registered as soon as it returns);
- the SENTINEL (``SENTINEL_SOURCE``, one source of truth executed here and in the harness children): an audit hook
  (``sys.addaudithook``) that registers the content of every SECRET FILE (``recognized``: a name of
  ``recognized_name`` - ``http.token``, ``backup.key``, ``token``, ``*.token``, ``*.key`` and the temporary names
  ``http.token*``/``backup.key*`` -, a path named by ``MEMORY_V4_TOKEN_FILE``/``MEMORY_V4_BACKUP_KEY`` in the
  environment of the process or of a child it starts, or a path given to ``declare``) when Python opens it (the
  content BEFORE a write too; the file is then watched), BEFORE Python removes, renames, replaces or truncates it,
  BEFORE ``shutil.rmtree`` removes a tree holding one, and BEFORE every child process starts (the watched and named
  files read again, the test's temporary directories walked: ``_discover``); a secret file is a regular file of at
  most 4 KiB whose content has the shape of a secret (``secret_shape``: 32 bytes, or one token-like line). In the
  pytest process it is active while a native test runs (setup to teardown); a secret file that exists but cannot be
  read, and whose identity was not read before, makes the test FAIL (never ignored);
- the CHANNEL child -> parent: a harness child that creates, reads or removes a secret runs ``child_prelude()``
  first (one line: it loads ``w7_sentinel.py``, the sentinel and the factory, from the session's private registry
  directory); what it registers (and the secret files it could not read) is appended, hexadecimal, to its own file of
  that directory, which the parent reads before it judges each report and before each child starts; the directory is
  private (``tempfile.mkdtemp``), never printed, removed at the end of the session;
- the RULE, checked by a meta-test (``test_secret_registry_430.py``): a native module or harness generates no value
  outside the factory (``secrets``, ``os.urandom``, ``random``), calls no product secret function but through
  ``made``/``w7_made``, a harness that touches a secret carries the prelude, and every token or key file name it
  uses is ``recognized``.

The plugin also FINDS (r5), before it judges a report, every secret file below the test's ``tmp_path`` and below every
directory of the session's base temporary directory created while the test ran (module fixtures included).

Matching: a registered form is found whole and by every window of ``GRAM`` consecutive characters (a value cut by a
diff, a ``...`` of the assertion rewriting or a tail is found too); each run of covered characters becomes
``[secret]``.

What the plugin does for every NATIVE test (a module named ``test_*windows_430.py`` or, 4.4.0, ``test_*windows_440.py``
in any directory: P1 natives ``test_guarantees_*``, W4 ``test_service``, W5 ``test_clients``, W6 ``test_bootstrap``,
the W7-FIX modules, the 4.4.0 native modules):

- each report of each phase (setup, call, teardown), right after it is made, before the plugins that read it
  after the outermost ``pytest_runtest_makereport`` wrapper (the terminal, JUnit, the report log; a hook wrapper
  registered inside it may read it before: only the plugins of this repository are known, r6): ``longrepr`` (its
  full text, assertion rewriting, ``--showlocals`` and chained exceptions included, or the reason of a skip), every
  captured section (stdout, stderr, log), ``user_properties`` (JUnit properties of ``record_property``), the reason
  of an xfail;
- with ``-s`` (``--capture=no``, the W4/W5/W6 steps of ``windows-dev.yml``), what the test process writes through
  ``sys.stdout``/``sys.stderr`` is held for the whole test and emitted, cleaned, after each phase;
- what a helper hands to ``note`` (``windows_guarantees_430.Install.process_streams``);
- COLLECTION (r6, Codex r3 point 2): EVERY collect report (any collector: directory, package, module, class) is
  cleaned and fails when something was removed; with ``-s`` what is written while a collector is collected (a print
  at import) is held and emitted cleaned; before a native module is imported, the modes that would emit before any
  cleaning are REFUSED (usage error, nothing collected from it): ``--capture=tee-sys``, live logging (``log_cli``,
  ``--log-cli-level``) and a log file (``--log-file``/``log_file``);
- WARNINGS (r6, Codex r3 point 3): the whole rendering is cleaned (``warnings.formatwarning`` wrapped for the
  session: message, category, file name, the source line Python reads again, tracemalloc's lines), and each recorded
  warning is cleaned in place (message, category, file name, source line read and cleaned); the session fails.

If a registered value had to be removed, the report becomes a FAILURE (an xfail or a skip included: never hidden),
whose text names the places and counts, then shows the cleaned original report. A node id holding a registered value
stops the session at collection.

Limits (declared): with ``-s`` a child process that inherits the test's descriptors writes to the console without
going through ``sys.stdout`` (the native tests capture their children: ``capture_output``, pipes, ``DEVNULL``), and so
does code that kept a reference to the original streams; ``record_xml_attribute`` and ``record_testsuite_property`` are
not cleaned (no native test uses them); a piece shorter than ``GRAM`` characters of a registered value is not
recognised; values in other encodings than those listed are not recognised; the product's OWN file calls on Windows go
through ``CreateFileW`` (ctypes) without an audit event: a secret file the product creates is registered at the next
moment of the sentinel (a Python file operation on it, a child start, the end of the phase, the exit of a harness
child), so a value the product creates AND removes in process between two such moments, without Python touching it, is
not registered; a product process the tests do not control (a command run as a child) is not instrumented: what it
creates is registered when the parent or a harness reaches one of those moments.
"""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import re
import secrets as _secrets
import sys
import tempfile
import warnings

import pytest

GRAM = 16                  # a window of this many consecutive characters of a registered form is recognised
SHORTEST = 12              # a planted text shorter than this is refused (ordinary text would match it)
PLACEHOLDER = "[secret]"
HEADER = "SECRET GUARD (W7-P1b r5)"
NATIVE = re.compile(r"test_[A-Za-z0-9_]*windows_4[34]0\.py")     # 4.4.0 (Lot 2, T1): the _440 natives too
SECRET_FILES = ("http.token", "backup.key")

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


# ----------------------------------------------------------------------------------------------- the sentinel
# ONE source, executed here (the pytest process) and, through ``w7_sentinel.py``, in every harness child that runs
# ``child_prelude()``: the same recognition of a secret file, the same moments, the same reading.
SENTINEL_SOURCE = r'''
import os as _os
import re as _re
import stat as _stat
import threading as _threading

SECRET_NAMES = ("http.token", "backup.key", "token")
SECRET_SUFFIXES = (".token", ".key")
SECRET_PREFIXES = ("http.token", "backup.key")
SECRET_VARIABLES = ("MEMORY_V4_TOKEN_FILE", "MEMORY_V4_BACKUP_KEY")
MAX_SECRET_FILE = 4096
NOT_WALKED = frozenset({"site-packages", "__pycache__", "uv-cache", "Lib", "lib", "Scripts", "Include", "include",
                        "wheelhouse", ".git", "node_modules"})
_TOKEN_LINE = _re.compile(rb"[A-Za-z0-9_\-+/=.:~]{12,1024}")
EVENTS = frozenset({"open", "os.remove", "os.rename", "os.truncate", "shutil.rmtree", "shutil.move",
                    "subprocess.Popen"})


def recognized_name(name):
    """A file name that names a secret file (case ignored): the token and key of an installation, their temporary
    names, any ``*.token`` or ``*.key``."""
    name = str(name).lower()
    return name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES) or name.startswith(SECRET_PREFIXES)


def secret_shape(data):
    """The value a secret file holds, or None: 32 bytes (a backup key, as bytes) or ONE token-like line (text)."""
    if len(data) == 32:
        return bytes(data)
    line = bytes(data).strip()
    if _TOKEN_LINE.fullmatch(line):
        return line.decode("ascii")
    return None


def _path_of(value):
    if isinstance(value, int) or value is None:
        return None
    try:
        path = _os.fsdecode(_os.fspath(value))
    except TypeError:
        return None
    return path or None


class Sentinel:
    """``plant(value)`` registers; ``unregistered(where)`` is told of a secret file that exists and cannot be read
    (and was never read in that state); ``on_child()`` runs before a child starts; ``active()`` gates the hook."""

    def __init__(self, plant, unregistered, *, on_child=None, active=None):
        self.plant, self.unregistered = plant, unregistered
        self.on_child, self.active = on_child, active or (lambda: True)
        self.declared, self.watched, self.known = set(), set(), {}
        self.local, self.lock = _threading.local(), _threading.RLock()

    @staticmethod
    def key(path):
        return _os.path.normcase(_os.path.abspath(path))

    def recognized(self, path):
        if recognized_name(_os.path.basename(path)):
            return True
        key = self.key(path)
        if key in self.declared:
            return True
        return any(_os.environ.get(name) and self.key(_os.environ[name]) == key for name in SECRET_VARIABLES)

    def declare(self, *paths):
        """These paths are secret files whatever their name; each is read now (when it exists) and watched."""
        for path in map(_path_of, paths):
            if path:
                with self.lock:
                    self.declared.add(self.key(path))
                self.register(path)

    def register(self, path):
        """Read a secret file and register its value; returns what happened (never the value)."""
        previous = getattr(self.local, "busy", False)
        self.local.busy = True                              # its own reading is not an event to judge
        try:
            return self._register(path)
        finally:
            self.local.busy = previous

    def _register(self, path):
        key = self.key(path)
        with self.lock:
            self.watched.add(key)
        try:
            info = _os.stat(path)
        except FileNotFoundError:
            return "absent"
        except OSError:
            info = None
        if info is not None and not _stat.S_ISREG(info.st_mode):
            return "not-a-file"
        if info is not None and info.st_size > MAX_SECRET_FILE:
            return "too-large"
        identity = None if info is None else (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        try:
            with open(path, "rb") as handle:
                data = handle.read(MAX_SECRET_FILE + 1)
        except FileNotFoundError:
            return "absent"
        except OSError:
            if identity is not None and self.known.get(key) == identity:
                return "known"
            self.unregistered("unreadable")
            return "unreadable"
        value = secret_shape(data) if len(data) <= MAX_SECRET_FILE else None
        if value is None:
            return "no-secret-shape"
        self.plant(value)
        if identity is not None:
            self.known[key] = identity
        return "registered"

    def reset(self):
        """Forget the watched and declared paths (a new test: the registered VALUES stay registered)."""
        with self.lock:
            self.watched.clear()
            self.declared.clear()

    def flush(self):
        """Read again every watched, declared and environment-named secret file."""
        with self.lock:
            keys = set(self.watched) | set(self.declared)
        keys |= {self.key(_os.environ[name]) for name in SECRET_VARIABLES if _os.environ.get(name)}
        for key in sorted(keys):
            self.register(key)

    def sweep(self, root):
        """Register every secret file (by name) below ``root`` (not following links; tool folders left out). A
        complement of the moments above: a folder it cannot list is not a failure here (the leak sweeps of the tests
        are, ``_w7_sweep``)."""
        for directory, folders, files in _os.walk(root):
            folders[:] = [name for name in folders if name not in NOT_WALKED and not name.startswith("venv")]
            for name in files:
                full = _os.path.join(directory, name)
                if self.recognized(full):
                    self.register(full)

    def hook(self, event, args):
        if event not in EVENTS:
            return
        local = self.local
        if getattr(local, "busy", False) or not self.active():
            return
        local.busy = True
        try:
            self._event(event, args)
        except Exception:                                   # never breaks the operation; never silent either
            self.unregistered("sentinel-error")
        finally:
            local.busy = False

    def _event(self, event, args):
        if event == "subprocess.Popen":
            env = args[3] if len(args) > 3 else None
            if env:
                for name in SECRET_VARIABLES:
                    value = env.get(name) if hasattr(env, "get") else None
                    if value is None and hasattr(env, "get"):
                        value = env.get(name.encode("ascii"))
                    if value:
                        self.declare(value)
            self.flush()
            if self.on_child is not None:
                self.on_child()
            return
        if event == "open":
            path = _path_of(args[0])
            if path and self.recognized(path):
                self.register(path)
            return
        if event in ("os.remove", "os.truncate"):
            path = _path_of(args[0])
            if path and self.recognized(path):
                self.register(path)
            self.flush()
            return
        if event in ("os.rename", "shutil.move"):
            for value in args[:2]:
                path = _path_of(value)
                if path and _os.path.isdir(path) and event == "shutil.move":
                    self.sweep(path)
                elif path and self.recognized(path):
                    self.register(path)
            self.flush()
            return
        if event == "shutil.rmtree":
            path = _path_of(args[0])
            if path and _os.path.isdir(path):
                self.sweep(path)
            self.flush()
'''

CHILD_SOURCE = r'''
def _w7_child(channel_dir):
    import atexit, os, secrets, sys, threading
    channel = os.path.join(channel_dir, "%d-%s.reg" % (os.getpid(), secrets.token_hex(4)))
    lock = threading.Lock()

    def emit(kind, data):
        with lock:
            with open(channel, "ab") as handle:
                handle.write(kind + b":" + data.hex().encode("ascii") + b"\n")

    def plant(*values):
        for value in values:
            if value is None or len(value) == 0:
                continue
            if isinstance(value, (bytes, bytearray, memoryview)):
                emit(b"b", bytes(value))
            else:
                text = str(value)
                if len(text) < 12:
                    raise ValueError("a registered secret needs at least 12 characters")
                emit(b"t", text.encode("utf-8"))

    sentinel = Sentinel(plant, lambda where: emit(b"u", str(where).encode("ascii", "replace")))
    sys.addaudithook(sentinel.hook)
    atexit.register(sentinel.flush)
    sentinel.flush()

    def made(function, path, *args, **kwargs):
        result = function(path, *args, **kwargs)
        sentinel.declare(path)
        if isinstance(result, (str, bytes)) and len(result) >= 12:
            plant(result)
        return result

    def secret_token():
        value = secrets.token_urlsafe(32)
        plant(value)
        return value

    def secret_bytes(size=32):
        value = secrets.token_bytes(size)
        plant(value)
        return value

    def secret_text(prefix="w7-secret-", size=20):
        value = prefix + secrets.token_hex(size)
        plant(value)
        return value

    return plant, sentinel.declare, made, secret_token, secret_bytes, secret_text


W7_API = _w7_child(W7_CHANNEL)
'''

_NAMESPACE: dict = {}
exec(compile(SENTINEL_SOURCE, "secret_guard_430.SENTINEL_SOURCE", "exec"), _NAMESPACE)
recognized_name = _NAMESPACE["recognized_name"]
secret_shape = _NAMESPACE["secret_shape"]
Sentinel = _NAMESPACE["Sentinel"]
NOT_WALKED = _NAMESPACE["NOT_WALKED"]
SECRET_VARIABLES = _NAMESPACE["SECRET_VARIABLES"]
SENTINEL_FILE = "w7_sentinel.py"
PRELUDE_MARK = "# W7-P1b r6 secret registry prelude"


def _unregistered(where) -> None:
    item = _CURRENT["item"]
    if item is not None:
        item.stash.setdefault(_UNREGISTERED, []).append(str(where))


def _active() -> bool:
    return _CURRENT["item"] is not None


def _on_child() -> None:
    item = _CURRENT["item"]
    if item is not None:
        _discover(item)


_SENTINEL = Sentinel(plant, _unregistered, on_child=_on_child, active=_active)
_STATE: dict = {"hooked": False, "registry": None, "offsets": {}, "formatwarning": None}


def declare(*paths) -> None:
    """These paths are secret files whatever their name (read now when they exist, watched afterwards)."""
    _SENTINEL.declare(*paths)


def register_file(path) -> str:
    """Read a secret file now and register its value; returns what happened, never the value."""
    return _SENTINEL.register(os.fspath(path))


def made(function, path, *args, **kwargs):
    """``function(path, ...)``, a product function that creates or reads a secret file (``create_token``,
    ``create_backup_key``, ``write_secret_file``, ``read_token``, ``read_secret_file``): the file is declared and
    registered as soon as the function returns, and so is a result that is a value (a token read)."""
    result = function(path, *args, **kwargs)
    declare(path)
    if isinstance(result, (str, bytes)) and len(result) >= SHORTEST:
        plant(result)
    return result


def secret_token() -> str:
    """A token of the product's shape (``secrets.token_urlsafe(32)``), registered before it is returned."""
    value = _secrets.token_urlsafe(32)
    plant(value)
    return value


def secret_bytes(size: int = 32) -> bytes:
    """Random bytes (a backup key: 32), registered in all their forms before they are returned."""
    value = _secrets.token_bytes(size)
    plant(value)
    return value


def secret_text(prefix: str = "w7-secret-", size: int = 20) -> str:
    """``prefix`` + ``size`` random bytes in hexadecimal, registered before it is returned."""
    value = prefix + _secrets.token_hex(size)
    plant(value)
    return value


def witness_value(kind: str = "text", prefix: str = "w7-witness-"):
    """A random value that is NEVER registered, for the witness of a mechanism that must work without the registry
    (``said``, ``process_streams``): ``kind`` is ``token``, ``key`` (32 bytes) or ``text``."""
    if kind == "token":
        return _secrets.token_urlsafe(32)
    if kind == "key":
        return _secrets.token_bytes(32)
    return prefix + _secrets.token_hex(12)


def _registry_dir() -> str:
    """The session's private registry directory (created on first use, with ``w7_sentinel.py`` in it)."""
    if _STATE["registry"] is None:
        directory = tempfile.mkdtemp(prefix="w7-secret-registry-")
        with open(os.path.join(directory, SENTINEL_FILE), "w", encoding="utf-8") as handle:
            handle.write(SENTINEL_SOURCE + CHILD_SOURCE)
        _STATE["registry"] = directory
    return _STATE["registry"]


def child_prelude() -> str:
    """The first line of a harness child that creates, reads or removes a secret: it loads the sentinel and the
    factory (``w7_plant``, ``w7_declare``, ``w7_made``, ``w7_secret_token``, ``w7_secret_bytes``,
    ``w7_secret_text``) from the session's registry directory; what the child registers reaches the parent."""
    directory = _registry_dir()
    source = os.path.join(directory, SENTINEL_FILE)
    return (f"_w7 = {{'W7_CHANNEL': {directory!r}}}; exec(compile(open({source!r}, 'rb').read(), 'w7_sentinel', "
            f"'exec'), _w7); w7_plant, w7_declare, w7_made, w7_secret_token, w7_secret_bytes, w7_secret_text = "
            f"_w7['W7_API']  {PRELUDE_MARK}\n")


def _read_channel() -> None:
    """Register what the harness children wrote since the last reading (complete lines only)."""
    directory = _STATE["registry"]
    if directory is None:
        return
    try:
        names = sorted(name for name in os.listdir(directory) if name.endswith(".reg"))
    except OSError:
        _unregistered("registry-unreadable")
        return
    for name in names:
        path = os.path.join(directory, name)
        offset = _STATE["offsets"].get(name, 0)
        try:
            with open(path, "rb") as handle:
                handle.seek(offset)
                data = handle.read()
        except OSError:
            _unregistered("registry-unreadable")
            continue
        complete = data[:data.rfind(b"\n") + 1]
        _STATE["offsets"][name] = offset + len(complete)
        for line in complete.splitlines():
            kind, _, payload = line.partition(b":")
            try:
                value = bytes.fromhex(payload.decode("ascii"))
            except ValueError:
                _unregistered("registry-malformed")
                continue
            if kind == b"b":
                plant(value)
            elif kind == b"t":
                plant(value.decode("utf-8"))
            else:
                _unregistered("child: " + value.decode("ascii", "replace"))


# ----------------------------------------------------------------------------------------------- discovery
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
    """Before a report is judged and before a child starts: the channel read, the watched and named secret files read
    again, the secret files below the test's temporary directories registered."""
    _read_channel()
    _SENTINEL.flush()
    roots = set(item.stash.get(_ROOTS, set()))
    roots |= _listing(item.config) - item.stash.get(_BEFORE, set())
    funcargs = getattr(item, "funcargs", None) or {}
    if funcargs.get("tmp_path") is not None:
        roots.add(str(funcargs["tmp_path"]))
    item.stash[_ROOTS] = roots
    for root in sorted(roots):
        if os.path.isdir(root):
            _SENTINEL.sweep(root)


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


def _capture_off(config) -> bool:
    return config.getoption("capture", default="fd") == "no"


def _held_mode(item) -> bool:
    return _capture_off(item.config)


def _hold(item) -> None:
    held = (_Held(sys.stdout), _Held(sys.stderr))
    item.stash[_HELD] = (sys.stdout, sys.stderr, *held)
    sys.stdout, sys.stderr = held


def _release(item) -> None:
    saved = item.stash.get(_HELD, None)
    if saved:
        sys.stdout, sys.stderr = saved[0], saved[1]


def _emit(saved, suffix) -> list:
    """Clean what was held in ``saved`` (real out, real err, held out, held err), emit it on the real streams;
    returns the places found."""
    found = []
    for name, real, held in (("stdout", saved[0], saved[2]), ("stderr", saved[1], saved[3])):
        text = held.take()
        if not text:
            continue
        cleaned, count = clean_text(text)
        if count:
            found.append((f"{name} ({suffix})", count))
        try:
            real.write(cleaned)
            real.flush()
        except (OSError, ValueError):
            pass
    return found


def _emit_held(item) -> list:
    """Clean what the test wrote since the last phase and emit it on the real streams; returns the places found."""
    saved = item.stash.get(_HELD, None)
    if not saved:
        return []
    return _emit(saved, "held, -s")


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
_UNREGISTERED = pytest.StashKey[list]()


# ----------------------------------------------------------------------------------------------- warnings (r6)
def _formatwarning_wrapper(original):
    def formatwarning(message, category, filename, lineno, line=None):
        """The whole rendering of a warning (message, category, file name, the source line Python reads again),
        cleaned; a registered value found makes the session fail."""
        text = original(message, category, filename, lineno, line)
        cleaned, count = clean_text(text)
        if count:
            _WARNINGS.append("a rendered warning")
        return cleaned
    formatwarning.w7_original = original
    return formatwarning


def _clean_warning(warning_message) -> int:
    """Clean a recorded warning in place: its message, category, file name and source line (read from the file when
    the warning carries none, as Python would, then cleaned); returns the number of runs removed."""
    import linecache
    count = 0
    message, found = clean_text(str(warning_message.message))
    count += found
    category = getattr(warning_message.category, "__name__", "")
    category_found = found_in(category)
    count += category_found
    filename, found = clean_text(str(warning_message.filename))
    count += found
    line = warning_message.line
    if line is None:
        line = linecache.getline(str(warning_message.filename), int(warning_message.lineno or 0))
    line, found = clean_text(line or "")
    count += found
    if count:
        safe_category = warning_message.category if not category_found else UserWarning
        try:
            warning_message.message = safe_category(message)
        except Exception:
            warning_message.message, safe_category = UserWarning(message), UserWarning
        warning_message.category = safe_category
        warning_message.filename = filename
        warning_message.line = line
    return count


# ----------------------------------------------------------------------------------------------- the hooks
def pytest_configure(config):
    if not _STATE["hooked"]:
        sys.addaudithook(_SENTINEL.hook)                # once per process; inactive outside a native test
        _STATE["hooked"] = True
    if _STATE["formatwarning"] is None:
        _STATE["formatwarning"] = warnings.formatwarning
        warnings.formatwarning = _formatwarning_wrapper(warnings.formatwarning)


def pytest_unconfigure(config):
    original = _STATE["formatwarning"]
    if original is not None:
        warnings.formatwarning = original
        _STATE["formatwarning"] = None
    directory = _STATE["registry"]
    if directory is not None:
        import shutil
        shutil.rmtree(directory, ignore_errors=True)
        _STATE["registry"], _STATE["offsets"] = None, {}
        if os.path.exists(directory):
            print(f"{HEADER}: the private registry directory of the session could not be removed", file=sys.stderr)


def _incompatible(config) -> list:
    """The modes that emit what a test writes before any cleaning."""
    problems = []
    if config.getoption("capture", default="fd") == "tee-sys":
        problems.append("--capture=tee-sys")
    if config.getoption("log_cli_level", default=None) is not None or config.getini("log_cli"):
        problems.append("live logging (log_cli, --log-cli-level)")
    if config.getoption("log_file", default=None) or config.getini("log_file"):
        problems.append("a log file (--log-file, log_file)")
    return problems


@pytest.hookimpl(tryfirst=True)
def pytest_collectstart(collector):
    """Before a native module is imported: the modes that would emit before any cleaning are refused."""
    if _native_path(getattr(collector, "path", "") or "") and isinstance(collector, pytest.Module):
        problems = _incompatible(collector.config)
        if problems:
            raise pytest.UsageError(f"{HEADER}: {', '.join(problems)} would emit what a native test writes before it "
                                    "is cleaned; use the default capture or -s, without live logging or log file")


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
    """EVERY collector (r6): with ``-s`` what is written while it is collected (a module's import) is held, then
    emitted cleaned; its report is cleaned and fails when a registered value had to be removed."""
    saved = None
    if _capture_off(collector.config) and not isinstance(sys.stdout, _Held):
        saved = (sys.stdout, sys.stderr, _Held(sys.stdout), _Held(sys.stderr))
        sys.stdout, sys.stderr = saved[2], saved[3]
    try:
        report = yield
    finally:
        if saved is not None:
            sys.stdout, sys.stderr = saved[0], saved[1]
    found = _emit(saved, "held at collection, -s") if saved is not None else []
    if _clean_report(report, found):
        report.result = []
    return report


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    if _native(item):
        _SENTINEL.reset()                               # the files of an earlier test are no longer watched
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
        unregistered = item.stash.get(_UNREGISTERED, [])
        if unregistered:
            found.append(("secret file(s) that could not be registered (" + ", ".join(sorted(set(unregistered)))
                          + ")", len(unregistered)))
            item.stash[_UNREGISTERED] = []
        _clean_report(report, found, item.stash.setdefault(_SEEN, set()))
        if call.when == "teardown":
            item.stash[_HELD] = ()
            _CURRENT["item"] = None
    return report


@pytest.hookimpl(tryfirst=True)
def pytest_warning_recorded(warning_message, when, nodeid, location):
    if _clean_warning(warning_message):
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
