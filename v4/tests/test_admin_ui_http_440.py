"""4.4.0, Lot 3 (chantier 2; D7, D8, D9, D24; arbitrages A12, A16, A20/B8): ``memory-os-admin ui`` as REAL processes.

Upstream: a REAL shared HTTP server of this tree (``python -m memory_os_v4.server --transport http``, lexical profile,
SQLite with the work state), never a fake that would re-implement the ``l3-v2`` preflight. Downstream: a REAL admin
process (``python -m memory_os_v4.ops.cli ui --no-open``), spoken to as a browser would, over the loopback with exact
headers (``http.client``). Every child gets a throwaway environment (``ui_client_440.child_env``: an EPHEMERAL port,
never 8765, asserted; throwaway token, store, ops directory, relay journal directory, HOME).

What is proved end to end: the one-time link is printed on standard output only and spent once; the session (cookie
and tab key) reaches the service through the relay's durable path; app reads and compare-and-set mutations work and
are journaled under ``admin-ui`` (a stale revision included: a final answer, never "blocked"); the mutation provenance
is the admin's; ``secret_guard`` refuses in the service, nothing sent; what the allow-list refuses never reaches the
service; the dashboard resource is the server's, byte for byte, though served locally; the bearer token appears in no answer, output or file of the admin; refusals happen
before any listener or file exists; the listener is on 127.0.0.1 only; ``/bye`` ends the process with 0.

A new lexical module (A12), portable: pipes are read by threads, no OS-specific assertion outside the native tests
(``test_posix_*``, removed on Windows at the end of the module, never skipped).
"""
from __future__ import annotations

import http.client
import json
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

import ui_client_440 as ui
from memory_os_v4 import __version__, mcp_app
from memory_os_v4.ops.auth import create_token, read_token

WINDOWS = os.name == "nt"
ADMIN = (sys.executable, "-B", "-m", "memory_os_v4.ops.cli", "ui")
URL_LINE = re.compile(r"http://127\.0\.0\.1:([0-9]{1,5})/s/([A-Za-z0-9_-]{43})")
REUSE_LINE = "refused another use of the one-time link. If it was not you, stop now (Ctrl+C)."
REVISION_ZERO = "0" * 64
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"        # synthetic credential-like form (secret_guard)
VERSION_MISMATCH = ("import sys, memory_os_v4; memory_os_v4.__version__ = '0.0.0-e2e'; "
                    "from memory_os_v4.ops.cli import main; sys.exit(main(['ui', '--no-open']))")


