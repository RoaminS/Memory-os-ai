"""4.3.0, W7-P1b: shared harness of the native Windows guarantee tests (families F1-F11 of the P1 audit).

Not a test module. It gives the ``test_guarantees_*_windows_430.py`` modules one installation under a test
``%USERPROFILE%`` (a name with a space, ``%APPDATA%`` and ``%LOCALAPPDATA%`` below it, a free loopback port, never
8765), the accepted Windows clients (D14: Claude Desktop classic, VS Code by the Copilot rule, Gemini CLI, Claude Code
through a fake ``claude.cmd`` found by ``PATH``), and the REAL entry points of the product:

- ``Install.cli``: ``python -m memory_os_v4.ops.cli ...`` in a child process (``memory-os-admin``), its JSON read back;
  ``Install.undo`` is ``quickstart --undo STAMP`` and ``Install.uninstall`` is ``uninstall [--apply] ...``;
- ``Install.install``: the client part of ``quickstart --apply`` (``quickstart.preview`` then ``apply_clients``, the
  functions the command calls), in process, so that a test can place a third-party write at an exact moment.

Nothing here reads or prints a secret: ``Install.snapshot`` gives digests, ``leaks`` gives the NAMES of the places
where a planted value was found, never the value.

W7-P1b r3 (Codex r1, point 4): the test modules register EVERY value they plant (``plant``); ``Install.cli`` gives
its JSON document (``out``) already cleaned (``scrub``: each planted value, the content of the installation's token
file and the textual forms of its backup key replaced by ``[planted]`` or ``[secret]``) BEFORE any assertion
or message reads it; the raw streams (``stdout``, ``stderr``) are kept for ``leaks`` only, which returns names. The
test modules disable pytest's assertion rewriting (``PYTEST_DONT_REWRITE``): a failing assertion shows its explicit
message only, never the values of its expression; a message shows a product document only through ``said``
(structure, codes, booleans; any other text as its length and digest). What the product writes on the test process's
own streams while it runs in process (``Install.install``) is captured into ``streamed`` and never re-emitted.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
from types import SimpleNamespace

from memory_os_v4.ops import clients, quickstart as qs

WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
JSON_CLIENTS = ("claude-desktop", "vscode", "gemini-cli")
ACCEPTED = ("claude-code", *JSON_CLIENTS)
SERVER = "memory-os-ai"
FOREIGN_ENTRY = {"command": "C:\\someone\\else\\tool.exe", "args": ["serve"], "env": {"WRITTEN": "by-another-writer"}}
# An earlier run of OUR tool with another interpreter (strict relay form: an absolute python.exe with a drive).
OLD_PYTHON = "C:\\old venv\\Scripts\\python.exe" if os.name == "nt" else "/old venv/bin/python"

# The fake ``claude`` (run by ``claude.cmd``): the user-scope table of ``%USERPROFILE%\.claude.json``, as the W5 one,
# plus behaviours chosen by the environment of the test (never by an argument):
#   MEMORY_OS_W7_CLAUDE_LOG      every call appended as one JSON line (arguments only)
#   MEMORY_OS_W7_CLAUDE_FAIL     comma-separated verbs (add, remove) that fail with code 1 and change nothing
#   MEMORY_OS_W7_CLAUDE_AFTER    "<verb>=<path of a Python file>": run AFTER that verb succeeded (a third party)
#   MEMORY_OS_W7_CLAUDE_SAY      a text printed on stdout and stderr by every call (a planted value)
FAKE_CLAUDE = r'''
import json, os, sys
args = sys.argv[1:]
log = os.environ.get("MEMORY_OS_W7_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as stream:
        stream.write(json.dumps({"args": args}) + "\n")
say = os.environ.get("MEMORY_OS_W7_CLAUDE_SAY")
if say:
    print(say)
    print(say, file=sys.stderr)
verb = args[1] if len(args) > 1 and args[0] == "mcp" else None
if verb in (os.environ.get("MEMORY_OS_W7_CLAUDE_FAIL") or "").split(","):
    sys.exit(1)
path = os.path.join(os.environ["USERPROFILE"] if os.name == "nt" else os.environ["HOME"], ".claude.json")
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
servers = data.setdefault("mcpServers", {})
if args[:4] == ["mcp", "add", "--scope", "user"]:
    rest, i, env, transport, name = args[4:], 0, {}, None, None
    while rest[i] != "--":
        if rest[i] == "--transport":
            transport, i = rest[i + 1], i + 2
        elif rest[i] == "--env":
            key, value = rest[i + 1].split("=", 1)
            env[key], i = value, i + 2
        else:
            name, i = rest[i], i + 1
    command, *cargs = rest[i + 1:]
    servers[name] = {"type": transport, "command": command, "args": cargs, "env": env}
elif args[:4] == ["mcp", "remove", "--scope", "user"]:
    servers.pop(args[4], None)
else:
    sys.exit(2)
with open(path, "w", encoding="utf-8", newline="\n") as stream:      # the bytes json gives, on every system
    json.dump(data, stream, indent=2)
after = os.environ.get("MEMORY_OS_W7_CLAUDE_AFTER") or ""
if after.partition("=")[0] == verb:
    with open(after.partition("=")[2], encoding="utf-8") as stream:
        exec(compile(stream.read(), "third-party", "exec"), {"CLAUDE_JSON": path})
'''


def foreign_crlf(key) -> bytes:
    """A foreign file as an application leaves it: CRLF, two-space indentation, another server in the client's own
    table, another top-level key (the layout json.dumps gives, which the semantic removal reproduces byte for byte)."""
    document = {"theme": "dark", qs._json_key(client(key)): {"other": {"command": "x", "args": ["--flag"]}}}
    return (json.dumps(document, indent=2) + "\n").replace("\n", "\r\n").encode("ascii")


# Every value a test module plants (a stand-in for a secret), registered at import by ``plant``; never printed.
PLANTED: set = set()


def plant(*values: str) -> None:
    PLANTED.update(value for value in values if value)


def scrub(value, *, secrets=()):
    """``value`` as a test may show it: every planted value and every one of ``secrets`` replaced by a placeholder
    (``[planted]``, ``[secret]``; longest first; a JSON round trip, a text cleaned whole)."""
    text = json.dumps(value, default=str)
    pairs = [(item, "[planted]") for item in PLANTED] + [(item, "[secret]") for item in secrets if item]
    for needle, placeholder in sorted(pairs, key=lambda pair: -len(pair[0])):
        text = text.replace(needle, placeholder)
    return json.loads(text)


_CODE = __import__("re").compile(r"[A-Za-z0-9_.:+-]{1,64}")


def said(value):
    """What an assertion message may show of a product document (W7-P1b r3, Codex r1 point 4): its structure, its
    booleans, numbers and CODES (short identifiers without a path separator: client keys, statuses, actions, error
    codes, field names), every other text reduced to its length and the first 12 hex of its SHA-256 (a path, a stamp,
    an error text, a value: never shown)."""
    if isinstance(value, dict):
        return {str(key): said(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [said(item) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    if _CODE.fullmatch(text):
        return text
    return f"<text {len(text)} {hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:12]}>"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def client(key):
    return next(c for c in clients.platform_clients() if c.key == key)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Install:
    """A test installation (see the module docstring). ``claude=True`` puts a fake ``claude`` on ``PATH``."""

    def __init__(self, tmp_path: Path, monkeypatch, *, name="Jo Doe", claude=False):
        from memory_os_v4.ops.settings import OpsSettings
        self.tmp, self.monkeypatch = tmp_path, monkeypatch
        self.home = tmp_path / name
        for folder in ("AppData/Roaming", "AppData/Local"):
            (self.home / folder).mkdir(parents=True, exist_ok=True)
        variables = {"USERPROFILE": str(self.home), "HOME": str(self.home),
                     "APPDATA": str(self.home / "AppData" / "Roaming"),
                     "LOCALAPPDATA": str(self.home / "AppData" / "Local")}
        self.claude_log = tmp_path / "fake-claude.log"
        path = []
        if claude:
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            script = tmp_path / "fake_claude.py"
            script.write_text(FAKE_CLAUDE, encoding="utf-8")
            if WINDOWS:
                (bin_dir / "claude.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
            else:       # only so that the logic of a test can be read on another system; never collected there
                launcher = bin_dir / "claude"
                launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="ascii")
                launcher.chmod(0o755)
            path.append(str(bin_dir))
            variables["MEMORY_OS_W7_CLAUDE_LOG"] = str(self.claude_log)
        if WINDOWS:
            from memory_os_v4.ops import winproc
            path.append(winproc.system_directory())
        else:
            path += ["/usr/bin", "/bin"]
        variables["PATH"] = os.pathsep.join(path)
        for key, value in variables.items():
            monkeypatch.setenv(key, value)
        self.settings = OpsSettings(url=f"http://127.0.0.1:{free_port()}/mcp/",
                                    token_file=self.home / ".config/memory-os/http.token",
                                    store_dir=self.home / ".local/share/memory-os/store",
                                    backup_dir=self.home / "memory-os-backups",
                                    backup_key=self.home / ".config/memory-os/backup.key",
                                    ops_dir=self.home / ".local/state/memory-os", service_label=None)
        assert self.settings.port != 8765
        self.env = {"MEMORY_V4_URL": self.settings.url, "MEMORY_V4_TOKEN_FILE": str(self.settings.token_file),
                    "MEMORY_V4_OPS_DIR": str(self.settings.ops_dir)}
        self.python = sys.executable
        self.journal_root = self.home / qs.JOURNAL_SUBDIR
        self.streamed = []                  # raw bytes the product wrote on this process's streams (leaks only)

    # ------------------------------------------------------------------ the client files
    def path(self, key) -> Path:
        return client(key).config_path(self.home)

    def seed(self, key, data: bytes | None = None) -> Path:
        """A client file that exists BEFORE the install, written byte for byte (default: ``foreign_crlf``)."""
        path = self.path(key)
        data = foreign_crlf(key) if data is None else data
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def entry(self, key):
        """(state, entry) as the product reads the client."""
        return clients.read_entry(client(key), self.home)

    def desired(self, key) -> dict:
        return qs.desired_entry(client(key), self.python, self.env)

    def set_entry(self, key, entry) -> None:
        """A third party rewrites the ``memory-os-ai`` entry of a JSON client (other content kept)."""
        path = self.path(key)
        data = json.loads(path.read_bytes()) if path.exists() else {}
        data.setdefault(qs._json_key(client(key)), {})[SERVER] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------ the product, in process
    def preview(self, keys, *, python=None, **options):
        return qs.preview(home=self.home, python=python or self.python, env=self.env, clients=tuple(keys),
                          port=self.settings.port, journal_root=self.journal_root, **options)

    def install(self, keys, *, python=None, **options):
        """The client part of ``quickstart --apply``: (plan, result of ``apply_clients``). ``python``: another
        interpreter path written in the entry (an earlier run of our tool). What the product (or a child it starts,
        the ``claude`` command) writes on THIS process's standard streams is captured (``streamed``), never shown."""
        with self.process_streams():
            plan = self.preview(keys, python=python, **options)
            return plan, qs.apply_clients(plan, home=self.home, python=python or self.python, env=self.env,
                                          journal_root=self.journal_root)

    @contextlib.contextmanager
    def process_streams(self):
        """W7-P1b r3 (Codex r1 point 4): file descriptors 1 and 2 of the test process go to a private temporary file
        while the product runs in process; its bytes are appended to ``streamed`` (RAW: for ``leaks`` only, which
        gives names), never re-emitted, so pytest's "Captured stdout/stderr" can never show what a child of the
        product printed. A test that plants a value checks ``streamed`` like every other output."""
        import tempfile
        sys.stdout.flush()
        sys.stderr.flush()
        with tempfile.TemporaryFile(dir=self.tmp) as sink:
            saved = (os.dup(1), os.dup(2))
            try:
                os.dup2(sink.fileno(), 1)
                os.dup2(sink.fileno(), 2)
                yield
            finally:
                sys.stdout.flush()
                sys.stderr.flush()
                os.dup2(saved[0], 1)
                os.dup2(saved[1], 2)
                for fd in saved:
                    os.close(fd)
                sink.seek(0)
                self.streamed.append(sink.read().decode("utf-8", "replace"))

    @contextlib.contextmanager
    def third_party(self, verb, code: str):
        """Inside this context a third party acts right AFTER the fake ``claude`` finished ``verb`` (add, remove):
        ``code`` is Python, run in the fake's process with ``CLAUDE_JSON`` (the path of ``.claude.json``)."""
        script = self.tmp / f"third-party-{verb}.py"
        script.write_text(code, encoding="utf-8")
        with self.monkeypatch.context() as patch:
            patch.setenv("MEMORY_OS_W7_CLAUDE_AFTER", f"{verb}={script}")
            yield

    @contextlib.contextmanager
    def claude_environment(self, **variables):
        """Inside this context the fake ``claude`` sees these ``MEMORY_OS_W7_CLAUDE_*`` variables (FAIL, SAY)."""
        with self.monkeypatch.context() as patch:
            for name, value in variables.items():
                patch.setenv("MEMORY_OS_W7_CLAUDE_" + name, value)
            yield

    def journal(self, stamp, name="journal.json") -> dict:
        return json.loads((self.journal_root / stamp / name).read_text(encoding="utf-8"))

    def record(self, stamp, key) -> dict:
        return next(r for r in self.journal(stamp)["records"] if r["client"] == key)

    # ------------------------------------------------------------------ the product, by its command
    def cli_env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MEMORY_V4_", "MEMORY_CACHE", "PYTEST_"))}
        env.update(self.env, MEMORY_V4_DIR=str(self.settings.store_dir),
                   MEMORY_V4_BACKUP_DIR=str(self.settings.backup_dir),
                   MEMORY_V4_BACKUP_KEY=str(self.settings.backup_key),
                   PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        return env

    def cli(self, *args, timeout=300) -> SimpleNamespace:
        """``memory-os-admin <args>`` in a child process; ``out`` is its JSON document (None when it printed none)."""
        done = subprocess.run([sys.executable, "-B", "-m", "memory_os_v4.ops.cli", *args], env=self.cli_env(),
                              cwd=self.tmp, capture_output=True, timeout=timeout)
        stdout = done.stdout.decode("utf-8", "replace")
        try:
            out = json.loads(stdout)
        except ValueError:
            out = None
        # ``out`` is cleaned before anything reads it; the raw streams serve ``leaks`` only (names)
        return SimpleNamespace(rc=done.returncode, out=scrub(out, secrets=self.own_secrets()), stdout=stdout,
                               stderr=done.stderr.decode("utf-8", "replace"))

    def own_secrets(self) -> list:
        """The content of this installation's token file and the textual forms of its backup key, when they exist
        (to CLEAN what a test shows; never shown)."""
        import base64
        found = []
        for path in (self.settings.token_file, self.settings.backup_key):
            try:
                data = path.read_bytes()
            except OSError:
                continue
            text = data.decode("ascii", "replace").strip()
            if text and "\ufffd" not in text:
                found.append(text)
            if len(data) == 32:
                found += [data.hex(), base64.b64encode(data).decode("ascii"),
                          base64.urlsafe_b64encode(data).decode("ascii")]
        return found

    def undo(self, stamp, *options) -> SimpleNamespace:
        return self.cli("quickstart", "--undo", stamp, *options)

    def uninstall(self, *options) -> SimpleNamespace:
        return self.cli("uninstall", *options)

    # ------------------------------------------------------------------ observations
    def snapshot(self, *, without=()) -> dict:
        """Every object below HOME: relative POSIX name -> SHA-256 of a file, ``dir``, ``link`` or ``other``.
        ``without``: relative prefixes left out (POSIX form)."""
        found = {}
        for root, directories, names in os.walk(self.home):
            for name in sorted(directories + names):
                full = Path(root) / name
                relative = full.relative_to(self.home).as_posix()
                if any(relative == p or relative.startswith(p.rstrip("/") + "/") for p in without):
                    continue
                info = os.lstat(full)
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0):
                    found[relative] = "link"
                elif stat.S_ISDIR(info.st_mode):
                    found[relative] = "dir"
                elif stat.S_ISREG(info.st_mode):
                    found[relative] = sha256(full.read_bytes())
                else:
                    found[relative] = "other"
            directories[:] = [d for d in directories if not os.path.islink(os.path.join(root, d))
                              and not getattr(os.lstat(os.path.join(root, d)), "st_reparse_tag", 0)]
        return found

    def client_snapshot(self) -> dict:
        """The snapshot without our state directory (journals): what belongs to the user and to the clients."""
        return self.snapshot(without=(".local",))

    def claude_calls(self) -> list:
        if not self.claude_log.exists():
            return []
        return [json.loads(line)["args"] for line in self.claude_log.read_text(encoding="utf-8").splitlines()]

    def claude_verbs(self) -> list:
        return [args[1] for args in self.claude_calls() if args[:1] == ["mcp"]]


def changed(before: dict, after: dict) -> dict:
    """The names whose state differs between two snapshots: name -> (before, after), absent as None."""
    return {name: (before.get(name), after.get(name)) for name in sorted(set(before) | set(after))
            if before.get(name) != after.get(name)}


def leaks(values, *texts, files=()) -> list:
    """Where a planted value appears: the index of the text or the name of the file, never the value itself."""
    found = []
    for value in values:
        raw = value.encode("utf-8")
        found += [f"text[{index}]" for index, text in enumerate(texts) if value in (text or "")]
        found += [Path(name).name for name in files if raw in Path(name).read_bytes()]
    return sorted(set(found))


def files_below(root: Path) -> list:
    return sorted(str(Path(base) / name) for base, _, names in os.walk(root) for name in names
                  if os.path.isfile(os.path.join(base, name)))


def private(path: Path, *, directory=False) -> bool:
    """The product's own reading of "private" (Windows: owner and DACL through ``_winfs``; POSIX: mode)."""
    return qs._private(Path(path), 0o700 if directory else 0o600, directory=directory)
