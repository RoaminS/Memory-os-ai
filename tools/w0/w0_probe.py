"""4.2.0, Lot 2, W0 (contract §3, questions Q1-Q5, decisions D19 and D21): EXPLORATORY measurements on a Windows
runner. No value of gate: nothing here passes or fails a release. Every probe records what it observed (values, error
TYPES, exit codes, durations) and the job always uploads the JSON. The D10 stop follows: the figures go to Romain
before any W1.

    python -I -B tools/w0/w0_probe.py --output <file.json> [--probe NAME ...]

Rules:
- Never the production port, never a secret.
- The scheduled-task probe creates no account and handles no password. It registers one task for the CURRENT runner
  account (a system write, declared), deletes it and checks the deletion.
- Every other write goes to a fresh temporary directory; every child process is bounded by a timeout and reaped in
  a ``finally``.
- Child outputs are decoded explicitly (UTF-8 for Python and PowerShell, which are forced to UTF-8; the OEM code page
  for the Windows tools).

On a non-Windows host the Windows-only probes answer ``{"status": "not_windows"}``. The local tests check the report
shape, the parsers and the local HTTPS fixture.
"""
from __future__ import annotations

import argparse
import contextlib
import http.server
import importlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = os.name == "nt"
FORBIDDEN_PORT = 8765
KEY_BYTES = bytes([0x0A, 0x1A, 0x0D, 0x00]) * 8                       # 32 bytes: LF, Ctrl-Z, CR, NUL
ARCHIVE_BYTES = bytes(range(256)) * 256                                # 64 KiB, every byte value, many 0x0A/0x1A
RELEASE_URL = "https://github.com/RoaminS/Memory-os-ai/releases/download/v4.1.3/SHA256SUMS"
CHILD_TIMEOUT = 30
OEM = "oem" if WINDOWS else "utf-8"


def error_of(exc: BaseException) -> dict:
    """The exception type, errno/winerror and, for a missing module, its NAME; never a message."""
    out = {"error_type": f"{type(exc).__module__}.{type(exc).__qualname__}",
           "errno": getattr(exc, "errno", None), "winerror": getattr(exc, "winerror", None)}
    if isinstance(exc, ModuleNotFoundError):
        out["missing_module"] = exc.name
    return out


def _text(data, limit=3000):
    if data is None:
        return ""
    return (data if isinstance(data, str) else data.decode("utf-8", "replace"))[-limit:]


def run(argv, *, timeout=CHILD_TIMEOUT, encoding="utf-8", **kwargs) -> dict:
    """A bounded child: exit code, decoded tails of stdout/stderr (kept on a timeout too), duration."""
    started = time.monotonic()
    try:
        done = subprocess.run(argv, capture_output=True, timeout=timeout, **kwargs)
        return {"rc": done.returncode, "stdout": done.stdout.decode(encoding, "replace")[-3000:],
                "stderr": done.stderr.decode(encoding, "replace")[-3000:],
                "seconds": round(time.monotonic() - started, 3)}
    except subprocess.TimeoutExpired as exc:
        return {"rc": None, "timeout": True, "stdout": _text(exc.stdout), "stderr": _text(exc.stderr),
                "seconds": round(time.monotonic() - started, 3)}
    except OSError as exc:
        return {"rc": None, **error_of(exc), "seconds": round(time.monotonic() - started, 3)}


def json_lines(text: str) -> list:
    """Every JSON object printed one per line (children print markers before a step that may hang)."""
    found = []
    for line in (text or "").splitlines():
        with contextlib.suppress(ValueError):
            value = json.loads(line)
            if isinstance(value, dict):
                found.append(value)
    return found


def free_port() -> int:
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port != FORBIDDEN_PORT:
            return port


def wait_for(predicate, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return predicate()


def reap(*processes) -> None:
    for process in processes:
        if process is not None and process.poll() is None:
            process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)