# ------------------------------------------------------------------------------------------- the real service
@pytest.fixture(scope="module")
def service(tmp_path_factory):
    base = tmp_path_factory.mktemp("admin-ui-service")
    env = ui.child_env(base, MEMORY_V4_WORK_STATE="1", MEMORY_V4_PROJECT="*")
    port = int(env["MEMORY_V4_URL"].rsplit(":", 1)[1].split("/", 1)[0])
    assert port != ui.PRODUCTION_PORT
    errors = base / "server.stderr"
    with open(errors, "wb") as stream:
        process = subprocess.Popen([sys.executable, "-B", "-m", "memory_os_v4.server", "--transport", "http",
                                    "--host", "127.0.0.1", "--port", str(port)], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=stream)
    token = read_token(base / "token")
    try:
        deadline = time.monotonic() + 120
        while True:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/health",
                                             headers={"Authorization": "Bearer " + token})
            try:
                with urllib.request.urlopen(request, timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:  # noqa: BLE001 - not listening yet
                pass
            assert process.poll() is None, errors.read_text(encoding="utf-8", errors="replace")[-3000:]
            assert time.monotonic() < deadline, errors.read_text(encoding="utf-8", errors="replace")[-3000:]
            time.sleep(0.1)
        yield SimpleNamespace(env=env, token=token, base=base, port=port, url=env["MEMORY_V4_URL"])
    finally:
        process.terminate()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def direct(service, name, arguments):
    """One tool call straight to the service (with its token): seeding and checking, never through the admin."""
    status, answer = ui.http_rpc(service.url, service.token, ui.call(1, name, arguments))
    assert status == 200 and "result" in answer, answer
    result = answer["result"]
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def admin_env(service, base: Path, **extra) -> dict:
    """The admin's throwaway environment: the service's URL and token, its own HOME, ops and relay journal dirs."""
    home = base / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = dict(service.env)
    env.update({"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "AppData" / "Roaming"),
                "LOCALAPPDATA": str(home / "AppData" / "Local"), "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_STATE_HOME": str(home / ".local" / "state"), "XDG_CACHE_HOME": str(home / ".cache"),
                "XDG_DATA_HOME": str(home / ".local" / "share"), "MEMORY_V4_OPS_DIR": str(base / "ops"),
                "MEMORY_V4_RELAY_JOURNAL_DIR": str(base / "relay"), "MEMORY_V4_DIR": str(base / "unused-store")})
    env.pop("BROWSER", None)
    env.update({key: str(value) for key, value in extra.items()})
    ui.assert_not_production(env)
    return env


class Admin:
    """A real ``memory-os-admin ui`` child; standard output and error drained by threads (portable)."""

    def __init__(self, env: dict, *args, command=None):
        ui.assert_not_production(env)
        self.process = subprocess.Popen(list(command or (*ADMIN, *args)), env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lines, self.out, self.err = queue.Queue(), [], []
        self.readers = [threading.Thread(target=self._read_out, daemon=True),
                        threading.Thread(target=lambda: self.err.extend(iter(lambda: self.process.stderr.read(4096),
                                                                                b"")), daemon=True)]
        for reader in self.readers:
            reader.start()

    def _read_out(self):
        for raw in iter(self.process.stdout.readline, b""):
            text = raw.decode("utf-8", errors="replace")
            self.out.append(text)
            self.lines.put(text)

    @property
    def stdout(self) -> str:
        return "".join(self.out)

    @property
    def stderr(self) -> str:
        return b"".join(self.err).decode("utf-8", errors="replace")

    def link(self, timeout=90):
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.1, deadline - time.monotonic()))
            except queue.Empty:
                raise AssertionError(f"no link: {self.stdout[-2000:]} {self.stderr[-2000:]}") from None
            found = URL_LINE.fullmatch(line.strip())
            if found:
                return int(found.group(1)), found.group(2)
            assert not line.startswith("{"), self.stdout + self.stderr[-2000:]

    def wait_for(self, text, timeout=30):
        deadline = time.monotonic() + timeout
        while text not in self.stdout:
            assert time.monotonic() < deadline, self.stdout + self.stderr[-2000:]
            time.sleep(0.05)

    def wait(self, timeout=60) -> int:
        code = self.process.wait(timeout=timeout)
        for reader in self.readers:
            reader.join(timeout=30)
        return code

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for reader in self.readers:
            reader.join(timeout=30)


@dataclass
class Reply:
    status: int
    headers: list
    body: bytes

    def json(self):
        return json.loads(self.body)

    def header(self, name):
        return [value for key, value in self.headers if key.lower() == name]


class Browser:
    """What the page does, with exact headers; every reply is kept (secrecy checks)."""

    def __init__(self, port: int):
        self.port, self.origin = port, f"http://127.0.0.1:{port}"
        self.cookie = self.key = None
        self.replies = []
        self.ident = 0

    def request(self, method, path, *, body=None, headers=(), host=None) -> Reply:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", host or f"127.0.0.1:{self.port}")
            for name, value in headers:
                connection.putheader(name, value)
            data = None
            if body is not None:
                data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                connection.putheader("Content-Length", str(len(data)))
            connection.endheaders(data)
            response = connection.getresponse()
            reply = Reply(response.status, response.getheaders(), response.read())
        finally:
            connection.close()
        names = [key.lower() for key, _ in reply.headers]
        assert not [name for name in names if name.startswith("access-control-")] and "server" not in names
        assert "date" not in names and reply.header("cache-control") == ["no-store"]
        self.replies.append(reply)
        return reply

    def post(self, path, body, *, origin=True, session=True, headers=(), host=None) -> Reply:
        extra = [("Content-Type", "application/json")] + ([("Origin", self.origin)] if origin else [])
        if session and self.cookie:
            extra += [("Cookie", self.cookie), ("X-MOS-UI-Key", self.key)]
        return self.request("POST", path, body=body, headers=extra + list(headers), host=host)

    def exchange(self, nonce) -> Reply:
        reply = self.post(f"/s/{nonce}", {}, session=False)
        if reply.status == 200:
            self.cookie = reply.header("set-cookie")[0].split(";", 1)[0]
            self.key = reply.json()["key"]
        return reply

    def rpc(self, method, params) -> dict:
        self.ident += 1
        reply = self.post("/rpc", {"jsonrpc": "2.0", "id": self.ident, "method": method, "params": params})
        assert reply.status == 200, (reply.status, reply.body[:300])
        answer = reply.json()
        assert answer["id"] == self.ident, answer
        return answer

    def call(self, name, arguments) -> dict:
        return self.rpc("tools/call", {"name": name, "arguments": arguments})


