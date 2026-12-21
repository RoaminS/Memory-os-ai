"""4.5.0, Lot 4: the JSON log, ``/metrics`` and the OpenTelemetry export: off by default, behind the token, closed labels,
nothing a caller sends.

The last test is the one that counts: a REAL server process, its log at DEBUG, a secret marker (with a line break and forged
JSON in it) in every place a caller can write, and neither the log, nor standard error, nor the metrics have it."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

import test_logfile_440 as log440
from memory_os_v4 import logfile, server, telemetry
from memory_os_v4.ops import clients
from memory_os_v4.ops.auth import read_token
import test_startup_450 as startup450
from test_startup_450 import lexical, serving

environment = startup450.environment        # the fixture: the throwaway environment of a real server

MARKER = "SECRET-MARKER-" + "telemetry450-" + "c0ffee"
FORGED = MARKER + '\n{"level": "CRITICAL", "message": "forged"}\u2028\r' + MARKER
SAMPLE = re.compile(r'([a-z_]+)(?:\{([^{}]*)\})? ([0-9.e+-]+)')
LABEL = re.compile(r'([a-z]+)="([A-Za-z0-9_.+-]+)"')


def samples(text: str) -> dict:
    """{(name, ((label, value), ...)): number}; every line is a comment or a sample with plain labels."""
    out = {}
    for line in text.splitlines():
        if line.startswith(("# HELP ", "# TYPE ")):
            continue
        name, labels, value = SAMPLE.fullmatch(line).groups()
        pairs = tuple(LABEL.fullmatch(pair).groups() for pair in labels.split(",")) if labels else ()
        assert (name, pairs) not in out, line
        out[name, pairs] = float(value)
    assert text.endswith("\n")
    return out


# =================================================================================== settings
def test_the_settings_are_validated_and_never_repeated():
    assert telemetry.metrics_enabled({}) is False and telemetry.metrics_enabled({telemetry.METRICS_ENV: "1"}) is True
    assert telemetry.otlp_endpoint({}) is None
    for host in ("127.0.0.1", "localhost", "[::1]"):
        assert telemetry.otlp_endpoint({telemetry.OTLP_ENV: f"http://{host}:4318"}) == f"http://{host}:4318/v1/metrics"
    assert logfile.parse_format("json") == "json"
    for check, name, values in (
            (telemetry.metrics_enabled, telemetry.METRICS_ENV, ["", "true", "2", MARKER]),
            (telemetry.otlp_endpoint, telemetry.OTLP_ENV, [
                "", MARKER, "http://collector.example:4318", "https://127.0.0.1:4318", "http://127.0.0.1",
                "http://127.0.0.1:4318@attacker.invalid", "http://127.0.0.1.attacker.invalid:4318", "http://user@127.0.0.1:4318",
                "http://127.0.0.1:0", "http://127.0.0.1:99999", "http://127.0.0.1:4318/x", "http://127.0.0.1:4318?x=1",
                "http://127.0.0.1:4318\n", "http://0.0.0.0:4318", "http://10.0.0.1:4318"]),
            (lambda env: logfile.configure("stdio", environ=env, root=logging.Logger("x")), logfile.FORMAT_ENV,
             ["", "JSON", "xml", MARKER])):
        for value in values:
            with pytest.raises(ValueError) as refused:
                check({name: value})
            assert name in str(refused.value) and MARKER not in str(refused.value), value


def test_the_known_clients_are_those_of_the_configuration_and_every_other_name_is_other():
    assert {client.key for client in clients.CLIENTS} | {"memory-os-admin-ui"} == telemetry.CLIENTS
    assert set(telemetry.CLIENT_ALIASES.values()) <= telemetry.CLIENTS
    for name, expected in (("claude-code", "claude-code"), (" Codex ", "codex"), ("codex-mcp-client", "codex"),
                           (FORGED, "other"), ("claude-code\n", "claude-code"), ("claude-code" + " " * 60, "other"), (7, "other"),
                           (["codex"], "other"), (None, None)):
        assert telemetry.declared_client({"client_id": name}) == expected, name
        assert telemetry.declared_client({"client_provenance": {"client_id": name}}) == expected, name
    for arguments in (None, {}, [], {"client_provenance": "codex"}):
        assert telemetry.declared_client(arguments) is None


# =================================================================================== the JSON record
def test_a_json_record_is_one_line_under_the_rules_of_the_text_log():
    made = logfile.JsonFormatter()
    try:
        raise RuntimeError(FORGED)
    except RuntimeError:
        exc = sys.exc_info()
    line = made.format(log440.record("memory_os_v4.x", logging.ERROR, "kept %s", "a\nb\u2028c", exc_info=exc))
    entry = json.loads(line)
    assert len(line.splitlines()) == 1 and line.isascii() and MARKER not in line
    assert entry["message"] == "kept a\nb\u2028c" and entry["level"] == "ERROR" and entry["exception"][0].startswith("builtins.RuntimeError")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", entry["time"])
    other = log440.record("mcp.server", logging.ERROR, "payload %s", FORGED)
    other.memory_os = {"outcome": FORGED}               # fields that only our own records may give
    entry = json.loads(made.format(other))
    assert entry["message"] == logfile.WITHHELD and set(entry) == {"time", "level", "logger", "pid", "message"}


def test_the_records_of_a_call_carry_the_identifier_of_the_server_and_closed_fields(environment, monkeypatch):
    lexical(monkeypatch)
    lines = []

    class Kept(logging.Handler):
        def emit(self, record):
            lines.append(json.loads(self.format(record)))
    handler = Kept()
    handler.setFormatter(logfile.JsonFormatter())
    logger = logging.getLogger("memory_os_v4")
    logger.addHandler(handler)
    monkeypatch.setattr(logger, "level", logging.INFO)
    monkeypatch.setattr(server, "_log_setup", logfile.LogSetup("http", {"target": None, "reason": "x", "max_bytes": 0, "backups": 0}, root=logger, stderr=sys.stderr,
                                                               format="json"))
    try:
        with serving() as running:
            running.until("ready", status=200)
            lines.clear()
            mine = {"request_id": "chosen-by-the-caller", "client_provenance": {"client_id": "codex-mcp-client"}}
            running.call("memory_block_set", {"name": "n", "text": "t", "project": "p", **mine})
            running.call("memory_block_set", {"name": "n", "project": "p", **mine})         # no text: refused by the validation
            running.call(MARKER, {})
            server.local_call("memory_status", {})                                           # stdio: no HTTP request
    finally:
        logger.removeHandler(handler)
    first, invalid, refused, unknown, direct = lines
    assert first["message"] == "tool call" and first["outcome"] == "ok" and first["duration_ms"] >= 0
    assert (first["tool"], first["client"], first["client_declared"]) == ("memory_block_set", "codex", True)
    assert invalid["level"] == "WARNING" and invalid["request_id"] == refused["request_id"] and refused["outcome"] == "error"
    assert unknown["tool"] == "other" and "client" not in unknown and MARKER not in json.dumps(lines)
    identifiers = {entry["request_id"] for entry in (first, invalid, unknown, direct)}
    assert len(identifiers) == 4 and all(re.fullmatch(r"[0-9a-f]{32}", value) for value in identifiers)
    assert "chosen-by-the-caller" not in json.dumps(lines) and telemetry.current() == {}


def test_a_refusal_of_the_guard_carries_the_identifier_of_its_request(monkeypatch):
    """No tool was called: the identifier can only come from the guard."""
    import asyncio
    from test_http_guard_450 import ask, guard
    lines = []

    class Kept(logging.Handler):
        def emit(self, record):
            lines.append(json.loads(self.format(record)))
    handler = Kept()
    handler.setFormatter(logfile.JsonFormatter())
    logger = logging.getLogger("memory_os_v4.http_security")
    logger.addHandler(handler)
    try:
        for _ in range(2):
            made, _, _ = guard(burst=0, rate_per_s=0.001)
            assert asyncio.run(ask(made))[0] == 429
    finally:
        logger.removeHandler(handler)
    assert len({entry["request_id"] for entry in lines}) == 2 == len(lines) and "tool" not in lines[0]


# =================================================================================== /metrics
def test_the_metrics_do_not_exist_unless_asked_for_and_need_the_token(environment, monkeypatch):
    lexical(monkeypatch)
    monkeypatch.setenv(telemetry.METRICS_ENV, "0")
    with serving() as running:
        assert running.client.get("/metrics").status_code == 404 and server._metrics is None
    monkeypatch.setenv(telemetry.METRICS_ENV, "1")
    with serving() as running:
        assert httpx.get(running.url + "/metrics", trust_env=False).status_code == 401
        assert running.client.post("/metrics", json={}).status_code == 405
        answer = running.client.get("/metrics")
        assert answer.status_code == 200 and answer.headers["content-type"] == telemetry.CONTENT_TYPE
        assert answer.headers["cache-control"] == "no-store"


def test_the_metrics_count_what_happened_with_closed_labels(environment, monkeypatch):
    lexical(monkeypatch)
    monkeypatch.setenv(telemetry.METRICS_ENV, "1")
    with serving() as running:
        running.until("ready", status=200)
        for _ in range(3):
            running.call("memory_search_occurrences", {"keyword": "n", "project": "p"})
        running.call("memory_search_occurrences", {})
        running.call("memory_forget", {"query": "x", "project": "p"})
        running.call(MARKER, {})
        running.client.get("/" + MARKER)
        httpx.get(running.url + "/ready", headers={"Authorization": "Bearer " + "w" * 43}, trust_env=False)
        got = samples(running.client.get("/metrics").text)
    calls = {dict(labels)["tool"] + ":" + dict(labels)["outcome"]: value for (name, labels), value in got.items()
             if name == "memory_os_tool_calls_total"}
    assert calls["memory_search_occurrences:ok"] == 3 and calls["memory_search_occurrences:error"] == 1 and calls["other:error"] == 1
    assert sum(calls.values()) == 6
    route = {labels: value for (name, labels), value in got.items() if name == "memory_os_http_requests_total"}
    assert route[("route", "mcp"), ("status", "200")] == 6 and route[("route", "other"), ("status", "404")] == 1
    assert route[("route", "ready"), ("status", "401")] == 1
    assert got["memory_os_engine_state", (("state", "ready"),)] == 1
    assert sum(value for (name, _), value in got.items() if name == "memory_os_engine_state") == 1
    assert got["memory_os_http_in_flight", (("kind", "call"),)] == 1 and got["memory_os_http_in_flight", (("kind", "stream"),)] == 0
    buckets = [(dict(labels)["le"], value) for (name, labels), value in got.items()
               if name == "memory_os_tool_duration_seconds_bucket" and dict(labels)["tool"] == "memory_search_occurrences"]
    assert [bound for bound, _ in buckets] == [*map(str, telemetry.DURATIONS_S), "+Inf"]
    assert [value for _, value in buckets] == sorted(value for _, value in buckets) and buckets[-1][1] == 4
    assert got["memory_os_tool_duration_seconds_count", (("tool", "memory_search_occurrences"),)] == 4
    allowed = {"tool": {*server.TOOL_MODELS, "other"}, "outcome": {"ok", "error", "refused"}, "kind": {"call", "stream"},
               "route": {"mcp", "health", "ready", "metrics", "other"}, "state": set(server.startup.STATES)}
    for _, labels in got:
        for key, value in labels:
            assert key in ("le", "status", "version") or value in allowed[key], (key, value)


def test_a_call_that_executed_nothing_is_counted_as_refused():
    assert [telemetry.outcome_of(result) for result in ({"added": []}, {"ok": True}, {"ok": False, "error": "x"},
                                                        {"ok": False, "outcome": "not_started"},
                                                        {"ok": False, "outcome": "unknown"}, None)] \
        == ["ok", "ok", "error", "refused", "error", "ok"]


# =================================================================================== OpenTelemetry
class Collector:
    def __init__(self, status=200):
        received = self.received = []
        self.status = status
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, self.headers["Content-Type"],
                                 json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(outer.status)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def counted():
    made = telemetry.Metrics({"memory_status"}, version="0", states=("ready",), state=lambda: "ready")
    made.call("memory_status", "ok", 0.02)
    made.call(MARKER, "ok", 99.0)
    made.http("/mcp/", 200)
    return made


def test_the_export_posts_the_counters_of_metrics_to_the_collector_of_this_machine(monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")          # a proxy would receive the data, or fail here
    with Collector() as collector:
        exporter = telemetry.OtlpExporter(counted(), telemetry.otlp_endpoint({telemetry.OTLP_ENV: collector.url}))
        assert exporter.export() is True
    [(path, kind, body)] = collector.received
    assert (path, kind) == ("/v1/metrics", "application/json") and MARKER not in json.dumps(body)
    [resource] = body["resourceMetrics"]
    metrics = {metric["name"]: metric for metric in resource["scopeMetrics"][0]["metrics"]}
    total = metrics["memory_os_tool_calls_total"]["sum"]
    assert total["aggregationTemporality"] == 2 and total["isMonotonic"] is True
    assert {point["attributes"][0]["value"]["stringValue"]: point["asInt"] for point in total["dataPoints"]} \
        == {"memory_status": "1", "other": "1"}
    point = next(point for point in metrics["memory_os_tool_duration_seconds"]["histogram"]["dataPoints"]
                 if point["attributes"][0]["value"]["stringValue"] == "other")
    assert len(point["bucketCounts"]) == len(point["explicitBounds"]) + 1 and point["bucketCounts"][-1] == "1" == point["count"]
    assert int(point["timeUnixNano"]) >= int(point["startTimeUnixNano"]) > 10 ** 18


def test_a_collector_that_fails_costs_one_line_and_a_redirection_is_not_followed(caplog):
    with Collector(status=307) as collector:
        exporter = telemetry.OtlpExporter(counted(), collector.url + "/v1/metrics")
        assert [exporter.export() for _ in range(3)] == [False] * 3
        assert [path for path, *_ in collector.received] == ["/v1/metrics"] * 3
        collector.status = 200
        assert exporter.export() is True
    assert exporter.export() is False                   # nobody listens any more: a new episode
    said = [r.getMessage() for r in caplog.records if r.name == "memory_os_v4.telemetry"]
    assert len(said) == 2 and "HTTP 307" in said[0] and "ConnectionRefusedError" in said[1]


def test_the_server_exports_only_when_asked_and_stops_with_it(environment, monkeypatch):
    lexical(monkeypatch)
    monkeypatch.setattr(telemetry, "EXPORT_INTERVAL_S", 0.01)
    made, real = [], telemetry.OtlpExporter

    def exporter(metrics, url):
        made.append(real(metrics, url, interval=0.01))
        return made[-1]
    monkeypatch.setattr(telemetry, "OtlpExporter", exporter)
    with serving():
        assert made == []
    with Collector() as collector:
        monkeypatch.setenv(telemetry.OTLP_ENV, collector.url)
        with serving() as running:
            while not collector.received:
                running.until("ready", status=200)
            assert running.client.get("/metrics").status_code == 404        # the export does not open the route
        made[0]._thread.join(30)
        assert not made[0]._thread.is_alive()


WATCHED = """
import sys
port, seen = sys.argv[1:]
def hook(event, args):          # every connection and every name looked up by Python code, from the first import on
    if event in ("socket.connect", "socket.sendto", "socket.getaddrinfo", "socket.gethostbyname"):
        with open(seen, "a") as fh:
            fh.write(event + " " + repr(args if event.startswith("socket.get") else args[1:]) + chr(10))
