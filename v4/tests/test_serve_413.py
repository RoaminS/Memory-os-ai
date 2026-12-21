"""4.1.3 Lot 3: `memory-os-admin serve`, the service in the foreground (no launchd/systemd)."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from memory_os_v4.ops import serve
from memory_os_v4.ops.auth import create_token, read_token
from memory_os_v4.ops.settings import OpsSettings

UNRETAINED = {"cell_id": None, "retained": False, "label": "debian-12-x86_64-py311",
              "refusal": "debian-12-x86_64-py311 is not one of the retained cells", "sqlite_ok": True,
              "sqlite_version": "3.53.4", "implementation": "cpython"}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


QUALIFIED_BUILD = {"identity_source": "embedded_descriptor", "commit": "a" * 40, "source_dirty": False}


@pytest.fixture
def installation(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    port = free_port()
    # USERPROFILE: Path.home() on Windows (4.3.0, W4); HOME elsewhere.
    for key, value in {"HOME": str(home), "USERPROFILE": str(home), "MEMORY_V4_URL": f"http://127.0.0.1:{port}/mcp/",
                       "MEMORY_V4_TOKEN_FILE": str(home / "token"), "MEMORY_V4_DIR": str(home / "store"),
                       "MEMORY_V4_OPS_DIR": str(home / "ops"),
                       "MEMORY_V4_SERVICE_LABEL": "local.memory-os-serve-test"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("MEMORY_V4_CL100K_PATH", raising=False)
    # The XDG_* of the session (conftest) belong to another HOME; on Linux the systemd --user manager follows
    # XDG_CONFIG_HOME for the HOME of the process, so a value outside this HOME is refused (declared limit,
    # service.py definition_path). This HOME has none, like a fresh account (CI run 2, both Linux cells).
    for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(key, raising=False)
    from memory_os_v4 import readiness
    monkeypatch.setattr(readiness, "build_identity", lambda: dict(QUALIFIED_BUILD))   # an installed wheel
    return home, port


def settings():
    return OpsSettings.from_env()


def refused(code, **kwargs):
    with pytest.raises(serve.ServeRefused) as caught:
        serve.plan(settings(), **kwargs)
    assert caught.value.code == code, caught.value
    return caught.value


def test_refusals_before_anything_starts(installation, monkeypatch):
    home, _ = installation
    refused("setup_profile_required", home=home, detected=UNRETAINED)
    refused("runtime_unqualified", profile="lexical", home=home, detected=UNRETAINED)
    refused("platform_unqualified_lexical_only", profile="semantic", allow_unqualified=True, home=home,
            detected=UNRETAINED)
    refused("sqlite_too_old", profile="lexical", allow_unqualified=True, home=home,
            detected={**UNRETAINED, "sqlite_ok": False, "sqlite_version": "3.45.1"})
    refused("python_not_cpython", profile="lexical", allow_unqualified=True, home=home,
            detected={**UNRETAINED, "implementation": "pypy"})
    refused("token_missing", profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)
    assert not (home / "token").exists()                      # serve never creates the token
    (home / "token").write_text("x" * 43 + "\n")
    os.chmod(home / "token", 0o644)
    refused("token_unsafe", profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)
    # 4.3.0, W4: Windows is no refusal of its own any more (serve runs a foreground child there, D11): the same
    # checks decide, here the unsafe token.
    monkeypatch.setattr(serve.sys, "platform", "win32")
    refused("token_unsafe", profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)


def test_unqualified_plan_is_the_installation_environment(installation, monkeypatch):
    home, port = installation
    create_token(home / "token")
    monkeypatch.setenv("MEMORY_V4_HOST", "0.0.0.0")             # inherited MEMORY_V4_* never reach the server
    monkeypatch.setenv("MEMORY_V4_WRITE_MODE", "read_only")
    result = serve.plan(settings(), profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)
    assert result["argv"][1:] == ["-m", "memory_os_v4.server", "--transport", "http", "--host", "127.0.0.1",
                                  "--port", str(port), "--warm"]
    env = result["env"]
    assert env["MEMORY_V4_PLATFORM_UNQUALIFIED"] == "1" and env["MEMORY_V4_RETRIEVAL_PROFILE"] == "lexical"
    assert env["MEMORY_V4_DIR"] == str(home / "store") and env["MEMORY_V4_TOKEN_FILE"] == str(home / "token")
    assert "MEMORY_V4_HOST" not in env and "MEMORY_V4_WRITE_MODE" not in env
    assert "MEMORY_V4_CL100K_PATH" not in env                    # the embedded table needs no variable
    assert result["notices"] and "unqualified platform" in result["notices"][0]
    assert read_token(home / "token") not in json.dumps(result)  # the token value is never in the plan


def test_serve_hands_the_log_variables_to_the_server_as_a_declared_exception(installation, monkeypatch):
    """4.4.0 (I9, arbitrage R5): MEMORY_V4_LOG_LEVEL/FILE/MAX_BYTES/BACKUPS reach the server as they are, and
    ``server_env`` shows them, only when present; every other inherited MEMORY_V4_* is still dropped."""
    home, _ = installation
    create_token(home / "token")
    values = {"MEMORY_V4_LOG_LEVEL": "INFO", "MEMORY_V4_LOG_FILE": "-", "MEMORY_V4_LOG_MAX_BYTES": "65536",
              "MEMORY_V4_LOG_BACKUPS": "2", "MEMORY_V4_LOG_FORMAT": "json",
              "MEMORY_V4_METRICS": "1", "MEMORY_V4_OTLP_ENDPOINT": "http://127.0.0.1:4318"}     # 4.5.0 (Lot 4)
    for key in values:
        monkeypatch.delenv(key, raising=False)
    plain = serve.plan(settings(), profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)
    assert not [key for key in (*plain["env"], *plain["server_env"]) if key in values]
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("MEMORY_V4_HOST", "0.0.0.0")
    result = serve.plan(settings(), profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)
    assert {key: result["env"][key] for key in values} == values == {key: result["server_env"][key] for key in values}
    assert "MEMORY_V4_HOST" not in result["env"]
    assert {key: value for key, value in result["env"].items() if key not in values} == plain["env"]


def test_retained_cell_plan_needs_a_qualified_build_and_runtime(installation, monkeypatch):
    home, _ = installation
    create_token(home / "token")
    from memory_os_v4 import readiness
    from memory_os_v4.ops import cell, qualified_runtime
    retained = {**UNRETAINED, "cell_id": "macos-arm64-py311", "retained": True, "label": "macos-arm64-py311",
                "refusal": None}
    monkeypatch.setattr(cell, "acceptance", lambda detected, profile: {"ok": True, "code": None, "message": None})
    monkeypatch.setattr(qualified_runtime, "inspect_current", lambda **kw: {"ok": True, "mismatches": {}})
    monkeypatch.setattr(readiness, "build_identity", lambda: {"identity_source": "env", "commit": "a" * 40})
    refused("build_unqualified", profile="lexical", home=home, detected=retained)
    monkeypatch.setattr(readiness, "build_identity",
                        lambda: {"identity_source": "embedded_descriptor", "commit": "a" * 40, "source_dirty": False})
    result = serve.plan(settings(), profile="lexical", home=home, detected=retained)
    assert not result["unqualified"] and "MEMORY_V4_PLATFORM_UNQUALIFIED" not in result["env"]
    assert result["notices"] == []
    monkeypatch.setattr(qualified_runtime, "inspect_current", lambda **kw: {"ok": False, "mismatches": {"numpy": 1}})
    refused("runtime_unqualified", profile="lexical", home=home, detected=retained)


def test_dry_run_prints_the_command_and_starts_nothing(installation, capsys, monkeypatch):
    home, port = installation
    create_token(home / "token")
    from memory_os_v4.ops import cell, cli
    monkeypatch.setattr(cell, "detect", lambda: UNRETAINED)
    assert cli.main(["serve", "--profile", "lexical", "--allow-unqualified-platform", "--dry-run"]) == 0
    captured = capsys.readouterr()
    printed = json.loads(captured.out)
    assert printed["unqualified"] and printed["argv"][-3:] == ["--port", str(port), "--warm"]
    assert "WARNING: unqualified platform" in captured.err
    assert not (home / "store").exists()                        # nothing started, nothing written
    assert cli.main(["serve", "--profile", "lexical", "--dry-run"]) == 2
    assert json.loads(capsys.readouterr().err)["code"] == "runtime_unqualified"


LAUNCHER = """
import sys
from memory_os_v4 import readiness
readiness.build_identity = lambda: {"identity_source": "embedded_descriptor", "commit": "a" * 40, "source_dirty": False}
from memory_os_v4.ops import cell, cli
cell.detect = lambda: {"cell_id": None, "retained": False, "label": "debian-12-x86_64-py311",
                       "refusal": "debian-12-x86_64-py311 is not one of the retained cells",
                       "sqlite_ok": True, "sqlite_version": "3.53.4", "implementation": "cpython"}
