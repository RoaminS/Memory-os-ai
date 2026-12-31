"""4.5.0, Lot 4: what the HTTP server can tell about itself, only when asked: ``/metrics`` (Prometheus), an OpenTelemetry
export, and the context of a call for the JSON log (``logfile``). Standard library only.

- ``MEMORY_V4_METRICS=1``: ``GET /metrics`` (Prometheus text 0.0.4), behind the guard like every route, so with the token.
  Off by default: the route does not exist (404).
- ``MEMORY_V4_OTLP_ENDPOINT=http://127.0.0.1:4318``: the same metrics sent every :data:`EXPORT_INTERVAL_S` to
  ``<endpoint>/v1/metrics`` (OTLP/HTTP, JSON encoding). Off by default, and LOOPBACK ONLY: nothing of this server can be
  sent to another machine by this variable; a local collector decides what leaves. No proxy, no redirection followed.

Every label comes from a closed list written here or chosen by the server: the names of the tools, the routes, the
status, the reasons of a refusal. Nothing a caller sends is ever a label or a value: not a query, a ``request_id``, a
project, a client name, the name of an unknown tool (``other``) nor the text of an error.

The context of a call (:func:`current`): ``request_id``, made by the SERVER (the caller's own ``request_id`` is free text
and is never written), the tool, and ``client``, one of :data:`CLIENTS` or ``other``: what the caller DECLARED, never an
authentication.
"""
from __future__ import annotations

from bisect import bisect_left
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import os
import re
from threading import Event, Lock, Thread
import time
import uuid

logger = logging.getLogger("memory_os_v4.telemetry")

METRICS_ENV, OTLP_ENV = "MEMORY_V4_METRICS", "MEMORY_V4_OTLP_ENDPOINT"
ENV_NAMES = (METRICS_ENV, OTLP_ENV)          # handed to the server by ``memory-os-admin serve``, like the log's
# What a throwaway server of an operator command (a restore drill) never inherits: it exports and counts nothing, and an
# invalid value never fails the drill.
PRIVATE_SERVER_DROPS = (*ENV_NAMES, "MEMORY_V4_LOG_FORMAT")
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
EXPORT_INTERVAL_S = 60.0
EXPORT_TIMEOUT_S = 5.0
OTHER = "other"
ROUTES = ("/health", "/ready", "/metrics")
DURATIONS_S = (0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 5.0, 30.0)
_LOOPBACK = re.compile(r"http://(?:127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})/?")

# The clients of ``ops.clients`` by their key, the local dashboard, and the other names under which some of them are known
# to introduce themselves (``clientInfo.name``, lowercase). A name missing here is ``other``, never copied.
CLIENTS = frozenset({"claude-code", "claude-desktop", "codex", "vscode", "cursor", "antigravity", "gemini-cli", "grok",
                     "zed", "devin", "windsurf", "memory-os-admin-ui"})
CLIENT_ALIASES = {"claude-ai": "claude-desktop", "codex-mcp-client": "codex", "visual studio code": "vscode",
                  "cursor-vscode": "cursor", "gemini-cli-mcp-client": "gemini-cli", "windsurf-client": "windsurf"}


# ------------------------------------------------------------------------------------------------ settings
def metrics_enabled(environ=None) -> bool:
    value = (os.environ if environ is None else environ).get(METRICS_ENV, "0")
    if value not in {"0", "1"}:
        raise ValueError(f"{METRICS_ENV} must be 0 or 1")
    return value == "1"


def otlp_endpoint(environ=None) -> str | None:
    """The URL the metrics are posted to, or None. Anything but ``http`` on the loopback refuses the start (the value is
    not repeated)."""
    value = (os.environ if environ is None else environ).get(OTLP_ENV)
    if value is None:
        return None
    match = _LOOPBACK.fullmatch(value)
    if match is None or not 1 <= int(match[1]) <= 65535:
        raise ValueError(f"{OTLP_ENV} must be http://127.0.0.1:<port> (or localhost, [::1]): a collector of this machine")
    return value.rstrip("/") + "/v1/metrics"


# ------------------------------------------------------------------------------------------------ context of a call
_request_id: ContextVar[str | None] = ContextVar("memory_os_v4_request", default=None)
_call: ContextVar[dict | None] = ContextVar("memory_os_v4_call", default=None)