sys.addaudithook(hook)
from memory_os_v4 import server, telemetry
telemetry.OtlpExporter.__init__.__kwdefaults__["interval"] = 0.02
sys.argv[1:] = ["--transport", "http", "--port", port, "--warm"]
server.run()
"""


@pytest.mark.parametrize("asked", [False, True])
def test_without_the_endpoint_the_server_never_tries_any_connection(tmp_path, asked):
    """A REAL process from its first import to its stop, the metrics on, a few calls served, the export at 0.02 s. ``asked``
    is the control: with the endpoint, the same watch sees the attempts (nobody listens there). Python code only: a
    native library would not be seen, and the lexical server loads none that has a network of its own."""
    import time
    env = log440.server_env(tmp_path, MEMORY_V4_RETRIEVAL_PROFILE="lexical", MEMORY_V4_STORE_BACKEND="sqlite_s1",
                            MEMORY_V4_LOG_FILE="-", **{telemetry.METRICS_ENV: "1"})
    env.pop("MEMORY_V4_EMBED_MODEL")
    env.pop(telemetry.OTLP_ENV, None)
    port, collector, seen = log440.free_port(), log440.free_port(), tmp_path / "seen"
    if asked:
        env[telemetry.OTLP_ENV] = f"http://127.0.0.1:{collector}"
    seen.write_text("")
    err = tmp_path / "server.stderr"
    with open(err, "wb") as stream:
        process = subprocess.Popen([sys.executable, "-B", "-c", WATCHED, str(port), str(seen)], env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stream)
    headers = {"Authorization": f"Bearer {read_token(tmp_path / 'token')}", "Accept": "application/json, text/event-stream"}
    try:
        log440.wait_health(process, err, port, headers["Authorization"][7:])
        for name, arguments in (("memory_status", {}), ("memory_add_facts", {"facts": [{"text": "A fact."}], "project": "p"}),
                                ("memory_search", {"query": "fact"})):
            assert httpx.post(f"http://127.0.0.1:{port}/mcp/", headers=headers, trust_env=False, timeout=60, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}).status_code == 200
        assert httpx.get(f"http://127.0.0.1:{port}/metrics", headers=headers, trust_env=False).status_code == 200
        deadline = time.monotonic() + (30 if asked else 1)              # off: fifty intervals of the export
        while time.monotonic() < deadline and not (asked and "socket.connect" in seen.read_text()):
            time.sleep(0.02)
    finally:
        process.terminate()
        process.wait(timeout=60)
    tried = seen.read_text().splitlines()
    to_collector = [line for line in tried if str(collector) in line]
    if asked:
        assert to_collector
    else:
        assert to_collector == []
        # uvicorn resolves the address it LISTENS on; Windows makes its event loop of a loopback pair
        left = [line for line in tried if not (line.startswith("socket.getaddrinfo") and str(port) in line)]
        assert left == [] or logfile._winfs.WINDOWS and all("127.0.0.1" in line or "::1" in line for line in left), left


# =================================================================================== a real process, the marker everywhere
LAUNCHER = """
import sys
from memory_os_v4 import server
def broken(engine, args):
    raise RuntimeError(args.keyword)
