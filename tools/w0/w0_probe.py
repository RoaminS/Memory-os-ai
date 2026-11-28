"""4.2.0, Lot 2, W0 (contract §3, questions Q1-Q5, decisions D19 and D21): EXPLORATORY measurements on a Windows
runner. No value of gate: nothing here passes or fails a release, every probe records what it observed (value, error
TYPE, duration) and the job always uploads the JSON. The D10 stop follows: the figures go to Romain before any W1.

    python -I -B tools/w0/w0_probe.py --output <file.json> [--probe NAME ...]

Never port 8765, never a secret (the scheduled-task probe creates no account and stores no password), nothing
written outside a fresh temporary directory, every child process bounded by a timeout. On a non-Windows host each
probe answers ``{"status": "not_windows"}`` (the local tests check the report shape only).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = os.name == "nt"
FORBIDDEN_PORT = 8765
KEY_BYTES = bytes([0x0A, 0x1A, 0x0D, 0x00]) * 8           # 32 bytes: LF, Ctrl-Z (EOF in text mode), CR, NUL
RELEASE_URL = "https://github.com/RoaminS/Memory-os-ai/releases/download/v4.1.3/SHA256SUMS"
CHILD_TIMEOUT = 30


def error_of(exc: BaseException) -> dict:
    """The exception type and errno/winerror, never a message (it may hold a path or a value)."""
    return {"error_type": f"{type(exc).__module__}.{type(exc).__qualname__}",
            "errno": getattr(exc, "errno", None), "winerror": getattr(exc, "winerror", None)}


def run(argv, *, timeout=CHILD_TIMEOUT, **kwargs) -> dict:
    started = time.monotonic()
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, **kwargs)
        return {"rc": done.returncode, "stdout": done.stdout[-2000:], "stderr": done.stderr[-2000:],
                "seconds": round(time.monotonic() - started, 3)}
    except subprocess.TimeoutExpired:
        return {"rc": None, "timeout": True, "seconds": round(time.monotonic() - started, 3)}
    except OSError as exc:
        return {"rc": None, **error_of(exc), "seconds": round(time.monotonic() - started, 3)}


def free_port() -> int:
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port != FORBIDDEN_PORT:
            return port


# ---------------------------------------------------------------- Q1: SQLite of the uv CPython
def probe_sqlite(work: Path) -> dict:
    import sqlite3
    db = work / "wal.sqlite3"
    connection = sqlite3.connect(db)
    try:
        mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        options = [row[0] for row in connection.execute("PRAGMA compile_options")]
    finally:
        connection.close()
    return {"python": sys.version, "executable_is_venv": sys.prefix != sys.base_prefix,
            "sqlite_version": sqlite3.sqlite_version, "journal_mode": mode,
            "below_3_51_3": tuple(int(p) for p in sqlite3.sqlite_version.split(".")) < (3, 51, 3),
            "compile_options": options}


# ---------------------------------------------------------------- Q2: O_BINARY
def probe_o_binary(work: Path) -> dict:
    out = {}
    for label, extra in (("without_o_binary", 0), ("with_o_binary", getattr(os, "O_BINARY", 0))):
        path = work / f"key-{label}.bin"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | extra, 0o600)
        try:
            os.write(fd, KEY_BYTES)
        finally:
            os.close(fd)
        on_disk = path.read_bytes()
        fd = os.open(path, os.O_RDONLY | extra)
        try:
            read_back = os.read(fd, 1024)
        finally:
            os.close(fd)
        out[label] = {"written": len(KEY_BYTES), "on_disk": len(on_disk), "identical_on_disk": on_disk == KEY_BYTES,
                      "read_back": len(read_back), "identical_read_back": read_back == KEY_BYTES}
    # The product's own secret-file path, unchanged since 4.1.3 (expected to fail on Windows: O_NOFOLLOW, getuid).
    sys.path.insert(0, str(ROOT / "v4/src"))
    try:
        from memory_os_v4.ops import auth
        target = work / "product" / "backup.key"
        auth.write_secret_file(target, KEY_BYTES)
        out["product_write_read"] = {"identical": auth.read_secret_file(target, max_bytes=32, exact=32) == KEY_BYTES}
    except Exception as exc:  # noqa: BLE001 - exploratory: the failure itself is the measurement
        out["product_write_read"] = error_of(exc)
    finally:
        sys.path.pop(0)
    return out


# ---------------------------------------------------------------- deletion and replacement of an open file
def probe_open_file_deletion(work: Path) -> dict:
    out = {}
    for action in ("remove", "replace_onto", "rename_away"):
        path = work / f"open-{action}.txt"
        path.write_bytes(b"held")
        other = work / f"other-{action}.txt"
        other.write_bytes(b"new")
        with open(path, "rb"):
            started = time.monotonic()
            try:
                if action == "remove":
                    os.remove(path)
                elif action == "replace_onto":
                    os.replace(other, path)
                else:
                    os.rename(path, work / f"moved-{action}.txt")
                out[action] = {"ok": True}
            except OSError as exc:
                out[action] = {"ok": False, **error_of(exc)}
            out[action]["seconds"] = round(time.monotonic() - started, 4)
    return out


# ---------------------------------------------------------------- Q3: CONIN$ with nobody at the console
CONIN_CHILD = ("import json, sys, time\nstarted = time.monotonic()\n"
               "try:\n f = open('CONIN$', 'r')\n opened = True\n"
               "except OSError as exc:\n opened = False; err = type(exc).__name__\n"
               "out = {'opened': opened, 'seconds': round(time.monotonic() - started, 3)}\n"
               "if not opened:\n out['error_type'] = err\n"
               "print(json.dumps(out))\n")


def probe_conin(work: Path) -> dict:
    flags = {"default": 0}
    for name in ("CREATE_NO_WINDOW", "DETACHED_PROCESS", "CREATE_NEW_CONSOLE"):
        if hasattr(subprocess, name):
            flags[name] = getattr(subprocess, name)
    out = {}
    for label, value in flags.items():
        result = run([sys.executable, "-I", "-B", "-c", CONIN_CHILD], timeout=15, stdin=subprocess.DEVNULL,
                     creationflags=value)
        out[label] = result
    return out


# ---------------------------------------------------------------- Q4: uvicorn and SIGBREAK, with a WAL reader
APP = ('import os, sqlite3\nstate = {}\n'
       'async def app(scope, receive, send):\n'
       '    if scope["type"] == "lifespan":\n'
       '        while True:\n'
       '            message = await receive()\n'
       '            if message["type"] == "lifespan.startup":\n'
       '                state["db"] = sqlite3.connect(os.environ["W0_DB"])\n'
       '                state["db"].execute("PRAGMA journal_mode=WAL")\n'
       '                await send({"type": "lifespan.startup.complete"})\n'
       '            elif message["type"] == "lifespan.shutdown":\n'
       '                print("checkpoint", state["db"].execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone(),\n'
       '                      flush=True)\n'
       '                state["db"].close()\n'
       '                await send({"type": "lifespan.shutdown.complete"})\n'
       '                return\n'
       '    else:\n'
       '        await send({"type": "http.response.start", "status": 200, "headers": []})\n'
       '        await send({"type": "http.response.body", "body": b"ok"})\n')
READER = ("import sqlite3, sys, time\nc = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
          "c.execute('BEGIN'); c.execute('SELECT count(*) FROM t').fetchone()\nprint('holding', flush=True)\n"
          "time.sleep(float(sys.argv[2]))\n")


def probe_sigbreak(work: Path) -> dict:
    import signal
    import sqlite3
    try:
        import uvicorn
    except ImportError as exc:
        return {"status": "uvicorn_missing", **error_of(exc)}
    db = work / "service.sqlite3"
    connection = sqlite3.connect(db)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE t (x)")
    connection.execute("INSERT INTO t VALUES (1)")
    connection.commit()
    connection.close()
    (work / "w0app.py").write_text(APP)
    out = {"uvicorn": uvicorn.__version__, "has_sigbreak": hasattr(signal, "SIGBREAK")}
    for label, with_reader in (("alone", False), ("wal_reader_open", True)):
        reader = None
        if with_reader:
            reader = subprocess.Popen([sys.executable, "-I", "-B", "-c", READER, str(db), "40"],
                                      stdout=subprocess.PIPE, text=True)
            reader.stdout.readline()
        port = free_port()
        server = subprocess.Popen([sys.executable, "-B", "-m", "uvicorn", "w0app:app", "--host", "127.0.0.1",
                                   "--port", str(port), "--lifespan", "on", "--log-level", "warning"],
                                  cwd=work, env={**os.environ, "W0_DB": str(db)},
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        ready = False
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not ready:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    ready = True
            except OSError:
                time.sleep(0.2)
        started = time.monotonic()
        try:
            os.kill(server.pid, signal.CTRL_BREAK_EVENT)
            code = server.wait(timeout=CHILD_TIMEOUT)
            out[label] = {"ready": ready, "exit_code": code, "stop_seconds": round(time.monotonic() - started, 3)}
        except subprocess.TimeoutExpired:
            server.kill()
            out[label] = {"ready": ready, "exit_code": None, "timeout": True}
        except (OSError, AttributeError) as exc:
            server.kill()
            out[label] = {"ready": ready, **error_of(exc)}
        out[label]["output_tail"] = (server.stdout.read() or "")[-1500:]
        if reader is not None:
            reader.kill()
            reader.wait(timeout=10)
    return out


# ---------------------------------------------------------------- Q5: scheduled task at logon, current account only
def probe_scheduled_task(work: Path) -> dict:
    """No account is created and no password is used: the task is registered for the CURRENT runner account, its
    elevation recorded, then deleted. A standard (non-admin) account stays to be measured on a real machine."""
    whoami = run(["whoami", "/groups", "/fo", "csv"])
    elevated = "S-1-16-12288" in (whoami.get("stdout") or "")       # High Mandatory Level
    name = f"memory-os-w0-{os.getpid()}"
    action = f'"{sys.executable}" -I -c "pass"'
    created = run(["schtasks", "/Create", "/TN", name, "/SC", "ONLOGON", "/TR", action, "/F"])
    query = run(["schtasks", "/Query", "/TN", name, "/FO", "LIST"])
    deleted = run(["schtasks", "/Delete", "/TN", name, "/F"])
    user_task = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
                     f"$a = New-ScheduledTaskAction -Execute '{sys.executable}' -Argument '-I -c pass'; "
                     f"Register-ScheduledTask -TaskName '{name}-ps' -Trigger $t -Action $a | Out-Null; "
                     f"Unregister-ScheduledTask -TaskName '{name}-ps' -Confirm:$false; 'ok'"], timeout=60)
    return {"elevated_runner": elevated, "schtasks_create": created, "schtasks_query_rc": query.get("rc"),
            "schtasks_delete": deleted, "register_scheduledtask_self": user_task,
            "standard_account": "not measured in CI (no account created, no password handled)"}


# ---------------------------------------------------------------- D19: pywin32 under -I -S
def probe_pywin32(work: Path) -> dict:
    out = {}
    for label, flags in (("isolated", ["-I"]), ("isolated_no_site", ["-I", "-S"])):
        out[label] = run([sys.executable, *flags, "-c",
                          "import win32api, pywintypes, json; print(json.dumps({'ok': True}))"])
    return out


# ---------------------------------------------------------------- D21: curl.exe and irm with TLS 1.2+
def probe_download(work: Path) -> dict:
    curl = shutil.which("curl.exe")
    out = {"curl_exe": curl}
    if curl:
        out["curl_version"] = run([curl, "--version"])
        target = work / "curl-SHA256SUMS"
        out["curl_strict"] = run([curl, "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                                  "-o", str(target), RELEASE_URL], timeout=60)
        out["curl_bytes"] = target.stat().st_size if target.is_file() else None
        out["curl_refuses_http"] = run([curl, "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                                        "-o", os.devnull, RELEASE_URL.replace("https://", "http://")], timeout=60)
    for shell in ("powershell", "pwsh"):
        if not shutil.which(shell):
            out[shell] = {"present": False}
            continue
        script = ("$ProgressPreference = 'SilentlyContinue'; "
                  "$before = [Net.ServicePointManager]::SecurityProtocol.ToString(); "
                  "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor "
                  "[Net.SecurityProtocolType]::Tls13; "
                  f"$r = Invoke-WebRequest -UseBasicParsing -Uri '{RELEASE_URL}' -MaximumRedirection 5; "
                  "$len = $r.RawContentLength; $declared = $r.Headers['Content-Length']; "
                  "Write-Output (ConvertTo-Json @{before=$before; status=$r.StatusCode; length=$len; "
                  "declared=\"$declared\"; edition=$PSVersionTable.PSEdition; version=$PSVersionTable.PSVersion.ToString()})")
        out[shell] = run([shell, "-NoProfile", "-NonInteractive", "-Command", script], timeout=90)
    return out


PROBES = {"sqlite": probe_sqlite, "o_binary": probe_o_binary, "open_file_deletion": probe_open_file_deletion,
          "conin": probe_conin, "sigbreak": probe_sigbreak, "scheduled_task": probe_scheduled_task,
          "pywin32": probe_pywin32, "download": probe_download}
PORTABLE = {"sqlite", "o_binary", "open_file_deletion"}     # meaningful on any host; the others need Windows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--probe", action="append", choices=sorted(PROBES))
    args = parser.parse_args(argv)
    report = {"format": "memory-os-w0-probe-v1", "gate_value": None, "windows": WINDOWS,
              "platform": platform.platform(), "machine": platform.machine(), "python": sys.version, "probes": {}}
    for name in args.probe or PROBES:
        if not WINDOWS and name not in PORTABLE:
            report["probes"][name] = {"status": "not_windows"}
            continue
        work = Path(tempfile.mkdtemp(prefix=f"w0-{name}-"))
        started = time.monotonic()
        try:
            report["probes"][name] = {"status": "measured", **PROBES[name](work)}
        except Exception as exc:  # noqa: BLE001 - exploratory: the failure is recorded, the next probe runs
            report["probes"][name] = {"status": "probe_failed", **error_of(exc)}
        report["probes"][name]["probe_seconds"] = round(time.monotonic() - started, 3)
        shutil.rmtree(work, ignore_errors=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({name: probe.get("status") for name, probe in report["probes"].items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