# ---------------------------------------------------------------- Q1: SQLite of the uv CPython
def probe_sqlite(work: Path) -> dict:
    import sqlite3
    connection = sqlite3.connect(work / "wal.sqlite3")
    try:
        mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        options = [row[0] for row in connection.execute("PRAGMA compile_options")]
    finally:
        connection.close()
    return {"python": sys.version, "executable_is_venv": sys.prefix != sys.base_prefix,
            "sqlite_version": sqlite3.sqlite_version, "journal_mode": mode,
            "below_3_51_3": tuple(int(p) for p in sqlite3.sqlite_version.split(".")) < (3, 51, 3),
            "compile_options": options}


# ---------------------------------------------------------------- Q2: O_BINARY, raw and through the product
def _raw_roundtrip(path: Path, data: bytes, extra: int) -> dict:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | extra, 0o600)
    try:
        written = os.write(fd, data)
    finally:
        os.close(fd)
    on_disk = path.read_bytes()
    fd = os.open(path, os.O_RDONLY | extra)
    try:
        chunks = []
        while chunk := os.read(fd, 1 << 16):
            chunks.append(chunk)
    finally:
        os.close(fd)
    read_back = b"".join(chunks)
    return {"written": written, "on_disk": len(on_disk), "identical_on_disk": on_disk == data,
            "read_back": len(read_back), "identical_read_back": read_back == data}


def _stage(out: dict, name: str, action):
    """Run one stage of the product path; its result or error is recorded under ``name``; None on failure."""
    try:
        value = action()
        out[name] = {"ok": True, **(value if isinstance(value, dict) else {})}
        return value if value is not None else True
    except Exception as exc:  # noqa: BLE001 - exploratory: the failure itself is the measurement
        out[name] = {"ok": False, **error_of(exc)}
        return None


def _ops_modules(out: dict):
    """The product's ops modules. First the real package (all lexical dependencies are installed in the W0
    environment). If its import fails, ``auth`` and ``backup`` are loaded from their files under a synthetic package
    (``storecheck`` stubbed: it imports the engine), so that the write paths are still reached."""
    sys.path.insert(0, str(ROOT / "v4/src"))
    try:
        package = _stage(out, "import_package", lambda: {
            "module": importlib.import_module("memory_os_v4.ops.backup").__name__})
        if package:
            return importlib.import_module("memory_os_v4.ops.auth"), importlib.import_module("memory_os_v4.ops.backup")
        ops = types.ModuleType("w0ops")
        ops.__path__ = [str(ROOT / "v4/src/memory_os_v4/ops")]
        stub = types.ModuleType("w0ops.storecheck")
        stub.StoreCheckError, stub.check_dir, stub.check_files = Exception, (lambda *a, **k: None), (lambda *a, **k: None)
        sys.modules.update({"w0ops": ops, "w0ops.storecheck": stub})
        auth, backup = importlib.import_module("w0ops.auth"), importlib.import_module("w0ops.backup")
        out["import_synthetic"] = {"ok": True}
        return auth, backup
    except Exception as exc:  # noqa: BLE001 - exploratory
        out["import_synthetic"] = {"ok": False, **error_of(exc)}
        return None, None
    finally:
        sys.path.remove(str(ROOT / "v4/src"))


def probe_o_binary(work: Path) -> dict:
    out = {}
    for label, extra in (("without_o_binary", 0), ("with_o_binary", getattr(os, "O_BINARY", 0))):
        out[f"key_{label}"] = _raw_roundtrip(work / f"key-{label}.bin", KEY_BYTES, extra)
        out[f"archive_{label}"] = _raw_roundtrip(work / f"archive-{label}.bin", ARCHIVE_BYTES, extra)
    product = out["product"] = {}
    auth, backup = _ops_modules(product)
    if auth is not None:
        key = work / "product" / "backup.key"
        _stage(product, "secret_write", lambda: auth.write_secret_file(key, KEY_BYTES))
        if key.exists():
            product["secret_on_disk_identical"] = key.read_bytes() == KEY_BYTES
        _stage(product, "secret_read", lambda: {
            "identical": auth.read_secret_file(key, max_bytes=32, exact=32) == KEY_BYTES})
    if backup is not None:
        dest = work / "product" / "archives"
        final = _stage(product, "archive_publish", lambda: {"name": backup._publish(dest, "w0.mosb", ARCHIVE_BYTES).name})
        published = dest / "w0.mosb"
        if final and published.exists():
            product["archive_on_disk_identical"] = published.read_bytes() == ARCHIVE_BYTES
        product["archive_leftovers"] = sorted(p.name for p in dest.iterdir()) if dest.is_dir() else None
    return out


