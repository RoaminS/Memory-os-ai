"""4.3.0, W7: the console host of the P5-W gate (``windows_cell.py``), standard library only, Windows only.

``windows_cell.py`` starts this script with ``CREATE_NEW_CONSOLE``: a console event (``CTRL_BREAK_EVENT``) can only be
sent to a process group attached to the SAME console as the sender (the method of ``test_service_windows_430.py``).
The host starts ``memory-os-admin serve --profile lexical`` in a group of its own (``CREATE_NEW_PROCESS_GROUP``),
waits for ``/ready`` AUTHENTICATED (the token is read here, from the file the product created, and is only ever put
in the ``Authorization`` header: never printed, never logged, never in an argument), tries the unauthenticated
``/health``, previews ``uninstall`` while the server holds the writer lease, then stops ``serve`` by
``CTRL_BREAK_EVENT`` (never ``terminate()``) and measures its exit code and the time of the stop. The result is ONE
JSON file (``spec["result"]``); this host never decides: ``windows_cell.py`` judges.

    python -I -B windows_console_host.py <spec.json>
"""
import ctypes
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request


def main() -> int:
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    out = {"scenario": spec["scenario"], "console_window": None}
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    out["console_window"] = bool(k32.GetConsoleWindow())
    k32.SetConsoleCtrlHandler(None, False)
    signal.signal(signal.SIGINT, signal.SIG_IGN)      # the event targets the group of serve, never this host
    signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    env, port, d = spec["env"], spec["port"], spec["dir"]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def http(path, authenticated):
        headers = {}
        if authenticated:
            with open(spec["token_file"], encoding="ascii") as handle:
                headers["Authorization"] = "Bearer " + handle.read().strip()
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
        try:
            with opener.open(request, timeout=2) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, {}
        except (OSError, ValueError):
            return None, {}

    def listening():
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            return False

    def cli(*args):
        done = subprocess.run([spec["admin"], *args], env=env, cwd=d, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL)
        try:
            payload = json.loads(done.stdout)
        except ValueError:
            payload = {"unparsed": done.stdout[-1500:]}
        return {"rc": done.returncode, "out": payload, "stderr_tail": done.stderr[-1500:]}

    log = open(os.path.join(d, "serve.log"), "wb")
    serve = subprocess.Popen([spec["admin"], "serve", "--profile", "lexical"], env=env, cwd=d, stdout=log,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    log.close()
    out["serve_pid"] = serve.pid
    try:
        started, payload = time.monotonic(), None
        while time.monotonic() - started < 120 and serve.poll() is None:
            status, body = http("/ready", True)
            if status == 200 and body.get("ready") is True:
                payload = body
                break
            time.sleep(0.25)
        out["ready_seconds"] = round(time.monotonic() - started, 3)
        out["ready"] = payload is not None
        if payload is not None:
            out["ready_payload"] = {key: payload.get(key) for key in ("ready", "pid", "version", "commit")}
            out["ready_profile"] = ((payload.get("capabilities") or {}).get("retrieval_profile") or {}).get("name")
            out["ready_unauthenticated"] = http("/ready", False)[0]
            out["health_unauthenticated"] = http("/health", False)[0]
            out["uninstall_while_serving"] = cli("uninstall")
            began = time.monotonic()
            os.kill(serve.pid, signal.CTRL_BREAK_EVENT)
            try:
                out["exit_code"] = serve.wait(timeout=90)
            except subprocess.TimeoutExpired:
                out["exit_code"] = None
            out["stop_seconds"] = round(time.monotonic() - began, 3)
            out["port_listening_after_stop"] = listening()
    finally:
        if serve.poll() is None:
            out["killed_at_the_end"] = True        # never reached in a passing run (judged by windows_cell.py)
            serve.kill()
            serve.wait(timeout=30)
    with open(spec["result"], "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