def payload(answer) -> dict:
    result = answer["result"]
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def journal(base: Path) -> dict:
    """{request_id: [states]} of the admin's relay journal (one ``admin-ui-*.jsonl`` file)."""
    files = sorted((base / "relay").glob("*.jsonl"))
    assert [path.name.startswith("admin-ui-") for path in files] == [True], files
    states = {}
    for line in files[0].read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        states.setdefault(row["request_id"], []).append((row["operation"], row["state"]))
    return states


def files_under(root: Path) -> dict:
    return {str(path): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def assert_released(port: int) -> None:
    """Nothing listens on the admin's port any more (a connection is refused). Not a re-bind: a connection left in
    TIME_WAIT may legitimately delay a new bind of that port (Linux, and Windows after ``SO_EXCLUSIVEADDRUSE``)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(10)
        with pytest.raises(ConnectionRefusedError):
            probe.connect(("127.0.0.1", port))


# ------------------------------------------------------------------------------------------------- the tests
def test_a_real_session_reads_and_journals_compare_and_set_mutations_under_admin_ui(service, tmp_path):
    project = "admin-e2e-session"
    direct(service, "memory_add_facts", {"project": project, "facts": [
        {"text": "The admin end-to-end fact is kept.", "item_id": "e2e-kept"},
        {"text": "The admin end-to-end fact is forgotten.", "item_id": "e2e-gone"}]})
    task = direct(service, "memory_task_create", {"project": project, "title": "Admin end-to-end task",
                                                  "request_id": "seed-admin-e2e"})
    admin = Admin(admin_env(service, tmp_path), "--no-open", "--project", project)
    try:
        port, nonce = admin.link()
        assert port != ui.PRODUCTION_PORT and port != service.port
        admin.wait_for("Ctrl+C stops the dashboard.")
        assert admin.stdout.splitlines() == [
            f"memory-os-admin ui: service memory-os-v4 {__version__} at {service.url} (dashboard verified, sha256 "
            f"{mcp_app.UI_FILES['dashboard.html'][:12]})",
            "Open this one-time link in ONE browser within 120 s; it is spent at first use, never share it:",
            f"http://127.0.0.1:{port}/s/{nonce}",
            "Not opened automatically (--no-open): paste the link into ONE browser.",
            "Ctrl+C stops the dashboard."], admin.stdout
        browser = Browser(port)
        page = browser.request("GET", f"/s/{nonce}")                         # static: spends nothing
        assert (page.status, page.body) == (200, mcp_app.ui_bytes("admin_host.html")) and not page.header("set-cookie")
        assert page.header("x-frame-options") == ["DENY"] and "frame-ancestors 'none'" in \
            page.header("content-security-policy")[0]
        frame = browser.request("GET", "/app/dashboard.html", headers=[("Sec-Fetch-Site", "same-origin")])
        assert (frame.status, frame.body) == (200, mcp_app.ui_bytes("dashboard.html"))
        assert frame.header("content-security-policy")[0].endswith("frame-ancestors 'self'; sandbox allow-scripts")
        exchanged = browser.exchange(nonce)
        assert exchanged.status == 200 and exchanged.json()["open_arguments"] == {"project": project}
        assert re.fullmatch(rf"mos_ui_{port}=[A-Za-z0-9_-]{{43}}; HttpOnly; Path=/; SameSite=Strict",
                            exchanged.header("set-cookie")[0])
        admin.wait_for("browser session opened (link spent; idle limit 30 min).")

        bootstrap = payload(browser.call("memory_open_dashboard", {"project": project}))
        assert (bootstrap["schema"], bootstrap["project"], bootstrap["store"]) == (
            "memory_os.dashboard/1", project, {"backend": "sqlite_s1", "work_state": True})
        assert bootstrap["actions"] == ["fact.forget", "task.transition"]
        read = browser.rpc("resources/read", {"uri": mcp_app.DASHBOARD_URI})["result"]
        status, upstream = ui.http_rpc(service.url, service.token,
                                       ui.request(1, "resources/read", {"uri": mcp_app.DASHBOARD_URI}))
        assert status == 200 and read == upstream["result"]                  # served locally, identical
        items = {item["id"]: item for item in payload(browser.call("memory_list_items", {"project": project}))["items"]}
        assert set(items) == {"e2e-kept", "e2e-gone"}

        stale = {"project": project, "item_id": "e2e-gone", "expected_revision": REVISION_ZERO,
                 "request_id": "ui-e2e-stale", "reason": "dashboard: forget"}
        conflict = payload(browser.call("memory_forget", stale))
        assert (conflict["ok"], conflict["code"], conflict["forgotten"]) == (False, "revision_conflict", [])
        assert conflict["current_revision"] == items["e2e-gone"]["revision"]
        forgot = payload(browser.call("memory_forget", {**stale, "expected_revision": items["e2e-gone"]["revision"],
                                                        "request_id": "ui-e2e-forget"}))
        assert forgot["forgotten"] == ["e2e-gone"]
        [listed] = payload(browser.call("memory_task_list", {"project": project}))["tasks"]
        assert listed["task_id"] == task["task_id"]
        updated = payload(browser.call("memory_task_update", {
            "project": project, "task_id": listed["task_id"], "expected_etag": listed["etag"],
            "request_id": "ui-e2e-block", "reason": "dashboard: open -> blocked",
            "patch": {"status": "blocked", "blocked_reason": "waiting for review", "next_action": "review"}}))
        assert updated["ok"] is True and updated["status"] == "blocked"
        guarded = browser.call("memory_task_update", {
            "project": project, "task_id": listed["task_id"], "expected_etag": updated["etag"],
            "request_id": "ui-e2e-secret", "reason": "dashboard: " + GH, "patch": {"next_action": "review again"}})
        refusal = payload(guarded)                                    # secret_guard, in the service: never sent
        assert (refusal["code"], refusal["attempt_outcome"], refusal["mutation_sent"]) == (
            "secret_detected", "not_sent", False), refusal
        assert GH not in json.dumps(guarded)

        refusals = (("memory_task_update", {"project": project, "task_id": listed["task_id"],
                                            "expected_etag": updated["etag"], "request_id": "ui-e2e-title",
                                            "reason": "r", "patch": {"title": "Edited"}}, "patch_key_refused"),
                    ("memory_forget", {"project": project, "query": "kept", "confirm": True, "reason": "r",
                                       "request_id": "ui-e2e-query"}, "query_refused"),
                    ("memory_forget", {"project": project, "item_id": "e2e-kept", "reason": "r",
                                       "request_id": "ui-e2e-blind"}, "expected_revision_required"),
                    ("memory_add_facts", {"project": project, "request_id": "ui-e2e-add",
                                          "facts": [{"text": "Injected."}]}, "tool_not_allowed"),
                    ("memory_request_status", {}, "tool_not_allowed"))
        for name, arguments, code in refusals:
            assert browser.call(name, arguments)["error"]["data"] == {"code": code}, name
        assert browser.rpc("tools/list", {})["error"]["code"] == -32601
        bye = browser.post("/bye", {})
        assert (bye.status, bye.json()) == (200, {"ok": True})
        assert bye.header("set-cookie") == [f"mos_ui_{port}=; Max-Age=0; HttpOnly; Path=/; SameSite=Strict"]
        assert admin.wait(30) == 0
        assert admin.stdout.splitlines()[-1] == "stopped (closed_by_browser)."
        assert_released(port)
    finally:
        admin.kill()

    # The service: the changes happened once, attributed to the admin; what was refused never arrived.
    remaining = {item["id"] for item in direct(service, "memory_list_items", {"project": project})["items"]}
    assert remaining == {"e2e-kept"}
    current = direct(service, "memory_task_get", {"project": project, "task_id": task["task_id"]})
    assert (current["status"], current["etag"], current["next_action"]) == ("blocked", updated["etag"], "review")
    events = direct(service, "memory_timeline", {"project": project, "view": "changes"})["events"]
    by_admin = [(event["operation"], event["changed_by"]) for event in events
                if event["changed_by"].get("client_id") == "memory-os-admin-ui"]
    assert [operation for operation, _ in by_admin] == ["memory_forget", "memory_task_update"], events
    assert all(changed["client_version"] == __version__ for _, changed in by_admin)
    assert journal(tmp_path) == {                                     # one journal; a stale revision is final too
        request_id: [(operation, state) for state in ("prepared", "sending", "completed")]
        for request_id, operation in (("ui-e2e-stale", "memory_forget"), ("ui-e2e-forget", "memory_forget"),
                                      ("ui-e2e-block", "memory_task_update"))}

    # Secrets: the bearer token nowhere on the admin's side; the link only once, on standard output.
    token, cookie, key = service.token.encode(), browser.cookie.split("=", 1)[1].encode(), browser.key.encode()
    outputs = {"stdout": admin.stdout.encode(), "stderr": admin.stderr.encode(),
               **{f"reply {index}": repr(reply.headers).encode() + reply.body
                  for index, reply in enumerate(browser.replies)}, **files_under(tmp_path)}
    assert [name for name, data in outputs.items() if token in data] == []
    assert [name for name, data in outputs.items() if GH.encode() in data] == []
    assert [name for name, data in outputs.items() if nonce.encode() in data] == ["stdout"]
    assert admin.stdout.count(nonce) == 1
    assert [name for name, data in outputs.items() if (cookie in data or key in data)
            and not name.startswith("reply ")] == []


def test_the_link_is_single_use_and_the_guards_hold_over_real_http(service, tmp_path):
    admin = Admin(admin_env(service, tmp_path), "--no-open")
    try:
        port, nonce = admin.link()
        browser = Browser(port)
        before = [browser.post(f"/s/{nonce}", {}, host=f"localhost:{port}"),
                  browser.post(f"/s/{nonce}", {}, host=f"127.0.0.1:{port + 1}"),
                  browser.post(f"/s/{nonce}", {}, origin=False),
                  browser.post(f"/s/{nonce}", {}, origin=False, headers=[("Origin", "http://evil.example")]),
                  browser.post(f"/s/{nonce}", {}, headers=[("Sec-Fetch-Site", "cross-site")]),
                  browser.request("POST", f"/s/{nonce}", body={}, headers=[("Origin", browser.origin),
                                                                           ("Content-Type", "text/plain")]),
                  browser.request("OPTIONS", "/rpc", headers=[("Origin", browser.origin),
                                                              ("Access-Control-Request-Method", "POST")])]
        assert [reply.status for reply in before] == [421, 421, 403, 403, 403, 415, 405]
        assert browser.exchange(nonce).status == 200                          # nothing above spent the link
        for _ in range(2):
            again = browser.post(f"/s/{nonce}", {}, session=False)
            assert (again.status, again.json()) == (410, {"error": "link_spent"})
        admin.wait_for(REUSE_LINE)
        message = {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": mcp_app.DASHBOARD_URI}}
        unauthenticated = [browser.post("/rpc", message, session=False),
                           browser.post("/rpc", message, session=False, headers=[("Cookie", browser.cookie)]),
                           browser.post("/rpc", message, session=False, headers=[("X-MOS-UI-Key", browser.key)])]
        assert [reply.status for reply in unauthenticated] == [401, 401, 401]
        assert browser.post("/rpc", message).json()["result"]["contents"][0]["uri"] == mcp_app.DASHBOARD_URI
        assert browser.post("/bye", {}).status == 200
        assert admin.wait(30) == 0
        assert_released(port)
    finally:
        admin.kill()
    assert admin.stdout.count(REUSE_LINE) == 1 and admin.stdout.count(nonce) == 1
    assert nonce not in admin.stderr and admin.stdout.splitlines()[-1] == "stopped (closed_by_browser)."
    assert not (tmp_path / "relay").exists()                                  # reads only: no journal was opened


@pytest.mark.parametrize("case", ["token_missing", "authentication_rejected", "upstream_unavailable",
                                  "upstream_version_mismatch"])
def test_refusals_before_bind(service, tmp_path, case):
    extra, command = {}, None
    if case == "token_missing":
        extra["MEMORY_V4_TOKEN_FILE"] = tmp_path / "absent.token"
    elif case == "authentication_rejected":
        create_token(tmp_path / "other.token")
        extra["MEMORY_V4_TOKEN_FILE"] = tmp_path / "other.token"
    elif case == "upstream_unavailable":
        extra["MEMORY_V4_URL"] = f"http://127.0.0.1:{ui.free_port()}/mcp/"
    else:
        command = (sys.executable, "-B", "-c", VERSION_MISMATCH)
    env = admin_env(service, tmp_path, **extra)
    admin = Admin(env, "--no-open", command=command)
    try:
        code = admin.wait(90)
    finally:
        admin.kill()
    printed = json.loads(admin.stdout)
    assert code == 1 and printed["ok"] is False and printed["code"] == case, admin.stdout + admin.stderr[-2000:]
    assert set(printed) == {"ok", "code", "error"} and "/s/" not in admin.stdout
    assert service.token not in admin.stdout + admin.stderr
    assert not (tmp_path / "ops").exists() and not (tmp_path / "relay").exists()
    assert [path for path in (tmp_path / "home").rglob("*")] == []           # nothing written, nothing bound


def test_the_listener_is_loopback_only_whatever_the_environment(service, tmp_path):
    env = admin_env(service, tmp_path, MEMORY_V4_HOST="0.0.0.0", HOST="0.0.0.0", BROWSER="should-never-run")
    admin = Admin(env, "--project", "loopback-only")          # no --no-open: BROWSER set, so nothing is opened
    try:
        port, _ = admin.link()
        admin.wait_for("Ctrl+C stops the dashboard.")
        assert "Not opened automatically (BROWSER is set" in admin.stdout
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            pass
        # Another loopback address (no network involved): reachable on 127.0.0.2 only if the listener were not bound
        # to 127.0.0.1 alone (Linux and Windows route all of 127/8 to the loopback; macOS has no 127.0.0.2 at all).
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(2)
            with pytest.raises(OSError):
                probe.connect(("127.0.0.2", port))
    finally:
        admin.kill()


def test_posix_a_stop_signal_ends_the_dashboard_cleanly(service, tmp_path):
    for signum in (signal.SIGINT, signal.SIGTERM):
        admin = Admin(admin_env(service, tmp_path / signum.name), "--no-open")
        try:
            port, _ = admin.link()
            admin.wait_for("Ctrl+C stops the dashboard.")
            admin.process.send_signal(signum)
            assert admin.wait(30) == 0, admin.stdout + admin.stderr[-2000:]
        finally:
            admin.kill()
        assert admin.stdout.splitlines()[-1] == "stopped (signal).", admin.stdout
        assert "Traceback" not in admin.stderr and "KeyboardInterrupt" not in admin.stderr
        assert_released(port)


def test_posix_a_token_file_readable_by_others_is_refused_before_bind(service, tmp_path):
    token = tmp_path / "shared.token"
    token.write_text(service.token + "\n", encoding="ascii")
    os.chmod(token, 0o644)
    admin = Admin(admin_env(service, tmp_path, MEMORY_V4_TOKEN_FILE=token), "--no-open")
    try:
        code = admin.wait(90)
    finally:
        admin.kill()
    assert code == 1 and json.loads(admin.stdout)["code"] == "token_invalid", admin.stdout
    assert "/s/" not in admin.stdout and service.token not in admin.stdout + admin.stderr


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