# ---------------------------------------------------------------- deletion and replacement of an open file
def probe_open_file_deletion(work: Path) -> dict:
    out = {}
    for action in ("remove", "replace_onto", "rename_away"):
        path, other = work / f"open-{action}.txt", work / f"other-{action}.txt"
        path.write_bytes(b"held")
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
CONIN_CHILD = ("import json, time\nstarted = time.monotonic()\n"
               "try:\n f = open('CONIN$', 'r')\n"
               "except OSError as exc:\n print(json.dumps({'opened': False, 'error_type': type(exc).__name__}), flush=True)\n"
               " raise SystemExit(0)\n"
               "print(json.dumps({'opened': True, 'open_seconds': round(time.monotonic() - started, 3)}), flush=True)\n"
               "try:\n line = f.readline()\n"
               " print(json.dumps({'read': True, 'chars': len(line), 'read_seconds': round(time.monotonic() - started, 3)}), flush=True)\n"
               "except OSError as exc:\n print(json.dumps({'read': False, 'error_type': type(exc).__name__}), flush=True)\n")


def conin_outcome(result: dict) -> dict:
    """What the child reached: opened or not, then a read that returned, failed, or HUNG (killed at the timeout)."""
    markers = json_lines(result.get("stdout"))
    opened = next((m for m in markers if "opened" in m), None)
    read = next((m for m in markers if "read" in m), None)
    if opened is None:
        verdict = "no_marker"
    elif not opened["opened"]:
        verdict = "open_refused"
    elif read is None:
        verdict = "read_hung_until_timeout" if result.get("timeout") else "read_no_marker"
    else:
        verdict = "read_returned" if read["read"] else "read_refused"
    return {"verdict": verdict, "markers": markers, "rc": result.get("rc"), "timeout": bool(result.get("timeout")),
            "seconds": result.get("seconds")}


def probe_conin(work: Path) -> dict:
    flags = {"default": 0}
    for name in ("CREATE_NO_WINDOW", "DETACHED_PROCESS", "CREATE_NEW_CONSOLE"):
        if hasattr(subprocess, name):
            flags[name] = getattr(subprocess, name)
    return {label: conin_outcome(run([sys.executable, "-I", "-B", "-c", CONIN_CHILD], timeout=10,
                                     stdin=subprocess.DEVNULL, creationflags=value))
            for label, value in flags.items()}


