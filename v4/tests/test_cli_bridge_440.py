"""4.4.0, Lot 5 (arbitrages P8, P10, P11; D13, D14; the single pass on ``ops/cli.py``): ``memory-os-admin bridge
prepare|verify`` wired into the CLI (the module itself is ``test_ssh_bridge_440.py``).

What is proven here:

- routed BEFORE the settings, like ``snippet`` (``OpsSettings.from_env`` raising is never reached by the route), with
  the arguments of the parser and ``client_fragments.KEYS`` handed to ``ssh_bridge.main``;
- usage: a missing or unknown subcommand, a missing ``--ssh``/``--server-on``, a ``--server-on`` outside
  ``remote|local``, a non-numeric ``--port``, an abbreviated option, an extra argument: exit 2 from the parser,
  nothing on stdout, ``ssh_bridge.main`` never called; ``bridge --help`` and the module docstring (``--help``) name
  both subcommands (the guard of ``test_cli_lot4_440`` stays green);
- exit codes and output: one JSON object on stdout and nothing on stderr; 0 (prepared), 1 (a refusal of the tunnel or
  of the server), 2 (arguments, settings, relay timing); a foreign exception is ``bridge_failed`` with its listed
  label only;
- end to end in CHILD processes (``python -B -m memory_os_v4.ops.cli bridge ...``) on a throwaway environment
  (``ui_client_440.child_env``: an EPHEMERAL ``MEMORY_V4_URL``, 8765 refused, throwaway token, HOME, ops directory and
  store) against a real HTTP server of this tree: ``bridge_verified`` with the engine's identity, ``prepare`` of a
  reverse tunnel, ``tunnel_down``; the token in no argument and no output; nothing created in the ops directory;
- ``test_windows_bridge_is_refused_natively`` (D14, real Windows, the platform not simulated): both subcommands exit 2
  with ``bridge_unsupported_platform``, no connection, HOME and the ops directory unchanged.

P10 (MA11): every other test is POSIX (``test_posix_*``); the tests of the other system are removed at the end of the
module (never skipped). LEXICAL module, no marker, no skip, no sleep (bounded waits by events and timeouts). Every
test runs with HOME, the store, ops and backup directories, the token file and an ephemeral ``MEMORY_V4_URL`` below
its ``tmp_path`` (autouse ``isolated``); the relay timing of the process is restored after each test.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading

import pytest

import ui_client_440 as ui
from memory_os_v4 import Config, MemoryV4, server
from memory_os_v4.ops import auth, cli, relay
from memory_os_v4.ops import client_fragments as cf
from memory_os_v4.ops import ssh_bridge as sb
from memory_os_v4.ops.settings import URL_RULE, OpsSettings

WINDOWS = os.name == "nt"
MARK = "CLIBRIDGE440-" + "witness-" + "f00d"


# ------------------------------------------------------------------------------------------------------ fixtures
@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Throwaway HOME, store, ops and backup directories, a token file and an ephemeral URL (never 8765); the relay
    timing of this process restored after the test (``bridge`` configures it)."""
    home = tmp_path / "home"
    home.mkdir()
    for name in [name for name in os.environ if name.startswith("MEMORY_V4_")]:
        monkeypatch.delenv(name)
    token = tmp_path / "cfg" / "http.token"
    auth.create_token(token)
    values = {"HOME": home, "USERPROFILE": home, "MEMORY_V4_DIR": tmp_path / "store",
              "MEMORY_V4_OPS_DIR": tmp_path / "ops", "MEMORY_V4_BACKUP_DIR": tmp_path / "backups",
              "MEMORY_V4_BACKUP_KEY": tmp_path / "cfg" / "backup.key", "MEMORY_V4_TOKEN_FILE": token,
              "MEMORY_V4_URL": f"http://127.0.0.1:{ui.free_port()}/mcp/"}
    for name, value in values.items():
        monkeypatch.setenv(name, str(value))
    ui.assert_not_production(dict(os.environ))
    saved = relay.current_timing()
    yield OpsSettings.from_env()
    relay.configure(saved)


def refuse_settings(monkeypatch):
    monkeypatch.setattr(OpsSettings, "from_env", classmethod(lambda cls: pytest.fail("the settings were read")))