from memory_os_v4.ops import serve
real_plan = serve.plan
def plan(*args, **kwargs):
    # source checkout only: the declarative build identity an installed wheel carries in its descriptor
    result = real_plan(*args, **kwargs)
    result["env"]["MEMORY_V4_BUILD_COMMIT"] = "a" * 40
    return result
serve.plan = plan
sys.exit(cli.main(["serve", "--profile", "lexical", "--allow-unqualified-platform"]))
"""


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals and execve; Windows: test_service_windows_430.py (W4)")
@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGINT])
def test_serve_runs_in_the_foreground_and_stops_cleanly_on_a_signal(installation, stop):
    """The process is replaced by the server: same PID, loopback only, clean stop, exit code 0, lease released."""
    home, port = installation
    create_token(home / "token")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    log = (home / "serve.log").open("wb")
    process = subprocess.Popen([sys.executable, "-c", LAUNCHER], env=env, stdout=log, stderr=log)
    log.close()
    try:
        deadline = time.monotonic() + 60
        while True:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/ready",
                                             headers={"Authorization": "Bearer " + read_token(home / "token")})
            try:
                with urllib.request.urlopen(request, timeout=1) as response:
                    ready = json.load(response)
                    break
            except Exception:
                pass
            assert process.poll() is None, (home / "serve.log").read_text()[-3000:]
            assert time.monotonic() < deadline, (home / "serve.log").read_text()[-3000:]
            time.sleep(0.1)
        assert ready.get("capabilities", {}).get("platform", {}).get("cell") == "unqualified", ready
        process.send_signal(stop)
        assert process.wait(timeout=30) == 0, (home / "serve.log").read_text()[-3000:]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    assert "WARNING: unqualified platform" in (home / "serve.log").read_text()
    store = home / "store"
    assert (store / "store.sqlite3").is_file()
    # a clean close: the last SQLite connection checkpointed and removed its side files (a kill leaves them)
    assert not (store / "store.sqlite3-wal").exists() and not (store / "store.sqlite3-shm").exists()
    from memory_os_v4.writer_lock import WriterLock
    lease = WriterLock(home / "store")                          # the writer lease was released at exit
    lease.close()


# ---- D8: 0.0.0.0 only inside a container, behind the explicit opt-in; Host/Origin unchanged

def test_wildcard_listen_needs_both_a_container_and_the_opt_in():
    from memory_os_v4.http_security import local_security_settings
    inside = lambda path: path == "/.dockerenv"
    outside = lambda path: False
    for environ, exists in (({}, inside), ({"MEMORY_V4_CONTAINER_LISTEN_ALL": "1"}, outside),
                            ({"MEMORY_V4_CONTAINER_LISTEN_ALL": "true"}, inside)):
        with pytest.raises(ValueError, match="loopback"):
            local_security_settings("0.0.0.0", 8765, environ=environ, exists=exists)
    settings_ = local_security_settings("0.0.0.0", 8765, environ={"MEMORY_V4_CONTAINER_LISTEN_ALL": "1"},
                                        exists=lambda path: path == "/run/.containerenv")
    assert settings_.allowed_hosts == ["127.0.0.1:8765", "localhost:8765", "[::1]:8765"]   # Host/Origin unchanged
    assert all(origin.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:"))
               for origin in settings_.allowed_origins)
    with pytest.raises(ValueError):
        local_security_settings("192.168.1.5", 8765, environ={"MEMORY_V4_CONTAINER_LISTEN_ALL": "1"}, exists=inside)


def test_serve_container_listen_is_refused_outside_a_container(installation):
    home, _ = installation
    create_token(home / "token")
    refused("container_listen_outside_container", profile="lexical", allow_unqualified=True, home=home,
            detected=UNRETAINED, container_listen_all=True, container=False)


def test_serve_container_listen_inside_a_container(installation):
    home, port = installation
    create_token(home / "token")
    result = serve.plan(settings(), profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED,
                        container_listen_all=True, container=True)
    assert result["argv"][result["argv"].index("--host") + 1] == "0.0.0.0"
    assert result["env"]["MEMORY_V4_CONTAINER_LISTEN_ALL"] == "1"
    assert result["env"]["MEMORY_V4_URL"] == f"http://127.0.0.1:{port}/mcp/"           # clients keep loopback
    assert any(f"127.0.0.1:{port}:{port}" in notice for notice in result["notices"])
    plain = serve.plan(settings(), profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)
    assert "MEMORY_V4_CONTAINER_LISTEN_ALL" not in plain["env"] and "0.0.0.0" not in plain["argv"]



def test_unqualified_platform_never_waives_the_build(installation, monkeypatch):
    """Codex Lot 3 r1 item 4: --allow-unqualified-platform waives the platform cell only."""
    home, _ = installation
    create_token(home / "token")
    from memory_os_v4 import readiness
    monkeypatch.setattr(readiness, "build_identity", lambda: {"identity_source": "env", "commit": "a" * 40})
    refused("build_unqualified", profile="lexical", allow_unqualified=True, home=home, detected=UNRETAINED)


def test_serve_uses_the_installation_store_not_the_legacy_default(installation, monkeypatch):
    """Codex Lot 3 r1 item 3: a new quickstart install lives in ~/.local/share/memory-os/store; serve follows the
    recorded service definition when there is one, quickstart's new-install rule otherwise."""
    home, _ = installation
    monkeypatch.delenv("MEMORY_V4_DIR")
    resolved = serve.installation_settings(settings(), home)
    assert resolved.store_dir == home / ".local/share/memory-os/store"
    monkeypatch.setenv("MEMORY_V4_DIR", str(home / "explicit-store"))
    assert serve.installation_settings(settings(), home).store_dir == home / "explicit-store"
    from memory_os_v4.ops import service as managers

    class Recorded:
        def definition_path(self, label, home_):
            return home_ / "definition"

        def read_environment(self, path):
            return {"MEMORY_V4_DIR": str(home / "recorded-store"), "MEMORY_V4_TOKEN_FILE": str(home / "rec.token"),
                    "MEMORY_V4_URL": "http://127.0.0.1:41234/mcp/", "MEMORY_V4_OPS_DIR": str(home / "rec-ops")}
    (home / "definition").write_text("unit")
    monkeypatch.setattr(managers, "host_manager", lambda: Recorded())
    resolved = serve.installation_settings(settings(), home)
    assert resolved.store_dir == home / "recorded-store" and resolved.token_file == home / "rec.token"
    assert resolved.url == "http://127.0.0.1:41234/mcp/" and resolved.ops_dir == home / "rec-ops"


def test_stop_signals_are_handled_before_the_engine_opens(monkeypatch):
    """Codex Lot 3 r1 item 5: a SIGTERM during startup (engine opening, warm-up) also ends cleanly."""
    from memory_os_v4 import server
    order = []
    monkeypatch.setattr(server, "_exit_cleanly_on_stop_signals", lambda: order.append("signals"))

    def build(host, port):
        order.append("app")
        raise RuntimeError("stop here")
    monkeypatch.setattr(server, "_build_http_app", build)
    with pytest.raises(RuntimeError, match="stop here"):
        server._run_http("127.0.0.1", 9, warm=True)
    assert order == ["signals", "app"]