# ---------------------------------------------------------------- Q4: uvicorn and CTRL_BREAK, WAL reader held
APP = '''import json, os, sqlite3
state = {}
def mark(name, value):
    with open(os.path.join(os.environ["W0_DIR"], name), "w") as fh:
        json.dump(value, fh)
async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                db = state["db"] = sqlite3.connect(os.environ["W0_DB"])
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA wal_autocheckpoint=0")
                db.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(2000)])
                db.commit()
                mark("app-started", {"rows": db.execute("SELECT count(*) FROM t").fetchone()[0]})
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                checkpoint = state["db"].execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                state["db"].close()
                mark("app-shutdown", {"checkpoint": list(checkpoint)})
                await send({"type": "lifespan.shutdown.complete"})
                return
    else:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
'''
READER = '''import os, sqlite3, sys, time
d = sys.argv[1]
c = sqlite3.connect(os.path.join(d, "service.sqlite3"), isolation_level=None)
c.execute("BEGIN")
c.execute("SELECT count(*) FROM t").fetchone()
open(os.path.join(d, "reader-holding"), "w").close()
deadline = time.monotonic() + 180
while not os.path.exists(os.path.join(d, "release-reader")) and time.monotonic() < deadline:
    time.sleep(0.1)
c.execute("COMMIT")
c.close()
'''
CONTROL = '''import os, signal, sys, time
d = sys.argv[1]
def handler(signum, frame):
    open(os.path.join(d, "control-received"), "w").close()
    raise SystemExit(7)
signal.signal(signal.SIGBREAK, handler)
open(os.path.join(d, "control-ready"), "w").close()
time.sleep(20)
'''
LAUNCHER = '''import json, os, signal, socket, subprocess, sys, time
d, ports = sys.argv[1], [int(p) for p in sys.argv[2].split(",")]
group = subprocess.CREATE_NEW_PROCESS_GROUP
out, children = {"console_window": None}, []
def exists(name): return os.path.exists(os.path.join(d, name))
def wait(test, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if test(): return True
        time.sleep(0.1)
    return test()
def sizes():
    return {n: os.path.getsize(os.path.join(d, n)) if exists(n) else None
            for n in ("service.sqlite3-wal", "service.sqlite3-shm")}
def stop(process, label):
    started = time.monotonic()
    os.kill(process.pid, signal.CTRL_BREAK_EVENT)
    try:
        code = process.wait(timeout=30)
        return {"exit_code": code, "stop_seconds": round(time.monotonic() - started, 3)}
    except subprocess.TimeoutExpired:
        process.kill(); process.wait(timeout=10)
        return {"exit_code": None, "timeout": True}
try:
    import ctypes
    out["console_window"] = bool(ctypes.windll.kernel32.GetConsoleWindow())
    control = subprocess.Popen([sys.executable, "-I", "-B", "-c", sys.argv[3], d], creationflags=group)
    children.append(control)
    if wait(lambda: exists("control-ready"), 15):
        out["control"] = {**stop(control, "control"), "handler_ran": exists("control-received")}
    else:
        out["control"] = {"status": "not_ready"}
    reader = None
    for scenario, port in zip(("alone", "wal_reader_open"), ports):
        for name in ("app-started", "app-shutdown", "reader-holding", "release-reader"):
            if exists(name): os.remove(os.path.join(d, name))
        log = open(os.path.join(d, f"uvicorn-{scenario}.log"), "w")
        server = subprocess.Popen([sys.executable, "-B", "-m", "uvicorn", "w0app:app", "--host", "127.0.0.1",
                                   "--port", str(port), "--lifespan", "on", "--log-level", "info"],
                                  cwd=d, stdout=log, stderr=subprocess.STDOUT, creationflags=group)
        children.append(server)
        def listening():
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5): return True
            except OSError: return False
        ready = wait(lambda: exists("app-started") and listening(), 30)
        result = {"ready": ready}
        if ready and scenario == "wal_reader_open":
            reader = subprocess.Popen([sys.executable, "-I", "-B", "-c", sys.argv[4], d])
            children.append(reader)
            result["reader_holding"] = wait(lambda: exists("reader-holding"), 15)
        if not ready:
            result["status"] = "server_not_ready"
            server.kill(); server.wait(timeout=10)
        else:
            result["before_stop"] = sizes()
            result.update(stop(server, scenario))
            result["lifespan_shutdown_ran"] = exists("app-shutdown")
            if exists("app-shutdown"):
                result["shutdown"] = json.load(open(os.path.join(d, "app-shutdown")))
            result["after_stop"] = sizes()
            if reader is not None:
                open(os.path.join(d, "release-reader"), "w").close()
                try:
                    result["reader_exit"] = reader.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    result["reader_exit"] = None
                result["after_reader_release"] = sizes()
        log.close()
        result["log_tail"] = open(os.path.join(d, f"uvicorn-{scenario}.log"), encoding="utf-8", errors="replace").read()[-1500:]
        out[scenario] = result
except Exception as exc:
    out["launcher_error"] = type(exc).__name__
finally:
    for child in children:
        if child.poll() is None:
            child.kill()
            try: child.wait(timeout=10)
            except subprocess.TimeoutExpired: pass
    with open(os.path.join(d, "launcher-result.json"), "w") as fh:
        json.dump(out, fh)
'''