def tree(root: Path) -> dict:
    if not root.exists():
        return {}
    return {path.relative_to(root).as_posix(): (None if path.is_dir() else path.read_bytes())
            for path in sorted(root.rglob("*"))}


def run(argv, capsys) -> tuple[int, dict]:
    """``cli.main(argv)``: exactly one JSON object on stdout, nothing on stderr."""
    code = cli.main(argv)
    out, err = capsys.readouterr()
    assert err == "", err
    return code, json.loads(out)


def free_port() -> int:
    """An ephemeral port nobody listens on (freed just before): ``ui.free_port``, THE guard of the ports of the tests
    (never a port of ``ui.FORBIDDEN_PORTS``, 8765 and 8766; a bounded number of draws)."""
    return ui.free_port()


# ------------------------------------------------------------------------------------------- routing and usage
def test_posix_bridge_is_routed_before_the_settings(isolated, monkeypatch, capsys):
    refuse_settings(monkeypatch)
    seen = []

    def fake(args, *, fragment_keys=()):
        seen.append((args.cmd, args.bridge_cmd, vars(args).get("ssh"), vars(args).get("server_on"),
                     vars(args).get("port"), vars(args).get("expect_store_instance_id"), tuple(fragment_keys)))
        return 0, {"ok": True, "code": "routed"}

    monkeypatch.setattr(sb, "main", fake)
    assert run(["bridge", "verify"], capsys) == (0, {"ok": True, "code": "routed"})
    assert run(["bridge", "verify", "--expect-store-instance-id", "ab" * 16], capsys)[0] == 0
    assert run(["bridge", "prepare", "--ssh", "vps", "--server-on", "local", "--port", "8766"], capsys)[0] == 0
    assert seen == [("bridge", "verify", None, None, None, None, cf.KEYS),
                    ("bridge", "verify", None, None, None, "ab" * 16, cf.KEYS),
                    ("bridge", "prepare", "vps", "local", 8766, None, cf.KEYS)]


@pytest.mark.parametrize("argv", [
    ["bridge"], ["bridge", "open"], ["bridge", "prepare"], ["bridge", "prepare", "--ssh", "vps"],
    ["bridge", "prepare", "--server-on", "remote"], ["bridge", "prepare", "--ssh", "vps", "--server-on", "elsewhere"],
    ["bridge", "prepare", "--ssh", "vps", "--server-on", "remote", "--port", "abc"],
    ["bridge", "prepare", "--ssh", "vps", "--server-on", "remote", "--port", "8766.0"],
    ["bridge", "prepare", "--ss", "vps", "--server-on", "remote"],
    ["bridge", "prepare", "--ssh", "vps", "--server", "remote"],
    ["bridge", "prepare", "--ssh", "-oProxyCommand=x", "--server-on", "remote"],
    ["bridge", "verify", "--expect", "ab"], ["bridge", "verify", "extra"], ["bridge", "verify", "--port", "8766"],
])
def test_posix_bridge_usage_errors_exit_2_before_anything(argv, isolated, monkeypatch, capsys):
    refuse_settings(monkeypatch)
    monkeypatch.setattr(sb, "main", lambda *a, **k: pytest.fail("ssh_bridge.main was called"))
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    out, err = capsys.readouterr()
    assert (caught.value.code, out) == (2, "") and "usage: memory-os-admin" in err and "error:" in err
    # argparse: a subparser's own errors show its usage; extra arguments are reported by the top-level parser.
    assert "usage: memory-os-admin bridge" in err or "unrecognized arguments" in err