server.TOOL_HANDLERS["memory_search_occurrences"] = broken
sys.argv[1:] = ["--transport", "http", "--port", sys.argv[1]]
server.run()
"""


@pytest.mark.parametrize("style", ["json", "text"])
def test_nothing_a_caller_writes_reaches_the_log_nor_the_metrics(tmp_path, style):
    env = log440.server_env(tmp_path, MEMORY_V4_LOG_LEVEL="DEBUG", MEMORY_V4_RETRIEVAL_PROFILE="lexical",
                            MEMORY_V4_STORE_BACKEND="sqlite_s1", MEMORY_V4_WORK_STATE="1",
                            **{logfile.FORMAT_ENV: style, telemetry.METRICS_ENV: "1"})
    env.pop("MEMORY_V4_EMBED_MODEL")
    port, token = log440.free_port(), read_token(tmp_path / "token")
    err = tmp_path / "server.stderr"
    with open(err, "wb") as stream:
        process = subprocess.Popen([sys.executable, "-B", "-c", LAUNCHER, str(port)], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=stream)
    url = f"http://127.0.0.1:{port}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}

    def rpc(method, params, **extra):
        answer = httpx.post(url + "/mcp/", headers={**headers, **extra}, trust_env=False, timeout=60,
                            json={"jsonrpc": "2.0", "id": FORGED, "method": method, "params": params})
        assert answer.status_code == 200, answer.text
        return answer.text

    def call(name, arguments, **extra):
        return rpc("tools/call", {"name": name, "arguments": arguments}, **extra)
    try:
        log440.wait_health(process, err, port, token)
        rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": FORGED, "version": FORGED}})
        everywhere = {"request_id": FORGED[:200], "client_provenance": {"client_id": FORGED, "client_version": MARKER}}
        call("memory_search", {"query": FORGED, "project": FORGED, "queries": [FORGED]})
        call("memory_session_brief", {"client_id": FORGED, "project": FORGED, "focus_query": FORGED})
        call("memory_add_facts", {"facts": [{"text": FORGED, "entities": [FORGED]}], "project": "p", **everywhere})
        call("memory_add_facts", {"facts": [{"text": FORGED, FORGED: 1}], FORGED: FORGED})                # invalid
        call("memory_block_set", {"name": FORGED, "text": FORGED, "project": "p", **everywhere})
        call("memory_ingest", {"path": "~/" + FORGED})
        call("memory_task_get", {"project": "p", "task_id": MARKER[:36]})
        assert "SECRET-MARKER" in call("memory_search_occurrences", {"keyword": FORGED})                  # the exception
        call(FORGED, {"x": FORGED})                                                                      # an unknown tool
        rpc("resources/read", {"uri": "ui://" + MARKER}, **{"User-Agent": MARKER, "X-Request-Id": MARKER})
        rpc(FORGED, {})
        httpx.get(f"{url}/{MARKER}?q={MARKER}", headers=headers, trust_env=False)
        httpx.get(url + "/metrics", headers={"Authorization": "Bearer " + MARKER}, trust_env=False)
        httpx.post(url + "/mcp/", headers={**headers, "Content-Type": "application/json"}, content=FORGED, trust_env=False)
        metrics = httpx.get(url + "/metrics", headers=headers, trust_env=False).text
    finally:
        process.terminate()
        process.wait(timeout=60)
    log, errors = (tmp_path / "ops/logs/server.log"), err.read_text(encoding="utf-8")
    text = log.read_text(encoding="utf-8")
    for place in (text, errors, metrics):
        assert "SECRET-MARKER" not in place and "forged" not in place
    assert samples(metrics)["memory_os_tool_calls_total", (("tool", "other"), ("outcome", "error"))] == 1
    assert "builtins.RuntimeError (message withheld)" in text and log440.private(log)
    if style == "json":
        entries = [json.loads(line) for line in text.splitlines()]
        assert all({"time", "level", "logger", "pid", "message"} <= set(entry) for entry in entries)
        calls = [entry for entry in entries if entry["message"] == "tool call"]
        assert len(calls) == 9 and {entry["tool"] for entry in calls} >= {"other", "memory_search", "memory_ingest"}
        assert {entry.get("client") for entry in calls} == {None, "other"}
        assert all(re.fullmatch(r"[0-9a-f]{32}", entry["request_id"]) for entry in calls)
    else:
        assert "tool call" not in text


def test_the_optional_llm_never_opens_a_url_that_is_not_http(monkeypatch, tmp_path):
    """The security rules of ruff (S310): ``urlopen`` also reads ``file:``; the address comes from the settings."""
    from memory_os_v4 import llm
    opened = []
    monkeypatch.setattr(llm.urllib.request, "urlopen", lambda request, timeout: opened.append(request.full_url) or 1 / 0)
    (tmp_path / "models").write_text("{}")
    for base in (tmp_path.as_uri(), "ftp://127.0.0.1/v1", "FILE:///etc"):
        assert llm.LLMClient(base_url=base).available() is False
    assert opened == []
    assert llm.LLMClient(base_url="HTTP://127.0.0.1:9/v1").available() is False and opened == ["HTTP://127.0.0.1:9/v1/models"]


def test_routes_are_counted_by_their_exact_path_and_the_export_never_waits_without_a_bound(monkeypatch):
    made = telemetry.Metrics(set(), version="0")
    for path in ("/health", "/healthz", "/health/", "/ready", "/readyx", "/metrics", "/metricsx", "/mcp", "/mcp/", "/mcpx", "/"):
        made.http(path, 200)
    routes = {labels: value for (name, labels), value in samples(made.prometheus()).items() if name == "memory_os_http_requests_total"}
    assert routes == {(("route", "health"), ("status", "200")): 1, (("route", "ready"), ("status", "200")): 1,
                      (("route", "metrics"), ("status", "200")): 1, (("route", "mcp"), ("status", "200")): 2,
                      (("route", "other"), ("status", "200")): 6}
    import http.client
    seen = []

    class Connection:
        def __init__(self, host, port, timeout=None):
            seen.append(timeout)
            raise OSError("nobody")

        def close(self):
            pass
    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    assert telemetry.OtlpExporter(made, "http://127.0.0.1:9/v1/metrics").export() is False
    assert seen == [telemetry.EXPORT_TIMEOUT_S] and 0 < telemetry.EXPORT_TIMEOUT_S <= 10