def probe_sigbreak(work: Path) -> dict:
    """CTRL_BREAK reaches only the processes of a group that SHARE the sender's console: a launcher gets a console
    of its own (CREATE_NEW_CONSOLE), starts each target in a new group under that console and sends the event.
    A control child with its own SIGBREAK handler proves the delivery before uvicorn is judged."""
    import sqlite3
    try:
        import uvicorn
    except ImportError as exc:
        return {"status": "uvicorn_missing", **error_of(exc)}
    connection = sqlite3.connect(work / "service.sqlite3")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE t (x)")
    connection.commit()
    connection.close()
    (work / "w0app.py").write_text(APP, encoding="utf-8")
    ports = f"{free_port()},{free_port()}"
    env = {**os.environ, "W0_DIR": str(work), "W0_DB": str(work / "service.sqlite3")}
    launcher = subprocess.Popen([sys.executable, "-I", "-B", "-c", LAUNCHER, str(work), ports, CONTROL, READER],
                                cwd=work, env=env, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    try:
        launcher.wait(timeout=180)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        reap(launcher)
    result_file = work / "launcher-result.json"
    out = json.loads(result_file.read_text()) if result_file.is_file() else {"status": "no_launcher_result"}
    return {"uvicorn": uvicorn.__version__, "launcher_timeout": timed_out, "launcher_rc": launcher.returncode, **out}


# ---------------------------------------------------------------- Q5: logon scheduled task, current account only
def probe_scheduled_task(work: Path) -> dict:
    """System write, declared: ONE task for the CURRENT runner account, deleted, deletion verified. No account is
    created and no password is used: a standard (non-admin) account is not measured in CI."""
    whoami = run(["whoami", "/groups", "/fo", "csv"], encoding=OEM)
    name = f"memory-os-w0-{os.getpid()}"
    action = f'"{sys.executable}" -I -c "pass"'
    out = {"elevated_runner": "S-1-16-12288" in (whoami.get("stdout") or ""),
           "standard_account": "not measured in CI (no account created, no password handled)"}
    try:
        out["schtasks_create"] = run(["schtasks", "/Create", "/TN", name, "/SC", "ONLOGON", "/TR", action, "/F"],
                                     encoding=OEM)
        out["schtasks_query_rc"] = run(["schtasks", "/Query", "/TN", name], encoding=OEM).get("rc")
    finally:
        out["schtasks_delete"] = run(["schtasks", "/Delete", "/TN", name, "/F"], encoding=OEM)
        out["schtasks_gone"] = run(["schtasks", "/Query", "/TN", name], encoding=OEM).get("rc") not in (0, None)
    script = (PS_PRELUDE + "$created = $false; try { "
              "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
              f"$a = New-ScheduledTaskAction -Execute '{sys.executable}' -Argument '-I -c pass'; "
              f"Register-ScheduledTask -TaskName '{name}-ps' -Trigger $t -Action $a | Out-Null; $created = $true; "
              "Write-Output (ConvertTo-Json -Compress @{registered=$true}); $code = 0 "
              "} catch { Write-Output (ConvertTo-Json -Compress @{registered=$false; "
              "error=$_.Exception.GetType().FullName}); $code = 3 } finally { if ($created) { "
              f"Unregister-ScheduledTask -TaskName '{name}-ps' -Confirm:$false }} }}; "
              f"$gone = $null -eq (Get-ScheduledTask -TaskName '{name}-ps' -ErrorAction SilentlyContinue); "
              "Write-Output (ConvertTo-Json -Compress @{gone=$gone}); exit $code")
    result = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=90)
    out["register_scheduledtask_self"] = {**result, "markers": json_lines(result.get("stdout"))}
    return out


# ---------------------------------------------------------------- D19: pywin32 under -I -S, and P4
PYWIN32_EXPLICIT = r'''import json, os, sys, sysconfig
site = sysconfig.get_paths()["purelib"]
for sub in ("", "win32", os.path.join("win32", "lib"), "Pythonwin"):
    sys.path.append(os.path.join(site, sub))
os.add_dll_directory(os.path.join(site, "pywin32_system32"))
import pywintypes, win32api, win32file
print(json.dumps({"ok": True, "win32api": win32api.__file__.startswith(site), "site_on_path_by_site": False}))
'''
P4_CHILD = r'''import importlib.metadata as md, json, sys
sys.path.insert(0, sys.argv[1])
from memory_os_v4.ops import qualified_runtime as q
installed = {d.metadata["Name"]: d.version for d in md.distributions()}
out = {"count": len(installed), "names": sorted(installed), "pywin32": installed.get("pywin32"),
       "colorama": installed.get("colorama"), "checks": {}}
for cell in (None, *sorted({c for _, c in q.CELL_LOCKS})):
    try:
        r = q.check_no_extra_packages(installed, profile="lexical", extras=("ops", "brief"), cell_id=cell,
                                      allowed_extra=("memory-os-ai", "pip", "setuptools"))
        out["checks"][str(cell)] = {"ok": r.get("ok"), "unexpected": sorted(r.get("unexpected") or [])}
    except Exception as exc:
        out["checks"][str(cell)] = {"error_type": type(exc).__name__}
print(json.dumps(out))
'''