def new_request() -> None:
    """Called by the guard for each HTTP request: every record and task made for it carries this identifier."""
    _request_id.set(uuid.uuid4().hex)


def declared_client(arguments) -> str | None:
    """The client the caller declares (``client_provenance.client_id``, or ``client_id`` of the brief), as one of
    :data:`CLIENTS`, else ``other``; None when it declares nothing."""
    arguments = arguments if isinstance(arguments, dict) else {}
    provenance = arguments.get("client_provenance")
    name = provenance.get("client_id") if isinstance(provenance, dict) else arguments.get("client_id")
    if name is None:
        return None
    key = name.strip().lower() if isinstance(name, str) and len(name) <= 64 else ""
    key = CLIENT_ALIASES.get(key, key)
    return key if key in CLIENTS else OTHER


@contextmanager
def calling(tool: str, arguments):
    """The context of one tool call (``tool``: a registered name or ``other``), on the thread that runs it."""
    request = None if _request_id.get() is not None else _request_id.set(uuid.uuid4().hex)        # stdio
    call = _call.set({"tool": tool, "client": declared_client(arguments)})
    try:
        yield
    finally:
        _call.reset(call)
        if request is not None:
            _request_id.reset(request)


def current() -> dict:
    """``{"request_id", "tool", "client", "client_declared"}`` of the call being served, what is known of it."""
    call = _call.get() or {}
    out = {"request_id": _request_id.get(), "tool": call.get("tool")}
    if call.get("client") is not None:
        out.update(client=call["client"], client_declared=True)
    return {key: value for key, value in out.items() if value is not None}


