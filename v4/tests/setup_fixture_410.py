"""Shared support for the 4.1.0 setup tests (docs/SETUP_4_1_0.md): temporary HOME only.

Nothing here reaches the real HOME, launchd, the network or a real client: every subprocess
goes through ``FakeSystem`` (``run=``), which refuses any command it does not know.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

from memory_os_v4.ops import quickstart as qs

# Planted secrets: must never appear in a preview, report, journal, error or doctor output.
FOREIGN_SECRET = "sk-FOREIGN-SENTINEL-7f3a9c1e5b2d4f60"
BEARER_SECRET = "PREVIOUS-BEARER-SENTINEL-0a1b2c3d4e5f"
ACCOUNT_SECRET = "oauth-ACCOUNT-SENTINEL-99887766"
SECRETS = (FOREIGN_SECRET, BEARER_SECRET, ACCOUNT_SECRET)
# Injected into failure paths only: subprocess output, server log, doctor details, exceptions.
LEAK_SECRET = "leak-FAILURE-PATH-SENTINEL-5c6d7e8f"
BACKUP_KEY = b"BACKUP-KEY-SENTINEL-0123456789ab"  # 32 bytes, also searched as hex

SIX = ("claude-code", "claude-desktop", "codex", "cursor", "vscode", "antigravity")
FILE_CLIENTS = ("claude-desktop", "codex", "cursor", "vscode", "antigravity")
JSON_CLIENTS = ("claude-desktop", "cursor", "vscode", "antigravity")

PATHS = {
    "claude-code": ".claude.json",
    "claude-desktop": "Library/Application Support/Claude/claude_desktop_config.json",
    "codex": ".codex/config.toml",
    "cursor": ".cursor/mcp.json",
    "vscode": "Library/Application Support/Code/User/mcp.json",
    "antigravity": ".gemini/config/mcp_config.json",
}

CODEX_TOML = (
    "# Codex settings kept by the user\n"
    'model = "gpt-5"   # inline comment\n'
    "\n"
    "[mcp_servers.other]\n"
    'command = "other-server"\n'
    'args = ["--flag"]  # keep me\n'
    "\n"
    "[mcp_servers.other.env]\n"
    f'API_KEY = "{FOREIGN_SECRET}"\n'
    "\n"
    "[profiles.work]\n"
    'approval_policy = "never"\n'
)


def native_windows() -> bool:
    """4.3.0 W7-P1b: True when the PRODUCT configures the clients by its Windows table for this call.

    That is a real Windows host that no fixture presents as another system (``setup_context`` presents macOS: the
    product then follows the macOS table and ``PATHS`` stays the truth). Always False on POSIX: nothing changes there.
    """
    if os.name != "nt":
        return False
    from memory_os_v4.ops import clients
    return clients.normalize_platform() == clients.WINDOWS_OS


def client_path(home: Path, key: str) -> Path:
    """The file of a client where the PRODUCT reads and writes it for this host.

    POSIX (and a simulated macOS): ``home / PATHS[key]``, as always. A real Windows host: the product's own
    ``Client.config_path(home)`` (``%USERPROFILE%\\.copilot\\mcp-config.json`` for VS Code, ``%APPDATA%\\Claude\\…``
    for Claude Desktop), so a test never reads a macOS path the product does not touch there. A client the product
    refuses on Windows (contract D14) or whose folder cannot be established raises its ``ClientPathError``: a test
    on such a client fails instead of passing on a file nobody wrote.
    """
    if not native_windows():
        return Path(home) / PATHS[key]
    from memory_os_v4.ops.clients import CLIENTS
    return next(client for client in CLIENTS if client.key == key).config_path(Path(home))


def table_key(key: str) -> str:
    """Name of the server table in a client's JSON file: VS Code's ``servers`` (``mcp.json``), else ``mcpServers``;
    on a real Windows host VS Code is configured by the Copilot rule (``copilot-json``: ``mcpServers``)."""
    return "servers" if key == "vscode" and not native_windows() else "mcpServers"


def windows_profile(home: Path, monkeypatch) -> None:
    """4.3.0 W7-P1b: on a real Windows host, the profile folders the product reads from the environment
    (``clients.py``: ``%APPDATA%``, ``%LOCALAPPDATA%``; never guessed, required under the selected HOME) are those of
    the TEST home, as they are below ``%USERPROFILE%`` on a real profile. Nothing is done on POSIX."""
    if os.name != "nt":
        return
    monkeypatch.setenv("APPDATA", str(Path(home) / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(Path(home) / "AppData" / "Local"))


def _dump(data, indent) -> str:
    return json.dumps(data, indent=indent, ensure_ascii=False) + "\n"


def client_files(*, native: bool = False) -> dict[str, str]:
    """Canonical fixture configs, each with unrelated entries and its own indentation.

    ``native`` (W7-P1b): the VS Code file carries the server table of the host's format (``table_key``); the
    default keeps the macOS file whatever the host."""
    other = {"command": "other-server", "args": ["--flag"], "env": {"API_KEY": FOREIGN_SECRET}}
    return {
        "claude-code": _dump({"numStartups": 3, "oauthAccount": {"accessToken": ACCOUNT_SECRET},
                              "mcpServers": {"other": other}}, 2),
        "claude-desktop": _dump({"globalShortcut": "Alt+Space", "mcpServers": {"filesystem": other}}, 4),
        "codex": CODEX_TOML,
        "cursor": _dump({"mcpServers": {"other": other}}, "\t"),
        "vscode": _dump({(table_key("vscode") if native else "servers"): {"other": {"type": "stdio", **other}},
                         "inputs": []}, 2),
        "antigravity": _dump({"mcpServers": {"other": other}, "théme": "sombre"}, 2),
    }


def write(home: Path, rel: str, text: str, mode: int = 0o600) -> Path:
    path = home / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)
    return path


def make_home(tmp_path: Path, *, native: bool = False) -> Path:
    """The HOME with the six client files at their macOS paths (``PATHS``).

    ``native`` (W7-P1b), on a real Windows host only: a client the product accepts there has its file where the
    product reads it (``client_path``), with the same exact bytes as on POSIX (no newline translation); a client the
    product refuses there keeps its macOS file, which nothing reads. ``native`` changes nothing on POSIX."""
    home = tmp_path / "home"
    home.mkdir()
    for key, text in client_files(native=native).items():
        if native and native_windows():
            from memory_os_v4.ops.clients import ClientPathError
            try:
                path = client_path(home, key)
            except ClientPathError:
                path = None
            if path is not None and path != home / PATHS[key]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text.encode("utf-8"))
                os.chmod(path, 0o600)
                continue
        write(home, PATHS[key], text)
    return home


def tree(root: Path) -> dict:
    """Full inventory: every path with type, mode, mtime and bytes (symlinks not followed)."""
    out = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        out[str(path.relative_to(root))] = (
            info.st_mode, info.st_mtime_ns,
            path.read_bytes() if path.is_file() and not path.is_symlink() else b"")
    return out


def contents(root: Path) -> dict:
    """Bytes only (for data that may be re-stat'ed but must never change)."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def servers(home: Path, key: str) -> dict:
    """The MCP server table of a client fixture, parsed."""
    text = client_path(home, key).read_text(encoding="utf-8")
    if key == "codex":
        import tomllib
        return tomllib.loads(text).get("mcp_servers", {})
    return json.loads(text)[table_key(key)]


def set_entry(home: Path, key: str, entry: dict) -> None:
    """Plant an existing ``memory-os-ai`` entry in a JSON client fixture."""
    path = client_path(home, key)
    data = json.loads(path.read_text(encoding="utf-8"))
    data[table_key(key)]["memory-os-ai"] = entry
    path.write_text(_dump(data, 2), encoding="utf-8")


EXISTING = {
    "direct-http": {"type": "http", "url": "http://127.0.0.1:8765/mcp/",
                    "headers": {"Authorization": "Bearer " + BEARER_SECRET}},
    "legacy-v3": {"command": "/old/python", "args": ["-m", "memory_os_ai.server"]},
    "other": {"command": "some-wrapper", "args": ["memory"]},
}


class FakeSystem:
    """Injected ``run``: launchctl, pgrep and the ``claude`` CLI, nothing else."""

    def __init__(self, home: Path):
        self.home = home
        self.calls: list[list[str]] = []
        self.loaded = False
        self.service: dict | None = None  # the planned service, once a test has one
        self.desktop_running = False
        self.claude_fails = False
        self.bootstrap_fails = False
        self.bootout_mode = "ok"      # ok | fail | timeout | lingers (returns 0, job still loaded)
        self.job_replaced = False     # the loaded job is no longer the planned program
        self.observe_after_stop = "normal"  # normal | error | timeout: what ``print`` does once a stop was sent
        self.stop_sent = False
        self.crashing = None          # (runs, last exit code) reported by launchctl print
        self.noise = ""               # appended to the stdout/stderr of every command
        self.clock = None             # FakeClock advanced by commands that "take time"
        self.hooks: dict = {}         # (tool, verb) -> callable run before the command
        # systemd --user only (4.1.1 L4)
        self.enabled = False          # activation (``UnitFileState``), distinct from ``loaded`` (activity)
        self.drop_ins = ""            # ``DropInPaths`` reported by ``systemctl show``
        self.need_reload = "no"       # ``NeedDaemonReload``
        self.reload_fails = False     # ``daemon-reload`` returns 1
        self.show_extra = ""          # raw text appended to the ``show`` output (closed-form checks)
        # 4.1.1 L4, D6 bis: the process of the job, compared with the PID the server answers with
        self.pid = 4242               # launchd ``pid`` / systemd ``MainPID`` of the running job
        self.process = True           # False: the job is loaded and has no process
        self.claude_noop = False      # ``claude mcp add/remove`` return 0 and change nothing

    def _done(self, returncode=0, stdout="", stderr=""):
        return SimpleNamespace(returncode=returncode, stdout=stdout + self.noise, stderr=stderr + self.noise)

    def __call__(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        hook = self.hooks.get(tuple(argv[:3])) or self.hooks.get(tuple(argv[:2]))
        if hook:
            hook()
        if argv[:2] == ["launchctl", "print"]:
            if self.stop_sent and self.observe_after_stop == "timeout":
                raise subprocess.TimeoutExpired(argv, 5, output=self.noise, stderr=self.noise)
            if self.stop_sent and self.observe_after_stop == "error":
                return self._done(1, stderr="Operation not permitted while System Integrity Protection is engaged")
            if not self.loaded or self.service is None:
                return self._done(113, stderr="Could not find service")
            program = "/foreign/bin/other-server" if self.job_replaced else self.service["argv"][0]
            text = f"program = {program}\narguments = {{\n" + "\n".join(self.service["argv"]) + "\n}\n"
            text += "\n".join(f"{k} => {v}" for k, v in self.service["env"].items())
            if self.crashing:
                text += f"\nruns = {self.crashing[0]}\nlast exit code = {self.crashing[1]}\nstate = spawn scheduled\n"
            elif self.process:
                text += f"\nstate = running\npid = {self.pid}\n"
            return self._done(0, stdout=text)
        if argv[:2] == ["launchctl", "bootstrap"]:
            if self.bootstrap_fails:
                return self._done(5, stderr="Bootstrap failed: 5: Input/output error")
            self.loaded = True
            return self._done()
        if argv[:2] == ["launchctl", "bootout"]:
            self.stop_sent = True
            if self.bootout_mode == "timeout":
                raise subprocess.TimeoutExpired(argv, 15, output=self.noise, stderr=self.noise)
            if self.bootout_mode == "fail":
                return self._done(3, stderr="Boot-out failed: 3: No such process")
            if self.bootout_mode == "ok":
                self.loaded = False
            return self._done()
        if argv[:2] == ["systemctl", "--user"]:
            return self._systemctl(argv, kwargs)
        if argv[:2] == ["pgrep", "-x"]:
            return self._done(0 if self.desktop_running else 1)
        if argv[:2] == ["claude", "mcp"]:
            assert kwargs["env"]["HOME"] == str(self.home), "claude CLI must run against the selected HOME"
            if self.clock:
                self.clock.advance(40)
            if self.claude_fails:
                return self._done(1, stderr="refused")
            if self.claude_noop:
                return self._done()
            path = self.home / ".claude.json"
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            table = data.setdefault("mcpServers", {})
            if argv[2] == "add":
                split = argv.index("--")
                env = {argv[i + 1].split("=", 1)[0]: argv[i + 1].split("=", 1)[1]
                       for i, value in enumerate(argv[:split]) if value == "--env"}
                table["memory-os-ai"] = {"type": "stdio", "command": argv[split + 1],
                                         "args": argv[split + 2:], "env": env}
            elif argv[2] == "remove":
                table.pop("memory-os-ai", None)
            else:
                raise AssertionError(f"unexpected claude command: {argv}")
            path.write_text(_dump(data, 2), encoding="utf-8")
            return self._done()
        raise AssertionError(f"unexpected system command: {argv}")

    def verbs(self, tool: str = "launchctl") -> list[str]:
        if tool == "systemctl":  # ``systemctl --user <verb> …``
            return [argv[2] for argv in self.calls if argv[0] == tool]
        return [argv[1] for argv in self.calls if argv[0] == tool]

    def _systemctl(self, argv, kwargs):
        """4.1.1 L4: fake ``systemctl --user``. ``show`` prints a FROZEN text (``SYSTEMD_SHOW_*`` below),
        in systemd's own order, whatever properties are requested; only literal fields are filled in.

        Activity (``loaded``: a process runs, ``ActiveState``) and activation (``enabled``:
        ``UnitFileState``) are two separate switches: ``enable --now`` / ``disable --now`` move
        both, ``start`` / ``stop`` move the activity only.
        """
        verb = argv[2]
        unit = None if self.service is None else self.service["label"] + ".service"
        if verb == "show":
            assert argv[4] == "--no-pager" and argv[5].startswith("--property="), argv
            if self.stop_sent and self.observe_after_stop == "timeout":
                raise subprocess.TimeoutExpired(argv, 5, output=self.noise, stderr=self.noise)
            if self.stop_sent and self.observe_after_stop == "error":
                return self._done(1, stderr="Failed to connect to bus: No medium found")
            path = None if self.service is None else Path(self.service["path"])
            on_disk = path is not None and path.is_file()
            if argv[3] != unit or not (self.loaded or self.enabled or on_disk):
                text = SYSTEMD_SHOW_NOT_FOUND
            else:
                running = self.loaded and not self.crashing and self.process
                text = systemd_show(
                    python="/foreign/bin/other-server" if self.job_replaced else self.service["argv"][0],
                    port=self.service["argv"][self.service["argv"].index("--port") + 1],
                    store=self.service["env"]["MEMORY_V4_DIR"], token=self.service["env"]["MEMORY_V4_TOKEN_FILE"],
                    label=self.service["label"], unit=str(path),
                    active="active" if running else "activating" if self.loaded else "inactive",
                    sub="running" if running else "auto-restart" if self.loaded else "dead",
                    pid=str(self.pid) if running else "0", enabled="enabled" if self.enabled else "disabled",
                    restarts=str(max(0, self.crashing[0] - 1)) if self.crashing else "0",
                    code="1" if self.crashing else "0", status=str(self.crashing[1]) if self.crashing else "0",
                    drop_ins=self.drop_ins, reload=self.need_reload)
            return SimpleNamespace(returncode=0, stderr=self.noise, stdout=text + self.show_extra)
        if verb == "daemon-reload":
            return self._done(1, stderr="Failed to reload daemon") if self.reload_fails else self._done()
        if verb == "enable":
            assert argv[3:] == ["--now", unit], argv
            if self.bootstrap_fails:
                return self._done(1, stderr="Failed to enable unit: Unit file does not exist")
            self.loaded = self.enabled = True
            return self._done()
        if verb == "disable":
            assert argv[3:] == ["--now", unit], argv
            self.stop_sent = True
            if self.bootout_mode == "timeout":
                raise subprocess.TimeoutExpired(argv, 15, output=self.noise, stderr=self.noise)
            if self.bootout_mode == "fail":
                return self._done(1, stderr="Failed to disable unit: Access denied")
            if self.bootout_mode == "ok":
                self.loaded = self.enabled = False
            return self._done()
        if verb in ("stop", "start"):
            assert argv[3:] == [unit], argv
            self.loaded = verb == "start"
            return self._done()
        raise AssertionError(f"unexpected systemctl command: {argv}")


# Frozen ``systemctl --user show`` texts (4.1.1 L4), written from the systemd documentation and kept
# as literal text: they are NOT derived from the code that reads them. Order and extra detail
# (timestamps, ``code=(null)``) are systemd's. ``@NAME@`` fields are plain substitutions.
SYSTEMD_SHOW_NOT_FOUND = (
    "MainPID=0\nNRestarts=0\nExecMainCode=0\nExecMainStatus=0\nEnvironment=\nLoadState=not-found\n"
    "ActiveState=inactive\nSubState=dead\nFragmentPath=\nUnitFileState=\nDropInPaths=\nNeedDaemonReload=no\n")
SYSTEMD_SHOW_LOADED = (
    "MainPID=@PID@\n"
    "NRestarts=@RESTARTS@\n"
    "ExecMainCode=@CODE@\n"
    "ExecMainStatus=@STATUS@\n"
    "ExecStart={ path=@PYTHON@ ; argv[]=@PYTHON@ -m memory_os_v4.server --transport http --host 127.0.0.1 "
    "--port @PORT@ --warm ; ignore_errors=no ; start_time=[Mon 2026-11-23 17:02:11 CET] ; stop_time=[n/a] ; "
    "pid=@PID@ ; code=(null) ; status=0/0 }\n"
    "Environment=MEMORY_V4_DIR=@STORE@ MEMORY_V4_TOKEN_FILE=@TOKEN@ MEMORY_V4_SERVICE_LABEL=@LABEL@ "
    "TOKENIZERS_PARALLELISM=false\n"
    "LoadState=loaded\n"
    "ActiveState=@ACTIVE@\n"
    "SubState=@SUB@\n"
    "FragmentPath=@UNIT@\n"
    "UnitFileState=@ENABLED@\n"
    "DropInPaths=@DROP_INS@\n"
    "NeedDaemonReload=@RELOAD@\n")


def systemd_show(**fields) -> str:
    text = SYSTEMD_SHOW_LOADED
    for name, value in fields.items():
        text = text.replace("@" + name.upper() + "@", value)
    import re
    assert not re.search(r"@[A-Z_]+@", text), text
    return text


class FakeClock:
    """Deterministic monotonic clock: it moves only when a fake step says how long it took."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, milliseconds: float) -> None:
        self.now += milliseconds / 1000


def resource_plan(home: Path, resources) -> dict:
    """Synthetic ``provision.plan`` result: resources present, nothing to download."""
    env = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    if "granite" in resources:
        env["HF_HUB_CACHE"] = str(home / "cache")
    if "cl100k" in resources:
        env["MEMORY_V4_CL100K_PATH"] = str(home / "table")
    return {"ok": True, "ready": True, "download_bytes": 0, "peak_additional_bytes_upper_bound": 1_000_000,
            "resources": list(resources), "env": env}


def setup_context(tmp_path: Path, monkeypatch) -> SimpleNamespace:
    """A whole fake machine: HOME with the six clients, settings below HOME, fake system."""
    from memory_os_v4 import __version__, readiness
    from memory_os_v4.ops import provision, qualified_runtime
    from memory_os_v4.ops.settings import OpsSettings

    home = make_home(tmp_path)
    python = home / "runtime/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text("# synthetic executable, never executed")
    python.chmod(0o700)
    settings = OpsSettings("http://127.0.0.1:43219/mcp/", home / ".config/memory-os/http.token",
                           home / ".local/share/memory-os/store", home / "memory-os-backups",
                           home / ".config/memory-os/backup.key", home / ".local/state/memory-os/ops",
                           "test.memory-os")
    identity = {"version": __version__, "commit": "a" * 40, "source_dirty": False,
                "identity_source": "embedded_descriptor"}
    system = FakeSystem(home)
    clock = system.clock = FakeClock()
    seen = SimpleNamespace(plan_calls=[], apply_calls=[], runtime_calls=[], ready_calls=[])

    def fake_plan(**kwargs):
        seen.plan_calls.append(kwargs)
        return resource_plan(home, tuple(kwargs.get("resources", ("granite", "cl100k"))))

    def fake_apply(preview, **kwargs):
        seen.apply_calls.append((preview, kwargs))
        clock.advance(2000)
        return dict(preview)

    def fake_runtime(**kwargs):
        seen.runtime_calls.append(kwargs)
        return {"ok": True, "state": "qualified", "mismatches": {}, "profile_id": "synthetic"}

    # ``pid``: the server answers with its own PID (D6 bis); here the process of the fake job.
    ready = {"version": __version__, "capabilities": {"store": {"instance_id": "synthetic"}},
             "ok": True, "server": "memory-os-v4", "pid": 4242}

    def fake_ready(*args, **kwargs):
        seen.ready_calls.append(kwargs)
        clock.advance(3000)
        return ready

    monkeypatch.setattr(qs.sys, "platform", "darwin")
    monkeypatch.setattr(qs.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(qs.shutil, "disk_usage", lambda *a: SimpleNamespace(free=20_000_000_000))
    monkeypatch.setattr(qs, "_port_state", lambda port, **kw: "free")
    monkeypatch.setattr(qs, "_ready", fake_ready)
    monkeypatch.setattr(readiness, "build_identity", lambda: dict(identity))
    monkeypatch.setattr(provision, "plan", fake_plan)
    monkeypatch.setattr(provision, "apply", fake_apply)
    monkeypatch.setattr(provision, "guard", lambda *a: None)
    monkeypatch.setattr(qualified_runtime, "inspect_current", fake_runtime)
    # 4.1.1 L3: the target interpreter is probed by executing it; the synthetic one is never executed
    # and answers like the library of the test process (late-bound: a patched ``inspect`` is followed).
    monkeypatch.setattr(qs.sqlite_runtime, "probe_target", lambda python, **kw: qs.sqlite_runtime.inspect())
    return SimpleNamespace(root=tmp_path, home=home, python=str(python), settings=settings,
                           identity=identity, system=system, seen=seen, ready=ready, clock=clock)


def prepare(c, *, profile, clients=("cursor",), **kwargs) -> dict:
    """``quickstart.prepare`` with the explicit profile required by the 4.1.0 setup contract."""
    plan = qs.prepare(c.settings, home=c.home, python=c.python, clients=clients, run=c.system,
                      profile=profile, **kwargs)
    c.system.service = plan.get("service")
    return plan


def install(c, *, profile, clients=("cursor",), doctor_checks=None, probe=None, **kwargs) -> dict:
    """Preview then explicit apply through the fakes; returns the apply journal document.

    Fake durations: resources 2000 ms, readiness 3000 ms, doctor 500 ms, relay probe 700 ms,
    each ``claude`` command 40 ms; everything else takes no time on the injected clock.
    """
    from memory_os_v4.ops.doctor import Check
    plan = prepare(c, profile=profile, clients=clients, **kwargs)
    assert plan["ok"], plan.get("blockers")

    def doctor_run(settings):
        c.clock.advance(500)
        return doctor_checks if doctor_checks is not None else [Check("server", "PASS", "synthetic")]

    async def default_probe(python, env, **options):
        c.clock.advance(700)
        return {"connected": True, "real_client_usage": "unmeasured", "demo": options.get("demo", False)}
    return qs.apply_install(plan, c.settings, home=c.home, run=c.system, probe=probe or default_probe,
                            doctor_run=doctor_run, clock=c.clock)


async def fake_probe(python, env, **kwargs):
    return {"connected": True, "real_client_usage": "unmeasured", "demo": kwargs.get("demo", False)}


def write_memories(c, count=3, *, tag="after-install") -> dict:
    """Real engine, lexical profile (no ML): new committed transactions in the installed store."""
    from memory_os_v4 import Config, MemoryV4
    keys = {f"{tag}-{index}-zebra{4471 + index}": f"The {tag} decision number {index} is zebra{4471 + index}."
            for index in range(count)}
    with MemoryV4(config=Config.lexical(data_dir=str(c.settings.store_dir))) as engine:
        for text in keys.values():
            assert engine.add_facts([{"text": text}], project="kept")["added"]
    return keys


def read_memories(c, keys) -> dict:
    """Reopen the store with the engine and search each memory back."""
    from memory_os_v4 import Config, MemoryV4
    found = {}
    with MemoryV4(config=Config.lexical(data_dir=str(c.settings.store_dir))) as engine:
        for key, text in keys.items():
            found[key] = text in [hit.item.text for hit in engine.search(key.rsplit("-", 1)[1], top_k=5, project="kept")]
        instance = engine.store.meta.get("store_instance_id")
    return {"found": found, "instance_id": instance}


def plant_data(c) -> None:
    """Memory written *after* the install: store, backups and key must survive every exit."""
    c.settings.store_dir.mkdir(parents=True, exist_ok=True)
    (c.settings.store_dir / "store.sqlite3").write_bytes(b"SQLite format 3\x00 new writes since install")
    (c.settings.store_dir / "store.sqlite3-wal").write_bytes(b"uncheckpointed new write")
    c.settings.backup_dir.mkdir(parents=True, exist_ok=True)
    (c.settings.backup_dir / "backup-0001.enc").write_bytes(b"encrypted backup")
    c.settings.backup_key.parent.mkdir(parents=True, exist_ok=True)
    if not c.settings.backup_key.exists():
        c.settings.backup_key.write_bytes(BACKUP_KEY)
        c.settings.backup_key.chmod(0o600)


def data_inventory(c) -> dict:
    """Bytes of everything the user owns: store, backups, backup key, token."""
    out = {}
    for root in (c.settings.store_dir, c.settings.backup_dir):
        if root.exists():
            out.update({str(root / name): data for name, data in contents(root).items()})
    for path in (c.settings.backup_key, c.settings.token_file):
        if path.exists():
            out[str(path)] = path.read_bytes()
    return out


def raw_logs(c) -> list[Path]:
    """Raw source logs written by the SERVER, kept as they are: never a diagnostic we produce."""
    return [c.settings.ops_dir / "logs/server.err"]


def all_text(root: Path, *, skip_suffixes=(".bak",), exclude=()) -> str:
    """Concatenated text of every file WE produce below ``root``.

    Excluded, and checked separately by the tests: verbatim private backups (``*.bak``) and the
    exact raw source logs named in ``exclude``.
    """
    excluded = {Path(path) for path in exclude}
    parts = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix not in skip_suffixes and path not in excluded:
            parts.append(path.read_bytes().decode("utf-8", errors="replace"))
    return "\n".join(parts)