def probe_pywin32(work: Path) -> dict:
    witness = "import json, win32api, pywintypes; print(json.dumps({'ok': True}))"
    p4 = run([sys.executable, "-I", "-B", "-c", P4_CHILD, str(ROOT / "v4/src")], timeout=60)
    return {"isolated_site_on": run([sys.executable, "-I", "-c", witness]),
            "isolated_no_site_witness": run([sys.executable, "-I", "-S", "-c", witness]),
            "isolated_no_site_explicit_paths": run([sys.executable, "-I", "-S", "-c", PYWIN32_EXPLICIT]),
            "p4_closure": {**p4, "facts": (json_lines(p4.get("stdout")) or [None])[-1]}}


# ---------------------------------------------------------------- D21: curl.exe and PowerShell, against a local HTTPS
PS_PRELUDE = ("$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; "
              "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); ")
SCRIPT_LINES = (["Set-Content -LiteralPath (Join-Path $env:W0_MARK 'started') -Value 1"]
                + [f"$w0pad{i} = {i}" for i in range(400)]
                + ["Set-Content -LiteralPath (Join-Path $env:W0_MARK 'completed') -Value 1"])
FULL_SCRIPT = ("\r\n".join(SCRIPT_LINES) + "\r\n").encode("utf-8")
TRUNCATED_AT = FULL_SCRIPT.index(b"\r\n", len(FULL_SCRIPT) // 2) + 2      # ends on a complete line: still valid


def self_signed(work: Path) -> tuple[Path, Path]:
    """A throwaway certificate for 127.0.0.1 (cryptography, installed with the ``ops`` extra)."""
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(hours=2))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = work / "w0-cert.pem", work / "w0-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_path, key_path


class Fixture:
    """Local HTTPS (TLS 1.2 minimum) and HTTP servers: ``/full.ps1``, ``/truncated.ps1`` (declares the full length,
    sends a prefix ending on a complete line, then closes), ``/redirect-http`` (302 to the HTTP server). Every
    request is logged with its path and, on HTTPS, the negotiated TLS version."""

    def __init__(self, work: Path):
        self.log, self.plain_hits = [], 0
        fixture = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                tls = self.connection.version() if isinstance(self.connection, ssl.SSLSocket) else None
                fixture.log.append({"path": self.path, "tls": tls, "server": self.server.label})
                if self.server.label == "http":
                    fixture.plain_hits += 1
                if self.path == "/full.ps1":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(FULL_SCRIPT)))
                    self.end_headers()
                    self.wfile.write(FULL_SCRIPT)
                elif self.path == "/truncated.ps1":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(FULL_SCRIPT)))
                    self.end_headers()
                    self.wfile.write(FULL_SCRIPT[:TRUNCATED_AT])
                    self.wfile.flush()
                    self.close_connection = True
                    with contextlib.suppress(OSError):
                        self.connection.shutdown(socket.SHUT_RDWR)
                elif self.path == "/redirect-http":
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{fixture.http.server_address[1]}/full.ps1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.send_error(404)

        self.cert, key = self_signed(work)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.cert, key)
        self.https = http.server.ThreadingHTTPServer(("127.0.0.1", free_port()), Handler)
        self.https.socket = context.wrap_socket(self.https.socket, server_side=True)
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", free_port()), Handler)
        self.https.label, self.http.label = "https", "http"
        self.threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (self.https, self.http)]

    def url(self, path, scheme="https"):
        server = self.https if scheme == "https" else self.http
        return f"{scheme}://127.0.0.1:{server.server_address[1]}{path}"

    def __enter__(self):
        for thread in self.threads:
            thread.start()
        return self

    def __exit__(self, *exc):
        for server in (self.https, self.http):
            server.shutdown()
            server.server_close()