def outcome_of(result) -> str:
    """``ok``; ``refused``: nothing was executed, the answer says so; ``error``: anything else."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return "ok"
    return "refused" if result.get("outcome") == "not_started" else "error"


# ------------------------------------------------------------------------------------------------ counters
class Metrics:
    """Counters of THIS process, from its start. ``state()``: the state of the engine (one of ``states``) or None."""

    def __init__(self, tools, *, version: str, states=(), state=lambda: None):
        self._tools, self._version, self._states, self._state = frozenset(tools), version, tuple(states), state
        self._lock = Lock()
        self._started = time.time()
        self._calls: dict = {}
        self._durations: dict = {}
        self._http: dict = {}
        self._refused: dict = {}
        self.in_flight = lambda: {}

    def call(self, tool: str, outcome: str, seconds: float) -> None:
        tool = tool if tool in self._tools else OTHER
        seconds = max(0.0, seconds)
        with self._lock:
            self._calls[tool, outcome] = self._calls.get((tool, outcome), 0) + 1
            row = self._durations.setdefault(tool, [[0] * (len(DURATIONS_S) + 1), 0.0])
            row[0][bisect_left(DURATIONS_S, seconds)] += 1
            row[1] += seconds

    def http(self, path: str, status: int) -> None:
        route = path[1:] if path in ROUTES else "mcp" if path == "/mcp" or path.startswith("/mcp/") else OTHER
        with self._lock:
            self._http[route, str(status)] = self._http.get((route, str(status)), 0) + 1

    def refused(self, reason: str) -> None:
        with self._lock:
            self._refused[reason] = self._refused.get(reason, 0) + 1

    def families(self) -> list:
        """``(name, kind, help, [(labels, value)])``; the value of a histogram: (counts per bucket, sum)."""
        state = self._state()
        with self._lock:
            return [
                ("memory_os_build_info", "gauge", "Version of the server.", [({"version": self._version}, 1)]),
                ("memory_os_start_time_seconds", "gauge", "Start of the process, Unix time.", [({}, self._started)]),
                ("memory_os_engine_state", "gauge", "1 for the current state of the engine start.",
                 [({"state": name}, int(name == state)) for name in self._states]),
                ("memory_os_http_in_flight", "gauge", "HTTP requests being served.",
                 [({"kind": kind}, value) for kind, value in sorted(self.in_flight().items())]),
                ("memory_os_http_requests_total", "counter", "HTTP answers by route and status.",
                 [({"route": route, "status": status}, n) for (route, status), n in sorted(self._http.items())]),
                ("memory_os_http_refused_total", "counter", "HTTP requests refused by the guard, by reason.",
                 [({"reason": reason}, n) for reason, n in sorted(self._refused.items())]),
                ("memory_os_tool_calls_total", "counter", "Tool calls by outcome.",
                 [({"tool": tool, "outcome": outcome}, n) for (tool, outcome), n in sorted(self._calls.items())]),
                ("memory_os_tool_duration_seconds", "histogram", "Duration of the tool calls, transport excluded.",
                 [({"tool": tool}, (list(bins), total)) for tool, (bins, total) in sorted(self._durations.items())]),
            ]

    def prometheus(self) -> str:
        lines = []
        for name, kind, text, samples in self.families():
            lines += [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]
            for labels, value in samples:
                if kind != "histogram":
                    lines.append(f"{name}{_labels(labels)} {value}")
                    continue
                bins, total = value
                for index, bound in enumerate((*DURATIONS_S, "+Inf")):
                    lines.append(f"{name}_bucket{_labels({**labels, 'le': bound})} {sum(bins[:index + 1])}")
                lines += [f"{name}_sum{_labels(labels)} {total}", f"{name}_count{_labels(labels)} {sum(bins)}"]
        return "\n".join(lines) + "\n"

    def otlp(self, now: float | None = None) -> dict:
        """The same families as one ``ExportMetricsServiceRequest`` (OTLP, JSON encoding: 64-bit integers are strings)."""
        times = {"startTimeUnixNano": str(int(self._started * 1e9)),
                 "timeUnixNano": str(int((time.time() if now is None else now) * 1e9))}
        metrics = []
        for name, kind, text, samples in self.families():
            points = []
            for labels, value in samples:
                point = {"attributes": _attributes(labels), **times}
                if kind == "histogram":
                    point.update(count=str(sum(value[0])), sum=value[1], bucketCounts=[str(n) for n in value[0]],
                                 explicitBounds=list(DURATIONS_S))
                else:
                    point.update({"asDouble": value} if isinstance(value, float) else {"asInt": str(value)})
                points.append(point)
            data = {"dataPoints": points}
            if kind != "gauge":
                data["aggregationTemporality"] = 2          # cumulative
            if kind == "counter":
                data["isMonotonic"] = True
            metrics.append({"name": name, "description": text, {"counter": "sum"}.get(kind, kind): data})
        resource = {"service.name": "memory-os-v4", "service.version": self._version}
        return {"resourceMetrics": [{"resource": {"attributes": _attributes(resource)},
                                     "scopeMetrics": [{"scope": {"name": "memory_os_v4"}, "metrics": metrics}]}]}


def _labels(labels: dict) -> str:
    # The values come from closed lists: nothing to escape (``test_telemetry_450`` checks their alphabet).
    return "{" + ",".join(f'{key}="{value}"' for key, value in labels.items()) + "}" if labels else ""


def _attributes(labels: dict) -> list:
    return [{"key": key, "value": {"stringValue": str(value)}} for key, value in labels.items()]


# ------------------------------------------------------------------------------------------------ OpenTelemetry export
class OtlpExporter:
    """One daemon thread that posts ``metrics.otlp()``. A collector that is away costs one log line per episode and no
    call; what it missed is not resent (the counters are cumulative)."""

    def __init__(self, metrics: Metrics, url: str, *, interval: float = EXPORT_INTERVAL_S):
        self._metrics, self._url, self._interval = metrics, url, interval
        self._stop, self._failing = Event(), False
        self._thread = Thread(target=self._run, name="memory-os-otlp", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self.export()

    def export(self) -> bool:
        from http.client import HTTPConnection
        from urllib.parse import urlsplit
        target = urlsplit(self._url)
        connection = None
        try:
            connection = HTTPConnection(target.hostname, target.port, timeout=EXPORT_TIMEOUT_S)     # no proxy, no redirection
            connection.request("POST", target.path, json.dumps(self._metrics.otlp()), {"Content-Type": "application/json"})
            status = connection.getresponse().status
            failure = None if 200 <= status < 300 else f"HTTP {status}"
        except Exception as exc:  # noqa: BLE001 - an observer never disturbs what it observes
            failure = type(exc).__name__
        finally:
            if connection is not None:
                connection.close()
        if failure is not None and not self._failing:
            logger.warning("the OpenTelemetry export failed (%s); it is tried again every %d s", failure, self._interval)
        self._failing = failure is not None
        return failure is None