def test_posix_bridge_help_and_the_module_docstring(capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(["bridge", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert caught.value.code == 0 and "{prepare,verify}" in out and "print the exact ssh command" in out
    with pytest.raises(SystemExit):
        cli.main(["bridge", "prepare", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert all(option in out for option in ("--ssh DEST", "--server-on {remote,local}", "--port N"))
    with pytest.raises(SystemExit):
        cli.main(["bridge", "verify", "--help"])
    assert "--expect-store-instance-id ID" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    commands = re.search(r"\{([a-z,-]+)\}", capsys.readouterr().out).group(1).split(",")
    assert "bridge" in commands
    lines = cli.__doc__.splitlines()
    assert [line.split()[0] for line in lines[2:] if line.strip() and not line.startswith(" ")].count("bridge") == 1
    doc = " ".join(cli.__doc__.split())
    assert ("bridge prepare|verify SSH tunnel to a server on another machine (macOS, Linux; runs nothing, never "
            "prints the token it reads, declared limit: SSH_BRIDGE_v1.md, section 2): prepare --ssh DEST --server-on remote|local [--port N] prints the exact ssh command; verify "
            "[--expect-store-instance-id ID] checks the token file, /health, the server identity") in doc


# ------------------------------------------------------------------------------------- exit codes, one object
def test_posix_exit_codes_and_one_json_object(isolated, tmp_path, monkeypatch, capsys):
    port = free_port()
    code, report = run(["bridge", "prepare", "--ssh=-oProxyCommand=x", "--server-on", "remote"], capsys)
    assert (code, report["code"]) == (2, "invalid_destination") and "ProxyCommand" not in json.dumps(report)
    assert run(["bridge", "prepare", "--ssh", "vps", "--server-on", "remote", "--port", "80"], capsys)[1][
        "code"] == "invalid_port"
    code, report = run(["bridge", "prepare", "--ssh", "vps", "--server-on", "remote", "--port", str(port)], capsys)
    assert (code, report["code"], report["ssh_argv"][8:]) == (0, "bridge_prepared",
                                                              ["-L", f"127.0.0.1:{port}:127.0.0.1:{port}", "vps"])
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen(4)
    busy = held.getsockname()[1]
    assert busy not in ui.FORBIDDEN_PORTS
    monkeypatch.setenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S", "0.5")     # this listener never answers the probe
    try:
        code, report = run(["bridge", "prepare", "--ssh", "vps", "--server-on", "remote", "--port", str(busy)],
                           capsys)
    finally:
        held.close()
    assert (code, report["code"], report["holder"]) == (1, "local_port_in_use", "unknown")
    monkeypatch.delenv("MEMORY_V4_RELAY_CONTROL_TIMEOUT_S")
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(tmp_path / "absent.token"))
    code, report = run(["bridge", "verify"], capsys)
    assert (code, report["code"], report["step"]) == (1, "token_missing", "token")
    monkeypatch.setenv("MEMORY_V4_URL", f"https://127.0.0.1:{port}/mcp/{MARK}")
    code, report = run(["bridge", "verify"], capsys)
    assert (code, report["code"], report["error"]) == (2, "settings_invalid", f"{URL_RULE}; nothing was contacted.")
    monkeypatch.setenv("MEMORY_V4_URL", f"http://127.0.0.1:{port}/mcp/")
    monkeypatch.setenv("MEMORY_V4_RELAY_RECONNECT_ATTEMPTS", "1.5")
    code, report = run(["bridge", "prepare", "--ssh", "vps", "--server-on", "remote"], capsys)
    assert (code, report["code"], report["names"]) == (2, "relay_settings_invalid",
                                                       ["MEMORY_V4_RELAY_RECONNECT_ATTEMPTS"])
    assert tree(isolated.ops_dir) == {}


def test_posix_cmd_bridge_reduces_a_foreign_exception(isolated, monkeypatch, capsys):
    def explode(*args, **kwargs):
        raise RuntimeError(MARK + " " + str(isolated.token_file))
    monkeypatch.setattr(sb, "main", explode)
    code, report = run(["bridge", "verify"], capsys)
    assert (code, report) == (1, {"ok": False, "code": "bridge_failed", "step": "internal", "error": "RuntimeError"})


# ----------------------------------------------------------------------------- end to end in child processes
async def _serve_app(app, sock, started, holder):
    import uvicorn

    class StartedServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            started.set()

    inner = app.app
    async with inner.router.lifespan_context(inner):
        holder["server"] = StartedServer(uvicorn.Config(app, lifespan="off", log_level="warning", access_log=False,
                                                         timeout_graceful_shutdown=2))
        await holder["server"].serve(sockets=[sock])


@contextlib.contextmanager
def memory_server(monkeypatch, store_dir: Path, token_file: Path):
    """A real HTTP server of this tree on an EPHEMERAL loopback port (lexical engine, uvicorn on an already bound
    socket, its own event loop in a daemon thread); yields (port, engine)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    assert port not in ui.FORBIDDEN_PORTS
    sock.listen(16)
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="cli-bridge-server-440", daemon=True)
    thread.start()
    engine = MemoryV4(config=Config.lexical(data_dir=str(store_dir)))
    monkeypatch.setattr(server, "_engine", engine)
    try:
        with monkeypatch.context() as patch:
            patch.setenv("MEMORY_V4_TOKEN_FILE", str(token_file))
            patch.setenv("MEMORY_V4_PROJECT", "cli-bridge-440")
            patch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
            patch.setenv("MEMORY_V4_BUILD_COMMIT", "a" * 40)
            app = server._build_http_app("127.0.0.1", port)
        started, holder = threading.Event(), {}
        future = asyncio.run_coroutine_threadsafe(_serve_app(app, sock, started, holder), loop)
        if not started.wait(60):
            future.result(5)
            raise AssertionError("the server did not start")
        try:
            yield port, engine
        finally:
            holder["server"].should_exit = True
            future.result(60)
    finally:
        engine.close()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(60)
        if not thread.is_alive():
            loop.close()


def child(arguments, env, cwd) -> tuple[int, dict, str, list]:
    ui.assert_not_production(env)
    argv = [sys.executable, "-B", "-m", "memory_os_v4.ops.cli", "bridge", *arguments]
    done = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, timeout=120)
    out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8", "replace")
    return done.returncode, json.loads(out), out + err, argv


def test_posix_cli_child_end_to_end(isolated, tmp_path, monkeypatch):
    base = tmp_path / "child"
    probe_env = ui.child_env(base)                       # creates the throwaway token of the child: base/token
    token = auth.read_token(base / "token")
    with memory_server(monkeypatch, tmp_path / "server-store", base / "token") as (port, engine):
        env = ui.child_env(base, port=port)
        assert env["MEMORY_V4_TOKEN_FILE"] == probe_env["MEMORY_V4_TOKEN_FILE"]
        code, report, output, argv = child(["verify"], env, tmp_path)
        assert (code, report["code"]) == (0, "bridge_verified"), output[-3000:]
        assert report["identity"]["store_instance_id"] == engine.store.meta["store_instance_id"]
        assert report["port"] == port and report["next"][:len(cf.KEYS)] == [f"memory-os-admin snippet {key}"
                                                                           for key in cf.KEYS]
        assert token not in output and not any(token in part for part in argv)
        expected = engine.store.meta["store_instance_id"]
        code, report, output, argv = child(["verify", "--expect-store-instance-id", expected], env, tmp_path)
        assert (code, report["identity"]["pinned"]) == (0, True) and token not in output
        code, report, output, _ = child(["prepare", "--ssh", "vps", "--server-on", "local"], env, tmp_path)
        assert (code, report["code"], report["ssh_argv"][8:]) == (0, "bridge_prepared",
                                                                  ["-R", f"127.0.0.1:{port}:127.0.0.1:{port}", "vps"])
    closed = free_port()
    code, report, output, _ = child(["verify"], ui.child_env(base, port=closed), tmp_path)
    assert (code, report["code"], report["port"]) == (1, "tunnel_down", closed) and token not in output
    assert tree(base / "ops") == {} and tree(base / "relay") == {}



# --------------------------------------- cr2 (pre-review r2, r1-borne-get-3): nothing on standard error, in a child
@contextlib.contextmanager
def invalid_initialize_upstream(record: list):
    """A listener on an EPHEMERAL loopback port (THE guard of the bench, ``tcp_fault_proxy_440.ephemeral_socket``:
    never a port of ``FORBIDDEN_PORTS``, a bounded number of draws) that answers
    ``/health`` as a memory server does (the guard's 401 Bearer without Authorization, the memory server's answer with
    it) and every POST with a body that is not JSON (``MARK`` in it): the answer to ``initialize`` is invalid. Its own
    event loop in a daemon thread; yields its port; records each request line."""
    from memory_os_v4 import __version__

    health = json.dumps({"ok": True, "server": "memory-os-v4", "transport": "http", "version": __version__,
                         "engine_loaded": True}).encode()
    invalid = b"not json " + MARK.encode()

    async def handler(reader, writer):
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = await reader.read(65536)
                if not chunk:
                    return
                data += chunk
            head = data.split(b"\r\n\r\n", 1)[0]
            line, authorized = head.split(b"\r\n", 1)[0], b"\r\nauthorization:" in head.lower()
            record.append(line)
            if line.startswith(b"GET /health") and not authorized:
                answer = (b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Bearer\r\nContent-Length: 0\r\n"
                          b"Connection: close\r\n\r\n")
            else:
                body = health if line.startswith(b"GET /health") else invalid
                answer = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n" % len(body)
                          + b"Connection: close\r\n\r\n" + body)
            writer.write(answer)
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    import tcp_fault_proxy_440 as tfp

    sock = tfp.ephemeral_socket("cli bridge invalid upstream")
    port = sock.getsockname()[1]
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="cli-bridge-invalid-440", daemon=True)
    thread.start()
    server = asyncio.run_coroutine_threadsafe(asyncio.start_server(handler, sock=sock), loop).result(60)
    try:
        yield port
    finally:
        async def stop():
            server.close()
            tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        asyncio.run_coroutine_threadsafe(stop(), loop).result(60)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(60)
        if not thread.is_alive():
            loop.close()


def test_posix_a_child_verify_against_an_invalid_initialize_writes_nothing_on_standard_error(isolated, tmp_path):
    """r1-borne-get-3, standard error itself (a CHILD process, ``python -B -m memory_os_v4.ops.cli bridge verify``,
    which configures no logging, so ``logging.lastResort`` prints any record of WARNING or above on standard error):
    the identity read meets an answer to ``initialize`` that is not JSON; the mcp SDK would log "Error parsing JSON
    response" with a traceback holding the received bytes. The command prints its one JSON report
    (``connect_timeout`` at the identity step), standard error stays EMPTY and ``MARK`` appears nowhere. The child
    imports the very package this test imports (its ``PYTHONPATH``), one short attempt (the six variables)."""
    from memory_os_v4.ops import ssh_bridge

    record = []
    base = tmp_path / "invalid"
    with invalid_initialize_upstream(record) as port:
        env = ui.child_env(base, port=port, MEMORY_V4_RELAY_CONNECT_TIMEOUT_S="0.5",
                           MEMORY_V4_RELAY_CONTROL_TIMEOUT_S="0.5", MEMORY_V4_RELAY_RECONNECT_ATTEMPTS="1")
        env["PYTHONPATH"] = str(Path(ssh_bridge.__file__).resolve().parents[2])
        ui.assert_not_production(env)
        done = subprocess.run([sys.executable, "-B", "-m", "memory_os_v4.ops.cli", "bridge", "verify"], env=env,
                              cwd=tmp_path, capture_output=True, timeout=120)
    out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8", "replace")
    report = json.loads(out)
    assert (done.returncode, report["code"], report["step"]) == (1, "connect_timeout", "identity"), out + err
    assert err == "" and MARK not in out
    assert record[:2] == [b"GET /health HTTP/1.1"] * 2 and any(line.startswith(b"POST /mcp") for line in record)


# ------------------------------------------------------------------------------------------------ Windows (D14)
def test_windows_bridge_is_refused_natively(isolated, tmp_path, monkeypatch, capsys):
    """D14 on a real Windows host: the platform is NOT simulated; the connect functions only observe."""
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args[1:] if len(args) > 1 else args)
        raise AssertionError("a connection was attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    before = (tree(tmp_path / "home"), tree(tmp_path / "ops"))
    for argv in (["bridge", "verify"], ["bridge", "prepare", "--ssh", "vps", "--server-on", "remote"]):
        code, report = run(argv, capsys)
        assert (code, report["ok"], report["code"], report["step"]) == (2, False, "bridge_unsupported_platform",
                                                                        "platform")
    assert attempts == [] and (tree(tmp_path / "home"), tree(tmp_path / "ops")) == before


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