def _marks(mark: Path) -> dict:
    return {name: (mark / name).exists() for name in ("started", "completed")}


def _fresh_mark(work: Path, label: str) -> Path:
    mark = work / f"mark-{label}"
    mark.mkdir()
    return mark


def probe_download(work: Path) -> dict:
    out = {}
    with Fixture(work) as fx:
        curl = shutil.which("curl.exe") or (None if WINDOWS else shutil.which("curl"))
        out["curl_exe"] = curl
        if curl:
            strict = [curl, "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https"]
            out["curl_version"] = run([curl, "--version"]).get("stdout", "")[:400]
            out["curl_public_release"] = run([*strict, "-o", str(work / "public"), RELEASE_URL], timeout=60)
            out["curl_public_bytes"] = (work / "public").stat().st_size if (work / "public").is_file() else None
            for case in ("full", "truncated"):
                target, mark = work / f"curl-{case}.ps1", _fresh_mark(work, f"curl-{case}")
                fetched = run([*strict, "--cacert", str(fx.cert), "-o", str(target), fx.url(f"/{case}.ps1")])
                executed = None
                if fetched.get("rc") == 0:                          # the fail-closed rule: run only on rc 0
                    executed = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                    "-File", str(target)], env={**os.environ, "W0_MARK": str(mark)}) if WINDOWS else None
                out[f"curl_{case}"] = {"fetch": fetched, "bytes_written": target.stat().st_size if target.is_file()
                                       else None, "executed": executed is not None, "marks": _marks(mark)}
            before = fx.plain_hits
            out["curl_redirect_https_to_http"] = {**run([*strict, "--cacert", str(fx.cert), "-o", os.devnull,
                                                         fx.url("/redirect-http")]),
                                                  "plain_hits": fx.plain_hits - before}
            out["curl_plain_http"] = run([*strict, "-o", os.devnull, fx.url("/full.ps1", "http")])
        for shell in ("powershell", "pwsh"):
            if not WINDOWS or not shutil.which(shell):
                out[shell] = {"present": False}
                continue
            seven = shell == "pwsh"
            trust = ("-SkipCertificateCheck -SslProtocol Tls12,Tls13" if seven else "")
            setup = ("" if seven else
                     "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor "
                     "[Net.SecurityProtocolType]::Tls13; "
                     "[Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }; ")
            results = {}
            for case, path in (("irm_iex_full", "/full.ps1"), ("irm_iex_truncated", "/truncated.ps1"),
                               ("irm_redirect_https_to_http", "/redirect-http")):
                mark, before = _fresh_mark(work, f"{shell}-{case}"), fx.plain_hits
                script = (PS_PRELUDE + setup + "try { "
                          f"$body = Invoke-RestMethod -UseBasicParsing -Uri '{fx.url(path)}' -MaximumRedirection 5 {trust}; "
                          "Write-Output (ConvertTo-Json -Compress @{fetched=$true; chars=\"$body\".Length}); "
                          "Invoke-Expression \"$body\"; Write-Output (ConvertTo-Json -Compress @{executed=$true}); "
                          "exit 0 } catch { Write-Output (ConvertTo-Json -Compress @{error="
                          "$_.Exception.GetType().FullName}); exit 3 }")
                result = run([shell, "-NoProfile", "-NonInteractive", "-Command", script], timeout=90,
                             env={**os.environ, "W0_MARK": str(mark)})
                results[case] = {**result, "markers": json_lines(result.get("stdout")), "marks": _marks(mark),
                                 "plain_hits": fx.plain_hits - before}
            out[shell] = results
        out["server_log"] = fx.log
    out["script_bytes"], out["truncated_at"] = len(FULL_SCRIPT), TRUNCATED_AT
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
    report = {"format": "memory-os-w0-probe-v2", "gate_value": None, "windows": WINDOWS,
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
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")  # after each
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({name: probe.get("status") for name, probe in report["probes"].items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
